"""Tiny JSON-backed runtime/UI state in the data dir.

Distinct from ``app.config.Settings`` (which is env/.env-driven and effectively
read-only at runtime): this holds small, user-set, persisted values the UI needs
to remember across launches — e.g. the last-used checkpoint-defaults path, and
(later) resume-last-session / session presets. Lives at ``<data_dir>/ui_state.json``.
"""
from __future__ import annotations

import json
from typing import Any

from app.config import get_settings


def _state_path():
    return get_settings().data_dir / "ui_state.json"


def get_state() -> dict[str, Any]:
    p = _state_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def get_value(key: str, default: Any = None) -> Any:
    return get_state().get(key, default)


def set_value(key: str, value: Any) -> None:
    settings = get_settings()
    settings.ensure_dirs()
    state = get_state()
    state[key] = value
    _state_path().write_text(json.dumps(state, indent=2), encoding="utf-8")
