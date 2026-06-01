"""Verify the generation pipeline end-to-end: enqueue -> worker -> stored image.

    python -m scripts.verify_worker

Picks a reconciled, loadable checkpoint, enqueues a fast (512², hires-off)
generation, drives one worker cycle synchronously, and checks the result.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.core.generation_service import enqueue_generation, queue_status
from app.db.models import Checkpoint, Generation
from app.db.session import SessionLocal, init_db
from app.worker import GenerationWorker


def main() -> None:
    init_db()
    settings = get_settings()
    with SessionLocal() as db:
        # a checkpoint that reconciled to a Forge title (has extra_params.forge_title)
        # and isn't an unloadable fp8/10Eros variant
        cps = db.scalars(select(Checkpoint)).all()
        target = next(
            (c for c in cps
             if (c.extra_params or {}).get("forge_title") and "fp8" not in c.name.lower()
             and "10eros" not in c.name.lower()),
            None,
        )
        if target is None:
            raise SystemExit("No reconciled checkpoint found — run reconcile first.")
        print(f"checkpoint: {target.name}  (forge_title={target.extra_params.get('forge_title')})")
        before = queue_status(db).ready_images
        job = enqueue_generation(
            db, checkpoint_id=target.id, seed=12345, width=512, height=512, hires_enabled=False
        )
        print(f"enqueued job {job.id}")

    worker = GenerationWorker()
    print("running one worker cycle (real render — may take 20-60s)…")
    worker._run_once()  # noqa: SLF001 — intentional synchronous drive for verification

    with SessionLocal() as db:
        gen = db.scalars(select(Generation).order_by(Generation.id.desc())).first()
        st = queue_status(db)
        if gen is None:
            raise SystemExit("FAIL: no generation stored.")
        img = Path(settings.images_dir) / gen.image_path
        thumb = Path(settings.thumbs_dir) / gen.thumb_path
        print(f"generation #{gen.id}: {gen.width}x{gen.height} seed={gen.seed}")
        print(f"  image:  {img}  exists={img.exists()} bytes={img.stat().st_size if img.exists() else 0}")
        print(f"  thumb:  {thumb} exists={thumb.exists()}")
        print(f"  prompt: {(gen.full_positive or '')[:90]}…")
        print(f"queue: queued={st.queued} running={st.running} done={st.done} error={st.error} ready={st.ready_images}")
        ok = img.exists() and gen.width and st.error == 0 and st.ready_images > before
        print("RESULT:", "PASS" if ok else "FAIL")
        raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
