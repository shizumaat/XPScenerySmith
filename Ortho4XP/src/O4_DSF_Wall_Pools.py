"""The point pools a thin wall of terrain needs (#2356, wall-cut spec L2).

A pool of quadtree level ``L`` places its vertices on a lattice of
``2**-L / 65535`` degrees: 0.21 m north-south at the coarsest level, 0.027 m
at level 6.  The quadtree picks the level by node count, so on a sparse tile
a near-vertical face narrower than that lattice collapses or turns over.
The two ends of such a face are therefore stored in level 6 pools; every
other pool is the one the node count gave, and a tile with no such face is
written byte for byte as before.  Only the triangles on a patch are asked
(one corner on an ``INTERP_ALT`` triangle: the band outside a patch's last
ring carries no mark itself): a patch authors its faces, where the slivers
of a natural cliff are the triangulation's own and would cost pools all
over the tile.  A node is encoded in exactly one pool whatever the triangles that use
it, so a finer pool opens no crack against its neighbours.
"""
import O4_Geo_Utils as GEO
import numpy
from O4_Vector_Utils import Vector_Map

__all__ = ["WALL_POOL_LEVEL", "wall_nodes"]

#: The level of a pool that holds a thin steep face.
WALL_POOL_LEVEL = 6


def wall_nodes(node_coords, tri_idx, tri_types, nbr_tris, lat, coarse_level,
               chunk=1 << 18):
    """Nodes (sorted, unique) of the triangles on a patch steeper than 45
    degrees and narrower, along their fall, than two cell diagonals of a pool of
    ``coarse_level``.  ``tri_types`` are the mesh file's own attributes
    (before the water remap); ``lat`` is the tile's south edge."""
    inside = numpy.flatnonzero(
        numpy.asarray(tri_types)[:nbr_tris]
        & Vector_Map.dico_attributes["INTERP_ALT"])
    corners = numpy.asarray(tri_idx)[: 3 * nbr_tris].reshape(-1, 3)
    of_patch = numpy.zeros(len(node_coords) // 5, dtype=bool)
    of_patch[corners[inside]] = True
    patch = numpy.flatnonzero(of_patch[corners].any(axis=1))
    m_lat = GEO.lat_to_m
    m_lon = m_lat * numpy.cos(numpy.radians(lat + 0.5))
    max_width = 2 * numpy.hypot(m_lat, m_lon) / (2 ** coarse_level * 65535)
    lons, lats, alts = (numpy.asarray(node_coords)[k::5] for k in range(3))
    found = []
    for start in range(0, len(patch), chunk):
        tris = corners[patch[start : start + chunk]]
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        # The face's normal, in metres: steep where its plan part is longer
        # than its vertical part, and then ``rise`` times their ratio wide.
        z = alts[a]
        zb, zc = alts[b] - z, alts[c] - z
        rise = (numpy.maximum(numpy.maximum(zb, zc), 0)
                - numpy.minimum(numpy.minimum(zb, zc), 0))
        x, y = lons[a], lats[a]
        xb, xc = (lons[b] - x) * m_lon, (lons[c] - x) * m_lon
        yb, yc = (lats[b] - y) * m_lat, (lats[c] - y) * m_lat
        plan = numpy.hypot(yb * zc - zb * yc, zb * xc - xb * zc)
        vertical = numpy.abs(xb * yc - yb * xc)
        wall = (plan > vertical) & (rise * vertical < max_width * plan)
        if wall.any():
            found.append(tris[wall].ravel())
    if not found:
        return numpy.empty(0, dtype=numpy.int64)
    return numpy.unique(numpy.concatenate(found))
