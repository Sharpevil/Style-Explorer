"""Client-side Dynamic Prompts resolution (a practical subset of sd-dynamic-prompts).

We expand the ``{a|b|c}`` alternation syntax — **nested**, with optional weights
(``3::opt``) and count syntax (``{2$$a|b|c}``, ``{1-2$$a|b}``, ``{2$$ and $$a|b}``)
— **ourselves, before sending the prompt to Forge**. That way it works regardless
of whether the Dynamic Prompts extension processes prompts over the API, and each
render gets an independent random selection (the variety that's the whole point).

Wildcards (``__name__``) need the extension's wildcard files, which we don't have,
so they're left untouched (Forge's extension can still resolve them if enabled).

Pure functions; determinism via an injected ``rng`` for tests.
"""
from __future__ import annotations

import random
import re

from app.core.styles import split_top_level

_COUNT_HEAD_RE = re.compile(r"^\s*(\d+)(?:\s*-\s*(\d+))?\s*$")
_WEIGHT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)::(.*)$", re.DOTALL)


def _find_innermost(s: str) -> tuple[int, int, str] | None:
    """First innermost ``{...}`` (no ``{`` inside) -> (start, end_exclusive, inner)."""
    last_open = -1
    for i, ch in enumerate(s):
        if ch == "{":
            last_open = i
        elif ch == "}" and last_open != -1:
            return last_open, i + 1, s[last_open + 1 : i]
    return None


def _parse_option(opt: str) -> tuple[float, str]:
    m = _WEIGHT_RE.match(opt)
    if m:
        try:
            return float(m.group(1)), m.group(2)
        except ValueError:
            return 1.0, opt
    return 1.0, opt


def _resolve_group(inner: str, rng: random.Random) -> str:
    lo = hi = 1
    sep = ", "
    # count / separator spec: "n$$..." | "lo-hi$$..." | "n$$sep$$..."
    if "$$" in inner:
        head, _, tail = inner.partition("$$")
        cm = _COUNT_HEAD_RE.match(head)
        if cm:
            lo = int(cm.group(1))
            hi = int(cm.group(2)) if cm.group(2) else lo
            if lo > hi:
                lo, hi = hi, lo
            if "$$" in tail:  # custom separator
                sep, _, tail = tail.partition("$$")
            inner = tail

    options = [o for o in split_top_level(inner, "|")]
    parsed = [_parse_option(o) for o in options if o.strip() != "" or len(options) > 1]
    if not parsed:
        return ""

    count = rng.randint(lo, hi)
    count = max(0, min(count, len(parsed)))
    if count == 0:
        return ""
    if count == 1:
        texts = [t for _, t in parsed]
        weights = [w for w, _ in parsed]
        return rng.choices(texts, weights=weights, k=1)[0].strip()

    # pick `count` distinct options, weighted, without replacement
    pool = parsed[:]
    chosen: list[str] = []
    for _ in range(count):
        if not pool:
            break
        idx = rng.choices(range(len(pool)), weights=[w for w, _ in pool], k=1)[0]
        chosen.append(pool.pop(idx)[1].strip())
    return sep.join(chosen)


def resolve(template: str | None, rng: random.Random | None = None, *, max_iter: int = 5000) -> str:
    """Expand all ``{...}`` groups in ``template`` to a concrete prompt."""
    if not template or "{" not in template:
        return template or ""
    rng = rng or random.Random()
    out = template
    for _ in range(max_iter):
        found = _find_innermost(out)
        if found is None:
            break
        start, end, inner = found
        out = out[:start] + _resolve_group(inner, rng) + out[end:]
    return out
