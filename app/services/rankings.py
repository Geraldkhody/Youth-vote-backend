"""Public rankings: rank order for every active, non-test category. See
CLAUDE.md -- the public never sees a vote count unless an admin has turned
on rankings_show_counts, and even then only each nominee's "votes" integer
is exposed, never a percentage, share, gap or total. Separately, an admin
can turn on rankings_show_levels to expose each nominee's rounded "level"
(0-20, relative to its category leader) without ever exposing a count.

The cached payload (see compute_public_rankings/get_public_rankings) always
carries each nominee's vote count and level internally, so either switch
can be turned on without a recompute. app/routes/rankings.py strips that
content out on every request when the matching setting is off -- see
build_public_categories.
"""

from collections import defaultdict

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.rankings_cache import RankingsCache
from app.services.tallies import real_vote_totals

# The only cache_key this feature uses -- one shared rankings payload for
# every visitor, not one per category, so the cache table stays a single row.
PUBLIC_RANKINGS_CACHE_KEY = "public_rankings"


def _rank_nominees(nominees, vote_totals, leader_votes, levels_ready):
    """Standard competition ranking (1, 1, 3) over one category's
    nominees: most votes first, ties broken by name (case-insensitive)
    then id, and a nominee with no votes falls to the bottom naturally.

    When levels_ready, each nominee also gets an integer "level" (0-20):
    how close it is to leader_votes, rounded DOWN in fixed steps rather
    than given as an exact ratio -- that's what keeps it from revealing
    the real vote count. Integer math only (votes * 20 // leader_votes),
    so only the leader, or a nominee tied with the leader, can reach 20.
    """
    ordered = sorted(
        nominees,
        key=lambda nominee: (-vote_totals.get(nominee.id, 0), nominee.full_name.lower(), nominee.id),
    )

    ranked = []
    rank = 0
    previous_votes = None
    for position, nominee in enumerate(ordered, start=1):
        votes = vote_totals.get(nominee.id, 0)
        if votes != previous_votes:
            rank = position
        previous_votes = votes
        entry = {"rank": rank, "code": nominee.code, "full_name": nominee.full_name, "votes": votes}
        if levels_ready:
            entry["level"] = (votes * 20) // leader_votes
        ranked.append(entry)

    return ranked


def compute_public_rankings(now):
    """Build the public rankings payload: a list of active, non-test
    categories (ordered by name), each with its nominees ranked.

    Runs a CONSTANT number of queries (3) no matter how many categories or
    nominees exist, so this scales -- one query for the categories, one for
    their nominees, and one (inside real_vote_totals()) for every vote
    total. `now` is accepted for interface symmetry with get_public_rankings
    but isn't otherwise used -- ranking is always computed from live state.
    """
    categories = (
        Category.query.filter_by(is_active=True, is_test=False).order_by(Category.name).all()
    )
    category_ids = [category.id for category in categories]

    nominees_by_category = defaultdict(list)
    if category_ids:
        nominees = Nominee.query.filter(
            Nominee.category_id.in_(category_ids), Nominee.is_active.is_(True),
        ).all()
        for nominee in nominees:
            nominees_by_category[nominee.category_id].append(nominee)

    vote_totals = real_vote_totals()
    min_leader_votes = current_app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"]

    result = []
    for category in categories:
        category_nominees = nominees_by_category.get(category.id, [])
        leader_votes = max((vote_totals.get(n.id, 0) for n in category_nominees), default=0)
        # min_leader_votes is always >= 1 (enforced in config.py), so this
        # also guarantees leader_votes > 0 -- a leader with 0 votes never
        # produces levels. Below the minimum, small numbers would let the
        # level reveal the exact count, so the category gets no levels at all.
        levels_ready = leader_votes >= min_leader_votes
        result.append({
            "id": category.id,
            "name": category.name,
            "levels_ready": levels_ready,
            "nominees": _rank_nominees(category_nominees, vote_totals, leader_votes, levels_ready),
        })
    return result


def _store_cache(payload, generated_at):
    """Upsert the single rankings_cache row. If two requests race to
    recompute at the same time, the loser's INSERT hits the unique
    constraint on cache_key -- caught and turned into an UPDATE instead, so
    neither request errors."""
    cache = RankingsCache.query.filter_by(cache_key=PUBLIC_RANKINGS_CACHE_KEY).first()
    if cache is not None:
        cache.payload = payload
        cache.generated_at = generated_at
        db.session.commit()
        return

    cache = RankingsCache(cache_key=PUBLIC_RANKINGS_CACHE_KEY, payload=payload, generated_at=generated_at)
    db.session.add(cache)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        cache = RankingsCache.query.filter_by(cache_key=PUBLIC_RANKINGS_CACHE_KEY).first()
        cache.payload = payload
        cache.generated_at = generated_at
        db.session.commit()


def get_public_rankings(now):
    """Return (payload, generated_at) -- the cached rankings payload if
    it's still younger than RANKINGS_CACHE_SECONDS, otherwise a freshly
    computed one that's stored back to the cache."""
    cache = RankingsCache.query.filter_by(cache_key=PUBLIC_RANKINGS_CACHE_KEY).first()
    if cache is not None:
        age_seconds = (now - cache.generated_at).total_seconds()
        if age_seconds < current_app.config["RANKINGS_CACHE_SECONDS"]:
            return cache.payload, cache.generated_at

    payload = compute_public_rankings(now)
    _store_cache(payload, now)
    return payload, now


def build_public_categories(categories, show_counts, show_levels):
    """Turn the cached/computed categories (each nominee carrying an
    internal "votes" count and, when ready, a "level") into the shape the
    public response may actually return.

    show_counts and show_levels are independent. "votes" is stripped
    unless show_counts is on; "level" and "levels_ready" are stripped
    unless show_levels is on. This runs on every request against the
    CURRENT settings, so flipping either switch takes effect immediately
    even while the cache is still warm.
    """
    def strip_nominee(nominee):
        nominee = {key: value for key, value in nominee.items() if key != "votes" or show_counts}
        if not show_levels:
            nominee.pop("level", None)
        return nominee

    built = []
    for category in categories:
        new_category = {**category, "nominees": [strip_nominee(n) for n in category["nominees"]]}
        if not show_levels:
            new_category.pop("levels_ready", None)
        built.append(new_category)
    return built
