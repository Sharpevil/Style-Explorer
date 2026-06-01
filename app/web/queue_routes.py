"""Queue view + controls (design §6): see what's pending, tell requested from
auto-queued, and cancel jobs before Forge ever renders them."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import queue_service as q
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


@router.get("/queue", response_class=HTMLResponse)
def queue_page(request: Request, db: Session = Depends(get_session)):
    return templates.TemplateResponse(request, "queue/page.html", {"view": q.list_queue(db)})


@router.get("/queue/list", response_class=HTMLResponse)
def queue_list(request: Request, db: Session = Depends(get_session)):
    """Self-refresh target: re-render just the list."""
    return templates.TemplateResponse(request, "queue/_list.html", {"view": q.list_queue(db)})


@router.post("/queue/{job_id}/cancel", response_class=HTMLResponse)
def queue_cancel(request: Request, job_id: int, db: Session = Depends(get_session)):
    cancelled = q.cancel_job(db, job_id)
    flash = "Cancelled that job." if cancelled else "Too late — that job is already rendering."
    return templates.TemplateResponse(request, "queue/_list.html", {"view": q.list_queue(db), "flash": flash})


@router.post("/queue/cancel-auto", response_class=HTMLResponse)
def queue_cancel_auto(request: Request, db: Session = Depends(get_session)):
    n = q.cancel_queued(db, origin=q.ORIGIN_AUTO)
    return templates.TemplateResponse(
        request, "queue/_list.html", {"view": q.list_queue(db), "flash": f"Cancelled {n} auto-queued job(s)."}
    )


@router.post("/queue/cancel-all", response_class=HTMLResponse)
def queue_cancel_all(request: Request, db: Session = Depends(get_session)):
    n = q.cancel_queued(db)
    return templates.TemplateResponse(
        request, "queue/_list.html", {"view": q.list_queue(db), "flash": f"Cancelled {n} queued job(s)."}
    )
