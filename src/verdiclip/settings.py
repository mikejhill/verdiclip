"""Typed user settings and their JSON persistence."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import Final

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
)
from verdiclip.document.annotations import JsonObject, JsonValue
from verdiclip.document.style import RED, Color
from verdiclip.exceptions import HotkeyError, SettingsError
from verdiclip.platform.hotkeys import Hotkey

logger = logging.getLogger(__name__)

# 2: the default filename pattern gained {title}
# 3: the default filename pattern lost its spaces
SETTINGS_VERSION: Final = 4

MAX_DELAY_SECONDS: Final = 60

DEFAULT_FILENAME_PATTERN: Final = "{date}_{time}_{title}"
# Earlier defaults; files from before each change that still hold it get the current one
_LEGACY_FILENAME_PATTERNS: Final = {
    1: "Screenshot {date} {time}",
    2: "{date} {time} {title}",
}
# Save folder default before settings version 4; files still holding it move on
_LEGACY_OUTPUT_FOLDER: Final = ("Pictures", "VerdiClip")
_LEGACY_OUTPUT_FOLDER_UNTIL: Final = 3


def default_output_directory() -> Path:
    """Return the default save folder, ``~/Pictures/Screenshots``."""
    return Path.home() / "Pictures" / "Screenshots"


def default_recording_directory() -> Path:
    """Return the default folder for recordings, ``~/Videos/Screen recordings``."""
    return Path.home() / "Videos" / "Screen recordings"


class Theme(StrEnum):
    """Window color scheme."""

    SYSTEM = "system"
    LIGHT = "light"
    DARK = "dark"


class TouchControls(StrEnum):
    """When editor windows open with controls sized for a finger."""

    AUTOMATIC = "automatic"  # When a touch capture opens the window
    ALWAYS = "always"
    NEVER = "never"


class ImageFormat(StrEnum):
    """Image file formats VerdiClip can write."""

    PNG = "png"
    JPG = "jpg"
    BMP = "bmp"
    GIF = "gif"
    TIFF = "tiff"
    WEBP = "webp"


class VideoFormat(StrEnum):
    """Video file formats VerdiClip can record."""

    MP4 = "mp4"
    WEBM = "webm"
    MKV = "mkv"


class CaptureDestination(StrEnum):
    """Where a newly captured image opens."""

    TABS = "tabs"
    WINDOWS = "windows"


@dataclass(frozen=True, slots=True)
class CaptureSettings:
    """Capture behavior; the three after-capture actions combine freely."""

    open_editor: bool = True
    copy_to_clipboard: bool = False
    save_to_file: bool = False
    show_magnifier: bool = True
    destination: CaptureDestination = CaptureDestination.TABS
    # The "Screenshot captured" tray notification after a save or copy;
    # failures and warnings are always shown
    notify_on_delivery: bool = True
    # How long the delayed-capture hotkey waits
    delay_seconds: int = 5

    def __post_init__(self) -> None:
        """Validate the delay range."""
        if not 1 <= self.delay_seconds <= MAX_DELAY_SECONDS:
            msg = f"Delay must be 1-{MAX_DELAY_SECONDS} s, got {self.delay_seconds}"
            raise ValueError(msg)

    @property
    def has_action(self) -> bool:
        """True if at least one after-capture action is on."""
        return self.open_editor or self.copy_to_clipboard or self.save_to_file


@dataclass(frozen=True, slots=True)
class HotkeySettings:
    """Global hotkey bindings as canonical strings; empty disables a binding."""

    region: str = "print_screen"
    window: str = "alt+print_screen"
    fullscreen: str = "ctrl+print_screen"
    repeat: str = "shift+print_screen"
    scrolling: str = "ctrl+alt+print_screen"
    recording: str = "ctrl+alt+shift+print_screen"
    delayed: str = "ctrl+shift+print_screen"


@dataclass(frozen=True, slots=True)
class OutputSettings:
    """Where and how images are saved."""

    directory: Path = field(default_factory=default_output_directory)
    filename_pattern: str = DEFAULT_FILENAME_PATTERN
    image_format: ImageFormat = ImageFormat.PNG
    jpeg_quality: int = 90
    # Saved files get the capture time, VerdiClip version and display scaling;
    # off writes no metadata at all. The clipboard never gets any.
    embed_metadata: bool = True
    # Opt-in fields that can reveal private information
    metadata_window_title: bool = False
    metadata_computer_name: bool = False
    metadata_author: str = ""
    metadata_copyright: str = ""

    def __post_init__(self) -> None:
        """Validate the JPEG quality range."""
        if not 1 <= self.jpeg_quality <= 100:  # noqa: PLR2004 — quality range
            msg = f"JPEG quality must be 1-100, got {self.jpeg_quality}"
            raise ValueError(msg)


FRAME_RATES: Final = (15, 30, 60)


@dataclass(frozen=True, slots=True)
class RecordingSettings:
    """What screen recordings hold, and where they are saved."""

    directory: Path = field(default_factory=default_recording_directory)
    video_format: VideoFormat = VideoFormat.MP4
    frames_per_second: int = 30
    system_audio: bool = True
    microphone: bool = False
    show_pointer: bool = True
    open_editor: bool = True  # Show the finished recording, ready to cut

    def __post_init__(self) -> None:
        """Reject frame rates Settings doesn't offer."""
        if self.frames_per_second not in FRAME_RATES:
            msg = f"Frame rate must be one of {FRAME_RATES}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class EditorSettings:
    """Starting style for new annotations."""

    stroke_color: Color = RED
    stroke_width: float = 3.0
    font_family: str = "Segoe UI"
    font_size: int = 18
    confirm_unsaved_close: bool = True
    # Off: closing the last tab closes its window too
    keep_window_open_when_empty: bool = False
    # Off: opening a file that is already open shows its tab
    allow_duplicate_files: bool = False
    touch_controls: TouchControls = TouchControls.AUTOMATIC

    @property
    def style_defaults(self) -> tuple[Color, float, str, int]:
        """Return the fields that define new annotations' default style."""
        return (self.stroke_color, self.stroke_width, self.font_family, self.font_size)

    def __post_init__(self) -> None:
        """Reject sizes that cannot construct a valid annotation style."""
        if self.stroke_width <= 0 or self.font_size <= 0:
            msg = "Editor stroke width and font size must be positive"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class AppearanceSettings:
    """How the app looks."""

    theme: Theme = Theme.SYSTEM


@dataclass(frozen=True, slots=True)
class StartupSettings:
    """Process startup behavior."""

    run_at_login: bool = False


@dataclass(frozen=True, slots=True)
class IntegrationSettings:
    """How VerdiClip hooks into Windows and into local tools that drive it."""

    open_with: bool = False
    start_menu: bool = True
    automation: bool = True


@dataclass(frozen=True, slots=True)
class UpdateSettings:
    """Whether VerdiClip looks for, and installs, newer releases by itself."""

    check: bool = True
    install: bool = True


@dataclass(frozen=True, slots=True)
class Settings:
    """All user settings."""

    capture: CaptureSettings = field(default_factory=CaptureSettings)
    hotkeys: HotkeySettings = field(default_factory=HotkeySettings)
    universal_capture: ClickGestures = field(default_factory=ClickGestures)
    output: OutputSettings = field(default_factory=OutputSettings)
    recording: RecordingSettings = field(default_factory=RecordingSettings)
    editor: EditorSettings = field(default_factory=EditorSettings)
    appearance: AppearanceSettings = field(default_factory=AppearanceSettings)
    startup: StartupSettings = field(default_factory=StartupSettings)
    integration: IntegrationSettings = field(default_factory=IntegrationSettings)
    updates: UpdateSettings = field(default_factory=UpdateSettings)


class SettingsStore:
    """Load and save ``Settings`` as JSON, tolerating missing or bad fields."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @classmethod
    def default_path(cls) -> Path:
        """Return ``%APPDATA%/VerdiClip/settings.json`` (home fallback)."""
        base = os.environ.get("APPDATA")
        root = Path(base) if base is not None and base else Path.home() / ".config"
        return root / "VerdiClip" / "settings.json"

    @property
    def path(self) -> Path:
        """Return the settings file path."""
        return self._path

    def load(self) -> Settings:
        """Return stored settings; defaults for anything missing or invalid."""
        if not self._path.exists():
            return Settings()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            logger.warning("Ignoring unreadable settings file %s: %s", self._path, err)
            return Settings()
        if not isinstance(raw, dict):
            logger.warning("Ignoring settings file %s: not an object", self._path)
            return Settings()
        return SettingsCodec.decode(raw)

    def save(self, settings: Settings) -> None:
        """Write ``settings`` atomically.

        Raises:
            SettingsError: If the file cannot be written.
        """
        payload = json.dumps(SettingsCodec.encode(settings), indent=2)
        temp = self._path.with_suffix(".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(payload, encoding="utf-8")
            temp.replace(self._path)
        except OSError as err:
            msg = f"Could not save settings to {self._path}: {err}"
            raise SettingsError(msg) from err


type SettingsSection = (
    CaptureSettings
    | HotkeySettings
    | ClickGestures
    | OutputSettings
    | RecordingSettings
    | EditorSettings
    | AppearanceSettings
    | StartupSettings
    | IntegrationSettings
    | UpdateSettings
)

# Pre-0.2.1 files stored one choice; map it onto the independent switches
_LEGACY_AFTER_CAPTURE: dict[str, dict[str, JsonValue]] = {
    "editor": {"open_editor": True, "copy_to_clipboard": False, "save_to_file": False},
    "clipboard": {
        "open_editor": False,
        "copy_to_clipboard": True,
        "save_to_file": False,
    },
    "file": {"open_editor": False, "copy_to_clipboard": False, "save_to_file": True},
}


def _binds(text: JsonValue, keys: str) -> bool:
    """Return whether stored hotkey ``text`` is ``keys``, however it is written."""
    try:
        return isinstance(text, str) and Hotkey.parse(text) == Hotkey.parse(keys)
    except HotkeyError:
        return False


class SettingsCodec:
    """Convert ``Settings`` to and from JSON-compatible dictionaries."""

    @classmethod
    def encode(cls, settings: Settings) -> JsonObject:
        """Return a JSON-compatible dictionary."""
        result: JsonObject = {"version": SETTINGS_VERSION}
        for section_field in fields(settings):
            section = getattr(settings, section_field.name)
            result[section_field.name] = {
                f.name: cls._encode_value(getattr(section, f.name))
                for f in fields(section)
            }
        return result

    @classmethod
    def decode(cls, raw: dict[str, JsonValue]) -> Settings:
        """Return settings parsed from ``raw``, keeping defaults for bad values."""
        cls._migrate(raw)
        settings = Settings()
        for section_field in fields(settings):
            section_raw = raw.get(section_field.name)
            if not isinstance(section_raw, dict):
                continue
            section = getattr(settings, section_field.name)
            parsed = cls._decode_section(section, section_raw, section_field.name)
            settings = replace(settings, **{section_field.name: parsed})
        return settings

    @staticmethod
    def _migrate(raw: dict[str, JsonValue]) -> None:
        """Upgrade older settings layouts in place."""
        version = raw.get("version", 1)
        output = raw.get("output")
        if isinstance(version, int) and isinstance(output, dict):
            stale = {
                pattern
                for since, pattern in _LEGACY_FILENAME_PATTERNS.items()
                if version <= since
            }
            pattern = output.get("filename_pattern")
            if isinstance(pattern, str) and pattern in stale:
                output["filename_pattern"] = DEFAULT_FILENAME_PATTERN
            folder = output.get("directory")
            legacy_folder = Path.home().joinpath(*_LEGACY_OUTPUT_FOLDER)
            if (
                version <= _LEGACY_OUTPUT_FOLDER_UNTIL
                and isinstance(folder, str)
                and Path(folder) == legacy_folder
            ):
                output["directory"] = str(default_output_directory())
        hotkeys = raw.get("hotkeys")
        if isinstance(hotkeys, dict):
            added = {
                "delayed": HotkeySettings().delayed,
                "recording": HotkeySettings().recording,
            }
            for name, keys in added.items():
                if name not in hotkeys and any(
                    _binds(text, keys) for text in hotkeys.values()
                ):
                    hotkeys[name] = ""  # The user's own binding keeps the keys
        capture = raw.get("capture")
        if not isinstance(capture, dict):
            return
        legacy = capture.pop("after_capture", None)
        if isinstance(legacy, str) and legacy in _LEGACY_AFTER_CAPTURE:
            for key, value in _LEGACY_AFTER_CAPTURE[legacy].items():
                capture.setdefault(key, value)

    @classmethod
    def _decode_section(
        cls, section: SettingsSection, raw: dict[str, JsonValue], name: str
    ) -> SettingsSection:
        """Apply each valid value in ``raw`` onto ``section``."""
        for f in fields(section):
            if f.name not in raw:
                continue
            current = getattr(section, f.name)
            try:
                value = cls._decode_value(current, raw[f.name])
                section = replace(section, **{f.name: value})
            except (TypeError, ValueError) as err:
                logger.warning("Ignoring invalid setting %s.%s: %s", name, f.name, err)
        return section

    @staticmethod
    def _encode_value(value: object) -> JsonValue:
        """Encode one setting value."""
        if isinstance(value, Color):
            return value.hex
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, StrEnum):
            return value.value
        if isinstance(value, ClickAction):
            return {"target": value.target.value, "output": value.output.value}
        if isinstance(value, (bool, int, float, str)):
            return value
        msg = f"Cannot encode setting of type {type(value).__name__}"
        raise TypeError(msg)

    @classmethod
    def _decode_value(cls, current: object, raw: JsonValue) -> object:
        """Decode ``raw`` into the type of ``current``.

        Raises:
            TypeError: If ``raw`` has the wrong JSON type.
            ValueError: If ``raw`` has the right type but an invalid value.
        """
        if isinstance(current, bool):
            if isinstance(raw, bool):
                return raw
        elif isinstance(current, int):
            if isinstance(raw, int) and not isinstance(raw, bool):
                return raw
        elif isinstance(current, float):
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return float(raw)
        elif isinstance(current, ClickAction):
            if isinstance(raw, dict):
                return cls._decode_action(current, raw)
        elif isinstance(raw, str):
            return cls._decode_text(current, raw)
        msg = f"expected {type(current).__name__}, got {raw!r}"
        raise TypeError(msg)

    @staticmethod
    def _decode_action(current: ClickAction, raw: dict[str, JsonValue]) -> ClickAction:
        """Decode ``{"target": ..., "output": ...}``; a missing key keeps its value.

        Raises:
            ValueError: If a value is not a known target or output.
        """
        target, output = raw.get("target"), raw.get("output")
        return ClickAction(
            ClickTarget(target) if isinstance(target, str) else current.target,
            ClickOutput(output) if isinstance(output, str) else current.output,
        )

    @staticmethod
    def _decode_text(current: object, raw: str) -> object:
        """Decode a string setting into the type of ``current``."""
        if isinstance(current, Color):
            return Color.from_hex(raw)
        if isinstance(current, Path):
            return Path(raw)
        if isinstance(current, StrEnum):
            return type(current)(raw)
        if isinstance(current, str):
            return raw
        msg = f"expected {type(current).__name__}, got {raw!r}"
        raise TypeError(msg)
