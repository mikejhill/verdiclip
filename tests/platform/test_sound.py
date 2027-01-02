"""Listening to sound devices, and following Windows' default device."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass, field
from typing import Any

import pytest

from verdiclip.exceptions import PlatformError
from verdiclip.platform import sound
from verdiclip.platform.sound import (
    ComThread,
    HeardSound,
    SoundListener,
    WasapiDevice,
    WasapiSpeaker,
)


def _windows_error(code: int) -> OSError:
    if sys.platform == "win32":
        return OSError(0, "failed", None, code)
    err = OSError("failed")
    vars(err)["winerror"] = code  # Only Windows' OSError has it
    return err


@dataclass(slots=True)
class Device:
    """A device that says what it is told to."""

    identifier: str
    unplugged: bool = False
    closed: bool = False

    def read(self) -> list[HeardSound]:
        """Return one packet naming the device."""
        if self.unplugged:
            raise OSError("device invalidated")
        return [HeardSound(0, self.identifier.encode())]

    def close(self) -> None:
        """Remember it."""
        self.closed = True


@dataclass(slots=True)
class Windows:
    """The default device, which the user can change."""

    default: Device | None
    clock: float = 0.0
    opened: list[Device] = field(default_factory=list)

    def open(self) -> Device:
        """Open the default device."""
        if self.default is None:
            raise _windows_error(-2147023728)
        self.opened.append(self.default)
        return self.default

    def identifier(self) -> str:
        """Name the default device."""
        if self.default is None:
            raise OSError("none")
        return self.default.identifier

    def listener(self) -> SoundListener:
        """Listen as the recorder does."""
        return SoundListener(
            speakers=True,
            open_device=self.open,
            default_identifier=self.identifier,
            now=lambda: self.clock,
        )


def _heard(listener: SoundListener) -> bytes:
    return b"".join(each.samples for each in listener.read())


def test_follows_the_default_device() -> None:
    """Plugging in headphones moves the recording to them within a second."""
    speakers, headphones = Device("speakers"), Device("headphones")
    windows = Windows(speakers)
    listener = windows.listener()
    assert _heard(listener) == b"speakers"

    windows.default = headphones
    assert _heard(listener) == b"speakers"  # Not looked at yet
    windows.clock = 1.5
    listener.read()

    assert speakers.closed
    assert _heard(listener) == b"headphones"
    windows.clock = 3
    listener.read()
    assert windows.opened == [speakers, headphones]  # Not reopened needlessly
    listener.close()
    listener.close()
    assert headphones.closed


def test_survives_losing_its_device() -> None:
    """Unplugging records silence until there is a device again."""
    first, second = Device("first"), Device("second")
    windows = Windows(first)
    listener = windows.listener()
    first.unplugged = True
    windows.default = None

    assert _heard(listener) == b""
    assert first.closed
    windows.clock = 1.5
    assert _heard(listener) == b""
    windows.default = second
    windows.clock = 3
    listener.read()

    assert _heard(listener) == b"second"


@pytest.mark.parametrize(
    ("speakers", "code", "reason"),
    [
        (True, -2147023728, "no speakers or headphones"),
        (True, -1, "System audio can't be recorded"),
        (False, -2147024891, "Let desktop apps access your microphone"),
        (False, -2147023728, "There is no microphone"),
        (False, -1, "The microphone can't be recorded"),
    ],
)
def test_says_what_to_do_about_a_missing_device(
    speakers: bool,  # noqa: FBT001 - test parameter
    code: int,
    reason: str,
) -> None:
    """Each common failure has its own explanation."""

    def fail() -> Device:
        raise _windows_error(code)

    with pytest.raises(PlatformError, match=reason):
        SoundListener(speakers=speakers, open_device=fail)


class FakeCom:
    """WASAPI's objects in one, answering by vtable slot."""

    def __init__(self, packets: list[tuple[int, int]] | None = None) -> None:
        self.packets = packets or []  # Frames and flags
        self.fail_at: int | None = None
        self.flags = 0
        self.queued = 0
        self.calls: list[int] = []
        self.releases = 0
        self._name = ctypes.c_wchar_p("speakers")
        self._data = ctypes.create_string_buffer(b"\x01\x02\x03\x04" * 1000)

    def call(self, slot: int, _types: object, *args: Any) -> int:  # noqa: ANN401
        """Answer one call."""
        self.calls.append(slot)
        if slot == self.fail_at:
            raise _windows_error(-1)
        if slot in {4, 6} and len(args) == 1:  # Buffer size, queued samples
            args[0]._obj.value = 1000 if slot == 4 else self.queued
        elif slot == 3 and len(args) == 2:
            args[1]._obj.value = ctypes.addressof(self._data)
        elif slot == 4 and len(args) == 2:
            assert isinstance(args[0], int)
            self.queued += args[0]
        elif len(args) == 1 and slot == 5:
            self._answer_next(args[0])
        elif slot == 3 and len(args) == 6:
            assert isinstance(args[1], int)
            self.flags = args[1]
        elif slot == 3 and len(args) == 5:
            frames, flags = self.packets.pop(0)
            for target, value in zip(
                args,
                (ctypes.addressof(self._data), frames, flags, 0, 20_000_000),
                strict=True,
            ):
                target._obj.value = value
        return 0

    def written(self, size: int) -> bytes:
        """Return the start of what was played."""
        return self._data.raw[:size]

    def _answer_next(self, target: Any) -> None:  # noqa: ANN401
        found = target._obj
        if isinstance(found, ctypes.c_wchar_p):
            # Windows' caller frees it, so hand out memory Windows gave
            size = 2 * len("speakers\0")
            allocate = ctypes.WinDLL("ole32").CoTaskMemAlloc
            allocate.restype = ctypes.c_void_p
            memory = allocate(size)
            ctypes.memmove(memory, self._name, size)
            ctypes.cast(
                ctypes.byref(found), ctypes.POINTER(ctypes.c_void_p)
            ).contents.value = memory
        else:
            found.value = self.packets[0][0] if self.packets else 0

    def obtain(self, *_args: object) -> FakeCom:
        """Hand out the capture client."""
        return self

    def release(self) -> None:
        """Count it."""
        self.releases += 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM")
class TestWasapi:
    """The Windows calls, over a pretend device."""

    @pytest.fixture
    def com(self, monkeypatch: pytest.MonkeyPatch) -> FakeCom:
        """Return the object every COM call reaches."""
        fake = FakeCom([(10, 0), (5, 0x2), (4, 0x4)])

        class Wrapper:
            """Stands for the class itself."""

            create = staticmethod(lambda *_ids: fake)

            def __new__(cls, _pointer: object) -> FakeCom:
                return fake

        monkeypatch.setattr(sound, "ComObject", Wrapper)
        return fake

    def test_reads_packets(self, com: FakeCom) -> None:
        """Sound, silence, and a packet without a usable time all arrive."""
        device = WasapiDevice.open(speakers=True)
        heard = device.read()
        device.close()

        assert device.identifier == "speakers"
        assert WasapiDevice.default_identifier(speakers=True) == "speakers"
        assert com.flags & 0x0002_0000  # Loopback
        assert heard[0].samples == b"\x01\x02\x03\x04" * 10
        assert heard[1].samples == bytes(20)
        assert len(heard[2].samples) == 16
        assert heard[0].moment == heard[1].moment  # Both at 2 s on Windows' counter
        assert device.read() == []

    def test_the_microphone_is_not_a_loopback(self, com: FakeCom) -> None:
        """A microphone is opened for what it hears."""
        WasapiDevice.open(speakers=False)
        assert not com.flags & 0x0002_0000

    def test_a_failed_start_releases_everything(self, com: FakeCom) -> None:
        """Nothing stays open when Windows refuses."""
        com.fail_at = 10
        with pytest.raises(OSError, match="failed"):
            WasapiDevice.open(speakers=True)
        assert com.releases == 3  # Enumerator, client, device

    def test_closing_an_unplugged_device(self, com: FakeCom) -> None:
        """A device that can't even be stopped is still released."""
        device = WasapiDevice.open(speakers=True)
        com.fail_at = 11
        before = com.releases
        device.close()
        assert com.releases == before + 2

    def test_plays_sound(self, com: FakeCom) -> None:
        """Playing starts with the first samples; what is queued isn't heard yet."""
        speaker = WasapiSpeaker()
        assert not com.flags & 0x0002_0000  # Not a loopback
        assert speaker.room() == 1000
        speaker.write(b"")
        assert 10 not in com.calls
        speaker.write(b"\x05\x06\x07\x08" * 30)
        speaker.write(b"\x05\x06\x07\x08" * 20)
        assert com.calls.count(10) == 1
        assert com.written(4) == b"\x05\x06\x07\x08"
        assert speaker.room() == 950
        com.queued = 15
        assert speaker.played() == 35
        com.fail_at = 11  # Unplugged
        before = com.releases
        speaker.close()
        assert com.releases == before + 2

    def test_no_speakers_is_explained(self, com: FakeCom) -> None:
        """Nothing stays open when Windows refuses."""
        com.fail_at = 4
        with pytest.raises(PlatformError, match="can't be played"):
            WasapiSpeaker()
        assert com.releases == 3  # Enumerator, device, client

    def test_real_devices_open_or_explain(self) -> None:
        """This PC's devices either work or give a reason (CI has none)."""
        with ComThread():
            for speakers in (True, False):
                try:
                    listener = SoundListener(speakers=speakers)
                except PlatformError as err:
                    assert str(err)  # noqa: PT017 - either outcome is fine
                else:
                    listener.read()
                    listener.close()
