"""Cold-start IMPORT UI (design §9 flow 2, §14).

Frictionless "dump your images and start rating": point at a folder (referenced
in place, no copy) or drop files; each image's checkpoint is auto-detected from
its metadata, so no checkpoint selection is required.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core import app_state
from app.core import import_service
from app.core.checkpoint_service import list_checkpoints
from app.db.session import get_session
from app.web.templating import templates

router = APIRouter()

_BATCH_TYPES = (import_service.BATCH_COMPARABLE, import_service.BATCH_UNRELATED)
_FOLDER_KEY = "import_folder"


def _ckpt(value: int) -> int | None:
    """0 (the 'auto-detect' option) -> None."""
    return value or None


def _result(request: Request, db: Session, result, flash: str, flash_ok: bool = True) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "import/_result.html",
        {"result": result, "flash": flash, "flash_ok": flash_ok},
    )


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request, db: Session = Depends(get_session)):
    return templates.TemplateResponse(
        request,
        "import/page.html",
        {
            "checkpoints": list_checkpoints(db),
            "last_folder": app_state.get_value(_FOLDER_KEY, ""),
        },
    )


@router.post("/import/folder", response_class=HTMLResponse)
def import_from_folder(
    request: Request,
    folder: str = Form(""),
    recursive: bool = Form(True),
    checkpoint_id: int = Form(0),
    db: Session = Depends(get_session),
):
    folder = (folder or "").strip().strip('"')
    if not folder:
        return _result(request, db, None, "Paste the folder where your images live.", False)
    from pathlib import Path

    if not Path(folder).is_dir():
        return _result(request, db, None, f"That folder doesn't exist: {folder}", False)

    result = import_service.import_folder(
        db,
        folder=folder,
        recursive=recursive,
        batch_type=import_service.BATCH_COMPARABLE,
        checkpoint_id=_ckpt(checkpoint_id),
    )
    app_state.set_value(_FOLDER_KEY, folder)
    if not result.items:
        return _result(request, db, result, f"No images found in {folder}.", False)
    n_ckpts = len(result.checkpoint_ids)
    flash = (
        f"Imported {len(result.items)} image(s) from {n_ckpts} checkpoint(s) — "
        f"referenced in place, nothing copied. {result.matched_count} matched a style set, "
        f"{result.created_combinations} new combination(s)."
    )
    return _result(request, db, result, flash)


@router.post("/import/files", response_class=HTMLResponse)
def import_files(
    request: Request,
    checkpoint_id: int = Form(0),
    files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_session),
):
    uploads: list[tuple[str, bytes]] = []
    for f in files:
        if not f.filename:
            continue
        raw = f.file.read()
        if raw:
            uploads.append((f.filename, raw))
    if not uploads:
        return _result(request, db, None, "Choose at least one image file.", False)

    result = import_service.import_uploads(
        db,
        uploads=uploads,
        batch_type=import_service.BATCH_COMPARABLE,
        checkpoint_id=_ckpt(checkpoint_id),
    )
    flash = (
        f"Imported {len(result.items)} uploaded image(s) across "
        f"{len(result.checkpoint_ids)} checkpoint(s). {result.matched_count} matched a style set."
    )
    return _result(request, db, result, flash)


# --------------------------------------------------------------------------- #
# Create SUBJECTS from images (captures Dynamic Prompts text + Regional Prompter)
# --------------------------------------------------------------------------- #
def _subjects_result(request: Request, db: Session, subjects, flash: str, flash_ok: bool = True) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "import/_subjects_result.html",
        {"subjects": subjects, "flash": flash, "flash_ok": flash_ok},
    )


def _blob_texts(blob: str) -> list[str]:
    chunks, current = [], []
    for line in (blob or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip() == "---":
            chunks.append("\n".join(current)); current = []
        else:
            current.append(line)
    chunks.append("\n".join(current))
    return [c for c in (chunk.strip() for chunk in chunks) if c]


@router.post("/import/subjects/folder", response_class=HTMLResponse)
def import_subjects_folder(request: Request, folder: str = Form(""), recursive: bool = Form(True),
                           db: Session = Depends(get_session)):
    from pathlib import Path

    folder = (folder or "").strip().strip('"')
    if not folder or not Path(folder).is_dir():
        return _subjects_result(request, db, [], f"Folder not found: {folder or '(empty)'}", False)
    texts = import_service.texts_from_folder(folder, recursive=recursive)
    subjects = import_service.import_as_subjects(db, raw_texts=texts)
    app_state.set_value(_FOLDER_KEY, folder)
    return _subjects_result(request, db, subjects, f"Created {len(subjects)} subject(s) from {folder}.")


@router.post("/import/subjects/files", response_class=HTMLResponse)
def import_subjects_files(request: Request, files: list[UploadFile] = File(default=[]),
                          db: Session = Depends(get_session)):
    uploads = [(f.filename, f.file.read()) for f in files if f.filename]
    texts = import_service.texts_from_uploads([(n, r) for n, r in uploads if r])
    if not texts:
        return _subjects_result(request, db, [], "No readable image metadata in those files.", False)
    subjects = import_service.import_as_subjects(db, raw_texts=texts)
    return _subjects_result(request, db, subjects, f"Created {len(subjects)} subject(s).")


@router.post("/import/subjects/text", response_class=HTMLResponse)
def import_subjects_text(request: Request, blob: str = Form(""), db: Session = Depends(get_session)):
    texts = _blob_texts(blob)
    if not texts:
        return _subjects_result(request, db, [], "Paste at least one image's metadata.", False)
    subjects = import_service.import_as_subjects(db, raw_texts=texts)
    return _subjects_result(request, db, subjects, f"Created {len(subjects)} subject(s).")


@router.post("/import", response_class=HTMLResponse)
def import_text(
    request: Request,
    blob: str = Form(""),
    checkpoint_id: int = Form(0),
    db: Session = Depends(get_session),
):
    """Advanced: import from pasted metadata text (no image stored)."""
    chunks: list[str] = []
    current: list[str] = []
    for line in (blob or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.strip() == "---":
            chunks.append("\n".join(current))
            current = []
        else:
            current.append(line)
    chunks.append("\n".join(current))
    raw_texts = [c for c in (chunk.strip() for chunk in chunks) if c]
    if not raw_texts:
        return _result(request, db, None, "Paste at least one image's metadata.", False)

    result = import_service.import_texts(
        db, raw_texts=raw_texts, batch_type=import_service.BATCH_COMPARABLE, checkpoint_id=_ckpt(checkpoint_id)
    )
    flash = (
        f"Imported {len(result.items)} metadata record(s) (no image stored). "
        f"{result.matched_count} matched a style set."
    )
    return _result(request, db, result, flash)
