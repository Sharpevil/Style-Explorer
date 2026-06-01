"""Top-level UI routes (M0 stub: dashboard shell + live Forge status)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import models
from app.db.session import get_session
from app.forge import make_client
from app.web.templating import templates

router = APIRouter()


def _counts(db: Session) -> dict[str, int]:
    def n(model) -> int:
        return db.scalar(select(func.count()).select_from(model)) or 0

    return {
        "loras": n(models.Lora),
        "styles": n(models.Style),
        "combinations": n(models.Combination),
        "checkpoints": n(models.Checkpoint),
        "subjects": n(models.TestPrompt),
        "categories": n(models.ContentCategory),
        "generations": n(models.Generation),
    }


@router.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_session)) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "index.html",
        {"counts": _counts(db)},
    )


@router.get("/forge/status", response_class=HTMLResponse)
def forge_status(request: Request) -> HTMLResponse:
    """HTMX partial: current Forge connection status (polled / on-demand)."""
    status = make_client().status()
    return templates.TemplateResponse(
        request,
        "partials/forge_status.html",
        {"status": status},
    )
