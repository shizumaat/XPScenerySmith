#!/usr/bin/env python3
"""THE GANTRY ADMISSION CENSUS (#2243, RULINGS 2026-11-30b/c): which rows of
the built airports' packs the engine's own ``gantry_seat.gantry_seats``
admits, and (one airport named) what its light rows do for it.

    venv/bin/python tools/gantry_census.py PATCHES_DIR [ICAO ...]
        [--mod-cache DIR] [--rows] [--json OUT]

Per airport: ``<ICAO>.graded.json`` (runway ends, design surface) and
``o4_v2_rebake_<ICAO>.json`` (pack, authored seats) beside each other under
PATCHES_DIR, and the pack's cached dump of the pristine tile DSF.
``sunk`` = ``OBJECT_AGL`` rows under 0 (the first witness), ``admitted`` =
the seats.  ``--rows`` also plans the pack's rows with and without the seats
(``placement_write.dump_rows``) and prints every MSL row that differs.

An airport that cannot be read is listed with its reason, never counted as
admitting none.  The ground is the graded interpolator's (the runway end's
off it), not the mesh: a light row's height near the 1 cm is the mesh's
question (``v2_rebake_replay.py plan``).  READ-ONLY: never runs DSFTool.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(_HERE), "src"), _HERE]

import O4_Console_Encoding as _o4console  # noqa: E402  (#171: UTF-8 console first)

_o4console.configure_console_streams()


def airports(patches: str) -> list[tuple[str, str]]:
    """``[(ICAO, folder)]`` of every graded surface under ``patches``."""
    return sorted((f[:-len(".graded.json")], dp)
                  for dp, _dn, fn in os.walk(patches) for f in fn
                  if f.endswith(".graded.json"))


def _surface(doc: dict, ends: list):
    from obj8_split_report import GradedInterpolator
    verts = doc["vertices"]
    interp = GradedInterpolator([[v[1], v[2]] for v in verts], [v[3] for v in verts])

    def at(la, lo):
        z = float(interp([la], [lo])[0])
        if math.isfinite(z):
            return z
        near = min(ends, key=lambda e: (e["lat"] - la) ** 2 + (e["lon"] - lo) ** 2)
        z = float(interp([near["lat"]], [near["lon"]])[0])
        return z if math.isfinite(z) else None
    return at


def read(icao: str, folder: str, mod_cache: str, rows: bool) -> dict:
    """One airport's census record; ``{"skip": reason}`` when unreadable."""
    from auto_patch_v2.airport import dsf as _dsf
    from auto_patch_v2.airport import gantry_seat as _gantry
    from auto_patch_v2.airport import ground_frame_riders as _gfr
    from auto_patch_v2.airport import placement_write as _pw
    from auto_patch_v2.airport.adapted_riders import authored_zeros
    from auto_patch_v2.airport.dsf_write import pristine_dsf_path
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.rebake import RebakePlan
    with open(os.path.join(folder, icao + ".graded.json"), encoding="utf-8") as fh:
        doc = json.load(fh)
    ends = (doc.get("provenance") or {}).get("runway_ends") or []
    if not ends:
        return {"skip": "no runway ends published"}
    plan_path = os.path.join(folder, f"o4_v2_rebake_{icao}.json")
    tile = re.fullmatch(r"([+-]\d\d)([+-]\d\d\d)", os.path.basename(folder))
    if not os.path.isfile(plan_path) or not tile:
        return {"skip": "no rebake plan"}
    with open(plan_path, encoding="utf-8") as fh:
        plan = RebakePlan.from_json(fh.read())
    root = plan.pack_root
    dsf = _dsf.dsf_path_in_pack(root, int(tile[1]), int(tile[2])) if root else ""
    if not dsf or not os.path.isfile(dsf):
        return {"skip": "its pack has no DSF on this tile"}
    text = _dsf.find_text_dump(mod_cache, os.path.basename(root), int(tile[1]),
                               int(tile[2]), pristine_dsf_path(dsf))
    if not text:
        return {"skip": "no cached dump of the pristine DSF"}
    dump = _dsf.read_dump(text)
    law = Law.for_airport(icao).tables
    placement, surface = law.structures.placement, _surface(doc, ends)
    rider = _gfr.law_of(placement)
    common = dict(reach_m=float(law.runway_ends.approach_reach_m),
                  heading_tol_deg=float(law.runway_ends.peer_parallel_deg))
    contact = float(law.structures.rebake.elevated_base_m)
    auth = getattr(plan, "authored_seats", ()) or ()
    seats = _gantry.gantry_seats(
        dump, surface, root, ends, contact_m=contact, law=rider,
        skip=_pw._seat.kept_rows(auth), authored=authored_zeros(auth), **common)
    out = {"pack": os.path.basename(root),
           "sunk": sum(p.kind == "OBJECT_AGL" and float(p.elevation or 0.0) < 0.0
                       for p in dump.placements),
           "admitted": [{"row": m.index, "def": m.resource, "lat": m.lat, "lon": m.lon,
                         "elevation": round(m.elevation, 3)} for m in seats]}
    if rows:
        def planned(gantry):
            _c, msl, _r, _n = _pw.dump_rows(
                dump, plan, types.SimpleNamespace(unit_seats=()), (), surface, root,
                tol_m=law.emit.design.hard_tol_m, elevated_m=contact, runway_ends=ends,
                approach_reach_m=common["reach_m"],
                approach_heading_deg=common["heading_tol_deg"],
                ground_rider_law=rider, gantry=gantry)
            return {m.index: m for m in msl}
        before, after = planned(()), planned(seats)
        out["moved"] = [
            {"row": i, "def": (after.get(i) or before[i]).resource,
             "before": round(before[i].elevation, 3) if i in before else None,
             "after": round(after[i].elevation, 3) if i in after else None}
            for i in sorted(set(before) | set(after))
            if i not in before or i not in after
            or abs(before[i].elevation - after[i].elevation) > 1e-3]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patches")
    ap.add_argument("icao", nargs="*")
    ap.add_argument("--mod-cache", default="Airport_mod_cache")
    ap.add_argument("--rows", action="store_true")
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)
    want = {i.upper() for i in args.icao}
    out: dict = {}
    for icao, folder in airports(args.patches):
        if want and icao.upper() not in want:
            continue
        try:
            rec = read(icao, folder, args.mod_cache, args.rows)
        except Exception as exc:                        # one bad airport
            rec = {"skip": f"{type(exc).__name__}: {exc}"}
        out[f"{icao}|{os.path.basename(folder)}"] = rec
        for s in rec.get("admitted", ()):
            print(f"{icao}: row {s['row']} {s['def']} at {s['lat']:.6f}, "
                  f"{s['lon']:.6f} -> zero {s['elevation']} m")
        for m in rec.get("moved", ()):
            print(f"    row {m['row']} {m['def']}: {m['before']} -> {m['after']}")
        if want and "skip" in rec:
            print(f"{icao}: NOT READ ({rec['skip']})")
    skipped: dict[str, int] = {}
    for rec in out.values():
        if "skip" in rec:
            skipped[rec["skip"]] = skipped.get(rec["skip"], 0) + 1
    read_ = [r for r in out.values() if "skip" not in r]
    print(f"TOTAL: {len(read_)} airport tiles read, {sum(r['sunk'] > 0 for r in read_)} "
          f"with a sunk row, {sum(bool(r['admitted']) for r in read_)} admitting; "
          f"{len(out) - len(read_)} not read")
    for why, n in sorted(skipped.items(), key=lambda kv: -kv[1]):
        print(f"    {n} {why}")
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(out, fh, indent=1, sort_keys=True)
    return 0 if read_ else 1


if __name__ == "__main__":
    sys.exit(main())
