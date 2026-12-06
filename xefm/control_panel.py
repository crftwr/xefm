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

Along its top, the window's tabs (the file manager, the Activity screen and
each session) choose what the main window shows. Under them, whatever is on
screen, the menu bar laid out for a finger - its menus as one row of
buttons, each opening its pulldown here - over the keyboard; an AI agent's
question waiting on an answer takes the keyboard's place until it is
answered. Every button and menu item runs what the key bound to it would.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, NamedTuple

from puikit import EventType, Panel, Style, TextAttribute, WindowStyle
from puikit.font import Font, FontWeight
from puikit.widgets import Widget
from puikit.widgets.base import CONTROL_HEIGHT

from xefm.i18n import core as _tr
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
#: the smaller faces - tabs, the text field, a held row.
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
#: Caps raised by this share of their line height: the face draws ← and →
#: low, about 0.12 em under the middle of "a" and of ↑.
_CAP_RAISE = dict.fromkeys("←→", 0.09)

#: The window's rows, as shares of its height - the screen's, where the panel
#: has a screen of its own - so the font size changes the text in them, not
#: how much of the screen each takes: the window's tabs, the menu row, the
#: keyboard (all its rows, at the bottom) and the margin under it. Each keeps
#: the text it holds whole at least (``*_MIN``, base units), so a big font on
#: a small window grows a row rather than cutting its text; the keyboard takes
#: what is left then.
SESSION_SHARE = 0.06
MENU_SHARE = 0.10
KEYBOARD_SHARE = 0.72
MARGIN_SHARE = 0.02
#: What stays of the keyboard while the platform's own is up (_IME_ROWS).
IME_SHARE = 0.12
ROW_MIN = 1.3
MENU_MIN = 1.5
MARGIN_MIN = 0.3
IME_MIN = 1.5


class Layout(NamedTuple):
    """Where the window's rows go, in base units, for a window ``h`` tall."""
    session_h: float
    content_top: float   # the menu row's top
    bottom: float        # the keyboard's bottom: the margin is under it
    menu_h: float
    keyboard_h: float
    ime_h: float


def layout(h: float) -> Layout:
    session_h = max(ROW_MIN, h * SESSION_SHARE)
    gap = max(0.2, h * 0.01)
    return Layout(session_h=session_h, content_top=session_h + gap,
                  bottom=h - max(MARGIN_MIN, h * MARGIN_SHARE),
                  menu_h=max(MENU_MIN, h * MENU_SHARE),
                  keyboard_h=h * KEYBOARD_SHARE,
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
        #: The menu row's menu open on this window, None for the whole bar.
        self._menu_index: int | None = None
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
        if self.view is None:
            self.view = _ControlPanelView(self)
        self.panel.add(self.view, x=0, y=0, w=1, h=1)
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
        """The menu bar and the window's tabs: here with a screen of our own,
        at the top of the main window on one screen (the keyboard button at
        the bar's right end)."""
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
            self.open()
        finally:
            self._reopening = False
        logger.info("Control panel moved: %s", "one screen" if self.single else "a screen of its own")

    def _fit(self) -> None:
        w, h = self.window.size_units
        self.panel.remove(self.view)
        self.panel.add(self.view, x=0, y=0, w=max(1.0, w), h=max(1.0, h))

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

    def show_screen(self, index: int) -> None:
        screens = self.app._screens.tabs()
        if 0 <= index < len(screens):
            self.app._show_screen(screens[index])
            self.app.panel.render()

    def run(self, action: str) -> None:
        """Run ``action`` as its key would, then repaint both windows."""
        self.app._menu(action)
        self.render()

    # --- the menu bar, on the menu row ----------------------------------------

    @property
    def menu_open(self) -> bool:
        """A menu is open on this window (the only layer it ever holds)."""
        return self.panel is not None and self.panel.has_layers

    def menus(self) -> list:
        """The menu bar's menus (File, Edit, ...), the live bar: what a
        config reload rebuilds, the items' ``when`` evaluated as they open."""
        bar = getattr(self.app.menu_bar, "menu", None)
        return [item for item in getattr(bar, "items", ()) if getattr(item, "submenu", None) is not None]

    def open_menu(self, index: int | None = None,
                  rect: tuple[float, float, float, float] | None = None) -> bool:
        """Open a menu on this window: menu ``index``'s pulldown under its
        button ``rect`` (a tap on the menu row), or with ``index`` None the
        whole bar as one menu - the menus as its rows, each opening to the
        side - which a gamepad walks with the D-pad (the ``menu`` action).
        False when the panel is not there to hold it."""
        if self.panel is None or self.window is None or self.window.closed or self.single:
            return False   # one screen: the bar is the main window's
        if self.menu_open:
            return True
        menus = self.menus()
        if index is None:
            from puikit import Menu
            menu = Menu(*menus)
        elif 0 <= index < len(menus):
            menu = menus[index].submenu
        else:
            return False
        if rect is None and index is not None:
            rect = self.view.menu_rect(index)
        self._menu_index = index
        if rect is not None:
            x, y = rect[0], rect[1] + rect[3]
        else:
            x, y = 0.5, layout(self.window.size_units[1]).content_top
        # The menu hangs from the menu row and never rises over it: a long
        # one scrolls below the row.
        self.panel.popup_menu(menu, x, y, top=y)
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
        if not (event.key in ("left", "right") and not event.modifiers
                and self._step_menus(1 if event.key == "right" else -1)):
            self.panel.dispatch_event(event)
        self.app.panel.render()   # an item ran: the main window follows, then this one

    def _step_menus(self, step: int) -> bool:
        """→ or ← in an open menu, when it leaves the menu rather than entering
        or backing out of a submenu: True when handled here. A pulldown from
        the menu row walks the row, as a menu bar's does (PuiKit's popup takes
        → on a row with no submenu as a context menu's - running the row - and
        this is not one). In the whole bar (``menu``) → on such a row does
        nothing, and ← is PuiKit's (back, then closed)."""
        top = self.panel.top_layer()
        items = getattr(getattr(top, "menu", None), "items", ())
        cursor = getattr(top, "cursor", -1)
        entry = items[cursor] if 0 <= cursor < len(items) else None
        if step > 0:
            if (getattr(entry, "submenu", None) is not None
                    and entry.is_enabled()):
                return False   # → enters it
        elif getattr(top, "parent", None) is not None:
            return False       # ← backs out of a submenu
        index = self._menu_index
        if index is None:
            return step > 0
        menus = self.menus()
        if not menus:
            return False
        self.close_menu()
        self.open_menu((index + step) % len(menus))
        return True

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
        self.app.move_chrome_to_control_panel(False)
        self.window = None
        self.panel = None


class _ControlPanelView(Widget):
    """The window's tabs, the menu row, and the keyboard - or an agent's
    question in the keyboard's place."""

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
        rows = layout(h)
        bottom = rows.bottom
        if self.owner.single:
            # One screen: the menu bar and the tabs are at the top of the
            # main window; this is the keyboard alone, filling the window.
            top = max(0.3, h * 0.03)
            rows = rows._replace(keyboard_h=bottom - top)
        else:
            self._draw_sessions(ctx, w, rows)
            top = rows.content_top
            # The menus along the top, whatever is on screen: the menu bar is
            # every screen's, its items' ``when`` saying what each can do there.
            self._draw_menu_row(ctx, w, top, top + rows.menu_h)
            top += rows.menu_h + max(0.4, h * 0.015)
        if self.owner.approvals():
            # An agent's question takes the keyboard's place until answered.
            self._draw_approval(ctx, w, top, bottom)
        elif self.owner.ime_on or self.owner.ime_closing:
            # The platform's keyboard types into the main window: the field
            # shown is the one it fills.
            text = self._field_text()
            if text is not None:
                top = self._draw_field(ctx, w, top, text[0], text[1])
            self._draw_keyboard(ctx, w, top, min(bottom, top + rows.ime_h),
                                rows=_IME_ROWS)
        else:
            text = self._field_text()
            if text is not None:
                top = self._draw_field(ctx, w, top, text[0], text[1])
            # Its share of the window, at the bottom under the thumbs; less
            # when the rows above leave less. Held sideways, the top row goes
            # down the sides.
            if self.owner.landscape:
                self._draw_keyboard(ctx, w, max(top, bottom - rows.keyboard_h), bottom,
                                    rows=_KEYBOARD_ROWS[1:], sides=_SIDE_KEYS)
            else:
                self._draw_keyboard(ctx, w, max(top, bottom - rows.keyboard_h), bottom)

    def _draw_sessions(self, ctx, w: float, rows: Layout) -> None:
        """The window's tabs (concept 5.3): the file manager and each session;
        a tap shows one on the main screen, + starts a shell."""
        app = self.owner.app
        theme = ctx.theme
        try:
            chips, current = app._window_tabs()
        except Exception:
            chips, current = [], 0
        plus_w = 2.6
        row_h = rows.session_h
        ty = (row_h - 1) / 2
        n = max(1, len(chips))
        chip_w = min(14.0, (w - plus_w) / n)
        for i, chip in enumerate(chips):
            x = i * chip_w
            on = i == current
            rect = (x, 0.0, chip_w, row_h)
            bg = _pressed_face(theme, _surface(theme)) if self._pressed == rect else (
                theme.button_secondary_bg if on else None)
            if bg is not None:
                ctx.round_rect(x + 0.15, 0.05, chip_w - 0.3, row_h - 0.1,
                               Style(bg=bg), radius=CHIP_RADIUS, hints={"fill": True})
            fg = theme.text if on else theme.muted_text
            style = Style(fg=ctx.ink(fg, on=bg) if bg is not None else fg,
                          attr=TextAttribute.BOLD if on else TextAttribute.NORMAL)
            label = f"{chip.lead} {chip.label}".strip()
            ctx.draw_text(x + 0.5, ty, _elide_end(ctx, label, chip_w - 1.0, style), style)
            self._hits.append((*rect, ("screen", i)))
        x = w - plus_w
        rect = (x, 0.0, plus_w, row_h)
        if self._pressed == rect:
            ctx.round_rect(x + 0.15, 0.05, plus_w - 0.3, row_h - 0.1,
                           Style(bg=_pressed_face(theme, _surface(theme))), radius=CHIP_RADIUS, hints={"fill": True})
        style = Style(fg=theme.muted_text, attr=TextAttribute.BOLD)
        ctx.draw_text(x + (plus_w - ctx.measure_text("+", style)) / 2, ty, "+", style)
        self._hits.append((*rect, ("new_session", None)))

    def _draw_menu_row(self, ctx, w: float, top: float, bottom: float) -> None:
        """The menu row: the menu bar's entries in one row of
        buttons, each opening its pulldown under it (``("menu", index)``)."""
        from xefm.i18n import ident
        menus = self.owner.menus()
        if not menus:
            return
        theme = ctx.theme
        cols = len(menus)
        gap = 0.3 * self._icon_aspect()   # as long on screen as the keyboard's
        bw = (w - gap * (cols + 1)) / cols
        bh = bottom - top
        style = Style(fg=theme.button_text, attr=TextAttribute.BOLD)
        faces = [(item.label, self._icon("menu", ident(item.label), theme.button_text))
                 for item in menus]
        # Labels that do not all fit beside their icons (a phone held upright)
        # leave the icons alone, all of them.
        bare = any(icon is not None and not self._fits_beside(ctx, bw, bh, label, style)
                   for label, icon in faces)
        for i, (label, icon) in enumerate(faces):
            x = gap + i * (bw + gap)
            bg = theme.button_bg
            if self._pressed == (x, top, bw, bh):
                bg = _pressed_face(theme, bg)
            ctx.round_rect(x, top, bw, bh, Style(bg=bg), radius=BUTTON_RADIUS, hints={"fill": True})
            self._draw_face(ctx, x, top, bw, bh, label, style, icon, bare=bare)
            self._hits.append((x, top, bw, bh, ("menu", i)))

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
                self._draw_face(ctx, x, y, bw, row_h, label, style, icon, bare=bare)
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
                   style: Style, icon: Any, bare: bool = False) -> None:
        """A button's icon and label: the icon over the label on a tall button,
        beside it on a short one - or alone there, ``bare`` (its row's labels
        do not all fit) - the label alone without an icon."""
        if icon is None:
            label = _elide_end(ctx, label, bw - 0.4, style)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (bw - tw) / 2), y + (bh - 1) / 2, label, style)
            return
        aspect = self._icon_aspect()
        if bh >= 2.6:
            size = min(bh - 1.6, bw * 0.5 / aspect, 2.4)
            top = y + (bh - size - 1.1) / 2
            ctx.draw_image(x + (bw - size * aspect) / 2, top, icon,
                           hints={"w": size * aspect, "h": size, "fit": "contain", "alt": ""})
            label = _elide_end(ctx, label, bw - 0.4, style)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (bw - tw) / 2), top + size + 0.1, label, style)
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
        ctx.draw_text(left + width + 0.5, y + (bh - 1) / 2, label, style)

    def _field_text(self) -> tuple[str, int] | None:
        """What the focused text field in the main window holds, and where its
        cursor is - shown over the keyboard (input mode, concept section 7).
        None for a terminal, whose line is on the main screen, and on one
        screen, where the field itself is in sight above the keyboard."""
        if self.owner.single:
            return None
        leaf = self.owner.app.panel.focused_leaf()
        text = getattr(leaf, "text", None)
        if not isinstance(text, str) or getattr(leaf, "palette_context", None):
            return None
        cursor = getattr(leaf, "cursor", None)
        return text, cursor if isinstance(cursor, int) else len(text)

    def _draw_field(self, ctx, w: float, top: float, text: str, cursor: int) -> float:
        theme = ctx.theme
        ctx.round_rect(0.3, top, w - 0.6, 1.3, Style(bg=theme.button_secondary_bg),
                       radius=CHIP_RADIUS, hints={"fill": True})
        style = Style(fg=ctx.ink(theme.text, on=theme.button_secondary_bg))
        # The caret is a drawn mark, not a glyph in the text: a "▏" between
        # Japanese characters fell back to a CJK font that gave it a full-width
        # advance, leaving a blank cell after the bar.
        shown = _elide_start(ctx, text, w - 1.6, style)
        dropped = len(text) - len(shown) + (1 if shown != text else 0)
        if cursor < dropped:
            # The caret sits in the elided head: show the head instead.
            shown = _elide_end(ctx, text, w - 1.6, style)
            dropped = 0
        ctx.draw_text(0.8, top + 0.15, shown, style)
        lead = shown[:1] if dropped else ""
        caret_x = 0.8 + ctx.measure_text(lead + text[dropped:cursor], style)
        ctx.draw_caret(caret_x, top + 0.15, height=1.0, theme=theme,
                       on=theme.button_secondary_bg)
        return top + 1.6

    def _draw_keyboard(self, ctx, w: float, top: float, bottom: float,
                       rows: tuple = _KEYBOARD_ROWS, sides: tuple = ()) -> None:
        """``rows`` of keys from ``top`` to ``bottom``; with ``sides`` (left,
        right), a column of keys down each side of them, _SIDE_UNITS wide."""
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
            style = Style(fg=fg, font=font)
            label = _elide_end(ctx, label, kw - 0.2, style)
            tw = ctx.measure_text(label, style)
            ty = y + (kh - line_h) / 2 - _CAP_RAISE.get(label, 0.0) * line_h
            ctx.draw_text(x + max(0.0, (kw - tw) / 2), ty, label, style)
            self._hits.append((x, y, kw, kh, ("keyboard", (kind, value))))

        side_units = _SIDE_UNITS if sides else 0.0
        for r, row in enumerate(rows):
            units = sum(k[3] for k in row) + 2 * side_units
            # A key of width k spans k units and the k - 1 gaps inside it, so
            # a key starts at the same x on every row of equal units.
            unit_w = (w - hgap * (units + 1)) / units
            side_w = unit_w * side_units + hgap * (side_units - 1) if sides else 0.0
            x = hgap + (side_w + hgap if sides else 0.0)
            y = top + r * (row_h + gap)
            for cap, kind, value, width in row:
                kw = unit_w * width + hgap * (width - 1)
                if kind != "gap":
                    draw_key(x, y, kw, row_h, cap, kind, value)
                x += kw + hgap
        if sides:
            # Each column's keys share the keyboard's height, the gaps
            # between them as between rows.
            for column, left in zip(sides, (hgap, w - hgap - side_w)):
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
            if self._pressed_what is not None and not _inside(self._pressed, event.x, event.y):
                self._pressed = self._pressed_what = None
            return True
        if t is EventType.MOUSE_UP:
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
        if kind == "screen":
            owner.show_screen(value)
        elif kind == "new_session":
            owner.run("new_shell")
        elif kind == "menu":
            rect = next((h[:4] for h in self._hits if h[4] == what), None)
            owner.open_menu(value, rect)
        elif kind == "approve":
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
        if self._pressed or shown:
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
        style = Style(fg=fg)
        label = _elide_end(ctx, _tr.button("control_panel.keyboard"), w - 0.4, style)
        ctx.draw_text(max(0.0, (w - ctx.measure_text(label, style)) / 2), (h - 1) / 2, label, style)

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


def _elide_start(ctx, text: str, avail: float, style: Style) -> str:
    """``text`` cut from the start with "…" to fit ``avail`` - a path's end is
    the part worth keeping."""
    if ctx.measure_text(text, style) <= avail:
        return text
    while text and ctx.measure_text("…" + text, style) > avail:
        text = text[1:]
    return "…" + text


def _elide_end(ctx, text: str, avail: float, style: Style) -> str:
    """``text`` cut at the end with "…" to fit ``avail``."""
    if avail <= 0 or ctx.measure_text(text, style) <= avail:
        return text
    while text and ctx.measure_text(text + "…", style) > avail:
        text = text[:-1]
    return text + "…"
