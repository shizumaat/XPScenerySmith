"""The map's "Live flight preview" (#2001): the engine reads ONE small mip
of each installed texture square and lists the squares of a viewport.

Synthetic textures only: every mip level is filled with its own flat
colour, so a level read at the wrong offset shows the wrong colour, and a
file cut short after the level read proves the rest is never read.
"""
from __future__ import annotations

import base64
import io
import os

import O4_DDS_File as DDS
import O4_Geo_Utils as GEO
import O4_Imagery_OnDemand_Index as INDEX
import O4_Live_Preview as LIVE
import O4_World_Pack as WP
import pytest
from o4_engine import events as EV
from o4_engine import live_preview_commands as CMD


def _colour(level: int) -> tuple:
    """Level ``level``'s 5:6:5 colour (red steps, blue full) as RGB."""
    r5 = 2 * level + 1
    return ((r5 << 3) | (r5 >> 2), 0, 255)


def _bc1_block(level: int) -> bytes:
    c0 = ((2 * level + 1) << 11) | 0x1F
    return c0.to_bytes(2, "little") + b"\0\0" + b"\0\0\0\0"


def _block(level: int, fmt: str, alpha: int) -> bytes:
    if fmt == "bc1":
        return _bc1_block(level)
    return bytes([alpha, 0]) + b"\0" * 6 + _bc1_block(level)


def _dds(width: int, height: int, fmt: str = "bc1", alpha: int = 255) -> bytes:
    count = DDS.full_mip_count(width, height)
    levels = []
    for k, (w, h) in enumerate(DDS.mip_dims(width, height, count)):
        blocks = DDS.level_size(w, h, fmt) // DDS.BLOCK_FORMATS[fmt][1]
        levels.append(_block(k, fmt, alpha) * blocks)
    return DDS.assemble(width, height, fmt, levels)


def _write(path, data: bytes) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    return str(path)


def _decoded(mip: dict):
    from PIL import Image
    return Image.open(io.BytesIO(base64.b64decode(mip["data"])))


# ─── the mip read ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("fmt", ["bc1", "bc3"])
def test_the_level_offsets_add_up(fmt):
    data = _dds(1024, 512, fmt)
    (_dims, levels) = DDS.split_levels(data)
    view = memoryview(data)
    for k, level in enumerate(levels):
        off = DDS.level_offset(1024, 512, fmt, k)
        assert bytes(view[off:off + len(level)]) == bytes(level)
    assert DDS.parse_header(data) == (1024, 512, fmt, 11)


@pytest.mark.parametrize("fmt", ["bc1", "bc3"])
def test_the_256_level_is_read_and_nothing_after_it(tmp_path, fmt):
    data = _dds(4096, 4096, fmt)
    end = DDS.level_offset(4096, 4096, fmt, 5)       # the 256 px level ends here
    path = _write(tmp_path / "t.dds", data[:end])     # the rest cut away
    with pytest.raises(ValueError):
        DDS.split_levels(data[:end])                  # a whole-file read fails
    w, h, got_fmt, blocks = DDS.read_level(path, 256)
    assert (w, h, got_fmt) == (256, 256, fmt)
    from O4_DDS_Decode import decode_blocks
    rgba = decode_blocks(blocks, w, h, fmt)
    assert tuple(rgba[0, 0, :3]) == _colour(4)        # 4096 >> 4


def test_the_level_is_the_finest_that_fits(tmp_path):
    path = _write(tmp_path / "t.dds", _dds(512, 512))
    assert DDS.read_level(path, 4096)[:2] == (512, 512)
    assert DDS.read_level(path, 300)[:2] == (256, 256)
    assert DDS.read_level(path, 64)[:2] == (64, 64)
    single = _write(tmp_path / "one.dds", DDS.assemble(
        64, 64, "bc1", [_bc1_block(0) * 256]))
    assert DDS.read_level(single, 32)[:2] == (64, 64)   # the coarsest it has


def test_a_short_or_foreign_file_is_refused(tmp_path):
    data = _dds(1024, 1024)
    short = _write(tmp_path / "short.dds", data[:DDS.level_offset(1024, 1024, "bc1", 2) + 10])
    with pytest.raises(ValueError):
        DDS.read_level(short, 256)
    foreign = _write(tmp_path / "x.dds", b"PNG not a texture" * 20)
    with pytest.raises(ValueError):
        DDS.read_level(foreign, 256)
    with pytest.raises(ValueError):
        LIVE.mip_image(str(tmp_path / "x.png"))


def test_an_opaque_square_is_a_jpeg_and_a_masked_one_a_png(tmp_path):
    opaque = _write(tmp_path / "a.dds", _dds(1024, 1024, "bc1"))
    mip = LIVE.mip_image(opaque, 256)
    assert (mip["width"], mip["height"], mip["format"]) == (256, 256, "jpeg")
    r, g, b = _decoded(mip).convert("RGB").getpixel((128, 128))
    want = _colour(2)
    assert abs(r - want[0]) < 8 and g < 8 and b > 245
    masked = _write(tmp_path / "m.dds", _dds(1024, 1024, "bc3", alpha=100))
    mip = LIVE.mip_image(masked, 128)
    assert (mip["width"], mip["format"]) == (128, "png")
    assert _decoded(mip).getpixel((5, 5))[3] == 100
    assert len(base64.b64decode(LIVE.mip_image(opaque, 256)["data"])) < 40_000


# ─── the squares ───────────────────────────────────────────────────────────
def test_a_texture_name_is_its_slippy_square():
    sq = LIVE.parse_texture("21216_21712_BI16.dds")
    north, west = GEO.gtile_to_wgs84(21712, 21216, 16)
    south, east = GEO.gtile_to_wgs84(21712 + 16, 21216 + 16, 16)
    assert sq["zl"] == 16 and sq["provider"] == "BI"
    for key, value in (("north", north), ("west", west), ("south", south),
                       ("east", east)):
        assert sq[key] == pytest.approx(value, abs=1e-9)
    assert LIVE.parse_texture("21216_21712_BI16_sea_overlay.dds") is None
    assert LIVE.parse_texture("21216_21712_BI16.ter") is None


def _tile_textures(folder, lat=53, lon=-61, zl=16, names=None) -> list:
    """Every square of tile (lat, lon) at ``zl`` (or ``names``), each a
    tiny texture."""
    x0, y0 = GEO.wgs84_to_gtile(lat + 1, lon, zl)
    x1, y1 = GEO.wgs84_to_gtile(lat, lon + 1, zl)
    names = names or ["%d_%d_BI%d.dds" % (y, x, zl)
                      for y in range(y0 // 16 * 16, y1 + 1, 16)
                      for x in range(x0 // 16 * 16, x1 + 1, 16)]
    tiny = _dds(64, 64)
    for name in names:
        _write(os.path.join(folder, name), tiny)
    return names


def test_every_square_in_view_is_listed_nearest_first(tmp_path):
    """#2012: no count cap -- a whole tile's squares (more than the old
    160) come back, nearest the view's centre first; only the zoom gate
    (a square under MIN_SQUARE_PX) holds them back."""
    folder = str(tmp_path / "tex")
    names = _tile_textures(folder)
    assert len(names) > 160
    def folders(lat, lon):
        return [folder] if (lat, lon) == (53, -61) else []
    far = LIVE.squares(53, -61, 54, -60, 50, folders)       # 0.09° = 4 px
    assert far == {"squares": [], "tiles": [], "reason": "zoom"}
    near = LIVE.squares(53, -61, 54, -60, 3000, folders)
    assert len(near["squares"]) == len(names)
    assert {s["px"] for s in near["squares"]} == {64}         # all the file has
    centre = [((s["north"] + s["south"]) / 2 - 53.5) ** 2
              + ((s["west"] + s["east"]) / 2 + 60.5) ** 2 for s in near["squares"]]
    assert centre == sorted(centre)
    mid = LIVE.squares(53.4, -60.6, 53.6, -60.4, 600, folders)
    assert {s["px"] for s in mid["squares"]} == {64}
    assert all(s["east"] >= -60.6 and s["west"] <= -60.4 for s in mid["squares"])


def _mixed_tile(tmp_path):
    """A ZL16 square, two ZL18 squares on it and one ZL18 square with no
    ZL16 square under it (CYYR's tile holds 257 ZL16 + 40 ZL18)."""
    folder = str(tmp_path / "mixed")
    names = ["21216_21712_BI16.dds", "84864_86848_BI18.dds",
             "84880_86864_BI18.dds", "84864_86912_BI18.dds"]
    _tile_textures(folder, names=names)
    return lambda lat, lon: [folder] if (lat, lon) == (53, -61) else []


def test_a_finer_square_is_drawn_over_the_coarser_one_it_lies_on(tmp_path):
    """#2012: drawn nearest-first, a coarse square whose centre lay
    farther out was painted over the finer ones on it (at CYYR 18-26 of
    the 40 ZL18 squares, by where the view's centre lay).  The fetch order
    stays nearest-first; the draw order is coarse level first."""
    rows = LIVE.squares(53.35, -60.75, 53.45, -60.55, 3000,
                        _mixed_tile(tmp_path))["squares"]
    assert [r["zl"] for r in rows][0] == 18          # nearest is a ZL18
    assert 16 in [r["zl"] for r in rows][1:]         # ... before the ZL16
    drawn = LIVE.draw_order(rows)
    assert [r["zl"] for r in drawn] == [16, 18, 18, 18]
    assert [r["key"] for r in drawn if r["zl"] == 18] == [
        r["key"] for r in rows if r["zl"] == 18]     # nearest-first within


def test_zooming_out_never_opens_a_hole(tmp_path):
    """A square too small to see is left out only where a coarser
    installed square lies under it; one with nothing under it stays while
    its tile's coarsest squares do, and the tile goes as a whole."""
    folders = _mixed_tile(tmp_path)
    view = (53.35, -60.75, 53.45, -60.55)
    def names(ppd):
        return sorted(r["key"].split("/")[1]
                      for r in LIVE.squares(*view, ppd, folders)["squares"])
    assert len(names(3000)) == 4                     # all large enough
    assert names(300) == ["21216_21712_BI16.dds",    # ZL16 26 px, ZL18 7 px
                          "84864_86912_BI18.dds"]    # nothing under it
    far = LIVE.squares(*view, 100, folders)          # ZL16 9 px
    assert far["squares"] == [] and far["reason"] == "zoom"


@pytest.mark.parametrize("screen, tier, want", [
    (10, 4096, 32), (40, 4096, 64), (64, 4096, 64), (200, 4096, 256),
    (1500, 4096, 2048), (2100, 4096, 4096), (30000, 4096, 4096),
    (2100, 512, 512), (100, 0, 128)])
def test_the_mip_matches_the_squares_size_on_screen(screen, tier, want):
    """The level read is the square's on-screen size in device pixels,
    rounded up to a power of two, up to the installed width (a full-
    resolution square at the closest zoom: its whole 4096 px)."""
    assert LIVE.mip_px(screen, tier) == want


def test_a_retina_screen_reads_twice_the_pixels(tmp_path):
    folder = str(tmp_path / "t")
    _write(os.path.join(folder, "21216_21712_BI16.dds"), _dds(4096, 4096))
    def at(scale):
        got = LIVE.squares(53.38, -60.74, 53.44, -60.64, 6000,
                           lambda la, lo: [folder], scale=scale)["squares"]
        return got[0]["px"]
    assert (at(1.0), at(2.0)) == (1024, 2048)       # 0.088° x 6000 = 527 pt


def test_the_fetch_plan_is_coarse_first_then_finer():
    rows = [{"key": "a", "stamp": "1", "px": 1024},
            {"key": "b", "stamp": "1", "px": 32},
            {"key": "c", "stamp": "2", "px": 256},
            {"key": "d", "stamp": "1", "px": 256}]
    held = {"c": ("1", 4096), "d": ("1", 256)}.get
    plan = [(sq["key"], px) for sq, px in LIVE.fetch_plan(rows, held)]
    # a: nothing shown -> coarse, then its own size; b: small already;
    # c: an older image stays up, no coarse step; d: current.
    assert plan == [("a", LIVE.COARSE_MIP_PX), ("a", 1024), ("b", 32), ("c", 256)]


def test_the_byte_cache_keeps_the_most_recent_within_its_budget():
    cache = LIVE.ByteLRU(100)
    for i in range(10):
        cache.put(i, "v%d" % i, 30)
    assert cache.keys() == [7, 8, 9] and cache.bytes == 90
    cache.touch([7])
    cache.put(10, "v10", 30)
    assert cache.keys() == [9, 7, 10]
    assert cache.bytes <= 100
    cache.put("huge", "x", 1000)                      # the newest always stays
    assert cache.keys() == ["huge"] and cache.get("huge") == "x"
    cache.clear()
    assert len(cache) == 0 and cache.bytes == 0


def test_a_late_landed_square_is_stale_and_marked_tiles_listed(tmp_path):
    """A square whose file changed after X-Plane loaded its tile is
    ``stale`` (X-Plane still shows the earlier imagery: reload to see);
    an ``own`` tile lists no squares (X-Plane draws its own scenery
    there); every square of a ``reload`` tile is stale."""
    folder = str(tmp_path / "t")
    early, late = "21216_21712_BI16.dds", "21216_21728_BI16.dds"
    _tile_textures(folder, names=[early, late])
    for name, mtime in ((early, 1000.0), (late, 3000.0)):
        os.utime(os.path.join(folder, name), (mtime, mtime))
    def state(loaded_at, kind="ours"):
        return lambda lat, lon: ((kind, loaded_at) if (lat, lon) == (53, -61)
                                 else ("own", None))
    def stale(tile_state, late_keys=frozenset(), on_time=frozenset()):
        got = LIVE.squares(53, -61, 54, -59.5, 3000, lambda la, lo: [folder],
                           tile_state, late=late_keys, on_time=on_time)
        return {s["key"].split("/")[1]: s["stale"] for s in got["squares"]}, got["tiles"]
    marks, tiles = stale(state(2000.0))
    assert marks == {early: False, late: True}
    assert tiles == [{"lat": 53, "lon": -60, "state": "own"}]
    assert stale(state(None))[0] == {early: False, late: False}    # not loaded
    assert stale(state(2000.0, "reload"))[0] == {early: True, late: True}
    assert stale(state(None), frozenset({"+53-061/" + early}))[0] == {
        early: True, late: False}                                   # follow job's late
    assert stale(lambda la, lo: ("own", None))[0] == {}
    # #2246: landed by the follow job before X-Plane paged it in -- shown
    # sharp without a reload, so not stale; a DSF swap still is.
    on_time = frozenset({"+53-061/" + late})
    assert stale(state(2000.0), on_time=on_time)[0] == {early: False, late: False}
    assert stale(state(2000.0, "reload"), on_time=on_time)[0] == {
        early: True, late: True}


def test_the_first_folder_wins_and_partials_are_skipped(tmp_path):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    name = "21216_21712_BI16.dds"
    _tile_textures(a, names=[name])
    _tile_textures(b, names=[name, "21216_21728_BI16.dds"])
    _write(os.path.join(b, DDS.partial_name(os.path.join(b, "21216_21744_BI16.dds"))
                        .rsplit(os.sep, 1)[-1]), b"x")
    got = LIVE.squares(53, -61, 54, -60, 3000, lambda la, lo: LIVE.existing_dirs([a, b, a]))
    paths = {s["key"].split("/")[1]: s["path"] for s in got["squares"]}
    assert sorted(paths) == [name, "21216_21728_BI16.dds"]
    assert paths[name] == os.path.join(a, name)


def test_only_the_photo_x_plane_draws_is_listed(tmp_path):
    """A rebuild with another source leaves the old source's textures in
    the World pack; the terrain files say which one X-Plane draws."""
    tile = WP.tile_name(53, -61)
    folder = os.path.join(str(tmp_path), "textures", tile)
    new, old, zone = ("21216_21712_BI16.dds", "21216_21712_GO216.dds",
                      "21216_21728_GO216.dds")
    _tile_textures(folder, names=[new, old, zone])
    for name in (old, zone):               # newer, and still not drawn
        os.utime(os.path.join(folder, name), (2e9, 2e9))

    def listed():
        got = LIVE.squares(53, -61, 54, -60, 3000, lambda la, lo: [folder])
        return sorted(s["key"].split("/")[1] for s in got["squares"])

    assert listed() == sorted([old, zone])           # no terrain file: the newest
    for ter in (new[:-4] + ".ter", new[:-4] + "_sea_overlay.ter", "cliff_base.ter"):
        _write(os.path.join(str(tmp_path), "terrain", tile, ter), b"A")
    assert listed() == [new]


def test_an_overlay_terrain_file_alone_names_its_texture(tmp_path):
    tile = WP.tile_name(53, -61)
    folder = os.path.join(str(tmp_path), "textures", tile)
    _tile_textures(folder, names=["21216_21712_BI16.dds"])
    _write(os.path.join(str(tmp_path), "terrain", tile,
                        "21216_21712_BI16_water_overlay.ter"), b"A")
    got = LIVE.squares(53, -61, 54, -60, 3000, lambda la, lo: [folder])
    assert len(got["squares"]) == 1


def test_a_landed_tier_changes_the_stamp(tmp_path):
    folder = str(tmp_path / "t")
    name = _tile_textures(folder, names=["21216_21712_BI16.dds"])[0]
    def listed():
        return LIVE.squares(53, -61, 54, -60, 3000, lambda la, lo: [folder])["squares"][0]
    before = listed()["stamp"]
    path = os.path.join(folder, name)
    _write(path, _dds(256, 256))                     # a finer tier lands
    os.utime(path, ns=(1, os.stat(path).st_mtime_ns + 5_000_000_000))
    assert listed()["stamp"] != before


# ─── the commands ──────────────────────────────────────────────────────────
def test_folders_are_where_x_plane_reads_them(tmp_path):
    scenery = tmp_path / "Custom Scenery"
    tile = WP.tile_name(53, -61)
    own = scenery / ("zOrtho4XP_" + tile) / "textures"
    world = scenery / WP.PACK_NAME / "textures" / tile
    ondemand = tmp_path / "Tiles" / ("zOrtho4XP_" + tile) / "textures"
    for folder in (own, world, ondemand):
        folder.mkdir(parents=True)
    conn = INDEX.open_index(str(tmp_path / "index.sqlite"))
    INDEX.upsert(conn, {"tile": tile, "name": "21216_21712_BI16.dds",
                        "build_dir": str(ondemand.parent)})
    folders = CMD.tile_folders(str(scenery), conn)(53, -61)
    assert folders == [str(ondemand), str(world), str(own)]
    assert CMD.tile_folders(str(scenery), None)(53, -61) == [str(world), str(own)]
    assert CMD.tile_folders("", None)(53, -61) == []


def _dsf(path, size=2048) -> str:
    """A stand-in tile DSF (not a placeholder: none of its bytes say so)."""
    return _write(path, b"XPLNEDSF" + b"\0" * size)


def test_the_commands_answer_end_to_end(tmp_path, monkeypatch):
    from o4_engine import live_preview_witness as WITNESS
    scenery = tmp_path / "cs"
    pack = scenery / ("zOrtho4XP_" + WP.tile_name(53, -61))
    _tile_textures(str(pack / "textures"), names=["21216_21712_BI16.dds"])
    _dsf(str(pack / WP.dsf_relpath(53, -61)))
    monkeypatch.setattr(INDEX, "index_path", lambda *a: str(tmp_path / "none.sqlite"))
    monkeypatch.setattr(WITNESS, "_xplane_running", lambda *a: False)
    reply = CMD.live_preview_squares(53.3, -60.8, 53.5, -60.6, 2000,
                                     scenery_dir=str(scenery))
    (square,) = reply["squares"]
    assert not square["stale"] and reply["tiles"] == []
    assert not os.path.exists(tmp_path / "none.sqlite")   # never created
    mip = CMD.live_preview_mip(square["path"], square["px"])
    assert mip["format"] == "jpeg" and mip["width"] == 64
    away = CMD.live_preview_squares(52.3, -60.8, 52.5, -60.6, 2000,
                                    scenery_dir=str(scenery))
    assert away["squares"] == [] and away["tiles"] == [
        {"lat": 52, "lon": -61, "state": "own"}]          # X-Plane's own


def _log(folder, started, lines) -> None:
    rows = ["Log.txt for X-Plane 12.4.4", "X-Plane Started on %s" % started]
    rows += ["%d:%02d:%06.3f I/SCN: DSF load time: 100 for file Custom Scenery/"
             "%s/Earth nav data/%s (%d tris, 0 skipped for 0.0 m^2)"
             % (t // 3600, t % 3600 // 60, t % 60, pack,
                WP.dsf_relpath(lat, lon).split(os.sep, 1)[1].replace(os.sep, "/"), tris)
             for t, pack, lat, lon, tris in lines]
    _write(os.path.join(folder, "Log.txt"), ("\n".join(rows) + "\n").encode())


def test_x_planes_log_says_which_tiles_need_a_reload(tmp_path):
    """While X-Plane runs, its ``Log.txt`` dates each tile's load: a tile
    whose DSF was swapped in after it (a placeholder X-Plane loaded that is
    a tile now) is ``reload``; one loaded after its DSF, ``ours`` with the
    load time (its squares newer than that are stale); one not loaded yet,
    ``ours`` unmarked; a placeholder or nothing, ``own``."""
    import time as TIME

    from o4_engine import live_preview_witness as WITNESS
    xplane = tmp_path / "X-Plane"
    scenery = xplane / "Custom Scenery"
    world = scenery / WP.PACK_NAME
    started = TIME.time() - 600
    stamp = TIME.strftime("%a %b %d %H:%M:%S %Y", TIME.localtime(started))
    for lat, lon in ((53, -61), (53, -60), (52, -61)):
        _dsf(str(world / WP.dsf_relpath(lat, lon)))
    WP.write_placeholder(str(world), 52, -60)
    # (53, -61) loads after its DSF was written (t = +700 s, in the
    # future of this test); (53, -60) loaded at +10 s, its DSF since.
    _log(str(xplane), stamp, [(700.0, WP.PACK_NAME, 53, -61, 5000),
                              (10.0, WP.PACK_NAME, 53, -60, 0)])
    state = WITNESS.tile_state(str(scenery), running=True,
                               log=WITNESS.xplane_log(str(xplane)))
    got = {t: state(*t) for t in ((53, -61), (53, -60), (52, -61), (52, -60), (51, -61))}
    loaded_at = got[(53, -61)][1]
    assert abs(loaded_at - (started + 700.0)) < 1.5
    assert got[(53, -61)] == ("ours", loaded_at)
    assert got[(53, -60)][0] == "reload"                    # swapped in since
    assert got[(52, -61)] == ("ours", None)                 # not loaded yet
    assert got[(52, -60)] == ("own", None) and got[(51, -61)] == ("own", None)
    quiet = WITNESS.tile_state(str(scenery), running=False)
    assert quiet(53, -60) == ("ours", None)                 # X-Plane not running
    assert WITNESS.tile_state("", running=True)(53, -60) == ("ours", None)


def test_the_follow_jobs_late_landings_stand_in_without_a_log(tmp_path, monkeypatch):
    from o4_engine import imagery_commands as IMC
    from o4_engine import live_preview_witness as WITNESS
    from o4_engine import reload_offer as RELOAD
    job = type("Job", (), {"landings": [
        {"square": "+53-061/a.dds", "late": True},
        {"square": "+53-061/b.dds", "late": False}]})()
    monkeypatch.setitem(IMC._FOLLOW, "job", job)
    monkeypatch.setitem(RELOAD._STATE, "offer", "imagery")
    scenery = str(tmp_path / "cs")
    assert WITNESS.late_keys(scenery, running=True, log=(None, {})) == {"+53-061/a.dds"}
    assert WITNESS.late_keys(scenery, running=True, log=(1.0, {})) == frozenset()
    assert WITNESS.late_keys(scenery, running=False) == frozenset()
    monkeypatch.setitem(RELOAD._STATE, "offer", "")          # reloaded since
    assert WITNESS.late_keys(scenery, running=True, log=(None, {})) == frozenset()
    # #2246: the on-time landings, whatever the log or the offer; a square
    # that also landed late is not one.
    assert WITNESS.on_time_keys(running=True) == {"+53-061/b.dds"}
    assert WITNESS.on_time_keys(running=False) == frozenset()
    job.landings.append({"square": "+53-061/b.dds", "late": True})
    assert WITNESS.on_time_keys(running=True) == frozenset()


def test_a_fine_level_is_read_off_the_command_loop(tmp_path, monkeypatch):
    """A level above INLINE_MIP_PX replies ``pending`` and a worker reads
    it; the next ask is served from the cache.  A small one, or
    ``wait=True``, is read at once.  A queued level nobody asks for again
    is dropped unread."""
    import time as TIME

    from o4_engine import live_preview_mips as MIPS
    monkeypatch.setattr(MIPS, "_CACHE", LIVE.ByteLRU(MIPS.CACHE_MB << 20))
    path = _write(tmp_path / "big.dds", _dds(2048, 2048))
    assert CMD.live_preview_mip(path, 256)["width"] == 256         # inline
    assert CMD.live_preview_mip(path, 2048) == {"pending": True}
    deadline = TIME.monotonic() + 10
    reply = {"pending": True}
    while reply.get("pending") and TIME.monotonic() < deadline:
        TIME.sleep(0.02)
        reply = CMD.live_preview_mip(path, 2048)
    assert reply["width"] == 2048, "TIMED_OUT"
    other = _write(tmp_path / "other.dds", _dds(1024, 1024))
    assert CMD.live_preview_mip(other, 1024, wait=True)["width"] == 1024
    with MIPS._LOCK:
        MIPS._QUEUE[("gone", 0, 0, 1024)] = TIME.monotonic() - MIPS.ASK_TTL_S - 1
        assert MIPS._next() is None and not MIPS._QUEUE


def test_a_texture_that_fails_on_the_worker_says_so_once(tmp_path, monkeypatch):
    import time as TIME

    from o4_engine import live_preview_mips as MIPS
    monkeypatch.setattr(MIPS, "_CACHE", LIVE.ByteLRU(MIPS.CACHE_MB << 20))
    data = _dds(2048, 2048)
    path = _write(tmp_path / "cut.dds", data[:DDS.level_offset(2048, 2048, "bc1", 0) + 99])
    assert CMD.live_preview_mip(path, 2048) == {"pending": True}
    deadline = TIME.monotonic() + 10
    while TIME.monotonic() < deadline:
        TIME.sleep(0.02)
        try:
            CMD.live_preview_mip(path, 2048)
        except ValueError:
            break
    else:
        raise AssertionError("TIMED_OUT")
    assert CMD.live_preview_mip(path, 2048) == {"pending": True}   # asked again


def test_the_mac_apps_fixture_is_the_engines_reply(tmp_path):
    """``fixtures/live_preview_reply.json`` (decoded by the Mac app's
    ``LivePreviewWireTests``) carries the fields the engine replies, and
    the Mac app keeps as many images as the rule says."""
    import json
    from pathlib import Path
    here = Path(__file__).resolve().parent
    fixture = json.loads((here / "fixtures" / "live_preview_reply.json")
                         .read_text(encoding="utf-8"))
    folder = str(tmp_path / "t")
    _tile_textures(folder, names=["21216_21712_BI16.dds"])
    reply = LIVE.squares(53, -61, 54, -59.5, 3000, lambda la, lo: [folder],
                         lambda la, lo: ("own", None) if lo == -60 else ("ours", None))
    assert set(fixture) == set(reply)
    assert set(fixture["squares"][0]) == set(reply["squares"][0])
    assert set(fixture["tiles"][0]) == set(reply["tiles"][0])
    swift = (here.parents[1] / "Sources" / "SceneryKit" / "LivePreviewWire.swift"
             ).read_text(encoding="utf-8")
    assert "public static var limitMB: Int { %d }" % LIVE.APP_CACHE_MB in swift
    assert "static var coarsePx: Int { %d }" % LIVE.COARSE_MIP_PX in swift


def test_the_preview_words_are_the_same_in_both_apps():
    """``O4_Live_Preview_Text`` and ``LivePreviewText.swift`` agree."""
    import re
    from pathlib import Path

    import O4_Live_Preview_Text as TEXT
    swift = (Path(__file__).resolve().parents[2] / "Sources" / "SceneryKit"
             / "LivePreviewText.swift").read_text(encoding="utf-8")
    assert 'reloadLabel = "%s"' % TEXT.RELOAD_LABEL in swift
    # RULINGS 2026-11-13a: an ``own`` tile carries no words in either app
    assert "ownLabel" not in swift and not hasattr(TEXT, "OWN_LABEL")
    assert [k for k, _v in TEXT.LEGEND] == ["reload"]
    rows = re.findall(r'\("(\w+)", "([^"]+)"\)', swift)
    assert rows == [(k, v) for k, v in TEXT.LEGEND if k == "reload"]
    colours = dict((k, tuple(map(int, rgb.split(", ")))) for k, rgb in
                   re.findall(r'"(\w+)": \((\d+, \d+, \d+)\)', swift))
    assert colours == TEXT.MARK_COLORS


def test_the_commands_are_in_the_table_and_the_hello():
    import inspect

    from o4_engine import jsonl
    assert "**live_preview_handlers()" in inspect.getsource(jsonl._build_handlers)
    assert set(CMD.live_preview_handlers()) == {"live_preview_squares",
                                                "live_preview_mip"}
    assert "live_preview" in EV.CAPABILITIES


def test_each_square_says_its_installed_tier(tmp_path):
    """#2020: a square carries the installed file's width, and ``sharp``
    at full resolution, so the map marks what X-Plane draws sharp."""
    import O4_DDS_Tiers as TIERS
    folder = str(tmp_path / "t")
    quick, full = "21216_21712_BI16.dds", "21216_21728_BI16.dds"
    _tile_textures(folder, names=[quick])
    _write(os.path.join(folder, full), _dds(TIERS.FULL_WIDTH, 8))
    got = {s["key"].split("/")[1]: s for s in LIVE.squares(
        53, -61, 54, -60, 3000, lambda la, lo: [folder])["squares"]}
    assert (got[quick]["tier_px"], got[quick]["sharp"]) == (64, False)
    assert (got[full]["tier_px"], got[full]["sharp"]) == (TIERS.FULL_WIDTH, True)
