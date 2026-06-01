"""Dynamic Prompts resolution (client-side)."""
from __future__ import annotations

import random

from app.core.dynamic_prompts import resolve


def test_simple_choice_picks_one_option() -> None:
    rng = random.Random(0)
    for _ in range(20):
        assert resolve("{red|green|blue}", rng) in {"red", "green", "blue"}


def test_no_braces_is_passthrough() -> None:
    assert resolve("1girl, forest", random.Random(0)) == "1girl, forest"
    assert resolve("", random.Random(0)) == ""


def test_nested_groups_resolve() -> None:
    rng = random.Random(1)
    for _ in range(30):
        out = resolve("a {big {red|blue}|small} cat", rng)
        assert out in {"a big red cat", "a big blue cat", "a small cat"}


def test_embedded_in_sentence() -> None:
    rng = random.Random(2)
    out = resolve("1girl, {forest|city} background, {day|night}", rng)
    assert out.startswith("1girl, ")
    assert ("forest" in out or "city" in out) and ("day" in out or "night" in out)
    assert "{" not in out and "}" not in out


def test_weighted_options_respected() -> None:
    rng = random.Random(3)
    counts = {"a": 0, "b": 0}
    for _ in range(400):
        counts[resolve("{9::a|1::b}", rng)] += 1
    assert counts["a"] > counts["b"] * 3  # 'a' heavily favoured


def test_count_syntax_picks_multiple() -> None:
    rng = random.Random(4)
    out = resolve("{2$$x|y|z}", rng)
    parts = [p.strip() for p in out.split(",")]
    assert len(parts) == 2
    assert len(set(parts)) == 2  # distinct
    assert set(parts) <= {"x", "y", "z"}


def test_count_custom_separator() -> None:
    rng = random.Random(5)
    out = resolve("{2$$ and $$cats|dogs|birds}", rng)
    assert " and " in out and out.count(" and ") == 1


def test_wildcards_left_untouched() -> None:
    # We don't have the extension's wildcard files; leave __x__ as-is.
    out = resolve("a __character__ in {a|b}", random.Random(6))
    assert "__character__" in out
