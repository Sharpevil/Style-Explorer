"""Dev bootstrap: stand up the library from Forge + the checkpoint-defaults extension.

    python -m scripts.setup_dev

Imports per-checkpoint defaults and scans the LoRA registry. Idempotent.
"""
from __future__ import annotations

from app.config import get_settings
from app.core.checkpoint_defaults import import_checkpoint_defaults
from app.core.lora_service import scan_loras
from app.db.session import SessionLocal, init_db


def main() -> None:
    init_db()
    s = get_settings()
    with SessionLocal() as db:
        if s.checkpoint_defaults_path:
            r = import_checkpoint_defaults(db, s.checkpoint_defaults_path)
            print(f"checkpoints: created={r.created} updated={r.updated} skipped={r.skipped}")
        else:
            print("checkpoints: no SE_CHECKPOINT_DEFAULTS_PATH set; skipped")

        sc = scan_loras(db)
        if sc.error:
            print(f"loras: scan failed: {sc.error}")
        else:
            print(f"loras: created={sc.created} updated={sc.updated} total_seen={sc.total_seen}")


if __name__ == "__main__":
    main()
