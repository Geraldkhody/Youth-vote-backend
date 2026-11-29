"""Tests for the hidden TEST-category feature (see docs/TEST_CATEGORY.md):
hiding test categories/nominees from the public, the admin-side is_test
transition rules and audit rows, the admin transactions filter, and
real_vote_totals() excluding test votes.

The USSD hidden route itself is covered in tests/test_ussd.py, and the
create_pending_transaction defence-in-depth check in tests/test_transactions.py
(it needs the real database that file already sets up).
"""

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.tallies import real_vote_totals


def _add_transaction_for_category(category_id, nominee_code, quantity=1):
    """Directly inserts a nominee + a 'success' transaction for it,
    bypassing create_pending_transaction -- this file only needs a
    transaction to exist, not to exercise how it was created."""
    nominee = Nominee(
        category_id=category_id, code=nominee_code, full_name="Nominee",
        phone="233241234567", is_active=True,
    )
    db.session.add(nominee)
    db.session.flush()

    transaction = Transaction(
        reference=f"V{nominee_code}", channel="web", nominee_id=nominee.id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=100, amount_pesewas=100 * quantity, status="success",
    )
    db.session.add(transaction)
    db.session.commit()
    return nominee, transaction


# ---------------------------------------------------------------------
# Hiding test categories/nominees from the public
# ---------------------------------------------------------------------

def test_test_category_missing_from_public_categories_list(logged_in_client):
    logged_in_client.post("/api/categories", json={"name": "Real", "code_letter": "A"})
    logged_in_client.post("/api/categories", json={"name": "Hidden", "code_letter": "Z", "is_test": True})

    response = logged_in_client.get("/api/categories")

    assert response.status_code == 200
    assert [category["name"] for category in response.get_json()] == ["Real"]


def test_test_category_included_in_admin_categories_list(logged_in_client):
    logged_in_client.post("/api/categories", json={"name": "Hidden", "code_letter": "Z", "is_test": True})

    response = logged_in_client.get("/api/admin/categories")

    assert response.status_code == 200
    rows = response.get_json()
    assert rows[0]["name"] == "Hidden"
    assert rows[0]["is_test"] is True


def test_test_category_nominee_missing_from_public_nominees_list(app, logged_in_client):
    create_response = logged_in_client.post(
        "/api/categories", json={"name": "Hidden", "code_letter": "Z", "is_test": True},
    )
    category_id = create_response.get_json()["id"]

    with app.app_context():
        nominee = Nominee(
            category_id=category_id, code="Z10", full_name="Test Nominee",
            phone="233241234567", is_active=True,
        )
        db.session.add(nominee)
        db.session.commit()

    response = logged_in_client.get("/api/nominees")

    assert response.status_code == 200
    assert response.get_json() == []


def test_nomination_submit_refuses_test_category(logged_in_client, client):
    create_response = logged_in_client.post(
        "/api/categories", json={"name": "Hidden", "code_letter": "Z", "is_test": True},
    )
    category_id = create_response.get_json()["id"]

    response = client.post("/api/nominations", json={
        "category_id": category_id,
        "nominee_name": "Someone",
        "nominee_phone": "0241234567",
        "nominator_name": "Nominator",
        "nominator_phone": "0551234567",
    })

    assert response.status_code == 400
    assert "category" in response.get_json()["error"]


# ---------------------------------------------------------------------
# Admin is_test transition rules + audit rows
# ---------------------------------------------------------------------

def test_marking_category_with_transactions_as_test_needs_confirmation(app, logged_in_client):
    create_response = logged_in_client.post("/api/categories", json={"name": "Has Txns", "code_letter": "Y"})
    category_id = create_response.get_json()["id"]

    with app.app_context():
        _add_transaction_for_category(category_id, "Y10")

    refused = logged_in_client.patch(f"/api/categories/{category_id}", json={"is_test": True})
    assert refused.status_code == 400
    assert "confirm_exclude_votes" in refused.get_json()["error"]

    allowed = logged_in_client.patch(
        f"/api/categories/{category_id}", json={"is_test": True, "confirm_exclude_votes": True},
    )
    assert allowed.status_code == 200
    assert allowed.get_json()["is_test"] is True


def test_marking_category_without_transactions_as_test_needs_no_confirmation(logged_in_client):
    create_response = logged_in_client.post("/api/categories", json={"name": "Fresh", "code_letter": "X"})
    category_id = create_response.get_json()["id"]

    response = logged_in_client.patch(f"/api/categories/{category_id}", json={"is_test": True})

    assert response.status_code == 200
    assert response.get_json()["is_test"] is True


def test_turning_test_category_back_to_real_refused_once_it_has_transactions(app, logged_in_client):
    create_response = logged_in_client.post(
        "/api/categories", json={"name": "Was Test", "code_letter": "W", "is_test": True},
    )
    category_id = create_response.get_json()["id"]

    with app.app_context():
        _add_transaction_for_category(category_id, "W10")

    response = logged_in_client.patch(f"/api/categories/{category_id}", json={"is_test": False})

    assert response.status_code == 400
    assert "cannot" in response.get_json()["error"].lower()

    # Still a test category -- the refused request changed nothing.
    with app.app_context():
        assert Category.query.get(category_id).is_test is True


def test_turning_test_category_back_to_real_allowed_without_transactions(logged_in_client):
    create_response = logged_in_client.post(
        "/api/categories", json={"name": "Never Used", "code_letter": "V", "is_test": True},
    )
    category_id = create_response.get_json()["id"]

    response = logged_in_client.patch(f"/api/categories/{category_id}", json={"is_test": False})

    assert response.status_code == 200
    assert response.get_json()["is_test"] is False


def test_is_test_change_writes_audit_row(app, logged_in_client):
    create_response = logged_in_client.post("/api/categories", json={"name": "Plain", "code_letter": "U"})
    category_id = create_response.get_json()["id"]

    logged_in_client.patch(f"/api/categories/{category_id}", json={"is_test": True})

    with app.app_context():
        row = AuditLog.query.filter_by(action="category.update", entity_id=category_id).first()
        assert row is not None
        assert row.details["is_test"] == {"before": False, "after": True}


# ---------------------------------------------------------------------
# Admin transactions: is_test field + ?test= filter
# ---------------------------------------------------------------------

def test_admin_transactions_include_is_test_and_support_filter(app, logged_in_client):
    real_response = logged_in_client.post("/api/categories", json={"name": "Real", "code_letter": "R"})
    real_category_id = real_response.get_json()["id"]
    test_response = logged_in_client.post(
        "/api/categories", json={"name": "Hidden", "code_letter": "T", "is_test": True},
    )
    test_category_id = test_response.get_json()["id"]

    with app.app_context():
        _add_transaction_for_category(real_category_id, "R10")
        _add_transaction_for_category(test_category_id, "T10")

    all_rows = logged_in_client.get("/api/admin/transactions").get_json()
    assert len(all_rows) == 2
    assert {row["is_test"] for row in all_rows} == {True, False}

    only_rows = logged_in_client.get("/api/admin/transactions?test=only").get_json()
    assert len(only_rows) == 1
    assert only_rows[0]["is_test"] is True

    exclude_rows = logged_in_client.get("/api/admin/transactions?test=exclude").get_json()
    assert len(exclude_rows) == 1
    assert exclude_rows[0]["is_test"] is False


# ---------------------------------------------------------------------
# real_vote_totals
# ---------------------------------------------------------------------

def test_real_vote_totals_excludes_test_category_even_large(app, logged_in_client):
    real_response = logged_in_client.post("/api/categories", json={"name": "Real", "code_letter": "R"})
    real_category_id = real_response.get_json()["id"]
    test_response = logged_in_client.post(
        "/api/categories", json={"name": "Hidden", "code_letter": "T", "is_test": True},
    )
    test_category_id = test_response.get_json()["id"]

    with app.app_context():
        real_nominee, real_tx = _add_transaction_for_category(real_category_id, "R10", quantity=5)
        test_nominee, test_tx = _add_transaction_for_category(test_category_id, "T10", quantity=1_000_000)

        db.session.add_all([
            Vote(transaction_id=real_tx.id, nominee_id=real_nominee.id, quantity=5),
            Vote(transaction_id=test_tx.id, nominee_id=test_nominee.id, quantity=1_000_000),
        ])
        db.session.commit()

        totals = real_vote_totals()

        assert totals == {real_nominee.id: 5}
