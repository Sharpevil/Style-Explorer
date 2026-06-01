"""Combination keying, naming, and weight math."""
from __future__ import annotations

from app.core.combinations import (
    ComboStyleSpec,
    display_name,
    normalization_factor,
    normalized_key,
    style_set_key,
    total_style_lora_weight,
)


def test_normalized_key_is_order_independent() -> None:
    a = [ComboStyleSpec(3, 0.7), ComboStyleSpec(1, 1.0)]
    b = [ComboStyleSpec(1, 1.0), ComboStyleSpec(3, 0.7)]
    assert normalized_key(a) == normalized_key(b) == "1:1;3:0.7"


def test_normalized_key_differs_by_weight() -> None:
    assert normalized_key([ComboStyleSpec(1, 0.7)]) != normalized_key([ComboStyleSpec(1, 0.8)])


def test_normalized_key_folds_in_uniform_weight() -> None:
    # a uniform (Dial-In) weight is distinct from the base AND from a same-valued multiplier
    base = normalized_key([ComboStyleSpec(1, 1.0)])
    uniform = normalized_key([ComboStyleSpec(1, 1.0, uniform_weight=0.8)])
    mult = normalized_key([ComboStyleSpec(1, 0.8)])
    assert base != uniform != mult
    assert uniform == "1:1=0.8"
    # two different uniform levels are different combinations
    assert normalized_key([ComboStyleSpec(1, 1.0, uniform_weight=0.5)]) != uniform


def test_style_set_key_ignores_weights() -> None:
    a = [ComboStyleSpec(3, 0.7), ComboStyleSpec(1, 0.2)]
    b = [ComboStyleSpec(1, 9.9), ComboStyleSpec(3, 1.0)]
    assert style_set_key(a) == style_set_key(b) == "1,3"


def test_display_name_variants() -> None:
    one = [ComboStyleSpec(1, 1.0, "wlop"), ComboStyleSpec(2, 1.0, "studio ghibli")]
    assert display_name(one) == "wlop + studio ghibli"
    shared = [ComboStyleSpec(1, 0.7, "wlop"), ComboStyleSpec(2, 0.7, "studio ghibli")]
    assert display_name(shared) == "wlop + studio ghibli @0.7"
    mixed = [ComboStyleSpec(1, 0.8, "wlop"), ComboStyleSpec(2, 1.2, "artgerm")]
    assert display_name(mixed) == "wlop@0.8 + artgerm@1.2"


def test_total_style_lora_weight_excludes_sliders() -> None:
    # (is_style_lora, weight)
    loras = [(True, 0.8), (True, -0.5), (False, 2.0)]  # slider excluded
    assert total_style_lora_weight(loras) == 1.3


def test_normalization_factor() -> None:
    assert normalization_factor(1.3, target=1.0) == 1.0 / 1.3
    assert normalization_factor(0.0) == 1.0
