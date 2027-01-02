"""Listen to the speakers or the microphone, and play sound (WASAPI, through ctypes)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Protocol, Self

from verdiclip.exceptions import PlatformError
from verdiclip.platform.com import ComObject, Guid

logger = logging.getLogger(__name__)

SAMPLE_RATE: Final = 48_000
CHANNELS: Final = 2
FRAME_BYTES: Final = 2 * CHANNELS

_ENUMERATOR_CLASS: Final = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_ENUMERATOR: Final = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_CLIENT: Final = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"
_IID_CAPTURE: Final = "C8ADBD64-E71E-48A0-A4DE-185C395CD317"
_IID_RENDER: Final = "F294ACFC-3146-4483-A7BF-ADDCA7C260E2"
_CLSCTX_ALL: Final = 0x17
_RENDER, _CAPTURE, _CONSOLE = 0, 1, 0
# Vtable slots
_GET_DEFAULT_ENDPOINT: Final = 4
_DEVICE_ACTIVATE: Final = 3
_DEVICE_GET_ID: Final = 5
_CLIENT_INITIALIZE: Final = 3
_CLIENT_GET_BUFFER_SIZE: Final = 4
_CLIENT_GET_PADDING: Final = 6
_CLIENT_START: Final = 10
_CLIENT_STOP: Final = 11
_CLIENT_GET_SERVICE: Final = 14
_CAPTURE_GET_BUFFER: Final = 3
_CAPTURE_RELEASE_BUFFER: Final = 4
_CAPTURE_NEXT_PACKET: Final = 5
_RENDER_GET_BUFFER: Final = 3
_RENDER_RELEASE_BUFFER: Final = 4

_LOOPBACK: Final = 0x0002_0000
# Windows converts from whatever the device uses to the format asked for
_CONVERT: Final = 0x8000_0000 | 0x0800_0000
_BUFFER_100NS: Final = 20_000_000  # Two seconds, to ride out a busy moment
_PLAY_BUFFER_100NS: Final = 4_000_000
_SILENT: Final = 0x2
_BAD_TIMESTAMP: Final = 0x4
_ACCESS_DENIED: Final = -2147024891  # 0x80070005
_NOT_FOUND: Final = -2147023728  # 0x80070490
_RECHECK_SECONDS: Final = 1.0


class _WaveFormat(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = (
        ("wFormatTag", wt.WORD),
        ("nChannels", wt.WORD),
        ("nSamplesPerSec", wt.DWORD),
        ("nAvgBytesPerSec", wt.DWORD),
        ("nBlockAlign", wt.WORD),
        ("wBitsPerSample", wt.WORD),
        ("cbSize", wt.WORD),
    )


@dataclass(frozen=True, slots=True)
class HeardSound:
    """16-bit stereo sound and the ``time.perf_counter`` moment it began."""

    moment: float
    samples: bytes


class SoundDevice(Protocol):
    """An open device."""

    @property
    def identifier(self) -> str:
        """Return Windows' name for the device."""

    def read(self) -> list[HeardSound]:
        """Return what was heard since the last call.

        Raises:
            OSError: If the device is gone.
        """

    def close(self) -> None:
        """Stop listening."""


class WasapiDevice:
    """The default speakers' output, or the default microphone, opened once."""

    def __init__(
        self, identifier: str, client: ComObject, capture: ComObject, ahead: float
    ) -> None:
        self._identifier = identifier
        self._client = client
        self._capture = capture
        self._ahead = ahead  # perf_counter minus Windows' performance counter

    @property
    def identifier(self) -> str:
        """Return Windows' name for the device."""
        return self._identifier

    @classmethod
    def open(cls, *, speakers: bool) -> Self:
        """Start listening to the current default device.

        Raises:
            OSError: If there is none, or Windows denies it.
        """
        device = _default_device(speakers=speakers)
        try:
            client = _activate(device)
            try:
                _initialize(client, _LOOPBACK if speakers else 0, _BUFFER_100NS)
                capture = client.obtain(_CLIENT_GET_SERVICE, _IID_CAPTURE)
                client.call(_CLIENT_START, ())
            except OSError:
                client.release()
                raise
            return cls(_identifier(device), client, capture, _clock_offset())
        finally:
            device.release()

    @staticmethod
    def default_identifier(*, speakers: bool) -> str:
        """Return the device that is the default now.

        Raises:
            OSError: If there is none.
        """
        device = _default_device(speakers=speakers)
        try:
            return _identifier(device)
        finally:
            device.release()

    def read(self) -> list[HeardSound]:
        """Return what was heard since the last call.

        Raises:
            OSError: If the device is gone.
        """
        heard = []
        while self._next_packet():
            data = ctypes.c_void_p()
            count, flags = wt.UINT(), wt.DWORD()
            position, counter = ctypes.c_ulonglong(), ctypes.c_ulonglong()
            self._capture.call(
                _CAPTURE_GET_BUFFER,
                (ctypes.c_void_p,) * 5,
                ctypes.byref(data),
                ctypes.byref(count),
                ctypes.byref(flags),
                ctypes.byref(position),
                ctypes.byref(counter),
            )
            size = count.value * FRAME_BYTES
            samples = (
                bytes(size)
                if data.value is None or flags.value & _SILENT
                else ctypes.string_at(data.value, size)
            )
            self._capture.call(_CAPTURE_RELEASE_BUFFER, (wt.UINT,), count.value)
            moment = (
                time.perf_counter() - count.value / SAMPLE_RATE
                if flags.value & _BAD_TIMESTAMP
                else counter.value / 1e7 + self._ahead
            )
            heard.append(HeardSound(moment, samples))
        return heard

    def _next_packet(self) -> int:
        frames = wt.UINT()
        self._capture.call(
            _CAPTURE_NEXT_PACKET, (ctypes.c_void_p,), ctypes.byref(frames)
        )
        return frames.value

    def close(self) -> None:
        """Stop listening."""
        try:
            self._client.call(_CLIENT_STOP, ())
        except OSError as err:  # Unplugged
            logger.debug("Could not stop a sound device: %s", err)
        self._capture.release()
        self._client.release()


def _default_device(*, speakers: bool) -> ComObject:
    enumerator = ComObject.create(_ENUMERATOR_CLASS, _IID_ENUMERATOR)
    try:
        device = ctypes.c_void_p()
        enumerator.call(
            _GET_DEFAULT_ENDPOINT,
            (ctypes.c_int, ctypes.c_int, ctypes.c_void_p),
            _RENDER if speakers else _CAPTURE,
            _CONSOLE,
            ctypes.byref(device),
        )
        return ComObject(device)
    finally:
        enumerator.release()


def _activate(device: ComObject) -> ComObject:
    client = ctypes.c_void_p()
    device.call(
        _DEVICE_ACTIVATE,
        (ctypes.POINTER(Guid), wt.DWORD, ctypes.c_void_p, ctypes.c_void_p),
        ctypes.byref(Guid.parse(_IID_CLIENT)),
        _CLSCTX_ALL,
        None,
        ctypes.byref(client),
    )
    return ComObject(client)


def _initialize(client: ComObject, flags: int, buffer_100ns: int) -> None:
    """Ask for 16-bit stereo, whatever the device itself uses."""
    form = _WaveFormat(
        wFormatTag=1,  # PCM
        nChannels=CHANNELS,
        nSamplesPerSec=SAMPLE_RATE,
        nAvgBytesPerSec=SAMPLE_RATE * FRAME_BYTES,
        nBlockAlign=FRAME_BYTES,
        wBitsPerSample=16,
    )
    client.call(
        _CLIENT_INITIALIZE,
        (
            ctypes.c_int,
            wt.DWORD,
            ctypes.c_longlong,
            ctypes.c_longlong,
            ctypes.POINTER(_WaveFormat),
            ctypes.c_void_p,
        ),
        0,  # Shared with other apps
        _CONVERT | flags,
        buffer_100ns,
        0,
        ctypes.byref(form),
        None,
    )


def _identifier(device: ComObject) -> str:
    text = ctypes.c_wchar_p()
    device.call(_DEVICE_GET_ID, (ctypes.c_void_p,), ctypes.byref(text))
    try:
        return text.value or ""
    finally:
        free = ctypes.WinDLL("ole32").CoTaskMemFree
        free.argtypes = (ctypes.c_void_p,)
        free.restype = None
        free(text)


def _clock_offset() -> float:
    """Return how far ``time.perf_counter`` is ahead of Windows' counter."""
    kernel = ctypes.WinDLL("kernel32")
    ticks, rate = ctypes.c_longlong(), ctypes.c_longlong()
    kernel.QueryPerformanceFrequency(ctypes.byref(rate))
    kernel.QueryPerformanceCounter(ctypes.byref(ticks))
    return time.perf_counter() - ticks.value / rate.value


class Speaker(Protocol):
    """Plays 16-bit stereo sound."""

    def room(self) -> int:
        """Return how many samples can be written now.

        Raises:
            OSError: If the device is gone.
        """

    def write(self, samples: bytes) -> None:
        """Queue ``samples``; the first ones start the sound.

        Raises:
            OSError: If the device is gone.
        """

    def played(self) -> int:
        """Return how many samples were heard so far.

        Raises:
            OSError: If the device is gone.
        """

    def close(self) -> None:
        """Stop the sound at once."""


class WasapiSpeaker:
    """The default speakers or headphones."""

    def __init__(self) -> None:
        """Open the device.

        Raises:
            PlatformError: If there is none.
        """
        try:
            device = _default_device(speakers=True)
            try:
                self._client = _activate(device)
            finally:
                device.release()
            try:
                _initialize(self._client, 0, _PLAY_BUFFER_100NS)
                size = wt.UINT()
                self._client.call(
                    _CLIENT_GET_BUFFER_SIZE, (ctypes.c_void_p,), ctypes.byref(size)
                )
                self._render = self._client.obtain(_CLIENT_GET_SERVICE, _IID_RENDER)
            except OSError:
                self._client.release()
                raise
        except OSError as err:
            msg = f"Sound can't be played: {err}"
            raise PlatformError(msg) from err
        self._size = size.value
        self._written = 0

    def _queued(self) -> int:
        frames = wt.UINT()
        self._client.call(_CLIENT_GET_PADDING, (ctypes.c_void_p,), ctypes.byref(frames))
        return frames.value

    def room(self) -> int:
        """Return how many samples can be written now.

        Raises:
            OSError: If the device is gone.
        """
        return self._size - self._queued()

    def write(self, samples: bytes) -> None:
        """Queue ``samples``; the first ones start the sound.

        Raises:
            OSError: If the device is gone.
        """
        count = len(samples) // FRAME_BYTES
        if not count:
            return
        data = ctypes.c_void_p()
        self._render.call(
            _RENDER_GET_BUFFER, (wt.UINT, ctypes.c_void_p), count, ctypes.byref(data)
        )
        if data.value is not None:
            ctypes.memmove(data.value, samples, count * FRAME_BYTES)
        self._render.call(_RENDER_RELEASE_BUFFER, (wt.UINT, wt.DWORD), count, 0)
        if not self._written:
            self._client.call(_CLIENT_START, ())
        self._written += count

    def played(self) -> int:
        """Return how many samples were heard so far.

        Raises:
            OSError: If the device is gone.
        """
        return self._written - self._queued()

    def close(self) -> None:
        """Stop the sound at once."""
        try:
            self._client.call(_CLIENT_STOP, ())
        except OSError as err:  # Unplugged
            logger.debug("Could not stop the speakers: %s", err)
        self._render.release()
        self._client.release()


class SoundListener:
    """Keeps listening to the default device, also when that changes.

    Plugging in headphones makes them the default; unplugging them ends the
    stream. Either way this moves on to the new default device within a second.
    Use on one thread, where COM is initialized.
    """

    def __init__(
        self,
        *,
        speakers: bool,
        open_device: Callable[[], SoundDevice] | None = None,
        default_identifier: Callable[[], str] | None = None,
        now: Callable[[], float] = time.perf_counter,
    ) -> None:
        """Open the device.

        Raises:
            PlatformError: If there is none, or Windows denies it.
        """
        self._open = open_device or (lambda: WasapiDevice.open(speakers=speakers))
        self._default = default_identifier or (
            lambda: WasapiDevice.default_identifier(speakers=speakers)
        )
        self._now = now
        try:
            self._device: SoundDevice | None = self._open()
        except OSError as err:
            raise PlatformError(_explain(err, speakers=speakers)) from err
        self._recheck_at = now() + _RECHECK_SECONDS

    def read(self) -> list[HeardSound]:
        """Return what was heard since the last call, without waiting."""
        heard: list[HeardSound] = []
        if self._device is not None:
            try:
                heard = self._device.read()
            except OSError as err:
                logger.info("Sound device lost: %s", err)
                self._drop()
        if self._now() >= self._recheck_at:
            self._recheck_at = self._now() + _RECHECK_SECONDS
            self._follow_default()
        return heard

    def _follow_default(self) -> None:
        try:
            if self._device is not None and self._default() == self._device.identifier:
                return
            replacement = self._open()
        except OSError:
            return  # None for now; keep what there is
        self._drop()
        self._device = replacement
        logger.info("Listening to a new default sound device")

    def _drop(self) -> None:
        if self._device is not None:
            self._device.close()
            self._device = None

    def close(self) -> None:
        """Stop listening."""
        self._drop()


def _explain(err: OSError, *, speakers: bool) -> str:
    """Say what the user can do about a device that won't open."""
    code = getattr(err, "winerror", None)
    if speakers:
        if code == _NOT_FOUND:
            return "There are no speakers or headphones to record system audio from"
        return f"System audio can't be recorded: {err}"
    if code == _ACCESS_DENIED:
        return (
            "Windows blocks the microphone. Turn on “Let desktop apps access "
            "your microphone” in Windows Settings > Privacy & security > Microphone"
        )
    if code == _NOT_FOUND:
        return "There is no microphone"
    return f"The microphone can't be recorded: {err}"


class ComThread:
    """Initializes COM for the thread it is used on, and releases it."""

    def __enter__(self) -> Self:
        """Initialize COM for background work."""
        ctypes.WinDLL("ole32").CoInitializeEx(None, 0)
        return self

    def __exit__(self, *_exc: object) -> None:
        """Release COM."""
        ctypes.WinDLL("ole32").CoUninitialize()
