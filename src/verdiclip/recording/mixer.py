"""Line up sound from several devices and mix it into one track."""

from __future__ import annotations

import operator
import threading
from array import array
from typing import Final

from verdiclip.platform.sound import CHANNELS, FRAME_BYTES, SAMPLE_RATE

# Closer than this is timestamp jitter; further apart is silence or a lost packet
_TOLERANCE: Final = SAMPLE_RATE // 25
_LOUDEST: Final = 32_767
_QUIETEST: Final = -32_768


class AudioMixer:
    """Place each device's 16-bit stereo sound on the recording's timeline.

    Devices deliver sound in bursts, and system sound not at all while nothing
    plays. Each packet says when it was heard, so gaps become silence instead
    of pulling later sound forward.
    """

    def __init__(self, sources: int) -> None:
        self._lock = threading.Lock()
        self._waiting = [array("h") for _ in range(sources)]
        self._taken = 0  # Sample frames handed out

    def add(self, source: int, seconds: float, samples: bytes) -> None:
        """Queue ``samples`` that ``source`` heard at recorded time ``seconds``."""
        sound = array("h", samples)
        with self._lock:
            waiting = self._waiting[source]
            heard_at = round(seconds * SAMPLE_RATE)
            gap = heard_at - (self._taken + len(waiting) // CHANNELS)
            if gap > _TOLERANCE:
                waiting.frombytes(bytes(gap * FRAME_BYTES))
            elif gap < -_TOLERANCE:
                sound = sound[-gap * CHANNELS :]
            waiting.extend(sound)

    def take_until(self, seconds: float) -> bytes:
        """Return the mixed sound from the last call up to ``seconds``."""
        with self._lock:
            frames = round(seconds * SAMPLE_RATE) - self._taken
            if frames <= 0:
                return b""
            self._taken += frames
            wanted = frames * CHANNELS
            heard: list[array[int]] = []
            for index, waiting in enumerate(self._waiting):
                part = waiting[:wanted]
                self._waiting[index] = waiting[wanted:]
                if any(part):
                    part.frombytes(bytes((wanted - len(part)) * 2))
                    heard.append(part)
        if not heard:
            return bytes(frames * FRAME_BYTES)
        mixed = heard[0]
        for other in heard[1:]:
            mixed = array(
                "h",
                [
                    _LOUDEST if s > _LOUDEST else max(s, _QUIETEST)
                    for s in map(operator.add, mixed, other)
                ],
            )
        return mixed.tobytes()
