# Control Panel

English \| [日本語](CONTROL_PANEL_FEATURE.ja.md)

The control panel is a second window of touch controls for the file manager.
The two panes keep their screen, and the control panel holds what a finger
needs: where each pane is, the common operations as buttons, a keyboard, and
the background jobs and the log.

It is made for touch devices, above all handhelds with two screens, where the
panes stay on the top screen and the control panel takes the bottom one. On a
single touch screen it sits under the panes. On the desktop it is a window of
its own, which you can turn on to try it.

## When it opens

`CONTROL_PANEL` in the [configuration](CONFIGURATION_FEATURE.md) decides:

```python
class Config:
    CONTROL_PANEL = 'auto'   # the default
```

- **`'auto'`** — it opens where the screen takes touch and XeFM can open a
  second window. On the desktop and in a terminal it stays closed.
- **`True`** — it always opens, where a second window can be opened at all
  (the desktop app on macOS and Windows).
- **`False`** — it never opens.

The setting is read at start.

## Pages

Swipe left or right to turn the page, or tap a page's name along the top. The
dots along the bottom show which page is showing.

**Navigate** — the two panes side by side, as they stand above: the folder each
one shows (the active pane's in the accent color), the item under its cursor,
and how many items are selected. Tap the other pane's column to make it the
active one. Below them: **↑ Up**, **↓ Down**, **Open**, **Parent**, **Select**
(toggle the item and move down) and **Switch Pane**.

**Operate** — **Copy** and **Move** (to the other pane), **Rename**, **Delete**,
**New Folder**, **View**, **Edit**, **Terminal** and **Jobs**.

**Activity** — the [background jobs](BACKGROUND_JOBS_FEATURE.md) that are
running (tap one to open the jobs list), and under them the log. A dot after
the page's name means an error or a warning arrived since you last looked.

**Keyboard** — XeFM's own keyboard, typing into whatever has focus in the main
window: a rename, a search, the terminal. It comes up by itself while something
there takes typed text, and goes back to the page you were on when it stops.
**Shift**, **Ctrl** and **Alt** apply to the next key only.

## On a single screen

With one touch screen, the control panel sits under the panes, folded to a
single row: **Copy**, **Move**, **Terminal**, **Commands** (the command
palette) and **▲ More**. **▲ More** opens it up to every page, and **▼** at the
right end of the page names folds it again. It opens up by itself while you
type - the keyboard needs the room - and folds back when you are done. A page
key opens it up too.

## What moves to the control panel

While the control panel is open, the main window keeps the panes and gives the
rest to it:

- The **log** is on the Activity page. An error or a warning also shows on the
  main window's status line for a few seconds.
- The **menu bar** is gone; its commands are the control panel's buttons and the
  [command palette](COMMAND_PALETTE_FEATURE.md).
- The status line no longer lists keys; it still shows running jobs.

Each button runs the same action as its key: **Copy** is `copy_files`, **Delete**
is `delete_files`, and so on, so a button acts on the selection when there is
one, asks what the key asks, and follows your configuration. The keys for each
action are listed in [Keymap Presets](KEYMAP_PRESETS_FEATURE.md).
