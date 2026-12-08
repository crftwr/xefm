"""SortDialog — the specialized sort picker for the ``sort`` action (the
``S`` key), replacing the generic popup menu (issue #237).

A compact, keyboard-first modal (no Tab, no buttons):

- **Up / Down** choose the sort key (Filename / Extension / Size / Timestamp).
- **Left / Right** choose the order — Left is always ascending, Right always
  descending, regardless of which key row is selected.
- **F / E / S / T** choose the matching sort key directly and close the dialog
  immediately (keeping the current order), so the common case stays two
  keystrokes: ``S`` then a letter. (The letters are not displayed — the rows'
  initials are the keys.)
- **Enter** applies, **Esc** cancels. A click on a key row applies it (like the
  menu it replaces); a click on an order segment just switches the order.

The pane's layout may add rows below the sort keys, one per column whose
values are computed (#633): sorting by one of those orders *this folder only*,
by the values the pane already has. A row whose values are still coming in is
greyed out until every one has landed.

Below the Ascending/Descending segments sits an **explanation line** — e.g.
``1 KB → 1 MB → 1 GB  (smallest first)`` — because Ascending/Descending is
hard to grasp in the abstract, especially for size and timestamp. It follows
the selected key and order live. The keys sit below *that*, in the hint band
along the bottom edge that mirrors the title bar.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from puikit.backend import Style
from puikit.event import Event, EventType
from puikit.font import Font
from puikit.theme import DEFAULT_THEME
from puikit.widgets.base import Widget

from xefm import sort_keys
from xefm.dialog_geometry import (panel_size, fit_pitch, tap_pitch, HINT_ROWS, animate_open, draw_hint_row,
                                  draw_title_bar, pane_anchored_box)
from xefm.hint_bar import click_hint, hints_width, key, per_language
from xefm.i18n import core as _tr

#: Order segments, indexed by ``sort_reverse`` (False = Ascending).
def _orders() -> tuple:
    return (_tr.label("sort_dialog.ascending"), _tr.label("sort_dialog.descending"))

_OPT_GAP = 2.0  # base units between the order segments (matches compare_dialog)

#: Vertical pitch of a key row. A character grid needs whole rows; on a vector
#: (GUI) backend a 1.0-unit pitch packs the proportional lines edge to edge, so
#: the rows get extra air between them.
_GRID_ROW_PITCH = 1.0
_GUI_ROW_PITCH = 1.3


class SortDialog(Widget):
    """Modal sort picker. Construct via :func:`show_sort_dialog`, which sizes
    and pushes the layer; this class owns layout, selection, and events."""

    focusable = True

    _TITLE_ROWS = 3.0  # rows the title bar occupies when sizing (grid; vector is less)
    _HINT = per_language(lambda: (
        key("↑/↓", _tr.label("hint.sort_dialog.key")),
        key("←/→", _tr.label("hint.sort_dialog.order")),
        key("Enter", _tr.label("hint.sort_dialog.apply")),
        key("Esc", _tr.label("hint.sort_dialog.cancel")),
    ))

    def __init__(self, *, mode: str = "name", reverse: bool = False,
                 extra: list | None = None,
                 on_result: Callable[[Optional[tuple[str, bool]]], None] | None = None):
        self.title = _tr.title("sort_dialog.title")
        self.on_result = on_result
        self._panel: Any = None
        # An old spelling — 'name', 'ext', 'date', or 'type' from the pre-dialog
        # menu — seeds the row it now names (xefm.sort_keys.ALIASES).
        seed = sort_keys.canonical(mode)
        # Snapshotted at construction: the rows include whatever the config
        # registered, and a reload mid-dialog must not renumber them underneath
        # the selection (:mod:`xefm.sort_keys`).
        self._keys = sort_keys.rows()
        #: Modes of rows that cannot be chosen yet, and what each says instead.
        self._disabled: dict[str, str] = {}
        #: The explanation line of an attribute row, by mode.
        self._explain: dict[str, str] = {}
        for mode_, label, enabled, note in extra or ():
            self._keys.append((mode_, label, None))
            self._explain[mode_] = note
            if not enabled:
                self._disabled[mode_] = note
        self._index = next((i for i, (m, _l, _h) in enumerate(self._keys)
                            if m == seed), 0)
        self._reverse = bool(reverse)
        # Hit rects captured during draw, dialog-local: key rows as
        # (index, y0, y1) full-width bands, order segments as
        # (x0, x1, y0, y1, reverse).
        self._row_hits: list[tuple[int, float, float]] = []
        self._order_hits: list[tuple[float, float, float, float, bool]] = []
        self._size: tuple[float, float] = (0.0, 0.0)

    # --- geometry ------------------------------------------------------------

    #: The most a row may be, set by show() when the screen is too short for
    #: rows as tall as a finger wants (:func:`xefm.dialog_geometry.fit_pitch`).
    _pitch_cap: float = float("inf")

    def _row_pitch(self, vector: bool, where: Any = None) -> float:
        """A row's pitch: taller on vector, and as tall as a finger needs on a
        touch screen (``where``: the Panel or the draw context) as far as the
        screen has room."""
        if not vector:
            return _GRID_ROW_PITCH
        return max(_GUI_ROW_PITCH, min(tap_pitch(where, _GUI_ROW_PITCH), self._pitch_cap))

    @staticmethod
    def _rows_top(title_bottom: float) -> float:
        return title_bottom + 1.0  # a blank row under the title rule

    def _order_y(self, title_bottom: float, pitch: float) -> float:
        return self._rows_top(title_bottom) + len(self._keys) * pitch + 1.0

    def _explain_y(self, title_bottom: float, pitch: float) -> float:
        return self._order_y(title_bottom, pitch) + 1.0  # right under the segments

    def _content_bottom(self, title_bottom: float, pitch: float) -> float:
        """Where the content ends: just under the explanation line, the last thing
        the dialog says for itself. The hint band is chrome and hangs off the
        bottom of the box, not off the content."""
        return self._explain_y(title_bottom, pitch) + 1.0

    def _box_height(self, title_bottom: float, pitch: float) -> float:
        # Content, then the band's rule / keys / bottom border.
        return self._content_bottom(title_bottom, pitch) + HINT_ROWS

    def _content_width(self, measure) -> float:
        """Width of the widest content line (base units, excluding the 2-unit
        margins): the widest key row, the order-segment pair, the widest
        explanation of *every* row in both directions (so the box never resizes
        as the selection moves), and the key hint. ``measure`` must be the
        *rendering* text measurer (proportional on GUI)."""
        row_w = 1.0 + max(measure(label) for _m, label, _h in self._keys)
        order_w = (1.0 + sum(measure(o) for o in _orders())
                   + _OPT_GAP + 0.7)  # trailing pill pad
        explain_w = 1.0 + max(
            measure(self._explanation_of(mode, rev))
            for mode, _l, _h in self._keys for rev in (False, True))
        return max(row_w, order_w, explain_w, hints_width(SortDialog._HINT, measure))

    # --- lifecycle -----------------------------------------------------------

    def show(self, panel: Any, *, region=None, z: int = 70) -> None:
        self._panel = panel
        sw, sh = panel_size(panel)
        # Size to the content up front, measuring through the backend with the
        # proportional UI font — the same face it renders in (a bare column
        # count would over-size the box on a GUI backend). Grid backends ignore
        # the font and count columns. Mirrors CompareSelectDialog.show.
        prop = Style(font=Font())
        measure = lambda t: panel.backend.measure_text(t, prop)  # noqa: E731
        pitch = self._row_pitch(panel.backend.capabilities.supports("vector_shapes"), panel)
        self._pitch_cap = pitch = fit_pitch(
            pitch, _GUI_ROW_PITCH, len(self._keys),
            self._box_height(self._TITLE_ROWS, pitch) - (sh - 2.0))
        w = float(min(int(sw) - 4, self._content_width(measure) + 4.0))  # +2 margin/side
        h = float(min(sh - 2.0, self._box_height(self._TITLE_ROWS, pitch)))
        hints: dict[str, Any] = {"shadow": True, "w": w, "h": h}
        if region is not None:
            w, x = pane_anchored_box(w, sw, region)
            hints["w"] = w
            hints["x"] = x
        panel.push_layer(self, z=z, hints=hints)
        animate_open(panel, self)

    def _finish(self, result: Optional[tuple[str, bool]]) -> None:
        panel = self._panel
        if panel is not None and panel.has_layer(self):
            panel.remove_layer(self)
        if self.on_result is not None:
            self.on_result(result)

    def _accept(self) -> None:
        if self._keys[self._index][0] in self._disabled:
            return
        self._finish((self._keys[self._index][0], self._reverse))

    def _step(self, delta: int) -> None:
        """Move the selection, past the rows that cannot be chosen yet."""
        n = len(self._keys)
        i = self._index
        for _ in range(n):
            i = (i + delta) % n
            if self._keys[i][0] not in self._disabled:
                self._index = i
                return

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        self._size = ctx.size_units
        theme = ctx.theme or DEFAULT_THEME
        surface_bg = theme.popup_bg
        box_w, box_h = ctx.size_units
        ctx.draw_box(0, 0, box_w, box_h,
                     Style(bg=surface_bg, fg=theme.popup_border), hints={"fill": True})
        title_bottom = draw_title_bar(ctx, self.title, surface_bg=surface_bg,
                                      border=theme.popup_border, y=1.0)

        # Center each text line (and the selection band) in its row: key rows
        # are one pitch tall (1.0 on a grid; taller on vector, where a 1.0
        # pitch would pack the proportional lines edge to edge), the rest stay
        # one base unit.
        line_h = ctx.line_height()
        pitch = self._row_pitch(ctx.vector_shapes, ctx)
        row_vy = max(0.0, (pitch - line_h) / 2.0)
        vy = max(0.0, (1.0 - line_h) / 2.0)
        pad = 0.6 if ctx.vector_shapes else 0.0

        # Key rows: the selected one wears a full-width selection band (a filled
        # block on a grid, the same fill rounded on vector). Color only — no
        # bold, so a proportional font never reflows the row when the selection
        # moves. The hotkeys (F/E/S/T) are deliberately not displayed — each
        # row's initial is its key.
        self._row_hits = []
        y = self._rows_top(title_bottom)
        for i, (_mode, label, _hotkey) in enumerate(self._keys):
            selected = i == self._index
            if selected:
                ctx.round_rect(2.0, y + row_vy - 0.1, box_w - 4.0, line_h + 0.2,
                               Style(bg=theme.selection_active_bg),
                               radius=None, hints={"fill": True})
            row_bg = theme.selection_active_bg if selected else surface_bg
            enabled = _mode not in self._disabled
            ctx.draw_text(3.0, y + row_vy, label,
                          Style(fg=theme.text if enabled else theme.muted_text, bg=row_bg))
            self._row_hits.append((i, y, y + pitch))
            y += pitch

        # Order: a segmented picker — the chosen segment gets the same filled
        # highlight the compare dialog's relation segments use.
        order_y = self._order_y(title_bottom, pitch)
        x = 3.0
        self._order_hits = []
        for rev, opt in zip((False, True), _orders()):
            w = ctx.measure_text(opt)
            if rev == self._reverse:
                ctx.round_rect(x - pad, order_y + vy - 0.1, w + 2 * pad, line_h + 0.2,
                               Style(bg=theme.selection_active_bg),
                               radius=None, hints={"fill": True})
                seg = Style(fg=theme.text, bg=theme.selection_active_bg)
            else:
                seg = Style(fg=theme.muted_text, bg=surface_bg)
            ctx.draw_text(x, order_y + vy, opt, seg)
            self._order_hits.append((x - pad, x + w + pad, order_y, order_y + 1.0, rev))
            x += w + _OPT_GAP

        # The explanation of the resulting order, right under the segments —
        # what "Descending" means in the selected key's own terms.
        ctx.draw_text(3.0, self._explain_y(title_bottom, pitch) + vy,
                      self.explanation(), Style(fg=theme.muted_text, bg=surface_bg))

        # Key hint as the bottom band, mirroring the title bar.
        self._hint_hits = draw_hint_row(ctx, self._HINT, surface_bg=surface_bg,
                                        border=theme.popup_border, owner=self)

    def explanation(self) -> str:
        """The explanation line for the selected key and order."""
        return self._explanation_of(self._keys[self._index][0], self._reverse)

    def _explanation_of(self, mode: str, reverse: bool) -> str:
        if mode in self._explain:
            text = self._explain[mode]
            return f"({text}, reversed)" if reverse and mode not in self._disabled else f"({text})"
        return sort_keys.explanation(mode, reverse)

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
        if event.type is EventType.MOUSE_CLICK:
            self._on_click(event)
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
            self._step(-1)
        elif key == "down":
            self._step(+1)
        elif key == "left":
            self._reverse = False
        elif key == "right":
            self._reverse = True
        elif not (event.modifiers - {"shift"}):
            for i, (_mode, _label, hotkey) in enumerate(self._keys):
                if hotkey and key == hotkey.lower():
                    self._index = i
                    self._accept()  # a hotkey chooses and closes in one stroke
                    return
        self._render()

    def _on_click(self, event: Event) -> None:
        if event.x is None or event.y is None:
            return
        w, h = self._size
        if not (0 <= event.x < w and 0 <= event.y < h):
            self._finish(None)  # click outside the dialog dismisses it
            return
        for i, y0, y1 in self._row_hits:
            if 2.0 <= event.x < w - 2.0 and y0 <= event.y < y1:
                if self._keys[i][0] in self._disabled:
                    return
                self._index = i
                self._accept()  # a row click chooses and closes, like the menu
                return
        for x0, x1, y0, y1, rev in self._order_hits:
            if x0 <= event.x < x1 and y0 <= event.y < y1:
                self._reverse = rev
                self._render()
                return

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.render()


def show_sort_dialog(panel: Any, *, mode: str = "name", reverse: bool = False,
                     region=None, extra: list | None = None,
                     on_result: Callable[[Optional[tuple[str, bool]]], None] | None = None,
                     z: int = 70) -> SortDialog:
    """Push a modal :class:`SortDialog` over ``panel``, seeded with the pane's
    current ``(mode, reverse)``, and return it. The chosen ``(sort_mode,
    sort_reverse)`` pair is reported through ``on_result`` (``None`` on cancel).
    ``region`` anchors it over a pane like the other pickers. ``extra`` adds
    ``(mode, label, enabled, explanation)`` rows below the sort keys."""
    dialog = SortDialog(mode=mode, reverse=reverse, extra=extra, on_result=on_result)
    dialog.show(panel, region=region, z=z)
    return dialog
