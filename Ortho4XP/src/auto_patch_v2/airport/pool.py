"""THE WORK POOL — one airport's build on every core (issue #362; owner
RULINGS 2026-10-04x (4): "everything as parallel as possible").

ONE helper for every stage that has independent work per member, per
resource, per placement or per cluster.  A stage opens a pool, hands it
tasks, and gets the answers back IN INPUT ORDER; whether they were computed
here or in workers is invisible in the result.

The contract a caller relies on:

* **spawn**, always.  The build already runs inside the airport pool's
  spawned child (the v1 wrapper's driver), whose workers are not daemonic,
  so this pool nests under it; a daemonic parent cannot have children and
  reads as a budget of 1.  The frozen engine re-enters through
  ``freeze_support`` exactly as the airport pool does.  Task functions and
  the setup are MODULE-LEVEL functions of statically imported modules (a
  frozen build sees no other kind).
* **a core budget** (:func:`budget`): ``cores // share`` where ``share`` is
  how many airport builds run beside this one (:func:`set_share`, called by
  the airport pool's worker initializer with the pool's own worker count,
  which already honours the airport-pool knob).  :func:`configure` pins it.
  A worker's own budget is 1: pools never nest inside this pool.
* **a memory budget too** (:func:`budget_bound`, :func:`memory_workers`):
  every worker parses its own resources, so the workers are also bounded
  by memory at :data:`WORKER_ALLOWANCE_GB` a worker — the larger of two
  readings: this build's share of the PHYSICAL memory less
  :data:`PARENT_RESERVE_GB` (what a machine can always afford), and its
  share of the memory FREE NOW less the free floor and one reserve (issue
  #2044: the first reading alone charges every sibling build OTHH's 11 GB
  parent, so on a 128 GB machine nine airport builds left each pool ONE
  worker with 80 % of the memory free).  Never below 1: a machine without
  the room runs the stage on one core, the same computation.  Which bound
  decided (``cores`` / ``share`` / ``memory`` / ``tasks`` / ``pinned``) is
  in :meth:`WorkPool.report` and on the ``[pool]`` line.
* **and the machine's slots** (``O4_Machine_Slots``, issue #1225): the
  workers a pool starts each hold one slot of the engine session's budget,
  shared with every airport and pool of every tile building at once.  A
  pool takes what is free when it starts, never waiting (``machine`` bound);
  with fewer than two free it does not start and the stage runs serially in
  the build's own process, which already holds a slot.  Its tasks are
  submitted only as its slots allow, and the slots its workers leave idle
  go back — to a waiting step first (``pool_slots``, issue #2267).  A
  pinned budget (:func:`configure`) is verbatim.
* **the suite pins 1** (``tests/conftest.py`` calls ``configure(1)``): the
  engine never guesses that it is under test — a library importing pytest
  must not serialise a production build.
* **ordered results**: :meth:`WorkPool.try_map` returns ``[fn(state, t) for
  t in tasks]`` whatever order the workers finished in.
* **worker state once per worker**: ``setup(*setup_args)`` runs in each
  worker when it starts and its return value is the ``state`` every task
  receives.  Ship law tables and paths; let a worker read what it needs
  itself.  Never ship a parsed pack or a DEM.
* **nothing answers → ``None``**: with a budget of 1, a pool that cannot
  start, a worker that dies, or no completion inside ``stall_s``,
  :meth:`WorkPool.try_map` tears the pool down on a deadline, says so, and
  returns ``None`` — the caller runs its serial code, which is the same
  computation.  :meth:`WorkPool.map` does that for a caller with no
  separate serial spelling.  An exception RAISED BY A TASK is the stage's
  own error and is re-raised here unchanged.
* **the heartbeat keeps ticking**: completions are recorded on
  ``model.pulse`` (``what done/n unit``); the wait wakes every
  :data:`TICK_S`.
* **big arrays are SHARED, never pickled per task**: the parent puts them
  in :class:`SharedArrays` (one shared-memory block each, copied once) and
  ships its small ``spec``; a worker calls :func:`attach` and reads the same
  pages.  The parent closes it when the map is done.
* **a count kept per process comes home**: the §51 (3) union fallback
  rungs (``frame_entry.rung_counts``, the planar report's
  ``union_fallback_rungs``) a worker took are returned with its answers and
  added to this process's, so the report reads the same count wherever the
  union ran.
* **every wait is bounded**: the result wait by ``stall_s``, the teardown by
  :data:`TEARDOWN_S` (then ``terminate``, then ``kill``, :data:`SIGNAL_S`
  each for all the workers together; a worker that outlives both is named
  on a ``[pool] teardown:`` line — bounded AND accounted for).  Whether a worker
  has exited is read off its SENTINEL (:func:`exited`), never off a
  ``waitpid`` the executor's own thread races for.
* **a worker never outlives its parent** (:func:`exit_with_parent`, in every
  worker's boot): a build that is hard-killed — a cancel, an app quit, an
  out-of-memory kill, the tile driver terminating a stuck airport — would
  otherwise leave its workers blocked on a queue for ever, each holding its
  parse and the shared DEM.  A dying worker also unlinks the blocks it is
  attached to (POSIX: a block's NAME outlives every handle, and the
  resource tracker that would unlink it is shared with — and lives as long
  as — the engine above the killed build).
* **an attachment is released, not left to the collector**
  (:func:`detach`): the views are dropped first, then the handle is closed;
  ``SharedArrays.close`` releases this process's own attachment before it
  unlinks (on Windows a block lives until its LAST handle closes).  A block
  is never unmapped under a view a caller still holds (numpy keeps a bare
  pointer: the read after it is a crash, not an error) — it stays open,
  and :func:`attached` names it.
* **a caller with work of its own** takes the map in two halves:
  :meth:`WorkPool.begin` submits and returns a :class:`Pending`, the caller
  does its own part, :meth:`Pending.collect` is the same bounded wait.

What crosses the pipe is the caller's to keep small: a task and its answer
are pickled, so return the rows the consumer keeps, never placed geometry.
"""
from __future__ import annotations

import concurrent.futures as _cf
import ctypes
import itertools
import multiprocessing as _mp
import os
import pickle
import sys
import threading
import time
import typing as _t
import weakref

import numpy as np
from multiprocessing import connection as _mpc
from multiprocessing import shared_memory as _shm

import O4_Machine_Builds as _builds
import O4_Machine_Pause as _pause
import O4_Machine_Slots as _slots

from . import frame_entry as _fe
from . import pool_memory as _mem
from . import pool_slots as _ps
from ..model import pulse as _pulse

__all__ = ["WorkPool", "Pending", "SharedArrays", "attach", "budget", "budget_bound",
           "physical_ram_gb", "PARENT_RESERVE_GB", "WORKER_ALLOWANCE_GB", "configure",
           "set_share", "share", "share_object", "shared_object", "spec_key", "detach",
           "attached", "exit_with_parent", "exited",
           "TICK_S", "TEARDOWN_S", "SIGNAL_S", "STALL_S", "REAP_S"]

#: seconds between wake-ups of a result wait (the heartbeat's grain)
TICK_S = 1.0
#: seconds :func:`exited` gives the system to make a child whose sentinel
#: has closed waitable (the reap), the grain of that wait, and the seconds
#: another thread gets to record a status its own ``waitpid`` took
REAP_S = 5.0
REAP_POLL_S = 0.002
RECORD_S = 0.25
#: processes whose exit status was taken behind their ``Process`` object
_TAKEN: dict = {}

#: seconds a closing pool may take before its workers are terminated, and
#: seconds they then get — together — after the terminate and after the kill
TEARDOWN_S = 5.0
SIGNAL_S = 2.0
#: seconds without ONE completed task before a map is declared stalled
STALL_S = 900.0
#: ``ProcessPoolExecutor`` refuses more workers than this on Windows
WINDOWS_MAX_WORKERS = 61

#: THE MEMORY LAW of the pool (module doc), in GiB.  Kept HERE and not in a
#: law table: the tables are hashed into the partition cache key
#: (``law_tables_digest``), and how many workers a machine can afford must
#: never enter a digest.
#:
#: What the build's own process is left, whatever the workers take —
#: measured at OTHH, the largest airport of the battery (sweep sw1040, cold):
#: the build's process stood at 7.5-10.8 GB resident while its pools ran
#: (pack stage and planar readers; 5.7-6.8 GB in the reader arm alone).
#: THE SHARED BLOCKS ARE INSIDE THIS FIGURE, not beside it: the build's
#: process writes every page of a block it shares (``SharedArrays`` copies
#: the array in), and pages a process has touched in a shared mapping count
#: in its resident size — so the ~1 GB shared DEM of the reader pool was in
#: the 5.7-6.8 GB read while that pool ran, and is counted once (a worker's
#: resident size shows only the pages it sampled, inside its allowance).
PARENT_RESERVE_GB = 11.0
#: What one worker may take — measured at OTHH: the largest worker of the
#: pack pool and of the planar readers stood at 1.25-2.0 GB resident
#: (27.6 GB summed over 20 processes in the pack pool, ~15 GB in the planar
#: pool).
WORKER_ALLOWANCE_GB = 2.0

_explicit: list = [None]
_share: list = [1]
#: the driver's live sibling count (:func:`set_share`), or None
_live: list = [None]
#: the state ``setup`` built in THIS process when it is a pool worker
_STATE: list = [None]


def configure(workers: int | None) -> None:
    """Pin the budget (``None`` returns it to the derived one).  The knob
    for a test, a tool arm and a memory-constrained run."""
    _explicit[0] = None if workers is None else max(1, int(workers))


def set_share(n: int, live: _t.Any = None) -> None:
    """``n`` airport builds share this machine (the airport pool's worker
    count): each takes ``cores // n``.

    ``live`` (issue #1706): the tile driver's count of its airport builds
    STILL RUNNING (a ``multiprocessing.Value``).  With it the share is that
    count, never above ``n``: a tile's long pole (EDDF: 12 of 13 siblings
    done within 5 min of a 70 min build) was held at ``cores // 13`` = one
    core for its whole build, every pool serial, while the machine sat
    idle.  The machine slots (``O4_Machine_Slots``) still decide what a
    pool actually gets; this only stops a finished sibling from counting."""
    _share[0] = max(1, int(n))
    _live[0] = live


def share() -> int:
    """How many airport builds share the machine NOW: :func:`set_share`'s
    ``n``, or its ``live`` count while one is set (1 when nobody said)."""
    live = _live[0]
    if live is None:
        return _share[0]
    try:
        return max(1, min(_share[0], int(live.value)))
    except Exception:                     # the driver is gone: the declared share
        return _share[0]


class _MemoryStatusEx(ctypes.Structure):
    """``MEMORYSTATUSEX`` (Windows ``GlobalMemoryStatusEx``)."""

    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def physical_ram_gb() -> float | None:
    """This machine's physical memory in GiB, or ``None`` where it cannot
    be read (the memory bound then does not apply)."""
    try:
        if sys.platform == "win32":
            st = _MemoryStatusEx()
            st.dwLength = ctypes.sizeof(st)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return None
            total = int(st.ullTotalPhys)
        else:
            total = int(os.sysconf("SC_PHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        return None
    return total / 2.0 ** 30 if total > 0 else None


def free_gb() -> float | None:
    """The memory free for use on this machine NOW, in GiB
    (``pool_memory.system_free_fraction`` of :func:`physical_ram_gb`), or
    ``None`` where either cannot be read."""
    ram = physical_ram_gb()
    frac = _mem.system_free_fraction()
    return None if ram is None or frac is None else frac * ram


def memory_workers(ram_gb: float, share_n: int, free: float | None = None) -> int:
    """THE MEMORY BOUND (module doc): the workers ``share_n`` airport builds
    may each run on a machine of ``ram_gb``, ``free`` GiB of it free now
    (``None``: unread — the physical reading alone, as before #2044).
    Never below 1."""
    n = max(1, int(share_n))
    by_ram = int((ram_gb / n - PARENT_RESERVE_GB) // WORKER_ALLOWANCE_GB)
    if free is not None:
        room = free - _mem.SYSTEM_FREE_FLOOR * ram_gb - PARENT_RESERVE_GB
        by_ram = max(by_ram, int(room / n // WORKER_ALLOWANCE_GB))
    return max(1, by_ram)


def budget_bound(facts: dict | None = None) -> tuple[int, str]:
    """``(workers a pool opened in this process may run, the bound that
    decided)`` — ``pinned`` (:func:`configure`, a worker, a daemonic
    process), ``memory``, ``share`` (the cores, shared with the airport
    builds beside this one) or ``cores``.  ``facts``, when a dict, receives
    what the derived budget was read from (``share``, ``cpu``, ``ram_gb``,
    ``free_gb``) — the self-check re-derives it from them
    (``O4_Pool_Selfcheck.budget_for``)."""
    if _explicit[0] is not None:
        return _explicit[0], "pinned"
    try:
        if _mp.current_process().daemon:
            return 1, "pinned"             # a daemonic process has no children
    except Exception:
        return 1, "pinned"
    n = share()
    cpu = os.cpu_count() or 1
    by_cores = max(1, cpu // n)
    ram = physical_ram_gb()
    free = free_gb() if ram is not None else None
    if facts is not None:
        facts.update(share=n, cpu=cpu, ram_gb=ram, free_gb=free)
    if ram is not None:
        by_memory = memory_workers(ram, n, free)
        if by_memory < by_cores:
            return by_memory, "memory"
    return by_cores, "share" if n > 1 else "cores"


def budget() -> int:
    """How many workers a pool opened in this process may run."""
    return budget_bound()[0]


def exited(proc, timeout: float = 0.0) -> bool:
    """Has child process ``proc`` exited (waiting up to ``timeout`` s)?
    Read off its SENTINEL — closed by the system when the process ends,
    whoever reaps it.  ``proc.is_alive()`` is a ``waitpid``, and a second
    thread joining the same process (the executor's, after
    ``shutdown(wait=False)``) can take the status first: the loser reads
    "no such child" as STILL RUNNING, and a ``terminate`` then goes to a pid
    that is already reaped.

    True also means REAPED where that is this process's to do
    (:func:`_reap`): the caller's next ``proc.is_alive()`` agrees."""
    try:
        gone = bool(_mpc.wait([proc.sentinel], max(0.0, timeout)))
    except (AttributeError, OSError, ValueError):   # never started, closed, a stand-in
        proc.join(max(0.0, timeout))
        return not proc.is_alive()
    if gone:
        _reap(proc)
    return gone


def _still_running(procs, wait_s: float) -> list:
    """Those of ``procs`` that have not exited once ``wait_s`` — ONE
    deadline for all of them — has passed.  A stand-in that cannot be
    asked counts as gone (nothing here may signal it)."""
    end = time.monotonic() + wait_s
    left = []
    for p in procs:
        try:
            if not exited(p, end - time.monotonic()):
                left.append(p)
        except Exception:
            pass
    return left


def _reap(proc) -> None:
    """Collect the exit status of a child whose sentinel has closed, within
    :data:`REAP_S`.  A POSIX sentinel is a pipe the child holds open, and a
    dying process closes its files BEFORE it becomes waitable (Linux:
    ``exit_files`` precedes ``exit_notify``, and a process with threads is
    waitable only when the last of them is gone) — so one ``join(0)`` on the
    line after the sentinel reads "still running", and so does the caller's
    ``is_alive()``.  A closed sentinel cannot reopen: what is waited for here
    is the kernel, never the child's consent.  A status another thread's
    ``waitpid`` took (:func:`_status_taken`) is that thread's to record: it
    gets :data:`RECORD_S`, once per process."""
    if id(proc) in _TAKEN and _TAKEN[id(proc)]() is proc:
        return
    t_end = time.monotonic() + REAP_S
    t_taken = None
    while True:
        try:
            proc.join(0)                   # reap it, if nobody has
            if proc.exitcode is not None:
                return
        except Exception:
            return
        now = time.monotonic()
        if t_taken is None and _status_taken(proc.pid):
            t_taken = now + RECORD_S
        if now >= (t_end if t_taken is None else min(t_end, t_taken)):
            break
        time.sleep(REAP_POLL_S)
    if t_taken is not None:
        try:
            _TAKEN[id(proc)] = weakref.ref(proc, lambda _r, k=id(proc): _TAKEN.pop(k, None))
        except TypeError:
            pass


def _status_taken(pid) -> bool:
    """Did somebody else's ``waitpid`` already take child ``pid``'s status
    (POSIX: "no such child" from a wait that consumes nothing)?  ``False``
    where that cannot be asked — the reap then simply runs to its bound."""
    try:
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    except Exception:                      # Windows, or no ``waitid`` here
        return False
    return False


def exit_with_parent() -> None:
    """From now on THIS process dies when its parent does (module doc): a
    daemon thread waits on the parent's sentinel and leaves through
    ``os._exit`` — no cleanup that could block, except the unlink of the
    blocks this process is attached to.  Nothing in the first process of a
    tree; a normal close never sees it (the parent is alive when it joins)."""
    parent = _mp.parent_process()
    if parent is None:
        return
    threading.Thread(target=_die_with, args=(parent.sentinel,),
                     name="o4-parent-watch", daemon=True).start()


def _die_with(sentinel) -> None:
    try:
        _mpc.wait([sentinel])
    except Exception:                      # no watch to be had: as before it
        return
    try:
        _unlink_attached()
    finally:
        os._exit(1)


def _unlink_attached() -> None:
    """POSIX: unlink every block this process is attached to, and tell the
    resource tracker so (it would unlink them again when the tree's first
    process exits, with a warning).  One sibling wins each name; the rest
    read ``FileNotFoundError`` and say nothing."""
    if os.name != "posix":
        return                             # a Windows block dies with its last handle
    for blk in list(_ATTACHED[1]) + [held[0] for held in list(_HELD)]:
        try:
            blk.unlink()
        except Exception:
            continue
        if getattr(blk, "_track", False):  # an interpreter before 3.13 told it
            continue
        try:
            from multiprocessing import resource_tracker
            resource_tracker.unregister(blk._name, "shared_memory")
        except Exception:
            pass


def _boot(setup, setup_args, dump_dir: str = "") -> None:
    """Worker initializer: die with the parent; no pool inside a pool; the
    build's offender dump armed here as it is there
    (``frame_entry.set_offender_dump_dir`` — a union that falls to a rung
    in a worker is dumped as one that falls in the build's process is);
    build the state once."""
    exit_with_parent()
    _explicit[0] = 1
    _builds.follow()                       # paused with its build (#2307)
    _pulse.at_safe_point(_pause.checkpoint)
    _fe.set_offender_dump_dir(dump_dir)
    _STATE[0] = setup(*setup_args) if setup is not None else None


def _run(fn, chunk):
    """One submitted unit: ``fn`` over a chunk of tasks, in order — and
    the union fallback rungs this worker took doing it (module doc)."""
    state = _STATE[0]
    _fe.reset_rung_counts()
    out = []
    for t in chunk:
        _pause.checkpoint()
        out.append(fn(state, t))
    return out, _fe.rung_counts()


class WorkPool:
    """A lazily started spawn pool with a per-worker state (module doc).

    ``workers`` defaults to :func:`budget`; the processes start on the
    first :meth:`try_map` that has work, so a stage that revives its
    product from a cache pays nothing for having opened one.  Use as a
    context manager; :meth:`close` is bounded and idempotent.

    ``isolate=True`` is a pool that answers with ONE worker too: a caller
    that moves work OUT of its own process (a GUI keeping its interpreter
    lock free, issue #753), not one dividing it.  Such a pool records
    nothing on the build's pulse — it is not a build stage."""

    def __init__(self, setup: _t.Callable | None = None,
                 setup_args: tuple = (), *, workers: int | None = None,
                 out: _t.Callable[[str], None] = print,
                 stall_s: float = STALL_S, bound: str | None = None,
                 isolate: bool = False) -> None:
        allowed, why = budget_bound()
        self.workers = allowed if workers is None else max(1, int(workers))
        #: the bound that decided ``workers`` (:func:`budget_bound`'s, or
        #: the caller's own — ``tasks`` when it asked for fewer than the
        #: budget because it has no more work to hand out)
        self.bound = bound or (why if workers is None or self.workers >= allowed else "tasks")
        if sys.platform == "win32":       # the executor's own ceiling there
            self.workers = min(self.workers, WINDOWS_MAX_WORKERS)
        self._setup, self._args = setup, tuple(setup_args)
        self._out, self._stall = out, float(stall_s)
        self._isolate = bool(isolate)
        self._ex: _cf.ProcessPoolExecutor | None = None
        self._held = None                 # the machine slots its workers hold
        self._feeder: _ps.Feeder | None = None
        self._worker_peak_gb = 0.0        # the largest worker measured
        self._dead = False
        #: why no pool answers (``""`` while one does): the budget, or what
        #: made it give up — said through ``out`` AND kept for the report
        self.reason = "" if self.workers > 1 or self._isolate else "budget 1"
        self.fell_back = False
        #: seconds spent waiting on workers, and tasks answered by them
        self.wall_s = 0.0
        self.tasks_done = 0

    # ── life cycle ───────────────────────────────────────────────────────
    @property
    def parallel(self) -> bool:
        """Will the next map be answered by workers?"""
        return (self.workers > 1 or self._isolate) and not self._dead

    def __enter__(self) -> "WorkPool":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:            # a stage that raised past its close
        try:
            self.close()
        except Exception:
            pass

    def _take_slots(self) -> bool:
        """One machine slot per worker (module doc), or ``False`` — the
        pool is then a budget-1 pool and the stage runs serially.  A pinned
        budget (:func:`configure`: a test, a tool arm) is honoured verbatim."""
        if self._isolate or _explicit[0] is not None:
            return True
        label = "%s pool" % _slots.process_name()
        held = _slots.try_take(self.workers, what=label)
        if held.count < 2:
            held.release()
            self.workers, self.bound, self.reason = 1, "machine", "budget 1"
            return False
        if held.count < self.workers:
            self.workers, self.bound = held.count, "machine"
        self._held = _ps.SlotBook(held, self.workers, label)
        return True

    def _start(self) -> bool:
        if self._ex is not None:
            return True
        if not self._take_slots():
            return False
        try:
            self._ex = _cf.ProcessPoolExecutor(
                max_workers=self.workers, mp_context=_mp.get_context("spawn"),
                initializer=_boot,
                initargs=(self._setup, self._args, _fe.offender_dump_dir()))
        except Exception as e:            # no semaphores, no fork budget, …
            self._give_up(f"could not start ({type(e).__name__}: {e})")
            return False
        self._feeder = _ps.Feeder(self._held)
        _mem.register(self)
        return True

    def _give_up(self, why: str) -> None:
        self._dead = True
        self.fell_back, self.reason = True, why
        self._out(f"[pool] FELL BACK: {why} — this stage continues on one core")
        self.close()

    def report(self) -> dict:
        """What the pool did, for the stage's report: ``workers`` it was
        allowed and the ``bound`` that decided them, whether it is still
        ``parallel``, whether it ``fell_back``
        and the ``reason`` (also ``"budget 1"`` for a pool that was never
        one), the seconds spent waiting on workers and the ``tasks`` THEY
        answered.  A clock and a head count — never part of a digest."""
        return {"workers": self.workers, "bound": self.bound, "parallel": self.parallel,
                "fell_back": self.fell_back, "reason": self.reason,
                "wall_s": round(self.wall_s, 3), "tasks": self.tasks_done}

    def line(self) -> str:
        """:meth:`report` as one build-log line."""
        r = self.report()
        how = (f"FELL BACK ({r['reason']})" if r["fell_back"]
               else "serial (budget 1)" if not r["parallel"]
               else f"{r['tasks']} task(s) answered by workers in {r['wall_s']:.1f} s")
        return f"[pool] workers {r['workers']} (bound: {r['bound']}): {how}"

    def pids(self) -> list[int]:
        """The worker processes' ids (none before the first map)."""
        return sorted((getattr(self._ex, "_processes", None) or {}))

    def close(self) -> None:
        """Release the workers within :data:`TEARDOWN_S` (never an
        unbounded join).  Only a worker whose sentinel says it is still
        running is terminated (:func:`exited`) — all of them at once, then
        waited for TOGETHER for :data:`SIGNAL_S` (a terminate is a request
        the system carries out when it can: ``TerminateProcess`` returns
        before the process is gone), then killed and waited for again.  The
        close takes ``TEARDOWN_S + 2 * SIGNAL_S`` at most, whatever the
        worker count, and a worker still running after it is NAMED."""
        ex, self._ex = self._ex, None
        feeder, self._feeder = self._feeder, None
        if feeder is not None:
            feeder.close()                # nothing more is submitted
        held, self._held = self._held, None
        if ex is None:
            if held is not None:
                held.release()
            return
        try:
            self._close_executor(ex)
        finally:
            if held is not None:          # after the teardown: the workers are gone
                if feeder is not None:
                    with feeder.lock:
                        held.release()
                else:
                    held.release()

    def _close_executor(self, ex) -> None:
        procs = list((getattr(ex, "_processes", None) or {}).values())
        # ``shutdown(wait=False)`` forgets its manager thread, which keeps
        # the workers' ``Process`` objects — and on Windows their process
        # HANDLES, so the pid stays openable — until it has joined them
        # (#753, PR #765 windows CI: a closed worker's pid still answered).
        manager = getattr(ex, "_executor_manager_thread", None)
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        left = _still_running(procs, TEARDOWN_S)
        for step in ("terminate", "kill"):
            for p in left:
                try:
                    getattr(p, step)()
                except Exception:
                    pass
            left = _still_running(left, SIGNAL_S) if left else left
        if left:                           # bounded AND accounted for (#570)
            self._out(f"[pool] teardown: worker pid(s) {[p.pid for p in left]} still "
                      f"running {SIGNAL_S:.0f} s after terminate and again after "
                      f"kill — abandoned")
        elif manager is not None and manager is not threading.current_thread():
            manager.join(SIGNAL_S)         # its workers are gone: it ends promptly

    # ── the map ──────────────────────────────────────────────────────────
    def try_map(self, fn: _t.Callable, tasks: _t.Sequence, *,
                weights: _t.Sequence[float] | None = None, chunk: int = 1,
                what: str = "", unit: str = "") -> list | None:
        """``[fn(state, t) for t in tasks]`` computed by the workers, in
        INPUT order — or ``None`` when no pool answers (module doc), and
        the caller runs its serial code.

        ``weights`` (one per task) submits the heaviest first so a long
        task does not start last; it never changes the result order.
        ``chunk`` groups that many consecutive tasks into one submission
        (thousands of tiny tasks)."""
        tasks = list(tasks)
        if not tasks:
            return []
        pending = self.begin(fn, tasks, weights=weights, chunk=chunk, what=what, unit=unit)
        return None if pending is None else pending.collect()

    def begin(self, fn: _t.Callable, tasks: _t.Sequence, *,
              weights: _t.Sequence[float] | None = None, chunk: int = 1,
              what: str = "", unit: str = "") -> "Pending | None":
        """:meth:`try_map` in two halves, for a caller with work of its OWN
        to do beside the workers: the tasks are submitted here and
        :meth:`Pending.collect` waits for them (the same bounded wait, the
        same ``None``).  ``None`` here when no pool answers."""
        tasks = list(tasks)
        if not self.parallel or not self._start():
            return None
        chunk = max(1, int(chunk))
        spans = [(i, min(i + chunk, len(tasks))) for i in range(0, len(tasks), chunk)]
        order = list(range(len(spans)))
        if weights is not None:
            w = [float(sum(weights[a:b])) for a, b in spans]
            order.sort(key=lambda k: (-w[k], k))
        ex = self._ex
        job = _ps.Job([spans[k] for k in order],
                      lambda span: ex.submit(_run, fn, tasks[span[0]:span[1]]))
        try:
            self._feeder.add(job)                  # what the slots allow now
            if job.error is not None:
                raise job.error
        except _cf.BrokenExecutor as e:
            self._give_up(f"{what or 'map'}: a worker died ({e})")
            return None
        except BaseException:
            self.close()                           # never leave workers behind
            raise
        return Pending(self, job, len(tasks), what, unit)

    def _collect(self, p: "Pending") -> list | None:
        t0 = time.perf_counter()
        out: list = [None] * p.n
        prev = _pulse.current()
        what, unit, job = p.what, p.unit, p.job
        tick = (lambda *_a: None) if self._isolate else _pulse.tick
        try:
            live: set = set()
            done_n, last = 0, time.monotonic()
            looked = last
            rested = _pause.paused_seconds()
            job.collecting = True                  # this process's slot is free
            while True:
                _pause.checkpoint()                # its workers pause too
                queued = self._unseen(job, live)
                if not live and not queued:
                    break
                tick(what or "pool", done_n, p.n, unit)
                if not self._isolate and time.monotonic() - looked >= _mem.CHECK_S:
                    looked = time.monotonic()
                    self._memory_check(what)
                done = set()
                if live:
                    done, _ = _cf.wait(live, timeout=TICK_S,
                                       return_when=_cf.FIRST_COMPLETED)
                if not done:
                    # paused seconds are no stall (``O4_Machine_Pause``)
                    last += _pause.paused_seconds() - rested
                    rested = _pause.paused_seconds()
                    if time.monotonic() - last > self._stall:
                        self._give_up(f"{what or 'map'}: no task finished in "
                                      f"{self._stall:.0f} s")
                        return None
                    if not live:
                        self._pump()               # the floor: one on our slot
                    continue
                last, rested = time.monotonic(), _pause.paused_seconds()
                live -= done
                for f in done:
                    a, b = job.futs[f]
                    out[a:b], rungs = f.result()   # a task's own error re-raises
                    _fe.add_rung_counts(rungs)
                    done_n += b - a
                self._pump()                       # its slots run the next ones
        except _cf.BrokenExecutor as e:
            self._give_up(f"{what or 'map'}: a worker died ({e})")
            return None
        except BaseException:
            self.close()                           # never leave workers behind
            raise
        finally:
            job.collecting = False
            if not self._isolate:
                _pulse.tick(*prev) if prev else _pulse.clear()
            self.wall_s += time.perf_counter() - t0
        self._pump()                               # idle slots go back now
        self.tasks_done += p.n
        return out

    def _unseen(self, job: "_ps.Job", live: set) -> int:
        """Add the job's newly submitted futures to ``live``; how many of
        its spans are not submitted yet.  Raises what stopped the feeding
        (a broken executor)."""
        feeder = self._feeder
        if job.error is not None:
            raise job.error
        if feeder is None:                         # closed under the collect
            if job.queue:
                raise _cf.BrokenExecutor("the pool was closed")
            live.update(job.new)
            job.new.clear()
            return 0
        with feeder.lock:
            live.update(job.new)
            job.new.clear()
            return len(job.queue)

    def _pump(self) -> None:
        feeder = self._feeder
        if feeder is not None:
            feeder.pump()

    def _memory_check(self, what: str) -> None:
        """THE MEMORY GUARD (``pool_memory``, issue #1980): past a ceiling
        the workers are stopped and the stage raises ``MemoryCeilingError``
        — never the serial fall-back, which would re-read the same resource
        in the build's own process."""
        try:
            reading = _mem.check(what or "pool", self.pids(), physical_ram_gb(),
                                 share())
        except _mem.MemoryCeilingError as e:
            self._dead = True
            self.reason = "memory ceiling"
            self._out(f"[pool] MEMORY CEILING: {e}")
            self.close()
            raise
        self._settle_slots(reading)

    def _settle_slots(self, reading) -> None:
        """Size the machine slots' reservation from the workers as measured
        (owner 2026-11-18): once a map has run on them, each slot keeps the
        largest worker seen times ``pool_memory.COPY_MARGIN`` booked, not
        the flat per-worker guess made before they existed."""
        workers = tuple(getattr(reading, "workers_gb", None) or ())
        if workers:
            self._worker_peak_gb = max(self._worker_peak_gb, max(workers))
        if self._held is not None and self.tasks_done and self._worker_peak_gb:
            self._held.settle(self._worker_peak_gb * _mem.COPY_MARGIN)

    def map(self, fn: _t.Callable, tasks: _t.Sequence, local: _t.Any, **kw) -> list:
        """:meth:`try_map`, with the serial answer computed HERE over
        ``local`` (this process's own state) when no pool answers."""
        got = self.try_map(fn, tasks, **kw)
        if got is not None:
            return got
        return [fn(local, t) for t in _pulse.each(list(tasks), kw.get("what") or "pool",
                                                 kw.get("unit", ""))]


class Pending:
    """Tasks a pool is working on (:meth:`WorkPool.begin`).
    :meth:`collect` is the second half of :meth:`WorkPool.try_map`: the
    answers in INPUT order, or ``None`` when the pool stopped answering —
    once; a second call returns what the first did."""

    def __init__(self, pool: WorkPool, job: "_ps.Job", n: int, what: str, unit: str) -> None:
        self.pool, self.job, self.n = pool, job, n
        self.what, self.unit = what, unit
        self._got: list | None = None
        self._done = False

    def collect(self) -> list | None:
        if not self._done:
            try:
                self._got = self.pool._collect(self)
            finally:
                self._done = True
        return self._got


# ── arrays every worker reads, shipped once ──────────────────────────────

class SharedArrays:
    """Named numpy arrays in shared memory (module doc).  ``spec`` is what
    a task carries: ``{name: (block name, dtype, shape, serial)}`` —
    ``serial`` is this process's id and a count of the sets it has shared,
    so two sets are never the same spec even where the system hands a
    later one an earlier one's block name (:func:`spec_key`).  Raises
    ``OSError`` when the machine will not give the memory — the caller
    then runs its serial code.  Use as a context manager; :meth:`close`
    unlinks the blocks."""

    def __init__(self, arrays: _t.Mapping[str, np.ndarray]) -> None:
        self._blocks: list = []
        self.spec: dict[str, tuple[str, str, tuple]] = {}
        self.nbytes = 0
        serial = (os.getpid(), next(_SERIAL))
        try:
            for name, arr in arrays.items():
                arr = np.ascontiguousarray(arr)
                blk = _shm.SharedMemory(create=True, size=max(1, arr.nbytes))
                self._blocks.append(blk)
                np.ndarray(arr.shape, arr.dtype, buffer=blk.buf)[...] = arr
                self.spec[name] = (blk.name, arr.dtype.str, tuple(arr.shape), serial)
                self.nbytes += arr.nbytes
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> "SharedArrays":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        blocks, self._blocks = self._blocks, []
        names = {blk.name for blk in blocks}
        if names.intersection(attached()):
            detach()                       # this process read them itself (one core)
        for blk in blocks:
            for step in (blk.close, blk.unlink):
                try:
                    step()
                except Exception:
                    pass


#: counts the array sets THIS process has shared (``SharedArrays.spec``)
_SERIAL = itertools.count(1)


def spec_key(spec: _t.Mapping[str, tuple]) -> tuple:
    """What makes a ``spec`` THIS set of arrays and no other: every block's
    name AND its serial.  Anything a worker keeps per spec (the attachment
    here, :func:`shared_object`, a caller's own derivation from it) is
    keyed on this, never on the block name alone — a name can come round
    again within one worker's life, a serial cannot."""
    return tuple(sorted((k, v[0], v[3]) for k, v in spec.items()))


#: the ONE spec this process is attached to: ``[key, blocks, arrays]``
_ATTACHED: list = [None, [], {}]
#: ``[block, view]`` of an earlier spec whose view a caller still holds
_HELD: list = []


def _refs(pair: list) -> int:
    """References to ``pair[1]`` as this interpreter counts them here."""
    return sys.getrefcount(pair[1])


#: what :func:`_refs` reads for a view nobody else holds
_REFS_ALONE = _refs([None, object()])


def detach() -> None:
    """Release this process's attachment NOW (module doc): the views
    :func:`attach` handed out are dropped, then every block is closed.  A
    block whose view a caller still holds (a worker's state built over it)
    is NOT closed under that view — it stays open, named by
    :func:`attached`, and is closed by the next ``attach`` / ``detach``
    after the caller has let go."""
    _key, blocks, arrays = _ATTACHED
    _ATTACHED[:] = [None, [], {}]
    waiting, _HELD[:] = _HELD + [list(p) for p in zip(blocks, arrays.values())], []
    arrays.clear()
    del arrays
    for pair in waiting:
        if _refs(pair) > _REFS_ALONE:      # a caller's own reference
            _HELD.append(pair)
            continue
        pair[1] = None
        try:
            pair[0].close()
        except Exception:
            pass


def attached() -> list[str]:
    """The names of the blocks this process still has open through
    :func:`attach` — the current spec's, and any a caller's views hold."""
    return [blk.name for blk in _ATTACHED[1]] + [pair[0].name for pair in _HELD]


def attach(spec: _t.Mapping[str, tuple]) -> dict[str, np.ndarray]:
    """The arrays of a :class:`SharedArrays` ``spec`` as READ-ONLY views,
    attached once per process (the previous spec is released —
    :func:`detach`)."""
    key = spec_key(spec)
    if _ATTACHED[0] != key:
        detach()
        blocks, arrays = [], {}
        for name, (block, dtype, shape, _serial) in spec.items():
            try:
                blk = _shm.SharedMemory(name=block, track=False)
            except TypeError:              # an interpreter before 3.13
                blk = _shm.SharedMemory(name=block)
            blocks.append(blk)
            arr = np.ndarray(tuple(shape), np.dtype(dtype), buffer=blk.buf)
            arr.flags.writeable = False
            arrays[name] = arr
        _ATTACHED[:] = [key, blocks, arrays]
    return _ATTACHED[2]


# ── one object every task of a map reads, shipped once ───────────────────

def share_object(obj: _t.Any) -> SharedArrays:
    """``obj`` pickled ONCE into shared memory, for a map whose every task
    reads the same thing (a cluster's bodies, a unit's footprints): a task
    carries the small ``.spec`` and its worker calls :func:`shared_object`.
    Raises as :class:`SharedArrays` does — the caller then runs serial."""
    raw = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    return SharedArrays({"pickle": np.frombuffer(raw, dtype=np.uint8)})


#: the object of the ONE spec this process last read: ``[key, object]``
_OBJECT: list = [None, None]


def shared_object(spec: _t.Mapping[str, tuple]) -> _t.Any:
    """The object behind a :func:`share_object` ``spec``, unpickled once
    per process (the previous one is dropped)."""
    key = spec_key(spec)
    if _OBJECT[0] != key:
        _OBJECT[:] = [key, pickle.loads(attach(spec)["pickle"].tobytes())]
    return _OBJECT[1]
