"""Weight Dial-In: pure local-search + sweep math (design §10, §5.3).

Refine a combination's per-style weight multipliers. Two flavours:

* **manual** — a per-style slider plus a one-click *normalize* (bring the total
  style-LoRA weight, here the L1 norm of the multiplier vector, to a target).
* **suggested** — a guided local-search **hill-climb** over the multiplier
  vector driven by the user's A/B picks.

And **batch sweep** — systematically vary one (1D) or two (2D) style weights
across a range with explosion guardrails.

Pure functions only (no DB), so this is trivially unit-tested.
"""
from __future__ import annotations

import random

# Keep dialed weights inside a sane band so a runaway hill-climb / sweep can't
# drive a multiplier to absurd values (design §10 "keep weights reasonable").
_CLAMP_LO = -2.0
_CLAMP_HI = 2.0

# Guardrails against combinatorial explosion (design §5.3 coarse-then-fine).
_MAX_1D_STEPS = 25
_MAX_2D_CELLS = 64


def _clamp(w: float, lo: float = _CLAMP_LO, hi: float = _CLAMP_HI) -> float:
    return max(lo, min(hi, w))


# The one-click Dial-In: rather than ask the user *which* weights to test, we pick a
# sensible spread that brackets the usual 1.0 — a couple of dialed-down options, the
# as-authored value, and a slight push past it. Each level reweights the WHOLE
# combination uniformly (every lora + tag set to that value); the batch then becomes a
# normal judging comparison so the user just picks the look they like (design §10).
_DEFAULT_LEVELS = [0.5, 0.7, 0.85, 1.0, 1.15]


def default_weight_levels(include: float | None = None) -> list[float]:
    """Sensible uniform weights to test in a one-click dial-in.

    Returns the default spread, optionally folding in an already-present weight
    (``include``) so the combination's current look is always one of the options.
    De-duplicated (to 2dp) and sorted.
    """
    levels = list(_DEFAULT_LEVELS)
    if include is not None:
        levels.append(round(_clamp(include), 4))
    seen: dict[float, None] = {}
    for w in levels:
        seen.setdefault(round(w, 2), None)
    return sorted(seen)


def hill_climb_step(
    current: list[float],
    picked_better: list[float] | None = None,
    step: float = 0.1,
    rng: random.Random | None = None,
) -> list[float]:
    """Propose the next candidate multiplier vector via local search.

    If ``picked_better`` is supplied and differs from ``current``, we have a
    gradient signal: move ``current`` *toward* the preferred vector and keep
    going a little further in that direction (descend along the implied
    gradient). Otherwise we explore by perturbing one or more coordinates by
    ``+/- step``.

    All coordinates are clamped to ``[-2.0, 2.0]``. Pass a seeded ``rng`` for
    deterministic behaviour in tests.
    """
    rng = rng or random.Random()
    n = len(current)

    if picked_better is not None and len(picked_better) == n and picked_better != current:
        # Move toward the pick, then overshoot slightly in the same direction so
        # the candidate is strictly *past* the preferred point on changed axes.
        nxt: list[float] = []
        for cur, better in zip(current, picked_better):
            delta = better - cur
            if delta == 0.0:
                nxt.append(_clamp(cur))
                continue
            # Step toward (and a bit beyond) the preferred value, but never
            # overshoot by more than one ``step`` past it.
            direction = 1.0 if delta > 0 else -1.0
            moved = better + direction * min(step, abs(delta))
            nxt.append(_clamp(moved))
        return nxt

    # No (useful) signal: random local perturbation of one-or-more coordinates.
    nxt = list(current)
    if n == 0:
        return nxt
    # Perturb at least one coordinate; each remaining coordinate is a coin-flip.
    pick = rng.randrange(n)
    for i in range(n):
        if i == pick or rng.random() < 0.5:
            sign = 1.0 if rng.random() < 0.5 else -1.0
            nxt[i] = _clamp(nxt[i] + sign * step)
    return nxt


def sweep_1d(
    base_weights: list[float],
    index: int,
    start: float,
    stop: float,
    steps: int,
) -> list[list[float]]:
    """Vary ``base_weights[index]`` linearly start..stop inclusive over ``steps``.

    Returns one full weight vector per sample (all other coordinates fixed).
    Guardrails: ``steps`` must be >= 2 and is capped at 25.
    """
    if steps < 2:
        raise ValueError("sweep_1d needs at least 2 steps")
    if steps > _MAX_1D_STEPS:
        raise ValueError(f"sweep_1d steps capped at {_MAX_1D_STEPS} (got {steps})")
    if not (0 <= index < len(base_weights)):
        raise ValueError(f"index {index} out of range for {len(base_weights)} weights")

    span = stop - start
    out: list[list[float]] = []
    for k in range(steps):
        value = start + span * (k / (steps - 1))
        vec = list(base_weights)
        vec[index] = round(value, 4)
        out.append(vec)
    return out


def sweep_2d(
    base_weights: list[float],
    i: int,
    j: int,
    i_range: tuple[float, float],
    j_range: tuple[float, float],
    i_steps: int,
    j_steps: int,
) -> list[list[float]]:
    """Cartesian grid over two indices (row-major: outer ``i``, inner ``j``).

    Guardrail: ``i_steps * j_steps`` must not exceed 64 (explosion guard — the
    caller is expected to go coarse-then-fine for anything larger).
    """
    if i_steps < 2 or j_steps < 2:
        raise ValueError("sweep_2d needs at least 2 steps per axis")
    if i_steps * j_steps > _MAX_2D_CELLS:
        raise ValueError(
            f"sweep_2d grid {i_steps}x{j_steps} exceeds {_MAX_2D_CELLS} cells "
            "(go coarse-then-fine)"
        )
    if i == j:
        raise ValueError("sweep_2d needs two distinct indices")
    if not (0 <= i < len(base_weights)) or not (0 <= j < len(base_weights)):
        raise ValueError("sweep_2d index out of range")

    i_start, i_stop = i_range
    j_start, j_stop = j_range
    i_span = i_stop - i_start
    j_span = j_stop - j_start
    out: list[list[float]] = []
    for a in range(i_steps):
        i_val = i_start + i_span * (a / (i_steps - 1))
        for b in range(j_steps):
            j_val = j_start + j_span * (b / (j_steps - 1))
            vec = list(base_weights)
            vec[i] = round(i_val, 4)
            vec[j] = round(j_val, 4)
            out.append(vec)
    return out


def normalize_multipliers(weights: list[float], target: float = 1.0) -> list[float]:
    """Scale ``weights`` so ``sum(|w|) == target`` (one-click normalize).

    Mirrors :func:`app.core.combinations.normalization_factor`: if the vector is
    all-zero there is nothing to scale, so it is returned unchanged.
    """
    total = sum(abs(w) for w in weights)
    if not total:
        return list(weights)
    factor = target / total
    return [round(w * factor, 4) for w in weights]
