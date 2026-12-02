"""THE 3D TREES OFFER in the object stage (issue #1360).

Owner (2026-10-26): "When building a tile, if we are also modifying an
airport, identify if the airport uses x-plane 11 style .for resources
that are the old flat planes, and ask the user if they would like to
update their resources to point to the equivalent 3D x-plane 12
resources."

WHERE.  Beside the missing-art check (``object_stage._art_stage``), for
every pack the object stage is about to read: so only a pack the build
modifies, never with "Modify custom airports" off, and a lane build
(measure-only) only reports.  The check itself is
``auto_patch_v2.airport.pack_forests``; the rewrite is
``dsf_write.write_pack(forests=)``, which keeps the pristine DSF as its
``.anchor_bak`` and re-applies the accepted upgrade on every later write.

THE ANSWER IS THE USER'S, PER PACK (:func:`pack_choice`): "Update" and
"Never for this pack" are remembered in the engine's own preferences
folder, never in the pack; "Not now" is not remembered, so the next
build asks again.  A pack the user said Update for is upgraded by later
builds without asking (a new tile, a pack update) and the event says
so; Undo (:func:`forest_choice` ``"undo"``) puts the original
definitions back — the pristine file itself when nothing else of ours
is in the DSF — and forgets the answer.

Nothing here raises into the build: a failed check or write is one log
line and the airport's object stage goes on.
"""
from __future__ import annotations

import os
import traceback
import typing as _t

from auto_patch_v2.airport import pack_choice as _PC
from auto_patch_v2.airport.pack_choice import relative as _relative

from . import pack_rewrite as _PR

__all__ = ["ACTIONS", "CHOICES_NAME", "forest_choice", "forest_stage"]

#: the per-pack answers, beside the remembered data-root choice
CHOICES_NAME = "pack_forest_choices.json"
#: the actions of the ``pack_forests`` command
ACTIONS = ("update", "never", "undo")


def choices_path() -> str:
    return _PC.store_path(CHOICES_NAME)


def pack_choice(pack_root: str) -> str:
    """``"update"`` | ``"never"`` | ``""`` (ask)."""
    return _PC.read(choices_path(), pack_root)


def set_pack_choice(pack_root: str, choice: str) -> None:
    """Remember (or, with ``""``, forget) the user's answer for a pack."""
    _PC.write(choices_path(), pack_root, choice)


class PackForests(_t.NamedTuple):
    """One pack tile DSF's old forests: what the pristine file declares,
    and the upgrade the live file already carries."""

    pack_name: str
    dsf_path: str
    old: tuple                 # ``pack_forests.OldForest`` rows
    upgraded: dict             # the recorded renames, {} = none
    version: int = 0           # the rules the recorded one was written under
    climate: _t.Any = None     # ``pack_climate.Climate`` of the tile (#1965)

    @property
    def renames(self) -> dict:
        from auto_patch_v2.airport import pack_forests as _pf
        return _pf.renames_of(self.old)

    @property
    def current(self) -> bool:
        """The live DSF already carries exactly this upgrade, written
        under today's rules (``pack_forests.UPGRADE_VERSION``, #1920)."""
        from auto_patch_v2.airport import pack_forests as _pf
        return (bool(self.upgraded) and self.upgraded == self.renames
                and self.version == _pf.UPGRADE_VERSION)


def check(pack_root: str, lat: int, lon: int, *,
          read_only: bool) -> PackForests | None:
    """THE CHECK for one pack's tile DSF, or ``None`` when there is
    nothing to judge (``object_stage.pack_dump``, or no library index)."""
    from auto_patch_v2.airport import backup_state as _bs
    from auto_patch_v2.airport import pack_forests as _pf
    from auto_patch_v2.airport.file_hash import sha256_file

    from . import agp_reader as _agp
    from .object_stage import pack_dump

    pd = pack_dump(pack_root, lat, lon, read_only=read_only)
    if pd is None:
        return None
    index = _agp.get_library_index(pd.xroot)
    if not index:
        # #1924: an EMPTY index (a pack copy outside the install) resolves
        # nothing, so the renames it "computes" are none; judging on it
        # re-applied the old record and stamped it current.  Nothing is
        # said, and the record keeps the rules it was written under.
        return None
    asked: list = []

    def climate():
        asked.append(_tile_climate(pd.xroot, lat, lon))
        return asked[-1]
    old = _pf.old_forests(
        pack_root, pd.dump_path, index,
        os.path.join(pd.xroot, "Resources", "default scenery"),
        lambda: _agp.other_export_names(pd.xroot), climate,
        lambda target: [row[1] for row in
                        _agp.export_files(pd.xroot).get(target.lower(), ())])
    if old is None:
        return None
    upgraded, version = {}, 0
    if old and os.path.isfile(pd.pristine) and pd.pristine != pd.dsf_path:
        entry = _bs.dsf_entry(_bs.read_record(pd.dsf_path),
                              os.path.basename(pd.dsf_path))
        upgraded = _pf.recorded(entry, sha256_file(pd.pristine))
        version = _pf.recorded_version(entry) if upgraded else 0
    return PackForests(pd.pack_name, pd.dsf_path, tuple(old), upgraded,
                       version, asked[0] if asked else None)


def _announce(pf: PackForests, pack_root: str, lat: int, lon: int,
              state: str, error: str = "", files: _t.Sequence[str] = ()) -> None:
    """The ``PackOldForests`` event (``UI.pack_old_forests``)."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import pack_forests as _pf
    UI.pack_old_forests(pack=pf.pack_name, pack_root=pack_root, lat=lat,
                        lon=lon, state=state, error=error,
                        can_update=bool(pf.renames), files=list(files),
                        **_pf.summary(pf.old))


def _write(pf: PackForests, pack_root: str, renames: dict) -> None:
    """The pack DSF written with ``renames`` as its forest upgrade and
    everything else of ours as recorded: every airport's placement edits
    and the omission the user accepted (#433)."""
    import O4_UI_Utils as UI
    dsf = pf.dsf_path
    backup = _PR.rewrite_dsf(pack_root, pf.pack_name, dsf, forests=renames)
    UI.vprint(0, f"  [pack] {pf.pack_name}: "
                 + (f"{len(renames)} tree or forest definition(s) now point at "
                    f"X-Plane 12 3D trees" if renames else
                    "the original tree and forest definitions are back")
                 + f" — rewrote {_relative(pack_root, dsf)} (the original is "
                   f"kept as {os.path.basename(backup)})")


def _upgrade(pf: PackForests, pack_root: str, lat: int, lon: int) -> str:
    """Write the upgrade and say so; returns the state announced."""
    try:
        _write(pf, pack_root, pf.renames)
    except Exception as exc:
        import O4_UI_Utils as UI
        UI.vprint(0, f"  [pack] {pf.pack_name}: the 3D trees could not be "
                     f"written ({exc}); the pack is as it was")
        UI.vprint(2, traceback.format_exc())
        _announce(pf, pack_root, lat, lon, "failed", str(exc))
        return "failed"
    _announce(pf, pack_root, lat, lon, "upgraded",
              files=[_relative(pack_root, pf.dsf_path)])
    return "upgraded"


def forest_stage(plan_, tile, *, writes: bool,
                 found: _t.Callable[[PackForests], _t.Any] | None = None) -> str:
    """The 3D trees step of ONE airport's pack, ahead of its placement
    write (which re-applies whatever this step recorded).  Returns what
    happened — ``""`` (nothing to say), ``"found"`` (the user is asked),
    ``"upgraded"``, ``"failed"``, ``"never"``, ``"current"`` — for the
    log and the twins.  ``found`` takes the check instead of the
    ``PackOldForests`` question (#1916: the trees are one row of the
    pack's adjustments, ``adjust_stage``).  Never raises."""
    import O4_UI_Utils as UI
    from auto_patch_v2.airport import pack_forests as _pf
    pack_root = getattr(plan_, "pack_root", "") or ""
    try:
        pf = check(pack_root, tile.lat, tile.lon, read_only=not writes)
    except Exception as exc:
        UI.vprint(1, f"  [pack] old-forest check skipped ({exc})")
        UI.vprint(2, traceback.format_exc())
        return ""
    if pf is None or not pf.old:
        return ""
    UI.vprint(1, "  " + _pf.log_line(pf.pack_name, pf.old))
    for line in _pf.target_lines(pf.old, pf.climate):
        UI.vprint(1, "    " + line)
    if pf.current:
        return "current"
    if not pf.renames and not pf.upgraded:
        return ""
    choice = pack_choice(pack_root)
    if choice == "never":
        return "never"
    # an upgrade the DSF carries was accepted: one written under older
    # rules is redone from the pristine file without asking (#1920)
    if writes and (choice == "update" or pf.upgraded):
        return _upgrade(pf, pack_root, tile.lat, tile.lon)
    if not pf.renames:
        return ""
    if found is not None:
        found(pf)
    else:
        _announce(pf, pack_root, tile.lat, tile.lon, "found")
    return "found"


def forest_choice(pack_root: str, action: str, lat: int | None = None,
                  lon: int | None = None) -> dict:
    """THE USER'S ANSWER, outside a build (the ``pack_forests`` command).

    * ``"update"`` — remember it and upgrade the tile's DSF now;
    * ``"never"`` — remember it; nothing is written;
    * ``"undo"`` — forget the answer and put the original definitions
      back in every DSF of the pack carrying an upgrade (only the tile's
      with ``lat``/``lon``).

    Returns the ``PackOldForests`` fields with ``state`` (``"upgraded"``
    | ``"never"`` | ``"undone"`` | ``"none"`` | ``"failed"``).  Never
    raises."""
    import O4_UI_Utils as UI
    out = {"pack": os.path.basename(os.path.normpath(pack_root or "")),
           "pack_root": pack_root, "lat": int(lat or 0), "lon": int(lon or 0),
           "state": "none", "error": "", "files": []}
    try:
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        if not os.path.isdir(pack_root or ""):
            raise ValueError(f"not a scenery pack folder: {pack_root!r}")
        if action == "never":
            set_pack_choice(pack_root, "never")
            out["state"] = "never"
        elif action == "undo":
            set_pack_choice(pack_root, "")
            out["files"] = undo(pack_root, lat, lon)
            out["state"] = "undone" if out["files"] else "none"
        else:
            set_pack_choice(pack_root, "update")
            pf = check(pack_root, int(lat or 0), int(lon or 0),
                       read_only=False)
            if pf is not None and pf.renames:
                out["state"] = ("upgraded" if pf.current else
                                _upgrade(pf, pack_root, int(lat or 0),
                                         int(lon or 0)))
                return out              # _upgrade announced it
    except Exception as exc:
        out["state"], out["error"] = "failed", str(exc)
        UI.vprint(0, f"  [pack] {out['pack']}: 3D trees {action} failed ({exc})")
        UI.vprint(2, traceback.format_exc())
    UI.pack_old_forests(**out)
    return out


def undo(pack_root: str, lat: int | None = None,
         lon: int | None = None) -> list[str]:
    """Put the original forest definitions back in the pack's DSFs that
    carry an upgrade; returns the files rewritten (pack-relative).  A DSF
    holding nothing else of ours gets its pristine file back byte for
    byte and its record entry dropped; one that does is written again
    without the upgrade (``pack_rewrite.undo_recorded``)."""
    from auto_patch_v2.airport import pack_forests as _pf
    name = os.path.basename(os.path.normpath(pack_root))
    return _PR.undo_recorded(
        pack_root, lat, lon, _pf.RECORD_KEY,
        lambda dsf: _write(PackForests(name, dsf, (), {}), pack_root, {}))


# ── THE TILE'S CLIMATE (issue #1965) ─────────────────────────────────────
# X-Plane 12's own Global Scenery tile names its landclass terrains and
# forests with climate tags; ``pack_climate`` reads the climate from those
# names.  Only the DSF's DEFINITIONS are read: DSFTool streams the dump to
# a pipe and is stopped at the first non-definition row
# (``O4_DSFTool.head``; under a second, nothing written).  Without a Global
# Scenery tile, or when DSFTool cannot read it, the latitude band stands
# in.  Memoised per tile and file.

#: Global Scenery packs under ``<X-Plane>/Global Scenery`` (X-Plane's
#: installer names, ``O4_Default_Terrain_Map``)
_PACKS = ("X-Plane 12 Global Scenery", "X-Plane 12 Demo Areas")
#: the dump's definition rows (and its preamble) — anything else ends them
_HEADER = ("PROPERTY", "TERRAIN_DEF", "OBJECT_DEF", "POLYGON_DEF",
           "NETWORK_DEF", "RASTER_DEF", "DIVISIONS", "HEIGHTS", "I", "A", "800",
           "DSF2TEXT", "#", "")

_MEMO: dict[tuple[str, float], _t.Any] = {}


def _global_dsf(xroot: str, lat: int, lon: int) -> str | None:
    """The tile's Global Scenery DSF under the X-Plane folder ``xroot``;
    ``None`` when none is installed."""
    import O4_File_Names as FNAMES
    rel = os.path.join("Earth nav data", FNAMES.long_latlon(lat, lon) + ".dsf")
    roots = [os.path.join(xroot or "", "Global Scenery", p) for p in _PACKS]
    return next((os.path.join(r, rel) for r in roots
                 if os.path.isfile(os.path.join(r, rel))), None)


def _definitions(dsf: str) -> list[str]:
    import O4_DSFTool as _dsftool

    from .dsf_reader import _dsftool_path
    tool = _dsftool_path()
    if tool is None:
        return []
    lines = _dsftool.head([tool, "--dsf2text", dsf, "-"],
                          lambda ln: ln.split(" ", 1)[0].strip() not in _HEADER)
    return [ln.split(" ", 1)[1] for ln in lines
            if ln.endswith((".ter", ".for")) and " " in ln]


def _tile_climate(xroot: str, lat: int, lon: int):
    """``pack_climate.Climate`` of the tile: X-Plane 12's own, else the
    latitude band's (module doc).  Never raises."""
    from auto_patch_v2.airport import pack_climate as _pc
    dsf = _global_dsf(xroot, lat, lon)
    if dsf is None:
        return _pc.latitude_climate(lat + 0.5)
    try:
        key = (dsf, os.path.getmtime(dsf))
    except OSError:
        return _pc.latitude_climate(lat + 0.5)
    if key not in _MEMO:
        try:
            names = _definitions(dsf)
        except Exception:
            names = []
        _MEMO[key] = (_pc.climate_of_names(names)
                      or _pc.latitude_climate(lat + 0.5))
    return _MEMO[key]
