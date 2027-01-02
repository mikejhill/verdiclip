"""System tray icon and menu."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from verdiclip import APP_NAME, VERSION
from verdiclip.editor.icons import IconFactory

# Entries whose icon goes by another name
ICONS: Final = {"copy_scroll_error": "copy_image"}
CHECK_UPDATES_LABEL: Final = "Check for updates"
UNIVERSAL_TIP: Final = (
    "Drag for an area, click for a window. Hold Ctrl, Alt or Shift as you "
    "finish to scroll, or to send to the clipboard or a file without the "
    "editor (Settings > Modifiers)."
)


@dataclass(frozen=True, slots=True)
class TrayCommands:
    """Callbacks the tray menu triggers."""

    capture_region: Callable[[], None]
    capture_window: Callable[[], None]
    capture_fullscreen: Callable[[], None]
    repeat_last: Callable[[], None]
    new_window: Callable[[], object]
    open_image: Callable[[], None]
    open_folder: Callable[[], None]
    settings: Callable[[], None]
    about: Callable[[], None]
    exit: Callable[[], None]
    update: Callable[[], None] | None = None  # None: no update entry
    capture_scrolling: Callable[[], None] | None = None
    copy_scroll_error: Callable[[], None] | None = None
    record: Callable[[], None] | None = None  # Start, or stop a running recording


class TrayIcon(QSystemTrayIcon):
    """Tray icon: click for universal capture, double-click for the screenshots folder.

    A click waits out the double-click interval before capturing, so the
    capture overlay doesn't swallow the second click of a double-click.
    """

    def __init__(
        self, icon: QIcon, commands: TrayCommands, parent: QWidget | None = None
    ) -> None:
        super().__init__(icon, parent)
        self._commands = commands
        self._menu = QMenu()
        self._menu.setToolTipsVisible(True)
        # Windows may have switched modes since the menu was last open
        self._menu.aboutToShow.connect(self.refresh_icons)
        self._actions: dict[str, QAction] = {}
        self._hotkey_labels: Mapping[str, str] = {}
        self._update_label = CHECK_UPDATES_LABEL
        self._update_checking = False
        self._scroll_active = False
        self._has_scroll_error = False
        self._recording = False
        self._click = QTimer(self)
        self._click.setSingleShot(True)
        self._click.timeout.connect(self._on_click)
        self.setToolTip(f"{APP_NAME} {VERSION} — click to capture")
        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.rebuild_menu({})

    def refresh_icons(self) -> None:
        """Draw the menu's icons in the current theme's ink."""
        icons = IconFactory(self._menu.palette().text().color())
        for name, action in self._actions.items():
            action.setIcon(icons.action(ICONS.get(name, name)))

    @property
    def menu(self) -> QMenu:
        """Return the context menu."""
        return self._menu

    def action(self, name: str) -> QAction:
        """Return the named menu action."""
        return self._actions[name]

    def set_update_label(self, text: str) -> None:
        """Name the update entry: check, or install a release found (UX-TRY-11)."""
        self._update_label = text
        self.rebuild_menu(self._hotkey_labels)

    def set_update_checking(self, *, checking: bool) -> None:
        """Disable duplicate manual checks and expose progress in the menu."""
        self._update_checking = checking
        self.rebuild_menu(self._hotkey_labels)

    def set_scrolling_state(self, active: bool, cancelling: bool) -> None:  # noqa: FBT001 - Qt signal slot
        """Keep cancellation discoverable until the helper retires (UX-CAP-21)."""
        self._scroll_active = active
        self.setToolTip(
            "Stopping scrolling capture…"
            if active and cancelling
            else "Scrolling capture… Esc stops"
            if active
            else f"{APP_NAME} {VERSION} — click to capture"
        )
        self.rebuild_menu(self._hotkey_labels)

    def set_recording(self, *, on: bool) -> None:
        """Offer to stop the recording that is running (UX-REC-05)."""
        if on == self._recording:
            return
        self._recording = on
        self.setToolTip(
            "Recording the screen…"
            if on
            else f"{APP_NAME} {VERSION} — click to capture"
        )
        self.rebuild_menu(self._hotkey_labels)

    def set_scroll_error_available(self) -> None:
        """Keep the latest failure copyable after the capture popup is hidden."""
        self._has_scroll_error = True
        self.rebuild_menu(self._hotkey_labels)

    def rebuild_menu(self, hotkey_labels: Mapping[str, str]) -> None:
        """Rebuild the menu, showing each capture's hotkey (UX-TRY-03)."""
        c = self._commands
        self._hotkey_labels = dict(hotkey_labels)
        self._menu.clear()
        self._actions.clear()
        check = c.update
        label = (
            "Checking for updates..." if self._update_checking else self._update_label
        )
        update = [("update", label, check)] if check is not None else []
        scrolling = (
            [
                (
                    "scrolling",
                    "Cancel scrolling capture"
                    if self._scroll_active
                    else "Capture scrolling area",
                    c.capture_scrolling,
                )
            ]
            if c.capture_scrolling is not None
            else []
        )
        recording = (
            [
                (
                    "recording",
                    "Stop recording" if self._recording else "Record screen",
                    c.record,
                )
            ]
            if c.record is not None
            else []
        )
        entries: list[tuple[str, str, Callable[[], object]] | None] = [
            ("region", "Universal capture", c.capture_region),
            ("window", "Capture active window", c.capture_window),
            ("fullscreen", "Capture full screen", c.capture_fullscreen),
            ("repeat", "Repeat last capture", c.repeat_last),
            *scrolling,
            *(
                [
                    (
                        "copy_scroll_error",
                        "Copy last scrolling error",
                        c.copy_scroll_error,
                    )
                ]
                if c.copy_scroll_error is not None and self._has_scroll_error
                else []
            ),
            *recording,
            None,
            ("new_window", "New editor window", c.new_window),
            ("open", "Open image…", c.open_image),
            ("folder", "Open screenshots folder", c.open_folder),
            None,
            ("settings", "Settings…", c.settings),
            *update,
            ("about", f"About {APP_NAME}", c.about),
            ("exit", "Exit", c.exit),
        ]
        for entry in entries:
            if entry is None:
                self._menu.addSeparator()
                continue
            name, text, callback = entry
            label = hotkey_labels.get(name, "")
            action = self._menu.addAction(f"{text}\t{label}" if label else text)
            action.triggered.connect(lambda _=False, cb=callback: cb())
            self._actions[name] = action
            if name == "region":
                action.setToolTip(UNIVERSAL_TIP)
            if name == "update":
                action.setEnabled(not self._update_checking)
        self.refresh_icons()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Universal capture on click; the folder on double-click (UX-TRY-02)."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._click.start(QApplication.doubleClickInterval())
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._click.stop()
            self._commands.open_folder()

    def _on_click(self) -> None:
        """Start universal capture once a click turned out not to be a double-click."""
        self._commands.capture_region()
