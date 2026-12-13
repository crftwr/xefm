"""Key hints: what a bar says it answers to, drawn and clicked one way.

The file manager's status bar, a session's screen, a viewer's status bar and
a dialog's hint band all name keys - ``C copy``, ``Enter choose``, ``q/Esc
close``. They are built here as :class:`Hint` parts and drawn by
:func:`draw_hints`, so they look the same everywhere and each can be clicked:

- **The look.** A part's key is drawn in the full text colour (bold where the
  backend draws sub-cell), its words muted, and parts stand :data:`GAP` apart
  - the key's emphasis is what shows where one part ends and the next begins
  (a `` · `` or a run of spaces between parts of one colour did not).
- **The click.** A part with one key is a target over its whole text; a part
  naming several - a pair (``q/Esc``, ``n/Shift-N``) or an arrow cluster
  (``↑↓``, ``Shift-↑↓←→``) - makes each key a target of its own. A target runs
  its :attr:`Key.run`: a callable is called; left ``None``, the click presses
  the key, handing the widget the key event it would have sent, so it does
  exactly what the key does under any keymap. A part with no keys
  (:func:`note`: ``12 rows``, ``type to edit``) is no target.
- **Under the pointer** a target shows it can be clicked (:func:`hover_part`).

:func:`click_hint` is what a widget calls first in ``handle_event`` with the
targets :func:`draw_hints` returned.

**On a touch device** (:func:`set_touch`) a status bar - the file manager's,
a session's screen's, a full-window viewer's - is an input of its own: taller,
its parts buttons with an icon and a name (:class:`HintStrip`), which a
sideways swipe scrolls whatever the window's width, and on one touch screen
the control panel's keyboard button at its right end (:func:`draw_touch_bar`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

from puikit import mix
from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.text import elide

#: The space between two parts, in base units: two cells on a grid.
GAP = 2.0
#: The plain-text form's gap (:func:`hints_text`) - two cells, as drawn.
GAP_TEXT = "  "

#: Display modifier -> key expression modifier (the inverse of
#: ``KeyBindings._MOD_DISPLAY``).
_MODS = {"cmd": "Command", "command": "Command", "ctrl": "Ctrl", "control": "Ctrl",
         "opt": "Option", "option": "Option", "alt": "Alt", "shift": "Shift"}

#: Display name -> key expression name, for the named keys (lower-cased; the
#: inverse of ``KeyBindings._KEY_DISPLAY``).
_NAMED = {"enter": "ENTER", "return": "ENTER", "esc": "ESCAPE", "escape": "ESCAPE",
          "tab": "TAB", "space": "SPACE", "backspace": "BACKSPACE", "del": "DELETE",
          "delete": "DELETE", "ins": "INSERT", "insert": "INSERT", "pgup": "PAGE_UP",
          "pgdn": "PAGE_DOWN", "home": "HOME", "end": "END",
          "↑": "UP", "↓": "DOWN", "←": "LEFT", "→": "RIGHT"}

_ARROWS = "↑↓←→"
_MOD_PREFIX = re.compile(r"^(cmd|command|ctrl|control|opt|option|alt|shift)[-+]",
                         re.IGNORECASE)
_FKEY = re.compile(r"^f([1-9]|1[0-9]|2[0-4])$", re.IGNORECASE)


# --- the parts ------------------------------------------------------------------


@dataclass(frozen=True)
class Key:
    """One key a part names, as shown (``text``). ``press`` is the key a
    click presses when it is not the text itself (an arrow of a cluster
    under a shared modifier: ``↓`` pressing ``Shift-↓``). ``run`` is what a
    click does instead of pressing it: a callable."""
    text: str
    press: str = ""
    run: Callable[[], Any] | None = None
    #: Its own button's icon on a touch device, where a part's keys are each
    #: a button (an arrow cluster, or :func:`split`); drawn in place of the
    #: key's name.
    icon: str = ""


@dataclass(frozen=True)
class Hint:
    """One part of a hint line: its keys, then its words."""
    keys: tuple[Key, ...] = ()
    label: str = ""
    #: Between the keys as shown: ``/`` for a pair, nothing for a cluster.
    joiner: str = "/"
    #: Its button's icon on a touch device (:mod:`xefm.touch_icons`), or "".
    icon: str = ""
    #: A colour for the words of a part that names no key (an error on the
    #: status line), or None for the line's own.
    color: tuple | None = None
    #: On a touch bar too narrow for all its buttons, which go behind the
    #: "more" button first: the lowest rank, the rightmost of it first. The
    #: rest keep their order.
    rank: int = 0
    #: Its name in the "more" list, where there is room for a whole one
    #: (a menu item's: "Go to Favorite..."); "" for :attr:`label`.
    long: str = ""
    #: Called when it is chosen from the "more" list, before it runs.
    on_more: Callable[[], Any] | None = None

    @property
    def key_text(self) -> str:
        return self.joiner.join(k.text for k in self.keys)

    @property
    def text(self) -> str:
        return " ".join(t for t in (self.key_text, self.label) if t)


def _nothing() -> None:
    """The run of a key this module cannot press: shown, never a target."""
    return None


def key(display: str, label: str = "", run: Callable[[], Any] | None = None,
        icon: str = "") -> Hint:
    """The part naming ``display`` - one key (``"Enter"``, ``"Shift-Tab"``),
    a pair (``"q/Esc"``) or an arrow cluster (``"↑↓"``, ``"Shift-↑↓←→"``) -
    and saying ``label``. ``run`` is what a click on the part does instead of
    pressing its key (a part of one key). ``icon`` is its button's on a touch
    device."""
    if not display:
        return note(label)
    if _is_key(display):
        return Hint((Key(display, run=run),), label, icon=icon)
    if "/" in display[1:-1]:
        pieces = display.split("/")
        # A piece that is no key this module can press (Vim's "Shift-Z
        # Shift-Z" beside Esc) is shown, and the pair answers to the others.
        if all(pieces) and any(_is_key(p) for p in pieces):
            return Hint(tuple(Key(p) if _is_key(p) else Key(p, run=_nothing)
                              for p in pieces), label, "/", icon)
    _mods, rest = _split_mods(display)
    if len(rest) > 1 and all(c in _ARROWS for c in rest):
        prefix = display[:len(display) - len(rest)]
        # Each arrow's button shows its arrow, a modifier or not: the words
        # say what the cluster does (``Shift-↑↓←→ pan``).
        keys = tuple(Key(prefix + c if i == 0 else c, press=prefix + c,
                         icon=_KEY_ICONS[_NAMED[c]])
                     for i, c in enumerate(rest))
        return Hint(keys, label, "", icon)
    # Not a key this module can read (a sequence such as "g g", a phrase):
    # shown as a key, run only where the caller said what it runs.
    return Hint((Key(display, run=run or _nothing),), label, icon=icon)


def pair(first: str, second: str, label: str = "", icons: tuple[str, str] = ("", "")) -> Hint:
    """The part naming two keys that do different things (``n/Shift-N
    next/prev``, ``+/- zoom``) - each display-formatted, either "" where its
    action is unbound - with each key's button icon on a touch device
    (``icons``). Shown as a pair (two plain arrows as a cluster, ``↑↓``); on
    a touch device a button for each key, where :func:`key`'s pair is one
    button pressing its first. One side alone is a part of one key; neither,
    a part of words only."""
    sides = [(k, i) for k, i in zip((first, second), icons) if k]
    if len(sides) < 2:
        return key(sides[0][0], label, icon=sides[0][1]) if sides else note(label)
    arrows = all(len(k) == 1 and k in _ARROWS for k, _i in sides)
    return Hint(tuple(Key(k, icon=i) if _is_key(k) else Key(k, run=_nothing, icon=i)
                      for k, i in sides), label, "" if arrows else "/")


def split(*keys: Key, label: str = "") -> Hint:
    """A part whose keys do different things (``↑/↓ prev/next``): named as a
    pair, and on a touch device a button for each key - its icon where it has
    one - then the words."""
    if not keys:
        return note(label)
    return Hint(tuple(keys), label, "")


def note(text: str, color: tuple | None = None) -> Hint:
    """A part that names no key - a count, a state, a word of guidance; in
    ``color`` where it says (an error), else in the line's own."""
    return Hint((), text, color=color)


class per_language:
    """A class attribute holding a hint line whose words are translated
    (#882): ``build`` runs on every read, from the class or an instance, so
    the line is in the language in force rather than the one at import::

        _HINT = per_language(lambda: (key("Enter", _tr.label("hint.x.apply")),))
    """

    def __init__(self, build: Callable[[], Any]):
        self.build = build

    def __get__(self, obj, owner=None):
        return self.build()


def hints_text(hints: Sequence[Hint] | str) -> str:
    """The line as plain text, parts :data:`GAP_TEXT` apart - for a sizing
    estimate, a log or a test."""
    if isinstance(hints, str):
        return hints
    return GAP_TEXT.join(h.text for h in hints if h.text)


def hints_width(hints: Sequence[Hint] | str, measure: Callable[[str], float]) -> float:
    """About how wide the line draws, by ``measure`` (plain text): the parts
    and the gaps between them."""
    if isinstance(hints, str):
        return measure(hints)
    parts = [h for h in hints if h.text]
    # A key draws bold where the backend draws sub-cell: a tenth wider, about.
    bold = sum(measure(h.key_text) for h in parts if h.keys) * 0.1
    return sum(measure(h.text) for h in parts) + GAP * max(0, len(parts) - 1) + bold


# --- reading a displayed key ------------------------------------------------------


def _split_mods(token: str) -> tuple[list[str], str]:
    """``"Shift-Ctrl-x"`` -> ``(["Shift", "Ctrl"], "x")``."""
    mods = []
    while len(token) > 1:
        m = _MOD_PREFIX.match(token)
        if m is None or len(token) == m.end():
            break
        mods.append(_MODS[m.group(1).lower()])
        token = token[m.end():]
    return mods, token


def _base_expr(base: str) -> str | None:
    """The key expression for a displayed key name, or None if it is none."""
    named = _NAMED.get(base.lower())
    if named is not None:
        return named
    if len(base) == 1:
        return base if base.isprintable() and not base.isspace() else None
    if _FKEY.match(base):
        return base.upper()
    return None


#: A button's icon on a touch device where its hint names none, by the key it
#: presses (a key expression's base, no modifier): the keys every dialog and
#: viewer names, so their buttons have pictures without each choosing one.
_KEY_ICONS = {
    "ENTER": "keyboard_return", "ESCAPE": "close", "TAB": "keyboard_tab",
    "SPACE": "space_bar", "DELETE": "delete", "BACKSPACE": "backspace",
    "UP": "arrow_upward", "DOWN": "arrow_downward",
    "LEFT": "arrow_back", "RIGHT": "arrow_forward",
}


def key_icon(display: str) -> str:
    """The icon of a button pressing ``display`` (``"Enter"``, ``"Esc"``,
    ``"↓"``), or "" for one with a modifier or another key."""
    mods, base = _split_mods(display)
    if mods:
        return ""
    return _KEY_ICONS.get(_base_expr(base) or "", "")


def _is_key(display: str) -> bool:
    return _base_expr(_split_mods(display)[1]) is not None


def key_event_for(display: str) -> Event | None:
    """The key event a displayed key (``"Enter"``, ``"Shift-Tab"``,
    ``"Ctrl+J"``, ``"Cmd--"``, ``"q"``) sends, or None if ``display`` names
    no key."""
    mods, base = _split_mods(display)
    expr = _base_expr(base)
    if expr is None:
        return None
    from xefm.terminal import key_event
    try:
        return key_event("-".join(mods + [expr]))
    except Exception:  # noqa: BLE001 - a name the keymap cannot parse is no key
        return None


# --- drawing ------------------------------------------------------------------------


@dataclass(frozen=True)
class HintHit:
    """One click target drawn on a hint row, in the widget's own units: what
    it runs (a callable), or the key event it presses."""
    x0: float
    x1: float
    y0: float
    y1: float
    target: Any


def key_style(ctx, muted: Style, base=None) -> Style:
    """A part's key: the full text colour, inked on the bar, bold where the
    backend draws sub-cell (on a grid the colour alone sets it apart, and a
    terminal's bold may change the colour as well)."""
    theme = ctx.theme
    fg = theme.text if theme is not None else muted.fg
    on = base or muted.bg
    if fg is not None and on is not None and hasattr(ctx, "ink"):
        fg = ctx.ink(fg, on=on)
    attr = TextAttribute.BOLD if getattr(ctx, "vector_shapes", False) else TextAttribute.NORMAL
    return Style(fg=fg, bg=muted.bg, attr=attr, font=muted.font)


def hover_part(ctx, x: float, part, style: Style | None = None, y: float = 0.0,
               base=None) -> bool:
    """Show that ``part`` - text already drawn at ``x`` on a bar's row in
    ``style``, or a list of ``(text, style)`` runs drawn one after another -
    is clickable, while the pointer is over it: a backing behind it (rounded
    where the backend draws sub-cell, its cells on a grid), its text in the
    full text colour, and the pointing hand (#1019 hand check). ``base`` is
    the colour the bar is drawn in, where the draw context does not carry it.
    Whether it is hovered."""
    runs = [(part, style or Style())] if isinstance(part, str) else list(part)
    widths = [ctx.measure_text(t, s) for t, s in runs]
    w = sum(widths)
    if w <= 0 or not ctx.pointer_in(x, y, w, 1.0):
        return False
    from xefm.file_pane import DEFAULT_BG
    from xefm.tab_strip import hover_backing
    theme = ctx.theme
    base = (getattr(ctx, "background", None) or base or runs[0][1].bg
            or theme.surface_bg("status") or DEFAULT_BG)
    backing = hover_backing(theme, base, getattr(ctx, "surface_opacity", 1.0))
    ink = ctx.ink(theme.text, on=backing) if hasattr(ctx, "ink") else theme.text
    if ctx.vector_shapes:
        bw = (ctx.base_size or (0, 0))[0]
        pad = 3.0 / bw if bw else 0.3
        ctx.round_rect(x - pad, y, w + 2 * pad, 1.0, Style(bg=backing), radius=4.0,
                       hints={"fill": True})
    at = x
    for (text, s), tw in zip(runs, widths):
        bg = None if ctx.vector_shapes else backing
        ctx.draw_text(at, y, text, Style(fg=ink, bg=bg, attr=s.attr, font=s.font))
        at += tw
    ctx.set_cursor("pointer")
    return True


def draw_hints(ctx, x: float, y: float, hints: Sequence[Hint] | str, *,
               avail: float, muted: Style, base=None) -> list[HintHit]:
    """Draw the line ``hints`` at ``(x, y)`` within ``avail`` units: each
    part's keys emphasised (:func:`key_style`), its words in ``muted``, parts
    :data:`GAP` apart. A part that does not fit is cut short with an ellipsis
    and the line ends there. A plain string is drawn whole in ``muted`` (a
    state such as a type-ahead buffer). ``base`` is the bar's colour, where
    ``muted`` carries none. The click targets drawn come back, for
    :func:`click_hint`."""
    if isinstance(hints, str):
        ctx.draw_text(x, y, elide(hints, max(0.0, avail), where="end",
                                  measure=lambda t: ctx.measure_text(t, muted)), muted)
        return []
    kstyle = key_style(ctx, muted, base)
    end = x + max(0.0, avail)
    hits: list[HintHit] = []
    first = True
    for hint in hints:
        if not hint.text:
            continue
        if not first:
            x += GAP
        first = False
        if x >= end:
            break
        runs = _runs(hint, kstyle, muted)
        widths = [ctx.measure_text(t, s) for t, s in runs]
        if x + sum(widths) > end:
            _draw_cut(ctx, x, y, runs, widths, end)
            break
        at = x
        for (text, style), w in zip(runs, widths):
            ctx.draw_text(at, y, text, style)
            at += w
        hits.extend(_targets(ctx, hint, runs, widths, x, y, base or muted.bg))
        x = at
    return hits


def _runs(hint: Hint, kstyle: Style, muted: Style) -> list[tuple[str, Style]]:
    """The part as ``(text, style)`` runs: each key, the joiners, the words."""
    runs: list[tuple[str, Style]] = []
    for i, k in enumerate(hint.keys):
        if i and hint.joiner:
            runs.append((hint.joiner, muted))
        runs.append((k.text, kstyle))
    if hint.label:
        words = muted if hint.color is None or hint.keys else Style(
            fg=hint.color, bg=muted.bg, font=muted.font)
        runs.append(((" " if hint.keys else "") + hint.label, words))
    return runs


def _draw_cut(ctx, x, y, runs, widths, end) -> None:
    """The last part, cut at ``end`` with an ellipsis."""
    for (text, style), w in zip(runs, widths):
        if x + w + ctx.measure_text("…", style) <= end:
            ctx.draw_text(x, y, text, style)
            x += w
            continue
        room = max(0.0, end - x)
        cut = elide(text, room, where="end",
                    measure=lambda t, s=style: ctx.measure_text(t, s))
        if not cut.strip(" …"):
            # Nothing of it fits but the mark that it goes on.
            cut = "…" if ctx.measure_text("…", style) <= room else ""
        if cut:
            ctx.draw_text(x, y, cut, style)
        return


def _targets(ctx, hint: Hint, runs, widths, x, y, base) -> list[HintHit]:
    """The part's click targets, each lit under the pointer."""
    if not hint.keys:
        return []
    if len(hint.keys) == 1:
        target = _target(hint.keys[0])
        if target is None:
            return []
        hover_part(ctx, x, runs, y=y, base=base)
        return [HintHit(x, x + sum(widths), y, y + 1.0, target)]
    # Several keys: each its own target. The runs alternate key, joiner, key
    # (a cluster has no joiners), then the words.
    hits = []
    at, index = x, 0
    step = 2 if hint.joiner else 1
    for i, ((text, style), w) in enumerate(zip(runs, widths)):
        if i % step == 0 and index < len(hint.keys):
            target = _target(hint.keys[index])
            index += 1
            if target is not None:
                hits.append(HintHit(at, at + w, y, y + 1.0, target))
                hover_part(ctx, at, [(text, style)], y=y, base=base)
        at += w
    return hits


def _arrow_pair(hint: Hint) -> bool:
    """Whether ``hint`` is a pair of arrows (``↑/↓ select``): keys that do
    opposite things, not two names of one key (``q/Esc``) - so a touch strip
    gives each its own button, as it does a cluster's, instead of one button
    that only presses the first."""
    return all(len(base) == 1 and base in _ARROWS
               for base in (_split_mods(k.press or k.text)[1] for k in hint.keys))


def _target(k: Key):
    """What a click on ``k`` runs: its callable, or the key event it presses
    (None: not a target)."""
    if k.run is not None:
        return None if k.run is _nothing else k.run
    return key_event_for(k.press or k.text)


# --- clicking ---------------------------------------------------------------------


def hint_target(hits: Iterable[HintHit], event) -> Any:
    """What a pointer ``event`` on a hint row means: the target (a callable
    or a key event) for a left click on one, True for any other button event
    on one (it is the hint's, not the content's under it), None otherwise."""
    if not hits or event.x is None or event.y is None:
        return None
    if event.type not in (EventType.MOUSE_DOWN, EventType.MOUSE_UP,
                          EventType.MOUSE_CLICK, EventType.MOUSE_DRAG):
        return None
    for hit in hits:
        if hit.x0 <= event.x < hit.x1 and hit.y0 <= event.y < hit.y1:
            if event.type is EventType.MOUSE_CLICK and event.button in (None, "left"):
                return hit.target
            return True
    return None


def run_target(target, press: Callable[[Event], Any]) -> None:
    """Run what a click on a target means: call it, or ``press`` its key, or
    list a touch bar's buttons that had no room (:class:`MoreTarget`)."""
    if isinstance(target, MoreTarget):
        _show_more(target, press)
    elif isinstance(target, Event):
        press(target)
    elif callable(target):
        target()


def _show_more(more: "MoreTarget", press: Callable[[Event], Any]) -> None:
    """The buttons behind a touch bar's **more** cell, as a menu over it:
    choosing one does what its button would."""
    from puikit.menu import Menu, MenuItem
    panel = more.panel
    if panel is None or not more.entries:
        return

    def run(target, chosen) -> None:
        if chosen is not None:
            chosen()
        run_target(target, press)
        if hasattr(panel, "render"):
            panel.render()

    menu = Menu(*[MenuItem(name, on_select=lambda t=target, c=chosen: run(t, c))
                  for name, _icon, target, chosen in more.entries])
    # Above the bar, its right edge at the cell's: as tall as it is, so it
    # neither covers the bar nor is pushed onto it.
    x, y = more.x, more.y
    try:
        from puikit.widgets.menu import popup_geometry
        caps = panel.backend.capabilities
        w, h, _row = popup_geometry(menu, panel.backend.measure_text,
                                    caps.supports("vector_shapes"),
                                    tap=getattr(panel, "tap_height", 0.0))
        x, y = max(0.0, x - w), max(0.0, y - h)
    except (AttributeError, TypeError):
        pass
    panel.popup_menu(menu, x, y)


def click_hint(widget, hits, event) -> bool:
    """Handle ``event`` if it is on one of ``hits``: a left click runs the
    target - a key is handed to ``widget.handle_event`` as though it were
    pressed. Whether the event was the hint's. A touch bar the widget drew
    (:func:`draw_touch_bar`) answers first: its swipe, its buttons, the
    keyboard button."""
    target = touch_bar_event(widget, event)
    if target is None:
        target = hint_target(hits, event)
    if target is None:
        return False
    if target is not True:
        run_target(target, widget.handle_event)
        panel = getattr(widget, "_panel", None)
        if panel is not None and hasattr(panel, "render"):
            panel.render()
    return True


# --- a touch device: the bar as buttons ---------------------------------------------


@dataclass
class Touch:
    """How hint bars are drawn on a touch device (:func:`set_touch`)."""
    #: A status bar's height, in base units on a pixel layout.
    height: float
    #: The control panel's keyboard button, on one touch screen (else None):
    #: drawn at a status bar's right end.
    keyboard: Any = None
    #: Whether a button names its key too - a physical keyboard attached.
    show_keys: Callable[[], bool] = lambda: False
    #: The status bar is on the control panel's screen (two screens): a
    #: full-window viewer draws no bar of its own, and hands its hints to
    #: that one (:func:`status_elsewhere`).
    elsewhere: bool = False


_touch: Touch | None = None


def set_touch(touch: Touch | None) -> None:
    """Draw the status bars as touch bars (``None``: as key hints). The app
    sets it when it finds a touch screen, and again when the control panel's
    keyboard button comes or goes."""
    global _touch
    _touch = touch


def touch() -> Touch | None:
    return _touch


def status_elsewhere() -> bool:
    """Whether the status bar is on another screen (the control panel's, on
    two screens): a viewer's bar is then not drawn where the viewer is, and
    its hints go there instead (``text_viewer.draw_status_bar``)."""
    return _touch is not None and _touch.elsewhere


def touch_bar_height(ctx) -> float | None:
    """A status bar's height on a touch device, or None where the bar is a
    line of key hints (no touch, or a character grid)."""
    if _touch is None or not getattr(ctx, "vector_shapes", False):
        return None
    return touch_bar_height_for(getattr(ctx, "tap_height", 0.0) or 0.0)


def touch_bar_height_for(tap: float) -> float | None:
    """A touch bar's height in a window whose parts a finger taps at least
    ``tap`` tall (PuiKit's tap_height, 0.0 where it has none): the bar's own,
    or tall enough that its buttons - inset top and bottom - are ``tap``
    whatever the font size. None off a touch device."""
    if _touch is None:
        return None
    return max(_touch.height, tap + 2 * _BUTTON_INSET) if tap > 0 else _touch.height


#: Between two buttons, and their inset from the bar's top and bottom, in
#: base units.
_BUTTON_GAP = 0.6
_BUTTON_INSET = 0.25
#: A button's padding left and right of what it shows.
_BUTTON_PAD = 0.8
#: A swipe let go faster than this (base units a second) keeps going, slowing
#: down as Android's own lists do (most of its speed lost in a second).
_FLING_MIN = 8.0
_FLING_DECAY = 0.04
#: The fade at an end the row goes on past, in base units, and how many steps
#: it is drawn in.
_FADE_W = 3.0
_FADE_STEPS = 16
#: A long row's margin at each end, where its chevron goes, in base heights
#: (so it is as wide as an icon is).
_MARGIN_W = 1.4
#: A finger moved this far (base units) is a swipe, not a tap.
_SWIPE_SLOP = 0.6
#: A cell's words, against the bar's text size, under its icon.
_CELL_LABEL_SCALE = 0.66
#: A cell's room left and right of its icon or words, and between two cells.
_CELL_PAD = 0.25
_CELL_GAP = 0.1
#: A cell is at least this many icons wide (a finger's width), and no wider
#: than the most: longer words are cut.
_CELL_MIN_ICONS = 1.3
_CELL_MAX_ICONS = 3.0
#: The last cell's icon, holding the buttons the bar has no room for.
MORE_ICON = "more_horiz"


@dataclass
class _Item:
    """One piece of a strip: a button (``target`` set) or text (a note)."""
    kind: str             # "button" or "note"
    text: str
    icon: str             # an icon's name; a note's colour rides here
    target: Any
    width: float          # its words' width, in the line's style
    rank: int = 0
    #: What a menu entry for it says, when it goes behind "more".
    name: str = ""
    #: The buttons of one part split into a button per key (an arrow pair,
    #: prev/next) share a group number and its words; the note that carries
    #: those words beside them is ``of_group``. As cells, the words go once
    #: under the group's buttons instead.
    group: int = -1
    of_group: bool = False
    caption: str = ""
    on_more: Any = None


@dataclass(frozen=True)
class MoreTarget:
    """What a tap on a touch bar's **more** cell means: the buttons the bar
    had no room for, as ``(name, icon, target, on_more)``, to list in a menu on
    ``panel`` whose bottom-right is at ``(x, y)`` (window base units: the
    cell's right end and the bar's top). :func:`run_target` shows it."""
    entries: tuple
    panel: Any
    x: float
    y: float


class HintStrip:
    """A hint line as a row of buttons: each part with keys is a button - its
    icon and its words, its key too while a physical keyboard is attached -
    pressing what a click on the hint would. A pair (``q/Esc``) is one
    button, pressing its first key; an arrow cluster a button per arrow. A
    part without keys stays text.

    Where the icons can be drawn, each button is a cell, its icon over its
    words in a smaller size, all of one width so they stand evenly (#1155);
    a pair split into a button per key (↑ ↓, prev / next) has its words once,
    under both. The buttons a
    bar has no room for go behind a last cell, **more**
    (:data:`MORE_ICON`), which lists them in a menu - the
    lowest :attr:`Hint.rank` first. Where they cannot, the buttons are an
    icon and words side by side, and a row longer than the bar scrolls
    sideways by a swipe, keeping a margin at each end where a chevron says
    there is more that way, the buttons fading out toward it.

    The buttons are drawn bare, as a menu bar's titles are; the one under the
    finger shows pressed."""

    def __init__(self) -> None:
        self.offset = 0.0
        self._content_w = 0.0
        self._inner = (0.0, 0.0)   # the scrolling part's left and width
        self._rect = (0.0, 0.0, 0.0, 0.0)
        self._hits: list[HintHit] = []
        self._down: tuple[float, float] | None = None
        self._swiped = False
        #: The button under the finger (its index in ``_hits``), drawn pressed.
        self._pressed: int | None = None
        #: The panel that drew it last: ticks a fling and repaints it.
        self._panel: Any = None
        #: (time, x) of the swipe's last moves, for the speed it is let go at.
        self._samples: list[tuple[float, float]] = []
        self._fling_v = 0.0
        self.chevrons = (False, False)
        # The two clipped surfaces, kept: the arriving-text effect knows a
        # widget by its id, and a new one each frame took a new id whenever
        # the allocator moved (scrolling a dialog), so its labels replayed
        # the theme's decode as if they had just appeared.
        self._outer = _StripView(self._paint, None, None)
        self._buttons = _StripView(self._paint_buttons, None, None)

    @property
    def max_offset(self) -> float:
        return max(0.0, self._content_w - self._inner[1])

    def _scroll_to(self, offset: float) -> bool:
        """Scroll to ``offset`` (clamped); whether it moved. The owner's
        event handling repaints after a swipe's move; a fling repaints itself."""
        offset = max(0.0, min(offset, self.max_offset))
        if offset == self.offset:
            return False
        self.offset = offset
        return True

    def _fling(self) -> None:
        """Keep a swipe let go fast going, slowing to a stop."""
        import time
        panel = self._panel
        if panel is None or abs(self._fling_v) < _FLING_MIN:
            self._fling_v = 0.0
            return
        last = [time.monotonic()]

        def tick() -> bool:
            if self._fling_v == 0.0:
                return False
            now = time.monotonic()
            dt, last[0] = max(0.001, now - last[0]), now
            moved = self._scroll_to(self.offset + self._fling_v * dt)
            self._fling_v *= _FLING_DECAY ** dt
            if moved:
                panel.render()
            if not moved or abs(self._fling_v) < 1.0:
                self._fling_v = 0.0
                return False
            return True

        if not panel.request_animation_ticks(tick):
            self._fling_v = 0.0

    def _items(self, ctx, hints, show_keys: bool, style: Style) -> list[_Item]:
        """The pieces, in order."""
        items = []
        group = 0
        for hint in hints:
            if isinstance(hint, str) or not hint.text:
                continue
            if not hint.keys:
                # A note's colour, where it has one, rides in the icon's place.
                items.append(_Item("note", hint.label, hint.color or "", None,
                                   ctx.measure_text(hint.label, style), hint.rank))
                continue
            if len(hint.keys) > 1 and (not hint.joiner or _arrow_pair(hint)
                                       or any(k.icon for k in hint.keys)):
                group += 1
                for k in hint.keys:
                    if _target(k) is None:   # a key this module cannot press
                        continue
                    # Its icon alone where one is drawn; else its name.
                    icon = k.icon or key_icon(k.press or k.text)
                    text = "" if icon and ctx.images and not show_keys else k.text
                    items.append(_Item("button", text, icon, _target(k),
                                       ctx.measure_text(text, style) + 2 * _BUTTON_PAD,
                                       hint.rank,
                                       " ".join(t for t in (k.text, hint.label) if t),
                                       group=group, caption=hint.label))
                if hint.label:
                    items.append(_Item("note", hint.label, "", None,
                                       ctx.measure_text(hint.label, style), hint.rank,
                                       group=group, of_group=True))
                continue
            text = hint.label or hint.key_text
            if show_keys and hint.label and hint.key_text:
                text = f"{hint.key_text}  {hint.label}"
            # A pair of one key's names (``q/Esc``) presses the first it can.
            pressed = next((k for k in hint.keys if _target(k) is not None), None)
            target = _target(pressed) if pressed is not None else None
            if target is None:
                items.append(_Item("note", text, "", None, ctx.measure_text(text, style),
                                   hint.rank))
                continue
            icon = hint.icon or key_icon(pressed.text)
            items.append(_Item("button", text, icon, target,
                               ctx.measure_text(text, style) + 2 * _BUTTON_PAD,
                               hint.rank, hint.long or hint.label or hint.key_text,
                               on_more=hint.on_more))
        return items

    def draw(self, ctx, x: float, y: float, w: float, h: float, hints, *,
             base=None) -> None:
        """Draw the strip in ``(x, y, w, h)`` of ``ctx``, clipped to it."""
        self._rect = (x, y, w, h)
        hints = [note(hints)] if isinstance(hints, str) else list(hints)
        # The bar's colour goes along (``base``) rather than as a "bg" hint: a
        # hint fills the child again, which over a translucent bar shows.
        self._outer.args, self._outer.base = hints, base
        ctx.draw_child(self._outer, x, y, w, h)

    def _paint(self, ctx, hints, base) -> None:
        """The strip: the chevrons in its margins, the buttons in between."""
        from xefm.touch_icons import tinted_icon
        self._panel = getattr(ctx, "panel", None)
        theme = ctx.theme
        w, h = ctx.size_units
        show_keys = bool(_touch.show_keys()) if _touch is not None else False
        on = base or getattr(ctx, "background", None) or theme.surface_bg("status")
        opacity = getattr(ctx, "surface_opacity", 1.0)
        seen = tuple(on)[:3] if on is not None else None
        if seen is not None and opacity < 1.0:
            # What a translucent bar stands on: the theme's scene on the whole
            # (its ambient colour) where it has one - the control panel fills
            # its window with that too - else the page colour.
            page = theme.extras.get("ambient") or theme.surface_bg("content")
            if page is not None:
                seen = mix(page, seen, opacity)
        # Everything is inked as the menu bar's titles are, against the bar's
        # declared colour: the labels, the icons, the chevrons alike.
        ink = ctx.ink(theme.text, on=on) if on is not None else theme.text
        label_style = Style(fg=ink)
        note_style = Style(fg=ctx.ink(theme.muted_text, on=on) if on is not None
                           else theme.muted_text)
        items = self._items(ctx, hints, show_keys, label_style)
        base_w, base_h = ctx.base_pixel_size
        aspect = base_h / base_w if base_w else 1.0
        if (ctx.images and any(i.kind == "button" and i.icon for i in items)
                and tinted_icon(MORE_ICON, tuple(ink)[:3]) is not None):
            self._paint_cells(ctx, items, ink, label_style, note_style, aspect, seen)
            return
        icon_h = min(1.3, max(1.0, h - 2 * _BUTTON_INSET) - 0.4)
        icon_w = icon_h * aspect
        widths = [item.width + (icon_w + (0.4 if item.text else 0.0)
                                if item.kind == "button" and item.icon else 0.0)
                  for item in items]
        self._content_w = sum(widths) + _BUTTON_GAP * max(0, len(items) - 1)
        margin = _MARGIN_W * aspect if self._content_w > w else 0.0
        margin = min(margin, w / 4)
        self._inner = (margin, max(0.0, w - 2 * margin))
        self.offset = max(0.0, min(self.offset, self.max_offset))
        #: Which ends show a chevron, as drawn last.
        self.chevrons = (bool(margin) and self.offset > 0.01,
                         bool(margin) and self.offset < self.max_offset - 0.01)
        if margin:
            for side, more in zip(("left", "right"), self.chevrons):
                if not more:
                    continue
                mx = 0.0 if side == "left" else w - margin
                icon = tinted_icon(f"chevron_{side}", tuple(ink)[:3]) if ctx.images else None
                if icon is not None:
                    cw = min(margin, icon_w)
                    ctx.draw_image(mx + (margin - cw) / 2, (h - icon_h) / 2.0, icon,
                                   hints={"w": cw, "h": icon_h, "fit": "contain", "alt": ""})
                else:
                    glyph = "‹" if side == "left" else "›"
                    ctx.draw_text(mx + (margin - ctx.measure_text(glyph, label_style)) / 2,
                                  (h - 1.0) / 2.0, glyph, label_style, ink=False)
        self._buttons.args = (items, widths, label_style, note_style, icon_w, icon_h, seen)
        self._hits = []
        ctx.draw_child(self._buttons, margin, 0.0, self._inner[1], h)

    def _paint_cells(self, ctx, items: list[_Item], ink, label_style: Style,
                     note_style: Style, aspect: float, seen) -> None:
        """The buttons as cells of one width, each its icon over its words in
        a smaller size (a pair's words once under both); those the bar has no
        room for behind a last **more** cell."""
        from puikit.font import Font
        from xefm.touch_icons import tinted_icon
        w, h = ctx.size_units
        bh = max(1.0, h - 2 * _BUTTON_INSET)
        small = Style(fg=ink, font=Font(size=ctx.font_size(Style()) * _CELL_LABEL_SCALE))
        small_h = ctx.line_height(small)
        icon_h = max(0.6, min(1.3, bh - small_h - 0.1))
        icon_w = icon_h * aspect
        # A pair's words go once under its buttons: the note beside them goes.
        items = [i for i in items if not i.of_group]
        groups: dict[int, int] = {}
        for i in items:
            if i.group >= 0:
                groups[i.group] = groups.get(i.group, 0) + 1
        # One width for every cell, so they stand evenly: the widest words
        # (a pair's shared between its cells), within bounds.
        least, most = icon_w * _CELL_MIN_ICONS, icon_w * _CELL_MAX_ICONS
        need = [icon_w]
        for i in items:
            if i.kind != "button" or not i.icon:
                continue
            if i.group >= 0:
                n = groups[i.group]
                need.append((ctx.measure_text(i.caption, small) - _CELL_GAP * (n - 1)) / n
                            if i.caption else 0.0)
            elif i.text:
                need.append(ctx.measure_text(i.text, small))
        cell_w = max(least, min(most, max(need) + 2 * _CELL_PAD))

        def width(item: _Item) -> float:
            if item.kind == "note":
                return item.width
            if item.icon:
                return cell_w
            # A button with no icon: its words, at the line's size.
            return max(cell_w, item.width)

        shown, hidden = list(items), []
        total = lambda row: sum(width(i) for i in row) + _CELL_GAP * max(0, len(row) - 1)  # noqa: E731
        if total(shown) > w:
            # Room for the "more" cell, then take out the lowest rank first,
            # its rightmost first, until the rest fit.
            room = w - cell_w - _CELL_GAP
            order = sorted(range(len(items)), key=lambda n: (items[n].rank, -n))
            out: set[int] = set()
            for n in order:
                if total([i for k, i in enumerate(items) if k not in out]) <= room:
                    break
                out.add(n)
                if items[n].group >= 0:
                    # A pair goes behind "more" whole.
                    out.update(k for k, i in enumerate(items) if i.group == items[n].group)
            shown = [i for k, i in enumerate(items) if k not in out]
            hidden = [i for k, i in enumerate(items) if k in out and i.kind == "button"]
        self.offset = 0.0
        self._inner = (0.0, w)
        self._content_w = min(w, total(shown) + (cell_w + _CELL_GAP if hidden else 0.0))
        self.chevrons = (False, False)
        cells = [(i, width(i)) for i in shown]
        if hidden:
            rect = getattr(ctx, "screen_rect", None)
            ox, oy = (rect[0], rect[1]) if rect is not None else (0.0, 0.0)
            more_x = w - cell_w
            entries = tuple((i.name or i.text, i.icon, i.target, i.on_more) for i in hidden)
            cells.append((_Item("button", "", MORE_ICON,
                                MoreTarget(entries, getattr(ctx, "panel", None),
                                           ox + more_x + cell_w, oy), 0.0), cell_w))
        # What room is left goes evenly between the cells, so every bar
        # reaches the right end - one that fits all its buttons as much as
        # one with "more" there - and no gap stands out before the last.
        gap = _CELL_GAP
        if len(cells) > 1:
            used = sum(cw for _i, cw in cells) + _CELL_GAP * (len(cells) - 1)
            gap += max(0.0, w - used) / (len(cells) - 1)
        self._buttons.args = ("cells", cells, label_style, note_style, small, small_h,
                              icon_w, icon_h, seen, w, groups, gap)
        self._hits = []
        ctx.draw_child(self._buttons, 0.0, 0.0, w, h)

    def _paint_cell_row(self, ctx, args) -> None:
        from xefm.touch_icons import tinted_icon
        (_kind, cells, label_style, note_style, small, small_h, icon_w, icon_h, seen,
         full_w, groups, gap) = args
        theme = ctx.theme
        _w, h = ctx.size_units
        bh = max(1.0, h - 2 * _BUTTON_INSET)
        at = 0.0
        group_start: dict[int, float] = {}
        for n, (item, iw) in enumerate(cells):
            if n == len(cells) - 1 and item.icon == MORE_ICON and isinstance(item.target, MoreTarget):
                at = full_w - iw   # "more" holds the right end
            if item.kind == "note":
                style = note_style
                if item.icon:   # its own colour (an error), kept readable
                    style = Style(fg=ctx.ink(item.icon, on=seen) if seen is not None else item.icon)
                ctx.draw_text(at, (h - 1.0) / 2.0, item.text, style, ink=False)
                at += iw + gap
                continue
            if self._pressed == len(self._hits) and seen is not None:
                from xefm.tab_strip import hover_backing
                ctx.round_rect(at, _BUTTON_INSET, iw, bh, Style(bg=hover_backing(theme, seen)),
                               radius=10.0, hints={"fill": True})
            icon = (tinted_icon(item.icon, tuple(label_style.fg)[:3])
                    if item.icon and ctx.images else None)
            if icon is not None:
                grouped = item.group >= 0
                text = item.caption if grouped else item.text
                has_words = bool(text)
                block = icon_h + (small_h if has_words else 0.0)
                top = (h - block) / 2.0
                ctx.draw_image(at + (iw - icon_w) / 2.0, top, icon,
                               hints={"w": icon_w, "h": icon_h, "fit": "contain", "alt": ""})
                if grouped:
                    # The pair's words once, centred under all its cells -
                    # drawn with its last one.
                    group_start.setdefault(item.group, at)
                    last = n + 1 >= len(cells) or cells[n + 1][0].group != item.group
                    if has_words and last:
                        x0 = group_start[item.group]
                        span = at + iw - x0
                        words = elide(text, span - 2 * _CELL_PAD,
                                      measure=lambda t: ctx.measure_text(t, small))
                        tw = ctx.measure_text(words, small)
                        ctx.draw_text(x0 + (span - tw) / 2.0, top + icon_h, words, small,
                                      ink=False)
                elif has_words:
                    room = iw - 2 * _CELL_PAD
                    words = elide(text, room, measure=lambda t: ctx.measure_text(t, small))
                    tw = ctx.measure_text(words, small)
                    ctx.draw_text(at + (iw - tw) / 2.0, top + icon_h, words, small, ink=False)
            else:
                tw = ctx.measure_text(item.text, label_style)
                ctx.draw_text(at + (iw - tw) / 2.0, (h - 1.0) / 2.0, item.text, label_style,
                              ink=False)
            self._hits.append(HintHit(at, at + iw, 0.0, h, item.target))
            at += iw + gap

    def _paint_buttons(self, ctx, args, _base) -> None:
        from xefm.touch_icons import tinted_icon
        if args and args[0] == "cells":
            self._paint_cell_row(ctx, args)
            return
        items, widths, label_style, note_style, icon_w, icon_h, seen = args
        theme = ctx.theme
        w, h = ctx.size_units
        left = self._inner[0]
        bh = max(1.0, h - 2 * _BUTTON_INSET)
        at = -self.offset
        ty = (h - 1.0) / 2.0
        for item, iw in zip(items, widths):
            kind, text, icon_name, target = item.kind, item.text, item.icon, item.target
            if at + iw > 0 and at < w:
                if kind == "note":
                    style = note_style
                    if icon_name:   # its own colour (an error), kept readable
                        style = Style(fg=ctx.ink(icon_name, on=seen) if seen is not None
                                      else icon_name)
                    ctx.draw_text(at, ty, text, style, ink=False)
                else:
                    if self._pressed == len(self._hits) and seen is not None:
                        from xefm.tab_strip import hover_backing
                        ctx.round_rect(at, _BUTTON_INSET, iw, bh,
                                       Style(bg=hover_backing(theme, seen)), radius=10.0,
                                       hints={"fill": True})
                    tx = at + _BUTTON_PAD
                    icon = (tinted_icon(icon_name, tuple(label_style.fg)[:3])
                            if icon_name and ctx.images else None)
                    if icon is not None:
                        ctx.draw_image(tx, (h - icon_h) / 2.0, icon,
                                       hints={"w": icon_w, "h": icon_h, "fit": "contain", "alt": ""})
                        tx += icon_w + 0.4
                    if text:
                        ctx.draw_text(tx, ty, text, label_style, ink=False)
                    self._hits.append(HintHit(left + at, left + at + iw, 0.0, h, target))
            at += iw + _BUTTON_GAP
        self._paint_fades(ctx, w, h, seen)

    def _paint_fades(self, ctx, w: float, h: float, seen) -> None:
        """The buttons fade out toward an end the row goes on past, to none
        at all at its edge."""
        if seen is None or not ctx.transparency or self._content_w <= w:
            return
        left, right = self.offset > 0.01, self.offset < self.max_offset - 0.01
        fade = min(_FADE_W, w / 4)
        step = fade / _FADE_STEPS
        for i in range(_FADE_STEPS):
            alpha = round(255 * (i + 1) / _FADE_STEPS)   # opaque at the edge
            if left:
                ctx.fill_rect(fade - (i + 1) * step, 0, step + 0.01, h, Style(bg=(*seen, alpha)))
            if right:
                ctx.fill_rect(w - fade + i * step - 0.01, 0, step + 0.01, h, Style(bg=(*seen, alpha)))

    def event(self, event) -> Any:
        """What a pointer ``event`` (in the coordinates the strip was drawn
        in) means: the target of a tap on a button, True for any other
        event the strip takes (a swipe, a press), None for one not on it."""
        import time
        x, y, w, h = self._rect
        kind = event.type
        if kind is EventType.MOUSE_DOWN and event.x is not None:
            if not (x <= event.x < x + w and y <= (event.y or 0.0) < y + h):
                return None
            self._down = (event.x, self.offset)
            self._swiped = False
            self._fling_v = 0.0   # a finger on it stops a fling
            self._samples = []
            lx = event.x - x
            self._pressed = next((i for i, hit in enumerate(self._hits)
                                  if hit.x0 <= lx < hit.x1), None)
            return True
        if self._down is None:
            return None
        if kind is EventType.MOUSE_DRAG and event.x is not None:
            dx = event.x - self._down[0]
            if not self._swiped and abs(dx) > _SWIPE_SLOP:
                # From here the row follows the finger, from where the swipe
                # set in (no jump by the slop).
                self._swiped = True
                self._pressed = None
                anchor = self._down[0] + (_SWIPE_SLOP if dx > 0 else -_SWIPE_SLOP)
                self._down = (anchor, self.offset)
                dx = event.x - anchor
            if self._swiped:
                now = time.monotonic()
                self._samples = [(t, sx) for t, sx in self._samples if now - t < 0.1]
                self._samples.append((now, event.x))
                self._scroll_to(self._down[1] - dx)
            return True
        if kind is EventType.MOUSE_UP:
            samples = [(t, sx) for t, sx in self._samples if time.monotonic() - t < 0.1]
            if self._swiped and len(samples) >= 2 and samples[-1][0] > samples[0][0]:
                speed = (samples[-1][1] - samples[0][1]) / (samples[-1][0] - samples[0][0])
                self._fling_v = -speed
                self._fling()
            if event.hints.get("cancel"):
                self._pressed = None
            return True
        if kind is EventType.MOUSE_CLICK:
            swiped = self._swiped
            self._down, self._swiped, self._pressed = None, False, None
            if swiped or event.x is None or event.hints.get("cancel"):
                return True
            lx = event.x - x
            for hit in self._hits:
                if hit.x0 <= lx < hit.x1:
                    return hit.target
            return True
        return None


class _StripView:
    """A clipped drawing surface (``draw_child`` clips to it) for one of the
    strip's paint passes."""
    focusable = False

    def __init__(self, paint, args, base) -> None:
        self.paint, self.args, self.base = paint, args, base

    def draw(self, ctx) -> None:
        self.paint(ctx, self.args, self.base)

    def handle_event(self, event) -> bool:
        return False


def keyboard_width(w: float) -> float:
    """The keyboard button's width at a touch bar's right end (0 without
    one), for a bar ``w`` wide."""
    if _touch is None or _touch.keyboard is None:
        return 0.0
    from xefm.control_panel import KEYBOARD_BUTTON_WIDTH
    return min(KEYBOARD_BUTTON_WIDTH, w)


def draw_touch_keyboard(ctx, owner, x: float, y: float, w: float, h: float,
                        base=None) -> None:
    """The control panel's keyboard button in ``(x, y, w, h)`` of ``ctx`` -
    on a bar of colour ``base`` - its taps answered through ``owner``'s
    :func:`touch_bar_event`."""
    button = _touch.keyboard if _touch is not None else None
    if button is None or w <= 0:
        return
    button.base = base   # what it inks against (not filled again: see HintStrip.draw)
    ctx.draw_child(button, x, y, w, h)
    owner.__dict__["_touch_keyboard"] = (button, (x, y, w, h))


def draw_touch_bar(ctx, owner, x: float, y: float, w: float, h: float, hints, *,
                   base=None, keyboard: bool = True) -> None:
    """A status bar on a touch device, in ``(x, y, w, h)`` of ``ctx``: the
    hints as ``owner``'s :class:`HintStrip`, and on one touch screen the
    control panel's keyboard button at the right end (``keyboard=False``:
    the caller places it, :func:`draw_touch_keyboard`). ``owner`` - the widget
    that draws the bar - keeps the strip's scroll, and hands its pointer
    events to :func:`touch_bar_event` (:func:`click_hint` does)."""
    strip = owner.__dict__.get("_hint_strip")
    if strip is None:
        strip = owner.__dict__["_hint_strip"] = HintStrip()
    if keyboard:
        owner.__dict__["_touch_keyboard"] = None
        bw = keyboard_width(w)
        if bw:
            draw_touch_keyboard(ctx, owner, x + w - bw, y, bw, h, base=base)
            w = max(0.0, w - bw - _BUTTON_GAP)
    strip.draw(ctx, x, y, w, h, hints, base=base)


def touch_bar_event(owner, event) -> Any:
    """What a pointer ``event`` on ``owner``'s touch bar means - the target of
    a tapped button, True for anything else the bar takes - or None (no
    touch bar drawn, or not on it). A tap on the keyboard button toggles the
    keyboard."""
    if not hasattr(owner, "__dict__"):
        return None
    strip = owner.__dict__.get("_hint_strip")
    if strip is None or _touch is None:
        return None
    pressed = owner.__dict__.get("_touch_keyboard")
    if pressed is not None and event.x is not None and event.y is not None:
        button, (bx, by, bw, bh) = pressed
        if bx <= event.x < bx + bw and by <= event.y < by + bh:
            from dataclasses import replace
            button.handle_event(replace(event, x=event.x - bx, y=event.y - by))
            return True
    return strip.event(event)
