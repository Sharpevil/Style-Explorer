"""Insight dashboard core: cross-checkpoint roll-up, ingredient stats, vetoes.

Hermetic, in-memory; mirrors the fixture style of ``test_judging_service.py``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import insights, judging_service as js
from app.db.models import (
    Base,
    Checkpoint,
    Combination,
    CombinationStyle,
    ComparisonGroup,
    Generation,
    GroupOrigin,
    Style,
    Veto,
    VetoScope,
)


def _style(name: str) -> Style:
    return Style(name=name, template_text=name, normalized_text=name)


def _combo(name: str, key: str, styles: list[Style]) -> Combination:
    c = Combination(display_name=name, normalized_key=key, style_set_key=key)
    c.styles = [CombinationStyle(style_id=s.id, weight_multiplier=1.0) for s in styles]
    return c


def _gen(combo: Combination, cp: Checkpoint, grp: ComparisonGroup, path: str) -> Generation:
    return Generation(
        combination_id=combo.id,
        checkpoint_id=cp.id,
        comparison_group_id=grp.id,
        image_path=path,
    )


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        # Two checkpoints.
        cp1 = Checkpoint(name="cp1")
        cp2 = Checkpoint(name="cp2")
        # Shared style "shared" recurs in X and Y; "extra" only in Y.
        st_shared = _style("shared")
        st_x = _style("solo_x")
        st_y = _style("solo_y")
        s.add_all([cp1, cp2, st_shared, st_x, st_y])
        s.commit()

        # X = shared + solo_x ; Y = shared + solo_y ; Z = solo_y only.
        cX = _combo("X", "kx", [st_shared, st_x])
        cY = _combo("Y", "ky", [st_shared, st_y])
        cZ = _combo("Z", "kz", [st_y])
        s.add_all([cX, cY, cZ])
        s.commit()

        grp1 = ComparisonGroup(origin=GroupOrigin.GENERATED, checkpoint_id=cp1.id, label="b1")
        grp2 = ComparisonGroup(origin=GroupOrigin.GENERATED, checkpoint_id=cp2.id, label="b2")
        s.add_all([grp1, grp2])
        s.commit()

        # Generations per checkpoint for each combo.
        gens = {}
        for cp, grp, suffix in ((cp1, grp1, "1"), (cp2, grp2, "2")):
            for combo, tag in ((cX, "x"), (cY, "y"), (cZ, "z")):
                g = _gen(combo, cp, grp, f"{tag}{suffix}.png")
                s.add(g)
                gens[(combo.id, cp.id)] = g
        s.commit()

        s.cp1_id, s.cp2_id = cp1.id, cp2.id
        s.cX_id, s.cY_id, s.cZ_id = cX.id, cY.id, cZ.id
        s.st_shared_id = st_shared.id
        s.gens = {k: g.id for k, g in gens.items()}
        yield s


def test_cross_checkpoint_specialist_and_lens_ordering(db: Session) -> None:
    # cp1: X is the runaway spike (beats Y and Z every time); Y edges out Z.
    for _ in range(10):
        js.record_match(db, db.gens[(db.cX_id, db.cp1_id)], db.gens[(db.cY_id, db.cp1_id)], "a")
        js.record_match(db, db.gens[(db.cX_id, db.cp1_id)], db.gens[(db.cZ_id, db.cp1_id)], "a")
        js.record_match(db, db.gens[(db.cY_id, db.cp1_id)], db.gens[(db.cZ_id, db.cp1_id)], "a")
    # cp2: X collapses to the bottom (loses to both); Y is solid (beats X and Z).
    for _ in range(10):
        js.record_match(db, db.gens[(db.cY_id, db.cp2_id)], db.gens[(db.cX_id, db.cp2_id)], "a")
        js.record_match(db, db.gens[(db.cZ_id, db.cp2_id)], db.gens[(db.cX_id, db.cp2_id)], "a")
        js.record_match(db, db.gens[(db.cY_id, db.cp2_id)], db.gens[(db.cZ_id, db.cp2_id)], "a")

    avg_rows = insights.cross_checkpoint_rollup(db, lens="average")
    by_id = {r["combination_id"]: r for r in avg_rows}

    # X appears on both checkpoints with a large spike-to-floor gap -> specialist.
    assert by_id[db.cX_id]["n_checkpoints"] == 2
    assert by_id[db.cX_id]["specialist"] is True
    # Its per-checkpoint breakdown carries both checkpoint names.
    assert set(by_id[db.cX_id]["per_checkpoint"].keys()) == {"cp1", "cp2"}
    # X swings hardest between checkpoints; Y is steadier than X.
    assert by_id[db.cX_id]["consistency"] > by_id[db.cY_id]["consistency"]

    # Average lens leads with the highest mean (Y), and X (the spiky specialist)
    # outranks the steady-but-weaker Z on average.
    avg_order = [r["combination_id"] for r in avg_rows]
    assert avg_order[0] == db.cY_id
    assert avg_order.index(db.cX_id) < avg_order.index(db.cZ_id)

    consistent_rows = insights.cross_checkpoint_rollup(db, lens="consistent")
    consistent_order = [r["combination_id"] for r in consistent_rows]
    # Consistent lens leads with the highest-floor combination.
    top_floor = max(r["floor"] for r in consistent_rows)
    assert consistent_rows[0]["floor"] == top_floor
    # The two lenses genuinely disagree: under "consistent", X's wide spread sinks
    # it *below* the steadier Z (which beat it under "average").
    assert avg_order != consistent_order
    assert consistent_order.index(db.cZ_id) < consistent_order.index(db.cX_id)


def test_ingredient_recurrence_and_co_occurrence(db: Session) -> None:
    # Rate everything on cp1 so all three combos land on the ladder.
    for _ in range(3):
        js.record_match(db, db.gens[(db.cX_id, db.cp1_id)], db.gens[(db.cY_id, db.cp1_id)], "a")
        js.record_match(db, db.gens[(db.cY_id, db.cp1_id)], db.gens[(db.cZ_id, db.cp1_id)], "a")

    rows = insights.ingredient_stats(db, checkpoint_id=db.cp1_id)
    by_id = {r["style_id"]: r for r in rows}

    # "shared" is in X and Y -> recurrence >= 2.
    assert by_id[db.st_shared_id]["recurrence"] >= 2
    # It co-occurs with the solo styles of X and Y.
    assert by_id[db.st_shared_id]["co_occurs_with"]
    # best_combo is a real display name from a rated combination.
    assert by_id[db.st_shared_id]["best_combo"] in {"X", "Y"}


def test_ingredient_pooled_across_checkpoints(db: Session) -> None:
    js.record_match(db, db.gens[(db.cX_id, db.cp1_id)], db.gens[(db.cY_id, db.cp1_id)], "a")
    js.record_match(db, db.gens[(db.cX_id, db.cp2_id)], db.gens[(db.cY_id, db.cp2_id)], "a")
    pooled = insights.ingredient_stats(db, checkpoint_id=None)
    by_id = {r["style_id"]: r for r in pooled}
    # A combo present on both ladders is counted once (not double).
    assert by_id[db.st_shared_id]["recurrence"] == 2


def test_active_vetoes_and_remove(db: Session) -> None:
    veto = js.record_veto(
        db, combination_id=db.cZ_id, scope="style_set", checkpoint_id=db.cp1_id, reason="too noisy"
    )
    assert veto is not None

    rows = insights.list_active_vetoes(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == veto.id
    assert row["scope"] == "style_set"
    assert row["label"] == "Z"  # style_set_key resolved to a combo display name
    assert row["checkpoint"] == "cp1"
    assert row["reason"] == "too noisy"

    assert insights.remove_veto(db, veto.id) is True
    assert insights.list_active_vetoes(db) == []
    assert insights.remove_veto(db, veto.id) is False  # already gone


def test_active_veto_exact_combination_and_all_checkpoints(db: Session) -> None:
    v = Veto(scope=VetoScope.EXACT_COMBINATION, combination_id=db.cX_id, checkpoint_id=None)
    db.add(v)
    db.commit()
    rows = insights.list_active_vetoes(db)
    assert len(rows) == 1
    assert rows[0]["label"] == "X"
    assert rows[0]["checkpoint"] == "all checkpoints"
    assert rows[0]["scope"] == "exact_combination"
