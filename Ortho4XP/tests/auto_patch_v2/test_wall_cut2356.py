"""Twin for the wall-cut law in the basin class (#2356; spec
``wall-cut-20261201.md`` section 3): the wall reader (``airport/cut_faces``),
the true lines (``planar/cut_lines``), the emit wall weld and the rows off a
rise; and a sample of the spec's synthetic matrix through Triangle4XP and
the tile DSF (``tools/harness/wall_matrix.py``, which runs all of it)."""
from __future__ import annotations

import dataclasses
import math
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

O4 = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(O4 / "tools" / "harness"), str(O4 / "tools")]

import drawn_walls  # noqa: E402
import wall_matrix as WM  # noqa: E402
from auto_patch_v2.airport import cut_rise  # noqa: E402
from auto_patch_v2.airport.cut_faces import _CutTriangles, _read_face  # noqa: E402
from auto_patch_v2.airport.terrain_cut import projector  # noqa: E402
from auto_patch_v2.emit import wall_weld as WW  # noqa: E402
from auto_patch_v2.geom.deck_plan import safe_band  # noqa: E402
from auto_patch_v2.geom.dsf_cell import cell_diagonal_m  # noqa: E402
from auto_patch_v2.geom.place_matrix import OBJECT_METRES, place  # noqa: E402
from auto_patch_v2.law import Law  # noqa: E402
from auto_patch_v2.model.frame import Frame  # noqa: E402
from auto_patch_v2.model.structures import Tunnel  # noqa: E402
from auto_patch_v2.planar import bore_walls as BW  # noqa: E402
from auto_patch_v2.planar import cut_feet as CFEET  # noqa: E402
from check_grade_lib.families import wall_face_step as WF  # noqa: E402
from check_grade_lib.rows import Way  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

LAW, FRAME = Law.for_airport("XXXX"), Frame("XXXX", (45.41, 7.41), 11)
OUT = np.array([1.0, 0.0])


def _sheet(profile, flip=False):
    """Triangles of a (x, z) profile swept along y; drawn toward -x / up."""
    out = []
    for (xa, za), (xb, zb) in zip(profile, profile[1:], strict=False):
        a, b, c, d = (xa, -5, za), (xa, 5, za), (xb, 5, zb), (xb, -5, zb)
        q = [(a, b, c), (a, c, d)]
        out += [t[::-1] for t in q] if flip else q
    return out


def _read(tris, floor=0.0, ground=4.0):
    walls = _CutTriangles(np.array(tris, float), 0.3)
    got = _read_face(walls, np.array([0.0, 0.0]), OUT, floor, ground, 2.0, 0.7071)
    return got and (round(got[0], 3), round(got[1], 3), round(got[2], 3))


def test_the_inside_face_and_where_the_object_ends():
    cap_only = _sheet([(-0.35, 0.0), (-0.35, 4.0), (0.0, 4.0)])
    assert _read(cap_only) == (-0.35, 0.0, 0.0)
    box = cap_only + _sheet([(0.0, 4.0), (0.0, 2.0)])
    assert _read(box) == (-0.35, 0.0, 0.0)
    # drawn from both sides, a cap joining them: still the inside one
    assert _read(box + _sheet([(0.0, 4.0), (0.0, -1.0)], True)) == (-0.35, 0.0, 0.0)
    # a building's face: no outside
    door = _sheet([(0.0, 0.0), (0.0, 12.0), (9.0, 12.0)])
    assert _read(door) == (0.0, 0.0, 0.0)
    # a leaning face: how far back it stands at the ground
    assert _read(_sheet([(-0.5, 0.0), (-0.15, 4.0), (0.0, 4.0)])) == (-0.5, 0.0, 0.35)


def test_what_is_no_face_of_the_cut():
    bank = _sheet([(-4.0, 0.0), (0.0, 4.0)])
    assert _read(bank) is None
    hung = _sheet([(0.0, 3.0), (0.0, 6.0)])        # its foot over the middle
    assert _read(hung) is None
    kerb = _sheet([(-0.1, 0.0), (-0.1, 0.3), (0.0, 0.3)])
    assert _read(kerb) is None
    # a wall whose own bank rises behind it, under the ground
    assert _read(_sheet([(-1.0, 0.0), (-1.0, 2.5), (6.0, 4.0)])) is None


def _cell(**kw):
    c = WM.Cell(**{**dict(thick=0.35, rotate=17.0, lean="vertical", outside="airside",
                          top="level"), **kw})
    return WM._surface(c, LAW, FRAME, (0.13, 0.11))


def test_the_cell_is_the_one_the_instruments_read():
    assert cell_diagonal_m(47.0) == pytest.approx(drawn_walls.cell_diagonal_m(47.0), abs=0)


def test_low_stands_s_behind_the_face_and_high_on_the_outside():
    _surf, cut, _s = _cell()
    (f,) = cut.faces
    s = cell_diagonal_m(45.41)
    assert f.closed and len(f.face) == len(f.low) == len(f.high) == 5
    for face, low, high in zip(f.face, f.low, f.high, strict=True):
        assert math.dist(face, low) == pytest.approx(s * math.sqrt(2), abs=1e-6)
        assert math.dist(face, high) == pytest.approx(0.35 * math.sqrt(2), abs=1e-6)
    # a single face: the rise starts behind it, no closer than 2 s to LOW
    (f,) = _cell(thick=0.0)[1].faces
    assert math.dist(f.face[0], f.high[0]) == pytest.approx(3 * s * math.sqrt(2), abs=1e-6)


def test_the_weld_moves_the_rings_and_no_height():
    surf, cut, _s = _cell()
    rep = WW._WeldReport()
    done = WW._weld_to_walls(surf, [cut], LAW, rep)
    z = {v.id: v.z for v in surf.vertices}
    assert rep.moved and not rep.refused
    assert all(z.get(v.id, v.z) == v.z for v in done.vertices)
    assert WW.WALLED_KEY == cut_rise.WALLED_KEY
    assert done.provenance[cut_rise.WALLED_KEY] == [["basin_floor:0", "basin_wall:0", [0], [0], []]]
    # the census reads every station on its line, and no hairline pair
    to_xy, to_ll = FRAME.transformers()
    nodes = {str(v.id): v.ll for v in done.vertices}
    ways = [Way("1", f.role, f.ref, "", [str(i) for i in (*f.ring, f.ring[0])], [], {})
            for f in done.faces if f.role == "tunnel_trench"]
    rims = [Way("2", "", b.ref, "", [str(i) for i in b.vertices], [0] * len(b.vertices), {})
            for b in done.breaklines]
    ways = [dataclasses.replace(w, ref="basin_floor:0") for w in ways]
    rims = [dataclasses.replace(w, ref="basin_wall:0") for w in rims]
    lines = WW._wall_lines([cut], to_ll)
    assert WF.check_wall_face_step(lines, nodes, ways, rims,
                                   lambda la, lo: to_xy(lo, la)) == []
    drops = WF.drop_rings(lines, nodes, ways, rims)
    low, high = drops[0]
    p, (a, b) = next(iter(low)), [nodes[i] for i in rims[0].nids[:2]]
    # ...nor a segment of the cut's own rings; another way's point is no end of it
    assert WF.one_drop(drops, p, a, b) and WF.one_drop(drops, a, b)
    assert not WF.one_drop(drops, p, a, (45.4, 7.4))
    # (a tunnel's refs are every tunnel's: only what stands beside the lines)
    far = dataclasses.replace(ways[0], nids=["9", *ways[0].nids])
    low, _high = WF.drop_rings(lines, {**nodes, "9": (45.42, 7.41)}, [far], rims)[0]
    assert (45.42, 7.41) not in low and p in low
    assert not WF.one_drop([], p, a, b)
    # T-rows (SPEC-L0c W4): every read stretch is published; one the weld refused
    # or undid is a row at every station, and exempts no pair or step
    assert lines and all(r["welded"] for r in lines)
    off = WW._wall_lines([cut], to_ll, set())
    assert len(off) == len(lines) and not any(r["welded"] for r in off)
    rows = WF.check_wall_face_step(off, nodes, ways, rims, lambda la, lo: to_xy(lo, la))
    n = sum(len(list(WF._stations([to_xy(q[1], q[0]) for q in r["face"]]))) for r in off)
    assert rows and len(rows) == n and all(r.reading.startswith("unwelded") for r in rows)
    assert WF.drop_rings(off, nodes, ways, rims) == [] and not WF.walled_rims(off, nodes, rims)
    assert not WF.across_wall(off, lambda la, lo: to_xy(lo, la))(to_xy(7.41, 45.41),
                                                                  to_xy(7.42, 45.41))


def test_a_cut_with_no_face_is_not_touched():
    surf, cut, _s = _cell()
    assert WW._weld_to_walls(surf, [NS(faces=())], LAW) is surf
    pub = {"axes": [[45.0, 7.0]]}
    walled = WW.wall_welded(surf, NS(basins=[NS(faces=())]), None, LAW, pytest.fail)
    assert walled.surface is surf and walled.published(pub) == pub


def test_a_published_vertex_goes_where_its_vertex_goes():
    old, new = (45.4100000012, 7.41), (45.41000123, 7.4100045)
    w = WW._Walled(None, [{"ref": "basin_wall:0"}], {(round(old[0], 8), old[1]): new})
    pub = w.published({"edges": [{"a": list(old), "b": [45.5, 7.5], "budget_m": 0.1}],
                       "flat": (old, 3.0)})
    assert pub["edges"] == [{"a": list(new), "b": [45.5, 7.5], "budget_m": 0.1}]
    assert pub["flat"] == (new, 3.0) and pub["wall_lines"] == w.lines


def test_no_row_drapes_on_the_rise():
    surf, cut, _s = _cell()
    doc = WW._weld_to_walls(surf, [cut], LAW).to_dict()
    assert cut_rise.rises_from_graded_doc({**doc, "provenance": {}}) is None
    rises = cut_rise.rises_from_graded_doc(doc)
    to_ll = FRAME.transformers()[1]
    turned = WM._turn(np.array([[5.15, 0.0], [0.0, 0.0], [5.0 + 0.35 + 0.05, 0.0],
                                [5.0 + 0.35 + 0.2, 0.0]]), 17.0, np.array([0.13, 0.11]))
    on = [to_ll(*q) for q in turned]
    assert [rises.holds(*q) for q in on] == [True, False, True, False]
    rows = [NS(lat=la, lon=lo, kind="OBJECT", elevation=None, heading_deg=10.0, def_path="a.obj")
            for la, lo in on]
    seats = cut_rise.rise_rows(NS(placements=rows), rises, lambda la, lo: 100.0, {2})
    assert [(m.index, m.elevation, m.why) for m in seats] == [(0, 100.0, "rise")]
    body = dataclasses.make_dataclass("B", ["anchor", ("msl_z", object, None),
                                            ("lift_m", float, 0.5)])
    rec = dataclasses.make_dataclass("R", ["bodies"])
    b = [body(NS(lat=la, lon=lo, surface_z=None)) for la, lo in on[:2]]
    got = cut_rise.bodies_off_rise(rec(tuple(b)), rises, lambda la, lo: 100.0)
    assert [x.msl_z for x in got.bodies] == [100.5, None]


def test_a_box_tunnel_s_wall_ends_at_its_casing():
    lining = _sheet([(-0.8, 0.0), (-0.8, 3.4), (-6.0, 3.4)])
    casing = _sheet([(0.0, 4.0), (0.0, 0.0)])
    roof = _sheet([(-6.0, 4.0), (0.0, 4.0)])
    assert _read(lining + casing + roof) == (-0.8, 0.0, 0.0)
    # another wall's near face first: no skin of this one
    assert _read(lining + _sheet([(-0.3, 0.0), (-0.3, 4.0)]) + casing)[:2] != (-0.8, 0.0)


def test_the_foot_is_where_the_floor_meets_the_face():
    batter = _sheet([(-0.6, -1.0), (-0.1, 4.0), (0.0, 4.0)])
    assert _read(batter) == (-0.5, 0.0, 0.4)


def test_a_parapet_on_the_deck_is_no_wall_of_the_cut():
    deck = _sheet([(-2.0, 3.6), (0.5, 3.6)]) + _sheet([(-0.4, 3.6), (-0.4, 5.0)])
    walls = _CutTriangles(np.array(deck, float), 0.3)
    at = (walls, np.zeros(2), OUT, 0.0, 4.0, 2.0, 0.7071)
    assert _read_face(*at) is not None
    assert _read_face(*at, drawn_floor=False) is None


def _pit(outside, **kw):
    c = WM.Cell(**{**dict(thick=0.35, rotate=17.0, lean="vertical", outside=outside,
                          top="level", kind="floor"), **kw})
    surf, cut, _s = WM._surface(c, LAW, FRAME, (0.13, 0.11))
    rep = WW._WeldReport()
    done = WW._weld_to_walls(surf, [cut], LAW, rep)
    ll = {v.id: v.ll for v in done.vertices}
    moved = {v.id for v in surf.vertices if v.id in ll and ll[v.id] != v.ll}
    rim = {i for b in surf.breaklines for i in b.vertices}
    floor = {i for f in surf.faces if f.role == "tunnel_trench" for i in f.ring}
    return NS(cut=cut, rep=rep, done=done, moved=moved, rim=rim, floor=floor)


def test_a_rim_a_pavement_carries_stays_and_its_floor_goes():
    ground = _pit("ground")
    assert ground.rim <= ground.moved and not ground.rep.refused
    apron = _pit("airside")
    assert not apron.rim & apron.moved and not apron.rep.refused
    assert apron.floor & apron.moved == {v.id for v in apron.done.vertices} & apron.floor
    # no corner goes into the apron's ring, and no height is changed
    (f,) = [f for f in apron.done.faces if f.role == "apron"]
    assert set(f.ring) | {i for h in f.holes for i in h} <= {
        v.id for v in apron.done.vertices if v.id not in apron.moved}
    # the census reads LOW there and no HIGH
    lines = WW._wall_lines([apron.cut], FRAME.transformers()[1], apron.rep.lined, apron.rep.flush)
    assert lines and all(r["flush"] == [] for r in lines)



def test_a_graded_strips_edge_on_the_rim_goes_to_the_walls_outside_in_plan_only():
    """W6 (owner 2026-12-02, SPEC-L0c Q2; CYYZ #2237's end cuts): the strip's
    edge the rim shares goes to the wall's outside line as a bare ground rim
    would; no height changes.  An apron's stays (test above)."""
    c = WM.Cell(thick=0.35, rotate=17.0, lean="vertical", outside="airside", top="level",
                kind="floor")
    surf, cut, _s = WM._surface(c, LAW, FRAME, (0.13, 0.11))
    surf = dataclasses.replace(surf, faces=tuple(
        dataclasses.replace(f, role=WW.STRIP_ROLE) if f.role == "apron" else f
        for f in surf.faces))
    rep = WW._WeldReport()
    done = WW._weld_to_walls(surf, [cut], LAW, rep)
    was = {v.id: v for v in surf.vertices}
    rim = {i for b in surf.breaklines for i in b.vertices}
    moved = {v.id for v in done.vertices if v.id in was and v.ll != was[v.id].ll}
    assert rim <= moved and not rep.refused
    assert all(v.z == was[v.id].z for v in done.vertices if v.id in was)
    to_xy = FRAME.transformers()[0]
    high = [LineString(f.high) for f in cut.faces]
    assert max(min(h.distance(Point(to_xy(v.ll[1], v.ll[0]))) for h in high)
               for v in done.vertices if v.id in rim) < 0.02

def test_a_rim_goes_to_high_only_where_the_wall_reaches_the_ground(monkeypatch):
    whole = _pit("ground")
    assert all(len(f.flush) == 1 and f.flush[0][2] == f.high for f in whole.cut.faces)
    read = WM.cut_lines.read_outline

    def low_on_one_side(*a):
        hits = read(*a)
        return [h and (dataclasses.replace(h, uncovered_m=0.6) if h.foot[0] > 1.0 else h)
                for h in hits]
    monkeypatch.setattr(WM.cut_lines, "read_outline", low_on_one_side)
    part = _pit("ground", rotate=0.0)
    to_xy = FRAME.transformers()[0]
    xy = {v.id: to_xy(v.ll[1], v.ll[0]) for v in part.done.vertices}
    on, off = ({i for i in part.rim if (xy[i][0] > 1.2) == side} for side in (False, True))
    assert on <= part.moved and not off & part.moved and part.floor & part.moved
    assert part.rep.flush and not part.rep.refused


def test_a_bare_rim_stands_at_the_ground_outside_no_higher_than_the_wall():
    """CYYZ #2237: the rim no surface carries read the DEM of the cut's own side,
    4.5 m under the strip 4 m out: a ditch behind the wall."""
    from shapely.geometry import MultiPoint
    for top, want in ((5.0, -0.2), (-0.6, -0.6)):
        c = WM.Cell(thick=0.35, rotate=17.0, lean="vertical", outside="ground", top="level",
                    kind="floor")
        surf, cut, _s = WM._surface(c, LAW, FRAME, (0.13, 0.11))
        (f,) = cut.faces
        crest = tuple((x, y, WM.GROUND + top) for x, y in f.high)
        g = dataclasses.replace(f, flush=(), crest=crest)
        cut = dataclasses.replace(cut, faces=(g,))
        rim = {i for b in surf.breaklines for i in b.vertices}
        to_xy, to_ll = FRAME.transformers()
        around = MultiPoint([q[:2] for q in crest]).envelope.buffer(2.0, join_style="mitre")
        far = around.buffer(3.0, join_style="mitre")
        n = max(v.id for v in surf.vertices) + 1
        ring, hole = (list(g.exterior.coords)[:-1] for g in (far, around))
        more = tuple(WW.SurfaceVertex(n + k, to_ll(*q), WM.GROUND - 0.2)
                     for k, q in enumerate(ring + hole))
        strip = dataclasses.replace(surf.faces[0], id=90, role="graded_strip", ref="strip",
                                    ring=tuple(range(n, n + len(ring))),
                                    holes=(tuple(range(n + len(ring), n + len(more))),))
        low = dataclasses.replace(surf, faces=(*surf.faces, strip), vertices=tuple(
            dataclasses.replace(v, z=WM.GROUND - 4.0) if v.id in rim else v
            for v in surf.vertices) + more)
        rep = WW._WeldReport()
        done = WW._weld_to_walls(low, [cut], LAW, rep)
        z = {v.id: v.z for v in done.vertices}
        on = {i for b in done.breaklines for i in b.vertices}
        assert all(z[i] == pytest.approx(WM.GROUND + want, abs=1e-6) for i in on)
        assert rep.raised == len(on)
        line = LineString(f.high)
        ll = {v.id: v.ll for v in done.vertices}
        assert max(line.distance(Point(to_xy(ll[i][1], ll[i][0]))) for i in rim) < 0.02
        # nothing outside near enough: the height stays
        away = dataclasses.replace(low, faces=surf.faces)
        done = WW._weld_to_walls(away, [cut], LAW, rep := WW._WeldReport())
        assert not rep.raised
        # ...and where a surface carries one of the rim's vertices it all stays
        held = dataclasses.replace(strip, ring=(next(iter(rim)), *strip.ring[1:]))
        done = WW._weld_to_walls(dataclasses.replace(low, faces=(*surf.faces, held)), [cut], LAW,
                                 rep := WW._WeldReport())
        assert not rep.raised




def test_a_leaning_walls_outer_top_edge_is_read():
    """A 2 m wall that leans 5 degrees is 2.04 m across at its cap."""
    lean = 8.0 * math.tan(math.radians(5.0))
    for across, cap in ((1.985, (lean + 0.985, 7.8)), (2.3, None)):
        wall = _sheet([(0.0, 0.0), (lean, 8.0), (lean + across, 7.8), (across, -0.2)])
        got = _read_face(_CutTriangles(np.array(wall, float), 0.3), np.array([1.0, 0.0]), OUT,
                         0.0, 4.0, 2.0, 2.5)
        assert got[6] == (cap and pytest.approx(cap, abs=0.02))


def test_no_two_vertices_of_a_ring_stand_at_one_place():
    """CYYZ #2238: a corner inserted where a map vertex already stood, 2 m lower."""
    surf, cut, _s = _cell(outside="ground")
    weld = WW._Weld(surf, LAW, WW._WeldReport())
    (b,) = surf.breaklines
    i, j = b.vertices[:2]
    weld.extra[i, j] = [weld.next_id, weld.next_id + 1]
    for n, q in ((weld.next_id, i), (weld.next_id + 1, j)):
        weld._xy[n], weld.z[n] = weld.xy(q), weld.z[q] - 2.0
        weld.ll[n] = weld.to_ll(*weld.xy(q))
    key = ("break", b.id)
    weld.seqs[key] = [i, *weld.extra[i, j], *b.vertices[1:]]
    done = weld.result()
    assert done.breaklines[0].vertices == b.vertices
    assert done.vertices == surf.vertices


def test_a_face_no_drawn_floor_runs_to_is_no_wall_of_the_cut():
    wall = _sheet([(-0.2, 0.0), (-0.2, 4.0), (0.0, 4.0)])
    at = (np.zeros(2), OUT, 0.0, 4.0, 2.0, 0.7071)
    for tris, n in ((wall + _sheet([(-5.0, 0.0), (-0.2, 0.0)]), 2), (wall, 0),
                    (wall + _sheet([(-5.0, 0.0), (-1.0, 0.0)]), 0)):
        got = _read_face(_CutTriangles(np.array(tris, float), 0.3), *at, own=(1.0, 0.07))
        assert bool(len(got[5])) == bool(n)
    # inside the floor's own edge it is one all the same
    at_edge = _read_face(_CutTriangles(np.array(wall, float), 0.3), *at, own=(0.2, 0.07))
    assert len(at_edge[5])


def test_the_halves_of_a_faced_bore_end_on_the_ring():
    """A deck skewed 20 degrees over the bore: no cell between the two halves."""
    k = math.tan(math.radians(20.0))
    ring = [(-20.0, -10.0 - 20.0 * k), (20.0, -10.0 + 20.0 * k), (20.0, 10.0 + 20.0 * k),
            (-20.0, 10.0 - 20.0 * k)]
    deck = NS(ring=ring, seats_a=[(-7.5, -9.0), (-7.5, 9.0)], seats_b=[(7.5, -9.0), (7.5, 9.0)])
    walls = BW.BoreWalls(box(-5.0, -20.0, 5.0, 30.0), box(-6.4, -20.0, 6.4, 30.0), 50.0,
                         (0.0, -20.0))
    got = BW.under_deck(walls, deck, (1.0, 0.0), safe_band(LAW), (0.0, 1.0))
    floor, far, band = got.beyond, Polygon(ring), safe_band(LAW)
    assert floor.intersection(far).area < 1e-9 and floor.distance(far) < 1e-9
    # the pack's own corridor starts square to the road, past the ring's corner
    ramp, outer = box(-5.0, -40.0, 5.0, -13.0), box(-6.4, -40.0, 6.4, -13.0)
    pave = LineString([(-30.0, 0.0), (-29.0, 0.0)])
    at = ((-5.0, -13.0), (5.0, -13.0)), (0.0, 1.0)
    joined = BW.to_deck(ramp, outer, *at, [(far, floor, pave)], band)
    gap = box(-5.0, -13.0, 5.0, 10.0).difference(far)
    beyond = [q for q in getattr(gap, "geoms", [gap]) if q.centroid.y < 0.0]
    assert beyond and all(joined[0].buffer(1e-6).contains(q) for q in beyond)
    assert joined[0].intersection(far).area < 1e-9
    assert joined[1].buffer(1e-6).contains(joined[0])
    # the map's floor stays clear of a pavement beside it, the faces are read on
    beside = box(6.0, -14.0, 9.0, 0.0)
    short = BW.to_deck(ramp, outer, *at, [(far, floor, beside)], band)
    assert short[0].difference(ramp).distance(beside) > 2.0 * band - 1e-6
    assert short[2].difference(short[1]).area > 1.0
    # ...and one that stands elsewhere is as it was
    ramp, outer = box(-5.0, -40.0, 5.0, -33.0), box(-6.4, -40.0, 6.4, -33.0)
    assert BW.to_deck(ramp, outer, ((-5.0, -33.0), (5.0, -33.0)), (0.0, 1.0),
                      [(far, floor, pave)], band) is None


def _bore(monkeypatch, tris, half=3.0):
    walls = _CutTriangles(np.array(tris, float), 0.3)
    monkeypatch.setattr(BW, "cut_triangles", lambda *a, **k: walls)
    return BW.read((), None, LAW, LineString([(0.0, -15.0), (0.0, 15.0)]), (0.0, -1.0), 0.0,
                   half, lambda x, y: 0.0, lambda x, y: 4.0, safe_band(LAW))


def _side(x, sg, length=30.0):
    h = length / 2.0
    a, b = (x, -h * sg, 0.0), (x, h * sg, 0.0)
    c, d = (x, h * sg, 5.0), (x, -h * sg, 5.0)
    return [(a, b, c), (a, c, d)]


def test_a_bore_between_two_faces_is_cut_face_to_face(monkeypatch):
    got = _bore(monkeypatch, _side(5.0, 1.0) + _side(-6.0, -1.0))
    x0, _y0, x1, _y1 = got.floor.bounds
    assert (round(x0, 2), round(x1, 2)) == (-6.0, 5.0)
    assert got.rim.bounds[2] == pytest.approx(5.0 + safe_band(LAW))
    assert got.length_m == pytest.approx(30.0)
    # a bank stands where one side has no face, or a stub of one
    assert _bore(monkeypatch, _side(5.0, 1.0)) is None
    assert _bore(monkeypatch, _side(5.0, 1.0, 6.0) + _side(-6.0, -1.0, 6.0)) is None
    # a face past the bore's band and a wall is not this bore's
    assert _bore(monkeypatch, _side(9.0, 1.0) + _side(-6.0, -1.0)) is None


def test_the_floor_runs_under_what_stands_in_the_cut(monkeypatch):
    pier = []
    for k in range(20):
        y, z = -20.0 + 2.0 * k, -7.0 - 0.01 * k
        pier += [((0.5, y, z), (0.5, y + 2.0, z - 0.01), (0.5, y + 2.0, -2.0)),
                 ((0.5, y, z), (0.5, y + 2.0, -2.0), (0.5, y, -2.0))]
    walls = _CutTriangles(np.array(pier, float), 0.3)
    monkeypatch.setattr(CFEET, "cut_triangles", lambda *a, **k: walls)
    deck = NS(object_id="d", members=("d",), bottom_y=-7.5, top_a=0.0, top_b=0.0)
    tn = dataclasses.replace(Tunnel(
        "object-cut:x@0", (), ((0.0, -20.0), (0.0, 20.0)), 5.0, 0.0, 0.0, 40.0, 40.0, ("r",),
        "w", ()), source="object", objects=("d",))
    (got,), notes = CFEET.footed([tn], [NS(id="d")], object(), LAW, [deck])
    assert len(notes) == 1 and got.feet[1] == pytest.approx(0.5, abs=0.02)
    assert got.feet[3] == pytest.approx(0.3, abs=0.02)
    # the mouth sets the deepest part of the cut
    least = CFEET.at_mouth([got], "d", ())
    assert least(0.0, -30.0) == pytest.approx(got.feet[1])
    assert least(0.0, 30.0) == pytest.approx(got.feet[3])
    # a corridor that climbs, or one under no deck of its own, is as it was
    climbing = dataclasses.replace(tn, climb_from_s=0.0)
    assert CFEET.footed([climbing], [NS(id="d")], object(), LAW, [deck])[0] == [climbing]
    assert CFEET.footed([tn], [NS(id="d")], object(), LAW, [])[0] == [tn]


def _far_wall(lat, hdg):
    """An object anchored 3 km east and 2 km north of the frame's origin, a
    walled trench at 1 km from its own anchor; ``(airport, object, cache, the
    trench's plan in the frame, its faces' plan where X-Plane draws them)``."""
    frame = Frame("XXXX", (lat, 7.41), 11)
    to_xy, to_ll = frame.transformers()
    la, lo = to_ll(3000.0, 2000.0)
    at, (cx, cz) = frame.placer()(lo, la), (900.0, -450.0)
    tris = _side(5.0, 1.0) + _side(-5.0, -1.0) + [
        [(-5.0, -15.0, 0.0), (5.0, 15.0, 0.0), (5.0, -15.0, 0.0)],
        [(-5.0, -15.0, 0.0), (-5.0, 15.0, 0.0), (5.0, 15.0, 0.0)]]
    v = np.array([(x + cx, z, cz - y) for t in tris for (x, y, z) in t])
    geom = NS(vertices=v, solid=np.arange(len(v)).reshape(-1, 3))

    own_ll = projector(la, lo)[1]               # the sphere about the anchor itself

    def drawn(x, y):
        lon, lat = own_ll(*place(OBJECT_METRES, hdg, x + cx, cz - y))
        return np.array(to_xy(float(lon), float(lat)))

    def engine(x, y):
        return place(at, hdg, x + cx, cz - y)
    obj = NS(id="o", resolved="o.obj", plan_bbox=Polygon([engine(x, y) for x, y in (
        (-5, -15), (5, -15), (5, 15), (-5, 15))]), xy=at, heading_deg=hdg, base_z=0.0)
    airport = NS(frame=frame, dem=NS(z=lambda x, y: 4.0))
    return airport, obj, NS(geometry=lambda _r: geom), engine, drawn


@pytest.mark.parametrize("lat", [45.41, -41.33, 64.0])
@pytest.mark.parametrize("hdg", [0.0, 68.0, 211.5])
def test_every_published_line_is_on_the_drawn_face(lat, hdg):
    """Nothing is scaled twice and nothing once too few: the face, LOW, HIGH,
    the bore's floor, the feet and the sidecar's lines of an object far from its anchor."""
    airport, obj, cache, engine, drawn = _far_wall(lat, hdg)
    region = Polygon([engine(x, y) for x, y in ((-5.2, -14), (5.2, -14), (5.2, 14), (-5.2, 14))])
    _ring, faces = WM.cut_lines.cut_faces(airport, region, [obj], cache, LAW, 0.0)
    sides = [LineString([drawn(x, -15.0), drawn(x, 15.0)]) for x in (-5.0, 5.0)]
    s = cell_diagonal_m(lat)
    assert len(faces) == 2
    for f in faces:
        side = min(sides, key=lambda g: g.distance(LineString(f.face)))
        for line, off in ((f.face, 0.0), (f.low, s), (f.high, 3.0 * s)):
            far = [abs(side.distance(Point(q)) - off) for q in line]
            assert max(far) < 0.01, (line, far)
    to_xy, to_ll = airport.frame.transformers()
    for r in WW._wall_lines([NS(id="c", floor_ref="f", wall_ref="w", faces=faces)], to_ll):
        assert all(min(g.distance(Point(to_xy(lo, la))) for g in sides) < 0.01
                   for la, lo in r["face"])
    # the bore between them, and the feet the mouth's floor reads
    line = LineString([engine(0.0, -15.0), engine(0.0, 15.0)])
    got = BW.read([obj], cache, LAW, line, engine(0.0, 0.0), 0.0, 4.0, lambda x, y: 0.0,
                  lambda x, y: 4.0, safe_band(LAW))
    want = Polygon([drawn(x, y) for x, y in ((-5, -15), (5, -15), (5, 15), (-5, 15))])
    assert got.floor.symmetric_difference(want).area < 0.02 * want.length
    tris = CFEET.cut_triangles([obj], cache, LAW, region)
    flat = tris.tris[:, :, :2].reshape(-1, 2)
    want = np.array([drawn(x - 900.0, -450.0 - z) for x, _y, z in cache.geometry("").vertices])
    assert np.hypot(*(flat - want).T).max() < 0.01


def test_a_sample_of_the_matrix_is_drawn_inside_its_walls():
    """Every 19th cell of the spec's matrix, meshed and written as a DSF; of
    the L4 classes, walls from 0.3 to 1.0 m; every third of those with its object anchored
    off it."""
    some = [c for c in WM.cells() if c.kind == "basin"][::19]
    some += [c for c in WM.cells() if c.kind != "basin" and 0.3 <= c.thick <= 1.0][::9]
    try:
        rows = WM.run(some, 3) + WM.run(some[::3], 3, WM.FAR_M)
    except (OSError, SystemExit, RuntimeError) as exc:      # no Triangle4XP / DSFTool here
        pytest.skip(str(exc)[:80])
    bad = [f"{r['cell']}: {r['failed']} of {r['cuts']} cuts, hidden {r['hidden_cm']:.1f} cm, reach "
           f"{r['reach_m']:.3f} m, outside {r['outside_cm']:.1f} cm, {r['why']} {r['refused']}"
           for r in rows if not r["ok"]]
    assert not bad, "\n".join(bad)


def test_the_outer_top_edge_is_where_xplane_draws_it():
    """T-cap (SPEC-L0c W1 under L0): a 0.35 m wall authored 400 object metres
    north of its anchor at latitude 22 has its outer top edge read where X-Plane
    draws it (the reader places by the placement's own metre scale, once), not
    400.35 frame metres north (1.9 m off)."""
    from types import SimpleNamespace

    from auto_patch_v2.airport import cut_faces as CF
    from auto_patch_v2.geom.place_matrix import authored_ll
    from shapely.geometry import box
    lat0, lon0 = 22.0, 55.0
    frame = Frame("XXXX", (lat0, lon0), 11)
    to_xy = frame.transformers()[0]
    # the wall's section (outward, up) swept 10 m along x; -z is north
    sheet = np.array(_sheet([(0.0, 0.0), (0.0, 4.0), (0.35, 4.0), (0.35, -0.2)]))
    v = np.stack([-sheet[..., 1], sheet[..., 2], -400.0 - sheet[..., 0]], -1).reshape(-1, 3)
    geom = SimpleNamespace(vertices=v, solid=np.arange(len(v)).reshape(-1, 3))
    o = SimpleNamespace(id="dsf:obj1", resolved="wall.obj", plan_bbox=box(-1e4, -1e4, 1e4, 1e4),
                        xy=frame.placer()(lon0, lat0), heading_deg=0.0, base_z=0.0)
    tris = CF.cut_triangles([o], SimpleNamespace(geometry=lambda r: geom), LAW,
                            box(-1e4, -1e4, 1e4, 1e4))

    def drawn(x, z):
        return np.array(to_xy(*authored_ll(lat0, lon0, 0.0, x, z)[::-1]))
    p = drawn(0.0, -400.0) - (0.0, 1.0)
    got = _read_face(tris, p, np.array([0.0, 1.0]), 0.0, 4.0, 2.0, 2.5)
    cap = p + np.array([0.0, 1.0]) * got[6][0]
    assert abs(cap[1] - drawn(0.0, -400.35)[1]) < 0.02 and got[6][1] == pytest.approx(4.0)
    assert abs(cap[1] - 400.35) > 1.0


def test_a_rim_yields_outward_off_a_floor_vertex_on_its_segment():
    """OTHH dock basins (0.1 m walls): LOW lies on HIGH and the weld left floor
    vertices ON a rim segment; the mesher split the rim there and drew the floor
    at the rim's 3.96 m.  The rim yields a cell outward abreast of each (the
    inside wins, RULINGS 2026-12-01b); the floor stays on its line."""
    from shapely.geometry import box
    m = WM._Map(FRAME.transformers()[1])
    floor = Polygon([(0, 0), (10, 0), (10, 10), (5, 10), (0, 10)])
    m.face("tunnel_trench", "basin_floor:0", floor, 100.0)
    rim = (m.vertex((-2.0, 10.0), 104.0), m.vertex((12.0, 10.0), 104.0))
    m.breaks.append(WM.SurfaceBreakline(0, "structure_rim", "basin_wall:0", rim))
    m.face("grass", "g", box(-4, 10, 14, 14), 104.0)
    surf = WM.GradedSurface("XXXX", "icao", FRAME.origin, FRAME.crs, FRAME.identity_dp,
                            tuple(m.verts), tuple(m.faces), tuple(m.breaks), {})
    weld = WW._Weld(surf, LAW, rep := WW._WeldReport())
    weld.welded.append(["basin_floor:0", "basin_wall:0", [0], [0], []])
    done = weld.result()
    to_xy = FRAME.transformers()[0]
    xy = {v.id: to_xy(v.ll[1], v.ll[0]) for v in done.vertices}
    z = {v.id: v.z for v in done.vertices}
    (b,) = done.breaklines
    line = LineString([xy[i] for i in b.vertices])
    on = [i for i in done.faces[0].ring if i not in b.vertices]
    assert rep.off_floor == 3 and len(b.vertices) == 5
    assert min(line.distance(Point(xy[i])) for i in on) > 0.5 * weld.s
    assert all(z[i] == pytest.approx(104.0) for i in b.vertices)
    assert all(xy[i] == pytest.approx(to_xy(*v.ll[::-1]), abs=1e-6)
               for v in surf.vertices for i in [v.id] if i in on)
    assert all(xy[i][1] > 10.0 for i in b.vertices[1:-1])


def test_two_rim_neighbours_never_take_one_place_on_two_lines():
    """CYYZ #2239 (W5): two neighbours of a rim, 0.8 m apart and 0.4 m apart in
    height, went to the ends of two lines that meet 4 cm apart -- a stacked
    node.  The nearer goes; the farther (``a``) stays where it was."""
    from auto_patch_v2.emit.wall_line import Line
    m = WM._Map(FRAME.transformers()[1])
    a, b, c = m.vertex((0.0, 0.3), 104.0), m.vertex((0.6, 0.3), 104.4), m.vertex((6.0, 0.3), 104.0)
    m.breaks.append(WM.SurfaceBreakline(0, "structure_rim", "w", (a, b, c)))
    surf = WM.GradedSurface("XXXX", "icao", FRAME.origin, FRAME.crs, FRAME.identity_dp,
                            tuple(m.verts), (), tuple(m.breaks), {})
    weld = WW._Weld(surf, LAW, WW._WeldReport())
    one, two = Line([(-5.0, 0.0), (0.38, 0.0)], False), Line([(0.42, 0.0), (6.0, 0.0)], False)
    place = {a: ("rim", one, 5.38), b: ("rim", two, 0.0), c: ("rim", two, 5.58)}
    weld._one_each(place)
    assert set(place) == {b, c}
    # ...and two a lattice apart both go
    place = {a: ("rim", one, 4.9), b: ("rim", two, 0.5)}
    weld._one_each(place)
    assert set(place) == {a, b}
