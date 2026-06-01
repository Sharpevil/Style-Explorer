"""Worker image-save location: generated images go to the Forge output dir
(referenced in place), with a data-dir fallback. Hermetic (no Forge, no DB)."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.worker import GenerationWorker


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (0, 128, 255)).save(buf, "PNG")
    return buf.getvalue()


class _Settings:
    def __init__(self, tmp_path, *, with_outdir: bool) -> None:
        self.generated_images_dir = (tmp_path / "forge") if with_outdir else None
        self.images_dir = tmp_path / "app_images"
        self.thumbs_dir = tmp_path / "thumbs"

    def ensure_dirs(self) -> None:
        for d in (self.images_dir, self.thumbs_dir):
            d.mkdir(parents=True, exist_ok=True)
        if self.generated_images_dir:
            self.generated_images_dir.mkdir(parents=True, exist_ok=True)


def test_saves_in_place_to_generated_dir(tmp_path) -> None:
    w = GenerationWorker()
    w._settings = _Settings(tmp_path, with_outdir=True)  # noqa: SLF001

    image_path, external_path, thumb, width, height = w._store_image(_png(), 123)  # noqa: SLF001

    assert image_path is None                       # NOT copied into the app dir
    assert external_path and str(tmp_path / "forge") in external_path
    assert Path(external_path).exists()             # the single copy, in the output dir
    assert Path(external_path).parent.name.count("-") == 2  # YYYY-MM-DD subfolder
    assert thumb and (tmp_path / "thumbs" / thumb).exists()
    assert (width, height) == (40, 40)


def test_falls_back_to_data_dir_when_no_outdir(tmp_path) -> None:
    w = GenerationWorker()
    w._settings = _Settings(tmp_path, with_outdir=False)  # noqa: SLF001

    image_path, external_path, thumb, _w, _h = w._store_image(_png(), 7)  # noqa: SLF001

    assert external_path is None
    assert image_path and (tmp_path / "app_images" / image_path).exists()
