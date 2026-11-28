"""Verify the process AppUserModelID that gives VerdiClip its own taskbar button."""

from __future__ import annotations

import subprocess
import sys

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
