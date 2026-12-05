#!/usr/bin/env python3
"""THE WALL-CUT MATRIX (#2356; spec ``wall-cut-20261201.md`` section 7): a
synthetic walled cut per cell -- wall thickness x rotation x lean x what
stands outside x the wall's top, of each class (a basin; L4: a trench
object's floor, and a mapped bore between two walls under a roof) -- taken
through the engine's own stages (``airport/cut_faces`` + ``planar/cut_lines``
on the drawn solids, the class's rings, the 0.5 m arrangement, ``emit`` merge and wall weld, the
vector writer, Triangle4XP, the ``.mesh`` and the tile DSF) and read back by
``drawn_walls`` against the same solids.  Cells share one synthetic tile
window; nothing is fetched and nothing outside a temporary folder is written.

    venv/bin/python tools/harness/wall_matrix.py            # every cell
    venv/bin/python tools/harness/wall_matrix.py --sample 24

Bars per cell (``drawn_walls``): hidden face 5 cm, ground 2 s into the cut,
outside ground 5 cm where the wall is at least 3 s thick; and no vertex the
weld kept changed height.  Exit 1 on a failing cell.
"""
from __future__ import annotations

import os as _o4os
import sys as _o4sys

_O4 = _o4os.path.dirname(_o4os.path.dirname(_o4os.path.dirname(_o4os.path.abspath(__file__))))
_o4sys.path[:0] = [_o4os.path.join(_O4, p) for p in ("tools/harness", "tools/fixtures", "tools",
                                                     "src")]
import O4_Console_Encoding as _o4console  # noqa: E402

_o4console.configure_console_streams()

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import itertools  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import drawn_site as ds  # noqa: E402
import drawn_walls  # noqa: E402
import numpy as np  # noqa: E402
import shapely  # noqa: E402
from auto_patch_v2.airport.cut_faces import _CutTriangles  # noqa: E402
from auto_patch_v2.emit.osm_adapter import merge_sub_spacing  # noqa: E402
from auto_patch_v2.emit.surface import (  # noqa: E402
    GradedSurface,
    SurfaceBreakline,
    SurfaceFace,
    SurfaceVertex,
)
from auto_patch_v2.emit.wall_weld import _weld_to_walls, _WeldReport  # noqa: E402
from auto_patch_v2.geom.deck_plan import safe_band  # noqa: E402
from auto_patch_v2.geom.place_matrix import authored_ll, place  # noqa: E402
from auto_patch_v2.law import Law  # noqa: E402
from auto_patch_v2.model.frame import Frame  # noqa: E402
from auto_patch_v2.model.structures import WalledCut  # noqa: E402
from auto_patch_v2.planar import cut_lines  # noqa: E402
from auto_patch_v2.planar.basin_geometry import _floors_inside, _region_floor, _rim  # noqa: E402
from auto_patch_v2.planar.structure_geometry import rim_standoff, rim_yield_m  # noqa: E402
from shapely.geometry import LineString, Polygon  # noqa: E402

__all__ = ["Cell", "cells", "run"]

THICK = (0.0, 0.05, 0.2, 0.35, 0.5, 0.7071, 1.0, 2.0)
ROTATE = (0.0, 17.0, 36.0, 45.0)
LEAN = {"vertical": 0.0, "batter": 5.0, "overhang": -5.0}
OUTSIDE = ("ground", "airside", "pad", "cut")
TOP = ("level", "stepped", "low")
#: the cut: half width, half length, depth, the ground's level
HALF_W, HALF_L, DEEP, GROUND = 5.0, 12.0, 4.0, 112.5
#: ``--far``: the object of a cell is anchored here from it (X-Plane's metres put
#: its walls 0.2 m from where the frame's would)
FAR_M = (-95.0, 70.0)
#: cells stand this far apart in the window
PITCH_M = 64.0


@dataclasses.dataclass(frozen=True)
class Cell:
    """One matrix cell."""

    thick: float
    rotate: float
    lean: str
    outside: str
    top: str
    kind: str = "basin"

    def name(self) -> str:
        return (f"{self.kind} t{self.thick:g} r{self.rotate:g} {self.lean} {self.outside} "
                f"{self.top}")


def cells() -> list[Cell]:
    return ([Cell(*c) for c in itertools.product(THICK, ROTATE, LEAN, OUTSIDE, TOP)]
            + [Cell(*c, "level", "floor") for c in itertools.product(
                THICK, ROTATE, ("vertical", "batter"), ("ground", "airside", "cut"))]
            + [Cell(*c, "level", "bore") for c in itertools.product(
                THICK, ROTATE, ("vertical",), ("ground", "airside"))])


def _quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def _wall(p, q, n, t, back, top, depth0):
    """A wall along ``p -> q`` (plan; the cut on its left), ``n`` outward:
    its inside face (leaning ``back`` by the top), its cap and, where it has
    a thickness, its outside face."""
    def at(u, off, z):
        return (*(u + n * off), z)
    lo, hi = GROUND - DEEP, top
    b = back * (hi - lo) / DEEP
    # OBJ8 draws the side whose vertices run clockwise
    out = _quad(at(p, 0, lo), at(q, 0, lo), at(q, b, hi), at(p, b, hi))[::1]
    if t > 0.0:
        o = max(b + t, 0.0)
        out += _quad(at(p, b, hi), at(q, b, hi), at(q, o, hi), at(p, o, hi))
        out += _quad(at(q, o, depth0), at(p, o, depth0), at(p, o, hi), at(q, o, hi))
    return out


def _solids(c: Cell):
    """``(triangles (m, 3, 3), outline polygon)`` in the cell's own frame."""
    back = DEEP * math.tan(math.radians(LEAN[c.lean]))
    tops = {"level": GROUND, "stepped": GROUND, "low": GROUND - 1.0}
    top = tops[c.top]
    corners = [np.array(q, float) for q in ((-HALF_W, -HALF_L), (HALF_W, -HALF_L),
                                            (HALF_W, HALF_L), (-HALF_W, HALF_L))]
    # the outline: the solids' plan (of a stepped wall the half that ends first)
    tall = {"low": DEEP - 1.0, "stepped": DEEP + 0.5 * (back < 0.0)}.get(c.top, DEEP)
    reach = max(back * tall / DEEP + c.thick, 0.0)
    tris = []
    z0 = GROUND - DEEP
    a, b, d, e = ((*q, z0) for q in corners)
    if c.kind == "bore":                            # a lining under a roof, a casing over it
        t = max(c.thick, 0.0)
        for u, sg in ((-HALF_W, -1.0), (HALF_W, 1.0)):
            p, q = np.array([u, -HALF_L * sg]), np.array([u, HALF_L * sg])
            n = np.array([sg, 0.0])
            tris += _quad((*p, z0), (*q, z0), (*q, top - 0.6), (*p, top - 0.6))
            if t > 0.0:
                p, q = p + n * t, q + n * t
                tris += _quad((*q, z0), (*p, z0), (*p, top), (*q, top))
        tris += _quad((-HALF_W, -HALF_L, top - 0.6), (-HALF_W, HALF_L, top - 0.6),
                      (HALF_W, HALF_L, top - 0.6), (HALF_W, -HALF_L, top - 0.6))
        tris += _quad((-HALF_W - t, -HALF_L, top), (-HALF_W - t, HALF_L, top),
                      (HALF_W + t, HALF_L, top), (HALF_W + t, -HALF_L, top))
        return np.array(tris, float), Polygon([(-HALF_W - t, -HALF_L), (HALF_W + t, -HALF_L),
                                               (HALF_W + t, HALF_L), (-HALF_W - t, HALF_L)])
    tris += _quad(a, e, d, b)                       # the floor, drawn upward
    for k in range(4):
        p, q = corners[k], corners[(k + 1) % 4]
        u = (q - p) / math.dist(p, q)
        n = np.array([u[1], -u[0]])
        if c.outside == "pad" and k == 2:
            # a building's face, its roof running on behind it
            w = GROUND + 8.0
            tris += _quad((*p, z0), (*q, z0), (*q, w), (*p, w))
            tris += _quad((*p, w), (*q, w), (*(q + n * 10.0), w), (*(p + n * 10.0), w))
            continue
        grow = u * (reach if c.thick > 0.0 else 0.0)
        if c.top == "stepped":
            m = (p + q) / 2.0
            tris += _wall(p - grow, m, n, c.thick, back, GROUND + 0.5, GROUND - 0.4)
            tris += _wall(m, q + grow, n, c.thick, back, top, GROUND - 0.4)
        else:
            tris += _wall(p - grow, q + grow, n, c.thick, back, top, min(top, GROUND) - 0.4)
    if c.outside == "cut":                          # the wall between two cuts
        h = c.thick / 2.0
        for s in (-1.0, 1.0):
            p, q = np.array([s * h, -HALF_L]), np.array([s * h, HALF_L])
            if s > 0:
                p, q = q, p
            # its faces look away from each other
            tris += _quad((*q, z0), (*p, z0), (*p, GROUND), (*q, GROUND))
        if h > 0.0:
            tris += _quad((-h, -HALF_L, GROUND), (-h, HALF_L, GROUND), (h, HALF_L, GROUND),
                          (h, -HALF_L, GROUND))
    end = 0.0 if c.outside == "pad" else reach
    outline = Polygon([(-HALF_W - reach, -HALF_L - reach), (HALF_W + reach, -HALF_L - reach),
                       (HALF_W + reach, HALF_L + end), (-HALF_W - reach, HALF_L + end)])
    return np.array(tris, float), outline


def _turn(pts, deg, at):
    """``pts`` turned ``deg`` and placed at ``at``; to the micrometre, so a
    rotated corner on a lattice tie rounds one way on every libm."""
    r = math.radians(deg)
    m = np.array([[math.cos(r), math.sin(r)], [-math.sin(r), math.cos(r)]])
    return np.round(np.asarray(pts, float)[..., :2] @ m + at, 6)


class _Map:
    """The arrangement of one cell: vertices by lattice point, faces."""

    def __init__(self, to_ll):
        self.ids, self.verts, self.faces, self.breaks, self.to_ll = {}, [], [], [], to_ll

    def vertex(self, q, z):
        k = (round(q[0], 6), round(q[1], 6))
        if k not in self.ids:
            self.ids[k] = len(self.verts)
            self.verts.append(SurfaceVertex(self.ids[k], self.to_ll(*q), z))
        return self.ids[k]

    def ring(self, coords, z):
        return tuple(self.vertex(q, z) for q in list(coords)[:-1])

    def face(self, role, ref, poly, z):
        self.faces.append(SurfaceFace(len(self.faces), role, ref,
                                      self.ring(poly.exterior.coords, z),
                                      tuple(self.ring(h.coords, z) for h in poly.interiors), ""))


def _surface(c: Cell, law: Law, frame: Frame, phase, far=(0.0, 0.0)):
    """``(surface as merged, the cut record, solids)`` of one cell, its object
    anchored ``far`` from it; the solids where X-Plane draws them."""
    tris, outline = _solids(c)
    put, drawn_at = _placers(c, frame, phase, far)
    placed = np.dstack([put(tris[:, :, :2]), tris[:, :, 2]])
    drawn = np.dstack([drawn_at(tris[:, :, :2]), tris[:, :, 2]])
    region = Polygon(put(outline.exterior.coords))
    plate = Polygon(put([(-HALF_W, -HALF_L), (HALF_W, -HALF_L), (HALF_W, HALF_L),
                         (-HALF_W, HALF_L)]))
    if c.kind != "basin":
        return (*_surface_of_class(c, law, frame, placed, plate, put), drawn)
    tb = law.tables
    grid, co, bl = tb.emit.identity.min_distinct_spacing_m, tb.structures.cutout, \
        tb.structures.basin
    shell = float(region.exterior.distance(plate.exterior))
    _i, standoff = rim_standoff(shell, co)
    yields = [0.0] if shell < bl.min_solid_thickness_m else [rim_yield_m(shell, co)]
    rim = _rim(region.buffer(yields[0], join_style="mitre") if yields[0] > 1e-9 else region, 0.0,
               grid)
    assert _floors_inside([plate], rim, standoff, grid)
    floors = _region_floor(rim, standoff, [], grid)
    walls = _CutTriangles(placed, float(tb.structures.walled_plate.wall_normal_y_max))
    old, cut_lines.cut_triangles = cut_lines.cut_triangles, lambda *a: walls
    try:
        airport = SimpleNamespace(dem=SimpleNamespace(z=lambda x, y: GROUND), frame=frame)
        shape, faces = cut_lines.cut_faces(airport, region, (), None, law, GROUND - DEEP)
    finally:
        cut_lines.cut_triangles = old
    m = _Map(frame.transformers()[1])
    for f in floors:
        m.face("tunnel_trench", "basin_floor:0", f, GROUND - DEEP)
    if c.outside in ("airside", "pad"):
        apron = shapely.set_precision(region.buffer(8.0, join_style="mitre"), grid)
        m.face("apron", "pav0", apron.difference(rim), GROUND)
    ids = m.ring(rim.exterior.coords, GROUND)
    m.breaks.append(SurfaceBreakline(0, "structure_rim", "basin_wall:0", (*ids, ids[0])))
    surf = GradedSurface("XXXX", "icao", frame.origin, frame.crs, frame.identity_dp,
                         tuple(m.verts), tuple(m.faces), tuple(m.breaks), {})
    cut = SimpleNamespace(id="basin:0", floor_ref="basin_floor:0", wall_ref="basin_wall:0",
                          outline=shape, faces=tuple(faces))
    return merge_sub_spacing(surf, law), cut, drawn


def _placers(c: Cell, frame: Frame, phase, far):
    """``(put, drawn)``: a cell's plan points in the frame, as the engine
    places its object (anchored ``far`` from it) and as X-Plane draws it."""
    at = np.asarray(phase, float) + far
    if not any(far):
        def near(pts):
            return _turn(pts, c.rotate, at)
        return near, near
    to_xy, to_ll = frame.transformers()
    lat, lon = to_ll(*at)
    anchor = frame.placer()(lon, lat)

    def own(pts):
        e, n = np.moveaxis(_turn(pts, c.rotate, -np.asarray(far, float)), -1, 0)
        return e, -n

    def put(pts):
        return np.stack(place(anchor, 0.0, *own(pts)), -1)

    def drawn(pts):
        la, lo = authored_ll(lat, lon, 0.0, *own(pts))
        return np.reshape([to_xy(x, y) for x, y in zip(
            np.ravel(lo).tolist(), np.ravel(la).tolist(), strict=True)], (*np.shape(la), 2))
    return put, drawn


#: the road in a bore stands this far off its walls
ROAD_OFF_M = 2.0


def _surface_of_class(c: Cell, law: Law, frame: Frame, placed, plate, put):
    """The trench object's floor (``planar/object_floor_cells``: the floor's
    own plan and a fixed band) and the bore (``planar/bore_walls``)."""
    from auto_patch_v2.planar import bore_walls
    tb = law.tables
    grid, ob = tb.emit.identity.min_distinct_spacing_m, tb.structures.tunnel.object
    walls = _CutTriangles(placed, float(tb.structures.walled_plate.wall_normal_y_max))
    old = cut_lines.cut_triangles, bore_walls.cut_triangles
    cut_lines.cut_triangles = bore_walls.cut_triangles = lambda *a, **k: walls
    airport = SimpleNamespace(dem=SimpleNamespace(z=lambda x, y: GROUND), frame=frame)

    def floor_z(x, y):
        return GROUND - DEEP
    try:
        if c.kind == "floor":
            low = plate
            rim = plate.buffer(0.5 * float(ob.wall_face_max_thickness_m), join_style="mitre")
        else:
            line = LineString(put([(0.0, -HALF_L), (0.0, HALF_L)]))
            got = bore_walls.read((), None, law, line, (0.0, 0.0), 0.0, HALF_W - ROAD_OFF_M,
                                  floor_z, lambda x, y: GROUND, safe_band(law))
            assert got is not None
            low, rim = got.floor, got.rim
        shape, faces = cut_lines.cut_faces(airport, rim, (), None, law, floor_z,
                                           least_m=float(ob.wall_sample_m),
                                           bare_m=tb.emit.cockpit.motion_step_m)
    finally:
        cut_lines.cut_triangles, bore_walls.cut_triangles = old
    m = _Map(frame.transformers()[1])
    low, rim = (shapely.set_precision(g, grid) for g in (low, rim))
    m.face("tunnel_trench", "basin_floor:0", low, GROUND - DEEP)
    if c.outside == "airside":
        # (no apron lies across a bore's mouth)
        apron = shapely.set_precision(rim.buffer(8.0, join_style="mitre"), grid).difference(rim)
        if c.kind == "bore":
            u, v = HALF_W + max(safe_band(law), c.thick) - 0.5, HALF_L - 0.5
            for w in (v, -v - 30.0):
                apron = apron.difference(Polygon(put(
                    [(-u, w), (u, w), (u, w + 30.0), (-u, w + 30.0)])))
            apron = shapely.set_precision(apron, grid)
        for part in getattr(apron, "geoms", [apron]):
            m.face("apron", "pav0", part, GROUND)
    if c.kind == "floor":
        ids = m.ring(rim.exterior.coords, GROUND)
        runs = [(*ids, ids[0])]
    else:                                           # a run each side, open at the mouths
        def corner(g, u, v):
            p = put([(u, v)])[0]
            return min(g.exterior.coords, key=lambda q: math.dist(q, p))
        runs = []
        ring = list(rim.exterior.coords)[:-1]
        for u in (-HALF_W, HALF_W):
            out = u + math.copysign(max(safe_band(law), c.thick), u)
            i, j = (ring.index(corner(rim, out, v)) for v in (-HALF_L, HALF_L))
            ways = (ring[i:] + ring[:i])[:(j - i) % len(ring) + 1], \
                (ring[i::-1] + ring[:i:-1])[:(i - j) % len(ring) + 1]
            runs.append((m.vertex(corner(low, u, -HALF_L), GROUND - DEEP),
                         *(m.vertex(q, GROUND) for q in min(ways, key=lambda w: abs(
                             shapely.length(shapely.linestrings(w)) - 2.0 * HALF_L))),
                         m.vertex(corner(low, u, HALF_L), GROUND - DEEP)))
    m.breaks += [SurfaceBreakline(k, "structure_rim", "basin_wall:0", r)
                 for k, r in enumerate(runs)]
    surf = GradedSurface("XXXX", "icao", frame.origin, frame.crs, frame.identity_dp,
                         tuple(m.verts), tuple(m.faces), tuple(m.breaks), {})
    return merge_sub_spacing(surf, law), WalledCut(
        "cut:0", "basin_floor:0", "basin_wall:0", shape, tuple(faces))


def _mesh(surfaces, work, level):
    """The DSF triangles ``(m, 3, 3)`` (lon, lat, z) of the welded surfaces."""
    import make_mesh_dsf_fixture as fx
    vm = fx.VECT.Vector_Map()
    vm.insert_way(fx._square(*fx.FRAME, 0.0), "DUMMY", check=True)
    seeds = []
    for s in surfaces:
        ll = {v.id: (v.ll[1] - fx.LON, v.ll[0] - fx.LAT, v.z) for v in s.vertices}
        rings = [f.ring for f in s.faces] + [h for f in s.faces for h in f.holes]
        # (a rim run ends on the floor's corners: it is no ring)
        for ids in [(*r, r[0]) for r in rings] + [b.vertices for b in s.breaklines]:
            vm.insert_way(np.array([ll[i] for i in ids]), fx.VMAP.PATCH_RING_MARKER, check=True)
        seeds += [np.array(Polygon([ll[i][:2] for i in f.ring],
                                   [[ll[i][:2] for i in h] for h in f.holes])
                           .representative_point().coords[0]) for f in s.faces]
    vm.seeds["INTERP_ALT"] = seeds
    vm.snap_to_grid(9)
    vm.write_node_file(os.path.join(work, fx.STEM + ".node"))
    vm.write_poly_file(os.path.join(work, fx.STEM + ".poly"))
    dem = fx.dem_window()
    np.full((dem.nydem, dem.nxdem), GROUND, np.float32).tofile(
        os.path.join(work, fx.STEM + ".alt"))
    res = fx.run_triangle(work)
    if res.returncode:
        raise SystemExit(f"Triangle4XP: {(res.stdout + res.stderr)[-400:]}")
    fx.run_mesh_stage(work)
    import O4_DSF_Utils as DSF
    old, DSF.quad_init_level = DSF.quad_init_level, level
    try:
        dsf = fx.run_dsf_stage(work, "full_ortho")
    finally:
        DSF.quad_init_level = old
    path = os.path.join(work, "out.dsf")
    with open(path, "wb") as fh:
        fh.write(dsf)
    box = (fx.LON + fx.FRAME[0], fx.LAT + fx.FRAME[0], fx.LON + fx.FRAME[1],
           fx.LAT + fx.FRAME[1])
    return ds.tile_triangles(path, box, ds.dsftool(), None)


def run(some, level: int = 3, far=(0.0, 0.0)) -> list[dict]:
    """One row per cell of ``some`` (at most one window's worth), meshed
    together in a tile whose point pools start at ``level``."""
    import make_mesh_dsf_fixture as fx
    law = Law.for_airport("XXXX")
    k_lon = 111320.0 * math.cos(math.radians(fx.LAT + fx.FRAME[0]))
    across = int((fx.FRAME[1] - fx.FRAME[0]) * k_lon / PITCH_M) - 1
    out, welded = [], []
    for k, c in enumerate(some):
        lat = fx.LAT + fx.FRAME[0] + (k // across + 1) * PITCH_M / 111320.0
        lon = fx.LON + fx.FRAME[0] + (k % across + 1) * PITCH_M / k_lon
        assert lat < fx.LAT + fx.FRAME[1] - PITCH_M / 222640.0, "more cells than the window holds"
        frame = Frame("XXXX", (lat, lon), 11)
        surf, cut, solids = _surface(c, law, frame, (0.13 * (k % 4), 0.11 * (k % 5)),
                                     far)
        rep = _WeldReport()
        done = _weld_to_walls(surf, [cut], law, rep)
        z = {v.id: v.z for v in surf.vertices}
        row = {"cell": c.name(), "chains": len(cut.faces), "refused": list(rep.refused),
               # (a bore's mouth is open: its last stretch is the mouth's)
               "block": c.thick + DEEP * math.tan(math.radians(abs(LEAN[c.lean])))
               + ROAD_OFF_M * (c.kind == "bore"),
               "lifted": sum(z.get(v.id, v.z) != v.z for v in done.vertices)}
        out.append(row)
        welded.append((frame, done, solids, row, c, cut))
    with tempfile.TemporaryDirectory() as work:
        drawn = _mesh([w[1] for w in welded], work, level)
    for frame, done, solids, row, c, cut in welded:
        site = ds.Frame(*frame.origin)
        to_ll = frame.transformers()[1]
        flat = np.array([to_ll(x, y) for x, y in solids[:, :, :2].reshape(-1, 2)])
        e, n = site.enter(flat[:, 0], flat[:, 1])
        sol = np.dstack([e.reshape(-1, 3), n.reshape(-1, 3), solids[:, :, 2]])
        e, n = site.enter(drawn[:, :, 1], drawn[:, :, 0])
        ground = drawn_walls._near(np.dstack([e, n, drawn[:, :, 2]]), np.zeros(2), 30.0)
        ll = {v.id: v.ll for v in done.vertices}
        rims = [[ll[i] for i in b.vertices] for b in done.breaklines]
        # no cut through the block where two walls meet
        corner, drawn_walls.CORNER_M = drawn_walls.CORNER_M, drawn_walls.CORNER_M + row["block"]
        rows = drawn_walls.site_rows(rims, site, 30.0, ground, sol)
        drawn_walls.CORNER_M = corner
        # (an apron's edge on a walled cut's rim stays where the map put it)
        kept = isinstance(cut, WalledCut) and c.outside == "airside"
        for r in rows:
            r["fails"] = [f for f in r["fails"] if not (kept and f.startswith("outside"))]
        bad = [r for r in rows if r["fails"]]
        row.update(cuts=len(rows), failed=len(bad),
                   hidden_cm=max((r["hidden_cm"] for r in rows), default=0.0),
                   reach_m=max((r["reach_m"] for r in rows), default=0.0),
                   outside_cm=max((abs(r["outside_cm"]) for r in rows), default=0.0),
                   why=bad[0]["fails"] if bad else [])
        # (a corner refused beside an apron's end is named, and no fault where
        # every cut is drawn right)
        row["ok"] = bool(rows) and not bad and not row["lifted"] \
            and (kept or not row["refused"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sample", type=int, default=0, help="every N-th of the matrix, N cells")
    ap.add_argument("--only", default="", help="cells whose name holds this text")
    ap.add_argument("--level", type=int, nargs="*", default=[3, 6])
    ap.add_argument("--far", action="store_true", help="the objects anchored off their cuts")
    args = ap.parse_args(argv)
    todo = [c for c in cells() if args.only in c.name()]
    if args.sample:
        todo = todo[::max(1, len(todo) // args.sample)]
    failed = 0
    for level in args.level:
        for k in range(0, len(todo), 288):
            for r in run(todo[k:k + 288], level, FAR_M if args.far else (0.0, 0.0)):
                if not r["ok"]:
                    failed += 1
                    print(f"FAIL level {level} {r['cell']}: {r['failed']} of {r['cuts']} cuts, "
                          f"hidden {r['hidden_cm']:.0f} cm, reach {r['reach_m']:.2f} m, outside "
                          f"{r['outside_cm']:.0f} cm, {r['chains']} chain(s) {r['why']} "
                          f"{r['refused'][:2]}")
                sys.stdout.flush()
    print(f"{len(todo) * len(args.level)} cells, {failed} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
