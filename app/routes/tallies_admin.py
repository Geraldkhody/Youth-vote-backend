from flask import Blueprint, jsonify, request

from app.auth_utils import admin_required
from app.services.admin_tallies import compute_admin_tallies

admin_tallies_bp = Blueprint("admin_tallies", __name__, url_prefix="/api/admin")


@admin_tallies_bp.get("/tallies")
@admin_required
def get_admin_tallies():
    """Live, never-cached vote/payment tallies for every category, plus a
    data-integrity check. ?include_test=1 also shows test categories,
    flagged with is_test true."""
    include_test = (request.args.get("include_test") or "0") == "1"
    return jsonify(compute_admin_tallies(include_test=include_test))
