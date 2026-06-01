"""Validate the metadata parser against the real stored Forge PNG (§14)."""
from __future__ import annotations

from pathlib import Path

from app.config import get_settings
from app.core.metadata_parser import extract_png_parameters, parse_a1111_parameters


def main() -> None:
    pngs = sorted(Path(get_settings().images_dir).glob("*.png"))
    if not pngs:
        raise SystemExit("no PNGs to validate against (run verify_worker first)")
    p = pngs[0]
    raw = extract_png_parameters(p)
    if not raw:
        raise SystemExit(f"no parameters chunk in {p.name}")
    md = parse_a1111_parameters(raw)
    print(f"file: {p.name}")
    print(f"  positive[:60]: {md.positive[:60]!r}")
    print(f"  negative: {md.negative!r}")
    print(f"  steps={md.steps} cfg={md.cfg_scale} seed={md.seed} "
          f"size={md.width}x{md.height} sampler={md.sampler!r} model={md.model!r}")
    ok = md.steps == 30 and md.seed == 12345 and md.width == 512 and md.height == 512 and md.model
    print("RESULT:", "PASS" if ok else "FAIL")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
