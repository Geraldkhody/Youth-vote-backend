"""Committee scoring: the 40% half of the final result (public votes are
the other 60% -- see backend/CLAUDE.md).

compute_committee_scoring() is the one place that combines a category's
real public votes (via app/services/tallies.py::real_vote_totals(), the
only aggregation any rankings/results code may use) with committee scores
to produce, per active nominee of every real category: public share,
committee average, committee share, final percent and rank. Every
endpoint in app/routes/committee.py, app/routes/admin_committee.py and
app/routes/results.py is built on this single function so the formula is
never duplicated.

Real-data rules (same convention as viewer_tallies.py/rankings.py): test
categories and deactivated nominees are excluded everywhere here. A
deactivated committee member's scores are ignored everywhere too --
dropped at the query that reads committee_scores, never just hidden at
display time.
"""

from collections import defaultdict

from app.extensions import db
from app.models.admin_user import AdminUser
from app.models.category import Category
from app.models.committee_score import CommitteeScore
from app.models.nominee import Nominee
from app.models.voting_settings import get_settings
from app.services.tallies import real_vote_totals

# Same weight for every category. Keep these two in sync (they must sum
# to 100) -- this is the only place they're defined.
SCORING_PUBLIC_WEIGHT = 60
SCORING_COMMITTEE_WEIGHT = 40


def active_committee_members():
    """Every active "committee" role account, name order -- deactivated
    members never appear here, so their scores can't affect anything
    computed from this list."""
    return AdminUser.query.filter_by(role="committee", is_active=True).order_by(AdminUser.name).all()


def _compute_category(category, active_members, vote_totals):
    """One category's full scoring breakdown. active_members and
    vote_totals are passed in (rather than recomputed per category) so a
    multi-category call stays at a constant number of queries."""
    nominees = Nominee.query.filter_by(category_id=category.id, is_active=True).order_by(Nominee.full_name).all()
    nominee_ids = [nominee.id for nominee in nominees]
    member_ids = [member.id for member in active_members]

    category_votes = {nominee.id: vote_totals.get(nominee.id, 0) for nominee in nominees}
    category_total_votes = sum(category_votes.values())

    scores_by_nominee = defaultdict(dict)  # nominee_id -> {member_id: score}
    if nominee_ids and member_ids:
        rows = CommitteeScore.query.filter(
            CommitteeScore.nominee_id.in_(nominee_ids),
            CommitteeScore.member_id.in_(member_ids),
        ).all()
        for row in rows:
            scores_by_nominee[row.nominee_id][row.member_id] = row.score

    # Pass 1: each nominee's committee average, needed before shares can
    # be computed (committee_share depends on the category's SUM of
    # averages, not just this nominee's own).
    averages = {}
    for nominee in nominees:
        member_scores = scores_by_nominee.get(nominee.id, {})
        averages[nominee.id] = (sum(member_scores.values()) / len(member_scores)) if member_scores else 0.0
    sum_of_averages = sum(averages.values())

    # Pass 2: shares, final percent and rank.
    unranked = []
    for nominee in nominees:
        member_scores = scores_by_nominee.get(nominee.id, {})
        public_share = (category_votes[nominee.id] / category_total_votes) if category_total_votes else 0.0
        committee_share = (averages[nominee.id] / sum_of_averages) if sum_of_averages else 0.0
        final_percent = round(SCORING_PUBLIC_WEIGHT * public_share + SCORING_COMMITTEE_WEIGHT * committee_share, 1)

        unranked.append({
            "nominee": nominee,
            "public_percent": round(public_share * 100, 1),
            "committee_average": round(averages[nominee.id], 2),
            "score_count": len(member_scores),
            "committee_share_percent": round(committee_share * 100, 1),
            "final_percent": final_percent,
            # Unrounded fractions (0-1), for app/services/results_release.py
            # to turn into the public/final point breakdown without
            # compounding rounding error across public_percent/final_percent.
            "public_share": public_share,
            "committee_share": committee_share,
            "member_scores": member_scores,  # {member_id: score}, internal use only
        })

    ordered = sorted(unranked, key=lambda item: (-item["final_percent"], item["nominee"].full_name.lower(), item["nominee"].id))
    rank = 0
    previous_final = None
    for position, item in enumerate(ordered, start=1):
        if item["final_percent"] != previous_final:
            rank = position
        previous_final = item["final_percent"]
        item["rank"] = rank

    # Complete only when there's at least one active member AND every one
    # of them has scored every active nominee in this category.
    complete = bool(active_members) and all(
        len(item["member_scores"]) == len(active_members) for item in unranked
    )
    missing_members = [
        member for member in active_members
        if any(member.id not in item["member_scores"] for item in unranked)
    ]

    return {
        "category": category,
        "nominees": ordered,
        "complete": complete,
        "missing_members": missing_members,
    }


def compute_committee_scoring():
    """Scoring breakdown for every real category (active, non-test --
    same "real categories" convention as the public rankings), each with
    every active nominee ranked by final percent."""
    categories = Category.query.filter_by(is_active=True, is_test=False).order_by(Category.name).all()
    active_members = active_committee_members()
    vote_totals = real_vote_totals()
    return [_compute_category(category, active_members, vote_totals) for category in categories]


def validate_score_value(score):
    """Raises ValueError unless score is an integer from 0 to 10. A bool
    is rejected even though Python treats it as an int subtype -- "true"
    is not a score."""
    if isinstance(score, bool) or not isinstance(score, int):
        raise ValueError("score must be an integer from 0 to 10")
    if score < 0 or score > 10:
        raise ValueError("score must be an integer from 0 to 10")


def scoreable_nominee(nominee_id):
    """The Nominee row for nominee_id, or None if it doesn't exist, is
    inactive, or belongs to a test category -- any of those make it a 404
    to a committee member, same as it not existing at all."""
    return (
        Nominee.query.join(Category, Nominee.category_id == Category.id)
        .filter(Nominee.id == nominee_id, Nominee.is_active.is_(True), Category.is_test.is_(False))
        .first()
    )


def upsert_committee_score(member_id, nominee_id, score):
    """Create or update member_id's score for nominee_id. Caller must
    have already checked scoreable_nominee() and validate_score_value()."""
    existing = CommitteeScore.query.filter_by(member_id=member_id, nominee_id=nominee_id).first()
    if existing is not None:
        existing.score = score
    else:
        existing = CommitteeScore(member_id=member_id, nominee_id=nominee_id, score=score)
        db.session.add(existing)
    db.session.commit()
    return existing


def member_progress():
    """{member_id: {"name", "scored", "total"}} for every active
    committee member -- "total" is the number of active nominees across
    every real category, "scored" is how many of those this member has
    scored. Used by the admin results endpoint."""
    categories = Category.query.filter_by(is_active=True, is_test=False).all()
    category_ids = [category.id for category in categories]
    total_active_nominees = (
        Nominee.query.filter(Nominee.category_id.in_(category_ids), Nominee.is_active.is_(True)).count()
        if category_ids else 0
    )

    members = active_committee_members()
    member_ids = [member.id for member in members]
    scored_counts = defaultdict(int)
    if member_ids and category_ids:
        rows = (
            db.session.query(CommitteeScore.member_id, db.func.count(CommitteeScore.id))
            .join(Nominee, CommitteeScore.nominee_id == Nominee.id)
            .filter(Nominee.category_id.in_(category_ids), Nominee.is_active.is_(True))
            .filter(CommitteeScore.member_id.in_(member_ids))
            .group_by(CommitteeScore.member_id)
            .all()
        )
        for member_id, count in rows:
            scored_counts[member_id] = count

    return {
        member.id: {"name": member.name, "scored": scored_counts[member.id], "total": total_active_nominees}
        for member in members
    }


def settings_dict():
    """GET /api/admin/committee-settings payload. API field name differs
    from the model's column name on purpose -- same convention as
    rankings_show_levels being called rankings_show_percent in the admin
    rankings API."""
    settings = get_settings()
    return {
        "scoring_locked": settings.committee_scoring_locked,
    }


def update_committee_settings(scoring_locked=None):
    """Update the committee scoring-locked flag, if passed. Raises
    ValueError if a passed value isn't a plain bool. (Release of results is
    no longer a setting here -- see app/services/results_release.py.)"""
    settings = get_settings()

    if scoring_locked is not None:
        if not isinstance(scoring_locked, bool):
            raise ValueError("scoring_locked must be a boolean")
        settings.committee_scoring_locked = scoring_locked

    db.session.commit()
    return settings
