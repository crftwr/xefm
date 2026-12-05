# Control Panel

English \| [日本語](CONTROL_PANEL_FEATURE.ja.md)

The control panel is a second window of touch controls for the file manager.
The two panes keep their screen, and the control panel holds what a finger
needs: the menu bar's menus as buttons, a keyboard, and the background jobs
and the log.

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

## Buttons

Each button shows an icon over its name (beside it on a short button, as on
the folded row). A screen that cannot draw pictures shows the name alone.

## The window's tabs

Along the top: the file manager and each session (a shell, a program, an AI
agent), the one on screen highlighted. Tap one to show it on the main screen;
**+** starts a shell. On a gamepad, L1 and R1 pressed on their own step through
them.

## Pages

Under the tabs, the pages for what is on screen. Swipe left or right to turn
the page, or tap a page's name. The dots along the bottom show which page is
showing. Each screen keeps the page you left it on.

The file manager:

**Controls** — the menu bar's menus along the top, and the keyboard under
them. The menus, **File**, **Edit**, **Go**, **Select**, **View**, **Tools**
and **Help**, are one row of buttons. Tap one and its menu opens on the panel:
tap an item to run it, or tap outside the menu to close it. With a gamepad or
a keyboard, up and down move through the open menu, right and left open the
next or the previous one (or enter and leave a submenu), confirm or `Enter`
runs an item, and cancel, `Esc` or Android's Back closes it. They are the
menu bar's own menus, so they hold everything the desktop's do - the items
your configuration and extensions add included - and an item that does not
apply now is greyed. The menu bar's action, `menu`, opens the whole bar here
as one menu: right opens a menu, left goes back.

The keyboard is XeFM's own, typing into whatever has focus in the main
window: a rename, a search, the terminal. It comes up by itself when something
there starts taking typed text, and goes back to the page you were on when it
stops; over a text field it shows what the field holds. It is laid out like a
physical US keyboard, with every symbol key where you expect it (but `` ` ``,
which ends the number row), **Esc**, **Tab**, **Home**, **End**, **PgUp**,
**PgDn**, **Del** and **Backspace** above the numbers, and the arrows at the
bottom right. **Shift**, **Ctrl** and **Alt** apply to the next key only;
double-tap one to lock it on (a bar shows under it) and tap it again to
release it. **あ** brings up the system's own keyboard, for kana-kanji conversion and other input
methods. While it is up, XeFM's keyboard shrinks to one row of the keys it
seldom has - **Esc**, **Tab**, **Ctrl**, **Alt** and the arrows - beside **あ**;
tap **あ** again to put the system's keyboard away and bring XeFM's back. On the
**Compose** page the system's keyboard types straight into the terminal.

**Activity** — the [background jobs](BACKGROUND_JOBS_FEATURE.md) that are
running (tap one to open the jobs list), and under them the log. A dot after
the page's name means an error or a warning arrived since you last looked. When
a job starts, this page comes forward by itself - unless you are typing.

A terminal: **Keyboard** - the same keyboard, without the menus - first, then **Compose** - build a command on the
keyboard and **Send** it whole (↑ and ↓ bring back the ones sent before) -
**Hosts** - the hosts in `~/.ssh/config` (a tap opens `ssh` to one in a new
session), tmux's common commands, and **SSH Key**, which shows your public key
(making one first if there is none) and puts it on the clipboard - and
**Activity**.

An AI agent: **Approval** - what the agent asks to do, with its answers as
buttons (the same as the dialog's); it comes forward when a question arrives -
then **Keyboard** and **Activity**.

Each button and menu item runs the same action as its key: **File → Copy to
Other Pane** is `copy_files`, **File → Move to Trash…** is `delete_files`, and
so on, so it acts on the selection when there is one, asks what the key asks,
and follows your configuration. The keys for each
action are listed in [Keymap Presets](KEYMAP_PRESETS_FEATURE.md).
