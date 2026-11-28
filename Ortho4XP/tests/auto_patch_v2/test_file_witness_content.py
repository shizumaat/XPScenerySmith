"""OWNER 2026-11-28 — A FILE OUR OWN BUILD REWROTE IS NO REASON TO RE-RUN A STAGE.

The stage cache's file witness (``airport/file_witness``) refused a record
on any size/mtime change.  A multi-tile airport's second tile (and any
rebuild) found every front-half record refused by files the FIRST build
had rewritten after recording them: the pack ``apt.dat`` (the region cut),
the per-file readings store (``o4_v2_file_skirt.cache``) and the tile cfg
(re-stamped, same bytes).  Synthetic: tmp files only.
"""
from __future__ import annotations

import os

from auto_patch_v2.airport import apt_flatten as AF
from auto_patch_v2.airport import file_witness as FW

_APT = ("I\n1200 Generated\n\n1 100 0 0 TEST Test Field\n1302 flatten 1\n"
        "1500 1.0 2.0 0 0 90 20 1\n99\n")


def _read_in_window(*paths, read=None):
    rec = FW.FileRecorder()
    rec.recording(True)
    try:
        for p in paths:
            with open(read(p) if read else p, "rb") as fh:
                fh.read()
    finally:
        rec.recording(False)
    return rec


def test_a_rewrite_with_the_same_bytes_holds_and_new_bytes_refuse(tmp_path):
    f = tmp_path / "XPTerrainBuilder_+48+002.cfg"
    f.write_bytes(b"cfg_written_by=1.0.590\ndefault_zl=16\n")
    got = _read_in_window(f).record(content=True)
    f.write_bytes(b"cfg_written_by=1.0.590\ndefault_zl=16\n")
    os.utime(f, ns=(1, 1))
    assert FW.holds(got) is None
    f.write_bytes(b"cfg_written_by=1.0.590\ndefault_zl=17\n")
    assert FW.holds(got) == f"file:{f}"


def test_a_stamp_only_record_still_refuses_a_touch(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"a")
    got = _read_in_window(f).record()
    os.utime(f, ns=(1, 1))
    assert FW.holds(got) == f"file:{f}"


def test_a_file_gone_or_appearing_refuses(tmp_path):
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_bytes(b"a")
    got = _read_in_window(a).record(content=True)
    got[str(b)] = (None, None, None)          # opened while absent
    assert FW.holds(got) is None
    b.write_bytes(b"b")
    assert FW.holds(got) == f"file:{b}"
    b.unlink()
    a.unlink()
    assert FW.holds(got) == f"file:{a}"


def test_the_per_file_readings_store_is_no_witness(tmp_path):
    store, src = tmp_path / "o4_v2_file_skirt.cache", tmp_path / "x.obj"
    store.write_bytes(b"memo")
    src.write_bytes(b"obj")
    got = _read_in_window(store, src).record(content=True)
    assert list(got) == [str(src)]


def test_the_apps_own_apt_dat_edits_leave_the_read_frame_witness_holding(tmp_path):
    """First build: no backup, the stage reads the shipped live file (and
    looks for the edits record).  The build strips and cuts it (backup
    kept).  The next build reads the backup — the same bytes: a hit.  A
    user's newer apt.dat (read live) refuses."""
    nav = tmp_path / "Earth nav data"
    nav.mkdir()
    apt = nav / "apt.dat"
    apt.write_bytes(_APT.encode())
    edits = str(apt) + AF.EDITS_SUFFIX
    rec = _read_in_window(str(apt), read=AF.read_path)
    rec._paths.add(edits)                      # classify's look for the record
    got = rec.record(content=True)
    assert AF.write_regions(str(apt), "TEST", [])[0] == "written"
    assert os.path.isfile(str(apt) + ".anchor_bak") and os.path.isfile(edits)
    assert apt.read_bytes() != _APT.encode()
    assert FW.holds(got) is None
    second = _read_in_window(str(apt), str(apt) + ".anchor_bak", edits).record(content=True)
    apt.write_bytes(_APT.replace("Test Field", "Test Field Updated").encode())
    assert FW.holds(got) == f"file:{apt}"
    assert FW.holds(second) is not None


def test_a_plain_file_named_otherwise_is_its_own_bytes(tmp_path):
    f = tmp_path / "apt.dat.txt"
    f.write_bytes(b"x")
    assert AF.witness_digest(str(f)) is None
