"""Main window of the Ortho4XP Qt UI (map-first shell).

Layout: toolbar (refresh, imagery preview, map Filter menu, search, side
panel switch) / live map / context panel on the right / collapsible
console drawer below / status bar.

The build pipeline is untouched: this window talks to it exactly the way the
legacy Tk GUI does — a worker thread runs the step functions, progress arrives
via UI.progress_bar (adapted to Qt signals), cancellation via UI.red_flag,
console output via a stdout tee.
"""

import dataclasses
import json
import math
import os
import queue
import sys
import threading
import time
import traceback

import shiboken6
from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QObject,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import O4_Activity_Order as ACTORDER
import O4_Glossary as GLOSSARY
import O4_File_Names as FNAMES
import O4_Imagery_Sources as SOURCES
import O4_UI_Utils as UI
import O4_Version
import O4_Build_Info
import O4_Engine_Stderr_Log as STDLOG
import O4_Airport_Index as APT
import O4_Airport_Batch as APTBATCH
import O4_Airport_Rank as RANK
import O4_Airport_Search as SEARCH
import O4_Coordinate_Query as COORDQ
import O4_Map_Guidance as GUIDE
import O4_Text_Scale as TEXTSCALE
import O4_Flight_Plan as FLIGHTPLAN
import O4_Scenery_Links as LINKS
import O4_Scan_Stream_Throttle as QTSCANRATE
import O4_Tile_Info as TINFO
import O4_Settings_Selection as SEL
import O4_Qt_Imagery_Menu as QTIMENU
import O4_Map_Filter as MAPFILTER
import O4_Qt_Map as QTMAP
import O4_Qt_Map_Filter as QTMAPFILTER
import O4_Qt_Imagery_Freshness as QTFRESH
import O4_Qt_Imagery_OnDemand as QTONDEMAND
import O4_Qt_Core_Rows as QTCORES
import O4_Qt_Mesh_Order as QTMESHORDER
import O4_Qt_Missing_Textures as QTMISSING
from o4_engine.session import ETA_EMIT_SECONDS, EngineSession
from o4_engine import events as EV
import O4_Qt_Settings as QTSET
import O4_Qt_Build_OnDemand as QTONDEMAND_BUILD
import O4_Qt_Wizard as QTWIZ
import O4_Qt_Boundary_Dialog as QTBOUND
import O4_Qt_Build_History as QTHIST
import O4_Qt_Build_Airports as QTAIRPORTS
import O4_Qt_Pack_Art as QTART
import O4_Qt_Pack_Forests as QTFOREST
import O4_Qt_Pack_ReadOnly as QTRO
import O4_Qt_Slow_Step as QTSLOW
import O4_Qt_Pack_Adjust as QTADJ
import O4_Qt_Gateway_Airports as QTGATE
import O4_Qt_Pack_Overlaps as QTOVER
import O4_Qt_Pack_Waits as QTWAIT
import O4_Qt_Pack_Optimise as QTOPT
import O4_Qt_Latest_Probe as QTPROBE
import O4_Qt_Map_Legend as QTLEGEND
import O4_Qt_Map_World as QTWORLD
import O4_Qt_Tile_Failures as QTFAIL
import O4_Qt_Link_Fix as QTLINK
import O4_Qt_Patch_Editor as QTPATCH
import O4_Qt_Text_Scale as QTTEXT
import O4_Qt_Tile_Menu as QTTILEMENU
import O4_Qt_Tile_Path_Row as QTPATHROW
import O4_Qt_Tile_Stale_Row as QTSTALEROW
import O4_Qt_Tile_World_Row as QTWORLDROW
import O4_World_State_Text as WORLD_TEXT
import O4_World_Swap_Watch as SWAPWATCH
import O4_Qt_Plan_Estimate as QTPLAN
import O4_Qt_Scenery_Watcher as QTSCW
import O4_Qt_Library as QTLIBRARY
import O4_Qt_Modes as QTMODES
import O4_Qt_Fly_Divert as QTFLYDIVERT
import O4_Qt_Fly_Layer as QTFLYLAYER
import O4_Qt_Fly_Pane as QTFLYPANE
import O4_Qt_Live_Preview as QTLIVEPREVIEW
import O4_Qt_Patch_Library as QTPATCHLIB
import O4_Qt_Activity_List as QTACT
import O4_Qt_Step_Strip as QTSTRIP
import O4_Step_Strip as STRIP

# The squeeze idiom lives in ONE module now (2026-09-17): this window,
# the settings sheet and the wizard all import it.  Top-level, so
# PyInstaller sees it without a hidden-import entry.  The underscored
# aliases keep this file's ~20 existing call sites unchanged.
from O4_Qt_Row_Status import ClickableStatus  # noqa: E402
from O4_Qt_Map_Hint import MapHint  # noqa: E402
from O4_Qt_Widgets import (  # noqa: E402
    ElidedRowLabel,
    may_be_squeezed as _may_be_squeezed,
    never_widen as _never_widen,
    wrap_and_never_widen as _wrap_and_never_widen,
)

# #2168: a pack row's buttons wait only for a run writing that pack
_PACK_ROW_WAIT = ("Wait: the current run is building a tile that writes "
                 "this pack.")
PREFS_FILE = FNAMES.data_path(".qt_prefs.json")
# Margin around a tile framed from its Activity row (#816), in degrees on
# each side — the Mac app's MapCamera.framing uses the same fraction.
TILE_FRAME_MARGIN = 0.15
AIRPORT_CACHE = FNAMES.airport_index_cache()
MAX_CONSOLE_LINES = 5000
#: Quiet time after a Build-box change before the cost estimate is asked
#: for (#820): one request per burst of clicks, an answer within ~1 s.
PLAN_ESTIMATE_DEBOUNCE_MS = 250
# The divider above the Activity list (#1625): its QSettings key and handle
# width; the Mac app's RunListLayout keeps the same height in AppStorage.
ACTIVITY_SPLIT_KEY = "panel/activity_split"
ACTIVITY_HANDLE_PX = 9
ACTIVITY_SETTINGS = ("XPTerrainBuilder", "Ortho4XP")

# RETIRED prefs keys (owner 2026-11-17): the tile selection an earlier
# version stored and restored at launch.  The app starts with nothing
# selected; :func:`_forget_stored_selection` removes them.
SELECTED_TILES_KEY = "selected_tiles"
ACTIVE_TILE_KEY = "active_tile"


def _forget_stored_selection(prefs):
    """Drop the stored selection keys from ``prefs`` (saved when any
    was there); True when something was removed."""
    removed = [key for key in (SELECTED_TILES_KEY, ACTIVE_TILE_KEY)
               if prefs.pop(key, None) is not None]
    if removed:
        save_prefs(prefs)
    return bool(removed)

# Prefs key for the LIVE MAP's imagery source — the mac app's
# ``MapImageryPreview`` (MapMainView.swift).  Deliberately NOT the
# "imagery" key: that one is the build source, and the two are
# independent (previewing a source must not change what gets built).
MAP_PROVIDER_KEY = "map_provider"
DEFAULT_MAP_PROVIDER = "OSM"

# Prefs key for "install finished tiles automatically" — the mac app's
# ``OrthoLinkTiles`` (BuildModel.linkTiles), default ON.
AUTO_INSTALL_KEY = "auto_install"

# Prefs key for the map's Filter menu (#2097): the items turned off —
# the mac app's ``MapFilterHidden`` (MapFilter.swift).
MAP_FILTER_KEY = "map_filter_hidden"
# Prefs key: whether the side panel shows (the toolbar's switch).
SIDE_PANEL_KEY = "side_panel_visible"

# Persisted tile-scan results for the optimistic launch overlay
# (docs/specs/qt-backlog-parity2-spec.md §QB1).  A CACHE, not user state:
# it lives beside the airport-index cache under the writable data root,
# NOT in .qt_prefs.json, and losing it costs nothing but the first
# seconds of a launch.
TILE_SCAN_CACHE_FILE = FNAMES.data_path(".tile_scan_cache.json")
# 1: initial.  Bump whenever the cached TileInfo shape or the
# normalisation below changes — a stale-shaped snapshot is DROPPED, never
# migrated (the mac app's v3 bump exists because caches written before
# provider normalisation poisoned the imagery-source audit with legacy
# cfg quotes; here providers are normalised on the way IN, and the
# version is what guarantees no pre-normalisation snapshot survives).
# 2: TileInfo gained resolved_dir / volume / volume_mounted (#1987).
# 3: TileInfo gained origin (#1958).
# 4: the World pack's tile states (#2301; the mac app's v7): without them
#    every built tile drew as Full until the scan's last phase.
TILE_SCAN_CACHE_VERSION = 4

# Point size of the per-tile stop / resume glyphs on the Activity rows.
# Shared, so the button never changes size when a row flips between
# them, and big enough to read AS a stop sign (owner, on 1.0.238).
STOP_ICON_PT = 16
# Pixel size of the Activity rows' small print (status, clock, detail) at
# Actual Size; it follows View > text size (#827).
ROW_SMALL_PX = 11
# Search-popup item role carrying an airport row's code (#667 tag).
_SEARCH_CODE_ROLE = Qt.UserRole + 1
STOP_SIGN_COLOR = "#E5372B"
# The tile pane's customized-settings section (#1350); BuildPane.swift
# uses the same words.
CUSTOM_SETTINGS = "Custom settings"
EDIT_TILE_SETTINGS = "Edit settings…"
# The tile pane's rows of what the build stood its airports on and graded
# (owner 2026-11-12T21:55Z); BuildPane.swift uses the same words.
TILE_AIRPORT_ELEVATION_TITLE = "Airport elevation"
TILE_AIRPORTS_TITLE = "Graded airports"
RESUME_COLOR = "#2E9E5B"
STOPPED_COLOR = QTMAP.STOPPED_COLOR
# Gold for a tile built with warnings (#1341; the Mac app's
# ActivityBox.warningGold).
WARNING_COLOR = "#D4A017"
# A status tone (O4_Activity_Order.status_tone) as the row paints it.
TONE_COLORS = {"live": "gray", "done": "green", "warning": WARNING_COLOR,
               "failed": "red", "stopped": STOPPED_COLOR}
#: A finished row's dimmed title (#1341), and a built tile's (#1542): that
#: gray taken 50 % of the way to white (the Mac app's completedTitle).
FINISHED_TITLE_COLOR = "gray"   # #808080
COMPLETED_TITLE_COLOR = "#c0c0c0"

def _xplane_above_custom_scenery():
    """The X-Plane folder holding the configured Custom Scenery folder
    (when it has the airport data), or ``""``."""
    import O4_Config_Utils as CFG

    scenery = getattr(CFG, "custom_scenery_dir", "") or ""
    root = os.path.dirname(os.path.normpath(scenery)) if scenery else ""
    return root if root and APT.find_apt_dats(root) else ""


def _zoom_level(value, fallback):
    """``value`` as a zoom level 12–21, else ``fallback``."""
    try:
        zl = int(float(value))
    except (TypeError, ValueError):
        return fallback
    return zl if 12 <= zl <= 21 else fallback


def write_default_preset_if_unset():
    """While the global config sets none of the preset keys, write the
    default preset's (Sharper airports, #937; owner 2026-10-22, "what I
    want the default to be") and return its zoom; else None.  The Mac app
    does the same (BuildModel.applyDefaultPresetIfUnset)."""
    import O4_Settings_Model as SM
    import O4_Settings_Presets as PRESETS

    try:
        if not PRESETS.unset_in(SM.read_global_raw()):
            return None
        entry = PRESETS.default_preset()
        values = PRESETS.cfg_values(entry)
        SM.write_global(values)
        SM.apply_runtime(values)
    except OSError as exc:
        print("Could not save the default preset:", exc)
        return None
    return PRESETS.zoom_value(entry)


def load_prefs():
    try:
        with open(PREFS_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def save_prefs(prefs):
    try:
        with open(PREFS_FILE, "w", newline="\n") as f:
            json.dump(prefs, f, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Tile-scan cache (pure — no widgets, no engine): the optimistic launch
# overlay's store.  docs/specs/qt-backlog-parity2-spec.md §QB1.
# ---------------------------------------------------------------------------
def _normalized_provider(provider):
    """A provider code as the imagery-source audit must see it.

    Legacy per-tile configs quote string values
    (``default_website='Arc'``); ``O4_Tile_Info._parse_cfg`` already
    strips them, and this is the cache's own belt-and-braces so a quoted
    code can never be RE-INTRODUCED by a snapshot — a cached "'Arc'"
    matches no provider and turns every texture on the tile foreign.
    """
    text = str(provider or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    return text


def scan_cache_payload(built, installed, working_dir, custom_scenery_dir,
                       world=None):
    """The JSON-able snapshot of one completed scan.

    ``built`` maps (lat, lon) -> TileInfo; the tiles are stored as a flat
    list because each TileInfo carries its own lat/lon, ``installed``
    as [lat, lon] pairs and ``world`` ((lat, lon) -> WorldTile) as its
    ``ScanBatch.world`` rows.  Both directories are stored VERBATIM: the
    snapshot only describes the pair it was scanned against.
    """
    tiles = []
    for info in built.values():
        try:
            fields = dataclasses.asdict(info)
        except TypeError:
            continue
        fields["provider"] = _normalized_provider(fields.get("provider"))
        tiles.append(fields)
    return {
        "version": TILE_SCAN_CACHE_VERSION,
        "working_dir": str(working_dir or ""),
        "custom_scenery_dir": str(custom_scenery_dir or ""),
        "built": tiles,
        "installed": [[int(lat), int(lon)] for (lat, lon) in installed],
        "world": [tile.wire(key) for (key, tile) in (world or {}).items()],
    }


def scan_cache_restore(payload, working_dir, custom_scenery_dir):
    """``(built, installed, world)`` from a snapshot, or None.

    None whenever the snapshot cannot be trusted to describe THIS
    session: a different schema version, or either folder differing from
    the pair the scan ran against (a changed working dir or Custom
    Scenery folder describes a different world, and a stale overlay
    would be a lie the user acts on before the rescan lands).  Individual
    entries that no longer fit the TileInfo shape are dropped silently.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("version") != TILE_SCAN_CACHE_VERSION:
        return None
    if payload.get("working_dir") != str(working_dir or ""):
        return None
    if payload.get("custom_scenery_dir") != str(custom_scenery_dir or ""):
        return None
    known = {field.name for field in dataclasses.fields(TINFO.TileInfo)}
    built = {}
    for entry in payload.get("built") or []:
        if not isinstance(entry, dict):
            continue
        try:
            info = TINFO.TileInfo(
                **{key: value for key, value in entry.items()
                   if key in known})
            key = (int(info.lat), int(info.lon))
        except (TypeError, ValueError):
            continue
        info.provider = _normalized_provider(info.provider)
        built[key] = info
    installed = set()
    for pair in payload.get("installed") or []:
        try:
            (lat, lon) = pair
            installed.add((int(lat), int(lon)))
        except (TypeError, ValueError):
            continue
    try:
        world = QTWORLD.from_wire(payload.get("world") or ())
    except (TypeError, ValueError):
        world = {}
    return (built, installed, world)


def load_scan_cache(working_dir, custom_scenery_dir, path=None):
    """Last session's scan results for this folder pair, or None."""
    try:
        with open(path or TILE_SCAN_CACHE_FILE, "r") as handle:
            payload = json.load(handle)
    except Exception:
        return None
    return scan_cache_restore(payload, working_dir, custom_scenery_dir)


def save_scan_cache(built, installed, working_dir, custom_scenery_dir,
                    path=None, world=None):
    """Write one completed scan's results.  Best effort, like the prefs:
    a cache that cannot be written costs the next launch its overlay and
    nothing else."""
    path = path or TILE_SCAN_CACHE_FILE
    payload = scan_cache_payload(
        built, installed, working_dir, custom_scenery_dir, world=world)
    try:
        temporary = path + ".tmp"
        with open(temporary, "w", newline="\n") as handle:
            json.dump(payload, handle)
        os.replace(temporary, path)
    except Exception:
        pass


def _glyph_pixmap(size):
    """A transparent square pixmap at the screen's device pixel ratio.

    The painter that follows still works in logical points; only the
    backing store is denser, which is what keeps a hand-painted glyph
    crisp on a HiDPI display instead of being upscaled from 16 pixels.
    """
    app = QApplication.instance()
    ratio = float(app.devicePixelRatio()) if app is not None else 1.0
    pixmap = QPixmap(max(1, int(round(size * ratio))),
                     max(1, int(round(size * ratio))))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    return pixmap


def stop_sign_icon(size=STOP_ICON_PT):
    """The per-tile stop button: a red stop-sign octagon with a centred
    white square.

    Painted rather than taken from the platform style: the standard close
    icon reads as "dismiss this row", and what the button does is stop a
    tile.  The white square is drawn about the octagon's own centre, so
    it is centred by construction — there is no glyph padding to tune
    around, which is what pushed the mac app's first attempt off-centre.
    """
    pixmap = _glyph_pixmap(size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    center = size / 2.0
    radius = center - 0.5  # half a point of room for the antialiased edge
    path = QPainterPath()
    for index in range(8):
        # The 22.5° offset puts a flat edge on top: the road sign, not a
        # diamond standing on one of its vertices.
        angle = math.radians(22.5 + 45 * index)
        point = QPointF(center + radius * math.cos(angle),
                        center + radius * math.sin(angle))
        if index:
            path.lineTo(point)
        else:
            path.moveTo(point)
    path.closeSubpath()
    painter.fillPath(path, QColor(STOP_SIGN_COLOR))
    side = size * 0.38
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(
        QRectF(center - side / 2, center - side / 2, side, side), 0.75, 0.75
    )
    painter.end()
    return QIcon(pixmap)


def resume_icon(size=STOP_ICON_PT):
    """A stopped row's button: the standard play triangle, in white on a
    green disc, painted at the same size as the stop sign it replaces."""
    pixmap = _glyph_pixmap(size)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(RESUME_COLOR))
    painter.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))
    # The triangle sits a touch right of the disc's centre: a play
    # triangle centred on its bounding box reads as left-heavy.
    triangle = QPainterPath()
    triangle.moveTo(QPointF(size * 0.38, size * 0.27))
    triangle.lineTo(QPointF(size * 0.38, size * 0.73))
    triangle.lineTo(QPointF(size * 0.75, size * 0.50))
    triangle.closeSubpath()
    painter.fillPath(triangle, QColor("#FFFFFF"))
    painter.end()
    return QIcon(pixmap)


# ---------------------------------------------------------------------------
# Stop/resume rules (pure — no widgets, no engine)
# ---------------------------------------------------------------------------
def may_overwrite_stopped(state):
    """May an incoming engine state overwrite a row the user STOPPED?

    Only a terminal outcome: a tile that finished before its cancel took
    effect is genuinely built, and saying "stopped" over a built tile
    would be a lie; a failure is just as real.  Everything else is stale
    news from a run the row has already left — the engine goes on sending
    progress (and its own "stopped" notice) until it reaches the phase
    boundary where it notices the cancel flag.
    """
    return state in ("done", "error")


def resolve_tile_state(incoming, current):
    """The row an engine event should leave behind, given what the row
    already shows.  None = the event is stale, drop it."""
    if current is not None and current[0] == "stopped":
        if not may_overwrite_stopped(incoming[0]):
            return None
    return incoming


def row_detail(state, label, detail, memory_wait=""):
    """The second line of a tile's Activity row: the engine's sentence
    for a STOPPED tile (``TileState.detail``, #598 — what the tile is
    left with), shown only while the row reads stopped; else, while the
    tile is still in the run, the engine's sentence for a step held for
    memory (``MemoryWait``, #2101)."""
    if state == "stopped" or label == "stopped":
        return detail
    if state in ("queued", "active", "indeterminate"):
        return memory_wait
    return ""


def is_stopped_attempt(attempt, stale_through, stop_pending):
    """Is an engine event news from an attempt the user STOPPED (#1326)?

    While the engine has not yet confirmed a tile's stop, everything it
    says about the tile is the stopped attempt's.  After that, its events
    carry ``attempt``: one at or below the stopped attempt is late news;
    a higher one belongs to the attempt that re-queued the tile.  The
    row's displayed state decides nothing here — a re-queued row reads
    "queued" while the old attempt may still be talking.
    """
    if stop_pending:
        return True
    return bool(attempt) and stale_through is not None and (
        attempt <= stale_through)


def resolve_tile_event(incoming, current, stale):
    """``resolve_tile_state`` for an event that may be a stopped attempt's
    (``is_stopped_attempt``): such an event only ever lands as a terminal
    outcome — a tile that finished or failed before its stop took effect
    really did."""
    if stale and not may_overwrite_stopped(incoming[0]):
        return None
    return resolve_tile_state(incoming, current)


def displayed_clock(state, row, previous):
    """The clock a row shows for an engine TileClocks ``row``
    (``(elapsed, remaining, finished)``), or None for none (#1326).

    A stopped row keeps the clock its stop froze; a queued row runs no
    clock — its estimate alone, never the elapsed of an attempt that was
    stopped (the 2 h timer under a queued row, #1326)."""
    if state == "stopped":
        return previous
    if state == "queued":
        return (0.0, row[1], False)
    return row


def _batched_by_settings(pairs):
    """``(tile, settings)`` pairs as ``([tiles], settings)`` batches, one
    per distinct settings set in first-seen order; a tile with no
    settings (Build box unresolved) is skipped."""
    batches = []
    for (tile, settings) in pairs:
        if settings is None:
            continue
        for (batch_tiles, batch_settings) in batches:
            if batch_settings == settings:
                batch_tiles.append(tile)
                break
        else:
            batches.append(([tile], dict(settings)))
    return batches


# ---------------------------------------------------------------------------
# Estimate credibility (pure).  docs/specs/qt-backlog-parity2-spec.md §QB2.
# ---------------------------------------------------------------------------
# The window of (elapsed, remaining) samples kept, the age a sample must
# reach to serve as the baseline, and how far the estimate may climb
# above that baseline before the number stops being worth showing.
ETA_SAMPLE_WINDOW_SECONDS = 45.0
ETA_BASELINE_AGE_SECONDS = 30.0
ETA_CLIMB_TOLERANCE_SECONDS = 5.0


def eta_credibility(samples, elapsed, remaining):
    """``(samples, unreliable)`` after one RunEta report.

    An estimate that has GROWN over the last ~30 s means the model is
    being outlived — a download, or a step with no live signal — and a
    precise-looking number that keeps getting further away is worse than
    no number: the UI says it is still estimating instead.

    A missing estimate is not evidence of anything (the engine has
    simply not formed one): it clears both the window and the flag, and
    the caller renders its dash.
    """
    if remaining is None:
        return ([], False)
    kept = [
        (at, value)
        for (at, value) in list(samples) + [(elapsed, remaining)]
        if elapsed - at <= ETA_SAMPLE_WINDOW_SECONDS
    ]
    baseline = next(
        (value for (at, value) in kept
         if elapsed - at >= ETA_BASELINE_AGE_SECONDS),
        None,
    )
    unreliable = (
        baseline is not None
        and remaining > baseline + ETA_CLIMB_TOLERANCE_SECONDS
    )
    return (kept, unreliable)


class _StdoutTee:
    """Duplicates pipeline stdout into a queue for the console drawer."""

    def __init__(self, original, line_queue):
        self._original = original
        self._queue = line_queue

    def write(self, text):
        try:
            self._original.write(text)
        except Exception:
            pass
        self._queue.put(text)

    def flush(self):
        try:
            self._original.flush()
        except Exception:
            pass


class TwoLineElidedLabel(QLabel):
    """Value label capped at two wrapped lines.

    Text that would need a third line is elided in the MIDDLE so both
    the head and the tail stay readable (elevation source lists carry
    their most specific parts at both ends); the full text moves to the
    tooltip.  The horizontal size policy is Ignored so a long value can
    never widen its panel — extra length costs ellipsis, not width.
    The height is FIXED at two lines: layouts would otherwise grant
    only the one-line minimum (clipping the second line away), and a
    height that depended on width would feed the scroll-area relayout
    loop — width flips the vertical scrollbar, which changes width —
    that oscillates until the stack overflows.
    """

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setWordWrap(True)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Ignored)
        self.setSizePolicy(policy)
        self._reserve_two_lines()
        self._full_text = ""
        self.setText(text)

    def setText(self, text):
        self._full_text = str(text)
        self._refresh_elision()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_elision()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._reserve_two_lines()
            self._refresh_elision()

    def _reserve_two_lines(self):
        margins = self.contentsMargins()
        self.setFixedHeight(
            2 * self.fontMetrics().lineSpacing() + 2
            + margins.top() + margins.bottom()
        )

    def _fits_two_lines(self, candidate, width):
        rect = self.fontMetrics().boundingRect(
            0, 0, width, 100000, Qt.TextWordWrap, candidate
        )
        return rect.height() <= 2 * self.fontMetrics().lineSpacing() + 2

    def _refresh_elision(self):
        width = max(self.contentsRect().width(), 10)
        text = self._full_text
        if self._fits_two_lines(text, width):
            display = text
        else:
            # Largest kept-character count whose head…tail split fits.
            low, high = 0, len(text)
            while low < high:
                mid = (low + high + 1) // 2
                head = text[: (mid + 1) // 2]
                tail = text[len(text) - mid // 2 :]
                if self._fits_two_lines(head + "…" + tail, width):
                    low = mid
                else:
                    high = mid - 1
            head = text[: (low + 1) // 2]
            tail = text[len(text) - low // 2 :] if low else ""
            display = head + "…" + tail
        if display != super().text():
            super().setText(display)
        self.setToolTip(self._full_text if display != self._full_text else "")


class _EngineBridge(QObject):
    """Marshals engine-session events onto the GUI thread.

    The session invokes subscriber callbacks on its worker threads;
    cross-thread Signal emission is the one supported hand-off (QTimer
    from a plain worker thread silently never fires)."""

    event = Signal(object)
    size_computed = Signal()
    # (generation, {(lat, lon), ...}) from a worker sweep of built tiles'
    # textures folders for mixed imagery sources.
    conflicts_ready = Signal(object)
    # {(lat, lon): stale verdict} from O4_Tile_Staleness (#1958).
    stale_ready = Signal(object)
    # (tile, [modified_packs entry, ...]) from a worker probe of the
    # reanchor provenance sidecars in Custom Scenery.
    reanchor_ready = Signal(object)
    # An ``imagery_pin`` reply (or its error) from a worker (#1992).
    pin_done = Signal(object)
    # The built tiles' settings badges from a worker (#2055).
    customized_ready = Signal(object)
    # [AirportEntry, ...] once the Global Airports index has loaded.
    airports_ready = Signal(object)
    # (generation, [O4_Custom_Scenery.SceneryPack, ...]) from a worker
    # survey of the OTHER packages installed in Custom Scenery.
    packs_ready = Signal(object)


def gui_provider_codes():
    """The sources a build may download, in the engine's menu order
    (``O4_Imagery_Sources.imagery_sources``, #1345)."""
    return [row["code"] for row in SOURCES.imagery_sources() if row["buildable"]]


def map_preview_codes():
    """The sources the live map can draw, in the same order (the picker
    lists the rest greyed, with the reason)."""
    return [row["code"] for row in SOURCES.imagery_sources() if row["previewable"]]


def _sync_combo_to_agreed_value(combo, configured_values):
    """Select the single agreed value, or unresolve the combo to "--".

    No configured values: the combo keeps its current choice.  Exactly one
    value that the combo offers: select it.  Anything else — the tiles
    disagree, or their agreed value is not offered by this combo — sets
    ``currentIndex(-1)`` so the "--" placeholder shows and the build guard
    in :meth:`MainWindow.start_build` trips until the user picks a value.
    """
    if not configured_values:
        return
    index = -1
    if len(configured_values) == 1:
        index = combo.findText(next(iter(configured_values)))
    if index != combo.currentIndex():
        combo.setCurrentIndex(index)


def _batch_summary(batch):
    """One line for a resolved code list: what is selected, and every code
    that was not found."""
    parts = []
    if batch.codes:
        parts.append("Select %d tile%s for %s" % (
            len(batch.tiles), "" if len(batch.tiles) == 1 else "s",
            ", ".join(batch.codes)))
    if batch.unknown:
        parts.append("Unknown airport code%s: %s" % (
            "" if len(batch.unknown) == 1 else "s", ", ".join(batch.unknown)))
    return " — ".join(parts)


def _scan_modified_airports(tile, scenery_dir, should_stop):
    """Worker thread (#1546: holds no window object): which packs did
    the reseater modify for this tile?  Returns the bridge payload."""
    try:
        from auto_patch import object_rebake

        packs = object_rebake.modified_packs(
            scenery_dir, tile=FNAMES.short_latlon(*tile),
            should_stop=should_stop)
    except Exception:
        packs = []
    return (tile, packs)


def _customized_tiles(tiles, output_dir, should_stop):
    """Worker thread (#2055: holds no window object): the tiles among
    ``tiles`` whose cfg customizes a setting -- the map's badges."""
    import O4_Tile_Customizations as TC

    del should_stop     # one pass over the built tiles' cfgs
    try:
        return tiles, TC.customized_tiles(tiles, output_dir)
    except Exception:
        return tiles, set()


def _tidy_scenery_packs(scenery_dir, packs):
    """File the packs scenery_packs.ini does not list yet by kind, meshes
    below every ortho (#1729) — the engine's rule, which the Mac app runs
    after each scan of Custom Scenery too.  ``packs`` is the survey just
    made, so the engine reads no pack twice.  Never ends a survey."""
    import O4_Scenery_Packs_Tidy as TIDY

    try:
        reply = TIDY.tidy_scenery_packs(
            scenery_dir, {pack.name: pack.kind for pack in packs})
    except Exception as exc:
        print("Could not update scenery_packs.ini:", exc)
        return
    if reply["added"]:
        print("scenery_packs.ini: filed %d new pack(s) by kind: %s"
              % (len(reply["added"]), ", ".join(reply["added"])))


class MainWindow(QMainWindow):
    @property
    def build_zl(self):
        """The next build's detail level: one chosen in Settings for the
        selection (#1549), else the selection's recorded zoom, else
        ``prefs["zl"]`` — the default for new tiles that Settings' Detail
        and the preset cards set with nothing selected (#1539).  Neither
        is ever written back to the default, so a never-built tile
        selected after a ZL17 one shows the default again (the Mac's
        ``BuildZoom``)."""
        if self._selection_zl is not None:
            return self._selection_zl
        if self._adopted_zl is not None:
            return self._adopted_zl
        return _zoom_level(self.prefs.get("zl"), 16)

    @build_zl.setter
    def build_zl(self, zoomlevel):
        """A chosen detail level becomes the default and outranks the
        selection's until the next selection."""
        self._adopted_zl = None
        self._selection_zl = None
        self.prefs["zl"] = zoomlevel

    def __init__(self):
        super().__init__()
        self.setWindowTitle("XPTerrainBuilder " + O4_Version.version)
        self.resize(1180, 780)

        self.prefs = load_prefs()
        self._first_run = not os.path.isfile(PREFS_FILE)
        self._airports = []
        self._built = {}
        self._installed = set()
        # True while a scenery scan is streaming results in: a tile
        # absent from _built is then merely "not scanned yet", not
        # known-unbuilt, and the info panel says so.  Starts True —
        # the startup scan is already scheduled, so nothing is known
        # until it reports.
        self._scanning = True
        self._progress_states = {}
        self._building = False
        self._stop_requested = False
        # Per-tile stop/re-queue bookkeeping (#1326): the tiles whose Stop
        # the engine has not confirmed yet (its "stopped" TileState is
        # still to come), the re-queues held until it does — tile ->
        # (settings, boundary policy); never two copies of one tile in
        # the engine — and, per tile, the last attempt the user stopped,
        # whose late events are stale.
        self._stop_pending = set()
        self._held_for_stop = {}
        self._stale_through = {}
        # What each tile of the current run was STARTED with — the resume
        # path's settings source, so resuming a tile rebuilds it as it was
        # queued and not with whatever the Build box says now.
        self._run_settings = {}
        # #821: the last run's failed and never-started tiles, each with
        # its run settings — what "Build failed tiles again" re-queues.
        self._retry_tiles = []
        # Last (output dir, selection) the build controls were synced to:
        # _sync_build_controls_to_selection runs once per selection so
        # panel refreshes never clobber a user-picked imagery source/ZL.
        self._combos_synced_to = None
        # The selection's recorded detail level (#1539): session only,
        # never written to prefs["zl"] (see build_zl).
        self._adopted_zl = None
        # A detail level chosen in Settings for the selection (#1549):
        # session only, cleared with the selection.
        self._selection_zl = None

        # --- pipeline adapters -----------------------------------------
        UI.verbosity = int(self.prefs.get("verbosity", 1))
        # Console feed: pipeline prints (worker threads included) are teed
        # into a queue and drained onto the console drawer by a GUI-thread
        # timer.  This stays view-side plumbing even under the engine
        # session — stdout is process-global, and the JSON-lines transport
        # has its own stdout discipline instead.
        self._console_queue = queue.Queue()
        sys.stdout = _StdoutTee(sys.stdout, self._console_queue)
        # Engine stderr is persisted rather than teed to the console: the
        # console drawer is a live view, and a RuntimeWarning is worth
        # reading back days later.  Twin of the mac app's
        # EngineStderrLog: one file per build run, five runs kept.
        self._stderr_log = STDLOG.EngineStderrLog(
            sys.stderr, STDLOG.engine_stderr_log_path())
        sys.stderr = self._stderr_log
        self._console_timer = QTimer(self)
        self._console_timer.setInterval(120)
        self._console_timer.timeout.connect(self._drain_console)
        self._console_timer.start()
        self._session = EngineSession()
        self._session.app_driven = True     # this window has the buttons
        self._bridge = _EngineBridge()
        # #1546: one reanchor probe in flight per window, newest wins.
        self._reanchor_probe = QTPROBE.LatestProbe(
            _scan_modified_airports, self._bridge.reanchor_ready.emit,
            name="o4-reanchor-probe")
        self._bridge.event.connect(self._on_engine_event)
        self._bridge.reanchor_ready.connect(self._on_reanchor_ready)
        self._bridge.conflicts_ready.connect(self._on_conflicts_ready)
        # #1958: one stale-tile check in flight per window, newest wins.
        self._stale_probe = QTPROBE.LatestProbe(
            QTSTALEROW.check_stale, self._bridge.stale_ready.emit,
            name="o4-stale-probe")
        self._bridge.stale_ready.connect(self._on_stale_ready)
        # #2055: every built tile's cfg is read after each scan -- off the
        # GUI thread (1.3 s on the owner-scale install), newest wins.
        self._customized_probe = QTPROBE.LatestProbe(
            _customized_tiles, self._bridge.customized_ready.emit,
            name="o4-customized-probe")
        self._bridge.customized_ready.connect(self._on_customized_ready)
        self._bridge.airports_ready.connect(self._on_airports_ready)
        self._bridge.packs_ready.connect(self._on_packs_ready)
        self._bridge.pin_done.connect(self._on_pin_done)
        self._session.subscribe(self._bridge.event.emit)
        # A tile built with imagery on demand: indexed, its airport cores
        # sharp, when the run ends (#1992 follow-up; the Mac engine's too).
        from o4_engine.imagery_after_build import watch as _watch_built_tiles
        _watch_built_tiles(self._session)
        from o4_engine.world_publish import watch as _watch_world
        _watch_world(self._session)
        # Settings > Storage's scan in the background, shared (#2029).
        from o4_engine.storage_shared import watch as _watch_storage
        _watch_storage(self._session)
        self._storage_auto_clean()          # at launch (#1724)
        self._auto_measure()                # Convert's Measure (owner 2026-11-12)
        self._event_handlers = {
            EV.ScanProgress: self._on_scan_progress,
            EV.ScanBatch: self._on_scan_batch,
            EV.ScanDone: self._on_scan_done,
            EV.StepProgress: self._on_step_progress,
            EV.AutoPatchBegin: self._feed_step_strip,
            EV.AutoPatchProgress: self._feed_step_strip,
            EV.TileState: self._on_tile_state,
            EV.RunEta: self._on_run_eta,
            EV.TileClocks: self._on_tile_clocks,
            EV.AutoPatchFailed: self._on_auto_patch_failed,
            EV.BuildDone: self._on_build_done,
            EV.RunDone: self._on_run_done,
            EV.BoundaryAirportsReady: self._on_boundary_airports_ready,
            EV.PackMissingArt: self._on_pack_missing_art,
            EV.ImagerySourceStatus: self._on_imagery_source_status,
            EV.PackOldForests: self._on_pack_old_forests,
            EV.SlowStep: self._on_slow_step,
            EV.MemoryWait: self._on_memory_wait,
            EV.PackOptimise: self._on_pack_optimise,
            EV.PackAdjust: self._on_pack_adjust,
            EV.PackReadOnly: self._on_pack_readonly,
            EV.GatewayAirports: self._on_gateway_airports,
            EV.PackOverlaps: self._on_pack_overlaps,
            # RULINGS 2026-11-11m (4): a pack's shipped .xptb was applied.
            EV.PackPackage: self._on_pack_package,
            # Patch editor (#46): pack_objects completes through this.
            EV.PackObjectsReady: lambda e: self.patch_editor.on_pack_objects_ready(e),
            EV.PlanEstimateReady: self._on_plan_estimate_ready,
            EV.ImageryFollowStatus: self._on_imagery_follow_status,
            EV.ImageryCoresProgress: self._on_imagery_cores_progress,
            EV.AircraftPosition: self._on_aircraft_position,
            # The flight manager (lane F1b): the Fly pane's state, and
            # flight_plan_simbrief's plan.
            EV.FlightStatus: self._on_flight_status,
            EV.FlightReady: self._on_flight_ready,
            EV.FlightNotice: self._on_flight_notice,
            # Build-ahead (W2): the Fly pane's World line and, in free
            # flight, its drapes on the map (RULINGS 2026-11-11j).
            EV.WorldStatus: self._on_world_status,
            # #2175: built tiles waiting for X-Plane, or in over a loaded
            # version (the tile pane's note; mac: TileWorldRow).
            EV.WorldTilesWaiting: self._on_world_tiles_waiting,
        }
        # #433: the missing-art warnings already shown (one per pack, tile
        # and missing set) and the open boxes (kept alive: non-modal).
        self._pack_art_seen = set()
        # A World or flight job's swap rescans the map (O4_World_Swap_Watch).
        self._world_swaps = SWAPWATCH.SwapWatch()
        self._pack_art_boxes = []
        # #1360: the 3D trees questions already asked (one per pack, tile
        # and set); their open boxes live in _pack_art_boxes too.
        self._pack_forests_seen = set()
        self._pack_readonly_seen = set()
        # #1351: the open slow-step boxes, by (lat, lon, step key).
        self._slow_step_boxes = {}
        # #1707: the same for the "Optimise pack" questions
        self._pack_optimise_seen = set()
        # #1916: the same for the package adjustments questions
        self._pack_adjust_seen = set()
        # the tile rebuilds a pack answer owed that this window started
        self._rebuild_pending_ids = set()
        # #1989: the same for the Gateway airports questions
        self._gateway_seen = set()
        # #2145: the same for the overlapping-structure questions
        self._overlap_seen = set()
        self._pack_waits = QTWAIT.PackWaits()      # #2200
        # #562: the run's BuildDone events that carry a failure or warning.
        self._run_issue_events = []
        # #2226: the World-pack refusals already raised (``tile|utc``).
        self._raised_publish_failures = set()
        # ... and the tiles it keeps out now: (badge, tooltip) by tile.
        self._not_installed = {}
        self._publish_failures = ()
        # #695: fixable failures, asked one at a time as each tile fails;
        # the open choice; the run's box held while a choice is on screen.
        self._link_fixes = QTLINK.LinkFixQueue()
        self._link_fix_box = None
        self._deferred_issue_events = None
        # Boundary-airport preflights in flight, by request id: each is
        # {"request_id", "tiles", "proceed", "timer"}.  A TABLE, not one
        # slot — the resume queue can have several batches waiting, and
        # an ask that superseded another would strand that batch's
        # build.  An event for an id not in here is stale and dropped.
        self._boundary_pending = {}
        self._scan_built = {}
        self._scan_installed = set()
        self._scan_world = {}
        # When the streamed scan reaches the map (#2055): a repaint per
        # ~10 Hz batch / progress kept the GUI thread busy all scan long.
        self._scan_publish = QTSCANRATE.ScanStreamThrottle()
        self._scan_status_rate = QTSCANRATE.ScanStreamThrottle()
        self._scan_phase_shown = None
        # (working dir, Custom Scenery dir) the in-flight scan was
        # started against — the key its results are cached under, taken
        # at scan start so a folder changed mid-scan can never file the
        # results under the wrong pair.
        self._scan_dirs = None
        # Built tiles whose textures folder mixes imagery sources (only
        # one source can be in use) — the map's warning badges.  Swept
        # off the UI thread; the generation counter retires a sweep whose
        # scan has already been superseded.
        self._conflict_tiles = set()
        self._conflict_generation = 0
        # The OTHER packages installed in Custom Scenery (never ours):
        # the map's gray coverage outlines, its magenta airport marks and
        # the info panel's "Other scenery" rows all read this one survey.
        # Re-armed with every scan; the generation retires a stale sweep.
        self._scenery_packs = []
        self._scenery_generation = 0
        self._last_run_eta = None
        # The climbing-estimate detector's window: (elapsed, remaining)
        # samples from recent RunEta events, and its verdict on whether
        # the current estimate is worth showing as a number.
        self._eta_samples = []
        self._eta_unreliable = False
        # (lat,lon) -> (elapsed_seconds, remaining_seconds|None, finished)
        # from the engine's TileClocks rows (protocol 1.3); rendered by
        # the same 1 Hz clock tick as the run totals.
        self._tile_clocks = {}
        self._build_t0 = None
        # Per-tile timing/outcome for the end-of-run console report:
        # started_at is stamped by the tile's FIRST progress event (queue
        # wait never counts as build time), results by its BuildDone.
        self._tile_started_at = {}
        self._tile_results = {}
        self._done_count = 0
        self._ntiles = 0

        self._make_widgets()
        self._make_menus()
        # The remembered text size (#827), before anything is shown.
        self.set_text_scale(self.prefs.get(TEXTSCALE.PREF_KEY), save=False)
        self._apply_prefs(initial=True)
        # Optimistic launch: last session's squares are on the map before
        # the engine has finished booting.  Runs BEFORE the selection
        # restore below, so the restored active tile's info panel and
        # build controls see `_built` exactly as they do on a user click.
        self._load_cached_tile_states()

        # Persisted window layout: geometry (size + position), console
        # drawer visibility and splitter split, remembered across
        # launches in the prefs file.
        self._layout_restored = False
        self._console_defaulted = False
        self._console_height = 0  # remembered while the drawer is hidden
        geometry_b64 = str(self.prefs.get("window_geometry", ""))
        if geometry_b64:
            self.restoreGeometry(
                QByteArray.fromBase64(geometry_b64.encode("ascii"))
            )
        self.console_drawer.setVisible(
            bool(self.prefs.get("console_visible", True))
        )
        splitter_b64 = str(self.prefs.get("splitter_state", ""))
        if splitter_b64:
            self._layout_restored = bool(
                self.splitter.restoreState(
                    QByteArray.fromBase64(splitter_b64.encode("ascii"))
                )
            )

        if self._first_run:
            self._after(200, self.run_wizard)
        else:
            self._after(200, self._apply_default_preset_if_unset)
        # Custom Scenery changed outside the app (a pack added, removed or
        # renamed, X-Plane rewriting the ini): rescan, as the Mac does
        # (#1258).  refresh_tiles points it at the current folder.
        self._scenery_watcher = QTSCW.SceneryWatcher(
            self._on_scenery_changed, self)
        self._after(300, self.refresh_tiles)
        self._after(400, self._load_airports_async)

        # OSM regional extracts: keep stored region extracts fresh and
        # download newly wanted ones in the background (docs/specs/
        # osm-regional-extracts-spec.md).  Application process only —
        # parallel-build worker children merely record wants.
        try:
            import O4_OSM_Extracts as EXTRACTS

            EXTRACTS.start_background_maintenance()
        except Exception:
            pass

        # The app starts with NO tile selected (owner 2026-11-17T15:55Z,
        # the Mac app's LaunchSelection): a remembered selection was easy
        # to miss and a new pick was added to it.  The map opens on the
        # last tile looked at; the keys an earlier version stored go.
        _forget_stored_selection(self.prefs)
        lat = int(self.prefs.get("last_lat", 48))
        lon = int(self.prefs.get("last_lon", -6))
        self.map.center_on_tile(lat, lon, zoom=7)
        # Only now does a selection count as the USER's (#828): the
        # launch selection above must not dismiss the first-visit hint.
        self.map.selection_changed.connect(
            lambda: self.map_hint.apply(
                GUIDE.SELECTED if self.map.selection() else GUIDE.DESELECTED))

    # ------------------------------------------------------------------
    # Widgets
    # ------------------------------------------------------------------
    def _make_widgets(self):
        self.toolbar = toolbar = QToolBar()
        toolbar.setMovable(False)
        # Breathing room: keep controls off the window edges and apart.
        toolbar.setStyleSheet(
            "QToolBar { padding: 6px 10px; spacing: 6px; }"
        )
        self.addToolBar(toolbar)

        # The Mac app's toolbar, item for item (#1243, MapMainView.swift
        # toolbarContent): the map's imagery preview on the left; the
        # scenery filter, the search and the side-panel switch on the
        # right.  The BUILD source and the detail level are not here: the
        # source is in the Build box, the detail in Settings.  No refresh
        # button (#1258): a Custom Scenery change rescans by itself.
        # Live map imagery source — INDEPENDENT of the build source (the
        # Build box's Imagery; MapMainView.swift's mapPreviewProvider):
        # previewing a source must never rewrite what the next build
        # downloads, and judging a source on the map is exactly why one
        # looks at it.  Only mappable providers are offered; the build
        # combo keeps the full list.
        # The mode switch leads (RULINGS 2026-11-10j; Mac: Picker("Mode")).
        self.mode_switch = QTMODES.ModeSwitch(
            QTMODES.MODES.restore(self.prefs.get(QTMODES.MODES.PREF_KEY)))
        toolbar.addWidget(self.mode_switch)
        toolbar.addWidget(QLabel(" Imagery Preview "))
        self.map_provider_combo = QComboBox()
        # Both imagery menus come from the engine's one list (#1345);
        # the launch status check (start_imagery_status_check) greys out
        # a source that does not answer.
        self._imagery_rows = SOURCES.imagery_sources()
        self._imagery_status = {}
        QTIMENU.fill_combo(self.map_provider_combo, QTIMENU.menu_entries(
            self._imagery_rows, self._imagery_status, for_map=True))
        self.map_provider_combo.setToolTip(
            "Choose which imagery source the map previews — independent "
            "of the provider used for building"
        )
        self.map_provider_combo.currentTextChanged.connect(
            self._map_provider_changed
        )
        toolbar.addWidget(self.map_provider_combo)
        spacer = QWidget()
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding,
                             spacer.sizePolicy().verticalPolicy().Preferred)
        toolbar.addWidget(spacer)
        # The map's Filter menu (#2097; Mac: MapFilterMenu); View ▸
        # Filter is the same menu.
        self.map_filter_menu = QTMAPFILTER.FilterMenu(self)
        self.map_filter_menu.changed.connect(self._set_map_filter)
        self.map_filter_button = QToolButton()
        self.map_filter_button.setText("Filter")
        self.map_filter_button.setToolTip(self.map_filter_menu.toolTip())
        self.map_filter_button.setMenu(self.map_filter_menu)
        self.map_filter_button.setPopupMode(QToolButton.InstantPopup)
        toolbar.addWidget(self.map_filter_button)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Airport, tile like +48-006, or lat, lon"
        )
        self.search_edit.setToolTip(
            "Several airport codes (KCLT, KASE OTHH) select all their "
            "tiles at once; a latitude and longitude (49.0127, 2.5582 or "
            "49\u00b000'45.6\"N 2\u00b033'29.4\"E) centres the map there"
        )
        self.search_edit.setFixedWidth(320)
        self.search_edit.textEdited.connect(self._update_search_popup)
        self.search_edit.returnPressed.connect(self._search_accept_first)
        # Esc empties the field and takes the coordinate reticle away
        # (#1317), as the Mac search field's Esc does.
        escape = QShortcut(QKeySequence(Qt.Key_Escape), self.search_edit)
        escape.setContext(Qt.WidgetShortcut)
        escape.activated.connect(self._search_escape)
        toolbar.addWidget(self.search_edit)
        self.search_popup = QListWidget(self)
        self.search_popup.setWindowFlags(Qt.ToolTip)
        self.search_popup.itemClicked.connect(self._search_accept_item)

        self.panel_toggle = QToolButton()
        self.panel_toggle.setText("◨")
        self.panel_toggle.setCheckable(True)
        self.panel_toggle.setChecked(True)
        self.panel_toggle.setToolTip("Hide the side panel")
        self.panel_toggle.toggled.connect(self._show_side_panel)
        toolbar.addWidget(self.panel_toggle)

        # Map + right panel
        # Tile -> the search codes that picked it (#667), shown after the
        # tile in its progress row.  Session state only; deselecting a
        # tile drops its codes (_selection_changed).
        self._search_tags = {}
        self.map = QTMAP.MapView()
        self.map.selection_changed.connect(self._selection_changed)
        self.map.active_changed.connect(self._active_changed)
        self.map.tile_menu_requested.connect(self._tile_menu)
        self.map.favorite_requested.connect(self._pin_tile)
        self.map.hover_ll.connect(self._hover)
        self.map.status_message.connect(self._status)
        # Patches dropped on the map or the window (#1979).
        import O4_Qt_Patch_Drop as QTDROP
        self.patch_drop = QTDROP.DropFilter(self)
        self.patch_drop.watch(self.map.viewport())
        self.patch_drop.watch(self)
        # First-visit hint over the map (#828): until the first selection
        # or its close button; Help > Show Tips brings it back.
        self.map_hint = MapHint(
            self.map, bool(self.prefs.get(GUIDE.HINT_DISMISSED_PREF)))
        self.map_hint.dismissed_changed.connect(self._map_hint_dismissed)
        # The 2D patch editor (#46): its layer and toolbar on the map, its
        # box below Activity.
        self.patch_editor = QTPATCH.PatchEditor(
            self, self.map, self._session, lambda: self._built,
            prefs=self.prefs, save_prefs=save_prefs)
        self.patch_editor.controller.rebuild = self.rebuild_patch_tile
        self.patch_editor.controller.is_building = lambda: self._building
        self.patch_editor.controller.is_scanning = lambda: self._scanning

        panel = QWidget()
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(10, 10, 10, 10)

        self.info_group = QGroupBox("Selection")
        ig = QFormLayout(self.info_group)
        # macOS's native form style is FieldsStayAtSizeHint, which
        # gives the Ignored-policy elided labels ZERO width (their size
        # hint is meaningless by design) — the values simply vanish.
        ig.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        # A label too wide for the fixed panel ("Airport elevation:" is
        # 216 px in the Windows font against a 266 px panel) puts its value
        # on the line below instead of widening the panel past the viewport.
        ig.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.info_title = QLabel("—")
        # Rich text (no elision support), so it clips rather than ever
        # widening the fixed-width panel; the tooltip keeps the whole
        # line for a font wide enough to need it.
        _never_widen(self.info_title)
        # The title, and the Favorite star at its right (#2033; mac-app
        # parity: BuildPane's FavoriteStarButton).
        self.info_title_row = QWidget()
        title_layout = QHBoxLayout(self.info_title_row)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(4)
        title_layout.addWidget(self.info_title, 1)
        self.favorite_star = QTONDEMAND.FavoriteStar()
        self.favorite_star.pin_requested.connect(self._pin_tile)
        title_layout.addWidget(self.favorite_star, 0)
        ig.addRow(self.info_title_row)
        # What the World pack holds for it, read first (owner
        # 2026-11-12T20:23Z; mac-app parity: TileWorldRow).
        self.tile_world_row = QTWORLDROW.TileWorldRow()
        self.tile_world_row.rebuild_requested.connect(
            self._rebuild_tile_missing_textures)
        self.tile_world_row.export_requested.connect(self._export_package_at)
        self.tile_world_row.removed.connect(lambda _tile: self.refresh_tiles())
        self.tile_world_row.reload_requested.connect(self._reload_scenery)
        ig.addRow(self.tile_world_row)
        # Imagery row: the source, plus the mixed-sources warning button
        # that opens the per-source breakdown and its cleanup offer
        # (mac-app parity: BuildPane's imageryConflictPopover).
        imagery_row = QWidget()
        irl = QHBoxLayout(imagery_row)
        irl.setContentsMargins(0, 0, 0, 0)
        irl.setSpacing(4)
        self.info_provider = ElidedRowLabel("—")
        irl.addWidget(self.info_provider, 1)
        self.imagery_conflict_btn = QToolButton()
        self.imagery_conflict_btn.setAutoRaise(True)
        self.imagery_conflict_btn.setText("⚠")
        self.imagery_conflict_btn.setToolTip(
            "Multiple imagery sources are installed in this tile — "
            "review and clean up."
        )
        self.imagery_conflict_btn.clicked.connect(
            self._show_imagery_conflict_dialog
        )
        self.imagery_conflict_btn.setVisible(False)
        irl.addWidget(self.imagery_conflict_btn, 0)
        # The elevation the tile was built with, before Imagery (#2033;
        # mac-app parity: BuildPane's "Elevation" row); for a tile not
        # built (or built before the record), the base a build would use.
        self.info_elevation = TwoLineElidedLabel("—")
        ig.addRow("Elevation:", self.info_elevation)
        ig.addRow("Imagery:", imagery_row)
        # An installed tile whose terrain names textures it lacks: X-Plane
        # will not load it (mac-app parity: TileMissingTexturesRow).
        self.missing_textures_row = QTMISSING.MissingTexturesRow()
        self.missing_textures_row.rebuild_requested.connect(
            self._rebuild_tile_missing_textures)
        ig.addRow(self.missing_textures_row)
        # Another pack's ground drawn instead of the tile, or the tile drawn
        # over a local mesh (#1729; mac-app parity: TileMeshOrderRow).
        self.mesh_order_row = QTMESHORDER.MeshOrderRow()
        ig.addRow(self.mesh_order_row)
        self.info_mesh = ElidedRowLabel("—")
        ig.addRow("Ground shaped:", self.info_mesh)
        self.info_imagery = ElidedRowLabel("—")
        ig.addRow("Imagery updated:", self.info_imagery)
        # Does the source still serve this imagery (#1666; mac-app
        # parity: TileImageryFreshnessRow)?  "Update Imagery" when not.
        self.imagery_freshness_row = QTFRESH.ImageryFreshnessRow()
        self.imagery_freshness_row.update_requested.connect(
            self._update_tile_imagery)
        ig.addRow("Imagery check:", self.imagery_freshness_row)
        # Who built it (#1226, owner Q95): the build record, else the DSF.
        self.info_built_by = ElidedRowLabel("—")
        ig.addRow("Built by:", self.info_built_by)
        # Where the folder really is, and "Show in Finder" (#1987;
        # mac-app parity: TilePathRow).
        self.tile_path_row = QTPATHROW.TilePathRow()
        ig.addRow("%s:" % QTPATHROW.ROW_TITLE, self.tile_path_row)
        # Its airport pack changed since the build (#1958; mac-app parity:
        # TileStaleRow), with one-click rebuild.
        self.tile_stale_row = QTSTALEROW.TileStaleRow()
        self.tile_stale_row.rebuild_requested.connect(
            self._rebuild_tile_missing_textures)
        ig.addRow(self.tile_stale_row)
        # What the build stood its airports on, and which it graded (owner
        # 2026-11-12T21:55Z; mac-app parity: BuildPane, the same titles);
        # hidden when the tile's records name none.
        self.info_airport_elevation = TwoLineElidedLabel("—")
        ig.addRow("%s:" % TILE_AIRPORT_ELEVATION_TITLE,
                  self.info_airport_elevation)
        self.info_airports = TwoLineElidedLabel("—")
        ig.addRow("%s:" % TILE_AIRPORTS_TITLE, self.info_airports)
        self.info_airport_lidar = TwoLineElidedLabel("—")
        ig.addRow("Airport terrain:", self.info_airport_lidar)
        # Manual-setup affordance (VIEW): shown by the controller when
        # the model reports manual-download sources that could serve
        # the active tile but are not set up yet.
        self.manual_elevation_btn = QPushButton(
            "ⓘ Better elevation data available…"
        )
        self.manual_elevation_btn.setFlat(True)
        self.manual_elevation_btn.setStyleSheet(
            "QPushButton { text-align: left; color: palette(link); }"
        )
        self.manual_elevation_btn.clicked.connect(
            self._show_manual_elevation_dialog
        )
        self.manual_elevation_btn.setVisible(False)
        _never_widen(self.manual_elevation_btn)
        ig.addRow(self.manual_elevation_btn)
        self._manual_elevation_entries = []
        self.info_size = ElidedRowLabel("—")
        ig.addRow("Size on disk:", self.info_size)
        # Legacy per-tile config affordance: a tile whose cfg an older or
        # different Ortho4XP wrote gets an offer to modernise it (mac-app
        # parity: BuildPane's "Update to Current Defaults" alert).
        self.legacy_config_btn = QPushButton("⚠ Settings from an older version…")
        self.legacy_config_btn.setFlat(True)
        self.legacy_config_btn.setStyleSheet(
            "QPushButton { text-align: left; color: palette(link); }"
        )
        self.legacy_config_btn.clicked.connect(self._show_legacy_config_dialog)
        self.legacy_config_btn.setVisible(False)
        self.legacy_config_btn.setToolTip(
            "This tile's settings were written by an older version of "
            "this app — review and update them."
        )
        _never_widen(self.legacy_config_btn)
        ig.addRow(self.legacy_config_btn)
        self._legacy_tile_settings = None
        # Tiles whose legacy-config offer has already been shown this
        # session: the prompt volunteers itself ONCE per tile, then lives
        # on in the button above.
        self._legacy_prompted = set()
        # Custom settings (#1350; mac-app parity: BuildPane's "Custom
        # settings" section): each setting this tile's cfg customizes,
        # "name: tile value (default value)", and the button that opens
        # Settings on this tile with only its customized rows showing.
        self.custom_settings_row = QWidget()
        self._custom_settings_rows = QVBoxLayout(self.custom_settings_row)
        self._custom_settings_rows.setContentsMargins(0, 0, 0, 0)
        self._custom_settings_rows.setSpacing(2)
        self.edit_tile_settings_btn = QPushButton(EDIT_TILE_SETTINGS)
        self.edit_tile_settings_btn.setToolTip(
            "Open Settings for this tile, showing its customized settings."
        )
        self.edit_tile_settings_btn.clicked.connect(self._edit_tile_settings)
        _never_widen(self.edit_tile_settings_btn)
        self._custom_settings_rows.addWidget(self.edit_tile_settings_btn)
        ig.addRow(CUSTOM_SETTINGS + ":", self.custom_settings_row)
        self._custom_settings_labels = []
        self._custom_settings_tile = None
        # Custom patch (#1229, #2179; RULINGS 2026-10-26c, 2026-11-23d/f;
        # mac-app parity: BuildPane's "Custom patch" row): the tile's
        # custom patch files, and per airport with a hand-made one a
        # picker, "As made" or "Our auto patch".  Nothing is renamed.
        import O4_Custom_Patches as CUSTOM_PATCHES
        import O4_Qt_Custom_Patch_Use as QTCUSTOMUSE

        self.custom_patch_row = QWidget()
        custom_patch_rows = QVBoxLayout(self.custom_patch_row)
        custom_patch_rows.setContentsMargins(0, 0, 0, 0)
        custom_patch_rows.setSpacing(2)
        self.custom_patch_label = QLabel()
        _wrap_and_never_widen(self.custom_patch_label)
        custom_patch_rows.addWidget(self.custom_patch_label)
        self.custom_patch_use = QTCUSTOMUSE.CustomPatchUseList(
            self._set_custom_patch_use)
        custom_patch_rows.addWidget(self.custom_patch_use)
        ig.addRow(CUSTOM_PATCHES.CUSTOM_PATCH_TITLE + ":",
                  self.custom_patch_row)
        self._custom_patch_tile = None
        # Other installed ortho/mesh packages covering this tile — one
        # row per pack, carrying that pack's DSF date for the tile.
        self.other_scenery_row = QWidget()
        self._other_scenery_rows = QVBoxLayout(self.other_scenery_row)
        self._other_scenery_rows.setContentsMargins(0, 0, 0, 0)
        self._other_scenery_rows.setSpacing(2)
        ig.addRow("Other scenery:", self.other_scenery_row)
        # Custom airport packages whose 3-D objects the auto-patch
        # reseater modified for this tile (reanchor provenance sidecars):
        # one label, one row per pack, each with a small undo button
        # reverting that pack to the authors' original files (the
        # .anchor_bak backups the reseater keeps).
        self.modified_airports_row = QWidget()
        self._modified_airport_rows = QVBoxLayout(self.modified_airports_row)
        self._modified_airport_rows.setContentsMargins(0, 0, 0, 0)
        self._modified_airport_rows.setSpacing(2)
        ig.addRow("Modified airports:", self.modified_airports_row)
        self._info_layout = ig
        self._info_layout.setRowVisible(self.modified_airports_row, False)
        self._info_layout.setRowVisible(self.other_scenery_row, False)
        self._info_layout.setRowVisible(self.custom_settings_row, False)
        self._info_layout.setRowVisible(self.custom_patch_row, False)
        # Shown only for a tile whose records name airports
        # (_show_build_airports); the window starts with no tile (aad0a7764)
        self._show_build_airports(None)
        self._modified_airport_packs = []
        # Review this tile's overlapping-packs answers (#2180; mac-app
        # parity: BuildPane's "Pack choices…"): the question on every pair.
        self.pack_choices_btn = QPushButton(QTOVER.REVIEW_BUTTON)
        self.pack_choices_btn.setToolTip(QTOVER.REVIEW_HELP)
        self.pack_choices_btn.clicked.connect(self._review_pack_overlaps)
        _never_widen(self.pack_choices_btn)
        ig.addRow(self.pack_choices_btn)
        self.install_check = QCheckBox("Installed in X-Plane")
        self.install_check.clicked.connect(self._toggle_install)
        _never_widen(self.install_check)
        ig.addRow(self.install_check)
        pv.addWidget(self.info_group)
        # Empty state (#828): shown instead of the Selection box while
        # nothing is selected — what a tile is, what a build does, how to
        # pick one, and how to start when nothing is built yet.
        self.empty_state = QLabel("")
        self.empty_state.setObjectName("empty_state")
        self.empty_state.setStyleSheet("color: gray;")
        _wrap_and_never_widen(self.empty_state)
        pv.addWidget(self.empty_state)
        self._refresh_empty_state()

        # The Build box always shows the options: builds no longer take
        # the panel over (progress lives in the Activity box below), so
        # more tiles can be selected and queued while a run is going.
        build_group = QGroupBox("Build")
        bg = QVBoxLayout(build_group)
        # Two-line elided: the dynamic summary ("N tiles selected ·
        # airport lidar …") must never widen the fixed-width panel into
        # clipping, and plain word wrap here would tie its height to
        # its width — the scroll-area oscillation the class avoids.
        self.build_summary = TwoLineElidedLabel("No tiles selected")
        bg.addWidget(self.build_summary)
        # The headline (#818): grading and object fitting, per build.
        self.airports_card = QTAIRPORTS.AirportsCard()
        self.airports_card.on_card_changed = self._update_build_summary
        # #2179: a choice on the card shows in the tile pane's row too
        self.airports_card.on_custom_patch_use = (
            lambda _tile: self._refresh_custom_patch(self._custom_patch_tile))
        self.chk_grade_airports = self.airports_card.chk_grade
        self.chk_modify_airports = self.airports_card.chk_fit
        bg.addWidget(self.airports_card)
        # The BUILD imagery source, first in the box as in the Mac app's
        # BuildPane (#1243); the detail level lives in Settings (#1242).
        # Label + combo row: the label PREFERS its full text but yields
        # first when the panel is tighter than the platform font wants —
        # the combo beside it must stay usable.
        imagery_build_row = QWidget()
        ibl = QHBoxLayout(imagery_build_row)
        ibl.setContentsMargins(0, 0, 0, 0)
        ibl.addWidget(ElidedRowLabel("Imagery:"))
        self.imagery_combo = QComboBox()
        QTIMENU.fill_combo(self.imagery_combo, QTIMENU.menu_entries(
            self._imagery_rows, self._imagery_status, for_map=False))
        # "--" shows when the selected tiles' configs disagree
        # (currentIndex -1); start_build refuses to run until resolved.
        self.imagery_combo.setPlaceholderText("--")
        # No map hookup: the BUILD source is what the next build
        # downloads, never what the basemap draws (Imagery Preview).
        _may_be_squeezed(self.imagery_combo)
        ibl.addWidget(self.imagery_combo, 1)
        bg.addWidget(imagery_build_row)
        # Selection-wide mixed-sources offer (mac-app parity: BuildPane's
        # combinedConflictPopover).  Hidden unless more than one tile is
        # selected and at least one of them mixes sources.
        self.selection_conflict_btn = QPushButton("")
        self.selection_conflict_btn.setFlat(True)
        self.selection_conflict_btn.setStyleSheet(
            "QPushButton { text-align: left; color: palette(link); }"
        )
        self.selection_conflict_btn.clicked.connect(
            self._show_selection_conflict_dialog
        )
        self.selection_conflict_btn.setVisible(False)
        _never_widen(self.selection_conflict_btn)
        bg.addWidget(self.selection_conflict_btn)
        # "When it's done", then the plumbing collapsed under Advanced
        # (#818) — the Mac app's BuildPane order
        # (tests/test_qt_layout_parity.py).
        self.build_done_label = QLabel("When it's done")
        self.build_done_label.setStyleSheet("color: gray; font-weight: bold;")
        bg.addWidget(self.build_done_label)
        # Auto-install (mac-app parity: BuildModel.linkTiles): every tile
        # that finishes OK is linked into Custom Scenery as it lands, so a
        # batch is flyable the moment it ends.  Default ON, as there.
        self.chk_auto_install = QCheckBox("Install in X-Plane automatically")
        self.chk_auto_install.setChecked(
            bool(self.prefs.get(AUTO_INSTALL_KEY, True))
        )
        self.chk_auto_install.setToolTip(
            "Links each tile into X-Plane's Custom Scenery as soon as it "
            "finishes building. Unchecked, tiles are installed by hand "
            "with the 'Installed in X-Plane' switch above."
        )
        self.chk_auto_install.toggled.connect(self._auto_install_changed)
        self.chk_skip_built = QCheckBox("Skip tiles already built")
        self.chk_skip_built.setChecked(True)
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("▸ Advanced")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setAutoRaise(True)
        self.advanced_box = QWidget()
        advanced = QVBoxLayout(self.advanced_box)
        advanced.setContentsMargins(12, 0, 0, 0)
        self.chk_vector = QCheckBox(GLOSSARY.TERMS["terrain_steps"])
        self.chk_vector.setChecked(True)
        self.chk_imagery = QCheckBox(GLOSSARY.TERMS["imagery_and_scenery_file"])
        self.chk_imagery.setChecked(True)
        for c in (self.chk_vector, self.chk_imagery):
            _never_widen(c)
            advanced.addWidget(c)
        # X-Plane's roads, forests and buildings are automatic (#2021,
        # RULINGS 2026-11-12e): a line, no switch (the Mac BuildPane's).
        self.overlays_note = QLabel("%s\n%s" % (
            GLOSSARY.TERMS["xplane_objects"],
            GLOSSARY.TERMS["xplane_objects_auto"]))
        self.overlays_note.setWordWrap(True)
        advanced.addWidget(self.overlays_note)
        self.advanced_box.setVisible(False)
        self.advanced_toggle.toggled.connect(self._advanced_toggled)
        for c in (self.chk_auto_install, self.chk_skip_built):
            # A QCheckBox neither wraps nor elides, so its label width is
            # a hard floor under the panel — and the floor grows with the
            # platform font (the Windows runner measures 1.5x the mac's).
            # Ignored policy keeps the box at whatever width the panel
            # has, clipping its own tail at worst.
            _never_widen(c)
            bg.addWidget(c)
        bg.addWidget(self.advanced_toggle)
        bg.addWidget(self.advanced_box)
        for c in (self.chk_grade_airports, self.chk_modify_airports,
                  self.chk_auto_install, self.chk_skip_built,
                  self.chk_vector, self.chk_imagery):
            c.toggled.connect(self._schedule_plan_estimate)
        self.imagery_combo.currentTextChanged.connect(
            self._schedule_plan_estimate)
        self.imagery_combo.activated.connect(self._imagery_picked)

        # What the build will cost, above Build (#820): the engine's
        # plan_estimate ranges, refreshed shortly after any change.
        self.plan_panel = QTPLAN.PlanEstimatePanel()
        bg.addWidget(self.plan_panel)
        self._plan_request = 0
        self._plan_timer = QTimer(self)
        self._plan_timer.setSingleShot(True)
        self._plan_timer.setInterval(PLAN_ESTIMATE_DEBOUNCE_MS)
        self._plan_timer.timeout.connect(self._request_plan_estimate)

        self.build_btn = QPushButton("▶ Build")
        self.build_btn.clicked.connect(self.start_build)
        bg.addWidget(self.build_btn)
        # Why Build is off, in words under the button (the Mac app's
        # build box shows it; a tooltip alone was never seen).
        self.build_block_label = QLabel("")
        self.build_block_label.setWordWrap(True)
        self.build_block_label.setStyleSheet("color: #D9822B;")
        self.build_block_label.setVisible(False)
        bg.addWidget(self.build_block_label)

        # The run's list (#1556, #1537): one native item view, its
        # Activity and Completed sections (O4_Qt_Activity_List), with the
        # run's count and clock under Activity.  Hidden while there is
        # neither a run nor a row; a running build shows it WITHOUT hiding
        # the Build box, so further batches can be queued into the run.
        self.activity_group = QWidget()
        pg = QVBoxLayout(self.activity_group)
        pg.setContentsMargins(0, 0, 0, 0)
        self.activity_list = QTACT.ActivityList()
        self.activity_list.selection_edited.connect(
            self._list_selection_edited)
        pg.addWidget(self.activity_list, 1)
        self.run_footer = QWidget()
        footer = QVBoxLayout(self.run_footer)
        footer.setContentsMargins(0, 0, 0, 0)
        self.progress_title = QLabel("")
        # Ignored: the title is rich text (no elision support), so it
        # clips rather than ever widening the fixed-width panel.
        title_policy = self.progress_title.sizePolicy()
        title_policy.setHorizontalPolicy(QSizePolicy.Ignored)
        self.progress_title.setSizePolicy(title_policy)
        footer.addWidget(self.progress_title)
        self.elapsed_label = QLabel("Elapsed —")
        footer.addWidget(self.elapsed_label)
        self.eta_label = QLabel("Remaining —")
        footer.addWidget(self.eta_label)
        self.stop_btn = QPushButton("■ Stop")
        self.stop_btn.clicked.connect(self.request_stop)
        footer.addWidget(self.stop_btn)
        pg.addWidget(self.run_footer)
        self.activity_group.setVisible(False)
        self._activity_shown = False
        # Background airport-core sharpenings' rows (#2039).
        self._core_rows = QTCORES.CoreRowSet(self._make_core_row)

        # The boxes and the run list share a splitter (#1625): its wide
        # handle drags to resize the list, and the sizes are kept in
        # QSettings between launches.
        boxes = QWidget()
        bv = QVBoxLayout(boxes)
        bv.setContentsMargins(0, 0, 0, 0)
        # Imagery on demand (#1992 §7; mac-app parity: ImageryFollowLine):
        # the follow job's line and its Start/Stop, while the world switch
        # is on or a job runs (sync_imagery_follow).
        self.follow_line = QTONDEMAND.FollowStatusLine()
        self.follow_line.toggle_requested.connect(self._toggle_imagery_follow)
        self.follow_line.reload_requested.connect(self._reload_scenery)
        self.follow_line.setVisible(False)
        self._follow_stopped_by_user = False
        bv.addWidget(build_group)
        bv.addWidget(self.patch_editor.panel)
        bv.addStretch(1)
        self.activity_split = QSplitter(Qt.Vertical)
        self.activity_split.setChildrenCollapsible(False)
        self.activity_split.setHandleWidth(ACTIVITY_HANDLE_PX)
        self.activity_split.setStyleSheet(
            "QSplitter::handle { background: palette(mid);"
            " margin: 3px 0px; }")
        self.activity_split.addWidget(boxes)
        self.activity_split.addWidget(self.activity_group)
        self.activity_split.setStretchFactor(0, 0)
        self.activity_split.setStretchFactor(1, 1)
        saved = QSettings(*ACTIVITY_SETTINGS).value(ACTIVITY_SPLIT_KEY)
        if isinstance(saved, QByteArray):
            self.activity_split.restoreState(saved)
        self.activity_split.splitterMoved.connect(self._save_activity_split)
        # While visible, the run list absorbs ALL free panel height (its
        # rows scroll internally; the Mac app's RunListLayout).  The
        # trailing spacer keeps the boxes top-aligned while it is hidden
        # — and is zeroed while it shows (_sync_run_list), otherwise the
        # spacer keeps its share and the list stops growing with the
        # window.
        pv.addWidget(self.activity_split, 1)
        pv.addStretch(1)
        self._panel_layout = pv
        self._panel_spacer_index = pv.count() - 1
        self._tile_rows = {}
        # TileState.detail of a stopped tile (#598), by tile.
        self._tile_details = {}
        # MemoryWait.message of a step held for memory (#2101), by tile.
        self._memory_waits = {}
        # Each row's step strip (#825, O4_Step_Strip), by tile.
        self._step_strips = {}
        # #1341: the rows outlive their run.  Each row's place in the list
        # (O4_Activity_Order stamps), the order last laid out, and a
        # finished row's BuildDone with messages, which its status reopens.
        self._row_stamps = {}
        self._row_counter = 0
        self._row_order = []
        self._row_issues = {}
        # The run in progress, or the one that just ended until its
        # linger is over: what the map's badges, the run report and
        # "Build failed tiles again" describe.
        self._run_tiles = set()
        self._elapsed_timer = QTimer(self)
        # The engine's clock cadence (2 Hz): elapsed and remaining move
        # between step events, as in the Mac app.
        self._elapsed_timer.setInterval(int(ETA_EMIT_SECONDS * 1000))
        self._elapsed_timer.timeout.connect(self._update_build_clock)

        # The panel scrolls vertically instead of imposing its full
        # height on the window: without this its minimum propagates into
        # the splitter, where it silently squeezes the console drawer
        # whenever the panel content grows (e.g. the build progress
        # page) — the "console resizes by itself" jump.
        panel_scroll = QScrollArea()
        panel_scroll.setWidget(panel)
        panel_scroll.setWidgetResizable(True)
        panel_scroll.setFrameShape(QFrame.NoFrame)
        panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        panel_scroll.setFixedWidth(280)
        self.panel_scroll = panel_scroll
        self._make_mode_panes()

        center = QWidget()
        ch = QHBoxLayout(center)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(0)
        ch.addWidget(self.map, 1)
        ch.addWidget(self.side_panel)

        # Console drawer
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(MAX_CONSOLE_LINES)
        font = self.console.font()
        font.setFamily("Menlo" if sys.platform == "darwin" else "Monospace")
        self.console.setFont(font)
        QTTEXT.size_text(self.console, points=11)  # follows View > text size

        # The drawer around it (#1226): the header's selection filter,
        # Saved logs, History and Clear, and the Build History list
        # beside the console (BuildConsoleView.swift is the layout).
        self.console_drawer = QTHIST.ConsoleDrawer(
            self.console, lambda: self._built,
            lambda lat, lon: self._show_tile_on_map((lat, lon)),   # #2199
            self.map.set_dimmed, title=self._tile_title)

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.addWidget(center)
        self.splitter.addWidget(self.console_drawer)
        # The console drawer keeps ITS height when the window resizes
        # (stretch 0: all growth goes to the map) and cannot be dragged
        # to zero — it only changes size at the user's splitter handle,
        # never by itself.
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setCollapsible(1, False)
        self.setCentralWidget(self.splitter)

        status = QStatusBar()
        self.setStatusBar(status)
        self.coords_label = QLabel("—")
        self.coords_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        status.addWidget(self.coords_label)
        self.zoom_label = QLabel("")
        status.addWidget(self.zoom_label)
        self.selection_label = QLabel("")
        status.addPermanentWidget(self.selection_label)
        self.console_btn = QPushButton("Console ▾")
        self.console_btn.setFlat(True)
        self.console_btn.clicked.connect(self.toggle_console)
        status.addPermanentWidget(self.console_btn)
        self.map.view_changed.connect(self._update_zoom_label)

    def _make_menus(self):
        file_menu = self.menuBar().addMenu("&File")
        settings_action = QAction("Settings…", self)
        settings_action.setShortcut(QKeySequence.Preferences)
        settings_action.triggered.connect(self.open_settings)
        file_menu.addAction(settings_action)
        # Select tiles along a flight plan (#829; Mac: File menu too).
        self.flight_plan_action = QAction(FLIGHTPLAN.MENU_TITLE, self)
        self.flight_plan_action.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.flight_plan_action.triggered.connect(self.open_flight_plan_dialog)
        file_menu.addAction(self.flight_plan_action)
        # .xptb packages (#2014; Mac: File menu too): export the selected
        # tiles' package, install one, combine several.
        import O4_Qt_Tile_Package as QTPKG

        file_menu.addSeparator()
        self.export_package_action = QAction(QTPKG.EXPORT_TITLE, self)
        self.export_package_action.triggered.connect(
            lambda: QTPKG.export(self, sorted(self.map.selection())))
        file_menu.addAction(self.export_package_action)
        install_package = QAction("Install Package…", self)
        install_package.triggered.connect(self._install_package)
        file_menu.addAction(install_package)
        combine = QAction(QTPKG.COMBINE_TITLE, self)
        combine.triggered.connect(lambda: QTPKG.combine(self))
        file_menu.addAction(combine)
        file_menu.addSeparator()
        patch_actions = self.patch_editor.menu_actions(self)
        file_menu.addAction(patch_actions["save"])
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(patch_actions["undo"])
        edit_menu.addAction(patch_actions["redo"])

        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(patch_actions["preview"])
        refresh_action = QAction("Refresh tiles", self)
        refresh_action.setShortcut(QKeySequence.Refresh)
        refresh_action.triggered.connect(self.refresh_tiles)
        view_menu.addAction(refresh_action)
        console_action = QAction("Toggle console", self)
        console_action.triggered.connect(self.toggle_console)
        view_menu.addAction(console_action)
        # Text size (#827): Bigger / Smaller / Actual Size, remembered.
        view_menu.addSeparator()
        self._text_scale_actions = QTTEXT.make_actions(self, self.set_text_scale)
        for key in ("bigger", "smaller", "actual"):
            view_menu.addAction(self._text_scale_actions[key])
        view_menu.addSeparator()
        # The toolbar's Filter menu (#2097), the same QMenu.
        view_menu.addMenu(self.map_filter_menu)

        tools_menu = self.menuBar().addMenu("&Tools")
        overlay_action = QAction("Link overlays folder in X-Plane", self)
        overlay_action.triggered.connect(self._toggle_overlay_link)
        tools_menu.addAction(overlay_action)
        coral_atlas_action = QAction("Allen Coral Atlas reef bathymetry…", self)
        coral_atlas_action.triggered.connect(self.open_coral_atlas_dialog)
        tools_menu.addAction(coral_atlas_action)
        # MSFS airport converter: hidden for release (owner) — the module
        # and open_msfs_convert_dialog() stay, only the menu entry is out.
        # msfs_convert_action = QAction("Convert MSFS airport…", self)
        # msfs_convert_action.triggered.connect(self.open_msfs_convert_dialog)
        # tools_menu.addAction(msfs_convert_action)

        help_menu = self.menuBar().addMenu("&Help")
        tips_action = QAction(GUIDE.SHOW_TIPS_TITLE, self)
        tips_action.triggered.connect(self.show_tips)
        help_menu.addAction(tips_action)
        wizard_action = QAction("Run setup assistant…", self)
        wizard_action.triggered.connect(self.run_wizard)
        help_menu.addAction(wizard_action)
        about_action = QAction("About Ortho4XP", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

    def about_text(self):
        """The About body: the build triple a bug report must quote.

        App version, engine version and commit are three independent numbers
        (docs/BETA-PLAN-20260916.md §1 B3); a tester reading only "1.0.347"
        off the title bar cannot tell us which build broke.  In a dev tree
        the components with no artifact behind them read "dev".
        """
        return "Ortho4XP\n%s\n\nMap-first Qt UI (preview build).\n\n%s\n%s" % (
            O4_Build_Info.build_info().as_lines(),
            # GPL v3 §7(b) attribution for ported code (RULINGS 2026-10-17c
            # (i)); the Mac app's About carries the same line.
            "Imagery fetcher based on OrthoStudio XP by radioharris (GPL v3).",
            # Elevation credit its licence asks for (#1942); the Mac
            # app's About carries the same line.
            "Elevation: FABDEM, Hawker et al. (2022), University of "
            "Bristol, CC BY-NC-SA 4.0.",
        )

    def show_about(self):
        QMessageBox.about(self, "Ortho4XP", self.about_text())

    # ------------------------------------------------------------------
    # Prefs / settings
    # ------------------------------------------------------------------
    def _apply_prefs(self, initial=False):
        import O4_Config_Utils as CFG

        imagery = self.prefs.get("imagery", "BI")
        if imagery in QTIMENU.offered_codes(self.imagery_combo):
            self.imagery_combo.setCurrentText(imagery)
        # The default detail level (ZL), set in Settings (#1242); a
        # selected built tile's is adopted on top (build_zl, #1539).
        self.prefs["zl"] = _zoom_level(self.prefs.get("zl"), 16)
        shown = bool(self.prefs.get(SIDE_PANEL_KEY, True))
        self.panel_toggle.setChecked(shown)
        self.side_panel.setVisible(shown)
        xplane = self.prefs.get("xplane_dir", "")
        if xplane and not CFG.custom_scenery_dir:
            candidate = os.path.join(xplane, "Custom Scenery")
            if os.path.isdir(candidate):
                CFG.custom_scenery_dir = candidate
        # The basemap follows its OWN picker, never the build source.
        map_code = str(self.prefs.get(MAP_PROVIDER_KEY, DEFAULT_MAP_PROVIDER))
        offered = QTIMENU.offered_codes(self.map_provider_combo)
        if map_code not in offered:
            map_code = (
                DEFAULT_MAP_PROVIDER if DEFAULT_MAP_PROVIDER in offered
                else (offered[0] if offered else "")
            )
        if map_code:
            # setCurrentText only fires the slot on an actual change; the
            # first apply must paint the map either way.
            self.map_provider_combo.setCurrentText(map_code)
            self.map.set_provider(map_code)
        self._set_map_filter(
            MAPFILTER.parse_hidden(self.prefs.get(MAP_FILTER_KEY, [])),
            persist=False,
        )

    def _after(self, msec, slot):
        """A one-shot call OWNED BY THIS WINDOW: the timer is the window's
        child, so destroying the window cancels the call.

        ``QTimer.singleShot(msec, bound_method)`` has no owner and fires on a
        destroyed window.  Measured 2026-09-17 (CI run 35260613342, macos-15):
        a window closed inside the 200 ms first-run delay still ran
        ``run_wizard``, which ends in ``save_prefs(self.prefs)`` — the DEAD
        window's prefs overwrote the ones the live session had just saved
        (the console came back), then ``_apply_prefs`` raised "Internal C++
        object (QComboBox) already deleted".  The first-run delay is armed
        whenever no valid X-Plane folder is configured, i.e. always on a
        fresh install, so this is the tester's first launch.
        """
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(slot)
        timer.timeout.connect(timer.deleteLater)
        timer.start(msec)
        self._deferred_timers = [
            t for t in getattr(self, "_deferred_timers", [])
            if shiboken6.isValid(t)] + [timer]
        return timer

    def _cancel_deferred(self):
        """A CLOSED window runs no deferred work.  Ownership (``_after``)
        only cancels a call when the window is DESTROYED; a window that is
        closed but still referenced keeps its timers, and its first-run
        wizard then opened during the NEXT window's life and saved this
        window's stale prefs over the live ones (CI run 35284299120,
        macos-15 — the second sighting, after 829b777d closed the
        destroyed-window route)."""
        for timer in getattr(self, "_deferred_timers", []):
            if shiboken6.isValid(timer):
                timer.stop()
        self._deferred_timers = []

    def run_wizard(self):
        if getattr(self, "_closed", False):
            return
        wizard = QTWIZ.OnboardingWizard(
            self.prefs, gui_provider_codes(), self
        )
        wizard.exec()
        # ``exec`` spins a nested event loop: the window can be closed or
        # destroyed underneath it (the wizard is its child, so the loop then
        # returns HERE, into a dead window).  Nothing of a dead window's is
        # saved or applied.
        if not shiboken6.isValid(self) or getattr(self, "_closed", False):
            return
        self.prefs = dict(wizard.prefs)
        save_prefs(self.prefs)
        if wizard.preset_values:
            # The preset card the user picked (#822): its config keys.
            import O4_Settings_Model as SM

            try:
                SM.write_global(wizard.preset_values)
                SM.apply_runtime(wizard.preset_values)
            except OSError as exc:
                print("Could not save the preset:", exc)
        self._apply_default_preset_if_unset()
        self._seed_paths_from_xplane()
        self._apply_prefs()
        self._load_airports_async()
        self.refresh_tiles()

    def _apply_default_preset_if_unset(self):
        """A skipped first-run assistant, or prefs that predate it, left
        the engine's Balanced defaults: start from the default preset
        (:func:`write_default_preset_if_unset`)."""
        zoom = write_default_preset_if_unset()
        if zoom is not None:
            self.build_zl = zoom
            self._update_build_summary()

    def _seed_paths_from_xplane(self):
        """Fill empty scenery/overlay paths from the X-Plane folder."""
        import O4_Settings_Model as SM

        xplane = self.prefs.get("xplane_dir", "")
        if not xplane:
            return
        seed = {}
        current = SM.read_global_raw()
        scenery = os.path.join(xplane, "Custom Scenery")
        if not current.get("custom_scenery_dir") and os.path.isdir(scenery):
            seed["custom_scenery_dir"] = scenery
        overlays = os.path.join(xplane, "Global Scenery")
        if not current.get("custom_overlay_src") and os.path.isdir(overlays):
            seed["custom_overlay_src"] = overlays
        cifp = SM.autodetect_cifp(xplane)
        if not current.get("cifp_data_path") and cifp:
            seed["cifp_data_path"] = cifp
        if seed:
            try:
                SM.write_global(seed)
                SM.apply_runtime(seed)
                for key, value in seed.items():
                    print("Derived %s from X-Plane folder: %s" % (key, value))
            except OSError as exc:
                print("Could not save derived paths:", exc)

    def open_flight_plan_dialog(self, **seams):
        """File menu: select the tiles along a flight plan (#829).  One
        dialog at a time; the route layer is installed on the map once.
        ``seams`` reach the dialog (tests: ``fetch``, ``choose_file``)."""
        import O4_Qt_Flight_Plan as QTFLIGHT

        if getattr(self, "_route_layer", None) is None:
            self._route_layer = QTFLIGHT.RouteLayer(self.map)
            self.map.add_layer(self._route_layer)
        dialog = getattr(self, "flight_plan_dialog", None)
        if dialog is not None and dialog.isVisible():
            dialog.raise_()
            return dialog
        self.flight_plan_dialog = QTFLIGHT.FlightPlanDialog(
            self, self.map, self._route_layer, self.prefs, save_prefs, **seams)
        self.flight_plan_dialog.show()
        return self.flight_plan_dialog

    # ------------------------------------------------------------------
    # Modes: Build · Fly (RULINGS 2026-11-11k, O4_Qt_Modes)
    # ------------------------------------------------------------------
    def _make_mode_panes(self):
        """The side pane per mode in one stack, the Fly offer above it."""
        self.build_pane = self.panel_scroll
        self.fly_pane = QTFLYPANE.FlyPane(
            self.follow_line, run=self._fly_command,
            airports=lambda: self._airports, prefs=self.prefs,
            save_prefs=save_prefs,
            custom_airports=self.map.custom_airport_marks)
        self.fly_pane.set_photo_sources(QTIMENU.menu_entries(
            self._imagery_rows, self._imagery_status, for_map=False))
        self.live_preview = QTLIVEPREVIEW.LivePreview(self._fly_command, self)
        self.fly_layer = QTFLYLAYER.FlyLayer(self.map, self.fly_pane,
                                             self.live_preview)
        self.map.add_layer(self.fly_layer)
        self.mode_stack = QStackedWidget()
        for pane in (self.build_pane, self.fly_pane):
            if pane is not self.build_pane:
                scroll = QScrollArea()
                scroll.setWidget(pane)
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.NoFrame)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                pane = scroll
            self.mode_stack.addWidget(pane)
        self.fly_offer = QTMODES.FlyOfferBanner()
        self.fly_offer.open_requested.connect(lambda: self.set_mode("fly"))
        self.side_panel = QWidget()
        sv = QVBoxLayout(self.side_panel)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(0)
        sv.addWidget(self.fly_offer)
        sv.addWidget(self.mode_stack, 1)
        self.mode_switch.mode_changed.connect(self._mode_changed)
        self._show_mode(self.mode_switch.mode())

    def mode(self):
        return self.mode_switch.mode()

    def set_mode(self, mode):
        """Show ``mode``'s pane (the toolbar's switch and the Fly offer);
        the side pane opens if it was hidden."""
        self.mode_switch.set_mode(mode)
        if not self.panel_toggle.isChecked():
            self.panel_toggle.setChecked(True)

    def _mode_changed(self, mode):
        self._show_mode(mode)
        self.fly_offer.mode_changed(mode)
        if self.prefs.get(QTMODES.MODES.PREF_KEY) != mode:
            self.prefs[QTMODES.MODES.PREF_KEY] = mode
            save_prefs(self.prefs)

    def _show_mode(self, mode):
        """One map and one selection; only the side pane changes."""
        self.mode_stack.setCurrentIndex(QTMODES.MODES.MODES.index(mode))
        self.mode_stack.setFixedWidth(280)
        # The Favorite stars are the Build map's (#2033).
        self.map.favorite_stars = mode != "fly"
        self.map.viewport().update()
        self._fly_shown(mode == "fly")

    # ------------------------------------------------------------------
    # Fly mode (spec flight-manager-and-world-20261110 §4.3; lane U2)
    # ------------------------------------------------------------------
    def _fly_command(self, name, **arguments):
        """A Fly command from the ONE command table (never re-spelled);
        a command this engine lacks raises ``KeyError``."""
        from o4_engine import jsonl

        table = getattr(self, "_fly_table", None)
        if table is None:
            table = self._fly_table = jsonl.command_table(self._session)
        if name not in table:
            raise KeyError("unknown command: %r" % (name,))
        return table[name](**arguments)

    def _fly_shown(self, shown):
        """The aircraft is watched, and the Fly layer drawn, while Fly
        shows; X-Plane's saved plans are read each time it does."""
        if shown == getattr(self, "_fly_watching", False):
            return
        self._fly_watching = shown
        self.fly_layer.set_shown(shown)
        try:
            self._fly_command("aircraft_watch", on=shown)
        except Exception as error:      # noqa: BLE001 -- the map simply has no aircraft
            print("Fly: no aircraft watch (%s)" % error)
        if shown:
            self.fly_pane.refresh_plans(
                self.prefs.get("xplane_dir", "") or _xplane_above_custom_scenery() or "")
            self.fly_pane.refresh_status()

    def _on_aircraft_position(self, event):
        self.fly_pane.show_position(event)
        self.map.controls.show_aircraft(event.lat, event.lon)

    def _on_flight_status(self, event):
        self.fly_pane.show_status(event)
        if self._world_swaps.flight_status(getattr(event, "jobs", ())):
            self.refresh_tiles()        # its tile is in the World pack

    def _on_world_status(self, event):
        self.fly_pane.show_world(event)
        if self._world_swaps.world_status(getattr(event, "last_swap", ())):
            self.refresh_tiles()        # the map shows the swap

    def _on_world_tiles_waiting(self, event):
        """``WorldTilesWaiting`` (#2175): the tile pane's note; a tile that
        stopped waiting went in, so the map rescans."""
        before = set(self.tile_world_row.waiting_tiles())
        self.tile_world_row.show_waiting(event)
        if not before <= set(event.waiting):
            self.refresh_tiles()
        # #2226: a built tile that did not go in is raised once -- in the
        # run's box when a run is on, else a box of its own.
        self._show_not_installed(getattr(event, "failed", ()))
        fresh = QTFAIL.publish_failure_events(
            getattr(event, "failed", ()), self._raised_publish_failures)
        for failed in fresh:
            print("\n".join(QTFAIL.console_lines(failed)))
        if fresh and self._building:
            self._run_issue_events.extend(fresh)
        elif fresh:
            self._show_issues_box(fresh)

    def _show_not_installed(self, failed):
        """#2226: the tiles the World pack refused read the engine's badge
        in place of "done" (row and map) until their publish succeeds."""
        self._publish_failures = tuple(failed or ())
        before, self._not_installed = (self._not_installed,
                                       QTFAIL.not_installed(failed))
        self.map.set_not_installed(self._not_installed)
        for tile in set(before) | set(self._not_installed):
            self._paint_row_state(tile)

    def _on_flight_notice(self, event):
        """One ``FlightNotice`` (lane F2): a system notification and the
        Fly pane's notice line."""
        self.fly_pane.show_notice(event)
        QTFLYDIVERT.post_notice(self, event)

    def _on_pack_package(self, event):
        """RULINGS 2026-11-11m (4): a pack's shipped ``.xptb`` was applied
        (or fell back, or asks) — ``O4_Qt_Tile_Package.on_pack_package``."""
        import O4_Qt_Tile_Package as QTPKG
        QTPKG.on_pack_package(self, event)

    def _on_flight_ready(self, event):
        """``flight_plan_simbrief``'s plan, or its refusal sentence."""
        self.fly_pane.show_ready(event)

    def _rebuild_from_library(self, tiles):
        """The tiles table's Rebuild (``O4_Qt_Library``, parked with it,
        RULINGS 2026-11-11k): select those tiles and press Build."""
        self.map.set_selection(tiles)
        self.start_build()

    def open_coral_atlas_dialog(self):
        """Tools menu: the Allen Coral Atlas reef bathymetry setup."""
        import O4_Qt_Coral_Atlas as QTCORAL

        dialog = QTCORAL.CoralAtlasDialog(self)
        dialog.show()

    def open_msfs_convert_dialog(self):
        """Tools menu: convert an MSFS airport package to Custom Scenery."""
        import O4_Qt_MSFS_Convert as QTMSFS

        dialog = QTMSFS.MSFSConvertDialog(
            self, self.prefs.get("xplane_dir", "")
        )
        dialog.show()

    def open_settings(self, tiles=None, customized_only=False):
        # The whole map selection edits together (mixed states across
        # tiles); the active tile alone when nothing is multi-selected.
        # *tiles* scopes the window to those tiles instead ("Edit
        # settings…" in the tile pane, #1350); *customized_only* opens it
        # with the Customized filter on.
        selected = sorted(
            self.map.selection() if tiles is None else tiles)
        if not selected and self.map.active_tile():
            selected = [self.map.active_tile()]
        # The dialog's Detail and preset cards (#822, #1242) show the
        # selection's detail level (#1549): each tile's recorded one, a
        # never-built tile the default (prefs["zl"], #1539).
        self._auto_measure()    # Settings ▸ Storage shows it done, or follows it
        dialog = QTSET.SettingsWindow(
            dict(self.prefs),
            selected,
            self.output_dir(),
            self,
            tile_zooms=self._recorded_zooms(selected),
            selection_zl=self._selection_zl,
        )
        if customized_only:
            dialog.show_customized_only()
        settings_geometry = str(self.prefs.get("settings_geometry", ""))
        if settings_geometry:
            dialog.restoreGeometry(
                QByteArray.fromBase64(settings_geometry.encode("ascii"))
            )
        dialog.exec()
        # The world switch may have changed (#1992): follow or stop.
        self.sync_imagery_follow()
        # Blended settings apply immediately (Option C): every close path
        # keeps the changes, so the result is consumed unconditionally.
        old_xplane = self.prefs.get("xplane_dir", "")
        default_zl = self.prefs.get("zl")
        self.prefs = dialog.result_prefs()
        zoom_target = getattr(dialog, "zoom_target", None)
        if zoom_target == "tiles":
            # Chosen for the selected tiles: their next build, never the
            # default for new tiles (RULINGS 2026-10-28j (3)).
            self._selection_zl = dialog.selection_zl
            self.prefs["zl"] = default_zl
        elif zoom_target == "defaults":
            self._adopted_zl = None
            self._selection_zl = None
        else:
            self.prefs["zl"] = default_zl
        self.prefs["settings_geometry"] = bytes(
            dialog.saveGeometry().toBase64()
        ).decode("ascii")
        save_prefs(self.prefs)
        self._apply_prefs()
        if self.prefs.get("xplane_dir", "") != old_xplane:
            self._seed_paths_from_xplane()
            self._load_airports_async()
        self.refresh_tiles()
        # Settings hold the Airports card's defaults (#818).
        self.airports_card.refresh_switches()
        self._refresh_customized_tiles()
        if dialog.tile_written:
            self._active_changed(self.map.active_tile())

    def output_dir(self):
        """The ``custom_build_dir`` every build passes: always ``""``, the
        engine's own home (RULINGS 2026-11-12g: every build goes into the
        World folder; the retired ``output_dir`` preference is handed to
        ``world_onboard`` once, :meth:`adopt_world_home`)."""
        return ""

    def working_dir(self):
        """Where the tile build folders are (``FNAMES.Tile_dir``)."""
        return FNAMES.Tile_dir

    def adopt_world_home(self, home, legacy):
        """``world_onboard``'s ``home``: the retired ``output_dir`` backed
        up (``output_dir_before_world``) and cleared once the engine moved
        what it named; the tiles listed again when their folder moved."""
        if not isinstance(home, dict):
            return
        if legacy and home.get("active") and not home.get("left") \
                and not home.get("error"):
            self.prefs["output_dir_before_world"] = legacy
            self.prefs.pop("output_dir", None)
            save_prefs(self.prefs)
        if home.get("moved") or home.get("packages_moved"):
            self.refresh_tiles()

    # ------------------------------------------------------------------
    # Airport search
    # ------------------------------------------------------------------
    def _load_airports_async(self):
        """Load the airport search index, rebuilding it when the X-Plane
        apt.dat sources changed since the cache was written (mtime/size)."""
        xplane = self.prefs.get("xplane_dir", "")

        def work():
            try:
                # No X-Plane folder set (#1241): the one above the
                # configured Custom Scenery folder, which the build uses.
                root = xplane or _xplane_above_custom_scenery()
                paths = APT.find_apt_dats(root) if root else []
                if paths and APT.index_is_stale(paths, AIRPORT_CACHE):
                    if os.path.isfile(AIRPORT_CACHE):
                        print(
                            "X-Plane airport data changed — refreshing the "
                            "search index…"
                        )
                    else:
                        print("Building the airport search index…")
                    count = APT.build_index(paths, AIRPORT_CACHE)
                    print(
                        "Airport search index ready: %d airports." % count
                    )
                if os.path.isfile(AIRPORT_CACHE):
                    airports = APT.load_index(AIRPORT_CACHE)
                    self._airports = airports
                    # The index feeds the map's gray marks as well as the
                    # search popup — one index, two consumers.
                    try:
                        self._bridge.airports_ready.emit(airports)
                    except RuntimeError:
                        pass  # the window went away mid-load
            except Exception as exc:
                print("Airport index unavailable:", exc)

        threading.Thread(target=work, daemon=True).start()

    def _on_airports_ready(self, airports):
        """The Global Airports index landed: repaint the map's marks."""
        self._push_airport_marks()

    def _push_airport_marks(self):
        """Hand the map its airport marks.

        Every ICAO an ENABLED custom pack ships is dropped from the gray
        layer — the magenta mark replaces it rather than sitting on top of
        it (mac-app parity: MapOverlays.withDefaultAirports).  Done here,
        off the paint path, because it is a set difference over the whole
        index and must never run per frame.

        A DISABLED pack contributes NOTHING here (owner 2026-09-17,
        "revert to gray mark for disabled airports").  X-Plane does not
        load it and — since RULINGS 2026-09-17b — neither does the build:
        an airport whose only custom source is disabled is graded from
        Global Airports, so the map must show it as the ordinary GRAY
        Global mark, not a dimmed magenta one and not nothing at all.  An
        airport an enabled pack ALSO ships keeps that pack's undimmed
        custom mark.  The pack LIST still shows disabled packs (that is
        how a user re-enables one) and their coverage outlines may stay
        dimmed — only the airport MARKS follow this rule.
        """
        custom = []
        custom_codes = set()
        for pack in self._scenery_packs:
            if pack.status != "enabled":
                continue
            for airport in pack.airports:
                custom.append((airport.icao, airport.lat, airport.lon, False))
                custom_codes.add(airport.icao)
        # Sizes rank the marks and labels (#817): the index's, by code,
        # for the gray and the magenta marks alike.
        if getattr(self, "_sized_airports", None) is not self._airports:
            self._sized_airports = self._airports
            self.map.set_airport_sizes({
                entry.code: (entry.size_class, entry.runway_m)
                for entry in self._airports})
            self.map.set_airport_icao_codes(
                entry.code for entry in self._airports
                if entry.category == MAPFILTER.ICAO_CATEGORY)
        self.map.set_custom_airports(custom)
        self.map.set_default_airports(
            (entry.code, entry.lat, entry.lon)
            for entry in self._airports
            if entry.code not in custom_codes
        )

    def _update_search_popup(self, text):
        self.search_popup.clear()
        if not text.strip():
            self._search_reticle().set_point(None)
        text = text.strip()
        if len(text) < 2:
            self.search_popup.hide()
            return
        # A tile key wins, then a typed point (O4_Coordinate_Query, the
        # rule the Mac field shares, #1317).
        coord = COORDQ.classify(text)
        if coord:
            (kind, target) = coord
            item = QListWidgetItem(
                "Go to tile %+03d%+04d" % target if kind == "tile"
                else "Go to %.5f, %.5f" % target)
            item.setData(Qt.UserRole, coord)
            self.search_popup.addItem(item)
        batch = None if coord else self._airport_batch(text)
        if batch is not None:
            # A list of codes is ONE choice: select them all (#542).
            item = QListWidgetItem(_batch_summary(batch))
            item.setData(Qt.UserRole, ("batch", batch))
            self.search_popup.addItem(item)
        # Code or name, accent- and case-blind, best match then largest
        # first (O4_Airport_Search, #543); an airport selects every tile
        # it touches, its datum tile first and active.
        results = ([] if batch is not None or coord
                   else self._airport_search().search(text))
        for entry in results:
            item = QListWidgetItem(SEARCH.result_label(
                entry.code, entry.name, entry.city, entry.country))
            datum = (math.floor(entry.lat), math.floor(entry.lon))
            tiles = [datum] + [t for t in APTBATCH.airport_tiles(
                entry.lat, entry.lon, entry.extent) if t != datum]
            item.setData(Qt.UserRole, ("apt", tiles))
            item.setData(_SEARCH_CODE_ROLE, entry.code)
            self.search_popup.addItem(item)
        if (not self.search_popup.count()
                and len(SEARCH.normalize(text)) >= SEARCH.MIN_QUERY_LENGTH):
            # The no-match state: one row that says so, not an empty void;
            # with no airport index at all, the row says why (#1241).
            item = QListWidgetItem(SEARCH.no_match_text(text) if self._airports
                                   else SEARCH.NO_INDEX_TEXT)
            item.setData(Qt.UserRole, ("none", None))
            item.setFlags(Qt.NoItemFlags)
            self.search_popup.addItem(item)
        if not self.search_popup.count():
            self.search_popup.hide()
            return
        pos = self.search_edit.mapToGlobal(
            self.search_edit.rect().bottomLeft()
        )
        self.search_popup.move(pos)
        self.search_popup.resize(self.search_edit.width(), 180)
        self.search_popup.show()

    def _search_accept_first(self):
        text = self.search_edit.text()
        if not COORDQ.classify(text):
            batch = self._airport_batch(text)
            if batch is not None:
                # Return selects the batch whether or not the popup is up.
                self.search_popup.hide()
                self._search_reticle().set_point(None)
                self._select_airport_batch(batch)
                return
        if self.search_popup.count():
            self._search_accept_item(self.search_popup.item(0))

    def _search_accept_item(self, item):
        kind, target = item.data(Qt.UserRole)
        if kind == "none":
            return  # the no-match row: nothing to select
        self.search_popup.hide()
        self._search_reticle().set_point(None)
        if kind == "point":
            # Centre at ZL 19 under the reticle; the text stays, so Esc
            # clears both.
            self.map.center_on_point(*target, zoom=COORDQ.ZOOM_LEVEL)
            self._search_reticle().set_point(target)
            return
        if kind == "batch":
            self._select_airport_batch(target)
            return
        if kind == "apt":
            # The airport's tiles replace the selection, and its code the
            # tags (#667) — set before the selection prunes them.
            code = str(item.data(_SEARCH_CODE_ROLE)).upper()
            self._search_tags = {tile: [code] for tile in target}
            self.search_edit.clear()
            (lat, lon) = target[0]
            self.map.center_on_tile(lat, lon, zoom=9)
            self.map.set_selection(target)
            self.map.set_active(lat, lon, select=False)
            return
        lat, lon = target
        self.search_edit.clear()
        self.map.center_on_tile(lat, lon, zoom=8)
        self.map.set_active(lat, lon)

    def _search_reticle(self):
        """The coordinate-search reticle layer, installed on first use."""
        import O4_Qt_Reticle as QTRETICLE

        if getattr(self, "_reticle_layer", None) is None:
            self._reticle_layer = QTRETICLE.ReticleLayer(self.map)
            self.map.add_layer(self._reticle_layer)
        return self._reticle_layer

    def _search_escape(self):
        """Esc in the search field: empty it, close the list, and take the
        reticle away (#1317)."""
        self.search_edit.clear()
        self.search_popup.hide()
        self._search_reticle().set_point(None)

    def _airport_search(self):
        """The name/code search over the loaded index, normalised once
        per index, not per keystroke."""
        cached = getattr(self, "_airport_search_index", None)
        if cached is None or cached[0] is not self._airports:
            cached = (self._airports,
                      SEARCH.AirportSearchIndex(self._airports))
            self._airport_search_index = cached
        return cached[1]

    def _airport_batch(self, text):
        """``text`` as a list of airport codes, or None for an ordinary
        search (O4_Airport_Batch.resolve_codes).  The code lookup is built
        once per loaded index, not per keystroke."""
        cached = getattr(self, "_airport_lookup", None)
        if cached is None or cached[0] is not self._airports:
            cached = (self._airports, APTBATCH.code_lookup(self._airports))
            self._airport_lookup = cached
        return APTBATCH.resolve_codes(text, cached[1])

    def _largest_airports(self):
        """Each tile -> its largest airports' codes (O4_Airport_Rank,
        #815), built once per loaded index, not per progress row."""
        cached = getattr(self, "_largest_by_tile", None)
        if cached is None or cached[0] is not self._airports:
            cached = (self._airports, RANK.largest_by_tile(self._airports))
            self._largest_by_tile = cached
        return cached[1]

    def _select_airport_batch(self, batch):
        """Select every tile of the listed airports, then alert on the
        codes that were not found (owner decision on #542).  With an
        unknown code the text stays in the field so it can be corrected."""
        if batch.tiles:
            # The batch replaces the selection, and its codes the tags.
            self._search_tags = {t: list(c) for t, c in batch.picks.items()}
            self.map.set_selection(batch.tiles)
            self.map.set_active(*batch.tiles[0], select=False)
            self.map.zoom_to_tiles(batch.tiles)
        if not batch.unknown:
            self.search_edit.clear()
        self._status(_batch_summary(batch))
        message = APTBATCH.unknown_codes_message(batch)
        if message:
            QMessageBox.warning(self, APTBATCH.UNKNOWN_CODES_TITLE, message)

    # ------------------------------------------------------------------
    # Selection / tile info
    # ------------------------------------------------------------------
    def _load_cached_tile_states(self):
        """Paint last session's scan results, pending the first rescan.

        The engine takes seconds just to boot, and until its first scan
        reports, the map has nothing to draw — so the previous scan's
        squares go up immediately and the rescan revalidates them in the
        background: ScanBatch streams the truth in and ScanDone swaps it
        wholesale, exactly as it does over a live overlay.  Cached state
        is only ever adopted into an EMPTY map, and only when it was
        scanned against the very folders this session will scan.
        """
        if self._built or self._installed:
            return
        import O4_Config_Utils as CFG

        cached = load_scan_cache(self.working_dir(), CFG.custom_scenery_dir)
        if cached is None:
            return
        (self._built, self._installed, world) = cached
        if world and not self.map.world():
            self.map.set_world(world)
        self.map.set_built(self._built)
        self._refresh_empty_state()
        self.map.set_installed(self._installed)
        # The badges are part of the overlay, not of the scan: a cached
        # tile's textures folder is on disk and can be audited now — and
        # so can Custom Scenery, which the engine never has to boot for.
        self._refresh_conflict_tiles()
        self._refresh_scenery_packs()

    # ------------------------------------------------------------------
    # Other installed scenery (mac-app parity: MapOverlays.regions +
    # BuildPane's "Other scenery" rows)
    # ------------------------------------------------------------------
    def _refresh_scenery_packs(self):
        """Survey Custom Scenery for OTHER packages, off the UI thread.

        The engine owns the survey (:mod:`O4_Custom_Scenery`); this is
        only the thread and the exclusion list.  Our own built tiles are
        excluded by their build dirs — under either spelling, since a
        tile can live directly in Custom Scenery as well as be linked
        there — so a tile of ours is never also somebody else's outline.
        """
        import O4_Config_Utils as CFG

        self._scenery_generation += 1
        generation = self._scenery_generation
        scenery_dir = CFG.custom_scenery_dir
        if not scenery_dir:
            self._on_packs_ready((generation, []))
            return
        exclude = [
            info.build_dir
            for info in self._built.values()
            if getattr(info, "build_dir", "")
        ]
        exclude.append(self.working_dir())

        def _worker():
            import O4_Custom_Scenery as PACKS

            try:
                packs = PACKS.scan_packs(scenery_dir, exclude)
            except Exception as exc:
                print("Installed scenery survey failed:", exc)
                packs = []
            _tidy_scenery_packs(scenery_dir, packs)
            if generation != self._scenery_generation:
                return  # a newer scan owns the survey now
            try:
                self._bridge.packs_ready.emit((generation, packs))
            except RuntimeError:
                pass  # the window went away mid-survey

        threading.Thread(target=_worker, daemon=True).start()

    def _on_packs_ready(self, payload):
        """A finished survey, back on the GUI thread."""
        (generation, packs) = payload
        if generation != self._scenery_generation:
            return
        self._scenery_packs = list(packs)
        # Coverage outlines are for ORTHO and MESH packs only: they are
        # the ones that compete with our tiles for the ground.  Airport
        # and landmark packs say what they are with their own marks.
        self.map.set_scenery_regions(
            (pack.name, pack.tiles, pack.status != "enabled", pack.kind,
             pack.imagery)
            for pack in self._scenery_packs
            if pack.kind in ("ortho", "mesh") and pack.tiles
        )
        self._push_airport_marks()
        self._refresh_other_scenery(self.map.active_tile())

    def _refresh_other_scenery(self, tile):
        """The info panel's "Other scenery" rows for one tile.

        One row per other ortho/mesh package covering it, carrying that
        package's own DSF date for this tile — the mac app's "Other
        scenery" / "DSF modified" pair, one row instead of two.
        """
        while self._other_scenery_rows.count():
            item = self._other_scenery_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        covering = []
        if tile is not None:
            covering = [
                pack
                for pack in self._scenery_packs
                if pack.kind in ("ortho", "mesh") and pack.covers(*tile)
            ]
        if not covering:
            self._info_layout.setRowVisible(self.other_scenery_row, False)
            return
        for pack in covering:
            row = QWidget()
            rl = QVBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(0)
            name = TwoLineElidedLabel(pack.name)
            name.setToolTip(pack.content_root)
            rl.addWidget(name)
            modified = pack.dsf_modified(*tile)
            detail = "Modified %s" % (
                time.strftime("%d %b %Y %H:%M", time.localtime(modified))
                if modified else "—"
            )
            if pack.status != "enabled":
                detail += " · disabled in X-Plane"
            # Elided for the same reason as the pack name above: the
            # detail line ("DSF modified … · disabled in X-Plane") is
            # wider than the panel on any generous platform font.
            note = ElidedRowLabel(detail)
            note.setStyleSheet("color: gray; font-size: 11px;")
            rl.addWidget(note)
            self._other_scenery_rows.addWidget(row)
        self._info_layout.setRowVisible(self.other_scenery_row, True)

    def _show_side_panel(self, shown):
        """The toolbar's side-panel switch (Mac: the inspector toggle)."""
        self.side_panel.setVisible(shown)
        self.panel_toggle.setToolTip(
            "Hide the side panel" if shown else "Show the side panel")
        if self.prefs.get(SIDE_PANEL_KEY, True) != shown:
            self.prefs[SIDE_PANEL_KEY] = shown
            save_prefs(self.prefs)

    def _set_map_filter(self, hidden, persist=True):
        """Point the map at the Filter menu's items turned off (#2097),
        tick the menu to match and keep the choice per user."""
        self.map.set_map_filter(hidden)
        hidden = self.map.map_filter()
        self.patch_editor.controller.set_layer_hidden(
            not MAPFILTER.shows_patch(hidden))
        self.map_filter_menu.set_hidden(hidden)
        self.map_filter_button.setText(
            "Filter ●" if MAPFILTER.is_filtering(hidden) else "Filter")
        stored = MAPFILTER.dump_hidden(hidden)
        if persist and self.prefs.get(MAP_FILTER_KEY) != stored:
            self.prefs[MAP_FILTER_KEY] = stored
            save_prefs(self.prefs)

    # ------------------------------------------------------------------
    # Mixed-imagery-source badges (docs/specs/qt-backlog-parity2-spec.md
    # §QB3)
    # ------------------------------------------------------------------
    def _refresh_conflict_tiles(self):
        """Re-audit every built tile's textures folder, off the UI thread.

        One directory listing per tile and no stat calls, so a full ortho
        install sweeps in a couple of seconds.  Re-armed on every scan: a
        sweep already running is retired by the generation bump rather
        than interrupted, and its result is discarded when it lands.
        """
        self._conflict_generation += 1
        generation = self._conflict_generation
        snapshot = [
            (tile, info.build_dir, info.provider)
            for (tile, info) in self._built.items()
            if getattr(info, "provider", "") and getattr(info, "build_dir", "")
        ]

        def _worker():
            conflicts = set()
            for (tile, build_dir, provider) in snapshot:
                if generation != self._conflict_generation:
                    return  # a newer scan owns the badges now
                if QTMAP.has_foreign_sources(
                        os.path.join(build_dir, "textures"), provider):
                    conflicts.add(tile)
            self._emit_conflicts(generation, conflicts)

        threading.Thread(target=_worker, daemon=True).start()

    def _reaudit_conflict(self, tile):
        """Re-audit ONE tile and update its badge immediately.

        The hook for anything that changes a tile's textures folder
        without a rescan behind it (a cleanup action, a manual deletion
        the user reports): the warning clears — or appears — at once
        instead of waiting for the next scan to come round.
        """
        info = self._built.get(tile)
        if info is None or not info.provider or not info.build_dir:
            self._conflict_tiles.discard(tile)
            self.map.set_conflicts(self._conflict_tiles)
            self._refresh_conflict_indicator()
            return
        (build_dir, provider) = (info.build_dir, info.provider)
        generation = self._conflict_generation
        known = set(self._conflict_tiles)  # snapshot: the worker never
                                           # reads GUI-thread state

        def _worker():
            conflict = QTMAP.has_foreign_sources(
                os.path.join(build_dir, "textures"), provider)
            if generation != self._conflict_generation:
                return  # a full sweep started meanwhile and owns the set
            conflicts = set(known)
            if conflict:
                conflicts.add(tile)
            else:
                conflicts.discard(tile)
            self._emit_conflicts(generation, conflicts)

        threading.Thread(target=_worker, daemon=True).start()

    # --- cleanup of the unused imagery a source change left behind -----
    def _tile_textures_dir(self, tile):
        """The tile's textures folder, or "" when it has no build dir."""
        info = self._built.get(tile)
        if info is None or not info.build_dir or not info.provider:
            return ""
        return os.path.join(info.build_dir, "textures")

    def _refresh_selection_conflict_offer(self, selection):
        """Show the selection-wide cleanup offer when it has something to
        say: more than one tile selected, at least one of them badged.

        Reads the badge set the scan already swept — no second audit, and
        nothing is stat'ed until the user actually opens the offer.
        """
        conflicted = [t for t in selection if t in self._conflict_tiles]
        show = len(selection) > 1 and bool(conflicted)
        self.selection_conflict_btn.setVisible(show)
        if show:
            text = (
                "⚠ %d selected tile%s mix imagery sources…"
                % (len(conflicted), "" if len(conflicted) == 1 else "s")
            )
            self.selection_conflict_btn.setText(text)
            self.selection_conflict_btn.setToolTip(text)

    def _show_imagery_conflict_dialog(self):
        """The active tile's per-source breakdown, with the cleanup."""
        tile = self.map.active_tile()
        textures = self._tile_textures_dir(tile) if tile else ""
        audit = (
            QTMAP.audit_textures(textures, self._built[tile].provider)
            if textures else None
        )
        if audit is None or not audit.has_conflict:
            # The badge outlived the files (a manual deletion, a rebuild):
            # settle it instead of opening an offer about nothing.
            if tile is not None:
                self._reaudit_conflict(tile)
            return
        lines = [
            "Only one imagery source can be used at a time; this tile's "
            "DSF references %s textures. Images from other sources are "
            "left over from earlier builds and never shown."
            % audit.provider,
            "",
        ]
        current = audit.provider.lower()
        for (provider, count, size) in audit.sources:
            lines.append(
                "%s — %d file%s, %s%s"
                % (provider, count, "" if count == 1 else "s",
                   _fmt_size(size),
                   "  (current)" if provider.lower() == current else "")
            )
        self._offer_texture_cleanup(
            "Multiple imagery sources installed",
            "\n".join(lines),
            audit.foreign_files,
            audit.foreign_bytes,
            "If this tile deliberately mixes sources through imagery "
            "zones, keep them.",
            [tile],
        )

    def _show_selection_conflict_dialog(self):
        """The whole selection's breakdown, with the cleanup."""
        tiles = [
            t for t in sorted(self.map.selection())
            if t in self._conflict_tiles
        ]
        audits = []
        covered = []
        for tile in tiles:
            textures = self._tile_textures_dir(tile)
            audit = (
                QTMAP.audit_textures(textures, self._built[tile].provider)
                if textures else None
            )
            if audit is not None:
                audits.append(audit)
                covered.append(tile)
        combined = QTMAP.CombinedAudit(audits)
        if not combined.has_conflict:
            for tile in tiles:
                self._reaudit_conflict(tile)
            return
        selected = len(self.map.selection())
        message = "\n".join([
            "%d of %d selected tiles carry textures from more than one "
            "source; only each tile's current source is ever shown."
            % (combined.tiles_with_conflict, selected),
            "",
            "In use: %s — %s"
            % (_provider_label(combined.current_providers),
               _fmt_size(combined.current_bytes)),
            "Unused: %s — %s in %d files"
            % (_provider_label(combined.foreign_providers),
               _fmt_size(combined.foreign_bytes),
               len(combined.foreign_files)),
        ])
        self._offer_texture_cleanup(
            "Multiple imagery sources installed",
            message,
            combined.foreign_files,
            combined.foreign_bytes,
            "If a tile deliberately mixes sources through imagery zones, "
            "keep them.",
            covered,
        )

    def _offer_texture_cleanup(self, title, message, files, freed,
                               caveat, tiles):
        """The shared confirm-then-trash step of both cleanup offers.

        Deleting is the Trash, never an unlink: the caveat above is real
        — a tile CAN mix sources on purpose through imagery zones — so a
        wrong answer must stay recoverable.  Every affected tile is
        re-audited afterwards, so the badges settle without a rescan.
        """
        from PySide6.QtCore import QFile

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setText(title)
        box.setInformativeText("%s\n\n%s" % (message, caveat))
        trash = box.addButton(
            "Move %d Unused Image%s to Trash (%s)"
            % (len(files), "" if len(files) == 1 else "s", _fmt_size(freed)),
            QMessageBox.DestructiveRole,
        )
        box.addButton("Keep", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not trash:
            return
        failed = 0
        for path in files:
            if not QFile.moveToTrash(path):
                failed += 1
        moved = len(files) - failed
        print(
            "Moved %d unused imagery file%s to the Trash%s."
            % (moved, "" if moved == 1 else "s",
               "" if not failed else
               " (%d could not be moved)" % failed)
        )
        for tile in tiles:
            self._reaudit_conflict(tile)

    def _emit_conflicts(self, generation, conflicts):
        """Hand a sweep's result to the GUI thread.

        A sweep can outlive the window that started it (the app quitting
        mid-audit); emitting on a deleted bridge would take the worker
        thread down with a RuntimeError nobody is there to see.
        """
        try:
            self._bridge.conflicts_ready.emit((generation, conflicts))
        except RuntimeError:
            pass

    def _on_conflicts_ready(self, payload):
        """A finished sweep, back on the GUI thread."""
        (generation, conflicts) = payload
        if generation != self._conflict_generation:
            return
        self._conflict_tiles = set(conflicts)
        self.map.set_conflicts(self._conflict_tiles)
        self._refresh_conflict_indicator()

    def _refresh_stale_tiles(self):
        """Which built tiles no longer fit the airport packs X-Plane draws
        (#1958): after every scan — at launch and whenever Custom Scenery
        changes — off the GUI thread."""
        tiles = [(lat, lon, info.build_dir)
                 for (lat, lon), info in self._built.items()
                 if not QTLEGEND.built_elsewhere(info)
                 and getattr(info, "last_build", None)]
        import O4_Config_Utils as CFG

        scenery = getattr(CFG, "custom_scenery_dir", "") or ""
        if not tiles or not scenery:
            self._on_stale_ready({})
            return
        self._stale_probe.submit(tiles, scenery)

    def _on_stale_ready(self, stale):
        self.map.set_stale(stale)
        tile = self.map.active_tile()
        self.tile_stale_row.show_verdict(tile, stale.get(tile) if tile else None)

    def _refresh_conflict_indicator(self, tile=None):
        """The info panel's half of the badge: the active tile's Imagery
        row says so when its textures folder mixes sources."""
        if tile is None:
            tile = self.map.active_tile()
        info = self._built.get(tile) if tile is not None else None
        if info is None:
            self.imagery_conflict_btn.setVisible(False)
            return
        conflicted = tile in self._conflict_tiles
        self.imagery_conflict_btn.setVisible(conflicted)
        # the cfg's provider, else what the textures or the imagery
        # record carry (#1334; mac-app parity: TileImageryChoice)
        line = _imagery_line(info)
        self.info_provider.setText(
            ("%s  ⚠ mixed" % line) if conflicted else line
        )
        self.info_provider.setToolTip(
            "This tile's textures folder also holds imagery from another "
            "source. Only the source above is used; the rest is disk "
            "space a rebuild left behind."
            if conflicted else ""
        )

    def _on_scenery_changed(self):
        """A settled burst of Custom Scenery changes.  A scan already
        running reads the new state; a build rescans when its run ends."""
        if not self._scanning and not self._building:
            self.refresh_tiles()

    def refresh_tiles(self):
        import O4_Config_Utils as CFG

        # Fresh accumulators per scan: the display keeps showing the old
        # overlay until ScanDone swaps the authoritative result in, so
        # deleted tiles vanish exactly when the scan completes (the same
        # contract the one-shot scan had).
        self._scan_built = {}
        self._scan_installed = set()
        self._scan_world = {}
        self._scan_publish.reset()
        self._scan_status_rate.reset()
        self._scan_phase_shown = None
        self._scanning = True
        working_dir = self.working_dir()
        self._scan_dirs = (working_dir, CFG.custom_scenery_dir)
        self._scenery_watcher.watch(CFG.custom_scenery_dir)
        self._session.scan(working_dir, CFG.custom_scenery_dir)
        # An already-shown "(not built)" verdict is stale the moment a
        # rescan starts — repaint the active tile as pending.
        self._active_changed(self.map.active_tile())

    # ------------------------------------------------------------------
    # Engine event dispatch (the view renders; the session computes)
    # ------------------------------------------------------------------
    def _on_engine_event(self, event):
        handler = self._event_handlers.get(type(event))
        if handler is not None:
            handler(event)

    def start_imagery_status_check(self):
        """The launch-time imagery liveness check (#1345): one sample per
        source on engine worker threads; ImagerySourceStatus events grey
        out the sources that do not answer.  Started by the entry point
        after the window shows, never by the constructor (tests build
        windows and may not reach the network)."""
        from o4_engine.imagery_commands import start_imagery_source_status
        start_imagery_source_status(self._session._emit)

    # -- Imagery on demand (#1992 P4) -----------------------------------
    def sync_imagery_follow(self):
        """Start the follow job when it is wanted (the world switch is on,
        or the on-demand index holds textures: ``follow_wanted``, #2019)
        and the user has not stopped it; the switch says only how NEW
        builds are made, so turning it off never stops the job.  The line
        shows while it is wanted or runs.  Called by the entry point after
        the window shows and after Settings closes — never by the
        constructor (tests build windows and may not reach the network).
        Swift: ``BuildModel.syncImageryFollow``."""
        from o4_engine import imagery_commands as CMDS
        enabled = CMDS.follow_settings()["enabled"]
        QTONDEMAND_BUILD.apply(self, enabled)       # RULINGS 2026-11-10e (1)
        wanted = CMDS.follow_wanted()
        running = CMDS.follow_running()
        if wanted and not running and not self._follow_stopped_by_user:
            self._start_imagery_follow()
            running = True
        else:
            # build-ahead runs whenever the World pack is installed, follow
            # job or not (as the JSONL imagery_follow_start does, #2019)
            from o4_engine import world_job_run as WORLD_JOB
            WORLD_JOB.autostart(self._session)
        self.follow_line.set_running(running)
        self.follow_line.setVisible(wanted or running)

    def _start_imagery_follow(self):
        from o4_engine import imagery_commands as CMDS
        session = self._session            # never the window (see below)
        # The follow job holds only the tiles a build has queued or is
        # building; build-ahead starts beside it when it may (World spec
        # §8.7, W2) -- as the JSONL imagery_follow_start does.
        CMDS.start_imagery_follow(session._emit,
                                  busy=session.building_tiles,
                                  working_dir=self.working_dir())
        from o4_engine import world_job_run as WORLD_JOB
        WORLD_JOB.autostart(session)

    def _stop_imagery_follow(self):
        from o4_engine import imagery_commands as CMDS
        if CMDS.follow_running():
            # The job's last status ("stopped") arrives as an event.
            threading.Thread(target=CMDS.stop_imagery_follow, daemon=True,
                             name="o4-imagery-follow-stop").start()

    def _toggle_imagery_follow(self, start):
        """The line's Follow X-Plane / Stop Following."""
        self._follow_stopped_by_user = not start
        if start:
            self._start_imagery_follow()
        else:
            self._stop_imagery_follow()
        self.follow_line.set_running(start)

    def _reload_scenery(self):
        """The follow line's "Reload scenery" (#2019): the engine command
        ``scenery_reload``, off the UI thread; the only way this app asks
        X-Plane to reload (owner 2026-11-12T14:34Z)."""
        from o4_engine import reload_offer as RELOAD
        threading.Thread(target=RELOAD.scenery_reload, daemon=True,
                         name="o4-scenery-reload").start()

    def _make_core_row(self, tile):
        """A background core sharpening's row (#2039), the build rows'
        icon, colours and margins."""
        row = QTCORES.CoreRow(tile, stop_sign_icon(), STOP_ICON_PT,
                              TONE_COLORS, ROW_SMALL_PX,
                              QTACT.row_margins(self.style()))
        row.stop_requested.connect(self._stop_imagery_cores)
        return row

    def _on_imagery_cores_progress(self, event):
        """Its tile's row at the foot of Activity (twin:
        ``BuildActivityModel.showCores``)."""
        if self._core_rows.show(event):
            self.activity_list.place_cores(self._core_rows.rows())
            self._sync_run_list()

    def _stop_imagery_cores(self, tile):
        """The row's stop (twin: ``BuildModel.stopImageryCores``)."""
        from o4_engine.imagery_core_rows import stop
        stop(*tile)

    def _on_imagery_follow_status(self, event):
        self.follow_line.show_status(event)
        self.live_preview.follow_landed(getattr(event, "landed", None))  # #2001
        self.follow_line.setVisible(True)
        self.fly_offer.observe(event, self.mode())

    def _show_tile_pin(self, tile, info):
        self.favorite_star.show_tile(tile, info)

    def _pin_tile(self, request):
        """A Favorite star (the tile pane's or the map's, #2033):
        ``imagery_pin`` -- a build running or not -- then the tiles
        rescan (the pane, the map and the Library read it from the
        tile).  Both stars show the asked state at once (#2228) and go
        back only if the engine refuses."""
        lat, lon, pinned = request
        self._show_favorite((lat, lon), pinned)
        QTONDEMAND.pin_tile(lat, lon, pinned, self._bridge.pin_done,
                            busy=lambda: bool(self._building),
                            working_dir=self.working_dir())

    def _show_favorite(self, tile, pinned):
        self.map.set_favorite(tile, pinned)
        if self.map.active_tile() == tuple(tile):
            self.favorite_star.set_pinned(pinned)

    def _on_pin_done(self, result):
        if isinstance(result, Exception):
            if isinstance(result, QTONDEMAND.PinRefused):
                self._show_favorite(result.tile, not result.pinned)
            print(str(result))
            return
        print(QTONDEMAND.TEXT.pin_done(result))
        if self.map.active_tile() is not None and result.get("tile") == (
                FNAMES.short_latlon(*self.map.active_tile())):
            self.favorite_star.set_pinned(result.get("pinned", False))
        self.refresh_tiles()

    def _on_imagery_source_status(self, event):
        self._imagery_status[event.code] = (event.status, event.reason)
        self._refresh_imagery_menus()

    def _refresh_imagery_menus(self):
        """Labels, tooltips and enabled flags of both imagery menus from
        the launch status and (Build box) the selected tiles' coverage."""
        tiles = sorted(self.map.selection())
        QTIMENU.apply_status(self.imagery_combo, QTIMENU.menu_entries(
            self._imagery_rows, self._imagery_status, for_map=False, tiles=tiles))
        QTIMENU.apply_status(self.map_provider_combo, QTIMENU.menu_entries(
            self._imagery_rows, self._imagery_status, for_map=True))
        if getattr(self, "fly_pane", None) is not None:
            QTIMENU.apply_status(self.fly_pane.photo_source_combo,
                                 QTIMENU.menu_entries(self._imagery_rows,
                                                      self._imagery_status,
                                                      for_map=False))

    def _on_scan_progress(self, event):
        # A new phase shows at once, its count at most once a second (#2055).
        if (event.phase != self._scan_phase_shown
                or self._scan_status_rate.should_publish(time.monotonic())):
            self._scan_phase_shown = event.phase
            self.map.set_scan_status(event.phase, event.done, event.total)

    def _on_scan_batch(self, event):
        self._scan_built.update(event.built)
        self._scan_installed.update(event.installed)
        world = QTWORLD.from_wire(getattr(event, "world", ()))
        # What the World pack draws (#2024), streamed like the rest.
        self._scan_world.update(world)
        # The active tile stops being "(scanning…)" the moment its own
        # result streams in; the rest reaches the map at most once a
        # second (#2055).  ScanDone swaps in the truth.
        active = self.map.active_tile()
        mine = active is not None and (active in event.built or active in world)
        if not (self._scan_publish.should_publish(time.monotonic()) or mine):
            return
        if self._scan_world:
            self.map.set_world({**self.map.world(), **self._scan_world})
        self._built.update(self._scan_built)
        self._installed.update(self._scan_installed)
        self.map.set_built(self._built)
        self._refresh_empty_state()
        self.map.set_installed(self._installed)
        if mine:
            self._active_changed(active)

    def _on_scan_done(self, event):
        self._scanning = False
        self._built = dict(self._scan_built)
        self._installed = set(self._scan_installed)
        self.map.set_world(self._scan_world)
        self.map.clear_scan_status()
        self._push_overlays()
        # The truth, filed under the folder pair it was scanned against:
        # next launch draws it before the engine has booted.
        if self._scan_dirs is not None:
            save_scan_cache(self._built, self._installed, *self._scan_dirs,
                            world=self._scan_world)
        # Badges follow the authoritative built set, never a partial one:
        # a mid-scan sweep would audit tiles the swap is about to drop.
        self._refresh_conflict_tiles()
        self._refresh_customized_tiles()
        self._refresh_custom_patch_tiles()
        self._refresh_stale_tiles()
        # Same rule for the other-scenery survey: its exclusion list IS
        # the built set, so a partial one would draw our own tiles as
        # somebody else's coverage.
        self._refresh_scenery_packs()

    def _push_overlays(self):
        self.map.set_built(self._built)
        self.console_drawer.refresh_history()
        self._refresh_empty_state()
        self.map.set_installed(self._installed)
        self._active_changed(self.map.active_tile())

    def _install_package(self):
        """File ▸ Install Package…: choose a package and offer it (#2014)."""
        import O4_Qt_Tile_Package as QTPKG
        from PySide6.QtWidgets import QFileDialog

        path = QFileDialog.getOpenFileName(
            self, "Install Package", "", "XPTerrainBuilder package (*.xptb *.xptbundle)")[0]
        if path:
            QTPKG.offer(self, [path])

    def _selection_changed(self):
        sel = self.map.selection()
        if hasattr(self, "export_package_action"):
            self.export_package_action.setEnabled(bool(sel))
        self._refresh_customized_tiles(sel)
        self._show_pack_choices_wait()          # #2200: the active tile's
        self._search_tags = {
            t: c for t, c in self._search_tags.items() if t in sel
        }
        self._sync_build_controls_to_selection(sel)
        self._update_build_summary(sel)
        self.console_drawer.set_selection(sel, self.map.active_tile())
        # The run list shows the same selection, natively (#1537).
        self.activity_list.show_selected(sel)

    def _sync_build_controls_to_selection(self, selection):
        """Point the Imagery combo and the build detail level at the
        selection's config.

        Tiles whose per-tile config records build provenance
        (``default_website`` / ``default_zl``), else whose textures name
        their imagery (#1334), drive the build controls:
        one agreed value is selected outright.  Disagreeing sources
        unresolve the Imagery combo (it shows "--") and
        :meth:`start_build` refuses to run until the user picks one;
        disagreeing detail levels, and tiles with no recorded one, show
        the Settings default (#1539: an adopted zoom is never written to
        it).  Tiles with no recorded source leave the Imagery combo alone.

        The sync runs once per selection: panel refreshes on an UNCHANGED
        selection (scan results streaming in, build bookkeeping) must not
        snap the combos back to the recorded provenance after the user
        deliberately picked a different value for the next build.  A
        selected tile whose scan result arrives AFTER the selection (at
        launch, while a build slows the scan) re-arms it once — the Mac's
        ``TileImageryAdoption``.
        """
        self._refresh_imagery_menus()
        selection_key = (self.working_dir(), frozenset(selection),
                         frozenset(t for t in selection if t in self._built))
        if selection_key == self._combos_synced_to:
            return
        self._combos_synced_to = selection_key
        websites = set()
        zooms = {}
        for lat, lon in selection:
            website, zooms[(lat, lon)] = self._recorded_build(lat, lon)
            if website:
                websites.add(website)
        _sync_combo_to_agreed_value(self.imagery_combo, websites)
        # One agreed detail level is adopted for the next build (the Mac
        # app's adoptActiveTileConfig); disagreement keeps the setting.
        # A never-built tile counts as the default (#1539; RULINGS
        # 2026-10-28j (2)), so it can agree or disagree with the others.
        self._adopted_zl = None
        self._selection_zl = None
        merged = SEL.selection_zoom(
            zooms.values(), _zoom_level(self.prefs.get("zl"), 16))
        if merged is not SEL.CONFLICT and any(
                zl is not None for zl in zooms.values()):
            self._adopted_zl = merged

    def _recorded_build(self, lat, lon):
        """The tile's recorded imagery source and detail level: its cfg's
        build provenance (``default_website`` / ``default_zl``), else
        what its textures carry (#1334, TINFO.effective_imagery — the
        Mac's TileImageryChoice).  A detected source that did not answer
        at launch is not adopted (#1345).  ``("", None)``: never built."""
        import O4_Settings_Model as SM

        raw = SM.read_tile_raw(lat, lon, self.output_dir()) or {}
        website = raw.get("default_website", "").strip()
        zoomlevel = str(raw.get("default_zl", "")).strip()
        info = self._built.get((lat, lon))
        choice = TINFO.effective_imagery(info) if info is not None else None
        if not website and choice and choice[2] == TINFO.SOURCE_DETECTED \
                and self._imagery_status.get(choice[0], ("", ""))[0] != "offline":
            website = choice[0]
            if not zoomlevel and choice[1] is not None:
                zoomlevel = str(choice[1])
        return website, _zoom_level(zoomlevel, None) if zoomlevel else None

    def _recorded_zooms(self, tiles):
        """Each tile's recorded detail level (None: never built)."""
        return {tuple(tile): self._recorded_build(*tile)[1] for tile in tiles}

    def _imagery_picked(self, _index):
        """The user chose a source: a scan result arriving later for the
        selection no longer re-arms the sync (the Mac's
        ``TileImageryAdoption.userPicked``)."""
        if self._combos_synced_to is not None:
            out, selection, _known = self._combos_synced_to
            self._combos_synced_to = (out, selection, selection)

    def _update_build_summary(self, sel=None):
        if sel is None:
            sel = self.map.selection()
        n = len(sel)
        self._schedule_plan_estimate()
        if not n:
            self.build_summary.setText("No tiles selected")
        else:
            summary_text = "%d tile%s%s" % (
                n, "s" if n > 1 else "",
                QTAIRPORTS.summary_suffix(self.airports_card.card))
            try:
                import O4_Airport_Elevation_Insets as ELEVATION_PROVIDERS

                covered = ELEVATION_PROVIDERS.tiles_with_inset_coverage(sel)
                if covered and n == 1:
                    summary_text += " · airport lidar available"
                elif covered and len(covered) == n:
                    summary_text += " · airport lidar on all"
                elif covered:
                    summary_text += " · airport lidar on %d" % len(covered)
            except Exception:
                pass
            in_run = sum(1 for t in sel if self._tile_in_active_run(t))
            if in_run:
                summary_text += " · %d in current run" % in_run
            self.build_summary.setText(summary_text)
        self._refresh_selection_conflict_offer(sel)
        cells = sorted(tuple(t) for t in sel)
        if cells != getattr(self, "_airports_card_cells", None):
            # The Airports card follows the selection (#818).
            self._airports_card_cells = cells
            self.airports_card.request(cells, self.output_dir())
        self.selection_label.setText("%d selected" % n if n else "")
        if self._building and n:
            # A run is in progress: the button appends to it — counting
            # only tiles NOT already queued or building, so it can never
            # hand the engine a second copy of the same tile.
            fresh = sum(
                1 for t in sel if not self._tile_in_active_run(t))
            self.build_btn.setText(
                "＋ Queue %d tile%s" % (fresh, "s" if fresh > 1 else "")
                if fresh else "＋ Queue")
            self.build_btn.setEnabled(fresh > 0)
            self.build_btn.setToolTip(
                "" if fresh else
                "The selected tiles are already queued or building in "
                "the current run.")
            self._show_build_block(None)
        else:
            self.build_btn.setText(
                "▶ Build %d tile%s" % (n, "s" if n > 1 else "")
                if n else "▶ Build")
            blocked = (self.xplane_block_reason()
                       or self.plan_panel.blocking_reason())
            self.build_btn.setEnabled(blocked is None)
            self.build_btn.setToolTip(blocked or "")
            self._show_build_block(blocked)

    # ------------------------------------------------------------------
    # Build cost (#820): the engine's plan_estimate for the next press
    # ------------------------------------------------------------------
    def _plan_tiles(self):
        """The tiles the next Build press would hand the engine."""
        selection = sorted(self.map.selection())
        if QTONDEMAND_BUILD.skips_built(self):
            selection = [t for t in selection if t not in self._built]
        return [t for t in selection if not self._tile_in_active_run(t)]

    def _schedule_plan_estimate(self, *_args):
        if hasattr(self, "_plan_timer"):
            self._plan_timer.start()

    def _request_plan_estimate(self):
        tiles = self._plan_tiles()
        # the overlay step is the engine's to add (#2021)
        steps = (self.chk_vector.isChecked(), self.chk_imagery.isChecked(),
                 False)
        self._plan_request += 1
        if not tiles or not any(steps):
            self.plan_panel.clear()
            self._update_build_button_only()
            return
        self.plan_panel.show_pending()
        try:
            self._plan_command()(
                tiles=[list(t) for t in tiles],
                provider=self.imagery_combo.currentText(),
                zoomlevel=self.build_zl,
                custom_build_dir=self.output_dir(),
                do_vector=steps[0], do_imagery=steps[1], do_overlays=steps[2],
                request=self._plan_request)
        except Exception as error:
            self.plan_panel.show_error(str(error))

    def _plan_command(self):
        """The engine's ``plan_estimate`` handler, from the ONE command
        table (``o4_engine.jsonl.command_table``), never re-spelled."""
        if getattr(self, "_plan_handler", None) is None:
            from o4_engine import jsonl

            self._plan_handler = jsonl.command_table(self._session)["plan_estimate"]
        return self._plan_handler

    def _on_plan_estimate_ready(self, event):
        if event.request != self._plan_request:
            return  # an answer to a selection that has since changed
        if event.error or event.result is None:
            self.plan_panel.show_error(event.error or "the engine sent none")
        else:
            self.plan_panel.show_result(event.result)
        self._update_build_button_only()

    def _update_build_button_only(self):
        """Re-apply the refusal after a new estimate (idle runs only:
        a queued batch joins a run whose space is already spoken for)."""
        if self._building:
            return
        blocked = (self.xplane_block_reason()
                   or self.plan_panel.blocking_reason())
        self.build_btn.setEnabled(blocked is None)
        self.build_btn.setToolTip(blocked or "")
        self._show_build_block(blocked)

    def _show_build_block(self, reason):
        """The Build box's visible why-not line; hidden when Build is on."""
        self.build_block_label.setText(reason or "")
        self.build_block_label.setVisible(bool(reason))

    def _refresh_empty_state(self):
        """The no-selection explanation (#828), with the how-to-start
        line while nothing is built (and no scan is still looking)."""
        text = (GUIDE.EMPTY_SELECTION_TEXT + "\n\nSearch your airport in "
                "the toolbar, or click its square on the map — Ctrl-click "
                "adds, Shift-click selects a range.")
        if not self._built and not getattr(self, "_scanning", False):
            text += "\n\n" + GUIDE.NOTHING_BUILT_TEXT
        self.empty_state.setText(text)
        self.empty_state.setVisible(self.map.active_tile() is None)

    def _map_hint_dismissed(self, dismissed):
        """Persist the hint's state (#828) — a dismissed hint stays
        dismissed across launches."""
        self.prefs[GUIDE.HINT_DISMISSED_PREF] = bool(dismissed)
        save_prefs(self.prefs)

    def set_text_scale(self, value, save=True):
        """View > Bigger / Smaller / Actual Size (#827): scale every
        panel's text and the map's labels; remembered between launches."""
        scale = QTTEXT.apply_text_scale(value)
        actions = getattr(self, "_text_scale_actions", {})
        if actions:
            actions["bigger"].setEnabled(scale < TEXTSCALE.STEPS[-1])
            actions["smaller"].setEnabled(scale > TEXTSCALE.STEPS[0])
            actions["actual"].setEnabled(scale != TEXTSCALE.DEFAULT)
        if getattr(self, "map", None) is not None:
            self.map.viewport().update()
        if save:
            self.prefs[TEXTSCALE.PREF_KEY] = scale
            save_prefs(self.prefs)
        return scale

    def show_tips(self):
        """Help > Show Tips: the map hint again (#828)."""
        self.map_hint.apply(GUIDE.SHOW_TIPS)

    def _tile_folder(self, tile):
        """The tile's build folder: the scan's, else where a build puts it."""
        info = self._built.get(tile)
        if info is not None and info.build_dir:
            return info.build_dir
        return FNAMES.build_dir(tile[0], tile[1], self.output_dir())

    def _tile_reveal_path(self, tile):
        """What the tile menu's "Show in Finder" reveals: the tile's DSF in
        the World pack when its folder holds only records (#2027), else
        :meth:`_tile_folder`."""
        world = self.map.world().get(tuple(tile))
        return (WORLD_TEXT.world_dsf(self._built.get(tuple(tile)), world)
                or self._tile_folder(tile))

    def _tile_menu(self, lat, lon, global_pos):
        """Right-click on a tile (#938): its menu at the pointer, after
        the copy items (#1281, #1314) and "Insert shape" (#1314); in patch
        Edit mode it starts with "Slice" (#1318)."""
        pos = self.map.viewport().mapFromGlobal(global_pos)
        at = self.patch_editor.lat_lon_at(pos.x(), pos.y())
        world = self.map.world().get((lat, lon))
        fields = world.fields() if world is not None else None
        menu = QTTILEMENU.tile_menu(
            self, lat, lon, self._tile_reveal_path((lat, lon)),
            self.patch_editor.context_actions(at),
            export_package=lambda: self._export_package_at((lat, lon)),
            use_here=((WORLD_TEXT.use_on(fields),
                       lambda use: self._set_use_here((lat, lon), use))
                      if WORLD_TEXT.use_offered(fields) else None))
        self.patch_editor.add_copy_actions(menu, pos.x(), pos.y())
        self.patch_editor.add_to_menu(menu)
        menu.exec(global_pos)

    def _set_use_here(self, tile, use: bool):
        """The tile menu's "Use XPTerrainBuilder here" (#2100): the
        engine's ``world_tile_use`` in process (a few renames); its note
        in the status bar, then the map rescans."""
        import O4_Config_Utils as CFG
        import O4_Qt_Tile_Use as QTUSE

        self._status(QTUSE.set_use(tile, use, CFG.custom_scenery_dir or ""))
        self.refresh_tiles()

    def _export_package_at(self, tile):
        """The tile menu's Export Package… (#2014): the selection when the
        clicked tile is in it, else that tile."""
        import O4_Qt_Tile_Package as QTPKG

        selection = set(self.map.selection())
        QTPKG.export(self, sorted(selection) if tile in selection else [tile])

    def _active_changed(self, tile):
        self._selection_changed()
        self._refresh_empty_state()
        if tile is None:
            self.info_group.setVisible(False)
            return
        lat, lon = tile
        self.info_group.setVisible(True)
        self.info_title.setText(
            "<b>Tile %s</b>" % FNAMES.short_latlon(lat, lon)
        )
        self.info_title.setToolTip(self.info_title.text())
        info = self._built.get(tile)
        import O4_Config_Utils as CFG
        world = self.map.world().get(tile)
        self.tile_world_row.scenery_dir = CFG.custom_scenery_dir or ""
        self.tile_world_row.show_world(tile, world)

        # Other installed ortho/mesh packages covering this tile, and the
        # legacy-config offer — both read state already in hand, so they
        # render inline rather than through a probe.
        self._refresh_other_scenery(tile)
        self._refresh_legacy_config(tile)
        self._refresh_custom_settings(tile)
        self._refresh_custom_patch(tile)

        # Reanchor probe (worker thread: one sidecar stat per pack in
        # Custom Scenery); the row stays hidden until a result for THIS
        # tile arrives through the bridge.
        self._info_layout.setRowVisible(self.modified_airports_row, False)
        self._modified_airport_packs = []
        if CFG.custom_scenery_dir:
            self._reanchor_probe.submit(tile, CFG.custom_scenery_dir)

        # The elevation rows populate for built AND unbuilt tiles: what
        # data a build WOULD use matters most before building.
        try:
            import O4_Settings_Model as SM

            raw = SM.read_tile_raw(lat, lon, self.output_dir()) or {}
            (base_text, lidar_text) = _elevation_row_texts(
                lat,
                lon,
                info.custom_dem if info else "",
                raw.get("elevation_level") or "auto",
            )
        except Exception:
            (base_text, lidar_text) = ("?", "?")
        built_with = getattr(info, "elevation", "") if info else ""
        self.info_elevation.setText(built_with or base_text)
        self.info_airport_lidar.setText(lidar_text)
        # Manual-setup affordance (CONTROLLER): ask the model which
        # manual-download sources could serve this tile and are not set
        # up yet; the view only renders what it is handed.
        try:
            import O4_Airport_Elevation_Insets as ELEVATION_PROVIDERS

            self._manual_elevation_entries = [
                entry
                for entry in (
                    ELEVATION_PROVIDERS.manual_elevation_setup_for_tile(
                        lat, lon
                    )
                )
                if not entry["already_dropped"]
            ]
        except Exception:
            self._manual_elevation_entries = []
        self.manual_elevation_btn.setVisible(
            bool(self._manual_elevation_entries)
        )

        self.missing_textures_row.check(
            tile if info is not None else None,
            getattr(info, "build_dir", "") if info is not None else "")
        self.imagery_freshness_row.check(tile, info)
        import O4_Config_Utils as CFG
        self.mesh_order_row.check(
            tile if info is not None else None,
            getattr(info, "build_dir", "") if info is not None else "",
            getattr(CFG, "custom_scenery_dir", "") or "")
        if info is None:
            # While a scan streams in, absence only means "not scanned
            # yet" — a built tile must not flash as "(not built)".
            pending = self._scanning
            for w in (
                self.info_provider,
                self.info_mesh,
                self.info_imagery,
                self.info_built_by,
                self.info_size,
            ):
                w.setText("…" if pending else "—")
            self.tile_path_row.show_info(None)
            self._show_build_airports(None)
            self.tile_stale_row.show_verdict(None, None)
            self._show_tile_pin(None, None)
            # Held by the World pack (a placeholder too): ours, not
            # "not built" (mac-app parity: BuildPane.titleSuffix).
            held = world is not None and world.state != "nothing"
            self.info_title.setText(
                self.info_title.text()
                + ("  " + WORLD_TEXT.TITLE_IN_WORLD if held
                   else "  (scanning…)" if pending
                   else "  (not built)")
            )
            self.info_title.setToolTip(self.info_title.text())
            self.install_check.setEnabled(False)
            self.install_check.setChecked(False)
            return
        self._refresh_conflict_indicator(tile)
        self.info_mesh.setText(_fmt_date(info.mesh_date))
        self.info_imagery.setText(_fmt_date(info.imagery_date))
        self.info_built_by.setText(TINFO.with_built_by(info).built_by or "—")
        self._show_build_airports(info)
        self.tile_path_row.show_info(info, world)
        self.tile_stale_row.show_verdict(tile, self.map.stale().get(tile))
        self._show_tile_pin(tile, info)
        if info.size_bytes is None:
            self.info_size.setText("computing…")
            threading.Thread(
                target=self._compute_size_async, args=(info,), daemon=True
            ).start()
        else:
            self.info_size.setText(_fmt_size(info.size_bytes))
        can_link = bool(CFG.custom_scenery_dir)
        self.install_check.setChecked(tile in self._installed)
        physical = False
        if can_link:
            try:
                physical = (
                    LINKS.link_status(
                        lat, lon, info.build_dir, CFG.custom_scenery_dir
                    )
                    is LINKS.LinkStatus.PHYSICAL
                )
            except OSError:
                pass
        # Only a tile that is queued or building RIGHT NOW locks its
        # install toggle — other tiles stay reviewable during a run.
        self.install_check.setEnabled(
            can_link and not physical
            and not self._tile_in_active_run(tile)
        )
        if not can_link:
            self.install_check.setToolTip(
                "Set your X-Plane folder in Settings to install tiles."
            )
        elif physical:
            self.install_check.setToolTip(
                "This tile's folder lives directly in Custom Scenery, so it "
                "is always installed. To manage it as a link, move the "
                "folder elsewhere first."
            )
        else:
            self.install_check.setToolTip("")

    def _show_build_airports(self, info) -> None:
        """The rows of what the build stood its airports on and graded
        (``TileInfo.airport_elevation`` / ``airports``); hidden when the
        tile's records name none or no tile is shown."""
        for label, text in ((self.info_airport_elevation,
                             getattr(info, "airport_elevation", "")),
                            (self.info_airports,
                             getattr(info, "airports", ""))):
            label.setText(text or "—")
            label.setToolTip(text or "")
            self._info_layout.setRowVisible(label, bool(text))

    def _advanced_toggled(self, shown):
        """The Build box's plumbing, collapsed by default (#818)."""
        self.advanced_box.setVisible(bool(shown))
        self.advanced_toggle.setText(("▾ " if shown else "▸ ") + "Advanced")

    def _compute_size_async(self, info):
        try:
            TINFO.compute_size(info)
        except Exception:
            return
        self._bridge.size_computed.emit()

    def _refresh_modified_airports(self):
        """Re-read the active tile's Modified airports rows (a worker
        probe, as the tile selection runs it)."""
        import O4_Config_Utils as CFG

        tile = self.map.active_tile()
        if tile is not None and CFG.custom_scenery_dir:
            self._reanchor_probe.submit(tile, CFG.custom_scenery_dir)

    def _on_reanchor_ready(self, payload):
        tile, packs = payload
        if tile != self.map.active_tile():
            return  # stale probe: the user moved on
        self._modified_airport_packs = list(packs)
        self._pack_rows_busy = [self._pack_row_busy(p) for p in packs]
        while self._modified_airport_rows.count():
            item = self._modified_airport_rows.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if not packs:
            self._info_layout.setRowVisible(
                self.modified_airports_row, False)
            return
        for pack in packs:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(4)
            objects = pack.get("objects", 0)
            # Elided: a pack name is arbitrarily long and this row lives
            # in the fixed-width panel (a plain QLabel here would make
            # the longest installed pack name the panel's minimum).
            label = ElidedRowLabel(pack["pack_name"])
            tip = ("%d object file%s reseated to this tile's rebuilt "
                   "ground (originals kept as .anchor_bak backups)."
                   % (objects, "s" if objects != 1 else ""))
            repaired = pack.get("repaired", 0)
            if repaired:
                # #1978: the pack health check (the mac row's twin text)
                tip += (" %d vendor defect%s repaired (originals kept)."
                        % (repaired, "s" if repaired != 1 else ""))
            label.setToolTip(tip)
            rl.addWidget(label, 1)
            if pack.get("read_only"):
                # #2174: left read-only (Not now) — its words, Ask again
                label.setToolTip("%s — %s" % (pack["pack_name"], QTRO.ROW_STATUS))
                for w in QTRO.row_widgets(
                        lambda p=pack: self._ask_pack_readonly(p)):
                    rl.addWidget(w, 0, Qt.AlignRight)
                self._modified_airport_rows.addWidget(row)
                continue
            busy = self._pack_row_busy(pack)
            if pack.get("forests", 0):
                # #1360: the pack's 3D trees, undone on their own (the mac
                # row's twin button)
                trees = QToolButton()
                trees.setAutoRaise(True)
                trees.setText("🌲")
                trees.setFixedSize(18, 18)
                trees.setEnabled(not busy)
                trees.setToolTip(
                    _PACK_ROW_WAIT if busy
                    else QTFOREST.UNDO_HELP)
                trees.clicked.connect(
                    lambda _checked=False, p=pack: self._undo_pack_forests(p))
                rl.addWidget(trees, 0, Qt.AlignRight)
            # #1707: Optimise pack, or its Undo (the mac row's twin button)
            optimised = bool(pack.get("optimised", 0))
            opt = QToolButton()
            opt.setAutoRaise(True)
            opt.setText("↺⚡" if optimised else "⚡")
            opt.setFixedHeight(18)
            opt.setEnabled(not busy)
            opt.setToolTip(
                _PACK_ROW_WAIT if busy
                else QTOPT.UNDO_HELP if optimised else QTOPT.OPTIMISE_HELP)
            opt.clicked.connect(
                lambda _checked=False, p=pack, u=optimised:
                self._pack_optimise_from_row(p, u))
            rl.addWidget(opt, 0, Qt.AlignRight)
            # owner 2026-11-15T13:12Z: Adjust… — change what is hidden or
            # optimised, beside Revert (the mac row's twin button)
            adjust = QToolButton()
            adjust.setAutoRaise(True)
            adjust.setText(QTADJ.ADJUST_BUTTON)
            adjust.setFixedHeight(18)
            # #2303: Adjust… opens the report (a read) during any run;
            # only its Apply writes, refused by the engine with the reason
            adjust.setToolTip(QTADJ.ADJUST_HELP)
            adjust.clicked.connect(
                lambda _checked=False, p=pack: self._adjust_pack_from_row(p))
            rl.addWidget(adjust, 0, Qt.AlignRight)
            undo = QToolButton()
            undo.setAutoRaise(True)
            undo.setIcon(self.style().standardIcon(
                QStyle.SP_ArrowBack))
            undo.setFixedSize(18, 18)
            undo.setEnabled(not busy)
            undo.setToolTip(
                _PACK_ROW_WAIT if busy else
                "Revert to default: restores this package's original "
                "object files from the reseater's backups."
            )
            undo.clicked.connect(
                lambda _checked=False, p=pack:
                self._revert_modified_pack(p)
            )
            rl.addWidget(undo, 0, Qt.AlignRight)
            self._modified_airport_rows.addWidget(row)
        self._info_layout.setRowVisible(self.modified_airports_row, True)

    def _pack_row_refused(self, pack):
        """The engine's reason a pack a live run is rewriting must wait
        (``Session.pack_busy_reason``, #2168), printed; False when free."""
        reason = self._session.pack_busy_reason(pack["pack_path"])
        if reason:
            print("Revert of %s waits: %s." % (pack["pack_name"], reason))
        return bool(reason)

    def _revert_modified_pack(self, pack):
        """Put ONE pack's .anchor_bak originals back (engine restore
        semantics: backups stay for the next bake, provenance sidecar
        removed), then re-probe so the row updates."""
        tile = self.map.active_tile()
        if tile is None or self._pack_row_refused(pack):
            return
        import O4_Config_Utils as CFG

        scenery_dir = CFG.custom_scenery_dir

        def work():
            from auto_patch import object_rebake

            try:
                restored = object_rebake.restore(pack["pack_path"])
                print(
                    "Restored %d original object file%s in %s."
                    % (
                        restored,
                        "s" if restored != 1 else "",
                        pack["pack_name"],
                    )
                )
            except Exception as error:
                print(
                    "Revert failed for %s: %s"
                    % (pack["pack_name"], error)
                )
            if scenery_dir:
                probe.submit(tile, scenery_dir)

        probe = self._reanchor_probe
        threading.Thread(target=work, daemon=True).start()

    def _show_manual_elevation_dialog(self):
        """Render the model's manual-setup entries (VIEW only).

        One section per provider: what it is, a clickable download
        page, the numbered steps, and the drop folder with an opener --
        every string comes from the model entry verbatim.
        """
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        entries = self._manual_elevation_entries
        if not entries:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Better elevation data for this tile")
        layout = QVBoxLayout(dialog)
        introduction = QLabel(
            "These sources cover this tile but must be downloaded once "
            "by hand (their file hosts do not allow automatic "
            "downloads). After the files are in place, every build "
            "uses them automatically."
        )
        introduction.setWordWrap(True)
        layout.addWidget(introduction)
        for entry in entries:
            group = QGroupBox(
                "%s — %s %s"
                % (
                    entry["code"],
                    entry["native_resolution"],
                    "tile-wide" if entry["role"] == "base" else
                    "airport lidar",
                )
            )
            group_layout = QVBoxLayout(group)
            link = QLabel(
                '1. Download from <a href="%s">%s</a>'
                % (entry["download_page"], entry["download_page"])
            )
            link.setOpenExternalLinks(True)
            link.setWordWrap(True)
            group_layout.addWidget(link)
            for (number, step) in enumerate(entry["steps"][1:], start=2):
                step_label = QLabel("%d. %s" % (number, step))
                step_label.setWordWrap(True)
                group_layout.addWidget(step_label)
            folder_row = QHBoxLayout()
            folder_label = QLabel(entry["drop_directory"])
            folder_label.setWordWrap(True)
            folder_label.setTextInteractionFlags(
                Qt.TextSelectableByMouse
            )
            folder_row.addWidget(folder_label, 1)
            open_button = QPushButton("Open folder")

            def _open_drop_folder(_checked=False, path=entry["drop_directory"]):
                os.makedirs(path, exist_ok=True)
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))

            open_button.clicked.connect(_open_drop_folder)
            folder_row.addWidget(open_button)
            group_layout.addLayout(folder_row)
            if entry.get("license"):
                license_label = QLabel(
                    "Licence: %s" % entry["license"]
                )
                license_label.setWordWrap(True)
                license_label.setStyleSheet("color: palette(mid);")
                group_layout.addWidget(license_label)
            layout.addWidget(group)
        close_button = QPushButton("Close")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, alignment=Qt.AlignRight)
        dialog.resize(560, min(220 + 200 * len(entries), 640))
        dialog.exec()

    # ------------------------------------------------------------------
    # Customized tile settings (#1350; mac-app parity: BuildPane's
    # "Custom settings" section and MapCanvasView's settings badge).  The
    # engine owns the comparison: O4_Tile_Customizations.
    # ------------------------------------------------------------------
    def _refresh_customized_tiles(self, tiles=None):
        """The map's settings badges: every built and selected tile when
        *tiles* is None, else only *tiles* (a selection change)."""
        import O4_Tile_Customizations as TC

        if tiles is None:
            # Every built tile: off the GUI thread (#2055).
            self._customized_probe.submit(
                sorted(set(self._built) | set(self.map.selection())),
                self.output_dir())
            return
        scope = set(tiles)
        kept = self.map.customized() - scope
        try:
            found = TC.customized_tiles(sorted(scope), self.output_dir())
        except Exception:
            found = set()
        self.map.set_customized(kept | found)

    def _on_customized_ready(self, payload):
        """A worker's badges for ``scope``; a tile outside it keeps its
        badge (a selection change may have set it meanwhile)."""
        scope, found = payload
        self.map.set_customized((self.map.customized() - set(scope)) | found)

    def _refresh_custom_settings(self, tile):
        """The tile pane's Custom settings section for the active tile."""
        import O4_Tile_Customizations as TC

        for label in self._custom_settings_labels:
            self._custom_settings_rows.removeWidget(label)
            label.deleteLater()
        self._custom_settings_labels = []
        self._custom_settings_tile = tile
        rows = []
        if tile is not None:
            try:
                rows = TC.tile_customizations(
                    tile[0], tile[1], self.output_dir())["customizations"]
            except Exception:
                rows = []
        for (index, row) in enumerate(rows):
            label = QLabel(TC.row_text(row))
            _wrap_and_never_widen(label)
            label.setToolTip(TC.row_tooltip(row))
            self._custom_settings_rows.insertWidget(index, label)
            self._custom_settings_labels.append(label)
        self._info_layout.setRowVisible(self.custom_settings_row, bool(rows))
        if tile is not None:
            badges = self.map.customized()
            self.map.set_customized(
                badges | {tile} if rows else badges - {tile})

    # ------------------------------------------------------------------
    # Custom patches (#1229, RULINGS 2026-10-26c; mac-app parity:
    # MapCanvasView's custom-patch band and BuildPane's "Custom patch"
    # row).  The rule is O4_Custom_Patches'.
    # ------------------------------------------------------------------
    def _refresh_custom_patch_tiles(self):
        """The map's custom-patch bands: every tile with a custom patch."""
        import O4_Custom_Patches as CUSTOM_PATCHES

        try:
            rows = CUSTOM_PATCHES.custom_patch_tiles()
        except Exception:
            rows = []
        self.map.set_custom_patched({(r["lat"], r["lon"]) for r in rows})
        self._ask_custom_patch_notices(rows)

    def _ask_custom_patch_notices(self, rows):
        """Once per custom patch (#2179; the Mac app's
        ``CustomPatchNoticeAlert``): which elevation it was built for, and
        "Use our auto patch" or "Keep as made".  Either answer is
        remembered (``O4_Custom_Patches.notice_seen``)."""
        import O4_Custom_Patches as CUSTOM_PATCHES

        if getattr(self, "_asking_custom_patch", False):
            return
        self._asking_custom_patch = True
        try:
            for row in rows:
                for notice in row.get("notices") or ():
                    tile = (row["lat"], row["lon"])
                    box = QMessageBox(QMessageBox.Information,
                                      CUSTOM_PATCHES.CUSTOM_PATCH_TITLE,
                                      notice["text"], parent=self)
                    use = box.addButton(CUSTOM_PATCHES.USE_AUTO_PATCH_TITLE,
                                        QMessageBox.AcceptRole)
                    box.addButton(CUSTOM_PATCHES.KEEP_CUSTOM_PATCH_TITLE,
                                  QMessageBox.RejectRole)
                    box.exec()
                    try:
                        CUSTOM_PATCHES.notice_seen(tile[0], tile[1],
                                                   notice["file"])
                    except (OSError, ValueError):
                        pass
                    if box.clickedButton() is use:
                        self._set_custom_patch_use(
                            {"tile": list(tile), "icao": notice["icao"]},
                            "auto_patch")
        finally:
            self._asking_custom_patch = False

    def _refresh_custom_patch(self, tile):
        """The tile pane's Custom patch row for the active tile."""
        import O4_Custom_Patches as CUSTOM_PATCHES

        self._custom_patch_tile = tile
        (files, rows) = ([], [])
        if tile is not None:
            try:
                files = CUSTOM_PATCHES.custom_patches(tile[0], tile[1])
                rows = CUSTOM_PATCHES.airport_uses(tile[0], tile[1])
            except Exception:
                (files, rows) = ([], [])
        self.custom_patch_label.setText(
            CUSTOM_PATCHES.info_text(files) if files else "")
        self.custom_patch_use.set_rows(rows)
        self._sync_custom_patch_use()
        self._info_layout.setRowVisible(self.custom_patch_row, bool(files))
        if tile is not None:
            bands = self.map.custom_patched()
            self.map.set_custom_patched(
                bands | {tile} if files else bands - {tile})

    def _tile_in_run(self, tile):
        """#1922: *tile* is queued or building in the current run (a
        live Activity row) — the per-tile actions wait for it alone."""
        state = self._progress_states.get(tile)
        return (self._building and tile in self._run_tiles
                and not (state and ACTORDER.is_finished(state[0], state[1])))

    def _pack_row_busy(self, pack):
        """#2168: a Modified airports row waits only while the run builds
        the active tile or a tile whose build wrote the pack (the mac
        row's ``packRowBusy``); other tiles and background jobs never
        hold it."""
        cells = [self.map.active_tile()] + [
            FNAMES.parse_tile_key(key) for key in pack.get("tiles") or ()]
        return any(cell is not None and self._tile_in_run(cell)
                   for cell in cells)

    def _sync_custom_patch_use(self):
        """The custom-patch pickers wait only while THEIR tile is in the
        run (#1922)."""
        self.custom_patch_use.set_enabled_for(self._tile_in_run)

    def _set_custom_patch_use(self, row, mode):
        """The custom-patch picker (#2179): *row*'s airport uses its
        custom patch *mode* from the next build on; the tile pane and the
        Build box's card are read again."""
        import O4_Custom_Patches as CUSTOM_PATCHES

        tile = tuple(row["tile"])
        if self._tile_in_run(tile):
            self._refresh_custom_patch(self._custom_patch_tile)
            return
        try:
            done = CUSTOM_PATCHES.set_use(tile[0], tile[1], row["icao"], mode)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, CUSTOM_PATCHES.CUSTOM_PATCH_TITLE,
                                str(exc))
        else:
            print("Tile %s: %s uses its custom patch: %s, from the next "
                  "build on." % (FNAMES.short_latlon(*tile), done["icao"],
                                 CUSTOM_PATCHES.use_title(done["use"])))
        self._refresh_custom_patch(self._custom_patch_tile)
        card = getattr(self, "airports_card", None)
        if card is not None and card._pending:
            card.request(*card._pending)

    def _edit_tile_settings(self):
        """Edit settings…: Settings scoped to the active tile, showing
        only its customized settings."""
        tile = self._custom_settings_tile
        if tile is not None:
            self.open_settings(tiles=[tile], customized_only=True)

    # ------------------------------------------------------------------
    # Legacy per-tile configs (mac-app parity: BuildPane's "Update to
    # Current Defaults" alert, BuildModel.updateLegacyTileSettings)
    # ------------------------------------------------------------------
    def _refresh_legacy_config(self, tile):
        """Ask the model whether this tile's config is a legacy one.

        Only BUILT tiles are inspected — an unbuilt tile has no config
        this could be about.  The offer volunteers itself once per tile
        per session, exactly as the mac app's alert does, and stays
        reachable afterwards through the panel button.
        """
        self._legacy_tile_settings = None
        self.legacy_config_btn.setVisible(False)
        if tile is None or tile not in self._built:
            return
        import O4_Settings_Model as SM

        try:
            legacy = SM.legacy_tile_settings(
                tile[0], tile[1], self.output_dir()
            )
        except Exception:
            legacy = None
        if legacy is None:
            return
        self._legacy_tile_settings = legacy
        self.legacy_config_btn.setVisible(True)
        if tile not in self._legacy_prompted:
            self._legacy_prompted.add(tile)
            self._after(0, self._show_legacy_config_dialog)

    def _legacy_config_message(self, legacy):
        """What the offer says — one bullet per thing this engine has to
        interpret rather than take literally."""
        lines = [
            "Tile %s's settings were written by an older version of "
            "this app:"
            % FNAMES.short_latlon(legacy["lat"], legacy["lon"])
        ]
        for (key, value, replacement) in legacy["foreign_enums"]:
            lines.append(
                "• %s = %s — not a setting of this version; currently "
                "interpreted conservatively. Updating sets: %s"
                % (key, value, replacement or "default")
            )
        for pin in legacy["missing_pins"]:
            lines.append(
                "• pinned elevation file no longer exists: %s"
                % os.path.basename(pin)
            )
        if legacy["quoted_keys"]:
            count = len(legacy["quoted_keys"])
            lines.append(
                "• legacy quoted value format (%d setting%s)"
                % (count, "" if count == 1 else "s")
            )
        lines.append(
            "Updating keeps the tile's imagery source, zoom level and "
            "zones, and resets everything else to your current global "
            "defaults (the original file is kept as a backup)."
        )
        return "\n".join(lines)

    def _show_legacy_config_dialog(self):
        legacy = self._legacy_tile_settings
        if legacy is None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Tile built with an older version")
        box.setText("Tile built with an older version")
        box.setInformativeText(self._legacy_config_message(legacy))
        update = box.addButton(
            "Update to Current Defaults", QMessageBox.AcceptRole
        )
        box.addButton("Keep As-Is", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not update:
            return
        import O4_Settings_Model as SM

        try:
            SM.update_legacy_tile_settings(legacy, self.output_dir())
        except OSError as exc:
            QMessageBox.warning(
                self, "Tile settings", "Could not update the tile config: %s"
                % exc
            )
            return
        print(
            "Tile %s: settings reset to current defaults (imagery source, "
            "ZL and zones kept)."
            % FNAMES.short_latlon(legacy["lat"], legacy["lon"])
        )
        self.refresh_tiles()

    def _toggle_install(self, checked):
        import O4_Config_Utils as CFG

        tile = self.map.active_tile()
        if tile is None:
            return
        lat, lon = tile
        info = self._built.get(tile)
        if info is None:
            self.install_check.setChecked(False)
            return
        try:
            if checked:
                LINKS.install(lat, lon, info.build_dir, CFG.custom_scenery_dir)
                self._installed.add(tile)
                print(
                    "Installed %s in X-Plane." % FNAMES.short_latlon(lat, lon)
                )
            else:
                LINKS.uninstall(
                    lat, lon, info.build_dir, CFG.custom_scenery_dir
                )
                self._installed.discard(tile)
                print(
                    "Removed %s from X-Plane."
                    % FNAMES.short_latlon(lat, lon)
                )
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Install in X-Plane", str(exc))
            self.install_check.setChecked(tile in self._installed)
        self.map.set_installed(self._installed)

    def _toggle_overlay_link(self):
        import O4_Config_Utils as CFG

        if not CFG.custom_scenery_dir:
            QMessageBox.information(
                self,
                "Overlays",
                "Set your X-Plane folder in Settings first.",
            )
            return
        try:
            status = os.path.isdir(
                os.path.join(CFG.custom_scenery_dir, "yOrtho4XP_Overlays")
            )
            if status:
                LINKS.uninstall_overlay_link(
                    FNAMES.Overlay_dir, CFG.custom_scenery_dir
                )
                print("Overlay link removed from Custom Scenery.")
            else:
                LINKS.install_overlay_link(
                    FNAMES.Overlay_dir, CFG.custom_scenery_dir
                )
                print("Overlay link added to Custom Scenery.")
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Overlays", str(exc))

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    def _map_provider_changed(self, code):
        """The MAP PREVIEW source changed: repaint the basemap and
        remember the choice (persisted like the mac app's
        ``MapImageryPreview``)."""
        if not code:
            return
        self.map.set_provider(code)
        self._update_zoom_label()
        if self.prefs.get(MAP_PROVIDER_KEY) != code:
            self.prefs[MAP_PROVIDER_KEY] = code
            save_prefs(self.prefs)

    def _set_activity_box_visible(self, visible):
        """Show or hide the run list's Activity section and the run's
        count and clock (``_sync_run_list``)."""
        self._activity_shown = bool(visible)
        self._sync_run_list()

    def _sync_run_list(self):
        """The run list shows while its Activity section or a Completed
        row (#1556) does; while it shows, the panel's idle bottom spacer
        is zeroed so the list takes every pixel of free height as the
        window grows; without it, the spacer returns so the boxes sit
        top-aligned."""
        listed = self.activity_list
        running = any(row.running for row in listed.core_rows())
        listed.set_activity_shown(self._activity_shown or running)
        self.run_footer.setVisible(self._activity_shown)
        shows = (self._activity_shown or running
                 or not listed.completed_item.isHidden())
        self.activity_group.setVisible(shows)
        layout = self._panel_layout
        layout.setStretch(self._panel_spacer_index, 0 if shows else 1)

    def _save_activity_split(self, *_args):
        """Keep the dragged Activity height between launches (#1625)."""
        QSettings(*ACTIVITY_SETTINGS).setValue(ACTIVITY_SPLIT_KEY,
                             self.activity_split.saveState())

    def _list_selection_edited(self, tiles):
        """The user changed the run list's selection (#1537): it becomes
        the map selection (``O4_Activity_Order.list_edit``); a click on a
        row frames its tile, as before (#816)."""
        (selected, active, frame) = ACTORDER.list_edit(
            tiles, self.activity_list.shown(), self.map.active_tile())
        if frame:
            self._show_tile_on_map(active)
        elif not selected:
            self.map.clear_selection()
        else:
            self.map.set_selection(selected)
            if active != self.map.active_tile():
                self.map.set_active(*active, select=False)

    def _tile_in_active_run(self, tile):
        """True while the tile is queued or building in the current run.
        A tile held here until its stop is confirmed is not in the
        engine's run yet (#1326)."""
        if not self._building or tile in self._held_for_stop:
            return False
        state, label, _percent = self._progress_states.get(
            tile, (None, None, 0))
        if state is None:
            return False
        return (state in ("queued", "active", "indeterminate")
                and label != "stopped")

    def xplane_block_reason(self):
        """Why a build cannot start for want of X-Plane data, or ``None``.

        Beta plan §1 B2: a build with no valid X-Plane folder grades no
        airport at all — the engine now refuses it outright, so the UI
        must not offer it.  ONE predicate with the engine
        (``O4_Settings_Model``); a power user who pointed
        ``cifp_data_path`` straight at a Navigraph corpus is NOT blocked,
        because the engine can build that.
        """
        import O4_Settings_Model as SM

        raw = SM.read_global_raw()
        if SM.cifp_refusal_reason(raw.get("cifp_data_path", ""),
                                  raw.get("custom_scenery_dir", "")) is None:
            return None
        problem = SM.xplane_install_problem(self.prefs.get("xplane_dir", ""))
        return "%s Set it in Settings, or run Help ▸ Run setup assistant." % (
            problem or "Your X-Plane folder has no runway data (CIFP).")

    def start_build(self):
        """Build the selected tiles — or queue them into the run in
        progress (the map and the Build box stay live during builds).
        Built tiles are left out only by the visible Skip switch, never
        under imagery on demand (#2043, :mod:`O4_Qt_Build_OnDemand`)."""
        blocked = self.xplane_block_reason()
        if not self._building:
            blocked = blocked or self.plan_panel.blocking_reason()
        if blocked:
            self._status(blocked)
            return
        if self._boundary_pending and not self._building:
            # A press whose boundary preflight has not answered yet: a
            # second press would start a SECOND run for the same tiles.
            self._status(
                "Still checking for airports on the tile edges…")
            return
        selection = sorted(self.map.selection())
        if not selection:
            self._status("Select at least one tile to build.")
            return
        unresolved = []
        if self.imagery_combo.currentIndex() < 0:
            unresolved.append("imagery source")
        if unresolved:
            self._status(
                "The selected tiles disagree on the %s — pick one in the "
                "Build box before building." % " and the ".join(unresolved)
            )
            return
        # Freeze the Build box choices NOW: the panel refreshes below
        # (_active_changed → _sync_build_controls_to_selection) re-read
        # the selected tiles' recorded provenance and could otherwise
        # snap the combos back to it, silently overriding what the user
        # just picked for this build.
        provider = self.imagery_combo.currentText()
        zoomlevel = self.build_zl
        if QTONDEMAND_BUILD.skips_built(self):
            todo = [t for t in selection if t not in self._built]
            skipped = len(selection) - len(todo)
            if skipped:
                print(
                    "Skipping %d already-built tile%s (uncheck 'Skip "
                    "already-built tiles' to rebuild)."
                    % (skipped, "s" if skipped > 1 else ""))
        else:
            todo = selection
        if not todo:
            self._status("All selected tiles are already built.")
            return
        do_vector = self.chk_vector.isChecked()
        do_imagery = self.chk_imagery.isChecked()
        do_overlays = False             # the engine adds it (#2021)
        if not (do_vector or do_imagery or do_overlays):
            self._status("Choose at least one build step.")
            return
        # This press's per-build switches (#818); the card goes back to
        # the Settings values for the next one.
        overrides = self.airports_card.take_overrides()

        if self._building:
            self._queue_into_running_build(
                todo, provider, zoomlevel,
                do_vector, do_imagery, do_overlays, overrides)
            return

        settings = {
            "provider": provider,
            "zoomlevel": zoomlevel,
            "do_vector": do_vector,
            "do_imagery": do_imagery,
            "do_overlays": do_overlays,
        }
        if overrides:
            settings["overrides"] = overrides
        self._start_run(todo, settings)

    # ------------------------------------------------------------------
    # Boundary airports (spec insets-follow-patch-set-spec.md §C.7)
    # ------------------------------------------------------------------
    def _ask_boundary_airports(self, todo, proceed):
        """Run the boundary preflight for ``todo``, then ``proceed``.

        ``proceed(tiles, boundary_policy)`` runs ON THE GUI THREAD once
        the answer is known — with the tiles to enqueue (the neighbour
        answer adds the engine's ``add_tiles``) and the policy to enqueue
        them under.  It is NOT called when the user cancels the build.

        Nothing here blocks: ``boundary_airports`` replies at once with a
        request id and the answer arrives as an event.  Every path that
        cannot produce an answer — no such command, a refusal, a
        preflight error, or a silent engine — proceeds with
        ``boundary_policy=None`` (the engine then resolves it from the
        ``auto_patch_boundary`` setting).  The preflight can never be the
        thing that stops a build.
        """
        request_id = None
        try:
            reply = self._session.boundary_airports(
                tiles=[[int(t[0]), int(t[1])] for t in todo])
            if isinstance(reply, dict):
                request_id = reply.get("request_id")
        except Exception as error:               # never fatal
            print("Boundary-airport preflight unavailable (%s) — "
                  "building the selected tiles as they are." % error)
        if request_id is None:
            proceed(list(todo), None)
            return
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(QTBOUND.PREFLIGHT_TIMEOUT_MS)
        timer.timeout.connect(
            lambda rid=request_id: self._boundary_preflight_timeout(rid))
        self._boundary_pending[request_id] = {
            "request_id": request_id,
            "tiles": list(todo),
            "proceed": proceed,
            "timer": timer,
        }
        timer.start()

    def _retire_boundary_pending(self, request_id):
        """Take the ask off the pending table and stop its timer."""
        pending = self._boundary_pending.pop(request_id, None)
        if pending is not None:
            pending["timer"].stop()
        return pending

    def _boundary_preflight_timeout(self, request_id):
        pending = self._retire_boundary_pending(request_id)
        if pending is None:
            return
        print("Boundary-airport preflight did not answer in %d s — "
              "building the selected tiles as they are."
              % (QTBOUND.PREFLIGHT_TIMEOUT_MS // 1000))
        pending["proceed"](pending["tiles"], None)

    def _on_boundary_airports_ready(self, event):
        pending = self._retire_boundary_pending(event.request_id)
        if pending is None:
            return            # stale: answered already, or never ours
        tiles = pending["tiles"]
        proceed = pending["proceed"]
        if getattr(event, "error", ""):
            print("Boundary-airport preflight failed (%s) — building the "
                  "selected tiles as they are." % event.error)
            proceed(tiles, None)
            return
        airports = list(getattr(event, "airports", None) or [])
        if not airports:
            proceed(tiles, None)
            return
        add_tiles = [(int(c[0]), int(c[1]))
                     for c in (getattr(event, "add_tiles", None) or [])]
        for airport in airports:
            print("Airport on a tile edge: %s"
                  % QTBOUND.airport_row_text(airport))
        remembered = str(getattr(event, "remembered", "") or "")
        if remembered in ("neighbour", "skip"):
            self._apply_boundary_policy(tiles, add_tiles, remembered, proceed)
            return
        dialog = QTBOUND.BoundaryAirportsDialog(
            airports, add_tiles,
            default_choice=getattr(event, "default_choice", "neighbour"),
            parent=self)
        dialog.exec()
        choice = dialog.choice
        if choice is None:
            self._status("Build cancelled.")
            return
        if dialog.remember:
            self._remember_boundary_choice(choice)
        self._apply_boundary_policy(tiles, add_tiles, choice, proceed)

    def _apply_boundary_policy(self, tiles, add_tiles, policy, proceed):
        """Enqueue under ``policy``, adding the neighbours it asks for.

        Under "neighbour" the added tiles join the run — and the map
        selection — exactly like tiles the user had picked himself, so
        they build with the batch's own provider and zoom level.
        """
        todo = list(tiles)
        if policy == "neighbour" and add_tiles:
            extra = [t for t in add_tiles if t not in todo]
            todo += extra
            if extra:
                self.map.set_selection(set(self.map.selection()) | set(extra))
                print("Adding %d adjacent tile%s to this build: %s"
                      % (len(extra), "s" if len(extra) > 1 else "",
                         ", ".join(QTBOUND.tile_label(t) for t in extra)))
        proceed(todo, policy)

    def _remember_boundary_choice(self, policy):
        """Persist the answer as ``auto_patch_boundary`` (spec §C.4).

        Through the settings model's own global write — the one app-cfg
        write path the Settings window uses; there is no second
        mechanism.
        """
        import O4_Settings_Model as SM

        value = QTBOUND.CFG_VALUE_FOR_POLICY.get(policy)
        if not value:
            return
        try:
            SM.write_global({"auto_patch_boundary": value})
        except OSError as error:
            self._status("Could not save the boundary-airport choice: %s"
                         % error)
            return
        SM.apply_runtime({"auto_patch_boundary": value})

    def _start_run(self, todo, settings):
        """Start a fresh run for ``todo`` with ``settings``.

        The Build button's own machinery without its selection guard: a
        resumed tile need not still be selected on the map — not having
        to re-find it is the whole point of the resume button.

        The boundary preflight runs FIRST: a straddling airport's answer
        can add tiles to the run, so the run is set up after it.
        """
        self._ask_boundary_airports(
            todo,
            lambda tiles, policy: self._start_run_now(tiles, settings, policy))

    def _start_run_now(self, todo, settings, boundary_policy=None):
        self._building = True
        self._stop_requested = False
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("■ Stop")
        self.map.zoom_to_tiles(todo)
        # Earlier rows stay (#1341); this run's tiles start queued.
        for t in todo:
            self._progress_states[t] = ("queued", "queued", 0)
        self._run_tiles = set(todo)
        self.map.set_progress(self._map_progress())
        self._setup_progress_page(todo)
        self._snapshot_run_settings(todo, settings)
        self._update_build_summary()
        # Re-gate the info panel (install toggle) for the active tile
        # now that it may be part of the run.
        self._active_changed(self.map.active_tile())
        if not self.console_drawer.isVisible():
            self.toggle_console()

        # THE RUN BOUNDARY: the build request that opens a run starts a
        # fresh engine-stderr.log (twin: BuildModel.sendProtocolBuild).
        info = O4_Build_Info.build_info()
        self._stderr_log.start_run(
            info.app, info.engine, [QTBOUND.tile_label(t) for t in todo])
        started = self._session.enqueue_build(
            todo,
            custom_build_dir=self.output_dir(),
            **QTBOUND.build_kwargs(settings, boundary_policy)
        )
        if not started:
            self._building = False
            self._elapsed_timer.stop()
            self._set_activity_box_visible(False)
            self._update_build_summary()
            self._status("The build could not be started.")

    def _remove_link_and_build(self, event, link):
        """#668: remove the ONE dangling Custom Scenery link the tile's
        folder sits behind (never its target, never a folder), then build
        the tile again here."""
        import O4_Unmounted_Links as UNMOUNTED

        try:
            UNMOUNTED.remove_link(link)
        except (ValueError, OSError) as refusal:
            self._status("The link was not removed. %s" % refusal)
            return
        tile = (int(event.lat), int(event.lon))
        self._link_fixes.mark_requeued(event)
        print("Removed the link %s; tile %+03d%+04d %s on this computer's "
              "drive." % (link, tile[0], tile[1],
                          "is queued into the running build"
                          if self._building else "is building"))
        # #695: the tile's OWN run settings, into the run in progress
        # (enqueue_build appends to a live run) or a new one.
        settings = self._run_settings.get(tile) or self._toolbar_settings()
        if settings is None:
            self._status(
                "Pick an imagery source and zoom level to build this tile.")
        elif self._building:
            self._queue_into_running_build(
                [tile], settings["provider"], settings["zoomlevel"],
                settings["do_vector"], settings["do_imagery"],
                settings["do_overlays"],
                **({"overrides": settings["overrides"]}
                   if settings.get("overrides") else {}))
        else:
            self._start_run([tile], settings)

    def _show_link_fix(self):
        """#695: the choice for the next fixable failure, unless one is
        already on screen (several never stack).  Non-modal: the build
        keeps running under it."""
        if self._link_fix_box is not None or self._link_fixes.idle():
            return
        (event, link) = self._link_fixes.current
        (box, remove) = QTLINK.link_fix_box(event, parent=self)

        def finished(_result, box=box, remove=remove):
            (answered_event, answered_link) = self._link_fixes.answer()
            self._link_fix_box = None
            if box.clickedButton() is remove:
                self._remove_link_and_build(answered_event, answered_link)
            if not self._link_fixes.idle():
                self._show_link_fix()
            elif self._deferred_issue_events is not None:
                (events, self._deferred_issue_events) = (
                    self._deferred_issue_events, None)
                self._show_issues_box(events)

        box.finished.connect(finished)
        self._link_fix_box = box
        box.show()

    def _show_issues_box(self, issue_events):
        """The run's one box (#562), unless a fix choice is still on
        screen (#695): then it waits for the answer."""
        if not self._link_fixes.idle():
            self._deferred_issue_events = issue_events
            return
        (requeued, self._link_fixes.requeued) = (
            self._link_fixes.requeued, set())
        issues = QTFAIL.issues_box(issue_events, parent=self,
                                   app_version=O4_Version.version,
                                   on_remove_link=self._remove_link_and_build,
                                   requeued=requeued,
                                   on_build_again=(self._build_failed_again
                                                   if self._retry_tiles
                                                   else None))
        if issues is not None:
            # Kept alive (non-modal) the way the missing-art boxes are.
            self._pack_art_boxes.append(issues)
            issues.finished.connect(
                lambda _result, box=issues: box in self._pack_art_boxes
                and self._pack_art_boxes.remove(box))
            issues.show()

    def _queue_into_running_build(self, todo, provider, zoomlevel,
                                  do_vector, do_imagery, do_overlays,
                                  overrides=None):
        """Append a batch to the run in progress; it starts as soon as
        the orchestrator has capacity for it.

        Same preflight as a fresh run: a batch queued into a running
        build can carry a straddling airport of its own.
        """
        self._ask_boundary_airports(
            todo,
            lambda tiles, policy: self._queue_into_running_build_now(
                tiles, provider, zoomlevel, do_vector, do_imagery,
                do_overlays, policy, overrides))

    def _queue_into_running_build_now(self, todo, provider, zoomlevel,
                                      do_vector, do_imagery, do_overlays,
                                      boundary_policy=None, overrides=None):
        fresh = [t for t in todo if not self._tile_in_active_run(t)]
        if not fresh:
            self._status(
                "The selected tiles are already building or queued.")
            return
        settings = {
            "provider": provider,
            "zoomlevel": zoomlevel,
            "do_vector": do_vector,
            "do_imagery": do_imagery,
            "do_overlays": do_overlays,
        }
        if overrides:
            settings["overrides"] = dict(overrides)     # #818
        self._requeue_into_run(fresh, settings, boundary_policy)

    def _requeue_into_run(self, tiles, settings, boundary_policy=None):
        """Queue ``tiles`` into the running build: Build, Queue, Resume and
        "Rebuild tile" all end here (#1326, #1322).

        A tile whose Stop the engine has not confirmed is HELD until it
        does (``_on_tile_state`` sends it then): the engine refuses a
        second copy of a tile it is still stopping.  Every tile's row
        reads queued from now, with no clock.
        """
        held = [t for t in tiles if t in self._stop_pending]
        send = [t for t in tiles if t not in self._stop_pending]
        for tile in held:
            self._held_for_stop[tile] = (dict(settings), boundary_policy)
        if send:
            self._stderr_log.note(
                STDLOG.queued_line([QTBOUND.tile_label(t) for t in send]))
            accepted = self._session.enqueue_build(
                send,
                custom_build_dir=self.output_dir(),
                **QTBOUND.build_kwargs(settings, boundary_policy)
            )
            if not accepted:
                self._status(
                    "Could not queue the tiles — the previous run is still "
                    "winding down; try again in a moment."
                )
                send = []
        queued = send + held
        if not queued:
            return
        # A stopped tile resumed into the run was already counted in it.
        joining = [t for t in queued if t not in self._run_tiles]
        self._run_tiles.update(queued)
        for tile in queued:
            self._progress_states[tile] = ("queued", "queued", 0)
            self._tile_clocks.pop(tile, None)
            # A finished tile being built again starts a fresh stopwatch.
            self._tile_started_at.pop(tile, None)
            self._tile_results.pop(tile, None)
        self._snapshot_run_settings(queued, settings)
        self.map.set_progress(self._map_progress())
        self._add_progress_rows(queued)
        for tile in queued:
            self._render_row_state(tile)
        self._ntiles += len(joining)
        self.progress_title.setText(
            "<b>Building %d tile%s</b>"
            % (self._ntiles, "s" if self._ntiles > 1 else "")
        )
        self._status(
            "Queued %d tile%s into the running build."
            % (len(queued), "s" if len(queued) > 1 else "")
        )
        self._update_build_summary()
        self._active_changed(self.map.active_tile())

    def _adopt_engine_queued(self, tile, event):
        """A full build the engine queued by itself -- the Fly view's
        flight or build-ahead (#2030) -- gets the normal row: its progress,
        clock, stop and outcome come through the normal events from here
        on.  Resuming it after a stop uses the Build box's settings (twin:
        ``BuildModel.adoptEngineQueued``)."""
        current = self._progress_states.get(tile)
        if not ACTORDER.opens_row(event.state, event.label,
                                  current[:2] if current else None):
            return
        if tile in self._stop_pending or tile in self._held_for_stop:
            return
        print("=== Fly queued 1 tile: %s ===" % FNAMES.short_latlon(*tile))
        self._progress_states[tile] = ("queued", "queued", 0)
        self._tile_clocks.pop(tile, None)
        self._tile_started_at.pop(tile, None)
        self._tile_results.pop(tile, None)
        if not self._building:
            self._building = True
            self._stop_requested = False
            self.stop_btn.setEnabled(True)
            self.stop_btn.setText("■ Stop")
            self._run_tiles = {tile}
            self._setup_progress_page([tile])
            info = O4_Build_Info.build_info()
            self._stderr_log.start_run(
                info.app, info.engine, [QTBOUND.tile_label(tile)])
        else:
            self._stderr_log.note(
                STDLOG.queued_line([QTBOUND.tile_label(tile)]))
            if tile not in self._run_tiles:
                self._ntiles += 1
            self._run_tiles.add(tile)
            self._add_progress_rows([tile])
            self.progress_title.setText(
                "<b>Building %d tile%s</b>"
                % (self._ntiles, "s" if self._ntiles > 1 else ""))
        self.map.set_progress(self._map_progress())
        self._update_build_summary()

    def _setup_progress_page(self, todo):
        """Start a fresh run in the Activity box: its tiles' rows queued
        below the live rows (#1605), queued; the rows of earlier runs stay under them until the app
        quits (#1341), and so do the settings a stopped one resumes with."""
        self._tile_clocks = {}
        self._eta_samples = []
        self._eta_unreliable = False
        if self._core_rows.drop_finished():
            self.activity_list.place_cores(self._core_rows.rows())
        self._add_progress_rows(todo)
        self._done_count = 0
        self._ntiles = len(todo)
        self._tile_started_at = {}
        self._tile_results = {}
        self._run_issue_events = []
        self._build_t0 = time.time()
        self.progress_title.setText(
            "<b>Building %d tile%s</b>"
            % (len(todo), "s" if len(todo) > 1 else "")
        )
        self.elapsed_label.setText("Total elapsed 0 s")
        self.eta_label.setText("Total remaining —")
        self._elapsed_timer.start()
        self._set_activity_box_visible(True)

    def _add_progress_rows(self, tiles):
        """Create Activity rows for tiles that lack one; reset (to
        "queued") the row of a finished or stopped tile being built
        again."""
        for tile in tiles:
            # Every attempt starts its step strip afresh (#825).
            self._step_strips[tile] = STRIP.new_strip()
            if tile in self._tile_rows:
                bar, status, _row, cancel, clock = self._tile_rows[tile]
                QTSTRIP.show(_row.findChild(QLabel, "tile_steps"),
                             self._step_strips[tile])
                self._tile_details.pop(tile, None)
                self._memory_waits.pop(tile, None)
                self._row_issues.pop(tile, None)
                stale = _row.findChild(QLabel, "tile_detail")
                if stale is not None:
                    stale.setVisible(False)
                bar.setValue(0)
                bar.setVisible(True)   # a compact row grows back (#1542)
                status.setText("queued")
                status.setStyleSheet("color: gray;")
                status.set_clickable(False)
                _row.findChild(QLabel, "tile_title").setStyleSheet("")
                clock.setText("")
                cancel.setEnabled(True)
                cancel.setVisible(True)
                self._set_row_button_mode(cancel, "stop")
                continue
            # Selecting the row is the run list's own (#1537); a click
            # on a row frames its tile on the map (#816).
            row = QWidget()
            rl = QVBoxLayout(row)
            rl.setContentsMargins(*QTACT.row_margins(row.style()))
            # Title, bar, then a line (#694): the title (coordinate +
            # search tag, #667) owns the whole first line and elides at its
            # tail only when wider than the row; the line under the bar carries the status,
            # left, and the clock, right, then the stop / resume button.
            # The status elides before it reaches the clock, which never
            # shrinks (a plain QLabel's minimum is its full text).
            # The tile's largest airports, a searched one first (#815).
            title = ElidedRowLabel(self._tile_title(tile))
            title.setObjectName("tile_title")
            rl.addWidget(title)
            # The bar sits right under the title (owner 2026-10-24) so
            # each bar reads as its tile's when several rows run.
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            rl.addWidget(bar)
            # The steps (#825): Map data → Airports → … → Install.
            steps = QTSTRIP.make_label(ROW_SMALL_PX)
            QTSTRIP.show(steps, self._step_strips[tile])
            rl.addWidget(steps)
            line = QHBoxLayout()
            line.setSpacing(6)
            # A finished row's gold or red status reopens the tile's
            # messages (#1341); until then a click is the row's.
            status = ClickableStatus("queued")
            status.setObjectName("tile_status")
            status.clicked.connect(
                lambda t=tile: self._reopen_tile_issues(t))
            status.setStyleSheet("color: gray;")
            QTTEXT.size_text(status, pixels=ROW_SMALL_PX)
            line.addWidget(status, 1)
            # Per-tile clock (elapsed · ~remaining), fed by TileClocks.
            clock = QLabel("")
            clock.setObjectName("tile_clock")
            clock.setStyleSheet("color: gray;")
            QTTEXT.size_text(clock, pixels=ROW_SMALL_PX)
            clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line.addWidget(clock)
            # Per-tile stop / resume: one button that changes what it
            # offers with the row's state — a red stop sign while the
            # tile is live, a green resume once the user has stopped it.
            # An "X" reads as "dismiss this row", which is not what it
            # does, so the glyphs are painted here (qt-parity spec §Q2).
            cancel = QToolButton()
            cancel.setAutoRaise(True)
            cancel.setIconSize(QSize(STOP_ICON_PT, STOP_ICON_PT))
            cancel.setFixedSize(STOP_ICON_PT + 6, STOP_ICON_PT + 6)
            self._set_row_button_mode(cancel, "stop")
            cancel.clicked.connect(
                lambda _checked=False, t=tile: self._tile_button_clicked(t)
            )
            line.addWidget(cancel)
            rl.addLayout(line)
            # What a STOPPED tile is left with (#598); hidden otherwise.
            detail = QLabel("")
            detail.setObjectName("tile_detail")
            detail.setWordWrap(True)
            detail.setStyleSheet("color: gray;")
            QTTEXT.size_text(detail, pixels=ROW_SMALL_PX)
            detail.setVisible(False)
            rl.addWidget(detail)
            self._tile_rows[tile] = (bar, status, row, cancel, clock)
        self._sync_row_order()

    def _row_widgets(self):
        """Tile -> its row widget, in Activity or Completed."""
        return {tile: row[2]
                for tile, row in getattr(self, "_tile_rows", {}).items()}

    def _row_section(self, tile):
        """The section ``tile``'s row sits in (#1556)."""
        return ACTORDER.section(self._progress_states.get(
            tile, ("queued",))[0])

    def _sync_row_order(self):
        """Lay the rows out in the list's order (#1341) -- live rows on
        top, newest queued first, then finished rows in the order they
        finished -- each in its section (#1556): built tiles in
        Completed, the rest in Activity."""
        rows = []
        for tile in self._tile_rows:
            (state, label, _pct) = self._progress_states.get(
                tile, ("queued", "queued", 0))
            rows.append((tile, ACTORDER.is_finished(state, label)))
        (self._row_stamps, self._row_counter) = ACTORDER.restamp(
            rows, self._row_stamps, self._row_counter)
        order = ACTORDER.display_order(list(self._tile_rows),
                                       self._row_stamps)
        placed = [(tile, self._row_section(tile)) for tile in order]
        if placed == self._row_order:
            return
        self._row_order = placed
        self.activity_list.place(placed, self._row_widgets(),
                                 self.map.selection())
        done = sum(1 for _tile, where in placed
                   if where == ACTORDER.COMPLETED)
        self.activity_list.set_completed_count(done)
        self._sync_run_list()

    def _activity_rows(self):
        """The tiles whose rows sit in Activity (not Completed)."""
        return [tile for tile in self._tile_rows
                if self._row_section(tile) == ACTORDER.ACTIVITY]

    def _map_progress(self):
        """The rows the map draws a badge for: this run's, and any row
        still live or waiting for a resume (#1341: the rest stay in the
        Activity list only)."""
        return {
            tile: state for tile, state in self._progress_states.items()
            if tile in self._run_tiles or state[0] == "stopped"
            or not ACTORDER.is_finished(state[0], state[1])
        }

    def _reopen_tile_issues(self, tile):
        """#1341: a finished row's status was clicked — show that tile's
        end-of-build messages again, with the report buttons."""
        events = [self._row_issues[tile]] if tile in self._row_issues else []
        if tile in self._not_installed:         # #2226, last in the box
            events += QTFAIL.publish_failure_events(
                [f for f in self._publish_failures
                 if QTFAIL.not_installed([f]).keys() == {tile}], set())
        if not events:
            return
        box = QTFAIL.issues_box(
            events, parent=self, app_version=O4_Version.version,
            on_remove_link=self._remove_link_and_build)
        if box is None:
            return
        self._pack_art_boxes.append(box)
        box.finished.connect(
            lambda _result, box=box: box in self._pack_art_boxes
            and self._pack_art_boxes.remove(box))
        box.show()

    def _tile_title(self, tile):
        """THE tile title (#815, #2199; the mac app's
        ``BuildModel.tileTitle``): the coordinate and the tile's largest
        airports, a searched one first — the Activity rows' and the Build
        History cells'."""
        return (FNAMES.short_latlon(*tile)
                + APTBATCH.tile_tag(RANK.title_codes(
                    self._largest_airports().get(tile, ()),
                    self._search_tags.get(tile, ()))))

    def _show_tile_on_map(self, tile):
        """An Activity row was clicked (#816): select its tile, as a
        plain map click would, and frame the whole tile with a small
        margin."""
        self.map.set_active(*tile)
        self.map.zoom_to_tiles([tile], margin=TILE_FRAME_MARGIN)

    def _feed_step_strip(self, event):
        """Fold one engine event into its tile's step strip (#825) and
        repaint the strip line; tiles without a row are not this run's."""
        tile = (event.lat, event.lon)
        strip = self._step_strips.get(tile)
        row = self._tile_rows.get(tile)
        if strip is None or row is None:
            return
        STRIP.apply_event(strip, event, time.monotonic())
        QTSTRIP.show(row[2].findChild(QLabel, "tile_steps"), strip)
        self._fold_row_steps(tile)

    def _fold_row_steps(self, tile):
        """A built tile's row is compact (#1542): its steps line hides,
        whatever step event lands after the tile is done."""
        row = self._tile_rows.get(tile)
        state = self._progress_states.get(tile, ("queued",))[0]
        steps = row[2].findChild(QLabel, "tile_steps") if row else None
        if steps is not None and ACTORDER.section(state) == ACTORDER.COMPLETED:
            steps.setVisible(False)

    def _on_step_progress(self, event):
        tile = (event.lat, event.lon)
        self._feed_step_strip(event)
        state = "indeterminate" if event.indeterminate else "active"
        # Wire label -> plain step name (#831); the wire is unchanged.
        label = GLOSSARY.step_display(event.step_key, event.label)
        resolved = resolve_tile_event(
            (state, label, event.percent),
            self._progress_states.get(tile),
            self._is_stopped_attempt(tile, event),
        )
        if resolved is None:
            return  # stale news from a run this row has already left
        self._tile_started_at.setdefault(tile, time.time())
        self._memory_waits.pop(tile, None)    # its step started (#2101)
        self._progress_states[tile] = resolved
        self.map.set_progress(self._map_progress())
        self._render_row_state(tile)
        self.setWindowTitle(
            "XPTerrainBuilder — building %s · %s · %d%%"
            % (FNAMES.short_latlon(*tile), label, event.percent)
        )

    def _on_memory_wait(self, event):
        """A tile's step is held for memory, or no longer (#2101): the
        row keeps its state and shows the engine's sentence under it."""
        tile = (event.lat, event.lon)
        if self._is_stopped_attempt(tile, event):
            return
        if event.resolved or not event.message:
            self._memory_waits.pop(tile, None)
        else:
            self._memory_waits[tile] = event.message
        self._render_row_state(tile)

    def _is_stopped_attempt(self, tile, event):
        return is_stopped_attempt(
            getattr(event, "attempt", 0), self._stale_through.get(tile),
            tile in self._stop_pending)

    def _on_tile_state(self, event):
        tile = (event.lat, event.lon)
        self._adopt_engine_queued(tile, event)
        self._feed_step_strip(event)
        resolved = resolve_tile_event(
            (event.state, event.label, event.percent),
            self._progress_states.get(tile),
            self._is_stopped_attempt(tile, event),
        )
        if event.label == "stopped":
            # What the engine's stop left the tile with (#598) — the one
            # thing its late notice adds to a row already stopped here.
            self._tile_details[tile] = getattr(event, "detail", "") or ""
        if tile in self._stop_pending and (
                event.label == "stopped" or event.state in ("done", "error")):
            self._stop_confirmed(tile, event)
        if resolved is None:
            # The row is locally stopped and this is not a terminal
            # outcome — including the engine's own late "stopped" notice,
            # which the row said minutes ago.
            self._render_row_state(tile)
            return
        state, label, _pct = resolved
        if state == "done":
            self._done_count += 1
        self._progress_states[tile] = resolved
        self.map.set_progress(self._map_progress())
        self._render_row_state(tile)
        if state in ("done", "error") or label == "stopped":
            # The tile left the active run: selected finished/failed
            # tiles become queueable again (button label + gating).
            self._update_build_summary()
        if state == "done":
            self.refresh_tiles()

    def _stop_confirmed(self, tile, event):
        """The engine has finished with the attempt the user stopped
        (#1326): its later events are stale by number, and a re-queue held
        for it goes to the engine now — unless the tile finished before
        its stop took effect, which leaves nothing to resume."""
        self._stop_pending.discard(tile)
        attempt = getattr(event, "attempt", 0)
        if attempt:
            self._stale_through[tile] = max(
                attempt, self._stale_through.get(tile, 0))
        held = self._held_for_stop.pop(tile, None)
        if held is None or event.state == "done":
            return
        (settings, boundary_policy) = held
        if self._building:
            self._requeue_into_run([tile], settings, boundary_policy)
        else:
            self._start_run([tile], settings)

    def _on_run_eta(self, event):
        self._last_run_eta = event
        (self._eta_samples, self._eta_unreliable) = eta_credibility(
            self._eta_samples, event.elapsed_seconds, event.remaining_seconds)

    def _on_tile_clocks(self, event):
        """Per-tile clocks (protocol 1.3): stash; the 1 Hz clock tick
        renders (same discipline as RunEta — views never compute)."""
        rows = {
            (int(row[0]), int(row[1])): (row[2], row[3], bool(row[4]))
            for row in event.rows
        }
        # A stopped row's clock stays frozen where the stop left it (the
        # engine goes on counting until its cancel lands), and a queued
        # row runs none (#1326).
        for tile in list(rows):
            shown = displayed_clock(
                self._progress_states.get(tile, (None,))[0], rows[tile],
                self._tile_clocks.get(tile))
            if shown is None:
                rows.pop(tile)
            else:
                rows[tile] = shown
        self._tile_clocks = rows

    def _update_tile_row(self, tile, pct, label):
        """Legacy entry point (progress push): the row renders itself
        from ``_progress_states``, which this updates first."""
        if tile in self._tile_rows:
            state = self._progress_states.get(tile, ("active", label, pct))[0]
            self._progress_states[tile] = (state, label, pct)
            self._render_row_state(tile)

    def _set_row_button_mode(self, button, mode):
        """Point a row's one button at stop or at resume."""
        if mode == "resume":
            button.setIcon(resume_icon())
            button.setToolTip("Resume this tile")
        else:
            button.setIcon(stop_sign_icon())
            button.setToolTip("Stop this tile")

    def _render_row_state(self, tile):
        """Repaint one Activity row from ``_progress_states``, then put
        the rows back in the list's order (a row that just finished moves
        under the live ones, #1341)."""
        self._paint_row_state(tile)
        self._sync_row_order()
        if tile == self._custom_patch_tile:
            self._sync_custom_patch_use()
        self._sync_pack_rows_busy()

    def _sync_pack_rows_busy(self):
        """#2168: redraw the Modified airports rows when one's wait
        changes (its pack's tile entered or left the run)."""
        packs = getattr(self, "_modified_airport_packs", None)
        if packs and [self._pack_row_busy(p) for p in packs] != getattr(
                self, "_pack_rows_busy", None):
            self._on_reanchor_ready((self.map.active_tile(), packs))

    def _paint_row_state(self, tile):
        """Repaint one Activity row: status text and colour, the title
        (dimmed once finished, #1341), the progress bar, and which of the
        two things the row's button is offering.

        The button is deliberately NOT gated on a run being in progress —
        a stopped row keeps its resume button after the run ends, so the
        tile never has to be found on the map again.
        """
        row = self._tile_rows.get(tile)
        if row is None:
            return
        bar, status, row_widget, button, _clock = row
        state, label, pct = self._progress_states.get(
            tile, ("queued", "queued", 0))
        detail = row_widget.findChild(QLabel, "tile_detail")
        if detail is not None:
            text = row_detail(state, label, self._tile_details.get(tile, ""),
                              self._memory_waits.get(tile, ""))
            detail.setText(text)
            detail.setVisible(bool(text))
        finished = ACTORDER.is_finished(state, label)
        has_issues = finished and tile in self._row_issues
        warned = has_issues and QTFAIL.has_problem(self._row_issues[tile])
        badge, badge_why = (self._not_installed.get(tile, ("", ""))
                            if state == "done" else ("", ""))
        if state == "done":
            bar.setValue(100)
            status.setText(badge or (QTFAIL.BUILT_WITH_WARNINGS if warned
                                     else "done ✓"))
        elif state == "error":
            status.setText("failed")
        elif state == "stopped":
            # Frozen where the stop caught it — the percent is the last
            # thing the tile actually reached, not a number still moving.
            bar.setValue(int(pct))
            status.setText(label or "stopped")
        elif state in ("active", "indeterminate"):
            bar.setValue(int(pct))
            status.setText("%s · %d%%" % (label, pct))
        else:
            bar.setValue(int(pct))
            status.setText(label or "queued")
        status.setStyleSheet("color: %s;" % TONE_COLORS[
            ACTORDER.status_tone(state, label, warned or bool(badge))])
        status.set_clickable(has_issues or bool(badge),
                             badge_why or QTFAIL.REOPEN_TOOLTIP)
        title = row_widget.findChild(QLabel, "tile_title")
        compact = ACTORDER.section(state) == ACTORDER.COMPLETED
        if title is not None:
            title.setStyleSheet(
                "color: %s;" % COMPLETED_TITLE_COLOR if compact
                else "color: %s;" % FINISHED_TITLE_COLOR if finished else "")
        bar.setVisible(not compact)
        self._fold_row_steps(tile)
        if state in ("done", "error"):
            # Nothing left to stop and nothing to resume: a finished tile
            # goes back through the Build button.
            button.setEnabled(False)
            button.setVisible(False)
            return
        if label == "stopped" and state != "stopped":
            # The ENGINE reports this tile drained (a wholesale stop, or a
            # per-tile cancel that landed on a row the user did not stop
            # here): there is nothing left to stop.
            button.setEnabled(False)
            return
        button.setEnabled(True)
        button.setVisible(True)
        self._set_row_button_mode(
            button, "resume" if state == "stopped" else "stop")

    def _tile_button_clicked(self, tile):
        """The row's one button: stop while the tile is live, resume once
        it is stopped."""
        state = self._progress_states.get(tile, ("queued",))[0]
        if state == "stopped":
            self._resume_tile_clicked(tile)
        else:
            self._cancel_tile_clicked(tile)

    def _cancel_tile_clicked(self, tile):
        """The row's stop sign: this tile stops HERE, at the click.

        The engine only notices its cancel flag at the next phase
        boundary — minutes away inside a mesh step — so a row that waited
        for the engine to agree is what made the button feel broken.  The
        cancel still goes over exactly as before; the ROW goes "stopped"
        now, percent frozen, and the engine's eventual events for the
        tile are stale (``resolve_tile_event`` drops them).

        Until the engine confirms the stop, the tile is ``_stop_pending``
        (#1326): a re-queue meanwhile is held, never sent as a second
        copy.  Pending is marked BEFORE the call — an in-process session
        can confirm a queued tile's stop inside it.
        """
        state, _label, pct = self._progress_states.get(
            tile, ("queued", "queued", 0))
        # Stop is the inverse of resume, at any scale: a row held for its
        # earlier stop is only on this side — it goes back to stopped.
        held = self._held_for_stop.pop(tile, None)
        if held is None:
            pending = self._building and state in (
                "queued", "active", "indeterminate")
            if pending:
                self._stop_pending.add(tile)
            if not self._session.cancel_tile(tile[0], tile[1]):
                self._stop_pending.discard(tile)
        self._progress_states[tile] = ("stopped", "stopped", pct)
        self.map.set_progress(self._map_progress())
        strip = self._step_strips.get(tile)
        if strip is not None and tile in self._tile_rows:
            STRIP.stop(strip, time.monotonic())
            QTSTRIP.show(self._tile_rows[tile][2].findChild(
                QLabel, "tile_steps"), strip)
        # The clock freezes too: the engine keeps counting until its
        # cancel lands, and a running clock under "stopped" is the same
        # lie the row itself used to tell.
        clock = self._tile_clocks.get(tile)
        if clock is not None:
            self._tile_clocks[tile] = (clock[0], None, True)
        self._render_row_state(tile)
        self._update_build_summary()

    def _resume_tile_clicked(self, tile):
        """The row's green resume: rebuild this tile with the settings ITS
        run was started with, not whatever the Build box says now.

        A run in progress takes it now (#1326): the tile is queued into
        the running build, like any other Queue press — held only until
        the engine confirms the stop it is resuming from.
        """
        settings = self._run_settings.get(tile) or self._toolbar_settings()
        if settings is None:
            self._status(
                "Pick an imagery source and zoom level to resume this tile.")
            return
        if self._building:
            self._queue_into_running_build(
                [tile], settings["provider"], settings["zoomlevel"],
                settings["do_vector"], settings["do_imagery"],
                settings["do_overlays"],
                **({"overrides": settings["overrides"]}
                   if settings.get("overrides") else {}))
            return
        self._start_run([tile], settings)

    def _toolbar_settings(self):
        """The run settings the Build box currently spells out, or None while
        a combo is unresolved ("--")."""
        if self.imagery_combo.currentIndex() < 0:
            return None
        return {
            "provider": self.imagery_combo.currentText(),
            "zoomlevel": self.build_zl,
            "do_vector": self.chk_vector.isChecked(),
            "do_imagery": self.chk_imagery.isChecked(),
            "do_overlays": False,           # the engine adds it (#2021)
        }

    def _snapshot_run_settings(self, tiles, settings):
        """Record what each tile is being STARTED with — what a later
        resume of it must use."""
        for tile in tiles:
            self._run_settings[tile] = dict(settings)

    def _start_held_tiles(self):
        """Re-queues still held for a stop the engine never confirmed when
        the run ended (#1326): the engine is done with them now, so they
        start as one follow-up run, a batch per settings set."""
        held, self._held_for_stop = self._held_for_stop, {}
        self._stop_pending = set()
        self._start_resume_batches(_batched_by_settings(
            (tile, settings) for tile, (settings, _policy) in held.items()))

    def _failed_and_unstarted(self):
        """#821: the run's failed and never-started tiles with the settings
        each was queued with — taken at run end, before the linger clears
        the rows and their settings."""
        return [
            (tile, self._run_settings.get(tile) or self._toolbar_settings())
            for (tile, state) in self._progress_states.items()
            if state[0] in ("error", "queued")
            and tile in self._run_tiles
            and tile not in self._held_for_stop
        ]

    def _build_failed_again(self):
        """#821: re-queue the last run's failed and not-started tiles with
        the same options, through the resume path's enqueue."""
        (todo, self._retry_tiles) = (self._retry_tiles, [])
        if not self._building:
            self._start_resume_batches(_batched_by_settings(todo))

    def _start_resume_batches(self, batches):
        """Start the resume batches IN ORDER, one preflight at a time.

        The first batch starts the run and the rest queue into it, so a
        later batch must not be enqueued before the run exists — and each
        batch's boundary preflight (and its dialog) is asynchronous.  The
        next batch therefore goes out from the previous one's answer.
        """
        if not batches:
            return
        (tiles, settings), rest = batches[0], batches[1:]
        if self._building:
            def proceed(todo, policy, settings=settings, rest=rest):
                self._queue_into_running_build_now(
                    todo, settings["provider"], settings["zoomlevel"],
                    settings["do_vector"], settings["do_imagery"],
                    settings["do_overlays"], policy,
                    settings.get("overrides"))
                self._start_resume_batches(rest)
        else:
            def proceed(todo, policy, settings=settings, rest=rest):
                self._start_run_now(todo, settings, policy)
                self._start_resume_batches(rest)
        self._ask_boundary_airports(tiles, proceed)

    def _update_build_clock(self):
        import time as _time

        if self._build_t0 is None:
            return
        elapsed = _time.time() - self._build_t0
        self.elapsed_label.setText(
            "Total elapsed %s" % _fmt_duration(elapsed))
        # The engine session owns the estimate (learned per-step model +
        # live in-step rate + the auto-patch model); the view only renders.
        eta = self._last_run_eta
        if self._eta_unreliable:
            # The estimate keeps growing: showing it would be a precise
            # number the run is visibly outrunning.
            self.eta_label.setText("Total remaining: still estimating…")
        elif eta is not None and eta.remaining_seconds is not None:
            self.eta_label.setText(
                "Total remaining ≈ %s"
                % _fmt_remaining(eta.remaining_seconds)
            )
        else:
            self.eta_label.setText("Total remaining —")
        # Per-tile clocks (TileClocks rows, stashed by _on_tile_clocks).
        for tile, entry in self._tile_clocks.items():
            row = self._tile_rows.get(tile)
            if row is None:
                continue
            row[4].setText(_fmt_tile_clock(*entry))

    def _on_auto_patch_failed(self, event):
        """H1: name the airport in the console the moment it dies.

        Parity with the mac app (``BuildModel.swift``, ``case
        .autoPatchFailed``), wording included.  The tile's own
        ``BuildDone(ok=False)`` follows and repeats it in the end-of-run
        report, but the user watching the build sees WHICH airport broke
        WHERE here first — before this handler existed the Qt window
        showed a red row and nothing else, the same silence the
        2026-08-30 death had.
        """
        print(QTFAIL.AIRPORT_FAILED_LINE.format(
            tile=FNAMES.short_latlon(event.lat, event.lon),
            airport=event.airport))

    def _on_pack_missing_art(self, event):
        """#433 (owner RULINGS 2026-10-06c): a pack X-Plane will not load.

        Parity with the mac app (``BuildModel.swift``, ``case
        .packMissingArt``): ``state == "found"`` shows the owner-fixed
        warning, once per pack, tile and missing set; its primary button
        (only when ``can_omit``) sends ``omit_missing_art``.  The other
        states are the completion of that command — the engine's own log
        line already says what happened, so nothing more is shown.
        """
        if getattr(event, "state", "found") != "found":
            return
        key = QTART.warning_key(event)
        if key in self._pack_art_seen:
            return
        self._pack_art_seen.add(key)
        box, primary = QTART.pack_art_box(event, parent=self)
        root, lat, lon = event.pack_root, int(event.lat), int(event.lon)

        def finished(_result, box=box, primary=primary):
            if primary is not None and box.clickedButton() is primary:
                self._session.omit_missing_art(pack_root=root, lat=lat,
                                               lon=lon)
            if box in self._pack_art_boxes:
                self._pack_art_boxes.remove(box)

        box.finished.connect(finished)
        self._pack_art_boxes.append(box)
        box.show()

    def _on_pack_old_forests(self, event):
        """#1360: an airport pack with old flat (X-Plane 11) forests.

        Parity with the mac app (``BuildModel.swift``, ``case
        .packOldForests``): ``state == "found"`` (with ``can_update``)
        asks once per pack, tile and set; Update / Never for this pack send
        ``pack_forests``, Not now sends nothing.  An upgrade or an undo
        re-reads the tile's Modified airports rows; the other states are
        on the console through the engine's own log line.
        """
        self._pack_row_answered(event)
        self._pack_choice_event(
            event, ("upgraded", "undone"), getattr(event, "can_update", False),
            QTFOREST.question_key, QTFOREST.pack_forests_box,
            self._pack_forests_seen, "pack_forests")

    def _on_pack_readonly(self, event):
        """#2174: a read-only airport pack whose writes wait for the answer.

        Parity with the mac app (``BuildModel.swift``, ``case
        .packReadOnly``): ``"found"`` asks once per pack, ``"ask"`` (the
        row's Ask again) every time; Make writable / Not now both send
        ``pack_readonly``.  An outcome re-reads the Modified airports rows;
        ``"writable"`` with ``rebuild`` rebuilds the tile no build waited on.
        """
        state = getattr(event, "state", "")
        if state == "ask":
            import dataclasses
            event = dataclasses.replace(event, state="found")
            self._pack_readonly_seen.discard(QTRO.question_key(event))
        elif state == "writable" and getattr(event, "rebuild", False):
            tile = FNAMES.short_latlon(int(event.lat), int(event.lon))
            reason = (QTRO.RUN_BUSY if self._building
                      else self.rebuild_patch_tile(tile))
            if reason:
                print(QTRO.REBUILD_LATER.format(tile=tile, pack=event.pack,
                                                reason=reason))
        self._pack_choice_event(
            event, ("writable", "not_now", "none", "failed"), True,
            QTRO.question_key, QTRO.pack_readonly_box,
            self._pack_readonly_seen, "pack_readonly")

    def _ask_pack_readonly(self, pack):
        """The read-only row's Ask again (#2174)."""
        tile = self.map.active_tile()
        lat, lon = tile if tile is not None else (None, None)
        self._session.pack_readonly(pack_root=pack["pack_path"], action="ask",
                                    lat=lat, lon=lon)

    def _on_pack_optimise(self, event):
        """#1707: an airport pack "Optimise pack" can lighten.

        Parity with the mac app (``BuildModel.swift``, ``case
        .packOptimise``): ``state == "found"`` (with ``can_optimise``)
        asks once per pack, tile and count, one checkbox per step;
        Optimise (with the steps kept checked) / Never for this pack send
        ``pack_optimise``, Not now sends nothing.  An optimise or an undo
        re-reads the tile's Modified airports rows.
        """
        self._pack_row_answered(event)
        if getattr(event, "state", "") == "ask":
            # the pack row's Optimise: asked every time it is pressed
            import dataclasses
            event = dataclasses.replace(event, state="found")
            self._pack_optimise_seen.discard(QTOPT.question_key(event))
        self._pack_choice_event(
            event, ("optimised", "undone"),
            getattr(event, "can_optimise", False), QTOPT.question_key,
            QTOPT.pack_optimise_box, self._pack_optimise_seen, "pack_optimise")

    def _on_pack_adjust(self, event):
        """#1916: an airport pack's adjustments as one question.

        Parity with the mac app (``BuildModel.swift``, ``case
        .packAdjust``): ``state == "found"`` (or ``"ask"``, the report)
        with a row to choose asks once per pack, tile and row set, every
        row checked; Apply (the rows kept checked) / Never for this pack
        send ``pack_adjust`` with every row shown, Not now sends nothing.
        An applied answer or an undo re-reads the Modified airports rows.
        ``"adjust"`` is the pack row's Adjust… (asked every time it is
        pressed); an outcome with ``rebuild`` rebuilds the tile.
        """
        self._pack_row_answered(event)
        state = getattr(event, "state", "")
        if state == "ask":
            import dataclasses
            event = dataclasses.replace(event, state="found")
            self._pack_adjust_seen.discard(QTADJ.question_key(event))
        elif state == "adjust":
            self._pack_adjust_seen.discard(QTADJ.question_key(event))
        elif state == "applied" and getattr(event, "rebuild", False):
            self._rebuild_after_adjust(event)
        elif state == "pending":
            self._rebuild_pending_tiles(event)
            return
        self._pack_choice_event(
            event, ("applied", "undone"), QTADJ.has_choice(event),
            QTADJ.question_key, QTADJ.pack_adjust_box, self._pack_adjust_seen,
            "pack_adjust")

    def _rebuild_after_adjust(self, event):
        """A pack adjustment the tile's mesh reads (the terrain objects'):
        the tile is rebuilt through the patch box's own path, or the
        console says why not and what to do."""
        tile = FNAMES.short_latlon(int(event.lat), int(event.lon))
        if self._building:
            # the engine keeps the debt and names it when the run ends
            print(QTADJ.REBUILD_QUEUED.format(tile=tile, pack=event.pack))
            return
        reason = self.rebuild_patch_tile(tile)
        if reason:
            print(QTADJ.REBUILD_LATER.format(tile=tile, pack=event.pack,
                                             reason=reason))

    def _rebuild_pending_tiles(self, event):
        """After a run, the tiles a pack answer still owes a rebuild (the
        engine's ``tile_rebuild_pending``): each rebuilt once per debt, the
        console saying why."""
        for row in getattr(event, "items", None) or ():
            if row.get("id") in self._rebuild_pending_ids:
                continue
            self._rebuild_pending_ids.add(row.get("id"))
            tile = row.get("tile") or FNAMES.short_latlon(
                int(row.get("lat", 0)), int(row.get("lon", 0)))
            print(QTADJ.REBUILDING.format(tile=tile, pack=row.get("pack", ""),
                                          change=row.get("change", "")))
            reason = self.rebuild_patch_tile(tile)
            if reason:
                print(QTADJ.REBUILD_LATER.format(
                    tile=tile, pack=row.get("pack", ""), reason=reason))

    def _adjust_pack_from_row(self, pack):
        """The pack row's Adjust… (owner 2026-11-15T13:12Z): the engine's
        report of the pack as it is on the active tile, which opens the
        question (``PackAdjust(state="adjust")``)."""
        tile = self.map.active_tile()
        if tile is None:
            return
        self._pack_row_command(pack, lambda: self._session.pack_adjust(
            pack_root=pack["pack_path"], action="adjust",
            lat=int(tile[0]), lon=int(tile[1])))

    def _review_pack_overlaps(self):
        """Pack choices… (#2180): the active tile's overlapping-packs
        report (``pack_overlaps`` ``action="ask"``), which opens the
        question on every pair with its stored answer."""
        tile = self.map.active_tile()
        if tile is None:
            return
        lat, lon = int(tile[0]), int(tile[1])
        if not self._pack_waits.start(QTWAIT.overlaps_key(lat, lon)):
            return
        print(QTWAIT.checking_line(FNAMES.short_latlon(lat, lon)))
        self._show_pack_choices_wait()
        why = QTWAIT.refusal(self._session.pack_overlaps(action="ask", lat=lat,
                                                         lon=lon))
        if why:
            self._pack_overlaps_answered(lat, lon)
            print(QTWAIT.refused_line(why))

    def _show_pack_choices_wait(self):
        """Pack choices… says "Checking packs…" (disabled) while the active
        tile's question is pending (#2200)."""
        if not hasattr(self, "pack_choices_btn"):
            return
        tile = self.map.active_tile()
        waiting = tile is not None and self._pack_waits.waiting(
            QTWAIT.overlaps_key(int(tile[0]), int(tile[1])))
        self.pack_choices_btn.setText(QTWAIT.CHECKING if waiting
                                      else QTOVER.REVIEW_BUTTON)
        self.pack_choices_btn.setEnabled(not waiting)

    def _pack_overlaps_answered(self, lat, lon):
        self._pack_waits.end(QTWAIT.overlaps_key(lat, lon))
        self._show_pack_choices_wait()

    def _on_pack_overlaps(self, event):
        """#2145: two packs drawing the same large structures, as one
        question per tile and pair set.

        Parity with the mac app (``BuildModel.swift``, ``case .packOverlaps``):
        ``state == "found"`` (or ``"ask"``, the report) with a pair asks
        once, each picker on the remembered answer else the airport pack;
        Apply sends ``pack_overlaps`` ``action="choose"`` with every
        pair's pick, Not now sends nothing.  The report of a tile with no
        pair says so (#2180).  An outcome asks nothing (the engine's log
        line says what was hidden)."""
        state = getattr(event, "state", "found")
        self._pack_overlaps_answered(int(event.lat), int(event.lon))
        outcome = QTWAIT.outcome_line(event)
        if outcome:
            print(outcome)
        key = QTOVER.question_key(event)
        if state == "ask":
            self._overlap_seen.discard(key)
        asks = state in ("found", "ask") and bool(QTOVER.offers(event))
        if not (asks or QTOVER.reports_none(event)) or key in self._overlap_seen:
            return
        self._overlap_seen.add(key)
        box, buttons = QTOVER.pack_overlaps_box(event, parent=self)
        lat, lon = int(event.lat), int(event.lon)

        def finished(_result, box=box, buttons=buttons):
            for action, button in buttons.items():
                if box.clickedButton() is button:
                    if action == "choose":                    # #2200
                        self._pack_waits.start(QTWAIT.overlaps_key(lat, lon))
                        print(QTWAIT.applying_line(FNAMES.short_latlon(lat, lon)))
                    self._session.pack_overlaps(
                        action=action, lat=lat, lon=lon,
                        **box.answer_extra(action))
            if box in self._pack_art_boxes:
                self._pack_art_boxes.remove(box)

        box.finished.connect(finished)
        self._pack_art_boxes.append(box)
        box.show()

    def _on_gateway_airports(self, event):
        """#1989: graded airports X-Plane flattens, as one question.

        Parity with the mac app (``BuildModel.swift``, ``case
        .gatewayAirports``): ``state == "found"`` (or ``"ask"``, the
        report) with an airport to offer asks once per tile and airport
        set, every airport checked; Install (the airports kept checked) /
        Never for these airports / Not now (``"later"``, #2212) send
        ``gateway_airports`` with every airport shown.  An outcome asks nothing
        (the engine's log line says what was installed or why not)."""
        state = getattr(event, "state", "found")
        key = QTGATE.question_key(event)
        if state == "ask":
            self._gateway_seen.discard(key)
        if state not in ("found", "ask") or not QTGATE.offers(event) \
                or key in self._gateway_seen:
            return
        self._gateway_seen.add(key)
        box, buttons = QTGATE.gateway_airports_box(event, parent=self)
        lat, lon = int(event.lat), int(event.lon)

        def finished(_result, box=box, buttons=buttons):
            for action, button in buttons.items():
                if box.clickedButton() is button:
                    self._session.gateway_airports(
                        action=action, lat=lat, lon=lon,
                        **box.answer_extra(action))
            if box in self._pack_art_boxes:
                self._pack_art_boxes.remove(box)

        box.finished.connect(finished)
        self._pack_art_boxes.append(box)
        box.show()

    def _pack_choice_event(self, event, done_states, can_answer, question_key,
                           make_box, seen, command):
        """A per-pack choice's event (#1360, #1707): ``done_states``
        refresh the rows; a ``"found"`` the user can answer asks once
        (``question_key`` into ``seen``) with ``make_box``'s non-modal
        question, whose buttons send the session's ``command``."""
        state = getattr(event, "state", "found")
        if state in done_states:
            self._refresh_modified_airports()
            return
        if state not in ("found", "adjust") or not can_answer:
            return
        key = question_key(event)
        if key in seen:
            return
        seen.add(key)
        box, buttons = make_box(event, parent=self)
        root, lat, lon = event.pack_root, int(event.lat), int(event.lon)

        def finished(_result, box=box, buttons=buttons):
            for action, button in buttons.items():
                if box.clickedButton() is button:
                    # a box with steps (#1707) sends the ones kept checked;
                    # the adjustments box (#1916) says what it sends
                    if hasattr(box, "answer_extra"):
                        extra = box.answer_extra(action)
                    elif action == "update" and getattr(box, "step_boxes", None):
                        extra = {"steps": box.checked_steps()}
                    else:
                        extra = {}
                    getattr(self._session, command)(
                        pack_root=root, action=action, lat=lat, lon=lon, **extra)
            if box in self._pack_art_boxes:
                self._pack_art_boxes.remove(box)

        box.finished.connect(finished)
        self._pack_art_boxes.append(box)
        box.show()

    def _on_slow_step(self, event):
        """#1351: a slow step of one tile, shown non-modally.

        Parity with the mac app (``BuildModel.swift``, ``case
        .slowStep``): a later event of the same tile and step replaces the
        open box's words, ``resolved`` closes it.  "Cancel this tile" is
        the row's stop sign; the other answers go to the engine."""
        key = QTSLOW.alert_key(event)
        open_box = self._slow_step_boxes.get(key)
        if getattr(event, "resolved", False):
            if open_box is not None:
                self._slow_step_boxes.pop(key, None)
                open_box.close()
            return
        if open_box is not None:
            QTSLOW.update_slow_step_box(open_box, event)
            return
        box, buttons = QTSLOW.slow_step_box(event, parent=self)
        tile = (key[0], key[1])

        def finished(_result, box=box, buttons=buttons):
            if self._slow_step_boxes.get(key) is not box:
                return                   # closed by the engine: no answer
            self._slow_step_boxes.pop(key, None)
            for choice, button in buttons.items():
                if box.clickedButton() is button:
                    if choice == "cancel":
                        self._cancel_tile_clicked(tile)
                    else:
                        self._session.slow_step_choice(tile[0], tile[1],
                                                       choice)

        box.finished.connect(finished)
        self._slow_step_boxes[key] = box
        box.show()

    def _undo_pack_forests(self, pack):
        """#1360: the pack row's tree button — every upgraded DSF of the
        pack gets its original forest definitions back (the engine
        command; it completes with a PackOldForests event that refreshes
        the rows)."""
        if self._pack_row_busy(pack):
            return
        self._pack_row_command(pack, lambda: self._session.pack_forests(
            pack_root=pack["pack_path"], action="undo"))

    def _pack_optimise_from_row(self, pack, undo):
        """#1707: the pack row's Optimise (the question for the active
        tile's DSF, its steps ticked as the pack's current choice) or Undo
        optimise (every optimised DSF of the pack); the engine command
        completes with a PackOptimise event."""
        if self._pack_row_busy(pack):
            return
        if undo:
            self._pack_row_command(pack, lambda: self._session.pack_optimise(
                pack_root=pack["pack_path"], action="undo"))
            return
        tile = self.map.active_tile()
        if tile is None:
            return
        # the question with the pack's current choice ticked (state "ask")
        self._pack_row_command(pack, lambda: self._session.pack_optimise(
            pack_root=pack["pack_path"], action="ask", lat=int(tile[0]),
            lon=int(tile[1])))

    def _pack_row_command(self, pack, send):
        """#2200 (the mac app's ``sendPackRowCommand``): one pending
        command per pack row — pressed again before the engine answers, it
        is ignored; a refusal is one console line."""
        key = QTWAIT.pack_key(pack["pack_path"])
        if not self._pack_waits.start(key):
            return
        why = QTWAIT.refusal(send())
        if why:
            self._pack_waits.end(key)
            print(QTWAIT.refused_line(why))

    def _pack_row_answered(self, event):
        """The pack row's pending command is answered (#2200)."""
        self._pack_waits.end(QTWAIT.pack_key(getattr(event, "pack_root", "")))

    def _on_build_done(self, event):
        """One tile's terminal outcome: remember it (with the tile's own
        wall time) for the end-of-run console report."""
        tile = (event.lat, event.lon)
        self._feed_step_strip(event)
        started_at = self._tile_started_at.get(tile)
        seconds = (time.time() - started_at) if started_at else None
        # #562 / #564: the engine's own words — what, why, what to do —
        # on the console now, and in the run's one box at the end.
        self._tile_results[tile] = (
            event.ok, QTFAIL.report_phrase(event), seconds)
        lines = QTFAIL.console_lines(event)
        if lines:
            print("\n".join(lines))
            self._run_issue_events.append(event)
            # #1341: kept on the row, whose status reopens them.
            self._row_issues[tile] = event
            self._render_row_state(tile)
        # #695: a cause the user can fix is asked NOW, not at the run's end.
        if not event.ok and self._link_fixes.offer(event):
            self._show_link_fix()
        if event.ok and QTONDEMAND_BUILD.installs(self):
            self._auto_install_tile(tile)

    def _auto_install_tile(self, tile):
        """Link a just-finished tile into Custom Scenery.

        The manual toggle's engine call, minus its dialogs: a batch of
        twenty tiles must not produce twenty modal errors, so a failure
        is reported on the console and the tile simply stays uninstalled.
        The tile's build dir comes from the scan, which for a FIRST build
        has not seen it yet — the folder is where this run put it, so it
        is derived rather than looked up.
        """
        import O4_Config_Utils as CFG

        if not CFG.custom_scenery_dir or tile in self._installed:
            return
        (lat, lon) = tile
        build_dir = self._tile_folder(tile)
        try:
            LINKS.install(lat, lon, build_dir, CFG.custom_scenery_dir)
        except (OSError, ValueError) as exc:
            print(
                "Could not install %s in X-Plane: %s"
                % (FNAMES.short_latlon(lat, lon), exc)
            )
            return
        self._installed.add(tile)
        self.map.set_installed(self._installed)
        print("Installed %s in X-Plane." % FNAMES.short_latlon(lat, lon))
        if tile == self.map.active_tile():
            self.install_check.setChecked(True)

    def _auto_install_changed(self, checked):
        """Persist the auto-install switch (mac app: OrthoLinkTiles)."""
        self.prefs[AUTO_INSTALL_KEY] = bool(checked)
        save_prefs(self.prefs)

    def _storage_auto_clean(self):
        """Settings > Storage's automatic cleanup (#1724), at launch and
        after each run; off by default, never while a build runs."""
        import O4_Qt_Settings_Storage as QTSTORE
        # The thread holds the SESSION, never the window: a worker thread
        # dropping the last reference to a QMainWindow destroys it off the
        # GUI thread (a segfault / bus error at the next GC).
        session = self._session
        QTSTORE.run_auto_clean(lambda: bool(session._building), print)

    def _auto_measure(self):
        """Convert existing tiles' Measure, by itself (owner
        2026-11-12T19:08Z): in the background on its own process when
        Custom Scenery holds per-tile packs and the kept measure is
        missing or stale (``O4_Qt_Convert_Tiles.auto_measure``)."""
        import O4_Config_Utils as CFG
        import O4_Qt_Convert_Tiles as QTCONVERT
        QTCONVERT.auto_measure(CFG.custom_scenery_dir)

    def _on_run_done(self, event):
        self._building = False
        self._sync_custom_patch_use()
        self._sync_pack_rows_busy()
        self._storage_auto_clean()
        for box in list(self._slow_step_boxes.values()):
            box.close()
        self._slow_step_boxes = {}
        self._last_run_eta = None
        # The window describes the run that just ended; the next run's
        # estimate is judged on its own samples.
        self._eta_samples = []
        self._eta_unreliable = False
        # One last render so every row shows its frozen final clock,
        # then stop ticking (the stash stays for the visible rows).
        self._update_build_clock()
        self._elapsed_timer.stop()
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("■ Stop")
        self.setWindowTitle("XPTerrainBuilder " + O4_Version.version)
        total_seconds = (
            time.time() - self._build_t0
            if self._build_t0 is not None else None
        )
        # This run's rows only: earlier runs' rows stay listed (#1341).
        run_states = {tile: state
                      for tile, state in self._progress_states.items()
                      if tile in self._run_tiles}
        (summary, detail_lines) = _compose_run_report(
            sorted(run_states),
            self._tile_results,
            run_states,
            total_seconds,
            self._stop_requested,
        )
        print("\n".join([summary] + detail_lines))
        self._status(summary)
        (issue_events, self._run_issue_events) = (self._run_issue_events, [])
        self._retry_tiles = self._failed_and_unstarted()
        self._show_issues_box(issue_events)
        self.progress_title.setText("<b>%s</b>" % summary)
        UI.is_working = False
        self._update_build_summary()
        # Re-gate the info panel for the active tile now that the run is
        # over (install toggle, Modified-airports revert re-enabled).
        self._active_changed(self.map.active_tile())

        def revert():
            # A new run may have started inside the linger window; its
            # Activity display must not be torn down under it.
            if self._building:
                return
            self._end_run_display()
            self._selection_changed()

        self._after(5000, revert)
        # Re-queues still held for a stop get their own follow-up run.  A
        # run the user STOPPED wholesale takes them down with it — stop is
        # the inverse of resume, at any scale.
        if self._stop_requested:
            self._held_for_stop = {}
            self._stop_pending = set()
        else:
            self._start_held_tiles()
        self.refresh_tiles()
        QApplication.beep()

    def _end_run_display(self):
        """The run is over (its linger ended): its title, clock and map
        badges go, and so does any row it left live (a tile it never
        started).  Every finished row stays until the app quits (#1341)
        — a stopped one with its resume button and the settings a resume
        needs."""
        for tile in [tile for tile, state in self._progress_states.items()
                     if not ACTORDER.is_finished(state[0], state[1])]:
            self._progress_states.pop(tile)
            self._tile_clocks.pop(tile, None)
            self._step_strips.pop(tile, None)
            row = self._tile_rows.pop(tile, None)
            if row is not None:
                row[2].deleteLater()
        self._run_tiles = set()
        self._sync_row_order()
        self.map.set_progress(self._map_progress())
        self._set_activity_box_visible(bool(self._activity_rows()))
        # There is no elapsed left to report, only finished rows.
        self.progress_title.setText("")
        self.elapsed_label.setText("")
        self.eta_label.setText("")

    def request_stop(self):
        self._stop_requested = True
        # Stopping the whole run takes the held re-queues with it: a
        # follow-up run starting behind a wholesale stop is the opposite
        # of what the button was pressed for.
        self._held_for_stop = {}
        self._session.cancel()
        self.stop_btn.setText("Stopping after current step…")
        self.stop_btn.setEnabled(False)

    # ------------------------------------------------------------------
    # Console / status
    # ------------------------------------------------------------------
    def _drain_console(self):
        chunks = []
        try:
            while True:
                chunks.append(self._console_queue.get_nowait())
        except queue.Empty:
            pass
        if chunks:
            # Filtered to the map selection when tiles are selected
            # (#1226); otherwise shown as it comes.  A background job's
            # lines (#2148) go to the engine log, not the console.
            for line in self.console_drawer.append_text("".join(chunks)):
                self._stderr_log.write(line + "\n")

    CONSOLE_DEFAULT_LINES = 6

    def _console_default_height(self):
        metrics = self.console.fontMetrics()
        document_margin = int(self.console.document().documentMargin())
        return (
            self.CONSOLE_DEFAULT_LINES * metrics.lineSpacing()
            + 2 * (self.console.frameWidth() + document_margin)
        )

    def _apply_console_height(self, height):
        sizes = self.splitter.sizes()
        total = sum(sizes)
        if total <= 0:
            return
        height = max(0, min(int(height), total // 2))
        self.splitter.setSizes([total - height, height])

    def showEvent(self, event):
        super().showEvent(event)
        if not self._console_defaulted:
            self._console_defaulted = True
            # the patch library's check when the app opens (#1699 phase 2)
            QTPATCHLIB.check_at_launch(self.working_dir())
            # Windows: .xptb double-click opens this copy (#2143).
            import O4_Windows_Assoc as WINASSOC
            WINASSOC.check_at_launch()
            # No World folder at the start (#2007): made, then asked once.
            import O4_Config_Utils as CFG
            import O4_Qt_World_Onboard as QTONBOARD
            self.world_onboarding = QTONBOARD.check_at_launch(
                self, CFG.custom_scenery_dir)
            self._sync_console_button()
            if not self._layout_restored and self.console_drawer.isVisible():
                self._apply_console_height(self._console_default_height())

    def toggle_console(self):
        self.set_console_visible(not self.console_drawer.isVisible())

    def set_console_visible(self, visible):
        """Show or hide the console drawer at a STEADY size: re-opening
        restores the height it had when hidden (default: 6 lines)."""
        if visible != self.console_drawer.isVisible():
            if visible:
                self.console_drawer.setVisible(True)
                self._apply_console_height(
                    self._console_height or self._console_default_height()
                )
            else:
                self._console_height = self.splitter.sizes()[1]
                self.console_drawer.setVisible(False)
        self._sync_console_button()

    def _sync_console_button(self):
        self.console_btn.setText(
            "Console ▴" if self.console_drawer.isVisible() else "Console ▾"
        )

    def _hover(self, lat, lon):
        readout = getattr(self, "_cursor_readout", None)
        if readout is None:                 # the label is made after the map
            from O4_Qt_Cursor_Readout import CursorReadout
            readout = self._cursor_readout = CursorReadout(
                self.coords_label, self.patch_editor.engine, lambda: self._built, self,
                pack_label=self.patch_editor.pack_label_at,
                photo_label=self._world_photo_at)
        readout.hover(lat, lon)

    def _world_photo_at(self, lat, lon):
        """"photo: <provider>" of the World tile under the cursor (#2018),
        or None (Mac: ``MapCanvasView.cursorPhoto``)."""
        import O4_World_State_Text as WTEXT
        world = self.map.world().get((math.floor(lat), math.floor(lon)))
        text = WTEXT.photo_text(world.fields() if world is not None else None)
        return text or None

    def _update_zoom_label(self):
        self.zoom_label.setText(
            "z%.0f · %s" % (self.map.zoom_level(), self.map.display_code())
        )

    def _status(self, message):
        self.statusBar().showMessage(message, 8000)

    def _rebuild_tile_missing_textures(self, tile):
        """The missing-textures row's "Rebuild Tile": the patch box's own
        path, which says why not when it cannot."""
        reason = self.rebuild_patch_tile(FNAMES.short_latlon(*tile))
        if reason:
            self._status(reason)

    def _update_tile_imagery(self, tile):
        """The imagery check's "Update Imagery" (#1666): confirm, remove the
        tile's downloaded imagery, then rebuild it — never during a run."""
        if self._building:
            self._status("Wait for the current run to finish, then update the imagery.")
            return
        import O4_Imagery_Freshness as FRESH
        answer = QMessageBox.question(
            self, FRESH.UPDATE_CONFIRM_TITLE, FRESH.UPDATE_CONFIRM_TEXT,
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Ok:
            return
        from o4_engine.imagery_commands import discard_for_info
        reason = self.rebuild_patch_tile(
            FNAMES.short_latlon(*tile),
            before_start=lambda: discard_for_info(self._built.get(tuple(tile))))
        if reason:
            self._status(reason)

    # ------------------------------------------------------------------
    def rebuild_patch_tile(self, tile_key, before_start=None):
        """The patch box's "Rebuild tile": select the tile and build it
        through the Build box's own path (its recorded source and zoom);
        the sentence why not, or None.  ``before_start()`` runs once the
        build is certain to start (outside a run only), just before it."""
        tile = FNAMES.parse_tile_key(tile_key)
        if tile is None:
            return None
        self.map.set_active(tile[0], tile[1])      # selects it, syncs source / ZL
        blocked = self.xplane_block_reason()
        if blocked:
            return blocked
        if QTONDEMAND_BUILD.skips_built(self) and tuple(tile) in self._built:
            return ("This tile can't be rebuilt now. Turn off “Skip already-built "
                    "tiles” and try again.")
        if not self._building:
            if before_start is not None:
                before_start()
            self.start_build()
            return None
        if before_start is not None:
            return "Wait for the current run to finish."
        # #1322: a build is running — the tile joins it, with the source
        # and zoom it was built with, unless it is already part of it.
        tile = tuple(tile)
        if self._tile_in_active_run(tile):
            return "This tile is already in this run."
        settings = dict(self._toolbar_settings() or {
            "do_vector": self.chk_vector.isChecked(),
            "do_imagery": self.chk_imagery.isChecked(),
            "do_overlays": False,           # the engine adds it (#2021)
        })
        info = self._built.get(tile)
        if info is not None and info.provider:
            settings["provider"] = info.provider
        if info is not None and info.zl:
            settings["zoomlevel"] = info.zl
        if not settings.get("provider") or not settings.get("zoomlevel"):
            return "Pick an imagery source and zoom level to build this tile."
        self._queue_into_running_build(
            [tile], settings["provider"], settings["zoomlevel"],
            settings["do_vector"], settings["do_imagery"],
            settings["do_overlays"])
        return None

    def closeEvent(self, event):
        # Unsaved patch edits ask first (Save / Don't Save / Cancel).
        if not self.patch_editor.confirm_quit():
            event.ignore()
            return
        if self._building:
            answer = QMessageBox.question(
                self,
                "Build in progress",
                "A build is running. Stop it and quit?",
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            # Through the session, not the raw flag: a parallel run must
            # relay the cancel to its worker subprocesses — and quitting
            # must also TERMINATE them (this process dies before their
            # graceful step-end retirement; a child left behind keeps
            # building headless and races the next session's caches).
            self._session.shutdown()
            UI.red_flag = True
        tile = self.map.active_tile()
        if tile:
            self.prefs["last_lat"], self.prefs["last_lon"] = tile
        # An unresolved combo ("--", index -1) keeps the previous pref.
        if self.imagery_combo.currentIndex() >= 0:
            self.prefs["imagery"] = self.imagery_combo.currentText()
        self.prefs["window_geometry"] = bytes(
            self.saveGeometry().toBase64()
        ).decode("ascii")
        self.prefs["splitter_state"] = bytes(
            self.splitter.saveState().toBase64()
        ).decode("ascii")
        self.prefs["console_visible"] = self.console_drawer.isVisible()
        save_prefs(self.prefs)
        self._closed = True
        self._cancel_deferred()
        # The reanchor probe: no result after close, its worker joined.
        self._reanchor_probe.close()
        self._stale_probe.close()
        self._customized_probe.close()
        self.imagery_freshness_row.close_probe()
        self.fly_pane.end_on_quit()             # quitting ends the flight (#2105)
        self._stop_imagery_follow()
        # The 3D preview's building reader runs in a worker process (#753).
        self.patch_editor.engine.close()
        event.accept()


def _fmt_date(mtime):
    if not mtime:
        return "—"
    import datetime

    return datetime.datetime.fromtimestamp(mtime).strftime("%d %b %Y %H:%M")


def _fmt_arc_seconds(resolution_arc_seconds):
    """Human text for a base-source posting, e.g. '1 arc-second (~30 m)'."""
    if not resolution_arc_seconds:
        return "unknown resolution"
    value = float(resolution_arc_seconds)
    if value < 1.0:
        text = "1/%d arc-second" % round(1.0 / value)
    elif value == int(value):
        text = "%d arc-second" % int(value)
    else:
        text = "%.2f arc-second" % value
    return "%s (~%d m)" % (text, round(value * 30))


def _imagery_line(info):
    """The Imagery row (#2033): source and zoom level on one line,
    ``"BI, ZL16–19"`` with the airports' cover zoom (mac-app parity:
    ``O4Glossary.imagerySummary``)."""
    provider, zl = (TINFO.effective_imagery(info) or ("?", None))[:2]
    mode = (getattr(info, "high_zl_airports", "") or "").strip()
    cover = info.cover_zl if mode not in ("", "False") else None
    return GLOSSARY.imagery_summary(provider, zl, cover)


def _elevation_row_texts(
    lat, lon, tile_custom_dem="", tile_elevation_level="auto"
):
    """The (base, airport lidar) strings for the tile-info elevation rows.

    Everything behind this is offline (registry, local files, the
    cached inset index) — see summarize_tile_elevation_sources — so it
    runs on every selection change without stalling the UI.
    ``tile_elevation_level`` steers the base-class preference so the row
    reports the same base source a build would pick.
    """
    import O4_DEM_Utils as DEM
    import O4_Airport_Elevation_Insets as ELEVATION_PROVIDERS

    summary = ELEVATION_PROVIDERS.summarize_tile_elevation_sources(
        lat,
        lon,
        DEM.base_elevation_source,
        elevation_level=tile_elevation_level,
    )
    if tile_custom_dem:
        # The tile config pins its own source; the first ";"-token is
        # the base, the rest are local insets.
        base_text = "custom: " + (
            os.path.basename(tile_custom_dem.split(";")[0])
            or tile_custom_dem
        )
    else:
        base_text = "%s, %s" % (
            summary["base_code"],
            _fmt_arc_seconds(summary["base_resolution_arc_seconds"]),
        )
        if summary["base_is_fallback"]:
            base_text += " (default)"
    if summary["fetched_airports"] is not None:
        pieces = []
        if summary["fetched_airports"]:
            pieces.append(
                "%d airport%s fetched"
                % (
                    summary["fetched_airports"],
                    "s" if summary["fetched_airports"] > 1 else "",
                )
            )
        if summary["no_coverage_airports"]:
            pieces.append(
                "%d without coverage" % summary["no_coverage_airports"]
            )
        lidar_text = " · ".join(pieces) if pieces else "no airports found"
    elif summary["inset_providers"]:
        # Sources a build WOULD fetch from (nothing downloaded yet) —
        # the fetched case above announces itself ("N airports
        # fetched"), so the bare list is unambiguous and the narrow
        # field spends its width on the source names.
        lidar_text = ", ".join(
            "%s (%s m)"
            % (code, ("%g" % resolution) if resolution else "?")
            for (code, resolution) in summary["inset_providers"]
        )
    else:
        lidar_text = "none for this region"
    return (base_text, lidar_text)


def _fmt_duration(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return "%d s" % seconds
    if seconds < 3600:
        return "%d m %02d s" % (seconds // 60, seconds % 60)
    return "%d h %02d m" % (seconds // 3600, (seconds % 3600) // 60)


def _fmt_tile_clock(elapsed, remaining, finished):
    """One Activity row's clock text from a TileClocks entry.

    Finished: the final elapsed alone.  Active: "elapsed · ~remaining"
    (the estimate is the tile's OWN outstanding work).  Queued: "~est"
    alone.  A missing estimate is a dash on an active tile and empty on
    a queued one — a row of dashes before anything starts is noise.
    """
    if finished:
        return _fmt_duration(elapsed)
    if elapsed > 0:
        if remaining is not None:
            return "%s · ~%s" % (_fmt_duration(elapsed),
                                 _fmt_remaining(remaining))
        return "%s · —" % _fmt_duration(elapsed)
    if remaining is not None:
        return "~%s" % _fmt_remaining(remaining)
    return ""


def _compose_run_report(tiles, tile_results, progress_states,
                        total_seconds, stopped):
    """The end-of-run console report: ``(summary, detail_lines)``.

    One tile: a single summary line naming the tile and its build time
    (or its failure).  Several tiles: a whole-run summary line, then one
    detail line per tile — its build time, or why it failed.  A stopped
    run keeps the done/failed counts in the summary; tiles the stop (or
    a failure) prevented from finishing say so in their detail line.

    ``tile_results`` maps tile -> (ok, error, seconds) from BuildDone;
    ``seconds`` (and ``total_seconds``) may be None when no timing was
    observed (e.g. a run that never started a step).
    """
    total_text = (
        _fmt_duration(total_seconds) if total_seconds is not None else None)

    def _tile_outcome(tile):
        """(ok_or_None, phrase) — ok None means the tile never finished."""
        result = tile_results.get(tile)
        if result is None:
            (_state, label, _percent) = progress_states.get(
                tile, (None, None, 0))
            if label == "stopped":
                return (None, "stopped before finishing")
            return (None, "never started")
        (ok, error, seconds) = result
        duration = _fmt_duration(seconds) if seconds is not None else None
        if ok:
            # ``error`` on a built tile is "with warnings" (#564).
            built = "built in %s" % duration if duration else "built"
            return (True, "%s %s" % (built, error) if error else built)
        reason = error or "failed (see the console log)"
        if duration:
            return (False, "failed after %s — %s" % (duration, reason))
        return (False, "failed — %s" % reason)

    if len(tiles) == 1 and not stopped:
        tile = tiles[0]
        name = FNAMES.short_latlon(*tile)
        result = tile_results.get(tile)
        if result is not None:
            (ok, error, seconds) = result
            duration = (
                _fmt_duration(seconds) if seconds is not None
                else total_text)
            if ok:
                tail = " %s." % error if error else "."
                if duration:
                    return ("Tile %s finished in %s%s"
                            % (name, duration, tail), [])
                return ("Tile %s finished%s" % (name, tail), [])
            (_ok, phrase) = _tile_outcome(tile)
            return ("Tile %s %s." % (name, phrase), [])
        return ("Tile %s was not built." % name, [])

    ok_count = sum(
        1 for tile in tiles if tile_results.get(tile, (False,))[0])
    failed_count = sum(
        1 for tile in tiles
        if tile in tile_results and not tile_results[tile][0])
    if stopped:
        summary = "Build stopped%s: %d done, %d failed." % (
            " after %s" % total_text if total_text else "",
            ok_count, failed_count)
    elif failed_count:
        summary = "Build finished%s: %d ok, %d failed." % (
            " in %s" % total_text if total_text else "",
            ok_count, failed_count)
    else:
        summary = ("Build finished in %s." % total_text
                   if total_text else "Build finished.")
    detail_lines = [
        "  %s: %s" % (FNAMES.short_latlon(*tile), _tile_outcome(tile)[1])
        for tile in tiles
    ]
    return (summary, detail_lines)


def _fmt_remaining(seconds):
    """Remaining-time display: an ESTIMATE, so past two minutes it
    rounds to whole minutes — second-level digits on a figure that
    honestly drifts both ways read as a clock counting up."""
    seconds = int(seconds)
    if seconds < 120:
        return _fmt_duration(seconds)
    if seconds < 3600:
        return "%d m" % round(seconds / 60.0)
    return _fmt_duration(seconds)


def _provider_label(providers):
    """One source's name, or "Multiple" — the combined offer's rows."""
    providers = sorted(providers)
    if len(providers) == 1:
        return providers[0]
    return "Multiple" if providers else "—"


#: One size format for the info pane and the Library window.
_fmt_size = QTLIBRARY.fmt_size
