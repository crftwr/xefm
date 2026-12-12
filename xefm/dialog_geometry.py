"""Geometry (and shared chrome) for pane-anchored dialogs.

A picker that acts on one pane (filter, favorites, drives, an input prompt) is
anchored over that pane so the user can see which side it targets. It reads as
belonging to the pane by being *centered over it*, but its width is independent
of the pane: a narrow pane (splitter dragged over) must not shrink the dialog.
The box keeps its own desired width and just leans over its target pane.

This module also owns :func:`draw_title_bar` and :func:`draw_hint_row`, the one
place every XeFM modal draws its two chrome bands, so they look identical across
the input, filter-list, scroll, and batch-rename dialogs. The two are mirrors:
a bold title above a frame-connecting rule at the top, a muted line of keys
below one at the bottom, and the content framed between them.
"""

from __future__ import annotations

from typing import Any

from puikit.backend import Style, TextAttribute

from xefm.hint_bar import draw_hints, draw_touch_bar, touch_bar_height


#: How every XeFM modal enters. Defined once here — the module that already owns
#: the shared modal chrome — so the app has a single opening gesture rather than
#: nine call sites drifting apart.
#:
#: A ``scale`` that also fades ("materialize"): the box grows from 92% to full
#: size around its own center while fading in. 92% rather than something deeper
#: because a modal is *already* the focus — the motion is there to say "this
#: arrived", not to make the user watch it travel.
#:
#: ``ease_out_expo`` is what makes it read as engineered rather than floaty:
#: ~90% of the growth happens in the first third of the duration and then it
#: glides in, so the dialog snaps to attention and settles. This is the curve the
#: Sci-Fi theme's tactical-HUD look is built on, but it suits every theme, so it
#: is the app-wide default rather than a per-theme one.
#:
#: On a terminal none of this is composited: the Panel's 2-frame policy renders
#: the same intent as one inset frame then the full box, and deliberately ignores
#: the curve (an eased midpoint would collapse the intermediate frame onto the
#: target). The app states the intent once and never branches.
_OPEN_TRANSITION = {
    "transition": "scale",
    "from_scale": 0.92,
    "fade": True,
    "easing": "ease_out_expo",
}

#: The progress and task dialogs open a little faster than pickers: they come up
#: in answer to a command already given, so a shorter beat keeps them from
#: feeling like they lag behind the keystroke. (The full-window viewers fade
#: instead - see VIEWER_FADE_IN_MS.)
OPEN_MS_DIALOG = 180
OPEN_MS_VIEWER = 140


def tap_height(where: Any) -> float:
    """The least height of a row a finger taps, in base units - PuiKit's
    ``tap_height`` of a draw context, a layout context or a Panel: 0.0 where
    nothing is tapped, on a character grid, and with a PuiKit that predates
    it."""
    return float(getattr(where, "tap_height", 0.0) or 0.0)


def tap_pitch(where: Any, height: float) -> float:
    """``height`` raised to :func:`tap_height` where that is taller: a row's
    pitch on a touch screen."""
    return max(height, tap_height(where))


def fit_pitch(pitch: float, least: float, rows: int, overflow: float) -> float:
    """A row pitch for a box ``overflow`` base units taller than the screen
    has room for: ``pitch`` lowered so ``rows`` rows give the room back, but
    never under ``least``, the pitch a pointer gets. A box that fits keeps
    ``pitch``."""
    if overflow <= 0 or rows <= 0:
        return pitch
    return max(least, pitch - overflow / rows)


#: The height, in text-grid rows, a dialog is given at least where the window
#: has room for it, whatever share of the window it takes (#1155: on a
#: handheld's short screen, 60% of it left History four rows).
DIALOG_MIN_ROWS = 20.0
#: The room a dialog keeps above and below it when it grows to that height.
DIALOG_MARGIN = 1.0


def dialog_height(sh: float, share: float, least: float,
                  content: float | None = None) -> float:
    """A dialog's height in a window ``sh`` base units high: ``content`` (as
    tall as it needs; None for a list, which fills what it is given), at
    least ``least``, and at most a ``share`` of the window - or
    :data:`DIALOG_MIN_ROWS` where that share is less, as much of it as fits
    with :data:`DIALOG_MARGIN` above and below. A desktop window keeps its
    share; a short one (a phone, a handheld, a small window) gets the rows
    a list needs."""
    most = max(sh * share, min(DIALOG_MIN_ROWS, sh - 2 * DIALOG_MARGIN))
    h = most if content is None else min(most, content)
    return min(sh, max(least, h))


def panel_size(panel: Any) -> tuple[float, float]:
    """The extent of ``panel``'s own window, in base units.

    ``panel.backend.size_units`` answers for whichever window's event handler
    is running: on XeFM Pocket's two screens, a dialog opened from the menu
    bar on the bottom screen was sized for the bottom screen. PuiKit's
    ``Panel.size_units`` answers for the Panel's window from anywhere; an
    older PuiKit without it (or a stand-in panel in a test) falls back to the
    backend's."""
    if isinstance(getattr(type(panel), "size_units", None), property):
        return panel.size_units
    return panel.backend.size_units


def animate_open(panel: Any, widget: Any, duration_ms: int = OPEN_MS_DIALOG) -> bool:
    """Play the standard XeFM modal entrance for ``widget`` on ``panel``.

    A theme may opt out of the entrance entirely with ``dialog_effect=False``
    (carried in ``Theme.extras``) — for a look whose physical metaphor has no
    room for a box that grows, such as Segment LCD, where a modal simply
    switches on. Reading it here rather than at the nine call sites keeps the
    per-theme choice a data change, matching ``text_effect``.

    Returns whether a transition was actually scheduled — ``False`` on a still
    backend, under reduced motion, or when the theme opted out, where the widget
    is simply already in its final state on the next render.
    """
    if not _dialog_effect(panel):
        return False
    return panel.animate(widget, hints={**_OPEN_TRANSITION, "duration_ms": duration_ms})


#: A full-window viewer replaces the screen rather than growing out of it: a
#: scale shows the window's edge and gives away that the viewer is a box laid
#: over the file manager. So it only fades, crossing what it covers: the screen
#: going away fades out quickly, the one arriving fades in over the usual beat.
#: Both ways, opening and closing.
VIEWER_FADE_IN_MS = 180
VIEWER_FADE_OUT_MS = 70


def _beneath(panel: Any, layer: Any) -> list:
    """What ``layer`` covers (``Panel.beneath``): the screen before it came up."""
    return panel.beneath(layer)


def animate_viewer_open(panel: Any, viewer: Any) -> bool:
    """Open a full-window viewer already pushed as a layer: it fades in while
    what it covers - the file manager, or the viewer it was opened from -
    fades out quickly. Returns whether it plays."""
    if not _dialog_effect(panel):
        return False
    if not panel.animate(viewer, hints={"transition": "fade",
                                        "duration_ms": VIEWER_FADE_IN_MS}):
        return False
    for widget in _beneath(panel, viewer):
        panel.animate(widget, hints={"transition": "fade", "out": True,
                                     "duration_ms": VIEWER_FADE_OUT_MS})
    return True


def close_viewer(panel: Any, viewer: Any, finish: Any) -> None:
    """Close a full-window viewer opened by :func:`animate_viewer_open`: it
    fades out quickly while the screen it returns to fades in, and ``finish``
    (which removes the layer) runs once it has faded.

    Without motion - a still backend, reduced motion, ``dialog_effect=False`` -
    ``finish`` runs at once. A second call while it is leaving does nothing."""
    if getattr(viewer, "_closing", False):
        return
    viewer._closing = True
    beneath = _beneath(panel, viewer)  # while it is still in the stack
    played = _dialog_effect(panel) and panel.animate(viewer, hints={
        "transition": "fade", "out": True, "duration_ms": VIEWER_FADE_OUT_MS,
        "on_complete": finish})
    if not played:
        finish()
        return
    for widget in beneath:
        panel.animate(widget, hints={"transition": "fade",
                                     "duration_ms": VIEWER_FADE_IN_MS})


#: Set while :func:`no_motion` holds: modals open and close without moving.
_STILL = [0]


class no_motion:
    """While held, viewers and dialogs open and close at once, as with
    ``dialog_effect=False``: what one command replaces must be gone before
    what replaces it arrives (``xefmctl view`` over a viewer already open,
    #952), not fading out underneath it."""

    def __enter__(self):
        _STILL[0] += 1
        return self

    def __exit__(self, *exc):
        _STILL[0] -= 1
        return False


def _dialog_effect(panel: Any) -> bool:
    """Whether the theme lets modals move at all (``dialog_effect``)."""
    if _STILL[0]:
        return False
    theme = getattr(panel, "theme", None)
    extras = getattr(theme, "extras", None) if theme is not None else None
    return extras is None or bool(extras.get("dialog_effect", True))


def pane_anchored_box(
    desired_w: float,
    screen_w: float,
    region: tuple[float, float],
    *,
    margin: float = 2.0,
) -> tuple[float, float]:
    """Return ``(w, x)`` in base units for a dialog anchored over the pane whose
    column span is ``region`` (its ``(x, width)``).

    The width is ``desired_w`` regardless of the pane's width — the splitter
    position never changes the dialog's size — subject only to an on-screen cap
    that keeps a ``margin`` on each side. The box is centered on the pane's
    center so it leans over the pane it acts on (near a screen edge the on-screen
    clamp shifts it inward, but it stays over its target pane rather than the
    other)."""
    region_x, region_w = region
    w = min(desired_w, max(1.0, screen_w - 2.0 * margin))
    center = region_x + region_w / 2.0
    if w >= screen_w - 2.0 * margin:
        # Too wide to keep both margins: center it in the whole window.
        x = max(0.0, (screen_w - w) / 2.0)
    else:
        x = max(margin, min(center - w / 2.0, screen_w - w - margin))
    return w, x


# Vector (GUI) title-bar metrics, in base units. On a character grid the title
# and the rule each need a whole cell (title on row ``y``, rule on ``y+1``,
# content on ``y+2``). On a vector backend those full base-unit rows read as an
# airy, over-tall header with the proportional title floating in its cell, so the
# bar is sized to the *measured* title line instead: a small equal pad above and
# below the title's line box (so it reads balanced and thin), then the rule, then
# the content a gap below.
_GUI_TITLE_PAD = 0.18     # equal pad above/below the title line box
_GUI_CONTENT_GAP = 0.65   # gap from the rule down to the first content row


def gui_title_bar_height(ctx: Any, title_style: Any) -> float:
    """Height (base units) of the vector title bar: the title line box framed by
    an equal pad above and below. Shared with a dialog's size calculation so the
    box reserves exactly what :func:`draw_title_bar` draws."""
    return ctx.line_height(title_style) + 2.0 * _GUI_TITLE_PAD


def title_content_top(lc: Any, y: float = 1.0) -> float:
    """The first content row under a title bar drawn at ``y`` — what
    :func:`draw_title_bar` returns — from a ``LayoutContext``, so a dialog can
    size its box before it is shown (``panel.layout_context()``)."""
    if lc.vector_shapes:
        title_h = lc.measure_line_height(Style(attr=TextAttribute.BOLD))
        return title_h + 2.0 * _GUI_TITLE_PAD + _GUI_CONTENT_GAP
    return y + 2.0


def draw_title_bar(
    ctx: Any,
    title: str,
    *,
    surface_bg: Any,
    border: Any,
    y: float = 1.0,
) -> float:
    """Draw a modal's title bar and return the first content row.

    The bar is a bold ``title`` with a frame-connecting rule just beneath it, so
    the title reads as a distinct band separated from the content instead of
    floating above it. The rule joins the box frame at both ends (tee glyphs on a
    grid, a full-width stroke on a vector backend) and is drawn in ``border`` (the
    popup frame color) on the dialog surface — ``surface_bg`` both pins the title
    to that surface and backs the rule so it never sits on the layer's default
    (darker) fill. On a grid the title, rule, and content take whole rows
    (``y``, ``y+1``, ``y+2``); on a vector backend the bar is sized to the measured
    title line (see the ``_GUI_*`` metrics) so it is thin and vertically balanced."""
    title_style = Style(bg=surface_bg, attr=TextAttribute.BOLD)
    rule_style = Style(fg=border, bg=surface_bg)
    if ctx.vector_shapes:
        # Center the title's line box in the bar: an equal pad above and below,
        # the rule at the bar's bottom edge, content a small gap under it.
        ctx.draw_text(2, _GUI_TITLE_PAD, title, title_style)
        rule_y = gui_title_bar_height(ctx, title_style)
        ctx.draw_frame_divider(rule_y, style=rule_style)
        return rule_y + _GUI_CONTENT_GAP
    ctx.draw_text(2, y, title, title_style)
    ctx.draw_frame_divider(y + 1.0, style=rule_style)
    return y + 2.0


def hint_style(ctx: Any, surface_bg: Any) -> Any:
    """The hint bar's text style: muted, on the dialog surface. Built here rather
    than at each call site because the bar's *height* is measured from it, the
    way the title bar's is measured from the title's."""
    theme = ctx.theme
    return Style(fg=theme.muted_text if theme else None, bg=surface_bg)


def gui_hint_bar_height(ctx: Any, style: Any) -> float:
    """Height (base units) of the vector hint bar — the title bar's mirror: the
    hint's line box framed by the same equal pad above and below, so the two
    bands read as a matched pair rather than one being visibly heavier. On a
    touch device the band is a row of buttons, a touch bar's height
    (:func:`~xefm.hint_bar.touch_bar_height`)."""
    line = ctx.line_height(style) + 2.0 * _GUI_TITLE_PAD
    touch_h = touch_bar_height(ctx)
    return max(line, touch_h) if touch_h is not None else line


#: Rows the hint band claims at the foot of the box: the rule, the line of keys,
#: and the bottom border. The mirror of the three a grid spends on the header
#: (border, title, rule), and the reserve a dialog that sizes itself *up front*
#: — Sort, Choice, Compare & Select, the input prompt — has to add to its content
#: height, since those never measure a stretchy body against
#: :func:`hint_content_bottom`. A vector band is shorter than this (it is sized
#: to a measured line box), so the grid figure is the safe reserve for both.
HINT_ROWS = 3.0


def hint_content_bottom(ctx: Any, surface_bg: Any) -> float:
    """The y a modal's content must stop at, above its hint bar.

    **Exclusive**: this is the row the band's *rule* is drawn on, so the last
    row of content goes at ``hint_content_bottom(...) - 1``, and a box sized as
    though this row were usable loses its last line without saying so. Two
    dialogs shipped that way — the single-field prompt's validation error and
    the Connect to Server wait's message — which is why the rule is written
    down here rather than rediscovered at each call site.

    The mirror of what :func:`draw_title_bar` returns: the content lives between
    the two rules, a ``_GUI_CONTENT_GAP`` clear of each on a vector backend and
    flush against the rule row on a grid, which spends no fractions of a row."""
    _wu, hu = ctx.size_units
    if ctx.vector_shapes:
        bar_h = gui_hint_bar_height(ctx, hint_style(ctx, surface_bg))
        return hu - bar_h - _GUI_CONTENT_GAP
    return hu - HINT_ROWS  # bottom border, hint row, rule


def draw_hint_row(ctx: Any, hints: Any, *, surface_bg: Any, border: Any,
                  x: float = 2.0, right: str = "", owner: Any = None) -> list:
    """Draw a modal's key hint as a bar pinned to the bottom of the box — the
    mirror of :func:`draw_title_bar`, and the one place every XeFM modal names
    its keys.

    Same construction, upside down: a frame-connecting rule, then the muted line
    of keys in the band beneath it, hard against the bottom border. A modal is
    then framed by two matched bands — what it is at the top, what it answers to
    at the bottom — with the content between them, instead of a hint floating in
    the client area with nothing to separate it from the content above.

    ``right`` is an optional second reading pinned to the band's right end — the
    Tip of the Day's position counter, the only thing a modal says down here that
    is not a key. It keeps its whole width and the keys are elided against it, so
    a narrow box drops the tail of the line rather than running the two together
    or under its own frame.

    ``hints`` is the line of :class:`~xefm.hint_bar.Hint` parts (or a plain
    string, a state such as a type-ahead buffer), drawn and clicked as every
    hint line is (:func:`~xefm.hint_bar.draw_hints`): the click targets drawn
    are returned, for the modal's mouse handling to hand to
    :func:`~xefm.hint_bar.click_hint`. On a touch device the band is
    ``owner``'s touch bar instead (:func:`~xefm.hint_bar.draw_touch_bar`):
    buttons, a swipe, the keyboard button - answered by the same
    ``click_hint``, so no targets of its own come back."""
    wu, hu = ctx.size_units
    style = hint_style(ctx, surface_bg)
    rule_style = Style(fg=border, bg=surface_bg)
    right_w = (ctx.measure_text(right) + 2.0) if right else 0.0
    if ctx.vector_shapes and owner is not None and touch_bar_height(ctx) is not None:
        band_h = gui_hint_bar_height(ctx, style)
        rule_y = hu - band_h
        ctx.draw_frame_divider(rule_y, style=rule_style)
        right_x = wu - x - (ctx.measure_text(right) if right else 0.0)
        draw_touch_bar(ctx, owner, x - 1.0, rule_y, max(1.0, wu - 2 * x + 2.0 - right_w), band_h,
                       hints, base=surface_bg)
        if right:
            ctx.draw_text(right_x, rule_y + (band_h - 1.0) / 2.0, right, style)
        return []
    if ctx.vector_shapes:
        # Center the hint's line box in the bar, the rule at the bar's top edge —
        # draw_title_bar's own layout, reflected.
        rule_y = hu - gui_hint_bar_height(ctx, style)
        text_y = rule_y + _GUI_TITLE_PAD
        ctx.draw_frame_divider(rule_y, style=rule_style)
    else:
        text_y = hu - 2.0
        ctx.draw_frame_divider(hu - HINT_ROWS, style=rule_style)
    hits = draw_hints(ctx, x, text_y, hints, avail=max(1.0, wu - 2 * x - right_w),
                      muted=style, base=surface_bg)
    if right:
        ctx.draw_text(wu - x - ctx.measure_text(right), text_y, right, style)
    return hits
