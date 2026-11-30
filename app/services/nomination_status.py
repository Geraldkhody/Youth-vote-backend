"""Nomination open/closed logic -- pure functions, no database access.

Takes a VotingSettings instance (which also holds the nomination-closing
fields) and a `now` so callers (and tests) control the current time
explicitly, instead of this module reaching for datetime.now() itself.
"""


def are_nominations_open(settings, now):
    """True only if nominations_closed is false AND either no closing time
    is set, or `now` is still before it."""
    if settings.nominations_closed:
        return False
    if settings.nominations_closes_at is not None and now >= settings.nominations_closes_at:
        return False

    return True


def nomination_state(settings, now):
    """One of "open", "closed", "closing_scheduled".

    "closing_scheduled" means nominations are still open but a future
    closing time has been set.
    """
    if not are_nominations_open(settings, now):
        return "closed"
    if settings.nominations_closes_at is not None:
        return "closing_scheduled"
    return "open"
