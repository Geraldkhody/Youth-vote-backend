"""Manual testing helper: deletes the test votes/transactions created by
scripts/add_test_vote.py.

Dry run by default: selects and prints what WOULD be removed, but makes no
database write at all. Pass --yes to actually delete.

Only ever matches rows BOTH of whose test markers are present --
reference starting with "TEST" AND hubtel_session_id starting with
"TEST-" -- so a real Hubtel transaction can never be selected; its
reference never starts with "TEST" and (being real) it always has a real
hubtel_session_id.

Run from backend/, with .venv active:

    python scripts/remove_test_votes.py
    python scripts/remove_test_votes.py --nominee-code VS95
    python scripts/remove_test_votes.py --nominee-code VS95 --count 25
    (add --yes to any of the above to really delete)
"""

import argparse
import os
import sys

# Running this file directly (not as a module) only puts scripts/ on
# sys.path, not the backend root -- add it so `from app import ...` below
# can find the app package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.exc import SQLAlchemyError

from app import create_app
from app.extensions import db
from app.models.nominee import Nominee
from app.models.rankings_cache import RankingsCache
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.audit import log_audit
from app.services.transactions import get_nominee_vote_total

# Both conditions are required for a transaction to count as a test one --
# see the module docstring for why.
TEST_REFERENCE_PREFIX = "TEST"
TEST_SESSION_PREFIX = "TEST-"


def _test_transaction_query(nominee_code=None):
    """Transactions matching BOTH test markers, newest first. Optionally
    narrowed to one nominee's code."""
    query = (
        Transaction.query
        .filter(Transaction.reference.like(f"{TEST_REFERENCE_PREFIX}%"))
        .filter(Transaction.hubtel_session_id.like(f"{TEST_SESSION_PREFIX}%"))
        .order_by(Transaction.id.desc())
    )
    if nominee_code is not None:
        query = query.join(Nominee).filter(Nominee.code == nominee_code)
    return query


def _select_up_to_count(candidates, count):
    """Walk `candidates` (newest first) and take each one whose quantity
    still fits in the votes left to remove, skipping any that's too large.
    Returns the selected transactions in the same (newest-first) order."""
    remaining = count
    selected = []
    for transaction in candidates:
        if transaction.quantity <= remaining:
            selected.append(transaction)
            remaining -= transaction.quantity
    return selected


def _print_table(transactions):
    print(f"{'id':>6}  {'reference':<14} {'code':<8} {'category':<30} {'quantity':>8}  created_at")
    total_votes = 0
    for transaction in transactions:
        nominee = transaction.nominee
        category_name = nominee.category.name if nominee else ""
        print(
            f"{transaction.id:>6}  {transaction.reference:<14} "
            f"{nominee.code if nominee else '':<8} {category_name:<30} "
            f"{transaction.quantity:>8}  {transaction.created_at}"
        )
        total_votes += transaction.quantity
    print(f"\nTotal: {len(transactions)} transaction(s), {total_votes} vote(s)")
    return total_votes


def _delete_transactions(transactions, audit_action, audit_entity_id, audit_details):
    """Delete the Vote then Transaction row for each, and write the audit
    row, all in ONE DB transaction -- so the audit row exists if and only
    if the deletion actually happened. Rolls back and re-raises on any
    failure, so the caller decides what to print.

    Reads everything it needs off `transactions` BEFORE deleting, since
    SQLAlchemy expires those ORM objects once the delete is flushed --
    touching an attribute on one afterwards would raise ObjectDeletedError."""
    transaction_ids = [t.id for t in transactions]
    try:
        Vote.query.filter(Vote.transaction_id.in_(transaction_ids)).delete(synchronize_session=False)
        Transaction.query.filter(Transaction.id.in_(transaction_ids)).delete(synchronize_session=False)
        log_audit(audit_action, "nominee", audit_entity_id, audit_details)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise


def _clear_rankings_cache():
    """Delete the rankings_cache row(s) so the next public request
    recomputes immediately, instead of serving a stale cached payload for
    up to RANKINGS_CACHE_SECONDS. Called AFTER the vote/transaction
    deletion is already committed -- a failure here must never undo that
    deletion, so the caller only warns, it never rolls anything back."""
    try:
        RankingsCache.query.delete(synchronize_session=False)
        db.session.commit()
        return True
    except SQLAlchemyError:
        db.session.rollback()
        return False


def run(app, nominee_code=None, count=None, yes=False):
    """Does the actual work, against an already-built app. Returns True if
    it ran to completion (including "nothing to do" and dry runs), False
    if it hit a real failure."""
    with app.app_context():
        candidates = _test_transaction_query(nominee_code).all()

        if not candidates:
            if nominee_code is not None:
                print(f"No fake votes left for {nominee_code}")
            else:
                print("No test votes found.")
            return True

        if count is not None:
            smallest_quantity = min(t.quantity for t in candidates)
            selected = _select_up_to_count(candidates, count)
            removing = sum(t.quantity for t in selected)

            if removing == 0:
                print(
                    f"Asked {count}, but the smallest test transaction has "
                    f"{smallest_quantity} votes. Nothing removed."
                )
                return True
            elif removing == count:
                breakdown = " + ".join(str(t.quantity) for t in selected)
                print(f"Asked {count}, removing {removing} ({breakdown})")
            else:
                print(
                    f"Asked {count}, removing {removing}, {count - removing} left over "
                    f"because transactions cannot be split"
                )
        else:
            selected = candidates

        print()
        total_votes = _print_table(selected)

        if not yes:
            print("\nDRY RUN, nothing deleted. Re-run with --yes to delete.")
            return True

        is_production = app.config.get("APP_ENV") == "production"
        if is_production:
            typed = input("Type DELETE to confirm removing these test votes on production: ")
            if typed != "DELETE":
                print("Confirmation text did not match. Nothing deleted.")
                return False

        # Read everything the audit row needs off `selected` now, before
        # deleting -- see _delete_transactions for why.
        filter_description = (
            f"nominee_code={nominee_code!r}, count={count}" if nominee_code is not None
            else f"all test votes, count={count}"
        )
        audit_entity_id = selected[0].nominee_id if nominee_code is not None else 0
        audit_details = {
            "transactions_removed": len(selected),
            "votes_removed": total_votes,
            "filter": filter_description,
        }

        try:
            _delete_transactions(selected, "transactions.remove_test_votes", audit_entity_id, audit_details)
        except SQLAlchemyError as error:
            message = str(error).lower()
            if "trigger" in message or "signal" in message:
                print("Deletes are blocked by the protection triggers. Remove test votes BEFORE enabling them.")
            else:
                print(f"Error while deleting: {error}")
            return False

        print(f"\nDeleted {len(selected)} transaction(s), {total_votes} vote(s).")

        if _clear_rankings_cache():
            print("Rankings cache cleared.")
        else:
            print(
                "Warning: could not clear the rankings cache. Public rankings will "
                "refresh by themselves within RANKINGS_CACHE_SECONDS."
            )

        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nominee-code", default=None, help="Only this nominee's test votes.")
    parser.add_argument("--count", type=int, default=None, help="At most this many votes (requires --nominee-code).")
    parser.add_argument("--yes", action="store_true", help="Actually delete (default is a dry run).")
    args = parser.parse_args()

    if args.count is not None and args.nominee_code is None:
        print("Error: --count requires --nominee-code.")
        sys.exit(1)

    if args.count is not None and args.count < 1:
        print("Error: --count must be at least 1.")
        sys.exit(1)

    ok = run(create_app(), nominee_code=args.nominee_code, count=args.count, yes=args.yes)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
