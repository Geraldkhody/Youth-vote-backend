"""Viewer reporting: lets an admin set starting figures that the viewer
role's /api/viewer/tallies summary shows, on top of the real new votes
counted after the moment those figures were set.

This never changes the real totals used by the admin tallies
(app/services/admin_tallies.py) or the public rankings
(app/services/rankings.py) -- it only changes what compute_viewer_tallies()
(app/services/viewer_tallies.py) reports to a viewer.
"""

from datetime import datetime, timezone

from app.extensions import db
from app.models.vote import Vote
from app.models.voting_settings import get_settings


def _naive_utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _highest_vote_id():
    """The highest real Vote.id that exists right now, or 0 if there are
    none yet -- used as the marker for "votes after this point count"."""
    highest = db.session.query(db.func.max(Vote.id)).scalar()
    return int(highest) if highest is not None else 0


def get_viewer_reporting():
    return get_settings()


def update_viewer_reporting(enabled, start_votes=None, start_amount_pesewas=None, start_payments=None):
    """Update the viewer reporting figures. Raises ValueError for bad
    input: a non-integer or negative figure, or enabling without all three
    figures.

    Does NOT write an audit row -- these figures are a reporting choice,
    not a change to real votes/money, so they're deliberately left out of
    the audit log (see backend/CLAUDE.md).

    Whenever enabled is True, the marker (viewer_after_vote_id,
    viewer_report_set_at) is refreshed to "now" -- so from this point on,
    only votes created after this call are added on top of the starting
    figures. If enabled is False, the stored figures are left as they are
    (just not used) -- no marker change needed.
    """
    if not isinstance(enabled, bool):
        raise ValueError("enabled is required and must be true or false")

    settings = get_settings()

    if enabled:
        for name, value in (
            ("start_votes", start_votes),
            ("start_amount_pesewas", start_amount_pesewas),
            ("start_payments", start_payments),
        ):
            if value is None:
                raise ValueError(f"{name} is required when enabled is true")
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")

        settings.viewer_start_votes = start_votes
        settings.viewer_start_amount_pesewas = start_amount_pesewas
        settings.viewer_start_payments = start_payments
        settings.viewer_after_vote_id = _highest_vote_id()
        settings.viewer_report_set_at = _naive_utc_now()

    settings.viewer_report_enabled = bool(enabled)

    db.session.commit()
    return settings
