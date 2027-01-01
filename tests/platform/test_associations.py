"""Verify the Open with registration against a fake registry."""

from __future__ import annotations

import sys
from operator import methodcaller
from pathlib import Path

import pytest
from tests.platform.test_launcher import CONSOLE, GUI, write_pe

from verdiclip.exceptions import PlatformError
from verdiclip.platform import associations
from verdiclip.platform.associations import (
    EXTENSIONS,
    PROG_ID,
    FileAssociations,
    RegistryValue,
    WinRegAssociations,
)
from verdiclip.platform.launcher import RELAY_CODE

COMMAND = '"C:\\VerdiClip\\pythonw.exe" -m verdiclip open "%1"'
ICON = "C:\\VerdiClip\\verdiclip.ico"


class FakeAssociationBackend:
    """In-memory keys of string values with an injectable failure."""

    def __init__(self) -> None:
        """Start empty."""
        self.keys: dict[str, dict[str, str]] = {}
        self.notified = 0
        self.error: OSError | None = None
        # ProgId each extension opens with, as the shell would report it
        self.defaults: dict[str, str] = {}

    def read_value(self, key: str, name: str) -> str | None:
        """Return a value or None."""
        self._fail()
        return self.keys.get(key, {}).get(name)

    def write_value(self, value: RegistryValue) -> None:
        """Store a value, creating its key."""
        self._fail()
        self.keys.setdefault(value.key, {})[value.name] = value.data

    def delete_value(self, key: str, name: str) -> None:
        """Remove a value idempotently."""
        self._fail()
        self.keys.get(key, {}).pop(name, None)

    def delete_tree(self, key: str) -> None:
        """Remove a key and its subkeys."""
        self._fail()
        for existing in list(self.keys):
            if existing == key or existing.startswith(f"{key}\\"):
                del self.keys[existing]

    def notify_changed(self) -> None:
        """Count change broadcasts."""
        self.notified += 1

    def default_prog_id(self, extension: str) -> str | None:
        """Return the extension's current ProgId, if any."""
        self._fail()
        return self.defaults.get(extension)

    def _fail(self) -> None:
        """Raise the injected failure, if any."""
        if self.error is not None:
            raise self.error


class TestFileAssociations:
    """Registration contents, round trip, and error conversion."""

    def test_register_offers_every_extension_under_one_prog_id(self) -> None:
        """Each image extension lists VerdiClip.Image, which opens with the command."""
        backend = FakeAssociationBackend()
        FileAssociations(backend).register(COMMAND, ICON)

        for extension in EXTENSIONS:
            progids = backend.keys[rf"Software\Classes\{extension}\OpenWithProgids"]
            assert PROG_ID in progids
            capabilities = r"Software\VerdiClip\Capabilities\FileAssociations"
            assert backend.keys[capabilities][extension] == PROG_ID
        prog_id = rf"Software\Classes\{PROG_ID}"
        assert backend.keys[rf"{prog_id}\shell\open\command"][""] == COMMAND
        assert backend.keys[rf"{prog_id}\shell\open"] == {
            "FriendlyAppName": "VerdiClip",
            "MultiSelectModel": "Player",
        }
        assert backend.keys[rf"{prog_id}\DefaultIcon"][""] == ICON
        assert backend.keys[prog_id]["AppUserModelID"] == "VerdiClip.VerdiClip"
        registered = backend.keys[r"Software\RegisteredApplications"]
        assert registered["VerdiClip"] == r"Software\VerdiClip\Capabilities"
        assert backend.notified == 1

    @pytest.mark.parametrize(
        ("previous", "written"),
        [
            (None, True),
            (("own", "python.exe"), True),
            (("gone", "pythonw.exe"), True),
            (("other", "pythonw.exe"), False),
            (("other", "python.exe"), True),
        ],
        ids=["missing", "same_folder", "gone", "other_install", "other_console"],
    )
    def test_refresh_keeps_only_another_working_install(
        self,
        tmp_path: Path,
        previous: tuple[str, str] | None,
        *,
        written: bool,
    ) -> None:
        """A dev copy doesn't take over Open with; missing or stale ones are redone.

        Another install's command that opens a console is stale too: left
        alone, Open with would keep opening a terminal.
        """
        for folder in ("own", "other"):
            write_pe(tmp_path / folder / "pythonw.exe", GUI)
            write_pe(tmp_path / folder / "python.exe", CONSOLE)

        def command(folder: str, program: str) -> str:
            return f'"{tmp_path / folder / program}" -m verdiclip open "%1"'

        registrations = FileAssociations(FakeAssociationBackend())
        old = None if previous is None else command(*previous)
        if old is not None:
            registrations.register(old, ICON)
        new = command("own", "pythonw.exe")

        assert registrations.refresh(new, ICON) is written

        assert registrations.registered_command() == (new if written else old)

    @pytest.mark.parametrize(
        ("installed_environment", "base_exists", "written"),
        [
            ("main", True, False),
            ("main", False, True),
            ("gone", True, True),
            ("worktree", True, True),
        ],
    )
    def test_refresh_tells_relay_commands_apart_by_environment(
        self,
        tmp_path: Path,
        installed_environment: str,
        *,
        base_exists: bool,
        written: bool,
    ) -> None:
        """Relays share the base pythonw.exe; the environment decides ownership.

        A relay whose base pythonw.exe is gone starts nothing, so it is redone.
        """
        base = tmp_path / "base" / "pythonw.exe"
        if base_exists:
            write_pe(base, GUI)
        for environment in ("main", "worktree"):
            write_pe(tmp_path / environment / "python.exe", CONSOLE)

        def relay(environment: str) -> str:
            interpreter = tmp_path / environment / "python.exe"
            return f'"{base}" -c "{RELAY_CODE}" "{interpreter}" -m verdiclip open "%1"'

        registrations = FileAssociations(FakeAssociationBackend())
        registrations.register(relay(installed_environment), ICON)

        assert registrations.refresh(relay("worktree"), ICON) is written

        expected = "worktree" if written else installed_environment
        assert registrations.registered_command() == relay(expected)

    def test_unregister_removes_only_verdiclip_entries(self) -> None:
        """Other apps' Open with entries and registrations survive."""
        backend = FakeAssociationBackend()
        backend.write_value(
            RegistryValue(r"Software\Classes\.png\OpenWithProgids", "GIMP.png", "")
        )
        backend.write_value(
            RegistryValue(r"Software\RegisteredApplications", "GIMP", "x")
        )
        registration = FileAssociations(backend)
        registration.register(COMMAND, ICON)
        assert registration.registered_command() == COMMAND

        registration.unregister()
        registration.unregister()

        assert registration.registered_command() is None
        assert backend.keys[r"Software\Classes\.png\OpenWithProgids"] == {
            "GIMP.png": ""
        }
        assert backend.keys[r"Software\RegisteredApplications"] == {"GIMP": "x"}
        assert not any(key.startswith(r"Software\VerdiClip") for key in backend.keys)

    @pytest.mark.parametrize(
        "action",
        [
            methodcaller("register", COMMAND, ICON),
            methodcaller("unregister"),
            methodcaller("registered_command"),
        ],
    )
    def test_registry_failures_become_platform_errors(
        self, action: methodcaller
    ) -> None:
        """OS errors are reported with context instead of escaping raw."""
        backend = FakeAssociationBackend()
        backend.error = PermissionError("denied")
        registration = FileAssociations(backend)

        with pytest.raises(PlatformError, match="Open with"):
            action(registration)

    def test_defaults_report_which_types_open_in_verdiclip(self) -> None:
        """Only extensions whose current ProgId is VerdiClip's count as done."""
        backend = FakeAssociationBackend()
        backend.defaults = {".png": PROG_ID, ".jpg": "AppXPhotos"}

        defaults = FileAssociations(backend).defaults()

        assert list(defaults) == list(EXTENSIONS)
        assert defaults[".png"] is True
        assert defaults[".jpg"] is False
        assert defaults[".gif"] is False

    def test_defaults_failure_becomes_platform_error(self) -> None:
        """A failed lookup is reported with context."""
        backend = FakeAssociationBackend()
        backend.error = PermissionError("denied")

        with pytest.raises(PlatformError, match="default image apps"):
            FileAssociations(backend).defaults()

    def test_default_backend_is_the_real_registry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without an injected backend the winreg one is constructed."""
        monkeypatch.setattr(associations, "WinRegAssociations", FakeAssociationBackend)

        assert FileAssociations().registered_command() is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows registry")
@pytest.mark.native_registry
class TestWinRegAssociations:
    """The winreg backend against a throwaway key."""

    KEY = r"Software\VerdiClipTest\Associations"

    def test_round_trip_and_tree_delete(self) -> None:
        """Values persist, nested keys delete, and absent items are tolerated."""
        backend = WinRegAssociations()
        backend.write_value(RegistryValue(self.KEY, "name", "value"))
        backend.write_value(RegistryValue(rf"{self.KEY}\child\leaf", "", "deep"))
        try:
            assert backend.read_value(self.KEY, "name") == "value"
            assert backend.read_value(rf"{self.KEY}\child\leaf", "") == "deep"
            backend.delete_value(self.KEY, "name")
            backend.delete_value(self.KEY, "name")
            assert backend.read_value(self.KEY, "name") is None
        finally:
            backend.delete_tree(r"Software\VerdiClipTest")
        backend.delete_tree(r"Software\VerdiClipTest")
        backend.delete_value(r"Software\VerdiClipTest", "gone")
        assert backend.read_value(rf"{self.KEY}\child\leaf", "") is None

    def test_notify_changed_does_not_raise(self) -> None:
        """The Explorer broadcast is fire-and-forget."""
        WinRegAssociations().notify_changed()

    def test_default_prog_id_asks_the_shell(self) -> None:
        """Known types report a ProgId; unknown ones report none."""
        backend = WinRegAssociations()

        assert backend.default_prog_id(".txt") not in {None, ""}
        assert backend.default_prog_id(".verdiclip-no-such-type") is None
