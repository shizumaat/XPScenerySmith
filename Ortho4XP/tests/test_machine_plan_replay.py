"""#2307 / #2159: THE RUN OF ``test_machine_wait_replay`` UNDER THE PLAN AND
THE GOVERNOR (``O4_Machine_Plan.starts`` / ``O4_Machine_Governor._decide``,
the shipped functions).  The machine is simulated in steps of
:data:`STEP_S`: a build grows linearly to its peak over its first half,
pauses only at a SAFE POINT (every ``safe_s`` of its work), and loses no
work: none is ever restarted (RULINGS 2026-11-30g).  The gate reads what it
reads on the machine: the trees' sizes and their growth over the last
steps, never the truth ahead."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import O4_Machine_Governor as GOVERNOR  # noqa: E402
import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Machine_Plan as PLAN  # noqa: E402
import test_machine_wait_replay as _RUN  # noqa: E402

RUN, ROOM, SLOTS = _RUN.RUN, _RUN.ROOM, _RUN.SLOTS
STEP_S = 2
#: seconds of work between two safe points of a simulated build
SAFE_S = 10


class _Build:
    def __init__(self, i, tile, at, seconds, peak, error, known):
        self.id, self.tile, self.at = "%04d" % i, tile, at
        self.seconds, self.peak, self.error = seconds, error * peak, error
        points = [[0, 0.3], [seconds / 2.0, peak], [seconds, peak]]
        self.job = {"id": self.id, "est": float(seconds),
                    "points": points if known else [],
                    "gb": _RUN._recorded(peak, seconds) if known
                    else _RUN._cold(peak, seconds)}
        self.begun = self.end = None
        self.work, self.parked, self.asked = 0.0, False, False
        self.past: list = []
        self.waits, self.rests, self.longest = False, 0, 0

    def states(self):
        """Does the build state something and wait for an answer now?"""
        return False

    def idle(self, seconds):
        """A pause of ``seconds`` passes."""

    def holds(self):
        return 0.3 + (self.peak - 0.3) * min(1.0, 2.0 * self.work / self.seconds)

    def row(self):
        back = self.past[-4:]              # (work, held) of the last polls
        rate = 0.0
        if len(back) > 1 and back[-1][0] > back[0][0]:
            rate = (back[-1][1] - back[0][1]) / (back[-1][0] - back[0][0])
        return dict(self.job, w=self.work, held=self.holds(), rate=rate,
                    parked=self.parked, tile=self.tile, begun=True,
                    parked_s=float(self.rests))


def replay(run=RUN, error=1.0, known=True, room=ROOM, safe_s=SAFE_S,
           governor=True, squeeze=lambda now: 0.0, make=_Build):
    jobs = []
    for tile, (at, builds) in enumerate(run):
        for seconds, peak in builds:
            jobs.append(make(len(jobs), tile, at, seconds, peak, error, known))
    now, worst, alone, stalled, live = 0, 0.0, "", 0, []
    guard, polls, alone_s = MEMORY.BUDGET["guard_gb"], 0, 0
    hold = False
    while any(b.end is None for b in jobs):
        assert now < 30_000, "the run never ends"
        for b in [b for b in live if b.work >= b.seconds]:
            live.remove(b)
            b.end = now
        pending = [b for b in jobs if b.begun is None and b.at <= now]
        base = float(len({b.tile for b in live} | {b.tile for b in pending}))
        limit = room - guard - base - squeeze(now)
        if pending and not hold and now % (2 * STEP_S) == 0:
            ids = PLAN.starts([b.row() for b in live],
                              [b.job for b in pending], limit, SLOTS)
            if not ids and not live:
                ids = [min((b.job for b in pending), key=PLAN._order)["id"]]
            for b in pending:
                if b.id in ids:
                    b.begun = now
                    live.append(b)
        if governor:
            rows = [b.row() for b in live]
            asked, alone, hold = GOVERNOR._decide(
                rows, limit - sum(r["held"] for r in rows), False, alone)
            alone_s += STEP_S if alone else 0
            for b in live:
                b.asked = b.id in asked
        worst = max(worst, base + sum(b.holds() for b in live))
        for b in live:
            if b.parked and not b.asked:
                b.parked = False
            elif b.asked and not b.parked and (b.work % safe_s < STEP_S
                                               or b.waits):
                b.parked = True
            elif b.states():               # it waits for the next decision
                b.parked = b.waits = True
            if b.parked:
                stalled += STEP_S
                b.rests += STEP_S
                b.longest = max(b.longest, b.rests)
                b.idle(STEP_S)
                continue
            b.waits, b.rests = False, 0
            b.past.append((b.work, b.holds()))
            b.work += STEP_S
        now += STEP_S
        polls += 1
    waits = [b.begun - b.at for b in jobs]
    return {"held": round(worst, 1), "wall": now, "stalled": stalled,
            "alone": alone_s, "longest wait": max(waits),
            "longest pause": max(b.longest for b in jobs)}


AT_ZERO = [(0, builds) for _at, builds in RUN]
REVERSED = [(at, builds) for (at, _), (_, builds) in zip(RUN, RUN[::-1], strict=True)]


@pytest.mark.parametrize("arm", (
    dict(error=0.8), {}, dict(error=1.3), dict(known=False),
    dict(run=REVERSED), dict(run=AT_ZERO), dict(run=REVERSED, error=1.3)))
def test_the_recorded_run_stays_inside_the_room(arm):
    got = replay(**arm)
    assert got["held"] <= ROOM and got["alone"] == 0


@pytest.mark.parametrize("arm", (
    dict(known=False, error=1.3), dict(run=AT_ZERO, error=1.3),
    dict(run=AT_ZERO, known=False)))
def test_the_worst_guesses_pass_the_room_by_less_than_the_guard(arm):
    """Records wrong by 1.3 or none at all: what builds grow between two
    safe points is the guard's and the headroom's to take."""
    assert replay(**arm)["held"] <= ROOM + MEMORY.BUDGET["guard_gb"]


def test_no_order_starves_the_run():
    """Against one peak for life (2200 s) and every order of arrival."""
    assert replay()["wall"] < 1500
    assert replay(run=REVERSED)["wall"] < 1700
    assert replay(run=AT_ZERO)["wall"] < 1500


def test_without_the_governor_the_plan_overcommits():
    assert replay(known=False, error=1.3, governor=False)["held"] > ROOM + 5.0


def test_another_program_taking_memory_stalls_the_run_and_never_ends_it():
    """40 GB go to another program for ten minutes: builds pause, all work
    is kept, and the run ends."""
    got = replay(squeeze=lambda now: 40.0 if 300 <= now < 900 else 0.0)
    assert got["stalled"] > 0


def test_a_room_no_build_fits_runs_them_one_by_one():
    """No room for any growth at all: one goes on alone, to the end."""
    run = [(0, [(60, 8), (40, 6), (30, 4)])]
    got = replay(run=run, squeeze=lambda now: ROOM if now >= 10 else 0.0)
    assert got["alone"] > 0


def _row(i, held, **kw):
    return dict({"id": i, "est": 100.0, "points": [], "gb": 10.0, "w": 10.0,
                 "held": held, "rate": 1.0, "parked": False}, **kw)


def test_the_plan_reserves_the_largest_builds_moment():
    """A long build that fits only when a running one ends is not delayed
    by a short one that fits now and would still be there."""
    running = [dict(_row("run", 60.0, rate=0.0, est=100.0, w=0.0),
                    points=[[0, 60.0], [100, 60.0]])]
    big = {"id": "big", "est": 500.0, "gb": 80.0,
           "points": [[0, 80.0], [500, 80.0]]}
    late = {"id": "late", "est": 400.0, "gb": 30.0,
            "points": [[0, 30.0], [400, 30.0]]}
    small = {"id": "small", "est": 50.0, "gb": 30.0,
             "points": [[0, 30.0], [50, 30.0]]}
    assert PLAN.starts(running, [late, small, big], 100.0, 16) == ["small"]
    assert PLAN.starts(running, [late, small], 100.0, 16) == ["late"]


def test_a_build_past_its_record_scales_what_it_has_left():
    row = dict(_row("a", 13.0, rate=0.0, w=50.0),
               points=[[0, 10.0], [100, 20.0]])
    assert PLAN.left(row) == pytest.approx(7.0)
    row["held"] = 18.0                     # 1.2 times its record there
    assert PLAN.left(row) == pytest.approx(1.2 * 20.0 - 18.0)


def test_decide_grants_growth_to_the_longest_first():
    long, short = _row("long", 5.0, est=900.0), _row("short", 5.0)
    assert GOVERNOR._decide([short, long], 5.0, False) == ({"short"}, "", False)
    assert GOVERNOR._decide([short, long], 9.0, False)[0] == set()


def test_a_build_that_does_not_grow_is_never_paused():
    flat = _row("flat", 40.0, rate=0.0)
    assert GOVERNOR._decide([flat, _row("b", 5.0)], -20.0, True)[0] == {"b"}


def test_when_none_can_grow_the_least_left_goes_on_alone():
    rows = [_row("a", 2.0), _row("b", 9.0), _row("c", 4.0)]
    asked, alone, hold = GOVERNOR._decide(rows, 0.0, False)
    assert (asked, alone, hold) == ({"a", "c"}, "b", True)
    # it stays the one while it runs, and the hold ends with the shortage
    rows[2]["held"] = 9.9
    assert GOVERNOR._decide(rows, 0.0, False, "b")[1] == "b"
    assert GOVERNOR._decide(rows, 90.0, False, "b") == (set(), "", False)


def test_pressure_pauses_the_growers_and_holds_admission():
    rows = [_row("a", 2.0), _row("flat", 9.0, rate=0.0)]
    assert GOVERNOR._decide(rows, 50.0, True) == ({"a"}, "", True)
    assert GOVERNOR._decide([], 50.0, True) == (set(), "", False)


if __name__ == "__main__":                 # the arms, one line each
    for name, kw in (("x0.8", dict(error=0.8)), ("x1.0", {}),
                     ("x1.3", dict(error=1.3)), ("cold", dict(known=False)),
                     ("cold x1.3", dict(known=False, error=1.3)),
                     ("reversed", dict(run=REVERSED)),
                     ("all at 0", dict(run=AT_ZERO)),
                     ("reversed x1.3", dict(run=REVERSED, error=1.3)),
                     ("at 0 x1.3", dict(run=AT_ZERO, error=1.3)),
                     ("at 0 cold", dict(run=AT_ZERO, known=False)),
                     ("x1.0 no governor", dict(governor=False)),
                     ("x1.3 safe 30", dict(error=1.3, safe_s=30)),
                     ("x1.3 safe 60", dict(error=1.3, safe_s=60)),
                     ("cold x1.3 safe 60", dict(error=1.3, known=False, safe_s=60))):
        import time
        t = time.time()
        print("%-18s" % name, replay(**kw), "%.1f s" % (time.time() - t), flush=True)
