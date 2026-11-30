"""#2307: THE REAL COLD RUN OF 2026-11-30 (lgovrun) AS A SIMULATOR ARM.
Four tiles, 28 airports, no records, a private room of 67 GB.  It peaked at
119.6 GB, paused 66 times, and builds sat parked up to 905 s at a constant
14.7 GB while 1.8-2.0 GB/s, the rate they had been stopped at, was still
counted as their growth.  Measured there: a build loads its tile's terrain
(4.24 GB at +49+002), then holds up to five times that within six seconds
(4.5 -> 22.0 GB at 2.9 GB/s, two builds at once), and about a minute later
14.7.  The airports' seconds and the other tiles' load sizes were not
recorded: :data:`COLD` fills them in from the estimates printed (LEMD
1361 s, KMCI 1102 s, CYSN 199 s) and the tree peaks."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import O4_Machine_Governor as GOVERNOR  # noqa: E402
import test_machine_plan_replay as SIM  # noqa: E402
from o4_engine import airport_time_model as ATM  # noqa: E402

ROOM = 67.0
LOAD_S, RAMP_GB_S, TOP_S = 8.0, 2.9, 45.0
#: (begins, [(seconds, (load, top, after) GB)])
COLD = [
    (0, [(150, (4.24, 32.8, 14.7)), (90, (4.24, 22.0, 14.7)),
         (60, (4.24, 22.0, 14.7)), (60, (4.24, 22.0, 14.7)),
         (80, (4.24, 19.7, 14.7)), (40, (4.24, 22.1, 14.7)),
         (30, (4.24, 4.6, 4.3)), (30, (4.24, 4.6, 4.3)), (30, (4.24, 4.6, 4.3))]),
    (4, [(680, (2.0, 9.2, 7.0))] + [(40, (2.0, 3.0, 2.5))] * 5),
    (8, [(190, (2.5, 13.1, 8.0)), (100, (2.5, 8.0, 6.0))]
     + [(50, (2.5, 5.0, 4.0))] * 5),
    (12, [(550, (2.8, 14.1, 9.0)), (190, (2.8, 8.0, 6.0)),
          (64, (2.8, 6.0, 5.0))] + [(30, (2.8, 4.0, 3.0))] * 3)]


class _Spiky(SIM._Build):
    """A build of the cold run; ``guarded`` False is the code it ran on."""

    guarded = True

    def __init__(self, i, tile, at, seconds, sizes, error, known):
        super().__init__(i, tile, at, seconds, sizes[1], error, known)
        self.load, self.top, self.later = sizes
        self.job = {"id": self.id, "est": float(seconds), "points": [],
                    "gb": SIM._RUN._cold(0.0, seconds)}
        if known:
            self.job["points"] = [[t, self.shape(t)] for t in
                                  (0, 8, 8, 14, 14 + TOP_S, 20 + TOP_S, seconds)]
        self.known, self.eased = known, 0.0
        if self.guarded and not known:
            self.job["reserve"] = ATM.COLD_LOAD_RATIO * self.load

    def shape(self, w):
        if w <= LOAD_S:
            return 0.3 + (self.load - 0.3) * w / LOAD_S
        up = LOAD_S + (self.top - self.load) / RAMP_GB_S
        if w <= up + TOP_S:
            return min(self.top, self.load + RAMP_GB_S * (w - LOAD_S))
        return self.later

    def holds(self):
        full = self.shape(self.work)
        return min(full, self.later) if self.eased >= 60.0 else full

    def idle(self, seconds):
        self.eased += seconds              # 22 -> 14.7 a minute into a pause

    def row(self):
        if not self.parked:
            self.eased = 0.0
        row = super().row()
        seen = max([held for _w, held in self.past] or [0.0])
        if seen >= 0.9 * row.get("reserve", 0.0) \
                or self.work > 2.0 * SIM.PLAN.JUMPS_WITHIN_S:
            row["reserve"] = 0.0           # it jumped, or it will not
        if not self.guarded:               # the rate it was stopped at stays
            row["parked"] = False
        return row


class _AsItRan(_Spiky):
    guarded = False


def run(make=_Spiky, known=False, **kw):
    return SIM.replay(run=COLD, make=make, known=known, room=ROOM, **kw)


def test_the_code_as_it_ran_makes_the_long_pauses_and_the_overshoot(monkeypatch):
    """Both defects, on the arm: without the reserve the builds jump past
    the room together, and a kept rate parks them for minutes."""
    old = run(make=_AsItRan)
    assert old["held"] > ROOM + 20.0
    assert old["longest pause"] > 300


def test_a_cold_run_stays_inside_the_room_and_moves():
    for safe_s in (2, 4, 10, 30):
        new = run(safe_s=safe_s)
        assert new["held"] <= ROOM + 2.0
        assert new["wall"] < 964           # the flat gate's wall of that run
        assert new["longest pause"] < 120


def test_a_recorded_run_with_the_same_jumps_stays_inside_the_room():
    """69.5 GB in a room of 34 to 59 on the code as it ran.  The one that
    goes on alone may pass the room (RULINGS 2026-11-30g)."""
    for safe_s in (2, 10):
        new = run(known=True, safe_s=safe_s)
        assert new["held"] <= ROOM + 6.0 and new["wall"] < 964


def test_a_parked_builds_rate_is_no_growth():
    row = SIM._row("a", 14.7, rate=1.9, parked=True)
    assert GOVERNOR._decide([row], 3.0, False)[0] == set()
    assert GOVERNOR._decide([dict(row, parked=False)], 3.0, False, "b")[1] == "a"


def test_a_parked_build_with_no_room_at_all_stays():
    rows = [SIM._row("a", 14.7, parked=True), SIM._row("b", 5.0, rate=0.0)]
    assert GOVERNOR._decide(rows, 1.0, False)[0] == {"a"}


def test_a_build_at_its_top_is_tried_again_not_held_for_ever():
    """22 GB held, all it was expected to hold, and nobody grows: after 30 s
    it goes on, though another build runs; never while much is over."""
    runs = SIM._row("a", 9.0, rate=0.0, est=900.0)
    top = SIM._row("b", 22.0, parked=True, parked_s=31.0)
    assert GOVERNOR._decide([runs, top], -0.8, False)[0] == set()
    assert GOVERNOR._decide([runs, dict(top, parked_s=5.0)], -0.8, False)[0] == {"b"}
    assert GOVERNOR._decide([runs, top], -9.0, False)[0] == {"b"}
    assert GOVERNOR._decide([dict(runs, rate=1.0), top], 5.0, False)[0] == {"b"}


def test_a_recorded_jump_is_counted_before_it_is_reached():
    row = SIM._row("a", 4.4, rate=0.1, w=7.0, est=200.0,
                   points=[[0, 4.4], [12, 4.4], [12, 22.0], [200, 14.7]])
    assert SIM.PLAN.expected(row, 4.0) == pytest.approx(22.0)
    slow = dict(row, points=[[0, 4.4], [200, 22.0]])
    assert SIM.PLAN.expected(slow, 4.0) < 6.0


if __name__ == "__main__":
    for name, kw in (("as it ran", dict(make=_AsItRan)), ("cold", {}),
                     ("cold safe 2", dict(safe_s=2)),
                     ("recorded", dict(known=True)),
                     ("recorded safe 2", dict(known=True, safe_s=2))):
        print("%-16s" % name, run(**kw))
