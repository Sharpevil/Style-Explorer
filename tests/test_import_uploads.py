"""Image-file import: stores the image + thumb and creates an imported generation
that matches the Style library (hermetic; data dir pointed at tmp)."""
from __future__ import annotations

import io

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core import import_service
from app.core.style_service import create_style
from app.db.models import Base, Checkpoint, GenSource, Generation


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Checkpoint(name="sd\\test.safetensors"))
        s.commit()
        yield s


def _png_with_params(params: str) -> bytes:
    info = PngInfo()
    info.add_text("parameters", params)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 30, 30)).save(buf, "PNG", pnginfo=info)
    return buf.getvalue()


def test_import_uploads_stores_image_and_matches(db: Session, tmp_path, monkeypatch) -> None:
    # Redirect the importer's data dir to a temp location.
    images = tmp_path / "images"
    thumbs = tmp_path / "thumbs"

    class _S:
        images_dir = images
        thumbs_dir = thumbs

        def ensure_dirs(self) -> None:
            images.mkdir(parents=True, exist_ok=True)
            thumbs.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("app.core.import_service.get_settings", lambda: _S())

    create_style(db, "wlop")  # so the prompt's first segment matches a style
    cid = db.scalar(select(Checkpoint.id))

    raw = _png_with_params("wlop, 1girl\nSteps: 10, Sampler: Euler a, Seed: 5, Size: 64x64, Model: x")
    result = import_service.import_uploads(
        db, uploads=[("render.png", raw)], checkpoint_id=cid, batch_type="unrelated"
    )

    assert len(result.items) == 1
    item = result.items[0]
    assert item.image_ref is not None                  # image stored (copied)
    assert (images / item.image_ref).exists()          # file on disk
    assert len(list(thumbs.glob("*.jpg"))) == 1        # thumbnail made
    assert result.matched_count == 1                   # matched the "wlop" style
    assert "1girl" in result.all_unmatched             # leftover segment collected

    gen = db.scalars(select(Generation)).first()
    assert gen.source == GenSource.IMPORTED
    assert gen.seed == 5 and gen.width == 64 and gen.height == 64
    assert gen.combination_id is not None              # matched -> a combination


def test_import_uploads_keeps_image_without_metadata(db: Session, tmp_path, monkeypatch) -> None:
    images = tmp_path / "images"
    thumbs = tmp_path / "thumbs"

    class _S:
        images_dir = images
        thumbs_dir = thumbs

        def ensure_dirs(self) -> None:
            images.mkdir(parents=True, exist_ok=True)
            thumbs.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("app.core.import_service.get_settings", lambda: _S())

    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 10, 10)).save(buf, "PNG")  # no parameters chunk
    cid = db.scalar(select(Checkpoint.id))

    result = import_service.import_uploads(
        db, uploads=[("plain.png", buf.getvalue())], checkpoint_id=cid, batch_type="unrelated"
    )
    # still imported (judgeable by stars), just no combination
    assert len(result.items) == 1
    gen = db.scalars(select(Generation)).first()
    assert gen.source == GenSource.IMPORTED and gen.image_path is not None
    assert gen.combination_id is None


def test_import_folder_in_place_and_autodetects_checkpoints(db: Session, tmp_path, monkeypatch) -> None:
    images = tmp_path / "images"
    thumbs = tmp_path / "thumbs"

    class _S:
        images_dir = images
        thumbs_dir = thumbs

        def ensure_dirs(self) -> None:
            images.mkdir(parents=True, exist_ok=True)
            thumbs.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr("app.core.import_service.get_settings", lambda: _S())

    src = tmp_path / "renders"
    src.mkdir()
    (src / "a.png").write_bytes(
        _png_with_params("wlop, 1girl\nSteps: 10, Seed: 1, Size: 64x64, Model: gemCollection_sapphire")
    )
    (src / "b.png").write_bytes(
        _png_with_params("art, 1girl\nSteps: 10, Seed: 2, Size: 64x64, Model: someOtherModel")
    )

    # No checkpoint_id: each image's checkpoint is auto-detected from its Model.
    result = import_service.import_folder(db, folder=str(src), batch_type="comparable")

    assert len(result.items) == 2
    gens = list(db.scalars(select(Generation)))
    assert all(g.external_path for g in gens)        # referenced in place
    assert all(g.image_path is None for g in gens)   # NOT copied
    assert len({g.checkpoint_id for g in gens}) == 2  # two distinct checkpoints detected
    assert len(result.comparison_group_ids) == 2      # one group per checkpoint
    assert not list(images.glob("*"))                 # no full-image copies
    assert len(list(thumbs.glob("*.jpg"))) == 2       # just thumbnails cached
