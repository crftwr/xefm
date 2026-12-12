"""TextViewer — a modal syntax-highlighting text viewer for the PuiKit port.

The text viewer: a full-window read-only
viewer with line numbers, vertical + horizontal scroll, line wrapping, and
optional pygments syntax highlighting (a soft dependency — without it the text
shows plain). Incremental search (the ``search`` binding) opens the same
``ISearchBar`` overlay the main file manager uses: every match is highlighted and
``Up``/``Down`` walk between them.

Content is drawn in a fixed-advance face so the line-number gutter, horizontal
scroll, and search highlights line up by column on the GUI as well as the TUI.
File reading goes through ``xefm.path.Path`` so it works for every storage
backend. Push it with :func:`show_text_viewer`.

Keys resolve through the shared ``KEY_BINDINGS`` (so they honour the user's
rebinds): ``isearch`` opens incremental search, ``toggle_wrap``
toggles line wrap,
``help`` and ``quit`` do the obvious. ↑/↓/PageUp/PageDown/Home/End scroll
vertically and ←/→ scroll horizontally (viewer-local); Esc closes.
"""

from __future__ import annotations

import threading
from typing import Any, Sequence

from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.font import Font
from puikit.panel import Rect
from puikit.text import display_width, elide, word_bounds, wrap_text
from puikit.widgets._input import EdgeAutoScroll, MultiClickTracker
from puikit.widgets.base import Widget

from xefm.actions import ISEARCH
from xefm import surface_actions
from xefm.actions import TEXT_VIEWER as _CONTEXT
from xefm.choice_dialog import show_choice_dialog
from xefm import key_sequence
from xefm.config import (config_manager, find_action_for_event, format_key_for_display,
                         get_config, get_keys_for_action)
from xefm.dialog_geometry import panel_size, animate_viewer_open, close_viewer
from xefm import screen_edge
from xefm.hint_bar import (click_hint, draw_hints, draw_touch_bar, key, pair, status_elsewhere,
                           touch_bar_height)
from xefm.isearch_bar import ViewerISearch, match_scroll_top
from xefm import lexer_registry
from xefm.lexer_registry import PYGMENTS as _PYGMENTS
from xefm import i18n as _i18n
from xefm.i18n import core as _tr
from xefm.log_manager import getLogger
from xefm import migemo_search
from xefm.text_dialog import keys_markdown, show_markdown
from xefm.text_encoding import (AUTO_ENCODING, decode_text, encoding_label,
                               looks_binary_bytes, picker_encodings)
from xefm.viewer_registry import RichRenderer, rich_renderer_for

logger = getLogger("TextViewer")

#: Content is fixed-advance so columns (gutter, h-scroll, highlights) align.
MONO = Font(monospace=True)
_TAB = 8

#: Up to this many characters the raw view is syntax-colored before its first
#: frame; a larger file is colored on a worker thread and shows plain until the
#: colors arrive, so opening it never waits on Pygments (whose Markdown lexer
#: takes about a second for 1.5 MB).
_SYNC_HIGHLIGHT_CHARS = 20_000


#: Arrow glyphs that read as one cluster when a pair of actions renders as a
#: single footer label (``↑`` + ``↓`` -> ``↑↓``) — the shape the viewers' bars
#: have shown since before the scroll keys were rebindable.
_ARROWS = frozenset("↑↓←→")


def _label(action: str, fallback: str = "", context: str = _CONTEXT) -> str:
    """Display label for ``action``'s keys **as this viewer resolves them** —
    in the ``text_viewer`` context, so a scoped rebind (``'text_viewer.quit'``)
    and the action's built-in defaults both show up, formatted for the UI
    (``DOWN`` -> ↓). ``fallback`` covers an action left deliberately unbound.
    ``context`` names another surface's context for a row about *its* keys —
    the isearch bar's, say, which this viewer hands its search over to."""
    keys, _ = get_keys_for_action(action, context)
    if not keys:
        return fallback
    return " / ".join(format_key_for_display(k) for k in keys)


def _pair(first: str, second: str, context: str = _CONTEXT) -> str:
    """One help row's label for two actions that read as a pair (``↑ / ↓``).
    A side left unbound drops out rather than printing a bare separator."""
    labels = [lab for lab in (_label(first, context=context),
                              _label(second, context=context)) if lab]
    return " / ".join(labels)


def _search_help_rows(context: str) -> list:
    """The help rows for a viewer's search in ``context``: the key that opens
    it, the bar's own match keys, and find next / previous — each row only
    where a key is bound, so a preset that leaves one out (Orthodox and OS
    native type ahead in the file list and give ``isearch`` no key) is not
    shown a fallback that does nothing (#737)."""
    rows = []
    start = _label("isearch", context=context)
    if start:
        rows.append((start, _tr.label("viewer_help.text.incremental_search")))
    in_bar = _pair("isearch.prev_match", "isearch.next_match", context=ISEARCH)
    if in_bar:
        rows.append((in_bar + " (in search)", _tr.label("viewer_help.text.prev_next_match")))
    again = _pair(f"{context}.search_prev", f"{context}.search_next", context=context)
    if again:
        rows.append((again, _tr.label("viewer_help.text.prev_next_match_of_the_last")))
    return rows


def footer_key(action: str, context: str, fallback: str = "", keys=None) -> str:
    """The *first* key bound to ``action`` in ``context``, display-formatted.

    A footer names one key per action: the bar elides from the right, and a
    second binding would spend that width restating what the help dialog lists
    in full. ``keys`` resolves against an injected ``KeyBindings`` (the
    directory-diff viewer takes one) instead of the shared singleton."""
    getter = keys.get_keys_for_action if keys is not None else get_keys_for_action
    bound, _ = getter(action, context)
    return format_key_for_display(bound[0]) if bound else fallback


def search_hint(context: str) -> list:
    """A viewer footer's ``search`` part: every key bound to ``isearch`` in
    ``context``, each clickable - the presets bind it differently, a desktop
    build adding its own (#737) - or none where it is unbound, under a preset
    that types ahead."""
    bound, _ = get_keys_for_action("isearch", context)
    shown = "/".join(format_key_for_display(k) for k in bound)
    return [key(shown, _tr.label("hint.text_viewer.search"), icon="search")] if shown else []


def footer_pair(first: str, second: str, context: str, keys=None) -> str:
    """One compact footer label for two actions that read as a pair.

    Two plain arrows collapse into a cluster (``↑↓``, ``←→``); anything else
    reads as ``n/Shift-N``. A side left unbound drops out, and a pair with
    neither side bound returns ``""`` — the caller then drops the whole
    segment rather than printing a word no key triggers."""
    first_k = footer_key(first, context, keys=keys)
    second_k = footer_key(second, context, keys=keys)
    if not first_k or not second_k:
        return first_k or second_k
    if first_k in _ARROWS and second_k in _ARROWS:
        return first_k + second_k
    return f"{first_k}/{second_k}"


def footer_pair_hint(first: str, second: str, context: str, label: str,
                     icons: tuple[str, str], keys=None) -> list:
    """A footer's part for two actions that read as a pair, as
    :func:`footer_pair` names them, with each key's button icon on a touch
    device (:func:`~xefm.hint_bar.pair`: a button each, not one pressing the
    first); none when neither action is bound."""
    first_k = footer_key(first, context, keys=keys)
    second_k = footer_key(second, context, keys=keys)
    if not first_k and not second_k:
        return []
    return [pair(first_k, second_k, label, icons)]


def span_x(line: str, col0: int, col: int) -> float:
    """Display-column offset of character ``col`` from the draw window's start
    at character ``col0``. Drawn glyphs advance by display width — a CJK
    character spans two cells — so an overlay (search highlight, selection)
    must position by the prefix's display width, not its character count, or
    it lands left of the glyphs it repaints."""
    return float(display_width(line[col0:col]))


def col_at_cells(line: str, col0: int, cells: float) -> int:
    """The character column ``cells`` display columns right of character
    ``col0`` in ``line`` — the inverse of the drawn glyphs' display-width
    advance, rounded to the nearest character boundary (a click on the right
    half of a glyph selects past it, like a text editor's caret)."""
    col = max(0, min(col0, len(line)))
    remaining = cells
    if remaining < 0:
        # Left of the window (a drag past the content edge while scrolled):
        # walk back through the scrolled-out characters.
        while col > 0:
            w = display_width(line[col - 1])
            if remaining > -w / 2:
                break
            remaining += w
            col -= 1
        return col
    while col < len(line):
        w = display_width(line[col])
        if remaining < w / 2:
            break
        remaining -= w
        col += 1
    return col

#: State-manager key prefix for a file type's remembered view mode. The value
#: ("rich" | "text") is stored per lower-cased extension (e.g. "viewer_mode:.md"),
#: so a type reopens in the mode last chosen for it (issue #217).
_VIEW_MODE_STATE_PREFIX = "viewer_mode:"


def _content_bg(theme) -> tuple[int, int, int] | None:
    """The file-pane content surface, so a full-window viewer sits on XeFM's own
    background instead of the lighter ``popup_bg`` (which reads as a floating
    menu). Falls back to ``popup_bg`` for a theme without surface roles."""
    if theme is None:
        return None
    return theme.surface_bg("content") or getattr(theme, "popup_bg", None)


def _status_bg(theme) -> tuple[int, int, int] | None:
    """The themed status-bar surface — the same ``status`` role the main window's
    bottom bar uses (its theme recipe / headroom pass already guarantees legible
    chrome text) — so a full-window viewer ends in a bar consistent with XeFM
    proper instead of a dim hint on the content background. Falls back to the
    content surface for a theme without the role."""
    if theme is None:
        return None
    return theme.surface_bg("status") or _content_bg(theme)


def _header_bg(theme) -> tuple[int, int, int] | None:
    """The themed header surface — the same ``header`` role the main window's pane
    header bars use — so a viewer's title reads as a distinct band above the
    content rather than text floating on the content background. Falls back to the
    content surface for a theme without the role."""
    if theme is None:
        return None
    return theme.surface_bg("header") or _content_bg(theme)


def draw_status_bar(ctx, y: float, hints, *, font=None, pad_x: float = 0.0,
                    bottom_pad: float = 0.0, owner=None) -> list:
    """Paint a viewer's bottom status bar, exactly like the main window's
    ``StatusBar``: the ``status`` surface fills the **full** window width (edge to
    edge) and reaches the bottom edge (``bottom_pad`` extra height below the row),
    while only the *text* is inset — ``pad_x`` from the left. ``hints`` is the
    line of :class:`~xefm.hint_bar.Hint` parts (or a plain string, a state),
    drawn and clicked as every hint line is (:func:`~xefm.hint_bar.draw_hints`);
    the click targets drawn are returned, for the viewer's mouse handling to
    hand to :func:`~xefm.hint_bar.click_hint`. ``font`` pins a fixed advance
    where the caller needs columns to line up (the search field). On a touch
    device the bar is ``owner``'s touch bar (:func:`~xefm.hint_bar.draw_touch_bar`),
    ``footer_height`` tall.

    With the status bar on another screen (:func:`~xefm.hint_bar.status_elsewhere`:
    two screens) nothing is drawn: the hints are kept on ``owner``
    (``_footer_hints``), where that bar reads them while the viewer is on top."""
    if owner is not None and status_elsewhere():
        owner.__dict__["_footer_hints"] = hints
        return []
    wu, _hu = ctx.size_units
    theme = ctx.theme
    bar_bg = _status_bg(theme)
    fg = theme.muted_text if theme is not None else (150, 150, 150)
    touch_h = touch_bar_height(ctx)
    if touch_h is not None and owner is not None:
        # A touch device: the bar is buttons (and the keyboard button), which
        # the owner's click_hint answers; no hint targets of its own. Its fill
        # reaches the window's bottom, over the screen edge's room under it.
        ctx.fill_rect(0, y, wu, max(touch_h + bottom_pad, _hu - y), Style(bg=bar_bg))
        draw_touch_bar(ctx, owner, pad_x, y, max(0.0, wu - 2 * pad_x), touch_h, hints,
                       base=bar_bg)
        return []
    ctx.fill_rect(0, y, wu, 1.0 + bottom_pad, Style(bg=bar_bg))
    return draw_hints(ctx, pad_x, y, hints, avail=max(0.0, wu - 2 * pad_x),
                      muted=Style(fg=fg, bg=bar_bg, font=font), base=bar_bg)


def footer_height(ctx) -> float:
    """A full-window viewer's status bar row, in base units: one text row,
    or a touch bar's height on a touch device (:func:`draw_status_bar`) -
    none while the bar is on another screen (two screens)."""
    if status_elsewhere():
        return 0.0
    touch_h = touch_bar_height(ctx)
    if touch_h is not None:
        return touch_h + screen_edge.inset(ctx)[1]   # the screen's bottom, under it
    return 1.0


def footer_rect(ctx, fy: float) -> tuple[float, float, float, float]:
    """Where a viewer's search bar opens: over its footer row, from ``fy`` to
    the bottom - or, while the footer is on another screen, a bar's height
    at the bottom of the viewer (the search is typed where it acts)."""
    wu, hu = ctx.size_units
    if status_elsewhere():
        h = touch_bar_height(ctx) or 1.0
        return (0.0, max(0.0, hu - h), wu, min(h, hu))
    return (0.0, fy, wu, hu - fy)


#: Content inset for the full-window modal viewers (text / diff / directory diff),
#: matching the main window's ``BAR_PAD_PX``. A viewer fills the window with its
#: own surface and draws its chrome (header, gutter, rows, scrollbars, footer)
#: inset by this much, so it breathes in from the frame the same amount XeFM's bars
#: and log do. GUI only — a character grid has no sub-cell, so it collapses flush.
VIEWER_PAD_PX = 4.0


#: The z the full-window viewers open at: the dialogs' own (``show_message_box``,
#: the task dialogs), so whichever opened last is on top. A viewer opened from a
#: dialog covers it, and a dialog that opens while a viewer is up - a copy's
#: confirmation an agent asked for, a conflict in a background copy - comes up
#: over it (#1060). Above the dialogs, as it was, those stayed behind the viewer
#: with nothing on screen to answer.
VIEWER_Z = 70


def viewer_layer_hints(sw: float, sh: float) -> dict:
    """Layer hints shared by the three full-window modal viewers (text / file diff /
    directory diff), so all three sit on the background the same way.

    ``cover`` replaces the file manager beneath rather than floating over it.
    ``surface: content`` names the surface they paint — the Panel resolves the color
    and hands it down the draw context (text inheritance, auto-ink) even though
    ``self_paint`` leaves the painting to the viewer, which owns the fallback for a
    theme without the role. That combination is what lets a viewer drop its page fill
    over an animated background (``ctx.wallpaper``) and show the scene at full
    strength, exactly as the file panes do — see :meth:`TextViewer.draw`."""
    return {"x": 0, "y": 0, "w": sw, "h": sh,
            "cover": True, "surface": "content", "self_paint": True}


def viewer_pad(ctx) -> tuple[float, float]:
    """The (x, y) content inset for a modal viewer, in base units: ``VIEWER_PAD_PX``
    device pixels on a vector backend, zero on a character grid. The bars keep
    their full-width surfaces (see :func:`draw_status_bar`); only text and the
    scrolling body are inset by this, so a viewer breathes in like the main
    window's chrome rather than sitting in a bordered card."""
    if not ctx.vector_shapes:
        return (0.0, 0.0)
    bw, bh = ctx.base_size
    # A viewer fills the window: on a touch device both its sides lie along
    # the screen's edges, and keep their room (xefm.screen_edge).
    edge_x = screen_edge.inset(ctx)[0]
    return (VIEWER_PAD_PX / bw + edge_x if bw else 0.0, VIEWER_PAD_PX / bh if bh else 0.0)

#: pygments token category → RGB — the default syntax palette (VS Code Dark+),
#: categorised by substring of the token name (see
#: ``get_syntax_color``). A theme overrides any subset of these via its
#: ``extras['syntax']`` (see :func:`_syntax_palette` and xefm/app.py's ``_theme``); the
#: viewer bakes the resolved palette at show time.
DEFAULT_SYNTAX = {
    "keyword": (86, 156, 214),
    "string": (206, 145, 120),
    "comment": (106, 153, 85),
    "number": (181, 206, 168),
    "operator": (212, 212, 212),
    "builtin": (78, 201, 176),
    "name": (156, 220, 254),
}
_ERROR_FG = (229, 110, 110)
#: Search-match highlight = the content background blended toward amber; the
#: current match is a firmer blend. Derived (not a fixed dark constant) so the
#: highlight tracks the theme — a dark wash on a dark theme, a pale one on light.
_MATCH_HUE = (200, 175, 55)
_MATCH_TINT = 0.24
_CURRENT_MATCH_TINT = 0.46
#: Over a scene (surfaces translucent over a wallpaper) the tints step up -- they
#: are relative to the surface, and a dark surface's tint was swallowed by the
#: brighter scene showing through it -- and a hit keeps this least opacity, as a
#: mark (the file pane's selection does the same).
_MATCH_TINT_SCENE = 0.46
_CURRENT_MATCH_TINT_SCENE = 0.62
_MATCH_MARK_OPACITY = 0.95


def _mix(a, b, t):
    """Linear RGB blend a→b by ``t`` (0..1)."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _is_light(bg) -> bool:
    """True when ``bg`` is a light surface (Rec.601 luma). Lets a caller flip a
    polarity-dependent choice — e.g. keep the dark-tuned syntax palette exact on
    a dark theme but let auto-ink re-tone it for a light one."""
    if bg is None:
        return False
    return (0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]) >= 140


def _match_bg(content, current: bool, translucent: bool = False):
    """Search-highlight background for ``content``, firmer for the current match,
    and firmer still over a scene (``translucent``)."""
    if translucent:
        tint = _CURRENT_MATCH_TINT_SCENE if current else _MATCH_TINT_SCENE
    else:
        tint = _CURRENT_MATCH_TINT if current else _MATCH_TINT
    return _mix(content or (30, 30, 38), _MATCH_HUE, tint)


def _syntax_palette(panel) -> dict:
    """The active theme's text-viewer syntax palette — its ``extras['syntax']``
    merged onto :data:`DEFAULT_SYNTAX` — resolved from ``panel.theme`` at show
    time. A theme names only the tokens it wants to recolor; the rest fall back to
    the VS Code default. Resolved once when the viewer opens (the modal viewer
    swallows the theme-toggle key, so the palette can't change while it is up)."""
    theme = getattr(panel, "theme", None)
    extra = theme.extras.get("syntax") if theme is not None else None
    return {**DEFAULT_SYNTAX, **extra} if extra else DEFAULT_SYNTAX

#: Lexer construction options, on every lexer :func:`_highlight` builds. Pygments
#: preprocesses its input before lexing, and ``stripnl`` — on by default — eats
#: the blank lines at the top and bottom of a file, so the token stream would
#: start at the first non-blank line while the viewer's own ``lines`` still hold
#: the blanks: every row below would draw the *next* line's text (issue #417).
#: ``stripall`` would do the same to leading indentation. Tabs are already
#: expanded by :func:`_read_lines`, so ``tabsize`` (off by default) is left alone.
_LEXER_OPTS = {"stripnl": False, "stripall": False}


def _expand_tabs(line: str) -> str:
    """Column-aware tab expansion to ``_TAB`` stops."""
    if "\t" not in line:
        return line
    out: list[str] = []
    col = 0
    for ch in line:
        if ch == "\t":
            n = _TAB - (col % _TAB)
            out.append(" " * n)
            col += n
        else:
            out.append(ch)
            col += 1
    return "".join(out)


def _syntax_fg(token_type, palette: dict) -> tuple[int, int, int] | None:
    name = str(token_type)
    if "Keyword" in name:
        return palette["keyword"]
    if "String" in name:
        return palette["string"]
    if "Comment" in name:
        return palette["comment"]
    if "Number" in name:
        return palette["number"]
    if "Operator" in name or "Punctuation" in name:
        return palette["operator"]
    if "Builtin" in name:
        return palette["builtin"]
    if "Name" in name:
        return palette["name"]
    return None  # default text color


def looks_binary(path, sample_size: int = 1024) -> bool:
    """Whether ``path`` holds binary content, judged by a NUL byte in its first
    ``sample_size`` bytes — unless they open with a Unicode BOM: UTF-16/32 text
    contains NULs by construction, and the BOM already names it text (the
    viewer decodes it accordingly; see :mod:`xefm.text_encoding`).

    Returns False when the file cannot be sampled at all — "unreadable" is not
    "binary", and the caller's own error handling gives a better message than a
    misleading binary verdict would.

    This is deliberately a content check: XeFM keeps no list of binary
    extensions, because any such list is wrong for a file with no extension, an
    unknown one, or a misleading one.
    """
    try:
        with path.open("rb") as f:
            chunk = f.read(sample_size)
    except Exception:
        return False
    return looks_binary_bytes(chunk, sample_size)


def _read_lines(path, encoding: str | None = None) -> tuple[list[str], bool, str]:
    """Read ``path`` into display lines (tabs expanded), decoded per
    ``encoding`` — ``None`` auto-detects (see :mod:`xefm.text_encoding`), a
    codec name forces it (the viewer's encoding picker). Returns ``(lines,
    is_error, encoding_label)``; the label names what was actually used (""
    on error / binary).

    A binary file yields a one-line placeholder with error=True — sniffed
    *before* decoding, not after: the decode chain ends in a codec that maps
    every byte value and never fails, so "did decoding fail" can't be the
    binary test. An explicit ``encoding`` bypasses the sniff and shows the
    bytes as text: the override exists precisely for a file the sniff got
    wrong (BOM-less UTF-16 being the canonical case).
    """
    try:
        with path.open("rb") as f:
            data = f.read()
    except (FileNotFoundError, OSError) as exc:
        return [f"Error reading file: {exc}"], True, ""
    if encoding is None and looks_binary_bytes(data):
        return ["[Binary file — cannot display as text]"], True, ""
    content, label = decode_text(data, encoding)
    return [_expand_tabs(line) for line in content.splitlines()], False, label


def _read_source(path, encoding: str | None = None) -> str | None:
    """Read ``path`` as raw text (tabs and line endings intact) for a rich
    renderer, decoded like :func:`_read_lines` (auto-detect unless ``encoding``
    forces a codec). Returns ``None`` when it can't be read at all (missing /
    OS error); a binary file still decodes via the latin-1 tail, so the
    renderer — not this reader — decides what to make of it."""
    try:
        with path.open("rb") as f:
            data = f.read()
    except (FileNotFoundError, OSError):
        return None
    return decode_text(data, encoding)[0]


def _encoding_rows(names: list[str], detected: str | None) -> list[tuple[str, str]]:
    """The encoding picker's ``(value, label)`` rows: **Auto** first — naming
    what detection chose when known, so the picker doubles as an indicator —
    then one row per configured codec name (``Config.TEXT_ENCODINGS``, already
    filtered via :func:`xefm.text_encoding.picker_encodings`)."""
    auto_label = (_tr.label("text_viewer.auto_detected", encoding=detected) if detected
                  else _tr.label("text_viewer.auto"))
    return [(AUTO_ENCODING, auto_label)] + \
        [(name, encoding_label(name)) for name in names]


def _highlight(lines: list[str], path, palette: dict | None = None) -> list[list[tuple[str, Any]]]:
    """Map each line to a list of ``(text, fg)`` segments, colored per ``palette``
    (a token-category → RGB map; the active theme's syntax palette, defaulting to
    :data:`DEFAULT_SYNTAX`). With pygments off (or on failure) each line is a
    single default-colored segment."""
    palette = {**DEFAULT_SYNTAX, **(palette or {})}
    plain = [[(line, None)] for line in lines]
    if not _PYGMENTS or not lines:
        return plain
    try:
        lexer = lexer_registry.lexer_for_filename(path.name, **_LEXER_OPTS)
        text = "\n".join(lines)
        result: list[list[tuple[str, Any]]] = []
        current: list[tuple[str, Any]] = []
        for token_type, value in lexer.get_tokens(text):
            fg = _syntax_fg(token_type, palette)
            if "\n" in value:
                parts = value.split("\n")
                if parts[0]:
                    current.append((parts[0], fg))
                result.append(current)
                for part in parts[1:-1]:
                    result.append([(part, fg)] if part else [])
                current = [(parts[-1], fg)] if parts[-1] else []
            elif value:
                current.append((value, fg))
        if current:
            result.append(current)
        if not result:
            return plain
        # Keep exactly one row per source line: pygments' token stream ends at
        # the last real newline, so a file ending in blank line(s) yields fewer
        # rows than splitlines() — pad with empty rows (drawing bounds line_idx
        # by self.lines, then indexes self.highlighted, so a short list crashes).
        result = result[:len(lines)]
        result += [[] for _ in range(len(lines) - len(result))]
        # Row i must *be* line i: everything but the text itself — the gutter
        # number, the selection, the search highlight, the copied text — indexes
        # self.lines, so a row that carries another line's text draws that line
        # under the wrong number and hands a click the wrong source (issue #417).
        # A lexer that reshapes its input despite _LEXER_OPTS loses its colors
        # here rather than shifting the document.
        if any("".join(t for t, _ in row) != line for row, line in zip(result, lines)):
            return plain
        return result
    except Exception:
        return plain


def draw_hscrollbar(ctx, x: float, y: float, w: float, left: float,
                    content_w: int, max_line: int) -> None:
    """Draw a horizontal scrollbar spanning ``w`` columns in the row at ``y``.
    ``left`` is the first visible column, ``content_w`` the visible width, and
    ``max_line`` the longest line. A thin convenience wrapper that computes the
    thumb position/ratio and defers to the ``draw_scrollbar`` primitive (which
    renders the bar at the vertical bar's thickness, centered in the row).

    The viewer's surface (``popup_bg``) is passed so the half-block bar's upper
    half blends with the client area on a character grid."""
    ratio = min(1.0, content_w / max_line) if max_line > 0 else 1.0
    denom = max_line - content_w
    pos = max(0.0, min(1.0, left / denom)) if denom > 0 else 0.0
    surface = _content_bg(ctx.theme)
    ctx.draw_scrollbar(x, y, w, pos, ratio, orientation="horizontal", surface=surface)


def _word_span(pos, lines):
    """The (start, end) positions of the word under ``pos`` — the maximal run of
    one character class on that source line (:func:`puikit.text.word_bounds`),
    the unit a double-click grabs. Character space (monospace), matching the
    viewer's ``len(line)`` column math."""
    line, col = pos
    chars = list(lines[line]) if 0 <= line < len(lines) else []
    start, end = word_bounds(chars, col)
    return (line, start), (line, end)


def _line_span(pos, lines):
    """The (start, end) positions spanning the whole source line under ``pos``."""
    line = pos[0]
    n = len(lines[line]) if 0 <= line < len(lines) else 0
    return (line, 0), (line, n)


class _RawTextSelection:
    """Read-only text selection for the raw text view, over source lines as
    ``(line, col)`` character positions (monospace, so a column is a character).

    The read-only counterpart to PuiKit's ``SelectableText`` mixin, kept here
    because the viewer scrolls (vertical + horizontal) and draws its own gutter,
    so selection can't ride the mixin's uniform-pitch-from-y=0 model. A press
    seeds the anchor and escalates caret -> word -> line by repeat count; a drag
    extends, growing by whole words/lines after a double/triple click. Copy is
    plain text (the raw source), so no rich representation is produced here."""

    def __init__(self):
        self.anchor: tuple[int, int] | None = None  # fixed end
        self.cursor: tuple[int, int] | None = None  # moving end (drag)
        self._granularity = 1                       # 1 caret / 2 word / 3 line
        self._base: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._clicks: MultiClickTracker = MultiClickTracker()
        self.pressed = False

    def range(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        a, b = self.anchor, self.cursor
        if a is None or b is None or a == b:
            return None
        return (a, b) if a <= b else (b, a)

    def clear(self) -> None:
        self.anchor = self.cursor = self._base = None
        self.pressed = False

    def press(self, pos, lines, shift: bool) -> None:
        self.pressed = True
        count = self._clicks.press(pos)
        self._granularity = (count - 1) % 3 + 1
        if self._granularity == 2:
            self._base = _word_span(pos, lines)
            self.anchor, self.cursor = self._base
        elif self._granularity == 3:
            self._base = _line_span(pos, lines)
            self.anchor, self.cursor = self._base
        elif shift and self.anchor is not None:
            self._base = None
            self.cursor = pos  # shift+press extends from the existing anchor
        else:
            self._base = None
            self.anchor = pos  # a plain press starts a fresh selection here
            self.cursor = pos

    def drag(self, pos, lines) -> None:
        if not self.pressed:
            return
        self._clicks.note_drag()
        if self.anchor is None:
            self.anchor = pos
        if self._base is None:
            self.cursor = pos
            return
        b0, b1 = self._base
        p0, p1 = _word_span(pos, lines) if self._granularity == 2 else _line_span(pos, lines)
        self.anchor = min(b0, p0)
        self.cursor = max(b1, p1)

    def release(self) -> None:
        self.pressed = False

    def select_all(self, lines) -> None:
        if not lines:
            return
        self.anchor = (0, 0)
        self.cursor = (len(lines) - 1, len(lines[-1]))
        self._base = None
        self._granularity = 1

    def text(self, lines) -> str:
        """The selected text, source lines joined by newlines (empty when nothing
        is selected)."""
        r = self.range()
        if r is None:
            return ""
        (l0, c0), (l1, c1) = r
        if l0 == l1:
            return lines[l0][c0:c1]
        parts = [lines[l0][c0:]]
        parts += [lines[l] for l in range(l0 + 1, l1)]
        parts.append(lines[l1][:c1])
        return "\n".join(parts)


class _ScrollBody(Widget):
    """A clip region whose draw delegates to a callback. Lets a viewer render its
    scrolling rows at a *fractional* vertical offset (smooth GUI scroll): the
    partial top/bottom rows are trimmed by this child's clip instead of bleeding
    into the header/footer the parent drew."""

    def __init__(self, render):
        self._render = render

    def draw(self, ctx) -> None:
        self._render(ctx)


class TextViewer(Widget):
    """Full-window modal text viewer. Construct via :func:`show_text_viewer`."""

    focusable = True

    #: How this viewer's text arrives, when the active theme animates text at all
    #: (see puikit.textfx). ``scatter`` + ``flash``: characters land in random
    #: order, each striking its final column as a solid block for an instant
    #: before settling — a screenful materializing rather than being typed.
    #:
    #: Typing suits a *line* — a pane row, a status message — because the eye
    #: follows one reveal left to right. A full screen of text has no single
    #: place to follow, so a left-to-right reveal reads as a slow wipe; landing
    #: everywhere at once fills the page in the same time and gives the eye
    #: somewhere to settle immediately.
    #:
    #: Whether text animates at all stays with the theme: this is inert under
    #: every theme that does not opt in, and inherits the theme's duration.
    #:
    #: The pacing is overridden though, because a screenful is not a list of
    #: rows: the whole page materializes on one clock rather than cascading down
    #: it. With no stagger there is no cascade to bound, so the row cap has no
    #: purpose here either and every visible line takes part.
    text_effect = {"kind": "scatter", "flash": 0.10,
                   "stagger_ms": 0, "max_rows": 0}

    def __init__(self, path, *, syntax: dict | None = None, state_manager=None,
                 on_edit=None, document=None):
        self.path = path
        #: An extracted document (:class:`xefm.document_text.Extracted`) shown
        #: in place of the file's bytes — a PDF or an Office file read as text
        #: (#575). Raw mode is its plain text, rich mode its Markdown.
        self._document = document
        self._syntax = syntax
        # ``on_edit`` is the app's editor machinery (associations +
        # TEXT_EDITOR), called with the viewed path on the ``edit_file``
        # binding; ``None`` (a bare-constructed viewer) hides the action.
        self._on_edit = on_edit
        # ``forced_encoding`` is the picker's override (None = auto-detect,
        # issue #289); ``encoding`` labels what was actually used, shown in the
        # header. Viewer-local, deliberately not persisted: a wrong detection
        # is per-file, not a preference.
        self.forced_encoding: str | None = None
        if document is not None:
            self._load_document(document)
        else:
            self.lines, self.is_error, self.encoding = _read_lines(path)
            self._reset_highlight()
        # Optional rich (formatted) renderer for this file type — Markdown for
        # *.md today (see xefm.viewer_registry). When a renderer exists,
        # ``toggle_view_mode`` swaps to it in place; the rich widget is built
        # lazily — on first switch, or on the first draw when we open straight
        # into rich — and cached, so each mode keeps its own scroll position
        # across toggles. ``mode`` is "text" | "rich" and starts at the mode last
        # chosen for this file *type* (persisted per extension via the state
        # manager, e.g. ".md" -> "rich"), so a preference for rendered Markdown
        # survives close/reopen and restarts (issue #217). It falls back to raw
        # "text" when the type has no renderer or nothing was stored.
        self._rich = (self._document_renderer() if document is not None
                      else rich_renderer_for(path))
        self._state_manager = state_manager
        self.mode = self._remembered_view_mode()
        self._rich_widget: Widget | None = None
        #: Raw-mode action handlers, built on first key (see _raw_handlers).
        self._handlers: dict | None = None
        self._panel: Any = None
        self._key_sequence: key_sequence.KeySequencer | None = None
        self._child_z = 90  # z for the help overlay; raised above this viewer in show_
        self.top = 0.0       # first visible display row (vertical scroll)
        self.left = 0.0      # horizontal scroll, columns — float for smooth pan
        self.wrap = False
        self._view_h = 1
        self._content_w = 1
        self._max_line = max((len(line) for line in self.lines), default=0)
        # Wrap layout cache: keyed on content width, maps display row -> (line,
        # char start, char end) so wrapped rows virtualize without re-splitting
        # every frame. Chunks are cut by display columns, not character count —
        # a CJK character fills two columns, so an 80-char Japanese line must
        # wrap where an 80-char ASCII line need not (issue #315).
        self._wrap_w = -1
        self._row_map: list[tuple[int, int, int]] = []
        # Incremental search state. The ISearchBar overlay drives input; this holds
        # the live pattern (drives highlighting), the ordered match line indices,
        # and the current match. ``_search_origin_top`` is the pre-search scroll,
        # restored on cancel. ``_footer_rect`` is captured each draw so the bar can
        # be pinned exactly over the footer.
        self.pattern = ""
        self.matches: list[int] = []  # source line indices containing pattern
        self.match_pos = -1
        self._search_origin_top = 0.0
        self._footer_rect: tuple[float, float, float, float] | None = None
        self._isearch = ViewerISearch(
            recompute=self._search_recompute,
            navigate=self._search_step,
            status=self._search_status,
            accept=self._search_accept,
            cancel=self._search_cancel,
            context=_CONTEXT,
        )
        # Layout captured each draw, read by the clipped scroll body.
        self._body = _ScrollBody(self._draw_rows)
        self._gutter = 2
        self._content_x = 2
        self._bg = self._text_fg = self._muted = None
        # Read-only text selection over source lines (raw mode; rich mode's
        # embedded MarkdownView owns its own). ``_body_rect`` is the scrolling
        # body's layer-local (x, y, w, h), captured each draw so a mouse event
        # (which arrives in layer coords) maps to a (line, col) — and, in rich
        # mode, translates into the embedded widget's coordinate space.
        self._sel = _RawTextSelection()
        self._body_rect: tuple[float, float, float, float] | None = None
        # Drag held past the body's edge keeps scrolling under it, so a
        # selection can run past one screenful (issue #320) — the LogView
        # gesture, ridden on panel animation ticks. The drag's x and which edge
        # it left by are kept so each scrolled step can re-place the
        # selection's moving end on the newly revealed edge row.
        self._edge_scroll = EdgeAutoScroll(self._edge_scroll_step)
        self._drag_x = 0.0
        self._edge_dir = 0

    # --- layout helpers ------------------------------------------------------

    def _load_document(self, document) -> None:
        """Take an extracted document's text as the raw view. A document with
        nothing to read shows why, as the binary placeholder does."""
        self._document = document
        lines = [_expand_tabs(line) for line in document.lines]
        if document.problem and not lines:
            self.lines, self.is_error = [document.problem], True
        else:
            self.lines, self.is_error = lines, False
        self.encoding = document.label
        self._reset_highlight()
        # Extracted text has no syntax to color: mark it done.
        self._highlight_for = self._highlight_done_for = self.lines

    def _document_renderer(self):
        """The rich mode of an extracted document: its Markdown, rendered."""
        doc = self._document
        if doc is None or not doc.markdown.strip():
            return None
        from xefm.viewer_registry import _build_markdown
        return RichRenderer(doc.label.split(" · ")[0] or _tr.label("text_viewer.document"), _build_markdown)

    # --- syntax coloring -----------------------------------------------------

    def _reset_highlight(self) -> None:
        """Show ``self.lines`` uncolored until :meth:`_ensure_highlight` colors
        them — on the first raw-mode frame, so a file that opens rendered (a
        Markdown file in rich mode) never pays for coloring its source."""
        self.highlighted = [[(line, None)] for line in self.lines]
        #: The lines coloring was started for, and the lines whose coloring has
        #: landed (applied, or given up on) — both compared by identity with
        #: ``self.lines``, which a reload replaces.
        self._highlight_for: list[str] | None = None
        self._highlight_done_for: list[str] | None = None
        self._highlight_ready: tuple[list[str], list | None] | None = None
        if not hasattr(self, "_highlight_ticking"):
            self._highlight_ticking = False

    def _ensure_highlight(self) -> None:
        """Color the current lines once: a small file here and now, a large one
        on a worker thread whose result :meth:`_take_highlight` applies on the
        UI thread (the raw view draws plain meanwhile)."""
        if self._highlight_ready is not None:
            # Called from draw(): the frame being drawn shows the colors, so
            # no frame is asked for - one from here would nest inside this
            # one and drop the clips it has pushed.
            self._take_highlight(render=False)
        lines = self.lines
        if self._highlight_for is lines or self.is_error:
            return
        self._highlight_for = lines
        panel = self._panel
        dispatch = panel is not None and panel.dispatches_to_main_thread
        large = sum(len(line) for line in lines) > _SYNC_HIGHLIGHT_CHARS
        if large and not dispatch and not self._highlight_ticking and panel is not None:
            # A poll-loop backend (the terminal) drains the result on a tick.
            self._highlight_ticking = bool(panel.request_animation_ticks(self._highlight_tick))
        if not large or not (dispatch or self._highlight_ticking):
            # Small, or nothing would wake the UI thread for the result.
            self.highlighted = _highlight(lines, self.path, self._syntax)
            self._highlight_done_for = lines
            return

        def work() -> None:
            try:
                result = _highlight(lines, self.path, self._syntax)
            except Exception as e:  # _highlight already falls back; belt and braces
                logger.error(f"Cannot color {self.path.name}: {e}")
                result = None
            if self._highlight_for is not lines:
                return  # reloaded meanwhile; a newer worker owns the slot
            self._highlight_ready = (lines, result)
            if dispatch:
                panel.call_on_main_thread(self._take_highlight)

        threading.Thread(target=work, name="xefm-viewer-highlight", daemon=True).start()

    def _take_highlight(self, render: bool = True) -> None:
        """UI thread: adopt the worker's colors if they are for the lines still
        shown (an encoding change or a reload since then made them stale), and
        draw a frame with them unless ``render`` is False (a frame is being
        drawn already)."""
        ready, self._highlight_ready = self._highlight_ready, None
        if ready is None:
            return
        lines, result = ready
        if lines is not self.lines:
            return
        self._highlight_done_for = lines
        if result is not None:
            self.highlighted = result
            if render:
                self._render()

    def _highlight_tick(self) -> bool:
        """Tick on a backend without main-thread dispatch: apply the worker's
        result once posted; keep ticking only while the shown lines still await
        theirs (a reload into rich mode, which colors nothing, also ends it)."""
        if self._highlight_ready is not None:
            self._take_highlight()
        keep = (self._highlight_for is self.lines
                and self._highlight_done_for is not self.lines)
        self._highlight_ticking = keep
        return keep

    def _gutter_w(self) -> int:
        return len(str(max(1, len(self.lines)))) + 1

    def _rebuild_wrap(self, content_w: int) -> None:
        if self.wrap and self._wrap_w == content_w:
            return
        self._wrap_w = content_w
        row_map: list[tuple[int, int, int]] = []
        for i, line in enumerate(self.lines):
            if content_w <= 0:
                row_map.append((i, 0, len(line)))
                continue
            start = 0
            # word=False reproduces the hard character cut wrap always used —
            # segments are lossless, so cumulative lengths are char offsets.
            for seg in wrap_text(line, content_w, display_width, word=False):
                row_map.append((i, start, start + len(seg)))
                start += len(seg)
        self._row_map = row_map

    def _total_rows(self) -> int:
        return len(self._row_map) if self.wrap else len(self.lines)

    def _clamp(self) -> None:
        max_top = max(0, self._total_rows() - self._view_h)
        self.top = max(0.0, min(self.top, float(max_top)))
        # No horizontal scroll while wrapping; otherwise clamp to the content.
        self.left = 0.0 if self.wrap else max(0.0, min(self.left, float(max(0, self._max_line - 1))))

    # --- search --------------------------------------------------------------

    def _search_target_is_rich(self) -> bool:
        """Whether an open search should drive the embedded rich renderer (rich
        mode with its widget built) instead of the raw-text match set. The rich
        widget owns its own search (match finding / scroll / highlight over its
        wrapped, proportional layout); this viewer only delegates."""
        return self.mode == "rich" and self._rich_widget is not None

    def _enter_search(self, again: int = 0) -> None:
        """Open the incremental-search overlay pinned to the footer (the ``search``
        binding), in either view mode. Reuses the main file manager's ``ISearchBar``
        via :class:`ViewerISearch`; in rich mode the callbacks below drive the
        embedded renderer's own search instead of the raw-text match set.
        ``again`` (1 / -1) is find next / previous: the bar reopens on the last
        pattern and steps to the match after / before the one in view."""
        if self._isearch.active or self._footer_rect is None:
            return
        if self._search_target_is_rich():
            self._rich_widget.search_begin()
        else:
            self._search_origin_top = self.top
            self._clear_search()
        if again:
            self._isearch.reopen(self._panel, lambda: self._footer_rect, self._child_z, again)
        else:
            self._isearch.open(self._panel, lambda: self._footer_rect, self._child_z)

    def _clear_search(self) -> None:
        """Drop the highlight chrome (pattern + match set)."""
        self.pattern = ""
        self.matches = []
        self.match_pos = -1

    def _search_recompute(self, pattern: str) -> None:
        """Live per-keystroke: recompute the matching lines (case-insensitive
        *contains*, unioned with the Migemo regex so romaji finds Japanese,
        #302), highlight them, and jump to the nearest match at/after the
        current scroll position — or back to the pre-search view when nothing
        matches (mirrors the main file manager's isearch). In rich mode the
        embedded renderer runs the same search over its own layout."""
        if self._search_target_is_rich():
            self._rich_widget.search_set(pattern)
            self._render()
            return
        self.pattern = pattern
        pat = pattern.lower()
        # Migemo matches the raw line, not an NFC form: _draw_matches indexes
        # highlight spans into the line as drawn (see migemo_search.find_spans).
        regex = migemo_search.get_regex(pattern)
        self.matches = [
            i for i, line in enumerate(self.lines)
            if pat in line.lower()
            or (regex is not None and migemo_search.has_hit(regex, line))
        ] if pat else []
        if self.matches:
            cur = int(self.top)
            self.match_pos = next((k for k, m in enumerate(self.matches) if m >= cur), 0)
            self._scroll_to_line(self.matches[self.match_pos])
        else:
            self.match_pos = -1
            self.top = self._search_origin_top
            self._clamp()
        self._render()

    def _search_step(self, delta: int) -> None:
        """Up (``delta<0``) / Down (``delta>0``): walk to the previous / next
        match, wrapping at the ends. A no-op with no matches."""
        if self._search_target_is_rich():
            self._rich_widget.search_navigate(delta)
            self._render()
            return
        if not self.matches:
            return
        self.match_pos = (self.match_pos + delta) % len(self.matches)
        self._scroll_to_line(self.matches[self.match_pos])
        self._render()

    def _search_status(self) -> tuple[int, int]:
        """``(position, total)`` for the bar's counter: the 1-based index of the
        current match (0 when off any match) and the match count."""
        if self._search_target_is_rich():
            return self._rich_widget.search_status()
        n = len(self.matches)
        return (self.match_pos + 1 if (n and self.match_pos >= 0) else 0, n)

    def _search_accept(self) -> None:
        """Enter: keep the current match's scroll position; clear the highlights."""
        if self._search_target_is_rich():
            self._rich_widget.search_accept()
            self._render()
            return
        self._clear_search()
        self._render()

    def _search_cancel(self) -> None:
        """Esc / outside click: restore the pre-search scroll and clear."""
        if self._search_target_is_rich():
            self._rich_widget.search_cancel()
            self._render()
            return
        self.top = self._search_origin_top
        self._clear_search()
        self._clamp()
        self._render()

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.render()

    def _scroll_to_line(self, line: int) -> None:
        """Bring the match on source ``line`` into view, keeping a few rows of
        context above and below it (issue #321) instead of pinning it to the
        top edge; no scroll when it is already comfortably visible."""
        if self.wrap:
            row = next((r for r, (src, start, _) in enumerate(self._row_map)
                        if src == line and start == 0), None)
            if row is None:
                self._clamp()
                return
        else:
            row = line
        self.top = match_scroll_top(self.top, row, self._view_h)
        self._clamp()

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        theme = ctx.theme
        wu, hu = ctx.size_units  # exact (sub-cell) extent — anchor chrome to it
        # Like the main window: the chrome surfaces fill the whole window, only
        # text and the scrolling body are inset (pad_x left/right, pad_y for the
        # header's top and the footer's bottom). Scroll is the only pointer event
        # and carries no position, so the geometry needs no un-insetting.
        pad_x, pad_y = viewer_pad(ctx)
        bg = _content_bg(theme)  # sit on XeFM's own pane background, not popup_bg
        # Over an animated / image background the page fill is dropped entirely so
        # the scene reads at full strength — the file panes it replaces do the same
        # (``reveal_mode="transparent"``), and painting it here would dim the scene to
        # the theme's surface opacity, so the animation faded the moment a viewer
        # opened. ``bg`` still describes the surface the chrome and text sit on (the
        # draw context carries it for inheritance / auto-ink), it just isn't painted.
        if not ctx.wallpaper:
            ctx.fill_rect(0, 0, wu, hu, Style(bg=bg))

        text_fg = theme.text if theme is not None else (212, 212, 212)
        muted = theme.muted_text if theme is not None else (150, 150, 150)
        accent = theme.accent if theme is not None else (0, 122, 204)

        # Header — a distinct 'header' surface band across the top (reaching the
        # top edge, like the main window's pane headers), with the text inset from
        # the top/left/right.
        head_h = 1.0 + pad_y
        header_bg = _header_bg(theme)
        ctx.fill_rect(0, 0, wu, head_h, Style(bg=header_bg))
        total = len(self.lines)
        pos = int(self.top) + 1
        iw = max(1.0, wu - 2 * pad_x)            # content width inside the l/r pad
        header = f" {self.path.name}  ({total} lines)"
        ctx.draw_text(pad_x, pad_y, elide(header, iw, where="end", measure=ctx.measure_text),
                      Style(fg=accent, bg=header_bg, attr=TextAttribute.BOLD))
        # The right-aligned tag names the current view: the rendered renderer's
        # name in rich mode, the encoding + line position (+ WRAP) in raw text
        # mode. The encoding label is empty on the error/binary placeholder.
        if self.mode == "rich" and self._rich_widget is not None:
            wrap_tag = "  WRAP" if getattr(self._rich_widget, "wrap", False) else ""
            info = f"{self._rich.name}{wrap_tag} "
        else:
            enc = f"{self.encoding}  " if self.encoding else ""
            info = f"{enc}{pos}/{total}  {'WRAP' if self.wrap else ''} "
        ctx.draw_text(max(pad_x, wu - pad_x - len(info)), pad_y, info, Style(fg=muted, bg=header_bg))

        self._bg, self._text_fg, self._muted = bg, text_fg, muted
        # Rich (formatted) mode: the embedded renderer owns the whole body — it
        # draws and scrolls itself, with its own scrollbar — so the plain gutter,
        # h-scrollbar and row layout are skipped entirely. When we open straight
        # into a *remembered* rich mode the widget is built here on the first
        # frame, now that the content colors are known; if the source can't be
        # rendered we quietly drop back to raw for this file.
        if self.mode == "rich" and self._rich_widget is None and not self._ensure_rich_widget():
            self.mode = "text"
        if self.mode == "rich" and self._rich_widget is not None:
            self._draw_rich(ctx, wu, hu, pad_x, pad_y, iw, head_h)
            return

        self._ensure_highlight()
        gutter_w = self._gutter_w()
        self._gutter = gutter_w
        self._content_x = gutter_w
        self._content_w = max(1, int(iw) - gutter_w - 1)
        # Fractional visible width for the h-scrollbar thumb (columns can be
        # sub-cell); text still lays out on the whole-column ``_content_w``.
        content_wf = max(1.0, iw - gutter_w - 1)
        # The footer takes one row plus its bottom pad (its status surface reaches
        # the bottom edge). A horizontal scrollbar (no-wrap only) steals a row when
        # a line overruns the width. (``head_h`` was set with the header above.)
        fy = hu - footer_height(ctx) - pad_y      # footer row (surface below)
        show_hbar = not self.wrap and self._max_line > self._content_w
        hbar_y = fy - 1.0                          # h-scrollbar, just above footer
        body_h = (hbar_y if show_hbar else fy) - head_h
        self._view_h = max(1, int(body_h))
        if self.wrap:
            self._rebuild_wrap(self._content_w)
        self._clamp()

        # Scrolling rows live in a clipped child, inset by the l/r pad and sitting
        # below the header; a fractional self.top renders partial top/bottom rows.
        # Its layer-local rect is kept so a mouse event maps to a (line, col).
        self._body_rect = (pad_x, head_h, iw, body_h)
        ctx.draw_child(self._body, pad_x, head_h, iw, body_h)

        # Vertical scrollbar, at the content's right edge (inset by the l/r pad).
        total_rows = self._total_rows()
        if total_rows > self._view_h:
            ratio = min(1.0, body_h / total_rows)
            denom = total_rows - self._view_h
            sbpos = self.top / denom if denom > 0 else 0.0
            ctx.draw_scrollbar(wu - pad_x - 1, head_h, body_h,
                               max(0.0, min(1.0, sbpos)), ratio)

        # Horizontal scrollbar, in the row between the content and the footer.
        if show_hbar:
            draw_hscrollbar(ctx, pad_x + self._content_x, hbar_y, content_wf,
                            self.left, content_wf, self._max_line)

        # Footer status bar — full-width 'status' surface reaching the bottom edge,
        # its text inset by the l/r pad, matching the main window's StatusBar. Its
        # rect is captured so the ISearchBar overlay can pin exactly over it (the
        # bar covers this hint while a search is open, showing pattern + counter).
        self._footer_rect = footer_rect(ctx, fy)
        # One key per action, as every footer names them (footer_key).
        wrap_k = footer_key("toggle_wrap", _CONTEXT, "w")
        # Scroll and pan read from the live keymap like every other hint on this
        # bar: raw mode runs them as ``text_viewer.scroll_*`` actions, so a
        # rebind has to read the same here as in the help dialog (issue #382).
        # When a rich renderer exists, advertise the toggle to it (e.g. "M
        # markdown"); the bar cuts a line too long for a narrow window.
        hint = self._scroll_hint_segment()
        if self._rich is None:
            hint += self._pan_hint_segment()
        hint.append(key(wrap_k, _tr.label("hint.text_viewer.wrap"), icon="wrap_text"))
        hint += self._search_hint_segment()
        if self._rich is not None:
            hint.append(key(footer_key("toggle_view_mode", _CONTEXT, "M"),
                            self._rich.name.lower(), icon="article"))
        hint += self._encoding_hint_segment() + self._edit_hint_segment()
        hint.append(self._close_hint())
        self._hint_hits = draw_status_bar(ctx, fy, hint, pad_x=pad_x, bottom_pad=pad_y, owner=self)

    def _draw_rich(self, ctx, wu, hu, pad_x, pad_y, iw, head_h) -> None:
        """Draw the rich (formatted) body: the embedded renderer fills the area
        between the header and footer, inset by the l/r pad like the raw body, and
        scrolls itself. Only the footer chrome (toggle-back hint) is XeFM's."""
        fy = hu - footer_height(ctx) - pad_y      # footer row (surface below)
        body_h = max(1.0, fy - head_h)
        # The embedded renderer's rect, so a mouse event forwarded to it (for its
        # own text selection / link clicks) translates into its coordinate space.
        self._body_rect = (pad_x, head_h, iw, body_h)
        ctx.draw_child(self._rich_widget, pad_x, head_h, iw, body_h)
        self._footer_rect = footer_rect(ctx, fy)
        # ``↑↓`` is hardcoded here alone: rich mode forwards keys straight to the
        # embedded renderer, which scrolls on its own arrows — a rebound
        # ``text_viewer.scroll_down`` does nothing in this mode, so naming it
        # would advertise a key that does not scroll.
        hint = [key("↑↓", _tr.label("hint.text_viewer.scroll"))]
        # A renderer with its own line wrap (JsonView) gets the wrap key in its
        # hint too; Markdown reflows by itself and advertises nothing.
        if hasattr(self._rich_widget, "toggle_wrap"):
            hint.append(key(footer_key("toggle_wrap", _CONTEXT, "w"), _tr.label("hint.text_viewer.wrap"), icon="wrap_text"))
        hint += self._search_hint_segment()
        hint.append(key(footer_key("toggle_view_mode", _CONTEXT, "M"), _tr.label("hint.text_viewer.raw_text"),
                        icon="article"))
        hint += self._encoding_hint_segment() + self._edit_hint_segment()
        hint.append(self._close_hint())
        self._hint_hits = draw_status_bar(ctx, fy, hint, pad_x=pad_x, bottom_pad=pad_y, owner=self)

    def _draw_rows(self, ctx) -> None:
        """Render the visible rows into the clipped body. ``self.top``'s fractional
        part shifts every row up by ``frac``, so the first/last rows are partial
        (smooth scroll); the body's clip trims them at the content edges."""
        first = int(self.top)
        frac = self.top - first
        # Two extra rows, not one: a fractional body height (the l/r-padded viewer
        # rarely lands on a whole cell) plus the fractional scroll offset can push
        # the visible span up to two rows past the whole count, so the partial
        # bottom row is always drawn to be clipped rather than vanishing early.
        for vis in range(self._view_h + 2):
            row = first + vis
            if row >= self._total_rows():
                break
            y = vis - frac
            if self.wrap:
                line_idx, start, end = self._row_map[row]
                col0, end_col = float(start), end
                show_no = start == 0
            else:
                line_idx, col0, end_col, show_no = row, self.left, None, True
            # Content first, then the gutter — the gutter fill masks the partial
            # left column that a fractional horizontal offset bleeds leftward.
            self._draw_line(ctx, y, line_idx, col0, end_col)
            ctx.fill_rect(0, y, self._content_x, 1.0, Style(bg=self._bg))
            if show_no:
                num = str(line_idx + 1).rjust(self._gutter - 1)
                ctx.draw_text(0, y, num, Style(fg=self._muted, bg=self._bg, font=MONO))

    def _draw_line(self, ctx, y, line_idx, col0, end_col=None) -> None:
        """Draw source line ``line_idx`` showing columns [col0, col0+content_w),
        or exactly [col0, end_col) when a wrapped chunk supplies its end — a
        chunk of wide (CJK) characters spans fewer chars than ``_content_w``,
        and drawing past it would repeat the next chunk's text on this row.
        ``col0`` may be fractional: the view shifts left by its fractional part
        (``xfrac``) for smooth horizontal scroll; the gutter (drawn after) masks
        the left bleed and the clip trims the right."""
        content_x, text_fg, bg = self._content_x, self._text_fg, self._bg
        col0_int = int(col0)
        xfrac = col0 - col0_int
        # Two extra columns: a fractional visible width plus the fractional pan
        # offset can push the visible span up to two columns past the whole count,
        # so the partial right-edge column is drawn to be clipped, not dropped early.
        window_end = col0_int + self._content_w + 2 if end_col is None else end_col
        col = 0
        x_disp = 0.0  # display cols drawn so far from col0_int (CJK spans two)
        for text, fg in self.highlighted[line_idx]:
            seg_end = col + len(text)
            vis_start = max(col, col0_int)
            vis_end = min(seg_end, window_end)
            if vis_end > vis_start:
                sub = text[vis_start - col: vis_end - col]
                style_fg = _ERROR_FG if self.is_error else (fg if fg is not None else text_fg)
                # The syntax palette is tuned for a dark background, so on a dark
                # theme a real syntax color is kept exact (ink=False) and reads as
                # designed — recessive comments and all. On a light theme that same
                # palette would be unreadable, so auto-ink re-tones each token
                # (hue preserved, darkened to the light surface). The error color
                # and the uncolored fallback are always auto-inked.
                ctx.draw_text(content_x + x_disp - xfrac, y, sub,
                              Style(fg=style_fg, bg=bg, font=MONO),
                              ink=self.is_error or fg is None or _is_light(bg))
                x_disp += display_width(sub)
            col = seg_end
            if col >= window_end:
                break
        # Overlay search highlights, then the text selection, for this window.
        if self.pattern:
            self._draw_matches(ctx, y, line_idx, col0_int, xfrac, window_end, content_x, text_fg)
        self._draw_selection(ctx, y, line_idx, col0_int, xfrac, window_end, content_x, text_fg)

    def _draw_selection(self, ctx, y, line_idx, col0_int, xfrac, window_end, content_x, text_fg) -> None:
        """Overlay the selection highlight on this display row's visible column
        window: the selected span of ``line_idx`` clipped to [col0_int,
        window_end), repainted over the theme's text-selection background (like
        :meth:`_draw_matches`, so a styled token flattens to a legible fg under
        the tint). The modal viewer is the active layer, so the active-selection
        color is used unconditionally."""
        r = self._sel.range()
        if r is None:
            return
        (l0, c0), (l1, c1) = r
        if not l0 <= line_idx <= l1:
            return
        line = self.lines[line_idx]
        # An intermediate line of a multi-line selection is selected end to end;
        # the first/last line only from/through the caret column.
        sel_start = c0 if line_idx == l0 else 0
        sel_end = c1 if line_idx == l1 else len(line)
        vis_start = max(sel_start, col0_int)
        vis_end = min(sel_end, window_end)
        if vis_end <= vis_start:
            return
        theme = ctx.theme
        sel_bg = theme.text_selection_bg if theme is not None else (38, 79, 120)
        sub = line[vis_start:vis_end]
        sx = content_x + span_x(line, col0_int, vis_start) - xfrac
        if getattr(ctx, "surface_opacity", 1.0) < 1.0:
            # Over a scene the selection is a mark with its own opacity floor.
            ctx.fill_rect(sx, y, ctx.measure_text(sub, Style(font=MONO)), 1.0,
                          Style(bg=sel_bg), opacity=_MATCH_MARK_OPACITY)
        ctx.draw_text(sx, y, sub, Style(fg=text_fg, bg=sel_bg, font=MONO))

    def _draw_matches(self, ctx, y, line_idx, col0_int, xfrac, window_end, content_x, text_fg) -> None:
        pat = self.pattern.lower()
        if not pat:
            return
        line = self.lines[line_idx]
        plain = line.lower()
        is_current = self.match_pos >= 0 and self.matches[self.match_pos] == line_idx
        # Literal occurrences, then Migemo hits (#302). The Migemo regex finds
        # the typed pattern too, so spans can overlap — repainting the same
        # cells with the same tint is harmless.
        spans = []
        start = 0
        while True:
            hit = plain.find(pat, start)
            if hit < 0:
                break
            spans.append((hit, hit + len(pat)))
            start = hit + len(pat)
        migemo_spans = migemo_search.find_spans(self.pattern, line)
        if migemo_spans:
            spans.extend(migemo_spans)
        for s, e in spans:
            vis_start = max(s, col0_int)
            vis_end = min(e, window_end)
            if vis_end <= vis_start:
                continue
            sub = line[vis_start:vis_end]
            translucent = getattr(ctx, "surface_opacity", 1.0) < 1.0
            hl_bg = _match_bg(self._bg, is_current, translucent)
            hx = content_x + span_x(line, col0_int, vis_start) - xfrac
            if translucent:
                # A mark over the scene: filled at its own opacity floor, the
                # glyphs drawn over the fill (not painted again, see DrawContext).
                ctx.fill_rect(hx, y, ctx.measure_text(sub, Style(font=MONO)), 1.0,
                              Style(bg=hl_bg), opacity=_MATCH_MARK_OPACITY)
            ctx.draw_text(hx, y, sub, Style(fg=text_fg, bg=hl_bg, font=MONO))

    # --- events --------------------------------------------------------------

    def _close(self) -> None:
        self._edge_scroll.stop()  # a mid-drag close leaves no timer behind
        panel = self._panel
        if panel is not None and panel.has_layer(self):
            close_viewer(panel, self, lambda: panel.remove_layer(self))

    def _ensure_rich_widget(self) -> bool:
        """Build (once) and cache this file's rich renderer widget on the viewer's
        current content surface, returning whether a rich widget is available.
        ``False`` when the type has no renderer or the source can't be read as
        text — the caller then stays in (or falls back to) raw text mode. Uses the
        content colors captured by the last :meth:`draw`, so the rendered document
        sits on the same surface as the raw view."""
        if self._rich is None:
            return False
        if self._rich_widget is not None:
            return True
        source = (self._document.markdown if self._document is not None
                  else _read_source(self.path, self.forced_encoding))
        if source is None:
            logger.warning(f"Cannot render {self.path.name}: unreadable as text")
            return False
        style = Style(fg=self._text_fg or (212, 212, 212), bg=self._bg)
        # The file's own directory anchors a document's relative resources
        # (Markdown image paths) — only meaningful on the local filesystem; a
        # remote file (s3://, scp://) renders without one.
        base_dir = None if self.path.is_remote() else str(self.path.parent)
        # A renderer may reject malformed input (an unparseable .json / .csv). Keep
        # the viewer in raw text mode on failure rather than letting the toggle
        # crash — raw still renders the file fine (pygments-highlighted).
        try:
            self._rich_widget = self._rich.build(source, style=style, base_dir=base_dir)
        except Exception as e:
            logger.warning(f"Cannot render {self.path.name} as {self._rich.name}: {e}")
            return False
        # Rich renderers own their search; hand them the Migemo matcher so
        # rich-mode isearch finds Japanese from romaji the way raw mode does
        # (#302). On a PuiKit predating the hook the attribute is never read.
        self._rich_widget.search_matcher = migemo_search.find_spans
        return True

    def _view_mode_state_key(self) -> str | None:
        """State-manager key for this file type's remembered view mode, or
        ``None`` when persistence doesn't apply — no state manager, or a type with
        no rich renderer (nothing to remember)."""
        if self._state_manager is None or self._rich is None:
            return None
        return _VIEW_MODE_STATE_PREFIX + self.path.suffix.lower()

    def _remembered_view_mode(self) -> str:
        """The persisted view mode ("rich" | "text") for this file's type,
        defaulting to raw "text" when nothing is stored or persistence doesn't
        apply. Read once at construction to pick the opening mode (issue #217)."""
        key = self._view_mode_state_key()
        # An extracted document opens rendered the first time: its structure
        # is the point, and its raw text is one key away.
        default = "rich" if self._document is not None and self._rich is not None else "text"
        if key is None:
            return default
        stored = self._state_manager.get_state(key)
        if stored is None:
            return default
        return "rich" if stored == "rich" else "text"

    def _remember_view_mode(self) -> None:
        """Persist the current view mode for this file's type, so files of the
        same type reopen the same way (issue #217)."""
        key = self._view_mode_state_key()
        if key is not None:
            self._state_manager.set_state(key, self.mode)

    def _toggle_view_mode(self) -> None:
        """Switch between the raw text view and this file type's rich renderer
        (the ``toggle_view_mode`` action) and remember the choice for the type, so
        same-type files reopen the same way (issue #217). A no-op for a type with
        no registered renderer. The rich widget is built once, from the file
        source, and cached — so each mode keeps its own scroll position across
        toggles. If the source can't be read as text, the switch is refused, the
        viewer stays raw, and nothing is persisted."""
        if self._rich is None:
            return
        if self.mode == "rich":
            self.mode = "text"
        elif self._ensure_rich_widget():
            self.mode = "rich"
        else:
            return  # unreadable as text; stay raw, don't persist
        self._remember_view_mode()

    #: The keys the footer names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.MOUSE_SCROLL:
            # Rich mode: the embedded renderer owns scrolling (its own offset).
            if self.mode == "rich" and self._rich_widget is not None:
                self._rich_widget.handle_event(event)
                return True
            uy = event.hints.get("scroll_units")
            self.top -= float(uy) if uy is not None else float(event.scroll)
            ux = event.hints.get("scroll_units_x")  # precise horizontal swipe
            if ux is not None and not self.wrap:
                self.left -= float(ux)
            self._clamp()
            return True
        # Mouse press / drag / release / click drive text selection. In rich mode
        # they are forwarded to the embedded renderer (its own selection + link
        # clicks); in raw mode this viewer owns the (line, col) selection.
        if event.type in (EventType.MOUSE_DOWN, EventType.MOUSE_UP,
                          EventType.MOUSE_DRAG, EventType.MOUSE_CLICK):
            if self.mode == "rich" and self._rich_widget is not None:
                self._forward_mouse_to_rich(event)
            else:
                self._selection_mouse(event)
            return True
        if event.type is not EventType.KEY:
            return True  # modal: swallow other non-key events
        # Bindings of more than one key ('g g', #587) are answered first; a key
        # that begins none goes to the single-key lookup below.
        outcome, sequence_action = self._sequence().feed(event)
        if outcome == key_sequence.WAIT:
            return True
        if outcome == key_sequence.ACT:
            return self._act(sequence_action, event)
        if sequence_action is not None:
            self._act(sequence_action, None)
        # Every key this viewer understands is a named action in the
        # ``text_viewer`` context (xefm.actions), so all of them — the scroll
        # keys included, which used to be hardcoded here — honour the user's
        # KEY_BINDINGS. Resolving *in context* is also what lets the wrap toggle
        # keep sharing ``W`` with the file manager's ``compare_selection``: the
        # other context's actions are not in this table at all. Esc is the
        # universal modal dismiss and stays hardcoded. While a search is open the
        # ISearchBar is the top layer and receives keys, so this isn't reached.
        return self._act(find_action_for_event(event, context=_CONTEXT), event)

    #: The command palette's view of this surface (#900): its action context,
    #: the actions it can run by name, and running one without a key - so the
    #: palette opened over it offers what this surface does first.
    palette_context = _CONTEXT

    def palette_actions(self) -> set:
        # Everything _act runs: the mode-free table and the movement actions
        # (raw handlers; the rich renderer takes the same names, _RICH_KEYS).
        return {*self._mode_free(), *self._raw_handlers()}

    def run_action(self, name: str) -> bool:
        return self._act(name, None)

    def _sequence(self) -> key_sequence.KeySequencer:
        """This viewer's key-sequence state, built on first use (the panel it
        schedules its timeout on is only known once the viewer is shown)."""
        if self._key_sequence is None:
            def timed_out(action: str) -> None:
                self._act(action, None)
                if self._panel is not None:
                    self._panel.render()

            self._key_sequence = key_sequence.KeySequencer(
                config_manager.get_key_bindings, _CONTEXT,
                timeout=lambda: getattr(get_config(), "KEY_SEQUENCE_TIMEOUT",
                                        key_sequence.DEFAULT_TIMEOUT),
                call_later=lambda secs, fn: self._panel.call_later(secs, fn),
                on_timeout=timed_out)
        return self._key_sequence

    #: The key the rich renderer understands for each navigation action, so a
    #: rebound key ('j', or a sequence like 'g g') still moves it: the renderer
    #: reads keys, not this viewer's action names.
    _RICH_KEYS = {
        "text_viewer.scroll_down": "down", "text_viewer.scroll_up": "up",
        "text_viewer.page_down": "pagedown", "text_viewer.page_up": "pageup",
        "text_viewer.scroll_top": "home", "text_viewer.scroll_bottom": "end",
        "text_viewer.scroll_left": "left", "text_viewer.scroll_right": "right",
    }

    def _act(self, action: str | None, event: Event | None) -> bool:
        """Run ``action`` — resolved from ``event``, or completed by a key
        sequence (``event`` is then its last key, or None when a timeout ran
        it)."""
        key = event.key if event is not None else None
        if event is not None and event.means("escape"):
            self._close()
            return True
        # The actions that mean the same in raw and rich mode (_mode_free):
        # run before the rich renderer would swallow the key.
        handler = self._mode_free().get(action)
        if handler is not None:
            handler()
            return True
        # Rich mode: the embedded renderer owns navigation (arrows / page / home /
        # end / in-document link jumps); forward and let it repaint. A renderer
        # with its own line wrap (JsonView) takes the wrap binding;
        # the others (Markdown reflows by itself) just see the key as before.
        if self.mode == "rich" and self._rich_widget is not None:
            if action == "toggle_wrap" and hasattr(self._rich_widget, "toggle_wrap"):
                self._rich_widget.toggle_wrap()
                return True
            if action in self._RICH_KEYS:
                event = Event(type=EventType.KEY, key=self._RICH_KEYS[action])
            if event is not None:
                self._rich_widget.handle_event(event)
            return True
        # From here on it is raw text mode. Cmd/Ctrl+C copies the selected text
        # (plain, the raw source); Cmd/Ctrl+A selects the whole document.
        if event is not None and event.modifiers & {"ctrl", "cmd"} and key in ("c", "a"):
            if key == "c":
                self._copy_selection()
            else:
                self._sel.select_all(self.lines)
            return True
        handler = self._raw_handlers().get(action)
        if handler is not None:
            handler()
        self._clamp()
        return True

    def _mode_free(self) -> dict:
        """The actions that apply in raw and rich mode alike, by name - the one
        list of what this viewer does besides moving through the text, read by
        the key dispatch and the command palette both (#900).

        Quit, help and the view-mode toggle; incremental search, whose bar this
        viewer drives in either mode (the rich renderer delegates its match
        set); the encoding picker, which re-decodes the raw lines and the rich
        source alike; editing, which hands the file to the app's editor
        machinery and re-reads it (see _edit_file); and the app-wide actions
        any surface may run (xefm.surface_actions)."""
        table = {
            "quit": self._close,
            "help": self._show_help,
            "isearch": self._enter_search,
            "text_viewer.search_next": lambda: self._enter_search(1),
            "text_viewer.search_prev": lambda: self._enter_search(-1),
            "change_encoding": self._change_encoding,
        }
        if self._rich is not None:
            table["toggle_view_mode"] = self._toggle_view_mode
        if self._on_edit is not None:
            table["edit_file"] = table["edit_files"] = self._edit_file
        table.update(surface_actions.handlers())
        return table

    def _raw_handlers(self) -> dict:
        """Raw-text-mode actions, by name. Horizontal scrolling is inert while
        wrapping is on — there is nothing off-screen to the side — which is why
        those two consult ``self.wrap`` rather than being left out of the table."""
        if self._handlers is None:
            self._handlers = {
                "toggle_wrap": self._toggle_wrap,
                "text_viewer.scroll_down": lambda: self._scroll(1),
                "text_viewer.scroll_up": lambda: self._scroll(-1),
                "text_viewer.page_down": lambda: self._scroll(self._view_h),
                "text_viewer.page_up": lambda: self._scroll(-self._view_h),
                "text_viewer.scroll_top": lambda: setattr(self, "top", 0.0),
                "text_viewer.scroll_bottom": self._scroll_bottom,
                "text_viewer.scroll_right": lambda: self._pan(4),
                "text_viewer.scroll_left": lambda: self._pan(-4),
            }
        return self._handlers

    def _toggle_wrap(self) -> None:
        self.wrap = not self.wrap
        self.left = 0.0
        self._wrap_w = -1

    def _scroll(self, rows: float) -> None:
        self.top += rows

    def _scroll_bottom(self) -> None:
        self.top = float(max(0, self._total_rows() - self._view_h))

    def _pan(self, cells: float) -> None:
        if not self.wrap:
            self.left = max(0.0, self.left + cells)

    # --- text selection (raw mode) / mouse forwarding (rich mode) -------------

    def _in_body(self, ex: float, ey: float) -> bool:
        """Whether layer-local ``(ex, ey)`` falls within the scrolling body — so a
        press that lands on the header / footer / a scrollbar starts no selection."""
        if self._body_rect is None:
            return False
        bx, by, bw, bh = self._body_rect
        return bx <= ex < bx + bw and by <= ey < by + bh

    def _pos_at(self, ex: float, ey: float) -> tuple[int, int]:
        """Layer-local ``(ex, ey)`` to a ``(line, col)`` selection position, via
        the body rect and the current vertical (``top``) / horizontal (``left``)
        scroll. The x maps through the glyphs' display-width advance (a CJK
        character spans two cells — see :func:`col_at_cells`), rounded to the
        nearest character boundary and clamped to the line."""
        if self._body_rect is None or not self.lines:
            return (0, 0)
        bx0, by0, _, _ = self._body_rect
        by = max(0.0, ey - by0)
        disp = int(self.top + by)
        disp = max(0, min(disp, max(0, self._total_rows() - 1)))
        if self.wrap and self._row_map:
            line_idx, start, _ = self._row_map[disp]
            col_off = float(start)
        else:
            line_idx = disp
            col_off = self.left
        line_idx = max(0, min(line_idx, len(self.lines) - 1))
        line = self.lines[line_idx]
        # Cells right of the first drawn glyph: the window starts at character
        # int(col_off), shifted left by the fractional pan (xfrac cells).
        cells = ex - bx0 - self._content_x + (col_off - int(col_off))
        return (line_idx, col_at_cells(line, int(col_off), cells))

    def _selection_mouse(self, event: Event) -> None:
        """Raw-mode selection from a press / drag / release (a click is inert —
        there are no links in raw text). A press outside the body clears the
        selection; inside, it seeds/extends per the multi-click gesture."""
        ex, ey = event.x, event.y
        if event.type is EventType.MOUSE_CLICK:
            return
        if event.type is EventType.MOUSE_UP:
            self._sel.release()
            self._edge_scroll.stop()
            return
        if ex is None or ey is None:
            return
        if event.type is EventType.MOUSE_DOWN:
            if self._in_body(ex, ey):
                self._sel.press(self._pos_at(ex, ey), self.lines, "shift" in event.modifiers)
            else:
                self._sel.clear()
        elif event.type is EventType.MOUSE_DRAG:
            if not self._sel.pressed:
                return
            y = self._pointer_y(event)
            self._sel.drag(self._drag_pos(ex, y), self.lines)
            # Held past an edge, the drag also scrolls: without it the selection
            # could never grow beyond the rows already on screen.
            self._update_edge_scroll(ex, y)

    def _pointer_y(self, event: Event) -> float:
        """The drag's true vertical position. The Panel pins a gesture dragged
        out of the window onto the nearest edge and keeps the pre-clamp
        coordinate in a hint, so how far outside the pointer is survives the
        routing (see ``Event.hints``)."""
        y = event.hints.get("pointer_y")
        return float(y if y is not None else (event.y or 0.0))

    def _drag_pos(self, ex: float, ey: float) -> tuple[int, int]:
        """Where a drag endpoint lands, with the pointer first pulled back into
        the visible band: a drag past an edge selects *to* the edge row and lets
        the auto-scroll bring further lines into view. Past an edge the row goes
        whole — the start of the top row, the end of the bottom one — because a
        pointer beyond a row is past it in reading order, as in an editor."""
        if self._body_rect is None or not self.lines:
            return self._pos_at(ex, ey)
        _, by0, _, bh = self._body_rect
        if by0 <= ey <= by0 + bh:
            return self._pos_at(ex, ey)
        if ey < by0:
            return (self._pos_at(ex, by0)[0], 0)
        line = self._pos_at(ex, max(by0, by0 + bh - 1e-3))[0]
        return (line, len(self.lines[line]))

    def _update_edge_scroll(self, ex: float, ey: float) -> None:
        """Arm, re-aim or stop the auto-scroll from where this drag now sits."""
        if self._body_rect is None:
            return
        _, by0, _, bh = self._body_rect
        if ey < by0:
            direction, overshoot = -1, by0 - ey
        elif ey > by0 + bh:
            direction, overshoot = 1, ey - (by0 + bh)
        else:
            direction, overshoot = 0, 0.0
        self._drag_x = ex
        self._edge_dir = direction
        self._edge_scroll.update(self._panel, direction, overshoot)

    def _edge_scroll_step(self, rows: float) -> bool:
        """One auto-scroll step of ``rows`` display rows (fractional, signed),
        taking the selection's moving end with it so the newly revealed lines
        join the selection. False once the view is against that end and no
        longer moves, which retires the timer."""
        before = self.top
        self.top += rows
        self._clamp()
        if self.top == before:
            return False
        if self._sel.pressed and self._body_rect is not None and self._edge_dir:
            _, by0, _, bh = self._body_rect
            ey = by0 - 1.0 if self._edge_dir < 0 else by0 + bh + 1.0
            self._sel.drag(self._drag_pos(self._drag_x, ey), self.lines)
        return True

    def _forward_mouse_to_rich(self, event: Event) -> None:
        """Forward a mouse event to the embedded rich widget in its own coords, so
        its text selection and link clicks work through this modal viewer."""
        if self._body_rect is None or self._rich_widget is None:
            return
        bx0, by0, _, _ = self._body_rect
        self._rich_widget.handle_event(event.translated(-bx0, -by0))

    def _copy_selection(self) -> None:
        """Put the raw-mode selection on the clipboard as plain text."""
        text = self._sel.text(self.lines)
        if text and self._panel is not None:
            self._panel.set_clipboard(text)

    def _change_encoding(self) -> None:
        """Open the encoding picker (the ``change_encoding`` action, issue
        #289): Auto or an explicit codec from ``Config.TEXT_ENCODINGS``,
        applied via :meth:`_apply_encoding`. The picker seeds on the choice in
        effect and its Auto row names what detection chose, so it doubles as an
        indicator."""
        if self._panel is None or self._document is not None:
            # An extracted document has no bytes to re-decode: the format
            # itself says how its text is encoded.
            return
        names = picker_encodings(getattr(get_config(), "TEXT_ENCODINGS", None))
        detected = (self.encoding or None) if self.forced_encoding is None else None
        show_choice_dialog(
            self._panel, _tr.title("dlg.change_encoding.title"), _encoding_rows(names, detected),
            current=self.forced_encoding if self.forced_encoding is not None
            else AUTO_ENCODING,
            on_result=self._apply_encoding, z=self._child_z)

    def _apply_encoding(self, choice: str | None) -> None:
        """The picker's result: ``None`` = cancelled (keep everything),
        ``AUTO_ENCODING`` = return to detection, else the codec name to force."""
        if choice is None:
            return
        forced = None if choice == AUTO_ENCODING else choice
        if forced == self.forced_encoding:
            return
        self.forced_encoding = forced
        self._reload_text()

    def _reload_text(self) -> None:
        """Re-read the file (honouring the encoding override) and rebuild
        everything derived from its text — after an encoding change or an
        editor run. The scroll position is kept (clamped); the selection and
        search chrome are dropped — their line/column coordinates described
        the old text; the cached rich widget is discarded so a rendered view
        rebuilds from the re-read source on its next draw."""
        if self._document is not None:
            from xefm.document_text import extract
            self._load_document(extract(self.path))
        else:
            self.lines, self.is_error, self.encoding = _read_lines(self.path,
                                                                   self.forced_encoding)
            self._reset_highlight()
        self._max_line = max((len(line) for line in self.lines), default=0)
        self._wrap_w = -1  # the wrap layout cache derives from the old lines
        self._sel.clear()
        self._clear_search()
        self._rich_widget = None
        self._clamp()
        self._render()

    def _edit_hint_segment(self) -> list:
        """The footer's ``edit`` part, or none for a viewer constructed
        without editor machinery."""
        if self._on_edit is None:
            return []
        return [key(footer_key("edit_files", _CONTEXT, "E"), _tr.label("hint.text_viewer.edit"), icon="edit")]

    def _search_hint_segment(self) -> list:
        """The footer's ``search`` part - none where ``isearch`` is unbound,
        under a preset that types ahead (#737)."""
        return search_hint(_CONTEXT)

    def _encoding_hint_segment(self) -> list:
        """The footer's ``encoding`` part - none for a document read through
        a converter, which has no encoding to change."""
        if self._document is not None:
            return []
        return [key(footer_key("change_encoding", _CONTEXT, "Shift-E"), _tr.label("hint.text_viewer.encoding"),
                    icon="translate")]

    def _close_hint(self):
        """The footer's close part: the ``quit`` key and Esc, each its own."""
        return key(f"{footer_key('quit', _CONTEXT, 'q')}/Esc", _tr.label("hint.text_viewer.close"), icon="close")

    def _scroll_hint_segment(self) -> list:
        """The footer's vertical-scroll part, named from the live bindings;
        none when neither scroll key is bound."""
        return footer_pair_hint("text_viewer.scroll_up", "text_viewer.scroll_down", _CONTEXT,
                                _tr.label("hint.text_viewer.scroll"),
                                ("arrow_upward", "arrow_downward"))

    def _pan_hint_segment(self) -> list:
        """The footer's horizontal-scroll part, likewise. Shown in raw mode only
        (the wrapped body has nothing off-screen to the side, but the keys stay
        live for the moment wrap is toggled off)."""
        return footer_pair_hint("text_viewer.scroll_left", "text_viewer.scroll_right", _CONTEXT,
                                _tr.label("hint.text_viewer.pan"),
                                ("arrow_back", "arrow_forward"))

    def _edit_file(self) -> None:
        """Hand the viewed file to the app's editor machinery (the
        ``edit_file`` action — same key as the file list's), then re-read it so
        a terminal editor's changes show the moment it returns. An editor that
        returns before it is done - one run in the desktop app's console - calls
        ``on_done`` when it is, and the viewer re-reads again then."""
        try:
            if _accepts_on_done(self._on_edit):
                self._on_edit(self.path, on_done=lambda code: self._reload_text())
            else:
                self._on_edit(self.path)
        except Exception as e:
            logger.error(f"Editor launch failed for {self.path.name}: {e}")
        self._reload_text()

    def _show_help(self) -> None:
        if self._panel is None:
            return
        rows = [
            (_pair("text_viewer.scroll_up", "text_viewer.scroll_down"), _tr.label("viewer_help.text.scroll_line")),
            (_pair("text_viewer.page_up", "text_viewer.page_down"), _tr.label("viewer_help.text.scroll_page")),
            (_pair("text_viewer.scroll_top", "text_viewer.scroll_bottom"), _tr.label("viewer_help.text.top_bottom")),
            (_pair("text_viewer.scroll_left", "text_viewer.scroll_right"),
             _tr.label("viewer_help.text.scroll_horizontally_no_wrap")),
            (_label("toggle_wrap", "w"), _tr.label("viewer_help.text.toggle_line_wrap")),
            *_search_help_rows(_CONTEXT),
            (_label("change_encoding", "Shift-E"), _tr.label("viewer_help.text.change_text_encoding")),
        ]
        if self._on_edit is not None:
            rows.append((_label("edit_files", "E"),
                         _tr.label("viewer_help.text.edit_in_the_configured_editor")))
        # Only offer the view-mode toggle for a file type that has a rich renderer.
        if self._rich is not None:
            rows.append((_label("toggle_view_mode", "M"),
                         f"toggle {self._rich.name} / raw text"))
        rows += [
            (_label("help", "F1"), _tr.label("viewer_help.text.this_help")),
            (_label("quit", "q") + " / Esc", _tr.label("viewer_help.text.close")),
        ]
        show_markdown(self._panel, keys_markdown(rows),
                      title=_tr.title("dlg.show_help.title"), z=self._child_z)


def _accepts_on_done(fn) -> bool:
    """Whether an ``on_edit`` callback takes ``on_done`` (the app's does; a
    plain one-argument callback, as tests and older callers pass, does not)."""
    import inspect
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return "on_done" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def show_text_viewer(panel: Any, path, z: int = VIEWER_Z, state_manager=None,
                     on_edit=None, document=None) -> TextViewer:
    """Push a full-window modal :class:`TextViewer` over ``panel``. The ``reflow``
    callback re-derives the layer rect from the live window size each render, so
    the viewer follows terminal / window resizes. When a ``state_manager`` is
    given, the last view mode chosen for each file type is remembered through it,
    so e.g. Markdown files reopen rendered once you've toggled one (issue #217);
    without one the viewer just opens raw and persists nothing. ``on_edit`` is
    the app's editor launcher (called with the viewed path on the ``edit_file``
    binding); without one the viewer offers no edit action."""
    viewer = TextViewer(path, syntax=_syntax_palette(panel),
                        state_manager=state_manager, on_edit=on_edit,
                        document=document)
    sw, sh = panel_size(panel)
    viewer._panel = panel
    viewer._child_z = z + 10  # help overlay stacks above the viewer's own layer
    panel.push_layer(viewer, z=z, hints=viewer_layer_hints(sw, sh),
                     reflow=lambda sw, sh: Rect(0, 0, sw, sh))
    animate_viewer_open(panel, viewer)
    return viewer
