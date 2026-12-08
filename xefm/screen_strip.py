"""The tab strip over a terminal or AI agent screen (discussion #1019).

Each session's screen carries one, a layer of its own under the session's
view, at the top of the window; it lists the screens of the same group - the
terminal's, or the AI agents' - as tabs, the one on now in front, and a ``+``
last that opens another of the group. It shows only while the group has two
screens or more, the way a pane shows its folder tabs; the view below gives
up the strip's height while it does.

The layer sits above the view (PuiKit draws a screen from its topmost
``cover`` layer up, and the view is one, so a layer under it is never drawn)
but takes no events (it is not interactive): the keys and the focus stay the
view's, and a click on the strip reaches the view, above its own top edge,
which hands it back to the app (``on_strip_event``); the app asks
:meth:`ScreenStrip.hit` what was clicked. Code that looks for the topmost
layer of a screen skips it (:func:`is_strip`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from puikit.widgets.base import CONTROL_HEIGHT, Widget

from xefm.tab_strip import NEW_TAB, TAB_HEIGHT_GUI, Tab, TabStrip, strip_colors, tab_height

#: The inset above and below the tabs and at the sides, in device pixels,
#: where the backend draws them (a terminal's strip is one row, flush).
PAD_PX = 4.0

#: What :meth:`ScreenStrip.hit` returns for a tab's close button, with the
#: tab's index: ``(CLOSE, index)``.
CLOSE = "close"


def is_strip(layer: Any) -> bool:
    """Whether ``layer`` is the chrome a session's screen draws over its view
    (#1019): never what a screen shows on top."""
    return isinstance(layer, (ScreenStrip, SessionFrame))


def top_surface(panel: Any, under: Any = None) -> Any:
    """The topmost shown layer (under ``under``) that is not a screen strip,
    or None: the view, viewer or dialog a screen shows on top."""
    layers = [layer for layer in panel.shown_layers(under) if not is_strip(layer)]
    return layers[-1] if layers else None


def strip_height(backend: Any, tap: float = 0.0) -> float:
    """The strip's height in base units on ``backend``: one row on a grid,
    the taller tab - at least ``tap``, the height a finger needs (PuiKit's
    tap_height) - and the same inset above and below it where it draws
    vector shapes."""
    caps = getattr(backend, "capabilities", None)
    if caps is None or not caps.supports("vector_shapes"):
        return 1.0
    bh = backend.base_size[1] or 1
    return max(TAB_HEIGHT_GUI, tap) + 2 * PAD_PX / bh


class ScreenStrip(Widget):
    """The window's tab strip (#1019): ``tabs()`` returns the tabs
    (:class:`Tab`) - the file manager's first, pinned - and the index of the
    one on screen; the ``+`` chip is added here. It shows while there is a
    session (two tabs or more) and takes no room otherwise. One instance: the
    file manager's layout places it under the menu bar, and a session's
    :class:`SessionFrame` draws the same one at the same place."""

    focusable = False

    def __init__(self, tabs: Callable[[], tuple[list, int]],
                 on_event: Callable[[Any, float, float], bool] | None = None,
                 pinned: Callable[[], int] = lambda: 1) -> None:
        self._tabs = tabs
        #: How many tabs at the front stay where they are: the file
        #: manager's, and the Activity screen's when there is one.
        self._pinned = pinned
        self._strip = TabStrip()
        self._count = 0
        #: Where the app handles a pointer event on the strip:
        #: ``on_event(event, x, y)`` in the strip's own units.
        self.on_event = on_event

    def shown(self) -> bool:
        return len(self._tabs()[0]) >= 2

    def measure(self, ctx, axis, available):
        from puikit.layout import SizeRequest
        if axis != "y":
            return SizeRequest()
        if not self.shown():
            return SizeRequest(min=0.0, preferred=0.0, max=0.0)
        base_h = getattr(ctx, "base_h", 0) or 0
        h = 1.0 if getattr(ctx, "snap", True) else \
            tab_height(ctx) + (2 * PAD_PX / base_h if base_h else 0.0)
        return SizeRequest(min=h, preferred=h, max=h)

    def draw(self, ctx) -> None:
        tabs, current = self._tabs()
        if len(tabs) < 2:
            self._strip.clear()
            self._count = 0
            return
        self._count = len(tabs)
        wu, hu = ctx.size_units
        if ctx.vector_shapes:
            bw, _bh = ctx.base_size
            pad_x = PAD_PX / bw if bw else 0.0
        else:
            pad_x = 1.0
        tab_h = tab_height(ctx)
        # Centred: the same inset above and below (none on a grid's one row).
        top = max(0.0, (hu - tab_h) / 2)
        # Along a screen's edges the ends keep their room (xefm.screen_edge).
        from xefm import screen_edge
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        colors = strip_colors(ctx.theme, opacity=getattr(ctx, "surface_opacity", 1.0))
        self._strip.draw(ctx, [*tabs, Tab(NEW_TAB)], current, pad_x + edge_l, top,
                         max(0.0, wu - 2 * pad_x - edge_l - edge_r), emphasis=True,
                         ground_height=hu, height=tab_h, colors=colors)

    def hit(self, x: float, y: float) -> int | str | tuple | None:
        """What a click at ``(x, y)`` (the strip's own units) lands on: a tab's
        index, ``(CLOSE, index)`` for its close button, :data:`NEW_TAB`, or
        None."""
        closing = self._strip.hit_close(x, y)
        if closing is not None:
            return (CLOSE, closing)
        index = self._strip.hit(x, y)
        if index is None:
            return None
        return NEW_TAB if index == self._count else index

    # Dragging a tab to another place (the strip's own units), as
    # :class:`~xefm.tab_strip.TabStrip` keeps it; the pinned tabs and the
    # ``+`` never move.

    def press(self, x: float, y: float) -> bool:
        return self._strip.press(x, y, self._count, self._pinned())

    def drag(self, x: float) -> bool:
        return self._strip.drag(x, self._count)

    def release(self) -> tuple[int, int] | None:
        return self._strip.release()

    def take_click(self) -> bool:
        return self._strip.take_click()

    def handle_event(self, event) -> bool:
        """In the file manager's layout the strip gets its pointer events
        itself, in its own units."""
        if self.on_event is None or event.x is None or event.y is None:
            return False
        return bool(self.on_event(event, event.x, event.y))


class SessionFrame(Widget):
    """What a session's screen shows around its view (#1019): the window's
    chrome - the menu bar (where it is in the window, not the OS's), the tab
    strip, the status bar - the very widgets the file manager's layout
    places, drawn here at the same places and heights, so moving between
    screens changes only what is between them. A full-window layer over the
    view, not interactive: it draws only the bands, and the view, laid out
    between them, hands the app a pointer event that lands on one."""

    focusable = False

    def __init__(self, app: Any) -> None:
        self.app = app

    def draw(self, ctx) -> None:
        app = self.app
        wu, hu = ctx.size_units
        menu_h, strip_h, status_h = app._chrome_bands()
        if menu_h:
            ctx.draw_child(app.menu_bar, 0, 0, wu, menu_h, hints={"surface": "header"})
        if strip_h:
            ctx.draw_child(app.window_tabs, 0, menu_h, wu, strip_h)
        if status_h:
            ctx.draw_child(app.status, 0, hu - status_h, wu, status_h,
                           hints={"surface": "status"})

    def handle_event(self, event) -> bool:
        return False


def chrome_bands(backend: Any, *, menu_in_window: bool, strip: bool,
                 menu_height: float | None = None,
                 status_height: float | None = None,
                 status_in_window: bool = True,
                 tap: float = 0.0) -> tuple[float, float, float]:
    """The heights of a screen's chrome on ``backend``, in base units, as the
    file manager's layout measures them: the menu bar (none where the OS
    has it; ``menu_height`` on a pixel layout when the bar was given one),
    the tab strip (none without a session), the status bar. ``tap`` is the
    least height of a part a finger taps (the window's PuiKit tap_height),
    which the menu bar and the strip are raised to."""
    caps = getattr(backend, "capabilities", None)
    pixel = caps is not None and caps.supports("pixel_layout")
    base_h = backend.base_size[1] if pixel else 0
    menu_h = (max(menu_height or CONTROL_HEIGHT, tap) if pixel else 1.0) if menu_in_window else 0.0
    strip_h = strip_height(backend, tap) if strip else 0.0
    from xefm.app import BAR_PAD_PX
    status_h = 1.0 + (BAR_PAD_PX / base_h if base_h else 0.0)
    if pixel and status_height:
        status_h = status_height   # a touch device's bar (xefm.hint_bar)
    if not status_in_window:
        status_h = 0.0             # on the control panel's screen (two screens)
    return menu_h, strip_h, status_h
