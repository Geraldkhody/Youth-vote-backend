from flask import Blueprint, g, jsonify, request

from app.auth_utils import committee_required
from app.models.voting_settings import get_settings
from app.services.committee_scoring import (
    compute_committee_scoring,
    scoreable_nominee,
    upsert_committee_score,
    validate_score_value,
)

# Committee-only: a "committee" token can reach only these routes (see
# @committee_required) -- never /api/viewer or /api/admin.
committee_bp = Blueprint("committee", __name__, url_prefix="/api/committee")


@committee_bp.get("/categories")
@committee_required
def list_categories():
    """Real categories with active nominees, each nominee's public percent
    (never a vote count or amount) and this member's OWN score only --
    never another member's score. Nominees are listed in code order, not
    rank order, so the combined-score ranking is never implied here."""
    settings = get_settings()
    scoring = compute_committee_scoring()

    categories_payload = []
    for entry in scoring:
        category = entry["category"]
        nominees_payload = []
        scored_count = 0
        for item in entry["nominees"]:
            nominee = item["nominee"]
            my_score = item["member_scores"].get(g.admin_id)
            if my_score is not None:
                scored_count += 1
            nominees_payload.append({
                "nominee_id": nominee.id,
                "code": nominee.code,
                "full_name": nominee.full_name,
                "public_percent": item["public_percent"],
                "my_score": my_score,
            })
        nominees_payload.sort(key=lambda nominee_payload: nominee_payload["code"])

        categories_payload.append({
            "id": category.id,
            "name": category.name,
            "nominees": nominees_payload,
            "progress": {"scored": scored_count, "total": len(nominees_payload)},
        })

    return jsonify(categories=categories_payload, scoring_locked=settings.committee_scoring_locked)


@committee_bp.put("/scores/<int:nominee_id>")
@committee_required
def set_score(nominee_id):
    settings = get_settings()
    if settings.committee_scoring_locked:
        return jsonify(error="scoring is locked"), 409

    nominee = scoreable_nominee(nominee_id)
    if nominee is None:
        return jsonify(error="nominee not found"), 404

    data = request.get_json(silent=True) or {}
    score = data.get("score")
    try:
        validate_score_value(score)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    record = upsert_committee_score(g.admin_id, nominee_id, score)
    return jsonify(nominee_id=record.nominee_id, score=record.score)
