"""Subjects: width/height/hires on create/update + size capture from metadata."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.subject_service import (
    create_subject,
    create_subject_from_metadata,
    get_subject,
    update_subject,
)
from app.db.models import Base


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_create_subject_stores_size_and_hires(db: Session) -> None:
    subj = create_subject(db, name="portrait", positive_content="1girl", width=832, height=1216, hires=True)
    assert subj.width == 832 and subj.height == 1216 and subj.hires is True


def test_create_subject_size_optional(db: Session) -> None:
    subj = create_subject(db, name="plain", positive_content="1girl")
    assert subj.width is None and subj.height is None and subj.hires is None


def test_update_subject_edits_size_and_hires(db: Session) -> None:
    subj = create_subject(db, name="p", positive_content="1girl")
    update_subject(db, subj.id, name="renamed", width=1024, height=1024, hires=False)
    again = get_subject(db, subj.id)
    assert again.name == "renamed"
    assert again.width == 1024 and again.height == 1024 and again.hires is False


def test_create_subject_from_metadata_captures_size(db: Session) -> None:
    raw = (
        "1girl, forest, soft light\n"
        "Negative prompt: blurry\n"
        "Steps: 30, Sampler: Euler a, CFG scale: 7, Seed: 123, Size: 832x1216, Model: someckpt"
    )
    subj = create_subject_from_metadata(db, raw)
    assert subj is not None
    assert subj.width == 832 and subj.height == 1216
