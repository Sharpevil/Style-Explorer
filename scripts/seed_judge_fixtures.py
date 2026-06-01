"""Seed a comparison group with 2 generations (reusing an existing rendered image)
so the judge view has a real 1-v-1 pair to render without waiting on generation."""
from __future__ import annotations

from sqlalchemy import select

from app.core.combination_service import StyleWeightInput, build_combination
from app.core.style_service import create_style
from app.db.models import Checkpoint, ComparisonGroup, Generation, GroupOrigin
from app.db.session import SessionLocal, init_db


def main() -> None:
    init_db()
    with SessionLocal() as db:
        cp = db.scalars(select(Checkpoint)).first()
        if cp is None:
            raise SystemExit("no checkpoints — run setup_dev first")

        # need >=2 combinations
        s1 = create_style(db, "wlop").style
        s2 = create_style(db, "studio ghibli").style
        s3 = create_style(db, "greg rutkowski").style
        comboA = build_combination(db, [StyleWeightInput(s1.id, 0.8), StyleWeightInput(s2.id, 1.0)]).combination
        comboB = build_combination(db, [StyleWeightInput(s1.id, 1.0), StyleWeightInput(s3.id, 0.7)]).combination

        # reuse an existing rendered image so the UI has something to show
        existing = db.scalars(select(Generation).where(Generation.image_path.isnot(None))).first()
        if existing is None:
            raise SystemExit("no existing generation image — run verify_worker first")
        img, thumb = existing.image_path, existing.thumb_path

        grp = ComparisonGroup(origin=GroupOrigin.GENERATED, checkpoint_id=cp.id, label="seed batch")
        db.add(grp)
        db.commit()
        for combo in (comboA, comboB):
            db.add(
                Generation(
                    combination_id=combo.id,
                    checkpoint_id=cp.id,
                    comparison_group_id=grp.id,
                    seed=111,
                    full_positive=f"(demo) {combo.display_name}",
                    image_path=img,
                    thumb_path=thumb,
                )
            )
        db.commit()
        print(f"seeded comparison group {grp.id} on checkpoint {cp.id} with combos "
              f"{comboA.id} ({comboA.display_name}) and {comboB.id} ({comboB.display_name})")


if __name__ == "__main__":
    main()
