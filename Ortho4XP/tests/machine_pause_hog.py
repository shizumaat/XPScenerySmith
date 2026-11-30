"""Processes of ``test_machine_pause``: a synthetic airport build holding a
few tens of megabytes, and the processes around it.  Run as a script:
``hog OUT PEAK_MB SECONDS ID`` or ``parent PIDFILE OUT LAUNCHER`` or ``governor``."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import O4_Build_Peaks as PEAKS  # noqa: E402
import O4_Machine_Builds as BUILDS  # noqa: E402
import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Machine_Pause as PAUSE  # noqa: E402

MB = 1 << 20
PAUSE.POLL_S = 0.05
PEAKS.SAMPLE_S = 0.1
PEAKS.RATE_S = 0.6
BUILDS.STATE_S = 0.1


def hog(out, peak_mb, seconds, ident, job=None):
    """Grow to ``peak_mb`` in steps over ``seconds``, a safe point at each."""
    held, events = [], []
    job = job or {"id": ident, "icao": ident.upper(), "tile": [1, 2], "est": seconds,
           "gb": peak_mb / 1024.0, "points": [], "starts": {}}
    with BUILDS.Running(job, on_park=lambda: events.append("park"),
                        on_resume=lambda s: events.append("resume")):
        steps = 40
        for _ in range(steps):
            held.append(bytearray(os.urandom(int(peak_mb * MB / steps))))
            time.sleep(seconds / steps)
            PAUSE.checkpoint()
        rows = BUILDS.peaks()
        paused = PAUSE.paused_seconds()
    done = {"pid": os.getpid(), "bytes": sum(len(b) for b in held),
            "events": events, "paused": paused, "peaks": rows}
    Path(out).write_text(json.dumps(done), encoding="utf-8", newline="\n")
    return done


#: a build's computation between two safe points, in a module of its own
_SPIN = """
def spin(seconds, inside):
    end = clock() + seconds
    while clock() < end:
        inside()
"""


def quiet(out, seconds, ident, how):
    """A build that calls no safe point for ``seconds``: ``compute`` only
    computes; ``lock`` holds a lock others wait for; ``wait`` stands in a
    module that waits (``subprocess``)."""
    import O4_Machine_Interrupt as INTERRUPT
    INTERRUPT.ENTRIES = INTERRUPT.ENTRIES | {("__main__", "quiet")}
    where = {"__name__": "subprocess" if how == "wait" else "auto_patch_v2.x",
             "clock": time.monotonic}
    exec(compile(_SPIN, "spin", "exec"), where)
    events = []
    job = {"id": ident, "icao": ident, "tile": [1, 2], "est": seconds,
           "gb": 0.1, "points": [], "starts": {}}
    with BUILDS.Running(job, on_park=lambda: events.append("park"),
                        on_resume=lambda s: events.append("resume")):
        if how == "lock":
            with PAUSE.holding():
                where["spin"](seconds, int)
        else:
            where["spin"](seconds, int)
    Path(out).write_text(json.dumps(events), encoding="utf-8", newline="\n")


def worker(out, job, peak_mb, seconds):
    """An airport worker's task (``driver._build_write_verify_one``)."""
    return hog(out, peak_mb, seconds, job["id"], job)


def child(out):
    from auto_patch_v2.airport.pool import exit_with_parent
    exit_with_parent()
    hog(out, 20.0, 8.0, "child")


def parent(pidfile, out, launcher):
    """A tile's process: it runs the governor too (asking for a pause for
    ever) and is killed while its build is parked."""
    import multiprocessing as mp

    import O4_Process_Environment as PE
    if launcher == "posix_spawn":
        assert PE.spawn_workers_without_fork()
    request = MEMORY.ask_pause(None, ["child"], True)
    proc = mp.get_context("spawn").Process(target=child, args=(out,))
    proc.start()
    while True:
        request = MEMORY.ask_pause(request, ["child"], True)
        rows = MEMORY._builds_stated()
        if rows.get("child", {}).get("parked"):
            Path(pidfile).write_text(str(proc.pid), encoding="utf-8", newline="\n")
        time.sleep(0.05)


def governor(ident):
    """A governor asking ``ident`` to pause until it is killed."""
    request = None
    while True:
        request = MEMORY.ask_pause(request, [ident], False)
        time.sleep(0.05)


if __name__ == "__main__":
    what, args = sys.argv[1], sys.argv[2:]
    if what == "hog":
        hog(args[0], float(args[1]), float(args[2]), args[3])
    elif what == "quiet":
        quiet(args[0], float(args[1]), *args[2:])
    elif what == "parent":
        parent(*args)
    else:
        governor(*args)
