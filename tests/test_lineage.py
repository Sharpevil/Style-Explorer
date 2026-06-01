"""Combination lineage helpers (app.core.lineage): family root, family tree, diff."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.combination_service import StyleWeightInput, build_combination
from app.core.lineage import build_family, family_root, lineage_diff
from app.core.style_service import create_style
from app.db.models import Base, Lora, LoraKind


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Lora(name="wlop_xl_v1", alias="wlop_xl", kind=LoraKind.STYLE))
        s.commit()
        yield s


def _two_styles(db: Session):
    a = create_style(db, "wlop, <lora:wlop_xl:0.8>").style
    b = create_style(db, "studio ghibli").style
    return a, b


def test_family_root_and_tree(db: Session) -> None:
    a, b = _two_styles(db)
    parent = build_combination(
        db, [StyleWeightInput(a.id, 0.8), StyleWeightInput(b.id, 1.0)]
    ).combination
    child = build_combination(
        db,
        [StyleWeightInput(a.id, 0.5), StyleWeightInput(b.id, 1.0)],  # changed weight on `a`
        parent_combination_id=parent.id,
    ).combination
    assert child.parent_combination_id == parent.id

    # family_root walks up to the topmost ancestor from either end
    assert family_root(db, child.id).id == parent.id
    assert family_root(db, parent.id).id == parent.id
    assert family_root(db, 99999) is None

    # build_family from the child still yields the whole family (rooted at parent)
    fam = build_family(db, child.id)
    assert fam is not None
    assert fam["combination"].id == parent.id
    child_ids = {c["combination"].id for c in fam["children"]}
    assert child.id in child_ids


def test_lineage_diff_flags_changed_weight(db: Session) -> None:
    a, b = _two_styles(db)
    parent = build_combination(
        db, [StyleWeightInput(a.id, 0.8), StyleWeightInput(b.id, 1.0)]
    ).combination
    child = build_combination(
        db,
        [StyleWeightInput(a.id, 0.5), StyleWeightInput(b.id, 1.0)],
        parent_combination_id=parent.id,
    ).combination

    rows = lineage_diff(db, parent, child)
    by_style = {r["style_id"]: r for r in rows}

    # style `a` weight changed 0.8 -> 0.5
    ra = by_style[a.id]
    assert ra["changed"] is True
    assert ra["status"] == "changed"
    assert ra["parent_weight"] == pytest.approx(0.8)
    assert ra["child_weight"] == pytest.approx(0.5)
    assert ra["name"] == "wlop"

    # style `b` unchanged
    rb = by_style[b.id]
    assert rb["changed"] is False
    assert rb["status"] == "unchanged"


def test_lineage_diff_flags_added_and_removed(db: Session) -> None:
    a, b = _two_styles(db)
    c = create_style(db, "cyberpunk").style
    parent = build_combination(
        db, [StyleWeightInput(a.id, 1.0), StyleWeightInput(b.id, 1.0)]
    ).combination
    # child drops `b`, adds `c`
    child = build_combination(
        db,
        [StyleWeightInput(a.id, 1.0), StyleWeightInput(c.id, 0.7)],
        parent_combination_id=parent.id,
    ).combination

    by_style = {r["style_id"]: r for r in lineage_diff(db, parent, child)}
    assert by_style[b.id]["status"] == "removed" and by_style[b.id]["changed"] is True
    assert by_style[c.id]["status"] == "added" and by_style[c.id]["changed"] is True
    assert by_style[a.id]["status"] == "unchanged"
