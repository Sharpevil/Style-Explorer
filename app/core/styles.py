"""Style parsing, normalization, bulk-block splitting, and re-rendering (design §2, §5.2).

A **Style** is stored as a literal template string. We auto-parse its *weight-bearing
slots* — ``<lora:NAME:W>`` (and ``<lyco:...>``) and ``(tag:W)`` — into editable,
sweepable knobs, then can re-render the template with resolved weights.

Pure functions only (no DB), so this is easily unit-tested.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# <lora:NAME:W> / <lyco:NAME:W>  (weight optional). NAME has no ':' or '>'.
_LORA_RE = re.compile(r"<(lora|lyco):([^:>]+?)(?::(-?\d+(?:\.\d+)?))?>")
# (content:W) innermost weighted tag; content may contain escaped chars (\( \)).
_TAG_RE = re.compile(r"\(((?:\\.|[^()\\])*?):(-?\d+(?:\.\d+)?)\)")

_DP_WEIGHT_PREFIX = re.compile(r"^\s*\d+(?:\.\d+)?::")  # Dynamic-Prompts "3::value"

# Bracket pairs tracked for top-level pipe splitting.
_OPENERS = {"{": "}", "(": ")", "[": "]", "<": ">"}
_CLOSERS = {v: k for k, v in _OPENERS.items()}

SLOT_LORA = "lora"
SLOT_WEIGHTED_TAG = "weighted_tag"


@dataclass
class Slot:
    slot_type: str          # SLOT_LORA | SLOT_WEIGHTED_TAG
    token: str              # the LoRA NAME, or the tag content
    weight: float           # parsed weight (1.0 if a LoRA omitted it)
    start: int              # char offset into the template (inclusive)
    end: int                # char offset (exclusive)
    raw: str                # the original matched substring
    lora_prefix: str = ""   # "lora" | "lyco" for LoRA slots


def _fmt_weight(w: float) -> str:
    """Compact weight formatting: 1.0 -> '1', 0.80 -> '0.8', -0.0 -> '0'."""
    s = f"{w:.4f}".rstrip("0").rstrip(".")
    if s in ("", "-0", "-"):
        return "0"
    return s


def parse_style(template: str) -> list[Slot]:
    """Extract weight-bearing slots from a style template, sorted by position."""
    slots: list[Slot] = []
    for m in _LORA_RE.finditer(template):
        weight = float(m.group(3)) if m.group(3) is not None else 1.0
        slots.append(
            Slot(
                slot_type=SLOT_LORA,
                token=m.group(2).strip(),
                weight=weight,
                start=m.start(),
                end=m.end(),
                raw=m.group(0),
                lora_prefix=m.group(1),
            )
        )
    for m in _TAG_RE.finditer(template):
        slots.append(
            Slot(
                slot_type=SLOT_WEIGHTED_TAG,
                token=m.group(1).strip(),
                weight=float(m.group(2)),
                start=m.start(),
                end=m.end(),
                raw=m.group(0),
            )
        )
    slots.sort(key=lambda s: s.start)
    return slots


def render_slot(slot: Slot, weight: float) -> str:
    if slot.slot_type == SLOT_LORA:
        prefix = slot.lora_prefix or "lora"
        return f"<{prefix}:{slot.token}:{_fmt_weight(weight)}>"
    return f"({slot.token}:{_fmt_weight(weight)})"


def render_style(
    template: str,
    *,
    multiplier: float = 1.0,
    slot_overrides: dict[int, float] | None = None,
) -> str:
    """Re-render a template with resolved weights.

    ``multiplier`` scales every slot's base weight; ``slot_overrides`` maps a slot
    *index* (its position order in the template) to an absolute weight that wins
    over the multiplier. Slots are spliced back in reverse so offsets stay valid.
    """
    slots = parse_style(template)
    overrides = slot_overrides or {}
    out = template
    for idx in range(len(slots) - 1, -1, -1):
        slot = slots[idx]
        if idx in overrides:
            resolved = overrides[idx]
        else:
            resolved = round(slot.weight * multiplier, 4)
        out = out[: slot.start] + render_slot(slot, resolved) + out[slot.end :]
    return out


def normalize_style_text(text: str) -> str:
    """Canonical form for exact import matching (design §2/§5.3).

    Lowercase, fold underscores->spaces, collapse whitespace, tidy comma spacing,
    and trim — so cosmetic noise (case, ``_`` vs space, extra spaces) never creates
    a duplicate, while comma segment boundaries are preserved.
    """
    s = text.lower().replace("_", " ")
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    return s.strip().strip(",").strip()


def split_top_level(s: str, sep: str = "|") -> list[str]:
    """Split on ``sep`` only at bracket-depth 0 (respects {}, (), [], <>)."""
    parts: list[str] = []
    depth_stack: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s):  # keep escaped char intact
            buf.append(ch)
            buf.append(s[i + 1])
            i += 2
            continue
        if ch in _OPENERS:
            depth_stack.append(_OPENERS[ch])
            buf.append(ch)
        elif ch in _CLOSERS:
            if depth_stack and depth_stack[-1] == ch:
                depth_stack.pop()
            buf.append(ch)
        elif ch == sep and not depth_stack:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _is_single_wrapped(s: str, opener: str, closer: str) -> bool:
    """True if s[0]==opener and its matching closer is the final char."""
    if not s or s[0] != opener or s[-1] != closer:
        return False
    depth = 0
    for i, ch in enumerate(s):
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i == len(s) - 1
    return False


def split_style_block(block: str) -> list[str]:
    """Split a Dynamic-Prompts alternation block ``{a|b|c|...}`` into style strings.

    Strips the outer braces, splits on top-level pipes, drops Dynamic-Prompts
    weight prefixes (``3::value``), trims, and removes empties. Used for the
    first-run bulk paste with a preview-before-commit (design §5.2).
    """
    s = block.strip()
    # Strip the outer {...} only if the first '{' matches the final '}' as one
    # enclosing pair (so "{a}|{b}" — two top-level blocks — is left intact).
    if _is_single_wrapped(s, "{", "}"):
        s = s[1:-1]
    pieces = split_top_level(s, "|")
    out: list[str] = []
    for piece in pieces:
        p = _DP_WEIGHT_PREFIX.sub("", piece).strip()
        # tidy surrounding newlines/space but keep internal commas/content
        p = p.strip().strip("\n").strip()
        if p:
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# Uniform reweighting (design §10 Dial-In): SET every weight-bearing element to
# the same value. LoRAs become ``:W``; tags (bare or already-weighted) become
# ``(tag:W)``. E.g. "<lora:MyLora:1> my_lora" @0.8 -> "<lora:MyLora:0.8> (my_lora:0.8)".
# --------------------------------------------------------------------------- #
_PLACEHOLDER_RE = re.compile(r"\x00\d+\x00")
_TAG_WEIGHT_TAIL_RE = re.compile(r":\s*-?\d+(?:\.\d+)?\s*$")


def _wrap_tag(text: str, w: str) -> str:
    """Wrap a tag as ``(text:W)``; if already parenthesised, replace its weight."""
    m = re.fullmatch(r"\((.*)\)", text, re.DOTALL)
    inner = _TAG_WEIGHT_TAIL_RE.sub("", m.group(1)) if m else text
    return f"({inner}:{w})"


def _reweight_segment(seg: str, w: str) -> str:
    holders: list[str] = []

    def _protect(m: "re.Match") -> str:
        holders.append(f"<{m.group(1)}:{m.group(2).strip()}:{w}>")
        return f"\x00{len(holders) - 1}\x00"

    protected = _LORA_RE.sub(_protect, seg)
    rebuilt: list[str] = []
    for part in re.split(r"(\x00\d+\x00)", protected):
        if _PLACEHOLDER_RE.fullmatch(part):
            rebuilt.append(part)
        elif part.strip():
            rebuilt.append(_wrap_tag(part.strip(), w))
    joined = " ".join(rebuilt)
    for i, h in enumerate(holders):
        joined = joined.replace(f"\x00{i}\x00", h)
    return joined


def set_uniform_weight(text: str, weight: float) -> str:
    """Rewrite a style/prompt fragment so every LoRA and tag carries weight ``weight``."""
    w = _fmt_weight(weight)
    out = [_reweight_segment(seg, w) for seg in split_top_level(text, ",") if seg.strip()]
    return ", ".join(out)


@dataclass
class WeightLabel:
    kind: str    # "lora" | "tag"
    token: str   # lora NAME or tag content
    weight: float


def recognized_weights(text: str) -> list[WeightLabel]:
    """Existing weight-bearing elements in a template (for the Dial-In 'we see these
    weights' display). Captures LoRAs (``<lora:NAME:W>``, default 1.0 if omitted) and
    explicitly-weighted tags (``(tag:W)``). Bare tags are implicit-1.0 and omitted."""
    out: list[WeightLabel] = []
    for slot in parse_style(text):
        kind = "lora" if slot.slot_type == SLOT_LORA else "tag"
        out.append(WeightLabel(kind=kind, token=slot.token, weight=slot.weight))
    return out
