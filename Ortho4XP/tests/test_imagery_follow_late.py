"""#2320: a tier that lands late in flight is offered as a reload again,
after the spawn's own offer was taken (``o4_engine.imagery_follow_late``)."""
import O4_Imagery_Spawn as SPAWN
import pytest
from o4_engine import imagery_follow_late as LATE

QUIET = SPAWN.RELOAD_QUIET_S
ROWS = {"a": {"d": 1000.0, "load_size_m": 4000.0},
        "far": {"d": 900000.0, "load_size_m": 4000.0}}


@pytest.fixture
def late(monkeypatch):
    monkeypatch.setattr(LATE.INDEX, "distance_m", lambda row, lat, lon: row["d"])
    return LATE.LateSquares()


def test_a_late_square_in_view_is_due_once_and_one_left_behind_never(late):
    late.note("a", 0)
    late.note("far", 0)
    late.note("gone", 0)
    assert late.due(ROWS, 0, 0, 1000.0, False) == ["a"]
    assert late.due(ROWS, 0, 0, 1001.0, False) == []
    assert late.due(ROWS, 0, 0, 1000.0 + QUIET, False) == ["a"]


def test_nothing_is_offered_over_a_pending_offer(late):
    late.note("a", 0)
    assert late.due(ROWS, 0, 0, 1000.0, True) == []


def test_the_users_reload_shows_what_landed_and_a_later_landing_asks_again(late):
    late.note("a", 0)
    late.due(ROWS, 0, 0, 1000.0, True)
    assert late.due(ROWS, 0, 0, 1010.0, False) == []      # taken
    assert late.waiting == {}
    late.note("a", 1)
    assert late.due(ROWS, 0, 0, 1010.0 + QUIET - 1, False) == []
    assert late.due(ROWS, 0, 0, 1010.0 + QUIET, False) == ["a"]


def test_a_flight_load_and_the_finest_tier_leave_nothing_waiting(late):
    late.note("a", len(LATE.PLAN.CROSSING_S) - 1)
    assert late.due(ROWS, 0, 0, 1000.0, False) == []
    late.read_again()
    assert late.waiting == {}
