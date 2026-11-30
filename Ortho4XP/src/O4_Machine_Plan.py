"""THE MEMORY PLAN — which waiting airport builds may start now (#2307,
#2159; the 2026-11-30 review of the memory gate).

A flat booking (one peak for a build's whole life) starves the largest
build and keeps room empty that a build needs only in its last phase.  The
plan lays every build over TIME instead: what a running build is expected
to hold from now on, then every waiting one, longest first and across all
tiles of the run, at the earliest moment it fits beside them.  A build that
does not fit now RESERVES that moment, so a shorter one starts now only
where it does not delay it.

Everything is a guess from recorded builds; a build that holds more than
its record scales its own future, and a waiting one starts with what this
run's builds have been worth against their records.  The GOVERNOR
(``O4_Machine_Governor``) is what keeps the machine inside its room when
the guesses are wrong: the plan overcommits without it, so the plan runs
only beside one.

Pure: no clock, no ledger, standard library only.  A build is a dict:
``id``, ``est`` (work seconds), ``points`` (``[[work seconds, GB], …]``,
empty with no record), ``gb`` (the flat booking); a running one also ``w``
(work seconds done), ``held`` (GB) and ``rate`` (GB/s)."""
from __future__ import annotations

__all__ = ["CELLS", "MIN_CELL_S", "cell_seconds", "curve", "expected", "left",
           "starts"]

#: the plan's grid: this many cells, none shorter than ``MIN_CELL_S``
CELLS = 240
MIN_CELL_S = 10.0
#: a build above its record scales the rest of it by at most this (a small
#: early phase read 2 GB over says little about a solve an hour away)
MAX_FACTOR = 1.5
#: a build with no record: how much of its growth so far it may grow again
COLD_GROWTH = 0.5


def _level(points, w: float) -> float:
    """The recorded GB at work second ``w`` (linear between points, the
    higher of two at one second, the last one's after the end)."""
    if not points:
        return 0.0
    before = None
    for at, gb in points:
        if at > w:
            if before is None:
                return gb
            span = at - before[0]
            return before[1] + (gb - before[1]) * (w - before[0]) / span
        before = (at, gb) if before is None or at > before[0] \
            else (at, max(gb, before[1]))
    return before[1]


def _between(points, a: float, b: float) -> float:
    """The most the record holds anywhere from second ``a`` to ``b``."""
    return max([_level(points, a), _level(points, b)]
               + [gb for at, gb in points if a <= at <= b])


def _factor(row) -> float:
    """What ``row`` (running) holds against its record: 1 to MAX_FACTOR."""
    recorded = _level(row["points"], row["w"])
    if recorded <= 1.0:
        return 1.0
    return min(MAX_FACTOR, max(1.0, row["held"] / recorded))


def _cold(row) -> float:
    """A running build with no record: flat, its booking or its growth."""
    return max(row["gb"], row["held"] + COLD_GROWTH * row["rate"] * row["w"])


def expected(row, ahead_s: float) -> float:
    """What running ``row`` is expected to hold ``ahead_s`` from now."""
    grows = row["held"] + row["rate"] * ahead_s
    if not row["points"]:
        return grows
    return max(grows, _factor(row) * _between(
        row["points"], row["w"], row["w"] + ahead_s))


def left(row) -> float:
    """The predicted memory ``row`` (running) has left to grow."""
    if not row["points"]:
        return max(0.0, _cold(row) - row["held"])
    return max(0.0, _factor(row) * _between(
        row["points"], row["w"], float("inf")) - row["held"])


def _remaining(row) -> float:
    """The work seconds ``row`` has left."""
    return row["est"] - row.get("w", 0.0)


def cell_seconds(rows) -> float:
    """The grid's cell for these builds: the horizon is twice the longest."""
    longest = max([r["est"] for r in rows] or [0.0])
    return max(MIN_CELL_S, 2.0 * longest / CELLS)


def curve(row, dt: float, scale: float = 1.0) -> list:
    """What ``row`` holds in each cell from now (or from its start, scaled
    by ``scale``, when it is waiting) until it ends; a running build past
    its estimate has no end."""
    running = "held" in row
    w = row["w"] if running else 0.0
    f = _factor(row) if running else scale
    flat = None
    if not row["points"]:
        flat = _cold(row) if running else row["gb"]
    over = running and w >= row["est"]
    out = []
    for k in range(CELLS):
        if not over and k and w + k * dt >= row["est"]:
            break
        gb = flat if flat is not None else f * _between(
            row["points"], w + k * dt, w + (k + 1) * dt)
        out.append(max(gb, row["held"]) if running else gb)
    return out


def _order(row):
    """Longest first; among equals the order they came in."""
    return (-_remaining(row), row["id"])


def starts(running, pending, room_gb: float, slots: int) -> list:
    """The ids of ``pending`` that may start now, longest first: beside
    ``running`` in ``room_gb`` (everything those hold included) and at most
    ``slots`` builds at once, none of them delaying a longer one."""
    pending = sorted(pending, key=_order)
    dt = cell_seconds(list(running) + pending)
    use, count = [0.0] * CELLS, [0] * CELLS
    ratios = []
    for row in running:
        for k, gb in enumerate(curve(row, dt)):
            use[k] += gb
            count[k] += 1
        if row["points"] and _level(row["points"], row["w"]) > 1.0:
            ratios.append(_factor(row))
    scale = sorted(ratios)[len(ratios) // 2] if ratios else 1.0
    out = []
    for row in pending:
        wants = curve(row, dt, scale)
        at = _earliest(wants, use, count, room_gb, slots)
        if at is None:
            continue
        for k, gb in enumerate(wants[:CELLS - at]):
            use[at + k] += gb
            count[at + k] += 1
        if at == 0:
            out.append(row["id"])
    return out


def _earliest(wants, use, count, room_gb, slots) -> "int | None":
    """The first cell ``wants`` fits from, to its end or the grid's."""
    at = 0
    while at < CELLS:
        for k, gb in enumerate(wants):
            cell = at + k
            if cell >= CELLS:
                return at
            if use[cell] + gb > room_gb + 1e-9 or count[cell] >= slots:
                # nothing starting at or before this full cell fits unless
                # it needs less there
                at += 1
                break
        else:
            return at
    return None
