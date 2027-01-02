"""Sound from two devices on one timeline."""

from __future__ import annotations

from array import array

from verdiclip.platform.sound import CHANNELS, SAMPLE_RATE
from verdiclip.recording.mixer import AudioMixer


def _sound(level: int, seconds: float) -> bytes:
    return array("h", [level] * round(seconds * SAMPLE_RATE) * CHANNELS).tobytes()


def _levels(mixed: bytes, *moments: float) -> list[int]:
    samples = array("h", mixed)
    return [samples[round(m * SAMPLE_RATE) * CHANNELS] for m in moments]


def test_devices_add_up_without_wrapping_around() -> None:
    """Two sounds play together, and very loud ones stay at full volume."""
    mixer = AudioMixer(2)
    mixer.add(0, 0, _sound(1000, 1))
    mixer.add(1, 0, _sound(200, 1))
    mixer.add(0, 1, _sound(30_000, 1))
    mixer.add(1, 1, _sound(30_000, 1))
    mixer.add(0, 2, _sound(-30_000, 1))
    mixer.add(1, 2, _sound(-30_000, 1))

    assert _levels(mixer.take_until(3), 0.5, 1.5, 2.5) == [1200, 32_767, -32_768]


def test_a_silent_stretch_keeps_later_sound_in_place() -> None:
    """Speakers send nothing while nothing plays; what follows isn't early."""
    mixer = AudioMixer(1)
    mixer.add(0, 0, _sound(1000, 0.5))
    mixer.add(0, 2, _sound(700, 0.5))

    mixed = mixer.take_until(3)

    assert len(mixed) == 3 * SAMPLE_RATE * CHANNELS * 2
    assert _levels(mixed, 0.25, 1, 1.99, 2.01, 2.9) == [1000, 0, 0, 700, 0]


def test_late_sound_loses_only_what_was_already_written() -> None:
    """A packet arriving after its time was written out as silence is trimmed."""
    mixer = AudioMixer(1)
    assert not any(mixer.take_until(1))
    mixer.add(0, 0.5, _sound(900, 1))

    assert _levels(mixer.take_until(2), 0, 0.49, 0.6) == [900, 900, 0]


def test_small_timing_noise_leaves_no_gaps() -> None:
    """Timestamps a few milliseconds off don't cause clicks."""
    mixer = AudioMixer(1)
    for index in range(10):
        noise = 0.004 if index % 2 else -0.004
        mixer.add(0, max(0, index * 0.1 + noise), _sound(500, 0.1))

    assert set(array("h", mixer.take_until(1))) == {500}


def test_nothing_new_to_take() -> None:
    """Asking for the past, or for no devices, gives nothing or silence."""
    mixer = AudioMixer(0)

    assert mixer.take_until(-0.3) == b""
    assert len(mixer.take_until(0.5)) == SAMPLE_RATE * 2
    assert mixer.take_until(0.5) == b""
