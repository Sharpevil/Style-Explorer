"""Gallery UI: Keeper gallery, Lineage view, Quick-compare, Peek-params (design §13.4, §9 flow 4).

Read-mostly views layered on the existing combination/generation/judging services:
  * ``/keepers``      — thumbnail grid of favorited generations, peek + un-keep.
  * ``/lineage/{id}`` — the combination's whole family as a nested tree, with the
                        per-edge weight diff shown as pills.
  * ``/generation/{id}/params`` — a peek-params partial (full prompt + seed + weights).
  * ``/compare``      — two combinations side by side; queue them head-to-head.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import combination_service as combos
from app.core import lineage as lin
from app.core.checkpoint_service import list_checkpoints
from app.core.generation_service import get_generation, toggle_keeper
from app.core.judging_service import start_comparison_batch
from app.core.subject_service import list_subjects
from app.db.models import Combination, Generation
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


# --------------------------------------------------------------------------- #
# Keeper gallery
# --------------------------------------------------------------------------- #
def _keeper_context(db: Session) -> dict:
    gens = list(
        db.scalars(
            select(Generation)
            .where(Generation.is_keeper.is_(True))
            .order_by(Generation.created_at.desc(), Generation.id.desc())
        )
    )
    combos_by_gen: dict[int, Combination | None] = {}
    resolved_by_gen: dict[int, object] = {}
    for g in gens:
        combo = combos.get_combination(db, g.combination_id) if g.combination_id else None
        combos_by_gen[g.id] = combo
        resolved_by_gen[g.id] = combos.resolve_combination(db, combo) if combo else None
    return {"generations": gens, "combos": combos_by_gen, "resolved": resolved_by_gen}


@router.get("/keepers", response_class=HTMLResponse)
def keepers_page(request: Request, db: Session = Depends(get_session)):
    return templates.TemplateResponse(request, "gallery/keepers.html", _keeper_context(db))


@router.post("/keepers/{gen_id}/toggle", response_class=HTMLResponse)
def keeper_toggle(request: Request, gen_id: int, db: Session = Depends(get_session)):
    toggle_keeper(db, gen_id)
    ctx = _keeper_context(db)
    ctx["body_only"] = True
    return templates.TemplateResponse(request, "gallery/keepers.html", ctx)


# --------------------------------------------------------------------------- #
# Lineage view
# --------------------------------------------------------------------------- #
def _edge_diffs(db: Session, family: dict | None) -> dict[int, list[dict]]:
    """Map child combination id -> lineage_diff(parent, child) for the whole tree."""
    diffs: dict[int, list[dict]] = {}
    if not family:
        return diffs

    def _walk(node: dict) -> None:
        parent = node["combination"]
        for child_node in node["children"]:
            child = child_node["combination"]
            diffs[child.id] = lin.lineage_diff(db, parent, child)
            _walk(child_node)

    _walk(family)
    return diffs


@router.get("/lineage/{combination_id}", response_class=HTMLResponse)
def lineage_page(request: Request, combination_id: int, db: Session = Depends(get_session)):
    combo = combos.get_combination(db, combination_id)
    family = lin.build_family(db, combination_id)
    diffs = _edge_diffs(db, family)
    resolved = {}
    if family:
        # resolve every node so each can show its fragments / total weight
        def _collect(node: dict) -> None:
            c = node["combination"]
            resolved[c.id] = combos.resolve_combination(db, c)
            for ch in node["children"]:
                _collect(ch)

        _collect(family)
    return templates.TemplateResponse(
        request,
        "gallery/lineage.html",
        {
            "combination": combo,
            "combination_id": combination_id,
            "family": family,
            "diffs": diffs,
            "resolved": resolved,
        },
    )


# --------------------------------------------------------------------------- #
# Peek-params partial
# --------------------------------------------------------------------------- #
@router.get("/generation/{gen_id}/params", response_class=HTMLResponse)
def generation_params(request: Request, gen_id: int, db: Session = Depends(get_session)):
    """Peek-params partial: full assembled prompt + seed + resolved weights.

    Rendered inline (no dedicated template file) as a self-contained ``.assembled``
    block suitable for an ``hx-get`` peek target.
    """
    gen = get_generation(db, gen_id)
    if gen is None:
        return HTMLResponse('<div class="assembled muted">Generation not found.</div>')
    combo = combos.get_combination(db, gen.combination_id) if gen.combination_id else None
    resolved = combos.resolve_combination(db, combo) if combo else None
    import html as _html

    def esc(v: object) -> str:
        return _html.escape("" if v is None else str(v))

    parts: list[str] = ['<div class="assembled">']
    if combo is not None:
        parts.append(f"<strong>{esc(combo.display_name)}</strong>")
    parts.append(f'<div class="muted-sm">positive</div><div class="mono">{esc(gen.full_positive)}</div>')
    if gen.full_negative:
        parts.append(f'<div class="muted-sm">negative</div><div class="mono">{esc(gen.full_negative)}</div>')
    seed_txt = gen.seed if gen.seed is not None else "—"
    parts.append(f'<div class="muted-sm">seed {esc(seed_txt)}</div>')
    if resolved is not None and resolved.styles:
        weights = ", ".join(f"{esc(s.name)}×{s.weight_multiplier:g}" for s in resolved.styles)
        parts.append(
            f'<div class="muted-sm">resolved weights '
            f"(total style-LoRA {resolved.total_style_lora_weight:.2f})</div>"
            f'<div class="mono">{weights}</div>'
        )
    parts.append("</div>")
    return HTMLResponse("".join(parts))


# --------------------------------------------------------------------------- #
# Quick-compare
# --------------------------------------------------------------------------- #
def _latest_ready_generation(db: Session, combination_id: int) -> Generation | None:
    from app.core.judging_service import ready_image_clause

    return db.scalar(
        select(Generation)
        .where(
            Generation.combination_id == combination_id,
            ready_image_clause(),
        )
        .order_by(Generation.created_at.desc(), Generation.id.desc())
    )


@router.get("/compare", response_class=HTMLResponse)
def compare_page(
    request: Request,
    a: int,
    b: int,
    db: Session = Depends(get_session),
):
    combo_a = combos.get_combination(db, a)
    combo_b = combos.get_combination(db, b)
    return templates.TemplateResponse(
        request,
        "gallery/compare.html",
        {
            "a": a,
            "b": b,
            "combo_a": combo_a,
            "combo_b": combo_b,
            "resolved_a": combos.resolve_combination(db, combo_a) if combo_a else None,
            "resolved_b": combos.resolve_combination(db, combo_b) if combo_b else None,
            "gen_a": _latest_ready_generation(db, a) if combo_a else None,
            "gen_b": _latest_ready_generation(db, b) if combo_b else None,
            "checkpoints": list_checkpoints(db),
            "subjects": list_subjects(db),
        },
    )


@router.post("/compare/queue", response_class=HTMLResponse)
def compare_queue(
    request: Request,
    a: int = Form(...),
    b: int = Form(...),
    checkpoint_id: int = Form(...),
    subject_id: int = Form(0),
    db: Session = Depends(get_session),
):
    combo_a = combos.get_combination(db, a)
    combo_b = combos.get_combination(db, b)
    if combo_a is None or combo_b is None:
        return HTMLResponse('<div class="flash err">Pick two existing combinations to compare.</div>')
    start_comparison_batch(
        db,
        checkpoint_id=checkpoint_id,
        combination_ids=[a, b],
        subject_id=subject_id or None,
        label=f"quick-compare {a} vs {b}",
    )
    return HTMLResponse(
        '<div class="flash ok">Queued — <a href="/judge">go to Judge</a> once Forge bakes them.</div>'
    )
