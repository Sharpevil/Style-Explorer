"""Uncertainty-targeted MATCHMAKER + focus modes (design §8).

The basic matchmaker in ``judging_service.next_pair`` just picks the
least-judged group and a fair pair. This module is the smarter one: it reads the
per-combination rating + RD off the ladder and prioritises information gain.

The guiding ideas (active learning over a Glicko ladder):
  * **High-RD first** — the combination the system is least sure about is the
    most valuable to compare next (it has the most to learn).
  * **Close-rated partner** — a match is most informative when the outcome is
    genuinely in doubt, i.e. the two ratings are near each other; lopsided
    pairings teach little. So we pair the high-RD anchor with the same-group
    partner whose rating is closest to it.
  * **Graph connectivity** — 1-v-1 must stay intra-group (only same-batch
    generations share the controlled seed/subject), so we keep comparisons
    within a group and fall back to the basic fair pair when no uncertainty
    signal helps, which preserves the existing connectivity heuristic.

Focus modes:
  * ``firm_up`` — "firm up my rankings": surface the least-certain combos (top RD).
  * ``settle_top`` — "settle the top N": surface combos currently in the top tier.

A "ready generation" is a ``Generation`` with ``image_path`` set and a
``comparison_group_id`` (it has been rendered and belongs to a judging batch).
"""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import judging_service
from app.db.models import Generation, GenSource
from app.ranking.glicko2 import DEFAULT_RATING, DEFAULT_RD

# A combination that isn't on the ladder yet is treated as a fresh Glicko rating
# (max uncertainty), so brand-new combos are prioritised for their first compare.
DEFAULT_PAIR = (DEFAULT_RATING, DEFAULT_RD)


def _ready_grouped(db: Session, checkpoint_id: int, *, source: GenSource | None = None) -> list[Generation]:
    """Ready generations that belong to a comparison group. 'Ready' = has a viewable
    image (a stored file or an in-place imported reference)."""
    stmt = select(Generation).where(
        Generation.checkpoint_id == checkpoint_id,
        judging_service.ready_image_clause(),
        Generation.comparison_group_id.isnot(None),
    )
    if source is not None:
        stmt = stmt.where(Generation.source == source)
    return list(db.scalars(stmt))


def _ladder_index(db: Session, checkpoint_id: int) -> dict[int, tuple[float, float]]:
    """combination_id -> (rating, rd) from the current ladder view."""
    view = judging_service.ladder_from_db(db, checkpoint_id=checkpoint_id)
    return {r.combination_id: (r.rating, r.rd) for r in view.rows}


def candidates_with_rd(
    db: Session, checkpoint_id: int, *, source: GenSource | None = None
) -> list[tuple[Generation, float, float]]:
    """Ready grouped generations joined to their combination's (rating, rd).

    Combinations not yet on the ladder default to a fresh Rating (1500/350).
    """
    index = _ladder_index(db, checkpoint_id)
    out: list[tuple[Generation, float, float]] = []
    for g in _ready_grouped(db, checkpoint_id, source=source):
        rating, rd = index.get(g.combination_id, DEFAULT_PAIR)
        out.append((g, rating, rd))
    return out


def next_pair_uncertain(
    db: Session, checkpoint_id: int, *, source: GenSource | None = None
) -> tuple[Generation, Generation] | None:
    """Pick the most *informative* intra-group 1-v-1 pair.

    Anchor on the highest-RD ready generation; pair it with the same-group
    generation (different combination) whose rating is closest. Falls back to
    ``judging_service.next_pair`` when no group offers such a pairing. Returns
    ``None`` when no group has >= 2 ready generations.
    """
    cands = candidates_with_rd(db, checkpoint_id, source=source)

    # bucket ready generations by comparison group
    by_group: dict[int, list[tuple[Generation, float, float]]] = defaultdict(list)
    for g, rating, rd in cands:
        by_group[g.comparison_group_id].append((g, rating, rd))
    judgeable = {gid: rows for gid, rows in by_group.items() if len(rows) >= 2}
    if not judgeable:
        return None

    best: tuple[Generation, Generation] | None = None
    best_key: tuple[float, float] | None = None  # (-anchor_rd, rating_gap): max RD, min gap
    for rows in judgeable.values():
        # anchor = highest-RD generation in this group
        anchor_g, anchor_rating, anchor_rd = max(rows, key=lambda t: t[2])
        partners = [
            (g, rating)
            for (g, rating, _rd) in rows
            if g.id != anchor_g.id and g.combination_id != anchor_g.combination_id
        ]
        if not partners:
            continue
        partner_g, partner_rating = min(
            partners, key=lambda t: abs(t[1] - anchor_rating)
        )
        gap = abs(partner_rating - anchor_rating)
        key = (-anchor_rd, gap)  # prefer higher RD, then a closer-rated partner
        if best_key is None or key < best_key:
            best_key = key
            best = (anchor_g, partner_g)

    if best is not None:
        return best
    # nothing better (e.g. every group is a single combination) -> basic fair pair
    return judging_service.next_pair(db, checkpoint_id, source=source)


def firm_up(db: Session, checkpoint_id: int, limit: int = 10) -> list[Generation]:
    """"Firm up my rankings": the ``limit`` ready generations whose combination
    is the least certain (highest RD)."""
    cands = candidates_with_rd(db, checkpoint_id)
    cands.sort(key=lambda t: t[2], reverse=True)  # highest RD first
    return [g for g, _rating, _rd in cands[:limit]]


def settle_top(db: Session, checkpoint_id: int, top_n: int = 10) -> list[Generation]:
    """"Settle the top N": ready generations whose combination sits in the current
    top-``top_n`` of the ladder (so judging effort firms up the leaders)."""
    view = judging_service.ladder_from_db(db, checkpoint_id=checkpoint_id)
    top_ids = {r.combination_id for r in view.rows[:top_n]}
    if not top_ids:
        return []
    return [g for g in _ready_grouped(db, checkpoint_id) if g.combination_id in top_ids]
