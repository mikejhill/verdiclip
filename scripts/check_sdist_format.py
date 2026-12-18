"""Fail unless every sdist in the given paths is a pax-format tar archive.

PyPI will reject sdists with GNU-style tar headers. uv's bundled build backend
writes pax, but a uv_build from PyPI outside uv's known range wrote GNU headers
(1.7.2), so the release build checks the archive itself.
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

_BLOCK = 512
_POSIX_MAGIC = b"ustar\x0000"  # magic "ustar\0" + version "00"; GNU writes "ustar  \0"
_GNU_TYPES = frozenset(b"LKDMNSV")  # GNU-only long name/link, sparse and volume entries


def tar_problems(data: bytes) -> list[str]:
    """Return the reasons an uncompressed tar stream is not POSIX/pax."""
    problems: list[str] = []
    offset = 0
    while offset + _BLOCK <= len(data):
        header = data[offset : offset + _BLOCK]
        if header == bytes(_BLOCK):
            return problems
        name = header[:100].rstrip(b"\0").decode("utf-8", "replace")
        if header[257:265] != _POSIX_MAGIC:
            problems.append(f"{name}: non-POSIX header magic {header[257:265]!r}")
        if header[156] in _GNU_TYPES:
            problems.append(f"{name}: GNU entry type {chr(header[156])!r}")
        size_field = header[124:136].rstrip(b"\0 ").strip() or b"0"
        try:
            size = int(size_field, 8)
        except ValueError:
            problems.append(f"{name}: unreadable size field {size_field!r}")
            return problems
        offset += _BLOCK + -(-size // _BLOCK) * _BLOCK
    problems.append("archive ends without an end-of-archive block")
    return problems


def main(argv: list[str]) -> int:
    """Check each sdist file, or each *.tar.gz in each directory, in argv."""
    paths = [Path(arg) for arg in argv]
    sdists = [
        p
        for path in paths
        for p in ([path] if path.is_file() else sorted(path.glob("*.tar.gz")))
    ]
    if not sdists:
        sys.stderr.write("error: no sdist found\n")
        return 1
    failed = False
    for sdist in sdists:
        problems = tar_problems(gzip.decompress(sdist.read_bytes()))
        if problems:
            failed = True
            sys.stderr.write(f"error: {sdist} is not pax format:\n")
            for problem in problems[:10]:
                sys.stderr.write(f"  {problem}\n")
        else:
            sys.stdout.write(f"{sdist}: pax format\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
