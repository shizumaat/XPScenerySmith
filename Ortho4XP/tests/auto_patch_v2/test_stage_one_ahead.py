"""#2044: STAGE 1'S RIBBON-FREE DERIVE RUN AHEAD (``pipeline/
stage_one_ahead``) beside the main pass's shapes and constraints.

Synthetic, no corpus: ``test_roadmint100``'s airport with a tertiary road
across the runway's end strip (one ribbon: stage 1 has its own map).  The
main pass runs through ``run_prefix`` with the build's hook; the ahead arm
runs stage 1's derive in ONE spawned pool worker the moment the channels
are done.  It must equal the serial arm — the stage-1 map, rows, strips and
registries, the derive's run count and record — on a HIT, when the
finished map's decks moved (refused: derived here), and with the stage
cache on, where the worker's records serve a later serial build.

#2206 item 5: the same, started at classify's end (``start_early``) and
handed the full map's decks at its structures step and its anchors after
its channels."""
from __future__ import annotations

import dataclasses as dc
import shutil

import numpy as np
import pytest
from auto_patch_v2.airport import pool as P
from auto_patch_v2.classify import classify
from auto_patch_v2.law import Law
from auto_patch_v2.pipeline import front_cache as FC
from auto_patch_v2.pipeline import stage_one_ahead as SA
from auto_patch_v2.pipeline.prefix import Deriver, run_prefix
from auto_patch_v2.pipeline.stage_one_map import stage_one_problem
from tests.auto_patch_v2.test_backhalf_records import ICAO, _states
from tests.auto_patch_v2.test_roadmint100 import RWY_END, _way, _with
from tests.auto_patch_v2.test_solve_late_records import INPUTS, PACK

#: the clock fields a digest leaves out
_CLOCKS = ("wall_s", "wall")


def _fields(obj) -> str:
    """A digest of a dataclass's FIELDS (an unpickled ``PlanarMap`` also
    carries its ``_unpickled_defaults`` note, ``model/planar``), clocks
    left out (the channel reports' ``fit_s``)."""
    from auto_patch_v2.airport import stage_cache as STORE
    if dc.is_dataclass(obj):
        return STORE.content_digest(tuple(_fields(getattr(obj, f.name)) for f in dc.fields(obj)
                                          if f.name not in _CLOCKS))
    if isinstance(obj, dict):                 # a report: its clocks are ``*_s``
        return STORE.content_digest({k: _fields(v) for k, v in obj.items()
                                     if not (isinstance(k, str) and k.endswith("_s"))})
    return STORE.content_digest(obj)

from test_classify import _FlatDem


class _BulkFlat(_FlatDem):
    """The world's DEM, at module level: the worker unpickles it."""

    def z_many(self, xs, ys):
        return np.array([self.z(float(x), float(y)) for x, y in zip(xs, ys, strict=True)])


@pytest.fixture
def two_cores():
    """The suite pins the pool to one core (``tests/conftest.py``)."""
    P.configure(2)
    yield
    P.configure(1)


def _arm(ahead: bool, root=None, bind=None) -> dict:
    law = Law.for_airport("SYNT")
    airport = dc.replace(_with(_way(-3, RWY_END, highway="tertiary")), dem=_BulkFlat())
    cl = classify(airport, law)
    fc = FC.FrontCache(ICAO, airport, law, enabled=root is not None,
                       mod_cache_root=None if root is None else str(root))
    airport = fc.airport(airport)
    common = fc.common_inputs(None, None)
    lines: list[str] = []
    box: dict = {}

    def hook(ap, pm_ch):
        d = Deriver(ap, law, INPUTS, PACK, cache=fc, common=common)
        box.update(derive=d, ahead=SA.start(cl, d, pm_ch, out=lines.append) if ahead else None)
    pre = run_prefix(airport, cl, law, INPUTS, PACK, fc, common=common,
                     cl_digest=fc.digest(cl), after_channels=hook)
    derive, a = box["derive"], box["ahead"]
    assert derive.airport is pre.airport
    if a is None:
        s1 = stage_one_problem(cl, derive, pre.pm.registries, full=pre.pm)
    else:
        s1 = stage_one_problem(cl, a.bind(pre.pm if bind is None else bind(pre.pm)),
                               pre.pm.registries, full=pre.pm, split=a.split)
        a.close()
    return {"s1": s1, "runs": derive.runs, "last": derive.last, "lines": lines,
            "outcome": None if a is None else a.outcome, "states": _states(fc.finish()),
            "clock": None if a is None else a.clock(), "clocks": derive.clocks}


def _same(a: dict, b: dict) -> None:
    assert a["s1"] is not None and b["s1"] is not None
    for f in ("pm", "cs", "strips", "state", "report"):
        assert _fields(getattr(a["s1"], f)) == _fields(getattr(b["s1"], f)), f
    assert a["runs"] == b["runs"] == 1
    for f in ("pm", "cs", "strips", "stage", "planar_pm", "road_rep", "reports"):
        assert _fields(getattr(a["last"], f)) == _fields(getattr(b["last"], f)), f
    assert a["last"].airport.flat_site == b["last"].airport.flat_site


def _clocked(arm: dict, outcome: str, where: str, started: str) -> None:
    """#2206 step 0: the run ahead's record and the derive's one prefix
    clock (``report.json["prefix_clocks"]``)."""
    c = arm["clock"]
    assert c["outcome"] == outcome and c["started"] == started, c
    for k in ("worker_s", "ready_s", "waited_s"):     # a refused run is never taken
        assert (c[k] is not None) == (outcome == "hit"), c
    assert [(r["run"], r["where"]) for r in arm["clocks"]] == [(1, where)]
    assert "planar" in arm["clocks"][0]["wall_s"]


def test_a_hit_is_the_serial_derive(two_cores):
    ahead = _arm(True)
    assert ahead["outcome"] == "hit", ahead["lines"]
    assert any("run ahead beside the main pass" in ln for ln in ahead["lines"])
    _clocked(ahead, "hit", "worker", "after channels")
    serial = _arm(False)
    assert [(r["run"], r["where"]) for r in serial["clocks"]] == [(1, "here")]
    _same(ahead, serial)


def test_a_moved_deck_refuses_the_workers_run(two_cores):
    # the finished map's decks are not what the worker was handed: its run
    # is refused and stage 1 is derived here, as it always was
    ahead = _arm(True, bind=lambda pm: dc.replace(pm, decks=("moved",)))
    assert ahead["outcome"] == "miss", ahead["lines"]
    assert any("moved a deck" in ln for ln in ahead["lines"])
    _clocked(ahead, "miss", "here", "after channels")
    _same(ahead, _arm(False))


def test_budget_one_does_not_run_ahead():
    ahead = _arm(True)
    assert ahead["outcome"] is None
    assert any("not run ahead" in ln and "budget 1" in ln for ln in ahead["lines"])


def test_the_workers_records_serve_a_later_serial_build(two_cores, tmp_path):
    writer = _arm(True, tmp_path / "w")
    assert writer["outcome"] == "hit", writer["lines"]
    shutil.copytree(tmp_path / "w", tmp_path / "r")
    reader = _arm(False, tmp_path / "r")
    _same(writer, reader)
    s1 = {k: v for k, v in reader["states"].items() if k.endswith("@prefix1")}
    assert s1 and set(s1.values()) == {"hit"}, reader["states"]


def _early_arm(bind=None, warm: bool = False) -> dict:
    """#2206 item 5: the worker starts before the main pass's planar stage
    (#2206 step 3, ``warm``: started before classify, handed its payload
    after)."""
    from auto_patch_v2.model.stage_one import on_full_decks
    law = Law.for_airport("SYNT")
    lines: list[str] = []
    pool = SA.warm(lines.append) if warm else None
    assert (pool is not None) == warm, lines
    airport = dc.replace(_with(_way(-3, RWY_END, highway="tertiary")), dem=_BulkFlat())
    cl = classify(airport, law)
    fc = FC.FrontCache(ICAO, airport, law, enabled=False, mod_cache_root=None)
    airport = fc.airport(airport)
    common = fc.common_inputs(None, None)
    derive = Deriver(airport, law, INPUTS, PACK, cache=fc, common=common)
    a = SA.start_early(cl, derive, out=lines.append, pool=pool)
    assert pool is None or a.pool is pool
    assert a is not None, lines
    with on_full_decks(a.hand_decks):
        pre = run_prefix(airport, cl, law, INPUTS, PACK, fc, common=common,
                         cl_digest=fc.digest(cl),
                         after_channels=lambda _ap, pm_ch: a.hand_anchors(pm_ch))
    a.rebind(pre.airport)
    assert derive.airport is pre.airport
    s1 = stage_one_problem(cl, a.bind(pre.pm if bind is None else bind(pre.pm)),
                           pre.pm.registries, full=pre.pm, split=a.split)
    a.close()
    return {"s1": s1, "runs": derive.runs, "last": derive.last, "lines": lines,
            "outcome": a.outcome, "states": _states(fc.finish()),
            "clock": a.clock(), "clocks": derive.clocks}


def test_started_at_classify_end_a_hit_is_the_serial_derive(two_cores):
    ahead = _early_arm()
    assert ahead["outcome"] == "hit", ahead["lines"]
    assert any("from classify's end" in ln for ln in ahead["lines"])
    _clocked(ahead, "hit", "worker", "early")
    _same(ahead, _arm(False))


def test_a_worker_warmed_before_classify_is_handed_the_payload(two_cores):
    # #2206 step 3: the worker started (and importing the prefix) at the
    # build's start answers exactly as one started at classify's end
    ahead = _early_arm(warm=True)
    assert ahead["outcome"] == "hit", ahead["lines"]
    _clocked(ahead, "hit", "worker", "early")
    _same(ahead, _arm(False))


def test_a_warm_worker_with_nothing_handed_is_closed(two_cores):
    from auto_patch_v2.pipeline.stage_one_map import stage_one_classification
    lines: list[str] = []
    pool = SA.warm(lines.append)
    law = Law.for_airport("SYNT")
    cl = classify(_with(), law)
    assert stage_one_classification(cl) is None
    assert SA.start_early(cl, None, out=lines.append, pool=pool) is None
    assert pool._ex is None and not pool.pids()


def test_started_at_classify_end_a_moved_deck_is_derived_here(two_cores):
    ahead = _early_arm(bind=lambda pm: dc.replace(pm, decks=("moved",)))
    assert ahead["outcome"] == "miss", ahead["lines"]
    _same(ahead, _arm(False))


def test_the_lazy_full_map_waits_for_its_hand_over_and_stops_on_abort(tmp_path):
    import pickle
    lz = SA._LazyFull(str(tmp_path), stall_s=5.0)
    got: list = []
    lz.on_decks = got.append
    (tmp_path / SA._hand_name("decks")).write_bytes(pickle.dumps({"decks": ("d",), "placed": {"k": 1}}))
    assert lz.decks == ("d",) and lz.decks == ("d",)
    assert [g["placed"] for g in got] == [{"k": 1}]    # the readings once, before the decks
    (tmp_path / "abort").write_bytes(b"")
    with pytest.raises(RuntimeError, match="handed no anchors"):
        _ = lz.deck_anchors
    assert pickle.loads(pickle.dumps(lz)).on_decks is None
