"""Generation enqueue + queue status (DB-level; no Forge)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.generation_service import (
    ORIGIN_AUTO,
    ORIGIN_REQUESTED,
    ORIGIN_REROLL,
    QueueStatus,
    cancel_job,
    cancel_queued,
    clear_finished_jobs,
    enqueue_batch,
    enqueue_generation,
    queue_sort_key,
    queue_status,
    requeue_with_new_seed,
)
from app.db.models import Base, Checkpoint, Generation, Job, JobStatus, JobType


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_enqueue_generation_creates_queued_job(db: Session) -> None:
    job = enqueue_generation(db, checkpoint_id=1, combination_id=2, subject_id=3, seed=42)
    assert job.type == JobType.GENERATE
    assert job.status == JobStatus.QUEUED
    assert job.params["checkpoint_id"] == 1
    assert job.params["combination_id"] == 2
    assert job.params["seed"] == 42


def test_enqueue_batch_one_per_combination(db: Session) -> None:
    jobs = enqueue_batch(db, checkpoint_id=5, combination_ids=[10, 11, 12], subject_id=7)
    assert len(jobs) == 3
    assert {j.params["combination_id"] for j in jobs} == {10, 11, 12}
    assert all(j.params["checkpoint_id"] == 5 for j in jobs)


def test_queue_status_counts(db: Session) -> None:
    enqueue_generation(db, checkpoint_id=1)
    enqueue_generation(db, checkpoint_id=1)
    # mark one done
    j = db.query(Job).first()
    j.status = JobStatus.DONE
    db.commit()
    st = queue_status(db)
    assert isinstance(st, QueueStatus)
    assert st.queued == 1 and st.done == 1


def test_clear_finished_jobs(db: Session) -> None:
    j1 = enqueue_generation(db, checkpoint_id=1)
    j2 = enqueue_generation(db, checkpoint_id=1)
    j1.status = JobStatus.DONE
    j2.status = JobStatus.ERROR
    db.commit()
    assert clear_finished_jobs(db) == 2
    assert queue_status(db).queued == 0


# --------------------------------------------------------------------------- #
# Queue priority + ordering (re-roll runs next, not last)
# --------------------------------------------------------------------------- #
def test_enqueue_origin_sets_priority(db: Session) -> None:
    auto = enqueue_generation(db, checkpoint_id=1)  # default origin
    req = enqueue_generation(db, checkpoint_id=1, origin=ORIGIN_REQUESTED)
    assert auto.origin == ORIGIN_AUTO and auto.priority == 0
    assert req.origin == ORIGIN_REQUESTED and req.priority == 10


def test_requeue_with_new_seed_is_top_priority(db: Session) -> None:
    cp = Checkpoint(name="ck")
    db.add(cp)
    db.commit()
    g = Generation(checkpoint_id=cp.id, image_path="a.png")
    db.add(g)
    db.commit()
    job = requeue_with_new_seed(db, g.id)
    assert job.origin == ORIGIN_REROLL and job.priority == 100
    assert job.params["seed"] == -1 and job.params["source_generation_id"] == g.id


def test_queue_sort_key_puts_reroll_first_then_checkpoint_then_fifo(db: Session) -> None:
    # a backlog of auto jobs on checkpoint 1, then a re-roll arrives last (highest id)
    a1 = enqueue_generation(db, checkpoint_id=1)
    a2 = enqueue_generation(db, checkpoint_id=1)
    other = enqueue_generation(db, checkpoint_id=2)
    reroll = enqueue_generation(db, checkpoint_id=1, origin=ORIGIN_REROLL)  # newest id
    ordered = sorted([a1, a2, other, reroll], key=queue_sort_key)
    assert ordered[0].id == reroll.id  # runs NEXT despite being enqueued last
    # remaining auto jobs keep FIFO within their checkpoint, ckpt1 before ckpt2
    assert [j.id for j in ordered[1:]] == [a1.id, a2.id, other.id]


def test_cancel_job_only_removes_queued(db: Session) -> None:
    j = enqueue_generation(db, checkpoint_id=1)
    assert cancel_job(db, j.id) is True
    assert db.get(Job, j.id) is None
    # a running job can't be cancelled
    j2 = enqueue_generation(db, checkpoint_id=1)
    j2.status = JobStatus.RUNNING
    db.commit()
    assert cancel_job(db, j2.id) is False
    assert db.get(Job, j2.id) is not None


def test_cancel_queued_by_origin(db: Session) -> None:
    enqueue_generation(db, checkpoint_id=1, origin=ORIGIN_AUTO)
    enqueue_generation(db, checkpoint_id=1, origin=ORIGIN_AUTO)
    enqueue_generation(db, checkpoint_id=1, origin=ORIGIN_REQUESTED)
    assert cancel_queued(db, origin=ORIGIN_AUTO) == 2  # only auto removed
    assert queue_status(db).queued == 1
