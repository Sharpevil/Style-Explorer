"""Insight dashboard core (design §7.7, §9 flow 6).

Cross-checkpoint roll-up, per-ingredient (style) stats, and the active-veto
("Rejected") list with un-veto. Pure-ish: every function takes a ``Session`` and
leans on the already-built ladder (``ladder_from_db``) rather than re-deriving the
ranking math, so what the dashboard shows always matches the rankings page.
"""
from __future__ import annotations

import statistics
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.checkpoint_service import list_checkpoints
from app.core.judging_service import ladder_from_db
from app.db.models import Combination, Veto, VetoScope


# --------------------------------------------------------------------------- #
# Cross-checkpoint roll-up
# --------------------------------------------------------------------------- #
# A combination is a "specialist" if it shines on one checkpoint but not across
# the board: with ≥2 checkpoints its best beats its second-best by this margin,
# or it is present on exactly one of several checkpoints with a high rating.
_SPECIALIST_GAP = 150.0
_SPECIALIST_SOLO_FLOOR = 1600.0


def cross_checkpoint_rollup(db: Session, *, lens: str = "average") -> list[dict]:
    """Roll each combination's *conservative* rating up across all checkpoints.

    ``lens="average"`` sorts by the mean conservative across the checkpoints a
    combination appears on; ``lens="consistent"`` sorts by floor (worst-case)
    then by consistency (lowest spread first).
    """
    checkpoints = list_checkpoints(db)
    n_total = len(checkpoints)

    # combination_id -> {checkpoint_name: conservative}
    per_combo: dict[int, dict[str, float]] = defaultdict(dict)
    names: dict[int, str] = {}
    for cp in checkpoints:
        ladder = ladder_from_db(db, checkpoint_id=cp.id)
        for row in ladder.rows:
            per_combo[row.combination_id][cp.name] = row.conservative
            names[row.combination_id] = row.display_name

    rows: list[dict] = []
    for combo_id, by_cp in per_combo.items():
        scores = list(by_cp.values())
        n_cp = len(scores)
        avg = statistics.fmean(scores)
        floor = min(scores)
        consistency = statistics.pstdev(scores) if n_cp > 1 else 0.0

        specialist = False
        if n_cp >= 2:
            ordered = sorted(scores, reverse=True)
            if ordered[0] - ordered[1] > _SPECIALIST_GAP:
                specialist = True
        elif n_total > 1 and n_cp == 1 and floor >= _SPECIALIST_SOLO_FLOOR:
            # present on only one of several checkpoints, and strong there
            specialist = True

        rows.append(
            {
                "combination_id": combo_id,
                "display_name": names[combo_id],
                "per_checkpoint": by_cp,
                "avg": avg,
                "floor": floor,
                "n_checkpoints": n_cp,
                "consistency": consistency,
                "specialist": specialist,
            }
        )

    if lens == "consistent":
        rows.sort(key=lambda r: (-r["floor"], r["consistency"]))
    else:
        rows.sort(key=lambda r: r["avg"], reverse=True)
    return rows


# --------------------------------------------------------------------------- #
# Ingredient (per-style) stats
# --------------------------------------------------------------------------- #
def ingredient_stats(db: Session, *, checkpoint_id: int | None = None) -> list[dict]:
    """Per-style aggregates over the rated combinations they appear in.

    Scope is a single checkpoint, or — when ``checkpoint_id`` is ``None`` — pooled
    across every checkpoint (a combination present on several ladders contributes
    its best conservative score, so a combo isn't double-counted).
    """
    if checkpoint_id is not None:
        ladders = [ladder_from_db(db, checkpoint_id=checkpoint_id)]
    else:
        ladders = [ladder_from_db(db, checkpoint_id=cp.id) for cp in list_checkpoints(db)]

    # combination_id -> best conservative seen + display_name across ladders.
    combo_score: dict[int, float] = {}
    combo_name: dict[int, str] = {}
    for ladder in ladders:
        for row in ladder.rows:
            cid = row.combination_id
            if cid not in combo_score or row.conservative > combo_score[cid]:
                combo_score[cid] = row.conservative
            combo_name[cid] = row.display_name

    if not combo_score:
        return []

    # Map each rated combination -> its style ids + names (one query).
    combos = db.scalars(
        select(Combination).where(Combination.id.in_(combo_score.keys()))
    ).all()
    combo_styles: dict[int, list[tuple[int, str]]] = {}
    for combo in combos:
        combo_styles[combo.id] = [(cs.style_id, cs.style.name) for cs in combo.styles]

    # Aggregate per style.
    style_name: dict[int, str] = {}
    style_combos: dict[int, list[int]] = defaultdict(list)  # style_id -> combo ids
    co_occur: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for cid, styles in combo_styles.items():
        for sid, sname in styles:
            style_name[sid] = sname
            style_combos[sid].append(cid)
            for other_sid, other_name in styles:
                if other_sid != sid:
                    co_occur[sid][other_name] += 1

    rows: list[dict] = []
    for sid, cids in style_combos.items():
        scores = [combo_score[c] for c in cids]
        avg_conservative = statistics.fmean(scores)
        best_cid = max(cids, key=lambda c: combo_score[c])
        partners = sorted(
            co_occur[sid].items(), key=lambda kv: (-kv[1], kv[0])
        )[:2]
        rows.append(
            {
                "style_id": sid,
                "name": style_name[sid],
                "recurrence": len(cids),
                "avg_combo_conservative": avg_conservative,
                "best_combo": combo_name[best_cid],
                "co_occurs_with": [name for name, _ in partners],
            }
        )

    rows.sort(key=lambda r: r["avg_combo_conservative"], reverse=True)
    return rows


# --------------------------------------------------------------------------- #
# Rejected list (active vetoes) + un-veto
# --------------------------------------------------------------------------- #
def list_active_vetoes(db: Session) -> list[dict]:
    """All active vetoes, resolved to friendly labels for the Rejected list."""
    checkpoint_names = {cp.id: cp.name for cp in list_checkpoints(db)}
    vetoes = list(db.scalars(select(Veto).order_by(Veto.created_at.desc(), Veto.id.desc())))

    # Resolve style_set_key -> combination display names (so a set veto reads well).
    set_keys = {v.style_set_key for v in vetoes if v.style_set_key}
    set_label: dict[str, str] = {}
    if set_keys:
        for combo in db.scalars(
            select(Combination).where(Combination.style_set_key.in_(set_keys))
        ):
            # First display name per key is plenty for a label.
            set_label.setdefault(combo.style_set_key, combo.display_name)

    rows: list[dict] = []
    for v in vetoes:
        if v.scope == VetoScope.EXACT_COMBINATION and v.combination_id is not None:
            combo = db.get(Combination, v.combination_id)
            label = combo.display_name if combo else f"#{v.combination_id}"
        elif v.scope == VetoScope.STYLE_SET and v.style_set_key:
            label = set_label.get(v.style_set_key, v.style_set_key)
        else:
            label = "(unknown)"
        rows.append(
            {
                "id": v.id,
                "scope": v.scope.value,
                "label": label,
                "checkpoint": (
                    checkpoint_names.get(v.checkpoint_id, f"#{v.checkpoint_id}")
                    if v.checkpoint_id is not None
                    else "all checkpoints"
                ),
                "reason": v.reason,
                "created_at": v.created_at,
            }
        )
    return rows


def remove_veto(db: Session, veto_id: int) -> bool:
    """Un-veto: delete the Veto row. Returns whether a row was removed."""
    veto = db.get(Veto, veto_id)
    if veto is None:
        return False
    db.delete(veto)
    db.commit()
    return True
