"""Launches that arrive together settle on one tray app (UX-TRY-07)."""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot
from tests.ipc_process_source import CHILD_IMPORT_PREFIX

from verdiclip.shell import instance as instance_module
from verdiclip.shell.instance import SingleInstance

LAUNCHES = 8
# Each child is one launch: the one that claims the role stays until it has a
# message from every other launch, then prints them. The rest print "forwarded".
LAUNCH_SCRIPT = (
    CHILD_IMPORT_PREFIX
    + r"""
import json
import time
from PySide6.QtCore import QCoreApplication
from verdiclip.shell import instance as module

assert Path(module.__file__).resolve() == expected_source
name, file, others = sys.argv[2], sys.argv[3], int(sys.argv[4])
app = QCoreApplication([])
instance = module.SingleInstance(name)
sys.stdin.readline()  # Every launch is ready before any of them starts
if instance.forward_or_claim([file]):
    print("forwarded")
    sys.exit(0)
time.sleep(0.3)  # The others find the role taken but nobody listening yet
received = []
instance.message_received.connect(received.extend)
instance.listen()
time.sleep(1)  # Then somebody listening, but still too busy starting to read
deadline = time.monotonic() + 15
while len(received) < others and time.monotonic() < deadline:
    app.processEvents()
instance.close()
print(json.dumps(sorted([file, *received])))
"""
)


def unique_name() -> str:
    """Return an instance name no other test or running app uses."""
    return f"verdiclip-claim-test-{uuid.uuid4().hex}"


def test_simultaneous_launches_start_one_app_that_gets_every_file() -> None:
    """Opening many files with VerdiClip closed starts one app, not several."""
    source = str(Path(instance_module.__file__).resolve())
    name = unique_name()
    files = [f"{index}.png" for index in range(LAUNCHES)]
    launches = [
        subprocess.Popen(  # noqa: S603 - fixed local regression script
            [
                sys.executable,
                "-c",
                LAUNCH_SCRIPT,
                source,
                name,
                file,
                str(LAUNCHES - 1),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for file in files
    ]
    try:
        for launch in launches:
            assert launch.stdin is not None
            launch.stdin.write("go\n")
            launch.stdin.flush()
        results = [launch.communicate(timeout=30) for launch in launches]
    finally:
        for launch in launches:
            launch.kill()
    outputs = sorted(out.strip() for out, _err in results)
    expected = '["' + '", "'.join(files) + '"]'
    assert outputs == [expected, *["forwarded"] * (LAUNCHES - 1)], results


def test_message_to_an_older_running_version_is_sent_without_an_answer(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After an update, files still reach the old version until it restarts."""
    assert QApplication.instance() is qapp
    monkeypatch.setattr(instance_module, "ACK_POLL_MS", 10)
    name = unique_name()
    old = QLocalServer()
    assert old.listen(name)
    launch = SingleInstance(name)
    assert launch.forward_or_claim(["one.png"])
    assert not launch._lock.isLocked()
    old.close()


def test_message_from_an_older_version_is_read_when_it_leaves(
    qtbot: QtBot,
) -> None:
    """An older install that is launched still hands its files over."""
    primary = SingleInstance(unique_name())
    assert not primary.forward_or_claim([])
    assert primary.listen()
    older = QLocalSocket()
    older.connectToServer(primary.name)
    assert older.waitForConnected(1000)
    with qtbot.waitSignal(primary.message_received, timeout=5000) as received:
        older.write(b'["one.png"]')  # No line ending, and no wait for an answer
        older.flush()
        qtbot.wait(50)
        older.disconnectFromServer()
    assert received.args == [["one.png"]]
    primary.close()


def test_message_the_owner_never_confirms_does_not_start_a_second_app(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A frozen VerdiClip is not joined by another one."""
    assert QApplication.instance() is qapp
    monkeypatch.setattr(instance_module, "ACK_POLL_MS", 10)
    monkeypatch.setattr(instance_module, "ACK_TIMEOUT_S", 0.0)
    name = unique_name()
    frozen, launch = SingleInstance(name), SingleInstance(name)
    assert not frozen.forward_or_claim([])
    assert frozen.listen()
    assert launch.forward_or_claim(["one.png"])
    assert "did not confirm" in caplog.text
    frozen.close()


def test_closing_gives_the_role_to_the_next_launch(qapp: QApplication) -> None:
    """A restart right after quitting claims the role without waiting."""
    assert QApplication.instance() is qapp
    name = unique_name()
    first, second = SingleInstance(name), SingleInstance(name)
    assert not first.forward_or_claim([])
    first.close()
    assert not second.forward_or_claim([], timeout_s=0)
    assert second._lock.isLocked()
    second.close()


def test_launch_starts_anyway_when_the_owner_never_answers(
    qapp: QApplication, caplog: pytest.LogCaptureFixture
) -> None:
    """A hung owner can't stop VerdiClip from starting."""
    assert QApplication.instance() is qapp
    name = unique_name()
    hung, launch = SingleInstance(name), SingleInstance(name)
    assert not hung.forward_or_claim([])
    assert not launch.forward_or_claim([], timeout_s=0)
    assert "did not answer" in caplog.text
    launch.close()
    assert hung._lock.isLocked()
    hung.close()


def test_launch_starts_when_the_lock_cannot_be_created(
    qapp: QApplication, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An unusable temporary folder doesn't stop VerdiClip from starting."""
    assert QApplication.instance() is qapp
    instance = SingleInstance(unique_name())
    instance._lock = QLockFile(str(tmp_path / "missing" / "instance.lock"))
    assert not instance.forward_or_claim([])
    assert "Could not create the instance lock" in caplog.text
    instance.close()


@pytest.mark.parametrize("accepted", [True, False])
def test_launch_hands_over_the_foreground_before_it_sends_its_files(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, *, accepted: bool
) -> None:
    """UX-TRY-07: the running app may come to the front once it has the files."""
    monkeypatch.setattr(instance_module, "ACK_POLL_MS", 10)
    monkeypatch.setattr(instance_module, "ACK_TIMEOUT_S", 0.0)
    name = unique_name()
    primary, launch = SingleInstance(name), SingleInstance(name)
    assert not primary.forward_or_claim([])
    assert primary.listen()
    received: list[list[str]] = []
    primary.message_received.connect(received.append)
    pipes: list[int] = []

    def hand_over(pipe: int) -> bool:
        pipes.append(pipe)
        qtbot.wait(50)  # The app would have read anything already sent
        assert received == []
        return accepted

    monkeypatch.setattr(instance_module, "let_pipe_server_take_foreground", hand_over)
    assert launch.forward(["one.png"])
    assert len(pipes) == 1
    assert pipes[0] not in {0, -1}
    qtbot.waitUntil(lambda: received == [["one.png"]])
    primary.close()
