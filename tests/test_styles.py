"""Style parsing, normalization, re-rendering, and bulk-block split."""
from __future__ import annotations

from app.core.styles import (
    SLOT_LORA,
    SLOT_WEIGHTED_TAG,
    normalize_style_text,
    parse_style,
    recognized_weights,
    render_style,
    set_uniform_weight,
    split_style_block,
    split_top_level,
)


def test_parse_lora_and_tag_slots() -> None:
    tmpl = "wlop, <lora:wlop_xl:0.8>, (intricate details:1.1), <lora:noweight>"
    slots = parse_style(tmpl)
    assert len(slots) == 3
    assert slots[0].slot_type == SLOT_LORA and slots[0].token == "wlop_xl" and slots[0].weight == 0.8
    assert slots[1].slot_type == SLOT_WEIGHTED_TAG and slots[1].token == "intricate details"
    assert slots[1].weight == 1.1
    # LoRA without explicit weight defaults to 1.0
    assert slots[2].slot_type == SLOT_LORA and slots[2].token == "noweight" and slots[2].weight == 1.0


def test_render_style_applies_multiplier_and_overrides() -> None:
    tmpl = "artistx, <lora:foo_xl:0.8>, (detailed:1.2)"
    # multiplier scales both slots
    assert render_style(tmpl, multiplier=0.5) == "artistx, <lora:foo_xl:0.4>, (detailed:0.6)"
    # override wins for slot index 1 (the tag), multiplier still applies to slot 0
    out = render_style(tmpl, multiplier=2.0, slot_overrides={1: 1.0})
    assert out == "artistx, <lora:foo_xl:1.6>, (detailed:1)"


def test_render_roundtrips_when_unchanged() -> None:
    tmpl = "wlop, <lora:wlop_xl:0.8>, (intricate:1.1)"
    assert render_style(tmpl, multiplier=1.0) == tmpl


def test_normalize_style_text_folds_cosmetics() -> None:
    a = normalize_style_text("WLOP,  Studio_Ghibli")
    b = normalize_style_text("wlop, studio ghibli")
    assert a == b == "wlop, studio ghibli"


def test_split_top_level_respects_brackets() -> None:
    # pipes inside <> and () must not split
    s = "a, <lora:x:0.8>|b, (c|d:1.1)|e"
    assert split_top_level(s, "|") == ["a, <lora:x:0.8>", "b, (c|d:1.1)", "e"]


def test_split_style_block_basic() -> None:
    block = "{wlop|studio ghibli, soft|<lora:foo:0.7>}"
    assert split_style_block(block) == ["wlop", "studio ghibli, soft", "<lora:foo:0.7>"]


def test_split_style_block_strips_dp_weight_prefix() -> None:
    block = "{3::wlop|1.5::greg rutkowski|artgerm}"
    assert split_style_block(block) == ["wlop", "greg rutkowski", "artgerm"]


def test_split_style_block_leaves_multiple_blocks_intact() -> None:
    # "{a}|{b}" is two top-level blocks, not one wrapper -> don't strip outer braces
    assert split_style_block("{a}|{b}") == ["{a}", "{b}"]


def test_split_style_block_handles_whitespace_and_newlines() -> None:
    block = "{\n  wlop |\n  studio ghibli |\n  artgerm\n}"
    assert split_style_block(block) == ["wlop", "studio ghibli", "artgerm"]


# --------------------------------------------------------------------------- #
# Uniform reweighting (Dial-In): set every lora + tag to the same value.
# --------------------------------------------------------------------------- #
def test_set_uniform_weight_lora_and_bare_tag() -> None:
    # the canonical example from the design directive
    assert set_uniform_weight("<lora:MyLora:1> my_lora", 0.8) == "<lora:MyLora:0.8> (my_lora:0.8)"


def test_set_uniform_weight_wraps_bare_tags_across_segments() -> None:
    out = set_uniform_weight("wlop, dramatic lighting, <lora:x:1>", 0.8)
    assert out == "(wlop:0.8), (dramatic lighting:0.8), <lora:x:0.8>"


def test_set_uniform_weight_replaces_existing_tag_weight() -> None:
    # an already-parenthesised/weighted tag has its weight replaced, not nested
    assert set_uniform_weight("(masterpiece:1.2)", 0.8) == "(masterpiece:0.8)"
    assert set_uniform_weight("(masterpiece)", 0.8) == "(masterpiece:0.8)"


def test_set_uniform_weight_lora_without_weight_gets_one() -> None:
    assert set_uniform_weight("<lora:foo>", 0.5) == "<lora:foo:0.5>"


def test_set_uniform_weight_formats_one_cleanly() -> None:
    assert set_uniform_weight("<lora:foo:0.8> bar", 1.0) == "<lora:foo:1> (bar:1)"


def test_recognized_weights_reports_loras_and_weighted_tags() -> None:
    labels = recognized_weights("wlop, <lora:wlop_xl:0.8>, (intricate:1.1)")
    kinds = {(lab.kind, lab.token, lab.weight) for lab in labels}
    assert ("lora", "wlop_xl", 0.8) in kinds
    assert ("tag", "intricate", 1.1) in kinds
    # the bare tag "wlop" is implicit-1.0 and not reported
    assert all(lab.token != "wlop" for lab in labels)
