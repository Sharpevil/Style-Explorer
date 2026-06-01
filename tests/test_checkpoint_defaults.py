"""Checkpoint-defaults importer — parsing + DB upsert (hermetic fixture)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.checkpoint_defaults import parse_defaults
from app.core.checkpoint_defaults import import_checkpoint_defaults
from app.db.models import Base, Checkpoint

FIXTURE = {
    "__auto_load__": True,  # must be skipped
    "sd\\novaOrangeXL_reV30.safetensors": {
        "txt2img_default_prompt": {"type": "textarea", "value": "masterpiece, best quality,"},
        "txt2img_width": {"type": "slider", "value": 960},
        "txt2img_height": {"type": "slider", "value": 1280},
        "txt2img_cfg_scale": {"type": "slider", "value": 4},
        "txt2img_steps": {"type": "slider", "value": 30},
        "txt2img_sampling": {"type": "dropdown", "value": "Euler a"},
        "txt2img_scheduler": {"type": "dropdown", "value": "Karras"},
        "txt2img_hr": {"type": "accordion_checkbox", "value": True},
        "txt2img_hr_upscaler": {"type": "dropdown", "value": "remacri_original"},
        "txt2img_hires_steps": {"type": "slider", "value": 15},
        "txt2img_denoising_strength": {"type": "slider", "value": 0.4},
        "txt2img_hr_scale": {"type": "slider", "value": 1.5},
        "txt2img_distilled_cfg_scale": {"type": "slider", "value": 3.5},
    },
    "sd\\someFluxThing.safetensors": {
        "txt2img_default_prompt": {"type": "textarea", "value": ""},  # empty -> None
        "txt2img_width": {"type": "slider", "value": 1024},
    },
}


def test_parse_skips_auto_load_and_maps_fields() -> None:
    parsed = parse_defaults(FIXTURE)
    assert len(parsed) == 2  # __auto_load__ skipped
    nova = next(p for p in parsed if "nova" in p.key.lower())
    assert nova.name == "novaOrangeXL_reV30"
    assert nova.base_family == "SDXL"
    assert nova.sampler == "Euler a"
    assert nova.scheduler == "Karras"
    assert nova.steps == 30
    assert nova.cfg_scale == 4.0
    assert nova.base_width == 960 and nova.base_height == 1280
    assert nova.hires_fix["enabled"] is True
    assert nova.hires_fix["upscaler"] == "remacri_original"
    assert nova.hires_fix["denoise"] == 0.4
    assert nova.extra_params["distilled_cfg_scale"] == 3.5
    assert nova.default_positive == "masterpiece, best quality,"
    # not captured by the extension:
    assert nova.default_negative is None
    assert nova.clip_skip is None


def test_base_family_flux_detected() -> None:
    parsed = parse_defaults(FIXTURE)
    flux = next(p for p in parsed if "flux" in p.key.lower())
    assert flux.base_family == "Flux"
    assert flux.default_positive is None  # empty string -> None


@pytest.fixture()
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_import_upsert(session: Session, tmp_path) -> None:
    import json

    p = tmp_path / "checkpoint_defaults.json"
    p.write_text(json.dumps(FIXTURE), encoding="utf-8")

    r1 = import_checkpoint_defaults(session, p)
    assert r1.created == 2 and r1.skipped == 0
    assert session.scalar(select(Checkpoint).where(Checkpoint.name.like("%nova%"))).steps == 30

    # Re-import without overwrite -> all skipped.
    r2 = import_checkpoint_defaults(session, p)
    assert r2.created == 0 and r2.skipped == 2

    # Overwrite refreshes.
    FIXTURE["sd\\novaOrangeXL_reV30.safetensors"]["txt2img_steps"]["value"] = 99
    p.write_text(json.dumps(FIXTURE), encoding="utf-8")
    r3 = import_checkpoint_defaults(session, p, overwrite=True)
    assert r3.updated == 2
    assert session.scalar(select(Checkpoint).where(Checkpoint.name.like("%nova%"))).steps == 99
    assert any("Negative prompts" in w for w in r3.warnings)
