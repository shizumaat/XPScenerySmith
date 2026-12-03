"""Grouping stage 5 (V5, owner RULINGS 2026-12-02a; SPEC-stage45 §2): ONE
DSF point per group, the seat on the row, no baked ``y``.

Synthetic: one view group of posts on a sloping pad (``surface`` a plane),
two placements of it at two headings, the share's rule zero ``ZERO``.
T9-T15 of the spec."""
from __future__ import annotations

import dataclasses as dc
import math
import types

import numpy as np

from auto_patch_v2.airport import anchor_rule as AR
from auto_patch_v2.airport import dsf_write as DW
from auto_patch_v2.airport import group_anchor as GA
from auto_patch_v2.airport import obj8
from auto_patch_v2.airport import obj8_split as OS
from auto_patch_v2.airport import placement_file as PF
from auto_patch_v2.airport import touch_seat as TS
from auto_patch_v2.airport.open_frame_seat import at_zero, group_key
from auto_patch_v2.airport.placement_record import Body, Split
from auto_patch_v2.geom.place_matrix import authored_ll, xplane_m_per_deg
from auto_patch_v2.model import placement as PM
from auto_patch_v2.model.rebake import Part

from test_objtilt162 import _two_posts

LA0, LO0 = 21.0400, -86.8800
ML, MO = xplane_m_per_deg(LA0)
ZERO = 6.16
GRADE = 0.004
ROOT = "fu:g208"
LAW = dict(tol_m=0.3, band_m=1.0, contact_tol_m=0.3)


def _surface(la, lo):
    return 5.80 + GRADE * ((lo - LO0) * MO)


def _xy(x, y):
    return LA0 + y / ML, LO0 + x / MO


def _part(pid, x, y, foot_y=0.0, area=100.0):
    la, lo = _xy(x, y)
    feet = tuple((*_xy(x + dx, y + dy), foot_y) for dx in (-2, 2) for dy in (-2, 2))
    return Part(pid, pid, la, lo, foot_y, area, (la, lo, la, lo), feet=feet)


def _plan(parts_by_frame):
    units = [types.SimpleNamespace(id=f, anchor=(LA0, LO0), agl_m=0.0,
                                   members=(types.SimpleNamespace(id=f"dsf:{f}", parts=tuple(ps)),))
             for f, ps in parts_by_frame.items()]
    return types.SimpleNamespace(units=units)


def _groups(parts_by_frame, root=ROOT):
    return {p.pid: (root, ZERO) for ps in parts_by_frame.values() for p in ps}


def _zeros(parts_by_frame, root=ROOT):
    return {group_key(root, f): (ZERO, 0.0) for f in parts_by_frame}


def _member(zero_y=0.0, heading=0.0):
    return types.SimpleNamespace(id="dsf:1", resource="objects/posts.obj", zero_y=zero_y,
                                 plate_kind="", heading_deg=heading)


def _record(heading, rlat, rlon, alat, alon, m, pid=1, **kw):
    """A written record: one body anchored at its own point at ZERO."""
    sz = _surface(alat, alon)
    y0 = sz - ZERO
    off = PF.authored_offset(alat, alon, y0, rlat, rlon, heading)
    a = AR.Anchor(AR.BUILDING, alat, alon, y0, "group zero", sz, offset=off)
    b = Body(0, AR.BUILDING, (0,), a, "", pids=(pid,), cut_components=(0,), **kw)
    b = PF.named_body(m, b)
    return Split(0, m.id, m.resource, "", rlat, rlon, heading, (b,))


def _elect(parts, exclusions=()):
    return GA.elect(_plan(parts), _groups(parts), _zeros(parts), _surface, exclusions, **LAW)


def _world(rec, b, x, y, z):
    """Where a pristine vertex ``(x, y, z)`` of member ``b``'s file draws:
    the row at the anchor, the file's vertex less the baked offset."""
    off = (b.anchor.offset[0], b.anchor.offset[1], b.anchor.offset[2])
    la, lo = authored_ll(b.anchor.lat, b.anchor.lon, rec.heading, x - off[0], z - off[2])
    return la, lo


def test_t9_two_placements_at_two_headings_share_one_row_point():
    parts = {"u1": [_part(1, 0, 0), _part(2, 30, 0, area=900.0)]}
    pts = _elect(parts)
    assert list(pts) == [(ROOT, (21, -87))]
    recs = []
    for h, (ax, ay), pid in ((0.0, (40, 5), 1), (90.0, (-10, 20), 2)):
        m = _member(heading=h)
        r = _record(h, *_xy(5, 5), *_xy(ax, ay), m, pid=pid)
        out = GA.reanchor(r, m, pts, lambda b: ROOT, _surface)
        b0, b1 = r.bodies[0], out.bodies[0]
        assert (b1.anchor.lat, b1.anchor.lon) == pts[(ROOT, (21, -87))]
        assert b1.keeps_y() and b1.unbaked_zero_y == 0.0
        # the drawn model does not move in plan (to the millimetre)...
        for x, z in ((0.0, 0.0), (25.0, -12.0), (-40.0, 31.0)):
            p0, p1 = _world(r, b0, x, 0, z), _world(out, b1, x, 0, z)
            assert math.hypot((p0[0] - p1[0]) * ML, (p0[1] - p1[1]) * MO) < 1e-3
        # ...nor in height: its zero is the share's
        assert abs(b1.anchor.surface_z - b1.anchor.y_zero - ZERO) < 1e-9
        recs.append(out)
    assert len({(r.bodies[0].anchor.lat, r.bodies[0].anchor.lon) for r in recs}) == 1


def test_t10_the_file_keeps_the_pristine_y_and_the_row_carries_the_seat(tmp_path):
    p, _n = _two_posts(tmp_path)
    m = _member(zero_y=0.4)
    parts = {"u1": [_part(1, 0, 0)]}
    r = _record(0.0, LA0, LO0, *_xy(3, 3), m)
    b = GA.reanchor(r, m, _elect(parts), lambda b: ROOT, _surface).bodies[0]
    b = dc.replace(b, lift_m=0.5)
    off = PF.baked_offset(m, b)
    assert off[1] == 0.0 and off[0] == b.anchor.offset[0] and off[2] == b.anchor.offset[2]
    geom = obj8.parse_obj8(str(p))
    comps = obj8.solid_components(geom)
    res = OS.split_obj8(str(p), [OS.BodyCut(k, (k,), off, ()) for k in range(len(comps))],
                        "objects/posts.obj")
    ys = [float(ln.split()[2]) for f in res.files for ln in f.text.splitlines()
          if ln.startswith("VT")]
    assert (round(min(ys), 3), round(max(ys), 3)) == (0.0, 3.0)
    assert abs(b.row_agl() - (0.5 - b.anchor.y_zero - 0.4)) < 1e-12
    assert PF.named_body(m, b).new_resource == OS.body_resource_name(m.resource, 0, off)


def test_t11_an_excluded_body_is_byte_identical():
    m = _member()
    parts = {"u1": [_part(1, 0, 0)]}
    pts = _elect(parts)
    seat = types.SimpleNamespace(applied=True, grad=(0.01, 0.0))
    for kw in (dict(band=(0.0, 1.0, 0.0, 1.0)), dict(msl_z=7.0), dict(warp=(("foot", ()),))):
        r = _record(0.0, LA0, LO0, *_xy(3, 3), m, **kw)
        assert GA.reanchor(r, m, pts, lambda b: ROOT, _surface) is r
    r = _record(0.0, LA0, LO0, *_xy(3, 3), m)
    tilted = dc.replace(r, bodies=(dc.replace(r.bodies[0], seat=seat),))
    assert GA.reanchor(tilted, m, pts, lambda b: ROOT, _surface) is tilted
    assert GA.reanchor(r, m, pts, lambda b: None, _surface) is r          # a free line
    counts: dict = {}
    GA.reanchor(tilted, m, pts, lambda b: ROOT, _surface, counts=counts)
    assert counts == {"group_anchor_kept_rows": 1}
    b = r.bodies[0]
    assert PF.baked_offset(m, b) == b.anchor.offset and b.row_agl() is None


def test_t12_a_zero_move_renames_nothing_and_cuts_nothing():
    m = _member()
    parts = {"u1": [_part(1, 0, 0)]}
    r = GA.reanchor(_record(0.0, LA0, LO0, *_xy(3, 3), m), m, _elect(parts),
                    lambda b: ROOT, _surface)
    r = dc.replace(r, bodies=tuple(PF.named_body(m, b) for b in r.bodies))  # as the cut names it
    moved = at_zero(r, m, ZERO + 0.3, lambda b: True, "re-seat")
    b0, b1 = r.bodies[0], moved.bodies[0]
    assert b1.new_resource == b0.new_resource
    assert abs(b1.row_agl() - b0.row_agl() - 0.3) < 1e-9
    counts: dict = {}
    splits = [moved]
    names = TS._recut(splits, ["u1"], [r], {0}, {0: (m, True, frozenset(), None)}, True,
                      counts)
    assert names == {} and counts == {"recut_row_only": 1}
    rows = [DW._body_row(["OBJECT", "0", "0", "0", "0"], _pm(b, r), 3) for b in (b0, b1)]
    a, c = (q.split() for q in rows)
    assert a[:4] == c[:4] and a[5] == c[5] and abs(float(c[4]) - float(a[4]) - 0.3) < 1e-4


def test_t13_a_group_across_a_tile_edge_has_one_point_per_tile():
    edge = 21.0 + 1e-9
    la_s = (edge - 4e-5 - LA0) * ML        # parts just south / north of 21.0
    la_n = (edge + 4e-5 - LA0) * ML
    parts = {"u1": [_part(1, 0, la_s), _part(2, 0, la_n)]}
    pts = _elect(parts)
    assert sorted(k[1] for k in pts) == [(20, -87), (21, -87)]
    for (_r, (ti, tj)), (la, lo) in pts.items():
        assert math.floor(la) == ti and math.floor(lo) == tj


def test_t14_an_excluded_point_falls_to_the_next_candidate():
    parts = {"u1": [_part(1, 0, 0, area=1000.0), _part(2, 40, 0, area=1.0)]}
    (key, pt), = _elect(parts).items()
    box = ("higher pack", (pt[1] - 1e-4, pt[0] - 1e-4, pt[1] + 1e-4, pt[0] + 1e-4))
    (key2, pt2), = _elect(parts, [box]).items()
    assert key2 == key and pt2 != pt
    w, s, e, n = box[1]
    assert not (w <= pt2[1] <= e and s <= pt2[0] <= n)



def test_the_point_never_sits_on_a_riser():
    """#2385 (LDSP 43.53568, 16.29906): a true foot at the top of a riser
    -- the ground falls 6 m within a metre of it -- loses to a true foot on
    flat ground, though it stands nearer the group's centroid; a group
    whose only true foot stands at a riser keeps it."""
    edge = 2.0                                   # the riser runs along x = 2 m

    def stepped(la, lo):
        return ZERO - (6.0 if (lo - LO0) * MO > edge else 0.0)

    def one_foot(pid, x, area):
        la, lo = _xy(x, 0)
        return Part(pid, pid, la, lo, 0.0, area, (la, lo, la, lo), feet=((la, lo, 0.0),))

    rim, flat = one_foot(1, 1.6, 1000.0), one_foot(2, -20.0, 1.0)
    parts = {"u1": [rim, flat]}
    (_k, pt), = GA.elect(_plan(parts), _groups(parts), _zeros(parts), stepped, (),
                         **LAW).items()
    assert pt == (flat.lat, flat.lon)
    only = {"u1": [rim]}
    (_k, pt), = GA.elect(_plan(only), _groups(only), _zeros(only), stepped, (),
                         **LAW).items()
    assert pt == (rim.lat, rim.lon)

def _pm(b, rec):
    return PM.Body(body_id="b0", body_class=b.body_class, components=b.components,
                   anchor=PM.Anchor(b.anchor.lon, b.anchor.lat, rec.heading),
                   anchor_reason="", new_resource=b.new_resource,
                   surface_z=b.anchor.surface_z, y_zero=b.anchor.y_zero,
                   lift_m=b.lift_m, msl_z=b.msl_z, row_agl=b.row_agl())


def test_t15_a_body_whose_dump_row_was_on_ground_is_written_agl():
    m = _member()
    parts = {"u1": [_part(1, 0, 0)]}
    r = GA.reanchor(_record(0.0, LA0, LO0, *_xy(3, 3), m), m, _elect(parts),
                    lambda b: ROOT, _surface)
    b = r.bodies[0]
    row = DW._body_row(["OBJECT", "0", "0", "0", "0"], _pm(b, r), 7).split()
    assert row[0] == PM.KIND_AGL and row[1] == "7"
    assert abs(float(row[4]) - b.row_agl()) < 1e-4
    guest = DW._guest_row(_pm(b, r), 7).split()
    assert guest[0] == PM.KIND_AGL and abs(float(guest[4]) - b.row_agl()) < 1e-4
    rt = PM.Body.from_dict(_pm(b, r).to_dict())
    assert rt.row_agl == _pm(b, r).row_agl
    np.testing.assert_allclose(_surface(b.anchor.lat, b.anchor.lon), b.anchor.surface_z)


def test_a_held_carrier_moved_to_the_point_stays_held_under_its_new_name():
    """A file the Q5 guard (or the water hold) keeps by NAME is renamed when
    the point moves it: the hold follows it, or its riders -- naming the
    written file in ``merged_into`` -- would take the group zero it was
    held off (PHLI's avis group, +0.53 m)."""
    m = _member()
    parts = {"u1": [_part(1, 0, 0)]}
    r = _record(0.0, LA0, LO0, *_xy(3, 3), m)
    r2 = GA.reanchor(r, m, _elect(parts), lambda b: ROOT, _surface)
    held, other = {r.bodies[0].new_resource}, {"objects/else.obj"}
    GA.carry_names(r, r2, m, (held, other))
    new = PF.named_body(m, r2.bodies[0]).new_resource
    assert new != r.bodies[0].new_resource and new in held and new not in other
    GA.carry_names(r, r, m, (held,))          # nothing moved: nothing added
    assert len(held) == 2
