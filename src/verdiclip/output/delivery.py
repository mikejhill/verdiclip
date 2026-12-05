"""Deliver finished images to the clipboard, a file, or a printer."""

from __future__ import annotations

import logging
import socket
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSaveFile, Qt
from PySide6.QtGui import (
    QClipboard,
    QGuiApplication,
    QImage,
    QImageWriter,
    QPageLayout,
    QPainter,
)
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QWidget

from verdiclip import APP_NAME, VERSION
from verdiclip.exceptions import DeliveryError
from verdiclip.output.metadata import (
    CaptureFacts,
    ImageMetadata,
    JpegMetadata,
    PngMetadata,
)
from verdiclip.output.naming import FilenamePattern
from verdiclip.settings import ImageFormat, OutputSettings

logger = logging.getLogger(__name__)


class ImageDelivery:
    """Copy, save, and print images according to output settings."""

    def __init__(self, settings: OutputSettings) -> None:
        self._settings = settings

    @property
    def settings(self) -> OutputSettings:
        """Return the output settings in use."""
        return self._settings

    def use(self, settings: OutputSettings) -> None:
        """Deliver with ``settings`` from now on (the user changed Settings)."""
        self._settings = settings

    # Clipboard

    def copy(self, image: QImage) -> None:
        """Put ``image`` on the system clipboard.

        Raises:
            DeliveryError: If no clipboard is available.
        """
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            msg = "The system clipboard is not available"
            raise DeliveryError(msg)
        clipboard.setImage(image, QClipboard.Mode.Clipboard)
        logger.info("Copied %dx%d image to clipboard", image.width(), image.height())

    # Files

    def auto_path(self, *, title: str = "", moment: datetime | None = None) -> Path:
        """Return the next free path from the filename pattern."""
        when = moment if moment is not None else datetime.now().astimezone()
        pattern = FilenamePattern(self._settings.filename_pattern)
        return pattern.resolve(
            self._settings.directory,
            self._settings.image_format,
            moment=when,
            title=title,
        )

    def save(
        self, image: QImage, path: Path, capture: CaptureFacts | None = None
    ) -> Path:
        """Write ``image`` to ``path``; the format follows the file extension.

        PNG and JPEG files get the metadata the output settings allow, from
        ``capture`` when the image is a screenshot; any other metadata the
        image carried is dropped.

        Raises:
            DeliveryError: If the format is unsupported or the write fails.
        """
        image_format = self.format_for(path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as err:
            msg = f"Could not create folder {path.parent}: {err.strerror}"
            raise DeliveryError(msg) from err
        to_write = image
        if image_format in (ImageFormat.JPG, ImageFormat.BMP):
            to_write = self._flatten_alpha(image)
        if image_format in (ImageFormat.PNG, ImageFormat.JPG):
            payload = self._encode(to_write, image_format, path, capture)
            self._write_bytes(payload, path)
        else:
            self._write_image(to_write, image_format, path)
        logger.info("Saved image to %s", path)
        return path

    def metadata_for(self, capture: CaptureFacts | None) -> ImageMetadata:
        """Return the metadata a save of ``capture`` would embed."""
        return ImageMetadata.build(
            self._settings,
            software=f"{APP_NAME} {VERSION}",
            capture=capture,
            computer=socket.gethostname()
            if self._settings.metadata_computer_name
            else "",
        )

    def _encode(
        self,
        image: QImage,
        image_format: ImageFormat,
        path: Path,
        capture: CaptureFacts | None,
    ) -> bytes:
        """Return ``image`` encoded with Qt, then with its metadata replaced.

        Raises:
            DeliveryError: If encoding fails.
        """
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        writer = QImageWriter(buffer, image_format.value.encode())
        if image_format is ImageFormat.JPG:
            writer.setQuality(self._settings.jpeg_quality)
        if not writer.write(image):
            msg = f"Could not save {path.name}: {writer.errorString()}"
            raise DeliveryError(msg)
        data = bytes(buffer.data().data())
        meta = self.metadata_for(capture)
        try:
            if image_format is ImageFormat.PNG:
                return PngMetadata.apply(data, meta)
            return JpegMetadata.apply(data, meta)
        except ValueError as err:
            msg = f"Could not save {path.name}: {err}"
            raise DeliveryError(msg) from err

    @staticmethod
    def _open_destination(path: Path) -> QSaveFile:
        """Return an atomic writer for ``path``, already open.

        Raises:
            DeliveryError: If the file can't be opened.
        """
        destination = QSaveFile(str(path))
        destination.setDirectWriteFallback(False)
        if not destination.open(QIODevice.OpenModeFlag.WriteOnly):
            raise DeliveryError(
                f"Could not save {path.name}: {destination.errorString()}"
            )
        return destination

    @classmethod
    def _write_bytes(cls, payload: bytes, path: Path) -> None:
        """Write ``payload`` to ``path`` atomically.

        Raises:
            DeliveryError: If the write fails.
        """
        destination = cls._open_destination(path)
        if destination.write(payload) != len(payload):
            error = destination.errorString()
            destination.cancelWriting()
            destination.commit()
            raise DeliveryError(f"Could not save {path.name}: {error}")
        cls._commit(destination, path)

    def _write_image(
        self, image: QImage, image_format: ImageFormat, path: Path
    ) -> None:
        """Write ``image`` straight through Qt (formats without our metadata).

        Raises:
            DeliveryError: If the write fails.
        """
        destination = self._open_destination(path)
        writer = QImageWriter(destination, image_format.value.encode())
        if not writer.write(image):
            destination.cancelWriting()
            destination.commit()
            msg = f"Could not save {path.name}: {writer.errorString()}"
            raise DeliveryError(msg)
        self._commit(destination, path)

    @staticmethod
    def _commit(destination: QSaveFile, path: Path) -> None:
        """Replace ``path`` with what was written.

        Raises:
            DeliveryError: If the replace fails.
        """
        if not destination.commit():
            raise DeliveryError(
                f"Could not save {path.name}: {destination.errorString()}"
            )

    @staticmethod
    def format_for(path: Path) -> ImageFormat:
        """Return the image format implied by ``path``'s extension.

        Raises:
            DeliveryError: If the extension is not a supported format.
        """
        ext = path.suffix.lower().lstrip(".")
        aliases = {"jpeg": "jpg", "tif": "tiff"}
        try:
            return ImageFormat(aliases.get(ext, ext))
        except ValueError as err:
            supported = ", ".join(f".{f.value}" for f in ImageFormat)
            msg = f"Unsupported file type {path.suffix!r}; use one of {supported}"
            raise DeliveryError(msg) from err

    @staticmethod
    def _flatten_alpha(image: QImage) -> QImage:
        """Composite ``image`` onto white for formats without transparency."""
        result = QImage(image.size(), QImage.Format.Format_RGB32)
        result.fill(Qt.GlobalColor.white)
        painter = QPainter(result)
        painter.drawImage(QPointF(0, 0), image)
        painter.end()
        return result

    # Printing

    def print_image(self, image: QImage, parent: QWidget | None = None) -> bool:
        """Show the print dialog and print ``image``; return True if printed."""
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        landscape = image.width() > image.height()
        printer.setPageOrientation(
            QPageLayout.Orientation.Landscape
            if landscape
            else QPageLayout.Orientation.Portrait
        )
        dialog = QPrintDialog(printer, parent)
        dialog.setWindowTitle("Print image")
        if dialog.exec() != QPrintDialog.DialogCode.Accepted:
            return False
        self.render_to_printer(image, printer)
        return True

    @staticmethod
    def render_to_printer(image: QImage, printer: QPrinter) -> None:
        """Paint ``image`` centered and scaled to fit the printable page."""
        painter = QPainter()
        if not painter.begin(printer):
            msg = "Could not start printing"
            raise DeliveryError(msg)
        try:
            page = printer.pageRect(QPrinter.Unit.DevicePixel)
            size = (
                image.size()
                .toSizeF()
                .scaled(page.size(), Qt.AspectRatioMode.KeepAspectRatio)
            )
            x = (page.width() - size.width()) / 2
            y = (page.height() - size.height()) / 2
            painter.drawImage(QRectF(QPointF(x, y), size), image)
        finally:
            painter.end()
