from datetime import datetime, timezone

from app.extensions import db


class RankingsCache(db.Model):
    """Cached payload for the public rankings endpoint.

    One row per cache_key (currently only one key is ever used -- see
    PUBLIC_RANKINGS_CACHE_KEY in app/services/rankings.py). Kept as a table
    rather than in-process memory so the cache survives across worker
    processes and restarts.
    """

    __tablename__ = "rankings_cache"
    __table_args__ = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}

    id = db.Column(db.Integer, primary_key=True)
    cache_key = db.Column(db.String(50), nullable=False, unique=True)
    payload = db.Column(db.JSON, nullable=False)
    generated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
