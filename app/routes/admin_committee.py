from flask import Blueprint, jsonify, request

from app.auth_utils import admin_required
from app.services.committee_scoring import (
    active_committee_members,
    compute_committee_scoring,
    member_progress,
    settings_dict,
    update_committee_settings,
)

# Admin-only: /api/admin/committee-results, /api/admin/committee-settings.
admin_committee_bp = Blueprint("admin_committee", __name__, url_prefix="/api/admin")


@admin_committee_bp.get("/committee-results")
@admin_required
def committee_results():
    """Every member's individual score, per category and nominee -- admin
    only. A committee member never sees this (see app/routes/committee.py,
    which only ever returns g.admin_id's own score)."""
    members_by_id = {member.id: member.name for member in active_committee_members()}
    scoring = compute_committee_scoring()

    categories_payload = []
    for entry in scoring:
        category = entry["category"]
        nominees_payload = []
        for item in entry["nominees"]:
            nominee = item["nominee"]
            scores = [
                {"member_id": member_id, "member_name": members_by_id.get(member_id, "?"), "score": score}
                for member_id, score in item["member_scores"].items()
            ]
            scores.sort(key=lambda row: row["member_name"])
            nominees_payload.append({
                "nominee_id": nominee.id,
                "code": nominee.code,
                "full_name": nominee.full_name,
                "public_percent": item["public_percent"],
                "committee_average": item["committee_average"],
                "score_count": item["score_count"],
                "committee_share_percent": item["committee_share_percent"],
                "final_percent": item["final_percent"],
                "rank": item["rank"],
                "scores": scores,
            })

        categories_payload.append({
            "id": category.id,
            "name": category.name,
            "complete": entry["complete"],
            "missing_members": [
                {"id": member.id, "name": member.name} for member in entry["missing_members"]
            ],
            "results_stage": category.results_stage,
            "can_release_final": entry["complete"],
            # A category left on "final" that's since become incomplete
            # (a nominee or member changed after release) -- the public
            # side already falls back to hidden for it on its own.
            "results_stage_warning": category.results_stage == "final" and not entry["complete"],
            "nominees": nominees_payload,
        })

    members_payload = [
        {"member_id": member_id, "name": progress["name"], "scored": progress["scored"], "total": progress["total"]}
        for member_id, progress in member_progress().items()
    ]

    return jsonify(categories=categories_payload, members=members_payload)


@admin_committee_bp.get("/committee-settings")
@admin_required
def get_committee_settings():
    return jsonify(settings_dict())


@admin_committee_bp.patch("/committee-settings")
@admin_required
def patch_committee_settings():
    data = request.get_json(silent=True) or {}

    try:
        update_committee_settings(scoring_locked=data.get("scoring_locked"))
    except ValueError as error:
        return jsonify(error=str(error)), 400

    return jsonify(settings_dict())
