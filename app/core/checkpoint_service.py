"""Checkpoint service (design §5.4): list/edit settings + default prompts,
copy-from-similar, importer wrapper, and Forge title reconciliation."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.checkpoint_defaults import ImportResult, import_checkpoint_defaults
from app.db.models import Checkpoint
from app.forge import ForgeError, make_client

# Render-setting fields a checkpoint owns (copied on copy-from-similar).
_SETTING_FIELDS = (
    "base_family", "sampler", "scheduler", "steps", "cfg_scale", "clip_skip",
    "base_width", "base_height", "hires_fix", "extra_params",
    "default_positive", "default_negative",
)


def list_checkpoints(db: Session, *, query: str | None = None) -> list[Checkpoint]:
    stmt = select(Checkpoint)
    if query:
        stmt = stmt.where(func.lower(Checkpoint.name).like(f"%{query.lower()}%"))
    return list(db.scalars(stmt.order_by(Checkpoint.name)))


def get_checkpoint(db: Session, cid: int) -> Checkpoint | None:
    return db.get(Checkpoint, cid)


def count_checkpoints(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Checkpoint)) or 0


def update_checkpoint(db: Session, cid: int, **fields) -> Checkpoint | None:
    cp = db.get(Checkpoint, cid)
    if cp is None:
        return None
    for k, v in fields.items():
        if hasattr(cp, k) and k not in ("id", "name"):
            setattr(cp, k, v)
    db.commit()
    return cp


def copy_from_similar(db: Session, source_id: int, new_name: str) -> Checkpoint | None:
    """Create a new checkpoint seeded with a similar one's settings + default prompt."""
    src = db.get(Checkpoint, source_id)
    if src is None:
        return None
    if db.scalar(select(Checkpoint).where(Checkpoint.name == new_name)):
        return None  # name collision
    cp = Checkpoint(name=new_name)
    for f in _SETTING_FIELDS:
        setattr(cp, f, getattr(src, f))
    cp.notes = f"Copied from {src.name}"
    db.add(cp)
    db.commit()
    return cp


def import_defaults(db: Session, path: str, *, overwrite: bool = False) -> ImportResult:
    return import_checkpoint_defaults(db, path, overwrite=overwrite)


def reconcile_with_forge(db: Session, client=None) -> dict:
    """Match each checkpoint to a Forge model title (which carries the [hash]) and
    stash it in extra_params['forge_title'] for reliable override_settings later."""
    client = client or make_client()
    try:
        titles = [m["title"] for m in client.get_sd_models()]
    except ForgeError as e:
        return {"error": str(e)}

    matched = 0
    for cp in db.scalars(select(Checkpoint)):
        # cp.name is the extension key, e.g. "sd\\nova....safetensors"; the Forge
        # title is that plus " [hash]".
        title = next((t for t in titles if cp.name and cp.name in t), None)
        if title:
            extra = dict(cp.extra_params or {})
            extra["forge_title"] = title
            cp.extra_params = extra
            matched += 1
    db.commit()
    return {"matched": matched, "total_titles": len(titles)}
