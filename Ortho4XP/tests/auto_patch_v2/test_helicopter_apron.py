"""RULINGS 2026-11-29a (owner, #2324): "Yes, allow 2% on helicopter
aprons" — a page a helipad fronts grades at up to the law's helicopter cap
instead of the apron's (``constraints/helipad_apron``)."""
from __future__ import annotations

import types

from auto_patch_v2.constraints import helipad_apron as HA
from auto_patch_v2.constraints.precedence import face_cap
from auto_patch_v2.law import Law
from auto_patch_v2.law.tables import role_cap


def _face(fid, ref, role, ring):
    return types.SimpleNamespace(id=fid, ref=ref, role=role, ring=ring, holes=(),
                                 code_number=None, code_letter=None)


def test_the_law_row_is_two_percent_above_the_apron_cap():
    law = Law.for_airport("KASE")
    assert law.tables.common.helicopter_apron_max_grade == 0.02
    assert law.tables.common.helicopter_apron_max_grade > role_cap(law, "apron").longitudinal


def test_every_apron_face_of_a_page_a_pad_touches_takes_the_helicopter_cap():
    law = Law.for_airport("KASE")
    faces = {1: _face(1, "helipad:H29", "apron", (1, 2, 3, 4)),
             2: _face(2, "pav55", "apron", (3, 4, 5, 6)),      # touches the pad
             3: _face(3, "pav55#1", "apron", (20, 21, 22)),     # same page, apart
             4: _face(4, "pav6", "apron", (5, 6, 30)),          # a neighbour page
             5: _face(5, "pav7", "stub", (1, 2, 40))}           # a taxi face
    pm = types.SimpleNamespace(faces=faces, ring_vertices=lambda ring: list(ring),
                               taxi_caps={})
    got = HA.helicopter_apron_caps(pm, law)
    assert sorted(got) == [1, 2, 3]
    assert all(HA.is_helicopter_record(r) and r.cap == 0.02 and r.ref == "helipad:H29"
               for r in got.values())
    # the ONE per-face cap reader prices it (solve, verify and census alike)
    pm.taxi_caps = got
    assert face_cap(law, faces[2], pm)[0] == 0.02
    assert face_cap(law, faces[4], pm)[0] == role_cap(law, "apron").longitudinal


def test_no_pad_no_record():
    law = Law.for_airport("KASE")
    pm = types.SimpleNamespace(faces={1: _face(1, "pav1", "apron", (1, 2, 3))},
                               ring_vertices=lambda ring: list(ring))
    assert HA.helicopter_apron_caps(pm, law) == {}
