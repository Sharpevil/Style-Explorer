"""Queue view: running + queued items in execution order, with origin labels."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import queue_service as q
from app.core.generation_service import (
    ORIGIN_AUTO,
    ORIGIN_REQUESTED,
    ORIGIN_REROLL,
    enqueue_generation,
)
from app.db.models import Base, Checkpoint, Combination, JobStatus


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp = Checkpoint(name="sd\\my_ckpt.safetensors")
        combo = Combination(display_name="wlop + ghibli", normalized_key="1;2", style_set_key="1,2")
        s.add_all([cp, combo])
        s.commit()
        s.cp_id, s.combo_id = cp.id, combo.id
        yield s


def test_list_queue_orders_and_labels(db: Session) -> None:
    auto = enqueue_generation(db, checkpoint_id=db.cp_id, combination_id=db.combo_id, origin=ORIGIN_AUTO)
    req = enqueue_generation(db, checkpoint_id=db.cp_id, combination_id=db.combo_id, origin=ORIGIN_REQUESTED)
    reroll = enqueue_generation(db, checkpoint_id=db.cp_id, origin=ORIGIN_REROLL)
    # mark the first auto job as currently rendering
    auto.status = JobStatus.RUNNING
    db.commit()

    view = q.list_queue(db)
    assert len(view.running) == 1 and view.running[0].job_id == auto.id
    # queued order: re-roll (100) before requested (10); positions are 1-based
    assert [i.job_id for i in view.queued] == [reroll.id, req.id]
    assert view.queued[0].position == 1 and view.queued[1].position == 2
    assert view.queued[0].origin_label == "re-roll"
    assert view.queued[1].origin_label == "requested"
    assert view.n_reroll == 1 and view.n_requested == 1 and view.n_auto == 0


def test_list_queue_summaries(db: Session) -> None:
    enqueue_generation(db, checkpoint_id=db.cp_id, combination_id=db.combo_id, origin=ORIGIN_REQUESTED)
    view = q.list_queue(db)
    item = view.queued[0]
    assert "wlop + ghibli" in item.summary
    assert item.checkpoint == "sd\\my_ckpt.safetensors"


def test_empty_queue(db: Session) -> None:
    view = q.list_queue(db)
    assert view.running == [] and view.queued == []
