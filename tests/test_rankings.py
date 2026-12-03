"""Tests for the public rankings endpoint and its cache
(app/services/rankings.py, app/routes/rankings.py)."""

from datetime import datetime, timedelta, timezone

from app.extensions import db
from app.models.category import Category
from app.models.nominee import Nominee
from app.models.transaction import Transaction
from app.models.vote import Vote
from app.services.rankings import compute_public_rankings, get_public_rankings


def _add_nominee(category_id, code, full_name, is_active=True):
    nominee = Nominee(
        category_id=category_id, code=code, full_name=full_name, phone="233241234567", is_active=is_active,
    )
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


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------
# Ranking logic
# ---------------------------------------------------------------------

def test_ties_share_a_rank_and_are_ordered_by_name(app, active_category):
    with app.app_context():
        bravo = _add_nominee(active_category, "A01", "Bravo")
        alpha = _add_nominee(active_category, "A02", "Alpha")
        charlie = _add_nominee(active_category, "A03", "Charlie")
        _add_vote(bravo.id, 5)
        _add_vote(alpha.id, 5)
        _add_vote(charlie.id, 3)

        rankings = compute_public_rankings(_utcnow())
        nominees = rankings[0]["nominees"]

        assert [(n["rank"], n["full_name"]) for n in nominees] == [
            (1, "Alpha"), (1, "Bravo"), (3, "Charlie"),
        ]


def test_nominee_with_no_votes_is_last_and_tied(app, active_category):
    with app.app_context():
        voted = _add_nominee(active_category, "A01", "Voted")
        unvoted_a = _add_nominee(active_category, "A02", "Zero A")
        unvoted_b = _add_nominee(active_category, "A03", "Zero B")
        _add_vote(voted.id, 1)

        rankings = compute_public_rankings(_utcnow())
        nominees = rankings[0]["nominees"]

        assert nominees[0] == {"rank": 1, "code": "A01", "full_name": "Voted", "votes": 1}
        assert [(n["rank"], n["full_name"]) for n in nominees[1:]] == [
            (2, "Zero A"), (2, "Zero B"),
        ]


def test_vote_of_quantity_five_counts_five(app, active_category):
    with app.app_context():
        nominee = _add_nominee(active_category, "A01", "Solo")
        _add_vote(nominee.id, 5)

        rankings = compute_public_rankings(_utcnow())
        # only rank/code/full_name are exposed, so check indirectly: a
        # second nominee with 4 separate single votes must rank below it.
        other = _add_nominee(active_category, "A02", "Rival")
        for _ in range(4):
            _add_vote(other.id, 1)

        rankings = compute_public_rankings(_utcnow())
        nominees = {n["full_name"]: n["rank"] for n in rankings[0]["nominees"]}
        assert nominees["Solo"] == 1
        assert nominees["Rival"] == 2


def test_non_success_transaction_does_not_change_ranking(app, active_category):
    with app.app_context():
        leader = _add_nominee(active_category, "A01", "Leader")
        _add_vote(leader.id, 3)
        other = _add_nominee(active_category, "A02", "Other")

        for status in ("pending", "failed", "cancelled"):
            transaction = Transaction(
                reference=f"V{status}", channel="web", nominee_id=other.id, phone="233241234567",
                quantity=10, unit_fee_pesewas=100, amount_pesewas=1000, status=status,
            )
            db.session.add(transaction)
        db.session.commit()

        rankings = compute_public_rankings(_utcnow())
        nominees = {n["full_name"]: n["rank"] for n in rankings[0]["nominees"]}
        # "Other" has no vote at all, so it's tied for last, well behind Leader.
        assert nominees["Leader"] == 1
        assert nominees["Other"] == 2


def test_test_category_never_appears_in_public_rankings(app, active_category):
    with app.app_context():
        test_category = Category(name="Hidden", code_letter="Z", is_test=True)
        db.session.add(test_category)
        db.session.commit()
        nominee = _add_nominee(test_category.id, "Z01", "Ghost")
        _add_vote(nominee.id, 10)

        rankings = compute_public_rankings(_utcnow())
        assert [category["name"] for category in rankings] == [Category.query.get(active_category).name]


def test_deactivated_nominee_missing_and_does_not_shift_ranks(app, active_category):
    with app.app_context():
        leader = _add_nominee(active_category, "A01", "Leader")
        gone = _add_nominee(active_category, "A02", "Gone", is_active=False)
        follower = _add_nominee(active_category, "A03", "Follower")
        _add_vote(leader.id, 10)
        _add_vote(gone.id, 100)
        _add_vote(follower.id, 1)

        rankings = compute_public_rankings(_utcnow())
        names_and_ranks = [(n["full_name"], n["rank"]) for n in rankings[0]["nominees"]]
        assert names_and_ranks == [("Leader", 1), ("Follower", 2)]


# ---------------------------------------------------------------------
# Public response shape
# ---------------------------------------------------------------------

# Keys that must NEVER appear anywhere in the public response, regardless
# of rankings_show_counts/rankings_show_levels -- no percentage, share,
# gap, total or amount.
ALWAYS_FORBIDDEN_KEYS = {"count", "total", "score", "percent", "share", "gap", "amount"}
ALLOWED_KEYS = {
    "rank", "code", "full_name", "id", "name", "visible", "generated_at",
    "categories", "nominees", "message", "show_counts", "show_levels",
}
# Keys that only ever appear conditionally (stripped when their setting is
# off) -- never "disallowed" by shape, only checked via forbidden_keys.
CONDITIONAL_KEYS = {"votes", "level", "levels_ready"}


def _scan(value, forbidden_keys, forbidden_hits, disallowed_hits):
    if isinstance(value, dict):
        for key, inner in value.items():
            if key in forbidden_keys:
                forbidden_hits.append(key)
            if key not in ALLOWED_KEYS | CONDITIONAL_KEYS:
                disallowed_hits.append(key)
            _scan(inner, forbidden_keys, forbidden_hits, disallowed_hits)
    elif isinstance(value, list):
        for item in value:
            _scan(item, forbidden_keys, forbidden_hits, disallowed_hits)


def test_public_response_has_no_votes_key_when_show_counts_off(client, active_category):
    """Default state: rankings_show_counts is False, so no "votes" key
    appears anywhere in the public response."""
    nominee_response = client.get("/api/rankings")
    assert nominee_response.status_code == 200

    forbidden_hits = []
    disallowed_hits = []
    _scan(nominee_response.get_json(), ALWAYS_FORBIDDEN_KEYS | {"votes"}, forbidden_hits, disallowed_hits)

    assert forbidden_hits == []
    assert disallowed_hits == []
    assert nominee_response.get_json()["show_counts"] is False


def test_public_response_has_no_level_keys_by_default(client, active_category):
    """Default state: rankings_show_levels is False, so no "level" or
    "levels_ready" key appears anywhere in the public response, scanned
    recursively over the whole body."""
    response = client.get("/api/rankings")
    assert response.status_code == 200

    forbidden_hits = []
    disallowed_hits = []
    _scan(response.get_json(), ALWAYS_FORBIDDEN_KEYS | {"level", "levels_ready"}, forbidden_hits, disallowed_hits)

    assert forbidden_hits == []
    assert disallowed_hits == []
    assert response.get_json()["show_levels"] is False


def test_public_response_includes_votes_when_show_counts_on(client, logged_in_client, active_category):
    leader = _add_nominee(active_category, "A01", "Leader")
    follower = _add_nominee(active_category, "A02", "Follower")
    _add_vote(leader.id, 5)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})

    response = client.get("/api/rankings")
    assert response.status_code == 200
    body = response.get_json()
    assert body["show_counts"] is True

    forbidden_hits = []
    disallowed_hits = []
    _scan(body, ALWAYS_FORBIDDEN_KEYS, forbidden_hits, disallowed_hits)
    assert forbidden_hits == []
    assert disallowed_hits == []

    nominees = {n["full_name"]: n for n in body["categories"][0]["nominees"]}
    assert nominees["Leader"]["votes"] == 5
    assert nominees["Leader"]["rank"] == 1
    assert nominees["Follower"]["votes"] == 0
    assert nominees["Follower"]["rank"] == 2


def test_turning_show_counts_off_hides_votes_immediately_within_cache_ttl(app, client, logged_in_client, active_category):
    app.config["RANKINGS_CACHE_SECONDS"] = 60
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 3)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    on_response = client.get("/api/rankings")
    assert on_response.get_json()["categories"][0]["nominees"][0]["votes"] == 3

    # Still well within the cache TTL -- the switch must still take effect at once.
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": False})
    off_response = client.get("/api/rankings")

    forbidden_hits = []
    disallowed_hits = []
    _scan(off_response.get_json(), ALWAYS_FORBIDDEN_KEYS | {"votes"}, forbidden_hits, disallowed_hits)
    assert forbidden_hits == []
    assert off_response.get_json()["show_counts"] is False

    # Switching back on again, still inside the TTL, works immediately too -- no recompute needed.
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    on_again = client.get("/api/rankings")
    assert on_again.get_json()["categories"][0]["nominees"][0]["votes"] == 3


def test_test_category_and_deactivated_nominees_excluded_when_counts_on(client, logged_in_client, active_category):
    test_category = Category(name="Hidden", code_letter="Z", is_test=True)
    db.session.add(test_category)
    db.session.commit()
    ghost = _add_nominee(test_category.id, "Z01", "Ghost")
    _add_vote(ghost.id, 10)

    leader = _add_nominee(active_category, "A01", "Leader")
    gone = _add_nominee(active_category, "A02", "Gone", is_active=False)
    _add_vote(leader.id, 5)
    _add_vote(gone.id, 100)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    response = client.get("/api/rankings")
    body = response.get_json()

    assert [category["name"] for category in body["categories"]] == [Category.query.get(active_category).name]
    names = [n["full_name"] for n in body["categories"][0]["nominees"]]
    assert names == ["Leader"]


def test_show_counts_never_matters_when_rankings_hidden(client, logged_in_client, active_category):
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 7)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": False})

    response = client.get("/api/rankings")
    assert response.status_code == 200
    assert response.get_json() == {"visible": False, "message": "Rankings are not available right now."}


# ---------------------------------------------------------------------
# Query count stays constant
# ---------------------------------------------------------------------

def test_query_count_does_not_grow_with_rows(app):
    from sqlalchemy import event

    with app.app_context():
        categories = [Category(name=f"Cat {i}", code_letter=chr(65 + i)) for i in range(12)]
        db.session.add_all(categories)
        db.session.commit()

        for category in categories:
            for n in range(30):
                nominee = _add_nominee(category.id, f"{category.code_letter}{n:02d}", f"Nominee {n}")
                if n % 3 == 0:
                    _add_vote(nominee.id, n + 1)

        queries = []

        def _counter(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        event.listen(db.engine, "before_cursor_execute", _counter)
        try:
            compute_public_rankings(_utcnow())
        finally:
            event.remove(db.engine, "before_cursor_execute", _counter)

        assert len(queries) <= 3


def test_public_route_query_count_does_not_grow_with_rows_counts_on_or_off(app, client, logged_in_client):
    from sqlalchemy import event

    with app.app_context():
        categories = [Category(name=f"Cat {i}", code_letter=chr(65 + i)) for i in range(12)]
        db.session.add_all(categories)
        db.session.commit()

        for category in categories:
            for n in range(30):
                nominee = _add_nominee(category.id, f"{category.code_letter}{n:02d}", f"Nominee {n}")
                if n % 3 == 0:
                    _add_vote(nominee.id, n + 1)

    for show_counts in (False, True):
        logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": show_counts})
        client.get("/api/rankings")  # warm the cache first -- this test is about the steady state

        queries = []

        def _counter(conn, cursor, statement, parameters, context, executemany):
            queries.append(statement)

        with app.app_context():
            event.listen(db.engine, "before_cursor_execute", _counter)
            try:
                response = client.get("/api/rankings")
            finally:
                event.remove(db.engine, "before_cursor_execute", _counter)

        assert response.status_code == 200
        # Cache hit: one query for the settings row, one for the cache
        # row -- never touches categories/nominees/votes, so this stays
        # flat no matter how many rows exist.
        assert len(queries) <= 2


# ---------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------

def test_cache_serves_within_ttl_and_recomputes_after(app, active_category):
    with app.app_context():
        app.config["RANKINGS_CACHE_SECONDS"] = 60
        nominee = _add_nominee(active_category, "A01", "Only")

        t0 = _utcnow()
        payload_1, generated_1 = get_public_rankings(t0)
        assert payload_1[0]["nominees"][0]["full_name"] == "Only"

        # Add a second nominee, but ask again within the TTL -- cache wins.
        _add_nominee(active_category, "A02", "New")
        payload_2, generated_2 = get_public_rankings(t0 + timedelta(seconds=10))
        assert len(payload_2[0]["nominees"]) == 1
        assert generated_2 == generated_1

        # Past the TTL, it recomputes and picks up the new nominee.
        payload_3, generated_3 = get_public_rankings(t0 + timedelta(seconds=61))
        assert len(payload_3[0]["nominees"]) == 2
        assert generated_3 > generated_1


def test_simultaneous_recompute_does_not_error(app, active_category):
    from app.services.rankings import _store_cache

    with app.app_context():
        now = _utcnow()
        payload = [{"id": active_category, "name": "x", "nominees": []}]
        # Simulate two requests racing to store the very first cache row.
        _store_cache(payload, now)
        _store_cache(payload, now)  # second call must not raise

        from app.models.rankings_cache import RankingsCache
        assert RankingsCache.query.count() == 1


# ---------------------------------------------------------------------
# rankings_visible
# ---------------------------------------------------------------------

def test_rankings_visible_false_hides_everything(client, logged_in_client):
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": False})

    response = client.get("/api/rankings")
    assert response.status_code == 200
    body = response.get_json()
    assert body == {"visible": False, "message": "Rankings are not available right now."}


def test_rankings_visible_true_restores_data(client, logged_in_client, active_category):
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": False})
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": True})

    response = client.get("/api/rankings")
    assert response.status_code == 200
    assert response.get_json()["visible"] is True


def test_ranking_settings_endpoints_require_login(client):
    assert client.get("/api/admin/ranking-settings").status_code == 401
    assert client.patch("/api/admin/ranking-settings", json={"rankings_visible": False}).status_code == 401
    assert client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True}).status_code == 401


def test_ranking_settings_get_returns_both_settings(logged_in_client):
    response = logged_in_client.get("/api/admin/ranking-settings")
    assert response.status_code == 200
    assert response.get_json() == {
        "rankings_visible": True, "rankings_show_counts": False, "rankings_show_levels": False,
    }


def test_ranking_settings_refuses_non_boolean(logged_in_client):
    for bad_value in (1, "true", None, "yes"):
        response = logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": bad_value})
        assert response.status_code == 400
        response = logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": bad_value})
        assert response.status_code == 400
        response = logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": bad_value})
        assert response.status_code == 400


def test_ranking_settings_change_writes_audit_row(app, logged_in_client):
    from app.models.audit_log import AuditLog

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_visible": False})

    with app.app_context():
        rows = AuditLog.query.filter_by(action="ranking_settings.update").all()
        assert len(rows) == 1
        assert rows[0].details == {"rankings_visible": {"before": True, "after": False}}


def test_ranking_settings_show_counts_change_writes_audit_row(app, logged_in_client):
    from app.models.audit_log import AuditLog

    response = logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    assert response.status_code == 200
    assert response.get_json() == {
        "rankings_visible": True, "rankings_show_counts": True, "rankings_show_levels": False,
    }

    with app.app_context():
        rows = AuditLog.query.filter_by(action="ranking_settings.update").all()
        assert len(rows) == 1
        assert rows[0].details == {"rankings_show_counts": {"before": False, "after": True}}


def test_ranking_settings_show_levels_change_writes_audit_row(app, logged_in_client):
    from app.models.audit_log import AuditLog

    response = logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    assert response.status_code == 200
    assert response.get_json() == {
        "rankings_visible": True, "rankings_show_counts": False, "rankings_show_levels": True,
    }

    with app.app_context():
        rows = AuditLog.query.filter_by(action="ranking_settings.update").all()
        assert len(rows) == 1
        assert rows[0].details == {"rankings_show_levels": {"before": False, "after": True}}


# ---------------------------------------------------------------------
# Standing levels (rankings_show_levels)
# ---------------------------------------------------------------------

def test_levels_match_expected_rounding(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    votes = [120, 95, 95, 60, 20, 0]
    names = ["A", "B", "C", "D", "E", "F"]
    for name, count in zip(names, votes):
        nominee = _add_nominee(active_category, f"A{names.index(name):02d}", name)
        if count:
            _add_vote(nominee.id, count)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    body = response.get_json()
    assert body["show_levels"] is True

    category = body["categories"][0]
    assert category["levels_ready"] is True
    levels_by_name = {n["full_name"]: n["level"] for n in category["nominees"]}
    assert levels_by_name == {"A": 20, "B": 15, "C": 15, "D": 10, "E": 3, "F": 0}


def test_level_19_vs_20_at_leader_boundary(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    leader = _add_nominee(active_category, "A01", "Leader")
    follower = _add_nominee(active_category, "A02", "Follower")
    _add_vote(leader.id, 101)
    _add_vote(follower.id, 100)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    levels_by_name = {n["full_name"]: n["level"] for n in response.get_json()["categories"][0]["nominees"]}
    assert levels_by_name == {"Leader": 20, "Follower": 19}


def test_only_leader_or_a_tie_with_leader_reaches_level_20(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    leader = _add_nominee(active_category, "A01", "Leader")
    almost = _add_nominee(active_category, "A02", "Almost")
    _add_vote(leader.id, 100)
    _add_vote(almost.id, 99)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    levels_by_name = {n["full_name"]: n["level"] for n in response.get_json()["categories"][0]["nominees"]}
    assert levels_by_name["Almost"] < 20
    assert levels_by_name["Leader"] == 20


def test_category_below_minimum_leader_votes_has_no_levels(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    nominee = _add_nominee(active_category, "A01", "Small")
    _add_vote(nominee.id, 19)  # leader has fewer votes than the minimum

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    category = response.get_json()["categories"][0]

    assert category["levels_ready"] is False
    assert all("level" not in n for n in category["nominees"])


def test_leader_with_zero_votes_never_produces_levels(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 1
    _add_nominee(active_category, "A01", "Nobody")  # no votes at all

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    category = response.get_json()["categories"][0]

    assert category["levels_ready"] is False
    assert all("level" not in n for n in category["nominees"])


def test_levels_on_counts_off_has_no_votes_key(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 25)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")

    forbidden_hits = []
    disallowed_hits = []
    _scan(response.get_json(), ALWAYS_FORBIDDEN_KEYS | {"votes"}, forbidden_hits, disallowed_hits)
    assert forbidden_hits == []
    assert disallowed_hits == []

    category = response.get_json()["categories"][0]
    assert category["nominees"][0]["level"] == 20


def test_levels_and_counts_both_on_has_both_keys(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 25)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_counts": True})
    response = client.get("/api/rankings")

    forbidden_hits = []
    disallowed_hits = []
    _scan(response.get_json(), ALWAYS_FORBIDDEN_KEYS, forbidden_hits, disallowed_hits)
    assert forbidden_hits == []
    assert disallowed_hits == []

    nominee_body = response.get_json()["categories"][0]["nominees"][0]
    assert nominee_body["votes"] == 25
    assert nominee_body["level"] == 20


def test_switching_levels_off_removes_level_keys_immediately_within_cache_ttl(app, client, logged_in_client, active_category):
    app.config["RANKINGS_CACHE_SECONDS"] = 60
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 20
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 25)

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    on_response = client.get("/api/rankings")
    assert on_response.get_json()["categories"][0]["nominees"][0]["level"] == 20

    # Still well within the cache TTL -- the switch must still take effect at once.
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": False})
    off_response = client.get("/api/rankings")

    forbidden_hits = []
    disallowed_hits = []
    _scan(off_response.get_json(), ALWAYS_FORBIDDEN_KEYS | {"level", "levels_ready"}, forbidden_hits, disallowed_hits)
    assert forbidden_hits == []
    assert off_response.get_json()["show_levels"] is False

    # Switching back on again, still inside the TTL, works immediately too -- no recompute needed.
    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    on_again = client.get("/api/rankings")
    assert on_again.get_json()["categories"][0]["nominees"][0]["level"] == 20


def test_deactivated_leader_does_not_change_others_levels(app, client, logged_in_client, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 5
    real_leader = _add_nominee(active_category, "A01", "RealLeader")
    follower = _add_nominee(active_category, "A02", "Follower")
    deactivated = _add_nominee(active_category, "A03", "Gone", is_active=False)
    _add_vote(real_leader.id, 10)
    _add_vote(follower.id, 5)
    _add_vote(deactivated.id, 1000)  # would dwarf everyone if it counted

    logged_in_client.patch("/api/admin/ranking-settings", json={"rankings_show_levels": True})
    response = client.get("/api/rankings")
    levels_by_name = {n["full_name"]: n["level"] for n in response.get_json()["categories"][0]["nominees"]}
    assert levels_by_name == {"RealLeader": 20, "Follower": 10}


def test_levels_never_float(app, active_category):
    app.config["RANKINGS_LEVELS_MIN_LEADER_VOTES"] = 1
    nominee = _add_nominee(active_category, "A01", "Only")
    _add_vote(nominee.id, 7)

    rankings = compute_public_rankings(_utcnow())
    level = rankings[0]["nominees"][0]["level"]
    assert type(level) is int
