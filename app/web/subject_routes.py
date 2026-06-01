"""Subjects & Content Categories UI (design §5.5)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import subject_service as subj
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


def _opt_int(value: str) -> int | None:
    value = (value or "").strip()
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _tri_bool(value: str) -> bool | None:
    """Tri-state from a select: '' → None (auto), 'true' → True, 'false' → False."""
    v = (value or "").strip().lower()
    if v in ("true", "1", "on", "yes"):
        return True
    if v in ("false", "0", "off", "no"):
        return False
    return None


def _ctx(db: Session, **extra):
    ctx = {
        "subjects": subj.list_subjects(db),
        "categories": subj.list_categories(db),
        "total": subj.count_subjects(db),
    }
    ctx.update(extra)
    return ctx


@router.get("/subjects", response_class=HTMLResponse)
def subjects_page(request: Request, db: Session = Depends(get_session)):
    return templates.TemplateResponse(request, "subjects/page.html", _ctx(db))


@router.post("/subjects/categories", response_class=HTMLResponse)
def category_create(request: Request, name: str = Form(...), db: Session = Depends(get_session)):
    subj.create_category(db, name.strip())
    return templates.TemplateResponse(request, "subjects/_body.html", _ctx(db, flash=f"Added category '{name}'."))


@router.post("/subjects", response_class=HTMLResponse)
def subject_create(
    request: Request,
    name: str = Form(...),
    positive_content: str = Form(...),
    negative_content: str = Form(""),
    content_category_id: int = Form(0),
    width: str = Form(""),
    height: str = Form(""),
    hires: str = Form(""),
    db: Session = Depends(get_session),
):
    subj.create_subject(
        db,
        name=name,
        positive_content=positive_content,
        negative_content=negative_content or None,
        content_category_id=content_category_id or None,
        width=_opt_int(width),
        height=_opt_int(height),
        hires=_tri_bool(hires),
    )
    return templates.TemplateResponse(request, "subjects/_body.html", _ctx(db, flash=f"Added subject '{name}'."))


@router.post("/subjects/{sid}/edit", response_class=HTMLResponse)
def subject_edit(
    request: Request,
    sid: int,
    name: str = Form(...),
    positive_content: str = Form(...),
    negative_content: str = Form(""),
    content_category_id: int = Form(0),
    width: str = Form(""),
    height: str = Form(""),
    hires: str = Form(""),
    db: Session = Depends(get_session),
):
    subj.update_subject(
        db,
        sid,
        name=name,
        positive_content=positive_content,
        negative_content=negative_content or None,
        content_category_id=content_category_id or None,
        width=_opt_int(width),
        height=_opt_int(height),
        hires=_tri_bool(hires),
    )
    return templates.TemplateResponse(request, "subjects/_body.html", _ctx(db, flash=f"Saved '{name}'."))


@router.post("/subjects/{sid}/fork", response_class=HTMLResponse)
def subject_fork(request: Request, sid: int, db: Session = Depends(get_session)):
    subj.fork_variant(db, sid)
    return templates.TemplateResponse(request, "subjects/_body.html", _ctx(db, flash="Forked a variant."))


@router.post("/subjects/{sid}/delete", response_class=HTMLResponse)
def subject_delete(request: Request, sid: int, db: Session = Depends(get_session)):
    subj.delete_subject(db, sid)
    return templates.TemplateResponse(request, "subjects/_body.html", _ctx(db))
