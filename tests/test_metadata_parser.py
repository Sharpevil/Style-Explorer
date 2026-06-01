"""Pure A1111/Forge ``parameters`` metadata parser tests."""
from __future__ import annotations

from app.core.metadata_parser import (
    parse_a1111_parameters,
    split_params_line,
)

# Real Forge file with NO negative-prompt line (verbatim from the validated sample).
REAL_NO_NEGATIVE = (
    "lazypos, adult, mature, masterpiece, best quality, good quality, newest, "
    "highres, absurdres, realistic, raytracing, ambient occlusion, best quality, "
    "very awa, dynamic, cinematic, depth of field\n"
    "Steps: 30, Sampler: DPM++ 2M, Schedule type: Karras, CFG scale: 6.0, "
    "Seed: 12345, Size: 512x512, Model hash: a8064ffe2e, Model: gemCollection_sapphire, "
    'TI: "lazypos, lazypos", Version: f2.0.1v1.10.1-previous-669-gdfdcbab6'
)


def test_parse_real_no_negative_sample() -> None:
    md = parse_a1111_parameters(REAL_NO_NEGATIVE)
    assert md.positive.startswith("lazypos")
    assert "depth of field" in md.positive
    assert md.negative == ""
    assert md.steps == 30
    assert md.sampler == "DPM++ 2M"
    assert md.scheduler == "Karras"
    assert md.cfg_scale == 6.0
    assert md.seed == 12345
    assert md.width == 512
    assert md.height == 512
    assert md.model == "gemCollection_sapphire"
    assert md.model_hash == "a8064ffe2e"
    # The quoted "lazypos, lazypos" must stay one value (no spurious params keys).
    assert md.params["TI"] == "lazypos, lazypos"
    assert md.loras == []


def test_split_params_line_is_quote_aware() -> None:
    line = (
        'Steps: 30, Sampler: DPM++ 2M, TI: "lazypos, lazypos", '
        'Lora hashes: "foo: abc123, bar: def456", Seed: 7'
    )
    params = split_params_line(line)
    assert params["Steps"] == "30"
    assert params["Sampler"] == "DPM++ 2M"
    assert params["TI"] == "lazypos, lazypos"
    # Quoted internal commas/colons must NOT spawn extra keys.
    assert params["Lora hashes"] == "foo: abc123, bar: def456"
    assert params["Seed"] == "7"
    # No leakage from inside the quotes.
    assert "foo" not in params
    assert "bar" not in params
    assert "lazypos" not in params


def test_parse_with_negative_and_inline_lora() -> None:
    text = (
        "wlop, <lora:foo:0.8>, masterpiece\n"
        "Negative prompt: lowres, blurry, bad hands\n"
        "Steps: 28, Sampler: Euler a, Schedule type: Automatic, CFG scale: 7.0, "
        'Seed: 999, Size: 832x1216, Model: someModel, TI: "a, b", '
        'Lora hashes: "foo: abc123", Version: f2.0.1'
    )
    md = parse_a1111_parameters(text)
    assert md.positive == "wlop, <lora:foo:0.8>, masterpiece"
    assert md.negative == "lowres, blurry, bad hands"
    assert md.loras == [("foo", 0.8)]
    assert md.width == 832
    assert md.height == 1216
    assert md.seed == 999
    assert md.sampler == "Euler a"
    # Quoted commas/colons did not create extra params keys.
    assert md.params["TI"] == "a, b"
    assert md.params["Lora hashes"] == "foo: abc123"
    assert "a" not in md.params and "b" not in md.params
    assert "foo" not in md.params


def test_parse_empty_text_is_safe() -> None:
    md = parse_a1111_parameters("")
    assert md.positive == ""
    assert md.negative == ""
    assert md.params == {}
    assert md.loras == []
