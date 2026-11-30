from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request

from app.auth_utils import admin_required
from app.models.nomination import Nomination
from app.models.voting_settings import _isoformat_utc, get_settings
from app.services.nomination_settings import _UNSET, update_nomination_settings
from app.services.nomination_status import are_nominations_open, nomination_state

# Public: GET /api/nominations/status
nomination_status_bp = Blueprint("nomination_status", __name__, url_prefix="/api/nominations")

# Admin-only: /api/admin/nomination-settings
admin_nomination_bp = Blueprint("admin_nomination", __name__, url_prefix="/api/admin")


@nomination_status_bp.get("/status")
def public_nomination_status():
    """Public nomination status. Only what a nominator needs to know -- no
    admin ids or other internal fields."""
    settings = get_settings()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    return jsonify(
        state=nomination_state(settings, now),
        is_open=are_nominations_open(settings, now),
        nominations_closes_at=_isoformat_utc(settings.nominations_closes_at),
    )


@admin_nomination_bp.get("/nomination-settings")
@admin_required
def get_nomination_settings():
    settings = get_settings()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pending_count = Nomination.query.filter_by(status="pending").count()

    return jsonify(
        nominations_closed=settings.nominations_closed,
        nominations_closes_at=_isoformat_utc(settings.nominations_closes_at),
        state=nomination_state(settings, now),
        pending_nominations_count=pending_count,
    )


@admin_nomination_bp.patch("/nomination-settings")
@admin_required
def patch_nomination_settings():
    data = request.get_json(silent=True) or {}

    try:
        settings = update_nomination_settings(
            get_settings(),
            nominations_closed=data.get("nominations_closed", _UNSET),
            nominations_closes_at=data.get("nominations_closes_at", _UNSET),
            admin_id=g.admin_id,
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pending_count = Nomination.query.filter_by(status="pending").count()

    return jsonify(
        nominations_closed=settings.nominations_closed,
        nominations_closes_at=_isoformat_utc(settings.nominations_closes_at),
        state=nomination_state(settings, now),
        pending_nominations_count=pending_count,
    )
