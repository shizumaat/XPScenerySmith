"""WHICH ``scenery_packs.ini`` ROWS THE VECTOR STEP CAN READ — its key
(``O4_Step_Reuse``) holds these rows only, so installing or moving a pack
of another part of the world reruns no tile.

THE PROOF, reader by reader (every ``O4_Scenery_Packs`` caller the vector
step reaches): an airport's apt.dat is the top pack whose apt.dat defines
its ICAO (``apt_dat.find_apt_dat``) — an apt.dat with an airport on or
beside the tile; pack DSFs, companions, object packs, exclusion boxes,
overlaps and inset footprints are read from packs with a DSF of a tile the
airport touches — the tile or a neighbour; art is resolved through a pack's
``library.txt`` (``agp_reader``).  A pack with none of the three is opened
by none of them.  A pack whose apt.dat lists no airport we can read is
kept (doubt keeps a row), and so is one that ships airport packages.

OUR OWN PACKS.  The per-tile packs (``zOrtho4XP_…``) hold only the ground
and networks this app wrote — no apt.dat, no library, no objects, no
exclusion boxes: never keyed.  The World and overlay packs may hold
exclusion boxes, and gain DSFs as the build itself runs, so their rows
stay keyed by name whatever they hold now.

A row whose folder is NOT ON DISK (a pack on an unmounted volume) is read
by nobody; it is kept when the record named it, so unmounting a volume
moves no key.
"""
from __future__ import annotations

import os

import O4_Custom_Scenery as SCENERY
import O4_Scenery_Packs as PACKS

__all__ = ["rows"]

#: ``{(lat, lon): {pack name: does the tile read it}}``, held while the
#: folder's state stays (``O4_Custom_Scenery.held``).
_READ: dict = {}


def _around(lat: int, lon: int) -> set:
    return {(lat + i, (lon + j + 180) % 360 - 180)
            for i in (-1, 0, 1) for j in (-1, 0, 1)}


def _reads(root: str, tiles: set) -> bool:
    """Can a vector step of the middle one of ``tiles`` read the pack?"""
    from auto_patch_v2.airport.dsf import dsf_path_in_pack
    from tile_bundle import pack_dev
    if os.path.isfile(os.path.join(root, "library.txt")):
        return True
    nav = PACKS.earth_nav_data(root)
    if os.path.isdir(nav):
        if any(os.path.isfile(dsf_path_in_pack(root, *t)) for t in tiles):
            return True
        if os.path.isfile(os.path.join(nav, "apt.dat")):
            airports = SCENERY._pack_airports(os.path.realpath(root))
            if not airports or any(
                    a.lat is None or a.lon is None
                    or (int(a.lat // 1), int(a.lon // 1)) in tiles
                    for a in airports):
                return True
    return bool(pack_dev.shipped_packages(os.path.realpath(root)))


def rows(scenery_dir: str, lat: int, lon: int, own=(), known=None):
    """``[enabled names in ini order, disabled names sorted]`` of the rows
    tile ``(lat, lon)`` can read, or ``"absent"`` without an ini.  ``own``:
    the names of the pack this build writes; ``known``: the rows a record
    holds (module doc, the pack not on disk)."""
    ini = os.path.join(scenery_dir, PACKS.INI_FILENAME)
    if not os.path.isfile(ini):
        return "absent"
    lat, lon = int(lat), int(lon)
    kept = {name for part in known for name in part} \
        if isinstance(known, (list, tuple)) else set()
    answers = SCENERY.held(_READ, scenery_dir, dict).setdefault((lat, lon), {})
    tiles = _around(lat, lon)

    def keyed(name: str) -> bool:
        if name in own or name.startswith("zOrtho4XP_"):
            return False
        if SCENERY._is_our_pack(name):
            return True
        root = os.path.join(scenery_dir, name)
        if not os.path.isdir(root):
            return name in kept
        if name not in answers:
            answers[name] = _reads(root, tiles)
        return answers[name]

    enabled, disabled = PACKS.parse_ini(ini)
    return [[n for n in enabled if keyed(n)],
            sorted(n for n in disabled if keyed(n))]
