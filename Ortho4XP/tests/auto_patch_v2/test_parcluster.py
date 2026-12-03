"""THE POOLED CLUSTER PROFILES' twin (``airport/cluster_profile.py``, issue
#362; owner RULINGS 2026-10-04x (4)): ``plan_clusters`` with a work pool is
``plan_clusters`` without one — the same clusters, in the same order, with
the same composed base profiles — at 1, 2 and N workers, whatever order the
workers finish in, and when the pool dies under it.

The plan is the base-profile twins' own T3-shaped unit
(``test_base_profile_compose``) beside a unit whose ground plane SURVIVES
the composition and a unit written without origins, so the three answers a
job can give (a FEET record, a plane, the vertical-only upper bound) all
cross the pipe.  Hermetic: ``tmp_path`` fixtures, no corpus, no pack.
"""
from __future__ import annotations

import dataclasses as dc
import os

import pytest

from auto_patch_v2.airport import cluster_profile as CP
from auto_patch_v2.airport import placement_family as PF
from auto_patch_v2.airport import pool as P
from auto_patch_v2.model import rebake as RB

from test_base_profile import _slab
from test_base_profile_compose import (HEADING, PROFILE_LAW, _ll, _member,
                                       _origin, _part, _profile, _t3_unit)


def _ground_unit(tmp_path, uid: str, slabs: int) -> RB.Unit:
    """``slabs`` ground slabs side by side, each standing on its own feet:
    a base plane that the composed roof test and the grounded test keep."""
    prof = _profile(tmp_path, f"{uid}.obj".replace(":", "_"),
                    [_slab(0.0, 0.0, 40.0, 30.0, 0.0, base=-0.2)])
    members = []
    for i in range(slabs):
        org = _origin(1000.0 + i * 45.0, 500.0)
        feet = [(*_ll(org, HEADING, x, z), 0.0)
                for x in (0.0, 40.0) for z in (0.0, 30.0)]
        members.append(_member(f"{uid}slab{i}".replace(":", "_"), prof, org, HEADING,
                               parts=[_part(1000 + i, *_ll(org, HEADING, 20.0, 15.0),
                                            0.0, feet=feet)]))
    return RB.Unit(id=uid, anchor=_origin(0.0, 0.0), agl_m=0.0,
                   members=tuple(members))


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("parcluster")
    bare = _t3_unit(tmp, halls=2, placed=False)
    # its own part ids: a plan's pids are unique (the view keys on them)
    bare = dc.replace(bare, id="unit:7", members=tuple(
        dc.replace(m, parts=tuple(dc.replace(p, pid=p.pid + 5000) for p in m.parts))
        for m in bare.members))
    units = (_t3_unit(tmp, halls=3), _ground_unit(tmp, "unit:5", 3), bare)
    # stage 4: the footprint view's groups -- each T3 complex one group,
    # each ground slab its own (5 m apart)
    groups = [(p.pid, 10 * ui + (mi if u.id == "unit:5" else 0))
              for ui, u in enumerate(units) for mi, m in enumerate(u.members)
              for p in m.parts]
    return RB.RebakePlan(icao="TEST", pack_name="p", pack_root="/pack",
                         units=units, skipped=(), counts={},
                         footprint_groups=tuple(sorted(groups)))


def _clusters(plan, pool=None, counts=None):
    return PF.plan_clusters(plan, 0.5, profile_law=PROFILE_LAW, pool=pool,
                            counts=counts)


@pytest.fixture(scope="module")
def serial(plan):
    return _clusters(plan)


def test_the_plan_gives_every_kind_of_answer(serial):
    hows = {c.composition for c in serial}
    assert {"composed", "vertical_only"} <= hows, hows
    assert any(c.base_profile.get("planes") for c in serial)
    assert any(c.base_profile and not c.base_profile.get("planes") for c in serial)
    assert sum(1 for c in serial if c.composition) >= 4


@pytest.mark.parametrize("n", [1, 2, max(2, os.cpu_count() or 2)])
def test_pooled_clusters_equal_serial(plan, serial, n):
    c0: dict = {}
    _clusters(plan, counts=c0)
    c1: dict = {}
    with P.WorkPool(workers=n, out=lambda s: None) as pool:
        got = _clusters(plan, pool=pool, counts=c1)
        answered = pool.tasks_done
    assert repr(got) == repr(serial) and got == serial
    assert c1 == c0
    # one task per BATCH of distinct compositions (issue #2176)
    composed = sum(1 for c in serial if c.composition)
    assert answered == (0 if n == 1 else -(-composed // CP.BATCH))


def _jobs(plan):
    out = []
    for u in plan.units:
        for mi in range(len(u.members)):
            job = CP.profile_job(u, [mi, (mi + 1) % len(u.members)], PROFILE_LAW)
            if job is not None:
                out.append(job)
    return out


def test_answers_come_back_in_job_order(plan):
    jobs = _jobs(plan)
    assert len(jobs) >= 6
    want = [CP.compose_job(j) for j in jobs]
    assert CP.compose_jobs(jobs) == want
    with P.WorkPool(workers=3, out=lambda s: None) as pool:
        # heaviest-first submission is not input order, forwards or back
        assert repr(CP.compose_jobs(jobs, pool)) == repr(want)
        assert repr(CP.compose_jobs(jobs[::-1], pool)) == repr(want[::-1])


def test_a_repeated_job_gets_its_own_copy_equal_to_a_deepcopy(plan):
    """#1706: the repeat's copy is a pickle round trip — the same value as
    ``copy.deepcopy`` (repr: floats bit for bit) and never the first
    asker's object, down to its mutable members."""
    import copy
    job = next(j for j in _jobs(plan) if CP.compose_job(j)[0].get("planes"))
    a, b = CP.compose_jobs([job, job])
    assert repr(b) == repr(copy.deepcopy(a)) and b == a
    assert b is not a and b[0] is not a[0]
    assert b[0]["planes"] is not a[0]["planes"]
    assert b[0]["planes"][0] is not a[0]["planes"][0]


def test_the_job_is_the_one_spelling(plan):
    u = plan.units[1]
    assert CP.cluster_base_profile(u, (0, 1), PROFILE_LAW) == \
        CP.compose_job(CP.profile_job(u, (0, 1), PROFILE_LAW))
    cols = [i for i, m in enumerate(plan.units[0].members)
            if not m.base_profile.get("planes")]
    assert CP.profile_job(plan.units[0], cols, PROFILE_LAW) is None
    assert CP.cluster_base_profile(plan.units[0], cols, PROFILE_LAW) == ({}, "")
    assert PF.cluster_base_profile is CP.cluster_base_profile


def _die_setup():
    os._exit(3)


def test_a_pool_that_dies_leaves_the_serial_clusters(plan, serial):
    said = []
    with P.WorkPool(_die_setup, workers=2, out=said.append) as pool:
        got = _clusters(plan, pool=pool)
        assert pool.fell_back and not pool.parallel
    assert repr(got) == repr(serial)
    assert any("FELL BACK" in s for s in said)


# ── the connector topology's sweep and the spanning sheets (step 2) ──────
#
# Both are a READING replayed into a verdict: the pooled reading must give
# the serial lists in the serial ORDER (the DFS walks the adjacency lists;
# the sheet chain is deleted, stage 3).

from auto_patch_v2.airport import footprint_connector as FC   # noqa: E402
from auto_patch_v2.airport import footprint_unit as FU        # noqa: E402

from test_v2connector import _blk, _lat, _shim                # noqa: E402
from test_v2padcluster import TOUCH                           # noqa: E402

W = 0.0004          # one block's width in degrees of longitude


def _lattice():
    """63 abutting blocks on a 9 x 7 lattice with every third one missing
    a neighbour, handed over in a scrambled order."""
    cells = [(r, c) for r in range(9) for c in range(7) if (r * 7 + c) % 11 != 5]
    cells = cells[::3] + cells[1::3] + cells[2::3]
    return [_shim(i, [_blk(_lat(40 * r), _lat(40 * r + 40),
                           -3.0 + c * W, -3.0 + (c + 1) * W)])
            for i, (r, c) in enumerate(cells)]


@pytest.mark.parametrize("n", [2, max(2, os.cpu_count() or 2)])
def test_the_pooled_contact_sweep_is_the_serial_graph(monkeypatch, n):
    shims = _lattice()
    cl = list(range(len(shims)))
    want = FC.contact_graph(cl, shims, 0.5)
    assert sum(len(v) for v in want.values()) > 150
    topo = FC.cluster_topology(cl, shims, 0.5)
    monkeypatch.setattr(FC, "POOL_MIN_BODIES", 1)
    with P.WorkPool(workers=n, out=lambda s: None) as pool:
        got = FC.contact_graph(cl, shims, 0.5, pool)
        assert pool.tasks_done > 0
        t2 = FC.cluster_topology(cl, shims, 0.5, pool)
    assert got == want and list(got) == list(want)
    for f in ("nodes", "adj", "order", "tin", "tout", "sep", "tree", "spans"):
        assert getattr(t2, f) == getattr(topo, f), f


def test_any_split_of_the_sweep_is_the_sweep():
    shims = _lattice()
    hull = [s.box for s in shims]
    order = sorted(range(len(shims)), key=lambda i: hull[i][0])
    data = ([hull[i] for i in order], [list(shims[i].part_boxes) for i in order],
            [[] for _ in order])
    whole = FC._sweep(data, 0.5, 0, len(order))
    for step in (1, 7, 20):
        parts = [FC._sweep(data, 0.5, a, min(a + step, len(order)))
                 for a in range(0, len(order), step)]
        assert [v for p in parts for v in p] == whole


def test_the_plan_reads_the_same_units_connectors_and_clusters_through_a_pool(plan, monkeypatch):
    kw = dict(chain_min_height_m=2.5)
    c0: dict = {}
    want = (FU.plan_units_and_connectors(plan, TOUCH, 10.0, c0, **kw),
            PF.plan_clusters(plan, TOUCH, **kw))
    monkeypatch.setattr(FC, "POOL_MIN_BODIES", 1)
    c1: dict = {}
    with P.WorkPool(workers=2, out=lambda s: None) as pool:
        got = (FU.plan_units_and_connectors(plan, TOUCH, 10.0, c1, pool=pool, **kw),
               PF.plan_clusters(plan, TOUCH, pool=pool, **kw))
    # the pooled composition itself is ``test_pooled_clusters_equal_serial``'s
    assert repr(got) == repr(want) and c1 == c0


def test_a_dead_pool_leaves_the_serial_sweep(monkeypatch):
    shims = _lattice()
    cl = list(range(len(shims)))
    want_g = FC.contact_graph(cl, shims, 0.5)
    monkeypatch.setattr(FC, "POOL_MIN_BODIES", 1)
    for _ in range(2):
        with P.WorkPool(_die_setup, workers=2, out=lambda s: None) as pool:
            assert FC.contact_graph(cl, shims, 0.5, pool) == want_g
            assert pool.fell_back


def _read_shared(_state, spec):
    return P.shared_object(spec)["answer"]


def test_an_object_is_shared_once_and_replaced_by_the_next():
    with P.WorkPool(workers=2, out=lambda s: None) as pool:
        for answer in (list(range(1000)), "second"):
            with P.share_object({"answer": answer}) as sh:
                assert pool.try_map(_read_shared, [sh.spec] * 6) == [answer] * 6


def test_an_identical_job_is_composed_once_and_answered_separately(plan, monkeypatch):
    jobs = _jobs(plan)
    twice = jobs + [jobs[0], jobs[2], jobs[0]]
    want = [CP.compose_job(j) for j in twice]
    calls = []
    real = CP.compose_job
    monkeypatch.setattr(CP, "compose_job", lambda j, *a: calls.append(1) or real(j, *a))
    got = CP.compose_jobs(twice)
    assert repr(got) == repr(want) and len(calls) <= len(jobs)
    assert got[0][0] is not got[len(jobs)][0] is not got[-1][0]     # no shared record
    # the same members with DIFFERENT feet are a different job
    rows, lower, placed, law = next(j for j in jobs if j[1] is not None)
    other = (rows, lower + 1.0, placed, law)
    calls.clear()
    CP.compose_jobs([(rows, lower, placed, law), other, (rows, lower.copy(), placed, law)])
    assert len(calls) == 2


def test_a_shared_profile_is_read_once_a_batch_with_the_same_answers(plan, monkeypatch):
    """Issue #2176: jobs naming ONE published profile dict read it once per
    batch (``cluster_profile._read``) -- and every answer is the one a
    fresh read gives, serial and pooled alike."""
    jobs = [j for j in _jobs(plan) if j[0]]
    # the same member profile again, placed 7 m east: one dict, two jobs
    rows, lower, placed, law = jobs[0]
    moved = [(d, (o[0] + 7.0, o[1], o[2]), h) for d, o, h in rows]
    jobs = jobs + [(moved, None if lower is None else lower + [7.0, 0.0, 0.0], placed, law)]
    want = [CP.compose_job(j) for j in jobs]
    calls = []
    real = CP._og.profile_from_json
    monkeypatch.setattr(CP._og, "profile_from_json", lambda d: calls.append(id(d)) or real(d))
    assert CP.compose_jobs(jobs) == want
    assert calls and len(calls) == len(set(calls))    # each dict read once
    with P.WorkPool(workers=2, out=lambda s: None) as pool:
        assert repr(CP.compose_jobs(jobs, pool)) == repr(want)
