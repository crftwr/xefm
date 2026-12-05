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
- `_ControlPanelView` — one widget that draws the whole window: page tabs, the
  page, page dots. It keeps the hit rectangles of its last draw and resolves a
  tap against them; a horizontal drag of `SWIPE_UNITS` or more turns the page.

`XeFMApp.run` opens it after the first render, so the window can follow a live
main panel. Failure to open (a backend without `multi_window`, a platform
refusal) is a logged warning and no panel.

## Icons

Buttons carry Material Icons (round, Apache-2.0) from
`xefm/assets/control_panel/`, fetched by `tools/fetch_control_panel_icons.py`
and committed: 96 px PNGs, black on transparent. `ICONS` maps an action (or one
of the panel's own kinds, or `("menu", <[menu] ID>)` for the Controls page's
menu row) to a name; `tinted_icon()` paints the alpha mask in
the button's text color with Pillow and caches the RasterImage per color. A
backend without the `images` capability, or no Pillow, leaves the label alone.
Base units are about twice as tall as wide, so an icon's `w` hint is its height
times `base_h / base_w`, or `fit="contain"` shrinks it to half.

## Rows: shares of the window

`layout(h)` places the window's rows as shares of its height - `SESSION_SHARE`
(the window's tabs), `TABS_SHARE` (the page names), `MENU_SHARE` (the Controls
page's menu row), `KEYBOARD_SHARE` (all the keyboard's rows, anchored at the
page's bottom), `DOTS_SHARE` - not in base units: base units grow with the
font, so a Font Size change would otherwise change how much of the screen each
row takes. On a screen of its own the window is the screen, so these are
shares of the screen. Each row keeps its text whole at least (`ROW_MIN`,
`MENU_MIN`, `DOTS_MIN`, base units), which matters only on a short window (the
docked one, `WINDOW_HEIGHT` units, itself sized by the font): the rows grow
past their share there, and the keyboard takes what is left.

## Pages per screen

`PAGE_SETS` gives the pages for what the main window shows - `files`
(Controls, Activity), `terminal`, `agent` (`ControlPanel.screen_kind()` from
`app._screens.current`) - and the view keeps the page index per screen id, so each screen comes back
on its page. `TYPING_PAGES` (Keyboard, Compose, Controls) carry the keyboard:
they type on the press and have no swipe. Keyboard and Compose are never
switched away from by the panel itself; Controls only while the main window
takes text (`_was_wanting`), since it is the file manager's menus too. `_auto_page` brings Activity forward when the background job
count rises and Approval when a new entry for the agent on screen appears in
`app.pending_approvals` - once each, so the user can leave. The keyboard comes
up on the *start* of text input (`_was_wanting`), so a terminal, which always
takes text, does not pin it.

Approval answers through the same dialog: `_agent_chat_ask` records
`{"view", "box", "buttons", "text", "tool"}` and the page calls
`MessageBox.press(label)` (PuiKit), which closes the dialog and runs its
`on_result`. Hosts reads `~/.ssh/config` (`SSHConfigParser`) and opens
`XeFMApp.open_ssh_session(host)`; tmux buttons send Ctrl-B and a key; SSH Key
runs `ssh-keygen` when there is no key. The keyboard's IME key calls
`backend.set_soft_keyboard()` (PuiKit, guarded). While `ime_on`, both typing
pages draw the focused field and `_IME_ROWS` (the IME key plus the keyboard's
top row, `IME_SHARE` of the window, at the top where a pinned keyboard does not
cover it) instead of the full keyboard, and the Composer's keys go to the main
window like the Keyboard page's - the platform keyboard types there, not into
the composer. `ime_on` is XeFM's own record: a keyboard dismissed by the
platform (Back, Gboard's hide key) is not reported yet, so the row stays until
**あ** is tapped or the field stops taking text. Put away, `ime_closing` keeps
the row drawn until the next RESIZE (the panel getting back the rows the
keyboard covered) or `IME_CLOSE_WAIT`: drawn at once, the whole keyboard showed
squeezed into the rows left for a moment. A pinned keyboard reports no rows, so
there the wait runs out.

A screen or a physical keyboard coming or going is a RESIZE from PuiKit:
`render()` moves the window (`_relocate`: its platform options updated) when `single_touch_screen()` changed or, on a
touch device, when `touch_screens()` - the screens in use, main first - did
(the panes moved to the other screen, ANDROID_APP_SYSTEM.md section 3) or
the user chose one screen or two (`reopen()`, from `xefm/screen_layout.py`,
which also gives `create_window` its `display` option), and hides it on one screen while
`backend.hardware_keyboard()` is true. One move is asked for at a time
(`_reopen_pending`): the renders before it runs ask no more.

## The Controls page: the menu bar over the keyboard

The file manager's first page draws `app.menu_bar.menu` - the live bar, the
one a config reload rebuilds - as one row of buttons right under the tabs, and the keyboard under it, as a session's Keyboard page draws it
(`_ControlPanelView.keyboard_page` names the page the keyboard is on, for
`_follow_text_input`). Each button's icon
looked up by the entry's `[menu]` ID (`i18n.ident(item.label)`), so a
translated label still finds it. There is no second table of commands to keep
in step with the bar: an item added to a menu - by the core, a config's or an
extension's `MENU_ITEMS` - is on the panel too, and its `when` greys it here
as it does there.

A tap opens that entry's submenu with the control panel's own
`Panel.popup_menu`, under the button: on Android (no `native_menus`) PuiKit
pushes a `MenuPopup` layer onto this window, fitted to it, which takes taps,
scrolls when cut to the window, and opens submenus beside itself.
A menu button opens on the release, not on the press like a key: opened on
the press, the popup would take the finger's release. `ControlPanel.open_menu(None)`
opens the whole bar as one `Menu` instead (the
entries as rows, each a submenu): what the `menu` action does while the panel
holds the bar's place (`XeFMApp.open_menu`), so a gamepad reaches every menu
with the D-pad alone.

Neither is a `MenuBar` pulldown - that would need the bar's private walking
protocol - and PuiKit's popup takes → on a row with no submenu as a context
menu's: it runs the row. So `menu_key` steps in first (`_step_menus`), reading
the top layer's `cursor` and `parent` (`Panel.top_layer`): → on a row with no
submenu, or ← at the root, closes a menu-row pulldown and opens the next or
the previous one (`_menu_index`, wrapping), as a menu bar's would; in the whole
bar → there does nothing and ← stays PuiKit's (back, then closed).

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
the bar's seven rows at the panel's top-left are neither. PuiKit could enter
the Panel's window scope in `popup_menu` as `render` and `dispatch_event` do.

The folded row's buttons (`COMPACT_BUTTONS`) are `(label ID, action name)`; a
tap runs the action through `XeFMApp._menu` - `dispatch` + render - so a
button behaves exactly like the key bound to the same action. The label IDs are
written literally inside `ids.button(...)` / `ids.label(...)` so `test_i18n`'s
source scan finds them (an f-string ID is invisible to it).

## One screen: folding

`single_touch_screen(backend)` is the test: the backend takes touch and
`screen_frames()` (an existing PuiKit API; Android reports its displays)
lists one screen. Then the window is created `COMPACT_HEIGHT` tall - one row
of `COMPACT_BUTTONS` and More - docked under the panes, and
`ControlPanel.set_expanded()` grows it to `WINDOW_HEIGHT` and back with the
existing `WindowHandle.resize_to_px()`. Typing opens it up (`_follow_text_input`
remembers it did, and folds back after); a page key opens it up rather than
turning a page nobody sees. Two screens or the desktop (no touch) never fold.

Where the policy lives: in XeFM, not in a PuiKit layout preset. PuiKit only
answers the two questions (how many screens, resize this window); what folds,
how tall, and when are the app's. A preset can come later if a second app
needs the same.

## What the main window gives up

While the panel is open, `XeFMApp.move_chrome_to_control_panel()` rebuilds the
main layout (`_apply_main_layout`) without the menu bar and the log, and the
status bar drops its keyboard hints. The log view moves to the Activity page
(placed by `ControlPanel._place_log` only while that page shows). An error or a
warning (`LOG_ERROR_SOURCE` / `STDERR` in `_drain_captured_output`) calls
`_log_alert`: five seconds on the status line, and `log_alert_hooks` mark the
Activity tab.

## Touch: pressed feedback

A finger hides what it presses, so the target has to show it is held. The view
remembers the target under the finger on MOUSE_DOWN and draws it pressed (its
fill moved a quarter of the way toward the text color: lighter on a dark theme,
darker on a light one). The feedback leaves with the finger - sliding off the
target, or far enough sideways to be a swipe, clears it - and the action runs on
the Panel's MOUSE_CLICK, only when the finger came up still on the target. The
keyboard page types on the press and lights the key until the release.

This needs the press to arrive while the finger is down. The Android app sends
it once the finger has rested for the tap timeout (a scroll that starts sooner
sends none); a quick tap sends its press at once and its release a moment later.
A press that then turns into a scroll or a long press ends with a `cancel` mouse
message: a release off the window, flagged `hints["cancel"]`, so no click
follows and the view does not read the clamped point as a swipe (PuiKit
cc9378a).

## Keeping in step with the main window

The main window repaints from some three hundred places. Rather than touch
them, `ControlPanel.open` wraps the main panel's `render` on the instance:
every main repaint is followed by the control panel's. The panel's own events
(`window.on_event`) dispatch to its `Panel` and repaint it.

A main-window repaint triggered from the control panel's handler must draw into
the main window. That needs PuiKit's fix that makes `Panel.render` always enter
`_window_scope` (PuiKit branch `android-backend`, commit 917ed94); before it, on
macOS and Windows the main frame was drawn into the control panel window.
The PuiKit floor in `requirements.txt` moves to the release carrying it before
this ships.

## Not yet

- Gamepad page turning (L2/R2) and the rest of the concept's mapping belong to a
  keymap preset for the device, not to this module.
- Session tabs, the terminal keyboard page, the AI approval page.
- Automatic page switching (to Activity when a transfer starts).
- Hiding the panel while a physical keyboard is attached (single screen).
