"""Tallies for the read-only viewer role (GET /api/viewer/tallies).

Unlike app/services/admin_tallies.py, this counts ONLY real, paid votes:
it excludes test categories (Category.is_test) AND fake test transactions
added via scripts/add_test_vote.py -- a transaction whose reference starts
"TEST" and whose hubtel_session_id starts "TEST-" (see
scripts/remove_test_votes.py for the same convention). A real Hubtel
transaction's reference never starts with "TEST", so this exclusion can
never drop a real vote.

Never exposes a vote count or amount per category or per nominee -- only
each active nominee's rank and "percent" (its share of its category's
real paid votes, to one decimal place).
"""

from collections import defaultdict

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.pricing import format_cedis

TEST_REFERENCE_PREFIX = "TEST"
TEST_SESSION_PREFIX = "TEST-"


def _exclude_fake_test_transactions(query):
    """Filters a Transaction-based query down to transactions that are NOT
    a fake test transaction (reference starting "TEST" AND
    hubtel_session_id starting "TEST-")."""
    return query.filter(
        db.not_(
            db.and_(
                Transaction.reference.like(f"{TEST_REFERENCE_PREFIX}%"),
                Transaction.hubtel_session_id.like(f"{TEST_SESSION_PREFIX}%"),
            )
        )
    )


def _real_paid_vote_totals_by_nominee():
    """{nominee_id: total_votes} for real, paid votes only: the nominee's
    category isn't a test category, and the vote's transaction isn't a
    fake test transaction. Includes deactivated nominees -- a vote they
    received while still active still counts."""
    query = (
        db.session.query(Vote.nominee_id, db.func.sum(Vote.quantity))
        .join(Transaction, Vote.transaction_id == Transaction.id)
        .join(Nominee, Vote.nominee_id == Nominee.id)
        .join(Category, Nominee.category_id == Category.id)
        .filter(Category.is_test.is_(False))
    )
    query = _exclude_fake_test_transactions(query)
    rows = query.group_by(Vote.nominee_id).all()
    return {nominee_id: int(total) for nominee_id, total in rows}


def _rank_nominees_by_percent(nominees, vote_totals):
    """Standard competition ranking (1, 1, 3) over one category's active
    nominees, carrying each one's "percent" share of the category's real
    paid votes -- never the vote count itself. 0.0 for every nominee when
    the category's total is 0 (no division by zero)."""
    ordered = sorted(
        nominees,
        key=lambda nominee: (-vote_totals.get(nominee.id, 0), nominee.full_name.lower(), nominee.id),
    )
    votes_in_order = [vote_totals.get(nominee.id, 0) for nominee in ordered]
    category_total = sum(votes_in_order)

    ranked = []
    rank = 0
    previous_votes = None
    for position, nominee in enumerate(ordered, start=1):
        votes = votes_in_order[position - 1]
        if votes != previous_votes:
            rank = position
        previous_votes = votes
        percent = round(votes * 100 / category_total, 1) if category_total else 0.0
        ranked.append({
            "rank": rank,
            "code": nominee.code,
            "full_name": nominee.full_name,
            "percent": percent,
        })
    return ranked


def compute_viewer_tallies():
    """Build the /api/viewer/tallies payload: a summary of real paid
    votes/payments (with the total amount pre-formatted as display text,
    same convention as admin_tallies.py), plus each non-test category's
    active nominees ranked by percent share -- no vote counts or amounts
    anywhere in categories.
    """
    vote_totals = _real_paid_vote_totals_by_nominee()
    total_votes = sum(vote_totals.values())

    success_query = (
        db.session.query(
            db.func.count(Transaction.id),
            db.func.coalesce(db.func.sum(Transaction.amount_pesewas), 0),
        )
        .join(Nominee, Transaction.nominee_id == Nominee.id)
        .join(Category, Nominee.category_id == Category.id)
        .filter(Transaction.status == "success")
        .filter(Category.is_test.is_(False))
    )
    success_query = _exclude_fake_test_transactions(success_query)
    successful_payments, total_amount_pesewas = success_query.one()

    categories = Category.query.filter_by(is_test=False).order_by(Category.name).all()
    category_ids = [category.id for category in categories]

    active_nominees_by_category = defaultdict(list)
    if category_ids:
        active_nominees = Nominee.query.filter(
            Nominee.category_id.in_(category_ids), Nominee.is_active.is_(True),
        ).all()
        for nominee in active_nominees:
            active_nominees_by_category[nominee.category_id].append(nominee)

    category_payloads = []
    for category in categories:
        nominees = active_nominees_by_category.get(category.id, [])
        category_payloads.append({
            "id": category.id,
            "name": category.name,
            "nominees": _rank_nominees_by_percent(nominees, vote_totals),
        })

    return {
        "summary": {
            "total_votes": total_votes,
            "total_amount_cedis": format_cedis(int(total_amount_pesewas)),
            "successful_payments": int(successful_payments),
        },
        "categories": category_payloads,
    }
