"""The drawn gate's WALL-FACE layer (#2356; spec ``wall-cut-20261201.md``
sections 1, 3, 7; owner RULINGS 2026-12-01b): seen from inside a cut, does
the drawn ground stand in front of the face a pack object draws?

Every ``structure_rim`` ring of the patch near a ``--site`` is walked every
``STATION_M``; a vertical plane square to the rim cuts the drawn mesh and
the written pack's solids (OBJ8 at rest), and the object's wall there -- a
near-vertical face within ``REACH_M`` of the rim whose foot reaches the
lower half of the drop -- is read:

* ``hidden_cm``  the height of the wall's inside face behind ground at the
  face itself (bar: the pavement visibility bar, 5 cm);
* ``reach_m``    how far ground over the cut's visible floor stands in
  front of the face (bar: 2 s, ``s`` the tile DSF's vertex cell diagonal);
* ``outside_cm`` the ground 0.1 m outside the wall's outside face less its
  level 1 m further out (bar 5 cm, where the wall is at least 3 s thick).

A rim with no pack face is the class's own bank, not this law: no row.  A
site with no row adds no layer to the report.  ``read_walls`` / ``measure``
read one section (o, d) and reproduce the spec's tables on given lines.
"""
from __future__ import annotations

import math
import os
import tempfile
import xml.etree.ElementTree as ET

import drawn_site as ds
import numpy as np
import shapely
from drawn_site import PAVEMENT_BAR_M

__all__ = ["cell_diagonal_m", "section", "profile", "read_walls", "measure",
           "patch_rims", "site_rows", "wall_layer", "layer_for_gate", "moved", "layer_lines"]

#: a cut every this far along a rim (spec section 7, L1)
STATION_M = 3.0
#: a wall's inside face stands this close to the rim, in plan
REACH_M = 2.5
#: no cut this close to a rim corner that turns more than ``CORNER_DEG``
CORNER_M, CORNER_DEG = 1.0, 30.0
#: the section's half length, and the terrain step along it
HALF_M, STEP_M = 9.0, 0.01
#: a cut shallower than this, a wall lower than this, is none
MIN_DROP_M, MIN_WALL_M = 0.3, 0.15
#: ground this far over the visible floor is ground in front of the face
OVER_M = 0.03
#: a floor falls across no steeper than this (a road's crossfall); the ground
#: at the face is read over the floor's own line, carried to it
CROSS_MAX = 0.03


def cell_diagonal_m(lat):
    """``s``: the vertex cell diagonal of a level 6 DSF pool (section 3)."""
    return 111320.0 / (2 ** 6 * 65535) * math.hypot(1.0, math.cos(math.radians(lat)))


# -- one section ------------------------------------------------------------

def section(tris, o, d):
    """Segments ``(k, 2, 2)`` of ``(s, z)`` where the vertical plane through
    ``o`` along the unit ``d`` cuts the triangles ``(m, 3, 3)`` (e, n, z)."""
    o, d = np.asarray(o, float), np.asarray(d, float)
    rel = tris[:, :, :2] - o
    side, s, z = rel @ np.array([-d[1], d[0]]), rel @ d, tris[:, :, 2]
    segs = []
    for i in np.flatnonzero((side.min(1) <= 0) & (side.max(1) > 0)):
        pts = []
        for a, b in ((0, 1), (1, 2), (2, 0)):
            sa, sb = side[i, a], side[i, b]
            if (sa <= 0 < sb) or (sb <= 0 < sa):
                t = sa / (sa - sb)
                pts.append((s[i, a] + t * (s[i, b] - s[i, a]),
                            z[i, a] + t * (z[i, b] - z[i, a])))
        if len(pts) == 2:
            segs.append(sorted(pts))
    segs = np.asarray(segs, float).reshape(-1, 2, 2)
    if len(segs):
        _u, ix = np.unique(np.round(segs.reshape(-1, 4), 3), axis=0, return_index=True)
        segs = segs[np.sort(ix)]
    return segs


def profile(tris, o, d, s0, s1):
    """The drawn ground along the section every ``STEP_M``: ``(s, z)``."""
    ss = np.round(np.arange(s0, s1 + 1e-9, STEP_M), 4)
    zz = np.full(ss.shape, np.nan)
    for lo, hi in section(tris, o, d):
        if hi[0] - lo[0] < 1e-9:
            continue
        m = (ss >= lo[0] - 1e-9) & (ss <= hi[0] + 1e-9)
        zz[m] = lo[1] + (ss[m] - lo[0]) / (hi[0] - lo[0]) * (hi[1] - lo[1])
    return ss, zz


def _faces(segs, min_h=MIN_WALL_M, lean=0.35):
    """Near-vertical faces of a section: ``(s, z low, z high)``."""
    steep = [(s, z) for s, z in ((sg[:, 0], np.sort(sg[:, 1])) for sg in segs)
             if z[1] - z[0] >= 0.05 and abs(s[1] - s[0]) <= lean * (z[1] - z[0])]
    out = []
    for s, z in sorted(steep, key=lambda q: q[0].mean()):
        if out and abs(out[-1][0] - s.mean()) < 0.04:
            out[-1] = (out[-1][0], min(out[-1][1], z[0]), max(out[-1][2], z[1]))
        else:
            out.append((float(s.mean()), float(z[0]), float(z[1])))
    return [f for f in out if f[2] - f[1] >= min_h]


def _walk_cap(segs, start, top, sign):
    """The outer end of the level cap that leaves the face's top."""
    s_out, grew = start, True
    while grew:
        grew = False
        for sg in segs:
            if np.abs(sg[:, 1] - top).max() < 0.08:
                a, b = sorted(sg[:, 0], key=lambda x: -sign * x)
                if abs(a - s_out) < 0.03 and sign * (s_out - b) > 0.005:
                    s_out, grew = float(b), True
    return s_out


def _without_furniture(group, segs, sign):
    """``group`` less the faces standing ON a wall's cap (a railing): their
    foot is in the wall's upper half, inside the cap's width."""
    inner = max((f for f in group), key=lambda f: (-round(f[1], 1), sign * f[0]))
    cap = _walk_cap(segs, inner[0], inner[2], sign)
    if abs(cap - inner[0]) < 0.05:
        return group
    return [f for f in group if f is inner or f[1] < (inner[1] + inner[2]) / 2
            or sign * (f[0] - cap) < 0.02 or sign * (f[0] - inner[0]) > 0.04]


def read_walls(ss, zz, segs, min_h=1.0, join=2.6, min_drop=0.8, sign=0):
    """The walls of a section: groups of faces with the cut on ONE side (the
    side ``sign``, when given)."""
    groups = []
    for f in _faces(segs):
        if groups and f[0] - groups[-1][-1][0] <= join:
            groups[-1].append(f)
        else:
            groups.append([f])
    out = []
    for g in groups:
        lo, hi = g[0][0], g[-1][0]
        a, b = (ss > lo - 3.0) & (ss < lo - 1.5), (ss > hi + 1.5) & (ss < hi + 3.0)
        a, b = a & ~np.isnan(zz), b & ~np.isnan(zz)
        if not a.any() or not b.any():
            continue
        fall = float(np.median(zz[a]) - np.median(zz[b]))
        sg = 1 if fall > 0 else -1
        if abs(fall) < min_drop or (sign and sg != sign):
            continue
        g = _without_furniture(g, segs, sg)
        tall = [f for f in g if f[2] - f[1] >= min_h]
        if not tall:
            continue
        inner = max(tall, key=lambda f: sg * f[0])
        near = [f for f in g if abs(f[0] - inner[0]) <= 0.5]   # a plinth, a batter
        outer = min(g, key=lambda f: sg * f[0])
        out.append({"sign": sg, "s_top": inner[0], "s_in": max((f[0] for f in near),
                                                               key=lambda s: sg * s),
                    "foot": min(f[1] for f in near), "top": max(f[2] for f in g),
                    "s_outer": outer[0] if abs(outer[0] - inner[0]) > 0.04 else None})
    return out


def _leaning(segs, w, vis):
    """``z -> s`` of a LEANING inside face between its visible foot and its
    top, or None for an upright one (``s_in`` is the face)."""
    sg, up = w["sign"], segs[:, :, 1].argsort(axis=1)
    lo, hi = (np.take_along_axis(segs, up[:, k:k + 1, None], 1)[:, 0] for k in (0, 1))
    run, rise = np.abs(hi[:, 0] - lo[:, 0]), hi[:, 1] - lo[:, 1]
    near = (run <= 0.35 * rise) & (rise >= 0.05) & (hi[:, 1] > vis) & (
        np.abs((lo[:, 0] + hi[:, 0]) / 2 - w["s_top"]) <= 0.5)
    if not near.any() or run[near].max() <= 0.05:
        return None
    lo, hi = lo[near], hi[near]

    def at(z):
        f = (z - lo[:, 1]) / (hi[:, 1] - lo[:, 1])
        s = (lo[:, 0] + f * (hi[:, 0] - lo[:, 0]))[(f >= -1e-9) & (f <= 1 + 1e-9)]
        return float(sg * (sg * s).max()) if len(s) else w["s_in"]
    return at


def _floor_line(r, z, floor):
    """``r -> z`` of the cut's floor: the line it falls across on, or level at
    ``floor`` where what stands before the face is no plane of a crossfall."""
    m = (r > 0.5) & (r < 4.0)
    if m.sum() > 2:
        k, c = np.polyfit(r[m], z[m], 1)
        if abs(k) <= CROSS_MAX and np.abs(k * r[m] + c - z[m]).max() <= OVER_M:
            return lambda x: np.maximum(k * np.asarray(x, float) + c, floor)
    return lambda x: np.full(np.shape(x), floor)


def measure(ss, zz, segs, w):
    """The readings of one wall of :func:`read_walls` (module doc), or None
    where the drawn mesh does not cover it."""
    sg = w["sign"]
    s_out = (w["s_outer"] if w["s_outer"] is not None
             else _walk_cap(segs, w["s_top"], w["top"], sg))
    rel, ok = sg * (ss - w["s_in"]), ~np.isnan(zz)
    order = np.argsort(rel[ok])
    r, z = rel[ok][order], zz[ok][order]
    r_out = sg * (s_out - w["s_in"])
    band = (r > 0) & (r < 4.0)
    far = (r < r_out - 1.0) & (r > r_out - 2.5)
    if not band.any() or not far.any():
        return None

    def ground(x):
        return float(np.interp(x, r, z))
    floor, level = float(z[band].min()), float(np.median(z[far]))
    base = _floor_line(r, z, floor)
    vis = max(w["foot"], float(base(0.0)))
    inside = r > 0
    over = z[inside] > np.maximum(w["foot"], base(r[inside])) + OVER_M
    k = len(over) if over.all() else int(np.argmin(over))
    low = np.flatnonzero((r > r_out - 4.0) & (r < 4.0)
                         & (z <= floor + max(0.03, 0.02 * (level - floor))))
    at_face = ground(0.005)
    hidden = max(0.0, min(at_face, w["top"]) - vis)
    reach, thick = float(r[inside][k - 1]) if k else 0.0, abs(s_out - w["s_top"])
    face = _leaning(segs, w, vis)
    if face is not None:
        # each level of the face is in front of the ground, or hidden, at its
        # OWN place; the thickness is the least, at any level
        zs = np.linspace(vis, max(min(w["top"], level), vis + 0.01), 201)
        f = np.array([sg * (face(q) - w["s_in"]) for q in zs])
        # (the ground is sampled every STEP_M: nothing nearer the face is read)
        hidden = float(np.mean([ground(a + STEP_M) > q + 1e-3
                                for a, q in zip(f, zs, strict=True)]) * (zs[-1] - zs[0]))
        seen = (z > np.maximum(w["foot"], base(r)) + OVER_M) & (r < 4.0) & (r > f.min())
        ahead = r[seen] - np.interp(z[seen], zs, f)
        reach, thick = float(max(ahead.max(initial=0.0), 0.0)), float(max(0.0, (f - r_out).min()))
    return {"inside": sg, "s_in": w["s_in"], "s_out": s_out, "foot": vis,
            "true_foot": w["foot"], "top": w["top"], "height_m": w["top"] - vis,
            "thick_m": thick, "floor_m": floor, "outside_m": level,
            "ground_at_face_m": at_face,
            "hidden_cm": 100.0 * hidden, "reach_m": reach,
            "slope_bottom_m": float(r[low[0]]) if len(low) else float("nan"),
            "outside_cm": 100.0 * (ground(r_out - 0.1) - ground(r_out - 1.1))}


# -- a site: cuts square to the patch's rims --------------------------------

def patch_rims(patch_path):
    """The patch's ``structure_rim`` ways as ``[(lat, lon), ...]``."""
    nodes, refs = {}, []
    for _ev, el in ET.iterparse(patch_path):
        if el.tag == "node":
            nodes[el.get("id")] = (float(el.get("lat")), float(el.get("lon")))
        elif el.tag == "way":
            if any(t.get("k") == "o4_feature" and t.get("v") == "structure_rim"
                   for t in el.findall("tag")):
                refs.append([n.get("ref") for n in el.findall("nd")])
            el.clear()
    return [[nodes[i] for i in ids if i in nodes] for ids in refs]


def _stations(ring):
    """``(point, unit normal into the cut)`` every ``STATION_M`` of a closed
    ring ``(n, 2)``, off its corners."""
    step = np.diff(ring, axis=0)
    ring = ring[np.r_[True, np.hypot(step[:, 0], step[:, 1]) > 1e-6]]
    if len(ring) < 4:
        return
    poly = shapely.Polygon(ring)
    seg = np.diff(ring, axis=0)
    length = np.hypot(seg[:, 0], seg[:, 1])
    unit = seg / length[:, None]
    arc = np.r_[0.0, np.cumsum(length)]
    turn = [abs((math.atan2(*(unit[i][::-1])) - math.atan2(*(unit[i - 1][::-1])) + math.pi)
                % (2 * math.pi) - math.pi) for i in range(len(unit))]
    corners = arc[:-1][np.array(turn) > math.radians(CORNER_DEG)]
    for at in np.arange(STATION_M / 2, arc[-1], STATION_M):
        gap = np.abs(corners - at)
        if len(gap) and min(gap.min(), (arc[-1] - gap).min()) < CORNER_M:
            continue
        i = int(np.searchsorted(arc, at, side="right")) - 1
        p = ring[i] + unit[i] * (at - arc[i])
        n = np.array([-unit[i][1], unit[i][0]])
        if not poly.contains(shapely.Point(p + 0.05 * n)):
            n = -n
        yield p, n


def _near(tris, p, r):
    lo, hi = tris[:, :, :2].min(1), tris[:, :, :2].max(1)
    return tris[((lo <= p + r) & (hi >= p - r)).all(1)]


def site_rows(rims, frame, radius_m, ground, solids):
    """Every walled station of ``rims`` (lat/lon rings) within ``radius_m``
    of the frame's origin: a measured row each."""
    cell = cell_diagonal_m(frame.lat0)
    out = []
    for k, rim in enumerate(rims):
        ring = np.column_stack(frame.enter([q[0] for q in rim], [q[1] for q in rim]))
        for p, n in _stations(ring):
            if math.hypot(*p) > radius_m:
                continue
            row = _station_row(p, n, ground, solids)
            if row is None:
                continue
            lat, lon = frame.leave(*(p + n * row["s_in"]))
            out.append(_judged(dict(row, rim=k, lat=float(lat), lon=float(lon)), cell))
    return out


def _station_row(p, n, ground, solids):
    near = _near(solids, p, REACH_M + 2.6)
    segs = section(near, p, n) if len(near) else ()
    if not len(segs):
        return None
    ss, zz = profile(_near(ground, p, HALF_M + 1.0), p, n, -HALF_M, HALF_M)
    best = None
    for w in read_walls(ss, zz, segs, MIN_WALL_M, min_drop=MIN_DROP_M, sign=1):
        if abs(w["s_in"]) > REACH_M or (best and abs(w["s_in"]) >= abs(best["s_in"])):
            continue
        m = measure(ss, zz, segs, w)
        if m and m["foot"] <= (m["floor_m"] + m["outside_m"]) / 2:
            best = m
    return best


def _judged(row, cell):
    """``row`` with its fails against the law's three drawn bars."""
    fails = []
    if row["hidden_cm"] > 100 * PAVEMENT_BAR_M:
        fails.append(f"{row['hidden_cm']:.0f} cm of the face hidden")
    if row["reach_m"] > 2 * cell:
        fails.append(f"ground reaches {row['reach_m']:.2f} m into the cut")
    if row["thick_m"] >= 3 * cell and abs(row["outside_cm"]) > 100 * PAVEMENT_BAR_M:
        fails.append(f"outside ground {row['outside_cm']:+.0f} cm at the wall")
    row = {k: round(v, 7 if k in ("lat", "lon") else 3) if isinstance(v, float) else v
           for k, v in row.items()}
    return dict(row, fails=fails, verdict="FAIL" if fails else "PASS")


# -- the gate's layer --------------------------------------------------------

def _solids(picked, frame, sampler_z, radius_m):
    """The solid triangles of the picked rows, placed, within ``radius_m``."""
    out = [np.zeros((0, 3, 3))]
    for q in picked:
        p = q["p"]
        z = sampler_z(getattr(p, "ground_lon", p.lon), getattr(p, "ground_lat", p.lat))
        if math.isnan(z) and p.kind != "OBJECT_MSL":
            continue
        e, n = frame.enter(p.lat, p.lon)
        v = ds.placed_vertices(q["g"], float(e), float(n), p.heading_deg, ds.row_base(p, z))
        out.append(_near(v[q["g"].solid], np.zeros(2), radius_m))
    return np.concatenate(out)


def wall_layer(sites, rims, ground_ll, rows, res, sampler_z):
    """The layer over ``sites`` (``(name, lat, lon, r)``), or None where no
    rim near a site carries a pack face.  ``ground_ll`` the drawn triangles
    ``(m, 3, 3)`` (lon, lat, z); ``rows`` / ``res`` the written pack's rows
    and resources (``drawn_site.pack_rows`` / ``Resources``)."""
    out = []
    for name, lat, lon, r in sites:
        frame, site = ds.Frame(lat, lon), ds.Site(name, lat, lon, r)
        e, n = frame.enter(ground_ll[:, :, 1], ground_ll[:, :, 0])
        ground = _near(np.stack([e, n, ground_ll[:, :, 2]], axis=2), np.zeros(2), r + 30.0)
        here = [rim for rim in rims if len(rim) > 3
                and any(math.hypot(*frame.enter(*q)) <= r + 30.0 for q in rim)]
        if not here:
            continue
        picked = ds.select(rows, [site], [], {site: frame}, res, 3000.0)
        got = site_rows(here, frame, r, ground, _solids(picked, frame, sampler_z, r + 10.0))
        if not got:
            continue
        hid = np.array([w["hidden_cm"] for w in got])
        out.append({"site": name, "lat": lat, "lon": lon, "cuts": len(got),
                    "failed": sum(w["verdict"] == "FAIL" for w in got),
                    "hidden_median_cm": round(float(np.median(hid)), 1),
                    "hidden_max_cm": round(float(hid.max()), 1),
                    "reach_max_m": max(w["reach_m"] for w in got), "rows": got,
                    "verdict": "FAIL" if any(w["fails"] for w in got) else "PASS"})
    if not out:
        return None
    return {"sites": out, "failed": sum(s["failed"] for s in out),
            "verdict": "FAIL" if any(s["verdict"] == "FAIL" for s in out) else "PASS"}


def layer_for_gate(args, rep, sites, sampler, tile):
    """The layer for ``drawn_gate.gate``: the written pack's rows over the
    gate's own drawn mesh; None when no rim of the patch is near a site."""
    import O4_File_Names as FNAMES
    rims = patch_rims(rep["patch"])
    reach = [(lat, lon, r + 30.0) for _n, lat, lon, r in sites]
    if not any(math.hypot(*ds.Frame(lat, lon).enter(*q)) <= r
               for rim in rims for q in rim for lat, lon, r in reach):
        return None
    root, why = rep["objects"].get("pack_root"), rep["objects"].get("why", "")
    if not root or "no --pack-copy" in why:
        return {"verdict": "NOT MEASURED", "sites": [], "failed": 0,
                "why": why or "no written pack read"}
    res = ds.Resources(os.path.dirname(args.custom_scenery.rstrip("/")),
                       FNAMES.airport_mod_cache_root(), {})
    with tempfile.TemporaryDirectory() as work:
        rows = ds.pack_rows(root, {tile}, work, ds.dsftool())
    return wall_layer(sites, rims, sampler._vertices[sampler._triangles], rows, res,
                      lambda x, y: _z(sampler, x, y))


def _z(sampler, lon, lat):
    z = sampler.elevation_at_or_none(lat, lon)
    return float("nan") if z is None else z


def moved(layer, base, tol_m):
    """Sites worse than the control's layer ``base`` (one without the layer
    is no control): more failing cuts, or a face hidden or ground reaching
    ``tol_m`` further."""
    out = []
    was = {s["site"]: s for s in (base or {}).get("sites", ())}
    for s in layer["sites"] if layer else ():
        b = was.get(s["site"])
        if s["verdict"] == "FAIL" and b and (
                s["failed"] > b["failed"]
                or s["hidden_max_cm"] > b["hidden_max_cm"] + 100 * tol_m
                or s["reach_max_m"] > b["reach_max_m"] + tol_m):
            out.append(f"walls {s['site']}: {b['failed']} -> {s['failed']} cuts FAIL, hidden "
                       f"{b['hidden_max_cm']} -> {s['hidden_max_cm']} cm, reach "
                       f"{b['reach_max_m']} -> {s['reach_max_m']} m")
    return out


def layer_lines(layer, top):
    """The layer's printed lines."""
    out = [f"  walls {layer['verdict']}: " + (layer.get("why") or
           f"{layer['failed']} wall cut(s) over the bars (hidden "
           f"{100 * PAVEMENT_BAR_M:.0f} cm, reach 2 s, outside "
           f"{100 * PAVEMENT_BAR_M:.0f} cm)")]
    for s in layer["sites"]:
        out.append(f"     {s['verdict']} {s['site']}: {s['failed']} of {s['cuts']} cuts; "
                   f"hidden median {s['hidden_median_cm']:.0f} max {s['hidden_max_cm']:.0f} "
                   f"cm; reach max {s['reach_max_m']:.2f} m")
        for w in sorted((w for w in s["rows"] if w["fails"]),
                        key=lambda w: -w["hidden_cm"])[:top]:
            out.append(f"       @{w['lat']:.6f},{w['lon']:.6f} wall {w['thick_m']:.2f} m "
                       f"thick {w['height_m']:.2f} m tall: {'; '.join(w['fails'])}")
    return out
