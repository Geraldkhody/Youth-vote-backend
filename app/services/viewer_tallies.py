"""Tallies for the read-only viewer role (GET /api/viewer/tallies).

Unlike app/services/admin_tallies.py, this counts ONLY real, paid votes:
it excludes test categories (Category.is_test) AND fake test transactions
added via scripts/add_test_vote.py -- a transaction whose reference starts
"TEST" and whose hubtel_session_id starts "TEST-" (see
scripts/remove_test_votes.py for the same convention). A real Hubtel
transaction's reference never starts with "TEST", so this exclusion can
never drop a real vote.

Never exposes a real vote count or amount per category or per nominee --
only each active nominee's rank and "percent" (its share of its
category's real paid votes, to one decimal place), computed from the real
counts. When "viewer reporting" is enabled (see
app/services/viewer_reporting.py), each nominee also gets a "votes" key:
a demonstration count, scaled so the whole table sums to the shown
(subtracted) total -- never the real count.
"""

from collections import defaultdict

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.models.voting_settings import _isoformat_utc, get_settings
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
    the category's total is 0 (no division by zero).

    Returns (ranked, votes_in_order): the ranked dicts, plus each
    nominee's real vote count in the same order -- used by
    compute_viewer_tallies() to scale a demonstration "votes" value
    across the whole table, never included here."""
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
    return ranked, votes_in_order


def _largest_remainder_allocation(total, weights):
    """Split the non-negative integer `total` across `weights` (a list of
    non-negative numbers) in proportion to each weight, as whole numbers
    that sum to EXACTLY `total`, using the largest-remainder method: each
    entry gets the floor of its exact share, then the leftover units go
    to the entries with the largest fractional remainder (ties broken by
    position, so the result is deterministic). All zero if the weights
    sum to 0, or if total is 0."""
    weight_sum = sum(weights)
    if weight_sum == 0 or total == 0:
        return [0] * len(weights)

    exact_shares = [total * weight / weight_sum for weight in weights]
    allocated = [int(share) for share in exact_shares]
    leftover = total - sum(allocated)

    by_remainder = sorted(range(len(weights)), key=lambda i: exact_shares[i] - allocated[i], reverse=True)
    for i in by_remainder[:leftover]:
        allocated[i] += 1
    return allocated


def compute_viewer_tallies():
    """Build the /api/viewer/tallies payload: a summary of paid
    votes/payments (with the total amount pre-formatted as display text,
    same convention as admin_tallies.py), plus each non-test category's
    active nominees ranked by percent share.

    When "viewer reporting" is enabled (see app/services/viewer_reporting.py),
    the summary's totals are the real totals minus the admin's subtract
    amounts (floored at 0), and each nominee also gets a "votes" key: a
    demonstration count, scaled so the whole table sums to exactly the
    shown total_votes -- never the real count. When disabled, there is no
    "votes" key anywhere, and the summary shows the real totals. Either
    way, "percent" is always the real share -- see backend/CLAUDE.md.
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

    settings = get_settings()
    if settings.viewer_report_enabled:
        summary_total_votes = max(0, total_votes - (settings.viewer_subtract_votes or 0))
        # One vote = GHS 1.00 in this demonstration view, so the amount
        # number always equals the vote number.
        summary_total_amount_pesewas = summary_total_votes * 100
        summary_successful_payments = max(0, int(successful_payments) - (settings.viewer_subtract_payments or 0))
        reporting = {"adjusted": True}
    else:
        summary_total_votes = total_votes
        summary_total_amount_pesewas = int(total_amount_pesewas)
        summary_successful_payments = int(successful_payments)
        reporting = {"adjusted": False}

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
    all_ranked = []
    all_real_votes = []
    for category in categories:
        nominees = active_nominees_by_category.get(category.id, [])
        ranked, votes_in_order = _rank_nominees_by_percent(nominees, vote_totals)
        category_payloads.append({
            "id": category.id,
            "name": category.name,
            "nominees": ranked,
        })
        all_ranked.extend(ranked)
        all_real_votes.extend(votes_in_order)

    if settings.viewer_report_enabled:
        # Scale across the WHOLE table at once (not per category) so the
        # shown counts sum to exactly summary_total_votes.
        shown_votes = _largest_remainder_allocation(summary_total_votes, all_real_votes)
        for nominee_dict, shown in zip(all_ranked, shown_votes):
            nominee_dict["votes"] = shown

    return {
        "summary": {
            "total_votes": summary_total_votes,
            "total_amount_pesewas": summary_total_amount_pesewas,
            "total_amount_cedis": format_cedis(summary_total_amount_pesewas),
            "successful_payments": summary_successful_payments,
            "reporting": reporting,
        },
        "categories": category_payloads,
    }
