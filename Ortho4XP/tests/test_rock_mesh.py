"""The coast's rocks in the mesh (#2358;
docs/specs/lidar-shoreline-spec.md section 7): synthetic rocks on a small
working grid, real rasters on disk, no network."""

from __future__ import annotations

import inspect
import json
import os
import sys
import types

import numpy
import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)

import O4_Coast_Rocks as ROCKS  # noqa: E402
import O4_Geo_Utils as GEO  # noqa: E402
import O4_Lidar_Shoreline as LS  # noqa: E402
import O4_Rock_Mesh as RM  # noqa: E402
import O4_Vector_Utils as VECT  # noqa: E402
from shapely import geometry  # noqa: E402

(LAT, LON) = (10, 20)
POSTING = 0.02 / 400                                 # about 5.5 m
MX = GEO.lon_to_m(LAT + 0.5)
MY = GEO.lat_to_m
CENTRE = (0.0103, 0.0097)


def _tile(limit_tris=4.5):
    from O4_DEM_Utils import DEM

    dem = types.SimpleNamespace(
        x0=0.0, y0=0.0, x1=0.02, y1=0.02, nxdem=401, nydem=401,
        nodata=-32768,
        alt_dem=numpy.zeros((401, 401), dtype=numpy.float32))
    dem.alt_vec = types.MethodType(DEM.alt_vec_baked, dem)
    return types.SimpleNamespace(lat=LAT, lon=LON, dem=dem,
                                 limit_tris=limit_tris)


def _cone(x, y, top=30.0, slope=1.0):
    """The rock: a cone, at tile-relative degrees."""
    return top - slope * numpy.hypot((x - CENTRE[0]) * MX,
                                     (y - CENTRE[1]) * MY)


def _ring(radius_m):
    angle = numpy.linspace(0.0, 2.0 * numpy.pi, 25)[:-1]
    return geometry.Polygon(numpy.column_stack((
        CENTRE[0] + radius_m / MX * numpy.cos(angle),
        CENTRE[1] + radius_m / MY * numpy.sin(angle))))


def _raster(path, step_m, heights):
    """A lidar cell around the rock: ``heights(x, y)`` tile-relative."""
    from osgeo import gdal, osr

    step = step_m / MY
    n = int(round(160.0 / step_m))
    (west, north) = (CENTRE[0] - 0.5 * n * step, CENTRE[1] + 0.5 * n * step)
    (x, y) = numpy.meshgrid(west + step * (numpy.arange(n) + 0.5),
                            north - step * (numpy.arange(n) + 0.5))
    data = gdal.GetDriverByName("GTiff").Create(
        str(path), n, n, 1, gdal.GDT_Float32)
    data.SetGeoTransform((LON + west, step, 0.0, LAT + north, 0.0, -step))
    frame = osr.SpatialReference()
    frame.ImportFromEPSG(4326)
    data.SetProjection(frame.ExportToWkt())
    data.GetRasterBand(1).SetNoDataValue(-32768.0)
    data.GetRasterBand(1).WriteArray(heights(x, y).astype(numpy.float32))
    return str(path)


def _lidar(path, box=(LON, LAT, LON + 1, LAT + 1)):
    return (path, box)


def _shore(ring):
    vector_map = VECT.Vector_Map()
    vector_map.insert_way(numpy.array(
        [[x, y, 0.0] for (x, y) in ring.exterior.coords]), "SEA", True)
    return vector_map


def _inserted(tile, ring, **given):
    vector_map = _shore(ring)
    before = set(vector_map.dico_nodes)
    edges = dict(vector_map.dico_edges)
    answer = RM.insert_points(vector_map, tile, [ring], **given)
    assert vector_map.dico_edges == edges            # free nodes, no edge
    points = {xy: vector_map.data_nodes[vector_map.dico_nodes[xy]]
              for xy in set(vector_map.dico_nodes) - before}
    assert len(points) == answer[0]
    return (*answer, points)


def test_the_points_carry_the_lidar_not_the_raster(tmp_path):
    pytest.importorskip("osgeo")
    tile = _tile()
    lidar = [_lidar(_raster(tmp_path / "cell.tif", 1.0, _cone))]
    ring = _ring(25.0)
    (count, added, spacing, rows, points) = _inserted(tile, ring, lidar=lidar)
    assert spacing == 2.0 and count > ring.area * MX * MY / 4.0 * 0.85
    assert added == count - RM.insert_points(
        _shore(ring), _tile(limit_tris=0.01), [ring])[0]
    for (x, y), z in points.items():
        assert (x, y) == (round(x, 9), round(y, 9))
        assert ring.contains(geometry.Point(x, y))
        assert z == pytest.approx(_cone(x, y), abs=0.35)
    assert not tile.dem.alt_dem.any()                # the raster stands


def test_the_finest_held_answers_and_fills_its_holes_from_the_next(tmp_path):
    pytest.importorskip("osgeo")

    def half(x, y):
        return numpy.where(x < CENTRE[0], _cone(x, y), -32768.0)

    lidar = [_lidar(_raster(tmp_path / "coarse.tif", 5.0,
                            lambda x, y: numpy.full_like(x, 7.0))),
             _lidar(_raster(tmp_path / "fine.tif", 1.0, half))]
    (*_, points) = _inserted(_tile(), _ring(25.0), lidar=lidar)
    for (x, y), z in points.items():
        if x < CENTRE[0] - 2.0 / MX:
            assert z == pytest.approx(_cone(x, y), abs=0.35)
        elif x > CENTRE[0] + 2.0 / MX:
            assert z == pytest.approx(7.0)
    # one that cannot be read is no answer
    (*_, points) = _inserted(_tile(), _ring(25.0), lidar=[
        *lidar, _lidar(str(tmp_path / "missing.tif"))])
    assert max(points.values()) > 25.0


def test_what_is_held_and_sets_the_shore(tmp_path, monkeypatch):
    """Every raster of the band's folder the shoreline believes, used by
    this build's band or not; never a surface model, never 10 m."""
    pytest.importorskip("osgeo")
    import O4_Airport_Elevation_Insets as INSETS
    import O4_File_Names as FNAMES

    for (name, step) in (("cell_00_00_lidar_1m.tif", 1.0),
                         ("cell_00_00_lidar_5m.tif", 5.0),
                         ("cell_00_00_lidar_10m.tif", 10.0),
                         ("cell_00_00_dsm_1m.tif", 1.0),
                         ("cell_00_00_unknown_1m.tif", 1.0)):
        _raster(tmp_path / name, step, _cone)
    (tmp_path / "cell_00_00_lidar_2m.tif").write_bytes(b"not a raster")
    monkeypatch.setattr(FNAMES, "coastline_band_directory",
                        lambda lat, lon: str(tmp_path))
    monkeypatch.setattr(INSETS, "elevation_providers_dict", {
        "LIDAR": {}, "DSM": {INSETS.STEREO_SURFACE_MODEL: True}})
    assert [os.path.basename(path) for (path, _box) in
            LS._held_lidar(_tile())] == ["cell_00_00_lidar_5m.tif",
                                         "cell_00_00_lidar_1m.tif"]
    monkeypatch.setattr(FNAMES, "coastline_band_directory",
                        lambda lat, lon: str(tmp_path / "none"))
    assert LS._held_lidar(_tile()) == []


def test_a_hole_takes_the_survey_itself(tmp_path):
    pytest.importorskip("osgeo")
    survey = _raster(tmp_path / "survey.tif", 10.0, _cone)
    size = 40
    step = 3.0 / MY
    (west, north) = (LON + CENTRE[0] - 20 * step, LAT + CENTRE[1] + 20 * step)
    fill = ROCKS.packed_fill(
        numpy.full((size, size), 9.0), numpy.ones((size, size), dtype=bool),
        (slice(0, size), slice(0, size)),
        (west, step, 0.0, north, 0.0, -step))
    (*_, points) = _inserted(_tile(), _ring(25.0), fills=[fill],
                             survey=[survey])
    for (x, y), z in points.items():
        assert z == pytest.approx(_cone(x, y), abs=8.0)
    assert max(points.values()) > 22.0
    # unreadable: the product's own record of it
    (*_, points) = _inserted(_tile(), _ring(25.0), fills=[fill])
    assert list(points.values()) == pytest.approx([9.0] * len(points))


def test_a_tall_small_rock_keeps_its_top(tmp_path):
    """8 m across, 15 m high: every corner on the shore is sea level, so
    the top is in the points just inside the ring."""
    pytest.importorskip("osgeo")

    def stack(x, y):
        return _cone(x, y, top=15.0, slope=3.0)

    lidar = [_lidar(_raster(tmp_path / "cell.tif", 1.0, stack))]
    (*_, points) = _inserted(_tile(), _ring(4.0), lidar=lidar)
    assert max(points.values()) > 11.0
    assert min(numpy.hypot((x - CENTRE[0]) * MX, (y - CENTRE[1]) * MY)
               for (x, y) in points) < 1.5


def test_the_points_keep_clear_of_edges_and_of_the_patch():
    tile = _tile()
    ring = geometry.box(0.005, 0.005, 0.0055, 0.0055)
    for limit in (4.5, 0.01):
        vector_map = VECT.Vector_Map()
        line = 0.0052 + 0.3 * POSTING
        vector_map.insert_way(numpy.array([[line, 0.0, 0.0],
                                           [line, 0.02, 0.0]]), "DUMMY", True)
        half = geometry.box(0.0, 0.0, 1.0, 0.00523)
        before = set(vector_map.dico_nodes)
        tile.limit_tris = limit
        (_, _, spacing, _) = RM.insert_points(vector_map, tile, [ring],
                                              taken=half)
        clear = 0.5 if spacing else 0.5 * POSTING * MX
        added = set(vector_map.dico_nodes) - before
        assert added and all(
            abs(x - line) * MX > clear - 1e-3 and y > 0.00523
            for (x, y) in added)


def test_the_working_grids_own_nodes_are_todays():
    """Without room for a finer lattice: the grid's nodes at the grid's
    heights, no height of their own for the mesh step."""
    tile = _tile(limit_tris=0.01)
    tile.dem.alt_dem[:] = numpy.arange(401)[None, :]
    ring = geometry.box(10.1 * POSTING, 10.1 * POSTING,
                        15.9 * POSTING, 15.9 * POSTING)
    (count, added, spacing, rows, points) = _inserted(tile, ring)
    assert (count, added, spacing, rows) == (25, 0, None, [])
    for (x, _y), z in points.items():
        assert z == pytest.approx(x / POSTING, abs=1e-3)
    assert _inserted(tile, geometry.box(0.0, 0.0, 1e-6, 1e-6))[0] == 0


def test_the_lattice_degrades_by_the_cap_alone():
    """2 m, 3 m, the grid's own: what the rocks add stays within their
    share, and the mesher keeps its floor however many nodes there are."""
    (vertices, floor) = RM.vertex_budget(4.5)
    share = int(RM.SHARE * vertices)
    assert RM._affordable(1000 + share, 1000, 0, 4.5)
    assert not RM._affordable(1002 + share, 1000, 0, 4.5)
    full = int(vertices - floor) - 1000
    assert RM._affordable(1000, 1000, full, 4.5)
    assert not RM._affordable(1002, 1000, full + 1, 4.5)
    ring = _ring(120.0)
    seen = []
    for limit in (4.5, 1.2, 1.0, 0.6):
        (count, added, spacing, _, _) = _inserted(_tile(limit), ring)
        (again, *_) = _inserted(_tile(limit), ring)
        assert count == again
        assert added <= RM.SHARE * RM.vertex_budget(limit)[0]
        seen.append(spacing)
    assert seen == sorted(seen, key=lambda s: s or 99.0)
    assert seen[0] == 2.0 and seen[-1] is None


def test_the_triangle_cap_reads_as_it_did():
    assert RM.vertex_budget(4.5) == (4.5e6 / 1.9, 5e5)
    for wrong in (None, "x", 0, -1, 50):
        assert RM.vertex_budget(wrong)[0] == 5e6 / 1.9


def _record(tmp_path, tile, ring, lidar):
    (_, added, _, rows, points) = _inserted(tile, ring, lidar=lidar)
    path = str(tmp_path / "rocks.json")
    RM.write(path, rows, added)
    return path, added, points


def test_every_vertex_inside_takes_the_rocks_height_and_slope(tmp_path):
    """The lattice's own points exactly, the mesher's between them; the
    raster's height everywhere else."""
    pytest.importorskip("osgeo")
    lidar = [_lidar(_raster(tmp_path / "cell.tif", 1.0, _cone))]
    ring = _ring(25.0)
    (path, added, points) = _record(tmp_path, _tile(), ring, lidar)
    assert RM.read(path)["added"] == added
    free = [(CENTRE[0] + 0.77 * k / MX, CENTRE[1] + 1.3 * k / MY)
            for k in range(-12, 13)]
    outside = [(CENTRE[0] + 26.0 / MX, CENTRE[1]), (0.5, 0.5)]
    xy = numpy.array([*points, *free, *outside])
    vertices = numpy.column_stack(
        (xy, numpy.full(len(xy), 1.5), numpy.zeros((len(xy), 3)))).ravel()
    before = vertices.copy()
    given = RM.apply_heights(path, _tile(), vertices)
    assert given == len(points) + len(free)
    table = vertices.reshape(-1, 6)
    assert table[:len(points), 2] == pytest.approx(list(points.values()),
                                                   abs=1e-4)
    (x, y) = xy[len(points):-2].T
    assert table[len(points):-2, 2] == pytest.approx(_cone(x, y), abs=1.5)
    assert (table[-2:] == before.reshape(-1, 6)[-2:]).all()
    # on the cone's east flank the ground falls eastward at 45 degrees
    east = numpy.flatnonzero((xy[:, 0] > CENTRE[0] + 8.0 / MX) & (
        abs(xy[:, 1] - CENTRE[1]) < 1.5 / MY))
    east = east[east < len(points)]
    assert len(east)
    assert table[east, 3] == pytest.approx(0.707, abs=0.05)
    assert table[east, 4] == pytest.approx(0.0, abs=0.2)


def test_a_tile_without_a_rock_is_untouched(tmp_path):
    path = str(tmp_path / "rocks.json")
    vertices = numpy.arange(24, dtype=float)
    before = vertices.tobytes()
    assert RM.apply_heights(path, _tile(), vertices) == 0
    assert RM.read(path)["added"] == 0
    assert vertices.tobytes() == before
    RM.write(path, None)
    assert not os.path.exists(path)
    RM.write(path, [], 0)                            # rings at the grid's own
    assert json.loads(open(path, encoding="utf-8").read())["rows"] == []
    assert RM.apply_heights(path, _tile(), vertices) == 0
    RM.write(path, None)                             # the rock is gone
    assert not os.path.exists(path)


def test_ground_a_later_authority_wrote_keeps_its_height(tmp_path):
    pytest.importorskip("osgeo")
    lidar = [_lidar(_raster(tmp_path / "cell.tif", 1.0, _cone))]
    tile = _tile()
    ring = _ring(25.0)
    tile._rock_ground = RM.ground_below(tile.dem, [ring])
    (row, col) = (int(round((0.02 - CENTRE[1]) / POSTING)),
                  int(round(CENTRE[0] / POSTING)))
    tile.dem.alt_dem[row, col:] = 4.0                # an inset, a cut
    (*_, points) = _inserted(tile, ring, lidar=lidar)
    kept = [(x, y) for (x, y), z in points.items()
            if abs(z - _cone(x, y)) > 1.0]
    assert kept and all(
        abs(y - (0.02 - row * POSTING)) < POSTING * 1.01
        and x > (col - 1) * POSTING for (x, y) in kept)
    assert len(kept) < 0.5 * len(points)


def test_the_mesh_step_gives_them_first_and_pays_for_them_itself():
    """Before any authority that writes a vertex, so water, patches, cuts
    and road banks speak after; the airports' Steiner points are theirs."""
    import O4_Mesh_Utils as MESH

    post = inspect.getsource(MESH.post_process_nodes_altitudes)
    assert post.index("ROCK_MESH.apply_heights(") < min(
        post.index(later) for later in (
            "unfill_water(", "Smoothing inland water", "interp_alt_tris:",
            "road_bank_values(", "TERRAIN_CUT.hold("))
    build = inspect.getsource(MESH.build_mesh)
    assert "max_vertices - (input_nodes - added)" in build


def test_the_mesh_step_is_stale_when_the_heights_move(tmp_path, monkeypatch):
    """A tile with a rock keys the record and the cap; one without keeps
    the rows it had."""
    import O4_File_Names as FNAMES
    import O4_Step_Reuse as REUSE

    path = str(tmp_path / "rocks.json")
    monkeypatch.setattr(FNAMES, "rock_heights_file", lambda tile: path)
    source = inspect.getsource(REUSE._inputs)
    assert 'inputs["rock_points"]' in source and "limit_tris" in source
    tile = types.SimpleNamespace(lat=LAT, lon=LON, build_dir=str(tmp_path),
                                 iterate=0)
    assert path not in REUSE._output_files(tile, "vector")
    RM.write(path, [], 0)
    assert path in REUSE._output_files(tile, "vector")
    assert path in REUSE.bundle_absent_outputs(tile)
