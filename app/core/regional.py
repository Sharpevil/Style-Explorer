"""Regional Prompter integration (validated 2026-06-01 against the user's Forge).

RP is driven over the API as an *alwayson* script:
``alwayson_scripts["Regional Prompter"]["args"]`` is a positional list matching the
live ``script-info`` schema. We capture RP settings from an image's metadata (the
``RP *`` keys in the A1111/Forge params line) and rebuild that args list so a
subject can **replay the regional layout** when generating.

The metadata→arg index map was validated against RP's 20-arg schema; we still
start from the *live* schema defaults (fetched per Forge) so arg count/order
matches the installed build, then override the indices we know.
"""
from __future__ import annotations

from typing import Any

RP_SCRIPT_NAME = "Regional Prompter"

# arg index -> metadata key that overrides it.
_IDX_FROM_META: dict[int, str] = {
    0: "RP Active",
    2: "RP Divide mode",         # Matrix | Mask | Prompt (empty-labelled arg)
    3: "RP Matrix submode",      # Columns | Rows | Random
    4: "RP Mask submode",
    5: "RP Prompt submode",
    6: "RP Ratios",
    7: "RP Base Ratios",
    8: "RP Use Base",
    9: "RP Use Common",
    10: "RP Use Ncommon",
    11: "RP Calc Mode",          # Attention | Latent
    13: "RP LoRA Neg Te Ratios",
    14: "RP LoRA Neg U Ratios",
    15: "RP threshold",
    17: "RP LoRA Stop Step",
    18: "RP LoRA Hires Stop Step",
    19: "RP Flip",
}
_BOOL_IDX = {0, 8, 9, 10, 19}


def fetch_schema(client) -> list[Any] | None:
    """The live RP arg defaults (ordered), or None if RP isn't installed."""
    try:
        info = client.get_script_info()
    except Exception:  # noqa: BLE001
        return None
    for s in info:
        if (s.get("name") or "").lower() == RP_SCRIPT_NAME.lower():
            return [(a.get("value") if isinstance(a, dict) else None) for a in (s.get("args") or [])]
    return None


def _as_bool(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes", "on")


def is_active(rp_meta: dict) -> bool:
    return bool(rp_meta) and _as_bool(rp_meta.get("RP Active", False))


def args_from_metadata(rp_meta: dict, schema_defaults: list) -> list:
    """Build the alwayson args list from the live schema defaults + RP metadata."""
    args = list(schema_defaults)
    for idx, key in _IDX_FROM_META.items():
        if idx >= len(args) or key not in rp_meta:
            continue
        args[idx] = _as_bool(rp_meta[key]) if idx in _BOOL_IDX else rp_meta[key]
    if args:
        args[0] = True  # ensure RP is enabled when replayed
    return args


def alwayson_scripts(args: list) -> dict:
    return {RP_SCRIPT_NAME: {"args": list(args)}}


def summary(rp_meta: dict) -> str:
    """A short human label, e.g. 'Matrix · Columns · 1,1'."""
    parts = [
        rp_meta.get("RP Divide mode"),
        rp_meta.get("RP Matrix submode"),
        rp_meta.get("RP Ratios"),
    ]
    return " · ".join(str(p) for p in parts if p)
