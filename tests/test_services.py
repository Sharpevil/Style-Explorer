"""DB-backed service layer: styles, combinations, resolution, assembly."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.assembly import assemble_for
from app.core.combination_service import (
    StyleWeightInput,
    build_combination,
    resolve_combination,
)
from app.core.style_service import commit_block, create_style
from app.db.models import Base, Checkpoint, Lora, LoraKind, SlotType


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        # registry: one style LoRA (by alias) + one slider/effect LoRA
        s.add(Lora(name="wlop_xl_v1", alias="wlop_xl", kind=LoraKind.STYLE))
        s.add(Lora(name="lineweight_slider", alias="lineweight", kind=LoraKind.SLIDER_EFFECT))
        s.commit()
        yield s


def test_create_style_parses_and_links_slots(db: Session) -> None:
    up = create_style(db, "wlop, <lora:wlop_xl:0.8>, (intricate:1.1)")
    assert up.created
    style = up.style
    assert style.name == "wlop"
    assert len(style.slots) == 2
    lora_slot = next(s for s in style.slots if s.slot_type == SlotType.LORA)
    assert lora_slot.lora_id is not None  # linked by alias
    # dedupe by normalized text (case + underscore folding)
    again = create_style(db, "WLOP, <lora:wlop_xl:0.8>, (Intricate:1.1)")
    assert not again.created and again.style.id == style.id


def test_commit_block(db: Session) -> None:
    ups = commit_block(db, ["wlop", "studio ghibli", "wlop"])  # dup folded
    created = [u for u in ups if u.created]
    assert len(created) == 2


def test_build_combination_dedupes_by_normalized_key(db: Session) -> None:
    a = create_style(db, "wlop").style
    b = create_style(db, "studio ghibli").style
    c1 = build_combination(db, [StyleWeightInput(a.id, 0.7), StyleWeightInput(b.id, 1.0)])
    assert c1.created
    # same set+weights, different order -> dedupe
    c2 = build_combination(db, [StyleWeightInput(b.id, 1.0), StyleWeightInput(a.id, 0.7)])
    assert not c2.created and c2.combination.id == c1.combination.id
    assert "wlop" in c1.combination.display_name


def test_resolve_combination_renders_and_totals_style_lora(db: Session) -> None:
    s_style = create_style(db, "wlop, <lora:wlop_xl:0.8>").style
    s_slider = create_style(db, "lines, <lora:lineweight:2.0>").style
    combo = build_combination(
        db, [StyleWeightInput(s_style.id, 0.5), StyleWeightInput(s_slider.id, 1.0)]
    ).combination
    resolved = resolve_combination(db, combo)
    # style LoRA weight scaled by 0.5 multiplier; slider excluded from the total
    assert resolved.total_style_lora_weight == pytest.approx(0.4)
    joined = " | ".join(resolved.style_fragments)
    assert "<lora:wlop_xl:0.4>" in joined
    assert "<lora:lineweight:2>" in joined  # rendered but not counted


def test_resolve_combination_uniform_weight_reweights_loras_and_tags(db: Session) -> None:
    # A style with a pre-weighted lora, a bare tag, and a weighted tag.
    style = create_style(db, "<lora:wlop_xl:1> wlop, (intricate:1.2)").style
    combo = build_combination(
        db, [StyleWeightInput(style.id, uniform_weight=0.8)]
    ).combination
    resolved = resolve_combination(db, combo)
    frag = resolved.style_fragments[0]
    # every weight-bearing element flattened to 0.8; bare tag wrapped
    assert "<lora:wlop_xl:0.8>" in frag
    assert "(wlop:0.8)" in frag
    assert "(intricate:0.8)" in frag
    # the style-LoRA total uses the uniform value, not the authored 1.0
    assert resolved.total_style_lora_weight == pytest.approx(0.8)


def test_build_combination_uniform_weight_is_a_distinct_combo(db: Session) -> None:
    style = create_style(db, "wlop, <lora:wlop_xl:0.8>").style
    base = build_combination(db, [StyleWeightInput(style.id, 1.0)])
    uni = build_combination(db, [StyleWeightInput(style.id, uniform_weight=0.8)])
    assert uni.created and uni.combination.id != base.combination.id
    # round-trip: the stored uniform_weight drives resolution
    assert resolve_combination(db, uni.combination).style_fragments[0].count(":0.8") >= 1


def test_assemble_for_layers_everything(db: Session) -> None:
    cp = Checkpoint(name="sd\\test.safetensors", default_positive="masterpiece", default_negative="lowres")
    db.add(cp)
    db.commit()
    style = create_style(db, "wlop, <lora:wlop_xl:0.8>").style
    combo = build_combination(db, [StyleWeightInput(style.id, 1.0)]).combination
    from app.core.subject_service import create_subject

    subj = create_subject(db, name="forest", positive_content="1girl, forest", negative_content="blurry")

    res = assemble_for(db, checkpoint_id=cp.id, combination_id=combo.id, subject_id=subj.id)
    assert res.prompt.positive == "masterpiece, wlop, <lora:wlop_xl:0.8>, 1girl, forest"
    assert res.prompt.negative == "lowres, blurry"
