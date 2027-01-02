"""Test tolerant settings persistence and strict field decoding."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
)
from verdiclip.document.annotations import JsonValue
from verdiclip.document.style import Color
from verdiclip.exceptions import SettingsError
from verdiclip.settings import (
    DEFAULT_FILENAME_PATTERN,
    AppearanceSettings,
    CaptureSettings,
    EditorSettings,
    HotkeySettings,
    ImageFormat,
    OutputSettings,
    RecordingSettings,
    Settings,
    SettingsCodec,
    SettingsStore,
    StartupSettings,
    Theme,
    UpdateSettings,
    VideoFormat,
)


class TestSettingsStore:
    """Settings files, defaults, warnings, and atomic write errors."""

    def test_missing(self, tmp_path: Path) -> None:
        """A missing settings file returns defaults without creating files."""
        store = SettingsStore(tmp_path / "settings.json")

        loaded = store.load()

        assert loaded == Settings()
        assert store.path == tmp_path / "settings.json"
        assert not store.path.exists()

    @pytest.mark.parametrize(
        "payload", ["{", "[]", "null", "42"], ids=["bad-json", "list", "null", "number"]
    )
    def test_bad_file(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, payload: str
    ) -> None:
        """Bad JSON and non-object roots fall back with a warning."""
        path = tmp_path / "settings.json"
        path.write_text(payload, encoding="utf-8")

        loaded = SettingsStore(path).load()

        assert loaded == Settings()
        assert "Ignoring" in caplog.text

    @pytest.mark.parametrize(
        ("section", "field", "value"),
        [
            ("capture", "open_editor", "yes"),
            ("appearance", "theme", "purple"),
            ("capture", "show_magnifier", 1),
            ("capture", "notify_on_delivery", "no"),
            ("capture", "delay_seconds", 0),
            ("capture", "delay_seconds", 61),
            ("startup", "run_at_login", 1),
            ("hotkeys", "region", 1),
            ("output", "directory", 1),
            ("output", "image_format", "unknown"),
            ("output", "jpeg_quality", True),
            ("output", "jpeg_quality", 0),
            ("output", "jpeg_quality", 101),
            ("recording", "video_format", "avi"),
            ("recording", "frames_per_second", 31),
            ("editor", "stroke_color", "bad"),
            ("editor", "stroke_width", True),
            ("editor", "font_size", True),
            ("editor", "font_family", False),
            ("editor", "stroke_width", 0),
            ("editor", "font_size", -1),
        ],
        ids=[
            "action",
            "theme",
            "bool-capture",
            "bool-notify",
            "delay-too-short",
            "delay-too-long",
            "bool-startup",
            "hotkey",
            "directory",
            "format",
            "bool-quality",
            "low-quality",
            "high-quality",
            "video-format",
            "frame-rate",
            "color",
            "bool-width",
            "bool-font",
            "family",
            "zero-width",
            "negative-font",
        ],
    )
    def test_invalid_field(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        section: str,
        field: str,
        value: JsonValue,
    ) -> None:
        """Each invalid field retains its default and logs its exact name."""
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({section: {field: value}}), encoding="utf-8")

        loaded = SettingsStore(path).load()

        assert loaded == Settings()
        assert f"{section}.{field}" in caplog.text

    def test_round_trip(self, tmp_path: Path) -> None:
        """All supported types survive an atomic save and reload."""
        settings = Settings(
            capture=CaptureSettings(
                open_editor=False,
                save_to_file=True,
                show_magnifier=False,
                notify_on_delivery=False,
            ),
            appearance=AppearanceSettings(theme=Theme.DARK),
            hotkeys=HotkeySettings(region="", window="ctrl+w"),
            output=OutputSettings(
                directory=tmp_path / "images",
                filename_pattern="{title} {counter}",
                image_format=ImageFormat.JPG,
                jpeg_quality=75,
                embed_metadata=False,
                metadata_window_title=True,
                metadata_computer_name=True,
                metadata_author="Ada",
                metadata_copyright="© Ada",
            ),
            recording=RecordingSettings(
                directory=tmp_path / "videos",
                video_format=VideoFormat.WEBM,
                frames_per_second=60,
                system_audio=False,
                microphone=True,
                show_pointer=False,
            ),
            editor=EditorSettings(
                stroke_color=Color(1, 2, 3, 4),
                stroke_width=5.5,
                font_family="Arial",
                font_size=24,
            ),
            startup=StartupSettings(run_at_login=True),
            updates=UpdateSettings(check=False, install=False),
        )
        store = SettingsStore(tmp_path / "nested" / "settings.json")

        store.save(settings)

        assert store.load() == settings
        assert not store.path.with_suffix(".tmp").exists()

    def test_save_failure(self, tmp_path: Path) -> None:
        """A blocked parent folder becomes SettingsError."""
        blocker = tmp_path / "file"
        blocker.write_text("blocked", encoding="utf-8")
        store = SettingsStore(blocker / "settings.json")

        with pytest.raises(SettingsError, match="Could not save settings"):
            store.save(Settings())

    def test_unreadable_file(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An unreadable settings path returns defaults with a warning."""
        store = SettingsStore(tmp_path)

        loaded = store.load()

        assert loaded == Settings()
        assert "unreadable" in caplog.text

    @pytest.mark.parametrize(
        "appdata", [None, "", "custom"], ids=["missing", "empty", "configured"]
    )
    def test_default_path(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, appdata: str | None
    ) -> None:
        """APPDATA controls the default path with a home fallback."""
        if appdata is None:
            monkeypatch.delenv("APPDATA", raising=False)
        else:
            monkeypatch.setenv("APPDATA", str(tmp_path) if appdata else "")

        path = SettingsStore.default_path()

        root = (
            tmp_path
            if appdata is not None and appdata != ""
            else Path.home() / ".config"
        )
        assert path == root / "VerdiClip" / "settings.json"


class TestSettingsCodec:
    """Defaults and partial section decoding."""

    def test_partial_sections(self) -> None:
        """Unknown sections are ignored and valid neighboring fields are kept."""
        raw: dict[str, JsonValue] = {
            "editor": {"stroke_width": 7, "font_size": "bad"},
            "capture": [],
            "unknown": {"value": 1},
        }

        loaded = SettingsCodec.decode(raw)

        assert loaded == replace(
            Settings(), editor=replace(EditorSettings(), stroke_width=7.0)
        )


class TestOutputSettings:
    """JPEG quality constructor bounds."""

    @pytest.mark.parametrize(
        "quality", [0, -1, 101], ids=["zero", "negative", "above-max"]
    )
    def test_invalid_quality(self, quality: int) -> None:
        """JPEG quality outside 1 to 100 is rejected."""
        with pytest.raises(ValueError, match="JPEG quality must be 1-100"):
            OutputSettings(jpeg_quality=quality)

    def test_metadata_defaults_are_the_private_set(self) -> None:
        """New installs and older settings files embed nothing identifying."""
        loaded = SettingsCodec.decode({"output": {"jpeg_quality": 80}})

        assert (
            loaded.output.embed_metadata,
            loaded.output.metadata_window_title,
            loaded.output.metadata_computer_name,
            loaded.output.metadata_author,
            loaded.output.metadata_copyright,
        ) == (True, False, False, "", "")


class TestLegacyMigration:
    """Older settings files keep working."""

    @pytest.mark.parametrize(
        ("legacy", "expected"),
        [
            ("editor", (True, False, False)),
            ("clipboard", (False, True, False)),
            ("file", (False, False, True)),
        ],
    )
    def test_single_after_capture_choice_becomes_switches(
        self, tmp_path: Path, legacy: str, expected: tuple[bool, bool, bool]
    ) -> None:
        """A 0.2.0 "after_capture" value maps onto the independent switches."""
        path = tmp_path / "settings.json"
        path.write_text(
            json.dumps({"capture": {"after_capture": legacy}}), encoding="utf-8"
        )

        capture = SettingsStore(path).load().capture

        assert (
            capture.open_editor,
            capture.copy_to_clipboard,
            capture.save_to_file,
        ) == expected

    @pytest.mark.parametrize(
        ("version", "stored", "expected"),
        [
            (1, "Screenshot {date} {time}", "{date}_{time}_{title}"),
            (None, "Screenshot {date} {time}", "{date}_{time}_{title}"),
            (2, "Screenshot {date} {time}", "Screenshot {date} {time}"),
            (1, "{date} {time} {title}", "{date}_{time}_{title}"),
            (2, "{date} {time} {title}", "{date}_{time}_{title}"),
            (3, "{date} {time} {title}", "{date} {time} {title}"),
            (1, "Shot {counter}", "Shot {counter}"),
        ],
        ids=[
            "v1-default",
            "unversioned-v1-default",
            "v1-default-chosen-in-v2",
            "v2-default-in-v1",
            "v2-default",
            "v2-default-chosen-in-v3",
            "custom",
        ],
    )
    def test_old_default_filename_pattern_becomes_current(
        self, tmp_path: Path, version: int | None, stored: str, expected: str
    ) -> None:
        """An older file's default pattern becomes the current one; custom stays."""
        path = tmp_path / "settings.json"
        raw: dict[str, object] = {"output": {"filename_pattern": stored}}
        if version is not None:
            raw["version"] = version
        path.write_text(json.dumps(raw), encoding="utf-8")

        assert SettingsStore(path).load().output.filename_pattern == expected

    def test_default_save_folder_is_pictures_screenshots(self) -> None:
        """New installs save to ``~/Pictures/Screenshots``."""
        assert Settings().output.directory == Path.home() / "Pictures" / "Screenshots"

    @pytest.mark.parametrize(
        ("version", "stored", "expected"),
        [
            (3, ("Pictures", "VerdiClip"), ("Pictures", "Screenshots")),
            (None, ("Pictures", "VerdiClip"), ("Pictures", "Screenshots")),
            (4, ("Pictures", "VerdiClip"), ("Pictures", "VerdiClip")),
            (3, ("Pictures", "Mine"), ("Pictures", "Mine")),
            (3, ("Pictures", "VerdiClip", "Sub"), ("Pictures", "VerdiClip", "Sub")),
        ],
        ids=["v3-old-default", "unversioned", "chosen-in-v4", "custom", "subfolder"],
    )
    def test_old_default_save_folder_becomes_current(
        self,
        tmp_path: Path,
        version: int | None,
        stored: tuple[str, ...],
        expected: tuple[str, ...],
    ) -> None:
        """An older file's default folder becomes the new one; others stay put."""
        path = tmp_path / "settings.json"
        raw: dict[str, object] = {
            "output": {"directory": str(Path.home().joinpath(*stored))}
        }
        if version is not None:
            raw["version"] = version
        path.write_text(json.dumps(raw), encoding="utf-8")

        loaded = SettingsStore(path).load().output.directory

        assert loaded == Path.home().joinpath(*expected)

    def test_old_folder_chosen_after_upgrade_is_kept(self, tmp_path: Path) -> None:
        """Choosing the old default folder again survives a save and reload."""
        store = SettingsStore(tmp_path / "settings.json")
        settings = Settings()
        legacy = Path.home() / "Pictures" / "VerdiClip"
        store.save(replace(settings, output=replace(settings.output, directory=legacy)))

        assert store.load().output.directory == legacy

    @pytest.mark.parametrize("stored", [["a"], {"a": 1}], ids=["array", "object"])
    def test_non_string_filename_pattern_falls_back_to_default(
        self, tmp_path: Path, stored: object
    ) -> None:
        """A malformed pattern value keeps the default instead of failing to load."""
        path = tmp_path / "settings.json"
        path.write_text(
            json.dumps({"version": 2, "output": {"filename_pattern": stored}}),
            encoding="utf-8",
        )

        assert SettingsStore(path).load().output.filename_pattern == (
            DEFAULT_FILENAME_PATTERN
        )

    def test_old_pattern_chosen_after_upgrade_is_kept(self, tmp_path: Path) -> None:
        """Choosing the old default pattern again survives a save and reload."""
        store = SettingsStore(tmp_path / "settings.json")
        settings = Settings()
        chosen = replace(
            settings,
            output=replace(
                settings.output, filename_pattern="Screenshot {date} {time}"
            ),
        )

        store.save(chosen)

        assert store.load().output.filename_pattern == "Screenshot {date} {time}"


class TestUniversalCaptureSettings:
    """Per-modifier actions persist as small objects and tolerate bad values."""

    def test_round_trip(self, tmp_path: Path) -> None:
        """A changed action survives save and load; the rest stay default."""
        store = SettingsStore(tmp_path / "settings.json")
        gestures = ClickGestures(
            alt=ClickAction(ClickTarget.SCROLL_HERE, ClickOutput.EDITOR)
        )
        store.save(Settings(universal_capture=gestures))
        raw = json.loads(store.path.read_text(encoding="utf-8"))
        assert raw["universal_capture"]["alt"] == {
            "target": "scroll_here",
            "output": "editor",
        }
        assert store.load().universal_capture == gestures

    def test_partial_and_invalid_values(self, caplog: pytest.LogCaptureFixture) -> None:
        """A missing key keeps the default; an unknown value is ignored."""
        decoded = SettingsCodec.decode(
            {
                "universal_capture": {
                    "shift": {"target": "scroll_all"},
                    "alt": {"target": "nowhere", "output": "save"},
                    "ctrl": "scroll_here",
                }
            }
        )
        defaults = ClickGestures()
        assert decoded.universal_capture.shift == ClickAction(
            ClickTarget.SCROLL_ALL, defaults.shift.output
        )
        assert decoded.universal_capture.alt == defaults.alt
        assert decoded.universal_capture.ctrl == defaults.ctrl
        assert "universal_capture.alt" in caplog.text
        assert "universal_capture.ctrl" in caplog.text


@pytest.mark.parametrize(
    ("stored", "delayed"),
    [
        ({"region": "ctrl+shift+print_screen"}, ""),
        ({"region": "Shift + Ctrl + PrtSc"}, ""),
        ({"region": "no such key"}, "ctrl+shift+print_screen"),
        ({"region": "f9"}, "ctrl+shift+print_screen"),
        (
            {"region": "ctrl+shift+print_screen", "delayed": "f9"},
            "f9",
        ),
    ],
    ids=["keys-in-use", "other-spelling", "invalid", "keys-free", "already-set"],
)
def test_new_delayed_hotkey_never_takes_an_existing_binding(
    stored: dict[str, JsonValue], delayed: str
) -> None:
    """UX-CAP-23: files from before the delayed hotkey keep their own keys."""
    settings = SettingsCodec.decode({"hotkeys": stored})

    assert settings.hotkeys.delayed == delayed
    assert settings.hotkeys.region == stored["region"]


def test_new_recording_hotkey_never_takes_an_existing_binding() -> None:
    """UX-REC-01: files from before recording keep their own keys."""
    keys = HotkeySettings().recording

    settings = SettingsCodec.decode({"hotkeys": {"repeat": keys}})

    assert settings.hotkeys.recording == ""
    assert settings.hotkeys.repeat == keys
