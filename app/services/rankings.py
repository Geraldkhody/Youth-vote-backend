"""Public rankings: rank order for every active, non-test category. See
CLAUDE.md -- the public never sees a vote count unless an admin has turned
on rankings_show_counts, and even then only each nominee's "votes" integer
is exposed. Separately, an admin can turn on rankings_show_levels (API name:
the percent switch) to expose each nominee's integer "percent" -- its share
of its category's total confirmed votes -- without ever exposing a count.

The cached payload (see compute_public_rankings/get_public_rankings) always
carries each nominee's vote count and percent internally, so either switch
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


def percent_shares(votes_list):
    """Whole-percent share of each value's contribution to the sum of
    votes_list, using the largest-remainder method so the result always
    sums to exactly 100 (or all zeros if the total is 0 -- no division by
    zero, and no category "almost" sums to 100 due to rounding)."""
    total = sum(votes_list)
    if total == 0:
        return [0] * len(votes_list)

    exact = [votes * 100 / total for votes in votes_list]
    shares = [int(value) for value in exact]  # floor -- every value is >= 0

    # The floors undershoot 100 by some amount; hand that remainder out one
    # point at a time to whichever entries lost the most to flooring.
    remainder = 100 - sum(shares)
    by_lost_fraction = sorted(range(len(votes_list)), key=lambda i: exact[i] - shares[i], reverse=True)
    for i in by_lost_fraction[:remainder]:
        shares[i] += 1

    return shares


def _rank_nominees(nominees, vote_totals):
    """Standard competition ranking (1, 1, 3) over one category's
    nominees: most votes first, ties broken by name (case-insensitive)
    then id, and a nominee with no votes falls to the bottom naturally.

    Each nominee also gets an integer "percent": its share of the
    category's total confirmed votes (all of this category's active
    nominees), computed by percent_shares() so the category's percentages
    always add up to 100. This is computed unconditionally -- it's part of
    the cached payload, and whether it's actually shown to the public is
    decided later, per request, in build_public_categories.
    """
    ordered = sorted(
        nominees,
        key=lambda nominee: (-vote_totals.get(nominee.id, 0), nominee.full_name.lower(), nominee.id),
    )

    votes_in_order = [vote_totals.get(nominee.id, 0) for nominee in ordered]
    percents = percent_shares(votes_in_order)

    ranked = []
    rank = 0
    previous_votes = None
    for position, nominee in enumerate(ordered, start=1):
        votes = votes_in_order[position - 1]
        if votes != previous_votes:
            rank = position
        previous_votes = votes
        ranked.append({
            "rank": rank, "code": nominee.code, "full_name": nominee.full_name,
            "votes": votes, "percent": percents[position - 1],
        })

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

    result = []
    for category in categories:
        category_nominees = nominees_by_category.get(category.id, [])
        result.append({
            "id": category.id,
            "name": category.name,
            "nominees": _rank_nominees(category_nominees, vote_totals),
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


def build_public_categories(categories, show_counts, show_percent):
    """Turn the cached/computed categories (each nominee carrying an
    internal "votes" count and "percent") into the shape the public
    response may actually return.

    show_counts and show_percent are independent. "votes" is stripped
    unless show_counts is on; "percent" is stripped unless show_percent is
    on. This runs on every request against the CURRENT settings, so
    flipping either switch takes effect immediately even while the cache
    is still warm.
    """
    def strip_nominee(nominee):
        return {
            key: value for key, value in nominee.items()
            if (key != "votes" or show_counts) and (key != "percent" or show_percent)
        }

    built = []
    for category in categories:
        built.append({**category, "nominees": [strip_nominee(n) for n in category["nominees"]]})
    return built
