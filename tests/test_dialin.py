"""Weight Dial-In pure math: hill-climb, 1D/2D sweep, normalize (design §10)."""
from __future__ import annotations

import random

import pytest

from app.core.dialin import (
    default_weight_levels,
    hill_climb_step,
    normalize_multipliers,
    sweep_1d,
    sweep_2d,
)


# --------------------------------------------------------------------------- #
# default_weight_levels (the one-click "test weights for me" spread)
# --------------------------------------------------------------------------- #
def test_default_weight_levels_brackets_one_and_is_sorted() -> None:
    levels = default_weight_levels()
    assert levels == sorted(levels)
    assert 1.0 in levels
    assert min(levels) < 1.0 < max(levels)  # tests both dialed-down and a push past full
    assert len(levels) >= 4


def test_default_weight_levels_folds_in_current_without_dupes() -> None:
    # an already-present weight is included so the current look is always an option
    with_cur = default_weight_levels(include=0.62)
    assert 0.62 in with_cur
    # including a value already in the default spread doesn't duplicate it
    base = default_weight_levels()
    assert default_weight_levels(include=1.0) == base


def test_default_weight_levels_clamps_extreme_include() -> None:
    levels = default_weight_levels(include=99.0)
    assert max(levels) <= 2.0


# --------------------------------------------------------------------------- #
# hill_climb_step
# --------------------------------------------------------------------------- #
def test_hill_climb_moves_toward_picked_better() -> None:
    current = [0.5, 1.0]
    picked = [1.0, 1.0]  # user preferred a higher weight on coord 0
    nxt = hill_climb_step(current, picked, step=0.1)
    # The changed coordinate should end up closer to (indeed past) the pick.
    assert abs(nxt[0] - picked[0]) < abs(current[0] - picked[0])
    # Unchanged coordinate stays put.
    assert nxt[1] == 1.0


def test_hill_climb_overshoots_in_pick_direction() -> None:
    current = [0.0]
    picked = [0.5]
    nxt = hill_climb_step(current, picked, step=0.1)
    # Moves toward the pick and a little beyond it (same direction).
    assert nxt[0] > picked[0]


def test_hill_climb_stays_within_clamp_bounds() -> None:
    rng = random.Random(0)
    # Drive hard toward a value outside the band; result must clamp to [-2, 2].
    nxt = hill_climb_step([1.9], [5.0], step=0.5, rng=rng)
    assert -2.0 <= nxt[0] <= 2.0

    # Random perturbation path also stays clamped over many seeds.
    for seed in range(50):
        out = hill_climb_step([2.0, -2.0], None, step=0.5, rng=random.Random(seed))
        assert all(-2.0 <= w <= 2.0 for w in out)


def test_hill_climb_perturbs_without_signal() -> None:
    rng = random.Random(123)
    current = [0.0, 0.0, 0.0]
    nxt = hill_climb_step(current, None, step=0.1, rng=rng)
    # At least one coordinate changed.
    assert nxt != current
    assert len(nxt) == len(current)


def test_hill_climb_no_signal_when_pick_equals_current() -> None:
    rng = random.Random(7)
    current = [0.3, 0.6]
    nxt = hill_climb_step(current, [0.3, 0.6], step=0.1, rng=rng)
    # Identical pick gives no gradient -> falls back to perturbation (still changes).
    assert nxt != current


# --------------------------------------------------------------------------- #
# sweep_1d
# --------------------------------------------------------------------------- #
def test_sweep_1d_spans_inclusive_with_others_fixed() -> None:
    base = [1.0, 0.5, 0.8]
    vecs = sweep_1d(base, index=1, start=0.0, stop=1.0, steps=5)
    assert len(vecs) == 5
    swept = [v[1] for v in vecs]
    assert swept[0] == pytest.approx(0.0)
    assert swept[-1] == pytest.approx(1.0)
    assert swept == sorted(swept)  # monotonic ascending
    # Other coordinates never move.
    assert all(v[0] == 1.0 and v[2] == 0.8 for v in vecs)


def test_sweep_1d_even_spacing() -> None:
    vecs = sweep_1d([0.0], index=0, start=0.0, stop=1.0, steps=5)
    assert [v[0] for v in vecs] == pytest.approx([0.0, 0.25, 0.5, 0.75, 1.0])


def test_sweep_1d_raises_for_too_few_steps() -> None:
    with pytest.raises(ValueError):
        sweep_1d([1.0], index=0, start=0.0, stop=1.0, steps=1)


def test_sweep_1d_caps_steps() -> None:
    with pytest.raises(ValueError):
        sweep_1d([1.0], index=0, start=0.0, stop=1.0, steps=26)
    # Exactly the cap is allowed.
    assert len(sweep_1d([1.0], index=0, start=0.0, stop=1.0, steps=25)) == 25


# --------------------------------------------------------------------------- #
# sweep_2d
# --------------------------------------------------------------------------- #
def test_sweep_2d_grid_size_and_fixed_coords() -> None:
    base = [1.0, 0.5, 0.8]
    grid = sweep_2d(base, i=0, j=2, i_range=(0.0, 1.0), j_range=(0.5, 1.5), i_steps=3, j_steps=4)
    assert len(grid) == 12
    # The non-swept coordinate (index 1) stays fixed everywhere.
    assert all(v[1] == 0.5 for v in grid)


def test_sweep_2d_raises_when_grid_exceeds_64() -> None:
    base = [0.0, 0.0]
    with pytest.raises(ValueError):
        sweep_2d(base, i=0, j=1, i_range=(0.0, 1.0), j_range=(0.0, 1.0), i_steps=9, j_steps=8)  # 72 > 64
    # 8x8 == 64 is on the boundary and allowed.
    assert len(sweep_2d(base, i=0, j=1, i_range=(0.0, 1.0), j_range=(0.0, 1.0), i_steps=8, j_steps=8)) == 64


# --------------------------------------------------------------------------- #
# normalize_multipliers
# --------------------------------------------------------------------------- #
def test_normalize_multipliers_sum_abs_equals_target() -> None:
    out = normalize_multipliers([0.8, -0.4, 0.8], target=1.0)
    assert sum(abs(w) for w in out) == pytest.approx(1.0, abs=1e-3)


def test_normalize_multipliers_custom_target() -> None:
    out = normalize_multipliers([1.0, 1.0], target=2.0)
    assert sum(abs(w) for w in out) == pytest.approx(2.0, abs=1e-3)


def test_normalize_multipliers_all_zero_unchanged() -> None:
    assert normalize_multipliers([0.0, 0.0, 0.0]) == [0.0, 0.0, 0.0]
