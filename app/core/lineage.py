"""Combination lineage helpers (design §9 flow 4, §13.4).

Pure-ish read helpers over the self-referential ``Combination`` tree
(``parent_combination_id`` / ``.parent`` / ``.children``). Used by the lineage
view to render a family tree and show, for each parent→child edge, exactly which
per-style weights changed (or which styles were added/removed).
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import Combination


def family_root(db: Session, combination_id: int) -> Combination | None:
    """Walk ``parent_combination_id`` to the topmost ancestor of the family.

    Returns ``None`` if the combination id does not exist. Guards against a
    cyclic chain (which the data model shouldn't allow, but cheap to be safe).
    """
    combo = db.get(Combination, combination_id)
    if combo is None:
        return None
    seen: set[int] = set()
    while combo.parent_combination_id is not None and combo.id not in seen:
        seen.add(combo.id)
        parent = db.get(Combination, combo.parent_combination_id)
        if parent is None:
            break
        combo = parent
    return combo


def build_family(db: Session, combination_id: int) -> dict | None:
    """Build the whole family the combo belongs to as a nested tree.

    Starts from :func:`family_root` and follows ``.children`` recursively:
    ``{"combination": Combination, "children": [<same shape>, ...]}``.
    """
    root = family_root(db, combination_id)
    if root is None:
        return None

    def _node(combo: Combination, seen: set[int]) -> dict:
        seen.add(combo.id)
        kids = sorted(combo.children, key=lambda c: c.id)
        return {
            "combination": combo,
            "children": [_node(c, seen) for c in kids if c.id not in seen],
        }

    return _node(root, set())


def lineage_diff(db: Session, parent: Combination, child: Combination) -> list[dict]:
    """Compare two combos' per-style weights (matched on ``style_id``).

    Returns one row per style appearing in either combo:
      ``{style_id, name, parent_weight, child_weight, changed, status}``
    where ``status`` is ``"changed"``/``"unchanged"``/``"added"``/``"removed"``.
    ``changed`` is ``True`` for added, removed, or weight-altered styles.
    """
    def _by_style(combo: Combination) -> dict[int, "object"]:
        return {cs.style_id: cs for cs in combo.styles}

    parent_styles = _by_style(parent)
    child_styles = _by_style(child)

    rows: list[dict] = []
    for sid in sorted(set(parent_styles) | set(child_styles)):
        p = parent_styles.get(sid)
        c = child_styles.get(sid)
        # resolve a display name from whichever side has the style loaded
        src = p or c
        name = src.style.name if src is not None and src.style is not None else str(sid)
        parent_weight = p.weight_multiplier if p is not None else None
        child_weight = c.weight_multiplier if c is not None else None

        if p is None:
            status = "added"
            changed = True
        elif c is None:
            status = "removed"
            changed = True
        elif parent_weight != child_weight:
            status = "changed"
            changed = True
        else:
            status = "unchanged"
            changed = False

        rows.append(
            {
                "style_id": sid,
                "name": name,
                "parent_weight": parent_weight,
                "child_weight": child_weight,
                "changed": changed,
                "status": status,
            }
        )
    return rows
