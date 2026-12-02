"""#2363 spec ramp2 R3-R5: a FOOTED frame's stated zero is held (absolute
anchors, every station pinned at its own top; a threshold governs and a seam
wins first), the trend reads an absolute anchor's level, the census reads
every rolled-on vertex of an end EDGE against the stations' zero, and a
deck's apron runs out as far for ground over the deck as under it."""
from __future__ import annotations

import dataclasses as _dc
import math
import sys
from pathlib import Path

import pytest
from auto_patch_v2.constraints import deck_anchor as DA
from auto_patch_v2.constraints import runway_chord as RC
from auto_patch_v2.law import Law
from auto_patch_v2.model.structures import DeckAnchor
from tests.auto_patch_v2.test_deck_anchor import OID, _deck_of, _Slope, _tunnel
from tests.auto_patch_v2.test_v2chord import RUNWAY, _airport


@pytest.fixture(scope="module")
def law():
    return Law.for_airport("ZZZZ")


@pytest.fixture(scope="module")
def site(law):
    return _airport(law, [RUNWAY], [], _Slope(), thresholds=(700.0 - 3.6, 700.0 + 3.6))

ZERO = 690.0          # the stated MSL of the frame's y 0 (the fixture's ground is ~700)


def _stated(site, law, tunnel=None, seam=False):
    ap, pm, _st = site
    deck = _dc.replace(_deck_of(tunnel or _tunnel(), ap, cut="none"), zero_z=ZERO)
    m = _dc.replace(pm, structures=(), decks=(deck,))
    if seam:
        v = min(m.vertices, key=lambda q: math.dist(m.vertices[q].xy, (0.0, 0.0)))
        m = _dc.replace(m, seam_vertices=frozenset({v}))
    m = RC.with_deck_anchors(m, law, ap)
    return ap, m, {a.end: a for a in m.deck_anchors}


def test_a_stated_zero_is_held_at_every_station(site, law):
    """R3: both end lines absolute and pinned at ``zero_z + top``; every
    station takes a hard pin there; the solve never settles it."""
    ap, m, got = _stated(site, law)
    assert set(got) == {"A", "B"}
    for a in got.values():
        assert a.absolute and a.pinned and not a.yielding and a.note == DA.STATED_NOTE
        assert a.z_m == pytest.approx(ZERO + 7.0)
        assert len(a.station_tops) == len(a.stations)
    pins = {p.v: p.z for p in DA.deck_anchor_pins(m, law, ap)}
    assert set(pins) == {v for a in got.values() for v in a.stations}
    assert all(z == pytest.approx(ZERO + 7.0) for z in pins.values())
    assert DA.settle(m, [0.0] * (max(m.vertices) + 1)) is m


def test_a_threshold_governs_a_stated_deck_and_a_seam_wins(site, law):
    _ap, _m, got = _stated(site, law, _tunnel(x0=576.0, x1=612.0, depth_b=7.036))
    assert "governs" in got["A"].note and not any(a.absolute for a in got.values())
    _ap, _m, got = _stated(site, law, seam=True)
    assert all(a.absolute and a.yielding and "seam" in a.note for a in got.values())


def test_the_trend_reads_an_absolute_anchor_at_its_level():
    """R3 (``taxi_trend`` contacts): a stated deck's station reads
    ``z_m + top - top_y``; a deck over water's reads its top exactly."""
    pack = DeckAnchor(OID, "A", 1, (1, 2), 6.59, 6.05, 0.0, "taxi", "", 8.8,
                      absolute=True, station_tops=(6.05, 6.25))
    assert DA.station_level(pack, 2) == pytest.approx(6.79)
    water = DeckAnchor(OID, "W0", 1, (1, 2), 5.762, 5.762, 0.0, "taxi", "", 5.762,
                       absolute=True, station_tops=(5.762, 5.8))
    assert DA.station_level(water, 2) == 5.8


def test_the_edge_beyond_the_stations_takes_the_held_level(site, law):
    """R3 through ``edge_deck``: the stated level is HELD at each end line
    (``_held_levels``), so a welded vertex of the end edge that is no station
    (a second contact on the same side) is held at it (± ``deck_flush_m``)."""
    from auto_patch_v2.constraints import edge_deck as ED
    from auto_patch_v2.constraints.deck_lines import end_lines
    _ap, m, _got = _stated(site, law)
    es = end_lines(m, law)[OID]
    held = ED._held_levels(m, OID, es)
    assert held == pytest.approx([ZERO + 7.0, ZERO + 7.0])
    flush = float(law.tables.structures.bridge.deck_flush_m)
    ends = [(e.terms, e.depth) for e in es]
    far = max(m.vertices) + 1
    rows = ED._edge_rows(OID, ends, flush, held, {}, {far: (1, 7.0)})
    assert [(r.terms, r.lo, r.hi) for r in rows] == [
        (((far, 1.0),), pytest.approx(ZERO + 7.0 - flush), pytest.approx(ZERO + 7.0 + flush))]


def _tools():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))


def test_the_census_reads_the_whole_edge_against_the_stations_zero():
    """R4, both readers: an edge vertex 1.5 m under the zero that is no
    station is a row and does not move the zero."""
    _tools()
    import types

    from auto_patch_v2.verify import deck_flush as DF
    from check_grade_lib.families.deck_end_flush import check_deck_end_flush
    from check_grade_lib.rows import Way
    nodes = {1: (1.0, 1.0), 2: (1.0, 1.1), 3: (1.0, 1.2)}
    w = Way("9", "taxiway", "A", "taxiway", [1, 2, 3], [107.0, 107.0, 105.5], {})
    rec = {"object": OID, "end": "A", "pinned": False, "yielding": False, "at": [1.0, 1.0],
           "z_m": 107.0, "top_y": 7.0, "stations": [[1.0, 1.0], [1.0, 1.1]],
           "edge": [[1.0, 1.2, 7.0]]}
    rows = check_deck_end_flush([rec], nodes, [w])
    assert [(r.lat, r.lon, round(r.de_m, 3)) for r in rows] == [(1.0, 1.2, 1.5)]
    assert check_deck_end_flush([{**rec, "edge": [[1.0, 1.2, 5.5]]}], nodes, [w]) == []
    sh = types.SimpleNamespace(role="taxiway", ref="A")
    p = types.SimpleNamespace(
        publication={"deck_anchors": [rec]}, law=Law.for_airport(""),
        to_m=lambda la, lo: (la, lo), side=lambda _r: "airside")
    by_ll = {DF._key(*nodes[i]): (z, sh) for i, z in ((1, 107.0), (2, 107.0), (3, 105.5))}
    DF_by = DF._by_ll
    try:
        DF._by_ll = lambda _p: by_ll
        got = DF.deck_end_flush(p)
    finally:
        DF._by_ll = DF_by
    assert [(r["lat"], r["lon"], round(r["magnitude_m"], 3)) for r in got] == [(1.0, 1.2, 1.5)]


def test_the_apron_runs_out_for_ground_over_the_deck_too():
    """R5: ground 2 m over the deck sizes the run as ground 2 m under does,
    each at its own bank (``[design] bank_slope`` rising)."""
    import types

    from auto_patch_v2.model.deck_bank import bank_past_m
    from auto_patch_v2.planar.deck_apron import _apron_depth
    lw = Law.for_airport("")
    db = types.SimpleNamespace(ring=((0.0, 0.0), (1.0, 0.0), (1.0, 1.0)), deck_z=10.0)
    up = _apron_depth(db, lw, lambda _p: 12.0)
    assert up == pytest.approx(bank_past_m(lw) + max(
        float(lw.tables.emit.design.bank_min_width_m),
        2.0 / float(lw.tables.emit.design.bank_slope)))
    down = _apron_depth(db, lw, lambda _p: 8.0)
    assert down == pytest.approx(bank_past_m(lw) + max(
        float(lw.tables.emit.design.bank_min_width_m),
        2.0 / float(lw.tables.zones.adjacent_ground.old_dem_fill_slope)))
