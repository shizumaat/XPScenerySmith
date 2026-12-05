#!/usr/bin/env python3
"""THE UNIT LEVELS CENSUS (RULINGS 2026-11-25g; spec
``docs/specs/terminal-frontage-split-level-20261125.md`` §4.2, step 1):
every terminal-sized pack unit's two floors as
``auto_patch_v2/airport/unit_storey.unit_levels`` reads them, over capture
pickles, beside what today's readers minted.

Per unit: plan m2, ``air_y``, ``land_y``, rise, rung, ``g_air``, ``g_land``,
verdict, face length, frontage-band vertex count -- and TODAY: the upward
storey parts (``upper_storeys``, R1: ``R1``), the levels the map minted on
the unit's pads (``Registries.landings`` level records ``<pad>/p<k>``, their
``y``) and its storey shells (``PlanarMap.storey_shells``).  Then the three
reports of §4.2: (1) ``held`` counts by sign and rung; (2) every unit whose
reading differs from today's; (3) the identity airports' rows.
Reads only; builds nothing; one capture at a time.

    venv/bin/python tools/unit_levels_census.py CAP.pkl [CAP.pkl ...] [--json OUT]
    venv/bin/python tools/unit_levels_census.py --registered [--icao ICAO ...]

``--registered`` reads the newest capture per ICAO ``docs/frames.jsonl``
names that is still on disk (``tools/sunk_census.registered``).
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import O4_Console_Encoding as _o4console  # noqa: E402

_o4console.configure_console_streams()

#: the airports whose rows report (3) lists (spec §4.2 (3), §5 step 1)
IDENTITY = ("HECA", "KATL", "KBUF", "KEGE", "BIKF", "OMDB", "LGAV")
#: a minted level this far off the record's rise is a differing reading
_AGREE_M = 0.5


def _today(pm, airport, law, air, plans: dict) -> dict:
    """``{unit index: {"r1": bool, "minted": [y, ...]}}`` -- today's
    readers (module docstring) for the units in ``plans``."""
    from auto_patch_v2.airport.unit_storey import upper_storeys
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    r1 = {s.unit for s in upper_storeys(airport, law, air)}
    pads: dict = {}
    for f in pm.faces.values():
        xy = [pm.vertices[v].xy for v in pm.ring_vertices(f.ring)]
        if len(xy) >= 3:
            pads.setdefault(str(f.ref), []).append(Polygon(xy).buffer(0.0))
    minted: dict = {}
    for ref, rec in (getattr(pm.registries, "landings", {}) or {}).items():
        if rec.get("deck") is None and "/p" in str(ref) and rec.get("y") is not None:
            minted.setdefault(str(rec.get("block")), []).append(float(rec["y"]))
    shells = {str(i): sh for sh in (getattr(pm, "storey_shells", ()) or ())
              for i in sh.member_ids}
    units = airport.partition.units
    out = {}
    for ui, plan in plans.items():
        ys = []
        for block, yl in minted.items():
            P = unary_union(pads.get(block, []))
            if not P.is_empty and P.intersection(plan).area >= 0.25 * plan.area:
                ys.extend(yl)
        for m in units[ui].members:
            sh = shells.get(str(m.id))
            if sh is not None:
                b = float(sh.levels[sh.block])
                ys.extend(round(float(y) - b, 3) for k, y in enumerate(sh.levels) if k != sh.block)
                break
        out[ui] = {"r1": ui in r1, "minted": sorted(set(round(y, 2) for y in ys))}
    return out


def census(path: str) -> dict:
    """One capture's rows (module docstring)."""
    with open(path, "rb") as fh:
        return census_of(pickle.load(fh), path)


def census_of(cap: dict, path: str) -> dict:
    """:func:`census` of an unpickled capture ``cap``."""
    from auto_patch_v2.law import Law
    from auto_patch_v2.pipeline.frontage_publication import (
        frontage_levels,
        map_sides,
        terminal_frontage_records,
    )
    icao, airport, pm = cap["icao"], cap["airport"], cap["pm"]
    law = Law.for_airport(icao)
    if getattr(airport, "undersides", None) is None:
        # a capture older than the underside maps (RULINGS 2026-11-25m): rung
        # L0 reads them, derived as the build's pack stage derives them
        from auto_patch_v2.airport import frame_entry as _fe
        from auto_patch_v2.airport.obj8 import ResourceCache
        from auto_patch_v2.airport.unit_underside import attach_undersides
        if not any(getattr(c, "pids", None) for c in airport.clusters or ()):
            import dataclasses as _dc

            from auto_patch_v2.planar.cluster import clusters
            airport = _dc.replace(airport, clusters=tuple(clusters(airport, law)))
        airport, _w = attach_undersides(airport, law, ResourceCache(
            law.tables.structures.basin.min_solid_thickness_m, _fe.quantum(law)), cached=False)
    levels = frontage_levels(pm, law, airport)
    recs = terminal_frontage_records(pm, law, airport, levels)
    to_ll = airport.frame.transformers()[1]
    plans = {r.unit: r.plan for r in levels}
    air = map_sides(pm, law)[0]
    today = _today(pm, airport, law, air, plans)
    from auto_patch_v2.airport.unit_storey import carried_by, frontage_held
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    pads: dict = {}
    for f in pm.faces.values():
        pads.setdefault(str(f.ref), []).append(
            Polygon([pm.vertices[v].xy for v in pm.ring_vertices(f.ring)]).buffer(0.0))
    rows = []
    for r, rec in zip(levels, recs, strict=True):
        c = plans[r.unit].centroid
        lat, lon = to_ll(c.x, c.y)
        row = {**{k: v for k, v in rec.items() if k != "face_ll"},
               "lat": round(lat, 6), "lon": round(lon, 6), **today[r.unit],
               # step 2: whether the frontage law takes the record
               "frontage": bool(rec["block"] is not None and frontage_held(r, airport, law)
                                and carried_by(r, unary_union(pads[rec["block"]])))}
        rows.append(row)
    return {"icao": icao, "path": path, "rows": rows}


def differs(row: dict) -> bool:
    """Whether the record's reading differs from today's (report (2)):
    a second floor where today mints none, none where today mints one, or
    a minted level more than :data:`_AGREE_M` off the record's rise."""
    two = row["land_y"] is not None
    if not row["minted"]:
        return two and row["verdict"] == "held" or (two and not row["r1"] and row["rise"] > 0)
    if not two:
        return True
    return min(abs(y - row["rise"]) for y in row["minted"]) > _AGREE_M


def _clues(c: dict) -> str:
    return (f"air_planes {[a[0] for a in c.get('air_planes', [])][:4]} "
            f"span {c['face_span']} walls {len(c['retaining_walls'])} "
            f"fences {len(c['fences'])} upper_roads {len(c['upper_roads'])} "
            f"neighbours {len(c['neighbours'])}")


def _fmt(icao: str, r: dict) -> str:
    return (f"  {icao} {r['unit']:12s} {str(r['block']):11s} {r['plan_m2']:9.0f} m2  "
            f"air {r['air_y']:+6.2f} "
            f"land {'   -  ' if r['land_y'] is None else format(r['land_y'], '+6.2f')} "
            f"rise {r['rise']:+6.2f} {str(r['witness'] or '-'):12s} "
            f"L0 {r.get('l0')} g {r['g_air']}/{r['g_land']} {r['verdict']:11s} "
            f"face {r['face_m']:6.0f} m "
            f"band {r['band_vertices']:4d} lv {[lv['rise'] for lv in r['levels']]} "
            f"clues {_clues(r['clues'])}  today R1={'y' if r['r1'] else 'n'} "
            f"minted {r['minted']}  law {'TAKES' if r.get('frontage') else '-'}  "
            f"@{r['lat']},{r['lon']}")


def report(results: list[dict]) -> None:
    """The three §4.2 reports over ``results``."""
    print("\n(1) HELD by sign and rung")
    held: dict = {}
    for res in results:
        for r in res["rows"]:
            if r["verdict"] == "held":
                k = ("up" if r["rise"] > 0 else "down", r["witness"])
                held.setdefault(k, []).append(f"{res['icao']}:{r['unit']}")
    for k in sorted(held):
        print(f"  {k[0]:4s} {k[1]:12s} {len(held[k]):4d}  {' '.join(held[k])}")
    verdicts: dict = {}
    for res in results:
        for r in res["rows"]:
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
    print(f"  all verdicts: {verdicts}")
    print("\n(2) DIFFERS from today's readers")
    for res in results:
        for r in res["rows"]:
            if differs(r):
                print(_fmt(res["icao"], r))
    print("\n(3) IDENTITY airports")
    for res in results:
        if res["icao"] in IDENTITY:
            for r in res["rows"]:
                print(_fmt(res["icao"], r))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("captures", nargs="*")
    ap.add_argument("--registered", action="store_true")
    ap.add_argument("--icao", action="append", default=None)
    ap.add_argument("--json", default=None, help="write every row here")
    a = ap.parse_args(argv)
    from sunk_census import registered
    paths = list(a.captures) + (registered(set(a.icao) if a.icao else None)
                                if a.registered else [])
    results = []
    for path in paths:
        t = time.time()
        try:
            res = census(path)
        except Exception as e:  # noqa: BLE001 -- a stale capture is reported, never fatal
            print(f"== {path}: UNREAD ({type(e).__name__}: {e})")
            continue
        print(f"== {res['icao']} {path}: {len(res['rows'])} unit(s) ({time.time() - t:.0f} s)")
        for r in res["rows"]:
            print(_fmt(res["icao"], r))
        results.append(res)
    report(results)
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
