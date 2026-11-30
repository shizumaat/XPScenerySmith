"""Twins for ``O4_Step_Reuse`` (#615): a rebuild that changes only the
texture mode / imagery reuses the vector, mesh and masks steps; a change
any of them reads rebuilds that step and every one after it.

Headless: a stand-in tile in ``tmp_path``, the tile's OSM / patch / mask
folders redirected there, no pipeline.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

import O4_Cfg_Vars as CFGVARS  # noqa: E402
import O4_File_Names as FNAMES  # noqa: E402
import O4_Step_Reuse as REUSE  # noqa: E402


class _Tile:
    """A configured tile: every tile setting at its registry default."""

    def __init__(self, build_dir):
        self.lat, self.lon, self.build_dir = 25, 51, str(build_dir)
        self.iterate = 0
        for name in CFGVARS.list_tile_vars:
            setattr(self, name, CFGVARS.cfg_vars[name]["default"])
        self.texture_mode = "full_ortho"
        self.default_website = "BI"
        self.default_zl = 16


@pytest.fixture
def tile(tmp_path, monkeypatch):
    return stand_in_tile(tmp_path, monkeypatch)


def stand_in_tile(tmp_path, monkeypatch):
    """The stand-in tile, its OSM / patch / mask / inset folders in
    ``tmp_path`` (also ``test_rebuild_cache``'s)."""
    for name in ("osm", "patches", "masks", "build", "insets"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(FNAMES, "osm_dir", lambda lat, lon: str(tmp_path / "osm"))
    monkeypatch.setattr(FNAMES, "patch_dir",
                        lambda lat, lon: str(tmp_path / "patches"))
    monkeypatch.setattr(FNAMES, "mask_dir", lambda lat, lon: str(tmp_path / "masks"))
    monkeypatch.setattr(FNAMES, "airport_inset_directory",
                        lambda lat, lon: str(tmp_path / "insets"))
    monkeypatch.delenv("O4_STEP_REUSE", raising=False)
    (tmp_path / "osm" / "+25+051_airports.osm.bz2").write_bytes(b"osm")
    (tmp_path / "masks" / "mask.png").write_bytes(b"mask")
    return _Tile(tmp_path / "build")


def _write_outputs(tile):
    for path in (FNAMES.input_node_file(tile), FNAMES.input_poly_file(tile),
                 FNAMES.alt_file(tile),
                 FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("data")


def _rewrite(path, data: bytes):
    """Write ``data`` to ``path`` with an mtime surely past the old one —
    a rerun that wrote the file again."""
    try:
        before = os.stat(path).st_mtime
    except OSError:
        before = 0.0
    with open(path, "wb") as handle:
        handle.write(data)
    os.utime(path, (before + 10.0, before + 10.0))


def _complete_build(tile, steps=REUSE.REUSABLE_STEPS):
    """What the session does for a build that runs ``steps`` and reuses
    the rest: each step that runs drops its record, then records at its
    end (#838)."""
    for step in REUSE.REUSABLE_STEPS:
        if step in steps:
            REUSE.forget_from(tile, step)
            REUSE.record(tile, step)
        else:
            assert REUSE.stale_reason(tile, step) is None


def _reasons(tile):
    return {step: REUSE.stale_reason(tile, step)
            for step in REUSE.REUSABLE_STEPS}


def test_texture_only_change_reuses_vector_mesh_and_masks(tile):
    _write_outputs(tile)
    _complete_build(tile)
    tile.texture_mode = "default_xplane"
    tile.default_website = "GO2"
    tile.default_zl = 17
    tile.zone_list = [[[25, 51, 25.5, 51.5], 18, "BI"]]
    tile.cover_airports_with_highres = "True"
    tile.color_harmonization = True
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


@pytest.mark.parametrize("code, reruns", [
    ("airport_elevation_missing", True),     # a cold cache: build again
    ("airport_elevation_offline", True),     # a failed download
    ("airport_geometry", False),             # a fault a rebuild repeats
])
def test_an_airport_left_unpatched_for_a_retry_cause_reruns_the_vector_step(
        tile, code, reruns):
    """Issue #1352: the warning says "build the tile again", so the next
    build must try that airport again — a reused vector step never did."""
    import O4_Unpatched_Airports as UNPATCHED
    os.makedirs(tile.build_dir, exist_ok=True)
    _write_outputs(tile)
    _complete_build(tile)
    UNPATCHED.record(tile, [{"icao": "S21", "stage": "build", "code": code}])
    del tile.auto_patch_unpatched              # the next build's process
    why = REUSE.stale_reason(tile, "vector")
    if reruns:
        assert why and "S21" in why
    else:
        assert why is None


def test_no_record_before_a_step_ran_to_its_end(tile):
    _write_outputs(tile)
    assert all(why == "no record of a finished run of it"
               for why in _reasons(tile).values())
    REUSE.forget_from(tile, "vector")       # started, never ended
    assert all(why == "no record of a finished run of it"
               for why in _reasons(tile).values())


def test_mesh_setting_rebuilds_mesh_and_masks_not_vector(tile):
    _write_outputs(tile)
    _complete_build(tile)
    tile.curvature_tol = tile.curvature_tol + 1
    reasons = _reasons(tile)
    assert reasons["vector"] is None
    assert "curvature_tol" in reasons["mesh"]
    # The mesh step reran on new settings: the masks key on what it hands
    # on — its files AND its inputs — so they rebuild on the new mesh.
    REUSE.forget_from(tile, "mesh")
    REUSE.record(tile, "mesh")
    assert REUSE.stale_reason(tile, "masks") == (
        "the step before it changed its files or inputs")
    _complete_build(tile, steps=("mesh", "masks"))
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


def test_vector_setting_rebuilds_everything(tile):
    _write_outputs(tile)
    _complete_build(tile)
    tile.road_level = 0 if tile.road_level else 1
    assert "road_level" in REUSE.stale_reason(tile, "vector")


def test_ratio_water_is_a_masks_input(tile):
    _write_outputs(tile)
    _complete_build(tile)
    tile.ratio_water = 0.9 if tile.ratio_water != 0.9 else 0.1
    reasons = _reasons(tile)
    assert reasons["vector"] is None and reasons["mesh"] is None
    assert "ratio_water" in reasons["masks"]


def test_changed_output_or_data_rebuilds(tile, tmp_path):
    _write_outputs(tile)
    _complete_build(tile)
    os.remove(FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon))
    assert REUSE.stale_reason(tile, "mesh") == (
        "its output files changed or are missing")
    # A layer a LATER step fetched (the masks step's reefs) is not one
    # the vector step read...
    (tmp_path / "osm" / "+25+051_reef.osm.bz2").write_bytes(b"reef")
    assert REUSE.stale_reason(tile, "vector") is None
    # ...a refreshed one it read is.
    (tmp_path / "osm" / "+25+051_airports.osm.bz2").write_bytes(b"refreshed")
    assert REUSE.stale_reason(tile, "vector") == (
        "the OpenStreetMap data changed")


def test_a_new_elevation_inset_rebuilds_the_vector_step(tile, tmp_path):
    _write_outputs(tile)
    _complete_build(tile)
    (tmp_path / "insets" / "OTHH_x.tif").write_bytes(b"inset")
    assert REUSE.stale_reason(tile, "vector") == (
        "the airport elevation insets changed")


def test_a_rerun_that_wrote_the_same_files_keeps_the_next_step(tile):
    """#837 early cutoff: a vector step that ran again and wrote the same
    bytes (new mtimes) leaves the mesh and the masks reusable; one that
    wrote different bytes rebuilds them."""
    _write_outputs(tile)
    _complete_build(tile)
    REUSE.forget_from(tile, "vector")
    _rewrite(FNAMES.input_poly_file(tile), b"data")
    REUSE.record(tile, "vector")
    assert REUSE.stale_reason(tile, "mesh") is None
    REUSE.forget_from(tile, "vector")
    _rewrite(FNAMES.input_poly_file(tile), b"DATA")
    REUSE.record(tile, "vector")
    assert REUSE.stale_reason(tile, "mesh") == (
        "the step before it changed its files or inputs")


def _rerun_vector_writing(tile, path, data: bytes):
    REUSE.forget_from(tile, "vector")
    _rewrite(path, data)
    REUSE.record(tile, "vector")


def _worklist(dsf_mtime=1.0, pack="Some Pack"):
    import json
    return json.dumps({"version": 2, "tile": "+25+051", "airports": [
        {"icao": "XXXX", "dsf_path": "/x/" + pack + "/+25+051.dsf",
         "dsf_mtime": dsf_mtime, "pack_root": "/x/" + pack,
         "source": "pack_scan"}]}).encode("utf-8")


def test_a_changed_levelled_roads_sidecar_rebuilds_the_mesh(tile):
    """#1377: the mesh step reads ``o4_levelled_roads.json``; a vector
    rerun that changed it under the same .node/.poly reruns the mesh."""
    sidecar = os.path.join(tile.build_dir, FNAMES.LEVELLED_ROADS_SIDECAR)
    _write_outputs(tile)
    _rewrite(sidecar, b'{"ways": []}')
    _complete_build(tile)
    _rerun_vector_writing(tile, sidecar, b'{"ways": []}')
    assert REUSE.stale_reason(tile, "mesh") is None
    _rerun_vector_writing(tile, sidecar, b'{"ways": [{"lat": [25.1]}]}')
    assert REUSE.stale_reason(tile, "mesh") == (
        "the step before it changed its files or inputs")


def test_a_changed_object_anchor_worklist_rebuilds_the_mesh(tile):
    """#1377: the object stage seats from the worklist; a vector rerun
    that changed which packs it names reruns the mesh."""
    worklist = REUSE._worklist_path(tile)
    _write_outputs(tile)
    _rewrite(worklist, _worklist())
    _complete_build(tile)
    _rerun_vector_writing(tile, worklist, _worklist(pack="Other Pack"))
    assert REUSE.stale_reason(tile, "mesh") == (
        "the step before it changed its files or inputs")


def test_a_worklist_whose_dsf_mtime_alone_changed_keeps_the_mesh(tile):
    """The object stage rewrites the pack DSF, so the next vector rerun
    writes a later ``dsf_mtime``: that alone is no change."""
    worklist = REUSE._worklist_path(tile)
    _write_outputs(tile)
    _rewrite(worklist, _worklist(dsf_mtime=1.0))
    _complete_build(tile)
    _rerun_vector_writing(tile, worklist, _worklist(dsf_mtime=1761499999.25))
    assert REUSE.stale_reason(tile, "mesh") is None


def test_a_vector_sidecar_removed_since_the_record_reruns_vector(tile):
    sidecar = os.path.join(tile.build_dir, FNAMES.LEVELLED_ROADS_SIDECAR)
    _write_outputs(tile)
    _rewrite(sidecar, b'{"ways": []}')
    _complete_build(tile)
    os.remove(sidecar)
    assert REUSE.stale_reason(tile, "vector") == (
        "its output files changed or are missing")


def test_reuse_can_be_turned_off(tile, monkeypatch):
    _write_outputs(tile)
    _complete_build(tile)
    monkeypatch.setenv("O4_STEP_REUSE", "0")
    assert all(why and "O4_STEP_REUSE" in why for why in _reasons(tile).values())


def test_each_step_keys_on_its_own_code_digest(tile, monkeypatch):
    """#836: a step is staled by a change to ITS code (``O4_Step_Code``),
    not by any commit — a change to the mesh step's code digest reruns
    the mesh (and the masks, chained), never the vector step."""
    import O4_Step_Code as STEPCODE
    live = {s: STEPCODE.step_digest(s) for s in REUSE.REUSABLE_STEPS}
    assert all(live.values())
    monkeypatch.setattr(STEPCODE, "_DIGESTS", dict(live))
    _write_outputs(tile)
    _complete_build(tile)
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    monkeypatch.setitem(STEPCODE._DIGESTS, "mesh", "f" * 64)
    assert _reasons(tile) == {"vector": None,
                              "mesh": "the engine code changed",
                              "masks": None}
    _complete_build(tile, steps=("mesh", "masks"))
    monkeypatch.setitem(STEPCODE._DIGESTS, "masks", "e" * 64)
    assert _reasons(tile) == {"vector": None, "mesh": None,
                              "masks": "the engine code changed"}


def test_a_new_engine_version_alone_reuses_every_step(tile, monkeypatch):
    """#1248: the engine version is not part of a step's key — a release
    that leaves the code, inputs and settings alone reuses all three."""
    from auto_patch import provenance
    monkeypatch.setattr(provenance, "engine_version", lambda: "1.0.428")
    _write_outputs(tile)
    _complete_build(tile)
    monkeypatch.setattr(provenance, "engine_version", lambda: "1.0.429")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


def test_a_record_that_still_holds_the_engine_version_is_reused(tile,
                                                               monkeypatch):
    """#1248 migration: a record written while ``engine`` was in the key
    reads without it — no forced rebuild — and a code change still
    stales it with the old words."""
    import O4_Step_Code as STEPCODE
    current = REUSE.code_identity
    _write_outputs(tile)
    with monkeypatch.context() as old_engine:
        old_engine.setattr(REUSE, "code_identity",
                           lambda step: dict(current(step), engine="1.0.400"))
        _complete_build(tile)
    assert all("engine" in entry["inputs"]
               for entry in REUSE._read(tile)["committed"].values())
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    live = {s: STEPCODE.step_digest(s) for s in REUSE.REUSABLE_STEPS}
    monkeypatch.setattr(STEPCODE, "_DIGESTS", dict(live, vector="f" * 64))
    assert REUSE.stale_reason(tile, "vector") == "the engine code changed"


def test_a_step_without_its_digest_keys_on_the_whole_tree(tile, monkeypatch):
    import O4_Step_Code as STEPCODE
    from auto_patch import provenance_code
    monkeypatch.setattr(STEPCODE, "_DIGESTS", {})
    assert REUSE.code_identity("mesh")["code"] == provenance_code.code_digest()


def test_mesh_records_the_pack_dsfs_its_object_stage_rewrote(tile, tmp_path,
                                                             monkeypatch):
    dsf = tmp_path / "pack.dsf"
    dsf.write_bytes(b"dsf")
    monkeypatch.setattr(REUSE, "_journalled_dsfs", lambda t: [str(dsf)])
    _write_outputs(tile)
    _complete_build(tile)
    assert REUSE.stale_reason(tile, "mesh") is None
    dsf.write_bytes(b"a reinstalled pack")      # the object stage's alone
    assert REUSE.stale_reason(tile, "mesh") is None
    assert REUSE.object_stage_stale(tile) is not None


def test_a_changed_object_stage_runs_over_the_reused_mesh_alone(
        tile, tmp_path, monkeypatch):
    """#1901: the mesh step hands its object stage off (its code key
    leaves the stage out).  Under a changed object stage code every step
    is still reused; the session runs the object stage over the reused
    mesh and re-cuts the mesh record — and the pack DSFs it rewrote do
    not make the masks stale (no later step reads them)."""
    import O4_Object_Stage as OBJECT_STAGE
    from o4_engine.session import EngineSession
    dsf = tmp_path / "pack.dsf"
    dsf.write_bytes(b"seated by the old writer")
    monkeypatch.setattr(REUSE, "_journalled_dsfs", lambda t: [str(dsf)])
    monkeypatch.setattr(REUSE, "_object_stage_code", lambda: "old")
    _write_outputs(tile)
    _complete_build(tile)
    assert REUSE.object_stage_stale(tile) is None
    monkeypatch.setattr(REUSE, "_object_stage_code", lambda: "new")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    assert REUSE.object_stage_stale(tile) == "the object stage's code changed"
    ran = []

    def stage(t):
        ran.append(t)
        _rewrite(str(dsf), b"seated by the new writer")
        return {}
    monkeypatch.setattr(OBJECT_STAGE, "run", stage)
    EngineSession._object_stage_over_reused_mesh(tile)
    assert ran == [tile]
    assert REUSE.object_stage_stale(tile) is None
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    EngineSession._object_stage_over_reused_mesh(tile)     # current: no run
    assert ran == [tile]


def test_a_reused_mesh_record_without_object_code_runs_the_stage(tile):
    """A record cut before #1901 names no object stage code: run it."""
    _write_outputs(tile)
    _complete_build(tile)
    doc = REUSE._read(tile)
    doc["committed"]["mesh"].pop("object_code")
    REUSE._write(tile, doc)
    assert REUSE.object_stage_stale(tile) == "the object stage's code changed"


def test_no_texture_setting_is_an_input_of_the_earlier_steps():
    """The mechanism of #615, as a registry fact: the texture settings
    belong to the scenery-file step only (``ratio_water`` excepted, read
    by the masks step and listed there)."""
    texture = set(CFGVARS.list_dsf_vars) | {"default_website", "default_zl",
                                           "zone_list"}
    for step in REUSE.REUSABLE_STEPS:
        read = set(REUSE._step_settings(step)) & texture
        assert read == ({"ratio_water"} if step == "masks" else set())


def test_session_skips_reused_steps_by_name(monkeypatch, tmp_path):
    """Through the session's real step loop: the second build of an
    unchanged tile calls only the imagery step, and the tile's row names
    each reused step."""
    from o4_engine import events as EV
    from o4_engine.session import EngineSession
    from test_engine_session import install_stub_pipeline, run_build

    calls = []

    def ran(step):
        def hook(tile):
            calls.append(step)
        return hook

    monkeypatch.setattr(FNAMES, "osm_dir", lambda lat, lon: str(tmp_path / "o"))
    monkeypatch.setattr(FNAMES, "patch_dir", lambda lat, lon: str(tmp_path / "p"))
    monkeypatch.setattr(FNAMES, "mask_dir", lambda lat, lon: str(tmp_path / "m"))
    install_stub_pipeline(monkeypatch, hooks={
        step: ran(step) for step in ("vector", "mesh", "masks", "imagery")})
    stub = sys.modules["O4_Config_Utils"]

    class _ConfiguredTile(stub.Tile):
        iterate = 0                 # what FNAMES' file names read

    monkeypatch.setattr(stub, "Tile", _ConfiguredTile)
    run_build(EngineSession(), [(10, 20)], tmp_path)
    assert calls == ["vector", "mesh", "masks", "imagery"]
    calls.clear()
    events = run_build(EngineSession(), [(10, 20)], tmp_path)
    assert calls == ["imagery"]
    labels = {e.step_key: e.label for e in events
              if isinstance(e, EV.StepProgress)}
    for step in REUSE.REUSABLE_STEPS:
        assert "reused" in labels[step]
    assert [e.ok for e in events if isinstance(e, EV.BuildDone)] == [True]


def test_a_reused_step_gets_a_sliver_of_the_bar(monkeypatch):
    from o4_engine import session as SESSION
    from o4_engine import tile_time_model as TTM
    monkeypatch.setattr(TTM, "predict_step_seconds",
                        lambda lat, lon, features, steps: {
                            k: 100.0 for k in steps})
    steps = ["vector", "mesh", "masks", "imagery"]
    estimates = SESSION._predict_step_seconds(
        1, 2, {"reused_steps": ["vector", "mesh"]}, steps)
    assert estimates == {"vector": 1.0, "mesh": 1.0, "masks": 100.0,
                         "imagery": 100.0}
    plan = SESSION.reweight_plan_by_seconds(
        SESSION.plan_steps(True, True, False), estimates)
    widths = {key: width for key, _base, width in plan}
    assert widths["vector"] < 0.01 and widths["imagery"] > 0.45


def test_predicted_reuse_stops_at_the_first_step_that_runs(tile):
    _write_outputs(tile)
    _complete_build(tile)
    assert REUSE.predicted_reuse(tile) == ("vector", "mesh", "masks")
    tile.min_angle = tile.min_angle + 1
    assert REUSE.predicted_reuse(tile) == ("vector",)


# ── #615 self-invalidation: a file the build itself wrote must not make that
# build's own earlier steps stale (app 1.0.391: every OTHH rebuild reran
# the vector step because the mesh step's object stage had rewritten the
# pack DSF the vector record keyed on).

@pytest.fixture
def pack_patch(tile, tmp_path, monkeypatch):
    """One airport patch whose freshness stamp names a pack DSF."""
    from types import SimpleNamespace

    from auto_patch import build_support, provenance
    nav = tmp_path / "Custom Scenery" / "Some Pack" / "Earth nav data"
    (nav / "+20+050").mkdir(parents=True)
    apt, dsf = nav / "apt.dat", nav / "+20+050" / "+25+051.dsf"
    apt.write_bytes(b"apt")
    dsf.write_bytes(b"XPLNEDSF-as-installed")
    (tmp_path / "patches" / "XXXX_auto.patch.osm").write_bytes(b"<osm/>")
    meta = {"apt_dat": str(apt),
            "freshness": {"o4_dsf": provenance.identity_list([str(dsf)])}}
    monkeypatch.setattr(build_support, "read_patch_source",
                        lambda path: dict(meta))
    return SimpleNamespace(dsf=dsf)


def _build_with_object_stage(tile, install, payload):
    """A complete build whose mesh step's object stage rewrites the pack
    DSF AFTER the vector step recorded its inputs."""
    from test_auto_patch_freshness import _rebake
    REUSE.forget_from(tile, "vector")
    REUSE.record(tile, "vector")
    REUSE.forget_from(tile, "mesh")
    _rebake(install, payload=payload)          # the object stage's write
    REUSE.record(tile, "mesh")
    REUSE.forget_from(tile, "masks")
    REUSE.record(tile, "masks")


def test_the_builds_own_pack_rewrite_keeps_the_vector_step(tile, pack_patch):
    _write_outputs(tile)
    _build_with_object_stage(tile, pack_patch, b"XPLNEDSF-rewrite-1")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    # ...and through every later rewrite of the same pack.
    _build_with_object_stage(tile, pack_patch, b"XPLNEDSF-rewrite-22")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


def test_a_user_replaced_pack_reruns_the_vector_step(tile, pack_patch):
    from auto_patch_v2.airport import backup_state
    _write_outputs(tile)
    _build_with_object_stage(tile, pack_patch, b"XPLNEDSF-rewrite-1")
    pack_patch.dsf.write_bytes(b"XPLNEDSF-the-pack-version-2")  # an update
    backup_state.invalidate_memo()
    assert REUSE.stale_reason(tile, "vector") == (
        "an airport's apt.dat, CIFP or pack changed")


def _ini(tmp_path, lines):
    path = tmp_path / "Custom Scenery" / "scenery_packs.ini"
    path.parent.mkdir(exist_ok=True)
    path.write_text("I\n1000 Version\nSCENERY\n\n" + "".join(
        line + "\n" for line in lines), encoding="utf-8", newline="\n")


def _pack(tmp_path, name, dsf="", apt="", library=False):
    """A Custom Scenery pack holding what the arguments name."""
    root = tmp_path / "Custom Scenery" / name
    for rel, text in (("Earth nav data/" + dsf, "dsf" if dsf else ""),
                      ("Earth nav data/apt.dat", apt),
                      ("library.txt", "A\n800\nLIBRARY\n" if library else "")):
        if text:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _apt(icao, lat, lon):
    return ("I\n1000 Version\n\n1 10 0 0 %s Somewhere\n"
            "100 45.00 1 0 0.25 0 2 0 09 %.6f %.6f 0 0 2 0 0 0 "
            "27 %.6f %.6f 0 0 2 0 0 0\n99\n"
            % (icao, lat, lon, lat, lon + 0.02))


@pytest.mark.parametrize("pack, keyed", [
    ({"dsf": "+20+050/+25+051.dsf"}, True),            # on the tile
    ({"dsf": "+20+050/+26+052.dsf"}, True),            # beside it
    ({"dsf": "+20+050/+27+051.dsf"}, False),           # two tiles away
    ({"apt": _apt("XXXX", 25.5, 51.5)}, True),
    ({"apt": _apt("XXXX", 45.5, 1.5)}, False),
    ({"apt": "I\n1000 Version\n99\n"}, True),          # nothing readable
    ({"library": True}, True),
    ({}, False)])
def test_only_the_packs_the_tile_can_read_are_keyed(tile, tmp_path, pack, keyed):
    """The readers (``O4_Step_Packs``): an apt.dat on or beside the tile, a
    DSF on or beside it, a library.  Installing, moving or disabling any
    other pack reruns nothing."""
    tile.custom_scenery_dir = str(tmp_path / "Custom Scenery")
    near = "SCENERY_PACK Custom Scenery/Near/"
    new = "SCENERY_PACK%s Custom Scenery/New/"
    _pack(tmp_path, "Near", dsf="+20+050/+25+051.dsf")
    _pack(tmp_path, "New", **pack)
    _ini(tmp_path, [near])
    _write_outputs(tile)
    _complete_build(tile)
    why = "scenery_packs.ini changed" if keyed else None
    for lines in ([new % "", near], [near, new % "_DISABLED"]):
        _ini(tmp_path, lines)
        assert REUSE.stale_reason(tile, "vector") == why


def test_an_unmounted_pack_and_our_own_packs_move_no_key(tile, tmp_path):
    tile.custom_scenery_dir = str(tmp_path / "Custom Scenery")
    near = _pack(tmp_path, "Near", dsf="+20+050/+25+051.dsf")
    lines = ["SCENERY_PACK Custom Scenery/Near/"]
    _ini(tmp_path, lines)
    _write_outputs(tile)
    _complete_build(tile)
    near.rename(tmp_path / "unmounted")             # a dangling link
    assert REUSE.stale_reason(tile, "vector") is None
    (tmp_path / "unmounted").rename(near)
    # a neighbour tile this app built and listed
    _pack(tmp_path, "zOrtho4XP_+26+051", dsf="+20+050/+26+051.dsf")
    _ini(tmp_path, lines + ["SCENERY_PACK Custom Scenery/zOrtho4XP_+26+051/"])
    assert REUSE.stale_reason(tile, "vector") is None
    # the World pack may exclude objects: its row stays keyed
    _ini(tmp_path, ["SCENERY_PACK Custom Scenery/zXPTerrainBuilder World/"]
         + lines)
    assert REUSE.stale_reason(tile, "vector") == "scenery_packs.ini changed"


def test_the_patch_sidecars_road_levels_are_an_input(tile, tmp_path):
    """``O4_Vector_Map`` reads two lists of each ``*.patch.osm.axes.json``;
    the rest of the sidecar, and a record cut before the key, rerun
    nothing, and the mesh reads none of it."""
    side = tmp_path / "patches" / "XXXX_edited.patch.osm.axes.json"
    side.write_text('{"axes": [1]}', encoding="utf-8", newline="\n")
    _write_outputs(tile)
    _complete_build(tile)
    _rewrite(str(side), b'{"axes": [1, 2], "road_bridge_decks": []}')
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    _rewrite(str(side), b'{"road_bridge_decks": [{"deck_pin_m": 4.0}]}')
    why = "a patch's road levels changed"
    assert _reasons(tile) == {"vector": why, "mesh": None, "masks": None}
    assert REUSE.edit_only_changes(tile) == (None, why)
    doc = REUSE._read(tile)
    del doc["committed"]["vector"]["inputs"]["patch_sidecars"]
    REUSE._write(tile, doc)
    assert REUSE.stale_reason(tile, "vector") is None


def test_scenery_packs_ini_is_read_by_content(tile, tmp_path):
    tile.custom_scenery_dir = str(tmp_path / "Custom Scenery")
    packs = ["SCENERY_PACK Custom Scenery/Airport A/",
             "SCENERY_PACK Custom Scenery/Airport B/"]
    _ini(tmp_path, packs)
    for name in ("Airport A", "Airport B"):
        _pack(tmp_path, name, dsf="+20+050/+25+051.dsf")
    _write_outputs(tile)
    _complete_build(tile)
    # The app's reconcile or X-Plane's launch rewrites it, nothing changed.
    _ini(tmp_path, packs)
    os.utime(tmp_path / "Custom Scenery" / "scenery_packs.ini",
             (1, 1))
    assert REUSE.stale_reason(tile, "vector") is None
    # The app lists the tile's OWN pack when it installs it.
    _ini(tmp_path, packs + ["SCENERY_PACK Custom Scenery/zOrtho4XP_+25+051/"])
    assert REUSE.stale_reason(tile, "vector") is None
    # The user reorders the airports or disables one: the vector step reruns.
    _ini(tmp_path, packs[::-1])
    assert REUSE.stale_reason(tile, "vector") == "scenery_packs.ini changed"
    _ini(tmp_path, packs[:1] + ["SCENERY_PACK_DISABLED Custom Scenery/"
                                "Airport B/"])
    assert REUSE.stale_reason(tile, "vector") == "scenery_packs.ini changed"


# ── #837: outputs by content, and a step chained on what its predecessor
# hands on (its output content and its inputs, its code left out).

def test_a_touched_output_with_the_same_bytes_is_no_change(tile):
    _write_outputs(tile)
    _complete_build(tile)
    mesh = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
    _rewrite(mesh, b"data")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    _rewrite(mesh, b"mesh")
    assert REUSE.stale_reason(tile, "mesh") == (
        "its output files changed or are missing")


def test_a_vector_code_change_with_the_same_output_reruns_only_vector(
        tile, monkeypatch):
    """The owner's case (#837): a commit inside the vector step's code
    reruns it; it writes the same files, and the mesh and the masks are
    reused — through the session's order of calls, to a committed build
    that reuses everything next time."""
    import O4_Step_Code as STEPCODE
    live = {s: STEPCODE.step_digest(s) for s in REUSE.REUSABLE_STEPS}
    monkeypatch.setattr(STEPCODE, "_DIGESTS", dict(live))
    _write_outputs(tile)
    _complete_build(tile)
    monkeypatch.setitem(STEPCODE._DIGESTS, "vector", "f" * 64)
    assert _reasons(tile) == {"vector": "the engine code changed",
                              "mesh": None, "masks": None}
    REUSE.forget_from(tile, "vector")
    for path in (FNAMES.input_node_file(tile), FNAMES.input_poly_file(tile),
                 FNAMES.alt_file(tile)):
        _rewrite(path, b"data")
    REUSE.record(tile, "vector")
    for step in ("mesh", "masks"):
        assert REUSE.stale_reason(tile, step) is None
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


def _patch_text(code="0123456789abcdef", engine="1.50.1", body="25.1",
                dem="dem-a"):
    return ("<?xml version='1.0' encoding='UTF-8'?>\n"
            "<osm version='0.6' generator='auto_patch_v2' "
            f"o4_engine='{engine}' o4_icao='XXXX' o4_fresh_v='4' "
            f"o4_dem='{dem}' o4_code='{code}' "
            "o4_apt_dat_mtime='1700000000.000000'>\n"
            f"  <node id='-1' lat='{body}' lon='51.1'/>\n"
            "</osm>\n").encode("utf-8")


def _rerun_vector_writing_patch(tile, tmp_path, **patch):
    REUSE.forget_from(tile, "vector")
    _rewrite(str(tmp_path / "patches" / "XXXX_auto.patch.osm"),
             _patch_text(**patch))
    REUSE.record(tile, "vector")
    return REUSE.stale_reason(tile, "mesh")


def test_a_patch_whose_run_stamps_alone_changed_keeps_the_mesh(tile,
                                                              tmp_path):
    """The stamps that name the run that wrote a patch (code digest,
    engine version, apt.dat mtime) are not its content; any other byte is."""
    _write_outputs(tile)
    _rewrite(str(tmp_path / "patches" / "XXXX_auto.patch.osm"), _patch_text())
    _complete_build(tile)
    assert _rerun_vector_writing_patch(
        tile, tmp_path, code="fedcba9876543210", engine="1.50.2") is None
    assert _rerun_vector_writing_patch(
        tile, tmp_path, code="fedcba9876543210", engine="1.50.2",
        body="25.2") == "the step before it changed its files or inputs"


def test_an_input_fingerprint_stamp_is_patch_content(tile, tmp_path):
    _write_outputs(tile)
    _rewrite(str(tmp_path / "patches" / "XXXX_auto.patch.osm"), _patch_text())
    _complete_build(tile)
    assert _rerun_vector_writing_patch(tile, tmp_path, dem="dem-b") == (
        "the step before it changed its files or inputs")


def test_the_stamp_free_root_drops_exactly_the_run_stamps():
    from auto_patch import provenance
    line = _patch_text().split(b"\n")[1]
    free = provenance.stamp_free_root(line)
    for key in provenance.PER_RUN_STAMP_KEYS:
        assert key.encode() + b"=" not in free
    assert free == (b"<osm version='0.6' generator='auto_patch_v2' "
                    b"o4_icao='XXXX' o4_dem='dem-a'>")
    assert provenance.stamp_free_root(b"  <node id='-1'/>") == (
        b"  <node id='-1'/>")


def test_an_unchanged_stat_skips_the_digest(tile, monkeypatch):
    """The hit path costs stats: no output is read while its path, size
    and mtime are as recorded."""
    from auto_patch import provenance
    _write_outputs(tile)
    _complete_build(tile)
    calls = []
    real = provenance.content_digest
    monkeypatch.setattr(provenance, "content_digest",
                        lambda path: calls.append(path) or real(path))
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    assert calls == []
    mesh = FNAMES.mesh_file(tile.build_dir, tile.lat, tile.lon)
    _rewrite(mesh, b"data")
    assert REUSE.stale_reason(tile, "mesh") is None
    assert calls == [mesh]


def test_a_record_of_the_previous_schema_reruns_once(tile):
    import json
    _write_outputs(tile)
    _complete_build(tile)
    path = REUSE._record_path(tile)
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    doc["schema"] = "2026-10-18b"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(doc, handle)
    assert all(why == "no record of a finished run of it"
               for why in _reasons(tile).values())
    _complete_build(tile)
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


# ── #838 (owner RULINGS 2026-10-17a Q3): a step's record counts when the
# step ENDS, so a stopped build resumes from the first unfinished step.

def _stopped_during(tile, steps_done, stopped_in):
    """A build that ran ``steps_done`` to their end and was stopped inside
    ``stopped_in`` (which had dropped its record and wrote part of its
    files)."""
    for step in steps_done:
        REUSE.forget_from(tile, step)
        REUSE.record(tile, step)
    REUSE.forget_from(tile, stopped_in)


def test_a_stop_after_the_mesh_resumes_at_the_masks(tile):
    _write_outputs(tile)
    _stopped_during(tile, ("vector", "mesh"), "masks")
    assert _reasons(tile) == {"vector": None, "mesh": None,
                              "masks": "no record of a finished run of it"}
    assert REUSE.predicted_reuse(tile) == ("vector", "mesh")


def test_a_stop_during_the_vector_step_keeps_nothing_of_it(tile):
    _write_outputs(tile)
    _complete_build(tile)
    _rewrite(os.path.join(FNAMES.osm_dir(25, 51), "+25+051_airports.osm.bz2"),
             b"new osm")                          # the vector step reruns
    assert REUSE.stale_reason(tile, "vector") == (
        "the OpenStreetMap data changed")
    _stopped_during(tile, (), "vector")
    assert REUSE.stale_reason(tile, "vector") == (
        "no record of a finished run of it")
    assert REUSE.predicted_reuse(tile) == ()
    # The rerun hands on new inputs: the mesh and the masks rerun too.
    REUSE.forget_from(tile, "vector")
    REUSE.record(tile, "vector")
    assert REUSE.stale_reason(tile, "mesh") == (
        "the step before it changed its files or inputs")


def test_a_rerun_with_the_same_output_then_a_stop_keeps_the_later_steps(
        tile, monkeypatch):
    """Early cutoff across a Stop: the vector step reran (its code changed)
    and wrote the same bytes, then the build was stopped in the mesh step
    — the next build reuses the vector step (this build's record) and the
    masks (the earlier build's), and reruns the mesh, whose record the
    Stop dropped."""
    import O4_Step_Code as STEPCODE
    live = {s: STEPCODE.step_digest(s) for s in REUSE.REUSABLE_STEPS}
    monkeypatch.setattr(STEPCODE, "_DIGESTS", dict(live))
    _write_outputs(tile)
    _complete_build(tile)
    monkeypatch.setitem(STEPCODE._DIGESTS, "vector", "f" * 64)
    REUSE.forget_from(tile, "vector")
    for path in (FNAMES.input_node_file(tile), FNAMES.input_poly_file(tile),
                 FNAMES.alt_file(tile)):
        _rewrite(path, b"data")
    REUSE.record(tile, "vector")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    REUSE.forget_from(tile, "mesh")                # Stop inside the mesh
    # The masks wait on the mesh: no record of it hands on anything yet.
    assert _reasons(tile) == {
        "vector": None, "mesh": "no record of a finished run of it",
        "masks": "the step before it changed its files or inputs"}
    REUSE.forget_from(tile, "mesh")
    REUSE.record(tile, "mesh")                     # the same .mesh bytes
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}


def test_a_stop_that_puts_the_packs_back_reruns_the_object_stage_alone(
        tile, pack_patch, tmp_path, monkeypatch):
    """The mesh step's object stage rewrote the pack DSF (journalled); the
    build is stopped in the masks step and ``O4_Stopped_Build`` puts the
    pack back.  The mesh record names that DSF as its output, so the next
    build runs the OBJECT STAGE — over the reused mesh, whose file is as
    recorded — and reuses the vector step, whose input is the pristine
    pack."""
    import O4_Object_Stage as OBJECT_STAGE
    import O4_Stopped_Build as STOPPED
    from auto_patch_v2.airport import pack_journal
    from o4_engine.session import EngineSession
    from test_auto_patch_freshness import _rebake
    _write_outputs(tile)
    _build_with_object_stage(tile, pack_patch, b"XPLNEDSF-rewrite-1")
    assert _reasons(tile) == {"vector": None, "mesh": None, "masks": None}
    # The next build: the mesh reruns (a mesh setting changed) and its
    # object stage rewrites the pack again, journalled.
    tile.curvature_tol = tile.curvature_tol + 1
    REUSE.forget_from(tile, "mesh")
    pack_journal.begin(tile.build_dir, FNAMES.short_latlon(25, 51))
    try:
        pack_journal.snapshot(str(tmp_path / "Custom Scenery" / "Some Pack"),
                              str(pack_patch.dsf))
        _rebake(pack_patch, payload=b"XPLNEDSF-rewrite-2")
    finally:
        pack_journal.end()
    REUSE.record(tile, "mesh")
    assert REUSE.stale_reason(tile, "mesh") is None
    assert REUSE.object_stage_stale(tile) is None
    REUSE.forget_from(tile, "masks")
    # Stop: the pack goes back as it was before this build.
    STOPPED.settle(tile.build_dir, 25, 51)
    assert pack_patch.dsf.read_bytes() == b"XPLNEDSF-rewrite-1"
    assert _reasons(tile) == {
        "vector": None, "mesh": None,
        "masks": "no record of a finished run of it"}
    assert REUSE.object_stage_stale(tile) == (
        "a pack it wrote was put back or changed")
    ran = []
    monkeypatch.setattr(OBJECT_STAGE, "run", lambda t: ran.append(t) or _rebake(
        pack_patch, payload=b"XPLNEDSF-rewrite-2") or {})
    EngineSession._object_stage_over_reused_mesh(tile)
    EngineSession._object_stage_over_reused_mesh(tile)     # current: no run
    assert ran == [tile]
    assert REUSE.object_stage_stale(tile) is None
    # A mesh file that changed still reruns the mesh.
    _rewrite(FNAMES.mesh_file(tile.build_dir, 25, 51), b"mesh")
    assert REUSE.stale_reason(tile, "mesh") == (
        "its output files changed or are missing")


def test_a_process_killed_while_writing_leaves_the_record_whole(
        tile, monkeypatch):
    """The record file is replaced whole: a write that dies half-way (a
    killed process) leaves the record of the steps that ended as it was."""
    import json
    _write_outputs(tile)
    _stopped_during(tile, ("vector",), "mesh")
    with open(REUSE._record_path(tile), "rb") as handle:
        before = handle.read()

    def dies_half_way(doc, handle, **kwargs):
        handle.write('{"committed": {"vector": ')
        raise KeyboardInterrupt                   # the process is killed

    # A context, not setattr + undo(): undo() would also drop the fixture's
    # FNAMES redirects, and stale_reason would then read the real corpus.
    with monkeypatch.context() as m:
        m.setattr(json, "dump", dies_half_way)
        with pytest.raises(KeyboardInterrupt):
            REUSE.forget_from(tile, "vector")
    with open(REUSE._record_path(tile), "rb") as handle:
        assert handle.read() == before
    assert REUSE.stale_reason(tile, "vector") is None
    # A record that cannot be read is no record: the step runs.
    with open(REUSE._record_path(tile), "w", encoding="utf-8",
              newline="\n") as handle:
        handle.write('{"committed": {"vector": ')
    assert REUSE.stale_reason(tile, "vector") == (
        "no record of a finished run of it")


def _session_build(monkeypatch, tmp_path, stop_in=None, stopped_result=0):
    """One build through the session's real step loop; ``stop_in``: the
    step during which the user presses Stop, which then returns
    ``stopped_result``.  Returns the steps called."""
    import O4_UI_Utils as UI
    from o4_engine.session import EngineSession
    from test_engine_session import install_stub_pipeline, run_build

    calls = []

    def hook(step):
        def run(tile):
            calls.append(step)
            if step == stop_in:
                UI.red_flag = True
        return run

    install_stub_pipeline(
        monkeypatch,
        results={stop_in: stopped_result} if stop_in else None,
        hooks={step: hook(step)
               for step in ("vector", "mesh", "masks", "imagery")})
    stub = sys.modules["O4_Config_Utils"]

    class _ConfiguredTile(stub.Tile):
        iterate = 0                 # what FNAMES' file names read

    monkeypatch.setattr(stub, "Tile", _ConfiguredTile)
    try:
        run_build(EngineSession(), [(10, 20)], tmp_path)
    finally:
        UI.red_flag = False
    return calls


@pytest.fixture
def session_dirs(monkeypatch, tmp_path):
    for name in ("o", "p", "m"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(FNAMES, "osm_dir", lambda lat, lon: str(tmp_path / "o"))
    monkeypatch.setattr(FNAMES, "patch_dir", lambda lat, lon: str(tmp_path / "p"))
    monkeypatch.setattr(FNAMES, "mask_dir", lambda lat, lon: str(tmp_path / "m"))
    monkeypatch.delenv("O4_STEP_REUSE", raising=False)
    return tmp_path


def test_session_resumes_after_a_stop_in_the_masks_step(monkeypatch,
                                                         session_dirs):
    calls = _session_build(monkeypatch, session_dirs, stop_in="masks")
    assert calls == ["vector", "mesh", "masks"]
    assert _session_build(monkeypatch, session_dirs) == ["masks", "imagery"]
    assert _session_build(monkeypatch, session_dirs) == ["imagery"]


def test_session_reruns_a_vector_step_that_was_stopped(monkeypatch,
                                                       session_dirs):
    osm = session_dirs / "o" / "+10+020_airports.osm.bz2"
    osm.write_bytes(b"osm")
    assert _session_build(monkeypatch, session_dirs) == [
        "vector", "mesh", "masks", "imagery"]
    _rewrite(str(osm), b"new osm")                # the vector step reruns
    assert _session_build(monkeypatch, session_dirs, stop_in="vector") == [
        "vector"]
    assert _session_build(monkeypatch, session_dirs) == [
        "vector", "mesh", "masks", "imagery"]


def test_a_step_that_saw_the_stop_records_nothing(monkeypatch, session_dirs):
    """A step that returns success although the Stop came while it ran may
    have cut its work short: it reruns."""
    calls = _session_build(monkeypatch, session_dirs, stop_in="mesh",
                           stopped_result=1)
    assert calls == ["vector", "mesh"]
    assert _session_build(monkeypatch, session_dirs) == [
        "mesh", "masks", "imagery"]


# ── #2050: data inputs by CONTENT (owner RULINGS 2026-11-13o) ─────────────
def test_a_data_refresh_with_the_same_bytes_keeps_the_vector_step(tile,
                                                                  tmp_path):
    """A refresh that rewrites the tile's OSM cache or an inset with the
    same bytes (a new mtime) reruns nothing."""
    (tmp_path / "insets" / "OTHH_x.tif").write_bytes(b"inset")
    _write_outputs(tile)
    _complete_build(tile)
    _rewrite(str(tmp_path / "osm" / "+25+051_airports.osm.bz2"), b"osm")
    _rewrite(str(tmp_path / "insets" / "OTHH_x.tif"), b"inset")
    assert REUSE.stale_reason(tile, "vector") is None
    _rewrite(str(tmp_path / "insets" / "OTHH_x.tif"), b"other inset")
    assert REUSE.stale_reason(tile, "vector") == (
        "the airport elevation insets changed")


def test_a_record_cut_before_content_keys_is_still_reused(tile, tmp_path):
    """A record carrying the pre-#2050 stat identity of the OSM and inset
    files is current while they stand — the change of key alone reruns no
    step — and stale once one is rewritten."""
    import json
    _write_outputs(tile)
    _complete_build(tile)
    path = FNAMES.step_record_file(tile.build_dir, tile.lat, tile.lon)
    doc = json.load(open(path, encoding="utf-8"))
    entry = doc["committed"]["vector"]
    entry["inputs"]["osm"] = REUSE._identity(entry["osm_files"])
    entry["inputs"]["insets"] = REUSE._identity(REUSE._inset_files(tile))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh)
    assert REUSE.stale_reason(tile, "vector") is None
    _rewrite(str(tmp_path / "osm" / "+25+051_airports.osm.bz2"), b"osm")
    assert REUSE.stale_reason(tile, "vector") == (
        "the OpenStreetMap data changed")


def test_what_a_build_publishes_on_its_tile_is_no_setting(tile):
    """#2343: the base elevation's name was published as
    ``tile.base_elevation_source`` -- a setting's name -- so the vector
    step's record held it and every rebuild read "setting changed"."""
    import O4_Unpatched_Airports as UNPATCHED
    before = REUSE.live_settings(tile, "vector")
    attributes = set(vars(tile))
    UNPATCHED.record_base_source(tile, "Viewfinderpanoramas")
    UNPATCHED.record_substitutions(tile, [{"cell": "x"}])
    UNPATCHED.record_inset_sources(tile, [{"icao": "OTHH", "path": ""}])
    UNPATCHED.record_unmounted_packs(tile, [{"icao": "OTHH"}])
    assert REUSE.live_settings(tile, "vector") == before
    assert not (set(vars(tile)) - attributes) & set(CFGVARS.cfg_vars)
    assert UNPATCHED.read_base_source(tile) == "Viewfinderpanoramas"
    assert UNPATCHED.read_base_source(
        _Tile(tile.build_dir)) == "Viewfinderpanoramas"
