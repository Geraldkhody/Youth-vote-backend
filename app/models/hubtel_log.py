from datetime import datetime, timezone

from app.extensions import db


class HubtelLog(db.Model):
    """A raw record of requests Hubtel's Programmable Services sent us.

    This exists only to prove the stub endpoints work and to see Hubtel's
    real request shapes during the test period. It is NOT part of the
    permanent audit trail (see AuditLog for that) and must be reviewed and
    pruned before going live.
    """

    __tablename__ = "hubtel_logs"
    __table_args__ = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False)  # "interaction", "fulfillment", or "blocked"
    received_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    body = db.Column(db.JSON, nullable=True)
    response_status = db.Column(db.Integer, nullable=False)

    # The client IP this request appeared to come from -- see
    # app/services/hubtel.py's get_client_ip. Nullable because older rows
    # (before this column existed) won't have one. Long enough for an
    # IPv6 address.
    source_ip = db.Column(db.String(45), nullable=True)

    # Why the response we actually sent wasn't the normal one, e.g.
    # "handler exception: OperationalError" or "invalid response
    # replaced" -- set only by safe_handle_interaction (app/services/
    # ussd.py). Never contains a phone number, a name, or any other
    # request detail -- only the fixed short reason strings above.
    response_note = db.Column(db.String(120), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "received_at": self.received_at.isoformat(),
            "body": self.body,
            "response_status": self.response_status,
            "source_ip": self.source_ip,
            "response_note": self.response_note,
        }
