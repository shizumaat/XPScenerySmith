"""apt.dat reader — the X-Plane 1100/1200 record grammar, rewritten from
the v1 reference (``apt_dat_reader.py`` rows 106-121 / 531-610; owner
decision 2026-09-03d #3: loaders are rewritten, v1 is reference only).

Records read (Appendix A §4):

* ``1``     airport header (elevation ft, ICAO, name); ``1302`` metadata
            (``datum_lat`` / ``datum_lon`` = the airport reference point);
* ``100``   runway (width, surface, two 9-token end blocks);
* ``102``   helipad (parsed and REPORTED, never graded — M0 §4 step 1);
* ``110``   pavement header + ``111``-``114`` node rows (beziers
            flattened, first contour = exterior, later contours = holes);
* ``120``   linear feature (painted line) + node rows, ``115``/``116``
            terminate an OPEN polyline, ``113``/``114`` close a ring;
* ``130``   boundary + node rows;
* ``1201``  taxi node; ``1202`` taxi edge; ``1206`` ground-vehicle edge;
* ``1300``  startup location; ``1301`` its ramp-start attributes (the ICAO
            size class A-F, :func:`_startup_width_class`).

Coordinates leave this module as ``(lon, lat)`` degrees; ``load.py``
projects them into the frame.  Bezier flattening follows the apt.dat
1100 spec conventions (a node's control point applies to the segment it
starts; the NEXT node's control point is mirrored through that node) and
the v1 tessellation bounds (sagitta 0.4 m, vertex spacing ≥ 0.5 m, a
corner-softening curve deviating < 1.5 m is a straight chord — user
2026-05-04; user 2026-07-05 minimum-node profile).  No environment reads.
"""
from __future__ import annotations

import bisect
import dataclasses as _dc
import hashlib
import io
import math
import mmap
import os
import re
import typing as _t

# TOP-LEVEL on purpose (not a lazy function-level import): PyInstaller
# only sees what it can read statically, and a lazy third-party import
# shipped a broken frozen engine on 2026-09-10.  ``O4_Scenery_Packs`` is
# a stdlib-only top-level module — importing it breaks no v2 law (it is
# not a v1 ``auto_patch`` module) and costs nothing.
import O4_Scenery_Packs as _scenery_packs

LonLat = tuple[float, float]

__all__ = [
    "AptRunway", "AptHelipad", "AptPavement", "AptLine", "AptBoundary",
    "AptTaxiNode", "AptTaxiEdge", "AptStartup", "AptAirport",
    "read_airport_block", "parse_airport_block", "find_apt_dat",
    "select_apt_dat",
    "global_candidates", "file_has_airport", "block_sha256", "airports_in",
    "segment_points",
]

# Row types (apt.dat 1100 / 1200).
ROW_AIRPORT = 1
ROW_RUNWAY = 100
ROW_WATER_RUNWAY = 101
ROW_HELIPAD = 102
ROW_PAVEMENT = 110
ROW_NODE = 111
ROW_NODE_BEZIER = 112
ROW_CLOSE = 113
ROW_CLOSE_BEZIER = 114
ROW_END = 115
ROW_END_BEZIER = 116
ROW_LINE = 120
ROW_BOUNDARY = 130
ROW_TAXI_NODE = 1201
ROW_TAXI_EDGE = 1202
ROW_TRUCK_EDGE = 1206
ROW_STARTUP = 1300
ROW_STARTUP_ATTRS = 1301
ROW_METADATA = 1302
_HEADER_ROWS = (1, 16, 17)
_NODE_ROWS = (ROW_NODE, ROW_NODE_BEZIER, ROW_CLOSE, ROW_CLOSE_BEZIER)

FT_TO_M = 0.3048

# Tessellation bounds (v1 CURVE_SAGITTA_MAX_M / CURVE_MIN_VERTEX_SPACING_M /
# BEZIER_FLATTEN_DEV_M, here as plain constants: no environment reads).
SAGITTA_MAX_M = 0.4
MIN_VERTEX_SPACING_M = 0.5
FLATTEN_DEVIATION_M = 1.5
_LAT_SCALE = 111320.0


@_dc.dataclass(frozen=True)
class AptRunway:
    """Row 100.  ``ends`` = two ``(designator, lat, lon, displaced_m,
    overrun_m)`` tuples; ``surface`` the raw apt.dat code."""

    width_m: float
    surface: int
    ends: tuple[tuple[str, float, float, float, float],
                tuple[str, float, float, float, float]]
    #: each end's runway MARKINGS code (row 100, 0 none, 1 visual, 2
    #: non-precision, 3 precision, 4 UK non-precision, 5 UK precision) —
    #: the apt.dat half of the instrument witness (owner RULINGS
    #: 2026-10-15m (2)); ``(0, 0)`` where the row carries no number
    markings: tuple[int, int] = (0, 0)
    #: each end's APPROACH LIGHTING code (0 none, 1 ALSF-I, 2 ALSF-II, 3
    #: Calvert, 4 Calvert ILS Cat II/III, 5 SSALR …) and TOUCHDOWN-ZONE
    #: lights (0 / 1) — the Cat II/III witness (RULINGS 2026-10-15m (2))
    approach_lights: tuple[int, int] = (0, 0)
    tdz_lights: tuple[int, int] = (0, 0)
    #: the raw row-100 SHOULDER code (field 4): its hundreds are the
    #: shoulder WIDTH in metres beyond each runway edge (owner RULINGS
    #: 2026-10-20n: "727 means 7 m, Asphalt D; width = code // 100"),
    #: read through :func:`shoulder_width_m`
    shoulder: int = 0


@_dc.dataclass(frozen=True)
class AptHelipad:
    """Row 102: reported, not graded."""

    name: str
    lat: float
    lon: float
    heading_deg: float
    length_m: float
    width_m: float
    surface: int


@_dc.dataclass(frozen=True)
class AptPavement:
    """Row 110 + contours.  ``rings[0]`` is the exterior; each ring is
    an unclosed ``(lon, lat)`` list."""

    index: int
    surface: int
    smoothness: float
    orientation_deg: float
    description: str
    rings: tuple[tuple[LonLat, ...], ...]


@_dc.dataclass(frozen=True)
class AptLine:
    """Row 120 painted line: ``points`` unclosed; ``closed`` when the
    contour ended with 113/114; ``line_type`` the FIRST node's type."""

    index: int
    description: str
    line_type: int
    points: tuple[LonLat, ...]
    closed: bool


@_dc.dataclass(frozen=True)
class AptBoundary:
    """Row 130 + contours (exterior first)."""

    index: int
    description: str
    rings: tuple[tuple[LonLat, ...], ...]


@_dc.dataclass(frozen=True)
class AptTaxiNode:
    """Row 1201."""

    id: int
    lat: float
    lon: float
    usage: str
    label: str


@_dc.dataclass(frozen=True)
class AptTaxiEdge:
    """Rows 1202 (``kind`` = ``runway`` / ``taxiway_X``) and 1206
    (``kind`` = ``truck``)."""

    a: int
    b: int
    one_way: bool
    kind: str
    name: str


@_dc.dataclass(frozen=True)
class AptStartup:
    """Row 1300 (+ its 1301 attributes)."""

    name: str
    lat: float
    lon: float
    heading_deg: float
    kind: str
    traffic: str
    #: the 1301 ramp-start ICAO SIZE CLASS (``A``-``F``) of the largest
    #: aircraft the start takes; ``""`` where no 1301 row follows — a
    #: design-letter witness (owner RULINGS 2026-11-07a)
    width_class: str = ""


@_dc.dataclass(frozen=True)
class AptAirport:
    """One parsed airport block, in degrees."""

    icao: str
    name: str
    elevation_ft: float
    metadata: _t.Mapping[str, str]
    runways: tuple[AptRunway, ...]
    helipads: tuple[AptHelipad, ...]
    pavements: tuple[AptPavement, ...]
    lines: tuple[AptLine, ...]
    boundaries: tuple[AptBoundary, ...]
    taxi_nodes: _t.Mapping[int, AptTaxiNode]
    taxi_edges: tuple[AptTaxiEdge, ...]
    truck_edges: tuple[AptTaxiEdge, ...]
    startups: tuple[AptStartup, ...]
    #: row 101 WATER runway ends, ``((lat, lon), ...)`` — a seaplane base
    #: (header 16) authors nothing else; read only as a placement witness
    water_ends: tuple[tuple[float, float], ...] = ()

    def reference_point(self) -> tuple[float, float]:
        """``(lat, lon)`` of the airport reference point: the 1302
        ``datum_lat``/``datum_lon`` when authored, else the mean of the
        FIRST non-empty witness in this order — runway ends, pavement
        exteriors, helipads, water runway ends, boundary exteriors, taxi
        nodes, startups.

        A block carrying none of them (no geometry at all) raises
        ``ValueError``.  A heliport block (row 17) authors only a row-102
        helipad — no runway, no pavement — and used to raise here, failing
        the whole tile's airport (#1355, #1356); a seaplane base (row 16)
        authors only row-101 water runways and did the same (#1897)."""
        md = self.metadata
        if "datum_lat" in md and "datum_lon" in md:
            try:
                return (float(md["datum_lat"]), float(md["datum_lon"]))
            except ValueError:
                pass
        witnesses = (
            lambda: [(e[1], e[2]) for r in self.runways for e in r.ends],
            lambda: [(p[1], p[0]) for pv in self.pavements
                     for ring in pv.rings[:1] for p in ring],
            lambda: [(h.lat, h.lon) for h in self.helipads],
            lambda: list(self.water_ends),
            lambda: [(p[1], p[0]) for b in self.boundaries
                     for ring in b.rings[:1] for p in ring],
            lambda: [(n.lat, n.lon) for n in self.taxi_nodes.values()],
            lambda: [(s.lat, s.lon) for s in self.startups],
        )
        pts: list[tuple[float, float]] = []
        for witness in witnesses:
            pts = witness()
            if pts:
                break
        if not pts:
            raise ValueError(f"{self.icao}: no reference point derivable")
        return (sum(p[0] for p in pts) / len(pts),
                sum(p[1] for p in pts) / len(pts))


# ── file access ──────────────────────────────────────────────────────────
#
# ENCODING IS PINNED, NOT INHERITED (lane ``aptstamp`` 2026-09-17): every
# apt.dat read here opens ``encoding="utf-8", errors="replace"``, the same
# pair v1's ``apt_dat_reader`` has always used (:837).  These reads used to
# take the LOCALE default, so a frozen app launched with no ``LANG`` (or a
# non-UTF-8 one) could decode a pack's non-ASCII airport name differently
# from the indexer that judged the same file — a difference in what is
# SELECTED and in ``block_sha256``, on a machine nobody can reproduce.

def _is_header_for(toks: list[str], icao: str) -> bool:
    return (len(toks) >= 5 and toks[0] in ("1", "16", "17")
            and toks[4].upper() == icao)


def _block_answers(block: list[str], icao: str) -> bool:
    """Whether ``block`` is ``icao``'s: its header ident, or a ``1302
    icao_code`` row naming it (#2332: Global Airports heads Port Allen
    ``PAK`` and carries ``1302 icao_code PHPA``, the name CIFP uses)."""
    if not block:
        return False
    if _is_header_for(block[0].split(), icao):
        return True
    for line in block[1:]:
        toks = line.split()
        if (len(toks) >= 3 and toks[0] == "1302" and toks[1] == "icao_code"
                and toks[2].upper() == icao):
            return True
    return False


# ── ONE PASS PER FILE, NOT THREE PER AIRPORT (issue #45) ────────────────
# ``find_apt_dat`` costs THREE sequential line-by-line scans of the whole
# apt.dat per airport — ``file_has_airport``, then ``_has_pavement`` and
# ``airside_claim``, both through ``read_airport_block``.  Against X-Plane
# 12's ~500 MB ``Global Scenery/Global Airports/Earth nav data/apt.dat``
# that measured 2.0-2.5 s + 0.7-1.0 s per Global-Airports airport on the
# owner's install (warm page cache), so the boundary PREFLIGHT for tile
# +40-077 — which the spec (§C.2) promises is CHEAP — took 20.1 s for
# SEVEN airports.  Batched over five tiles on one worker thread it blew
# through ``BuildModel.boundaryPreflightTimeoutSeconds = 60``, the app
# gave up and enqueued with NO policy, the engine's unattended default
# (skip) applied, and the owner — who had "Ask me every time" set — got
# no dialog and a console line blaming their boundary choice.
#
# So: ONE pass per file per process builds ``{ICAO: (start, end)}`` byte
# offsets, and both readers seek.  The index is keyed by the file's
# identity AND its ``(mtime_ns, size)``, so an apt.dat rewritten under a
# running engine (a pack update, a re-download) re-indexes instead of
# serving stale offsets.
#
# WHY THE INDEX PASS IS BINARY AND THE BLOCK READ IS NOT: the offsets
# have to be byte offsets to be seekable, and ``TextIOWrapper.tell()``
# per line is far dearer than the scan it replaces.  Binary splits lines
# on ``\n`` ONLY, where text mode also breaks on a lone ``\r`` — so a
# (hypothetical) CR-only apt.dat would index fewer headers than the scan
# found.  It can never be read wrongly: the block read decodes the
# sought bytes through the SAME ``utf-8``/``errors="replace"`` decoder
# with the SAME universal-newline translation, and VERIFIES that the
# first line it lands on is the header it asked for — anything else
# falls back to the linear scan.  ``block_sha256`` therefore cannot move.
#
# ALIASES (#2332): a block also answers the ICAO its ``1302 icao_code``
# row names — 1,430 Global Airports blocks head a local ident (``PAK``)
# and carry the ICAO CIFP names them by (``PHPA``).  The lookup holds
# both; a real header ident always wins over another block's alias, and
# :func:`airports_in` lists header idents only.
_BLOCK_INDEX: dict[str, tuple[tuple[int, int], dict[str, tuple[int, int]],
                              dict[str, tuple[int, int]]]] = {}
_BOUNDARY_ROWS = frozenset(("1", "16", "17", "99"))


def _file_identity(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


#: A line that MAY be a block boundary: it starts with ``1``, ``16``,
#: ``17`` or ``99`` and no ASCII digit follows (``100``/``110``/``1300`` are
#: not).  A SUPERSET of the boundary rows — every candidate is still judged
#: by the row's own tokens — found by the C regex engine instead of a
#: Python loop over every line (the 383 MB Global Airports apt.dat: 12.4 M
#: lines, 2.2 s per process, measured 2026-11-24; now 0.4 s).
_BOUNDARY_HEAD = re.compile(rb"(?:1[67]?|99)(?![0-9])")
_BOUNDARY_NEXT = re.compile(rb"\n(?:1[67]?|99)(?![0-9])")
_ICAO_CODE_ROW = re.compile(rb"\n1302[ \t]+icao_code[ \t]+([^\s]+)")


def _boundary_candidates(buf) -> _t.Iterator[int]:
    """The byte offset of every line of ``buf`` that may be a boundary
    row, in file order."""
    if _BOUNDARY_HEAD.match(buf):
        yield 0
    for match in _BOUNDARY_NEXT.finditer(buf):
        yield match.start() + 1


def _build_block_index(path: str) -> dict[str, tuple[int, int]]:
    """``{ICAO: (start_byte, end_byte)}`` for every airport block in
    ``path``, in ONE binary pass.

    The boundaries are exactly :func:`read_airport_block`'s: a block runs
    from its ``1``/``16``/``17`` header to the start of the next such row
    or the ``99`` terminator, EOF otherwise.  A repeated ICAO keeps the
    FIRST block — the scan breaks out at the next boundary and never
    reaches the second either.  Lines split on ``\\n`` alone, as a binary
    file's line iteration does; only the candidate lines
    (:func:`_boundary_candidates`) are decoded and tokenised.
    """
    index: dict[str, tuple[int, int]] = {}
    open_icao: str | None = None
    open_start = 0
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        buf = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) if size else b""
        try:
            end_of_file = len(buf)
            for start in _boundary_candidates(buf):
                end = buf.find(b"\n", start)
                raw = buf[start:end_of_file if end < 0 else end + 1]
                toks = raw.decode("utf-8", "replace").split()
                if toks and toks[0] in _BOUNDARY_ROWS:
                    if open_icao is not None:
                        index.setdefault(open_icao, (open_start, start))
                        open_icao = None
                    if toks[0] != "99" and len(toks) >= 5:
                        open_icao = toks[4].upper()
                        open_start = start
        finally:
            if isinstance(buf, mmap.mmap):
                buf.close()
    if open_icao is not None:
        index.setdefault(open_icao, (open_start, end_of_file))
    return index


def _with_aliases(path: str, index: dict[str, tuple[int, int]]
                  ) -> dict[str, tuple[int, int]]:
    """``index`` plus every ``1302 icao_code`` alias mapped to its
    block's span; a header ident is never displaced, and of two blocks
    naming one alias the first keeps it."""
    spans = sorted(index.values())
    starts = [s for s, _e in spans]
    lookup = dict(index)
    with open(path, "rb") as fh:
        if not os.fstat(fh.fileno()).st_size:
            return lookup
        buf = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            for match in _ICAO_CODE_ROW.finditer(buf):
                k = bisect.bisect_right(starts, match.start()) - 1
                if k < 0 or match.start() >= spans[k][1]:
                    continue        # outside every indexed block
                alias = match.group(1).decode("utf-8", "replace").upper()
                lookup.setdefault(alias, spans[k])
        finally:
            buf.close()
    return lookup


def _indexes(path: str) -> tuple[dict[str, tuple[int, int]],
                                 dict[str, tuple[int, int]]] | None:
    """``(header idents, lookup with aliases)`` for ``path``, cached and
    rebuilt when the file moved; ``None`` when it cannot be read."""
    identity = _file_identity(path)
    if identity is None:
        return None
    cached = _BLOCK_INDEX.get(path)
    if cached is not None and cached[0] == identity:
        return cached[1], cached[2]
    try:
        index = _build_block_index(path)
        lookup = _with_aliases(path, index)
    except OSError:
        return None
    # Re-stat: a file rewritten DURING the pass indexed a mix of both
    # versions, so it is used once and never cached under either
    # identity.  (Two threads racing the same file simply index it
    # twice; the dict assignment itself is atomic.)
    if _file_identity(path) == identity:
        _BLOCK_INDEX[path] = (identity, index, lookup)
    return index, lookup


def _block_index(path: str) -> dict[str, tuple[int, int]] | None:
    """The cached lookup for ``path`` (header idents and ``icao_code``
    aliases); ``None`` when the file cannot be read at all (the callers'
    existing "no such airport" answer)."""
    both = _indexes(path)
    return None if both is None else both[1]


def _decode_block(raw: bytes) -> list[str]:
    """``raw`` as the text-mode reader would have produced it — the same
    decoder, the same universal-newline translation, the same
    ``rstrip("\n")`` per line."""
    stream = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8",
                              errors="replace")
    return [line.rstrip("\n") for line in stream]


def _scan_airport_block(path: str, icao: str) -> list[str] | None:
    """The pre-index linear scan — the fallback, and the twins' oracle
    (``path`` is already the read frame): the header ident first, else
    the first block whose ``1302 icao_code`` names ``icao``."""
    return _scan_header_block(path, icao) or _scan_alias_block(path, icao)


def _scan_alias_block(path: str, icao: str) -> list[str] | None:
    block: list[str] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            toks = line.split()
            if toks and toks[0] in _BOUNDARY_ROWS:
                if _block_answers(block, icao):
                    return block
                block = [] if toks[0] == "99" or len(toks) < 5 else [line.rstrip("\n")]
            elif block:
                block.append(line.rstrip("\n"))
    return block if _block_answers(block, icao) else None


def _scan_header_block(path: str, icao: str) -> list[str] | None:
    out: list[str] = []
    inside = False
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            toks = line.split()
            if toks and toks[0] in _BOUNDARY_ROWS:
                if inside:
                    break
                inside = _is_header_for(toks, icao)
            if inside:
                out.append(line.rstrip("\n"))
    return out or None


def airports_in(path: str) -> tuple[str, ...]:
    """Every header ident with a block in ``path``, sorted (#1653: the
    airports of one pack; ``icao_code`` aliases are not listed twice);
    ``()`` when the file cannot be read."""
    both = _indexes(path)
    return tuple(sorted(both[0])) if both else ()


def file_has_airport(path: str, icao: str) -> bool:
    """Whether ``path`` starts an airport block for ``icao`` (its header
    ident or its ``1302 icao_code``)."""
    icao = icao.upper()
    index = _block_index(path)
    if index is None:
        return False
    return icao in index


def read_airport_block(path: str, icao: str) -> list[str] | None:
    """The lines of ``icao``'s block (header included, up to the next
    header or the ``99`` terminator), or ``None``.  ``icao`` may be the
    block's header ident or its ``1302 icao_code`` (#2332)."""
    icao = icao.upper()
    # #1916: a pack apt.dat the app stripped of its flatten flag is read
    # as shipped (``apt_flatten.read_path``, the one apt.dat read frame)
    from .apt_flatten import read_path
    path = read_path(path)
    index = _block_index(path)
    if index is None:
        return None
    span = index.get(icao)
    if span is None:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(span[0])
            raw = fh.read(span[1] - span[0])
    except OSError:
        return None
    block = _decode_block(raw)
    # THE SAFETY VALVE: the bytes we landed on must be this airport's
    # header.  Any disagreement between the binary index and the text
    # reader (a lone-CR file, a torn read) falls back to the scan rather
    # than returning a block from the wrong airport.
    if _block_answers(block, icao):
        return block
    return _scan_airport_block(path, icao)


def block_sha256(block: list[str]) -> str:
    """sha256 of the block text — the airport's own signature (the whole
    Global Airports file is hundreds of MB; the block is what is read)."""
    h = hashlib.sha256()
    for line in block:
        h.update(line.encode("utf-8", "replace"))
        h.update(b"\n")
    return h.hexdigest()


def _has_pavement(path: str, icao: str) -> bool:
    block = read_airport_block(path, icao)
    return bool(block) and any(ln.startswith("110 ") for ln in block)


def global_candidates(xplane_root: str) -> tuple[str, ...]:
    """Where a Global Airports block lives, in precedence order: the XP12
    ``Global Scenery`` layout, the XP11 ``Custom Scenery`` one, then the
    stock default apt.dat."""
    return (os.path.join(xplane_root, "Global Scenery", "Global Airports",
                         "Earth nav data", "apt.dat"),
            os.path.join(xplane_root, "Custom Scenery", "Global Airports",
                         "Earth nav data", "apt.dat"),
            os.path.join(xplane_root, "Resources", "default scenery",
                         "default apt dat", "Earth nav data", "apt.dat"))


#: ``{(xplane_root, ICAO): (install identity, chosen, chosen identity)}``
#: -- the SELECTION map beside ``_BLOCK_INDEX``.  A selection lists every
#: Custom Scenery pack (4,000+ on the owner's install) and stats each
#: pack's apt.dat; tile selection asks it for every in-tile airport, and
#: the Airports card and the boundary preflight run tile selection on
#: every selection change and press.  Re-derived when the install moves:
#: the Custom Scenery folder or ``scenery_packs.ini`` (a pack added,
#: removed, enabled or disabled), a Global Airports candidate, or the
#: chosen file itself.
_SELECTION: dict[tuple[str, str], tuple] = {}


def _install_identity(xplane_root: str) -> tuple:
    custom_root = os.path.join(xplane_root, "Custom Scenery")
    return (_file_identity(custom_root),
            _file_identity(os.path.join(custom_root, "scenery_packs.ini")),
            tuple(_file_identity(p) for p in global_candidates(xplane_root)))


def find_apt_dat(xplane_root: str, icao: str) -> str | None:
    """The apt.dat that serves ``icao`` (:func:`_find_apt_dat`), from the
    selection map while the install has not moved."""
    icao = icao.upper()
    key = (xplane_root, icao)
    identity = _install_identity(xplane_root)
    cached = _SELECTION.get(key)
    if (cached is not None and cached[0] == identity
            and (cached[1] is None or _file_identity(cached[1]) == cached[2])):
        return cached[1]
    chosen = _find_apt_dat(xplane_root, icao)
    _SELECTION[key] = (identity, chosen,
                       _file_identity(chosen) if chosen else None)
    return chosen


def _find_apt_dat(xplane_root: str, icao: str) -> str | None:
    """The apt.dat that serves ``icao``.

    §44 (1) (owner RULINGS 2026-09-15f): THE PACK IS STILL THE PACK — the
    first Custom Scenery pack IN X-PLANE'S PRIORITY ORDER
    (``O4_Scenery_Packs.load_order``: unlisted packs, then the enabled
    ``scenery_packs.ini`` rows top to bottom; ``Global Airports`` excluded)
    whose apt.dat carries the ICAO is what X-Plane renders, so it is what
    v2 reads.  #1887: this was the ALPHABETICAL order, under which SBSP's
    ``SBSP Scenery_pack`` (ini row 1095) beat the ``c_BRA … GloballArt``
    pack the sim draws (row 132) because ``S`` sorts before ``c``; the
    ``Earth nav data`` folder is matched without regard to case
    (``O4_Scenery_Packs.earth_nav_data``).  It reads: its runways, lights,
    lines, startups, metadata and its DSF objects.  Among SEVERAL custom
    packs the TOP one wins whether or not its block carries row-110
    pavement (owner RULINGS 2026-11-05, #1887, replacing v1's "first with
    pavement" tie-break): X-Plane draws that pack's airport, and
    ``airport/borrow.py`` supplies the pavement it lacks.  Among the Global
    Airports candidates the first with pavement still wins.  The old
    tail — "a pack without pavement is the fallback of last resort", under
    which a
    pavement-less custom pack LOST the selection to Global Airports and
    its objects were never read — is DELETED; ``airport/borrow.py``
    (§44 (2), (3)) does that work by borrowing the PAVEMENT alone.

    A pack DISABLED in ``Custom Scenery/scenery_packs.ini`` is IGNORED
    (owner RULINGS 2026-09-17b): X-Plane does not load it, so it is not
    what the sim renders and it is not evidence about the ground.  It
    cannot win the selection here, and — because this selector feeds the
    object-anchor worklist — it can no longer be REWRITTEN by the rebake
    either.  A sole-source disabled pack leaves the airport to Global
    Airports; the airport is still built, from what the sim draws.  The
    rules live in :mod:`O4_Scenery_Packs` (the ONE derivation site).

    With no custom pack the Global Airports block serves, in
    :func:`global_candidates` order.
    """
    icao = icao.upper()
    custom_root = os.path.join(xplane_root, "Custom Scenery")
    cands: list[str] = []
    if os.path.isdir(custom_root):
        for entry in _scenery_packs.load_order(custom_root):
            if entry == "Global Airports":
                continue
            p = os.path.join(_scenery_packs.earth_nav_data(
                os.path.join(custom_root, entry)), "apt.dat")
            if os.path.isfile(p) and file_has_airport(p, icao):
                return p        # RULINGS 2026-11-05: the top pack, pavement or not
    for p in global_candidates(xplane_root):
        if os.path.isfile(p) and file_has_airport(p, icao):
            cands.append(p)
    for c in cands:
        if _has_pavement(c, icao):
            return c
    return cands[0] if cands else None


def select_apt_dat(xplane_root: str, icao: str) -> str | None:
    """THE apt.dat that serves ``icao`` — v2's OWN selector, called once.

    ONE SELECTOR, ONE DATUM (lane ``aptstamp`` 2026-09-17).  Until this
    existed auto_patch carried TWO apt.dat policies: the driver's gate and
    freshness stamp re-derived v1's
    ``osm_load._pick_best_apt_dat_against_osm`` (custom pack carrying a
    1201/1202 taxi network, ELSE fall back to Global Airports), while the
    build read ``auto_patch_v2.airport.apt_dat.find_apt_dat`` (§44 (1):
    the pack is the pack — the first custom pack with row-110 pavement,
    never a Global fallback).  MEASURED on the owner's install 2026-09-17:
    of 1,327 CIFP airports carried by a custom pack the two disagreed at
    **225** (220 of them v1=Global Airports vs v2=the custom pack; 5
    custom-vs-custom, incl. KAUS, YMML, KJAN, MPTO, PAKD).  For each of
    those the patch header stamped — and the gate re-derived — a file the
    build never opened: editing the pack v2 DID read left the patch
    reading "current" and a stale patch was reused.

    The build is the authority, so the gate follows the build: every v1-
    side caller (the freshness gate, the stamp, the "no apt.dat in this
    install" skip line, the DSF object-anchor worklist) resolves through
    HERE, and nothing re-implements the policy.
    """
    return find_apt_dat(xplane_root, icao)


# ── block parser ─────────────────────────────────────────────────────────


def parse_airport_block(block: list[str], icao: str | None = None
                        ) -> AptAirport:
    """Parse one airport block (``read_airport_block`` output).  The
    airport carries ``icao`` — the name it was read by, which may be the
    block's ``1302 icao_code`` alias (#2332) — else the header ident."""
    head = block[0].split()
    if len(head) < 5:
        raise ValueError("apt.dat block: malformed header")
    elevation_ft = float(head[1])
    icao = (icao or head[4]).upper()
    name = " ".join(head[5:])
    metadata: dict[str, str] = {}
    runways: list[AptRunway] = []
    helipads: list[AptHelipad] = []
    pavements: list[AptPavement] = []
    lines: list[AptLine] = []
    boundaries: list[AptBoundary] = []
    taxi_nodes: dict[int, AptTaxiNode] = {}
    taxi_edges: list[AptTaxiEdge] = []
    truck_edges: list[AptTaxiEdge] = []
    startups: list[AptStartup] = []
    water_ends: list[tuple[float, float]] = []

    # Contour-block state: header tokens + node rows.
    kind: int | None = None
    header: list[str] = []
    rows: list[list[str]] = []

    def flush() -> None:
        nonlocal kind, header, rows
        if kind == ROW_PAVEMENT:
            pv = _pavement(header, rows, len(pavements))
            if pv is not None:
                pavements.append(pv)
        elif kind == ROW_BOUNDARY:
            bd = _boundary(header, rows, len(boundaries))
            if bd is not None:
                boundaries.append(bd)
        elif kind == ROW_LINE:
            ln = _line(header, rows, len(lines))
            if ln is not None:
                lines.append(ln)
        kind, header, rows = None, [], []

    for raw in block[1:]:
        toks = raw.split()
        if not toks:
            continue
        try:
            rt = int(toks[0])
        except ValueError:
            continue
        if rt in (ROW_PAVEMENT, ROW_BOUNDARY, ROW_LINE):
            flush()
            kind, header = rt, toks
            continue
        if rt in _NODE_ROWS:
            if kind is not None:
                rows.append(toks)
            continue
        if rt in (ROW_END, ROW_END_BEZIER):
            if kind == ROW_LINE:
                rows.append(toks)
                flush()
            continue
        flush()
        if rt == ROW_RUNWAY:
            rw = _runway(toks)
            if rw is not None:
                runways.append(rw)
        elif rt == ROW_HELIPAD:
            hp = _helipad(toks)
            if hp is not None:
                helipads.append(hp)
        elif rt == ROW_WATER_RUNWAY and len(toks) >= 9:
            # 101 width buoys  name lat lon  name lat lon
            try:
                water_ends += [(float(toks[4]), float(toks[5])),
                               (float(toks[7]), float(toks[8]))]
            except ValueError:
                pass
        elif rt == ROW_TAXI_NODE and len(toks) >= 5:
            try:
                n = AptTaxiNode(int(toks[4]), float(toks[1]), float(toks[2]),
                                toks[3], " ".join(toks[5:]))
                taxi_nodes[n.id] = n
            except ValueError:
                pass
        elif rt == ROW_TAXI_EDGE and len(toks) >= 5:
            try:
                taxi_edges.append(AptTaxiEdge(
                    int(toks[1]), int(toks[2]), toks[3] == "oneway",
                    toks[4], " ".join(toks[5:])))
            except ValueError:
                pass
        elif rt == ROW_TRUCK_EDGE and len(toks) >= 4:
            try:
                truck_edges.append(AptTaxiEdge(
                    int(toks[1]), int(toks[2]), toks[3] == "oneway",
                    "truck", " ".join(toks[4:])))
            except ValueError:
                pass
        elif rt == ROW_STARTUP and len(toks) >= 6:
            try:
                startups.append(AptStartup(
                    " ".join(toks[6:]), float(toks[1]), float(toks[2]),
                    float(toks[3]), toks[4], toks[5]))
            except ValueError:
                pass
        elif rt == ROW_STARTUP_ATTRS and startups:
            cls = _startup_width_class(toks)
            if cls:
                startups[-1] = _dc.replace(startups[-1], width_class=cls)
        elif rt == ROW_METADATA and len(toks) >= 2:
            metadata[toks[1]] = " ".join(toks[2:])
    flush()
    return AptAirport(icao, name, elevation_ft, metadata, tuple(runways),
                      tuple(helipads), tuple(pavements), tuple(lines),
                      tuple(boundaries), taxi_nodes, tuple(taxi_edges),
                      tuple(truck_edges), tuple(startups), tuple(water_ends))


def _startup_width_class(toks: list[str]) -> str:
    """``1301 <size class A-F> <operation type> <airlines>``: the ramp
    start's ICAO size class, upper case; ``""`` for a row without one."""
    cls = toks[1].strip().upper() if len(toks) >= 2 and int(toks[0]) == ROW_STARTUP_ATTRS else ""
    return cls if len(cls) == 1 and "A" <= cls <= "F" else ""


def _runway(toks: list[str]) -> AptRunway | None:
    """``100 width surface shoulder smoothness centerline edge_lights
    distance_signs <end_a:9> <end_b:9>``; an end block is ``desig lat lon
    displaced blastpad markings approach tdz reil``."""
    if len(toks) < 26:
        return None
    try:
        width = float(toks[1])
        surface = int(toks[2])
        ends = []
        codes: list[tuple[int, int, int]] = []   # markings, lights, tdz
        for i in (8, 17):
            e = toks[i:i + 9]
            ends.append((e[0], float(e[1]), float(e[2]), float(e[3]),
                         float(e[4])))
            codes.append(tuple(_int_field(e, k) for k in (5, 6, 7)))
    except (ValueError, IndexError):
        return None
    return AptRunway(width, surface, (ends[0], ends[1]),
                     (codes[0][0], codes[1][0]), (codes[0][1], codes[1][1]),
                     (codes[0][2], codes[1][2]), _int_field(toks, 3))


def shoulder_width_m(code: int) -> float:
    """THE SHOULDER WIDTH a row-100 shoulder code states, in metres beyond
    each runway edge: ``code // 100`` (owner RULINGS 2026-10-20n — "727
    means 7 m, Asphalt D").  A legacy code (0 none, 1 asphalt, 2 concrete)
    states a surface and no width: 0."""
    return float(max(int(code), 0) // 100)


def _int_field(block: list[str], k: int) -> int:
    """An optional integer code of a row-100 end block; ``0`` when the row
    is trimmed short of it or carries no number."""
    v = block[k] if k < len(block) else ""
    return int(v) if v.lstrip("-").isdigit() else 0


def _helipad(toks: list[str]) -> AptHelipad | None:
    """``102 name lat lon heading length width surface ...``."""
    if len(toks) < 8:
        return None
    try:
        return AptHelipad(toks[1], float(toks[2]), float(toks[3]),
                          float(toks[4]), float(toks[5]), float(toks[6]),
                          int(toks[7]))
    except ValueError:
        return None


def _pavement(header: list[str], rows: list[list[str]],
              index: int) -> AptPavement | None:
    try:
        surface = int(header[1])
        smooth = float(header[2])
        orient = float(header[3])
    except (ValueError, IndexError):
        return None
    rings = [tuple(r) for r in _contours(rows, closed_only=True) if len(r) >= 3]
    if not rings:
        return None
    return AptPavement(index, surface, smooth, orient,
                       " ".join(header[4:]).strip(), tuple(rings))


def _boundary(header: list[str], rows: list[list[str]],
              index: int) -> AptBoundary | None:
    rings = [tuple(r) for r in _contours(rows, closed_only=True) if len(r) >= 3]
    if not rings:
        return None
    return AptBoundary(index, " ".join(header[1:]).strip(), tuple(rings))


def _line(header: list[str], rows: list[list[str]],
          index: int) -> AptLine | None:
    if not rows:
        return None
    closed = int(rows[-1][0]) in (ROW_CLOSE, ROW_CLOSE_BEZIER)
    pts = _tessellate(rows, closed)
    if len(pts) < 2:
        return None
    try:
        line_type = int(rows[0][3]) if int(rows[0][0]) == ROW_NODE else \
            int(rows[0][5])
    except (ValueError, IndexError):
        line_type = 0
    return AptLine(index, " ".join(header[1:]).strip(), line_type,
                   tuple(pts), closed)


def _contours(rows: list[list[str]], closed_only: bool
              ) -> list[list[LonLat]]:
    """Split node rows into contours at each 113/114 (or 115/116) and
    tessellate each."""
    out: list[list[LonLat]] = []
    cur: list[list[str]] = []
    for r in rows:
        cur.append(r)
        rt = int(r[0])
        if rt in (ROW_CLOSE, ROW_CLOSE_BEZIER):
            out.append(_tessellate(cur, True))
            cur = []
        elif rt in (ROW_END, ROW_END_BEZIER):
            if not closed_only:
                out.append(_tessellate(cur, False))
            cur = []
    return out


# ── bezier flattening ────────────────────────────────────────────────────

def _xy(r: list[str]) -> LonLat:
    return (float(r[2]), float(r[1]))


def _ctrl(r: list[str]) -> LonLat | None:
    if int(r[0]) in (ROW_NODE_BEZIER, ROW_CLOSE_BEZIER, ROW_END_BEZIER):
        try:
            return (float(r[4]), float(r[3]))
        except (ValueError, IndexError):
            return None
    return None


def _mirror(p: LonLat, about: LonLat) -> LonLat:
    return (2 * about[0] - p[0], 2 * about[1] - p[1])


def _metres(a: LonLat, b: LonLat, lon_scale: float) -> float:
    return math.hypot((a[0] - b[0]) * lon_scale, (a[1] - b[1]) * _LAT_SCALE)


def _bezier(p0: LonLat, ctrls: tuple[LonLat, ...], p3: LonLat,
            n: int) -> list[LonLat]:
    """Quadratic (one control) or cubic (two) samples, ``n`` segments."""
    pts: list[LonLat] = []
    for i in range(n + 1):
        t = i / n
        u = 1.0 - t
        if len(ctrls) == 1:
            c = ctrls[0]
            pts.append((u * u * p0[0] + 2 * u * t * c[0] + t * t * p3[0],
                        u * u * p0[1] + 2 * u * t * c[1] + t * t * p3[1]))
        else:
            c1, c2 = ctrls
            b0, b1, b2, b3 = u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3
            pts.append((b0 * p0[0] + b1 * c1[0] + b2 * c2[0] + b3 * p3[0],
                        b0 * p0[1] + b1 * c1[1] + b2 * c2[1] + b3 * p3[1]))
    return pts


def _segments_for(a: LonLat, ctrls: tuple[LonLat, ...], b: LonLat,
                  lon_scale: float) -> int:
    """Adaptive segment count: enough for the sagitta bound, never denser
    than the minimum vertex spacing (v1 ``_effective_bezier_segments``)."""
    span = 0.0
    prev = a
    for p in (*ctrls, b):
        span += _metres(prev, p, lon_scale)
        prev = p
    chord = _metres(a, b, lon_scale)
    if chord < 1e-9:
        return 1
    ux = (b[0] - a[0]) * lon_scale / chord
    uy = (b[1] - a[1]) * _LAT_SCALE / chord
    dev = 0.0
    for c in ctrls:
        wx = (c[0] - a[0]) * lon_scale
        wy = (c[1] - a[1]) * _LAT_SCALE
        dev = max(dev, abs(wx * uy - wy * ux))
    if dev <= 1e-9:
        return 1
    n_sag = math.ceil(math.sqrt(dev / SAGITTA_MAX_M))
    n_sp = int(span // MIN_VERTEX_SPACING_M)
    return max(1, min(n_sag, n_sp))


def _tessellate(rows: list[list[str]], closed: bool) -> list[LonLat]:
    """Flatten a contour's node rows into ``(lon, lat)`` vertices."""
    n = len(rows)
    if n < 2:
        return [_xy(r) for r in rows]
    lon_scale = _LAT_SCALE * math.cos(math.radians(float(rows[0][1])))
    out: list[LonLat] = []
    last = n if closed else n - 1
    for i in range(last):
        a_row, b_row = rows[i], rows[(i + 1) % n]
        a, b = _xy(a_row), _xy(b_row)
        if not out or out[-1] != a:
            out.append(a)
        if a == b:
            continue
        ca, cb = _ctrl(a_row), _ctrl(b_row)
        if ca is None and cb is None:
            continue
        if ca is not None and cb is not None:
            ctrls: tuple[LonLat, ...] = (ca, _mirror(cb, b))
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            dev = 0.5 * max(_metres(ctrls[0], mid, lon_scale),
                            _metres(ctrls[1], mid, lon_scale))
        else:
            c = ca if ca is not None else _mirror(cb, b)  # type: ignore[arg-type]
            ctrls = (c,)
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            dev = 0.5 * _metres(c, mid, lon_scale)
        if dev < FLATTEN_DEVIATION_M:
            continue
        for p in _bezier(a, ctrls, b, _segments_for(a, ctrls, b, lon_scale))[1:-1]:
            if out[-1] != p:
                out.append(p)
    if not closed:
        b = _xy(rows[-1])
        if not out or out[-1] != b:
            out.append(b)
    return _sparsify(out, closed, lon_scale)


def segment_points(a: list[str], b: list[str]) -> list[LonLat]:
    """One node-to-node segment of a contour, flattened: ``a`` and ``b``
    are node rows as tokens (``111``-``116``); ``a``'s control point and
    ``b``'s mirrored one shape it, as in :func:`_tessellate`.  The writer
    (``apt_edit``) clips contours segment by segment with this, so a
    segment keeps the line / light codes of the node it starts at."""
    return _tessellate([a, b], False)


def _sparsify(pts: list[LonLat], closed: bool,
              lon_scale: float) -> list[LonLat]:
    """Douglas-Peucker at the sagitta bound; a ring keeps its first vertex
    and antipode so it stays a ring (v1 ``_sparsify_ring_points``)."""
    if len(pts) < (4 if closed else 3):
        return pts

    def perp(p: LonLat, s: LonLat, e: LonLat) -> float:
        sx, sy = (e[0] - s[0]) * lon_scale, (e[1] - s[1]) * _LAT_SCALE
        px, py = (p[0] - s[0]) * lon_scale, (p[1] - s[1]) * _LAT_SCALE
        seg = math.hypot(sx, sy)
        return math.hypot(px, py) if seg < 1e-9 else abs(px * sy - py * sx) / seg

    def dp(seq: list[LonLat]) -> list[LonLat]:
        if len(seq) < 3:
            return list(seq)
        s, e = seq[0], seq[-1]
        best_i, best_d = 0, -1.0
        for i in range(1, len(seq) - 1):
            d = perp(seq[i], s, e)
            if d > best_d:
                best_i, best_d = i, d
        if best_d <= SAGITTA_MAX_M:
            return [s, e]
        return dp(seq[:best_i + 1])[:-1] + dp(seq[best_i:])

    if not closed:
        return dp(pts)
    half = len(pts) // 2
    first = dp(pts[:half + 1])
    second = dp(pts[half:] + [pts[0]])
    ring = first[:-1] + second[:-1]
    return ring if len(ring) >= 3 else pts
