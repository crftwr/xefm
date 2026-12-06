"""The dialog an AI agent's multiple-choice question is answered in (#959).

The agent (with Claude Code's ``AskUserQuestion``, or its own way to) asks one
or more questions, each with a few options - pick one, or (``multiSelect``)
any number - and always takes an answer of the user's own as well. One dialog
per question, in the
:class:`~xefm.choice_dialog.ChoiceDialog` mold: the question over its
options, each option's description muted after its label, then an
**Other** row whose field takes a typed answer.

- Single choice: radio rows. **Enter** (or a click, or the option's
  number) answers with the row under the cursor.
- Multiple choice: checkbox rows. **Space** (a click, the number) checks or
  unchecks; **Enter** answers with what is checked - the row under the
  cursor when nothing is.
- On the **Other** row typing goes into its field; Enter answers with it
  (with the checked rows too, in a multiple-choice question).
- **Escape** declines: the result is None.

The result is the list of the chosen labels (the typed answer as typed).
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from puikit.backend import Style
from puikit.event import Event, EventType
from puikit.focus import FocusContainer
from puikit.font import Font
from puikit.theme import DEFAULT_THEME
from puikit.widgets.base import CONTROL_HEIGHT, Widget
from puikit.widgets.text_edit import TextEdit

from xefm.dialog_geometry import panel_size, HINT_ROWS, animate_open, draw_hint_row, draw_title_bar
from xefm.hint_bar import click_hint, hints_width, key
from xefm.i18n import core as _tr

_GRID_ROW_PITCH = 1.0
_GUI_ROW_PITCH = 1.3
_MAX_W = 96.0
def _other() -> str:
    return _tr.label("question_dialog.other")
#: The column a row's mark takes before its label: PuiKit's marks
#: (``draw_radio_mark`` / ``draw_check_mark``) are a circle or a box on a
#: vector backend and ``( )`` / ``[ ]`` on a grid, in the same slot.
_MARK_W = 4.0


def _wrap(text: str, width: float, measure) -> list[str]:
    """``text`` wrapped to ``width``: at a space where one fits, else at the
    character that would cross (Japanese has no spaces)."""
    out: list[str] = []
    for para in text.split("\n"):
        line = ""
        for ch in para:
            if measure(line + ch) > width and line:
                cut = line.rfind(" ")
                if cut > 0 and ch != " ":
                    out.append(line[:cut])
                    line = line[cut + 1:] + ch
                else:
                    out.append(line.rstrip())
                    line = "" if ch == " " else ch
            else:
                line += ch
        out.append(line)
    return out


class QuestionDialog(FocusContainer, Widget):
    focusable = True
    focus_stop_when_empty = True

    def __init__(self, question: str, options: list[dict], *, multi: bool = False,
                 title: str | None = None,
                 on_result: Callable[[Optional[list[str]]], None] | None = None):
        self.question = question
        self.options = [o for o in options if isinstance(o.get("label"), str)]
        self.multi = multi
        self.title = title or _tr.title("question_dialog.title")
        self.on_result = on_result
        self.checked: set[int] = set()
        #: The row under the cursor; ``len(options)`` is the Other row.
        self.index = 0
        self.other = TextEdit(width=40, placeholder="type your own answer")
        self._focused: Any = None
        self._panel: Any = None
        self._size = (0.0, 0.0)
        self._row_hits: list[tuple[int, float, float]] = []
        self._closed = False

    # --- rows --------------------------------------------------------------------

    @property
    def _on_other(self) -> bool:
        return self.index == len(self.options)

    def _label(self, i: int) -> tuple[str, str]:
        """Row ``i``'s label (numbered) and description; the mark is drawn
        before it (:meth:`_draw_mark`)."""
        opt = self.options[i]
        num = f"{i + 1}. " if i < 9 else ""
        return f"{num}{opt['label']}", str(opt.get("description") or "")

    def _draw_mark(self, ctx, theme, y: float, row_h: float, on: bool, row: bool,
                   row_bg) -> None:
        """A row's mark at the row band from ``y``: a checkbox (checked when
        ``on``) in a multiple-choice question, else a radio (selected on the
        row under the cursor, ``row``)."""
        if self.multi:
            ctx.draw_check_mark(3.0, y, checked=on, focused=row, theme=theme,
                                row_bg=row_bg, row_h=row_h)
        else:
            ctx.draw_radio_mark(3.0, y, selected=row, focused=row, theme=theme,
                                row_bg=row_bg, row_h=row_h)

    def focus_children(self) -> list[Any]:
        return [self.other] if self._on_other else []

    def _hint(self) -> list:
        if self.multi:
            return [key("↑/↓", _tr.label("hint.agent_question_dialog.move")), key("Space", _tr.label("hint.agent_question_dialog.check")), key("Enter", _tr.label("hint.agent_question_dialog.answer")),
                    key("Esc", _tr.label("hint.agent_question_dialog.decline"))]
        return [key("↑/↓", _tr.label("hint.agent_question_dialog.or_number_to_choose")), key("Enter", _tr.label("hint.agent_question_dialog.answer")),
                key("Esc", _tr.label("hint.agent_question_dialog.decline"))]

    # --- sizing ------------------------------------------------------------------

    def _layout(self, measure, w: float) -> list[str]:
        return _wrap(self.question, w - 4.0, measure)

    def show(self, panel: Any, *, z: int = 90) -> None:
        self._panel = panel
        sw, sh = panel_size(panel)
        prop = Style(font=Font())
        measure = lambda t: panel.backend.measure_text(t, prop)  # noqa: E731
        vector = panel.backend.capabilities.supports("vector_shapes")
        pitch = _GUI_ROW_PITCH if vector else _GRID_ROW_PITCH
        widest = max([measure(self.question) + 4.0, hints_width(self._hint(), measure) + 4.0]
                     + [_MARK_W + measure(self._label(i)[0] + "   " + self._label(i)[1]) + 6.0
                        for i in range(len(self.options))])
        w = float(min(sw - 4.0, _MAX_W, max(48.0, widest)))
        lines = self._layout(measure, w)
        other_h = CONTROL_HEIGHT if vector else 1.0
        # A blank row over the hint band on a grid; a vector backend's title
        # and hint bands are already shorter than the grid rows reserved here.
        gap = 0.0 if vector else 1.0
        h = 3.0 + len(lines) + 1.0 + len(self.options) * pitch + other_h + gap + HINT_ROWS
        panel.push_layer(self, z=z, hints={"shadow": True, "w": w, "h": min(sh - 2.0, h)})
        animate_open(panel, self)

    # --- drawing -----------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        self._size = ctx.size_units
        theme = ctx.theme or DEFAULT_THEME
        bg = theme.popup_bg
        w, h = ctx.size_units
        ctx.draw_box(0, 0, w, h, Style(bg=bg, fg=theme.popup_border), hints={"fill": True})
        y = draw_title_bar(ctx, self.title, surface_bg=bg, border=theme.popup_border, y=1.0)
        y += 0.5 if ctx.vector_shapes else 0.0
        for line in self._layout(ctx.measure_text, w):
            ctx.draw_text(2.0, y, line, Style(fg=theme.text, bg=bg))
            y += 1.0
        y += 1.0
        line_h = ctx.line_height()
        pitch = _GUI_ROW_PITCH if ctx.vector_shapes else _GRID_ROW_PITCH
        vy = max(0.0, (pitch - line_h) / 2.0)
        self._row_hits = []
        for i in range(len(self.options)):
            sel = i == self.index
            row_bg = theme.selection_active_bg if sel else bg
            if sel:
                ctx.round_rect(2.0, y + vy - 0.1, w - 4.0, line_h + 0.2,
                               Style(bg=row_bg), radius=None, hints={"fill": True})
            label, desc = self._label(i)
            self._draw_mark(ctx, theme, y, pitch, i in self.checked, sel, row_bg)
            ctx.draw_text(3.0 + _MARK_W, y + vy, label, Style(fg=theme.text, bg=row_bg))
            if desc:
                x = 3.0 + _MARK_W + ctx.measure_text(label + "   ")
                room = w - 3.0 - x
                while desc and ctx.measure_text(desc) > room:
                    desc = desc[:-2] + "…" if len(desc) > 2 else ""
                if desc:
                    ctx.draw_text(x, y + vy, desc, Style(fg=theme.muted_text, bg=row_bg))
            self._row_hits.append((i, y, y + pitch))
            y += pitch
        # The Other row: a label, then a field taking a typed answer.
        sel = self._on_other
        other_h = CONTROL_HEIGHT if ctx.vector_shapes else 1.0
        row_bg = theme.selection_active_bg if sel else bg
        if sel:
            ctx.round_rect(2.0, y - 0.1, w - 4.0, other_h + 0.2,
                           Style(bg=row_bg), radius=None, hints={"fill": True})
        self._draw_mark(ctx, theme, y, other_h, bool(self.other.text.strip()), sel, row_bg)
        ty = y + (other_h - line_h) / 2.0
        other = _other()
        ctx.draw_text(3.0 + _MARK_W, ty, other, Style(fg=theme.text, bg=row_bg))
        fx = 3.0 + _MARK_W + ctx.measure_text(other + " ")
        self.other.width = int(max(8.0, w - fx - 3.0))
        ctx.draw_child(self.other, fx, y, w - fx - 3.0, other_h, hints={"focused": sel})
        self._row_hits.append((len(self.options), y, y + other_h))
        self._hint_hits = draw_hint_row(ctx, self._hint(), surface_bg=bg, border=theme.popup_border, owner=self)

    # --- events ------------------------------------------------------------------

    #: The keys the hint band names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.KEY:
            self._key(event)
        elif event.type is EventType.IME_COMPOSITION and self._on_other:
            self.other.handle_event(event)
        elif event.type is EventType.MOUSE_CLICK:
            self._click(event)
        self._render()
        return True  # modal

    def _key(self, event: Event) -> None:
        key = event.key
        n = len(self.options) + 1
        if event.means("escape"):
            self._finish(None)
        elif event.means("enter"):
            self._answer()
        elif key == "up":
            self.index = (self.index - 1) % n
        elif key == "down" or (key == "tab" and not self._on_other):
            self.index = (self.index + 1) % n
        elif self._on_other:
            self.other.handle_event(event)
        elif key == "space" and self.multi:
            self.checked ^= {self.index}
        elif event.char and event.char.isdigit() and event.char != "0" \
                and int(event.char) <= len(self.options) and not event.modifiers - {"shift"}:
            i = int(event.char) - 1
            self.index = i
            if self.multi:
                self.checked ^= {i}
            else:
                self._answer()

    def _click(self, event: Event) -> None:
        if event.x is None or event.y is None:
            return
        w, h = self._size
        if not (0 <= event.x < w and 0 <= event.y < h):
            return  # a question is answered or declined, not clicked away
        for i, y0, y1 in self._row_hits:
            if y0 <= event.y < y1 and 2.0 <= event.x < w - 2.0:
                self.index = i
                if i == len(self.options):
                    return
                if self.multi:
                    self.checked ^= {i}
                else:
                    self._answer()
                return

    def _answer(self) -> None:
        typed = self.other.text.strip()
        if self.multi:
            picked = [self.options[i]["label"] for i in sorted(self.checked)]
            if typed:
                picked.append(typed)
            if not picked and not self._on_other:
                picked = [self.options[self.index]["label"]]
            if picked:
                self._finish(picked)
            return
        if self._on_other:
            if typed:
                self._finish([typed])
            return
        self._finish([self.options[self.index]["label"]])

    def _finish(self, result: Optional[list[str]]) -> None:
        if self._closed:
            return
        self._closed = True
        if self._panel is not None and self._panel.has_layer(self):
            self._panel.remove_layer(self)
        if self.on_result is not None:
            self.on_result(result)

    def _render(self) -> None:
        if self._panel is not None and not self._closed:
            self._panel.render()


def show_question_dialog(panel: Any, question: str, options: list[dict], *,
                         multi: bool = False, title: str | None = None,
                         on_result: Callable[[Optional[list[str]]], None] | None = None,
                         z: int = 90) -> QuestionDialog:
    """Push a :class:`QuestionDialog`; ``on_result`` gets the chosen labels,
    or None when the user declined."""
    dialog = QuestionDialog(question, options, multi=multi, title=title, on_result=on_result)
    dialog.show(panel, z=z)
    return dialog
