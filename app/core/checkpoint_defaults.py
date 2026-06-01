"""Importer for the user's Forge "checkpoint-defaults" extension (design §5.4, §14).

Format (reverse-engineered from the extension at build time — M0 task):
  ``checkpoint_defaults.json`` is a dict keyed by the Forge checkpoint identifier
  (e.g. ``"sd\\gemCollection_sapphire.safetensors"`` — the model-dropdown value,
  a subfolder-relative path with a backslash separator). Each value is a dict of
  ``elem_id -> {"type": <widget>, "value": <v>}`` captured from the Forge UI.

  A special top-level key ``"__auto_load__"`` (bool) is NOT a checkpoint and is
  skipped.

Important: the extension captures only a **positive** "Default Prompt"
(``txt2img_default_prompt``, which Forge *prepends* to the prompt) and a hires
prompt. It does **not** store a negative prompt or clip-skip. So this importer
populates ``default_positive`` + all render settings; ``default_negative`` and
``clip_skip`` are left ``None`` for the user to fill in on the Checkpoints screen.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Checkpoint

AUTO_LOAD_KEY = "__auto_load__"


@dataclass
class ParsedCheckpointDefault:
    """One checkpoint's defaults, mapped onto our Checkpoint fields."""

    key: str  # the raw Forge identifier, e.g. "sd\\foo.safetensors"
    name: str  # cleaned display name, e.g. "foo"
    file_path: str
    base_family: Optional[str]
    sampler: Optional[str]
    scheduler: Optional[str]
    steps: Optional[int]
    cfg_scale: Optional[float]
    clip_skip: Optional[int]  # always None from this source
    base_width: Optional[int]
    base_height: Optional[int]
    hires_fix: dict[str, Any]
    extra_params: dict[str, Any]
    default_positive: Optional[str]
    default_negative: Optional[str]  # always None from this source

    def as_checkpoint_kwargs(self) -> dict[str, Any]:
        return {
            "name": self.key,  # canonical = Forge identifier (matches override_settings later)
            "file_path": self.file_path,
            "base_family": self.base_family,
            "sampler": self.sampler,
            "scheduler": self.scheduler,
            "steps": self.steps,
            "cfg_scale": self.cfg_scale,
            "clip_skip": self.clip_skip,
            "base_width": self.base_width,
            "base_height": self.base_height,
            "hires_fix": self.hires_fix or None,
            "extra_params": self.extra_params or None,
            "default_positive": self.default_positive,
            "default_negative": self.default_negative,
        }


@dataclass
class ImportResult:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    parsed: list[ParsedCheckpointDefault] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Pure parsing (no DB) — easily unit-tested
# --------------------------------------------------------------------------- #
def _val(entry: dict, elem_id: str) -> Any:
    """Return the ``value`` for an elem_id within a checkpoint entry, or None."""
    item = entry.get(elem_id)
    if isinstance(item, dict):
        return item.get("value")
    return None


def _clean_name(key: str) -> str:
    """``sd\\novaOrangeXL_reV30.safetensors`` -> ``novaOrangeXL_reV30``."""
    tail = key.replace("\\", "/").split("/")[-1]
    for ext in (".safetensors", ".ckpt", ".gguf", ".sft"):
        if tail.lower().endswith(ext):
            return tail[: -len(ext)]
    return tail


def _infer_base_family(key: str) -> Optional[str]:
    """Best-effort family detection from the filename (purely informational)."""
    n = key.lower()
    if "flux" in n:
        return "Flux"
    if "pony" in n:
        return "Pony"
    if "noob" in n:
        return "NoobAI"
    if "illustrious" in n or "_il" in n or "illust" in n:
        return "Illustrious"
    if "xl" in n:
        return "SDXL"
    return None


def _as_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _as_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse_entry(key: str, entry: dict) -> ParsedCheckpointDefault:
    hires_fix = {
        "enabled": bool(_val(entry, "txt2img_hr")) if _val(entry, "txt2img_hr") is not None else None,
        "upscaler": _val(entry, "txt2img_hr_upscaler"),
        "hires_steps": _as_int(_val(entry, "txt2img_hires_steps")),
        "denoise": _as_float(_val(entry, "txt2img_denoising_strength")),
        "scale": _as_float(_val(entry, "txt2img_hr_scale")),
        "resize_x": _as_int(_val(entry, "txt2img_hr_resize_x")),
        "resize_y": _as_int(_val(entry, "txt2img_hr_resize_y")),
        "hr_cfg": _as_float(_val(entry, "txt2img_hr_cfg")),
        "hr_distilled_cfg": _as_float(_val(entry, "txt2img_hr_distilled_cfg")),
        "hr_checkpoint": _val(entry, "hr_checkpoint"),
        "hr_sampler": _val(entry, "hr_sampler"),
        "hr_scheduler": _val(entry, "hr_scheduler"),
        "hr_prompt": _val(entry, "txt2img_default_hr_prompt") or None,
    }
    # Drop all-None hires noise but keep enabled flag meaning.
    hires_fix = {k: v for k, v in hires_fix.items() if v is not None}

    extra_params = {
        "source": "checkpoint-defaults-extension",
        "distilled_cfg_scale": _as_float(_val(entry, "txt2img_distilled_cfg_scale")),
        "vae_te": _val(entry, "forge_vae_te"),
    }
    extra_params = {k: v for k, v in extra_params.items() if v is not None}

    dp = _val(entry, "txt2img_default_prompt")
    return ParsedCheckpointDefault(
        key=key,
        name=_clean_name(key),
        file_path=key,
        base_family=_infer_base_family(key),
        sampler=_val(entry, "txt2img_sampling"),
        scheduler=_val(entry, "txt2img_scheduler"),
        steps=_as_int(_val(entry, "txt2img_steps")),
        cfg_scale=_as_float(_val(entry, "txt2img_cfg_scale")),
        clip_skip=None,  # not captured by the extension
        base_width=_as_int(_val(entry, "txt2img_width")),
        base_height=_as_int(_val(entry, "txt2img_height")),
        hires_fix=hires_fix,
        extra_params=extra_params,
        default_positive=(dp.strip() if isinstance(dp, str) and dp.strip() else None),
        default_negative=None,  # not captured by the extension
    )


def parse_defaults(data: dict) -> list[ParsedCheckpointDefault]:
    out: list[ParsedCheckpointDefault] = []
    for key, entry in data.items():
        if key == AUTO_LOAD_KEY:
            continue
        if not isinstance(entry, dict):
            continue
        out.append(parse_entry(key, entry))
    return out


def parse_file(path: str | Path) -> list[ParsedCheckpointDefault]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return parse_defaults(data)


# --------------------------------------------------------------------------- #
# DB import (upsert by checkpoint name)
# --------------------------------------------------------------------------- #
def import_checkpoint_defaults(
    db: Session,
    path: str | Path,
    *,
    overwrite: bool = False,
) -> ImportResult:
    """Upsert parsed defaults into the ``checkpoint`` table.

    ``overwrite=False`` (default) leaves existing checkpoints untouched (records
    a skip); ``overwrite=True`` refreshes their settings from the file.
    """
    result = ImportResult()
    parsed = parse_file(path)
    result.parsed = parsed

    for pcd in parsed:
        existing = db.scalar(select(Checkpoint).where(Checkpoint.name == pcd.key))
        kwargs = pcd.as_checkpoint_kwargs()
        if existing is None:
            db.add(Checkpoint(**kwargs))
            result.created += 1
        elif overwrite:
            for k, v in kwargs.items():
                if k == "name":
                    continue
                setattr(existing, k, v)
            result.updated += 1
        else:
            result.skipped += 1

        if pcd.default_negative is None and pcd.default_positive is not None:
            # informational, deduped below
            pass

    if any(p.clip_skip is None for p in parsed):
        result.warnings.append(
            "clip-skip is not stored by the checkpoint-defaults extension; left unset."
        )
    if all(p.default_negative is None for p in parsed):
        result.warnings.append(
            "Negative prompts are not stored by the checkpoint-defaults extension; "
            "default_negative left empty for you to fill in."
        )

    db.commit()
    return result
