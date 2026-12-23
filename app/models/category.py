from datetime import datetime, timezone

from app.extensions import db


class Category(db.Model):
    """An award category, e.g. 'A' for 'Youth Leader of the Year'."""

    __tablename__ = "categories"

    # Setting the charset/collation here (not just at the database level) means
    # it's recorded in the migration, so it's explicit and reproducible, and it
    # works the same on MariaDB and MySQL since both use the "mysql" dialect
    # via PyMySQL.
    __table_args__ = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"}

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)

    # One to three letters (A-Z) used to label the category, e.g. in ballots.
    code_letter = db.Column(db.String(3), nullable=False, unique=True)

    description = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    # A test category and its nominees are invisible to the public and to
    # every real vote total -- see app/services/tallies.py and
    # docs/TEST_CATEGORY.md. Never flip this on a category that already
    # has transactions without confirm_exclude_votes, and never flip it
    # back off once it has any (see app/services/categories.py).
    is_test = db.Column(db.Boolean, nullable=False, default=False)

    # Two-step public results release for this category: "hidden" (the
    # default -- nothing shown), "public" (the 60% public-vote share only),
    # "final" (adds the 40% committee share -- see
    # app/services/results_release.py and app/routes/results.py). Replaces
    # the old single voting_settings.final_results_published switch, which
    # released every category at once.
    results_stage = db.Column(db.Enum("hidden", "public", "final", name="results_stage"), nullable=False, default="hidden")

    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    def to_dict(self):
        """Convert the model into a plain dict so it can be returned as JSON."""
        return {
            "id": self.id,
            "name": self.name,
            "code_letter": self.code_letter,
            "description": self.description,
            "is_active": self.is_active,
            "is_test": self.is_test,
            "results_stage": self.results_stage,
            "created_at": self.created_at.isoformat(),
        }

    def to_viewer_dict(self):
        """Minimal representation for the read-only viewer role: no
        is_test (test categories aren't listed at all) and no vote data."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
        }
