"""Insight dashboard UI (design §7.7, §9 flow 6): cross-checkpoint roll-up,
ingredient view, and the Rejected list with un-veto."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import insights
from app.core.checkpoint_service import list_checkpoints
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


@router.get("/insights/cross", response_class=HTMLResponse)
def insights_cross(
    request: Request,
    lens: str = "average",
    db: Session = Depends(get_session),
):
    if lens not in ("average", "consistent"):
        lens = "average"
    rows = insights.cross_checkpoint_rollup(db, lens=lens)
    checkpoints = list_checkpoints(db)
    # Stable column order for the per-checkpoint breakdown.
    cp_names = [cp.name for cp in checkpoints]
    return templates.TemplateResponse(
        request,
        "insights/cross.html",
        {
            "rows": rows,
            "lens": lens,
            "checkpoint_names": cp_names,
        },
    )


@router.get("/insights/ingredients", response_class=HTMLResponse)
def insights_ingredients(
    request: Request,
    checkpoint_id: int = 0,
    db: Session = Depends(get_session),
):
    checkpoints = list_checkpoints(db)
    scope = None if checkpoint_id == 0 else checkpoint_id
    rows = insights.ingredient_stats(db, checkpoint_id=scope)
    return templates.TemplateResponse(
        request,
        "insights/ingredients.html",
        {
            "rows": rows,
            "checkpoints": checkpoints,
            "checkpoint_id": checkpoint_id,
        },
    )


@router.get("/rejected", response_class=HTMLResponse)
def rejected_page(request: Request, db: Session = Depends(get_session)):
    vetoes = insights.list_active_vetoes(db)
    return templates.TemplateResponse(
        request,
        "insights/rejected.html",
        {"vetoes": vetoes},
    )


@router.post("/rejected/{veto_id}/unveto", response_class=HTMLResponse)
def rejected_unveto(
    request: Request,
    veto_id: int,
    db: Session = Depends(get_session),
):
    removed = insights.remove_veto(db, veto_id)
    vetoes = insights.list_active_vetoes(db)
    return templates.TemplateResponse(
        request,
        "insights/rejected.html",
        {"vetoes": vetoes, "body_only": True, "removed": removed},
    )
