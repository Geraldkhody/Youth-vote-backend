"""Admin tallies: the full, live, never-cached picture behind the public
rankings -- real vote counts, payment counts and money, plus an integrity
check that the votes/transactions tables agree with each other.
"""

from collections import defaultdict

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.pricing import format_cedis
from app.services.tallies import real_vote_totals, vote_totals_including_test


def _rank_nominees(nominees, vote_totals, successful_payments_by_nominee):
    """Same standard competition ranking as the public rankings, but over
    every nominee in the category, active or not, and carrying each
    nominee's own vote/payment numbers along with its rank.

    Also carries "percent": this nominee's share of the category's total
    votes (every nominee in this list, active or not), to one decimal
    place -- admin-only, so unlike the public "percent" it isn't rounded
    to a whole number. 0.0 for every nominee when the category has no votes.
    """
    ordered = sorted(
        nominees,
        key=lambda nominee: (-vote_totals.get(nominee.id, 0), nominee.full_name.lower(), nominee.id),
    )

    votes_in_order = [vote_totals.get(nominee.id, 0) for nominee in ordered]
    category_total_votes = sum(votes_in_order)

    ranked = []
    rank = 0
    previous_votes = None
    for position, nominee in enumerate(ordered, start=1):
        votes = votes_in_order[position - 1]
        if votes != previous_votes:
            rank = position
        previous_votes = votes
        percent = round(votes * 100 / category_total_votes, 1) if category_total_votes else 0.0
        ranked.append({
            "rank": rank,
            "code": nominee.code,
            "full_name": nominee.full_name,
            "is_active": nominee.is_active,
            "votes": votes,
            "percent": percent,
            "successful_payments": successful_payments_by_nominee.get(nominee.id, 0),
        })

    return ranked


def compute_admin_tallies(include_test=False):
    """Build the admin tallies payload: every category (filtered to
    non-test unless include_test), each with its nominees, vote/payment
    counts, and a totals block, plus a data-integrity block."""
    categories_query = Category.query
    if not include_test:
        categories_query = categories_query.filter_by(is_test=False)
    categories = categories_query.order_by(Category.name).all()
    category_ids = [category.id for category in categories]

    nominees_by_category = defaultdict(list)
    if category_ids:
        for nominee in Nominee.query.filter(Nominee.category_id.in_(category_ids)).all():
            nominees_by_category[nominee.category_id].append(nominee)

    vote_totals = vote_totals_including_test() if include_test else real_vote_totals()

    # Successful-payment count and amount per nominee, in one query each --
    # not one query per nominee.
    success_rows = (
        db.session.query(
            Transaction.nominee_id,
            db.func.count(Transaction.id),
            db.func.sum(Transaction.amount_pesewas),
        )
        .filter(Transaction.status == "success")
        .group_by(Transaction.nominee_id)
        .all()
    )
    successful_payments_by_nominee = {row[0]: int(row[1]) for row in success_rows}
    success_amount_by_nominee = {row[0]: int(row[2]) for row in success_rows}

    category_payloads = []
    totals_votes = 0
    totals_successful_payments = 0
    totals_amount_pesewas = 0

    for category in categories:
        nominees = nominees_by_category.get(category.id, [])
        nominee_payloads = _rank_nominees(nominees, vote_totals, successful_payments_by_nominee)

        category_total_votes = sum(payload["votes"] for payload in nominee_payloads)
        category_successful_payments = sum(payload["successful_payments"] for payload in nominee_payloads)
        category_amount_pesewas = sum(success_amount_by_nominee.get(nominee.id, 0) for nominee in nominees)

        category_payloads.append({
            "id": category.id,
            "name": category.name,
            "is_test": category.is_test,
            "is_active": category.is_active,
            "total_votes": category_total_votes,
            "successful_payments": category_successful_payments,
            "vote_amount_cedis": format_cedis(category_amount_pesewas),
            "nominees": nominee_payloads,
        })

        totals_votes += category_total_votes
        totals_successful_payments += category_successful_payments
        totals_amount_pesewas += category_amount_pesewas

    unconfirmed_query = Transaction.query.filter(
        db.or_(Transaction.status == "pending", Transaction.needs_review.is_(True)),
    )
    if not include_test:
        unconfirmed_query = unconfirmed_query.join(
            Nominee, Transaction.nominee_id == Nominee.id,
        ).join(Category, Nominee.category_id == Category.id).filter(Category.is_test.is_(False))
    unconfirmed_transactions = unconfirmed_query.all()
    unconfirmed_count = len(unconfirmed_transactions)
    unconfirmed_amount_pesewas = sum(transaction.amount_pesewas for transaction in unconfirmed_transactions)

    return {
        "categories": category_payloads,
        "totals": {
            "total_votes": totals_votes,
            "successful_payments": totals_successful_payments,
            "vote_amount_cedis": format_cedis(totals_amount_pesewas),
            "unconfirmed": {
                "count": unconfirmed_count,
                "amount_cedis": format_cedis(unconfirmed_amount_pesewas),
            },
        },
        "integrity": compute_integrity(),
    }


def compute_integrity():
    """Cross-check votes against transactions, across the whole database
    (test categories included -- this is a data-correctness check, not a
    public or test-filtered number)."""
    success_without_vote = (
        Transaction.query.filter(Transaction.status == "success")
        .filter(~Transaction.id.in_(db.session.query(Vote.transaction_id)))
        .count()
    )

    votes_without_success = (
        db.session.query(Vote)
        .join(Transaction, Vote.transaction_id == Transaction.id)
        .filter(Transaction.status != "success")
        .count()
    )

    mismatched = (
        db.session.query(Vote)
        .join(Transaction, Vote.transaction_id == Transaction.id)
        .filter(Transaction.amount_pesewas != Vote.quantity * Transaction.unit_fee_pesewas)
        .count()
    )

    return {
        "success_transactions_without_vote": success_without_vote,
        "votes_without_success_transaction": votes_without_success,
        "amount_mismatch_count": mismatched,
        "integrity_ok": success_without_vote == 0 and votes_without_success == 0 and mismatched == 0,
    }
