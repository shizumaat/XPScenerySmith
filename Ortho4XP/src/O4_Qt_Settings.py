"""Categorized settings window for the Ortho4XP Qt UI — the BLENDED view.

One sheet, no scope toggle (docs: Option C, 2026-07-16).  With a tile
active every tile-scope row shows its EFFECTIVE value: inherited rows
carry the global (or default) value quietly; customized rows carry the
orange dot, and hovering any modified row reveals a revert button.  A
pinned "This tile" sidebar section surfaces the settings most commonly
adjusted per tile plus everything customized on this one, and a
"Customized (n)" filter chip collapses the sheet to the overrides alone.

Changes apply IMMEDIATELY (Apple Human Interface Guidelines style):
tile-row edits write sparse overrides through
:func:`O4_Settings_Model.write_tile` (a value equal to the inherited one
REMOVES the override), app/global edits write the global config and
apply to the running app, and the single Done button just closes.  All
file/value semantics live in O4_Settings_Model (headless, tested); this
module is presentation and interaction only.
"""

import re
import weakref

import O4_Airport_Detail as AIRPORT_DETAIL
import O4_Cfg_Migrations as CFG_MIGRATIONS
import O4_File_Names as FNAMES
import O4_Qt_Airport_Detail as QTDETAIL
import O4_Qt_Library_Storage as QTLIBSTORE
import O4_Qt_Settings_General as GENERAL
import O4_Settings_Model as SM
import O4_Settings_Presets as PRESETS
import O4_Settings_Selection as SEL
from O4_Qt_Preset_Cards import PresetCards
from O4_Qt_Settings_Selection import SelectionEdits
from O4_Qt_Widgets import (
    ElidedRowLabel,
    SqueezableLineEdit,
    may_be_squeezed,
    never_widen,
    wrap_and_never_widen,
)
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

#: The Detail row's help (the Mac app's Settings picker says the same).
DETAIL_HELP = ("More detail means sharper imagery and much larger downloads: "
               "one step (one ZL) \u2248 4\u00d7 the data. Most sources top out "
               "below ZL21 \u2014 the map's zoom badge shows each source's "
               "ceiling.")
DOT_STYLE = "color: #C7861B; font-weight: bold;"
CONFLICT_STYLE = "color: #C7861B; font-size: 11px; font-weight: bold;"
INVALID_STYLE = "border: 1px solid #C03030;"
WARNING_STYLE = "color: #C7861B; font-size: 11px;"
PATH_SUFFIXES = ("_dir", "_src", "_path", "_src_alternate")
TILE_SIDEBAR_TITLE = "★ This tile"


def _is_path_setting(setting):
    return setting.name.endswith(PATH_SUFFIXES) or setting.name in (
        "xplane_dir",
        "output_dir",
        "custom_overlay_src",
        "custom_dem",
    )


def html_escape(text):
    """Escape &, <, > so provider-supplied text is safe as rich text."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


_URL_IN_TEXT = re.compile(r"(https?://[^\s<>]+)")


def _linkify_urls(escaped_text):
    """Turn bare http(s) URLs in already-escaped text into <a> links."""
    return _URL_IN_TEXT.sub(
        lambda match: '<a href="%s">%s</a>'
        % (match.group(1), match.group(1)),
        escaped_text,
    )


class _SettingRow(QWidget):
    """One label + control + description row with a modified indicator,
    a hover revert button, and immediate-apply commit signalling."""

    committed = Signal(object)               # row (value already validated)
    shown = Signal()                         # the shown value was refreshed
    reset_requested = Signal(object, str)    # setting, "inherit"|"default"|"copy"

    def __init__(self, setting, parent=None):
        super().__init__(parent)
        self.setting = setting
        self._baseline = setting.default
        self._mixed = False
        self._any_override = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(1)

        top = QHBoxLayout()
        self.dot = QLabel("●")
        self.dot.setStyleSheet(DOT_STYLE)
        self.dot.setVisible(False)
        self.dot.setToolTip("Differs from the inherited value")
        top.addWidget(self.dot)
        # The row NAME is the biggest per-row floor (184 px on macOS,
        # ~276 px on the Windows runner for "X-Plane Custom Scenery
        # folder"), and a settings sheet is 100+ such rows.  Eliding it
        # costs nothing wherever the window has room and removes the
        # font-scaled floor where it has not; the tooltip set just below
        # outranks ElidedRowLabel's full-text fallback.
        self.name_label = ElidedRowLabel(setting.label)
        self.name_label.setToolTip(setting.hint or setting.name)
        top.addWidget(self.name_label)
        self.scope_tag = QLabel("app-wide")
        self.scope_tag.setStyleSheet("color: gray; font-size: 10px;")
        self.scope_tag.setVisible(False)
        never_widen(self.scope_tag)
        top.addWidget(self.scope_tag)
        top.addStretch(1)
        # The selected tiles disagree on this setting (#1549).
        self.conflict_tag = QLabel(SEL.CONFLICT_TEXT)
        self.conflict_tag.setStyleSheet(CONFLICT_STYLE)
        self.conflict_tag.setToolTip(
            "The selected tiles use different values. A change applies "
            "to all of them, after you confirm.")
        self.conflict_tag.setVisible(False)
        never_widen(self.conflict_tag)
        top.addWidget(self.conflict_tag)

        # base_elevation_source's choices are files (Providers/Elevation/
        # *.elv), not registry values — enumerate them into a combo.
        dynamic_values = (
            SM.elevation_source_options()
            if setting.name == "base_elevation_source"
            else None
        )
        if setting.vtype is bool:
            self.control = QCheckBox()
            self.control.toggled.connect(self._commit)
        elif setting.values or dynamic_values:
            # Menu shows the human-readable title; the raw config value
            # rides along as item data so storage never sees the label.
            self.control = QComboBox()
            for raw in setting.values or dynamic_values:
                label = (
                    "Auto — best available source"
                    if dynamic_values and raw == "auto"
                    else setting.label_for(raw)
                )
                self.control.addItem(label, raw)
            # A combo demands its WIDEST item as its minimum ("Auto —
            # synthesize when Global Scenery is missing" is 324 px on
            # macOS, ~486 px on Windows).  It still opens at that width
            # wherever the row has room.
            may_be_squeezed(self.control, chars=8)
            self.control.currentIndexChanged.connect(self._commit)
        else:
            # PREFERS the same width the fixed one had (identical form
            # on screen), but may give way before the window does.
            self.control = SqueezableLineEdit(
                280 if _is_path_setting(setting) else 110
            )
            # Free-text commits when editing FINISHES (Enter / focus out),
            # so half-typed numbers are never written; the dot still
            # tracks live keystrokes.
            self.control.editingFinished.connect(self._commit)
            self.control.textEdited.connect(lambda *_: self.refresh_dot())
        top.addWidget(self.control)
        if isinstance(self.control, QLineEdit) and _is_path_setting(setting):
            browse = QPushButton("…")
            browse.setFixedWidth(28)
            browse.clicked.connect(self._browse)
            top.addWidget(browse)
        # Per-setting revert, ALWAYS VISIBLE on the right for
        # discoverability (the undo for an immediately-applied change
        # lives where the change was made); enabled only when there is
        # something to revert.
        self.revert_button = QToolButton()
        self.revert_button.setText("↺")
        self.revert_button.setAutoRaise(True)
        self.revert_button.setFixedSize(20, 20)
        self.revert_button.setEnabled(False)
        self.revert_button.setToolTip("Revert to the inherited value")
        self.revert_button.clicked.connect(
            lambda: self.reset_requested.emit(self.setting, "inherit")
        )
        top.addWidget(self.revert_button)
        lay.addLayout(top)

        # The grey lines under the name (issue #823): the one-line summary
        # and the recommended value — or, in Expert, the cfg name — then,
        # for an Expert row only, the registry's full hint.  Outside Expert
        # the full hint is the tooltip.
        for text in (setting.secondary_text(),
                     setting.hint if setting.advanced else ""):
            if not text:
                continue
            desc = QLabel(text)
            desc.setToolTip(setting.hint)
            # Word wrap alone still floors the row at the longest
            # unbreakable run (a URL, a path): 156 px on macOS here.
            wrap_and_never_widen(desc)
            desc.setStyleSheet("color: gray; font-size: 11px;")
            desc.setContentsMargins(16, 0, 0, 0)
            lay.addWidget(desc)
        # The engine's words for a costly value (Setting.warning_for; the
        # Mac row shows the same field), shown while that value is chosen.
        self.warning_label = QLabel("")
        wrap_and_never_widen(self.warning_label)
        self.warning_label.setStyleSheet(WARNING_STYLE)
        self.warning_label.setContentsMargins(16, 0, 0, 0)
        self.warning_label.setVisible(False)
        lay.addWidget(self.warning_label)

        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._search_blob = (
            "%s %s %s %s %s" % (
                setting.label,
                setting.name,
                setting.summary,
                setting.hint,
                " ".join(title for _, title in setting.value_labels),
            )
        ).lower()

    # -- value plumbing -------------------------------------------------
    def value(self):
        if isinstance(self.control, QCheckBox):
            return "True" if self.control.isChecked() else "False"
        if isinstance(self.control, QComboBox):
            return self.control.currentData()
        return self.control.text().strip()

    def set_value(self, text):
        self._mixed = False
        self.conflict_tag.setVisible(False)
        self.control.blockSignals(True)
        if isinstance(self.control, QCheckBox):
            self.control.setTristate(False)
            self.control.setChecked(str(text).strip() in ("True", "true", "1"))
        elif isinstance(self.control, QComboBox):
            index = self.control.findData(str(text))
            if index < 0:
                # A stored value that is not one of the combo's own: a
                # LEGACY scalar of a setting that used to be a bool and is
                # now a three-valued enum (``airport_elevation_insets``
                # since 2026-09-18, ``auto_patch`` before it).  SM.coerce
                # carries the one legacy map (RULINGS 2026-09-18e), so the
                # menu selects the mode the config really means instead of
                # silently sitting on item 0 ("Off").
                try:
                    (ok, normalized, _) = SM.coerce(self.setting.name, str(text))
                except KeyError:
                    ok = False
                if ok:
                    index = self.control.findData(normalized)
            if index >= 0:
                self.control.setCurrentIndex(index)
        else:
            self.control.setPlaceholderText("")
            self.control.setText(str(text))
        self.control.blockSignals(False)
        self.mark_valid()
        self.refresh_dot()

    def set_mixed(self, any_override):
        """Display the multi-tile MIXED state: the selected tiles disagree.

        The control goes value-less (blank text / dash menu / partial
        checkmark); the first user edit replaces the mixed state with one
        value for every selected tile.  ``any_override`` drives the dot:
        at least one selected tile overrides the global value.
        """
        self._mixed = True
        self._any_override = bool(any_override)
        self.conflict_tag.setVisible(True)
        self.control.blockSignals(True)
        if isinstance(self.control, QCheckBox):
            self.control.setTristate(True)
            self.control.setCheckState(Qt.PartiallyChecked)
        elif isinstance(self.control, QComboBox):
            self.control.setPlaceholderText(SEL.CONFLICT_TEXT)
            self.control.setCurrentIndex(-1)
        else:
            self.control.setText("")
            self.control.setPlaceholderText(SEL.CONFLICT_TEXT)
        self.control.blockSignals(False)
        self.mark_valid()
        self.refresh_dot()

    def is_mixed(self):
        return self._mixed

    def set_baseline(self, text, tooltip):
        self._baseline = str(text)
        self.dot.setToolTip(tooltip)
        self.refresh_dot()

    def baseline(self):
        return self._baseline

    def is_modified(self):
        if self._mixed:
            return self._any_override
        return self.value() != self._baseline

    @staticmethod
    def elevation_level():
        """The elevation level the window shows (it installs its own)."""
        return "coastline"

    def refresh_dot(self):
        modified = self.is_modified()
        self.dot.setVisible(modified)
        self.revert_button.setEnabled(modified)
        warning = "" if self._mixed else (
            self.setting.unused_note(str(self.value()), self.elevation_level())
            or self.setting.warning_for(str(self.value())))
        self.warning_label.setText(warning)
        self.warning_label.setVisible(bool(warning))
        self.shown.emit()

    def mark_invalid(self, message):
        self.control.setStyleSheet(INVALID_STYLE)
        self.control.setToolTip(message)

    def mark_valid(self):
        self.control.setStyleSheet("")
        self.control.setToolTip("")

    def matches(self, query):
        return query in self._search_blob

    def _commit(self, *_):
        if (self._mixed and isinstance(self.control, QLineEdit)
                and not self.control.isModified()):
            # Focus merely passed through a mixed field: nothing typed,
            # nothing to apply — the mixed state stands.
            return
        if self._mixed:
            # The user picked one value for every selected tile: the
            # mixed display resolves (a tristate checkbox goes two-state
            # again so it can never be cycled back to partial).
            self._mixed = False
            self.conflict_tag.setVisible(False)
            if isinstance(self.control, QCheckBox):
                self.control.setTristate(False)
        self.refresh_dot()
        self.committed.emit(self)

    # -- menus / browse -------------------------------------------------
    def _context_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(
            "Reset to default (%s)" % (self.setting.default or "empty"),
            lambda: self.reset_requested.emit(self.setting, "default"),
        )
        if self.setting.scope == "tile":
            menu.addAction(
                "Revert to global (%s)" % self._baseline,
                lambda: self.reset_requested.emit(self.setting, "inherit"),
            )
            menu.addAction(
                "Set as global default",
                lambda: self.reset_requested.emit(self.setting, "copy"),
            )
        menu.exec(self.mapToGlobal(pos))

    def _browse(self):
        if self.setting.name == "custom_dem":
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Choose DEM file",
                "",
                "DEM files (*.tif *.hgt *.raw *.img);;All files (*)",
            )
            if path:
                current = self.control.text().strip()
                self.control.setText(
                    current + ";" + path if current else path
                )
                self._commit()
        else:
            path = QFileDialog.getExistingDirectory(self, "Choose folder")
            if path:
                self.control.setText(path)
                self._commit()


class _SignInDialog(QDialog):
    """Credentials prompt for one provider account session.

    Adapts to the definition's credential kind: username + password for
    cookie sessions and HTTP Basic providers, a single key field for
    API-key providers.  The sign-in itself (network) runs on a worker
    thread; the result is marshalled back through a signal (never touch
    widgets from the thread, never QTimer.singleShot from a Python
    thread).
    """

    _sign_in_finished = Signal(object)  # None on success, else LoginError

    def __init__(self, definition, parent=None):
        super().__init__(parent)
        import O4_Authenticated_Sessions as SESSIONS

        self._sessions = SESSIONS
        self.definition = definition
        self._api_key_kind = (
            SESSIONS.credential_kind(definition)
            == SESSIONS.CREDENTIAL_KIND_API_KEY
        )
        reference_url = str(
            definition.get("login_url")
            or definition.get("registration_url")
            or ""
        )
        service_host = (
            reference_url.split("/")[2] if "://" in reference_url else ""
        )
        self.setWindowTitle(
            "Sign in — %s" % (definition.get("attribution") or service_host)
        )
        layout = QVBoxLayout(self)
        if self._api_key_kind:
            introduction = QLabel(
                "This provider requires a (free) account at %s and an "
                "API key generated there.  Paste the key below; it is "
                "stored in the system keychain." % service_host
            )
        else:
            introduction = QLabel(
                "This provider requires a (free) account at %s.  Your "
                "password is sent only to that service." % service_host
            )
        introduction.setWordWrap(True)
        layout.addWidget(introduction)

        registration_url = definition.get("registration_url")
        if registration_url:
            registration_link = QLabel(
                '<a href="%s">No account yet?  Create one here.</a>'
                % registration_url
            )
            registration_link.setTextFormat(Qt.RichText)
            registration_link.setOpenExternalLinks(True)
            layout.addWidget(registration_link)

        steps = SESSIONS.setup_steps(definition)
        if steps:
            # Some accounts need work before credentials will work at all
            # (Sweden: order the free product; Denmark: copy a token).
            # Show the checklist right here so the user does it first.
            # Any http(s) URL in a step becomes a clickable link.
            items = "".join(
                "<li>%s</li>" % _linkify_urls(html_escape(step))
                for step in steps
            )
            steps_label = QLabel(
                "<b>Setup</b><ol style='margin-left:-20px;'>%s</ol>" % items
            )
            steps_label.setTextFormat(Qt.RichText)
            steps_label.setWordWrap(True)
            steps_label.setOpenExternalLinks(True)
            layout.addWidget(steps_label)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Username or email address")
        layout.addWidget(self.username_edit)
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText(
            "API key" if self._api_key_kind else "Password"
        )
        self.password_edit.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.password_edit)
        if self._api_key_kind:
            # One secret string IS the whole credential.
            self.username_edit.setVisible(False)

        self.remember_check = QCheckBox(
            "Remember on this device (stored in the system keychain)"
        )
        if SESSIONS.credential_store_available():
            self.remember_check.setChecked(True)
        else:
            self.remember_check.setChecked(False)
            self.remember_check.setEnabled(False)
            self.remember_check.setToolTip(
                "No system keychain is available on this machine; the "
                "session lasts until it expires, then sign in again."
            )
        if self._api_key_kind:
            # An API key only works stored: it is read back at build
            # time, unlike a session which persists as cookies.
            self.remember_check.setChecked(True)
            self.remember_check.setVisible(False)
        layout.addWidget(self.remember_check)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #C03030;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(cancel_button)
        self.sign_in_button = QPushButton("Sign in")
        self.sign_in_button.setDefault(True)
        self.sign_in_button.clicked.connect(self._start_sign_in)
        buttons.addWidget(self.sign_in_button)
        layout.addLayout(buttons)

        self._sign_in_finished.connect(self._finish_sign_in)

    def _start_sign_in(self):
        import threading

        username = self.username_edit.text().strip()
        password = self.password_edit.text()
        if self._api_key_kind:
            if not password.strip():
                self.error_label.setText("Paste an API key.")
                self.error_label.setVisible(True)
                return
        elif not username or not password:
            self.error_label.setText("Enter both a username and a password.")
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self.sign_in_button.setEnabled(False)
        self.sign_in_button.setText("Signing in…")
        for widget in (self.username_edit, self.password_edit,
                       self.remember_check):
            widget.setEnabled(False)
        remember = self.remember_check.isChecked()
        api_key_kind = self._api_key_kind

        def _worker():
            try:
                if api_key_kind:
                    self._sessions.sign_in_api_key(
                        self.definition, password, remember=remember
                    )
                else:
                    self._sessions.sign_in(
                        self.definition, username, password,
                        remember=remember,
                    )
            except self._sessions.LoginError as error:
                self._sign_in_finished.emit(error)
                return
            except Exception as error:  # network hiccups, anything odd
                self._sign_in_finished.emit(
                    self._sessions.LoginError(str(error))
                )
                return
            self._sign_in_finished.emit(None)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_sign_in(self, error):
        if error is None:
            self.accept()
            return
        self.error_label.setText(str(error))
        self.error_label.setVisible(True)
        self.sign_in_button.setEnabled(True)
        self.sign_in_button.setText("Sign in")
        for widget in (self.username_edit, self.password_edit,
                       self.remember_check):
            widget.setEnabled(True)
        self.password_edit.setFocus()


class _ElidedLabel(QLabel):
    """One-line label that elides its text and keeps the full string.

    QLabel has no eliding mode of its own, so the widget re-elides on
    every resize and carries the untruncated text as its tooltip.  Its
    horizontal size policy is Ignored: it accepts whatever width the row
    has left over instead of demanding room for the longest state, which
    is what lets a fixed control beside it stay pinned.
    """

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.set_full_text(text)

    def full_text(self):
        """The complete, un-elided text (what the tooltip shows)."""
        return self._full_text

    def set_full_text(self, text):
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._apply_elide()

    def setText(self, text):  # noqa: N802 (Qt naming)
        """Any caller setting text sets the FULL text (never a stale one)."""
        self.set_full_text(text)

    def resizeEvent(self, event):  # noqa: N802 (Qt naming)
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self):
        width = self.width()
        if width <= 0:  # not laid out yet: nothing to elide against
            QLabel.setText(self, self._full_text)
            return
        QLabel.setText(
            self,
            self.fontMetrics().elidedText(
                self._full_text, Qt.ElideRight, width
            ),
        )


# The one context-aware action a provider row offers.  Dialog-opening
# actions carry the ellipsis; the direct sign-out does not.
ACTION_SIGN_IN = "sign_in"
ACTION_SIGN_OUT = "sign_out"
ACTION_ADD_API_KEY = "add_api_key"
ACTION_EDIT_API_KEY = "edit_api_key"

ACTION_LABELS = {
    ACTION_SIGN_IN: "Sign in…",
    ACTION_SIGN_OUT: "Sign out",
    ACTION_ADD_API_KEY: "Add API Key…",
    ACTION_EDIT_API_KEY: "Edit…",
}

STATUS_OK_STYLE = "color: #2E7D32;"
STATUS_MUTED_STYLE = "color: gray;"


def provider_row_action(api_key_kind, is_stored):
    """The action a provider row offers, from its kind and local state.

    ``api_key_kind`` providers store a key (add it, or edit/replace it);
    session and http_basic providers hold a session (sign in, or sign
    out).  ``is_stored`` is LOCAL state only — a stored key, saved
    credentials or a saved cookie jar.
    """
    if api_key_kind:
        return ACTION_EDIT_API_KEY if is_stored else ACTION_ADD_API_KEY
    return ACTION_SIGN_OUT if is_stored else ACTION_SIGN_IN


class _ProviderSignInSection(QWidget):
    """Account sign-ins for providers that require one (app-level).

    Lives in General, after Build Engine (#1267).  Status is derived from
    LOCAL state only (saved session cookies / stored account) — building
    the settings window never touches the network; the build pipeline
    verifies and re-logs sessions on its own (O4_Authenticated_Sessions.
    ensure_session).

    Each row carries ONE context-aware button (owner ruling 2026-08-12):
    what it says is what it does — Sign in…/Sign out for session and
    http_basic providers, Add API Key…/Edit… for api_key ones.  The
    button is pinned to the row's right edge and the status text takes
    whatever space is left.
    """

    _sign_out_finished = Signal(str)  # session_name

    def __init__(self, parent=None):
        super().__init__(parent)
        import O4_Authenticated_Sessions as SESSIONS

        self._sessions = SESSIONS
        self._actions = {}  # session_name -> ACTION_* the button performs
        self._busy = set()  # session_names with an action in flight
        self._sign_out_finished.connect(self._finish_sign_out)
        self._search_haystack = "sign in account provider "
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QLabel("<b>Provider Accounts</b>")
        header.setTextFormat(Qt.RichText)
        header.setContentsMargins(0, 14, 0, 2)
        layout.addWidget(header)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: palette(mid);")
        layout.addWidget(line)
        note = QLabel(
            "These data sources need a signed-in account.  Sessions are "
            "kept alive automatically once you sign in."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(note)
        self._rows = {}  # session_name -> (definition, status, action btn)
        for definition in self._session_definitions():
            self._add_row(layout, definition)
        self._refresh_statuses()

    @staticmethod
    def _all_account_definitions():
        """Every enabled definition that declares an account session
        (elevation and imagery providers, the engine's own list)."""
        import O4_Provider_Accounts as ACCOUNTS

        return ACCOUNTS.account_definitions()

    @classmethod
    def _session_definitions(cls):
        """One representative definition per account session."""
        by_session = {}
        for definition in cls._all_account_definitions():
            by_session.setdefault(definition["session_name"], definition)
        return list(by_session.values())

    @classmethod
    def _definitions_sharing_session(cls, session_name):
        """All enabled definitions using one account session."""
        return [
            definition
            for definition in cls._all_account_definitions()
            if definition["session_name"] == session_name
        ]

    def _add_row(self, layout, definition):
        session_name = definition["session_name"]
        row = QHBoxLayout()
        codes = ", ".join(
            sorted(
                other.get("code", "")
                for other in self._definitions_sharing_session(session_name)
            )
        )
        title = QLabel(
            "%s  <span style='color: gray;'>(%s)</span>"
            % (definition.get("attribution") or session_name, codes)
        )
        title.setTextFormat(Qt.RichText)
        # Long attributions wrap rather than forcing the row (and with
        # it the whole settings window) wider than the viewport.  NOT
        # never_widen: this row's law (test_qt_provider_accounts) is
        # that the title keeps its ideal width and the STATUS absorbs
        # the slack, and Ignored policy would collapse it to zero.
        title.setWordWrap(True)
        if definition.get("registration_url"):
            title.setToolTip(
                "Create an account: %s" % definition["registration_url"]
            )
        row.addWidget(title)
        # The status is the row's ONLY elastic element and the button
        # keeps its ideal width, so every row's button shares the same
        # trailing edge whatever the status says (Qt twin of the SwiftUI
        # fixedSize()/layoutPriority idiom).
        status = _ElidedLabel("")
        status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(status, 1)
        action_button = QPushButton("")
        action_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        action_button.clicked.connect(
            lambda _=False, n=session_name: self._activate(n)
        )
        row.addWidget(action_button, 0, Qt.AlignRight)
        container = QWidget()
        container.setLayout(row)
        layout.addWidget(container)
        self._rows[session_name] = (definition, status, action_button)
        self._search_haystack += " ".join(
            str(definition.get(key, ""))
            for key in ("code", "attribution", "session_name")
        ).lower()

    def matches(self, query):
        return query in self._search_haystack

    def _refresh_statuses(self):
        import os

        for session_name, (definition, status, action_button) in (
            self._rows.items()
        ):
            api_key_kind = (
                self._sessions.credential_kind(definition)
                == self._sessions.CREDENTIAL_KIND_API_KEY
            )
            if api_key_kind:
                is_stored = bool(self._sessions.load_api_key(session_name))
                text = "API key stored" if is_stored else "No API key"
            else:
                credentials = self._sessions.load_credentials(session_name)
                has_cookies = os.path.isfile(
                    self._sessions.cookie_file_path(session_name)
                )
                is_stored = credentials is not None or has_cookies
                if credentials is not None:
                    text = "Signed in as %s" % credentials[0]
                elif has_cookies:
                    text = "Session saved"
                else:
                    text = "Not signed in"
            status.setStyleSheet(
                STATUS_OK_STYLE if is_stored else STATUS_MUTED_STYLE
            )
            status.set_full_text(text)
            if session_name in self._busy:
                # In flight: the label stays whatever it said when the
                # user pressed it, just disabled.
                action_button.setEnabled(False)
                continue
            action = provider_row_action(api_key_kind, is_stored)
            self._actions[session_name] = action
            action_button.setText(ACTION_LABELS[action])
            action_button.setEnabled(True)

    def _activate(self, session_name):
        """Run the row's one context-aware action."""
        definition = self._rows[session_name][0]
        if self._actions.get(session_name) == ACTION_SIGN_OUT:
            self._start_sign_out(session_name)
        else:  # sign in, add or replace an API key — all one dialog
            self._sign_in(definition)

    def _sign_in(self, definition):
        dialog = _SignInDialog(definition, self)
        if dialog.exec():
            self._refresh_statuses()

    def _start_sign_out(self, session_name):
        """Forget the session off the UI thread (keychain deletes can
        block), then re-derive the row from local state."""
        import threading

        self._busy.add(session_name)
        self._refresh_statuses()

        def _worker():
            try:
                self._sessions.sign_out(session_name)
            except Exception:
                # Best effort, like sign_out's own OSError swallow: a
                # failed delete simply leaves the row signed in, which
                # is the honest status.
                pass
            self._sign_out_finished.emit(session_name)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_sign_out(self, session_name):
        self._busy.discard(session_name)
        self._refresh_statuses()


class SettingsWindow(SelectionEdits, QDialog):
    """The blended settings sheet (Option C), multi-tile aware.

    ``tiles`` is the map selection (#1549, RULINGS 2026-10-28i/j): zero
    tiles edits the defaults for new tiles; one tile shows its own
    settings; several tiles edit them TOGETHER — settings the tiles
    disagree on show "Conflicting values", and while they disagree any
    change asks before it applies to every selected tile.  The detail
    level and the preset cards follow the selection too
    (``tile_zooms``: each tile's recorded zoom; ``selection_zl``: one
    already chosen for this selection).
    """

    #: Hard ceiling on the window's own minimum width, whatever the
    #: platform font makes of the content: a 1280 px laptop (and a
    #: Windows display at 125 % scaling) must be able to hold the sheet.
    MAX_MINIMUM_WIDTH = 720

    #: Ceiling on the window's PREFERRED size, so it opens inside a
    #: 1280 x 720 laptop with room for the chrome and the menu bar
    #: whatever the platform font (the Windows runner's is ~1.5x the
    #: Mac's).  The rows scroll, so a smaller default loses nothing.
    MAX_DEFAULT_SIZE = (1200, 640)

    def __init__(self, prefs, tiles, custom_build_dir, parent=None,
                 tile_zooms=None, selection_zl=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(880, 620)
        self.prefs = dict(prefs)
        # Whether the user chose a detail level here (Detail or a preset
        # card): the main window then makes it the default (#1539).
        self.zoom_chosen = False
        if tiles and isinstance(tiles, tuple) and isinstance(tiles[0], int):
            tiles = [tiles]  # a bare (lat, lon) is one tile
        self.tiles = sorted(tiles or [])
        self.custom_build_dir = custom_build_dir
        self.tile_written = False
        self._init_selection(tile_zooms, selection_zl)

        # Global-effective values (registry default overlaid by the global
        # config file), plus preference values from the caller.
        # The global cfg's one-time migrations first (O4_Cfg_Migrations;
        # the Mac app re-reads on the engine's hello), so the cards and
        # Detail never show pre-migration values.
        CFG_MIGRATIONS.migrate_global()
        self._global_file_vals = SM.read_global_raw()
        self._global_vals = {}
        for setting in SM.settings():
            if setting.scope == "pref":
                self._global_vals[setting.name] = str(
                    self.prefs.get(setting.name, "") or ""
                )
            else:
                self._global_vals[setting.name] = SM.global_effective_value(
                    setting.name, self._global_file_vals
                )
        # Sparse overrides per selected tile (blended at display time).
        self._overrides_by_tile = {}
        for tile in self.tiles:
            blended = SM.effective_tile_settings(
                tile[0], tile[1], custom_build_dir
            )
            self._overrides_by_tile[tile] = {
                name: value
                for name, (value, origin) in blended.items()
                if origin == "tile"
            }

        self._width_clamped = False
        self._build_ui()
        self._load_values()

    def showEvent(self, event):
        super().showEvent(event)
        self._clamp_width_to_content()

    def sizeHint(self):
        hint = super().sizeHint()
        width, height = self.MAX_DEFAULT_SIZE
        return hint.boundedTo(QSize(width, height))

    def _clamp_width_to_content(self):
        """Keep every description wrapped inside the window width.

        The scroll area re-wraps description labels only down to the
        content widget's minimum width; narrower than that it scrolls
        horizontally — which macOS draws as an invisible overlay
        scrollbar, so long descriptions simply look clipped at the
        right edge.  The dialog's own minimum does not cover this
        because QScrollArea never propagates its content's minimum.
        Clamp the dialog minimum so the viewport always fits the
        widest row of ANY category (hidden categories count: switching
        category must not start clipping).  Needs the window shown
        once, to measure the chrome between window and viewport.

        The clamp is CAPPED at :data:`MAX_MINIMUM_WIDTH` (2026-09-17).
        Uncapped it was the Windows 1228 px floor: it copied the widest
        row's font-scaled minimum straight onto the window, so a laptop
        screen could not hold the dialog at all.  Rows now elide and
        squeeze, so the computed number is small everywhere; the cap is
        the guarantee that a future row can never take the window off
        the screen again — past it the scroll area scrolls, which is
        recoverable, where a too-large window minimum is not.
        """
        if self._width_clamped:
            return
        self._width_clamped = True
        widest_row = 0
        for index in range(self.content_layout.count()):
            widget = self.content_layout.itemAt(index).widget()
            if widget is None:
                continue
            width = widget.minimumSizeHint().width()
            scope_tag = getattr(widget, "scope_tag", None)
            if (
                scope_tag is not None
                and scope_tag.isVisibleTo(widget)
                and not scope_tag.isVisible()
            ):
                # A hidden row measures without its pending "app-wide"
                # tag; count the tag so switching to that row's
                # category never starts clipping.
                width += scope_tag.sizeHint().width() + 8
            widest_row = max(widest_row, width)
        margins = self.content_layout.contentsMargins()
        chrome = self.width() - self.scroll.viewport().width()
        scrollbar_allowance = (
            self.scroll.verticalScrollBar().sizeHint().width()
        )
        self.setMinimumWidth(min(
            widest_row + margins.left() + margins.right()
            + chrome + scrollbar_allowance,
            self.MAX_MINIMUM_WIDTH,
        ))

    @property
    def blended(self):
        return bool(self.tiles)

    def _override_union(self):
        """Names overridden on AT LEAST one selected tile."""
        union = set()
        for overrides in self._overrides_by_tile.values():
            union.update(overrides)
        return union

    def _tiles_label(self):
        if len(self.tiles) == 1:
            return FNAMES.short_latlon(*self.tiles[0])
        return "%d tiles" % len(self.tiles)

    # ------------------------------------------------------------------
    def _build_ui(self):
        root = QVBoxLayout(self)

        # Top bar: search + editing context + customized filter
        top = QHBoxLayout()
        self.search_edit = SqueezableLineEdit(240)
        self.search_edit.setPlaceholderText("Search settings…")
        self.search_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.search_edit)
        top.addStretch(1)
        self.context_label = ElidedRowLabel()
        self.context_label.setStyleSheet("color: gray;")
        top.addWidget(self.context_label)
        self.customized_chip = QPushButton()
        never_widen(self.customized_chip)
        self.customized_chip.setCheckable(True)
        self.customized_chip.setVisible(self.blended)
        self.customized_chip.toggled.connect(self._apply_filter)
        top.addWidget(self.customized_chip)
        root.addLayout(top)

        # The preset cards (#822): one click sets a fixed set of keys.
        self.preset_cards = PresetCards()
        self.preset_cards.chosen.connect(self._apply_preset)
        if self.blended:
            self.preset_cards.set_note(SEL.TILES_NOTE)
        root.addWidget(self.preset_cards)

        # The airport Detail choice (#1985), under the cards as on the
        # Mac; the build zoom it used to share this place with is in
        # Imagery.
        self.airport_detail_row = QTDETAIL.AirportDetailRow()
        self.airport_detail_row.chosen.connect(self._apply_airport_detail)
        root.addWidget(self.airport_detail_row)

        # Sidebar + content
        middle = QHBoxLayout()
        side = QVBoxLayout()
        self.category_list = QListWidget()
        self.category_list.setFixedWidth(190)
        self._sidebar_offset = 0
        if self.blended:
            self.category_list.addItem(
                "★ These tiles (%d)" % len(self.tiles)
                if len(self.tiles) > 1
                else "%s  %s" % (TILE_SIDEBAR_TITLE,
                                 FNAMES.short_latlon(*self.tiles[0]))
            )
            self._sidebar_offset = 1
        for _, title in SM.CATEGORIES:
            self.category_list.addItem(title)
        self.category_list.currentRowChanged.connect(self._category_changed)
        side.addWidget(self.category_list, 1)
        self.advanced_check = QCheckBox("Show expert settings")
        self.advanced_check.toggled.connect(self._apply_filter)
        side.addWidget(self.advanced_check)
        middle.addLayout(side)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setSpacing(2)

        # The pinned This-tile view has its own header line.
        self.tile_header = QLabel()
        self.tile_header.setTextFormat(Qt.RichText)
        wrap_and_never_widen(self.tile_header)
        self.tile_header.setContentsMargins(0, 14, 0, 2)
        self.tile_header.setVisible(False)
        self.content_layout.addWidget(self.tile_header)

        self.rows = {}          # name -> _SettingRow
        self._headers = {}      # category key -> QLabel
        self._lines = {}        # category key -> QFrame separator
        self._advanced_notes = {}
        self._expert_headers = {}   # category key -> "Expert" sub-header
        self._provider_signin_section = None
        self._app_sections = []
        self.storage_section = None
        for key, title in SM.CATEGORIES:
            header = QLabel("<b>%s</b>" % title)
            header.setTextFormat(Qt.RichText)
            header.setContentsMargins(0, 14, 0, 2)
            self.content_layout.addWidget(header)
            self._headers[key] = header
            line = QFrame()
            line.setFrameShape(QFrame.HLine)
            line.setStyleSheet("color: palette(mid);")
            self.content_layout.addWidget(line)
            self._lines[key] = line
            if key == "general":
                self._add_app_sections()
            elif key == "imagery":
                # The build zoom (#1242), moved here from General (#1985).
                self.imagery_zoom_row = QTDETAIL.ImageryZoomRow(DETAIL_HELP)
                self.detail_combo = self.imagery_zoom_row.combo
                self.detail_combo.currentIndexChanged.connect(
                    self._detail_changed)
                self.content_layout.addWidget(self.imagery_zoom_row)
            elif key == "storage":
                # The data folder, the disk budget, Convert existing
                # tiles and the Caches line (RULINGS 2026-11-11k (2);
                # Library mode's 10j-11k), above the cleanup settings, as
                # on the Mac.  A weak method: a bound one is a
                # window<->section cycle, and a QDialog the cyclic GC
                # frees later can crash Qt.
                import O4_Config_Utils as CFG

                busy = weakref.WeakMethod(self._engine_busy)
                self.storage_section = QTLIBSTORE.StorageRows(
                    CFG.custom_scenery_dir,
                    busy=lambda ref=busy: bool(ref() and ref()()))
                self.content_layout.addWidget(self.storage_section)
            hidden_count = 0
            for setting in SM.settings_for(key):
                if setting.advanced and not hidden_count:
                    # The Expert section: the category's last rows
                    # (O4_Settings_Model._LAYOUT), shown on demand.
                    expert = QLabel("<i>%s</i>" % SM.EXPERT_TITLE)
                    expert.setTextFormat(Qt.RichText)
                    expert.setContentsMargins(0, 10, 0, 2)
                    self.content_layout.addWidget(expert)
                    self._expert_headers[key] = expert
                row = _SettingRow(setting)
                row.committed.connect(self._row_committed)
                row.reset_requested.connect(self._row_reset)
                row.elevation_level = self._elevation_level
                if setting.name in SM.COASTLINE_BAND_ONLY:
                    self.rows["elevation_level"].shown.connect(row.refresh_dot)
                self.content_layout.addWidget(row)
                self.rows[setting.name] = row
                if setting.advanced:
                    hidden_count += 1
            if hidden_count:
                note = QLabel(
                    "<i>%d expert setting%s hidden — tick "
                    "“Show expert settings”.</i>"
                    % (hidden_count, "s" if hidden_count > 1 else "")
                )
                wrap_and_never_widen(note)
                note.setStyleSheet("color: gray; font-size: 11px;")
                note.setContentsMargins(8, 0, 0, 4)
                self.content_layout.addWidget(note)
                self._advanced_notes[key] = note
        self.content_layout.addStretch(1)
        self.scroll.setWidget(content)
        middle.addWidget(self.scroll, 1)
        root.addLayout(middle, 1)

        # Footer: modified-value key, reset actions, Done.
        footer = QHBoxLayout()
        self.legend = QLabel("")
        self.legend.setTextFormat(Qt.RichText)
        # The footer, not a row, was the DIALOG-level floor: the legend
        # (252 px on macOS, ~378 px on Windows) plus three buttons came
        # to 702 px here and ~990 px there.  The legend re-wraps; the
        # buttons keep their ideal width and their text.
        wrap_and_never_widen(self.legend)
        self.legend.setStyleSheet("color: gray; font-size: 11px;")
        # The legend itself absorbs the footer's slack (no separate
        # stretch beside it): sharing the slack with a spacer halved
        # the width it wraps into and put the one-line legend on two
        # lines at the window's default size.
        footer.addWidget(self.legend, 1)
        self.reset_category_btn = QPushButton()
        self.reset_category_btn.clicked.connect(self._reset_category)
        footer.addWidget(self.reset_category_btn)
        self.reset_all_btn = QPushButton()
        self.reset_all_btn.clicked.connect(self._reset_all)
        footer.addWidget(self.reset_all_btn)
        footer.addSpacing(16)
        self.done_btn = QPushButton("Done")
        self.done_btn.setDefault(True)
        self.done_btn.clicked.connect(self.accept)
        footer.addWidget(self.done_btn)
        if self.storage_section is not None:
            # Convert existing tiles holds Done while it runs (owner
            # 2026-11-11T15:32Z); its Cancel ends it.
            self.storage_section.convert_box.running_changed.connect(
                self._convert_running)
        root.addLayout(footer)

        self.context_label.setText(self._scope_text())
        if self.blended:
            legend = (
                '<span style="%s">●</span> overrides the global value'
                " &nbsp;·&nbsp; ↺ reverts a setting" % DOT_STYLE
            )
            self.legend.setText(legend)
        else:
            self.legend.setText(
                '<span style="%s">●</span> changed from default'
                " &nbsp;·&nbsp; ↺ reverts a setting" % DOT_STYLE
            )

        self.category_list.setCurrentRow(0)
        self._update_footer_actions()
        self._apply_filter()

    def _engine_busy(self):
        """Is the main window's engine building (Storage never deletes
        then)?"""
        session = getattr(self.parent(), "_session", None)
        return bool(getattr(session, "_building", False))

    def _add_app_sections(self):
        """General's app-level sections, in the Mac app's order (#1267):
        Application, Build Engine, Provider Accounts (only when a provider
        needing one is installed), then the engine defaults (the rows)."""
        self.application_section = GENERAL.ApplicationSection(
            self.prefs.get("xplane_dir", ""))
        self.engine_section = GENERAL.BuildEngineSection()
        self._app_sections = [self.application_section, self.engine_section]
        section = _ProviderSignInSection()
        if section._rows:
            self._provider_signin_section = section
            self._app_sections.append(section)
        else:
            section.deleteLater()
        for section in self._app_sections:
            self.content_layout.addWidget(section)
        self.engine_defaults_header = QLabel("<b>Engine Defaults</b>")
        self.engine_defaults_header.setContentsMargins(0, 14, 0, 2)
        self.content_layout.addWidget(self.engine_defaults_header)

    # ------------------------------------------------------------------
    # Value display
    # ------------------------------------------------------------------
    def _load_values(self):
        for name, row in self.rows.items():
            setting = row.setting
            if self.blended and setting.scope == "tile":
                row.revert_button.setToolTip("Revert to the global value")
                row.set_baseline(
                    self._global_vals[name],
                    "Overrides the global value"
                    if len(self.tiles) == 1
                    else "Overrides the global value on at least one"
                         " selected tile",
                )
                self._show_tile_row(name)
            else:
                row.revert_button.setToolTip(
                    "Revert to the built-in default")
                row.set_value(self._global_vals.get(name, setting.default))
                row.set_baseline(
                    setting.default, "Differs from the built-in default"
                )
                row.scope_tag.setVisible(
                    self.blended and setting.scope in ("app", "pref")
                )
        self._show_selection_zoom()
        self._refresh_customized_chip()
        self._refresh_presets()

    def _elevation_level(self):
        """The elevation level shown now (a mixed selection: none said)."""
        row = self.rows.get("elevation_level")
        return "coastline" if row is None or row.is_mixed() else row.value()

    def _show_tile_row(self, name):
        """A tile row shows the selection's value, or the conflict."""
        merged = self._tile_merged(name)
        row = self.rows[name]
        if merged is SEL.CONFLICT:
            row.set_mixed(name in self._override_union())
        else:
            row.set_value(merged)

    def _preset_current(self):
        """The preset keys' current values: the GLOBAL ones with no
        selection (presets then set defaults), else the selection's."""
        if self.blended:
            return self._selection_preset_current()
        return PRESETS.current_values(self._global_vals, self._default_zl())

    def _refresh_presets(self):
        self.preset_cards.set_current(self._preset_current())
        self.airport_detail_row.set_current(self._airport_detail_current())
        self.context_label.setText(self._scope_text())

    def _detail_changed(self, _index):
        text = self.detail_combo.currentText()     # the zoom level
        if not text:
            return
        if self.blended and not self._confirm_selection_change():
            self._show_selection_zoom()
            return
        self._choose_zoom(int(text))
        self._refresh_presets()

    def _apply_preset(self, key):
        """Apply a preset: with tiles selected, to every selected tile
        (its config keys as tile values, its zoom as the selection's);
        else its config keys in one global write and its zoom to the
        preferences.  The rows show the new values at once."""
        entry = PRESETS.preset(key)
        self._apply_values(PRESETS.cfg_values(entry), PRESETS.zoom_value(entry))

    def _airport_detail_current(self):
        """The Detail shown for the selection (or the defaults), else
        None: Custom.  A conflicting key holds no state."""
        return AIRPORT_DETAIL.from_states(self._airport_feature_states())

    def _airport_feature_states(self):
        if self.blended:
            current = {}
            for name in AIRPORT_DETAIL.SCOPE_KEYS:
                merged = self._tile_merged(name)
                if merged is not SEL.CONFLICT:
                    current[name] = merged
        else:
            current = {name: self._global_vals[name]
                       for name in AIRPORT_DETAIL.SCOPE_KEYS}
        return AIRPORT_DETAIL.feature_states(current, same=SM.values_equivalent)

    def _apply_airport_detail(self, key):
        """A Detail choice (#1985): its keys, like a preset's — from ICAO
        or All only the features that are on change scope."""
        states = self._airport_feature_states()
        current = AIRPORT_DETAIL.from_states(states)
        self._apply_values(AIRPORT_DETAIL.values(key, current, states),
                           AIRPORT_DETAIL.zoom(key, current))
        self._refresh_presets()

    def _apply_values(self, values, zoom):
        """Write ``values`` (cfg literals) and choose ``zoom`` (None: keep
        it): to every selected tile, else to the global config and the
        preferences."""
        if self.blended:
            if not self._confirm_selection_change():
                self._refresh_presets()
                return
            for name, value in values.items():
                self._write_tile_value(name, value)
        else:
            try:
                SM.write_global(values)
            except OSError as exc:
                QMessageBox.critical(
                    self, "Settings", "Could not save: %s" % exc
                )
                return
            SM.apply_runtime(values)
            for name, value in values.items():
                self._show_global_value(SM.get_setting(name), value)
        if zoom is not None:
            self._choose_zoom(zoom)
            self._show_selection_zoom()
        self._refresh_presets()

    def show_customized_only(self):
        """Open on the This-tile view with the Customized filter on: the
        tile pane's "Edit settings…" (#1350; the Mac app opens its
        Selected Overrides pane)."""
        if not self.blended:
            return
        self.category_list.setCurrentRow(0)
        self.customized_chip.setChecked(True)

    def _refresh_customized_chip(self):
        self.customized_chip.setText(
            "Customized (%d)" % len(self._override_union())
        )

    # ------------------------------------------------------------------
    # Immediate apply
    # ------------------------------------------------------------------
    def _row_committed(self, row):
        setting = row.setting
        ok, normalized, error = SM.coerce(setting.name, row.value())
        if not ok:
            row.mark_invalid("Not saved: %s" % error)
            return
        row.mark_valid()
        if SEL.edits_tiles(setting.scope, len(self.tiles)):
            if not self._confirm_selection_change() \
                    or not self._confirm_custom_fit(setting.name, normalized):
                self._show_tile_row(setting.name)
                return
            self._write_tile_value(setting.name, normalized)
            self._refresh_presets()
        else:
            self._write_global_value(setting, normalized)
        if setting.name == "xplane_dir":
            self.application_section.set_xplane(normalized)

    def _confirm_custom_fit(self, name, normalized):
        """Turning "Fit custom airport buildings" on for tiles with custom
        patches asks first (owner RULINGS 2026-11-18l, #2172)."""
        import O4_Custom_Patches as CUSTOM_PATCHES
        import O4_Qt_Build_Airports as CARD

        if name != CUSTOM_PATCHES.FIT_KEY or str(normalized) != "True":
            return True
        icaos = sorted({icao for (lat, lon) in self.tiles for icao in
                        CUSTOM_PATCHES.unmodified_airports(lat, lon)})
        return CARD.confirm_fit(self, CUSTOM_PATCHES.fit_confirm_text(icaos))

    def _write_tile_value(self, name, normalized):
        """Apply one value to EVERY selected tile (sparse per tile)."""
        for tile in self.tiles:
            try:
                SM.write_tile(
                    tile[0], tile[1], self.custom_build_dir,
                    {name: normalized},
                )
            except OSError as exc:
                QMessageBox.critical(
                    self, "Settings", "Could not save: %s" % exc
                )
                return
            if SM.values_equivalent(
                name, normalized, self._global_vals[name]
            ):
                self._overrides_by_tile[tile].pop(name, None)
            else:
                self._overrides_by_tile[tile][name] = normalized
        self.tile_written = True
        row = self.rows[name]
        row.set_value(normalized)  # uniform across tiles now
        self._refresh_customized_chip()
        # The This-tile view and the Customized chip both derive their
        # row sets from the override set, which just changed.
        if (self.customized_chip.isChecked()
                or self._selected_category_key() == "__tile__"):
            self._apply_filter()

    def _write_global_value(self, setting, normalized):
        if setting.scope == "pref":
            self.prefs[setting.name] = normalized
            self._global_vals[setting.name] = normalized
            self.rows[setting.name].set_value(normalized)
            return
        try:
            SM.write_global({setting.name: normalized})
        except OSError as exc:
            QMessageBox.critical(
                self, "Settings", "Could not save: %s" % exc
            )
            return
        SM.apply_runtime({setting.name: normalized})
        self._show_global_value(setting, normalized)
        self._refresh_presets()

    def _show_global_value(self, setting, normalized):
        """Record a written global value and show it in its row."""
        self._global_file_vals[setting.name] = normalized
        self._global_vals[setting.name] = normalized
        row = self.rows[setting.name]
        if not (self.blended and setting.scope == "tile"):
            row.set_value(normalized)
        elif setting.name not in self._override_union():
            # Inherited tile rows track the global value live; a tile
            # that overrides it keeps showing its own value.
            row.set_baseline(normalized, "Overrides the global value")
            row.set_value(normalized)

    # ------------------------------------------------------------------
    # Filtering / navigation
    # ------------------------------------------------------------------
    def _apply_filter(self, *_):
        """Show the sidebar-selected view.

        A non-empty search query overrides the selection and matches
        across every category; the Customized chip narrows further to
        this tile's overrides; the pinned This-tile view shows the
        curated commonly-adjusted settings plus every override.
        """
        query = self.search_edit.text().strip().lower()
        advanced = self.advanced_check.isChecked()
        selected = self._selected_category_key()
        tile_view = self.blended and selected == "__tile__"
        customized_only = (
            self.blended and self.customized_chip.isChecked()
        )
        override_union = self._override_union() if self.blended else set()
        visible_by_cat = {key: 0 for key, _ in SM.CATEGORIES}
        expert_by_cat = {key: 0 for key, _ in SM.CATEGORIES}
        for name, row in self.rows.items():
            s = row.setting
            if tile_view and not query:
                show = s.name in SM.CURATED_TILE_SETTINGS or (
                    s.name in override_union
                )
            else:
                in_category = (
                    query or selected is None or s.category == selected
                )
                show = bool(in_category) and (
                    advanced or not s.advanced or s.name in override_union
                ) and (not query or row.matches(query))
            if customized_only:
                show = show and s.name in override_union
            row.setVisible(show)
            if show and not tile_view:
                visible_by_cat[s.category] += 1
                expert_by_cat[s.category] += int(s.advanced)
        for key, _ in SM.CATEGORIES:
            note = self._advanced_notes.get(key)
            # A category whose rows are ALL Expert still shows its title
            # and the note when it is the one selected (issue #823).
            note_shown = bool(note) and (
                not tile_view and not advanced and not query
                and (visible_by_cat[key] > 0 or selected == key)
            )
            if note:
                note.setVisible(note_shown)
            shown = not tile_view and (visible_by_cat[key] > 0 or note_shown)
            self._headers[key].setVisible(shown)
            self._lines[key].setVisible(shown)
            expert = self._expert_headers.get(key)
            if expert:
                expert.setVisible(not tile_view and expert_by_cat[key] > 0)
        # General's app-level sections hide in the tile-focused views; a
        # search query matches them by their words (or provider name).
        for section in self._app_sections:
            section.setVisible(
                not tile_view
                and not customized_only
                and (section.matches(query) if query
                     else selected in (None, "general"))
            )
        self.engine_defaults_header.setVisible(
            not tile_view and not query and selected in (None, "general"))
        self.imagery_zoom_row.setVisible(
            not tile_view and not customized_only
            and (self.imagery_zoom_row.matches(query) if query
                 else selected in (None, "imagery")))
        if self.storage_section is not None:
            shown = not tile_view and not customized_only and (
                self.storage_section.matches(query) if query
                else selected in (None, "storage"))
            self.storage_section.setVisible(shown)
            if selected == "storage" and shown:
                # The background scan at once, refreshed when old (#2029).
                self.storage_section.show_shared()
        if tile_view:
            count = len(override_union)
            subject = (
                "This tile" if len(self.tiles) == 1
                else "These %d tiles" % len(self.tiles)
            )
            self.tile_header.setText(
                "<b>%s — commonly adjusted, plus %s %d customization%s</b>"
                % (subject,
                   "its" if len(self.tiles) == 1 else "their",
                   count, "" if count == 1 else "s")
            )
        self.tile_header.setVisible(tile_view and not query)

    def _selected_category_key(self):
        """Category key for the sidebar selection ("__tile__" for the
        pinned This-tile view), or None when nothing is selected."""
        index = self.category_list.currentRow()
        if index < 0:
            return None
        if self.blended and index == 0:
            return "__tile__"
        return SM.CATEGORIES[index - self._sidebar_offset][0]

    def _category_changed(self, index):
        if index < 0:
            return
        self._update_footer_actions()
        self._apply_filter()
        self.scroll.verticalScrollBar().setValue(0)

    def _update_footer_actions(self):
        """Defaults-resets act on the GLOBAL layer everywhere; the tile
        view swaps the All button for the tile-override reset and the
        category button (a global-layer concept) goes quiet."""
        tile_view = self._selected_category_key() == "__tile__"
        self.reset_category_btn.setText("Reset Category to Defaults")
        self.reset_category_btn.setEnabled(not tile_view)
        self.reset_all_btn.setText(
            "Reset to Global" if tile_view else "Reset All to Defaults"
        )

    # ------------------------------------------------------------------
    # Row actions
    # ------------------------------------------------------------------
    def _row_reset(self, setting, action):
        row = self.rows[setting.name]
        if action == "default":
            row.set_value(setting.default)
            self._row_committed(row)
        elif action == "inherit":
            if self.blended and setting.scope == "tile":
                row.set_value(self._global_vals[setting.name])
            else:
                row.set_value(setting.default)
            self._row_committed(row)
        elif action == "copy":
            self._write_global_value(setting, row.value())
            if self.blended and setting.scope == "tile":
                # The row now equals the global value: drop the redundant
                # tile override so the file reflects the blend.
                self._write_tile_value(setting.name, row.value())

    def _reset_global_layer(self, settings):
        """Return the GLOBAL layer to built-in defaults for *settings*.

        Tile overrides are untouched (defaults are a global-layer
        concept; dropping a tile's overrides is the This-tile view's
        "Reset to Global").  Preference rows (machine paths like the
        X-Plane and output folders) are never reset by a bulk action.
        """
        for setting in settings:
            if setting.scope == "pref":
                continue
            self._write_global_value(setting, setting.default)

    def _reset_tiles_to_global(self):
        """Drop every override on every selected tile."""
        for name in sorted(self._override_union()):
            self._write_tile_value(name, self._global_vals[name])
        self._load_values()

    def _reset_category(self):
        key = self._selected_category_key()
        if key is None or key == "__tile__":
            return  # the button is disabled on the This-tile view
        title = dict(SM.CATEGORIES)[key]
        answer = QMessageBox.question(
            self,
            "Reset category",
            "Reset every “%s” setting to its built-in default?"
            "\n\nThis changes the GLOBAL values%s." % (
                title,
                "; per-tile customizations are kept"
                if self.blended else ""),
        )
        if answer != QMessageBox.Yes:
            return
        self._reset_global_layer(SM.settings_for(key))

    def _reset_all(self):
        if self._selected_category_key() == "__tile__":
            question = (
                "Return ALL settings of the selected tile%s to the global"
                " values?\n\nEvery per-tile customization is removed;"
                " global and app-wide settings are not touched."
                % ("s" if len(self.tiles) > 1 else ""))
            answer = QMessageBox.question(
                self, "Reset to global", question)
            if answer != QMessageBox.Yes:
                return
            self._reset_tiles_to_global()
            return
        question = (
            "Reset ALL settings to their built-in defaults?"
            "\n\nThis changes the GLOBAL values%s. Folder locations under"
            " General (X-Plane, output) are kept." % (
                "; per-tile customizations are kept"
                if self.blended else ""))
        answer = QMessageBox.question(self, "Reset all settings", question)
        if answer != QMessageBox.Yes:
            return
        self._reset_global_layer(SM.settings())

    # ------------------------------------------------------------------
    # Closing (changes are already applied; every close path accepts)
    # ------------------------------------------------------------------
    def reject(self):
        self.accept()

    def accept(self):
        """Every close path; held while Convert existing tiles runs."""
        section = self.storage_section
        if section is not None and section.convert_box.running:
            return
        super().accept()

    def _convert_running(self, running):
        self.done_btn.setEnabled(not running)

    def result_prefs(self):
        return self.prefs
