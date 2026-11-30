"""Real vote totals -- the ONLY aggregation any rankings/results code may
use. Any future rankings or results feature must call real_vote_totals()
rather than summing Vote rows itself, so test-category votes (see
docs/TEST_CATEGORY.md) can never leak into a real result.
"""

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.vote import Vote


def real_vote_totals():
    """{nominee_id: total_votes} for every nominee in a non-test category.

    Sums Vote.quantity per nominee, excluding any nominee whose category
    is_test is True. A nominee with no votes yet is simply absent from the
    returned dict.
    """
    rows = (
        db.session.query(Vote.nominee_id, db.func.sum(Vote.quantity))
        .join(Nominee, Vote.nominee_id == Nominee.id)
        .join(Category, Nominee.category_id == Category.id)
        .filter(Category.is_test.is_(False))
        .group_by(Vote.nominee_id)
        .all()
    )
    return {nominee_id: int(total) for nominee_id, total in rows}


def vote_totals_including_test():
    """{nominee_id: total_votes} for EVERY nominee, test categories
    included.

    Admin-only. This exists solely for app/routes/tallies_admin.py's
    ?include_test=1 option -- never use this for anything a non-admin can
    see, and never use it for the public rankings feature. Use
    real_vote_totals() for that.
    """
    rows = (
        db.session.query(Vote.nominee_id, db.func.sum(Vote.quantity))
        .group_by(Vote.nominee_id)
        .all()
    )
    return {nominee_id: int(total) for nominee_id, total in rows}
