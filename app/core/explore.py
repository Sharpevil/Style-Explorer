"""EXPLORE engine — bandit explore/exploit over *ingredients* (design §8).

This biases candidate Combinations toward Styles that have been *winning* (their
combinations sit high on the ladder), while steadily mixing in wildcards so
promising-but-untested styles still get a shot. It is a multi-armed-bandit over
styles, not over finished combinations: a style's "value" is read off the
ladder by aggregating the conservative ratings of every rated combination that
contains it. Unrated styles score neutral (1500), so a fresh library explores
broadly and converges as judgements accumulate.

Mostly PURE: every function takes plain inputs + a ``Session`` (for the
ladder/styles). Determinism is opt-in via an injected ``rng``; tests pass a
seeded ``random.Random(0)`` so proposals are reproducible.
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.core import combination_service as combos
from app.core import judging_service
from app.core import style_service
from app.db.models import ComparisonGroup
from app.ranking.glicko2 import DEFAULT_RATING

# Conservative-rating aggregator: a style scores neutral when it appears in no
# rated combination (a fresh library is all wildcards, which is what we want).
NEUTRAL_SCORE = DEFAULT_RATING


@dataclass
class Candidate:
    """A proposed style-set to build + queue. ``weights`` defaults to 1.0 each."""

    style_ids: list[int]
    weights: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.weights:
            self.weights = [1.0] * len(self.style_ids)


# --------------------------------------------------------------------------- #
# Bandit value estimate: per-STYLE score from the combination ladder
# --------------------------------------------------------------------------- #
def style_scores(db: Session, checkpoint_id: int) -> dict[int, float]:
    """Per-style bandit value = aggregate of the conservative ratings of the rated
    combinations that include that style (design §8).

    A combination's conservative rating (``mu - k*RD``) rewards *demonstrated*
    quality over hopeful-but-uncertain ones. We aggregate by **max** so a style
    is credited with its best showing (one great combo shouldn't be diluted by a
    weak one). Styles not in any rated combination score neutral (1500).
    """
    view = judging_service.ladder_from_db(db, checkpoint_id=checkpoint_id)
    if not view.rows:
        return {}

    # map combination_id -> its style ids
    combo_ids = [r.combination_id for r in view.rows]
    combo_styles: dict[int, list[int]] = defaultdict(list)
    for cid in combo_ids:
        combo = db.get(combos.Combination, cid)
        if combo is None:
            continue
        for cs in combo.styles:
            combo_styles[cid].append(cs.style_id)

    scores: dict[int, float] = {}
    for row in view.rows:
        for sid in combo_styles.get(row.combination_id, []):
            prev = scores.get(sid)
            scores[sid] = row.conservative if prev is None else max(prev, row.conservative)
    return scores


def _normalize_mix_size(mix_size: int | tuple[int, int]) -> tuple[int, int]:
    """Coerce an exact int or an inclusive ``(min, max)`` tuple into ``(lo, hi)``."""
    if isinstance(mix_size, tuple):
        lo, hi = int(mix_size[0]), int(mix_size[1])
    else:
        lo = hi = int(mix_size)
    if lo > hi:
        lo, hi = hi, lo
    return max(1, lo), max(1, hi)


def _weighted_choice(rng: random.Random, pool: list[int], scores: dict[int, float]) -> int:
    """Pick a style from ``pool`` with probability proportional to its bandit score.

    Scores are ratings (~1500-centred), so we subtract the pool minimum to keep
    weights positive and let differences (not the absolute baseline) drive the
    bias. A tiny floor guarantees every pool style retains some chance.
    """
    vals = [scores.get(sid, NEUTRAL_SCORE) for sid in pool]
    lo = min(vals)
    weights = [(v - lo) + 1.0 for v in vals]  # +1.0 floor -> nothing is impossible
    return rng.choices(pool, weights=weights, k=1)[0]


def propose(
    db: Session,
    *,
    checkpoint_id: int,
    mix_size: int | tuple[int, int],
    n: int = 8,
    pool_style_ids: list[int] | None = None,
    pinned_style_ids: list[int] | None = None,
    explore_ratio: float = 0.4,
    rng: random.Random | None = None,
) -> list[Candidate]:
    """Propose up to ``n`` candidate style-sets via an explore/exploit bandit.

    * ``mix_size`` — exact int (e.g. 2) or inclusive range tuple (e.g. (1, 3));
      each candidate's size is drawn uniformly within the range.
    * pool — ``pool_style_ids`` if given else all styles (constrained explore).
    * ``pinned_style_ids`` — always included (if in pool); the rest of the slots
      are filled by: with prob ``explore_ratio`` a uniform-random *wildcard* from
      the pool, otherwise a style sampled weighted by ``style_scores`` (exploit).
    * Duplicate styles within a candidate and duplicate style-sets across the
      call are rejected; sizes the pool can't satisfy are skipped.
    """
    rng = rng or random.Random()
    lo, hi = _normalize_mix_size(mix_size)

    pool = list(pool_style_ids) if pool_style_ids else [s.id for s in style_service.list_styles(db)]
    pool = list(dict.fromkeys(pool))  # de-dupe, keep order
    if not pool:
        return []
    pool_set = set(pool)

    pinned = [sid for sid in (pinned_style_ids or []) if sid in pool_set]
    pinned = list(dict.fromkeys(pinned))

    scores = style_scores(db, checkpoint_id)

    candidates: list[Candidate] = []
    seen: set[frozenset[int]] = set()
    # Bounded attempts so a tiny pool / heavy collisions can't spin forever.
    attempts = 0
    max_attempts = max(n * 20, 40)
    while len(candidates) < n and attempts < max_attempts:
        attempts += 1
        size = rng.randint(lo, hi)
        if size > len(pool):
            continue  # pool too small for this size
        if len(pinned) > size:
            continue  # can't fit all pins in this size

        chosen: list[int] = list(pinned)
        chosen_set = set(chosen)
        # fill the remaining slots
        guard = 0
        while len(chosen) < size and guard < size * 20:
            guard += 1
            remaining = [sid for sid in pool if sid not in chosen_set]
            if not remaining:
                break
            if rng.random() < explore_ratio:
                pick = rng.choice(remaining)  # wildcard
            else:
                pick = _weighted_choice(rng, remaining, scores)  # exploit
            chosen.append(pick)
            chosen_set.add(pick)

        if len(chosen) != size:
            continue
        key = frozenset(chosen)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(Candidate(style_ids=chosen))

    return candidates


def queue_candidates(
    db: Session,
    *,
    checkpoint_id: int,
    candidates: list[Candidate],
    subject_id: int | None = None,
    width: int | None = None,
    height: int | None = None,
    hires_enabled: bool | None = None,
    origin: str = "auto",
) -> ComparisonGroup:
    """Build a Combination per candidate, then start one explore comparison batch.

    Returns the ``ComparisonGroup`` whose generations will be queued for judging.
    ``origin`` tags the queue: 'auto' for the one-click bandit fill, 'requested' when
    the user deliberately configured the Explore run.
    """
    combination_ids: list[int] = []
    for c in candidates:
        up = combos.build_combination(
            db, [combos.StyleWeightInput(sid) for sid in c.style_ids]
        )
        combination_ids.append(up.combination.id)

    return judging_service.start_comparison_batch(
        db,
        checkpoint_id=checkpoint_id,
        combination_ids=combination_ids,
        subject_id=subject_id,
        width=width,
        height=height,
        hires_enabled=hires_enabled,
        label="explore",
        origin=origin,
    )
