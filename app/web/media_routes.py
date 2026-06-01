"""Serve a generation's image/thumbnail by id, resolving both copied (data-dir)
and in-place-referenced (imported, external_path) images uniformly."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Generation
from app.db.session import get_session

router = APIRouter()


def _full_path(g: Generation):
    s = get_settings()
    if g.external_path and Path(g.external_path).is_file():
        return Path(g.external_path)
    if g.image_path:
        p = s.images_dir / g.image_path
        if p.is_file():
            return p
    return None


@router.get("/img/{gen_id}")
def serve_image(gen_id: int, db: Session = Depends(get_session)):
    g = db.get(Generation, gen_id)
    if g is None:
        return Response(status_code=404)
    p = _full_path(g)
    if p is not None:
        return FileResponse(p)
    # last resort: the cached thumbnail
    if g.thumb_path:
        tp = get_settings().thumbs_dir / g.thumb_path
        if tp.is_file():
            return FileResponse(tp)
    return Response(status_code=404)


@router.get("/thumb/{gen_id}")
def serve_thumb(gen_id: int, db: Session = Depends(get_session)):
    g = db.get(Generation, gen_id)
    if g is None:
        return Response(status_code=404)
    if g.thumb_path:
        tp = get_settings().thumbs_dir / g.thumb_path
        if tp.is_file():
            return FileResponse(tp)
    p = _full_path(g)
    return FileResponse(p) if p is not None else Response(status_code=404)
