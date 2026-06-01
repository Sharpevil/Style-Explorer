"""Regional Prompter: metadata parsing + alwayson arg rebuild + subject capture."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import regional as rp
from app.core import subject_service
from app.core.metadata_parser import parse_a1111_parameters
from app.db.models import Base

_RP_TEXT = (
    "1girl BREAK red dress BREAK blue sky\n"
    "Steps: 8, Sampler: Euler a, Seed: 1, Size: 512x512, Model: x, "
    'RP Active: True, RP Divide mode: Matrix, RP Matrix submode: Columns, '
    'RP Ratios: "1,1", RP Base Ratios: 0.2, RP Use Base: False, RP Use Common: True, '
    "RP Use Ncommon: False, RP Calc Mode: Latent"
)

# 20-arg schema (defaults), mirroring the live Regional Prompter signature.
_SCHEMA = [
    False, False, "Matrix", "Columns", "Mask", "Prompt", "1,1", "0.2",
    False, False, False, "Attention", [False], "0", "0", "0.4", None, "0", "0", False,
]


def test_metadata_parses_rp_keys_and_breaks() -> None:
    p = parse_a1111_parameters(_RP_TEXT)
    assert p.has_regional
    assert "BREAK" in p.positive  # regional structure preserved in the prompt
    assert p.regional["RP Divide mode"] == "Matrix"
    assert p.regional["RP Matrix submode"] == "Columns"
    assert p.regional["RP Ratios"] == "1,1"  # quote-aware: internal comma kept as one value


def test_args_from_metadata_overrides_the_right_indices() -> None:
    p = parse_a1111_parameters(_RP_TEXT)
    args = rp.args_from_metadata(p.regional, _SCHEMA)
    assert len(args) == len(_SCHEMA)
    assert args[0] is True                 # active
    assert args[3] == "Columns"            # main split
    assert args[6] == "1,1"                # ratios
    assert args[9] is True                 # use common (bool-coerced)
    assert args[11] == "Latent"            # calc mode


def test_summary_is_human_readable() -> None:
    p = parse_a1111_parameters(_RP_TEXT)
    assert rp.summary(p.regional) == "Matrix · Columns · 1,1"


def test_create_subject_from_metadata_captures_regions() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        subj = subject_service.create_subject_from_metadata(db, _RP_TEXT, rp_schema=_SCHEMA)
        assert subj is not None
        assert "BREAK" in subj.positive_content
        assert subj.regional and subj.regional["args"][0] is True
        assert subj.regional["summary"] == "Matrix · Columns · 1,1"

        # No RP schema available -> still a subject, just no regional data.
        plain = subject_service.create_subject_from_metadata(
            db, "just a cat\nSteps: 8, Seed: 2, Size: 64x64, Model: x", rp_schema=None
        )
        assert plain is not None and plain.regional is None
