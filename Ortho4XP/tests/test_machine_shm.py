"""Twins for the shared-memory records (#2354): a SIGKILLed owner's blocks
are freed, a living owner's never are.  Real processes, small blocks, a
records folder of the test's own."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from multiprocessing import shared_memory
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[1] / "src")
sys.path.insert(0, SRC)

import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Machine_Shm as BLOCKS  # noqa: E402
from O4_Pool_Selfcheck import block_exists  # noqa: E402

SWEEP = BLOCKS.sweep                       # the suite's fixture stubs it
posix = pytest.mark.skipif(os.name != "posix",
                           reason="a Windows block dies with its handles")

OWNER = """
import os, sys, time
sys.path.insert(0, %r)
import O4_Machine_Shm as BLOCKS
BLOCKS.record_dir = lambda: %r
import numpy as np
from multiprocessing import resource_tracker
from auto_patch_v2.airport.pool import SharedArrays
one = SharedArrays({"a": np.arange(8.0)})
print(resource_tracker._resource_tracker._pid, one.spec["a"][0], flush=True)
time.sleep(120)
"""


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "shm"
    monkeypatch.setattr(BLOCKS, "record_dir", lambda: str(path))
    monkeypatch.setattr(BLOCKS, "sweep", SWEEP)
    monkeypatch.setattr(BLOCKS, "_LOG", [])
    yield path
    for log in BLOCKS._LOG:
        os.close(log.fd)


@pytest.fixture
def owner(folder):
    """A child owning one real block: ``(Popen, tracker pid, block name)``."""
    child = subprocess.Popen([sys.executable, "-c", OWNER % (SRC, str(folder))],
                             stdout=subprocess.PIPE, text=True, encoding="utf-8")
    tracker, name = child.stdout.readline().split()
    try:
        yield child, int(tracker), name
    finally:
        _kill(child, int(tracker))
        child.stdout.close()
        _unlink(name)


def _kill(child, tracker):
    """Both at once, tracker first: nobody is left to unlink the block."""
    if child.poll() is None:
        os.kill(tracker, getattr(signal, "SIGKILL", signal.SIGTERM))
        child.kill()
    child.wait(10)


def _unlink(name):
    try:
        BLOCKS._posixshmem.shm_unlink("/" + name)
    except FileNotFoundError:
        pass


def _records(folder):
    return [p.read_text(encoding="utf-8") for p in sorted(folder.glob("*"))]


def _dead(folder, text):
    folder.mkdir()
    path = folder / "shm-2147483000-1.log"
    path.write_bytes(text)
    return path


@posix
def test_a_killed_owners_block_is_freed(folder, owner):
    child, tracker, name = owner
    _kill(child, tracker)
    assert block_exists(name) and name in _records(folder)[0]
    MEMORY.claim("lane")                   # what an engine or harness start runs
    assert not block_exists(name) and _records(folder) == []


@posix
def test_the_memory_gate_sweeps_before_it_reads(folder, owner, monkeypatch):
    child, tracker, name = owner
    _kill(child, tracker)
    monkeypatch.setattr(MEMORY, "_SWEPT", [float("-inf")])
    MEMORY._forget_snapshot()
    MEMORY.snapshot()
    assert not block_exists(name)


@posix
def test_a_living_owners_block_is_kept(folder, owner):
    _child, _tracker, name = owner
    assert SWEEP() == 0
    assert block_exists(name) and name in _records(folder)[0]


@posix
def test_a_pid_another_process_holds_now_is_not_the_owner(folder, owner):
    """The owner's record under a pid that was recycled: this process's."""
    child, tracker, name = owner
    _kill(child, tracker)
    path, = folder.glob("*")
    born = path.name.split("-")[2]
    assert born != "x.log"
    path.rename(folder / ("shm-%d-%s" % (os.getpid(), born)))
    assert SWEEP() == 1
    assert not block_exists(name) and _records(folder) == []


@posix
def test_an_owner_whose_birth_is_unknown_is_judged_by_its_pid(folder, owner):
    _child, _tracker, name = owner
    path, = folder.glob("*")
    path.rename(folder / ("shm-%s-x.log" % path.name.split("-")[1]))
    assert SWEEP() == 0 and block_exists(name)


@posix
@pytest.mark.parametrize("text", [
    b"", b"+psm_ab", b"\x00\xff\n", b"psm_ab 1.0\n", b"+psm_ab/../x 1.0\n",
    b"+other 1.0\n", b"+psm_ab 1.0\n-psm_ab\n"])
def test_a_line_that_is_no_record_unlinks_nothing(folder, text, monkeypatch):
    unlinked = []
    monkeypatch.setattr(BLOCKS._posixshmem, "shm_unlink", unlinked.append)
    path = _dead(folder, text)
    assert SWEEP() == 0 and not path.exists() and unlinked == []


@posix
def test_a_cut_record_still_frees_the_whole_lines_before_it(folder, monkeypatch):
    unlinked = []
    monkeypatch.setattr(BLOCKS._posixshmem, "shm_unlink", unlinked.append)
    _dead(folder, b"+psm_ab 1.0\n\xff\n+psm_c")
    assert SWEEP() == 1 and unlinked == ["/psm_ab"]


@posix
@pytest.mark.parametrize("file", ["shm-.log", "shm-0-1.log", "shm-abc-1.log",
                                  "shm-2147483000-y.log", "other"])
def test_a_file_that_names_no_owner_is_left_alone(folder, file, monkeypatch):
    monkeypatch.setattr(BLOCKS._posixshmem, "shm_unlink", lambda _n: 1 / 0)
    folder.mkdir()
    (folder / file).write_bytes(b"+psm_ab 1.0\n")
    assert SWEEP() == 0 and (folder / file).exists()


@posix
def test_a_missing_block_only_drops_its_record(folder):
    _dead(folder, b"+psm_00 1.0\n")
    assert SWEEP() == 0 and _records(folder) == []


@posix
def test_a_block_that_will_not_unlink_keeps_its_record(folder, monkeypatch):
    _dead(folder, b"+psm_00 1.0\n")

    def refuse(_name):
        raise PermissionError
    monkeypatch.setattr(BLOCKS._posixshmem, "shm_unlink", refuse)
    assert SWEEP() == 0 and len(_records(folder)) == 1


@posix
def test_a_forked_child_writes_its_own_record(folder):
    BLOCKS.note("psm_0a")
    child = os.fork()
    if child == 0:
        BLOCKS.drop("psm_0a")              # not this process's to strike
        BLOCKS.note("psm_0b")
        os._exit(0)
    os.waitpid(child, 0)
    mine, = folder.glob("shm-%d-*" % os.getpid())
    theirs, = folder.glob("shm-%d-*" % child)
    assert "+psm_0a" in mine.read_text(encoding="utf-8")
    assert theirs.read_text(encoding="utf-8").startswith("+psm_0b ")
    BLOCKS.drop("psm_0a")
    BLOCKS._leave()
    assert not mine.exists()


@posix
def test_concurrent_sweeps_free_a_block_once(folder, owner):
    child, tracker, name = owner
    _kill(child, tracker)
    gate, got = threading.Barrier(8), []

    def one():
        gate.wait()
        got.append(SWEEP())
    threads = [threading.Thread(target=one) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == [0] * 7 + [1]
    assert not block_exists(name) and _records(folder) == []


@posix
def test_a_block_is_recorded_before_its_data_and_until_it_is_unlinked(
        folder, monkeypatch):
    import numpy as np
    from auto_patch_v2.airport import pool as P
    seen = []

    def note(name, _note=BLOCKS.note):
        _note(name)
        blk = shared_memory.SharedMemory(name=name, track=False)
        seen.append((bytes(blk.buf[:8]), _records(folder)))
        blk.close()
    monkeypatch.setattr(BLOCKS, "note", note)
    one = P.SharedArrays({"a": np.full(8, 7.0)})
    name = one.spec["a"][0]
    (data, (text,)), = seen
    assert data == bytes(8) and text.startswith("+%s " % name)
    two = P.SharedArrays({"a": np.zeros(8)})
    one.close()
    assert _records(folder)[0].endswith("-%s\n" % name)
    two.close()
    assert _records(folder) == [""] and not block_exists(name)


@posix
def test_a_folder_that_cannot_be_written_raises_nothing(folder, tmp_path):
    folder.write_bytes(b"a file")
    BLOCKS.note("psm_00")
    BLOCKS.drop("psm_00")
    assert SWEEP() == 0


@posix
def test_the_records_are_the_accounts_whatever_home_says(monkeypatch, tmp_path):
    """The suite and the lanes redirect HOME and the ledger; the blocks
    they leave must still be found by everyone else."""
    real = BLOCKS.record_dir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(MEMORY.ENV_DIR, str(tmp_path / "ledger"))
    BLOCKS.record_dir.cache_clear()
    assert BLOCKS.record_dir() == real
    from auto_patch_v2.airport.file_witness import _is_machine_state
    assert _is_machine_state(os.path.join(real, "shm-1-1.log"))
    assert _is_machine_state("/proc/1/stat") and not _is_machine_state(__file__)


def test_windows_records_nothing(folder, monkeypatch):
    monkeypatch.setattr(BLOCKS, "_POSIX", False)
    BLOCKS.note("psm_00")
    BLOCKS.drop("psm_00")
    assert SWEEP() == 0 and not folder.exists()
