from app.extensions import db
from app.models.hubtel_log import HubtelLog
from app import create_app

HUBTEL_TOKEN = "test-hubtel-token-with-24-plus-chars"


def _app_with_hubtel(overrides=None):
    """A test app with a valid HUBTEL_PATH_TOKEN configured, so the Hubtel
    routes register. The shared `app` fixture doesn't set this, since most
    tests don't care about Hubtel at all."""
    config = {
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "TESTING": True,
        "HUBTEL_PATH_TOKEN": HUBTEL_TOKEN,
    }
    if overrides:
        config.update(overrides)
    return create_app(config)


def test_interaction_with_right_token_returns_expected_shape():
    """With no voting window configured, the menu (app/services/ussd.py)
    ends the session with a "not scheduled" message -- the full menu walk
    is covered in tests/test_ussd.py; this just proves the route wires it
    up and returns Hubtel's required JSON shape."""
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/interaction",
            json={
                "Type": "initiation",
                "Message": "*920*123#",
                "ServiceCode": "920",
                "Operator": "mtn",
                "Mobile": "233200585542",
                "SessionId": "abc123",
                "Sequence": 1,
                "Platform": "USSD",
            },
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body["SessionId"] == "abc123"
        assert body["Type"] == "release"
        assert "not" in body["Message"].lower()  # "not scheduled yet"
        assert body["Label"]
        assert body["DataType"] == "display"
        assert body["FieldType"] == "text"

        db.drop_all()


def test_interaction_with_wrong_token_returns_404():
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            "/api/hubtel/wrong-token/interaction",
            json={"SessionId": "abc123"},
        )

        assert response.status_code == 404
        db.drop_all()


def test_fulfillment_with_unknown_session_returns_200_and_changes_nothing_but_log():
    """"abc123" doesn't match any real transaction's hubtel_session_id --
    handle_fulfilment_request (app/services/hubtel_fulfilment.py) treats
    that as "unknown_session" and changes nothing. The route still always
    replies 200 regardless."""
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123", "OrderId": "ORD1", "Mobile": "233200585542"},
        )

        assert response.status_code == 200
        assert response.get_json()["status"] == "received"

        # Only the HubtelLog row was written -- nothing else changed.
        logs = HubtelLog.query.filter_by(kind="fulfillment").all()
        assert len(logs) == 1

        db.drop_all()


def test_fulfillment_with_unparseable_body_returns_200_and_changes_nothing_but_log():
    """A body with no "SessionId" at all can't even be matched to a
    transaction -- handle_fulfilment_request treats that as "unparsed"
    and changes nothing, but the route still replies 200."""
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SomeUnexpectedField": "whatever"},
        )

        assert response.status_code == 200
        assert response.get_json()["status"] == "received"

        logs = HubtelLog.query.filter_by(kind="fulfillment").all()
        assert len(logs) == 1

        db.drop_all()


def test_phone_numbers_are_masked_in_stored_log():
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/interaction",
            json={
                "Type": "initiation",
                "ServiceCode": "920",
                "Mobile": "233200585542",
                "SessionId": "abc123",
                "Sequence": 1,
            },
        )

        log = HubtelLog.query.filter_by(kind="interaction").first()
        assert log is not None
        assert log.body["Mobile"] == "*********542"
        assert "200585542" not in str(log.body)

        db.drop_all()


def test_oversized_body_is_truncated_and_flagged():
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        huge_message = "x" * 30_000
        client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/interaction",
            json={
                "Type": "response",
                "Message": huge_message,
                "SessionId": "abc123",
            },
        )

        log = HubtelLog.query.filter_by(kind="interaction").first()
        assert log is not None
        assert log.body["_truncated"] is True
        assert log.body["_original_length"] > 20 * 1024
        assert len(log.body["body"]) <= 20 * 1024

        db.drop_all()


def test_hubtel_routes_do_not_register_when_token_missing():
    app = _app_with_hubtel(overrides={"HUBTEL_PATH_TOKEN": ""})
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(f"/api/hubtel/{HUBTEL_TOKEN}/interaction", json={})

        # No blueprint registered at all -- Flask's own 404, not ours.
        assert response.status_code == 404

        db.drop_all()


def test_hubtel_routes_do_not_register_when_token_too_short():
    app = _app_with_hubtel(overrides={"HUBTEL_PATH_TOKEN": "short-token"})
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post("/api/hubtel/short-token/interaction", json={})

        assert response.status_code == 404
        db.drop_all()


def test_source_ip_is_stored_on_every_request():
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        client.post(f"/api/hubtel/{HUBTEL_TOKEN}/interaction", json={"Type": "initiation", "SessionId": "s1"})

        log = HubtelLog.query.filter_by(kind="interaction").first()
        assert log.source_ip is not None

        db.drop_all()


def test_fulfilment_allowlist_empty_accepts_every_ip():
    app = _app_with_hubtel(overrides={"HUBTEL_FULFILMENT_ALLOWED_IPS": []})
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123"},
        )
        assert response.status_code == 200
        db.drop_all()


def test_fulfilment_allowlist_blocks_an_unlisted_ip_and_logs_it():
    app = _app_with_hubtel(overrides={"HUBTEL_FULFILMENT_ALLOWED_IPS": ["52.50.116.54"]})
    with app.app_context():
        db.create_all()
        client = app.test_client()

        # The Flask test client's remote_addr is "127.0.0.1", not an
        # allowed IP.
        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123"},
        )
        assert response.status_code == 404

        blocked = HubtelLog.query.filter_by(kind="blocked").all()
        assert len(blocked) == 1
        assert blocked[0].source_ip == "127.0.0.1"

        db.drop_all()


def test_fulfilment_allowlist_accepts_a_listed_ip():
    app = _app_with_hubtel(overrides={"HUBTEL_FULFILMENT_ALLOWED_IPS": ["127.0.0.1"]})
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123"},
        )
        assert response.status_code == 200

        blocked = HubtelLog.query.filter_by(kind="blocked").all()
        assert len(blocked) == 0

        db.drop_all()


def test_x_forwarded_for_ignored_unless_trust_proxy_headers_enabled():
    app = _app_with_hubtel(overrides={
        "HUBTEL_FULFILMENT_ALLOWED_IPS": ["9.9.9.9"],
        "HUBTEL_TRUST_PROXY_HEADERS": False,
    })
    with app.app_context():
        db.create_all()
        client = app.test_client()

        # Even though X-Forwarded-For claims the allowed IP, the header is
        # not trusted -- the real test-client peer (127.0.0.1) is used,
        # which isn't on the allowlist, so this is still blocked.
        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123"},
            headers={"X-Forwarded-For": "9.9.9.9"},
        )
        assert response.status_code == 404
        db.drop_all()


def test_x_forwarded_for_used_when_trust_proxy_headers_enabled():
    app = _app_with_hubtel(overrides={
        "HUBTEL_FULFILMENT_ALLOWED_IPS": ["9.9.9.9"],
        "HUBTEL_TRUST_PROXY_HEADERS": True,
    })
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/fulfillment",
            json={"SessionId": "abc123"},
            headers={"X-Forwarded-For": "9.9.9.9, 10.0.0.1"},
        )
        assert response.status_code == 200

        log = HubtelLog.query.filter_by(kind="fulfillment").first()
        assert log.source_ip == "9.9.9.9"

        db.drop_all()


def test_interaction_handler_exception_returns_200_with_safe_response_and_logs_note(monkeypatch):
    """A broken handler (database error, bug, anything) must never reach
    Hubtel as a 500 or HTML error page -- the route always replies 200
    with a valid Hubtel shape, and the Hubtel log records why."""
    def _boom(*args, **kwargs):
        raise RuntimeError("simulated database failure")

    monkeypatch.setattr("app.services.ussd.handle_interaction", _boom)

    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.post(
            f"/api/hubtel/{HUBTEL_TOKEN}/interaction",
            json={"Type": "response", "Message": "2", "SessionId": "abc123", "Mobile": "233200585542"},
        )

        assert response.status_code == 200
        body = response.get_json()
        assert body["SessionId"] == "abc123"
        assert body["Type"] == "release"
        assert body["Message"]
        assert body["Label"]
        assert body["DataType"] == "display"
        assert body["FieldType"] == "text"

        log = HubtelLog.query.filter_by(kind="interaction").first()
        assert log.response_note == "handler exception: RuntimeError"

        db.drop_all()


def test_admin_hubtel_log_returns_401_when_logged_out():
    app = _app_with_hubtel()
    with app.app_context():
        db.create_all()
        client = app.test_client()

        response = client.get("/api/admin/hubtel-log")

        assert response.status_code == 401
        db.drop_all()
