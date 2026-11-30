"""Tests for the admin tallies endpoint and its integrity checks
(app/services/admin_tallies.py, app/routes/tallies_admin.py)."""

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote


def _add_nominee(category_id, code, full_name, is_active=True):
    nominee = Nominee(
        category_id=category_id, code=code, full_name=full_name, phone="233241234567", is_active=is_active,
    )
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_transaction(nominee_id, quantity, status="success", unit_fee_pesewas=100, needs_review=False):
    reference = f"V{nominee_id}-{db.session.query(Transaction).count()}"
    transaction = Transaction(
        reference=reference, channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=unit_fee_pesewas, amount_pesewas=unit_fee_pesewas * quantity,
        status=status, needs_review=needs_review,
    )
    db.session.add(transaction)
    db.session.commit()
    return transaction


def _add_vote(transaction_id, nominee_id, quantity):
    vote = Vote(transaction_id=transaction_id, nominee_id=nominee_id, quantity=quantity)
    db.session.add(vote)
    db.session.commit()
    return vote


def _add_success_vote(nominee_id, quantity, unit_fee_pesewas=100):
    transaction = _add_transaction(nominee_id, quantity, status="success", unit_fee_pesewas=unit_fee_pesewas)
    return _add_vote(transaction.id, nominee_id, quantity)


def test_tallies_requires_login(client):
    assert client.get("/api/admin/tallies").status_code == 401


def test_tallies_correct_against_hand_computed_numbers(app, logged_in_client, active_category):
    with app.app_context():
        leader = _add_nominee(active_category, "A01", "Leader")
        other = _add_nominee(active_category, "A02", "Other")
        _add_success_vote(leader.id, 3)  # GH¢3.00
        _add_success_vote(other.id, 2)  # GH¢2.00
        _add_transaction(other.id, 10, status="pending")  # unconfirmed

    response = logged_in_client.get("/api/admin/tallies")
    assert response.status_code == 200
    body = response.get_json()

    category = body["categories"][0]
    assert category["total_votes"] == 5
    assert category["successful_payments"] == 2
    assert category["vote_amount_cedis"] == "GH₵5.00"

    nominees = {n["full_name"]: n for n in category["nominees"]}
    assert nominees["Leader"]["votes"] == 3
    assert nominees["Leader"]["rank"] == 1
    assert nominees["Other"]["votes"] == 2
    assert nominees["Other"]["rank"] == 2

    totals = body["totals"]
    assert totals["total_votes"] == 5
    assert totals["successful_payments"] == 2
    assert totals["vote_amount_cedis"] == "GH₵5.00"
    assert totals["unconfirmed"]["count"] == 1
    assert totals["unconfirmed"]["amount_cedis"] == "GH₵10.00"

    assert body["integrity"]["integrity_ok"] is True


def test_test_category_excluded_by_default_and_included_with_flag(app, logged_in_client, active_category):
    with app.app_context():
        test_category = Category(name="Hidden", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()
        ghost = _add_nominee(test_category.id, "Z01", "Ghost")
        _add_success_vote(ghost.id, 7)

    default_response = logged_in_client.get("/api/admin/tallies")
    names = [c["name"] for c in default_response.get_json()["categories"]]
    assert "Hidden" not in names

    flagged_response = logged_in_client.get("/api/admin/tallies?include_test=1")
    flagged = {c["name"]: c for c in flagged_response.get_json()["categories"]}
    assert flagged["Hidden"]["is_test"] is True
    assert flagged["Hidden"]["total_votes"] == 7


def test_deactivated_nominee_shown_inactive_with_votes(app, logged_in_client, active_category):
    with app.app_context():
        gone = _add_nominee(active_category, "A01", "Gone", is_active=False)
        _add_success_vote(gone.id, 4)

    response = logged_in_client.get("/api/admin/tallies")
    nominee = response.get_json()["categories"][0]["nominees"][0]
    assert nominee["full_name"] == "Gone"
    assert nominee["is_active"] is False
    assert nominee["votes"] == 4


def test_tallies_are_not_cached(app, logged_in_client, active_category):
    with app.app_context():
        nominee_id = _add_nominee(active_category, "A01", "Solo").id

    first = logged_in_client.get("/api/admin/tallies").get_json()
    assert first["totals"]["total_votes"] == 0

    with app.app_context():
        _add_success_vote(nominee_id, 9)

    second = logged_in_client.get("/api/admin/tallies").get_json()
    assert second["totals"]["total_votes"] == 9


def test_integrity_ok_on_clean_data(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Clean")
        _add_success_vote(nominee.id, 2)

    response = logged_in_client.get("/api/admin/tallies")
    assert response.get_json()["integrity"] == {
        "success_transactions_without_vote": 0,
        "votes_without_success_transaction": 0,
        "amount_mismatch_count": 0,
        "integrity_ok": True,
    }


def test_integrity_flags_success_transaction_without_vote(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Orphan Payment")
        _add_transaction(nominee.id, 3, status="success")  # success, no Vote row

    response = logged_in_client.get("/api/admin/tallies")
    integrity = response.get_json()["integrity"]
    assert integrity["success_transactions_without_vote"] == 1
    assert integrity["integrity_ok"] is False


def test_integrity_flags_vote_linked_to_non_success_transaction(app, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Orphan Vote")
        transaction = _add_transaction(nominee.id, 3, status="success")
        _add_vote(transaction.id, nominee.id, 3)
        # Flip the transaction to a non-success status directly, bypassing
        # record_successful_payment() -- simulating corrupted data for the
        # integrity check to catch.
        transaction.status = "failed"
        db.session.commit()

    response = logged_in_client.get("/api/admin/tallies")
    integrity = response.get_json()["integrity"]
    assert integrity["votes_without_success_transaction"] == 1
    assert integrity["integrity_ok"] is False
