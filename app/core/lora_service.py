"""LoRA registry service (design §5.1).

Pulled from Forge's ``/sdapi/v1/loras`` (fallback: filesystem scan). Every LoRA
defaults to ``kind=style``; the user flips the handful of slider/effect ones.
Trigger words are an optional manual field (they usually already live inside the
pasted Style strings — §14, no scraping). Re-scan is non-destructive: it adds new
LoRAs and refreshes paths but preserves user-set ``kind``/``trigger_words``/``notes``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.models import Lora, LoraKind
from app.forge import ForgeError, make_client


@dataclass
class ScanResult:
    created: int = 0
    updated: int = 0
    total_seen: int = 0
    error: str | None = None


def scan_loras(db: Session, client=None) -> ScanResult:
    """Upsert the LoRA registry from Forge. Non-destructive to user edits."""
    client = client or make_client()
    try:
        entries = client.get_loras()
    except ForgeError as e:
        return ScanResult(error=str(e))

    now = datetime.now(timezone.utc)
    result = ScanResult(total_seen=len(entries))
    for entry in entries:
        name = entry.get("name")
        if not name:
            continue
        alias = entry.get("alias") or None
        path = entry.get("path") or None
        existing = db.scalar(select(Lora).where(Lora.name == name))
        if existing is None:
            db.add(
                Lora(
                    name=name,
                    alias=alias,
                    file_path=path,
                    default_weight=1.0,
                    kind=LoraKind.STYLE,  # default; user flips sliders/effects
                    scanned_at=now,
                )
            )
            result.created += 1
        else:
            # refresh discovery fields only; keep user-set kind/triggers/notes
            existing.alias = alias or existing.alias
            existing.file_path = path or existing.file_path
            existing.scanned_at = now
            result.updated += 1
    db.commit()
    return result


def list_loras(
    db: Session,
    *,
    query: str | None = None,
    kind: LoraKind | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[Lora]:
    stmt = select(Lora)
    if query:
        like = f"%{query.lower()}%"
        stmt = stmt.where(
            or_(func.lower(Lora.name).like(like), func.lower(Lora.alias).like(like))
        )
    if kind is not None:
        stmt = stmt.where(Lora.kind == kind)
    stmt = stmt.order_by(Lora.name).limit(limit).offset(offset)
    return list(db.scalars(stmt))


def count_loras(db: Session, *, kind: LoraKind | None = None) -> int:
    stmt = select(func.count()).select_from(Lora)
    if kind is not None:
        stmt = stmt.where(Lora.kind == kind)
    return db.scalar(stmt) or 0


def update_lora(
    db: Session,
    lora_id: int,
    *,
    kind: LoraKind | None = None,
    trigger_words: str | None = None,
    default_weight: float | None = None,
    notes: str | None = None,
) -> Lora | None:
    lora = db.get(Lora, lora_id)
    if lora is None:
        return None
    if kind is not None:
        lora.kind = kind
    if trigger_words is not None:
        lora.trigger_words = trigger_words or None
    if default_weight is not None:
        lora.default_weight = default_weight
    if notes is not None:
        lora.notes = notes or None
    db.commit()
    return lora


def resolve_lora(db: Session, token: str) -> Lora | None:
    """Find a registry LoRA matching a style-slot token (by name or alias)."""
    return db.scalar(
        select(Lora).where(or_(Lora.name == token, Lora.alias == token)).limit(1)
    )
