"""Embed a small, documented set of metadata in saved PNG and JPEG files.

Saving always rebuilds the file's metadata from scratch, so nothing the
pixels came with (text chunks, EXIF, XMP, comments) leaks through, and
nothing is written that the user didn't allow in Settings. The same facts are
written twice because readers look in different places (checked on
Windows 11 26H2, 2026-12):

- XMP (PNG ``iTXt``, JPEG ``APP1``): the only PNG metadata File Explorer
  reads (Date taken, Title, Authors, Copyright, Program name); also Adobe
  tools and photo libraries.
- EXIF (PNG ``eXIf`` chunk, JPEG ``APP1``): File Explorer for JPEG, photo
  libraries, exiftool. Explorer ignores it in PNG, as it ignores PNG text
  chunks, so VerdiClip writes no text chunks.

Other formats keep only what Qt writes for the pixels (size, resolution).
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Final, Protocol
from xml.sax.saxutils import escape

if TYPE_CHECKING:
    from verdiclip.settings import OutputSettings

# Windows' reference resolution: 100% display scaling
BASE_DPI: Final = 96.0
_INCH_METERS: Final = 0.0254
# Window titles are short, but cap every text field so a segment never
# outgrows JPEG's 64 KiB limit
MAX_TEXT: Final = 1000

# Names VerdiClip gives captures that aren't one window (capture service,
# scrolling capture, ctl); never recorded as a window title
GENERIC_TITLES: Final = frozenset({"", "Screenshot", "Screen", "Scrolling capture"})

_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
# Chunks that carry metadata; dropped from Qt's output and rebuilt
_PNG_METADATA_CHUNKS: Final = frozenset(
    {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME", b"pHYs"}
)
_XMP_KEYWORD: Final = b"XML:com.adobe.xmp"
_EXIF_HEADER: Final = b"Exif\x00\x00"
_XMP_HEADER: Final = b"http://ns.adobe.com/xap/1.0/\x00"

# JPEG markers
_SOI: Final = 0xD8
_SOS: Final = 0xDA
_APP0: Final = 0xE0
_APP1: Final = 0xE1
_COM: Final = 0xFE
# Standalone markers carry no length
_STANDALONE: Final = frozenset({0x01, *range(0xD0, 0xD8)})

# TIFF field types
_BYTE: Final = 1
_ASCII: Final = 2
_SHORT: Final = 3
_LONG: Final = 4
_RATIONAL: Final = 5
_UNDEFINED: Final = 7


class CaptureFacts(Protocol):
    """What a capture knows about itself (``CaptureProvenance``)."""

    @property
    def title(self) -> str:
        """The captured window's title, or a generic name."""

    @property
    def created_at(self) -> datetime:
        """When the capture was taken, with its UTC offset."""

    @property
    def scale(self) -> float | None:
        """The display scaling of the captured monitor, 1.0 at 100%."""

    @property
    def window_title(self) -> str:
        """For an area inside one window, that window's title; else empty."""


@dataclass(frozen=True, slots=True)
class ImageMetadata:
    """The facts to embed; ``None`` or empty leaves a field out."""

    software: str = ""
    taken_at: datetime | None = None
    dpi: float | None = None
    title: str = ""
    author: str = ""
    copyright: str = ""
    computer: str = ""

    @classmethod
    def build(
        cls,
        settings: OutputSettings,
        *,
        software: str,
        capture: CaptureFacts | None = None,
        computer: str = "",
    ) -> ImageMetadata:
        """Return what ``settings`` allow of the given facts.

        A file the user opened has no ``capture``, so only the software and
        the fields the user typed are written: VerdiClip doesn't know when or
        where its pixels came from.
        """
        if not settings.embed_metadata:
            return cls()
        scale = capture.scale if capture is not None else None
        title = ""
        if capture is not None and settings.metadata_window_title:
            named = capture.window_title.strip() or capture.title.strip()
            title = "" if named in GENERIC_TITLES else named
        return cls(
            software=software,
            taken_at=capture.created_at if capture is not None else None,
            dpi=BASE_DPI * scale if scale is not None and scale > 0 else None,
            title=title.strip(),
            author=settings.metadata_author.strip(),
            copyright=settings.metadata_copyright.strip(),
            computer=computer.strip() if settings.metadata_computer_name else "",
        ).clipped()

    def clipped(self) -> ImageMetadata:
        """Return a copy with every text field cut to ``MAX_TEXT`` characters."""
        return replace(
            self,
            software=self.software[:MAX_TEXT],
            title=self.title[:MAX_TEXT],
            author=self.author[:MAX_TEXT],
            copyright=self.copyright[:MAX_TEXT],
            computer=self.computer[:MAX_TEXT],
        )

    @property
    def is_empty(self) -> bool:
        """True if there is nothing to write."""
        return self == ImageMetadata()


class ExifEncoder:
    """Build a minimal little-endian TIFF/EXIF block."""

    @classmethod
    def encode(cls, meta: ImageMetadata) -> bytes:
        """Return the TIFF bytes (no ``Exif`` header); empty if nothing to say."""
        ifd0 = cls._ifd0(meta)
        exif = cls._exif(meta)
        if not ifd0 and not exif:
            return b""
        if exif:
            ifd0.append((0x8769, _LONG, b"\x00\x00\x00\x00"))  # ExifIFD, patched
        ifd0.sort(key=lambda entry: entry[0])
        return cls._layout(ifd0, exif)

    @classmethod
    def _ifd0(cls, meta: ImageMetadata) -> list[tuple[int, int, bytes]]:
        """Return the main IFD's entries, unsorted."""
        ifd0: list[tuple[int, int, bytes]] = []
        if meta.dpi is not None:
            res = cls._rational(meta.dpi)
            ifd0 += [(0x011A, _RATIONAL, res), (0x011B, _RATIONAL, res)]
            ifd0.append((0x0128, _SHORT, struct.pack("<H", 2)))  # inches
        text = (
            (0x010E, meta.title),  # ImageDescription
            (0x0131, meta.software),  # Software
            (0x013B, meta.author),  # Artist
            (0x013C, meta.computer),  # HostComputer
            (0x8298, meta.copyright),  # Copyright
        )
        # EXIF text tags are ASCII; other readers garble anything else, so
        # such values go only in the UCS-2 tags below and in XMP
        ifd0 += [
            (tag, _ASCII, cls._ascii(value))
            for tag, value in text
            if value and value.isascii()
        ]
        # Windows reads Title and Authors from these UCS-2 tags
        if meta.title:
            ifd0.append((0x9C9B, _BYTE, cls._ucs2(meta.title)))  # XPTitle
        if meta.author:
            ifd0.append((0x9C9D, _BYTE, cls._ucs2(meta.author)))  # XPAuthor
        return ifd0

    @classmethod
    def _exif(cls, meta: ImageMetadata) -> list[tuple[int, int, bytes]]:
        """Return the EXIF IFD's entries (sorted): the capture time."""
        if meta.taken_at is None:
            return []
        stamp = cls._ascii(meta.taken_at.strftime("%Y:%m:%d %H:%M:%S"))
        offset = cls._ascii(_utc_offset(meta.taken_at))
        return [
            (0x9000, _UNDEFINED, b"0232"),  # ExifVersion
            (0x9003, _ASCII, stamp),  # DateTimeOriginal
            (0x9004, _ASCII, stamp),  # DateTimeDigitized (CreateDate)
            (0x9011, _ASCII, offset),  # OffsetTimeOriginal
            (0x9012, _ASCII, offset),  # OffsetTimeDigitized
        ]

    @classmethod
    def _layout(
        cls, ifd0: list[tuple[int, int, bytes]], exif: list[tuple[int, int, bytes]]
    ) -> bytes:
        """Lay out IFD0, then the EXIF IFD, then every out-of-line value."""
        header = b"II*\x00" + struct.pack("<I", 8)
        ifd0_size = 2 + 12 * len(ifd0) + 4
        exif_offset = 8 + ifd0_size
        exif_size = (2 + 12 * len(exif) + 4) if exif else 0
        data_offset = exif_offset + exif_size
        data = bytearray()

        def table(entries: list[tuple[int, int, bytes]]) -> bytes:
            out = bytearray(struct.pack("<H", len(entries)))
            for tag, kind, value in entries:
                if tag == 0x8769:  # noqa: PLR2004 — ExifIFD pointer
                    value = struct.pack("<I", exif_offset)  # noqa: PLW2901
                count = len(value) // _TYPE_SIZE[kind]
                if len(value) <= 4:  # noqa: PLR2004 — fits in the entry
                    field = value.ljust(4, b"\x00")
                else:
                    field = struct.pack("<I", data_offset + len(data))
                    data.extend(value)
                    if len(data) % 2:
                        data.append(0)  # values start on a word boundary
                out += struct.pack("<HHI", tag, kind, count) + field
            out += b"\x00\x00\x00\x00"  # no next IFD
            return bytes(out)

        first = table(ifd0)
        second = table(exif) if exif else b""
        return header + first + second + bytes(data)

    @staticmethod
    def _ascii(text: str) -> bytes:
        """Return NUL-terminated ASCII text."""
        return text.encode("ascii") + b"\x00"

    @staticmethod
    def _ucs2(text: str) -> bytes:
        """Return NUL-terminated UTF-16LE for the Windows XP* tags."""
        return text.encode("utf-16-le") + b"\x00\x00"

    @staticmethod
    def _rational(value: float) -> bytes:
        """Return ``value`` as an unsigned rational with two decimal places."""
        return struct.pack("<II", round(value * 100), 100)


_TYPE_SIZE: Final = {
    _BYTE: 1,
    _ASCII: 1,
    _SHORT: 2,
    _LONG: 4,
    _RATIONAL: 8,
    _UNDEFINED: 1,
}


def _utc_offset(moment: datetime) -> str:
    """Return ``moment``'s UTC offset as ``+HH:MM``."""
    raw = moment.strftime("%z") or "+0000"
    return f"{raw[:3]}:{raw[3:5]}"


# Characters XML 1.0 forbids; one would make readers reject the whole packet
_XML_ALLOWED_CONTROLS: Final = frozenset("\t\n\r")
# Lone surrogates and the two noncharacters
_XML_FORBIDDEN: Final = frozenset({*range(0xD800, 0xE000), 0xFFFE, 0xFFFF})


def _xml_allowed(char: str) -> bool:
    """True if XML 1.0 can hold ``char``."""
    code = ord(char)
    if code < 0x20:  # noqa: PLR2004 — C0 controls
        return char in _XML_ALLOWED_CONTROLS
    return code not in _XML_FORBIDDEN


def _xml(text: str) -> str:
    """Return ``text`` escaped for XML, without characters XML can't hold."""
    return escape("".join(c for c in text if _xml_allowed(c)))


def _iso(moment: datetime) -> str:
    """Return ``moment`` as an XMP date with its UTC offset."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S") + _utc_offset(moment)


XMP_NAMESPACE: Final = "https://github.com/mikejhill/verdiclip/xmp/1.0/"
"""VerdiClip's own XMP schema; ``verdiclip:WindowTitle`` holds the window title."""


class XmpEncoder:
    """Build an XMP packet holding the same facts as the EXIF block."""

    @staticmethod
    def encode(meta: ImageMetadata) -> bytes:
        """Return the UTF-8 packet; empty if nothing to say."""
        props: list[str] = []
        if meta.software:
            props.append(f"<xmp:CreatorTool>{_xml(meta.software)}</xmp:CreatorTool>")
        if meta.taken_at is not None:
            stamp = _iso(meta.taken_at)
            props.append(f"<xmp:CreateDate>{stamp}</xmp:CreateDate>")
            props.append(f"<photoshop:DateCreated>{stamp}</photoshop:DateCreated>")
            # File Explorer's Date taken
            props.append(f"<exif:DateTimeOriginal>{stamp}</exif:DateTimeOriginal>")
        if meta.title:
            props.append(
                "<dc:title><rdf:Alt><rdf:li xml:lang='x-default'>"
                f"{_xml(meta.title)}</rdf:li></rdf:Alt></dc:title>"
            )
            # Our own copy survives the user retitling the file in Explorer
            props.append(
                f"<verdiclip:WindowTitle>{_xml(meta.title)}</verdiclip:WindowTitle>"
            )
        if meta.author:
            props.append(
                f"<dc:creator><rdf:Seq><rdf:li>{_xml(meta.author)}"
                "</rdf:li></rdf:Seq></dc:creator>"
            )
        if meta.copyright:
            props.append(
                "<dc:rights><rdf:Alt><rdf:li xml:lang='x-default'>"
                f"{_xml(meta.copyright)}</rdf:li></rdf:Alt></dc:rights>"
            )
        if not props:
            return b""
        body = "".join(props)
        packet = (
            "<?xpacket begin='﻿' id='W5M0MpCehiHzreSzNTczkc9d'?>"
            "<x:xmpmeta xmlns:x='adobe:ns:meta/'>"
            "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
            "<rdf:Description rdf:about=''"
            " xmlns:dc='http://purl.org/dc/elements/1.1/'"
            " xmlns:xmp='http://ns.adobe.com/xap/1.0/'"
            " xmlns:photoshop='http://ns.adobe.com/photoshop/1.0/'"
            " xmlns:exif='http://ns.adobe.com/exif/1.0/'"
            f" xmlns:verdiclip='{XMP_NAMESPACE}'>"
            f"{body}</rdf:Description></rdf:RDF></x:xmpmeta>"
            "<?xpacket end='w'?>"
        )
        return packet.encode("utf-8")


class PngMetadata:
    """Rewrite a PNG's metadata chunks."""

    @classmethod
    def apply(cls, data: bytes, meta: ImageMetadata) -> bytes:
        """Return ``data`` with its metadata replaced by ``meta``.

        Raises:
            ValueError: If ``data`` is not a well-formed PNG.
        """
        if not data.startswith(_PNG_SIGNATURE):
            msg = "Not a PNG file"
            raise ValueError(msg)
        chunks = list(cls._chunks(data))
        if not chunks or chunks[0][0] != b"IHDR":
            msg = "PNG has no header chunk"
            raise ValueError(msg)
        added = cls._metadata_chunks(meta)
        out = bytearray(_PNG_SIGNATURE)
        out += cls._chunk(b"IHDR", chunks[0][1])
        out += added
        for kind, body in chunks[1:]:
            if kind not in _PNG_METADATA_CHUNKS:
                out += cls._chunk(kind, body)
        return bytes(out)

    @classmethod
    def _metadata_chunks(cls, meta: ImageMetadata) -> bytes:
        """Return the chunks for ``meta``, all of which may precede IDAT."""
        out = bytearray()
        dpi = meta.dpi if meta.dpi is not None else BASE_DPI
        per_meter = round(dpi / _INCH_METERS)
        out += cls._chunk(b"pHYs", struct.pack(">IIB", per_meter, per_meter, 1))
        exif = ExifEncoder.encode(meta)
        if exif:
            out += cls._chunk(b"eXIf", exif)
        xmp = XmpEncoder.encode(meta)
        if xmp:
            out += cls._chunk(b"iTXt", _XMP_KEYWORD + b"\x00\x00\x00\x00\x00" + xmp)
        return bytes(out)

    @staticmethod
    def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
        """Split ``data`` into ``(type, body)`` pairs up to and including IEND."""
        chunks: list[tuple[bytes, bytes]] = []
        pos = len(_PNG_SIGNATURE)
        while pos + 8 <= len(data):
            (length,) = struct.unpack(">I", data[pos : pos + 4])
            kind = data[pos + 4 : pos + 8]
            end = pos + 12 + length
            if end > len(data):
                msg = "PNG chunk runs past the end of the file"
                raise ValueError(msg)
            chunks.append((kind, data[pos + 8 : pos + 8 + length]))
            pos = end
            if kind == b"IEND":
                return chunks
        msg = "PNG has no end chunk"
        raise ValueError(msg)

    @staticmethod
    def _chunk(kind: bytes, body: bytes) -> bytes:
        """Return one chunk with its length and CRC."""
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


class JpegMetadata:
    """Rewrite a JPEG's metadata segments."""

    @classmethod
    def apply(cls, data: bytes, meta: ImageMetadata) -> bytes:
        """Return ``data`` with comments, EXIF and XMP replaced by ``meta``.

        Raises:
            ValueError: If ``data`` is not a well-formed JPEG.
        """
        if data[:2] != bytes((0xFF, _SOI)):
            msg = "Not a JPEG file"
            raise ValueError(msg)
        segments, rest = cls._segments(data)
        out = bytearray(data[:2])
        inserted = False
        for marker, body in segments:
            if marker == _COM or (
                marker == _APP1 and (body.startswith((_EXIF_HEADER, _XMP_HEADER)))
            ):
                continue
            if marker == _APP0 and body.startswith(b"JFIF\x00"):
                body = cls._density(body, meta.dpi)  # noqa: PLW2901
                out += cls._segment(marker, body)
                out += cls._metadata_segments(meta)
                inserted = True
                continue
            if not inserted and marker != _APP0:
                out += cls._metadata_segments(meta)
                inserted = True
            out += cls._segment(marker, body)
        if not inserted:
            out += cls._metadata_segments(meta)
        out += rest
        return bytes(out)

    @classmethod
    def _metadata_segments(cls, meta: ImageMetadata) -> bytes:
        out = bytearray()
        exif = ExifEncoder.encode(meta)
        if exif:
            out += cls._segment(_APP1, _EXIF_HEADER + exif)
        xmp = XmpEncoder.encode(meta)
        if xmp:
            out += cls._segment(_APP1, _XMP_HEADER + xmp)
        return bytes(out)

    @staticmethod
    def _density(body: bytes, dpi: float | None) -> bytes:
        """Return a JFIF APP0 body with its density set to ``dpi`` (96 if none)."""
        if len(body) < 12:  # noqa: PLR2004 — JFIF header length
            return body
        value = round(dpi if dpi is not None else BASE_DPI)
        return body[:7] + struct.pack(">BHH", 1, value, value) + body[12:]

    @staticmethod
    def _segments(data: bytes) -> tuple[list[tuple[int, bytes]], bytes]:
        """Return the header segments and the bytes from SOS onward."""
        segments: list[tuple[int, bytes]] = []
        pos = 2
        while pos + 4 <= len(data):
            if data[pos] != 0xFF:  # noqa: PLR2004 — marker prefix
                msg = "JPEG segment does not start with a marker"
                raise ValueError(msg)
            marker = data[pos + 1]
            if marker == 0xFF:  # noqa: PLR2004 — fill byte
                pos += 1
                continue
            if marker == _SOS:
                return segments, data[pos:]
            if marker in _STANDALONE:
                pos += 2
                continue
            (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
            end = pos + 2 + length
            if length < 2 or end > len(data):  # noqa: PLR2004 — length covers itself
                msg = "JPEG segment runs past the end of the file"
                raise ValueError(msg)
            segments.append((marker, data[pos + 4 : end]))
            pos = end
        msg = "JPEG has no image data"
        raise ValueError(msg)

    @staticmethod
    def _segment(marker: int, body: bytes) -> bytes:
        """Return one segment with its marker and length."""
        return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body
