"""Twin of ``tools/role_flips.sides`` (lane lapron): the SIDE census of
two ``--roles-out`` dumps reads area by side, never by cell count."""
from __future__ import annotations

import pickle
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import role_flips  # noqa: E402


def _row(role, ref, x0, x1):
    ring = ((x0, 0.0), (x1, 0.0), (x1, 10.0), (x0, 10.0))
    return {"role": role, "ref": ref, "letter": None, "kind": role, "ring": ring, "holes": (),
            "area": (x1 - x0) * 10.0, "lat": 0.0, "lon": 0.0, "evidence": {}}


def test_sides_reads_area_moved_across_the_side_line(tmp_path):
    base = [_row("apron", "a", 0.0, 100.0), _row("parking_lot", "b", 100.0, 200.0)]
    arm = [_row("apron", "a", 0.0, 60.0), _row("parking_lot", "a#lot1", 60.0, 100.0),
           _row("service_road", "b", 100.0, 200.0)]
    arm[1]["evidence"] = {"apron_access_passage_m": 7.5}
    for name, rows in (("base", base), ("arm", arm)):
        (tmp_path / f"{name}.pkl").write_bytes(pickle.dumps(rows))
    res = role_flips.sides(tmp_path / "base.pkl", tmp_path / "arm.pkl")
    assert round(res["air_to_gnd_m2"]) == 400 and res["gnd_to_air_m2"] == 0.0
    assert round(res["same_side_m2"]) == 1000
    assert any(r["why"].get("apron_access_passage_m") == 7.5 for r in res["largest"])
