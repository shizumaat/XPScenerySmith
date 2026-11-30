"""No ``MallocStackLogging*`` variable reaches an engine child (owner
2026-11-17: one stderr line per worker).  The Swift half is
``Tests/SceneryKitTests/ProcessEnvironmentTests.swift``."""
import os
import subprocess
import sys

import O4_Process_Environment as PE
import pytest

ENGINE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_strip_removes_every_malloc_stack_logging_variable_and_nothing_else():
    env = {"MallocStackLogging": "0", "MallocStackLoggingNoCompact": "1",
           "MallocStackLoggingDirectory": "/tmp",
           "__XPC_MallocStackLogging": "1",
           "MallocNanoZone": "0", "PATH": "/usr/bin"}
    removed = PE.strip_malloc_stack_logging(env)
    assert removed == ["MallocStackLogging", "MallocStackLoggingDirectory",
                       "MallocStackLoggingNoCompact",
                       "__XPC_MallocStackLogging"]
    assert env == {"MallocNanoZone": "0", "PATH": "/usr/bin"}


def test_strip_of_a_clean_environment_removes_nothing():
    env = {"PATH": "/usr/bin"}
    assert PE.strip_malloc_stack_logging(env) == []
    assert env == {"PATH": "/usr/bin"}


def test_default_is_os_environ(monkeypatch):
    monkeypatch.setenv("MallocStackLogging", "0")
    removed = PE.strip_malloc_stack_logging()
    assert [n.upper() for n in removed] == ["MALLOCSTACKLOGGING"]  # Windows upper-cases keys
    assert "MallocStackLogging" not in os.environ


def _module_level_lines(name, needle):
    with open(os.path.join(ENGINE_ROOT, name), encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return [i for i, ln in enumerate(lines) if ln.startswith(needle)]


def test_both_entries_strip_before_the_spawn_bootstrap():
    """Both frozen entries (engine and Qt window) strip at module level,
    before ``multiprocessing.freeze_support()`` and every later spawn."""
    for name in ("Ortho4XP.py", "Ortho4XP_Qt.py"):
        strip = _module_level_lines(
            name, "O4_Process_Environment.strip_malloc_stack_logging()")
        assert len(strip) == 1, name
        with open(os.path.join(ENGINE_ROOT, name), encoding="utf-8") as h:
            text = h.read().splitlines()
        support = [i for i, ln in enumerate(text)
                   if "multiprocessing.freeze_support()" in ln
                   and not ln.lstrip().startswith("#")]
        assert support and strip[0] < min(support), name


def test_a_child_of_the_stripped_process_sees_no_variable():
    """End to end: the variable set in the parent never reaches a child
    started after the strip."""
    code = ("import os, subprocess, sys; sys.path.insert(0, 'src');"
            "import O4_Process_Environment as P; P.strip_malloc_stack_logging();"
            "print(subprocess.run([sys.executable, '-c',"
            "'import os; print(sorted(k for k in os.environ if \"MallocStack\" in k))'],"
            "capture_output=True, text=True).stdout.strip())")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(PE.MALLOC_DEBUG_PREFIXES)}
    env["MallocStackLoggingDirectory"] = "/nonexistent"
    out = subprocess.run([sys.executable, "-c", code], cwd=ENGINE_ROOT, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.strip().splitlines()[-1] == "[]", out


# ── #2309: multiprocessing children start by posix_spawn on macOS ──────
def _in_a_fork_hostile_process(body):
    """Run ``body`` in a fresh interpreter where a fork kills the child, as
    PROJ's atfork handler does, and the workers come from a thread."""
    import textwrap
    code = textwrap.dedent("""
        import os, sys, threading
        sys.path.insert(0, {src!r})
        import O4_Process_Environment as P
        def main():
            import concurrent.futures as cf, ctypes, multiprocessing as mp
            hook = ctypes.CFUNCTYPE(None)(lambda: os._exit(11))
            globals()["keep"] = hook
            ctypes.CDLL(None).pthread_atfork(None, None, hook)
            {body}
            def job():
                with cf.ProcessPoolExecutor(
                        2, mp_context=mp.get_context("spawn")) as ex:
                    print(sum(ex.map(abs, range(-5, 0))), flush=True)
            t = threading.Thread(target=job); t.start(); t.join()
        if __name__ == "__main__":
            main()
        """).format(src=os.path.join(ENGINE_ROOT, "src"), body=body)
    return code


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS launcher")
def test_worker_pool_survives_a_fatal_fork_handler(tmp_path):
    script = tmp_path / "main.py"
    script.write_text(_in_a_fork_hostile_process(
        "P.spawn_workers_without_fork()"), encoding="utf-8", newline="\n")
    done = subprocess.run([sys.executable, str(script)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=120, check=False)
    assert done.stdout.split() == ["15"], done.stderr[-800:]


def test_worker_launch_is_untouched_off_macos():
    import multiprocessing.util as util
    before = util.spawnv_passfds
    assert PE.spawn_workers_without_fork("linux") is False
    assert util.spawnv_passfds is before


@pytest.mark.parametrize("name", ["Ortho4XP.py", "Ortho4XP_Qt.py"])
def test_entry_points_install_the_worker_launcher(name):
    with open(os.path.join(ENGINE_ROOT, name), encoding="utf-8") as fh:
        text = fh.read()
    assert "O4_Process_Environment.spawn_workers_without_fork()" in text
