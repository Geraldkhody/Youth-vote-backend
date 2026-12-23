from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


class AdminUser(db.Model):
    """An admin account used to log in and review nominations."""

    __tablename__ = "admin_users"
    __table_args__ = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True)

    # Never store (or return) the plain password -- only this hash.
    password_hash = db.Column(db.String(255), nullable=False)

    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # "admin" can do everything today's admin routes allow. "viewer" is
    # read-only: @admin_required (app/auth_utils.py) rejects it on every
    # admin route, and it only has access to the read-only /api/viewer
    # routes via @viewer_or_admin_required. "committee" is deny-by-default
    # too: @committee_required only allows it on /api/committee routes --
    # it can't reach /api/viewer or /api/admin, and an "admin" token can't
    # score (see app/services/committee_scoring.py). Defaults to "admin"
    # so every existing admin user keeps working exactly as before.
    role = db.Column(db.Enum("admin", "viewer", "committee", name="admin_role"), nullable=False, default="admin")

    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "email": self.email,
            "is_active": self.is_active,
            "role": self.role,
            "created_at": self.created_at.isoformat(),
        }
