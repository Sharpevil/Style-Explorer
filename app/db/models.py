"""SQLAlchemy models — the full data model from design spec §4.

Representative fields, faithful to the spec. Enums are stored as their string
*values* (not member names) via ``_Enum`` so the DB is human-readable and stable.

Self-referential and ambiguous-FK relationships (combination lineage, test-prompt
variants, the two generation FKs on a match) are kept as plain columns where an
ORM relationship would be ambiguous; navigations that are unambiguous get a
``relationship`` for convenience.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _Enum(py_enum: type[enum.Enum]) -> SAEnum:
    """Store an enum as its string *value* in a VARCHAR (portable, readable)."""
    return SAEnum(
        py_enum,
        native_enum=False,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #
class LoraKind(str, enum.Enum):
    STYLE = "style"            # additive; over-bake/normalize math applies
    SLIDER_EFFECT = "slider_effect"  # bidirectional; exempt from normalize
    OTHER = "other"


class SlotType(str, enum.Enum):
    LORA = "lora"
    WEIGHTED_TAG = "weighted_tag"


class GroupOrigin(str, enum.Enum):
    GENERATED = "generated"
    IMPORTED_BATCH = "imported_batch"


class SeedPolicy(str, enum.Enum):
    MATCHED = "matched"
    POOLED = "pooled"


class JobType(str, enum.Enum):
    GENERATE = "generate"
    IMPORT = "import"


class JobStatus(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


class GenSource(str, enum.Enum):
    GENERATED = "generated"
    IMPORTED = "imported"


class MatchWinner(str, enum.Enum):
    A = "a"
    B = "b"
    TIE = "tie"
    SKIP = "skip"


class VetoScope(str, enum.Enum):
    STYLE_SET = "style_set"            # the style-set at any weights
    EXACT_COMBINATION = "exact_combination"


# --------------------------------------------------------------------------- #
# Registries & library
# --------------------------------------------------------------------------- #
class Lora(Base):
    __tablename__ = "lora"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # Forge activation alias (often what appears in <lora:ALIAS:w>); used for slot linking.
    alias: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    file_path: Mapped[Optional[str]] = mapped_column(String(1024))
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    default_weight: Mapped[float] = mapped_column(Float, default=1.0)
    trigger_words: Mapped[Optional[str]] = mapped_column(Text)
    kind: Mapped[LoraKind] = mapped_column(_Enum(LoraKind), default=LoraKind.STYLE)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Style(Base):
    __tablename__ = "style"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    template_text: Mapped[str] = mapped_column(Text)
    negative_text: Mapped[Optional[str]] = mapped_column(Text)  # dormant (positive-only today)
    normalized_text: Mapped[str] = mapped_column(Text, index=True)  # for exact import matching
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    slots: Mapped[list["StyleSlot"]] = relationship(
        back_populates="style", cascade="all, delete-orphan", order_by="StyleSlot.position"
    )


class StyleSlot(Base):
    """A weight-bearing slot parsed out of a Style template: ``<lora:NAME:W>``
    or ``(tag:W)``. LoRA slots link to the registry by NAME."""

    __tablename__ = "style_slot"

    id: Mapped[int] = mapped_column(primary_key=True)
    style_id: Mapped[int] = mapped_column(ForeignKey("style.id", ondelete="CASCADE"), index=True)
    slot_type: Mapped[SlotType] = mapped_column(_Enum(SlotType))
    token: Mapped[str] = mapped_column(String(512))  # the lora NAME or the tag text
    lora_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lora.id"))
    default_weight: Mapped[float] = mapped_column(Float, default=1.0)
    position: Mapped[int] = mapped_column(Integer, default=0)

    style: Mapped["Style"] = relationship(back_populates="slots")
    lora: Mapped[Optional["Lora"]] = relationship()


# --------------------------------------------------------------------------- #
# Combinations & lineage
# --------------------------------------------------------------------------- #
class Combination(Base):
    __tablename__ = "combination"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(512))
    # sorted style_ids + resolved weights; unique (dedupe)
    normalized_key: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    # sorted style_ids, weights ignored — for style-set vetoes
    style_set_key: Mapped[str] = mapped_column(String(1024), index=True)
    parent_combination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    styles: Mapped[list["CombinationStyle"]] = relationship(
        back_populates="combination", cascade="all, delete-orphan"
    )
    parent: Mapped[Optional["Combination"]] = relationship(
        remote_side=[id], back_populates="children"
    )
    children: Mapped[list["Combination"]] = relationship(back_populates="parent")


class CombinationStyle(Base):
    __tablename__ = "combination_style"
    __table_args__ = (UniqueConstraint("combination_id", "style_id", name="uq_combo_style"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    combination_id: Mapped[int] = mapped_column(
        ForeignKey("combination.id", ondelete="CASCADE"), index=True
    )
    style_id: Mapped[int] = mapped_column(ForeignKey("style.id"), index=True)
    weight_multiplier: Mapped[float] = mapped_column(Float, default=1.0)
    # If set, the whole style is reweighted to this uniform value (every lora + tag
    # set to it, bare tags wrapped) instead of multiplying — the Dial-In model.
    uniform_weight: Mapped[Optional[float]] = mapped_column(Float)
    slot_overrides: Mapped[Optional[dict]] = mapped_column(JSON)  # per-slot weight overrides

    combination: Mapped["Combination"] = relationship(back_populates="styles")
    style: Mapped["Style"] = relationship()


# --------------------------------------------------------------------------- #
# Checkpoints, subjects, categories
# --------------------------------------------------------------------------- #
class Checkpoint(Base):
    __tablename__ = "checkpoint"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    file_path: Mapped[Optional[str]] = mapped_column(String(1024))
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    base_family: Mapped[Optional[str]] = mapped_column(String(64))  # e.g. "Illustrious"

    # Render settings owned by the checkpoint (constant within, varied across).
    sampler: Mapped[Optional[str]] = mapped_column(String(128))
    scheduler: Mapped[Optional[str]] = mapped_column(String(128))
    steps: Mapped[Optional[int]] = mapped_column(Integer)
    cfg_scale: Mapped[Optional[float]] = mapped_column(Float)
    clip_skip: Mapped[Optional[int]] = mapped_column(Integer)
    base_width: Mapped[Optional[int]] = mapped_column(Integer)
    base_height: Mapped[Optional[int]] = mapped_column(Integer)
    # {enabled, upscaler, hires_steps, denoise, scale | target_w/target_h}
    hires_fix: Mapped[Optional[dict]] = mapped_column(JSON)
    extra_params: Mapped[Optional[dict]] = mapped_column(JSON)

    # Default prompt known to work with this checkpoint (quality tags / embeddings).
    default_positive: Mapped[Optional[str]] = mapped_column(Text)
    default_negative: Mapped[Optional[str]] = mapped_column(Text)

    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ContentCategory(Base):
    __tablename__ = "content_category"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)  # the "everything else" row


class TestPrompt(Base):
    __tablename__ = "test_prompt"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    positive_content: Mapped[str] = mapped_column(Text)
    negative_content: Mapped[Optional[str]] = mapped_column(Text)
    content_category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("content_category.id"))
    parent_prompt_id: Mapped[Optional[int]] = mapped_column(ForeignKey("test_prompt.id"))  # variants
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Preferred render size + hires for this subject. Used as the middle tier when
    # queuing (explicit override → subject default → checkpoint default). None = no
    # preference / fall through to the checkpoint.
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    hires: Mapped[Optional[bool]] = mapped_column(Boolean)
    # Regional Prompter replay data: {"args": [...alwayson...], "summary": "...", "meta": {...}}
    regional: Mapped[Optional[dict]] = mapped_column(JSON)

    content_category: Mapped[Optional["ContentCategory"]] = relationship()


# --------------------------------------------------------------------------- #
# Experiments, comparison groups, jobs
# --------------------------------------------------------------------------- #
class Experiment(Base):
    __tablename__ = "experiment"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    checkpoint_id: Mapped[int] = mapped_column(ForeignKey("checkpoint.id"))
    seed_policy: Mapped[SeedPolicy] = mapped_column(_Enum(SeedPolicy), default=SeedPolicy.MATCHED)
    seeds: Mapped[Optional[list]] = mapped_column(JSON)
    overrides: Mapped[Optional[dict]] = mapped_column(JSON)  # width/height/hires_enabled
    sweep_spec: Mapped[Optional[dict]] = mapped_column(JSON)  # 1D/2D weight exploration
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ComparisonGroup(Base):
    __tablename__ = "comparison_group"

    id: Mapped[int] = mapped_column(primary_key=True)
    origin: Mapped[GroupOrigin] = mapped_column(_Enum(GroupOrigin))
    experiment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("experiment.id"))
    checkpoint_id: Mapped[int] = mapped_column(ForeignKey("checkpoint.id"), index=True)
    label: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Job(Base):
    __tablename__ = "job"

    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[Optional[int]] = mapped_column(ForeignKey("experiment.id"))
    type: Mapped[JobType] = mapped_column(_Enum(JobType))
    status: Mapped[JobStatus] = mapped_column(_Enum(JobStatus), default=JobStatus.QUEUED, index=True)
    # Queue ordering: the worker runs higher priority first (re-roll 100 > requested 10 >
    # auto 0), so an urgent re-roll jumps ahead of a big auto-queued backlog. ``origin``
    # is the human label for the queue view (auto-queued vs specifically requested).
    priority: Mapped[int] = mapped_column(Integer, default=0, index=True)
    origin: Mapped[Optional[str]] = mapped_column(String(32))  # 'auto' | 'requested' | 'reroll'
    params: Mapped[Optional[dict]] = mapped_column(JSON)
    error_text: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


# --------------------------------------------------------------------------- #
# Generations / images
# --------------------------------------------------------------------------- #
class Generation(Base):
    __tablename__ = "generation"

    id: Mapped[int] = mapped_column(primary_key=True)
    combination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"), index=True)
    checkpoint_id: Mapped[int] = mapped_column(ForeignKey("checkpoint.id"), index=True)
    test_prompt_id: Mapped[Optional[int]] = mapped_column(ForeignKey("test_prompt.id"))
    content_category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("content_category.id"))
    comparison_group_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("comparison_group.id"), index=True
    )

    seed: Mapped[Optional[int]] = mapped_column(Integer)  # SQLite INTEGER is 64-bit
    full_positive: Mapped[Optional[str]] = mapped_column(Text)
    full_negative: Mapped[Optional[str]] = mapped_column(Text)
    sampler: Mapped[Optional[str]] = mapped_column(String(128))
    scheduler: Mapped[Optional[str]] = mapped_column(String(128))
    steps: Mapped[Optional[int]] = mapped_column(Integer)
    cfg_scale: Mapped[Optional[float]] = mapped_column(Float)
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    hires_fix: Mapped[Optional[dict]] = mapped_column(JSON)

    image_path: Mapped[Optional[str]] = mapped_column(String(1024))  # filename under data_dir/images
    # Absolute path to an image referenced *in place* (imported without copying).
    # When set, the full image is served from here; image_path stays None.
    external_path: Mapped[Optional[str]] = mapped_column(String(1024))
    thumb_path: Mapped[Optional[str]] = mapped_column(String(1024))
    source: Mapped[GenSource] = mapped_column(_Enum(GenSource), default=GenSource.GENERATED)
    is_keeper: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # Per-image removal from the judging pool (a bad single image, not the whole combo).
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    raw_metadata: Mapped[Optional[str]] = mapped_column(Text)  # original PNG "parameters" chunk
    job_id: Mapped[Optional[int]] = mapped_column(ForeignKey("job.id"), index=True)  # the render job that made it
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# --------------------------------------------------------------------------- #
# Judgements: sessions, matches, stars, vetoes
# --------------------------------------------------------------------------- #
class VotingSession(Base):
    """= a Glicko rating period."""

    __tablename__ = "voting_session"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    note: Mapped[Optional[str]] = mapped_column(Text)


class Match(Base):
    __tablename__ = "match"

    id: Mapped[int] = mapped_column(primary_key=True)
    voting_session_id: Mapped[int] = mapped_column(ForeignKey("voting_session.id"), index=True)
    comparison_group_id: Mapped[int] = mapped_column(ForeignKey("comparison_group.id"), index=True)
    checkpoint_id: Mapped[int] = mapped_column(ForeignKey("checkpoint.id"), index=True)
    content_category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("content_category.id"), index=True)
    test_prompt_id: Mapped[Optional[int]] = mapped_column(ForeignKey("test_prompt.id"), index=True)
    generation_a_id: Mapped[int] = mapped_column(ForeignKey("generation.id"))
    generation_b_id: Mapped[int] = mapped_column(ForeignKey("generation.id"))
    # denormalized for fast replay
    combination_a_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"), index=True)
    combination_b_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"), index=True)
    winner: Mapped[MatchWinner] = mapped_column(_Enum(MatchWinner))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class StarRating(Base):
    __tablename__ = "star_rating"

    id: Mapped[int] = mapped_column(primary_key=True)
    voting_session_id: Mapped[int] = mapped_column(ForeignKey("voting_session.id"), index=True)
    generation_id: Mapped[int] = mapped_column(ForeignKey("generation.id"), index=True)
    combination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"), index=True)
    checkpoint_id: Mapped[int] = mapped_column(ForeignKey("checkpoint.id"), index=True)
    content_category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("content_category.id"), index=True)
    stars: Mapped[int] = mapped_column(Integer)  # 1-5
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Veto(Base):
    __tablename__ = "veto"

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[VetoScope] = mapped_column(_Enum(VetoScope))
    combination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("combination.id"), index=True)
    style_set_key: Mapped[Optional[str]] = mapped_column(String(1024), index=True)
    checkpoint_id: Mapped[Optional[int]] = mapped_column(ForeignKey("checkpoint.id"), index=True)  # null = all
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class RatingCache(Base):
    """Optional perf cache for replayed ratings (design §4)."""

    __tablename__ = "rating_cache"
    __table_args__ = (UniqueConstraint("scope_key", "combination_id", name="uq_ratingcache_scope_combo"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(512), index=True)
    combination_id: Mapped[int] = mapped_column(ForeignKey("combination.id"), index=True)
    mu: Mapped[float] = mapped_column(Float)
    rd: Mapped[float] = mapped_column(Float)
    sigma: Mapped[float] = mapped_column(Float)
    n_judgements: Mapped[int] = mapped_column(Integer, default=0)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
