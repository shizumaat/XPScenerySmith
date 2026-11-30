"""THE MEMORY GOVERNOR — pauses and resumes the app's own running airport
builds so that what they hold stays inside the machine's room (#2307;
owner RULINGS 2026-11-30g, "Yes, pause if needed").

The plan (``O4_Machine_Plan``) starts builds on recorded guesses; the
governor, a poll every couple of seconds in the process that runs the
builds' tiles, grants the room nobody holds to their GROWTH, the longest
build first.  A build whose growth over the next :data:`LOOK_S` does not
fit is asked to pause at its next safe point (``O4_Machine_Pause``) and
goes on as soon as it fits again.  A build that is not growing is never
paused: it ends, and gives its memory back.

* Every build asked to pause and none can grow: the one with the least
  memory left to grow goes on ALONE, and nothing else is admitted until
  another can.  None is ever restarted.
* Memory pressure (the kernel's ``warn`` or ``critical``): the growers
  pause and nothing new is admitted.
* Only builds of this session, and only the app's: X-Plane, other
  programs, lanes and captures are never asked.

The request is one ledger record (``O4_Machine_Memory.ask_pause``) locked
by this process and stamped at each poll: a governor that dies, hangs or
quits asks nothing, and its builds go on.  Where the platform says no
footprint (Windows, Linux) there is no governor and no plan: the flat
admission stands alone."""
from __future__ import annotations

import contextlib
import os

import O4_Machine_Memory as _MEM
import O4_Machine_Plan as _PLAN
import O4_Machine_Slots as _SLOTS
import O4_Parallel_Utils as _PU

__all__ = ["EPS_GB", "Governor", "LOOK_S"]

#: the growth a build must have room for to go on: two polls.  A longer
#: look (or one that adds a build's time to its next safe point) holds the
#: run back far more than it keeps free: the 2026-11-27 run in 1436 s at 4,
#: 1936 s and more at 34, for 1 GB less held (``test_machine_plan_replay``).
#: What a build grows between two safe points is the headroom's to take.
LOOK_S = 4.0
#: growth under this over ``LOOK_S`` is none
EPS_GB = 0.05


def _decide(rows, free_gb: float, pressed: bool, alone: str = "") -> tuple:
    """``(ids to pause, alone, hold)`` for the running builds ``rows``
    (``O4_Machine_Plan``'s rows, with ``parked``) and ``free_gb`` the room
    none of them holds.  ``alone``: the one that went on alone so far."""
    paused, free = [], max(0.0, free_gb)
    for row in sorted(rows, key=_PLAN._order):
        grows = max(0.0, _PLAN.expected(row, LOOK_S) - row["held"])
        if grows > EPS_GB and (pressed or grows > free + 1e-9):
            paused.append(row)
            if not row.get("parked"):      # it grows until its safe point
                free = max(0.0, free - grows)
        else:
            free = max(0.0, free - grows)
    ids = {row["id"] for row in paused}
    if rows and len(paused) == len(rows):
        if alone not in ids:
            alone = min(rows, key=lambda r: (_PLAN.left(r), r["id"]))["id"]
        ids.discard(alone)
    else:
        alone = ""
    return ids, alone, bool(rows) and (pressed or bool(alone))


def _governs() -> bool:
    """May this process pause builds: the app's session, gated, on a
    platform that says what a process holds?"""
    return (_MEM.role() == "app" and not os.environ.get(_SLOTS.ENV_UNGATED)
            and _PU.process_footprint_gigabytes(os.getpid()) is not None)


class Governor:
    """The governor of one run (module doc)."""

    def __init__(self) -> None:
        self._request = None               # the ledger record, held
        self._turn = None                  # the session's governor lock
        self._alone = ""
        #: what the builds that are parked now are: ``{id: row}``
        self.parked: dict = {}
        #: tiles every running build of which is parked
        self.tiles: frozenset = frozenset()

    def poll(self) -> None:
        """Read the machine, decide, and state the request."""
        if not _governs():
            return
        if not self._my_turn():
            self._show([r for r in _MEM.snapshot().builds if r["begun"]], False)
            return
        with _MEM.admission():             # one reading, nothing between
            snap = _MEM.snapshot()
            rows = [r for r in snap.builds if r["begun"]]
            pressed = snap.pressure in ("warn", "critical")
            asked, self._alone, hold = _decide(
                rows, _free_room(snap), pressed, self._alone)
            self._request = _MEM.ask_pause(self._request, asked, hold)
        self._show(rows, hold)

    def _my_turn(self) -> bool:
        """ONE governor a session (a second run in it, a flight's): two
        would each leave another build to go on alone, and ask all."""
        if self._turn is None:
            try:
                os.makedirs(_MEM.ledger_dir(), exist_ok=True)
                self._turn = _SLOTS.try_os_lock(self._lock_path())
            except OSError:
                self._turn = None
        return self._turn is not None

    @staticmethod
    def _lock_path() -> str:
        return os.path.join(_MEM.ledger_dir(),
                            "governor-%s.lock" % _MEM.session_id())

    def _show(self, rows, hold: bool) -> None:
        parked = {r["id"]: r for r in rows if r["parked"]}
        self._say(parked, {r["id"] for r in rows}, hold)
        self.parked = parked
        tiles = {r["tile"] for r in rows if r["tile"]}
        self.tiles = frozenset(t for t in tiles if all(
            r["parked"] for r in rows if r["tile"] == t))

    def _say(self, parked: dict, running: set, hold: bool) -> None:
        """One line for each build that pauses or goes on."""
        for i in sorted(set(parked) - set(self.parked)):
            _MEM._say("Machine memory: the build of %s is paused until it "
                      "has room (%d of %d running builds%s)." % (
                          parked[i]["icao"], len(parked), len(running),
                          "; nothing new starts" if hold else ""))
        for i in sorted((set(self.parked) - set(parked)) & running):
            _MEM._say("Machine memory: the build of %s goes on."
                      % self.parked[i]["icao"])

    def close(self) -> None:
        """No build is asked to pause any more."""
        request, self._request = self._request, None
        if request is not None:
            request.release()
        turn, self._turn = self._turn, None
        if turn is not None:
            with contextlib.suppress(OSError):   # Windows: an open file
                os.remove(self._lock_path())
            _SLOTS.release_os_lock(turn)
        self.parked, self.tiles = {}, frozenset()


def _free_room(snap: "_MEM.Snapshot") -> float:
    """The room the running builds may still grow into: free memory less
    what is kept free, X-Plane's room and what everything else booked."""
    return (snap.free_gb - _SLOTS.headroom_gigabytes() - _MEM.BUDGET["guard_gb"]
            - _MEM._xplane_reserve(snap) - snap.unplanned_gb)
