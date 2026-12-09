"""The Activity screen: the background tasks and the log, on a tab of its own.

``LOG_PLACEMENT`` decides where the log goes: under the panes (``'pane'``),
or on the Activity screen (``'tab'``), a tab of the window pinned beside the
file manager's that cannot be closed - and ``'auto'`` puts it there while
the control panel is open (XeFM Pocket), whose screen has no room for a log
under the panes. The screen is :data:`xefm.screens.ACTIVITY`; what it shows
is the Panel's base, swapped for the panes while it is on
(``XeFMApp._apply_main_layout``): :class:`TaskRows` over the app's log view.

On the Activity screen the keys act on the log and the window, never on the
panes hidden behind it (:data:`ACTIONS`); the command palette offers the
same (:class:`ActivitySurface`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from puikit import EventType, Style
from puikit.widgets import Widget

from xefm.dialog_geometry import tap_pitch
from xefm.i18n import core as _tr
from xefm import surface_actions

if TYPE_CHECKING:
    from xefm.app import XeFMApp

#: Background tasks listed over the log, at most.
TASK_ROWS = 3

#: A row's pitch on vector (the choice dialog's), raised to a finger's on a
#: touch screen.
_GUI_ROW_PITCH = 1.3

#: The file list's actions that still mean something on the Activity screen:
#: the app-wide ones, the log's, the tasks list, the palette and the menu bar.
ACTIONS = frozenset(surface_actions.APP_WIDE | {
    "command_palette", "menu", "tasks",
    "scroll_log_up", "scroll_log_down", "scroll_log_page_up", "scroll_log_page_down",
    "copy_log_selection", "copy_log_all",
})


def wanted(config: Any, control_panel_open: bool) -> bool:
    """Whether the log goes on the Activity screen (``LOG_PLACEMENT``)."""
    setting = getattr(config, "LOG_PLACEMENT", "auto")
    if setting == "tab":
        return True
    if setting == "pane":
        return False
    return control_panel_open


class TaskRows(Widget):
    """The running background tasks, one row each (a tap opens the tasks
    list), over the log; one row saying there are none when none run."""

    focusable = False

    def __init__(self, app: "XeFMApp") -> None:
        self.app = app

    def _rows(self) -> int:
        return min(max(len(self.app.tasks.background_tasks()), 1), TASK_ROWS)

    @staticmethod
    def _pitch(ctx) -> float:
        """A row's pitch: a character row on a grid, a little more on vector,
        and as tall as a finger needs on a touch screen - a row is tapped."""
        return tap_pitch(ctx, _GUI_ROW_PITCH if getattr(ctx, "vector_shapes", False) else 1.0)

    def measure(self, ctx, axis, available):
        from puikit.layout import SizeRequest
        if axis != "y":
            return SizeRequest()
        h = self._rows() * self._pitch(ctx)
        return SizeRequest(min=h, preferred=h, max=h)

    def draw(self, ctx) -> None:
        theme = ctx.theme
        w, _h = ctx.size_units
        # Along a screen's edges the rows keep their room (xefm.screen_edge).
        from xefm import screen_edge
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        x = 0.5 + edge_l
        avail = w - 1.0 - edge_l - edge_r
        pitch = self._pitch(ctx)
        # The text sits in the middle of its row.
        inset = (pitch - 1.0) / 2
        tasks = self.app.tasks.background_tasks()
        if not tasks:
            ctx.draw_text(x, inset, _tr.label("activity.no_tasks"), Style(fg=theme.muted_text))
            return
        style = Style(fg=theme.text)
        for i, task in enumerate(tasks[:TASK_ROWS]):
            y = i * pitch + inset
            text = task.title.rstrip("… ")
            if task.detail:
                text = f"{text} {task.detail}"
            # How far it is, as the tasks list says it (#1155).
            text += f" — {self.app._task_percent(task) or task.busy_label}"
            ctx.draw_text(x, y, elide_start(ctx, text, avail, style), style)

    def handle_event(self, event) -> bool:
        if event.type is EventType.MOUSE_CLICK and self.app.tasks.background_tasks():
            self.app.show_tasks()
            self.app.panel.render()
            return True
        return False


class ActivitySurface:
    """What the command palette asks of the screen it opens over
    (``XeFMApp._palette_surface``): on the Activity screen, the actions in
    :data:`ACTIONS` the app can run - never one that acts on the panes."""

    def __init__(self, app: "XeFMApp") -> None:
        self.app = app

    @property
    def palette_context(self) -> str:
        from xefm.actions import FILER
        return FILER

    def palette_actions(self) -> set[str]:
        handlers = self.app._filer_handlers()
        return {name for name in ACTIONS if name in handlers}

    def run_action(self, name: str) -> None:
        self.app.dispatch(name)


def elide_start(ctx, text: str, avail: float, style: Style) -> str:
    """``text`` cut from the start with "…" to fit ``avail`` - a path's end is
    the part worth keeping."""
    if ctx.measure_text(text, style) <= avail:
        return text
    while text and ctx.measure_text("…" + text, style) > avail:
        text = text[1:]
    return "…" + text
