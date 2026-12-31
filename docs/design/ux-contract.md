# VerdiClip UX Contract

Every interaction VerdiClip supports, written as observable behavior. Each item
has an ID; the journey test that proves it carries the same ID in its
docstring (`grep -r "UX-EDT-07" tests/ux`). An item without a passing journey
test is not done.

Conventions: **Given / When / Then** describes what the user does and sees.
"Observable" means pixels on screen, clipboard contents, files on disk,
window state, or text the user can read — never internal state.

---

## Global principles (apply everywhere)

| ID | Rule |
| --- | --- |
| UX-G-01 | `Esc` backs out exactly one level toward rest and never discards committed work; `Enter` moves one step forward. The levels are defined in [Keyboard model](#keyboard-model). |
| UX-G-02 | Every menu action shows its shortcut; every toolbar button has a tooltip naming the action and its shortcut. |
| UX-G-03 | Every document change is undoable with `Ctrl+Z` and redoable with `Ctrl+Y` / `Ctrl+Shift+Z`. While a text editor is open, these undo typing first; with nothing typed they undo the document (e.g. the box just drawn). |
| UX-G-04 | The canvas and every exported image are pixel-identical for the image area. |
| UX-G-05 | Failures the user can act on (hotkey conflict, save failure) are shown to the user, not only logged. |
| UX-G-06 | Closing an editor whose current image hasn't been saved to a file or copied to the clipboard asks: **Save** (`S`, `Enter`) / **Don't save** (`N`) / **Cancel** (`Esc`). The question matches what would be lost: "Save changes to “&lt;file&gt;”" for an image opened from or saved to a file, "has changed since you copied it" for a copied screenshot with newer edits, and "hasn't been saved or copied" otherwise. This includes a fresh capture with no edits (unless an after-capture action already saved or copied it); an image opened from a file starts as saved. The prompt can be turned off in Settings → Editor (on by default) and the change applies to open editors immediately. |
| UX-G-07 | Window chrome never jumps: switching tools or selecting items never changes the toolbar height or moves the canvas. |
| UX-G-08 | Light, dark, or match-Windows theme applies to every window immediately, including toolbar icons. Controls stay legible after any switch (checked boxes show the accent fill in either mode), including when Windows changes mode under match-Windows. |
| UX-G-09 | A toolbar too long for the window ends in a `»` button as large as its neighbors. Clicking it shows every hidden control at once, without animation, in a bordered panel over the canvas: right-aligned below the tool options, or beside the tools. Clicking the button again, clicking elsewhere (which still does its own job) or `Esc` closes it. Choosing a tool in it also closes it, and the button stays lit while the active tool is behind it; style options leave it open. Closing the last tab closes it. |
| UX-G-10 | Capture owns input through one lifecycle: hotkeys freeze pixels and target geometry before dismissing VerdiClip's transient popups, while tray Capture commands dismiss their initiating menu before freezing. Both release widget grabs and begin selection or delivery after the current event dispatch unwinds. Repeated requests coalesce until completion or cancellation. Settings, About, messages, file pickers, and editor windows remain open; a dialog blocks only its parent editor. A popup that refuses dismissal or input reacquired during handoff gives a retryable error. See [Capture input ownership](capture-input.md) for the invariant and native regression evidence. |
| UX-G-12 | Every window shares one look, specified in [Visual design](visual-design.md). Text reaches 4.5:1 contrast and the edges that identify a control 3:1, in both themes. While a Windows contrast theme is on, its colors and native controls are used instead. |
| UX-G-13 | The bars above the image are compact: the active tool's options sit between the menus and Copy image, so menus, options and tabs together are at most 80 px high, except with large touch controls. A tool without options leaves no empty row, and choosing a tool never moves the image. With regular controls, a new window is wide enough for every shape and text tool's options where the screen allows. |
| UX-G-14 | A tooltip shows once the pointer has rested on a control for 0.3 s, and at once while another tooltip is showing. A press, a key, the wheel, or leaving the control cancels it. |
| UX-G-15 | Lines set the editor's areas apart: under the top row, beside the tools, above the status bar, and between the menus and the active tool's options. They are firmer than the lines between groups inside a bar. With no options, the line beside the menus is hidden and nothing moves. |

Brand requirement **UX-G-11**: editor and tray use the same emerald tile,
white V, and mint capture corners. The icon retains transparent padding and
legible details at 16, 20, 24, 32, 48, 64, 128, and 256 pixels in either theme.
See [brand assets](../brand/README.md).

## Keyboard model

The editor is always in one of these levels, from the most engaged to **rest**
(the Select tool with nothing selected). Every tool follows the same ladder, so
the keys mean the same thing everywhere.

| Level | You are… | `Esc` | `Enter` |
| --- | --- | --- | --- |
| 1. Typing | In a text, box-label, or counter editor | Finish typing. The item stays, selected, and the tool stays active for the next one. | New line in text and box labels; finishes a counter label. |
| 2. Gesture | Mid-drag, or holding an unapplied crop frame | Abandon it: an unfinished shape or crop frame is discarded, a rubber band selects nothing, and a move or resize already applied stays where it is (`Ctrl+Z` reverts it). | Apply the crop frame. |
| 3. Drawing tool | Any tool other than Select, between gestures | Return to rest: switch to Select and clear the selection, in one press. | Edit the selected item's text, if it has any. |
| 4. Selection | Select tool with something selected | Clear the selection. | Edit the selected item's text, if it has any. |
| Rest | Select tool, nothing selected | Nothing; `Esc` never closes the editor. | Copy the image and close the editor. |

Consequences:

- From anywhere, at most two presses of `Esc` reach rest: one to finish typing
  or abandon the gesture, one to leave the tool or selection.
- Choosing a tool (shortcut or toolbar) never changes the selection. Only
  clicking, `Esc`, `Ctrl+A`, and creating or deleting items do.
- Focus in the style bar is returned to the canvas by the first `Esc`, before
  any level is left. An open `»` panel likewise takes one `Esc` to close.
- Focus on a tab or a toolbar button is not a level: `Esc` there acts as it does
  on the canvas.

## Editor tabs

| ID | Given / When | Then |
| --- | --- | --- |
| UX-TAB-01 | More than one image is open in an editor window (captures open as tabs by default; Settings → Capture → Open in the editor as chooses New tab or New window) | Every image is in its own labelled tab. Switching tabs keeps each image's edits, selection, tool and zoom/scroll. |
| UX-TAB-02 | A tab is reordered, dragged out to a new window, or moved to another window (drag, or the tab's menu: Move to new window / Move to window) | The same editing session moves with the tab: undo/redo, file path and copied/saved state. If attaching fails, the tab returns to where it was. |
| UX-TAB-03 | Closing a tab, a window or the app with undelivered work | Save / Don't save / Cancel name that image; Cancel closes nothing else. `Enter` at rest copies and closes only the active tab. |
| UX-TAB-04 | A user navigates without a mouse | `Ctrl+PgUp` / `Ctrl+PgDown` select the previous / next tab, wrapping at the ends, alongside `Ctrl+Shift+Tab` / `Ctrl+Tab`. `Ctrl+Shift+PgUp` / `Ctrl+Shift+PgDown` move the active tab left / right without wrapping. These commands work from the canvas, tab strip and inline editors, keeping edits with their document; switching commits pending text to its original tab. A single tab stays in place. The Window menu and shortcut tooltips expose the commands, with `Ctrl+1`…`Ctrl+9` (select a tab), `Ctrl+Shift+N` (move to a new window) and `Ctrl+W` (close the tab). |
| UX-TAB-05 | An open tab is selected again | It is shown within 50 ms (p95) without flattening, encoding or copying the image. |
| UX-TAB-06 | A capture finishes while a menu or dialog is open in the editor | Nothing is dismissed: the active tab and focus stay put, and the new image is added as a tab the user can switch to. |
| UX-TAB-07 | The last tab in a window closes (its close button, `Ctrl+W`, Enter's copy-and-close, or `verdiclip ctl close`) | By default the window closes with it. With Settings → Editor → Closing → "Keep the editor window open after its last tab closes" on, the window stays open with no tabs: its title is just VerdiClip, a note says how to add an image beside an **Open image…** button, and only commands that need no image (New window, Open, Settings, Help, Close) are enabled. Captures and opened images go to the most recently used editor window as usual, so the next one lands in the empty window while it is the last one used; images opened or dropped in it land there. When captures open in new windows, an empty window is filled before another is created. `Ctrl+W` or the window's close button then closes it. Moving the last tab to another window still closes the emptied window. |
| UX-TAB-08 | The user wants an editor window with no image: tray → New editor window, File → New window (`Ctrl+N`) in an editor, or `verdiclip open` with no files (starting VerdiClip if it isn't running) | An empty window (as in UX-TAB-07) opens and takes focus, whatever the "Keep the editor window open…" setting; windows with images stay as they are. If an empty window is already open, it comes to the front instead of a second one opening. The next capture or opened image lands in it while it is the last window used. If a menu or dialog is open, the window appears once that closes. |

## Capture

| ID | Given / When | Then |
| --- | --- | --- |
| UX-CAP-01 | User presses the universal capture hotkey (PrtSc) | Within 150 ms every monitor shows a frozen, dimmed copy of itself with a crosshair cursor. The guide lines, magnifier, and the highlight of the window under the cursor appear immediately, without touching the mouse. Moving content underneath does not change the overlay. |
| UX-CAP-02 | User drags a rectangle on the overlay | The rectangle shows undimmed, with a border and a live `W × H` label in physical pixels. A drag can cross onto other monitors (including ones with a different scale); the rectangle continues across them and captures every monitor it covers. |
| UX-CAP-03 | User releases after dragging ≥ 3 px in both directions | The overlay closes and the selected pixels — exactly the frozen pixels, at physical resolution — go to the after-capture action. |
| UX-CAP-04 | User hovers a window on the overlay without dragging | The window under the cursor is highlighted with its title shown — on every monitor it spans, not just the one with the cursor. The label with the title is always on the cursor's monitor: above the window, else below it, else inside its bottom edge (as for a maximized window on a monitor without a taskbar) or, if the cursor or magnifier is there, inside its top edge; a click (no drag) captures that window's frozen pixels. |
| UX-CAP-05 | User presses `Esc`, right-clicks, closes an overlay, or selection loses input to another window/popup/grab or application deactivation | The whole selection cancels once: all monitor overlays close, queued capture and owned grabs are cleared, nothing is delivered, and the next capture works. Focus moving between sibling overlays remains within the same selection. |
| UX-CAP-06 | During selection the user presses arrow keys | The cursor moves exactly 1 physical px (10 with `Ctrl`) per press at any display scale, including fractional ones such as 175%, and the magnifier follows each step (where Windows' per-monitor pointer is unavailable, the magnifier and selection still step 1 physical px while the system cursor moves to the nearest logical pixel); a step past the outer edge of the desktop stops at the edge. A magnifier near the cursor shows the pixels at 4× zoom. Its reticle crosses the whole magnifier in bands exactly one image pixel wide, centered on the pixel under the cursor, which is left unobscured and outlined, so the cursor can be lined up with on-screen edges to the pixel. The coordinates shown are that pixel's. |
| UX-CAP-07 | User presses the full-screen hotkey | The monitor under the cursor is captured immediately, at physical resolution, without an overlay. Other monitors are not included. |
| UX-CAP-08 | User presses the active-window hotkey | The foreground window is captured immediately (DWM bounds, no invisible borders). |
| UX-CAP-09 | User presses the repeat hotkey after a region capture | The same screen region is captured again immediately, without an overlay. After a window/full capture, that capture kind is repeated (the full-screen kind on the monitor now under the cursor). With no prior capture, it behaves like the universal capture hotkey. |
| UX-CAP-10 | A configured hotkey is taken by another program | A tray notification names the hotkey and says it is unavailable; the tray menu entry still works. |
| UX-CAP-11 | A capture finishes with *Open in the editor* on (default) | An editor opens within 300 ms, focused, showing the image at 100% (or fit-to-window if larger than the window), with the Select tool active. |
| UX-CAP-12 | *Copy to the clipboard* is on | The image is on the clipboard and a tray notification confirms it (unless *Notifications* is off, UX-CAP-22). |
| UX-CAP-13 | *Save to the output folder* is on | The image is saved using the filename pattern; the notification shows the path and clicking it opens the folder (unless *Notifications* is off, UX-CAP-22). If the editor also opens, it is already linked to that file, so `Ctrl+S` overwrites it. |
| UX-CAP-14 | Any combination of the three after-capture actions | All chosen actions run for every capture. Settings won't accept turning all three off. |
| UX-CAP-15 | During selection the user presses `Enter` | The first `Enter` starts a selection at the cursor, as a mouse press would; the arrow keys (or the mouse) then extend it. The second `Enter` — or a left click — finishes it exactly like releasing the mouse at that point: a region, or — without a ≥ 3 px drag — the window or monitor under the cursor. `Enter` acts at the cursor on whichever monitor it is on, not only the one it started on. |
| UX-CAP-16 | User invokes a capture hotkey while a menu is visible | The menu's visible pixels and target geometry are frozen before popup dismissal or selector activation, and the selected output uses that same frame. The real menu may close. The native pointer and 0.12.1 selection controls are unchanged. A Capture command chosen from VerdiClip's tray excludes its initiating menu. Repeated requests share one frame; cancellation or failure discards it and the next request is fresh. |
| UX-CAP-17 | Tray → Capture scrolling area, or Ctrl+Alt+PrtSc (configurable) | A frozen point chooser opens without a configuration dialog. A click or Enter selects the cursor point, and the chooser closes before live UI Automation scrolling begins. The nearest vertically scrollable panel at that point is scrolled to the top (or, after a Ctrl+click, left where it is), captured page by page to the end, stitched, and scrolled back to where it was. Esc in the chooser cancels; Esc during the capture stops it early and delivers what was captured, with a note (nothing if no frame was taken yet). Imperfect seams still deliver the image, with a warning. The result goes through the same save, clipboard and editor/tab settings. Ordinary Capture.area and Repeat history are unchanged. |
| UX-CAP-18 | Universal capture (PrtSc), then Ctrl+click (or Ctrl+Alt+click) a panel, with the default modifiers | The overlay closes without capturing, and a scrolling capture of the panel at that point starts as in UX-CAP-17 from its current position down (Ctrl+Alt: from the top), titled after the window under the click. A plain click or drag behaves as before. |
| UX-CAP-19 | The capture cannot start or continue: nothing at the point scrolls vertically, the area is too small, UI Automation is unavailable, or the window closes, minimizes, moves or resizes | No image, clipboard change, saved file or editor tab appears. A nonmodal “Scrolling capture stopped” message gives the reason without taking focus from the user's current window, and a tray notification says the same. Copy error copies the reason on request (never automatically, so a screenshot on the clipboard is kept); the tray's Copy last scrolling error keeps it for the session. Esc and Cancel are quiet. Reaching a limit (100 frames, 60 megapixels, 45 s) is not a failure: the image so far is delivered with “Stopped early at the capture limit.” Seams that pixels could not confirm are placed by the reported scroll distance and named in a warning (“N seam(s) were estimated; check the image.”). If the start position cannot be restored, the image is still delivered, with a note. |
| UX-CAP-20 | Universal capture, finished (mouse release, or the second `Enter`) with Ctrl, Alt and/or Shift held | The action configured for exactly that combination in Settings → Modifiers runs. Rows are listed by number of keys, then Ctrl, Alt, Shift. Its "Click captures" (window, scroll from here down, scroll whole pane) applies only to a click; a drag always captures the dragged area. Its "Send to" overrides the after-capture actions for this one capture: clipboard only, file only, clipboard and file, editor only, or Default (the after-capture actions). A scrolling capture's "Send to" applies when its image is delivered. While the keys are held, the overlay label names the action (nothing extra for a plain action). A long window title is shortened, never the action. Defaults: Ctrl = scroll from here; Alt = clipboard only; Shift = file only; Ctrl+Alt = scroll whole pane; Ctrl+Shift = scroll from here, file only; Alt+Shift = clipboard and file; Ctrl+Alt+Shift = scroll whole pane, clipboard only. These modifiers apply only to universal capture: active window, full screen, Repeat and the Ctrl+Alt+PrtSc chooser (click = top, Ctrl+click = from here) always use the after-capture actions. |
| UX-CAP-21 | Scrolling is running or stopping | The tray tooltip reads “Scrolling capture… Esc stops”, then “Stopping scrolling capture…” until the helper process exits, and the tray's scrolling item becomes Cancel scrolling capture. Menu rebuilds keep this state and every ending resets it. The capture runs in a helper process with its own deadline (45 s of capture plus 10 s to finish), so a hung UI Automation provider cannot freeze the app; the helper is killed if it overruns. Esc stops the capture and delivers what was captured, with a note (the helper gets 20 s to stitch it). Other cancellations (Cancel scrolling capture, a second scrolling request, another capture, shutdown) deliver nothing, and the helper is killed after 2 s. Ordinary capture waits for the old helper to exit. Automatic updates wait for the capture to end. |
| UX-CAP-22 | Settings → Capture → *Show a notification after saving or copying* is off (on by default) | A capture that is saved and/or copied shows no “Screenshot captured” tray notification. Failures, recovery prompts and scrolling-capture warnings still notify. A Modifiers “Send to” override does not change this. |

## Touch

A finger is not a mouse: it has no hover, no modifier keys, and it covers what
it points at. These principles apply to every touch interaction. Behavior
follows the input that made each contact, so mouse, pen and keyboard users see
no difference.

| ID | Principle |
| --- | --- |
| UX-T1 | The finger is not a mouse. There is no tablet mode; each contact is handled as what it is. |
| UX-T2 | See it before committing. What hover shows a mouse, touch shows as a selection that waits for confirmation. |
| UX-T3 | No dead ends. A flow started by touch can be finished and cancelled by touch. |
| UX-T4 | Imprecise contact, precise result. Coarse targets first, then a way to adjust to the pixel. |
| UX-T5 | Never under the finger. Labels, the magnifier and buttons stay clear of the hand. |
| UX-T6 | Standard gestures only: tap selects, hold opens a menu, two fingers pan and zoom. |
| UX-T7 | Ambiguity does nothing. A wobbly tap is a tap; a second finger never leaves a stray mark. |
| UX-T8 | Targets are at least 40 × 40 logical pixels; confirm and cancel are 48 high. |
| UX-T9 | Layout never shifts mid-use (UX-G-07). |

| ID | Given / When | Then |
| --- | --- | --- |
| UX-TCH-01 | Universal capture, a finger taps (rolling less than 12 logical px) | The window under it, or the monitor if there is none, is shown undimmed with its title and a bar of buttons: Cancel, More, Capture. Nothing is captured until **Capture**, a second tap on the same window, or `Enter`. |
| UX-TCH-02 | A finger drags 12 px or more | An area is drawn. Lifting keeps it on screen with eight handles and its size. Dragging a handle (within 20 px) or the inside adjusts it; the edge keeps its distance from the finger. Dragging elsewhere draws a new area; one thinner than 3 px is ignored. |
| UX-TCH-03 | A finger holds still, a second finger lands, or Windows takes the contact away | Nothing is captured or cancelled, and the selection does not change. |
| UX-TCH-04 | Any touch has ended | **Cancel** is on screen, with or without a selection, and works like `Esc`. The buttons sit below the selection, else above, else inside it, always on the monitor touched. Sliding off a button before lifting presses nothing. |
| UX-TCH-05 | **More** is tapped | The distinct actions of Settings → Modifiers replace the buttons in the same kind of row, on the same side of the selection, with **Back** first. On a narrow monitor the row wraps. For a drawn area only the "Send to" choices are listed. |
| UX-TCH-06 | A finger is drawing or resizing | The magnifier (if on) and the size show in one corner of the monitor, for the point being placed rather than the point touched. The drag's start decides which: upper left for a new area; the opposite corner for a corner handle; for an edge, upper left (right and bottom edges), upper right (left edge) or lower left (top edge). Only while the finger is within 72 logical px of them, or a corner of the area that moves with the drag is under them, they show in the opposite corner, or if that is no better, in the first clear one of upper left, upper right, lower left, lower right. |
| UX-TCH-07 | A keyboard or mouse is used after a touch | `Enter` confirms, `Esc` cancels, and the buttons take clicks. Moving the mouse leaves the selection alone; pressing it elsewhere starts over with the mouse. |
| UX-TCH-08 | The scrolling chooser is tapped | The point is marked, with **Cancel**, **From here** and **From top**. While a scrolling capture started by touch runs, a floating **Stop and keep** button acts like `Esc`. It sits in the corner far from the panel and never appears in the image; where Windows cannot hide it from captures (before Windows 10 2004) it is not shown. |
| UX-TCH-09 | Editor, one finger on the image | It acts with the current tool like the left button: tap to click, drag to draw or move, double-tap to edit text. The tool sees nothing until the finger lifts or moves 12 px. A tool that only takes clicks (Counter) ignores a drag. |
| UX-TCH-10 | Editor, two fingers | Moving them pans. Spreading or closing them by 24 px or more zooms, keeping the image point between them there. Nothing is drawn; an unfinished shape is abandoned. The finger left behind when one lifts does nothing. |
| UX-TCH-11 | Editor, a finger holds still and lifts | The menu of UX-NAV-07 opens with rows about 40 px high. |
| UX-TCH-12 | Editor, an annotation is selected by touch | Handles are drawn larger and take a finger within 20 px, nearest first. The edge keeps its distance from the finger. The middle third always moves the annotation. The next mouse move restores the usual handles. |
| UX-TCH-13 | Editor, a finger has drawn a crop frame | **Cancel** and **Apply** buttons show beside it, equal to `Esc` and `Enter`. |
| UX-TCH-14 | An editor window opens | Settings → Editor → **Large touch controls** decides its size for as long as it is open: **Automatic** (the default) is large when a capture made by touch opens it, **Always**, **Never**. Large means toolbar buttons, tabs, tab close buttons, fields and menu rows at least 44 px high. A tab moved to a new window keeps the size of the window it left. |
| UX-TCH-15 | The Windows touch keyboard covers the text being typed, after a touch | Within half a second the image rises until the text is above the keyboard; for text too tall to fit, the line being typed is. It returns when the keyboard or the text editor closes, never while a finger is down. |

## Editor: canvas and navigation

| ID | Given / When | Then |
| --- | --- | --- |
| UX-NAV-01 | `Ctrl+wheel` over the canvas | Zooms in/out keeping the image point under the cursor fixed (whenever the scroll range allows; a small image stays centered). Range 10%–1600%. |
| UX-NAV-02 | `Ctrl+=` / `Ctrl+-` / `Ctrl+0` / `Ctrl+Shift+F` | Zoom in / out around the viewport center / 100% / fit. |
| UX-NAV-03 | Wheel / `Shift+wheel` | Scroll vertically / horizontally at the same speed. |
| UX-NAV-04 | Middle-drag, or hold `Space` and left-drag | Pans the view. |
| UX-NAV-05 | Status bar | Shows image size `W × H`, zoom % between zoom out and zoom in buttons, cursor position in image pixels, and the current tool's one-line hint. |
| UX-NAV-06 | Image has transparency | A checkerboard shows through transparent pixels on screen; exports keep the transparency. |
| UX-NAV-07 | Right-click the image, or the menu key | On an annotation, it is selected and a menu offers Edit text (if it holds text), Copy, Delete, and restacking. Elsewhere the menu offers Paste, Select all, and zoom to fit. An annotation already in the selection keeps the whole selection. The menu key opens the menu for the selection. |
| UX-NAV-08 | Touchpad, two fingers on the image | It moves as in a Chromium browser. Moving them pans in any direction, pixel for pixel, and a flick glides to a stop. Spreading or closing them zooms continuously, keeping the image point under the cursor there. A gesture that has begun to zoom does not pan. With `Ctrl` or `Shift` held, two fingers act like the wheel. |
| UX-NAV-07 | Any zoom level | Text in the image looks even. Whole-number screen scales (100%, 200%, …) and scales of 300% and up show hard pixel edges; other scales are smoothed, and zoomed-out views average pixels instead of dropping them. Screen scaling counts: 100% zoom on a 150% display is smoothed. |

## Editor: tools

All drawing tools: drag to create; the new annotation is selected on release
so it can be adjusted immediately; the tool stays active for the next mark.

| ID | Given / When | Then |
| --- | --- | --- |
| UX-TL-01 | Tool shortcuts `V C R E L A T N H O F` | Select, Crop, Rectangle, Ellipse, Line, Arrow, Text, Counter, Highlight, Obfuscate, Freehand become active and the toolbar shows which. |
| UX-TL-02 | Rectangle / Ellipse drag, `Shift` held | A square / circle. Rectangle corners are sharp (miter joins) at every stroke width. |
| UX-TL-03 | Line / Arrow drag, `Shift` held | Angle snaps to 45° steps, during creation and when dragging an endpoint later. |
| UX-TL-04 | Arrow at any width | The head is a pointed triangle sized proportionally to the width; the shaft never covers the tip. |
| UX-TL-05 | Text: click | A text box opens for typing at the click point (a click outside the image starts at the nearest image edge) with the current font and stroke color, on a white background by default. The box auto-fits: it grows and shrinks with the text and its font. `Backspace`/`Delete` edit characters. `Esc` or clicking elsewhere commits; empty text is discarded. Double-click existing text to edit it. |
| UX-TL-06 | Counter: click | A filled circle with the next number. Next number = last placed/edited value + 1; if that value is not a number, start at 1. |
| UX-TL-07 | Counter: double-click an existing counter | An inline editor opens to change its label (any text). Other counters are unaffected. |
| UX-TL-08 | Highlight drag | A yellow, 50%-opacity rectangle that multiplies with the image (text underneath stays readable). |
| UX-TL-09 | Obfuscate drag | The region is pixelated from the image beneath it; a dashed border shows while dragging and while selected. Moving, resizing, or cropping keeps pixelating whatever image is beneath. Exported pixels inside the region never contain the original detail. |
| UX-TL-10 | Freehand drag | A smooth stroke following the cursor. |
| UX-TL-11 | Crop drag | A crop frame appears with the outside dimmed; the frame is clamped to the image. `Enter` or double-click applies; `Esc` cancels. Crop is non-destructive: undo restores the full image and every annotation at its exact original position. |
| UX-TL-12 | Drag shorter than 3 px with a shape tool | Nothing is created. |
| UX-TL-13 | Draw a rectangle or ellipse; or double-click inside one (even a hollow one); or press `Enter`/`F2` with one selected | An editor opens inside the shape (automatically right after drawing, with a "Type a label" hint); typed text is centered, wraps to the shape's width, and uses its line color and font. `Esc` or clicking elsewhere commits; clearing the text removes the label. One undo step. |
| UX-TL-14 | Text: drag | A fixed-size text box of the dragged size, clamped to the image, opens for typing with no placeholder hint; text wraps inside it. `Esc` or clicking elsewhere finishes typing and keeps the box, even when empty. Dragging a handle of selected text also fixes its size. With fixed text selected, the style bar offers horizontal (left, center, right) and vertical (top, middle, bottom) alignment, and **Auto-fit** sizes the box back to its text. |
| UX-TL-15 | Text outline and shadows | Text boxes take an outline color (none by default) and width. Text boxes and rectangles have a **Shadow** toggle that draws a soft drop shadow below and to the right; text with no background or outline shadows its letters. |
| UX-TL-16 | While typing text or a box label, select words and press `Ctrl+B` / `Ctrl+I` / `Ctrl+U`, or the style bar's **B** / **I** / **U** | Only the selected words become bold / italic / underlined (pressing again removes it); with nothing selected the key switches the format for what is typed next. The bar's buttons show the format of the selection or caret while typing. With an annotation selected and no editor open, the buttons format all of its text and clear that format's per-word overrides (other per-word formats stay). Formatting survives editing, copy/paste, undo, and export. |
| UX-TL-17 | Change the font size with a counter selected | The number and its circle grow or shrink in proportion, around the same center, as one undo step per change. New counters use the new size. |

## Editor: selection and manipulation

| ID | Given / When | Then |
| --- | --- | --- |
| UX-SEL-01 | Click an annotation with Select | It is selected and shows handles; the style bar shows its style. |
| UX-SEL-02 | Drag on empty canvas with Select | A rubber band selects every annotation it intersects. `Shift+click` toggles membership. `Ctrl+A` selects all. |
| UX-SEL-03 | Drag a selected annotation | All selected annotations move together; one undo step. |
| UX-SEL-04 | Drag a handle | Rect-like shapes resize from that edge/corner; line/arrow endpoints move independently; counters keep a 1:1 aspect. Hovering a handle shows the matching resize cursor. |
| UX-SEL-05 | Arrow keys with a selection | Nudge 1 px (10 px with `Ctrl`). Consecutive nudges of the same selection coalesce into one undo step. |
| UX-SEL-06 | `Delete` / `Backspace` with a selection (not editing text) | Selected annotations are removed (undoable). |
| UX-SEL-12 | Choose a tool, or select something | The style bar shows only the options that apply, as icons without text labels; each says what it sets in a tooltip. With the Select tool and nothing selected it is empty. Color menus list colors by name. |
| UX-SEL-07 | Change stroke/fill/width/font with a selection | The selected annotations change (one undo step) and the value becomes the default for new annotations. With no selection, only the default changes. |
| UX-SEL-08 | `Ctrl+C` then `Ctrl+V` with a selection | Copies of the annotations appear offset by 10 px and become the selection. Works between editor windows. |
| UX-SEL-09 | `Esc` | Steps down the [Keyboard model](#keyboard-model): finish typing → abandon the gesture or crop frame → leave a drawing tool for Select and clear the selection together → in Select, clear the selection. An open `»` panel closes first, and focus in the style bar is returned to the canvas first. With focus anywhere else, such as on a tab, the same press returns focus and steps down. |
| UX-SEL-10 | `Ctrl+]` / `Ctrl+[`, or Edit → Bring forward / Send backward; `Ctrl+Shift+]` / `Ctrl+Shift+[`, or Edit → Bring to front / Send to back | The selection moves one step up or down the stack, or all the way to the top or bottom; selected annotations keep their order relative to each other. One undo step; at the end of the stack nothing changes and no step is added. |
| UX-SEL-11 | Change a tool's color, fill, width, or font (directly or via a selected item) | The choice is remembered for that tool and used by every later editor, including after restarting. Changing editor defaults in Settings resets the remembered choices. |

## Editor: image

| ID | Given / When | Then |
| --- | --- | --- |
| UX-IMG-01 | `Ctrl+R` / `Ctrl+Shift+R`, or Image → Rotate right / left | The image turns a quarter turn; every annotation and the crop turn with it, text stays upright, the selection is kept, and an open label editor is committed first. The canvas shows the new pixels immediately and the status bar shows the new size. One undo step restores the exact previous state. |
| UX-IMG-02 | `Ctrl+Shift+H` / `Ctrl+Shift+V`, Image → Flip, or the toolbar's Image button | The image mirrors with annotations (arrowheads stay at their ends). The toolbar Image button opens a menu listing rotate, flip, and resize with their shortcuts in one click. |
| UX-IMG-03 | `Ctrl+Alt+I` or Image → Resize… | A dialog opens at the visible (cropped) size with the width selected. Width, height, and percent stay in step while "Keep aspect ratio" is ticked (the default); unticking lets the sides differ, and ticking again re-links the height. OK scales the visible area to exactly that size, scaling stroke widths, fonts, and counters with it; Cancel, or OK with the size unchanged, does nothing. |

## Delivery

| ID | Given / When | Then |
| --- | --- | --- |
| UX-OUT-01 | `Ctrl+Shift+C`, the toolbar "Copy image" button, or `Ctrl+C` with nothing selected | The flattened, cropped image is on the clipboard; status bar confirms. |
| UX-OUT-02 | `Ctrl+S` on a never-saved document | Saves to the default directory with the filename pattern (no dialog); the title and status bar show the path. Subsequent `Ctrl+S` overwrites that file. The default pattern `{date}_{time}_{title}` names a window capture after its window (title cut to 80 characters, Windows-forbidden characters replaced); a pattern without spaces yields a name without spaces (title whitespace becomes `_`, collisions add `_2`); repeating a clicked-window capture keeps that title. Settings still holding an earlier default (`Screenshot {date} {time}` or `{date} {time} {title}`) are moved to the new default. `{date}` and `{time}` are when the screenshot was captured, not when it is saved; an image opened from a file uses the file's modified time, and any other image the time it opened. The default folder is `Pictures\Screenshots`; settings still holding the pre-1.2 default `Pictures\VerdiClip` move to it (files already saved there stay). |
| UX-OUT-03 | `Ctrl+Shift+S` | Save As dialog in the last-used directory, format chosen by extension (PNG, JPG, BMP, GIF, TIFF, WEBP). |
| UX-OUT-04 | Save fails (permission, disk) | A message box explains the failure and the editor stays open with the work intact. |
| UX-OUT-05 | `Ctrl+P` | Print dialog; the image is scaled to fit the page, centered, orientation chosen by aspect. |
| UX-OUT-06 | `Ctrl+O` or drop an image file on an editor | Opens the image in a new editor. |
| UX-OUT-07 | `Enter` in the editor with Select active and no selection | Copies the image to the clipboard and closes the editor (the "quick path"). With one rectangle, ellipse, text, or counter selected, `Enter` edits its text instead (UX-TL-13). |

## Tray and settings

| ID | Given / When | Then |
| --- | --- | --- |
| UX-TRY-01 | App starts | A tray icon appears within 2 s; a second launch shows a notification in the running instance instead of starting another. |
| UX-TRY-02 | Left-click / double-click tray icon | A click starts a universal capture once the double-click interval passes; a double-click opens the screenshots folder instead and starts no capture. |
| UX-TRY-03 | Right-click tray icon | Menu: capture actions (with hotkeys), New editor window (UX-TAB-08), Open Image…, Open screenshots folder (the save folder, created if missing; a failure is a warning), Settings…, Check for updates (UX-TRY-11), About, Exit. |
| UX-TRY-04 | Settings saved, or open | While Settings is open, captures work per UX-G-10. A sidebar lists the tabs General, Hotkeys, Modifiers, Capture, Output, Editor, and `Up` / `Down` move through them; each groups its options in cards. A page taller than the screen scrolls, and the wheel never changes a field it passes over. Options that need explaining carry a tooltip, and the file-name field's lists every variable. Hotkey fields show "Valid" for a valid combination, "Off" when disabled, or a validation error. Invalid or duplicate combinations disable OK; cancelling recording restores the prior text and validation state. Once saved, hotkeys re-register immediately and menu labels update; conflicts reported per UX-CAP-10. Every visible setting changes behavior. Run-at-login is a "VerdiClip" shortcut with the app icon in the user's Startup folder, so Settings → Apps → Startup and Task Manager list it by name and icon (it replaces the pre-0.5 Run-key value, which is removed). Run-at-login, Open with, and the Start menu entry, when on, are also rewritten at every launch so they follow a moved install and repair lost entries — except that a launch never takes over a Startup or Start menu shortcut, or the Open with registration, that starts a different install (another environment folder) which still exists (such as running a second checkout for testing), and neither does saving unrelated settings; turning the setting on points it at the running install. |
| UX-TRY-05 | Ctrl+C in the launching terminal / Exit | App quits within 1 s; open editors with undelivered work prompt per UX-G-06 (Exit only). |
| UX-TRY-06 | `Ctrl+,` or File → Settings… in an editor | Opens the same Settings dialog as the tray. |
| UX-TRY-07 | Settings → General → Open with / default app | "Show VerdiClip in Open with" registers VerdiClip for PNG, JPEG, BMP, GIF, TIFF, and WebP under the current user (no admin prompt), so Explorer's "Open with" lists it by name and icon; opening a file there opens it in an editor of the running instance. Unchecking removes only VerdiClip's entries. "Make VerdiClip the default image app…" turns that on, opens VerdiClip's page under Settings > Default apps, and shows a guide: the clicks Windows needs (each file type, choose VerdiClip, Set default), one row per type that ticks itself off within a second of the user's choice, and a button to reopen Settings. Windows does not let apps set their own default or offer a set-all button for image types. |
| UX-TRY-08 | Settings → General → "Show VerdiClip in the Start menu" | On by default: a "VerdiClip" shortcut with the app icon in the user's Start menu Programs folder, so searching Start for VerdiClip starts it (or notifies the running instance per UX-TRY-01). Unchecking removes only that shortcut. |
| UX-TRY-09 | Settings → Hotkeys → Record | Each hotkey can be typed or recorded: Record captures the next combination pressed, kept when its key comes back up (modifiers preview while held). Every key Windows hotkeys accept records, including PrtSc (even when the Snipping Tool or another app owns it), numpad keys (as Num 0–9, Num Multiply, and so on, distinct from the top-row digits), punctuation, and the Menu key; Esc alone cancels and keeps the old value, and a key Windows can't register (volume and media keys, Fn) asks for another. While recording, every key on the PC goes to the field, not to Windows or other apps, so VerdiClip's own hotkeys, the Snipping Tool and Win-key shortcuts stay quiet (Ctrl+Alt+Del and Win+L can't be held back); the keyboard is released when recording ends, is cancelled, Settings closes, switches tab or loses focus, or after 20 s without a key. |
| UX-TRY-10 | Help menu in an editor (last on the menu bar, after Tools) | Documentation (`F1`) opens the project's documentation on GitHub in the browser; About VerdiClip opens the same About box as the tray, over that editor, with a link to the documentation. |
| UX-TRY-11 | Tray → Check for updates, or automatically (a minute after start, then every 6 hours) while Settings → General → "Check for updates automatically" is on (the default) | VerdiClip asks PyPI for the latest release. A check from the menu immediately opens a non-blocking status window and disables the menu entry as “Checking for updates…”. Repeated requests share the in-flight check, with a 15-second overall deadline. The result stays in that window until dismissed, and the entry is enabled again after success or failure so checking can be retried. Source builds with an unidentified version and development/prerelease versions that cannot be compared with stable releases explicitly say the check is unavailable and advise updating the source manually; they never claim to be up to date. Numeric-version repository checkouts check stable PyPI releases normally. A check from the menu always answers: "up to date" with both versions, "Update available" with Install now and Later buttons in the same window (Install now, or clicking the balloon, installs it per UX-TRY-12; Later only closes the window and keeps the tray's Install entry), or why the check failed. Automatic checks say nothing unless they find a newer release, and offer each release once. Once a newer release is known, the menu entry reads "Install VerdiClip X…". |
| UX-TRY-12 | Installing an update: Install VerdiClip X… in the tray, Install now in the check window, the "Update available" balloon, or automatically when "Install updates automatically when no image is open" is on (the default; greyed out while checking is off) | An automatic install waits until no editor or capture is open (it goes ahead when the last editor closes, unless checking or installing was turned off meanwhile); a manual one closes editors first, each asking per UX-G-06, and Cancel stops the update. VerdiClip exits, a helper on the base Python installs the release the way VerdiClip was installed — a git checkout on `main` with no local changes to tracked files: `git pull --ff-only` then `uv sync`; `uv tool install`: `uv tool upgrade`; pip or uv pip: an upgrade in that environment; uvx: fetch the release into uv's cache, then start it (or the old version if that fails) — and starts VerdiClip again through the same console-less command. The restarted app says "Updated from A to B", or why it failed and where the log is, once. An install that can't update itself (a checkout on another branch or with local changes, git or uv missing, an install it can't identify) says why, once per release when automatic, and keeps running. A release whose automatic update failed isn't retried automatically; it is offered instead. |
| UX-TRY-13 | `verdiclip ctl status`, `list`, `get`, `render`; Settings → General → "Let the verdiclip ctl command capture and edit images" (on by default) | While on, programs running as the same Windows user can read every image open in any editor window or tab through a per-user control pipe, unsaved edits included: `list` names each document with its window, tab and whether it is the active one (the shown tab of the most recently used window); `get` returns its annotations, crop, selection and state; `render` writes a PNG identical to what Save would write (optionally a region, downscaled to 1568 px by default, with a grid labelled in image coordinates), or with `--base` the whole image beneath the annotations and crop, and says where. While the user is typing into an image's inline editor or dragging in it, `get` and `render` for it answer busy (exit 6) rather than return a change the document doesn't hold yet. Commands print JSON and exit 0 ok, 1 failed, 2 bad usage, 3 not running or turned off, 5 not found, 6 busy. Turning the setting off refuses every request with a message pointing at Settings. Reading never changes a document, its undo history, or its unsaved state. |
| UX-TRY-14 | `verdiclip ctl apply`, `history`, `undo`, `redo`, `select` | `apply` takes a JSON array of operations (add, update, delete, restack, crop, rotate, flip, resize) and checks every one against a copy first: if any fails, nothing changes and the error names the operation. Otherwise the whole batch is one undo step named "CLI: <label>" (or a summary of the operations) in the editor's Edit menu, and the canvas shows the result at once. Added annotations take the tool's current style unless fields are given. `--expect-state` refuses (exit 4) when the image changed since the tool read it. `history` lists undo and redo steps with their states, marking steps made through the CLI; `undo` and `redo` take `--steps` or `--to STATE`, and `--only-cli` refuses (exit 4) rather than undo a step made in the editor. `select` sets the editor's selection. While the user is typing or dragging in the image, every edit answers busy (exit 6) and changes nothing. |
| UX-TRY-15 | `verdiclip ctl install-skill --agent claude,codex,agents,copilot [--scope user\|project] [--dir PATH]` | Works whether or not VerdiClip is running. Writes the skill shipped with this version to `verdiclip/SKILL.md` in each named agent's skills folder (user scope by default: `~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`, `~/.copilot/skills`; project scope uses the current folder, `.github/skills` for Copilot), replacing an older copy, and prints each path and whether it replaced one. No agent, an unknown agent, or `--dir` with several agents is a usage error (exit 2); a folder that can't be written exits 1. |
| UX-TRY-16 | `verdiclip ctl open PATH`, `save [--path FILE]`, `copy`; the `set_image` operation of `apply` | `open` opens the image in a new tab exactly as Open Image… does and returns its summary; a missing file exits 5, a file that isn't an image exits 1. `save` writes what the editor's Save writes, to `--path` (format from its extension) or else the image's own file or the next automatic name in the save folder, and the tab then shows saved. `copy` puts the same image on the clipboard and counts as delivered, like the editor's Copy. Both answer busy (exit 6) while the user types or drags, refuse (exit 4) on a stale `--expect-state`, and leave the image unsaved when the write fails (exit 1). `set_image` replaces the pixels beneath the annotations with an image file as one undo step; the crop stays when the size matches and becomes the whole new image otherwise. Relative paths are resolved against the command's working folder. |
| UX-TRY-17 | `verdiclip ctl capture universal\|region\|window\|fullscreen\|scrolling`, `targets` | Each capture opens in a new tab like a hotkey capture (honouring New tab / New window) but skips the after-capture save and copy; `-o FILE` and `--copy` deliver it too, and the reply is the new tab's summary with `saved`, `copied` and `warning`. `region --region X,Y,W,H`, `fullscreen [--monitor N \| --all]` and the active window answer at once; `window --title/--handle/--at` brings that window to the front first and warns when Windows refuses. `universal --interactive` shows the Universal capture overlay and `scrolling --interactive` (no target) shows the chooser; without `--interactive` both are usage errors (exit 2) naming the wait; the answer waits for the user, and Esc answers cancelled (exit 7). `scrolling --at X,Y [--from here]` or `--title` starts at once; its result, Esc-stop note or failure is the answer, with no failure dialog. Another capture in progress answers busy (exit 6). `targets` lists monitors (numbered from 1) and visible windows with handles and physical bounds. |
| UX-TRY-18 | `verdiclip ctl close [--discard]`, `export --path FILE`; Settings → General → Install AI agent skill… | `close` closes the tab without the unsaved-changes prompt; an image not saved or copied since its last change exits 4 unless `--discard`; a tab that is saving or moving answers busy; the window closes with its last tab unless kept open (UX-TAB-07). `export` writes the flattened image to a file and counts as delivered, while the image keeps its own file for Save. The Settings button opens a dialog to pick agents (Claude Code checked) and all projects or one existing project folder, then lists each skill file written or why it failed. `verdiclip ctl --help` and `COMMAND --help` hold the usage reference; the skill points to them. |

---

## Manual checklist

These are ad hoc physical-machine checks for exceptional, critical gaps, not a
mandatory suite before every release. Follow the
[release qualification policy](../releasing.md#before-merging-a-release-pull-request)
to select relevant cases. Automated CI is the primary verification path; a hosted
native desktop test is not the same as a physical-key or real mixed-monitor test.

Automation cannot press the physical `PrtSc` key or attach a second physical
monitor at a different DPI. When changed behavior or an unresolved regression
makes that gap critical, check the relevant cases by hand on Windows 11 and record
what ran, what passed and what remains unverified:

- [ ] `PrtSc`, `Ctrl+PrtSc`, `Alt+PrtSc`, `Shift+PrtSc` each trigger only their own action, and Windows' Snipping Tool does not also open (or the conflict notification appears if Windows owns `PrtSc`).
- [ ] Two monitors at 100% and 150% scaling: overlay covers both, selection on each yields physical-resolution pixels matching what was on screen.
- [ ] Monitor positioned left of / above the primary (negative coordinates).
- [ ] Window hover highlight on a maximized window, a snapped window, and a window partly off-screen.
- [ ] Clipboard paste into Paint, Word, Slack, and a browser.
- [ ] Print preview to "Microsoft Print to PDF".
- [ ] Settings → General → Image files: VerdiClip appears in Explorer's "Open with" for a `.png` with its name and icon, opens the file in the running instance, and "Make default…" lands on VerdiClip's Default apps page.
- [ ] Settings → General → "Start VerdiClip when I sign in": Settings → Apps → Startup lists "VerdiClip" with its icon, and it starts after signing out and in. Searching Start for "VerdiClip" finds the Start menu entry and launches it.
- [ ] Updates, from a checkout one release behind on `main`: Tray → Check for updates offers the release; installing it quits, pulls, syncs, and restarts without a console window, then says "Updated from A to B". The Start menu and Startup shortcuts still start it.
- [ ] Universal capture modifiers with physical keys: `Ctrl`+click a web page scrolls from here, `Ctrl+Alt`+click from the top, `Alt`+drag copies without opening the editor, `Shift`+click saves only. The overlay label names the held action.
- [ ] Touch through Windows, no touchscreen needed: `tests/ux/test_touch_native.py` passes (its docstring says how to run it).
- [ ] Touchpad, editor: two fingers pan up, sideways and diagonally without steps, and a flick glides; a pinch zooms without steps at the cursor; both feel like the same gesture in Edge or Chrome. `Ctrl` and a mouse wheel zoom 25% a notch.
- [ ] Touchscreen, editor: draw, tap, and resize with one finger; pan and pinch with two (nothing is drawn, zoom follows the fingers); with the touch keyboard open, text near the bottom rises above it; hold on an annotation and pick Delete; crop with the on-screen buttons; edit text by double-tapping.
- [ ] Touchscreen, no keyboard: tap a window and Capture it; drag an area, adjust it by a handle, Capture; hold on the overlay (nothing cancels); Cancel. After Cancel and Capture, nothing beneath the overlay was clicked. Scrolling capture started by touch shows **Stop and keep**, which is absent from the image.
- [ ] Scrolling capture on real apps (Edge page, Explorer folder, Windows Settings page): sticky header once, no repeated or missing rows, panel restored; `Esc` mid-capture keeps the frames so far.
- [ ] Tabs: three captures open as tabs; drag one out to a new window and back; close a window with unsaved tabs and Cancel keeps all of them.
- [ ] `verdiclip ctl capture window --title <app>` brings that window forward and captures it; `ctl capture universal --interactive` shows the overlay focused.
- [ ] Settings → General → Theme: Light, Dark, and Match Windows each restyle open editors (menus, toolbars, tool icons) without restarting; after switching Light → Dark, reopen Settings and confirm checked boxes are clearly visible.
