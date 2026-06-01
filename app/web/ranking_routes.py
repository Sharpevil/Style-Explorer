"""Rankings UI: tier-list + detailed ladder per checkpoint (§13)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import judging_service as js
from app.core.checkpoint_service import list_checkpoints
from app.core.subject_service import list_categories
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()


def _checkpoints_by_activity(db: Session):
    """Checkpoints ordered by how much they've been judged (most first)."""
    activity = js.checkpoint_activity(db)
    return sorted(
        list_checkpoints(db),
        key=lambda c: (activity.get(c.id, 0), c.name or ""),
        reverse=True,
    )


@router.get("/rankings", response_class=HTMLResponse)
def rankings_page(
    request: Request,
    checkpoint_id: int = 0,  # 0 = All checkpoints (the default, pooled view)
    include_stars: bool = True,
    db: Session = Depends(get_session),
):
    ladder = js.ladder_from_db(
        db, checkpoint_id=(checkpoint_id or None), include_stars=include_stars
    )
    return templates.TemplateResponse(
        request,
        "rankings/page.html",
        {
            "checkpoints": _checkpoints_by_activity(db),
            "checkpoint_id": checkpoint_id,
            "categories": list_categories(db),
            "include_stars": include_stars,
            "ladder": ladder,
        },
    )


@router.get("/rankings/ladder", response_class=HTMLResponse)
def rankings_ladder(
    request: Request,
    checkpoint_id: int = 0,
    category_id: list[int] = Query([]),
    include_stars: bool = True,
    db: Session = Depends(get_session),
):
    ladder = js.ladder_from_db(
        db,
        checkpoint_id=(checkpoint_id or None),
        category_ids=(category_id or None),
        include_stars=include_stars,
    )
    return templates.TemplateResponse(request, "rankings/_ladder.html", {"ladder": ladder})
