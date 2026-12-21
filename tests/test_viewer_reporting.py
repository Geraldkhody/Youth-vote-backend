"""Tests for "viewer reporting": an admin-set amount to SUBTRACT from the
real totals shown to the viewer role's /api/viewer/tallies, with the
table's vote counts scaled to match (app/services/viewer_reporting.py,
app/services/viewer_tallies.py).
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


# (e) role check on the admin endpoint.

def test_viewer_gets_403_on_viewer_reporting_patch(viewer_logged_in_client):
    response = viewer_logged_in_client.patch("/api/admin/viewer-reporting", json={"enabled": False})
    assert response.status_code == 403


def test_admin_gets_200_on_viewer_reporting_patch(logged_in_client):
    response = logged_in_client.patch("/api/admin/viewer-reporting", json={"enabled": False})
    assert response.status_code == 200


# (c) disabled returns the real totals and no "votes" key anywhere.

def test_disabled_reporting_returns_real_totals_and_no_votes_key(app, client, logged_in_client, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A10", "Ama Owusu")
        _add_real_vote(nominee.id, 3, "VREAL0000001")

    response = client.get("/api/viewer/tallies")
    body = response.get_json()
    summary = body["summary"]

    assert summary["total_votes"] == 3
    assert summary["successful_payments"] == 1
    assert summary["reporting"] == {"adjusted": False}

    for category in body["categories"]:
        for nominee_payload in category["nominees"]:
            assert "votes" not in nominee_payload


# (a) + (b) 100 real votes, subtract 30: summary shows 70/7000, real
# payments unchanged (subtract_payments defaults to 0), and the table's
# shown votes sum to exactly 70 with each percent equal to the real one.

def test_enabled_reporting_subtracts_and_scales_table(app, client, logged_in_client, active_category):
    with app.app_context():
        n1 = _add_nominee(active_category, "A10", "Ama Owusu").id
        n2 = _add_nominee(active_category, "A11", "Kojo Mensah").id
        _add_real_vote(n1, 60, "VREAL0000002")
        _add_real_vote(n2, 40, "VREAL0000003")

    patch_response = logged_in_client.patch(
        "/api/admin/viewer-reporting", json={"enabled": True, "subtract_votes": 30},
    )
    assert patch_response.status_code == 200
    assert patch_response.get_json() == {
        "enabled": True, "subtract_votes": 30, "subtract_payments": 0,
        "since": patch_response.get_json()["since"],
    }

    response = client.get("/api/viewer/tallies")
    body = response.get_json()
    summary = body["summary"]

    assert summary["total_votes"] == 70
    assert summary["total_amount_pesewas"] == 7000
    assert summary["successful_payments"] == 2  # real payments, subtract_payments defaulted to 0
    assert summary["reporting"] == {"adjusted": True}

    shown_sum = 0
    for category in body["categories"]:
        for nominee_payload in category["nominees"]:
            assert "votes" in nominee_payload
            shown_sum += nominee_payload["votes"]
            # real share was 60/100 and 40/100 -- percent is always real.
            if nominee_payload["code"] == "A10":
                assert nominee_payload["percent"] == 60.0
            if nominee_payload["code"] == "A11":
                assert nominee_payload["percent"] == 40.0

    assert shown_sum == 70

    # The real totals/counts/subtracted amounts are never sent to a viewer.
    assert summary["total_votes"] != 100  # real total (60 + 40) never shown
    assert "subtract_votes" not in summary and "subtract_payments" not in summary
    for category in body["categories"]:
        for nominee_payload in category["nominees"]:
            assert nominee_payload.get("votes") not in (60, 40)  # real per-nominee counts


# (d) floors at 0, and a TEST-marked vote after enabling changes nothing.

def test_subtract_floors_at_zero_and_ignores_test_votes(app, client, logged_in_client, active_category):
    with app.app_context():
        nominee_id = _add_nominee(active_category, "A10", "Ama Owusu").id
        _add_real_vote(nominee_id, 5, "VREAL0000004")

    logged_in_client.patch("/api/admin/viewer-reporting", json={"enabled": True, "subtract_votes": 30})

    with app.app_context():
        _add_test_vote(nominee_id, 9, "TESTVOTE0001")

    response = client.get("/api/viewer/tallies")
    summary = response.get_json()["summary"]

    assert summary["total_votes"] == 0
    assert summary["total_amount_pesewas"] == 0
    assert summary["successful_payments"] == 1  # the test vote's payment is excluded too
