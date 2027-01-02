"""The real screen and sound devices."""

from __future__ import annotations

from verdiclip.geometry import Rect
from verdiclip.platform.screen_grabber import GdiScreenGrabber
from verdiclip.platform.sound import ComThread, SoundListener, WasapiSpeaker
from verdiclip.recording.models import ScreenGrabber, SoundSource, SoundStream


class DesktopDevices:
    """Opens the desktop, the speakers, and the microphone."""

    def on_this_thread(self) -> ComThread:
        """Initialize COM, which sound devices need."""
        return ComThread()

    def open_screen(
        self, area: Rect, row_pixels: int, *, show_pointer: bool
    ) -> ScreenGrabber:
        """Return a grabber of ``area``.

        Raises:
            PlatformError: If Windows has no memory for it.
        """
        return GdiScreenGrabber(area, row_pixels, show_pointer=show_pointer)

    def open_sound(self, source: SoundSource) -> SoundStream:
        """Start listening to ``source``.

        Raises:
            PlatformError: If there is no such device, or Windows denies it.
        """
        return SoundListener(speakers=source is SoundSource.SYSTEM)

    def open_speaker(self) -> WasapiSpeaker:
        """Return the default speakers, to play a video's sound.

        Raises:
            PlatformError: If there are none.
        """
        return WasapiSpeaker()
