"""Tests for committee scoring: the formula (app/services/committee_scoring.py),
permissions (app/auth_utils.py::committee_required), validation and
category completeness (app/routes/committee.py, app/routes/results.py)."""

from app.extensions import db
from app.models.admin_user import AdminUser
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.committee_scoring import compute_committee_scoring, upsert_committee_score


def _add_nominee(category_id, code, full_name):
    nominee = Nominee(category_id=category_id, code=code, full_name=full_name, phone="233241234567", is_active=True)
    db.session.add(nominee)
    db.session.commit()
    return nominee


def _add_vote(nominee_id, quantity):
    transaction = Transaction(
        reference=f"V{nominee_id}-{quantity}-{db.session.query(Transaction).count()}",
        channel="web", nominee_id=nominee_id, phone="233241234567",
        quantity=quantity, unit_fee_pesewas=100, amount_pesewas=100 * quantity, status="success",
    )
    db.session.add(transaction)
    db.session.flush()

    vote = Vote(transaction_id=transaction.id, nominee_id=nominee_id, quantity=quantity)
    db.session.add(vote)
    db.session.commit()
    return vote


def _add_committee_member(email="judge@example.com"):
    member = AdminUser(name="Judge", email=email, is_active=True, role="committee")
    member.set_password("secret123")
    db.session.add(member)
    db.session.commit()
    return member


# ---------------------------------------------------------------------
# Formula
# ---------------------------------------------------------------------

def test_final_percent_combines_public_and_committee_shares_60_40(app, active_category):
    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        bravo = _add_nominee(active_category, "A02", "Bravo")
        charlie = _add_nominee(active_category, "A03", "Charlie")

        # Public votes: 5/3/2 of 10 total -> 50%/30%/20%.
        _add_vote(alpha.id, 5)
        _add_vote(bravo.id, 3)
        _add_vote(charlie.id, 2)

        # One committee member, scores 6/9/8 -> those ARE the averages.
        member = _add_committee_member()
        upsert_committee_score(member.id, alpha.id, 6)
        upsert_committee_score(member.id, bravo.id, 9)
        upsert_committee_score(member.id, charlie.id, 8)

        scoring = compute_committee_scoring()
        nominees_by_name = {item["nominee"].full_name: item for item in scoring[0]["nominees"]}

        assert nominees_by_name["Alpha"]["final_percent"] == 40.4
        assert nominees_by_name["Bravo"]["final_percent"] == 33.7
        assert nominees_by_name["Charlie"]["final_percent"] == 25.9
        assert round(sum(item["final_percent"] for item in scoring[0]["nominees"]), 1) == 100.0


def test_score_of_zero_counts_in_the_average(app, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Alpha")
        member_a = _add_committee_member("judge-a@example.com")
        member_b = _add_committee_member("judge-b@example.com")
        upsert_committee_score(member_a.id, nominee.id, 0)
        upsert_committee_score(member_b.id, nominee.id, 10)

        scoring = compute_committee_scoring()
        item = scoring[0]["nominees"][0]
        assert item["committee_average"] == 5.0
        assert item["score_count"] == 2


# ---------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------

def test_committee_cannot_reach_viewer_or_admin_routes(committee_logged_in_client):
    assert committee_logged_in_client.get("/api/viewer/tallies").status_code == 403
    assert committee_logged_in_client.get("/api/admin/committee-results").status_code == 403


def test_viewer_cannot_reach_committee_routes(viewer_logged_in_client):
    assert viewer_logged_in_client.get("/api/committee/categories").status_code == 403


def test_admin_cannot_reach_committee_routes(logged_in_client):
    assert logged_in_client.get("/api/committee/categories").status_code == 403


def test_committee_route_requires_login(client):
    assert client.get("/api/committee/categories").status_code == 401


# ---------------------------------------------------------------------
# Validation and locking
# ---------------------------------------------------------------------

def test_invalid_scores_are_rejected(committee_logged_in_client, active_category, app):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Alpha")
        nominee_id = nominee.id

    for bad_score in (-1, 11, 7.5, "5", True):
        response = committee_logged_in_client.put(f"/api/committee/scores/{nominee_id}", json={"score": bad_score})
        assert response.status_code == 400, bad_score


def test_score_of_zero_is_accepted(committee_logged_in_client, active_category, app):
    with app.app_context():
        nominee_id = _add_nominee(active_category, "A01", "Alpha").id

    response = committee_logged_in_client.put(f"/api/committee/scores/{nominee_id}", json={"score": 0})
    assert response.status_code == 200
    assert response.get_json()["score"] == 0


def test_locked_scoring_returns_409(committee_logged_in_client, active_category, app):
    from app.models.voting_settings import get_settings

    with app.app_context():
        nominee_id = _add_nominee(active_category, "A01", "Alpha").id
        settings = get_settings()
        settings.committee_scoring_locked = True
        db.session.commit()

    response = committee_logged_in_client.put(f"/api/committee/scores/{nominee_id}", json={"score": 5})
    assert response.status_code == 409


def test_scoring_nonexistent_nominee_returns_404(committee_logged_in_client):
    response = committee_logged_in_client.put("/api/committee/scores/999999", json={"score": 5})
    assert response.status_code == 404


# ---------------------------------------------------------------------
# Completeness and /api/results
# ---------------------------------------------------------------------

def test_category_pending_until_every_active_member_scores_every_nominee(app, active_category):
    from app.models.category import Category

    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        bravo = _add_nominee(active_category, "A02", "Bravo")
        member_a = _add_committee_member("judge-a@example.com")
        member_b = _add_committee_member("judge-b@example.com")

        # member_b hasn't scored Bravo yet -- incomplete.
        upsert_committee_score(member_a.id, alpha.id, 5)
        upsert_committee_score(member_a.id, bravo.id, 5)
        upsert_committee_score(member_b.id, alpha.id, 5)

        scoring = compute_committee_scoring()
        assert scoring[0]["complete"] is False
        assert [m.id for m in scoring[0]["missing_members"]] == [member_b.id]

        # Release "final" anyway (bypassing the 409 that the admin route
        # would give) to prove /api/results falls back to hiding an
        # incomplete category even when its stage says "final".
        category = Category.query.get(active_category)
        category.results_stage = "final"
        db.session.commit()

        # Grab plain ids before leaving this app context -- the ORM
        # objects themselves become detached once it exits.
        member_b_id = member_b.id
        bravo_id = bravo.id

    client = app.test_client()
    response = client.get("/api/results")
    body = response.get_json()
    assert body["categories"][0]["stage"] == "hidden"
    assert "nominees" not in body["categories"][0]

    with app.app_context():
        upsert_committee_score(member_b_id, bravo_id, 5)

    response = client.get("/api/results")
    body = response.get_json()
    assert body["categories"][0]["stage"] == "final"
    assert len(body["categories"][0]["nominees"]) == 2


def test_results_hidden_by_default(app, active_category):
    with app.app_context():
        _add_nominee(active_category, "A01", "Alpha")

    client = app.test_client()
    response = client.get("/api/results")
    body = response.get_json()
    assert body["categories"][0]["stage"] == "hidden"
    assert "nominees" not in body["categories"][0]


# ---------------------------------------------------------------------
# Per-category release stages
# ---------------------------------------------------------------------

def _set_stage(app, category_id, stage):
    """Set a category's results_stage directly, bypassing the admin route
    and its completeness check -- for tests that only care about how
    /api/results renders each stage."""
    from app.models.category import Category

    with app.app_context():
        category = Category.query.get(category_id)
        category.results_stage = stage
        db.session.commit()


def test_public_stage_shows_public_points_only(app, active_category):
    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        bravo = _add_nominee(active_category, "A02", "Bravo")
        _add_vote(alpha.id, 5)
        _add_vote(bravo.id, 5)

    _set_stage(app, active_category, "public")

    client = app.test_client()
    response = client.get("/api/results")
    category = response.get_json()["categories"][0]

    assert category["stage"] == "public"
    assert category["committee_released"] is False
    alpha_payload = next(n for n in category["nominees"] if n["code"] == "A01")
    assert alpha_payload["public_points"] == 30.0
    assert "committee_points" not in alpha_payload
    assert "final" not in alpha_payload
    assert "is_winner" not in alpha_payload
    assert "winners" not in category


def test_final_stage_points_add_up_and_marks_winner(app, active_category):
    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        bravo = _add_nominee(active_category, "A02", "Bravo")
        charlie = _add_nominee(active_category, "A03", "Charlie")

        # Public votes 5/3/2 of 10 -> 50%/30%/20%.
        _add_vote(alpha.id, 5)
        _add_vote(bravo.id, 3)
        _add_vote(charlie.id, 2)

        # One committee member, scores 6/9/8.
        member = _add_committee_member()
        upsert_committee_score(member.id, alpha.id, 6)
        upsert_committee_score(member.id, bravo.id, 9)
        upsert_committee_score(member.id, charlie.id, 8)

    _set_stage(app, active_category, "final")

    client = app.test_client()
    response = client.get("/api/results")
    category = response.get_json()["categories"][0]

    assert category["stage"] == "final"
    assert category["committee_released"] is True
    by_name = {n["full_name"]: n for n in category["nominees"]}

    assert by_name["Alpha"]["public_points"] == 30.0
    assert by_name["Alpha"]["committee_points"] == 10.4
    assert by_name["Alpha"]["final"] == 40.4
    assert by_name["Bravo"]["public_points"] == 18.0
    assert by_name["Bravo"]["committee_points"] == 15.7
    assert by_name["Bravo"]["final"] == 33.7
    assert by_name["Charlie"]["public_points"] == 12.0
    assert by_name["Charlie"]["committee_points"] == 13.9
    assert by_name["Charlie"]["final"] == 25.9

    for n in category["nominees"]:
        assert round(n["public_points"] + n["committee_points"], 1) == n["final"]

    assert by_name["Alpha"]["is_winner"] is True
    assert by_name["Bravo"]["is_winner"] is False
    assert by_name["Charlie"]["is_winner"] is False
    assert category["winners"] == [{"code": "A01", "full_name": "Alpha"}]


def test_admin_cannot_release_final_on_incomplete_category(logged_in_client, active_category, app):
    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        bravo = _add_nominee(active_category, "A02", "Bravo")
        member = _add_committee_member()
        # member scores Alpha but not Bravo -- incomplete.
        upsert_committee_score(member.id, alpha.id, 5)

    response = logged_in_client.patch(
        f"/api/admin/categories/{active_category}/results-stage", json={"stage": "final"},
    )
    assert response.status_code == 409
    body = response.get_json()
    assert body["incomplete_nominees"][0]["code"] == "A02"


def test_bulk_release_skips_incomplete_categories(logged_in_client, active_category, second_active_category, app):
    with app.app_context():
        # active_category has no committee members at all -- incomplete.
        _add_nominee(active_category, "A01", "Alpha")
        # second_active_category is fully scored -- eligible for "final".
        nominee = _add_nominee(second_active_category, "S01", "Solo")
        member = _add_committee_member()
        upsert_committee_score(member.id, nominee.id, 7)

    response = logged_in_client.post("/api/admin/results-stage", json={"stage": "final"})
    assert response.status_code == 200
    body = response.get_json()

    assert second_active_category in body["updated"]
    assert active_category not in body["updated"]
    skipped_ids = [row["category_id"] for row in body["skipped"]]
    assert active_category in skipped_ids


def test_public_results_never_expose_raw_committee_data(app, active_category):
    import json

    with app.app_context():
        alpha = _add_nominee(active_category, "A01", "Alpha")
        _add_vote(alpha.id, 5)
        member = _add_committee_member()
        upsert_committee_score(member.id, alpha.id, 7)

    _set_stage(app, active_category, "final")

    client = app.test_client()
    response = client.get("/api/results")
    raw = json.dumps(response.get_json()).lower()

    for forbidden in ("vote", "count", "amount", "average", "score", "member"):
        assert forbidden not in raw
