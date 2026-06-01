"""Schema + ORM wiring sanity (uses a throwaway in-memory SQLite)."""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.models import (
    Base,
    Combination,
    CombinationStyle,
    Lora,
    LoraKind,
    SlotType,
    Style,
    StyleSlot,
)

EXPECTED_TABLES = {
    "lora", "style", "style_slot", "combination", "combination_style",
    "checkpoint", "content_category", "test_prompt", "experiment",
    "comparison_group", "job", "generation", "voting_session", "match",
    "star_rating", "veto", "rating_cache",
}


@pytest.fixture()
def session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_all_tables_present(session: Session) -> None:
    from sqlalchemy import inspect

    assert EXPECTED_TABLES <= set(inspect(session.get_bind()).get_table_names())


def test_enum_stored_as_value(session: Session) -> None:
    session.add(Lora(name="wlop_style", kind=LoraKind.SLIDER_EFFECT))
    session.commit()
    # stored as the string *value*, not the member name
    raw = session.execute(text("SELECT kind FROM lora WHERE name='wlop_style'")).scalar_one()
    assert raw == "slider_effect"


def test_style_slot_combination_wiring(session: Session) -> None:
    style = Style(
        name="wlop",
        template_text="wlop, <lora:wlop_xl:0.8>, (intricate:1.1)",
        normalized_text="wlop, <lora:wlop_xl:0.8>, (intricate:1.1)",
    )
    style.slots = [
        StyleSlot(slot_type=SlotType.LORA, token="wlop_xl", default_weight=0.8, position=0),
        StyleSlot(slot_type=SlotType.WEIGHTED_TAG, token="intricate", default_weight=1.1, position=1),
    ]
    session.add(style)
    session.commit()

    combo = Combination(display_name="wlop @0.8", normalized_key="k1", style_set_key="s1")
    combo.styles = [CombinationStyle(style=style, weight_multiplier=0.8)]
    session.add(combo)
    session.commit()

    fetched = session.get(Combination, combo.id)
    assert len(fetched.styles) == 1
    assert fetched.styles[0].style.name == "wlop"
    assert len(fetched.styles[0].style.slots) == 2
