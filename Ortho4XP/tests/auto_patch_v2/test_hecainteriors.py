"""S6 THE RIGID BUILDING UNIT — CONTENTS (spec ``pack-read-once-fast-spec.md``
§F.2 / F.9 R1; issues #30 and #10 [HECA-5]) — lane ``hecainteriors``.

The defect the twins pin (HECA hecabodies closing plan): §16g (10) (4) made
only WALLED bodies links of a footprint unit, and the unit was then the
walled bodies ALONE — every leaf inside a building (glass panes, door
leaves, floor slabs, window frames: 11,874 of them) was seated on its own
ground or its own carrier, 3,478 of them apart from the walls around them
(2,765 by more than 0.5 m).  A building's contents take the building's one
zero; they never link two buildings and never move the building's datum.
"""
from __future__ import annotations

import auto_patch_v2.airport.footprint_unit as FU
from auto_patch_v2.airport.placement_plan import _split_by_unit
import auto_patch_v2.airport.anchor_rule as AR


from test_v2connector import ContactView  # noqa: E402


def _lat(m: float) -> float:
    return 41.0 + m / 111_132.0


def _lon(m: float) -> float:
    return -3.0 + m / 83_900.0


def _box(x0, y0, x1, y1):
    """A plan box ``x`` metres east, ``y`` metres north of 41 N / 3 W."""
    return (_lat(y0), _lon(x0), _lat(y1), _lon(x1))


def _ring(b):
    la0, lo0, la1, lo1 = b
    return ((la0, lo0), (la0, lo1), (la1, lo1), (la1, lo0))


class _Part:
    def __init__(self, pid, box, height, base_y=0.0, ring=True):
        self.pid = pid
        self.box = box
        self.line = False
        self.lat = 0.5 * (box[0] + box[2])
        self.lon = 0.5 * (box[1] + box[3])
        self.base_y = base_y
        self.height_m = height
        self.feet = ((self.lat, self.lon, base_y),)
        self.comp = pid
        self.area_m2 = 1.0
        self.rings = (_ring(box),) if ring else ()


class _Member:
    def __init__(self, resource, parts, deck_datum_z=None):
        self.id = resource
        self.resource = resource
        self.parts = tuple(parts)
        self.deck_datum_z = deck_datum_z
        self.deck_ring = None
        self.deck_kind = ""
        self.heading_deg = 0.0


class _Unit:
    def __init__(self, uid, members):
        self.id = uid
        self.anchor = (41.0, -3.0)
        self.members = tuple(members)


class _Plan(ContactView):
    def __init__(self, units, contacts=()):
        self.units = tuple(units)
        self.contacts = tuple(contacts)


def _building(extra=(), second=True):
    """A 40 x 20 m hangar of two touching walled bodies (8 m tall), its
    interior floor slab, a glass pane on its façade and a chair inside —
    each authored as its OWN placement (the HECA material-sliced class) —
    plus a free cart 30 m away and whatever ``extra`` adds."""
    walls_a = _Member("objects/walls_a.obj",
                      [_Part(1, _box(0, 0, 20, 20), 8.0)])
    walls_b = _Member("objects/walls_b.obj",
                      [_Part(2, _box(20, 0, 40, 20), 8.0)])
    floor = _Member("objects/floor.obj", [_Part(10, _box(1, 1, 39, 19), 0.2)])
    glass = _Member("objects/glass.obj", [_Part(11, _box(5, 0, 15, 0.2), 2.0,
                                                base_y=3.0)])
    chair = _Member("objects/chair.obj", [_Part(12, _box(8, 8, 9, 9), 1.0)])
    cart = _Member("objects/cart.obj", [_Part(13, _box(70, 0, 72, 2), 1.5)])
    ms = [walls_a, walls_b, floor, glass, chair, cart] + list(extra)
    if not second:
        ms.remove(walls_b)
    return _Plan([_Unit("unit:0", ms)])


def _units(plan, frac=0.95):
    return FU.plan_units_and_connectors(plan, 0.5, 200.0, None, 2.5,
                                        contents_min_fraction=frac)[0]


# stage 3/4 (owner RULINGS 2026-12-02a): CONTENTS are the footprint view's
# L3 (a sheet or lone thin piece inside a group's outline joins that group),
# pinned by ``test_footprint_view``; ``airport/contents.py`` is deleted.


def test_one_file_never_straddles_two_units():
    """§9's coarsening may put two buildings' bodies in one file; §16g then
    seated the whole file by its MAJORITY unit.  The group is cut along the
    units; a body in no unit stays with the largest piece."""
    P = type("P", (), {})

    def raw(*pids):
        ps = []
        for q in pids:
            p = P()
            p.pid = q
            ps.append(p)
        return (ps, AR.BUILDING)
    rows = {1: ("fu:a",), 2: ("fu:a",), 3: ("fu:b",)}
    groups, n = _split_by_unit([[0, 1, 2, 3]], [raw(1), raw(2), raw(3), raw(9)],
                               rows)
    assert n == 1
    assert groups == [[0, 1, 3], [2]]
    same, n0 = _split_by_unit([[0, 1]], [raw(1), raw(2)], rows)
    assert same == [[0, 1]] and n0 == 0
