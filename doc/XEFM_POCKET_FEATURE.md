# XeFM Pocket (Android)

English \| [日本語](XEFM_POCKET_FEATURE.ja.md)

XeFM Pocket is XeFM on Android, made for dual-screen gamepad handhelds such
as the AYN Thor and the Retroid Pocket Duo, and usable on a single-screen
phone or tablet too. It is the same XeFM - the panes, the terminal, SFTP,
the AI agents, your `config.py` - with a [control panel](CONTROL_PANEL_FEATURE.md)
for touch and a gamepad's buttons for the keys.

It is in development: there is no published app yet.

## Two screens

One screen shows what you are working on - the two panes, a terminal, an
agent's conversation - with a thin status line: the screen and its folder. The
other is the control panel: the window's tabs (the file manager, the
Activity tab with the background jobs and the log, and each session), the
menu bar's menus as buttons, and a keyboard. At first the panes take the
larger screen.

**View > Screens…** (`choose_screens`) changes that. It puts the same
buttons on both screens, so the screen you press one on is the one you mean:

- **Files Here** - the panes move to this screen and the control panel to
  the other.
- **Only This Screen** - XeFM keeps to this screen, the control panel under
  the panes as on a phone, and the other screen is Android's again, for any
  other app.

XeFM remembers the choice. When XeFM goes to the background, both screens go
back to Android, and come back when you return to it.

## Foldables

On a phone that folds like a book (Galaxy Z Fold, Pixel Fold), XeFM Pocket
follows the hinge. Open flat or closed, the screen is one screen. Half open and
set down on a table with the fold across the screen - the phone on its side, the
lower half flat - it is two: the panes on the upright half and the whole control
panel on the flat half, as on a dual-screen handheld.

## One screen

On a phone or a tablet the control panel sits under the panes, folded to one
row of the buttons used most. **More** opens it up; it opens up by itself
for typing and folds back after. With a physical keyboard attached it steps
out of the way.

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

On either screen: tap to click, press and hold for the context menu, drag
up or down to scroll (flick to keep it going). A button shows that it is held while your finger is on
it, and a touch that turns into a scroll runs nothing.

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
While a keyboard is attached, the status line names the keys, as on the
desktop; without one it shows where you are.

Android keeps some keys for itself (the Meta key's shortcuts, switching apps
and input methods), and many tablet keyboards have no function keys or no
`Esc`. A preset built on letters (AFX style, Vim style) loses the least on
such a keyboard; Back works as `Esc`.

## Back

Android's Back closes what is on top - a dialog, a menu, a viewer, a search.
On the file list or in a terminal it is Android's Back: XeFM goes to the
background and keeps running; open it again from the launcher or Recents.

## Files and other apps

XeFM asks for **All files access** at first start, so the panes can reach your
shared storage by plain paths. **Open** with the system's default hands a
file to the Android app you choose. **Edit** opens it in micro, the text editor
that comes with XeFM Pocket, in a terminal session: `Ctrl-S` saves and `Ctrl-Q`
closes it, and a tap moves the cursor. To use an editor app instead, open the
file with the system's default. A long copy goes on with XeFM in the
background, and a notification says when it is done.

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

## About and licenses

Run `about` from the command palette for XeFM's version; its **Third-party
notices** link opens the licenses of everything the app bundles
([About dialog](HELP_DIALOG_FEATURE.md#about-dialog)).
