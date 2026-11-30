from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from app.auth_utils import admin_required
from app.extensions import db
from app.models.voting_settings import _isoformat_utc, get_settings
from app.services.audit import log_audit
from app.services.rankings import get_public_rankings

# Public: GET /api/rankings
rankings_bp = Blueprint("rankings", __name__, url_prefix="/api/rankings")

# Admin-only: /api/admin/ranking-settings
admin_rankings_bp = Blueprint("admin_rankings", __name__, url_prefix="/api/admin/ranking-settings")


@rankings_bp.get("")
def public_rankings():
    """Public rank order only -- no vote counts, no totals, no admin
    fields. Hidden entirely while rankings_visible is off."""
    settings = get_settings()

    if not settings.rankings_visible:
        response = jsonify(visible=False, message="Rankings are not available right now.")
    else:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        categories, generated_at = get_public_rankings(now)
        response = jsonify(visible=True, generated_at=_isoformat_utc(generated_at), categories=categories)

    # Short edge/browser cache -- the server-side cache (RANKINGS_CACHE_SECONDS)
    # is the real freshness control; this just saves repeat requests a round trip.
    response.headers["Cache-Control"] = "public, max-age=30"
    return response


@admin_rankings_bp.get("")
@admin_required
def get_ranking_settings():
    return jsonify(rankings_visible=get_settings().rankings_visible)


@admin_rankings_bp.patch("")
@admin_required
def patch_ranking_settings():
    data = request.get_json(silent=True) or {}

    if "rankings_visible" not in data:
        return jsonify(error="rankings_visible is required"), 400

    new_value = data["rankings_visible"]
    if not isinstance(new_value, bool):
        return jsonify(error="rankings_visible must be a boolean"), 400

    settings = get_settings()
    if new_value != settings.rankings_visible:
        log_audit(
            "ranking_settings.update", "voting_settings", settings.id,
            {"rankings_visible": {"before": settings.rankings_visible, "after": new_value}},
            admin_id=g.admin_id,
        )
        settings.rankings_visible = new_value
        db.session.commit()

    return jsonify(rankings_visible=settings.rankings_visible)
