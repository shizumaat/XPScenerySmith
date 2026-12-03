"""READING A PLAN THIS TREE DID NOT WRITE, and the graded document's
own rings (spec ``object-placement-spec.md`` §4 / §6).

Two readers ``placement_plan`` owns the meaning of and does not have
room for (the 1,000-line law; moved out whole by lane
``v2bridgecontact``, no line changed): the re-seat plan with its
ABUTMENT pairs, and the emitted design surface's object PADS and
structure RIMS.  ``placement_plan`` re-exports both names, so every
caller and every twin reads them where they always were.

NO LAW CONSTANT LIVES HERE.
"""
from __future__ import annotations

import dataclasses as _dc
import json
import typing as _t

from ..model.planar import is_bank_ref, is_shelf_ref, plane_origin_ref, platform_ref_of
from ..model.rebake import RebakePlan
from . import anchor_rule as _ar

__all__ = ["read_plan", "pads_rims_from_graded", "pads_rims_from_graded_doc",
           "decks_from_graded_doc", "decks_from_graded",
           "PAD_FACE_ROLE", "RIM_BREAKLINE_KIND", "DECK_REF_PREFIX", "CUT_RINGS_KEY"]


def read_plan(path: str) -> tuple[RebakePlan, tuple[tuple[int, int], ...]]:
    """The re-seat plan plus its ABUTMENT pairs (10ay).

    ``RebakePlan.from_dict`` is the ONE reader — a second one is the
    census-wrapper defect at one remove — but a plan written by a tree
    carrying a LATER additive version (8 added ``abutments`` to 7's
    fields, exactly as 7 added ``Part.line`` to 6's) is refused by its
    version check alone.  So the abutments are lifted out here and the
    version is presented as this tree's, which is what "additive" means;
    anything that is NOT purely additive still fails, because the fields
    the reader needs would not be there."""
    d = json.loads(open(path, encoding="utf-8").read())
    abut = tuple((int(a), int(b)) for a, b in d.get("abutments", ()))
    from ..model.rebake import PLAN_VERSION
    if int(d.get("version", 0)) > PLAN_VERSION:
        d = dict(d, version=PLAN_VERSION)
    return RebakePlan.from_dict(d), abut


def plan_units_with(plan: RebakePlan, abut: tuple[tuple[int, int], ...],
                    substr: str) -> tuple[RebakePlan, tuple[tuple[int, int], ...]]:
    """THE PARTIAL PLAN (lane basins526, 2026-10-10): ``plan`` trimmed to
    the units holding a member whose resource contains ``substr``, its
    contact and abutment edges trimmed to the parts those units keep.
    A dry read of ONE unit's body formation or anchors then costs
    seconds, not the whole pack's plan stage.  Every plan-wide count and
    census read off the result is of the subset only — the caller says
    so.  No shipped path calls this."""
    units = tuple(u for u in plan.units
                  if any(substr in m.resource for m in u.members))
    pids = {p.pid for u in units for m in u.members for p in m.parts}
    keep = lambda e: e[0] in pids and e[1] in pids  # noqa: E731
    return (_dc.replace(plan, units=units,
                        contacts=tuple(e for e in plan.contacts if keep(e)),
                        abutments=tuple(e for e in plan.abutments if keep(e))),
            tuple(e for e in abut if keep(e)))


#: The graded roles §6's class rule reads: the emitted object PADS and the
#: emitted structure RIMS.  One derivation, two callers — the shipped
#: engine path (``auto_patch/engine_v2._place_objects``) and the dry run
#: (``tools/obj8_split_report.surface_from_graded``).  A second copy is the
#: census-wrapper defect: the engine ran for weeks with ``pads=()`` and
#: ``rims=()`` — nothing shipped could ever classify ``building`` or
#: ``basin`` — while the tool, deriving them, classified both.
PAD_FACE_ROLE = "building"
RIM_BREAKLINE_KIND = "structure_rim"
#: #2127 R4 A2: the graded provenance key of the cut OUTLINES
#: (``emit/graded.CUT_RINGS_KEY``, the writer; this layer may not import it)
CUT_RINGS_KEY = "cut_rings"
#: §49 (1): the emitted DECK FACE region — every graded face whose ref
#: starts with this, WHATEVER its role (today all 14 are ``service_road``)
DECK_REF_PREFIX = "bridge_deck:"


def decks_from_graded_doc(d: _t.Mapping[str, _t.Any]
                          ) -> tuple[_ar.DeckFace, ...]:
    """§49 (1): every ``bridge_deck:*`` face of a parsed
    ``<ICAO>.graded.json`` as a :class:`anchor_rule.DeckFace` — its ring
    and the ring's own heights.  ONE derivation site (the engine and the
    dry-run tool both read it)."""
    by_id = {v[0]: (v[1], v[2]) for v in d["vertices"]}
    z_id = {v[0]: v[3] for v in d["vertices"]}
    return tuple(_ar.DeckFace(f["ref"],
                              tuple(by_id[i] for i in f["ring"] if i in by_id),
                              tuple(float(z_id[i]) for i in f["ring"]
                                    if i in by_id))
                 for f in d.get("faces", ())
                 if str(f.get("ref", "")).startswith(DECK_REF_PREFIX)
                 and len(f["ring"]) >= 3)


def agp_groups_from_graded_doc(d: _t.Mapping[str, _t.Any]
                               ) -> "tuple[dict, ...] | None":
    """#2090 A6: the AGP groups a parsed ``<ICAO>.graded.json`` publishes
    (``provenance.agp_groups``, ``constraints/agp_level.published_groups``)
    — ``None`` when the surface was graded before the key (the object
    stage then re-derives the groups by its fallback rule)."""
    prov = (d or {}).get("provenance") or {}
    if "agp_groups" not in prov:
        return None
    return tuple(dict(g) for g in prov.get("agp_groups") or ())


def decks_from_graded(path: str) -> tuple[_ar.DeckFace, ...]:
    """:func:`decks_from_graded_doc` of the file at ``path``."""
    with open(path, encoding="utf-8") as fh:
        return decks_from_graded_doc(json.loads(fh.read()))


def pads_rims_from_graded_doc(d: _t.Mapping[str, _t.Any]
                              ) -> tuple[tuple[_ar.PadRing, ...],
                                         tuple[_ar.RimRing, ...]]:
    """``(pads, rims)`` from a parsed ``<ICAO>.graded.json`` document: the
    ``building`` faces' rings and the ``structure_rim`` breaklines, each
    as its ``(lat, lon)`` ring.  A ring shorter than 3 kept vertices is
    not a ring and is dropped (the same floor both callers used)."""
    by_id = {v[0]: (v[1], v[2]) for v in d["vertices"]}
    # §14a: the ring carries its HEIGHTS (§24 (1) makes them the apron's)
    z_id = {v[0]: v[3] for v in d["vertices"]}
    pads = tuple(_ar.PadRing(f["ref"],
                             tuple(by_id[i] for i in f["ring"] if i in by_id),
                             # §16f (4): the pad's OWN plane rides with it
                             tuple(float(z_id[i]) for i in f["ring"]
                                   if i in by_id))
                 for f in d["faces"]
                 if f["role"] == PAD_FACE_ROLE and len(f["ring"]) >= 3
                 and not _folded(f["ref"])
                 # 14n D2 (#709): an apron-edge shelf is GROUND here
                 and not is_shelf_ref(f["ref"]))
    pads = pads + _banks_as_platform(d, by_id, z_id, pads)
    # #2385: the airside floor the patch held a terminal on its block at
    from .terminal_floor import floors_by_block
    held = floors_by_block(d)
    if held:
        pads = tuple(_dc.replace(p, floors=held[p.ref]) if p.ref in held else p
                     for p in pads)
    return pads, _rims(d, by_id, z_id)


def _rims(d, by_id, z_id) -> tuple[_ar.RimRing, ...]:
    """The ``structure_rim`` breaklines as rings — and, #2127 R4 A3, where
    the document publishes a piece's CUT OUTLINE (``provenance.cut_rings``,
    ``emit/graded.cut_rings``), that ONE ring in place of the piece's open
    runs (a run read alone is closed by a chord across the cut).  A document
    without the key reads as before."""
    def ring(ref, ids):
        return _ar.RimRing(ref, tuple(by_id[i] for i in ids if i in by_id),
                           tuple(float(z_id[i]) for i in ids if i in by_id))

    cuts = [(c["ref"].rsplit("@", 1)[0], set(c["ring"]), c)
            for c in ((d.get("provenance") or {}).get(CUT_RINGS_KEY) or ())]
    out, done = [], set()
    for b in d["breaklines"]:
        if b["kind"] != RIM_BREAKLINE_KIND:
            continue
        base = str(b["ref"]).rsplit("@", 1)[0]
        k = next((k for k, (r, vs, _c) in enumerate(cuts)
                  if r == base and len(vs.intersection(b["vertices"])) >= 2), None)
        if k is None:
            if len(b["vertices"]) >= 3:
                out.append(ring(b["ref"], b["vertices"]))
        elif k not in done:
            done.add(k)
            out.append(ring(cuts[k][2]["ref"], cuts[k][2]["ring"]))
    return tuple(out)


def _folded(ref: object) -> bool:
    """A face the object stage reads as ITS PLATFORM's (:func:`_banks_as_platform`):
    a bank, or a LOWER LEVEL of a held block and its riser (owner RULINGS
    2026-10-19ai: the unit is seated as one body at its block's datum)."""
    return is_bank_ref(ref) or plane_origin_ref(ref) != platform_ref_of(ref)


def _banks_as_platform(d, by_id, z_id, pads) -> tuple[_ar.PadRing, ...]:
    """THE ONE SITE the object stage learns of a BANK inside a footprint
    (unit-platform spec §3 P15; spec §56 (3)).  A unit pad is ONE face on
    its plane and is published as it is; two banks remain — the STRIP
    between two blocks of a cut unit (``<unit>/b<k>#strip``) and a ramp
    landing's bank (``<unit>/landing<k>#collar``).  Each is published here
    UNDER ITS FLAT FACE'S REF with its OUTER ring — so containment
    (``pad_contains`` / ``pad_majority``) reads the whole footprint — and
    with that face's PLANE heights along the ring, never the bank's own:
    every min / median a caller takes of the folded ref is the plane's
    (17u fix (A)/(C)), so a body over the bank is seated with its unit."""
    import numpy as np

    from .placement_contact import m_per_deg_exact
    out: list[_ar.PadRing] = []
    plat: dict[str, list[_ar.PadRing]] = {}
    for p in pads:
        plat.setdefault(p.ref, []).append(p)
    for f in d["faces"]:
        if (f["role"] != PAD_FACE_ROLE or not _folded(f["ref"])
                or is_shelf_ref(f["ref"])):
            continue
        ref = plane_origin_ref(f["ref"])
        ring = tuple(by_id[i] for i in f["ring"] if i in by_id)
        faces = plat.get(ref) or []
        pts = [(q[0], q[1], z) for p in faces for q, z in zip(p.ring, p.z)]
        if len(ring) < 3 or len(pts) < 3:
            continue
        P = np.asarray(pts, dtype=float)
        la0, lo0 = float(P[:, 0].mean()), float(P[:, 1].mean())
        ky, kx = m_per_deg_exact(la0)
        A = np.c_[(P[:, 1] - lo0) * kx, (P[:, 0] - la0) * ky, np.ones(len(P))]
        co, *_ = np.linalg.lstsq(A, P[:, 2], rcond=None)
        zs = tuple(float(co[0] * (q[1] - lo0) * kx + co[1] * (q[0] - la0) * ky
                         + co[2]) for q in ring)
        out.append(_ar.PadRing(ref, ring, zs))
    return tuple(out)


def pads_rims_from_graded(path: str) -> tuple[tuple[_ar.PadRing, ...],
                                              tuple[_ar.RimRing, ...]]:
    """:func:`pads_rims_from_graded_doc` of the file at ``path``."""
    with open(path, encoding="utf-8") as fh:
        return pads_rims_from_graded_doc(json.loads(fh.read()))


