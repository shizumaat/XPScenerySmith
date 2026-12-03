"""THE COMPRESSOR READING — what the machine memory ledger
(``O4_Machine_Memory``) reads beside free memory and the kernel's pressure
level, because neither of those warns before the macOS compressor runs out
of segments (#2375).

The owner's 128 GB Mac kernel-panicked twice on 2026-12-02 (08:31 and
~15:20 local), both ``watchdog timeout`` with "Compressor Info: 37% / 64%
of compressed pages limit (OK) and 100% of segments limit (BAD) with 73 /
74 swapfiles", while ``memory_pressure`` reported ~90 % free and the
pressure level stayed normal: the compressor had swapped its segments out,
so free memory looked plentiful until the segment table was full.  The
second time 41 Python processes (dev lanes' replays, census and
pytest-xdist workers) held 463 GB resident.

Three readings, each ``None`` where the platform has none (Windows, Linux,
or a macOS without the key) — the gate then reads as before:

* ``segments`` — the compressor's segments in use over its segment limit
  (``vm.compressor.segment.total`` / ``vm.compressor.segment.limit``): the
  figure the panic log calls "% of segments limit".
* ``swapfiles`` — ``vm.compressor.swapper.swapfile_cnt`` (each swapfile is
  at most ``swapfile_size_max``, 1 GB on the owner's Mac; the kernel's own
  limit ``swapfile_limit`` is 100).
* :func:`python_gigabytes` — what this machine's Python processes hold:
  each one's ``phys_footprint`` (resident + compressed, ``proc_pid_rusage``)
  where the system answers, else its resident size from the process table.

:func:`level` turns a reading into the ledger's pressure words
(:data:`LIMITS`): ``warn`` stops lane and command-line sessions starting
work and sheds their pools' idle workers (dev first); ``critical`` stops
every session, the app's too.  Running work is never stopped.

Standard library only; a reading never raises.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

__all__ = ["LIMITS", "Reading", "level", "python_gigabytes", "read", "text"]

#: THE COMPRESSOR LAW (fractions of the segment limit / swapfile counts).
#: Both panics hit 100 % of the segment limit with 73-74 swapfiles while
#: every other reading said the machine was fine.  ``critical`` (no session
#: starts work) at 70 % of the segment limit or 48 swapfiles keeps 30 % of
#: the segments and ~25 swapfiles below the panic for work already running
#: to grow into — a running step is never stopped, and the lanes' replays
#: grow by ~10 GB each after admission.  ``warn`` (lanes and command-line
#: runs start nothing and shed idle workers; the app goes on) at 50 % or 32
#: swapfiles — half way to the panic, so dev work backs off well before the
#: owner's builds and X-Plane feel it.  The swapfile marks sit far above
#: what a quiet Mac shows (0 at rest); swapfiles linger after a burst, so a
#: low mark would hold the lanes long after the load passed.
LIMITS = {
    "warn_segments": 0.50,
    "critical_segments": 0.70,
    "warn_swapfiles": 32,
    "critical_swapfiles": 48,
}

#: the readings exist on macOS only (Windows and Linux read nothing)
_DARWIN = sys.platform == "darwin"
_SEGMENTS_USED = "vm.compressor.segment.total"
_SEGMENTS_LIMIT = "vm.compressor.segment.limit"
_SWAPFILES = "vm.compressor.swapper.swapfile_cnt"
#: ``proc_pid_rusage`` flavour RUSAGE_INFO_V2 and ``ri_phys_footprint``'s
#: index in its uint64 words (16-byte uuid, then user/system time, package
#: idle and interrupt wakeups, pageins, wired, resident, phys_footprint)
_RUSAGE_INFO_V2 = 2
_FOOTPRINT_WORD = 9
_KIB_PER_GIB = 1024.0 * 1024.0


@dataclass(frozen=True)
class Reading:
    """One compressor reading; a field is ``None`` where it was not read."""

    segments: "float | None" = None        # fraction of the segment limit
    swapfiles: "int | None" = None


def read() -> Reading:
    """The compressor now (an empty :class:`Reading` off macOS)."""
    if not _DARWIN:
        return Reading()
    try:
        import ctypes

        import O4_Parallel_Utils as _PU
        used = _PU._darwin_sysctl_int(_SEGMENTS_USED, ctypes.c_uint64)
        limit = _PU._darwin_sysctl_int(_SEGMENTS_LIMIT, ctypes.c_uint64)
        swapfiles = _PU._darwin_sysctl_int(_SWAPFILES, ctypes.c_uint64)
    except Exception:
        return Reading()
    segments = used / float(limit) if used is not None and limit else None
    return Reading(segments=segments, swapfiles=swapfiles)


def level(reading: Reading, limits: dict = LIMITS) -> str:
    """``normal``, ``warn`` or ``critical`` (:data:`LIMITS`)."""
    for name in ("critical", "warn"):
        if ((reading.segments is not None
             and reading.segments >= limits[name + "_segments"])
                or (reading.swapfiles is not None
                    and reading.swapfiles >= limits[name + "_swapfiles"])):
            return name
    return "normal"


def text(reading: Reading) -> str:
    """"compressor at 72% of its segment limit, 40 swapfiles"."""
    parts = []
    if reading.segments is not None:
        parts.append("at %.0f%% of its segment limit" % (100.0 * reading.segments))
    if reading.swapfiles is not None:
        parts.append("%d swapfiles" % reading.swapfiles)
    return "compressor " + ", ".join(parts) if parts else "compressor unread"


def _is_python(executable: str) -> bool:
    return os.path.basename(executable).lower().startswith("python")


_LIBPROC: list = []


def _footprint_kib(pid: int) -> "int | None":
    """``pid``'s ``phys_footprint`` in KiB (macOS, a process this user may
    read), else ``None``."""
    if not _DARWIN:
        return None
    try:
        import ctypes
        if not _LIBPROC:
            _LIBPROC.append(ctypes.CDLL("/usr/lib/libproc.dylib"))
        words = (ctypes.c_uint64 * 40)()
        if _LIBPROC[0].proc_pid_rusage(int(pid), _RUSAGE_INFO_V2,
                                       ctypes.byref(words)):
            return None
        return int(words[_FOOTPRINT_WORD]) // 1024
    except Exception:
        return None


def python_gigabytes(table) -> "float | None":
    """What this machine's Python processes hold (gigabytes): each one's
    footprint where the system answers, else its resident size.  ``table``
    is ``O4_Machine_Memory.process_table()``'s ``[(pid, ppid, rss KiB,
    executable)]``; ``None`` when it is empty (Windows, ``ps`` failed).
    Forked workers' shared pages count in each: the sum errs high."""
    if not table:
        return None
    total = 0
    for pid, _ppid, rss_kib, executable in table:
        if _is_python(executable):
            footprint = _footprint_kib(pid)
            total += rss_kib if footprint is None else footprint
    return total / _KIB_PER_GIB
