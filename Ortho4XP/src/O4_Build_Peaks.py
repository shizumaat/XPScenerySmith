"""WHAT AN AIRPORT BUILD HOLDS AS IT RUNS (#2307): its process tree's
physical footprint, sampled every :data:`SAMPLE_S`, filed per build phase.

The machine's memory plan (``O4_Machine_Plan``) runs builds beside each
other by WHEN each needs its memory; one peak for the whole build books a
solve's last-phase gigabytes through all the phases before it.  A phase is
kept as its work seconds (paused time is no work) and up to :data:`BUCKETS`
maxima over equal parts of it, so a phase that ramps is not booked flat.

Only where the platform says a footprint
(``O4_Parallel_Utils.process_footprint_gigabytes``); elsewhere nothing is
recorded and the gate books flat.  Never raises into a build."""
from __future__ import annotations

import os
import threading
import time

import O4_Machine_Pause as _PAUSE
import O4_Parallel_Utils as _PU

__all__ = ["BUCKETS", "SAMPLE_S", "Peaks"]

SAMPLE_S = 1.0
BUCKETS = 6
#: seconds the growth rate (:meth:`Peaks.now`) is read over
RATE_S = 6.0


class Peaks:
    """The sampler of one build.  ``pids()`` names its worker processes;
    ``on_sample()`` runs after every sample."""

    def __init__(self, pids=lambda: (), on_sample=None,
                 footprint=_PU.process_footprint_gigabytes) -> None:
        self._pids, self._on_sample = pids, on_sample
        self._footprint = footprint
        self._lock = threading.Lock()
        self._done: list = []              # [stage, seconds, [gb, …]]
        self._stage = ""
        self._started = self._began = self.work_s()
        self._samples: list = []           # (work seconds, gb) of the phase
        self._recent: list = []            # the same, across phases
        self._stop = threading.Event()
        self._thread = None

    @staticmethod
    def work_s() -> float:
        """The build's clock: it stands still while the build is paused."""
        return time.monotonic() - _PAUSE.paused_seconds()

    def start(self, stage: str) -> "Peaks":
        self._stage, self._began = stage, self.work_s()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="o4-build-peaks")
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(5.0)

    def _run(self) -> None:
        while True:
            try:
                self.sample()
                if self._on_sample is not None:
                    self._on_sample()
            except Exception:
                pass                       # a measurement ends no build
            if self._stop.wait(SAMPLE_S):
                return

    def sample(self) -> "float | None":
        """Read the tree now and file it under the running phase."""
        own = self._footprint(os.getpid())
        if own is None:
            return None
        held = own + sum(self._footprint(pid) or 0.0 for pid in self._pids())
        at = round(self.work_s(), 1)
        with self._lock:
            if _PAUSE.parked():
                self._samples = self._samples[-1000:]
            self._samples.append((at, held))
            # a paused build's clock stands still: one reading of it
            self._recent = [(t, g) for t, g in self._recent
                            if 0.0 < at - t <= RATE_S] + [(at, held)]
        return held

    def relearn(self) -> None:
        """The build goes on after a pause: its growth rate is learned anew."""
        with self._lock:
            self._recent = []

    def phase(self, stage: str) -> None:
        """``stage`` begins; the one before it is filed."""
        with self._lock:
            if stage == self._stage:
                return
            at = self.work_s()
            row = _row(self._stage, self._began, at, self._samples)
            if row is not None:
                self._done.append(row)
            self._stage, self._began, self._samples = stage, at, []

    def now(self) -> dict:
        """The running phase, the work seconds spent in it, what the tree
        holds and how fast it grew over the last :data:`RATE_S`."""
        with self._lock:
            recent = list(self._recent)
            at = self.work_s()
            spent = max(0.0, at - self._began)
            stage = self._stage
        rate = 0.0
        if len(recent) > 1 and recent[-1][0] > recent[0][0]:
            rate = ((recent[-1][1] - recent[0][1])
                    / (recent[-1][0] - recent[0][0]))
        return {"phase": stage, "spent": spent, "rate": max(0.0, rate),
                "total": max(0.0, at - self._started),
                "held": recent[-1][1] if recent else 0.0}

    def table(self) -> list:
        """``[[stage, seconds, [gb, …]], …]`` of every phase so far."""
        with self._lock:
            running = _row(self._stage, self._began, self.work_s(),
                           self._samples)
            return list(self._done) + ([running] if running else [])


def _row(stage: str, began: float, ended: float, samples: list):
    """One phase's record, or ``None`` with nothing sampled in it."""
    if not samples:
        return None
    long = max(ended - began, samples[-1][0] - began, 1e-3)
    n = max(1, min(BUCKETS, int(long // (2.0 * SAMPLE_S))))
    peaks = [0.0] * n
    for at, held in samples:
        k = min(n - 1, max(0, int((at - began) / long * n)))
        peaks[k] = max(peaks[k], held)
    for k in range(1, n):                  # a part no sample fell in
        peaks[k] = peaks[k] or peaks[k - 1]
    return [stage, round(long, 2), [round(p, 2) for p in peaks]]
