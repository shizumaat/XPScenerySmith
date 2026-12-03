"""Pytest configuration shared by all tests.

* Adds the project's ``src/`` directory to ``sys.path`` so tests can
  import the O4 modules directly without installing the package.
* Provides the airport-discovery + ship-mode toggle helpers used by
  the integration test suites (overlap, junction invariants, grade,
  geometry, …) so airports are not hard-coded in any test file.

Environment variables (per user 2026-04-30):
* ``O4_TEST_TILE=lat,lon`` — discover every airport whose runways
  fall in that 1°×1° tile via the project's CIFP scanner.  This
  matches "all airports in the tile being built".
* ``O4_TEST_AIRPORTS=ICAO1,ICAO2,…`` — explicit ICAO list, takes
  precedence over ``O4_TEST_TILE`` when both are set.
* ``O4_SHIP_MODE=1`` — skip every integration test (used at
  shipping time when tests should not run).  All test modules
  collect normally but each item is marked skip.
* ``XPLANE_ROOT`` — X-Plane install path used by every test that
  needs CIFP / DEM / apt.dat data.  Defaults to
  ``/Users/noah/X-Plane 12``.

When neither ``O4_TEST_TILE`` nor ``O4_TEST_AIRPORTS`` is set, the
discovery returns an empty list and parametrised integration tests
collect zero items.  This is intentional: the project should not
ship a hidden hard-coded list of canonical airports — every run
must be explicit about what it tests against.
"""
import hashlib
import json
import os
import sys
import time
from typing import List, Optional

# No test may reach the network: the parallel-build OpenStreetMap cache
# warmer (o4_engine.parallel) is disabled suite-wide; tests that exercise
# the warmer itself delete this variable and stub the download modules.
os.environ.setdefault("O4_DISABLE_OSM_WARMER", "1")
# The async imagery fetcher (the production default, RULINGS 2026-10-17e) opens
# its sockets inside libcurl, where the Python socket guard below cannot see
# them; the suite runs the threaded fetcher unless a test opts in (loopback only).
os.environ["O4_IMAGERY_FETCHER"] = "threads"
# The patch library (#1699 phase 2) reads its index from GitHub; a window
# that builds the Airports card or opens fires library_matches /
# library_check on a daemon thread.  The suite has NO library unless a test
# sets one up (the fake library sets every XPTB_LIBRARY_* itself).
os.environ.setdefault("XPTB_LIBRARY_REPO", "")

# ...and the law is ENFORCED at the socket, not trusted to every caller
# (issue #122).  Windows CI hung three times to the 600 s pytest-timeout,
# and the per-test stack dump (.github/workflows/win-hang-122.yml) named
# the frame every time: a LIVE Overpass POST in O4_OSM_Utils.send_request,
# blocked in ssl.read — test_pack_set_change_refetches_a_cached_inset via
# the inset building-footprint mask, test_generate_then_regenerate_reuses
# via the airports-tile prefetch, after a live Geofabrik extract download
# had already failed.  Overpass's read timeout is its query timeout + 30 s
# and get_overpass_data retries eight times with back-off, so a slow server
# is a hang the size of the test timeout; with the corpus mounted (a dev
# machine) the same tests read local files and never showed it.
#
# THE GUARD.  Installed here, at conftest import — before any test module
# imports requests — in the controller and in every xdist worker: a DNS
# lookup of, or a connect to, any non-loopback host raises
# SuiteNetworkRefused at once.  It is a RuntimeError, deliberately NOT an
# OSError: requests would wrap an OSError into ConnectionError, a
# requests.RequestException, which get_overpass_data answers with eight
# backed-off retries — the refusal must be the one failure no network
# retry loop swallows.  Loopback (a test's own local server) is allowed.
# The test that reached for the network FAILS (``_no_test_reaches_the_
# network`` below) even when production code swallowed the refusal with a
# broad ``except``.  ``O4_SUITE_ALLOW_NETWORK=1`` is the explicit override
# for measuring a live path; C-level HTTP (GDAL /vsicurl's libcurl) and
# subprocess curl are below this guard and not covered.
import ipaddress as _ipaddress
import socket as _socket
import threading as _threading


class SuiteNetworkRefused(RuntimeError):
    """A test reached for a non-loopback network host (issue #122)."""


_NETWORK_REFUSALS: list = []          # (how, host, port, thread name)
_NETWORK_REFUSALS_LOCK = _threading.Lock()


def is_loopback_host(host) -> bool:
    """True for a host a test may reach: loopback, unspecified, or none."""
    if host is None:
        return True
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    name = str(host).strip().strip("[]").lower()
    if name in ("", "localhost", "localhost.localdomain") or \
            name.endswith(".localhost"):
        return True
    try:
        address = _ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _refuse_network(how, host, port):
    thread = _threading.current_thread().name
    with _NETWORK_REFUSALS_LOCK:
        _NETWORK_REFUSALS.append((how, host, port, thread))
    raise SuiteNetworkRefused(
        f"the test suite may not reach the network: {how} {host!r}:{port!r} "
        f"on thread {thread!r} (issue #122 — a live Overpass POST hung "
        "Windows CI to the 600 s timeout).  Stub the caller; "
        "O4_SUITE_ALLOW_NETWORK=1 is the explicit override.")


def _install_suite_network_guard():
    if getattr(_socket, "_o4_suite_network_guard", False):
        return
    original_getaddrinfo = _socket.getaddrinfo
    original_connect = _socket.socket.connect
    original_connect_ex = _socket.socket.connect_ex
    inet_families = (_socket.AF_INET, getattr(_socket, "AF_INET6", None))

    def getaddrinfo(host, port, *args, **kwargs):
        if not is_loopback_host(host):
            _refuse_network("DNS lookup of", host, port)
        return original_getaddrinfo(host, port, *args, **kwargs)

    def _check(sock, address):
        if (sock.family in inet_families and isinstance(address, tuple)
                and not is_loopback_host(address[0])):
            _refuse_network("connect to", address[0], address[1])

    def connect(self, address):
        _check(self, address)
        return original_connect(self, address)

    def connect_ex(self, address):
        _check(self, address)
        return original_connect_ex(self, address)

    _socket.getaddrinfo = getaddrinfo
    _socket.socket.connect = connect
    _socket.socket.connect_ex = connect_ex
    _socket._o4_suite_network_guard = True


#: A proxy on LOOPBACK is a network door the socket check cannot see —
#: requests honours these variables and connects to 127.0.0.1, which the
#: guard allows (measured 2026-09-30: a sandboxed dev shell exports
#: HTTPS_PROXY=localhost:…, and a live Overpass POST went through).  The
#: suite reaches no network, so it needs no proxy: they are dropped for
#: the test process when the guard is armed.
_PROXY_ENVIRONMENT_VARIABLES = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy")

#: ...AND ONLY UNDER PYTEST (issue #146).  Ten tools import this conftest
#: outside pytest for ``xplane_root()`` alone (``tools/flat_site_sweep.py``,
#: ``tools/classify_report.py``, ``tools/profile_airport_build.py``, …): the
#: import armed the socket refusal and stripped the proxy variables in THEIR
#: process, so every later download died with a message that reads as
#: TRANSIENT — the harness had been offline since #122 (RULINGS 2026-09-30ay,
#: found by lane las130, which papered over it at one consumer by setting
#: O4_SUITE_ALLOW_NETWORK=1 in build_airport.main()).  The fix is HERE, at
#: the single derivation site: the condition under which the guard arms.
#:
#: Which marker actually holds AT CONFTEST IMPORT — measured 2026-10-02 with
#: a probe conftest under ``-n0`` and ``-n2``, not assumed:
#:   * ``"pytest" in sys.modules``  — True in the controller AND in every
#:     xdist worker.  This is the discriminator.
#:   * ``PYTEST_XDIST_WORKER``      — set in workers only ('gw0', 'gw1').
#:   * ``PYTEST_CURRENT_TEST``      — NOT yet set anywhere; it appears only
#:     once a test item runs, far too late to gate this on.
#: The env markers are kept as a belt-and-braces second signal (a runner
#: that exec'd the worker without importing pytest first would still arm).
#: Deliberately NOT moved into ``pytest_configure``: that hook does run in
#: each xdist worker (measured), but it runs AFTER this module's import, and
#: #122 requires the guard to be in place before ANYTHING ELSE in the
#: process can import ``requests``.  Gating the import-time install keeps
#: that timing exactly and costs the suite nothing.
_PYTEST_PROCESS_MODULE = "pytest"
_PYTEST_PROCESS_ENVIRONMENT_MARKERS = (
    "PYTEST_CURRENT_TEST", "PYTEST_XDIST_WORKER")


def _detect_pytest_process() -> bool:
    """True when THIS process is a pytest controller or xdist worker.

    False for a tool that merely imports conftest helpers (issue #146).
    Called ONCE, below, before this module imports ``pytest`` itself
    (line ~257) — after that import ``"pytest" in sys.modules`` is True in
    every process, tools included, so the answer must be frozen here.
    """
    if _PYTEST_PROCESS_MODULE in sys.modules:
        return True
    return any(os.environ.get(marker)
               for marker in _PYTEST_PROCESS_ENVIRONMENT_MARKERS)


#: The frozen answer: whether a pytest run, not a tool, imported us.
_PROCESS_IS_PYTEST = _detect_pytest_process()


def running_under_pytest() -> bool:
    """The frozen ``_detect_pytest_process()`` answer from import time."""
    return _PROCESS_IS_PYTEST


#: True only when the block below armed the guard during THIS module's
#: import — the twin that pins #122's timing asserts on it.
_GUARD_ARMED_AT_IMPORT = False

if running_under_pytest() and \
        os.environ.get("O4_SUITE_ALLOW_NETWORK", "0") != "1":
    for _proxy_variable in _PROXY_ENVIRONMENT_VARIABLES:
        os.environ.pop(_proxy_variable, None)
    _install_suite_network_guard()
    _GUARD_ARMED_AT_IMPORT = True

# An ambient ORTHO4XP_DATA_ROOT (commonly exported when probing production
# data from the shell) outranks the cwd in O4_File_Names.resolve_data_root,
# silently defeating every test that sandboxes via monkeypatch.chdir(tmp_path).
# Popped HERE, at conftest import, not in a fixture: O4_File_Names bakes the
# data root into module globals when test modules import it at collection
# time, before any fixture (even session-scoped) runs.  Tests exercising the
# env-var path set it explicitly with monkeypatch.setenv, which restores
# per-test.  _restore_ambient_data_root below puts the shell's value back at
# session end.
#
# ...AND ONLY UNDER PYTEST (issue #175), for the same reason #146 gated the
# socket guard: the ~31 tools that import this conftest for ``xplane_root()``
# alone would have the data root MOVE UNDER THEM at import, which is the
# private-corpus hazard the harness refuses everywhere else — a tool whose
# data root changed reports numbers from the wrong corpus and says nothing.
# Gated at this single derivation site, not per consumer.
_AMBIENT_DATA_ROOT_VARIABLE = "ORTHO4XP_DATA_ROOT"
_AMBIENT_DATA_ROOT = (
    os.environ.pop(_AMBIENT_DATA_ROOT_VARIABLE, None)
    if running_under_pytest() else None)

# No test may reach the platform secret store either: provider-session
# code paths (O4_Authenticated_Sessions.load_credentials/load_api_key)
# lazily import ``keyring``, and on a machine with real stored sign-ins
# that walks into the macOS Keychain — 2026-07-23 the suite blocked four
# xdist workers on "Python wants to access your keychain" dialogs.  A
# backend-less fake is installed BEFORE anything imports keyring: every
# lookup reports "no usable store", which is exactly what headless tests
# must see.  Tests exercising the store itself install their own fakes
# on top (and monkeypatch restores this one afterwards).
import types as _types


class _NoKeychainInTests:
    """Stand-in backend advertising itself as keyring's fail backend."""


_NoKeychainInTests.__module__ = "keyring.backends.fail"


def _make_fake_keyring():
    fake_errors = _types.ModuleType("keyring.errors")

    class KeyringError(Exception):
        pass

    class PasswordDeleteError(KeyringError):
        pass

    fake_errors.KeyringError = KeyringError
    fake_errors.PasswordDeleteError = PasswordDeleteError

    fake = _types.ModuleType("keyring")
    fake.errors = fake_errors
    fake.get_keyring = lambda: _NoKeychainInTests()

    def _no_store(*_args, **_kwargs):
        raise KeyringError("test suite: platform secret store is off-limits")

    fake.get_password = _no_store
    fake.set_password = _no_store
    fake.delete_password = _no_store
    return fake, fake_errors


#: The module names the fake occupies in ``sys.modules``.
_FAKE_KEYRING_MODULES = ("keyring", "keyring.errors")

_fake_keyring, _fake_keyring_errors = _make_fake_keyring()
# ...AND ONLY UNDER PYTEST (issue #175).  Building the fake above mutates
# nothing; INSTALLING it does, and a tool that imports this conftest for
# ``xplane_root()`` alone must keep the real keyring — tools legitimately
# sign in to providers.  Same derivation-site gate as #146 and the pop above.
if running_under_pytest():
    sys.modules[_FAKE_KEYRING_MODULES[0]] = _fake_keyring
    sys.modules[_FAKE_KEYRING_MODULES[1]] = _fake_keyring_errors

import pytest


@pytest.fixture(autouse=True, scope="session")
def _restore_ambient_data_root():
    """Put the shell's ORTHO4XP_DATA_ROOT back after the whole session.

    The pop itself happens at conftest import (see _AMBIENT_DATA_ROOT
    above); this only undoes it so an interactive parent shell's export
    survives the run untouched."""
    yield
    if _AMBIENT_DATA_ROOT is not None:
        os.environ[_AMBIENT_DATA_ROOT_VARIABLE] = _AMBIENT_DATA_ROOT
    else:
        os.environ.pop(_AMBIENT_DATA_ROOT_VARIABLE, None)


@pytest.fixture(autouse=True, scope="session")
def _the_tile_pack_scan_never_reads_the_install():
    """No test's object stage scans the owner's Custom Scenery folder for
    the tile's other packs (``auto_patch.adjust_stage.tile_stage``,
    RULINGS 2026-11-09a (9)): with the install's packs on a test tile and
    the owner's remembered answers, the scan would dump and rewrite real
    packs.  A test names its folders (``scenery_dirs=``)."""
    from auto_patch import adjust_stage
    previous = adjust_stage.configured_dirs
    adjust_stage.configured_dirs = lambda: []
    yield
    adjust_stage.configured_dirs = previous


#: The Qt window's user files: its preferences and the tile-scan cache.
_QT_USER_FILES = ("PREFS_FILE", "TILE_SCAN_CACHE_FILE")


@pytest.fixture(autouse=True)
def _qt_user_files_never_reach_the_checkout(tmp_path_factory):
    """No test writes the REAL Qt preferences (issue #1240).

    ``O4_Qt_GUI`` resolves them at import, under the data root, which a
    test run makes the checkout itself.  Each window fixture monkeypatches
    them, but a window saves again when it closes, and one closed at
    garbage collection or at the QApplication's exit closes AFTER that
    monkeypatch is undone: the checkout's ``.qt_prefs.json`` was left with
    a deleted pytest folder as its output folder, so the Qt app run from
    the checkout found no built tiles (no patch editor) on the owner's Mac.
    Pointed here, for the whole run and never undone, at a session folder;
    a test's own monkeypatch restores to it."""
    gui = sys.modules.get("O4_Qt_GUI")
    if gui is not None:
        folder = tmp_path_factory.getbasetemp() / "qt_user_files"
        folder.mkdir(exist_ok=True)
        for name in _QT_USER_FILES:
            current = getattr(gui, name, "")
            if not str(current).startswith(str(folder)):
                setattr(gui, name, str(folder / os.path.basename(current)))
    yield


def _migrate_only_under(basetemp, real_migrate):
    """``world_home.migrate`` that only MOVES (and writes the pointer) on a
    data root under *basetemp*; elsewhere it only reports (dry run)."""
    import O4_File_Names as FNAMES

    def migrate(*args, **kwargs):
        if scenery_outside_tmp(FNAMES.current_data_root(), basetemp):
            kwargs["dry_run"] = True
        return real_migrate(*args, **kwargs)
    return migrate


@pytest.fixture(autouse=True, scope="session")
def _world_home_guard_outlives_each_test(tmp_path_factory):
    """The per-test guard below, for the WHOLE run and never undone.

    The Qt window's start runs the World onboarding on a thread
    (``O4_Qt_World_Onboard``) that can finish AFTER its test's monkeypatch
    is undone: the real ``migrate`` then moved the data folder's tiles and
    wrote ``world_home.json`` into the checkout, naming a pytest World
    folder — every later run from that checkout served its tiles from a
    deleted tmp folder.  Here the fallback pointer is a session file and
    the move is guarded between tests too."""
    basetemp = tmp_path_factory.getbasetemp()
    try:
        from o4_engine import world_home as HOME
    except Exception:                                   # pragma: no cover
        yield
        return
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("O4_WORLD_HOME_POINTER",
                  str(basetemp / "world_home" / "session.json"))
        # RULINGS 2026-11-17v: a World job runner a test drives notes the
        # aircraft's ground places; never into the checkout's data folder.
        mp.setenv("O4_WORLD_SPAWNS", str(basetemp / "world_spawns.json"))
        mp.setattr(HOME, "migrate", _migrate_only_under(basetemp, HOME.migrate))
        yield


@pytest.fixture(autouse=True)
def _world_home_pointer_is_the_tests_own(monkeypatch, tmp_path_factory, request):
    """RULINGS 2026-11-12g/h: the data folder's World-home pointer
    (``FNAMES.world_home_pointer``) is a file of this test's own, never
    the checkout's.  The Qt window's start moves the data folder's tiles
    into the (redirected) World folder and writes the pointer; in the
    checkout it would re-point ``Tile_dir`` for every later test."""
    basetemp = tmp_path_factory.getbasetemp()
    monkeypatch.setenv("O4_WORLD_HOME_POINTER", str(
        basetemp / "world_home" / ("%x.json" % abs(hash(request.node.nodeid)))))
    # The move itself only ever runs on a data root under basetemp: the
    # checkout's own ``Tiles`` (the master tree's holds real tiles) is never
    # moved into a test's World folder; elsewhere it only reports
    # (:func:`_world_home_guard_outlives_each_test`, session-wide).
    yield


#: The folder every test's CONFIGURED Custom Scenery resolves to (#1999).
REDIRECTED_SCENERY_PARTS = ("xplane_redirect", "Custom Scenery")


def redirected_custom_scenery(tmp_path_factory) -> str:
    """This run's stand-in Custom Scenery folder (created; under basetemp)."""
    folder = tmp_path_factory.getbasetemp().joinpath(*REDIRECTED_SCENERY_PARTS)
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


def scenery_outside_tmp(path, basetemp) -> bool:
    """Whether a configured Custom Scenery *path* is a real folder of this
    machine — non-empty and not under pytest's *basetemp*."""
    if not path:
        return False
    real = os.path.realpath(os.fspath(path))
    base = os.path.realpath(os.fspath(basetemp))
    return not (real == base or real.startswith(base + os.sep))


@pytest.fixture(autouse=True)
def _configured_custom_scenery_is_a_tmp_folder(monkeypatch, tmp_path_factory):
    """Every test's CONFIGURED Custom Scenery is a pytest tmp folder (#1999).

    The checkout's ``XPTerrainBuilder.cfg`` (and so ``CFG.custom_scenery_dir``
    and ``SM.read_global_raw()``) names the owner's real install, and the
    Qt auto-install linked two pytest folders into it on 2026-10-26
    (``zOrtho4XP_+48-006`` / ``+49-006`` from ``test_qt_activity_keep``)
    through ``os.symlink``, which the install write guard did not see.  The
    guard now refuses links too; this redirect makes the configured install
    a scratch folder for every test, so a code path that installs, links or
    rewrites ``scenery_packs.ini`` lands there.  Tests that READ the real
    install name it through ``xplane_root()``; a test that sets its own
    folder (``monkeypatch.setattr(CFG, "custom_scenery_dir", ...)``) wins.
    """
    basetemp = tmp_path_factory.getbasetemp()
    redirect = None
    try:
        import O4_Config_Utils as CFG
    except Exception:                                   # pragma: no cover
        CFG = None
    if CFG is not None and scenery_outside_tmp(
            getattr(CFG, "custom_scenery_dir", ""), basetemp):
        redirect = redirected_custom_scenery(tmp_path_factory)
        monkeypatch.setattr(CFG, "custom_scenery_dir", redirect)
    try:
        import O4_Settings_Model as SM
    except Exception:                                   # pragma: no cover
        SM = None
    if SM is not None:
        real_read = SM.read_global_raw

        def read_global_raw(cfg_file=None):
            raw = real_read(cfg_file)
            # Only the CHECKOUT's own global cfg: a test's own cfg file
            # under tmp keeps whatever it wrote.
            default = cfg_file is None or os.path.realpath(
                cfg_file) == os.path.realpath(SM._default_global_cfg())
            if default and scenery_outside_tmp(
                    raw.get("custom_scenery_dir", ""), basetemp):
                raw = dict(raw, custom_scenery_dir=redirected_custom_scenery(
                    tmp_path_factory))
            return raw

        monkeypatch.setattr(SM, "read_global_raw", read_global_raw)
    yield


@pytest.fixture(autouse=True)
def _no_modal_first_run_wizard(monkeypatch):
    """No test opens the REAL first-run wizard by accident.

    Every Qt test window is a "first run" — its tmp prefs file does not
    exist yet — so ``MainWindow`` arms ``run_wizard`` on a 200 ms timer at
    construction.  A test that merely processes events past 200 ms on a
    slow runner then opens ``OnboardingWizard.exec()``, a modal loop that
    nothing offscreen ever closes: CI run 35286238333 timed out in
    ``test_info_rows_get_two_lines_in_the_form`` (macos-15 AND
    ubuntu-22.04, a test that never mentions the wizard), and it is the
    likeliest cause of lane ``betaci``'s two 30-minute Linux hangs.  So
    every test gets a no-op wizard unless it patches ``run_wizard``
    itself (``monkeypatch`` set inside the test wins).  Patched through
    ``sys.modules`` — importing the Qt module here would pull PySide6
    into every non-Qt test.
    """
    gui = sys.modules.get("O4_Qt_GUI")
    if gui is not None and hasattr(gui, "MainWindow"):
        monkeypatch.setattr(gui.MainWindow, "run_wizard",
                            lambda self: None)
        # Its sibling at launch writes the global config (the checkout's,
        # under a test run): off unless a test patches it back.
        monkeypatch.setattr(gui.MainWindow, "_apply_default_preset_if_unset",
                            lambda self: None)
    yield


#: Every test MainWindow, held to the session's end (see below).
_KEPT_WINDOWS: list = []


@pytest.fixture(autouse=True)
def _test_windows_outlive_their_test(monkeypatch):
    """Each test ``MainWindow`` lives until the suite ends, never freed
    by the garbage collector mid-suite.

    A window most tests drop is otherwise collected at an arbitrary
    allocation; one collected while Qt delivers a posted event (a
    polish) to it or a child segfaults in ``QWidget::ensurePolished``
    (#2004, ``test_qt_stop_resume``, once idle world-publish workers
    stopped pinning each window through its session).  The app holds its
    one window for the process; the suite now does the same, on purpose.
    """
    gui = sys.modules.get("O4_Qt_GUI")
    if gui is not None and hasattr(gui, "MainWindow"):
        build = gui.MainWindow.__init__

        def kept(self, *args, **kwargs):
            build(self, *args, **kwargs)
            _KEPT_WINDOWS.append(self)
        monkeypatch.setattr(gui.MainWindow, "__init__", kept)
    yield


_DDS_CACHE_BASE = None


@pytest.fixture(autouse=True)
def _dds_cache_is_per_test(monkeypatch, tmp_path_factory, request):
    """Each test gets its OWN texture cache (``O4_DDS_CACHE_DIR``, #839).

    Lane-local, so no test writes the data root's ``DDS_cache``; and per
    test, because the twins swap in fake converters for the same source
    JPEG — one test's fake texture served to the next would skip the
    converter the next one counts.  The directory is only named here;
    nothing is created until a texture is stored.
    """
    global _DDS_CACHE_BASE
    if _DDS_CACHE_BASE is None:
        _DDS_CACHE_BASE = str(tmp_path_factory.mktemp("dds_cache"))
    slot = hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:16]
    monkeypatch.setenv("O4_DDS_CACHE_DIR", os.path.join(_DDS_CACHE_BASE, slot))
    yield


@pytest.fixture(autouse=True)
def _native_store_is_per_test(monkeypatch, tmp_path_factory, request):
    """Each test has its OWN store of provider native files and cell
    flights (``O4_NATIVE_STORE_DIR``, #2258): a file one test's fake server
    served never answers the next.  The folder is only named here."""
    slot = hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:16]
    monkeypatch.setenv("O4_NATIVE_STORE_DIR", os.path.join(
        str(tmp_path_factory.getbasetemp()), "native_store", slot))
    yield


_LEDGER_BASE = None


@pytest.fixture(autouse=True)
def _machine_ledger_is_per_test(monkeypatch, tmp_path_factory, request):
    """No test reserves memory on the user's machine-wide ledger
    (``~/.ortho4xp/machine_memory``, ``O4_Machine_Memory``) or reads the
    real builds there, and no test sees this machine's memory pressure or
    a running X-Plane: each test has its own ledger folder, the pressure
    reads normal, neither the compressor nor this machine's Python
    processes are read (#2375), and no process is X-Plane.  The ledger
    twins set their own.  The folder is only named here.

    Nor does a test SWEEP the user's shared-memory records
    (``O4_Machine_Shm``, #2354): under a test's stubbed ``os.kill`` every
    living owner reads as gone.  The records are still WRITTEN there — a
    killed suite's blocks are what the next engine or lane frees."""
    global _LEDGER_BASE
    import O4_Machine_Compressor as COMPRESSOR
    import O4_Machine_Memory as MEMORY
    import O4_Machine_Shm as BLOCKS
    import O4_Parallel_Utils as PARALLEL_UTILS
    monkeypatch.setattr(BLOCKS, "sweep", lambda: 0)
    if _LEDGER_BASE is None:
        _LEDGER_BASE = str(tmp_path_factory.mktemp("machine_ledger"))
    slot = hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:16]
    monkeypatch.setenv(MEMORY.ENV_DIR, os.path.join(_LEDGER_BASE, slot))
    for name in (MEMORY.ENV_ROLE, MEMORY.ENV_LABEL, MEMORY.ENV_SESSION,
                 MEMORY.ENV_STEP_RESERVED):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(PARALLEL_UTILS, "machine_memory_pressure",
                        lambda: "normal")
    monkeypatch.setattr(MEMORY, "XPLANE_NAMES", frozenset())
    monkeypatch.setattr(COMPRESSOR, "read", COMPRESSOR.Reading)
    monkeypatch.setattr(COMPRESSOR, "python_gigabytes", lambda table: None)
    yield


_EDIT_CACHE_STATE_BASE = None


@pytest.fixture(autouse=True)
def _edit_cache_session_is_per_test(monkeypatch, tmp_path_factory, request):
    """No test lists or sweeps an edit-cache session in the user's
    ``~/.ortho4xp/edit_cache`` (``O4_Edit_Cache``, #1323), and no test
    inherits another test's session list through the environment.  The
    folder is only named here; nothing is created until a list is."""
    global _EDIT_CACHE_STATE_BASE
    import O4_Edit_Cache as EDITCACHE
    if _EDIT_CACHE_STATE_BASE is None:
        _EDIT_CACHE_STATE_BASE = str(tmp_path_factory.mktemp("edit_cache"))
    slot = hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:16]
    monkeypatch.setenv(EDITCACHE.STATE_ENV,
                       os.path.join(_EDIT_CACHE_STATE_BASE, slot))
    monkeypatch.delenv(EDITCACHE.LIST_ENV, raising=False)
    monkeypatch.setattr(EDITCACHE, "_owned", {})
    yield


@pytest.fixture(autouse=True)
def _airport_solve_times_are_per_test(monkeypatch, tmp_path_factory):
    """No test appends a solved airport to the user's
    ``~/.ortho4xp/auto_patch_build_times`` (the session records every
    solve there, #2045) or prices an airport from it."""
    from o4_engine import airport_time_model as ATM
    monkeypatch.setattr(ATM, "STORE_DIRECTORY",
                        str(tmp_path_factory.mktemp("airport_times")))
    yield


@pytest.fixture(autouse=True)
def _user_answers_are_per_test(monkeypatch, tmp_path_factory):
    """No test reads or writes the user's answers (``~/.ortho4xp``, beside
    the remembered data-root choice: ``pack_choice.store_path``).  A rebuild
    the owner's pack answer still owed (``tile_rebuild_pending.json``) was
    announced at the end of every stubbed run: an extra ``PackAdjust``."""
    import O4_File_Names as FNAMES
    monkeypatch.setattr(FNAMES, "data_root_pointer_file", str(
        tmp_path_factory.mktemp("user_home") / ".ortho4xp" / "data_root.txt"))
    yield


@pytest.fixture(autouse=True)
def _tile_build_times_are_per_test(monkeypatch, tmp_path_factory):
    """No test reads the user's ``~/.ortho4xp/tile_build_times`` (the
    scheduler projects each step's memory from its recorded peaks, #2083)
    or writes a step record or peak into it."""
    from o4_engine import tile_time_model as TTM
    monkeypatch.setattr(TTM, "STORE_DIRECTORY",
                        str(tmp_path_factory.mktemp("tile_build_times")))
    yield


@pytest.fixture(autouse=True)
def _provider_refusal_rest_is_per_test(monkeypatch):
    """No test inherits another's 24-hour provider rest
    (``elevation_access.refusal_rest``): a refusal one test provokes would
    otherwise silence the same provider code for every later test."""
    import elevation_access.refusal_rest as REST
    monkeypatch.setattr(REST, "_STORE", REST.RestFile(REST._FILE_NAME,
                                                      REST.REST_S))
    monkeypatch.setattr(REST, "_NOTED", set())
    monkeypatch.setattr(REST, "_ANSWERED", set())
    monkeypatch.setattr(REST, "_GATES", {})
    yield


@pytest.fixture(autouse=True)
def _provider_outage_is_per_test(monkeypatch, tmp_path_factory):
    """No test inherits another's outage record
    (``elevation_access.provider_outage``, #2306), and none writes the real
    ``Elevation_data/provider_outages.json``."""
    import elevation_access.provider_outage as OUTAGE
    store = OUTAGE.RestFile(OUTAGE._FILE_NAME, OUTAGE.OUTAGE_S)
    scratch = str(tmp_path_factory.mktemp("outage") / OUTAGE._FILE_NAME)
    monkeypatch.setattr(store, "path", lambda: scratch)
    monkeypatch.setattr(OUTAGE, "_STORE", store)
    monkeypatch.setattr(OUTAGE, "_NOTED", {})
    yield


@pytest.fixture(autouse=True)
def _no_test_window_writes_the_engine_stderr_log_into_the_tree(
        monkeypatch, tmp_path_factory):
    """A Qt test window that starts a build does not write ``logs/`` here.

    ``MainWindow`` opens a fresh ``<data root>/logs/engine-stderr.log`` at
    every build request (``O4_Engine_Stderr_Log``, one file per run), and
    most Qt fixtures leave the data root at the cwd — the source tree.  A
    test that redirects the data root itself (``_data_root_override``)
    keeps the real path; every other one gets a scratch directory, made
    only if a window asks.  Patched through ``sys.modules`` for the same
    reason as the wizard above.
    """
    log = sys.modules.get("O4_Engine_Stderr_Log")
    if log is not None:
        real_path = log.engine_stderr_log_path

        def scratch_path():
            if log.FNAMES._data_root_override is not None:
                return real_path()
            return os.path.join(
                str(tmp_path_factory.mktemp("engine-stderr-log")),
                "logs", "engine-stderr.log")

        monkeypatch.setattr(log, "engine_stderr_log_path", scratch_path)
    yield


_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.normpath(os.path.join(_HERE, "..", "src"))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)


def xplane_root() -> str:
    return os.environ.get("XPLANE_ROOT", "/Users/noah/X-Plane 12")


# ══════════════════════════════════════════════════════════════════════
# THE SYNTHETIC EMITTED PATCH — one writer, every law-reader twin
# ══════════════════════════════════════════════════════════════════════
# A census twin needs an emitted patch AND its axes sidecar: without the
# sidecar ``run_checks_law_true`` refuses, and with a hand-built one that
# drops a key the twin judges a different law than the build ran (both
# frame errors this repo has had were exactly that).  Writing that pair
# by hand in each test file is the census-wrapper defect at fixture
# scale, so it is written HERE, once.
#
# Coordinates are METRES about ``(lat0, lon0)``, which is the frame
# ``check_grade._ll_to_m_factory`` reconstructs from the sidecar anchor.
SYNTHETIC_PATCH_M_PER_DEG = 111320.0


def write_synthetic_patch(tmp_path, ways, *, sidecar=None,
                          name: str = "patch.osm",
                          lat0: float = 0.0, lon0: float = 0.0):
    """Write a minimal emitted patch + ``.axes.json`` sidecar; return the
    ``.osm`` path.

    ``ways`` — an iterable of dicts::

        {"role": "service_road",       # the ``role`` tag the law reads
         "ring": [(x_m, y_m, z_m), …], # per-node, in metres/altitude
         "ref": "SVC1",                # optional
         "closed": True,               # rings close, breaklines do not
         "o4_feature": "crown_spine",  # optional OPEN feature way
         "tags": {...}}                # optional extra way tags

    Elevations are emitted as per-node ``alt_abs``, the form production
    writes and ``check_grade._derive_per_vertex_elevations`` reads.

    ``sidecar`` — extra law keys (``axes_exact``, ``crown_drops``,
    ``ruleset``, …) merged over ``{"anchor": [lat0, lon0], "ruleset":
    "icao"}``.  Every key travels through
    ``check_grade.law_context_from_sidecar``; nothing here parses it.
    """
    node_lines, way_lines = [], []
    nid, wid = 0, -1
    for spec in ways:
        ring = list(spec["ring"])
        nids = []
        for (x, y, z) in ring:
            nid -= 1
            lat = lat0 + y / SYNTHETIC_PATCH_M_PER_DEG
            lon = lon0 + x / SYNTHETIC_PATCH_M_PER_DEG
            node_lines.append(
                f"  <node id='{nid}' action='modify' visible='true' "
                f"lat='{lat:.11f}' lon='{lon:.11f}'>\n"
                f"    <tag k='alt_abs' v='{float(z):.2f}' />\n"
                f"  </node>")
            nids.append(nid)
        seq = nids + ([nids[0]] if spec.get("closed", True) else [])
        body = "".join(f"    <nd ref='{n}' />\n" for n in seq)
        tags = {"role": spec.get("role", ""),
                "aeroway": spec.get("aeroway", spec.get("role", "")),
                "ref": spec.get("ref", "")}
        if spec.get("o4_feature"):
            tags["o4_feature"] = spec["o4_feature"]
        tags.update(spec.get("tags") or {})
        tag_lines = "".join(f"    <tag k='{k}' v='{v}' />\n"
                            for k, v in tags.items() if v != "")
        way_lines.append(
            f"  <way id='{wid}' action='modify' visible='true'>\n"
            f"{body}{tag_lines}  </way>")
        wid -= 1
    osm = tmp_path / name
    osm.write_text("<?xml version='1.0' encoding='UTF-8'?>\n"
                   "<osm version='0.6'>\n"
                   + "\n".join(node_lines) + "\n"
                   + "\n".join(way_lines) + "\n</osm>\n", encoding="utf-8", newline="")
    side = {"anchor": [lat0, lon0], "ruleset": "icao"}
    side.update(sidecar or {})
    (tmp_path / (name + ".axes.json")).write_text(json.dumps(side), encoding="utf-8", newline="")
    return osm


def synthetic_patch_ll(x_m: float, y_m: float, *,
                       lat0: float = 0.0, lon0: float = 0.0):
    """The ``(lat, lon)`` of a synthetic-patch metre coordinate — used to
    spell sidecar geometry (axes, crown drops) in the SAME frame the
    ways were written in."""
    return (lat0 + y_m / SYNTHETIC_PATCH_M_PER_DEG,
            lon0 + x_m / SYNTHETIC_PATCH_M_PER_DEG)


@pytest.fixture(autouse=True)
def _ui_verbosity_is_not_a_shared_mutable(request):
    """``O4_UI_Utils.verbosity`` is a MODULE GLOBAL, and production code
    assigns it (issue #76).

    ``auto_patch.driver`` sets it from ``LOG_VERBOSITY`` for the duration
    of a build and restores it on the way out; a test whose build raises
    past one of those restores leaves the global wherever the driver put
    it, and every later test ON THE SAME XDIST WORKER silently loses its
    ``UI.vprint`` output.  That is how
    ``test_nodeless_interior.py::test_the_report_is_loud_at_zero`` — a
    twin whose whole subject is that the instrument SPEAKS at zero
    findings — came to assert against an empty capsys blob while passing
    on its own.  A suite whose result depends on which neighbours a
    worker drew is not measuring the code.

    Restoring per test makes the order-dependence impossible.  It is
    isolation, not a mask: the driver's own restore paths are untouched,
    and their production behaviour is twinned where it belongs.  The
    leaker is NAMED when it happens, so a real regression in those
    restore paths is still visible in the log rather than absorbed here.
    """
    import O4_UI_Utils as _UI
    before = _UI.verbosity
    yield
    after = _UI.verbosity
    if after != before:
        _UI.verbosity = before
        print(f"\n[suite] {request.node.nodeid} left O4_UI_Utils.verbosity "
              f"at {after!r} (was {before!r}) — restored; see conftest."
              f"_ui_verbosity_is_not_a_shared_mutable")


@pytest.fixture(autouse=True)
def _elevation_provider_registry_is_not_a_shared_mutable():
    """The elevation provider registry is a MODULE GLOBAL (issue #510).

    A twin that parses a scratch ``.elv`` directory rebinds it to its own
    fakes, and every later lazy reader ON THE SAME XDIST WORKER trusts the
    non-empty dict: ``test_elevation_gap_census_providers`` read
    ``KeyError: 'USGS3DEP'`` on Windows whenever ``--dist loadgroup`` cut
    ``test_arcgis_export_image.py`` so that its scratch parse was the last
    registry write its worker saw.  Restored per test, like the verbosity
    global above; see ``tests/provider_registry_isolation.py``.
    """
    from tests import provider_registry_isolation as isolation
    saved = isolation.snapshot()
    yield
    isolation.restore(saved)


#: THE SUPERUSER DEFEATS ``chmod`` (issue #76).  Several twins pose
#: "this path cannot be read / cannot be written" with ``chmod 0o000`` or
#: ``0o555`` and then assert the stand-down, refusal or IGNORED note the
#: engine owes that state.  Running as root every one of those writes and
#: reads SUCCEEDS, the precondition is silently not posed, and the twin
#: reads the engine's correct happy-path answer as a defect.  CI
#: containers run as root, the owner's Mac does not.  Skipping states the
#: precondition instead of asserting under one that is false — and it is
#: a SKIP, so the same twins still measure everything on any unprivileged
#: runner.
#:
#: WINDOWS POSES NONE OF THEM EITHER (#92): ``os.chmod`` there toggles only
#: the read-only attribute — a file stays readable, a directory stays
#: writable — so the same precondition is false for the same reason, and
#: the same one predicate states it.
needs_unprivileged_user = pytest.mark.skipif(
    sys.platform == "win32"
    or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason=("Windows: os.chmod sets only the read-only flag, so it cannot "
            "make a path unreadable or a directory unwritable"
            if sys.platform == "win32" else
            "running as root: chmod cannot make a path unreadable or "
            "unwritable, so this twin's precondition cannot be posed"))


def xplane_available() -> bool:
    root = xplane_root()
    return (os.path.isdir(root)
            and os.path.isdir(os.path.join(root, "Custom Data", "CIFP")))


import functools


# Baseline airports (user 2026-05-16): these run unconditionally on
# every invariant / grade / overlap test, providing CI coverage for
# the canonical geometry classes we need to support:
#
#   * SPJC — apron-heavy, multi-ref diagonal stubs, sloped runway,
#     hand-drawn target available for structural regression.
#   * SPLP — single runway with built-up threshold pad, multi-tile
#     output, sloped runway with seam anchors.  Target available.
#   * CYXY — multi-runway crossings (D crosses 14R/32L and 14L/32R),
#     chart-level E-D junction, parallel taxi E with diagonal stub
#     E and primary-parallel south extension into the apron.
#
# Adding KBNA / HECA to this list once Phase-1 baselines are stable
# would expand coverage to (4) terminal-heavy taxi network with
# multiple intersecting parallels, and (5) wide-runway desert
# airport with extensive aprons.
#
# Hand-drawn target comparison stays SPJC/SPLP-only — those are the
# regression-gate fixtures.  Invariant tests apply universally.
_BASELINE_AIRPORTS: tuple = ("SPJC", "SPLP", "CYXY")


def baseline_airports() -> tuple:
    """Return the canonical baseline airport list every invariant
    test should run against unconditionally.  See module-level
    ``_BASELINE_AIRPORTS`` for the rationale."""
    return _BASELINE_AIRPORTS


_AIRPORTS_CACHE: Optional[List[str]] = None


def airports_under_test() -> List[str]:
    """Resolved ICAO list for parametrised integration tests.

    Cached for the lifetime of the pytest session.  See module
    docstring for the env-var contract.
    """
    global _AIRPORTS_CACHE
    if _AIRPORTS_CACHE is not None:
        return _AIRPORTS_CACHE
    explicit = os.environ.get("O4_TEST_AIRPORTS", "").strip()
    if explicit:
        _AIRPORTS_CACHE = sorted({
            a.strip().upper()
            for a in explicit.split(",")
            if a.strip()})
        return _AIRPORTS_CACHE
    tile_str = os.environ.get("O4_TEST_TILE", "").strip()
    if tile_str:
        try:
            parts = [int(p.strip()) for p in tile_str.split(",")]
            assert len(parts) == 2
            lat, lon = parts
        except (ValueError, AssertionError):
            _AIRPORTS_CACHE = []
            return _AIRPORTS_CACHE
        _AIRPORTS_CACHE = _discover_airports_in_tile(lat, lon)
        return _AIRPORTS_CACHE
    _AIRPORTS_CACHE = []
    return _AIRPORTS_CACHE


def _discover_airports_in_tile(lat: int, lon: int) -> List[str]:
    """Return sorted ICAOs whose runways fall in the 1°×1° tile.

    Uses the same CIFP scanner the build pipeline uses
    (``auto_patch_v2.airport.cifp.discover_cifp_airports`` +
    ``read_threshold_dicts`` + ``airport_in_tile``) to ensure tests run
    against the exact airport set the build pipeline would touch.
    """
    cifp_path = os.path.join(xplane_root(), "Custom Data", "CIFP")
    if not os.path.isdir(cifp_path):
        return []
    from auto_patch_v2.airport.cifp import (
        airport_in_tile, discover_cifp_airports, read_threshold_dicts)
    found: List[str] = []
    for icao, filepath in discover_cifp_airports(cifp_path).items():
        # Only test against true 4-letter ICAOs (mirror the build
        # pipeline's ICAO mode).
        if not (len(icao) == 4 and icao.isalpha()):
            continue
        runways = read_threshold_dicts(filepath)
        if runways and airport_in_tile(runways, lat, lon):
            found.append(icao)
    return sorted(found)


# ══════════════════════════════════════════════════════════════════════
# THE SHARED DATA REPO IS NOT A TEST SCRATCH DIR (owner ruling e9daef5)
# ══════════════════════════════════════════════════════════════════════
# /Users/noah/XPTerrainBuilderData is THE corpus every lane MOUNTS.  A test
# that writes into it changes what every other lane measures, and nothing
# in a pytest report says so.
#
# THE MEASURED LEAK (2026-08-06).  ``tests/test_dsf_texture_modes.py``
# decodes the DSF it emits into ``tmp_path`` with
# ``tools/decode_dsf_terrain_table.decode_dsf``, which caches DSFTool's
# text dump under ``FNAMES.Default_dsf_cache_dir`` — the SHARED repo — in a
# directory keyed by the sha1 of the DSF's ABSOLUTE path.  Under
# ``tmp_path`` that path is different every run, so every run of those four
# tests minted a new cache directory that nothing would ever read again:
# 529 of the 530 directories in the shared ``Default_DSF_cache`` were this
# leak, one tile (``+50+010``, the synthetic fixture) over three weeks.
#
# Four fixes, because they close different holes:
#   1. THE REDIRECT (below) — the dump cache points at the worker's own
#      tmp dir for the whole session, so no test can author that cache at
#      all, whether or not it remembers to monkeypatch.  It rides an ENV
#      VARIABLE (``O4_DSF_CACHE_DIR``), read inside
#      ``O4_File_Names._apply_data_root``, so a module RELOAD recomputes
#      the redirect instead of undoing it.
#   2. THE OVERLAY (below) — ``Airport_mod_cache`` is fingerprint-keyed
#      DERIVED cache: a tree whose keys drift from what the shared corpus
#      is warm for REWRITES its sidecars.  The suite points the whole root
#      (``O4_AIRPORT_MOD_CACHE_DIR``) at a per-worker tmp overlay that
#      SYMLINKS every shared file, so reads stay warm and writes land
#      lane-local.
#   3. THE PER-TEST GUARD (below) — the harness's own
#      ``SharedRepoWriteGuard`` around EVERY test, in refuse mode: a
#      shared-repo write fails the test that made it, with a traceback
#      naming the writer.  Enforced per test, not asserted per session.
#   4. THE DETECTOR (below) — a session-scoped before/after snapshot of the
#      shared repo, so the NEXT unknown leak class is loud instead of
#      silent, including the ones no Python-level guard can see (a
#      subprocess's own writes).  It reuses
#      ``tools/harness/build_airport.py``'s own snapshot and scope register
#      (one implementation — the harness already answers "which artifact
#      class is this path" for builds).

#: The harness module, loaded AT MOST ONCE per worker process.  The audit
#: fixture below is per-TEST, and re-``exec_module``-ing a 1,800-line module
#: five thousand times would make the instrument the dominant cost of the
#: run it is supposed to observe.
_HARNESS_BUILD_MOD = None


def _harness_build_module():
    """``tools/harness/build_airport.py``, loaded by path.

    The harness owns the shared-repo snapshot, the scope register and the
    scope→description text.  A second copy here is the census-wrapper
    defect in a different costume."""
    global _HARNESS_BUILD_MOD
    if _HARNESS_BUILD_MOD is not None:
        return _HARNESS_BUILD_MOD
    import importlib.util
    path = os.path.normpath(os.path.join(
        _HERE, "..", "tools", "harness", "build_airport.py"))
    spec = importlib.util.spec_from_file_location(
        "conftest_harness_build_airport", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _HARNESS_BUILD_MOD = mod
    return mod


#: Refresh scopes the SUITE may warm.  EMPTY, and that is the point: the
#: suite writes NOTHING into the shared corpus, so every touched path is a
#: defect the detector fails on.
#:
#: WHY IT EMPTIED (suite-corpus-clean lane, 2026-08-08).  It used to carry
#: ``airport_mod_cache`` and ``dem`` as standing allowances.  What that
#: bought, measured: a guarded HECA harness build was REFUSED after suite
#: tests rewrote ``Airport_mod_cache`` paths — an SPJC cache path in the
#: blocked list of a HECA build, 646 s wasted — because "the suite may
#: warm it" and "no other lane may be measuring right now" are different
#: claims and only the first was written down.  The two scopes are now
#: structurally unreachable instead of authorised: the mod cache is a
#: lane-local copy-on-write overlay (fixture below), and an inset the suite
#: would have to CUT is refused loudly rather than warmed — a privately
#: cut inset is a private measurement frame (warm-vs-cold has moved
#: terrain 12 m), which is the two-corpora defect itself.
_SUITE_MAY_WARM: dict = {}


def unauthorised_shared_writes(changes: dict, scope_of) -> list:
    """The pure half of the detector: ``[(relpath, scope)]`` for every
    shared-repo path the suite is NOT allowed to have touched.

    Split out from the fixture so it has a known-answer twin
    (``tests/test_harness.py`` §8) — an instrument without one is not an
    instrument (RULINGS 2026-08-06, "Instrument truth is law").
    """
    touched = sorted(set(changes.get("added", ()))
                     | set(changes.get("modified", ()))
                     | set(changes.get("removed", ())))
    return [(p, scope_of(p)) for p in touched
            if scope_of(p) not in _SUITE_MAY_WARM and not is_lock_churn(p)]


def classify_shared_writes(changes: dict, scope_of, *, ledgered: dict,
                           redirected: set) -> tuple:
    """Split the detector's touched paths into ``(external, unlawful)``.

    ONE walk over the same population :func:`unauthorised_shared_writes`
    reports (that function is unchanged and keeps its own twin): each
    ``(relpath, scope)`` becomes EXTERNAL — printed, never a failure —
    when the observing process can point at another author, and stays
    UNLAWFUL otherwise, failing the suite with today's message.

    The two external doors, both borrowed from the BUILD audit
    (``shared_repo_guard.report_unauthorised_writes``'s
    EXTERNAL-CANDIDATE downgrade), and both taken as ARGUMENTS so this
    stays pure and twinnable offline:

      * ``ledgered`` — ``{relpath: {"ts", "scope"}}`` from
        ``shared_repo_guard.ledgered_refresh_paths(window_start,
        window_end)``: an AUTHORISED, locked, hash-stamped
        ``--refresh-data`` event by another session inside the suite's
        own observation window.  The measured case (RULINGS 2026-09-15ay
        tail): two ledgered ``osm_layers`` writes at 13:26:13 and
        13:29:27 turned every test of two suites into a teardown ERROR.
      * ``redirected`` — ``shared_repo_guard.redirected_scopes()``: a
        scope whose root THIS process pointed outside the repo, so no
        writer in it could have reached the shared copy.

    Nothing is hidden by either: an external delta is still named, with
    its path, scope and reason.  Only the attribution changes.
    """
    rows = unauthorised_shared_writes(changes, scope_of)
    external, unlawful = [], []
    for relpath, scope in rows:
        hit = ledgered.get(relpath)
        if hit:
            external.append((relpath, scope,
                             f"ledgered {hit.get('ts')} {hit.get('scope')}"))
        elif scope is not None and scope in redirected:
            external.append((relpath, scope, "redirected"))
        else:
            unlawful.append((relpath, scope))
    return external, unlawful


def is_lock_churn(relpath: str) -> bool:
    """A cross-process ``.lock`` coordination file (the harness's own
    ``is_lock_artifact`` predicate): CHURN, never corpus data.  A guarded
    build running BESIDE the suite creates and removes one in the shared
    repo lawfully (RULINGS: the lock primitive's create/remove is
    recorded churn), and until 2026-09-05 the session detector counted
    that as the suite's own write — reported by pytest as an ERROR at
    teardown of the LAST collected test (``tests/auto_patch_v2/test_why.py
    ::test_report_renders_every_section`` in that suite), which passes
    alone because a one-second window sees no concurrent build."""
    try:
        return bool(_harness_build_module().is_lock_artifact(relpath))
    except Exception:                                   # pragma: no cover
        return str(relpath).endswith(".lock")


#: Where the session redirected the DSFTool dump cache to.  Module-level
#: because a MODULE RELOAD undoes the redirect and the reloader has to be
#: able to put it back — see :func:`reapply_dsf_dump_cache_redirect`.
_LANE_DSF_CACHE_DIR = None


def reapply_dsf_dump_cache_redirect():
    """Re-point ``O4_File_Names.Default_dsf_cache_dir`` at this session's
    lane-local directory.  Call after ANY ``importlib.reload`` of
    ``O4_File_Names``.

    WHY THIS EXISTS (cycle-8 chore; the 12th standing suite red).  Cycle
    7.5 landed the redirect as a session fixture, and the guard in
    ``tests/test_harness.py`` still failed a full-suite run — with the
    guard's own message saying the cache "is already redirected
    session-wide above", which the assertion falsified.  The mechanism:
    ``tests/test_data_root.py`` reloads ``O4_File_Names`` after every one
    of its tests, the reload re-executes ``_apply_data_root()``, and that
    recomputes ``Default_dsf_cache_dir`` as ``<cwd>/Default_DSF_cache`` —
    which in a lane worktree is the SHARED REPO mount.  Every test that
    decoded a DSF afterwards on that xdist worker authored into the shared
    corpus again (the ``b5079c60`` directory the c8base battery
    disclosed).  Verdict (a) BUG, in the redirect: a session-scoped
    assignment cannot survive a module reload, and the fix is to make the
    reload put it back rather than to forbid reloading.
    """
    if _LANE_DSF_CACHE_DIR is None:
        return None
    import O4_File_Names as FNAMES
    FNAMES.Default_dsf_cache_dir = _LANE_DSF_CACHE_DIR
    return _LANE_DSF_CACHE_DIR


@pytest.fixture(scope="session", autouse=True)
def _dsf_dump_cache_is_lane_local(tmp_path_factory):
    """THE REDIRECT: no test may author the shared DSFTool dump cache.

    THE ENV VARIABLE IS THE REDIRECT; the direct assignment and
    :func:`reapply_dsf_dump_cache_redirect` are the belt.
    ``O4_DSF_CACHE_DIR`` is read inside ``O4_File_Names._apply_data_root``,
    which EVERY recompute path runs (a module reload, ``set_data_root``) —
    so the redirect survives them by construction rather than by whoever
    reloaded remembering to put it back.  The measured hole it closes: the
    dump written by the DSFTool SUBPROCESS, which no Python-level guard
    can intercept (``Default_DSF_cache/2e32f218/+50+010.dsf.tmp.text``,
    audit arm 2026-08-08).
    """
    global _LANE_DSF_CACHE_DIR
    try:
        import O4_File_Names as FNAMES
    except Exception:                                   # pragma: no cover
        yield
        return
    previous = FNAMES.Default_dsf_cache_dir
    previous_env = os.environ.get("O4_DSF_CACHE_DIR")
    _LANE_DSF_CACHE_DIR = str(tmp_path_factory.mktemp("default_dsf_cache"))
    os.environ["O4_DSF_CACHE_DIR"] = _LANE_DSF_CACHE_DIR
    FNAMES.Default_dsf_cache_dir = _LANE_DSF_CACHE_DIR
    try:
        yield
    finally:
        _LANE_DSF_CACHE_DIR = None
        if previous_env is None:
            os.environ.pop("O4_DSF_CACHE_DIR", None)
        else:
            os.environ["O4_DSF_CACHE_DIR"] = previous_env
        FNAMES.Default_dsf_cache_dir = previous


@pytest.fixture(scope="session", autouse=True)
def _rebuild_cache_is_session_local(tmp_path_factory):
    """No test writes a rebuild cache into the data folder (RULINGS
    2026-11-10d (4)): ``O4_REBUILD_CACHE_DIR``, read at call time by
    ``O4_File_Names.rebuild_root``, points at a session folder.  A test
    tile's cache is its own (``O4_Rebuild_Cache`` gives a second tile
    folder of the same tile a second cache)."""
    previous = os.environ.get("O4_REBUILD_CACHE_DIR")
    os.environ["O4_REBUILD_CACHE_DIR"] = str(
        tmp_path_factory.mktemp("rebuild_cache"))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("O4_REBUILD_CACHE_DIR", None)
        else:
            os.environ["O4_REBUILD_CACHE_DIR"] = previous


#: Where the session mirrored the shared ``Airport_mod_cache`` to.  Module
#: level for the same reason as the dump cache above: the twins read it.
_LANE_AIRPORT_MOD_CACHE_DIR = None


def mirror_tree_as_overlay(source_root: str, overlay_root: str) -> dict:
    """Delegates to the harness's single implementation (moved into
    tools/harness/shared_repo_guard.py 2026-08-11 so the harness build
    entry's per-run engine-cache redirect and this suite overlay share
    ONE mirror — the census-wrapper precedent, owner ruling e9daef5).

    Renamed with the mirror itself 2026-08-12: it seeds COPY-ON-WRITE
    (clonefile) rather than symlinks, because the engine's sidecar writers
    truncate the cache path in place and followed the links straight into
    the shared corpus."""
    return _harness_build_module().mirror_tree_as_overlay(
        source_root, overlay_root)


def arm_lane_local_derived_caches() -> bool:
    """Arm the DERIVED-cache redirects when NOTHING else has.

    THE HOLE THIS CLOSES (measured 2026-09-01, lane hard5).  The overlay
    and the per-test write guard below are pytest FIXTURES, so they arm
    for ``pytest`` and for ``tools/harness/build_airport.py`` (which arms
    its own) — and for NOTHING ELSE.  A plain
    ``venv/bin/python probe.py`` that does ``import conftest;
    cached_airport_layout("SPLP", ...)`` — the attribution-probe idiom
    this repo runs constantly — therefore built against the SHARED
    ``Airport_mod_cache`` and wrote
    ``Airport_mod_cache/SPLP Test/o4_object_footprints_-13-078.cache``
    into it at 11:59:51, flagging two other lanes' concurrent arms
    CONTAMINATED.  Nothing was wrong with the redirect; it simply was
    not armed on that path.

    So the arming moves to the ONE place every layout build goes through
    (``_build_cached``).  Under pytest and under the harness the env is
    already set and this is a no-op — the fixtures below stay the
    authority for their own sessions; there is one mirror implementation
    (the harness's) and this adds no second copy of it.  Returns True
    when THIS call armed the redirects.
    """
    global _LANE_AIRPORT_MOD_CACHE_DIR
    if os.environ.get("O4_AIRPORT_MOD_CACHE_DIR"):
        return False                     # a fixture / the harness owns it
    import tempfile
    try:
        harness = _harness_build_module()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] derived-cache redirect unavailable: {exc!r} — "
              f"this build may write the SHARED corpus; run it through "
              f"tools/harness/build_airport.py instead")
        return False
    root = tempfile.mkdtemp(prefix="o4_lane_derived_caches_")
    overlay = os.path.join(root, "airport_mod_cache")
    os.makedirs(overlay, exist_ok=True)
    mirror_tree_as_overlay(
        os.path.join(harness.DATA_REPO, "Airport_mod_cache"), overlay)
    os.environ["O4_AIRPORT_MOD_CACHE_DIR"] = overlay
    _LANE_AIRPORT_MOD_CACHE_DIR = overlay
    if not os.environ.get("O4_DSF_CACHE_DIR"):
        dsf = os.path.join(root, "dsf_cache")
        os.makedirs(dsf, exist_ok=True)
        os.environ["O4_DSF_CACHE_DIR"] = dsf
    print(f"[conftest] ARMED lane-local derived-cache redirects for an "
          f"out-of-pytest build (no fixture, no harness): "
          f"O4_AIRPORT_MOD_CACHE_DIR={overlay}")
    return True


@pytest.fixture(scope="session", autouse=True)
def _airport_mod_cache_is_a_lane_local_overlay(tmp_path_factory):
    """THE OVERLAY: no test may author the shared per-pack sidecar cache.

    ``Airport_mod_cache`` holds fingerprint- and version-keyed DERIVED
    caches (``o4_object_*``, ``o4_dsf_*``, the library index).  A tree
    whose cache keys drift from what the shared corpus is warm for
    REWRITES them — which is not hypothetical: an SPJC cache path rewritten
    by the suite refused a concurrent guarded HECA build on 2026-08-08
    (646 s).  The zero an audit measures from a key-matching tree is state,
    not structure, so the redirect is unconditional.

    Per WORKER (``tmp_path_factory`` is worker-private under xdist), and
    instant in practice: 1,131 files / 22 GB apparent seeded in 0.10 s for
    ~420 KB of real disk, because a clone shares its blocks until written
    (measured 2026-08-12 on the real corpus).
    """
    global _LANE_AIRPORT_MOD_CACHE_DIR
    try:
        harness = _harness_build_module()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] mod-cache overlay unavailable: {exc!r}")
        yield
        return
    shared = os.path.join(harness.DATA_REPO, "Airport_mod_cache")
    overlay = str(tmp_path_factory.mktemp("airport_mod_cache"))
    mirror_tree_as_overlay(shared, overlay)
    previous_env = os.environ.get("O4_AIRPORT_MOD_CACHE_DIR")
    os.environ["O4_AIRPORT_MOD_CACHE_DIR"] = overlay
    _LANE_AIRPORT_MOD_CACHE_DIR = overlay
    try:
        yield
    finally:
        _LANE_AIRPORT_MOD_CACHE_DIR = None
        if previous_env is None:
            os.environ.pop("O4_AIRPORT_MOD_CACHE_DIR", None)
        else:
            os.environ["O4_AIRPORT_MOD_CACHE_DIR"] = previous_env


#: Where the session mirrored the shared OSM regional-extract store to.
#: Module level for the same reason as the two caches above: the twins
#: read it.
_LANE_OSM_EXTRACT_STORE_DIR = None


@pytest.fixture(scope="session", autouse=True)
def _osm_regional_extract_store_is_a_lane_local_overlay(tmp_path_factory):
    """THE THIRD OVERLAY: no test may author the shared OSM clip store.

    THE MEASURED LEAK (attributed 2026-09-01, hard4 lane).  Eight
    orphaned ``clip_-012-0078_69d512e41ade-part0.osm.pbf.tmp-<pid>-<tid>
    .osm.pbf`` files sit in
    ``<repo>/OSM_data/_regional_extracts/clips`` — 11.3 MB each, one per
    run that touched SPJC's region, the newest stamped 08:40:49 inside
    the 08:37:40-08:59:05 window of the 2026-09-01 full suite whose
    session detector errored on ALL EIGHTEEN xdist workers.

    HOW IT GETS PAST EVERYTHING.  ``O4_OSM_Extracts._cut_clip`` hands the
    part paths to ``O4_OSM_Extract_Filter.cut_clip_parts_with_osmium``,
    which writes ``<part>.tmp-<pid>-<tid>.osm.pbf`` beside the part and
    then renames it into place.  The writer is the osmium-tool
    SUBPROCESS, so the per-test ``SharedRepoWriteGuard`` — a Python-level
    guard — never sees the bytes land; only the Python ``os.replace``
    is refused, and ``_clip_for_query``'s broad ``except Exception``
    swallows that refusal ("Clipped OSM cache unavailable … filtering the
    full extracts") and the build carries on.  So the clip never
    completes, the cache key never serves, and every later run re-cuts
    and re-orphans another 11.3 MB.  Exactly the blind spot the session
    detector's own message names: "written by a SUBPROCESS or a C
    extension".

    THE SHAPE OF THE FIX is the mod cache's, for the same reasons: a
    COPY-ON-WRITE read-through overlay keeps the warm clips and region
    extracts readable (a cold store would make every OSM query re-cut
    for real) while every write — the subprocess's tmp file included —
    lands lane-local.  ``STORE_DIRECTORY`` is module-level and
    documented mutable for exactly this ("Module-level and mutable so
    tests monkeypatch it at a tmp_path"), and ``_store_path`` reads it
    at CALL time, so the assignment reaches every path in the module.
    Nothing reloads ``O4_OSM_Extracts``, and its store is derived from
    ``FNAMES.OSM_dir`` at ITS OWN import, so the data-root reloads in
    ``tests/test_data_root.py`` cannot recompute it out from under us
    the way they did the DSF dump cache.
    """
    global _LANE_OSM_EXTRACT_STORE_DIR
    try:
        harness = _harness_build_module()
        import O4_OSM_Extracts as EXTRACTS
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] extract-store overlay unavailable: {exc!r}")
        yield
        return
    shared = EXTRACTS.STORE_DIRECTORY
    overlay = str(tmp_path_factory.mktemp("osm_regional_extracts"))
    if os.path.isdir(shared):
        mirror_tree_as_overlay(shared, overlay)
    previous = EXTRACTS.STORE_DIRECTORY
    EXTRACTS.STORE_DIRECTORY = overlay
    # The APPLICATION's extract-maintenance thread (Geofabrik index refresh
    # + region downloads) is started by the Qt window under test; in the
    # suite it is a live download on a daemon thread that outlives its test
    # (issue #122: the network guard booked it against test_qt_about).  The
    # started-flag is what start_background_maintenance checks: set, the
    # suite never starts it.  No test exercises the thread itself.
    EXTRACTS._maintenance_started.set()
    _LANE_OSM_EXTRACT_STORE_DIR = overlay
    try:
        yield
    finally:
        _LANE_OSM_EXTRACT_STORE_DIR = None
        EXTRACTS.STORE_DIRECTORY = previous


@pytest.fixture(scope="session", autouse=True)
def _the_shared_data_repo_survives_the_suite():
    """THE DETECTOR: fail the session if a test wrote into the shared repo.

    Cheap by measurement: the full walk is 3,430 files in ~11 ms, twice per
    worker.  Attribution is per-session, not per-test — under ``-n auto``
    every worker sees every worker's writes — so the failure names the
    PATHS and says how to attribute them (re-run the suspect module with
    ``-n0``).  Its one blind spot, stated rather than discovered: a write
    from a LATER session-teardown finalizer than this one lands after the
    closing snapshot.  Verified end-to-end 2026-08-06 — a write during a
    test errors the session (exit 1) naming path and scope.  ``O4_ALLOW_SHARED_REPO_WRITES=1`` downgrades it to a printed
    report for the rare deliberate case (a corpus refresh under the
    harness's own ``--refresh-data``, which records its own ledger entry).

    THE EXTERNAL DOWNGRADE (2026-09-15, lane ``suiteexternal``).  A delta
    another process authored is not the suite's write: this fixture stamps
    the observation window around its two snapshots and, at teardown,
    :func:`classify_shared_writes` names as EXTERNAL every touched path a
    ledgered ``--refresh-data`` wrote inside that window, or whose scope
    this process redirected out of the repo (the build audit's own
    EXTERNAL-CANDIDATE doors, ``ledgered_refresh_paths`` and
    ``redirected_scopes``, imported through the harness module — never
    copied).  Those are PRINTED, never failed; every other delta fails
    exactly as before.  The measured case: two ledgered ``osm_layers``
    writes at 13:26:13 and 13:29:27 on 2026-09-15 made every test of two
    suites a teardown ERROR (RULINGS 2026-09-15ay tail).

    STATED RESIDUAL, not solved here: ``record_refresh`` appends its
    record AFTER the refresh's own after-snapshot, so a refresh still
    RUNNING at this teardown has no ledger record yet and its delta still
    fails the suite.  The in-flight case only.
    """
    try:
        harness = _harness_build_module()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] shared-repo detector unavailable: {exc!r}")
        yield
        return
    repo = harness.DATA_REPO
    if not os.path.isdir(repo):
        yield
        return
    window_start = time.strftime(harness.REFRESH_TS_FORMAT)
    before = harness.shared_repo_snapshot(repo)
    try:
        yield
    finally:
        changes = harness.snapshot_diff(
            before, harness.shared_repo_snapshot(repo))
        window_end = time.strftime(harness.REFRESH_TS_FORMAT)
        try:
            ledgered = harness.ledgered_refresh_paths(window_start,
                                                      window_end)
        except Exception as exc:                        # pragma: no cover
            print(f"[conftest] refresh ledger unreadable: {exc!r}")
            ledgered = {}
        try:
            redirected = harness.redirected_scopes()
        except Exception:                               # pragma: no cover
            redirected = set()
        external, unlawful = classify_shared_writes(
            changes, harness.scope_of,
            ledgered=ledgered, redirected=redirected)
        if external:
            print(f"\n[conftest] shared-repo EXTERNAL delta(s) during the "
                  f"suite — NOT the suite's writes, named not hidden "
                  f"({len(external)}):")
            for path, scope, reason in external[:20]:
                print(f"  [{scope or 'unscoped'}] {path} — {reason}")
            if len(external) > 20:
                print(f"  … and {len(external) - 20} more")
        churn = sorted(p for k in ("added", "modified", "removed")
                       for p in changes.get(k, ()) if is_lock_churn(p))
        if churn:
            print(f"\n[conftest] shared-repo LOCK CHURN during the suite (a guarded "
                  f"build beside it; coordination state, never corpus data): {churn[:8]}")
        if unlawful:
            lines = [
                f"THE TEST SUITE WROTE INTO THE SHARED DATA REPO {repo}.",
                "(pytest reports this session-teardown failure as an ERROR at "
                "teardown of the LAST collected test — that test is not the writer.)",
                "Owner ruling e9daef5: it is THE corpus every lane mounts; "
                "a test that writes there changes what every other lane "
                "measures, and no pytest report says so.",
                f"{len(unlawful)} unauthorised path(s):",
            ]
            for path, scope in unlawful[:20]:
                lines.append(f"  [{scope or 'unscoped'}] {path}")
            if len(unlawful) > 20:
                lines.append(f"  … and {len(unlawful) - 20} more")
            lines += [
                "THE SUITE HAS NO STANDING WRITE ALLOWANCE: every scope is "
                "unauthorised, so this is a leak, never a registered one.",
                "FIX: point the writer at tmp_path (the DSFTool dump cache "
                "and the per-pack Airport_mod_cache root are already "
                "redirected session-wide above).",
                "WHAT GOT PAST WHAT: the per-test guard refuses every "
                "PYTHON-level shared-repo write at its call site, so a path "
                "reaching here was written by a SUBPROCESS or a C "
                "extension, or outside a test (a session fixture window).",
                "ATTRIBUTION: this snapshot is per-SESSION, and under "
                "-n auto every worker sees every worker's writes — re-run "
                "the suspect module with -n0 to attribute it.",
                "Deliberate refresh? Do it through "
                "tools/harness/build_airport.py --refresh-data <scope>, "
                "which locks, snapshots and ledgers it "
                "(O4_ALLOW_SHARED_REPO_WRITES=1 silences this detector).",
            ]
            message = "\n".join(lines)
            if os.environ.get("O4_ALLOW_SHARED_REPO_WRITES", "0") == "1":
                print("\n[conftest] " + message)
            else:
                pytest.fail(message, pytrace=False)


# ══════════════════════════════════════════════════════════════════════
# THE PER-TEST GUARD, AND THE PER-TEST WRITE AUDIT
# ══════════════════════════════════════════════════════════════════════
# The detector above is per-SESSION: it says the suite wrote, never WHICH
# test wrote.  Under ``-n auto`` every worker sees every worker's writes,
# so attribution costs a ``-n0`` re-run of a suspect module.  Both fixtures
# below wrap each test in the harness's own :class:`SharedRepoWriteGuard`,
# which attributes the write to the test that made it — they differ only in
# what happens next, so EXACTLY ONE of them installs (see
# :func:`_per_test_guard_mode`; two stacked guards would double-record and
# make the inner one's restore order matter):
#
#   * REFUSE (the default, permanent): the write raises at its call site,
#     failing that test with a traceback naming the writer.
#   * AUDIT (``O4_SUITE_WRITE_AUDIT=1``): RECORD-ONLY — it observes and
#     lets the write proceed, because a blocking guard would change test
#     outcomes and enumerate the offenders of a different suite.  Output
#     goes to ``${O4_SUITE_WRITE_AUDIT_OUT}.${PYTEST_XDIST_WORKER-master}``
#     — one file per worker, so concurrent appends never interleave a line.

def shared_repo_write_audit_rows(nodeid: str, guard) -> list:
    """The pure half of the audit: one row per write ``guard`` observed.

    Split out from the fixture for the same reason
    :func:`unauthorised_shared_writes` was — an instrument without a
    known-answer twin is not an instrument (RULINGS 2026-08-06); the twin
    is ``tests/test_harness.py`` §8.  ``kind`` separates a real
    unauthorised-class write from the two ruled churn classes the guard
    lets through (``.lock`` coordination state, the derived library-index
    sidecar), which are not corpus mutations and must not be counted as
    offenders.
    """
    rows = []
    for kind, entries in (("blocked", getattr(guard, "blocked", ())),
                          ("lock_churn", getattr(guard, "lock_churn", ())),
                          ("lib_index_churn",
                           getattr(guard, "library_index_churn", ()))):
        for entry in entries or ():
            row = {"nodeid": nodeid, "kind": kind,
                   "path": entry.get("path"), "scope": entry.get("scope")}
            if "via" in entry:
                row["via"] = entry["via"]
            if "op" in entry:
                row["op"] = entry["op"]
            rows.append(row)
    return rows


def _suite_write_audit_out() -> str:
    """This worker's audit file.  ``master`` when xdist is not in play."""
    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    return f"{os.environ['O4_SUITE_WRITE_AUDIT_OUT']}.{worker}"


#: what one xdist worker of this suite is budgeted (owner 2026-11-25: "~1.5 GB")
XDIST_WORKER_GB = 1.5


@pytest.hookimpl(tryfirst=True)
def pytest_xdist_auto_num_workers(config):
    """``-n auto`` asks the machine, not the cores alone (owner 2026-11-25,
    eight lanes' suites and replays at once met macOS's low-swap kills):
    the workers of :data:`XDIST_WORKER_GB` the machine memory ledger admits
    now (``O4_Machine_Jobs._admissible_workers``), at most the cores.  An
    idle machine gets every core, as before.  A CI runner (``CI`` set: a
    dedicated machine below the gate's headroom for good) and an explicit
    ``PYTEST_XDIST_AUTO_NUM_WORKERS`` keep xdist's own answer."""
    if os.environ.get("CI") or os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return None
    try:
        import O4_Machine_Jobs as _jobs
        return _jobs._admissible_workers(XDIST_WORKER_GB, os.cpu_count() or 1)
    except Exception:                      # noqa: BLE001 — xdist decides
        return None


def _admit_suite(config, slots) -> None:
    """THE SUITE TAKES ITS MEMORY FIRST (#2375): the controller of a dev
    session (not a CI runner, not an xdist worker, not a suite a test
    started — the outer one already holds the machine) waits on the
    machine memory ledger, trims ``-n`` to the workers it admits
    (``O4_Machine_Jobs._admit_suite_workers``) and holds their memory to
    the end.
    Runs before :data:`ENV_UNGATED` is set: the gate must see the machine."""
    if (os.environ.get("CI") or os.environ.get("PYTEST_XDIST_WORKER")
            or os.environ.get(slots.ENV_UNGATED)):
        return
    tx = list(getattr(config.option, "tx", None) or [])
    workers = len(tx) if tx and all(t == "popen" for t in tx) else 1
    try:
        import O4_Machine_Jobs as _jobs
        admitted = _jobs._admit_suite_workers(workers, XDIST_WORKER_GB)
    except Exception:                      # noqa: BLE001 — the gate never fails a suite
        return
    if tx and admitted < workers:
        print("Machine gate: -n %d trimmed to %d workers the machine admits now"
              % (workers, admitted), flush=True)
        config.option.tx = tx[:admitted]


def pytest_configure(config):
    """Refuse the audit arm at SESSION START if it has nowhere to write.

    Discovering the missing path at the first offending test would throw
    away everything measured before it — and under xdist, on a worker
    whose error is easy to miss."""
    # THE v2 WORK POOL IS SERIAL IN THE SUITE (issue #362, lane ``parpack``):
    # a build uses every core (``auto_patch_v2/airport/pool.py``); a suite
    # under xdist must not spawn eighteen interpreters per fixture.  Pinned
    # in THIS HOOK — never at import (``tools/harness/build_airport.py``
    # imports this file, and a real build would then run on one core) and
    # never sniffed by the engine (``"pytest" in sys.modules`` is true in a
    # harness build for the same reason: measured, lane ``parpack``).  A
    # test that wants a pool asks for one (``WorkPool(workers=N)``).
    from auto_patch_v2.airport import pool as _v2_pool
    _v2_pool.configure(1)
    # THE MACHINE BUDGET IS NOT UNDER TEST HERE (#1225): a CI runner (2-4
    # cores, 7-16 GB) measures one slot and sits below the live memory
    # gate's headroom for good, which serialises every scheduling test.
    # The suite runs a fixed, ungated session; the slot tests that exercise
    # the gate or the measured capacity unset these themselves.  Same hook
    # rule as above: never at import.
    import O4_Machine_Slots as _slots
    _admit_suite(config, _slots)
    os.environ[_slots.ENV_UNGATED] = "1"
    # #2103: nor is the disk's free-space floor (this machine's free
    # space must not hold a scheduling test); its twins unset it.
    os.environ["O4_DISK_FLOOR_UNGATED"] = "1"
    if not os.environ.get(_slots.ENV_DIR):
        os.environ.setdefault(_slots.ENV_CAPACITY, "16")
    if os.environ.get("O4_SUITE_WRITE_AUDIT", "0") != "1":
        return
    out = os.environ.get("O4_SUITE_WRITE_AUDIT_OUT", "").strip()
    if not out or not os.path.isabs(out):
        raise pytest.UsageError(
            "O4_SUITE_WRITE_AUDIT=1 needs O4_SUITE_WRITE_AUDIT_OUT set to "
            f"an ABSOLUTE path for the per-test JSONL rows (got {out!r}); "
            "each worker appends to <path>.<worker>.")


def _map_tile_workers_never_start():
    """Disarm the Qt map's tile-download worker pool (issue #1786).

    ``O4_Qt_Map.MapView._start_workers`` spawns daemon threads that loop
    forever pulling tiles from tile.openstreetmap.org and the imagery
    providers; a window fixture that never disabled them left workers
    whose DNS lookups the network guard booked against the NEXT test.
    The per-view ``v._start_workers = lambda: None`` the map tests set by
    hand is made suite-wide here, on the class, once the module is
    imported, so no worker ever starts and none outlives its test.
    Tests that exercise fetching call ``_fetch_tile`` directly."""
    qtmap = sys.modules.get("O4_Qt_Map")
    view = getattr(qtmap, "MapView", None)
    if view is not None and not getattr(view, "_o4_suite_no_workers", False):
        view._start_workers = lambda self: None
        view._o4_suite_no_workers = True


def _window_storage_cleanup_never_starts():
    """Disarm the window's automatic storage cleanup (#1724) in the suite.

    ``MainWindow._storage_auto_clean`` starts a daemon thread at every
    launch that walks the data folder (``storage_auto_clean`` ->
    ``storage_budget.status`` -> the on-demand index).  Under a suite that
    builds hundreds of windows, a garbage collection run ON THAT THREAD
    destroys an earlier test's Qt objects off the GUI thread: Windows CI
    died with an access violation (exit 139) and macOS with a bus error in
    ``test_qt_stop_resume`` once the batch-15 storage work made the thread
    live longer.  Same class-level rule as the map workers; the cleanup
    itself is tested through ``O4_Qt_Settings_Storage.run_auto_clean`` and
    ``o4_engine.storage.storage_auto_clean`` directly."""
    gui = sys.modules.get("O4_Qt_GUI")
    window = getattr(gui, "MainWindow", None)
    if window is not None and not getattr(window, "_o4_suite_no_clean", False):
        window._storage_auto_clean = lambda self: None
        window._o4_suite_no_clean = True


@pytest.fixture(autouse=True)
def _qt_map_tile_workers_are_disarmed():
    _map_tile_workers_never_start()
    _window_storage_cleanup_never_starts()
    yield
    _map_tile_workers_never_start()


def pytest_collection_finish(session):
    # Test modules import the Qt window at collection: disarm before any
    # fixture (even session-scoped) can build a MapView.
    _map_tile_workers_never_start()
    _window_storage_cleanup_never_starts()


@pytest.fixture(autouse=True)
def _no_test_reaches_the_network():
    """A refused network reach fails ITS OWN test (issue #122).

    Production paths often catch broadly (the inset mask's ``except
    Exception`` turned the refusal into a WARNING), so the raise alone
    would let a test that reached for the network pass silently — and
    pass differently on a runner with a slow server.  The refusals this
    test recorded are named at teardown.  A refusal raised by a
    background thread an EARLIER test left running is booked here too;
    the thread name in the message says whose it is."""
    with _NETWORK_REFUSALS_LOCK:
        start = len(_NETWORK_REFUSALS)
    yield
    with _NETWORK_REFUSALS_LOCK:
        mine = _NETWORK_REFUSALS[start:]
    if mine:
        lines = "\n".join(
            f"  {how} {host!r}:{port!r} (thread {thread!r})"
            for (how, host, port, thread) in mine)
        pytest.fail(
            "this test reached for the network (issue #122; refused by "
            f"tests/conftest.py, stub the caller):\n{lines}",
            pytrace=False)


def _per_test_guard_mode():
    """Which per-test guard installs around every test: ONE decision.

    ``"audit"`` (record-only), ``"refuse"`` (the permanent guard), or
    ``None`` (neither).  The audit arm WINS over
    ``O4_ALLOW_SHARED_REPO_WRITES``: it is the instrument that measures
    what the suite writes, and it prevents nothing anyway.
    """
    if os.environ.get("O4_SUITE_WRITE_AUDIT", "0") == "1":
        return "audit"
    if os.environ.get("O4_ALLOW_SHARED_REPO_WRITES", "0") == "1":
        return None
    return "refuse"


@pytest.fixture(autouse=True)
def _no_test_writes_the_shared_repo():
    """THE PER-TEST GUARD: a shared-repo write fails ITS OWN test.

    The property is ENFORCED per test rather than asserted per session
    (owner ruling e9daef5).  What that changes, concretely: the session
    detector reports a path and hands you a ``-n0`` re-run to find the
    author, while this raises ``SharedRepoWriteBlocked`` inside the
    writing call, so the traceback IS the attribution — and the corpus
    still has what it had before the test ran.

    ``allow_library_index=False`` (spec §8.2 R-e): with the mod-cache
    overlay in place nothing should reach the sidecar's real path, so the
    harness build's allowance for it would only ever hide a bypass here.
    The ``.lock`` allowance stands — cross-process coordination state is
    not corpus data, and refusing it makes concurrent-safe cache READS
    impossible.
    """
    if _per_test_guard_mode() != "refuse":
        yield
        return
    try:
        harness = _harness_build_module()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] shared-repo guard unavailable: {exc!r}")
        yield
        return
    repo = harness.DATA_REPO
    if not os.path.isdir(repo):
        yield
        return
    # ``root`` is the ENGINE dir: its mounted data-dir symlinks are half
    # the guard's prefix set (a lane writes ``OSM_data/...`` relative,
    # through a symlink, never mentioning the repo path at all).
    with harness.SharedRepoWriteGuard(
            set(), root=os.path.dirname(_HERE), repo=repo,
            allow_library_index=False):
        yield


@pytest.fixture(autouse=True)
def _shared_repo_write_audit(request):
    """Record every shared-repo write THIS test makes (audit arm only)."""
    if _per_test_guard_mode() != "audit":
        yield
        return
    try:
        harness = _harness_build_module()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] write audit unavailable: {exc!r}")
        yield
        return
    repo = harness.DATA_REPO
    if not os.path.isdir(repo):
        yield
        return
    # ``root`` is the ENGINE dir: its mounted data-dir symlinks are half
    # the guard's prefix set (a lane writes ``OSM_data/...`` relative,
    # through a symlink, never mentioning the repo path at all).
    guard = harness.SharedRepoWriteGuard(
        set(), root=os.path.dirname(_HERE), repo=repo, record_only=True)
    with guard:
        yield
    rows = shared_repo_write_audit_rows(request.node.nodeid, guard)
    if not rows:
        return
    out = _suite_write_audit_out()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "a", encoding="utf-8", newline="") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


# ══════════════════════════════════════════════════════════════════════
# THE X-PLANE INSTALL IS NOT A TEST SCRATCH DIR EITHER (2026-08-09)
# ══════════════════════════════════════════════════════════════════════
# Everything above protects the SHARED DATA REPO; nothing protected the
# real X-Plane install at ``xplane_root()`` — which tests legitimately
# READ (CIFP, apt.dat, Custom Scenery pack originals) and must never
# WRITE: it is production state, owned by X-Plane and the owner's app,
# and the suite has no lawful write into it at all.
#
# THE MEASURED INCIDENT (2026-08-09).  A test in
# ``tests/test_post_mesh.py`` called ``monkeypatch.undo()`` MID-TEST,
# which tore down its own ``phase_two_harness`` fixture's patches — the
# ``FNAMES.patch_dir`` redirect into ``tmp_path`` AND the DSFTool stub.
# ``post_mesh.rebake_dsf_objects`` then read the REAL ``+35-081``
# worklist from the production Patches directory, ran the real KCLT pack
# against a 2-triangle synthetic mesh, found every anchor outside it,
# and its reversion pass restored 49 pack ``.obj`` files from their
# ``.anchor_bak`` backups and rewrote the pack's
# ``.o4_reanchor_provenance.json`` — with ``shutil.copy2`` preserving
# mtimes, so the damage left no recent-mtime trace.
#
# The guard below is the shared-repo per-test guard's shape on the
# install: reads untouched, any write under the install refuses at the
# call site with a traceback naming the writer.  There is deliberately
# no audit arm, no allowance register and no env override — unlike the
# shared repo there is no ``--refresh-data`` analogue here, because no
# test write into the install is ever lawful.

class XPlaneInstallWriteBlocked(RuntimeError):
    """A test tried to write inside the X-Plane install, and the guard
    stopped it."""


#: The install guard CLASS, built AT MOST ONCE per worker — lazily,
#: because subclassing needs :func:`_harness_build_module` and conftest
#: must still import on a tree where the harness is broken.
_XPLANE_GUARD_CLS = None


def _xplane_guard_class():
    """The install write guard, INHERITING the harness's interceptor.

    ``SharedRepoWriteGuard.__enter__`` owns the patching machinery —
    ``builtins.open`` / ``os.open`` in writing modes, the rename /
    replace / remove / unlink / rmdir / mkdir / makedirs / truncate
    family, the mkdir-on-an-existing-dir no-op allowance, the two-path
    checks.  A second copy of that machinery is the census-wrapper
    defect, so this class overrides ONLY the predicate (any path under
    the install root) and the refusal (its own exception, naming the
    install), and inherits the rest.
    """
    global _XPLANE_GUARD_CLS
    if _XPLANE_GUARD_CLS is not None:
        return _XPLANE_GUARD_CLS
    harness = _harness_build_module()

    class _XPlaneInstallWriteGuard(harness.SharedRepoWriteGuard):
        def __init__(self, install_root: str):
            # Deliberately NOT calling super().__init__: the parent wires
            # refresh scopes, repo prefixes and churn registers that have
            # no install analogue.  The inherited __enter__/__exit__ read
            # exactly these attributes.
            self.install_root = install_root
            self._roots = tuple(sorted({os.path.abspath(install_root),
                                        os.path.realpath(install_root)}))
            self.enabled = True
            self.blocked: list = []
            self._saved: dict = {}

        def _violation(self, path, op=None):
            try:
                s = os.fspath(path)
            except TypeError:
                return None                    # an fd, not a path
            if not isinstance(s, (str, bytes)):
                return None
            if isinstance(s, bytes):
                s = s.decode("utf-8", "replace")
            ap = s if os.path.isabs(s) else os.path.abspath(s)
            for root in self._roots:
                if ap == root or ap.startswith(root + os.sep):
                    return os.path.relpath(ap, root), None
            return None

        def _refuse(self, rel, scope, how):
            self.blocked.append({"path": rel, "via": how})
            raise XPlaneInstallWriteBlocked(
                f"BLOCKED: this test tried to {how} '{rel}' inside the "
                f"X-PLANE INSTALL ({self.install_root}).  The install is "
                f"production state: tests READ it (CIFP, apt.dat, pack "
                f"originals) and never write it.  The measured incident "
                f"(2026-08-09): a monkeypatch.undo() mid-test dropped the "
                f"phase-two harness's own redirects and the reversion "
                f"pass restored 49 real KCLT pack .obj files from their "
                f".anchor_bak backups, mtime-preserved, traceless.\n"
                f"FIX: point the writer at tmp_path — redirect patch_dir "
                f"/ the pack root the way phase_two_harness does, or "
                f"build a synthetic install under tmp_path and point "
                f"XPLANE_ROOT at it.")

    _XPLANE_GUARD_CLS = _XPlaneInstallWriteGuard
    return _XPLANE_GUARD_CLS


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """No test leaves a stand-in engine module in ``sys.modules`` (#639).

    Runs AFTER every function fixture is finalised (``monkeypatch`` has put
    its own entries back by then): the stand-ins installed through
    ``tests/module_isolation.install`` are restored exactly, and anything
    first-party still there that is not the engine's own module fails THIS
    test by name — then is taken out, so the next test on the worker does
    not inherit it.
    """
    try:
        return (yield)
    finally:
        from tests import module_isolation
        module_isolation.restore_all()
        leaked = module_isolation.left_behind()
        if leaked:
            module_isolation.evict(leaked)
            pytest.fail(
                f"{item.nodeid} left stand-in engine modules in sys.modules: "
                f"{', '.join(leaked)}.  Install them with tests/"
                f"module_isolation.install (or monkeypatch.setitem), never "
                f"by bare assignment.", pytrace=False)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Stash each phase's report on the item, so the install guard's
    teardown can tell "the refusal already failed the test" from "the
    refusal was swallowed" — only the latter needs its own failure."""
    outcome = yield
    report = outcome.get_result()
    setattr(item, "_o4_report_" + report.when, report)


@pytest.fixture(autouse=True)
def _no_test_writes_the_xplane_install(request):
    """THE INSTALL GUARD: a write into the X-Plane install fails ITS OWN
    test, with a traceback naming the writer.

    Pinned to ``xplane_root()`` AT SETUP — before any test-local
    monkeypatching — so a test that builds a synthetic install under
    ``tmp_path`` and points ``XPLANE_ROOT`` at it stays free to write
    there while the REAL install stays guarded.  Armed even when the
    install is absent: a write would otherwise CREATE the default path.
    Reads stay allowed — e.g. ``tests/test_object_anchor.py::
    test_kclt_eight_bake_pool_end_to_end`` reads the KCLT pack's
    ``.anchor_bak`` originals.

    After the test, a refusal the test SWALLOWED (the engine's broad
    ``except Exception`` shape — the same hole
    ``require_no_swallowed_write_block`` closes for harness builds)
    fails the test too: the write was still prevented, but a green test
    that tried is the incident with better luck.
    """
    try:
        guard_cls = _xplane_guard_class()
    except Exception as exc:                            # pragma: no cover
        print(f"[conftest] X-Plane install guard unavailable: {exc!r}")
        yield None
        return
    guard = guard_cls(xplane_root())
    with guard:
        yield guard
    if not guard.blocked:
        return
    for phase in ("setup", "call"):
        report = getattr(request.node, "_o4_report_" + phase, None)
        if report is not None and report.failed:
            return      # the refusal already failed the test at its call
    lines = "\n".join(f"  - BLOCKED {b['via']} '{b['path']}'"
                      for b in guard.blocked)
    pytest.fail(
        f"the X-Plane install write guard blocked {len(guard.blocked)} "
        f"write(s) during this test and the test did not fail — "
        f"something caught the refusal and carried on (the engine's "
        f"broad ``except Exception`` shape):\n{lines}\n"
        f"The install is intact; the test is not.  Point the writer at "
        f"tmp_path.", pytrace=False)


# ── THE REAL-ROOTS AUDIT GUARD (``tests/real_roots_guard.py``) ──
#
# The install guard above patches Python names; the audit hook sees every
# write the interpreter makes, including through names bound before the
# patch and C writers.  It protects the X-Plane install and the World /
# Convert state of each real data folder (2026-11-11: ``world_pack.log`` of
# the real data folder held 21 pytest lines).

#: The data folder's app state the World pack and Convert write.
_APP_STATE_DIRS = ("logs", "World_staging", "Imagery_on_demand")


def _real_roots() -> list:
    """The X-Plane install (``xplane_root()``, and the Custom Scenery the
    checkout's REAL global cfg names, read past the per-test redirect) and
    :data:`_APP_STATE_DIRS` of every real data folder: the packaged app's
    default, its remembered choice, an ambient ``ORTHO4XP_DATA_ROOT`` and
    the checkout itself (a lane worktree mounts the real one there)."""
    roots = [xplane_root()]
    try:
        import O4_Settings_Model as SM
        scenery = SM._parse_cfg(SM._default_global_cfg()).get(
            "custom_scenery_dir", "")
    except Exception:                                   # pragma: no cover
        scenery = ""
    if scenery:
        roots.append(scenery)
    import O4_File_Names as FNAMES
    data_roots = {FNAMES.default_data_root(), FNAMES.read_data_root_pointer(),
                  _AMBIENT_DATA_ROOT, os.path.abspath(".")}
    for root in sorted(r for r in data_roots if r):
        roots.extend(os.path.join(root, sub) for sub in _APP_STATE_DIRS)
    return roots


@pytest.fixture(autouse=True, scope="session")
def _real_roots_audit_guard_armed(tmp_path_factory):
    """Arm the audit hook once per process, before any test runs."""
    from tests import real_roots_guard as GUARD
    GUARD.arm(_real_roots(), [str(tmp_path_factory.getbasetemp())])
    yield GUARD


@pytest.fixture(autouse=True)
def _no_test_writes_a_real_root(_real_roots_audit_guard_armed, request):
    """A write the audit guard refused fails ITS test, even when the code
    under test caught the refusal and carried on."""
    guard = _real_roots_audit_guard_armed
    del guard.blocked[:]
    yield
    if not guard.blocked:
        return
    for phase in ("setup", "call"):
        report = getattr(request.node, "_o4_report_" + phase, None)
        if report is not None and report.failed:
            return
    count = len(guard.blocked)
    lines = "\n".join(f"  - BLOCKED {b['via']} '{b['path']}'"
                      for b in guard.blocked)
    del guard.blocked[:]
    pytest.fail(f"the real-roots audit guard blocked {count} "
                f"write(s) and the test carried on:\n{lines}\nPoint the "
                f"writer at tmp_path.", pytrace=False)


@pytest.fixture(autouse=True)
def _data_root_app_state_is_a_tmp_folder(tmp_path_factory):
    """``FNAMES.data_path`` of :data:`_APP_STATE_DIRS` resolves under this
    run's tmp tree (#1881 for ``storage.log``; 2026-11-11 for
    ``world_pack.log``, which held 21 pytest lines, and the on-demand index
    and storage records the Qt window writes at its start): what a test
    that left the data root at the checkout -- a lane worktree's mount of
    the real data folder -- writes there lands in scratch.  A test that
    points the data root at its own tmp folder keeps it.

    Installed WITHOUT an undo, and again after a module reload: a window's
    worker thread that outlives its test still writes into scratch (the
    real-roots guard caught 22 such writes, each failing whichever test
    was running then)."""
    import O4_File_Names as FNAMES
    if not getattr(FNAMES.data_path, "_o4_app_state_scratch", False):
        real = FNAMES.data_path
        base = os.path.realpath(str(tmp_path_factory.getbasetemp()))

        def data_path(relative_path):
            path = real(relative_path)
            head = str(relative_path).replace("\\", "/").split("/", 1)[0]
            if head in _APP_STATE_DIRS and not os.path.realpath(
                    path).startswith(base + os.sep):
                return os.path.join(base, "data-root-scratch", relative_path)
            return path

        data_path._o4_app_state_scratch = True
        FNAMES.data_path = data_path
    yield


# ── THE Qt FILES ARE NOT xdist-SAFE: AN ACCIDENTAL PARALLEL RUN REFUSES ──
#
# ``tests/test_qt_*.py`` build real widgets and pump real event loops
# against wall-clock deadlines.  Mixed into a PARALLEL run they go wrong
# two ways, neither of which names itself:
#
#   * they HANG.  A worker stuck in an event loop leaves the controller
#     waiting, and ``--timeout`` cannot fire from a dead worker: the job
#     eats its whole budget and a cancelled CI job keeps NO LOGS AT ALL
#     (the two rounds that cost are recorded in ci.yml's "Qt app
#     (offscreen)" step, which is why that step is ``-n0``).
#   * they go red by NEIGHBOUR LOAD.  Measured 2026-09-22 on
#     ubuntu-24.04 offscreen: ``-n4 tests/test_qt_*.py
#     tests/test_harness.py tests/test_engine*.py`` fails
#     ``TestStartupCallsAreOwnedByTheWindow::
#     test_a_closed_window_never_runs_them``, which passes ``-n0`` — its
#     ``_pump()`` deadline slips under three neighbouring workers.
#
# CI already splits them (``-n0 -v tests/test_qt_*.py`` in its own step).
# What was missing is what happens when someone does NOT split: a bare
# ``pytest`` picks up ``-n auto`` from pytest.ini and the Qt files come
# along.  This guard turns that into a loud refusal.
#
# WHY A FAILING ITEM AND NOT ``pytest.UsageError``: measured here on
# xdist 3.8.0 / pytest 9.1.1 — a ``UsageError`` raised from a WORKER's
# collection hook reaches the controller as
# ``dsession.py: assert not crashitem``, an INTERNALERROR whose traceback
# never contains the message.  Nonzero, fast, and unreadable.  A failing
# ITEM is xdist's own channel: the message arrives intact through the
# worker's report.  (The controller never runs this hook at all — under
# xdist collection happens on the workers — so the controller branch of
# :func:`_xdist_role` is a belt-and-braces check, not the live path.)
_QT_TEST_FILE_PREFIX = "test_qt_"

_QT_XDIST_REFUSAL = (
    "REFUSED: {count} Qt test file(s) were collected into a PARALLEL run "
    "({listed}), where they hang the controller or go red by neighbour "
    "load.  This item carries the refusal; its siblings are skipped.  "
    "Split the run the way CI does:\n"
    "    pytest -n0 tests/test_qt_*.py\n"
    "    pytest --ignore-glob='tests/test_qt_*.py' tests\n"
    "To measure the hang itself instead, re-run with O4_ALLOW_QT_XDIST=1."
)

_QT_XDIST_SKIP = ("a sibling Qt item carries the parallel-run refusal; "
                  "run the Qt files with -n0")


def _item_filename(item) -> str:
    """The basename of the file this item was collected from."""
    path = getattr(item, "path", None)
    if path is not None:
        return path.name
    return os.path.basename(str(getattr(item, "fspath", "")))


def _is_qt_item(item) -> bool:
    """Was this item collected from a ``test_qt_*.py`` file?"""
    return _item_filename(item).startswith(_QT_TEST_FILE_PREFIX)


def _xdist_role(config) -> Optional[str]:
    """``None`` when this process runs tests serially; else its xdist role.

    A worker carries ``workerinput`` (xdist sets it on the worker's own
    config).  A controller carries a resolved ``numprocesses`` > 0 —
    ``-n0`` leaves it 0, and ``-n auto`` is an int by collection time.
    """
    if hasattr(config, "workerinput"):
        return os.environ.get("PYTEST_XDIST_WORKER", "an xdist worker")
    try:
        procs = int(getattr(config.option, "numprocesses", 0) or 0)
    except (TypeError, ValueError):   # "auto"/"logical" not yet resolved
        return "the xdist controller"
    return "the xdist controller" if procs > 0 else None


def _refuse_qt_under_xdist(config, items) -> None:
    """Arm the refusal on the Qt items of a parallel run.  See the note above.

    The first Qt item in collection order (deterministic, so every worker
    marks the same one) gets the ``qt_xdist_refusal`` marker that
    :func:`pytest_runtest_setup` turns into a failure; the rest
    are skipped, so one readable failure stands in for 300 identical ones.
    """
    if os.environ.get("O4_ALLOW_QT_XDIST", "0") == "1":
        return                          # the explicit, recorded override
    if _xdist_role(config) is None:
        return
    qt_items = [item for item in items if _is_qt_item(item)]
    if not qt_items:
        return
    files = sorted({_item_filename(item) for item in qt_items})
    listed = ", ".join(files[:4])
    if len(files) > 4:
        listed += f", +{len(files) - 4} more"
    qt_items[0].add_marker(pytest.mark.qt_xdist_refusal(
        _QT_XDIST_REFUSAL.format(count=len(files), listed=listed)))
    for item in qt_items[1:]:
        item.add_marker(pytest.mark.skip(reason=_QT_XDIST_SKIP))


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Fail the item :func:`_refuse_qt_under_xdist` armed, before it runs.

    A HOOK and not an autouse fixture: ``tryfirst`` setup runs before ANY
    fixture, including the module-scoped ``qapp`` ones that would
    out-rank a function-scoped guard.  Nothing Qt is constructed.
    """
    marker = item.get_closest_marker("qt_xdist_refusal")
    if marker is not None:
        pytest.fail(marker.args[0], pytrace=False)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """Qt-under-xdist refusal + per-airport grouping + ship-mode skip.

    MUST run before xdist's own ``pytest_collection_modifyitems`` (remote.py),
    which converts the ``xdist_group`` marker into the ``@group`` nodeid suffix
    the loadgroup scheduler keys on.  Without ``tryfirst`` our hook runs AFTER
    xdist's, so the marker isn't present when xdist reads it → no grouping → each
    airport rebuilds on every worker (CYXY/SPJC/SPLP were each built ~14×/run).

    Under ``--dist loadgroup`` (set in ``pytest.ini``), tests sharing an
    ``xdist_group`` run on the SAME worker.  Assigning every airport-
    parametrised test the group ``<icao>`` makes all of an airport's
    tests land on one worker, so the shared :func:`cached_airport_layout`
    builds each airport exactly once per run (instead of once per worker
    that happened to pick up one of its tests).
    """
    _refuse_qt_under_xdist(config, items)

    for item in items:
        icao = item.callspec.params.get("icao") if hasattr(
            item, "callspec") else None
        if isinstance(icao, str) and icao:
            item.add_marker(pytest.mark.xdist_group(icao))

    if os.environ.get("O4_SHIP_MODE", "0") == "1":
        skip_marker = pytest.mark.skip(
            reason="O4_SHIP_MODE=1 (tests disabled for shipping)")
        for item in items:
            item.add_marker(skip_marker)

    _keep_ci_shard(config, items)


#: ``k/N`` (1-based): run only shard ``k`` of ``N`` of what was collected
#: (CI's engine suite outgrew one 50-minute step on Linux and Windows,
#: run 45270210136).  Unset: everything, as before.
SHARD_ENV = "O4_TEST_SHARD"


def _shard_of(value: str) -> "tuple[int, int] | None":
    """``(k, N)`` from ``"k/N"`` with ``1 <= k <= N``; None when unset.
    A malformed value is a usage error, never a silent full or empty run."""
    if not value.strip():
        return None
    try:
        k, n = (int(part) for part in value.split("/"))
    except ValueError:
        raise pytest.UsageError(f"{SHARD_ENV}={value!r}: expected k/N") from None
    if not 1 <= k <= n:
        raise pytest.UsageError(f"{SHARD_ENV}={value!r}: expected 1 <= k <= N")
    return k, n


def _keep_ci_shard(config, items) -> None:
    """Deselect every item outside :data:`SHARD_ENV`'s shard.

    The N shards are disjoint and their union is the collection, on any
    one platform: each process derives the same split from the same
    collection order.  An ``xdist_group`` (an airport's shared build) is
    one unit and stays whole; the groups are dealt round-robin among
    themselves and the ungrouped items among themselves, so the heavy
    airports and each file's tests spread evenly over the shards."""
    # Read once and taken out of the environment: the pytest runs a test
    # spawns (test_xdist_qt_guard) must collect their own whole target,
    # not this shard of it.  Under xdist this is each worker's own copy.
    shard = _shard_of(os.environ.pop(SHARD_ENV, ""))
    if shard is None:
        return
    k, n = shard
    groups: dict = {}
    singles = 0
    kept, dropped = [], []
    for item in items:
        marker = item.get_closest_marker("xdist_group")
        if marker is not None:
            name = marker.args[0] if marker.args else marker.kwargs.get("name")
            index = groups.setdefault(name, len(groups))
        else:
            index = singles
            singles += 1
        (kept if index % n == k - 1 else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept


@pytest.fixture()
def timing_runs():
    """How many repeats a ``@pytest.mark.timing`` twin medians over.

    ``O4_TIMING_RUNS`` (default 3).  Mirrors ``check_build_time.py --runs N``:
    a budget is compared against the MEDIAN of N fresh runs, never one
    (CLAUDE.md "Traps still on you": single-run wall times swing +/-25 %)."""
    return max(1, int(os.environ.get("O4_TIMING_RUNS", "3")))


def median_wall(run, runs):
    """Median wall time over ``runs`` calls of ``run()`` (each returns seconds)."""
    import statistics
    return statistics.median(run() for _ in range(runs))


@pytest.fixture(autouse=True)
def _no_background_storage_scan(monkeypatch, tmp_path_factory):
    """#2029: the engine session's background storage scan (it walks the
    whole data folder, the shared corpus through its links) never starts
    by itself in a test; a test of it drives ``storage_shared._work``."""
    try:
        from o4_engine import storage_shared as SHARED
    except Exception:                                   # pragma: no cover
        yield
        return
    monkeypatch.setattr(SHARED, "refresh", lambda *args, **kwargs: False)
    # #2161: nor is a test's scan kept for the next run of the app
    monkeypatch.setattr(SHARED, "_kept_path", lambda: os.path.join(
        str(tmp_path_factory.getbasetemp()), "no-kept-scan", str(os.getpid())))
    yield


@pytest.fixture(autouse=True)
def _inset_fetch_retries_are_off(monkeypatch):
    """No test waits out the inset fetch's transient retries
    (``elevation_access.fetch_retry``, #2098: 1, 3 then 5 minutes): a fake
    strategy that raises is given up at once, as before the retry; the
    retry's own twins set the delays they test."""
    from elevation_access import fetch_retry as FETCH_RETRY
    from elevation_access.strategies import wcs as WCS
    monkeypatch.setattr(FETCH_RETRY, "RETRY_DELAYS_S", ())
    monkeypatch.setattr(WCS, "WCS_BAND_RETRY_DELAYS_S", ())
    yield
