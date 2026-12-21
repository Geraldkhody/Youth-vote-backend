"""Viewer reporting: lets an admin set amounts to SUBTRACT from the real
totals shown to the viewer role's /api/viewer/tallies summary, and scales
the per-nominee vote counts in its table to match.

This never changes the real totals used by the admin tallies
(app/services/admin_tallies.py) or the public rankings
(app/services/rankings.py) -- it only changes what compute_viewer_tallies()
(app/services/viewer_tallies.py) reports to a viewer.
"""

from datetime import datetime, timezone

from app.models.voting_settings import get_settings
from app.extensions import db


def _naive_utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_viewer_reporting():
    return get_settings()


def update_viewer_reporting(enabled, subtract_votes=None, subtract_payments=None):
    """Update the viewer reporting figures. Raises ValueError for bad
    input: a non-integer or negative figure, or enabling without
    subtract_votes.

    Does NOT write an audit row -- these figures are a reporting choice,
    not a change to real votes/money, so they're deliberately left out of
    the audit log (see backend/CLAUDE.md).

    subtract_payments defaults to 0 when omitted, so by default the viewer
    sees the real payment count.
    """
    if not isinstance(enabled, bool):
        raise ValueError("enabled is required and must be true or false")

    settings = get_settings()

    if enabled:
        if subtract_votes is None:
            raise ValueError("subtract_votes is required when enabled is true")
        if not isinstance(subtract_votes, int) or isinstance(subtract_votes, bool) or subtract_votes < 0:
            raise ValueError("subtract_votes must be a non-negative integer")

        if subtract_payments is None:
            subtract_payments = 0
        if not isinstance(subtract_payments, int) or isinstance(subtract_payments, bool) or subtract_payments < 0:
            raise ValueError("subtract_payments must be a non-negative integer")

        settings.viewer_subtract_votes = subtract_votes
        settings.viewer_subtract_payments = subtract_payments

    settings.viewer_report_enabled = bool(enabled)
    settings.viewer_report_set_at = _naive_utc_now()

    db.session.commit()
    return settings
