"""EXECUTED-CODE TRACE (``build_airport.py --trace-code DIR``): which code
objects under ``src`` a build runs, its pool workers included — the
measurement before an executed-code patch key (spec
``docs/specs/narrower-step-code-keys-20261130.md`` step 4).

``sys.monitoring`` PY_START, the callback returning ``DISABLE`` after a
code object's first hit.  One file per process (a spawned worker re-runs
the harness's main module and starts its own), one line per code object:
``path relative to src \\t qualname \\t first line``.  Lines are written as they
happen, so a killed worker keeps what it ran.
"""
from __future__ import annotations

import os
import sys

__all__ = ["ENV", "start", "start_from_env"]

#: The folder the traces are written to; inherited by the workers.
ENV = "O4_TRACE_CODE_DIR"


def start(directory: str, src: str) -> None:
    """Trace this process and every worker it spawns into ``directory``."""
    directory = os.path.abspath(directory)
    os.makedirs(directory, exist_ok=True)
    os.environ[ENV] = directory
    mon = sys.monitoring
    tool = mon.PROFILER_ID
    if mon.get_tool(tool) is not None:
        return
    prefix = os.path.join(os.path.realpath(src), "")
    out = open(os.path.join(directory, "%d.tsv" % os.getpid()), "a",
               encoding="utf-8", newline="\n", buffering=1)

    def hit(code, _offset):
        path = os.path.realpath(code.co_filename)
        if path.startswith(prefix):
            out.write("%s\t%s\t%d\n" % (path[len(prefix):], code.co_qualname,
                                          code.co_firstlineno))
        return mon.DISABLE

    mon.use_tool_id(tool, "o4-code-trace")
    mon.register_callback(tool, mon.events.PY_START, hit)
    mon.set_events(tool, mon.events.PY_START)


def start_from_env(src: str) -> None:
    """In a worker of a traced build: trace it too."""
    directory = os.environ.get(ENV)
    if directory:
        start(directory, src)
