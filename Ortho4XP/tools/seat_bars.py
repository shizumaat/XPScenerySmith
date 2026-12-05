"""THE ONE-SEAT REPLAY BARS of an arm against its control (specs
one-seat-b1b Bars 1-3/5/6 and one-seat-b2b Bars; promoted from lane lb1b's
``bars2.py``, lane lb2s1 2026-12-04).

    cd Ortho4XP && venv/bin/python tools/seat_bars.py ICAO ARM_DIR CTL_DIR \
        [gid=N ...] [ref=REF ...] [--json OUT.json]

Each DIR is one ``v2_solve_replay.py --replay ... --emit DIR --rebake-plan
--json DIR/why.json`` output (``replay.log``, ``ICAO.graded.json``,
``o4_v2_rebake_ICAO.json``, ``why.json``, ``ICAO_auto.patch.osm`` and, when
run, ``census.txt``).  Prints:

* B1 airside movers (``airside_value_delta.py --tol 0.01 --by-ref``, its
  JSON beside the arm as ``avd.json``);
* B2 stage-1 rows, hard rows, hard rows violated, riser rows withdrawn and
  relaxed rows by generator, control and arm;
* B3 pinned pad faces within 0.01 m of ``z0 + y_k``;
* B4 the underside SLICES (``planar/low_slices``: the PAD READ line's
  ``low_level_underside_list``): per slice its seat face level less its
  block's (the record's ``y_lo``), the emitted median heights' step, and
  the slice faces off their pin (group_seat violations); the S1 overlaps
  and refusals;
* B5 law-true totals (``census.txt``) and vertex growth;
* ``gid=N``: that group's published seat in both; ``ref=REF``: that ref's
  emitted height range in both."""
from __future__ import annotations

import os as _o4os, sys as _o4sys                                    # noqa: E402
_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console                             # noqa: E402
_o4console.configure_console_streams()

import argparse
import ast
import collections
import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

SLICE_TOL_M = 0.01


def _read(d: Path, icao: str) -> dict:
    log = (d / "replay.log").read_text(errors="replace") if (d / "replay.log").exists() else ""
    g = json.loads((d / f"{icao}.graded.json").read_text())
    plan = json.loads((d / f"o4_v2_rebake_{icao}.json").read_text())
    why = json.loads((d / "why.json").read_text()) if (d / "why.json").exists() else {}
    cen = (d / "census.txt").read_text(errors="replace") if (d / "census.txt").exists() else ""
    return {"log": log, "g": g, "plan": plan, "why": why, "census": cen,
            "z": {int(v[0]): float(v[3]) for v in g["vertices"]}}


def _pad_read(log: str) -> dict:
    """The PAD READ arrangement dict of the replay log (``{}`` if absent)."""
    m = re.search(r"PAD READ arrangement (\{.*\})\s*$", log, re.M)
    if not m:
        return {}
    try:
        return ast.literal_eval(m.group(1))
    except (ValueError, SyntaxError):
        return {}


def _stage1(log: str) -> dict:
    m = re.search(r"stage 1 AIRSIDE (\d+) unknowns / (\d+) rows, (\d+)/(\d+) hard violated", log)
    return {} if not m else {"unknowns": int(m.group(1)), "rows": int(m.group(2)),
                             "hard_violated": int(m.group(3)), "hard": int(m.group(4))}


def _rows(r: dict) -> dict:
    why = r["why"]
    d = why.get("design") or {}
    wh = why.get("why_hard") or {}
    return {"stage1": _stage1(r["log"]), "design_hard_rows": d.get("hard_rows"),
            "why_hard_rows": wh.get("hard_rows"), "violated": wh.get("violated"),
            "riser_rows_withdrawn": (why.get("counts") or {}).get("riser_rows_withdrawn"),
            "by_generator": wh.get("by_generator")}


def _lawtrue(cen: str) -> "int | None":
    m = re.search(r"LAW-TRUE TOTAL (\d+)", cen)
    return int(m.group(1)) if m else None


def _face_z(r: dict, faces: dict, ref: str, exclusive: bool = True) -> list[float]:
    """The emitted heights of ``ref``'s face vertices (those no other ref
    carries, when ``exclusive``)."""
    mine = {v for f in faces.values() if f.get("ref") == ref
            for v in [*f["ring"], *(x for h in f.get("holes", []) for x in h)]}
    if exclusive:
        other = {v for f in faces.values() if f.get("ref") != ref
                 for v in [*f["ring"], *(x for h in f.get("holes", []) for x in h)]}
        mine -= other
    return [r["z"][v] for v in mine if v in r["z"]]


def _slices(r: dict) -> list[dict]:
    """``[{ref, block, gid, y, y_lo, m2}]`` off the PAD READ line."""
    txt = str(_pad_read(r["log"]).get("low_level_underside_list") or "")
    out = []
    for part in filter(None, (p.strip() for p in txt.split(";"))):
        m = re.match(r"(\S+) on (\S+) g(\d+) y ([-+\d.]+) \(y_lo ([-+\d.]+)\) ([\d.]+) m2", part)
        if m:
            out.append({"ref": m.group(1), "block": m.group(2), "gid": int(m.group(3)),
                        "y": float(m.group(4)), "y_lo": float(m.group(5)),
                        "m2": float(m.group(6))})
    return out


def _slice_bars(r: dict) -> dict:
    faces = {int(f["id"]): f for f in r["g"]["faces"]}
    seats = r["plan"].get("group_seats") or []
    yk_of = {(s["gid"], ref): (yk, s["z0"]) for s in seats for _f, ref, yk in s["faces"]}
    rows, bad = [], 0
    for s in _slices(r):
        mine = yk_of.get((s["gid"], s["ref"]))
        blk = yk_of.get((s["gid"], s["block"]))
        rec_step = None if mine is None or blk is None else round(mine[0] - blk[0], 3)
        zs, zb = _face_z(r, faces, s["ref"]), _face_z(r, faces, s["block"])
        if not zs:
            zs = _face_z(r, faces, s["ref"], False)
        emit = (round(statistics.median(zs) - statistics.median(zb), 3)
                if zs and zb else None)
        off = (max(abs(z - (mine[1] + mine[0])) for z in zs) if mine is not None and zs
               else None)
        bad += int(off is not None and off > SLICE_TOL_M)
        # a slice of a HELD block is no seat face: its landing rows hold it
        # FLAT at the block's datum vertex + y_lo -- some block vertex
        # stands within the tolerance of the slice's height less y_lo
        if rec_step is not None:
            ok = abs(rec_step - s["y_lo"]) <= SLICE_TOL_M + 1e-9
        elif zs:
            d = statistics.median(zs) - s["y_lo"]
            zb_all = _face_z(r, faces, s["block"], False)
            ok = (max(zs) - min(zs) <= SLICE_TOL_M + 1e-9
                  and any(abs(z - d) <= SLICE_TOL_M + 1e-9 for z in zb_all))
        else:
            ok = False
        rows.append({**s, "seat_step": rec_step, "emitted_step": emit,
                     "pin_off_m": None if off is None else round(off, 3),
                     "pinned": "seat" if mine is not None else "landing",
                     "bar": "PASS" if ok else "FAIL"})
    pr = _pad_read(r["log"])
    return {"slices": rows, "group_seat_violations": bad,
            "overlaps": pr.get("low_level_underside_overlaps", ""),
            "refused": pr.get("low_level_underside_refused", "")}


def _pinned(r: dict) -> tuple[int, int, list]:
    faces = {int(f["id"]): f for f in r["g"]["faces"]}
    n = ok = 0
    worst = []
    for s in r["plan"].get("group_seats") or []:
        skip = {int(f) for f, _w in s.get("unpinned", [])}
        for fid, ref, yk in s["faces"]:
            if int(fid) in skip or int(fid) not in faces:
                continue
            f = faces[int(fid)]
            vs = [*f["ring"], *(v for h in f.get("holes", []) for v in h)]
            dev = max(abs(r["z"][v] - (s["z0"] + yk)) for v in vs)
            n += 1
            ok += dev <= SLICE_TOL_M
            if dev > SLICE_TOL_M:
                worst.append((round(dev, 3), s["gid"], ref))
    return ok, n, sorted(worst, reverse=True)[:6]


def _movers(arm: Path, ctl: Path, icao: str) -> dict:
    """``frame -> (moved, worst dz)`` of ``airside_value_delta.py``."""
    subprocess.run([sys.executable, "tools/airside_value_delta.py",
                    str(ctl / f"{icao}_auto.patch.osm"), str(arm / f"{icao}_auto.patch.osm"),
                    "--tol", "0.01", "--by-ref", "--json", str(arm / "avd.json")],
                   capture_output=True, text=True)
    try:
        frames = json.loads((arm / "avd.json").read_text()).get("frames") or {}
    except (OSError, ValueError):
        return {}
    return {k: [int(v.get("n_moved", 0)), float(v.get("worst_dz_m", 0.0)),
                int(v.get("a_only", 0)), int(v.get("b_only", 0))] for k, v in frames.items()}


def bars(icao: str, arm: Path, ctl: Path, extra: list[str]) -> dict:
    a, c = _read(arm, icao), _read(ctl, icao)
    moved = _movers(arm, ctl, icao)
    ok, n, worst = _pinned(a)
    va, vc = len(a["g"]["vertices"]), len(c["g"]["vertices"])
    rep = {"icao": icao, "airside_moved [n, worst, a_only, b_only]": moved,
           "rows_ctl": _rows(c), "rows_arm": _rows(a),
           "pinned_faces": [ok, n], "pinned_worst": worst,
           "slices": _slice_bars(a), "lawtrue": [_lawtrue(c["census"]), _lawtrue(a["census"])],
           "vertices": [vc, va, round(100.0 * (va - vc) / max(vc, 1), 2)],
           "seats_by_source": dict(collections.Counter(
               s["source"] for s in a["plan"].get("group_seats") or []))}
    for arg in extra:
        k, _sep, val = arg.partition("=")
        if k == "gid":
            rep[f"gid {val}"] = [
                next(({x: s[x] for x in ("z0", "source", "faces")}
                      for s in r["plan"].get("group_seats") or [] if s["gid"] == int(val)),
                     "unpublished") for r in (c, a)]
        elif k == "ref":
            fa = {int(f["id"]): f for f in a["g"]["faces"]}
            fc = {int(f["id"]): f for f in c["g"]["faces"]}
            rep[f"ref {val}"] = [(lambda zs: (min(zs), max(zs)) if zs else None)(
                _face_z(r, f, val, False)) for r, f in ((c, fc), (a, fa))]
    return rep


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("icao")
    ap.add_argument("arm", type=Path)
    ap.add_argument("ctl", type=Path)
    ap.add_argument("extra", nargs="*", help="gid=N | ref=REF")
    ap.add_argument("--json", type=Path)
    ns = ap.parse_args(argv)
    rep = bars(ns.icao, ns.arm, ns.ctl, ns.extra)
    print(json.dumps(rep, indent=1, default=str))
    if ns.json:
        ns.json.write_text(json.dumps(rep, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
