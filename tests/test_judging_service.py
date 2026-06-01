"""Judging backend: matchmaker, recording, and ladder-from-DB (in-memory)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import judging_service as js
from app.db.models import (
    Base,
    Checkpoint,
    Combination,
    ComparisonGroup,
    Generation,
    GenSource,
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
        s.cp_id, s.c1_id, s.c2_id, s.g1_id, s.g2_id = cp.id, c1.id, c2.id, g1.id, g2.id
        yield s


def test_next_pair_returns_two_distinct_combos(db: Session) -> None:
    pair = js.next_pair(db, db.cp_id)
    assert pair is not None
    a, b = pair
    assert a.combination_id != b.combination_id


def test_record_match_and_ladder_orders_winner_first(db: Session) -> None:
    # combo A (g1) beats combo B (g2) several times
    for _ in range(5):
        js.record_match(db, db.g1_id, db.g2_id, "a")
    view = js.ladder_from_db(db, checkpoint_id=db.cp_id)
    assert view.n_matches == 5
    assert view.rows[0].combination_id == db.c1_id  # winner on top
    assert view.rows[0].rating > view.rows[-1].rating


def test_record_star_feeds_ladder(db: Session) -> None:
    js.record_star(db, db.g1_id, 5)
    js.record_star(db, db.g2_id, 1)
    view = js.ladder_from_db(db, checkpoint_id=db.cp_id, include_stars=True)
    top = view.rows[0]
    assert top.combination_id == db.c1_id
    assert top.n_stars == 1 and top.seeded_from_stars


def test_veto_style_set_excludes_from_ladder(db: Session) -> None:
    js.record_match(db, db.g1_id, db.g2_id, "a")
    js.record_veto(db, combination_id=db.c2_id, scope="style_set", checkpoint_id=db.cp_id)
    view = js.ladder_from_db(db, checkpoint_id=db.cp_id)
    ids = {r.combination_id for r in view.rows}
    assert db.c2_id not in ids
    assert db.c1_id in ids


def test_undo_last_judgement(db: Session) -> None:
    js.record_match(db, db.g1_id, db.g2_id, "a")
    assert js.undo_last_judgement(db) == "match"
    assert js.ladder_from_db(db, checkpoint_id=db.cp_id).n_matches == 0


def test_source_filter_separates_generated_and_imported() -> None:
    """The Play source toggle: judging can be restricted to in-app generated images
    or to imported images, and each pool resolves independently."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp = Checkpoint(name="ck")
        gen_combos = [Combination(display_name=f"G{i}", normalized_key=f"g{i}", style_set_key=f"g{i}") for i in range(2)]
        imp_combos = [Combination(display_name=f"I{i}", normalized_key=f"i{i}", style_set_key=f"i{i}") for i in range(2)]
        s.add_all([cp, *gen_combos, *imp_combos])
        s.commit()
        gen_grp = ComparisonGroup(origin=GroupOrigin.GENERATED, checkpoint_id=cp.id, label="gen")
        imp_grp = ComparisonGroup(origin=GroupOrigin.IMPORTED_BATCH, checkpoint_id=cp.id, label="imp")
        s.add_all([gen_grp, imp_grp])
        s.commit()
        for c in gen_combos:
            s.add(Generation(combination_id=c.id, checkpoint_id=cp.id, comparison_group_id=gen_grp.id,
                             image_path=f"{c.id}.png", source=GenSource.GENERATED))
        for c in imp_combos:
            s.add(Generation(combination_id=c.id, checkpoint_id=cp.id, comparison_group_id=imp_grp.id,
                             external_path=fr"C:\imgs\{c.id}.png", source=GenSource.IMPORTED))
        s.commit()

        counts = js.ready_source_counts(s, cp.id)
        assert counts["generated"] == 2 and counts["imported"] == 2

        # a generated-only pair only draws generated combos
        gen_ids = {c.id for c in gen_combos}
        pair_g = js.next_judgement(s, cp.id, source=GenSource.GENERATED)
        assert pair_g.mode == "pair"
        assert pair_g.a.combination_id in gen_ids and pair_g.b.combination_id in gen_ids

        # an imported-only pair only draws imported combos
        imp_ids = {c.id for c in imp_combos}
        pair_i = js.next_judgement(s, cp.id, source=GenSource.IMPORTED)
        assert pair_i.mode == "pair"
        assert pair_i.a.combination_id in imp_ids and pair_i.b.combination_id in imp_ids


def test_checkpoint_with_ready_images_respects_source() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp_gen = Checkpoint(name="gen-ck")
        cp_imp = Checkpoint(name="imp-ck")
        s.add_all([cp_gen, cp_imp])
        s.commit()
        s.add(Generation(checkpoint_id=cp_gen.id, image_path="g.png", source=GenSource.GENERATED))
        s.add(Generation(checkpoint_id=cp_imp.id, external_path=r"C:\x\i.png", source=GenSource.IMPORTED))
        s.commit()
        assert js.checkpoint_with_ready_images(s, source=GenSource.GENERATED) == cp_gen.id
        assert js.checkpoint_with_ready_images(s, source=GenSource.IMPORTED) == cp_imp.id


def test_in_place_imported_images_are_judgeable() -> None:
    """Imported-in-place images have external_path but no image_path; they must
    still be judgeable (regression: 'ready' filtered on image_path only)."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp = Checkpoint(name="ck")
        c1 = Combination(display_name="A", normalized_key="1", style_set_key="1")
        c2 = Combination(display_name="B", normalized_key="2", style_set_key="2")
        s.add_all([cp, c1, c2])
        s.commit()
        grp = ComparisonGroup(origin=GroupOrigin.IMPORTED_BATCH, checkpoint_id=cp.id, label="imp")
        s.add(grp)
        s.commit()
        s.add(Generation(combination_id=c1.id, checkpoint_id=cp.id,
                         comparison_group_id=grp.id, external_path=r"C:\imgs\a.png"))
        s.add(Generation(combination_id=c2.id, checkpoint_id=cp.id,
                         comparison_group_id=grp.id, external_path=r"C:\imgs\b.png"))
        s.commit()

        assert js.checkpoint_with_ready_images(s) == cp.id
        assert js.next_judgement(s, cp.id).mode == "pair"  # judgeable despite no image_path
