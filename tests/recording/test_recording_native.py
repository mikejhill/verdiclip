"""Recording the real Windows desktop."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.capture.desktop import DesktopSession


@pytest.mark.skipif(sys.platform != "win32", reason="Real recording requires Windows")
def test_records_what_the_desktop_shows(
    request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    """UX-REC-03: a window is recorded in its own colors, without the controls."""
    session = DesktopSession.current()
    reason = session.unavailable_reason() if session is not None else None
    if reason is not None:
        if request.config.getoption("--require-interactive-capture"):
            pytest.fail(reason)
        pytest.skip(reason)
    run = subprocess.run(  # noqa: S603 - this Python, our module
        [sys.executable, "-m", "tests.recording.native_run", str(tmp_path / "a.mp4")],
        env={**os.environ, "QT_QPA_PLATFORM": "windows"},
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    found = json.loads(run.stdout)

    assert found.get("failed") is None, found
    assert found["warning"] == ""
    assert found["excluded"], found
    assert found["size"] == [300, 300]
    assert found["pictures"] >= 30, found
    for got, wanted in zip(found["color"], (20, 140, 120), strict=True):
        assert abs(got - wanted) <= 6, found
