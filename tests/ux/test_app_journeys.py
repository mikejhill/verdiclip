"""App journeys: hotkeys and tray through capture to the after-capture action."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import override

import pytest
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QPoint,
    QProcess,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QWidget,
)
from pytestqt.qtbot import QtBot
from scripts.owned_modal import run_owned_modal
from tests.platform.test_associations import FakeAssociationBackend
from tests.platform.test_launcher import GUI, write_pe
from tests.platform.test_shortcuts import FakeShortcutBackend
from tests.update.test_service import FakeFeed, Spawns, write_result
from tests.ux.conftest import Stopwatch
from tests.ux.test_capture_journeys import (
    CaptureOf,
    FakeDesktop,
    FakeWindow,
    FakeWindows,
    Overlay,
)

from verdiclip import APP_NAME, DOCS_URL, VERSION
from verdiclip.__main__ import Application
from verdiclip.automation.handlers import AutomationHandlers
from verdiclip.automation.preview import PreviewFolder
from verdiclip.automation.protocol import ErrorCode, Request, Response
from verdiclip.automation.server import ControlServer
from verdiclip.capture.gestures import ClickOutput
from verdiclip.capture.grabber import ScreenSource
from verdiclip.capture.models import Capture, CaptureMode
from verdiclip.capture.overlay import SelectionOverlay
from verdiclip.capture.service import WindowSource
from verdiclip.document.commands import SetCrop
from verdiclip.document.style import Color
from verdiclip.editor import style_bar
from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.session import ToolId
from verdiclip.editor.style_bar import ColorButton
from verdiclip.editor.window import EditorWindow
from verdiclip.editor.workspace import Workspace
from verdiclip.exceptions import UpdateError
from verdiclip.geometry import Rect
from verdiclip.platform.associations import (
    DEFAULT_APPS_URI,
    EXTENSIONS,
    PROG_ID,
    FileAssociations,
)
from verdiclip.platform.hotkeys import Hotkey, HotkeyService
from verdiclip.platform.launcher import LaunchCommand
from verdiclip.platform.shortcuts import Shortcut, ShortcutRegistration
from verdiclip.platform.startup import StartupRegistration
from verdiclip.recording.models import RecordingDevices
from verdiclip.settings import (
    CaptureSettings,
    IntegrationSettings,
    Settings,
    SettingsStore,
    StartupSettings,
    Theme,
    UpdateSettings,
)
from verdiclip.shell import controller as controller_module
from verdiclip.shell.controller import AppController, ShellIntegration
from verdiclip.shell.default_app_dialog import (
    ALL_DONE_TEXT,
    DONE_TEXT,
    PENDING_TEXT,
)
from verdiclip.shell.instance import NEW_WINDOW_ARGUMENT, SingleInstance
from verdiclip.shell.settings_dialog import SettingsDialog
from verdiclip.shell.tray import TrayIcon
from verdiclip.update.install import (
    Installation,
    InstallKind,
    UpdatePlan,
    UpdatePlanner,
)
from verdiclip.update.service import UpdateLauncher, Updater
from verdiclip.video.player import PlaybackDevices

pytestmark = pytest.mark.ux


def _measured(
    operation: Callable[..., object], samples: list[float]
) -> Callable[..., object]:
    """Observe one unchanged constructor call without prewarming or subtraction."""

    def invoke(*args: object, **kwargs: object) -> object:
        phase_clock = Stopwatch()
        try:
            return operation(*args, **kwargs)
        finally:
            samples.append(phase_clock.elapsed_ms)

    return invoke


@dataclass(slots=True)
class FakeHotkeys:
    """RegisterHotKey stand-in; ``taken`` keys belong to another program."""

    taken: set[str] = field(default_factory=set)
    active: dict[int, tuple[int, int]] = field(default_factory=dict)

    def register(self, hwnd: int, hotkey_id: int, modifiers: int, vk: int) -> bool:
        """Register unless the combination is taken."""
        del hwnd
        for text in self.taken:
            hotkey = Hotkey.parse(text)
            if (hotkey.win32_modifiers, hotkey.virtual_key) == (modifiers, vk):
                return False
        self.active[hotkey_id] = (modifiers, vk)
        return True

    def unregister(self, hwnd: int, hotkey_id: int) -> bool:
        """Release a registration."""
        del hwnd
        return self.active.pop(hotkey_id, None) is not None


@dataclass(slots=True)
class FakeRegistry:
    """The legacy Run key."""

    values: dict[str, str] = field(default_factory=dict)

    def read_value(self, name: str) -> str | None:
        """Return a value."""
        return self.values.get(name)

    def write_value(self, name: str, value: str) -> None:
        """Store a value."""
        self.values[name] = value

    def delete_value(self, name: str) -> None:
        """Remove a value."""
        self.values.pop(name, None)


@dataclass(frozen=True, slots=True)
class ShortcutFolders:
    """Stand-ins for the user's Startup and Start menu Programs folders."""

    startup: Path
    programs: Path


class BlockedWindows(QObject):
    """Record windows that a modal dialog blocks from input."""

    def __init__(self) -> None:
        super().__init__()
        self.overlays = 0
        self.editors: list[EditorWindow] = []

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Record WindowBlocked events sent to an overlay or an editor."""
        if event.type() == QEvent.Type.WindowBlocked:
            if isinstance(watched, SelectionOverlay):
                self.overlays += 1
            elif isinstance(watched, EditorWindow):
                self.editors.append(watched)
        return False


@dataclass(slots=True)
class App:
    """A controller over fakes, plus handles to the fakes."""

    controller: AppController
    hotkeys: HotkeyService
    os_hotkeys: FakeHotkeys
    registry: FakeRegistry
    store: SettingsStore
    associations: FakeAssociationBackend
    links: FakeShortcutBackend
    folders: ShortcutFolders

    @property
    def startup_shortcut(self) -> Path:
        """Return where the Startup-folder shortcut goes."""
        return self.folders.startup / "VerdiClip.lnk"

    @property
    def start_menu_shortcut(self) -> Path:
        """Return where the Start menu shortcut goes."""
        return self.folders.programs / "VerdiClip.lnk"

    def press_hotkey(self, action: str) -> None:
        """Simulate Windows delivering WM_HOTKEY for ``action``."""
        hotkey = self.hotkeys.registered[action]
        for hotkey_id, combo in self.os_hotkeys.active.items():
            if combo == (hotkey.win32_modifiers, hotkey.virtual_key):
                self.hotkeys.handle_hotkey_message(hotkey_id)
                QApplication.processEvents()  # Return from native dispatch first.
                return
        msg = f"{action} is not registered"
        raise AssertionError(msg)


PYTHONW = Path("C:/Python/pythonw.exe")

type AppFactory = Callable[..., App]


@pytest.fixture
def make_app(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[AppFactory]:
    """Return a factory for a started app with the given settings."""
    created: list[App] = []
    # Launcher choice depends on the host's Python; its own tests cover it
    monkeypatch.setattr(
        controller_module,
        "tray_launch",
        lambda *_args: LaunchCommand(PYTHONW, "-m verdiclip"),
    )
    # A warm-up firing mid-journey would skew timings and window counts;
    # TestWarmUp checks it directly
    monkeypatch.setattr(controller_module, "warm_up", lambda *_args: None)

    def factory(  # noqa: PLR0913 - explicit owned screen/window boundaries
        settings: Settings | None = None,
        taken: set[str] | None = None,
        links: FakeShortcutBackend | None = None,
        updater: Updater | None = None,
        screens: ScreenSource | None = None,
        *,
        windows: WindowSource | None = None,
        recording: RecordingDevices | None = None,
        playback: PlaybackDevices | None = None,
    ) -> App:
        store = SettingsStore(tmp_path / "settings.json")
        base = settings or Settings()
        store.save(
            replace(
                base,
                output=replace(base.output, directory=tmp_path / "out"),
                recording=replace(base.recording, directory=tmp_path / "videos"),
            )
        )
        os_hotkeys = FakeHotkeys(taken=taken or set())
        hotkeys = HotkeyService(os_hotkeys)
        registry = FakeRegistry()
        default_windows = FakeWindows(
            [FakeWindow("Notepad", Rect(10, 10, 300, 200), 1)]
        )
        default_windows.active = default_windows.windows[0]
        window_source = windows if windows is not None else default_windows
        associations = FakeAssociationBackend()
        links = links if links is not None else FakeShortcutBackend()
        folders = ShortcutFolders(tmp_path / "Startup", tmp_path / "Programs")
        controller = AppController(
            store,
            screens if screens is not None else FakeDesktop(),
            window_source,
            hotkeys,
            ShellIntegration(
                StartupRegistration(
                    ShortcutRegistration(folders.startup, links), registry
                ),
                FileAssociations(associations),
                ShortcutRegistration(folders.programs, links),
                updater=updater,
                recording=recording,
                playback=playback,
            ),
        )
        controller.start()
        app = App(
            controller,
            hotkeys,
            os_hotkeys,
            registry,
            store,
            associations,
            links,
            folders,
        )
        created.append(app)
        return app

    yield factory
    for app in created:
        for record in app.controller.workspace.documents:
            record.session.history.mark_delivered()
        for editor in app.controller.editors:
            editor.close()
        statuses = [
            status
            for status in (
                app.controller._update_status,
                app.controller._scroll_status,
            )
            if status is not None
        ]
        if not statuses:
            app.controller.shutdown()
        else:
            # Shutdown schedules deletion. Finish only this fixture-owned widget's
            # deferred disposal before a following journey acquires input.
            with qtbot.waitSignals([status.destroyed for status in statuses]):
                app.controller.shutdown()
                for status in statuses:
                    QCoreApplication.sendPostedEvents(
                        status, QEvent.Type.DeferredDelete
                    )
    qtbot.wait(0)  # Let closed editors process their deferred deletes


class TestAfterCapture:
    """What happens when a capture finishes."""

    def test_hotkey_opens_focused_editor_with_select_tool(
        self, make_app: AppFactory, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """By default a capture opens an editor quickly, Select tool active.

        UX-CAP-11.
        """
        font_milliseconds: list[float] = []
        editor_milliseconds: list[float] = []
        spin_milliseconds: list[float] = []

        # Observe the same constructors once; never prewarm or subtract time.
        monkeypatch.setattr(
            style_bar,
            "QFontComboBox",
            _measured(style_bar.QFontComboBox, font_milliseconds),
        )
        monkeypatch.setattr(
            EditorWindow,
            "__init__",
            _measured(EditorWindow.__init__, editor_milliseconds),
        )
        monkeypatch.setattr(
            style_bar, "QSpinBox", _measured(style_bar.QSpinBox, spin_milliseconds)
        )
        app = make_app()
        clock = Stopwatch()

        app.press_hotkey("fullscreen")
        dispatch_ms = clock.elapsed_ms

        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor_ready_ms = clock.elapsed_ms
        editor: EditorWindow = app.controller.editors[0]
        qtbot.waitExposed(editor)
        elapsed = clock.elapsed_ms
        assert elapsed < 300, (
            f"Capture-to-editor {elapsed:.3f} ms; "
            f"dispatch returned at {dispatch_ms:.3f} ms; "
            f"editor list ready at {editor_ready_ms:.3f} ms; "
            f"EditorWindow constructor milliseconds: {editor_milliseconds!r}; "
            f"StyleBar QSpinBox constructor milliseconds: {spin_milliseconds!r}; "
            f"QFontComboBox constructor milliseconds: {font_milliseconds!r}"
        )
        assert editor.action("tool_select").isChecked()

    def test_initial_editor_show_failure_retains_capture_and_recovery(
        self,
        make_app: AppFactory,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Initial presentation failure preserves work without copying twice."""
        settings = Settings()
        app = make_app(
            replace(settings, capture=replace(settings.capture, copy_to_clipboard=True))
        )
        copies: list[QImage] = []
        monkeypatch.setattr(
            controller_module.ImageDelivery,
            "copy",
            lambda _self, image: copies.append(image),
        )
        original = EditorWindow.show

        def fail_show(_self: EditorWindow) -> None:
            raise RuntimeError("owned presentation failure")

        monkeypatch.setattr(EditorWindow, "show", fail_show)
        app.press_hotkey("fullscreen")
        records = app.controller.workspace.documents
        assert len(records) == 1
        assert "Screenshot not shown" in caplog.text
        monkeypatch.setattr(EditorWindow, "show", original)
        app.controller._on_message_clicked()
        assert app.controller.workspace.documents == records
        assert len(app.controller.editors) == 1
        assert app.controller.editors[0].isVisible()
        assert len(copies) == 1

    def test_clipboard_action_copies_without_window(
        self, make_app: AppFactory, qtbot: QtBot, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Clipboard mode copies the image and opens nothing.

        UX-CAP-12.
        """
        caplog.set_level(logging.INFO)
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(
                    settings.capture, open_editor=False, copy_to_clipboard=True
                ),
            )
        )
        QGuiApplication.clipboard().clear()

        app.press_hotkey("window")

        qtbot.waitUntil(lambda: not QGuiApplication.clipboard().image().isNull())
        assert QGuiApplication.clipboard().image().width() == 300
        assert app.controller.editors == ()
        assert "Copied to clipboard" in caplog.text

    def test_editor_only_modifier_overrides_clipboard_settings(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """A modifier set to "Editor only" opens the editor and copies nothing."""
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(
                    settings.capture, open_editor=False, copy_to_clipboard=True
                ),
            )
        )
        QGuiApplication.clipboard().clear()
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(0x336699)
        app.controller.capture.captured.emit(
            Capture(
                image=image,
                mode=CaptureMode.REGION,
                area=Rect(0, 0, 40, 30),
                title="Screenshot",
                taken_at=datetime.now().astimezone(),
                output=ClickOutput.EDITOR,
            )
        )
        qtbot.waitUntil(lambda: len(app.controller.workspace.documents) == 1)
        assert QGuiApplication.clipboard().image().isNull()

    def test_file_action_saves_with_pattern(
        self, make_app: AppFactory, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-CAP-13: after-capture "file" saves into the folder and says where."""
        caplog.set_level(logging.INFO)
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(settings.capture, open_editor=False, save_to_file=True),
            )
        )

        app.press_hotkey("window")

        saved = list((tmp_path / "out").glob("*.png"))
        assert len(saved) == 1
        assert saved[0].stem.endswith("_Notepad")
        assert str(saved[0]) in caplog.text
        assert app.controller.editors == ()

    @pytest.mark.parametrize("title", [False, True], ids=["default", "opt-in"])
    def test_saved_capture_records_metadata_the_settings_allow(
        self, make_app: AppFactory, tmp_path: Path, *, title: bool
    ) -> None:
        """Auto-saved files get the capture time; the title only when opted in."""
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(settings.capture, open_editor=False, save_to_file=True),
                output=replace(
                    settings.output,
                    directory=tmp_path / "out",
                    metadata_window_title=title,
                ),
            )
        )

        app.press_hotkey("window")

        data = next((tmp_path / "out").glob("*.png")).read_bytes()
        assert b"<xmp:CreatorTool>VerdiClip " in data
        assert b"<exif:DateTimeOriginal>" in data
        assert (b"<dc:title>" in data) is title

    @pytest.mark.parametrize(
        ("area", "expected"),
        [
            pytest.param(Rect(20, 20, 50, 40), b"Notepad", id="inside-one-window"),
            pytest.param(Rect(5, 5, 100, 100), None, id="spans-the-desktop"),
        ],
    )
    def test_area_inside_a_window_records_its_title(
        self,
        make_app: AppFactory,
        tmp_path: Path,
        qtbot: QtBot,
        area: Rect,
        expected: bytes | None,
    ) -> None:
        """A dragged area inside one window records that window's title.

        The file name and tab keep "Screenshot".
        """
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(settings.capture, open_editor=False, save_to_file=True),
                output=replace(settings.output, metadata_window_title=True),
            )
        )

        app.press_hotkey("region")
        qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))
        app.controller.capture.overlays[0].region_chosen.emit(area, ClickOutput.DEFAULT)

        saved = next((tmp_path / "out").glob("*.png"))
        data = saved.read_bytes()
        assert saved.stem.endswith("_Screenshot")
        if expected is None:
            assert b"<dc:title>" not in data
        else:
            assert b"<dc:title>" in data
            assert expected in data

    @pytest.mark.parametrize(
        ("area", "titled"),
        [
            pytest.param(Rect(20, 20, 30, 30), False, id="under-an-untitled-popup"),
            pytest.param(Rect(200, 150, 30, 30), True, id="clear-of-the-popup"),
        ],
    )
    def test_untitled_windows_hide_the_window_below(
        self,
        make_app: AppFactory,
        tmp_path: Path,
        qtbot: QtBot,
        area: Rect,
        *,
        titled: bool,
    ) -> None:
        """An area on an untitled popup never names the window it covers."""
        notepad = FakeWindow("Notepad", Rect(10, 10, 300, 200), 1)

        class Stacked(FakeWindows):
            def stacked_windows(self) -> list[FakeWindow]:
                return [FakeWindow("", Rect(15, 15, 100, 100), 2), notepad]

        windows = Stacked([notepad])
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(settings.capture, open_editor=False, save_to_file=True),
                output=replace(settings.output, metadata_window_title=True),
            ),
            windows=windows,
        )

        app.press_hotkey("region")
        qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))
        app.controller.capture.overlays[0].region_chosen.emit(area, ClickOutput.DEFAULT)

        data = next((tmp_path / "out").glob("*.png")).read_bytes()
        assert (b"<dc:title>" in data) is titled

    def test_repeated_area_keeps_its_window_title(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """Repeat finds the window the area lies inside again."""
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(settings.capture, open_editor=False, save_to_file=True),
                output=replace(
                    settings.output,
                    metadata_window_title=True,
                    filename_pattern="{counter}",
                ),
            )
        )
        app.press_hotkey("region")
        qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))
        app.controller.capture.overlays[0].region_chosen.emit(
            Rect(20, 20, 50, 40), ClickOutput.DEFAULT
        )

        app.press_hotkey("repeat")

        saved = sorted((tmp_path / "out").glob("*.png"))
        assert [p.name for p in saved] == ["1.png", "2.png"]
        assert all(b"<dc:title>" in p.read_bytes() for p in saved)

    def test_metadata_opt_out_applies_to_open_tabs(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """Turning metadata off in Settings covers images already open."""
        settings = Settings()
        app = make_app(
            replace(
                settings,
                output=replace(
                    settings.output,
                    directory=tmp_path / "out",
                    metadata_window_title=True,
                ),
            )
        )
        app.press_hotkey("window")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor: EditorWindow = app.controller.editors[0]

        current = app.controller.settings
        app.controller.apply_settings(
            replace(current, output=replace(current.output, embed_metadata=False))
        )
        editor.action("save").trigger()

        data = next((tmp_path / "out").glob("*.png")).read_bytes()
        assert b"Notepad" not in data
        assert b"eXIf" not in data
        assert b"XML:com.adobe.xmp" not in data

    def test_editor_save_keeps_the_capture_time(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """Saving later from the editor still records when the capture was taken."""
        app = make_app()

        app.press_hotkey("window")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor: EditorWindow = app.controller.editors[0]
        taken = editor.pages[0].record.created_at
        editor.action("save").trigger()

        data = next((tmp_path / "out").glob("*.png")).read_bytes()
        stamp = taken.strftime("%Y-%m-%dT%H:%M:%S").encode()
        assert b"<exif:DateTimeOriginal>" + stamp in data

    @pytest.mark.parametrize("notify", [True, False], ids=["on", "off"])
    def test_save_notification_follows_setting(
        self,
        make_app: AppFactory,
        balloons: Balloons,
        tmp_path: Path,
        *,
        notify: bool,
    ) -> None:
        """UX-CAP-13, UX-CAP-22: the save notification can be turned off."""
        settings = Settings()
        capture = replace(
            settings.capture,
            open_editor=False,
            copy_to_clipboard=True,
            save_to_file=True,
            notify_on_delivery=notify,
        )
        app = make_app(replace(settings, capture=capture))

        app.press_hotkey("window")

        assert len(list((tmp_path / "out").glob("*.png"))) == 1
        expected = ["Screenshot captured"] if notify else []
        assert balloons.titles() == expected
        if notify:
            assert "Copied to clipboard" in balloons.shown[0][1]

    def test_failure_still_notifies_with_notifications_off(
        self, make_app: AppFactory, balloons: Balloons, tmp_path: Path
    ) -> None:
        """UX-CAP-22: turning notifications off never hides a failed save."""
        # The fixture saves into tmp_path/out; a file there blocks the save
        (tmp_path / "out").write_text("x", encoding="utf-8")
        settings = Settings()
        app = make_app(
            replace(
                settings,
                capture=replace(
                    settings.capture,
                    open_editor=False,
                    save_to_file=True,
                    notify_on_delivery=False,
                ),
            )
        )

        app.press_hotkey("window")

        assert balloons.titles() == ["Could not deliver the capture"]

    def test_window_capture_saved_from_editor_is_named_after_window(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """Ctrl+S right after a window capture names the file after the window.

        UX-OUT-02.
        """
        app = make_app()

        app.press_hotkey("window")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor: EditorWindow = app.controller.editors[0]
        editor.action("save").trigger()

        saved = list((tmp_path / "out").glob("*.png"))
        assert [p.stem.split("_", 2)[2] for p in saved] == ["Notepad"]

    def test_save_names_the_file_after_the_capture_time(
        self,
        make_app: AppFactory,
        tmp_path: Path,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A capture saved an hour later is named for when it was captured.

        UX-OUT-02.
        """
        captured = datetime(2026, 3, 4, 5, 6, 7).astimezone()

        class Clock(datetime):
            @override
            @classmethod
            def now(cls, tz: object = None) -> Clock:
                return cls.fromtimestamp(captured.timestamp())

        app = make_app()
        monkeypatch.setattr("verdiclip.capture.service.datetime", Clock)
        app.press_hotkey("window")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        monkeypatch.undo()
        editor: EditorWindow = app.controller.editors[0]

        editor.action("save").trigger()

        saved = [p.name for p in (tmp_path / "out").glob("*.png")]
        assert saved == ["2026-03-04_05-06-07_Notepad.png"]

    def test_opened_file_is_named_after_its_modified_time(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """An opened file has no capture time; its new name uses its file time.

        UX-OUT-02.
        """
        picture = tmp_path / "existing.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(picture))
        stamp = datetime(2025, 12, 31, 23, 59, 58).astimezone().timestamp()
        os.utime(picture, (stamp, stamp))
        app = make_app()

        assert app.controller.open_image(picture) is not None

        (record,) = app.controller.workspace.documents
        assert record.auto_path().name == "2025-12-31_23-59-58_existing.png"

    def test_unreadable_file_time_falls_back_to_open_time(self, tmp_path: Path) -> None:
        """A file whose time can't be read is named for when it was opened."""
        assert AppController._file_time(tmp_path / "gone.png") is None

    def test_all_three_actions_run_together(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """Save, copy, and edit all happen; the editor is linked to the saved file.

        UX-CAP-13, UX-CAP-14.
        """
        settings = Settings()
        everything = replace(
            settings.capture,
            open_editor=True,
            copy_to_clipboard=True,
            save_to_file=True,
        )
        app = make_app(replace(settings, capture=everything))
        QGuiApplication.clipboard().clear()

        app.press_hotkey("window")

        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        saved = list((tmp_path / "out").glob("*.png"))
        editor = app.controller.editors[0]
        assert len(saved) == 1
        assert editor.saved_path == saved[0]
        assert saved[0].name in editor.windowTitle()
        assert QGuiApplication.clipboard().image().width() == 300

    def test_tray_left_click_starts_region_capture(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-TRY-02: clicking the tray icon starts a region capture."""
        app = make_app()

        app.controller.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)

        qtbot.waitUntil(lambda: app.controller.capture.is_selecting)
        app.controller.capture.cancel()

    def test_tray_double_click_opens_folder_without_capturing(
        self,
        make_app: AppFactory,
        qtbot: QtBot,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """UX-TRY-02: double-clicking the tray icon opens the screenshots folder.

        The first click of the pair must not start a capture.
        """
        opened: list[QUrl] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url) or True
        )
        app = make_app()
        tray = app.controller.tray

        tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        tray.activated.emit(QSystemTrayIcon.ActivationReason.DoubleClick)
        qtbot.wait(QApplication.doubleClickInterval() + 100)

        assert not app.controller.capture.is_selecting
        assert [Path(url.toLocalFile()) for url in opened] == [tmp_path / "out"]
        assert (tmp_path / "out").is_dir()

    def test_tray_menu_opens_screenshots_folder(
        self, make_app: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TRY-03: "Open screenshots folder" opens the save folder."""
        opened: list[QUrl] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url) or True
        )
        app = make_app()

        app.controller.tray.action("folder").trigger()

        assert [Path(url.toLocalFile()) for url in opened] == [tmp_path / "out"]

    def test_unopenable_screenshots_folder_is_reported(
        self,
        make_app: AppFactory,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """UX-TRY-03: a folder that can't be created or opened becomes a warning."""
        opened: list[QUrl] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url) and False
        )
        app = make_app()

        app.controller.open_screenshots_folder()
        (tmp_path / "out").rmdir()
        (tmp_path / "out").write_text("not a folder")
        app.controller.open_screenshots_folder()

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 2
        assert all("Can't open screenshots folder" in r.message for r in warnings)
        assert len(opened) == 1


class TestWarmUp:
    """The overlay and editor are preloaded once the tray is idle (UX-CAP-11)."""

    def test_start_schedules_one_warm_up(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
    ) -> None:
        """Starting arms a single delayed warm-up with the live settings."""
        calls: list[tuple[object, ...]] = []
        monkeypatch.setattr(controller_module, "WARM_UP_DELAY_MS", 0, raising=True)
        monkeypatch.setattr(
            controller_module, "warm_up", lambda *args: calls.append(args)
        )
        app = make_app()
        timer = app.controller._warm_up_timer
        assert timer.isActive()
        assert timer.isSingleShot()
        qtbot.waitUntil(lambda: bool(calls))
        settings = app.controller.settings
        assert calls == [(settings.editor, settings.output)]

    def test_no_warm_up_once_an_editor_is_open(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A capture that beat the timer already paid the cost."""
        app = make_app()
        calls: list[tuple[object, ...]] = []
        monkeypatch.setattr(
            controller_module, "warm_up", lambda *args: calls.append(args)
        )
        app.controller.open_editor(QImage(20, 20, QImage.Format.Format_RGB32))
        app.controller._warm_up()
        assert not calls

    def test_no_warm_up_after_shutdown(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Shutting down cancels a pending warm-up."""
        app = make_app()
        calls: list[tuple[object, ...]] = []
        monkeypatch.setattr(
            controller_module, "warm_up", lambda *args: calls.append(args)
        )
        app.controller.shutdown()
        assert not app.controller._warm_up_timer.isActive()


class TestHotkeysAndSettings:
    """Hotkey registration, conflicts, and settings changes."""

    def test_taken_hotkey_is_reported_and_menu_still_works(
        self, make_app: AppFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A hotkey owned by another program is reported; the menu entry still captures.

        UX-CAP-10.
        """
        caplog.set_level(logging.INFO)
        app = make_app(taken={"print_screen"})

        assert "in use by another program" in caplog.text
        assert "region" not in app.hotkeys.registered
        app.controller.tray.action("region").trigger()
        assert app.controller.capture.is_selecting
        app.controller.capture.cancel()

    def test_menu_shows_each_hotkey(self, make_app: AppFactory) -> None:
        """UX-TRY-03: tray menu entries show their hotkeys."""
        app = make_app()

        text = app.controller.tray.action("fullscreen").text()

        assert text.endswith("Ctrl+PrtSc")

    def test_applying_settings_rebinds_immediately(self, make_app: AppFactory) -> None:
        """UX-TRY-04: new hotkeys work at once, old ones stop, and the menu updates."""
        app = make_app()
        current = app.controller.settings

        app.controller.apply_settings(
            replace(current, hotkeys=replace(current.hotkeys, fullscreen="ctrl+alt+f9"))
        )

        assert str(app.hotkeys.registered["fullscreen"]) == "ctrl+alt+f9"
        assert app.controller.tray.action("fullscreen").text().endswith("Ctrl+Alt+F9")
        assert app.store.load().hotkeys.fullscreen == "ctrl+alt+f9"

    def test_recording_a_hotkey_pauses_global_hotkeys(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-TRY-09: while Settings records, PrtSc reaches it, not a capture."""
        app = make_app()
        registered = len(app.os_hotkeys.active)
        seen: list[int] = []
        recorded: list[str] = []

        def record_then_close() -> None:
            dialog = next(
                w
                for w in QApplication.topLevelWidgets()
                if isinstance(w, SettingsDialog) and w.isVisible()
            )
            field = dialog.hotkey_field("fullscreen")
            field.start_recording()
            seen.append(len(app.os_hotkeys.active))
            QTest.keyRelease(
                field.edit, Qt.Key.Key_Print, Qt.KeyboardModifier.NoModifier
            )
            seen.append(len(app.os_hotkeys.active))
            recorded.append(field.edit.text())
            dialog.reject()

        QTimer.singleShot(0, record_then_close)
        app.controller.tray.action("settings").trigger()
        qtbot.wait(0)

        assert registered == 7
        assert seen == [0, 7]
        assert recorded == ["PrtSc"]
        assert not app.controller.editors
        assert not app.controller.capture.is_selecting

    def test_run_at_login_writes_and_removes_startup_entry(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """The run-at-login checkbox really changes the Windows startup entry.

        UX-TRY-04: a "VerdiClip" shortcut with the app icon in the Startup
        folder, which Windows lists by that name; the pre-0.5 Run value goes.
        """
        app = make_app()
        app.registry.values["VerdiClip"] = '"pythonw.exe" -m verdiclip'
        current = app.controller.settings

        app.controller.apply_settings(
            replace(current, startup=replace(current.startup, run_at_login=True))
        )
        shortcut = app.links.files.get(app.startup_shortcut)
        app.controller.apply_settings(
            replace(current, startup=replace(current.startup, run_at_login=False))
        )

        assert shortcut is not None
        assert shortcut.arguments == "-m verdiclip"
        assert shortcut.target == PYTHONW
        assert shortcut.icon == tmp_path / "verdiclip.ico"
        assert not QImage(str(shortcut.icon)).isNull()
        assert app.startup_shortcut not in app.links.files
        assert app.registry.values == {}

    def test_open_with_registers_and_unregisters(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-07: the Open with checkbox really changes Explorer's registration."""
        app = make_app()
        current = app.controller.settings
        command_key = r"Software\Classes\VerdiClip.Image\shell\open\command"

        app.controller.apply_settings(
            replace(current, integration=IntegrationSettings(open_with=True))
        )
        command = app.associations.keys[command_key][""]
        icon = Path(
            app.associations.keys[r"Software\VerdiClip\Capabilities"]["ApplicationIcon"]
        )
        app.controller.apply_settings(
            replace(current, integration=IntegrationSettings(open_with=False))
        )

        assert command == f'"{PYTHONW}" -m verdiclip open "%1"'
        assert icon == tmp_path / "verdiclip.ico"
        assert not QImage(str(icon)).isNull()
        assert command_key not in app.associations.keys
        assert app.store.load().integration.open_with is False

    def test_run_at_login_is_refreshed_at_start(self, make_app: AppFactory) -> None:
        """UX-TRY-04: a lost or outdated startup entry is rewritten on launch."""
        settings = Settings(startup=StartupSettings(run_at_login=True))

        app = make_app(settings)

        assert app.links.files[app.startup_shortcut].arguments == "-m verdiclip"

    def test_registrations_are_left_alone_when_off(self, make_app: AppFactory) -> None:
        """UX-TRY-04, 07, 08: launching never adds entries the user turned off."""
        settings = Settings(integration=IntegrationSettings(start_menu=False))

        app = make_app(settings)

        assert app.registry.values == {}
        assert app.associations.keys == {}
        assert app.links.files == {}

    def test_start_menu_entry_by_default(self, make_app: AppFactory) -> None:
        """UX-TRY-08: VerdiClip is in the Start menu unless the user opts out."""
        app = make_app()

        shortcut = app.links.files[app.start_menu_shortcut]

        assert shortcut.arguments == "-m verdiclip"
        assert shortcut.description
        # Pinning and relaunch stay on VerdiClip's own taskbar button
        assert shortcut.app_id == "VerdiClip.VerdiClip"
        assert app.startup_shortcut not in app.links.files

    def test_start_menu_entry_follows_setting(self, make_app: AppFactory) -> None:
        """UX-TRY-08: unchecking removes the entry; rechecking restores it."""
        app = make_app()
        current = app.controller.settings
        off = replace(current, integration=IntegrationSettings(start_menu=False))

        app.controller.apply_settings(off)
        removed = app.start_menu_shortcut not in app.links.files
        app.controller.apply_settings(current)

        assert removed
        assert app.start_menu_shortcut in app.links.files
        assert app.store.load().integration.start_menu is True

    def test_launch_keeps_shortcuts_of_another_install(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-04, 08: a second checkout doesn't take over existing shortcuts."""
        main = tmp_path / "main" / "pythonw.exe"
        main.parent.mkdir()
        write_pe(main, GUI)
        installed = Shortcut(main, "-m verdiclip", tmp_path, main, "VerdiClip")
        links = FakeShortcutBackend()
        folders = ShortcutFolders(tmp_path / "Startup", tmp_path / "Programs")
        links.files[folders.programs / "VerdiClip.lnk"] = installed
        links.files[folders.startup / "VerdiClip.lnk"] = installed
        settings = Settings(startup=StartupSettings(run_at_login=True))

        app = make_app(settings, links=links)
        app.controller.apply_settings(
            replace(
                app.controller.settings, capture=CaptureSettings(copy_to_clipboard=True)
            )
        )

        assert app.links.files[app.start_menu_shortcut] == installed
        assert app.links.files[app.startup_shortcut] == installed

    def test_open_with_is_refreshed_at_start(self, make_app: AppFactory) -> None:
        """UX-TRY-07: a moved install re-registers its current command on launch."""
        app = make_app(Settings(integration=IntegrationSettings(open_with=True)))

        command_key = r"Software\Classes\VerdiClip.Image\shell\open\command"
        assert app.associations.keys[command_key][""].endswith('open "%1"')

    def test_make_default_registers_and_opens_windows_settings(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
    ) -> None:
        """UX-TRY-07: "Make default" registers, opens Settings, and guides."""
        opened: list[str] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url.toString())
        )
        app = make_app(Settings(integration=IntegrationSettings(start_menu=False)))

        app.controller.make_default_image_app()
        guide = app.controller.default_app_dialog
        app.controller.make_default_image_app()

        assert guide is not None
        assert app.controller.default_app_dialog is guide
        assert opened == [DEFAULT_APPS_URI, DEFAULT_APPS_URI]
        assert QUrl(DEFAULT_APPS_URI).scheme() == "ms-settings"
        assert app.store.load().integration == IntegrationSettings(
            open_with=True, start_menu=False
        )
        assert app.associations.notified == 2
        assert guide.state_text(".png") == PENDING_TEXT

        guide.open_settings_button().click()
        assert len(opened) == 3

        guide.close()
        qtbot.waitUntil(lambda: app.controller.default_app_dialog is None)

    def test_default_app_guide_ticks_off_types_chosen_in_settings(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
    ) -> None:
        """UX-TRY-07: the guide follows the choices the user makes in Settings."""
        monkeypatch.setattr(QDesktopServices, "openUrl", lambda _url: True)
        app = make_app()
        app.controller.make_default_image_app()
        guide = app.controller.default_app_dialog
        assert guide is not None

        app.associations.defaults = dict.fromkeys(EXTENSIONS, PROG_ID)

        qtbot.waitUntil(lambda: guide.summary_text() == ALL_DONE_TEXT, timeout=3000)
        assert guide.state_text(".jpg") == DONE_TEXT
        guide.close()
        qtbot.waitUntil(lambda: app.controller.default_app_dialog is None)

    def test_open_with_failure_is_reported(
        self, make_app: AppFactory, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-TRY-07: a registry failure becomes a warning, not a crash."""
        app = make_app()
        app.associations.error = PermissionError("denied")

        with caplog.at_level(logging.WARNING):
            app.controller.apply_settings(
                replace(
                    app.controller.settings,
                    integration=IntegrationSettings(open_with=True),
                )
            )

        assert "Could not change Open with" in caplog.text

    def test_editor_defaults_follow_settings(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-TRY-04: a new default color is used by the next editor."""
        app = make_app()
        current = app.controller.settings
        blue = Color(0, 0, 255)
        app.controller.apply_settings(
            replace(current, editor=replace(current.editor, stroke_color=blue))
        )

        app.press_hotkey("fullscreen")

        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        assert (
            app.controller.editors[0].session.styles.get(ToolId.RECTANGLE).stroke
            == blue
        )


class TestSettingsEverywhere:
    """Settings reachable and effective from anywhere."""

    @pytest.mark.parametrize("entry", ["hotkey", "menu"])
    def test_tray_popup_releases_capture_input(
        self,
        make_app: AppFactory,
        qtbot: QtBot,
        entry: str,
    ) -> None:
        """UX-G-10, UX-CAP-05: tray popup input transfers before native Escape."""
        app = make_app()
        menu = app.controller.tray.menu
        try:
            menu.popup(QPoint(80, 80))
            assert QApplication.activePopupWidget() is menu
            if entry == "hotkey":
                app.press_hotkey("region")
            else:
                menu.setActiveAction(app.controller.tray.action("region"))
                QTest.keyClick(menu.windowHandle(), Qt.Key.Key_Return)
            qtbot.waitUntil(lambda: bool(app.controller.capture.overlays))
            assert not menu.isVisible(), "Selection must not compete with tray input"
            overlay = app.controller.capture.overlays[0]
            QTest.keyClick(overlay.windowHandle(), Qt.Key.Key_Escape)
            assert not app.controller.capture.is_selecting
            assert app.controller.editors == (), "Escape must not deliver an image"
        finally:
            menu.close()

    def test_editor_shortcut_opens_settings(
        self, make_app: AppFactory, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TRY-06: Ctrl+, in an editor opens the Settings dialog."""
        opened: list[QWidget | None] = []

        def fake_exec(dialog: SettingsDialog) -> int:
            opened.append(dialog.parentWidget())
            return SettingsDialog.DialogCode.Rejected

        monkeypatch.setattr(SettingsDialog, "exec", fake_exec)
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        editor.activateWindow()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)

        ctrl = Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(editor.canvas, Qt.Key.Key_Comma, ctrl)

        assert opened == [editor]

    def test_apply_takes_effect_with_settings_open(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TRY-04: Apply saves and uses changes; Cancel afterwards keeps them."""
        seen: list[bool] = []

        def apply_then_cancel(dialog: SettingsDialog) -> int:
            dialog._copy.setChecked(True)
            dialog.apply_button.click()
            seen.append(app.controller.settings.capture.copy_to_clipboard)
            return SettingsDialog.DialogCode.Rejected

        monkeypatch.setattr(SettingsDialog, "exec", apply_then_cancel)
        app = make_app()
        assert not app.controller.settings.capture.copy_to_clipboard

        app.controller.show_settings()

        assert seen == [True]
        assert app.controller.settings.capture.copy_to_clipboard

    @pytest.mark.parametrize("dialog", [SettingsDialog, QMessageBox])
    def test_region_capture_works_while_a_tray_dialog_is_open(
        self, make_app: AppFactory, qtbot: QtBot, dialog: type[QDialog]
    ) -> None:
        """UX-G-10: no dialog from the tray blocks the capture overlay's input."""
        app = make_app()
        captured: list[Capture] = []
        app.controller.capture.captured.connect(captured.append)
        blocked = BlockedWindows()
        qt_app = QApplication.instance()
        assert qt_app is not None
        qt_app.installEventFilter(blocked)

        def capture_then_close() -> None:
            app.press_hotkey("region")
            Overlay(app.controller.capture).drag((90, 90), (160, 140))
            for widget in QApplication.topLevelWidgets():
                if isinstance(widget, dialog) and widget.isVisible():
                    widget.reject()

        name = "settings" if dialog is SettingsDialog else "about"
        QTimer.singleShot(0, capture_then_close)
        try:
            app.controller.tray.action(name).trigger()
        finally:
            qt_app.removeEventFilter(blocked)
        qtbot.wait(0)

        assert blocked.overlays == 0
        assert [c.area for c in captured] == [Rect(90, 90, 71, 51)]

    def test_editor_dialog_blocks_only_its_editor(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-G-10: a dialog from an editor blocks that editor, not the overlay."""
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        captured: list[Capture] = []
        app.controller.capture.captured.connect(captured.append)
        blocked = BlockedWindows()
        qt_app = QApplication.instance()
        assert qt_app is not None
        qt_app.installEventFilter(blocked)
        box = QMessageBox(QMessageBox.Icon.Warning, "VerdiClip", "Oops", parent=editor)

        def capture_then_close() -> None:
            app.press_hotkey("region")
            Overlay(app.controller.capture).drag((90, 90), (160, 140))

        def arm_once(delay_ms: int, callback: Callable[[], None]) -> Callable[[], None]:
            timer = QTimer(box)
            timer.setSingleShot(True)
            timer.timeout.connect(callback)
            timer.start(delay_ms)

            def stop() -> None:
                timer.stop()
                timer.deleteLater()

            return stop

        try:
            run_owned_modal(
                execute=box.exec,
                close=box.reject,
                callback=capture_then_close,
                arm=arm_once,
                timeout_ms=5000,
            )
        finally:
            qt_app.removeEventFilter(blocked)
        qtbot.wait(0)

        assert blocked.overlays == 0
        assert editor in blocked.editors
        assert [c.area for c in captured] == [Rect(90, 90, 71, 51)]

    def test_about_names_version_and_license(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-TRY-03: About shows the version and license, nothing else."""
        app = make_app()
        texts: list[str] = []

        def read_then_close() -> None:
            for widget in QApplication.topLevelWidgets():
                if isinstance(widget, QMessageBox) and widget.isVisible():
                    texts.append(widget.text())
                    widget.reject()

        QTimer.singleShot(0, read_then_close)
        app.controller.tray.action("about").trigger()
        qtbot.wait(0)

        assert len(texts) == 1
        assert VERSION in texts[0]
        assert "MIT licensed" in texts[0]
        assert "Greenshot" not in texts[0]

    @pytest.mark.parametrize(
        ("theme", "scheme"),
        [
            (Theme.DARK, Qt.ColorScheme.Dark),
            (Theme.LIGHT, Qt.ColorScheme.Light),
        ],
    )
    def test_theme_applies_immediately(
        self,
        make_app: AppFactory,
        monkeypatch: pytest.MonkeyPatch,
        theme: Theme,
        scheme: Qt.ColorScheme,
    ) -> None:
        """UX-G-08: choosing a theme asks Qt for that color scheme at once.

        The offscreen test platform cannot render themes, so this checks the
        request; the manual checklist covers the visible result.
        """
        requested: list[Qt.ColorScheme] = []
        hints = QGuiApplication.styleHints()
        monkeypatch.setattr(hints, "setColorScheme", requested.append)
        app = make_app()
        current = app.controller.settings

        app.controller.apply_settings(
            replace(current, appearance=replace(current.appearance, theme=theme))
        )

        assert requested[-1] == scheme


class TestHelpMenu:
    """The editor's Help menu: documentation and About."""

    def test_help_is_the_last_menu(self, make_app: AppFactory, qtbot: QtBot) -> None:
        """UX-TRY-10: Help is the last submenu, after Tools and Settings."""
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        menu = app.controller.editors[0].menuBar().actions()[0].menu()
        assert isinstance(menu, QMenu)

        submenus = [a for a in menu.actions() if isinstance(a.menu(), QMenu)]
        help_menu = submenus[-1].menu()

        titles = [a.text().replace("&", "") for a in submenus]
        assert titles[-2:] == ["Tools", "Help"]
        assert isinstance(help_menu, QMenu)
        labels = [a.text().replace("&", "") for a in help_menu.actions()]
        assert labels == ["Documentation", "", f"About {APP_NAME}"]

    def test_f1_opens_the_documentation(
        self, make_app: AppFactory, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TRY-10: F1 in an editor opens the documentation in the browser."""
        opened: list[str] = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl", lambda url: opened.append(url.toString())
        )
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        editor.activateWindow()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)

        QTest.keyClick(editor.canvas, Qt.Key.Key_F1)

        assert opened == [DOCS_URL]

    def test_about_opens_over_the_editor(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-TRY-10: Help → About shows the tray's About box over the editor."""
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        shown: list[tuple[QWidget | None, str]] = []

        def read_then_close() -> None:
            for widget in QApplication.topLevelWidgets():
                if isinstance(widget, QMessageBox) and widget.isVisible():
                    shown.append((widget.parentWidget(), widget.text()))
                    widget.reject()

        QTimer.singleShot(0, read_then_close)
        editor.action("about").trigger()
        qtbot.wait(0)

        assert len(shown) == 1
        parent, text = shown[0]
        assert parent is editor
        assert VERSION in text
        assert DOCS_URL in text


class TestClosePrompt:
    """Closing never silently loses a screenshot that wasn't saved or copied."""

    @pytest.fixture
    def asked(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """Record every close prompt and answer Cancel."""
        prompts: list[str] = []

        def cancel(prompt: ClosePrompt, _parent: object) -> CloseChoice:
            prompts.append(prompt.message)
            return CloseChoice.CANCEL

        monkeypatch.setattr(ClosePrompt, "ask", cancel)
        return prompts

    def _capture(self, app: App, qtbot: QtBot) -> EditorWindow:
        """Capture the full screen and return the new editor."""
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        return app.controller.editors[0]

    def test_fresh_capture_asks_before_closing(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str]
    ) -> None:
        """UX-G-06: closing an untouched capture asks; Cancel keeps it open."""
        editor = self._capture(make_app(), qtbot)

        editor.close()

        assert len(asked) == 1
        assert "saved or copied" in asked[0]
        assert editor.isVisible()

    @pytest.mark.parametrize("shortcut", ["Ctrl+Shift+C", "Ctrl+S"])
    def test_copied_or_saved_capture_closes_without_asking(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str], shortcut: str
    ) -> None:
        """UX-G-06: copying or saving counts as saved."""
        editor = self._capture(make_app(), qtbot)
        editor.activateWindow()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)
        mods = Qt.KeyboardModifier.ControlModifier
        if "Shift" in shortcut:
            mods |= Qt.KeyboardModifier.ShiftModifier
        key = Qt.Key.Key_C if shortcut.endswith("C") else Qt.Key.Key_S

        QTest.keyClick(editor.canvas, key, mods)
        editor.close()

        assert asked == []
        assert not editor.isVisible()

    def test_capture_already_copied_by_after_capture_action(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str]
    ) -> None:
        """UX-G-06: if the capture was auto-copied, closing doesn't ask."""
        settings = Settings()
        both = replace(settings.capture, open_editor=True, copy_to_clipboard=True)
        editor = self._capture(make_app(replace(settings, capture=both)), qtbot)

        editor.close()

        assert asked == []

    def test_turning_the_prompt_off_applies_to_open_editors(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str]
    ) -> None:
        """UX-G-06: the setting switches the prompt off, even for open editors."""
        app = make_app()
        editor = self._capture(app, qtbot)
        current = app.controller.settings
        app.controller.apply_settings(
            replace(
                current, editor=replace(current.editor, confirm_unsaved_close=False)
            )
        )

        editor.close()

        assert asked == []
        assert not editor.isVisible()

    def test_edited_file_names_the_file(
        self, make_app: AppFactory, tmp_path: Path, asked: list[str]
    ) -> None:
        """UX-G-06: an opened file with new edits asks to save changes to it."""
        picture = tmp_path / "existing.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(picture))
        editor = make_app().controller.open_image(picture)
        assert editor is not None
        editor.session.history.execute(SetCrop(Rect(0, 0, 20, 20), Rect(0, 0, 9, 9)))

        editor.close()

        assert asked == ["Save changes to “existing.png” before closing?"]

    def test_saved_then_edited_names_the_saved_file(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str]
    ) -> None:
        """UX-G-06: after saving, later edits are described as changes to that file."""
        editor = self._capture(make_app(), qtbot)
        assert editor.save()
        saved = editor.saved_path
        assert saved is not None
        editor.session.history.execute(SetCrop(Rect(0, 0, 50, 50), Rect(0, 0, 9, 9)))

        editor.close()

        assert asked == [f"Save changes to “{saved.name}” before closing?"]

    def test_copied_then_edited_says_so(
        self, make_app: AppFactory, qtbot: QtBot, asked: list[str]
    ) -> None:
        """UX-G-06: after copying, later edits are described as such."""
        editor = self._capture(make_app(), qtbot)
        assert editor.copy_image()
        editor.session.history.execute(SetCrop(Rect(0, 0, 50, 50), Rect(0, 0, 9, 9)))

        editor.close()

        assert len(asked) == 1
        assert "changed since you copied it" in asked[0]

    def test_opened_file_closes_without_asking(
        self, make_app: AppFactory, tmp_path: Path, asked: list[str]
    ) -> None:
        """UX-G-06: an image opened from disk is already saved."""
        picture = tmp_path / "existing.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(picture))
        editor = make_app().controller.open_image(picture)
        assert editor is not None

        editor.close()

        assert asked == []


class TestKeepEmptyWindow:
    """Closing the last tab can leave its window open, empty (UX-TAB-07)."""

    def _open(self, app: App, tmp_path: Path, name: str) -> EditorWindow:
        picture = tmp_path / f"{name}.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(picture))
        editor = app.controller.open_image(picture)
        assert editor is not None
        return editor

    def test_default_closes_the_window_with_its_last_tab(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-07: by default the window closes with its last tab."""
        app = make_app()
        assert app.controller.settings.editor.keep_window_open_when_empty is False
        editor = self._open(app, tmp_path, "one")

        assert editor.close_tab()

        assert not editor.isVisible()
        assert app.controller.editors == ()

    def test_setting_keeps_an_empty_window_that_takes_the_next_image(
        self, make_app: AppFactory, qtbot: QtBot, tmp_path: Path
    ) -> None:
        """UX-TAB-07: the window stays, empty, and the next image opens in it."""
        app = make_app()
        current = app.controller.settings
        app.controller.apply_settings(
            replace(
                current,
                editor=replace(current.editor, keep_window_open_when_empty=True),
            )
        )
        editor = self._open(app, tmp_path, "one")
        qtbot.waitExposed(editor)

        assert editor.close_tab()

        assert editor.isVisible()
        assert editor.pages == ()
        assert editor.windowTitle() == "VerdiClip"
        placeholder = next(
            label
            for label in editor.findChildren(QLabel)
            if label.accessibleName() == "No image open"
        )
        assert placeholder.isVisible()
        opened: list[bool] = []
        editor.action("open").triggered.disconnect()
        editor.action("open").triggered.connect(lambda: opened.append(True))
        button = next(
            b
            for b in editor.findChildren(QPushButton)
            if b.text() == "Open image or video…"
        )
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert opened == [True]
        assert not editor.action("save").isEnabled()
        assert not editor.action("undo").isEnabled()
        assert editor.action("open").isEnabled()
        assert editor.action("settings").isEnabled()

        again = self._open(app, tmp_path, "two")

        assert again is editor
        assert len(editor.pages) == 1
        assert editor.action("save").isEnabled()
        assert editor.windowTitle().startswith("two")
        assert not placeholder.isVisible()

        assert editor.close_tab()
        assert editor.close_tab()  # Ctrl+W with no tabs closes the window

        assert not editor.isVisible()
        assert app.controller.editors == ()


class TestEmptyWindow:
    """UX-TAB-08: a window can be opened with no image."""

    def _picture(self, folder: Path) -> Path:
        path = folder / "pic.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(path))
        return path

    def test_tray_opens_an_empty_window_that_takes_the_next_image(
        self, make_app: AppFactory, qtbot: QtBot, tmp_path: Path
    ) -> None:
        """UX-TAB-08: tray → New editor window, then an opened image lands in it."""
        app = make_app()

        app.controller.tray.action("new_window").trigger()

        (window,) = app.controller.editors
        qtbot.waitExposed(window)
        assert window.pages == ()
        assert window.windowTitle() == "VerdiClip"
        opened = app.controller.open_image(self._picture(tmp_path))
        assert opened is window
        assert len(window.pages) == 1

    def test_ctrl_n_adds_one_empty_window_beside_open_images(
        self, make_app: AppFactory, qtbot: QtBot, tmp_path: Path
    ) -> None:
        """UX-TAB-08: Ctrl+N leaves the image alone; repeating reuses the window."""
        app = make_app()
        editor = app.controller.open_image(self._picture(tmp_path))
        assert editor is not None
        qtbot.waitExposed(editor)
        editor.activateWindow()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)

        QTest.keyClick(editor.canvas, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)

        assert len(app.controller.editors) == 2
        empty = next(w for w in app.controller.editors if w is not editor)
        assert empty.isVisible()
        assert empty.pages == ()
        assert len(editor.pages) == 1

        empty.action("new_window").trigger()
        editor.action("new_window").trigger()

        assert len(app.controller.editors) == 2
        closed = empty.close()
        assert closed
        assert app.controller.editors == (editor,)

    def test_second_launch_without_files_opens_an_empty_window(
        self, make_app: AppFactory
    ) -> None:
        """UX-TAB-08: `verdiclip open` reaches the running app."""
        app = make_app()

        app.controller.handle_forwarded([NEW_WINDOW_ARGUMENT])

        (window,) = app.controller.editors
        assert window.isVisible()
        assert window.pages == ()


class TestReopenedFile:
    """UX-TAB-12: a file opens in one tab unless the user allows more."""

    def _picture(self, folder: Path, name: str) -> Path:
        path = folder / name
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(path))
        return path

    def _open(self, app: App, path: Path) -> EditorWindow:
        editor = app.controller.open_image(path)
        assert editor is not None
        return editor

    def test_reopening_a_file_returns_to_its_tab(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-12: the file's tab is selected, with its content untouched."""
        app = make_app()
        first = self._picture(tmp_path, "first.png")
        editor = self._open(app, first)
        original = editor.session
        self._open(app, self._picture(tmp_path, "second.png"))
        (tmp_path / "sub").mkdir()
        respelled = tmp_path / "sub" / ".." / "first.png"

        shown = self._open(app, respelled)

        assert shown is editor
        assert len(editor.pages) == 2
        assert editor.session is original
        assert editor.saved_path == first

    def test_reopening_restores_the_window_that_has_the_file(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-12: an open from another window goes to the file's own window."""
        app = make_app()
        path = self._picture(tmp_path, "first.png")
        editor = self._open(app, path)
        app.controller.tray.action("new_window").trigger()
        other = next(w for w in app.controller.editors if w is not editor)
        editor.showMinimized()

        other.open_image_requested.emit(path)

        assert not editor.isMinimized()
        assert len(editor.pages) == 1
        assert other.pages == ()

    def test_cli_open_returns_the_open_document(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-12: `ctl open` answers with the tab that has the file."""
        app = make_app()
        path = self._picture(tmp_path, "first.png")
        opened = app.controller.open_file(path)

        again = app.controller.open_file(path)

        assert again is opened
        assert app.controller.workspace.documents == (opened,)

    def test_an_open_menu_keeps_the_current_tab(
        self, make_app: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TAB-12: reopening behind a menu neither switches nor duplicates."""
        app = make_app()
        first = self._picture(tmp_path, "first.png")
        second = self._picture(tmp_path, "second.png")
        self._open(app, first)
        editor = self._open(app, second)
        monkeypatch.setattr(Workspace, "_protected_ui", staticmethod(lambda: True))

        self._open(app, first)

        assert editor.saved_path == second
        assert len(editor.pages) == 2

    def test_setting_allows_a_file_in_two_tabs(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-12: with the setting on, each open adds a tab."""
        app = make_app()
        current = app.controller.settings
        app.controller.apply_settings(
            replace(current, editor=replace(current.editor, allow_duplicate_files=True))
        )
        path = self._picture(tmp_path, "first.png")
        self._open(app, path)

        editor = self._open(app, path)

        assert len(editor.pages) == 2

    def test_closed_file_opens_again(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TAB-12: only open tabs count."""
        app = make_app()
        path = self._picture(tmp_path, "first.png")
        assert self._open(app, path).close_tab()

        editor = self._open(app, path)

        assert editor.isVisible()
        assert len(editor.pages) == 1


class TestRememberedStyles:
    """Style choices carry over to the next screenshot."""

    def _open(self, app: App, qtbot: QtBot) -> EditorWindow:
        """Capture and return the new editor."""
        before = len(app.controller.workspace.documents)
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.workspace.documents) == before + 1)
        return app.controller.editors[-1]

    @staticmethod
    def _pick_fill(editor: EditorWindow, hex_color: str) -> None:
        """Choose a fill from the style bar's palette menu, as a user would."""
        button = next(
            b for b in editor.findChildren(ColorButton) if b.toolTip() == "Fill color"
        )
        menu = button.menu()
        assert menu is not None
        menu.aboutToShow.emit()  # As it does before it lists the colors
        action = next(a for a in menu.actions() if a.text() == hex_color)
        action.trigger()

    def test_fill_chosen_once_is_used_next_time(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-SEL-11: a fill picked for rectangles is the default in the next editor."""
        app = make_app()
        first = self._open(app, qtbot)
        first.activate_tool(ToolId.RECTANGLE)
        self._pick_fill(first, "Yellow")
        first.close()

        second = self._open(app, qtbot)

        fill = second.session.styles.get(ToolId.RECTANGLE).fill
        assert fill == Color(0xFF, 0xEB, 0x3B)

    def test_new_defaults_in_settings_replace_remembered_choices(
        self, make_app: AppFactory, qtbot: QtBot
    ) -> None:
        """UX-SEL-11: changing editor defaults in Settings resets remembered styles."""
        app = make_app()
        first = self._open(app, qtbot)
        first.activate_tool(ToolId.RECTANGLE)
        self._pick_fill(first, "Yellow")
        current = app.controller.settings
        green = Color(0, 160, 0)
        app.controller.apply_settings(
            replace(current, editor=replace(current.editor, stroke_color=green))
        )

        second = self._open(app, qtbot)

        rectangle = second.session.styles.get(ToolId.RECTANGLE)
        assert rectangle.stroke == green
        assert rectangle.fill.is_transparent


class TestOpeningImages:
    """Opening files."""

    def test_open_image_file_and_reject_bad_file(
        self, make_app: AppFactory, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """UX-OUT-06: images open in an editor; unreadable files are reported."""
        caplog.set_level(logging.INFO)
        app = make_app()
        good = tmp_path / "pic.png"
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(0xFF00FF)
        image.save(str(good))
        bad = tmp_path / "notes.png"
        bad.write_text("not an image", encoding="utf-8")

        opened = app.controller.open_image(good)
        rejected = app.controller.open_image(bad)

        assert opened is not None
        assert opened.saved_path == good
        assert rejected is None
        assert "Could not open image" in caplog.text

    def test_second_launch_forwards_files_to_running_instance(
        self, make_app: AppFactory, tmp_path: Path, qtbot: QtBot
    ) -> None:
        """UX-TRY-01: a second launch hands its files to the running instance."""
        app = make_app()
        name = f"verdiclip-test-{uuid.uuid4().hex}"
        primary = SingleInstance(name)
        assert primary.listen()
        primary.message_received.connect(app.controller.handle_forwarded)
        picture = tmp_path / "forwarded.png"
        QImage(20, 20, QImage.Format.Format_RGB32).save(str(picture))

        sender = QProcess()
        script = (
            "import sys; from PySide6.QtCore import QCoreApplication;"
            "app = QCoreApplication(sys.argv);"
            "from verdiclip.shell.instance import SingleInstance;"
            "sys.exit(0 if SingleInstance(sys.argv[1]).forward(sys.argv[2:]) else 3)"
        )

        sender.start(sys.executable, ["-c", script, name, str(picture)])

        qtbot.waitUntil(lambda: len(app.controller.editors) == 1, timeout=10_000)
        sender.waitForFinished(5_000)
        assert sender.exitCode() == 0
        primary.close()

    def test_no_running_instance_means_no_forwarding(self) -> None:
        """When nothing is running, the launch becomes the primary instance.

        UX-TRY-01.
        """
        assert not SingleInstance(f"verdiclip-test-{uuid.uuid4().hex}").forward([])


class TestExit:
    """Leaving the app."""

    def test_exit_quits_with_nothing_open(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exit with no editors quits at once.

        UX-TRY-05.
        """
        app = make_app()
        quits: list[bool] = []
        monkeypatch.setattr(QApplication, "quit", lambda: quits.append(True))

        app.controller.request_exit()

        assert quits == [True]

    def test_exit_stops_when_an_editor_refuses_to_close(
        self, make_app: AppFactory, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
    ) -> None:
        """Exit asks about undelivered work and Cancel keeps everything open.

        UX-TRY-05.
        """
        app = make_app()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        editor.session.history.execute(
            SetCrop(editor.session.document.crop, Rect(0, 0, 10, 10))
        )
        monkeypatch.setattr(ClosePrompt, "ask", lambda *_: CloseChoice.CANCEL)
        quits: list[bool] = []
        monkeypatch.setattr(QApplication, "quit", lambda: quits.append(True))

        app.controller.request_exit()

        assert editor.isVisible()
        assert quits == []


def test_capture_objects_are_complete(make_app: AppFactory, qtbot: QtBot) -> None:
    """Captures carry a title and timestamp for naming files."""
    app = make_app()

    with qtbot.waitSignal(app.controller.capture.captured) as signal:
        app.press_hotkey("window")

    capture = CaptureOf.signal(signal)
    assert capture.title == "Notepad"
    assert capture.taken_at.tzinfo is not None


@dataclass(slots=True)
class Balloons:
    """Tray balloons shown, as (title, message, warning)."""

    shown: list[tuple[str, str, bool]] = field(default_factory=list)

    def titles(self) -> list[str]:
        """Return the titles in order."""
        return [title for title, _, _ in self.shown]


@pytest.fixture
def balloons(monkeypatch: pytest.MonkeyPatch) -> Balloons:
    """Show the tray (there's none offscreen) and record its balloons."""
    recorded = Balloons()

    def show(
        _tray: TrayIcon,
        title: str,
        message: str,
        icon: QSystemTrayIcon.MessageIcon,
        _ms: int,
    ) -> None:
        warning = icon == QSystemTrayIcon.MessageIcon.Warning
        recorded.shown.append((title, message, warning))

    monkeypatch.setattr(TrayIcon, "isVisible", lambda _tray: True)
    monkeypatch.setattr(TrayIcon, "showMessage", show)
    return recorded


@dataclass(slots=True)
class Updates:
    """An updater over a fake PyPI and helper launch, for a 0.10.0 uv tool."""

    feed: FakeFeed
    spawns: Spawns
    folder: Path
    updater: Updater
    quits: list[bool]


@pytest.fixture
def updates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Updates:
    """Return an updater whose latest release is 0.11.0; quitting is recorded."""
    feed, spawns = FakeFeed("0.11.0"), Spawns()
    folder = tmp_path / "update"
    kind = InstallKind.UV_TOOL
    updater = Updater(
        Installation(kind, "0.10.0", Path("C:/tools/verdiclip/python.exe")),
        feed,
        UpdateLauncher(folder, spawns),
        UpdatePlanner({"uv": "C:/uv/uv.exe"}.get, home=tmp_path),
    )
    quits: list[bool] = []
    monkeypatch.setattr(QApplication, "quit", lambda: quits.append(True))
    return Updates(feed, spawns, folder, updater, quits)


@pytest.fixture
def check_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the automatic check right after start instead of a minute later."""
    monkeypatch.setattr(controller_module, "FIRST_CHECK_MS", 0)


@pytest.fixture
def check_often(monkeypatch: pytest.MonkeyPatch) -> None:
    """Check right after start and every millisecond after that."""
    monkeypatch.setattr(controller_module, "FIRST_CHECK_MS", 0)
    monkeypatch.setattr(controller_module, "CHECK_INTERVAL_MS", 1)


class TestUpdates:
    """Finding, installing, and reporting newer releases."""

    @staticmethod
    def status() -> QMessageBox:
        """Return the manual-check window a user can see."""
        return next(
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, QMessageBox)
            and widget.objectName() == "manual-update-status"
            and widget.isVisible()
        )

    @pytest.mark.parametrize("latest", ["0.10.0", "0.11.0"])
    @pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
    def test_manual_progress_then_persistent_result(
        self,
        make_app: AppFactory,
        updates: Updates,
        latest: str,
        theme: Theme,
        snapshot_dir: Path | None,
    ) -> None:
        """UX-TRY-11: a slow check stays visible, coalesces clicks, and finishes."""
        updates.feed.deferred = True
        settings = Settings()
        settings = replace(
            settings, appearance=replace(settings.appearance, theme=theme)
        )
        app = make_app(settings, updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        assert box.windowTitle() == "Checking for updates", "Progress must appear now"
        assert "PyPI" in box.text(), "Progress must explain what is being checked"
        action = app.controller.tray.action("update")
        assert action.text() == "Checking for updates..."
        assert not action.isEnabled(), "Repeated clicks must not start parallel checks"
        app.controller.check_for_updates()
        assert updates.feed.fetches == 1, "Direct duplicate requests must also coalesce"
        app.controller.tray.rebuild_menu({})
        assert not app.controller.tray.action("update").isEnabled()
        if snapshot_dir is not None:
            box.grab().save(str(snapshot_dir / f"{theme}-update-{latest}-checking.png"))
        box.close()
        updates.feed.fetched.emit(latest)
        assert self.status() is box, (
            "Completion must remain visible even if progress closed"
        )
        expected = (
            "VerdiClip is up to date" if latest == "0.10.0" else "Update available"
        )
        assert box.windowTitle() == expected
        assert latest in box.text(), "The result must identify the release"
        assert app.controller.tray.action("update").isEnabled()
        assert updates.spawns.calls == [], "Checking must not install anything"
        assert updates.quits == [], "Checking must keep the app running"
        if snapshot_dir is not None:
            box.grab().save(str(snapshot_dir / f"{theme}-update-{latest}-result.png"))

    @pytest.mark.parametrize("latest", ["0.10.0", "0.11.0"])
    def test_check_window_keeps_its_width_and_place_for_the_result(
        self, make_app: AppFactory, updates: Updates, latest: str
    ) -> None:
        """UX-TRY-11: the result replaces the progress without moving the window."""
        updates.feed.deferred = True
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        before = box.geometry()
        updates.feed.fetched.emit(latest)
        after = box.geometry()
        assert after.width() == before.width(), "The result must not change the width"
        assert (after.center() - before.center()).manhattanLength() <= 1

    def test_check_window_grows_around_its_center(
        self, make_app: AppFactory, updates: Updates
    ) -> None:
        """UX-TRY-11: a long error enlarges the window evenly, wherever it is."""
        updates.feed.deferred = True
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        box.move(box.pos() + QPoint(40, 30))
        before = box.geometry()
        updates.feed.failed.emit("Network unavailable. " * 30)
        after = box.geometry()
        assert after.height() > before.height(), "The long error must need more room"
        assert (after.center() - before.center()).manhattanLength() <= 2

    @pytest.mark.parametrize("edge", ["top", "bottom"])
    def test_check_window_grows_within_the_screen(
        self, make_app: AppFactory, updates: Updates, edge: str
    ) -> None:
        """UX-TRY-11: growing beside a screen edge keeps the whole window in reach."""
        updates.feed.deferred = True
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        screen = box.screen().availableGeometry()
        frame = box.frameGeometry()
        box.move(
            frame.left(),
            screen.top() if edge == "top" else screen.bottom() + 1 - frame.height(),
        )
        updates.feed.failed.emit("Network unavailable. " * 30)
        assert box.frameGeometry().height() > frame.height(), "It must have grown"
        assert screen.contains(box.frameGeometry())

    def test_manual_failure_releases_progress_and_allows_retry(
        self,
        make_app: AppFactory,
        updates: Updates,
    ) -> None:
        """UX-TRY-11: failure stays visible and the next click can succeed."""
        updates.feed.deferred = True
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        updates.feed.failed.emit("Network unavailable")
        box = self.status()
        assert box.windowTitle() == "Could not check for updates"
        assert "Network unavailable" in box.text()
        assert "try again" in box.text()
        assert app.controller.tray.action("update").isEnabled()
        updates.feed.deferred = False
        updates.feed.latest = "0.10.0"
        app.controller.tray.action("update").trigger()
        assert updates.feed.fetches == 2
        assert box.windowTitle() == "VerdiClip is up to date"

    def test_synchronous_check_error_restores_retry(
        self,
        make_app: AppFactory,
        updates: Updates,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """UX-TRY-11: a request that cannot start cannot leave progress stuck."""

        def fail() -> None:
            """Simulate failure before a network reply exists."""
            raise UpdateError("Cannot start update check")

        monkeypatch.setattr(updates.updater, "check", fail)
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        assert self.status().windowTitle() == "Could not check for updates"
        assert "Cannot start" in self.status().text()
        assert app.controller.tray.action("update").isEnabled()

    @pytest.mark.parametrize(
        ("kind", "version"),
        [(InstallKind.UNKNOWN, "0.0.0"), (InstallKind.CHECKOUT, "0.12.0b1")],
    )
    def test_development_build_is_explicitly_unsupported(
        self,
        make_app: AppFactory,
        tmp_path: Path,
        kind: InstallKind,
        version: str,
    ) -> None:
        """UX-TRY-11: unidentifiable/beta builds must never claim to be current."""
        feed, spawns = FakeFeed(), Spawns()
        updater = Updater(
            Installation(kind, version, PYTHONW),
            feed,
            UpdateLauncher(tmp_path / "update", spawns),
        )
        app = make_app(updater=updater)
        app.controller.tray.action("update").trigger()
        assert self.status().windowTitle() == "Update check unavailable"
        assert "development" in self.status().text()
        assert feed.fetches == 0, "An incomparable build must not check the stable feed"
        assert app.controller.tray.action("update").isEnabled()
        assert spawns.calls == [], "An unsupported build must not launch an updater"

    def test_numeric_checkout_checks_the_stable_release(
        self,
        make_app: AppFactory,
        tmp_path: Path,
    ) -> None:
        """UX-TRY-11: a supported repository build still checks PyPI normally."""
        feed = FakeFeed("0.11.0")
        updater = Updater(
            Installation(InstallKind.CHECKOUT, "0.11.0", PYTHONW, tmp_path),
            feed,
            UpdateLauncher(tmp_path / "update", Spawns()),
        )
        app = make_app(updater=updater)
        app.controller.tray.action("update").trigger()
        assert self.status().windowTitle() == "VerdiClip is up to date"
        assert "latest stable release is 0.11.0" in self.status().text()
        assert feed.fetches == 1

    def test_no_updater_no_menu_entry(self, make_app: AppFactory) -> None:
        """Without an updater the tray offers no update entry."""
        app = make_app()

        with pytest.raises(KeyError):
            app.controller.tray.action("update")
        app.controller.check_for_updates()  # Nothing to do, nothing breaks
        app.controller.install_update(manual=True)

    def test_menu_check_says_up_to_date(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """Check for updates reports when nothing newer exists.

        UX-TRY-11.
        """
        updates.feed.latest = "0.10.0"
        app = make_app(updater=updates.updater)
        action = app.controller.tray.action("update")
        assert action.text() == "Check for updates"

        action.trigger()

        assert balloons.shown == [
            (
                "VerdiClip is up to date",
                "You have 0.10.0; the latest release is 0.10.0.",
                False,
            )
        ]
        assert app.controller.tray.action("update").text() == "Check for updates"

    def test_menu_check_offers_and_click_installs(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """A newer release is offered; clicking the balloon installs it.

        UX-TRY-11, UX-TRY-12.
        """
        app = make_app(updater=updates.updater)

        app.controller.tray.action("update").trigger()

        assert balloons.titles() == ["Update available"]
        assert "0.11.0 is available" in balloons.shown[0][1]
        assert (
            app.controller.tray.action("update").text() == "Install VerdiClip 0.11.0…"
        )
        assert updates.spawns.calls == []
        app.controller.tray.messageClicked.emit()
        assert len(updates.spawns.calls) == 1
        assert updates.quits == [True]
        plan = json.loads((updates.folder / "plan.json").read_text(encoding="utf-8"))
        assert plan["target"] == "0.11.0"
        assert plan["steps"] == [["C:/uv/uv.exe", "tool", "upgrade", "verdiclip"]]
        assert plan["relaunch"] == LaunchCommand(PYTHONW, "-m verdiclip").command_line

    @pytest.mark.parametrize("choice", ["Install now", "Later"])
    def test_check_window_installs_or_defers(
        self, make_app: AppFactory, updates: Updates, choice: str
    ) -> None:
        """The result window installs a found release, or leaves it (#124).

        UX-TRY-11, UX-TRY-12.
        """
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        assert box.windowTitle() == "Update available"
        labels = [button.text() for button in box.buttons()]
        assert sorted(labels) == ["Install now", "Later"]
        assert box.defaultButton().text() == "Install now"
        assert updates.spawns.calls == [], "Showing the offer must not install"

        next(b for b in box.buttons() if b.text() == choice).click()

        if choice == "Install now":
            assert len(updates.spawns.calls) == 1
            assert updates.quits == [True]
        else:
            assert updates.spawns.calls == []
            assert updates.quits == []
            assert not box.isVisible()
            assert (
                app.controller.tray.action("update").text()
                == "Install VerdiClip 0.11.0…"
            ), "Later keeps the release offered in the tray"

    def test_check_window_reverts_to_ok_after_an_offer(
        self, make_app: AppFactory, updates: Updates
    ) -> None:
        """A later status reuses the window without a stale Install button."""
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        box = self.status()
        next(b for b in box.buttons() if b.text() == "Later").click()
        app.controller._show_update_status("Could not check for updates", "Offline")
        box = self.status()
        assert [b.text() for b in box.buttons()] == ["OK"]
        assert not [
            widget
            for widget in QApplication.topLevelWidgets()
            if widget.isVisible() and widget is not box
        ], "Replaced buttons must not linger as stray windows"
        box.buttons()[0].click()
        assert updates.spawns.calls == []

    def test_install_entry_installs_a_found_release(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """Once found, the menu entry installs without checking again.

        UX-TRY-12.
        """
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        fetches = updates.feed.fetches

        app.controller.tray.action("update").trigger()

        assert updates.feed.fetches == fetches
        assert updates.quits == [True]
        assert balloons.titles() == ["Update available"]

    def test_failed_menu_check_says_why(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """A check the user asked for reports why it failed.

        UX-TRY-11.
        """
        updates.feed.error = "Host pypi.org not found"
        app = make_app(updater=updates.updater)

        app.controller.tray.action("update").trigger()

        assert balloons.shown == [
            ("Could not check for updates", "Host pypi.org not found", True)
        ]

    @pytest.mark.usefixtures("check_at_once")
    def test_failed_automatic_check_is_quiet(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, qtbot: QtBot
    ) -> None:
        """A periodic check that fails only logs.

        UX-TRY-11.
        """
        updates.feed.error = "offline"
        make_app(updater=updates.updater)

        qtbot.waitUntil(lambda: updates.feed.fetches == 1)

        assert balloons.shown == []

    @pytest.mark.usefixtures("check_at_once")
    def test_automatic_check_finding_nothing_is_quiet(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, qtbot: QtBot
    ) -> None:
        """A periodic check that finds no newer release says nothing.

        UX-TRY-11.
        """
        updates.feed.latest = "0.10.0"
        app = make_app(updater=updates.updater)

        qtbot.waitUntil(lambda: updates.feed.fetches == 1)

        assert balloons.shown == []
        assert updates.quits == []
        assert app.controller.tray.action("update").text() == "Check for updates"

    @pytest.mark.usefixtures("check_at_once")
    def test_automatic_install_when_idle(
        self, make_app: AppFactory, updates: Updates, qtbot: QtBot
    ) -> None:
        """With nothing open, a found release installs by itself.

        UX-TRY-12.
        """
        make_app(updater=updates.updater)

        qtbot.waitUntil(lambda: updates.quits == [True])

        assert len(updates.spawns.calls) == 1

    @pytest.mark.usefixtures("check_at_once")
    def test_automatic_install_waits_for_the_last_editor(
        self, make_app: AppFactory, updates: Updates, qtbot: QtBot
    ) -> None:
        """An open editor holds the update back until it closes.

        UX-TRY-12.
        """
        app = make_app(updater=updates.updater)
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        qtbot.waitUntil(lambda: updates.feed.fetches == 1)
        qtbot.wait(20)
        assert updates.quits == []

        editor = app.controller.editors[0]
        editor.session.history.mark_delivered()
        editor.close()

        qtbot.waitUntil(lambda: updates.quits == [True])
        assert len(updates.spawns.calls) == 1

    @pytest.mark.usefixtures("check_at_once")
    @pytest.mark.parametrize(
        "turned_off", [UpdateSettings(install=False), UpdateSettings(check=False)]
    )
    def test_deferred_install_is_dropped_when_turned_off(
        self,
        make_app: AppFactory,
        updates: Updates,
        qtbot: QtBot,
        turned_off: UpdateSettings,
    ) -> None:
        """Turning updates off while one waits for idle cancels it.

        UX-TRY-12.
        """
        app = make_app(updater=updates.updater)
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        qtbot.waitUntil(lambda: updates.feed.fetches == 1)

        app.controller.apply_settings(replace(Settings(), updates=turned_off))
        editor = app.controller.editors[0]
        editor.session.history.mark_delivered()
        editor.close()
        qtbot.waitUntil(lambda: not app.controller.editors)
        qtbot.wait(50)

        assert updates.quits == []
        assert updates.spawns.calls == []

    @pytest.mark.usefixtures("check_at_once")
    def test_automatic_install_waits_for_a_capture(
        self,
        make_app: AppFactory,
        updates: Updates,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A selection in progress holds the update back too.

        UX-TRY-12.
        """
        monkeypatch.setattr(controller_module, "IDLE_RETRY_MS", 10)
        app = make_app(updater=updates.updater)
        app.controller.capture.capture_region()
        assert app.controller.capture.is_selecting

        qtbot.waitUntil(lambda: updates.feed.fetches == 1)
        qtbot.wait(50)
        assert updates.quits == []

        app.controller.capture.cancel()
        qtbot.waitUntil(lambda: updates.quits == [True])

    @pytest.mark.usefixtures("check_often")
    def test_automatic_check_with_install_off_offers_once(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, qtbot: QtBot
    ) -> None:
        """Without auto-install, each release is offered once, not every check.

        UX-TRY-11.
        """
        settings = replace(Settings(), updates=UpdateSettings(install=False))
        make_app(settings, updater=updates.updater)

        qtbot.waitUntil(lambda: updates.feed.fetches >= 3)

        assert balloons.titles() == ["Update available"]
        assert updates.quits == []

    @pytest.mark.usefixtures("check_at_once")
    def test_checking_off_never_checks(
        self, make_app: AppFactory, updates: Updates, qtbot: QtBot
    ) -> None:
        """With checking off, nothing is fetched; turning it on starts checks.

        UX-TRY-11.
        """
        off = replace(Settings(), updates=UpdateSettings(check=False))
        app = make_app(off, updater=updates.updater)
        qtbot.wait(50)
        assert updates.feed.fetches == 0

        app.controller.apply_settings(
            replace(off, updates=UpdateSettings(install=False))
        )

        qtbot.waitUntil(lambda: updates.feed.fetches == 1)
        app.controller.apply_settings(off)
        fetches = updates.feed.fetches
        qtbot.wait(50)
        assert updates.feed.fetches == fetches

    def test_install_that_cannot_run_says_why(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, tmp_path: Path
    ) -> None:
        """An install VerdiClip can't update explains and keeps running.

        UX-TRY-12.
        """
        updater = Updater(
            Installation(InstallKind.UNKNOWN, "0.10.0", Path("python.exe")),
            updates.feed,
            UpdateLauncher(tmp_path / "update", updates.spawns),
        )
        app = make_app(updater=updater)
        app.controller.tray.action("update").trigger()

        app.controller.tray.messageClicked.emit()

        assert balloons.titles() == [
            "Update available",
            "VerdiClip 0.11.0 is available",
        ]
        _title, message, warning = balloons.shown[1]
        assert "update it the way you installed it" in message
        assert warning
        assert updates.spawns.calls == []
        assert updates.quits == []

    @pytest.mark.usefixtures("check_often")
    def test_automatic_refusal_is_reported_once(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, qtbot: QtBot
    ) -> None:
        """An install that can't update itself says why once per release.

        UX-TRY-12.
        """
        updater = Updater(
            Installation(InstallKind.UNKNOWN, "0.10.0", Path("python.exe")),
            updates.feed,
            UpdateLauncher(updates.folder, updates.spawns),
        )
        make_app(updater=updater)

        qtbot.waitUntil(lambda: updates.feed.fetches >= 3)

        assert balloons.titles() == ["VerdiClip 0.11.0 is available"]
        assert updates.quits == []

    @pytest.mark.parametrize("arrival", ["before", "during_prepare"])
    @pytest.mark.parametrize("kind", ["document", "capture", "dialog"])
    def test_automatic_install_never_closes_arriving_work(
        self,
        make_app: AppFactory,
        updates: Updates,
        monkeypatch: pytest.MonkeyPatch,
        arrival: str,
        kind: str,
    ) -> None:
        """Both automatic admission boundaries preserve work without prompts."""
        updates.updater.check()
        app = make_app(updater=updates.updater)
        dialog = QDialog()
        prepare = updates.updater.prepare

        def arrive() -> None:
            if kind == "document":
                app.press_hotkey("fullscreen")
            elif kind == "capture":
                app.press_hotkey("region")
            else:
                dialog.show()

        def prepare_with_arrival(relaunch: str) -> UpdatePlan:
            plan = prepare(relaunch)
            arrive()
            return plan

        def forbidden_close() -> bool:
            pytest.fail("Automatic update must not close arriving work")

        monkeypatch.setattr(app.controller, "_close_editors", forbidden_close)
        if arrival == "before":
            arrive()
        else:
            monkeypatch.setattr(updates.updater, "prepare", prepare_with_arrival)
        try:
            app.controller.install_update(manual=False)
            assert updates.spawns.calls == []
            assert updates.quits == []
            assert app.controller._idle_timer.isActive()
            if kind == "document":
                assert len(app.controller.workspace.documents) == 1
            elif kind == "capture":
                assert app.controller.capture.is_selecting
            else:
                assert dialog.isVisible()
        finally:
            app.controller.capture.cancel()
            dialog.close()

    def test_manual_install_keeps_unsaved_work(
        self,
        make_app: AppFactory,
        updates: Updates,
        qtbot: QtBot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An editor that keeps its unsaved work cancels the update.

        UX-TRY-12, UX-G-06.
        """
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()
        app.press_hotkey("fullscreen")
        qtbot.waitUntil(lambda: len(app.controller.editors) == 1)
        editor = app.controller.editors[0]
        editor.session.history.execute(
            SetCrop(editor.session.document.crop, Rect(0, 0, 10, 10))
        )
        monkeypatch.setattr(ClosePrompt, "ask", lambda *_: CloseChoice.CANCEL)

        app.controller.tray.action("update").trigger()

        assert editor in app.controller.editors
        assert not editor.session.history.is_delivered
        assert updates.spawns.calls == []
        assert updates.quits == []

    def test_helper_that_cannot_start_keeps_running(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """If the helper can't start, VerdiClip says so and doesn't quit.

        UX-TRY-12.
        """
        updates.spawns.error = OSError("blocked")
        app = make_app(updater=updates.updater)
        app.controller.tray.action("update").trigger()

        app.controller.tray.action("update").trigger()

        assert balloons.shown[-1] == (
            "Could not update VerdiClip",
            "Could not start the updater: blocked",
            True,
        )
        assert updates.quits == []

    def test_restart_reports_the_update(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons
    ) -> None:
        """The restarted app says the update worked, once.

        UX-TRY-12.
        """
        write_result(
            updates.folder,
            ok=True,
            previous="0.9.0",
            target="0.10.0",
            installed="0.10.0",
        )

        make_app(updater=updates.updater)
        make_app(updater=updates.updater)

        assert balloons.shown == [
            ("VerdiClip updated", "Updated from 0.9.0 to 0.10.0.", False)
        ]

    @pytest.mark.usefixtures("check_at_once")
    def test_failed_update_is_reported_and_not_retried(
        self, make_app: AppFactory, updates: Updates, balloons: Balloons, qtbot: QtBot
    ) -> None:
        """A failed update says why; the same release is offered, not retried.

        UX-TRY-12.
        """
        write_result(
            updates.folder,
            ok=False,
            previous="0.10.0",
            target="0.11.0",
            message="uv failed with exit code 2",
            log="update.log",
        )

        make_app(updater=updates.updater)
        qtbot.waitUntil(lambda: updates.feed.fetches == 1)

        assert balloons.shown[0] == (
            "VerdiClip update failed",
            "uv failed with exit code 2. VerdiClip is still 0.10.0. "
            "Details: update.log",
            True,
        )
        assert balloons.titles()[1:] == ["Update available"]
        assert updates.quits == []


class TestAutomation:
    """UX-TRY-13: the CLI reads open images through `verdiclip ctl`."""

    @staticmethod
    def ask(server: ControlServer, method: str, **params: object) -> Response:
        """Send one request line as `verdiclip ctl` would and decode the answer."""
        line = Request(method, dict(params), ident=1).encode()  # ty: ignore[invalid-argument-type]
        return Response.decode(server.respond(line))

    def test_open_tabs_are_listed_and_rendered_with_unsaved_edits(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-13: a tool sees every open image, edits included, until it's off."""
        app = make_app()
        picture = tmp_path / "picture.png"
        QImage(40, 30, QImage.Format.Format_RGB32).save(str(picture))
        editor = app.controller.open_image(picture)
        assert editor is not None
        editor.session.history.execute(SetCrop(Rect(0, 0, 40, 30), Rect(5, 5, 20, 10)))
        server = ControlServer(
            AutomationHandlers(
                app.controller.workspace, previews=PreviewFolder(tmp_path / "pv")
            ),
            name="unused",
            enabled=lambda: app.controller.automation_enabled,
        )

        listed = self.ask(server, "list")
        rendered = self.ask(server, "render", grid=10)
        current = app.controller.settings
        app.controller.apply_settings(
            replace(current, integration=replace(current.integration, automation=False))
        )
        refused = self.ask(server, "list")

        assert listed.result is not None
        documents = listed.result["documents"]
        assert isinstance(documents, list)
        assert len(documents) == 1
        entry = documents[0]
        assert isinstance(entry, dict)
        assert (
            entry["title"],
            entry["unsaved"],
            entry["active"],
            entry["editing"],
        ) == ("picture.png", True, True, False)
        assert rendered.result is not None
        image = QImage(str(rendered.result["path"]))
        assert (image.width(), image.height()) == (20, 10)
        assert rendered.result["origin"] == [5, 5]
        assert refused.error is not None
        assert refused.error.code is ErrorCode.DISABLED
        assert "Settings" in refused.error.message

    def test_ai_edits_wait_for_the_user_and_undo_as_one_step(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-14: a batch is one "CLI: …" undo step, never mid-drag."""
        app = make_app()
        picture = tmp_path / "picture.png"
        QImage(200, 150, QImage.Format.Format_RGB32).save(str(picture))
        editor = app.controller.open_image(picture)
        assert editor is not None
        server = ControlServer(
            AutomationHandlers(app.controller.workspace), name="unused"
        )
        box = {
            "op": "add",
            "annotation": {"kind": "rectangle", "rect": [10, 10, 50, 40]},
        }
        viewport = editor.canvas.viewport()
        middle = QPoint(viewport.width() // 2, viewport.height() // 2)

        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=middle)
        during = self.ask(server, "apply", ops=[box], label="Box it")
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=middle)
        applied = self.ask(server, "apply", ops=[box, box], label="Box it")
        menu = editor.action("undo").text().replace("&", "")
        undone = self.ask(server, "undo", only_cli=True)

        assert during.error is not None
        assert during.error.code is ErrorCode.BUSY
        assert applied.result is not None
        assert len(applied.result["added"]) == 2  # ty: ignore[invalid-argument-type]
        assert menu == "Undo CLI: Box it"
        assert undone.result is not None
        assert editor.session.document.annotations == ()

    def test_skill_installs_for_the_chosen_agent_without_the_app(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """UX-TRY-15: install-skill writes the shipped skill and says where."""
        code = Application().run(
            ["ctl", "install-skill", "--agent", "codex", "--dir", str(tmp_path)]
        )

        printed = json.loads(capsys.readouterr().out)
        target = tmp_path / "verdiclip" / "SKILL.md"
        assert code == 0
        assert printed["installed"] == [
            {"agent": "codex", "path": str(target.resolve()), "replaced": False}
        ]
        assert "verdiclip ctl --help" in target.read_text(encoding="utf-8")

    def test_cli_opens_replaces_saves_and_copies_images(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-16: open, set_image, save and copy act like the editor's own."""
        app = make_app()
        picture = tmp_path / "picture.png"
        QImage(40, 30, QImage.Format.Format_RGB32).save(str(picture))
        replacement = QImage(80, 60, QImage.Format.Format_RGB32)
        replacement.fill(0x00FF00)
        new_pixels = tmp_path / "new.png"
        replacement.save(str(new_pixels))
        server = ControlServer(
            AutomationHandlers(
                app.controller.workspace, opener=app.controller.open_file
            ),
            name="unused",
        )
        target = tmp_path / "result.png"
        clipboard = QGuiApplication.clipboard()
        assert clipboard is not None
        clipboard.clear()

        opened = self.ask(server, "open", path=str(picture))
        missing = self.ask(server, "open", path=str(tmp_path / "gone.png"))
        replaced = self.ask(
            server, "apply", ops=[{"op": "set_image", "path": str(new_pixels)}]
        )
        dirty = self.ask(server, "get")
        saved = self.ask(server, "save", path=str(target))
        copied = self.ask(server, "copy")
        clean = self.ask(server, "get")

        assert opened.result is not None
        assert (opened.result["title"], opened.result["unsaved"]) == (
            "picture.png",
            False,
        )
        assert missing.error is not None
        assert missing.error.code is ErrorCode.NOT_FOUND
        assert replaced.result is not None
        assert dirty.result is not None
        assert dirty.result["unsaved"] is True
        assert saved.result is not None
        written = QImage(str(target))
        assert (written.width(), written.height()) == (80, 60)
        assert written.pixelColor(1, 1).green() == 255
        assert copied.result is not None
        assert clipboard.image().width() == 80
        assert clean.result is not None
        assert clean.result["unsaved"] is False

    def test_cli_open_reports_the_new_image_while_a_menu_is_open(
        self, make_app: AppFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TRY-16: a tab opened behind a menu is still the one `open` returns."""
        app = make_app()
        first = tmp_path / "first.png"
        second = tmp_path / "second.png"
        QImage(40, 30, QImage.Format.Format_RGB32).save(str(first))
        QImage(50, 20, QImage.Format.Format_RGB32).save(str(second))
        app.controller.open_image(first)
        monkeypatch.setattr(Workspace, "_protected_ui", staticmethod(lambda: True))

        record = app.controller.open_file(second)

        assert record.saved_path == second
        assert record.session.document.image.width() == 50
        assert len(app.controller.workspace.documents) == 2

    def test_a_lost_mouse_release_does_not_block_ai_edits(
        self, make_app: AppFactory, tmp_path: Path
    ) -> None:
        """UX-TRY-14: a release the canvas missed does not leave the image busy."""
        app = make_app()
        picture = tmp_path / "picture.png"
        QImage(200, 150, QImage.Format.Format_RGB32).save(str(picture))
        editor = app.controller.open_image(picture)
        assert editor is not None
        server = ControlServer(
            AutomationHandlers(app.controller.workspace), name="unused"
        )
        viewport = editor.canvas.viewport()
        middle = QPoint(viewport.width() // 2, viewport.height() // 2)
        elsewhere = QWidget()

        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=middle)
        QTest.mouseRelease(elsewhere, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
        listed = self.ask(server, "list")

        assert listed.result is not None
        documents = listed.result["documents"]
        assert isinstance(documents, list)
        entry = documents[0]
        assert isinstance(entry, dict)
        assert entry["editing"] is False
