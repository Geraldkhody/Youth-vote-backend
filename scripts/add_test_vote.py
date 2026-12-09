"""Manual testing helper: adds votes for a nominee WITHOUT paying, so test
nominees can be exercised without Hubtel.

Splits --quantity into several transactions (see SPLIT_LADDER below), each
built directly as a Transaction row (same fields create_pending_transaction
would set) and finished through the real record_successful_payment(), so
every Vote is created exactly the way a real paid vote would be. Never
inserts into votes directly.

Every transaction created by this script is marked as a test using fields
that already exist -- no new columns, no migrations:
  - reference:          "TEST" + 9 random chars (same alphabet/length as real)
  - hubtel_session_id:  "TEST-" + random hex
  - phone:              0000000000 (obviously fake)
  - channel:            "web" (an existing valid channel value)

On production (APP_ENV=production), adding test votes to a REAL (non-test)
category is refused unless --yes-production is passed. Test categories are
always allowed, on every environment.

Run from backend/, with .venv active:

    python scripts/add_test_vote.py --nominee-code VS95 --quantity 100
    python scripts/add_test_vote.py --nominee-code VS95 --quantity 100 --yes-production
"""

import argparse
import os
import secrets
import sys

# Running this file directly (not as a module) only puts scripts/ on
# sys.path, not the backend root -- add it so `from app import ...` below
# can find the app package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from app.extensions import db
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.models.voting_settings import get_settings
from app.services.audit import log_audit
from app.services.transactions import get_nominee_vote_total, record_successful_payment

# How a --quantity total is split into transaction sizes. Each entry is
# (max_total_inclusive, main_sizes, filler_sizes). The first row whose
# max_total_inclusive is >= the requested quantity is used. main_sizes are
# picked at random (secrets.choice) while they still fit in what's left;
# once none fit, filler_sizes finish the remainder exactly (largest filler
# that fits first, random choice among fillers that fit).
SPLIT_LADDER = [
    (4, [1], [1]),
    (9, [2], [1]),
    (19, [3, 5], [1, 2]),
    (49, [5, 10, 20], [1, 2, 3]),
    (199, [5, 10, 20, 50], [1, 2, 3]),
    (float("inf"), [10, 20, 30, 50], [1, 2, 3, 5]),
]

# Same alphabet/length convention as _generate_reference() in
# app/services/transactions.py, just prefixed "TEST" instead of "V" so a
# test transaction's reference is unmistakable at a glance.
REFERENCE_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
TEST_REFERENCE_LENGTH = 9

PROGRESS_EVERY = 50
PROGRESS_THRESHOLD = 30


def _plan_sizes(quantity):
    """Split `quantity` into a list of transaction sizes per SPLIT_LADDER.
    Raises ValueError if the plan's sum would not equal quantity exactly
    (should never happen, but we check rather than trust the algorithm)."""
    main_sizes, filler_sizes = next(
        (main, fillers) for ladder_max, main, fillers in SPLIT_LADDER if quantity <= ladder_max
    )

    remaining = quantity
    sizes = []

    while remaining > 0:
        fitting_main = [size for size in main_sizes if size <= remaining]
        if fitting_main:
            sizes.append(secrets.choice(fitting_main))
            remaining -= sizes[-1]
            continue

        fitting_fillers = [size for size in filler_sizes if size <= remaining]
        if not fitting_fillers:
            # Smallest filler is always 1, so this can only happen if
            # remaining is 0 (loop wouldn't be running) -- defensive only.
            raise ValueError(f"no filler size fits remaining={remaining}")
        largest_fitting = max(fitting_fillers)
        choices = [size for size in fitting_fillers if size == largest_fitting] or fitting_fillers
        sizes.append(secrets.choice(choices) if len(fitting_fillers) > 1 else largest_fitting)
        remaining -= sizes[-1]

    if sum(sizes) != quantity:
        raise ValueError(f"split plan sums to {sum(sizes)}, expected {quantity}")

    return sizes


def _format_plan(sizes):
    return f"plan: {' + '.join(str(size) for size in sizes)} = {sum(sizes)}"


def _random_test_reference():
    suffix = "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(TEST_REFERENCE_LENGTH))
    return f"TEST{suffix}"


def _random_test_session_id():
    return f"TEST-{secrets.token_hex(8)}"


def _create_test_transaction(nominee, quantity, unit_fee_pesewas):
    """Build a Transaction row directly (bypassing create_pending_transaction,
    which would refuse this for a closed voting window or an unallowlisted
    test-category phone) with a unique test reference/session id, then
    commit it as 'pending' -- exactly like a real transaction before
    payment, just clearly marked as a test."""
    transaction = Transaction(
        reference=_random_test_reference(),
        channel="web",
        hubtel_session_id=_random_test_session_id(),
        nominee_id=nominee.id,
        phone="0000000000",
        quantity=quantity,
        unit_fee_pesewas=unit_fee_pesewas,
        amount_pesewas=quantity * unit_fee_pesewas,
        status="pending",
    )
    db.session.add(transaction)
    db.session.commit()
    return transaction


def run(app, nominee_code, quantity, yes_production=False):
    """Does the actual work, against an already-built app. Returns True if
    it ran to completion, False if it refused or failed partway (matches
    main()'s exit-code-1 cases)."""
    with app.app_context():
        nominee = Nominee.query.filter_by(code=nominee_code, is_active=True).first()
        if nominee is None:
            print(f"No active nominee found with code {nominee_code!r}.")
            return False

        category = nominee.category
        is_production = app.config.get("APP_ENV") == "production"

        if is_production and not category.is_test:
            if not yes_production:
                print(f"Nominee: {nominee.full_name} ({nominee.code})")
                print(f"Category: {category.name} (real category, not a test category)")
                print(f"Quantity: {quantity}")
                print("This will add test votes to a REAL category on production. "
                      "Re-run with --yes-production to confirm.")
                return False
            print("PRODUCTION TEST VOTE")

        try:
            sizes = _plan_sizes(quantity)
        except ValueError as error:
            print(f"Error building split plan: {error}")
            return False

        print(_format_plan(sizes))

        settings = get_settings()
        unit_fee_pesewas = settings.vote_fee_pesewas

        created_transaction_ids = []
        votes_before = get_nominee_vote_total(nominee.id)

        for index, size in enumerate(sizes, start=1):
            try:
                transaction = _create_test_transaction(nominee, size, unit_fee_pesewas)
                transaction = record_successful_payment(
                    transaction.reference, paid_amount_pesewas=transaction.amount_pesewas,
                )
            except Exception as error:
                print(f"\nError while creating transaction {index}/{len(sizes)}: {error}")
                print(f"Votes created so far: {len(created_transaction_ids)} transaction(s), "
                      f"ids={created_transaction_ids}")
                return False

            if transaction.status != "success":
                print(f"\nTransaction {transaction.id} did not reach 'success' "
                      f"(status={transaction.status!r}, needs_review={transaction.needs_review}, "
                      f"review_reason={transaction.review_reason!r}).")
                print(f"Votes created so far: {len(created_transaction_ids)} transaction(s), "
                      f"ids={created_transaction_ids}")
                return False

            created_transaction_ids.append(transaction.id)

            if quantity > PROGRESS_THRESHOLD and index % PROGRESS_EVERY == 0:
                print(f"  ...{index}/{len(sizes)} transactions done")

        if is_production and not category.is_test:
            log_audit(
                "nominee.add_test_votes",
                "nominee",
                nominee.id,
                {
                    "quantity": quantity,
                    "transaction_count": len(created_transaction_ids),
                    "first_transaction_id": created_transaction_ids[0],
                    "last_transaction_id": created_transaction_ids[-1],
                },
            )
            db.session.commit()

        votes_after = get_nominee_vote_total(nominee.id)

        print(f"\nTransactions created: {len(created_transaction_ids)}")
        print(f"Nominee: {nominee.full_name} ({nominee.code})")
        print(f"Category: {category.name}")
        print(f"Total votes added: {votes_after - votes_before}")
        print(f"Nominee's new total votes: {votes_after}")
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nominee-code", required=True, help="Nominee.code, e.g. VS95")
    parser.add_argument("--quantity", required=True, type=int, help="Total votes to add")
    parser.add_argument(
        "--yes-production", action="store_true",
        help="Confirm adding test votes to a REAL category on production.",
    )
    args = parser.parse_args()

    if args.quantity < 1:
        print("Error: --quantity must be at least 1.")
        sys.exit(1)

    ok = run(create_app(), args.nominee_code, args.quantity, yes_production=args.yes_production)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
