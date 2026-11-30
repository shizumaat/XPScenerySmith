"""#2307 / #2159: THE WAITS OF A REAL MULTI-TILE RUN, REPLAYED THROUGH THE
GATE.  ``RUN`` is the app 1.0.590 run of 2026-11-27 20:41 (128 GB, 16
slots) as its build records hold it: for every tile when its airports
queued (seconds into the run), its own process, and each airport's build
seconds and peak gigabytes (its tile's recorded tree peak shared out, the
heartbeat's own reading where one exists).  That run's recorded slot waits
reached 886 s, and its log goes silent 21:01-21:10: the machine had
overcommitted, every live build's resident size was compressed to under a
few gigabytes, and the open builds' workers died.

The simulator steps the machine: a build grows linearly to its peak over
its first half.  The 1.0.590 gate reads what it read that evening — the
availability the heartbeats logged (:data:`LOGGED`) and resident sizes
that compression holds at :data:`COMPRESSED_GB` from
:data:`COMPRESSED_AFTER_S` on (the heartbeats' median) — the present one
footprints and the kernel's availability, which no resident page lowers.
Admission is the real one (``O4_Machine_Memory``)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Parallel_Utils as PU  # noqa: E402
import test_machine_memory_ledger as _LEDGER  # noqa: E402
from o4_engine import airport_time_model as ATM  # noqa: E402

HEADROOM, GIB, _as = _LEDGER.HEADROOM, _LEDGER.GIB, _LEDGER._as
machine = _LEDGER.machine

PHYSICAL, WIRED, SLOTS = 128.0, 9.0, 16
STEP_S = 10
#: (seconds into the run, percent available) of the run's heartbeats
LOGGED = [(0, 90), (60, 85), (120, 73), (180, 55), (240, 67), (300, 56),
          (360, 54), (420, 38), (480, 55), (540, 65), (600, 52), (660, 48),
          (720, 37), (780, 37), (840, 49), (900, 41), (960, 64), (1020, 40),
          (1080, 74), (1140, 82)]
COMPRESSED_GB, COMPRESSED_AFTER_S = 2.5, 150

#: (queued at, [(build seconds, peak GB)]) — longest first, as the driver
#: starts them
RUN = [
    (36, [(43, 8), (26, 4), (19, 3), (15, 3)]),
    (57, [(39, 8), (27, 3), (24, 3), (21, 3), (20, 3), (18, 2)]),
    (68, [(50, 9), (43, 6), (28, 4), (20, 3)]),
    (79, [(583, 12), (103, 3), (42, 3), (31, 2), (22, 2)]),
    (89, [(1300, 12), (34, 3), (33, 3), (26, 2), (22, 2)]),
    (112, [(900, 19), (81, 3), (48, 2), (37, 2), (35, 2), (35, 2)]),
    (119, [(539, 12), (195, 5), (97, 4), (54, 3), (50, 2), (49, 2), (46, 2)]),
    (138, [(94, 3), (85, 3), (54, 2), (33, 2), (26, 2), (22, 2)]),
    (167, [(1200, 36), (180, 6), (139, 5), (136, 9), (124, 16), (62, 2),
           (62, 2), (46, 2), (44, 2), (36, 2)]),
    (177, [(31, 2), (27, 2)]),
    (224, [(1141, 10), (748, 8), (701, 5), (386, 9), (211, 4), (206, 5),
           (180, 5), (160, 4), (127, 3), (119, 3), (100, 2), (100, 2),
           (100, 2), (100, 2), (100, 2), (67, 2)]),
    (265, [(46, 2), (25, 2)]),
]


def _logged_gigabytes(now):
    return 1.28 * [pct for at, pct in LOGGED if at <= now][-1]


class _Build:
    def __init__(self, pid, tile, seconds, peak, error):
        self.error = error
        self.pid, self.tile, self.seconds, self.peak = pid, tile, seconds, peak
        self.begun = self.slot = None

    def holds(self, now):
        done = (now - self.begun) / max(1.0, self.seconds)
        return 0.3 + (self.error * self.peak - 0.3) * min(1.0, 2.0 * done)


def _replay(machine, monkeypatch, *, resident, blind, decay, book, run=RUN,
            lent=False, error=1.0):
    """The waits of ``run`` under one gate, and the largest memory its
    builds held: ``resident`` reads trees by resident size and ``blind``
    the logged availability alone (both 1.0.590), ``decay`` lets
    topped-up leases come down, ``book(peak, seconds)`` is what a slot
    books, ``lent`` leaves a waiting step's lease uncounted, and every
    build truly peaks at ``error`` times what was recorded."""
    _as(monkeypatch, "A", "app")
    state = {"now": 0}
    tiles = {1000 + k: {"at": at, "queue": [
        _Build(10_000 + 100 * k + j, 1000 + k, s, p, error)
        for j, (s, p) in enumerate(builds)], "step": None}
        for k, (at, builds) in enumerate(run)}
    live: list = []

    def held():
        rows = {pid: 1.0 for pid, t in tiles.items() if t["step"]}
        rows.update({b.pid: b.holds(state["now"]) for b in live})
        return rows

    def table():
        build = {b.pid: b for b in live}
        rows = []
        for pid, gb in held().items():
            b = build.get(pid)
            if (resident and b is not None
                    and state["now"] - b.begun > COMPRESSED_AFTER_S):
                gb = min(gb, COMPRESSED_GB)
            rows.append((pid, b.tile if b else 1, int(gb * GIB), "python"))
        return rows

    monkeypatch.setattr(MEMORY, "_read_process_table", table)
    monkeypatch.setattr(PU, "available_ignores_resident", lambda: not blind)
    monkeypatch.setattr(
        PU, "machine_available_memory_gigabytes",
        lambda: (_logged_gigabytes(state["now"]) if blind
                 else PHYSICAL - WIRED))
    waits, worst = [], 0.0
    while any(t["queue"] or t["step"] for t in tiles.values()):
        assert state["now"] < 20_000, "the run never ends"
        for b in [b for b in live
                  if state["now"] - b.begun >= b.seconds]:
            live.remove(b)
            b.slot.release()
        for pid, t in tiles.items():
            if state["now"] < t["at"]:
                continue
            if t["step"] is None and t["queue"]:
                t["step"] = MEMORY.reserve(3.0, "vector step", pid=pid,
                                           step=True)
                if lent:                   # as O4_Machine_Slots.lend does
                    t["lent"] = MEMORY._write_record(
                        "l", MEMORY._body(0.0, pid=pid))
            refused = None                 # slot_gated_pool.run's order
            for b in list(t["queue"]):
                need = book(b.peak, b.seconds)
                if len(live) >= SLOTS:
                    break
                if refused is not None and need >= refused:
                    continue
                if not MEMORY.admits(need, HEADROOM, idle=not live).ok:
                    refused = need
                    continue
                t["queue"].remove(b)
                b.slot = MEMORY.reserve(need, "an airport", pid=pid)
                b.begun = state["now"]
                live.append(b)
                waits.append(b.begun - t["at"])
            if t["step"] is not None:
                if not decay:
                    t["step"].admitted_gb = t["step"].gigabytes
                t["step"].top_up(HEADROOM)
                if not t["queue"] and not any(b.tile == pid for b in live):
                    t["step"].release()
                    t["step"] = None
                    t.pop("lent", MEMORY.Reservation()).release()
        worst = max(worst, sum(held().values()))
        state["now"] += STEP_S
    return {"total": sum(waits), "longest": max(waits), "held": worst,
            "wall": state["now"]}


def _flat(_peak, _seconds):
    return 3.0


def _recorded(peak, _seconds):
    return 1.15 * peak


def _cold(_peak, seconds):
    return max(3.0, ATM.COLD_GB * seconds ** ATM.COLD_POWER)


OLD = dict(resident=True, blind=True, decay=False, book=_flat)
NEW = dict(resident=False, blind=False, decay=True, book=_recorded, lent=True)
#: what the machine can give builds: physical less wired and the headroom
ROOM = PHYSICAL - WIRED - HEADROOM


def test_phantom_bookings_made_the_recorded_waits(machine, monkeypatch):
    """The mechanism: under the recorded readings the 1.0.590 gate makes
    the run's recorded longest wait (886 s) — leases topped up while a
    tree grew, never lowered, and unseen growth once it was compressed.
    Lowering them alone takes it away, on the same readings."""
    old = _replay(machine, monkeypatch, **OLD)
    assert 700 <= old["longest"] <= 1000
    assert old["held"] > ROOM                  # and it overcommitted
    lowered = _replay(machine, monkeypatch, **dict(OLD, decay=True))
    assert lowered["longest"] < 0.5 * old["longest"]


@pytest.mark.parametrize("error", (0.8, 1.0, 1.3))
def test_the_recorded_run_stays_inside_the_machine(machine, monkeypatch,
                                                   error):
    """With recorded peaks the gate never lets that run hold more than the
    machine has for builds, though every build peaks at 0.8 or 1.3 times
    its record."""
    new = _replay(machine, monkeypatch, **dict(NEW, error=error))
    assert new["held"] <= ROOM
    assert new["total"] < 24057 / 2            # what the run recorded


@pytest.mark.parametrize("sees", (False, True))
def test_the_swap_out_captures_never_exceed_the_machine(machine, monkeypatch,
                                                        sees):
    """THE 2026-11-25 SWAP-OUT (71 processes, 217 GB): eight lanes' captures
    of 27 GB, one after another as the gate lets them, while the kernel's
    availability stays at 93 % whatever they hold.  Counting what they
    hold (``sees``) three run; without it every one was admitted."""
    _as(monkeypatch, "L", "lane")
    machine.free = 119.0
    monkeypatch.setattr(PU, "available_ignores_resident", lambda: sees)
    kept = []
    for k in range(8):
        _as(monkeypatch, "L%d" % k, "lane")
        machine.rss[2000 + k] = 0.1
        with MEMORY.admission():
            if not MEMORY.admits(27.0, HEADROOM).ok:
                break
            kept.append(MEMORY.reserve(27.0, "capture", pid=2000 + k))
        machine.rss[2000 + k] = 27.1           # it grew into all of it
    assert len(kept) == (3 if sees else 8)
    assert MEMORY.snapshot().free_gb >= HEADROOM or not sees
    for lease in kept:
        lease.release()


def test_eight_cold_captures_at_once_never_exceed_the_machine(
        machine, monkeypatch):
    """The swap-out's worst order: all ask before any has grown.  Every
    booking counts in full (an overlap credit would admit a fourth)."""
    machine.free = 119.0
    monkeypatch.setattr(PU, "available_ignores_resident", lambda: True)
    kept = []
    for k in range(8):
        _as(monkeypatch, "L%d" % k, "lane")
        machine.rss[2100 + k] = 0.1
        if MEMORY.admits(27.0, HEADROOM).ok:
            kept.append(MEMORY.reserve(27.0, "capture", pid=2100 + k))
    assert len(kept) == 3
    for lease in kept:
        lease.release()


def test_a_waiting_steps_lease_is_not_counted(machine, monkeypatch):
    """A vector step that only waits on its airports frees its idle lease;
    what its airports booked stays, and the lease is back after."""
    _as(monkeypatch, "A", "app")
    step = MEMORY.reserve(3.0, "vector step", step=True)
    slot = MEMORY.reserve(5.0, "an airport")
    assert MEMORY.snapshot().outstanding_gb == pytest.approx(8.0)
    waits = MEMORY.lent_step()
    assert MEMORY.snapshot().outstanding_gb == pytest.approx(5.0)
    waits.release()
    assert MEMORY.snapshot().outstanding_gb == pytest.approx(8.0)
    slot.release()
    step.release()


def test_a_build_another_tile_runs_waits_holding_nothing(tmp_path,
                                                         monkeypatch):
    import O4_Machine_Slots as GATE
    from auto_patch import driver
    path = tmp_path / "flight.lock"
    monkeypatch.setattr(driver, "_airport_flight_path", lambda t: str(path))
    assert not driver._flight_is_held({})
    fd = GATE.try_os_lock(str(path))
    assert driver._flight_is_held({})
    GATE.release_os_lock(fd)
    assert not driver._flight_is_held({})          # a dead holder's file


def test_a_topped_up_lease_comes_down_with_its_tree(machine, monkeypatch):
    _as(monkeypatch, "A", "app")
    machine.rss = {701: 1.0}
    lease = MEMORY.reserve(4.0, "vector step", pid=701)
    machine.rss[701] = 31.0
    assert lease.top_up(HEADROOM).ok and lease.gigabytes == pytest.approx(32.0)
    machine.rss[701] = 11.0                     # its airport ended
    assert lease.top_up(HEADROOM) is None
    assert lease.gigabytes == pytest.approx(12.0)
    machine.rss[701] = 1.0
    lease.top_up(HEADROOM)
    assert lease.gigabytes == pytest.approx(4.0)   # never under its admission
    lease.release()


def test_an_airport_books_its_recorded_peak(tmp_path, monkeypatch):
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: PHYSICAL)
    store = str(tmp_path)
    monkeypatch.setattr(ATM, "size_km", lambda icao: None)
    ATM.record("BBBB", 5000.0, store=store)        # no peak: its seconds
    assert ATM.booking_gigabytes("BBBB", store) == pytest.approx(
        _cold(0.0, 5000.0))
    ATM.record("BBBB", 30.0, store=store)          # a cached solve
    assert ATM.booking_gigabytes("BBBB", store) == pytest.approx(
        _cold(0.0, 5000.0))
    ATM.note_phases("AAAA", {"load": 1.0, "peak_gb": 10.0})
    ATM.record("AAAA", 60.0, store=store)
    ATM.record("AAAA", 2.0, store=store)         # a cached solve: no peak
    assert ATM.booking_gigabytes("AAAA", store) == pytest.approx(11.5)
    assert ATM._load("AAAA", store)[0]["phase_seconds"] == {"load": 1.0}
    ATM.note_phases("AAAA", {"load": 1.0, "peak_gb": 200.0})
    ATM.record("AAAA", 60.0, store=store)
    assert ATM.booking_gigabytes("AAAA", store) == pytest.approx(
        (PHYSICAL - HEADROOM) / 2.0)


def test_a_build_with_no_room_lets_a_smaller_one_start(monkeypatch):
    import concurrent.futures as futures

    import O4_Machine_Slots as GATE
    from auto_patch import slot_gated_pool
    asked, began = [], []
    room = {"big": 0}

    def take(n, gb=None, what=""):
        asked.append(gb)
        if gb > 10.0 and not room["big"]:
            return GATE.Held([])
        held = GATE.Held([])
        held._fds = ["fd"]
        held.release = lambda: None
        return held
    monkeypatch.setattr(GATE, "try_take", take)
    monkeypatch.setattr(GATE, "want_slot", lambda wants=True: None)
    monkeypatch.setattr(GATE, "note_memory_wait", lambda *a: None)

    def start(task):
        began.append(task)
        done = futures.Future()
        done.set_result(task)
        return None, done

    def finished(task, _future):
        room["big"] = room["big"] or task == 1.0
    slot_gated_pool.run([40.0, 36.0, 4.0, 1.0], width=1, start=start,
                        on_done=finished, teardown=lambda *a: None,
                        gb=float, poll_s=0.01)
    assert began == [4.0, 1.0, 40.0, 36.0]


if __name__ == "__main__":                 # the arms, one line each
    for name, arm in (("old", OLD), ("footprint", dict(OLD, resident=False)),
                      ("decay", dict(OLD, resident=False, decay=True)),
                      ("round 1", dict(NEW, lent=False)), ("cold", dict(NEW, book=_cold)),
                      ("new x0.8", dict(NEW, error=0.8)), ("new", NEW),
                      ("new x1.3", dict(NEW, error=1.3))):
        with pytest.MonkeyPatch.context() as mp:
            import tempfile
            m = _LEDGER.machine.__wrapped__(mp, Path(tempfile.mkdtemp()))
            print(name, _replay(m, mp, **arm))
