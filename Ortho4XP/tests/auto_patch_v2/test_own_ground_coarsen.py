"""§9 on the own-ground free lines (lane lsplitcap): MMUN 1.0.608 wrote a
file per vegetation card; cards whose ground agrees within the tolerance and
lie within reach are one file, nothing else joins."""
from auto_patch_v2.airport.own_ground_coarsen import coarsen_own_ground

D = 1e-5   # ~1.1 m of latitude


def _z(grounds):
    """The file's zero: the median of its members' grounds (as
    ``placement_boxes.ground_under`` reads a footprint), None if any is."""
    def zero(g):
        zs = sorted(grounds[i] for i in g if grounds[i] is not None)
        return None if len(zs) < len(g) else zs[len(zs) // 2]
    return zero


def _box(i, j):
    return (i * D, j * D, i * D + D / 2, j * D + D / 2)


def test_cards_on_one_ground_are_one_file():
    pieces = [[0], [1], [2], [3]]
    grounds = [5.0, 5.01, 5.02, 5.0]
    boxes = [_box(0, 0), _box(1, 0), _box(2, 0), _box(3, 0)]
    out = coarsen_own_ground(pieces, _z(grounds), boxes, lambda g: True, 0.05, 2.0)
    assert out == [[0, 1, 2, 3]]


def test_ground_steps_and_far_cards_stay_apart():
    pieces = [[0], [1], [2]]
    grounds = [5.0, 5.3, 5.0]                      # a 0.3 m step
    boxes = [_box(0, 0), _box(1, 0), _box(400, 0)]  # the third 440 m away
    out = coarsen_own_ground(pieces, _z(grounds), boxes, lambda g: True, 0.05, 2.0)
    assert sorted(out) == [[0], [1], [2]]


def test_span_is_the_whole_file_not_a_chain():
    pieces = [[0], [1], [2]]
    grounds = [5.0, 5.04, 5.08]
    boxes = [_box(0, 0), _box(1, 0), _box(2, 0)]
    out = coarsen_own_ground(pieces, _z(grounds), boxes, lambda g: True, 0.05, 2.0)
    assert sorted(out) == [[0, 1], [2]]


def test_group_pieces_and_unread_ground_keep_their_file():
    pieces = [[0], [1], [2]]
    grounds = [5.0, 5.0, None]
    boxes = [_box(0, 0), _box(1, 0), _box(2, 0)]
    out = coarsen_own_ground(pieces, _z(grounds), boxes, lambda g: g != [1], 0.05, 2.0)
    assert sorted(out) == [[0], [1], [2]]
    assert coarsen_own_ground(pieces, _z([5.0] * 3), boxes, lambda g: True, 0.0, 2.0) \
        == [[0], [1], [2]]


def test_a_member_the_joined_zero_would_move_keeps_its_file():
    pieces = [[0], [1], [2]]
    boxes = [_box(0, 0), _box(1, 0), _box(2, 0)]
    own = {0: 5.0, 1: 5.0, 2: 5.04}

    def zero(g):        # the joined footprint reads lower than piece 2 stands
        return own[g[0]] if len(g) == 1 else 4.98
    out = coarsen_own_ground(pieces, zero, boxes, lambda g: True, 0.05, 2.0)
    assert sorted(out) == [[0, 1], [2]]
