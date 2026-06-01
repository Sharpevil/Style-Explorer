"""Library UI: LoRA registry, Style library, Combination builder (design §5)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import combination_service as combos
from app.core import lora_service as loras
from app.core import style_service as styles
from app.core.assembly import assemble_for
from app.core.checkpoint_service import list_checkpoints
from app.core.subject_service import list_subjects
from app.db.models import LoraKind
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


# --------------------------------------------------------------------------- #
# LoRA registry
# --------------------------------------------------------------------------- #
def _kind(value: str | None) -> LoraKind | None:
    if not value:
        return None
    try:
        return LoraKind(value)
    except ValueError:
        return None


@router.get("/library/loras", response_class=HTMLResponse)
def loras_page(request: Request, q: str = "", kind: str = "", db: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "library/loras.html",
        {
            "loras": loras.list_loras(db, query=q or None, kind=_kind(kind), limit=200),
            "q": q,
            "kind": kind,
            "total": loras.count_loras(db),
            "n_style": loras.count_loras(db, kind=LoraKind.STYLE),
            "n_slider": loras.count_loras(db, kind=LoraKind.SLIDER_EFFECT),
            "kinds": list(LoraKind),
        },
    )


@router.get("/library/loras/table", response_class=HTMLResponse)
def loras_table(request: Request, q: str = "", kind: str = "", db: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "library/_loras_table.html",
        {"loras": loras.list_loras(db, query=q or None, kind=_kind(kind), limit=200), "kinds": list(LoraKind)},
    )


@router.post("/library/loras/scan", response_class=HTMLResponse)
def loras_scan(request: Request, db: Session = Depends(get_session)):
    result = loras.scan_loras(db)
    flash = (
        f"Scan failed: {result.error}" if result.error
        else f"Scanned {result.total_seen} LoRAs (added {result.created})."
    )
    return templates.TemplateResponse(
        request,
        "library/_loras_table.html",
        {
            "loras": loras.list_loras(db, limit=200),
            "kinds": list(LoraKind),
            "flash": flash,
            "flash_ok": not result.error,
        },
    )


@router.post("/library/loras/{lora_id}", response_class=HTMLResponse)
def lora_update(
    request: Request,
    lora_id: int,
    kind: str = Form(""),
    trigger_words: str = Form(""),
    default_weight: float = Form(1.0),
    db: Session = Depends(get_session),
):
    lora = loras.update_lora(
        db, lora_id, kind=_kind(kind), trigger_words=trigger_words, default_weight=default_weight
    )
    return templates.TemplateResponse(
        request, "library/_lora_row.html", {"lora": lora, "kinds": list(LoraKind), "saved": True}
    )


# --------------------------------------------------------------------------- #
# Style library
# --------------------------------------------------------------------------- #
@router.get("/library/styles", response_class=HTMLResponse)
def styles_page(request: Request, q: str = "", db: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "library/styles.html",
        {"styles": styles.list_styles(db, query=q or None), "q": q, "total": styles.count_styles(db)},
    )


@router.post("/library/styles", response_class=HTMLResponse)
def style_create(
    request: Request,
    template_text: str = Form(...),
    name: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_session),
):
    up = styles.create_style(db, template_text, name=name or None, notes=notes or None)
    flash = f"Added '{up.style.name}'." if up.created else f"Already had '{up.style.name}'."
    return templates.TemplateResponse(
        request,
        "library/_styles_list.html",
        {"styles": styles.list_styles(db), "flash": flash, "flash_ok": True},
    )


@router.post("/library/styles/preview", response_class=HTMLResponse)
def styles_preview(request: Request, block_text: str = Form(...)):
    return templates.TemplateResponse(
        request, "library/_style_preview.html", {"candidates": styles.preview_block(block_text)}
    )


@router.post("/library/styles/commit", response_class=HTMLResponse)
def styles_commit(request: Request, style_text: list[str] = Form([]), db: Session = Depends(get_session)):
    ups = styles.commit_block(db, style_text)
    n_new = sum(1 for u in ups if u.created)
    return templates.TemplateResponse(
        request,
        "library/_styles_list.html",
        {
            "styles": styles.list_styles(db),
            "flash": f"Committed {len(ups)} styles ({n_new} new, {len(ups) - n_new} already existed).",
            "flash_ok": True,
        },
    )


@router.post("/library/styles/{style_id}/delete", response_class=HTMLResponse)
def style_delete(request: Request, style_id: int, db: Session = Depends(get_session)):
    styles.delete_style(db, style_id)
    return templates.TemplateResponse(
        request, "library/_styles_list.html", {"styles": styles.list_styles(db)}
    )


# --------------------------------------------------------------------------- #
# Combination builder
# --------------------------------------------------------------------------- #
@router.get("/library/combinations", response_class=HTMLResponse)
def combinations_page(request: Request, db: Session = Depends(get_session)):
    combo_list = combos.list_combinations(db)
    resolved = {c.id: combos.resolve_combination(db, c) for c in combo_list}
    return templates.TemplateResponse(
        request,
        "library/combinations.html",
        {
            "combinations": combo_list,
            "resolved": resolved,
            "all_styles": styles.list_styles(db),
            "checkpoints": list_checkpoints(db),
            "subjects": list_subjects(db),
            "total": combos.count_combinations(db),
        },
    )


@router.post("/library/combinations", response_class=HTMLResponse)
def combination_build(
    request: Request,
    style_id: list[int] = Form([]),
    weight: list[float] = Form([]),
    name_override: str = Form(""),
    db: Session = Depends(get_session),
):
    items = [
        combos.StyleWeightInput(sid, weight[i] if i < len(weight) else 1.0)
        for i, sid in enumerate(style_id)
    ]
    flash = None
    if items:
        up = combos.build_combination(db, items, name_override=name_override or None)
        flash = f"Built '{up.combination.display_name}'." if up.created else "That combination already exists."
    else:
        flash = "Pick at least one style."
    combo_list = combos.list_combinations(db)
    resolved = {c.id: combos.resolve_combination(db, c) for c in combo_list}
    return templates.TemplateResponse(
        request,
        "library/_combinations_list.html",
        {"combinations": combo_list, "resolved": resolved, "flash": flash, "flash_ok": True},
    )


@router.post("/library/assemble", response_class=HTMLResponse)
def assemble_preview(
    request: Request,
    checkpoint_id: int = Form(...),
    combination_id: int = Form(0),
    subject_id: int = Form(0),
    db: Session = Depends(get_session),
):
    res = assemble_for(
        db,
        checkpoint_id=checkpoint_id,
        combination_id=combination_id or None,
        subject_id=subject_id or None,
    )
    return templates.TemplateResponse(request, "library/_assemble_result.html", {"res": res})
