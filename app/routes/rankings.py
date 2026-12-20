from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from app.auth_utils import admin_required
from app.extensions import db
from app.models.voting_settings import _isoformat_utc, get_settings
from app.services.audit import log_audit
from app.services.rankings import build_public_categories, get_public_rankings

# Public: GET /api/rankings
rankings_bp = Blueprint("rankings", __name__, url_prefix="/api/rankings")

# Admin-only: /api/admin/ranking-settings
admin_rankings_bp = Blueprint("admin_rankings", __name__, url_prefix="/api/admin/ranking-settings")


@rankings_bp.get("")
def public_rankings():
    """Public rank order, plus each nominee's vote count ONLY when an
    admin has turned rankings_show_counts on, and each nominee's
    "percent" (share of its category's total, to one decimal place) ONLY when the percent switch
    (DB column rankings_show_levels) is on -- no totals, gaps or other admin
    fields regardless. Hidden entirely while rankings_visible is off,
    whatever the other two settings are."""
    settings = get_settings()

    if not settings.rankings_visible:
        response = jsonify(visible=False, message="Rankings are not available right now.")
    else:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        categories, generated_at = get_public_rankings(now)
        # Read the CURRENT settings on every request and strip here, so
        # turning either switch off stops counts/percent immediately without
        # waiting for the cache to expire, and turning one on needs no recompute.
        public_categories = build_public_categories(
            categories, settings.rankings_show_counts, settings.rankings_show_levels,
        )
        response = jsonify(
            visible=True,
            generated_at=_isoformat_utc(generated_at),
            show_counts=settings.rankings_show_counts,
            show_percent=settings.rankings_show_levels,
            categories=public_categories,
        )

    # Short edge/browser cache -- the server-side cache (RANKINGS_CACHE_SECONDS)
    # is the real freshness control; this just saves repeat requests a round trip.
    response.headers["Cache-Control"] = "public, max-age=30"
    return response


@admin_rankings_bp.get("")
@admin_required
def get_ranking_settings():
    settings = get_settings()
    return jsonify(
        rankings_visible=settings.rankings_visible,
        rankings_show_counts=settings.rankings_show_counts,
        rankings_show_percent=settings.rankings_show_levels,
    )


@admin_rankings_bp.patch("")
@admin_required
def patch_ranking_settings():
    data = request.get_json(silent=True) or {}

    if not any(key in data for key in ("rankings_visible", "rankings_show_counts", "rankings_show_percent")):
        return jsonify(error="rankings_visible, rankings_show_counts or rankings_show_percent is required"), 400

    settings = get_settings()
    changes = {}

    if "rankings_visible" in data:
        new_value = data["rankings_visible"]
        if not isinstance(new_value, bool):
            return jsonify(error="rankings_visible must be a boolean"), 400
        if new_value != settings.rankings_visible:
            changes["rankings_visible"] = {"before": settings.rankings_visible, "after": new_value}
            settings.rankings_visible = new_value

    if "rankings_show_counts" in data:
        new_value = data["rankings_show_counts"]
        if not isinstance(new_value, bool):
            return jsonify(error="rankings_show_counts must be a boolean"), 400
        if new_value != settings.rankings_show_counts:
            changes["rankings_show_counts"] = {"before": settings.rankings_show_counts, "after": new_value}
            settings.rankings_show_counts = new_value

    # rankings_show_percent is the API name; it's stored in the
    # rankings_show_levels DB column (see app/models/voting_settings.py).
    if "rankings_show_percent" in data:
        new_value = data["rankings_show_percent"]
        if not isinstance(new_value, bool):
            return jsonify(error="rankings_show_percent must be a boolean"), 400
        if new_value != settings.rankings_show_levels:
            changes["rankings_show_percent"] = {"before": settings.rankings_show_levels, "after": new_value}
            settings.rankings_show_levels = new_value

    if changes:
        log_audit("ranking_settings.update", "voting_settings", settings.id, changes, admin_id=g.admin_id)
        db.session.commit()

    return jsonify(
        rankings_visible=settings.rankings_visible,
        rankings_show_counts=settings.rankings_show_counts,
        rankings_show_percent=settings.rankings_show_levels,
    )
