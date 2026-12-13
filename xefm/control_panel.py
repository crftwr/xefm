"""The control panel: a second window of touch controls for the file manager.

XeFM Pocket's bottom screen (crftwr/xefm#1059, doc/dev/ANDROID_APP_SYSTEM.md):
the top screen keeps what is being worked on, and this window holds what a
finger or a gamepad needs. It is an ordinary PuiKit secondary window
(``backend.create_window``): on a dual-screen Android device the backend puts
it on the other screen, on a single screen it docks it under the panes, and on
the desktop it is a window of its own.

On a single touch screen the screen is the panes' and the controls' both, so
it is laid out as any app's: the menu bar and the window's tabs stay at the
top of the main window, and the docked window is the keyboard alone, out of
sight until the keyboard button at the status bar's right end
(:class:`KeyboardButton`) or a text field asks for it.

Whether it opens is ``CONTROL_PANEL``: ``'auto'`` opens it where the backend
has both touch input and secondary windows - a capability test, not a platform
one - and ``True`` / ``False`` force it.

On a screen of its own, the menu bar runs along its top - the same PuiKit
``MenuBar`` the main window has on one screen, as tall and with the same
icons, its pulldowns opening here - over the keyboard, and the main window's
status bar runs along its bottom, a full-window viewer's hints in it while
one is on top; an AI agent's question
waiting on an answer takes the keyboard's place until it is answered. The
window's tabs (the file manager, the Activity screen and each session) stay at
the top of the main window, where the shoulder buttons step through them
(``prev_screen`` / ``next_screen``). Every menu item runs what the key bound
to it would.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, NamedTuple

from puikit import EventType, Panel, Style, TextAttribute, WindowStyle
from puikit.font import Font, FontWeight
from puikit.widgets import MenuBar, Widget
from puikit.widgets.base import CONTROL_HEIGHT

from xefm.i18n import core as _tr
from xefm import screen_edge
from xefm.dialog_geometry import tap_height
from xefm.hint_bar import touch_bar_height_for
from xefm.log_manager import getLogger
from xefm.touch_icons import tinted_icon

if TYPE_CHECKING:
    from xefm.app import XeFMApp

logger = getLogger("CtrlPanel")

#: Height asked for the window, in base units, on a screen of its own (the
#: backend gives it the whole screen) and on the desktop.
WINDOW_HEIGHT = 13
WINDOW_WIDTH = 60

#: On a single touch screen the window is the keyboard alone, docked under the
#: panes while it is shown - this share of the screen's shorter side tall, as
#: a platform keyboard is about as tall held either way (Fire OS's takes 46%
#: of a landscape tablet's height, with its suggestion strip) - and put away
#: it takes nothing. KEYBOARD_HEIGHT (base units) where no screen is reported.
DOCKED_KEYBOARD_SHARE = 0.42
KEYBOARD_HEIGHT = 10
#: Held sideways the screen is short, and the keyboard's top row (Esc, Tab,
#: the editing keys) goes down its sides instead (_SIDE_KEYS): one row fewer,
#: so the keyboard is that much lower - five rows' worth of the six.
LANDSCAPE_KEYBOARD_SHARE = DOCKED_KEYBOARD_SHARE * 5 / 6
#: The keyboard button's width at a status bar's right end, in base units.
KEYBOARD_BUTTON_WIDTH = 5.0
#: The main window's menu bar on one touch screen, and a status bar on any
#: touch device (xefm.hint_bar), in base units: half again a control's
#: height, for a finger.
TOUCH_MENU_HEIGHT = 1.5 * CONTROL_HEIGHT
TOUCH_BAR_HEIGHT = TOUCH_MENU_HEIGHT

#: Corner radii (device-independent pixels): a big button, a keyboard key, and
#: the smaller faces - the keyboard button.
BUTTON_RADIUS = 14.0
KEY_RADIUS = 8.0
CHIP_RADIUS = 10.0

#: The keyboard's caps are lettered at this point size whatever the font size
#: is (XeFM's default ``FONT_SIZE``): a key is a share of the screen, not of
#: the text, so caps lettered in the base font got cramped as the font grew
#: and tiny as it shrank. Smaller only where a row is too short to hold it.
KEY_TEXT_PT = 12.0
#: Caps lettered larger than the rest, by this much: the mono face's arrows
#: are drawn small (← about half as tall as "a"), lost on a key otherwise.
_CAP_SCALE = dict.fromkeys("←↑→↓", 1.6)
#: Caps drawn as an icon (xefm/assets/control_panel) where pictures are
#: drawn: the face has no "⌫", and the fallback font's glyph was not where
#: its measured width put it - off the key's centre.
#: The arrow keys are triangles there (Material's arrow_left / arrow_drop_up
#: ...), not the face's arrows: easier to tell apart at a glance on a key.
_CAP_ICONS = {"⌫": "backspace", "←": "arrow_left", "→": "arrow_right",
              "↑": "arrow_drop_up", "↓": "arrow_drop_down"}
#: Icon caps drawn larger by this much, and allowed nearly the key's height:
#: a triangle fills less than half of its icon's square (5 x 10 of 24), lost
#: on a key at the usual size.
_CAP_ICON_SCALE = dict.fromkeys("←↑→↓", 1.3)
#: Caps raised by this share of their line height: the face draws ← and →
#: low, about 0.12 em under the middle of "a" and of ↑.
_CAP_RAISE = dict.fromkeys("←→", 0.09)

#: The keyboard's rows, as shares of the height it has (under the menu bar,
#: on a screen of its own) - so the font size changes the text on the keys,
#: not how much of the screen they take: the same margin over the keyboard
#: and under it, the keyboard filling what is between. The margin is at least
#: ``MARGIN_MIN`` base units.
MARGIN_SHARE = 0.025
#: What stays of the keyboard while the platform's own is up (_IME_ROWS).
IME_SHARE = 0.12
MARGIN_MIN = 0.3
IME_MIN = 1.5


class Layout(NamedTuple):
    """Where the keyboard goes, in base units, in a view ``h`` tall."""
    top: float           # the keyboard's top: the margin is over it
    bottom: float        # the keyboard's bottom: the margin is under it
    ime_h: float


def layout(h: float) -> Layout:
    margin = max(MARGIN_MIN, h * MARGIN_SHARE)
    return Layout(top=margin,
                  bottom=h - margin,
                  ime_h=max(IME_MIN, h * IME_SHARE))


def single_touch_screen(backend: Any) -> bool:
    """A touch device with one screen: the panel shares it with the panes and
    is the keyboard alone. Two screens give it one of its own; the desktop (no touch)
    gives it a window, so neither folds."""
    caps = getattr(backend, "capabilities", None)
    if caps is None or not caps.supports("touch"):
        return False
    frames = getattr(backend, "screen_frames", None)
    screens = frames() if frames is not None else []
    return len(screens) == 1


def touch_screens(backend: Any) -> tuple:
    """The screens a touch device's app uses, main first, as the backend
    reports them: when they change - one comes or goes, or the main window
    moves to the other screen - the panel's place changes with them. Empty
    off touch devices (the desktop's monitors do not move the panel)."""
    caps = getattr(backend, "capabilities", None)
    if caps is None or not caps.supports("touch"):
        return ()
    frames = getattr(backend, "screen_frames", None)
    return tuple(frames()) if frames is not None else ()


# --- the keyboard --------------------------------------------------------------

#: The keyboard (concept section 7): XeFM's own, typing into whatever holds
#: focus in the main window. Each key is (cap, kind, value, width): kind
#: "char" types ``value`` (its shifted glyph with Shift on),
#: "key" sends the named key, "mod" toggles a one-shot modifier, "ime" asks
#: for the platform's own keyboard (its IME: kana-kanji conversion), "gap" is
#: an empty space. Key caps name keys, so they are not translated.
#:
#: Laid out like a physical keyboard: Esc, Tab, the editing keys and
#: Backspace on a row of their own above the numbers, every symbol key where
#: a US keyboard has it (but the backquote, which ends the number row as on an
#: HHKB), the letter rows staggered as on a physical keyboard (Q half a key
#: right of 1, A a quarter right of Q, Z half right of A), Shift left of Z,
#: the other modifiers at the bottom left and the arrows an inverted T at the
#: bottom right. Every row is the same number of units wide, so a key sits
#: over the one below it (↑ over ↓), and the right edges of Backspace, ``\``,
#: Enter and → are the keyboard's.
_KEYBOARD_ROWS: tuple[tuple[tuple[str, str, str, float], ...], ...] = (
    (("Esc", "key", "escape", 1.5), ("Tab", "key", "tab", 1.5), ("", "gap", "", 0.5),
     ("Home", "key", "home", 1.5), ("End", "key", "end", 1.5),
     ("PgUp", "key", "pageup", 1.5), ("PgDn", "key", "pagedown", 1.5),
     ("", "gap", "", 0.5), ("Del", "key", "delete", 1.5), ("⌫", "key", "backspace", 2)),
    (*((c, "char", c, 1) for c in "1234567890-=`"), ("", "gap", "", 0.5)),
    (("", "gap", "", 0.5), *((c, "char", c, 1) for c in "qwertyuiop[]\\")),
    (("", "gap", "", 0.75), *((c, "char", c, 1) for c in "asdfghjkl;'"),
     ("⏎", "key", "enter", 1.75)),
    (("⇧", "mod", "shift", 1.25), *((c, "char", c, 1) for c in "zxcvbnm,./"),
     ("↑", "key", "up", 1.125), ("", "gap", "", 1.125)),
    (("あ", "ime", "", 1.25), ("Ctrl", "mod", "ctrl", 1.25), ("Alt", "mod", "alt", 1.25),
     ("", "char", " ", 6.375), ("←", "key", "left", 1.125),
     ("↓", "key", "down", 1.125), ("→", "key", "right", 1.125)),
)
#: The landscape keyboard (one screen held sideways): the rows under the top
#: one, between two columns holding the top row's keys - its left half down
#: the left side, its right half down the right - each column's keys sharing
#: the keyboard's height. A column is this many key units wide.
_SIDE_KEYS: tuple[tuple[tuple[str, str, str, float], ...], ...] = (
    (("Esc", "key", "escape", 1), ("Tab", "key", "tab", 1),
     ("Home", "key", "home", 1), ("End", "key", "end", 1)),
    (("⌫", "key", "backspace", 1), ("Del", "key", "delete", 1),
     ("PgUp", "key", "pageup", 1), ("PgDn", "key", "pagedown", 1)),
)
_SIDE_UNITS = 1.75
#: A key held down repeats after this long (seconds), then this often - about
#: Android's own keyboard's.
KEY_REPEAT_DELAY = 0.45
KEY_REPEAT_INTERVAL = 0.05
#: Two taps on a modifier within this long (seconds) lock it on until it is
#: tapped again; one tap holds it for the next key only.
MOD_LOCK_TAP = 0.35
#: What stays of the keyboard while the platform's own is up: that one types
#: the text, so only the keys it seldom has are left - and "あ", to put it
#: away and bring this keyboard back. One row, under the menu row, where
#: a keyboard pinned to the bottom of the screen does not cover it.
_IME_ROWS: tuple[tuple[tuple[str, str, str, float], ...], ...] = (
    (("あ", "ime", "", 1.2), ("Esc", "key", "escape", 1), ("Tab", "key", "tab", 1),
     ("Ctrl", "mod", "ctrl", 1), ("Alt", "mod", "alt", 1), ("←", "key", "left", 1),
     ("↓", "key", "down", 1), ("↑", "key", "up", 1), ("→", "key", "right", 1)),
)
#: How long (seconds) the row outlasts the platform keyboard at most, waiting
#: for the window to get back the rows that keyboard covered.
IME_CLOSE_WAIT = 0.3

#: What Shift makes of a non-letter key (a US layout, as the config's key
#: names assume).
_SHIFTED = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&",
            "8": "*", "9": "(", "0": ")", "-": "_", "=": "+", "\\": "|", "`": "~",
            "[": "{", "]": "}", ";": ":", "'": '"', ",": "<", ".": ">", "/": "?"}

#: A button's icon (xefm/assets/control_panel/<name>.png: Material Icons,
#: Apache-2.0, fetched by tools/fetch_control_panel_icons.py), by what the
#: button runs - an action, or one of the panel's own kinds.
ICONS = {
    # The keyboard button: shown, and put away.
    ("keyboard", False): "keyboard", ("keyboard", True): "keyboard_hide",
    # The menu bar's menus, by their [menu] ID (the menu row).
    ("menu", "file"): "folder_open", ("menu", "edit"): "edit",
    ("menu", "go"): "explore", ("menu", "select"): "check_box",
    ("menu", "view"): "visibility", ("menu", "tools"): "build",
    ("menu", "help"): "help_outline",
}


def menu_icon(menu_id: str) -> Any:
    """A menu bar entry's icon (``MenuItem.icon``) for the menu ``menu_id``
    (its ``[menu]`` ID): a callable tinting it to the label's color, or None
    when ICONS has none."""
    name = ICONS.get(("menu", menu_id))
    if name is None:
        return None
    return lambda color: tinted_icon(name, color)


def wanted(config: Any, capabilities: Any) -> bool:
    """Whether the control panel should open for this config and backend."""
    setting = getattr(config, "CONTROL_PANEL", "auto")
    if setting == "auto":
        return bool(capabilities.supports("touch") and capabilities.supports("multi_window"))
    return bool(setting)


class ControlPanel:
    """Owns the secondary window and keeps it in step with the main one."""

    def __init__(self, app: "XeFMApp"):
        self.app = app
        self.window = None
        self.panel: Panel | None = None
        self.view: _ControlPanelView | None = None
        #: One touch screen shared with the panes (see single_touch_screen).
        self.single = False
        #: Shown; always so with a screen of its own. On one screen the
        #: keyboard, put away until the keyboard button or a text field asks.
        self.expanded = True
        #: Shown because the main window took typed text, or an agent asked a
        #: question: put away again after.
        self._expanded_for_text = False
        self._expanded_for_question = False
        #: The keyboard button at the main window's menu bar (one screen).
        self.keyboard_button = KeyboardButton(self)
        #: Out of the way while a physical keyboard is attached (one screen).
        self.hidden = False
        #: A physical keyboard was attached at the last look.
        self._keyboard_attached = False
        #: The screen on in the main window at the last look.
        self._last_screen: Any = None
        self._reopening = False
        #: touch_screens() when the window was opened (_reopen on a change).
        self._screens_seen: tuple = ()
        #: A _reopen already asked for: renders before it runs ask no more.
        self._reopen_pending = False
        #: The platform's own keyboard asked for (the keyboard's IME key).
        self.ime_on = False
        #: The menu bar along the window's top, on a screen of its own: the
        #: main window's menu, drawn and opened here.
        self.menu_bar: MenuBar | None = None
        #: The window's fill, under everything on it (_fit).
        self._backing = _Backing()
        #: The menu bar's colour over it, along the screen's top edge (_fit).
        self._menu_band = _MenuBand()
        #: Put away, and the window not yet given back the rows it covered:
        #: the one row is drawn meanwhile, not the whole keyboard squeezed
        #: into them. Cleared by the next RESIZE, or IME_CLOSE_WAIT.
        self.ime_closing = False
        self._ime_close_cancel: Any = None
        #: Whether the main window's focus took typed text at the last look:
        #: the keyboard comes up when that starts, not while it lasts.
        self._was_wanting = False

    # --- the window ------------------------------------------------------------

    def open(self) -> bool:
        """Open the window. False, logged, where the backend cannot."""
        backend = self.app.backend
        try:
            # It is driven by touch and never takes the keyboard: keys - and a
            # gamepad's buttons - stay with the panes.
            # One screen: docked under the panes, the keyboard put away.
            self.single = single_touch_screen(backend)
            self._screens_seen = touch_screens(backend)
            self.expanded = not self.single
            self.hidden = False
            self.window = backend.create_window(WINDOW_WIDTH,
                                                KEYBOARD_HEIGHT if self.single else WINDOW_HEIGHT,
                                                title=_tr.title("control_panel.title"),
                                                style=WindowStyle(activates=False))
        except Exception as e:  # CapabilityNotSupported, or a platform refusal
            logger.warning(f"Control panel not opened: {e}")
            return False
        self.panel = Panel(backend, theme=self.app.panel.theme, window=self.window)
        # The main window's legibility floor too: the status bar moves here,
        # and its accent-coloured parts (a job, the file clipboard) were drawn
        # as they are - on a theme whose status bar is the accent, invisible.
        self.panel.auto_ink = self.app.panel.auto_ink
        if self.view is None:
            self.view = _ControlPanelView(self)
        if self.menu_bar is None:
            self.menu_bar = MenuBar(self.app.menu_bar.menu, height=TOUCH_MENU_HEIGHT)
        if self.single:
            self._resize(0)
        self._fit()
        self.window.on_event = self._on_event
        self.window.on_close = self._on_close
        if not self._reopening:
            # Follow the main window: whatever repaints it may have changed
            # what this one shows (the cursor, the selection, a job).
            main_render = self.app.panel.render

            def render_both() -> None:
                main_render()
                self.render()

            self.app.panel.render = render_both
            # The menu bar's and the window's tabs' place is here now - on one
            # screen they stay at the top, the keyboard button beside the bar -
            # and the log goes on the Activity screen (LOG_PLACEMENT 'auto').
            self._place_chrome()
            logger.info("Control panel opened")
        else:
            self._place_chrome()
        self.render()
        return True

    def _place_chrome(self) -> None:
        """The menu bar: here with a screen of our own, at the top of the main
        window on one screen (the keyboard button at the status bar's right
        end). The window's tabs stay at the top of the main window either way."""
        self.app.move_chrome_to_control_panel(
            True, keyboard_button=self.keyboard_button if self.single else None)

    def _relocate(self) -> None:
        """A screen came or went, or the panes moved to the other display
        (xefm/screen_layout.py): move the window there (its platform options
        updated, the same handle) and fold or unfold it to match."""
        self._reopen_pending = False
        if self.window is None:
            return
        update = self.window.update_platform_options
        backend = self.app.backend
        single = single_touch_screen(backend)
        try:
            update({"android": {"display": None}})
        except Exception as e:  # noqa: BLE001 - a platform refusal: open it afresh
            logger.warning(f"Control panel not moved ({e}); opening it again")
            self._reopen()
            return
        # Turned round (still one screen): a shown keyboard stays shown, at
        # its height for the screen as it is now.
        kept = single and self.single and self.expanded and not self.hidden
        self.single = single
        self.expanded = not single or kept
        if not kept:
            self._expanded_for_text = self._expanded_for_question = False
        self.hidden = False
        self._screens_seen = touch_screens(backend)
        if single:
            self._show_keyboard(kept)
        self._place_chrome()
        self._fit()
        logger.info("Control panel moved: %s", "one screen" if single else "a screen of its own")
        self.render()

    def _reopen(self) -> None:
        """A screen came or went, or the panes moved to the other one: open
        the window again where it now belongs (on a screen of its own, or
        docked under the panes)."""
        self._reopen_pending = False
        if self.window is None:
            return
        self._reopening = True
        try:
            window, self.window = self.window, None
            window.on_close = None
            window.close()
            if self.panel is not None:
                screen_edge.unregister(self.panel)
            self.open()
        finally:
            self._reopening = False
        logger.info("Control panel moved: %s", "one screen" if self.single else "a screen of its own")

    def _fit(self) -> None:
        """On a screen of our own the menu bar along the top, the main
        window's status bar along the bottom (``app.status``: what the file
        manager, a session or a full-window viewer says and offers), the view
        - the keyboard - between; on one screen the view alone."""
        w, h = self.window.size_units
        status = self.app.status
        # On a screen of its own this window is what a finger works; the
        # panes' screen is mostly looked at and keeps its denser rows. Docked
        # under the panes, both are tapped (PuiKit's tap_height, #1155).
        self.app.panel.tap_targets = self.single
        # Its edges are a screen's: on a screen of its own all four, docked
        # under the panes all but the top (xefm.screen_edge).
        window = self.window
        screen_edge.register(self.panel, lambda: window.size_units, top=not self.single)
        # The window's fill first: the menu bar and the status bar are
        # translucent on a theme with a scene, and over nothing they showed
        # darker than on the main window, their fades a band of another colour.
        self.panel.remove(self._backing)
        self.panel.add(self._backing, x=0, y=0, w=max(1.0, w), h=max(1.0, h))
        self.panel.remove(self.menu_bar)
        self.panel.remove(status)
        self.panel.remove(self.view)
        # Along the screen's edges (a touch device) the bars keep their room
        # (xefm.screen_edge): a band of the menu bar's own colour over it, the
        # status bar taller under its buttons (StatusBar.measure's height).
        room = screen_edge.room(self.app.backend)[1]
        self.panel.remove(self._menu_band)
        band_h = 0.0 if self.single else min(room, h)
        # A finger's height at least, whatever the font size (PuiKit's
        # tap_height; a smaller font makes a base unit fewer dp).
        tap = tap_height(self.panel)
        bar_h = 0.0 if self.single else min(max(TOUCH_MENU_HEIGHT, tap), max(0.0, h - band_h))
        status_h = 0.0 if self.single else min((touch_bar_height_for(tap) or TOUCH_BAR_HEIGHT) + room,
                                               max(0.0, h - band_h - bar_h))
        if band_h:
            self.panel.add(self._menu_band, x=0, y=0, w=max(1.0, w), h=band_h,
                           hints={"surface": "header"})
        if bar_h:
            self.panel.add(self.menu_bar, x=0, y=band_h, w=max(1.0, w), h=bar_h,
                           hints={"surface": "header"})
        bar_h += band_h
        if status_h:
            self.panel.add(status, x=0, y=h - status_h, w=max(1.0, w), h=status_h,
                           hints={"surface": "status"})
        self.panel.add(self.view, x=0, y=bar_h, w=max(1.0, w),
                       h=max(1.0, h - bar_h - status_h))

    def render(self) -> None:
        if self.panel is None or self.window is None or self.window.closed:
            return
        backend = self.app.backend
        if not self._reopening and (
                single_touch_screen(backend) != self.single
                or touch_screens(backend) != self._screens_seen):
            if not self._reopen_pending:
                self._reopen_pending = True
                self.app.panel.call_later(0, self._relocate)
            return
        self._follow_hardware_keyboard()
        self._follow_screen()
        self._follow_text_input()
        self._follow_questions()
        # The theme is the main window's: a switch replaces app.panel.theme, and
        # this window repaints with the main one (render_both), so it follows here.
        self.panel.theme = self.app.panel.theme
        # A config reload rebuilds the main window's menu: the bar here follows.
        menu = self.app.menu_bar.menu
        if self.menu_bar is not None and self.menu_bar.menu is not menu:
            self.menu_bar.set_menu(menu)
        self.panel.render()

    # --- what is on the main screen ---------------------------------------------

    def screen(self):
        screens = getattr(self.app, "_screens", None)
        return screens.current if screens is not None else None

    def screen_kind(self) -> str:
        """``files`` (the file manager or the Activity screen), ``terminal``
        or ``agent``: an agent's questions are answered here."""
        screen = self.screen()
        if screen is None or screen.session is None:
            return "files"
        from xefm.terminal_sessions import GROUP_AGENT
        return "agent" if screen.session.group == GROUP_AGENT else "terminal"

    def _follow_screen(self) -> None:
        screen = self.screen()
        if screen is not self._last_screen:
            # Another screen: what it takes text in is no change (a terminal
            # always does - the panel does not open up for it).
            self._last_screen = screen
            leaf = self.app.panel.focused_leaf()
            self._was_wanting = bool(getattr(leaf, "wants_text_input", False))

    def approvals(self) -> list:
        """The agent on screen's questions waiting on an answer."""
        screen = self.screen()
        session = getattr(screen, "session", None)
        view = getattr(session, "view", None)
        return [p for p in getattr(self.app, "pending_approvals", [])
                if view is not None and p.get("view") is view]

    # --- the keyboard shown or put away (one screen) ---------------------------

    @property
    def compact(self) -> bool:
        """Put away (one screen): the window takes nothing from the panes."""
        return self.single and not self.expanded

    def _resize(self, units: float) -> None:
        backend = self.app.backend
        base_w, base_h = backend.base_pixel_size
        frames = getattr(backend, "screen_frames", lambda: [])()
        width = frames[0][0][2] if frames else WINDOW_WIDTH * base_w
        self.window.resize_to_px(width, units * base_h)

    def _show_keyboard(self, on: bool) -> None:
        """Dock the keyboard at its height (DOCKED_KEYBOARD_SHARE of the screen), or
        put it away (0 tall)."""
        if not on:
            self._resize(0)
            return
        backend = self.app.backend
        frames = getattr(backend, "screen_frames", lambda: [])()
        if not frames:
            self._resize(KEYBOARD_HEIGHT)
            return
        _x, _y, w, h = frames[0][0]
        share = LANDSCAPE_KEYBOARD_SHARE if self.landscape else DOCKED_KEYBOARD_SHARE
        self.window.resize_to_px(w, share * min(w, h))

    @property
    def landscape(self) -> bool:
        """One screen held sideways (wider than tall): the keyboard's top row
        goes down its sides (_SIDE_KEYS) and the keyboard is lower."""
        if not self.single:
            return False
        frames = getattr(self.app.backend, "screen_frames", lambda: [])()
        if not frames:
            return False
        _x, _y, w, h = frames[0][0]
        return w > h

    def set_expanded(self, on: bool) -> None:
        """Show the docked keyboard, or put it away."""
        if not self.single or self.window is None:
            return
        if self.hidden:
            self.hidden = False
        elif self.expanded == on:
            return
        self.expanded = on
        self._expanded_for_text = self._expanded_for_question = False
        self._show_keyboard(on)
        self.app.panel.render()   # the button's face, then this window

    def toggle_keyboard(self) -> None:
        """The keyboard button: show the keyboard, or put it away."""
        self.set_expanded(self.compact or self.hidden)

    def _follow_hardware_keyboard(self) -> None:
        """One screen and a physical keyboard: the keyboard steps out of the
        way (the keyboard button brings it back)."""
        if not self.single:
            return
        probe = getattr(self.app.backend, "hardware_keyboard", None)
        attached = bool(probe()) if probe is not None else False
        came, self._keyboard_attached = attached and not self._keyboard_attached, attached
        if came and not self.hidden and not self._expanded_for_text \
                and not self._expanded_for_question:
            # When it comes: the button shows ours again over it.
            self.hidden = True
            self.expanded = False
            self._resize(0)
        elif not attached and self.hidden:
            self.hidden = False

    def _follow_text_input(self) -> None:
        """While the main window's focus takes typed text (a rename field, a
        search bar), a put-away keyboard comes up, and goes away again when
        that stops - unless a physical keyboard types it."""
        leaf = self.app.panel.focused_leaf()
        wants = bool(getattr(leaf, "wants_text_input", False))
        was, self._was_wanting = self._was_wanting, wants
        if wants and not was:
            if self.compact or self.hidden:
                probe = getattr(self.app.backend, "hardware_keyboard", None)
                if not (probe is not None and probe()):
                    self.set_expanded(True)
                    self._expanded_for_text = True
        elif not wants and was:
            if self._expanded_for_text:
                self.set_expanded(False)
            if self.ime_on:
                self.toggle_ime()   # the system keyboard goes with the field

    def _follow_questions(self) -> None:
        """An AI agent's question waiting on an answer comes up in the
        keyboard's place, put away or not (one screen), and goes away again
        once answered."""
        if not self.single:
            return
        asking = bool(self.approvals())
        if asking and (self.compact or self.hidden):
            self.set_expanded(True)
            self._expanded_for_question = True
        elif not asking and self._expanded_for_question:
            self.set_expanded(False)

    # --- what the buttons do -----------------------------------------------------

    def type_key(self, event) -> None:
        """Deliver a key from the keyboard to the main window, as the
        physical key would arrive. From the main loop rather than from inside
        this window's event handler, so everything it reaches sees the main
        window as the current one."""
        self.app.panel.call_later(0, lambda: self.app.on_event(event))

    def toggle_ime(self) -> None:
        """The platform's own keyboard (its IME) on or off - for what XeFM's
        keyboard does not type, kana-kanji conversion above all."""
        show = getattr(self.app.backend, "set_soft_keyboard", None)
        if show is None:
            return
        self.ime_on = not self.ime_on
        self._end_ime_closing()
        if not self.ime_on:
            self.ime_closing = True
            self._ime_close_cancel = self.app.panel.call_later(IME_CLOSE_WAIT, self._ime_closed)
        show(self.ime_on)

    def _end_ime_closing(self) -> None:
        if self._ime_close_cancel is not None:
            self._ime_close_cancel()
            self._ime_close_cancel = None
        self.ime_closing = False

    def _ime_closed(self) -> None:
        """The wait for the rows ran out (one screen: none to give back)."""
        self._ime_close_cancel = None
        if self.ime_closing:
            self.ime_closing = False
            self.render()

    def answer(self, pending: dict, label: str) -> None:
        """Answer an agent's question from the panel, as its dialog's button
        would."""
        box = pending.get("box")
        if box is not None:
            box.press(label)  # MessageBox.press
        self.app.panel.render()

    # --- the menu bar, on this window -------------------------------------------

    @property
    def menu_open(self) -> bool:
        """A menu is open on this window (the only layer it ever holds)."""
        return self.panel is not None and self.panel.has_layers

    def menus(self) -> list:
        """The menu bar's menus (File, Edit, ...), the live bar: what a
        config reload rebuilds, the items' ``when`` evaluated as they open."""
        bar = getattr(self.app.menu_bar, "menu", None)
        return [item for item in getattr(bar, "items", ()) if getattr(item, "submenu", None) is not None]

    def open_menu(self, index: int = 0) -> bool:
        """Open menu ``index``'s pulldown from the menu bar on this window, as
        the ``menu`` action (a key, a gamepad's button) does the main window's:
        ←/→ then walk the bar. False when the panel is not there to hold it,
        or shares one screen with the panes (the bar is the main window's)."""
        if (self.panel is None or self.window is None or self.window.closed
                or self.single or self.menu_bar is None):
            return False
        if self.menu_open:
            return True
        if not self.menu_bar.open_menu(index):
            # Not drawn yet: the bar opens from where it was drawn.
            self.render()
            if not self.menu_bar.open_menu(index):
                return False
        self.render()
        return True

    def menu_key(self, event) -> None:
        """A key that reached the main window while a menu is open here: the
        menu takes it, as the keyboard - or a gamepad, whose buttons arrive
        as keys there - drives a menu on the main window. The platform's Back
        closes it as Escape does."""
        if event.key == "back" and not event.modifiers:
            from puikit.event import Event
            event = Event(type=EventType.KEY, key="escape")
        self.panel.dispatch_event(event)
        self.app.panel.render()   # an item ran: the main window follows, then this one

    def close_menu(self) -> None:
        """Close the open menu, submenus and all (Escape, one level at a time)."""
        from puikit.event import Event
        for _ in range(16):
            if not self.menu_open:
                break
            self.panel.dispatch_event(Event(type=EventType.KEY, key="escape"))

    def _on_event(self, event) -> None:
        if event.type is EventType.RESIZE:
            self._end_ime_closing()
            self._fit()
        had_menu = self.menu_open
        self.panel.dispatch_event(event)
        if had_menu and not self.menu_open:
            self.app.panel.render()   # an item ran: the main window follows, then this one
        else:
            self.render()

    def _on_close(self) -> None:
        if self.panel is not None:
            screen_edge.unregister(self.panel)
        self.app.panel.tap_targets = True
        self.app.move_chrome_to_control_panel(False)
        self.window = None
        self.panel = None


class _Backing(Widget):
    """The control panel's fill under its bars and its keyboard: the main
    window's background as seen (_surface)."""

    focusable = False

    def draw(self, ctx) -> None:
        w, h = ctx.size_units
        ctx.fill_rect(0, 0, w, h, Style(bg=_surface(ctx.theme)))

    def handle_event(self, event) -> bool:
        return False


class _MenuBand(Widget):
    """The screen edge's room over the menu bar (xefm.screen_edge): filled as
    the bar fills itself - its ``popup_bg`` in a ``header`` slot - so the bar
    reads as reaching the screen's top."""

    focusable = False

    def draw(self, ctx) -> None:
        w, h = ctx.size_units
        ctx.fill_rect(0, 0, w, h, Style(bg=ctx.theme.popup_bg))

    def handle_event(self, event) -> bool:
        return False


class _ControlPanelView(Widget):
    """The keyboard - or an agent's question in the keyboard's place."""

    def __init__(self, owner: ControlPanel):
        self.owner = owner
        self._hits: list[tuple[float, float, float, float, Any]] = []
        #: The keyboard's modifiers that are on: one-shot ones, cleared after
        #: a key, and the locked ones (double-tapped), which stay on.
        self.mods: set[str] = set()
        self.locked_mods: set[str] = set()
        #: The last modifier tapped and when, to tell a double tap.
        self._mod_tap: tuple[str, float] | None = None
        #: The target under the finger while it is down: its rectangle, drawn
        #: pressed, and what it does (None for a key, which types on the
        #: press). Cleared when the finger slides off it or the platform
        #: cancels.
        self._pressed: tuple[float, float, float, float] | None = None
        self._pressed_what: Any = None
        #: What the coming MOUSE_CLICK runs: the pressed target, if the finger
        #: came up still on it. The Panel sends the click only for a press it
        #: did not see cancelled, so a scroll that began on a button runs
        #: nothing.
        self._armed: Any = None
        self._released = False
        #: Cancels the held key's next repeat (_start_repeat), or None.
        self._repeat_cancel: Any = None

    def menu_rect(self, index: int) -> tuple[float, float, float, float] | None:
        """Where menu ``index``'s button was drawn last, or None."""
        return next((h[:4] for h in self._hits if h[4] == ("menu", index)), None)

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        theme = ctx.theme
        w, h = ctx.size_units
        self._hits = []
        ctx.fill_rect(0, 0, w, h, Style(bg=_surface(theme)))
        if self.owner.compact or self.owner.hidden:
            return
        # The keyboard fills the view: on a screen of its own the menu bar is
        # over it (ControlPanel._fit), on one screen the main window's bar is.
        # Along the screen's edges it keeps their room (xefm.screen_edge):
        # its sides, and its bottom where it is docked at the screen's.
        rows = layout(h)
        edge_l, _t, edge_r, edge_b = screen_edge.sides(ctx)
        top, bottom = rows.top, rows.bottom - edge_b
        kw, kx = max(1.0, w - edge_l - edge_r), edge_l
        if self.owner.approvals():
            # An agent's question takes the keyboard's place until answered.
            self._draw_approval(ctx, w, top, bottom)
        elif self.owner.ime_on or self.owner.ime_closing:
            # The platform's keyboard types into the main window, its field
            # in sight there; only the keys it seldom has stay.
            self._draw_keyboard(ctx, kw, top, min(bottom, top + rows.ime_h),
                                rows=_IME_ROWS, x0=kx)
        elif self.owner.landscape:
            # Held sideways, the top row goes down the sides.
            self._draw_keyboard(ctx, kw, top, bottom,
                                rows=_KEYBOARD_ROWS[1:], sides=_SIDE_KEYS, x0=kx)
        else:
            self._draw_keyboard(ctx, kw, top, bottom, x0=kx)

    def _draw_buttons(self, ctx, rows, w: float, top: float, bottom: float,
                      kind: str) -> None:
        """Rows of (label, value) as buttons; a tap is (kind, value)."""
        if not rows:
            return
        theme = ctx.theme
        gap = 0.5
        row_h = max(1.5, (bottom - top - gap * (len(rows) - 1)) / len(rows))
        style = Style(fg=theme.button_text, attr=TextAttribute.BOLD)
        for r, row in enumerate(rows):
            cols = len(row)
            bw = (w - gap * (cols + 1)) / cols
            y = top + r * (row_h + gap)
            faces = [(label, self._icon(kind, value, theme.button_text))
                     for label, value in row]
            # A row whose labels do not all fit beside their icons (a phone
            # held upright) shows icons alone - all of them, so the row reads
            # as one kind of button rather than one label among pictures.
            bare = any(icon is not None and not self._fits_beside(ctx, bw, row_h, label, style)
                       for label, icon in faces)
            for c, ((_label, value), (label, icon)) in enumerate(zip(row, faces)):
                x = gap + c * (bw + gap)
                bg = theme.button_bg
                if self._pressed == (x, y, bw, row_h):
                    bg = _pressed_face(theme, bg)
                ctx.round_rect(x, y, bw, row_h, Style(bg=bg), radius=BUTTON_RADIUS,
                               hints={"fill": True})
                self._draw_face(ctx, x, y, bw, row_h, label, style, icon, bare=bare, face=bg)
                self._hits.append((x, y, bw, row_h, (kind, value)))

    def _icon(self, kind: str, value: Any, color: tuple) -> Any:
        """The icon of a button of ``kind`` (a menu's, by its ID), from ICONS;
        None where the backend draws no images, or ICONS has none."""
        caps = getattr(self.owner.app.backend, "capabilities", None)
        if caps is None or not caps.supports("images"):
            return None
        name = ICONS.get((kind, value if kind == "menu" else None))
        return tinted_icon(name, color) if name else None

    def _icon_aspect(self) -> float:
        """A base unit is not square (about twice as tall as it is wide): an
        icon ``size`` units tall is ``size * aspect`` units wide."""
        base_w, base_h = self.owner.app.backend.base_pixel_size
        return base_h / base_w if base_w else 1.0

    def _fits_beside(self, ctx, bw: float, bh: float, label: str, style: Style) -> bool:
        """Whether ``label`` fits whole beside its icon on a ``bw`` x ``bh``
        button (always, on a tall one: the label goes under the icon)."""
        if bh >= 2.6:
            return True
        width = min(bh * 0.6, 1.3) * self._icon_aspect()
        return ctx.measure_text(label, style) <= bw - width - 0.9

    def _draw_face(self, ctx, x: float, y: float, bw: float, bh: float, label: str,
                   style: Style, icon: Any, bare: bool = False,
                   face: tuple | None = None) -> None:
        """A button's icon and label: the icon over the label on a tall button,
        beside it on a short one - or alone there, ``bare`` (its row's labels
        do not all fit) - the label alone without an icon. ``face`` is the
        button's fill, the label's background: it sits on the face, not on
        the panel's surface, and is inked against it."""
        if face is not None:
            style = replace(style, bg=face)
        if icon is None:
            label = _elide_end(ctx, label, bw - 0.4, style)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (bw - tw) / 2), y + (bh - 1) / 2, label, style, over_fill=face is not None)
            return
        aspect = self._icon_aspect()
        if bh >= 2.6:
            size = min(bh - 1.6, bw * 0.5 / aspect, 2.4)
            top = y + (bh - size - 1.1) / 2
            ctx.draw_image(x + (bw - size * aspect) / 2, top, icon,
                           hints={"w": size * aspect, "h": size, "fit": "contain", "alt": ""})
            label = _elide_end(ctx, label, bw - 0.4, style)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (bw - tw) / 2), top + size + 0.1, label, style, over_fill=face is not None)
            return
        size = min(bh * 0.6, 1.3)
        width = size * aspect
        if bare:
            # A narrow screen (a phone held upright): the icon alone says more
            # than the label's first letter and an ellipsis.
            ctx.draw_image(x + (bw - width) / 2, y + (bh - size) / 2, icon,
                           hints={"w": width, "h": size, "fit": "contain", "alt": ""})
            return
        tw = ctx.measure_text(label, style)
        left = x + max(0.2, (bw - width - 0.5 - tw) / 2)
        ctx.draw_image(left, y + (bh - size) / 2, icon,
                       hints={"w": width, "h": size, "fit": "contain", "alt": ""})
        ctx.draw_text(left + width + 0.5, y + (bh - 1) / 2, label, style, over_fill=face is not None)

    def _draw_keyboard(self, ctx, w: float, top: float, bottom: float,
                       rows: tuple = _KEYBOARD_ROWS, sides: tuple = (),
                       x0: float = 0.0) -> None:
        """``rows`` of keys from ``top`` to ``bottom``, ``w`` wide from ``x0``;
        with ``sides`` (left, right), a column of keys down each side of them,
        _SIDE_UNITS wide."""
        theme = ctx.theme
        gap = 0.3
        row_h = (bottom - top - gap * (len(rows) - 1)) / len(rows)
        if row_h <= 0:
            return
        shift = "shift" in self.mods
        # A base unit is about twice as tall as it is wide: the gap between
        # two keys side by side is as long on screen as the one between rows.
        hgap = gap * self._icon_aspect()
        fonts: dict[float, tuple[Font, float]] = {}

        def cap_font(scale: float) -> tuple[Font, float]:
            # The caps' font at ``scale`` and its line height, smaller where
            # the row is too short to hold it.
            if scale not in fonts:
                font = Font(size=KEY_TEXT_PT * scale, weight=FontWeight.BOLD, monospace=True)
                line_h = ctx.font_metrics(Style(font=font)).line_height
                if line_h > row_h:
                    font = Font(size=font.size * row_h / line_h, weight=FontWeight.BOLD,
                                monospace=True)
                    line_h = row_h
                fonts[scale] = (font, line_h)
            return fonts[scale]
        def draw_key(x: float, y: float, kw: float, kh: float,
                     cap: str, kind: str, value: str) -> None:
            lit = (kind == "mod" and value in self.mods) or (kind == "ime" and self.owner.ime_on)
            bg = theme.accent if lit else theme.button_secondary_bg
            if self._pressed == (x, y, kw, kh):
                bg = _pressed_face(theme, bg)
            ctx.round_rect(x, y, kw, kh, Style(bg=bg), radius=KEY_RADIUS,
                           hints={"fill": True})
            # The face is the theme's secondary button, light on some
            # themes (Pelagic's shell white): the cap is inked against it.
            fg = ctx.ink(theme.button_text, on=bg)
            if kind == "mod" and value in self.locked_mods:
                # Locked: a bar along the bottom, as a Caps Lock light.
                ctx.round_rect(x + kw * 0.3, y + kh - 0.35, kw * 0.4, 0.15,
                               Style(bg=fg), radius=2.0,
                               hints={"fill": True})
            label = cap
            if kind == "char":
                label = _glyph(value, shift) if value != " " else ""
            font, line_h = cap_font(_CAP_SCALE.get(label, 1.0))
            icon_name = _CAP_ICONS.get(label)
            icon = tinted_icon(icon_name, tuple(fg)[:3]) if icon_name and ctx.images else None
            if icon is not None:
                s = _CAP_ICON_SCALE.get(label)
                ih = (min(line_h * 1.1 * s, kh * 0.9) if s
                      else min(line_h * 1.1, kh * 0.6))
                iw = ih * self._icon_aspect()
                ctx.draw_image(x + (kw - iw) / 2, y + (kh - ih) / 2, icon,
                               hints={"w": iw, "h": ih, "fit": "contain", "alt": label})
                self._hits.append((x, y, kw, kh, ("keyboard", (kind, value))))
                return
            # On the cap's face, which it was inked against: said as its
            # background, so nothing judges it against the panel's surface.
            style = Style(fg=fg, bg=bg, font=font)
            label = _elide_end(ctx, label, kw - 0.2, style)
            tw = ctx.measure_text(label, style)
            ty = y + (kh - line_h) / 2 - _CAP_RAISE.get(label, 0.0) * line_h
            ctx.draw_text(x + max(0.0, (kw - tw) / 2), ty, label, style, over_fill=True)
            self._hits.append((x, y, kw, kh, ("keyboard", (kind, value))))

        side_units = _SIDE_UNITS if sides else 0.0
        for r, row in enumerate(rows):
            units = sum(k[3] for k in row) + 2 * side_units
            # A key of width k spans k units and the k - 1 gaps inside it, so
            # a key starts at the same x on every row of equal units.
            unit_w = (w - hgap * (units + 1)) / units
            side_w = unit_w * side_units + hgap * (side_units - 1) if sides else 0.0
            x = x0 + hgap + (side_w + hgap if sides else 0.0)
            y = top + r * (row_h + gap)
            for cap, kind, value, width in row:
                kw = unit_w * width + hgap * (width - 1)
                if kind != "gap":
                    draw_key(x, y, kw, row_h, cap, kind, value)
                x += kw + hgap
        if sides:
            # Each column's keys share the keyboard's height, the gaps
            # between them as between rows.
            for column, left in zip(sides, (x0 + hgap, x0 + w - hgap - side_w)):
                n = len(column)
                kh = (bottom - top - gap * (n - 1)) / n
                for i, (cap, kind, value, _width) in enumerate(column):
                    draw_key(left, top + i * (kh + gap), side_w, kh, cap, kind, value)

    def _press_key(self, kind: str, value: str) -> None:
        """A key of the keyboard went down: into the main window."""
        from puikit.event import Event, char_key_event

        if kind == "mod":
            self._tap_mod(value)
            return
        if kind == "ime":
            self.owner.toggle_ime()
            return
        mods = frozenset(m for m in self.mods if m != "shift")
        shift = "shift" in self.mods
        self.mods = set(self.locked_mods)
        # Shift goes with the key, as from a physical keyboard: Shift+A is
        # "a" with Shift (a binding of its own), while a symbol's glyph has
        # Shift in it already and char_key_event drops it (Shift+1 is "!").
        held = mods | ({"shift"} if shift else set())
        if kind == "key":
            event = Event(type=EventType.KEY, key=value, modifiers=held)
        elif mods and value.isalpha():
            # A chord (Ctrl+C): the letter as a key, with no text to insert.
            event = Event(type=EventType.KEY, key=value.lower(), modifiers=held)
        else:
            event = char_key_event(_glyph(value, shift), held)
        self.owner.type_key(event)
        # Held, it repeats as a physical key does - the same key, its
        # one-shot modifiers with it.
        self._start_repeat(event)

    def _start_repeat(self, event) -> None:
        self._stop_repeat()
        panel = self.owner.app.panel

        def again() -> None:
            self.owner.type_key(event)
            self._repeat_cancel = panel.call_later(KEY_REPEAT_INTERVAL, again)

        self._repeat_cancel = panel.call_later(KEY_REPEAT_DELAY, again)

    def _stop_repeat(self) -> None:
        cancel, self._repeat_cancel = self._repeat_cancel, None
        if cancel is not None:
            cancel()

    def _tap_mod(self, value: str) -> None:
        """A modifier tapped: on for the next key, locked on by a second tap
        straight after, and off by the tap after that (or by a second tap
        that comes late)."""
        now = time.monotonic()
        last, self._mod_tap = self._mod_tap, (value, now)
        if value in self.locked_mods:
            self.locked_mods.discard(value)
            self.mods.discard(value)
        elif value in self.mods and last is not None and last[0] == value \
                and now - last[1] <= MOD_LOCK_TAP:
            self.locked_mods.add(value)
        elif value in self.mods:
            self.mods.discard(value)
        else:
            self.mods.add(value)

    def _draw_approval(self, ctx, w: float, top: float, bottom: float) -> None:
        """The agent's question waiting on an answer, and its answers as
        buttons, in the keyboard's place (concept section 6: approve with A,
        reject with B also works, on the dialog above)."""
        theme = ctx.theme
        pending = self.owner.approvals()
        if not pending:
            return
        first = pending[0]
        style = Style(fg=theme.text, attr=TextAttribute.BOLD)
        ctx.draw_text(0.5, top, _elide_end(ctx, str(first.get("tool", "")), w - 1.0, style), style)
        lines = str(first.get("text", "")).splitlines() or [""]
        y = top + 1.2
        body = Style(fg=theme.text)
        buttons_h = 2.5
        for line in lines:
            if y > bottom - buttons_h - 1.5:
                break
            ctx.draw_text(0.5, y, _elide_end(ctx, line, w - 1.0, body), body)
            y += 1
        if len(pending) > 1:
            ctx.draw_text(0.5, bottom - buttons_h - 1.2,
                          _tr.label("control_panel.more_approvals", count=len(pending) - 1),
                          Style(fg=theme.muted_text))
        row = tuple((label, (id(first), label)) for label in first.get("buttons", ()))
        self._draw_buttons(ctx, (row,), w, bottom - buttons_h, bottom, kind="approve")

    # --- input ---------------------------------------------------------------

    def handle_event(self, event) -> bool:
        """A key types on the press, for speed, and lights until the release.
        Everything else - a tab, a menu, an answer, More - shows pressed while
        the finger is on it and runs on the release, as a button does (a menu
        opened on the press would take the finger's release)."""
        t = event.type
        if t is EventType.MOUSE_DOWN:
            if event.button not in (None, "left"):
                return True   # a long press (another button): the key is held already
            self._stop_repeat()
            self._armed, self._released = None, False
            hit = self._hit(event.x, event.y)
            if hit is None:
                self._pressed = self._pressed_what = None
                return False
            rect, what = hit
            self._pressed = rect
            self._pressed_what = None if what[0] == "keyboard" else what
            if what[0] == "keyboard":
                self._press_key(kind=what[1][0], value=what[1][1])
            return True
        if t is EventType.MOUSE_DRAG:
            if self._pressed is not None and not _inside(self._pressed, event.x, event.y):
                self._stop_repeat()   # slid off the key
            if self._pressed_what is not None and not _inside(self._pressed, event.x, event.y):
                self._pressed = self._pressed_what = None
            return True
        if t is EventType.MOUSE_UP:
            self._stop_repeat()
            if event.button not in (None, "left"):
                return True
            pressed, what = self._pressed, self._pressed_what
            self._pressed = self._pressed_what = None
            self._released = True
            if (what is not None and not event.hints.get("cancel")
                    and _inside(pressed, event.x, event.y)):
                self._armed = what
            return True
        if t is EventType.MOUSE_CLICK:
            if self._released:  # the click that ends this widget's own press
                what, self._armed, self._released = self._armed, None, False
            else:               # a backend that sends bare clicks
                hit = self._hit(event.x, event.y)
                what = hit[1] if hit and hit[1][0] != "keyboard" else None
            if what is not None:
                self._activate(what)
            return True
        return False

    def _hit(self, x: float, y: float):
        """``(rectangle, what)`` of the target at ``x, y``, or None."""
        for hx, hy, hw, hh, what in self._hits:
            if hx <= x < hx + hw and hy <= y < hy + hh:
                return (hx, hy, hw, hh), what
        return None

    def _activate(self, what) -> None:
        kind, value = what
        owner = self.owner
        if kind == "approve":
            target, label = value
            for pending in owner.approvals():
                if id(pending) == target:
                    owner.answer(pending, label)
                    break


class KeyboardButton(Widget):
    """The keyboard button at the right end of a status bar - the main
    window's, a session's screen's, a full-window viewer's - on a single
    touch screen: a tap shows the docked keyboard or puts it away.
    Its icon says which a tap does; without images, its label."""

    def __init__(self, owner: ControlPanel):
        self.owner = owner
        self._pressed = False
        #: The colour of the bar it is drawn on (hint_bar.draw_touch_keyboard).
        self.base = None

    def draw(self, ctx) -> None:
        theme = ctx.theme
        w, h = ctx.size_units
        # On the bar it sits on (a status bar), whose colour it inks against.
        shown = not (self.owner.compact or self.owner.hidden)
        bg = self.base or getattr(ctx, "background", None) or theme.surface_bg("status") or theme.popup_bg
        chip = bool(self._pressed or shown)
        if chip:
            bg = theme.selection_bg if self._pressed else theme.button_secondary_bg
            ctx.round_rect(0.3, 0.1, w - 0.6, h - 0.2, Style(bg=bg), radius=CHIP_RADIUS,
                           hints={"fill": True})
        # Inked as the bar's labels are, against what is under it.
        fg = ctx.ink(theme.text, on=bg)
        icon = None
        caps = getattr(self.owner.app.backend, "capabilities", None)
        if caps is not None and caps.supports("images"):
            icon = tinted_icon(ICONS[("keyboard", shown)], fg)
        if icon is not None:
            base_w, base_h = self.owner.app.backend.base_pixel_size
            size = min(h - 0.4, 1.4)
            width = size * (base_h / base_w if base_w else 1.0)
            ctx.draw_image((w - width) / 2, (h - size) / 2, icon,
                           hints={"w": width, "h": size, "fit": "contain",
                                  "alt": _tr.button("control_panel.keyboard")})
            return
        # On the colour it was inked against, said as its background.
        style = Style(fg=fg, bg=bg)
        label = _elide_end(ctx, _tr.button("control_panel.keyboard"), w - 0.4, style)
        ctx.draw_text(max(0.0, (w - ctx.measure_text(label, style)) / 2), (h - 1) / 2, label, style,
                      over_fill=chip)

    def handle_event(self, event) -> bool:
        """Pressed while the finger is on it; toggles on the release."""
        t = event.type
        if t is EventType.MOUSE_DOWN:
            self._pressed = True
            return True
        if t is EventType.MOUSE_UP:
            self._pressed = False
            return True
        if t is EventType.MOUSE_CLICK:
            self._pressed = False
            self.owner.toggle_keyboard()
            return True
        return False


def _glyph(value: str, shift: bool) -> str:
    """What a character key types: its shifted glyph, or itself."""
    if shift:
        return value.upper() if value.isalpha() else _SHIFTED.get(value, value)
    return value


def backdrop(theme) -> tuple:
    """What the window looks like behind its surfaces: the theme's animated
    background on the whole (its ``ambient`` colour) where it has one, else
    its page colour - what a surface drawn without the scene under it stands
    on, so it looks of a piece with the main window."""
    ambient = theme.extras.get("ambient")
    if ambient is not None:
        return tuple(ambient)[:3]
    return tuple(theme.surface_bg("content") or (30, 30, 38))[:3]


def seen_color(theme, color) -> tuple:
    """``color``, filled on the main window, as it is seen: over the
    background at the theme's ``opacity`` where the theme has one (the bars
    are translucent over the scene); else as it is."""
    color = tuple(color or theme.surface_bg("content") or (30, 30, 38))[:3]
    opacity = theme.extras.get("opacity", 1.0)
    if theme.extras.get("background") is None or opacity >= 1.0:
        return color
    under = backdrop(theme)
    return tuple(round(u + (c - u) * opacity) for u, c in zip(under, color))


def menu_bar_color(theme) -> tuple:
    """The menu bar as it is seen: what the band under Android's status bar
    is filled with, so the two read as one. Two fills make it - its slot's
    ``header`` surface, then PuiKit's MenuBar's own ``popup_bg`` over that -
    each translucent over the scene at the theme's ``opacity``."""
    header = seen_color(theme, theme.surface_bg("header"))
    opacity = theme.extras.get("opacity", 1.0)
    if theme.extras.get("background") is None or opacity >= 1.0:
        return tuple(theme.popup_bg)[:3]
    top = tuple(theme.popup_bg)[:3]
    return tuple(round(u + (c - u) * opacity) for u, c in zip(header, top))


def _surface(theme) -> tuple:
    """The control panel's fill: the main window's background as seen, so the
    keyboard (docked under the panes, or on a screen of its own) looks of a
    piece with it - on a theme with a scene, its ambient colour rather than
    the page colour the scene covers."""
    return backdrop(theme)


def _inside(rect, x: float, y: float) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def _pressed_face(theme, color):
    """A fill while a finger holds it: moved a quarter of the way toward the
    text color, so it lightens on a dark theme and darkens on a light one -
    on a touchscreen there is no hover state for it to be confused with, and
    the change has to show around the finger."""
    text = theme.text
    return tuple(round(c + (t - c) * 0.25) for c, t in zip(color[:3], text[:3]))


def _elide_end(ctx, text: str, avail: float, style: Style) -> str:
    """``text`` cut at the end with "…" to fit ``avail``."""
    if avail <= 0 or ctx.measure_text(text, style) <= avail:
        return text
    while text and ctx.measure_text(text + "…", style) > avail:
        text = text[:-1]
    return text + "…"
