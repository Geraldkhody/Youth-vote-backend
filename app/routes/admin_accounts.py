from flask import Blueprint, jsonify, request

from app.auth_utils import admin_required
from app.services.committee_accounts import (
    create_account,
    deactivate_account,
    list_accounts,
    reactivate_account,
    reset_password,
)

# Admin-only account management for the "viewer" and "committee" roles --
# see app/services/committee_accounts.py for why this exists (there was
# no HTTP route for this before). "admin" accounts are out of scope.
admin_accounts_bp = Blueprint("admin_accounts", __name__, url_prefix="/api/admin/accounts")


@admin_accounts_bp.get("")
@admin_required
def list_accounts_route():
    role = request.args.get("role")
    try:
        accounts = list_accounts(role=role)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    return jsonify([account.to_dict() for account in accounts])


@admin_accounts_bp.post("")
@admin_required
def create_account_route():
    data = request.get_json(silent=True) or {}

    try:
        account = create_account(
            name=data.get("name"), email=data.get("email"),
            password=data.get("password"), role=data.get("role"),
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400

    return jsonify(account.to_dict()), 201


@admin_accounts_bp.post("/<int:account_id>/deactivate")
@admin_required
def deactivate_account_route(account_id):
    account = deactivate_account(account_id)
    if account is None:
        return jsonify(error="account not found"), 404
    return jsonify(account.to_dict())


@admin_accounts_bp.post("/<int:account_id>/reactivate")
@admin_required
def reactivate_account_route(account_id):
    account = reactivate_account(account_id)
    if account is None:
        return jsonify(error="account not found"), 404
    return jsonify(account.to_dict())


@admin_accounts_bp.post("/<int:account_id>/reset-password")
@admin_required
def reset_password_route(account_id):
    data = request.get_json(silent=True) or {}

    try:
        account = reset_password(account_id, data.get("password"))
    except ValueError as error:
        return jsonify(error=str(error)), 400

    if account is None:
        return jsonify(error="account not found"), 404
    return jsonify(account.to_dict())
