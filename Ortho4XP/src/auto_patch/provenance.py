"""Patch provenance — the single source of truth for "how was this patch built".

After a bake nobody should have to run forensics to learn whether a patch was
produced by the current code, with which gate configuration, and on which
elevation surface.  This module assembles that provenance and renders it three
ways from ONE computed record:

1.  As tags on the ``<osm>`` root element that ``PavementLayout.to_osm`` writes
    (``provenance_tags``).  They ride on the root exactly like the existing
    ``o4_apt_dat`` / ``o4_apt_dat_mtime`` stamp, so they perturb no geometry:
    the mesher's patch reader (``O4_Vector_Map.include_patches`` via
    ``O4_OSM_Utils.OSM_layer``) and the chain-divergence audit both parse only
    ``<node>`` / ``<way>`` elements and never look at root attributes.

2.  As a one-line human summary logged at default verbosity, one per airport,
    at patch completion (``format_log_line``).  The no-inset case reads as a
    warning — that is the silent-raw-DEM incident this feature exists to catch.

3.  Read back and printed by ``tools/patch_provenance.py`` (via the ``parse_*``
    helpers), which is a seconds-fast, no-build reader for humans and CI.

Three provenance facets are captured:

* **Source tree** — the git commit sha of the tree at build time and a
  dirty-tree flag (``git_provenance``).  Gracefully absent outside a checkout;
  provenance never crashes a build.
* **Gate configuration** — every ``O4_`` gate defined in :mod:`auto_patch.config`
  is enumerated by introspecting that module's source (``gate_provenance``), so
  the list cannot rot as gates are added or removed.  The record names which
  boolean gates are ON and, separately, every gate whose live value differs
  from its in-source default (the actionable "someone flipped a gate" signal).
* **Elevation provenance** — which airport-elevation insets actually baked into
  the DEM this patch was graded on, read from the inset provenance sidecars the
  ``O4_Airport_Elevation_Insets`` cache writes (provider, source_ids,
  fetch_date).  When no inset baked, the record says so LOUDLY.

The elevation facet is honest about the standalone-vs-production split: the
inset list is stamped onto the DEM object by ``bake_airport_insets_into_alt_dem``
at the moment it bakes, and read back here from that same object — so a
standalone build (which loads the raw base tile and never bakes) correctly
reports RAW even when an inset is sitting in the cache.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.parse

from . import config_gates as _config_gates
from .selection import DEFAULT_MODE as _MODE_VALUED_KEYS
from .selection import normalize_mode


# Master gate for the whole feature.  ON by default (provenance should be on
# for every production build); set ``O4_PATCH_PROVENANCE=0`` to suppress the
# stamp + log line (used for the byte/audit A/B comparison).
def provenance_enabled() -> bool:
    """True when patch provenance stamping + logging is active (default ON)."""
    return os.environ.get("O4_PATCH_PROVENANCE", "1") == "1"


# ──────────────────────────────────────────────────────────────────────────────
# Facet 1 — source tree (git)
# ──────────────────────────────────────────────────────────────────────────────
def git_provenance(cwd: str | None = None) -> dict:
    """Return ``{"sha": str | None, "dirty": bool | None}`` for the source tree.

    ``sha`` is the short commit hash of ``HEAD``; ``dirty`` is True when the
    working tree has uncommitted changes (tracked or untracked).  Both are
    ``None`` outside a git checkout or when git is unavailable — provenance must
    never crash a build, so every failure mode is swallowed to a graceful
    absent value.

    A FROZEN engine never asks git (#419): its code is not the tree it may
    happen to sit in (``Ortho4XP/dist`` is inside the checkout, so ``git
    rev-parse`` from the bundle answered the CHECKOUT's ``HEAD`` as the
    engine's sha).  It reports absent, and :func:`source_label` names it by
    version and the freeze-time code digest (``provenance_code``).
    """
    if getattr(sys, "frozen", False):
        return {"sha": None, "dirty": None}
    if cwd is None:
        # The auto_patch package lives inside the source checkout; resolve git
        # relative to it, not the process cwd (a build may run from anywhere).
        cwd = os.path.dirname(os.path.abspath(__file__))
    sha: str | None = None
    dirty: bool | None = None
    # ``git -C <dir>`` and an ABSOLUTE git, never ``cwd=`` and a bare name:
    # CPython takes posix_spawn() only when cwd is None and argv[0] carries
    # a directory.  Anything else is fork()+exec(), and a fork in a parent
    # that has loaded PROJ dies before exec — here that would stamp the sha
    # absent (see O4_UI_Utils.external_tool_keyword_arguments).
    git = shutil.which("git")
    if git is None:
        return {"sha": None, "dirty": None}
    try:
        import O4_UI_Utils as _UI
        sha = subprocess.run(
            [git, "-C", cwd, "rev-parse", "--short=8", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            **_UI.external_tool_keyword_arguments(),
        ).stdout.strip() or None
    except Exception:
        return {"sha": None, "dirty": None}
    if sha is None:
        # Not a checkout (or detached with no commit): report absent, and do
        # not claim a dirty state we cannot determine.
        return {"sha": None, "dirty": None}
    try:
        status = subprocess.run(
            [git, "-C", cwd, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=5,
            **_UI.external_tool_keyword_arguments(),
        )
        dirty = bool(status.stdout.strip())
    except Exception:
        dirty = None
    return {"sha": sha, "dirty": dirty}


# ──────────────────────────────────────────────────────────────────────────────
# Facet 2 — gate configuration (config.py introspection)
# ──────────────────────────────────────────────────────────────────────────────
# The gate parse itself lives in ``config_gates`` so the ``.spec`` files can
# run it at freeze time and ship the result as data (#1321).
def _config_source_path() -> str | None:
    """Absolute path to the ``auto_patch.config`` source file, or None."""
    try:
        from . import config as _config

        return os.path.abspath(_config.__file__)
    except Exception:
        return None


# Parsed ``{gate_name: default}`` per config source, memoised on the source
# file's (mtime, size).  Only the SOURCE parse is cached — the live env value
# is re-read on every call, so a gate flipped mid-process is still seen.  The
# freshness gate calls this once per airport per tile build; without the memo
# that is one full re-read + regex sweep of config.py (~130 KB) per airport.
_GATE_DEFAULTS_CACHE: dict = {}


def _gate_defaults(source_path: str) -> dict:
    """``{gate_name: in-source default}`` for a config source, memoised."""
    try:
        stat = os.stat(source_path)
        key = (source_path, stat.st_mtime, stat.st_size)
    except OSError:
        return {}
    cached = _GATE_DEFAULTS_CACHE.get(key)
    if cached is not None:
        return cached
    defaults = _config_gates.source_gate_defaults(source_path)
    _GATE_DEFAULTS_CACHE.clear()          # one source per process in practice
    _GATE_DEFAULTS_CACHE[key] = defaults
    return defaults


def introspect_config_gates(source_path: str | None = None) -> dict:
    """Enumerate every ``O4_`` env gate declared in ``config.py``.

    Reads the config module's SOURCE (not a hand-maintained list) so the gate
    inventory tracks the code automatically.  A frozen engine has no source:
    with no ``source_path`` given it reads the same parse that the freeze
    wrote as data (``config_gates.json``, #1321), so the frozen and source
    engines enumerate the same gates.  Returns
    ``{name: {"default": str, "value": str, "is_boolean": bool}}`` where
    ``value`` is the live ``os.environ`` value falling back to the in-source
    default, and ``is_boolean`` marks gates whose default is ``"0"`` / ``"1"``.
    Returns an empty dict when neither the source nor the table can be read.
    """
    explicit = source_path is not None
    if not explicit:
        source_path = _config_source_path()
    if source_path and os.path.isfile(source_path):
        defaults = _gate_defaults(source_path)
    elif explicit:
        return {}
    else:
        defaults = _config_gates.frozen_gate_defaults() or {}
    gates: dict = {}
    for name, default in defaults.items():
        gates[name] = {
            "default": default,
            "value": os.environ.get(name, default),
            "is_boolean": default in ("0", "1"),
        }
    return gates


def gate_provenance(source_path: str | None = None) -> dict:
    """Compute the active gate configuration from config introspection.

    Returns ``{"on": [names], "nondefault": [(name, value)], "total": int}``:

    * ``on`` — boolean gates whose live value is ``"1"`` (the active feature
      set), sorted.
    * ``nondefault`` — every gate (boolean or not) whose live value differs
      from its in-source default, as ``(name, value)`` pairs, sorted.  This is
      the actionable drift signal: a build that silently ran with a gate
      flipped shows here.
    * ``total`` — how many gates were enumerated (0 signals introspection
      failed, so a reader can distinguish "no gates on" from "could not read").
    """
    gates = introspect_config_gates(source_path)
    on = sorted(
        name
        for name, info in gates.items()
        if info["is_boolean"] and info["value"] == "1"
    )
    nondefault = sorted(
        (name, info["value"])
        for name, info in gates.items()
        if info["value"] != info["default"]
    )
    return {"on": on, "nondefault": nondefault, "total": len(gates)}


# ──────────────────────────────────────────────────────────────────────────────
# Facet 3 — elevation / inset provenance
# ──────────────────────────────────────────────────────────────────────────────
# Attribute name under which ``bake_airport_insets_into_alt_dem`` records the
# insets it baked onto the DEM object.  A list of per-inset dicts (possibly
# empty); ABSENT entirely when no bake step ran on this DEM (the standalone
# raw-load path), which reads as RAW.
DEM_INSET_PROVENANCE_ATTR = "airport_inset_provenance"

# Attribute name under which ``O4_Airport_Elevation_Insets._overlay_flat_site_
# insets`` records the SYNTHETIC CONSTANT INSETS it blended in (FLAT-SITE mode,
# docs/specs/flat-site-mode-spec.md section 2.3).  A list of per-airport dicts;
# ABSENT when the mode never fired.  A flat-mode patch and a real-DEM patch are
# DIFFERENT FRAMES, so this travels with the inset record and never inside it.
DEM_SYNTHETIC_FLAT_SITE_ATTR = "synthetic_flat_site_provenance"

# Attribute name under which the same bake records the insets it REFUSED for
# holding (almost) no valid pixels — R11-3, docs/specs/round11-kmci-flat-claim-
# spec.md.  These never touched the raster, so they stay OUT of the inset list
# and out of ``raw``: the patch WAS graded on the base DEM and must say so.
DEM_INSET_NODATA_REFUSAL_ATTR = "airport_inset_nodata_refusals"

#: The approach-ring bake's record on the DEM object (ring spec §3.2).
DEM_APPROACH_RING_ATTR = "approach_ring_provenance"


def dem_provenance_from_dem(dem_obj, icao: str | None = None) -> dict:
    """Read elevation provenance off the DEM object the solve graded against.

    Returns ``{"insets": [ {provider, source_ids, fetch_date, ...}, ... ],
    "raw": bool, "synthetic_flat_site": entry | None}``, plus
    ``"nodata_refused": [ {..., nodata_fraction, fallback}, ... ]`` when — and
    only when — an inset was refused for holding no data (R11-3).  The key is
    absent otherwise, so a record with nothing to report is the record every
    existing reader already knows.  ``raw`` is True when no inset baked into
    this DEM — either the bake step never ran (standalone raw-load path: the
    attribute is absent) or it ran and baked nothing (empty list).  Either way
    the patch was graded on the base DEM, which the log/stamp must announce
    loudly.

    ``raw`` keeps its meaning — it is about FETCHED insets.  A synthetic
    flat-site surface is not an inset of anything and is reported on its own
    key: Z0, the detector's evidence record and the extent it covers.  So is a
    raster that was FETCHED and held no data: it is not an inset either, it is
    the reason the base DEM is what graded this airport, and ``raw`` stays
    True beside it.

    A production ``tile.dem`` is shared by every airport on the tile and carries
    all their baked insets; ``icao`` filters the record to the insets fetched
    for THIS airport (matched on the ICAO the bake parsed from the cache file
    name).  Entries with no ICAO field, or when ``icao`` is None, are kept.
    """
    synthetic = _synthetic_flat_site_from_dem(dem_obj, icao=icao)
    refused = _entries_for_icao(
        getattr(dem_obj, DEM_INSET_NODATA_REFUSAL_ATTR, None), icao)
    insets = getattr(dem_obj, DEM_INSET_PROVENANCE_ATTR, None)
    normalised = _entries_for_icao(insets, icao) if insets else []
    out = {"insets": normalised, "raw": len(normalised) == 0,
           "synthetic_flat_site": synthetic}
    if refused:
        out["nodata_refused"] = refused
    rings = getattr(dem_obj, DEM_APPROACH_RING_ATTR, None)
    if isinstance(rings, dict) and rings.get("layers"):
        # THE APPROACH RINGS (ring spec §3.2, consumer census row 17).
        # An ADDITIVE field with ONE decoder: the key is absent when the
        # tile has no ring plan, so a record with nothing to report is
        # the record every existing reader already knows.  ``raw`` keeps
        # its meaning -- a ring is not an inset of this airport, it is
        # the base terrain the inset baked over.
        out["rings"] = {
            "plan_stamp": rings.get("plan_stamp"),
            "layers": [
                {"class_m": entry.get("class_m"), "ring": entry.get("ring"),
                 "providers": list(entry.get("providers") or []),
                 "cells": entry.get("cells"),
                 "feather_m": entry.get("feather_m")}
                for entry in rings["layers"]],
        }
    return out


def rings_label(dem_meta: dict) -> str:
    """The ``rings=`` stamp value: ``10.31m:USGS3DEP:9cell`` per layer,
    finest first, or ``""`` when this tile baked no ring."""
    rings = (dem_meta or {}).get("rings") or {}
    layers = sorted(rings.get("layers") or [],
                    key=lambda entry: float(entry.get("class_m") or 0.0))
    return ",".join(
        "%sm:%s:%dcell" % (entry.get("class_m"),
                           "/".join(entry.get("providers") or ["?"]),
                           int(entry.get("cells") or 0))
        for entry in layers)


def _entries_for_icao(entries, icao: str | None) -> list:
    """The dict entries of a per-DEM record belonging to ``icao`` (all of
    them when ``icao`` is None or an entry carries no ICAO)."""
    out = []
    for entry in entries or ():
        if not isinstance(entry, dict):
            continue
        if icao is not None and entry.get("icao"):
            if str(entry["icao"]).upper() != str(icao).upper():
                continue
        out.append(entry)
    return out


def _synthetic_flat_site_from_dem(dem_obj, icao: str | None = None):
    """This airport's ``synthetic_flat_site`` entry on the DEM, or None.

    A multi-airport tile can carry several; ``icao`` selects the one whose
    surface this patch was graded on.  With no ``icao`` the FIRST entry is
    returned, which is the whole record on a single-airport DEM.
    """
    entries = getattr(dem_obj, DEM_SYNTHETIC_FLAT_SITE_ATTR, None)
    if not entries:
        return None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if icao is not None and entry.get("icao"):
            if str(entry["icao"]).upper() != str(icao).upper():
                continue
        return entry
    return None


def _inset_label(entry: dict) -> str:
    """Render one baked inset as ``PROVIDER(source_id[,source_id])``."""
    provider = entry.get("provider") or "?"
    source_ids = entry.get("source_ids") or []
    if source_ids:
        return f"{provider}({','.join(str(s) for s in source_ids)})"
    return str(provider)


def dem_label(dem_meta: dict) -> str:
    """Human ``dem=`` value: ``base+PROVIDER(source)`` or the loud RAW form.

    A FLAT-SITE substitution is appended as its own clause: the patch was
    not graded on the raster the inset clause names, and a reader comparing
    two patches must see that before it compares any number.
    """
    if not dem_meta:
        return "base RAW (no inset baked)"
    if dem_meta.get("raw", True):
        label = "base RAW (no inset baked)"
    else:
        label = "base+" + "+".join(
            _inset_label(e) for e in dem_meta.get("insets", []))
    synthetic = dem_meta.get("synthetic_flat_site")
    if synthetic:
        label += " +FLAT_SITE(Z0=%s m)" % synthetic.get("z0_m")
    return label


# ──────────────────────────────────────────────────────────────────────────────
# Assembly + tag rendering
# ──────────────────────────────────────────────────────────────────────────────
def assemble_provenance(icao: str, dem_meta: dict | None) -> dict:
    """Build the full provenance record for one airport patch.

    ``dem_meta`` is the ``dem_provenance_from_dem`` result (or None → RAW).
    """
    if dem_meta is None:
        dem_meta = {"insets": [], "raw": True}
    return {
        "icao": icao,
        "git": git_provenance(),
        "gates": gate_provenance(),
        "dem": dem_meta,
        "built": build_timestamp(),
    }


def build_timestamp() -> str:
    """The ``built`` stamp: whole-second ISO time, or the pinned clock.

    The stamp is the ONE wall-clock value on the patch's ``<osm>`` root, so
    two emissions of the same layout straddling a second boundary differ in
    exactly one byte (issue #115: ``...T16:30:50`` vs ``...T16:30:51`` broke
    ``test_divergence_census_is_write_only`` ~1 run in 10, more under
    load).  ``SOURCE_DATE_EPOCH`` (the reproducible-builds convention, an
    integer Unix time, interpreted as UTC) pins it, so an emission frame
    that wants byte identity sets the clock instead of masking the header.
    Unset or unparseable → the live local clock, as before.
    """
    pinned = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if pinned:
        try:
            return (datetime.datetime.fromtimestamp(
                int(pinned), tz=datetime.timezone.utc)
                .replace(tzinfo=None).isoformat())
        except (ValueError, OverflowError, OSError):
            pass
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def _quote(value: str) -> str:
    """Percent-encode a tag value so it never contains a quote/space/newline."""
    return urllib.parse.quote(str(value), safe="")


def provenance_tags(prov: dict) -> dict:
    """Render the provenance record as ``o4_provenance_*`` root-attribute tags.

    Values are percent-encoded so the attribute string is always quote-safe,
    mirroring the ``o4_apt_dat`` convention.  Keys are stable so the reader can
    parse them back.  Absent facets are stamped explicitly (e.g. ``sha=absent``)
    so the reader can tell "no git" from "old unstamped patch".
    """
    git = prov.get("git") or {}
    gates = prov.get("gates") or {}
    dem = prov.get("dem") or {}
    tags: dict = {}
    tags["o4_provenance_sha"] = _quote(git.get("sha") or "absent")
    dirty = git.get("dirty")
    tags["o4_provenance_dirty"] = (
        "unknown" if dirty is None else ("true" if dirty else "false")
    )
    tags["o4_provenance_gates_on"] = _quote(",".join(gates.get("on", [])))
    tags["o4_provenance_gates_nondefault"] = _quote(
        ",".join(f"{n}={v}" for n, v in gates.get("nondefault", []))
    )
    tags["o4_provenance_gates_total"] = str(gates.get("total", 0))
    tags["o4_provenance_dem_raw"] = "true" if dem.get("raw", True) else "false"
    tags["o4_provenance_dem"] = _quote(dem_label(dem))
    rings = rings_label(dem)
    if rings:
        # Additive, and only when there is something to say: a patch from
        # a tile with no ring plan carries no such tag at all.
        tags["o4_provenance_rings"] = _quote(rings)
    tags["o4_provenance_built"] = _quote(prov.get("built") or "")
    tags["o4_provenance_icao"] = _quote(prov.get("icao") or "")
    return tags


def app_version() -> str:
    """The app version that built this patch (``O4_Build_Info``: the
    artifact's ``VERSION.txt``, else the source tree's
    ``Sources/XPTerrainBuilder/Resources/VERSION``), or ``absent``."""
    try:
        import O4_Build_Info

        return str(O4_Build_Info.app_version() or "") or "absent"
    except ImportError:
        return "absent"


def build_sha(git: dict | None = None) -> str:
    """The commit the running build was made from, or ``absent``.

    A packaged app or release stamps it into ``VERSION.txt`` when it is
    built (``scripts/write_version_txt.sh``; ``O4_Build_Info`` reads it),
    which is the only sha a frozen engine has.  A checkout without one
    answers its own ``HEAD`` (``*`` when dirty) from *git*
    (:func:`git_provenance` when not given).
    """
    try:
        import O4_Build_Info

        baked = O4_Build_Info.build_info().sha
    except ImportError:
        baked = "dev"
    if baked and baked != "dev":
        dirty = baked.endswith("-dirty")
        return baked[:12] + ("*" if dirty else "")
    git = git_provenance() if git is None else git
    sha = git.get("sha")
    return (sha + ("*" if git.get("dirty") else "")) if sha else "absent"


def source_label(git: dict | None) -> str:
    """The ``sha=`` token of a ``[provenance]`` log line, and the build.

    A git checkout renders its short sha (``*`` when the tree is dirty).
    Outside a checkout — every FROZEN engine the app ships — the token is
    the commit the app was BUILT from (:func:`build_sha`, ``absent`` when
    no stamp carries one) followed by the engine version
    (``O4_Version.version``, the ``o4_engine`` stamp) and the digest of
    its code (the ``o4_code`` stamp, #346 — two engines can share a
    version).  Either way the APP version follows (``app=``): which app
    built a tile is read off its log, never recomputed from law digests:
    ``sha=0123456789ab app=1.0.454 version=1.50.1900 code=69fb50ecb76f8b9d``.
    Shared by v1's :func:`format_log_line` and v2's
    ``engine_v2.format_provenance_line``.
    """
    git = git or {}
    sha = git.get("sha")
    if sha:
        return sha + ("*" if git.get("dirty") else "") + " app=" + app_version()
    from . import provenance_code
    return (build_sha(git) + " app=" + app_version()
            + " version=" + engine_version()
            + " code=" + provenance_code.code_digest())


def format_log_line(prov: dict) -> str:
    """One-line human summary logged per airport at patch completion.

    Compact by design: the full gate lists live in the tags/reader.  The line
    shows the sha (with a ``*`` dirty marker; the engine version when no
    checkout supplies a sha — :func:`source_label`), the count of ON gates plus any
    non-default deviations (the actionable drift), and the DEM label.  The
    no-inset case is rendered as a WARNING so it stands out in the build log.
    """
    icao = prov.get("icao") or "????"
    git = prov.get("git") or {}
    gates = prov.get("gates") or {}
    dem = prov.get("dem") or {}
    sha = source_label(git)
    on_count = len(gates.get("on", []))
    nondefault = gates.get("nondefault", [])
    if nondefault:
        drift = ",".join(f"{n}={v}" for n, v in nondefault)
        gate_str = f"{on_count}on nondefault=[{drift}]"
    else:
        gate_str = f"{on_count}on"
    dem_str = dem_label(dem)
    line = f"  [provenance] {icao} patch: sha={sha} gates={gate_str} dem={dem_str}"
    if dem.get("raw", True):
        line += "  ← WARNING: graded on base DEM, no airport-elevation inset"
    return line


# ──────────────────────────────────────────────────────────────────────────────
# Reader side — parse the stamp back out of a written patch
# ──────────────────────────────────────────────────────────────────────────────
_ROOT_ATTR_RE = re.compile(r"o4_provenance_([a-z_]+)='([^']*)'")


def parse_patch_provenance(path: str) -> dict | None:
    """Read the provenance stamp back from a ``.patch.osm`` file's root.

    Returns a dict of the decoded facets, or ``None`` when the file is missing,
    unreadable, or carries no provenance stamp (an old/unstamped patch).  Only
    the first line or two are read — the ``<osm>`` root — so this is fast on any
    patch size.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            line = handle.readline()
            if "<osm " not in line:
                line = handle.readline()
    except OSError:
        return None
    if "<osm " not in line:
        return None
    raw: dict = {}
    for match in _ROOT_ATTR_RE.finditer(line):
        raw[match.group(1)] = match.group(2)
    if not raw:
        return None
    decoded: dict = {}
    decoded["sha"] = urllib.parse.unquote(raw.get("sha", ""))
    decoded["dirty"] = raw.get("dirty", "unknown")
    decoded["gates_on"] = [
        g
        for g in urllib.parse.unquote(raw.get("gates_on", "")).split(",")
        if g
    ]
    decoded["gates_nondefault"] = [
        g
        for g in urllib.parse.unquote(raw.get("gates_nondefault", "")).split(",")
        if g
    ]
    decoded["gates_total"] = raw.get("gates_total", "0")
    decoded["dem_raw"] = raw.get("dem_raw", "true") == "true"
    decoded["dem"] = urllib.parse.unquote(raw.get("dem", ""))
    decoded["built"] = urllib.parse.unquote(raw.get("built", ""))
    decoded["icao"] = urllib.parse.unquote(raw.get("icao", ""))
    return decoded


# ──────────────────────────────────────────────────────────────────────────────
# Freshness fingerprints — the inputs the rebuild-skip gate compares
# ──────────────────────────────────────────────────────────────────────────────
# ``driver._auto_patch_is_current`` reuses an existing ``*_auto.patch.osm``
# only when EVERY input that can change the emitted patch is unchanged.  The
# fingerprints below are what "unchanged" is measured against; they are stamped
# on the ``<osm>`` root by ``PavementLayout.to_osm`` alongside the two legacy
# ``o4_apt_dat*`` stamps, and recomputed by the gate for comparison.
#
# Three hard rules:
#
# 1. FAIL-SAFE.  A missing, unparseable or unrecognised stamp means REBUILD.
#    Every value therefore has an explicit "could not determine" spelling
#    (``absent`` / ``unknown`` / ``?``) rather than an empty string that could
#    collide with a legitimately empty result.
# 2. CHEAP.  The gate runs per airport per tile build, so this is stat()-level
#    work and in-memory hashing only — never a DSF content read, a DEM raster
#    read, or an apt.dat re-parse.
# 3. INPUTS, NOT DERIVED ARTIFACTS.  Nothing here may key on a file the tile
#    build itself rewrites (``Data<tile>.alt`` above all): that would
#    self-invalidate every patch on every tile build and destroy caching.
#
# Bump when the stamp SET or any value's meaning changes: a patch whose
# ``o4_fresh_v`` differs from this is treated as unrecognised and rebuilds once.
# "2" (2026-09-04): ``o4_ap_engine`` joined the compared keys — a patch one
# auto-patch engine wrote is never current for the other (RULINGS
# 2026-09-03d, v2 beside v1).  Every "1" patch rebuilds exactly once.
# "3" (2026-09-21, #36): ``o4_solve_cfg`` joined — the tile cfg knobs the
# airport SOLVE reads that no other stamp carried (``road_grade_limit``,
# ``lane_width``; road-clamp-scope spec census row 17).  Every "2" patch
# rebuilds exactly once.
# "4" (2026-10-05, #346): ``o4_code`` joined — the digest of the engine's own
# source (``provenance_code``).  ``o4_engine`` moves only when the engine is
# FROZEN, so an edited checkout reused its old patches.  Every "3" patch
# rebuilds exactly once.
# "5" (2026-10-19, #880): ``o4_code`` is the patch build's import closure,
# not the whole tree (``provenance_code.freshness_code_digest``), and the
# gate reads ``o4_osm`` (the OSM feeds' witness, written by v2's emitter
# beside ``o4_apt_dat_borrowed``).  Every "4" patch rebuilds exactly once —
# through the v2 stage cache (#843).
# "6" (2026-10-26, owner Q158): ``o4_engine`` is no longer compared — a new
# engine version whose patch-build code is unchanged (``o4_code``) keeps the
# patch.  ``o4_tools`` (``provenance_tools``: the native tools, the
# third-party library versions, Python) joined, so a new toolchain still
# rebuilds every airport.  ``o4_engine`` is still WRITTEN (it names the
# engine that built the patch), never compared.  Every "5" patch rebuilds
# exactly once.
# "7" (2026-10-26, #1359): ``o4_imagery`` joined — the airport's own photos
# the terrain witness read (owner RULINGS 2026-10-26q / 26y: the patch is
# fitted to the imagery being built, and waits for it).  Every "6" patch
# rebuilds exactly once.
FRESHNESS_SCHEMA_VERSION = "7"

# Stamp keys the gate compares one-for-one.  ``o4_dsf_tiles`` is deliberately
# NOT here: it is an INPUT to the recomputation of ``o4_dsf`` (which 1°×1°
# tiles' DSFs the build consulted), not a value with a "today" counterpart —
# the tile set today is only knowable by re-parsing apt.dat and re-reading the
# DSF pavement (it follows the airport's pavement bbox), which rule 2 forbids.
# It needs no direct check: the tile set can only move if the apt.dat or a pack
# DSF moved, and both of those ARE compared.
FRESHNESS_COMPARED_KEYS = (
    "o4_fresh_v",
    "o4_cfg",
    "o4_dem",
    "o4_solve_cfg",
    "o4_cifp",
    "o4_pack",
    "o4_tools",
    "o4_code",
    "o4_ap_engine",
    "o4_dsf",
    "o4_imagery",
    "o4_user_roles",
    "o4_terrain_hidden",
)

# Every stamp key written, in the order they appear on the root element.
#: ``o4_engine`` is written for the reader (which engine built it), never
#: compared (owner Q158, 2026-10-26).
#: ``o4_app`` / ``o4_build_sha`` name the APP and the commit it was built
#: from (:func:`app_version`, :func:`build_sha`), likewise never compared.
FRESHNESS_KEYS = FRESHNESS_COMPARED_KEYS + ("o4_dsf_tiles", "o4_engine",
                                            "o4_app", "o4_build_sha")

def user_roles_identity(tile, icao: str) -> str:
    """``o4_user_roles``: the airport's hand-set pavement roles (#1697,
    ``auto_patch_v2.airport.user_roles.digest``) — a role set or cleared in
    the patch editor regrades the airport at the next build.  ``"none"``
    without a tile (nothing to read beside)."""
    lat, lon = getattr(tile, "lat", None), getattr(tile, "lon", None)
    if lat is None or lon is None:
        return "none"
    import O4_File_Names as FNAMES
    from auto_patch_v2.airport import user_roles as _ur
    return _ur.digest(FNAMES.patch_dir(lat, lon), icao)


def terrain_hidden_identity(apt_dat_path: str | None) -> str:
    """``o4_terrain_hidden``: the terrain objects the user hid in the pack
    of ``apt_dat_path`` (#2077 4.2, ``pack_choice.hidden_terrain``) -- a
    hidden hill's frame dissolves, so hiding or showing one rebuilds the
    patch.  ``"none"`` for none."""
    if not apt_dat_path:
        return "none"
    from auto_patch_v2.airport.pack_choice import hidden_terrain
    paths = sorted(hidden_terrain(os.path.dirname(os.path.dirname(str(apt_dat_path)))))
    if not paths:
        return "none"
    return hashlib.sha256("\n".join(paths).encode("utf-8")).hexdigest()[:16]


def imagery_identity(paths) -> str:
    """``o4_imagery``: one digest of the airport photos a patch was fitted
    to (#1359) — each file's NAME (provider, zoom and grid position) and
    byte size, sorted; ``"none"`` for none.  Stat only, like every gate
    input: the names are the textures the build assigned, the sizes witness
    their content without reading it."""
    paths = sorted(paths or ())
    if not paths:
        return "none"
    h = hashlib.sha256()
    for p in paths:
        try:
            size = os.path.getsize(p)
        except OSError:
            size = -1
        h.update(f"{os.path.basename(p)}|{size}\n".encode("utf-8"))
    return h.hexdigest()[:16]


# ──────────────────────────────────────────────────────────────────────
# THE TILE CFG VARS THE AIRPORT BUILD READS — and which stamp carries each
# ──────────────────────────────────────────────────────────────────────
# Every ``O4_Cfg_Vars`` tile setting the auto-patch path reads off the
# ``tile`` object must be in exactly one of these tuples, or a user changing
# it leaves an existing patch reading as current (#36: ``road_grade_limit``
# and ``lane_width`` reached ``auto_patch_v2.pipeline.build`` through the
# driver's task dict and were in NO stamp).  ``tests/test_auto_patch_
# freshness.py::test_every_tile_cfg_var_the_solve_reads_is_stamped`` walks
# the driver / engine_v2 source for ``getattr(tile, "<cfg var>")`` and
# ``task.get("<cfg var>")`` reads and fails on one absent from
# ``STAMPED_TILE_SETTINGS``.
#
#: Elevation / DEM knobs — folded into ``o4_dem`` (``dem_fingerprint``).
DEM_TILE_SETTINGS = (
    "custom_dem", "fill_nodata", "elevation_level",
    "elevation_coastline_band_km", "coastline_elevation_level",
    "coastline_detail_near_m", "coastline_detail_mid_m",
    "coastline_detail_far_m", "apt_smoothing_pix",
    "apt_smoothing_auto", "airport_elevation_insets",
    "airport_elevation_providers", "airport_elevation_level",
    "airport_elevation_inset_margin_m",
    "airport_elevation_inset_feather_m", "airport_inset_water",
    "working_grid_arc_seconds",
)
#: DEM knobs added after stamps existed: recorded only off this default.
_STAMPED_WHEN_SET = {"coastline_elevation_level": "auto",
                     "coastline_detail_near_m": "auto",
                     "coastline_detail_mid_m": "auto",
                     "coastline_detail_far_m": "auto"}
#: Solve knobs handed to the v2 build (``Inputs.road_grade_limit`` /
#: ``Inputs.lane_width_m``, RULINGS 04t-4) — folded into ``o4_solve_cfg``.
SOLVE_TILE_SETTINGS = ("road_grade_limit", "lane_width")
STAMPED_TILE_SETTINGS = DEM_TILE_SETTINGS + SOLVE_TILE_SETTINGS


def _identity(path: str | None) -> str:
    """``<quoted path>|<size>|<mtime>`` for one input file.

    The path is percent-encoded so the value carries no quote or space and can
    ride in a single-quoted XML attribute; ``|`` and ``;`` are left literal as
    field / list separators.  A path that cannot be stat'ed is rendered
    ``<quoted path>|missing`` — a distinct value, so a file that disappears
    (or reappears) flips the fingerprint instead of silently comparing equal.
    """
    if not path:
        return "none"
    try:
        stat = os.stat(path)
    except OSError:
        return _quote(path) + "|missing"
    return f"{_quote(path)}|{stat.st_size}|{stat.st_mtime:.6f}"


def identity_list(paths) -> str:
    """``;``-joined :func:`_identity` for a set of input files.

    SORTED, so a reader-order difference between the emit side and the gate
    side can never read as a changed input.  ``""`` means "read nothing" — a
    real, comparable answer, distinct from the ``"?"`` the callers use for
    "never recorded".
    """
    return ";".join(sorted(_identity(p) for p in (paths or ())))


# ──────────────────────────────────────────────────────────────────────────────
# Content identity of the files a build WROTE (step reuse, #837)
# ──────────────────────────────────────────────────────────────────────────────
# ``O4_Step_Reuse`` keys a step on its predecessor's OUTPUT CONTENT, so a
# step that reran and wrote the same bytes leaves the next step reusable.
# A patch's root line carries stamps that name the run that wrote it, not
# what it contains — they move with every commit or engine release while the
# geometry stays put, and no reader of a patch's geometry looks at them
# (module doc, point 1: the mesher parses ``<node>`` / ``<way>`` only).
# Those, and only those, are left out of a patch's content digest:
#
#   o4_code         driver._freshness_stamps_now (the engine's source digest)
#   o4_engine       driver._freshness_stamps_now (the engine version; the v2
#                   emitter's own default, emit/osm_adapter.render_patch)
#   o4_tools        driver._freshness_stamps_now (the toolchain's digest)
#   o4_app, o4_build_sha  driver._freshness_stamps_now (the app version and
#                   the commit it was built from)
#   o4_fresh_v      engine_v2._stamp_header (this module's schema version)
#   o4_apt_dat_mtime           engine_v2._stamp_header (the input's mtime)
#   o4_apt_dat_borrowed_mtime  pipeline/build.borrowed_apt_dat_stamp
#
# Every other stamp (the inputs' fingerprints, the pack, the ICAO, the
# ruleset) and every byte below the root line IS hashed.
PER_RUN_STAMP_KEYS = ("o4_code", "o4_engine", "o4_app", "o4_build_sha",
                      "o4_tools", "o4_fresh_v",
                      "o4_apt_dat_mtime", "o4_apt_dat_borrowed_mtime")

_PER_RUN_STAMP_RE = re.compile(
    r"\s(?:" + "|".join(re.escape(k) for k in PER_RUN_STAMP_KEYS)
    + r")=(['\"])[^'\"]*\1")

_DIGEST_CHUNK = 1 << 20


def stamp_free_root(line: bytes) -> bytes:
    """A patch's ``<osm …>`` root line without its :data:`PER_RUN_STAMP_KEYS`
    attributes (any other line is returned as it is)."""
    if b"<osm " not in line:
        return line
    text = line.decode("utf-8", "surrogateescape")
    return _PER_RUN_STAMP_RE.sub("", text).encode("utf-8", "surrogateescape")


def content_digest(path: str) -> str:
    """sha256 (hex) of a file's content; for a patch (``.osm``) the root
    line is read through :func:`stamp_free_root` — the root is line 1 or 2,
    the convention ``build_support.patch_root_line`` reads.  Raises
    ``OSError`` when the file cannot be read."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        if path.endswith(".osm"):
            for _ in range(2):
                line = handle.readline()
                digest.update(stamp_free_root(line))
                if b"<osm " in line:
                    break
        for chunk in iter(lambda: handle.read(_DIGEST_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def content_identity_list(paths, known=()) -> list:
    """``[path, size, mtime_ns, sha256]`` per file, sorted by path: the
    build's OUTPUT identity (``identity_list`` is the stat identity of an
    INPUT, and its ``<osm>`` stamp format is a wire the patch gate reads
    back — this does not change it).  ``known``: an earlier list — a file
    whose path, size and mtime are all as it records keeps its digest
    unread (the hit path costs a stat).  A file that cannot be read is
    ``[path, -1, -1, "missing"]``."""
    recorded = {row[0]: row for row in (known or ())
                if isinstance(row, (list, tuple)) and len(row) == 4}
    rows = []
    for path in sorted(set(p for p in (paths or ()) if p)):
        try:
            stat = os.stat(path)
            row = recorded.get(path)
            if not (row and row[1] == stat.st_size
                    and row[2] == stat.st_mtime_ns and row[3] != "missing"):
                row = [path, stat.st_size, stat.st_mtime_ns,
                       content_digest(path)]
        except OSError:
            row = [path, -1, -1, "missing"]
        rows.append(list(row))
    return rows


def content_identity_digest(rows) -> str:
    """One 16-hex digest of :func:`content_identity_list` rows over path,
    size and content — the mtime is left out: a file rewritten with the
    same bytes is the same output."""
    text = "\n".join(f"{r[0]}|{r[1]}|{r[3]}" for r in rows or ())
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def pack_dsf_input_identity(dsf_path: str | None) -> str:
    """:func:`_identity` of a pack DSF **as the build's INPUT**.

    THE DEFECT THIS CLOSES (measured 2026-09-18, app 1.0.351 / engine
    1.50.1797, tile +17-063): the object stage REWRITES the pack DSF it
    stamped — "[v2 placement] TFFJ: … DSF rewritten (backup
    +17-063.dsf.anchor_bak, round trip ok)" — so the plain live-file
    identity a patch carries is the PREVIOUS build's rewrite and never
    equals the live file at the next gate.  TFFJ rebuilt its auto-patch
    on every single tile build, forever; TKPK/TKPN (no rebake) reused
    theirs.  That violated freshness rule 3 (INPUTS, NOT DERIVED
    ARTIFACTS) exactly as ``Data<tile>.alt`` would.

    THE INPUT IS THE BACKUP.  ``<dsf>.anchor_bak`` is the pack as
    installed: ``dsf_write.write_pack`` makes it ONCE with
    ``shutil.copy2`` (size and mtime preserved) and every later dump
    reads it — ``dsf_write.pristine_dsf_path`` is the object stage's ONE
    read frame (RULINGS 2026-09-11m), and ``engine_v2`` resolves every
    pack DSF read through it.  So this returns the identity KEYED BY THE
    LIVE PATH with size+mtime taken from the pristine file that path
    resolves to.  Keying by the live path is what makes the first build
    (no backup yet, live IS pristine) compare EQUAL to every later one
    (backup exists, same size+mtime from the copy2) — no extra rebuild
    and no ``o4_fresh_v`` bump.

    A pack that is genuinely REPLACED is caught HERE since spec §12a
    (2026-09-18): ``pristine_dsf_path`` is now
    ``backup_state.classify_dsf(...).read_path``, which returns the LIVE
    file for a backup that no longer belongs to the pack on disk — so the
    identity moves, the patch rebuilds exactly once, and the build that
    rebuilds it adopts the user's file as the new original.  The other
    inputs the gate watches (``o4_apt_dat``'s exact mtime, ``o4_pack``)
    still catch a whole-folder replacement, which leaves no backup at all.
    """
    if not dsf_path:
        return "none"
    try:
        from auto_patch_v2.airport.backup_state import pristine_dsf_path
    except Exception:                       # pragma: no cover - v2 absent
        return _identity(dsf_path)
    pristine = pristine_dsf_path(dsf_path)
    if pristine == dsf_path:
        return _identity(dsf_path)
    try:
        stat = os.stat(pristine)
    except OSError:                         # race: backup vanished
        return _identity(dsf_path)
    return f"{_quote(dsf_path)}|{stat.st_size}|{stat.st_mtime:.6f}"


def pack_dsf_identity_list(paths) -> str:
    """:func:`identity_list` over :func:`pack_dsf_input_identity`.

    THE one function both sides of the freshness gate use for pack DSFs
    — the emit-side stamp (``engine_v2._stamp_header`` →
    ``driver._dsf_identities_now``; v1's ``layout.to_osm``) and the gate
    re-derivation (``driver._auto_patch_is_current``) — so the object
    stage's own rewrite can never read as a changed input.
    """
    return ";".join(sorted(pack_dsf_input_identity(p) for p in (paths or ())))


def _stable_repr(value) -> str:
    """Order-independent, float-exact repr for a config constant."""
    if isinstance(value, (set, frozenset)):
        return "{" + ",".join(sorted(_stable_repr(v) for v in value)) + "}"
    if isinstance(value, dict):
        return "{" + ",".join(
            f"{_stable_repr(k)}:{_stable_repr(v)}"
            for k, v in sorted(value.items(), key=lambda kv: repr(kv[0]))
        ) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_stable_repr(v) for v in value) + "]"
    return repr(value)


# What the config digest deliberately LEAVES OUT.
#
# The digest must invalidate a patch when a setting that can change the emitted
# geometry or elevations changes — and must NOT invalidate it otherwise, or a
# user turning up log verbosity would rebuild every airport in the world.  The
# four excluded constants are the ones whose own source comments declare them
# output-only, and each is excluded for a reason that is verifiable at its
# definition site in config.py:
#
#   LOG_VERBOSITY      — chatter volume only.  (It used to also gate the
#                        ``.axes.json`` sidecar; since 2026-08-05 that is
#                        written unconditionally, so this constant now
#                        touches nothing but print volume.)
#   BUILD_PROGRESS     — progress banners; "the emitted patch is byte-identical
#                        regardless".
#   REPORT_GRADE_AUDIT — a build-time WARN audit that nothing acts on;
#                        "output-only — the emitted patch is identical".
#   PARALLEL_AIRPORTS  — scheduling only; the parallel path is validated
#                        BYTE-IDENTICAL to serial.
#
# Everything else in config.py is IN, including every numeric standards /
# tuning constant and every ``O4_`` env gate — the whole point of the digest is
# that it cannot rot as constants are added.  The env gate whose default
# produced each excluded constant is left out alongside it (it is in
# ``provenance_env.RUN_ENVIRONMENT``, the ONE table of ``O4_`` variables the
# digest never reads — #607), otherwise the gate value would re-introduce
# exactly what the constant exclusion removed.
CONFIG_DIGEST_EXCLUDED_CONSTANTS = frozenset({
    "LOG_VERBOSITY",
    "BUILD_PROGRESS",
    "REPORT_GRADE_AUDIT",
    "PARALLEL_AIRPORTS",
})


def config_digest() -> str:
    """One 16-hex digest over every config value that can change a patch.

    Three contributions:

    * every ``O4_`` env gate :mod:`auto_patch.config` DECLARES, at its live
      value — enumerated by :func:`introspect_config_gates`, the same
      introspection the provenance stamp uses, so the inventory tracks the
      source automatically and cannot rot as gates come and go;
    * every ``O4_`` variable actually SET in the environment that is a
      SETTING (``provenance_env.digested_environment``).  Two reasons: gates
      read at a call site outside config.py (``O4_FORCE_APT_DAT``) are
      covered, and — the important one — a FROZEN
      engine ships no ``.py`` for the introspection to read, so without this
      a gate flip would be invisible in the packaged app.  The variables that
      only identify or steer the RUN (the parent's pid, the sibling count,
      scratch and ledger locations, verbosity, strict mode) are NOT read:
      they are new on every launch and cannot change a patch (#607).  A
      variable in neither class is digested, the safe side; and
    * every module-level constant config.py defines (standards numbers, role
      tables, tuning knobs) — the source-edit half, which no env gate covers,
      and which reads correctly from the compiled module when frozen.

    See ``CONFIG_DIGEST_EXCLUDED_CONSTANTS`` and ``provenance_env.RUN_
    ENVIRONMENT`` for what is left out and why.  Returns
    ``"unknown"`` only when the config module itself cannot be imported.
    """
    try:
        from . import config as _config
    except Exception:
        return "unknown"
    from . import provenance_env as _env
    parts: list[str] = []
    gates = introspect_config_gates()
    # Recorded so a build whose config SOURCE was readable never silently
    # compares equal to one where it was not: the two enumerate different
    # gate sets, and a patch must not cross that boundary unrebuilt.
    parts.append("introspect:" + ("ok" if gates else "unavailable"))
    for name in sorted(gates):
        if name in _env.RUN_ENVIRONMENT:
            continue
        parts.append(f"gate:{name}={gates[name]['value']}")
    for name, value in sorted(_env.digested_environment().items()):
        if name in gates:
            continue                     # already digested at its live value
        parts.append(f"env:{name}={value}")
    for name in sorted(dir(_config)):
        if name.startswith("_") or name in CONFIG_DIGEST_EXCLUDED_CONSTANTS:
            continue
        try:
            value = getattr(_config, name)
        except Exception:
            continue
        if not isinstance(value, (bool, int, float, str, bytes,
                                  tuple, list, set, frozenset, dict,
                                  type(None))):
            continue                     # functions, modules, classes
        parts.append(f"const:{name}={_stable_repr(value)}")
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return digest[:16]


# Sentinel telling "the attribute was never set" from "it was set to empty".
_UNSET = object()


#: ``(path, size, mtime_ns) -> sha256`` of the input files
#: :func:`_file_content_identity` has read in this process: a file whose
#: stat is unchanged is not read twice (a base raster is ~25 MB).
_CONTENT_MEMO: dict = {}


def _file_content_identity(path: str | None) -> str:
    """``<quoted basename>|<16 hex of sha256>`` of one INPUT file — its
    CONTENT, not where it lives or when it was written (#2050, owner
    RULINGS 2026-11-13o: a refresh that yields the same bytes keeps every
    patch built on it).  ``<quoted basename>|missing`` when it cannot be
    read, ``none`` for no path.  Memoised on the file's stat."""
    if not path:
        return "none"
    name = _quote(os.path.basename(path))
    try:
        stat = os.stat(path)
        key = (os.path.abspath(path), stat.st_size, stat.st_mtime_ns)
        digest = _CONTENT_MEMO.get(key)
        if digest is None:
            from auto_patch_v2.airport.file_hash import sha256_file
            digest = _CONTENT_MEMO[key] = sha256_file(path)
    except OSError:
        return name + "|missing"
    return f"{name}|{digest[:16]}"


def content_list_identity(paths) -> str:
    """``;``-joined :func:`_file_content_identity`, sorted — the content
    twin of :func:`identity_list` (``""`` = read nothing)."""
    return ";".join(sorted(_file_content_identity(p) for p in (paths or ())))


def dem_fingerprint(tile, icao: str | None = None, *,
                    content: bool = True) -> str:
    """Fingerprint of the DEM INPUTS this airport's elevations were solved on.

    BY CONTENT (#2050, owner RULINGS 2026-11-13o): every input file is
    named by its basename and the sha256 of its bytes
    (:func:`_file_content_identity`), and the composite source string by
    its tokens' basenames — a re-download that gives the same raster, or
    a corpus moved to another folder, keeps the patch.  ``content=False``
    is the stamp as written before #2050 (path+size+mtime), which the
    gate still accepts so no patch rebuilds for the change of key alone.

    Deliberately NOT a fingerprint of the DEM the solve saw: that surface is a
    derived artifact (``Data<tile>.alt`` is rewritten by the vector/mesh steps
    of the very build that would consume this patch), so keying on it would
    self-invalidate every patch on every tile build.  Two input facets instead:

    * ``spec`` — a digest over the DEM SOURCE SPECIFICATION for this tile: the
      composite source string the tile DEM was constructed from
      (``base;inset;inset``, which already names a ``custom_dem`` and every
      cached inset), the identity of each source token that is a file on disk,
      the generic per-tile ``.tif`` when the base token is empty
      (``DEM.load_data`` prefers it over the configured provider, so its
      arrival changes the DEM),
      and the tile's elevation settings — level, smoothing, inset and grid
      knobs — plus the app-level base elevation source, and each base cell
      this load took from a fallback source (#561).  This facet is
      TILE-WIDE on purpose even though the patch is one airport's: the inset
      set drives ``densify_tile_dem_for_insets``, which resets the working
      grid posting for the whole tile, so an inset arriving anywhere on it
      really can move this airport's sampled elevations.
    * ``insets`` — the identities (path+size+mtime) of the airport-elevation
      inset rasters that ACTUALLY baked into this tile's DEM, from the
      provenance ``bake_airport_insets_into_alt_dem`` stamps on the DEM object,
      filtered to this airport.  ``unbaked`` (the bake step never ran — the
      standalone raw-load path) is a DIFFERENT value from ``none`` (it ran and
      baked nothing for this airport), so the silent-raw-DEM case cannot be
      confused with a never-baked one.

    Returns ``"absent"`` with no tile — a value no live tile produces, so a
    patch stamped from a real build never compares equal to a gate that has
    lost its tile.
    """
    if tile is None:
        return "absent"
    ident = _file_content_identity if content else _identity
    dem = getattr(tile, "dem", None)
    spec_parts: list[str] = []
    source_spec = getattr(dem, "source_path", None) if dem is not None else None
    if dem is None:
        spec_parts.append("dem:nodem")
    else:
        tokens = str(source_spec or "").split(";")
        if content:
            named = ";".join(os.path.basename(t) for t in tokens)
            spec_parts.append(f"dem:{named!r}")
        else:
            spec_parts.append(f"dem:{source_spec!r}")
        for token in tokens:
            if token and os.path.exists(token):
                spec_parts.append("src:" + ident(token))
        if not tokens or not tokens[0]:
            # Empty base token: DEM.load_data falls back to the generic
            # per-tile .tif when one exists, before consulting the provider
            # registry.  Stat it so dropping one in is seen as a DEM change.
            try:
                import O4_File_Names as _FNAMES

                generic = _FNAMES.generic_tif(tile.lat, tile.lon)
                if os.path.exists(generic):
                    spec_parts.append("generic:" + ident(generic))
            except Exception:
                pass
    for name in DEM_TILE_SETTINGS:
        value = getattr(tile, name, _UNSET)
        if name in _MODE_VALUED_KEYS and value is not _UNSET:
            # NORMALISED (spec §A.5, RULINGS 2026-09-18e): the key became a
            # str enum on 2026-09-18.  Recording the raw value would make
            # every auto-patch on every existing install read stale exactly
            # once and rebuild (a tile-wide 60 s x N regression for a pure
            # relabel), because the stamp on disk says "True" and the tile
            # now says "ICAO".
            value = normalize_mode(value, name)
        if _STAMPED_WHEN_SET.get(name, _UNSET) == value:
            # A setting added after stamps existed is recorded only off its
            # default, so every patch stamped before it stays current.
            continue
        spec_parts.append(f"cfg:{name}={value!r}")
    # Base cells read from a FALLBACK source because the configured one could
    # not be reached (#561, ``elevation_access.base_fallback``).  One line per
    # substituted cell and NONE in an ordinary build, so every existing stamp
    # is unchanged; a patch solved beside a substituted cell reads stale once
    # the configured source is back, and is rebuilt on the real base.
    for record in sorted(
            (r for r in (getattr(dem, "base_substitutions", None) or ())
             if isinstance(r, dict)),
            key=lambda r: str(r.get("cell"))):
        spec_parts.append("base_fallback:%s=%s|%s" % (
            record.get("cell"), record.get("code"),
            ident(record.get("path"))))
    # Base void posts filled from a fallback source (#1465,
    # ``elevation_access.base_voids``): none on a void-free base cell, so
    # every such stamp is unchanged.
    for record in sorted(
            (r for r in (getattr(dem, "base_void_fills", None) or ())
             if isinstance(r, dict)),
            key=lambda r: (str(r.get("cell")), str(r.get("code")))):
        spec_parts.append("base_voids:%s=%s|%s" % (
            record.get("cell"), record.get("code"),
            ident(record.get("path"))))
    # #2328: the lidar shoreline (airports included) moves the coast the
    # patch's water witness, seawall and flat-site cut read.  By GEOMETRY,
    # and no row without one, so every other stamp is unchanged.
    import O4_Lidar_Shoreline as _SHORE

    shore = _SHORE.product_identity(tile)
    if shore:
        spec_parts.append("lidar_shoreline:" + shore)
    try:
        # The app-level base source is a per-tile setting only in effect when
        # ``custom_dem`` is empty; the config registry assigns it onto
        # O4_DEM_Utils (``"module": "DEM"``), which any real tile build has
        # already imported to construct ``tile.dem``.
        import O4_DEM_Utils as _DEM

        spec_parts.append(
            f"app:base_elevation_source="
            f"{getattr(_DEM, 'base_elevation_source', _UNSET)!r}")
    except Exception:
        spec_parts.append("app:base_elevation_source=unknown")
    spec = hashlib.sha256("\n".join(spec_parts).encode("utf-8")).hexdigest()

    if dem is None:
        insets = "nodem"
    else:
        recorded = getattr(dem, DEM_INSET_PROVENANCE_ATTR, _UNSET)
        if recorded is _UNSET:
            insets = "unbaked"
        else:
            paths = []
            for entry in (recorded or ()):
                if not isinstance(entry, dict):
                    continue
                if icao is not None and entry.get("icao"):
                    if str(entry["icao"]).upper() != str(icao).upper():
                        continue
                if entry.get("path"):
                    paths.append(entry["path"])
            insets = ((content_list_identity if content else identity_list)(
                paths) if paths else "none")
    return f"spec:{spec[:16]};insets:{insets}"


def solve_settings_fingerprint(tile) -> str:
    """Fingerprint of the tile cfg knobs the airport SOLVE reads (#36).

    ``road_grade_limit`` and ``lane_width`` travel from the tile through
    the driver's task dict into ``auto_patch_v2.pipeline.build`` (the
    road-profile fit target, RULINGS 04t-4) and change emitted elevations,
    yet no stamp carried them — a user editing either kept reusing the old
    patch (road-clamp-scope spec census row 17).  One ``cfg:name=value``
    line per :data:`SOLVE_TILE_SETTINGS` entry, digested; an attribute the
    tile does not carry records as the literal ``unset`` (never the
    sentinel's repr, whose address differs per process) so "never set" and
    "set to None" stay distinct.  ``"absent"`` with no tile, like
    ``dem_fingerprint``.
    """
    if tile is None:
        return "absent"
    parts = []
    for name in SOLVE_TILE_SETTINGS:
        value = getattr(tile, name, _UNSET)
        parts.append(f"cfg:{name}="
                     + ("unset" if value is _UNSET else repr(value)))
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def engine_version() -> str:
    """The running engine's version string, or ``absent``.

    Imported the way the rest of the engine does it (``import O4_Version``).
    Stamped on every patch as ``o4_engine`` to name the engine that built
    it; NOT compared by the freshness gate since owner Q158 (2026-10-26),
    which superseded the 2026-07-24 ruling that every engine build
    invalidates every patch: ``o4_code`` and ``o4_tools`` carry what a
    rebuilt engine can change.
    """
    try:
        import O4_Version

        return str(getattr(O4_Version, "version", "") or "") or "absent"
    except Exception:
        return "absent"


def freshness_mismatch(stamped: dict, live: dict) -> str | None:
    """First stamp key whose stamped value is missing or differs, else None.

    Fail-safe by construction: a key missing from EITHER side reports as a
    mismatch, so an old-format patch, a patch written by a standalone tool, and
    a gate that could not compute a live value all rebuild rather than being
    compared as "both absent, therefore equal".
    """
    changed = freshness_mismatches(stamped, live)
    return changed[0] if changed else None


def freshness_mismatches(stamped: dict, live: dict) -> list[str]:
    """EVERY stamp key whose stamped value is missing or differs, in
    ``FRESHNESS_COMPARED_KEYS`` order (:func:`freshness_mismatch` is its
    first) — the patch editor names all the inputs that moved."""
    return [key for key in FRESHNESS_COMPARED_KEYS
            if key not in stamped or key not in live
            or stamped[key] != live[key]]
