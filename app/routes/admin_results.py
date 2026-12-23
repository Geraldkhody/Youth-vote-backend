from flask import Blueprint, g, jsonify, request

from app.auth_utils import admin_required
from app.models.category import Category
from app.services.results_release import bulk_set_stage, set_category_stage

# Admin-only: releasing (or hiding) a category's public results, one at a
# time or many at once. See app/services/results_release.py.
admin_results_bp = Blueprint("admin_results", __name__, url_prefix="/api/admin")


@admin_results_bp.patch("/categories/<int:category_id>/results-stage")
@admin_required
def patch_category_results_stage(category_id):
    data = request.get_json(silent=True) or {}
    stage = data.get("stage")

    category = Category.query.get(category_id)
    if category is None:
        return jsonify(error="category not found"), 404

    try:
        ok, detail = set_category_stage(category, stage, admin_id=g.admin_id)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    if not ok:
        return jsonify(error="category is not complete", **detail), 409

    return jsonify(id=category.id, name=category.name, results_stage=category.results_stage)


@admin_results_bp.post("/results-stage")
@admin_required
def post_bulk_results_stage():
    data = request.get_json(silent=True) or {}
    stage = data.get("stage")
    category_ids = data.get("category_ids")

    try:
        updated, skipped = bulk_set_stage(stage, category_ids, admin_id=g.admin_id)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    return jsonify(updated=updated, skipped=skipped)
