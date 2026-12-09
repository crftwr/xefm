# Control Panel

English \| [日本語](CONTROL_PANEL_FEATURE.ja.md)

The control panel is a second window of touch controls for the file manager.
The two panes keep their screen, and the control panel holds what a finger
needs: the menu bar and a keyboard.

It is made for touch devices, above all handhelds with two screens, where the
panes stay on the top screen and the control panel takes the bottom one. On a
single touch screen it is the keyboard alone, under the panes when you ask for
it. On the desktop it is a window of its own, which you can turn on to try it.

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

## What it shows

From the top: the menu bar, the keyboard, and the status bar. It is the same
whatever is on the main screen - the panes, the Activity tab, a terminal or
an AI agent.

The window's tabs - the file manager, the [Activity tab](#the-activity-tab)
and each session (a shell, a program, an AI agent) - stay at the top of the
main screen. On a gamepad, L1 and R1 pressed on their own step through them.

**The menu bar** — **File**, **Edit**, **Go**, **Select**, **View**,
**Tools** and **Help**, each with an icon beside its name: the same bar as on
[one screen](#one-screen-the-keyboard). Tap one and its menu opens on the
panel: tap an item to run it, or tap outside the menu to close it. With a
gamepad or a keyboard, up and down move through the open menu, right and left
open the next or the previous one (or enter and leave a submenu), confirm or
`Enter` runs an item, and cancel, `Esc` or Android's Back closes it. They are
the menu bar's own menus, so they hold everything the desktop's do - the items
your configuration and extensions add included - and an item that does not
apply on the screen showing now is greyed. The menu bar's action, `menu`,
opens the first menu here.

**The keyboard** — XeFM's own, typing into whatever has focus in the main
window: a rename, a search, the terminal. It is laid out like a physical US keyboard, with every symbol key
where you expect it (but `` ` ``, which ends the number row), **Esc**,
**Tab**, **Home**, **End**, **PgUp**, **PgDn**, **Del** and **Backspace**
above the numbers, and the arrows at the bottom right. A key held down
repeats, as on a physical keyboard. **Shift**, **Ctrl** and
**Alt** apply to the next key only; double-tap one to lock it on (a bar shows
under it) and tap it again to release it. **あ** brings up the system's own
keyboard, for kana-kanji conversion and other input methods. While it is up,
XeFM's keyboard shrinks to one row of the keys it seldom has - **Esc**,
**Tab**, **Ctrl**, **Alt** and the arrows - beside **あ**; tap **あ** again to
put the system's keyboard away and bring XeFM's back.

**An AI agent's question** — when an agent asks to do something, what it asks
and its answers as buttons (the same as the dialog's) take the keyboard's
place until you answer.

Each button and menu item runs the same action as its key: **File → Copy to
Other Pane** is `copy_files`, **File → Move to Trash…** is `delete_files`, and
so on, so it acts on the selection when there is one, asks what the key asks,
and follows your configuration. The keys for each
action are listed in [Keymap Presets](KEYMAP_PRESETS_FEATURE.md).

A screen that cannot draw pictures shows the menus' names alone.

## The Activity tab

While the control panel is open, the log is not under the panes: it is on the
**Activity** tab, with the [background tasks](BACKGROUND_TASKS_FEATURE.md) that
are running over it (tap one to open the tasks list). The tab stays beside the
file manager's and cannot be closed. While another tab is showing, an error or
a warning shows on the status line for a few seconds and marks the tab with
**⚠** until you look - red for an error, orange for a warning; the mark keeps
the red while an error waits unseen. A job running marks the tab with **…**.

On the Activity tab the keys act on the log and the window, never on the
panes behind it: the arrows, Page Up and Page Down scroll the log, and the
keys for the window's tabs, the menu bar and the command palette work as
anywhere. The command palette offers only what works there.

The Activity tab is not only for touch devices: `LOG_PLACEMENT` in the
[configuration](CONFIGURATION_FEATURE.md) puts the log on it on the desktop
and in a terminal too.

```python
class Config:
    LOG_PLACEMENT = 'auto'   # the default
```

- **`'auto'`** — on the Activity tab while the control panel is open, else
  under the panes.
- **`'tab'`** — always on the Activity tab, so the panes have the window to
  themselves.
- **`'pane'`** — always under the panes.

## One screen: the keyboard

On a single touch screen (a phone, a tablet) the screen is the panes' and the
controls' both, so it is laid out as any app is: the menu bar and the tabs
stay at the top, and the control panel is the keyboard alone, under the panes.
The menu bar is taller there, and each menu has an icon beside its name, for
a finger to find.

The keyboard is out of sight until you need it. The keyboard button at the
right end of the status bar shows it and puts it away, in a viewer too. It also comes up by
itself when something starts taking typed text, and goes away when that
stops, and an AI agent's question waiting on an answer comes up in its place.
When a physical keyboard is attached it steps out of the way; the keyboard
button brings it back.

Held sideways the screen is short, so the keyboard's top row - Esc, Tab, Home,
End on the left, Backspace, Del, PgUp, PgDn on the right - runs down its two
sides beside the other rows, and the keyboard is a row lower. Upright it is a
row of its own again. The keyboard is filled with the color the theme's
animated background has on the whole, so it looks of a piece with the panes.

## What moves to the control panel

While the control panel is open on a screen of its own (two screens, or the
desktop), the main window keeps the panes, and:

- the **menu bar** is at the panel's top (and every command is in the
  [command palette](COMMAND_PALETTE_FEATURE.md) too);
- the **tabs** stay at the top of the main window;
- the **log** is on the Activity tab (unless `LOG_PLACEMENT = 'pane'`);
- the **status bar** is at the panel's bottom - the file manager's, a
  session's, and a full-window viewer's while one is open, which then has no
  bar of its own. It says where you are - the screen and its folder - rather
  than listing keys, while no physical keyboard is attached. On a touch
  screen it is a row of buttons instead
  ([XeFM Pocket](XEFM_POCKET_FEATURE.md#the-status-bar)).

## SSH

What a terminal needs for SSH is on the **Tools** menu: **SSH Session…**
(`ssh_session`) opens `ssh` to a host in `~/.ssh/config` in a session of its
own, and **Tools → Advanced → SSH Public Key…** (`show_ssh_key`) shows your
public key - making one first if there is none - and puts it on the clipboard,
to add to a server's `~/.ssh/authorized_keys`.
