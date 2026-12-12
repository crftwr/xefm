"""ChoiceDialog — a compact, keyboard-first single-choice list picker.

A generic modal in the Sort dialog's mold: a titled box of rows — ``(value,
label)`` pairs supplied by the caller — where **Up/Down** move, **Enter**
applies, **Esc** cancels; a click applies its row, a click outside dismisses.
The selection seeds on the ``current`` value, so opening the dialog also
*shows* the current state. The chosen row's *value* is reported through
``on_result`` (``None`` on cancel — callers wanting "none" as a real choice
give it a row of its own, the way the encoding picker's Auto row does).

Type-ahead: quickly typing a keyword jumps the selection — printable keys
accumulate into a buffer matched case-insensitively against the labels, a
prefix match winning over a substring match. The buffer shows in the hint band
along the bottom while it is live, Backspace trims it, and a second of quiet
resets it, so a mistyped jump costs a beat, not an Esc.

With ``refresh``, the rows are live (#599): the dialog asks for them again on
every draw and repaints itself a few times a second, keeping the selection on
the same value, and closes once there are none left. The background tasks list
uses it for its progress.

With ``on_remove``, the ``remove_list_item`` key hands the selected row's
value to it, and the row leaves the list when it reports True (#822: the jobs
list deletes a finished scan this way). The key is named in the hint band.

A list taller than the box scrolls: the rows shown follow the selection, with
an arrow at the top or bottom edge where more rows lie beyond it.

A label is a string, or a list of runs for a row with colored marks (the tag
dots of #792): each run a string in the text ink, or ``(text, rgb)`` drawn in
that color — ``rgb`` None for the muted ink. Type-ahead and sizing read the
runs' text joined (:func:`label_text`).

Users: the text viewer's encoding picker, Add to Favorites' "this
directory or the cursor item" choice, and the background tasks list. The Sort dialog predates this widget and
keeps its own two-axis layout (key rows × an order segment) — this one is for
flat pick-one lists.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from puikit.backend import Style
from puikit.color import LC_LARGE
from puikit.event import Event, EventType
from puikit.font import Font
from puikit.theme import DEFAULT_THEME
from puikit.widgets.base import Widget

from xefm.actions import FILTER_LIST
from xefm.config import (format_key_for_display, get_keys_for_action,
                         is_action_for_event)
from xefm.dialog_geometry import (panel_size, fit_pitch, tap_pitch, HINT_ROWS, animate_open, draw_hint_row,
                                  draw_title_bar)
from xefm.hint_bar import click_hint, hints_width, key, per_language
from xefm.i18n import core as _tr

#: Quiet time after which the type-ahead buffer resets.
_TYPEAHEAD_TIMEOUT_S = 1.0

#: Vertical pitch of a row: whole cells on a character grid; a 1.0-unit pitch
#: packs the proportional lines edge to edge on a vector (GUI) backend, so the
#: rows get extra air there (matches SortDialog).
_GRID_ROW_PITCH = 1.0
_GUI_ROW_PITCH = 1.3

#: The action whose key removes a row, when the caller gives ``on_remove``:
#: the one the filter-list pickers use, so a rebind holds for both.
_REMOVE_ACTION = "remove_list_item"

#: How often a dialog with live rows repaints.
_REFRESH_S = 0.5


def label_text(label) -> str:
    """A row label's plain text: the string, or its runs' text joined."""
    if isinstance(label, str):
        return label
    return "".join(run if isinstance(run, str) else run[0] for run in label)


class ChoiceDialog(Widget):
    """Modal pick-one list. Construct via :func:`show_choice_dialog`, which
    sizes and pushes the layer; this class owns layout, selection, and events."""

    focusable = True

    _TITLE_ROWS = 3.0  # rows the title bar occupies when sizing (grid; vector is less)
    _HINT = per_language(lambda: (
        key("↑/↓", _tr.label("hint.choice_dialog.or_type_to_choose")),
        key("Enter", _tr.label("hint.choice_dialog.apply")),
        key("Esc", _tr.label("hint.choice_dialog.cancel")),
    ))

    def __init__(self, title: str, rows: list[tuple[Any, str]], *,
                 current: Any = None,
                 on_result: Callable[[Optional[Any]], None] | None = None,
                 refresh: Callable[[], list[tuple[Any, str]]] | None = None,
                 on_remove: Callable[[Any], bool] | None = None,
                 remove_label: str | None = None,
                 remove_icon: str = "delete",
                 close_only: bool = False):
        self.title = title
        #: Esc only closes the list - nothing was pending to cancel - so the
        #: hint says "close": a "cancel" in the tasks list read as cancelling
        #: the task (#1155).
        self.close_only = close_only
        self.on_result = on_result
        #: Called with a row's value on the remove key; True drops the row.
        self.on_remove = on_remove
        self.remove_label = remove_label or _tr.label("hint.choice_dialog.default_remove_label")
        #: The remove key's button icon on a touch device (a modified key has
        #: none of its own).
        self.remove_icon = remove_icon
        self._rows = list(rows)
        #: Returns the rows as they are now, for a live list; None for a
        #: fixed one.
        self._refresh = refresh
        self._closed = False
        self._last_refresh = 0.0
        self._index = next((i for i, (v, _l) in enumerate(self._rows) if v == current), 0)
        self._panel: Any = None
        # Type-ahead state: the live buffer and the last keystroke's time.
        # The clock is an attribute so tests can inject a fake one.
        self._typed = ""
        self._typed_at = 0.0
        self._clock = time.monotonic
        # Row hit bands captured during draw, dialog-local (index, y0, y1).
        self._row_hits: list[tuple[int, float, float]] = []
        #: The first row shown, when the list is taller than the box.
        self._top = 0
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

    def _content_bottom(self, title_bottom: float, pitch: float) -> float:
        """Where the rows end. The hint band is chrome and hangs off the bottom of
        the box, not off the content."""
        return self._rows_top(title_bottom) + len(self._rows) * pitch

    def _box_height(self, title_bottom: float, pitch: float) -> float:
        # Rows, a blank row of air, then the band's rule / keys / bottom border.
        return self._content_bottom(title_bottom, pitch) + 1.0 + HINT_ROWS

    def _content_width(self, measure) -> float:
        """Width of the widest content line (base units, excluding the 2-unit
        margins): the widest row label or the key hint. ``measure`` must be the
        *rendering* text measurer (proportional on GUI)."""
        row_w = 1.0 + max(measure(label_text(label)) for _v, label in self._rows)
        return max(row_w, hints_width(self._hint(), measure))

    def _hint(self) -> tuple:
        """The key hint, naming the remove key — as the keymap has it — only
        where a row can be removed."""
        hint = self._HINT
        if self.close_only:
            hint = hint[:-1] + (key("Esc", _tr.label("hint.choice_dialog.close")),)
        if self.on_remove is None:
            return hint
        keys, _ = get_keys_for_action(_REMOVE_ACTION, FILTER_LIST)
        if not keys:
            return hint
        return hint[:-1] + (key(format_key_for_display(keys[0]), self.remove_label,
                                icon=self.remove_icon),
                            hint[-1])

    # --- lifecycle -----------------------------------------------------------

    def show(self, panel: Any, *, z: int = 90) -> None:
        self._panel = panel
        sw, sh = panel_size(panel)
        # Size to the content up front, measuring through the backend with the
        # proportional UI font — the same face it renders in (a bare column
        # count would over-size the box on a GUI backend). Mirrors SortDialog.
        prop = Style(font=Font())
        measure = lambda t: panel.backend.measure_text(t, prop)  # noqa: E731
        pitch = self._row_pitch(panel.backend.capabilities.supports("vector_shapes"), panel)
        self._pitch_cap = pitch = fit_pitch(
            pitch, _GUI_ROW_PITCH, len(self._rows),
            self._box_height(self._TITLE_ROWS, pitch) - (sh - 2.0))
        h_needed = self._box_height(self._TITLE_ROWS, pitch)
        # A list that will scroll gets room for its arrows beside the labels.
        arrows = 2.0 if h_needed > sh - 2.0 else 0.0
        w = float(min(int(sw) - 4, self._content_width(measure) + 4.0 + arrows))  # +2 margin/side
        h = float(min(sh - 2.0, h_needed))
        panel.push_layer(self, z=z, hints={"shadow": True, "w": w, "h": h})
        animate_open(panel, self)
        if self._refresh is not None:
            panel.request_animation_ticks(self._tick)

    def _tick(self) -> bool:
        """Repaint a live list every :data:`_REFRESH_S`, and close it once its
        rows are gone. Unregisters when the dialog has closed."""
        if self._closed:
            return False
        now = time.monotonic()
        if now - self._last_refresh < _REFRESH_S:
            return True
        self._last_refresh = now
        if not self._refresh():
            self._finish(None)
            return False
        self._render()
        return True

    def _take_rows(self) -> None:
        """Replace the rows with the live ones, the selection staying on the
        same value (or on the same place, when that row went)."""
        rows = self._refresh()
        if not rows:
            return
        value = self._rows[self._index][0] if self._rows else None
        self._rows = list(rows)
        self._index = next((i for i, (v, _l) in enumerate(self._rows) if v == value),
                           min(self._index, len(self._rows) - 1))

    def _finish(self, result: Optional[Any]) -> None:
        self._closed = True
        panel = self._panel
        if panel is not None and panel.has_layer(self):
            panel.remove_layer(self)
        if self.on_result is not None:
            self.on_result(result)

    def _remove_selected(self) -> None:
        """Offer the selected row to ``on_remove``; when it is gone, the
        selection stays in place, and the dialog closes on the last row."""
        if not self._rows or not self.on_remove(self._rows[self._index][0]):
            return
        if self._refresh is not None:
            rows = list(self._refresh())
        else:
            rows = self._rows[:self._index] + self._rows[self._index + 1:]
        if not rows:
            self._finish(None)
            return
        self._rows = rows
        self._index = min(self._index, len(rows) - 1)

    def _accept(self) -> None:
        self._finish(self._rows[self._index][0])

    # --- type-ahead -----------------------------------------------------------

    def _typeahead_buffer(self) -> str:
        """The live type-ahead buffer — empty once the quiet timeout has
        passed, so a stale prefix never silently prepends to the next jump."""
        if self._typed and self._clock() - self._typed_at > _TYPEAHEAD_TIMEOUT_S:
            self._typed = ""
        return self._typed

    def _typeahead(self, char: str) -> None:
        """Append ``char`` to the buffer and jump to the first label matching
        it — a prefix match anywhere in the list wins over a substring match.
        With no match at all the selection stays and the buffer keeps what was
        typed (it shows in the footer, so the miss is visible, and the timeout
        clears it)."""
        self._typed = self._typeahead_buffer() + char.lower()
        self._typed_at = self._clock()
        self._jump_to(self._typed)

    def _typeahead_backspace(self) -> None:
        buffer = self._typeahead_buffer()
        if not buffer:
            return
        self._typed = buffer[:-1]
        self._typed_at = self._clock()
        if self._typed:
            self._jump_to(self._typed)

    def _jump_to(self, text: str) -> None:
        labels = [label_text(label).lower() for _v, label in self._rows]
        hit = next((i for i, label in enumerate(labels) if label.startswith(text)),
                   None)
        if hit is None:
            hit = next((i for i, label in enumerate(labels) if text in label), None)
        if hit is not None:
            self._index = hit

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        self._size = ctx.size_units
        if self._refresh is not None:
            self._take_rows()
        theme = ctx.theme or DEFAULT_THEME
        surface_bg = theme.popup_bg
        box_w, box_h = ctx.size_units
        ctx.draw_box(0, 0, box_w, box_h,
                     Style(bg=surface_bg, fg=theme.popup_border), hints={"fill": True})
        title_bottom = draw_title_bar(ctx, self.title, surface_bg=surface_bg,
                                      border=theme.popup_border, y=1.0)

        # Center each text line (and the selection band) in its row, exactly as
        # the Sort dialog does. Color only — no bold, so a proportional font
        # never reflows the row when the selection moves.
        line_h = ctx.line_height()
        pitch = self._row_pitch(ctx.vector_shapes, ctx)
        row_vy = max(0.0, (pitch - line_h) / 2.0)

        self._row_hits = []
        y = self._rows_top(title_bottom)
        # As many rows as fit above the hint band; the shown window follows
        # the selection.
        fits = max(1, int((box_h - y - HINT_ROWS) / pitch + 1e-6))
        self._top = min(max(self._top, self._index - fits + 1), self._index,
                        max(0, len(self._rows) - fits))
        self._top = max(0, self._top)
        shown = range(self._top, min(len(self._rows), self._top + fits))
        rows_y = y
        for i in shown:
            _value, label = self._rows[i]
            selected = i == self._index
            if selected:
                ctx.round_rect(2.0, y + row_vy - 0.1, box_w - 4.0, line_h + 0.2,
                               Style(bg=theme.selection_active_bg),
                               radius=None, hints={"fill": True})
            row_bg = theme.selection_active_bg if selected else surface_bg
            self._draw_label(ctx, theme, 3.0, y + row_vy, label, row_bg)
            self._row_hits.append((i, y, y + pitch))
            y += pitch
        # Drawn over the rows, so a selection band does not hide them.
        for edge, more, arrow in ((0, self._top > 0, "↑"),
                                  (len(shown) - 1, shown.stop < len(self._rows), "↓")):
            if more:
                bg = theme.selection_active_bg if shown[edge] == self._index else surface_bg
                ctx.draw_text(box_w - 3.5, rows_y + edge * pitch + row_vy, arrow,
                              Style(fg=theme.muted_text, bg=bg))

        # The band shows the live type-ahead buffer while one is building
        # (feedback for the jump — including a miss), else the key hint: what the
        # dialog answers to, which for the moment you are typing *is* the buffer.
        buffer = self._typeahead_buffer()
        self._hint_hits = draw_hint_row(ctx, _tr.label("hint.choice_dialog.jump_to", buffer=buffer) + "▏" if buffer else self._hint(),
                                        surface_bg=surface_bg, border=theme.popup_border, owner=self)

    @staticmethod
    def _draw_label(ctx, theme, x: float, y: float, label, bg) -> None:
        if isinstance(label, str):
            ctx.draw_text(x, y, label, Style(fg=theme.text, bg=bg))
            return
        for run in label:
            if isinstance(run, str):
                text, fg = run, theme.text
            else:
                text, rgb = run
                fg = ctx.ink(rgb if rgb is not None else theme.muted_text,
                             on=bg, target=LC_LARGE)
            style = Style(fg=fg, bg=bg)
            ctx.draw_text(x, y, text, style)
            x += ctx.measure_text(text, style)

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
        if self.on_remove is not None and is_action_for_event(
                event, _REMOVE_ACTION, context=FILTER_LIST):
            # Ahead of type-ahead, so a printable rebind still removes.
            self._remove_selected()
            if self._closed:
                return
        elif key == "up":
            self._index = (self._index - 1) % len(self._rows)
        elif key == "down":
            self._index = (self._index + 1) % len(self._rows)
        elif key == "backspace":
            self._typeahead_backspace()
        elif event.char and len(event.char) == 1 and event.char.isprintable() \
                and not (event.modifiers - {"shift"}):
            self._typeahead(event.char)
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
                self._index = i
                self._accept()  # a row click chooses and closes
                return

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.render()


def show_choice_dialog(panel: Any, title: str, rows: list[tuple[Any, str]], *,
                       current: Any = None,
                       on_result: Callable[[Optional[Any]], None] | None = None,
                       z: int = 90,
                       refresh: Callable[[], list[tuple[Any, str]]] | None = None,
                       on_remove: Callable[[Any], bool] | None = None,
                       remove_label: str | None = None,
                       remove_icon: str = "delete",
                       close_only: bool = False
                       ) -> ChoiceDialog:
    """Push a modal :class:`ChoiceDialog` over ``panel`` and return it.
    ``rows`` are ``(value, label)`` pairs; ``current`` seeds the selection on
    the row with that value (first row otherwise). The chosen row's value is
    reported through ``on_result`` — ``None`` on cancel. ``refresh`` makes the
    rows live: it returns them as they are now. ``on_remove`` binds the
    remove key to it, labelled ``remove_label`` in the hint (``remove_icon``
    on a touch device's button). ``close_only``
    names Esc "close" rather than "cancel", for a list that only shows what
    is there (the tasks list), where "cancel" would read as acting on a row."""
    dialog = ChoiceDialog(title, rows, current=current, on_result=on_result,
                          refresh=refresh, on_remove=on_remove,
                          remove_label=remove_label, remove_icon=remove_icon,
                          close_only=close_only)
    dialog.show(panel, z=z)
    return dialog
