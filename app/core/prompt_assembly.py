"""Prompt assembly (design §2).

Every generation's prompt is layered:
  positive = checkpoint.default_positive + resolved Combination styles + Subject content
  negative = checkpoint.default_negative + (dormant style negatives) + Subject negatives

Pure functions only (no DB).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


def _join(fragments: list[str | None]) -> str:
    """Join non-empty fragments with ', ', then tidy comma/space noise."""
    parts = [f.strip() for f in fragments if f and f.strip()]
    s = ", ".join(parts)
    s = re.sub(r"\s*,\s*", ", ", s)          # normalize comma spacing
    s = re.sub(r"(,\s*){2,}", ", ", s)        # collapse repeated commas
    s = re.sub(r"\s+", " ", s)
    return s.strip().strip(",").strip()


@dataclass
class AssembledPrompt:
    positive: str
    negative: str


def assemble_prompt(
    *,
    checkpoint_positive: str | None,
    checkpoint_negative: str | None,
    style_fragments: list[str],
    subject_positive: str | None,
    subject_negative: str | None = None,
    style_negatives: list[str] | None = None,
) -> AssembledPrompt:
    """Layer checkpoint defaults + resolved styles + subject into final prompts.

    ``style_fragments`` are already-rendered style strings (see
    ``app.core.styles.render_style``). ``style_negatives`` are dormant today
    (positive-only), but the parameter exists so the layering is complete.
    """
    positive = _join([checkpoint_positive, *style_fragments, subject_positive])
    negative = _join([checkpoint_negative, *(style_negatives or []), subject_negative])
    return AssembledPrompt(positive=positive, negative=negative)
