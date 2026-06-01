"""Style library service (design §5.2).

Styles are added by pasting — including a first-run bulk paste of a whole
Dynamic-Prompts alternation block ``{a|b|c}`` (split + preview + commit). Each
style stores its literal template; its LoRA and weighted-tag slots are parsed out
and wired to the registry (by name or alias). Dedupe is by ``normalized_text``
(cosmetic noise folded). No categories; free-form notes only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.lora_service import resolve_lora
from app.core.styles import SLOT_LORA, normalize_style_text, parse_style, split_style_block
from app.db.models import SlotType, Style, StyleSlot

_SLOT_LORA_RE = re.compile(r"<[^>]*>")
_SLOT_TAG_RE = re.compile(r"\(([^():]*):-?\d+(?:\.\d+)?\)")


def derive_style_name(template: str) -> str:
    """Heuristic display name — usually the first artist tag / comma-segment."""
    first = template.split(",")[0].strip()
    cleaned = _SLOT_LORA_RE.sub("", first)
    cleaned = _SLOT_TAG_RE.sub(r"\1", cleaned).strip()
    if cleaned:
        return cleaned[:120]
    slots = parse_style(template)
    if slots:
        return slots[0].token[:120]
    return (template.strip()[:120]) or "style"


def _make_slots(db: Session, template: str) -> list[StyleSlot]:
    slots: list[StyleSlot] = []
    for idx, s in enumerate(parse_style(template)):
        lora_id = None
        if s.slot_type == SLOT_LORA:
            match = resolve_lora(db, s.token)
            lora_id = match.id if match else None
        slots.append(
            StyleSlot(
                slot_type=SlotType.LORA if s.slot_type == SLOT_LORA else SlotType.WEIGHTED_TAG,
                token=s.token,
                lora_id=lora_id,
                default_weight=s.weight,
                position=idx,
            )
        )
    return slots


@dataclass
class StyleUpsert:
    style: Style
    created: bool


def create_style(
    db: Session,
    template_text: str,
    *,
    name: str | None = None,
    negative_text: str | None = None,
    notes: str | None = None,
    commit: bool = True,
) -> StyleUpsert:
    """Create a style (deduped by normalized text). Returns existing if a match."""
    template_text = template_text.strip()
    normalized = normalize_style_text(template_text)
    existing = db.scalar(select(Style).where(Style.normalized_text == normalized))
    if existing is not None:
        return StyleUpsert(existing, created=False)

    style = Style(
        name=name or derive_style_name(template_text),
        template_text=template_text,
        normalized_text=normalized,
        negative_text=(negative_text or None),
        notes=(notes or None),
    )
    style.slots = _make_slots(db, template_text)
    db.add(style)
    if commit:
        db.commit()
    else:
        db.flush()
    return StyleUpsert(style, created=True)


def preview_block(block_text: str) -> list[str]:
    """Split a bulk alternation block into candidate style strings (no DB writes)."""
    return split_style_block(block_text)


def commit_block(db: Session, style_texts: list[str]) -> list[StyleUpsert]:
    """Bulk-create styles from a previewed/edited list."""
    out: list[StyleUpsert] = []
    for text in style_texts:
        text = text.strip()
        if not text:
            continue
        out.append(create_style(db, text, commit=False))
    db.commit()
    return out


def update_style(
    db: Session,
    style_id: int,
    *,
    name: str | None = None,
    template_text: str | None = None,
    negative_text: str | None = None,
    notes: str | None = None,
) -> Style | None:
    style = db.get(Style, style_id)
    if style is None:
        return None
    if name is not None:
        style.name = name
    if template_text is not None:
        style.template_text = template_text.strip()
        style.normalized_text = normalize_style_text(style.template_text)
        # re-parse slots
        style.slots = _make_slots(db, style.template_text)
    if negative_text is not None:
        style.negative_text = negative_text or None
    if notes is not None:
        style.notes = notes or None
    db.commit()
    return style


def delete_style(db: Session, style_id: int) -> bool:
    style = db.get(Style, style_id)
    if style is None:
        return False
    db.delete(style)
    db.commit()
    return True


def list_styles(db: Session, *, query: str | None = None, limit: int = 500, offset: int = 0) -> list[Style]:
    stmt = select(Style)
    if query:
        like = f"%{query.lower()}%"
        stmt = stmt.where(func.lower(Style.name).like(like) | Style.normalized_text.like(like))
    return list(db.scalars(stmt.order_by(Style.name).limit(limit).offset(offset)))


def count_styles(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Style)) or 0
