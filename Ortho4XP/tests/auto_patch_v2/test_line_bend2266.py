"""RULINGS 2026-12-01g (#2266): a fence or a hedge links no two buildings and
follows the ground along its foot (``airport/free_line``, ``airport/
line_bend``, ``obj8_warp``'s ``line`` item).

Synthetic and hermetic: hand-built OBJ8 files, cut and read back through the
engine's own reader."""
from __future__ import annotations

import types

import numpy as np
import pytest
from auto_patch_v2.airport import free_line as FL
from auto_patch_v2.airport import line_bend as LB
from auto_patch_v2.airport import line_object as LO
from auto_patch_v2.airport import obj8
from auto_patch_v2.airport import obj8_split as OS

LAW = LB.BendLaw(FL.FreeLaw(LO.LineLaw(20.0, 6.0, LO.RibbonLaw(1.5, 0.33, 0.5)), 0.5, 2.5),
                 0.3, 0.05, 1.0)


def _write(path, verts, tris, anim=False) -> str:
    idx = [q for t in tris for q in t]
    cmds = [f"TRIS\t0 {len(idx)}"]
    if anim:
        cmds = ["ANIM_begin", "ANIM_trans\t0 0 0\t0 0 0\t0 1\tsim/none", *cmds, "ANIM_end"]
    out = ["I", "800", "OBJ", "", "TEXTURE\ttest.dds",
           f"POINT_COUNTS\t{len(verts)} 0 0 {len(idx)}", ""]
    out += [f"VT\t{x:.3f} {y:.3f} {z:.3f}\t0.0 0.0 1.0\t{x / 10.0:.4f} {y:.4f}"
            for x, y, z in verts]
    out += [f"IDX\t{q}" for q in idx] + [""] + cmds
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return str(path)


def _panels(xs, h=2.0, z=0.0, foot=lambda x: 0.0):
    v, t = [], []
    for x in xs:
        v += [(float(x), foot(x), z), (float(x), foot(x) + h, z)]
    for k in range(len(xs) - 1):
        a = 2 * k
        t += [(a, a + 2, a + 3), (a, a + 3, a + 1)]
    return v, t


def _box(x0, x1, z0, z1, h, base=0.0):
    v = [(x, y, z) for y in (base, h) for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
    t = [(4, 5, 6), (4, 6, 7)]
    for k in range(4):
        n = (k + 1) % 4
        t += [(k, n, n + 4), (k, n + 4, k + 4)]
    return v, t


def _join(*meshes):
    v, t = [], []
    for mv, mt in meshes:
        n = len(v)
        v += mv
        t += [tuple(q + n for q in tri) for tri in mt]
    return v, t


def _comps(path):
    g = obj8.parse_obj8(path)
    return g, obj8.solid_components(g)


def _tris(g):
    return np.vstack([np.asarray(c.tris) for c in obj8.solid_components(g)])


def _cut(path, comp_bend, offset=(0.0, 0.0, 0.0)):
    body = OS.BodyCut(0, tuple(range(len(_comps(path)[1]))), offset,
                      warp=(("line", comp_bend.verts, comp_bend.joins),))
    res = OS.split_obj8(path, [body], "objects/f.obj", allow_single=True)
    return res.files[0]


def _read(text, tmp_path):
    p = tmp_path / "cut.obj"
    p.write_text(text, encoding="utf-8", newline="\n")
    return obj8.parse_obj8(str(p))


def _ll(x, z):
    return z, x                                    # the "surface" reads (z, x)


def _bend(path, ground, zero=0.0, k=0, step=5.0):
    g, cs = _comps(path)
    surf = lambda la, lo: ground(lo)               # noqa: E731
    return LB.bend_of(g, cs[k], zero, surf, _ll, LAW, step)


def _slope(x):
    return 0.02 * x                                # 2 %: 2 m over 100 m


def test_a_fence_on_one_zero_follows_the_ground_and_its_top_follows_its_foot(tmp_path):
    path = _write(tmp_path / "f.obj", *_panels(np.arange(0.0, 100.1, 10.0)))
    b = _bend(path, _slope, zero=1.0)
    assert b.why == "bent" and b.before[0] == pytest.approx(1.0) and b.after[0] < 1e-6
    g = _read(_cut(path, b).text, tmp_path)
    for x, y, _z in g.vertices:
        assert min(abs(y + 1.0 - _slope(x)), abs(y + 1.0 - _slope(x) - 2.0)) < 2e-3


def test_no_edge_changes_by_more_than_its_ground(tmp_path):
    path = _write(tmp_path / "f.obj", *_panels(np.arange(0.0, 100.1, 10.0)))
    g0, cs = _comps(path)
    ground = lambda x: 0.6 * np.sin(x / 9.0)       # noqa: E731
    b = _bend(path, ground, zero=0.0)
    d = {v: q for v, _c, q in b.verts}
    for tri in cs[0].tris:
        for i, j in ((0, 1), (1, 2), (0, 2)):
            p, q = int(tri[i]), int(tri[j])
            rise = abs(ground(g0.vertices[p][0]) - ground(g0.vertices[q][0]))
            assert abs(d[p] - d[q]) <= rise + 1e-3


def test_a_long_panel_is_cut_where_its_straight_foot_would_leave_the_ground(tmp_path):
    """One 40 m panel over a hump: the foot read every ground cell."""
    path = _write(tmp_path / "f.obj", *_panels([0.0, 40.0]))
    ground = lambda x: 1.0 - abs(x - 20.0) / 20.0  # noqa: E731
    b = _bend(path, ground)
    assert b.why == "bent" and len(b.joins) == 1 and b.after[0] <= 0.05
    f = _cut(path, b)
    g = _read(f.text, tmp_path)
    foot = {round(x, 2): y for x, y, _z in g.vertices if y < ground(x) + 1.0}
    top = {round(x, 2): y for x, y, _z in g.vertices if y > ground(x) + 1.0}
    assert len(foot) > 2 and set(foot) == set(top)
    assert all(abs(top[x] - foot[x] - 2.0) < 2e-3 for x in foot)
    # closed: the cut panel's area in the panel plane is the authored one
    t = g.vertices[_tris(g)]
    flat = t - np.stack([np.zeros_like(t[..., 0]), ground_of(t[..., 0], ground),
                         np.zeros_like(t[..., 0])], axis=-1)
    area = 0.5 * np.linalg.norm(np.cross(flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]),
                                axis=1).sum()
    assert area == pytest.approx(80.0, abs=1.0)


def ground_of(x, ground):
    return np.vectorize(ground)(x)


def test_every_triangle_on_a_cut_edge_takes_the_cut(tmp_path):
    """A post in mid panel: a triangle of three columns shares the long
    edge.  No edge of the written mesh is left with a vertex on it."""
    v = [(0.0, 0.0, 0.0), (40.0, 0.0, 0.0), (40.0, 2.0, 0.0), (0.0, 2.0, 0.0), (20.0, 4.0, 0.0)]
    path = _write(tmp_path / "f.obj", v, [(0, 1, 2), (0, 2, 3), (3, 2, 4)])
    b = _bend(path, lambda x: 1.0 - abs(x - 13.0) / 27.0)
    f = _cut(path, b)
    g = _read(f.text, tmp_path)
    tris = _tris(g)
    edges: dict = {}
    for tri in tris:
        for i, j in ((0, 1), (1, 2), (2, 0)):
            e = tuple(sorted((tuple(np.round(g.vertices[tri[i]], 3)),
                              tuple(np.round(g.vertices[tri[j]], 3)))))
            edges[e] = edges.get(e, 0) + 1
    # an edge on the outline is in one triangle, every other in two: a
    # T-junction would leave an inner edge with one
    single = [e for e, n in edges.items() if n == 1]
    ends: dict = {}
    for a, c in single:
        ends[a] = ends.get(a, 0) + 1
        ends[c] = ends.get(c, 0) + 1
    assert all(n == 2 for n in ends.values()) and max(edges.values()) == 2


def test_only_the_lines_own_vertices_move(tmp_path):
    """A building wall whose corner stands at the fence's own column."""
    path = _write(tmp_path / "f.obj", *_join(_panels(np.arange(0.0, 60.1, 20.0)),
                                            _box(60.0, 80.0, 0.0, 20.0, 8.0, base=0.1)))
    g0, cs = _comps(path)
    k = next(i for i, c in enumerate(cs) if c.max_y < 3.0)
    b = _bend(path, _slope, k=k)
    g = _read(_cut(path, b).text, tmp_path)
    assert sorted(round(y, 3) for x, y, z in g.vertices if z > 0.0) == [0.1, 0.1, 8.0, 8.0]
    assert (60.0, 0.1, 0.0) in {tuple(np.round(q, 3)) for q in g.vertices}
    assert len(g0.vertices) <= len(g.vertices)


def test_a_line_within_the_bar_and_one_over_a_wall_keep_their_seat(tmp_path):
    path = _write(tmp_path / "f.obj", *_panels(np.arange(0.0, 100.1, 10.0)))
    assert _bend(path, lambda x: 0.25).why == "on_ground"
    assert _bend(path, lambda x: 4.0 if x > 45.0 else 0.0).why == "steep"
    assert _bend(path, lambda x: None).why == "off_surface"


def test_a_short_piece_no_bend_can_carry_is_set_down_rigid(tmp_path):
    path = _write(tmp_path / "f.obj", *_panels([0.0, 4.0], h=0.8))
    b = _bend(path, lambda x: 3.0 if x > 2.0 else 1.0)
    assert b.why == "set_down" and len({d for _v, _c, d in b.verts}) == 1


def test_a_building_of_one_component_is_no_sheet(tmp_path):
    g, cs = _comps(_write(tmp_path / "b.obj", *_box(0.0, 200.0, 0.0, 5.0, 4.0)))
    assert not LB.is_sheet(g, cs[0])
    g, cs = _comps(_write(tmp_path / "f.obj", *_panels([0.0, 50.0])))
    assert LB.is_sheet(g, cs[0])


# ── which line stands free ───────────────────────────────────────────────

D = 1e-5                                           # ~1.1 m


def _part(pid, x0, x1, y0, y1, h, base=0.0, line=False, feet=((0.0, 0.0, 0.0),)):
    r = ((y0 * D, x0 * D), (y0 * D, x1 * D), (y1 * D, x1 * D), (y1 * D, x0 * D))
    return types.SimpleNamespace(pid=pid, rings=(r,), box=(y0 * D, x0 * D, y1 * D, x1 * D),
                                 line=line, height_m=h, base_y=base, feet=feet, scatter=False)


def _free(*parts):
    u = types.SimpleNamespace(id="f", anchor=(0.0, 0.0),
                              members=[types.SimpleNamespace(parts=parts)])
    return FL.free_line_pids(u, 1.0)


def test_a_fence_between_two_buildings_stands_free_and_a_wall_does_not():
    fence = _part(2, 10.0, 60.0, 5.0, 5.1, 2.4)
    halls = (_part(1, 0.0, 9.5, 0.0, 20.0, 8.0), _part(3, 60.5, 90.0, 0.0, 20.0, 8.0))
    assert _free(fence, *halls) == {2}
    roof = _part(4, 8.0, 62.0, 0.0, 20.0, 0.3, base=4.0)
    assert _free(fence, *halls, roof) == frozenset()


def test_a_railing_a_trench_wall_a_track_and_a_footless_sheet_are_no_free_line():
    for p in (_part(2, 0.0, 50.0, 5.0, 5.1, 1.1, base=4.0),
              _part(2, 0.0, 50.0, 5.0, 5.1, 3.0, base=-4.0),
              _part(2, 0.0, 300.0, 5.0, 9.0, 0.4),
              _part(2, 0.0, 50.0, 5.0, 5.1, 1.1, feet=()),
              _part(2, 0.0, 50.0, 5.0, 5.1, 8.0)):
        assert _free(p) == frozenset()


def test_a_line_file_is_free_by_its_file():
    assert _free(_part(2, 0.0, 5.0, 5.0, 5.1, 1.1, base=4.0, line=True)) == {2}
