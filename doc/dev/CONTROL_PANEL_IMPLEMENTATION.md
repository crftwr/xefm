# Control Panel — Implementation

User-facing: [CONTROL_PANEL_FEATURE.md](../CONTROL_PANEL_FEATURE.md). Context:
XeFM Pocket, [ANDROID_APP_SYSTEM.md](ANDROID_APP_SYSTEM.md) §3 (crftwr/xefm#1059).

## Shape

`xefm/control_panel.py`, one module:

- `wanted(config, capabilities)` — `CONTROL_PANEL`: `'auto'` is
  `supports("touch") and supports("multi_window")`, a capability test rather
  than a platform one (CLAUDE.md, "Generalize rather than solve one case");
  `True` / `False` force it.
- `ControlPanel` — opens the window with the ordinary
  `backend.create_window(WINDOW_WIDTH, WINDOW_HEIGHT)` and binds a `Panel` to
  it (`Panel(backend, window=...)`, the main panel's theme). Nothing in XeFM
  knows where the window lands: on Android the backend puts it on the
  secondary display or docks it under the main screen; on the desktop it is an
  OS window. No Android-specific call is made.
- `ControlPanel.menu_bar` — a PuiKit `MenuBar` of its own over
  `app.menu_bar.menu`, `TOUCH_MENU_HEIGHT` tall along the window's top (a
  screen of its own; `_fit` leaves it out on one screen).
- `_ControlPanelView` — one widget under the bar: the keyboard (or an agent's
  question in its place). It keeps the hit rectangles of its last draw and
  resolves a tap against them. There are no pages: what it shows is the same
  for every screen.

`XeFMApp.run` opens it after the first render, so the window can follow a live
main panel. Failure to open (a backend without `multi_window`, a platform
refusal) is a logged warning and no panel.

## Icons

Buttons carry Material Icons (round, Apache-2.0) from
`xefm/assets/control_panel/`, fetched by `tools/fetch_control_panel_icons.py`
and committed: 96 px PNGs, black on transparent. `ICONS` maps one of the
panel's own kinds (the keyboard button), or `("menu", <[menu] ID>)` for a menu
bar entry, to a name; `tinted_icon()` paints the alpha mask in
the button's text color with Pillow and caches the RasterImage per color. A
backend without the `images` capability, or no Pillow, leaves the label alone.
Base units are about twice as tall as wide, so an icon's `w` hint is its height
times `base_h / base_w`, or `fit="contain"` shrinks it to half.

## The keyboard: shares of the view

`layout(h)` places the keyboard as shares of the view's height - the same
`MARGIN_SHARE` over it and under it, the keyboard filling what is between (the
margin at least `MARGIN_MIN` base units) - not in base units:
base units grow with the font, so a Font Size change would otherwise change
how much of the screen the keys take. On a screen of its own the view is the
screen under the menu bar.

There is no line over the keyboard showing the focused field: it once did,
on two screens, but it could not show the selection and repeated what the
main screen shows anyway.

The keyboard's caps follow the same idea for their text: they are lettered in
a `Font` of their own at `KEY_TEXT_PT` points (XeFM's default `FONT_SIZE`),
not in the base font, so a Font Size change leaves them as they are. A key is
a share of the screen, so a cap in the base font got cramped as the font grew
and small as it shrank. A row too short for that size letters its caps
smaller, to fit (`font_metrics` of the cap font against the row height).
Where pictures are drawn, ⌫ and the arrow keys are icons (`_CAP_ICONS`):
⌫ is not in the face, and the arrows are triangles (Material's `arrow_left`,
`arrow_drop_up`...), easier to tell apart at a glance than the face's arrows.
A triangle fills less than half of its icon's square, so those icons are drawn
larger (`_CAP_ICON_SCALE`). On a character grid the caps stay text: the mono
face draws its arrows small and ← → low, so those caps are lettered larger
(`_CAP_SCALE`) and ← → raised to the middle (`_CAP_RAISE`).

## One layout for every screen

The panel used to have pages per screen (Controls and Activity for the file
manager; Keyboard, Compose, Hosts for a terminal; Approval for an agent),
swiped or tapped by name, with automatic page switching. They are gone:

- the log is a tab of the main window (the Activity screen, below), not a
  page here;
- Compose (build a command, send it whole) was the keyboard with a line
  buffer, which a shell's own line editing and history already give;
- Hosts' tmux buttons were one program's keys; its host list and SSH key are
  the `ssh_session` and `show_ssh_key` actions on the Tools menu
  (`XeFMApp.ssh_session`, `XeFMApp.show_ssh_key`), so they work on the
  desktop too;
- an agent's question (`approvals()`: `app.pending_approvals` for the agent
  on screen) takes the keyboard's place while one waits, and the keyboard
  comes back once it is answered.

So the menu bar shows on every screen - the menu bar is every screen's, its
items' `when` (`xefm/menu_when.py`) greying what does not serve the one on -
and the keyboard is always there to type into the main window. The gamepad's
L2 / R2, which turned the pages (`control_panel_prev_page` /
`control_panel_next_page`), are unbound.

Approval answers through the same dialog: `_agent_chat_ask` records
`{"view", "box", "buttons", "text", "tool"}` and the panel calls
`MessageBox.press(label)` (PuiKit), which closes the dialog and runs its
`on_result`. The keyboard's IME key calls `backend.set_soft_keyboard()`
(PuiKit, guarded). While `ime_on`, the panel draws
`_IME_ROWS` (the IME key plus the keyboard's top row, `IME_SHARE` of the
view, at its top, under the menu bar, where a pinned keyboard does not
cover it)
instead of the full keyboard. `ime_on` is XeFM's own record: a keyboard
dismissed by the platform (Back, Gboard's hide key) is not reported yet, so
the row stays until **あ** is tapped or the field stops taking text. Put
away, `ime_closing` keeps the row drawn until the next RESIZE (the panel
getting back the rows the keyboard covered) or `IME_CLOSE_WAIT`: drawn at
once, the whole keyboard showed squeezed into the rows left for a moment. A
pinned keyboard reports no rows, so there the wait runs out.

A screen or a physical keyboard coming or going is a RESIZE from PuiKit:
`render()` moves the window (`_relocate`: its platform options updated) when `single_touch_screen()` changed or, on a
touch device, when `touch_screens()` - the screens in use, main first - did
(the panes moved to the other screen, ANDROID_APP_SYSTEM.md section 3), and
hides it on one screen while
`backend.hardware_keyboard()` is true. One move is asked for at a time
(`_reopen_pending`): the renders before it runs ask no more.

## The menu bar

On a screen of its own the panel has a `MenuBar` of its own
(`ControlPanel.menu_bar`) over `app.menu_bar.menu` - the live bar, the one a
config reload rebuilds; `render()` hands the bar the new menu
(`MenuBar.set_menu`) when it changed. It is the same widget the main window
has on one screen, as tall (`TOUCH_MENU_HEIGHT`) and with the same icons
(`_menu_bar_icons` sets `MenuItem.icon` while a panel is attached, the icon
looked up by the entry's `[menu]` ID, so a translated label still finds it).
There is no second table of commands to keep in step with the bar: an item
added to a menu - by the core, a config's or an extension's `MENU_ITEMS` - is
on the panel too, and its `when` greys it here as it does there.

A tap on an entry is the bar's own: it opens the pulldown through its
`Panel` - the control panel's - so on Android (no `native_menus`) PuiKit
pushes a `MenuPopup` layer onto this window, fitted to it, which takes taps,
scrolls when cut to the window, opens submenus beside itself, and walks the
bar on ← / → (the popup's `bar`). `ControlPanel.open_menu(index)` is
`MenuBar.open_menu`: what the `menu` action does while the panel holds the
bar's place (`XeFMApp.open_menu`), the first pulldown, as on the main window.

The panel's window never takes the keyboard, so keys and a gamepad's buttons
arrive at the main window. While a menu is open here (`menu_open`: the only
layer this window ever holds), `XeFMApp.on_event` hands every KEY to
`ControlPanel.menu_key` before anything else answers it - Back is turned into
Escape - and repaints both windows. A menu item that ran from a tap repaints
both too (`_on_event`: a menu was open and is not any more), since items call
the app's methods directly rather than through `dispatch`.

`Panel.popup_menu` measures the window it fits the menu to through the
backend's current window scope. From a tap that is this window (its handler
runs inside `dispatch_event`); from the `menu` action it is the main window's,
which only matters for a menu taller or wider than the main window allows -
a pulldown at the panel's top is neither. PuiKit could enter
the Panel's window scope in `popup_menu` as `render` and `dispatch_event` do.

## One screen: the keyboard alone

`single_touch_screen(backend)` is the test: the backend takes touch and
`screen_frames()` (an existing PuiKit API; Android reports its displays)
lists one screen. One screen is the panes' and the controls' both, so the
main window keeps the menu bar and the tab strip at its top, as any app's
window does, and the docked window is the keyboard alone: no menu bar
(`ControlPanel._fit`), and `ControlPanel.open_menu` refuses, so the `menu`
action opens the main window's bar. The window is docked under the
panes and put away (`resize_to_px` to 0); `ControlPanel.set_expanded()` shows
it and puts it away again with the existing `WindowHandle.resize_to_px()`.
Shown, it is `DOCKED_KEYBOARD_SHARE` of the screen's shorter side tall (from
`screen_frames()`, in dp): a platform keyboard is about as tall held either
way, and a fixed number of base units came out lower than Fire OS's own
keyboard on a landscape tablet. Turning the screen round (`_relocate`, still
one screen) keeps a shown keyboard shown, at the new screen's height.

Held sideways (`ControlPanel.landscape`: one screen, its frame wider than
tall) the keyboard is `_KEYBOARD_ROWS[1:]` between two columns,
`_SIDE_KEYS` - the top row's left half down the left, its right half down
the right, `_SIDE_UNITS` key units wide, each column's keys sharing the
keyboard's height (`_draw_keyboard(..., sides=)`). The column widths count
in every row's units, so the rows' keys keep one width. The window is
`LANDSCAPE_KEYBOARD_SHARE` (five rows' worth of `DOCKED_KEYBOARD_SHARE`) of
the shorter side: a row's height is the same either way.

The panel's fill (`_surface`) is `backdrop(theme)`: a theme's `ambient`
(`Theme.extras`, set on the themes whose scene's average is far from `bg` -
Pelagic, Blocks; measured off a device's screen) or its page colour. The
docked keyboard and a panel on a screen of its own have no scene under them,
and the page colour of a scene theme is the colour the scene is mixed over,
not what it looks like (Pelagic's deep water under a lit teal sea).
`menu_bar_color(theme)` is the menu bar as it is seen - its slot's `header`
fill, then the MenuBar's `popup_bg`, each at the theme's `opacity` over the
backdrop - which the app hands to `Backend.set_system_bar_color` for the band
under Android's status bar (ANDROID_APP_SYSTEM.md, "The status bar and the
navigation bar").

What shows it: the keyboard button (`KeyboardButton`, a small XeFM widget the
panel owns) at the right end of a status bar - the main window's, a session's
screen's, a full-window viewer's (`hint_bar.draw_touch_bar`, below) - which
toggles it (`toggle_keyboard`); a text field taking typed text (`_follow_text_input`
remembers it did, and puts it away after); and an agent's question waiting on
an answer (`_follow_questions`, likewise). A physical keyboard arriving puts
it away (`_follow_hardware_keyboard`, on the arrival only, so the button can
show it again over the attached keyboard). A screen change resets
`_was_wanting` (`_follow_screen`), so a terminal, which always takes text,
does not bring the keyboard up by being shown. Two screens or the desktop (no
touch) always show the whole panel.

Where the policy lives: in XeFM, not in a PuiKit layout preset. PuiKit only
answers the two questions (how many screens, resize this window); what shows,
how tall, and when are the app's. A preset can come later if a second app
needs the same.

## What the main window gives up

While the panel is open, `XeFMApp.move_chrome_to_control_panel()` makes the
status bar drop its keyboard hints and `_sync_activity_screen()` opens the
Activity screen (`LOG_PLACEMENT = 'auto'`) - `_panel_attached` - and
`_build_menu` gives the bar's entries icons (`MenuItem.icon`, a callable
`menu_icon` returns, tinted to the label). With a screen of its own the panel
also takes the menu bar's and the status bar's places (`_chrome_elsewhere`):
the main layout (`_apply_main_layout`) is rebuilt without them, `chrome_bands`
gives a session's screen no status band (`status_in_window`), and
`ControlPanel._fit` lays `app.status` - the one `StatusBar` - along the
panel's bottom, `TOUCH_BAR_HEIGHT` tall. A full-window viewer draws no bar
then: `Touch.elsewhere` (`hint_bar.status_elsewhere()`) makes
`text_viewer.footer_height` 0 and `draw_status_bar` keep the hints on its
owner (`_footer_hints`) instead of drawing them; `StatusBar._parts` shows the
top layer's `_footer_hints`, and a key one presses goes through
`app.panel.dispatch_event` to that layer, the viewer. Its search bar opens
over the viewer's bottom (`footer_rect`), a bar's height. `StatusBar.handle_event`
takes taps over a session's screen and a viewer there (not under a dialog). The tab strip stays at the top
of the main window either way, where L1 / R1 (`prev_screen` / `next_screen`)
step through it with the panes in sight. On one screen the panel passes its
`keyboard_button` instead, and the bar stays, made `TOUCH_MENU_HEIGHT` tall
(PuiKit's `MenuBar.height`, which `chrome_bands` follows).

## The status bar on a touch device

On any touch device (`XeFMApp._sync_touch_bars`: the backend takes touch) the
status bars are inputs. `hint_bar.set_touch(Touch(...))` holds what they need:
their height (`TOUCH_BAR_HEIGHT`, which `chrome_bands` and
`text_viewer.footer_height` follow), the keyboard button on one screen, and
whether a physical keyboard is attached (`show_keys`: a button names its key
too). The status bar drops the "where you are" line it shows on the desktop
with a panel attached.

`hint_bar.draw_touch_bar(ctx, owner, ...)` draws a hint line as the owner's
`HintStrip`: each part with keys a button - its icon (`Hint.icon`, from
`touch_icons.ACTION_ICONS` for the file manager's hints, given by the viewers
for theirs) and its words - pressing what a click on the hint would. A pair
of one key's names (`q/Esc`) is one button pressing the first of them it can
press (Vim's `Shift-Z Shift-Z/Esc` presses Esc); a pair of keys that do
different things (`hint_bar.pair`, `text_viewer.footer_pair_hint`: `+/-
zoom`, `n/Shift-N jump`) and an arrow cluster are a button per key, each
with its own icon (`Key.icon`); a part without keys stays text. A key with a
modifier, a letter or a function key has no icon by the key
(`hint_bar.key_icon`), so every hint naming one gives its button an icon by
what it does (a picker's remove key `delete`, or `eject` in Drives);
`test/test_touch_bar_icons.py` holds every dialog and viewer to that under
each keymap preset, and the agent chat's status bar in each of its states. The strip is drawn through a child
(`_StripView`) so `draw_child` clips it.

Where the icons can be drawn (`ctx.images` and the `more_horiz` PNG tints),
`HintStrip._paint_cells` lays the buttons out as cells (#1155): the icon
over the words at `_CELL_LABEL_SCALE` of the bar's text size, every cell of
one width so they stand evenly - the widest words, between
`_CELL_MIN_ICONS` and `_CELL_MAX_ICONS` icon widths (longer words are
elided), so a label that widens every cell is worth shortening (the touch
bars' own `hint.touch.*`: **favs**, **cmds**). A part split into a button per
key (`_Item.group`: an arrow pair, prev / next) has its words drawn once,
centred under all its cells, instead of as a note beside them
(`of_group`); it goes behind **more** whole. The room the cells leave goes
evenly between them, so every touch bar reaches its right end, whether its
buttons all fit or not. When the cells do not fit, the last cell
is **more** (`MORE_ICON`, held at the right end) and the buttons that go
behind it are taken lowest `Hint.rank` first, the rightmost of a rank
first; the rest keep their order. A tap on it returns a `MoreTarget`, which
`run_target` turns into a popup menu (`_show_more`) placed above the bar,
right-aligned to the cell, sized with PuiKit's `popup_geometry`; choosing an
entry runs that button's target through the same `press`. `StatusBar`
gives the ranks (`_TOUCH_RANKS`: the command palette 3, the file operations
2) and the file list's buttons that take turns: `_TOUCH_POOL` (find,
favorites, history, drives, share, sync to the other pane) goes between the fixed ones and **cmds** in
`XeFMApp.touch_pool()` order - last used first, kept in the state database
under `touch_bar_pool` - ranked `-n` by its place, so its tail goes behind
**more** first. `XeFMApp.touch_pool_used` brings one to the front, on a
touch device only: from **more** (`Hint.on_more`), from `_menu`, and from a
menu item calling its handler itself (`_report_pool_items` wraps the items
whose `Shortcut` names a pool action). A tap on its own button does not move
it, so the buttons in sight stay put. **more** lists a button by `Hint.long`,
its menu item's name (`StatusBar._TOUCH_LONG`), or for one no menu item
runs a label as short (`_TOUCH_LONG_LABELS`). `_buttons` leaves out
a row the platform cannot perform (`XeFMApp._BACKEND_GATED`: **share** with
no share sheet, as in the web backend), in every touch bar.

Without the icons (no Pillow), the buttons stay an icon and words side by
side and the strip scrolls instead, keeping its `offset`: a horizontal touch
drag (PocketView sends it as a left press, moves and a release) past
`_SWIPE_SLOP` scrolls it and swallows the click after it.

Three kinds of owner: `StatusBar` (drawing the clipboard and the tasks as
before, the keyboard button at the very right - not while a dialog is up
(`_modal_up`), which takes every tap and has its own - the strip between;
`pointer()` takes every pointer event, from its slot or from `_chrome_event`
while a session's view is on), the full-window viewers through
`text_viewer.draw_status_bar(..., owner=self)`, and the dialogs through
`dialog_geometry.draw_hint_row(..., owner=self)`, whose band takes the touch
bar's height (`gui_hint_bar_height`, inside the `HINT_ROWS` every dialog
reserves). The viewers' and dialogs' `click_hint` asks `touch_bar_event`
first, so they need no code of their own beyond passing themselves (and a
viewer placing its footer `footer_height` above the bottom).

A button's icon is its hint's (`Hint.icon`), a key's own for a part split into
a button per key (`Key.icon`, `hint_bar.split`: the isearch's prev / next),
else the key it presses (`hint_bar.key_icon`: Enter, Esc, Tab, the arrows...),
so a dialog's buttons have pictures without each choosing one. A terminal's
buttons show on a touch device whether or not a key reaching XeFM is bound:
a tap runs the action.

The file list's buttons are `StatusBar._TOUCH_HINTS`, not the desktop's
`_HINTS`: what a finger reaches for often (parent, select, copy, move,
rename, delete, new folder, find, the command palette), shown whether or not
a key is bound (`_buttons`, as the Activity screen's `_ACTIVITY_HINTS`).
Help and quit are in the menu bar and rarely wanted once known; open and
switch are a double tap and a tap on the other pane.

The search bars over a footer (the file manager's `ISearchBar`, a viewer's
`ViewerISearch`) are placed by a `reflow` reading the footer's rect as just
drawn - PuiKit places layers after the base and lower layers - so they follow
the footer when the keyboard comes up under them as they open.

## The Activity screen (LOG_PLACEMENT)

`xefm/activity_view.py`. The log is a screen of the window rather than a
page of the panel, so it works without a panel too: `LOG_PLACEMENT` is
`'pane'` (under the panes, as always), `'tab'`, or `'auto'` (`'tab'` while
the panel holds the chrome). `XeFMApp._sync_activity_screen()` applies it at
start, when the panel opens or closes, and on a config reload.

- `ScreenManager.add_activity()` / `remove_activity()` (`xefm/screens.py`):
  a `Screen` of kind `ACTIVITY` with no session and an empty, hidden layer
  group, at tab index 1. `pinned()` is 2 while it exists: `move_tab` puts
  nothing before it and `ScreenStrip`'s drag leaves it (`pinned=`); it has no
  close button and `remove()` refuses it. Code that told the file manager
  from a session by `screen.session is None` now asks `screen.kind == FILES`
  where it means the file manager (the menu's `files` preset).
- What it shows is the Panel's base, as the panes are the file manager's:
  `_apply_main_layout` puts `VSplit(TaskRows, log)` where the panes go while
  it is current, and `pane_splitter` alone (no log) while another screen is.
  `_show_screen` lays out again when the Activity screen is the one shown or
  left. Its group still takes what is opened while it is on (a dialog), so
  that hides with it like any screen's.
- Keys: with no layer up, `XeFMApp._activity_key` takes every KEY while it
  is on. An action in `activity_view.ACTIONS` (the app-wide ones of
  `surface_actions.APP_WIDE`, the log's, `tasks`, `menu`, `command_palette`)
  runs; any other key goes to the `LogView` (the arrows scroll), so nothing
  reaches the hidden panes. `_palette_surface()` returns `ActivitySurface`,
  so the palette lists those actions and no file action.
- `_log_alert`: an error or warning while the log is on the Activity screen
  and another screen is on counts in `activity_unread` - the tab's lead is
  `⚠` (the status bar's attention mark) until the screen is shown, coloured
  by `activity_unread_level`, the worst level unseen (`Tab.mark_color`) - and
  shows on the status line for `_ALERT_SECONDS` in its own level's colour,
  a logger record without its time. What flags and at which level is
  `_ALERT_LEVELS`, by queue source: `log_warning` / `log_error` and the
  logger's `WARNING` / `ERROR` records, and captured stderr as an error
  (`doc/dev/LOGGING_SYSTEM.md`, "Telling the user vs. logging").

## Touch: pressed feedback

A finger hides what it presses, so the target has to show it is held. The view
remembers the target under the finger on MOUSE_DOWN and draws it pressed (its
fill moved a quarter of the way toward the text color: lighter on a dark theme,
darker on a light one). The feedback leaves with the finger - sliding off the
target clears it - and the action runs on the Panel's MOUSE_CLICK, only when
the finger came up still on the target. A key of the keyboard types on the
press and lights until the release.

This needs the press to arrive while the finger is down. The Android app sends
it once the finger has rested for the tap timeout (a scroll that starts sooner
sends none); a quick tap sends its press at once and its release a moment later.
A press that then turns into a scroll or a long press ends with a `cancel` mouse
message: a release off the window, flagged `hints["cancel"]`, so no click
follows (PuiKit cc9378a). The Panel used to fire one anyway over a modal layer
(a layer owns every release, wherever it lands), and a dialog or a menu read
its off-window point as a click outside and closed: the Help dialog scrolled
by a finger that rested first, and a menu item held, whose long press then
landed as a right click on the file under the menu. PuiKit 1.47 never makes a
cancelled release a click.

## Keeping in step with the main window

The main window repaints from some three hundred places. Rather than touch
them, `ControlPanel.open` wraps the main panel's `render` on the instance:
every main repaint is followed by the control panel's. The panel's own events
(`window.on_event`) dispatch to its `Panel` and repaint it.

A main-window repaint triggered from the control panel's handler must draw into
the main window. That needs PuiKit's fix that makes `Panel.render` always enter
`_window_scope` (PuiKit 1.37.0); before it, on macOS and Windows the main
frame was drawn into the control panel window.

## The gamepad

The gamepad's buttons are not this module's: they are keys in
`keymaps/gamepad.py`, added to every keymap preset
([ANDROID_APP_SYSTEM.md](ANDROID_APP_SYSTEM.md) §4).
