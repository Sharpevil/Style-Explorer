"""Application configuration.

Per design spec §3 (Packaging & runtime):
  * The data directory (SQLite DB + images + config) lives in a persistent,
    *configurable* writable folder, **never inside the bundle**. Default is a
    per-user location; the user can point it at any drive.
  * The server bind address/exposure is configurable, defaulting to a
    tailnet-only posture (localhost bind; expose via `tailscale serve`).

All settings are overridable via ``SE_*`` environment variables or a ``.env``
file (see ``.env`` for development defaults).
"""
from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    """Per-user, outside-the-bundle default data directory."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return Path(base) / "StyleExplorer"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "StyleExplorer"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Data directory (external, configurable) ---
    data_dir: Path = Field(default_factory=_default_data_dir)

    # --- Forge connection (always local loopback; independent of UI exposure) ---
    forge_url: str = "http://127.0.0.1:7860"
    forge_timeout: float = 600.0  # a single hires render can take 20-60s+

    # --- Path to the Forge checkpoint-defaults extension JSON (importable; §5.4) ---
    # Defaults to the user's known StabilityMatrix/Forge extension location so the
    # packaged app finds it out-of-the-box; override via SE_CHECKPOINT_DEFAULTS_PATH,
    # the .env file, or the editable path field on the Checkpoints screen.
    checkpoint_defaults_path: Optional[Path] = Path(
        r"Q:\StabilityMatrix\Packages\Stable Diffusion WebUI Forge"
        r"\extensions\checkpoint-defaults\checkpoint_defaults.json"
    )

    # --- UI server bind (default tailnet-only: bind localhost, expose via tailscale serve) ---
    bind_host: str = "127.0.0.1"
    bind_port: int = 8765

    # --- Generation worker / buffer defaults (M2) ---
    worker_enabled: bool = True
    auto_ahead: bool = False
    buffer_size: int = 4

    # Where generated images are written. Defaults to the user's Forge txt2img save
    # location (date-subfoldered YYYY-MM-DD, matching Forge); referenced in place so
    # there's a single copy. Set empty to fall back to <data_dir>/images.
    generated_images_dir: Optional[Path] = Path(r"Q:\StabilityMatrix\Images\Text2Img")

    # --- Path properties (derived from data_dir) ---
    @property
    def db_path(self) -> Path:
        return self.data_dir / "style_explorer.db"

    @property
    def db_url(self) -> str:
        # as_posix() keeps the URL well-formed on Windows (forward slashes).
        return f"sqlite:///{self.db_path.as_posix()}"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def thumbs_dir(self) -> Path:
        return self.data_dir / "thumbs"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.images_dir, self.thumbs_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
