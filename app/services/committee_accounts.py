"""Account management for the non-admin AdminUser roles -- "viewer" and
"committee". There was no HTTP route for this before (viewer accounts
were only ever created with `flask create-admin --role viewer`); this
module is the first one, and it covers both roles the same way so viewer
account management doesn't stay CLI-only while committee gets routes.

"admin" accounts are out of scope here on purpose -- nothing here can
create, deactivate or reset the password of a role="admin" account.
"""

from app.extensions import db
from app.models.admin_user import AdminUser

MANAGED_ROLES = ("viewer", "committee")


def _require_managed_role(role):
    if role not in MANAGED_ROLES:
        raise ValueError(f"role must be one of {', '.join(MANAGED_ROLES)}")


def create_account(name, email, password, role):
    """Create a viewer or committee account. Raises ValueError for bad
    input, including an email already in use by ANY account (admin
    included -- email stays unique across the whole table)."""
    _require_managed_role(role)

    name = (name or "").strip()
    email = (email or "").strip().lower()

    if not name:
        raise ValueError("name is required")
    if not email:
        raise ValueError("email is required")
    if not password:
        raise ValueError("password is required")

    if AdminUser.query.filter_by(email=email).first() is not None:
        raise ValueError(f"email '{email}' is already in use")

    account = AdminUser(name=name, email=email, is_active=True, role=role)
    account.set_password(password)
    db.session.add(account)
    db.session.commit()
    return account


def list_accounts(role=None):
    """Every viewer/committee account, optionally filtered to one role.
    Never returns an "admin" row."""
    if role is not None:
        _require_managed_role(role)
        roles = [role]
    else:
        roles = list(MANAGED_ROLES)

    return AdminUser.query.filter(AdminUser.role.in_(roles)).order_by(AdminUser.name).all()


def _get_managed_account(account_id):
    """The AdminUser row for account_id, or None if it doesn't exist or
    isn't a viewer/committee account -- an admin row is never reachable
    through this module."""
    account = AdminUser.query.get(account_id)
    if account is None or account.role not in MANAGED_ROLES:
        return None
    return account


def deactivate_account(account_id):
    account = _get_managed_account(account_id)
    if account is None:
        return None
    account.is_active = False
    db.session.commit()
    return account


def reactivate_account(account_id):
    account = _get_managed_account(account_id)
    if account is None:
        return None
    account.is_active = True
    db.session.commit()
    return account


def reset_password(account_id, new_password):
    account = _get_managed_account(account_id)
    if account is None:
        return None
    if not new_password:
        raise ValueError("password is required")
    account.set_password(new_password)
    db.session.commit()
    return account
