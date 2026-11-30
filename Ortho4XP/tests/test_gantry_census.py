"""TWIN for ``tools/gantry_census.py`` (#2243): it finds the airports, names
why one is not read and admits through the engine's own ``gantry_seat``."""
from __future__ import annotations

import importlib.util
import json
import os
import types

_TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "tools", "gantry_census.py")


def _load():
    spec = importlib.util.spec_from_file_location("gantry_census", _TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _airport(root, icao, ends):
    d = root / "+60-060" / "+64-052"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{icao}.graded.json").write_text(json.dumps(
        {"provenance": {"runway_ends": ends}, "vertices": []}),
        encoding="utf-8", newline="\n")
    return d


def test_an_unread_airport_is_named_never_counted(tmp_path, capsys):
    tool = _load()
    _airport(tmp_path, "AAAA", [])
    _airport(tmp_path, "BBBB", [{"lat": 64.2, "lon": -51.7}])
    assert [a for a, _d in tool.airports(str(tmp_path))] == ["AAAA", "BBBB"]
    assert tool.main([str(tmp_path), "AAAA", "BBBB"]) == 1
    out = capsys.readouterr().out
    assert "AAAA: NOT READ (no runway ends published)" in out
    assert "BBBB: NOT READ (no rebake plan)" in out
    assert "0 airport tiles read" in out


def test_the_admission_is_the_engines(tmp_path, monkeypatch, capsys):
    tool = _load()
    from auto_patch_v2.airport import dsf, gantry_seat
    from auto_patch_v2.model import placement, rebake
    d = _airport(tmp_path, "BBBB", [{"lat": 64.2, "lon": -51.7}])
    (d / "o4_v2_rebake_BBBB.json").write_text("{}", encoding="utf-8", newline="\n")
    pack = tmp_path / "Pack"
    pack.mkdir()
    (pack / "t.dsf").write_bytes(b"")
    plan = types.SimpleNamespace(pack_root=str(pack), authored_seats=())
    monkeypatch.setattr(rebake, "RebakePlan",
                        types.SimpleNamespace(from_json=lambda s: plan))
    monkeypatch.setattr(dsf, "dsf_path_in_pack", lambda *a: str(pack / "t.dsf"))
    monkeypatch.setattr(dsf, "find_text_dump", lambda *a: "dump")
    row = types.SimpleNamespace(kind="OBJECT_AGL", elevation=-80.0)
    monkeypatch.setattr(dsf, "read_dump",
                        lambda p: types.SimpleNamespace(placements=[row]))
    monkeypatch.setattr(tool, "_surface", lambda doc, ends: lambda la, lo: 70.0)
    seen = {}

    def seats(dump, surface, root, ends, **kw):
        seen.update(kw, root=root)
        return (placement.MslSeat(0, "gantry.obj", -51.7, 64.2, 0.0, -8.5, "x"),)
    monkeypatch.setattr(gantry_seat, "gantry_seats", seats)
    assert tool.main([str(tmp_path), "--json", str(tmp_path / "o.json")]) == 0
    assert "row 0 gantry.obj" in capsys.readouterr().out
    assert seen["root"] == str(pack) and seen["reach_m"] > 0 and seen["law"] is not None
    rec = json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))["BBBB|+64-052"]
    assert rec["sunk"] == 1 and rec["admitted"][0]["elevation"] == -8.5
