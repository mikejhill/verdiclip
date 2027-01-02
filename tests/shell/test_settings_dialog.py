"""Tests for the settings dialog's validation and round-tripping."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
)
from pytestqt.qtbot import QtBot

from verdiclip.capture.gestures import (
    ClickAction,
    ClickGestures,
    ClickOutput,
    ClickTarget,
)
from verdiclip.document.style import Color
from verdiclip.output.naming import FilenamePattern
from verdiclip.settings import (
    EditorSettings,
    ImageFormat,
    Settings,
    Theme,
    TouchControls,
    UpdateSettings,
)
from verdiclip.shell.settings_dialog import HOTKEY_FIELDS, SettingsDialog


@pytest.fixture
def dialog(qtbot: QtBot, tmp_path: Path) -> Iterator[SettingsDialog]:
    """A dialog over settings that save into ``tmp_path``."""
    base = Settings()
    settings = replace(
        base,
        output=replace(base.output, directory=tmp_path, image_format=ImageFormat.JPG),
        capture=replace(base.capture, open_editor=False, copy_to_clipboard=True),
        appearance=replace(base.appearance, theme=Theme.DARK),
    )
    created = SettingsDialog(settings)
    qtbot.addWidget(created)
    yield created
    # A recording left running would take every key from later tests
    created.reject()


class TestSettingsDialog:
    """Tests for SettingsDialog."""

    def test_metadata_defaults_and_round_trip(self, qtbot: QtBot) -> None:
        """The private set is on by default; opt-in fields round-trip."""
        base = Settings()
        created = SettingsDialog(base)
        qtbot.addWidget(created)
        boxes = {b.text(): b for b in created.findChildren(QCheckBox)}
        author, copyright_ = (
            next(e for e in created.findChildren(QLineEdit) if e.accessibleName() == n)
            for n in ("Author", "Copyright")
        )
        embed = boxes["Record the capture time, VerdiClip version and display scaling"]

        defaults = created.result_settings().output
        boxes["Window title"].setChecked(True)
        boxes["Computer name"].setChecked(True)
        author.setText("  Ada ")
        copyright_.setText("© Ada")
        chosen = created.result_settings().output
        embed.setChecked(False)
        off_enabled = created.metadata_extras.isEnabled()

        assert embed.isChecked() is False
        assert (defaults.embed_metadata, defaults.metadata_window_title) == (
            True,
            False,
        )
        assert (defaults.metadata_author, defaults.metadata_copyright) == ("", "")
        assert (
            chosen.metadata_window_title,
            chosen.metadata_computer_name,
            chosen.metadata_author,
            chosen.metadata_copyright,
        ) == (True, True, "Ada", "© Ada")
        assert not off_enabled
        assert "user name" in embed.toolTip()
        assert "clipboard" in embed.toolTip()
        created.reject()

    def test_stripped_settings_load_with_extras_disabled(self, qtbot: QtBot) -> None:
        """Opening with metadata off greys out the opt-in fields."""
        base = Settings()
        created = SettingsDialog(
            replace(base, output=replace(base.output, embed_metadata=False))
        )
        qtbot.addWidget(created)

        assert not created.metadata_extras.isEnabled()
        assert created.result_settings().output.embed_metadata is False
        created.reject()

    def test_unchanged_dialog_returns_same_settings(
        self, dialog: SettingsDialog, tmp_path: Path
    ) -> None:
        """Opening and accepting without edits changes nothing."""
        result = dialog.result_settings()

        assert result.output.directory == tmp_path
        assert result.output.image_format is ImageFormat.JPG
        assert (result.capture.open_editor, result.capture.copy_to_clipboard) == (
            False,
            True,
        )
        assert result.appearance.theme is Theme.DARK
        assert result.hotkeys == Settings().hotkeys
        assert result.editor.stroke_color == Settings().editor.stroke_color

    def test_hotkeys_are_shown_friendly_and_stored_canonical(
        self, dialog: SettingsDialog
    ) -> None:
        """Hotkeys display as "Ctrl+PrtSc" and save as "ctrl+print_screen"."""
        edit = dialog.hotkey_edit("fullscreen")
        shown = edit.text()

        edit.setText("Shift + Ctrl + F9")

        assert shown == "Ctrl+PrtSc"
        assert dialog.result_settings().hotkeys.fullscreen == "ctrl+shift+f9"

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param("ctrl+", id="no-key"),
            pytest.param("ctrl+banana", id="unknown-key"),
            pytest.param("alt+print_screen", id="duplicate-of-window"),
        ],
    )
    def test_invalid_hotkey_disables_ok(
        self, dialog: SettingsDialog, text: str
    ) -> None:
        """Invalid or duplicate hotkeys block OK until fixed."""
        dialog.hotkey_edit("region").setText(text)

        assert not dialog.ok_enabled()

    def test_recorded_hotkey_is_validated_and_stored(
        self, dialog: SettingsDialog, qtbot: QtBot
    ) -> None:
        """Recording fills the field, then it validates like typed text."""
        field = dialog.hotkey_field("region")
        with qtbot.waitSignal(dialog.hotkey_recording_changed) as started:
            field.start_recording()
        status_while_recording = dialog.hotkey_status("region")

        with qtbot.waitSignal(dialog.hotkey_recording_changed) as stopped:
            QTest.keyClick(field.edit, Qt.Key.Key_F8, Qt.KeyboardModifier.AltModifier)

        assert (started.args, stopped.args) == ([True], [False])
        assert status_while_recording == ""
        assert dialog.hotkey_status("region") == "Valid"
        assert dialog.result_settings().hotkeys.region == "alt+f8"

    def test_ok_is_off_while_recording(self, dialog: SettingsDialog) -> None:
        """An invalid value can't be accepted by recording, then cancelling."""
        dialog.hotkey_edit("region").setText("ctrl+banana")
        dialog.hotkey_field("region").start_recording()
        recording_ok = dialog.ok_enabled()

        QTest.keyClick(dialog.hotkey_edit("region"), Qt.Key.Key_Escape)

        assert not recording_ok
        assert dialog.hotkey_edit("region").text() == "ctrl+banana"
        assert not dialog.ok_enabled()

    def test_recorded_duplicate_is_flagged(self, dialog: SettingsDialog) -> None:
        """A recorded combination already in use blocks OK."""
        field = dialog.hotkey_field("region")
        field.start_recording()

        QTest.keyClick(field.edit, Qt.Key.Key_Print, Qt.KeyboardModifier.AltModifier)

        assert dialog.hotkey_status("window") == "Also used by Universal capture"
        assert not dialog.ok_enabled()

    def test_fields_record_through_the_given_capture(self, qtbot: QtBot) -> None:
        """The app's keyboard hook reaches every hotkey field."""
        started: list[object] = []

        class Capture:
            def start(self, callback: object) -> bool:
                started.append(callback)
                return True

            def stop(self) -> None:
                started.append(None)

            def held_modifiers(self) -> frozenset[int]:
                return frozenset[int]()

        hooked = SettingsDialog(Settings(), key_capture=Capture())
        qtbot.addWidget(hooked)

        hooked.hotkey_field("window").start_recording()
        hooked.reject()

        assert len(started) == 2
        assert callable(started[0])
        assert started[1] is None

    def test_switching_fields_keeps_the_hook(self, qtbot: QtBot) -> None:
        """Recording a second field leaves the shared hook with that field."""
        owners: list[object] = []

        class Capture:
            def start(self, callback: object) -> bool:
                owners.append(callback)
                return True

            def stop(self) -> None:
                owners.append(None)

            def held_modifiers(self) -> frozenset[int]:
                return frozenset[int]()

        hooked = SettingsDialog(Settings(), key_capture=Capture())
        qtbot.addWidget(hooked)
        hooked.hotkey_field("region").start_recording()

        hooked.hotkey_field("window").start_recording()

        assert owners[-1] is not None
        assert getattr(owners[-1], "__self__", None) is hooked.hotkey_field("window")
        hooked.reject()

    def test_one_field_records_at_a_time(self, dialog: SettingsDialog) -> None:
        """Starting another recording cancels the first."""
        dialog.hotkey_field("region").start_recording()

        dialog.hotkey_field("window").start_recording()

        assert not dialog.hotkey_field("region").recording
        assert dialog.hotkey_edit("region").text() == "PrtSc"
        assert dialog.hotkey_field("window").recording

    def test_closing_stops_recording(
        self, dialog: SettingsDialog, qtbot: QtBot
    ) -> None:
        """Cancel during a recording keeps the old value and resumes hotkeys."""
        dialog.hotkey_field("repeat").start_recording()

        with qtbot.waitSignal(dialog.hotkey_recording_changed) as stopped:
            dialog.reject()

        assert stopped.args == [False]
        assert not dialog.hotkey_field("repeat").recording
        assert dialog.hotkey_edit("repeat").text() == "Shift+PrtSc"

    def test_switching_tabs_stops_recording(self, dialog: SettingsDialog) -> None:
        """Leaving the Hotkeys tab cancels a recording there."""
        tabs = dialog.findChild(QTabWidget)
        assert tabs is not None
        tabs.setCurrentIndex(1)
        dialog.hotkey_field("region").start_recording()

        tabs.setCurrentIndex(0)

        assert not dialog.hotkey_field("region").recording

    def test_empty_hotkey_disables_binding(self, dialog: SettingsDialog) -> None:
        """An empty hotkey is allowed and turns that binding off."""
        dialog.hotkey_edit("repeat").setText("")

        assert dialog.ok_enabled()
        assert dialog.result_settings().hotkeys.repeat == ""

    def test_bad_filename_pattern_disables_ok(self, dialog: SettingsDialog) -> None:
        """Unknown tokens in the file name pattern block OK."""
        pattern = next(
            e
            for e in dialog.findChildren(QLineEdit)
            if e.text() == Settings().output.filename_pattern
        )

        pattern.setText("Shot {nope}")

        assert not dialog.ok_enabled()

    def test_stored_odd_hotkey_text_is_shown_verbatim(self, qtbot: QtBot) -> None:
        """A hand-edited, unparseable stored hotkey is shown as-is for fixing."""
        base = Settings()
        odd = SettingsDialog(
            replace(base, hotkeys=replace(base.hotkeys, repeat="hyper+q"))
        )
        qtbot.addWidget(odd)

        assert odd.hotkey_edit("repeat").text() == "hyper+q"
        assert not odd.ok_enabled()

    def test_editor_defaults_round_trip(self, qtbot: QtBot) -> None:
        """Editor defaults load into the controls and come back unchanged."""
        base = Settings()
        custom = replace(
            base,
            editor=replace(
                base.editor, stroke_color=Color(0, 128, 0), stroke_width=7, font_size=22
            ),
        )
        created = SettingsDialog(custom)
        qtbot.addWidget(created)

        result = created.result_settings().editor

        assert (result.stroke_color, result.stroke_width, result.font_size) == (
            Color(0, 128, 0),
            7,
            22,
        )

    def test_after_capture_actions_combine_but_not_all_off(
        self, dialog: SettingsDialog
    ) -> None:
        """UX-CAP-14: any combination is allowed except none at all."""
        boxes = {b.text(): b for b in dialog.findChildren(QCheckBox)}
        boxes["Open in the editor"].setChecked(True)
        boxes["Save to the output folder"].setChecked(True)
        combined = dialog.result_settings().capture

        for label in (
            "Open in the editor",
            "Copy to the clipboard",
            "Save to the output folder",
        ):
            boxes[label].setChecked(False)

        assert (
            combined.open_editor,
            combined.copy_to_clipboard,
            combined.save_to_file,
        ) == (
            True,
            True,
            True,
        )
        assert not dialog.ok_enabled()

    def test_theme_choice_is_returned(self, dialog: SettingsDialog) -> None:
        """UX-G-08: the theme picker offers system, light, and dark."""
        combo = next(
            c for c in dialog.findChildren(QComboBox) if c.accessibleName() == "Theme"
        )
        assert [combo.itemData(i) for i in range(combo.count())] == [
            t.value for t in (Theme.SYSTEM, Theme.LIGHT, Theme.DARK)
        ]
        combo.setCurrentIndex(combo.findData(Theme.LIGHT.value))

        assert dialog.result_settings().appearance.theme is Theme.LIGHT

    def test_save_notification_setting_round_trips(
        self, dialog: SettingsDialog
    ) -> None:
        """UX-CAP-22: the save notification is on by default and can be turned off."""
        box = next(
            b
            for b in dialog.findChildren(QCheckBox)
            if b.text() == "Show a notification after saving or copying"
        )
        default_on = box.isChecked()

        box.setChecked(False)

        assert default_on
        assert dialog.result_settings().capture.notify_on_delivery is False

    def test_close_prompt_setting_round_trips(self, dialog: SettingsDialog) -> None:
        """UX-G-06: the close prompt is on by default and can be turned off."""
        box = next(
            b
            for b in dialog.findChildren(QCheckBox)
            if b.text().startswith("Ask before")
        )
        default_on = box.isChecked()

        box.setChecked(False)

        assert default_on
        assert dialog.result_settings().editor.confirm_unsaved_close is False

    def test_keep_empty_window_is_off_by_default_and_can_be_turned_on(
        self, dialog: SettingsDialog
    ) -> None:
        """UX-TAB-07: Settings → Editor → Closing offers keeping empty windows."""
        box = next(
            b
            for b in dialog.findChildren(QCheckBox)
            if b.text().startswith("Keep the editor window open")
        )
        default_off = not box.isChecked()

        box.setChecked(True)

        assert default_off
        assert dialog.result_settings().editor.keep_window_open_when_empty is True

    def test_duplicate_files_are_off_by_default_and_can_be_allowed(
        self, dialog: SettingsDialog
    ) -> None:
        """UX-TAB-12: Settings → Editor → Opening offers opening a file twice."""
        box = next(
            b
            for b in dialog.findChildren(QCheckBox)
            if b.text().startswith("Allow the same file")
        )
        default_off = not box.isChecked()

        box.setChecked(True)

        assert default_off
        assert dialog.result_settings().editor.allow_duplicate_files is True

    def test_make_default_turns_on_open_with(
        self, dialog: SettingsDialog, qtbot: QtBot
    ) -> None:
        """UX-TRY-07: the button checks Open with and asks the app to act."""
        with qtbot.waitSignal(dialog.make_default_requested):
            dialog.make_default_button().click()

        assert dialog.result_settings().integration.open_with is True

    def test_start_menu_checkbox_round_trips(self, dialog: SettingsDialog) -> None:
        """UX-TRY-08: the Start menu checkbox is on by default and can be cleared."""
        box = next(
            b for b in dialog.findChildren(QCheckBox) if "Start menu" in b.text()
        )
        default_on = box.isChecked()

        box.setChecked(False)

        assert default_on
        assert dialog.result_settings().integration.start_menu is False

    def test_automation_checkbox_round_trips(self, dialog: SettingsDialog) -> None:
        """UX-TRY-13: AI tool access is on by default and can be turned off."""
        box = next(
            b for b in dialog.findChildren(QCheckBox) if "verdiclip ctl" in b.text()
        )
        default_on = box.isChecked()

        box.setChecked(False)

        assert default_on
        assert "Windows user" in box.toolTip()
        assert dialog.result_settings().integration.automation is False


class TestUpdateSettings:
    """Settings → General: checking for and installing updates."""

    @staticmethod
    def boxes(dialog: SettingsDialog) -> tuple[QCheckBox, QCheckBox]:
        """Return the check and install checkboxes."""
        found = {b.text(): b for b in dialog.findChildren(QCheckBox)}
        return (
            found["Check for updates automatically"],
            found["Install updates automatically when no image is open"],
        )

    def test_both_on_by_default(self, dialog: SettingsDialog) -> None:
        """New installs check for and install updates."""
        check, install = self.boxes(dialog)

        assert check.isChecked()
        assert install.isChecked()
        assert install.isEnabled()

    def test_install_needs_checking(self, dialog: SettingsDialog) -> None:
        """Installing is off the table while checking is off."""
        check, install = self.boxes(dialog)

        check.setChecked(False)

        assert not install.isEnabled()
        check.setChecked(True)
        assert install.isEnabled()

    def test_choices_round_trip(self, qtbot: QtBot) -> None:
        """Stored choices show, and edits come back in the result."""
        stored = replace(Settings(), updates=UpdateSettings(check=True, install=False))
        dialog = SettingsDialog(stored)
        qtbot.addWidget(dialog)
        check, install = self.boxes(dialog)
        assert not install.isChecked()

        check.setChecked(False)

        assert dialog.result_settings().updates == UpdateSettings(
            check=False, install=False
        )

    def test_install_starts_disabled_when_checking_is_off(self, qtbot: QtBot) -> None:
        """A stored "don't check" greys out installing from the start."""
        stored = replace(Settings(), updates=UpdateSettings(check=False))
        dialog = SettingsDialog(stored)
        qtbot.addWidget(dialog)

        assert not self.boxes(dialog)[1].isEnabled()


class TestUniversalCaptureModifiers:
    """The modifier table on the Capture tab."""

    def test_shows_and_returns_each_modifier_action(
        self, dialog: SettingsDialog
    ) -> None:
        """Changing a row changes only that modifier's action."""
        target, output = dialog.gesture_combos("alt")
        assert output.currentData() == ClickOutput.CLIPBOARD.value
        target.setCurrentIndex(target.findData(ClickTarget.SCROLL_HERE.value))
        output.setCurrentIndex(output.findData(ClickOutput.EDITOR.value))
        result = dialog.result_settings().universal_capture
        assert result.alt == ClickAction(ClickTarget.SCROLL_HERE, ClickOutput.EDITOR)
        assert result.ctrl == ClickGestures().ctrl

    def test_restore_defaults(self, qtbot: QtBot) -> None:
        """The button puts every row back to the defaults."""
        changed = ClickGestures(ctrl=ClickAction(output=ClickOutput.SAVE))
        created = SettingsDialog(Settings(universal_capture=changed))
        qtbot.addWidget(created)
        assert created.result_settings().universal_capture == changed
        buttons = [
            b
            for b in created.findChildren(QPushButton)
            if b.text() == "Restore defaults"
        ]
        assert len(buttons) == 1
        buttons[0].click()
        assert created.result_settings().universal_capture == ClickGestures()
        created.reject()


class TestLayoutAndHelp:
    """Tab order, grouping and the help Settings gives without a manual."""

    def test_tabs_follow_a_capture_from_start_to_editor(
        self, dialog: SettingsDialog
    ) -> None:
        """General first, then starting a capture, its files, and the editor."""
        tabs = dialog.findChild(QTabWidget)
        assert tabs is not None
        assert [tabs.tabText(i) for i in range(tabs.count())] == [
            "General",
            "Hotkeys",
            "Modifiers",
            "Capture",
            "Output",
            "Recording",
            "Editor",
        ]

    def test_general_and_editor_options_are_grouped(
        self, dialog: SettingsDialog
    ) -> None:
        """Related options sit under a titled group, in a fixed order."""
        tabs = dialog.findChild(QTabWidget)
        assert tabs is not None

        def groups(index: int) -> list[str]:
            page = tabs.widget(index)
            assert page is not None
            return [g.title() for g in page.findChildren(QGroupBox)]

        assert groups(0) == ["Appearance", "Windows", "Updates", "Command line"]
        assert groups(5) == ["Sound", "Picture", "Files"]
        assert groups(6) == ["New annotations", "Touch", "Opening", "Closing"]

    def test_default_output_says_what_it_means(self, dialog: SettingsDialog) -> None:
        """The Default output points at the after-capture actions."""
        _, output = dialog.gesture_combos("ctrl")
        index = output.findData(ClickOutput.DEFAULT.value)
        assert output.itemText(index) == "Default"
        tip = output.itemData(index, Qt.ItemDataRole.ToolTipRole)
        assert "Capture tab" in tip
        assert ClickOutput("usual") is ClickOutput.DEFAULT

    def test_file_name_tip_lists_every_variable(self, dialog: SettingsDialog) -> None:
        """Every token FilenamePattern accepts is explained in the tooltip."""
        pattern = next(
            e for e in dialog.findChildren(QLineEdit) if "{counter}" in e.toolTip()
        )
        for token in FilenamePattern.TOKENS:
            assert f"{{{token}}}" in pattern.toolTip()

    def test_every_hotkey_has_a_tooltip(self, dialog: SettingsDialog) -> None:
        """Each hotkey field says what its capture does."""
        for name, _ in HOTKEY_FIELDS:
            assert dialog.hotkey_field(name).toolTip()

    def test_jpeg_quality_only_applies_to_jpeg(self, dialog: SettingsDialog) -> None:
        """The quality box is enabled only while JPEG is the format."""
        quality = next(s for s in dialog.findChildren(QSpinBox) if s.suffix() == " %")
        fmt = next(
            c
            for c in dialog.findChildren(QComboBox)
            if c.findData(ImageFormat.WEBP.value) >= 0
        )
        assert quality.isEnabled()
        fmt.setCurrentIndex(fmt.findData(ImageFormat.PNG.value))
        assert not quality.isEnabled()
        fmt.setCurrentIndex(fmt.findData(ImageFormat.JPG.value))
        assert quality.isEnabled()

    def test_action_error_takes_no_space_until_needed(
        self, dialog: SettingsDialog
    ) -> None:
        """The "choose an action" error is hidden while an action is on."""
        error = next(
            label
            for label in dialog.findChildren(QLabel)
            if label.text() == "" and label.property("role") == "error"
        )
        assert error.isHidden()
        copy = next(
            b for b in dialog.findChildren(QCheckBox) if b.text().startswith("Copy")
        )
        copy.setChecked(False)
        assert not error.isHidden()
        assert error.text() == "Choose at least one action."


@pytest.mark.parametrize("size", TouchControls)
def test_touch_controls_round_trip(qtbot: QtBot, size: TouchControls) -> None:
    """UX-TCH-14: the choice is shown and saved."""
    settings = replace(Settings(), editor=EditorSettings(touch_controls=size))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    box = next(
        b
        for b in dialog.findChildren(QComboBox)
        if b.accessibleName() == "Large touch controls"
    )
    assert box.currentData() == size.value
    assert dialog.result_settings().editor.touch_controls is size


def test_wheel_scrolls_the_page_not_the_field_under_it(qtbot: QtBot) -> None:
    """UX-TRY-04: scrolling past a drop-down never changes its value."""
    dialog = SettingsDialog(Settings())
    qtbot.addWidget(dialog)
    dialog.show()
    theme = next(
        b for b in dialog.findChildren(QComboBox) if b.accessibleName() == "Theme"
    )
    before = theme.currentIndex()

    center = theme.rect().center()
    wheel = QWheelEvent(
        QPointF(center),
        QPointF(theme.mapToGlobal(center)),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,  # noqa: FBT003 — Qt positional-only API
    )
    dialog.setFocus()
    QApplication.sendEvent(theme, wheel)
    assert theme.currentIndex() == before


def test_every_page_fits_or_scrolls(qtbot: QtBot) -> None:
    """UX-TRY-04: no page is squeezed until its controls overlap."""
    dialog = SettingsDialog(Settings())
    qtbot.addWidget(dialog)
    dialog.show()
    tabs = dialog.findChild(QTabWidget)
    assert tabs is not None
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        QApplication.processEvents()
        page = tabs.widget(index)
        assert page is not None
        for group in page.findChildren(QGroupBox):
            for field in group.findChildren(QLineEdit):
                if isinstance(field.parent(), (QComboBox, QAbstractSpinBox)):
                    continue  # The box around it sets its height
                assert field.height() >= field.minimumSizeHint().height(), index
                assert group.rect().contains(
                    field.mapTo(group, field.rect().bottomRight())
                )


class TestApply:
    """Settings take effect without closing the window (UX-TRY-04)."""

    def test_apply_sends_the_settings_and_stays_open(
        self, dialog: SettingsDialog
    ) -> None:
        """Apply is offered for each new change, and OK still works after it."""
        sent: list[Settings] = []
        dialog.applied.connect(sent.append)
        dialog.show()
        assert not dialog.apply_button.isEnabled()

        dialog._magnifier.toggle()
        dialog.apply_button.click()

        assert sent == [dialog.result_settings()]
        assert dialog.isVisible()
        assert not dialog.apply_button.isEnabled()
        dialog._magnifier.toggle()
        assert dialog.apply_button.isEnabled()
        dialog._magnifier.toggle()
        assert not dialog.apply_button.isEnabled()

    def test_every_kind_of_field_enables_apply(self, dialog: SettingsDialog) -> None:
        """Text, choices, numbers, and colors all count as changes."""
        edits: tuple[Callable[[], object], ...] = (
            lambda: dialog._metadata_author.setText("Someone"),
            lambda: dialog._theme.setCurrentIndex(1),
            lambda: dialog._font_size.setValue(33),
            lambda: dialog._width.setValue(7),
            lambda: dialog._quality.setValue(12),
            lambda: dialog._stroke._choose(Color(1, 2, 3)),
        )
        for edit in edits:
            assert not dialog.apply_button.isEnabled()
            edit()
            assert dialog.apply_button.isEnabled()
            dialog.apply()

    def test_empty_folder_falls_back_to_the_applied_one(
        self, dialog: SettingsDialog, tmp_path: Path
    ) -> None:
        """Clearing the folder after Apply doesn't bring back an older one."""
        dialog._folder.setText(str(tmp_path / "new"))
        dialog.apply()

        dialog._folder.clear()

        assert dialog.result_settings().output.directory == tmp_path / "new"

    def test_making_the_app_default_counts_as_applied(
        self, dialog: SettingsDialog
    ) -> None:
        """Open with is on at once, so turning it off again is a change."""
        assert not dialog._open_with.isChecked()

        dialog.make_default_button().click()
        assert not dialog.apply_button.isEnabled()
        dialog._open_with.setChecked(False)

        assert dialog.apply_button.isEnabled()

    def test_invalid_fields_cannot_be_applied(self, dialog: SettingsDialog) -> None:
        """Apply follows the same rules as OK."""
        dialog.hotkey_edit("region").setText("nonsense")
        assert not dialog.apply_button.isEnabled()
