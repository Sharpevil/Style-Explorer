"""Subjects & Content Categories service (design §5.5).

Subjects (test prompts) are content-only, category-tagged. The default
"everything else" category always exists. Editing a subject mid-session forks a
tracked variant (parent_prompt_id)."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ContentCategory, TestPrompt

DEFAULT_CATEGORY_NAME = "everything else"


def ensure_default_category(db: Session) -> ContentCategory:
    cat = db.scalar(select(ContentCategory).where(ContentCategory.is_default.is_(True)))
    if cat is None:
        cat = db.scalar(
            select(ContentCategory).where(func.lower(ContentCategory.name) == DEFAULT_CATEGORY_NAME)
        )
    if cat is None:
        cat = ContentCategory(name=DEFAULT_CATEGORY_NAME, is_default=True)
        db.add(cat)
        db.commit()
    return cat


def list_categories(db: Session) -> list[ContentCategory]:
    ensure_default_category(db)
    return list(db.scalars(select(ContentCategory).order_by(ContentCategory.is_default.desc(), ContentCategory.name)))


def create_category(db: Session, name: str) -> ContentCategory:
    existing = db.scalar(select(ContentCategory).where(func.lower(ContentCategory.name) == name.lower()))
    if existing:
        return existing
    cat = ContentCategory(name=name, is_default=False)
    db.add(cat)
    db.commit()
    return cat


# ----- subjects -----
def list_subjects(db: Session, *, query: str | None = None) -> list[TestPrompt]:
    stmt = select(TestPrompt)
    if query:
        like = f"%{query.lower()}%"
        stmt = stmt.where(
            func.lower(TestPrompt.name).like(like) | func.lower(TestPrompt.positive_content).like(like)
        )
    return list(db.scalars(stmt.order_by(TestPrompt.name)))


def get_subject(db: Session, sid: int) -> TestPrompt | None:
    return db.get(TestPrompt, sid)


def count_subjects(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(TestPrompt)) or 0


def create_subject(
    db: Session,
    *,
    name: str,
    positive_content: str,
    negative_content: str | None = None,
    content_category_id: int | None = None,
    notes: str | None = None,
    regional: dict | None = None,
    width: int | None = None,
    height: int | None = None,
    hires: bool | None = None,
) -> TestPrompt:
    if content_category_id is None:
        content_category_id = ensure_default_category(db).id
    subject = TestPrompt(
        name=name,
        positive_content=positive_content,
        negative_content=(negative_content or None),
        content_category_id=content_category_id,
        notes=(notes or None),
        regional=(regional or None),
        width=width,
        height=height,
        hires=hires,
    )
    db.add(subject)
    db.commit()
    return subject


def create_subject_from_metadata(db: Session, raw_text: str, *, rp_schema: list | None = None) -> TestPrompt | None:
    """Create a subject from an image's A1111/Forge ``parameters`` metadata — taking
    the prompt as the content (BREAKs preserved) and capturing Regional Prompter
    settings (so generating from this subject replays its regional layout)."""
    from app.core import regional as rp
    from app.core.metadata_parser import parse_a1111_parameters

    parsed = parse_a1111_parameters(raw_text or "")
    if not parsed.positive.strip():
        return None

    name = parsed.positive.split("BREAK")[0].split(",")[0].strip()[:50] or "imported subject"
    regional_data = None
    if parsed.has_regional and rp_schema:
        regional_data = {
            "args": rp.args_from_metadata(parsed.regional, rp_schema),
            "summary": rp.summary(parsed.regional),
            "meta": parsed.regional,
        }
    return create_subject(
        db,
        name=name,
        positive_content=parsed.positive,
        negative_content=parsed.negative or None,
        regional=regional_data,
        # carry the source image's size so generating from this subject matches it
        width=parsed.width,
        height=parsed.height,
    )


def update_subject(db: Session, sid: int, **fields) -> TestPrompt | None:
    subject = db.get(TestPrompt, sid)
    if subject is None:
        return None
    for k, v in fields.items():
        if hasattr(subject, k) and k not in ("id", "parent_prompt_id"):
            setattr(subject, k, v)
    db.commit()
    return subject


def fork_variant(db: Session, sid: int, **changes) -> TestPrompt | None:
    """Create a tracked variant child of an existing subject (design §5.5)."""
    parent = db.get(TestPrompt, sid)
    if parent is None:
        return None
    child = TestPrompt(
        name=changes.get("name", f"{parent.name} (variant)"),
        positive_content=changes.get("positive_content", parent.positive_content),
        negative_content=changes.get("negative_content", parent.negative_content),
        content_category_id=changes.get("content_category_id", parent.content_category_id),
        notes=changes.get("notes", parent.notes),
        parent_prompt_id=parent.id,
    )
    db.add(child)
    db.commit()
    return child


def delete_subject(db: Session, sid: int) -> bool:
    subject = db.get(TestPrompt, sid)
    if subject is None:
        return False
    db.delete(subject)
    db.commit()
    return True
