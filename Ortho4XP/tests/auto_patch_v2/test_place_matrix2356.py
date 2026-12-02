"""One placement law (#2356; wall-cut spec cause E, row 25): X-Plane's metre
scale is applied where a placement's anchor is, once, and a write-back lands
on the point it was read from."""
import math
import pathlib
import re

import numpy as np
import pytest
from auto_patch_v2.airport import obj8
from auto_patch_v2.airport.deck_obj8 import DeckFrame
from auto_patch_v2.airport.placement_cut import authored_latlon
from auto_patch_v2.airport.placement_file import authored_offset
from auto_patch_v2.airport.terrain_cut import projector
from auto_patch_v2.geom import place_matrix as P
from auto_patch_v2.model.frame import Frame

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "auto_patch_v2"
FRAMES = [(46.916, -114.09), (-41.33, 174.8), (64.0, -22.6), (25.25, 55.36)]


def _deg(lat):
    return P.XPLANE_EARTH_R * math.pi / 180.0 * math.cos(math.radians(lat))


@pytest.mark.parametrize("ll", FRAMES)
@pytest.mark.parametrize("hdg", [0.0, 37.0, 211.5])
def test_a_frame_point_is_where_xplane_draws_it_and_comes_home(ll, hdg):
    f = Frame("T", ll, 11)
    _xy, to_ll = f.transformers()
    at = f.placer()(ll[1], ll[0])
    x, z = 611.0, -333.0
    e, n = obj8._to_frame(at, hdg, x, z)
    lat, lon = to_ll(e, n)
    h = math.radians(hdg)
    east, north = x * math.cos(h) - z * math.sin(h), -(x * math.sin(h) + z * math.cos(h))
    # the sphere, by hand; 0.15 m is its curvature over 0.7 km
    assert (lon - ll[1]) * _deg(ll[0]) == pytest.approx(east, abs=0.15)
    assert (lat - ll[0]) * _deg(0.0) == pytest.approx(north, abs=0.15)
    assert P.unplace(at, hdg, e, n) == pytest.approx((x, z), abs=1e-9)


@pytest.mark.parametrize("ll", FRAMES)
def test_every_spelling_is_one_map(ll):
    at = Frame("T", ll, 11).placer()(ll[1] + 0.004, ll[0] - 0.003)
    assert at.scale != (1.0, 1.0)
    a, b, d, e, xo, yo = obj8.placement_affine(at, 37.0)
    x, z = 250.0, -90.0
    got = (a * x + b * z + xo, d * x + e * z + yo)
    assert got == pytest.approx(obj8._to_frame(at, 37.0, x, z), abs=1e-9)
    many = P.place(at, 37.0, np.array([x]), np.array([z]))
    assert got == pytest.approx([float(q[0]) for q in many], abs=1e-9)


@pytest.mark.parametrize("ll", FRAMES)
@pytest.mark.parametrize("hdg", [0.0, 123.0])
def test_a_write_back_round_trips_to_the_same_degrees(ll, hdg):
    lat, lon = ll
    la, lo = lat + 0.0071, lon - 0.0093
    ox, oy, oz = authored_offset(la, lo, 3.0, lat, lon, hdg)
    assert oy == 3.0
    assert authored_latlon(ox, oz, lat, lon, hdg) == pytest.approx((la, lo), abs=1e-12)
    # a split body re-anchored at (la, lo) is drawn where the row drew it
    vx, vz = ox + 12.0, oz - 7.0
    whole = authored_latlon(vx, vz, lat, lon, hdg)
    body = authored_latlon(vx - ox, vz - oz, la, lo, hdg)
    assert body[0] == pytest.approx(whole[0], abs=1e-11)
    assert (body[1] - whole[1]) * _deg(lat) == pytest.approx(0.0, abs=0.005)
    f = DeckFrame(lon, lat, hdg)
    assert f.to_lonlat(*f.to_local(lo, la)) == pytest.approx((lo, la), abs=1e-12)
    assert f.to_local(lo, la) == pytest.approx((ox, oz), abs=1e-9)


def test_the_frame_and_the_degree_spellings_agree():
    lat, lon = 46.916, -114.09
    f = Frame("T", (lat, lon), 11)
    at = P.PlacedXY(f.transformers()[0](lon, lat), P.xplane_metre_scale(lat))
    la, lo = authored_latlon(122.0, -60.0, lat, lon, 30.0)
    assert obj8._to_frame(at, 30.0, 122.0, -60.0) == pytest.approx(
        f.transformers()[0](lo, la), abs=0.002)
    to_xy, _ll = projector(lat, lon)
    assert tuple(map(float, to_xy(lo, la))) == pytest.approx(
        P.place(P.OBJECT_METRES, 30.0, 122.0, -60.0), abs=0.002)


@pytest.mark.parametrize("ll", FRAMES)
@pytest.mark.parametrize("hdg", [0.0, 123.0])
def test_an_anchor_off_the_origin_has_its_own_north(ll, hdg):
    f = Frame("T", ll, 11)
    to_xy, to_ll = f.transformers()
    la, lo = to_ll(3400.0, -2100.0)
    at = f.placer()(lo, la)
    x, z = 900.0, -450.0
    want = np.array(to_xy(*P.authored_ll(la, lo, hdg, x, z)[::-1]))
    # (the degrees are the anchor's own over the whole object: its curvature)
    curve = (x * x + z * z) * math.tan(math.radians(abs(ll[0]))) / P.XPLANE_EARTH_R
    assert math.dist(P.place(at, hdg, x, z), want) < 0.02 + curve
    flat = P.PlacedXY(at, at.scale)             # (the frame's north: what it was)
    assert math.dist(P.place(flat, hdg, x, z), want) > 0.2
    assert P.unplace(at, hdg, *P.place(at, hdg, x, z)) == pytest.approx((x, z), abs=1e-9)


def test_an_anchor_keeps_its_scale_and_a_bare_one_can_be_refused(monkeypatch):
    import copy
    import pickle
    at = P.PlacedXY((1.0, 2.0), (1.002, 0.998), 0.0007)
    for q in (pickle.loads(pickle.dumps(at)), copy.deepcopy(at), P.as_placed(at)):
        assert q == (1.0, 2.0) and q.scale == at.scale and q.turn == at.turn
    monkeypatch.setattr(P, "_STRICT", True)
    with pytest.raises(TypeError):
        P.place((1.0, 2.0), 0.0, 0.0, 0.0)
    P.place(P.OBJECT_METRES, 0.0, 0.0, 0.0)


#: the modules that may name the scale: the law, and the local frames whose
#: anchor or projector it builds
_MAY_SCALE = {"geom/place_matrix.py", "model/frame.py", "airport/terrain_cut.py",
              "airport/part_readings.py"}
#: headings turned outside the law: unit directions and vectors, no placement
_MAY_TURN = {"geom/place_matrix.py", "airport/facade.py", "airport/deck_chain.py",
             "airport/pack_optimise/roof.py", "airport/pack_optimise/swap.py",
             "model/helipad.py"}


def test_no_reader_scales_or_turns_a_placement_by_itself():
    scale, turn = set(), set()
    for p in SRC.rglob("*.py"):
        s = p.read_text(encoding="utf-8")
        rel = p.relative_to(SRC).as_posix()
        if re.search(r"\b(xplane_metre_scale|scale_of|turn_of)\b", s):
            scale.add(rel)
        if re.search(r"radians\([^\n]*heading|radians\([^\n]*hdg", s):
            turn.add(rel)
    assert scale == _MAY_SCALE
    assert turn == _MAY_TURN


# -- T1 (SPEC-L0c section 8): two anchors 400 m apart, plates touching in
# X-Plane's metres, read touching in the contacts and the unit frame -------

def _slab(z0: float, z1: float):
    """A 40 m wide, 2 m tall slab authored from ``z0`` to ``z1`` (z south)."""
    from auto_patch_v2.airport import obj8 as _o
    lo, hi = min(z0, z1), max(z0, z1)
    v = np.array([[0, 0, lo], [40, 0, lo], [40, 0, hi], [0, 0, hi],
                  [0, 2, lo], [40, 2, lo], [40, 2, hi], [0, 2, hi]], dtype=float)
    t = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                  [2, 3, 7], [2, 7, 6], [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7]])
    return _o.ObjGeometry("slab.obj", v, t, np.ones(len(t), dtype=int),
                          np.zeros((0, 3), dtype=int))


def _two_plates(scaled: bool):
    """Plate A runs 200 m north of its anchor, plate B 200 m south of its own;
    the anchors stand 400 object metres apart north-south at latitude 22."""
    from auto_patch_v2.airport import obj8 as _o
    lat0, lon0 = 22.0, 55.0
    f = Frame("T", (lat0, lon0), 11)
    half = 200.0 / P.xplane_m_per_deg(lat0)[0]
    put = f.placer() if scaled else (lambda lo, la: P.PlacedXY(f.entry()(lo, la)))
    out = []
    for k, (lat, z0, z1) in enumerate(((lat0 - half, 0.0, -200.0), (lat0 + half, 0.0, 200.0))):
        g = _slab(z0, z1)
        o = _o.PlacedObject(f"dsf:obj{k}", "slab.obj", "slab.obj", put(lon0, lat), 0.0, 0.0,
                            "OBJECT", 10.0, None, None, None, None, None, None)
        out.append((o, g, list(enumerate(_o.solid_components(g)))))
    return out, (lat0 - half, lon0), (lat0 + half, lon0)


@pytest.mark.parametrize("scaled", [True, False])
def test_two_anchors_400_m_apart_touch_where_xplane_draws_them(scaled):
    from auto_patch_v2.airport import contact
    members, _a, _b = _two_plates(scaled)
    parts = contact.placed_parts(members)
    a = max(float(p.pts[:, 2].max()) for p in parts if p.member == 0)
    b = min(float(p.pts[:, 2].min()) for p in parts if p.member == 1)
    part = contact.partition(members, 0.05, 1.0, 10 ** 6, 0.0, 10 ** 5)
    if scaled:        # one law: the plates meet within a millimetre and are one structure
        assert abs(b - a) < 1e-3
        assert part.structures == 1 and part.contacts
    else:             # the old frame: the plates overlap 400 m x (1 - 0.995)
        assert a - b > 1.5


def test_two_anchors_touch_in_the_unit_frame():
    from auto_patch_v2.airport.cluster_profile import profile_job
    from types import SimpleNamespace as NS
    _m, a, b = _two_plates(True)
    plane = {"planes": [{"y": 0.0}]}
    unit = NS(anchor=a, members=[NS(base_profile=plane, origin=a, heading_deg=0.0, parts=()),
                                 NS(base_profile=plane, origin=b, heading_deg=0.0, parts=())])
    rows, _lower, placed, _law = profile_job(unit, [0, 1], None)
    assert placed
    (_p0, off0, _h0), (_p1, off1, _h1) = rows
    # A's plate ends 200 object metres north of A, B's starts 200 south of B
    assert off0[2] + 200.0 == pytest.approx(off1[2] - 200.0, abs=1e-3)
