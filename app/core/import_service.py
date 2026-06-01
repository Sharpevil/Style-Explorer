"""Cold-start manual import service (design §9 flow 2, §14).

Frictionless "dump your images and start rating": point at a folder (or drop
files), and each image is **referenced in place** (no copy, no regeneration) with
just a small thumbnail cached. Each image's checkpoint is **auto-detected** from
its embedded ``Model`` metadata (matched to an existing checkpoint, else a
lightweight one is created), so a single import can span many checkpoints — no
checkpoint selection required. The embedded prompt is matched against the Style
library (exact normalized segment-boundary match) so matched images become
Combinations; leftover prompt segments are collected as Unmatched.
"""
from __future__ import annotations

import io
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.combination_service import StyleWeightInput, build_combination
from app.core.metadata_parser import (
    ParsedMetadata,
    extract_png_parameters_from_bytes,
    parse_a1111_parameters,
)
from app.core.styles import normalize_style_text
from app.db.models import (
    Checkpoint,
    Combination,
    ComparisonGroup,
    GenSource,
    Generation,
    GroupOrigin,
    Style,
)

BATCH_UNRELATED = "unrelated"     # imported singletons (star-rate later)
BATCH_COMPARABLE = "comparable"   # group per checkpoint for 1-v-1 (the default)

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
UNKNOWN_CHECKPOINT_NAME = "Imported (unknown checkpoint)"


# --------------------------------------------------------------------------- #
# Scaffold stripping + segment matching
# --------------------------------------------------------------------------- #
def _split_segments(text: str) -> list[str]:
    return [seg.strip() for seg in text.split(",") if seg.strip()]


def _normalized_segments(text: str) -> list[str]:
    normalized = normalize_style_text(text)
    return [seg.strip() for seg in normalized.split(",") if seg.strip()]


def strip_scaffold(positive: str, checkpoint: Checkpoint | None) -> str:
    """Drop the checkpoint's ``default_positive`` prefix from ``positive`` when it
    matches as the leading run of normalized segments; else return unchanged."""
    if checkpoint is None or not checkpoint.default_positive:
        return positive
    default_norm = _normalized_segments(checkpoint.default_positive)
    if not default_norm:
        return positive
    raw_segs = _split_segments(positive)
    norm_segs = [normalize_style_text(s) for s in raw_segs]
    if len(norm_segs) < len(default_norm):
        return positive
    if norm_segs[: len(default_norm)] == default_norm:
        return ", ".join(raw_segs[len(default_norm):])
    return positive


def match_styles(db: Session, positive: str) -> tuple[list[int], list[str]]:
    """Exact normalized segment-boundary match against existing Styles.

    Returns ``(matched_style_ids, unmatched_raw_segments)``.
    """
    raw_segs = _split_segments(positive)
    norm_segs = [normalize_style_text(s) for s in raw_segs]
    consumed = [False] * len(norm_segs)

    styles = list(db.scalars(select(Style)))
    style_patterns: list[tuple[int, list[str]]] = []
    for style in styles:
        pattern = [s.strip() for s in (style.normalized_text or "").split(",") if s.strip()]
        if pattern:
            style_patterns.append((style.id, pattern))
    style_patterns.sort(key=lambda sp: len(sp[1]), reverse=True)  # greedy: longest first

    matched_ids: list[int] = []
    for style_id, pattern in style_patterns:
        plen = len(pattern)
        for start in range(0, len(norm_segs) - plen + 1):
            if any(consumed[start : start + plen]):
                continue
            if norm_segs[start : start + plen] == pattern:
                for j in range(start, start + plen):
                    consumed[j] = True
                matched_ids.append(style_id)
                break

    unmatched = [raw_segs[i] for i in range(len(raw_segs)) if not consumed[i]]
    return matched_ids, unmatched


# --------------------------------------------------------------------------- #
# Checkpoint auto-detection (per image)
# --------------------------------------------------------------------------- #
def find_or_create_checkpoint(db: Session, model_name: str | None) -> int:
    """Resolve an imported image's ``Model`` metadata to a checkpoint id.

    Matches an existing checkpoint by name substring (the metadata ``Model`` is
    usually the bare stem, e.g. ``gemCollection_sapphire``, while our checkpoint
    name is the Forge id ``sd\\gemCollection_sapphire.safetensors``). If none
    matches, a lightweight checkpoint is created so imports self-organize by
    checkpoint. With no model info, a shared placeholder checkpoint is used.
    """
    name = (model_name or "").strip()
    if name:
        nl = name.lower()
        for cp in db.scalars(select(Checkpoint)):
            cn = (cp.name or "").lower()
            if cn and (nl in cn or cn in nl):
                return cp.id
        cp = Checkpoint(name=name, notes="auto-created from import")
        db.add(cp)
        db.flush()
        return cp.id

    placeholder = db.scalar(select(Checkpoint).where(Checkpoint.name == UNKNOWN_CHECKPOINT_NAME))
    if placeholder is None:
        placeholder = Checkpoint(name=UNKNOWN_CHECKPOINT_NAME, notes="auto-created from import")
        db.add(placeholder)
        db.flush()
    return placeholder.id


# --------------------------------------------------------------------------- #
# Image persistence
# --------------------------------------------------------------------------- #
def _make_thumb(raw: bytes) -> tuple[str | None, int | None, int | None]:
    """Cache a small thumbnail (only) for an in-place image. Returns (name, w, h)."""
    from PIL import Image

    settings = get_settings()
    settings.ensure_dirs()
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            width, height = img.size
            thumb = img.convert("RGB")
            thumb.thumbnail((320, 320))
        name = uuid.uuid4().hex + ".jpg"
        thumb.save(settings.thumbs_dir / name, "JPEG", quality=85)
        return name, width, height
    except Exception:  # noqa: BLE001
        return None, None, None


def _save_full(raw: bytes) -> tuple[str | None, str | None, int | None, int | None]:
    """Copy a full image into the data dir + a thumbnail (used for drag-drop
    uploads, which can't be referenced in place). Returns (image, thumb, w, h)."""
    from PIL import Image

    settings = get_settings()
    settings.ensure_dirs()
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            width, height = img.size
            thumb = img.convert("RGB")
            thumb.thumbnail((320, 320))
        name = uuid.uuid4().hex
        (settings.images_dir / f"{name}.png").write_bytes(raw)
        thumb.save(settings.thumbs_dir / f"{name}.jpg", "JPEG", quality=85)
        return f"{name}.png", f"{name}.jpg", width, height
    except Exception:  # noqa: BLE001
        return None, None, None, None


# --------------------------------------------------------------------------- #
# Result dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class _Rec:
    raw_text: str
    image_bytes: bytes | None = None   # used to build a thumbnail (and to copy, if no external_path)
    external_path: str | None = None   # absolute path to reference in place (no copy)


@dataclass
class ImportItem:
    parsed: ParsedMetadata
    matched_style_ids: list[int] = field(default_factory=list)
    unmatched_segments: list[str] = field(default_factory=list)
    combination_id: int | None = None
    generation_id: int | None = None
    checkpoint_id: int | None = None
    image_ref: str | None = None       # filename or external path (for display)
    display_name: str | None = None


@dataclass
class ImportResult:
    items: list[ImportItem] = field(default_factory=list)
    created_combinations: int = 0
    matched_count: int = 0
    unmatched_count: int = 0
    checkpoint_ids: list[int] = field(default_factory=list)  # distinct checkpoints touched
    comparison_group_ids: list[int] = field(default_factory=list)
    all_unmatched: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Import drivers
# --------------------------------------------------------------------------- #
def import_folder(
    db: Session,
    *,
    folder: str,
    recursive: bool = True,
    batch_type: str = BATCH_COMPARABLE,
    checkpoint_id: int | None = None,
) -> ImportResult:
    """Scan a folder for images and import them **in place** (no copy)."""
    base = Path(folder.strip().strip('"'))
    if not base.exists() or not base.is_dir():
        return ImportResult()  # caller surfaces "folder not found"
    paths = base.rglob("*") if recursive else base.glob("*")
    records: list[_Rec] = []
    for p in sorted(paths):
        if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
            continue
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        text = extract_png_parameters_from_bytes(raw) or ""
        records.append(_Rec(raw_text=text, image_bytes=raw, external_path=str(p.resolve())))
    return _import_records(db, records=records, checkpoint_id=checkpoint_id, batch_type=batch_type)


def import_uploads(
    db: Session,
    *,
    uploads: list[tuple[str, bytes]],
    batch_type: str = BATCH_COMPARABLE,
    checkpoint_id: int | None = None,
) -> ImportResult:
    """Import uploaded image files (copied into the data dir, since a browser
    upload can't be referenced in place)."""
    records = [
        _Rec(raw_text=extract_png_parameters_from_bytes(raw) or "", image_bytes=raw)
        for _name, raw in uploads
    ]
    return _import_records(db, records=records, checkpoint_id=checkpoint_id, batch_type=batch_type)


def import_texts(
    db: Session,
    *,
    raw_texts: list[str],
    batch_type: str = BATCH_COMPARABLE,
    checkpoint_id: int | None = None,
) -> ImportResult:
    """Import bare ``parameters`` text (no image stored)."""
    records = [_Rec(raw_text=t) for t in raw_texts]
    return _import_records(db, records=records, checkpoint_id=checkpoint_id, batch_type=batch_type)


def texts_from_uploads(uploads: list[tuple[str, bytes]]) -> list[str]:
    """Extract the ``parameters`` text from each uploaded image (skips ones without)."""
    return [t for t in (extract_png_parameters_from_bytes(raw) for _n, raw in uploads) if t]


def texts_from_folder(folder: str, recursive: bool = True) -> list[str]:
    base = Path(folder.strip().strip('"'))
    if not base.is_dir():
        return []
    paths = base.rglob("*") if recursive else base.glob("*")
    out: list[str] = []
    for p in sorted(paths):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            t = extract_png_parameters_from_bytes(raw)
            if t:
                out.append(t)
    return out


def import_as_subjects(db: Session, *, raw_texts: list[str]) -> list:
    """Turn each image's metadata into a Subject (capturing Regional Prompter)."""
    from app.core import regional as rp
    from app.core import subject_service
    from app.forge import make_client

    schema = rp.fetch_schema(make_client())  # live RP arg defaults (None if RP absent)
    created = []
    for text in raw_texts:
        subj = subject_service.create_subject_from_metadata(db, text, rp_schema=schema)
        if subj is not None:
            created.append(subj)
    return created


def import_png_files(
    db: Session,
    *,
    paths: list[str],
    batch_type: str = BATCH_COMPARABLE,
    checkpoint_id: int | None = None,
) -> ImportResult:
    """Import specific PNG files by path, referenced in place."""
    records: list[_Rec] = []
    for path in paths:
        try:
            raw = Path(path).read_bytes()
        except OSError:
            continue
        text = extract_png_parameters_from_bytes(raw) or ""
        records.append(_Rec(raw_text=text, image_bytes=raw, external_path=str(Path(path).resolve())))
    return _import_records(db, records=records, checkpoint_id=checkpoint_id, batch_type=batch_type)


def _import_records(
    db: Session,
    *,
    records: list[_Rec],
    checkpoint_id: int | None,
    batch_type: str,
) -> ImportResult:
    result = ImportResult()
    forced = db.get(Checkpoint, checkpoint_id) if checkpoint_id else None
    by_checkpoint: dict[int, list[Generation]] = {}
    seen_unmatched: set[str] = set()

    for rec in records:
        if not rec.raw_text.strip() and rec.image_bytes is None and rec.external_path is None:
            continue
        parsed = parse_a1111_parameters(rec.raw_text or "")

        # Per-image checkpoint (forced override wins; else auto-detect from metadata).
        cid = checkpoint_id or find_or_create_checkpoint(db, parsed.model)
        checkpoint = forced if forced is not None else db.get(Checkpoint, cid)

        stripped = strip_scaffold(parsed.positive, checkpoint)
        matched_ids, unmatched = match_styles(db, stripped)

        # Image: reference in place when possible, else copy; always cache a thumb.
        image_name = thumb_name = external = None
        iw = ih = None
        if rec.external_path:
            external = rec.external_path
            if rec.image_bytes is not None:
                thumb_name, iw, ih = _make_thumb(rec.image_bytes)
        elif rec.image_bytes is not None:
            image_name, thumb_name, iw, ih = _save_full(rec.image_bytes)

        item = ImportItem(
            parsed=parsed,
            matched_style_ids=matched_ids,
            unmatched_segments=unmatched,
            checkpoint_id=cid,
            image_ref=image_name or external,
        )
        for seg in unmatched:
            key = normalize_style_text(seg)
            if key and key not in seen_unmatched:
                seen_unmatched.add(key)
                result.all_unmatched.append(seg)

        if matched_ids:
            up = build_combination(db, [StyleWeightInput(sid, 1.0) for sid in matched_ids])
            item.combination_id = up.combination.id
            item.display_name = up.combination.display_name
            if up.created:
                result.created_combinations += 1
            result.matched_count += 1
        else:
            result.unmatched_count += 1

        gen = Generation(
            combination_id=item.combination_id,
            checkpoint_id=cid,
            seed=parsed.seed,
            full_positive=parsed.positive or None,
            full_negative=parsed.negative or None,
            sampler=parsed.sampler,
            scheduler=parsed.scheduler,
            steps=parsed.steps,
            cfg_scale=parsed.cfg_scale,
            width=parsed.width or iw,
            height=parsed.height or ih,
            source=GenSource.IMPORTED,
            raw_metadata=rec.raw_text or None,
            image_path=image_name,
            external_path=external,
            thumb_path=thumb_name,
        )
        db.add(gen)
        db.flush()
        item.generation_id = gen.id
        by_checkpoint.setdefault(cid, []).append(gen)
        result.items.append(item)

    result.checkpoint_ids = list(by_checkpoint)

    # Comparable batch -> one comparison group PER checkpoint (1-v-1 must be intra-checkpoint).
    if batch_type == BATCH_COMPARABLE:
        for cid, gens in by_checkpoint.items():
            group = ComparisonGroup(
                origin=GroupOrigin.IMPORTED_BATCH, checkpoint_id=cid, label="Imported batch"
            )
            db.add(group)
            db.flush()
            for gen in gens:
                gen.comparison_group_id = group.id
            result.comparison_group_ids.append(group.id)

    db.commit()
    return result
