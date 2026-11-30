from datetime import datetime, timedelta, timezone

from app.models.voting_settings import VotingSettings
from app.services.nomination_status import are_nominations_open, nomination_state

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def _settings(**overrides):
    defaults = dict(nominations_closed=False, nominations_closes_at=None)
    defaults.update(overrides)
    return VotingSettings(**defaults)


def test_open_by_default():
    settings = _settings()
    assert nomination_state(settings, NOW) == "open"
    assert are_nominations_open(settings, NOW) is True


def test_closed_flag_closes_regardless_of_closes_at():
    settings = _settings(nominations_closed=True, nominations_closes_at=NOW + timedelta(days=1))
    assert nomination_state(settings, NOW) == "closed"
    assert are_nominations_open(settings, NOW) is False


def test_future_closes_at_is_open_but_closing_scheduled():
    settings = _settings(nominations_closes_at=NOW + timedelta(days=1))
    assert nomination_state(settings, NOW) == "closing_scheduled"
    assert are_nominations_open(settings, NOW) is True


def test_past_closes_at_is_closed():
    settings = _settings(nominations_closes_at=NOW - timedelta(hours=1))
    assert nomination_state(settings, NOW) == "closed"
    assert are_nominations_open(settings, NOW) is False


def test_exactly_at_closes_at_is_closed():
    settings = _settings(nominations_closes_at=NOW)
    assert nomination_state(settings, NOW) == "closed"
    assert are_nominations_open(settings, NOW) is False
