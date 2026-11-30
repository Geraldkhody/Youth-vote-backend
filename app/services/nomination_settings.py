from datetime import datetime, timezone

from app.extensions import db
from app.services.audit import log_audit
from app.services.voting_settings import _parse_utc_datetime

# Sentinel for "this field wasn't sent in the PATCH at all" -- unlike
# vote_fee_cedis, None is a meaningful value here (it clears
# nominations_closes_at), so we can't use None as the "not provided" marker.
_UNSET = object()


def update_nomination_settings(settings, nominations_closed=_UNSET, nominations_closes_at=_UNSET, admin_id=None):
    """Update one or both nomination-closing fields on the settings row.

    Raises ValueError for bad input: a non-boolean nominations_closed, or a
    nominations_closes_at being set to a time that's already in the past.
    Pass None for nominations_closes_at to clear it.
    """
    changes = {}

    if nominations_closed is not _UNSET:
        if not isinstance(nominations_closed, bool):
            raise ValueError("nominations_closed must be true or false")
        if nominations_closed != settings.nominations_closed:
            changes["nominations_closed"] = {"before": settings.nominations_closed, "after": nominations_closed}
            settings.nominations_closed = nominations_closed

    if nominations_closes_at is not _UNSET:
        if nominations_closes_at is None:
            new_closes_at = None
        else:
            new_closes_at = _parse_utc_datetime(nominations_closes_at)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            if new_closes_at <= now:
                raise ValueError("nominations_closes_at must be in the future")

        if new_closes_at != settings.nominations_closes_at:
            changes["nominations_closes_at"] = {
                "before": settings.nominations_closes_at.isoformat() if settings.nominations_closes_at else None,
                "after": new_closes_at.isoformat() if new_closes_at else None,
            }
            settings.nominations_closes_at = new_closes_at

    if changes:
        settings.updated_by = admin_id
        log_audit("nomination_settings.update", "voting_settings", settings.id, changes, admin_id=admin_id)

    db.session.commit()
    return settings
