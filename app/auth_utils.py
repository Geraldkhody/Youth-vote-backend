from functools import wraps

from flask import current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.models.admin_user import AdminUser

# How long a login token stays valid. Admins have to log in again after this.
TOKEN_MAX_AGE_SECONDS = 2 * 24 * 60 * 60  # 7 days


def _serializer():
    # Signed with the app's SECRET_KEY, so a token can't be forged or
    # tampered with without knowing it. Stateless: nothing is stored in the
    # database, the signature itself is what makes it trustworthy.
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="admin-auth-token")


def generate_admin_token(admin_id):
    """Create a signed, timestamped token for an admin who just logged in.

    The frontend stores this (e.g. in localStorage) and sends it back as
    "Authorization: Bearer <token>" on every admin request, instead of
    relying on a session cookie -- cookies don't reliably cross from a
    Vercel-hosted frontend to this API on mobile browsers that block
    third-party cookies.
    """
    return _serializer().dumps(admin_id)


def get_current_admin_id():
    """Read and verify the admin id from the request's Authorization header.

    Returns None if the header is missing, malformed, expired, or the
    token's signature doesn't check out -- callers treat all of those the
    same way (not logged in).
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None

    token = auth_header[len("Bearer "):].strip()
    try:
        return _serializer().loads(token, max_age=TOKEN_MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return None


def get_current_admin():
    """Look up the full AdminUser row for the current request's token.

    Returns None under the same conditions as get_current_admin_id (no
    token, or an invalid/expired one), and also if the token is otherwise
    valid but the admin row it names no longer exists.
    """
    admin_id = get_current_admin_id()
    if admin_id is None:
        return None
    return AdminUser.query.get(admin_id)


def admin_required(view_func):
    """Decorator for routes that need a logged-in admin with role "admin".

    Verifies the bearer token from the Authorization header (set by
    /api/auth/login), stores the admin id on flask.g for the rest of the
    request -- e.g. log_audit() reads it from there -- and rejects anyone
    whose role isn't "admin" (e.g. a read-only "viewer") with 403. This is
    deny-by-default: every admin route, present or future, requires role
    "admin" unless it uses a different decorator instead.
    """

    @wraps(view_func)
    def wrapper(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            return jsonify(error="authentication required"), 401
        if admin.role != "admin":
            return jsonify(error="admin access required"), 403
        g.admin_id = admin.id
        return view_func(*args, **kwargs)

    return wrapper


def viewer_required(view_func):
    """Decorator for a route that only the read-only "viewer" role may
    use -- an "admin" token gets 403 here, the opposite of
    viewer_or_admin_required. Use this where a route is viewer-specific
    (e.g. its own document generator) and an admin already has an
    equivalent admin-only route.
    """

    @wraps(view_func)
    def wrapper(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            return jsonify(error="authentication required"), 401
        if admin.role != "viewer":
            return jsonify(error="viewer access required"), 403
        g.admin_id = admin.id
        return view_func(*args, **kwargs)

    return wrapper


def committee_required(view_func):
    """Decorator for the /api/committee routes: only role "committee" may
    use them -- an "admin" or "viewer" token gets 403, same deny-by-default
    shape as admin_required/viewer_required. Committee members never reach
    /api/viewer or /api/admin, and admins never reach /api/committee.
    """

    @wraps(view_func)
    def wrapper(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            return jsonify(error="authentication required"), 401
        if admin.role != "committee":
            return jsonify(error="committee access required"), 403
        g.admin_id = admin.id
        return view_func(*args, **kwargs)

    return wrapper


def any_role_required(view_func):
    """Decorator for a route any logged-in account may use, whatever its
    role -- today just GET /api/auth/me ("who am I"). Never use this for
    anything role-specific; every other route uses a role-checking
    decorator instead.
    """

    @wraps(view_func)
    def wrapper(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            return jsonify(error="authentication required"), 401
        g.admin_id = admin.id
        return view_func(*args, **kwargs)

    return wrapper


def viewer_or_admin_required(view_func):
    """Decorator for the read-only /api/viewer routes: accepts either
    role, "admin" or "viewer" -- but NOT "committee", which only ever
    uses @committee_required. Never use this on a route that writes
    anything -- a "viewer" must stay read-only everywhere.
    """

    @wraps(view_func)
    def wrapper(*args, **kwargs):
        admin = get_current_admin()
        if admin is None:
            return jsonify(error="authentication required"), 401
        if admin.role not in ("admin", "viewer"):
            return jsonify(error="admin or viewer access required"), 403
        g.admin_id = admin.id
        return view_func(*args, **kwargs)

    return wrapper
