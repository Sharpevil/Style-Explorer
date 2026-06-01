"""Render-size + hires precedence: explicit override → subject default → checkpoint default."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.assembly import build_render_payload
from app.core.subject_service import create_subject
from app.db.models import Base, Checkpoint


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        cp = Checkpoint(
            name="ck",
            base_width=768,
            base_height=1152,
            hires_fix={"enabled": True, "denoise": 0.4},
        )
        s.add(cp)
        s.commit()
        s.cp_id = cp.id
        yield s


def test_checkpoint_default_when_nothing_specified(db: Session) -> None:
    payload = build_render_payload(db, checkpoint_id=db.cp_id)
    assert payload["width"] == 768 and payload["height"] == 1152
    assert payload.get("enable_hr") is True  # checkpoint hires_fix.enabled


def test_subject_default_overrides_checkpoint(db: Session) -> None:
    subj = create_subject(db, name="wide", positive_content="1girl", width=1024, height=512, hires=False)
    payload = build_render_payload(db, checkpoint_id=db.cp_id, subject_id=subj.id)
    assert payload["width"] == 1024 and payload["height"] == 512
    # subject's hires=False beats the checkpoint's enabled=True
    assert payload.get("enable_hr") is None


def test_explicit_override_beats_subject_and_checkpoint(db: Session) -> None:
    subj = create_subject(db, name="wide", positive_content="1girl", width=1024, height=512, hires=False)
    payload = build_render_payload(
        db, checkpoint_id=db.cp_id, subject_id=subj.id,
        width=640, height=640, hires_enabled=True,
    )
    assert payload["width"] == 640 and payload["height"] == 640
    assert payload.get("enable_hr") is True  # explicit hires on


def test_subject_without_size_falls_through_to_checkpoint(db: Session) -> None:
    # subject has a hires preference but no size -> size from checkpoint, hires from subject
    subj = create_subject(db, name="plain", positive_content="1girl", hires=True)
    payload = build_render_payload(db, checkpoint_id=db.cp_id, subject_id=subj.id)
    assert payload["width"] == 768 and payload["height"] == 1152
    assert payload.get("enable_hr") is True
