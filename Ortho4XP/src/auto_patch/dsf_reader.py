"""The OBJECT STAGE's DSF reader: DSFTool text dumps, object placements,
and the OBJ8 structure / ground-paint footprints read from them.

DSF (Distribution Scenery File) is X-Plane's binary scenery format.  We
don't reimplement DSF binary parsing; X-Plane ships ``DSFTool`` which
converts DSF→text losslessly, and Ortho4XP bundles it for all three
platforms under ``Utils/{lin,mac,win}/``.  This module:

  1. Locates the platform's ``DSFTool`` binary (:func:`_dsftool_path`).
  2. Runs ``DSFTool --dsf2text`` on a DSF and caches the dump under its
     content tag (:func:`ensure_dsf_text_path`; the v2 airport load reads
     the same dumps through ``auto_patch_v2.airport.dsf``).
  3. Walks ``OBJECT_DEF`` / ``OBJECT`` placements and reads the OBJ8
     structures and ground-paint patches the object stage seats.

The draped-POLYGON reader (pavement and facade rings) is v2's
``auto_patch_v2.airport.dsf.read_dump``; v1's copy, unreached by any build,
was deleted in #740 wave F (#852) together with the v1 apt.dat reader whose
bezier helpers it borrowed.

Returns are in lat/lon (EPSG:4326).  The caller is responsible for
projecting to its local meter coordinate system.
"""
from __future__ import annotations

import math
import os
import platform
import subprocess
import tempfile
import threading

import O4_File_Names as FNAMES
import O4_UI_Utils as UI


# Decorative sub-namespaces of the stock pavement library — line
# markings, direction signs, etc. that share path namespace with bulk
# pavement.  NOTE: "shoulder" is intentionally NOT skipped — runway
# / taxiway shoulders are real paved surface the patch should keep
# (user 2026-05-21); only paint / signage / decals are excluded.
_PAVEMENT_SKIP = (
    "/lines/",
    "/markings/",
    "/lights/",
    "/decals/",
    "DirSigns",
)


def _dsftool_path() -> str | None:
    """Return the platform's bundled DSFTool binary, or None."""
    # Mirror the layout O4_Mesh_Utils uses for Triangle4XP.
    base = FNAMES.Utils_dir
    sysname = platform.system().lower()
    if sysname == "darwin":
        cand = os.path.join(base, "mac", "DSFTool")
    elif sysname == "windows":
        cand = os.path.join(base, "win", "DSFTool.exe")
    else:
        cand = os.path.join(base, "lin", "DSFTool")
    if os.path.isfile(cand):
        return cand
    return None


# Decorative namespaces/tokens (``_is_pavement_object``'s veto): painted
# overlays (runway signs, safety-area stripes,
# taxi lines) routinely declare ``SURFACE asphalt|concrete`` because
# their authors match the pavement they sit on — admitting them mints
# 4 m² "pavement" sign patches on grass shoulders (KCLT ships 56
# DrapedRwySigns placements with SURFACE concrete).  These are the
# decorative tokens of the name filter WITHOUT the terrain words —
# a terrain-worded path with a declared hard surface is trusted.
_DECORATIVE_SKIP_TOKENS = _PAVEMENT_SKIP + (
    "sign", "line", "marking", "decal", "paint", "logo",
    "grunge", "stain", "skid", "crack_line",
)


def _pack_root_for_dsf(dsf_path: str) -> str | None:
    """Scenery-pack directory a DSF belongs to
    (``<pack>/Earth nav data/<subdir>/<tile>.dsf`` → ``<pack>``)."""
    try:
        pack = os.path.dirname(os.path.dirname(os.path.dirname(dsf_path)))
        return pack if os.path.isdir(pack) else None
    except (OSError, ValueError):
        return None


# Memoized DSFTool text dumps, keyed by (abspath, mtime).  Every object
# reader below walks the SAME DSF; this keeps the conversion AND the
# (potentially tens-of-MB) ``readlines`` to ONCE per DSF per process
# instead of once per caller.  Keyed on mtime so a rebuilt DSF
# re-converts and re-reads.
_DSF_LINES_CACHE: dict[tuple[str, float], list[str]] = {}


#: ``(abspath, mtime, size) -> tag`` — the content digest of a DSF is
#: read once per file per process.  ``ensure_dsf_text_path`` is called by
#: every reader that walks the same DSF and a tile DSF is megabytes.
_DSF_CONTENT_TAG_CACHE: dict[tuple[str, float, int], str] = {}


def dsf_content_tag(dsf_path: str) -> str:
    """The 8-hex tag that names a DSF's text dump: sha256 over the DSF's
    OWN BYTES (RULINGS 2026-09-11m).

    Keyed by path — what it was until the object stage started WRITING
    the pack's DSF — a dump is named for where the file lives, so the
    same path serves one entry for two different files: app 1.0.313
    rewrote LEMD's DSF in place and the next build's plan read re-derived
    from the WRITTEN file under the pristine file's name, planning 3,934
    placements against a 3,021-row dump.  Content is the only key that
    distinguishes them.  mtime staleness stays as a SECOND guard in
    :func:`ensure_dsf_text_path`.

    Falls back to ``sha1(abspath)[:8]`` when the bytes cannot be read
    (a vanished/unreadable file), which is the pre-11m behaviour and
    keeps the caller's ``None`` paths intact."""
    import hashlib
    try:
        st = os.stat(dsf_path)
        key = (os.path.abspath(dsf_path), st.st_mtime, st.st_size)
    except OSError:
        return hashlib.sha1(
            os.path.abspath(dsf_path).encode("utf-8")).hexdigest()[:8]
    hit = _DSF_CONTENT_TAG_CACHE.get(key)
    if hit is not None:
        return hit
    h = hashlib.sha256()
    try:
        with open(dsf_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return hashlib.sha1(
            os.path.abspath(dsf_path).encode("utf-8")).hexdigest()[:8]
    tag = h.hexdigest()[:8]
    _DSF_CONTENT_TAG_CACHE[key] = tag
    return tag


#: How long one ``DSFTool --dsf2text`` may run before it is stopped.
_DSF2TEXT_TIMEOUT_S = 120.0


def _default_pack_text_cache_path(cache_dir: str, dsf_path: str) -> str:
    """Filename for the text cache, keyed by the DSF's CONTENT
    (:func:`dsf_content_tag`).

    ``airport_mod_cache_dir`` folders are named by pack basename alone,
    so same-named packs/tiles (a second X-Plane install, test fixtures)
    must never be able to serve one another's dump on mtime luck — and
    since 11m the same PATH must not serve two different files either
    (the object stage rewrites the pack's DSF in place; the pristine
    ``.dsf.anchor_bak`` beside it is what the read frame resolves to)."""
    return os.path.join(
        cache_dir, f"{os.path.basename(dsf_path)}.{dsf_content_tag(dsf_path)}.text")


def ensure_dsf_text_path(dsf_path: str,
                         cache_dir: str | None = None, *,
                         raise_on_failure: bool = False) -> str | None:
    """Return the path to the DSFTool ``--dsf2text`` output for a DSF,
    running the conversion only when the cached ``<dsf>.text`` is
    missing or stale.

    Shared helper (extracted so ``O4_Default_Terrain_Map`` can stream
    the same cached text dump line by line without loading it fully into
    memory the way ``_load_dsf_text`` does).  The conversion is the
    expensive step — DSFTool transparently decompresses 7z DSFs — and it
    is keyed on the ``<dsf>.text`` mtime versus the source DSF mtime, so
    a rebuilt DSF re-converts.  Returns None on any failure (missing
    file/tool, conversion error) and prints the same warnings
    ``_load_dsf_text`` historically printed.

    With ``cache_dir=None`` (the default) the dump is cached under the
    pack's ``airport_mod_cache_dir`` — USER RULING 2026-07-15:
    Ortho4XP-only caches never litter scenery pack folders.  A legacy
    in-pack ``<dsf>.text`` from an earlier run is cleaned up on sight:
    migrated into the cache when still fresh (the dump is expensive —
    never thrown away while valid), removed when stale.  Only when no
    pack root resolves (a bare DSF outside any ``Earth nav data`` tree —
    probes, fixtures) does the dump still land next to the DSF.

    The dump is written ATOMICALLY (``dsf_write.dump``, #560): a DSFTool
    run that crashes, times out or is killed leaves nothing under the
    dump's name, and an EMPTY dump already there (the litter of an older
    engine) is re-derived, never served.  ``raise_on_failure=True`` is for
    the callers that REQUIRE the dump (the pack refresh before a build):
    a DSF that exists but cannot be dumped raises ``DsfToolError`` with
    the real cause instead of answering ``None``.
    """
    if not dsf_path or not os.path.isfile(dsf_path):
        return None
    try:
        mtime = os.path.getmtime(dsf_path)
    except OSError:
        return None

    tool = _dsftool_path()
    if tool is None:
        where = os.path.join(FNAMES.Utils_dir, platform.system().lower())
        if raise_on_failure:
            from auto_patch_v2.airport.dsf import content_keyed_dump
            from auto_patch_v2.airport.dsf_dump import DsfToolError
            cached = cache_dir and content_keyed_dump(cache_dir, dsf_path)
            if cached:
                return cached
            raise DsfToolError(
                f"the DSFTool program is missing from {where}, so "
                f"{dsf_path} cannot be converted to text")
        UI.vprint(1,
            "  [dsf-reader] WARN: DSFTool binary not found at "
            f"{where}; DSF data will not be loaded.")
        return None

    text_path = None
    if cache_dir is None:
        # Resolve the owning pack only for a genuinely pack-shaped path
        # (an ``Earth nav data`` component, grouped or flat layout) — a
        # blind ``_pack_root_for_dsf`` hop on a bare fixture/probe DSF
        # would claim an arbitrary grandparent directory as a "pack".
        parent = os.path.dirname(os.path.abspath(dsf_path))
        grandparent = os.path.dirname(parent)
        if os.path.basename(parent) == "Earth nav data":
            pack_root = grandparent
        elif os.path.basename(grandparent) == "Earth nav data":
            pack_root = os.path.dirname(grandparent)
        else:
            pack_root = None
        pack_cache_dir = airport_mod_cache_dir(pack_root)
        if pack_cache_dir is None:
            # No pack to keep clean — legacy behaviour, alongside.
            cache_dir = os.path.dirname(dsf_path)
        else:
            cache_dir = pack_cache_dir
            text_path = _default_pack_text_cache_path(cache_dir, dsf_path)
            # Litter cleanup (ruling 2026-07-15): migrate a fresh legacy
            # in-pack dump into the cache, remove a stale one.  Best
            # effort — a read-only pack keeps its litter untouched.
            in_pack_text = dsf_path + ".text"
            try:
                if os.path.isfile(in_pack_text):
                    migrated_is_fresh = (
                        os.path.isfile(text_path)
                        and os.path.getmtime(text_path) >= mtime)
                    if (os.path.getmtime(in_pack_text) >= mtime
                            and not migrated_is_fresh):
                        import shutil
                        os.makedirs(cache_dir, exist_ok=True)
                        if os.path.isfile(text_path):
                            os.remove(text_path)
                        shutil.move(in_pack_text, text_path)
                    else:
                        os.remove(in_pack_text)
            except OSError:
                pass
    if text_path is None:
        # 11m: the explicit-``cache_dir`` branch is content-keyed too —
        # the untagged ``<basename>.text`` is the name that let a
        # rewritten DSF serve its own pristine dump.  A LEGACY untagged
        # dump already on disk is still ADOPTED while it is fresh (never
        # re-dumped, never rewritten): the default-terrain cache under
        # the shared data repo must not be re-derived by a re-key, and a
        # build has no licence to write it.
        text_path = _default_pack_text_cache_path(cache_dir, dsf_path)
        if not os.path.isfile(text_path):
            legacy = os.path.join(
                cache_dir, os.path.basename(dsf_path) + ".text")
            try:
                if (os.path.isfile(legacy)
                        and os.path.getmtime(legacy) >= mtime
                        and os.path.getsize(legacy) > 0):
                    return legacy
            except OSError:
                pass
    # Re-convert if text is missing, older than the DSF, or EMPTY — a
    # 0-byte dump is a DSFTool run that died before writing (#60: Global
    # Airports ``+47+007.dsf.fa60276f.text``, 0 bytes since 07-23), never
    # a DSF with no content (every dump carries its header).
    needs_convert = (not os.path.isfile(text_path)
                     or (os.path.getmtime(text_path) < mtime)
                     or os.path.getsize(text_path) == 0)
    if needs_convert:
        # #370: the dump is located by the DSF's CONTENT before DSFTool is
        # asked for another — the object stage renames the pristine DSF to
        # ``.anchor_bak``, and its dump is already here under the old name.
        from auto_patch_v2.airport.dsf import content_keyed_dump
        renamed = content_keyed_dump(cache_dir, dsf_path)
        if renamed:
            return renamed
        # A SPAWN IS A WRITE DECLARATION (#159, RULINGS 2026-09-30bs), and
        # here the honest answer is to pick a lawful destination rather
        # than refuse: this dump is DERIVED cache, identical wherever it
        # lands, and DSFTool is a CHILD PROCESS whose write into the shared
        # ``Airport_mod_cache`` passes no Python guard — which is why
        # ``build_airport.py`` has to refuse a missing dump UP FRONT
        # (``missing_pack_dsf_dumps``, ``tools/INDEX.md``).  Asked BEFORE
        # the spawn, an armed guard sends the dump to the temp file this
        # call already falls back to, so no corpus write is attempted, no
        # refusal is recorded, and the reader still gets its text.
        scratch = None
        if _external_write_refused(text_path):
            handle = tempfile.NamedTemporaryFile(
                suffix=".dsf.text", delete=False)
            text_path = scratch = handle.name
            handle.close()
            cache_dir = os.path.dirname(text_path)
        # ONE dsf2text implementation, atomic (#560): ``dsf_write.dump``
        # has DSFTool write a ``.partial`` beside the dump and renames it
        # only after a clean exit, so a crash never leaves an empty file
        # under the dump's name.  Its launch keywords are LOAD-BEARING
        # (RULINGS 2026-09-14bu: ``close_fds=False`` makes CPython take
        # ``posix_spawn()``, never ``fork()`` — after GDAL has warped in
        # this process a forked child segfaults in PROJ's atfork handler
        # before ``exec``).
        from auto_patch_v2.airport.dsf_dump import DsfToolError, dump
        try:
            try:
                os.makedirs(cache_dir, exist_ok=True)
                dump(dsf_path, text_path, tool, timeout=_DSF2TEXT_TIMEOUT_S)
            except (OSError, DsfToolError) as first:
                # Some platforms do not allow writing where the cache
                # lives, and DSFTool reports that as a plain failure: try
                # once more into a temp file (the dump is derived data,
                # identical anywhere).  Never after a timeout, never twice.
                if scratch or getattr(first, "timed_out", False):
                    raise
                handle = tempfile.NamedTemporaryFile(
                    suffix=".dsf.text", delete=False)
                text_path = scratch = handle.name
                handle.close()
                try:
                    dump(dsf_path, text_path, tool,
                         timeout=_DSF2TEXT_TIMEOUT_S)
                except (OSError, DsfToolError):
                    raise first from None
        except (OSError, subprocess.SubprocessError, DsfToolError) as exc:
            if scratch:
                try:
                    os.remove(scratch)
                except OSError:
                    pass
            if raise_on_failure:
                raise DsfToolError(
                    f"{dsf_path} could not be converted to text: {exc}"
                ) from exc
            UI.vprint(1,
                f"  [dsf-reader] WARN: DSFTool failed on "
                f"{os.path.basename(dsf_path)}: {exc}")
            return None
    return text_path


def _external_write_refused(path) -> bool:
    """Would an ARMED shared-repo write guard refuse a CHILD PROCESS
    writing ``path``?  ``False`` when no guard is armed (#159).

    Asks ``O4_External_Writes`` — the one site that does the lookup — and
    answers ``False`` on any import failure, because a missing helper must
    never stop a DSFTool run.
    """
    try:
        import O4_External_Writes as EXTWRITE
        return EXTWRITE.refusal_for(path) is not None
    except Exception:
        return False


def _load_dsf_text(dsf_path: str,
                   cache_dir: str | None = None) -> list[str] | None:
    """Return the DSFTool ``--dsf2text`` lines for a DSF (memoized).

    Runs DSFTool only when the cached ``<dsf>.text`` is missing/stale,
    and reads the text from disk only ONCE per DSF per process (shared
    across every reader that walks the same DSF).  Returns None on any
    failure (missing file/tool, conversion error).
    """
    if not dsf_path or not os.path.isfile(dsf_path):
        return None
    try:
        mtime = os.path.getmtime(dsf_path)
    except OSError:
        return None
    ckey = (os.path.abspath(dsf_path), mtime)
    cached = _DSF_LINES_CACHE.get(ckey)
    if cached is not None:
        return cached

    text_path = ensure_dsf_text_path(dsf_path, cache_dir)
    if text_path is None:
        return None

    try:
        with open(text_path, "r", encoding="utf-8",
                  errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return None
    _DSF_LINES_CACHE[ckey] = lines
    return lines


# The building-facade detector is v2's ``airport.dsf.building_role_for_def``
# (wave F, #852: v1's ``_building_role_for_def`` was its identical body).
def _read_dsf_object_placements(
        lines: list[str], accept_fn,
) -> list[tuple[str, float, float, float]]:
    """Walk ``OBJECT_DEF`` / ``OBJECT`` placements over an already-loaded
    DSF text dump.

    Returns ``(def_path, lon, lat, heading_deg)`` for each placement
    whose ``OBJECT_DEF`` path satisfies ``accept_fn``.  Mirrors the
    POLYGON_DEF index-table pattern: ``OBJECT_DEF``\\ s are numbered
    0..N in declaration order; an ``OBJECT`` / ``OBJECT_MSL`` /
    ``OBJECT_AGL`` instruction references one by index, followed by
    lon, lat and (for MSL/AGL, after the elevation field) the heading
    in degrees clockwise from true north.
    """
    accepted: dict[int, str] = {}
    idx = 0
    for line in lines:
        if line.startswith("OBJECT_DEF"):
            tok = line.strip().split(maxsplit=1)
            path = tok[1].strip() if len(tok) > 1 else ""
            if accept_fn(path):
                accepted[idx] = path
            idx += 1
    if not accepted:
        return []
    out: list[tuple[str, float, float, float]] = []
    for line in lines:
        if not line.startswith("OBJECT"):
            continue
        tok = line.split()
        kw = tok[0]
        if kw == "OBJECT":
            hi = 4                       # idx lon lat HEADING
        elif kw in ("OBJECT_MSL", "OBJECT_AGL"):
            hi = 5                       # idx lon lat ELEV HEADING
        else:                            # OBJECT_DEF and unknowns
            continue
        try:
            oi = int(tok[1])
            lon = float(tok[2])
            lat = float(tok[3])
            heading = float(tok[hi]) if len(tok) > hi else 0.0
        except (ValueError, IndexError):
            continue
        p = accepted.get(oi)
        if p is not None:
            out.append((p, lon, lat, heading))
    return out


# ── OBJ8 scenery objects as buildings (Phase 1 of the DSF object
# integration — docs/dsf_object_integration_spec.md section 4-W6) ────
#
# Resolved OBJ8 geometry, keyed on (absolute path, mtime): a replaced
# ``.obj`` file re-parses here, matching the ``_DSF_LINES_CACHE`` idiom
# above.
_OBJECT_GEOMETRY_CACHE: dict = {}


def _load_object_geometry(physical_path: str):
    """Parse an OBJ8 file through ``obj8_reader.load_object_file``,
    memoized on ``(absolute path, mtime)``.  Returns ``None`` when the
    file is missing or unparsable."""
    from . import obj8_reader as _OBJ8
    try:
        cache_key = (os.path.abspath(physical_path),
                     os.path.getmtime(physical_path))
    except OSError:
        return None
    cached = _OBJECT_GEOMETRY_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        geometry = _OBJ8.load_object_file(physical_path)
    except (OSError, ValueError):
        return None
    _OBJECT_GEOMETRY_CACHE[cache_key] = geometry
    return geometry


def airport_mod_cache_dir(pack_root: str) -> str | None:
    """Directory for Ortho4XP-only sidecar caches of one scenery pack.

    USER RULING (Noah, 2026-07-15): cache files used only by Ortho4XP
    must NOT clutter airport scenery pack folders — they live under the
    Ortho4XP data root at ``Airport_mod_cache/<pack folder name>/``.
    (Backups such as ``.anchor_bak`` explicitly STAY in-pack next to the
    files they back up; this helper is for caches only.)

    The directory is NOT created here — writers ``os.makedirs(...,
    exist_ok=True)`` right before writing, readers just probe with
    ``isfile``.  The root comes from
    ``O4_File_Names.airport_mod_cache_root()``: with no override, in a
    source checkout that follows the current working directory at call
    time (load-bearing legacy behavior elsewhere — never cache this
    result at import time); in the packaged app it is the user-chosen
    data root; under ``O4_AIRPORT_MOD_CACHE_DIR`` it is that directory.

    Returns ``None`` when ``pack_root`` is falsy or not a directory."""
    if not pack_root or not os.path.isdir(pack_root):
        return None
    import O4_File_Names as _FNAMES
    pack_name = os.path.basename(os.path.abspath(pack_root))
    return os.path.join(_FNAMES.airport_mod_cache_root(), pack_name)


# ── Pack-sidecar footprint cache (mirrors the object-terrain
# classification cache in ``object_terrain_assembly``) ────────────────
#
# Bump when the partition / footprint logic changes shape in a way that
# would make an old cached ring set wrong — invalidates every footprint
# sidecar.
# 2: portal-face exclusions (EGGW); 3: terrain classifier refuses stock
# library (lib/...) resources, changing the terrain-exclusion pass output
# v4: name-vouched building resources (hangar/terminal library paths)
# bypass the slab/mast + sparse-fill heuristics in
# object_footprints.structure_ring (owner CYXY 2026-07-28 — the stock
# arched hangar measured tall-base fill 0.001 and was culled).
# v5: R18-2 building evidence — the ring ROLE now carries the vertical
# evidence verdict, so a v4 sidecar's rings are all stamped "object"
# and would vouch every phantom pad they hold.
# v6: the SEGMENTED-LINEAR-FEATURE demotion (owner item 3, LEMD) runs
# inside this computation, so a v5 sidecar's rings still carry the
# pre-demotion roles — LEMD's seven building1..building7 pads among them.
# v7: STRUCTURE-WALLS FOOTPRINTS (owner 2026-08-30e, HECA building79) —
# a qualifying structure now contributes the plan silhouette of its own
# solid geometry, one ring per disjoint part, instead of its convex
# hull.  A v6 sidecar holds the hulls (building79's five buildings and
# the apron between them as ONE 100,886 m² pad), so it must not be
# served here.
#
# 7 -> 8 (owner 2026-08-31c, "building100 is covering 2 buildings"): a
# part welded only by a member thinner than
# ``object_footprints.FOOTPRINT_CONNECTOR_NECK_M`` is now split at that
# isthmus, so a v7 sidecar holds the under-split parts.
# 9: INTERIOR_CUTOUT stays in the pool (RULINGS 2026-11-09a (15)).
_OBJECT_FOOTPRINT_CACHE_VERSION = 9

# Ring roles for the OBJ8 structure footprint reader (R18-2).  The role
# carries the VERTICAL half of the building-evidence verdict; the
# pipeline OR-s it with the OSM half.  ``OBJECT_BUILDING_ROLE`` is the
# historical ``"object"`` literal every existing consumer discards.
OBJECT_BUILDING_ROLE = "object"
OBJECT_BUILDING_UNVOUCHED_ROLE = "object_unvouched"

# Sidecar file name prefix; the full name carries the DSF stem
# (``o4_object_footprints_<dsf-stem>.cache``) so two DSFs of one pack
# never collide.  Lives under ``airport_mod_cache_dir`` — NOT in the
# pack (user ruling 2026-07-15, no Ortho4XP clutter in scenery packs).
_OBJECT_FOOTPRINT_SIDECAR_PREFIX = "o4_object_footprints"

# Pre-ruling in-pack sidecar name, removed on sight (legacy cleanup).
_OBJECT_FOOTPRINT_LEGACY_SIDECAR_NAME = "o4_object_footprints.cache"


def remove_legacy_pack_sidecar(pack_root: str, name: str) -> None:
    """Remove a pre-ruling in-pack sidecar (user ruling 2026-07-15: no
    Ortho4XP clutter in scenery packs), swallowing every OSError.

    THE ONE implementation for every legacy-sidecar cleanup site
    (footprints, road networks, terrain classification).  Existence-
    checked so a clean pack never sees a write syscall: the suite's
    X-Plane-install write guard (tests/conftest.py, 2026-08-29) refuses
    ANY write under the install, and the previous unconditional no-op
    ``os.remove`` calls either failed every layout-building test outright
    or — where the engine's broad ``except Exception`` swallowed the
    refusal — silently degraded the build (object-bridge solve-side pins
    skipped) and failed the test at the guard's teardown audit instead."""
    legacy = os.path.join(pack_root, name)
    if os.path.lexists(legacy):
        try:
            os.remove(legacy)
        except OSError:
            pass


def _object_footprint_sidecar(
    dsf_path: str,
    pack_root: str | None,
    contact_epsilon_metres: float,
    minimum_reach_metres: float,
    gate_constants: tuple[float, ...] = (),
    sidecar_prefix: str = _OBJECT_FOOTPRINT_SIDECAR_PREFIX,
    cache_version: int = _OBJECT_FOOTPRINT_CACHE_VERSION,
    cache_dir: str | None = None,
) -> tuple[str | None, str | None]:
    """Sidecar path + input fingerprint for the pack footprint cache.

    ``sidecar_prefix`` / ``cache_version`` let the object-PAVEMENT reader
    (:func:`read_dsf_object_pavements`) keep its own sidecar file and
    version stream while sharing the fingerprint machinery — its result
    depends on the same inputs (the overlay DSF, every pack-local
    ``.obj``, its gate constants).

    The return value of :func:`read_dsf_object_buildings` is a pure
    function of everything hashed here, so a fingerprint match makes the
    cached ring set exactly reproducible.  The fingerprint (sha1, same
    style as ``object_terrain_assembly._classification_sidecar``) covers:

    * the overlay DSF (basename, size, mtime) — the placement list is
      read from it;
    * every ``.obj`` under the pack root, keyed on its PRISTINE state
      (relative path, size, mtime of the ``.anchor_bak`` original where
      this engine's own y-bake mutated the file, of the live file
      otherwise) — owner ruling 2026-08-13, "AIRPORT DERIVED CACHES KEY
      ON PRISTINE INPUTS", one implementation in
      :func:`object_rebake.pristine_object_fingerprint_entries`.  That
      IS the geometry parsed and partitioned: this reader loads from the
      backup when one exists (ruling R1 below), so the live stat block
      of a baked file was never an input.  The engine's own bake can
      therefore not invalidate this cache — it used to, every time, in
      the same run that wrote the sidecar (the sidecar is written before
      Phase 2 runs) — while an EXTERNAL edit still misses through
      ``object_rebake``'s own I-14 detection (a live sha matching
      neither the recorded backup nor the recorded written hash).
      THE ENGINE'S OWN SPLIT BODIES are left out when this DSF names
      none of them (:func:`_unread_minted_body`, issue #1706): the object
      stage writes ~2,400 fresh ``__b<k>_<tag>.obj`` files into EDDF's
      pack at the end of every build, and the pristine DSF this reader
      parses cannot reference one, so each build's new set moved the key
      of a reading that never opened them — the next build recomputed
      the whole footprint partition (EDDF: most of its 10 min "loading"
      step).  The same rule as the partition cache's (issue #362);
    * the two config constants that drive partitioning,
      ``DSF_OBJECT_CONTACT_EPSILON_M`` and ``DSF_OBJECT_MIN_REACH_M``
      (their float values enter the digest);
    * ``gate_constants`` — the building-pad footprint gates the ring set
      also depends on (defect 2026-07-17: the connector pre-filter flag /
      span / fill, the structure span gate, the area backstop, and the
      ``OBJECT_BRIDGE_TERRAIN`` terrain-feature exclusion that drops
      tunnel/bridge/deck resources from the pool); a change to any of
      them invalidates the cache, since the cached rings are computed
      under them;
    * :data:`_OBJECT_FOOTPRINT_CACHE_VERSION`.

    ACCEPTED RISK (identical to the classification cache): out-of-pack,
    ``library.txt``-resolved ``.obj`` resources are NOT fingerprinted —
    only files physically under the pack root are walked — so an edit to
    a shared library object elsewhere in the X-Plane install will not
    invalidate this cache.  Pack-local resources (the common case for the
    co-baked terminal ``.obj`` files this reader targets) are covered.

    The sidecar lives under :func:`airport_mod_cache_dir`, never in the
    pack (user ruling 2026-07-15); any pre-ruling in-pack sidecar found
    at the pack root is removed here so the pack stays clean.

    Returns ``(None, None)`` when no pack root is known (nowhere to key a
    sidecar on) or fingerprinting fails."""
    cache_directory = airport_mod_cache_dir(pack_root)
    if cache_directory is None:
        return None, None
    # Legacy cleanup (the point of the ruling): the old in-pack sidecar
    # would keep cluttering the pack — remove exactly that one filename
    # at the pack root.
    remove_legacy_pack_sidecar(pack_root, _OBJECT_FOOTPRINT_LEGACY_SIDECAR_NAME)
    import hashlib
    digest = hashlib.sha1()
    try:
        digest.update(str(cache_version).encode())
        dsf_stat = os.stat(dsf_path)
        digest.update(
            f"{os.path.basename(dsf_path)}:{dsf_stat.st_size}"
            f":{dsf_stat.st_mtime}".encode()
        )
        from .object_rebake import pristine_object_fingerprint_entries
        for entry in sorted(pristine_object_fingerprint_entries(
                pack_root, _unread_minted_body(dsf_path, cache_dir, pack_root))):
            digest.update(entry.encode())
        digest.update(
            f"epsilon:{float(contact_epsilon_metres)!r}"
            f":reach:{float(minimum_reach_metres)!r}".encode()
        )
        digest.update(
            (
                "gates:"
                + ":".join(repr(float(value)) for value in gate_constants)
            ).encode()
        )
    except OSError:
        return None, None
    dsf_stem = os.path.splitext(os.path.basename(dsf_path))[0]
    return (
        os.path.join(
            cache_directory,
            f"{sidecar_prefix}_{dsf_stem}.cache",
        ),
        digest.hexdigest(),
    )


def _unread_minted_body(dsf_path: str, cache_dir: str | None, pack_root: str):
    """``skip(relative_path, live_path)`` for
    ``object_rebake.pristine_object_fingerprint_entries``: True for an
    engine-minted split body (``obj8_split.is_minted_body``) that no
    ``OBJECT_DEF`` of this DSF names pack-relative — the path
    ``obj8_reader.resolve_object_resource`` tries first, and the only way
    a file inside the pack is reached.  ``None`` (skip nothing: the key
    as it always was) when the DSF's text cannot be read."""
    lines = _load_dsf_text(dsf_path, cache_dir)
    if not lines:
        return None
    from auto_patch_v2.airport.obj8_split import is_minted_body

    def _norm(p: str) -> str:
        return os.path.normcase(os.path.abspath(p))
    named = {_norm(os.path.join(pack_root, line.split(None, 1)[1].strip()))
             for line in lines
             if line.startswith("OBJECT_DEF") and len(line.split(None, 1)) == 2}
    return lambda rel, live: _norm(live) not in named and is_minted_body(live)


# ── In-process memo + per-DSF lock around the object readers ─────────
#
# The airport-insets phase resolves candidate packs per TILE, so every
# airport in a tile (OTHH, OTBD, OTBH…) asks for the SAME pack DSF, and
# those fetches run in a ThreadPoolExecutor: on a cold sidecar cache
# several threads miss the on-disk sidecar simultaneously and each
# re-runs the full OBJ8 parse + terrain classification + O(n²)
# contact-graph partition (minutes each on a large payware pack), with
# the pipeline's own read racing behind them — the sidecar dedupes runs
# of the PROCESS, never callers inside one.  The memo serves the
# finished ring set once per process (the ``_DSF_LINES_CACHE`` idiom);
# the per-DSF lock makes concurrent cold-cache callers WAIT for the
# first computation instead of duplicating it.  Keyed on the sidecar
# fingerprint, so everything that invalidates the sidecar (DSF mtime,
# pack ``.obj`` edits, the config gate constants) invalidates the memo
# too — and it inherits the sidecar's documented accepted risk that
# out-of-pack ``library.txt`` resources (and hence ``xplane_root``) are
# not part of the key.  With the sidecar cache disabled
# (``O4_OBJECT_FOOTPRINT_CACHE=0``) or no resolvable pack root there is
# no fingerprint and no memo/lock — "no read, no write" keeps meaning
# exactly that, and tests that monkeypatch reader internals with the
# gate off see every call recompute.
_OBJECT_READER_MEMO: dict[tuple[str, str, str], list] = {}
_OBJECT_READER_LOCKS: dict[str, threading.Lock] = {}
_OBJECT_READER_LOCKS_GUARD = threading.Lock()


def _object_reader_lock(dsf_path: str) -> threading.Lock:
    """One lock per DSF absolute path, shared by the building and
    pavement readers — both walk the same (unsynchronized)
    ``_DSF_LINES_CACHE`` / ``_OBJECT_GEOMETRY_CACHE``, so serializing
    per DSF also keeps concurrent readers from duplicating those
    parses."""
    key = os.path.abspath(dsf_path)
    with _OBJECT_READER_LOCKS_GUARD:
        lock = _OBJECT_READER_LOCKS.get(key)
        if lock is None:
            lock = _OBJECT_READER_LOCKS[key] = threading.Lock()
    return lock


def _read_footprint_sidecar(
    sidecar_path: str | None,
    fingerprint: str | None,
    hit_message: str,
    stale_message: str,
):
    """Load one object-reader sidecar; returns the cached result on a
    fingerprint match, else ``None`` (missing, stale or unreadable —
    the caller recomputes)."""
    import pickle
    if not (sidecar_path and fingerprint and os.path.isfile(sidecar_path)):
        return None
    try:
        with open(sidecar_path, "rb") as sidecar_file:
            payload = pickle.load(sidecar_file)
        if payload.get("fingerprint") == fingerprint:
            UI.vprint(1, hit_message)
            return payload["result"]
        UI.vprint(1, stale_message)
    except Exception:
        pass
    return None


def _serve_object_reader(
    reader_kind: str,
    dsf_path: str,
    sidecar_path: str | None,
    fingerprint: str | None,
    hit_message: str,
    stale_message: str,
    compute,
):
    """memo → per-DSF lock → memo again → disk sidecar → compute once.

    With no fingerprint (cache gate off, no pack root) this is a plain
    passthrough to ``compute`` — the pre-memo behaviour.  Otherwise a
    concurrent caller for the same DSF blocks on the lock and reuses the
    winner's result instead of re-running the O(n²) partition.  The
    memoized list is shared between callers (same contract as
    ``_DSF_LINES_CACHE``); callers iterate, never mutate."""
    if fingerprint is None:
        return compute()
    memo_key = (reader_kind, os.path.abspath(dsf_path), fingerprint)
    result = _OBJECT_READER_MEMO.get(memo_key)
    if result is not None:
        return result
    with _object_reader_lock(dsf_path):
        result = _OBJECT_READER_MEMO.get(memo_key)
        if result is None:
            result = _read_footprint_sidecar(
                sidecar_path, fingerprint, hit_message, stale_message)
        if result is None:
            result = compute()
        _OBJECT_READER_MEMO[memo_key] = result
        return result


def read_dsf_object_buildings(
    dsf_path: str,
    cache_dir: str | None = None,
    xplane_root: str | None = None,
) -> list[tuple[list[tuple[float, float]],
                list[list[tuple[float, float]]],
                str]]:
    """Extract OBJ8 scenery-object structure footprints from a DSF file.

    Scenery authors bake many buildings into one ``.obj`` whose DSF
    placement anchor may sit hundreds of metres from any geometry, so
    a facade reader (which requires ``.fac`` facades or ``.agp``
    hangars) cannot see them at all — roughly 105 buildings at KCLT.
    This reader walks the terrain-draped ``OBJECT`` placements, resolves
    and parses each ``.obj`` resource, partitions the solid geometry
    into structures (the SAME contact-graph partition Phase 2 bakes
    against — amendment A1), and emits the footprint of every structure
    that passes ``object_footprints.structure_ring``'s evidence gates.

    ONE STRUCTURE MAY EMIT SEVERAL RINGS (owner ruling 2026-08-30e): a
    qualifying structure contributes the plan silhouette of its OWN
    solid geometry, one ring per disjoint part
    (``object_footprints.structure_footprint_parts``), because a
    material-split texture page routinely draws five separate buildings
    and their convex hull is five buildings plus the apron between them
    (HECA building79).  Degenerate geometry falls back to the hull, per
    object, reported.

    Returns the building-tuple shape of the facade readers:
    ``(outer_ring, holes, role)`` with ``role = "object"`` and
    ``holes = []`` (the silhouette parts drop interiors in v1, as the
    union ring always has).  Rings are unclosed, in ``(longitude,
    latitude)``.  Returns ``[]`` on any failure to load the DSF text.

    Multi-placement definitions are ACCEPTED here — N placements of one
    ``.obj`` are N buildings, each with its own footprint (invariant
    I-5).  The refusal of multi-placement definitions (invariant I-4)
    applies only to the Phase 2 y-bake, where a correction differs per
    placement and cannot be baked into one shared file.

    Resource resolution is pack-relative-wins, then ``library.txt``
    (``obj8_reader.resolve_object_resource``) — the order X-Plane itself
    uses; the facade readers never needed ``_pack_root_for_dsf`` but
    pack-local resources such as
    ``Terminals/Hangar/Charlotte_Airport_007_ALB.obj`` do.

    The whole result is cached in a sidecar under the data root's
    ``Airport_mod_cache/<pack>/``
    (``o4_object_footprints_<dsf-stem>.cache``, user ruling 2026-07-15:
    never inside the pack) keyed on a fingerprint of the DSF,
    every pack-local ``.obj``, and the two partition config constants —
    the O(n^2) contact-graph partition re-runs only when an input
    actually changes (see :func:`_object_footprint_sidecar` for the
    fingerprint, including the accepted out-of-pack library-object risk).
    ``O4_OBJECT_FOOTPRINT_CACHE=0`` disables the cache entirely (no read,
    no write); with no resolvable pack root the reader behaves as it did
    before the cache existed.

    On top of the sidecar, the finished result is memoized IN-PROCESS on
    the same fingerprint and computed under a per-DSF lock
    (:func:`_serve_object_reader`): the airport-insets phase resolves
    candidate packs per tile, so every airport of a tile fetches the
    same pack DSF from a ThreadPoolExecutor — on a cold sidecar those
    threads (and the pipeline's own read after them) would otherwise
    each re-run the whole parse + partition.
    """
    from auto_patch_v2.airport.backup_state import pristine_dsf_path
    # THE PACK AS INSTALLED (#2343): the inset pass names the live DSF,
    # which the object stage rewrites at the end of every build -- the
    # next build then recomputed the whole partition over our own write.
    dsf_path = pristine_dsf_path(dsf_path)
    sidecar_path, fingerprint = _object_buildings_sidecar(dsf_path, cache_dir)
    return _serve_object_reader(
        "buildings", dsf_path, sidecar_path, fingerprint,
        "   [dsf-object] footprints read from the pack "
        "sidecar cache (fingerprint match)",
        "   [dsf-object] footprint pack sidecar cache STALE "
        "(pack edited since it was written) - recomputing",
        lambda: _compute_dsf_object_buildings(
            dsf_path, cache_dir, xplane_root, sidecar_path, fingerprint),
    )


def _object_buildings_sidecar(
        dsf_path: str,
        cache_dir: str | None = None) -> tuple[str | None, str | None]:
    """Sidecar path + fingerprint for the building reader — ``(None,
    None)`` with the cache gate off (``O4_OBJECT_FOOTPRINT_CACHE=0``) or
    no resolvable pack root.  Config imports are function-local so tests
    can monkeypatch the values (the module-level idiom at the top of
    this file freezes them — spec section 4-W1, "one trap")."""
    if os.environ.get("O4_OBJECT_FOOTPRINT_CACHE", "1") != "1":
        return None, None
    from .config import (
        DSF_OBJECT_BUILDING_EVIDENCE,
        DSF_OBJECT_CONNECTOR_MAX_FILL,
        DSF_OBJECT_CONNECTOR_PREFILTER,
        DSF_OBJECT_CONNECTOR_SPAN_M,
        DSF_OBJECT_CONTACT_EPSILON_M,
        DSF_OBJECT_EVIDENCE_MIN_COVERAGE,
        DSF_OBJECT_EVIDENCE_MIN_HEIGHT_M,
        DSF_OBJECT_MAX_FOOTPRINT_AREA_M2,
        DSF_OBJECT_MAX_STRUCTURE_SPAN_M,
        DSF_OBJECT_MIN_BUILDING_HEIGHT_M,
        DSF_OBJECT_MIN_FOOTPRINT_FILL,
        DSF_OBJECT_MIN_REACH_M,
        DSF_OBJECT_MIN_TALL_BASE_FILL,
        DSF_OBJECT_TALL_MEMBER_MIN_EXTENT_M,
        OBJECT_BRIDGE_TERRAIN,
    )
    return _object_footprint_sidecar(
        dsf_path, _pack_root_for_dsf(dsf_path),
        DSF_OBJECT_CONTACT_EPSILON_M, DSF_OBJECT_MIN_REACH_M,
        cache_dir=cache_dir,
        gate_constants=(
            # Building-pad footprint gates the cached ring set depends
            # on (defect 2026-07-17) — a change invalidates the cache.
            DSF_OBJECT_MAX_FOOTPRINT_AREA_M2,
            DSF_OBJECT_MAX_STRUCTURE_SPAN_M,
            float(DSF_OBJECT_CONNECTOR_PREFILTER),
            DSF_OBJECT_CONNECTOR_SPAN_M,
            DSF_OBJECT_CONNECTOR_MAX_FILL,
            # Hull-fill floor (owner defect 2026-07-27, HECA
            # building188): its value shapes the ring set, so the
            # first HECA A/B silently REUSED pre-gate rings and the
            # phantom pad survived — exactly the miss this entry fixes.
            DSF_OBJECT_MIN_FOOTPRINT_FILL,
            DSF_OBJECT_MIN_TALL_BASE_FILL,
            DSF_OBJECT_TALL_MEMBER_MIN_EXTENT_M,
            # A11 building-height floor (owner defect 2026-07-30, OTHH
            # drainage basins): it shapes the ring set exactly like the
            # fill floors above, and its ABSENCE here meant the
            # above-grade-extent fix read back pre-fix rings from an
            # unchanged pack — the same silent reuse the hull-fill entry
            # was added for.
            DSF_OBJECT_MIN_BUILDING_HEIGHT_M,
            # R18-2 building evidence: the ring ROLE is computed from
            # these two, so a cached ring set is only valid under the
            # values it was stamped with (same reasoning as every entry
            # above; the flag rides too because gate-off leaves every
            # ring vouched).
            float(DSF_OBJECT_BUILDING_EVIDENCE),
            DSF_OBJECT_EVIDENCE_MIN_HEIGHT_M,
            DSF_OBJECT_EVIDENCE_MIN_COVERAGE,
            # Terrain-feature exclusion (defect 2026-07-17, EGLL
            # Building36): tunnel/bridge/deck resources drop from the
            # building pool when this feature is on, so the cached
            # ring set depends on it — a toggle invalidates the cache.
            float(OBJECT_BRIDGE_TERRAIN),
        ),
    )


def read_dsf_object_building_evidence(
    dsf_path: str,
    cache_dir: str | None = None,
    xplane_root: str | None = None,
) -> tuple[list[tuple[list[tuple[float, float]],
                      list[list[tuple[float, float]]],
                      str]],
           list[dict]]:
    """``(rings, evidence)`` — the object-building reader's full result
    PLUS one R18-2 evidence record per structure it considered, refused
    structures included.

    Deliberately UNCACHED (no sidecar read, no sidecar write): the
    sidecar stores rings, not evidence, so serving this from it would
    silently answer with a partial population.  The rings returned are
    computed by the same call the cached path computes, so a population
    table and a build cannot disagree.

    This is the reporting entry ``tools/object_pad_evidence_report.py``
    uses; nothing in the pipeline calls it (a build takes the cached
    :func:`read_dsf_object_buildings`).
    """
    evidence: list[dict] = []
    rings = _compute_dsf_object_buildings(
        dsf_path, cache_dir, xplane_root, None, None,
        evidence_out=evidence)
    return rings, evidence


def _compute_dsf_object_buildings(
    dsf_path: str,
    cache_dir: str | None,
    xplane_root: str | None,
    sidecar_path: str | None,
    fingerprint: str | None,
    evidence_out: list | None = None,
) -> list[tuple[list[tuple[float, float]],
                list[list[tuple[float, float]]],
                str]]:
    """The full (uncached) building-footprint computation behind
    :func:`read_dsf_object_buildings`, ending with the sidecar write
    when ``sidecar_path``/``fingerprint`` are known.  Config imports are
    function-local so tests can monkeypatch the values.

    ``evidence_out``, when a list, collects one R18-2 evidence record
    per structure — the refused ones too (see
    :func:`object_footprints.structure_ring`)."""
    from .config import (
        DSF_OBJECT_CONNECTOR_MAX_FILL,
        DSF_OBJECT_CONNECTOR_PREFILTER,
        DSF_OBJECT_CONNECTOR_SPAN_M,
        DSF_OBJECT_CONTACT_EPSILON_M,
        DSF_OBJECT_MIN_REACH_M,
    )
    from . import obj8_reader as _OBJ8
    from . import object_anchor as _ANCHOR
    from . import object_footprints as _FOOTPRINTS

    lines = _load_dsf_text(dsf_path, cache_dir)
    if not lines:
        return []
    # Read every OBJECT/OBJECT_AGL/OBJECT_MSL placement.  The building
    # pool uses only the terrain-relative ones (the historical set — MSL
    # rows were skipped before), so building formation is unchanged; the
    # MSL rows feed the Feature-B terrain classifier below (absolute deck
    # elevations, invariant to the anchor-family read).
    all_placements = _OBJ8.read_dsf_object_placements(
        lines,
        accept_resource=lambda resource: resource.lower().endswith(".obj"),
        include_object_msl=True,
    )
    mean_sea_level_placements = [
        p for p in all_placements if p.placement_kind == "OBJECT_MSL"]
    placements = [
        p for p in all_placements if p.placement_kind != "OBJECT_MSL"]
    if not placements:
        return []
    pack_root = _pack_root_for_dsf(dsf_path)

    # Resolve and parse each distinct resource once; keep only the
    # correction candidates (solid geometry whose reach exceeds the
    # detector floor — a compact, correctly anchored object is X-Plane's
    # business, not ours).
    resolved_paths: dict[str, str] = {}
    geometry_by_resource: dict = {}
    for resource_path in sorted({p.resource_path for p in placements}):
        physical_path = _OBJ8.resolve_object_resource(
            resource_path, pack_root, xplane_root)
        if physical_path is None:
            continue
        # Ruling R1 (same choice as Phase 2 discovery in
        # ``post_mesh.discover_and_rebake_airport``): geometry is ALWAYS
        # read from the ``.anchor_bak`` original when one exists.  After
        # a Phase 2 y-bake the LIVE file carries per-vertex offsets, so
        # its base y is no longer ~0 and every rebaked structure would
        # read as elevated — on a rebaked pack this loop then produces
        # ZERO building rings (found at KBNA 2026-07-14: the whole
        # terminal complex vanished from the building pool after the
        # first rebake).
        # §12a (3) row 8 (the ONE reachable v1-era reader of this class —
        # ``read_dsf_object_buildings`` is called by the inset pass,
        # ``O4_Airport_Elevation_Insets``, on every tile build): the
        # backup is read only while it STILL BELONGS to the pack on disk.
        # A pack the user updated in place leaves our old ``.anchor_bak``
        # behind, and reading it here would describe a pack that is no
        # longer installed.
        from auto_patch_v2.airport.pack import authored_source

        geometry_source_path = (
            authored_source(physical_path, pack_root)[0] or physical_path)
        geometry = _load_object_geometry(geometry_source_path)
        if geometry is None or not geometry.has_solid_geometry:
            continue
        if geometry.solid_reach_metres() < DSF_OBJECT_MIN_REACH_M:
            continue
        # CONNECTOR PRE-FILTER (defect 2026-07-17, UK payware co-baked
        # airports): a perimeter fence, road/rail network or whole-complex
        # ground slab spans the field and touches every real building; left
        # in the pool it chains them all into one convex-hull mega-pad that
        # buries the real buildings and the below-grade tunnels.  Drop it
        # here — BEFORE ``discover_object_pools`` and the weld/contact
        # partition — so it can never chain components; report through the
        # skip path (config DSF_OBJECT_CONNECTOR_SPAN_M / _MAX_FILL).  A
        # large but FILLED terminal fails the fill test and is kept.
        # DEFAULT OFF (verification finding — a per-object span+fill test
        # cannot separate a co-baked building texture-page from a true
        # bridging connector, so it gutted EGGW/EGLL buildings; the
        # STRUCTURE span gate in ``object_footprints.structure_ring`` is
        # the sound per-structure fix).  Owner ruling pending.
        is_connector, connector_metrics = (
            _ANCHOR.is_connector_resource(
                geometry,
                connector_span_metres=DSF_OBJECT_CONNECTOR_SPAN_M,
                connector_maximum_fill=DSF_OBJECT_CONNECTOR_MAX_FILL,
            )
            if DSF_OBJECT_CONNECTOR_PREFILTER
            else (False, None)
        )
        if is_connector:
            UI.vprint(
                1,
                f"   [dsf-object] {resource_path} is a CONNECTOR (span "
                f"{connector_metrics.span_metres:.0f} m > "
                f"{DSF_OBJECT_CONNECTOR_SPAN_M:.0f} m, hull-fill "
                f"{connector_metrics.hull_fill_ratio:.3f} < "
                f"{DSF_OBJECT_CONNECTOR_MAX_FILL:.2f}) — excluded from "
                "building pooling (O4_DSF_OBJECT_CONNECTOR_SPAN_M).",
            )
            continue
        resolved_paths[resource_path] = physical_path
        geometry_by_resource[resource_path] = geometry
    if not resolved_paths:
        return []

    # TERRAIN-FEATURE EXCLUSION (defect 2026-07-17, EGLL Building36): a
    # tunnel is authored as a shell + deck pair (``N.obj`` + ``Na.obj``)
    # that share an anchor and weld into one rigid ground-touching
    # structure at the contact epsilon.  Its convex-hull footprint (EGLL
    # 9/9a: 88,414 m² over 654 m; 2/2a: 87,148 m² over 1,076 m) falls
    # under the area backstop, so it emitted AS a building pad — a
    # phantom flat pad burying the below-grade deck.  Tunnels, bridges
    # and split-level decks are Feature-B object-TERRAIN material,
    # not building pads (an INTERIOR_CUTOUT is not: it keeps its
    # footprint, RULINGS 2026-11-09a (15)); the shared Feature-B classifier
    # (``object_terrain_features.classify_object_terrain_features``) is a
    # geometric recognizer — below-grade drivable enclosure for tunnels,
    # deck/abutment signature for bridges, with a building-likeness gate
    # that protects real terminals — and it needs only placements and
    # geometry, both already in hand here.  Excluding the resources it
    # consumes BEFORE pooling/weld means they can never chain into a
    # pad.  Gated on ``OBJECT_BRIDGE_TERRAIN`` (the terrain feature that
    # then owns them): a tunnel leaves the building pool exactly when the
    # feature that adapts it is active.  Pavement polygons are not
    # available at Phase-1 building extraction, so bridge classification
    # here falls back to the deck-crest contract — a strict subset of
    # what the elevation-phase classifier consumes, so a bridge missed
    # here simply stays a building pad as it did before (no regression),
    # while the below-grade tunnel signature (the reported defect) needs
    # no pavement.
    from .config import OBJECT_BRIDGE_TERRAIN
    if OBJECT_BRIDGE_TERRAIN:
        from . import object_terrain_features as _TERRAIN
        classified_placements = [
            p for p in placements if p.resource_path in geometry_by_resource]
        try:
            classification = _TERRAIN.classify_object_terrain_features(
                classified_placements,
                geometry_by_resource,
                pavement_polygons_longitude_latitude=None,
                mean_sea_level_placements=mean_sea_level_placements,
                pack_root=pack_root or "",
            )
        except Exception:
            # A classifier failure must never break building extraction;
            # fall back to the un-excluded pool (the pre-fix behaviour).
            classification = None
        if classification is not None:
            # Membership comes from the RECOGNITION records, not the
            # ``exclusions`` list: that list is the ruling-R4 y-bake
            # feed and is gated on which terrain adapters are on
            # (LSGG 2026-07-23), while a recognized tunnel/bridge/
            # split-level structure must stay out of the building pool
            # regardless of gating.
            terrain_resources = {
                resource
                for resource in classification.terrain_material_resources()
                if resource in resolved_paths}
            if terrain_resources:
                UI.vprint(
                    1,
                    f"   [dsf-object] {len(terrain_resources)} resource(s) "
                    "classified as tunnel/bridge/deck terrain "
                    "(O4_OBJECT_BRIDGE_TERRAIN) — excluded from building "
                    "pooling so they cannot chain into a pad: "
                    f"{sorted(os.path.basename(r) for r in terrain_resources)}",
                )
                for resource in terrain_resources:
                    resolved_paths.pop(resource, None)
                    geometry_by_resource.pop(resource, None)
    if not resolved_paths:
        return []

    kept_placements = [p for p in placements
                       if p.resource_path in resolved_paths]

    # An ObjectPool carries exactly one placement per resource, so a
    # multi-placement definition cannot enter the shared pooling — each
    # of its placements becomes its own single-object pool (N placements
    # = N buildings, invariant I-5).  Single-placement resources pool
    # together by world bounding-box overlap so structures spanning
    # several co-baked objects merge (invariant I-1).
    placement_count_by_resource: dict[str, int] = {}
    for placement in kept_placements:
        placement_count_by_resource[placement.resource_path] = (
            placement_count_by_resource.get(placement.resource_path, 0) + 1)
    single_placements = [
        p for p in kept_placements
        if placement_count_by_resource[p.resource_path] == 1]
    multi_placements = [
        p for p in kept_placements
        if placement_count_by_resource[p.resource_path] > 1]

    pools = []
    if single_placements:
        single_resources = {p.resource_path for p in single_placements}
        pools.extend(_ANCHOR.discover_object_pools(
            single_placements,
            {resource: resolved_paths[resource]
             for resource in single_resources},
            {resource: geometry_by_resource[resource]
             for resource in single_resources},
            epsilon_metres=DSF_OBJECT_CONTACT_EPSILON_M,
        ))
    for placement in multi_placements:
        pools.append(_ANCHOR.ObjectPool(
            placements=[placement],
            resolved_paths={
                placement.resource_path:
                    resolved_paths[placement.resource_path]},
        ))

    out: list[tuple[list[tuple[float, float]],
                    list[list[tuple[float, float]]],
                    str]] = []
    # The segmented-linear-array pass below needs the WHOLE pack's rings
    # (the signature is the array, not any one ring), so the per-ring
    # loop records each ring's member resources and its slot in ``out``.
    _array_candidates: list = []
    _array_slot: list = []
    # Structure-walls footprints (owner ruling 2026-08-30e): count of
    # structures that fell back to their hull, for the one-line report.
    _fallback_structures = 0
    _split_structures = 0
    for pool in pools:
        pool_geometry_by_resource = {
            resource: geometry_by_resource[resource]
            for resource in pool.resolved_paths}
        structures = _ANCHOR.partition_structures(
            pool,
            pool_geometry_by_resource,
            epsilon_metres=DSF_OBJECT_CONTACT_EPSILON_M,
        )
        for structure in structures:
            evidence: dict = {}
            ring = _FOOTPRINTS.structure_ring(
                structure, pool_geometry_by_resource, pool.placements,
                evidence_out=evidence)
            if ring is not None and len(ring) >= 3:
                # ── ONE BUILDING, ONE PAD (owner 2026-08-30e) ────────
                # ``structure_ring`` decided WHO QUALIFIES on the
                # structure's convex hull — every evidence gate above is
                # untouched.  What the qualifying structure CONTRIBUTES
                # is the plan silhouette of its own solid geometry, one
                # ring per disjoint part, so a texture page drawing five
                # buildings emits five footprints and the apron between
                # them stays pavement (HECA building79).  Degenerate
                # geometry falls back to the hull — never zero footprint
                # for a structure that has already qualified.
                parts, parts_source = _FOOTPRINTS.structure_footprint_parts(
                    structure, pool_geometry_by_resource, pool.placements,
                    ring)
                evidence["parts"] = len(parts)
                evidence["parts_source"] = parts_source
                if parts_source == "hull_fallback":
                    _fallback_structures += 1
                    _c = evidence.get("centroid")
                    UI.vprint(
                        2,
                        "  [object-footprints] structure at "
                        + (f"{_c[0]:.6f},{_c[1]:.6f} " if _c else "")
                        + "has no usable solid-geometry footprint "
                        "(degenerate union) — FELL BACK to its convex "
                        f"hull ({evidence.get('hull_area_m2') or 0.0:.0f}"
                        " m2); resources "
                        f"{sorted(structure.triangles_by_resource)}.")
                elif len(parts) > 1:
                    _split_structures += 1
                # R18-2: the ring's ROLE carries the vertical half of the
                # building-evidence verdict to the pipeline, which OR-s
                # it with the OSM half and closes the gate there.  The
                # tuple SHAPE is unchanged (role is already a vocabulary:
                # terminal / hangar / bridge / object) so every existing
                # reader — the pipeline's admission loop and
                # ``O4_Airport_Elevation_Insets``'s inset-mask footprint
                # source, both of which discard the role — is untouched.
                role = (OBJECT_BUILDING_ROLE
                        if evidence.get("vertical_evidence")
                        else OBJECT_BUILDING_UNVOUCHED_ROLE)
                slots = []
                for part in parts:
                    out.append((part, [], role))
                    slots.append(len(out) - 1)
                # The segmented-linear-array predicate reads ONE ring per
                # structure — the hull, as it always has — so splitting a
                # structure into parts cannot change its verdict; the
                # verdict then applies to every slot that structure owns.
                _array_candidates.append(
                    (tuple(structure.triangles_by_resource), ring))
                _array_slot.append(slots)
            if evidence_out is not None:
                evidence["resources"] = sorted(
                    structure.triangles_by_resource)
                evidence_out.append(evidence)

    # ── A SEGMENTED LINEAR FEATURE IS NOT N BUILDINGS ────────────────
    # (owner item 3, LEMD sim read of 1.0.269; inside R18-2's evidence
    # gate, RULINGS 2026-08-11b.)  A repeated-congruent-colinear array of
    # rings drawn by ONE solo member resource is one object — a viaduct
    # or gallery drawn as a texture page — however building-tall each
    # module is on its own.  The verdict is a DEMOTION to the unvouched
    # role, never a drop, so the pipeline's OSM half of the same ruling
    # still decides: a real row of identical hangars that IS mapped
    # keeps its pads.  The predicate and its measured constants live in
    # ``object_footprints.segmented_linear_array_indices``; this runs
    # inside the CACHED computation, so the verdict rides the pack
    # sidecar (``_OBJECT_FOOTPRINT_CACHE_VERSION`` carries it).
    if _array_candidates:
        _demote = _FOOTPRINTS.segmented_linear_array_indices(
            _array_candidates)
        for _pos in sorted(_demote):
            # One structure owns one or more emitted slots (its footprint
            # parts); the demotion is the STRUCTURE's verdict, so it
            # applies to every slot the structure owns.
            for _slot in _array_slot[_pos]:
                _ring, _holes, _role = out[_slot]
                if _role == OBJECT_BUILDING_UNVOUCHED_ROLE:
                    continue
                out[_slot] = (_ring, _holes, OBJECT_BUILDING_UNVOUCHED_ROLE)
        if _demote:
            _resources = sorted({
                _array_candidates[_pos][0][0]
                for _pos in _demote if _array_candidates[_pos][0]})
            UI.vprint(
                1,
                f"   [dsf-object] SEGMENTED LINEAR FEATURE: "
                f"{len(_demote)} congruent, evenly-spaced, colinear "
                f"ring(s) from {_resources} are ONE object, not "
                f"{len(_demote)} buildings — demoted to the unvouched "
                f"role, so only an OSM footprint can still vouch them "
                f"(R18-2's OSM half).",
            )

    if _split_structures or _fallback_structures:
        UI.vprint(
            1,
            f"   [dsf-object] STRUCTURE FOOTPRINTS: {_split_structures} "
            "structure(s) contributed more than one footprint part (one "
            "pad per disjoint building, the ground between them is not "
            f"footprint); {_fallback_structures} fell back to the convex "
            "hull on degenerate geometry (-v2 names each).",
        )

    # Persist the finished ring set for the next build of this unchanged
    # pack.  A write failure must never break a build (out of space, a
    # read-only pack) — swallow it and let the next run recompute.
    if sidecar_path is not None and fingerprint is not None:
        import pickle
        try:
            os.makedirs(os.path.dirname(sidecar_path), exist_ok=True)
            with open(sidecar_path, "wb") as sidecar_file:
                pickle.dump(
                    {"fingerprint": fingerprint, "result": out},
                    sidecar_file,
                )
            UI.vprint(
                1,
                "   [dsf-object] footprints written to the pack sidecar "
                f"cache ({os.path.basename(sidecar_path)})",
            )
        except Exception:
            pass

    return out


# ── OBJ8 scenery objects as PAVEMENT (user 2026-07-17, HECA Tai
# Models) ──  Ground-paint packs draw base pavement as DRAPED-ONLY
# ``.obj`` texture pages: one OBJECT placement carries the whole
# airport's geometry for one texture (HECA ``Airport/ground/asphalt.obj``
# = 31k draped vertices, zero solid triangles).  The building reader
# skips them at ``has_solid_geometry``; the ``.pol`` pavement reader
# never sees them.  The base-vs-decal discriminator is the DECLARED DRAW
# LAYER: base pavement stacks UNDER markings via
# ``ATTR_layer_group_draped runways/taxiways <small offset>`` while taxi
# lines, ramp decals and gate signs sit in group ``markings`` or at
# offsets 2..5 (HECA survey 2026-07-17 — every base asphalt/concrete
# page at ``runways 1``, every decal above it).
_PAVEMENT_OBJECT_LAYER_GROUPS = frozenset({"runways", "taxiways"})
_OBJECT_PAVEMENT_SIDECAR_PREFIX = "o4_object_pavements"
_OBJECT_PAVEMENT_CACHE_VERSION = 1


def _is_pavement_object(def_path: str, geometry) -> bool:
    """True when an OBJ8 resource is a base ground-pavement texture page.

    Conjunctive, conservative:

    * draped-only geometry (any solid triangle → it is a 3-D object,
      the building path's business);
    * declares ``ATTR_layer_group_draped`` in a pavement group at an
      offset no greater than ``DSF_OBJECT_PAVEMENT_MAX_LAYER_OFFSET``
      (an object declaring NO draped layer group is refused — the
      base-vs-decal ordering signal is the whole classification);
    * no decorative token in the file's basename (same veto vocabulary
      as the ``.pol`` SURFACE classifier; basename only, so a
      directory named e.g. ``Flightline/`` cannot false-veto).
    """
    from .config import DSF_OBJECT_PAVEMENT_MAX_LAYER_OFFSET

    if geometry.solid_triangles or not geometry.draped_triangles:
        return False
    if geometry.draped_layer_group is None:
        return False
    layer_group_name, layer_offset = geometry.draped_layer_group
    if layer_group_name not in _PAVEMENT_OBJECT_LAYER_GROUPS:
        return False
    if layer_offset > DSF_OBJECT_PAVEMENT_MAX_LAYER_OFFSET:
        return False
    basename = os.path.basename(def_path).lower()
    if any(token.lower() in basename
           for token in _DECORATIVE_SKIP_TOKENS):
        return False
    return True


def read_dsf_object_pavements(
    dsf_path: str,
    cache_dir: str | None = None,
    xplane_root: str | None = None,
) -> list[tuple[list[tuple[float, float]],
                list[list[tuple[float, float]]],
                str]]:
    """Extract base-pavement OBJ8 ground-paint patches from a DSF file.

    Walks the ``OBJECT`` placements, resolves and parses each ``.obj``
    resource, keeps those :func:`_is_pavement_object` classifies as base
    pavement, and unions each accepted placement's draped triangles into
    pavement patches (:func:`object_footprints.draped_pavement_patches`
    — ALL disjoint patches kept, interior holes honoured, patches under
    ``DSF_OBJECT_PAVEMENT_MIN_PATCH_M2`` dropped).

    Returns the DSF pavement-polygon tuple shape — ``(outer_ring,
    holes, def_path)``, rings unclosed in ``(longitude, latitude)`` — so
    the pipeline's DSF pavement sweep (distance gate, boundary gate,
    overlay drop, third-party marking) applies to both sources through
    one path.  Returns ``[]`` on any failure to load the DSF text.

    The result is sidecar-cached per pack
    (``o4_object_pavements_<dsf-stem>.cache`` under
    :func:`airport_mod_cache_dir`) on the same fingerprint machinery as
    the object-building footprints, with the pavement gate constants in
    the digest; ``O4_OBJECT_FOOTPRINT_CACHE=0`` disables this cache too
    (one switch for both object sidecars).  Like the building reader,
    the result is also memoized in-process and computed under the shared
    per-DSF lock (:func:`_serve_object_reader`), so concurrent callers
    on one DSF compute at most once per process.
    """
    sidecar_path, fingerprint = _object_pavements_sidecar(dsf_path, cache_dir)
    return _serve_object_reader(
        "pavements", dsf_path, sidecar_path, fingerprint,
        "   [dsf-object] pavement patches read from the "
        "pack sidecar cache (fingerprint match)",
        "   [dsf-object] pavement pack sidecar cache STALE "
        "(pack edited since it was written) - recomputing",
        lambda: _compute_dsf_object_pavements(
            dsf_path, cache_dir, xplane_root, sidecar_path, fingerprint),
    )


def _object_pavements_sidecar(
        dsf_path: str,
        cache_dir: str | None = None) -> tuple[str | None, str | None]:
    """Sidecar path + fingerprint for the pavement reader — ``(None,
    None)`` with the cache gate off or no resolvable pack root.  Config
    imports are function-local so tests can monkeypatch the values."""
    if os.environ.get("O4_OBJECT_FOOTPRINT_CACHE", "1") != "1":
        return None, None
    from .config import (
        DSF_OBJECT_PAVEMENT_MAX_LAYER_OFFSET,
        DSF_OBJECT_PAVEMENT_MIN_PATCH_M2,
    )
    return _object_footprint_sidecar(
        dsf_path, _pack_root_for_dsf(dsf_path),
        0.0, 0.0,  # no contact partition in the pavement path
        cache_dir=cache_dir,
        gate_constants=(
            float(DSF_OBJECT_PAVEMENT_MAX_LAYER_OFFSET),
            DSF_OBJECT_PAVEMENT_MIN_PATCH_M2,
        ),
        sidecar_prefix=_OBJECT_PAVEMENT_SIDECAR_PREFIX,
        cache_version=_OBJECT_PAVEMENT_CACHE_VERSION,
    )


def _compute_dsf_object_pavements(
    dsf_path: str,
    cache_dir: str | None,
    xplane_root: str | None,
    sidecar_path: str | None,
    fingerprint: str | None,
) -> list[tuple[list[tuple[float, float]],
                list[list[tuple[float, float]]],
                str]]:
    """The full (uncached) pavement-patch computation behind
    :func:`read_dsf_object_pavements`, ending with the sidecar write
    when ``sidecar_path``/``fingerprint`` are known.  Config imports are
    function-local so tests can monkeypatch the values."""
    from .config import DSF_OBJECT_PAVEMENT_MIN_PATCH_M2
    from . import obj8_reader as _OBJ8
    from . import object_footprints as _FOOTPRINTS

    lines = _load_dsf_text(dsf_path, cache_dir)
    if not lines:
        return []
    placements = _OBJ8.read_dsf_object_placements(
        lines,
        accept_resource=lambda resource: resource.lower().endswith(".obj"),
    )
    if not placements:
        return []
    pack_root = _pack_root_for_dsf(dsf_path)

    out: list[tuple[list[tuple[float, float]],
                    list[list[tuple[float, float]]],
                    str]] = []
    accepted_resource_count = 0
    for resource_path in sorted({p.resource_path for p in placements}):
        physical_path = _OBJ8.resolve_object_resource(
            resource_path, pack_root, xplane_root)
        if physical_path is None:
            continue
        geometry = _load_object_geometry(physical_path)
        if geometry is None:
            continue
        if not _is_pavement_object(resource_path, geometry):
            continue
        resource_patch_count = 0
        for placement in placements:
            if placement.resource_path != resource_path:
                continue
            for outer_ring, hole_rings in (
                    _FOOTPRINTS.draped_pavement_patches(
                        geometry, placement,
                        DSF_OBJECT_PAVEMENT_MIN_PATCH_M2)):
                out.append((outer_ring, hole_rings, resource_path))
                resource_patch_count += 1
        if resource_patch_count:
            accepted_resource_count += 1
            UI.vprint(
                2,
                f"  [dsf-object] pavement object {resource_path}: "
                f"{resource_patch_count} patch(es)",
            )
    if out:
        UI.vprint(
            1,
            f"   [dsf-object] {len(out)} ground-paint pavement patches "
            f"from {accepted_resource_count} draped base-layer object(s)",
        )

    if sidecar_path is not None and fingerprint is not None:
        import pickle
        try:
            os.makedirs(os.path.dirname(sidecar_path), exist_ok=True)
            with open(sidecar_path, "wb") as sidecar_file:
                pickle.dump(
                    {"fingerprint": fingerprint, "result": out},
                    sidecar_file,
                )
        except Exception:
            pass

    return out


def tile_dsf_path(earth_nav_data_dir: str,
                  tile_lat: int, tile_lon: int) -> str:
    """The ``<Earth nav data>/<±GG±GGG>/<±TT±TTT>.dsf`` path for a
    1°×1° tile (grouped by 10° block).  Pure path construction — no
    existence check."""
    grp_lat = (tile_lat // 10) * 10
    grp_lon = (tile_lon // 10) * 10

    def _fmt(v: int, pad: int) -> str:
        sign = "+" if v >= 0 else "-"
        return f"{sign}{abs(v):0{pad}d}"

    grp = f"{_fmt(grp_lat, 2)}{_fmt(grp_lon, 3)}"
    tile = f"{_fmt(tile_lat, 2)}{_fmt(tile_lon, 3)}"
    return os.path.join(earth_nav_data_dir, grp, tile + ".dsf")


def find_associated_dsf(apt_dat_path: str,
                        apt_lat: float,
                        apt_lon: float) -> str | None:
    """Locate the DSF file in the same scenery pack as ``apt_dat_path``
    that covers ``(apt_lat, apt_lon)``.

    DSFs are organized by tile (1° × 1°) inside an ``Earth nav data``
    tree.  The apt.dat sits next to a per-tile subtree like
    ``Earth nav data/+60-140/+60-136.dsf``.

    Returns the absolute DSF path or None.
    """
    if not apt_dat_path or not os.path.isfile(apt_dat_path):
        return None
    # apt.dat lives at <pack>/Earth nav data/apt.dat
    end_dir = os.path.dirname(apt_dat_path)
    if os.path.basename(end_dir) != "Earth nav data":
        return None
    cand = tile_dsf_path(
        end_dir, int(math.floor(apt_lat)), int(math.floor(apt_lon)))
    if os.path.isfile(cand):
        return cand
    return None


# ── Per-DSF object-placement positions (Phase 2 worklist pack scan) ──
#
# Bump when the position extraction changes meaning — invalidates every
# positions sidecar.
_OBJECT_POSITIONS_CACHE_VERSION = 1

# Sidecar file name prefix; the full name carries the DSF stem.  Lives
# under ``airport_mod_cache_dir`` — NOT in the pack (user ruling
# 2026-07-15, no Ortho4XP clutter in scenery packs).
_OBJECT_POSITIONS_SIDECAR_PREFIX = "o4_dsf_object_positions"


def read_dsf_object_placement_positions(
        dsf_path: str,
        pack_root: str | None = None) -> list[tuple[float, float]] | None:
    """``(longitude, latitude)`` of every ``.obj`` OBJECT placement in a
    DSF, behind a pack sidecar cache.

    Built for the driver's Phase 2 worklist pack scan, which needs one
    cheap question answered per (airport, pack): does this pack place
    objects near the airport?  The text dump is the expensive step, so
    the extracted positions are cached under
    ``airport_mod_cache_dir(pack_root)`` keyed on the DSF's size+mtime —
    a layout edit to the pack necessarily rewrites the DSF.  On a miss
    the dump comes from :func:`_load_dsf_text`'s default cache (under
    the data root, never in the scenery pack — user ruling 2026-07-15).
    ``O4_DSF_OBJECT_POSITIONS_CACHE=0`` disables read and write.

    Returns ``None`` when the DSF is missing or cannot be dumped (the
    caller cannot distinguish "no objects" from "unreadable" any other
    way); an empty list means a readable DSF with no ``.obj`` placements.
    """
    if not dsf_path or not os.path.isfile(dsf_path):
        return None
    if pack_root is None:
        pack_root = _pack_root_for_dsf(dsf_path)
    cache_directory = airport_mod_cache_dir(pack_root)

    cache_enabled = (
        os.environ.get("O4_DSF_OBJECT_POSITIONS_CACHE", "1") == "1"
    )
    sidecar_path = None
    fingerprint = None
    if cache_enabled and cache_directory is not None:
        try:
            dsf_stat = os.stat(dsf_path)
        except OSError:
            return None
        fingerprint = (
            f"{_OBJECT_POSITIONS_CACHE_VERSION}"
            f":{os.path.basename(dsf_path)}"
            f":{dsf_stat.st_size}:{dsf_stat.st_mtime}"
        )
        dsf_stem = os.path.splitext(os.path.basename(dsf_path))[0]
        sidecar_path = os.path.join(
            cache_directory,
            f"{_OBJECT_POSITIONS_SIDECAR_PREFIX}_{dsf_stem}.cache",
        )
        if os.path.isfile(sidecar_path):
            import pickle
            try:
                with open(sidecar_path, "rb") as sidecar_file:
                    payload = pickle.load(sidecar_file)
                if payload.get("fingerprint") == fingerprint:
                    return payload["positions"]
            except Exception:
                pass

    lines = _load_dsf_text(dsf_path)
    if lines is None:
        return None
    positions = [
        (longitude, latitude)
        for _path, longitude, latitude, _heading
        in _read_dsf_object_placements(
            lines, lambda path: path.lower().endswith(".obj"))
    ]

    if sidecar_path is not None and fingerprint is not None:
        import pickle
        try:
            os.makedirs(os.path.dirname(sidecar_path), exist_ok=True)
            with open(sidecar_path, "wb") as sidecar_file:
                pickle.dump(
                    {"fingerprint": fingerprint, "positions": positions},
                    sidecar_file,
                )
        except Exception:
            pass
    return positions
