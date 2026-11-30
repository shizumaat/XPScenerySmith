"""The Qt 2D patch editor (issue #46, spec patch-editor-20261015 §3.3, §4,
§6): the snap target, undo / redo of every edit operation through the
QUndoStack (the shared twin fixture's cases), save → reload through the
engine's patch commands in ``tmp_path``, the hand-made rule, and the map
gestures end to end (a drag that ends snapped is ONE step: move + merge).

Headless (offscreen Qt); no engine process, no network, no X-Plane."""

import json
import os
import sys
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import O4_File_Names as FNAMES  # noqa: E402
import O4_Qt_Map as QTMAP  # noqa: E402
from O4_Qt_Patch_Editor import PatchEditor  # noqa: E402
from O4_Qt_Patch_Geometry import scene_xy, snap_target, style_class  # noqa: E402
from O4_Qt_Patch_Model import LoadedPatch, PatchEditModel  # noqa: E402
from O4_Qt_Pack_Outlines import footprints_from_pack_objects  # noqa: E402
from O4_Qt_Patch_Panel import parse_number, source_line  # noqa: E402
from o4_engine import patch_commands as PC  # noqa: E402
from o4_engine import patch_edit as PE  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "patch_edit_ops.json")
with open(FIXTURE, encoding="utf-8") as _f:
    CASES = json.load(_f)["cases"]

TILE = "+30+031"
_AUTO = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6" generator="o4">
  <node id="-1" lat="30.1" lon="31.4"><tag k="alt_abs" v="100.125"/></node>
  <node id="-2" lat="30.1" lon="31.401"><tag k="alt_abs" v="101"/></node>
  <node id="-3" lat="30.101" lon="31.401"><tag k="alt_abs" v="102"/></node>
  <node id="-4" lat="30.101" lon="31.4"><tag k="alt_abs" v="103"/></node>
  <node id="-5" lat="30.1012" lon="31.4012"><tag k="alt_abs" v="104"/></node>
  <way id="-10"><nd ref="-1"/><nd ref="-2"/><nd ref="-3"/><nd ref="-4"/><nd ref="-1"/><tag k="aeroway" v="apron"/><tag k="role" v="apron"/></way>
  <way id="-11"><nd ref="-3"/><nd ref="-5"/><tag k="highway" v="service"/></way>
</osm>
"""


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def patches(tmp_path, monkeypatch):
    """A Patches root under tmp_path with one auto patch; staleness
    answered without an X-Plane install."""
    monkeypatch.setattr(FNAMES, "Patch_dir", str(tmp_path / "Patches"))
    monkeypatch.setattr(PC, "_staleness", lambda tile, icao, doc, source: (False, []))
    directory = FNAMES.patch_dir(30, 31)
    os.makedirs(directory)
    with open(os.path.join(directory, "ZZZZ_auto.patch.osm"), "w", encoding="utf-8", newline="\n") as f:
        f.write(_AUTO)
    return directory


# ─── the snap target (§3.3) ────────────────────────────────────────────────

def test_snap_target_nearest_within_8px_inclusive():
    cands = [(-1, 100.0, 100.0, 30.0, 31.0), (-2, 105.0, 100.0, 30.1, 31.1)]
    assert snap_target(103.0, 100.0, cands, 11) == -2          # 2 px beats 3 px
    assert snap_target(92.0, 100.0, cands, 11) == -1           # exactly 8 px: inside
    assert snap_target(91.9, 100.0, cands, 11) is None         # 8.1 px: outside
    assert snap_target(0.0, 0.0, [], 11) is None


def test_snap_target_ties_go_to_the_lowest_survivor_key_then_id():
    # equidistant: the lower (lat, lon) at the identity wins, whatever the order
    a, b = (-7, 96.0, 100.0, 30.2, 31.0), (-9, 104.0, 100.0, 30.1, 31.0)
    assert snap_target(100.0, 100.0, [a, b], 11) == -9
    assert snap_target(100.0, 100.0, [b, a], 11) == -9
    # same key at the identity: the lowest id
    c, d = (-3, 96.0, 100.0, 30.1, 31.0), (-4, 104.0, 100.0, 30.1, 31.0)
    assert snap_target(100.0, 100.0, [c, d], 11) == -4


def test_style_classes_follow_role_over_aeroway():
    assert style_class({"aeroway": "apron", "role": "graded_strip"}) == "ground"
    assert style_class({"aeroway": "taxiway", "role": "primary_parallel"}) == "taxiway"
    assert style_class({"highway": "service"}) == "road"
    assert style_class({}) == "ground"


# ─── undo / redo of every op through the QUndoStack ───────────────────────

def _loaded(doc, name="ZZZZ_auto.patch.osm", source="auto"):
    return LoadedPatch(tile=TILE, icao="ZZZZ", source=source,
                       path=os.path.join("/x", name), header={})


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_every_fixture_case_undoes_and_redoes(qapp, case):
    doc0 = PE.PatchDoc.from_wire(case["doc"]["nodes"], case["doc"]["ways"])
    model = PatchEditModel()
    model.load(_loaded(doc0), doc0)
    want = doc0
    steps = 0
    for op in case["ops"]:
        want = PE.apply_op(want, op["op"], op["args"])
        if model.perform(op["op"], lambda d, op=op: PE.apply_op(d, op["op"], op["args"])):
            steps += 1
    assert model.doc == want
    assert model.unsaved_edits == model.undo_stack.count() == steps
    while model.undo_stack.canUndo():
        model.undo_stack.undo()
    assert model.doc == doc0 and model.unsaved_edits == 0
    while model.undo_stack.canRedo():
        model.undo_stack.redo()
    assert model.doc == want


def test_move_and_merge_is_one_step_and_a_refused_edit_is_none(qapp):
    case = next(c for c in CASES if c["name"] == "move_then_merge_is_the_release_while_snapped")
    doc0 = PE.PatchDoc.from_wire(case["doc"]["nodes"], case["doc"]["ways"])
    want = doc0
    for op in case["ops"]:
        want = PE.apply_op(want, op["op"], op["args"])
    move, merge = (op["args"] for op in case["ops"])
    model = PatchEditModel()
    model.load(_loaded(doc0), doc0)
    model.set_selection(move["ids"])
    assert model.move_selection(move["ids"], move["dlat"], move["dlon"],
                                (merge["source"], merge["target"]))
    assert model.doc == want and model.undo_stack.count() == 1
    assert merge["target"] in model.selection and merge["source"] not in model.selection
    model.undo_stack.undo()
    assert model.doc == doc0
    # a refused edit (not an edge) changes nothing and says why
    model.undo_stack.redo()
    assert not model.insert_node(10**9, 10**9 + 1)
    assert model.undo_stack.count() == 1 and model.edit_error


def test_history_survives_a_save_and_counts_back_to_it(qapp):
    doc0 = PE.PatchDoc.from_wire(CASES[0]["doc"]["nodes"], CASES[0]["doc"]["ways"])
    model = PatchEditModel()
    model.load(_loaded(doc0), doc0)
    model.set_selection([-1])
    model.offset_selection_alt(1.0)
    model.offset_selection_alt(1.0)
    model.mark_saved("/x/ZZZZ_edited.patch.osm")
    assert model.unsaved_edits == 0 and model.patch.source == "manual"
    model.undo_stack.undo()
    assert model.unsaved_edits == 1
    model.offset_selection_alt(5.0)          # branches off below the save
    assert model.unsaved_edits >= 1


# ─── the hand-made rule (§1.2, by FILE NAME) ──────────────────────────────

def test_hand_made_is_decided_by_file_name():
    assert _loaded(None, "ZZZZ_runways.patch.osm", "manual").is_hand_made
    assert not _loaded(None, "ZZZZ_edited.patch.osm", "manual").is_hand_made
    assert not _loaded(None, "ZZZZ_auto.patch.osm", "auto").is_hand_made
    assert source_line(_loaded(None, "ZZZZ_runways.patch.osm", "manual"), None) \
        == "Manual · ZZZZ_runways.patch.osm"
    assert source_line(_loaded(None, "ZZZZ_edited.patch.osm", "manual"), None) \
        == "Edited · ZZZZ_edited.patch.osm"
    assert source_line(_loaded(None), None) == "Automatic"
    assert parse_number(" 62,7 ") == 62.7 and parse_number("+0.50") == 0.5
    assert parse_number("x") is None


# ─── the editor on a map: load, drag-snap-merge, save → reload ────────────

@pytest.fixture
def editor(qapp, patches, tmp_path, monkeypatch):
    monkeypatch.setattr(QTMAP, "livemap_cache_dir", lambda: str(tmp_path / "livemap"))
    view = QTMAP.MapView()
    view.resize(900, 700)
    view._start_workers = lambda: None
    view._update_timer.stop()
    built = {(30, 31): {"provider": "BI", "zl": 17}}
    ed = PatchEditor(view, view, mock.Mock(), lambda: built, run_async=False)
    ed.outlines.set_enabled(False)
    asked = []
    ed.controller.ask = lambda title, message, quitting: asked.append(message) or "keep"
    ed.asked = asked
    # zoom onto the patch (a few hundred metres across)
    x, y = scene_xy(30.1006, 31.4006, QTMAP.SCENE_ZL)
    view._zoom = 18.0
    view._apply_zoom()
    view.centerOn(QPointF(float(x), float(y)))
    view._update_timer.stop()
    yield ed, view
    view.deleteLater()


def _screen(ed, nid):
    ed.overlay.index.project(ed.overlay.transform())
    return QPointF(*ed.overlay.index.screen(nid))


def _mouse(view, kind, pos, buttons=Qt.LeftButton, mods=Qt.NoModifier):
    ev = QMouseEvent(kind, pos, view.viewport().mapToGlobal(pos.toPoint()),
                     Qt.LeftButton, buttons, mods)
    {QEvent.MouseButtonPress: view.mousePressEvent,
     QEvent.MouseMove: view.mouseMoveEvent,
     QEvent.MouseButtonRelease: view.mouseReleaseEvent}[kind](ev)


def test_load_drag_snap_merge_save_and_reload(editor, patches):
    ed, view = editor
    ed.controller.evaluate()                       # lists the tile …
    ed.controller.evaluate()                       # … and loads the airport
    assert ed.controller.state == ed.controller.LOADED
    assert ed.model.patch.icao == "ZZZZ" and len(ed.model.doc.nodes) == 5
    assert not ed.panel.isHidden() and ed.panel.title() == "Airport ground shape · ZZZZ"
    ed.model.set_mode("Edit")
    # drag -5 onto -3: the pointer within 8 px snaps; release merges (1 step)
    start, target = _screen(ed, -5), _screen(ed, -3)
    _mouse(view, QEvent.MouseButtonPress, start)
    assert ed.model.selection == {-5}
    _mouse(view, QEvent.MouseMove, (start + target) / 2)
    assert ed.gestures.snap_target is None
    _mouse(view, QEvent.MouseMove, target + QPointF(3, 0))
    assert ed.gestures.snap_target == -3
    _mouse(view, QEvent.MouseButtonRelease, target + QPointF(3, 0), buttons=Qt.NoButton)
    assert ed.model.undo_stack.count() == 1
    assert -5 not in ed.model.doc.nodes                       # merged into -3
    assert ed.model.doc.nodes[-3] == ed.model.loaded_nodes[-3]  # target kept as it was
    assert ed.model.selection == {-3}
    # Set to, then save through patch_save
    ed.model.set_selection([-1])
    ed.model.set_selection_alt(99.5)
    assert ed.model.unsaved_edits == 2
    ed.controller.save()
    edited = os.path.join(patches, "ZZZZ_edited.patch.osm")
    assert os.path.isfile(edited) and ed.model.unsaved_edits == 0
    assert ed.model.patch.path == edited and TILE in ed.model.tiles_needing_rebuild
    # reload: the build's override now serves the edited file
    reply = PC.patch_load(TILE, "ZZZZ")
    assert reply["source"] == "manual" and reply["path"] == edited
    doc = PE.PatchDoc.from_wire(reply["nodes"], reply["ways"])
    assert doc.nodes[-1][3] == 99.5 and -5 not in doc.nodes
    assert doc.ways == ed.model.doc.ways
    # undo still works after the save (history survives it)
    ed.model.undo_stack.undo()
    assert ed.model.unsaved_edits == 1


def test_unsaved_edits_ask_before_quitting_and_revert_moves_the_file_aside(editor, patches):
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_selection([-2])
    ed.model.offset_selection_alt(0.5)
    assert not ed.confirm_quit() and ed.asked[-1] == "Save your 1 unsaved edit before quitting?"
    ed.controller.ask = lambda *a: "save"
    assert ed.confirm_quit()
    assert ed.model.patch.file_name == "ZZZZ_edited.patch.osm"
    ed.controller.revert_to_auto()
    assert os.path.isfile(os.path.join(patches, "ZZZZ_edited.patch.osm.disabled"))
    ed.controller.evaluate()
    ed.controller.evaluate()
    assert ed.model.patch.source == "auto" and ed.model.unsaved_edits == 0


def test_hand_made_patch_saves_back_to_itself(editor, patches):
    ed, view = editor
    hand = os.path.join(patches, "ZZZZ_runways.patch.osm")
    with open(hand, "w", encoding="utf-8", newline="\n") as f:
        f.write(_AUTO)
    ed.controller.evaluate()
    ed.controller.evaluate()
    assert ed.model.patch.path == hand and ed.model.patch.is_hand_made
    ed.model.set_mode("Edit")
    ed.model.set_selection([-4])
    ed.model.delete_selection()
    ed.controller.save()
    assert ed.model.patch.path == hand
    assert not os.path.exists(os.path.join(patches, "ZZZZ_edited.patch.osm"))
    assert not ed.panel.hand_made_note.isHidden()
    assert ed.panel.revert_button.isHidden()


def test_box_select_and_escape_and_delete_keys(editor):
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    a, b = _screen(ed, -1), _screen(ed, -3)
    lo = QPointF(min(a.x(), b.x()) - 5, min(a.y(), b.y()) - 5)
    hi = QPointF(max(a.x(), b.x()) + 5, max(a.y(), b.y()) + 5)
    _mouse(view, QEvent.MouseButtonPress, lo, mods=Qt.ShiftModifier)
    _mouse(view, QEvent.MouseMove, hi, mods=Qt.ShiftModifier)
    _mouse(view, QEvent.MouseButtonRelease, hi, buttons=Qt.NoButton, mods=Qt.ShiftModifier)
    assert ed.model.selection == {-1, -2, -3, -4}
    view.viewport().grab()                          # selection squares + "+" handles
    assert ed.gestures.key("escape") and ed.model.selection == set()
    ed.model.set_selection([-5])
    assert ed.gestures.key("delete") and -5 not in ed.model.doc.nodes
    assert ed.model.undo_stack.undoText() == "Delete Node"


def test_ctrl_s_saves_the_patch_through_the_save_button_action(editor, monkeypatch):
    # #1694: Ctrl/⌘S runs the Save button's action while a patch is edited
    from PySide6.QtGui import QKeySequence
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    saved = []
    monkeypatch.setattr(ed.controller, "save", lambda: saved.append(1))
    save = ed.menu_actions(view)["save"]
    assert save.shortcut() == QKeySequence(QKeySequence.Save)
    assert save.shortcutContext() == Qt.ApplicationShortcut
    ed.model.set_mode("Edit")
    ed.model.set_selection([-5])
    ed.model.delete_selection()
    assert save.isEnabled()
    save.trigger()
    assert saved == [1]


def test_footprints_turn_with_the_heading():
    import base64
    import numpy as np
    # a 10 m (east) x 2 m (south) box at heading 90: 10 m south, 2 m west
    v = np.array([[0, 0, 0], [10, 0, 0], [10, 0, 2], [0, 0, 2], [0, 5, 0]], dtype="<f4")
    t = np.array([[0, 1, 2], [0, 2, 3], [0, 1, 4]], dtype="<u4")
    result = {"models": [{"key": "m", "vertices_f32_b64": base64.b64encode(v.tobytes()).decode(),
                          "triangles_u32_b64": base64.b64encode(t.tobytes()).decode()}],
              "placements": [{"model": "m", "lat": 30.0, "lon": 31.0, "heading_deg": 90.0, "agl_m": 0}],
              "facades": [{"ring": [[30, 31], [30, 31.001], [30.001, 31.001]], "height_m": 5}]}
    rings = footprints_from_pack_objects(result)
    assert len(rings) == 2
    lats = [p[0] for p in rings[0]]
    lons = [p[1] for p in rings[0]]
    assert (30.0 - min(lats)) * 111320 == pytest.approx(10, abs=1e-6)
    assert max(lats) == pytest.approx(30.0, abs=1e-12)
    assert (31.0 - min(lons)) * 111320 * np.cos(np.radians(30)) == pytest.approx(2, abs=1e-6)


def test_a_plan_hull_answer_draws_the_same_footprint():
    """#797: a ``footprints_only`` model carries its plan hull (x, z)."""
    import base64
    import numpy as np
    hull = np.array([[0, 0], [10, 0], [10, 2], [0, 2]], dtype="<f4")
    hull_b64 = base64.b64encode(hull.tobytes()).decode()
    result = {"models": [{"key": "m", "plan_hull_f32_b64": hull_b64}],
              "placements": [{"model": "m", "lat": 30.0, "lon": 31.0,
                              "heading_deg": 90.0, "agl_m": 0}],
              "facades": []}
    (ring,) = footprints_from_pack_objects(result)
    assert (30.0 - min(p[0] for p in ring)) * 111320 == pytest.approx(10, abs=1e-6)


def test_pack_outlines_follow_the_patch_through_pack_objects_ready(editor):
    from o4_engine import events as EV
    ed, view = editor
    asked = {}

    def pack_objects(**kw):
        asked.update(kw)
        return {"status": "started"}
    table = ed.engine._table()
    table["pack_objects"] = pack_objects
    table["pack_outlines"] = lambda tile, icao: {
        "pavement": [{"kind": "pavement", "rings": [[[30.1, 31.4], [30.1, 31.401], [30.101, 31.4]]]}],
        "missing": ["The pack draws no boundary."]}
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.outlines.set_enabled(True)
    assert asked["tile"] == TILE and asked["icao"] == "ZZZZ"
    assert asked["footprints_only"] is True         # the outlines only (#797)
    s, w, n, e = asked["bbox"]                      # the patch bbox + 500 m (A9)
    assert (30.1 - s) * 111320 == pytest.approx(500)
    assert [o.label for o in ed.outlines.pavement] == ["pavement"]   # no label: its kind
    assert ed.outlines.footprints == []
    ed.on_pack_objects_ready(EV.PackObjectsReady(request=asked["request"], result={
        "models": [], "placements": [], "missing": [],
        "facades": [{"ring": [[30.1, 31.4], [30.1, 31.4005], [30.1005, 31.4005]], "height_m": 4}]}))
    assert [o.label for o in ed.outlines.footprints] == ["facade"]
    assert "The pack draws no boundary." in ed.outlines.help_text
    assert ed.overlay.toolbar.outlines_box.isChecked()
    view.viewport().grab()                          # paints every layer once


def test_a_save_never_asks_for_pack_objects_again(editor):
    """Owner 1.0.398: a save moves the patch's path (auto → edited file);
    the outlines ask ``pack_objects`` once per open, never on a save or
    the edits after it."""
    ed, view = editor
    calls = []
    table = ed.engine._table()
    table["pack_objects"] = lambda **kw: calls.append(kw) or {"status": "started"}
    table["pack_outlines"] = lambda tile, icao: {"pavement": [], "missing": []}
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.outlines.set_enabled(True)
    assert len(calls) == 1
    ed.model.set_selection([-1])
    ed.model.set_selection_alt(99.5)
    ed.controller.save()
    assert ed.model.patch.path.endswith("ZZZZ_edited.patch.osm")
    north = max(ed.model.doc.nodes.values(), key=lambda n: n[1])[0]
    assert ed.model.move_selection([north], 0.001, 0.0)   # an edit after it grows the box
    assert len(calls) == 1


def test_the_3d_button_and_ctrl_3_open_one_preview_window(editor):
    ed, view = editor
    table = ed.engine._table()
    table["pack_objects"] = lambda **kw: {"status": "started"}

    def no_dem(**kw):
        raise ValueError("No elevation data for tile +30+031.")
    table["terrain_sample"] = no_dem
    ed.controller.evaluate()
    ed.controller.evaluate()
    button = ed.overlay.toolbar.preview_button
    assert button.text() == "3D" and "3D preview" in button.toolTip()
    button.click()
    window = ed.preview
    assert window.isVisible() and window.windowTitle() == "3D Preview · ZZZZ"
    assert "No elevation data for tile +30+031." in window.chip_text()
    action = ed.menu_actions(view)["preview"]
    assert action.shortcut().toString() == "Ctrl+3"
    action.trigger()
    assert ed.preview is window                     # one window, raised
    window.close()


# ─── a line selects its whole shape (#759) ────────────────────────────────

def test_shape_pick_rules_are_pure():
    import O4_Qt_Patch_ShapePick as PICK
    assert PICK.click_target(-5, True, True) == ("node", -5)
    assert PICK.click_target(None, True, True) == ("handle",)
    assert PICK.click_target(None, False, True) == ("edge",)
    assert PICK.click_target(None, False, False) == ("empty",)
    case = next(c for c in CASES if c["name"] == "delete_ways_shared_edge_keeps_shared_nodes")
    doc = PE.PatchDoc.from_wire(case["doc"]["nodes"], case["doc"]["ways"])
    # two equal squares share -2/-3: equal area goes to the lower way id
    assert PICK.shapes_on_edge(doc, -3, -2) == [-102, -101]
    assert PICK.shapes_on_edge(doc, -1, -3) == []
    first = PICK.choose_shape([-102, -101], 10, 10, None)
    second = PICK.choose_shape([-102, -101], 13, 10, first)
    assert (first.chosen, second.chosen) == (-102, -101)
    assert PICK.choose_shape([-102, -101], 13, 10, second).chosen == -102
    assert PICK.choose_shape([-102, -101], 14.5, 10, first).chosen == -102
    st = PICK.shape_stats(doc, -101)
    assert st.node_count == 4 and st.neighbours == 2 and (st.min_alt, st.max_alt) == (100.0, 106.0)
    assert st.area_m2 == pytest.approx(108.7 * 94.2, rel=0.01)
    assert PICK.shape_stats(doc, -103).area_m2 == 0.0


_TRIANGLE = '  <way id="-12"><nd ref="-2"/><nd ref="-3"/><nd ref="-5"/><nd ref="-2"/>' \
            '<tag k="building" v="yes"/><tag k="role" v="building"/></way>\n</osm>'


def _along(ed, a, b, t):
    pa, pb = _screen(ed, a), _screen(ed, b)
    return pa + (pb - pa) * t


def _click(view, pos, mods=Qt.NoModifier):
    _mouse(view, QEvent.MouseButtonPress, pos, mods=mods)
    _mouse(view, QEvent.MouseButtonRelease, pos, buttons=Qt.NoButton, mods=mods)


def test_click_line_selects_cycles_drags_and_deletes_the_shape(editor, patches):
    ed, view = editor
    with open(os.path.join(patches, "ZZZZ_auto.patch.osm"), "w", encoding="utf-8", newline="\n") as f:
        f.write(_AUTO.replace("</osm>", _TRIANGLE.split("\n</osm>")[0] + "\n</osm>"))
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    assert len(ed.model.doc.ways) == 3
    # a click on the shared edge -2/-3 picks the smaller shape, repeats cycle
    spot = _along(ed, -2, -3, 0.25)
    _click(view, spot)
    assert ed.model.shape_selection == {-12} and ed.model.selection == set()
    _click(view, spot + QPointF(2, 0))
    assert ed.model.shape_selection == {-10}
    _click(view, spot)
    assert ed.model.shape_selection == {-12}
    assert not ed.panel.shape_box.isHidden() and ed.panel.delete_shapes.text() == "Delete shape"
    view.viewport().grab()                          # outline, tint, node squares, "+" handles
    spot = _along(ed, -2, -3, 0.25)                 # the first paint lays the view out anew
    # Shift-click on another line adds its shape; a node click is a node again
    _click(view, _along(ed, -1, -2, 0.25), mods=Qt.ShiftModifier)
    assert ed.model.shape_selection == {-12, -10}
    _click(view, _screen(ed, -4))
    assert ed.model.shape_selection == set() and ed.model.selection == {-4}
    # drag the selected triangle by its line: every node moves, one step, no snap
    _click(view, spot)
    assert ed.model.shape_selection == {-12}
    before = dict(ed.model.doc.nodes)
    press = _along(ed, -2, -3, 0.75)
    _mouse(view, QEvent.MouseButtonPress, press)
    _mouse(view, QEvent.MouseMove, press + QPointF(10, 0))
    _mouse(view, QEvent.MouseMove, _screen(ed, -4))   # over a node: a shape drag never snaps
    assert ed.gestures.snap_target is None
    _mouse(view, QEvent.MouseButtonRelease, _screen(ed, -4), buttons=Qt.NoButton)
    assert ed.model.undo_stack.count() == 1 and ed.model.undo_stack.undoText() == "Move Shape"
    moved = {n for n in before if ed.model.doc.nodes[n] != before[n]}
    assert moved == {-2, -3, -5}                       # shared -2/-3 stretch the apron
    # Delete: the triangle goes, the apron keeps its (shared) nodes; one step
    assert ed.gestures.key("delete")
    assert [w.id for w in ed.model.doc.ways] == [-10, -11]
    assert -5 in ed.model.doc.nodes                    # still the service road's
    assert ed.model.undo_stack.undoText() == "Delete Shape" and ed.model.shape_selection == set()
    ed.model.undo_stack.undo()
    assert len(ed.model.doc.ways) == 3


def test_mixed_selection_deletes_shapes_then_nodes_in_one_step(editor):
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    ed.model.select_shapes({-11})
    ed.model.set_selection({-1})
    assert ed.model.delete_selection()
    assert [w.id for w in ed.model.doc.ways] == [-10]
    assert -5 not in ed.model.doc.nodes and -1 not in ed.model.doc.nodes and -3 in ed.model.doc.nodes
    assert ed.model.undo_stack.count() == 1
    assert ed.model.undo_stack.undoText() == "Delete Shape"


def test_slice_is_offered_for_two_non_neighbours_and_is_one_undo_step(editor):
    """#1318: the right-click menu starts with "Slice" in Edit mode, enabled
    only for two nodes of one shape that are not neighbours; one step,
    undone whole; the two halves end selected."""
    from O4_Qt_Patch_Editor import SLICE_TITLE
    from PySide6.QtWidgets import QMenu
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()

    def menu_item():
        menu = QMenu()
        menu.addAction("Show in Finder")
        ed.add_to_menu(menu)
        found = [a for a in menu.actions() if a.text() == SLICE_TITLE]
        return found[0] if found else None, menu

    assert menu_item()[0] is None                  # View mode: no item
    ed.model.set_mode("Edit")
    ed.model.set_selection({-1, -2})               # neighbours
    item, menu = menu_item()
    assert item is not None and not item.isEnabled() and "neighbours" in item.toolTip()
    assert menu.actions()[0] is item and menu.actions()[2].isSeparator()
    before = ed.model.doc
    ed.model.set_selection({-1, -3})
    item, _menu = menu_item()
    assert item.isEnabled()
    item.trigger()
    assert [w.id for w in ed.model.doc.ways] == [-10, -12, -11]
    assert ed.model.shape_selection == {-10, -12} and not ed.model.selection
    assert ed.model.undo_stack.count() == 1 and ed.model.undo_stack.undoText() == "Slice"
    assert ed.model.unsaved_edits == 1
    ed.model.undo_stack.undo()
    assert ed.model.doc == before
    ed.model.undo_stack.redo()
    assert len(ed.model.doc.ways) == 3


def test_duplicate_shape_copies_the_selection_as_one_undo_step(editor):
    """#1963: "Duplicate shape" follows Slice, enabled with a shape
    selected; the copy keeps the tags and elevations, shares no node with
    the original, stands DUPLICATE_OFFSET_M to the south-east and ends
    selected; one step, undone whole."""
    from O4_Qt_Patch_Editor import DUPLICATE_SHAPE_TITLE
    from O4_Qt_Patch_Model import DUPLICATE_OFFSET_M, METRES_PER_DEGREE_LAT
    from PySide6.QtWidgets import QMenu
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()

    def menu_item():
        menu = QMenu()
        menu.addAction("Show in Finder")
        ed.add_to_menu(menu)
        found = [a for a in menu.actions() if a.text() == DUPLICATE_SHAPE_TITLE]
        return found[0] if found else None, menu

    assert menu_item()[0] is None                  # View mode: no item
    ed.model.set_mode("Edit")
    item, menu = menu_item()
    assert menu.actions()[1] is item and not item.isEnabled() and item.toolTip()
    before = ed.model.doc
    (src,) = [w for w in before.ways if w.id == -10]
    ed.model.select_shapes({-10})
    item, _menu = menu_item()
    assert item.isEnabled()
    item.trigger()
    (copy,) = [w for w in ed.model.doc.ways if w.id not in {x.id for x in before.ways}]
    assert ed.model.shape_selection == {copy.id} and dict(copy.tags) == dict(src.tags)
    assert not set(copy.refs) & set(before.nodes) and len(copy.refs) == len(src.refs)
    a, b = before.nodes[src.refs[0]], ed.model.doc.nodes[copy.refs[0]]
    assert b[3] == a[3]
    assert abs((a[1] - b[1]) * METRES_PER_DEGREE_LAT - DUPLICATE_OFFSET_M) < 1e-6 and b[2] > a[2]
    assert ed.model.undo_stack.count() == 1
    assert ed.model.undo_stack.undoText() == "Duplicate Shape"
    ed.model.undo_stack.undo()
    assert ed.model.doc == before


def test_the_mac_app_names_slice_the_same():
    import re
    from pathlib import Path

    from O4_Qt_Patch_Editor import SLICE_TITLE
    swift = (Path(__file__).resolve().parents[2] / "Sources" / "XPTerrainBuilder"
             / "TileContextMenu.swift").read_text(encoding="utf-8")
    assert re.search(r'static let sliceTitle = "([^"]*)"', swift).group(1) == SLICE_TITLE


# ─── copying for issue reports (#1281) ──────────────────────────────────────

def _right_click(view, pos):
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.RightButton),
                          (QEvent.MouseButtonRelease, Qt.NoButton)):
        ev = QMouseEvent(kind, pos, view.viewport().mapToGlobal(pos.toPoint()),
                         Qt.RightButton, buttons, Qt.NoModifier)
        (view.mousePressEvent if kind == QEvent.MouseButtonPress else view.mouseReleaseEvent)(ev)


def test_right_click_a_node_copies_its_coordinates_in_view_and_edit_mode(editor, qapp):
    import O4_Qt_Tile_Menu as QTTILEMENU
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    menus = []

    def tile_menu(lat, lon, global_pos):           # the window's _tile_menu, without exec
        menu = QTTILEMENU.tile_menu(None, lat, lon, "")
        pos = view.viewport().mapFromGlobal(global_pos)
        ed.add_copy_actions(menu, pos.x(), pos.y())
        menus.append(menu)
    view.tile_menu_requested.connect(tile_menu)
    for mode in ("View", "Edit"):
        ed.model.set_mode(mode)
        QApplication.clipboard().setText("")
        _right_click(view, _screen(ed, -1))
        titles = [a.text() for a in menus[-1].actions() if not a.isSeparator()]
        assert titles[0] == "Copy coordinates" and len(titles) == 2   # then the tile's folder item
        menus[-1].actions()[0].trigger()
        assert QApplication.clipboard().text() == "30.100000000, 31.400000000"
    # empty map: the click's own coordinates (#1314), then the tile's item
    far = _screen(ed, -1) + QPointF(200, 200)
    _right_click(view, far)
    assert [a.text() for a in menus[-1].actions() if not a.isSeparator()] == [
        "Copy coordinates", menus[0].actions()[-1].text()]
    menus[-1].actions()[0].trigger()
    lat, lon = ed.lat_lon_at(far.x(), far.y())
    assert QApplication.clipboard().text() == "%.9f, %.9f" % (lat, lon)
    assert lat < 30.1 and lon > 31.4                # below and right of node -1


def test_copy_shape_reference_from_the_menu_and_the_inspector(editor, qapp):
    import O4_Qt_Patch_Reference as REFERENCE
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    ed.model.select_shapes({-10})
    text = ed.panel.shape_reference(-10)
    import O4_Version
    assert text.splitlines()[1:6] == [
        "Tile: +30+031", "Airport: ZZZZ", "Patch file: ZZZZ_auto.patch.osm",
        "Engine: %s" % O4_Version.version, "Way: -10"]
    assert "role: apron" in text and "Vertices: 4" in text
    assert "Elevation: 100.12 – 103.00 m" in text
    far = _screen(ed, -1) + QPointF(200, 200)
    assert ed.copy_items(far.x(), far.y())[1:] == [(REFERENCE.COPY_SHAPE_REFERENCE, text)]
    assert not ed.panel.copy_shape.isHidden()
    QApplication.clipboard().setText("")
    ed.panel.copy_shape.click()
    assert QApplication.clipboard().text() == text and not ed.panel.shape_copied.isHidden()


def test_a_click_on_the_node_coordinates_copies_them(editor, qapp):
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    ed.model.set_selection({-2})
    QApplication.clipboard().setText("")
    ed.panel.lat_value.clicked.emit()
    assert QApplication.clipboard().text() == "30.100000000, 31.401000000"
    assert ed.panel.node_count_note.text() == "Copied"


def test_rebuild_tile_stays_usable_while_a_build_runs(editor):
    """#1322: "Rebuild tile" is never disabled by a running build — the
    window queues the tile into it (``MainWindow.rebuild_patch_tile``)."""
    ed, _view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    asked = []
    ed.controller.is_building = lambda: True
    ed.controller.rebuild = lambda tile: asked.append(tile) or None
    ed.model.tiles_needing_rebuild.add(TILE)
    ed.panel._refresh_save_bar(0)
    assert not ed.panel.rebuild_button.isHidden()
    assert ed.panel.rebuild_button.isEnabled()
    ed.panel.rebuild_button.click()
    assert asked == [TILE]


def _hover(view, pos):
    view.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, pos,
                                    view.viewport().mapToGlobal(pos.toPoint()),
                                    Qt.NoButton, Qt.NoButton, Qt.NoModifier))
    return view.viewport().cursor().shape()


def test_cursor_is_a_pointer_over_nodes_and_lines_and_a_hand_elsewhere(editor):
    """#1325: hover alone sets the cursor; a drag on open map pans with a
    closed hand, and a right press / release opens the menu, never a pan."""
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    assert _hover(view, _screen(ed, -1)) == Qt.PointingHandCursor
    assert _hover(view, _along(ed, -1, -4, 0.3)) == Qt.PointingHandCursor
    empty = _screen(ed, -1) + QPointF(-120, 60)
    assert _hover(view, empty) == Qt.OpenHandCursor
    before = (view.horizontalScrollBar().value(), view.verticalScrollBar().value())
    _mouse(view, QEvent.MouseButtonPress, empty)
    _mouse(view, QEvent.MouseMove, empty + QPointF(30, 0))
    assert view.viewport().cursor().shape() == Qt.ClosedHandCursor
    _mouse(view, QEvent.MouseButtonRelease, empty + QPointF(30, 0), buttons=Qt.NoButton)
    assert view.horizontalScrollBar().value() == before[0] - 30
    assert ed.model.undo_stack.count() == 0
    asked = []
    view.tile_menu_requested.connect(lambda lat, lon, _pos: asked.append((lat, lon)))
    scroll = view.horizontalScrollBar().value()
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.RightButton),
                          (QEvent.MouseButtonRelease, Qt.NoButton)):
        view_pos = empty + QPointF(1, 0)
        ev = QMouseEvent(kind, view_pos, view.viewport().mapToGlobal(view_pos.toPoint()),
                         Qt.RightButton, buttons, Qt.NoModifier)
        (view.mousePressEvent if kind == QEvent.MouseButtonPress else view.mouseReleaseEvent)(ev)
    assert asked == [(30, 31)] and view.horizontalScrollBar().value() == scroll


def test_set_elevation_on_shapes_is_one_step_that_undoes_and_saves(editor, patches):
    """#1357: the dialog states what it touches, prefills the mean, takes
    feet, and Apply is ONE undoable edit saved through patch_save."""
    ed, view = editor
    auto = os.path.join(patches, "ZZZZ_auto.patch.osm")
    with open(auto, "w", encoding="utf-8", newline="\n") as f:
        f.write(_AUTO.replace("</osm>", _TRIANGLE.split("\n</osm>")[0] + "\n</osm>"))
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    assert ed.context_actions() == []
    ed.model.select_shapes({-12})
    (title, _run), = ed.context_actions()
    assert title == "Set elevation…"
    assert not ed.panel.set_elevation.isHidden()
    dialog = ed.panel.open_set_elevation()
    assert dialog.summary.text() == "3 shared nodes, 2 neighbouring shapes affected."
    assert dialog.value.text() == "%.2f" % ((101 + 102 + 104) / 3)
    dialog.unit.setCurrentText("ft")
    dialog.value.setText("328.084")
    before = ed.model.doc
    assert dialog.apply()
    assert ed.model.undo_stack.count() == 1 and ed.model.unsaved_edits == 1
    assert ed.model.undo_stack.undoText() == "Set Shape Elevation"
    for nid in (-2, -3, -5):
        assert abs(ed.model.doc.nodes[nid][3] - 100.0) < 0.001
    assert ed.model.doc.nodes[-1] == before.nodes[-1]     # the apron's own node stays
    ed.model.undo_stack.undo()
    assert ed.model.doc == before and ed.model.unsaved_edits == 0
    ed.model.undo_stack.redo()
    ed.controller.save()
    reply = PC.patch_load(TILE, "ZZZZ")
    assert reply["path"] == os.path.join(patches, "ZZZZ_edited.patch.osm")
    doc = PE.PatchDoc.from_wire(reply["nodes"], reply["ways"])
    assert abs(doc.nodes[-5][3] - 100.0) < 0.001


# ─── the terrain view (#1320) ─────────────────────────────────────────────

def test_terrain_toggle_asks_for_the_view_and_draws_it(editor):
    import base64

    from o4_engine import relief as R
    ed, view = editor
    asked = []
    picture = base64.b64encode(R.png_bytes(R.relief_rgba(
        [[100.0, 101.5], [100.5, 102.0]], 1.0, 1.0, 1.0).rgba)).decode("ascii")

    def terrain_relief(**kw):
        asked.append(kw)
        if len(asked) == 1:                         # still drawing: asked again
            return {"pending": True}
        return {"pending": False, "png_b64": picture, "width": 2, "height": 2,
                "bbox": kw["bbox"], "source": "mesh",
                "legend": {"min_m": 100.0, "max_m": 102.0, "contour_m": 1.0}}
    table = ed.engine._table()
    table["pack_objects"] = lambda **kw: {"status": "started"}
    table["terrain_relief"] = terrain_relief
    ed.controller.evaluate()
    ed.controller.evaluate()
    toolbar = ed.overlay.toolbar
    assert not ed.terrain.enabled and not toolbar.terrain_box.isChecked()   # off by default
    assert not toolbar.opacity_slider.isVisibleTo(toolbar)
    toolbar.terrain_box.click()
    assert ed.terrain.enabled and toolbar.opacity_slider.isVisibleTo(toolbar)
    ed.terrain._timer.stop()
    ed.terrain._ask()                               # the view rested
    ed.terrain._ask(again=True)                     # ... and the pending reply's retry
    assert len(asked) == 2 and asked[0] == asked[1]
    kw = asked[0]
    assert kw["tile"] == TILE and max(kw["px_w"], kw["px_h"]) <= 640
    s, w, n, e = kw["bbox"]
    assert s < 30.1006 < n and w < 31.4006 < e      # the visible box
    assert ed.terrain._image is not None and ed.terrain.legend["contour_m"] == 1.0
    toolbar.opacity_slider.setValue(35)
    assert ed.terrain.opacity == pytest.approx(0.35)
    view.viewport().grab()                          # paints the picture and the legend row
    toolbar.terrain_box.click()
    assert not ed.terrain.enabled and ed.terrain._image is None


def test_terrain_legend_text():
    from O4_Qt_Terrain_Relief import legend_text
    assert (legend_text({"min_m": 100.4, "max_m": 109.6, "contour_m": 1.0})
            == "1 m contours · 100–110 m")
    assert legend_text({"min_m": None, "max_m": None, "contour_m": 0.5}) == "0.5 m contours"
    assert legend_text(None) is None


# ─── "Insert shape" (#1314) ─────────────────────────────────────────────────

@pytest.fixture
def insert_engine(monkeypatch):
    """The engine's plan with the airport index and the elevations stubbed:
    ZZZZ's own patch box, ZZZY a larger airport around it with no patch;
    corner k stands at 70 m + k, the first ask of each plan pending."""
    from o4_engine import patch_insert as PI
    monkeypatch.setattr(PI, "_index_airports", lambda: [
        ("ZZZY", (30.0, 31.3, 30.3, 31.6)), ("ZZZZ", (30.1, 31.4, 30.101, 31.401))])
    asked = []

    def elevation(lat, lon, build_dir=None):
        asked.append((lat, lon))
        if len(asked) == 1:
            return {"elevation_m": None, "source": None, "pending": True}
        return {"elevation_m": 70.0 + (len(asked) - 2) % 4, "source": "mesh", "pending": False}
    monkeypatch.setattr(PI, "cursor_elevation", elevation)
    return asked


def _insert_menu(ed, view, pos):
    """The window's right-click menu at viewport ``pos`` (``_tile_menu``,
    without exec)."""
    import O4_Qt_Tile_Menu as QTTILEMENU
    at = ed.lat_lon_at(pos.x(), pos.y())
    menu = QTTILEMENU.tile_menu(None, 30, 31, "", ed.context_actions(at))
    ed.add_copy_actions(menu, pos.x(), pos.y())
    ed.add_to_menu(menu)
    return menu, at


def _wait_for(done):
    from PySide6.QtTest import QTest
    for _ in range(100):
        if done():
            return
        QTest.qWait(10)
    raise AssertionError("timed out")


def test_insert_shape_adds_one_undoable_square_to_the_open_patch(editor, insert_engine, monkeypatch):
    import O4_Qt_Patch_Insert as INSERT
    from o4_engine import patch_insert as PI
    monkeypatch.setattr(INSERT, "PENDING_MS", 1)
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    inside = (_screen(ed, -1) + _screen(ed, -3)) / 2          # the ring's middle, no node
    menu, at = _insert_menu(ed, view, inside)
    titles = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert titles == ["Copy coordinates", "Insert shape", "Insert tunnel ramp",
                      menu.actions()[-1].text()]
    notes = []
    ed.inserter.notify = notes.append
    before = len(ed.model.doc.ways)
    next(a for a in menu.actions() if a.text() == "Insert shape").trigger()
    _wait_for(lambda: len(ed.model.doc.ways) > before or notes)
    assert notes == [] and len(insert_engine) == 5             # pending once, then 4 corners
    way = ed.model.doc.ways[-1]
    assert len(way.refs) == 5 and way.refs[0] == way.refs[-1] and way.tags == {}
    corners = [ed.model.doc.nodes[r] for r in way.refs[:4]]
    assert [c[3] for c in corners] == [70.0, 71.0, 72.0, 73.0]
    assert [c[1:3] for c in corners] == PI.square_ring(*at)
    assert ed.model.unsaved_edits == 1 and ed.model.undo_stack.undoText() == "Insert Shape"
    assert ed.model.mode == "Edit" and ed.model.shape_selection == {way.id}
    ed.model.undo_stack.undo()
    assert len(ed.model.doc.ways) == before


def test_insert_tunnel_ramp_adds_one_undoable_tagged_ramp(editor, insert_engine, monkeypatch):
    import O4_Qt_Patch_Insert as INSERT
    from o4_engine import patch_ramp as PR
    monkeypatch.setattr(INSERT, "PENDING_MS", 1)
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    inside = (_screen(ed, -1) + _screen(ed, -3)) / 2
    menu, at = _insert_menu(ed, view, inside)
    notes = []
    ed.inserter.notify = notes.append
    before = len(ed.model.doc.ways)
    next(a for a in menu.actions() if a.text() == "Insert tunnel ramp").trigger()
    _wait_for(lambda: len(ed.model.doc.ways) > before or notes)
    assert notes == []
    way = ed.model.doc.ways[-1]
    assert way.tags == PR.ramp_tags() and len(way.refs) == 5
    alts = [ed.model.doc.nodes[r][3] for r in way.refs[:4]]
    assert alts[0] - alts[3] == pytest.approx(7.5) and alts[1] - alts[2] == pytest.approx(7.5)
    assert ed.model.undo_stack.undoText() == "Insert Tunnel Ramp"
    assert ed.model.mode == "Edit" and ed.model.shape_selection == {way.id}
    ed.model.undo_stack.undo()
    assert len(ed.model.doc.ways) == before


def test_insert_shape_outside_the_open_patch_starts_that_airports_patch(editor, insert_engine,
                                                                       patches, monkeypatch):
    import O4_Qt_Patch_Insert as INSERT
    monkeypatch.setattr(INSERT, "PENDING_MS", 1)
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    pos = _screen(ed, -1) + QPointF(-150, 150)                 # inside ZZZY only
    menu, _at = _insert_menu(ed, view, pos)
    notes = []
    ed.inserter.notify = notes.append
    next(a for a in menu.actions() if a.text() == "Insert shape").trigger()
    _wait_for(lambda: notes)
    assert notes[0].startswith("Started ZZZY's custom patch ZZZY_edited.patch.osm")
    assert os.path.isfile(os.path.join(patches, "ZZZY_edited.patch.osm"))
    assert ed.model.unsaved_edits == 0 and len(ed.model.doc.ways) == 2   # the open patch untouched
    assert TILE in ed.model.tiles_needing_rebuild


def test_insert_shape_where_no_airport_is_says_so(editor, insert_engine):
    ed, view = editor
    notes = []
    ed.inserter.notify = notes.append
    ed.inserter.insert(30.9, 31.9)
    assert notes and notes[0].startswith("No airport's boundary holds 30.900000000, 31.900000000")


def test_the_mac_app_names_insert_shape_the_same():
    import re
    from pathlib import Path

    import O4_Qt_Patch_Insert as INSERT
    from O4_Qt_Patch_Insert import INSERT_SHAPE_TITLE
    swift = (Path(__file__).resolve().parents[2] / "Sources" / "XPTerrainBuilder"
             / "TileContextMenu.swift").read_text(encoding="utf-8")
    assert re.search(r'static let insertShapeTitle = "([^"]*)"', swift).group(1) == INSERT_SHAPE_TITLE
    assert (re.search(r'static let insertTunnelRampTitle = "([^"]*)"', swift).group(1)
            == INSERT.INSERT_RAMP_TITLE)


def test_alt_drag_on_a_node_rotates_its_shape_in_one_undo_step(editor, patches):
    """#1746: Alt (Option) over a node is the rotate cursor; an Alt-drag
    turns the node's shape about its centre (the shared -3 drags the
    service road's end along), keeps every elevation, and is ONE undo
    step."""
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    before = dict(ed.model.doc.nodes)
    pivot = ed.overlay.screen_of(30.1005, 31.4005)
    press = _screen(ed, -1)
    _mouse(view, QEvent.MouseButtonPress, press, mods=Qt.AltModifier)
    assert ed.gestures.kind == ed.gestures.ROTATE and ed.model.shape_selection == {-10}
    assert ed.gestures.pointer_at(press) == "rotate"
    turned = pivot + QPointF(press.y() - pivot.y(), -(press.x() - pivot.x()))  # a quarter, screen
    _mouse(view, QEvent.MouseMove, (press + turned) / 2 + (press + turned - 2 * pivot) * 0.2)
    _mouse(view, QEvent.MouseMove, turned)
    view.viewport().grab()                                   # the turning shape and its centre
    assert abs(ed.gestures.angle - 90.0) < 1.0               # counter-clockwise on the ground
    _mouse(view, QEvent.MouseButtonRelease, turned, buttons=Qt.NoButton)
    assert ed.model.undo_stack.count() == 1 and ed.model.undo_stack.undoText() == "Rotate Shape"
    after = ed.model.doc.nodes
    assert {n for n in before if after[n] != before[n]} == {-1, -2, -3, -4}
    assert all(after[n][3] == before[n][3] for n in before)
    assert abs(ed.gestures.angle) == 0.0                     # reset after release
    ed.model.undo_stack.undo()
    assert dict(ed.model.doc.nodes) == before


def test_the_patch_draws_before_its_staleness_check(qapp, patches, tmp_path, monkeypatch):
    """#2061: the map's load leaves the staleness check out (11-24 s in a
    fresh engine on a large install); ``patch_staleness`` answers it after
    and the panel's note follows."""
    loads = []
    real_load = PC.patch_load
    monkeypatch.setattr(PC, "patch_load", lambda *a, **kw: loads.append(kw) or real_load(*a, **kw))
    checks = []
    monkeypatch.setattr(PC, "_staleness", lambda tile, icao, doc, source:
                        checks.append(doc.path) or (True, ["o4_dem"]))
    monkeypatch.setattr(QTMAP, "livemap_cache_dir", lambda: str(tmp_path / "livemap"))
    view = QTMAP.MapView()
    view.resize(900, 700)
    view._start_workers = lambda: None
    view._update_timer.stop()
    built = {(30, 31): {"provider": "BI"}}
    ed = PatchEditor(view, view, mock.Mock(), lambda: built, run_async=False)
    ed.outlines.set_enabled(False)
    x, y = scene_xy(30.1006, 31.4006, QTMAP.SCENE_ZL)
    view._zoom = 18.0
    view._apply_zoom()
    view.centerOn(QPointF(float(x), float(y)))
    view._update_timer.stop()
    ed.controller.evaluate()
    ed.controller.evaluate()
    assert loads == [{"tile": "+30+031", "icao": "ZZZZ", "staleness": False}]
    assert checks == [os.path.join(patches, "ZZZZ_auto.patch.osm")]
    assert ed.model.patch.stale is True and ed.model.patch.stale_inputs == ["o4_dem"]
    assert not ed.panel.stale_note.isHidden()
    # #2312: an automatic shape is never called edited
    assert "edited" not in ed.panel.stale_note.text()
    view.deleteLater()


def test_the_filter_menu_hides_the_patch_layer_and_its_gestures(editor):
    """#2214 (Mac twin: ``MapFilterTests.testAirportPatchHidesTheLayer``):
    the Filter menu's "Airport patch" off takes the layer, its toolbar and
    its Edit-mode clicks off the map; the patch stays loaded, so on again
    shows it at once."""
    ed, view = editor
    ed.controller.evaluate()
    ed.controller.evaluate()
    ed.model.set_mode("Edit")
    assert ed.controller.is_showing and ed.overlay._editing()
    ed.controller.set_layer_hidden(True)
    assert not ed.controller.is_showing and not ed.overlay._editing()
    assert ed.controller.state == ed.controller.LOADED
    press = _screen(ed, -5)
    _mouse(view, QEvent.MouseButtonPress, press)
    assert ed.model.selection == set()             # the hidden layer took no click
    _mouse(view, QEvent.MouseButtonRelease, press, buttons=Qt.NoButton)
    ed.controller.set_layer_hidden(False)
    assert ed.controller.is_showing
