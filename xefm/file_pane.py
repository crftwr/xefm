"""FilePane — a single directory pane for the PuiKit port of XeFM.

A thin PuiKit view over a ``pane_data`` dict (the same model
``xefm.pane_manager.PaneManager`` builds and ``xefm.file_list_manager`` populates),
so the storage-agnostic business logic is reused unchanged. The controller owns
the keymap and mutates ``pane_data['focused_index']``; this widget owns the
*rendering and pointer interaction* — and deliberately matches ``ListView``'s
quality there:

- **Virtualized**: only the visible window of rows is drawn, however long the
  directory.
- **Smooth scroll**: ``offset`` is a float in base units; a trackpad/precise
  wheel carries a sub-unit ``scroll_units`` delta, so GUI scrolling is
  pixel-granular (the first row slides partly off the top, clipped). Whole-unit
  backends only deliver whole deltas, so the TUI stays grid-aligned.
- **Mouse**: click selects a row (and activates the pane — a click on the empty
  space below the last row activates it too, without moving the cursor);
  wheel/trackpad scroll moves the viewport without moving the cursor — the pane
  *under the pointer* scrolls.
- **Scrollbar**: shown when the list outgrows the pane, flush to the right edge
  at fractional width.
- **Measured fitting**: names are elided by ``ctx.measure_text`` so a
  proportional GUI font and the TUI grid both render correctly.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Any, Callable

from puikit.widgets import MultiClickTracker
from puikit.backend import Style, TextAttribute, TRANSPARENT
from puikit.color import (LC_BODY, LC_LARGE, LC_MIN_NONTEXT, apca_lc, ensure_text_headroom,
                          legible_ink, oklab_distance, oklab_to_rgb, rgb_to_oklab)
from puikit.event import Event, EventType

#: A touch screen's long press (PuiKit 1.50); None before it.
_CONTEXT_MENU = getattr(EventType, "CONTEXT_MENU", None)
from puikit.font import Font
from puikit.text import elide
from puikit.widgets.base import Widget

from xefm import attributes
from xefm import layouts
from xefm import tags as tags_mod
from xefm import name_key
from xefm import screen_edge
from xefm.dialog_geometry import tap_pitch
from xefm.dir_scan import is_hidden_path
from xefm.i18n import core as _tr

#: Size and date are numeric columns: pin them to a fixed-advance face so digits
#: line up in their right-aligned columns. (Names keep the Panel's default
#: proportional UI font on GUI; on TUI everything is the one grid font anyway.)
MONO = Font(monospace=True)
_MONO_STYLE = Style(font=MONO)
# The most widths FilePane keeps between frames for each of its two fonts
# (see FilePane._row_measures); past it the memo starts over.
_WIDTH_MEMO_MAX = 8192

#: Gap (base units) between adjacent columns (name|size, size|date).
COL_GAP = 1
#: Smallest name column we'll allow before dropping a column with a priority
#: on a narrow pane — the default layout's date goes first.
MIN_NAME_W = 12
#: Left/right gutter (base units) reserved on a **grid** (TUI) for the cursor
#: cue's own two columns — the ``[`` ``]`` brackets where those are the cue, and
#: the cells that carry the rule out to the row's ends where it is (both drawn by
#: ``_draw_cursor``). Reserved whichever spelling the terminal gets, so a pane's
#: columns land in the same places on every terminal. GUI reserves neither (its
#: cursor is a drawn outline rectangle), so names sit flush against the pane edge
#: there.
GUTTER_W = 1
BRACKET_W = 1
#: Incremental-search match highlight: a wash behind every row matching the live
#: isearch pattern. Its base hue is the theme's **secondary accent**
#: (``theme.accent2``, or a theme's ``extras['isearch_match']`` override) blended
#: into the pane background by ``MATCH_TINT`` — kept distinct from the selection
#: fill (which is the *primary* accent) and drawn *under* it / the cursor cue.
#: Derived from the pane background so it tracks the theme: a dark wash on a dark
#: theme, a pale one on a light one.
MATCH_TINT = 0.28
#: File-type name foregrounds when a theme names no ``file_types`` palette (its
#: ``extras['file_types']`` sub-dict of ``directory`` / ``file`` / ``link``, the
#: same shape as the ``syntax`` palette). ``directory`` defaults to a soft yellow
#: ``link`` to a cyan (the ls convention); ``file`` to the
#: theme's own ``theme.text``. A theme (or a user's ``config.py`` ``THEMES``)
#: overrides any of them per palette; the legacy flat ``extras['directory']`` is
#: still honored as a shorthand for ``file_types['directory']``.
DIRECTORY_FG_DEFAULT = (204, 204, 120)
LINK_FG_DEFAULT = (86, 194, 214)
#: How far a **hidden** entry's name is washed toward the pane background, when
#: the theme leaves ``file_types['hidden']`` unset. Hidden is orthogonal to type
#: — a hidden directory is still a directory — so it is spent on the one channel
#: that composes with a type color instead of replacing it, the way Explorer
#: ghosts a hidden icon rather than recoloring it. That also keeps the palette
#: from needing a second entry per type.
#:
#: It earns its keep mainly on Windows, where hidden is a file attribute rather
#: than a leading dot (issue #284): with hidden files shown, nothing in the name
#: tells the two apart, while a dotfile announces itself (issue #354).
#:
#: A theme overrides it through ``file_types['hidden']`` in either spelling:
#:
#:   ``0.55`` / ``False``  — a different wash, or none at all
#:   ``(r, g, b)``         — one flat color for every hidden entry, type and all.
#:                           The escape hatch for a monochrome theme, which has
#:                           no second hue to spend and would rather say "hidden
#:                           is this dimmer green" outright.
#:
#: Washing toward the background is what makes it read as hidden rather than as
#: a second palette: it takes the name's lightness *and* its chroma down
#: together, which is what the eye knows as faded. Keeping the chroma and only
#: darkening — which an earlier cut did, to survive a legibility lift that
#: ``_draw_row`` now opts out of — leaves a deeper, more vivid color, and vivid
#: reads as prominent. It made the hidden rows the loud ones. The wash is
#: perceptual (``_mix_oklab``) for the same reason: an sRGB blend toward a dark
#: background leaves more color standing than the eye expects of a fade.
HIDDEN_DIM = 0.40
#: The one thing the wash above may not do: vanish. A hidden name is floored
#: here, where a visible one is floored as body text (``LC_BODY``, Lc 75) — a
#: backstop, not a design level. Names and directories land clear of it (Lc
#: 34–41 across the built-ins); it catches the symlink colors, which are mid-
#: luminance aquas and cyans that cross the line under a full wash, mostly by a
#: point or so, and the two palettes whose own ink starts close to their
#: background (Solarized's cream, Solarized Light's aqua, both around Lc 22).
#: The lift that rescues them costs some chroma, which is the price of the
#: guarantee and is why it is set as low as it is.
#:
#: Well below the APCA minimum for body text, deliberately: these are entries the
#: user turned on and can turn off, de-emphasized on purpose the way a disabled
#: control is. Lc 30 is APCA's floor for incidental text — enough to find a name,
#: not enough to read a column of them, which is the right bargain here.
HIDDEN_LC = 30.0
#: Cursor-position cue color for the **focused** pane when a theme names no
#: ``cursor`` palette (its ``extras['cursor']`` sub-dict of ``active`` /
#: ``inactive``, the same shape as the ``file_types`` palette). It colors the
#: GUI's outline rectangle and, on a grid, both the ``[`` ``]`` brackets and the
#: rule under the cursor row — a distinct **red**, orthogonal to the selection
#: fill so the two never read as the same channel. A theme (or a user's
#: ``config.py`` ``THEMES``) overrides it — e.g. a monochrome theme recolors the
#: cue into its own hue instead of an off-palette red.
CURSOR_ACTIVE = (231, 76, 76)
#: The **resting** pane's cue has no constant: it is derived, colorless, from the
#: theme itself — see ``FilePane._cursor_fg``. A theme that wants its own names
#: ``inactive`` in the palette above.
#: Legibility floor for that derived cue against the pane background. It is a
#: rule and two brackets, not text, so the decorative floor is the right one:
#: enough to find the resting cursor, not enough to compete with the focused
#: pane's colored cue (LC_LARGE lands it around 180 gray, which does compete).
CURSOR_RESTING_LC = LC_MIN_NONTEXT
#: How far (OKLab ΔE) that derived gray keeps from the theme's text color. The
#: cue frames a row of text; in the text's own color it frames nothing — on
#: Solarized the gray matched the cyan-gray file names to ΔE 0.02 (#846).
CURSOR_TEXT_DE = 0.10
#: Floor for any cursor cue against a filled row it sits on (a selection, an
#: i-search match): the cue's color is kept, lifted only where the fill would
#: swallow it — black on Segment LCD's dark selection, red on Monokai's green.
CURSOR_ON_FILL_LC = LC_MIN_NONTEXT
#: Corner brackets framing the **active** pane's file list — the tactical-HUD
#: cue, opted into per theme via ``extras['pane_frame']`` (Sci-Fi is the only
#: built-in that does). Pure configuration: a theme names it and the frame
#: appears, so a visual-only change like this never needs app code — the point
#: the Sci-Fi work set out to prove.
#:
#: Accepted values:
#:   ``True``                       — brackets in the theme accent, default arm
#:   ``{"color": (r, g, b),         — an explicit color (defaults to the accent)
#:     "arm": 2, "thickness": 1.0}``  and leg length / stroke weight
#:
#: It marks the *focused* pane, so it is the louder half of a focus pair whose
#: quiet half is ``PANE_INACTIVE_DIM`` below — never both at once on one pane.
#: GUI only: the frame lives in the pane's sub-cell margin, which a character
#: grid does not have (see the draw site for why a grid is left alone). The dim
#: below is not so limited — a color change costs no space, so it applies
#: everywhere.
PANE_FRAME_ARM = 2.0
PANE_FRAME_THICKNESS = 1.0
#: How far the **inactive** pane's rows are washed toward the pane background
#: (0 = untouched, 1 = invisible), when a theme opts into ``extras['pane_dim']``.
#: The focused pane is left at full strength and the unfocused one recedes — the
#: louder cue always marks the focused state. Kept low: this must read as "that
#: pane is resting", not as "that pane is disabled", and the unfocused pane's
#: filenames still have to be readable, since the user is often comparing the two.
PANE_INACTIVE_DIM = 0.30
#: Selection fill = the pane background blended toward the accent by this ratio
#: (a tint that reads as "selected" without being the loud accent itself): a
#: firmer blend on the active pane, subtler on the inactive one.
SELECT_MIX_ACTIVE = 0.42
SELECT_MIX_INACTIVE = 0.22
#: Least opacity a row's *mark* fill (selected, i-search match) keeps where the
#: theme makes the surfaces translucent over a background scene. At the surface
#: opacity the scene shows through the mark as much as through the pane, and a
#: selected row over a dark patch came out the color of an unselected row over a
#: bright one — Blocks' cyan selection against its cyan light leaks (#845). The
#: rest of the row still lets the scene through; only the mark stays solid.
MARK_OPACITY = 0.95
#: Fallback pane background when the context reports none (mix base for the
#: selection tint).
DEFAULT_BG = (30, 30, 38)
#: Cursor-outline corner radius (device pixels) on a GUI backend.
CURSOR_RADIUS = 3.0
#: Top/bottom inner margin (device pixels) between the pane edge and its file
#: list, so the content breathes rather than butting the surrounding frame. GUI
#: only — a character grid has no sub-cell pixels, so it collapses to zero and
#: rows stay flush to whole cells.
INNER_MARGIN = 2.0
#: Left/right content padding (base units = cells) on a GUI backend: the gap
#: between the pane edge and where a row's text/columns sit, so names don't butt
#: the frame. Zero on a grid (flush to whole cells).
CONTENT_PAD_CELLS = 0.5
#: Left/right padding (cells) of the GUI cursor outline. Smaller than
#: ``CONTENT_PAD_CELLS`` so the red rectangle reclaims part of the content margin
#: and frames the row a touch wider than the text — a little breathing room
#: between the glyphs and the stroke.
CURSOR_PAD_CELLS = 0.25
#: Device pixels the GUI cursor outline extends *beyond* the row band on each
#: side, so the red frame sits a little wider than the selection fill.
CURSOR_BLEED_PX = 1.0
#: Manhattan distance (base units) a left-press must travel before it becomes a
#: file *drag* rather than a click — enough that ordinary click jitter never
#: starts a drag session, small enough that an intentional drag begins promptly.
DRAG_THRESHOLD = 1.5


def _mix(a, b, t):
    """Linear RGB blend a→b by ``t`` (0..1)."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def selection_fill(theme, base, active=True):
    """The fill of a selected row on a pane whose background is ``base``.

    A theme may pin it (``extras['selection_fill']``: a 2-colour LCD theme,
    where the accent tint below corrects itself to invisibility) — used verbatim
    on the active pane, blended toward the pane bg on the inactive one so the
    focused pane's selection still reads louder; the row text auto-inks over it.
    Otherwise it is the accent tint, which reads as "selected"; on a light theme
    that lands mid-luminance and can't bear the row's body text, so it is nudged
    back toward the pane background just enough to clear the body floor (a no-op
    on dark themes, where the dark tint already has headroom)."""
    pinned = theme.extras.get("selection_fill")
    if pinned is not None:
        return pinned if active else _mix(base, pinned, 0.55)
    ratio = SELECT_MIX_ACTIVE if active else SELECT_MIX_INACTIVE
    return ensure_text_headroom(_mix(base, theme.accent, ratio), base, LC_BODY)


def match_fill(theme, base):
    """The fill of an i-search match row: the theme's secondary accent (or its
    ``isearch_match`` override) blended into the pane bg — a different hue from
    the selection fill."""
    return _mix(base, theme.extras.get("isearch_match") or theme.accent2, MATCH_TINT)


def _cue_on(color, fill, target=CURSOR_ON_FILL_LC):
    """``color`` as it should be drawn over ``fill``: unchanged where it already
    clears ``target`` Lc there, otherwise moved in OKLab toward the pole that
    contrasts with the fill, by the least step that clears it — so the hue stays.

    Stepped rather than bisected: a dark cue on a dark fill first loses contrast
    on its way to white, then gains it, and only the step that crosses back over
    the target is the answer."""
    if abs(apca_lc(color, fill)) >= target:
        return color
    white, black = (255, 255, 255), (0, 0, 0)
    pole = white if abs(apca_lc(white, fill)) >= abs(apca_lc(black, fill)) else black
    start, end = rgb_to_oklab(color), rgb_to_oklab(pole)
    for step in range(1, 101):
        t = step / 100
        cand = oklab_to_rgb(tuple(start[i] + (end[i] - start[i]) * t for i in range(3)))
        if abs(apca_lc(cand, fill)) >= target:
            return cand
    return pole


def _apart_from(gray, text, base, floor):
    """The neutral ``gray`` moved in lightness, the least it takes, until it is
    ``CURSOR_TEXT_DE`` from ``text`` and still ``floor`` Lc on ``base``.
    Unchanged where it already is; the farther of the two when neither way gets
    there."""
    if oklab_distance(gray, text) >= CURSOR_TEXT_DE:
        return gray
    lightness = rgb_to_oklab(gray)[0]
    best = gray
    for step in range(1, 101):
        for sign in (1, -1):
            cand = oklab_to_rgb((min(1.0, max(0.0, lightness + sign * step / 200)), 0.0, 0.0))
            if abs(apca_lc(cand, base)) < floor:
                continue
            if oklab_distance(cand, text) >= CURSOR_TEXT_DE:
                return cand
            if oklab_distance(cand, text) > oklab_distance(best, text):
                best = cand
    return best


def _neutral(color):
    """``color`` with its chroma removed: the same OKLab lightness, no hue.

    Done in OKLab rather than by averaging channels so the gray keeps the
    *perceived* lightness of what it came from — a channel average turns a
    saturated blue into a gray far darker than the blue looked."""
    lightness, _a, _b = rgb_to_oklab(color)
    return oklab_to_rgb((lightness, 0.0, 0.0))


def _mix_oklab(color, bg, amount: float):
    """``color`` blended toward ``bg`` by ``amount``, in OKLab rather than in
    sRGB — the fade a hidden entry gets.

    The difference is what is left of the color at the end. Blending gamma-
    encoded sRGB toward a dark background spends lightness fast and leaves the
    hue and much of the chroma standing, so a faded orange arrives as a *dark
    orange*: Shinagawa's directory gold, washed 40% toward its navy background,
    keeps chroma 0.079 of 0.147 and rotates 3 degrees. It reads as a different
    shade rather than as the same name, quieter — which is what was reported.

    Interpolating perceptually lands the same lightness with a quarter less
    chroma left (0.059) and the hue a further 6 degrees toward the background's.
    That is also what "40% of the way to the background" is supposed to mean:
    OKLab is the space where equal steps look equal, and the fade is a statement
    about appearance.

    Neither ends up *blue*, at 40% of anything; the question is only how much
    color survives. Note that this is not alpha compositing, which happens in
    linear light and would arrive lighter still (207, 137, 76) — a hidden entry
    is faded further than 40% transparency would fade it.
    """
    if amount <= 0.0:
        return color
    if amount >= 1.0:
        return tuple(bg)
    la, aa, ba = rgb_to_oklab(color)
    lb, ab, bb = rgb_to_oklab(bg)
    return oklab_to_rgb((la + (lb - la) * amount,
                         aa + (ab - aa) * amount,
                         ba + (bb - ba) * amount))


def _dim_ink(color, bg, amount: float):
    """``color`` washed toward ``bg`` by ``amount`` — the unfocused pane's ink.
    A zero amount returns the color untouched, so the focused pane (and every
    theme that does not opt in) goes through the exact same code path unchanged."""
    return color if amount <= 0.0 else _mix(color, bg, amount)


#: Ink for the color names a format may use — the Finder tag colors.
_TAG_RGB = tags_mod.RGB


class _Placed:
    """One column of a layout as placed for this draw (``FilePane._plan``)."""
    __slots__ = ("col", "kind", "w", "resolved", "attr", "markers", "x")

    def __init__(self, col, kind, w, resolved, attr, markers):
        self.col = col
        self.kind = kind          # "name" | "ext" | "value"
        self.w = w
        self.resolved = resolved
        self.attr = attr
        self.markers = markers    # [(Marker, Attribute, Resolved)]
        self.x = 0.0


#: The drawing calls a row makes at its y, their second argument (_BlockRow).
_ROW_DRAW_CALLS = frozenset(("fill_rect", "round_rect", "dim_rect"))


class _BlockRow:
    """The context a row draws on inside a PuiKit block (DrawContext.draw_block):
    the block's pen, with the row's y taken out of every drawing call (the pen
    measures from the block's top-left, which is the row's); everything else
    is the pen's, which is the context's."""

    def __init__(self, pen, y: float) -> None:
        self._pen = pen
        self._y = y

    def __getattr__(self, name):
        attr = getattr(self._pen, name)
        if callable(attr) and (name.startswith("draw_") or name in _ROW_DRAW_CALLS):
            def drawn(*args, **kwargs):
                return attr(args[0], args[1] - self._y, *args[2:], **kwargs)
            return drawn
        return attr


class FilePane(Widget):
    #: The active pane holds the Panel's focus (XeFMApp._sync_active), so what
    #: PuiKit aims at the focus - a gamepad stick's scroll - reaches it. Keys
    #: still go through XeFM's own keymap.
    focusable = True
    #: The room kept along a screen edge on each side, from the last draw.
    _edges = (0.0, 0.0)

    def __init__(
        self,
        pane_data: dict,
        config=None,
        on_click: Callable[[int], None] | None = None,
        on_context: Callable[[int, float, float], None] | None = None,
        on_drag: Callable[[int, Event], None] | None = None,
        on_drop: Callable[..., None] | None = None,
        on_middle: Callable[[int], None] | None = None,
        on_nav: Callable[[str], None] | None = None,
        on_drop_query: Callable[[int, list, "str | None"], str] | None = None,
        empty_notice: Callable[[str], "str | None"] | None = None,
    ):
        self.pane = pane_data
        #: XeFM Config; read for SEPARATE_EXTENSIONS / MAX_EXTENSION_LENGTH so the
        #: extension column can be split off. None disables the split.
        self.config = config
        #: Active pane (controller sets it on switch_pane / click); drives the
        #: louder cursor highlight.
        self.active = False
        #: Row indices matching the live incremental-search pattern (the
        #: controller sets this while isearch is open; empty otherwise). Matched
        #: rows get a subtle green background so every hit is visible at once.
        self.search_matches: set[int] = set()
        #: ``str`` paths on the file clipboard (#577), and whether they were cut.
        #: Their names draw in italics, a cut one also faded — Explorer's ghost,
        #: here as an aid only: the status bar is what says what is carried.
        self.clipboard_marks: frozenset = frozenset()
        self.clipboard_cut = False
        #: The app's FileClipboard, read on every draw so the marks follow the
        #: clipboard — including a newer copy made in another application.
        self.clipboard_source = None
        #: Called with ``(row index, modifiers, clicks)`` — the controller makes
        #: this pane active and moves the cursor there, and reads the modifiers
        #: (Cmd/Ctrl toggles a mark, Shift marks a range) and the click count (a
        #: plain double-click opens, #589). ``-1`` for a click that landed
        #: past the last row (the empty space below the listing, or an empty
        #: directory): the pane still becomes active, and there is no row to
        #: move to (#371).
        self.on_click = on_click
        #: Called with (row index, screen_x, screen_y) on right-click, so the
        #: controller can pop a context menu anchored at the pointer.
        self.on_context = on_context
        #: Called with (row index, drag Event) when a left-press over a row is
        #: dragged past ``DRAG_THRESHOLD`` — the controller starts a native OS
        #: file drag (``panel.begin_file_drag``) so the row (or the whole
        #: selection) can be dropped onto another app / Finder.
        self.on_drag = on_drag
        #: Called with (row index under the drop, list of dropped paths) when files
        #: are dropped onto the pane from another app (drop-IN, a FILE_DROP event).
        #: ``index`` is ``-1`` when the drop lands below the last row (target the
        #: pane's own directory — the same "no row here" answer a click gets);
        #: a directory row lets the controller target it.
        self.on_drop = on_drop
        #: Called with the row index on a middle-click.
        self.on_middle = on_middle
        #: Called with "back" / "forward" when the mouse's side button is
        #: clicked over this pane.
        self.on_nav = on_nav
        #: Asked, while files are dragged over a row, what a drop there would
        #: do ("copy" / "move" / "none"), for the cursor's badge.
        self.on_drop_query = on_drop_query
        #: Asked with the path what an empty (or unreadable) listing should
        #: say instead of "(empty)" or the error - why it is empty, when the
        #: app knows (no access to Android's shared storage, #1155).
        self.empty_notice = empty_notice
        #: Counts presses on one row into single / double clicks.
        self._clicks = MultiClickTracker()
        self._click_count = 1
        #: The scrollbar's ``(x, top, height, row count)`` from the last draw,
        #: or None when there is none; and, while its thumb is held, how far
        #: below the thumb's top the pointer grabbed it.
        self._bar: tuple[float, float, float, int] | None = None
        self._bar_grab: float | None = None
        self._press_in_bar = False
        #: Left-drag gesture state: the row a press landed on (``-1`` = none / not
        #: a file row), the press position (base units), and whether a drag session
        #: has already been kicked off, so the drag fires exactly once per gesture.
        self._press_index = -1
        self._press_xy: tuple[float, float] = (0.0, 0.0)
        self._dragging = False
        #: This pane's absolute rect, captured each draw, to map a widget-local
        #: pointer back to screen coords for ``popup_menu``.
        self._abs: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        #: A row's height in base units: one, or the least a finger taps on a
        #: touch screen (PuiKit's tap_height), with the text centred in it.
        #: ``offset`` and the viewport count rows, not units.
        self._pitch: float = 1.0
        self._text_dy: float = 0.0
        #: First visible row in base units. Whole on whole-unit backends;
        #: fractional on backends whose scroll carries sub-unit deltas (smooth).
        self.offset: float = 0.0
        self._last_cursor = -1
        #: Each row's drawing calls, by what the row shows (_draw_rows), for
        #: as long as what every row is drawn with stays the same.
        #: The last draw's column plan, records and attribute store, for
        #: ``accessible``.
        self._shown_columns: tuple = ([], {}, None)
        self._row_look: Any = None              # what a row is drawn with (draw)
        self._row_gen = 0                       # names it in the rows' block keys
        #: Top inner-margin (base units) captured each draw, so a pointer's
        #: widget-local ``y`` maps back to the right row despite the inset.
        self._margin_y = 0.0
        self._view_h = 1.0
        self._viewport_rows = 1
        #: Cached extension-column width keyed on the ``files`` list identity
        #: (refreshed/sorted/filtered lists are fresh objects) and the measure
        #: epoch, so we measure the whole pane once per listing and font
        #: rather than every frame (#897).
        self._ext_cache: tuple = (None, 0.0)
        #: ``(id(listing entries), {str(path): record})`` — see ``_records``.
        self._records_cache: tuple = (None, {})
        #: ``(key, measurements)`` — see ``_measure``.
        self._measure_cache: tuple = (None, None)
        # FilePane._row_measures's widths: (measure epoch, plain, mono), or None.
        self._widths: tuple | None = None
        #: The shortest repaint interval a drawn column asked for (a relative
        #: time goes stale), or None; the app repaints on it.
        self.refresh_interval: float | None = None

    # --- helpers -------------------------------------------------------------

    def _info(self, entry) -> dict:
        """Cached (size_str, date_str, is_dir, is_link, hidden) for an entry, or a
        stat fallback."""
        info = self.pane.get("file_info", {}).get(str(entry))
        if info is not None:
            return info
        try:
            is_dir = entry.is_dir()
        except Exception:
            is_dir = False
        try:
            is_link = entry.is_symlink()
        except Exception:
            is_link = False
        try:
            hidden = is_hidden_path(entry)
        except Exception:
            hidden = False
        return {"size_str": "<DIR>" if is_dir else "", "date_str": "",
                "is_dir": is_dir, "is_link": is_link, "hidden": hidden}

    @staticmethod
    def _type_fg(theme, is_dir: bool, is_link: bool, hidden: bool = False, base=None):
        """The raw name foreground for a file type, from the theme's ``file_types``
        palette (``extras['file_types']``: directory / file / link). A symlink wins
        over a directory so a link to a folder still reads as a link. Falls back to
        the legacy flat ``extras['directory']`` and to the module defaults; the
        returned color is passed through ``ctx.ink`` by the caller for legibility.

        A ``hidden`` entry then recedes toward the pane background ``base`` by
        ``HIDDEN_DIM`` — see that constant for why the palette has one hidden
        entry rather than one per type, and for the two spellings
        ``file_types['hidden']`` accepts."""
        ft = theme.extras.get("file_types") or {}
        if is_link:
            fg = ft.get("link") or LINK_FG_DEFAULT
        elif is_dir:
            fg = (ft.get("directory")
                  or theme.extras.get("directory")  # legacy flat shorthand
                  or DIRECTORY_FG_DEFAULT)
        else:
            fg = ft.get("file") or theme.text
        if not hidden or base is None:
            return fg
        spec = ft.get("hidden")
        if isinstance(spec, (tuple, list)):
            # A flat color replaces the type color outright: a theme that names
            # one is saying hidden matters more here than dir-vs-file does.
            return tuple(spec)
        if spec is None or spec is True:
            amount = HIDDEN_DIM
        else:
            try:
                amount = max(0.0, min(1.0, float(spec)))
            except (TypeError, ValueError):
                amount = HIDDEN_DIM
        return _mix_oklab(fg, base, amount)

    def _cursor_fg(self, theme, base=None, on=None):
        """The cursor-cue color for this pane's focus state, from the theme's
        ``cursor`` sub-palette (``extras['cursor']``: active / inactive).

        The focused pane's cue is the theme's color (or ``CURSOR_ACTIVE``). The
        resting pane's is **colorless** by default — a gray, not a dimmed version
        of the active one. A muted red beside a vivid red is one cue at two
        strengths, and on a thin rule the eye reads the hue long before it reads
        the strength, which is how the two panes came to look alike (xefm#350).
        Dropping the hue makes them categorically different: color means "you are
        working here", gray means "you are not".

        The gray is derived from the theme's own muted text, so it lands at that
        theme's quiet level rather than at some fixed value that would be shrill
        on one palette and invisible on the next, and it is floored against the
        pane background (``base``, when the caller knows it) so a theme whose
        muted ink is very dim still shows where the resting cursor sits. A theme
        — or a user's ``config.py`` — that names ``inactive`` is honored verbatim:
        the Segment LCD panel has no gray to spend, and says so. The derived gray
        also keeps clear of the theme's text color, which it would otherwise
        frame in its own shade.

        ``on`` is the fill under the cue, when the row has one (selected, an
        i-search match): whatever the color, it is lifted just enough to show
        on that fill (``_cue_on``).
        """
        cur = theme.extras.get("cursor") or {}
        if self.active:
            color = cur.get("active") or CURSOR_ACTIVE
        elif cur.get("inactive") is not None:
            color = cur["inactive"]
        else:
            color = _neutral(theme.muted_text)
            if base is not None:
                color = _apart_from(legible_ink(color, base, CURSOR_RESTING_LC),
                                    theme.text, base, CURSOR_RESTING_LC)
        return color if on is None else _cue_on(color, on)

    def _inactive_dim(self, theme) -> float:
        """How far to wash this pane's ink toward its background, ``0``..``1``.

        Always ``0`` for the focused pane — the cue marks the *resting* one, so
        the focused pane is never the one that changed. A theme opts in with
        ``extras['pane_dim']``: ``True`` for the default strength, or a float to
        set its own."""
        if self.active:
            return 0.0
        spec = theme.extras.get("pane_dim")
        if not spec:
            return 0.0
        return PANE_INACTIVE_DIM if spec is True else max(0.0, min(1.0, float(spec)))

    def _pane_frame(self, theme):
        """``(color, arm, thickness)`` for the active pane's corner brackets, or
        ``None`` when this pane should draw none — it is not the focused one, or
        the theme did not opt into ``extras['pane_frame']``."""
        if not self.active:
            return None
        spec = theme.extras.get("pane_frame")
        if not spec:
            return None
        if spec is True:
            spec = {}
        return (spec.get("color") or theme.accent,
                float(spec.get("arm", PANE_FRAME_ARM)),
                float(spec.get("thickness", PANE_FRAME_THICKNESS)))

    def _display_name(self, entry) -> str:
        """The text shown in the name column. Normally the entry's basename; on a
        **virtual (search-results) pane** the path relative to the search root, so
        a hit scattered deep in the tree shows *where* it lives (``sub/dir/a.txt``)
        rather than a bare, location-less ``a.txt``.

        This is the same string the sort orders by and the i-search matches
        (:mod:`xefm.name_key`), NFC included — the pane must not show one name
        and compare another. It is *not* a name to open a file with; ``entry``
        keeps that."""
        virtual = self.pane.get("virtual")
        return name_key.compare_name(entry, virtual["root"] if virtual else None)

    def _split_name(self, name: str, is_dir: bool) -> tuple[str, str]:
        """Split ``name`` into (basename, extension) for the separate-extension
        column:
        directories, dotfiles (leading dot), no-dot names, and over-long
        extensions are not split (extension == "").
        """
        if is_dir or self.config is None or not getattr(self.config, "SEPARATE_EXTENSIONS", False):
            return name, ""
        dot = name.rfind(".")
        if dot <= 0:
            return name, ""
        ext = name[dot:]
        if len(ext) > getattr(self.config, "MAX_EXTENSION_LENGTH", 5):
            return name, ""
        return name[:dot], ext

    def _ext_width(self, measure: Callable[[str], float]) -> float:
        """Width of the extension column: the widest split-off extension in the
        pane (0 when none qualify, so the column is dropped). Cached per listing.
        """
        if self.config is None or not getattr(self.config, "SEPARATE_EXTENSIONS", False):
            return 0.0
        # A virtual pane shows whole relative paths in the name column, not split
        # basename/ext — so there is no extension column to size.
        if self.pane.get("virtual"):
            return 0.0
        files = self.pane["files"]
        key = (id(files), self._widths[0] if self._widths else None)
        if self._ext_cache[0] == key:
            return self._ext_cache[1]
        info_cache = self.pane.get("file_info", {})
        width = 0.0
        for entry in files:
            # Every entry, not just the visible rows — so read the compared name
            # the listing cached rather than deriving it N times on this thread.
            # This branch is non-virtual (see above), where that name is exactly
            # what _display_name would return.
            info = info_cache.get(str(entry))
            is_dir = info["is_dir"] if info else False
            shown = info["cmp_name"] if info else self._display_name(entry)
            _, ext = self._split_name(shown, is_dir)
            if ext:
                width = max(width, measure(ext))
        self._ext_cache = (key, width)
        return width

    def _clamp(self, count: int, view_h: float) -> None:
        self.offset = max(0.0, min(self.offset, max(0.0, count - view_h)))

    def _ensure_cursor_visible(self, cursor: int, view_h: float) -> None:
        if cursor < self.offset:
            self.offset = float(cursor)
        elif cursor + 1 > self.offset + view_h:
            self.offset = cursor + 1 - view_h

    def scroll_by(self, amount: float) -> None:
        """Move the viewport (not the cursor) by ``amount`` base units; clamped
        on the next draw against the real viewport height."""
        self.offset += amount / self._pitch

    # --- draw ----------------------------------------------------------------

    def draw(self, ctx) -> None:
        if self.clipboard_source is not None:
            self.clipboard_marks = self.clipboard_source.marks()
            self.clipboard_cut = self.clipboard_source.cut
        theme = ctx.theme
        self._abs = ctx.screen_rect
        files = self.pane["files"]
        count = len(files)
        # Inner margins, in base units, dropped to zero on a character grid (no
        # sub-cell pixels). Horizontal is a fixed fraction of a cell so the text
        # padding reads the same at any font size; vertical converts INNER_MARGIN
        # device pixels through the backend's pixel-per-unit.
        _, bh = ctx.base_size
        mx = CONTENT_PAD_CELLS if ctx.vector_shapes else 0.0
        cursor_pad = CURSOR_PAD_CELLS if ctx.vector_shapes else 0.0
        my = (INNER_MARGIN / bh) if (ctx.vector_shapes and bh) else 0.0
        self._margin_y = my
        # Along a screen's edge (a touch device) the rows keep off the glass
        # (xefm.screen_edge): the margins grow on the side that touches it.
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        self._edges = (edge_l, edge_r)
        # Exact (fractional) extent so the last partial row and the scroll bounds
        # line up with the pane edge at pixel granularity, not whole base units.
        # The margin eats into it on top and bottom.
        view_px = max(0.0, ctx.size_units[1] - 2 * my)
        # A touch screen's rows are as tall as a finger needs; everything
        # below counts rows, so the height is turned into rows here.
        self._pitch = pitch = tap_pitch(ctx, 1.0)
        self._text_dy = (pitch - 1.0) / 2.0
        view_h = view_px / pitch
        self._view_h = view_h
        self._viewport_rows = max(1, int(view_h))

        if count == 0:
            if self.pane.get("loading"):
                # Blank until the load is slow enough to have crossed the
                # deferred-indicator threshold (``_loading_shown``), so a fast
                # (local) listing swaps in without ever flashing "Loading…".
                msg = _tr.label("file_pane.loading") if self.pane.get("_loading_shown") else ""
            else:
                notice = (self.empty_notice(str(self.pane.get("path", "")))
                          if self.empty_notice is not None else None)
                if notice:
                    msg = notice
                elif self.pane.get("error"):
                    msg = str(self.pane["error"])
                else:
                    msg = "(empty)"
            if msg:
                self._draw_message(ctx, msg, mx, my, cursor_pad)
            self._draw_frame(ctx, not ctx.vector_shapes)
            return

        cursor = self.pane["focused_index"]
        # Auto-scroll to the cursor only when it *moved* (keyboard nav). A wheel
        # scroll leaves the cursor put, so the viewport stays where the user put
        # it instead of snapping back.
        if cursor != self._last_cursor:
            self._ensure_cursor_visible(cursor, view_h)
            self._last_cursor = cursor
        self._clamp(count, view_h)

        show_bar = count > view_h
        right_edge = ctx.size_units[0] - (1.0 if show_bar else 0.0)
        # KNOWN DEVIATION from PuiKit's capability rule (its
        # docs/rendering_system.md §5): a widget may read ``vector_shapes`` only
        # to *drop a pixel-only ornament*, never to switch drawing models — if
        # the branch makes it draw something different in KIND, the branch
        # belongs in a DrawContext primitive that every widget shares.
        #
        # Of what this flag drives here, two uses are within the rule (the
        # sub-cell margins above collapse to zero, and the pane frame at the
        # bottom of ``draw`` is simply not drawn) and one is not: the cursor cue
        # is a stroked rounded rect on a GUI and bracket characters plus an
        # underline attribute on a grid (``_draw_cursor``) — different in kind,
        # decided here. The gutter and cursor-band arithmetic just below exists
        # to reserve the columns those brackets need, so it is that deviation's
        # consequence rather than a second one.
        #
        # The fix is a row-marker primitive in PuiKit — ``ctx.draw_row_marker``
        # resolving to the outline on a vector backend and to brackets or an
        # underlined blank run on a grid, plus a way to ask what gutter it costs
        # so the column budget stops branching too. Until that exists the branch
        # cannot move down, and it is recorded rather than hidden:
        # doc/dev/CAPABILITY_BRANCHING_AUDIT.md audits every capability read in
        # XeFM, and puikit's docs/rendering_system.md §9 carries the framework
        # half.
        grid = not ctx.vector_shapes

        # Which of the two grid spellings the cursor gets. The rule is the better
        # cue — it marks the whole row rather than its two ends — but it is only
        # legible AS A CURSOR while it can be drawn in a color the rest of the
        # pane does not have. Where every underline inks in the text color, a
        # ruled row says "this row is underlined", not "you are here", and says
        # nothing at all about which pane owns it; there the brackets are the
        # cue, and they carry the cursor color in their own foreground. This is
        # the ``images`` reading of a capability — not whether to draw, but which
        # fallback is worth drawing (puikit's ``DrawContext.colored_underlines``).
        ruled = grid and ctx.colored_underlines

        # Content region [content_left, content_right): where a row's text/columns
        # and its selection/match fill sit — inset by the content margin, up to the
        # scrollbar's left edge, plus a bracket gutter on a grid (the TUI cursor's
        # channel).
        edge_l, edge_r = self._edges
        content_left = mx + edge_l + (GUTTER_W if grid else 0.0)
        content_right = right_edge - mx - edge_r - (BRACKET_W if grid else 0.0)

        # Cursor band [band_left, band_right): where the row's cursor cue is drawn.
        # A grid puts its framing brackets in the gutter cells, one cell outside the
        # content on each side; a GUI strokes its red outline at CURSOR_PAD_CELLS —
        # inside the content margin but wider than the text, so the rectangle frames
        # the row with a little breathing room around the glyphs.
        if grid:
            band_left = mx + edge_l
            band_right = right_edge - mx - edge_r
        else:
            band_left = cursor_pad + edge_l
            band_right = right_edge - cursor_pad - edge_r

        measure, measure_mono = self._row_measures(ctx)

        # The columns come from the pane's layout (xefm.layouts). The store is
        # brought up to this listing first, so an automatic attribute the
        # layout draws starts computing for every row the moment it is shown.
        layout = layouts.effective(self.pane)
        records = self._records()
        store = attributes.store_of(self.pane)
        store.sync(files, records, self.pane.get("path"), layout.attributes())
        measured = self._measure(layout, files, records, store, measure, measure_mono)
        plan = self._plan(layout, content_left, content_right, measure, measured)
        self.refresh_interval = min(
            (r.refresh for p in plan for r in [p.resolved, *(m[2] for m in p.markers)]
             if r is not None and r.refresh), default=None)
        self._shown_columns = (plan, records, store)
        selected = self.pane["selected_files"]

        # Each row is a PuiKit block (DrawContext.draw_block), drawn as recorded
        # where it is now: a scroll moves every row of the pane, the other pane
        # does not change at all, and each row is what it was. The backend keeps
        # it too (one piece on the web and Android, one pass on Windows and
        # macOS). A row's key holds its own state and a generation that moves
        # with everything else it is drawn with.
        frame_key = (time.time() // self.refresh_interval if self.refresh_interval else None,
                     # a relative date ("5 min ago") changes with the clock alone
                     id(ctx.theme), ctx.background, ctx.surface_opacity, ctx.base_size,
                     ctx.size_units, self.active, grid, ruled, content_left, content_right,
                     band_left, band_right, id(records), store.version,
                     self.pane.get("virtual"), self.clipboard_cut,
                     frozenset(self.clipboard_marks) if self.clipboard_marks else None,
                     # by value: the plan is placed afresh every frame
                     tuple((p.kind, p.x, p.w, p.col, p.resolved, p.attr,
                            tuple((m[0], m[2]) for m in p.markers)) for p in plan))
        if frame_key != self._row_look:
            self._row_look = frame_key
            self._row_gen += 1
        draw_block = ctx.draw_block
        row_w = float(ctx.size_units[0])
        first = int(self.offset)
        frac = self.offset - first
        row = 0
        while True:
            i = first + row
            ry = row - frac
            if ry >= view_h or i >= count:
                break
            if i >= 0:
                entry = files[i]
                top = my + ry * pitch
                y = top + self._text_dy           # the text line, centred in the row
                is_cursor, is_selected, is_match = (i == cursor, str(entry) in selected,
                                                    i in self.search_matches)
                key = (str(entry), id(records.get(str(entry))), is_cursor, is_selected,
                       is_match, round(top - math.floor(top), 6), pitch)
                draw_block((self._row_gen, key), 0.0, top, (row_w, pitch),
                           lambda b, y=y, top=top, entry=entry, c=is_cursor, s=is_selected,
                           m=is_match:
                           self._draw_row(_BlockRow(b, top), y, entry, c, s, m, grid, ruled,
                                          plan, records, store, content_left,
                                          content_right, band_left, band_right, measure,
                                          measure_mono))
            row += 1

        self._bar = None
        if show_bar:
            content_h = float(count)
            ratio = view_h / content_h
            denom = content_h - view_h
            pos = self.offset / denom if denom > 0 else 0.0
            ctx.draw_scrollbar(ctx.size_units[0] - 1, my, view_px, max(0.0, min(1.0, pos)), ratio)
            # In units, as drawn: the track's height and the content's.
            self._bar = (float(ctx.size_units[0] - 1), my, view_px, count * pitch)

        # The focused pane's corner brackets, drawn last so they sit over the rows
        # and the scrollbar rather than under a row fill. Spans the pane's whole
        # slot (not the content inset) so the frame reads as belonging to the pane.
        #
        # Vector backends only, and not because of the backend — because of the
        # space. A hairline frame lives in the margin the GUI pane already has
        # (INNER_MARGIN / CONTENT_PAD_CELLS) and costs zero layout, whereas a grid
        # has no sub-cell room: its margins are zero and every row of this widget
        # is a file row, so the brackets would land *on* the first and last
        # filenames and eat their leading characters. Reserving a frame gutter
        # instead would spend two whole columns and a row at each end to decorate
        # a pane whose focus a terminal already shows — the vivid bracketed,
        # underlined cursor row on the active pane versus the muted one on the
        # resting pane (see ``_draw_cursor``). Same reasoning as the framework's own
        # ``divider="subtle"``: spend the sub-unit where it is free, spend nothing
        # where it is not.
        self._draw_frame(ctx, grid)

    def _draw_frame(self, ctx, grid) -> None:
        """The focused pane's corner brackets, if the theme opts in (see the
        call at the end of ``draw`` for why a grid never gets them)."""
        frame = None if grid else self._pane_frame(ctx.theme)
        if frame is not None:
            color, arm, thickness = frame
            ctx.draw_corner_brackets(ctx.size_units[0], ctx.size_units[1],
                                     Style(fg=color), arm=arm, thickness=thickness)

    def _draw_message(self, ctx, msg, mx, my, cursor_pad) -> None:
        """An empty pane's one line — "(empty)", the listing error, "Loading…" —
        drawn as the cursor row. There is no entry to put the cursor on, and
        without the cue an empty focused pane looked exactly like an empty
        resting one. It is the file row's cue, so it reads the same way: vivid
        on the focused pane, muted on the other (``_draw_cursor``). The bands
        are ``draw``'s, with no scrollbar to clear."""
        grid = not ctx.vector_shapes
        ruled = grid and ctx.colored_underlines
        right = ctx.size_units[0]
        edge_l, edge_r = self._edges
        content_left = mx + edge_l + (GUTTER_W if grid else 0.0)
        content_right = right - mx - edge_r - (BRACKET_W if grid else 0.0)
        if grid:
            band_left, band_right = mx + edge_l, right - mx - edge_r
        else:
            band_left, band_right = cursor_pad + edge_l, right - cursor_pad - edge_r
        under = self._cursor_fg(ctx.theme, ctx.background or DEFAULT_BG) if ruled else None
        attr = TextAttribute.DIM | (TextAttribute.UNDERLINE if ruled else TextAttribute.NORMAL)
        # The line is a row like any other: as tall as the row pitch (a
        # finger's height on a touch screen), its text centred in it.
        pitch = self._pitch
        text_y = my + self._text_dy
        if not grid:
            ctx.fill_rect(content_left, my, max(0.0, content_right - content_left), pitch,
                          Style(bg=ctx.background or DEFAULT_BG))
            self._draw_cursor(ctx, my, band_left, band_right, grid)
        elif ruled:
            ctx.draw_text(content_left, my, " " * max(0, int(round(content_right - content_left))),
                          Style(fg=under, attr=TextAttribute.UNDERLINE, underline_color=under))
        ctx.draw_text(mx + edge_l + 1, text_y,
                      elide(msg, max(0.0, content_right - mx - edge_l - 1), measure=ctx.measure_text),
                      Style(fg=ctx.theme.muted_text, bg=None if grid else TRANSPARENT,
                            attr=attr, underline_color=under))
        if grid:
            self._draw_cursor(ctx, my, band_left, band_right, grid, ruled)

    def _records(self) -> dict:
        """``{str(path): record}`` — the listing's own attribute records, what
        a synchronous attribute and a format read. Rebuilt once per listing."""
        entries = self.pane.get("_listing_entries")
        if entries is None:
            return {}
        if self._records_cache[0] != id(entries):
            self._records_cache = (id(entries), {str(p): a for p, a in entries})
        return self._records_cache[1]

    def _row_measures(self, ctx):
        """``(measure, measure_mono)``: the widths of text in the pane's font
        and in the monospace one, kept between frames. A frame measures each
        row's name, cells and markers a dozen times over (marker slots, the
        cells again as they are drawn, a space every time) and the next frame
        measures the same rows again (#884). Kept while PuiKit's
        ``measure_epoch`` stays the same: it moves whenever a width may have
        changed - a new base font, a new size, a monitor with another DPI.
        The widths kept for the whole listing (``_measure``, ``_ext_width``)
        are keyed on the same epoch, so they follow it too (#897)."""
        epoch = ctx.measure_epoch
        widths = self._widths
        if widths is None or widths[0] != epoch:
            widths = self._widths = (epoch, {}, {})
        _stamp, plain, mono = widths
        for memo in (plain, mono):
            if len(memo) > _WIDTH_MEMO_MAX:
                memo.clear()

        def measure(s: str) -> float:
            w = plain.get(s)
            if w is None:
                w = plain[s] = ctx.measure_text(s)
            return w

        def measure_mono(s: str) -> float:
            w = mono.get(s)
            if w is None:
                w = mono[s] = ctx.measure_text(s, _MONO_STYLE)
            return w

        return measure, measure_mono

    def _measure(self, layout, files, records, store, measure, measure_mono) -> dict:
        """The widest value each extra's column has in the current listing —
        what keeps a row tight when extras are sparse: an extra's column is
        only as wide as what it shows here, and absent when it shows nothing
        (#756). Recomputed only when the listing, its values
        (``store.version``) or the layout change. Markers reserve nothing, so
        they are not measured."""
        key = (id(files), store.version, layout, id(records),
               self._widths[0] if self._widths else None)
        if self._measure_cache[0] == key:
            return self._measure_cache[1]
        values: dict = {}
        cols = []
        for ci, col in enumerate(layout.columns):
            attr = attributes.get(col.attr)
            if attr is not None and col.extra is not None:
                cols.append((ci, col, attr, layouts.resolve_format(
                    col.format, attr, self.config, width=col.width, align=col.align)))
        if cols:
            for path in files:
                record = records.get(str(path)) or {"is_dir": False, "ok": True}
                value_of, row_for, entry_factory = self._row_access(path, record, store)
                for ci, col, attr, resolved in cols:
                    cells = layouts.render(resolved, value_of(col.attr),
                                           row_for(attr), entry_factory)
                    text_measure = measure_mono if resolved.mono else measure
                    w = sum(text_measure(c.text) for c in cells)
                    if w > 0:
                        values[ci] = max(values.get(ci, 0.0), w)
        result = {"values": values}
        self._measure_cache = (key, result)
        return result

    def _resolved_markers(self, col) -> list:
        out = []
        for m in col.markers:
            m_attr = attributes.get(m.attr)
            if m_attr is not None:
                out.append((m, m_attr, layouts.resolve_format(m.format, m_attr, self.config)))
        return out

    def _row_access(self, entry, record, store):
        """The three things a row's formats need: a value by attribute name, a
        built-in format's view of the row, and the row as an ``EntryInfo`` for
        a format of the user's own (built only if one asks)."""
        is_dir = bool(record.get("is_dir"))

        def value_of(attr_name):
            return store.get(entry, record, attr_name)

        def row_for(attr):
            return layouts.Row(is_dir=is_dir, ok=bool(record.get("ok", True)), attr=attr)

        def entry_factory():
            from xefm.user_api import EntryInfo   # user_api imports the pane's modules
            return EntryInfo._from_attrs(entry, record)

        return value_of, row_for, entry_factory

    def _plan(self, layout, content_left, content_right, measure, measured) -> list:
        """Place ``layout``'s columns across ``[content_left, content_right)``.

        Every column but the name has a fixed width — its format's, the one
        the layout gave it, or for an extra's column its widest value in this
        listing (none: the column is left out). Markers take no room of their
        own: on each row they sit beside the text they mark, and that text
        gives way. The name takes what is left. While that is under
        ``MIN_NAME_W``, the column with the lowest priority goes (the rightmost
        of a tie); a column with no priority stays. That is the rule the date
        column has always followed, stated for every column."""
        values = measured["values"]
        placed = []
        for ci, col in enumerate(layout.columns):
            attr = attributes.get(col.attr)
            if attr is None:
                continue
            markers = self._resolved_markers(col)
            if col.attr == "name":
                placed.append(_Placed(col, "name", 0.0, None, attr, markers))
                continue
            if col.attr == "ext":
                w = self._ext_width(measure)
                if w > 0:
                    placed.append(_Placed(col, "ext", w, None, attr, markers))
                continue
            resolved = layouts.resolve_format(col.format, attr, self.config,
                                              width=col.width, align=col.align,
                                              refresh=col.refresh)
            if col.extra is not None:
                if ci not in values:
                    continue        # nothing to show in this listing
                if col.width is None:
                    resolved = replace(resolved, width=values[ci])
            placed.append(_Placed(col, "value", resolved.width, resolved, attr, markers))

        avail = content_right - content_left

        def name_room() -> float:
            fixed = sum(p.w for p in placed if p.kind != "name")
            return avail - fixed - COL_GAP * (len(placed) - 1)

        while name_room() < MIN_NAME_W:
            droppable = [p for p in placed if p.col.priority is not None]
            if not droppable:
                break
            placed.remove(min(droppable, key=lambda p: (p.col.priority, -placed.index(p))))
        # Fractional name width so the next column lands at the exact pixel after
        # the (proportional) name, not snapped to the char grid. (Whole-unit
        # backends still snap on draw, so the TUI stays grid-aligned.)
        name_w = max(1.0, name_room())
        x = content_left
        for p in placed:
            if p.kind == "name":
                p.w = name_w
            p.x = x
            x += p.w + COL_GAP
        return placed

    def _cell_fg(self, ctx, cell, base, dim, eff_bg, default_fg):
        """A cell's ink: its color role or name, washed and floored the way the
        tag dots always were, or the column's own ink when it names none."""
        color = cell.color
        if color is None:
            return default_fg
        if isinstance(color, (tuple, list)):
            rgb = tuple(color)
        else:
            theme = ctx.theme
            rgb = {"muted": theme.muted_text, "text": theme.text,
                   "accent": theme.accent, "accent2": theme.accent2}.get(color) \
                or _TAG_RGB.get(color)
        if rgb is None:
            return default_fg
        return ctx.ink(_dim_ink(rgb, base, dim), on=eff_bg, target=LC_LARGE)

    def _slot_groups(self, markers, side, value_of, row_for, entry_factory,
                     measure) -> dict:
        """This row's markers on ``side``, by slot: ``{slot: (cells, width)}``.
        A slot is one extra (or one marker a layout placed itself); several
        markers of one extra share it, a space apart. A marker with nothing to
        say adds nothing, and a slot with nothing is absent.

        ``limit`` caps how many cells of a format's result are drawn — a
        count, not a width, so it means the same in a proportional font (the
        tag dots: three)."""
        space = measure(" ")
        groups: dict = {}
        for marker, attr, resolved in markers:
            if marker.side != side:
                continue
            cells = layouts.render(resolved, value_of(marker.attr),
                                   row_for(attr), entry_factory)
            if marker.limit:
                cells = cells[:marker.limit]
            if not cells:
                continue
            width = sum(measure(c.text) for c in cells)
            key = marker.slot or marker.attr
            if key in groups:
                prev, prev_w = groups[key]
                groups[key] = (prev + [layouts.Cell(" ")] + cells, prev_w + space + width)
            else:
                groups[key] = (cells, width)
        return groups

    def _draw_cells(self, ctx, x, y, cells, style, cell_fg, measure) -> float:
        for cell in cells:
            attr = style.attr
            if cell.bold:
                attr |= TextAttribute.BOLD
            if cell.italic:
                attr |= TextAttribute.ITALIC
            ctx.draw_text(x, y, cell.text,
                          Style(fg=cell_fg(cell), bg=style.bg, attr=attr,
                                underline_color=style.underline_color, font=style.font),
                          ink=False)
            x += measure(cell.text)
        return x

    def _draw_row(self, ctx, y, entry, is_cursor, selected, is_match, grid, ruled,
                  plan, records, store, content_left, content_right,
                  band_left, band_right, measure, measure_mono) -> None:
        theme = ctx.theme
        info = self._info(entry)
        is_dir = info["is_dir"]
        virtual = self.pane.get("virtual")
        has_ext = any(p.kind == "ext" for p in plan)
        if virtual or not has_ext:
            # A search-results pane shows the whole root-relative path in the
            # name column, no extension split; elide in the middle so both the
            # leading dirs and the trailing filename stay visible when the path
            # is too long for the column. A layout with no extension column
            # keeps the extension in the name.
            basename, ext = self._display_name(entry), ""
            name_elide = "middle" if virtual else "end"
        else:
            basename, ext = self._split_name(self._display_name(entry), is_dir)
            name_elide = "end"
        name = basename
        key = str(entry)
        record = records.get(key)
        # A pane with no listing records behind it (one built by hand, or a
        # row the listing never saw) still has the strings the listing
        # formatted; the built-in columns draw those.
        fallback = {}
        if record is None:
            record = {"is_dir": is_dir, "ok": True}
            fallback = {"size": info.get("size_str", ""),
                        "mtime": info.get("date_str", "")}
        value_of, row_for, entry_factory = self._row_access(entry, record, store)

        # Row background carries "selected": the pane background tinted toward the
        # accent (never the accent itself), firmer on the active pane, painted
        # over any live isearch-match tint. It spans only the content region, so
        # the grid's cursor-bracket gutters stay clear (they are the cursor's
        # channel).
        gui_cursor = is_cursor and not grid
        # A grid has no sub-cell room for the GUI's outline rectangle, so the TUI
        # cursor is drawn *through* the row — ruled underneath in the cursor color
        # where that color can be had (``ruled``), and framed by the ``[`` ``]``
        # brackets in the gutters where it cannot (``_draw_cursor``). The rule is
        # the better cue when it is available: it marks the whole row instead of
        # its two far ends. Never both — two cues for one thing. The gutter is
        # reserved for either spelling, so which one a terminal gets never moves
        # a pane's columns.
        ruled_cursor = is_cursor and ruled
        base = ctx.background or DEFAULT_BG
        row_attr = TextAttribute.UNDERLINE if ruled_cursor else TextAttribute.NORMAL
        if selected:
            row_bg = selection_fill(theme, base, self.active)
        elif is_match:
            row_bg = match_fill(theme, base)
        else:
            row_bg = None
        # ``base`` first: the resting pane's cue is floored against the pane
        # background it will be drawn on, and against the row's fill where the
        # row has one (see ``_cursor_fg``).
        under = self._cursor_fg(theme, base, on=row_bg) if ruled_cursor else None

        # Paint the row background first, then (on a GUI cursor row) the red
        # outline, then the text — the three layers the cursor cue needs, in
        # order. The cursor row always gets a solid fill so the outline sits on an
        # opaque base: its own tint when selected/matched, else the pane bg.
        fill_bg = row_bg if row_bg is not None else (base if gui_cursor else None)
        # ``y`` is the text line; the row is ``_pitch`` tall around it (taller
        # than the line on a touch screen).
        row_top = y - self._text_dy
        if row_bg is not None:
            ctx.fill_rect(content_left, row_top, max(0.0, content_right - content_left),
                          self._pitch, Style(bg=row_bg), opacity=MARK_OPACITY)
        elif fill_bg is not None:
            ctx.fill_rect(content_left, row_top, max(0.0, content_right - content_left),
                          self._pitch, Style(bg=fill_bg))
        if gui_cursor:
            self._draw_cursor(ctx, row_top, band_left, band_right, grid, ruled, on=row_bg)

        # Foreground keeps the file-type color language on every row (link / dir /
        # file from the theme's file_types palette, a symlink winning over a dir),
        # but is passed through ctx.ink against the *actual* background behind the
        # glyphs — the pane base, or the selection/match tint where one is painted —
        # so the name stays legible even on a row tinted toward a nearby hue
        # (floor-only: unchanged wherever it already reads).
        eff_bg = row_bg if row_bg is not None else base
        is_link = info.get("is_link", False)
        # Hidden comes off the listing's own attribute record (``dir_scan``), the
        # same one the hidden-files toggle reads, so it costs no extra stat here
        # and is right on Windows, where the name does not say.
        hidden = info.get("hidden", False)
        # An unfocused pane's ink is washed toward the pane background *before* the
        # legibility pass, never after: ``ctx.ink`` is floor-only, so it lifts any
        # color the wash pushed under the readable threshold back over it. That
        # makes the dim self-limiting — a theme cannot configure its unfocused pane
        # into illegibility, which matters because the user is usually comparing
        # the two panes and still has to read the resting one.
        dim = self._inactive_dim(theme)
        # A hidden name is floored at HIDDEN_LC instead of the body target: the
        # body floor sits above where the wash lands, so applying it would undo
        # the wash entirely — a dark theme's text clears LC_BODY by a hair (Dark+
        # is at Lc 78.7 against a 75 target), and lifting a faded color back over
        # that line returns it paler rather than brighter, 212 grey fading to 206
        # grey. Below, HIDDEN_LC is a backstop and nothing more.
        name_target = HIDDEN_LC if hidden else LC_BODY
        name_fg = ctx.ink(_dim_ink(self._type_fg(theme, is_dir, is_link, hidden, base),
                                   base, dim),
                          on=eff_bg, target=name_target)
        col_fg = ctx.ink(_dim_ink(theme.muted_text, base, dim), on=eff_bg, target=LC_LARGE)
        name_attr = row_attr
        faded_cut = False
        if self.clipboard_marks and str(entry) in self.clipboard_marks:
            name_attr = row_attr | TextAttribute.ITALIC
            if self.clipboard_cut:
                name_fg = ctx.ink(_dim_ink(name_fg, base, 0.5), on=eff_bg, target=HIDDEN_LC)
                faded_cut = True
        # A vector backend composites, so glyphs on any *filled* row (selected /
        # matched / cursor) draw over a transparent bg and land directly on the fill
        # already painted — no per-run bg repaint (which would also break the cursor
        # stroke). That repaint is what read as a darker/thicker band behind the text
        # under a low surface opacity (a 3D background): the row fill is dimmed toward
        # the scene, but an opaque per-run bg is not, so the text cells bloomed proud of
        # the row. The glyphs still contrast against that fill (via eff_bg above), not
        # None. A grid backend can't composite, so it keeps the fill color as the text
        # bg (each cell has one bg) and the selection still reads.
        text_bg = TRANSPARENT if (not grid and fill_bg is not None) else row_bg

        # The rule goes down first, as a run of underlined blanks across the
        # content: each grid cell holds exactly one style, so an underline cannot
        # be added to a row after its text is drawn, and the gaps *between* the
        # columns have no text of their own to carry it. The runs below then draw
        # underlined over it, leaving one unbroken line across the row. Its blanks
        # take the cursor color as their foreground, so a terminal that ignores
        # SGR 58 still rules the gaps in it (the text keeps its own colors there).
        if ruled_cursor:
            ctx.draw_text(content_left, y, " " * max(0, int(round(content_right - content_left))),
                          Style(fg=under, bg=text_bg, attr=row_attr, underline_color=under))

        # ``ink=False`` on a hidden name: the pane has already inked it, against
        # its own floor (HIDDEN_LC), and the Panel's auto-ink would otherwise lift
        # it back to body weight — normalizing away the whole difference. That
        # lift is skipped wherever a run draws over a transparent bg, which on a
        # GUI backend is exactly the *cursor* row, so leaving it on made the
        # cursor row the one place the fade survived: a hidden file under the
        # cursor drew visibly darker than the hidden files around it. Opting out
        # once, here, is what makes every hidden row agree.
        # A cut name is faded the same way, and needs the same opt-out: with
        # auto-ink on, only the cursor row kept its fade (#577 hand check).
        name_ink = not hidden and not faded_cut
        space = measure(" ")

        def marker_fg(cell):
            return self._cell_fg(ctx, cell, base, dim, eff_bg, col_fg)

        marker_style = Style(bg=text_bg, attr=row_attr, underline_color=under)
        for p in plan:
            if p.kind == "name":
                # Markers sit against the name on each row, before or after
                # it, and the name gives up the room they take on that row —
                # none when the row has none. Nothing is reserved, so a name
                # with a mark in front starts later than one without.
                before = self._slot_groups(p.markers, "before", value_of, row_for,
                                           entry_factory, measure)
                after = self._slot_groups(p.markers, "after", value_of, row_for,
                                          entry_factory, measure)
                taken = sum(w + space for _c, w in [*before.values(), *after.values()])
                name_text = elide(name, max(0.0, p.w - taken), where=name_elide,
                                  measure=measure)
                x = p.x
                for cells, _w in before.values():
                    x = self._draw_cells(ctx, x, y, cells, marker_style, marker_fg,
                                         measure) + space
                ctx.draw_text(x, y, name_text,
                              Style(fg=name_fg, bg=text_bg, attr=name_attr,
                                    underline_color=under),
                              ink=name_ink)
                x += measure(name_text)
                for cells, _w in after.values():
                    x = self._draw_cells(ctx, x + space, y, cells, marker_style,
                                         marker_fg, measure)
                continue
            if p.kind == "ext":
                ext_text = elide(ext, p.w, where="end", measure=measure) if ext else ""
                if ext_text:
                    ctx.draw_text(p.x, y, ext_text,
                                  Style(fg=name_fg, bg=text_bg, attr=name_attr,
                                        underline_color=under),
                                  ink=name_ink)
                continue
            self._draw_value(ctx, y, p, value_of, row_for, entry_factory,
                             marker_style, marker_fg, measure, measure_mono,
                             fallback.get(p.col.attr))

        # Grid cursor cue drawn last, in the reserved gutter columns clear of the
        # glyphs: the brackets, or — where the row is ruled — the two cells that
        # carry the rule past the content and out to the row's ends.
        if is_cursor and grid:
            self._draw_cursor(ctx, y, band_left, band_right, grid, ruled, on=row_bg)

    def _draw_value(self, ctx, y, p, value_of, row_for, entry_factory, style,
                    marker_fg, measure, measure_mono, fallback=None) -> None:
        """One value column of one row: its cells, with this row's markers
        either side of them, aligned as one run inside the column. The value
        gives up the room the markers take, as the name does.

        The columns are inked at ``LC_LARGE``, a tier under the filenames, and
        opt out of auto-ink for the same reason the hidden name does: auto-ink
        was lifting them back to body weight — Gruvbox's muted (146, 131, 116)
        reached the row as (214, 208, 201), all but the name's own color — and
        on a GUI backend only the cursor row, where auto-ink steps aside, kept
        the quiet tier."""
        resolved = p.resolved
        text_measure = measure_mono if resolved.mono else measure
        font = MONO if resolved.mono else None
        if fallback is not None:
            cells = [layouts.Cell(fallback)] if fallback else []
        else:
            cells = layouts.render(resolved, value_of(p.col.attr), row_for(p.attr),
                                   entry_factory)
        space = measure(" ")
        before = list(self._slot_groups(p.markers, "before", value_of, row_for,
                                        entry_factory, measure).values())
        after = list(self._slot_groups(p.markers, "after", value_of, row_for,
                                       entry_factory, measure).values())
        taken = sum(w + space for _c, w in before + after)
        room = max(0.0, p.w - taken)
        width = sum(text_measure(c.text) for c in cells)
        if width > room and cells:
            cells = [layouts.Cell(elide("".join(c.text for c in cells), room,
                                        where="end", measure=text_measure),
                                  cells[0].color, cells[0].bold, cells[0].italic)]
            width = text_measure(cells[0].text)
        run = taken + width
        x = p.x + (p.w - run if resolved.align == "right" else 0.0)
        for cells_m, _w in before:
            x = self._draw_cells(ctx, x, y, cells_m, style, marker_fg, measure) + space
        value_style = Style(bg=style.bg, attr=style.attr,
                            underline_color=style.underline_color, font=font)
        x = self._draw_cells(ctx, x, y, cells, value_style, marker_fg, text_measure)
        for cells_m, _w in after:
            x = self._draw_cells(ctx, x + space, y, cells_m, style, marker_fg, measure)

    def _draw_cursor(self, ctx, y, band_left, band_right, grid, ruled=False, on=None) -> None:
        """Draw the cursor-position cue for the current row — the theme's ``cursor``
        color (default a distinct **red**), orthogonal to the selection fill. Vivid
        on the active pane, muted on the inactive one so the focused pane's cursor
        reads louder. Framed within the margin-inset content band
        ``[band_left, band_right)``.

        - **GUI** (``vector_shapes``): an outline rectangle framing the row.
        - **TUI** (grid), ``ruled``: the gutter cells ``_draw_row``'s rule cannot
          reach — it spans the content, these two carry it out to the row's ends,
          the job the brackets used to do for it.
        - **TUI** (grid), otherwise: a bold ``[`` … ``]`` bracket pair around the
          row, the spelling for a terminal that cannot color a rule.
        """
        color = self._cursor_fg(ctx.theme, ctx.background or DEFAULT_BG, on=on)
        if not grid:
            # Span the full row height so the outline matches the selection fill
            # exactly (top and bottom flush). Horizontally, bleed CURSOR_BLEED_PX
            # past the band on each side so the red frame sits a touch wider than
            # the fill (the band already clears the scrollbar, so there is room to
            # grow outward).
            bw, _ = ctx.base_size
            bleed = CURSOR_BLEED_PX / bw if bw else 0.0
            ctx.round_rect(band_left - bleed, y,
                           max(0.0, (band_right - band_left) + 2 * bleed), self._pitch,
                           Style(fg=color), radius=CURSOR_RADIUS)
            return
        # No bg on either spelling: the gutter sits outside the row's fill, and a
        # cell written with one would widen the selection tint on this row alone.
        if ruled:
            blanks = Style(fg=color, attr=TextAttribute.UNDERLINE, underline_color=color)
            ctx.draw_text(int(band_left), y, " " * GUTTER_W, blanks)
            ctx.draw_text(int(band_right) - BRACKET_W, y, " " * BRACKET_W, blanks)
            return
        style = Style(fg=color, attr=TextAttribute.BOLD)
        ctx.draw_text(int(band_left), y, "[", style)
        ctx.draw_text(int(band_right) - BRACKET_W, y, "]", style)

    # --- events --------------------------------------------------------------

    def menu_anchor(self, index: int) -> tuple[float, float]:
        """Where row ``index``'s context menu opens from the keyboard, in screen
        base units: just under the row — the inverse of :meth:`_row_at`. A row
        scrolled out of view falls back to the top of the listing, so the menu
        never opens off the pane. (The directory's menu hangs from the path bar
        instead; see ``PaneHeader.menu_anchor``.)"""
        ax, ay, _aw, ah = self._abs
        x = ax + 1.0
        y = ay + self._margin_y + (index - self.offset + 1) * self._pitch
        if ay < y <= ay + ah:
            return x, y
        return x, ay + self._margin_y

    def row_rect(self, index: int) -> tuple[float, float, float, float] | None:
        """Row ``index``'s rect ``(x, y, w, h)`` in screen base units, for a
        popover to point at (the share sheet); None when the row is scrolled
        out of view."""
        ax, ay, aw, ah = self._abs
        y = ay + self._margin_y + (index - self.offset) * self._pitch
        if ay <= y and y + self._pitch <= ay + ah:
            return ax, y, aw, self._pitch
        return None

    def _row_at(self, event: Event) -> int:
        """The row index under ``event``'s pointer, or ``-1`` where there is no
        row: past the last one, or anywhere in an empty pane. The scroll offset
        puts the pointer in the listing and the top inner margin takes the
        chrome off, so a pointer maps to the row it is actually over."""
        index = int(self.offset + max(0.0, (event.y or 0.0) - self._margin_y) / self._pitch)
        return index if 0 <= index < len(self.pane["files"]) else -1

    # --- the scrollbar (#589) -------------------------------------------------

    def _in_bar(self, event: Event) -> bool:
        if self._bar is None:
            return False
        x, top, h, _count = self._bar
        y = event.y or 0.0
        return (event.x or 0.0) >= x and top <= y < top + h

    def _thumb(self) -> tuple[float, float]:
        """The thumb's ``(top, height)``, as :meth:`draw` drew it."""
        _x, top, h, count = self._bar
        th = min(h, max(1.0, h * h / count))
        span = count - h
        pos = self.offset * self._pitch / span if span > 0 else 0.0
        return top + max(0.0, min(1.0, pos)) * (h - th), th

    def _bar_press(self, event: Event) -> None:
        """A press on the scrollbar: grab the thumb, or page toward the press
        when it lands on the track, as every scrollbar does."""
        _x, _top, h, _count = self._bar
        y = event.y or 0.0
        t0, th = self._thumb()
        if t0 <= y < t0 + th:
            self._bar_grab = y - t0
        else:
            self._bar_grab = None
            self.scroll_by(h if y >= t0 + th else -h)

    def _bar_drag(self, event: Event) -> None:
        _x, top, h, count = self._bar
        _t0, th = self._thumb()
        travel = h - th
        if travel <= 0:
            return
        pos = ((event.y or 0.0) - self._bar_grab - top) / travel
        self.offset = max(0.0, min(1.0, pos)) * max(0.0, count - h) / self._pitch

    # --- accessibility ---------------------------------------------------------

    def accessible(self):
        """What the pane shows, for assistive tools, UI automation and AI
        agents (PuiKit's ``Widget.accessible``, asked only when one of them
        reads the window): the directory, and the rows on the screen with their
        whole name, the mark and the cursor. Read off the drawing it would be
        a line of columns, with the extension apart from its name."""
        # New after PuiKit 1.60, as is the call to this method.
        from puikit import Accessible, AccessiblePart, Rect

        files = self.pane["files"]
        cursor, marked = self.pane["focused_index"], self.pane["selected_files"]
        first = max(0, int(self.offset))
        last = min(len(files), int(math.ceil(self.offset + self._view_h)))
        parts = []
        for i in range(first, last):
            entry = files[i]
            name = str(entry)
            parts.append(AccessiblePart(
                Rect(0.0, self._margin_y + (i - self.offset) * self._pitch,
                     float("inf"), self._pitch),
                label=self._display_name(entry), value=self._columns_text(entry) or None,
                selected=name in marked, current=i == cursor, key=name))
        return Accessible("list", label=str(self.pane.get("path", "")), parts=parts)

    def _columns_text(self, entry) -> str:
        """A row's value columns as one line: "12.3K  26-12-18 19:44"."""
        plan, records, store = self._shown_columns
        info = self._info(entry)
        record = records.get(str(entry))
        if record is None or store is None:
            return "  ".join(t for t in (info.get("size_str"), info.get("date_str")) if t)
        value_of, row_for, entry_factory = self._row_access(entry, record, store)
        texts = ("".join(c.text for c in layouts.render(
                     p.resolved, value_of(p.col.attr), row_for(p.attr), entry_factory)).strip()
                 for p in plan if p.kind == "value")
        return "  ".join(t for t in texts if t)

    def handle_event(self, event: Event) -> bool:
        if event.type is _CONTEXT_MENU:
            # A long press asks for the menu a right click opens.
            event = replace(event, type=EventType.MOUSE_CLICK, button="right")
        if event.type is EventType.MOUSE_SCROLL:
            # A precise (trackpad) scroll carries a sub-unit delta; a plain wheel
            # moves one row per notch. The viewport moves; the cursor does not.
            amount = event.hints.get("scroll_units")
            if amount is None:
                self.offset -= float(event.scroll)    # a notch is a row, however tall
            else:
                self.scroll_by(-amount)
            return True
        if event.type is EventType.MOUSE_DOWN and event.button == "left":
            if self._in_bar(event):
                # The scrollbar takes the gesture whole: no row is clicked or
                # dragged out by a press that landed on it.
                self._press_in_bar = True
                self._press_index = -1
                self._bar_press(event)
                return True
            self._press_in_bar = False
            # Arm a possible drag: remember the row and press point. The click is
            # still synthesized by the Panel on release (so plain clicks keep
            # selecting); a drag only starts if the pointer travels far enough.
            self._press_index = self._row_at(event)
            self._click_count = self._clicks.press(self._press_index)
            self._press_xy = (event.x or 0.0, event.y or 0.0)
            self._dragging = False
            return False  # don't consume: let the press→click gesture run
        if event.type is EventType.MOUSE_DRAG and event.button == "left":
            if self._press_in_bar:
                if self._bar_grab is not None and self._bar is not None:
                    self._bar_drag(event)
                return True
            if (not self._dragging and self._press_index >= 0 and self.on_drag is not None):
                dx = abs((event.x or 0.0) - self._press_xy[0])
                dy = abs((event.y or 0.0) - self._press_xy[1])
                if dx + dy >= DRAG_THRESHOLD:
                    # Threshold crossed: hand off to a native OS file drag. Fire
                    # once; the native session then captures the mouse, so no
                    # further MOUSE_DRAGs arrive until the next press.
                    self._dragging = True
                    self._clicks.note_drag()
                    self.on_drag(self._press_index, event)
                    return True
            return False
        if event.type is EventType.MOUSE_UP and event.button == "left":
            self._press_index = -1
            self._dragging = False
            self._bar_grab = None
            return False
        if event.type is EventType.MOUSE_CLICK and event.button == "left":
            # Reported even with no row under the pointer (-1): clicking the
            # empty space below a short listing is still a click on *this* pane,
            # and it is how a pane showing an empty directory can be reached at
            # all with the mouse (#371).
            if self._press_in_bar:
                self._press_in_bar = False
                return True
            if self.on_click is not None:
                self.on_click(self._row_at(event), event.modifiers, self._click_count)
                return True
        if event.type is EventType.MOUSE_CLICK and event.button in ("back", "forward"):
            if self.on_nav is not None:
                self.on_nav(event.button)
                return True
        if event.type is EventType.MOUSE_CLICK and event.button == "middle":
            if self.on_middle is not None:
                self.on_middle(self._row_at(event))
                return True
        if event.type is EventType.MOUSE_CLICK and event.button == "right":
            # -1 (no row under the pointer) is reported too: it is a click on
            # the directory, and gets the directory's menu.
            index = self._row_at(event)
            if self.on_context is not None:
                rx, ry, *_ = self._abs
                # On a row, the menu hangs just under it — where the keyboard
                # opens it (``menu_anchor``) — rather than from the pointer,
                # which put its first item over the row it is for (#524).
                if index >= 0:
                    y = self._margin_y + (index - self.offset + 1) * self._pitch
                else:
                    y = event.y or 0.0
                self.on_context(index, rx + (event.x or 0.0), ry + y)
                return True
        if event.type is EventType.FILE_DRAG_OVER and self.on_drop_query is not None:
            paths = event.hints.get("paths") or []
            if paths:
                event.hints["effect"] = self.on_drop_query(
                    self._row_at(event), list(paths), event.hints.get("operation"))
            return False   # an answer, not a change: nothing to repaint
        if event.type is EventType.FILE_DROP and self.on_drop is not None:
            # Files dropped onto the pane from another app. Map the drop point to a
            # row so a drop *on a directory* can target it; a drop past the last
            # row (or on empty space) reports -1 → the pane's own directory.
            index = self._row_at(event)
            paths = event.hints.get("paths") or []
            if paths:
                self.on_drop(index, list(paths), event.hints.get("operation"))
                return True
        return False
