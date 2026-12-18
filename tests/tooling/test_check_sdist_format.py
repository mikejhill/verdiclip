"""The sdist format gate accepts pax archives and rejects GNU ones."""

from __future__ import annotations

import gzip
import io
import tarfile
from pathlib import Path

import pytest
from scripts.check_sdist_format import main, tar_problems


def _tar(fmt: int, name: str = "pkg-1.0/PKG-INFO") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=fmt) as archive:
        payload = b"Metadata-Version: 2.4\n"
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def test_pax_archive_passes() -> None:
    """A pax archive, long names included, has no problems."""
    assert tar_problems(_tar(tarfile.PAX_FORMAT, "pkg-1.0/" + "a" * 150)) == []


def test_gnu_archive_fails() -> None:
    """GNU header magic is reported."""
    problems = tar_problems(_tar(tarfile.GNU_FORMAT))
    assert problems
    assert "non-POSIX header magic" in problems[0]


def test_gnu_long_name_entry_is_reported() -> None:
    """GNU long-name entries are reported by type."""
    problems = tar_problems(_tar(tarfile.GNU_FORMAT, "pkg-1.0/" + "a" * 150))
    assert any("GNU entry type 'L'" in problem for problem in problems)


def test_truncated_archive_fails() -> None:
    """A stream without its end-of-archive block fails."""
    assert tar_problems(_tar(tarfile.PAX_FORMAT)[:512]) == [
        "archive ends without an end-of-archive block"
    ]


@pytest.mark.parametrize(
    ("fmt", "code"), [(tarfile.PAX_FORMAT, 0), (tarfile.GNU_FORMAT, 1)]
)
def test_main_checks_every_sdist_in_a_directory(
    tmp_path: Path, fmt: int, code: int
) -> None:
    """A directory argument checks its sdists and skips wheels."""
    (tmp_path / "pkg-1.0.tar.gz").write_bytes(gzip.compress(_tar(fmt)))
    (tmp_path / "pkg-1.0-py3-none-any.whl").write_bytes(b"not a tar")
    assert main([str(tmp_path)]) == code


def test_main_fails_without_an_sdist(tmp_path: Path) -> None:
    """No sdist to check is a failure, not a pass."""
    assert main([str(tmp_path)]) == 1
