"""Print the embedded A1111/Forge 'parameters' text chunk of stored PNGs."""
from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.config import get_settings


def main() -> None:
    images = sorted(Path(get_settings().images_dir).glob("*.png"))
    print(f"{len(images)} PNG(s) in {get_settings().images_dir}")
    for p in images[:2]:
        with Image.open(p) as img:
            params = img.info.get("parameters")
        print("=" * 70)
        print(p.name)
        print("-" * 70)
        print(repr(params))
        print("-" * 70)
        print(params or "(no 'parameters' chunk)")


if __name__ == "__main__":
    main()
