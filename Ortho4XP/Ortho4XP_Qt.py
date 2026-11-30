#!/usr/bin/env python3
"""Ortho4XP — map-first Qt UI (preview).

Usage:  python3 Ortho4XP_Qt.py

The legacy Tkinter UI and the command line remain available via Ortho4XP.py.
"""
import os
import sys

# Deterministic builds, defense in depth: the pavement builder pins every
# hash-order-sensitive iteration at the source, and the frozen executable
# additionally starts with hash_seed=0 (bootloader OPTION in
# Ortho4XP_Qt.spec).  Exporting the variable here makes every child process
# (engine tile-build workers, elevation-inset fetchers — they inherit
# os.environ) run under the same pinned seed, covering any future
# regression.  setdefault so an explicitly chosen seed is respected.
os.environ.setdefault("PYTHONHASHSEED", "0")

Ortho4XP_dir = ".." if getattr(sys, "frozen", False) else "."

sys.path.append(os.path.join(Ortho4XP_dir, "src"))

# THE CONSOLE IS UTF-8 BEFORE ANYTHING PRINTS (issues #171, #125).  One
# derivation site, ``src/O4_Console_Encoding.py``; this is the engine's
# call into it, and it comes FIRST because the very next block can print
# a PROJ self-check failure to stderr.  Without it the frozen Windows
# engine writes stderr in the ANSI code page (``Adolfo Su?rez``, #125)
# and any non-cp1252 character in a printed string is an exception, not
# mojibake (#171).  Parity twin: tests/test_frozen_spec_parity.py.
import O4_Console_Encoding
import O4_Process_Environment  # noqa: E402 - after the src path, like the line above
O4_Console_Encoding.configure_console_streams()

# No MallocStackLogging* variable reaches a child process: macOS prints a
# line per process that inherits one (one per pool worker; owner
# 2026-11-17).  Before the first spawn below; O4_Process_Environment.
O4_Process_Environment.strip_malloc_stack_logging()
# No worker process is forked on macOS (#2309).
O4_Process_Environment.spawn_workers_without_fork()

# THEN, before any dispatch: claim the multiprocessing spawn bootstrap — the
# same call, for the same reason, as in Ortho4XP.py.  On Windows and Linux
# THIS file is the frozen engine: a spawned worker (the auto-patch airport
# pool and its Manager, the v2 work pool of issue #362, the resource tracker)
# is this executable re-exec'd as `Ortho4XP_Qt --multiprocessing-fork …`, and
# PyInstaller's rthook only DEFINES multiprocessing.freeze_support as the
# diverter.  Without this call the child falls through every dispatch below
# and starts the Qt application: one window per worker, a parent that never
# hears from them (measured, lane `frozenpool`: every pool FELL BACK with
# "a worker died" and the airport pool's Manager raised EOFError).  From
# source it is a no-op.  After the console pin and env strip only: the
# diverted child never returns, so its streams are pinned first.  Parity
# twin: tests/test_frozen_spec_parity.py.
if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()

# The frozen bundle carries two independent libproj copies (pyproj's wheel and
# GDAL's), each with its own proj.db: each must read the database it shipped
# with, and the user's PROJ_LIB/PROJ_DATA must not redirect either
# (docs/specs/proj-runtime-robustness-spec.md).  Runs before the first
# pyproj/osgeo import in this process; the src path above is what makes
# O4_Proj_Runtime importable here (frozen bundles carry the src modules).
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    import O4_Proj_Runtime

    O4_Proj_Runtime.pin_frozen_proj(sys._MEIPASS)
    # HTTPS through Python trusts the OS root store, as GDAL's Schannel
    # curl already does (issue #121).  ``--no-truststore`` exists only as
    # the before-arm of ``--tls-selfcheck``.
    if not ("--tls-selfcheck" in sys.argv and "--no-truststore" in sys.argv):
        O4_Proj_Runtime.trust_system_certificate_store()
    _lib_path = os.path.join(sys._MEIPASS, "_internal")
    os.environ["DYLD_LIBRARY_PATH"] = (
        _lib_path + ":" + os.environ.get("DYLD_LIBRARY_PATH", "")
    )

# TLS self-check as a CLI (issue #121): both HTTPS stacks against one URL.
if __name__ == "__main__" and "--tls-selfcheck" in sys.argv:
    import O4_Proj_Runtime
    sys.exit(O4_Proj_Runtime.tls_selfcheck_main(sys.argv))

# Lazy-import smoke test as a CLI (#130): the frozen bundle must carry
# every package the engine imports inside a function (laspy).
if __name__ == "__main__" and "--import-selfcheck" in sys.argv:
    import O4_Import_Selfcheck
    sys.exit(O4_Import_Selfcheck.import_selfcheck_main(sys.argv))

# PROJ self-check as a CLI: exits 0 healthy / 1 broken, ahead of every heavy
# import (Qt included) so a broken bundle is diagnosable without loading the
# application.
if __name__ == "__main__" and "--proj-selfcheck" in sys.argv:
    import O4_Proj_Runtime

    _proj_error = O4_Proj_Runtime.preflight()
    print(_proj_error if _proj_error else "PROJ selfcheck OK")
    sys.exit(1 if _proj_error else 0)

# The work pool"s self-check as a CLI (issue #362, RULINGS 2026-10-05d): the
# frozen bundle spawns workers of ITSELF, shares memory with them and nests
# under the airport pool — src/O4_Pool_Selfcheck.py carries the argument.
if __name__ == "__main__" and "--pool-selfcheck" in sys.argv:
    import O4_Pool_Selfcheck
    sys.exit(O4_Pool_Selfcheck.main(sys.argv))

# THE LERC DECODE WORKER (owner RULINGS 2026-09-12as (3) / 2026-09-13a (1)):
# the elevation inset fetcher spawns ``sys.executable --lerc-decode IN OUT``
# when frozen (``elevation_access.capabilities.lerc_worker_argv``) to decode a
# LERC asset out of process — imagecodecs' LERC decoder and the osgeo
# libraries abort a process that loads both.  On Windows and Linux THIS
# binary is the engine, so ``sys.executable`` is this file's frozen self and
# the dispatch has to live here, exactly as it does in Ortho4XP.py: ahead of
# the PROJ preflight, Qt and every other heavy import, so the child loads the
# codecs and nothing else.  Without it the Windows/Linux app silently skipped
# every LERC source and New Zealand's 1 m lidar degraded to the base tier.
if __name__ == "__main__" and "--lerc-decode" in sys.argv:
    import O4_LERC_Decode

    sys.exit(O4_LERC_Decode.main(sys.argv[1:]))

# One self-check per top-level process: multiprocessing helpers re-import this
# module as "__mp_main__" and --engine-worker children skip it — neither runs
# the gated pipeline-step entries, which execute only in the top-level process.
# A failure does not stop the process (the UI and the protocol still work) —
# the pipeline steps refuse via refuse_reason().
if __name__ == "__main__" and "--engine-worker" not in sys.argv:
    import O4_Proj_Runtime

    _proj_error = O4_Proj_Runtime.preflight()
    if _proj_error:
        print("ERROR: PROJ runtime self-check failed", file=sys.stderr)
        print(_proj_error, file=sys.stderr)

# Build-worker mode BEFORE any Qt import (docs/specs/parallel-tile-builds.md
# §3.2): the frozen application serves as its own worker child, mirroring
# the same early branch in Ortho4XP.py.  Everything after this line is
# unreachable in worker mode.
if "--engine-jsonl" in sys.argv:
    from o4_engine import jsonl

    if "--engine-worker" not in sys.argv:
        # Application-process session (a front end drives this process
        # over the protocol): start extract maintenance like the Qt
        # window does. Parallel-build worker children carry
        # --engine-worker and must never run it.
        try:
            import O4_OSM_Extracts as EXTRACTS
            EXTRACTS.start_background_maintenance()
        except Exception:
            pass
    # owns_process: the transport bounds this process's life — front-end
    # death (stdin EOF, SIGTERM, ppid change) stops any in-flight build
    # and exits, so no orphan engine can keep building headless.
    jsonl.serve(sys.stdin, sys.stdout, owns_process=True)
    sys.exit(0)

try:
    from PySide6.QtWidgets import (
        QApplication,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QVBoxLayout,
    )
except ImportError:
    print(
        "The Qt UI needs PySide6. Install it into your Ortho4XP environment:\n"
        "    pip install PySide6\n"
        "or keep using the legacy UI:  python3 Ortho4XP.py"
    )
    sys.exit(1)


class XPTBApplication(QApplication):
    """The application, with the one event the app object itself must
    see: a file opened on the app icon (``QFileOpenEvent``, macOS; #1979).

    An application-wide event filter did this before, and an application
    filter written in Python takes the GIL for EVERY event of every widget
    (paints, timers, mouse moves): with the in-process engine's scan
    threads holding it, the window stalled at launch (#2055).  ``event``
    is only called for the events sent to the application object."""

    file_open = None    # the window's ``DropFilter.file_opened``

    def event(self, event):     # noqa: N802 (Qt's name)
        handler = self.file_open
        if handler is not None and handler(event):
            return True
        return super().event(event)


class DataFolderDialog(QDialog):
    """First-launch chooser: where should XPTerrainBuilder keep its
    downloads, caches, settings and built tiles?  (The Mac app's
    DataFolderSheet.)"""

    def __init__(self, initial_path):
        super().__init__()
        self.setWindowTitle("Choose a Data Folder")
        self.setMinimumWidth(560)

        # The Mac app's DataFolderSheet copy, word for word.
        intro = QLabel(
            "XPTerrainBuilder stores downloaded imagery, elevation data, "
            "caches and built scenery tiles here. Builds can grow to tens "
            "of gigabytes, so pick a disk with plenty of free space. You "
            "can change this later in Settings."
        )
        intro.setWordWrap(True)

        self.path_edit = QLineEdit(initial_path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)

        buttons = QDialogButtonBox()
        use_button = buttons.addButton(
            "Continue", QDialogButtonBox.AcceptRole
        )
        buttons.addButton("Quit", QDialogButtonBox.RejectRole)
        use_button.setDefault(True)
        buttons.accepted.connect(self._accept_if_usable)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(path_row)
        layout.addWidget(buttons)

    def _browse(self):
        start = self.path_edit.text().strip() or os.path.expanduser("~")
        while start and not os.path.isdir(start):
            start = os.path.dirname(start)
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose the Ortho4XP data folder", start
        )
        if chosen:
            self.path_edit.setText(chosen)

    def _accept_if_usable(self):
        import O4_File_Names as FNAMES

        path = os.path.abspath(os.path.expanduser(self.path_edit.text().strip()))
        if not path:
            return
        problem = FNAMES.data_root_problem(path)
        if problem:
            QMessageBox.warning(
                self,
                "Folder not usable",
                "XPTerrainBuilder cannot write to this folder:\n\n"
                f"{path}\n\n{problem}\n\nPlease choose another location.",
            )
            return
        self.chosen_path = path
        self.accept()


def bootstrap_data_root():
    """Resolve the writable data root before any module captures paths.

    The same folder the Mac app uses, on every platform and from a source
    checkout too (#1266): ``ORTHO4XP_DATA_ROOT``, else the remembered
    choice (``~/.ortho4xp/data_root.txt``, which the Mac app also writes),
    else the first-launch chooser offering ``~/XPTerrainBuilderData``.
    Runs the chooser again if the remembered folder is missing (e.g. an
    unplugged external drive).  The choice is exported as
    ``ORTHO4XP_DATA_ROOT`` so build worker processes resolve it too.
    """
    import O4_File_Names as FNAMES

    root = FNAMES.remembered_data_root()
    if root is None:
        dialog = DataFolderDialog(
            FNAMES.read_data_root_pointer() or FNAMES.default_data_root())
        if dialog.exec() != QDialog.Accepted:
            return False
        FNAMES.write_data_root_pointer(dialog.chosen_path)
        root = dialog.chosen_path
    FNAMES.set_data_root(root)
    os.environ["ORTHO4XP_DATA_ROOT"] = FNAMES.current_data_root()
    return True


def main():
    app = XPTBApplication(sys.argv)
    # QApplication calls C setlocale(LC_ALL, ""), switching LC_NUMERIC to
    # the user's locale.  In-process tile builds then format numbers for
    # external tools with grouping/decimal characters their C parsers
    # misread (atoi("7,345") == 7).  Pin numeric formatting back to C.
    import locale

    locale.setlocale(locale.LC_NUMERIC, "C")
    # Python 3.14.0-3.14.4: the automatic GC walks the GUI thread's stack
    # while a PySide6 dealloc has dropped the GIL (#2059).  Before any
    # worker thread starts.
    import O4_Qt_GC_Guard

    O4_Qt_GC_Guard.install(app)
    app.setApplicationName("Ortho4XP")
    app.setOrganizationName("Ortho4XP")

    if not bootstrap_data_root():
        sys.exit(0)

    # Imported only after the data root is settled: these capture paths
    # (and O4_Config_Utils creates a default XPTerrainBuilder.cfg) at import time.
    import O4_File_Names as FNAMES

    # macOS takes the icon from the .app bundle; this covers the window /
    # taskbar icon on Windows and Linux (and source runs everywhere).
    #
    # The release jobs generate the XPTerrainBuilder icon into
    # Utils/icons/generated/ before the freeze (scripts/make_icon.py,
    # RELEASES-PLAN §E), and ./Utils is bundled, so the SAME PNG brands the
    # window, the Windows exe (via icon.ico) and the Linux AppImage's
    # hicolor entry.  A source tree without it falls back to the upstream
    # Ortho4XP icon rather than running with no icon at all.
    icons_dir = os.path.join(FNAMES.Utils_dir, "icons")
    for candidate in (
        os.path.join(icons_dir, "generated", "xpterrainbuilder.png"),
        os.path.join(icons_dir, "Ortho4XP.png"),
    ):
        if os.path.isfile(candidate):
            from PySide6.QtGui import QIcon

            app.setWindowIcon(QIcon(candidate))
            break

    sys.path.append(FNAMES.Provider_dir)

    import O4_Imagery_Utils as IMG

    if not os.path.isdir(FNAMES.Utils_dir):
        print(
            "Missing", FNAMES.Utils_dir,
            "directory, check your install. Exiting.",
        )
        sys.exit(1)
    for directory in (
        FNAMES.Preview_dir,
        FNAMES.OSM_dir,
        FNAMES.Mask_dir,
        FNAMES.Imagery_dir,
        FNAMES.Elevation_dir,
        FNAMES.Geotiff_dir,
        FNAMES.Patch_dir,
        FNAMES.Tile_dir,
        FNAMES.Tmp_dir,
    ):
        if not os.path.isdir(directory):
            try:
                os.makedirs(directory)
                print("Creating missing directory", directory)
            except OSError:
                print("Could not create required directory", directory)
                sys.exit(1)

    IMG.initialize_extents_dict()
    IMG.initialize_color_filters_dict()
    IMG.initialize_providers_dict()
    IMG.initialize_combined_providers_dict()
    # Let tile builds reuse imagery already fetched by the live map.
    IMG.shared_tile_cache_dir = os.path.join(FNAMES.Preview_dir, "livemap")

    import O4_Qt_GUI

    window = O4_Qt_GUI.MainWindow()
    window.show()
    # Patches opened on the app icon or given as launch arguments (#1979).
    import O4_Qt_Patch_Drop as QTDROP

    app.file_open = window.patch_drop.file_opened
    dropped = QTDROP.launch_paths(sys.argv)
    if dropped:
        from PySide6.QtCore import QTimer

        QTimer.singleShot(0, lambda: QTDROP.offer(window, dropped))
    # Background liveness check of every imagery source (#1345).
    window.start_imagery_status_check()
    # Imagery on demand (#1992): follow X-Plane when the switch is on.
    window.sync_imagery_follow()
    code = app.exec()
    print("Bon vol!")
    sys.exit(code)


if __name__ == "__main__":
    main()
