from datetime import datetime, timezone

from app.extensions import db


class CommitteeScore(db.Model):
    """One committee member's score (0-10) for one nominee.

    A 0 is a real score -- it means "I do not want to score this nominee"
    and counts in the average like any other value. There is no "skipped"
    state: every active member is expected to score every active nominee.
    UNIQUE(member_id, nominee_id) means a member can only ever have one
    score per nominee -- scoring again is an update, not a new row.
    """

    __tablename__ = "committee_scores"
    __table_args__ = (
        db.CheckConstraint("score >= 0 AND score <= 10", name="ck_committee_scores_score_range"),
        db.UniqueConstraint("member_id", "nominee_id", name="uq_committee_scores_member_nominee"),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    id = db.Column(db.Integer, primary_key=True)
    member_id = db.Column(db.Integer, db.ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False)
    nominee_id = db.Column(
        db.Integer, db.ForeignKey("nominees.id", ondelete="RESTRICT"), nullable=False, index=True,
    )

    score = db.Column(db.SmallInteger, nullable=False)

    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    member = db.relationship("AdminUser")
    nominee = db.relationship("Nominee")
