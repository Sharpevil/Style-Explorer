"""Uncertainty-targeted matchmaker + focus modes (in-memory)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import judging_service as js
from app.core import matchmaker as mm
from app.db.models import (
    Base,
    Checkpoint,
    Combination,
    ComparisonGroup,
    Generation,
    GroupOrigin,
)


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp = Checkpoint(name="ckpt")
        c1 = Combination(display_name="A", normalized_key="1:1", style_set_key="1")
        c2 = Combination(display_name="B", normalized_key="2:1", style_set_key="2")
        s.add_all([cp, c1, c2])
        s.commit()
        grp = ComparisonGroup(origin=GroupOrigin.GENERATED, checkpoint_id=cp.id, label="batch")
        s.add(grp)
        s.commit()
        g1 = Generation(combination_id=c1.id, checkpoint_id=cp.id, comparison_group_id=grp.id, image_path="a.png")
        g2 = Generation(combination_id=c2.id, checkpoint_id=cp.id, comparison_group_id=grp.id, image_path="b.png")
        s.add_all([g1, g2])
        s.commit()
        # a couple of matches so a ladder exists (rating + rd populated)
        js.record_match(s, g1.id, g2.id, "a")
        js.record_match(s, g1.id, g2.id, "a")
        s.cp_id, s.c1_id, s.c2_id, s.g1_id, s.g2_id = cp.id, c1.id, c2.id, g1.id, g2.id
        yield s


def test_candidates_with_rd(db: Session) -> None:
    cands = mm.candidates_with_rd(db, db.cp_id)
    assert len(cands) == 2
    for gen, rating, rd in cands:
        assert gen.image_path is not None
        assert gen.comparison_group_id is not None
        assert rating > 0 and rd > 0


def test_next_pair_uncertain_distinct_combos(db: Session) -> None:
    pair = mm.next_pair_uncertain(db, db.cp_id)
    assert pair is not None
    a, b = pair
    assert a.combination_id != b.combination_id
    assert {a.id, b.id} == {db.g1_id, db.g2_id}


def test_next_pair_uncertain_none_without_group(db: Session) -> None:
    empty = Session(create_engine("sqlite:///:memory:"))
    Base.metadata.create_all(empty.bind)
    cp = Checkpoint(name="x")
    empty.add(cp)
    empty.commit()
    assert mm.next_pair_uncertain(empty, cp.id) is None
    empty.close()


def test_firm_up_returns_list(db: Session) -> None:
    gens = mm.firm_up(db, db.cp_id, limit=10)
    assert isinstance(gens, list)
    assert len(gens) == 2
    assert all(isinstance(g, Generation) for g in gens)


def test_settle_top(db: Session) -> None:
    gens = mm.settle_top(db, db.cp_id, top_n=10)
    assert isinstance(gens, list)
    combo_ids = {g.combination_id for g in gens}
    assert db.c1_id in combo_ids  # the leader is in the top set
