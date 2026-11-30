"""The engine's process environment: what it must NOT hand to the
processes it starts.

macOS libmalloc reads every ``MallocStackLogging*`` variable at process
start — ``MallocStackLogging=0`` included, since presence is what it
tests — and prints a ``MallocStackLogging: …`` line to stderr in every
process that inherits one.  The engine starts one process per worker,
so a variable left in the environment that launched the app (Xcode's
memory diagnostics, a shell, ``launchctl setenv``) floods the engine
log with one line per worker (owner 2026-11-17, ``engine-stderr.log``:
7,216 "can't turn off malloc stack logging" lines in one run).  The
variables are REMOVED, never set to 0.  The Mac app strips the same
family before it launches the engine (``OrthoProcessRunner.environment``
in SceneryKit); this strip covers every other way in (the Qt window,
a terminal, the harness) and the engine's own children.
"""
import os
import sys

__all__ = ["spawn_workers_without_fork", "strip_malloc_stack_logging"]

#: variable-name prefixes libmalloc's stack logging answers to; the
#: ``__XPC_`` form is how launchd forwards one into an XPC service.
MALLOC_DEBUG_PREFIXES = ("MallocStackLogging", "__XPC_MallocStackLogging")


def _fold(name):
    """Windows names environment variables case-insensitively and
    ``os.environ`` upper-cases its keys there; macOS and Linux do not."""
    return name.upper() if os.name == "nt" else name


_PREFIXES = tuple(_fold(p) for p in MALLOC_DEBUG_PREFIXES)


def strip_malloc_stack_logging(environ=None):
    """Remove every ``MallocStackLogging*`` variable from ``environ``
    (default ``os.environ``, so every later child inherits the clean
    set); answer the names removed, sorted."""
    env = os.environ if environ is None else environ
    names = sorted(k for k in list(env) if _fold(k).startswith(_PREFIXES))
    for name in names:
        del env[name]
    return names


def _spawnv_without_fork(path, args, passfds):
    """``multiprocessing.util.spawnv_passfds`` through ``posix_spawn``.

    Each descriptor in ``passfds`` is copied aside and back in the CHILD:
    the copy has no close-on-exec, and no other child started at the same
    moment inherits it (as clearing the flag here would allow)."""
    keep = {int(fd) for fd in passfds}
    aside = next(n for n in range(3, len(keep) + 4) if n not in keep)
    actions = []
    for fd in sorted(keep):
        actions += [(os.POSIX_SPAWN_DUP2, fd, aside),
                    (os.POSIX_SPAWN_DUP2, aside, fd),
                    (os.POSIX_SPAWN_CLOSE, aside)]
    return os.posix_spawn(os.fsdecode(path), args, os.environ,
                          file_actions=actions)


def spawn_workers_without_fork(platform=None):
    """macOS: every ``multiprocessing`` child starts by ``posix_spawn``.

    The stdlib's "spawn" start method still forks before it execs.  In an
    engine that has used PROJ, PROJ's ``pthread_atfork`` handler closes
    ``proj.db`` in the forked child and crashes in ``os_log`` before the
    exec (#2309: SIGSEGV, "crashed on child side of fork pre-exec"), so the
    worker never starts and macOS shows a crash report.  The subprocess
    launches take ``posix_spawn`` already
    (``O4_UI_Utils.external_tool_keyword_arguments``).  Answers whether the
    launcher was replaced; other platforms keep theirs."""
    if (platform or sys.platform) != "darwin":
        return False
    import multiprocessing.util
    multiprocessing.util.spawnv_passfds = _spawnv_without_fork
    return True
