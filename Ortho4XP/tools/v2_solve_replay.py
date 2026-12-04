#!/usr/bin/env python3
"""THE v2 SOLVE REPLAY — capture one airport's v2 pipeline product at the
territory stage ONCE, then re-run the constraint generators and the solve
under the CURRENT tree as often as a change needs, without paying for the
load / classify / planar stages again (the synthetic-first solve-arm
pattern of ``docs/specs/auto-patch-v2/heca-sag-ablation/ablate_heca_pin.py``,
promoted on its second use by lane ``v2chord``).

    venv/bin/python tools/v2_solve_replay.py --capture ICAO --out DIR/ICAO.pkl
    venv/bin/python tools/v2_solve_replay.py --capture ICAO --out DIR/ICAO.pkl --data-overlay DIR
    venv/bin/python tools/v2_solve_replay.py --replay DIR/ICAO.pkl [--from constraints|shapes|planar|classify]
        [--drop-generator G ...] [--json OUT.json] [--z-out Z.npy] [--why-hard [N]]
    venv/bin/python tools/v2_solve_replay.py --why-from SOLVED.pkl --why-hard [N]
    venv/bin/python tools/v2_solve_replay.py --capture ICAO --out DIR/ICAO.pkl --stage-cache
    venv/bin/python tools/v2_solve_replay.py --replay-cache ICAO [--why-miss] [replay flags]
    venv/bin/python tools/v2_solve_replay.py --replay DIR/ICAO.pkl --witness
        [--witness-labels L.json] [--imagery-dir TILE_DIR ...] [--json OUT.json]

``--witness`` (#1359): the terrain witness's dry read on a capture — every
runway end's threshold vote (Q1), every runway band edge's lidar break and
image edge (Q4), every mapped tunnel mouth's cut vote (Q5) — and, with
labels, the spec §8 bars (``tools/v2_witness.py``).

``--stage-cache`` / ``--replay-cache`` (issue #844): the front half runs
through the v2 stage cache — written by the capture, served read-only to
the replay (``tools/replay_stage_cache.py``).

``--drop-generator`` also takes the pseudo-generator ``eat_ramp_reach``:
the EAT's §36 (5) trend WITHDRAWAL is a channel edit made before the
solve, not a row, so it is dropped by name here rather than by row
filter (``eat_anchor_rect`` drops the pins and their reach together).

``--capture`` runs load → PACK PARTITION + GROUPS (owner RULINGS
2026-09-11j; folded in 2026-09-12u after a replay off a capture without
them silently solved a different problem — no foot rows, no pad relief)
→ classify → planar (which labels the SHAPES, owner RULINGS 2026-09-08k)
→ flat site → road profile → shape stage exactly as ``pipeline/build.py``
does and pickles the airport, the classification, the planar map and the
stage.  A capture predating that is REFUSED BY NAME at replay
(:func:`capture_has_groups`).  It ALSO records THE CAPTURE STATE — the
module registries the planar stage fills and the constraint generators
read (``auto_patch_v2.pipeline.capture_state``: ``HELD``, ``PLATEAUS``,
``PLATFORMS``, ``TERRACES``, ``PAD_AIRSIDE``) — because a LATE resume
cannot re-derive them, and read every one EMPTY until 2026-10-02 (issues
#224: KCLT 65,212 rows against the build's 49,981 on an identical vertex
set; #208: HECA §5a relaxed 822 rows against 108, and two jetway strips
armed that the build held disarmed).  A capture that carries no such
record REFUSES ``--from shapes|constraints`` BY FIELD NAME
(:func:`install_capture_state`); ``--from classify|planar`` re-runs the
planar build, which refills them.  ``--replay`` resumes from
the named stage (``constraints``: generators + joint filter + solve, the
default; ``shapes``: the shape stage too; ``planar``: the planar build
too — for a change in the map or the shapes) and
prints, per runway with two CIFP thresholds, the crown-ridge BOW (min of
z − the threshold line), the ridge minimum and its station, and z − DEM
over the ridge (mean / min / max); the law-tier line, the yielded-rows
figure per family and per shape (``constraints.yielding.yielded_rows``),
the shapes (count, the largest, the shape of each ``--site``), the joint
steps and the solve wall (ONE pass, 08k (4)).  No patch is written: this is the solve arm, the emitted
patch is the closing build's (``harness/build_airport.py``).

Run it from ``Ortho4XP/``; read-only on the shared corpus (the capture
reads through the production loader like a build; nothing is written
outside ``--out`` / ``--json``).  ``--data-overlay DIR`` declares a
LANE-LOCAL overlay for the corpus dirs it carries (issue #156,
:func:`resolve_data_overlay`, :func:`arm_data_overlay`) and is RECORDED
in the capture (and in ``<out>.overlay.json`` for ``harness/frames.py``);
it is a read-side declaration and authorises no write."""
from __future__ import annotations

# The console is UTF-8 before anything prints (#171, #125): ONE derivation
# site, ``src/O4_Console_Encoding.py``.  Self-contained and ahead of every
# other import because a tool's own ``--help`` carries the house spelling
# (``Δ``, ``ε``, ``≥``, ``→``) and a Windows console RAISES on those
# rather than mangling them.  Twin: ``tests/test_console_encoding.py``.
import os as _o4os, sys as _o4sys                                    # noqa: E402
_o4sys.path.insert(0, _o4os.path.join(_o4os.path.dirname(_o4os.path.dirname(
    _o4os.path.abspath(__file__))), "src"))
import O4_Console_Encoding as _o4console                             # noqa: E402
_o4console.configure_console_streams()

import argparse
import dataclasses as _dc
import json
import math
import os
import pickle
import re as _re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

#: THE LANE-LOCAL DATA OVERLAY (issue #156).  Two provider lanes
#: (``las130``, ``cwcb154``) needed a capture on an inset a provider had
#: just produced lane-locally, and took it by temporarily REPLACING the
#: worktree's ``Elevation_data`` SYMLINK with their overlay directory and
#: putting it back afterwards.  Nothing recorded it: the pickle another
#: lane replays claims the shared corpus.  This flag makes the overlay a
#: DECLARED input that travels IN the capture.
DATA_OVERLAY_FLAG = "--data-overlay"
#: the env default, for a lane that declares the overlay once per shell
DATA_OVERLAY_ENV = "O4_DATA_OVERLAY"
#: the key the overlay frame is RECORDED under, in the capture pickle, in
#: the ``--solved-out`` pickle and in a ``--json`` result
CAPTURE_OVERLAY_KEY = "data_overlay"
#: THE RESUMES THAT DO NOT RE-DERIVE THE MODULE REGISTRIES (issues #208,
#: #224).  ``--from classify|planar`` re-runs ``planar/build.build``, which
#: REFILLS :data:`auto_patch_v2.pipeline.capture_state.REGISTRIES`; these
#: two re-use the captured map, so the registries can only come from the
#: capture — and a capture that carries none REFUSES here by field name
#: rather than assembling a different LP from the build's.
LATE_RESUMES = ("shapes", "constraints")
#: the corpus directories an overlay may provide, named as the data root
#: lays them out (``airport/load.Inputs`` reads one root per kind).  A
#: directory the overlay does NOT carry stays on the shared corpus — that
#: is what makes this an OVERLAY rather than a snapshot.
OVERLAY_DIRS = ("Elevation_data", "OSM_data")
#: ``Inputs`` field per overlay dir
_OVERLAY_INPUT_FIELD = {"Elevation_data": "elevation_root",
                        "OSM_data": "osm_root"}


def resolve_data_overlay(spec: str | None = None, environ=None,
                         data_repo=None) -> dict | None:
    """THE OVERLAY FRAME, or ``None`` for the shared corpus alone.

    ``{"dir": <abs>, "provides": {<corpus dir>: <abs>}}``: the corpus
    directories this overlay carries, and nothing else.  Pure — no
    environment is armed, no file is read or written (issue #156; the
    standing note that ``--allow-degraded-dem`` authorises NO write holds
    here too: declaring an overlay is a READ-side act, and the
    shared-repo write guard stays armed around the capture either way).

    WHY NOT ``--corpus snapshot:DIR``, ``harness/build_airport.py``'s
    spelling for a non-shared corpus (RULINGS ``7e90032``: extend a
    near-fit, never fork it — which applies to flag vocabularies).  That
    flag names a hash-stamped, manifest-VERIFIED SNAPSHOT that REPLACES
    the corpus: ``corpus_snapshot.verify`` refuses a snapshot whose
    manifest carries no complete read set for the airport, and ``mount``
    re-points every corpus dir of the worktree at it.  A provider's fresh
    inset has no manifest and no complete read set; it is a few files
    that must be read BEFORE the shared corpus with the rest of the
    corpus untouched.  Honouring ``--corpus`` here would have meant
    either weakening the snapshot's verification or calling an
    unverified partial tree a snapshot — so the two stay two acts with
    two names, and BOTH are recorded.

    AN OVERLAY INSIDE THE SHARED DATA REPO REFUSES BY NAME (issue #420):
    it is not lane-local — it is the shared corpus (or a corner of it)
    under another name, so the capture would record a "lane-local
    overlay" that every lane already reads.  ``data_repo``: the shared
    repo to judge against (default ``shared_repo_guard.DATA_REPO``, the
    harness's own; a twin passes a tmp path).
    """
    environ = os.environ if environ is None else environ
    val = spec if spec is not None else (environ.get(DATA_OVERLAY_ENV) or None)
    if not val:
        return None
    d = Path(val).expanduser().resolve()
    if not d.is_dir():
        raise SystemExit(f"REFUSING: {DATA_OVERLAY_FLAG} {val!r}: not a "
                         f"directory")
    if data_repo is None:
        _harness_dir = str(ROOT / "tools" / "harness")
        if _harness_dir not in sys.path:
            sys.path.insert(0, _harness_dir)
        from shared_repo_guard import DATA_REPO as data_repo
    repo = Path(data_repo).expanduser().resolve()
    if d == repo or repo in d.parents:
        raise SystemExit(
            f"REFUSING: {DATA_OVERLAY_FLAG} {d}: lies inside the SHARED data "
            f"repo {repo} — an overlay is LANE-LOCAL data read before the "
            f"shared corpus, and a directory of the shared repo is the shared "
            f"corpus under another name (owner ruling e9daef5).  Put the "
            f"overlay in the lane's own tree or scratch dir")
    provides = {name: str(d / name) for name in OVERLAY_DIRS
                if (d / name).is_dir()}
    if not provides:
        raise SystemExit(
            f"REFUSING: {DATA_OVERLAY_FLAG} {d}: carries none of "
            f"{', '.join(OVERLAY_DIRS)} — an overlay is a data root whose "
            f"named corpus directories take precedence over the shared "
            f"corpus's, not a bag of files")
    return {"dir": str(d), "provides": provides}


def overlay_inputs(inputs, frame: dict | None):
    """``inputs`` with the overlay's roots in place of the shared ones —
    only for the directories the overlay PROVIDES.  ``None`` returns the
    inputs unchanged (identity), so the shared-corpus path is untouched."""
    if not frame:
        return inputs
    over = {_OVERLAY_INPUT_FIELD[name]: path
            for name, path in frame["provides"].items()
            if name in _OVERLAY_INPUT_FIELD}
    return _dc.replace(inputs, **over) if over else inputs


def capture_dem_inputs():
    """The two fields of the capture's ``inputs`` that
    :func:`overlay_refusal` reads, WITHOUT importing the engine (the
    capture's cache redirects must precede that import, lane ``v2padqp``):
    :func:`capture` takes ``default_inputs()`` bare — the PRODUCTION frame
    over the engine tree's own ``Elevation_data`` (``planar/__main__.
    ENGINE_DIR`` is this tool's ``ROOT``).  ``main`` judges the overlay on
    it BEFORE any arm line is printed (issue #420)."""
    import types
    return types.SimpleNamespace(dem_frame="production",
                                 elevation_root=str(ROOT / "Elevation_data"))


def _data_overlay():
    """``tools/harness/data_overlay.py`` — the lane-local view, the overlay
    manifest and its staleness check (stdlib only, no engine import)."""
    _harness_dir = str(ROOT / "tools" / "harness")
    if _harness_dir not in sys.path:
        sys.path.insert(0, _harness_dir)
    import data_overlay
    return data_overlay


def _same_corpus(a, b) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def overlay_refusal(inputs, frame: dict | None) -> str | None:
    """Why ``frame`` CANNOT be laid over ``inputs``' elevation corpus, or
    ``None``: a path that is a file on one side and a directory on the
    other (:func:`data_overlay.view_conflicts`).  ``main`` asks this BEFORE
    any arm line is printed (issue #420: a refused arm is never announced).

    Until issue #156's second round an ``Elevation_data`` overlay REFUSED
    here outright — measured 2026-10-05 (lane ``tools321``, CYXY) dying
    mid-load in ``airport/dem_production._check_corpus``, because the core
    reads ``Elevation_data`` from its own data root.  :func:`arm_data_overlay`
    now points the core AND ``elevation_root`` at one lane-local view, so
    that check holds and the overlay takes effect."""
    if not frame or "Elevation_data" not in frame["provides"]:
        return None
    ours = frame["provides"]["Elevation_data"]
    if _same_corpus(ours, inputs.elevation_root):
        return None                      # the same corpus under another name
    why = _data_overlay().view_conflicts(inputs.elevation_root, ours)
    return None if why is None else (
        f"REFUSED: {DATA_OVERLAY_FLAG} {frame['dir']}: {why} — an overlay "
        f"replaces files and adds paths, it never swaps a file for a directory")


#: where a capture's lane-local elevation views live (``tmp/`` is a lane
#: PRODUCT dir — never mounted from the shared repo)
OVERLAY_VIEW_DIR = ROOT / "tmp" / "data_overlay_views"


def arm_data_overlay(inputs, frame: dict | None):
    """``(inputs, frame)`` with the overlay IN EFFECT and RECORDED.

    Every provided directory that is not the shared corpus under another
    name is hashed into ``frame["files"]`` (the replay's staleness check).
    ``OSM_data`` is read through ``inputs.osm_root`` directly.  An
    ``Elevation_data`` overlay is composed into a lane-local VIEW
    (:func:`data_overlay.compose_view` — overlay files win, every other
    entry links to the shared corpus) and, in the production DEM frame, the
    core's ``Elevation_dir`` is pointed at the same view, so the engine's
    one-corpus check (``dem_production._check_corpus``) holds — and still
    refuses if anything re-points the core afterwards.  No engine code, no
    worktree symlink, no shared-repo byte is touched."""
    if not frame:
        return inputs, frame
    dov = _data_overlay()
    shared = {"Elevation_data": inputs.elevation_root, "OSM_data": inputs.osm_root}
    own = [n for n, p in sorted(frame["provides"].items())
           if not _same_corpus(p, shared[n])]
    frame = {**frame, "manifested": own,
             "files": dov.overlay_manifest(frame["dir"], own)}
    inputs = overlay_inputs(inputs, frame)
    if "Elevation_data" in own:
        view = dov.compose_view(shared["Elevation_data"],
                                frame["provides"]["Elevation_data"], OVERLAY_VIEW_DIR)
        frame["elevation_view"] = str(view)
        inputs = _dc.replace(inputs, elevation_root=str(view))
        if getattr(inputs, "dem_frame", "production") == "production":
            from auto_patch_v2.airport.dem_production import ProductionDem
            ProductionDem._ensure_core_path()
            import O4_File_Names as FNAMES
            FNAMES.Elevation_dir = str(view)
    return inputs, frame


def overlay_stale(frame: dict | None) -> str | None:
    """Why the overlay a capture recorded is no longer that overlay (the
    first file missing, changed or added, by name), or ``None``.  A frame
    recorded before the manifest (no ``files``) cannot be judged: ``None``."""
    if not frame or "files" not in frame:
        return None
    return _data_overlay().stale_reason(frame["dir"], frame["files"],
                                        frame.get("manifested", ()))


def capture_data_overlay(cap: dict) -> dict | None:
    """The overlay frame a capture was taken on, or ``None``.  A capture
    written before issue #156 carries no key and reads as the shared
    corpus, which is what it was."""
    return cap.get(CAPTURE_OVERLAY_KEY) or None


def overlay_line(icao: str, frame: dict | None) -> str:
    """The ONE line that says this read was not the shared corpus."""
    if not frame:
        return f"[{icao}] data corpus: the SHARED repo"
    return (f"[{icao}] DATA OVERLAY (issue #156, declared and recorded): "
            f"{frame['dir']} provides "
            + ", ".join(sorted(frame["provides"])))


def _capture_state():
    """The ONE capture-state module (``auto_patch_v2.pipeline.
    capture_state``), imported lazily so ``--help`` and the offline twins
    pay no engine import."""
    from auto_patch_v2.pipeline import capture_state
    return capture_state


def install_capture_state(rec: dict, icao: str, stage: str, source: str,
                          recapture: str, required: bool = True,
                          reg=None) -> tuple[str, ...]:
    """THE CAPTURE STATE OF ``rec``, INSTALLED into ``reg`` (the registries
    of the map the resume solves; default ``rec["pm"]``'s, or a fresh
    record when ``rec`` carries no map) — or a REFUSAL naming every
    field it does not carry (issues #208, #224).

    ``rec`` is a ``--capture`` pickle or a ``--solved-out`` pickle; ``stage``
    is the resume the caller is about to run.  The record is REQUIRED where
    the stage cannot re-derive the registries itself — the late resumes
    (:data:`LATE_RESUMES`) and every instrument that reads a solved pickle,
    whose emit half reads ``PLATFORMS`` / ``TERRACES`` through
    ``pipeline/publication``.  ``--from classify|planar`` re-runs
    ``planar/build.build``, which refills them, so there the record is
    installed when present and its absence is not a refusal.

    THE REFUSAL IS THE POINT.  A registry the record does not carry is
    EMPTY in this process, and the replay then assembles a different LP
    from the build's and says nothing — which is how #208 and #224 were
    adjudicated for weeks as replay-vs-build "divergence"."""
    cstate = _capture_state()
    state = rec.get(cstate.CAPTURE_STATE_KEY)
    gone = cstate.missing(state)
    if gone and (required or stage in LATE_RESUMES):
        raise SystemExit(cstate.refusal(icao, stage, source, gone, recapture))
    if reg is None:
        pm = rec.get("pm")
        if pm is not None:
            reg = pm.registries
        else:
            from auto_patch_v2.model.registries import Registries
            reg = Registries()
    installed = cstate.install(reg, state)
    print(cstate.line(icao, installed, state, reg))
    return installed


def capture_has_groups(cap: dict) -> bool:
    """IS THIS CAPTURE THE BUILD'S WHOLE PRE-SOLVE HALF? (owner RULINGS
    2026-09-12u, spec \u00a730 (3a)).  A capture written before the pack
    partition was folded in carries an ``Airport`` with no ``partition``
    and no derived ``groups``, and a replay off it silently solves a
    DIFFERENT problem.  One derivation, so the refusal and its twin read
    the same predicate.

    THE PREDICATE IS "THE DERIVATION RAN", NOT "IT FOUND SOMETHING"
    (lane ``v2roadcap2``, 2026-09-13).  It read ``bool(groups.groups)``
    and so refused every capture of an airport that HAS no groups —
    KCLT's pack partitions 7,163 bodies into 0 groups, and a complete,
    current capture of it could not be replayed at all.  An empty group
    set is a measurement, not a missing stage; a capture predating 12u
    is still caught by ``partition is None``, which is what actually
    distinguishes the two."""
    ap = cap.get("airport")
    return (getattr(ap, "partition", None) is not None
            and getattr(ap, "groups", None) is not None)


def _placement_override(law, over: dict[str, object]):
    """Return ``law`` with ``[placement]`` keys replaced (the CAPTURE arm).

    §16g (10)'s pad keys (``pad_from_cluster``, ``pad_airside_clip``) are
    read in ``classify/evidence._pads`` and ``planar/overlay`` — both
    UPSTREAM of the capture — so ``--design-weight`` (a ``[design]``
    override applied at REPLAY) cannot arm them and a replay of a
    pads-OFF capture silently measures the pads-OFF law however the toml
    reads.  This is the capture-time twin of that override: one matched
    pair is two captures of the same tree, not two edits of the shipped
    law (lane ``v2padqp``, §16g (10) (11)).
    """
    import dataclasses as _d
    # ``SECTION.KEY`` names another ``structures.toml`` section (lane
    # ``unitplatform2``: ``building_pad.frontage_hold=false`` — the block
    # planner is read in ``planar/overlay`` too, so its matched base arm is
    # this same one-variable replay-time arm)
    other = {k: v for k, v in over.items() if "." in k}
    over = {k: v for k, v in over.items() if "." not in k}
    for k, v in other.items():
        sec, key = k.split(".", 1)
        tab = getattr(law.tables.structures, sec, None)
        if tab is None or key not in {f.name for f in _d.fields(tab)}:
            raise SystemExit(f"--placement: no such [structures] key {k!r}")
        cur = getattr(tab, key)
        val = (str(v).strip().lower() in ("1", "true", "yes", "on")
               if isinstance(cur, bool) else
               type(cur)(v) if isinstance(cur, (int, float)) else v)
        law = _dc.replace(law, tables=_dc.replace(
            law.tables, structures=_dc.replace(
                law.tables.structures, **{sec: _dc.replace(tab, **{key: val})})))
    fields = {f.name: f.type for f in _d.fields(law.tables.structures.placement)}
    kw: dict[str, object] = {k: v for k, v in other.items()}
    for k, v in over.items():
        if k not in fields:
            raise SystemExit(f"--placement: no such [placement] key {k!r}")
        cur = getattr(law.tables.structures.placement, k)
        if isinstance(cur, bool):
            kw[k] = str(v).strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(cur, (int, float)):
            kw[k] = type(cur)(v)
        else:
            kw[k] = v
    pl = _dc.replace(law.tables.structures.placement,
                     **{k: v for k, v in kw.items() if "." not in k})
    st = _dc.replace(law.tables.structures, placement=pl)
    return _dc.replace(law, tables=_dc.replace(law.tables, structures=st)), kw


#: The cache families a capture READS AND WRITES in the engine: both must
#: resolve OUTSIDE the shared data repo before :func:`capture` runs (#64).
CAPTURE_REDIRECTED_SCOPES = frozenset({"airport_mod_cache", "dsf_cache"})


def require_capture_isolation() -> None:
    """Refuse (``SystemExit``) unless every scope in
    :data:`CAPTURE_REDIRECTED_SCOPES` resolves outside the shared repo —
    the judge is ``shared_repo_guard.redirected_scopes``, the audit's own
    predicate (the engine's accessors, asked now)."""
    _harness_dir = str(ROOT / "tools" / "harness")
    if _harness_dir not in sys.path:
        sys.path.insert(0, _harness_dir)
    from shared_repo_guard import DATA_REPO, redirected_scopes
    missing = sorted(CAPTURE_REDIRECTED_SCOPES - redirected_scopes())
    if missing:
        raise SystemExit(
            f"REFUSING capture: {', '.join(missing)} still resolve(s) into the "
            f"SHARED data repo {DATA_REPO} — a capture would write it (#64; "
            f"owner ruling e9daef5).  Run it through the CLI "
            f"(`v2_solve_replay.py --capture ICAO --out PKL`), which arms the "
            f"guard and the lane-local O4_DSF_CACHE_DIR / "
            f"O4_AIRPORT_MOD_CACHE_DIR overlays before the engine is imported.")


def _capture_guarded(icao: str, out: Path | None, mod_cache_root: str | None = None,
                     placement: dict[str, object] | None = None,
                     rule: dict[str, object] | None = None,
                     cifp_dir: str | None = None,
                     data_overlay: str | None = None, stage_cache: str = "off",
                     why_miss: bool = False, no_imagery: bool = False,
            allow_degraded_dem: bool = False, imagery_paths: str = "") -> dict:
    """:func:`capture` with the shared-repo guard and the lane-local cache
    redirects armed around it (``harness/build_airport.
    arm_shared_repo_protection``, the ONE arming composition).  The
    REDIRECT must happen before the engine is imported, which is why it
    is here and not inside the capture (lane ``v2padqp``).  ``out=None``
    (``--replay-cache``) pickles nothing; the redirect's per-run area is
    then ``tmp/replay_cache``."""
    work = out.parent if out is not None else ROOT / "tmp" / "replay_cache"
    work.mkdir(parents=True, exist_ok=True)
    _harness_dir = str(ROOT / "tools" / "harness")
    if _harness_dir not in sys.path:
        sys.path.insert(0, _harness_dir)
    from build_airport import (arm_shared_repo_protection as _arm,
                               report_guard_churn as _churn)
    _guard, _redirects = _arm(ROOT, work, f"cap_{icao}")
    _guard.__enter__()
    try:
        return capture(icao, out, mod_cache_root, placement, rule, cifp_dir,
                       data_overlay, stage_cache, why_miss, no_imagery,
                       allow_degraded_dem, imagery_paths)
    finally:
        _guard.__exit__(None, None, None)
        _churn(_guard)
        print("[guard]", "shared repo UNCHANGED" if not _guard.blocked
              else f"BLOCKED {_guard.blocked}", flush=True)


def _rules_override(rules, over: dict[str, object]):
    """Return ``rules`` with ``classify/rules.toml`` keys replaced (the
    CAPTURE arm), as :func:`_placement_override` does for ``[placement]``.

    A CLASSIFY-stage key is read UPSTREAM of the capture — the capture
    holds the classification — so no replay-time override can arm one and
    a matched pair on a classify law has to be two CAPTURES.  Doing that
    by EDITING the shipped toml between the arms is exactly the defect
    RULINGS 2026-09-15az records (disarming a head by prefix also deleted
    ``foot_row_rulings`` and silently re-priced every foot row); this makes
    the arm ONE command-line variable instead, on one unedited tree.
    ``SECTION.KEY=VALUE``, e.g. ``--rule corridor.runway_shoulder_band=false``
    (lane ``v2shoulderband``, §40 (5))."""
    import dataclasses as _d
    for spec, v in over.items():
        if "." not in spec:
            raise SystemExit(f"--rule: expected SECTION.KEY=VALUE, got {spec!r}")
        sec, key = spec.split(".", 1)
        if not hasattr(rules, sec):
            raise SystemExit(f"--rule: no such rules section {sec!r}")
        node = getattr(rules, sec)
        if not any(f.name == key for f in _d.fields(node)):
            raise SystemExit(f"--rule: no such [{sec}] key {key!r}")
        cur = getattr(node, key)
        if isinstance(cur, bool):
            val: object = str(v).strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(cur, (int, float)):
            val = type(cur)(v)
        elif isinstance(cur, (tuple, list)):
            # a list key (``surfaces.graded_codes=1,2,3,15``): comma-
            # separated, each element typed like the shipped first one
            # (lane ``nlwf``, the transparent-apron arm)
            elem = type(cur[0]) if cur else str
            val = type(cur)(elem(t.strip()) for t in str(v).split(",")
                            if t.strip())
        else:
            val = v
        rules = _dc.replace(rules, **{sec: _dc.replace(node, **{key: val})})
    return rules


def capture(icao: str, out: Path | None, mod_cache_root: str | None = None,
            placement: dict[str, object] | None = None,
            rule: dict[str, object] | None = None,
            cifp_dir: str | None = None,
            data_overlay: str | None = None, stage_cache: str = "off",
            why_miss: bool = False, no_imagery: bool = False,
            allow_degraded_dem: bool = False, imagery_paths: str = "") -> dict:
    """THE CAPTURE IS ``pipeline/build.py``'s OWN PRE-SOLVE HALF, WHOLE
    (owner RULINGS 2026-09-12u, spec §30 (3a)).  Until 12u it ran
    load → classify → planar and SKIPPED the pack partition and the group
    derivation ``build.py:288-318`` runs BEFORE classify — so the captured
    ``Airport`` carried no ``partition`` and no ``groups``, and every
    replay off it silently solved a DIFFERENT problem: no ``foot_rows``,
    no ``pad_relief`` targets, no basin bodies.  Scout ``v2unsettled``
    paid for that trap once (its ``capture2.py``, folded in here): the
    replay of the shipped LEMD solve could not reproduce the shipped hard
    set until the partition and the groups were captured with it.  ONE
    ``ResourceCache`` for the whole capture, and the same objects handed
    to ``build_planar`` — the pack is read once, as the build reads it.

    THE SHARED-REPO GUARD AND THE LANE-LOCAL CACHE REDIRECTS are armed by
    the CLI around this call (:func:`_capture_guarded`) through
    ``harness/build_airport.arm_shared_repo_protection`` — the ONE arming
    composition (CLAUDE.md; the ``classify_report.py`` precedent, ten
    corpus files written by an unguarded in-process engine call) — and
    every capture prints ``[guard] shared repo UNCHANGED``.  It is armed
    OUTSIDE this function because the redirect must precede the engine
    imports below (lane ``v2padqp``).

    A CAPTURE WITHOUT THE REDIRECT REFUSES HERE (#64): a direct caller of
    this function — or a CLI path that forgot the wrapper — would read and
    WRITE the shared ``Airport_mod_cache`` (``o4_dsf_object_positions_*``,
    the DSFTool dump a subprocess writes where no Python guard can see).
    :func:`require_capture_isolation` asks the engine's OWN accessors, so a
    redirect the engine would ignore reads as absent.

    ``stage_cache`` (issue #844): ``"off"`` (default), ``"write"``
    (``--stage-cache``) or ``"read"`` (``--replay-cache``) — see
    ``tools/replay_stage_cache.py``.  Returns the capture's dict; with
    ``out=None`` nothing is pickled (the read-only replay's front half)."""
    require_capture_isolation()
    from auto_patch_v2.airport.frame_entry import quantum as _fe_quantum
    from auto_patch_v2.airport.load import load_with_report
    from auto_patch_v2.airport.obj8 import ResourceCache as _RCache
    from auto_patch_v2.airport.pack_partition import partition_pack as _partition_pack
    from auto_patch_v2.classify import load_rules
    from auto_patch_v2.law import Law
    from auto_patch_v2.law.tables import group_span_max_m as _span_max
    from auto_patch_v2.pipeline.__main__ import default_inputs
    from auto_patch_v2.planar.basins import read_objects as _read_objects
    from auto_patch_v2.planar.group import derive as _derive_groups
    law = Law.for_airport(icao)
    if placement:
        law, _kw = _placement_override(law, placement)
        print(f"[{icao}] CAPTURE ARM [placement] {_kw}")
    inputs = default_inputs()
    if allow_degraded_dem:
        # the harness's --allow-degraded-dem, as a capture arm: a provider
        # that has never answered (an outage) is measured KNOWINGLY in the
        # frame the build falls back to; authorises NO write (#2038)
        inputs = _dc.replace(inputs, allow_degraded_dem=True)
        print(f"[{icao}] CAPTURE ARM allow_degraded_dem=True")
    if no_imagery:
        # #1359 the witness's OFF arm: no airport photos, every imagery vote
        # abstains (today's law at every question the imagery decides)
        inputs = _dc.replace(inputs, imagery_paths=(), imagery_scenery_dir="")
    elif imagery_paths:
        # THE APP'S PHOTOS: the airport orthophotos an app build passes as
        # ``Inputs.imagery_paths`` (``O4_Imagery_Prefetch.cached_airport_
        # imagery``), a JSON list — a classify read the imagery decides is
        # reproduced only with the photos the failing build read
        _paths = tuple(json.loads(Path(imagery_paths).read_text(encoding="utf-8")))
        inputs = _dc.replace(inputs, imagery_paths=_paths)
        print(f"[{icao}] CAPTURE ARM {len(_paths)} airport photo(s) from {imagery_paths}")
    # THE LANE-LOCAL DATA OVERLAY (issue #156), BEFORE any other input
    # override: the corpus dirs the overlay provides are read from it,
    # every other input stays on the shared corpus, and the frame is
    # pickled WITH the capture below so a replay can never mistake this
    # for a shared-corpus read.  Read-side only — the shared-repo write
    # guard armed by :func:`_capture_guarded` stays armed.
    _overlay = resolve_data_overlay(data_overlay)
    _why_not = overlay_refusal(inputs, _overlay)
    if _why_not:
        raise SystemExit(_why_not)
    inputs, _overlay = arm_data_overlay(inputs, _overlay)
    print(overlay_line(icao, _overlay))
    if mod_cache_root:
        # AN EXPLICIT OVERRIDE ONLY (lane ``v2roadcap2``, RULINGS
        # 2026-09-13ab).  ``default_inputs`` now resolves the root through
        # ``O4_File_Names.airport_mod_cache_root``, so the harness's
        # copy-on-write overlay already arrives in ``inputs`` via
        # ``O4_AIRPORT_MOD_CACHE_DIR``; this flag names a root the
        # environment does not.
        inputs = _dc.replace(inputs, mod_cache_root=mod_cache_root)
    if cifp_dir is not None:
        # CAPTURE ARM (issue #129): read CIFP from this directory instead of
        # the cfg's — an EMPTY directory is the "no CIFP" airport, without
        # touching the real X-Plane install.
        inputs = _dc.replace(inputs, cifp_dir=cifp_dir)
        print(f"[{icao}] CAPTURE ARM cifp_dir={cifp_dir!r}")
    # THE PRISTINE-DUMP HALF, THE BUILD ENTRY'S OWN IMPLEMENTATION
    # (``auto_patch.engine_v2.fresh_pack_dump``, public since lane
    # ``v2zerocrater``).  v2's read frame is the ``.dsf.anchor_bak`` and
    # v2 never runs DSFTool itself, so without this a capture of an
    # airport whose pack the object stage has written refuses at
    # ``airport/load.py:289`` — KCLT has never had such a dump (13y).  The
    # dump lands in whatever root was just resolved, which is lane-local
    # whenever an overlay is armed.
    try:
        from auto_patch.engine_v2 import airport_tiles as _apt_tiles
        from auto_patch.engine_v2 import fresh_pack_dumps as _fresh_dumps
        _harness = str(ROOT / "tools" / "harness")
        if _harness not in sys.path:
            sys.path.insert(0, _harness)
        from build_airport import resolve_tile_for as _resolve_tile
        _tile = _resolve_tile(icao, ROOT)
        if _tile is not None:
            # #1645: every tile the airport touches, as the build reads
            _dumps = _fresh_dumps(inputs.xplane_root, icao,
                                  _apt_tiles(inputs.xplane_root, icao, *_tile))
            if _dumps:
                inputs = _dc.replace(inputs, dsf_dump_path=_dumps)
                for _dump in _dumps.values():
                    print(f"  pack DSF dump (pristine read frame): {_dump}")
    except Exception as exc:                # the load stage refuses loudly
        print(f"  pack dump refresh skipped for {icao}: {exc}")
    t = time.perf_counter()
    airport, _lrep = load_with_report(icao, inputs, law)
    # THE PACK PARTITION AND THE GROUPS (build.py:288-318, verbatim in
    # kind — the pad law's bodies, feet and abutments, and the feasibility
    # verdict priced against the DEM's own fall, RULINGS 09-11j / 09-11q).
    ocache = _RCache(law.tables.structures.basin.min_solid_thickness_m,
                     _fe_quantum(law))
    pack_objects, pack_report = _read_objects(airport, law, ocache)
    _part = _partition_pack(airport, pack_objects, ocache, law)
    _to_xy, _ = airport.frame.transformers()

    def _dem_at(lat: float, lon: float) -> float | None:
        x, y = _to_xy(lon, lat)
        try:
            z = airport.dem.z(x, y)
        except Exception:
            return None
        if z is None:
            return None
        z = float(z)
        return None if z != z else z        # NaN outside the raster

    _bank = float(law.tables.emit.design.bank_slope)
    _groups = _derive_groups(_part, _span_max(law), _bank,
                             dem_at=_dem_at, bank_slope=_bank)
    airport = _dc.replace(airport, partition=_part, groups=_groups)
    airport = _stamp_connectors(airport, law, icao)
    # THE CLUSTERS, beside the partition and the groups (``pipeline/
    # build.py:370-380``, the same call on the same input).  Without them
    # ``Airport.clusters`` is empty in every replay of the capture, so
    # §30 (4)'s CLUSTER PAD and its apron reach — and §16g (10)'s derived
    # pads — are INERT and a pads-ON arm silently measures the pads-OFF
    # law (lane ``v2padvert`` 2026-09-14: "pads-ON was NOT measurable off
    # this capture").  Same trap as 12u's missing groups, same answer.
    from auto_patch_v2.planar.cluster import clusters as _derive_clusters
    _cl_t = time.perf_counter()
    airport = _dc.replace(airport, clusters=_derive_clusters(airport, law))
    # RULINGS 2026-11-25m: the underside maps, as ``pipeline/build.pack_stage``
    # derives them (never cached by a capture)
    from auto_patch_v2.airport import unit_underside as _under
    airport, (_us, _ust) = _under.attach_undersides(airport, law, ocache, cached=False)
    print(_under.log_line(icao, airport.undersides, _us, _ust))
    # #2274: the buildings the pack drapes
    from auto_patch_v2.airport import fixed_body as _fixed_body
    airport = _fixed_body.attach_fixed_bodies(airport, law, ocache)
    print(_fixed_body.log_line(icao, airport.fixed_bodies))
    from auto_patch_v2.airport.sunken_ramp import attach_sunken_ramps
    airport = attach_sunken_ramps(airport, law)       # issue #516
    from auto_patch_v2.airport.entrance_shade import entrance_pins
    from auto_patch_v2.airport.wall_reseat import attach_wall_reseats
    _epins = entrance_pins(airport, pack_objects, ocache, law)
    airport = attach_wall_reseats(airport, _epins)                # #2099 F2 P4a
    from auto_patch_v2.airport.wall_shade import attach_wall_shade
    from auto_patch_v2.classify import load_rules as _load_rules
    airport = attach_wall_shade(airport, _load_rules().service)   # issue #1633
    from auto_patch_v2.airport.unit_fence import attach_unit_fences
    airport = attach_unit_fences(airport, _load_rules(), law)      # spec 2068 A2 F1
    from auto_patch_v2.airport.cut_portal import attach_cut_portals
    airport = attach_cut_portals(airport, pack_objects, ocache, law)      # #2120 R2 P1
    from auto_patch_v2.airport.entrance_shade import attach_entrance_shade
    airport = attach_entrance_shade(airport, pack_objects, ocache, law, _epins)   # #1747
    from auto_patch_v2.airport.deck_routes import attach_deck_routes
    airport, _dr_notes = attach_deck_routes(airport, pack_objects, inputs.osm_root, law,
                                            inputs.radius_deg)        # #2090
    for _n in _dr_notes:
        print(f"[{icao}]   [deck-routes] {_n}")
    from auto_patch_v2.airport.deck_stack import log_line as _ds_line
    from auto_patch_v2.planar.deck_stack_attach import attach_deck_stacks
    airport = attach_deck_stacks(airport, pack_objects, ocache, law)     # #1971
    print(_ds_line(icao, airport.deck_stacks))
    from auto_patch_v2.planar.free_bridge import attach_free_bridges
    from auto_patch_v2.planar.free_bridge import log_line as _fb_line
    airport = attach_free_bridges(airport, pack_objects, ocache, law)     # #2065
    print(_fb_line(icao, airport.free_bridges))
    from auto_patch_v2.airport import flat_pack as _flat_pack     # flat-pack spec §1
    airport = _dc.replace(airport, flat_pack=_flat_pack.detect(airport, law))
    print(f"[{icao}] " + _flat_pack.log_line(icao, airport.flat_pack))
    # owner RULINGS 2026-10-27t/u (#1201): the walled plates, as
    # ``pipeline/build.pack_stage`` carries them
    from auto_patch_v2.airport import walled_plate as _walled_plate
    airport = _dc.replace(airport, walled_plates=_walled_plate.plates_of(pack_objects))
    print(f"[{icao}] " + _walled_plate.log_line(icao, airport.walled_plates))
    # owner RULINGS 2026-11-13i: the terrain models' origin sets, as
    # ``pipeline/build.pack_stage`` carries them
    from auto_patch_v2.airport import terrain_model as _terrain_model
    airport = _dc.replace(airport, terrain_models=tuple(
        (o.id, o.path, o.terrain_model, o.agl_m) for o in pack_objects
        if getattr(o, "terrain_model", None) is not None))
    print(_terrain_model.log_line(icao, (r[2] for r in airport.terrain_models)))
    from auto_patch_v2.airport import bridged_ground as _bridged_ground
    print(_bridged_ground.log_line(icao, (r[2] for r in airport.terrain_models)))
    from auto_patch_v2.airport import ground_shell as _ground_shell
    print(_ground_shell.log_line(icao, (r[2] for r in airport.terrain_models)))
    # #2156 / #2363: the decks over water, as ``pipeline/build.pack_stage``
    from auto_patch_v2.airport import water_deck as _water_deck
    airport, _wd = _water_deck.attach_water_decks(airport, ocache, law)
    for _ln in _water_deck.log_lines(icao, airport.water_decks, _wd):
        print(_ln)
    # RULINGS 2026-11-03 (answer 4, #1738): the companion terrain mesh, read
    # as the build's ``pipeline/build.pack_stage`` reads it
    from auto_patch_v2.airport import terrain_mesh_witness as _tmw
    airport = _dc.replace(airport, terrain_mesh=_tmw.read(airport, law, inputs.mod_cache_root))
    print(f"[{icao}] " + _tmw.log_line(icao, airport.terrain_mesh))
    print(f"[{icao}] clusters {len(airport.clusters)} "
          f"({time.perf_counter() - _cl_t:.0f} s)")
    print(f"[{icao}] pack partition {time.perf_counter() - t:.0f} s  "
          f"bodies {_groups.counts['bodies']}  groups {_groups.counts['groups']}  "
          f"relief {_groups.counts['relief_bodies']}  "
          f"infeasible {_groups.counts['infeasible']}")
    _rules = load_rules()
    if rule:
        _rules = _rules_override(_rules, rule)
        print(f"[{icao}] CAPTURE ARM [rules] {rule}")
    # CLASSIFY → PLANAR → FLAT SITE → ROAD PROFILE → SHAPE STAGE, each
    # through the v2 stage cache as ``pipeline/build`` hands it (issue
    # #844, ``tools/replay_stage_cache.py``): ``--stage-cache`` serves and
    # writes the records, ``--replay-cache`` serves them read-only, neither
    # runs every stage exactly as before.  The flat site reads the
    # airport's OWN classified surfaces as LAND (§37 (11) (4), RULINGS
    # 2026-09-15f item 2; ``pipeline/build._classified_land``) — without it
    # a replay solves a DIFFERENT problem from the build (VMMC: pav5 1.95 m
    # against the build's 5.09, within_shape 327 against 2).
    if str(ROOT / "tools") not in sys.path:
        sys.path.insert(0, str(ROOT / "tools"))
    from replay_stage_cache import front_half as _front_half
    _fh = _front_half(icao, airport, law, inputs, ocache=ocache, pack_objects=pack_objects,
                      pack_report=pack_report, rules=_rules, mode=stage_cache,
                      why_miss=why_miss)
    airport, cl, pm, stage = _fh["airport"], _fh["cl"], _fh["pm"], _fh["stage"]
    from auto_patch_v2.pipeline import capture_state as _cstate
    _state = _cstate.collect(pm.registries)
    cap = {"icao": icao, "airport": airport, "cl": cl, "pm": pm, "stage": stage,
           "inputs": inputs, "placement": dict(placement or {}),
           "pad_airside": dict(pm.registries.pad_airside),
           _cstate.CAPTURE_STATE_KEY: _state,
           # issue #156: the DECLARED overlay this capture read
           CAPTURE_OVERLAY_KEY: _overlay}
    if out is None:                 # ``--replay-cache``: the replay reads it in memory
        print(f"[{icao}] front half served in {time.perf_counter() - t:.0f} s "
              f"(vertices {len(pm.vertices)}, faces {len(pm.faces)})")
        return cap
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        # THE CAPTURE STATE, AT THIS STAGE BOUNDARY (issues #208, #224;
        # ``pipeline/capture_state.py`` carries the record, the consumer
        # census and the refusal text).  Four of the build's planar-stage
        # products are MODULE GLOBALS rather than values handed from stage
        # to stage — ``HELD``, ``PLATEAUS``, ``PLATFORMS``, ``TERRACES`` —
        # and the constraint generators read them.  Collected HERE, after
        # the shape stage and BEFORE any generator has run, so the record
        # is the build's own state entering ``shape_constraints``.
        # §16g (10) (12) (2) (RULINGS 2026-09-16b) generalised: the
        # ARRANGEMENT's own reading of what its pad stage did to the
        # airside vertex set (``PAD_AIRSIDE``) was the FIRST registry to
        # travel this way, and is now one field of the record — the legacy
        # ``pad_airside`` key stays written so a reader of an older
        # spelling keeps working.
        pickle.dump(cap, fh)
    # beside the pickle, for ``tools/harness/frames.py register`` (which
    # reads it without unpickling engine objects)
    _data_overlay().write_sidecar(out, _overlay)
    print(_cstate.line(icao, tuple(_state["fields"]), _state, pm.registries))
    print(f"[{icao}] captured -> {out} in {time.perf_counter() - t:.0f} s "
          f"(vertices {len(pm.vertices)}, faces {len(pm.faces)})")
    return cap


def network_crosscheck(pm, law, airport) -> dict:
    """THE PREDICATE AGAINST ``routes.reach`` (spec §10 deviation): the
    taxi-family faces carrying a centreline edge whose endpoints the
    threshold pins reach along the route graph, against
    ``planar.shapes.network_faces`` (the breakline graph from the runway
    roots); prints and returns the two counts and the symmetric difference."""
    # 10-02v (6) / #139: the ROUTE METRIC, not ``reach_band_values`` — this
    # predicate asks which vertices the pins REACH on the FULL graph, and the
    # band no longer answers that: a runway-family vertex now carries the
    # band its own family's routes imply, so a runway edge a taxi route
    # reaches reads by its own reach and the count would drift with the law
    from auto_patch_v2.constraints.routes import reach as route_reach
    from auto_patch_v2.constraints.routes import routes as route_graph
    from auto_patch_v2.constraints.runway_profile import threshold_pins
    from auto_patch_v2.planar.shapes import STATION_KIND, network_faces
    net, _N = network_faces(pm, law)
    rw = set(law.tables.precedence.runway_family.members)
    taxi = set(law.tables.precedence.taxi_family.members)
    planar_net = {f for f in net if pm.faces[f].role in taxi}
    reach = route_reach(route_graph(pm, law, airport), threshold_pins(pm, law, airport))
    by_reach: set[int] = set()
    for b in pm.breaklines.values():
        if b.kind != STATION_KIND:
            continue
        for eid in b.edges:
            e = pm.edges[eid]
            if e.a in reach and e.b in reach:
                by_reach.update(f for f in (e.left_face, e.right_face)
                                if f is not None and pm.faces[f].role in taxi)
    only_planar = sorted(planar_net - by_reach)
    only_reach = sorted(by_reach - planar_net)
    print(f"[{pm.icao}] network cross-check: planar predicate {len(planar_net)} taxi-family faces, "
          f"routes.reach {len(by_reach)} (reach vertices {len(reach)}); only planar {len(only_planar)} "
          f"{[(f, pm.faces[f].role, pm.faces[f].ref) for f in only_planar[:8]]}; only reach {len(only_reach)} "
          f"{[(f, pm.faces[f].role, pm.faces[f].ref) for f in only_reach[:8]]}; runway faces {len(net) - len(planar_net)}")
    return {"planar": len(planar_net), "reach": len(by_reach), "only_planar": only_planar, "only_reach": only_reach}


def runway_read(pm, law, airport, z) -> list[dict]:
    """Per runway with two thresholds: bow, ridge min, z − DEM over the ridge."""
    from auto_patch_v2.constraints.precedence import view
    from auto_patch_v2.constraints.runway_profile import ridge_chains
    chains = ridge_chains(view(pm, law))
    out = []
    for rw in airport.runways:
        e0, e1 = rw.ends
        if e0.threshold_elev_m is None or e1.threshold_elev_m is None:
            continue
        chs = chains.get(rw.id) or []
        vs = [v for ch in chs for v in ch]
        if not vs:
            continue
        L = math.dist(e0.xy, e1.xy)
        ux, uy = (e1.xy[0] - e0.xy[0]) / L, (e1.xy[1] - e0.xy[1]) / L
        rows = []
        for v in vs:
            x, y = pm.vertices[v].xy
            s = (x - e0.xy[0]) * ux + (y - e0.xy[1]) * uy
            line = e0.threshold_elev_m + (e1.threshold_elev_m - e0.threshold_elev_m) * s / L
            rows.append((s, float(z[v]), line, pm.vertices[v].dem_z, v))
        bow = min(rows, key=lambda r: r[1] - r[2])
        zmin = min(rows, key=lambda r: r[1])
        off = [r[1] - r[3] for r in rows if r[3] is not None]
        out.append({"runway": rw.id, "bow_m": round(bow[1] - bow[2], 2), "bow_station_m": round(bow[0]),
                    "ridge_min_z": round(zmin[1], 2), "ridge_min_station_m": round(zmin[0]),
                    "z_dem_mean": round(sum(off) / len(off), 2) if off else None,
                    "z_dem_min": round(min(off), 2) if off else None,
                    "z_dem_max": round(max(off), 2) if off else None, "stations": len(rows)})
    return out


def _site_read(pm, airport, z, sites, near_m: float = 12.0) -> list[dict]:
    """Per lat/lon site: the map vertices within ``near_m`` — z, DEM, z − DEM
    and the roles touching them (the owner's site figures, RULINGS 2026-09-08g-2)."""
    to_xy, _ = airport.frame.transformers()
    pm_step_horizon = 1.0        # a STEP is a |dz| across an edge shorter than twice the readers' contact horizon
    out = []
    for lat, lon in sites:
        x, y = to_xy(lon, lat)
        hits = []
        for vid, v in pm.vertices.items():
            d = math.hypot(v.xy[0] - x, v.xy[1] - y)
            if d <= near_m and v.dem_z is not None:
                roles = sorted({pm.faces[f].role for f in v.incident_faces})
                hits.append({"v": vid, "dist_m": round(d, 1), "z": round(float(z[vid]), 2),
                             "dem": round(v.dem_z, 2), "z_dem": round(float(z[vid]) - v.dem_z, 2),
                             "roles": roles, "shape": pm.shape_of_vertex.get(vid, -1),
                             "faces": sorted(v.incident_faces)})
        hits.sort(key=lambda h: h["dist_m"])
        near_ids = {h["v"] for h in hits}
        step = 0.0
        for e in pm.edges.values():
            if e.a in near_ids and e.b in near_ids:
                d = math.dist(pm.vertices[e.a].xy, pm.vertices[e.b].xy)
                dz = abs(float(z[e.a]) - float(z[e.b]))
                if d < 2.0 * pm_step_horizon and dz > step:
                    step = dz
        off = [h["z_dem"] for h in hits]
        out.append({"lat": lat, "lon": lon, "vertices": len(hits),
                    "z_dem_mean": round(sum(off) / len(off), 2) if off else None,
                    "z_dem_min": round(min(off), 2) if off else None,
                    "z_dem_max": round(max(off), 2) if off else None,
                    "roles": sorted({r for h in hits for r in h["roles"]}),
                    "shapes": sorted({h["shape"] for h in hits}),
                    "max_step_m": round(step, 2),
                    "nearest": hits[:3],
                    # every ROAD vertex in the horizon (#2271: a road's
                    # depth under its DEM is the site figure)
                    "road_vertices": [h for h in hits
                                      if any("road" in r for r in h["roles"])]})
    return out


def _worst_vertex_at(pm, airport, z, at: tuple, radius_m: float):
    """The vertex within ``radius_m`` of ``at`` whose |z - DEM| is largest
    — the vertex an owner coordinate MEANS (lane ``v2roadcap2``).  One
    resolution, shared by ``--why-at``; the frame is the airport's own
    transformer, never a proximity join on lat/lon degrees."""
    to_xy, _ = airport.frame.transformers()
    x0, y0 = to_xy(at[1], at[0])
    best = None
    for v, vert in pm.vertices.items():
        x, y = vert.xy
        if (x - x0) ** 2 + (y - y0) ** 2 > radius_m * radius_m:
            continue
        d = vert.dem_z
        if d is None:
            continue
        off = abs(float(z[v]) - float(d))
        if best is None or off > best[0]:
            best = (off, v)
    return None if best is None else best[1]


def why_hard(icao, pm, law, cs, z, limit: int = 40, out=print,
             stage: int | None = None) -> dict:
    """EVERY VIOLATED HARD ROW OF A SOLVED SURFACE (spec §32 (4) instrument;
    promoted from scout ``v2unsettled2``'s ``hardrows.py`` on its second use).

    ``HARD SET NOT SETTLED`` names ONE row — its ruling, truncated.  That is
    not enough to attribute: 12u spent a scout re-deriving the population by
    hand, and 13ac needed the row's VERTICES and their lat/lon to see that
    main's worst row was a pair the zone projection had clamped
    independently.  This prints the whole violated set: generator, ruling,
    demanded vs allowed metres, and per vertex the id, coefficient, solved z,
    DEM, lat/lon and the roles touching it.

    It re-assembles the design problem from ``(pm, cs, law)`` — the same
    ``solve.design.assemble`` the solve runs — and applies design.py's own
    row scaling (``2 / Σ|c|``, so every violation reads in METRES of surface,
    the units ``hard_tol_m`` is stated in).  Read-only: no solve, no write.

    ``stage=1`` reads §20b STAGE 1's OWN ASSEMBLY instead of the full
    problem (``solve.design.stage_split``'s drop + fixed): the AIRSIDE hard
    set, in the same rows and the same metre scaling stage 1 enforced them
    under.  The full read cannot answer this — the airside rows are a
    subset of 325k whose scaling and population the stage's own drop
    changes — and "the airside solve does not settle" (RULINGS 13y (B) /
    13ab / 14as) is a claim about exactly that set (lane ``v2settle``).
    """
    from auto_patch_v2.law.tables import design as design_law
    from auto_patch_v2.solve.design import assemble, stage_split
    from auto_patch_v2.solve.design_report import DesignReport, hard_exceeds
    if stage == 1:
        drop, fixed = stage_split(pm, cs, law)
        base = assemble(pm, cs, law, DesignReport(), drop=drop, fixed=fixed)
    elif stage is not None:
        raise SystemExit(f"--why-hard-stage {stage}: only stage 1 is readable "
                         "off a shipped surface (stage 2 IS the full problem "
                         "with airside substituted, which the full read gives)")
    else:
        base = assemble(pm, cs, law, DesignReport())
    tol = float(design_law(law).hard_tol_m)
    rows = []
    for k in sorted(base.hard):
        terms, bound, row = base.one[k]
        s = sum(abs(c) for _v, c in terms)
        sc = 2.0 / s if s > 0 else 1.0
        val = sum(c * float(z[v]) for v, c in terms)
        v = (val - float(bound)) * sc
        # ONE settle derivation with the report (``design_report.hard_exceeds``):
        # the runway projection lands its own rows AT the bar, and a strict
        # ``>`` on a 2e-14 m solver residual reported 6 HELD runway rows as
        # violations (lane ``v2settle``).
        if hard_exceeds(v, tol):
            rows.append((v, k, terms, float(bound), val, row))
    rows.sort(key=lambda r: -r[0])
    by_gen: dict[str, int] = {}
    for v, _k, _t, _b, _val, row in rows:
        by_gen[row.source.generator] = by_gen.get(row.source.generator, 0) + 1
    tag = "why-hard" if stage is None else f"why-hard stage {stage}"
    out(f"[{icao}] {tag}: {len(rows)} / {len(base.hard)} hard rows violated over "
        f"hard_tol_m {tol} m"
        + (f"; worst {rows[0][0]:.6f} m" if rows else " — HARD SET SETTLED"))
    if by_gen:
        out("    by generator: " + ", ".join(f"{k} {n}" for k, n in
                                             sorted(by_gen.items(), key=lambda kv: -kv[1])))
    recs = []
    for v, k, terms, bound, val, row in rows[:limit]:
        out(f"--- row {k}  violation {v:.4f} m  gen={row.source.generator}")
        out(f"    ruling: {row.source.ruling[:160]}")
        if getattr(row.source, "inputs", None):
            out(f"    inputs: {', '.join(map(str, row.source.inputs))[:240]}")
        out(f"    demanded {val:.4f} vs allowed {bound:.4f} (raw {val - bound:+.4f})")
        vs = []
        for vid, c in terms:
            key = pm.vertices[vid].key
            roles = sorted({pm.faces[f].role for f in pm.vertices[vid].incident_faces})
            out(f"      v{vid} c={c:+.6f} z={float(z[vid]):.4f} dem={pm.vertices[vid].dem_z} "
                f"ll={key[0]},{key[1]} roles={roles}")
            vs.append({"v": vid, "c": c, "z": round(float(z[vid]), 4),
                       "dem": pm.vertices[vid].dem_z, "lat": key[0], "lon": key[1],
                       "roles": roles})
        recs.append({"row": k, "violation_m": round(v, 6),
                     "generator": row.source.generator, "ruling": row.source.ruling,
                     "inputs": [str(i) for i in getattr(row.source, "inputs", ())],
                     "demanded": round(val, 6), "allowed": round(bound, 6),
                     "vertices": vs})
    return {"icao": icao, "stage": stage,
            "hard_rows": len(base.hard), "violated": len(rows),
            "hard_tol_m": tol, "settled": not rows,
            "worst_m": round(rows[0][0], 6) if rows else 0.0,
            "by_generator": by_gen, "rows": recs}


def _ridge_stations(pm, rw, chains, z):
    """``(above_chord_m, vertex, station_m)`` for every crown-ridge vertex of
    runway ``rw``: the station along the threshold-to-threshold axis and
    ``z`` above the straight threshold chord at that station."""
    e0, e1 = rw.ends
    if e0.threshold_elev_m is None or e1.threshold_elev_m is None:
        return                       # no chord to read it against (issue #941)
    L = math.dist(e0.xy, e1.xy)
    ux, uy = (e1.xy[0] - e0.xy[0]) / L, (e1.xy[1] - e0.xy[1]) / L
    for ch in chains.get(rw.id) or []:
        for v in ch:
            x, y = pm.vertices[v].xy
            s = (x - e0.xy[0]) * ux + (y - e0.xy[1]) * uy
            line = e0.threshold_elev_m + (e1.threshold_elev_m - e0.threshold_elev_m) * s / L
            yield z[v] - line, v, s


def _why_hump(icao, pm, law, airport, cs, z, runway: str, s0: float, s1: float,
              out=print, relax: list[str] | None = None, vertex: int | None = None,
              fixed: dict | None = None) -> dict:
    """``why`` for the highest crown-ridge vertex of ``runway`` in stations
    ``[s0, s1]`` (z − threshold chord): the binding rows by family on the
    vertex (v2_why_solve.bindings — a duals solve of the SAME LP) and the chain
    trace to its hard terminal.  No relax arms (each is a full re-solve)."""
    import numpy as np
    from auto_patch_v2.constraints.precedence import view
    from auto_patch_v2.constraints.runway_profile import ridge_chains
    from auto_patch_v2.model.constraints import Diff, Linear
    from v2_why_solve import Prepared, bindings, chain_trace, solve_with_pressure, _vname, _row_desc
    hump: list[int] = []
    best = None
    chains = ridge_chains(view(pm, law))
    if vertex is not None:
        # a NAMED vertex (--why-vertex / --why-at) carries no runway: its
        # station and chord are read on the runway whose ridge holds it,
        # and a vertex on no ridge has neither (issue #738: both were NaN)
        hump = [vertex]
        hit = next(((rw, st) for rw in airport.runways
                    for st in _ridge_stations(pm, rw, chains, z) if st[1] == vertex),
                   None)
        runway, best = (hit[0].id, hit[1]) if hit else ("", (None, vertex, None))
    else:
        rw = next(r for r in airport.runways if r.id == runway)
        for above, v, s in _ridge_stations(pm, rw, chains, z):
            if not (s0 <= s <= s1):
                continue
            hump.append(v)
            if best is None or above > best[0]:
                best = (above, v, s)
    if best is None:
        out(f"[{icao}] why-hump: no ridge vertex of {runway} in s {s0}..{s1}")
        return {}
    above, v, s = best
    where = (f"ridge vertex v{v} at s={s:.0f}  z {z[v]:.2f}  chord+{above:.2f}" if runway
             else f"vertex v{v} (on no runway ridge: no station, no chord)  z {z[v]:.2f}")
    out(f"[{icao}] why {runway or 'vertex'}: {where}  "
        f"DEM {pm.vertices[v].dem_z:.2f} (z-DEM {z[v] - pm.vertices[v].dem_z:+.2f}); pressure solve ...")
    t = time.perf_counter()
    sol2, drep, press = solve_with_pressure(pm, cs, law, fixed)
    zz = np.asarray(sol2.z, float)
    out(f"    pressure solve {time.perf_counter() - t:.0f} s status {sol2.status.value}; "
        f"|z_pressure - z| max {float(np.max(np.abs(zz - np.asarray(z)))):.3f} m"
        + (f"; LAST STAGE, {len(fixed)} constants" if fixed else ""))
    prep = Prepared(icao, airport, law, pm, cs, {}, drep, zz, {}, press, fixed)
    bl = bindings(prep, [v])[v]
    fam: dict[str, dict] = {}
    for b in bl:
        rec = fam.setdefault(b.family, {"rows": 0, "sum_abs_dual": 0.0, "example": _row_desc(prep, b)})
        rec["rows"] += 1
        rec["sum_abs_dual"] += abs(b.dual or 0.0)
    out(f"    binding rows on v{v} by family (rows, sum|dual|, example):")
    for k, r in sorted(fam.items(), key=lambda kv: -kv[1]["sum_abs_dual"]):
        out(f"      {k:20s} {r['rows']:4d}  {r['sum_abs_dual']:10.2f}  {r['example']}")
    if not fam:
        out("      (none: no row binds the vertex — the objective holds it)")
    # every binding row, strongest first (a family's example names ONE
    # row; two rows of one family pulling opposite ways read as one)
    for b in sorted(bl, key=lambda b: -abs(b.dual or 0.0))[:8]:
        out(f"        dual {b.dual or 0.0:+10.2f}  {_row_desc(prep, b)}")
    tr = chain_trace(prep, [v])
    trace = None
    if tr is not None:
        fams: dict[str, float] = {}
        for st in tr.steps:
            fams[st.family] = fams.get(st.family, 0.0) + st.dz
        out(f"    chain trace: terminal {_vname(prep, tr.terminal)} z {zz[tr.terminal]:.2f} "
            f"[{tr.terminal_kind}: {tr.terminal_note}]; {len(tr.steps)} hops; sum dz {tr.sum_dz:+.2f} m")
        out("    by family along the chain (sum dz): " + ", ".join(
            f"{k} {d:+.2f}" for k, d in sorted(fams.items(), key=lambda kv: -abs(kv[1]))))
        for i, st in enumerate(tr.steps[:12]):
            r = st.row
            extra = (f"cap {r.cap:.2%} x {r.d:.1f} m" if isinstance(r, Diff) else
                     f"{type(r).__name__} {r.source.ruling[:40]}")
            out(f"      {i + 1:3d}. {_vname(prep, st.v)} z {zz[st.v]:.2f} -> {_vname(prep, st.u)} "
                f"z {zz[st.u]:.2f} dz {st.dz:+.2f} {st.family} {extra}")
        trace = {"terminal": tr.terminal, "terminal_kind": tr.terminal_kind, "terminal_note": tr.terminal_note,
                 "hops": len(tr.steps), "sum_dz": round(tr.sum_dz, 2),
                 "by_family": {k: round(d, 2) for k, d in fams.items()}}
    else:
        out("    chain trace: no terminal reached — the objective holds it")
    arms = {}
    if relax:
        from v2_why_solve import relax_family
        out(f"    relax-one-family arms over {len(hump)} ridge vertices (full re-solve each; dz = z_arm - z):")
        for fam_name in relax:
            t = time.perf_counter()
            rr = relax_family(prep, fam_name, hump)
            arms[fam_name] = {"rows_dropped": rr.rows_dropped, "status": rr.status, "dz_median": round(rr.dz_median, 3),
                         "dz_min": round(rr.dz_min, 3), "dz_max": round(rr.dz_max, 3)}
            out(f"      {fam_name:22s} -{rr.rows_dropped:6d} rows  {rr.status:8s}  dz median {rr.dz_median:+.3f}  "
                f"min {rr.dz_min:+.3f}  max {rr.dz_max:+.3f}  ({time.perf_counter() - t:.0f} s)")
    return {"vertex": v, "relax_arms": arms, "hump_vertices": len(hump),
            "runway": runway or None,
            "station_m": None if s is None else round(s), "z": round(float(z[v]), 2),
            "above_chord_m": None if above is None else round(float(above), 2),
            "z_dem": round(float(z[v] - pm.vertices[v].dem_z), 2),
            "families": {k: {"rows": r["rows"], "sum_abs_dual": round(r["sum_abs_dual"], 2), "example": r["example"]}
                         for k, r in fam.items()}, "trace": trace}


def _generated(pm, law, airport, sol, tops) -> dict:
    """The build's ``generated`` provenance (``pipeline/generated_publication``);
    ``{}`` on a tree that predates it."""
    try:
        from auto_patch_v2.pipeline.generated_publication import generated_records
    except ImportError:
        return {}
    return generated_records(pm, law, airport, sol.z, (), tops)


def emit_patch(icao, pm, law, airport, cs, sol, emit_dir: Path, strips=None,
               strip_rep=None, late_cut: dict | None = None,
               late_stage: dict | None = None, cells=(),
               hard_conflict=(), runway_flex=(), agp_report=None, objects=None,
               rebake_plan: bool = False, car_lot_terraces=None,
               generated_tops=None, group_seats=None) -> dict:
    """THE BUILD'S EMIT HALF on a replay arm (``pipeline/build.py:780-795``):
    the graded surface, the terrain-edge
    ways and the patch — so a same-frame divergence
    (``tools/patch_proximity_diff.py``, ``tools/osm_site.py``) can be read
    off a replay instead of a 6-minute build.  No rebake plan, no tile
    pieces; with the pack's ``objects``, the plan's AUTHORED SEATS as the
    build's rebake inputs publish them (``pipeline/rebake_inputs``, the
    ``authored_seats`` a portal's led frame shows in, ``led_by``) beside the
    patch as ``<ICAO>.authored_seats.json`` (#1689).

    The patch-boundary bank pass that once ran here is deleted (owner
    RULINGS 2026-10-04c (3)).

    ``rebake_plan`` (``--rebake-plan``, #2120 R2): ALSO the object stage's
    plan, ``o4_v2_rebake_<ICAO>.json``, built by ``rebake_plan.plan`` from
    these same rebake inputs over the capture's LOAD partition (the build's
    call, ``rebake_screen.build_plan``'s inputs) -- for
    ``tools/v2_rebake_replay.py plan`` over a built mesh, so an object seat
    is replayed before a tile build."""
    from auto_patch_v2.emit.graded import graded_surface
    from auto_patch_v2.emit.osm_adapter import write_patch
    from auto_patch_v2.emit.terrain_edge import with_terrain_edges
    from auto_patch_v2.pipeline.publication import face_tags, publication
    t = time.perf_counter()
    # #2090 A5: the AGP groups' published datum, as the build's graded
    # surface carries it (``pipeline/emit_stage``), so ``v2_rebake_replay``
    # reads it off a replay arm
    from auto_patch_v2.constraints.agp_level import published_groups
    surf = graded_surface(pm, law, sol, airport.frame.origin, airport.frame.crs,
                          {"law_ruleset": law.ruleset_key, "pack": airport.pack.name,
                           "agp_groups": published_groups(
                               getattr(pm, "agp_groups", ()) or (), agp_report),
                           # spec 2123 / RULINGS 2026-11-19s: the generated decks
                           # as the build publishes them (``pipeline/emit_stage``)
                           "generated": _generated(pm, law, airport, sol, generated_tops)})
    surf_out = with_terrain_edges(surf, pm, law)
    # §39 (1) THE SHORE WELD + §39 (iii) THE SUB-SPACING MERGE — the build's
    # last two passes before ``write_patch`` (``pipeline/build.py``).  They
    # were MISSING here until lane ``sweep1005attr`` (2026-10-02): a replay
    # arm emitted every sub-spacing vertex the build merges (SPJC 108 extra
    # vertices, 13 on plateau rings; KCLT 307 + 2,381 row-side values off
    # the build), so an ``--emit`` arm never reproduced its own build.
    from auto_patch_v2.emit.osm_adapter import (WeldReport, merge_sub_spacing,
                                                shore_edges_of, weld_to_shore)
    wrep = WeldReport()
    shore = shore_edges_of(airport.dem, surf_out)
    surf_out = weld_to_shore(surf_out, law, shore, wrep)
    surf_out = merge_sub_spacing(surf_out, law, wrep)
    print("    " + wrep.line(icao))
    from auto_patch_v2.emit.wall_weld import wall_welded
    walled = wall_welded(surf_out, pm, airport, law, lambda ln: print("    " + ln))
    surf_out = walled.surface
    # issue #1275: the emitted rings the mesh would drop, as the build reads them
    from auto_patch_v2.emit.ring_fold import ring_folds
    _folds = ring_folds(surf_out)
    print(f"    [{icao}] emitted rings NOT simple: {len(_folds)}"
          + "".join(f"; {r['way_a']}" for r in _folds[:10]))
    pub = publication(pm, law, airport, sol.z, cs, strips=strips,
                      strip_rep=strip_rep, hard_conflict=hard_conflict,
                      runway_flex=runway_flex)
    # spec §56 (3): the lines the build would WARN the user with
    from auto_patch_v2.constraints.pad_warning import warnings_of
    for _w in warnings_of(pub.get("platforms")):
        print(f"[{icao}] WARNED: {_w}")
    from auto_patch_v2.geom.water_level import shore_edge_records
    pub["shore_edges"] = shore_edge_records(airport.dem, shore)
    from auto_patch_v2.pipeline.publication import gap_pieces
    _gap_records = gap_pieces(late_cut, cells)
    if late_cut is not None or _gap_records:
        pub["gap_pieces"] = _gap_records
    if late_stage is not None:
        from auto_patch_v2.pipeline.publication import late_stage as _late_stage
        pub["late_stage"] = _late_stage(late_stage)
    if car_lot_terraces is not None:
        # #2114 round 2 P3: as ``pipeline/emit_stage`` publishes it
        from auto_patch_v2.pipeline.publication import car_lot_terraces as _terraces
        pub["car_lot_terraces"] = _terraces(car_lot_terraces, airport.frame.transformers()[1])
    from auto_patch_v2.pipeline.publication import pad_touch as _pad_touch
    _touch = _pad_touch(cells, law, pm)
    if _touch:
        pub["pad_touch"] = _touch
    # OWNER RULINGS 2026-10-02ag (2) (#100): the vertices the strip tie is
    # withdrawn under (road cap governs) — the census reads the same set
    from auto_patch_v2.law.tables import airside_stage_roles as _asr
    rc_vs = pm.road_cap_vertices(_asr(law))
    if rc_vs:
        _to_ll_rc = airport.frame.transformers()[1]
        pub["road_cap_governs"] = [list(_to_ll_rc(*pm.vertices[v].xy))
                                   for v in sorted(rc_vs)]
    # OWNER RULINGS 2026-10-15j: the end-area lip the end laws yield on
    from auto_patch_v2.pipeline.publication import end_profile_yields as _epy
    _lip = _epy(pm, law, airport)
    if _lip:
        pub["end_profile_yields"] = _lip
    wedges = getattr(pm, "natural_shore_wedges", ()) or ()
    if wedges:
        _to_ll = airport.frame.transformers()[1]
        pub["natural_shore"] = [[list(_to_ll(x, y)) for x, y in ring]
                                for ring in wedges]
    header = {"o4_apt_dat": airport.pack.apt_dat_path, "o4_pack": airport.pack.name,
              "o4_replay": "v2_solve_replay"}
    paths = write_patch(surf_out, law, emit_dir, walled.published(pub), header,
                        face_tags(pm, law, airport))
    print(f"    emitted {paths.patch} ({paths.ways} ways, {paths.nodes} nodes) in "
          f"{time.perf_counter() - t:.1f} s")
    if objects:
        from auto_patch_v2.pipeline.rebake_inputs import _rebake_inputs
        got = _rebake_inputs(pm, law, surf, airport, objects, agp_report=agp_report,
                             group_seats=group_seats)
        _under_seat_line(icao, law, surf, airport, objects, got)
        (emit_dir / f"{icao}.authored_seats.json").write_text(json.dumps(
            sorted(got.get("authored_seats", ()), key=lambda r: str(r.get("id"))),
            indent=0, default=str), encoding="utf-8")
        # #2099 G4: the PLATE seats (a mouth's and its wings', ``tunnel_objects``):
        # plate y, kind and anchor zero per id -- a wing's seat is read here
        (emit_dir / f"{icao}.plate_seats.json").write_text(json.dumps(
            {k: {"y": v[0], "stations": len(v[1]), "rest": list(v[2:])}
             for k, v in sorted((got.get("tunnel_objects") or {}).items())},
            indent=0, default=str), encoding="utf-8")
        if rebake_plan:
            from auto_patch_v2.airport import frame_entry as _fe
            from auto_patch_v2.airport.obj8 import ResourceCache as _RCache
            from auto_patch_v2.airport.rebake_plan import plan as _rplan
            from auto_patch_v2.model.rebake import PLAN_FILENAME
            _c = _RCache(law.tables.structures.basin.min_solid_thickness_m, _fe.quantum(law))
            _p = _rplan(airport, objects, _c, law, got["deck_datum"], exclude=got["exclude"],
                        below_grade=got["below_grade"], tunnel_objects=got["tunnel_objects"],
                        partition=getattr(airport, "partition", None),
                        authored_seats=got.get("authored_seats", ()),
                        free_decks=got.get("free_decks"),
                        perimeters=got.get("perimeters", ()),
                        group_seats=got.get("group_seats", ()))
            _out = emit_dir / PLAN_FILENAME.format(icao=icao)
            _out.write_text(_p.to_json(), encoding="utf-8")
            print(f"    rebake plan -> {_out}")
    return {"patch": str(paths.patch), "surface": surf_out}


def _under_seat_line(icao, law, surf, airport, objects, got) -> None:
    """RULINGS 2026-11-25m (4): the units ``airport/underside_seat`` wrote
    whole (and the ones S3 admitted but it refused), one line each."""
    from auto_patch_v2.airport import underside_seat as _us
    from auto_patch_v2.airport.open_frame_seat import TOUCH_M
    from auto_patch_v2.airport.placement_read import pads_rims_from_graded_doc
    if not getattr(airport, "undersides", None):
        return
    mine = {str(r["id"]) for r in got.get("authored_seats", ()) if r.get("seat") == _us.SEAT}
    taken = (set(got.get("exclude", ())) | {str(r.get("id")) for r in got.get(
        "authored_seats", ())} | set(got.get("tunnel_objects") or ())) - mine
    _r, rep = _us.seat_records(airport, pads_rims_from_graded_doc(surf.to_dict())[0],
                               objects, taken, TOUCH_M, float(
                                   law.tables.structures.building_pad.low_level_min_step_m))
    print(_us.log_line(icao, rep))
    for r in rep:
        print(f"    {r['verdict']:<10} {str(r['unit'])[:40]:<40} {r['row']} rows {r['rows']} "
              f"pad {r['pad']} D {r['D']} t {r['t']} base {r['base']} -> "
              + (f"z0 {r['z0']} riders {r['riders']}" if 'z0' in r and 'refused' not in r
                 else f"refused: {r.get('refused')}"))


def reclassify(pkl: Path, rule: dict[str, object],
               json_out: Path | None, top: int = 12,
               roles_out: Path | None = None, roles_against: Path | None = None,
               protect: "tuple[str, ...] | list[str]" = (),
               flip_role: str = "apron") -> int:
    """THE §40 SHOULDER-BAND READING, DRY, OFF A REGISTERED CAPTURE
    (lane ``v2shoulderband`` r2; promoted on its second use per RULINGS
    ``7e90032`` — r1 hand-rolled it in a scratchpad for the HECA control
    and r2 needs it at five airports).

    A CLASSIFY law key cannot be armed at replay (the capture HOLDS the
    classification, which is why ``--rule`` is a CAPTURE arm), but the
    capture also carries the ``Airport`` the classifier ran on — so the
    CLASSIFY STAGE ALONE can be re-run over it on the CURRENT tree with
    the law key as the only variable, at seconds instead of a capture's
    minutes.  That is a DRY read and says so: it re-runs no planar build,
    no solve and no emit, so it prices no law and counts no defects
    (defect counts come from ``harness/census.py`` and nowhere else) and
    it cannot answer anything downstream of classify.  What it answers is
    exactly §40 (5)'s own table:

    * the ``runway_shoulder`` population — cells and m², each named;
    * what the band KEPT and what the remainder earned, by role;
    * the worst lateral offset of a runway-family cell vertex off its own
      runway's apt.dat axis, and how many stand beyond the strip half
      width (§40 (5) (1)'s own bar, "→ 0");
    * the classifier's own ``shoulder_band_*`` stats.

    The axis and the half width are the DERIVATION's own
    (``classify/roles.shoulder_band``), imported and never re-spelled.
    """
    from auto_patch_v2.classify import classify, load_rules
    from auto_patch_v2.classify.roles import shoulder_band
    from auto_patch_v2.law import Law
    from auto_patch_v2.law.reference_code import runway_status
    from auto_patch_v2.law.tables import zone2_half_width_m
    from shapely.geometry import Point, Polygon

    with pkl.open("rb") as fh:
        cap = pickle.load(fh)
    icao, airport = cap["icao"], cap["airport"]
    law = Law.for_airport(icao)
    rules = load_rules()
    if rule:
        rules = _rules_override(rules, rule)
    print(f"[{icao}] RECLASSIFY ARM [rules] {rule or '(shipped)'}  <- {pkl}")
    t0 = time.perf_counter()
    cl = classify(airport, law, rules)
    print(f"[{icao}] classify {time.perf_counter() - t0:.1f} s, "
          f"{len(cl.cells)} cells")
    # #2134 THE ROLE-FLIP CENSUS: dump this tree's cells, or read them
    # against a dump of the base tree (``tools/role_flips.py``)
    flips = None
    if roles_out or roles_against:
        if str(ROOT / "tools") not in sys.path:
            sys.path.insert(0, str(ROOT / "tools"))
        import role_flips
        _to_ll = airport.frame.transformers()[1]
        if roles_out:
            role_flips.dump(cl.cells, _to_ll, roles_out)
            print(f"[{icao}] roles -> {roles_out}")
        if roles_against:
            print(f"[{icao}] ROLE FLIPS against {roles_against}")
            flips = role_flips.report(roles_against, cl.cells, _to_ll,
                                      role=flip_role, protect=protect)

    rw_of = {rw.id: rw for rw in airport.runways}
    def _lat_off(ring, rw) -> float:
        (ax, ay), (bx, by) = rw.ends[0].xy, rw.ends[1].xy
        L = math.hypot(bx - ax, by - ay) or 1.0
        ux, uy = (bx - ax) / L, (by - ay) / L
        return max(abs(-(x - ax) * uy + (y - ay) * ux) for x, y in ring)

    sh = [c for c in cl.cells if c.kind == "runway_shoulder"]
    body = [c for c in cl.cells
            if c.role == "runway" and c.kind != "runway_shoulder"]
    rest = [c for c in cl.cells if c.evidence.get("shoulder_beyond_band")]
    def _area(c):
        return Polygon(c.ring, c.holes).area
    sh_m2 = sum(_area(c) for c in sh)
    res: dict = {
        "icao": icao, "capture": str(pkl), "rule": {k: str(v) for k, v in rule.items()},
        "cells": len(cl.cells),
        "runway_shoulder": {"cells": len(sh), "m2": sh_m2},
        "runway_body_m2": sum(_area(c) for c in body),
        "remainder": {"faces": len(rest), "m2": sum(_area(c) for c in rest)},
        "stats": {k: v for k, v in cl.stats.items() if k.startswith("shoulder_band")},
    }
    if flips is not None:
        res["role_flips"] = flips
    by_role: dict[str, list[float]] = {}
    for c in rest:
        by_role.setdefault(c.role, []).append(_area(c))
    res["remainder_by_role"] = {r: {"faces": len(v), "m2": sum(v)}
                                for r, v in sorted(by_role.items(),
                                                   key=lambda kv: -sum(kv[1]))}
    worst = 0.0
    beyond = 0
    cellrows = []
    for c in sh:
        rw = rw_of.get(c.ref)
        if rw is None:
            continue
        hw = zone2_half_width_m(law, "runway", c.code_number, c.code_letter,
                                runway_status(rw)) or 0.0
        off = _lat_off(c.ring, rw)
        worst = max(worst, off)
        band = shoulder_band(
            rw, law, end_cap=rules.corridor.runway_shoulder_band_end_cap)
        out_m2 = (Polygon(c.ring, c.holes).difference(band).area
                  if band is not None else 0.0)
        keep = band.buffer(0.05) if band is not None else None
        n_out = (sum(1 for x, y in c.ring if not keep.covers(Point(x, y)))
                 if keep is not None else 0)
        beyond += n_out
        cellrows.append({"ref": c.ref, "of": c.evidence.get("shoulder_of", ""),
                         "m2": _area(c), "lateral_max_m": off,
                         "strip_half_m": hw, "vertices_beyond_band": n_out,
                         "m2_outside_band": out_m2})
    cellrows.sort(key=lambda r: -r["m2"])
    res["worst_lateral_m"] = worst
    res["vertices_beyond_band"] = beyond
    res["cells_detail"] = cellrows

    print(f"[{icao}] runway_shoulder {len(sh)} cell(s) {sh_m2:,.0f} m2 "
          f"(runway BODY {res['runway_body_m2']:,.0f} m2)")
    print(f"[{icao}] remainder {len(rest)} face(s) "
          f"{res['remainder']['m2']:,.0f} m2 by role: "
          + ", ".join(f"{r} {v['faces']}/{v['m2']:,.0f}"
                      for r, v in res["remainder_by_role"].items()))
    print(f"[{icao}] worst lateral off its own axis {worst:,.1f} m; "
          f"shoulder vertices beyond the band {beyond}")
    print(f"[{icao}] stats {res['stats']}")
    for r in cellrows[:top]:
        print(f"    {r['ref']:<12} {r['m2']:>12,.0f} m2  lateral max "
              f"{r['lateral_max_m']:>8.1f} m  (strip half {r['strip_half_m']:.0f})")
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(res, indent=1, default=str))
        print(f"[{icao}] -> {json_out}")
    return 0


def bank_from(pkl: Path, emit_dir: Path | None,
              json_out: Path | None) -> int:
    """THE EMIT HALF ALONE, off a ``--solved-out`` pickle: the patch
    re-emitted without re-paying the 80 s solve (lane ``v2zonebank``).  The
    flag keeps its name; the bank pass it was written for is deleted (owner
    RULINGS 2026-10-04c (3))."""
    from auto_patch_v2.law import Law
    from auto_patch_v2.solve.api import Solution, Status
    with pkl.open("rb") as fh:
        sv = pickle.load(fh)
    icao, pm, airport, cs, z = (sv["icao"], sv["pm"], sv["airport"],
                                sv["cs"], sv["z"])
    # issues #208 / #224: the solved pickle's own module registries
    # (``HELD`` for ``hold_pass``, ``PLATFORMS`` / ``TERRACES`` for the
    # emit half) — REQUIRED here, because nothing in this path re-runs
    # the planar stage that fills them.
    install_capture_state(sv, icao, "bank-from", str(pkl),
                          "Re-run the arm that wrote it with the current tool "
                          "(--replay ... --solved-out PKL).", reg=pm.registries)
    law = Law.for_airport(icao)
    sol = Solution(tuple(float(v) for v in z), Status.OPTIMAL, None)
    res: dict = {}
    surf_out = None
    if emit_dir is not None:
        r = emit_patch(icao, pm, law, airport, cs, sol, emit_dir)
        surf_out = r.pop("surface")
        res.update(r)
    if json_out is not None:
        json_out.write_text(json.dumps(res, indent=1, default=str))
    return 0


def stability_probe(pkl: Path, site: tuple[float, float], drop_m: float,
                    arms: list[dict], json_out: Path | None,
                    tol_m: float = 0.02) -> int:
    """§20a/§20c THE STABILITY PROBE, off a ``--solved-out`` pickle.

    Is the design surface's optimum LOCALLY STABLE?  A perturbation
    confined to one apron vertex must not move the far field.  One extra
    ``Band`` ceiling ``drop_m`` under where the ARM's own base solve put
    that vertex, re-solved, and the moved set binned by distance from it.

    Promoted (tool discipline, RULINGS ``7e90032``) from lane
    ``v2settle`` r2's ``scratchpad/v2settle/probe3.py`` / ``probe4.py``,
    which measured RULINGS 2026-09-14bw's headline at HECA — 959 vertices
    moved by one 0.30 m row, 953 of them beyond 500 m, zero within 100 m —
    on its SECOND use, by lane ``v2qp`` measuring §20c's own bar.  Each
    ``arms`` entry is a ``[design]`` override dict, so the pair
    ``{"solver": "fixed_point"}`` / ``{"solver": "qp"}`` is one run.
    """
    import dataclasses as _dcl

    import numpy as np
    from auto_patch_v2.law import Law
    from auto_patch_v2.model.constraints import Band, Source
    from auto_patch_v2.solve.design import solve_design

    with pkl.open("rb") as fh:
        sv = pickle.load(fh)
    icao, pm, airport, cs = sv["icao"], sv["pm"], sv["airport"], sv["cs"]
    # issues #208 / #224: the solved pickle's own module registries
    # (``HELD`` for ``hold_pass``, ``PLATFORMS`` / ``TERRACES`` for the
    # emit half) — REQUIRED here, because nothing in this path re-runs
    # the planar stage that fills them.
    install_capture_state(sv, icao, "probe-site", str(pkl),
                          "Re-run the arm that wrote it with the current tool "
                          "(--replay ... --solved-out PKL).", reg=pm.registries)
    law0 = Law.for_airport(icao)
    to_xy, _from = airport.frame.transformers()
    sx, sy = to_xy(site[1], site[0])
    n = len(pm.vertices)
    xy = np.array([pm.vertices[i].xy for i in range(n)], float)
    vid = int(np.argmin(np.hypot(xy[:, 0] - sx, xy[:, 1] - sy)))
    dist = np.hypot(xy[:, 0] - xy[vid, 0], xy[:, 1] - xy[vid, 1])
    print(f"[{icao}] probe v{vid} at {pm.vertices[vid].key}, "
          f"{float(np.hypot(xy[vid,0]-sx, xy[vid,1]-sy)):.1f} m from the site; "
          f"ceiling {drop_m:g} m under its own base surface", flush=True)
    out: dict = {"icao": icao, "vertex": vid, "site": list(site),
                 "drop_m": drop_m, "arms": []}
    for over in arms:
        d0 = law0.tables.emit.design
        law = _dc.replace(law0, tables=_dc.replace(
            law0.tables, emit=_dc.replace(law0.tables.emit,
                                          design=_dc.replace(d0, **over))))
        t = time.perf_counter()
        sol0, rep0 = solve_design(pm, cs, law)
        w0 = time.perf_counter() - t
        z0 = np.asarray(sol0.z, float)
        src = Source("stability_probe", "§20a/§20c stability probe", ())
        cs2 = _dcl.replace(cs, bands=tuple(cs.bands)
                           + (Band(vid, None, float(z0[vid]) - drop_m, src),))
        t = time.perf_counter()
        sol1, rep1 = solve_design(pm, cs2, law)
        w1 = time.perf_counter() - t
        dz = np.abs(np.asarray(sol1.z, float) - z0)
        moved = dz > tol_m
        bins = {}
        for lo, hi in ((0, 40), (40, 100), (100, 250), (250, 500), (500, 10 ** 9)):
            bins[f"{lo}-{hi:g}"] = int((moved & (dist >= lo) & (dist < hi)).sum())
        far = moved & (dist >= 250.0)
        rec = {"arm": over, "moved": int(moved.sum()), "of": n,
               "max_m": round(float(dz.max()), 4), "bins": bins,
               "beyond_100m": int((moved & (dist >= 100)).sum()),
               "beyond_250m": int(far.sum()),
               "beyond_500m": int((moved & (dist >= 500)).sum()),
               "worst_beyond_250m": round(float(dz[far].max()) if far.any() else 0.0, 4),
               "base_wall_s": round(w0, 1), "pert_wall_s": round(w1, 1),
               "base_hard": [rep0.hard_active, rep0.hard_rows,
                             round(rep0.hard_max_violation_m, 4), rep0.hard_settled],
               "pert_hard": [rep1.hard_active, rep1.hard_rows,
                             round(rep1.hard_max_violation_m, 4), rep1.hard_settled],
               "base_exit": rep0.set_exit_line() or rep0.qp_line(),
               "pert_exit": rep1.set_exit_line() or rep1.qp_line()}
        out["arms"].append(rec)
        print(f"  {over}: moved>{tol_m:g} {rec['moved']}/{n} max {rec['max_m']} m; "
              f"beyond 100 m {rec['beyond_100m']}, 250 m {rec['beyond_250m']} "
              f"(worst {rec['worst_beyond_250m']} m), 500 m {rec['beyond_500m']}; "
              f"bins {bins}; base {rec['base_wall_s']} s / pert "
              f"{rec['pert_wall_s']} s; hard {rec['base_hard']} -> {rec['pert_hard']}",
              flush=True)
        print(f"     base [{rec['base_exit']}]\n     pert [{rec['pert_exit']}]",
              flush=True)
    if json_out is not None:
        json_out.write_text(json.dumps(out, indent=1, default=str))
    return 0


#: a CANONICAL vertex key, "LAT,LON" at 11 dp — the identity every
#: stage-1 dump joins on (memory ``canonical-identity-join``)
_IS_KEY = _re.compile(r"^-?\d+\.\d{11},-?\d+\.\d{11}$")


def _stage1_faces(pm, law, drop_v, stage_roles=None
                  ) -> list[tuple[str, str, float, list[str]]]:
    """The faces :func:`solve.design.assemble` triangulates for the stage —
    ITS OWN predicate, imported (``bend_roles`` + "no dropped vertex"),
    re-read here so a dump can name the sheet.  The count is asserted
    against the report's own ``triangles`` by :func:`stage1_population`, so
    a re-spelling that drifted from the assembly would fail loudly."""
    from auto_patch_v2.solve.design_roles import bend_roles
    roles = set(bend_roles(law))
    out: list[tuple[str, str, float, list[str]]] = []
    for f in pm.faces.values():
        if f.role not in roles or (stage_roles is not None
                                   and f.role not in stage_roles):
            continue
        vs = [v for ring in (f.ring, *f.holes) for v in pm.ring_vertices(ring)]
        if drop_v and any(v in drop_v for v in vs):
            continue
        ring = pm.ring_vertices(f.ring)
        area = abs(sum(pm.vertices[ring[i]].xy[0] * pm.vertices[ring[(i + 1) % len(ring)]].xy[1]
                       - pm.vertices[ring[(i + 1) % len(ring)]].xy[0] * pm.vertices[ring[i]].xy[1]
                       for i in range(len(ring)))) * 0.5
        out.append((f.role, min(_vkey(pm, v) for v in ring), area,
                    sorted({_vkey(pm, v) for v in vs})))
    return out


def _vkey(pm, vid: int) -> str:
    """A vertex's CANONICAL identity — the 11-dp lat/lon spelling that
    carries node ids across arms (memory ``canonical-identity-join``)."""
    lat, lon = pm.vertices[vid].key
    return f"{lat:.11f},{lon:.11f}"


def drop_rows(cs, drop: list[str], check: bool = True):
    """``cs`` without the rows ``--drop-generator`` names — a name is a
    GENERATOR or a RULING HEAD (``design_roles.ruling_head``, the key
    ``[design] hard_rulings`` names a law by).  ONE filter for every
    assembly site.  ``check``: REFUSE first (``replay_arms.drop_gate``,
    issue #420) a name that is none of this set's generators or heads, nor
    a registered generator or pseudo-generator; ``False`` for a set
    derived beside an already-checked one (the ribbon-free stage-1 map,
    which can lack a ribbon generator's rows)."""
    from auto_patch_v2.model.constraints import ConstraintSet
    from auto_patch_v2.solve.design_roles import ruling_head
    rows = cs.rows()
    if check:
        from auto_patch_v2.constraints import GENERATORS
        _tools_dir = str(ROOT / "tools")
        if _tools_dir not in sys.path:
            sys.path.insert(0, _tools_dir)
        import replay_arms as _arms
        _arms.drop_gate(drop, {r.source.generator for r in rows}
                        | {n for n, _g in GENERATORS},
                        {ruling_head(r) for r in rows})
    return ConstraintSet.from_rows([r for r in rows
                                    if r.source.generator not in drop
                                    and ruling_head(r) not in drop])


def stage1_population(pkl: Path, drop: list[str], out: Path,
                      design_weights: dict | None = None,
                      from_capture: bool = False, resume: str = "constraints",
                      placement: dict | None = None) -> int:
    """§20b (3) STAGE 1'S POPULATION, dumped off a ``--solved-out`` pickle.

    The question RULINGS 2026-09-16v asks first: *what does a pad's
    presence change in the STAGE-1 problem?*  §20b (1) made stage 1 solve
    the airside alone; it did not make stage 1's POPULATION independent of
    what stands beside it, and v2padclip r2 measured 1,544 airside vertices
    moving between the pads-OFF and pads-ON arms with EVERY pad generator
    dropped — a problem with no pad row anywhere.

    This is the reader for that: :func:`solve.design.stage_split` +
    :func:`solve.design.assemble` — the assembly the stage actually solves,
    never a re-derivation — with every row, column, sheet face and triangle
    keyed CANONICALLY (11-dp lat/lon), so two arms' dumps diff by identity.
    It solves nothing, prices no law and counts no defects.
    """
    import gzip

    from auto_patch_v2.law import Law
    from auto_patch_v2.solve.design import assemble, stage_split
    from auto_patch_v2.solve.design_report import DesignReport
    from auto_patch_v2.solve.design_roles import (airside_stage_roles,
                                                  airside_stage_vertices,
                                                  ruling_head)
    from auto_patch_v2.solve.rows import _face_triangles
    t0 = time.perf_counter()
    if from_capture:
        # THE CAPTURE PATH runs the replay's OWN prelude (the generators
        # under the current tree), which is what a stage-1 population
        # measured against a CODE change needs; the ``--solved-out`` path
        # reads the constraint set another arm already built.
        # ``--placement`` rides the capture path's own prelude (issue #67:
        # it was dropped here, so a ``pad_keeps_footprint=false`` dump
        # silently measured the shipped law and printed no arm line)
        prob = replay_problem(pkl, resume, drop, design_weights,
                              placement=placement or None)
        icao, pm, cs, law = prob["icao"], prob["pm"], prob["cs"], prob["law"]
        if prob.get("stage1") is not None:     # #100 option (c)
            from auto_patch_v2.pipeline import capture_state as _cst
            pm, cs = prob["stage1"].pm, prob["stage1"].cs
            _cst.install(pm.registries, prob["stage1"].state)
    else:
        with pkl.open("rb") as fh:
            sv = pickle.load(fh)
        icao, pm, cs = sv["icao"], sv["pm"], sv["cs"]
        if sv.get("pm_s1") is not None:
            # #100 option (c): stage 1 was assembled on the RIBBON-FREE map
            pm, cs = sv["pm_s1"], sv["cs_s1"]
            sv = dict(sv, **{_capture_state().CAPTURE_STATE_KEY: sv["capture_state_s1"]})
            print(f"[{icao}] stage 1 read off the ribbon-free map (#100 (c))")
        # issues #208 / #224: the solved pickle's own module registries
        # (``HELD`` for ``hold_pass``, ``PLATFORMS`` / ``TERRACES`` for the
        # emit half) — REQUIRED here, because nothing in this path re-runs
        # the planar stage that fills them.
        install_capture_state(sv, icao, "stage1-dump", str(pkl),
                              "Re-run the arm that wrote it with the current "
                              "tool (--replay ... --solved-out PKL).",
                              reg=pm.registries)
        law = Law.for_airport(icao)
        if design_weights:
            d0 = law.tables.emit.design
            law = _dc.replace(law, tables=_dc.replace(
                law.tables, emit=_dc.replace(law.tables.emit,
                                             design=_dc.replace(d0, **design_weights))))
        if drop:
            # a name is a GENERATOR or a RULING HEAD, as in the replay
            # prelude (issue #321: a head named here dropped NOTHING)
            cs = drop_rows(cs, drop)
    drop_v, foreign = stage_split(pm, cs, law)
    rep = DesignReport()
    s_roles = airside_stage_roles(law)          # the §20b dispatch's own arm
    base = assemble(pm, cs, law, rep, drop=drop_v, fixed=foreign,
                    stage_roles=s_roles)
    red, rows = base.red, base.rows

    # the columns, canonically: a column is the SET of vertices the
    # reduction merged into it (a rigid ``Flat`` group is one column)
    col_v: dict[int, list[str]] = {}
    for vid in range(len(pm.vertices)):
        c = int(red.col[vid])
        if c >= 0:
            col_v.setdefault(c, []).append(_vkey(pm, vid))
    col_key = {c: f"{min(vs)}#{len(vs)}" for c, vs in col_v.items()}

    # the least-squares stack, one canonical key per row
    terms_of: dict[int, list[tuple[int, float]]] = {}
    for r_, c_, v_ in zip(rows.r, rows.c, rows.v):
        terms_of.setdefault(int(r_), []).append((int(c_), float(v_)))

    def _own(o) -> tuple[str, str]:
        if isinstance(o, tuple) and o:
            tag = o[0]
            if tag == "law":
                row = o[1]
                return (f"law:{row.source.generator}",
                        f"law:{row.source.generator}:{ruling_head(row)}")
            if tag in ("bend", "taxi_trend", "taxi_xsec", "free_membrane",
                       "chord", "road_fit",
                       "ground_datum") and isinstance(o[1], int):
                return tag, f"{tag}:{_vkey(pm, o[1])}"
            return str(tag), str(tag)
        return "other", "other"

    row_keys: list[str] = []
    for i in range(rows.n):
        cls, head = _own(rows.owner[i])
        ts = ";".join(sorted(f"{col_key[c]}*{v:.6f}" for c, v in terms_of.get(i, ())))
        row_keys.append(f"{cls}\t{head}|{ts}|{rows.b[i]:.6f}")

    # THE PER-BODY DATUM stack is kept OUT of ``rows`` (RULINGS 2026-09-09r
    # (1)) and is part of the problem all the same — the apron bodies' own
    # DEM planes, which a pad cutting a body re-fits.
    body_keys: list[str] = []
    if base.body is not None and base.body.n:
        bt: dict[int, list[tuple[int, float]]] = {}
        for r_, c_, v_ in zip(base.body.r, base.body.c, base.body.v):
            bt.setdefault(int(r_), []).append((int(c_), float(v_)))
        for i in range(base.body.n):
            cls, head = _own(base.body.owner[i])
            ts = ";".join(sorted(f"{col_key[c]}*{v:.6f}" for c, v in bt.get(i, ())))
            body_keys.append(f"body:{cls}\t{head}|{ts}|{base.body.b[i]:.6f}")

    one_keys: list[str] = []
    for terms, hi, row in base.one:
        ts = ";".join(sorted(f"{_vkey(pm, v)}*{c:.6f}" for v, c in terms))
        one_keys.append(f"{row.source.generator}\t{ruling_head(row)}|{ts}|{hi:.6f}")

    faces = _stage1_faces(pm, law, drop_v, s_roles)
    tris: list[str] = []
    # the triangulation, off the same face list the assembly uses
    role_of = {(r, k): a for r, k, a, _vs in faces}
    for f in pm.faces.values():
        key = (f.role, min(_vkey(pm, v) for v in pm.ring_vertices(f.ring)))
        if key not in role_of:
            continue
        for a, b, c in _face_triangles(pm, f.id):
            tris.append("|".join(sorted((_vkey(pm, a), _vkey(pm, b), _vkey(pm, c)))))
    if len(tris) != rep.triangles:
        raise SystemExit(f"[{icao}] REFUSED: the dump's sheet re-read {len(tris)} "
                         f"triangles against the assembly's {rep.triangles} — the "
                         f"face predicate has drifted from ``assemble``")

    air_v = airside_stage_vertices(pm, law)
    rec = {"icao": icao, "pkl": str(pkl), "drop": list(drop),
           "design_weights": dict(design_weights or {}),
           "counts": {"columns": red.n_cols, "ls_rows": rows.n,
                      "body_datum_rows": len(body_keys),
                      "one_sided_rows": len(base.one), "eq_rows": len(base.eqs),
                      "hard_rows": rep.hard_rows, "triangles": len(tris),
                      "sheet_faces": len(faces),
                      "airside_stage_vertices": len(air_v),
                      "vertices": len(pm.vertices),
                      "foreign_vertices": len(drop_v),
                      "stage_dropped_rows": rep.stage_dropped_rows},
           "cols": sorted(col_key.values()),
           "rows": row_keys, "body": body_keys, "one": one_keys, "tris": tris,
           "faces": [[r, k, round(a, 2), vs] for r, k, a, vs in faces],
           "airside_v": sorted(_vkey(pm, v) for v in air_v)}
    with gzip.open(out, "wt") as fh:
        json.dump(rec, fh)
    print(f"[{icao}] stage-1 population -> {out} ({time.perf_counter()-t0:.1f} s): "
          + ", ".join(f"{k} {v:,}" for k, v in rec["counts"].items()))
    return 0


def stage1_diff(a: Path, b: Path, movers: Path | None, json_out: Path | None,
                top: int = 12) -> int:
    """§20b (3) (4) THE DECOMPOSITION: two :func:`stage1_population` dumps
    diffed by identity, and (with ``movers``, an
    ``airside_value_delta --json``) the airside movers attributed to the
    classes of stage-1 difference they stand on.

    It derives no law and measures no defect: every number is a set
    difference over the two arms' own assemblies."""
    import gzip
    from collections import Counter

    def _load(p: Path) -> dict:
        with gzip.open(p, "rt") as fh:
            return json.load(fh)

    A, B = _load(a), _load(b)
    out: dict = {"a": str(a), "b": str(b), "counts": {}, "classes": {}}
    print(f"STAGE-1 POPULATION, arm A {A['pkl']} vs arm B {B['pkl']} "
          f"(drop {A['drop']} / {B['drop']})")
    print(f"{'count':34s} {'A':>12s} {'B':>12s} {'B-A':>10s}")
    for k in A["counts"]:
        va, vb = A["counts"][k], B["counts"][k]
        out["counts"][k] = [va, vb]
        print(f"{k:34s} {va:12,d} {vb:12,d} {vb-va:+10,d}")

    def _diff(name: str, ka: list[str], kb: list[str]) -> dict:
        """THE THREE WAYS A ROW CAN DIFFER, kept apart because they are
        three mechanisms: a row REMOVED (its vertices or its generator are
        gone), a row ADDED, and a row RETARGETED — the same row over the
        same vertices at a different right-hand side, which is a TARGET
        the pad's presence moved (an apron body's 2-D trend fitted over a
        different body, a datum plane over a different vertex set) and
        never a row of the pad law."""
        ca, cb = Counter(ka), Counter(kb)
        gone, new = ca - cb, cb - ca
        # the STEM is the row without its right-hand side
        stem_g, stem_n = Counter(), Counter()
        for k, c in gone.items():
            stem_g[k.rsplit("|", 1)[0]] += c
        for k, c in new.items():
            stem_n[k.rsplit("|", 1)[0]] += c
        retarget = stem_g & stem_n
        rem, add = stem_g - retarget, stem_n - retarget
        by = {"retargeted": Counter(), "removed": Counter(), "added": Counter()}
        for lbl, cnt in (("retargeted", retarget), ("removed", rem), ("added", add)):
            for k, c in cnt.items():
                by[lbl][k.split("\t")[0]] += c
        print(f"\n{name}: A-only {sum(gone.values()):,}  B-only {sum(new.values()):,}"
              f"  = RETARGETED {sum(retarget.values()):,} + REMOVED "
              f"{sum(rem.values()):,} + ADDED {sum(add.values()):,}")
        for lbl in ("retargeted", "removed", "added"):
            if by[lbl]:
                print(f"  {lbl:11s}: "
                      + ", ".join(f"{k} {v:,}" for k, v in by[lbl].most_common(top)))
        return {"a_only": sum(gone.values()), "b_only": sum(new.values()),
                "retargeted": sum(retarget.values()), "removed": sum(rem.values()),
                "added": sum(add.values()),
                "by_class": {k: dict(v.most_common()) for k, v in by.items()},
                "retargeted_keys": list(retarget.elements())[:4000],
                "removed_keys": list(rem.elements())[:4000],
                "added_keys": list(add.elements())[:4000]}

    out["classes"]["ls_rows"] = _diff("LEAST-SQUARES ROWS", A["rows"], B["rows"])
    out["classes"]["body"] = _diff("PER-BODY DATUM ROWS",
                                   A.get("body", []), B.get("body", []))
    out["classes"]["one_sided"] = _diff("ONE-SIDED LAW ROWS", A["one"], B["one"])
    ca, cb = set(A["cols"]), set(B["cols"])
    out["classes"]["columns"] = {"a_only": sorted(ca - cb), "b_only": sorted(cb - ca)}
    print(f"\nCOLUMNS: A-only {len(ca-cb):,}  B-only {len(cb-ca):,}")
    for lbl, s in (("A-only", ca - cb), ("B-only", cb - ca)):
        if s:
            print(f"  {lbl}: " + ", ".join(sorted(s)[:top]))
    ta, tb = Counter(A["tris"]), Counter(B["tris"])
    out["classes"]["triangles"] = {"a_only": sum((ta - tb).values()),
                                   "b_only": sum((tb - ta).values())}
    print(f"\nTRIANGLES: A-only {sum((ta-tb).values()):,}  "
          f"B-only {sum((tb-ta).values()):,}")
    fa = {(r, k): ar for r, k, ar, *_ in A["faces"]}
    fb = {(r, k): ar for r, k, ar, *_ in B["faces"]}
    only_a = {k: v for k, v in fa.items() if k not in fb}
    only_b = {k: v for k, v in fb.items() if k not in fa}
    retri = {k: (fa[k], fb[k]) for k in set(fa) & set(fb)}
    out["classes"]["faces"] = {
        "a_only": [[r, k, v] for (r, k), v in sorted(only_a.items())],
        "b_only": [[r, k, v] for (r, k), v in sorted(only_b.items())]}
    print(f"SHEET FACES: A-only {len(only_a):,} ({sum(only_a.values()):,.0f} m2)  "
          f"B-only {len(only_b):,} ({sum(only_b.values()):,.0f} m2)")
    by_role_a, by_role_b = Counter(), Counter()
    for (r, _k), v in only_a.items():
        by_role_a[r] += 1
    for (r, _k), v in only_b.items():
        by_role_b[r] += 1
    if by_role_a:
        print("  A-only by role: " + ", ".join(f"{k} {v}" for k, v in by_role_a.most_common()))
    if by_role_b:
        print("  B-only by role: " + ", ".join(f"{k} {v}" for k, v in by_role_b.most_common()))
    # THE m2 PER CLASS: the stage-1 sheet faces carrying a vertex of a
    # changed row, by role — "how much of the airside sheet is priced on a
    # different row set because a pad stands beside it".
    def _vs_of_keys(keys: list[str]) -> set[str]:
        s: set[str] = set()
        for k in keys:
            mid = k.split("\t", 1)[-1].split("|")
            for piece in (mid[1].split(";") if len(mid) > 1 else []):
                if piece:
                    s.add(piece.split("*")[0].split("#")[0])
            s.add(mid[0].split(":")[-1])
        return {x for x in s if _IS_KEY.match(x)}

    fv_b = [(r, k, ar, set(vs)) for r, k, ar, vs in B["faces"]]
    print("\nTHE SHEET PRICED ON A DIFFERENT ROW SET (arm B faces carrying a "
          "changed row), by role:")
    per_class_m2: dict[str, dict] = {}
    for cls_name in ("removed_keys", "added_keys", "retargeted_keys"):
        vs_all: set[str] = set()
        for c in ("ls_rows", "body", "one_sided"):
            vs_all |= _vs_of_keys(out["classes"][c][cls_name])
        by_role: Counter = Counter()
        m2: Counter = Counter()
        for r, _k, ar, fvs in fv_b:
            if fvs & vs_all:
                by_role[r] += 1
                m2[r] += ar
        per_class_m2[cls_name] = {"vertices": len(vs_all),
                                  "faces": dict(by_role.most_common()),
                                  "m2": {k: round(v) for k, v in m2.most_common()}}
        print(f"  {cls_name.replace('_keys',''):11s}: {len(vs_all):,} vertices, "
              + ", ".join(f"{r} {by_role[r]} faces / {m2[r]:,.0f} m2"
                          for r, _n in m2.most_common(6)))
    out["sheet_m2"] = per_class_m2
    va, vb = set(A["airside_v"]), set(B["airside_v"])
    print(f"AIRSIDE STAGE VERTICES: A {len(va):,} B {len(vb):,}; "
          f"A-only {len(va-vb):,} B-only {len(vb-va):,}")
    out["classes"]["airside_vertices"] = {"a_only": sorted(va - vb)[:200],
                                          "b_only": sorted(vb - va)[:200],
                                          "n_a_only": len(va - vb),
                                          "n_b_only": len(vb - va)}

    if movers is not None:
        mv = json.loads(movers.read_text())
        rows_ = [m for m in mv["frames"]["solve-owned"]["moved"]
                 if "building" not in m["roles"]]
        touched: dict[str, set[str]] = {}

        def _vs_of(keys: list[str], kind: str = "row") -> set[str]:
            """The canonical vertex keys a row key names — its terms, plus
            the vertex in a per-vertex owner tag (``bend:LAT,LON``)."""
            s: set[str] = set()
            for k in keys:
                body = k.split("\t", 1)[-1]
                mid = body.split("|")
                head = mid[0]
                for piece in (mid[1].split(";") if len(mid) > 1 else []):
                    if piece:
                        s.add(piece.split("*")[0].split("#")[0])
                s.add(head.split(":")[-1])
            return {k for k in s if _IS_KEY.match(k)}

        for lbl, fld in (("row removed", "removed_keys"), ("row added", "added_keys"),
                         ("row retargeted", "retargeted_keys")):
            touched[lbl] = set().union(*(
                _vs_of(out["classes"][c][fld])
                for c in ("ls_rows", "body", "one_sided")))
        tri_v: set[str] = set()
        for k in list((ta - tb).elements()) + list((tb - ta).elements()):
            tri_v.update(k.split("|"))
        touched["triangulation changed"] = tri_v
        touched["column changed"] = {k.split("#")[0] for k in (ca ^ cb)
                                     if _IS_KEY.match(k.split("#")[0])}
        print(f"\nTHE MOVERS ({len(rows_):,} non-pad solve-owned vertices over "
              f"{mv['tol_m']} m), by the stage-1 change they stand on:")
        seen: set[str] = set()
        order = ["column changed", "triangulation changed", "row added",
                 "row removed", "row retargeted"]
        tbl = []
        for cls in order:
            vs = touched[cls]
            hit = [m for m in rows_
                   if f"{float(m['lat']):.11f},{float(m['lon']):.11f}" in vs
                   and f"{float(m['lat']):.11f},{float(m['lon']):.11f}" not in seen]
            seen.update(f"{float(m['lat']):.11f},{float(m['lon']):.11f}" for m in hit)
            worst = max((m["dz_m"] for m in hit), default=0.0)
            tbl.append((cls, len(hit), worst,
                        max(hit, key=lambda m: m["dz_m"], default=None)))
        rest = [m for m in rows_
                if f"{float(m['lat']):.11f},{float(m['lon']):.11f}" not in seen]
        tbl.append(("none of these (far field)", len(rest),
                    max((m["dz_m"] for m in rest), default=0.0),
                    max(rest, key=lambda m: m["dz_m"], default=None)))
        print(f"{'class':32s} {'movers':>8s} {'worst m':>9s}  worst site")
        for cls, n, w, m in tbl:
            site = (f"{m['lat']},{m['lon']} {','.join(m['roles'])}" if m else "-")
            print(f"{cls:32s} {n:8,d} {w:9.2f}  {site}")
        out["movers"] = [{"class": c, "n": n, "worst_m": w,
                          "worst": m} for c, n, w, m in tbl]
        # THE REACH: how far each mover stands from the NEAREST changed
        # stage-1 item.  A least-squares surface is solved globally, so a
        # mover that stands on nothing changed is the CHANGE PROPAGATING
        # through the sheet — this is the profile of that propagation, and
        # it is what separates "the pads moved this vertex" from "the pads
        # moved the problem and this vertex is downstream of it".
        changed = set().union(*touched.values())
        if changed and rest:
            import numpy as np
            cxy = np.array([[float(k.split(",")[0]), float(k.split(",")[1])]
                            for k in changed])
            lat0 = float(cxy[:, 0].mean())
            sc = np.array([111_320.0, 111_320.0 * math.cos(math.radians(lat0))])
            cm = cxy * sc
            bins = [0, 25, 100, 250, 500, 1000, 10 ** 9]
            prof: dict[str, int] = {}
            worst_far = (0.0, None)
            for m in rest:
                p = np.array([float(m["lat"]), float(m["lon"])]) * sc
                dmin = float(np.min(np.hypot(cm[:, 0] - p[0], cm[:, 1] - p[1])))
                for lo, hi in zip(bins, bins[1:]):
                    if lo <= dmin < hi:
                        prof[f"{lo}-{hi:g} m"] = prof.get(f"{lo}-{hi:g} m", 0) + 1
                        break
                if dmin > worst_far[0]:
                    worst_far = (dmin, m)
            print("  the far-field movers' distance to the nearest changed "
                  "stage-1 item: " + ", ".join(f"{k} {v:,}" for k, v in prof.items()))
            if worst_far[1] is not None:
                print(f"  the farthest: {worst_far[0]:,.0f} m at "
                      f"{worst_far[1]['lat']},{worst_far[1]['lon']} "
                      f"({worst_far[1]['dz_m']} m)")
            out["far_field_reach"] = prof
    if json_out is not None:
        json_out.write_text(json.dumps(out, indent=1, default=str))
    return 0


def pad_read(icao: str, pm, law, airport, sites: list[tuple[float, float]]) -> dict:
    """THE PAD READ of a re-run arrangement (lane ``spjcpads``, issues #3 /
    #4, RULINGS 2026-09-23a): what the planar stage made of the building
    pads, read off the MAP (not the mint) so it is what the solve sees.

    * the arrangement's own pad/airside publication (``PAD_AIRSIDE``: the
      23a apron cut's ``apron_faces_cut`` / ``apron_face_consumed`` /
      ``pad_airside_weld_pairs`` / ``pad_area_kept_m2``, or the pre-23a
      clip's counters, and the §16g (10) (12) re-node census);
    * the ``building`` faces and refs and their area, and the rolled-on
      (airside) face area — what 23a trades between the two;
    * the WELD by node identity: pad refs sharing a vertex with an airside
      face, and how many vertices they share (the §28 / §16g (10) (6)
      ``pad_airside_weld`` population the census prices);
    * ``pad_cluster_mismatch`` (§16g (10) (3)), the declared defect set;
    * per ``--site``: the face under the point, and for a pad the WHOLE
      ref — faces, area — because a pad is a ref, not a face.
    Prices no law; solves nothing."""
    from shapely.geometry import Point
    from auto_patch_v2.constraints.cluster_pad import pad_cluster_mismatch
    from auto_patch_v2.law.tables import rolled_on_roles
    from auto_patch_v2.planar.index import face_polygon
    rolled = rolled_on_roles(law)
    polys = {fid: face_polygon(pm, fid) for fid in pm.faces}
    bref: dict[str, list[int]] = {}
    for fid, f in pm.faces.items():
        if f.role == "building":
            bref.setdefault(str(f.ref), []).append(fid)
    b_area = sum(polys[i].area for fs in bref.values() for i in fs)
    air_area = sum(polys[fid].area for fid, f in pm.faces.items() if f.role in rolled)
    air_v = {v for fid, f in pm.faces.items() if f.role in rolled
             for v in _face_vids(f)}
    weld_refs = 0
    weld_v = 0
    for ref, fs in bref.items():
        n = len({v for i in fs for v in _face_vids(pm.faces[i])} & air_v)
        if n:
            weld_refs += 1
            weld_v += n
    mism = pad_cluster_mismatch(pm, law, airport)
    nested_all = nested_pads(pm, polys, airport)
    # two SHAPES (the owner's "two building20's") = two base refs; a face of
    # a ref inside a hole of the SAME ref (``building10`` / ``building10#2``)
    # is one pad broken by what cuts it, counted apart
    _base = lambda r: r.split("#")[0]  # noqa: E731
    nested = [r for r in nested_all if _base(r["inner_ref"]) != _base(r["outer_ref"])]
    same = [r for r in nested_all if _base(r["inner_ref"]) == _base(r["outer_ref"])]
    pa = {k: v for k, v in pm.registries.pad_airside.items()
          if not isinstance(v, (list, tuple, set))}
    out = {"pad_airside": pa, "building_faces": sum(len(v) for v in bref.values()),
           "building_refs": len(bref), "building_area_m2": round(b_area, 1),
           "airside_area_m2": round(air_area, 1), "weld_refs": weld_refs,
           "weld_vertices": weld_v, "pad_cluster_mismatch": len(mism),
           "nested_pads": len(nested),
           "nested_pads_m2": round(sum(r["inner_m2"] for r in nested), 1),
           "nested_rows": nested, "nested_same_ref": len(same),
           "nested_same_ref_m2": round(sum(r["inner_m2"] for r in same), 1),
           "sites": []}
    print(f"[{icao}] PAD READ arrangement {pa}")
    # flat-pad spec §2 as ruled 2026-09-30r: the BLOCK PARTITION — per
    # platform unit the verdict, the blocks (area, frontage, predicted
    # datum, held / ramp / residual contacts), the cut necks and the steps
    from auto_patch_v2.planar.pad_blocks import BLOCK_PLANS
    out["pad_blocks"] = [b.to_dict() for b in BLOCK_PLANS]
    for b in BLOCK_PLANS:
        print(f"[{icao}] PAD BLOCKS {b.line()}")
    print(f"[{icao}] PAD READ building faces {out['building_faces']} in "
          f"{len(bref)} refs, {b_area:,.0f} m2; airside (rolled-on) faces "
          f"{air_area:,.0f} m2; weld: {weld_refs} pad refs share {weld_v} "
          f"vertices with airside; pad_cluster_mismatch {len(mism)}")
    print(f"[{icao}] PAD READ nested pads (HECA-1 #6: a building face inside "
          f"another pad's shell) {len(nested)}, "
          f"{out['nested_pads_m2']:,.0f} m2 (two refs); a ref's own face in "
          f"its own hole {len(same)}, {out['nested_same_ref_m2']:,.0f} m2")
    for r in nested[:10]:
        print(f"[{icao}]     {r['inner_ref']} ({r['inner_m2']:,.0f} m2) inside "
              f"{r['outer_ref']} ({r['outer_m2']:,.0f} m2) at {r['lat']},{r['lon']}")
    to_xy = airport.frame.entry()
    for lat, lon in sites:
        P = Point(to_xy(lon, lat))
        hit = [fid for fid, g in polys.items() if g.buffer(0.01).contains(P)]
        for fid in hit:
            f = pm.faces[fid]
            row = {"site": [lat, lon], "face": fid, "role": f.role,
                   "ref": str(f.ref), "face_m2": round(polys[fid].area, 1)}
            if f.role == "building":
                fs = bref.get(str(f.ref), [])
                row["ref_faces"] = len(fs)
                row["ref_m2"] = round(sum(polys[i].area for i in fs), 1)
            out["sites"].append(row)
            print(f"[{icao}] PAD READ site {lat},{lon}: {row}")
        if not hit:
            print(f"[{icao}] PAD READ site {lat},{lon}: no face")
    return out


def nested_pads(pm, polys: dict, airport) -> list[dict]:
    """HECA-1 (#6, owner: "a building shape must never be nested inside
    another"): every ``building`` face standing inside the SHELL of another
    ``building`` face (in one of its holes), whatever the two refs — the
    arrangement's faces, so a hole the planar build closed is read as it
    ships.  Rows largest inner first; prices no law."""
    from shapely.geometry import Polygon
    from shapely.strtree import STRtree
    fids = [fid for fid, f in pm.faces.items() if f.role == "building"
            and polys.get(fid) is not None and not polys[fid].is_empty]
    holed = [fid for fid in fids if list(polys[fid].interiors)]
    if not holed:
        return []
    shells = [Polygon(polys[fid].exterior) for fid in holed]
    tree = STRtree(shells)
    to_ll = airport.frame.transformers()[1]
    rows: list[dict] = []
    for fid in fids:
        g = polys[fid]
        for k in tree.query(g, predicate="covered_by"):
            host = holed[int(k)]
            if host == fid:
                continue
            p = g.representative_point()
            lat, lon = to_ll(p.x, p.y)
            rows.append({"inner_face": fid, "inner_ref": str(pm.faces[fid].ref),
                         "inner_m2": round(g.area, 1), "outer_face": host,
                         "outer_ref": str(pm.faces[host].ref),
                         "outer_m2": round(polys[host].area, 1),
                         "lat": round(lat, 7), "lon": round(lon, 7)})
    rows.sort(key=lambda r: -r["inner_m2"])
    return rows


def _face_vids(f) -> list[int]:
    from auto_patch_v2.model.planar import face_vertex_ids
    return face_vertex_ids(f.ring, f.holes)


def rim_diagnostic_lines(pm) -> list[str]:
    """THE BASIN RIM DIAGNOSTICS, ON DEMAND (owner RULINGS 2026-10-04x (2),
    issue #362): one ``RIM <basin>: <note>`` line per rim reading of each
    basin the re-run planar build carries.  A build makes neither reading
    (``planar/basin_rim``); ``--rim-diagnostics`` asks the planar build for
    them and this prints what it wrote in the basins' notes."""
    return [f"RIM {b.id}: {n}" for b in pm.basins for n in b.notes
            if n.startswith(("rim stations", "rim vs the shells", "rim diagnostics"))]


def _hold_report_now(pm) -> dict:
    """The solve's hold report (``model.platform.hold_report``): what a
    later ``--late-from`` pass carries over its own re-minted registry —
    off ``pm``'s record (``PlanarMap.registries``)."""
    from auto_patch_v2.model.platform import hold_report
    return hold_report(pm.registries.held)


def _write_planar_only(res: dict, out: Path) -> None:
    """``--pad-read --solved-out``: the planar map of a dry re-run, UNSOLVED
    (``z`` the DEM at each vertex), for the readers that ask the map alone
    -- which faces and lines stand where -- without paying the solve."""
    pm, airport = res["pm"], res["airport"]
    n = max(pm.vertices) + 1 if pm.vertices else 0
    z = [0.0] * n
    for v, vx in pm.vertices.items():
        z[v] = float(airport.dem.z(*vx.xy))
    with out.open("wb") as fh:
        pickle.dump({"icao": res["icao"], "airport": airport, "law_icao": res["icao"],
                     "pm": pm, "z": z, "unsolved": True}, fh)
    print(f"[{res['icao']}] planar map (unsolved) -> {out}")


def _stamp_connectors(airport, law, icao: str):
    """THE ONE CONNECTOR VERDICT stamped on the partition, as
    ``pipeline/build.py`` stamps it (unit-platform spec §2): a capture never
    carried it, so a replay's ``footprint_view.cut_view`` (GroupSeat, the
    rebake plan's ``connectors`` for the object stage) read no connector CUT
    while the build cuts them (lane lb1b 2026-12-04, HECA).  Derived on the
    capture's own DEM (``planar.cluster.connector_verdicts``, the call the
    captured clusters were read with); a stamped capture keeps its stamp."""
    part = getattr(airport, "partition", None)
    if part is None or getattr(part, "connectors", None) is not None:
        return airport
    from auto_patch_v2.planar.cluster import connector_verdicts
    got = connector_verdicts(airport, law)
    print(f"[{icao}] [connectors] {len(got)} connector(s): "
          f"{sum(1 for v in got if v.solid)} SOLID, "
          f"{sum(1 for v in got if not v.solid)} CUT (stamped on the partition)")
    return _dc.replace(airport, partition=_dc.replace(part, connectors=got))


def replay_problem(pkl: Path, resume: str, drop: list[str],
                   design_weights: dict | None = None,
                   chord_fill: tuple[str, ...] = (),
                   placement: dict | None = None,
                   sites: list[tuple[float, float]] | None = None,
                   pad_read_only: bool = False, shape_dump: Path | None = None,
                   rim_diagnostics: bool = False, late: dict | None = None,
                   gap_free: bool = False, rule: dict | None = None,
                   hand_role: dict | None = None, prefix_twice: str | None = None) -> dict:
    """THE REPLAY'S OWN PROBLEM, up to and including the constraint set —
    the prelude ``--replay`` and ``--stage1-dump`` SHARE (a second copy of
    it is the census-wrapper defect, RULINGS ``7e90032``): the capture, the
    re-node reading, the channel backfills, the clusters, the target
    channels in ``pipeline/build.py``'s order, the shape stage, the
    ``[design]`` arm and ``shape_constraints`` with ``--drop-generator``
    applied.  It solves nothing."""
    import numpy as np  # noqa: F401  (the prelude's imports are the replay's)
    from auto_patch_v2.airport.road_profile import preferred_road_z
    from auto_patch_v2.law import Law
    from auto_patch_v2.pipeline.build import displacement_by_role
    from auto_patch_v2.pipeline.shapes import joint_steps, shape_constraints, shape_stage
    from auto_patch_v2.planar.build import build as build_planar
    from auto_patch_v2.solve import Options
    from auto_patch_v2.solve import solve_design
    # REFUSED BEFORE THE (multi-GB) CAPTURE IS READ: a pad key is read at
    # classify / planar, so a replay-time ``--placement`` arm — and the
    # ``--pad-read`` of the arrangement — is honest only when the replay
    # re-runs that stage.  A later resume re-uses the captured map and the
    # override would be silently inert.
    if (placement or pad_read_only or rim_diagnostics) and resume not in ("classify", "planar"):
        raise SystemExit("--placement / --pad-read / --rim-diagnostics at replay need --from "
                         "classify or --from planar (a later resume re-uses "
                         "the captured arrangement and cannot see the key)")
    if isinstance(pkl, dict):
        # ``--replay-cache`` (issue #844): the capture's front half, served
        # from the stage cache in this process — no pickle was written
        cap, pkl = pkl, Path(f"<stage cache {pkl['icao']}>")
    else:
        with pkl.open("rb") as fh:
            cap = pickle.load(fh)
    icao, airport, cl, pm, stage, inputs = (cap["icao"], cap["airport"], cap["cl"], cap["pm"],
                                            cap["stage"], cap["inputs"])
    # issue #156: the capture's OWN declaration of the corpus it read, so
    # a replay off an overlay capture says so in its first lines
    _overlay = capture_data_overlay(cap)
    print(overlay_line(icao, _overlay))
    _stale = overlay_stale(_overlay)
    if _stale:
        raise SystemExit(
            f"[{icao}] REFUSED: the data overlay this capture recorded is STALE — "
            f"{_stale}.  The capture's numbers came from the overlay as it was; "
            f"restore it, or re-capture: venv/bin/python tools/v2_solve_replay.py "
            f"--capture {icao} --out {pkl} {DATA_OVERLAY_FLAG} {_overlay['dir']}")
    if not capture_has_groups(cap):
        raise SystemExit(
            f"[{icao}] REFUSED: this capture carries no pack PARTITION / GROUPS, so the "
            "replay would solve a DIFFERENT problem from the build (no foot rows, no pad "
            "relief targets, no basin bodies) — the trap owner RULINGS 2026-09-12u names, "
            "spec \u00a730 (3a).  Re-capture with the current tool: "
            f"venv/bin/python tools/v2_solve_replay.py --capture {icao} --out {pkl}")
    # THE CAPTURE STATE (issues #208, #224): the module registries the
    # planar stage fills and the constraint generators read.  A LATE resume
    # cannot re-derive them, so a capture that does not carry one REFUSES
    # here by field name; ``--from classify|planar`` re-runs
    # ``build_planar``, which refills them, so it installs what the record
    # has and is faithful either way.
    install_capture_state(cap, icao, resume, str(pkl),
                          f"Re-capture with the current tool: venv/bin/python "
                          f"tools/v2_solve_replay.py --capture {icao} --out {pkl}",
                          required=False)
    # THE LEGACY SPELLING of the arrangement's re-node reading (RULINGS
    # 2026-09-16b): a capture carrying ``pad_airside`` alone REFUSES a late
    # resume above, and an early resume re-runs the arrangement, whose map
    # carries its own reading (``PlanarMap.registries``, #841) — so the
    # legacy key has no reader left and is not restored.
    # A CAPTURE PREDATING A TARGET CHANNEL REPLAYS WITH THAT CHANNEL
    # EMPTY, and says which (lane ``v2roadcontact``, §37 (10)).  A
    # ``PlanarMap`` field added since the pickle was written is simply
    # ABSENT on the unpickled instance, so the first ``dataclasses.replace``
    # raises ``AttributeError`` and a REGISTERED FRAME another lane shares
    # becomes unreplayable for a channel its own stage never produced.
    # The publisher derives the channel in the replay anyway; the backfill
    # is the dataclass's OWN default, and every field it fills is named.
    missing = [f for f in _dc.fields(type(pm)) if not hasattr(pm, f.name)]
    for f in missing:
        d = (f.default_factory() if f.default_factory is not _dc.MISSING
             else f.default)
        object.__setattr__(pm, f.name, None if d is _dc.MISSING else d)
    if missing:
        print(f"[{icao}] capture predates {len(missing)} PlanarMap channel(s), "
              f"backfilled at their defaults: {', '.join(f.name for f in missing)}")
    law = Law.for_airport(icao)
    if placement:
        # THE REPLAY-TIME [placement] ARM (lane ``spjcpads``): a pad key is
        # read at classify / planar, so it is an honest one-variable arm
        # ONLY when the replay re-runs that stage — ``--from classify``
        # (the mint and the arrangement) or ``--from planar`` (the
        # arrangement alone).  Any later resume re-uses the captured map
        # and the override would be silently inert, so it refuses.
        law, _kw = _placement_override(law, placement)
        print(f"[{icao}] REPLAY ARM [placement] {_kw}")
    # A CAPTURE PREDATING §46's INPUT QUANTUM says so (spec §46 (8)): its
    # Frame carries no ``input_quantum_m``, so every ENTRY projection in
    # the replay (the pack's rings and feet — the load stage is already
    # in the pickle) is EXACT, i.e. the pre-§46 law.  It is NOT
    # backfilled: the pickle's own coordinates were produced without the
    # quantum and a half-quantised replay would be neither law.
    _fr = getattr(airport, "frame", None)
    if _fr is not None and "input_quantum_m" not in getattr(_fr, "__dict__", {}):
        from auto_patch_v2.law.tables import input_quantum_m as _iq
        print(f"[{icao}] capture predates §46's input quantum — this replay's "
              f"ENTRY projections are EXACT (the pre-§46 law), not "
              f"{_iq(law):g} m")
    airport = _stamp_connectors(airport, law, icao)
    # A CAPTURE PREDATING THE CLUSTERS derives them HERE, off its own
    # partition, and says so — the same "the publisher derives the
    # channel in the replay anyway" rule as the PlanarMap backfill above.
    # A replay whose ``Airport.clusters`` is empty solves the pads-OFF
    # problem however the law values are set (§30 (4) / §16g (10)).
    if not (getattr(airport, "clusters", None) or ()):
        from auto_patch_v2.planar.cluster import clusters as _derive_clusters
        _ct = time.perf_counter()
        airport = _dc.replace(airport, clusters=_derive_clusters(airport, law))
        print(f"[{icao}] capture predates Airport.clusters — derived "
              f"{len(airport.clusters)} off its own partition "
              f"({time.perf_counter() - _ct:.0f} s)")
    # issue #516: a capture written before ``Airport.sunken_ramps`` reads
    # it as not derived; the replay derives it off the capture's own
    # partition, clusters and DEM (the load-time call, the same inputs)
    if getattr(airport, "sunken_ramps", None) is None:
        from auto_patch_v2.airport.sunken_ramp import attach_sunken_ramps
        airport = attach_sunken_ramps(airport, law)
    # issue #1633: likewise ``Airport.wall_shade`` (the retaining walls no
    # pad takes) and ``Airport.retaining_walls`` (their two sides, round 3),
    # derived off the capture's own partition and DEM -- and ALWAYS on an
    # early resume (#1952): classify and planar re-read the wall class under
    # the current tree, so the captured walls would be a second reading
    # (an early resume reads them after the pack's objects below: #2099 F2
    # P4a's wall re-seats come off the entrance pins)
    if resume not in ("classify", "planar") and (
            getattr(airport, "wall_shade", None) is None or
            not getattr(airport, "retaining_walls", ()) or
            any(getattr(w, "top_profile", None) is None
                or getattr(w, "foot_profile", None) is None
                for w in airport.retaining_walls)):
        from auto_patch_v2.airport.wall_shade import attach_wall_shade
        from auto_patch_v2.classify import load_rules as _load_rules
        airport = attach_wall_shade(airport, _load_rules().service)
    if getattr(airport, "undersides", None) is None and resume not in ("classify", "planar"):
        # RULINGS 2026-11-25m: a capture older than the underside maps
        # derives them here, as ``pipeline/build.pack_stage`` does (the
        # object seat reads them, ``airport/underside_seat``)
        from auto_patch_v2.airport import frame_entry as _fe0
        from auto_patch_v2.airport import unit_underside as _under0
        from auto_patch_v2.airport.obj8 import ResourceCache as _RC0
        if not any(getattr(c, "pids", None) for c in airport.clusters or ()):
            # a capture's clusters predate their part sets (``Cluster.pids``)
            from auto_patch_v2.planar.cluster import clusters as _cl0
            airport = _dc.replace(airport, clusters=tuple(_cl0(airport, law)))
        airport, (_us0, _st0) = _under0.attach_undersides(
            airport, law, _RC0(law.tables.structures.basin.min_solid_thickness_m,
                               _fe0.quantum(law)), cached=False)
        print(_under0.log_line(airport.icao, airport.undersides, _us0, _st0))
    t0 = time.perf_counter()
    _ocache = _objs = _orep = None
    if resume in ("classify", "planar"):
        # THE BUILD'S OWN PACK READ (``pipeline/build.pack_stage``): ONE
        # ``ResourceCache`` built exactly as the build builds it, the pack's
        # objects read through it ONCE, and both handed to classify and to
        # ``build_planar`` — as ``--capture`` and the build do.  Until lane
        # ``sweep1005attr`` (2026-10-02) the replay let ``build_planar`` read
        # the objects itself, whose DEFAULT cache carries §51 (6)'s input
        # quantum while the build's did not: the replay's map lost a KCLT
        # tunnel_ramp + its wall (14 vertices at 35.2217, -80.9417) and the
        # arm read 2,381 row-side values off its own build (worst 1.12 m).
        # The BUILD now carries the quantum too (owner RULINGS 2026-10-02v
        # (4), issue #222: the snapped read is the law), so the mirror is a
        # quantised cache on both sides — and the divergence above is what
        # the fix removes, not something the replay still has to match.
        from auto_patch_v2.airport import frame_entry as _fe
        from auto_patch_v2.airport.obj8 import ResourceCache as _RCache
        from auto_patch_v2.planar.basins import read_objects as _read_objects
        _ocache = _RCache(law.tables.structures.basin.min_solid_thickness_m,
                          _fe.quantum(law))
        _objs, _orep = _read_objects(airport, law, _ocache)
        # #2099 F2 P4a: the entrance pins, then the wall re-seats, the wall
        # class (issue #1633) and the unit fences (spec 2068 A2 F1), under the
        # current tree, in the build's order
        from auto_patch_v2.airport import fixed_body as _fixed_body
        from auto_patch_v2.airport.entrance_shade import entrance_pins
        from auto_patch_v2.airport.unit_fence import attach_unit_fences
        from auto_patch_v2.airport.wall_reseat import attach_wall_reseats
        from auto_patch_v2.airport.wall_shade import attach_wall_shade
        from auto_patch_v2.classify import load_rules as _load_rules
        # #2274: the draped buildings, under the current tree
        airport = _fixed_body.attach_fixed_bodies(airport, law, _ocache)
        print(_fixed_body.log_line(airport.icao, airport.fixed_bodies))
        _epins = entrance_pins(airport, _objs, _ocache, law)
        airport = attach_wall_reseats(airport, _epins)
        airport = attach_wall_shade(airport, _load_rules().service)
        airport = attach_unit_fences(airport, _load_rules(), law)
        # #2120 R2 P1: the portals in a cut, and with them the entrance
        # shade (#1747), re-derived under the current tree on every early
        # resume, off the pack read the classify / planar stages take
        from auto_patch_v2.airport.cut_portal import attach_cut_portals
        from auto_patch_v2.airport.entrance_shade import attach_entrance_shade
        airport = attach_cut_portals(airport, _objs, _ocache, law)
        airport = attach_entrance_shade(airport, _objs, _ocache, law, _epins)
        # #1971: the deck stacks, RE-DERIVED every replay from the ways as
        # mapped (``Airport.osm_ways_mapped``), so ``--from classify``
        # iterates on the derivation without a new capture
        # #2090: the routes around every pack deck, re-read likewise
        from auto_patch_v2.airport.deck_routes import attach_deck_routes
        airport, _dr_notes = attach_deck_routes(airport, _objs, inputs.osm_root, law,
                                                inputs.radius_deg)
        for _n in _dr_notes:
            print(f"[{icao}]   [deck-routes] {_n}")
        from auto_patch_v2.airport.deck_stack import log_line as _ds_line
        from auto_patch_v2.planar.deck_stack_attach import attach_deck_stacks
        _ds_t, _ds_notes = time.perf_counter(), []
        airport = attach_deck_stacks(airport, _objs, _ocache, law, _ds_notes)
        print(_ds_line(icao, airport.deck_stacks, time.perf_counter() - _ds_t))
        for _n in _ds_notes:
            if "no floor (" not in _n:
                print(f"[{icao}]   [deck-stack] {_n}")
        # #2065 S1: the free bridges, re-read every replay likewise
        from auto_patch_v2.planar.free_bridge import attach_free_bridges
        from auto_patch_v2.planar.free_bridge import log_line as _fb_line
        _fb_t, _fb_notes = time.perf_counter(), []
        airport = attach_free_bridges(airport, _objs, _ocache, law, _fb_notes)
        print(_fb_line(icao, airport.free_bridges, time.perf_counter() - _fb_t))
        for _n in _fb_notes:
            print(f"[{icao}]   [free-bridge] {_n}")
    if resume == "classify":
        # spec 2123 B: the generated road bridges' spans leave the pavement
        # sources before classify, as ``pipeline/build`` does (a no-op on a
        # capture that already carries them)
        from auto_patch_v2.planar.road_bridge_gen import attach_road_bridges
        _rb_notes: list = []
        airport = attach_road_bridges(airport, law, _rb_notes, _objs, _ocache,
                                      inputs.mod_cache_root)
        for _n in _rb_notes:
            if "GENERATED" in _n or "REFUSED" in _n:
                print(f"[{icao}] {_n}")
        # §16g (10) (2)'s pad is MINTED AT CLASSIFY TIME off ``Airport.
        # clusters`` — and BOTH are captured, so a change in the cluster
        # derivation (``plan_clusters``) or the pad mint (``geom.
        # cluster_outlines``) is INVISIBLE to ``--from planar``, which
        # re-uses the captured classification (lane ``spjcpads``, issues
        # #3 / #4: the fix moved 0 pads under ``--from planar``).  This
        # arm re-derives the clusters off the captured partition and
        # re-runs the CLASSIFY stage under the current tree, printing the
        # cluster-outline counters the sidecar publishes, then the planar
        # map as ``--from planar`` does.  Seconds against a capture.
        from auto_patch_v2.classify import classify as _classify, load_rules as _load_rules
        from auto_patch_v2.classify.evidence import CLUSTER_PADS as _CP
        from auto_patch_v2.planar.cluster import WHY as _WHY
        from auto_patch_v2.planar.cluster import clusters as _derive_clusters
        _ct = time.perf_counter()
        airport = _dc.replace(airport, clusters=_derive_clusters(airport, law))
        print(f"[{icao}] clusters re-derived under the current tree: "
              f"{len(airport.clusters)} ({time.perf_counter() - _ct:.0f} s) {dict(_WHY)}")
        # the underside maps are PER CLUSTER (RULINGS 2026-11-25m): the
        # captured ones were read off the capture tree's clusters, so a
        # cluster-law arm re-reads them too (#2383), as ``pipeline/build``
        from auto_patch_v2.airport import frame_entry as _fe1
        from auto_patch_v2.airport import unit_underside as _under1
        from auto_patch_v2.airport.obj8 import ResourceCache as _RC1
        airport, (_us1, _st1) = _under1.attach_undersides(
            airport, law, _RC1(law.tables.structures.basin.min_solid_thickness_m,
                               _fe1.quantum(law)), cached=False)
        print(_under1.log_line(icao, airport.undersides, _us1, _st1))
        _ct = time.perf_counter()
        # ``--rule`` arms the re-run CLASSIFY stage too (a classify law key
        # as the one variable of a ``--from classify`` matched pair)
        _crules = _rules_override(_load_rules(), rule) if rule else _load_rules()
        if rule:
            print(f"[{icao}] REPLAY ARM [rules] {rule}")
        cl = _classify(airport, law, _crules, cache=_ocache)
        # spec 2123 B3: the span cut, as ``pipeline/build`` makes it
        from auto_patch_v2.planar.road_bridge_gen import span_cells as _span_cells
        cl, _sn = _span_cells(cl, airport, law)
        for _n in _sn:
            print(f"[{icao}] {_n}")
        print(f"[{icao}] classify re-run: {len(cl.cells)} cells "
              f"({time.perf_counter() - _ct:.0f} s); cluster pads {dict(_CP)}")
        from auto_patch_v2.model import clocks as _clk
        _cl_laps = _clk.take("classify")
        if _cl_laps is not None:          # #2206: where the seconds went
            print(f"[{icao}] classify by section: {_cl_laps.line(12)}")
        # spec 2068 A3: the fence yard's own read (plane, G6' ratio, region)
        for _k, _v in sorted((getattr(cl, "stats", None) or {}).items()):
            if str(_k).startswith(("fence_yard", "floor_yard")):
                print(f"[{icao}]   [fence-yard] {_k} {_v}")
        from auto_patch_v2.model.planar import fence_yard_pad as _fyp
        from shapely.geometry import Polygon as _Poly
        _ya: dict = {}
        for _c in cl.cells:
            if _fyp(_c.ref) is not None:
                _ya.setdefault(str(_fyp(_c.ref)), []).append(_Poly(_c.ring, _c.holes).area)
        for _pad, _as in sorted(_ya.items()):
            print(f"[{icao}]   [fence-yard] cells {_pad}: "
                  f"{' / '.join(f'{x:,.0f}' for x in sorted(_as, reverse=True))} m2")
        # RULINGS 2026-10-30e (#1686): the build's missed-pavement reading
        from auto_patch_v2.classify.centreline_gaps import centreline_pavement_gaps
        for _ln in centreline_pavement_gaps(airport, cl.cells).lines(icao):
            print(_ln)
    def _rest(cl, stage_one: bool = True) -> dict:
        """THE PRELUDE FROM THE PLANAR BUILD ON, for one classification: the
        map, the target channels, the shape stage and the constraint set.
        The last stage (``--late-from``) runs it on the classification with
        the gap pieces cut (``pipeline/late_stage.run_late_stage``'s
        ``derive``)."""
        nonlocal pm, stage, law
        if resume in ("classify", "planar"):
            _pt = time.perf_counter()
            pm, _ps = build_planar(airport, cl, law, cache=_ocache, objects=_objs,
                                   object_report=_orep, rim_diagnostics=rim_diagnostics)
            print(f"[{icao}] planar stage {time.perf_counter() - _pt:.1f} s "
                  f"(work-pool budget {pool_budget()})")
            # spec 2068 A4 F1': the yard faces standing, the records they
            # stand on, the yard cells dropped for want of a level
            from auto_patch_v2.model.yard_run import yard_records as _yrec
            from auto_patch_v2.model.planar import fence_yard_pad as _fyp
            _yf: dict = {}
            for _f in pm.faces.values():
                if _fyp(_f.ref) is not None:
                    _yf[str(_fyp(_f.ref))] = _yf.get(str(_fyp(_f.ref)), 0) + 1
            _pa = pm.registries.pad_airside
            print(f"[{icao}]   [fence-yard] planar faces {sorted(_yf.items())} records "
                  f"{sorted(str(r.get('pad')) for r in _yrec(pm).values())} no_level "
                  f"{_pa.get('fence_yard_no_level', 0)} {_pa.get('fence_yard_no_level_refs', '')}")
            # deck redesign: every hard deck read or refused, and why
            for _ln in getattr(getattr(_ps, "structures", None), "hard_decks", ()) or ():
                print(f"[{icao}] hard deck: {_ln}")
            # #2062 R3b B: every ramp held level along a storey shell
            _sl = list(getattr(getattr(_ps, "structures", None), "shell_levels", ()) or ())
            for _ln in _sl:
                print(f"[{icao}] shell level: {_ln}")
            _tids = {str(_ln).split(": ", 1)[0] for _ln in _sl}
            # #1689 R5 G0: every mouth pin, unpinned portal and refusal --
            # the no-change read two arms diff
            _st = getattr(_ps, "structures", None)
            for _key in ("portal_mouths", "portals_unpinned", "refused"):
                for _ln in getattr(_st, _key, ()) or ():
                    print(f"[{icao}] structure {_key}: {_ln}")
            for _ln in getattr(getattr(_ps, "structures", None), "portal_mouths", ()) or ():
                if "R3b" in str(_ln):
                    print(f"[{icao}] front / carried: {_ln}")
            for _ln in getattr(getattr(_ps, "structures", None), "refused", ()) or ():
                if "R3b" in str(_ln) or str(_ln).split(": ", 1)[0] in _tids:
                    print(f"[{icao}] shell level refused: {_ln}")
            # #2062: every split-level / storey-shell read, pad and refusal
            _bs = getattr(_ps, "basins", None)
            for _ln in getattr(_bs, "split_levels", ()) or ():
                print(f"[{icao}] split level: {_ln}")
            for _ln in getattr(_bs, "refused", ()) or ():
                if "storey shell" in str(_ln) or "split" in str(_ln):
                    print(f"[{icao}] split level refused: {_ln}")
            if rim_diagnostics:
                for _ln in rim_diagnostic_lines(pm):
                    print(f"[{icao}] {_ln}")
            # §37 (11) THE SHORE DECISION (29a, issue #72): every contact's
            # verdict — the replay's read of the shore
            from auto_patch_v2.pipeline.build import shore_decision_lines
            for _ln in shore_decision_lines(pm, airport, every=True):
                print(f"[{icao}]{_ln}")
            road_pref, _r, _p = preferred_road_z(airport, pm, law, inputs.road_grade_limit,
                                                 inputs.lane_width_m)
            pm = _dc.replace(pm, preferred_z=road_pref)
            _pr = pad_read(icao, pm, law, airport, sites or [])
            if shape_dump is not None:
                # THE SHAPE READ (#100 round 4): every labelled vertex's shape by
                # canonical lat/lon, so two arms diff the 08k labelling BY IDENTITY
                _to_ll_sd = airport.frame.transformers()[1]
                _lab = {"%.11f,%.11f" % tuple(_to_ll_sd(*pm.vertices[v].xy)): int(l)
                        for v, l in pm.shape_of_vertex.items()}
                _jn = [[str(getattr(j, "kind", "")), list(getattr(j, "shapes", ()) or ())]
                       for j in pm.shape_joints]
                Path(shape_dump).write_text(json.dumps({"shape_of_vertex": _lab, "joints": _jn}))
                print(f"[{icao}] shape dump -> {shape_dump}: {len(_lab)} labelled vertices, "
                      f"{len(set(_lab.values()))} shapes, {len(_jn)} joints")
            if pad_read_only:
                return {"icao": icao, "airport": airport, "cl": cl, "pm": pm,
                        "law": law, "t0": t0, "pad_read": _pr,
                        CAPTURE_OVERLAY_KEY: _overlay}
        from auto_patch_v2.constraints.runway_chord import with_runway_chord

        def _targets(m):
            """THE BUILD'S OWN TARGET CHANNELS, in ``pipeline/build.py``'s order:
            the runway profile, then the taxi chains' trend (RULINGS 2026-09-10v),
            then the apron bodies' 2-D trend (RULINGS 2026-09-10ar).  The replay
            claims to reproduce the build's LP, so it must publish all three —
            without them a replay arm silently solves a DIFFERENT problem (this
            is how a lane read two arms of the apron trend as byte-identical).
            A tree that predates a channel simply does not have it: the import
            is asked for, never assumed, so an OLD capture and an OLD tree still
            replay."""
            m = with_runway_chord(m, law, airport, fill_roles=chord_fill)
            # §50.4 THE ONE LOUD LINE (owner RULINGS 2026-09-18d (3)): the
            # replay prints exactly what the build prints, from the SAME
            # record (``pm.runway_caps``, which ``with_runway_chord`` has just
            # derived) — so an over-grade runway is visible in a stage replay
            # and under ``--why-hard`` without an airport build.
            try:
                from auto_patch_v2.constraints.runway_yield import yielded_lines
                for _ln in yielded_lines(icao, getattr(m, "runway_caps", {}) or {},
                                         law.ruleset.authority):
                    print(_ln)
            except ImportError:
                pass                       # a tree that predates §50
            for mod, fn in (("taxi_trend", "with_taxi_trend"),
                            ("apron_trend", "with_apron_trend"),
                            ("eat", "withdraw_trend_over_reach")):
                # THE EAT RAMP REACH IS A CHANNEL EDIT, NOT A ROW (spec
                # §36 (5)): it WITHDRAWS trend targets before the solve, so
                # ``--drop-generator`` cannot reach it the way it reaches a
                # generator's rows.  ``eat_anchor_rect`` drops the whole law
                # (the pins AND their reach — a reach without its pin is not
                # a state the build can be in); ``eat_ramp_reach`` drops the
                # withdrawal ALONE, which is the §36 (5) before-arm.
                if mod == "eat" and ({"eat_anchor_rect", "eat_ramp_reach"} & set(drop)):
                    continue
                try:
                    pub = getattr(__import__(f"auto_patch_v2.constraints.{mod}",
                                             fromlist=[fn]), fn)
                except (ImportError, AttributeError):
                    continue
                m = pub(m, law, airport)
            # §37 (6) LAST, and out of the loop because its DERIVATION is an
            # M1 producer's (it reads the DEM along the road's own route):
            # the ramp reads the airside's own published target at the mouth
            # and supersedes the core's road fit for the vertices it governs.
            try:
                from auto_patch_v2.airport.road_ramp import with_road_ramp
                from auto_patch_v2.classify.rules import load_rules as _lr
            except ImportError:
                return m
            # issue #303: the [service] thresholds come from the CALLER
            # (``airport`` may not read ``classify``), so the replay hands
            # them over exactly as the build does.
            ramp_rep: dict = {}
            m = with_road_ramp(m, law, airport, ramp_rep, service=_lr().service)
            try:
                from auto_patch_v2.airport.road_descent import descent_line
                print(f"[{icao}] road {descent_line(ramp_rep)}; steepest "
                      f"{ramp_rep.get('ramps_steepest')}")
                from auto_patch_v2.airport.road_descent import deck_ramp_lines
                for _ln in deck_ramp_lines(ramp_rep, airport.frame.transformers()[1]):
                    print(f"[{icao}]   {_ln}")
            except ImportError:
                pass
            # §37 (9) the coverage-edge join, after the frame it reads
            try:
                from auto_patch_v2.airport.road_profile import core_profiles
                from auto_patch_v2.emit.road_join import with_road_coverage_join
            except ImportError:
                return m
            prof, per_face = core_profiles(airport, m, law)
            return with_road_coverage_join(m, law, prof)

        if chord_fill:
            print(f"[{icao}] chord-fill target arm (08g-2): roles {chord_fill} within the strip take the "
                  f"crown-plane chord target")
        if resume == "shapes":
            from auto_patch_v2.planar.shapes import build_shapes
            pm, sst = build_shapes(pm, law, airport, cl)      # the shapes over the captured map
            print(f"[{icao}] network (08p): {sst.network_faces} of {sst.faces} pavement faces "
                  f"({', '.join(f'{k} {n}' for k, n in sorted(sst.network_by_role.items()))}), "
                  f"{sst.network_vertices} vertices, {sst.connected_stations} connected stations, "
                  f"{sst.unconnected_station_edges} unconnected centreline edges; bodies {sst.body_faces} faces "
                  f"({sst.faces_unlabelled} welded whole)")
            print(f"[{icao}] shapes rebuilt: {sst.body_faces} body faces -> {sst.components} components, {sst.bodies} bodies, "
                  f"{sst.shapes} shapes (strip welds {sst.welded_strip_pairs}, route welds {sst.welded_route_pairs}); "
                  f"joints {sst.contours} contours ({sst.contour_length_m:,.0f} m) + {sst.gap_joints} gap; {sst.wall_s:.2f} s")
            print(f"[{icao}] by shape (id, faces, m2, vertices, roles): {sst.by_shape[:12]}")
        network_crosscheck(pm, law, airport)
        if resume in ("classify", "planar", "shapes"):
            pm = _targets(pm)                                 # change 1 (build.py order)
            stage = shape_stage(pm, law, airport, cl)
        else:
            stage = _dc.replace(stage, pm=_targets(stage.pm))
        pm = stage.pm
        if design_weights:
            d0 = law.tables.emit.design
            law = _dc.replace(law, tables=_dc.replace(
                law.tables, emit=_dc.replace(law.tables.emit,
                                             design=_dc.replace(d0, **design_weights))))
            print(f"[{icao}] design weight ARM: {design_weights} -> {law.tables.emit.design}")
        cs, counts, _w = shape_constraints(pm, law, airport, stage)
        if drop:
            # a name is a GENERATOR or a RULING HEAD (``design_roles.ruling_head``,
            # the key ``[design] hard_rulings`` names a law by): the frontage
            # hold's rows are minted by ``platform_collar`` beside the collar's
            # own, so the hold-OFF arm (flat-pad v2 §1 pass 1a) names its head
            cs = drop_rows(cs, drop)
        # #100 round 8, option (c): STAGE 1 IS ASSEMBLED ON THE RIBBON-FREE MAP —
        # THIS prelude re-run on the classification without ribbons
        # (``pipeline/stage_one_map``); ``None`` when the map carries no ribbon
        s1 = None
        try:
            from auto_patch_v2.pipeline.stage_one_map import stage_one_problem
        except ImportError:                       # a tree that predates (c)
            stage_one_problem = None
        if stage_one_problem is not None and stage_one:
            def _ribbon_free(cl0):
                nonlocal _ocache, _objs, _orep
                if _ocache is None:
                    from auto_patch_v2.airport import frame_entry as _fe
                    from auto_patch_v2.airport.obj8 import ResourceCache as _RCache
                    from auto_patch_v2.planar.basins import read_objects as _read_objects
                    _ocache = _RCache(law.tables.structures.basin.min_solid_thickness_m,
                                      _fe.quantum(law))
                    _objs, _orep = _read_objects(airport, law, _ocache)
                # THE BUILD'S OWN PREFIX (stage-cache spec §4b.3,
                # ``pipeline/prefix.run_prefix``), with this replay's target
                # channels (its arms) and its dropped rows
                from auto_patch_v2.pipeline.prefix import PackRead, run_prefix
                rec = run_prefix(
                    airport, cl0, law, inputs, PackRead(_objs, _orep, _ocache), None,
                    targets=_targets,
                    # the names were checked on the full map
                    rows=(lambda cs0: drop_rows(cs0, drop, check=False)) if drop else None)
                return rec.derived()
            _t1 = time.perf_counter()
            s1 = stage_one_problem(cl, _ribbon_free, pm.registries, full=pm)
            if s1 is not None:
                s1.bind(pm)
                print(f"[{icao}] stage 1 on the ribbon-free map (#100 (c)): {s1.report} "
                      f"({time.perf_counter() - _t1:.0f} s)")
        return {"icao": icao, "airport": airport, "cl": cl, "pm": pm, "stage": stage,
                "law": law, "cs": cs, "counts": counts, "inputs": inputs, "t0": t0,
                "stage1": s1, CAPTURE_OVERLAY_KEY: _overlay, "objects": _objs}

    if hand_role:
        # lane lkbna15 (#2112/#2134): named sources re-roled BEFORE the map
        # is built (``tools/role_arm.py``), extract-only
        from auto_patch_v2.law.tables import role_side as _role_side
        from role_arm import force_roles as _force_roles
        cl, _hl = _force_roles(cl, hand_role, lambda r: _role_side(law, r))
        for _ln in _hl:
            print(f"[{icao}] {_ln}")
    if gap_free:
        # THE BUILD'S OWN BASE (``pipeline/build``: ``gap_free(cl)``, spec §55
        # (4)): the classification without its §53 gap pieces — a piece
        # classed APRON (§59, ``gapapron:``) is a stage-1 cell and STAYS.
        # The arm whose ``--solved-out`` a ``--late-from`` run reads.
        if late is not None:
            raise SystemExit("--gap-free solves the BASE a --late-from run reads: "
                             "not both in one run")
        from auto_patch_v2.pipeline.stage_one_map import gap_free as _gap_free
        _n = len(cl.cells)
        cl = _gap_free(cl) or cl
        print(f"[{icao}] --gap-free: {_n - len(cl.cells)} last-stage cell(s) (gap pieces, pad roads, car lots) dropped, "
              f"{len(cl.cells)} cells (the build's base map)")
    if prefix_twice is not None:
        # #2206: the build's prefix twice, base then late (``prefix_twice_arm``)
        from auto_patch_v2.pipeline.prefix import PackRead
        from prefix_twice_arm import prefix_twice as _twice
        return {"prefix_twice": _twice(icao, airport, cl, law, inputs,
                                       PackRead(_objs, _orep, _ocache))}
    if late is None:
        return _rest(cl)
    # spec §55 (4) THE LAST STAGE — the build's own function
    # (``pipeline/late_stage.run_late_stage``): the BASE solve (--solved-out
    # of the same airport WITHOUT its gap pieces) is the constant, the gap
    # pieces are cut by its levels, and only the followers are unknowns
    if resume not in ("classify", "planar"):
        raise SystemExit("--late-from needs --from classify or --from planar: the pieces "
                         "are cut by the base's levels BEFORE the map is built")
    from auto_patch_v2.pipeline.late_stage import run_last_stages
    held: dict = {}

    def _derive(cl_cut):
        held.update(_rest(cl_cut, stage_one=False))
        return held["pm"], held["cs"], None, None
    pm_l, sol, lrep = run_last_stages(
        cl, airport, law, _derive, late["base"],
        out=lambda m: print(f"[{icao}] {m}"), **late.get("solve_kw", {}))
    held.update(pm=pm_l, cs=lrep["cs"], cl=lrep["cl"], stage1=None,
                stage=_dc.replace(held["stage"], pm=pm_l),
                late={"sol": sol, "rep": lrep})
    return held


def replay(pkl: Path, resume: str, drop: list[str], json_out: Path | None,
           z_out: Path | None, method: str = "normal",
           design_weights: dict[str, float] | None = None, verbose: bool = False,
           sites: list[tuple[float, float]] | None = None, emit_dir: Path | None = None,
           rebake_plan: bool = False,
           why_hump: tuple[str, float, float] | None = None, verify: bool = False,
           solved_out: Path | None = None, chord_fill: tuple[str, ...] = (),
           site_radius_m: float = 12.0, why_hard_limit: int | None = None,
           why_hard_stage: int | None = None,
           placement: dict | None = None,
           late_from: Path | None = None, gap_free: bool = False,
           null_change: int | None = None, rule: dict | None = None,
           hand_role: dict | None = None, prefix_twice: str | None = None) -> int:
    import numpy as np
    from auto_patch_v2.pipeline.build import displacement_by_role
    from auto_patch_v2.pipeline.shapes import joint_steps
    from auto_patch_v2.solve import Options
    from auto_patch_v2.solve import solve_design
    size: dict = {}
    _late = None
    if late_from is not None:
        with open(late_from, "rb") as _fh:
            _base = pickle.load(_fh)
        _late = {"base": {"pm": _base["pm"], "z": _base["z"],
                          "pin_yield": _base.get("pin_yield", ()),
                          "hard_conflict": _base.get("hard_conflict", ()),
                          # the rows standing under the base's levels (the
                          # car lots' stage carries them, #2114 round 2)
                          "cs": _base.get("cs")},
                 "solve_kw": {"options": Options(verbose=verbose), "size_out": size,
                              "method": method}}
        _base_hold = _base.get("hold_report")
        del _base
    prob = replay_problem(pkl, resume, drop, design_weights, chord_fill,
                          placement=placement, sites=sites, late=_late,
                          gap_free=gap_free, rule=rule, hand_role=hand_role,
                          prefix_twice=prefix_twice)
    if "prefix_twice" in prob:
        return 0
    if late_from is not None and _base_hold:
        # the last stage re-mints the HELD registry: the base solve's hold
        # report is carried over it, as ``pipeline/build`` does — without it
        # the late pass's sidecar loses ``platforms[].weld_widened`` and the
        # census prices the welded contacts with no allowance
        from auto_patch_v2.model.platform import install_hold_report
        install_hold_report(prob["pm"].registries.held, _base_hold)
    icao, airport, pm, law, cs = (prob["icao"], prob["airport"], prob["pm"],
                                  prob["law"], prob["cs"])
    cl, stage, counts, t0 = prob["cl"], prob["stage"], prob["counts"], prob["t0"]
    # THE JETWAY STRIP'S REGION (jetway-strip spec §1): the build's own
    # derivation (``pipeline/build.py``), so the replay solves the problem
    # the build solves
    from auto_patch_v2.airport.riders import rider_candidates
    from auto_patch_v2.constraints.jetway_strip import jetway_strips
    t = time.perf_counter()
    strips = jetway_strips(pm, law, airport, cs, rider_candidates(airport, law))
    print(f"[{icao}] jetway strip region (18t Q3) {time.perf_counter() - t:.2f} s: "
          + ", ".join(f"{k} {v}" for k, v in strips.counts.items()))
    t = time.perf_counter()
    # OWNER RULINGS 2026-09-27a (11): the build's own stage-2 rewrite (the
    # reach seed), bound the way ``pipeline/build.py`` binds it; a tree
    # that predates it solves without one
    _kw = {}
    _stage2: dict = {}
    try:
        from auto_patch_v2.constraints.road_ramp import reach_seed_rewrite

        def _rewrite(lv):
            lv1, bands, pref = dict(lv), [], {}
            try:
                from auto_patch_v2.constraints.door_pad import blend_release
                _door, bands, pref = blend_release(pm, law, airport, lv, cs)
                print(f"[{icao}] door-pad blend release: {_door}")
            except ImportError:                   # a tree that predates it
                pass
            cs2, rep2 = reach_seed_rewrite(pm, law, cs, lv1)
            try:
                from auto_patch_v2.constraints.deck_floor_follow import floor_follow_rewrite
                cs2, _s2 = floor_follow_rewrite(pm, cs2, lv1, prob.get("stage1"), law,
                                                getattr(airport, "road_bridges", ()) or ())
                rep2.update(_s2.stage_two(rep2))
                print(f"[{icao}] generated decks take the no-bridge airside (RULINGS "
                      f"2026-11-19s): {_s2.report}")
            except ImportError:                   # a tree that predates it
                pass
            try:
                # RULINGS 2026-12-04a/b: the build's group seat (``pipeline/build``)
                from auto_patch_v2.constraints import group_seat as _gs
                cs2, rep2[_gs.REPORT_KEY] = _gs.group_seat_rewrite(
                    pm, law, airport, cs2, lv1, rep2.get("stage2_free") or ())
                print(_gs.log_line(icao, rep2[_gs.REPORT_KEY]))
            except ImportError:                   # a tree that predates it
                pass
            if bands:
                cs2 = _dc.replace(cs2, bands=(*cs2.bands, *bands))
            rep2["preferred_z"] = pref
            _stage2["cs"] = cs2
            return cs2, rep2
        _kw["stage2_rewrite"] = _rewrite
    except ImportError:
        pass
    _tt2: dict = {}
    _stage1_seen: dict = {}
    try:
        # owner RULINGS 2026-10-15i (3): the build's taxi-trend second pass
        from auto_patch_v2.constraints.taxi_trend import stage_one_retarget
        _kw["trend_rewrite"] = (lambda pm_x, lv: stage_one_retarget(
            pm_x, law, airport, lv, _tt2))
    except ImportError:
        pass
    try:
        # issue #359: the build's follower pass (the lot follows its pad)
        from auto_patch_v2.pipeline.lot_follow import lot_follow_rewrite
        _kw["follow_rewrite"] = lambda cs_x, z: lot_follow_rewrite(pm, cs_x, z, law)
        # issue #517: the build's ceiling between two junctions held low
        from auto_patch_v2.constraints.taxi_trend import low_hold_retarget
        def _hold_rw(pm_x, lv):
            # issue #1899: the stage-1 levels pass 1b held and the trend
            # targets they were held against, kept for ``--rederive-from``
            _stage1_seen.update(levels=dict(lv), taxi_trend_z=dict(pm_x.taxi_trend_z))
            return low_hold_retarget(pm_x, law, lv, _tt2)
        _kw["hold_rewrite"] = _hold_rw
    except ImportError:
        pass
    try:
        # flat-pad spec v2 §1 / §2: the build's own hold binding
        from auto_patch_v2.constraints.no_step import hold_pass
        _kw["hold"] = hold_pass(pm, law, airport)
    except ImportError:
        pass
    if prob.get("stage1") is not None:
        _kw["stage1"] = prob["stage1"]          # #100 option (c)
    if late_from is not None:
        # spec §55 (4): the last stage ran inside the prelude, through the
        # build's own ``pipeline/late_stage.run_late_stage``
        sol, _lrep = prob["late"]["sol"], prob["late"]["rep"]
        rep, _late_fixed, _grep = _lrep["design"], dict(_lrep["fixed"]), _lrep["follow"]
        # verify and the sidecar read the full map's WHOLE set (the standing
        # rows are law inputs); ``--solved-out`` keeps the stage's own
        _cs_late, cs = cs, _lrep["cs_full"]
        _to_ll_g = airport.frame.transformers()[1]
        _seen: dict = {}
        for _c in sorted(_grep["conflicts"], key=lambda c: -c["gap_m"]):
            _k = (_c["upper"], _c["lower"])
            if _k in _seen:
                _seen[_k][1] += 1
                continue
            _seen[_k] = [_c, 1]
        for (_u, _l), (_c, _n) in list(_seen.items())[:40]:
            _la, _lo = _to_ll_g(*_c["xy"])
            print(f"    CONFLICT {_u} {_c['upper_m']:.2f} vs {_l} {_c['lower_m']:.2f} "
                  f"(short by {_c['gap_m']:.2f} m) at {_la:.7f},{_lo:.7f}; {_n} vertices")
    elif null_change is not None:
        # spec §61 (6) THE NULL-CHANGE CHECK (``tools/replay_null.py``): the
        # arm's own solve is traced pass by pass, and its twin — the same
        # arm plus N satisfied ceilings — is solved at the END of this run,
        # from a copy of the stage-1 problem taken BEFORE this solve
        import copy
        import replay_null as _null
        _null_in = {"pm": pm, "cs": cs, "stage1": copy.deepcopy(prob.get("stage1"))}
        with _null.PassTrace() as _null_trace:
            sol, rep = solve_design(pm, cs, law, Options(verbose=verbose), size_out=size,
                                    method=method, strips=strips, **_kw)
    else:
        with _solve_clocks() as _clk:
            sol, rep = solve_design(pm, cs, law, Options(verbose=verbose), size_out=size,
                                    method=method, strips=strips, **_kw)
        _say_solve_clocks(icao, _clk)
    # spec §3b: the solve's side channels are RECORD fields — the arm's own,
    # whatever an instrument re-solves later in this run
    hard_conflict = (_lrep["hard_conflict"] if late_from is not None
                     else rep.hard_conflict)
    try:                                   # #798 round 3 (D3): the build's own line
        from auto_patch_v2.constraints.door_pad import door_line_failures
        for _line in door_line_failures(hard_conflict, float(getattr(
                law.tables.structures.placement, "door_airside_give_m", 0.0))):
            print(f"[{icao}] {_line}")
    except ImportError:                    # a tree that predates it
        pass
    if late_from is None and prob.get("stage1") is not None:
        print(f"[{icao}] stage 1 map (#100 (c)): {rep.stages.get('stage1_map')}")
    if _tt2:
        print(f"[{icao}] taxi trend second pass (15i (3)): "
              f"{_tt2.get('extra_contacts', 0)} apron levels as contacts, "
              f"{_tt2.get('retarget_moved', 0)} targets moved (worst "
              f"{_tt2.get('retarget_worst_m', 0.0):.2f} m); hold "
              f"{_tt2.get('hold_passes')} passes, residual "
              f"{_tt2.get('hold_residual_m')} m"
              + (" (stalled)" if _tt2.get("hold_stalled") else "")
              + f"; {_tt2.get('low_hold_spans', 0)} span(s) between two low holds ("
                f"{_tt2.get('low_hold_refused', 0)} chain(s) smoothed less: past the "
                "no-step window), "
                f"{_tt2.get('low_hold_moved', 0)} targets ceiled "
                f"({_tt2.get('low_hold_beyond', 0)} past a span; worst "
                f"{_tt2.get('low_hold_worst_m', 0.0):.2f} m) over "
                f"{_tt2.get('low_hold_calls', 0)} stage-1 solve(s)")
        for _r in (_tt2.get("short_connectors") or ())[:20]:
            print(f"    SHORT CONNECTOR at {_r['ll'][0]:.7f},{_r['ll'][1]:.7f}: run "
                  f"{_r['run_m']:.1f} m, height {_r['height_m']:.2f} m needs "
                  f"{_r['grade_needed_pct']:.2f} % against {_r['grade_allowed_pct']:.2f} %")
    wall = round(time.perf_counter() - t, 1)
    # the rows stage 2 SOLVED are the ones --why-hard / --verify must read
    # (a seeded ramp ceiling read at its pre-seed value is a false row)
    cs = _stage2.get("cs", cs)
    # 27a (10): the ribbon yields where the solve released a join pin — the
    # build's own post-solve step, so an --emit arm publishes it too
    try:
        from auto_patch_v2.emit.road_join import with_pin_yield
        _kw_y = {}
        try:
            # joinyield128: the airside joins (never pinned) and the final z
            from auto_patch_v2.constraints.road_ramp import airside_joins
            _kw_y = {"withheld": airside_joins(pm, law), "z": sol.z or None}
        except ImportError:
            pass
        pm = with_pin_yield(pm, [*(prob["late"]["rep"]["pin_yield"] if late_from is not None
                                   else ()), *rep.pin_yield],
                            float(law.tables.emit.materiality.elevation_m),
                            **_kw_y)
        if pm.road_join_yield:
            _to_ll = airport.frame.transformers()[1]
            for _v, (_rib, _zp) in sorted(pm.road_join_yield.items()):
                _lat, _lon = _to_ll(*pm.vertices[_v].xy)
                print(f"[{icao}] JOIN YIELD (27a (10)): v{_v} at {_lat:.8f},{_lon:.8f} "
                      f"ribbon {_rib:.3f} -> patch {_zp:.3f} (excess {_zp - _rib:+.3f} m)")
    except (ImportError, AttributeError):
        pass
    # owner RULINGS 2026-10-26b: the thresholds the tile seam outranked —
    # the build's own post-solve recorder, so a replay names the yield too
    try:
        from auto_patch_v2.pipeline.emit_stage import with_threshold_yield
        pm = with_threshold_yield(icao, pm, law, airport, sol,
                                  [*(prob["late"]["rep"]["pin_yield"] if late_from is not None
                                     else ()), *rep.pin_yield], print)
    except (ImportError, AttributeError):
        pass
    try:
        # deck redesign §5 (b): the build's own post-solve deck levels
        from auto_patch_v2.pipeline.emit_stage import with_deck_levels
        pm = with_deck_levels(icao, pm, sol, print)
    except ImportError:
        pass
    print(f"[{icao}] {rep.jetway_strip.line()}")
    for _s in rep.jetway_strip.strips:
        print(f"    strip {_s['id']} pad {_s['pad_ref']} frontage resid "
              f"{_s.get('frontage_resid_m')} gated {_s.get('gated')} level {_s['level']} riders "
              f"{_s['riders']} vertices {_s['vertices']} max move {_s['moved_max_m']} m; "
              f"clamps {len(_s['clamps'])} worst "
              f"{max((abs(c[2]) for c in _s['clamps']), default=0.0)} m "
              f"{sorted({c[1] for c in _s['clamps']})}")
    print(f"[{icao}] solve (ONE pass, 08k): {wall:.1f} s status {sol.status.value}")
    # issue #359: the follower pass after stage 2 (the lot follows its pad)
    print(f"[{icao}] follower pass (#359): "
          f"{getattr(rep, 'follow_stage', None) or 'did not run (no lot follows)'}")
    print(f"[{icao}] resume {resume}; rows {cs.counts()}; dropped generators {drop or '-'}; "
          f"solve {wall:.1f} s status {sol.status.value}; {rep.line()}")
    print(f"[{icao}] LP size: {size}")
    # flat-pad spec v2 §1 / §2: pass 1a, the interval and the runway's flex
    _s1a = (getattr(rep, "stages", None) or {}).get("stage1a")
    if _s1a:
        print(f"[{icao}] PASS 1a (hold rows dropped): {_s1a}")
        print(f"[{icao}] stage 1 (pass 1b) wall {rep.stages['stage1'].get('wall_s')} s "
              f"= pass 1a {_s1a.get('wall_s')} s + interval {_s1a.get('interval_s')} s + pass 1b")
    # owner RULINGS 2026-11-02a (4): stage 0 (the runway first) and its bend
    _s0 = (getattr(rep, "stages", None) or {}).get("stage0")
    if _s0:
        print(f"[{icao}] STAGE 0 (runway first): {_s0}")
    for _f in getattr(rep, "runway_flex", None) or ():
        print(f"[{icao}] RUNWAY FLEX {_f}")
    n_shapes = len({v for v in pm.shape_of_vertex.values() if v >= 0})
    by_shape: dict[int, int] = {}
    for v in pm.shape_of_vertex.values():
        by_shape[v] = by_shape.get(v, 0) + 1
    print(f"[{icao}] shapes (08k): {n_shapes} over {len(pm.shape_of_vertex)} vertices; joints "
          f"{len(pm.shape_joints)} ({sum(1 for j in pm.shape_joints if j.gap)} gap); largest by vertices "
          f"{sorted(by_shape.items(), key=lambda kv: -kv[1])[:6]}")
    result = {"icao": icao, "resume": resume, "drop": drop, "status": sol.status.value,
              "solve_wall_s": wall, "passes": 1,
              "shapes": n_shapes, "shape_vertices": len(pm.shape_of_vertex),
              "shapes_by_vertices": sorted(by_shape.items(), key=lambda kv: -kv[1])[:12],
              "stage_wall_s": round(time.perf_counter() - t0 - wall, 1),
              "design": rep.as_dict(), "counts": {k: v for k, v in counts.items()
                                               if not k.startswith("joint_dropped")},
              "joint_dropped": {k[14:]: v for k, v in counts.items() if k.startswith("joint_dropped.")}}
    if sol.status.value in ("optimal", "feasible"):
        z = np.asarray(sol.z, float)
        result["runways"] = runway_read(pm, law, airport, z)
        for r in result["runways"]:
            print(f"    {r['runway']}: bow {r['bow_m']:+.2f} at s={r['bow_station_m']}  ridge min "
                  f"{r['ridge_min_z']:.2f} at s={r['ridge_min_station_m']}  z-DEM mean "
                  f"{r['z_dem_mean']:+.2f} min {r['z_dem_min']:+.2f} max {r['z_dem_max']:+.2f}")
        moved = displacement_by_role(pm, law, sol)
        result["off_dem_by_role"] = moved
        print("    off-DEM by role (max |z-DEM| m, over 0.5 m / vertices): " + ", ".join(
            f"{k} {v['max_m']:.2f} ({v['over']}/{v['vertices']})" for k, v in moved.items()))
        js = joint_steps(pm, law, stage, z)
        worst = sorted(js["contours"], key=lambda c: -c["step_m"])[:10]
        result["joints"] = {"count": len(js["contours"]), "gap": sum(1 for c in js["contours"] if c["gap"]),
                            "max_step_m": max((c["step_m"] for c in js["contours"]), default=0.0),
                            "worst": worst, "roads": js["roads"][:10]}
        print(f"    joints (08k): {result['joints']['count']} ({result['joints']['gap']} gap), max step "
              f"{result['joints']['max_step_m']:.2f} m; worst "
              f"{[(c['id'], c['step_m'], c['shapes'], 'gap' if c['gap'] else 'contour') for c in worst]}")
        if js["roads"]:
            print(f"    road steps: {[(r['face'], r['ref'], r['step_m']) for r in js['roads'][:8]]}")
        result["road_ramps"] = js.get("ramps", [])
        if js.get("ramps"):
            print(f"    road ramps (08r-2): {len(js['ramps'])}; steepest "
                  f"{[(r['face'], r['ref'], r['dz_m'], r['length_m'], round(100 * r['grade'], 2)) for r in js['ramps'][:8]]}; "
                  f"too short {[(r['face'], r['ref']) for r in js['ramps'] if r['too_short']]}")
        if sites:
            result["sites"] = _site_read(pm, airport, z, sites, site_radius_m)
            for srec in result["sites"]:
                print(f"    site {srec['lat']:.6f},{srec['lon']:.6f}: {srec['vertices']} vertices within {site_radius_m:g} m, "
                      f"z-DEM mean {srec['z_dem_mean']} min {srec['z_dem_min']} max {srec['z_dem_max']} "
                      f"roles {srec['roles']} shapes {srec['shapes']} max step over a short edge {srec['max_step_m']} m")
        if verify:
            # THE VERIFY CENSUS on the solved surface (the build's own reader,
            # ``pipeline/build.py``): the rows per family and the DEFECT
            # families the app's driver gates on
            from auto_patch_v2.constraints.roads import road_law_caps
            from auto_patch_v2.emit.graded import graded_surface
            from auto_patch_v2.pipeline.publication import lifted_caps, publication
            from auto_patch_v2.verify import census as run_census
            from auto_patch_v2.verify.census import (DEFECT_KEYS, defect_gate,
                                                      under_floor_text)
            t = time.perf_counter()
            surf = graded_surface(pm, law, sol, airport.frame.origin, airport.frame.crs,
                                  {"law_ruleset": law.ruleset_key, "pack": airport.pack.name})
            vrows = run_census(surf, law, publication(pm, law, airport, sol.z, cs,
                                                      strips=strips,
                                                      strip_rep=rep.jetway_strip,
                                                      hard_conflict=hard_conflict,
                                                      runway_flex=rep.runway_flex),
                               road_law_caps(pm, law, airport),
                               # the build's own reader passes the lifts
                               # (``pipeline/verify_stage``; spec 2068 A3 R5)
                               lifted_caps(pm, law))
            summary = {k: len(v) for k, v in vrows.items() if v}
            # ONE READING OF THE GATE (RULINGS 2026-09-14bx): the same
            # ``defect_gate`` the build and the app driver use — a row under
            # the materiality floor is a census violation, never an abort
            _defects, _under = defect_gate(law, vrows)
            result["verify"] = {"by_family": summary, "defects": _defects,
                                "defects_under_floor": _under,
                                # every row, for ``--json`` (an A/B reads WHERE
                                # a family moved, not only how many)
                                "rows": {k: list(v) for k, v in vrows.items() if v}}
            print(f"    verify {time.perf_counter() - t:.1f} s: {sum(summary.values())} rows  "
                  + ", ".join(f"{k} {n}" for k, n in sorted(summary.items())))
            print(f"    verify DEFECT families ({', '.join(DEFECT_KEYS)}): "
                  + (", ".join(f"{k} {n}" for k, n in result["verify"]["defects"].items())
                     or "ALL ZERO"))
            if _under:
                print(f"      {under_floor_text(_under)} — a census violation, "
                      "not an abort (RULINGS 2026-09-14bx)")
            for k in DEFECT_KEYS:
                for r in (vrows.get(k) or [])[:6]:
                    print(f"      {k}: {r}")
            result["verify"]["defect_rows"] = {k: (vrows.get(k) or [])[:20] for k in DEFECT_KEYS}
            # EVERY family's rows (capped), so a --json arm can be read by
            # site without a second census (lane ``nlwf``)
            result["verify"]["rows"] = {k: v[:200] for k, v in vrows.items() if v}
        # flat-pad spec v2 P21: the instruments re-assemble the problem pass
        # 1b SOLVED — the hold's rows as derived (datum / runway Bands, the
        # residual holds priced) on the map the fronting set is published on
        _hp = _kw.get("hold")
        _s1 = prob.get("stage1")
        cs_w = (_s1.apply_full(cs) if _s1 is not None
                else _hp.apply(cs) if _hp is not None else cs)
        pm_w = (_s1.planar_of_full(pm) if _s1 is not None
                else _hp.planar_of(pm) if _hp is not None else pm)
        if late_from is not None:
            # spec §53 (18): the LAST STAGE's own set (rows with no unknown
            # dropped, the follow rows added) is what a later why re-solves,
            # with the earlier stages' levels as constants (``late_fixed``)
            cs_w = _cs_late
        if solved_out is not None:
            # the solved set (pm, stage, rows, z) for a later ``--why-from``
            # (the duals solve is a second full LP; kept out of the timed arm)
            with solved_out.open("wb") as fh:
                # issues #208 / #224: the module registries travel with the
                # SOLVED pickle too — the emit half (``--bank-from``) reads
                # ``PLATFORMS`` / ``TERRACES`` through ``pipeline/
                # publication``, and the instruments re-solve under
                # ``hold_pass``, which reads ``HELD``.  Collected after the
                # solve, where they are still the arm's own.
                pickle.dump({"icao": icao, "airport": airport, "law_icao": icao, "pm": pm_w,
                             "cs": cs_w, "z": z,
                             "pin_yield": list(getattr(rep, "pin_yield", ()) or ()),
                             "hard_conflict": [dict(r) for r in hard_conflict],
                             # #798 round 3: stage 2's own Bands (the door
                             # pads' airside give), for tools/door_line_read.py
                             "stage2_bands": list(getattr(_stage2.get("cs"), "bands", ())),
                             "hold_report": _hold_report_now(pm_w),
                             # issue #1899: read by --rederive-from
                             "stage1_levels": _stage1_seen.get("levels"),
                             "stage1_taxi_trend_z": _stage1_seen.get("taxi_trend_z"),
                             # the generated decks' tops as published
                             # (RULINGS 2026-11-19s (1)): tools/deck_carve_bars
                             # reads the clearance under them
                             "generated_tops": (rep.reach_seed or {}).get("generated_tops"),
                             **({"late_fixed": dict(_late_fixed),
                                 "late_cut": _lrep["cut"],
                                 "late_stage": _lrep["stage"],
                                 # §55 (2) 5: the bounds of another group's
                                 # ring the follow rows refused (the reader
                                 # classes a miss there DECLARED)
                                 "late_declared": list(_lrep["follow"].get("declared", ())),
                                 "late_wall_s": _lrep["wall_s"]}
                                if late_from is not None else {}),
                             _capture_state().CAPTURE_STATE_KEY:
                                 _capture_state().collect(pm_w.registries),
                             # #100 option (c): the map + set stage 1 SOLVED
                             # (the ribbon-free one) and its registries, which
                             # --stage1-dump reads in place of pm / cs
                             **({"pm_s1": _s1.hold.planar_of(_s1.pm),
                                 "cs_s1": _s1.hold.apply(_s1.cs),
                                 "capture_state_s1": _s1.state}
                                if _s1 is not None else {}),
                             # issue #156: the overlay survives the hand-off
                             CAPTURE_OVERLAY_KEY: prob.get(CAPTURE_OVERLAY_KEY)}, fh)
        if why_hard_limit is not None:
            result["why_hard"] = why_hard(icao, pm_w, law, cs_w, z, why_hard_limit,
                                          stage=why_hard_stage)
        if why_hump is not None:
            result["why_hump"] = _why_hump(icao, pm_w, law, airport, cs_w, z, *why_hump)
        if z_out is not None:
            np.save(z_out, z)
        if emit_dir is not None:
            result.update(emit_patch(icao, pm, law, airport, cs, sol, emit_dir,
                                     strips=strips, strip_rep=rep.jetway_strip,
                                     late_cut=(prob["late"]["rep"]["cut"]
                                               if late_from is not None else None),
                                     late_stage=(prob["late"]["rep"]["stage"]
                                                 if late_from is not None else None),
                                     cells=cl.cells, hard_conflict=hard_conflict,
                                     runway_flex=rep.runway_flex,
                                     agp_report=(rep.reach_seed or {}).get("agp_level"),
                                     generated_tops=(rep.reach_seed or {}).get("generated_tops"),
                                     group_seats=((rep.reach_seed or {}).get("group_seat")
                                                  or {}).get("seats"),
                                     objects=prob.get("objects"), rebake_plan=rebake_plan,
                                     car_lot_terraces=(
                                         (prob["late"]["rep"].get("car_lots") or {})
                                         .get("follow", {}).get("terraces")
                                         if late_from is not None else None)))
    if emit_dir is not None or verify:
        # object-placement spec §18 (6): the seat per wall / pit placement,
        # as the build's rebake plan publishes it (``authored_seats``)
        from auto_patch_v2.pipeline.authored_seats import seat_lines, seat_records
        seats = seat_records(pm, law)
        result["authored_seats"] = [seats[k] for k in sorted(seats)]
        # the basin records exactly as the build's report publishes them
        # (``pipeline/build``: rim ``ring``, object ``region``, notes) —
        # the per-pit read a structure change is measured on
        result["basins"] = [_dc.asdict(b) for b in pm.basins]
        for ln in seat_lines(seats.values(), pad=f"[{icao}] "):
            print(ln)
    if null_change is not None and late_from is None:
        result["null_change"] = _null_twin(_null, _null_in, _null_trace, sol, rep, law,
                                           strips, null_change, method, verbose)
        print(f"[{icao}] {_null.null_line(result['null_change'])}")
    if json_out is not None:
        json_out.write_text(json.dumps(result, indent=1, default=str))
    return 0


def _null_twin(_null, held: dict, trace, sol, rep, law, strips, n: int, method: str,
               verbose: bool) -> dict:
    """spec §61 (6): the replay arm's NULL TWIN — ``held``'s problem (the
    map, the set and the stage-1 problem as they stood before the arm's
    solve) solved again with ``n`` satisfied ceilings on the set stage 1
    solves, bound the way :func:`replay` binds the build's own solve."""
    from auto_patch_v2.constraints.no_step import hold_pass
    from auto_patch_v2.constraints.road_ramp import reach_seed_rewrite
    from auto_patch_v2.solve import Options, solve_design
    pm, cs, s1 = held["pm"], held["cs"], held["stage1"]

    def run(bands: tuple):
        kw: dict = {"hold": hold_pass(pm, law)}
        cs_x = cs
        if s1 is not None:
            s1.cs = _null.with_bands(s1.cs, bands)
            kw["stage1"] = s1
        else:
            cs_x = _null.with_bands(cs, bands)
        def _s2(lv, cs_x=cs_x):
            from auto_patch_v2.constraints.deck_floor_follow import floor_follow_rewrite
            cs2, rep2 = reach_seed_rewrite(pm, law, cs_x, lv)
            cs2, _s2 = floor_follow_rewrite(pm, cs2, lv, s1, law)
            rep2.update(_s2.stage_two(rep2))
            return cs2, rep2
        kw["stage2_rewrite"] = _s2
        from auto_patch_v2.constraints.taxi_trend import (
            low_hold_retarget,
            stage_one_retarget,
        )
        kw["trend_rewrite"] = lambda pm_x, lv: stage_one_retarget(pm_x, law, None, lv)
        kw["hold_rewrite"] = lambda pm_x, lv: low_hold_retarget(pm_x, law, lv)
        return solve_design(pm, cs_x, law, Options(verbose=verbose), method=method,
                            strips=strips, **kw)
    t = time.perf_counter()
    res = _null.null_change(run, s1.pm if s1 is not None else pm, law, n=n,
                            first=(trace, sol, rep))
    res["wall_s"] = round(time.perf_counter() - t, 1)
    return res


def _solve_clocks():
    """The build's stage-solve clock collector (#2206 6a, ``model/clocks``);
    a tree that predates it collects nothing."""
    try:
        from auto_patch_v2.model.clocks import collecting
    except ImportError:
        import contextlib
        return contextlib.nullcontext([])
    return collecting()


def _say_solve_clocks(icao: str, recs: list) -> None:
    """One line per stage-solve label: solves, widest columns, the parts."""
    if not recs:
        return
    from auto_patch_v2.model.clocks import PARTS, summary
    for label, s in summary(recs).items():
        print(f"[{icao}] solve clock {label}: {s['solves']} solve(s), {s['columns']} columns, "
              + ", ".join(f"{p[:-2]} {s[p]:.2f}" for p in PARTS) + f", total {s['total_s']:.2f} s")


def _design_value(v: str):
    """One ``--design-weight TERM=V`` value.  Every ``[design]`` term was a
    NUMBER until §20c added ``solver = "fixed_point" | "qp"`` (RULINGS
    2026-09-14bw), so a value that does not parse as a float is passed to
    ``dataclasses.replace`` as the string it is — which is how an arm says
    ``--design-weight solver=qp``."""
    try:
        return float(v)
    except ValueError:
        return v.strip()


def pool_budget(workers: int | None = None) -> int:
    """``--workers N``: pin the work-pool budget of this replay
    (``auto_patch_v2/airport/pool.configure``; 1 = every stage on one core)
    and return the budget in force — the derived one when ``workers`` is
    ``None``.  A worker count changes seconds, never a product."""
    from auto_patch_v2.airport import pool as _pool
    if workers is not None:
        _pool.configure(workers)
    return _pool.budget()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--capture", metavar="ICAO")
    ap.add_argument(DATA_OVERLAY_FLAG, dest="data_overlay", default=None,
                    metavar="DIR",
                    help="issue #156: a LANE-LOCAL data overlay for the "
                         "capture — a data root whose "
                         f"{'/'.join(OVERLAY_DIRS)} take precedence over the "
                         "shared corpus's; every other input stays shared.  "
                         "An Elevation_data overlay is read through a lane-local "
                         "VIEW (tmp/data_overlay_views/: overlay files win, the "
                         "rest links to the shared corpus) that the core and the "
                         "loader both read, so one corpus is read (RULINGS "
                         "e9daef5).  Its files are hashed; a replay off a STALE "
                         "overlay refuses by file name.  DECLARED "
                         "and RECORDED in the capture, so an overlay capture "
                         "can never be mistaken for a shared-corpus one; "
                         "authorises no write.  NOT --corpus snapshot:DIR, "
                         "which is a manifest-verified snapshot REPLACING "
                         f"the corpus.  Env default: {DATA_OVERLAY_ENV}")
    ap.add_argument("--mod-cache-root", metavar="DIR",
                    help="Airport_mod_cache root for the capture (the harness's "
                         "lane-local copy-on-write overlay); default: the engine "
                         "tree's mount")
    ap.add_argument("--placement", action="append", default=[], metavar="KEY=V",
                    help="CAPTURE ARM: override one [placement] law key for this "
                         "capture (repeat).  The §16g (10) pad keys are read in "
                         "classify/planar — upstream of the capture — so a replay "
                         "override cannot arm them; e.g. "
                         "--placement pad_from_cluster=true "
                         "--placement pad_airside_clip=true")
    ap.add_argument("--cifp-dir", default=None, metavar="DIR",
                    help="CAPTURE ARM: read CIFP from DIR instead of the cfg's "
                         "cifp_data_path (an EMPTY dir = the no-CIFP airport, "
                         "issue #129); never write the real install")
    ap.add_argument("--rule", action="append", default=[], metavar="SECTION.KEY=V",
                    help="CAPTURE ARM: override one classify/rules.toml key for "
                         "this capture (repeat).  A CLASSIFY key is read upstream "
                         "of the capture, so a matched pair on one is two captures "
                         "\u2014 this makes the arm one command-line variable instead "
                         "of an edit to the shipped toml; e.g. "
                         "--rule corridor.runway_shoulder_band=false.  With "
                         "--replay --from classify it arms the re-run classify "
                         "stage (e.g. --rule corridor.taxi_shoulder=false)")
    ap.add_argument("--stage-cache", action="store_true",
                    help="with --capture: serve the front-half stages (classify, planar, "
                         "flat_site, road_profile, shapes) from the v2 stage cache and "
                         "WRITE the ones that miss (issue #844)")
    ap.add_argument("--replay-cache", metavar="ICAO",
                    help="replay --from constraints with no pickle: load and the pack "
                         "stage run, the front half is served from the stage cache "
                         "READ-ONLY (a miss is computed, never written; issue #844)")
    ap.add_argument("--why-miss", action="store_true",
                    help="with --stage-cache / --replay-cache: per record of a stage that "
                         "did not hit, the first recipe field that differs from the key")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--reclassify", type=Path, metavar="PKL",
                    help="DRY \u00a740 SHOULDER-BAND READ off a registered capture: "
                         "re-run the CLASSIFY stage alone over the capture's own "
                         "Airport on the current tree, with --rule as the only "
                         "variable, and print the band table (shoulder m2, the "
                         "remainder by earned role, the worst lateral offset and "
                         "the vertices beyond the band).  Prices no law and counts "
                         "no defects.")
    ap.add_argument("--roles-out", type=Path, metavar="PATH",
                    help="with --reclassify: dump this tree's cells (role, ref, "
                         "ring, evidence) for a later --roles-against (#2134)")
    ap.add_argument("--roles-against", type=Path, metavar="PATH",
                    help="with --reclassify: the ROLE-FLIP CENSUS -- read a "
                         "--roles-out dump of the base tree against this run: "
                         "apron area that left apron, by new role and by base "
                         "minting rule, the largest flips with lat, lon, the "
                         "cells that became apron (tools/role_flips.py)")
    ap.add_argument("--flip-role", default="apron", metavar="ROLE",
                    help="with --roles-against: the role whose flips are "
                         "tabled (default apron; parking_lot for the lot-"
                         "evidence census, #2283)")
    ap.add_argument("--protect", action="append", default=[], metavar="REF",
                    help="with --roles-against: a ref that must stay apron "
                         "(an owner-ruled apron); any flip of it is printed")
    ap.add_argument("--replay", type=Path, metavar="PKL")
    ap.add_argument("--prefix-twice", choices=("off",), default=None,
                    help="#2206: with --from classify, run the build's prefix on the base "
                         "classification then the whole one in one process (no front memo: "
                         "deleted in step 1); print the clocks and the "
                         "late map's digest, and solve nothing (tools/prefix_twice_arm.py)")
    ap.add_argument("--from", dest="resume",
                    choices=("constraints", "shapes", "planar", "classify"),
                    default="constraints")
    ap.add_argument("--drop-generator", action="append", default=[])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--z-out", type=Path)
    ap.add_argument("--design-weight", action="append", default=[], metavar="TERM=V",
                    help="MEASUREMENT ARM: override an emit.toml [design] weight for this "
                         "replay only (never a build); TERM in law/design_schema.DESIGN_TERMS")
    ap.add_argument("--null-change", type=int, nargs="?", const=30, default=None,
                    metavar="N",
                    help="spec §61 (6) THE STABILITY CHECK on a --replay run: solve "
                         "the arm, then the same arm plus N (default 30) Band "
                         "ceilings 0.05 m ABOVE the first answer's own pass-1a/1b "
                         "levels (apron / taxi-family vertices, fixed seed), and "
                         "print ONE line: NULL-CHANGE pass1a a/b/c pass1b a/b/c "
                         "stage2 a/b/c (movers > 0.02 / > 0.3 / worst m; bar 20 / 0; "
                         "promoted n=n, lp relaxed n=n); --json carries it under "
                         "null_change.  One extra solve; measures no law")
    ap.add_argument("--design-verbose", action="store_true",
                    help="print the design solve's objective per active-set round")
    ap.add_argument("--method", default="normal", choices=("normal", "cg", "lsqr"),
                    help="the design solve's linear solver (solve/design.METHODS)")
    ap.add_argument("--shape-dump", type=Path, metavar="OUT.json",
                    help="with --pad-read: write every labelled vertex's 08k shape by "
                         "canonical lat/lon and the joints (the shape read two arms "
                         "diff by identity; #100 round 4)")
    ap.add_argument("--pad-read", action="store_true",
                    help="DRY: with --from classify/planar, re-run the stage, print "
                         "the PAD READ (pad/airside arrangement counters, building vs "
                         "airside area, weld population, pad_cluster_mismatch, the "
                         "pad ref under each --site) and stop before the solve")
    ap.add_argument("--workers", type=int, default=None, metavar="N",
                    help="pin the work-pool budget of this replay (1 = one core; "
                         "default: every core) — the serial / pooled arms of one "
                         "capture; the planar stage's seconds are printed with it")
    ap.add_argument("--rim-diagnostics", action="store_true",
                    help="DRY: with --from classify/planar, re-run the stage WITH the "
                         "basins' rim readings (04i rule 3 open stations; §24 (1) (a) "
                         "rim vs the shells' at-grade geometry — notes a build no longer "
                         "makes, RULINGS 2026-10-04x (2)), print one RIM line per "
                         "reading and stop before the solve")
    ap.add_argument("--site", action="append", default=[], metavar="LAT,LON",
                    help="report z - DEM on the vertices within --site-radius of the point")
    ap.add_argument("--site-radius", type=float, default=12.0, metavar="M",
                    help="the --site horizon in metres (default 12; the owner's step horizon is 60)")
    ap.add_argument("--emit", type=Path, metavar="DIR", help="write the patch of the solved surface")
    ap.add_argument("--rebake-plan", action="store_true",
                    help="with --emit: also write the object stage's plan "
                         "(o4_v2_rebake_<ICAO>.json, rebake_plan.plan over the capture's load "
                         "partition) for tools/v2_rebake_replay.py plan (#2120 R2)")
    ap.add_argument("--verify", action="store_true",
                    help="run the v2 verify census on the solved surface and print the rows "
                         "per family and the DEFECT families (the app's gate)")
    ap.add_argument("--chord-fill", nargs="+", default=[], metavar="ROLE",
                    help="experiment arm (08g-2): these roles' vertices within the strip take the "
                         "crown-plane chord as their fit target (constraints.runway_chord fill_roles)")
    ap.add_argument("--late-from", type=Path, metavar="PKL",
                    help="spec \u00a753 (9) THE LAST STAGE: a --solved-out pickle of the "
                         "SAME airport without its gap pieces (the base solve); every "
                         "vertex it carries is fixed at its level and only the gap "
                         "pieces and the ribbons along them are solved")
    ap.add_argument("--no-bridge", action="store_true",
                    help="RULINGS 2026-11-19s MEASUREMENT ARM (planar/deck_airside."
                         "no_bridge_arm): the full map withholds its generated decks "
                         "too -- the whole replay is the no-bridge solve the 19s bar "
                         "(airside movers <= 0.05 m) is read against.  Never a build")
    ap.add_argument("--gap-free", action="store_true",
                    help="spec \u00a755 (4) THE BASE MAP: drop the \u00a753 gap pieces from the "
                         "classification before the map is built, as the build does "
                         "(pipeline/stage_one_map.gap_free; a piece classed apron, "
                         "\u00a759, stays) \u2014 with --solved-out, the base a --late-from "
                         "run reads.  Needs --from classify or --from planar")
    ap.add_argument("--hand-role", action="append", default=[], metavar="SRC=ROLE",
                    help="lane lkbna15 ARM (tools/role_arm.py): re-role the cells of "
                         "pavement source SRC that are outside the taxi family to ROLE "
                         "(a #1697 choosable role) before the map is built; repeat. "
                         "Needs --from classify or --from planar")
    ap.add_argument("--solved-out", type=Path, metavar="PKL",
                    help="pickle the solved set for --why-from; with --pad-read, the "
                         "UNSOLVED planar map (z = the DEM at each vertex) for the map-only "
                         "readers (tools/deck_probe.py --span-clean)")
    ap.add_argument("--why-from", type=Path, metavar="PKL",
                    help="run --why-hump on a --solved-out pickle (no re-solve of the arm)")
    ap.add_argument("--why-vertex", type=int, help="why on this vertex id instead of --why-hump")
    ap.add_argument("--why-at", metavar="LAT,LON",
                    help="why on the WORST vertex (max |z - DEM|) within --site-radius "
                         "of this coordinate — the owner's own frame for naming a site, "
                         "so a report does not have to translate a coordinate into a "
                         "vertex id by hand (lane v2roadcap2)")


    ap.add_argument("--why-hard", nargs="?", type=int, const=40, default=None, metavar="N",
                    help="list EVERY violated hard row of the solved surface (spec §32 (4)): "
                         "generator, ruling, demanded vs allowed metres, and per vertex the "
                         "id, coefficient, z, DEM, lat/lon and roles; N caps the printed rows "
                         "(default 40, the counts and the JSON cover them all).  Works on a "
                         "--replay arm and on a --why-from PKL")
    ap.add_argument("--why-hard-stage", type=int, default=None, metavar="N",
                    help="read §20b STAGE N's own hard set instead of the full "
                         "problem's (N=1: the AIRSIDE problem alone, the set "
                         "RULINGS 13y (B)/13ab/14as call unsettled)")
    ap.add_argument("--why-relax", nargs="+", default=[], metavar="FAMILY",
                    help="relax-one-family arms (v2_why_solve family labels) over the hump's ridge vertices")
    ap.add_argument("--why-hump", nargs=3, metavar=("RUNWAY", "S0", "S1"),
                    help="why on the highest ridge vertex above the chord in stations S0..S1")
    ap.add_argument("--bank-from", type=Path, metavar="PKL",
                    help="replay the EMIT HALF (terrain edges + patch) off a "
                         "--solved-out pickle, without re-paying the solve")
    ap.add_argument("--allow-degraded-dem", action="store_true",
                    help="--capture: accept a cold or degraded production DEM frame "
                         "knowingly (the harness flag's meaning; authorises no write)")
    ap.add_argument("--no-imagery", action="store_true",
                    help="--capture: the #1359 witness's OFF arm — no airport photos "
                         "(every imagery vote abstains)")
    ap.add_argument("--imagery-paths", default="", metavar="PATHS.json",
                    help="--capture: the airport photos (a JSON list of paths) an "
                         "app build passed, so an imagery-decided read reproduces")
    ap.add_argument("--witness", action="store_true",
                    help="#1359: the terrain witness on a --replay capture (dry read): every "
                         "Q1/Q4/Q5 vote, scored with --witness-labels (tools/v2_witness.py)")
    ap.add_argument("--witness-labels", type=Path, metavar="LABELS.json", default=None)
    ap.add_argument("--imagery-dir", action="append", default=[], metavar="TILE_DIR",
                    help="--witness: a built ortho tile folder to read the textures from")
    ap.add_argument("--probe-site", metavar="LAT,LON",
                    help="§20a/§20c THE STABILITY PROBE off a --solved-out "
                         "pickle (--why-from): one extra ceiling row --probe-drop "
                         "under the base surface at the vertex nearest this point, "
                         "re-solved, the moved set binned by distance")
    ap.add_argument("--probe-drop", type=float, default=0.30, metavar="M",
                    help="the probe's ceiling, metres under the base surface (default 0.30)")
    ap.add_argument("--stage1-dump", type=Path, metavar="OUT.json.gz",
                    help="§20b (3) THE STAGE-1 POPULATION off a --solved-out "
                         "pickle (--why-from): stage_split + assemble, with every "
                         "row, column, sheet face and triangle keyed canonically "
                         "(11-dp lat/lon), written gzipped.  Solves nothing; "
                         "--drop-generator and --design-weight apply")
    ap.add_argument("--rederive-from", type=Path, metavar="PKL",
                    help="issue #1899: re-run low_hold_retarget and "
                         "taxi_route_yield.derive alone off a --solved-out "
                         "pickle's stage-1 levels (seconds, no solve); "
                         "--design-weight applies (tools/replay_rederive.py)")
    ap.add_argument("--stage1-diff", nargs=2, type=Path, metavar=("A.json.gz", "B.json.gz"),
                    help="§20b (3) (4) THE DECOMPOSITION: diff two --stage1-dump "
                         "arms by identity — rows removed / added, columns, sheet "
                         "faces and triangles — and with --movers attribute an "
                         "airside_value_delta --json's movers to the class of "
                         "stage-1 change each stands on")
    ap.add_argument("--movers", type=Path, metavar="AVD.json",
                    help="an airside_value_delta --json dump for --stage1-diff")
    ap.add_argument("--probe-arm", action="append", default=[], metavar="TERM=V",
                    help="one probe ARM as a [design] override; repeat for a "
                         "matched pair (e.g. --probe-arm solver=fixed_point "
                         "--probe-arm solver=qp).  Default: the shipped law alone")
    a = ap.parse_args()
    # the speed cuts' kill switches (#2206), as the build reads them
    from auto_patch.engine_v2 import speed_cuts_off
    from auto_patch_v2.model import speed_cuts as _cuts
    _cuts.install(speed_cuts_off())
    # THE ARM TABLE (issue #321, ``tools/replay_arms.py``): every arm flag
    # either takes effect in this run and is NAMED, or the run REFUSES —
    # before any pickle is read.  A flag a mode never reads was dropped in
    # silence and the unarmed result reported under the arm's name.
    _tools_dir = str(ROOT / "tools")
    if _tools_dir not in sys.path:
        sys.path.insert(0, _tools_dir)
    import replay_arms as _arms
    if a.stage_cache and not a.capture:
        ap.error("--stage-cache writes the front half of a --capture; a replay is "
                 "served read-only with --replay-cache ICAO")
    if a.prefix_twice and not (a.replay and a.resume in ("classify", "planar")):
        ap.error("--prefix-twice re-runs the build's prefix from the planar stage: "
                 "with --replay PKL --from classify|planar")
    if a.why_miss and not (a.stage_cache or a.replay_cache):
        ap.error("--why-miss reads the stage cache: with --capture ... --stage-cache "
                 "or --replay-cache ICAO")
    if a.replay_cache and (a.replay or a.capture or a.resume != "constraints"):
        ap.error("--replay-cache ICAO is a --from constraints replay served from the "
                 "stage cache: not with --replay PKL, --capture or another --from")
    if a.capture or a.replay or a.replay_cache or a.why_from or a.reclassify \
            or a.bank_from or a.stage1_diff:
        _arm_lines = _arms.arm_gate(_arms.context_of(a), _arms.given_arms(a))
        if _arms.context_of(a) == "capture":
            # issue #420: an overlay the capture cannot take REFUSES before
            # its ``CAPTURE ARM --data-overlay`` line is printed — a refused
            # arm is never announced as taking effect
            _why_not = overlay_refusal(capture_dem_inputs(),
                                       resolve_data_overlay(a.data_overlay))
            if _why_not:
                raise SystemExit(_why_not)
        for _ln in _arm_lines:
            print(_ln)
    if a.workers is not None:
        print(f"REPLAY ARM [pool] --workers {a.workers}: budget {pool_budget(a.workers)}")
    if os.environ.get("O4_FRAME_ENTRY_DUMP"):
        # §51 (5) T2's offender dump: v2 reads no environment, the ENTRY arms it
        from auto_patch_v2.airport import frame_entry as _frame_entry
        _frame_entry.set_offender_dump_dir(os.environ["O4_FRAME_ENTRY_DUMP"])
    if a.null_change is not None and (
            not a.replay or a.null_change < 1 or a.late_from or a.pad_read
            or a.rim_diagnostics or a.stage1_dump or a.stage1_diff or a.why_from
            or a.capture or a.bank_from or a.reclassify or a.probe_site):
        ap.error("--null-change [N >= 1] twins a full --replay PKL solve: not with "
                 "--late-from (the last stage alone), a dry read (--pad-read, "
                 "--rim-diagnostics, --stage1-dump) or any other mode")
    # owner 2026-11-25: the job takes its memory on the machine ledger
    # before it loads anything (O4_Machine_Jobs; one line a minute while
    # it waits, released at exit however it exits).
    import O4_Machine_Jobs as _jobs
    with _jobs.admit(*_job_of(a)):
        return _dispatch(a, ap)


def _job_of(a) -> tuple[str, str]:
    """``(kind, airport)`` of this run for the machine gate: a capture, or
    a replay of a pickle (the airport is its file name's stem)."""
    if a.capture:
        return "capture", a.capture
    if a.replay_cache:
        return "replay", a.replay_cache
    src = a.replay or a.why_from or a.bank_from or a.rederive_from or a.reclassify
    stem = Path(src).stem.split("_")[0].split(".")[0] if src else ""
    # #2307: the stage a replay starts from is what it re-runs — its own
    # peak record (O4_Machine_Jobs falls back to the airport's, then the kind's)
    stage = getattr(a, "resume", None)
    return "replay", "%s@%s" % (stem, stage) if stem and stage else stem


def _dispatch(a, ap) -> int:
    """``main``'s run, once its arguments are checked and the machine
    admitted it."""
    if a.rederive_from:
        from replay_rederive import rederive
        return rederive(a.rederive_from, {k.strip(): _design_value(v) for k, v in
                                          (it.split("=") for it in a.design_weight)},
                        a.json, install=install_capture_state)
    if a.stage1_diff:
        return stage1_diff(a.stage1_diff[0], a.stage1_diff[1], a.movers, a.json)
    if a.stage1_dump:
        if not (a.why_from or a.replay):
            ap.error("--stage1-dump needs --why-from PKL (a --solved-out pickle) "
                     "or --replay PKL (a capture, whose generators are re-run "
                     "under the current tree)")
        dw = {k.strip(): _design_value(v)
              for k, v in (it.split("=") for it in a.design_weight)}
        pl = dict(it.split("=", 1) for it in a.placement)
        if pl and a.why_from:
            ap.error("--placement with --stage1-dump needs --replay PKL --from "
                     "classify|planar: a --why-from pickle holds a solved "
                     "arrangement the key can no longer reach")
        return stage1_population(a.why_from or a.replay, a.drop_generator,
                                 a.stage1_dump, dw,
                                 from_capture=a.why_from is None, resume=a.resume,
                                 placement=pl)
    if a.probe_site:
        if not a.why_from:
            ap.error("--probe-site needs --why-from PKL (a --solved-out pickle)")
        lat, lon = (float(v) for v in a.probe_site.split(","))
        arms = ([{k.strip(): _design_value(v)}
                 for k, v in (it.split("=") for it in a.probe_arm)]
                if a.probe_arm else [{}])
        return stability_probe(a.why_from, (lat, lon), a.probe_drop, arms, a.json)
    if a.bank_from:
        return bank_from(a.bank_from, a.emit, a.json)
    if a.capture:
        if a.out is None:
            ap.error("--capture needs --out")
        pl = dict(it.split("=", 1) for it in a.placement)
        rl = dict(it.split("=", 1) for it in a.rule)
        _capture_guarded(a.capture.upper(), a.out, a.mod_cache_root, pl, rl,
                         a.cifp_dir, a.data_overlay,
                         "write" if a.stage_cache else "off", a.why_miss,
                         a.no_imagery, allow_degraded_dem=a.allow_degraded_dem,
                         imagery_paths=a.imagery_paths)
        return 0
    if a.reclassify:
        rl = dict(it.split("=", 1) for it in a.rule)
        return reclassify(a.reclassify, rl, a.json, roles_out=a.roles_out,
                          roles_against=a.roles_against, protect=a.protect,
                          flip_role=a.flip_role)
    if a.why_from:
        from auto_patch_v2.law import Law
        with a.why_from.open("rb") as fh:
            sv = pickle.load(fh)
        # issues #208 / #224: see :func:`install_capture_state`
        install_capture_state(sv, sv["icao"], "why-from", str(a.why_from),
                              "Re-run the arm that wrote it with the current "
                              "tool (--replay ... --solved-out PKL).")
        law = Law.for_airport(sv["icao"])
        if a.why_hard is not None:
            res = why_hard(sv["icao"], sv["pm"], law, sv["cs"], sv["z"], a.why_hard,
                           stage=a.why_hard_stage)
            if a.json:
                a.json.write_text(json.dumps(res, indent=1, default=str))
            return 0
        wh = (a.why_hump[0], float(a.why_hump[1]), float(a.why_hump[2])) if a.why_hump else ("", 0.0, 0.0)
        vertex = a.why_vertex
        if a.why_at:
            vertex = _worst_vertex_at(sv["pm"], sv["airport"], sv["z"],
                                      tuple(float(x) for x in a.why_at.split(",")),
                                      a.site_radius)
            if vertex is None:
                print(f"[{sv['icao']}] --why-at {a.why_at}: no vertex within "
                      f"{a.site_radius:g} m")
                return 1
        res = _why_hump(sv["icao"], sv["pm"], law, sv["airport"], sv["cs"], sv["z"], *wh,
                        relax=a.why_relax, vertex=vertex, fixed=sv.get("late_fixed"))
        if a.json:
            a.json.write_text(json.dumps(res, indent=1, default=str))
        return 0
    if a.replay_cache:
        # issue #844: the front half served from the stage cache, read-only
        a.replay = _capture_guarded(a.replay_cache.upper(), None, stage_cache="read",
                                    why_miss=a.why_miss)
    if a.replay and a.witness:
        import v2_witness as _witness
        return _witness.witness_run(a.replay, a.witness_labels, a.imagery_dir, a.json, ROOT)
    if a.replay:
        sites = [tuple(float(x) for x in it.split(",")) for it in a.site]
        wh = (a.why_hump[0], float(a.why_hump[1]), float(a.why_hump[2])) if a.why_hump else None
        pl = dict(it.split("=", 1) for it in a.placement)
        if a.pad_read or a.rim_diagnostics:
            res = replay_problem(a.replay, a.resume, a.drop_generator, None, (),
                                 placement=pl, sites=sites, pad_read_only=True,
                                 shape_dump=a.shape_dump,
                                 rim_diagnostics=a.rim_diagnostics)
            if a.json:
                a.json.write_text(json.dumps(res["pad_read"], indent=1, default=str))
            if a.solved_out is not None:
                _write_planar_only(res, a.solved_out)
            return 0
        if a.no_bridge:
            from auto_patch_v2.planar.deck_airside import no_bridge_arm
            arm = no_bridge_arm()
        else:
            import contextlib
            arm = contextlib.nullcontext()
        with arm:
            return _replay_main(a, sites, wh, pl)
    ap.error("one of --capture / --replay")
    return 2


def _replay_main(a, sites, wh, pl) -> int:
    """``main``'s ``--replay`` run (split so ``--no-bridge`` wraps it)."""
    return replay(a.replay, a.resume, a.drop_generator, a.json, a.z_out,
                      method=a.method,
                      design_weights={k.strip(): _design_value(v)
                                      for k, v in (it.split("=") for it in a.design_weight)},
                      verbose=a.design_verbose, sites=sites, site_radius_m=a.site_radius,
                      emit_dir=a.emit, rebake_plan=a.rebake_plan, why_hump=wh, verify=a.verify,
                      solved_out=a.solved_out,
                      chord_fill=tuple(a.chord_fill), why_hard_limit=a.why_hard,
                      why_hard_stage=a.why_hard_stage, placement=pl,
                      late_from=a.late_from, gap_free=a.gap_free,
                      null_change=a.null_change,
                      rule=dict(it.split("=", 1) for it in a.rule) or None,
                      hand_role=dict(it.split("=", 1) for it in a.hand_role) or None,
                      prefix_twice=a.prefix_twice)


if __name__ == "__main__":
    sys.exit(main())
