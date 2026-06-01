"""Explore UI: bandit explore/exploit proposal + queue (design §8, §13.4)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import explore
from app.core import style_service as styles
from app.core.checkpoint_service import list_checkpoints
from app.core.subject_service import list_subjects
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()

# Mix-size dropdown options -> the int / (min, max) the engine understands.
MIX_OPTIONS = ["1", "2", "3", "1-2", "2-3", "1-3"]


def _parse_mix_size(value: str) -> int | tuple[int, int]:
    """"2" -> 2 ; "1-3" -> (1, 3). Unknown input falls back to an exact 2."""
    value = (value or "").strip()
    if "-" in value:
        lo, _, hi = value.partition("-")
        try:
            return (int(lo), int(hi))
        except ValueError:
            return 2
    try:
        return int(value)
    except ValueError:
        return 2


def _form_context(db: Session) -> dict:
    return {
        "checkpoints": list_checkpoints(db),
        "subjects": list_subjects(db),
        "all_styles": styles.list_styles(db),
        "mix_options": MIX_OPTIONS,
    }


@router.get("/explore", response_class=HTMLResponse)
def explore_page(request: Request, db: Session = Depends(get_session)):
    return templates.TemplateResponse(request, "explore/page.html", _form_context(db))


def _opt_int(value: str) -> int | None:
    value = (value or "").strip()
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _tri_bool(value: str) -> bool | None:
    v = (value or "").strip().lower()
    if v in ("true", "1", "on", "yes"):
        return True
    if v in ("false", "0", "off", "no"):
        return False
    return None


@router.post("/explore/queue", response_class=HTMLResponse)
def explore_queue(
    request: Request,
    checkpoint_id: int = Form(...),
    mix_size: str = Form("2"),
    subject_id: int = Form(0),
    pool_style_id: list[int] = Form([]),
    pinned_style_id: list[int] = Form([]),
    n: int = Form(8),
    width: str = Form(""),
    height: str = Form(""),
    hires: str = Form(""),
    db: Session = Depends(get_session),
):
    mix = _parse_mix_size(mix_size)
    candidates = explore.propose(
        db,
        checkpoint_id=checkpoint_id,
        mix_size=mix,
        n=max(1, n),
        pool_style_ids=pool_style_id or None,
        pinned_style_ids=pinned_style_id or None,
    )

    if not candidates:
        return templates.TemplateResponse(
            request,
            "explore/_result.html",
            {"queued": [], "group": None, "flash": "No candidates could be proposed — add styles or widen the pool."},
        )

    group = explore.queue_candidates(
        db,
        checkpoint_id=checkpoint_id,
        candidates=candidates,
        subject_id=subject_id or None,
        width=_opt_int(width),
        height=_opt_int(height),
        hires_enabled=_tri_bool(hires),
        origin="requested",  # the user deliberately configured this Explore run
    )

    # Human-readable name for each proposed/queued combination.
    name_by_id = {s.id: s.name for s in styles.list_styles(db)}
    display = [
        " + ".join(name_by_id.get(sid, f"#{sid}") for sid in c.style_ids)
        for c in candidates
    ]

    return templates.TemplateResponse(
        request,
        "explore/_result.html",
        {
            "queued": display,
            "group": group,
            "checkpoint_id": checkpoint_id,
            "flash": f"Proposed and queued {len(display)} combinations for judging.",
        },
    )
