"""Generation job enqueue + queue status (design §6).

Generation is decoupled from judging: callers enqueue ``generate`` jobs into the
SQLite ``job`` table; a background worker (``app/worker.py``) drains it. The job's
``params`` capture everything needed to assemble + render a (checkpoint, combination,
subject) image with optional in-flight overrides (width/height, hires on/off).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Generation, Job, JobStatus, JobType, TestPrompt


@dataclass
class QueueStatus:
    queued: int = 0
    running: int = 0
    done: int = 0
    error: int = 0
    ready_images: int = 0  # generated images available to judge


# Queue priority by origin: an urgent re-roll runs before deliberately-requested
# batches, which run before background auto-fill. (design §6 worker ordering)
ORIGIN_AUTO = "auto"
ORIGIN_REQUESTED = "requested"
ORIGIN_REROLL = "reroll"
_ORIGIN_PRIORITY = {ORIGIN_REROLL: 100, ORIGIN_REQUESTED: 10, ORIGIN_AUTO: 0}


def priority_for(origin: str | None) -> int:
    return _ORIGIN_PRIORITY.get(origin or ORIGIN_AUTO, 0)


def queue_sort_key(job: "Job") -> tuple:
    """Execution order for queued jobs (shared by the worker and the queue view so the
    displayed order matches what actually runs): highest priority first, then grouped by
    checkpoint to minimise model reloads, then FIFO by id."""
    ckpt = (job.params or {}).get("checkpoint_id") or 0
    return (-(job.priority or 0), ckpt, job.id)


def enqueue_generation(
    db: Session,
    *,
    checkpoint_id: int,
    combination_id: int | None = None,
    subject_id: int | None = None,
    seed: int = -1,
    width: int | None = None,
    height: int | None = None,
    hires_enabled: bool | None = None,
    comparison_group_id: int | None = None,
    experiment_id: int | None = None,
    origin: str = ORIGIN_AUTO,
    priority: int | None = None,
) -> Job:
    params = {
        "checkpoint_id": checkpoint_id,
        "combination_id": combination_id,
        "subject_id": subject_id,
        "seed": seed,
        "width": width,
        "height": height,
        "hires_enabled": hires_enabled,
        "comparison_group_id": comparison_group_id,
    }
    job = Job(
        type=JobType.GENERATE,
        status=JobStatus.QUEUED,
        params=params,
        experiment_id=experiment_id,
        origin=origin,
        priority=priority if priority is not None else priority_for(origin),
    )
    db.add(job)
    db.commit()
    return job


def enqueue_batch(
    db: Session,
    *,
    checkpoint_id: int,
    combination_ids: list[int],
    subject_id: int | None = None,
    seed: int = -1,
    width: int | None = None,
    height: int | None = None,
    hires_enabled: bool | None = None,
    comparison_group_id: int | None = None,
    origin: str = ORIGIN_AUTO,
    priority: int | None = None,
) -> list[Job]:
    """Enqueue one generation per combination (all sharing a checkpoint -> the worker
    keeps them together with no model-reload thrash)."""
    jobs = []
    for cid in combination_ids:
        jobs.append(
            enqueue_generation(
                db,
                checkpoint_id=checkpoint_id,
                combination_id=cid,
                subject_id=subject_id,
                seed=seed,
                width=width,
                height=height,
                hires_enabled=hires_enabled,
                comparison_group_id=comparison_group_id,
                origin=origin,
                priority=priority,
            )
        )
    return jobs


def queue_status(db: Session) -> QueueStatus:
    counts = dict(
        db.execute(select(Job.status, func.count()).group_by(Job.status)).all()
    )
    return QueueStatus(
        queued=counts.get(JobStatus.QUEUED, 0),
        running=counts.get(JobStatus.RUNNING, 0),
        done=counts.get(JobStatus.DONE, 0),
        error=counts.get(JobStatus.ERROR, 0),
        ready_images=db.scalar(select(func.count()).select_from(Generation)) or 0,
    )


def clear_finished_jobs(db: Session) -> int:
    """Remove done/error jobs (housekeeping). Generations are untouched."""
    rows = db.execute(
        select(Job).where(Job.status.in_([JobStatus.DONE, JobStatus.ERROR]))
    ).scalars().all()
    n = len(rows)
    for r in rows:
        db.delete(r)
    db.commit()
    return n


def get_generation(db: Session, gen_id: int) -> Generation | None:
    return db.get(Generation, gen_id)


def toggle_keeper(db: Session, gen_id: int, value: bool | None = None) -> Generation | None:
    """Mark/unmark a generation as a keeper (design §13.4 keeper/favorite)."""
    g = db.get(Generation, gen_id)
    if g is None:
        return None
    g.is_keeper = (not g.is_keeper) if value is None else value
    db.commit()
    return g


def hide_generation(db: Session, gen_id: int, value: bool = True) -> Generation | None:
    """Remove a single image from the judging pool (design §7.6 image-level). Its
    past judgements are kept; it just won't be served again."""
    g = db.get(Generation, gen_id)
    if g is None:
        return None
    g.is_hidden = value
    db.commit()
    return g


def requeue_with_new_seed(db: Session, gen_id: int) -> Job | None:
    """Regenerate this image from its recipe/metadata with a fresh random seed
    (design §10 re-roll). A combo-backed generation re-renders that combination;
    an imported/raw one re-renders from its stored prompt+settings."""
    g = db.get(Generation, gen_id)
    if g is None:
        return None
    params = {
        "checkpoint_id": g.checkpoint_id,
        "combination_id": g.combination_id,
        "subject_id": g.test_prompt_id,
        "seed": -1,  # new random seed
        "width": g.width,
        "height": g.height,
        "hires_enabled": (g.hires_fix or {}).get("enabled"),
        "comparison_group_id": g.comparison_group_id,  # join the same judging pool
        "source_generation_id": g.id,  # lets the worker re-render a raw/imported image
    }
    # A re-roll is urgent: top priority so it runs *next* (right after whatever is
    # currently rendering), not at the tail of a big auto-queued backlog.
    job = Job(
        type=JobType.GENERATE,
        status=JobStatus.QUEUED,
        params=params,
        origin=ORIGIN_REROLL,
        priority=priority_for(ORIGIN_REROLL),
    )
    db.add(job)
    db.commit()
    return job


# --------------------------------------------------------------------------- #
# Queue inspection + cancellation (design §6 — the queue lives in the app)
# --------------------------------------------------------------------------- #
def cancel_job(db: Session, job_id: int) -> bool:
    """Cancel a still-queued job (remove it before Forge ever sees it). A job that is
    already RUNNING/DONE can't be cancelled — only the in-flight render is out of reach."""
    job = db.get(Job, job_id)
    if job is None or job.status != JobStatus.QUEUED:
        return False
    db.delete(job)
    db.commit()
    return True


def cancel_queued(db: Session, *, origin: str | None = None) -> int:
    """Cancel all queued jobs (optionally only those of one ``origin``). Returns the
    number removed. RUNNING jobs are left alone."""
    stmt = select(Job).where(Job.status == JobStatus.QUEUED)
    if origin is not None:
        stmt = stmt.where(Job.origin == origin)
    rows = list(db.scalars(stmt))
    for job in rows:
        db.delete(job)
    db.commit()
    return len(rows)


def subject_category_id(db: Session, subject_id: int | None) -> int | None:
    if not subject_id:
        return None
    subj = db.get(TestPrompt, subject_id)
    return subj.content_category_id if subj else None
