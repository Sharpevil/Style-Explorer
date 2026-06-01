"""Queue inspection for the in-app job queue (design §6).

The queue lives in SQLite and is drained by ``app.worker`` in priority order
(``generation_service.queue_sort_key``). This module turns the raw ``Job`` rows into
display items for the /queue view — the currently-rendering job plus the pending ones
in the exact order they'll run — and re-exports the cancel helpers.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.generation_service import (  # noqa: F401  (re-export for routes)
    ORIGIN_AUTO,
    ORIGIN_REQUESTED,
    ORIGIN_REROLL,
    cancel_job,
    cancel_queued,
    queue_sort_key,
)
from app.db.models import Checkpoint, Combination, Generation, Job, JobStatus, TestPrompt

_ORIGIN_LABEL = {
    ORIGIN_REROLL: "re-roll",
    ORIGIN_REQUESTED: "requested",
    ORIGIN_AUTO: "auto-queued",
}


@dataclass
class QueueItem:
    job_id: int
    status: str           # 'running' | 'queued'
    origin: str           # raw origin key
    origin_label: str     # human label
    priority: int
    checkpoint: str
    summary: str          # combo name / subject / re-roll description
    position: int | None  # 1-based run position among queued (None while running)


@dataclass
class QueueView:
    running: list[QueueItem]
    queued: list[QueueItem]
    n_requested: int       # queued counts by origin (for the header)
    n_auto: int
    n_reroll: int


def _checkpoint_name(db: Session, job: Job) -> str:
    cid = (job.params or {}).get("checkpoint_id")
    cp = db.get(Checkpoint, cid) if cid else None
    return cp.name if cp else "—"


def _summary(db: Session, job: Job) -> str:
    p = job.params or {}
    if p.get("source_generation_id") and not p.get("combination_id"):
        return f"re-roll of image #{p['source_generation_id']}"
    parts: list[str] = []
    cid = p.get("combination_id")
    if cid:
        combo = db.get(Combination, cid)
        parts.append(combo.display_name if combo else f"combination #{cid}")
    elif p.get("source_generation_id"):
        parts.append(f"re-roll of image #{p['source_generation_id']}")
    else:
        parts.append("(image)")
    sid = p.get("subject_id")
    if sid:
        subj = db.get(TestPrompt, sid)
        if subj:
            parts.append(f"· {subj.name}")
    return " ".join(parts)


def _item(db: Session, job: Job, *, status: str, position: int | None) -> QueueItem:
    origin = job.origin or ORIGIN_AUTO
    return QueueItem(
        job_id=job.id,
        status=status,
        origin=origin,
        origin_label=_ORIGIN_LABEL.get(origin, origin),
        priority=job.priority or 0,
        checkpoint=_checkpoint_name(db, job),
        summary=_summary(db, job),
        position=position,
    )


def list_queue(db: Session) -> QueueView:
    jobs = list(db.scalars(select(Job).where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))))
    running = [_item(db, j, status="running", position=None) for j in jobs if j.status == JobStatus.RUNNING]
    queued_jobs = sorted([j for j in jobs if j.status == JobStatus.QUEUED], key=queue_sort_key)
    queued = [_item(db, j, status="queued", position=i + 1) for i, j in enumerate(queued_jobs)]
    return QueueView(
        running=running,
        queued=queued,
        n_requested=sum(1 for q in queued if q.origin == ORIGIN_REQUESTED),
        n_auto=sum(1 for q in queued if q.origin == ORIGIN_AUTO),
        n_reroll=sum(1 for q in queued if q.origin == ORIGIN_REROLL),
    )
