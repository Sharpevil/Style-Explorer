"""Validate the in-house Glicko-2 against Glickman's worked example + a reference lib."""
from __future__ import annotations

import pytest

from app.ranking.glicko2 import Glicko2, Rating


def test_glickman_worked_example() -> None:
    """Glickman, 'Example of the Glicko-2 system': player (1500, 200, 0.06), tau=0.5,
    vs opponents (1400,30)/(1550,100)/(1700,300) with outcomes win/loss/loss.
    Published results: r'~=1464.06, RD'~=151.52, sigma'~=0.05999."""
    env = Glicko2(tau=0.5)
    player = Rating(1500, 200, 0.06)
    results = [
        (Rating(1400, 30, 0.06), 1.0),
        (Rating(1550, 100, 0.06), 0.0),
        (Rating(1700, 300, 0.06), 0.0),
    ]
    new = env.rate(player, results)
    assert new.rating == pytest.approx(1464.06, abs=0.5)
    assert new.rd == pytest.approx(151.52, abs=0.5)
    assert new.vol == pytest.approx(0.05999, abs=0.0005)


def test_no_games_only_grows_rd() -> None:
    env = Glicko2(tau=0.5)
    player = Rating(1700, 80, 0.06)
    new = env.rate(player, [])
    assert new.rating == 1700  # unchanged
    assert new.rd > 80  # uncertainty grows
    assert new.rd <= env.default_rd  # but capped at fresh


def test_conservative_estimate() -> None:
    r = Rating(1600, 50, 0.06)
    assert r.conservative(k=2.0) == 1500.0


def test_winning_raises_rating_losing_lowers() -> None:
    env = Glicko2()
    a = env.create_rating()
    opp = Rating(1500, 200, 0.06)
    winner = env.rate(a, [(opp, 1.0)])
    loser = env.rate(a, [(opp, 0.0)])
    assert winner.rating > 1500 > loser.rating
    assert winner.rd < a.rd  # RD shrinks with data


def test_cross_check_reference_library() -> None:
    """Cross-validate a sequence against the `glicko2` package (deepy Player API)."""
    glicko2 = pytest.importorskip("glicko2")
    ours = Glicko2(tau=0.5)

    opps = [(1400, 30), (1550, 100), (1700, 300)]
    scores = [1.0, 0.0, 0.0]

    new_ours = ours.rate(
        Rating(1500, 200, 0.06), [(Rating(r, rd, 0.06), s) for (r, rd), s in zip(opps, scores)]
    )
    ref = glicko2.Player(rating=1500, rd=200, vol=0.06)
    ref.update_player([r for r, _ in opps], [rd for _, rd in opps], scores)

    assert new_ours.rating == pytest.approx(ref.rating, abs=0.5)
    assert new_ours.rd == pytest.approx(ref.rd, abs=0.5)
    assert new_ours.vol == pytest.approx(ref.vol, abs=0.0005)
