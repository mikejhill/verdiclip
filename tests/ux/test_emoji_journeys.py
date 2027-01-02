"""Journeys for choosing, placing, resizing, and changing emojis."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ux.conftest import User

from verdiclip.document.annotations import EmojiMark, HandleRole
from verdiclip.editor.emoji import EmojiCatalog
from verdiclip.editor.emoji_picker import COLUMNS, EmojiPicker
from verdiclip.editor.rotation_grip import GRIP_GAP_PX
from verdiclip.editor.session import ToolId
from verdiclip.editor.style_bar import StyleBar
from verdiclip.geometry import Rect
from verdiclip.render.emoji import EmojiArt

pytestmark = pytest.mark.ux


@pytest.fixture(autouse=True)
def _emoji_font(_application: QApplication) -> None:
    """Skip where there is no emoji font; Windows always has one."""
    if not EmojiArt.can_draw("👍"):
        pytest.skip("No color emoji font on this system")


def bar(user: User) -> StyleBar:
    """Return the style bar."""
    found = user.window.findChild(StyleBar)
    assert isinstance(found, StyleBar)
    return found


def picker(user: User) -> EmojiPicker:
    """Return the open picker."""
    found = bar(user).emoji.picker
    assert found is not None
    assert found.isVisible()
    return found


def choose(user: User, words: str) -> None:
    """Search the open picker for ``words`` and press Enter."""
    search = picker(user).search
    QTest.keyClicks(search, words)
    QTest.keyClick(search, Qt.Key.Key_Return)


def marks(user: User) -> list[EmojiMark]:
    """Return the emojis in the image."""
    found = user.window.session.document.annotations
    return [a for a in found if isinstance(a, EmojiMark)]


def shown(panel: EmojiPicker) -> list[str]:
    """Return the emojis in the grid."""
    model = panel.grid.model()
    return [str(model.index(row, 0).data()) for row in range(model.rowCount())]


class TestPlacing:
    """From the tool to an emoji in the image."""

    def test_search_enter_click(self, user: User) -> None:
        """UX-TL-19, UX-TL-20: S, type, Enter, click places it, centered, selected."""
        user.key(Qt.Key.Key_S)
        assert picker(user).search.text() == ""
        choose(user, "fire")
        user.click((100, 100))
        user.snap("placed")

        (mark,) = marks(user)
        assert mark.emoji == "🔥"
        assert (round(mark.rect.width), round(mark.rect.height)) == (64, 64)
        assert abs(mark.rect.center.x - 100) <= 1
        assert mark.id in user.window.session.selection
        assert user.window.action("tool_emoji").isChecked()
        # Flames are yellow to red, whichever font draws them
        pixel = user.window.flattened().pixelColor(100, 118)
        assert pixel.red() > pixel.blue() + 60

    def test_drag_sizes_it_and_the_next_click_repeats_the_size(
        self, user: User
    ) -> None:
        """UX-TL-20."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.drag((50, 50), (150, 130))
        user.click((300, 200))

        first, second = marks(user)
        assert abs(first.rect.width - 100) <= 2
        assert first.rect.width == first.rect.height
        assert second.rect.width == first.rect.width

    def test_click_repeats_the_size_seen_in_an_oblong_box(self, user: User) -> None:
        """UX-TL-20: scripts can give an emoji a box wider than it is drawn."""
        oblong = EmojiMark(rect=Rect(10, 10, 200, 40), emoji="🔥")
        user.window.session.document.insert([(0, oblong)])
        user.window.activate_tool(ToolId.EMOJI)
        user.click((200, 200))

        assert marks(user)[1].rect.width == 40

    def test_corner_resizes_in_proportion_as_one_step(self, user: User) -> None:
        """UX-SEL-04: the opposite corner stays, and undo restores the size."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.drag((50, 50), (110, 110))
        before = marks(user)[0].rect
        user.drag((before.right, before.bottom), (200, 160))
        after = marks(user)[0].rect

        assert after.width == after.height
        assert after.width > before.width + 50
        assert after.top_left == before.top_left
        user.shortcut("Ctrl+Z")
        assert marks(user)[0].rect == before


class TestPicker:
    """Finding an emoji."""

    def test_escape_keeps_the_emoji(self, user: User) -> None:
        """UX-TL-19: Esc closes the picker only."""
        user.key(Qt.Key.Key_S)
        panel = picker(user)
        QTest.keyClick(panel.search, Qt.Key.Key_Escape)

        assert not panel.isVisible()
        assert user.window.action("tool_emoji").isChecked()
        user.click((100, 100))
        assert marks(user)[0].emoji == "👍"

    def test_groups_and_search(self, user: User) -> None:
        """UX-TL-19: a group replaces the search, and its name is shown."""
        user.key(Qt.Key.Key_S)
        panel = picker(user)
        QTest.keyClicks(panel.search, "zzzz")
        assert shown(panel) == []
        assert "No emojis" in panel.caption.text()
        QTest.keyClick(panel.search, Qt.Key.Key_Return)
        assert panel.isVisible()

        food = next(b for b in panel.tabs.buttons() if "Food" in b.toolTip())
        QTest.mouseClick(food, Qt.MouseButton.LeftButton)
        assert panel.search.text() == ""
        assert "🍕" in shown(panel)
        assert panel.caption.text() == "Food and drink"
        travel = next(b for b in panel.tabs.buttons() if "Travel" in b.toolTip())
        QTest.mouseClick(travel, Qt.MouseButton.LeftButton)
        assert "🍕" not in shown(panel)

    def test_keyboard_in_the_grid(self, user: User) -> None:
        """UX-TL-19: down enters the grid, arrows move, letters search again."""
        user.key(Qt.Key.Key_S)
        panel = picker(user)
        QTest.keyClick(panel.search, Qt.Key.Key_Down)
        QTest.keyClick(panel.grid, Qt.Key.Key_Right)
        second = shown(panel)[1]
        assert panel.caption.text() != "Smileys"
        QTest.keyClicks(panel.grid, "ca")
        assert panel.search.text() == "ca"
        panel.search.clear()
        QTest.keyClick(panel.search, Qt.Key.Key_Down)
        QTest.keyClick(panel.grid, Qt.Key.Key_Right)
        QTest.keyClick(panel.grid, Qt.Key.Key_Return)

        assert not panel.isVisible()
        user.click((100, 100))
        assert marks(user)[0].emoji == second

    def test_click_chooses_and_each_has_a_name(self, user: User) -> None:
        """UX-TL-19: a click is enough, and hovering names the emoji."""
        user.key(Qt.Key.Key_S)
        panel = picker(user)
        QApplication.processEvents()
        grid = panel.grid
        index = grid.model().index(3, 0)
        at = grid.visualRect(index).center()
        QTest.mouseMove(grid.viewport(), QPoint(2, 2))
        QTest.mouseMove(grid.viewport(), at)
        assert index.data(Qt.ItemDataRole.ToolTipRole)
        assert index.data(Qt.ItemDataRole.DecorationRole) is None
        QTest.mouseClick(
            grid.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            at,
        )

        assert not panel.isVisible()
        assert user.window.session.emoji_to_place == index.data()

    def test_opens_on_recent_ones_once_there_is_a_row(self, user: User) -> None:
        """UX-TL-19: the emojis used most lately come first."""
        recent = user.window.session.emojis
        user.key(Qt.Key.Key_S)
        assert not picker(user).tabs.button(0).isEnabled()
        smileys = shown(picker(user))
        picker(user).close()
        for emoji in smileys[:COLUMNS]:
            recent.use(emoji)
        user.window.activate_tool(ToolId.EMOJI)
        QTest.mouseClick(bar(user).emoji, Qt.MouseButton.LeftButton)

        assert shown(picker(user)) == smileys[:COLUMNS][::-1]


class TestChanging:
    """Another emoji in the same place."""

    def test_button_swaps_the_selected_emoji(self, user: User) -> None:
        """UX-TL-21: one undo step, and the next one placed is the new one."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.click((100, 100))
        rect = marks(user)[0].rect
        button = bar(user).emoji
        assert "fire" in button.accessibleName()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        choose(user, "red heart")

        assert [(m.emoji.strip("\ufe0f"), m.rect) for m in marks(user)] == [("❤", rect)]
        assert "red heart" in button.accessibleName()
        user.shortcut("Ctrl+Z")
        assert marks(user)[0].emoji == "🔥"

    def test_places_the_emoji_the_bar_shows(self, user: User) -> None:
        """UX-TL-20: with an older emoji pasted and selected, a click repeats it."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.click((60, 60))
        user.shortcut("Ctrl+C")
        user.key(Qt.Key.Key_Escape)
        user.key(Qt.Key.Key_S)
        choose(user, "grinning face")
        user.shortcut("Ctrl+V")
        assert "fire" in bar(user).emoji.accessibleName()
        user.click((250, 200))

        assert [m.emoji for m in marks(user)] == ["🔥"] * 3

    def test_another_editor_changes_neither_button_nor_placement(
        self, user: User
    ) -> None:
        """UX-TL-21: a click always places the emoji this window shows."""
        emojis = user.window.session.emojis
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        emojis.use("😀")  # As a second window does, sharing the recent ones
        assert "fire" in bar(user).emoji.accessibleName()
        user.click((100, 100))

        assert marks(user)[0].emoji == "🔥"

    def test_starts_with_the_newest_emoji_it_can_draw(
        self, user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UX-TL-19, UX-TL-21: one saved with a newer font is passed over."""
        emojis = user.window.session.emojis
        for emoji in ("😀", "🔥"):
            emojis.use(emoji)
        catalog = EmojiCatalog.load(lambda text: text != "🔥")
        monkeypatch.setattr("verdiclip.editor.session.emoji_catalog", lambda: catalog)
        user.key(Qt.Key.Key_S)
        QTest.keyClick(picker(user).search, Qt.Key.Key_Escape)
        user.click((100, 100))

        assert marks(user)[0].emoji == "😀"

    def test_rotating_the_image_keeps_it_whole(self, user: User) -> None:
        """An emoji follows its place when the image turns or is resized."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.click((100, 80))
        before = marks(user)[0].rect
        user.window.action("rotate_right").trigger()
        after = marks(user)[0].rect

        assert after.width == pytest.approx(before.width)
        assert after.center.x == pytest.approx(300 - before.center.y)
        assert after.center.y == pytest.approx(before.center.x)

    def test_turns_by_its_grip_then_resizes_along_its_sides(self, user: User) -> None:
        """UX-SEL-14, UX-SEL-04: a turned emoji stays whole and in proportion."""
        user.key(Qt.Key.Key_S)
        choose(user, "fire")
        user.drag((110, 110), (190, 190))
        level = user.window.flattened()
        user.drag((150, 110 - GRIP_GAP_PX), (250, 150))
        user.snap("turned")
        (turned,) = marks(user)
        picture = user.window.flattened()
        corner = turned.handles()[HandleRole.BOTTOM_RIGHT]
        out = corner - turned.rect.center
        user.drag((corner.x, corner.y), (corner.x + out.x / 2, corner.y + out.y / 2))
        (resized,) = marks(user)

        assert turned.angle == pytest.approx(90, abs=1)
        assert turned.rect.width == pytest.approx(80, abs=1)
        # The flame pointed up, so its tip is now on the right
        assert picture != level
        assert picture.pixelColor(150, 150) != picture.pixelColor(20, 20)
        assert resized.angle == turned.angle
        assert resized.rect.width == pytest.approx(100, abs=2)
        assert resized.rect.width == pytest.approx(resized.rect.height)
