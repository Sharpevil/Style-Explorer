"""Background generation worker (design §6).

Drains the SQLite ``job`` queue in a daemon thread so the user is never blocked on
a render. Batches jobs by checkpoint (process all queued jobs for one checkpoint
before switching) to avoid model-reload thrash. A single failed render is logged
and marked ``error`` — never crashes the worker. Survives restarts because the
queue lives in SQLite.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import threading
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image
from sqlalchemy import select

from app.config import get_settings
from app.core.assembly import build_render_payload
from app.core.generation_service import queue_sort_key, subject_category_id
from app.db.models import Generation, GenSource, Job, JobStatus
from app.db.session import SessionLocal
from app.forge import ForgeError, make_client

log = logging.getLogger("style_explorer.worker")

_worker: "GenerationWorker | None" = None


def get_worker() -> "GenerationWorker | None":
    return _worker


def _strip_data_uri(b64: str) -> str:
    if b64.strip().startswith("data:") and "," in b64[:64]:
        return b64.split(",", 1)[1]
    return b64


class GenerationWorker:
    def __init__(self, client=None, idle_poll: float = 2.0) -> None:
        self.client = client or make_client()
        self.idle_poll = idle_poll
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._thread: threading.Thread | None = None
        self._settings = get_settings()

    # ----- lifecycle -----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._requeue_interrupted()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="gen-worker", daemon=True)
        self._thread.start()
        log.info("generation worker started")

    def _requeue_interrupted(self) -> None:
        """A job left RUNNING means a previous worker died mid-render (the app was
        killed). Put it back to QUEUED so it retries — otherwise it would haunt the
        queue view as a phantom 'rendering…' row that never resolves."""
        with SessionLocal() as db:
            stale = db.scalars(select(Job).where(Job.status == JobStatus.RUNNING)).all()
            for job in stale:
                job.status = JobStatus.QUEUED
            if stale:
                db.commit()
                log.info("requeued %d interrupted job(s)", len(stale))

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        log.info("generation worker stopped")

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    # ----- loop -----
    def _run(self) -> None:
        while not self._stop.is_set():
            if self._paused.is_set():
                self._stop.wait(self.idle_poll)
                continue
            try:
                busy = self._run_once()
            except Exception:  # noqa: BLE001 — never let the worker die
                log.exception("worker cycle failed")
                busy = False
            if not busy:
                self._stop.wait(self.idle_poll)

    def _run_once(self) -> bool:
        # Pick exactly ONE job per cycle (re-evaluating the queue each time) so a
        # high-priority re-roll queued mid-batch runs *next*, not at the tail of a big
        # backlog. The sort still groups by checkpoint within a priority tier, so a
        # steady stream of same-checkpoint jobs keeps one model loaded (no reload thrash).
        with SessionLocal() as db:
            queued = db.scalars(select(Job).where(Job.status == JobStatus.QUEUED)).all()
            if not queued:
                return False
            queued.sort(key=queue_sort_key)
            job_id = queued[0].id

        if self._stop.is_set() or self._paused.is_set():
            return False
        self._process_job(job_id)
        return True

    def _process_job(self, job_id: int) -> None:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is None or job.status != JobStatus.QUEUED:
                return
            job.status = JobStatus.RUNNING
            db.commit()
            params = dict(job.params or {})
            try:
                src_id = params.get("source_generation_id")
                if not params.get("combination_id") and src_id:
                    # Re-roll of a raw/imported image: rebuild from its stored prompt.
                    from app.core.assembly import build_payload_from_generation

                    source = db.get(Generation, src_id)
                    payload = (
                        build_payload_from_generation(
                            db, source, seed=params.get("seed", -1),
                            hires_enabled=params.get("hires_enabled"),
                        )
                        if source is not None
                        else None
                    )
                else:
                    payload = build_render_payload(
                        db,
                        checkpoint_id=params["checkpoint_id"],
                        combination_id=params.get("combination_id"),
                        subject_id=params.get("subject_id"),
                        seed=params.get("seed", -1),
                        width=params.get("width"),
                        height=params.get("height"),
                        hires_enabled=params.get("hires_enabled"),
                    )
                if payload is None:
                    raise RuntimeError("could not build render payload (missing checkpoint?)")
                # Dynamic Prompts ({a|b|c}) and wildcards (__name__) are left intact and
                # resolved by Forge's Dynamic Prompts extension at render time (verified to
                # process API prompts), so templates stay visible and re-rolls re-draw.
                resp = self.client.txt2img(payload)
                self._store_generation(db, params, payload, resp, job_id=job_id)
                job = db.get(Job, job_id)
                job.status = JobStatus.DONE
                db.commit()
                log.info("job %s done", job_id)
            except (ForgeError, Exception) as e:  # noqa: BLE001
                db.rollback()
                job = db.get(Job, job_id)
                if job is not None:
                    job.status = JobStatus.ERROR
                    job.error_text = str(e)[:1000]
                    db.commit()
                log.warning("job %s failed: %s", job_id, e)

    def _store_image(self, raw: bytes, seed) -> tuple[str | None, str | None, str | None, int | None, int | None]:
        """Write the full PNG to the configured generated-images dir (the Forge
        txt2img save location, date-subfoldered) referenced **in place**; cache a
        thumbnail in the app data dir. Returns (image_path, external_path, thumb, w, h).
        Falls back to copying into <data_dir>/images if the output dir is unusable."""
        self._settings.ensure_dirs()
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
            thumb = img.convert("RGB")
            thumb.thumbnail((320, 320))
        thumb_name = uuid.uuid4().hex + ".jpg"
        thumb.save(self._settings.thumbs_dir / thumb_name, "JPEG", quality=85)

        out_dir = self._settings.generated_images_dir
        stamp = datetime.now()
        fname = f"{stamp:%Y%m%d-%H%M%S}-{seed if seed is not None else 'x'}-{uuid.uuid4().hex[:6]}.png"
        if out_dir:
            try:
                folder = Path(out_dir) / f"{stamp:%Y-%m-%d}"  # match Forge's date subfolders
                folder.mkdir(parents=True, exist_ok=True)
                full = folder / fname
                full.write_bytes(raw)  # the single copy, in the user's normal location
                return None, str(full), thumb_name, width, height
            except OSError:
                log.warning("generated_images_dir %s unwritable; falling back to data dir", out_dir)
        # fallback: copy into the app data dir
        self._settings.images_dir.joinpath(fname).write_bytes(raw)
        return fname, None, thumb_name, width, height

    def _store_generation(self, db, params: dict, payload: dict, resp: dict, job_id: int | None = None) -> Generation:
        images = resp.get("images") or []
        if not images:
            raise RuntimeError("Forge returned no image")
        raw = base64.b64decode(_strip_data_uri(images[0]))

        info = resp.get("info")
        info_d = {}
        if isinstance(info, str):
            try:
                info_d = json.loads(info)
            except json.JSONDecodeError:
                info_d = {}
        seed = info_d.get("seed", payload.get("seed"))
        seed_int = int(seed) if seed is not None else None

        image_path, external_path, thumb_name, width, height = self._store_image(raw, seed_int)

        gen = Generation(
            combination_id=params.get("combination_id"),
            checkpoint_id=params["checkpoint_id"],
            test_prompt_id=params.get("subject_id"),
            content_category_id=subject_category_id(db, params.get("subject_id")),
            comparison_group_id=params.get("comparison_group_id"),
            seed=seed_int,
            full_positive=payload.get("prompt"),
            full_negative=payload.get("negative_prompt"),
            sampler=payload.get("sampler_name"),
            scheduler=payload.get("scheduler"),
            steps=payload.get("steps"),
            cfg_scale=payload.get("cfg_scale"),
            width=width,
            height=height,
            hires_fix={"enabled": bool(payload.get("enable_hr"))},
            image_path=image_path,
            external_path=external_path,
            thumb_path=thumb_name,
            source=GenSource.GENERATED,
            raw_metadata=info if isinstance(info, str) else None,
            job_id=job_id,
        )
        db.add(gen)
        db.commit()
        return gen


def start_worker() -> GenerationWorker:
    global _worker
    if _worker is None:
        _worker = GenerationWorker()
    _worker.start()
    return _worker


def stop_worker() -> None:
    global _worker
    if _worker is not None:
        _worker.stop()
