from flask import Blueprint, jsonify

from app.auth_utils import viewer_or_admin_required
from app.models.category import Category
from app.models.nomination import Nomination
from app.models.nominee import Nominee
from app.services.viewer_tallies import compute_viewer_tallies

# Read-only role. Every route here is a GET, protected by
# viewer_or_admin_required, and uses its own minimal to_viewer_dict()
# serializer -- never the admin ones (to_dict()) -- so a viewer can never
# receive a full phone number or a vote count.
viewer_bp = Blueprint("viewer", __name__, url_prefix="/api/viewer")


@viewer_bp.get("/nominations")
@viewer_or_admin_required
def list_viewer_nominations():
    nominations = Nomination.query.order_by(Nomination.created_at).all()
    return jsonify([nomination.to_viewer_dict() for nomination in nominations])


@viewer_bp.get("/nominations/<int:nomination_id>")
@viewer_or_admin_required
def get_viewer_nomination(nomination_id):
    nomination = Nomination.query.get(nomination_id)
    if nomination is None:
        return jsonify(error="nomination not found"), 404

    return jsonify(nomination.to_viewer_dict())


@viewer_bp.get("/nominees")
@viewer_or_admin_required
def list_viewer_nominees():
    nominees = Nominee.query.order_by(Nominee.code).all()
    return jsonify([nominee.to_viewer_dict() for nominee in nominees])


@viewer_bp.get("/nominees/<int:nominee_id>")
@viewer_or_admin_required
def get_viewer_nominee(nominee_id):
    nominee = Nominee.query.get(nominee_id)
    if nominee is None:
        return jsonify(error="nominee not found"), 404

    return jsonify(nominee.to_viewer_dict())


@viewer_bp.get("/categories")
@viewer_or_admin_required
def list_viewer_categories():
    """Non-test categories only -- a test category isn't listed at all."""
    categories = Category.query.filter_by(is_test=False).order_by(Category.name).all()
    return jsonify([category.to_viewer_dict() for category in categories])


@viewer_bp.get("/tallies")
@viewer_or_admin_required
def get_viewer_tallies():
    return jsonify(compute_viewer_tallies())
