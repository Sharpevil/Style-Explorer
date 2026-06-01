"""Bridge: assemble a final prompt + render payload for a (checkpoint, combination,
subject) triple (design §2 prompt assembly). Used by the M1 "preview prompt" and by
M2 generation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app.core.combination_service import get_combination, resolve_combination
from app.core.prompt_assembly import AssembledPrompt, assemble_prompt
from app.db.models import Checkpoint, Generation, TestPrompt


@dataclass
class AssemblyResult:
    prompt: AssembledPrompt
    total_style_lora_weight: float
    style_fragments: list[str]
    checkpoint_name: str


def assemble_for(
    db: Session,
    *,
    checkpoint_id: int,
    combination_id: Optional[int] = None,
    subject_id: Optional[int] = None,
) -> Optional[AssemblyResult]:
    cp = db.get(Checkpoint, checkpoint_id)
    if cp is None:
        return None

    fragments: list[str] = []
    total_w = 0.0
    if combination_id is not None:
        combo = get_combination(db, combination_id)
        if combo is not None:
            resolved = resolve_combination(db, combo)
            fragments = resolved.style_fragments
            total_w = resolved.total_style_lora_weight

    subject = db.get(TestPrompt, subject_id) if subject_id else None
    prompt = assemble_prompt(
        checkpoint_positive=cp.default_positive,
        checkpoint_negative=cp.default_negative,
        style_fragments=fragments,
        subject_positive=subject.positive_content if subject else None,
        subject_negative=subject.negative_content if subject else None,
    )
    return AssemblyResult(
        prompt=prompt,
        total_style_lora_weight=total_w,
        style_fragments=fragments,
        checkpoint_name=cp.name,
    )


def build_render_payload(
    db: Session,
    *,
    checkpoint_id: int,
    combination_id: Optional[int] = None,
    subject_id: Optional[int] = None,
    seed: int = -1,
    width: Optional[int] = None,
    height: Optional[int] = None,
    hires_enabled: Optional[bool] = None,
) -> Optional[dict]:
    """Build a Forge txt2img payload from the checkpoint's owned settings + the
    assembled prompt. In-flight overrides: width/height and hires on/off (§2).

    ``hr_additional_modules`` is auto-injected by ``ForgeClient.txt2img`` so hires
    works on this Forge build (see CLAUDE.md findings).
    """
    cp = db.get(Checkpoint, checkpoint_id)
    if cp is None:
        return None
    res = assemble_for(db, checkpoint_id=checkpoint_id, combination_id=combination_id, subject_id=subject_id)
    if res is None:
        return None

    subject = db.get(TestPrompt, subject_id) if subject_id else None
    # Size + hires precedence: explicit override → subject default → checkpoint default.
    eff_width = width or (subject.width if subject else None) or cp.base_width or 1024
    eff_height = height or (subject.height if subject else None) or cp.base_height or 1024
    eff_hires = hires_enabled
    if eff_hires is None and subject is not None and subject.hires is not None:
        eff_hires = subject.hires

    forge_title = (cp.extra_params or {}).get("forge_title") or cp.name
    payload: dict = {
        "prompt": res.prompt.positive,
        "negative_prompt": res.prompt.negative,
        "steps": cp.steps or 30,
        "cfg_scale": cp.cfg_scale or 7,
        "sampler_name": cp.sampler or "Euler a",
        "scheduler": cp.scheduler or "Automatic",
        "width": eff_width,
        "height": eff_height,
        "seed": seed,
        "override_settings": {"sd_model_checkpoint": forge_title},
    }
    if cp.clip_skip:
        payload["override_settings"]["CLIP_stop_at_last_layers"] = cp.clip_skip

    _apply_hires(payload, cp.hires_fix or {}, eff_hires)

    # Regional Prompter: replay the subject's captured regions (alwayson script).
    if subject is not None and subject.regional and subject.regional.get("args"):
        from app.core.regional import alwayson_scripts as rp_alwayson

        payload.setdefault("alwayson_scripts", {}).update(rp_alwayson(subject.regional["args"]))
    return payload


def _apply_hires(payload: dict, hf: dict, hires_enabled: Optional[bool]) -> None:
    enabled = hf.get("enabled", False) if hires_enabled is None else hires_enabled
    if not enabled:
        return
    payload.update(
        {
            "enable_hr": True,
            "denoising_strength": hf.get("denoise") or 0.4,
            "hr_upscaler": hf.get("upscaler") or "Latent",
            "hr_second_pass_steps": hf.get("hires_steps") or 0,
        }
    )
    if hf.get("scale"):
        payload["hr_scale"] = hf["scale"]
    if hf.get("resize_x"):
        payload["hr_resize_x"] = hf["resize_x"]
    if hf.get("resize_y"):
        payload["hr_resize_y"] = hf["resize_y"]


def build_payload_from_generation(
    db: Session,
    source: Generation,
    *,
    seed: int = -1,
    hires_enabled: Optional[bool] = None,
) -> Optional[dict]:
    """Rebuild a Forge txt2img payload from a stored generation's own prompt +
    settings (used to *re-roll* an imported/raw image with a new seed, when there's
    no combination to resolve from)."""
    cp = db.get(Checkpoint, source.checkpoint_id)
    if cp is None:
        return None
    forge_title = (cp.extra_params or {}).get("forge_title") or cp.name
    payload: dict = {
        "prompt": source.full_positive or (cp.default_positive or ""),
        "negative_prompt": source.full_negative or (cp.default_negative or ""),
        "steps": source.steps or cp.steps or 30,
        "cfg_scale": source.cfg_scale or cp.cfg_scale or 7,
        "sampler_name": source.sampler or cp.sampler or "Euler a",
        "scheduler": source.scheduler or cp.scheduler or "Automatic",
        "width": source.width or cp.base_width or 1024,
        "height": source.height or cp.base_height or 1024,
        "seed": seed,
        "override_settings": {"sd_model_checkpoint": forge_title},
    }
    if cp.clip_skip:
        payload["override_settings"]["CLIP_stop_at_last_layers"] = cp.clip_skip
    _apply_hires(payload, source.hires_fix or cp.hires_fix or {}, hires_enabled)
    return payload
