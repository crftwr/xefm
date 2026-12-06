"""The screen edge: room kept inside the widgets along a screen's edges.

On a touch device (XeFM Pocket) a window fills its screen edge to edge, where a
desktop window has a frame, and XeFM's bars and lists ran into the glass. So
the outermost widgets grow inward instead: each one that touches a window edge
keeps :data:`INSET` base heights of its own surface along that edge - its fill
reaches the edge, its content stays off it, and nothing behind the window
shows in the margin.

A window is registered with how to read its size and whether its top edge
counts: the main window's does not, since Android's status bar sits over it
already; the control panel's, on a screen of its own, does. A widget asks
:func:`sides` from its DrawContext - which edges its rectangle touches - or
:func:`inset` for the amount alone, where it knows it lies along an edge.
Nothing changes off a touch device, nor on a character grid.
"""

from __future__ import annotations

from typing import Any, Callable

#: The room kept along a screen edge, in base heights (horizontally the same
#: length, converted to base widths).
INSET = 0.25

#: Registered windows by their Panel: (its size in units, whether its top
#: edge counts).
_windows: dict[int, tuple[Callable[[], tuple[float, float]], bool]] = {}


def register(panel: Any, size: Callable[[], tuple[float, float]], top: bool) -> None:
    """Keep room along ``panel``'s window edges: ``size`` reads the window's
    size in base units, ``top`` says whether its top edge counts."""
    _windows[id(panel)] = (size, top)


def unregister(panel: Any) -> None:
    _windows.pop(id(panel), None)


def room(backend: Any) -> tuple[float, float]:
    """:func:`inset` from the backend itself, where no DrawContext is at hand
    (measuring)."""
    caps = getattr(backend, "capabilities", None)
    if caps is None or not caps.supports("touch") or not caps.supports("vector_shapes"):
        return (0.0, 0.0)
    bw, bh = getattr(backend, "base_pixel_size", (0.0, 0.0))
    return (INSET * bh / bw if bw else 0.0, INSET)


def active(ctx: Any) -> bool:
    """Whether room is kept on the backend ``ctx`` draws for: a touch screen
    with a pixel layout."""
    panel = getattr(ctx, "panel", None)
    backend = getattr(panel, "backend", None)
    caps = getattr(backend, "capabilities", None)
    return bool(caps is not None and caps.supports("touch")
                and getattr(ctx, "vector_shapes", False))


def inset(ctx: Any) -> tuple[float, float]:
    """``(x, y)``: the room along a side edge and along the top or bottom, in
    base units; (0, 0) where none is kept."""
    if not active(ctx):
        return (0.0, 0.0)
    bw, bh = ctx.base_size
    return (INSET * bh / bw if bw else 0.0, INSET)


def sides(ctx: Any) -> tuple[float, float, float, float]:
    """``(left, top, right, bottom)``: the room the widget ``ctx`` draws keeps
    inside the window edges its rectangle touches, in base units."""
    entry = _windows.get(id(getattr(ctx, "panel", None)))
    ix, iy = inset(ctx)
    if entry is None or not (ix or iy):
        return (0.0, 0.0, 0.0, 0.0)
    size, top_counts = entry
    try:
        ww, wh = size()
    except Exception:  # noqa: BLE001 - a closing window: no room
        return (0.0, 0.0, 0.0, 0.0)
    x, y, w, h = ctx.screen_rect
    eps = 0.05
    return (ix if x <= eps else 0.0,
            iy if top_counts and y <= eps else 0.0,
            ix if x + w >= ww - eps else 0.0,
            iy if y + h >= wh - eps else 0.0)
