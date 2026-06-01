"""Play-hub additions: all-checkpoints ladder, per-image hide, re-roll (in-memory)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core import generation_service as gs
from app.core import judging_service as js
from app.db.models import (
    Base,
    Checkpoint,
    Combination,
    ComparisonGroup,
    GroupOrigin,
    Job,
    JobStatus,
    JobType,
    Match,
    MatchWinner,
    VotingSession,
)


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _combo(s: Session, name: str, key: str) -> Combination:
    c = Combination(display_name=name, normalized_key=key, style_set_key=key)
    s.add(c)
    s.commit()
    return c


def test_ladder_pools_across_all_checkpoints(db: Session) -> None:
    cp1 = Checkpoint(name="one")
    cp2 = Checkpoint(name="two")
    a = _combo(db, "A", "a")
    b = _combo(db, "B", "b")
    db.add_all([cp1, cp2])
    db.commit()
    vs = VotingSession()
    db.add(vs)
    db.commit()
    # A beats B on cp1; B beats A on cp2
    db.add(Match(voting_session_id=vs.id, comparison_group_id=1, checkpoint_id=cp1.id,
                 generation_a_id=1, generation_b_id=2, combination_a_id=a.id, combination_b_id=b.id,
                 winner=MatchWinner.A))
    db.add(Match(voting_session_id=vs.id, comparison_group_id=2, checkpoint_id=cp2.id,
                 generation_a_id=3, generation_b_id=4, combination_a_id=a.id, combination_b_id=b.id,
                 winner=MatchWinner.B))
    db.commit()

    pooled = js.ladder_from_db(db, checkpoint_id=None)
    assert pooled.n_matches == 2                      # both checkpoints pooled
    assert {r.combination_id for r in pooled.rows} == {a.id, b.id}

    just_cp1 = js.ladder_from_db(db, checkpoint_id=cp1.id)
    assert just_cp1.n_matches == 1                    # only cp1's match


def test_hide_removes_image_from_pool(db: Session) -> None:
    cp = Checkpoint(name="ck")
    a = _combo(db, "A", "a")
    b = _combo(db, "B", "b")
    db.add(cp)
    db.commit()
    grp = ComparisonGroup(origin=GroupOrigin.IMPORTED_BATCH, checkpoint_id=cp.id)
    db.add(grp)
    db.commit()
    from app.db.models import Generation

    g1 = Generation(combination_id=a.id, checkpoint_id=cp.id, comparison_group_id=grp.id, external_path="a.png")
    g2 = Generation(combination_id=b.id, checkpoint_id=cp.id, comparison_group_id=grp.id, external_path="b.png")
    db.add_all([g1, g2])
    db.commit()

    assert js.next_judgement(db, cp.id).mode == "pair"  # both judgeable
    gs.hide_generation(db, g1.id)
    j = js.next_judgement(db, cp.id)
    # g1 must never be served again (pool now has only g2 -> a single star, not a pair)
    served = {x.id for x in (j.a, j.b, j.single) if x is not None}
    assert g1.id not in served
    assert j.mode != "pair"


def test_requeue_with_new_seed_enqueues_job(db: Session) -> None:
    cp = Checkpoint(name="ck")
    a = _combo(db, "A", "a")
    db.add(cp)
    db.commit()
    from app.db.models import Generation

    g = Generation(combination_id=a.id, checkpoint_id=cp.id, seed=42, image_path="x.png")
    db.add(g)
    db.commit()

    job = gs.requeue_with_new_seed(db, g.id)
    assert job is not None
    assert job.type == JobType.GENERATE and job.status == JobStatus.QUEUED
    assert job.params["seed"] == -1                    # fresh random seed
    assert job.params["combination_id"] == a.id
    assert job.params["source_generation_id"] == g.id
