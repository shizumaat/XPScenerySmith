#!/usr/bin/env python3
"""THE GROUP CENSUS (owner RULINGS 2026-12-02a; spec
``findings/grouping-20261202/SPEC-grouping.md`` stage 0): the footprint
view's groups (``auto_patch_v2/airport/footprint_view``), and what seating
each group on ONE zero would do to the standing parts against today's seat.

Promoted from the scout's ``fg.py`` (the view, now the engine's own module)
and ``cmp.py`` (the seat emulation).  Two entries:

    venv/bin/python tools/group_census.py view PLAN.json [--rings] [--top N]
        the view of a rebake plan's units: the ``[groups]`` line and the
        largest groups (span, parts, files, anchors).  ``--rings`` opens
        the pack's files to read the closed wall rings, as the load does.

    venv/bin/python tools/v2_rebake_replay.py plan PLAN.json MESH --graded G
        --sampler graded --mesh-also airport --tile LAT LON --runs 1
        --groups OUT.json
        today's object stage replayed, then :func:`seat_census` on its
        bodies: per arm (``view``: the view as the load reads it;
        ``proto``: the view without the closed-wall-ring class, the scout's
        rule B) the spec's accuracy row -- standing parts (``|base y|`` <=
        ``split_bar_m``) more than ``split_bar_m`` off the ground today and
        under one zero per (group, anchor), afloat, worse, newly afloat,
        better -- and the share line (TORN today, PARTED).

THE EMULATION (the scout's, kept): a part's error is ``zero + y - ground``
over its LOW feet (within ``split_tol_m`` of its lowest); today's zero is
the body its foot lies in.  A share of a group in one anchor frame keeps the
majority zero today's bodies gave it when that zero is its own (at least
half the frame's parts on it are in the share), else it reads its own
ground: ``foot_planes.ground_plane`` for a share of several files, the
generic anchor (median within ``split_tol_m``, else the low side) for one
-- kept whole on today's zero within ``split_bar_m`` (19j).  The special
seats (deck, basin, plate, line segment, MSL row, warp, tilt, isolated) and
free lines keep today's seat in both arms.  Reads only, writes OUT.json.
"""
from __future__ import annotations

# The console is UTF-8 before anything prints (#171, #125): ONE derivation
# site, ``src/O4_Console_Encoding.py``.  Twin: ``tests/test_console_encoding.py``.
import os as _o4os  # noqa: E402
import sys as _o4sys  # noqa: E402

_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console  # noqa: E402

_o4console.configure_console_streams()

import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import typing as _t  # noqa: E402

import numpy as np  # noqa: E402

#: the body classes that keep a seat of their own (deck, basin, plate, line)
SPECIAL = ("line_segment", "deck", "basin", "plate_only")
#: a zero is one zero within this (metres): the bodies' zeros are written
#: to the centimetre
SAME_ZERO_M = 0.02
#: a part is worse / better when its error moves by more than this (metres)
MOVE_M = 0.05


def _law_numbers(law) -> tuple[float, float]:
    """``(split_bar_m, split_tol_m)`` -- the bar a standing part is judged
    at (19j) and the band its low feet are read in (11e)."""
    st = law.tables.structures
    return float(st.placement.split_bar_m), float(st.placement.split_tol_m)


def low_feet(plan, tol: float) -> tuple[list, list]:
    """Every part's LOW feet ``(lat, lon, y)`` and their owners ``(member,
    unit, part)``, in plan order."""
    feet, own = [], []
    for u in plan.units:
        for m in u.members:
            for p in m.parts:
                lw = min((f[2] for f in p.feet), default=0.0)
                for la, lo, y in p.feet:
                    if y <= lw + tol:
                        feet.append((la, lo, y))
                        own.append((m, u, p))
    return feet, own


def ground_at(surface, feet: _t.Sequence[tuple]) -> np.ndarray:
    """The replay's own surface under ``feet`` (NaN where it reads none)."""
    many = getattr(surface, "many", None)
    lat = [f[0] for f in feet]
    lon = [f[1] for f in feet]
    g = many(lat, lon) if many else [surface(a, b) for a, b in zip(lat, lon, strict=False)]
    return np.array([math.nan if q is None else float(q) for q in g], dtype=float)


def _body_index(splits) -> dict:
    """``(placement id, component) -> [body record]`` over today's bodies."""
    out: dict = {}
    for s in splits:
        for b in s.bodies:
            if b.anchor.surface_z is None:
                continue
            z = b.anchor.surface_z - b.anchor.y_zero + (b.lift_m or 0.0)
            warp = {v: q for w in b.warp if w[0] == "line" for v, _c, q in w[1]}
            tv = {int(i) for t in b.tris for i in t}
            special = (b.body_class in SPECIAL or b.msl_z is not None or bool(b.warp)
                       or b.band is not None
                       or (b.seat is not None and getattr(b.seat, "applied", False))
                       or bool(b.anchor.isolated))
            for c in b.components:
                out.setdefault((s.placement_id, c), []).append(
                    (z, warp, tv, c in b.cut_components, b.body_id, str(b.anchor.reason),
                     special, b.body_class))
    return out


class _Geo:
    """A member's authored vertices in metres about its anchor, by
    component -- to tell which of a component's bodies holds a foot."""

    def __init__(self) -> None:
        self._memo: dict = {}

    def vertex(self, m, u, p, la: float, lo: float) -> "int | None":
        from auto_patch_v2.airport import obj8_memo
        from auto_patch_v2.airport.placement_cut import authored_latlon, pristine_path
        from scipy.spatial import cKDTree
        if m.id not in self._memo:
            g = obj8_memo.parse(pristine_path(m))
            vc = np.full(len(g.vertices), -1)
            for ci, c in enumerate(obj8_memo.components(g)):
                vc[np.unique(np.asarray(c.tris))] = ci
            ll = np.array([authored_latlon(float(x), float(z), u.anchor[0], u.anchor[1],
                                           m.heading_deg) for x, z in g.vertices[:, [0, 2]]])
            k = math.cos(math.radians(u.anchor[0]))
            xy = np.column_stack(((ll[:, 0] - u.anchor[0]) * 111132.0,
                                  (ll[:, 1] - u.anchor[1]) * 111320.0 * k))
            self._memo[m.id] = (cKDTree(xy), vc, k)
        tree, vc, k = self._memo[m.id]
        d, ix = tree.query([(la - u.anchor[0]) * 111132.0, (lo - u.anchor[1]) * 111320.0 * k],
                           k=16, distance_upper_bound=0.5)
        return next((int(j) for q, j in zip(d, ix, strict=False)
                     if q < 0.5 and vc[j] == p.comp), None)


def today(splits, feet, own, ground, bar: float) -> dict:
    """``pid -> [min err, max err, (placement, body), zero, why, standing,
    special, class]`` under today's bodies."""
    bodies = _body_index(splits)
    geo = _Geo()
    out: dict = {}
    for i, ((la, lo, y), (m, u, p)) in enumerate(zip(feet, own, strict=False)):
        bl = bodies.get((m.id, p.comp))
        if bl is None:
            continue
        z, warp, _tv, _cut, bid, why, sp, cl = bl[0]
        dd = 0.0
        if len(bl) > 1 or warp:
            v = geo.vertex(m, u, p, la, lo)
            if v is not None:
                for zz, ww, tv, cut, bb, wy, ss, cc in bl:
                    if cut or v in tv:
                        z, dd, bid, why, sp, cl = zz, ww.get(v, 0.0), bb, wy, ss, cc
                        break
        e = z + y + dd - ground[i]
        if math.isnan(e):
            continue
        o = out.get(p.pid)
        standing = abs(float(p.base_y)) <= bar
        out[p.pid] = ([e, e, (m.id, bid), z, why, standing, sp, cl] if o is None
                      else [min(o[0], e), max(o[1], e)] + o[2:])
    return out


def _generic(cand: list, files: set, tol: float) -> "float | None":
    """A share's own ground: ``foot_planes.ground_plane`` over several
    files' feet, the generic anchor (median within ``tol``, else the low
    side, 11e (2)) over one file's."""
    from auto_patch_v2.geom.foot_planes import ground_plane
    c = sorted(cand)
    if not c:
        return None
    if len(files) > 1:
        return ground_plane(c)
    med = c[len(c) // 2]
    return med if max(med - c[0], c[-1] - med) <= tol else c[0]


def one_zero(gid: dict, feet, own, ground, td: dict, bar: float, tol: float
             ) -> tuple[dict, dict]:
    """THE ARM: one zero per (group, anchor frame) share (module doc).
    Returns the parts' rows as :func:`today`'s plus the zero's source, and
    each share's record."""
    frame = {p.pid: str(u.id) for _m, u, p in own}
    share: dict = collections.defaultdict(list)
    zc: collections.Counter = collections.Counter()
    for pid, t in td.items():
        if t[6]:
            continue
        zc[(frame[pid], round(t[3], 2))] += 1
        k = gid.get(pid, -1)
        if k >= 0:
            share[(k, frame[pid])].append(pid)
    cand: dict = collections.defaultdict(list)
    files: dict = collections.defaultdict(set)
    for i, ((_la, _lo, y), (m, u, p)) in enumerate(zip(feet, own, strict=False)):
        t = td.get(p.pid)
        k = gid.get(p.pid, -1)
        if t is None or t[6] or k < 0 or math.isnan(ground[i]):
            continue
        cand[(k, str(u.id))].append(ground[i] - y)
        files[(k, str(u.id))].add(m.id)
    zero, meta = {}, {}
    for key, pids in share.items():
        zs = sorted(td[q][3] for q in pids)
        zm = zs[len(zs) // 2]
        n_in = sum(abs(z - zm) <= SAME_ZERO_M for z in zs)
        n_all = sum(c for (f, z), c in zc.items() if f == key[1] and abs(z - zm) <= SAME_ZERO_M)
        if 2 * n_in >= n_all:
            zero[key] = (zm, "own zero")
        else:
            zg = _generic(cand.get(key, []), files[key], tol)
            zero[key] = ((zm, "no ground read") if zg is None else
                         (zm, "kept whole (19j)") if abs(zg - zm) <= bar else
                         (zg, "own ground"))
        meta[key] = dict(parts=len(pids), spread=zs[-1] - zs[0],
                         off=sum(abs(z - zm) > bar for z in zs), zm=zm, src=zero[key][1],
                         z=zero[key][0])
    out: dict = {}
    for i, ((_la, _lo, y), (_m, u, p)) in enumerate(zip(feet, own, strict=False)):
        t = td.get(p.pid)
        if t is None:
            continue
        k = gid.get(p.pid, -1)
        if t[6] or k < 0:
            out[p.pid] = list(t) + ["kept"]
            continue
        z, src = zero[(k, str(u.id))]
        e = z + y - ground[i]
        if math.isnan(e):
            continue
        o = out.get(p.pid)
        out[p.pid] = ([e, e, (k, str(u.id)), z, t[4], t[5], t[6], t[7], src] if o is None
                      else [min(o[0], e), max(o[1], e)] + o[2:])
    return out, meta


def _w(t) -> float:
    return max(t[1], -t[0])


def table(td: dict, arm: dict, bar: float) -> dict:
    """The spec's accuracy row over the standing parts."""
    ks = [k for k in td if k in arm and td[k][5]]
    return dict(
        standing=len(ks),
        off_today=sum(_w(td[k]) > bar for k in ks),
        off_new=sum(_w(arm[k]) > bar for k in ks),
        afloat_today=sum(td[k][1] > bar for k in ks),
        afloat_new=sum(arm[k][1] > bar for k in ks),
        worse=sum(_w(arm[k]) > _w(td[k]) + MOVE_M and _w(arm[k]) > bar for k in ks),
        newly_afloat=sum(arm[k][1] > bar and td[k][1] <= bar for k in ks),
        better=sum(_w(arm[k]) < _w(td[k]) - MOVE_M and _w(td[k]) > bar for k in ks),
        ruled=sum(arm[k][-1] != "kept" for k in ks),
        moved=sum(abs(_w(arm[k]) - _w(td[k])) > SAME_ZERO_M for k in ks))


def shares(meta: dict, bar: float) -> dict:
    """TORN (today's zeros spread over the bar) and PARTED (rode another
    group's zero, own ground over the bar from it) shares."""
    torn = [m for m in meta.values() if m["spread"] > bar]
    parted = [m for m in meta.values() if m["src"] == "own ground"]
    return dict(shares=len(meta), torn=len(torn), torn_off=sum(m["off"] for m in torn),
                parted=len(parted), parted_parts=sum(m["parts"] for m in parted))


def _arms(plan, law) -> dict:
    """``arm -> (pid -> group id, view seconds, counts)``: the view as the
    load reads it, and without the closed-wall-ring class (rule B)."""
    from auto_patch_v2.airport import footprint_view as FV
    out = {}
    for name, shaped in (("view", _shaped(law)), ("proto", None)):
        v = FV.view(plan.units, law, shaped=shaped)
        out[name] = (v.group_of(), v.seconds, v.counts())
    return out


def _shaped(law):
    from auto_patch_v2.airport import footprint_view as FV
    from auto_patch_v2.airport import frame_entry as _fe
    from auto_patch_v2.airport.obj8 import ResourceCache
    return FV.shaped_by(ResourceCache(law.tables.structures.basin.min_solid_thickness_m,
                                      _fe.quantum(law)), law)


def seat_census(plan, splits, surface, law, out: str = "") -> dict:
    """THE CENSUS after a replayed object stage (``v2_rebake_replay plan
    --groups``): ``splits`` its ``SplitSet.splits``, ``surface`` the
    sampler it ran over.  Prints one row per arm; writes ``out``."""
    bar, tol = _law_numbers(law)
    feet, own = low_feet(plan, tol)
    ground = ground_at(surface, feet)
    td = today(splits, feet, own, ground, bar)
    rep: dict = {"icao": plan.icao, "split_bar_m": bar, "arms": {}}
    for name, (gid, secs, counts) in _arms(plan, law).items():
        t0 = time.perf_counter()
        arm, meta = one_zero(gid, feet, own, ground, td, bar, tol)
        row, sh = table(td, arm, bar), shares(meta, bar)
        rep["arms"][name] = dict(row=row, shares=sh, counts=counts, view_s=round(secs, 2),
                                 seat_s=round(time.perf_counter() - t0, 2))
        print("[group-census] %s %-5s %s" % (plan.icao, name,
                                             " ".join("%s %s" % kv for kv in row.items())))
        print("[group-census] %s %-5s groups %d; shares %d, TORN %d (%d parts off), "
              "PARTED %d (%d parts); view %.2f s"
              % (plan.icao, name, counts["groups"], sh["shares"], sh["torn"], sh["torn_off"],
                 sh["parted"], sh["parted_parts"], secs))
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, indent=1, sort_keys=True, default=lambda o: o.item())
        print("[group-census] ->", out)
    return rep


def _top(v, plan, n: int) -> list[str]:
    """The ``n`` groups of most parts: parts, solids, files, anchors, span."""
    from auto_patch_v2.airport import footprint_view as FV
    where = {p.pid: (m, u, p) for u in plan.units for m in u.members for p in m.parts}
    by: dict = collections.defaultdict(list)
    for q, g in zip(v.pids.tolist(), v.gids.tolist(), strict=False):
        if g != FV.FREE:
            by[g].append(where[q])
    rows = []
    for g, ps in sorted(by.items(), key=lambda kv: -len(kv[1]))[:n]:
        la = [p.box[0] for _m, _u, p in ps] + [p.box[2] for _m, _u, p in ps]
        lo = [p.box[1] for _m, _u, p in ps] + [p.box[3] for _m, _u, p in ps]
        k = math.cos(math.radians(float(np.mean(la))))
        span = math.hypot((max(la) - min(la)) * 111132.0, (max(lo) - min(lo)) * 111320.0 * k)
        files = collections.Counter(os.path.basename(m.resource) for m, _u, _p in ps)
        rows.append("  g%d: %d parts, %d files, %d anchors, span %.0f m, at %.5f,%.5f; %s"
                    % (g, len(ps), len({m.id for m, _u, _p in ps}), len({u.id for _m, u, _p in ps}),
                       span, float(np.mean(la)), float(np.mean(lo)),
                       ", ".join("%s x%d" % kv for kv in files.most_common(3))))
    return rows


def cmd_view(args: argparse.Namespace) -> int:
    """``view PLAN.json``: the ``[groups]`` line and the largest groups."""
    from auto_patch_v2.airport import footprint_view as FV
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.rebake import RebakePlan
    with open(args.plan, encoding="utf-8") as fh:
        plan = RebakePlan.from_json(fh.read())
    law = Law.for_airport(plan.icao)
    v = FV.view(plan.units, law, shaped=_shaped(law) if args.rings else None)
    print(FV.log_line(plan.icao, v))
    for line in _top(v, plan, args.top):
        print(line)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"icao": plan.icao, "counts": v.counts(), "seconds": v.seconds,
                       "groups": [[int(q), int(g)]
                                  for q, g in zip(v.pids, v.gids, strict=False)]}, fh)
    return 0


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("view", help="the footprint view of a rebake plan")
    v.add_argument("plan")
    v.add_argument("--rings", action="store_true",
                   help="open the pack's files to read the closed wall rings")
    v.add_argument("--top", type=int, default=5)
    v.add_argument("--json", default="")
    args = ap.parse_args(argv)
    return cmd_view(args)


if __name__ == "__main__":
    sys.exit(main())
