"""SAFE POINTS BETWEEN THE SAFE POINTS (#2307): a build computes for minutes
between two calls of ``O4_Machine_Pause.checkpoint`` (HECA from classify:
97 percent of the time in stretches above 10 s, the longest 244 s).

While its build is asked to pause, a thread of the process raises
``SIGUSR2`` once a second (:func:`kick`).  Python runs the handler in the
main thread BETWEEN TWO BYTECODES, never inside a native call, and the
handler is a safe point only when every Python frame from the build's
entry to the one interrupted is pure computation
(:data:`COMPUTES` / :data:`NEVER`): a frame of ``subprocess``, a server
request, a lock file, the pool's queues, ``multiprocessing`` or
``threading`` anywhere on the stack and the build goes on to the next one.
``O4_Machine_Pause.holding`` is asked there too.

The signal is raised in the KICKER's thread, so no system call of the
build is interrupted.  POSIX only; elsewhere no build is paused."""
from __future__ import annotations

import contextlib
import signal
import threading

import O4_Machine_Pause as _PAUSE

__all__ = ["COMPUTES", "ENTRIES", "NEVER", "install", "kick"]

#: the modules (and their packages) whose frames only compute
COMPUTES = frozenset({
    "auto_patch_v2", "numpy", "scipy", "shapely", "networkx", "highspy",
    "pyproj", "collections", "dataclasses", "functools", "heapq", "bisect", "copy",
    "operator", "typing", "re", "enum", "statistics", "contextlib", "weakref",
    "_weakrefset", "abc", "itertools", "math", "fractions", "numbers"})
#: those of them that wait, lock, spawn or talk to another process
NEVER = frozenset("auto_patch_v2.airport." + name for name in (
    "pool", "pool_memory", "pool_slots", "pack_lock", "pack_readonly",
    "pack_overlap_memo", "file_witness", "dsf_mesh", "dsf_dump", "agp_floors",
    "runway_ref_ourairports"))
#: the frames a build's stack begins with: ``(module, function)``
ENTRIES = frozenset({("auto_patch.engine_v2", "build_write_verify_one_v2"),
                     ("auto_patch_v2.airport.pool", "_run")})

_INSTALLED = [False]


def _computing(frame) -> bool:
    """Is every frame from a build's entry to ``frame`` computation?"""
    while frame is not None:
        name = frame.f_globals.get("__name__", "")
        if (name, frame.f_code.co_name) in ENTRIES:
            return True
        if name in NEVER or name.split(".")[0] not in COMPUTES:
            return False
        frame = frame.f_back
    return False


def _handler(_signum, frame) -> None:
    with contextlib.suppress(Exception):
        if not _PAUSE.parked() and _computing(frame):
            _PAUSE.checkpoint()


def install() -> None:
    """This process's build may be interrupted from now on; nothing where
    there is no such signal, or off the main thread.  Never uninstalled:
    the signal's own default would end the process."""
    if _INSTALLED[0] or not hasattr(signal, "SIGUSR2") \
            or threading.current_thread() is not threading.main_thread():
        return
    with contextlib.suppress(OSError, ValueError):
        signal.signal(signal.SIGUSR2, _handler)
        signal.siginterrupt(signal.SIGUSR2, False)
        _INSTALLED[0] = True


def kick() -> None:
    """Interrupt the build for a look at whether it is asked to pause
    (from any other thread of its process)."""
    if _INSTALLED[0] and not _PAUSE.parked():
        with contextlib.suppress(OSError, ValueError):
            signal.raise_signal(signal.SIGUSR2)
