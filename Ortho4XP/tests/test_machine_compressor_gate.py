"""Twins for the compressor gate (#2375: two kernel panics on 2026-12-02,
"100% of segments limit (BAD) with 73/74 swapfiles", while free memory and
the pressure level read fine).  Faked sysctl readings and a fake process
table; the dev entry points are read for their gate call."""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import O4_Machine_Compressor as COMP  # noqa: E402
import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Machine_Slots as SLOTS  # noqa: E402
import O4_Parallel_Utils as PU  # noqa: E402

GIB = 1024 * 1024                          # KiB per GiB
HEADROOM = 19.2


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A 128 GB machine, 100 GB free, normal pressure; ``machine.sysctl``
    is what the compressor's sysctls answer, ``machine.rss`` this
    machine's processes (GB)."""
    state = type("Machine", (), {})()
    state.sysctl = {COMP._SEGMENTS_USED: 0, COMP._SEGMENTS_LIMIT: 2516582,
                    COMP._SWAPFILES: 0}
    state.rss = {os.getpid(): 1.0}
    monkeypatch.delenv(SLOTS.ENV_UNGATED, raising=False)
    monkeypatch.setenv(MEMORY.ENV_DIR, str(tmp_path / "ledger"))
    monkeypatch.setitem(MEMORY.BUDGET, "snapshot_s", 0.0)
    monkeypatch.setitem(MEMORY.BUDGET, "table_s", 0.0)
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: 128.0)
    monkeypatch.setattr(PU, "machine_available_memory_gigabytes", lambda: 100.0)
    monkeypatch.setattr(PU, "machine_memory_pressure", lambda: "normal")
    monkeypatch.setattr(COMP, "read", _real_read)
    monkeypatch.setattr(COMP, "python_gigabytes", _real_python_gigabytes)
    monkeypatch.setattr(COMP, "_footprint_kib", lambda pid: None)
    monkeypatch.setattr(COMP, "_DARWIN", True)
    monkeypatch.setattr(PU, "_darwin_sysctl_int",
                        lambda name, ctype: state.sysctl.get(name))
    monkeypatch.setattr(MEMORY, "_read_process_table", lambda: [
        (pid, 1, int(gb * GIB), "/opt/venv/bin/python3.14")
        for pid, gb in state.rss.items()])
    return state


_real_read = COMP.read
_real_python_gigabytes = COMP.python_gigabytes


def _as(monkeypatch, role):
    monkeypatch.setenv(MEMORY.ENV_SESSION, role.upper())
    monkeypatch.setenv(MEMORY.ENV_ROLE, role)
    monkeypatch.setenv(MEMORY.ENV_LABEL, role)


def test_the_panic_reading_refuses_every_session(machine, monkeypatch):
    """The panics' own reading — 100 % of the segment limit, 73 swapfiles,
    ~90 % free — refuses the app and the lanes, idle or not, and the wait
    names the compressor."""
    machine.sysctl[COMP._SEGMENTS_USED] = 2516582
    machine.sysctl[COMP._SWAPFILES] = 73
    for role in ("app", "lane", "cli"):
        _as(monkeypatch, role)
        verdict = MEMORY.admits(4.0, HEADROOM, idle=True)
        assert not verdict.ok and verdict.contended
        assert "compressor at 100% of its segment limit, 73 swapfiles" \
            in verdict.text
        assert MEMORY.pressure_refuses()


@pytest.mark.parametrize("used, swapfiles", [(0.55, 0), (0.0, 32)])
def test_the_warn_mark_stops_and_sheds_dev_first(machine, monkeypatch,
                                                 used, swapfiles):
    """Half way to the panic — 55 % of the segments, or 32 swapfiles — a
    lane starts nothing and its pools shed (``memory_pressed``); the app
    goes on."""
    machine.sysctl[COMP._SEGMENTS_USED] = int(used * 2516582)
    machine.sysctl[COMP._SWAPFILES] = swapfiles
    _as(monkeypatch, "lane")
    assert not MEMORY.admits(4.0, HEADROOM, idle=True).ok
    assert SLOTS.memory_pressed()
    _as(monkeypatch, "app")
    assert MEMORY.admits(4.0, HEADROOM).ok
    assert not SLOTS.memory_pressed()


def test_the_critical_mark_stops_the_app(machine, monkeypatch):
    machine.sysctl[COMP._SEGMENTS_USED] = int(0.71 * 2516582)
    _as(monkeypatch, "app")
    verdict = MEMORY.admits(4.0, HEADROOM)
    assert not verdict.ok and "segment limit" in verdict.text
    assert SLOTS.memory_pressed()


def test_a_quiet_compressor_admits(machine, monkeypatch):
    machine.sysctl[COMP._SEGMENTS_USED] = int(0.2 * 2516582)
    machine.sysctl[COMP._SWAPFILES] = 4
    _as(monkeypatch, "lane")
    verdict = MEMORY.admits(4.0, HEADROOM)
    assert verdict.ok and "compressor" not in verdict.text


def test_python_processes_past_physical_memory_stop_the_lanes(
        machine, monkeypatch):
    """41 Python processes held 463 GB on a 128 GB Mac: a lane is refused
    once the Python footprint with its need passes physical memory, even
    with free memory and a quiet compressor; the app is not."""
    machine.rss.update({90000 + k: 3.0 for k in range(41)})   # 124 GB
    _as(monkeypatch, "lane")
    verdict = MEMORY.admits(6.0, HEADROOM, idle=True)
    assert not verdict.ok
    assert "Python processes hold 124 GB of 128 GB" in verdict.text
    assert MEMORY.admits(2.0, HEADROOM).ok
    _as(monkeypatch, "app")
    assert MEMORY.admits(4.0, HEADROOM).ok


def test_off_macos_the_readings_rest(monkeypatch):
    """Windows and Linux (CI): no sysctl is read, the level is normal."""
    monkeypatch.setattr(COMP, "read", _real_read)
    monkeypatch.setattr(COMP, "_DARWIN", False)
    reading = COMP.read()
    assert reading == COMP.Reading()
    assert COMP.level(reading) == "normal"
    assert COMP._footprint_kib(os.getpid()) is None
    assert COMP.python_gigabytes([]) is None


def test_a_missing_sysctl_reads_nothing(machine):
    machine.sysctl.clear()
    assert COMP.read() == COMP.Reading()


#: every heavy dev entry point and the gate call it makes before its work
#: (#2375 census): a job admit (O4_Machine_Jobs), a step slot
#: (O4_Machine_Slots.step), or the suite's admit
ENTRY_POINTS = {
    "tools/harness/build_airport.py": ("admit", "claim_lane"),
    "tools/harness/census.py": ("admit_process",),
    "tools/harness/oracle.py": ("admit",),
    "tools/v2_solve_replay.py": ("admit",),
    "tools/v2_rebake_replay.py": ("admit",),
    "tools/end_area_census.py": ("admit_process",),
    "tools/terrain_model_census.py": ("admit_process",),
    "tools/pack_stage_profile.py": ("admit",),
    "tools/profile_tile_build.py": ("step", "claim_lane_memory"),
    "tools/run_tile_mesh_only.py": ("step", "claim_lane_memory"),
    "tests/conftest.py": ("_admit_suite_workers",),
}


def _called(path: Path) -> set:
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            f = node.func
            names.add(f.attr if isinstance(f, ast.Attribute)
                      else getattr(f, "id", ""))
    return names


@pytest.mark.parametrize("rel", sorted(ENTRY_POINTS))
def test_every_heavy_dev_entry_point_admits_through_the_gate(rel):
    called = _called(ROOT / rel)
    missing = [n for n in ENTRY_POINTS[rel] if n not in called]
    assert not missing, "%s does not call %s" % (rel, missing)


def test_the_suite_trims_its_workers_to_what_the_machine_admits(
        machine, monkeypatch):
    """A pytest session under strain is admitted one worker, once the
    strain passes (``O4_Machine_Jobs._admit_suite_workers``)."""
    import O4_Machine_Jobs as JOBS
    machine.sysctl[COMP._SEGMENTS_USED] = int(0.6 * 2516582)
    _as(monkeypatch, "lane")
    assert JOBS._admissible_workers(1.5, 8) == 1
    calls = []
    monkeypatch.setattr(JOBS, "admit_process",
                        lambda kind, **kw: calls.append((kind, kw)) or 1.5)
    assert JOBS._admit_suite_workers(8, 1.5) == 1
    assert calls == [("suite", {"need_gb": 1.5})]
    machine.sysctl[COMP._SEGMENTS_USED] = 0
    assert JOBS._admit_suite_workers(8, 1.5) == 8
