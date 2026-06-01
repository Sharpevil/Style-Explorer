"""Quick manual smoke check (not a pytest). Run: python scripts/smoke.py"""
from sqlalchemy import inspect

import app.main  # noqa: F401  (ensures the app imports cleanly)
from app.config import get_settings
from app.db.models import Base
from app.db.session import engine, init_db
from app.forge import make_client


def main() -> None:
    init_db()
    tables = sorted(inspect(engine).get_table_names())
    print(f"TABLES ({len(tables)}): {', '.join(tables)}")

    expected = {
        "lora", "style", "style_slot", "combination", "combination_style",
        "checkpoint", "content_category", "test_prompt", "experiment",
        "comparison_group", "job", "generation", "voting_session", "match",
        "star_rating", "veto", "rating_cache",
    }
    missing = expected - set(tables)
    print("MISSING TABLES:", missing or "none")

    st = make_client().status()
    print(f"FORGE: reachable={st.reachable} api={st.api_enabled} detail={st.detail!r}")

    s = get_settings()
    print(f"DATA DIR: {s.data_dir}")
    print(f"DB URL: {s.db_url}")


if __name__ == "__main__":
    main()
