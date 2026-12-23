from flask import Blueprint, jsonify

from app.services.results_release import public_results_payload

# Public, no login required. Each category shows nothing until an admin
# releases it -- see categories.results_stage and
# PATCH /api/admin/categories/<id>/results-stage.
results_bp = Blueprint("results", __name__, url_prefix="/api/results")


@results_bp.get("")
def public_results():
    return jsonify(categories=public_results_payload())
