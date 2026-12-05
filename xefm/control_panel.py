"""The control panel: a second window of touch controls for the file manager.

XeFM Pocket's bottom screen (crftwr/xefm#1059, doc/dev/ANDROID_APP_SYSTEM.md):
the top screen keeps what is being worked on, and this window holds what a
finger or a gamepad needs. It is an ordinary PuiKit secondary window
(``backend.create_window``): on a dual-screen Android device the backend puts
it on the other screen, on a single screen it docks it under the panes, and on
the desktop it is a window of its own.

Whether it opens is ``CONTROL_PANEL``: ``'auto'`` opens it where the backend
has both touch input and secondary windows - a capability test, not a platform
one - and ``True`` / ``False`` force it.

Along its top, the window's tabs (the file manager and each session) choose
what the main window shows; under them, the pages for what is on screen -
the file manager's, a terminal's, an agent's - swiped or tapped. The file
manager's Controls page holds the menu bar laid out for a finger - its menus
as one row of buttons, each opening its pulldown here - over the keyboard.
Every button and menu item runs what the key bound to it would.
"""

from __future__ import annotations

import os
import subprocess
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from puikit import EventType, Panel, Style, TextAttribute, WindowStyle
from puikit.widgets import Widget

from xefm.i18n import core as _tr, ids as _ids
from xefm.log_manager import getLogger
from xefm import screen_layout

if TYPE_CHECKING:
    from xefm.app import XeFMApp

logger = getLogger("CtrlPanel")

#: Height asked for the window, in base units. Where the window docks under
#: the panes this is what it takes from them; on a screen of its own the
#: backend gives it the whole screen.
WINDOW_HEIGHT = 13
WINDOW_WIDTH = 60

#: On a single touch screen the panel docks under the panes and is this tall
#: until opened up (``More``, a page key, or typing): one row of the buttons
#: used most, so the panes lose no more than the menu bar and the log gave
#: back.
COMPACT_HEIGHT = 3
COMPACT_BUTTONS = (
    (_ids.button("control_panel.copy"), "copy_files"),
    (_ids.button("control_panel.move"), "move_files"),
    (_ids.button("control_panel.terminal"), "subshell"),
    (_ids.button("control_panel.commands"), "command_palette"),
)

#: Corner radii (device-independent pixels): a big button, a keyboard key, and
#: the smaller faces - tabs, the text field, a held row.
BUTTON_RADIUS = 14.0
KEY_RADIUS = 8.0
CHIP_RADIUS = 10.0

#: The window's rows, as shares of its height - the screen's, where the panel
#: has a screen of its own - so the font size changes the text in them, not
#: how much of the screen each takes: the window's tabs, the page names, the
#: Controls page's menu row, the keyboard (all its rows, at the bottom) and
#: the page dots under it. Each keeps the text it holds whole at least
#: (``*_MIN``, base units), so a big font on a small window grows a row
#: rather than cutting its text; the keyboard takes what is left then.
SESSION_SHARE = 0.05
TABS_SHARE = 0.05
MENU_SHARE = 0.10
KEYBOARD_SHARE = 0.70
DOTS_SHARE = 0.04
#: What stays of the keyboard while the platform's own is up (_IME_ROWS).
IME_SHARE = 0.12
ROW_MIN = 1.3
MENU_MIN = 1.5
DOTS_MIN = 1.0
IME_MIN = 1.5


class Layout(NamedTuple):
    """Where the window's rows go, in base units, for a window ``h`` tall."""
    session_h: float
    tabs_y: float
    tabs_h: float
    content_top: float
    bottom: float        # the page's bottom: the dots are under it
    menu_h: float
    keyboard_h: float
    ime_h: float


def layout(h: float) -> Layout:
    session_h = max(ROW_MIN, h * SESSION_SHARE)
    tabs_h = max(ROW_MIN, h * TABS_SHARE)
    gap = max(0.2, h * 0.01)
    content_top = session_h + tabs_h + gap
    bottom = h - max(DOTS_MIN, h * DOTS_SHARE)
    return Layout(session_h=session_h, tabs_y=session_h, tabs_h=tabs_h,
                  content_top=content_top, bottom=bottom,
                  menu_h=max(MENU_MIN, h * MENU_SHARE),
                  keyboard_h=h * KEYBOARD_SHARE,
                  ime_h=max(IME_MIN, h * IME_SHARE))


def single_touch_screen(backend: Any) -> bool:
    """A touch device with one screen: the panel shares it with the panes and
    folds down. Two screens give it one of its own; the desktop (no touch)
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


# --- pages ---------------------------------------------------------------------

#: Each page's tab label ID. The IDs are marked with ``ids`` so the catalog
#: checks see them.
PAGE_LABELS = {
    "controls": _ids.label("control_panel.page.controls"),
    "activity": _ids.label("control_panel.page.activity"),
    "keyboard": _ids.label("control_panel.page.keyboard"),
    "composer": _ids.label("control_panel.page.composer"),
    "hosts": _ids.label("control_panel.page.hosts"),
    "approval": _ids.label("control_panel.page.approval"),
}

#: The pages for what is on the main screen (concept section 6).
PAGE_SETS = {
    "files": ("controls", "activity"),
    "terminal": ("keyboard", "composer", "hosts", "activity"),
    "agent": ("approval", "keyboard", "activity"),
}

#: Pages with the keyboard on them: they type on the press and have no swipe.
#: The Controls page is the file manager's keyboard page, under its menu row.
TYPING_PAGES = ("keyboard", "composer", "controls")

#: The file manager's page order, by index (tests, the docs).
CONTROLS_PAGE = PAGE_SETS["files"].index("controls")
ACTIVITY_PAGE = PAGE_SETS["files"].index("activity")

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
#: Two taps on a modifier within this long (seconds) lock it on until it is
#: tapped again; one tap holds it for the next key only.
MOD_LOCK_TAP = 0.35
#: What stays of the keyboard while the platform's own is up: that one types
#: the text, so only the keys it seldom has are left - and "あ", to put it
#: away and bring this keyboard back. One row, at the top of the page, where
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

#: tmux, from the Hosts page: (button label ID, the key after the prefix).
_TMUX = (
    (_ids.button("control_panel.tmux_new"), "c"),
    (_ids.button("control_panel.tmux_prev"), "p"),
    (_ids.button("control_panel.tmux_next"), "n"),
    (_ids.button("control_panel.tmux_split"), "%"),
    (_ids.button("control_panel.tmux_detach"), "d"),
)

#: A button's icon (xefm/assets/control_panel/<name>.png: Material Icons,
#: Apache-2.0, fetched by tools/fetch_control_panel_icons.py), by what the
#: button runs - an action, or one of the panel's own kinds.
ICONS = {
    "copy_files": "content_copy", "move_files": "drive_file_move",
    "subshell": "terminal", "command_palette": "apps",
    None: "expand_less",   # the folded panel's More
    ("host", None): "dns", ("ssh_key", None): "key",
    # The menu bar's menus, by their [menu] ID (the Controls page's row).
    ("menu", "file"): "folder_open", ("menu", "edit"): "edit",
    ("menu", "go"): "explore", ("menu", "select"): "check_box",
    ("menu", "view"): "visibility", ("menu", "tools"): "build",
    ("menu", "help"): "help_outline",
}
_ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "control_panel")
#: Tinted icons, by (name, color): the PNGs are black on transparent, and an
#: icon takes the color of the label beside it.
_tinted: dict[tuple[str, tuple], Any] = {}


def tinted_icon(name: str, color: tuple) -> Any:
    """``name``'s icon in ``color``, as a RasterImage; None when there is no
    such icon or no Pillow to tint it (the button then shows its label only)."""
    key = (name, tuple(color[:3]))
    if key in _tinted:
        return _tinted[key]
    raster = None
    try:
        from PIL import Image
        from puikit.image import RasterImage
        with Image.open(os.path.join(_ICON_DIR, f"{name}.png")) as im:
            alpha = im.convert("RGBA").getchannel("A")
        solid = Image.new("RGBA", alpha.size, (*key[1], 255))
        solid.putalpha(alpha)
        raster = RasterImage(solid.width, solid.height, solid.tobytes())
    except ImportError:
        pass
    except OSError as e:
        logger.warning(f"Control panel icon {name} unreadable: {e}")
    _tinted[key] = raster
    return raster


#: Hosts listed on the Hosts page, at most.
HOST_BUTTONS = 6

#: Background jobs the Activity page lists above the log, at most.
ACTIVITY_JOB_ROWS = 3

#: A horizontal drag at least this long (base units) turns the page.
SWIPE_UNITS = 6.0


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
        #: Where the app's log sits on this panel, None while it is off it.
        self._log_rect: tuple[float, float, float, float] | None = None
        #: One touch screen shared with the panes (see single_touch_screen).
        self.single = False
        #: Opened up to full height; always so with a screen of its own.
        self.expanded = True
        #: Opened up because the main window took typed text: folds back after.
        self._expanded_for_text = False
        #: Out of the way while a physical keyboard is attached (one screen).
        self.hidden = False
        #: The screen the pages were last drawn for, the background jobs then,
        #: and the agents' questions already brought forward once.
        self._last_screen: Any = None
        self._jobs_seen = 0
        self._approvals_seen: set[int] = set()
        self._reopening = False
        #: One screen chosen on a two-screen device, when the window was opened.
        self._chosen_single = False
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
            # One screen, or two with only one chosen (xefm/screen_layout.py):
            # docked under the panes and folded.
            self._chosen_single = screen_layout.single(self.app)
            self.single = single_touch_screen(backend) or self._chosen_single
            self._screens_seen = touch_screens(backend)
            self.expanded = not self.single
            self.hidden = False
            self.window = backend.create_window(WINDOW_WIDTH,
                                                COMPACT_HEIGHT if self.single else WINDOW_HEIGHT,
                                                title=_tr.title("control_panel.title"),
                                                style=WindowStyle(activates=False),
                                                platform_options=screen_layout.panel_options(self.app))
        except Exception as e:  # CapabilityNotSupported, or a platform refusal
            logger.warning(f"Control panel not opened: {e}")
            return False
        self.panel = Panel(backend, theme=self.app.panel.theme, window=self.window)
        if self.view is None:
            self.view = _ControlPanelView(self)
        self.panel.add(self.view, x=0, y=0, w=1, h=1)
        self._log_rect = None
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
            # The menu bar's and the log's place is here now (the Activity
            # page); errors and warnings mark that page while it is not showing.
            self.app.move_chrome_to_control_panel(True)
            self.app.log_alert_hooks.append(self._on_alert)
            logger.info("Control panel opened")
        self.render()
        return True

    def reopen(self) -> None:
        """Put the window where it now belongs: after the user chose one
        screen or two (xefm/screen_layout.py)."""
        self._relocate()

    def _relocate(self) -> None:
        """A screen came or went, the panes moved, or one screen or two was
        chosen: move the window there (its platform options updated, the same
        handle) and fold or unfold it to match."""
        self._reopen_pending = False
        if self.window is None:
            return
        update = self.window.update_platform_options
        backend = self.app.backend
        self._chosen_single = screen_layout.single(self.app)
        single = single_touch_screen(backend) or self._chosen_single
        try:
            update(screen_layout.panel_options(self.app) or {"android": {"display": None}})
        except Exception as e:  # noqa: BLE001 - a platform refusal: open it afresh
            logger.warning(f"Control panel not moved ({e}); opening it again")
            self._reopen()
            return
        self.single = single
        self.expanded = not single
        self.hidden = False
        self._screens_seen = touch_screens(backend)
        if single:
            self._resize(COMPACT_HEIGHT)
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
            if self._log_rect is not None and self.panel is not None:
                self.panel.remove(self.app.log)
            self._log_rect = None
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
        if self._log_rect is not None:
            self.panel.remove(self.app.log)   # re-placed at the new size
            self._log_rect = None

    def render(self) -> None:
        if self.panel is None or self.window is None or self.window.closed:
            return
        backend = self.app.backend
        if not self._reopening and (
                (single_touch_screen(backend) or self._chosen_single) != self.single
                or touch_screens(backend) != self._screens_seen):
            if not self._reopen_pending:
                self._reopen_pending = True
                self.app.panel.call_later(0, self._relocate)
            return
        self._follow_hardware_keyboard()
        self._follow_screen()
        self._follow_text_input()
        self._auto_page()
        self._place_log()
        # The theme is the main window's: a switch replaces app.panel.theme, and
        # this window repaints with the main one (render_both), so it follows here.
        self.panel.theme = self.app.panel.theme
        self.panel.render()

    # --- what is on the main screen ---------------------------------------------

    def screen(self):
        screens = getattr(self.app, "_screens", None)
        return screens.current if screens is not None else None

    def screen_kind(self) -> str:
        """``files``, ``terminal`` or ``agent``: which pages show."""
        from xefm.screens import FILES
        screen = self.screen()
        if screen is None or screen.kind == FILES:
            return "files"
        from xefm.terminal_sessions import GROUP_AGENT
        return "agent" if screen.session.group == GROUP_AGENT else "terminal"

    def _follow_screen(self) -> None:
        screen = self.screen()
        if screen is not self._last_screen:
            # A screen of its own pages: what it takes text in is no change
            # (a terminal always does - its page set starts with the keyboard,
            # and a page chosen there stays).
            self._last_screen = screen
            self.view.page_before_text = None
            leaf = self.app.panel.focused_leaf()
            self._was_wanting = bool(getattr(leaf, "wants_text_input", False))

    def _place_log(self) -> None:
        """The app's log view lives on the Activity page, under the jobs; on
        any other page it is off the panel."""
        view = self.view
        rect = (self.activity_log_rect()
                if view.page_id == "activity" and not self.compact else None)
        if rect == self._log_rect:
            return
        if self._log_rect is not None:
            self.panel.remove(self.app.log)
        if rect is not None:
            x, y, w, h = rect
            self.panel.add(self.app.log, x=x, y=y, w=w, h=h)
            view.unread = 0
        self._log_rect = rect

    def activity_log_rect(self) -> tuple[float, float, float, float]:
        """Where the log goes on the Activity page: under the job rows, above
        the page dots."""
        w, h = self.window.size_units
        jobs = len(self.app.tasks.background_tasks())
        rows = min(max(jobs, 1), ACTIVITY_JOB_ROWS)
        rows_at = layout(h)
        top = rows_at.content_top + rows + 0.5
        return (0.0, top, max(1.0, w), max(1.0, rows_at.bottom - top))

    def _on_alert(self, line: str) -> None:
        if self.view is not None and self.view.page_id != "activity":
            self.view.unread += 1

    def approvals(self) -> list:
        """The agent on screen's questions waiting on an answer."""
        screen = self.screen()
        session = getattr(screen, "session", None)
        view = getattr(session, "view", None)
        return [p for p in getattr(self.app, "pending_approvals", [])
                if view is not None and p.get("view") is view]

    def _auto_page(self) -> None:
        """Bring forward what just started (concept section 6): a job to the
        Activity page, an agent's question to the Approval page - never while
        a finger is typing, and each only once, so the user can leave it."""
        view = self.view
        if self.menu_open:
            return   # not from under an open menu: it would cover the new page
        # The Controls page is the file manager's menus as much as its
        # keyboard: typed on only while the main window takes text.
        typing = (view.page_id in ("keyboard", "composer") or view.page_before_text is not None
                  or (view.page_id == "controls" and self._was_wanting))
        jobs = len(self.app.tasks.background_tasks())
        if jobs > self._jobs_seen and not typing and "activity" in view.pages:
            view.show("activity")
        self._jobs_seen = jobs
        pending = self.approvals()
        new = [p for p in pending if id(p) not in self._approvals_seen]
        if new and not typing and "approval" in view.pages:
            view.show("approval")
        self._approvals_seen = {id(p) for p in getattr(self.app, "pending_approvals", [])}

    # --- folding (one screen) ------------------------------------------------

    @property
    def compact(self) -> bool:
        return self.single and not self.expanded

    def _resize(self, units: float) -> None:
        backend = self.app.backend
        base_w, base_h = backend.base_pixel_size
        frames = getattr(backend, "screen_frames", lambda: [])()
        width = frames[0][0][2] if frames else WINDOW_WIDTH * base_w
        self.window.resize_to_px(width, units * base_h)

    def set_expanded(self, on: bool) -> None:
        """Open the docked panel up to full height, or fold it to its row."""
        if not self.single or self.window is None:
            return
        if self.hidden:
            self.hidden = False
        elif self.expanded == on:
            return
        self.expanded = on
        self._expanded_for_text = False
        self._resize(WINDOW_HEIGHT if on else COMPACT_HEIGHT)
        self.render()

    def _follow_hardware_keyboard(self) -> None:
        """One screen and a physical keyboard: the panel steps out of the way
        (a page key or typing brings it back)."""
        if not self.single:
            return
        probe = getattr(self.app.backend, "hardware_keyboard", None)
        attached = bool(probe()) if probe is not None else False
        if attached and not self.hidden and not self._expanded_for_text:
            self.hidden = True
            self.expanded = False
            self._resize(0)
        elif not attached and self.hidden:
            self.hidden = False
            self._resize(COMPACT_HEIGHT)

    def _follow_text_input(self) -> None:
        """Show the keyboard while the main window's focus takes typed text (a
        rename field, a search bar, a terminal), and go back to the page that
        was showing when it stops. A page that is typed on already stays."""
        leaf = self.app.panel.focused_leaf()
        wants = bool(getattr(leaf, "wants_text_input", False))
        view = self.view
        was, self._was_wanting = self._was_wanting, wants
        # The Controls page is as good as away from the keyboard: the panel
        # still opens up for the text and folds back after.
        if (wants and not was and view.page_before_text is None
                and (view.page_id not in TYPING_PAGES or view.page_id == "controls")):
            view.page_before_text = view.page
            view.show(view.keyboard_page)
            if self.compact or self.hidden:
                probe = getattr(self.app.backend, "hardware_keyboard", None)
                if not (probe is not None and probe()):
                    self.set_expanded(True)
                    self._expanded_for_text = True
        elif not wants and was and view.page_before_text is not None:
            if view.page_id == view.keyboard_page:
                view.page = view.page_before_text
            view.page_before_text = None
            if self._expanded_for_text:
                self.set_expanded(False)
            if self.ime_on:
                self.toggle_ime()   # the system keyboard goes with the field

    # --- what the pages do ------------------------------------------------------

    def type_key(self, event) -> None:
        """Deliver a key from the keyboard page to the main window, as the
        physical key would arrive. From the main loop rather than from inside
        this window's event handler, so everything it reaches sees the main
        window as the current one."""
        self.app.panel.call_later(0, lambda: self.app.on_event(event))

    def type_text(self, text: str, enter: bool = False) -> None:
        """Type ``text`` (and Enter) into the main window, key by key."""
        from puikit.event import Event, char_key_event
        for ch in text:
            self.type_key(char_key_event(ch, frozenset()))
        if enter:
            self.type_key(Event(type=EventType.KEY, key="enter"))

    def tmux(self, key: str) -> None:
        """tmux's prefix (Ctrl-B), then ``key``, into the terminal on screen."""
        from puikit.event import Event, char_key_event
        self.type_key(Event(type=EventType.KEY, key="b", modifiers=frozenset({"ctrl"})))
        self.type_key(char_key_event(key, frozenset()))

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

    def hosts(self) -> list[str]:
        """Hosts from ``~/.ssh/config``, as written there."""
        try:
            from xefm.ssh_config import SSHConfigParser
            return [h for h in SSHConfigParser().parse() if not any(c in h for c in "*?!")]
        except Exception as e:
            logger.warning(f"Reading ~/.ssh/config failed: {e}")
            return []

    def open_host(self, host: str) -> None:
        self.app.open_ssh_session(host)
        self.app.panel.render()

    def show_ssh_key(self) -> None:
        """The public key a server needs (made first, if there is none), shown
        and put on the clipboard."""
        from puikit.widgets import show_message_box
        home = os.path.expanduser("~")
        key = os.path.join(home, ".ssh", "id_ed25519")
        if not os.path.exists(key + ".pub"):
            try:
                os.makedirs(os.path.dirname(key), mode=0o700, exist_ok=True)
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key],
                               check=True, capture_output=True, timeout=30)
                logger.info(f"Made an SSH key: {key}")
            except (OSError, subprocess.SubprocessError) as e:
                logger.error(f"Making an SSH key failed: {e}")
                return
        try:
            with open(key + ".pub", encoding="utf-8") as f:
                public = f.read().strip()
        except OSError as e:
            logger.error(f"Reading the SSH key failed: {e}")
            return
        self.app.backend.set_clipboard(public)
        show_message_box(self.app.panel,
                         _tr.message("control_panel.ssh_key", path=key + ".pub", key=public),
                         title=_tr.title("control_panel.ssh_key"), buttons=(_tr.button("control_panel.ok"),),
                         markdown=True)
        self.app.panel.render()

    def answer(self, pending: dict, label: str) -> None:
        """Answer an agent's question from the Approval page, as its dialog's
        button would."""
        box = pending.get("box")
        if box is not None:
            box.press(label)  # MessageBox.press
        self.app.panel.render()

    def show_screen(self, index: int) -> None:
        screens = self.app._screens.tabs()
        if 0 <= index < len(screens):
            self.app._show_screen(screens[index])
            self.app.panel.render()

    def turn(self, step: int) -> None:
        """Show the page ``step`` pages on (wrapping), and repaint. A folded
        panel opens up instead, on the page it was on."""
        if self.compact or self.hidden:
            self.set_expanded(True)
            return
        if self.view is not None:
            self.view.turn(step)
            self.render()

    def run(self, action: str) -> None:
        """Run ``action`` as its key would, then repaint both windows."""
        self.app._menu(action)
        self.render()

    # --- the menu bar, on the Controls page ---------------------------------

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
        button ``rect`` (a tap on the Controls page), or with ``index`` None the
        whole bar as one menu - the menus as its rows, each opening to the
        side - which a gamepad walks with the D-pad (the ``menu`` action).
        False when the panel is not there to hold it."""
        if self.panel is None or self.window is None or self.window.closed:
            return False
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
        if self.compact or self.hidden:
            self.set_expanded(True)
        self.view.show("controls")
        self.render()   # the page under the menu, before the menu covers it
        if rect is None and index is not None:
            rect = self.view.menu_rect(index)
        self._menu_index = index
        if rect is not None:
            x, y = rect[0], rect[1] + rect[3]
        else:
            x, y = 0.5, layout(self.window.size_units[1]).content_top
        self.panel.popup_menu(menu, x, y)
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
        if self._on_alert in self.app.log_alert_hooks:
            self.app.log_alert_hooks.remove(self._on_alert)
        if self._log_rect is not None and self.panel is not None:
            self.panel.remove(self.app.log)
        self._log_rect = None
        self.app.move_chrome_to_control_panel(False)
        self.window = None
        self.panel = None


class _ControlPanelView(Widget):
    """The window's tabs, the page names, the page, dots at the bottom."""

    def __init__(self, owner: ControlPanel):
        self.owner = owner
        #: The page showing on each screen (by screen id), so coming back to a
        #: session finds the page it was left on.
        self._page_of: dict[Any, int] = {}
        self._hits: list[tuple[float, float, float, float, Any]] = []
        self._drag_start: tuple[float, float] | None = None
        #: The page to return to when the main window stops taking text.
        self.page_before_text: int | None = None
        #: The keyboard's modifiers that are on: one-shot ones, cleared after
        #: a key, and the locked ones (double-tapped), which stay on.
        self.mods: set[str] = set()
        self.locked_mods: set[str] = set()
        #: The last modifier tapped and when, to tell a double tap.
        self._mod_tap: tuple[str, float] | None = None
        #: Errors and warnings logged since the Activity page last showed.
        self.unread = 0
        #: The Composer page: the command being built, and those sent.
        self.composer = ""
        self.history: list[str] = []
        self._history_at: int | None = None
        #: The target under the finger while it is down: its rectangle, drawn
        #: pressed, and what it does. Cleared when the finger slides off it,
        #: when the touch turns into a swipe, or when the platform cancels.
        self._pressed: tuple[float, float, float, float] | None = None
        self._pressed_what: Any = None
        #: What the coming MOUSE_CLICK runs: the pressed target, if the finger
        #: came up still on it. The Panel sends the click only for a press it
        #: did not see cancelled, so a scroll that began on a button runs
        #: nothing.
        self._armed: Any = None
        self._released = False

    # --- pages -------------------------------------------------------------------

    @property
    def pages(self) -> tuple[str, ...]:
        return PAGE_SETS[self.owner.screen_kind()]

    def _screen_key(self) -> Any:
        screen = self.owner.screen()
        return getattr(screen, "id", None)

    @property
    def page(self) -> int:
        return min(self._page_of.get(self._screen_key(), 0), len(self.pages) - 1)

    @page.setter
    def page(self, index: int) -> None:
        self._page_of[self._screen_key()] = index % len(self.pages)

    @property
    def page_id(self) -> str:
        return self.pages[self.page]

    @property
    def keyboard_page(self) -> str:
        """The page the keyboard is on for what is on screen: the file
        manager's Controls page, or a session's Keyboard page."""
        return "controls" if "controls" in self.pages else "keyboard"

    def menu_rect(self, index: int) -> tuple[float, float, float, float] | None:
        """Where menu ``index``'s button was drawn last, or None."""
        return next((h[:4] for h in self._hits if h[4] == ("menu", index)), None)

    def show(self, page_id: str) -> None:
        if page_id in self.pages:
            self.page = self.pages.index(page_id)

    def turn(self, step: int) -> None:
        self.page = self.page + step

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        theme = ctx.theme
        w, h = ctx.size_units
        self._hits = []
        ctx.fill_rect(0, 0, w, h, Style(bg=_surface(theme)))
        if self.owner.compact or self.owner.hidden:
            if h >= 1.5:
                self._draw_compact(ctx, w, h)
            return
        rows = layout(h)
        self._draw_sessions(ctx, w, rows)
        self._draw_tabs(ctx, w, rows)
        page_id = self.page_id
        top = rows.content_top
        bottom = rows.bottom
        if page_id == "controls":
            # The menus along the top, the keyboard under them.
            self._draw_menu_row(ctx, w, top, top + rows.menu_h)
            top += rows.menu_h + max(0.4, h * 0.015)
        if page_id in TYPING_PAGES and (self.owner.ime_on or self.owner.ime_closing):
            # The platform's keyboard types into the main window, the
            # Composer's page included: the field shown is the one it fills.
            text = self._field_text()
            if text is not None:
                top = self._draw_field(ctx, w, top, text[0], text[1])
            self._draw_keyboard(ctx, w, top, min(bottom, top + rows.ime_h),
                                rows=_IME_ROWS)
        elif page_id in ("keyboard", "controls", "composer"):
            if page_id == "composer":
                top = self._draw_field(ctx, w, top, self.composer, len(self.composer))
            else:
                text = self._field_text()
                if text is not None:
                    top = self._draw_field(ctx, w, top, text[0], text[1])
            # Its share of the window, at the bottom under the thumbs; less
            # when the rows above leave less.
            self._draw_keyboard(ctx, w, max(top, bottom - rows.keyboard_h), bottom,
                                send=page_id == "composer")
        elif page_id == "activity":
            self._draw_jobs(ctx, w, top, top + ACTIVITY_JOB_ROWS)
        elif page_id == "hosts":
            self._draw_hosts(ctx, w, top, bottom)
        elif page_id == "approval":
            self._draw_approval(ctx, w, top, bottom)
        self._draw_dots(ctx, w, h, rows)

    def _draw_compact(self, ctx, w: float, h: float) -> None:
        """The folded panel: the buttons used most and More, in one row."""
        row = [*COMPACT_BUTTONS, (_ids.button("control_panel.more"), None)]
        self._draw_buttons(ctx, (row,), w, 0.4, h - 0.4)
        # More opens the panel up rather than running an action.
        self._hits = [(*h_[:4], ("expand", None)) if h_[4] == ("action", None) else h_
                      for h_ in self._hits]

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

    def _draw_tabs(self, ctx, w: float, rows: Layout) -> None:
        theme = ctx.theme
        pages = self.pages
        y = rows.tabs_y
        tabs_h = rows.tabs_h
        ty = y + (tabs_h - 1) / 2
        if self.owner.single:
            # The fold button at the right end of the page names.
            fold_w = 3.0
            label = _tr.button("control_panel.less")
            style = Style(fg=theme.muted_text)
            rect = (w - fold_w, y, fold_w, tabs_h)
            if self._pressed == rect:
                ctx.round_rect(w - fold_w + 0.2, y, fold_w - 0.4, tabs_h,
                               Style(bg=_pressed_face(theme, _surface(theme))), radius=CHIP_RADIUS, hints={"fill": True})
            ctx.draw_text(w - fold_w + (fold_w - ctx.measure_text(label, style)) / 2, ty,
                          label, style)
            self._hits.append((*rect, ("collapse", None)))
            w -= fold_w
        tab_w = w / len(pages)
        for i, page_id in enumerate(pages):
            x = i * tab_w
            current = i == self.page
            rect = (x, y, tab_w, tabs_h)
            if self._pressed == rect:
                ctx.round_rect(x + 0.2, y, tab_w - 0.4, tabs_h,
                               Style(bg=_pressed_face(theme, _surface(theme))), radius=CHIP_RADIUS, hints={"fill": True})
            style = Style(fg=theme.text if current else theme.muted_text,
                          attr=TextAttribute.BOLD if current else TextAttribute.NORMAL)
            label = _tr.label(PAGE_LABELS[page_id])
            if page_id == "activity" and self.unread or page_id == "approval" and self.owner.approvals():
                label = f"{label} ●"
                style = Style(fg=theme.accent, attr=style.attr)
            label = _elide_end(ctx, label, tab_w - 0.4, style)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (tab_w - tw) / 2), ty, label, style)
            if current:
                ctx.fill_rect(x + 0.5, y + tabs_h - 0.3, tab_w - 1.0, 0.15, Style(bg=theme.accent))
            self._hits.append((*rect, ("page", i)))

    def _draw_menu_row(self, ctx, w: float, top: float, bottom: float) -> None:
        """The Controls page's menus: the menu bar's entries in one row of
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
                      kind: str = "action") -> None:
        """Rows of (label ID or text, value) as buttons; a tap is (kind, value)."""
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
            faces = [(_tr.button(label_id) if kind == "action" or label_id.startswith("control_panel.")
                      else label_id, self._icon(kind, value, theme.button_text))
                     for label_id, value in row]
            # A row whose labels do not all fit beside their icons (a phone
            # held upright) shows icons alone - all of them, so the row reads
            # as one kind of button rather than one label among pictures.
            bare = any(icon is not None and not self._fits_beside(ctx, bw, row_h, label, style)
                       for label, icon in faces)
            for c, ((label_id, value), (label, icon)) in enumerate(zip(row, faces)):
                x = gap + c * (bw + gap)
                bg = theme.button_bg
                if self._pressed == (x, y, bw, row_h):
                    bg = _pressed_face(theme, bg)
                ctx.round_rect(x, y, bw, row_h, Style(bg=bg), radius=BUTTON_RADIUS,
                               hints={"fill": True})
                self._draw_face(ctx, x, y, bw, row_h, label, style, icon, bare=bare)
                self._hits.append((x, y, bw, row_h, (kind, value)))

    def _icon(self, kind: str, value: Any, color: tuple) -> Any:
        """The icon of a button running ``value`` (an action) or of one of the
        panel's own kinds; None where the backend draws no images."""
        caps = getattr(self.owner.app.backend, "capabilities", None)
        if caps is None or not caps.supports("images"):
            return None
        if kind == "action":
            name = ICONS.get(value)
        else:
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
        None for a terminal, whose line is on the main screen."""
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

    def _draw_keyboard(self, ctx, w: float, top: float, bottom: float, send: bool = False,
                       rows: tuple = _KEYBOARD_ROWS) -> None:
        theme = ctx.theme
        gap = 0.3
        row_h = (bottom - top - gap * (len(rows) - 1)) / len(rows)
        if row_h <= 0:
            return
        shift = "shift" in self.mods
        # A base unit is about twice as tall as it is wide: the gap between
        # two keys side by side is as long on screen as the one between rows.
        hgap = gap * self._icon_aspect()
        for r, row in enumerate(rows):
            units = sum(k[3] for k in row)
            # A key of width k spans k units and the k - 1 gaps inside it, so
            # a key starts at the same x on every row of equal units.
            unit_w = (w - hgap * (units + 1)) / units
            x = hgap
            y = top + r * (row_h + gap)
            for cap, kind, value, width in row:
                kw = unit_w * width + hgap * (width - 1)
                if kind == "gap":
                    x += kw + hgap
                    continue
                lit = (kind == "mod" and value in self.mods) or (kind == "ime" and self.owner.ime_on)
                bg = theme.accent if lit else theme.button_secondary_bg
                if self._pressed == (x, y, kw, row_h):
                    bg = _pressed_face(theme, bg)
                ctx.round_rect(x, y, kw, row_h, Style(bg=bg), radius=KEY_RADIUS,
                               hints={"fill": True})
                # The face is the theme's secondary button, light on some
                # themes (Pelagic's shell white): the cap is inked against it.
                fg = ctx.ink(theme.button_text, on=bg)
                if kind == "mod" and value in self.locked_mods:
                    # Locked: a bar along the bottom, as a Caps Lock light.
                    ctx.round_rect(x + kw * 0.3, y + row_h - 0.35, kw * 0.4, 0.15,
                                   Style(bg=fg), radius=2.0,
                                   hints={"fill": True})
                label = cap
                if kind == "char":
                    label = _glyph(value, shift) if value != " " else ""
                elif send and value == "enter":
                    label = _tr.button("control_panel.send")
                style = Style(fg=fg, attr=TextAttribute.BOLD)
                label = _elide_end(ctx, label, kw - 0.2, style)
                tw = ctx.measure_text(label, style)
                ctx.draw_text(x + max(0.0, (kw - tw) / 2), y + (row_h - 1) / 2, label, style)
                self._hits.append((x, y, kw, row_h, ("keyboard", (kind, value))))
                x += kw + hgap

    def _press_key(self, kind: str, value: str) -> None:
        """A key of the keyboard went down: into the main window, or into the
        command being built on the Composer page."""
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
        if self.page_id == "composer" and not mods and not self.owner.ime_on:
            self._compose(kind, value, shift)
            return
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

    def _compose(self, kind: str, value: str, shift: bool) -> None:
        """The Composer page: build a command, then send it whole - easy to
        fix before it goes, and kind to a slow connection."""
        if kind == "char":
            self.composer += _glyph(value, shift)
            self._history_at = None
        elif value == "backspace":
            self.composer = self.composer[:-1]
        elif value == "escape":
            self.composer = ""
            self._history_at = None
        elif value == "enter":
            text, self.composer = self.composer, ""
            self._history_at = None
            if text and (not self.history or self.history[-1] != text):
                self.history.append(text)
            self.owner.type_text(text, enter=True)
        elif value in ("up", "down") and self.history:
            at = len(self.history) if self._history_at is None else self._history_at
            at = max(0, min(len(self.history), at + (-1 if value == "up" else 1)))
            self._history_at = at
            self.composer = self.history[at] if at < len(self.history) else ""

    def _draw_jobs(self, ctx, w: float, top: float, bottom: float) -> None:
        app = self.owner.app
        theme = ctx.theme
        jobs = app.tasks.background_tasks()
        if not jobs:
            ctx.draw_text(0.5, top, _tr.label("control_panel.no_jobs"), Style(fg=theme.muted_text))
            return
        y = top
        for task in jobs:
            if y > bottom - 1:
                break
            if self._pressed == (0.0, y, w, 1.0):
                ctx.round_rect(0.2, y, w - 0.4, 1.0, Style(bg=_pressed_face(theme, _surface(theme))),
                               radius=CHIP_RADIUS, hints={"fill": True})
            text = task.title.rstrip("… ")
            if task.detail:
                text = f"{text} {task.detail}"
            ctx.draw_text(0.5, y, _elide_start(ctx, text, w - 1.0, Style(fg=theme.text)),
                          Style(fg=theme.text))
            self._hits.append((0.0, y, w, 1.0, ("action", "jobs")))
            y += 1

    def _draw_hosts(self, ctx, w: float, top: float, bottom: float) -> None:
        """Saved hosts (a tap opens ``ssh host``), tmux's common commands, and
        the SSH key a server needs."""
        theme = ctx.theme
        hosts = self.owner.hosts()[:HOST_BUTTONS]
        tmux_h, key_h, gap = 2.0, 2.0, 0.5
        hosts_bottom = bottom - tmux_h - key_h - gap * 2
        if hosts:
            rows = [tuple((h, h) for h in hosts[i:i + 3]) for i in range(0, len(hosts), 3)]
            self._draw_buttons(ctx, rows, w, top, hosts_bottom, kind="host")
        else:
            ctx.draw_text(0.5, top, _tr.label("control_panel.no_hosts"), Style(fg=theme.muted_text))
        y = hosts_bottom + gap
        self._draw_buttons(ctx, (tuple((label, key) for label, key in _TMUX),), w, y, y + tmux_h,
                           kind="tmux")
        y += tmux_h + gap
        self._draw_buttons(ctx, (((_ids.button("control_panel.ssh_key"), None),),), w, y, y + key_h,
                           kind="ssh_key")

    def _draw_approval(self, ctx, w: float, top: float, bottom: float) -> None:
        """The agent's question waiting on an answer, and its answers as
        buttons (concept section 6: approve with A, reject with B also works,
        on the dialog above)."""
        theme = ctx.theme
        pending = self.owner.approvals()
        if not pending:
            ctx.draw_text(0.5, top, _tr.label("control_panel.no_approvals"),
                          Style(fg=theme.muted_text))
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

    def _draw_dots(self, ctx, w: float, h: float, rows: Layout) -> None:
        theme = ctx.theme
        dots = "  ".join("●" if i == self.page else "○" for i in range(len(self.pages)))
        style = Style(fg=theme.muted_text)
        tw = ctx.measure_text(dots, style)
        ctx.draw_text((w - tw) / 2, rows.bottom + (h - rows.bottom - 1) / 2, dots, style)

    # --- input ---------------------------------------------------------------

    def handle_event(self, event) -> bool:
        if self.page_id in TYPING_PAGES and not (self.owner.compact or self.owner.hidden):
            return self._keyboard_event(event)
        t = event.type
        if t is EventType.MOUSE_DOWN:
            self._drag_start = (event.x, event.y)
            self._released = False
            self._armed = None
            hit = self._hit(event.x, event.y)
            self._pressed, self._pressed_what = hit if hit else (None, None)
            return True
        if t is EventType.MOUSE_DRAG and self._drag_start is not None:
            # Feedback follows the finger: off the target, or far enough
            # sideways to be a swipe, it is no longer a press.
            if self._pressed is not None and (
                    not _inside(self._pressed, event.x, event.y)
                    or abs(event.x - self._drag_start[0]) >= SWIPE_UNITS / 2):
                self._pressed = self._pressed_what = None
            return True
        if t is EventType.MOUSE_UP:
            start, self._drag_start = self._drag_start, None
            pressed, what = self._pressed, self._pressed_what
            self._pressed = self._pressed_what = None
            self._released = True
            if event.hints.get("cancel") or start is None:
                return True
            dx = event.x - start[0]
            if abs(dx) >= SWIPE_UNITS:
                self.turn(-1 if dx > 0 else 1)
            elif pressed is not None and _inside(pressed, event.x, event.y):
                self._armed = what
            return True
        if t is EventType.MOUSE_CLICK:
            if self._released:  # the click that ends this widget's own press
                what, self._armed, self._released = self._armed, None, False
            else:               # a backend that sends bare clicks
                hit = self._hit(event.x, event.y)
                what = hit[1] if hit else None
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

    def _keyboard_event(self, event) -> bool:
        """The keyboard types on the press, for speed, and has no page swipe
        (a fast typist's finger slides); the tabs above it still work. A menu
        button opens on the release, as a button does: opened on the press,
        its menu would take the finger's release."""
        t = event.type
        if t is EventType.MOUSE_DOWN:
            self._armed, self._released = None, False
            hit = self._hit(event.x, event.y)
            if hit is None:
                return False
            rect, what = hit
            self._pressed = rect
            self._pressed_what = what if what[0] == "menu" else None
            if what[0] == "keyboard":
                self._press_key(kind=what[1][0], value=what[1][1])
            elif what[0] != "menu":
                self._activate(what)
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
            what, self._armed, self._released = self._armed, None, False
            if what is not None:
                self._activate(what)
            return True
        return False

    def _activate(self, what) -> None:
        kind, value = what
        owner = self.owner
        if kind == "expand":
            owner.set_expanded(True)
        elif kind == "collapse":
            owner.set_expanded(False)
        elif kind == "page":
            self.page = value
        elif kind == "screen":
            owner.show_screen(value)
        elif kind == "new_session":
            owner.run("new_shell")
        elif kind == "menu":
            rect = next((h[:4] for h in self._hits if h[4] == what), None)
            owner.open_menu(value, rect)
        elif kind == "action":
            owner.run(value)
        elif kind == "host":
            owner.open_host(value)
        elif kind == "tmux":
            owner.tmux(value)
        elif kind == "ssh_key":
            owner.show_ssh_key()
        elif kind == "approve":
            target, label = value
            for pending in owner.approvals():
                if id(pending) == target:
                    owner.answer(pending, label)
                    break


def _glyph(value: str, shift: bool) -> str:
    """What a character key types: its shifted glyph, or itself."""
    if shift:
        return value.upper() if value.isalpha() else _SHIFTED.get(value, value)
    return value


def _surface(theme) -> tuple:
    return theme.surface_bg("content") or (30, 30, 38)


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
