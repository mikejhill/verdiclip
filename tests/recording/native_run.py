"""Record a real window on a real desktop and report what the file shows.

Run by test_recording_native.py in its own process, with Qt's Windows platform.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QWidget
from tests.recording.fakes import Video

from verdiclip.capture.models import ScreenLayout
from verdiclip.geometry import Rect
from verdiclip.recording.bar import RecordingBar
from verdiclip.recording.devices import DesktopDevices
from verdiclip.recording.models import RecordingPlan, RecordingResult
from verdiclip.recording.recorder import Recorder

SECONDS = 2
SIDE = 400


def main(path: Path) -> None:
    """Record a teal window with the controls on top of it; print the findings."""
    app = QApplication(sys.argv[:1])
    window = QWidget()
    window.setStyleSheet("background: rgb(20, 140, 120);")
    window.setGeometry(150, 150, SIDE, SIDE)
    window.show()
    bar = RecordingBar(system_audio=False, microphone=False)
    screens = ScreenLayout.current()
    bar.open_beside(Rect(0, 0, 10, 10), screens)
    bar.move(170, 300)  # Over the middle of the window
    QCursor.setPos(10, 10)
    loop = QEventLoop()
    QTimer.singleShot(700, loop.quit)
    loop.exec()

    found: dict[str, object] = {
        "excluded": bar.may_show_while_recording(Rect(0, 0, 5000, 5000), screens)
    }
    scale = screens[0].scale
    area = Rect(round(160 * scale), round(190 * scale), 300, 300)
    recorder = Recorder(RecordingPlan(area, path), DesktopDevices())

    def finished(result: RecordingResult) -> None:
        video = Video.read(result.path)
        found.update(
            seconds=result.seconds,
            warning=result.warning,
            pictures=len(video.times),
            color=video.color,
            size=video.size,
        )
        loop.quit()

    def failed(message: str) -> None:
        found["failed"] = message
        loop.quit()

    recorder.finished.connect(finished)
    recorder.failed.connect(failed)
    recorder.started.connect(lambda: QTimer.singleShot(SECONDS * 1000, recorder.stop))
    recorder.start()
    loop.exec()
    sys.stdout.write(json.dumps(found))
    window.close()
    bar.hide()
    app.quit()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
