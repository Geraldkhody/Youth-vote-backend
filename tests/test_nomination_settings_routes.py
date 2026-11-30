from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models.audit_log import AuditLog
from app.models.nomination import Nomination
from app.models.voting_settings import get_settings

from tests.test_nominations import valid_payload


def test_submissions_work_by_default(client, active_category):
    response = client.post("/api/nominations", json=valid_payload(active_category))
    assert response.status_code == 201


def test_public_status_open_by_default(client):
    response = client.get("/api/nominations/status")
    assert response.status_code == 200
    body = response.get_json()
    assert body == {"state": "open", "is_open": True, "nominations_closes_at": None}


def test_closing_refuses_submission_and_saves_nothing(logged_in_client, client, app, active_category):
    patch_response = logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})
    assert patch_response.status_code == 200

    response = client.post("/api/nominations", json=valid_payload(active_category))
    assert response.status_code == 403
    assert response.get_json()["error"] == "Nominations are closed."

    with app.app_context():
        assert Nomination.query.count() == 0


def test_closing_refuses_even_an_invalid_body(logged_in_client, client, active_category):
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})

    # Missing nominee_name, which would normally be a 400 -- the closed
    # check must win and report the closed message, not the body error.
    response = client.post("/api/nominations", json={"category_id": active_category})
    assert response.status_code == 403
    assert response.get_json()["error"] == "Nominations are closed."


def test_reopening_makes_submissions_work_again(logged_in_client, client, active_category):
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": False})

    response = client.post("/api/nominations", json=valid_payload(active_category))
    assert response.status_code == 201


def test_future_closing_time_keeps_nominations_open(logged_in_client, client):
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    response = logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closes_at": future})
    assert response.status_code == 200

    status = client.get("/api/nominations/status").get_json()
    assert status["is_open"] is True
    assert status["state"] == "closing_scheduled"


def test_closing_time_that_has_passed_closes_nominations(app, client):
    # Simulated by writing directly to the row -- the admin PATCH itself
    # refuses to set a closing time that's already in the past.
    with app.app_context():
        settings = get_settings()
        settings.nominations_closes_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        db.session.commit()

    status = client.get("/api/nominations/status").get_json()
    assert status["is_open"] is False
    assert status["state"] == "closed"

    response = client.post("/api/nominations", json={})
    assert response.status_code == 403


def test_past_closing_time_is_refused(logged_in_client):
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    response = logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closes_at": past})
    assert response.status_code == 400


def test_non_boolean_nominations_closed_is_refused(logged_in_client):
    response = logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": "yes"})
    assert response.status_code == 400


def test_review_endpoints_work_while_nominations_closed(logged_in_client, make_pending_nomination):
    nomination_id = make_pending_nomination()
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})

    response = logged_in_client.post(f"/api/nominations/{nomination_id}/approve")
    assert response.status_code == 201


def test_public_status_needs_no_login_and_has_no_admin_fields(client):
    response = client.get("/api/nominations/status")
    assert response.status_code == 200
    body = response.get_json()
    assert set(body.keys()) == {"state", "is_open", "nominations_closes_at"}


def test_admin_get_settings_returns_401_when_logged_out(client):
    response = client.get("/api/admin/nomination-settings")
    assert response.status_code == 401


def test_admin_patch_settings_returns_401_when_logged_out(client):
    response = client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})
    assert response.status_code == 401


def test_admin_get_settings_includes_pending_count(logged_in_client, make_pending_nomination):
    make_pending_nomination()
    make_pending_nomination()

    response = logged_in_client.get("/api/admin/nomination-settings")
    assert response.status_code == 200
    body = response.get_json()
    assert body["nominations_closed"] is False
    assert body["state"] == "open"
    assert body["pending_nominations_count"] == 2


def test_every_change_writes_an_audit_row_with_old_and_new_values(app, logged_in_client):
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closed": True})

    with app.app_context():
        row = AuditLog.query.filter_by(action="nomination_settings.update").first()
        assert row is not None
        assert row.details["nominations_closed"]["before"] is False
        assert row.details["nominations_closed"]["after"] is True


def test_clearing_closes_at_with_null(logged_in_client, client):
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closes_at": future})

    response = logged_in_client.patch("/api/admin/nomination-settings", json={"nominations_closes_at": None})
    assert response.status_code == 200
    assert response.get_json()["nominations_closes_at"] is None

    status = client.get("/api/nominations/status").get_json()
    assert status["state"] == "open"
