"""The control panel: a second window of touch controls for the file manager.

XeFM Pocket's bottom screen (crftwr/xefm#1059, doc/dev/ANDROID_APP_SYSTEM.md):
the top screen keeps the two panes, and this window holds what a finger or a
gamepad needs - pane information, the common operations as buttons, the
background jobs. It is an ordinary PuiKit secondary window
(``backend.create_window``): on a dual-screen Android device the backend puts
it on the other screen, on a single screen it docks it under the panes, and on
the desktop it is a window of its own.

Whether it opens is ``CONTROL_PANEL``: ``'auto'`` opens it where the backend
has both touch input and secondary windows - a capability test, not a platform
one - and ``True`` / ``False`` force it.

The pages are swiped (or their tabs tapped). Every button runs a named action
through the app's dispatch, exactly as a key bound to it would.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from puikit import EventType, Panel, Style, TextAttribute, WindowStyle
from puikit.widgets import Widget

from xefm.i18n import core as _tr, ids as _ids
from xefm.log_manager import getLogger

if TYPE_CHECKING:
    from xefm.app import XeFMApp

logger = getLogger("CtrlPanel")

#: Height asked for the window, in base units. Where the window docks under
#: the panes this is what it takes from them; on a screen of its own the
#: backend gives it the whole screen.
WINDOW_HEIGHT = 12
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

#: (page id, its tab's label ID, rows of (button label ID, action)). The IDs
#: are marked with ``ids`` so the catalog checks see them; each action is
#: dispatched as its key would be.
PAGES: tuple[tuple[str, str, tuple[tuple[tuple[str, str], ...], ...]], ...] = (
    ("navigation", _ids.label("control_panel.page.navigation"), (
        (
            (_ids.button("control_panel.up"), "cursor_up"),
            (_ids.button("control_panel.open"), "open_item"),
            (_ids.button("control_panel.select"), "toggle_select_down"),
        ),
        (
            (_ids.button("control_panel.down"), "cursor_down"),
            (_ids.button("control_panel.parent"), "go_parent"),
            (_ids.button("control_panel.switch"), "switch_pane"),
        ),
    )),
    ("operations", _ids.label("control_panel.page.operations"), (
        (
            (_ids.button("control_panel.copy"), "copy_files"),
            (_ids.button("control_panel.move"), "move_files"),
            (_ids.button("control_panel.rename"), "rename"),
        ),
        (
            (_ids.button("control_panel.delete"), "delete_files"),
            (_ids.button("control_panel.new_folder"), "create_directory"),
            (_ids.button("control_panel.view"), "view_file"),
        ),
        (
            (_ids.button("control_panel.edit"), "edit_file"),
            (_ids.button("control_panel.terminal"), "subshell"),
            (_ids.button("control_panel.jobs"), "jobs"),
        ),
    )),
    ("activity", _ids.label("control_panel.page.activity"), ()),
    ("keyboard", _ids.label("control_panel.page.keyboard"), ()),
)

#: The keyboard page (concept section 7): XeFM's own keyboard, typing into
#: whatever holds focus in the main window. Each key is (cap, kind, value,
#: width): kind "char" types ``value`` (its shifted glyph with Shift on),
#: "key" sends the named key, "mod" toggles a one-shot modifier. Key caps
#: name keys, so they are not translated.
_KEYBOARD_ROWS: tuple[tuple[tuple[str, str, str, float], ...], ...] = (
    (("Esc", "key", "escape", 1), ("Tab", "key", "tab", 1), ("Ctrl", "mod", "ctrl", 1),
     ("Alt", "mod", "alt", 1), ("\u2190", "key", "left", 1), ("\u2193", "key", "down", 1),
     ("\u2191", "key", "up", 1), ("\u2192", "key", "right", 1)),
    tuple((c, "char", c, 1) for c in "1234567890-"),
    tuple((c, "char", c, 1) for c in "qwertyuiop/"),
    (*((c, "char", c, 1) for c in "asdfghjkl'"), ("\u23ce", "key", "enter", 1.6)),
    (("\u21e7", "mod", "shift", 1.6), *((c, "char", c, 1) for c in "zxcvbnm,."),
     ("\u232b", "key", "backspace", 1.6)),
    ((";", "char", ";", 1), ("", "char", " ", 7), ("=", "char", "=", 1)),
)

#: What Shift makes of a non-letter key (a US layout, as the config's key
#: names assume).
_SHIFTED = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&",
            "8": "*", "9": "(", "0": ")", "-": "_", "/": "?", "'": '"', ",": "<",
            ".": ">", ";": ":", "=": "+"}

KEYBOARD_PAGE = next(i for i, page in enumerate(PAGES) if page[0] == "keyboard")
ACTIVITY_PAGE = next(i for i, page in enumerate(PAGES) if page[0] == "activity")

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

    def open(self) -> bool:
        """Open the window. False, logged, where the backend cannot."""
        backend = self.app.backend
        try:
            # It is driven by touch and never takes the keyboard: keys - and a
            # gamepad's buttons - stay with the panes.
            self.single = single_touch_screen(backend)
            self.expanded = not self.single
            self.window = backend.create_window(WINDOW_WIDTH,
                                                COMPACT_HEIGHT if self.single else WINDOW_HEIGHT,
                                                title=_tr.title("control_panel.title"),
                                                style=WindowStyle(activates=False))
        except Exception as e:  # CapabilityNotSupported, or a platform refusal
            logger.warning(f"Control panel not opened: {e}")
            return False
        self.panel = Panel(backend, theme=self.app.panel.theme, window=self.window)
        self.view = _ControlPanelView(self)
        self.panel.add(self.view, x=0, y=0, w=1, h=1)
        self._fit()
        self.window.on_event = self._on_event
        self.window.on_close = self._on_close
        # Follow the main window: whatever repaints it may have changed what
        # this one shows (the cursor, the selection, a job).
        main_render = self.app.panel.render

        def render_both() -> None:
            main_render()
            self.render()

        self.app.panel.render = render_both
        # The menu bar's and the log's place is here now (the Activity page);
        # errors and warnings mark that page while it is not showing.
        self.app.move_chrome_to_control_panel(True)
        self.app.log_alert_hooks.append(self._on_alert)
        self.render()
        logger.info("Control panel opened")
        return True

    def _fit(self) -> None:
        w, h = self.window.size_units
        self.panel.remove(self.view)
        self.panel.add(self.view, x=0, y=0, w=max(1.0, w), h=max(1.0, h))
        if getattr(self, "_log_rect", None) is not None:
            self.panel.remove(self.app.log)   # re-placed at the new size
            self._log_rect = None

    def render(self) -> None:
        if self.panel is not None and self.window is not None and not self.window.closed:
            self._follow_text_input()
            self._place_log()
            self.panel.render()

    def _place_log(self) -> None:
        """The app's log view lives on the Activity page, under the jobs; on
        any other page it is off the panel."""
        view = self.view
        rect = (self.activity_log_rect()
                if view.page == ACTIVITY_PAGE and not self.compact else None)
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
        top = 1.5 + rows + 0.5
        return (0.0, top, max(1.0, w), max(1.0, h - 1.0 - top))

    def _on_alert(self, line: str) -> None:
        if self.view is not None and self.view.page != ACTIVITY_PAGE:
            self.view.unread += 1

    @property
    def compact(self) -> bool:
        return self.single and not self.expanded

    def set_expanded(self, on: bool) -> None:
        """Open the docked panel up to full height, or fold it to its row."""
        if not self.single or self.expanded == on or self.window is None:
            return
        self.expanded = on
        self._expanded_for_text = False
        backend = self.app.backend
        base_w, base_h = backend.base_pixel_size
        frames = backend.screen_frames()
        width = frames[0][0][2] if frames else WINDOW_WIDTH * base_w
        self.window.resize_to_px(width, (WINDOW_HEIGHT if on else COMPACT_HEIGHT) * base_h)
        self.render()

    def _follow_text_input(self) -> None:
        """Show the keyboard while the main window's focus takes typed text (a
        rename field, a search bar, a terminal), and go back to the page that
        was showing when it stops."""
        leaf = self.app.panel.focused_leaf()
        wants = bool(getattr(leaf, "wants_text_input", False))
        view = self.view
        if wants and view.page != KEYBOARD_PAGE and view.page_before_text is None:
            view.page_before_text = view.page
            view.page = KEYBOARD_PAGE
            if self.compact:
                self.set_expanded(True)
                self._expanded_for_text = True
        elif not wants and view.page_before_text is not None:
            if view.page == KEYBOARD_PAGE:
                view.page = view.page_before_text
            view.page_before_text = None
            if self._expanded_for_text:
                self.set_expanded(False)

    def type_key(self, event) -> None:
        """Deliver a key from the keyboard page to the main window, as the
        physical key would arrive. From the main loop rather than from inside
        this window's event handler, so everything it reaches sees the main
        window as the current one."""
        self.app.panel.call_later(0, lambda: self.app.on_event(event))

    def turn(self, step: int) -> None:
        """Show the page ``step`` pages on (wrapping), and repaint. A folded
        panel opens up instead, on the page it was on."""
        if self.compact:
            self.set_expanded(True)
            return
        if self.view is not None:
            self.view.turn(step)
            self.render()

    def run(self, action: str) -> None:
        """Run ``action`` as its key would, then repaint both windows."""
        self.app._menu(action)
        self.render()

    def _on_event(self, event) -> None:
        if event.type is EventType.RESIZE:
            self._fit()
        self.panel.dispatch_event(event)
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
    """Page tabs along the top, the page under them, dots at the bottom."""

    def __init__(self, owner: ControlPanel):
        self.owner = owner
        self.page = 0
        self._hits: list[tuple[float, float, float, float, Any]] = []
        self._drag_start: tuple[float, float] | None = None
        #: The page to return to when the main window stops taking text.
        self.page_before_text: int | None = None
        #: One-shot modifiers on the keyboard page, cleared after a key.
        self.mods: set[str] = set()
        #: Errors and warnings logged since the Activity page last showed.
        self.unread = 0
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

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        theme = ctx.theme
        w, h = ctx.size_units
        self._hits = []
        ctx.fill_rect(0, 0, w, h, Style(bg=theme.surface_bg("content") or (30, 30, 38)))
        if self.owner.compact:
            self._draw_compact(ctx, w, h)
            return
        self._draw_tabs(ctx, w)
        page_id, _label, rows = PAGES[self.page]
        top = 1.5
        bottom = h - 1.0
        if page_id == "navigation":
            top = self._draw_pane_info(ctx, w, top)
        if page_id == "keyboard":
            self._draw_keyboard(ctx, w, top, bottom)
        elif page_id == "activity":
            self._draw_jobs(ctx, w, top, top + ACTIVITY_JOB_ROWS)
        else:
            self._draw_buttons(ctx, rows, w, top, bottom)
        self._draw_dots(ctx, w, h)

    def _draw_compact(self, ctx, w: float, h: float) -> None:
        """The folded panel: the buttons used most and More, in one row."""
        row = [*COMPACT_BUTTONS, (_ids.button("control_panel.more"), None)]
        self._draw_buttons(ctx, (row,), w, 0.4, h - 0.4)
        # More opens the panel up rather than running an action.
        self._hits = [(*h_[:4], ("expand", None)) if h_[4] == ("action", None) else h_
                      for h_ in self._hits]

    def _draw_tabs(self, ctx, w: float) -> None:
        theme = ctx.theme
        n = len(PAGES)
        if self.owner.single:
            # The fold button at the right end of the tab row.
            fold_w = 3.0
            label = _tr.button("control_panel.less")
            style = Style(fg=theme.muted_text)
            if self._pressed == (w - fold_w, 0.0, fold_w, 1.3):
                ctx.round_rect(w - fold_w + 0.2, 0.0, fold_w - 0.4, 1.3,
                               Style(bg=_pressed_face(theme, theme.surface_bg("content") or (30, 30, 38))),
                               hints={"fill": True})
            ctx.draw_text(w - fold_w + (fold_w - ctx.measure_text(label, style)) / 2, 0.1, label, style)
            self._hits.append((w - fold_w, 0.0, fold_w, 1.3, ("collapse", None)))
            w -= fold_w
        tab_w = w / n
        for i, (_page_id, label_id, _rows) in enumerate(PAGES):
            x = i * tab_w
            current = i == self.page
            if self._pressed == (x, 0.0, tab_w, 1.3):
                ctx.round_rect(x + 0.2, 0.0, tab_w - 0.4, 1.3,
                               Style(bg=_pressed_face(theme, theme.surface_bg("content") or (30, 30, 38))),
                               hints={"fill": True})
            style = Style(fg=theme.text if current else theme.muted_text,
                          attr=TextAttribute.BOLD if current else TextAttribute.NORMAL)
            label = _tr.label(label_id)
            if i == ACTIVITY_PAGE and self.unread:
                label = f"{label} ●"
                style = Style(fg=theme.accent, attr=style.attr)
            tw = ctx.measure_text(label, style)
            ctx.draw_text(x + max(0.0, (tab_w - tw) / 2), 0.1, label, style)
            if current:
                ctx.fill_rect(x + 0.5, 1.1, tab_w - 1.0, 0.15, Style(bg=theme.accent))
            self._hits.append((x, 0.0, tab_w, 1.3, ("page", i)))

    def _draw_pane_info(self, ctx, w: float, top: float) -> float:
        """One column per pane, as the panes stand above: where it is, what is
        under its cursor, how much is selected."""
        app = self.owner.app
        theme = ctx.theme
        col_w = w / 2
        for i, side in enumerate(("left", "right")):
            if self._pressed == (i * col_w, top, col_w, 3.0):
                ctx.round_rect(i * col_w + 0.2, top, col_w - 0.4, 3.0,
                               Style(bg=_pressed_face(theme, theme.surface_bg("content") or (30, 30, 38))),
                               hints={"fill": True})
            pane = app.pane(side)
            active = app.pm.active_pane == side
            x = i * col_w + 0.5
            avail = col_w - 1.0
            path_style = Style(fg=theme.accent if active else theme.muted_text,
                               attr=TextAttribute.BOLD if active else TextAttribute.NORMAL)
            ctx.draw_text(x, top, _elide_start(ctx, str(pane["path"]), avail, path_style), path_style)
            files = pane["files"]
            name = _entry_name(files[pane["focused_index"]]) if files else ""
            ctx.draw_text(x, top + 1, _elide_start(ctx, name, avail, Style(fg=theme.text)),
                          Style(fg=theme.text))
            selected = len(pane["selected_files"])
            if selected:
                text = _tr.label("control_panel.selected", count=selected)
                ctx.draw_text(x, top + 2, text, Style(fg=theme.muted_text))
            self._hits.append((i * col_w, top, col_w, 3.0, ("pane", side)))
        return top + 3.5

    def _draw_buttons(self, ctx, rows, w: float, top: float, bottom: float) -> None:
        if not rows:
            return
        theme = ctx.theme
        gap = 0.5
        row_h = max(1.5, (bottom - top - gap * (len(rows) - 1)) / len(rows))
        for r, row in enumerate(rows):
            cols = len(row)
            bw = (w - gap * (cols + 1)) / cols
            y = top + r * (row_h + gap)
            for c, (label_id, action) in enumerate(row):
                x = gap + c * (bw + gap)
                bg = theme.button_bg
                if self._pressed == (x, y, bw, row_h):
                    bg = _pressed_face(theme, bg)
                ctx.round_rect(x, y, bw, row_h, Style(bg=bg), hints={"fill": True})
                label = _tr.button(label_id)
                style = Style(fg=theme.button_text, attr=TextAttribute.BOLD)
                tw = ctx.measure_text(label, style)
                ctx.draw_text(x + max(0.0, (bw - tw) / 2), y + (row_h - 1) / 2, label, style)
                self._hits.append((x, y, bw, row_h, ("action", action)))

    def _draw_keyboard(self, ctx, w: float, top: float, bottom: float) -> None:
        theme = ctx.theme
        gap = 0.3
        rows = len(_KEYBOARD_ROWS)
        row_h = (bottom - top - gap * (rows - 1)) / rows
        shift = "shift" in self.mods
        for r, row in enumerate(_KEYBOARD_ROWS):
            units = sum(k[3] for k in row)
            unit_w = (w - gap * (len(row) + 1)) / units
            x = gap
            y = top + r * (row_h + gap)
            for cap, kind, value, width in row:
                kw = unit_w * width + gap * (width - 1)
                bg = theme.accent if kind == "mod" and value in self.mods else theme.button_secondary_bg
                if self._pressed == (x, y, kw, row_h):
                    bg = _pressed_face(theme, bg)
                face = Style(bg=bg)
                ctx.round_rect(x, y, kw, row_h, face, hints={"fill": True})
                label = cap
                if kind == "char" and shift:
                    label = cap.upper() if cap.isalpha() else _SHIFTED.get(cap, cap)
                style = Style(fg=theme.button_text, attr=TextAttribute.BOLD)
                tw = ctx.measure_text(label, style)
                ctx.draw_text(x + max(0.0, (kw - tw) / 2), y + (row_h - 1) / 2, label, style)
                self._hits.append((x, y, kw, row_h, ("keyboard", (kind, value))))
                x += kw + gap

    def _press_key(self, kind: str, value: str) -> None:
        """A key of the keyboard page went down."""
        from puikit.event import Event, char_key_event

        if kind == "mod":
            self.mods ^= {value}
            return
        mods = frozenset(m for m in self.mods if m != "shift")
        shift = "shift" in self.mods
        if kind == "key":
            event = Event(type=EventType.KEY, key=value,
                          modifiers=mods | ({"shift"} if shift else set()))
        elif mods and value.isalpha():
            # A chord (Ctrl+C): the letter as a key, with no text to insert.
            event = Event(type=EventType.KEY, key=value.lower(), modifiers=mods)
        else:
            char = (value.upper() if value.isalpha() else _SHIFTED.get(value, value)) if shift else value
            event = char_key_event(char, mods)
        self.mods.clear()
        self.owner.type_key(event)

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
                ctx.fill_rect(0.0, y, w, 1.0,
                              Style(bg=_pressed_face(theme, theme.surface_bg("content") or (30, 30, 38))))
            text = task.title.rstrip("… ")
            if task.detail:
                text = f"{text} {task.detail}"
            ctx.draw_text(0.5, y, _elide_start(ctx, text, w - 1.0, Style(fg=theme.text)),
                          Style(fg=theme.text))
            self._hits.append((0.0, y, w, 1.0, ("action", "jobs")))
            y += 1

    def _draw_dots(self, ctx, w: float, h: float) -> None:
        theme = ctx.theme
        n = len(PAGES)
        dots = "  ".join("●" if i == self.page else "○" for i in range(n))
        style = Style(fg=theme.muted_text)
        tw = ctx.measure_text(dots, style)
        ctx.draw_text((w - tw) / 2, h - 1.0, dots, style)

    # --- input ---------------------------------------------------------------

    def handle_event(self, event) -> bool:
        if PAGES[self.page][0] == "keyboard" and not self.owner.compact:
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

    def turn(self, step: int) -> None:
        self.page = (self.page + step) % len(PAGES)

    def _hit(self, x: float, y: float):
        """``(rectangle, what)`` of the target at ``x, y``, or None."""
        for hx, hy, hw, hh, what in self._hits:
            if hx <= x < hx + hw and hy <= y < hy + hh:
                return (hx, hy, hw, hh), what
        return None

    def _keyboard_event(self, event) -> bool:
        """The keyboard page types on the press, for speed, and has no page
        swipe (a fast typist's finger slides); its tabs still turn the page."""
        if event.type is EventType.MOUSE_DOWN:
            hit = self._hit(event.x, event.y)
            if hit is None:
                return False
            rect, (kind, value) = hit
            if kind == "keyboard":
                self._pressed = rect
                self._press_key(kind=value[0], value=value[1])
            elif kind == "page":
                self._pressed = rect
                self.page = value
            return True
        if event.type is EventType.MOUSE_UP:
            self._pressed = None
            return True
        return event.type in (EventType.MOUSE_CLICK, EventType.MOUSE_DRAG)

    def _activate(self, what) -> None:
        kind, value = what
        if kind == "expand":
            self.owner.set_expanded(True)
        elif kind == "collapse":
            self.owner.set_expanded(False)
        elif kind == "page":
            self.page = value
        elif kind == "pane":
            if self.owner.app.pm.active_pane != value:
                self.owner.run("switch_pane")
        elif kind == "action":
            self.owner.run(value)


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


def _entry_name(path) -> str:
    """The last component of a listing entry (a path or a URI string)."""
    text = str(path).rstrip("/\\")
    return text.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] or str(path)


def _elide_start(ctx, text: str, avail: float, style: Style) -> str:
    """``text`` cut from the start with "…" to fit ``avail`` - a path's end is
    the part worth keeping."""
    if ctx.measure_text(text, style) <= avail:
        return text
    while text and ctx.measure_text("…" + text, style) > avail:
        text = text[1:]
    return "…" + text
