"""A1111 / Forge PNG ``parameters`` metadata parser (design §9 flow 2, §14).

Pure functions only (no DB), so this is easily unit-tested. The only optional
side-effect helper, :func:`extract_png_parameters`, reads a PNG via Pillow.

Format (validated against a real Forge file)::

    <positive prompt, possibly multiple lines>
    Negative prompt: <negative prompt>        <-- OMITTED ENTIRELY when empty
    Steps: 30, Sampler: DPM++ 2M, Schedule type: Karras, CFG scale: 6.0, Seed: ...

The **last line** is the params line: comma-separated ``Key: value`` pairs whose
values may contain commas inside double quotes (e.g. ``TI: "lazypos, lazypos"``
or ``Lora hashes: "foo: abc, bar: def"``). Everything before the params line is
the prompt; if a ``Negative prompt:`` line exists, the positive is everything
before it and the negative is from that line up to the params line.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_NEG_PREFIX = "Negative prompt:"
# Inline LoRAs in the positive prompt: <lora:NAME:W> (weight optional -> 1.0).
_LORA_RE = re.compile(r"<lora:([^:>]+?)(?::(-?\d+(?:\.\d+)?))?>")
# The params line is a sequence of "Key: value" pairs. A reasonable signal that a
# line *is* the params line: it contains "key: value" tokens and at least one of
# the well-known keys.
_PARAMS_KEY_RE = re.compile(r"^[A-Za-z][\w .#/+-]*:\s")


@dataclass
class ParsedMetadata:
    """A single image's parsed generation metadata."""

    positive: str
    negative: str
    params: dict[str, str] = field(default_factory=dict)  # raw string values
    loras: list[tuple[str, float]] = field(default_factory=list)  # inline <lora:..:w>

    # ----- defensive typed accessors over ``params`` ------------------------ #
    def _get(self, *keys: str) -> str | None:
        for k in keys:
            if k in self.params:
                return self.params[k]
        return None

    @staticmethod
    def _as_int(v: str | None) -> int | None:
        if v is None:
            return None
        try:
            return int(round(float(v.strip())))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _as_float(v: str | None) -> float | None:
        if v is None:
            return None
        try:
            return float(v.strip())
        except (TypeError, ValueError):
            return None

    @property
    def steps(self) -> int | None:
        return self._as_int(self._get("Steps"))

    @property
    def cfg_scale(self) -> float | None:
        return self._as_float(self._get("CFG scale"))

    @property
    def seed(self) -> int | None:
        return self._as_int(self._get("Seed"))

    @property
    def sampler(self) -> str | None:
        v = self._get("Sampler")
        return v.strip() if v else None

    @property
    def scheduler(self) -> str | None:
        v = self._get("Schedule type", "Scheduler")
        return v.strip() if v else None

    def _size(self) -> tuple[int | None, int | None]:
        v = self._get("Size")
        if not v:
            return (None, None)
        m = re.match(r"\s*(\d+)\s*x\s*(\d+)\s*", v)
        if not m:
            return (None, None)
        return (int(m.group(1)), int(m.group(2)))

    @property
    def width(self) -> int | None:
        return self._size()[0]

    @property
    def height(self) -> int | None:
        return self._size()[1]

    @property
    def model(self) -> str | None:
        v = self._get("Model")
        return v.strip() if v else None

    @property
    def model_hash(self) -> str | None:
        v = self._get("Model hash")
        return v.strip() if v else None

    @property
    def denoising_strength(self) -> float | None:
        return self._as_float(self._get("Denoising strength"))

    @property
    def regional(self) -> dict[str, str]:
        """The Regional Prompter settings embedded in the metadata (``RP *`` keys)."""
        return {k: v for k, v in self.params.items() if k.startswith("RP ")}

    @property
    def has_regional(self) -> bool:
        rp = self.regional
        return bool(rp) and str(rp.get("RP Active", "")).strip().lower() in ("true", "1", "yes")


def split_params_line(line: str) -> dict[str, str]:
    """Quote-aware split of an A1111 params line into ``{Key: value}``.

    Splits on commas that are NOT inside double quotes, then each token on the
    first ``: `` (colon-space) into key/value. Quotes are stripped from values,
    so ``TI: "lazypos, lazypos"`` becomes one entry whose value contains the
    internal comma, and ``Lora hashes: "a: x, b: y"`` does not spawn extra keys.
    """
    out: dict[str, str] = {}
    for token in _split_outside_quotes(line, ","):
        token = token.strip()
        if not token:
            continue
        # Split on the first colon; require a colon to look like a key/value pair.
        idx = token.find(":")
        if idx == -1:
            continue
        key = token[:idx].strip()
        value = token[idx + 1 :].strip()
        if not key:
            continue
        # Strip a single pair of wrapping double quotes from the value.
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        out[key] = value
    return out


def _split_outside_quotes(s: str, sep: str) -> list[str]:
    """Split ``s`` on ``sep`` only when not inside a double-quoted region."""
    parts: list[str] = []
    buf: list[str] = []
    in_quote = False
    for ch in s:
        if ch == '"':
            in_quote = not in_quote
            buf.append(ch)
        elif ch == sep and not in_quote:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def _looks_like_params_line(line: str) -> bool:
    """Heuristic: the params line starts with a ``Key: `` pair and carries one of
    the canonical A1111/Forge keys."""
    if not _PARAMS_KEY_RE.match(line.strip()):
        return False
    keys = split_params_line(line).keys()
    canonical = {
        "Steps", "Sampler", "CFG scale", "Seed", "Size", "Model", "Model hash",
        "Schedule type", "Scheduler", "Denoising strength", "Version", "Clip skip",
    }
    return bool(canonical & set(keys))


def _extract_inline_loras(positive: str) -> list[tuple[str, float]]:
    loras: list[tuple[str, float]] = []
    for m in _LORA_RE.finditer(positive):
        weight = float(m.group(2)) if m.group(2) is not None else 1.0
        loras.append((m.group(1).strip(), weight))
    return loras


def parse_a1111_parameters(text: str) -> ParsedMetadata:
    """Parse a full A1111/Forge ``parameters`` text block into ParsedMetadata.

    Robust to a missing negative line, missing fields, and extra whitespace.
    """
    if text is None:
        return ParsedMetadata(positive="", negative="")

    # Normalize line endings; keep blank lines within the prompt body.
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    # Identify the params line: the last non-empty line that looks like params.
    params_idx: int | None = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip() and _looks_like_params_line(lines[i]):
            params_idx = i
            break

    if params_idx is None:
        # No recognizable params line — treat the whole thing as prompt body.
        body_lines = lines
        params: dict[str, str] = {}
    else:
        body_lines = lines[:params_idx]
        params = split_params_line(lines[params_idx])

    # Split the prompt body into positive / negative on the "Negative prompt:" line.
    neg_idx: int | None = None
    for i, ln in enumerate(body_lines):
        if ln.lstrip().startswith(_NEG_PREFIX):
            neg_idx = i
            break

    if neg_idx is None:
        positive = "\n".join(body_lines).strip()
        negative = ""
    else:
        positive = "\n".join(body_lines[:neg_idx]).strip()
        first_neg = body_lines[neg_idx].lstrip()[len(_NEG_PREFIX):]
        neg_rest = body_lines[neg_idx + 1 :]
        negative = "\n".join([first_neg, *neg_rest]).strip()

    return ParsedMetadata(
        positive=positive,
        negative=negative,
        params=params,
        loras=_extract_inline_loras(positive),
    )


def extract_png_parameters(path: str | Path) -> str | None:
    """Read the ``parameters`` text chunk from a PNG via Pillow, or None."""
    from PIL import Image  # local import: Pillow is only needed for file import

    with Image.open(path) as img:
        value = img.info.get("parameters")
    if isinstance(value, str) and value.strip():
        return value
    return None


def extract_png_parameters_from_bytes(raw: bytes) -> str | None:
    """Read the ``parameters`` text chunk from in-memory image bytes (uploads)."""
    import io

    from PIL import Image

    try:
        with Image.open(io.BytesIO(raw)) as img:
            value = img.info.get("parameters")
    except Exception:  # noqa: BLE001 — not a readable image / no chunk
        return None
    if isinstance(value, str) and value.strip():
        return value
    return None
