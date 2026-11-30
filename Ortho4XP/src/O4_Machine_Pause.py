"""WHERE AN AIRPORT BUILD MAY BE PAUSED — its safe points (#2307, owner
RULINGS 2026-11-30g: the app may pause and resume its own running airport
builds to keep inside the memory; restarting one is not allowed).

The pause is COOPERATIVE: the build's process asks at its safe points
(:func:`checkpoint`) whether it is asked to pause, and waits there.  It is
never suspended by a signal, because a process stopped at an arbitrary
instruction holds whatever it holds: the machine's admission lock, a cache
lock, a server slot, the ``multiprocessing`` lock of the tile's live count,
and every other build waits for it; and its wall-clock limits (a pool's
stall, a DSFTool timeout) expire while it is stopped, which can change what
it does next.  Python waiting in a loop keeps all its other threads: the
heartbeat, the feeder, and the thread that ends the process when its
parent dies.

Between two calls of :func:`checkpoint` the build's own computation is safe
too, and ``O4_Machine_Interrupt`` looks there.

A safe point is the thread that runs the build (:func:`serve`), holding no
lock another process waits for (:func:`holding` marks every such block), so
a paused build keeps only its own machine slot and its airport's flight
lock: whoever waits for that flight holds nothing the paused build needs.

Standard library only: the lowest core modules import it."""
from __future__ import annotations

import contextlib
import threading
import time

__all__ = ["POLL_S", "checkpoint", "holding", "parked", "paused_seconds", "serve"]

#: seconds between two looks at whether this build is asked to pause, and
#: between two looks while it waits
POLL_S = 0.5

_LOCAL = threading.local()


class _State:
    """This process's build, if it has one to pause."""

    def __init__(self) -> None:
        self.ask = None                    # () -> bool, or no build here
        self.thread = 0                    # the thread that runs the build
        self.on_park = self.on_resume = None
        self.next_look = 0.0
        self.paused_s = 0.0
        self.since: "float | None" = None  # parked since (monotonic)


_STATE = _State()


def serve(ask, on_park=None, on_resume=None) -> None:
    """This thread runs a build that pauses while ``ask()`` is true
    (``None``: no more).  ``on_park()`` when it starts to wait,
    ``on_resume(seconds)`` when it goes on; neither may end the build."""
    global _STATE
    state = _State()
    state.ask, state.thread = ask, threading.get_ident()
    state.on_park, state.on_resume = on_park, on_resume
    _STATE = state


@contextlib.contextmanager
def holding():
    """This thread holds something another process waits for: it is never
    paused inside the block."""
    _LOCAL.depth = getattr(_LOCAL, "depth", 0) + 1
    try:
        yield
    finally:
        _LOCAL.depth -= 1


def parked() -> bool:
    """Does this process's build wait at a safe point now?"""
    return _STATE.since is not None


def paused_seconds() -> float:
    """How long this process's build has been paused, up to now."""
    state = _STATE
    since = state.since
    return state.paused_s + (time.monotonic() - since if since is not None
                             else 0.0)


def checkpoint(sleep=time.sleep) -> float:
    """A SAFE POINT: wait here while this build is asked to pause; the
    seconds it waited (a caller's deadline moves by them).  Nearly free:
    one look every :data:`POLL_S`.  Never raises."""
    state = _STATE
    if state.ask is None or state.thread != threading.get_ident() \
            or getattr(_LOCAL, "depth", 0):
        return 0.0
    now = time.monotonic()
    if now < state.next_look:
        return 0.0
    state.next_look = now + POLL_S
    if not _asked(state):
        return 0.0
    state.since = now
    _quietly(state.on_park)
    try:
        while _asked(state):
            sleep(POLL_S)
    finally:
        waited = time.monotonic() - now
        state.paused_s += waited
        state.since = None
    _quietly(state.on_resume, waited)
    return waited


def _asked(state: _State) -> bool:
    try:
        return bool(state.ask())
    except Exception:
        return False                       # unreadable: the build goes on


def _quietly(call, *args) -> None:
    with contextlib.suppress(Exception):
        if call is not None:
            call(*args)
