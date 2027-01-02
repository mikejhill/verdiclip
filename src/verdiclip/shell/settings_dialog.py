"""Settings dialog; every control maps to a setting the app honors."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Final, override

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
    combo_label,
)
from verdiclip.design import FIELD_HEIGHT, set_role
from verdiclip.editor.style_bar import ColorButton
from verdiclip.exceptions import HotkeyError
from verdiclip.output.naming import FilenamePattern
from verdiclip.platform.hotkeys import Hotkey
from verdiclip.platform.keyboard_hook import KeyCapture
from verdiclip.settings import (
    FRAME_RATES,
    MAX_DELAY_SECONDS,
    AppearanceSettings,
    CaptureDestination,
    CaptureSettings,
    ImageFormat,
    IntegrationSettings,
    OutputSettings,
    RecordingSettings,
    Settings,
    StartupSettings,
    Theme,
    TouchControls,
    UpdateSettings,
    VideoFormat,
)
from verdiclip.shell.hotkey_field import HotkeyField
from verdiclip.shell.sidebar_tabs import SidebarTabs
from verdiclip.shell.skill_dialog import SkillDialog

HOTKEY_FIELDS: Final = (
    ("region", "Universal capture"),
    ("window", "Active window"),
    ("fullscreen", "Full screen"),
    ("repeat", "Repeat last capture"),
    ("scrolling", "Scrolling area"),
    ("recording", "Record screen"),
    ("delayed", "Delayed capture"),
)
THEME_LABELS: Final = {
    Theme.SYSTEM: "Match Windows",
    Theme.LIGHT: "Light",
    Theme.DARK: "Dark",
}
TOUCH_LABELS: Final = {
    TouchControls.AUTOMATIC: "Automatic",
    TouchControls.ALWAYS: "Always",
    TouchControls.NEVER: "Never",
}
VIDEO_FORMAT_LABELS: Final = {
    VideoFormat.MP4: "MP4 (H.264)",
    VideoFormat.WEBM: "WebM (VP9)",
    VideoFormat.MKV: "MKV (H.264)",
}
ROW_SPACING: Final = 8
PAGE_WIDTH: Final = 540
SCREEN_MARGIN: Final = 80  # Title bar, and room to see it is a window
PAGE_MARGINS: Final = (20, 16, 20, 8)
HOTKEY_TIPS: Final = {
    "region": (
        "Drag an area or click a window. Hold Ctrl, Alt or Shift as you finish "
        "to change what is captured or where it goes (see Modifiers)."
    ),
    "window": "Captures the window in front.",
    "fullscreen": "Captures the whole monitor under the mouse pointer.",
    "repeat": (
        "Captures the same area again without asking. After a window or full "
        "screen capture, captures the window in front or the monitor under "
        "the pointer."
    ),
    "scrolling": (
        "Click a scrollable pane. VerdiClip scrolls it to the end and joins "
        "the pages into one tall image."
    ),
    "recording": (
        "Choose an area, window or monitor to record as a video. Press again "
        "to start, and again to stop."
    ),
    "delayed": (
        "Waits, then starts Universal capture, so you can open a menu or tooltip "
        "first. Press again to cancel. Set the delay on the Capture tab."
    ),
}
FILENAME_TIP: Final = (
    "<p>Text to name saved screenshots. These are replaced:</p>"
    "<table cellspacing='4'>"
    "<tr><td><b>{date}</b></td><td>Date, such as 2026-03-01</td></tr>"
    "<tr><td><b>{time}</b></td><td>Time, such as 14-05-09</td></tr>"
    "<tr><td><b>{title}</b></td><td>Title of the captured window (first 80 "
    "characters); “Screenshot” for an area, “Screen” for a full "
    "screen</td></tr>"
    "<tr><td><b>{counter}</b></td><td>The lowest number, from 1, that gives "
    "an unused name</td></tr>"
    "</table>"
    "<p>Without {counter}, a taken name gets “ (2)”, or “_2” when the "
    "pattern has no spaces. With no spaces in the pattern, spaces in the "
    "title become “_”. Characters Windows doesn't allow become “_”.</p>"
)
METADATA_TIP: Final = (
    "<p>Saved PNG and JPEG files record:</p>"
    "<ul>"
    "<li>Date and time of the capture, with your time zone's UTC offset</li>"
    "<li>The VerdiClip version, such as “VerdiClip 1.5.0”</li>"
    "<li>Display scaling as the image resolution (96 DPI at 100%, 168 DPI "
    "at 175%), so Word and other apps insert it at the size you saw</li>"
    "</ul>"
    "<p>Plus any of the fields below that you turn on. Nothing else: no user "
    "name, folder path, program name or location.</p>"
    "<p>Turn this off to save files with no metadata at all, for example "
    "before sharing; the resolution is then the standard 96 DPI. Other "
    "formats store only the image size. The "
    "clipboard always gets the image without metadata.</p>"
)
METADATA_TITLE_TIP: Final = (
    "The title of the captured window, such as an email subject, document "
    "name or web page title. Recorded for window captures and for areas "
    "inside a single window; not for full-screen captures or areas that "
    "span windows. Shows as Title in File Explorer, and is also kept in "
    "VerdiClip's own WindowTitle field so it survives renaming the Title."
)
METADATA_COMPUTER_TIP: Final = (
    "This PC's name as Windows shows it in Settings > System > About. "
    "File Explorer doesn't show it, but tools such as exiftool do (Host "
    "Computer), so it travels with the file unnoticed."
)
METADATA_AUTHOR_TIP: Final = (
    "Recorded exactly as typed, for example your name. Shows as Authors in "
    "File Explorer. Leave empty to record no author."
)
METADATA_COPYRIGHT_TIP: Final = (
    "Recorded exactly as typed, for example “© 2026 Your Name”. Leave empty "
    "to record no copyright."
)
DEFAULT_OUTPUT_TIP: Final = "The after-capture actions on the Capture tab."
EDITOR_HELP: Final = (
    "Starting style for new shapes, arrows and text. Each tool remembers the "
    "last style you chose; changing these resets those choices."
)
MODIFIERS_HELP: Final = (
    "These apply only to Universal capture (PrtSc). Hold keys while you "
    "finish it. A click captures "
    "what “Click captures” says; a drag always captures the dragged area. "
    "Either way, the image goes where “Send to” says; Default means the "
    "after-capture actions on the Capture tab."
)


class SettingsDialog(QDialog):
    """Edit ``Settings``; ``result_settings`` holds the accepted values."""

    applied = Signal(object)  # Settings, to put into effect with the dialog open
    make_default_requested = Signal()
    # True while a hotkey field records, so global hotkeys don't take the keys
    hotkey_recording_changed = Signal(bool)

    def __init__(
        self,
        settings: Settings,
        parent: QWidget | None = None,
        *,
        key_capture: KeyCapture | None = None,
    ) -> None:
        super().__init__(parent)
        self._key_capture = key_capture
        self.setWindowTitle("VerdiClip settings")
        self._initial = settings
        self._open_editor = QCheckBox("Open in the editor")
        self._copy = QCheckBox("Copy to the clipboard")
        self._save = QCheckBox("Save to the output folder")
        self._after_status = QLabel()
        self._touch_controls = self._touch_box()
        self._magnifier = QCheckBox("Show a magnifier")
        self._notify = QCheckBox("Show a notification after saving or copying")
        self._delay = self._delay_box()
        self._destination = QComboBox()
        self._destination.setAccessibleName("Open in the editor as")
        self._destination.addItem("New tab", CaptureDestination.TABS.value)
        self._destination.addItem("New window", CaptureDestination.WINDOWS.value)
        self._gesture_targets: dict[str, QComboBox] = {}
        self._gesture_outputs: dict[str, QComboBox] = {}
        self._hotkeys: dict[str, QLineEdit] = {}
        self._hotkey_fields: dict[str, HotkeyField] = {}
        self._hotkey_status: dict[str, QLabel] = {}
        self._folder = QLineEdit()
        self._pattern = QLineEdit()
        self._pattern_preview = QLabel()
        self._pattern_tokens = QLabel(
            "Use {date}, {time}, {title} and {counter}. Hover for details."
        )
        set_role(self._pattern_tokens, "muted")
        self._pattern_tokens.setToolTip(FILENAME_TIP)
        self._format = QComboBox()
        self._quality = QSpinBox()
        self._init_metadata_controls()
        self._init_recording_controls()
        self._stroke = ColorButton(allow_none=False)
        self._width = QDoubleSpinBox()
        self._font = QFontComboBox()
        self._font_size = QSpinBox()
        self._confirm_close = QCheckBox(
            "Ask before closing an image that hasn't been saved or copied"
        )
        self._keep_empty = QCheckBox(
            "Keep the editor window open after its last tab closes"
        )
        self._allow_duplicates = QCheckBox(
            "Allow the same file to be open in more than one tab"
        )
        self._allow_duplicates.setToolTip(
            "Off: opening a file that is already open shows its tab."
        )
        self._init_general_controls()
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        self._in_effect: Settings | None = None
        self._watching = False
        self._build()
        self._load(settings)
        self._validate()
        if self.ok_enabled():
            self._in_effect = self.result_settings()
        self._watch_changes()

    def _init_general_controls(self) -> None:
        """Create the General tab's theme, Windows, update, and ctl controls."""
        self._theme = QComboBox()
        self._theme.setAccessibleName("Theme")
        self._run_at_login = QCheckBox("Start VerdiClip when I sign in to Windows")
        self._start_menu = QCheckBox("Show VerdiClip in the Start menu")
        self._open_with = QCheckBox("Show VerdiClip in “Open with” for image files")
        self._make_default = QPushButton("Make VerdiClip the default image app…")
        self._automation = QCheckBox(
            "Let the verdiclip ctl command capture and edit images"
        )
        self._install_skill = QPushButton("Install AI agent skill…")
        self._skill_dialog: SkillDialog | None = None
        self._check_updates = QCheckBox("Check for updates automatically")
        self._install_updates = QCheckBox(
            "Install updates automatically when no image is open"
        )

    def _init_metadata_controls(self) -> None:
        """Create the Output tab's metadata controls."""
        self._embed_metadata = QCheckBox(
            "Record the capture time, VerdiClip version and display scaling"
        )
        self._metadata_title = QCheckBox("Window title")
        self._metadata_computer = QCheckBox("Computer name")
        self._metadata_author = QLineEdit()
        self._metadata_author.setAccessibleName("Author")
        self._metadata_copyright = QLineEdit()
        self._metadata_copyright.setAccessibleName("Copyright")
        self._metadata_extras = QWidget()

    def _init_recording_controls(self) -> None:
        """Create the Recording tab's controls."""
        self._record_system = QCheckBox("Record system audio")
        self._record_microphone = QCheckBox("Record the microphone")
        self._record_pointer = QCheckBox("Show the mouse pointer")
        self._record_open = QCheckBox("Open the recording when it is done")
        self._record_folder = QLineEdit()
        self._record_folder.setAccessibleName("Recordings folder")
        self._record_format = QComboBox()
        self._record_rate = QComboBox()

    def result_settings(self) -> Settings:
        """Return the settings as currently entered."""
        return Settings(
            capture=CaptureSettings(
                open_editor=self._open_editor.isChecked(),
                copy_to_clipboard=self._copy.isChecked(),
                save_to_file=self._save.isChecked(),
                show_magnifier=self._magnifier.isChecked(),
                destination=CaptureDestination(self._destination.currentData()),
                notify_on_delivery=self._notify.isChecked(),
                delay_seconds=self._delay.value(),
            ),
            universal_capture=ClickGestures(
                **{
                    name: ClickAction(
                        ClickTarget(self._gesture_targets[name].currentData()),
                        ClickOutput(self._gesture_outputs[name].currentData()),
                    )
                    for name in ClickGestures.combos()
                }
            ),
            hotkeys=replace(
                self._initial.hotkeys,
                **{
                    name: self._canonical_hotkey(edit.text())
                    for name, edit in self._hotkeys.items()
                },
            ),
            output=OutputSettings(
                directory=Path(
                    self._folder.text().strip() or str(self._initial.output.directory)
                ),
                filename_pattern=self._pattern.text(),
                image_format=ImageFormat(self._format.currentData()),
                jpeg_quality=self._quality.value(),
                embed_metadata=self._embed_metadata.isChecked(),
                metadata_window_title=self._metadata_title.isChecked(),
                metadata_computer_name=self._metadata_computer.isChecked(),
                metadata_author=self._metadata_author.text().strip(),
                metadata_copyright=self._metadata_copyright.text().strip(),
            ),
            recording=RecordingSettings(
                directory=Path(
                    self._record_folder.text().strip()
                    or str(self._initial.recording.directory)
                ),
                video_format=VideoFormat(self._record_format.currentData()),
                frames_per_second=self._record_rate.currentData(),
                system_audio=self._record_system.isChecked(),
                microphone=self._record_microphone.isChecked(),
                show_pointer=self._record_pointer.isChecked(),
                open_editor=self._record_open.isChecked(),
            ),
            editor=replace(
                self._initial.editor,
                stroke_color=self._stroke.color,
                stroke_width=self._width.value(),
                font_family=self._font.currentFont().family(),
                font_size=self._font_size.value(),
                confirm_unsaved_close=self._confirm_close.isChecked(),
                keep_window_open_when_empty=self._keep_empty.isChecked(),
                allow_duplicate_files=self._allow_duplicates.isChecked(),
                touch_controls=TouchControls(self._touch_controls.currentData()),
            ),
            appearance=AppearanceSettings(theme=Theme(self._theme.currentData())),
            startup=StartupSettings(run_at_login=self._run_at_login.isChecked()),
            integration=IntegrationSettings(
                open_with=self._open_with.isChecked(),
                start_menu=self._start_menu.isChecked(),
                automation=self._automation.isChecked(),
            ),
            updates=UpdateSettings(
                check=self._check_updates.isChecked(),
                install=self._install_updates.isChecked(),
            ),
        )

    def gesture_combos(self, name: str) -> tuple[QComboBox, QComboBox]:
        """Return the "Click captures" and "Send to" boxes for modifier ``name``."""
        return self._gesture_targets[name], self._gesture_outputs[name]

    def hotkey_edit(self, name: str) -> QLineEdit:
        """Return the editor for hotkey ``name`` (for tests)."""
        return self._hotkeys[name]

    def hotkey_field(self, name: str) -> HotkeyField:
        """Return the field, with its Record button, for hotkey ``name``."""
        return self._hotkey_fields[name]

    def hotkey_status(self, name: str) -> str:
        """Return the status shown beside hotkey ``name`` (for tests)."""
        return self._hotkey_status[name].text()

    @override
    def done(self, arg__1: int) -> None:
        """Stop any recording before closing, so global hotkeys come back."""
        self._cancel_recordings()
        super().done(arg__1)

    def make_default_button(self) -> QPushButton:
        """Return the "make default" button (for tests)."""
        return self._make_default

    @property
    def install_skill_button(self) -> QPushButton:
        """Return the button that opens the skill installer (for tests)."""
        return self._install_skill

    @property
    def skill_dialog(self) -> SkillDialog | None:
        """Return the skill installer once opened (for tests)."""
        return self._skill_dialog

    def show_skill_dialog(self) -> None:
        """Open the skill installer over this dialog."""
        if self._skill_dialog is None:
            self._skill_dialog = SkillDialog(self)
        self._skill_dialog.open()

    def ok_enabled(self) -> bool:
        """True when every field is valid."""
        return self._buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()

    @property
    def apply_button(self) -> QPushButton:
        """Return the button that applies changes and keeps the dialog open."""
        return self._buttons.button(QDialogButtonBox.StandardButton.Apply)

    def apply(self) -> None:
        """Put the settings into effect without closing."""
        settings = self.result_settings()
        self._initial = self._in_effect = settings
        self.applied.emit(settings)
        self._update_apply()

    # Building

    def _build(self) -> None:
        """Lay out the tabs."""
        tabs = SidebarTabs()
        # Starting a capture (hotkeys, then the keys held as it finishes)
        # before where it goes, then the file and the editor
        for title, glyph, build in (
            ("General", "general", self._general_tab),
            ("Hotkeys", "hotkeys", self._hotkey_tab),
            ("Modifiers", "modifiers", self._modifiers_tab),
            ("Capture", "region", self._capture_tab),
            ("Output", "output", self._output_tab),
            ("Recording", "recording", self._recording_tab),
            ("Editor", "editor", self._editor_tab),
        ):
            tabs.add_page(self._page(title, build()), title, glyph)
        tabs.currentChanged.connect(self._cancel_recordings)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        self.apply_button.clicked.connect(self.apply)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 12, 0, 12)
        layout.addWidget(tabs)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 20, 0)
        footer.addWidget(self._buttons)
        layout.addLayout(footer)
        self._fit_pages(tabs)

    @staticmethod
    def _page(title: str, body: QWidget) -> QWidget:
        """Return ``body`` under its heading."""
        heading = QLabel(title)
        set_role(heading, "title")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(4)
        layout.addWidget(heading)
        for form in body.findChildren(QFormLayout):
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                if item is not None and (label := item.widget()) is not None:
                    # As tall as a field, so the two texts share a baseline
                    label.setMinimumHeight(FIELD_HEIGHT)
        inner = body.layout()
        if inner is not None:
            inner.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(body, 1)
        page = QScrollArea()
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        page.setWidget(content)
        return page

    def _fit_pages(self, tabs: SidebarTabs) -> None:
        """Open tall enough for the longest page, or as tall as the screen allows."""
        heights = []
        for index in range(tabs.count()):
            page = tabs.widget(index)
            content = page.widget() if isinstance(page, QScrollArea) else None
            layout = content.layout() if content is not None else None
            if content is None or layout is None:
                continue
            for child in content.findChildren(QWidget):
                child.ensurePolished()  # Style sheet sizes, before the first show
                if isinstance(child, (QComboBox, QAbstractSpinBox)):
                    child.installEventFilter(self)
                    child.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            heights.append(layout.totalHeightForWidth(PAGE_WIDTH))
        room = self.screen().availableGeometry().height() - SCREEN_MARGIN
        footer = self._buttons.sizeHint().height() + 2 * PAGE_MARGINS[1]
        tabs.setMinimumWidth(PAGE_WIDTH + tabs.tabBar().sizeHint().width())
        self.resize(self.sizeHint().width(), min(max(heights) + footer, room))

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Let the wheel scroll the page, not change a field it passes over."""
        if (
            event.type() == QEvent.Type.Wheel
            and isinstance(watched, QWidget)
            and not watched.hasFocus()
        ):
            event.ignore()
            return True
        return super().eventFilter(watched, event)

    @staticmethod
    def _card(title: str) -> tuple[QGroupBox, QFormLayout]:
        """Return a titled card and the form inside it."""
        card = QGroupBox(title)
        form = QFormLayout(card)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignVCenter)
        return card, form

    def _capture_tab(self) -> QWidget:
        """Return the Capture tab."""
        actions = QVBoxLayout()
        actions.setSpacing(ROW_SPACING // 2)
        for box in (self._open_editor, self._copy, self._save):
            box.toggled.connect(self._validate)
            actions.addWidget(box)
        actions.addWidget(self._after_status)
        self._open_editor.setToolTip(
            "Hold Ctrl, Alt or Shift as you finish a Universal capture to send "
            "one capture somewhere else (see Modifiers)."
        )
        self._copy.setToolTip(self._open_editor.toolTip())
        self._save.setToolTip(
            "Saves to the folder and file name set on the Output tab."
        )
        self._destination.setToolTip(
            "New tab adds the screenshot to an open editor window. New "
            "window opens it in a window of its own."
        )
        self._notify.setToolTip(
            "Says where the capture was saved or copied in a tray notification. "
            "Errors and warnings are always shown."
        )
        self._magnifier.setToolTip(
            "Shows an enlarged view of the pixels under the pointer while you "
            "drag an area."
        )
        selecting, selecting_form = self._card("While selecting")
        selecting_form.addRow(self._magnifier)
        delayed, delayed_form = self._card("Delayed capture")
        delayed_form.addRow("Wait for", self._delay)
        after, after_form = self._card("After capturing")
        after_form.addRow(actions)
        after_form.addRow("Open in the editor as", self._destination)
        after_form.addRow(self._notify)
        return self._stack(selecting, delayed, after)

    @staticmethod
    def _stack(*cards: QWidget) -> QWidget:
        """Return ``cards`` one under another, at the top of the page."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(4)
        for card in cards:
            layout.addWidget(card)
        layout.addStretch(1)
        return tab

    def _modifiers_tab(self) -> QWidget:
        """Return the table of what each modifier does in universal capture."""
        help_text = QLabel(MODIFIERS_HELP)
        help_text.setWordWrap(True)
        set_role(help_text, "muted")
        card = QGroupBox()
        grid = QGridLayout(card)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        grid.addWidget(QLabel("<b>Keys</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Click captures</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Send to</b>"), 0, 2)
        # The fixed no-keys row, so every other row reads as a change from it
        for column, text in enumerate(
            ("None", ClickTarget.WINDOW.label, ClickOutput.DEFAULT.label)
        ):
            baseline = QLabel(text)
            baseline.setEnabled(False)
            if text == ClickOutput.DEFAULT.label:
                baseline.setToolTip(DEFAULT_OUTPUT_TIP)
            grid.addWidget(baseline, 1, column)
        for row, name in enumerate(ClickGestures.combos(), start=2):
            label = combo_label(name)
            target, output = QComboBox(), QComboBox()
            target.setAccessibleName(f"{label}: click captures")
            output.setAccessibleName(f"{label}: send to")
            for value in ClickTarget:
                target.addItem(value.label, value.value)
            for value in ClickOutput:
                output.addItem(value.label, value.value)
            output.setItemData(
                output.findData(ClickOutput.DEFAULT.value),
                DEFAULT_OUTPUT_TIP,
                Qt.ItemDataRole.ToolTipRole,
            )
            self._gesture_targets[name] = target
            self._gesture_outputs[name] = output
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(target, row, 1)
            grid.addWidget(output, row, 2)
        reset = QPushButton("Restore defaults")
        reset.clicked.connect(lambda: self._load_gestures(ClickGestures()))
        reset_row = QHBoxLayout()
        reset_row.addStretch(1)
        reset_row.addWidget(reset)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(help_text)
        layout.addWidget(card)
        layout.addLayout(reset_row)
        layout.addStretch(1)
        return tab

    def _load_gestures(self, gestures: ClickGestures) -> None:
        """Show ``gestures`` in the modifier table."""
        for name in ClickGestures.combos():
            action = gestures.action(name)
            target, output = self.gesture_combos(name)
            target.setCurrentIndex(target.findData(action.target.value))
            output.setCurrentIndex(output.findData(action.output.value))

    def _general_tab(self) -> QWidget:
        """Return the General tab: appearance, Windows, updates, then ctl."""
        for value, label in THEME_LABELS.items():
            self._theme.addItem(label, value.value)
        appearance, appearance_form = self._card("Appearance")
        appearance_form.addRow("Theme", self._theme)

        self._make_default.setToolTip(
            "Adds VerdiClip to Open with, opens Windows Settings, and shows "
            "which image types still need you to pick VerdiClip there."
        )
        self._make_default.clicked.connect(self._request_default)
        windows = QGroupBox("Windows")
        windows_layout = QVBoxLayout(windows)
        for box in (self._run_at_login, self._start_menu, self._open_with):
            windows_layout.addWidget(box)
        windows_layout.addLayout(self._left_aligned(self._make_default))

        self._check_updates.setToolTip(
            "A minute after VerdiClip starts, then every 6 hours."
        )
        self._install_updates.setToolTip(
            "VerdiClip restarts to install the update, then says how it went."
        )
        self._check_updates.toggled.connect(self._install_updates.setEnabled)
        updates = QGroupBox("Updates")
        updates_layout = QVBoxLayout(updates)
        updates_layout.addWidget(self._check_updates)
        updates_layout.addLayout(self._indented(self._install_updates))

        self._automation.setToolTip(
            "Only programs running as your Windows user can connect. "
            "They see open images, including unsaved changes."
        )
        self._install_skill.setToolTip(
            "Teach AI coding agents such as Claude Code, Codex or GitHub "
            "Copilot to use the verdiclip ctl command."
        )
        self._install_skill.clicked.connect(self.show_skill_dialog)
        automation = QGroupBox("Command line")
        automation_layout = QVBoxLayout(automation)
        automation_layout.addWidget(self._automation)
        automation_layout.addLayout(self._left_aligned(self._install_skill))

        return self._stack(appearance, windows, updates, automation)

    @staticmethod
    def _left_aligned(widget: QWidget) -> QHBoxLayout:
        """Return a row holding ``widget`` at its natural width, on the left."""
        row = QHBoxLayout()
        row.addWidget(widget)
        row.addStretch(1)
        return row

    @staticmethod
    def _indented(widget: QWidget) -> QHBoxLayout:
        """Return a row that indents ``widget`` under the option it depends on."""
        row = QHBoxLayout()
        row.addSpacing(20)
        row.addWidget(widget, 1)
        return row

    def _hotkey_tab(self) -> QWidget:
        """Return the Hotkeys tab with live validation."""
        help_text = QLabel(
            "Type a combination such as Ctrl+Shift+PrtSc, or click Record "
            "and press it. Leave empty to disable."
        )
        help_text.setWordWrap(True)
        set_role(help_text, "muted")
        card, form = self._card("")
        for name, label in HOTKEY_FIELDS:
            field = HotkeyField(capture=self._key_capture)
            status = QLabel()
            field.edit.textChanged.connect(self._validate)
            field.recording_changed.connect(self._on_recording)
            self._hotkey_fields[name] = field
            self._hotkeys[name] = field.edit
            self._hotkey_status[name] = status
            field.setToolTip(HOTKEY_TIPS[name])
            row = QHBoxLayout()
            row.setSpacing(ROW_SPACING)
            row.addWidget(field, 1)
            row.addWidget(status)
            form.addRow(label, row)
            form.labelForField(row).setToolTip(HOTKEY_TIPS[name])
        return self._stack(help_text, card)

    def _output_tab(self) -> QWidget:
        """Return the Output tab."""
        folder_row = self._folder_row(self._folder, "Output folder")
        for fmt in ImageFormat:
            self._format.addItem(fmt.value.upper(), fmt.value)
        self._quality.setRange(1, 100)
        self._quality.setSuffix(" %")
        self._pattern.textChanged.connect(self._validate)
        self._format.currentIndexChanged.connect(self._validate)
        self._format.currentIndexChanged.connect(self._update_quality)
        self._folder.setToolTip(
            "Where screenshots are saved, including Ctrl+S on a screenshot "
            "that has no file yet. Created if missing."
        )
        self._pattern.setToolTip(FILENAME_TIP)
        self._pattern.setPlaceholderText("{date}_{time}_{title}")
        self._quality.setToolTip("Higher looks better and makes larger files.")
        files, form = self._card("Files")
        form.addRow("Folder", folder_row)
        form.addRow("File name", self._pattern)
        form.labelForField(self._pattern).setToolTip(FILENAME_TIP)
        form.addRow("", self._pattern_preview)
        form.addRow("", self._pattern_tokens)
        form.addRow("Format", self._format)
        form.addRow("JPEG quality", self._quality)
        return self._stack(files, self._metadata_group())

    def _folder_row(self, field: QLineEdit, title: str) -> QHBoxLayout:
        """Return ``field`` with a button that picks a folder for it."""
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: self._browse(field, title))
        row = QHBoxLayout()
        row.setSpacing(ROW_SPACING)
        row.addWidget(field, 1)
        row.addWidget(browse)
        return row

    def _recording_tab(self) -> QWidget:
        """Return the Recording tab."""
        self._record_system.setToolTip(
            "Everything the speakers or headphones play. You can also change "
            "this on the bar that shows before each recording."
        )
        self._record_microphone.setToolTip(
            "The Windows default microphone. You can also change this on the "
            "bar that shows before each recording."
        )
        for fmt, label in VIDEO_FORMAT_LABELS.items():
            self._record_format.addItem(label, fmt.value)
        self._record_format.setToolTip(
            "MP4 plays nearly everywhere. WebM suits web pages. MKV is for "
            "video editors that prefer it."
        )
        for rate in FRAME_RATES:
            self._record_rate.addItem(f"{rate} frames per second", rate)
        self._record_rate.setToolTip("Higher looks smoother and makes larger files.")
        self._record_folder.setToolTip(
            "Where recordings are saved. Created if missing. Files are named as "
            "set on the Output tab."
        )
        sound, sound_form = self._card("Sound")
        sound_form.addRow(self._record_system)
        sound_form.addRow(self._record_microphone)
        picture, picture_form = self._card("Picture")
        picture_form.addRow(self._record_pointer)
        picture_form.addRow("Frame rate", self._record_rate)
        files, form = self._card("Files")
        form.addRow("Folder", self._folder_row(self._record_folder, "Recordings"))
        form.addRow("Format", self._record_format)
        form.addRow(self._record_open)
        return self._stack(sound, picture, files)

    def _metadata_group(self) -> QGroupBox:
        """Return the group that chooses what saved files record."""
        self._embed_metadata.setToolTip(METADATA_TIP)
        self._metadata_title.setToolTip(METADATA_TITLE_TIP)
        self._metadata_computer.setToolTip(METADATA_COMPUTER_TIP)
        self._metadata_author.setToolTip(METADATA_AUTHOR_TIP)
        self._metadata_author.setPlaceholderText("None")
        self._metadata_copyright.setToolTip(METADATA_COPYRIGHT_TIP)
        self._metadata_copyright.setPlaceholderText("None")
        extras_label = QLabel(
            "Also record (these can identify you or what was on screen):"
        )
        extras = self._metadata_extras
        extras_form = QFormLayout(extras)
        extras_form.setContentsMargins(20, 0, 0, 0)
        extras_form.addRow(extras_label)
        extras_form.addRow(self._metadata_title)
        extras_form.addRow(self._metadata_computer)
        extras_form.addRow("Author", self._metadata_author)
        extras_form.labelForField(self._metadata_author).setToolTip(METADATA_AUTHOR_TIP)
        extras_form.addRow("Copyright", self._metadata_copyright)
        extras_form.labelForField(self._metadata_copyright).setToolTip(
            METADATA_COPYRIGHT_TIP
        )
        extras_form.setVerticalSpacing(ROW_SPACING)
        extras_form.setHorizontalSpacing(16)
        self._embed_metadata.toggled.connect(extras.setEnabled)
        note = QLabel(
            "Applies to PNG and JPEG files. Copies to the clipboard never "
            "include metadata. Hover for details."
        )
        note.setWordWrap(True)
        set_role(note, "muted")
        note.setToolTip(METADATA_TIP)
        group = QGroupBox("Metadata in saved files")
        group_layout = QVBoxLayout(group)
        group_layout.addWidget(self._embed_metadata)
        group_layout.addWidget(extras)
        group_layout.addWidget(note)
        return group

    @property
    def metadata_extras(self) -> QWidget:
        """Return the opt-in metadata fields' container (for tests)."""
        return self._metadata_extras

    def _update_quality(self) -> None:
        """Enable JPEG quality only while JPEG is the format."""
        self._quality.setEnabled(self._format.currentData() == ImageFormat.JPG.value)

    @staticmethod
    def _delay_box() -> QSpinBox:
        """Return the field for how long a delayed capture waits."""
        box = QSpinBox()
        box.setAccessibleName("Delayed capture waits for")
        box.setRange(1, MAX_DELAY_SECONDS)
        box.setSuffix(" s")
        box.setToolTip(
            "How long the Delayed capture hotkey waits. The tray menu also "
            "offers 3, 5 and 10 seconds."
        )
        return box

    @staticmethod
    def _touch_box() -> QComboBox:
        """Return the chooser for controls sized for a finger."""
        box = QComboBox()
        box.setAccessibleName("Large touch controls")
        box.setToolTip(
            "Automatic: large when a capture made by touch opens the window."
            " Windows already open keep their size."
        )
        for size, label in TOUCH_LABELS.items():
            box.addItem(label, size.value)
        return box

    def _editor_tab(self) -> QWidget:
        """Return the Editor tab."""
        self._width.setRange(1, 60)
        self._width.setDecimals(0)
        self._font_size.setRange(6, 200)
        help_text = QLabel(EDITOR_HELP)
        help_text.setWordWrap(True)
        set_role(help_text, "muted")
        style, form = self._card("New annotations")
        form.addRow(help_text)
        form.addRow("Color", self._stroke)
        form.addRow("Line width", self._width)
        form.addRow("Font", self._font)
        form.addRow("Font size", self._font_size)
        touch, touch_form = self._card("Touch")
        touch_form.addRow("Large touch controls", self._touch_controls)
        opening = QGroupBox("Opening")
        QVBoxLayout(opening).addWidget(self._allow_duplicates)
        closing = QGroupBox("Closing")
        closing_layout = QVBoxLayout(closing)
        closing_layout.addWidget(self._confirm_close)
        closing_layout.addWidget(self._keep_empty)
        return self._stack(style, touch, opening, closing)

    # Behavior

    def _load(self, settings: Settings) -> None:
        """Fill the controls from ``settings``."""
        self._open_editor.setChecked(settings.capture.open_editor)
        self._copy.setChecked(settings.capture.copy_to_clipboard)
        self._save.setChecked(settings.capture.save_to_file)
        self._theme.setCurrentIndex(
            self._theme.findData(settings.appearance.theme.value)
        )
        self._magnifier.setChecked(settings.capture.show_magnifier)
        self._notify.setChecked(settings.capture.notify_on_delivery)
        self._delay.setValue(settings.capture.delay_seconds)
        self._destination.setCurrentIndex(
            self._destination.findData(settings.capture.destination.value)
        )
        self._load_gestures(settings.universal_capture)
        for name, edit in self._hotkeys.items():
            text = getattr(settings.hotkeys, name)
            edit.setText(self._display_hotkey(text))
        self._folder.setText(str(settings.output.directory))
        self._pattern.setText(settings.output.filename_pattern)
        self._format.setCurrentIndex(
            self._format.findData(settings.output.image_format.value)
        )
        self._quality.setValue(settings.output.jpeg_quality)
        self._update_quality()
        self._embed_metadata.setChecked(settings.output.embed_metadata)
        self._metadata_title.setChecked(settings.output.metadata_window_title)
        self._metadata_computer.setChecked(settings.output.metadata_computer_name)
        self._metadata_author.setText(settings.output.metadata_author)
        self._metadata_copyright.setText(settings.output.metadata_copyright)
        self._metadata_extras.setEnabled(settings.output.embed_metadata)
        recording = settings.recording
        self._record_system.setChecked(recording.system_audio)
        self._record_microphone.setChecked(recording.microphone)
        self._record_pointer.setChecked(recording.show_pointer)
        self._record_open.setChecked(recording.open_editor)
        self._record_folder.setText(str(recording.directory))
        self._record_format.setCurrentIndex(
            self._record_format.findData(recording.video_format.value)
        )
        self._record_rate.setCurrentIndex(
            self._record_rate.findData(recording.frames_per_second)
        )
        self._stroke.set_color(settings.editor.stroke_color)
        self._width.setValue(settings.editor.stroke_width)
        self._font.setCurrentFont(QFont(settings.editor.font_family))
        self._font_size.setValue(settings.editor.font_size)
        self._confirm_close.setChecked(settings.editor.confirm_unsaved_close)
        self._keep_empty.setChecked(settings.editor.keep_window_open_when_empty)
        self._allow_duplicates.setChecked(settings.editor.allow_duplicate_files)
        self._touch_controls.setCurrentIndex(
            self._touch_controls.findData(settings.editor.touch_controls.value)
        )
        self._run_at_login.setChecked(settings.startup.run_at_login)
        self._open_with.setChecked(settings.integration.open_with)
        self._start_menu.setChecked(settings.integration.start_menu)
        self._automation.setChecked(settings.integration.automation)
        self._check_updates.setChecked(settings.updates.check)
        self._install_updates.setChecked(settings.updates.install)
        self._install_updates.setEnabled(settings.updates.check)

    def _watch_changes(self) -> None:
        """Keep Apply up to date with every field."""
        changes = [self._stroke.color_chosen]
        changes += [box.toggled for box in self.findChildren(QCheckBox)]
        changes += [box.currentIndexChanged for box in self.findChildren(QComboBox)]
        changes += [edit.textChanged for edit in self.findChildren(QLineEdit)]
        changes += [
            box.valueChanged for box in (self._quality, self._font_size, self._delay)
        ]
        changes.append(self._width.valueChanged)
        for signal in changes:
            signal.connect(self._update_apply)
        self._watching = True
        self._update_apply()

    def _update_apply(self) -> None:
        """Offer Apply only for valid changes that aren't in effect yet."""
        if not self._watching:
            return  # The fields are still being filled in
        changed = self.ok_enabled() and self.result_settings() != self._in_effect
        self.apply_button.setEnabled(changed)

    def _cancel_recordings(self) -> None:
        """Stop every hotkey recording, keeping the values from before it."""
        for field in self._hotkey_fields.values():
            field.cancel_recording()

    def _on_recording(self, on: bool) -> None:  # noqa: FBT001 - Qt signal
        """Record one field at a time and tell the app to pause hotkeys."""
        if on:
            for field in self._hotkey_fields.values():
                if field is not self.sender():
                    field.cancel_recording()
        else:
            self._validate()
        recording = any(f.recording for f in self._hotkey_fields.values())
        self.hotkey_recording_changed.emit(recording)

    def _request_default(self) -> None:
        """Turn on Open with and ask the app to open the default-apps page."""
        self._open_with.setChecked(True)
        self.make_default_requested.emit()
        if self._in_effect is not None:
            # The app turns this one option on right away
            integration = replace(self._in_effect.integration, open_with=True)
            self._in_effect = replace(self._in_effect, integration=integration)
        self._update_apply()

    def _validate(self) -> None:
        """Show per-field problems and enable OK only when all fields are valid."""
        valid = True
        seen: dict[str, str] = {}
        for name, edit in self._hotkeys.items():
            status = self._hotkey_status[name]
            if self._hotkey_fields[name].recording:
                # The field shows what's held so far; judge it once recorded,
                # and keep OK off so a cancel can't accept an invalid value
                status.setText("")
                valid = False
                continue
            try:
                canonical = self._canonical_hotkey(edit.text())
            except HotkeyError as err:
                status.setText(str(err))
                set_role(status, "error")
                valid = False
                continue
            if canonical and canonical in seen:
                status.setText(f"Also used by {seen[canonical]}")
                set_role(status, "error")
                valid = False
                continue
            seen[canonical] = dict(HOTKEY_FIELDS)[name]
            status.setText("Valid" if canonical else "Off")
            set_role(status, "muted")
        valid = self._validate_pattern() and valid
        valid = self._validate_actions() and valid
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
        self._update_apply()

    def _validate_actions(self) -> bool:
        """Require at least one after-capture action."""
        chosen = any(b.isChecked() for b in (self._open_editor, self._copy, self._save))
        self._after_status.setText("" if chosen else "Choose at least one action.")
        self._after_status.setVisible(not chosen)
        set_role(self._after_status, "error")
        return chosen

    def _validate_pattern(self) -> bool:
        """Preview the filename pattern; return False if it is invalid."""
        try:
            pattern = FilenamePattern(self._pattern.text())
        except ValueError as err:
            self._pattern_preview.setText(str(err))
            set_role(self._pattern_preview, "error")
            return False
        fmt = ImageFormat(self._format.currentData() or ImageFormat.PNG.value)
        example = pattern.resolve(
            Path(), fmt, moment=datetime.now().astimezone(), title="Notepad"
        )
        self._pattern_preview.setText(f"Example: {example.name}")
        set_role(self._pattern_preview, "muted")
        return True

    def _browse(self, field: QLineEdit, title: str) -> None:
        """Choose a folder for ``field``."""
        chosen = QFileDialog.getExistingDirectory(self, title, field.text())
        if chosen:
            field.setText(chosen)

    @staticmethod
    def _canonical_hotkey(text: str) -> str:
        """Return the canonical form of ``text`` ("" when empty)."""
        return str(Hotkey.parse(text)) if text.strip() else ""

    @staticmethod
    def _display_hotkey(text: str) -> str:
        """Return a friendly form of a stored hotkey."""
        try:
            return Hotkey.parse(text).display_text if text.strip() else ""
        except HotkeyError:
            return text
