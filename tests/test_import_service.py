"""DB-backed cold-start import service tests (hermetic in-memory SQLite)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.import_service import (
    import_texts,
    match_styles,
    strip_scaffold,
)
from app.core.style_service import create_style
from app.db.models import (
    Base,
    Checkpoint,
    Combination,
    ComparisonGroup,
    GenSource,
    Generation,
)


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _checkpoint(db: Session, **kw) -> Checkpoint:
    cp = Checkpoint(name=kw.pop("name", "sd\\test.safetensors"), **kw)
    db.add(cp)
    db.commit()
    return cp


def _params(positive: str, *, seed: int = 12345) -> str:
    return (
        f"{positive}\n"
        f"Steps: 30, Sampler: DPM++ 2M, Schedule type: Karras, CFG scale: 6.0, "
        f"Seed: {seed}, Size: 512x512, Model: gemCollection_sapphire"
    )


def test_match_styles_segment_boundary(db: Session) -> None:
    create_style(db, "wlop")
    create_style(db, "studio ghibli")
    matched, unmatched = match_styles(db, "wlop, studio ghibli, 1girl")
    assert len(matched) == 2
    assert unmatched == ["1girl"]


def test_match_styles_multi_segment_run(db: Session) -> None:
    # A two-segment style only matches as a contiguous run.
    create_style(db, "greg rutkowski, dramatic lighting")
    matched, unmatched = match_styles(
        db, "greg rutkowski, dramatic lighting, 1girl"
    )
    assert len(matched) == 1
    assert unmatched == ["1girl"]
    # Broken run -> no match for the multi-segment style.
    matched2, unmatched2 = match_styles(db, "greg rutkowski, 1girl, dramatic lighting")
    assert matched2 == []
    assert set(unmatched2) == {"greg rutkowski", "1girl", "dramatic lighting"}


def test_strip_scaffold_removes_default_prefix(db: Session) -> None:
    cp = _checkpoint(db, default_positive="masterpiece, best quality")
    stripped = strip_scaffold("masterpiece, best quality, wlop, 1girl", cp)
    assert stripped == "wlop, 1girl"
    # No checkpoint default -> unchanged.
    assert strip_scaffold("wlop, 1girl", None) == "wlop, 1girl"


def test_import_texts_unrelated(db: Session) -> None:
    cp = _checkpoint(db)
    create_style(db, "wlop")
    create_style(db, "studio ghibli")

    result = import_texts(
        db,
        raw_texts=[_params("wlop, studio ghibli, 1girl")],
        checkpoint_id=cp.id,
        batch_type="unrelated",
    )

    assert len(result.items) == 1
    item = result.items[0]
    assert len(item.matched_style_ids) == 2
    assert "1girl" in item.unmatched_segments
    assert "1girl" in result.all_unmatched
    assert result.created_combinations == 1
    assert result.matched_count == 1
    assert result.comparison_group_ids == []  # unrelated -> no groups

    # A combination was created from the two matched styles.
    combo = db.get(Combination, item.combination_id)
    assert combo is not None
    assert len(combo.styles) == 2

    # The generation row is an IMPORTED source carrying parsed metadata.
    gen = db.get(Generation, item.generation_id)
    assert gen.source == GenSource.IMPORTED
    assert gen.combination_id == item.combination_id
    assert gen.checkpoint_id == cp.id
    assert gen.seed == 12345
    assert gen.width == 512 and gen.height == 512
    assert gen.full_positive == "wlop, studio ghibli, 1girl"
    assert gen.raw_metadata is not None
    assert gen.comparison_group_id is None
    assert gen.image_path is None


def test_import_texts_comparable_creates_group(db: Session) -> None:
    cp = _checkpoint(db)
    create_style(db, "wlop")
    create_style(db, "studio ghibli")

    result = import_texts(
        db,
        raw_texts=[
            _params("wlop, 1girl", seed=1),
            _params("studio ghibli, 1girl", seed=2),
        ],
        checkpoint_id=cp.id,
        batch_type="comparable",
    )

    assert len(result.comparison_group_ids) == 1
    assert db.scalar(select(func.count()).select_from(ComparisonGroup)) == 1
    group_id = result.comparison_group_ids[0]
    group = db.get(ComparisonGroup, group_id)
    assert group.checkpoint_id == cp.id

    gens = list(db.scalars(select(Generation)))
    assert len(gens) == 2
    assert all(g.comparison_group_id == group_id for g in gens)
    assert all(g.source == GenSource.IMPORTED for g in gens)
    # "1girl" appears in both but is deduped in the global unmatched list.
    assert result.all_unmatched.count("1girl") == 1


def test_import_strips_scaffold_before_matching(db: Session) -> None:
    cp = _checkpoint(db, default_positive="masterpiece, best quality")
    create_style(db, "wlop")

    result = import_texts(
        db,
        raw_texts=[_params("masterpiece, best quality, wlop, 1girl")],
        checkpoint_id=cp.id,
        batch_type="unrelated",
    )
    item = result.items[0]
    assert len(item.matched_style_ids) == 1
    # Scaffold segments are gone; only "1girl" remains unmatched.
    assert item.unmatched_segments == ["1girl"]
