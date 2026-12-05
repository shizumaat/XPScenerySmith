"""Is a process id alive?  One answer for POSIX and Windows (#83).

``os.kill(pid, 0)`` is the POSIX idiom and it is NOT portable.  On
Windows ``signal.CTRL_C_EVENT == 0``, so CPython routes ``os.kill(pid, 0)``
to ``GenerateConsoleCtrlEvent(CTRL_C_EVENT, pid)``: for a pid that is not a
console process-group leader it raises ``OSError`` (WinError 87) whether
the process is alive or dead, and for one that IS a group leader it
delivers a Ctrl-C to it.  Never a liveness probe.

Measured consequence (Windows CI, #83): the band-fetch lock's stale test
wrote a DEAD child's pid, the probe raised ``OSError`` instead of
``ProcessLookupError``, the owner was read as "undeterminable", and the
waiter polled the 1,800 s mtime fallback until pytest-timeout killed the
xdist worker at 600 s — the ``node down: Not properly terminated`` that
then INTERNALERRORed the loadgroup scheduler.

:func:`pid_is_alive` returns ``True``/``False`` when it can tell and
``None`` when it cannot (permission, platform API absent).
:func:`identity` / :func:`alive` say WHICH process holds a pid (its start
time), so a recycled number is never taken for its earlier holder (#570).
Top-level imports only (PyInstaller sees them).
"""

from __future__ import annotations

import ctypes
import os
import sys

_WINDOWS = sys.platform == "win32"

# Win32 constants.
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87


def _windows_pid_is_alive(pid: int):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (
        ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.GetExitCodeProcess.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    if not handle:
        error = ctypes.get_last_error()
        if error == _ERROR_INVALID_PARAMETER:
            return False            # no such process
        if error == _ERROR_ACCESS_DENIED:
            return True             # exists, owned by someone else
        return None
    try:
        exit_code = ctypes.c_uint32()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return None
        # A process object outlives its process while any handle to it is
        # open (e.g. a Popen that was waited on); it is dead once it has
        # an exit code.  (A process that EXITED with 259 reads as alive —
        # the documented GetExitCodeProcess caveat.)
        return exit_code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def pid_is_alive(pid: int):
    """``True`` alive, ``False`` gone, ``None`` undeterminable."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if _WINDOWS:
        try:
            return _windows_pid_is_alive(pid)
        except (OSError, AttributeError):
            return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                 # exists, another user's
    except OSError:
        return None
    return True


# ── who a pid is: its start time and command (#570) ─────────────────────

_K32: list = []


def _kernel32():
    """``kernel32`` under prototypes of our own (never the shared
    ``ctypes.windll`` ones another module may have typed differently)."""
    if _K32:
        return _K32[0]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    k32.WaitForSingleObject.restype = ctypes.c_uint32
    k32.GetProcessTimes.argtypes = (ctypes.c_void_p,) * 5
    k32.QueryFullProcessImageNameW.argtypes = (
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32))
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    _K32.append(k32)
    return k32


def _windows_identity(pid: int) -> tuple | None:
    """``(creation time, image path)`` of the RUNNING process ``pid``."""
    k32 = _kernel32()
    # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, else SYNCHRONIZE alone
    # (a process that may be waited for but not asked who it is)
    handle = k32.OpenProcess(0x00101000, False, int(pid)) or \
        k32.OpenProcess(0x00100000, False, int(pid))
    if not handle:
        return None
    try:
        if k32.WaitForSingleObject(handle, 0) != 0x102:        # not WAIT_TIMEOUT
            return None
        times = [ctypes.c_uint64() for _ in range(4)]          # four FILETIMEs
        born = times[0].value if k32.GetProcessTimes(
            handle, *[ctypes.byref(t) for t in times]) else None
        size = ctypes.c_uint32(32768)
        path = ctypes.create_unicode_buffer(size.value)
        image = path.value if k32.QueryFullProcessImageNameW(
            handle, 0, path, ctypes.byref(size)) else ""
        return born or None, image
    finally:
        k32.CloseHandle(handle)


class _ProcBsdInfo(ctypes.Structure):
    """macOS ``struct proc_bsdinfo`` (``<sys/proc_info.h>``, 136 bytes)."""
    _fields_ = ([(name, ctypes.c_uint32) for name in (
        "flags", "status", "xstatus", "pid", "ppid", "uid", "gid", "ruid", "rgid",
        "svuid", "svgid", "rfu_1")] + [("comm", ctypes.c_char * 16),
                                       ("name", ctypes.c_char * 32)] +
                [(name, ctypes.c_uint32) for name in (
                    "nfiles", "pgid", "pjobc", "e_tdev", "e_tpgid")] +
                [("nice", ctypes.c_int32), ("start_tvsec", ctypes.c_uint64),
                 ("start_tvusec", ctypes.c_uint64)])


_LIBPROC: list = []


def _darwin_identity(pid: int) -> tuple | None:
    """``(start time in µs, executable path)`` from ``libproc`` — the
    kernel's own record, and no child process to ask it (``ps`` would be a
    fork from a process that owns pools)."""
    if not _LIBPROC:
        _LIBPROC.append(ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True))
    lib, info = _LIBPROC[0], _ProcBsdInfo()
    got = lib.proc_pidinfo(ctypes.c_int(int(pid)), ctypes.c_int(3),    # PROC_PIDTBSDINFO
                           ctypes.c_uint64(0), ctypes.byref(info),
                           ctypes.c_int(ctypes.sizeof(info)))
    if got != ctypes.sizeof(info):
        return None, ""                    # running, but not ours to ask about
    path = ctypes.create_string_buffer(4096)
    lib.proc_pidpath(ctypes.c_int(int(pid)), path, ctypes.c_uint32(len(path)))
    return (info.start_tvsec * 1_000_000 + info.start_tvusec,
            path.value.decode("utf-8", "replace") or info.name.decode("utf-8", "replace"))


def _posix_identity(pid: int) -> tuple | None:
    """``(start time, command)`` of process ``pid``: ``/proc`` on Linux (the
    start in clock ticks since boot), ``libproc`` on macOS; elsewhere a
    running process is ``(None, "")`` — the pid alone decides there."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    try:
        if sys.platform == "darwin":
            return _darwin_identity(pid)
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as handle:
            born = int(handle.read().rsplit(")", 1)[1].split()[19])
        with open(f"/proc/{int(pid)}/cmdline", "rb") as handle:
            command = handle.read().replace(b"\0", b" ").decode("utf-8", "replace")
        return born, command.strip()
    except (FileNotFoundError, ProcessLookupError):
        try:                               # no /proc here — or it has just ended
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return None
        except PermissionError:
            pass
        return None, ""
    except (OSError, ValueError, IndexError, AttributeError):
        return None, ""


def identity(pid: int) -> tuple | None:
    """``(born, command)`` of the process that holds ``pid`` NOW, ``None``
    when none is running.  ``born`` is its start time as the system keeps
    it (equal on every read of the same process; ``None`` where it cannot
    be asked), ``command`` its command line — the image path on Windows."""
    return _windows_identity(pid) if sys.platform == "win32" else _posix_identity(pid)


def alive(pid: int, born=None) -> bool:
    """Is process ``pid`` still running?  With ``born`` (:func:`identity`'s,
    read while it was known to run): is THAT process still running — a pid
    held by a process born at another time is somebody else (#570).
    Where either start time is unknown the pid alone decides."""
    now = identity(pid)
    if now is None:
        return False
    return born is None or now[0] is None or now[0] == born
