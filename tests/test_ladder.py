"""Ladder replay, star priors, veto exclusion, and tiering (synthetic data)."""
from __future__ import annotations

from app.ranking.ladder import (
    MatchRecord,
    StarRecord,
    assign_tiers,
    build_ladder,
    ranked,
)


def test_dominance_orders_the_ladder() -> None:
    # combo 1 beats 2, combo 2 beats 3, repeatedly across periods
    matches = []
    for period in range(1, 6):
        matches.append(MatchRecord(period, 1, 2, "a"))
        matches.append(MatchRecord(period, 2, 3, "a"))
        matches.append(MatchRecord(period, 1, 3, "a"))
    ladder = build_ladder(matches)
    order = [e.combination_id for e in ranked(ladder)]
    assert order == [1, 2, 3]
    assert ladder[1].rating.rating > ladder[3].rating.rating
    # RD shrinks once a combo has matches
    assert ladder[1].rating.rd < 350


def test_star_prior_seeds_initial_rating() -> None:
    # no matches; combo 10 has 5-star, combo 11 has 1-star
    stars = [StarRecord(10, 5), StarRecord(11, 1)]
    ladder = build_ladder([], stars)
    assert ladder[10].rating.rating > ladder[11].rating.rating
    assert ladder[10].seeded_from_stars
    # seeded with high RD so comparisons can overrule (design §7.3)
    assert ladder[10].rating.rd >= 250


def test_include_stars_false_ignores_stars() -> None:
    ladder = build_ladder([], [StarRecord(10, 5)], include_stars=False)
    assert ladder == {}


def test_veto_excludes_combo_and_its_matches() -> None:
    matches = [MatchRecord(1, 1, 2, "a"), MatchRecord(1, 2, 3, "b")]
    ladder = build_ladder(matches, vetoed={2})
    assert 2 not in ladder
    # combos 1 and 3 still present (their matches vs 2 dropped)
    assert set(ladder) == {1, 3}


def test_tiers_have_quantile_bands_and_s_floor() -> None:
    # strong, well-separated ladder
    matches = []
    for period in range(1, 8):
        matches += [
            MatchRecord(period, 1, 4, "a"),
            MatchRecord(period, 1, 3, "a"),
            MatchRecord(period, 2, 4, "a"),
            MatchRecord(period, 2, 3, "a"),
            MatchRecord(period, 3, 4, "a"),
        ]
    ladder = build_ladder(matches)
    # with an unreachable S-floor, nobody is crowned S
    tiers_high_floor = assign_tiers(ladder, s_floor=9999)
    assert "S" not in tiers_high_floor.values()
    # with a reachable floor, the top combo can be S
    tiers_low_floor = assign_tiers(ladder, s_floor=0)
    top = ranked(ladder)[0].combination_id
    assert tiers_low_floor[top] == "S"
