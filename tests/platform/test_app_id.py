"""Verify the process AppUserModelID that gives VerdiClip its own taskbar button."""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest

from verdiclip.platform import app_id
from verdiclip.platform.app_id import (
    APP_USER_MODEL_ID,
    process_app_id,
    set_process_app_id,
)


def test_id_follows_windows_rules() -> None:
    """Company.Product form, no spaces, within the 128-character limit."""
    assert APP_USER_MODEL_ID == "VerdiClip.VerdiClip"
    assert " " not in APP_USER_MODEL_ID
    assert len(APP_USER_MODEL_ID) <= 128


def test_non_windows_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    """Other systems have no taskbar grouping, so nothing is set or read."""
    monkeypatch.setattr(app_id.sys, "platform", "linux")

    assert not set_process_app_id()
    assert process_app_id() is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows taskbar identity")
def test_sets_process_id() -> None:
    """A fresh process starts without an ID and reports the one VerdiClip sets.

    Runs in a child so the test process keeps its own taskbar identity.
    """
    code = (
        "from verdiclip.platform.app_id import process_app_id, set_process_app_id;"
        "print(process_app_id());"
        "print(set_process_app_id());"
        "print(process_app_id())"
    )
    result = subprocess.run(  # noqa: S603 - this Python and fixed source
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    assert result.stdout.split() == ["None", "True", APP_USER_MODEL_ID]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows taskbar identity")
class TestWindowsProcess:
    """The real Shell calls in this process, and how failures are reported."""

    def test_round_trip(self) -> None:
        """The ID Windows accepted is the one this process reports."""
        assert set_process_app_id()
        assert process_app_id() == APP_USER_MODEL_ID

    def test_rejected_id_is_logged_not_raised(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A failing HRESULT costs only the taskbar button, never startup."""

        def reject(_app_id: str) -> int:
            raise OSError(-2147024809, "The parameter is incorrect")

        monkeypatch.setattr(
            app_id.ctypes, "WinDLL", lambda _name: fake_dll(reject=reject)
        )

        assert not set_process_app_id()
        assert "Could not set AppUserModelID" in caplog.text

    def test_unset_id_reads_as_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """E_FAIL from the getter means the process has no explicit ID."""
        monkeypatch.setattr(app_id.ctypes, "WinDLL", lambda _name: fake_dll())

        assert process_app_id() is None


def fake_dll(reject: object = None) -> SimpleNamespace:
    """Return stand-ins for shell32/ole32 whose getter reports E_FAIL."""

    def setter(_app_id: str) -> int:
        return 0

    def getter(_out: object) -> int:
        return -2147467259  # E_FAIL

    def free(_pointer: object) -> None:
        raise AssertionError("Nothing was allocated to free")

    return SimpleNamespace(
        SetCurrentProcessExplicitAppUserModelID=reject or setter,
        GetCurrentProcessExplicitAppUserModelID=getter,
        CoTaskMemFree=free,
    )
