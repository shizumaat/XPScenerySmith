"""#2356 L0 (LEMD under X-Plane's metre scale): a kerbside lens whose
overlay GEOS refuses (``TopologyException: side location conflict`` on an
invalid operand) is read again on the operands' valid areas, and a lens
GEOS answers is returned exactly as it answers it."""
import shapely
from shapely.geometry import Polygon, box

from auto_patch_v2.geom.lens import _lens, lens_to_roads

FILL = box(0, 0, 20, 20)
STRIP = box(24, 0, 30, 40)


def test_an_invalid_held_shape_no_longer_aborts_the_lens():
    bowtie = Polygon([(19, 5), (26, 12), (19, 12), (26, 5)])
    assert not bowtie.is_valid
    try:
        _lens(FILL, [STRIP], 6.0, bowtie, lambda g: g)
        raised = False
    except shapely.errors.GEOSException:
        raised = True
    assert raised                       # the overlay GEOS refuses
    got = lens_to_roads(FILL, [STRIP], 6.0, bowtie)
    assert got is not None and got.is_valid
    assert got.contains(box(1, 1, 19, 19))    # the fill is kept whole
    assert not got.intersects(box(24.1, 0.1, 29.9, 39.9))   # never the road


def test_a_lens_geos_answers_is_unchanged():
    held = box(21, 30, 23, 32)
    assert lens_to_roads(FILL, [STRIP], 6.0, held).equals(
        _lens(FILL, [STRIP], 6.0, held, lambda g: g))
