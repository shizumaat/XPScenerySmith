"""Start a worker PROCESS only after its machine slot is granted (#1225).

The per-airport ``ProcessPoolExecutor`` this replaces spawned its workers
as soon as the airports were submitted; each then queued for a machine
slot already resident (~2 GB of imports and DEM each) — 46 processes for
18 slots on the owner's machine, which locked it.  Here the tile's process
keeps the airports as plain queue entries, takes a slot from
:mod:`O4_Machine_Slots` (never waiting: a busy session leaves the rest
queued), and only then starts one single-use worker for that airport.  The
slot is given back after the worker has exited and been reaped, so the
memory it held is free before the next one starts.

Generic over the work: the caller says how to start one task's worker
(``start``), what to do with its finished future (``on_done``) and how to
tear its executor down (``teardown``).  Standard library plus the slots.
"""
from __future__ import annotations

import concurrent.futures as _cf
import time

import O4_Machine_Slots as _SLOTS

__all__ = ["run"]


def run(tasks, *, width: int, start, on_done, teardown, on_tick=None,
        on_wait=None, poll_s: float = 0.5, label=None, drop=None,
        gb=None, defer=None, gate=None, stop=None) -> None:
    """Run every task in its own worker, at most ``width`` at once and
    never more than the session's free slots.

    ``start(task) -> (executor, future)`` is called only with a slot held;
    ``on_done(task, future)`` for each finished one; ``teardown(executor,
    future, task)`` before its slot is released (also for every worker
    still running when this exits abnormally); ``on_tick()`` once per poll;
    ``on_wait()`` once, the first time nothing of this run can start;
    ``label(task)`` names the holder of the task's slot (#2267);
    ``gb(task)`` is what its slot books (default: the flat worker's) — a
    task that has no room does not hold back a smaller one after it;
    ``defer(task)`` true passes over a task for now — another tile builds
    its airport: it waits in the queue, holding no slot and no memory;
    ``gate``: these tasks' queue in the machine's memory plan
    (``O4_Machine_Builds.Gate``, by ``label(task)``) — while that answers, a
    task starts when the plan starts it, whatever it books;
    ``stop()`` true: nothing more starts, and a build of ``gate`` that is
    paused ends now (it would wait for room nobody needs any more);
    ``drop(task)`` true leaves a task not yet started out (its caller
    no longer wants it, #412 2b), asked each poll."""
    queue = list(tasks)
    running: dict = {}
    said = False
    try:
        while queue or running:
            if drop is not None:
                queue = [t for t in queue if not drop(t)]
            if stop is not None and stop():
                queue.clear()
                _end_parked(running, gate, label)
            refused = None                      # the least that had no room
            planned = gate is not None and gate.open()
            if gate is not None:
                gate.wait([label(t) for t in queue if planned
                           and not (defer is not None and defer(t))]
                          [:max(0, width - len(running))])
            for task in list(queue):
                if len(running) >= width:
                    break
                need = gb(task) if gb is not None else None
                size = _SLOTS.BUDGET["worker_gb"] if need is None else need
                if refused is not None and size >= refused and not planned:
                    continue
                if defer is not None and defer(task):
                    continue
                what = label(task) if label is not None else ""
                by_plan = planned and what in gate.jobs
                held = gate.take(what) if by_plan else _SLOTS.try_take(
                    1, what=what, **({} if need is None else {"gb": need}))
                if not held.count:
                    if not by_plan or gate.wants_slot:
                        _SLOTS.want_slot()      # pools yield to it (#2267)
                    refused = size if refused is None else min(size, refused)
                    continue
                queue.remove(task)
                try:
                    executor, future = start(task)
                except BaseException:
                    held.release()
                    raise
                running[future] = (executor, held, task)
            if refused is None or len(running) >= width:
                _SLOTS.want_slot(False)         # nothing of it waits now
            if queue and not running and not said and on_wait is not None:
                said = True
                on_wait()
            if running:
                done, _ = _cf.wait(list(running), timeout=poll_s,
                                   return_when=_cf.FIRST_COMPLETED)
            else:
                done = ()
                # Nothing of this run can start: say who holds the memory
                # (the machine ledger; logged when its holders change).
                if refused is not None:
                    _SLOTS.note_memory_wait(1, refused, "an airport build")
                time.sleep(poll_s)
            if on_tick is not None:
                on_tick()
            for future in done:
                executor, held, task = running.pop(future)
                if gate is not None:
                    gate.ended(held)
                try:
                    teardown(executor, future, task)
                finally:
                    held.release()
                on_done(task, future)
    finally:
        _SLOTS.want_slot(False)
        if gate is not None:
            gate.close()
        for future, (executor, held, task) in running.items():
            try:
                teardown(executor, future, task)
            finally:
                held.release()


def _end_parked(running: dict, gate, label) -> None:
    """End the worker process of every paused build (Stop)."""
    for executor, _held, task in running.values():
        if gate is None or label is None or not gate.parked(label(task)):
            continue
        for proc in list((getattr(executor, "_processes", None) or {}).values()):
            try:
                proc.terminate()
            except Exception:
                pass                       # gone already
