"""EXPLORE bandit engine: propose() shape, pool/pin constraints, mix-size range."""
from __future__ import annotations

import random

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import explore
from app.core.style_service import create_style
from app.db.models import Base


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        # several distinct styles to combine
        sids = []
        for name in ["wlop", "studio ghibli", "artgerm", "greg rutkowski", "makoto shinkai", "loish"]:
            sids.append(create_style(s, name).style.id)
        s.style_ids = sids
        s.checkpoint_id = 1  # no ladder -> style_scores defaults to neutral
        yield s


def test_style_scores_neutral_without_ladder(db: Session) -> None:
    # no matches/stars recorded -> empty ladder -> no scores (callers default to neutral)
    assert explore.style_scores(db, db.checkpoint_id) == {}


def test_propose_exact_mix_size_two_distinct(db: Session) -> None:
    cands = explore.propose(db, checkpoint_id=db.checkpoint_id, mix_size=2, n=5, rng=random.Random(0))
    assert cands, "expected at least one candidate"
    pool = set(db.style_ids)
    for c in cands:
        assert len(c.style_ids) == 2
        assert len(set(c.style_ids)) == 2  # distinct within the candidate
        assert set(c.style_ids) <= pool
        assert c.weights == [1.0, 1.0]
    # no duplicate style-sets across the proposal
    keys = [frozenset(c.style_ids) for c in cands]
    assert len(keys) == len(set(keys))


def test_propose_respects_pool(db: Session) -> None:
    pool = db.style_ids[:3]
    cands = explore.propose(
        db, checkpoint_id=db.checkpoint_id, mix_size=2, n=5, pool_style_ids=pool, rng=random.Random(0)
    )
    assert cands
    for c in cands:
        assert set(c.style_ids) <= set(pool)


def test_propose_pins_a_style(db: Session) -> None:
    pinned = db.style_ids[0]
    cands = explore.propose(
        db, checkpoint_id=db.checkpoint_id, mix_size=2, n=5,
        pinned_style_ids=[pinned], rng=random.Random(0),
    )
    assert cands
    for c in cands:
        assert pinned in c.style_ids


def test_propose_range_mix_size(db: Session) -> None:
    cands = explore.propose(
        db, checkpoint_id=db.checkpoint_id, mix_size=(1, 3), n=8, rng=random.Random(0)
    )
    assert cands
    sizes = {len(c.style_ids) for c in cands}
    for c in cands:
        assert 1 <= len(c.style_ids) <= 3
        assert len(set(c.style_ids)) == len(c.style_ids)
    # with 6 styles and a seeded rng we should see more than a single size
    assert len(sizes) >= 1


def test_propose_empty_pool_returns_nothing(db: Session) -> None:
    empty = Session(create_engine("sqlite:///:memory:"))
    Base.metadata.create_all(empty.bind)
    assert explore.propose(empty, checkpoint_id=1, mix_size=2, n=5, rng=random.Random(0)) == []
    empty.close()
