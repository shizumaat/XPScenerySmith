"""THE DECK END LINE IS FLUSH — v2 verify's reader of the census family
``deck_end_flush`` (spec ``deck-end-anchors-20261103`` §6; owner RULINGS
2026-10-30a (1), 2026-11-03c; issue #1715).

The publication's ``deck_anchors`` names every pack hard deck's end-line
stations and tops; a station whose emitted elevation stands off the deck's
one zero (the mean over every station of ``z − top``) plus its end line's
top by more than ``[bridge] deck_flush_m``, a rolled-on vertex of its end
EDGE that is no station off the same (#2363 R4, ``edge``), or a held anchor
off the level it was pinned at, is a row — joined at the canonical identity as the pin
families are (``verify/pins._by_ll``).  The census reads the same record
(``check_grade_lib/families/deck_end_flush``)."""
from __future__ import annotations

from .frame import Patch, Row, row
from .pins import JOIN_DP, _by_ll

__all__ = ["FAMILY_DECK_END_FLUSH", "deck_end_flush", "deck_edge_vertices"]

FAMILY_DECK_END_FLUSH = "deck_end_flush"


def _key(lat, lon) -> tuple[float, float]:
    return round(float(lat), JOIN_DP), round(float(lon), JOIN_DP)


def _read(ends, by_ll) -> list:
    """``(key, z, shape, top)`` of every station of one object, each once."""
    read, seen = [], set()
    for r in ends:
        for k, top in _station_tops(r):
            if k in by_ll and k not in seen:
                seen.add(k)
                read.append((k, *by_ll[k], top))
    return read


def _station_tops(r) -> list:
    """``(key, top)`` per station of one end line's record: its own top
    where the slab falls along the line (#2241, ``station_tops``), else
    the line's ``top_y``."""
    top = float(r.get("top_y") or 0.0)
    st = list(r.get("station_tops") or ())
    pts = list(r.get("stations") or ())
    own = st if len(st) == len(pts) else [top] * len(pts)
    return [(_key(lat, lon), float(t)) for (lat, lon), t in zip(pts, own, strict=True)]


def _edge_tops(ends) -> list:
    """``(key, top)`` of every end-edge vertex the records publish
    (``deck_anchor.sidecar_records`` ``edge``, #2363 R4)."""
    return [(_key(lat, lon), float(t)) for r in ends for lat, lon, t in r.get("edge") or ()]


def _held_want(r) -> float:
    """A held anchor's level at its pinned vertex ``at`` (#2241: moved by
    that station's own top off the line's)."""
    k = _key(*r["at"])
    own = dict(_station_tops(r))
    return float(r["z_m"]) + own.get(k, float(r.get("top_y") or 0.0)) - float(r.get("top_y") or 0.0)


def deck_edge_vertices(p: Patch) -> set[int]:
    """The vertex ids of every station of a pinned RUNWAY deck anchor in the
    publication's ``deck_anchors`` — where the runway's crown floor stands
    down as on a tile-seam pin (``constraints/runway_profile._deck_edge``)."""
    want = {_key(lat, lon) for r in (p.publication.get("deck_anchors") or ())
            if r.get("pinned") and r.get("family") == "runway"
            for lat, lon in r.get("stations") or ()}
    if not want:
        return set()
    return {vid for vid, ll in p.ll.items() if _key(*ll[:2]) in want}


def deck_end_flush(p: Patch) -> list[Row]:
    """The family's rows (module doc)."""
    recs = p.publication.get("deck_anchors") or ()
    if not recs:
        return []
    by_ll = _by_ll(p)
    flush = float(p.law.tables.structures.bridge.deck_flush_m)
    # #2112: one zero per object PLATE (``constraints/deck_lines.plate_of``);
    # RULINGS 2026-11-18i (b): one per END LINE of a graded span
    by_obj: dict[tuple[str, int, str], list] = {}
    for r in recs:
        if r.get("witness") == "generated":
            # RULINGS 2026-11-19s (1): a generated deck's top IS the solved
            # pavement over its ring (``geom/coons_patch``): flush by
            # construction, never one plane to be read against
            continue
        by_obj.setdefault((str(r.get("object")), int(r.get("plate") or 0),
                           str(r.get("end")) if r.get("graded") else ""), []).append(r)
    out: list[Row] = []

    def add(k, z: float, want: float, sh) -> None:
        xy = p.to_m(*k)
        out.append(row(FAMILY_DECK_END_FLUSH, (sh.role,), p.side(sh.role), abs(z - want),
                       None, None, None, xy, xy, sh.ref, sh.ref, lat=k[0], lon=k[1]))
    for _oid, ends in sorted(by_obj.items()):
        read = _read(ends, by_ll)
        if read:
            zero = sum(z - top for _k, z, _sh, top in read) / len(read)
            for k, z, sh, top in read:
                if abs(z - zero - top) > flush:
                    add(k, z, zero + top, sh)
            # #2363 R4: every rolled-on vertex of an end EDGE, read against
            # the zero its stations make and never entering it
            seen = {k for k, *_r in read}
            for k, top in _edge_tops(ends):
                if k in by_ll and k not in seen:
                    seen.add(k)
                    z, sh = by_ll[k]
                    if abs(z - zero - top) > flush:
                        add(k, z, zero + top, sh)
        for r in ends:
            if r.get("pinned") and not r.get("yielding") and r.get("at"):
                k = _key(*r["at"])
                if k in by_ll and abs(by_ll[k][0] - _held_want(r)) > flush:
                    add(k, by_ll[k][0], _held_want(r), by_ll[k][1])
    out.sort(key=lambda q: -float(q["magnitude_m"]))
    return out
