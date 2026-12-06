"""Saved files carry exactly the metadata the settings allow, and nothing else."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
import zlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, QImageWriter

from verdiclip import VERSION
from verdiclip.capture.models import ScreenGeometry, ScreenLayout
from verdiclip.document.admission import CaptureProvenance
from verdiclip.geometry import Point, Rect
from verdiclip.output.delivery import ImageDelivery
from verdiclip.output.metadata import (
    MAX_TEXT,
    ExifEncoder,
    ImageMetadata,
    JpegMetadata,
    PngMetadata,
    XmpEncoder,
)
from verdiclip.settings import OutputSettings

PACIFIC = timezone(timedelta(hours=-8))
TAKEN = datetime(2026, 12, 5, 14, 3, 9, tzinfo=PACIFIC)
WINDOW = "Q3 plan.docx — Word"
XMP_NS = {
    "dc": "http://purl.org/dc/elements/1.1/",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "verdiclip": "https://github.com/mikejhill/verdiclip/xmp/1.0/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
}
EVERYTHING = OutputSettings(
    metadata_window_title=True,
    metadata_computer_name=True,
    metadata_author="  Ada Lovelace ",
    metadata_copyright="© 2026 Ada",
)


def capture(title: str = WINDOW, scale: float | None = 1.75) -> CaptureProvenance:
    """Return a screenshot's provenance."""
    return CaptureProvenance.create(title, TAKEN, scale)


# Readers, written from the specs, so the tests don't trust the writer


def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """Return every chunk, checking each CRC."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    chunks: list[tuple[bytes, bytes]] = []
    pos = 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF
        chunks.append((kind, body))
        pos += 12 + length
    return chunks


def jpeg_segments(data: bytes) -> list[tuple[int, bytes]]:
    """Return the segments before the image data."""
    segments: list[tuple[int, bytes]] = []
    pos = 2
    while data[pos + 1] != 0xDA:
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        segments.append((data[pos + 1], data[pos + 4 : pos + 2 + length]))
        pos += 2 + length
    return segments


def tiff_tags(tiff: bytes) -> dict[int, object]:
    """Return IFD0's and the EXIF IFD's tags, decoded."""
    assert tiff[:4] == b"II*\x00"

    def read(offset: int) -> dict[int, object]:
        (count,) = struct.unpack("<H", tiff[offset : offset + 2])
        tags: dict[int, object] = {}
        for i in range(count):
            entry = tiff[offset + 2 + 12 * i : offset + 14 + 12 * i]
            tag, kind, n = struct.unpack("<HHI", entry[:8])
            size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}[kind] * n
            raw = (
                entry[8 : 8 + size]
                if size <= 4
                else tiff[
                    struct.unpack("<I", entry[8:])[0] : struct.unpack("<I", entry[8:])[
                        0
                    ]
                    + size
                ]
            )
            if kind == 2:
                assert raw.endswith(b"\x00")
                tags[tag] = raw[:-1].decode("utf-8")
            elif kind == 3:
                tags[tag] = struct.unpack("<H", raw)[0]
            elif kind == 4:
                tags[tag] = struct.unpack("<I", raw)[0]
            elif kind == 5:
                num, den = struct.unpack("<II", raw)
                tags[tag] = num / den
            elif tag in (0x9C9B, 0x9C9D):
                tags[tag] = raw.decode("utf-16-le").rstrip("\x00")
            else:
                tags[tag] = raw
        return tags

    tags = read(struct.unpack("<I", tiff[4:8])[0])
    exif_ifd = tags.pop(0x8769, None)
    if isinstance(exif_ifd, int):
        tags.update(read(exif_ifd))
    return tags


def xmp_values(packet: bytes) -> dict[str, str]:
    """Return the XMP properties as ``prefix:name`` to text."""
    root = ET.fromstring(  # noqa: S314 — our own packet
        packet.decode("utf-8").split("?>", 1)[1].rsplit("<?", 1)[0]
    )
    found: dict[str, str] = {}
    for prefix, uri in XMP_NS.items():
        if prefix == "rdf":
            continue
        for element in root.iter():
            if element.tag.startswith(f"{{{uri}}}"):
                text = "".join(element.itertext()).strip()
                found[f"{prefix}:{element.tag.split('}')[1]}"] = text
    return found


def png_metadata(data: bytes) -> tuple[dict[int, object], dict[str, str], set[bytes]]:
    """Return a PNG's EXIF tags, XMP values and chunk types."""
    chunks = png_chunks(data)
    exif = next((body for kind, body in chunks if kind == b"eXIf"), None)
    xmp = next(
        (
            body.split(b"\x00", 1)[1][4:]
            for kind, body in chunks
            if kind == b"iTXt" and body.startswith(b"XML:com.adobe.xmp\x00")
        ),
        None,
    )
    return (
        tiff_tags(exif) if exif is not None else {},
        xmp_values(xmp) if xmp is not None else {},
        {kind for kind, _ in chunks},
    )


def encoded(image: QImage, fmt: bytes) -> bytes:
    """Return ``image`` as Qt writes it."""
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    written = QImageWriter(buffer, fmt).write(image)
    assert written
    return bytes(buffer.data().data())


class TestWhatIsRecorded:
    """The settings decide every field."""

    def test_defaults_record_time_version_and_scaling_only(self) -> None:
        """By default: capture time, version, DPI. No title, name or computer."""
        meta = ImageMetadata.build(
            OutputSettings(), software="VerdiClip 9", capture=capture(), computer="PC"
        )

        assert meta == ImageMetadata(software="VerdiClip 9", taken_at=TAKEN, dpi=168.0)

    def test_off_records_nothing(self) -> None:
        """Turning metadata off drops even the user's own fields."""
        settings = replace(EVERYTHING, embed_metadata=False)

        meta = ImageMetadata.build(settings, software="V", capture=capture())

        assert meta.is_empty

    def test_opt_in_fields(self) -> None:
        """Each opt-in field appears once turned on; typed text is trimmed."""
        meta = ImageMetadata.build(
            EVERYTHING, software="V", capture=capture(), computer=" DESK-1 "
        )

        assert (meta.title, meta.author, meta.copyright, meta.computer) == (
            WINDOW,
            "Ada Lovelace",
            "© 2026 Ada",
            "DESK-1",
        )

    @pytest.mark.parametrize(
        "title", ["Screenshot", "Screen", "Scrolling capture", " "]
    )
    def test_generic_names_are_not_window_titles(self, title: str) -> None:
        """Areas and full screens have no window title to record."""
        meta = ImageMetadata.build(EVERYTHING, software="V", capture=capture(title))

        assert meta.title == ""

    def test_an_area_inside_a_window_records_that_window(self) -> None:
        """A generic area name gives way to the window the area lay inside."""
        inside = CaptureProvenance.create("Screenshot", TAKEN, 1.0, "Notepad")

        on = ImageMetadata.build(EVERYTHING, software="V", capture=inside)
        off = ImageMetadata.build(OutputSettings(), software="V", capture=inside)

        assert (on.title, off.title) == ("Notepad", "")

    def test_an_opened_file_gets_no_capture_facts(self) -> None:
        """VerdiClip doesn't know when or where an opened file's pixels came from."""
        meta = ImageMetadata.build(
            EVERYTHING, software="V", capture=None, computer="PC"
        )

        assert (meta.taken_at, meta.dpi, meta.title) == (None, None, "")
        assert (meta.software, meta.author, meta.computer) == (
            "V",
            "Ada Lovelace",
            "PC",
        )

    @pytest.mark.parametrize("scale", [None, 0.0])
    def test_unknown_scaling_records_no_resolution(self, scale: float | None) -> None:
        """An unknown monitor leaves Qt's 96 DPI default."""
        meta = ImageMetadata.build(
            OutputSettings(), software="V", capture=capture(scale=scale)
        )

        assert meta.dpi is None

    def test_long_text_is_clipped(self) -> None:
        """No field can outgrow a JPEG segment."""
        settings = replace(EVERYTHING, metadata_author="a" * 70000)

        meta = ImageMetadata.build(settings, software="V", capture=capture("t" * 70000))

        assert (len(meta.author), len(meta.title)) == (MAX_TEXT, MAX_TEXT)


class TestSavedPng:
    """PNG: XMP for File Explorer, EXIF for everything else."""

    def test_everything_round_trips(
        self, tmp_path: Path, sample_image: QImage, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each opt-in field lands in EXIF and XMP; the image still loads."""
        monkeypatch.setattr("socket.gethostname", lambda: "DESK-1")
        settings = replace(EVERYTHING, directory=tmp_path)
        path = ImageDelivery(settings).save(sample_image, tmp_path / "a.png", capture())

        exif, xmp, kinds = png_metadata(path.read_bytes())

        assert QImage(str(path)).size() == sample_image.size()
        # Non-ASCII text skips the ASCII-only tags
        assert exif == {
            0x011A: 168.0,
            0x011B: 168.0,
            0x0128: 2,
            0x0131: f"VerdiClip {VERSION}",
            0x013B: "Ada Lovelace",
            0x013C: "DESK-1",
            0x9C9B: WINDOW,
            0x9C9D: "Ada Lovelace",
            0x9000: b"0232",
            0x9003: "2026:12:05 14:03:09",
            0x9004: "2026:12:05 14:03:09",
            0x9011: "-08:00",
            0x9012: "-08:00",
        }
        assert xmp == {
            "dc:title": WINDOW,
            "verdiclip:WindowTitle": WINDOW,
            "dc:creator": "Ada Lovelace",
            "dc:rights": "© 2026 Ada",
            "xmp:CreatorTool": f"VerdiClip {VERSION}",
            "xmp:CreateDate": "2026-12-05T14:03:09-08:00",
            "photoshop:DateCreated": "2026-12-05T14:03:09-08:00",
            "exif:DateTimeOriginal": "2026-12-05T14:03:09-08:00",
        }
        assert {b"tEXt", b"zTXt", b"tIME"}.isdisjoint(kinds)

    def test_resolution_follows_display_scaling(
        self, tmp_path: Path, sample_image: QImage
    ) -> None:
        """At 175% scaling the file says 168 DPI, which Qt reads back."""
        settings = OutputSettings(directory=tmp_path)
        path = ImageDelivery(settings).save(sample_image, tmp_path / "a.png", capture())

        loaded = QImageReader(str(path)).read()

        assert round(loaded.dotsPerMeterX() * 0.0254) == 168
        assert round(loaded.dotsPerMeterY() * 0.0254) == 168

    def test_off_writes_no_metadata_chunks(
        self, tmp_path: Path, sample_image: QImage
    ) -> None:
        """Stripped files have pixels and a standard 96 DPI only."""
        settings = replace(EVERYTHING, directory=tmp_path, embed_metadata=False)
        path = ImageDelivery(settings).save(sample_image, tmp_path / "a.png", capture())

        chunks = png_chunks(path.read_bytes())
        kinds = [kind for kind, _ in chunks]

        assert kinds[0] == b"IHDR"
        assert kinds[-1] == b"IEND"
        assert {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}.isdisjoint(kinds)
        phys = next(body for kind, body in chunks if kind == b"pHYs")
        assert phys == struct.pack(">IIB", 3780, 3780, 1)

    def test_inherited_metadata_is_dropped(self, sample_image: QImage) -> None:
        """Text the source image carried never survives a save."""
        sample_image.setText("Comment", "secret")
        data = encoded(sample_image, b"png")
        assert b"secret" in data

        rewritten = PngMetadata.apply(data, ImageMetadata(software="V"))

        assert b"secret" not in rewritten
        assert not QImage.fromData(rewritten).isNull()

    def test_non_ascii_text_survives(self) -> None:
        """Any characters reach XMP and Windows' UCS-2 tags, never ASCII tags."""
        meta = ImageMetadata(
            title="日本語 <&> “q”", author="Zoë", copyright="©", computer="PC-é"
        )

        exif = tiff_tags(ExifEncoder.encode(meta))
        xmp = xmp_values(XmpEncoder.encode(meta))

        assert exif == {0x9C9B: "日本語 <&> “q”", 0x9C9D: "Zoë"}
        assert xmp["verdiclip:WindowTitle"] == "日本語 <&> “q”"
        assert (xmp["dc:title"], xmp["dc:creator"], xmp["dc:rights"]) == (
            "日本語 <&> “q”",
            "Zoë",
            "©",
        )

    def test_window_title_has_its_own_field(self) -> None:
        """Only a title gets VerdiClip's own field, under its own namespace."""
        titled = XmpEncoder.encode(ImageMetadata(title="Q3 plan.docx - Word"))
        untitled = XmpEncoder.encode(ImageMetadata(author="Ada"))

        assert xmp_values(titled)["verdiclip:WindowTitle"] == "Q3 plan.docx - Word"
        assert "verdiclip:WindowTitle" not in xmp_values(untitled)

    def test_xml_forbidden_characters_are_dropped(self) -> None:
        """Control characters can't make the XMP packet unreadable."""
        meta = ImageMetadata(title="a\x0bb\x00c", author="x\ty\nz", copyright="\ufffe©")

        xmp = xmp_values(XmpEncoder.encode(meta))

        assert (xmp["dc:title"], xmp["dc:creator"], xmp["dc:rights"]) == (
            "abc",
            "x\ty\nz",
            "©",
        )

    def test_ascii_text_fills_the_standard_tags(self) -> None:
        """Plain text goes in the standard EXIF tags too."""
        meta = ImageMetadata(
            title="Notepad", author="Ada", copyright="(c) Ada", computer="PC"
        )

        exif = tiff_tags(ExifEncoder.encode(meta))

        assert (exif[0x010E], exif[0x013B], exif[0x8298], exif[0x013C]) == (
            "Notepad",
            "Ada",
            "(c) Ada",
            "PC",
        )

    def test_nothing_to_say_writes_no_blocks(self) -> None:
        """Empty metadata makes no EXIF or XMP."""
        assert ExifEncoder.encode(ImageMetadata()) == b""
        assert XmpEncoder.encode(ImageMetadata()) == b""

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param(b"GIF89a", id="not-png"),
            pytest.param(b"\x89PNG\r\n\x1a\n", id="no-chunks"),
            pytest.param(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00IDAT\x00\x00\x00\x00", id="no-ihdr"
            ),
            pytest.param(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + b"\x00" * 17, id="no-iend"
            ),
            pytest.param(b"\x89PNG\r\n\x1a\n\x00\x00\x10\x00IHDR", id="truncated"),
        ],
    )
    def test_malformed_png_is_refused(self, data: bytes) -> None:
        """A PNG the writer can't parse is an error, never a corrupt file."""
        with pytest.raises(ValueError, match="PNG"):
            PngMetadata.apply(data, ImageMetadata())


class TestSavedJpeg:
    """JPEG: EXIF and XMP, and the JFIF density matches."""

    def test_everything_round_trips(self, tmp_path: Path, sample_image: QImage) -> None:
        """EXIF and XMP follow JFIF; the image still loads."""
        settings = replace(EVERYTHING, directory=tmp_path, metadata_computer_name=False)
        path = ImageDelivery(settings).save(sample_image, tmp_path / "a.jpg", capture())
        data = path.read_bytes()

        segments = jpeg_segments(data)
        markers = [marker for marker, _ in segments]
        exif = next(b for m, b in segments if m == 0xE1 and b.startswith(b"Exif\0\0"))
        xmp = next(b for m, b in segments if m == 0xE1 and b.startswith(b"http://ns"))
        jfif = segments[0][1]

        assert QImage(str(path)).size() == sample_image.size()
        assert markers[:3] == [0xE0, 0xE1, 0xE1]
        assert struct.unpack(">BHH", jfif[7:12]) == (1, 168, 168)
        tags = tiff_tags(exif[6:])
        assert (tags[0x9C9B], tags[0x9003], tags[0x011A]) == (
            WINDOW,
            "2026:12:05 14:03:09",
            168.0,
        )
        assert 0x013C not in tags
        assert xmp_values(xmp.split(b"\x00", 1)[1])["dc:title"] == WINDOW

    def test_off_drops_comments_exif_and_xmp(self, sample_image: QImage) -> None:
        """Stripping keeps JFIF at 96 DPI and removes every comment."""
        sample_image.setText("Description", "secret")
        data = encoded(sample_image, b"jpg")
        assert b"secret" in data

        rewritten = JpegMetadata.apply(data, ImageMetadata())
        segments = jpeg_segments(rewritten)

        assert b"secret" not in rewritten
        assert all(marker not in (0xE1, 0xFE) for marker, _ in segments)
        assert struct.unpack(">BHH", segments[0][1][7:12]) == (1, 96, 96)
        assert not QImage.fromData(rewritten).isNull()

    def test_without_jfif_metadata_goes_first(self) -> None:
        """A stream that starts with another segment still gets its EXIF."""
        quant = b"\xff\xdb\x00\x04\x00\x00"
        data = b"\xff\xd8" + quant + b"\xff\xda\x00\x02rest"

        rewritten = JpegMetadata.apply(data, ImageMetadata(software="V"))

        assert rewritten.startswith(b"\xff\xd8\xff\xe1")
        assert rewritten.endswith(quant + b"\xff\xda\x00\x02rest")

    def test_fill_bytes_and_standalone_markers_are_skipped(self) -> None:
        """Padding and restart markers before SOS don't confuse the parser."""
        data = b"\xff\xd8\xff\xff\xd0\xff\xda\x00\x02rest"

        rewritten = JpegMetadata.apply(data, ImageMetadata(software="V"))

        assert rewritten.endswith(b"\xff\xda\x00\x02rest")
        assert b"Exif\x00\x00" in rewritten

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param(b"\x89PNG", id="not-jpeg"),
            pytest.param(b"\xff\xd8\x00\x00\x00\x00", id="no-marker"),
            pytest.param(b"\xff\xd8\xff\xe0\x10\x00", id="truncated"),
            pytest.param(b"\xff\xd8\xff\xe0\x00\x01xx", id="short-length"),
            pytest.param(b"\xff\xd8", id="no-image-data"),
        ],
    )
    def test_malformed_jpeg_is_refused(self, data: bytes) -> None:
        """A JPEG the writer can't parse is an error, never a corrupt file."""
        with pytest.raises(ValueError, match="JPEG"):
            JpegMetadata.apply(data, ImageMetadata())


class TestOtherDestinations:
    """Where metadata never goes."""

    def test_clipboard_image_has_no_metadata(
        self, sample_image: QImage, qapp: QGuiApplication
    ) -> None:
        """Copying sends pixels only, whatever the settings."""
        del qapp
        ImageDelivery(EVERYTHING).copy(sample_image)

        copied = QGuiApplication.clipboard().image()

        assert copied.textKeys() == []

    def test_other_formats_are_written_without_our_metadata(
        self, tmp_path: Path, sample_image: QImage
    ) -> None:
        """TIFF and the rest keep only what Qt writes for the pixels."""
        settings = replace(EVERYTHING, directory=tmp_path)
        path = ImageDelivery(settings).save(
            sample_image, tmp_path / "a.tiff", capture()
        )

        assert WINDOW.encode("utf-8") not in path.read_bytes()
        assert QImage(str(path)).size() == sample_image.size()


class TestDisplayScaling:
    """The captured monitor decides the resolution."""

    def test_scale_of_the_monitor_holding_a_point(self) -> None:
        """Each point maps to its own monitor; off-screen is unknown."""
        screens = [
            ScreenGeometry("A", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1080), 1.0),
            ScreenGeometry(
                "B", Rect(1920, 0, 1097, 617), Rect(1920, 0, 1920, 1080), 1.75
            ),
        ]

        assert ScreenLayout.scale_at(Point(100, 100), screens) == 1.0
        assert ScreenLayout.scale_at(Point(2500, 500), screens) == 1.75
        assert ScreenLayout.scale_at(Point(-5, -5), screens) is None

    def test_scale_defaults_to_the_attached_screens(
        self, qapp: QGuiApplication
    ) -> None:
        """Without a list, Qt's screens are used."""
        del qapp
        screen = ScreenLayout.current()[0]

        assert ScreenLayout.scale_at(screen.physical.center) == screen.scale
