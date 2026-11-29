# Control Panel

English \| [日本語](CONTROL_PANEL_FEATURE.ja.md)

The control panel is a second window of touch controls for the file manager.
The two panes keep their screen, and the control panel holds what a finger
needs: where each pane is, the common operations as buttons, and the
background jobs.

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

**Jobs** — the [background jobs](BACKGROUND_JOBS_FEATURE.md) that are running.
Tap one to open the jobs list.

Each button runs the same action as its key: **Copy** is `copy_files`, **Delete**
is `delete_files`, and so on, so a button acts on the selection when there is
one, asks what the key asks, and follows your configuration. The keys for each
action are listed in [Keymap Presets](KEYMAP_PRESETS_FEATURE.md).
