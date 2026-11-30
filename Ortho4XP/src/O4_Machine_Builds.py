"""THE APP'S AIRPORT BUILDS ON THE MACHINE LEDGER (#2307, #2159).

Two records beside the slot's reservation, both dropped by the system with
the process that holds them:

* ``q`` — what a tile's queue would start next (:class:`Gate`): every
  tile's, so the plan starts the LONGEST waiting build of the whole run
  first, whichever tile it waits in;
* ``b`` — one running build (:class:`Running`, written by the build's own
  process once it holds its airport's flight): where it is in its record,
  how fast it grows, whether it is paused.

The plan answers only beside a live governor (``O4_Machine_Memory.Snapshot.
governed``); without one a queue takes slots as before.  A build asked to
pause waits at its next safe point (``O4_Machine_Pause``), and so do its
pool's workers (:func:`follow`, through :data:`O4_Machine_Memory.
ENV_BUILD`).  Standard library only; never raises into a build."""
from __future__ import annotations

import contextlib
import itertools
import os
import threading
import time

import O4_Build_Peaks as _PEAKS
import O4_Machine_Interrupt as _INTERRUPT
import O4_Machine_Memory as _MEM
import O4_Machine_Pause as _PAUSE
import O4_Machine_Plan as _PLAN
import O4_Machine_Slots as _SLOTS

__all__ = ["Gate", "Running", "follow", "peaks", "phase"]

#: seconds a ``b`` record stands between two statements of its build, and
#: a ``q`` record's stamp (``want_ttl_s`` old, its queue does not poll)
STATE_S = 2.0
#: seconds one answer of the plan serves a queue that could start nothing
ANSWER_S = 1.0

_SERIAL = itertools.count(1)
#: the phases (``engine_v2.V2_PHASE_KEYS``) after the ones seen to jump
_PAST_THE_JUMP = ("constraints", "solve", "emit")


# -- waiting ----------------------------------------------------------------

def _may_start(snap: "_MEM.Snapshot", queued: list) -> list:
    """The ids of ``queued`` that may start now, longest first
    (``O4_Machine_Plan.starts``): none while the governor holds admission
    or the pressure refuses this session."""
    if snap.hold or _MEM._pressure_refuses(snap):
        return []
    held = sum(r["held"] for r in snap.builds)
    room = (snap.free_gb - _SLOTS.headroom_gigabytes()
            - _MEM.BUDGET["guard_gb"] - _MEM._xplane_reserve(snap)
            - snap.unplanned_gb + held)
    return _PLAN.starts(snap.builds, queued, room, _SLOTS.session_capacity())


class Gate:
    """One tile's queue of airport builds: ``jobs`` maps a build's name
    (its slot's label) to what is known of it (``airport_time_model.job``;
    ``None``: nothing, and it is not planned)."""

    def __init__(self, jobs: dict, tile=()) -> None:
        self.jobs = {}
        for name, job in jobs.items():
            if job:
                self.jobs[name] = dict(job, tile=list(tile), id="%d-%d" % (
                    os.getpid(), next(_SERIAL)))
        self._record = None
        self._stated: tuple = ((), 0.0)
        self._answer: tuple = (0.0, [])
        #: the plan starts a build of this queue and no slot is free for it
        self.wants_slot = False

    def open(self) -> bool:
        """Does the plan answer for this queue now?"""
        return bool(self.jobs) and _MEM.role() == "app" \
            and not os.environ.get(_SLOTS.ENV_UNGATED) \
            and _MEM.snapshot().governed

    def wait(self, names) -> None:
        """State that the builds ``names`` (longest first) wait here."""
        jobs = [self.jobs[n] for n in names if n in self.jobs]
        ids = tuple(j["id"] for j in jobs)
        now = time.time()
        if self._record is not None and ids == self._stated[0] \
                and now - self._stated[1] < STATE_S:
            return
        if ids != self._stated[0]:
            self._answer = (0.0, [])
        self._stated = (ids, now)
        if self._record is not None and self._record.restate(jobs=jobs, since=now):
            return
        self._record = _MEM._write_record("q", _MEM._body(0.0, jobs=jobs)) \
            if jobs else None

    def take(self, name: str) -> "_SLOTS.Held":
        """The slot of build ``name`` when the plan starts it now."""
        job = self.jobs.get(name)
        self.wants_slot = False
        if job is None:
            return _SLOTS.Held([])
        if time.monotonic() - self._answer[0] < ANSWER_S \
                and job["id"] not in self._answer[1]:
            return _SLOTS.Held([])
        with _MEM.admission():             # plan and reserve as one
            snap = _MEM.snapshot()
            begun = {r["id"] for r in snap.builds}     # still in its queue's
            queued = [j for j in _MEM.waiting_builds() if j["id"] not in begun]  # record
            ids = _may_start(snap, queued)
            self._answer = (time.monotonic(), ids)
            if job["id"] in ids:
                return self._got(_SLOTS.try_take(1, gb=0.0, what=name), job, name)
            if snap.hold or snap.builds or not queued or job["id"] != min(
                    queued, key=_PLAN._order)["id"]:
                return _SLOTS.Held([])
            # nothing runs and the first of the plan does not fit: the
            # flat gate's progress rule decides (``O4_Machine_Memory``)
            return self._got(_SLOTS.try_take(1, gb=job["gb"], what=name), job, name)

    def _got(self, held: "_SLOTS.Held", job: dict, what: str) -> "_SLOTS.Held":
        """``held`` with the planned build ``job`` reserved on the ledger."""
        self.wants_slot = not held.count
        if held.count:
            if held._reservation is not None:
                held._reservation.release()
            held.gb = job["gb"]
            held._reservation = _MEM.reserve(job["gb"], what, build={
                k: v for k, v in job.items() if k != "starts"})
        return held

    def parked(self, name: str) -> bool:
        """Is the build ``name`` of this queue paused now?"""
        job = self.jobs.get(name) or {}
        return bool(_MEM._builds_stated().get(job.get("id"), {}).get("parked"))

    @staticmethod
    def ended(held: "_SLOTS.Held") -> None:
        """The build of ``held`` is done and its process is being ended: it
        is no plan's any more (its record would read as one just begun)."""
        if held._reservation is not None:
            held._reservation.restate(build=None, gb=0.0)

    def close(self) -> None:
        record, self._record = self._record, None
        if record is not None:
            record.release()


# -- running ----------------------------------------------------------------

_CURRENT: list = []                        # the build this process runs


def _asked(build: str):
    return lambda: build in _MEM.paused_builds()


def follow() -> None:
    """A pool worker of a build pauses with it (in its boot): at its tasks'
    safe points and, within a second, wherever they only compute."""
    build = os.environ.get(_MEM.ENV_BUILD, "")
    if not build:
        return
    asked = _asked(build)
    _PAUSE.serve(asked)
    _INTERRUPT.install()

    def watch() -> None:
        while True:
            time.sleep(_PEAKS.SAMPLE_S)
            with contextlib.suppress(Exception):
                if asked():
                    _INTERRUPT.kick()
    threading.Thread(target=watch, daemon=True, name="o4-pause-watch").start()


class Running:
    """This process runs the airport build ``job`` (``None``: one nobody
    plans, only its peaks are recorded) while the block runs; ``pids()``
    names its pool's workers, ``on_park()`` / ``on_resume(seconds)`` tell
    its row."""

    def __init__(self, job: "dict | None", pids=lambda: (), on_park=None,
                 on_resume=None) -> None:
        self.job, self._on_park, self._on_resume = job, on_park, on_resume
        self.sampler = _PEAKS.Peaks(pids, on_sample=self._tick)
        self._record = self._asked = None
        self._at = self._seen = 0.0
        self._lock = threading.Lock()      # the sampler and the build state

    def __enter__(self) -> "Running":
        _CURRENT.append(self)
        self.sampler.start(next(iter((self.job or {}).get("starts") or ()), ""))
        if self.job and _MEM.role() == "app":
            os.environ[_MEM.ENV_BUILD] = self.job["id"]
            self._state()
            self._asked = _asked(self.job["id"])
            _PAUSE.serve(self._asked, self._parks, self._resumes)
            _INTERRUPT.install()
        return self

    def __exit__(self, *exc) -> None:
        _PAUSE.serve(None)
        self.sampler.stop()
        os.environ.pop(_MEM.ENV_BUILD, None)
        record, self._record = self._record, None
        if record is not None:
            record.release()
        _CURRENT.clear()

    def _tick(self) -> None:
        if self._record is not None and time.monotonic() - self._at >= STATE_S:
            self._state()
        if self._asked is not None and self._asked():
            _INTERRUPT.kick()

    def _parks(self) -> None:
        self._state()
        if self._on_park is not None:
            self._on_park()

    def _resumes(self, seconds: float) -> None:
        self.sampler.relearn()
        self._state()
        if self._on_resume is not None:
            self._on_resume(seconds)

    def _state(self) -> None:
        """State the build's place, growth and pause on the ledger."""
        with self._lock:
            self._state_locked()

    def _state_locked(self) -> None:
        now = self.sampler.now()
        parked = _PAUSE.parked()
        self._seen = max(self._seen, now["held"])
        # a parked build grows by nothing, whatever it was stopped at
        fields = dict(w=round(self._place(now), 2), at=time.time(),
                      rate=0.0 if parked else round(now["rate"], 4),
                      held=round(now["held"], 3), parked=parked,
                      reserve=self._reserve(now))
        self._at = time.monotonic()
        if self._record is not None and self._record.restate(**fields):
            return
        body = {k: v for k, v in self.job.items() if k != "starts"}
        self._record = _MEM._write_record("b", _MEM._body(
            self.job["gb"], pid=os.getpid(),
            **{k: v for k, v in body.items() if k not in ("gb", "reserve")},
            **fields))

    def _reserve(self, now: dict) -> float:
        """What this build, if nothing is recorded of it, may still jump to
        (``airport_time_model.job``): until it has held it, or is past the
        phases that jump."""
        reserve = float(self.job.get("reserve", 0.0))
        done = (self._seen >= 0.9 * reserve
                or now["total"] > 2.0 * _PLAN.JUMPS_WITHIN_S
                or now["phase"] in _PAST_THE_JUMP)
        return 0.0 if done else reserve

    def _place(self, now: dict) -> float:
        """The work second of its record this build stands at: the start
        of its phase there and the time it has spent in it, never past the
        phase's end (a slow phase keeps its own memory)."""
        starts = list((self.job.get("starts") or {}).items())
        for k, (stage, at) in enumerate(starts):
            if stage == now["phase"]:
                end = starts[k + 1][1] if k + 1 < len(starts) else float("inf")
                return min(at + now["spent"], max(at, end - 0.1))
        return 0.0 if starts else now["total"]


def phase(stage: str) -> None:
    """The running build's ``stage`` begins (and a safe point)."""
    for build in _CURRENT[:1]:
        with contextlib.suppress(Exception):
            build.sampler.phase(stage)
            if build._record is not None:
                build._state()
    _PAUSE.checkpoint()


def peaks() -> list:
    """What the running build held in each phase so far
    (``O4_Build_Peaks.Peaks.table``); empty when none runs."""
    return _CURRENT[0].sampler.table() if _CURRENT else []
