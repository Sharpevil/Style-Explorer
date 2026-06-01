"""Combination keying, naming, and weight math (design §2, §5.3).

A **Combination** is a normalized (order-independent), weighted set of Styles.
Differing weights make a *different* combination (so the tool doubles as a
weight-tuning instrument), but order and trivial formatting never create dupes.

Pure functions only (no DB).
"""
from __future__ import annotations

from dataclasses import dataclass

from app.core.styles import _fmt_weight

_WEIGHT_PRECISION = 4


@dataclass
class ComboStyleSpec:
    """One style's contribution to a combination."""

    style_id: int
    weight_multiplier: float = 1.0
    name: str = ""  # for display-name generation (optional)
    # If set, the style is reweighted so every lora + tag carries this exact value
    # (the Dial-In uniform mode); distinct uniform weights are distinct combinations.
    uniform_weight: float | None = None


def normalized_key(items: list[ComboStyleSpec]) -> str:
    """Order-independent key including resolved weights -> dedupe handle.

    Sorted by style_id; weights rounded so float noise doesn't fork combos. A
    uniform_weight (Dial-In) is folded into the key as ``=W`` so a combo set to a
    flat 0.8 is distinct from both the base and a 0.8 *multiplier*.
    """
    def _key(it: ComboStyleSpec) -> tuple:
        uw = None if it.uniform_weight is None else round(it.uniform_weight, _WEIGHT_PRECISION)
        return (it.style_id, round(it.weight_multiplier, _WEIGHT_PRECISION), uw)

    parts = sorted(_key(it) for it in items)
    out = []
    for sid, w, uw in parts:
        token = f"{sid}:{_fmt_weight(w)}"
        if uw is not None:
            token += f"={_fmt_weight(uw)}"
        out.append(token)
    return ";".join(out)


def style_set_key(items: list[ComboStyleSpec]) -> str:
    """Order-independent key ignoring weights -> for style-set vetoes (§7.6)."""
    return ",".join(str(sid) for sid in sorted({it.style_id for it in items}))


def display_name(items: list[ComboStyleSpec]) -> str:
    """Heuristic display name from ingredients, e.g. 'wlop + studio ghibli @0.7'."""
    named = [it for it in items if it.name]
    if not named:
        return "(empty combination)"
    weights = [round(it.weight_multiplier, _WEIGHT_PRECISION) for it in named]
    names = [it.name for it in named]
    if all(w == 1.0 for w in weights):
        return " + ".join(names)
    if len(set(weights)) == 1:
        return f"{' + '.join(names)} @{_fmt_weight(weights[0])}"
    return " + ".join(f"{n}@{_fmt_weight(w)}" for n, w in zip(names, weights))


def total_style_lora_weight(weighted_loras: list[tuple[bool, float]]) -> float:
    """Sum of |weight| over *style* LoRAs only (slider/effect LoRAs exempt; §2).

    ``weighted_loras`` is a list of ``(is_style_lora, resolved_weight)``.
    """
    return sum(abs(w) for is_style, w in weighted_loras if is_style)


def normalization_factor(total: float, target: float = 1.0) -> float:
    """Scale factor to bring the total style-LoRA weight to ``target`` (one-click
    normalize). Returns 1.0 when there's nothing to scale."""
    if not total:
        return 1.0
    return target / total
