"""Unified Explore + Judge "Play" hub (design §9 flow 3, §13).

Friction-first: the page leads with the *assumed* intent as the dominant action.
- If images are ready, you land straight in judging (zero clicks).
- If nothing's ready, one big **Generate & judge** button auto-picks everything
  (checkpoint, bandit styles, a subject, hires ON), queues a batch, and drops you
  into judging as they bake.
- A **Compare ⇄ Rate** toggle switches between 1-v-1 comparison and single-image
  star rating. A small **Customize** side-path exposes the specifics.
- Per-image actions (bottom-center): reveal · keeper · re-roll seed · remove · dial-in · veto.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import explore
from app.core import generation_service as gs
from app.core import judging_service as js
from app.core import style_service
from app.core.checkpoint_service import list_checkpoints
from app.core.subject_service import list_subjects
from app.db.models import Combination, Generation, GenSource, Job, JobStatus
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()

_MODES = ("compare", "rate")


def _mode(value: str) -> str:
    return value if value in _MODES else "compare"


def _source(value: str | None) -> GenSource | None:
    """Parse the source toggle: 'generated'/'imported' → enum; anything else → None."""
    v = (value or "").strip().lower()
    if v == GenSource.GENERATED.value:
        return GenSource.GENERATED
    if v == GenSource.IMPORTED.value:
        return GenSource.IMPORTED
    return None


def _opt_int(value: str) -> int | None:
    value = (value or "").strip()
    try:
        return int(value) if value else None
    except ValueError:
        return None


def _tri_bool(value: str) -> bool | None:
    """Tri-state from a select: '' → None (auto/precedence), 'true'/'false' explicit."""
    v = (value or "").strip().lower()
    if v in ("true", "1", "on", "yes"):
        return True
    if v in ("false", "0", "off", "no"):
        return False
    return None


# --------------------------------------------------------------------------- #
# Deck context (handles every state: pair / star / baking / landing / setup)
# --------------------------------------------------------------------------- #
def _deck_context(db: Session, checkpoint_id: int | None, mode: str = "compare",
                  flash: str | None = None, source: str | None = None) -> dict:
    mode = _mode(mode)
    # The toggle always resolves to a concrete source; default to whichever the
    # library has more ready images of (so you land where there's something to judge).
    src = _source(source) or js.default_judging_source(db)
    cid = checkpoint_id or js.checkpoint_with_ready_images(db, source=src)
    judgement = (
        js.next_judgement(db, cid, prefer_star=(mode == "rate"), source=src)
        if cid else js.Judgement(mode="empty")
    )
    status = gs.queue_status(db)
    combos: dict[int, Combination | None] = {}
    for gen in (judgement.a, judgement.b, judgement.single):
        if gen is not None and gen.combination_id is not None:
            combos[gen.id] = db.get(Combination, gen.combination_id)

    n_checkpoints = len(list_checkpoints(db))
    n_styles = style_service.count_styles(db)
    return {
        "judgement": judgement,
        "checkpoint_id": cid or 0,
        "mode": mode,
        "source": src.value,
        # Pooled per-source totals (across all checkpoints) so the toggle reflects what
        # exists anywhere; switching source re-resolves to the best checkpoint for it.
        "source_counts": js.ready_source_counts(db),
        "flash": flash,
        "combos": combos,
        "status": status,
        "baking": (status.queued + status.running) > 0,
        "can_generate": n_checkpoints > 0 and n_styles > 0,
        "needs_setup": n_checkpoints == 0 or n_styles == 0,
        "no_checkpoints": n_checkpoints == 0,
        "no_styles": n_styles == 0,
        "checkpoints": list_checkpoints(db),
        "subjects": list_subjects(db),
    }


def _deck(request: Request, db: Session, checkpoint_id: int | None, mode: str = "compare",
          flash: str | None = None, source: str | None = None) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "judge/_deck.html", _deck_context(db, checkpoint_id, mode, flash, source)
    )


def _explicit_deck(request: Request, db: Session, *, checkpoint_id: int | None, mode: str,
                   judgement, flash: str | None = None, source: str | None = None) -> HTMLResponse:
    """Render a deck for a *specific* judgement (used to show a finished re-roll)."""
    combos: dict[int, Combination | None] = {}
    for gen in (judgement.a, judgement.b, judgement.single):
        if gen is not None and gen.combination_id is not None:
            combos[gen.id] = db.get(Combination, gen.combination_id)
    status = gs.queue_status(db)
    src = _source(source) or js.default_judging_source(db)
    return templates.TemplateResponse(
        request,
        "judge/_deck.html",
        {
            "judgement": judgement, "checkpoint_id": checkpoint_id or 0, "mode": _mode(mode),
            "source": src.value, "source_counts": js.ready_source_counts(db),
            "flash": flash, "combos": combos, "status": status,
            "baking": (status.queued + status.running) > 0,
            "can_generate": True, "needs_setup": False, "no_checkpoints": False, "no_styles": False,
            "checkpoints": list_checkpoints(db), "subjects": list_subjects(db),
        },
    )


def _rerolling_deck(request: Request, db: Session, *, checkpoint_id: int | None, mode: str,
                    job_id: int, partner_gen_id: int, flash: str | None = None,
                    source: str | None = None) -> HTMLResponse:
    """Render the 'waiting for the re-roll to bake' state (keeps the partner pinned)."""
    src = _source(source) or js.default_judging_source(db)
    return templates.TemplateResponse(
        request,
        "judge/_deck.html",
        {
            "rerolling": True, "judgement": None, "mode": _mode(mode), "source": src.value,
            "checkpoint_id": checkpoint_id or 0, "job_id": job_id, "flash": flash,
            "partner": (db.get(Generation, partner_gen_id) if partner_gen_id else None),
            "status": gs.queue_status(db), "combos": {}, "checkpoints": [], "subjects": [],
        },
    )


# --------------------------------------------------------------------------- #
# Page + deck
# --------------------------------------------------------------------------- #
@router.get("/judge", response_class=HTMLResponse)
def judge_page(request: Request, checkpoint_id: int = 0, source: str = "", db: Session = Depends(get_session)):
    # An explicit checkpoint (e.g. arriving from a Dial-In batch) wins so the user lands
    # on exactly that batch; otherwise pick the checkpoint with the most ready images.
    start_src = (_source(source) or js.default_judging_source(db)).value
    start = checkpoint_id or js.checkpoint_with_ready_images(db, source=_source(start_src)) or 0
    return templates.TemplateResponse(
        request, "judge/page.html", {"start_ckpt": start, "start_src": start_src}
    )


@router.get("/judge/next", response_class=HTMLResponse)
def judge_next(
    request: Request,
    checkpoint_id: int = 0,
    mode: str = "compare",
    source: str = "",
    db: Session = Depends(get_session),
):
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


# --------------------------------------------------------------------------- #
# Generate & judge (the big assumed action) + the Customize side-path
# --------------------------------------------------------------------------- #
@router.post("/judge/generate", response_class=HTMLResponse)
def judge_generate(
    request: Request,
    checkpoint_id: int = Form(0),
    subject_id: int = Form(0),
    mix_size: str = Form("1-3"),
    hires: str = Form(""),
    width: str = Form(""),
    height: str = Form(""),
    n: int = Form(0),
    mode: str = Form("compare"),
    db: Session = Depends(get_session),
):
    cid = checkpoint_id or js.default_generation_checkpoint(db)
    if cid is None or style_service.count_styles(db) == 0:
        return _deck(request, db, cid, _mode(mode))  # setup nudge

    if "-" in mix_size:
        lo, _, hi = mix_size.partition("-")
        mix: int | tuple[int, int] = (int(lo or 1), int(hi or 3)) if lo.strip().isdigit() else (1, 3)
    else:
        mix = int(mix_size) if mix_size.strip().isdigit() else 2

    count = n or max(6, get_settings().buffer_size)
    subjects = list_subjects(db)
    sid = subject_id or (subjects[0].id if subjects else None)

    # Hi-res: tri-state. Default (blank) → on for the big one-click action, but resolves
    # via subject/checkpoint precedence in the worker when left to "auto" from Customize.
    hires_enabled = _tri_bool(hires)
    candidates = explore.propose(db, checkpoint_id=cid, mix_size=mix, n=count)
    if candidates:
        explore.queue_candidates(
            db, checkpoint_id=cid, candidates=candidates, subject_id=sid,
            width=_opt_int(width), height=_opt_int(height), hires_enabled=hires_enabled,
        )
    # We just queued generated images — show the Generated source so they appear.
    return _deck(request, db, cid, _mode(mode), source=GenSource.GENERATED.value)


# --------------------------------------------------------------------------- #
# Recording judgements (deck carries the resolved checkpoint_id + mode)
# --------------------------------------------------------------------------- #
@router.post("/judge/vote", response_class=HTMLResponse)
def judge_vote(
    request: Request,
    gen_a_id: int = Form(...),
    gen_b_id: int = Form(...),
    winner: str = Form(...),
    checkpoint_id: int = Form(...),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    js.record_match(db, gen_a_id, gen_b_id, winner)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


@router.post("/judge/star", response_class=HTMLResponse)
def judge_star(
    request: Request,
    gen_id: int = Form(...),
    stars: int = Form(...),
    checkpoint_id: int = Form(...),
    mode: str = Form("rate"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    js.record_star(db, gen_id, stars)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


@router.post("/judge/veto", response_class=HTMLResponse)
def judge_veto(
    request: Request,
    combination_id: int = Form(...),
    checkpoint_id: int = Form(...),
    scope: str = Form("style_set"),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    js.record_veto(db, combination_id=combination_id, scope=scope, checkpoint_id=checkpoint_id)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


@router.post("/judge/keeper", response_class=HTMLResponse)
def judge_keeper(
    request: Request,
    gen_id: int = Form(...),
    checkpoint_id: int = Form(...),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    gs.toggle_keeper(db, gen_id)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


@router.post("/judge/hide", response_class=HTMLResponse)
def judge_hide(
    request: Request,
    gen_id: int = Form(...),
    checkpoint_id: int = Form(...),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    """Remove this single image from the judging pool (not the whole combination)."""
    gs.hide_generation(db, gen_id)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)


@router.post("/judge/reroll", response_class=HTMLResponse)
def judge_reroll(
    request: Request,
    gen_id: int = Form(...),
    checkpoint_id: int = Form(...),
    partner_gen_id: int = Form(0),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    """Remove this image from the pool and regenerate it (new seed). We then *wait*
    for the fresh draw and show it in place of the old one (the partner image stays
    pinned during the wait)."""
    if gs.get_generation(db, gen_id) is None:
        return _deck(request, db, checkpoint_id or None, _mode(mode), flash="Couldn't re-roll that image.", source=source)
    job = gs.requeue_with_new_seed(db, gen_id)
    gs.hide_generation(db, gen_id)  # a re-roll removes the old draw from the pool
    if job is None:
        return _deck(request, db, checkpoint_id or None, _mode(mode), flash="Couldn't re-roll that image.", source=source)
    return _rerolling_deck(
        request, db, checkpoint_id=checkpoint_id or None, mode=mode,
        job_id=job.id, partner_gen_id=partner_gen_id, source=source,
    )


@router.get("/judge/reroll/status", response_class=HTMLResponse)
def judge_reroll_status(
    request: Request,
    job_id: int,
    partner_gen_id: int = 0,
    checkpoint_id: int = 0,
    mode: str = "compare",
    source: str = "",
    db: Session = Depends(get_session),
):
    """Poll target: has the re-roll's fresh image finished baking yet?"""
    new_gen = db.scalar(select(Generation).where(Generation.job_id == job_id))
    if new_gen is not None and (new_gen.image_path or new_gen.external_path):
        partner = db.get(Generation, partner_gen_id) if partner_gen_id else None
        if partner is not None and not partner.is_hidden:
            judgement = js.Judgement(mode="pair", a=new_gen, b=partner)
        else:
            judgement = js.Judgement(mode="star", single=new_gen)
        return _explicit_deck(
            request, db, checkpoint_id=checkpoint_id or None, mode=mode,
            judgement=judgement, flash="✨ Your re-roll is ready.", source=source,
        )

    job = db.get(Job, job_id)
    if job is None or job.status == JobStatus.ERROR:
        return _deck(
            request, db, checkpoint_id or None, _mode(mode),
            flash="Re-roll couldn't render — that image's checkpoint may not be loadable in Forge.",
            source=source,
        )
    return _rerolling_deck(
        request, db, checkpoint_id=checkpoint_id or None, mode=mode,
        job_id=job_id, partner_gen_id=partner_gen_id, source=source,
    )


@router.post("/judge/undo", response_class=HTMLResponse)
def judge_undo(
    request: Request,
    checkpoint_id: int = Form(...),
    mode: str = Form("compare"),
    source: str = Form(""),
    db: Session = Depends(get_session),
):
    js.undo_last_judgement(db)
    return _deck(request, db, checkpoint_id or None, _mode(mode), source=source)
