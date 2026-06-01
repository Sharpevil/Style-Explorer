"""Ladder replay + tiering (design §7.1, §7.3, §7.5).

The judgement log is the source of truth; a *ladder* is a computed view: pick a
filter (checkpoint, category subset, one prompt, pairwise-only vs include-stars),
replay the relevant matches through Glicko-2 period-by-period, and read off the
ratings. Stars enter as an informative prior (a 5-star seed starts high but with
high RD, so comparisons quickly overrule it — §7.3). Vetoed combos are excluded
from the view (their history is kept upstream). Tiers come from a conservative
``mu - k*RD`` estimate with quantile bands + an absolute S-floor (§7.5).

Pure functions over plain records (decoupled from the DB), so easily tested with
synthetic data (build note: unit-test the ranking math).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.ranking.glicko2 import DEFAULT_RATING, Glicko2, Rating, rate_period


@dataclass(frozen=True)
class MatchRecord:
    period: int          # voting_session_id — the Glicko rating period (ordering)
    combo_a: int
    combo_b: int
    winner: str          # 'a' | 'b' | 'tie'  (skips excluded before replay)


@dataclass(frozen=True)
class StarRecord:
    combo_id: int
    stars: int           # 1..5
    period: int = 0


@dataclass
class LadderEntry:
    combination_id: int
    rating: Rating
    n_matches: int = 0
    n_stars: int = 0
    seeded_from_stars: bool = False

    def conservative(self, k: float = 2.0) -> float:
        return self.rating.conservative(k)


def _seed_rating(env: Glicko2, mean_stars: float, *, star_step: float, star_rd: float) -> Rating:
    """Map a mean star score (1..5, 3 = neutral) to an informative, high-RD prior."""
    return Rating(
        rating=DEFAULT_RATING + (mean_stars - 3.0) * star_step,
        rd=star_rd,
        vol=env.default_vol,
    )


def build_ladder(
    matches: list[MatchRecord],
    stars: list[StarRecord] | None = None,
    *,
    env: Glicko2 | None = None,
    include_stars: bool = True,
    vetoed: set[int] | None = None,
    star_step: float = 150.0,
    star_rd: float = 300.0,
) -> dict[int, LadderEntry]:
    """Replay matches (and optionally star priors) into per-combination ratings."""
    env = env or Glicko2()
    stars = stars or []
    vetoed = vetoed or set()

    # --- collect participants ---
    star_by_combo: dict[int, list[int]] = {}
    if include_stars:
        for s in stars:
            star_by_combo.setdefault(s.combo_id, []).append(s.stars)

    combo_ids: set[int] = set()
    for m in matches:
        combo_ids.add(m.combo_a)
        combo_ids.add(m.combo_b)
    if include_stars:
        combo_ids |= set(star_by_combo)
    combo_ids -= vetoed

    # --- initialise ratings (star prior seeds where present) ---
    ratings: dict[int, Rating] = {}
    seeded: set[int] = set()
    for cid in combo_ids:
        star_list = star_by_combo.get(cid)
        if star_list:
            mean = sum(star_list) / len(star_list)
            ratings[cid] = _seed_rating(env, mean, star_step=star_step, star_rd=star_rd)
            seeded.add(cid)
        else:
            ratings[cid] = env.create_rating()

    n_matches: dict[int, int] = {cid: 0 for cid in combo_ids}

    # --- replay period by period ---
    valid = [m for m in matches if m.combo_a not in vetoed and m.combo_b not in vetoed]
    for period in sorted({m.period for m in valid}):
        period_results: dict[int, list[tuple[int, float]]] = {}
        for m in valid:
            if m.period != period:
                continue
            if m.winner == "a":
                sa, sb = 1.0, 0.0
            elif m.winner == "b":
                sa, sb = 0.0, 1.0
            else:  # tie
                sa, sb = 0.5, 0.5
            period_results.setdefault(m.combo_a, []).append((m.combo_b, sa))
            period_results.setdefault(m.combo_b, []).append((m.combo_a, sb))
            n_matches[m.combo_a] += 1
            n_matches[m.combo_b] += 1
        ratings = rate_period(env, ratings, period_results)

    return {
        cid: LadderEntry(
            combination_id=cid,
            rating=ratings[cid],
            n_matches=n_matches.get(cid, 0),
            n_stars=len(star_by_combo.get(cid, [])),
            seeded_from_stars=cid in seeded,
        )
        for cid in combo_ids
    }


def ranked(entries: dict[int, LadderEntry], *, k: float = 2.0) -> list[LadderEntry]:
    """Entries sorted by conservative rating, strongest first."""
    return sorted(entries.values(), key=lambda e: e.conservative(k), reverse=True)


TIER_BANDS = ("S", "A", "B", "C", "D")


def assign_tiers(
    entries: dict[int, LadderEntry],
    *,
    k: float = 2.0,
    s_floor: float = 1600.0,
    bands: tuple[str, ...] = TIER_BANDS,
) -> dict[int, str]:
    """Quantile bands over the conservative estimate, with an absolute S-floor so a
    thin/weak ladder can't crown a mediocre leader (§7.5)."""
    order = ranked(entries, k=k)
    n = len(order)
    tiers: dict[int, str] = {}
    for i, entry in enumerate(order):
        band_idx = min(int((i / n) * len(bands)), len(bands) - 1) if n else 0
        tier = bands[band_idx]
        if tier == bands[0] and entry.conservative(k) < s_floor:
            tier = bands[1] if len(bands) > 1 else bands[0]
        tiers[entry.combination_id] = tier
    return tiers
