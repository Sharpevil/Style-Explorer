"""Checkpoint UI: list, edit settings + default prompts, import, copy, reconcile (§5.4)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from pathlib import Path

from app.config import get_settings
from app.core import app_state
from app.core import checkpoint_service as cps
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()

_PATH_KEY = "checkpoint_defaults_path"


def _resolved_defaults_path() -> str:
    """Last UI-set path wins, else the configured/.env default."""
    saved = app_state.get_value(_PATH_KEY)
    if saved:
        return str(saved)
    cfg = get_settings().checkpoint_defaults_path
    return str(cfg) if cfg else ""


@router.get("/checkpoints", response_class=HTMLResponse)
def checkpoints_page(request: Request, q: str = "", db: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "checkpoints/list.html",
        {
            "checkpoints": cps.list_checkpoints(db, query=q or None),
            "q": q,
            "total": cps.count_checkpoints(db),
            "defaults_path": _resolved_defaults_path(),
        },
    )


@router.post("/checkpoints/import", response_class=HTMLResponse)
def checkpoints_import(
    request: Request,
    path: str = Form(""),
    overwrite: bool = Form(False),
    db: Session = Depends(get_session),
):
    resolved = (path or "").strip() or _resolved_defaults_path()
    flash_ok = False
    if not resolved:
        flash = "Enter the path to your checkpoint_defaults.json."
    elif not Path(resolved).exists():
        flash = f"File not found: {resolved}"
    else:
        r = cps.import_defaults(db, resolved, overwrite=overwrite)
        app_state.set_value(_PATH_KEY, resolved)  # remember for next time
        flash = f"Imported from {resolved}: {r.created} new, {r.updated} updated, {r.skipped} skipped."
        flash_ok = True
    return templates.TemplateResponse(
        request,
        "checkpoints/_list_body.html",
        {"checkpoints": cps.list_checkpoints(db), "flash": flash, "flash_ok": flash_ok},
    )


@router.post("/checkpoints/reconcile", response_class=HTMLResponse)
def checkpoints_reconcile(request: Request, db: Session = Depends(get_session)):
    res = cps.reconcile_with_forge(db)
    if "error" in res:
        flash, flash_ok = f"Reconcile failed: {res['error']}", False
    else:
        flash = f"Matched {res['matched']} checkpoints to Forge titles (of {res['total_titles']} models)."
        flash_ok = True
    return templates.TemplateResponse(
        request,
        "checkpoints/_list_body.html",
        {"checkpoints": cps.list_checkpoints(db), "flash": flash, "flash_ok": flash_ok},
    )


@router.get("/checkpoints/{cid}", response_class=HTMLResponse)
def checkpoint_detail(request: Request, cid: int, db: Session = Depends(get_session)):
    cp = cps.get_checkpoint(db, cid)
    if cp is None:
        return RedirectResponse("/checkpoints", status_code=303)
    return templates.TemplateResponse(
        request,
        "checkpoints/detail.html",
        {"cp": cp, "all_checkpoints": cps.list_checkpoints(db), "hires": cp.hires_fix or {}},
    )


@router.post("/checkpoints/{cid}", response_class=HTMLResponse)
def checkpoint_update(
    request: Request,
    cid: int,
    base_family: str = Form(""),
    sampler: str = Form(""),
    scheduler: str = Form(""),
    steps: int = Form(0),
    cfg_scale: float = Form(0.0),
    clip_skip: int = Form(0),
    base_width: int = Form(0),
    base_height: int = Form(0),
    default_positive: str = Form(""),
    default_negative: str = Form(""),
    hr_enabled: bool = Form(False),
    hr_upscaler: str = Form(""),
    hr_steps: int = Form(0),
    hr_denoise: float = Form(0.0),
    hr_scale: float = Form(0.0),
    notes: str = Form(""),
    db: Session = Depends(get_session),
):
    cp = cps.get_checkpoint(db, cid)
    hires = dict(cp.hires_fix or {}) if cp else {}
    hires.update(
        {
            "enabled": hr_enabled,
            "upscaler": hr_upscaler or hires.get("upscaler"),
            "hires_steps": hr_steps or None,
            "denoise": hr_denoise or None,
            "scale": hr_scale or None,
        }
    )
    cps.update_checkpoint(
        db,
        cid,
        base_family=base_family or None,
        sampler=sampler or None,
        scheduler=scheduler or None,
        steps=steps or None,
        cfg_scale=cfg_scale or None,
        clip_skip=clip_skip or None,
        base_width=base_width or None,
        base_height=base_height or None,
        default_positive=default_positive or None,
        default_negative=default_negative or None,
        hires_fix=hires,
        notes=notes or None,
    )
    return RedirectResponse(f"/checkpoints/{cid}", status_code=303)


@router.post("/checkpoints/{cid}/copy", response_class=HTMLResponse)
def checkpoint_copy(request: Request, cid: int, new_name: str = Form(...), db: Session = Depends(get_session)):
    cp = cps.copy_from_similar(db, cid, new_name.strip())
    if cp is None:
        return templates.TemplateResponse(
            request,
            "checkpoints/_list_body.html",
            {"checkpoints": cps.list_checkpoints(db), "flash": "Copy failed (name exists or source missing).", "flash_ok": False},
        )
    return RedirectResponse(f"/checkpoints/{cp.id}", status_code=303)
