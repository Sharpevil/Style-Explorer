"""Weight Dial-In UI: find the best *uniform* weight for a combination (design §10, §5.3).

Friction-first, like the Play hub: the page leads with the **assumed intent** — the
user wants the program to pick sensible weights and test the whole combination at each
one (every LoRA *and* tag set to the same value). One big button queues that comparison
and drops the user into judging. The page also makes plain that it **recognises the
weights already in the styles** (pre-weighted LoRAs like ``<lora:X:0.8>`` and weighted
tags like ``(tag:0.8)``).

All the fine-grained controls — per-style sliders, normalize, and the 1-D sweep — still
exist, tucked into an **Advanced** disclosure so they're out of sight until asked for.

Enter-from-anywhere / return-to-place: opened via ``/dialin/{id}?return_to=...`` from the
combinations or judge pages. Committing/sweeping saves lineage-child Combinations whose
``parent_combination_id`` points at the original.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core import combination_service as combos
from app.core import dialin
from app.core import judging_service as js
from app.core.checkpoint_service import list_checkpoints
from app.core.generation_service import enqueue_generation
from app.core.styles import recognized_weights, render_style, set_uniform_weight
from app.core.subject_service import list_subjects
from app.db.models import Style
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()

_DEFAULT_RETURN = "/library/combinations"


def _style_name(db: Session, style_id: int) -> str:
    style = db.get(Style, style_id)
    return style.name if style else str(style_id)


def _rendered_rows(
    db: Session, style_ids: list[int], weights: list[float]
) -> tuple[list[dict], float]:
    """Render each style at its dialed multiplier and total the style-LoRA weight.

    The total here is the L1 norm of the (multiplier) vector — the dial-in knob
    the user is steering — surfaced so they can see over-bake at a glance.
    """
    rows: list[dict] = []
    for sid, w in zip(style_ids, weights):
        style = db.get(Style, sid)
        if style is None:
            continue
        rows.append(
            {
                "style_id": sid,
                "name": style.name,
                "weight": w,
                "fragment": render_style(style.template_text, multiplier=w),
            }
        )
    total = sum(abs(w) for w in weights)
    return rows, total


def _ingredient_rows(db: Session, combo) -> list[dict]:
    """Per-style breakdown for the page: the weights we *recognise* in each template
    (pre-weighted LoRAs + ``(tag:W)`` tags) plus a preview of the uniform rewrite."""
    rows: list[dict] = []
    for cs in combo.styles:
        style = db.get(Style, cs.style_id)
        if style is None:
            continue
        labels = recognized_weights(style.template_text)
        rows.append(
            {
                "style_id": cs.style_id,
                "name": style.name,
                "template": style.template_text,
                "recognized": labels,
                "has_weights": bool(labels),
            }
        )
    return rows


@router.get("/dialin/{combination_id}", response_class=HTMLResponse)
def dialin_page(
    request: Request,
    combination_id: int,
    return_to: str = _DEFAULT_RETURN,
    db: Session = Depends(get_session),
):
    combo = combos.get_combination(db, combination_id)
    if combo is None:
        return templates.TemplateResponse(
            request,
            "dialin/page.html",
            {"combo": None, "return_to": return_to or _DEFAULT_RETURN},
            status_code=404,
        )

    resolved = combos.resolve_combination(db, combo)
    styles = [
        {
            "style_id": cs.style_id,
            "name": _style_name(db, cs.style_id),
            "weight": cs.weight_multiplier,
        }
        for cs in combo.styles
    ]
    levels = dialin.default_weight_levels()
    # Pre-rendered uniform preview at one representative level, so the user can see what
    # "all at the same value" actually does to the prompt before committing to a batch.
    sample = levels[len(levels) // 2] if levels else 0.85
    uniform_preview = ", ".join(
        set_uniform_weight(db.get(Style, cs.style_id).template_text, sample)
        for cs in combo.styles
        if db.get(Style, cs.style_id) is not None
    )
    return templates.TemplateResponse(
        request,
        "dialin/page.html",
        {
            "combo": combo,
            "resolved": resolved,
            "styles": styles,
            "ingredients": _ingredient_rows(db, combo),
            "levels": levels,
            "sample_level": sample,
            "uniform_preview": uniform_preview,
            "return_to": return_to or _DEFAULT_RETURN,
            "checkpoints": list_checkpoints(db),
            "subjects": list_subjects(db),
            "default_checkpoint_id": js.default_generation_checkpoint(db) or 0,
        },
    )


# --------------------------------------------------------------------------- #
# The assumed action: "Test weights for me" — uniform-reweight the whole combo at
# each auto-picked level, queue a comparison batch, and go straight to judging.
# --------------------------------------------------------------------------- #
@router.post("/dialin/{combination_id}/auto-sweep")
def dialin_auto_sweep(
    request: Request,
    combination_id: int,
    checkpoint_id: int = Form(0),
    subject_id: int = Form(0),
    hires: bool = Form(True),
    include_original: bool = Form(True),
    db: Session = Depends(get_session),
):
    combo = combos.get_combination(db, combination_id)
    cid = checkpoint_id or js.default_generation_checkpoint(db)
    if combo is None or cid is None:
        return RedirectResponse(f"/dialin/{combination_id}", status_code=303)

    style_ids = [cs.style_id for cs in combo.styles]
    subject = subject_id or None

    combo_ids: list[int] = []
    # Optionally keep the as-authored combo in the line-up as a baseline to beat.
    if include_original and style_ids:
        combo_ids.append(combination_id)

    for level in dialin.default_weight_levels():
        items = [combos.StyleWeightInput(sid, uniform_weight=level) for sid in style_ids]
        if not items:
            continue
        up = combos.build_combination(
            db,
            items,
            parent_combination_id=combination_id,
            name_override=f"{combo.display_name} · all @{level:g}",
            notes=f"dial-in uniform @{level:g}",
        )
        combo_ids.append(up.combination.id)

    if combo_ids:
        js.start_comparison_batch(
            db,
            checkpoint_id=cid,
            combination_ids=combo_ids,
            subject_id=subject,
            hires_enabled=hires,
            label=f"dial-in {combo.display_name}",
        )
    return RedirectResponse(f"/judge?checkpoint_id={cid}", status_code=303)


# --------------------------------------------------------------------------- #
# Advanced: manual per-style sliders, normalize, commit, and 1-D sweep.
# --------------------------------------------------------------------------- #
@router.post("/dialin/{combination_id}/preview", response_class=HTMLResponse)
def dialin_preview(
    request: Request,
    combination_id: int,
    style_id: list[int] = Form([]),
    weight: list[float] = Form([]),
    checkpoint_id: int = Form(0),
    subject_id: int = Form(0),
    seed: int = Form(-1),
    db: Session = Depends(get_session),
):
    # v1 preview: re-render the style fragments at the ad-hoc dialed weights and
    # show the running total. Actually *generating* from arbitrary ad-hoc weights
    # needs a committed combo (the worker resolves from saved combo weights), so
    # re-generation happens after Commit / via the Batch sweep panel.
    rows, total = _rendered_rows(db, style_id, weight)
    return templates.TemplateResponse(
        request,
        "dialin/_variants.html",
        {
            "combination_id": combination_id,
            "rows": rows,
            "total": total,
            "checkpoint_id": checkpoint_id,
            "subject_id": subject_id,
            "seed": seed,
        },
    )


@router.post("/dialin/{combination_id}/normalize", response_class=HTMLResponse)
def dialin_normalize(
    request: Request,
    combination_id: int,
    style_id: list[int] = Form([]),
    weight: list[float] = Form([]),
    checkpoint_id: int = Form(0),
    subject_id: int = Form(0),
    seed: int = Form(-1),
    db: Session = Depends(get_session),
):
    normalized = dialin.normalize_multipliers(list(weight))
    rows, total = _rendered_rows(db, style_id, normalized)
    return templates.TemplateResponse(
        request,
        "dialin/_variants.html",
        {
            "combination_id": combination_id,
            "rows": rows,
            "total": total,
            "normalized": True,
            "checkpoint_id": checkpoint_id,
            "subject_id": subject_id,
            "seed": seed,
        },
    )


@router.post("/dialin/{combination_id}/commit")
def dialin_commit(
    request: Request,
    combination_id: int,
    style_id: list[int] = Form([]),
    weight: list[float] = Form([]),
    return_to: str = Form(_DEFAULT_RETURN),
    db: Session = Depends(get_session),
):
    items = [
        combos.StyleWeightInput(sid, weight[i] if i < len(weight) else 1.0)
        for i, sid in enumerate(style_id)
    ]
    if items:
        combos.build_combination(
            db,
            items,
            parent_combination_id=combination_id,
            notes="dial-in variant",
        )
    return RedirectResponse(return_to or _DEFAULT_RETURN, status_code=303)


@router.post("/dialin/{combination_id}/sweep", response_class=HTMLResponse)
def dialin_sweep(
    request: Request,
    combination_id: int,
    style_id: int = Form(...),
    start: float = Form(...),
    stop: float = Form(...),
    steps: int = Form(...),
    checkpoint_id: int = Form(...),
    subject_id: int = Form(0),
    seed: int = Form(-1),
    db: Session = Depends(get_session),
):
    combo = combos.get_combination(db, combination_id)
    if combo is None:
        return templates.TemplateResponse(
            request,
            "dialin/_variants.html",
            {"combination_id": combination_id, "rows": [], "total": 0.0,
             "flash": "Combination not found.", "flash_warn": True},
            status_code=404,
        )

    # The combo's style order is the weight-vector order; sweep the chosen style.
    combo_styles = list(combo.styles)
    base_weights = [cs.weight_multiplier for cs in combo_styles]
    sweep_index = next(
        (k for k, cs in enumerate(combo_styles) if cs.style_id == style_id), None
    )
    if sweep_index is None:
        return templates.TemplateResponse(
            request,
            "dialin/_variants.html",
            {"combination_id": combination_id, "rows": [], "total": 0.0,
             "flash": "That style is not part of this combination.", "flash_warn": True},
            status_code=400,
        )

    try:
        vectors = dialin.sweep_1d(base_weights, sweep_index, start, stop, steps)
    except ValueError as exc:
        return templates.TemplateResponse(
            request,
            "dialin/_variants.html",
            {"combination_id": combination_id, "rows": [], "total": 0.0,
             "flash": str(exc), "flash_warn": True},
        )

    style_ids = [cs.style_id for cs in combo_styles]
    variants: list[dict] = []
    for vec in vectors:
        items = [combos.StyleWeightInput(sid, w) for sid, w in zip(style_ids, vec)]
        up = combos.build_combination(
            db, items, parent_combination_id=combination_id, notes="sweep variant"
        )
        job = enqueue_generation(
            db,
            checkpoint_id=checkpoint_id,
            combination_id=up.combination.id,
            subject_id=subject_id or None,
            seed=seed,
        )
        variants.append(
            {
                "swept_value": vec[sweep_index],
                "display_name": up.combination.display_name,
                "combination_id": up.combination.id,
                "job_id": job.id,
            }
        )

    return templates.TemplateResponse(
        request,
        "dialin/_variants.html",
        {
            "combination_id": combination_id,
            "rows": [],
            "total": 0.0,
            "sweep_variants": variants,
            "sweep_style": _style_name(db, style_id),
            "seed": seed,
            "flash": f"Queued {len(variants)} matched-seed sweep variants.",
            "flash_ok": True,
        },
    )
