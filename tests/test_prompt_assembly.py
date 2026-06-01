"""Layered prompt assembly."""
from __future__ import annotations

from app.core.prompt_assembly import assemble_prompt
from app.core.styles import render_style


def test_layers_checkpoint_styles_subject() -> None:
    result = assemble_prompt(
        checkpoint_positive="masterpiece, best quality",
        checkpoint_negative="worst quality, lowres",
        style_fragments=["wlop, <lora:wlop_xl:0.8>", "studio ghibli"],
        subject_positive="1girl, standing, forest",
        subject_negative="blurry",
    )
    assert result.positive == (
        "masterpiece, best quality, wlop, <lora:wlop_xl:0.8>, studio ghibli, "
        "1girl, standing, forest"
    )
    assert result.negative == "worst quality, lowres, blurry"


def test_handles_empty_layers_cleanly() -> None:
    result = assemble_prompt(
        checkpoint_positive=None,
        checkpoint_negative=None,
        style_fragments=["wlop"],
        subject_positive="1girl",
    )
    assert result.positive == "wlop, 1girl"
    assert result.negative == ""


def test_integrates_with_render_style() -> None:
    rendered = render_style("wlop, <lora:wlop_xl:0.8>", multiplier=0.5)
    result = assemble_prompt(
        checkpoint_positive="q",
        checkpoint_negative=None,
        style_fragments=[rendered],
        subject_positive="1girl",
    )
    assert result.positive == "q, wlop, <lora:wlop_xl:0.4>, 1girl"
