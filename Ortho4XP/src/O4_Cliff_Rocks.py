"""The rocks in the sea the photo does not show (#2358, RULINGS 2026-12-01c
(1): "use textures for rocks when photos show only water").

A rock of this build's shoreline product (a ring, spec lidar-shoreline
section 6) is drawn in the landclass textures over its whole surface when
its photo cannot be told from the sea round it.  Two comparisons, both on
the photo at the texture's own zoom (never a coarser placeholder):

* it is no brighter than the sea: the 90th percentile of the luma inside
  the ring is at or below the sea's, within the shoreline's reach of it;
* it has no lit and dark parts of its own: its 10th percentile is above
  ``O4_Cliff_Shade.LIT_FRACTION`` of its 90th.  Surf makes the sea round a
  rock bright, so a dark rock the photo shows well can pass the first.

A rock whose photo is not held or unreadable keeps the photo and is named
in the log.  What is drawn is an opacity per mesh node
(:func:`rock_alpha`) that joins the carried opacity of the cliff overlay
(``O4_Cliff_DSF``); its bands choose base, hill or cliff by slope.
"""
from __future__ import annotations

import functools

import numpy
import O4_Cliff_Shade as SHADE
import O4_Coast_Rocks as COAST
import O4_Geo_Utils as GEO
import O4_Lidar_Shoreline as LIDAR_SHORE
import O4_UI_Utils as UI

__all__ = ["inside_ring", "photoless_rocks", "rock_alpha",
           "shows_only_water"]

#: The photo inside a ring and round it is compared by these percentiles.
DARK_PERCENTILE, BRIGHT_PERCENTILE = 10.0, 90.0


def inside_ring(ring, xy):
    """(n,) bool: the tile-relative points ``xy`` inside ``ring``."""
    import shapely
    (west, south, east, north) = ring.bounds
    box = numpy.flatnonzero((xy[:, 0] >= west) & (xy[:, 0] <= east)
                            & (xy[:, 1] >= south) & (xy[:, 1] <= north))
    inside = numpy.zeros(len(xy), dtype=bool)
    inside[box] = shapely.contains_xy(ring, xy[box, 0], xy[box, 1])
    return inside


def shows_only_water(rock, sea):
    """Can the photo of a rock not be told from the sea's?  ``rock`` and
    ``sea``: the luma of the pixels inside the ring and round it."""
    (dark, bright) = numpy.percentile(
        rock, (DARK_PERCENTILE, BRIGHT_PERCENTILE))
    return bool(bright <= numpy.percentile(sea, BRIGHT_PERCENTILE)
                and dark > SHADE.LIT_FRACTION * bright)


class _Window:
    """The photo pixels round one ring: a grid ``(x, y)`` of tile-relative
    points one photo pixel apart, reaching the shoreline's REACH_M out."""

    def __init__(self, ring, tile, zoomlevel):
        self.ring, self.tile = ring, tile
        (west, south, east, north) = ring.bounds
        lat = tile.lat + 0.5 * (south + north)
        self.m = numpy.array((GEO.lon_to_m(lat), GEO.lat_to_m))
        (dx, dy) = GEO.webmercator_pixel_size(lat, zoomlevel) / self.m
        (pad_x, pad_y) = LIDAR_SHORE.REACH_M / self.m
        self.cols = numpy.arange(west - pad_x, east + pad_x, dx)
        self.rows = numpy.arange(north + pad_y, south - pad_y, -dy)
        (x, y) = numpy.meshgrid(self.cols, self.rows)
        self.points = numpy.stack((x.ravel(), y.ravel()), 1)
        self.rock = inside_ring(ring, self.points)

    def _filled(self, triangles):
        """(n,) bool: the points on ``triangles`` ((k, 3, 2) degrees)."""
        from PIL import Image, ImageDraw
        image = Image.new("1", (len(self.cols), len(self.rows)))
        draw = ImageDraw.Draw(image)
        scale = (self.cols[1] - self.cols[0], self.rows[1] - self.rows[0])
        for corners in (triangles - (self.cols[0], self.rows[0])) / scale:
            draw.polygon([tuple(c) for c in corners.tolist()], fill=1)
        return numpy.array(image).ravel()

    def sea(self, product, water):
        """(n,) bool: the sea round the rock -- the mesh's water and the
        flat shelf the shoreline draws as land -- within REACH_M of it and
        on no rock.  ``water``: the mesh's (k, 3, 2) water triangles."""
        import shapely
        box = shapely.box(self.cols[0], self.rows[-1],
                          self.cols[-1], self.rows[0])
        (low, high) = (water.min(1), water.max(1))
        near = ((high >= (self.cols[0], self.rows[-1])).all(1)
                & (low <= (self.cols[-1], self.rows[0])).all(1))
        sea = self._filled(water[near])
        shelf = shapely.clip_by_rect(product["to_land"], *box.bounds)
        sea |= shapely.contains_xy(shelf, self.points)
        for ring in product["rings"]:
            if ring.intersects(box):
                sea &= ~inside_ring(ring, self.points)
        metres = shapely.transform(self.ring, lambda c: c * self.m)
        shapely.prepare(metres)
        return sea & shapely.dwithin(
            metres, shapely.points(self.points * self.m),
            LIDAR_SHORE.REACH_M)

    def luma(self, dico_customzl, mesh_zl, read):
        """The photo's luma at each point; NaN where it is not read."""
        lonlat = self.points + (self.tile.lon, self.tile.lat)
        til_x = [GEO.wgs84_to_orthogrid(self.tile.lat, lon, mesh_zl)[0]
                 for lon in self.cols + self.tile.lon]
        til_y = [GEO.wgs84_to_orthogrid(lat, self.tile.lon, mesh_zl)[1]
                 for lat in self.rows + self.tile.lat]
        square = numpy.stack(numpy.meshgrid(til_x, til_y), -1).reshape(-1, 2)
        out = numpy.full(len(lonlat), numpy.nan)
        for til in numpy.unique(square, axis=0):
            attrs = dico_customzl.get(tuple(til.tolist()))
            image = read(attrs) if attrs is not None else None
            if image is None:
                continue
            here = (square == til).all(1)
            (col, row) = numpy.clip(SHADE.photo_pixel_coords(
                lonlat[here], attrs, image.shape[0]).astype(int),
                0, image.shape[0] - 1).T
            out[here] = image[row, col]
        return out


def _judge(ring, tile, product, water, photos, read):
    """``(shows only water: bool, or None when it cannot be read, words)``;
    ``photos``: the tile's ``(dico_customzl, mesh_zl)``."""
    (x, y) = ring.representative_point().coords[0]
    attrs = photos[0].get(GEO.wgs84_to_orthogrid(
        tile.lat + y, tile.lon + x, photos[1]))
    if attrs is None:
        return None, "no photo"
    window = _Window(ring, tile, attrs[2])
    luma = window.luma(*photos, read)
    rock = luma[window.rock]
    if not len(rock) or not numpy.isfinite(rock).all():
        return None, "photo not held"
    sea = luma[window.sea(product, water) & numpy.isfinite(luma)]
    if not len(sea):
        return None, "no sea round it"
    wanted = (DARK_PERCENTILE, BRIGHT_PERCENTILE)
    return shows_only_water(rock, sea), (
        "luma p10/p90 %.0f/%.0f, the sea round it %.0f/%.0f" % (
            *numpy.percentile(rock, wanted), *numpy.percentile(sea, wanted)))


def photoless_rocks(tile, product, water, dico_customzl, mesh_zl, read):
    """The rings of ``product`` whose photo shows only water.  ``water``:
    the mesh's water triangles ((k, 3, 2) tile-relative degrees);
    ``read(attrs)``: a photo's luma at its own zoom, or None."""
    read = functools.lru_cache(maxsize=2)(read)
    (taken, unread) = ([], [])
    for ring in sorted(product["rings"], key=lambda r: r.bounds[1]):
        (only_water, words) = _judge(ring, tile, product, water,
                                     (dico_customzl, mesh_zl), read)
        site = "%.4f,%.4f" % (tile.lat + ring.centroid.y,
                              tile.lon + ring.centroid.x)
        if only_water is None:
            unread.append("%s (%s)" % (site, words))
            continue
        UI.vprint(1 if only_water else 2,
                  "     rock %s: %s%s" % (site, words, (
                      "; drawn in the landclass textures" if only_water
                      else "")))
        if only_water:
            taken.append(ring)
    UI.vprint(1, "-> Rocks the photo does not show: %d of %d; %d left to the"
                 " photo unread%s." % (
                     len(taken), len(product["rings"]), len(unread),
                     ": " + ", ".join(unread) if unread else ""))
    return taken


def rock_alpha(rings, xy, height, tri_idx):
    """``(alpha, tris)``: the node opacity of the rocks ``rings`` and the
    (m,) bool triangles on them.  A node inside a ring is opaque; one that
    shares a triangle with it fades with its height from the rock's foot
    (``O4_Coast_Rocks.FOOT_M``, the ring's own level) to the waterline."""
    inside = numpy.zeros(len(xy), dtype=bool)
    for ring in rings:
        inside |= inside_ring(ring, xy)
    tris = inside[tri_idx].any(axis=1)
    beside = numpy.unique(tri_idx[tris])
    alpha = numpy.zeros(len(xy))
    alpha[beside] = numpy.clip(height[beside] / COAST.FOOT_M, 0.0, 1.0)
    alpha[inside] = 1.0
    return alpha, tris
