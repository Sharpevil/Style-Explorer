"""Judging + ranking-from-DB service (design §7, §8 basic matchmaker).

Bridges the persisted judgement log (matches, stars, vetoes) to the pure ranking
engine in ``app.ranking``. Responsibilities:
  * voting sessions (= Glicko rating periods);
  * comparison batches (create a group + enqueue its generations);
  * a basic uncertainty-light matchmaker (pick a fair pair / fall back to a star);
  * recording matches / stars / vetoes;
  * ``ladder_from_db`` — replay the filtered judgement log into a ranked, tiered ladder.

The fancy matchmaker (uncertainty-targeted, focus modes) and bandit explore are M3;
this is the M2 "first usable slice".
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.generation_service import enqueue_batch
from app.ranking.ladder import (
    LadderEntry,
    MatchRecord,
    StarRecord,
    assign_tiers,
    build_ladder,
    ranked,
)
from app.db.models import (
    Checkpoint,
    Combination,
    ComparisonGroup,
    Generation,
    GenSource,
    GroupOrigin,
    Match,
    MatchWinner,
    StarRating,
    Veto,
    VetoScope,
    VotingSession,
)


# --------------------------------------------------------------------------- #
# Voting sessions (rating periods)
# --------------------------------------------------------------------------- #
def get_or_create_open_session(db: Session) -> VotingSession:
    vs = db.scalar(select(VotingSession).where(VotingSession.ended_at.is_(None)).order_by(VotingSession.id.desc()))
    if vs is None:
        vs = VotingSession()
        db.add(vs)
        db.commit()
    return vs


def close_open_session(db: Session) -> None:
    vs = db.scalar(select(VotingSession).where(VotingSession.ended_at.is_(None)))
    if vs is not None:
        vs.ended_at = datetime.now(timezone.utc)
        db.commit()


# --------------------------------------------------------------------------- #
# Comparison batches (queue a set generated-together for 1-v-1)
# --------------------------------------------------------------------------- #
def start_comparison_batch(
    db: Session,
    *,
    checkpoint_id: int,
    combination_ids: list[int],
    subject_id: int | None = None,
    width: int | None = None,
    height: int | None = None,
    hires_enabled: bool | None = None,
    label: str | None = None,
    origin: str = "requested",
) -> ComparisonGroup:
    group = ComparisonGroup(
        origin=GroupOrigin.GENERATED, checkpoint_id=checkpoint_id, label=label
    )
    db.add(group)
    db.commit()
    enqueue_batch(
        db,
        checkpoint_id=checkpoint_id,
        combination_ids=combination_ids,
        subject_id=subject_id,
        width=width,
        height=height,
        hires_enabled=hires_enabled,
        comparison_group_id=group.id,
        origin=origin,
    )
    return group


# --------------------------------------------------------------------------- #
# Matchmaker (basic)
# --------------------------------------------------------------------------- #
def ready_image_clause():
    """A generation is judgeable iff it has a viewable image — a stored file
    (``image_path`` — generated/uploaded) OR an in-place reference (``external_path``
    — imported without copying) — and hasn't been removed from the pool
    (``is_hidden``). Shared so every 'ready' query agrees."""
    return and_(
        or_(Generation.image_path.isnot(None), Generation.external_path.isnot(None)),
        Generation.is_hidden.isnot(True),
    )


def _ready_generations(
    db: Session, checkpoint_id: int, *, grouped_only: bool = False, source: GenSource | None = None
) -> list[Generation]:
    stmt = select(Generation).where(
        Generation.checkpoint_id == checkpoint_id, ready_image_clause()
    )
    if grouped_only:
        stmt = stmt.where(Generation.comparison_group_id.isnot(None))
    if source is not None:
        stmt = stmt.where(Generation.source == source)
    return list(db.scalars(stmt))


def _gen_match_counts(db: Session, checkpoint_id: int) -> dict[int, int]:
    counts: dict[int, int] = defaultdict(int)
    for a, b in db.execute(
        select(Match.generation_a_id, Match.generation_b_id).where(Match.checkpoint_id == checkpoint_id)
    ).all():
        counts[a] += 1
        counts[b] += 1
    return counts


def next_pair(
    db: Session, checkpoint_id: int, *, source: GenSource | None = None
) -> tuple[Generation, Generation] | None:
    """Pick a fair 1-v-1 pair from a comparison group (least-compared first)."""
    gens = _ready_generations(db, checkpoint_id, grouped_only=True, source=source)
    groups: dict[int, list[Generation]] = defaultdict(list)
    for g in gens:
        groups[g.comparison_group_id].append(g)
    candidates = [g for g in groups.values() if len(g) >= 2]
    if not candidates:
        return None
    counts = _gen_match_counts(db, checkpoint_id)
    # group with the least judging so far
    group = min(candidates, key=lambda gl: sum(counts.get(g.id, 0) for g in gl))
    group_sorted = sorted(group, key=lambda g: counts.get(g.id, 0))
    a = group_sorted[0]
    # prefer a partner with a different combination
    b = next((g for g in group_sorted[1:] if g.combination_id != a.combination_id), group_sorted[1])
    return a, b


def next_singleton(
    db: Session, checkpoint_id: int, *, source: GenSource | None = None
) -> Generation | None:
    """A ready generation with no star yet (for the solo-star fallback)."""
    rated = set(
        db.scalars(select(StarRating.generation_id).where(StarRating.checkpoint_id == checkpoint_id))
    )
    gens = _ready_generations(db, checkpoint_id, source=source)
    unrated = [g for g in gens if g.id not in rated]
    if not unrated:
        return None
    # prefer ungrouped singletons
    unrated.sort(key=lambda g: (g.comparison_group_id is not None, g.id))
    return unrated[0]


@dataclass
class Judgement:
    mode: str  # 'pair' | 'star' | 'empty'
    a: Generation | None = None
    b: Generation | None = None
    single: Generation | None = None


def checkpoint_with_ready_images(db: Session, *, source: GenSource | None = None) -> int | None:
    """The checkpoint that has the most ready-to-judge images (so 'just judge what's
    ready' needs no selection). Ready = a stored or in-place-referenced image. An
    optional ``source`` restricts to generated-in-app vs imported images."""
    stmt = (
        select(Generation.checkpoint_id, func.count())
        .where(ready_image_clause())
        .group_by(Generation.checkpoint_id)
        .order_by(func.count().desc())
    )
    if source is not None:
        stmt = stmt.where(Generation.source == source)
    rows = db.execute(stmt).all()
    return rows[0][0] if rows else None


def ready_source_counts(db: Session, checkpoint_id: int | None = None) -> dict[str, int]:
    """How many ready-to-judge images exist per source ('generated'/'imported').
    Used to default + label the Play source toggle. ``checkpoint_id=None`` pools all."""
    stmt = select(Generation.source, func.count()).where(ready_image_clause()).group_by(Generation.source)
    if checkpoint_id is not None:
        stmt = stmt.where(Generation.checkpoint_id == checkpoint_id)
    out: dict[str, int] = {GenSource.GENERATED.value: 0, GenSource.IMPORTED.value: 0}
    for src, n in db.execute(stmt).all():
        key = src.value if isinstance(src, GenSource) else str(src)
        out[key] = n
    return out


def default_judging_source(db: Session) -> GenSource:
    """Pick which source to lead with: whichever has more ready images (prefer
    generated on a tie / empty library)."""
    counts = ready_source_counts(db)
    if counts.get(GenSource.IMPORTED.value, 0) > counts.get(GenSource.GENERATED.value, 0):
        return GenSource.IMPORTED
    return GenSource.GENERATED


def checkpoint_activity(db: Session) -> dict[int, int]:
    """checkpoint_id -> a rough 'results' count (matches + stars + ready images),
    for ordering the rankings picker so the most-judged checkpoints come first."""
    counts: dict[int, int] = {}
    for cid, n in db.execute(select(Match.checkpoint_id, func.count()).group_by(Match.checkpoint_id)):
        counts[cid] = counts.get(cid, 0) + n
    for cid, n in db.execute(select(StarRating.checkpoint_id, func.count()).group_by(StarRating.checkpoint_id)):
        counts[cid] = counts.get(cid, 0) + n
    for cid, n in db.execute(
        select(Generation.checkpoint_id, func.count()).where(ready_image_clause()).group_by(Generation.checkpoint_id)
    ):
        counts[cid] = counts.get(cid, 0) + n
    return counts


def default_generation_checkpoint(db: Session) -> int | None:
    """Best checkpoint to auto-generate on: prefer a Forge-reconciled, non-placeholder,
    already-active one (so 'generate & judge' needs no selection)."""
    cps = list(db.scalars(select(Checkpoint)))
    if not cps:
        return None

    def rank(cp: Checkpoint):
        reconciled = bool((cp.extra_params or {}).get("forge_title"))
        not_placeholder = not (cp.name or "").startswith("Imported (")
        n_gen = db.scalar(
            select(func.count()).select_from(Generation).where(Generation.checkpoint_id == cp.id)
        ) or 0
        return (reconciled, not_placeholder, n_gen)

    return max(cps, key=rank).id


def _best_pair(db: Session, checkpoint_id: int, *, source: GenSource | None = None):
    """Uncertainty-targeted pair (M3) with a fall back to the basic fair pair."""
    try:
        from app.core.matchmaker import next_pair_uncertain

        pair = next_pair_uncertain(db, checkpoint_id, source=source)
    except Exception:  # noqa: BLE001 — never let matchmaker choice break judging
        pair = None
    return pair or next_pair(db, checkpoint_id, source=source)


def next_judgement(
    db: Session, checkpoint_id: int, *, prefer_star: bool = False, source: GenSource | None = None
) -> Judgement:
    """Next thing to judge. ``prefer_star`` flips the order so single-image star
    rating leads (the explicit "Rate" mode); otherwise 1-v-1 comparison leads.
    ``source`` restricts the pool to in-app generated vs imported images."""
    if prefer_star:
        single = next_singleton(db, checkpoint_id, source=source)
        if single is not None:
            return Judgement(mode="star", single=single)
        pair = _best_pair(db, checkpoint_id, source=source)
        if pair is not None:
            return Judgement(mode="pair", a=pair[0], b=pair[1])
        return Judgement(mode="empty")

    pair = _best_pair(db, checkpoint_id, source=source)
    if pair is not None:
        return Judgement(mode="pair", a=pair[0], b=pair[1])
    single = next_singleton(db, checkpoint_id, source=source)
    if single is not None:
        return Judgement(mode="star", single=single)
    return Judgement(mode="empty")


# --------------------------------------------------------------------------- #
# Recording judgements
# --------------------------------------------------------------------------- #
def record_match(db: Session, gen_a_id: int, gen_b_id: int, winner: str) -> Match | None:
    a = db.get(Generation, gen_a_id)
    b = db.get(Generation, gen_b_id)
    if a is None or b is None:
        return None
    vs = get_or_create_open_session(db)
    match = Match(
        voting_session_id=vs.id,
        comparison_group_id=a.comparison_group_id or b.comparison_group_id,
        checkpoint_id=a.checkpoint_id,
        content_category_id=a.content_category_id,
        test_prompt_id=a.test_prompt_id,
        generation_a_id=a.id,
        generation_b_id=b.id,
        combination_a_id=a.combination_id,
        combination_b_id=b.combination_id,
        winner=MatchWinner(winner),
    )
    db.add(match)
    db.commit()
    return match


def record_star(db: Session, gen_id: int, stars: int) -> StarRating | None:
    g = db.get(Generation, gen_id)
    if g is None:
        return None
    vs = get_or_create_open_session(db)
    rating = StarRating(
        voting_session_id=vs.id,
        generation_id=g.id,
        combination_id=g.combination_id,
        checkpoint_id=g.checkpoint_id,
        content_category_id=g.content_category_id,
        stars=max(1, min(5, stars)),
    )
    db.add(rating)
    db.commit()
    return rating


def record_veto(
    db: Session,
    *,
    combination_id: int,
    scope: str = "style_set",
    checkpoint_id: int | None = None,
    reason: str | None = None,
) -> Veto | None:
    combo = db.get(Combination, combination_id)
    if combo is None:
        return None
    veto = Veto(
        scope=VetoScope(scope),
        combination_id=combination_id if scope == "exact_combination" else None,
        style_set_key=combo.style_set_key if scope == "style_set" else None,
        checkpoint_id=checkpoint_id,
        reason=reason,
    )
    db.add(veto)
    db.commit()
    return veto


def undo_last_judgement(db: Session) -> str | None:
    """Delete the most recent match or star (basic undo-stack; design §13 rule 7)."""
    last_match = db.scalar(select(Match).order_by(Match.id.desc()))
    last_star = db.scalar(select(StarRating).order_by(StarRating.id.desc()))
    m_id = last_match.id if last_match else -1
    s_id = last_star.id if last_star else -1
    if m_id < 0 and s_id < 0:
        return None
    # whichever was created most recently (higher id ~ later)
    if m_id >= s_id:
        db.delete(last_match)
        db.commit()
        return "match"
    db.delete(last_star)
    db.commit()
    return "star"


# --------------------------------------------------------------------------- #
# Ladder from the persisted log (replay under a filter)
# --------------------------------------------------------------------------- #
def _vetoed_combo_ids(db: Session, checkpoint_id: int | None) -> set[int]:
    """Combination ids hidden by a veto applying to this checkpoint (or all).

    ``checkpoint_id=None`` (the pooled all-checkpoints view) honours every veto.
    """
    if checkpoint_id is None:
        vetoes = db.scalars(select(Veto)).all()
    else:
        vetoes = db.scalars(
            select(Veto).where(or_(Veto.checkpoint_id == checkpoint_id, Veto.checkpoint_id.is_(None)))
        ).all()
    vetoed: set[int] = set()
    style_set_keys: set[str] = set()
    for v in vetoes:
        if v.scope == VetoScope.EXACT_COMBINATION and v.combination_id:
            vetoed.add(v.combination_id)
        elif v.scope == VetoScope.STYLE_SET and v.style_set_key:
            style_set_keys.add(v.style_set_key)
    if style_set_keys:
        for cid in db.scalars(
            select(Combination.id).where(Combination.style_set_key.in_(style_set_keys))
        ):
            vetoed.add(cid)
    return vetoed


@dataclass
class LadderRow:
    combination_id: int
    display_name: str
    rating: float
    rd: float
    conservative: float
    tier: str
    n_matches: int
    n_stars: int
    seeded_from_stars: bool


@dataclass
class LadderView:
    rows: list[LadderRow] = field(default_factory=list)
    n_combos: int = 0
    n_matches: int = 0


def ladder_from_db(
    db: Session,
    *,
    checkpoint_id: int | None,
    category_ids: list[int] | None = None,
    test_prompt_id: int | None = None,
    include_stars: bool = True,
    k_tier: float = 2.0,
    s_floor: float = 1600.0,
) -> LadderView:
    """Replay the filtered judgement log into a ranked, tiered ladder (design §7.1).

    ``checkpoint_id=None`` pools matches/stars across **all** checkpoints (the
    default All-checkpoints ranking view).
    """
    mstmt = select(Match).where(Match.winner != MatchWinner.SKIP)
    if checkpoint_id is not None:
        mstmt = mstmt.where(Match.checkpoint_id == checkpoint_id)
    if category_ids:
        mstmt = mstmt.where(Match.content_category_id.in_(category_ids))
    if test_prompt_id:
        mstmt = mstmt.where(Match.test_prompt_id == test_prompt_id)

    matches: list[MatchRecord] = []
    for m in db.scalars(mstmt):
        if m.combination_a_id is None or m.combination_b_id is None:
            continue
        matches.append(
            MatchRecord(
                period=m.voting_session_id,
                combo_a=m.combination_a_id,
                combo_b=m.combination_b_id,
                winner=m.winner.value,
            )
        )

    stars: list[StarRecord] = []
    if include_stars:
        sstmt = select(StarRating)
        if checkpoint_id is not None:
            sstmt = sstmt.where(StarRating.checkpoint_id == checkpoint_id)
        if category_ids:
            sstmt = sstmt.where(StarRating.content_category_id.in_(category_ids))
        for s in db.scalars(sstmt):
            if s.combination_id is None:
                continue
            stars.append(StarRecord(combo_id=s.combination_id, stars=s.stars, period=s.voting_session_id))

    vetoed = _vetoed_combo_ids(db, checkpoint_id)
    entries = build_ladder(matches, stars, vetoed=vetoed, include_stars=include_stars)
    tiers = assign_tiers(entries, k=k_tier, s_floor=s_floor)

    names = dict(db.execute(select(Combination.id, Combination.display_name)).all())
    rows: list[LadderRow] = []
    for e in ranked(entries, k=k_tier):
        rows.append(
            LadderRow(
                combination_id=e.combination_id,
                display_name=names.get(e.combination_id, f"#{e.combination_id}"),
                rating=e.rating.rating,
                rd=e.rating.rd,
                conservative=e.conservative(k_tier),
                tier=tiers.get(e.combination_id, "D"),
                n_matches=e.n_matches,
                n_stars=e.n_stars,
                seeded_from_stars=e.seeded_from_stars,
            )
        )
    return LadderView(rows=rows, n_combos=len(rows), n_matches=len(matches))
