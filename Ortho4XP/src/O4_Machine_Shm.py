"""SHARED-MEMORY BLOCKS ON RECORD (issue #2354).

A POSIX shared-memory block outlives every process that knew its name: a
SIGKILL of its owner together with the resource tracker leaves the memory
allocated until the machine restarts, and macOS cannot list the blocks
(69 GB on 2026-11-30).  So each block is on RECORD in :func:`record_dir`,
written before its data (:func:`note`) and struck once it is unlinked
(:func:`drop`): a file per owner, named by its pid and start time, a line
per block with its name and when it was made.

The directory is in the user's own home, read from the account and not
from ``$HOME`` or the ledger's variable: the test suite and the lanes
redirect both, and a killed test run's blocks are the ones that leaked.
:func:`sweep` — run when an engine or harness claims its role and before
the memory gate reads the machine — unlinks the blocks whose owner is gone.

An owner is gone when no process has its pid, or the one that has it
started at another time (``O4_Process_Liveness.alive``); where that cannot be
told, the block is kept.  A record that cannot be read unlinks nothing.
Windows frees a block with its last handle: nothing is recorded there.

Standard library only; it never raises into a build.
"""
from __future__ import annotations

import atexit
import contextlib
import functools
import os
import re
import sys
import threading
import time

import O4_Machine_Memory as _MEM
import O4_Process_Liveness as _PROCESS

_POSIX = sys.platform != "win32"

if _POSIX:                                 # module level: a freezer sees it
    import _posixshmem
    import pwd as _pwd

__all__ = ["note", "drop", "record_dir", "sweep"]

#: a process's log: its pid and start time (``x``: unknown)
_FILE = re.compile(r"shm-([0-9]{1,10})-([0-9]{1,20}|x)\.log\Z")
#: the block names ``multiprocessing.shared_memory`` gives; a line naming
#: anything else is no record, and nothing else is ever unlinked
_LINE = re.compile(rb"([+-])(psm_[0-9a-f]+)(?: [0-9.]+)?\Z")


@functools.lru_cache(maxsize=None)
def record_dir() -> str:
    """Where every process of this user records its blocks."""
    home = os.path.expanduser("~")
    if _POSIX:
        with contextlib.suppress(KeyError):
            home = _pwd.getpwuid(os.getuid()).pw_dir or home
    return os.path.join(home, ".ortho4xp", "machine_shm")


class _Log:
    """One process's record file: ``+name time`` a block made, ``-name`` a
    block unlinked, one appended write each (a file per block cost 150 us,
    an appended line 4).  Emptied whenever no block is left."""

    def __init__(self, pid: int, born) -> None:
        self.pid = pid
        self.path = os.path.join(record_dir(), "shm-%d-%s.log" % (
            pid, "x" if born is None else born))
        os.makedirs(record_dir(), exist_ok=True)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        self.live: set = set()

    def add(self, name: str) -> None:
        self.live.add(name)
        os.write(self.fd, b"+%s %.3f\n" % (name.encode("ascii"), time.time()))

    def remove(self, name: str) -> None:
        self.live.discard(name)
        if self.live:
            os.write(self.fd, b"-%s\n" % name.encode("ascii"))
        else:
            os.ftruncate(self.fd, 0)


#: this process's log (a forked child opens its own)
_LOG: list = []
_LOG_LOCK = threading.Lock()


def _forked() -> None:
    """In a forked child: neither the parent's log nor a lock held at the
    fork is this process's."""
    global _LOG_LOCK
    _LOG_LOCK = threading.Lock()
    for log in _LOG:
        with contextlib.suppress(OSError):
            os.close(log.fd)
    _LOG.clear()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forked)


@atexit.register
def _leave() -> None:
    """A clean exit with no block left leaves no file."""
    for log in _LOG:
        if not log.live:
            _MEM._remove(log.path)


def note(name: str) -> None:
    """Record block ``name``, just created by this process."""
    if not _POSIX:
        return
    with _LOG_LOCK, contextlib.suppress(OSError):
        if not _LOG:
            pid = os.getpid()
            _LOG.append(_Log(pid, (_PROCESS.identity(pid) or (None,))[0]))
        _LOG[0].add(name)


def drop(name: str) -> None:
    """Block ``name`` is unlinked: its record goes."""
    if not _POSIX:
        return
    with _LOG_LOCK, contextlib.suppress(OSError):
        if _LOG and name in _LOG[0].live:
            _LOG[0].remove(name)


def _blocks(path: str) -> "list | None":
    """The blocks the log at ``path`` leaves standing (its whole, well-formed
    lines: a write cut short came before the block's data); ``None`` when it
    cannot be read."""
    try:
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\n")[:-1]
    except OSError:
        return None
    left: dict = {}
    for line in lines:
        got = _LINE.match(line)
        if got is None:
            continue
        if got[1] == b"+":
            left[got[2].decode("ascii")] = True
        else:
            left.pop(got[2].decode("ascii"), None)
    return list(left)


def sweep() -> int:
    """Unlink every recorded block whose owner is gone, and drop its
    record; returns how many blocks were freed.  Any number of processes
    may sweep at once: one wins each name."""
    if not _POSIX:
        return 0
    try:
        files = os.listdir(record_dir())
    except OSError:
        return 0
    freed = 0
    for file in files:
        owner = _FILE.match(file)
        if owner is None:
            continue
        pid, born = int(owner[1]), None if owner[2] == "x" else int(owner[2])
        if pid <= 0 or _PROCESS.alive(pid, born):
            continue
        path = os.path.join(record_dir(), file)
        names = _blocks(path)
        if names is None:
            continue
        kept = False
        for name in names:
            try:
                _posixshmem.shm_unlink("/" + name)
                freed += 1
            except FileNotFoundError:
                pass                       # unlinked: only its record was left
            except OSError:
                kept = True                # still there: the next sweep's
        if not kept:
            _MEM._remove(path)
    return freed
