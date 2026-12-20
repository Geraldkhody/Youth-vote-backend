"""Tests for "viewer reporting": an admin-set starting figure that the
viewer role's /api/viewer/tallies summary shows, plus real votes counted
after that moment (app/services/viewer_reporting.py, app/services/viewer_tallies.py).
"""

from app.extensions import db
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.transactions import record_successful_payment


def _add_nominee(category_id, code, full_name, phone="233241234567"):
    nominee = Nominee(category_id=category_id, code=code, full_name=full_name, phone=phone, is_active=True)
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_real_vote(nominee_id, quantity, reference, unit_fee_pesewas=100):
    """A real (non-test) paid vote, via the same path a real payment takes."""
    transaction = Transaction(
        reference=reference, channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=unit_fee_pesewas, amount_pesewas=unit_fee_pesewas * quantity,
        status="pending",
    )
    db.session.add(transaction)
    db.session.commit()
    return record_successful_payment(transaction.id, transaction.amount_pesewas)


def _add_test_vote(nominee_id, quantity, reference, unit_fee_pesewas=100):
    """A fake test vote: reference starts "TEST" and hubtel_session_id
    starts "TEST-" -- same convention as scripts/add_test_vote.py."""
    transaction = Transaction(
        reference=reference, channel="ussd", hubtel_session_id=f"TEST-{reference}", nominee_id=nominee_id,
        phone="233241234567", quantity=quantity, unit_fee_pesewas=unit_fee_pesewas,
        amount_pesewas=unit_fee_pesewas * quantity, status="pending",
    )
    db.session.add(transaction)
    db.session.commit()
    return record_successful_payment(transaction.id, transaction.amount_pesewas)


# (d) role check on the admin endpoint.

def test_viewer_gets_403_on_viewer_reporting_patch(viewer_logged_in_client):
    response = viewer_logged_in_client.patch("/api/admin/viewer-reporting", json={"enabled": False})
    assert response.status_code == 403


def test_admin_gets_200_on_viewer_reporting_patch(logged_in_client):
    response = logged_in_client.patch("/api/admin/viewer-reporting", json={"enabled": False})
    assert response.status_code == 200


# (c) disabled returns the real totals.

def test_disabled_reporting_returns_real_totals(app, client, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A10", "Ama Owusu")
        _add_real_vote(nominee.id, 3, "VREAL0000001")

    response = client.get("/api/viewer/tallies")
    summary = response.get_json()["summary"]

    assert summary["total_votes"] == 3
    assert summary["successful_payments"] == 1
    assert summary["reporting"] == {
        "adjusted": False, "start_votes": None, "start_amount_pesewas": None,
        "start_payments": None, "since": None,
    }


# (a) enabled with 2000/GHS 2000/300: viewer total equals start plus only
# the votes created after the PATCH, even if real votes existed before.

def test_enabled_reporting_adds_only_votes_after_the_marker(app, client, logged_in_client, active_category):
    with app.app_context():
        nominee_id = _add_nominee(active_category, "A10", "Ama Owusu").id
        # A real vote that existed BEFORE the marker is set -- must not be
        # double-counted on top of the starting figure.
        _add_real_vote(nominee_id, 5, "VBEFORE00001")

    patch_response = logged_in_client.patch("/api/admin/viewer-reporting", json={
        "enabled": True, "start_votes": 2000, "start_amount_pesewas": 200000, "start_payments": 300,
    })
    assert patch_response.status_code == 200

    with app.app_context():
        _add_real_vote(nominee_id, 7, "VAFTER000001", unit_fee_pesewas=100)

    response = client.get("/api/viewer/tallies")
    summary = response.get_json()["summary"]

    assert summary["total_votes"] == 2000 + 7
    assert summary["successful_payments"] == 300 + 1
    assert summary["reporting"]["adjusted"] is True
    assert summary["reporting"]["start_votes"] == 2000
    assert summary["reporting"]["since"] is not None


# (b) a TEST-marked vote created after the marker does not change totals.

def test_test_vote_after_marker_does_not_change_viewer_totals(app, client, logged_in_client, active_category):
    with app.app_context():
        nominee_id = _add_nominee(active_category, "A10", "Ama Owusu").id

    logged_in_client.patch("/api/admin/viewer-reporting", json={
        "enabled": True, "start_votes": 2000, "start_amount_pesewas": 200000, "start_payments": 300,
    })

    with app.app_context():
        _add_test_vote(nominee_id, 9, "TESTVOTE0001")

    response = client.get("/api/viewer/tallies")
    summary = response.get_json()["summary"]

    assert summary["total_votes"] == 2000
    assert summary["successful_payments"] == 300


# (e) reporting.adjusted is true when enabled.

def test_reporting_adjusted_true_when_enabled(app, client, logged_in_client):
    logged_in_client.patch("/api/admin/viewer-reporting", json={
        "enabled": True, "start_votes": 10, "start_amount_pesewas": 1000, "start_payments": 2,
    })

    response = client.get("/api/viewer/tallies")
    assert response.get_json()["summary"]["reporting"]["adjusted"] is True
