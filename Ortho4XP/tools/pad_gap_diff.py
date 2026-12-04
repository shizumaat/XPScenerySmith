#!/usr/bin/env python3
"""THE DRY RULE-2a ARM (issue #73 / owner RULINGS 2026-09-29c/g, promoted
from lane ``garagejoin``'s ``padgap.py`` on its second use — the instrument
the 29g ruling cites).

    venv/bin/python tools/pad_gap_diff.py CAPTURE.pkl [--a 1.0] [--b LAW] [--json OUT]

Over a capture's (``v2_solve_replay --capture``) or ``pack_stage_profile
--pickle``'s PARTITION, re-derive the clusters with THIS tree's code and
mint the derived-pad outlines exactly as ``classify/evidence._pads`` does
(``geom.cluster_outlines``: walled_only, ``cluster_pad_min_m2``, the welded
deck shades, airside=None under ``pad_airside_clip``) at two values of
``[placement] post_bridge_gap_m`` (``--b`` defaults to the shipped law).
Prints both arms' pad count / area / counters, every cluster whose pads
changed, and per merge the pieces joined and their pairwise PLAN GAPS (the
key is PER SIDE: it bridges plan gaps up to twice its value), a piece that
only grew, and a piece that is new (thin-dropped / under-min before).
Solves nothing, prices no law, counts no defects (defect counts come from
``harness/census.py``).

    venv/bin/python tools/pad_gap_diff.py CAPTURE.pkl --pieces OUT.json \
        [--against BASE.json] [--min-m2 500]

THE CROSS-TREE ARM (#2383, lane ``lkatl3``): mint once at the shipped law
and write every pad piece (its cluster, m2, members, a site and its
outline) to ``OUT.json``; with ``--against`` a dump the SAME capture
gave under another tree (head), print the pieces of at least
``--min-m2`` each side has alone, matched by outline (the cluster ids are
the trees' own and need not agree), and the count / m2 delta.
Twin: ``tests/auto_patch_v2/test_lacepad.py``
(``test_73b_*`` and ``test_pad_gap_diff_*``)."""
from __future__ import annotations

# The console is UTF-8 before anything prints (#171, #125): ONE derivation
# site, ``src/O4_Console_Encoding.py``.  Self-contained and ahead of every
# other import because a tool's own ``--help`` carries the house spelling
# (``Δ``, ``ε``, ``≥``, ``→``) and a Windows console RAISES on those
# rather than mangling them.  Twin: ``tests/test_console_encoding.py``.
import os as _o4os, sys as _o4sys                                    # noqa: E402
_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console                             # noqa: E402
_o4console.configure_console_streams()

import argparse
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def mint(cl, ap, law, bridge_m: float):
    """The mint's own call (``classify/evidence.cluster_pad_pieces``) at
    one bridge value: ``(pieces, counters)``."""
    import dataclasses as _dc

    from auto_patch_v2.classify.evidence import CLUSTER_PADS, cluster_pad_pieces
    got = cluster_pad_pieces(_dc.replace(ap, clusters=tuple(cl)), law,
                             bridge_m=float(bridge_m))
    return got, dict(CLUSTER_PADS)


def diff(got_a, got_b, to_ll) -> dict:
    """Per base cluster id: pads and m2 in each arm, merges with their gaps."""
    def per(got):
        d: dict[str, list] = {}
        for pid, _c, poly in got:
            d.setdefault(str(pid).split("/")[0], []).append(poly)
        return d
    pa, pb = per(got_a), per(got_b)
    changed, events = [], []

    def ll(g):
        p = g.representative_point()
        lat, lon = to_ll(p.x, p.y)
        return [round(lat, 7), round(lon, 7)]
    for k in sorted(set(pa) | set(pb)):
        A, B = pa.get(k, []), pb.get(k, [])
        ar = sorted(round(p.area) for p in A)
        br = sorted(round(p.area) for p in B)
        if len(A) == len(B) and ar == br:
            continue
        changed.append({"cluster": k, "pads_a": len(A), "pads_b": len(B),
                        "m2_a": ar, "m2_b": br, "site": ll((B or A)[0])})
        for g in B:
            hit = [p for p in A if p.intersects(g.buffer(0.01))]
            row = {"cluster": k, "m2_b": round(g.area), "site": ll(g),
                   "pieces_m2_a": [round(p.area) for p in hit]}
            if len(hit) > 1:
                row["kind"] = "merge"
                row["gaps_m"] = sorted(round(hit[i].distance(hit[j]), 2)
                                       for i in range(len(hit))
                                       for j in range(i + 1, len(hit)))
            elif len(hit) == 1:
                if abs(g.area - hit[0].area) <= 1.0:
                    continue
                row["kind"] = "grew"
            else:
                row["kind"] = "new"
            events.append(row)
    return {"changed": changed, "events": events}


def pieces(got, cl, to_ll) -> list[dict]:
    """Every minted piece as a row: cluster, m2, members, site, outline."""
    by = {str(c.id): c for c in cl}
    out = []
    for pid, _c, poly in got:
        k = str(pid).split("/")[0]
        p = poly.representative_point()
        lat, lon = to_ll(p.x, p.y)
        out.append({"cluster": k, "m2": round(poly.area, 1),
                    "members": len(getattr(by.get(k), "members", ()) or ()),
                    "site": [round(lat, 7), round(lon, 7)], "wkt": poly.wkt})
    return out


def pieces_diff(base: list[dict], cur: list[dict], min_m2: float) -> dict:
    """The pieces of at least ``min_m2`` only one side has, matched by
    outline (equal area within 1 m2 over an overlapping outline)."""
    from shapely import wkt as _wkt
    a = [r for r in base if r["m2"] >= min_m2]
    b = [r for r in cur if r["m2"] >= min_m2]
    ga = [_wkt.loads(r["wkt"]) for r in a]
    gb = [_wkt.loads(r["wkt"]) for r in b]
    used: set[int] = set()
    gone = []
    for i, g in enumerate(ga):
        j = next((j for j, h in enumerate(gb) if j not in used
                  and abs(a[i]["m2"] - b[j]["m2"]) <= 1.0 and g.intersects(h)), None)
        if j is None:
            gone.append(a[i])
        else:
            used.add(j)
    new = [r for j, r in enumerate(b) if j not in used]
    strip = lambda rs: [{k: v for k, v in r.items() if k != "wkt"} for r in rs]  # noqa: E731
    return {"min_m2": min_m2, "base": [len(a), round(sum(r["m2"] for r in a), 1)],
            "cur": [len(b), round(sum(r["m2"] for r in b), 1)],
            "gone": strip(gone), "new": strip(new)}


def run_pieces(pkl: Path, out: Path, against: "Path | None", min_m2: float) -> int:
    """``--pieces``: one mint at the shipped law, dumped; diffed ``--against``."""
    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from auto_patch_v2.law import Law
    from auto_patch_v2.planar.cluster import WHY, clusters
    with open(pkl, "rb") as fh:
        d = pickle.load(fh)
    ap, icao = d["airport"], d["icao"]
    law = Law.for_airport(icao)
    cl = clusters(ap, law)
    got, counts = mint(cl, ap, law, float(law.tables.structures.placement.post_bridge_gap_m))
    rows = pieces(got, cl, ap.frame.transformers()[1])
    why = {k: v for k, v in WHY.items() if isinstance(v, (int, float, str, bool))}
    out.write_text(json.dumps({"icao": icao, "capture": str(pkl), "why": why,
                               "counts": counts, "pieces": rows}, default=str))
    print(f"[{icao}] clusters {len(cl)} pads {len(rows)} area "
          f"{sum(r['m2'] for r in rows):,.0f} m2 leaf_dropped {counts.get('leaf_dropped')} "
          f"decks_cut {WHY.get('decks_cut_out', 0)} free_linear {WHY.get('free_linear_pids', 0)} "
          f"floor_splits {WHY.get('floor_splits', 0)}")
    if against is not None:
        base = json.loads(against.read_text())["pieces"]
        r = pieces_diff(base, rows, min_m2)
        print(f"[{icao}] pieces >= {min_m2:,.0f} m2: base {r['base'][0]} / "
              f"{r['base'][1]:,.0f} m2 -> {r['cur'][0]} / {r['cur'][1]:,.0f} m2 "
              f"(delta {r['cur'][0] - r['base'][0]:+d} / "
              f"{r['cur'][1] - r['base'][1]:+,.0f} m2)")
        for k in ("gone", "new"):
            for q in sorted(r[k], key=lambda q: -q["m2"]):
                print(f"  {k.upper():4s} {q['cluster']}: {q['m2']:,.0f} m2 "
                      f"({q['members']} member(s)) at {q['site'][0]},{q['site'][1]}")
    return 0


def run(pkl: Path, a: float, b: float | None) -> dict:
    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from auto_patch_v2.law import Law
    from auto_patch_v2.planar.cluster import clusters
    with open(pkl, "rb") as fh:
        d = pickle.load(fh)
    ap, icao = d["airport"], d["icao"]
    law = Law.for_airport(icao)
    st = law.tables.structures.placement
    if b is None:
        b = float(st.post_bridge_gap_m)
    if not bool(st.pad_airside_clip):
        raise SystemExit("pad_gap_diff: pad_airside_clip is off — the mint pre-cuts "
                         "the outline with the airside; this dry arm does not")
    cl = clusters(ap, law)
    ga, ca = mint(cl, ap, law, a)
    gb, cb = mint(cl, ap, law, b)
    out = {"icao": icao, "capture": str(pkl), "a": a, "b": b,
           "arm_a": {"pads": len(ga), "area_m2": round(sum(g.area for *_x, g in ga), 1),
                     "counts": ca},
           "arm_b": {"pads": len(gb), "area_m2": round(sum(g.area for *_x, g in gb), 1),
                     "counts": cb}}
    out.update(diff(ga, gb, ap.frame.transformers()[1]))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("capture", type=Path)
    ap.add_argument("--a", type=float, default=1.0, help="first post_bridge_gap_m (default 1.0)")
    ap.add_argument("--b", type=float, default=None, help="second (default: the shipped law)")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--pieces", type=Path,
                    help="mint once at the shipped law and dump every piece here")
    ap.add_argument("--against", type=Path,
                    help="with --pieces: diff against another tree's dump")
    ap.add_argument("--min-m2", type=float, default=500.0,
                    help="with --against: the smallest piece compared (default 500)")
    a = ap.parse_args(argv)
    if a.pieces is not None:
        return run_pieces(a.capture, a.pieces, a.against, a.min_m2)
    r = run(a.capture, a.a, a.b)
    ic = r["icao"]
    for arm in ("a", "b"):
        x = r[f"arm_{arm}"]
        print(f"[{ic}] post_bridge_gap_m {r[arm]}: pads {x['pads']} area "
              f"{x['area_m2']:,.0f} m2  post_bridged {x['counts'].get('post_bridged')} "
              f"still_in_pieces {x['counts'].get('still_in_pieces')} "
              f"thin_dropped {x['counts'].get('thin_dropped')}")
    for c in r["changed"]:
        print(f"  CHANGED {c['cluster']}: {c['pads_a']} -> {c['pads_b']} pads, "
              f"m2 {c['m2_a']} -> {c['m2_b']} at {c['site'][0]},{c['site'][1]}")
    for e in r["events"]:
        tail = f" gaps {e['gaps_m']} m" if e["kind"] == "merge" else ""
        print(f"  {e['kind'].upper():5s} {e['cluster']}: {e['pieces_m2_a']} -> "
              f"{e['m2_b']} m2{tail} at {e['site'][0]},{e['site'][1]}")
    print(f"[{ic}] clusters whose pads changed: {len(r['changed'])}")
    if a.json:
        a.json.write_text(json.dumps(r, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
