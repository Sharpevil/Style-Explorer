"""In-house Glicko-2 (design §7.2, §14).

Dependency-free implementation of Glickman's Glicko-2 system, validated against
the worked example in his paper (see tests). We vendor it (rather than depend on a
single-purpose package) because we need custom behavior around it — star-prior
seeding, conservative ``mu - k*RD`` tiering, and replay-under-filter (§7).

Ratings are carried in the familiar display scale (1500-centred); the Glicko-2
internal scale conversion (÷ 173.7178) happens inside ``rate``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

SCALE = 173.7178
DEFAULT_RATING = 1500.0
DEFAULT_RD = 350.0
DEFAULT_VOL = 0.06

WIN = 1.0
LOSS = 0.0
TIE = 0.5


@dataclass
class Rating:
    rating: float = DEFAULT_RATING
    rd: float = DEFAULT_RD
    vol: float = DEFAULT_VOL

    def conservative(self, k: float = 2.0) -> float:
        """``mu - k*RD`` — the cautious estimate used for tiering (§7.5)."""
        return self.rating - k * self.rd


@dataclass
class Glicko2:
    tau: float = 0.5            # system volatility constraint
    epsilon: float = 1e-6
    default_rating: float = DEFAULT_RATING
    default_rd: float = DEFAULT_RD
    default_vol: float = DEFAULT_VOL

    def create_rating(
        self, rating: float | None = None, rd: float | None = None, vol: float | None = None
    ) -> Rating:
        return Rating(
            rating if rating is not None else self.default_rating,
            rd if rd is not None else self.default_rd,
            vol if vol is not None else self.default_vol,
        )

    @staticmethod
    def _g(phi: float) -> float:
        return 1.0 / math.sqrt(1.0 + 3.0 * phi * phi / (math.pi * math.pi))

    @staticmethod
    def _E(mu: float, mu_j: float, phi_j: float) -> float:
        return 1.0 / (1.0 + math.exp(-Glicko2._g(phi_j) * (mu - mu_j)))

    def rate(self, player: Rating, results: list[tuple[Rating, float]]) -> Rating:
        """Update ``player`` from one rating period's results.

        ``results`` is a list of ``(opponent_rating, score)`` with score in
        {1=win, 0.5=tie, 0=loss}. With no results, only RD grows (§7.2).
        """
        if not results:
            return self._rate_no_games(player)

        mu = (player.rating - self.default_rating) / SCALE
        phi = player.rd / SCALE
        sigma = player.vol

        v_inv = 0.0
        delta_sum = 0.0
        for opp, score in results:
            mu_j = (opp.rating - self.default_rating) / SCALE
            phi_j = opp.rd / SCALE
            g = self._g(phi_j)
            e = 1.0 / (1.0 + math.exp(-g * (mu - mu_j)))
            v_inv += g * g * e * (1.0 - e)
            delta_sum += g * (score - e)

        v = 1.0 / v_inv
        delta = v * delta_sum
        new_sigma = self._new_volatility(phi, sigma, v, delta)
        phi_star = math.sqrt(phi * phi + new_sigma * new_sigma)
        new_phi = 1.0 / math.sqrt(1.0 / (phi_star * phi_star) + 1.0 / v)
        new_mu = mu + new_phi * new_phi * delta_sum

        return Rating(
            rating=new_mu * SCALE + self.default_rating,
            rd=new_phi * SCALE,
            vol=new_sigma,
        )

    def _rate_no_games(self, player: Rating) -> Rating:
        """RD decays toward uncertainty when a combo isn't compared (§7.2),
        capped at the default so it never exceeds a fresh combo's."""
        phi = player.rd / SCALE
        phi_star = math.sqrt(phi * phi + player.vol * player.vol)
        return Rating(
            rating=player.rating,
            rd=min(phi_star * SCALE, self.default_rd),
            vol=player.vol,
        )

    def _new_volatility(self, phi: float, sigma: float, v: float, delta: float) -> float:
        """Illinois (regula falsi) root-find for the new volatility (Glickman step 5)."""
        a = math.log(sigma * sigma)
        phi2 = phi * phi
        delta2 = delta * delta
        tau2 = self.tau * self.tau

        def f(x: float) -> float:
            ex = math.exp(x)
            num = ex * (delta2 - phi2 - v - ex)
            den = 2.0 * (phi2 + v + ex) ** 2
            return num / den - (x - a) / tau2

        big_a = a
        if delta2 > phi2 + v:
            big_b = math.log(delta2 - phi2 - v)
        else:
            k = 1
            while f(a - k * self.tau) < 0:
                k += 1
            big_b = a - k * self.tau

        f_a = f(big_a)
        f_b = f(big_b)
        while abs(big_b - big_a) > self.epsilon:
            c = big_a + (big_a - big_b) * f_a / (f_b - f_a)
            f_c = f(c)
            if f_c * f_b <= 0:
                big_a = big_b
                f_a = f_b
            else:
                f_a = f_a / 2.0
            big_b = c
            f_b = f_c
        return math.exp(big_a / 2.0)


def rate_period(
    env: Glicko2,
    ratings: dict[int, Rating],
    period_results: dict[int, list[tuple[int, float]]],
) -> dict[int, Rating]:
    """Update every player simultaneously for one rating period.

    ``ratings`` maps player_id -> current Rating (pre-period). ``period_results``
    maps player_id -> list of (opponent_id, score). All updates use pre-period
    opponent ratings (correct Glicko-2 semantics). Players with no games still
    have their RD decayed via ``rate([])``.
    """
    updated: dict[int, Rating] = {}
    for pid, current in ratings.items():
        results = [
            (ratings[opp_id], score)
            for opp_id, score in period_results.get(pid, [])
            if opp_id in ratings
        ]
        updated[pid] = env.rate(current, results)
    return updated
