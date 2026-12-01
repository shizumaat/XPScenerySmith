"""THE BACK OF A HUNG TUNNEL MOUTH as the planar map carries it (owner
RULINGS 2026-11-30h; ``airport/hung_face``, ``planar/entrance_skirt.
mouth_back``): the mouths that state one (``Tunnel.mouth_back``) and the
vertices of each one's level piece.  Data only; read by the constraints
(``constraints/mouth_back``) and the solve (a road that climbs over a mouth
takes no one plane over its whole body, ``solve/design_assemble``)."""
from __future__ import annotations

__all__ = ["level_pieces"]


def level_pieces(planar) -> list[tuple[object, frozenset[int]]]:
    """``[(tunnel, its level piece's vertices), ...]`` of every hung mouth."""
    out = []
    for tn in getattr(planar, "structures", ()) or ():
        rec = getattr(tn, "entrance_skirt", ())
        if getattr(tn, "mouth_back", ()) and rec:
            out.append((tn, frozenset(
                v for f in planar.faces.values() if f.ref.split("#")[0] == rec[1]
                for v in planar.ring_vertices(f.ring))))
    return out
