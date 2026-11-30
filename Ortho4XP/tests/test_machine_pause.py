"""#2307, RULINGS 2026-11-30g: an airport build is paused at its safe points
and goes on, however the pause ends.  Real processes holding a few tens of
megabytes in a private ledger with a private room (``machine_pause_hog``);
every process signalled here is one this file started."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import O4_Download_Manager as DOWNLOADS  # noqa: E402
import O4_File_Lock as FILE_LOCK  # noqa: E402
import O4_Machine_Builds as BUILDS  # noqa: E402
import O4_Machine_Governor as GOVERNOR  # noqa: E402
import O4_Machine_Memory as MEMORY  # noqa: E402
import O4_Machine_Pause as PAUSE  # noqa: E402
import O4_Machine_Slots as SLOTS  # noqa: E402
import O4_Parallel_Utils as PU  # noqa: E402
import test_machine_memory_ledger as _LEDGER  # noqa: E402

machine, _as, HEADROOM = _LEDGER.machine, _LEDGER._as, _LEDGER.HEADROOM
HOG = str(Path(__file__).resolve().parent / "machine_pause_hog.py")
#: the platforms that say what a process holds (a governor runs nowhere else)
footprints = pytest.mark.skipif(sys.platform != "darwin",
                                reason="no footprint, no governor")
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


@pytest.fixture(autouse=True)
def _no_build_here(monkeypatch):
    monkeypatch.setattr(PAUSE, "POLL_S", 0.02)
    yield
    PAUSE.serve(None)
    os.environ.pop(MEMORY.ENV_BUILD, None)
    BUILDS._CURRENT.clear()


@pytest.fixture
def ledger(monkeypatch, tmp_path):
    """A private ledger and slot session, this process the app."""
    monkeypatch.setenv(MEMORY.ENV_DIR, str(tmp_path / "ledger"))
    (tmp_path / "slots").mkdir()
    monkeypatch.setenv(SLOTS.ENV_DIR, str(tmp_path / "slots"))
    monkeypatch.setenv(SLOTS.ENV_CAPACITY, "8")
    monkeypatch.delenv(SLOTS.ENV_UNGATED, raising=False)
    _as(monkeypatch, "G", "app")
    for key in ("snapshot_s", "table_s", "fresh_s"):
        monkeypatch.setitem(MEMORY.BUDGET, key, 0.0)
    return tmp_path


@pytest.fixture(params=("fork", "posix_spawn"))
def launcher(request, monkeypatch):
    """How ``multiprocessing`` starts a worker: the stdlib's launcher, and
    the engine's on macOS (#2309), which the engine's processes install."""
    import multiprocessing.util

    import O4_Process_Environment as PE
    monkeypatch.setattr(multiprocessing.util, "spawnv_passfds",
                        multiprocessing.util.spawnv_passfds)
    if request.param == "posix_spawn":
        assert PE.spawn_workers_without_fork()
    return request.param


class _Started:
    """The processes one test starts; each is ended however it ends."""

    def __init__(self):
        self.procs = []

    def __call__(self, *args):
        proc = subprocess.Popen([sys.executable, HOG, *map(str, args)])
        self.procs.append(proc)
        return proc


@pytest.fixture
def start():
    started = _Started()
    yield started
    for proc in started.procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)


def _until(test, seconds=30.0, step=0.02):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = test()
        if got:
            return got
        time.sleep(step)
    raise AssertionError("TIMED_OUT")


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _parked(ident):
    return MEMORY._builds_stated().get(ident, {}).get("parked")


# -- real builds ------------------------------------------------------------

@footprints
def test_growing_builds_stay_inside_a_private_room(ledger, start, monkeypatch):
    """Three builds that would grow to 240 MB together in a room of 170 MB
    above what they hold at the start: the governor pauses and resumes real
    processes, the room holds, and every build ends with ALL its work, in
    the process that began it."""
    monkeypatch.setitem(MEMORY.BUDGET, "guard_gb", 0.0)
    monkeypatch.setattr(MEMORY, "XPLANE_NAMES", frozenset())
    monkeypatch.setattr(SLOTS, "headroom_gigabytes", lambda: 0.0)
    monkeypatch.setattr(PU, "machine_memory_pressure", lambda: "normal")
    monkeypatch.setattr(GOVERNOR, "EPS_GB", 0.002)
    monkeypatch.setattr(GOVERNOR, "LOOK_S", 0.6)
    procs = {i: start("hog", ledger / i, 80, 3.0, i) for i in ("a", "b", "c")}
    _until(lambda: len(MEMORY._builds_stated()) == 3)
    state = {"held": 0.0}

    def available():
        return state["room"]
    rows = MEMORY._build_rows([], MEMORY._builds_stated(),
                              MEMORY.process_table())
    state["room"] = sum(r["held"] for r in rows) + 0.170
    monkeypatch.setattr(PU, "machine_available_memory_gigabytes", available)
    # what they hold leaves the room (no reservation records here)
    monkeypatch.setattr(GOVERNOR, "_free_room", lambda snap: state["room"] - sum(
        r["held"] for r in snap.builds))
    governor = GOVERNOR.Governor()
    worst, seen = 0.0, set()
    end = time.monotonic() + 60
    while any(p.poll() is None for p in procs.values()):
        assert time.monotonic() < end, "TIMED_OUT"
        governor.poll()
        seen |= set(governor.parked)
        rows = MEMORY._build_rows([], MEMORY._builds_stated(),
                                  MEMORY.process_table())
        worst = max(worst, sum(r["held"] for r in rows))
        time.sleep(0.05)
    governor.close()
    assert [p.returncode for p in procs.values()] == [0, 0, 0]
    assert seen, "nothing was paused"
    assert worst <= state["room"] + 0.040      # one step and one poll each
    for i, proc in procs.items():
        got = json.loads((ledger / i).read_text(encoding="utf-8"))
        assert got["pid"] == proc.pid
        assert got["bytes"] == 40 * int(80 * (1 << 20) / 40)
        assert got["events"] == ["park", "resume"] * (len(got["events"]) // 2)
        assert got["peaks"] and max(got["peaks"][0][2]) > 0.07
        # the phase's seconds are work: the pause is not in them
        assert got["peaks"][0][1] < 3.0 + 4.0
    assert MEMORY._builds_stated() == {}


@posix
@footprints
def test_a_killed_governor_frees_its_builds(ledger, start):
    """The process that asked is gone: the build goes on and ends."""
    governor = start("governor", "hog1")
    hog = start("hog", ledger / "out", 20, 1.0, "hog1")
    _until(lambda: _parked("hog1"))
    time.sleep(0.3)
    assert hog.poll() is None
    governor.send_signal(signal.SIGKILL)
    governor.wait(timeout=30)
    assert hog.wait(timeout=30) == 0
    got = json.loads((ledger / "out").read_text(encoding="utf-8"))
    assert got["paused"] > 0.2 and got["events"][-1] == "resume"


@posix
@footprints
def test_a_hung_governor_frees_its_builds(ledger, start, monkeypatch):
    """Its record still locked, its stamps too old: no build waits for it."""
    request = MEMORY.ask_pause(None, ["hog2"], False)
    hog = start("hog", ledger / "out", 20, 1.0, "hog2")
    _until(lambda: _parked("hog2"))
    assert request.restate(since=time.time() - MEMORY.BUDGET["pause_ttl_s"] - 1)
    assert hog.wait(timeout=30) == 0
    request.release()


@posix
@footprints
def test_a_parked_build_dies_with_its_parent(ledger, start, launcher):
    """The tile's process is killed while its build is parked (an app quit,
    a crash): the build wakes and exits; it holds nothing after."""
    pidfile, out = ledger / "pid", ledger / "out"
    parent = start("parent", pidfile, out, launcher)
    pid = int(_until(lambda: pidfile.exists()
                     and pidfile.read_text(encoding="utf-8").strip()))
    time.sleep(0.3)
    assert _alive(pid) and not out.exists()
    parent.send_signal(signal.SIGKILL)
    parent.wait(timeout=30)
    _until(lambda: not _alive(pid), 20.0)
    assert MEMORY._builds_stated() == {} and MEMORY.paused_builds() == set()
    assert not out.exists()


@posix
@footprints
def test_stop_while_paused_ends_the_build(ledger, start):
    """Stop ends in SIGTERM (``parallel._escalate_cancel``,
    ``driver._teardown_pool``): a parked build obeys it at once."""
    request = MEMORY.ask_pause(None, ["hog3"], False)
    hog = start("hog", ledger / "out", 20, 1.0, "hog3")
    _until(lambda: _parked("hog3"))
    began = time.monotonic()
    hog.terminate()
    assert hog.wait(timeout=30) == -signal.SIGTERM
    assert time.monotonic() - began < 10.0
    assert MEMORY._builds_stated() == {}
    request.release()


@posix
@footprints
def test_a_build_that_only_computes_is_paused_without_a_safe_point(ledger, start):
    """Minutes of computation between two safe points: the interrupt finds
    it, it parks, and it goes on to its end."""
    request = MEMORY.ask_pause(None, ["q1"], False)
    hog = start("quiet", ledger / "out", 2.0, "q1", "compute")
    _until(lambda: _parked("q1"))
    time.sleep(2.5)                        # its 2 s would be over
    assert hog.poll() is None and _parked("q1")
    request.release()
    assert hog.wait(timeout=30) == 0
    events = json.loads((ledger / "out").read_text(encoding="utf-8"))
    assert events == ["park", "resume"]


@posix
@footprints
@pytest.mark.parametrize("how", ("lock", "wait"))
def test_the_interrupt_parks_no_build_that_holds_or_waits(ledger, start, how):
    request = MEMORY.ask_pause(None, ["q2"], False)
    hog = start("quiet", ledger / "out", 2.0, "q2", how)
    assert hog.wait(timeout=60) == 0
    assert json.loads((ledger / "out").read_text(encoding="utf-8")) == []
    request.release()


def _frames(*names):
    frame = None
    for name, function in names:
        frame = SimpleNamespace(f_globals={"__name__": name}, f_back=frame,
                                f_code=SimpleNamespace(co_name=function))
    return frame


@pytest.mark.parametrize("names, safe", (
    ((("auto_patch.engine_v2", "build_write_verify_one_v2"),
      ("auto_patch_v2.pipeline.build", "build"), ("shapely.ops", "union")), True),
    ((("auto_patch_v2.airport.pool", "_run"), ("auto_patch_v2.x", "f")), True),
    ((("auto_patch_v2.pipeline.build", "build"),), False),     # no build's
    ((("auto_patch.engine_v2", "build_write_verify_one_v2"),
      ("auto_patch_v2.airport.dsf_mesh", "stream_text"),
      ("subprocess", "wait")), False),
    ((("auto_patch.engine_v2", "build_write_verify_one_v2"),
      ("auto_patch_v2.airport.pool", "share"), ("enum", "x")), False),
    ((("auto_patch.engine_v2", "build_write_verify_one_v2"),
      ("O4_Machine_Memory", "admission")), False),
    ((("auto_patch.engine_v2", "build_write_verify_one_v2"),
      ("auto_patch.engine_v2", "_out")), False)))
def test_where_the_interrupt_may_park(names, safe):
    import O4_Machine_Interrupt as INTERRUPT
    assert INTERRUPT._computing(_frames(*names)) is safe


@pytest.fixture
def small_room(ledger, monkeypatch):
    """A private machine: 10 GB nobody else uses, ``room`` of it (GB) to
    give, the sizes of real processes."""
    state = {"room": 1.0}
    monkeypatch.setitem(MEMORY.BUDGET, "guard_gb", 0.0)
    monkeypatch.setattr(MEMORY, "XPLANE_NAMES", frozenset())
    monkeypatch.setattr(SLOTS, "headroom_gigabytes", lambda *a: 0.0)
    monkeypatch.setattr(PU, "machine_memory_pressure", lambda: "normal")
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: 10.0)
    monkeypatch.setattr(PU, "available_ignores_resident", lambda: False)

    def available():                       # what its builds hold is gone
        held = sum(r["held"] for r in MEMORY._build_rows(
            [], MEMORY._builds_stated(), MEMORY.process_table()))
        return state["room"] - held
    monkeypatch.setattr(PU, "machine_available_memory_gigabytes", available)
    monkeypatch.setattr(GOVERNOR, "EPS_GB", 0.002)
    monkeypatch.setattr(GOVERNOR, "LOOK_S", 0.6)
    return state


def _queue(ledger, jobs, on_tick=lambda: None, stop=None):
    """Run ``jobs`` (``{name: (peak MB, seconds)}``) as a tile's airport
    queue does: the gate, one worker process each, the driver's teardown."""
    import concurrent.futures as futures
    import multiprocessing as mp

    import machine_pause_hog as hogs
    from auto_patch import driver, slot_gated_pool
    gate = BUILDS.Gate({n: {"icao": n, "est": s, "gb": mb / 1024.0,
                            "points": [], "starts": {}}
                        for n, (mb, s) in jobs.items()}, (1, 2))
    began, results, procs = [], [], []

    def start(name):
        began.append(name)
        ex = futures.ProcessPoolExecutor(1, mp_context=mp.get_context("spawn"))
        fut = ex.submit(hogs.worker, str(ledger / name), gate.jobs[name],
                        *jobs[name])
        procs.extend((ex._processes or {}).values())
        return ex, fut

    def done(name, future):
        results.append((name, future.exception() or future.result()))

    def teardown(ex, fut, name):
        driver._teardown_pool(ex, [], {fut: name},
                              set() if fut.done() else {fut}, deadline_s=1.0)
    try:
        slot_gated_pool.run(
            sorted(jobs, key=lambda n: -jobs[n][1]), width=4, start=start,
            on_done=done, label=str, stop=stop,
            gb=lambda n: jobs[n][0] / 1024.0, gate=gate, poll_s=0.05,
            teardown=teardown, on_tick=on_tick)
    finally:
        left = [p for p in procs if p.is_alive()]
    return began, dict(results), left


class _Polling:
    """A governor polling on its own thread, as the run's ticker does."""

    def __enter__(self):
        self.governor, self.seen = GOVERNOR.Governor(), set()
        self.stop = threading.Event()
        self.governor.poll()               # the plan answers from here on
        self.thread = threading.Thread(target=self._run)
        self.thread.start()
        return self

    def _run(self):
        while not self.stop.wait(0.1):
            self.governor.poll()
            self.seen |= {r["icao"] for r in self.governor.parked.values()}

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(30)
        self.governor.close()


@footprints
def test_a_tiles_queue_under_the_plan_and_the_governor(ledger, small_room,
                                                       launcher):
    """S1 to S3 with real processes: four builds that book 40 MB and grow to
    160 each, in a room that cannot hold them all, and that is gone once two
    run (a test that waited for a loaded machine to collide would pass or
    fail by its load): the plan starts them by their guesses, the governor
    pauses, and all four end with their work."""
    small_room["room"] = 0.65

    def tick():
        if polling.seen:
            small_room["room"] = 0.65
        elif len(MEMORY._builds_stated()) >= 2:
            small_room["room"] = 0.05
    with _Polling() as polling:
        began, results, left = _queue(
            ledger, {n: (160, s) for n, s in
                     (("a", 4.0), ("b", 3.5), ("c", 3.0), ("d", 2.5))},
            on_tick=tick)
    assert sorted(results) == ["a", "b", "c", "d"] and not left
    assert began[0] == "a"                 # the longest first
    assert {r["bytes"] for r in results.values()} == {40 * (4 << 20)}
    assert polling.seen, "nothing was paused"
    assert MEMORY._builds_stated() == {} and MEMORY.waiting_builds() == []
    assert not [n for n in os.listdir(MEMORY.ledger_dir())
                if n.startswith(("r-", "b-", "q-", "pause-"))]
    assert SLOTS.try_take(8, gb=0.0).count == 8   # every slot came back


@footprints
def test_a_stopped_run_ends_its_parked_builds(ledger, small_room, launcher):
    """Stop pressed while builds are parked: the queue ends abnormally, the
    teardown ends each worker, parked or not; nothing holds memory, a slot
    or a lock after."""
    class Stop(Exception):
        pass

    def stop():
        if polling.seen:
            raise Stop()
        if len(MEMORY._builds_stated()) == 2:
            small_room["room"] = 0.05
    with _Polling() as polling:
        with pytest.raises(Stop):
            _queue(ledger, {"a": (120, 20.0), "b": (120, 18.0)}, on_tick=stop)
    assert _until(lambda: MEMORY._builds_stated() == {} and True)
    assert SLOTS.try_take(8, gb=0.0).count == 8
    assert not (ledger / "a").exists() and not (ledger / "b").exists()


@footprints
def test_memory_back_resumes_every_build(ledger, small_room, launcher):
    """Another program takes all the room, then gives it back."""
    with _Polling() as polling:
        def tick():
            if polling.seen:
                small_room["room"] = 4.0
            elif len(MEMORY._builds_stated()) == 3:
                small_room["room"] = 0.05
        _began, results, _left = _queue(
            ledger, {n: (80, 4.0) for n in ("a", "b", "c")}, on_tick=tick)
    assert len(results) == 3 and polling.seen
    assert all(r["events"] == ["park", "resume"] * (len(r["events"]) // 2)
               for r in results.values())


@footprints
def test_a_parked_build_states_no_growth_and_learns_it_anew(ledger, start):
    """D1 of the 2026-11-30 run: 1.9 GB/s, the rate it was stopped at, was
    still its growth 905 s later."""
    hog = start("hog", ledger / "out", 80, 6.0, "d1")
    _until(lambda: MEMORY._builds_stated().get("d1", {}).get("rate", 0.0) > 0.0)
    request = MEMORY.ask_pause(None, ["d1"], False)
    _until(lambda: _parked("d1"))
    for _ in range(5):
        stated = MEMORY._builds_stated()["d1"]
        assert stated["parked"] and stated["rate"] == 0.0
        time.sleep(0.15)
    held = stated["held"]
    request.release()
    _until(lambda: MEMORY._builds_stated().get("d1", {}).get("rate", 0.0) > 0.0)
    assert MEMORY._builds_stated()["d1"]["held"] >= held - 0.02
    assert hog.wait(timeout=60) == 0


@footprints
def test_a_parked_build_sees_stop_within_two_seconds(ledger, small_room, launcher):
    """Stop pressed (the tile's red flag) while its builds are parked: their
    processes end and the queue returns, with no error and nothing held."""
    pressed = []

    def tick():
        if len(MEMORY._builds_stated()) == 2:
            small_room["room"] = 0.05
        if len(polling.seen) and not pressed:
            pressed.append(time.monotonic())
    with _Polling() as polling:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(GOVERNOR, "_decide", lambda rows, *a: (
                {r["id"] for r in rows} if len(rows) == 2 or pressed else set(),
                "", False))
            began, results, left = _queue(
                ledger, {"a": (60, 30.0), "b": (60, 28.0)}, on_tick=tick,
                stop=lambda: bool(pressed))
    ended = time.monotonic() - pressed[0]
    assert sorted(began) == ["a", "b"] and not left
    assert all(isinstance(r, BaseException) for r in results.values())
    assert ended < 4.0    # both, the teardowns too
    assert MEMORY._builds_stated() == {} and SLOTS.try_take(8, gb=0.0).count == 8


def _pool_task(_state, k):
    time.sleep(0.05)
    return k * k


@footprints
def test_a_parked_build_starts_no_pool_task_and_goes_on(ledger, monkeypatch,
                                                        launcher):
    """A real pool: while its build is parked no task starts, its machine
    slots go back, its stall clock stands still, and the answers are the
    serial ones."""
    from auto_patch_v2.airport import pool as POOL
    monkeypatch.setattr(PU, "machine_available_memory_gigabytes", lambda: 500.0)
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: 500.0)
    monkeypatch.setattr(PU, "available_ignores_resident", lambda: False)
    monkeypatch.setattr(PU, "machine_memory_pressure", lambda: "normal")
    monkeypatch.setattr(MEMORY, "XPLANE_NAMES", frozenset())
    POOL.configure(None)
    seen = {}
    request = [None]
    done = threading.Event()

    def ask_then_free():
        time.sleep(0.6)
        request[0] = MEMORY.ask_pause(None, ["pooled"], False)
        _until(PAUSE.parked)
        job = pool._feeder._jobs[0]
        _until(lambda: pool._held.count == 0)  # the feeder's next looks
        seen["held"] = pool._held.count
        seen["queued"] = len(job.queue)
        seen["parked"] = PAUSE.parked()
        time.sleep(2.0)                    # past the pool's stall
        seen["still"] = len(job.queue)
        request[0].release()
        done.set()
    job = {"id": "pooled", "icao": "X", "est": 60.0, "gb": 1.0, "points": [],
           "starts": {}}
    try:
        with BUILDS.Running(job):
            pool = POOL.WorkPool(workers=2, stall_s=1.5)
            with pool:
                thread = threading.Thread(target=ask_then_free)
                thread.start()
                got = pool.try_map(_pool_task, range(120))
                thread.join(60)
    finally:
        POOL.configure(1)
    assert done.is_set() and got == [k * k for k in range(120)]
    assert not pool.fell_back
    assert seen["parked"] and seen["queued"] == seen["still"] > 0
    assert seen["held"] == 0


# -- safe points and locks --------------------------------------------------

def _asked_for(n):
    """``ask()`` true for the first ``n`` calls."""
    left = [n]

    def ask():
        left[0] -= 1
        return left[0] >= 0
    return ask


@pytest.fixture
def parks(monkeypatch):
    """A build in this thread that is always asked to pause: what it waits
    (each wait ends at once)."""
    waits = []
    state = {"ask": True}

    def ask():
        state["ask"] = not state["ask"]
        return not state["ask"]
    PAUSE.serve(ask, on_park=lambda: waits.append("park"))
    monkeypatch.setattr(PAUSE, "POLL_S", 0.0)
    return waits


def _hold(kind, tmp_path):
    if kind == "admission":
        return MEMORY.admission()
    if kind == "file lock":
        return FILE_LOCK.hold_file_lock(str(tmp_path / "cache.json"))
    if kind == "flight":
        return DOWNLOADS.hold_flight(str(tmp_path / "x.lock"))
    if kind == "class":
        return SLOTS.hold_class("net:example", 1)
    return PAUSE.holding()


@pytest.mark.parametrize("kind", ("admission", "file lock", "flight", "class",
                                  "nested"))
def test_no_build_is_paused_holding_a_lock_others_wait_for(kind, ledger,
                                                           parks):
    """THE LOCK CENSUS: every cross-process lock a build can take marks its
    block (``O4_Machine_Pause.holding``); the same safe point parks after."""
    with _hold(kind, ledger):
        for _ in range(5):
            assert PAUSE.checkpoint() == 0.0
        with PAUSE.holding():
            PAUSE.checkpoint()
        PAUSE.checkpoint()
    assert parks == []
    PAUSE.checkpoint()
    assert parks == ["park"]


def test_the_airports_flight_alone_may_be_held(ledger, parks):
    """Who waits for a straddling airport's flight holds nothing (its queue
    defers it), so its holder may be paused."""
    with DOWNLOADS.hold_flight(str(ledger / "a.lock"), pausable=True):
        PAUSE.checkpoint()
    assert parks == ["park"]


def test_a_transfer_under_its_flight_is_never_paused(ledger, parks):
    def move(temporary, stop):
        PAUSE.checkpoint()
        Path(temporary).write_bytes(b"x")
        return True
    resource = DOWNLOADS.Resource(key="f", target=str(ledger / "f.bin"),
                                  url="http://example/f")
    assert DOWNLOADS.fetch(resource, transfer=move).ok
    assert parks == []


def test_only_the_builds_own_thread_parks(parks):
    waited = []
    thread = threading.Thread(target=lambda: waited.append(PAUSE.checkpoint()))
    thread.start()
    thread.join(10)
    assert waited == [0.0] and parks == []


@pytest.mark.parametrize("kind", ("admission", "file lock", "flight", "class"))
def test_a_parked_builds_locks_are_free_to_another_process(kind, ledger):
    """The lock taken while this build waits at a safe point."""
    code = ("import sys; sys.path.insert(0, %r); sys.path.insert(0, %r)\n"
            "from pathlib import Path\n"
            "import test_machine_pause as T\n"
            "with T._hold(%r, Path(%r)) as held: print('got')\n"
            % (str(SRC), str(Path(__file__).parent), kind, str(ledger)))
    answers = []

    def other():
        answers.append(subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True,
            timeout=60).stdout.strip())
    thread = threading.Thread(target=other)
    with _hold(kind, ledger):
        pass
    PAUSE.serve(lambda: thread.is_alive())
    thread.start()
    assert PAUSE.checkpoint() > 0.0        # parked until the other is done
    assert answers[0].endswith("got")


def test_a_pause_takes_its_seconds_and_an_unreadable_request_takes_none():
    PAUSE.serve(_asked_for(4))
    waited = PAUSE.checkpoint()
    assert waited >= 0.04 and PAUSE.paused_seconds() == pytest.approx(waited)
    PAUSE.serve(lambda: 1 / 0)
    assert PAUSE.checkpoint() == 0.0


def test_the_machines_clock_jumping_ends_no_pause(ledger, monkeypatch):
    """Sleep and wake: the governor sleeps with its build.  A request too
    old on waking frees the build until the next stamp asks it again."""
    request = MEMORY.ask_pause(None, ["x"], False)
    assert MEMORY.paused_builds() == {"x"}
    real = time.time
    monkeypatch.setattr(MEMORY.time, "time", lambda: real() + 3600.0)
    assert MEMORY.paused_builds() == set()
    request = MEMORY.ask_pause(request, ["x"], False)
    assert MEMORY.paused_builds() == {"x"}
    request.release()
    assert MEMORY.paused_builds() == set()


def test_only_builds_of_the_governors_session_are_asked(ledger, monkeypatch):
    request = MEMORY.ask_pause(None, ["x"], False)
    _as(monkeypatch, "other", "app")
    assert MEMORY.paused_builds() == set()
    request.release()


def test_one_governor_a_session(ledger, monkeypatch):
    """A second run of the session shows the pauses and asks for none;
    it governs once the first has closed."""
    monkeypatch.setattr(PU, "process_footprint_gigabytes", lambda pid, **kw: 1.0)
    first, second = GOVERNOR.Governor(), GOVERNOR.Governor()
    first.poll()
    second.poll()
    assert first._request is not None and second._request is None
    first.close()
    second.poll()
    assert second._request is not None and len(MEMORY._requests()) == 1
    second.close()
    assert MEMORY._requests() == []


def test_a_build_nothing_is_known_of_takes_its_slot_as_before(governed):
    import concurrent.futures as futures

    from auto_patch import slot_gated_pool
    gate = BUILDS.Gate({"x": _job("X", 10, 1.0), "unknown": None})
    began = []

    def start(task):
        began.append(task)
        done = futures.Future()
        done.set_result(task)
        return None, done
    slot_gated_pool.run(["unknown", "x"], width=1, start=start, label=str,
                        gate=gate, on_done=lambda *a: None, gb=lambda t: 1.0,
                        teardown=lambda *a: None, poll_s=0.01)
    assert sorted(began) == ["unknown", "x"]


def test_two_builds_of_one_queue_start_in_one_poll(governed):
    """The one just started still stands in the queue's record: it is not
    counted twice (70 GB for 39 + 30 of 78.8)."""
    gate = BUILDS.Gate({"a": _job("A", 200, 39.0), "b": _job("B", 100, 30.0)})
    gate.wait(["a", "b"])
    held = [gate.take("a"), gate.take("b")]
    assert [h.count for h in held] == [1, 1]
    for h in held:
        h.release()
    gate.close()


def test_the_locks_dead_governors_left_are_swept(ledger, monkeypatch):
    """D3: shutdown, quit and kill -9 end the process before its run could
    close its governor; a live session's lock stays."""
    monkeypatch.setattr(PU, "process_footprint_gigabytes", lambda pid, **kw: 1.0)
    folder = Path(MEMORY.ledger_dir())
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("s51895-1", "s57668-2", "s58839-3"):
        (folder / ("governor-%s.lock" % name)).write_bytes(b"")
    alive = SLOTS.try_os_lock(str(folder / "governor-other.lock"))
    governor = GOVERNOR.Governor()
    governor.poll()
    assert sorted(p.name for p in folder.glob("governor-*")) \
        == ["governor-G.lock", "governor-other.lock"]
    governor.close()
    SLOTS.release_os_lock(alive)
    assert [p.name for p in folder.glob("governor-*")] == ["governor-other.lock"]


def test_a_cold_tile_starts_what_its_terrain_may_jump_to(governed):
    """D2: nine airports over a 4.24 GB raster, 78.8 GB of room: each may
    jump to 21.6, so three start, not all nine by their seconds (3.0 each)."""
    gate = BUILDS.Gate({str(k): dict(_job(str(k), 100 - k, 3.0, []), points=[],
                                     reserve=5.1 * 4.24) for k in range(9)})
    gate.wait([str(k) for k in range(9)])
    held = [gate.take(str(k)) for k in range(9)]
    assert sum(h.count for h in held) == 3
    for h in held:
        h.release()
    gate.close()


def test_a_planned_wait_says_so_on_its_tiles_row(governed, monkeypatch):
    """D5: a tile all of whose airports wait, none running, showed "auto-patch
    1/9" for minutes."""
    from o4_engine import events as EVENTS
    from o4_engine import parallel
    monkeypatch.setattr(GOVERNOR, "_governs", lambda: True)
    gate = BUILDS.Gate({"a": _job("A", 100, 90.0)}, (49, 2))
    gate.wait(["a"])
    sent = []
    run = parallel.ParallelBuildRun(
        SimpleNamespace(_emit=sent.append, _run_finished=lambda: None),
        [(49, 2)], "P", 16, "", (True, False, False), 2)
    run._children = [SimpleNamespace(
        tile=(49, 2), running_step="vector", retired=False, cancelling=False,
        live_remaining=None, step_class="compute", process=None)]
    governed.request.release()
    run._governor.poll()
    assert run._governor.waiting == {(49, 2): (90.0, pytest.approx(100.0))}
    run._announce_memory_waits()
    (wait,) = [e for e in sent if isinstance(e, EVENTS.MemoryWait)]
    assert (wait.lat, wait.step_key, wait.resolved) == (49, "vector", False)
    assert wait.message.startswith("Waiting for memory: needs about 90 GB")
    held = gate._got(SLOTS.try_take(1, gb=0.0, what="a"), gate.jobs["a"], "a")
    run._governor.poll()
    run._announce_memory_waits()
    assert sent[-1].resolved and run._governor.waiting == {}
    held.release()
    gate.close()
    run._governor.close()


def test_what_pool_workers_booked_is_in_every_other_builds_way(governed):
    """Six workers of 3 GB a build has just started: another build's start
    counts them at once, not when they have grown."""
    job = dict(_job("A", 100, 5.0, []), points=[], id="a")
    record = MEMORY._write_record("b", MEMORY._body(
        5.0, pid=901, **{k: v for k, v in job.items() if k != "gb"}, w=10.0,
        at=time.time(), rate=0.0, held=4.0, parked=False))
    governed.rss[901] = 4.0
    before = MEMORY._counted_outstanding(MEMORY.snapshot())
    pool = MEMORY.reserve(18.0, "airport A pool", pid=901)
    assert MEMORY._counted_outstanding(MEMORY.snapshot()) >= before + 16.0
    pool.release()
    record.release()


def test_a_build_being_torn_down_is_no_plans(governed):
    gate = BUILDS.Gate({"a": _job("A", 100, 30.0)})
    gate.wait(["a"])
    held = gate.take("a")
    assert len(MEMORY.snapshot().builds) == 1
    gate.ended(held)
    snap = MEMORY.snapshot()
    assert snap.builds == [] and MEMORY._counted_outstanding(snap) == 0.0
    held.release()
    gate.close()


def test_a_lane_or_an_ungated_session_governs_nothing(ledger, monkeypatch):
    monkeypatch.setattr(PU, "process_footprint_gigabytes", lambda pid, **kw: 1.0)
    assert GOVERNOR._governs()
    monkeypatch.setattr(PU, "process_footprint_gigabytes", lambda pid, **kw: None)
    assert not GOVERNOR._governs()         # Windows, Linux: admission only
    monkeypatch.setattr(PU, "process_footprint_gigabytes", lambda pid, **kw: 1.0)
    for role in ("lane", "cli"):
        _as(monkeypatch, "L", role)
        assert not GOVERNOR._governs()
    _as(monkeypatch, "G", "app")
    monkeypatch.setenv(SLOTS.ENV_UNGATED, "1")
    assert not GOVERNOR._governs()


# -- the plan on the ledger -------------------------------------------------

def _job(name, est, gb, points=None):
    return {"icao": name, "est": est, "gb": gb, "starts": {},
            "points": points or [[0, gb], [est, gb]]}


@pytest.fixture
def governed(machine, monkeypatch, tmp_path):
    (tmp_path / "slots").mkdir()
    monkeypatch.setenv(SLOTS.ENV_DIR, str(tmp_path / "slots"))
    monkeypatch.setenv(SLOTS.ENV_CAPACITY, "16")
    _as(monkeypatch, "A", "app")
    monkeypatch.setattr(BUILDS, "ANSWER_S", 0.0)
    machine.request = MEMORY.ask_pause(None, [], False)
    yield machine
    machine.request.release()


def test_the_longest_of_every_tile_starts_first(governed):
    """100 GB free, 19.2 kept, 2 guard: 78.8.  The other tile's 60 GB build
    is longer, so this tile's 30 GB one waits for it; a short one fits."""
    here = BUILDS.Gate({"b": _job("B", 300, 30.0), "c": _job("C", 5, 10.0)})
    there = BUILDS.Gate({"a": _job("A", 900, 60.0)})
    here.wait(["b", "c"])
    there.wait(["a"])
    assert here.open()
    assert not here.take("b").count
    small = here.take("c")
    assert small.count == 1
    big = there.take("a")
    assert big.count == 1
    assert {r["id"] for r in MEMORY.snapshot().builds} \
        == {here.jobs["c"]["id"], there.jobs["a"]["id"]}
    for thing in (small, big, here, there):
        (thing.release if hasattr(thing, "release") else thing.close)()


def test_a_lane_counts_the_flat_bookings_the_app_its_plan(governed, monkeypatch):
    """A build whose 40 GB come only in its last phase and one that ends
    before it: the app counts the worst moment, a lane every booking."""
    gate = BUILDS.Gate({"late": _job("L", 1000, 40.0, [
        [0, 1.0], [800, 1.0], [800, 40.0], [1000, 40.0]]),
        "early": _job("E", 200, 40.0)})
    gate.wait(["late", "early"])
    held = [gate.take("late"), gate.take("early")]
    assert [h.count for h in held] == [1, 1]
    assert MEMORY._counted_outstanding(MEMORY.snapshot()) == pytest.approx(41.0)
    _as(monkeypatch, "L", "lane")
    assert MEMORY._counted_outstanding(MEMORY.snapshot()) == pytest.approx(80.0)
    for h in held:
        h.release()
    gate.close()


def test_nothing_is_admitted_while_the_governor_holds(governed):
    gate = BUILDS.Gate({"a": _job("A", 100, 1.0)})
    gate.wait(["a"])
    governed.request = MEMORY.ask_pause(governed.request, ["x"], True)
    assert not gate.take("a").count
    verdict = MEMORY.admits(1.0, HEADROOM, idle=True)
    assert not verdict.ok and verdict.contended and "paused" in verdict.text
    governed.request = MEMORY.ask_pause(governed.request, [], False)
    held = gate.take("a")
    assert held.count == 1 and MEMORY.admits(1.0, HEADROOM).ok
    held.release()
    gate.close()


def test_pressure_admits_nothing_new(governed):
    gate = BUILDS.Gate({"a": _job("A", 100, 1.0)})
    gate.wait(["a"])
    governed.pressure = "critical"
    assert not gate.take("a").count
    gate.close()


def test_without_a_governor_the_queue_takes_slots_as_before(governed):
    gate = BUILDS.Gate({"a": _job("A", 100, 1.0)})
    assert gate.open()
    governed.request.release()
    assert not gate.open()
    assert not MEMORY.snapshot().governed


def test_a_build_nothing_fits_beside_starts_when_nothing_runs(governed):
    gate = BUILDS.Gate({"a": _job("A", 100, 500.0)})
    gate.wait(["a"])
    held = gate.take("a")
    assert held.count == 1
    held.release()
    gate.close()


def test_a_steps_lease_is_not_topped_up_for_its_planned_build(governed):
    """The build's growth past its booking is the plan's to count; a lease
    topped up with it would be booked a second time."""
    governed.rss = {900: 1.0}
    lease = MEMORY.reserve(3.0, "vector step", pid=900, step=True)
    job = dict(_job("A", 100, 5.0), id="a")
    slot = MEMORY.reserve(5.0, "airport A", pid=900, build=job)
    record = MEMORY._write_record("b", MEMORY._body(
        5.0, pid=901, **{k: v for k, v in job.items() if k != "gb"}, w=10.0,
        at=time.time(), rate=0.0, held=9.0, parked=False))
    governed.extra = [(901, 900, int(9.0 * _LEDGER.GIB), "python")]
    assert lease.lease_and_growth() == pytest.approx((3.0, 0.0))
    snap = MEMORY.snapshot()
    assert snap.unplanned_gb == pytest.approx(3.0)
    assert [(r["held"], r["begun"]) for r in snap.builds] == [(9.0, True)]
    for thing in (record, slot, lease):
        thing.release()


def test_the_queue_of_a_tile_starts_what_the_plan_starts(governed, monkeypatch):
    import concurrent.futures as futures

    from auto_patch import slot_gated_pool
    gate = BUILDS.Gate({"x": _job("X", 10, 60.0), "y": _job("Y", 100, 60.0)})
    began = []

    def start(task):
        began.append(task)
        done = futures.Future()
        if task == "x" or len(began) > 1:
            done.set_result(task)
        else:
            threading.Timer(0.2, done.set_result, (task,)).start()
        return None, done
    slot_gated_pool.run(["x", "y"], width=2, start=start, label=str, gate=gate,
                        gb=lambda t: 60.0, on_done=lambda *a: None,
                        teardown=lambda *a: None, poll_s=0.01)
    assert began == ["y", "x"]             # the longest, then the one after
    assert MEMORY.waiting_builds() == []


# -- the records and the rows -----------------------------------------------

def test_the_phase_peaks_become_the_plans_profile(tmp_path, monkeypatch):
    from o4_engine import airport_time_model as ATM
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: 128.0)
    monkeypatch.setattr(ATM, "size_km", lambda icao: None)
    store = str(tmp_path)
    assert ATM.job("AAAA", store)["points"] == []
    ATM.note_phases("AAAA", {"load": 1.0, "peak_gb": 9.0, "paused": 40.0,
                             "phase_peak_gb": [["load", 10.0, [1.0, 2.0]],
                                               ["solve", 30.0, [9.5]]]})
    ATM.record("AAAA", 100.0, store=store)
    ATM.record("AAAA", 3.0, store=store)   # a cached solve: no phases
    entry = ATM._load("AAAA", store)[0]
    assert entry["total_seconds"] == 60.0  # the pause is not the airport's
    assert entry["phase_peak_gb"][1] == ["solve", 30.0, [9.5]]
    job = ATM.job("AAAA", store)
    assert job["est"] == 40.0 and job["starts"] == {"load": 0.0, "solve": 10.0}
    assert job["points"] == [[0.0, 1.0], [5.0, 1.0], [5.0, 2.0], [10.0, 2.0],
                             [10.0, 9.5], [40.0, 9.5]]
    assert job["gb"] == pytest.approx(9.0 * ATM.PEAK_MARGIN)


def test_the_jump_ratio_is_the_populations(tmp_path, monkeypatch):
    from o4_engine import airport_time_model as ATM
    monkeypatch.setattr(PU, "machine_memory_gigabytes", lambda: 128.0)
    monkeypatch.setattr(ATM, "size_km", lambda icao: None)
    store = str(tmp_path)
    for name, top in (("AAAA", 8.0), ("BBBB", 12.0)):
        ATM.note_phases(name, {"phase_peak_gb": [["load", 8.0, [2.0]],
                                                 ["planar", 9.0, [top]]]})
        ATM.record(name, 60.0, store=store)
    assert ATM._load_ratio(store) == ATM.COLD_LOAD_RATIO   # two say nothing
    ATM._RATIO.clear()
    ATM.note_phases("CCCC", {"phase_peak_gb": [["load", 8.0, [2.0]],
                                               ["planar", 9.0, [6.0]]]})
    ATM.record("CCCC", 60.0, store=store)
    assert ATM._load_ratio(store) == pytest.approx(4.0)
    assert ATM.job("ZZZZ", store, terrain_gb=4.24)["reserve"] == pytest.approx(16.96)
    assert ATM.job("AAAA", store, terrain_gb=4.24)["reserve"] == 0.0
    ATM._RATIO.clear()


def test_a_builds_place_is_its_phases(ledger):
    build = BUILDS.Running(dict(_job("A", 40, 1.0), id="a",
                                starts={"load": 0.0, "solve": 10.0}))
    place = build._place
    assert place({"phase": "load", "spent": 4.0}) == 4.0
    assert place({"phase": "load", "spent": 90.0}) == pytest.approx(9.9)
    assert place({"phase": "solve", "spent": 5.0}) == 15.0


def test_the_peaks_are_filed_by_phase():
    import O4_Build_Peaks as PEAKS
    sizes = iter((1.0, 2.0, 3.0, 8.0))
    peaks = PEAKS.Peaks(footprint=lambda pid: next(sizes))
    peaks._stage = "load"
    peaks.sample()
    peaks.sample()
    peaks.phase("solve")
    peaks.sample()
    peaks.phase("solve")                   # the same phase goes on
    peaks.sample()
    rows = peaks.table()
    assert [(r[0], max(r[2])) for r in rows] == [("load", 2.0), ("solve", 8.0)]


def test_a_paused_tiles_row_says_so_and_its_clock_stands(monkeypatch):
    from o4_engine import events as EVENTS
    from o4_engine import parallel
    sent = []
    run = parallel.ParallelBuildRun(
        SimpleNamespace(_emit=sent.append, _run_finished=lambda: None),
        [(10, 10)], "P", 16, "", (True, False, False), 2)
    child = SimpleNamespace(tile=(10, 10), running_step="vector", retired=False,
                            cancelling=False, live_remaining=("vector", 90.0, 0.0),
                            step_class="compute", process=None)
    run._children = [child]
    run._governor.tiles = frozenset({(10, 10)})
    run._announce_memory_waits()
    waits = [e for e in sent if isinstance(e, EVENTS.MemoryWait)]
    assert [(w.lat, w.lon, w.step_key, w.reason, w.message, w.resolved)
            for w in waits] == [(10, 10, "vector", "paused", "Paused: memory",
                                 False)]
    with run._lock:
        run._hold_paused_estimates_locked()
    assert child.live_remaining[1] == 90.0 and child.live_remaining[2] > 0.0
    del sent[:]
    for name, fields in (
            ("RunEta", {"remaining_seconds": 5.0}),
            ("StepProgress", {"step_key": "vector", "percent": 50.0}),
            ("SlowStep", {"reason": "no_progress", "resolved": False})):
        run._on_child_event(child, dict(fields, event=name))
    assert sent == [] and child.live_remaining[1] == 90.0
    run._governor.tiles = frozenset()
    run._announce_memory_waits()
    assert [w.resolved for w in sent] == [True]


@pytest.mark.parametrize("event, payload, silent", (
    ("StepProgress", {}, True), ("TileState", {"state": "active"}, True),
    ("TileState", {"state": "queued", "label": "stopped"}, False),
    ("BuildDone", {"ok": True}, False), ("AutoPatchProgress", {}, False),
    ("SlowStep", {"reason": "lock_wait", "resolved": False}, True),
    ("SlowStep", {"reason": "lock_wait", "resolved": True}, False),
    ("SlowStep", {"reason": "disk_full", "resolved": False}, False)))
def test_what_a_paused_tile_still_says(event, payload, silent):
    from o4_engine import parallel
    assert bool(parallel._silent_while_paused(event, payload)) is silent


def test_a_paused_builds_row_and_estimate(monkeypatch):
    from auto_patch import progress
    sent = []
    bp = progress.BuildProgress("AAAA", ["one", "two"])
    monkeypatch.setattr(progress, "_current", bp)
    monkeypatch.setattr(progress, "_worker_queue",
                        SimpleNamespace(put=sent.append))
    bp.step()
    began, bp._estimate_total_s = bp._started_at, 100.0
    progress.paused()
    progress.resumed(30.0)
    assert [row[3] for row in sent] == ["one", "Paused: memory", "one"]
    assert bp._started_at == began + 30.0 and sent[-1][4] == 130.0
