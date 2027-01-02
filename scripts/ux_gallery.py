"""Render key screens in light and dark themes for visual design review.

Uses the real Windows platform style (not the headless test platform) with
windows kept off-screen, so themes render exactly as users see them.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QImage,
    QMouseEvent,
    QPainter,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

from verdiclip.capture.countdown import CountdownBadge
from verdiclip.capture.grabber import FrozenScreen
from verdiclip.capture.models import ScreenGeometry
from verdiclip.capture.overlay import SelectionOverlay
from verdiclip.capture.scroll_selection import PointOverlay
from verdiclip.document.annotations import (
    ArrowShape,
    CounterMarker,
    EmojiMark,
    HighlightShape,
    RectangleShape,
)
from verdiclip.document.commands import AddAnnotations
from verdiclip.document.document import Document
from verdiclip.document.style import HIGHLIGHT_YELLOW, RED, WHITE, Color, Style
from verdiclip.document.transform import Rotate
from verdiclip.editor.close_prompt import CloseChoice, ClosePrompt
from verdiclip.editor.contracts import EditorOptions
from verdiclip.editor.emoji_picker import EmojiButton
from verdiclip.editor.factory import create_editor_window
from verdiclip.editor.resize_dialog import ResizeDialog
from verdiclip.editor.session import EditorSession, ToolId
from verdiclip.editor.style_bar import ColorButton
from verdiclip.editor.window import EditorWindow
from verdiclip.geometry import Point, Rect
from verdiclip.output.delivery import ImageDelivery
from verdiclip.platform.associations import EXTENSIONS
from verdiclip.recording.bar import BarState, RecordingBar
from verdiclip.recording.encoder import VideoEncoder
from verdiclip.settings import Settings, Theme, VideoFormat
from verdiclip.shell.default_app_dialog import DefaultAppDialog
from verdiclip.shell.settings_dialog import SettingsDialog
from verdiclip.shell.skill_dialog import SkillDialog
from verdiclip.shell.theme import ThemeManager
from verdiclip.shell.tray import TrayCommands, TrayIcon
from verdiclip.video.edits import Span
from verdiclip.video.window import VideoWindow

type Scene = Callable[[], QWidget]

STEP: Final = Style(stroke=WHITE, fill=RED, font_size=14)
README_IMAGES: Final = {
    "dark-editor-rectangle-selected": "editor.png",
    "light-editor-select": "editor-light.png",
    "dark-capture-overlay": "capture.png",
    "dark-editor-rotated": "editor-rotated.png",
    "dark-settings-capture": "settings-capture.png",
    "dark-settings-modifiers": "settings-modifiers.png",
    "dark-settings-general": "settings-general.png",
}


@dataclass(frozen=True, slots=True)
class _Window:
    """A window shown on the gallery's fake desktop."""

    title: str
    bounds: Rect


class Gallery:
    """Render each scene in each theme and save PNGs."""

    def __init__(self, out_dir: Path) -> None:
        self._out = out_dir
        self._settings = Settings()
        self._after_show: Callable[[], None] | None = None
        self._owner: QWidget | None = None

    def run(self) -> list[Path]:
        """Render every scene in light and dark; return the files written."""
        self._out.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        for theme in (Theme.LIGHT, Theme.DARK):
            ThemeManager.apply(theme)
            QApplication.processEvents()
            for name, scene in self._scenes().items():
                written.append(self._render(f"{theme.value}-{name}", scene))
        return written

    # Scenes

    def _scenes(self) -> dict[str, Scene]:
        """Return the scenes to render, by name."""
        return {
            "editor-select": lambda: self._editor(ToolId.SELECT, select=False),
            "editor-rectangle-selected": lambda: self._editor(
                ToolId.RECTANGLE, select=True
            ),
            "editor-text-tool": lambda: self._editor(ToolId.TEXT, select=False),
            "editor-rotated": self._rotated_editor,
            "resize-dialog": lambda: ResizeDialog(720, 420),
            "close-prompt": lambda: ClosePrompt.describe(
                file_name=None, copied=False
            ).build(None),
            "settings-capture": lambda: self._settings_tab("Capture"),
            "settings-hotkeys": lambda: self._settings_tab("Hotkeys"),
            "settings-modifiers": lambda: self._settings_tab("Modifiers"),
            "settings-general": lambda: self._settings_tab("General"),
            "settings-output": lambda: self._settings_tab("Output"),
            "settings-recording": lambda: self._settings_tab("Recording"),
            "settings-editor": lambda: self._settings_tab("Editor"),
            "editor-empty": self._empty_editor,
            "editor-touch": lambda: self._editor(ToolId.TEXT, select=False, touch=True),
            "color-menu": self._color_menu,
            "emoji-picker": self._emoji_picker,
            "editor-emoji": self._emoji_editor,
            "tray-menu": self._tray_menu,
            "countdown": lambda: CountdownBadge(5),
            "skill-dialog": SkillDialog,
            "default-app-guide": lambda: DefaultAppDialog(
                EXTENSIONS, lambda: {e: e == ".png" for e in EXTENSIONS}
            ),
            "capture-overlay": self._overlay,
            "recording-bar": lambda: self._recording_bar(BarState.READY),
            "recording-bar-running": lambda: self._recording_bar(BarState.RECORDING),
            "video": self._video,
            "scroll-chooser": lambda: self._overlay(PointOverlay),
        }

    @staticmethod
    def _recording_bar(state: BarState) -> RecordingBar:
        """Return the recording controls in ``state``."""
        bar = RecordingBar(system_audio=True, microphone=False)
        bar.set_state(state)
        bar.show_time(83)
        return bar

    def _video(self) -> VideoWindow:
        """Return a video with a cut and a selected part."""
        image = self._sample().convertToFormat(QImage.Format.Format_RGB32)
        size = image.width(), image.height()
        path = self._out / "screen-recording.mp4"
        encoder = VideoEncoder(path, VideoFormat.MP4, size, 10, sound=False)
        picture = VideoEncoder.new_picture(size)
        plane = picture.planes[0]
        room = bytes(plane.line_size - image.bytesPerLine())
        bits, row = bytes(image.constBits()), image.bytesPerLine()
        rows = (bits[at : at + row] + room for at in range(0, len(bits), row))
        plane.update(b"".join(rows))
        for tenth in range(300):
            encoder.write_picture(picture, tenth / 10)
        encoder.close()
        window = VideoWindow(path, None)
        window.timeline.select(Span(18, 23))
        window.cut_selection()
        window.go_to(5)
        window.timeline.select(Span(5, 11))
        self._after_show = self._let_threads_run
        return window

    @staticmethod
    def _let_threads_run() -> None:
        """Wait for the picture; QTest.qWait would keep Python to itself."""
        loop = QEventLoop()
        QTimer.singleShot(500, loop.quit)
        loop.exec()

    def _editor(
        self, tool: ToolId, *, select: bool, touch: bool = False
    ) -> EditorWindow:
        """Return an editor over a sample screenshot with a few annotations."""
        session = EditorSession(Document(self._sample()), self._settings.editor)
        callout = Style(fill=Color(255, 255, 255), width=3, font_size=15)
        box = RectangleShape(
            rect=Rect(454, 84, 234, 64), text="Leave room to explore", style=callout
        )
        arrow = ArrowShape(start=Point(567, 157), end=Point(572, 230))
        steps = [
            CounterMarker(center=Point(437, 237), radius=13, label="1", style=STEP),
            CounterMarker(center=Point(437, 303), radius=13, label="2", style=STEP),
        ]
        mark = HighlightShape(
            rect=Rect(484, 292, 183, 22), style=Style(fill=HIGHLIGHT_YELLOW)
        )
        session.history.execute(AddAnnotations([mark, box, arrow, *steps], "Sample"))
        window = create_editor_window(
            session,
            ImageDelivery(self._settings.output),
            EditorOptions(large_controls=touch),
        )
        window.resize(1000, 640)
        window.activate_tool(tool)
        if select:
            session.selection.set([box.id])
        return window

    def _empty_editor(self) -> QWidget:
        """Return an editor whose last tab has closed."""
        window = self._editor(ToolId.SELECT, select=False)
        window.set_keep_open_when_empty(keep=True)
        window.session.history.mark_delivered()
        window.close_tab()
        return window

    @staticmethod
    def _color_menu() -> QWidget:
        """Return the fill color menu."""
        button = ColorButton(allow_none=True)
        menu = button.menu()
        menu.setParent(None)
        return menu

    def _emoji_picker(self) -> QWidget:
        """Return the emoji picker on the smileys."""
        button = EmojiButton()
        button.open_picker()
        picker = button.picker
        if picker is None:
            raise RuntimeError("The emoji picker did not open")
        picker.hide()
        self._owner = button  # Deleting it would delete the picker
        return picker

    def _emoji_editor(self) -> EditorWindow:
        """Return an editor with emojis of several sizes, one selected."""
        window = self._editor(ToolId.EMOJI, select=False)
        marks = [
            EmojiMark(rect=Rect(40, 40, 32, 32), emoji="👍"),
            EmojiMark(rect=Rect(90, 30, 64, 64), emoji="🔥", angle=25),
            EmojiMark(rect=Rect(200, 60, 160, 160), emoji="🎉", angle=-20),
        ]
        window.session.history.execute(AddAnnotations(marks, "Add"))
        window.session.selection.set([marks[-1].id])
        return window

    @staticmethod
    def _tray_menu() -> QWidget:
        """Return the tray menu with the default hotkeys."""

        def nothing() -> None:
            """Stand in for each command."""

        commands = TrayCommands(
            *([nothing] * 10),
            update=nothing,
            capture_scrolling=nothing,
            capture_delayed=lambda _seconds: None,
            cancel_delayed=nothing,
        )
        tray = TrayIcon(QIcon(), commands)
        tray.rebuild_menu({"region": "PrtSc", "window": "Alt+PrtSc"})
        menu = tray.menu
        menu.setProperty("tray", tray)  # Keep its owner alive while it is shown
        return menu

    def _rotated_editor(self) -> QWidget:
        """Return the sample editor after Rotate left and Fit, with the box selected."""
        window = self._editor(ToolId.SELECT, select=True)

        def rotate() -> None:
            window.transform_image(Rotate(clockwise=False))
            window.canvas.zoom_fit()

        # Rotate once shown, as a user would: a status message posted before
        # show leaves the tool hint drawn underneath it
        self._after_show = rotate
        return window

    def _overlay(self, kind: type[SelectionOverlay] = SelectionOverlay) -> QWidget:
        """Return an overlay hovering a window, with the magnifier."""
        desktop = QImage(900, 560, QImage.Format.Format_RGB32)
        desktop.fill(QColor(40, 70, 110))
        painter = QPainter(desktop)
        painter.drawImage(90, 70, self._sample())
        painter.end()
        bounds = Rect(0, 0, 900, 560)
        geometry = ScreenGeometry("gallery", bounds, bounds, 1.0)
        overlay = kind(
            geometry,
            QGuiApplication.primaryScreen(),
            FrozenScreen(desktop, bounds),
            [_Window("Fieldnotes - Weekend collection", Rect(90, 70, 720, 420))],
            show_magnifier=True,
        )
        overlay.setFixedSize(900, 560)
        return overlay

    def _settings_tab(self, title: str) -> QWidget:
        """Return the settings dialog on the tab named ``title``."""
        dialog = SettingsDialog(self._settings)
        tabs = dialog.findChild(QTabWidget)
        if tabs is not None:
            titles = [tabs.tabText(i) for i in range(tabs.count())]
            tabs.setCurrentIndex(titles.index(title))
        return dialog

    # Rendering

    def _render(self, name: str, scene: Scene) -> Path:
        """Show ``scene`` off-screen, let it settle, and save a PNG."""
        widget = scene()
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        widget.show()
        QTest.qWait(50)
        if self._after_show is not None:
            self._after_show()
            self._after_show = None
            QTest.qWait(50)
        if isinstance(widget, EditorWindow) and widget.pages:
            QTest.mouseMove(widget.canvas.viewport(), QPoint(500, 300))
        if isinstance(widget, SelectionOverlay):
            # Off-screen widgets don't get synthetic cursor moves; send one directly.
            # Rest on the itinerary so the magnifier shows real pixel detail.
            pos = QPointF(625, 315)
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                pos,
                pos,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(widget, move)
        QApplication.processEvents()
        path = self._out / f"{name}.png"
        widget.grab().save(str(path))
        if isinstance(widget, VideoWindow):
            widget.abandon()  # Without asking about the edits
            widget.hide()
            widget.deleteLater()
            widget.path.unlink()
            return path
        if isinstance(widget, EditorWindow) and widget.pages:
            # Sample edits are throwaway; never prompt about unsaved changes
            widget.session.history.mark_delivered()
        widget.close()
        widget.deleteLater()
        return path

    @staticmethod
    def _sample() -> QImage:
        """Render original fictional content; screenshots still use real app widgets."""
        image = QImage(720, 420, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        renderer = QSvgRenderer(
            str(Path(__file__).parent.parent / "docs/images/source/fieldnotes.svg")
        )
        renderer.render(painter)
        painter.end()
        return image


class GalleryCommand:
    """Command-line entry for the gallery."""

    @classmethod
    def main(cls) -> None:
        """Parse arguments, render, and list the files written."""
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--out", default="docs/ux/gallery", help="Output folder.")
        parser.add_argument(
            "--readme-dir",
            default="",
            help="Also copy the README screenshots into this folder.",
        )
        args = parser.parse_args()
        app = QApplication(sys.argv[:1])
        del app
        # Never show a modal prompt on the reviewer's real desktop
        ClosePrompt.ask = lambda *_args: CloseChoice.DISCARD  # ty: ignore[invalid-assignment]  # script-only stub
        written = Gallery(Path(args.out)).run()
        QGuiApplication.processEvents()
        if args.readme_dir:
            readme = Path(args.readme_dir)
            readme.mkdir(parents=True, exist_ok=True)
            for source, target in README_IMAGES.items():
                shutil.copyfile(Path(args.out) / f"{source}.png", readme / target)
                written.append(readme / target)
        sys.stdout.write("\n".join(str(p) for p in written) + "\n")


if __name__ == "__main__":
    GalleryCommand.main()
