"""Application event filters work, except while a window is being built."""

from __future__ import annotations

from collections.abc import Iterator
from typing import override

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from verdiclip.app_filters import AppFilter, app_filters_paused
from verdiclip.document.document import Document
from verdiclip.editor.contracts import EditorOptions
from verdiclip.editor.session import EditorSession
from verdiclip.editor.workspace import Workspace
from verdiclip.output.delivery import ImageDelivery
from verdiclip.settings import EditorSettings, OutputSettings


class Recorder(AppFilter):
    """Notes that it was asked about an event of our own type."""

    asked = 0
    calls = 0

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Count every event, and ours."""
        self.calls += 1
        self.asked += event.type() == QEvent.Type.User
        return False


@pytest.fixture
def recorder(qapp: QApplication) -> Iterator[Recorder]:
    """A filter installed for one test."""
    installed = Recorder.install(qapp)
    yield installed
    installed.remove()


def send(target: QObject) -> None:
    """Send one event the recorder counts."""
    QCoreApplication.sendEvent(target, QEvent(QEvent.Type.User))


def test_filter_misses_only_what_happens_while_paused(recorder: Recorder) -> None:
    """Pausing can nest, and lasts as long as the outermost pause."""
    target = QObject()
    send(target)
    with app_filters_paused():
        with app_filters_paused():
            send(target)
        send(target)
    assert recorder.asked == 1

    send(target)
    assert recorder.asked == 2


def test_removed_filter_stays_removed(recorder: Recorder) -> None:
    """A pause brings back only the filters it put aside."""
    with app_filters_paused():
        recorder.remove()
    with app_filters_paused():
        pass

    send(QObject())
    assert recorder.asked == 0


def test_installing_again_keeps_one_filter(
    recorder: Recorder, qapp: QApplication
) -> None:
    """Two of the same filter would do the work twice."""
    assert Recorder.install(qapp) is recorder
    send(QObject())
    assert recorder.asked == 1


def test_filter_returns_after_an_error(recorder: Recorder) -> None:
    """A window that cannot be built doesn't switch the filters off."""

    @app_filters_paused()
    def build() -> None:
        raise MemoryError

    with pytest.raises(MemoryError):
        build()

    send(QObject())
    assert recorder.asked == 1


def test_opening_an_editor_asks_no_filter(
    recorder: Recorder, sample_image: QImage
) -> None:
    """UX-CAP-11: thousands of needless calls would slow every capture."""
    workspace = Workspace()
    session = EditorSession(Document(sample_image), EditorSettings())
    recorder.calls = 0

    window = workspace.open_document(
        session, ImageDelivery(OutputSettings()), EditorOptions()
    )

    assert recorder.calls == 0
    assert window.isVisible()
    session.history.mark_delivered()
    window.close()
