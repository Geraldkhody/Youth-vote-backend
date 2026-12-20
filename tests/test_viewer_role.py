"""Tests for the read-only viewer role (app/auth_utils.py's
viewer_or_admin_required, app/routes/viewer.py, app/services/viewer_tallies.py).
"""

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote

# Every key that must never appear inside a /api/viewer/tallies category's
# nominee or category payload -- a viewer never sees a vote count.
FORBIDDEN_TALLY_KEYS = {"votes", "vote_count", "count", "total_votes"}


def _add_nominee(category_id, code, full_name, phone="233241234567", is_active=True):
    nominee = Nominee(category_id=category_id, code=code, full_name=full_name, phone=phone, is_active=is_active)
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_transaction(nominee_id, quantity, reference, hubtel_session_id=None, status="success", unit_fee_pesewas=100):
    transaction = Transaction(
        reference=reference, channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=unit_fee_pesewas, amount_pesewas=unit_fee_pesewas * quantity,
        status=status, hubtel_session_id=hubtel_session_id,
    )
    db.session.add(transaction)
    db.session.commit()
    return transaction


def _add_vote(transaction_id, nominee_id, quantity):
    vote = Vote(transaction_id=transaction_id, nominee_id=nominee_id, quantity=quantity)
    db.session.add(vote)
    db.session.commit()
    return vote


def _add_real_paid_vote(nominee_id, quantity, reference, unit_fee_pesewas=100):
    transaction = _add_transaction(nominee_id, quantity, reference, unit_fee_pesewas=unit_fee_pesewas)
    return _add_vote(transaction.id, nominee_id, quantity)


# (a) a viewer gets 403 on a sample of admin routes.

def test_viewer_gets_403_on_admin_transactions(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/admin/transactions").status_code == 403


def test_viewer_gets_403_on_admin_voting_settings(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/admin/voting-settings").status_code == 403


def test_viewer_gets_403_on_admin_ranking_settings(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/admin/ranking-settings").status_code == 403


def test_viewer_gets_403_on_admin_tallies(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/admin/tallies").status_code == 403


# (b) the same viewer gets 200 on each /api/viewer route.

def test_viewer_gets_200_on_viewer_nominations(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/viewer/nominations").status_code == 200


def test_viewer_gets_200_on_viewer_nominees(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/viewer/nominees").status_code == 200


def test_viewer_gets_200_on_viewer_categories(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/viewer/categories").status_code == 200


def test_viewer_gets_200_on_viewer_tallies(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/viewer/tallies").status_code == 200


# (c) /api/viewer/tallies has no forbidden count keys, and percents add up
# as expected, excluding a test-marked (fake) transaction.

def test_viewer_tallies_has_no_forbidden_keys_and_correct_percents(app, viewer_logged_in_client, active_category):
    with app.app_context():
        leader = _add_nominee(active_category, "A01", "Leader")
        other = _add_nominee(active_category, "A02", "Other")
        _add_real_paid_vote(leader.id, 3, "VLEADER01")  # 3 real paid votes
        _add_real_paid_vote(other.id, 1, "VOTHER01")  # 1 real paid vote

        # A fake test vote (scripts/add_test_vote.py convention) -- must
        # NOT move totals or percents at all.
        _add_real_paid_vote(leader.id, 100, "TESTFAKE1", unit_fee_pesewas=100)
        fake = Transaction.query.filter_by(reference="TESTFAKE1").first()
        fake.hubtel_session_id = "TEST-abc123"
        db.session.commit()

    response = viewer_logged_in_client.get("/api/viewer/tallies")
    assert response.status_code == 200
    body = response.get_json()

    # No forbidden keys anywhere inside categories.
    for category in body["categories"]:
        assert not (FORBIDDEN_TALLY_KEYS & set(category.keys()))
        for nominee in category["nominees"]:
            assert not (FORBIDDEN_TALLY_KEYS & set(nominee.keys()))

    # Summary only counts the two real votes/payments, never the fake one.
    assert body["summary"]["total_votes"] == 4
    assert body["summary"]["successful_payments"] == 2
    assert body["summary"]["total_amount_cedis"] == "GH₵4.00"  # (3 + 1) * 100 pesewas

    category = body["categories"][0]
    nominees = {n["full_name"]: n for n in category["nominees"]}
    assert nominees["Leader"]["percent"] == 75.0  # 3 / 4
    assert nominees["Leader"]["rank"] == 1
    assert nominees["Other"]["percent"] == 25.0  # 1 / 4
    assert nominees["Other"]["rank"] == 2


def test_viewer_tallies_percent_zero_when_category_has_no_votes(app, viewer_logged_in_client, active_category):
    with app.app_context():
        _add_nominee(active_category, "A01", "NoVotes")

    response = viewer_logged_in_client.get("/api/viewer/tallies")
    nominee = response.get_json()["categories"][0]["nominees"][0]
    assert nominee["percent"] == 0.0


def test_viewer_tallies_excludes_test_category(app, viewer_logged_in_client, active_category):
    with app.app_context():
        test_category = Category(name="Hidden", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()
        ghost = _add_nominee(test_category.id, "Z01", "Ghost")
        _add_real_paid_vote(ghost.id, 5, "VGHOST01")

    response = viewer_logged_in_client.get("/api/viewer/tallies")
    body = response.get_json()
    assert body["summary"]["total_votes"] == 0
    assert "Hidden" not in [c["name"] for c in body["categories"]]


# (d) masked phones never contain more than the last 4 digits.

def test_viewer_nominations_mask_phones_to_last_4_digits(app, viewer_logged_in_client, make_pending_nomination):
    make_pending_nomination()

    response = viewer_logged_in_client.get("/api/viewer/nominations")
    assert response.status_code == 200
    nomination = response.get_json()[0]

    for key in ("nominee_phone", "nominator_phone"):
        masked = nomination[key]
        assert masked.endswith("4567")
        assert all(char == "*" for char in masked[:-4])


def test_viewer_nominees_mask_phones_to_last_4_digits(app, viewer_logged_in_client, active_category):
    with app.app_context():
        _add_nominee(active_category, "A01", "Masked", phone="233241239393")

    response = viewer_logged_in_client.get("/api/viewer/nominees")
    nominee = response.get_json()[0]

    assert nominee["phone"] == "********9393"
    assert nominee["phone"][-4:] == "9393"
    assert all(char == "*" for char in nominee["phone"][:-4])


def test_viewer_categories_excludes_is_test_and_test_categories(app, viewer_logged_in_client, active_category):
    with app.app_context():
        test_category = Category(name="Hidden", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()

    response = viewer_logged_in_client.get("/api/viewer/categories")
    categories = response.get_json()
    names = [c["name"] for c in categories]
    assert "Hidden" not in names
    for category in categories:
        assert set(category.keys()) == {"id", "name", "description"}


# (e) an existing admin still gets 200 on an admin route.

def test_admin_still_gets_200_on_admin_route(logged_in_client):
    assert logged_in_client.get("/api/admin/tallies").status_code == 200


def test_admin_also_gets_200_on_viewer_routes(logged_in_client):
    """viewer_or_admin_required accepts admins too."""
    assert logged_in_client.get("/api/viewer/tallies").status_code == 200
