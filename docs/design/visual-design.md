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
   lines set the menus, the tool options, the tools, and the status bar apart.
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

- **Editor:** one top row holds the menus, then the active tool's options, then
  Copy image at the right end. Options have no row of their own, which would be
  empty for some tools. Tools run down the left. The rows are compact, because
  every pixel they take is taken from the image. Icons with tooltips, not text
  labels, say what a control does.
  Controls that don't fit go in a card that opens over the canvas from the end of
  their bar, with an outline edge so it reads as separate.
- **Tabs:** the current one is part of the canvas, joined to it with no edge
  between, so it reads as the image's label rather than a button in a bar. Tabs
  fill the strip's height and hug their names. They get 31 px of a 36 px strip,
  which leaves a gap under the line above.
- **Settings:** sections in a sidebar, options in cards.
- **Tray menu:** every entry has an icon; editor menus show icons only for tools,
  whose icons are what the toolbar shows.

## Reviewing a change

`uv run poe ux-gallery` renders every key screen in both themes. The journey
tests wear the real theme, so a size that only the style sheet causes fails
there.
