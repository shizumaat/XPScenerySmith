"""THE DRAPE RESIDUAL AT EVERY PLACEMENT'S FEET (RULINGS 2026-09-09ac (3);
the PLACEMENT reading 2026-09-11e (3), spec §7/§9).

THE SEAT-RESULT MODE IS DELETED (owner RULINGS 2026-09-12s, spec §8):
this tool used to read an ``o4_v2_rebake_result_<ICAO>.json`` and price
v1's vertex rewrite at each foot.  The seat is a refuted mechanism and
its result files no longer exist, so the only mode is the live one — the
PLACEMENT plan.  The name is kept: the INDEX row, ``obj8_split_report``
and the twins all address it by it.

For every placement of a ``o4_v2_placement_<ICAO>.json`` — every split
body at ITS anchor, reading the file the split writer wrote; every
converted placement at its authored anchor — the residual is what the
terrain does between the anchor and each of the object's GROUND
components' lowest vertices:

    |dz| = surface(foot) - (surface(anchor) + y_foot)

The elevation comes from the built mesh (``--mesh``) or, for a dry run
with no tile built, from the emitted DESIGN SURFACE (``--graded``),
which is the terrain the drape will read.  Feet are read from the
AUTHORED pack (``.anchor_bak`` when one exists — restore-before-read).
Nothing is written to the pack.

    venv/bin/python tools/seat_feet_census.py --placement-plan PLAN.json \\
        {--mesh MESH | --graded ICAO.graded.json} [--pack ROOT] [--top 30]

Output: the |Δ| histogram (< 0.3 / 0.3-1 / 1-3 / > 3 m), the same by
CLASS, the worst N placements with lat/lon, and §13's elevated-body /
footless-carrier bars.  Promoted from the `v2lemdseats` lane's
``measure6.py`` on its third use.
"""
from __future__ import annotations

# The console is UTF-8 before anything prints (#171, #125): ONE derivation
# site, ``src/O4_Console_Encoding.py``.  Self-contained and ahead of every
# other import because a tool's own ``--help`` carries the house spelling
# (``Δ``, ``ε``, ``≥``, ``→``) and a Windows console RAISES on those
# rather than mangling them.  Twin: ``tests/test_console_encoding.py``.
import os as _o4os  # noqa: E402
import sys as _o4sys

_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console  # noqa: E402

_o4console.configure_console_streams()

import argparse
import collections
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

import numpy as np  # noqa: E402
from auto_patch.mesh_sampler import MeshElevationSampler  # noqa: E402
from auto_patch_v2.airport import obj8  # noqa: E402

#: metres per degree of latitude (the frame every v2 reader uses)
MLAT = 111132.0

#: how a skip reason from the plan is spelled in the by-class table
_CLASSES = (("stock", "stock library"),
            ("placed at", "multi-anchor resource"),
            ("no genuine", "no ground contacts (plan)"),
            ("below-grade", "below-grade skip"),
            ("basin facility", "terrain-adapted (structure member)"),
            ("resolves outside", "outside pack"))


def read_feet(pack_root: str, path: str, thickness: float = 0.5,
              max_feet: int = 16, index: dict | None = None,
              base_ref: float | None = None) -> dict | str:
    """The object's GROUND components' feet, or why it has none.

    A foot is the lowest vertex of a genuine solid component (y-extent at
    least ``thickness`` — a decal never stands on the ground) whose own
    base is within 1 m of the file's base: those are the components that
    touch the terrain, and their residual is what the eye reads in the
    sim.  The AUTHORED file is read (``.anchor_bak`` first).

    ``index`` (the merged ``library.txt`` map, ``obj8.read_library_index``)
    resolves a LIBRARY resource the pack does not carry (#612: KSEA's
    jetways are ``MisterX_Library/...`` paths).  ``base_ref`` reads the
    feet about THAT height instead of the file's own base: a jetway whose
    authored room reaches 4 m under the apron (OTHH, HECA) stands on
    wheels and a pillar at y = 0, and it is those that the eye reads.
    An ``.agp`` has no solids: its feet are its footprint corners at 0
    (``riders.agp_footprint_local``), the tile the sim drapes.
    """
    live = os.path.join(pack_root, path.replace("\\", "/"))
    # §12a (3) row 17: the AUTHORED frame is ``pack.authored_source``'s —
    # a backup that no longer belongs to the pack on disk is not authored.
    from auto_patch_v2.airport.pack import authored_source
    src = authored_source(live, pack_root)[0] or live
    if not os.path.isfile(src):
        src = obj8.resolve_resource(path.replace("\\", "/"), None, index) or src
    if not os.path.isfile(src):
        return "missing"
    if src.lower().endswith(".agp"):
        return _agp_feet(path, src)
    geom = obj8.parse_obj8(src)
    if geom.solid.shape[0] == 0:
        return "no solid geometry"
    v = geom.vertices
    vi = np.unique(geom.solid.reshape(-1))
    base = float(v[vi][:, 1].min())
    if base > 1.0:
        return "elevated base (+%.1f m)" % base
    if base_ref is None and base < -2.0:
        return "buried base (%.1f m)" % base
    ref = base if base_ref is None else float(base_ref)
    feet = []
    for ci, c in enumerate(obj8.solid_components(geom)):
        if c.max_y - c.min_y < thickness or abs(c.min_y - ref) > 1.0:
            continue
        pts = v[np.unique(c.tris.reshape(-1))]
        q = pts[int(np.argmin(pts[:, 1]))]
        feet.append((ci, float(q[0]), float(q[1]), float(q[2]),
                     float(np.ptp(pts[:, 0]) * np.ptp(pts[:, 2]))))
    if not feet:
        return "no thick ground component"
    feet.sort(key=lambda f: -f[4])
    return dict(path=path, feet=feet[:max_feet], base=base,
                span=float(np.hypot(np.ptp(v[vi][:, 0]), np.ptp(v[vi][:, 2]))))


def _agp_feet(path: str, src: str) -> dict | str:
    """An ``.agp``'s feet: its footprint corners at y = 0 in the OBJ frame
    (x east, z south), the tile's own ``ROTATION`` applied."""
    from auto_patch_v2.airport.riders import agp_footprint_local
    got = agp_footprint_local(src)
    if got is None:
        return "agp without a footprint"
    local, rotation = got
    th = math.radians(rotation)
    s, c = math.sin(th), math.cos(th)
    feet = []
    for i, (ex, ny) in enumerate(local):
        e, n = ex * c + ny * s, -ex * s + ny * c
        feet.append((i, float(e), 0.0, float(-n), 1.0))
    xs = [f[1] for f in feet]
    zs = [f[3] for f in feet]
    return dict(path=path, feet=feet, base=0.0,
                span=float(math.hypot(max(xs) - min(xs), max(zs) - min(zs))))


def census(rows: list[dict], skipped: dict[str, str],
           label: str, top: int) -> None:
    """The histogram, the by-class table and the worst ``top``."""
    def klass(path: str) -> str:
        s = skipped.get(path)
        if s is None:
            return "not in plan"
        for pre, lab in _CLASSES:
            if s.startswith(pre):
                return lab
        return s[:32]

    def bucket(a: float) -> str:
        return "<0.3" if a < 0.3 else "0.3-1" if a < 1 else "1-3" if a < 3 else ">3"

    meas = [r for r in rows if r["kind"] == "measured"]
    if not meas:
        print(f"== {label}: no placement measured (of {len(rows)} OBJ placements)")
        return
    hist = collections.Counter(bucket(abs(r["dmax"])) for r in meas)
    print(f"== {label}: {len(meas)} measured placements (of {len(rows)} OBJ placements)")
    for k in ("<0.3", "0.3-1", "1-3", ">3"):
        print(f"   {k:6s} {hist[k]:5d} {100 * hist[k] / len(meas):5.1f}%")
    by = collections.defaultdict(list)
    for r in meas:
        by[klass(r["path"])].append(abs(r["dmax"]))
    print("   BY CLASS (n, >3 m, max):")
    for k, a in sorted(by.items(), key=lambda kv: -sum(1 for x in kv[1] if x > 3)):
        print(f"     {k:36s} n={len(a):5d} >3m={sum(1 for x in a if x > 3):4d} "
              f"max={max(a):7.2f}")
    meas.sort(key=lambda r: -abs(r["dmax"]))
    print(f"   WORST {top}:")
    for i, r in enumerate(meas[:top], 1):
        print(f"   {i:2d} {r['lat']:10.6f} {r['lon']:11.6f} "
              f"{os.path.basename(r['path'])[-44:]:44} {r['dmax']:8.2f} "
              f"span={r['span']:5.0f} {klass(r['path'])}")


def placement_plan_rows(plan: dict) -> tuple[list[str], list[tuple[int, float, float, float]]]:
    """``(defs, placements)`` from a ``o4_v2_placement_<ICAO>.json`` —
    the plan's OWN rows in the DSF's own shape, so the census below is
    one code path for a dump and for a plan (11e (3)).

    Every SPLIT body is a row at its own anchor on its own new resource;
    every CONVERSION is a row at its authored anchor.  A KEPT placement
    that is not also a conversion carries no coordinate in the plan (it
    is the authored row, untouched) and is counted, not measured."""
    defs: list[str] = []
    idx: dict[str, int] = {}
    plc: list[tuple[int, float, float, float]] = []

    def _def(res: str) -> int:
        if res not in idx:
            idx[res] = len(defs)
            defs.append(res)
        return idx[res]

    for s in plan.get("splits", ()):
        for b in s.get("bodies", ()):
            a = b["anchor"]
            plc.append((_def(b["new_resource"]), float(a["lon"]), float(a["lat"]),
                        float(a.get("heading", 0.0))))
    for c in plan.get("conversions", ()):
        plc.append((_def(c["resource"]), float(c["lon"]), float(c["lat"]),
                    float(c.get("heading", 0.0))))
    return defs, plc


def plan_bounds(plc: list[tuple[int, float, float, float]]
                ) -> tuple[float, float, float, float]:
    """THE MESH SAMPLER'S BOX, IN THE SAMPLER'S OWN ORDER (spec §16e (4)).

    ``plc`` rows are ``(def, LON, LAT, heading)`` —
    :func:`placement_plan_rows`' order — and
    :class:`auto_patch.mesh_sampler.MeshElevationSampler` takes
    ``(min_lon, min_lat, max_lon, max_lat)``.  This call was spelled
    inline as ``(min lat, min lon, max lat, max lon)``, which at OTHH
    asked for a box at lon 25.2, lat 51.6: the sampler retained NO
    triangle and ``--placement-plan --mesh`` measured nothing at all.
    The one place the two orders meet, so a twin can hold it."""
    return (min(q[1] for q in plc), min(q[2] for q in plc),
            max(q[1] for q in plc), max(q[2] for q in plc))


def measure_rows(pack_root: str, defs: list[str],
                 plc: list[tuple[int, float, float, float]], sampler,
                 thickness: float = 0.5, index: dict | None = None,
                 base_ref: float | None = None) -> list[dict]:
    """The measurement itself, over the plan's placement rows.  ``index``
    and ``base_ref`` are :func:`read_feet`'s (the dump mode's; an ``.agp``
    is read only when ``base_ref`` is given — the plan mode keeps its
    ``notobj`` class)."""
    if not plc:
        return []
    resources: dict[int, dict | str] = {}
    for i, p in enumerate(defs):
        is_agp = p.lower().endswith(".agp") and base_ref is not None
        if not p.lower().endswith(".obj") and not is_agp:
            resources[i] = "notobj"
        elif p.replace("\\", "/").lower().startswith("lib/"):
            resources[i] = "stock"
        else:
            resources[i] = read_feet(pack_root, p, thickness, index=index,
                                     base_ref=base_ref)
    rows: list[dict] = []
    for idx, lon, lat, hdg in plc:
        r = resources.get(idx)
        if isinstance(r, str):
            rows.append(dict(path=defs[idx], kind=r, lat=lat, lon=lon))
            continue
        z_anchor = sampler.elevation_at_or_none(lat, lon)
        if z_anchor is None:
            continue
        # OBJ8 is x east, y up, z SOUTH, rotated by the heading (clockwise
        # from north) about y — the frame ``airport/obj8`` documents
        h = math.radians(hdg)
        s, c = math.sin(h), math.cos(h)
        mlon = MLAT * math.cos(math.radians(lat))
        ds = []
        feet_ll: list[list[float]] = []
        for (ci, x, y, z, _area) in r["feet"]:
            east = x * c - z * s
            north = -(x * s + z * c)
            fla, flo = lat + north / MLAT, lon + east / mlon
            z_foot = sampler.elevation_at_or_none(fla, flo)
            if z_foot is None:
                continue
            ds.append(z_foot - (z_anchor + y))
            feet_ll.append([fla, flo, float(z_foot), float(ds[-1])])
        if not ds:
            continue
        rows.append(dict(path=r["path"], kind="measured", lat=lat, lon=lon,
                         dmax=max(ds, key=abs), dmean=float(np.mean(ds)), n=len(ds),
                         span=r["span"], seated=False, line=False,
                         z_anchor=float(z_anchor), feet=feet_ll, hdg=float(hdg)))
    return rows


#: the forward stations of :func:`reach_profile`, metres along the object's
#: own −z axis (an OBJ8's "front"; a jetway's cabin extends that way)
REACH_STATIONS_M = (5.0, 10.0, 15.0, 20.0, 25.0)


def reach_profile(row: dict, sampler, radius_m: float = 25.0) -> None:
    """THE TERRAIN THE OBJECT REACHES OVER (#612): an animated object's
    rest-pose feet say nothing about where its moving parts touch the
    ground (a SAM jetway's cabin wheels travel up to 17 m along its −z
    axis), so the row also carries the design surface RELATIVE TO THE
    ANCHOR along that axis (``forward``: ``[station_m, dz, role]`` at
    :data:`REACH_STATIONS_M`) and its extremes over the whole disc of
    ``radius_m`` on 16 bearings at 5 m steps (``disc_dz`` = ``[min, max]``
    with the point of each).  Positive ``dz`` = the ground stands ABOVE the
    anchor's (a part there is buried); negative = below (it floats)."""
    lat, lon = row["lat"], row["lon"]
    z0 = row.get("z_anchor")
    if z0 is None:
        return
    mlon = MLAT * math.cos(math.radians(lat))
    roles = getattr(sampler, "roles", None)
    h = math.radians(row.get("hdg", 0.0))
    fwd = []
    for d in REACH_STATIONS_M:
        # −z in the OBJ frame is "north" before the heading: east = d·sin h,
        # north = d·cos h for a heading clockwise from north
        la, lo = lat + d * math.cos(h) / MLAT, lon + d * math.sin(h) / mlon
        z = sampler.elevation_at_or_none(la, lo)
        role = roles.roles_many([la], [lo])[0] if roles is not None else None
        fwd.append([d, None if z is None else round(float(z) - z0, 3), role])
    row["forward"] = fwd
    lo_pt = hi_pt = None
    for k in range(16):
        b = math.radians(k * 22.5)
        d = 5.0
        while d <= radius_m + 1e-9:
            la, lo = lat + d * math.cos(b) / MLAT, lon + d * math.sin(b) / mlon
            z = sampler.elevation_at_or_none(la, lo)
            if z is not None:
                dz = float(z) - z0
                if lo_pt is None or dz < lo_pt[0]:
                    lo_pt = (dz, la, lo)
                if hi_pt is None or dz > hi_pt[0]:
                    hi_pt = (dz, la, lo)
            d += 5.0
    if lo_pt and hi_pt:
        row["disc_dz"] = [round(lo_pt[0], 3), round(hi_pt[0], 3)]
        row["disc_lo"] = [lo_pt[1], lo_pt[2]]
        row["disc_hi"] = [hi_pt[1], hi_pt[2]]


def dump_rows(dump, names: str) -> tuple[list[str], list[tuple[int, float, float, float]]]:
    """``(defs, placements)`` from a PRISTINE DSF text dump (the
    ``airport/dsf.read_dump`` parse) — every ``OBJECT`` row whose resource
    path contains ``names`` (case-insensitive), in the DSF's own shape, so
    :func:`measure_rows` is one code path for a plan and for the rows the
    plan never re-seats (#612: a jetway placed at N anchors is a
    multi-anchor resource the partition drops, a plain ``OBJECT`` row the
    sim drapes at its anchor — its float is the terrain between the anchor
    and its feet, and no plan row carries it)."""
    want = names.lower()
    defs: list[str] = []
    idx: dict[str, int] = {}
    plc: list[tuple[int, float, float, float]] = []
    for p in dump.placements:
        res = str(p.def_path)
        if want and want not in res.lower():
            continue
        if res not in idx:
            idx[res] = len(defs)
            defs.append(res)
        plc.append((idx[res], float(p.lon), float(p.lat), float(p.heading_deg)))
    return defs, plc


def annotate_rows(rows: list[dict], sampler, host_m: float = 12.0) -> None:
    """What each measured row STANDS ON (#612): the graded face role under
    the anchor and under its worst foot (``sampler.roles``, the senior
    face — ``None`` off every face), the terrain's own spread under the
    feet (``feet_dz`` = max − min foot z: the slope the object straddles),
    and the nearest emitted PAD within ``host_m`` of the anchor with its
    median ring level (``sampler.pads``) — the terminal the jetway serves.
    A sampler without roles or pads annotates nothing."""
    roles = getattr(sampler, "roles", None)
    pads = getattr(sampler, "pads", None) or ()
    polys = []
    if pads:
        from shapely.geometry import Point, Polygon
        for pd in pads:
            if len(pd.ring) >= 3:
                try:
                    polys.append((pd, Polygon([(lo, la) for la, lo in pd.ring])))
                except Exception:  # noqa: BLE001 — a degenerate ring
                    continue
    for r in rows:
        if r.get("kind") != "measured":
            continue
        feet = r.get("feet") or []
        if feet:
            zs = [f[2] for f in feet]
            r["feet_dz"] = float(max(zs) - min(zs))
            worst = max(feet, key=lambda f: abs(f[3]))
            r["worst_foot"] = [worst[0], worst[1], worst[3]]
        if roles is not None:
            las = [r["lat"]] + [f[0] for f in feet]
            los = [r["lon"]] + [f[1] for f in feet]
            rr = roles.roles_many(las, los)
            r["role_anchor"] = rr[0]
            r["role_feet"] = sorted({str(x) for x in rr[1:]})
        if polys:
            mlon = MLAT * math.cos(math.radians(r["lat"]))
            best = None
            for pd, poly in polys:
                d = poly.distance(Point(r["lon"], r["lat"]))
                dm = math.hypot(d * mlon, d * MLAT) / math.sqrt(2.0)
                if dm <= host_m and (best is None or dm < best[0]):
                    best = (dm, pd)
            if best is not None:
                zs = sorted(float(z) for z in best[1].z) if best[1].z else []
                r["host_pad"] = best[1].ref
                r["host_gap_m"] = round(best[0], 2)
                r["host_level"] = zs[len(zs) // 2] if zs else None



def _surface_with_water(sampler):
    """The census surface ``(lat, lon) -> z | None`` over ``sampler``, with
    the mesh's water bit riding it as ``.water`` where the sampler reads one
    (#1896: §16b reads no water as ground; a graded surface has none)."""
    def surface(la, lo):
        return sampler.elevation_at_or_none(la, lo)

    at = getattr(sampler, "sample_at_or_none", None)
    if at is not None:
        def water(la, lo):
            q = at(la, lo)
            return bool(q is not None and q.is_water)
        surface.water = water
    return surface


class _GradedSampler:
    """A ``--graded`` design surface in the sampler's own shape."""

    def __init__(self, path: str):
        tools = os.path.dirname(os.path.abspath(__file__))
        if tools not in sys.path:
            sys.path.insert(0, tools)
        from obj8_split_report import surface_from_graded
        self._f, self.pads, self.rims = surface_from_graded(path)
        #: the face role under a point (#612's annotation), the sampler's own
        self.roles = getattr(self._f, "roles", None)

    def elevation_at_or_none(self, lat: float, lon: float):
        return self._f(lat, lon)


def _census_placement_plan(ap, args) -> int:
    """§7 read from the PLACEMENT plan (11e (3)) — no seat, no delta."""
    with open(args.placement_plan) as fh:
        plan = json.load(fh)
    pack = args.pack or plan.get("pack_root", "")
    if not pack or not os.path.isdir(pack):
        ap.error("no pack root: pass --pack (or a plan carrying pack_root)")
    defs, plc = placement_plan_rows(plan)
    if not plc:
        ap.error(f"{args.placement_plan} carries no placement row")
    if args.graded:
        sampler = _GradedSampler(args.graded)
    else:
        sampler = MeshElevationSampler(args.mesh, plan_bounds(plc))
    rows = measure_rows(pack, defs, plc, sampler, args.thickness)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(rows, fh)
    c = plan.get("counts", {})
    label = args.label or f"{plan.get('icao', '?')} placement plan"
    census(rows, {}, label, args.top)
    n_split_rows = sum(len(s.get("bodies", ())) for s in plan.get("splits", ()))
    print(f"   PLAN: {c.get('splits', 0)} split placement(s) -> {n_split_rows} body "
          f"row(s), {c.get('conversions', 0)} conversion(s), {c.get('kept', 0)} kept "
          f"(a kept placement that is already on-ground carries no coordinate in the "
          f"plan and is counted, not measured)")
    meas = [r for r in rows if r["kind"] == "measured"]
    if meas:
        over = [r for r in meas if abs(r["dmax"]) > 0.3]
        big = [r for r in meas if abs(r["dmax"]) > 3.0]
        print(f"   rows with a foot > 0.3 m: {len(over)}; > 3 m: {len(big)}")
    _print_elevated(plan, sampler)
    if args.rebake_plan:
        bad = _print_coherence(plan, args.rebake_plan, args.rows_dump, sampler)
        return 1 if bad else 0
    return 0


def _print_coherence(plan: dict, rebake_path: str, rows_dump: str,
                     sampler) -> int:
    """owner RULINGS 2026-10-22b..f (#1214): the three COHERENCE bars
    (``placement_coherence``), printed after every other block; returns
    how many bars are violated (the exit code is 1 then)."""
    from auto_patch_v2.airport import placement_coherence as PCo
    from auto_patch_v2.airport.placement_family import frame_is_bridge
    from auto_patch_v2.airport.placement_plan import _OPEN_KINDS
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.rebake import RebakePlan
    with open(rebake_path) as fh:
        reb = RebakePlan.from_json(fh.read())
    def surface(la, lo):
        return sampler.elevation_at_or_none(la, lo)
    if getattr(sampler, "water", None) is not None:
        surface.water = sampler.water
    open_res = {m.resource for u in reb.units
                if u.members and all((m.deck_kind or "") in _OPEN_KINDS
                                     for m in u.members)
                for m in u.members}
    decks = [(u, m) for u in reb.units if frame_is_bridge(u) for m in u.members]
    # class B (RULINGS 2026-10-22m, ``free_bridge_seat``): the free decks of
    # a frame the plan seated as one free-standing bridge
    from auto_patch_v2.airport.free_bridge_seat import REASON, free_member
    free = {str((s.get("placement") or {}).get("resource", ""))
            for s in plan.get("splits", ())
            if any(str(b.get("anchor_reason", "")).startswith(REASON)
                   for b in s.get("bodies", ()))}
    decks += [(u, m) for u in reb.units if not frame_is_bridge(u)
              for m in u.members if free_member(m) and m.resource in free]
    law = Law.load().tables.structures
    br = law.bridge
    g = PCo.census_group_offsets(plan.get("splits", ()), open_res)
    b = PCo.census_bridge_ends(plan.get("splits", ()), decks, surface,
                               step_m=br.abutment_sample_step_m,
                               walk_max_m=br.abutment_walk_max_m,
                               touch_m=law.placement.footprint_touch_m)
    r = None
    if rows_dump:
        from auto_patch_v2.airport.dsf import read_dump
        dump = read_dump(rows_dump, accept_polygon=lambda _p: False)
        r = PCo.census_frame_riders(dump, plan.get("splits", ()),
                                    plan.get("msl_seats", ()), surface,
                                    authored_seats=reb.authored_seats)
    for line in PCo.coherence_lines(g, b, r):
        print(line)
    # #1214 round 3, R1: every body file the plan names is a file in the pack
    pack = plan.get("pack_root") or ""
    names = sorted({str(bd["new_resource"]) for sp in plan.get("splits", ())
                    for bd in sp.get("bodies", ()) if bd.get("new_resource")})
    missing = [n for n in names if pack and not os.path.isfile(
        os.path.join(pack, *n.replace("\\", "/").split("/")))]
    print(f"   body files the plan names that are not in the pack: {len(missing)} "
          f"of {len(names)} (bar 0)" + ("   *** VIOLATED ***" if missing else ""))
    for n in missing[:8]:
        print(f"      {n}")
    return (int(bool(g["apart"])) + int(bool(b["ends_off"] or b["spans_under"]))
            + int(bool(r and (r["off_frame"] or r["under_floor"])))
            + int(bool(missing)))


#: §13's threshold when the plan carries no law digest of its own: the
#: shipped ``[rebake] elevated_base_m``.  The plan is DATA — a census
#: never re-derives the law it is judging.
def _elevated_base_m(plan: dict) -> float:
    v = plan.get("provenance", {}).get("counts", {}).get("elevated_base_m")
    if v is not None:
        return float(v)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src"))
    from auto_patch_v2.law import Law
    return float(Law.load().tables.structures.rebake.elevated_base_m)


def _print_elevated(plan: dict, sampler=None) -> None:
    """§13 (3): THE TWO CLASSES THE OWNER'S 11r READ TURNS ON.

    ``elevated bodies as own files`` counts split bodies whose file's
    intended zero (``authored_offset[1]``, the ``y`` the writer shifts
    the body by so its own lowest vertex lands on the terrain) stands
    above ``elevated_base_m``: a roof, a road deck or a tower part set on
    the ground.  The bar is ZERO.  ``footless placements kept whole`` is
    the lawful answer for a placement with no ground body at all.

    The feet histogram above already EXCLUDES elevated vertices — a
    component whose own base stands more than a metre above the file's
    (``read_feet``) is not a foot — so this line, not the histogram, is
    what catches the class: the 218 LEMD bodies of 11s censused PERFECT
    because the writer had put each one's lowest vertex on the ground."""
    base = _elevated_base_m(plan)
    # #1908: a FREE-STANDING COLUMN's ``y_zero`` is its authored foot,
    # which the law puts ON the ground — counted apart, like a datum
    from auto_patch_v2.airport.free_column import FREE_COLUMN

    def _column(b: dict) -> bool:
        return FREE_COLUMN in str(b.get("anchor_reason", ""))
    # §16e: A DATUM BODY IS NOT THIS CLASS.  Its ``y_zero`` is +5 … +10 m
    # BY CONSTRUCTION — a tunnel wall's crest plate, a bridge's deck top,
    # an authored height the law puts AT the ground — so counting it here
    # would report the law as the defect §13 bars at zero.  It is printed
    # as its own class instead.
    own = [(b.get("authored_offset", (0, 0, 0))[1], b.get("new_resource", "?"))
           for s in plan.get("splits", ())
           for b in s.get("bodies", ())
           if len(b.get("authored_offset", ())) > 1
           and float(b["authored_offset"][1]) > base
           and not b.get("datum") and not _column(b)]
    columns = sum(1 for s in plan.get("splits", ())
                  for b in s.get("bodies", ()) if _column(b))
    datums = [(b.get("y_zero", 0.0), b.get("new_resource", "?"))
              for s in plan.get("splits", ())
              for b in s.get("bodies", ()) if b.get("datum")]
    carried = sum(int(b.get("elevated_members", 0))
                  for s in plan.get("splits", ()) for b in s.get("bodies", ()))
    from auto_patch_v2.airport.placement_carrier import FOOTLESS_KEPT
    footless = sum(1 for k in plan.get("kept", ())
                   if str(k.get("reason", "")) in FOOTLESS_KEPT)
    print(f"   §13 elevated bodies as own files: {len(own)} "
          f"(bar 0, [rebake] elevated_base_m {base:g} m)"
          + ("" if not own else "   *** VIOLATED ***"))
    for y, res in sorted(own, reverse=True)[:5]:
        print(f"      +{y:.2f} m  {res}")
    if datums:
        print(f"   §16e bodies on a DATUM (a crest plate / a deck top — an "
              f"authored height AT the ground, counted apart from §13's bar): "
              f"{len(datums)}")
        for y, res in sorted(datums, reverse=True)[:5]:
            print(f"      y_zero {y:+.2f} m  {res}")
    if columns:
        print(f"   #1908 free-standing columns on their own foot (an authored "
              f"foot AT the ground, counted apart from §13's bar): {columns}")
    print(f"   §13/§16 footless placements with no carrier "
          f"(their own ground): {footless}; "
          f"elevated bodies carried at their authored offset: {carried}")
    # §14 (4): the four bars, from the engine's own implementation — the
    # same call ``obj8_split_report`` makes over the same plan shape.
    from auto_patch_v2.airport import basin_ring as _BR
    from auto_patch_v2.airport import placement_carrier as PC
    from auto_patch_v2.law import Law
    tol = float(Law.load().tables.structures.placement.split_tol_m)
    # §14a: the bar reads the RINGS with their own heights, and the
    # SPLIT counts — which the written plan carries under ``provenance``
    # (``counts`` there is the WRITE half's tally).  Without a design
    # surface to read the rings from, the §14 reading stands.
    c = PC.census_v14(plan.get("splits", ()), plan.get("kept", ()),
                      elevated_base_m=base, split_tol_m=tol,
                      rims=getattr(sampler, "rims", ()) or (),
                      arc_cap=0, counts=_BR.plan_counts(plan))
    # §17 THE COCKPIT BLOCK FIRST (owner RULINGS 2026-09-12x/12y; §31 (6)).
    # The same call ``obj8_split_report`` makes over the same plan shape,
    # from the same census dicts — the §15 / §16b readings are taken here
    # and printed in their own place below, unchanged.
    _pl = Law.load().tables.structures.placement
    _v15 = PC.census_v15(plan.get("splits", ()), plan.get("kept", ()),
                         ground_tol_m=_pl.split_tol_m)
    _v16b = (None if sampler is None else PC.census_v16b(
        plan.get("splits", ()), _surface_with_water(sampler), split_tol_m=tol))
    for line in PC.cockpit_block_lines(PC.cockpit_block(
            splits=plan.get("splits", ()), v15=_v15, v16b=_v16b)):
        print(line)
    for line in PC.census_v14_lines(c, elevated_base_m=base, split_tol_m=tol):
        print(line)
    # §16e (3): THE BRIDGE FAMILY (RULINGS 2026-09-13v) — the derived
    # relation the plan publishes per body (``bridge_of``), its bars and
    # its agreement with the pack's own ``Bridge_NN`` spelling.  The same
    # call ``obj8_split_report`` makes over the same plan shape.
    for line in PC.census_bridges_lines(PC.census_bridges(
            plan.get("splits", ()),
            None if sampler is None
            else (lambda la, lo: sampler.elevation_at_or_none(la, lo)))):
        print(line)
    # §16f (3): THE OBJECT FAMILY (RULINGS 2026-09-13af) — the same call
    # ``obj8_split_report`` makes over the same plan shape.
    for line in PC.census_families_lines(PC.census_families(
            plan.get("splits", ()),
            None if sampler is None
            else (lambda la, lo: sampler.elevation_at_or_none(la, lo)))):
        print(line)
    # §15 (3): the stands-over float — the class neither the foot census
    # nor §14's bars can see (a carried body has no feet at all)
    for line in PC.census_v15_lines(_v15):
        print(line)
    # §16 (2): the float on the body's OWN GEOMETRY — the same call
    # ``obj8_split_report`` makes over the same plan shape, needing only
    # a surface to read the ground with.  (§16 (1)'s population census
    # reads the REBAKE plan's ``skipped`` and is printed there, where
    # that plan is open.)
    if sampler is not None:
        for line in PC.census_v16_lines(PC.census_v16(
                plan.get("splits", ()),
                lambda la, lo: sampler.elevation_at_or_none(la, lo))):
            print(line)
        # §16b (4): the same two bars, read on the WRITTEN GEOMETRY the
        # plan publishes per body — one implementation, both tools.
        for line in PC.census_v16b_lines(_v16b):
            print(line)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--placement-plan", default="",
                    help="an o4_v2_placement_<ICAO>.json: census the PLACEMENT "
                         "plan's own rows (11e (3))")
    ap.add_argument("--dsf-dump", default="",
                    help="a PRISTINE DSF text dump: census its plain OBJECT rows "
                         "instead (the rows the plan never re-seats — riders, "
                         "multi-anchor resources; #612), with --names and --pack")
    ap.add_argument("--names", default="jetway",
                    help="--dsf-dump: only resources whose path contains this "
                         "(case-insensitive; '' = every OBJECT row)")
    ap.add_argument("--host-m", type=float, default=12.0,
                    help="--dsf-dump: a pad within this of the anchor is the host")
    ap.add_argument("--reach-m", type=float, default=25.0,
                    help="--dsf-dump: the disc round the anchor the terrain "
                         "profile reads (reach_profile)")
    ap.add_argument("--mesh", default="", help="the built Data+XX+YYY.mesh")
    ap.add_argument("--graded", default="", help="an emitted <ICAO>.graded.json — the "
                                                 "DESIGN SURFACE, for a dry run with no "
                                                 "tile built")
    ap.add_argument("--pack", default="", help="the pack root (default: the plan's)")
    ap.add_argument("--label", default="", help="the census's name in the output")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--thickness", type=float, default=0.5,
                    help="a ground component's minimum y-extent in metres")
    ap.add_argument("--json", default="", help="write the per-placement rows here")
    ap.add_argument("--rebake-plan", default="",
                    help="--placement-plan: the build's o4_v2_rebake_<ICAO>.json — "
                         "arms the COHERENCE bars (group offsets, bridge ends and "
                         "spans; #1214)")
    ap.add_argument("--surface", default="mesh", choices=("mesh", "graded"),
                    help="the written census (--rebake-plan --dsf-dump): read the "
                         "ground off the built mesh or the patch's --graded surface")
    ap.add_argument("--rows-dump", default="",
                    help="--placement-plan with --rebake-plan: the PRISTINE DSF "
                         "text dump, for the frame-rider bar")
    ap.add_argument("--rigidity", nargs="+", default=[], metavar="PLACEMENT",
                    help="THE RIGIDITY CENSUS (spec one-seat-mechanism §6 A0): "
                         "o4_v2_placement_<ICAO>.json files, each read with the "
                         "o4_v2_rebake_<ICAO>.json beside it; no mesh needed")
    args = ap.parse_args(argv)

    if args.rigidity:
        return _census_rigidity(args)
    if not args.mesh and not args.graded:
        ap.error("pass --mesh (the built mesh) or --graded (the design surface)")
    if args.dsf_dump and args.rebake_plan and not args.placement_plan:
        return _census_written(ap, args)
    if args.dsf_dump:
        return _census_dump(ap, args)
    if not args.placement_plan:
        ap.error("pass --placement-plan (the plan's rows) or --dsf-dump (the "
                 "pristine rows)")
    return _census_placement_plan(ap, args)


def _census_written(ap, args) -> int:
    """#1214 round 3: THE SEAT AS WRITTEN — ``--rebake-plan R --dsf-dump
    WRITTEN.text --rows-dump PRISTINE.text --mesh M --pack ROOT [--graded
    G]`` reads the DSF the owner loads and the mesh, never the plan
    (``airport/written_seat_census``): (i) missing OBJECT_DEF files, (ii)
    airside hard decks at their end lines, (iii) road overpasses, (iv)
    lifted footed frames.  Exit 1 on a bar violated."""
    from auto_patch_v2.airport import written_seat_census as WS
    from auto_patch_v2.airport.dsf import read_dump
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.rebake import RebakePlan
    if not args.rows_dump or not args.pack or not args.mesh:
        ap.error("the written census needs --rows-dump PRISTINE.text, --pack ROOT "
                 "and --mesh")
    with open(args.rebake_plan) as fh:
        reb = RebakePlan.from_json(fh.read())
    written = read_dump(args.dsf_dump, accept_polygon=lambda _p: False)
    pristine = read_dump(args.rows_dump, accept_polygon=lambda _p: False)
    lons = [float(u.anchor[1]) for u in reb.units]
    lats = [float(u.anchor[0]) for u in reb.units]
    if args.surface == "graded" and args.graded:
        # #1214 round 4: the PATCH's own design surface (the mesh may not
        # carry it) — the same seat read against what the patch states
        sampler = _GradedSampler(args.graded)
    else:
        sampler = MeshElevationSampler(args.mesh, (min(lons) - 0.01, min(lats) - 0.01,
                                                   max(lons) + 0.01, max(lats) + 0.01))

    def surface(la, lo):
        return sampler.elevation_at_or_none(la, lo)
    if args.graded:
        from auto_patch_v2.airport import placement_boxes as _pb
        from auto_patch_v2.law import tables as _T
        law = Law.load()
        with open(args.graded) as fh:
            surface.roles = _pb.graded_roles_from_doc(
                json.load(fh), rank=lambda r: _T.authority_rank(law, r))
    step = Law.load().tables.structures.bridge.abutment_sample_step_m
    missing = WS.missing_defs(written, pristine, args.pack)
    decks = WS.deck_rows(written, reb, surface, args.pack, step)
    frames = WS.frame_rows(written, reb, surface, args.pack)
    lines = WS.written_lines(missing, decks, frames)
    lines += WS.feet_lines(WS.member_feet(written, reb, surface, args.pack))
    for ln in lines:
        print(ln)
    return 1 if any("VIOLATED" in ln for ln in lines) else 0


def _census_dump(ap, args) -> int:
    """#612: the plain OBJECT rows of the pristine dump, the ones no plan
    row re-seats, each at its authored anchor over the design surface."""
    from auto_patch_v2.airport.dsf import read_dump
    if not args.pack or not os.path.isdir(args.pack):
        ap.error("--dsf-dump needs --pack ROOT (the feet are read from the pack)")
    dump = read_dump(args.dsf_dump, accept_polygon=lambda _p: False)
    defs, plc = dump_rows(dump, args.names)
    if not plc:
        ap.error(f"{args.dsf_dump} carries no OBJECT row matching {args.names!r}")
    if args.graded:
        sampler = _GradedSampler(args.graded)
    else:
        sampler = MeshElevationSampler(args.mesh, plan_bounds(plc))
    # the merged library.txt map of the pack's install, READ-ONLY (never
    # rebuilt here): a resource the pack does not carry resolves through it
    import O4_File_Names as _F
    xplane_root = os.path.dirname(os.path.dirname(os.path.normpath(args.pack)))
    index = obj8.read_library_index(
        obj8.library_index_path(_F.airport_mod_cache_root(), xplane_root))
    rows = measure_rows(args.pack, defs, plc, sampler, args.thickness,
                        index=index, base_ref=0.0)
    annotate_rows(rows, sampler, args.host_m)
    for r in rows:
        if r.get("kind") == "measured":
            reach_profile(r, sampler, args.reach_m)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(rows, fh)
    label = args.label or f"dump rows matching {args.names!r}"
    census(rows, {}, label, args.top)
    meas = [r for r in rows if r["kind"] == "measured"]
    if meas:
        print(f"   rows with a foot > 0.3 m: {sum(1 for r in meas if abs(r['dmax']) > 0.3)}"
              f"; > 1 m: {sum(1 for r in meas if abs(r['dmax']) > 1.0)}; "
              f"with a host pad: {sum(1 for r in meas if r.get('host_pad'))}")
        reach_lines(meas, args.top)
    return 0


def reach_lines(meas: list[dict], top: int) -> None:
    """The terrain-reach table (#612): per row the worst forward dz and the
    disc extremes, the histogram of the disc spread, the worst ``top``."""
    have = [r for r in meas if r.get("disc_dz")]
    if not have:
        return
    spread = [r["disc_dz"][1] - r["disc_dz"][0] for r in have]
    hist = collections.Counter("<0.3" if s < 0.3 else "0.3-1" if s < 1 else
                               "1-3" if s < 3 else ">3" for s in spread)
    print(f"   TERRAIN REACH (design surface within the disc, relative to the "
          f"anchor; {len(have)} rows): spread histogram "
          + " ".join(f"{k}:{hist[k]}" for k in ("<0.3", "0.3-1", "1-3", ">3")))
    have.sort(key=lambda r: -(r["disc_dz"][1] - r["disc_dz"][0]))
    for r in have[:top]:
        fw = " ".join(f"{int(d)}m:{'-' if dz is None else f'{dz:+.2f}'}"
                      for d, dz, _ in r.get("forward", ()))
        print(f"   {r['lat']:10.6f} {r['lon']:11.6f} {os.path.basename(r['path'])[-30:]:30} "
              f"disc[{r['disc_dz'][0]:+.2f},{r['disc_dz'][1]:+.2f}] fwd {fw} "
              f"anchor {r.get('role_anchor')} host {r.get('host_pad')} "
              f"lvl {'' if r.get('host_level') is None else f'{r['host_level']:.2f}'} "
              f"z0 {r['z_anchor']:.2f}")


# --- THE RIGIDITY CENSUS (spec one-seat-mechanism-20261204 §6 A0 / §8;
# RULINGS 2026-12-04a/b) — needs no mesh: each written body's zero is
# ``surface_z − y_zero``; a body joins the VIEW GROUP most of its
# components' pids carry in the rebake plan's ``footprint_groups``; the
# spread is read per group and per (group, placement unit).

#: declared classes whose spread may be lawful today, counted apart (§6 A0)
_DECLARED = ("long_connector", "connector", "pit", "soft", "shell", "MSL")

#: RULINGS 2026-12-04c: the long thin connector (deck warp, line bend,
#: bridge family) is the one declared exception to a rigid group — it is
#: counted, never read as spread
_NOT_RIGID = ("long_connector",)


def declared_class(body: dict, warped: bool = False, strict: bool = False) -> str:
    """The declared class a written body carries, or '' (§6 A0).  ``warped``:
    its member carries a ``deck_profile`` (12-04c).  ``strict``: only the
    object stage's own routing marker and the warp declare (spec one-seat
    A1) -- A0's reading of reasons and relations is not asked."""
    why = body.get("anchor_reason") or ""
    # spec one-seat A1: the object stage's own routing marker
    # (``one_zero.OWN_SEAT``); a bridge-family frame is a long connector
    from auto_patch_v2.airport.one_zero import tag_of
    tag = tag_of(why)
    if tag:
        return "long_connector" if tag == "bridge" else tag
    if strict:
        return "long_connector" if warped else ""
    if (warped or body.get("family_of") is not None or body.get("bridge_of") is not None
            or "line segment" in why or "line bend" in why):
        return "long_connector"
    if body.get("connector_of") is not None:
        return "connector"
    if body.get("bridge_of") is not None:
        return "bridge"
    if "basin rim" in why or "pit" in why:
        return "pit"
    for name in ("soft", "shell", "MSL"):
        if name in why:
            return name
    return ""


def stage_groups(rebake_path: str) -> "dict[int, int] | None":
    """``part id -> group id`` as the OBJECT STAGE cuts them
    (``footprint_view.cut_view``: a long thin connector parts its group,
    RULINGS 2026-12-04c), read with the law's own keys; ``None`` when the
    plan cannot be read so (the census then reads ``footprint_groups``)."""
    try:
        from auto_patch_v2.airport import footprint_view as _fv
        from auto_patch_v2.airport.placement_read import read_plan
        from auto_patch_v2.law import Law
        plan, _ab = read_plan(rebake_path)
        pl = Law.load().tables.structures.placement
        groups, _decks = _fv.cut_view(plan, _fv.plan_groups(plan),
                                      float(pl.connector_span_m),
                                      float(pl.footprint_touch_m))
        return groups
    except Exception as exc:  # a plan this tree cannot read: say so, fall back
        print(f"  (object-stage groups unread: {exc!r}; footprint_groups used)")
        return None


def rigidity_shares(placement: dict, rebake: dict,
                    groups: "dict[int, int] | None" = None, strict: bool = False) -> dict:
    """``{(group, unit): [(zero, declared_class), …]}`` over the written
    bodies a view group claims; ``groups`` (:func:`stage_groups`) replaces
    the plan's ``footprint_groups`` when given; ``strict`` as
    :func:`declared_class`."""
    import re
    gid = (dict(groups) if groups is not None else
           {int(p): int(g) for p, g in rebake.get("footprint_groups") or []})
    mem = {}
    for u in rebake["units"]:
        for m in u["members"]:
            mm = re.search(r"(\d+)$", str(m["id"]))
            if mm:
                byc = collections.defaultdict(list)
                for p in m["parts"]:
                    byc[int(p[1])].append(int(p[0]))
                mem[int(mm.group(1))] = (u["id"], byc, bool(m.get("deck_profile")))
    shares = collections.defaultdict(list)
    for rec in placement["splits"]:
        hit = mem.get(rec["placement"].get("index"))
        if hit is None:
            continue
        uid, byc, warped = hit
        for b in rec["bodies"]:
            if b.get("surface_z") is None or b.get("y_zero") is None:
                continue
            g = _body_group(gid, [q for c in b.get("components") or []
                                  for q in byc.get(int(c), [])])
            if g is None:
                continue
            zero = float(b["surface_z"]) - float(b["y_zero"])
            shares[(g, uid)].append((zero, declared_class(b, warped, strict)))
    return shares


def _body_group(gid: dict, pids: list) -> "int | None":
    """The group a body of parts ``pids`` is in, as the object stage reads
    it (``open_frame_seat.body_root``: most parts, ties to the lower root
    spelling); a body whose parts lie in two groups STRADDLES them and is
    counted (:data:`STRADDLE`) -- its own rigid mesh holds both."""
    n = collections.Counter(gid[q] for q in pids if gid.get(q, -1) >= 0)
    if not n:
        return None
    if len(n) > 1:
        STRADDLE[0] += 1
    from auto_patch_v2.airport.footprint_view import group_root
    return max(sorted(n, key=group_root), key=lambda g: n[g])


#: bodies whose parts lie in more than one group (:func:`_body_group`)
STRADDLE = [0]


def rigidity_summary(shares: dict) -> dict:
    """The §8 table row: bodies, shares, multi-body shares, spread bars."""
    def rigid(v):
        return [(z, c) for z, c in v if c not in _NOT_RIGID]

    def spread(v):
        v = rigid(v)
        return max(z for z, _ in v) - min(z for z, _ in v) if v else 0.0
    multi = [k for k, v in shares.items() if len(rigid(v)) > 1]
    over = {t: [k for k in multi if spread(shares[k]) > t] for t in (0.05, 0.5, 2.0)}
    groups = collections.defaultdict(set)
    for g, u in shares:
        groups[g].add(u)
    by_group = collections.defaultdict(list)
    for (g, _u), v in shares.items():
        by_group[g].extend(v)
    declared = collections.Counter(c for v in shares.values() for _z, c in v if c)
    declared_05 = collections.Counter(c for k in over[0.5] for _z, c in shares[k] if c)
    worst = sorted(over[0.5], key=lambda k: -spread(shares[k]))[:5]
    return {"bodies": sum(len(v) for v in shares.values()), "shares": len(shares),
            "multi": len(multi), "over_005": len(over[0.05]), "over_05": len(over[0.5]),
            "over_05_bodies": sum(len(rigid(shares[k])) for k in over[0.5]),
            "over_2": len(over[2.0]),
            "groups_multi_unit": sum(1 for us in groups.values() if len(us) > 1),
            "groups_over_05": sum(1 for v in by_group.values()
                                  if len(rigid(v)) > 1 and spread(v) > 0.5),
            # spec one-seat A1's bar: every declared class out of the spread
            "groups_undeclared": {t: sorted(
                (g for g, v in by_group.items() if _plain_spread(v) > t),
                key=lambda g: -_plain_spread(by_group[g])) for t in (0.01, 0.5)},
            "plain_spread": {g: (_plain_spread(v), min((z for z, c in v if not c), default=0.0),
                                 sum(1 for _z, c in v if not c))
                             for g, v in by_group.items()},
            "declared": dict(declared), "declared_over_05": dict(declared_05),
            "worst": [(g, u, len(rigid(shares[(g, u)])),
                       min(z for z, _ in rigid(shares[(g, u)])),
                       max(z for z, _ in rigid(shares[(g, u)]))) for g, u in worst]}


def _plain_spread(v: list) -> float:
    """The spread of a group's bodies with NO declared class."""
    zs = [z for z, c in v if not c]
    return max(zs) - min(zs) if len(zs) > 1 else 0.0


def print_rigidity(label: str, s: dict) -> None:
    print(f"RIGIDITY {label}: grouped written bodies {s['bodies']}; shares "
          f"{s['shares']}; multi-body {s['multi']}; spread > 0.05 m {s['over_005']}; "
          f"> 0.5 m {s['over_05']} ({s['over_05_bodies']} bodies); > 2 m {s['over_2']}; "
          f"groups over > 1 unit {s['groups_multi_unit']}; groups spread > 0.5 m "
          f"{s['groups_over_05']}")
    print("  declared (all / in > 0.5 m shares; long_connector is out of "
          "the spread, RULINGS 2026-12-04c): " + ", ".join(
        f"{c} {s['declared'].get(c, 0)}/{s['declared_over_05'].get(c, 0)}"
        for c in _DECLARED))
    for g, u, n, lo, hi in s["worst"]:
        print(f"  worst g{g} {u}: {n} bodies, {lo:.2f} to {hi:.2f}")
    und = s["groups_undeclared"]
    print(f"  undeclared bodies only (spec one-seat A1 bar): groups spread > 0.01 m "
          f"{len(und[0.01])}; > 0.5 m {len(und[0.5])}")
    for g in und[0.01][:8]:
        sp, lo, n = s["plain_spread"][g]
        print(f"    g{g}: {n} bodies, spread {sp:.3f} from {lo:.2f}")


def _census_rigidity(args) -> int:
    for path in args.rigidity:
        icao = os.path.basename(path)[len("o4_v2_placement_"):-len(".json")]
        with open(path) as fh:
            placement = json.load(fh)
        with open(os.path.join(os.path.dirname(path), f"o4_v2_rebake_{icao}.json")) as fh:
            rebake = json.load(fh)
        groups = stage_groups(os.path.join(os.path.dirname(path),
                                           f"o4_v2_rebake_{icao}.json"))
        STRADDLE[0] = 0
        print_rigidity(icao, rigidity_summary(rigidity_shares(placement, rebake, groups)))
        print(f"  bodies straddling two groups (one rigid mesh, two group zeros "
              f"possible): {STRADDLE[0]}")
        und = rigidity_summary(rigidity_shares(placement, rebake, groups, strict=True)
                               )["groups_undeclared"]
        print(f"  strict (only the object stage's own-seat marker and a deck warp "
              f"declare): groups spread > 0.01 m {len(und[0.01])}; > 0.5 m {len(und[0.5])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
