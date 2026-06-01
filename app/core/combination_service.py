"""Combination service (design §2, §5.3): build/dedupe/lineage + resolve to
rendered style fragments with the style-LoRA weight math."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import combinations as keys
from app.core.combinations import ComboStyleSpec
from app.core.styles import SLOT_LORA, render_style, set_uniform_weight
from app.db.models import (
    Combination,
    CombinationStyle,
    Lora,
    LoraKind,
    Style,
)


@dataclass
class StyleWeightInput:
    style_id: int
    weight_multiplier: float = 1.0
    slot_overrides: dict[int, float] | None = None
    # Dial-In uniform mode: reweight the whole style to this flat value.
    uniform_weight: float | None = None


def _specs_with_names(db: Session, items: list[StyleWeightInput]) -> list[ComboStyleSpec]:
    specs: list[ComboStyleSpec] = []
    for it in items:
        style = db.get(Style, it.style_id)
        specs.append(
            ComboStyleSpec(
                style_id=it.style_id,
                weight_multiplier=it.weight_multiplier,
                name=style.name if style else str(it.style_id),
                uniform_weight=it.uniform_weight,
            )
        )
    return specs


@dataclass
class ComboUpsert:
    combination: Combination
    created: bool


def build_combination(
    db: Session,
    items: list[StyleWeightInput],
    *,
    parent_combination_id: int | None = None,
    name_override: str | None = None,
    notes: str | None = None,
) -> ComboUpsert:
    """Create (or fetch the duplicate of) a combination from weighted styles."""
    specs = _specs_with_names(db, items)
    nkey = keys.normalized_key(specs)
    existing = db.scalar(select(Combination).where(Combination.normalized_key == nkey))
    if existing is not None:
        return ComboUpsert(existing, created=False)

    combo = Combination(
        display_name=name_override or keys.display_name(specs),
        normalized_key=nkey,
        style_set_key=keys.style_set_key(specs),
        parent_combination_id=parent_combination_id,
        notes=(notes or None),
    )
    combo.styles = [
        CombinationStyle(
            style_id=it.style_id,
            weight_multiplier=it.weight_multiplier,
            uniform_weight=it.uniform_weight,
            slot_overrides=({str(k): v for k, v in it.slot_overrides.items()} if it.slot_overrides else None),
        )
        for it in items
    ]
    db.add(combo)
    db.commit()
    return ComboUpsert(combo, created=True)


@dataclass
class ResolvedStyle:
    style_id: int
    name: str
    fragment: str           # the re-rendered template with resolved weights
    weight_multiplier: float


@dataclass
class ResolvedCombination:
    combination_id: int
    display_name: str
    styles: list[ResolvedStyle] = field(default_factory=list)
    total_style_lora_weight: float = 0.0

    @property
    def style_fragments(self) -> list[str]:
        return [s.fragment for s in self.styles]


def _lora_kind_map(db: Session) -> dict[int, LoraKind]:
    return {row.id: row.kind for row in db.scalars(select(Lora))}


def resolve_combination(db: Session, combo: Combination) -> ResolvedCombination:
    """Render each style with its resolved weights and compute the style-LoRA total.

    The total sums |resolved weight| over LoRA slots whose registry ``kind`` is
    *style* (slider/effect LoRAs are exempt — §2). Unlinked LoRA slots are treated
    as style (the registry default).
    """
    kinds = _lora_kind_map(db)
    resolved = ResolvedCombination(combination_id=combo.id, display_name=combo.display_name)
    weighted_loras: list[tuple[bool, float]] = []

    for cs in combo.styles:
        style = db.get(Style, cs.style_id)
        if style is None:
            continue
        uniform = getattr(cs, "uniform_weight", None)
        overrides = {int(k): v for k, v in (cs.slot_overrides or {}).items()}
        if uniform is not None:
            # Dial-In uniform mode: set every lora + tag to the same flat weight.
            fragment = set_uniform_weight(style.template_text, uniform)
        else:
            fragment = render_style(
                style.template_text, multiplier=cs.weight_multiplier, slot_overrides=overrides
            )
        resolved.styles.append(
            ResolvedStyle(
                style_id=style.id,
                name=style.name,
                fragment=fragment,
                weight_multiplier=cs.weight_multiplier,
            )
        )
        # weight math over this style's LoRA slots
        for idx, slot in enumerate(sorted(style.slots, key=lambda s: s.position)):
            if slot.slot_type.value != SLOT_LORA:
                continue
            if uniform is not None:
                resolved_w = uniform  # uniform mode flattens every lora to this value
            else:
                resolved_w = overrides.get(idx, round(slot.default_weight * cs.weight_multiplier, 4))
            is_style = True
            if slot.lora_id is not None and slot.lora_id in kinds:
                is_style = kinds[slot.lora_id] == LoraKind.STYLE
            weighted_loras.append((is_style, resolved_w))

    resolved.total_style_lora_weight = keys.total_style_lora_weight(weighted_loras)
    return resolved


def list_combinations(db: Session, *, limit: int = 500, offset: int = 0) -> list[Combination]:
    return list(
        db.scalars(
            select(Combination).order_by(Combination.created_at.desc()).limit(limit).offset(offset)
        )
    )


def count_combinations(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Combination)) or 0


def get_combination(db: Session, combo_id: int) -> Combination | None:
    return db.get(Combination, combo_id)
