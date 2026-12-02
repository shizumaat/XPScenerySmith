"""THE EXTENSION'S PLAN ROWS (owner RULINGS 2026-09-12as (2)).

``pack_partition._parts_by_member`` builds its per-part foot count array
``nf`` POSITIONALLY over the parts it is handed, and used to index it by
``p.pid`` — the part's GLOBAL load-numbering id.  In the load pass the
two coincide; in ``extend_partition`` the ``fake`` Partition holds ONLY
the new parts, whose pids continue the numbering (OTHH: 2 parts with
pids 164,799 and 164,800), so the read was
``IndexError: index 164799 is out of bounds for axis 0 with size 2``
and the whole OTHH tile aborted.  This twin is that fake partition.
"""
from __future__ import annotations

import dataclasses as _dc
from pathlib import Path

import numpy as np

from auto_patch_v2.airport import contact as _contact
from auto_patch_v2.airport.pack_partition import _parts_by_member


def _part(pid: int, member: int, x: float, feet: np.ndarray) -> _contact.PlacedPart:
    pts = np.array([[x, 0.0, 0.0], [x + 1.0, 0.0, 0.0], [x, 3.0, 1.0]])
    return _contact.PlacedPart(
        pid=pid, member=member, comp=0, pts=pts,
        tris=np.array([[0, 1, 2]]), base_y=0.0, area_m2=1.5,
        centroid=(x + 0.5, 0.5),
        box_min=np.array([x, 0.0, 0.0]),
        box_max=np.array([x + 1.0, 3.0, 1.0]),
        feet=feet)


def _to_ll_batch(xs, ys):
    """A stand-in frame: metres straight through as degrees."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    return xs / 1000.0, ys / 1000.0


def test_the_extension_partition_rows_index_by_position_not_by_pid():
    # the OTHH shape: two NEW parts whose pids continue the load
    # numbering, each with feet, each its own member
    a = _part(164799, 512, 0.0, np.array([[0.0, 0.0, 1.25], [1.0, 0.0, 1.5]]))
    b = _part(164800, 513, 10.0, np.array([[10.0, 0.0, 2.0]]))
    fake = _contact.Partition((a, b), (), 0, 0, 0, 0, ())

    rows = _parts_by_member(fake, _to_ll_batch)

    assert sorted(rows) == [512, 513]
    ra, = rows[512]
    rb, = rows[513]
    assert ra.pid == 164799 and rb.pid == 164800
    # THE FEET land on the right row, in order, with their AUTHORED y
    assert [f[2] for f in ra.feet] == [1.25, 1.5]
    assert [f[2] for f in rb.feet] == [2.0]
    assert [round(f[0], 8) for f in ra.feet] == [0.0, 0.001]
    assert [round(f[0], 8) for f in rb.feet] == [0.01]


def test_the_load_order_is_unchanged_when_pid_equals_position():
    """The load pass hands parts whose pid IS their position: the
    positional read must give exactly what the pid read gave."""
    a = _part(0, 0, 0.0, np.array([[0.0, 0.0, 1.0]]))
    b = _part(1, 1, 10.0, np.array([[10.0, 0.0, 2.0], [11.0, 0.0, 2.5]]))
    rows = _parts_by_member(_contact.Partition((a, b), (), 0, 0, 0, 0, ()),
                            _to_ll_batch)
    assert [f[2] for f in rows[0][0].feet] == [1.0]
    assert [f[2] for f in rows[1][0].feet] == [2.0, 2.5]


def test_a_footless_extension_part_still_rows():
    a = _part(9001, 3, 0.0, np.zeros((0, 3)))
    rows = _parts_by_member(_contact.Partition((a,), (), 0, 0, 0, 0, ()),
                            _to_ll_batch)
    assert rows[3][0].feet == ()


# ── issue #362 (lane perfC362): the extension re-places a NEIGHBOUR for the
# contact passes alone, and only its components within reach ──────────────

from auto_patch_v2.airport import obj8 as _obj8                   # noqa: E402


def _boxes_geom(name: str, boxes) -> _obj8.ObjGeometry:
    """One OBJ of several disjoint axis boxes ``(x0, x1, z0, z1, y0, y1)``
    — one solid component each."""
    vs, ts = [], []
    for x0, x1, z0, z1, y0, y1 in boxes:
        k = len(vs)
        vs += [[x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1],
               [x0, y1, z0], [x1, y1, z0], [x1, y1, z1], [x0, y1, z1]]
        ts += [[k + a, k + b, k + c] for a, b, c in
               ((0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
                (2, 3, 7), (2, 7, 6), (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7))]
    tris = np.array(ts, dtype=int)
    return _obj8.ObjGeometry(name, np.array(vs, dtype=float), tris,
                             np.ones(len(tris), dtype=int), np.zeros((0, 3), dtype=int))


def _member_geom(oid: str, name: str, xy, heading: float, boxes):
    geom = _boxes_geom(name, boxes)
    o = _obj8.PlacedObject(oid, name, name, xy, heading, 0.0, "OBJECT", 100.0,
                           None, None, None, None, None, None)
    return (o, geom, list(enumerate(_obj8.solid_components(geom))))


def _world():
    # a "terminal": 40 components in a row, 4 m apart (most of them far
    # from the plate), and a second base member beside its first cells
    row = [(6.0 * i, 6.0 * i + 2.0, 0.0, 2.0, 0.0, 3.0 + 0.1 * i) for i in range(40)]
    base = [_member_geom("dsf:obj0", "terminal.obj", (0.0, 0.0), 0.0, row),
            _member_geom("dsf:obj1", "annex.obj", (0.0, -2.0), 0.0,
                         [(0.0, 2.0, 0.0, 2.0, 0.0, 2.5), (40.0, 41.0, 0.0, 1.0, 0.0, 9.0)])]
    # the added plates: one 2-3 cm off terminal cells 0-1 (no shared vertex:
    # the NARROW pass decides) with a slab floating 1.2 m over cell 0 (an
    # ABUTMENT, never an ε-contact), one touching nothing, one two-component
    # kerb 2 cm off cell 20
    new = [_member_geom("dsf:obj7", "plate.obj", (2.0, 0.0), 0.0,
                        [(0.02, 3.97, 0.0, 2.0, 0.0, 0.5),
                         (-1.5, -0.5, 0.2, 1.8, 4.2, 5.0)]),
           _member_geom("dsf:obj8", "plate.obj", (500.0, 500.0), 30.0,
                        [(0.0, 4.0, 0.0, 2.0, 0.0, 0.5)]),
           _member_geom("dsf:obj9", "kerb.obj", (122.0, 0.0), 0.0,
                        [(0.02, 3.0, 0.0, 2.0, 0.0, 0.4), (3.0, 3.5, 0.0, 2.0, 0.0, 0.4)])]
    return base, new


def _same_part(a: _contact.PlacedPart, b: _contact.PlacedPart) -> bool:
    return (a.pid == b.pid and a.member == b.member and a.comp == b.comp
            and a.line == b.line and a.scatter == b.scatter
            and a.base_y == b.base_y and a.area_m2 == b.area_m2
            and a.centroid == b.centroid
            and all(np.array_equal(getattr(a, k), getattr(b, k))
                    for k in ("pts", "tris", "box_min", "box_max", "tri_lo", "tri_hi", "feet"))
            and len(a.rings) == len(b.rings)
            and all(np.array_equal(x, y) for x, y in zip(a.rings, b.rings))
            and (a.solid_h == b.solid_h or (a.solid_h != a.solid_h and b.solid_h != b.solid_h)))


def test_the_extension_is_the_placing_of_the_added_members_after_the_base():
    """Stage 4: the extension reads no base part.  Its parts are the added
    members placed alone, numbered after the base reading (pids and member
    indices), the elevated screen applied as the partition applies it."""
    base, new = _world()
    n = len(_contact.placed_parts(base, 1.0, 4))
    got = _contact.extend(n, len(base), new, 1.0, 4, 2.0, (), 25.0, 8)
    alone = _contact.partition(new, 0.5, 1.0, 4, 2.0, (), 25.0, 8).parts
    assert len(got) == len(alone) > 0
    for a, b in zip(got, alone):
        assert a.pid == n + b.pid and a.member == len(base) + b.member
        assert _same_part(_dc.replace(a, pid=b.pid, member=b.member), b)


# ── issue #362: THE EXTENSION IS CACHED beside the partition ─────────────

def _ext_world(tmp_path, monkeypatch):
    """A load reading with two deferred plate placements, a partition cache
    file under its fingerprint, and a COUNTED stand-in for the compute."""
    from types import SimpleNamespace as NS
    from auto_patch_v2.airport import pack_partition as PP
    from auto_patch_v2.airport import partition_cache as PC
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.rebake import Member, Part, Unit
    root = tmp_path / "pack"
    (root / "Earth nav data").mkdir(parents=True)
    (root / "Earth nav data" / "apt.dat").write_text("I\n", encoding="utf-8", newline="")
    (root / "plate.obj").write_text("A\n800\nOBJ\n", encoding="utf-8", newline="")
    dump = tmp_path / "+25+051.dsf.0a0a0a0a.text"
    dump.write_text("OBJECT_DEF plate.obj\n", encoding="utf-8", newline="")
    air = NS(icao="OTHH", dsf_objects=(), frame=NS(crs="EPSG:32639", lat0=25.2, lon0=51.6),
             pack=NS(name="pack", apt_dat_path=str(root / "Earth nav data" / "apt.dat"),
                     borrowed_apt_dat_path="", borrowed_block_sha256=""))
    law = Law.for_airport("")

    def placement(oid, x):
        return NS(id=oid, path="plate.obj", resolved=str(root / "plate.obj"), xy=(x, 0.0),
                  heading_deg=0.0, agl_m=0.0, kind="OBJECT", anchor_z=3.5,
                  deck_kind=None, hard_deck=None)
    deferred = (((25.0, 51.0, 0.0), placement("dsf:obj1", 10.0)),
                ((25.1, 51.0, 0.0), placement("dsf:obj2", 90.0)),
                ((25.2, 51.0, 0.0), NS(**{**vars(placement("dsf:obj3", 50.0)),
                                          "path": "other.obj"})))
    geom = PP._LoadGeom(2, PP.MemberGeometries(
        [PP.MemberRecipe(placement("dsf:obj0", 0.0), (0, 1))]),
        (((24.0, 51.0, 0.0), "base.obj", "dsf:obj0"),), frozenset())
    base_m = Member("dsf:obj0", "base.obj", "base.obj", "base.obj", 0.0)
    part = PP.PackPartition("OTHH", "pack", str(root), (Unit("unit:0", (24.0, 51.0), 0.0, (base_m,)),),
                            (("plate.obj", "placed at 2 anchors"),),
                            {"multi_anchor": 1, "pairs_tested": 7, "pairs_unproved": 0},
                            ((0, 1),), (), {(0, 0): ("dsf:obj0", "base.obj")},
                            deferred=deferred, geom=geom)
    calls = []

    def compute(part_, geom_, add, airport, cache, law_):
        calls.append([o.id for _k, o in add])
        row = Part(2, 0, 25.0, 51.0, 0.0, 1.0, (25.0, 51.0, 25.0, 51.0), (), False, (), 2.0)
        return {"icao": part_.icao,
                "new_ref": tuple((k, o.path, o.id) for k, o in add),
                "members": tuple(Member(o.id, o.path, o.path, o.path, 0.0, parts=(row,))
                                 for _k, o in add),
                "readded": tuple(sorted({o.path for _k, o in add})),
                "counts": dict(part_.counts), "skipped": {}}
    monkeypatch.setattr(PP, "_extension", compute)
    monkeypatch.setattr(PC, "_TAKEN", {})
    monkeypatch.setattr(PC, "_FILED", {})
    return NS(PP=PP, PC=PC, air=air, law=law, part=part, calls=calls, root=root,
              dump=str(dump), mod=str(tmp_path / "mod"))


def _file_partition(w):
    fp = w.PC.fingerprint(w.air, w.law, dump_path=w.dump, radius_deg=0.05)
    path = w.PC.cache_path(w.air, w.mod, w.dump)
    assert w.PC.write(path, fp, "the load reading")
    return path, fp


def test_no_partition_cache_no_extension_cache(tmp_path, monkeypatch):
    w = _ext_world(tmp_path, monkeypatch)
    a = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    b = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert w.calls == [["dsf:obj1", "dsf:obj2"]] * 2 and a == b
    # fingerprinted but never read or written: still nothing to stand beside
    w.PC.fingerprint(w.air, w.law, dump_path=w.dump, radius_deg=0.05)
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 3
    assert not list(tmp_path.rglob("*.ext*"))


def test_the_extension_is_revived_and_every_changed_input_misses(tmp_path, monkeypatch):
    import dataclasses as dc
    w = _ext_world(tmp_path, monkeypatch)
    path, fp = _file_partition(w)
    first = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 1 and Path(path + w.PP._extcache.SUFFIX).is_file()
    again = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 1                      # HIT: nothing recomputed
    assert again == first and repr(again) == repr(first)
    assert first.counts["plate_readded"] == 1
    # stage 4: an added plate links nothing -- the load's contacts stand
    assert first.contacts == ((0, 1),) and first.deferred == () and first.geom is None
    # a fresh process that READS the partition (a HIT) finds the companion too
    monkeypatch.setattr(w.PC, "_TAKEN", {})
    monkeypatch.setattr(w.PC, "_FILED", {})
    fp2 = w.PC.fingerprint(w.air, w.law, dump_path=w.dump, radius_deg=0.05)
    assert fp2 == fp and w.PC.read(path, fp2) == "the load reading"
    assert w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True) == first
    assert len(w.calls) == 1
    # (1) a different PLATE SET brings different placements back
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj", "dsf:obj3"}, keep=True)
    assert w.calls[-1] == ["dsf:obj1", "dsf:obj2", "dsf:obj3"] and len(w.calls) == 2
    w.PP.extend_partition(w.part, w.air, None, w.law, {"dsf:obj2"}, keep=True)
    assert w.calls[-1] == ["dsf:obj2"] and len(w.calls) == 3
    # ONE slot per airport: the other plate set OVERWROTE it, so the first
    # set is now a MISS (recomputed, the same answer) — never a wrong HIT
    back = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 4 and back == first
    assert w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True) == first
    assert len(w.calls) == 4
    # (2) one re-added placement MOVED (the same ids and paths)
    d = list(w.part.deferred)
    d[0] = (d[0][0], type(d[0][1])(**{**vars(d[0][1]), "anchor_z": 3.6}))
    w.PP.extend_partition(dc.replace(w.part, deferred=tuple(d)), w.air, None, w.law,
                          {"plate.obj"}, keep=True)
    assert len(w.calls) == 5
    # (3) the LOAD READING in hand is not the one cached: one more base part
    moved = dc.replace(w.part, geom=dc.replace(w.part.geom, n_parts=3))
    w.PP.extend_partition(moved, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 6
    # (4) the PARTITION'S FINGERPRINT moved (a pack file grew): no file
    # under the new key -> no companion; filed -> its own companion, a MISS
    (w.root / "plate.obj").write_text("A\n800\nOBJ\n# v2\n", encoding="utf-8", newline="")
    fp3 = w.PC.fingerprint(w.air, w.law, dump_path=w.dump, radius_deg=0.05)
    assert fp3 != fp and w.PC.read(path, fp3) is None
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 7
    assert w.PC.write(path, fp3, "the load reading, re-read")
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 8                      # the old companion is refused
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 8                      # ... and the new one HITS
    # (5) changed partition CODE moves the fingerprint the same way
    monkeypatch.setattr(w.PC, "_CODE_DIGEST", "c" * 64)
    fp4 = w.PC.fingerprint(w.air, w.law, dump_path=w.dump, radius_deg=0.05)
    assert fp4 not in (fp, fp3)
    assert w.PC.write(path, fp4, "the load reading, new code")
    w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 9
    monkeypatch.setattr(w.PC, "_CODE_DIGEST", None)


def test_only_a_keeping_caller_writes_the_extension(tmp_path, monkeypatch):
    """A replay, a tool, or a ``write_cache=False`` pack stage that HIT the
    partition (issue #75: it writes nothing) may REVIVE an extension and
    never writes one: only ``rebake_plan.plan`` — the build — keeps."""
    import inspect
    from auto_patch_v2.airport import rebake_plan as RP
    w = _ext_world(tmp_path, monkeypatch)
    path, fp = _file_partition(w)
    # the dry stage's process: the partition was READ, nothing was written
    monkeypatch.setattr(w.PC, "_TAKEN", {})
    monkeypatch.setattr(w.PC, "_FILED", {})
    assert w.PC.read(path, w.PC.fingerprint(w.air, w.law, dump_path=w.dump,
                                             radius_deg=0.05)) == "the load reading"
    before = sorted(p.name for p in Path(path).parent.iterdir())
    a = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"})
    b = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"})
    assert len(w.calls) == 2 and a == b
    assert sorted(p.name for p in Path(path).parent.iterdir()) == before
    # the build keeps, and the non-keeping caller then revives it
    c = w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}, keep=True)
    assert len(w.calls) == 3 and Path(path + w.PP._extcache.SUFFIX).is_file()
    assert w.PP.extend_partition(w.part, w.air, None, w.law, {"plate.obj"}) == c == a
    assert len(w.calls) == 3
    sig = inspect.signature(w.PP.extend_partition).parameters["keep"]
    assert sig.default is False and sig.kind is sig.KEYWORD_ONLY
    assert "keep=keep_extension" in inspect.getsource(RP.plan)
    # ...and ``plan()`` keeps only when told to (lane rebake362: the object
    # step's ``rebake_screen.build_plan`` is the keeping caller; a default
    # ``plan()`` after a ``write_cache=False`` pack stage writes nothing)
    assert inspect.signature(RP.plan).parameters["keep_extension"].default is False


# ── issue #362: the narrow pass's row sums as columns, BIT FOR BIT ────────

def _point_tri_dist2_rows_reference(p, a, b, c):
    """``contact._point_tri_dist2_rows`` as it stood before #362 — every
    reduction a ``.sum(1)``.  Kept here as the twin's reference."""
    ab, ac, ap = b - a, c - a, p - a
    d1 = (ab * ap).sum(1); d2 = (ac * ap).sum(1)
    bp = p - b
    d3 = (ab * bp).sum(1); d4 = (ac * bp).sum(1)
    cp = p - c
    d5 = (ab * cp).sum(1); d6 = (ac * cp).sum(1)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    denom = va + vb + vc
    with np.errstate(divide="ignore", invalid="ignore"):
        v = np.where(denom != 0, vb / denom, 0.0)
        w = np.where(denom != 0, vc / denom, 0.0)
        s_ab = np.clip(np.where(d1 - d3 != 0, d1 / (d1 - d3), 0.0), 0.0, 1.0)
        s_ac = np.clip(np.where(d2 - d6 != 0, d2 / (d2 - d6), 0.0), 0.0, 1.0)
        den_bc = (d4 - d3) + (d5 - d6)
        s_bc = np.clip(np.where(den_bc != 0, (d4 - d3) / den_bc, 0.0), 0.0, 1.0)
    inside = (va >= 0) & (vb >= 0) & (vc >= 0)
    q = a + v[:, None] * ab + w[:, None] * ac
    q = np.where(inside[:, None], q, a + s_ab[:, None] * ab)
    on_ac = (~inside) & (d2 >= 0) & (d6 <= 0)
    q = np.where(on_ac[:, None], a + s_ac[:, None] * ac, q)
    on_bc = (~inside) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0) & (vc <= 0)
    q = np.where(on_bc[:, None], b + s_bc[:, None] * (c - b), q)
    d = ((p - q) ** 2).sum(1)
    dv = np.minimum(np.minimum(((p - a) ** 2).sum(1), ((p - b) ** 2).sum(1)),
                    ((p - c) ** 2).sum(1))
    return np.minimum(d, dv)


def test_sum3_is_numpys_row_sum_bit_for_bit():
    rng = np.random.default_rng(3622)
    for n in (1, 2, 7, 8, 9, 64, 1000, 50_000):
        m = rng.normal(size=(n, 3)) * 10.0 ** rng.integers(-12, 12, size=(n, 3))
        m[: n // 5] = -0.0                       # numpy's leading 0.0 shows here
        m[n // 5: n // 4, 1] = 0.0
        assert _contact._sum3(m).tobytes() == m.sum(1).tobytes(), n
        strided = np.asfortranarray(m)           # the layout must not matter
        assert _contact._sum3(strided).tobytes() == m.sum(1).tobytes(), n
    odd = np.array([[np.inf, -np.inf, 1.0], [np.nan, 1.0, 2.0], [1e308, 1e308, -1e308],
                    [1.0, 1e-17, -1.0], [-0.0, -0.0, -0.0], [0.0, -0.0, -0.0]])
    with np.errstate(all="ignore"):
        assert _contact._sum3(odd).tobytes() == odd.sum(1).tobytes()


def test_the_point_triangle_rows_are_unchanged_bit_for_bit():
    rng = np.random.default_rng(362)
    for n in (1, 5, 300, 20_000):
        a = rng.uniform(-500.0, 500.0, (n, 3))
        b = a + rng.normal(scale=3.0, size=(n, 3))
        c = a + rng.normal(scale=3.0, size=(n, 3))
        p = a + rng.normal(scale=2.0, size=(n, 3))
        k = max(1, n // 8)
        c[:k] = a[:k] + 2.0 * (b[:k] - a[:k])          # collinear: zero-area
        b[k:2 * k] = a[k:2 * k]                         # a degenerate edge
        p[2 * k:3 * k] = a[2 * k:3 * k]                 # the point ON a vertex
        p[3 * k:4 * k] = (a[3 * k:4 * k] + b[3 * k:4 * k] + c[3 * k:4 * k]) / 3.0
        a[4 * k:5 * k] = b[4 * k:5 * k] = c[4 * k:5 * k]   # a point triangle
        got = _contact._point_tri_dist2_rows(p, a, b, c)
        want = _point_tri_dist2_rows_reference(p, a, b, c)
        assert got.dtype == want.dtype == np.float64
        assert got.tobytes() == want.tobytes(), n


def test_the_extension_cache_says_off_miss_wrote_hit(tmp_path, monkeypatch):
    """issue #395: the companion says what it did, in the partition line's
    own style — log text only, taken by whoever holds the console."""
    w = _ext_world(tmp_path, monkeypatch)
    monkeypatch.setattr(w.PC, "_NOTES", [])
    ext = lambda **k: w.PP.extend_partition(w.part, w.air, None, w.law,
                                            {"plate.obj"}, **k)
    ext(keep=True)                               # no partition cache on file
    (off,) = w.PC.companion_notes()
    assert off.startswith("[extension] cache OFF (")
    path, _fp = _file_partition(w)
    kept = path + w.PP._extcache.SUFFIX
    ext()                                        # a non-keeping caller: MISS only
    assert w.PC.companion_notes() == (
        f"[extension] cache MISS {kept} (2 placement(s) coming back)",)
    ext(keep=True)
    assert w.PC.companion_notes() == (
        f"[extension] cache MISS {kept} (2 placement(s) coming back)",
        f"[extension] cache WROTE {kept}")
    ext()
    assert w.PC.companion_notes() == (
        f"[extension] cache HIT {kept} (2 placement(s) coming back)",)
    assert w.PC.companion_notes() == ()          # taken, never said twice
