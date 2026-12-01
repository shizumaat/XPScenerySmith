"""Twin for the wall-face layer (#2356): ``tools/harness/drawn_walls.py`` and
the ``wall_face_step`` family.  A synthetic cut 10 m wide and 4 m deep
between two walls 0.35 m thick, the ground's drop placed inside the wall or
in front of its face."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "tools" / "harness"), str(HERE.parent / "tools")]

import drawn_site as ds  # noqa: E402
import drawn_walls as DW  # noqa: E402
from check_grade_lib.families import wall_face_step as WF  # noqa: E402
from check_grade_lib.rows import Way  # noqa: E402

LAT, LON, HALF, DEEP, THICK, LONG = 47.0, 8.0, 5.0, 4.0, 0.35, 30.0


def _sheet(profile, n0=-LONG, n1=LONG):
    """Triangles of a (e, z) profile swept north."""
    out = []
    for (ea, za), (eb, zb) in zip(profile, profile[1:], strict=False):
        a, b, c, d = (ea, n0, za), (eb, n0, zb), (eb, n1, zb), (ea, n1, za)
        out += [(a, b, c), (a, c, d)]
    return np.array(out, float)


def _ground(low, high):
    """The drop's foot ``low`` and head ``high`` metres outside the face."""
    return _sheet([(-40, DEEP), (-HALF - high, DEEP), (-HALF - low, 0.0),
                   (HALF + low, 0.0), (HALF + high, DEEP), (40, DEEP)])


def _walls(foot=-0.5, rail=False):
    parts = [_sheet([(s * HALF, foot), (s * HALF, DEEP), (s * (HALF + THICK), DEEP)])
             for s in (-1, 1)]
    if rail:
        parts += [_sheet([(s * (HALF + x), DEEP - 0.3), (s * (HALF + x + 1e-4), DEEP + 1.5)])
                  for s in (-1, 1) for x in (0.12, 0.22)]
    return np.concatenate(parts)


def _rows(ground, solids):
    frame = ds.Frame(LAT, LON)
    ring = [(-HALF, -20.0), (HALF, -20.0), (HALF, 20.0), (-HALF, 20.0), (-HALF, -20.0)]
    rim = [tuple(map(float, frame.leave(e, n))) for e, n in ring]
    return DW.site_rows([rim], frame, 60.0, ground, solids)


@pytest.mark.parametrize("rail", [False, True])
def test_the_drop_in_front_of_the_face_fails_and_is_measured(rail):
    rows = _rows(_ground(-1.0, 0.0), _walls(rail=rail))
    assert len(rows) == 25
    for r in rows:
        assert r["verdict"] == "FAIL"
        assert r["hidden_cm"] == pytest.approx(398, abs=2)
        assert r["reach_m"] == pytest.approx(0.99, abs=0.02)
        assert r["thick_m"] == pytest.approx(THICK, abs=0.01)
        assert r["outside_cm"] == pytest.approx(0, abs=0.1)


def test_the_drop_inside_the_wall_passes():
    rows = _rows(_ground(0.03, THICK), _walls())
    assert rows and all(r["verdict"] == "PASS" for r in rows), rows[0]


def test_a_floor_that_falls_across_hides_no_face():
    """A 2 % crossfall; a bank in front of the face stays one (CYYZ #2237)."""
    def ground(foot, rise):
        return _sheet([(-40, DEEP), (-HALF - THICK, DEEP), (-HALF - 0.03, -0.2),
                       (HALF - foot, 0.0), (HALF + 0.03, rise), (HALF + THICK, DEEP), (40, DEEP)])
    assert all(r["verdict"] == "PASS" for r in _rows(ground(0.0, 0.0), _walls()))
    east = [r for r in _rows(ground(1.5, 0.5), _walls()) if r["lon"] > LON]
    assert east and all(r["verdict"] == "FAIL" for r in east)


def test_a_rise_that_starts_outside_the_wall_is_not_flush():
    rows = _rows(_ground(0.03, THICK + 0.4), _walls())
    assert rows and all(r["fails"] == [f"outside ground {r['outside_cm']:+.0f} cm at the wall"]
                        for r in rows)


def test_a_cut_without_a_wall_face_reports_nothing():
    assert _rows(_ground(-1.0, 1.0), np.zeros((0, 3, 3))) == []
    # a building beside the cut: its foot never reaches the floor
    assert _rows(_ground(-1.0, 1.0), _walls(foot=DEEP - 0.5)) == []
    assert DW.wall_layer([("s", LAT, LON, 50.0)], [], np.zeros((0, 3, 3)), [], None, None) is None


def test_moved_compares_with_a_control_that_read_the_layer():
    site = {"site": "s", "verdict": "FAIL", "failed": 3, "hidden_max_cm": 50.0, "reach_max_m": 0.5}
    layer = {"sites": [site]}
    assert DW.moved(layer, None, 0.05) == [] == DW.moved(layer, layer, 0.05)
    assert DW.moved(layer, {"sites": [dict(site, hidden_max_cm=40.0)]}, 0.05)


# -- the law family ----------------------------------------------------------

def _line(e):
    f = ds.Frame(LAT, LON)
    return [tuple(map(float, f.leave(e, n))) for n in (-12.0, 12.0)]


def _family(low, high):
    f = ds.Frame(LAT, LON)
    nodes = dict(zip("abcd", _line(HALF + low) + _line(HALF + high), strict=True))
    ways = [Way("1", "tunnel_trench", "", "", ["a", "b"], [0, 0], {})]
    rims = [Way("2", "", "", "", ["c", "d"], [4, 4], {})]
    recs = [{"ref": "basin:0", "face": _line(HALF), "behind": "right",
             "high": _line(HALF + THICK)}]
    return WF.check_wall_face_step(recs, nodes, ways, rims,
                                   lambda la, lo: tuple(map(float, f.enter(la, lo))))


def test_wall_face_step_reads_the_rings_against_the_true_lines():
    assert _family(0.035, THICK) == []
    assert {r.reading for r in _family(-1.0, THICK)} == {"low basin:0"}
    assert {r.reading for r in _family(0.2, THICK)} == {"low basin:0"}
    assert {r.reading for r in _family(0.035, THICK - 0.2)} == {"high basin:0"}


def test_without_wall_lines_the_family_is_not_measured_and_counts_nothing():
    assert WF.check_wall_face_step(None, {}, [], [], None) == []
    assert "NOT MEASURED" in WF.not_measured(None, [object()])
    assert WF.not_measured([], [object()]) is None and WF.not_measured(None, []) is None
