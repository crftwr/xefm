# XeFM Pocket (Android)

English \| [日本語](XEFM_POCKET_FEATURE.ja.md)

XeFM Pocket is XeFM on Android, made for dual-screen gamepad handhelds such
as the AYN Thor and the Retroid Pocket Duo, and usable on a single-screen
phone or tablet too. It is the same XeFM - the panes, the terminal, SFTP,
the AI agents, your `config.py` - with a [control panel](CONTROL_PANEL_FEATURE.md)
for touch and a gamepad's buttons for the keys. "XeFM Pocket" only tells it
apart from the desktop app in these pages: on the device it is called XeFM.

It is a preview. There is no store listing yet: each
[XeFM release](https://github.com/crftwr/xefm/releases) carries the app as
`XeFM-<version>-android.apk` (Android 10 or later). Open it on
the device and allow installing from that source when Android asks; a later
APK installs over it and keeps your settings.

## Two screens

One screen shows what you are working on - the two panes, a terminal, an
agent's conversation, a viewer - under the window's tabs (the file manager,
the Activity tab with the background tasks and the log, and each session; L1
and R1 step through them). The other is the control panel: the menu bar, a
keyboard, and the status bar's buttons at the bottom, a viewer's too while
one is open. At first the panes take the larger screen. Android's status bar
stays along the top of the panes' screen.

**View > Swap Displays** (`swap_displays`) puts the panes on the other
screen and the control panel on the one they left. XeFM always uses both
screens.

XeFM remembers which screen holds the panes. When XeFM goes to the background, both screens go
back to Android, and come back when you return to it.

On one screen and on two, the bars and lists along the screen's edges keep
their content a little in from the glass, as a desktop window's frame does;
their colour still reaches the edge. The top of the panes' screen is left
as it is, under Android's status bar. The room grows and shrinks with the
font size.

## Foldables

On a phone that folds like a book (Galaxy Z Fold, Pixel Fold), XeFM Pocket
follows the hinge. Open flat or closed, the screen is one screen. Half open and
set down on a table with the fold across the screen - the phone on its side, the
lower half flat - it is two: the panes on the upright half and the whole control
panel on the flat half, as on a dual-screen handheld.

## One screen

On a phone or a tablet the screen is laid out as any app is: Android's own
status bar (the clock, notifications, signal and battery) along the top, on
the menu bar's color, then the menu bar and the tabs, the panes under them,
the status bar at the bottom. Android's navigation bar stays hidden, and
comes back for a while on a swipe up from the bottom edge. The
keyboard button at the right end of the status bar shows the control panel's
keyboard under the panes and puts it away - in a viewer too; it also comes up
by itself for typing and goes away after. With a physical keyboard attached
it steps out of the way. Held sideways, the keyboard's top row (Esc, Tab, the
editing keys) runs down its sides instead, so it takes less of the height. See
[Control Panel](CONTROL_PANEL_FEATURE.md#one-screen-the-keyboard).

## The status bar

On a touch screen the status bar at the bottom - the file manager's, a
terminal's, a viewer's - is a row of buttons, taller than on the desktop:
what the keys there do, each with an icon and its name (**copy**, **search**,
**close**). A tap does what the key does. Over the file list the row keeps to
what a finger reaches for often - parent, select (selection mode, under
[Touch](#touch)), copy, move, rename, delete,
new folder, find, then the ways to get somewhere - favorites, history, back,
forward and drives - and **commands** (the command palette, there on every
screen); help and the rest are in the menus, opening is a double tap and
switching panes a tap on the other one. Swipe the row sideways to reach the
buttons the screen is too narrow to show at once. An error or a warning, the
file clipboard and a running job still show there as they do on the desktop.
A dialog's keys along its bottom edge are buttons the same way, with the
keyboard button there while the dialog is open.

After its own buttons, the row over the file list, the Activity screen's and a
terminal's keep up to four more for what you use there from the menus or the
command palette although the row does not hold it - a sort, **Show Hidden
Files**, an external program, an extension's action. The next time, it is one
tap away. A new one takes the place of the one used longest ago, and the others
stay where they are, so a button you know is where you left it. XeFM keeps them
between runs; there is nothing to set up in `config.py`. A viewer's row and a
dialog's keep to what works there.

## The gamepad

The buttons work the same under every keymap preset. Confirm and cancel do
what Enter and Escape do, except that cancel goes up a level in the file
list; the D-pad is the arrows. The rest, and L1 / R1 as modifiers,
are listed in [Keymap Presets](KEYMAP_PRESETS_FEATURE.md#a-gamepad), which
also tells how to hold other buttons as the modifiers (`GAMEPAD_MODIFIERS`,
the triggers for instance). The face
buttons are named by where they sit (south, east, west, north), so a pad with A
on the right works the same way.

## Touch

On either screen: tap to click, drag up or down to scroll (flick to keep it
going) - lists, dialogs and the completion list alike. A button shows that it
is held while your finger is on it, and a touch that turns into a scroll or a
long press runs nothing and closes nothing: a dialog stays open while it is
scrolled.

The path above each pane is a row of places to go: every folder in it but
the one you are in has a faint backing, and a tap on one goes there.

Press and hold opens a context menu where there is one: on a file in the
file list (or on its empty space, for the directory's menu), and in the
terminal, where it copies the selection or pastes. You feel a short vibration
when it opens. Held anywhere else - a button, a tab, a menu item, a dialog -
it does nothing, so a press held too long never clicks by accident; lift
your finger and tap instead.

To mark files by touch, tap **select** on the status bar (or use
**Select > Selection Mode**). While selection mode is on, a tap on a file
marks or unmarks it instead of moving the cursor - a folder too, which then
does not open - and the line under the pane starts with **Selecting**. The
status bar holds the selection's buttons: **done**, **range**, **all**,
**none**, then **copy**, **move**, **delete** and **commands**. To mark a run
of files, mark the first, tap **range**, then tap the last: everything
between them is marked. Press and hold still opens the context menu, which
acts on the marked files. The mode ends with **done** or Back, when you leave
the folder, or when the last mark goes - after a copy, move or delete, for
instance. Ended with **done** or Back, the marks stay.

Everything you tap is at least about 40 dp tall - the file list's rows, the
tabs, the path and the line under each pane, menu items, the rows of a
dialog's list, buttons and checkboxes - so it is the same size under your
finger on every device, whatever its screen or the font size. The file list
shows fewer rows for it. A dialog too tall for the screen gives some of that
height back to fit. On two screens only the controls' screen is laid out so:
the panes' screen is mostly looked at, and keeps its denser rows.

## Typing

The control panel's keyboard types into whatever has focus: a rename, a
search, the terminal. It is laid out like a physical US keyboard, symbols
included, and **あ**
brings up Android's own keyboard for Japanese and other input methods.

## A physical keyboard

XeFM Pocket does not ask for a keymap at launch: touch and the gamepad work
the same under every preset. The first time you attach a physical keyboard,
it asks which [keymap preset](KEYMAP_PRESETS_FEATURE.md) to use, as the
desktop version does at its first launch. If a viewer, a dialog or a
terminal is open at that moment, it asks once you are back on the file list.
While a keyboard is attached, the status bar's buttons name their keys too,
and the menus show each item's key. Without one, the menus show the gamepad
button for an item once a gamepad is in use, and nothing on a touch screen
alone.

Android keeps some keys for itself (the Meta key's shortcuts, switching apps
and input methods), and many tablet keyboards have no function keys or no
`Esc`. A preset built on letters (AFX style, Vim style) loses the least on
such a keyboard; Back works as `Esc`.

## Back

Android's Back closes what is on top - a dialog, a menu, a viewer, a search,
selection mode.
On the file list or in a terminal it is Android's Back: XeFM goes to the
background and keeps running; open it again from the launcher or Recents.
To move up a directory, use the header's path or the touch bar's parent
button.

A tap outside a dialog closes it when closing loses nothing: a list to pick
from, a field to type in, a message to read. A dialog whose answer does
something stays until you answer it - a Yes/No confirmation such as Delete,
the overwrite question, an AI agent's question, a progress dialog - so a stray
tap never decides for you. Back or `Esc` still cancels those that can be
cancelled.

## Files and other apps

XeFM needs **All files access** to reach your shared storage (and SD cards and
USB drives) by plain paths. Until it has it, XeFM says so when it starts, with
**Open Settings**, which takes you to the switch, and **Not Now**; a pane on
shared storage reads "No access to shared storage - tap to allow" instead of
looking empty, and a tap on it brings the same choice back. Once you allow it
and come back, the panes read their folders again. XeFM's home works either way.
The panes first open there, with its Download
folder on the left. The favorites and the Drives dialog list its usual folders
(Download, Documents, the camera's pictures), an SD card or a USB drive when one
is in, and XeFM's own home - the app's folder, where your `config.py` and
`~/.ssh` live ([Navigation dialogs](NAVIGATION_DIALOGS_FEATURE.md)). **Open** with the system's default hands a
file to the Android app you choose. **Edit** opens it in micro, the text editor
that comes with XeFM Pocket, in a terminal session: `Ctrl-S` saves and `Ctrl-Q`
closes it, and a tap moves the cursor. To use an editor app instead, open the
file with the system's default. A long copy goes on with XeFM in the
background, and a notification says when it is done. Archives work as on the
desktop, `.7z`, `.rar` and `.iso` included ([Archives](ARCHIVE_FEATURE.md)).

Android has nothing for a few desktop features, so they are left out of the
menus, the help and the command palette: **File > Reveal in File Manager**, the
OS index search (Spotlight, Windows Search) and **Go > Connect to Server...** (a
network share mounted by the OS - SMB, NFS, WebDAV; `ssh://` works, see below). **Open With >
Choose App...** lists XeFM's own viewers and programs; Android's own chooser is
**Open With > Default App**. **File > Share...** sends the selected files to
another app through Android's share sheet ([Share](SHARE_FEATURE.md)).

## SSH and SFTP

`ssh://host/path` panes and `ssh` in the terminal work as on the desktop,
with the OpenSSH that comes with the app and your keys and hosts in its own
`~/.ssh`. **Tools → SSH Session…** opens `ssh` to one of your hosts, and
**Tools → Advanced → SSH Public Key…** shows your public key (made for you if
there is none) to add to a server.
One connection per host is shared by the pane and the terminal, so a shell on a
server you are browsing opens at once.

## Extensions and updates

XeFM Pocket downloads no code. **Install Extension** takes a package already
on the device - its folder, or a `.zip` of one - but not a `github:` or
`https://` source; there is no **Check for Extension Updates** and no
**Sync Python Packages** ([Python packages](PYTHON_PACKAGES_FEATURE.md)).
Your `config.py` runs as on the desktop. XeFM Pocket itself is updated as an
app, so it has no **Check for Updates** either.

## Themes

Every theme looks as it does on the desktop: its colors, its animated
background behind the panes (Earth, Blocks, Crystal and Pelagic included), and
its screen effects - the glow of Sci-Fi and Cyber, the text shadow of the
picture themes ([Background animations](COLOR_SCHEMES_FEATURE.md#background-animations)).
The keyboard stands on the background's own color.

## About and licenses

Run `about` from the command palette for XeFM's version, with the Android
version and the device it runs on - what a bug report needs; its **Third-party
notices** link opens the licenses of everything the app bundles
([About dialog](HELP_DIALOG_FEATURE.md#about-dialog)).
