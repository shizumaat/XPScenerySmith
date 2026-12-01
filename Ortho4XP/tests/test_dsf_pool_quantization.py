"""DSF point-pool quantization must survive deep quadtree pools (#18).

``build_dsf`` stores each vertex as the 16 bits that follow its pool's
L-bit quadtree key.  The address used to carry 24 bits, so a pool deeper
than level 8 read fewer than 16 bits and wrote them as the low bits of a
16-bit fraction: NLWF's 1.47 M-triangle island mesh (532 k nodes in
level-14 pools) came out of the encoder with its vertices a median 5.9 m
(max 148.7 m) off the mesh — the ridge across the runway and the terraced
threshold bars of the owner's sim read.  Headless, no tile build.
"""
import math
import random

import numpy

import O4_DSF_Utils as DSF
import O4_DSF_Wall_Pools as WALLS


def _encode_decode(points, bucket_size):
    """Pool the points exactly as ``build_dsf`` does, then decode them the
    way X-Plane does (origin + icoord / 65535 * 2**-L)."""
    q = DSF.QuadTree(DSF.quad_init_level, bucket_size)
    for x, y in points:
        q.insert(DSF.float2qquad(x), DSF.float2qquad(y), DSF.quad_init_level)
    q.clean()
    out = {}
    for key in q:
        level = len(key[0])
        scale = 2.0 ** -level
        ox, oy = int(key[0], 2) * scale, int(key[1], 2) * scale
        for idx in q[key]["idx_nodes"]:
            bx, by = q.nodes[idx]
            out[idx] = (
                level,
                ox + DSF.pool_icoord(bx, level) / 65535 * scale,
                oy + DSF.pool_icoord(by, level) / 65535 * scale,
            )
    return out


def test_deep_pools_decode_onto_their_vertices():
    rng = random.Random(18)
    # A 2 m cluster (the NLWF class): a tiny bucket forces the cap level.
    base_x, base_y = 0.9285, 0.6883
    pts = [(base_x + rng.random() * 2e-5, base_y + rng.random() * 2e-5)
           for _ in range(400)]
    dec = _encode_decode(pts, bucket_size=4)
    deepest = max(level for level, _, _ in dec.values())
    assert deepest == DSF.QUAD_MAX_LEVEL
    for idx, (x, y) in enumerate(pts):
        level, dx, dy = dec[idx]
        tol = 2.0 ** -level / 65535 * 2          # two quantization steps
        assert abs(dx - x) <= tol and abs(dy - y) <= tol, (idx, level)


def test_every_level_reads_sixteen_bits():
    for level in range(DSF.QUAD_MAX_LEVEL + 1):
        assert len(DSF.float2qquad(0.123456789)[level:level + 16]) == 16
    assert DSF.float2qquad(1.0) == "1" * DSF.QQUAD_BITS


def test_shallow_addresses_are_the_old_prefix():
    """Levels <= 8 read bits 0..23, identical to the 24-bit address, so
    every tile that never pooled deeper than 8 encodes byte-identically."""
    rng = random.Random(7)
    for _ in range(2000):
        x = rng.random()
        old = format(int(16777216 * x), "024b")
        assert DSF.float2qquad(x)[:24] == old


# --- The pools of a thin steep face (#2356, wall-cut spec lane L2) ---------

def _quad(width, rise, patch):
    """A 20 m long, ``width`` m wide, ``rise`` m high face at (0.41, 0.41) of
    tile +45, beside a flat triangle that is the patch's own."""
    m_lon = WALLS.GEO.lat_to_m * math.cos(math.radians(45.5))
    (w, long_) = (width / WALLS.GEO.lat_to_m, 20 / m_lon)
    nodes = [(0.41, 45.41, 0), (0.41 + long_, 45.41, 0),
             (0.41 + long_, 45.41 + w, rise), (0.41, 45.41 + w, rise),
             (0.41, 45.40, 0), (0.9, 45.9, 0)]
    coords = numpy.array([(x, y, z, 0, 0) for x, y, z in nodes]).ravel()
    tris = numpy.array([0, 1, 2, 0, 2, 3, 0, 4, 1])
    return coords, tris, numpy.array([0, 0, 8 if patch else 0], numpy.uint32)


def _wall_nodes(width, rise, patch=True):
    coords, tris, types = _quad(width, rise, patch)
    return WALLS.wall_nodes(coords, tris, types, 3, 45, 3).tolist()


def test_only_a_thin_steep_face_of_a_patch_asks_for_fine_pools():
    for width in (0.02, 0.075, 0.2, 0.35, 0.5):
        assert _wall_nodes(width, 4.0) == [0, 1, 2, 3], width
    assert _wall_nodes(0.0, 4.0) == [0, 1, 2, 3]       # vertical
    assert _wall_nodes(0.6, 4.0) == []                 # wider than two cells
    assert _wall_nodes(0.35, 0.3) == []                # under 45 degrees
    assert _wall_nodes(0.35, 4.0, patch=False) == []   # nature's own sliver


def test_refine_splits_the_path_to_the_face_and_nothing_else():
    rng = random.Random(2356)
    pts = [(0.41, 0.41)] + [(rng.random(), rng.random()) for _ in range(4000)]
    q = DSF.QuadTree(DSF.quad_init_level, 50000)
    for x, y in pts:
        q.insert(DSF.float2qquad(x), DSF.float2qquad(y), DSF.quad_init_level)
    before = {key: set(q[key]["idx_nodes"]) for key in q}
    q.refine([], WALLS.WALL_POOL_LEVEL)
    assert {key: q[key]["idx_nodes"] for key in q} == before
    q.refine([0], WALLS.WALL_POOL_LEVEL)
    q.refine([0], WALLS.WALL_POOL_LEVEL)
    assert len(q) == len(before) + 9
    assert sum(key in q for key in before) == len(before) - 1
    for key in q:
        for idx in q[key]["idx_nodes"]:
            assert q.levels[idx] == len(key[0])
    assert sorted(i for k in q for i in q[k]["idx_nodes"]) == list(
        range(len(pts)))
    assert q.levels[0] == WALLS.WALL_POOL_LEVEL
