"""#2156 / #2363 (owner 2026-11-18T03:30Z, 2026-12-01T17:06Z): a pack's hard
plate over the water -- a runway pier, a taxiway bridge between two islands --
is a deck: no ground under it, every trend blind in it, the pavement meeting
it held at its top, and a threshold standing on it a witness.  Synthetic
island-deck-island, no corpus."""
import os
import sys
import types

import numpy as np
import pytest
from shapely.geometry import LineString, Point, Polygon

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from auto_patch_v2.airport import water_deck as WD  # noqa: E402
from auto_patch_v2.classify.roles import Cell, Classification  # noqa: E402
from auto_patch_v2.constraints import water_deck as CW  # noqa: E402
from auto_patch_v2.constraints.deck_anchor import blind, deck_holes  # noqa: E402
from auto_patch_v2.law import Law  # noqa: E402
from auto_patch_v2.model.airport import Runway, RunwayEnd, Surface  # noqa: E402
from auto_patch_v2.model.water_deck import DeckLandfall, WaterDeck  # noqa: E402
from auto_patch_v2.planar.water_deck import MARK, cut_water_decks  # noqa: E402

LAW = Law.load()


def _quad(x0, x1, y0, y1, z0, z1):
    """Two hard triangles over the plan box (frame x east, y north; authored
    z is south), the top running ``z0`` -> ``z1`` along x."""
    a, b = (x0, z0, -y0), (x1, z1, -y0)
    c, d = (x0, z0, -y1), (x1, z1, -y1)
    return [[a, b, c], [b, d, c]]


def _geom(tris):
    v = np.asarray(tris, dtype=float).reshape(-1, 3)
    n = len(v) // 3
    return types.SimpleNamespace(vertices=v, solid=np.arange(3 * n).reshape(-1, 3),
                                 hardness=np.ones(n, dtype=int), animated=np.zeros(n, dtype=bool))


class _Dem:
    """West island x < 0 at 6 m, east island x > 300 at 11 m, the sea between."""

    def __init__(self, pier_z=0.0):
        self.pier_z = pier_z

    def z_many(self, xs, ys):
        xs = np.asarray(xs, float)
        return np.where(xs < 0.0, 6.0, np.where(xs > 300.0, 11.0, self.pier_z))

    def z(self, x, y):
        return float(self.z_many([x], [y])[0])


def _end(name, x, z):
    return RunwayEnd(name, (x, 0.0), (0.0, 0.0), 0.0, 0.0, z, "cifp", pin_source="cifp")


def _airport(tris, dem=None, ways=(), x0=100.0, paved=((-200.0, 600.0),)):
    rw = Runway("09/27", 40.0, Surface.ASPHALT, (_end("09", x0, 14.0), _end("27", 900.0, 12.0)),
                4, "E")
    pav = [types.SimpleNamespace(outer=((a, -20.0), (b, -20.0), (b, 20.0), (a, 20.0)), holes=())
           for a, b in paved]
    row = types.SimpleNamespace(id="dsf:obj1", resolved_path="p.obj", xy=(0.0, 0.0),
                                heading_deg=0.0)
    m = types.SimpleNamespace(z0=-1.0, ground="")
    return types.SimpleNamespace(
        terrain_models=(("dsf:obj1", "p.obj", m, 0.0),), dsf_objects=(row,), runways=(rw,),
        pavements=pav, osm_ways=ways, dem=dem or _Dem(),
    ), types.SimpleNamespace(geometry=lambda _p: _geom(tris))


_DECK = _quad(-2.0, 302.0, -25.0, 25.0, 7.0, 11.0)


def test_a_plate_over_the_water_with_two_landfalls_is_a_deck():
    ap, cache = _airport(_DECK)
    decks, notes = WD._decks(ap, cache, LAW)
    assert len(decks) == 1 and not notes
    d = decks[0]
    assert d.water_share > 0.95
    west, east = sorted(d.landfalls, key=lambda f: f.line[0][0])
    # the plate's own top there: zero -1
    assert all(p[2] == pytest.approx(6.0, abs=0.02) for p in west.line)
    assert all(p[2] == pytest.approx(10.0, abs=0.02) for p in east.line)
    assert east.runway == "09/27" and west.runway == ""


def test_a_plate_on_land_is_none():
    """The hard floor of an island: land under most of it."""
    ap, cache = _airport(_quad(-300.0, 100.0, -25.0, 25.0, 7.0, 7.0))
    assert WD._decks(ap, cache, LAW) == ([], [])


def test_a_pier_the_ground_reads_at_the_deck_is_still_water():
    """A radar DEM reads the deck itself: the mapped pier says it is none."""
    ring = ((0.0, -30.0), (300.0, -30.0), (300.0, 30.0), (0.0, 30.0), (0.0, -30.0))
    pier = types.SimpleNamespace(tags={"man_made": "pier"}, points=ring)
    ap, cache = _airport(_DECK, _Dem(9.0))
    assert WD._decks(ap, cache, LAW)[0] == []
    ap, cache = _airport(_DECK, _Dem(9.0), (pier,))
    assert len(WD._decks(ap, cache, LAW)[0]) == 1


def test_a_plate_no_pavement_drives_off_is_refused():
    ap, cache = _airport(_DECK, paved=((100.0, 600.0),))
    decks, notes = WD._decks(ap, cache, LAW)
    assert decks == [] and "1 landfall" in notes[0]


def test_a_threshold_on_the_deck_is_a_witness():
    """The pin moves to where the runway leaves the deck, at the plate's top."""
    import dataclasses as dc
    ap, cache = _airport(_DECK)
    decks, _n = WD._decks(ap, cache, LAW)

    @dc.dataclass(frozen=True)
    class _A:
        runways: tuple
    got, notes = WD._moved_pins(_A(ap.runways), decks)
    e09, e27 = got.runways[0].ends
    assert e09.threshold_elev_m == pytest.approx(10.0, abs=0.02)
    assert e09.pin_along_m == pytest.approx(202.0, abs=0.6)
    assert e09.pin_source == WD.PIN_SOURCE and e09.cifp_elev_m == 14.0
    assert e27 == ap.runways[0].ends[1] and len(notes) == 1


def test_no_ground_under_the_deck():
    ap, cache = _airport(_DECK)
    decks, _n = WD._decks(ap, cache, LAW)
    ring = ((-200.0, -20.0), (600.0, -20.0), (600.0, 20.0), (-200.0, 20.0))
    # ... and a page drawn past the plate's edge over the water
    side = ((0.0, 20.0), (300.0, 20.0), (300.0, 40.0), (0.0, 40.0))
    cells = (Cell(0, "runway", "09/27", ring, (), 4, "E", "airside", "runway", {}),
             Cell(1, "junction", "pav9", side, (), 4, "E", "airside", "apron", {}))
    cl = Classification(cells, (), {}, ())
    ap.water_decks = tuple(decks)
    out, notes = cut_water_decks(cl, ap, LAW)
    plan = Polygon(decks[0].ring)
    assert all(Polygon(c.ring, c.holes).intersection(plan).area < 0.01 for c in out.cells)
    assert len(out.cells) == 2 and all(c.evidence[MARK] and c.ref == "09/27" for c in out.cells)
    assert len(out.keepouts) == 1 and len(notes) == 2
    ap.water_decks = ()
    assert cut_water_decks(cl, ap, LAW) == (cl, [])


def test_the_landfall_holds_the_pavement_at_the_plate():
    deck = WaterDeck("dsf:obj1", "p.obj", ((0., -25.), (300., -25.), (300., 25.), (0., 25.)), (),
                     (DeckLandfall(((300., -25., 10.), (300., 25., 10.5)), "09/27"),))
    vx = {1: ((300.0, 0.0), (1,)), 2: ((300.0, 20.0), (1,)), 3: ((310.0, 0.0), (1,)),
          4: ((300.0, 24.0), (2,))}
    pm = types.SimpleNamespace(
        water_decks=(deck,), decks=(), structures=(),
        faces={1: types.SimpleNamespace(role="runway", ref="09/27"),
               2: types.SimpleNamespace(role="graded_strip", ref="z")},
        vertices={v: types.SimpleNamespace(xy=xy, incident_faces=f)
                  for v, (xy, f) in vx.items()})
    (a,) = CW.anchors(pm, LAW, {"09/27": [1, 3]})
    assert a.v == 1 and a.stations == (1, 2) and a.absolute and a.family == "runway"
    assert a.station_tops == (10.25, 10.45) and a.z_m == 10.25
    inside = blind(deck_holes(pm))
    assert inside((150.0, 0.0)) and not inside((310.0, 0.0))
    assert LineString([p[:2] for p in deck.landfalls[0].line]).distance(Point(300, 0)) == 0.0
