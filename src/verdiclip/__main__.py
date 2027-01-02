"""Application entry point: tray app, headless capture, or open-in-editor."""

from __future__ import annotations

import logging
import signal
import sys
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import FrameType
from typing import Final

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from verdiclip import APP_NAME, VERSION
from verdiclip.automation.command import run_ctl
from verdiclip.automation.handlers import AutomationHandlers
from verdiclip.automation.server import ControlServer
from verdiclip.capture.grabber import MssScreenSource
from verdiclip.capture.models import ScreenLayout
from verdiclip.cli import CliRequest, Command, CommandLine, HeadlessMode
from verdiclip.document.admission import CaptureProvenance
from verdiclip.exceptions import AppError, CaptureError
from verdiclip.output.delivery import ImageDelivery
from verdiclip.platform.app_id import set_process_app_id
from verdiclip.platform.associations import FileAssociations
from verdiclip.platform.hotkeys import HotkeyService
from verdiclip.platform.keyboard_hook import LowLevelKeyboardHook
from verdiclip.platform.shortcuts import (
    KnownFolder,
    ShellLinkBackend,
    ShortcutRegistration,
)
from verdiclip.platform.startup import StartupRegistration, WinRegRunKey
from verdiclip.platform.windows import WindowLocator
from verdiclip.recording.devices import DesktopDevices
from verdiclip.settings import SettingsStore
from verdiclip.shell.controller import AppController, ShellIntegration
from verdiclip.shell.instance import NEW_WINDOW_ARGUMENT, SingleInstance
from verdiclip.shell.popup_corners import PopupCorners
from verdiclip.shell.tooltips import TooltipWrapper
from verdiclip.startup_lifetime import StartupLifetime
from verdiclip.update.feed import ReleaseFeed
from verdiclip.update.install import Installation
from verdiclip.update.service import UpdateLauncher, Updater

logger = logging.getLogger(__name__)

SIGNAL_POLL_MS: Final = 200
LOG_BYTES: Final = 2 * 1024 * 1024


class Application:
    """Wire settings, logging, and services, then run the requested command."""

    def __init__(self) -> None:
        self._signal_timer: QTimer | None = None
        self._sigint_handler: Callable[[int, FrameType | None], None] | None = None
        self._previous_sigint: (
            int | Callable[[int, FrameType | None], object] | None
        ) = None

    @classmethod
    def main(cls, argv: Sequence[str] | None = None) -> None:
        """Run and exit with the resulting status code."""
        sys.exit(cls().run(argv))

    def run(self, argv: Sequence[str] | None = None) -> int:
        """Run once and return a process exit code."""
        request = CommandLine().parse(argv)
        if request.command is Command.CTL:
            # Answer quickly for scripts: no logging setup, no Qt application
            return run_ctl(request.method, request.params, sys.stdout, sys.stderr)
        store = SettingsStore(SettingsStore.default_path())
        self._configure_logging(request.log_level, store.path.parent / "logs")
        try:
            if request.command is Command.CAPTURE:
                return self._run_capture(request, store)
            return self._run_gui(request, store)
        except AppError:
            logger.exception("%s failed", APP_NAME)
            return 1
        except KeyboardInterrupt:
            return 130

    # Commands

    def _run_gui(self, request: CliRequest, store: SettingsStore) -> int:
        """Run the tray app, or forward to the one already running."""
        # Before any window: its own taskbar button, not the shared pythonw.exe one
        set_process_app_id()
        app = QApplication.instance() or QApplication(sys.argv[:1])
        if not isinstance(app, QApplication):
            msg = "A non-widget Qt application is already running"
            raise AppError(msg)
        app.setApplicationName(APP_NAME)
        app.setApplicationVersion(VERSION)
        app.setQuitOnLastWindowClosed(False)
        TooltipWrapper.install(app)
        PopupCorners.install(app)
        # `verdiclip open` with no files asks for an editor window with no image
        new_window = request.command is Command.OPEN and not request.files
        forwarded = (
            [NEW_WINDOW_ARGUMENT]
            if new_window
            else [str(p.resolve()) for p in request.files]
        )
        with StartupLifetime() as lifetime:
            instance = SingleInstance()
            lifetime.callback(instance.close)
            if instance.forward_or_claim(forwarded):
                logger.info("Forwarded to the running instance")
                return 0
            instance.listen()
            hotkeys = HotkeyService()
            lifetime.callback(hotkeys.close)
            links = ShellLinkBackend()
            controller = AppController(
                store,
                MssScreenSource(),
                WindowLocator(),
                hotkeys,
                ShellIntegration(
                    StartupRegistration(
                        ShortcutRegistration(
                            links.known_folder(KnownFolder.STARTUP), links
                        ),
                        WinRegRunKey(),
                    ),
                    FileAssociations(),
                    ShortcutRegistration(
                        links.known_folder(KnownFolder.PROGRAMS), links
                    ),
                    LowLevelKeyboardHook(),
                    Updater(
                        Installation.current(),
                        ReleaseFeed(),
                        UpdateLauncher(store.path.parent / "update"),
                    ),
                    recording=DesktopDevices(),
                    playback=DesktopDevices(),
                ),
            )
            lifetime.callback(controller.shutdown)
            # Register both owners before installation: even partial setup must
            # stop its timer and independently restore the process handler.
            lifetime.callback(self._restore_sigint)
            lifetime.callback(self._stop_signal_timer)
            control = ControlServer(
                AutomationHandlers(
                    controller.workspace,
                    opener=controller.open_file,
                    app=controller.automation_actions,
                ),
                enabled=lambda: controller.automation_enabled,
            )
            lifetime.callback(control.close)
            control.listen()
            instance.message_received.connect(controller.handle_forwarded)
            lifetime.callback(
                instance.message_received.disconnect, controller.handle_forwarded
            )
            self._install_sigint(app)
            controller.start()
            for path in request.files:
                controller.open_image(path)
            if new_window:
                controller.open_empty_window()
            return app.exec()

    def _run_capture(self, request: CliRequest, store: SettingsStore) -> int:
        """Capture without UI, then save or copy."""
        app = QApplication.instance() or QApplication(sys.argv[:1])
        del app
        if request.delay:
            time.sleep(request.delay)
        frozen = MssScreenSource().freeze()
        taken_at = datetime.now().astimezone()
        title = "Screen"
        if request.mode is HeadlessMode.SCREEN:
            image, area = frozen.image, frozen.bounds
        elif request.mode is HeadlessMode.REGION and request.region is not None:
            image, area, title = (
                frozen.crop(request.region),
                request.region,
                "Screenshot",
            )
        else:
            window = WindowLocator().foreground()
            if window is None:
                msg = "There is no active window to capture"
                raise CaptureError(msg)
            image, area, title = frozen.crop(window.bounds), window.bounds, window.title
        provenance = CaptureProvenance.create(
            title, taken_at, ScreenLayout.scale_at(area.center)
        )
        delivery = ImageDelivery(store.load().output)
        if request.to_clipboard:
            delivery.copy(image)
            sys.stdout.write("Copied to clipboard\n")
            return 0
        path = request.output or delivery.auto_path(moment=taken_at)
        sys.stdout.write(f"{delivery.save(image, path, provenance)}\n")
        return 0

    # Infrastructure

    def _install_sigint(self, app: QApplication) -> None:
        """Let Ctrl+C in the terminal quit promptly (UX-TRY-05)."""

        def on_sigint(_signum: int, _frame: FrameType | None) -> None:
            logger.info("Interrupted; quitting")
            app.quit()

        self._previous_sigint = signal.getsignal(signal.SIGINT)
        if self._previous_sigint is None:
            msg = "Cannot replace an unknown SIGINT handler that Python cannot restore"
            raise AppError(msg)
        self._sigint_handler = on_sigint
        signal.signal(signal.SIGINT, on_sigint)
        # Qt's event loop blocks Python signal handling; wake it periodically
        timer = QTimer()
        self._signal_timer = timer
        timer.timeout.connect(lambda: None)
        timer.start(SIGNAL_POLL_MS)

    def _stop_signal_timer(self) -> None:
        """Retire only this run's signal-poll timer, without pumping Qt events."""
        timer, self._signal_timer = self._signal_timer, None
        if timer is not None:
            timer.stop()

    def _restore_sigint(self) -> None:
        """Restore the prior handler only while this run still owns SIGINT."""
        handler, self._sigint_handler = self._sigint_handler, None
        if handler is not None and signal.getsignal(signal.SIGINT) is handler:
            signal.signal(signal.SIGINT, self._previous_sigint)

    @staticmethod
    def _configure_logging(level: str, log_dir: Path) -> None:
        """Log to stderr and to a rotating file under the settings folder."""
        handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            handlers.append(
                RotatingFileHandler(
                    log_dir / "verdiclip.log",
                    maxBytes=LOG_BYTES,
                    backupCount=2,
                    encoding="utf-8",
                )
            )
        except OSError as err:
            sys.stderr.write(f"File logging disabled: {err}\n")
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
            handlers=handlers,
            force=True,
        )


if __name__ == "__main__":
    Application.main()
