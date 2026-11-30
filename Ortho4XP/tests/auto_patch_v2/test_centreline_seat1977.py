"""Owner RULINGS 2026-11-10i (#1977 item 2): an origin-built ``OBJECT_MSL``
set whose origin stands on a runway's extended centreline beyond its end,
heading along it, is seated with its origin (the light plane) at the
solved runway-end elevation, not draped at its origin.  Synthetic packs
in ``tmp_path``; no airport, no corpus."""
from __future__ import annotations

import math
import types

from auto_patch_v2.airport import centreline_seat as CS
from auto_patch_v2.airport import gantry_seat as GS
from auto_patch_v2.airport import placement_write as PW
from auto_patch_v2.airport.ground_frame_riders import Law

END_Z = 271.85          # the design surface at the runway end
VALLEY_Z = 260.48       # ... and in the valley under the approach lights
#: one runway end on an axis bearing 47° outward, 45.72 m wide
LAT0, LON0 = 38.0, -81.0
_ML, _MO = 111_000.0, 111_000.0 * math.cos(math.radians(LAT0))


def _at(s, t=0.0, bearing=47.0):
    """``(lat, lon)`` ``s`` m beyond the end along the outward axis, ``t``
    m to its right."""
    b = math.radians(bearing)
    e = s * math.sin(b) + t * math.cos(b)
    n = s * math.cos(b) - t * math.sin(b)
    return LAT0 + n / _ML, LON0 + e / _MO


FAR = _at(-2500.0)
END = {"runway": "05/23", "end": "23", "lat": LAT0, "lon": LON0,
       "far_lat": FAR[0], "far_lon": FAR[1], "half_width_m": 22.86}


def _obj(tmp_path, name, y0, y1):
    vt = [(0, y0, 0), (5, y0, 0), (0, y1, 5), (5, y1, 5)]
    body = ["I", "800", "OBJ", "POINT_COUNTS 4 0 0 6"]
    body += [f"VT {x} {y} {z} 0 1 0 0 0" for x, y, z in vt]
    body += [f"IDX {i}" for i in (0, 1, 2, 1, 3, 2)] + ["TRIS 0 6"]
    (tmp_path / "objects").mkdir(exist_ok=True)
    (tmp_path / "objects" / name).write_text("\n".join(body) + "\n", encoding="utf-8",
                                             newline="\n")
    return "objects/" + name


def _row(path, lat, lon, heading=46.99):
    return types.SimpleNamespace(def_path=path, lat=lat, lon=lon, heading_deg=heading,
                                 kind="OBJECT_MSL", elevation=271.0)


def _surface(la, lo):
    return END_Z if (la, lo) == (LAT0, LON0) else VALLEY_Z


def _rows(dump, tmp_path, ends=(END,), reach=900.0):
    plan = types.SimpleNamespace(units=(), contacts=(), flat=None, authored_seats=())
    ss = types.SimpleNamespace(unit_seats=())
    return PW.dump_rows(dump, plan, ss, (), _surface, str(tmp_path), tol_m=0.02,
                        runway_ends=ends, approach_reach_m=reach,
                        approach_heading_deg=5.0)


def _lights(tmp_path, lat, lon, heading=46.99):
    pier = _obj(tmp_path, "pier.obj", -93.3, 0.5)       # piers into the valley
    bar = _obj(tmp_path, "bar.obj", -2.7, 0.4)
    return types.SimpleNamespace(placements=[_row(pier, lat, lon, heading),
                                             _row(bar, lat, lon, heading)])


def test_an_approach_light_set_is_seated_at_the_runway_end(tmp_path):
    """KCRW 23: the set 21 m past the end, its piers 93 m below its origin.
    Draped it sat at the valley's 260.48; its origin now stands at the
    runway end's solved elevation, both rows at one elevation."""
    dump = _lights(tmp_path, *_at(20.9, 0.4))
    conv, msl, _r, counts = _rows(dump, tmp_path)
    assert not conv
    assert sorted(m.index for m in msl) == [0, 1]
    assert {m.why for m in msl} == {CS.CENTRELINE_END}
    assert all(abs(m.elevation - END_Z) < 1e-9 for m in msl)
    assert counts["centreline_end_sets"] == 1 and counts["centreline_end_seated"] == 2


def test_the_reciprocal_heading_reads_along_the_axis(tmp_path):
    dump = _lights(tmp_path, *_at(300.0), heading=226.99)
    _c, msl, _r, _n = _rows(dump, tmp_path)
    assert len(msl) == 2


def test_off_the_centreline_or_across_it_or_short_of_the_end_it_drapes(tmp_path):
    """Each witness alone withholds the seat: the origin off the axis by
    more than the half width, a heading across it, on the runway side of
    the end, or past the approach reach — the set keeps Q54's conversion."""
    for where, heading in ((_at(50.0, 30.0), 46.99), (_at(50.0), 90.0),
                           (_at(-50.0), 46.99), (_at(950.0), 46.99)):
        dump = _lights(tmp_path, *where, heading=heading)
        conv, msl, _r, _n = _rows(dump, tmp_path)
        assert not [m for m in msl if m.why == CS.CENTRELINE_END], (where, heading)
        assert len(conv) == 2


def test_a_set_standing_on_its_origin_is_msl_feet_s(tmp_path):
    """A set NOT built around its origin is read by its feet (owner answer
    48), never by this rule."""
    mast = _obj(tmp_path, "mast.obj", 0.0, 8.0)
    lat, lon = _at(60.0)
    dump = types.SimpleNamespace(placements=[_row(mast, lat, lon)])
    conv, msl, _r, counts = _rows(dump, tmp_path)
    assert not msl and len(conv) == 1             # its feet ARE the drape
    assert counts["msl_feet_left_to_the_drape"] == 1
    assert counts["centreline_end_seated"] == 0


def test_no_runway_ends_or_no_reach_disarms(tmp_path):
    dump = _lights(tmp_path, *_at(20.9))
    for ends, reach in (((), 900.0), ((END,), 0.0)):
        conv, msl, _r, _n = _rows(dump, tmp_path, ends=ends, reach=reach)
        assert not msl and len(conv) == 2


def test_runway_ends_ll_names_both_ends_with_the_axis():
    e = lambda n, ll: types.SimpleNamespace(name=n, ll=ll)  # noqa: E731
    rw = types.SimpleNamespace(id="05/23", width_m=45.72,
                               ends=(e("05", (38.0, -81.0)), e("23", (38.01, -80.99))))
    a, b = CS.runway_ends_ll(types.SimpleNamespace(runways=(rw,)))
    assert (a["end"], a["far_lat"], b["end"], b["far_lat"]) == ("05", 38.01, "23", 38.0)
    assert a["half_width_m"] == b["half_width_m"] == 22.86


def test_the_mesh_sampler_reaches_the_runway_ends():
    """KCRW: the plan's members end 200 m short of RWY 23's end, so the
    sampler built on their box answered no surface there."""
    b = (-81.6033, 38.3622, -81.5862, 38.3802)
    ends = [{"lat": 38.38229593, "lon": -81.58427953}, {"lat": 38.36972031,
                                                       "lon": -81.6014823}]
    assert CS.bounds_with_ends(b, ends) == (-81.6033, 38.3622, -81.58427953, 38.38229593)
    assert CS.bounds_with_ends(b, ()) == b
    assert CS.bounds_with_ends((0.0, 0.0, 0.0, 0.0), ends[:1]) == (
        -81.58427953, 38.38229593, -81.58427953, 38.38229593)


# ── RULINGS 2026-11-30c (#2243): the sunk gantry's top beams ──

_LAW = Law(10.0, 0.05, 0.3)


def _slab(x0, x1, z0, z1, y):
    return [(x0, y, z0), (x1, y, z0), (x0, y, z1), (x1, y, z1)]


def _structure(tmp_path, name, *slabs):
    vt = [v for s in slabs for v in s]
    idx = [4 * k + j for k in range(len(slabs)) for j in (0, 1, 2, 1, 3, 2)]
    body = ["I", "800", "OBJ", f"POINT_COUNTS {len(vt)} 0 0 {len(idx)}"]
    body += [f"VT {x} {y} {z} 0 1 0 0 0" for x, y, z in vt]
    body += [f"IDX {i}" for i in idx] + [f"TRIS 0 {len(idx)}"]
    (tmp_path / "objects").mkdir(exist_ok=True)
    (tmp_path / "objects" / name).write_text("\n".join(body) + "\n", encoding="utf-8",
                                             newline="\n")
    return "objects/" + name


def _gantry(tmp_path):
    """Model x is the long axis: a deck spine at y 90, two crossbars at y
    94, a strobe plate at 101.66 that carries no row."""
    return _structure(tmp_path, "gantry.obj", _slab(0, 240, -1, 1, 90.0),
                      _slab(20, 22, -20, 20, 94.0), _slab(200, 202, -20, 20, 94.0),
                      _slab(120, 121, 0, 1, 101.66))


def _pack(path, *, start=100.0, bearing=47.0, heading=137.0, lift=-80.0):
    """The frame (its x axis along ``heading`` + 90) and its lights: 5C at
    the deck, 1C on the crossbars, 4 m up, authored at zero -14."""
    import math as m
    lat, lon = _at(start, 0.0, bearing)
    h = m.radians(heading)

    def at(x, z):
        e, n = x * m.cos(h) - z * m.sin(h), -x * m.sin(h) - z * m.cos(h)
        return lat + n / _ML, lon + e / _MO
    frame = types.SimpleNamespace(def_path=path, lat=lat, lon=lon, heading_deg=heading,
                                  kind="OBJECT_AGL", elevation=lift)

    def light(x, z, e):
        la, lo = at(x, z)
        return types.SimpleNamespace(def_path="lib/lights/l.obj", lat=la, lon=lo,
                                     heading_deg=0.0, kind="OBJECT_MSL", elevation=e)
    return types.SimpleNamespace(placements=[
        frame, light(21, 10, 80.0), light(201, -10, 80.0), light(60, 0, 76.0)])


def _ground(la, lo):
    return END_Z if (la, lo) == (LAT0, LON0) else 67.0


def _gseats(dump, tmp_path, ends=(END,)):
    return GS.gantry_seats(dump, _ground, str(tmp_path), ends, reach_m=900.0,
                           heading_tol_deg=5.0, contact_m=1.0, law=_LAW)


def test_a_sunk_gantry_s_top_beams_stand_at_the_runway_end(tmp_path):
    """Top beams (y 94) at the end, deck 4 m under, every light moved by
    one amount; the row's own cut is dropped for the seat."""
    # the model's x axis at heading h bears h + 90: 47 + 180 -> out from the end
    dump = _pack(_gantry(tmp_path), heading=-43.0)
    seats = _gseats(dump, tmp_path)
    assert [(m.index, m.why) for m in seats] == [(0, CS.CENTRELINE_END)]
    assert abs(seats[0].elevation + 94.0 - END_Z) < 1e-6
    plan = types.SimpleNamespace(units=(), contacts=(), flat=None, authored_seats=())
    conv, msl, _r, counts = PW.dump_rows(
        dump, plan, types.SimpleNamespace(unit_seats=()), (), _ground, str(tmp_path),
        tol_m=0.02, elevated_m=1.0, ground_rider_law=_LAW, gantry=seats)
    z = {m.index: m.elevation for m in msl}
    assert not conv and counts["centreline_gantry_rows_seated"] == 1
    for i in (1, 2, 3):
        assert abs((z[i] - z[0]) - (dump.placements[i].elevation + 14.0)) < 1e-6
    assert abs(z[1] - END_Z) < 1e-6 and abs(z[3] - (END_Z - 4.0)) < 1e-6


def test_the_plan_axis_is_the_witness_not_the_row_heading(tmp_path):
    """Off the centreline, across it, or standing over the runway end: no
    seat -- though the ROW's heading runs along the runway in the second."""
    path = _gantry(tmp_path)
    for kw in ({"bearing": 80.0, "heading": -43.0}, {"heading": 47.0},
               {"start": -60.0, "heading": -43.0}):
        assert _gseats(_pack(path, **kw), tmp_path) == (), kw


def test_a_row_not_sunk_a_building_and_a_bare_frame_are_left(tmp_path):
    path = _gantry(tmp_path)
    assert _gseats(_pack(path, heading=-43.0, lift=8.0), tmp_path) == ()
    roof = _structure(tmp_path, "hall.obj", _slab(0, 240, -20, 20, 94.0),
                      _slab(0, 240, -20, 20, 0.0))
    assert _gseats(_pack(roof, heading=-43.0), tmp_path) == ()
    dump = _pack(path, heading=-43.0)
    dump.placements = dump.placements[:1]           # it carries no row
    assert _gseats(dump, tmp_path) == ()
    assert _gseats(_pack(path, heading=-43.0), tmp_path, ends=()) == ()


# ── RULINGS 2026-11-30f (#2243): its lights stand on its posts ──

def _post(x, z, top, half=0.2):
    """Two crossing vertical panels from the beams (y 94) to ``top``, welded
    (a solid square post's plan box)."""
    return [(x - half, 94.0, z), (x + half, 94.0, z), (x - half, top, z), (x + half, top, z)], \
        [(x, 94.0, z - half), (x - half, top, z), (x, top, z + half), (x - half, 94.0, z)]


def _post_seats(tmp_path, monkeypatch, posts, leg=-9.0, gantry=None):
    """``z`` of every row of the gantry with posts at its 1C lights; the
    lights' file (a lamp 1 m over a leg to ``leg``) is in the install's
    library, the pack carrying no file of that name."""
    from auto_patch_v2.airport import buried_sink as BS
    path = _structure(tmp_path, "gantry.obj", _slab(0, 240, -1, 1, 90.0),
                      _slab(20, 22, -20, 20, 94.0), _slab(200, 202, -20, 20, 94.0),
                      *(s for x, z, top in posts for s in _post(x, z, top)))
    lib = tmp_path / "library"
    lib.mkdir()
    _structure(lib, "l.obj", [(0, leg, 0), (0.1, leg, 0), (0, 1.1, 0.1), (0.1, 1.1, 0.1)])
    asked = []
    monkeypatch.setattr(BS, "_library_index", lambda root: asked.append(root) or {
        "lib/lights/l.obj": str(lib / "objects" / "l.obj")})
    dump = _pack(path, heading=-43.0)
    seats = _gseats(dump, tmp_path) if gantry is None else gantry
    plan = types.SimpleNamespace(units=(), contacts=(), flat=None, authored_seats=(),
                                 pack_root="installed")
    _c, msl, _r, _n = PW.dump_rows(
        dump, plan, types.SimpleNamespace(unit_seats=()), (), _ground, str(tmp_path),
        tol_m=0.02, elevated_m=1.0, ground_rider_law=_LAW, gantry=seats)
    assert set(asked) <= {"installed"}          # never a pack copy's own (empty) library
    return {m.index: m.elevation for m in msl}


_AT_LIGHTS = [(21.0, 10.0), (201.0, -10.0)]


def test_lights_with_legs_stand_on_the_gantry_s_posts(tmp_path, monkeypatch):
    """One lift for every rider, the 5C at no post included; the structure
    stays."""
    z = _post_seats(tmp_path, monkeypatch, [(x, zz, 101.66) for x, zz in _AT_LIGHTS])
    assert abs(z[0] + 94.0 - END_Z) < 1e-6
    assert abs(z[1] - END_Z - 7.66) < 1e-3 and abs(z[2] - END_Z - 7.66) < 1e-3
    assert abs(z[3] - (END_Z - 4.0) - 7.66) < 1e-3


def _unlifted(z):
    return abs(z[1] - END_Z) < 1e-6 and abs(z[2] - END_Z) < 1e-6


def test_no_post_at_a_light_lifts_none(tmp_path, monkeypatch):
    assert _unlifted(_post_seats(tmp_path, monkeypatch, [(21.0, -15.0, 101.66)]))


def test_a_light_without_a_leg_stays_on_the_beam(tmp_path, monkeypatch):
    assert _unlifted(_post_seats(tmp_path, monkeypatch, leg=-0.1,
                                 posts=[(x, zz, 101.66) for x, zz in _AT_LIGHTS]))


def test_posts_that_disagree_lift_none(tmp_path, monkeypatch, capsys):
    (x0, z0), (x1, z1) = _AT_LIGHTS
    assert _unlifted(_post_seats(tmp_path, monkeypatch,
                                 [(x0, z0, 101.66), (x1, z1, 99.0)]))
    assert "disagree" in capsys.readouterr().out


def test_a_frame_that_is_no_seated_gantry_lifts_none(tmp_path, monkeypatch):
    z = _post_seats(tmp_path, monkeypatch, [(x, zz, 101.66) for x, zz in _AT_LIGHTS],
                    gantry=())
    assert all(abs(z[i] - (67.0 - 80.0 + 94.0)) < 1e-6 for i in (1, 2))


def test_the_seated_row_leaves_the_split_set():
    from auto_patch_v2.airport.placement_record import SplitSet
    sp = types.SimpleNamespace(index=3)
    ss = SplitSet((sp,), (types.SimpleNamespace(index=4),), {}, whole=(sp,))
    out = GS.without_rows(ss, frozenset({3}))
    assert not out.splits and not out.whole and len(out.kept) == 1
    assert GS.without_rows(ss, frozenset()) is ss
