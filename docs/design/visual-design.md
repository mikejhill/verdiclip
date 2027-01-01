# Visual design

How VerdiClip looks, and why. `src/verdiclip/design.py` implements it; change
the two together. UX-G-07, UX-G-08 and UX-G-12 in the
[UX contract](ux-contract.md) are the promises it keeps.

## Rules

1. **The screenshot is the brightest thing in the window.** Bars and panels are
   near-neutral, the canvas recedes a step behind them, and a soft shadow lifts
   the image off it.
2. **One accent, used for one meaning: chosen, or next.** Emerald, from the
   [brand](../brand/README.md), marks the active tool, the current tab, checked
   boxes, focus, and the one primary action of a window. Nothing decorative uses
   it.
3. **One primary action per window.** The editor's is **Copy image**; a dialog's
   is its default button. Everything else is quiet until pointed at.
4. **Group with space and cards; use lines to part areas.** In the editor, firm
   lines set the tool options, the tools, and the status bar apart.
   Fainter ones separate toolbar groups and menu sections.
5. **Contrast is a floor, not a style.** `tests/test_design.py` measures every
   text and control-edge pair.
6. **The user's contrast theme wins.** With one on, VerdiClip uses Windows' own
   style and colors.

## Tokens

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| window | `#F7F9F8` | `#1B1F1E` | Bars, dialogs |
| card | `#FFFFFF` | `#232827` | Cards, menus, tooltips |
| field | `#FFFFFF` | `#171B1A` | Text fields |
| border | `#DBE2DF` | `#353D3A` | Card and button edges |
| outline | `#7F8B87` | `#7D8985` | Checkbox and field edges |
| text | `#17201D` | `#E9EEEC` | Text, icons |
| muted | `#5A6662` | `#9CA8A3` | Hints, card titles |
| accent | `#087F64` | `#3CCB9F` | Chosen, primary |
| error | `#B3261E` | `#FF8A80` | Problems the user can fix |

Marks painted over a screenshot (selection outlines, the capture frame, dark
label panels) are the same in both themes, because the image under them decides
what is legible. Outlines have light gaps between their dashes for that reason.

## Shape, space and type

- Corners: 6 px controls, 10 px cards. Windows 11 rounds menus itself.
- Space: 4, 8, 12, 16, 20 px. Dialogs have a 20 px margin.
- Type: the system font at its own size; 20 px semibold page titles; semibold
  for the primary action.
- Icons: drawn in `editor/icons.py` on a 48-unit grid with a 3.5-unit round
  stroke. An active tool's icon takes the accent.

## Where things go

- **Title bar:** the editor draws its own, which holds the menu button and the tabs,
  so the current image's name isn't shown twice and no row is spent on a title or a
  menu bar. Windows still runs the frame (`platform/title_frame.py`), so the window
  snaps, resizes, and casts a shadow like any other. Its buttons have the size,
  shapes, and red of Windows' own. Dialogs keep the standard title bar.
- **Editor:** the row under the title bar starts with the image commands (undo,
  redo, rotate, flip, resize), which are the same for every tool, so the row is
  never empty. The active tool's options follow, and Copy image is at the right
  end. Tools run down the left. The rows are compact,
  because every pixel they take is taken from the image. Icons with tooltips, not
  text labels, say what a control does.
  Controls that don't fit go in a card that opens over the canvas from the end of
  their bar, with an outline edge so it reads as separate.
- **Tabs:** the current one is a 28 px box in a 36 px strip, tinted like the active
  tool and outlined in a fainter accent. Tabs hug their names. A thin line
  parts two inactive ones; the current one's box needs none. In a full strip they shrink together, then scroll under a fade, with
  one `⌄` button that lists them all (`editor/tab_strip.py`).
- **Settings:** sections in a sidebar, options in cards.
- **Tray menu:** every entry has an icon; editor menus show icons only for tools,
  whose icons are what the toolbar shows.

## Reviewing a change

`uv run poe ux-gallery` renders every key screen in both themes. The journey
tests wear the real theme, so a size that only the style sheet causes fails
there.
