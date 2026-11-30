"""#1903 (owner 2026-11-06T00:07Z): a trench object that carries its own floor
and ramps defines the cut — the ground inside its footprint is its own floor
per triangle (``airport/object_floor``), end to end, not an axis profile."""
from __future__ import annotations

import numpy as np
from auto_patch_v2.airport import obj8 as O
from auto_patch_v2.airport import object_floor as OF
from test_hanging_objects1298 import LAW, THICK, _box, _cover, _placed, _write


def _ramped_floor(tmp_path):
    """A floor plate at −4 m over z 10..70 and two ramps rising to the lips
    at z 0 and z 80 — no walls (the cover carries them)."""
    plate = _box(-9.5, 10.0, 19.0, 60.0, 0.2, y0=-4.0)
    ramps = [((-9.5, 0.0, 0.0), (9.5, 0.0, 0.0), (9.5, -3.8, 10.0)),
             ((-9.5, 0.0, 0.0), (9.5, -3.8, 10.0), (-9.5, -3.8, 10.0)),
             ((-9.5, -3.8, 70.0), (9.5, -3.8, 70.0), (9.5, 0.0, 80.0)),
             ((-9.5, -3.8, 70.0), (9.5, 0.0, 80.0), (-9.5, 0.0, 80.0))]
    return _write(tmp_path / "floor.obj", [plate, ramps])


def test_the_lowest_face_is_the_floor_and_the_edge_reads_its_plane():
    faces = np.array([[[0, 0, 5.0], [10, 0, 5.0], [0, 10, 5.0]],
                      [[0, 0, 2.0], [10, 0, 2.0], [0, 10, 2.0]]])
    z = OF.floor_z_at(faces, [2.0, 20.0, -0.5], [2.0, 20.0, 2.0], edge_m=1.0)
    assert z[0] == 2.0 and np.isnan(z[1]) and z[2] == 2.0


def test_a_floor_beside_its_cover_is_the_cut_end_to_end(tmp_path):
    cache = O.ResourceCache(THICK)
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2")]
    floors, notes = OF.read_object_floors(objs, cache, LAW, {})
    assert len(floors) == 1, notes
    f = floors[0]
    assert f.object_id == "dsf:obj2" and f.covers == ("dsf:obj1",)
    # the footprint runs lip to lip (80 m), not wall end to wall end
    xs = [p[0] for p in f.footprint.exterior.coords]
    ys = [p[1] for p in f.footprint.exterior.coords]
    assert max(ys) - min(ys) > 79.0 and max(xs) - min(xs) > 18.9
    # the plate at its seat, the ramp half way up, the lip at grade
    s = OF.floor_z_at(f.faces, [0.0, 0.0, 0.0], [-40.0, -5.0, -0.5])
    assert abs(s[0] - 96.0) < 0.21 and abs(s[1] - 98.1) < 0.2 and s[2] > 99.7


def test_a_floor_with_no_cover_is_not_a_tunnels(tmp_path):
    cache = O.ResourceCache(THICK)
    floors, notes = OF.read_object_floors([_placed(_ramped_floor(tmp_path), "dsf:obj2")],
                                          cache, LAW, {})
    assert floors == [] and any("no co-placed cover" in n for n in notes)


def test_the_floor_and_its_cover_are_seated_whole_at_their_read_zero(tmp_path):
    """Mouths seat at the floor, walls end on it: both rows are written
    OBJECT_MSL at the zero the cut was read from (no split re-seat)."""
    from auto_patch_v2.airport import terrain_shaped as TS
    cache = O.ResourceCache(THICK)
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2")]
    floors, _notes = OF.read_object_floors(objs, cache, LAW, {})
    recs = OF.seat_records(floors)
    assert {(r["id"], r["elevation"], r["seat"]) for r in recs} == {
        ("dsf:obj2", 100.0, TS.OBJECT_FLOOR_SEAT), ("dsf:obj1", 100.0, TS.OBJECT_FLOOR_SEAT)}
    assert TS.OBJECT_FLOOR_SEAT in TS._WHY


def test_a_bore_mouth_beside_a_floor_seats_at_that_floor(tmp_path):
    """EGLL 11 west mouth: a mapped bore ending 1.8 m off the floor takes the
    floor's height at the nearest footprint point, not the survey's road."""
    import types

    from auto_patch_v2.model.structures import Tunnel
    from auto_patch_v2.planar.object_floor_cells import floor_mouths, not_floors
    cache = O.ResourceCache(THICK)
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2")]
    floors, _notes = OF.read_object_floors(objs, cache, LAW, {})
    near = Tunnel("tunnel:-1@0", (-1,), ((0.0, 2.0), (0.0, 30.0)), 4.0, 100.0, 92.5, 30.0, 0.0,
                  ("tunnel_ramp",), "tunnel_wall", ())
    far = _dc_replace(near, id="tunnel:-2@0", axis=((0.0, 40.0), (0.0, 70.0)))
    out, notes = floor_mouths([near, far], floors, LAW)
    assert out[0].mouth_z > 99.7 and out[1].mouth_z == 92.5 and len(notes) == 1
    assert out[0].portal_floor and not out[1].portal_floor
    road = types.SimpleNamespace(objects=("dsf:obj2",))
    other = types.SimpleNamespace(objects=("dsf:obj9",))
    assert not_floors([road, other], floors) == [other]


def _dc_replace(obj, **kw):
    import dataclasses
    return dataclasses.replace(obj, **kw)


def _flat_ground(z):
    return lambda xs, ys: np.full(len(np.atleast_1d(xs)), float(z))


def test_an_at_grade_plate_under_a_shared_datum_is_pavement_not_a_floor(tmp_path):
    """kmcifloor (owner 2026-11-07, KMCI "this is flat ground ... No tunnel
    here"): a shared-datum pack hangs its ground plates metres under the
    datum, beside buildings whose walls hang there too — the ZERO is no
    witness.  The ground around the plate stands at the plate: no floor."""
    cache = O.ResourceCache(THICK)
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2")]
    floors, notes = OF.read_object_floors(objs, cache, LAW, {}, ground=_flat_ground(96.2))
    assert floors == [] and any("not a sunken floor" in n for n in notes), notes


def test_a_floor_sunk_under_the_ground_around_it_is_still_the_cut(tmp_path):
    """EGLL-like: the same floor with the ground at its covers' zero (4 m
    over its plate) is a trench floor."""
    cache = O.ResourceCache(THICK)
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2")]
    floors, notes = OF.read_object_floors(objs, cache, LAW, {}, ground=_flat_ground(100.0))
    assert [f.object_id for f in floors] == ["dsf:obj2"], notes


def test_the_authors_plates_are_the_ground_a_floor_is_sunk_under(tmp_path):
    """Owner 2026-11-07: "measuring against the ground the author was
    using".  The design ground (2.8 m over the plate) alone would read the
    floor as sunk; the author laid a ground plate around it at the floor's
    own height, so it is pavement."""
    cache = O.ResourceCache(THICK)
    plate = _write(tmp_path / "apron.obj", [_box(-40.0, -20.0, 80.0, 120.0, 0.2, y0=-4.0)])
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2"),
            _placed(plate, "dsf:obj3")]
    floors, notes = OF.read_object_floors(objs, cache, LAW, {}, ground=_flat_ground(99.0))
    assert floors == [], notes
    assert any("dsf:obj2" in n and "not a sunken floor" in n and "plates" in n
               for n in notes), notes


def test_a_ring_vertex_a_hair_off_a_sliver_face_reads_its_plane():
    """#1936 EGLL 11b: a ring vertex 0.3 m outside a long sliver face's long
    edge is within ``edge_m``; the reach was measured over the wrong edge
    (30 m here) and 81 ring vertices were left unpinned, the mesh standing
    up to 5 m over the floor between them."""
    faces = np.array([[[0.0, 0.0, 7.0], [100.0, 0.0, 7.0], [100.0, 1.0, 7.0]]])
    z = OF.floor_z_at(faces, [50.0, 50.0], [-0.3, -1.5], edge_m=1.0)
    assert abs(z[0] - 7.0) < 1e-9 and np.isnan(z[1])


def test_a_floors_frame_is_what_touches_it_not_every_co_placed_row(tmp_path):
    """#2319 (LEMD, owner 2026-11-28 "seat separate buildings
    individually"): a shared datum co-places a whole airport with a pit's
    floor; only the rows whose solids touch the floor are written at its
    zero -- a building 500 m off, on the same origin, keeps its own seat."""
    cache = O.ResourceCache(THICK)
    tower = _write(tmp_path / "tower.obj", [_box(-2.0, 30.0, 4.0, 4.0, 10.0, y0=-4.0)])
    far = _write(tmp_path / "far.obj", [_box(500.0, 30.0, 20.0, 20.0, 10.0)])
    objs = [_placed(_cover(tmp_path), "dsf:obj1"), _placed(_ramped_floor(tmp_path), "dsf:obj2"),
            _placed(tower, "dsf:obj3"), _placed(far, "dsf:obj4")]
    floors, notes = OF.read_object_floors(objs, cache, LAW, {})
    assert len(floors) == 1, notes
    assert {pid for pid, _r, _z in floors[0].seats} == {"dsf:obj1", "dsf:obj2", "dsf:obj3"}
