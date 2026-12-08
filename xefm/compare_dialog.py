"""CompareSelectDialog — the modal that builds a :class:`~xefm.compare_selection.CompareCriteria`
for the ``compare_selection`` action (the ``W`` key).

A compact, keyboard-first list (no Tab, no buttons):

- **Up / Down** move focus between rows — the three condition rows (Size /
  Modified / Content) and the "Preserve current selection" toggle.
- Each condition row is a real :class:`~puikit.widgets.Checkbox` (enable this
  attribute) plus a segmented option picker: **Space** toggles the checkbox,
  **Left / Right** choose the relation. The chosen segment is drawn with a filled
  highlight — a rounded pill on a vector (GUI) backend, a background block on a
  character grid — never a font-weight change (which would resize proportional
  text). ``any`` = the checkbox is off, i.e. don't compare this attribute.
- **Enter** accepts, **Esc** cancels. The hint band along the bottom, mirroring
  the title bar, names whichever of those the focused row actually answers to.

The selection folds into the active pane, replacing the current selection unless
Preserve is on. (The engine still supports orphan selection; this dialog does not
expose it.)
"""

from __future__ import annotations

import dataclasses
from typing import Any, Callable, Optional

from puikit.backend import Style
from puikit.event import Event, EventType
from puikit.focus import FocusContainer
from puikit.layout import LayoutContext, SizeRequest
from puikit.theme import DEFAULT_THEME
from puikit.widgets import Checkbox
from puikit.widgets.base import Widget

from xefm.compare_selection import CompareCriteria
from xefm.dialog_geometry import (panel_size, HINT_ROWS, animate_open, draw_hint_row,
                                  draw_title_bar, pane_anchored_box)
from xefm.hint_bar import click_hint, hints_width, key, per_language
from xefm.i18n import core as _tr
from xefm.i18n import ids as _ids

# (label, relation options). The Checkbox is the on/off; the options are the real
# relations (no "any" — that is the box being unchecked). Values are CompareCriteria's.
_SIZE = (_ids.label("compare.size"), ["equal", "differs"])
_MTIME = (_ids.label("compare.modified"), ["same", "newer", "older"])
_CONTENT = (_ids.label("compare.content"), ["equal", "differs"])
#: What each relation value reads as on screen.
_OPTION_IDS = {"equal": _ids.label("compare.option.equal"),
               "differs": _ids.label("compare.option.differs"),
               "same": _ids.label("compare.option.same"),
               "newer": _ids.label("compare.option.newer"),
               "older": _ids.label("compare.option.older")}

_OPT_GAP = 2.0  # base units between option segments
_CB_MARK = 4.0  # checkbox mark + gap gutter in base units (PuiKit "[ ] " label_x)


class ConditionRow(Widget):
    """One attribute on a single line: a :class:`Checkbox` (enable) + a segmented
    relation picker. ``value`` is ``"any"`` while the box is unchecked, else the
    chosen relation. Space toggles the box; Left/Right move the relation."""

    focusable = True

    #: x (base units) where the option run starts, set by the dialog so the rows
    #: align their segments under a common gutter past the widest checkbox.
    opt_x0 = 14.0

    def __init__(self, label: str, options: list[str]):
        self.checkbox = Checkbox(_tr.label(label), checked=False)
        self.options = options
        #: The options as drawn, in the language in force (#882).
        self.shown = [_tr.label(_OPTION_IDS[o]) for o in options]
        self.index = 0
        self._cb_x = (1.0, 1.0)                       # checkbox hit range, set at draw
        self._opt_hits: list[tuple[float, float, int]] = []

    @property
    def value(self) -> str:
        return self.options[self.index] if self.checkbox.checked else "any"

    def toggle(self) -> None:
        self.checkbox.toggle()

    def move(self, delta: int) -> None:
        self.index = max(0, min(len(self.options) - 1, self.index + delta))

    def set_index(self, i: int) -> None:
        if 0 <= i < len(self.options):
            self.index = i

    def measure(self, ctx: LayoutContext, axis: str, available: float) -> SizeRequest:
        if axis == "y":
            return self.checkbox.measure(ctx, "y", available)  # match the checkbox height
        return SizeRequest(min=self.opt_x0 + 6.0, preferred=self.opt_x0 + 24.0,
                           max=float("inf"))

    def draw(self, ctx) -> None:
        theme = ctx.theme or DEFAULT_THEME
        hu = ctx.size_units[1]
        focused = ctx.focused
        # Row surface: the dialog filled it (via the draw_child "bg" hint) with the
        # popup surface or, when focused, the hover tint. Text/marks must carry
        # that bg explicitly — a bare bg=None resolves to the layer default (dark),
        # which shows through as black on a grid backend.
        row_bg = theme.hover_bg if focused else theme.popup_bg

        active = self.checkbox.checked
        cb_w = _CB_MARK + ctx.measure_text(self.checkbox.label)  # proportional, matches render
        ctx.draw_child(self.checkbox, 0.0, 0, cb_w, hu, hints={"focused": focused})
        self._cb_x = (0.0, cb_w)

        # Segments. The current one gets a filled highlight (a pill on vector, a
        # block on a grid); selection/enabled state is color only — no bold, so a
        # proportional font never reflows the row when it changes.
        pad = 0.6 if ctx.vector_shapes else 0.0
        line_h = ctx.line_height()
        vy = max(0.0, (hu - line_h) / 2.0)
        x = self.opt_x0
        self._opt_hits = []
        for i, opt in enumerate(self.shown):
            w = ctx.measure_text(opt)
            current = i == self.index
            if current:
                seg_bg = theme.selection_active_bg if active else theme.selection_inactive_bg
                ctx.round_rect(x - pad, vy - 0.1, w + 2 * pad, line_h + 0.2,
                               Style(bg=seg_bg), radius=None, hints={"fill": True})
                fg = theme.text
            else:
                seg_bg = row_bg
                fg = theme.text if active else theme.muted_text
            ctx.draw_text(x, vy, opt, Style(fg=fg, bg=seg_bg))
            self._opt_hits.append((x - pad, x + w + pad, i))
            x += w + _OPT_GAP

    def handle_event(self, event: Event) -> bool:
        if event.type is EventType.MOUSE_CLICK and event.x is not None:
            if self._cb_x[0] <= event.x < self._cb_x[1]:
                self.checkbox.toggle()
                return True
            for x0, x1, i in self._opt_hits:
                if x0 <= event.x < x1:
                    self.set_index(i)
                    return True
        return False


class CompareSelectDialog(FocusContainer, Widget):
    """Modal criteria picker. Construct via :func:`show_compare_select`, which sizes
    and pushes the layer; this class owns layout, focus, and events."""

    focusable = True
    focus_stop_when_empty = True

    _TITLE_ROWS = 3.0  # rows the title bar occupies when sizing (grid; vector is less)
    _INTRO = per_language(lambda: _tr.label("compare.intro"))
    _HINT_COND = per_language(lambda: (
        key("←/→", _tr.label("hint.compare_dialog.choose")),
        key("Space", _tr.label("hint.compare_dialog.on_off")),
        key("Enter", _tr.label("hint.compare_dialog.select")),
        key("Esc", _tr.label("hint.compare_dialog.cancel")),
    ))
    _HINT_OTHER = per_language(lambda: (
        key("Space", _tr.label("hint.compare_dialog.toggle")),
        key("Enter", _tr.label("hint.compare_dialog.select")),
        key("Esc", _tr.label("hint.compare_dialog.cancel")),
    ))

    def __init__(self, on_result: Callable[[Optional[CompareCriteria]], None],
                 *, allow_path_match: bool = False):
        self.title = _tr.title("compare.title")
        self.on_result = on_result
        self._panel: Any = None

        self._size = ConditionRow(*_SIZE)
        self._mtime = ConditionRow(*_MTIME)
        self._content = ConditionRow(*_CONTENT)
        self._conditions = [self._size, self._mtime, self._content]
        # Pairing by path is offered only where it could change the answer — with
        # a search-results pane on one side. A directory pane holds direct
        # children, whose path below the pane *is* their basename, so the row is
        # left out rather than shown dead: PuiKit's Checkbox has no disabled
        # state, and inventing one here is the toolkit's job, not XeFM's.
        self._match_path = (
            Checkbox(_tr.label("compare.match_path"), checked=False)
            if allow_path_match else None)
        self._preserve = Checkbox(_tr.label("compare.preserve_selection"), checked=False)
        #: The plain checkbox rows under the conditions, in focus/draw order.
        self._toggles = [c for c in (self._match_path, self._preserve) if c]

        self._focused: Any = self._size
        #: The box's extent as last drawn: a click outside it cancels.
        self._box: tuple[float, float] = (0.0, 0.0)
        self._child_rects: list[tuple[Any, tuple[float, float, float, float]]] = []

    # --- focus ---------------------------------------------------------------

    def focus_children(self) -> list[Any]:
        return [*self._conditions, *self._toggles]

    def _move_focus(self, delta: int) -> None:
        kids = self.focus_children()
        i = kids.index(self._focused) if self._focused in kids else 0
        self._focused = kids[(i + delta) % len(kids)]

    # --- geometry ------------------------------------------------------------

    def _toggle_y0(self, title_bottom: float, row_h: float) -> float:
        """Row the first plain checkbox sits on: under the conditions, past a gap."""
        cond_top = float(int(title_bottom) + 2)   # blank row under the intro
        return cond_top + len(self._conditions) * row_h + 1.0

    def _content_bottom(self, title_bottom: float, row_h: float) -> float:
        """Where the top-down layout ends — what :meth:`show` sizes the box from.
        Rows are ``row_h`` tall (a Checkbox — taller than a cell on vector), and
        how many toggle rows there are depends on whether the path-match option is
        offered. The hint band is chrome and hangs off the bottom of the box, not
        off the content."""
        return self._toggle_y0(title_bottom, row_h) + len(self._toggles) * row_h

    def _box_height(self, title_bottom: float, row_h: float) -> float:
        # Content, a blank row of air, then the band's rule / keys / bottom border.
        return self._content_bottom(title_bottom, row_h) + 1.0 + HINT_ROWS

    def _opt_gutter(self, measure) -> float:
        """x where the option segments start: past the widest checkbox (mark gutter
        + label) + a gap. ``measure`` is a text-width function — pass the proportional
        ``ctx.measure_text`` at draw so the gutter matches the rendered labels."""
        return _CB_MARK + max(measure(r.checkbox.label) for r in self._conditions) + 2.0

    def _content_width(self, measure) -> float:
        """Width of the widest content line (base units), so the box hugs its text
        instead of a fixed span: the intro, the longest key hint, the plain
        checkboxes, and the widest condition row (gutter + segments). ``measure``
        measures in the face the text is drawn in (a LayoutContext's or a draw
        context's ``measure_text``), so the box fits what renders."""
        opt_x0 = self._opt_gutter(measure)
        row_w = max(
            opt_x0 + sum(measure(o) for o in r.shown)
            + _OPT_GAP * (len(r.options) - 1) + 0.7  # trailing pill pad
            for r in self._conditions)
        return max(
            measure(self._INTRO),
            hints_width(self._HINT_COND, measure),
            max(_CB_MARK + measure(c.label) for c in self._toggles),
            row_w,
        )

    # --- lifecycle -----------------------------------------------------------

    def show(self, panel: Any, *, region=None, z: int = 70) -> None:
        self._panel = panel
        sw, sh = panel_size(panel)
        # Size to the content up front, measured the way it will draw (the
        # Panel's LayoutContext folds a font-less style to the UI font on a
        # GUI, as a draw does), so no draw-time re-fit is needed.
        lc = panel.layout_context()
        measure = lc.measure_text
        row_h = self._size.measure(lc, "y", 0.0).preferred
        w = float(min(int(sw) - 4, self._content_width(measure) + 4.0))  # +2 margin/side
        h = float(min(sh - 2.0, self._box_height(self._TITLE_ROWS, row_h)))
        hints: dict[str, Any] = {"shadow": True, "w": w, "h": h}
        if region is not None:
            w, x = pane_anchored_box(w, sw, region)
            hints["w"] = w
            hints["x"] = x
        panel.push_layer(self, z=z, hints=hints)
        animate_open(panel, self)

    def _finish(self, criteria: Optional[CompareCriteria]) -> None:
        panel = self._panel
        if panel is not None and panel.has_layer(self):
            panel.remove_layer(self)
        if self.on_result is not None:
            self.on_result(criteria)

    def _accept(self) -> None:
        self._finish(self._criteria())

    def _criteria(self) -> CompareCriteria:
        return CompareCriteria(
            size=self._size.value,
            mtime=self._mtime.value,
            content=self._content.value,
            include_missing=False,
            match_path=bool(self._match_path and self._match_path.checked),
            mode=("add" if self._preserve.checked else "replace"),
        )

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        theme = ctx.theme
        surface_bg = theme.popup_bg if theme is not None else None
        border = theme.popup_border if theme is not None else None
        text_fg = theme.text if theme is not None else None
        box_style = Style(bg=surface_bg, fg=border)
        box_w, box_h = ctx.size_units
        self._box = (box_w, box_h)
        ctx.draw_box(0, 0, box_w, box_h, box_style, hints={"fill": True})
        y = draw_title_bar(ctx, self.title, surface_bg=surface_bg, border=border, y=1.0)
        self._child_rects = []
        lc = ctx.layout_context()
        row_h = self._size.measure(lc, "y", 0.0).preferred

        ctx.draw_text(2, y, self._INTRO, Style(bg=surface_bg, fg=text_fg))

        # Align the segments under one gutter, past the widest checkbox. Measured
        # with ctx.measure_text (proportional on GUI) so it matches the rendered
        # labels — a monospace measure would push the options too far right.
        opt_x0 = self._opt_gutter(ctx.measure_text)

        # Each row gets an explicit "bg" hint so its children inherit the popup
        # surface (or the hover tint when focused) instead of the dark layer
        # default — otherwise bg=None text shows through black on a grid backend.
        hover_bg = theme.hover_bg if theme is not None else None

        cond_top = float(int(y) + 2)
        row_y = cond_top
        for row in self._conditions:
            row.opt_x0 = opt_x0
            focused = self._focused is row
            ctx.draw_child(row, 2, row_y, box_w - 4, row_h,
                           hints={"focused": focused,
                                  "bg": hover_bg if focused else surface_bg})
            self._child_rects.append((row, (2.0, box_w - 2.0, row_y, row_y + row_h)))
            row_y += row_h

        toggle_y = self._toggle_y0(y, row_h)
        for toggle in self._toggles:
            tfocus = self._focused is toggle
            ctx.draw_child(toggle, 2, toggle_y, box_w - 4, row_h,
                           hints={"focused": tfocus,
                                  "bg": hover_bg if tfocus else surface_bg})
            self._child_rects.append(
                (toggle, (2.0, box_w - 2.0, toggle_y, toggle_y + row_h)))
            toggle_y += row_h

        # Key hint as the bottom band, mirroring the title bar. What it names
        # follows the focused row: a condition row answers to ←/→ as well.
        self._hint_hits = draw_hint_row(ctx, self._hint(), surface_bg=surface_bg, border=border, owner=self)

    def _hint(self) -> str:
        return self._HINT_COND if isinstance(self._focused, ConditionRow) else self._HINT_OTHER

    # --- events --------------------------------------------------------------

    #: The keys the hint band names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.KEY:
            self._on_key(event)
            return True
        if event.type in (EventType.MOUSE_DOWN, EventType.MOUSE_UP,
                          EventType.MOUSE_CLICK):
            self._on_mouse(event)
            return True
        return True  # modal: swallow the rest

    def _on_key(self, event: Event) -> None:
        key = event.key
        if event.means("escape"):
            self._finish(None)
            return
        if event.means("enter"):
            self._accept()
            return
        if key == "up":
            self._move_focus(-1)
        elif key == "down":
            self._move_focus(1)
        elif key in ("left", "right") and isinstance(self._focused, ConditionRow):
            self._focused.move(-1 if key == "left" else 1)
        elif key == "space":
            f = self._focused
            if isinstance(f, ConditionRow) or f in self._toggles:
                f.toggle()
        self._render()

    def _on_mouse(self, event: Event) -> None:
        if event.x is None or event.type is not EventType.MOUSE_CLICK:
            return
        bw, bh = self._box
        if bw and not (0 <= event.x < bw and 0 <= (event.y or 0.0) < bh):
            self._finish(None)  # a click outside dismisses, as other pickers do
            return
        for widget, (x0, x1, y0, y1) in self._child_rects:
            if x0 <= event.x < x1 and y0 <= event.y < y1:
                self._focused = widget
                if isinstance(widget, ConditionRow):
                    widget.handle_event(dataclasses.replace(
                        event, x=event.x - x0, y=event.y - y0))
                elif widget in self._toggles:
                    widget.toggle()
                self._render()
                return

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.render()


def show_compare_select(panel: Any, *, region=None,
                        on_result: Callable[[Optional[CompareCriteria]], None],
                        allow_path_match: bool = False,
                        z: int = 70) -> CompareSelectDialog:
    """Push a modal :class:`CompareSelectDialog` over ``panel`` and return it. The
    assembled :class:`CompareCriteria` is reported through ``on_result`` (``None``
    on cancel). ``region`` anchors it over a pane like the other pickers.

    ``allow_path_match`` adds the "Match the whole path shown" row; the caller
    passes it when either pane is a virtual (search-results) listing, which is
    the only case where pairing by path differs from pairing by name."""
    dialog = CompareSelectDialog(on_result=on_result,
                                 allow_path_match=allow_path_match)
    dialog.show(panel, region=region, z=z)
    return dialog
