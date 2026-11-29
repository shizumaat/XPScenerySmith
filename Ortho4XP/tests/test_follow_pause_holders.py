"""The imagery follow job's global pause (owner 2026-11-29T15:59Z: "Imagery
paused: A build is running" for 3.5 min after the app opened, no build
running): only a Library command that changes tiles holds it, only while
it runs, and the paused reason names the holder.  The app's launch
``storage_auto_clean`` held it for its whole scan of the stores; a
``package_developer`` read held it too.  Threads and events only."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from o4_engine import imagery_follow as FOLLOW  # noqa: E402
from o4_engine import library as LIB  # noqa: E402
from o4_engine import storage as STORAGE  # noqa: E402

WAIT_S = 10.0


def _run(monkeypatch, command, **kwargs):
    """``library.start(command)`` with its function replaced by one that
    records the follow pause it runs under."""
    seen = {}

    def function(**_kw):
        seen.update(count=FOLLOW.pause_count(), reason=FOLLOW.pause_reason(),
                    tiles=FOLLOW.held_tiles())
        return {}
    monkeypatch.setitem(LIB._COMMANDS, command, (function, None))
    done = threading.Event()
    LIB.start(lambda _event: done.set(), command, request=1, **kwargs)
    assert done.wait(WAIT_S)
    assert FOLLOW.pause_count() == 0 and not FOLLOW.held_tiles()
    return seen


def test_the_reason_names_the_oldest_holder_and_every_exit_releases():
    assert FOLLOW.pause_reason() == ""
    with FOLLOW.paused("Deleting tiles"):
        with FOLLOW.paused("Cleaning up storage"):
            assert FOLLOW.pause_count() == 2
            assert FOLLOW.pause_reason() == "Deleting tiles; imagery waits for it"
        with pytest.raises(RuntimeError):
            with FOLLOW.paused("Installing a package"):
                raise RuntimeError("the command failed")
        assert FOLLOW.pause_count() == 1
    with FOLLOW.paused("world swap", tiles=["+22-160"]):
        assert FOLLOW.pause_reason() == ""            # a tile hold is no global one
    assert FOLLOW.pause_count() == 0 and FOLLOW.pause_reason() == ""


def test_a_package_developer_read_never_pauses(monkeypatch):
    assert _run(monkeypatch, "package_developer", icao="X", tiles=[],
                action="read")["count"] == 0


def test_a_package_developer_change_pauses_while_it_runs_named(monkeypatch):
    seen = _run(monkeypatch, "package_developer", icao="X", tiles=[],
                action="write")
    assert seen["count"] == 1
    assert seen["reason"] == "Changing an airport pack; imagery waits for it"


def test_a_delete_names_itself(monkeypatch):
    seen = _run(monkeypatch, "library_delete", tiles=[], working_dir="")
    assert seen["reason"] == "Deleting tiles; imagery waits for it"


@pytest.mark.parametrize("command", ["storage_auto_clean", "storage_clear"])
def test_a_storage_sweep_holds_nothing_while_it_scans(monkeypatch, command):
    assert _run(monkeypatch, command)["count"] == 0


def test_an_export_holds_its_tile_only(monkeypatch):
    seen = _run(monkeypatch, "library_export_bundle", lat=22, lon=-160,
                working_dir="", out_dir="")
    assert seen["count"] == 0 and seen["tiles"] == {"+22-160"}


def test_a_sweep_pauses_only_while_it_changes_a_file(monkeypatch, tmp_path):
    import O4_Disk_Usage as DISK
    from o4_engine import storage_hold
    monkeypatch.setattr(storage_hold, "untouchable", lambda *_a: False)
    monkeypatch.setattr(DISK, "freeable_bytes", lambda *_a, **_k: 0)
    seen = []
    sweep = STORAGE._Sweep(False, "automatic cleanup", None)
    sweep.spare = ()
    sweep.follow_hold = "Cleaning up storage"
    monkeypatch.setattr(sweep, "_change", lambda *_a: seen.append(
        FOLLOW.pause_reason()) or 0)
    path = tmp_path / "f.dds"
    path.write_bytes(b"x")
    store = STORAGE.STORES[0]
    assert FOLLOW.pause_count() == 0
    sweep.delete(store, str(path), os.stat(path))
    assert seen == ["Cleaning up storage; imagery waits for it"]
    assert FOLLOW.pause_count() == 0
    with sweep.changing(tiles=["+22-160"]):
        assert FOLLOW.held_tiles() == {"+22-160"} and FOLLOW.pause_count() == 0
    sweep.dry_run = True
    with sweep.changing():
        assert FOLLOW.pause_count() == 0              # a dry run changes nothing
    sweep.dry_run, sweep.follow_hold = False, ""
    with sweep.changing():
        assert FOLLOW.pause_count() == 0              # a pass not set to hold
