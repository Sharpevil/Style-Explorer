"""Import checkpoint defaults from the Forge extension into the dev DB.

    python -m scripts.import_checkpoint_defaults [--overwrite] [--dry-run] [--path PATH]
"""
from __future__ import annotations

import argparse

from app.config import get_settings
from app.core.checkpoint_defaults import import_checkpoint_defaults, parse_file
from app.db.session import SessionLocal, init_db


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=None, help="path to checkpoint_defaults.json")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="parse only, no DB writes")
    args = ap.parse_args()

    path = args.path or get_settings().checkpoint_defaults_path
    if not path:
        raise SystemExit("No checkpoint-defaults path configured (SE_CHECKPOINT_DEFAULTS_PATH).")

    parsed = parse_file(path)
    print(f"Parsed {len(parsed)} checkpoints from {path}")
    for p in parsed[:5]:
        hr = "on" if p.hires_fix.get("enabled") else "off"
        print(
            f"  - {p.name:42s} {p.sampler or '?':12s} {p.scheduler or '?':10s} "
            f"steps={p.steps} cfg={p.cfg_scale} {p.base_width}x{p.base_height} hires={hr}"
        )
    if len(parsed) > 5:
        print(f"  ... and {len(parsed) - 5} more")

    n_pos = sum(1 for p in parsed if p.default_positive)
    print(f"With default positive prompt: {n_pos}/{len(parsed)}")

    if args.dry_run:
        print("(dry run — no DB writes)")
        return

    init_db()
    with SessionLocal() as db:
        r = import_checkpoint_defaults(db, path, overwrite=args.overwrite)
    print(f"DB: created={r.created} updated={r.updated} skipped={r.skipped}")
    for w in r.warnings:
        print(f"  ! {w}")


if __name__ == "__main__":
    main()
