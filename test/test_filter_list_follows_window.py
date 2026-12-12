"""A centered picker follows the window it is open in.

On XeFM Pocket the command palette opens over the file list, and the control
panel below then turns to its keyboard page: the main window shrinks while the
palette is open. Sized once at open, the palette was left taller than the
window, centered off its top, with one row in view. It now keeps the same
share of what is left.

Run with: python -m pytest test/test_filter_list_follows_window.py -v
"""

from puikit import Panel
from puikit.backends.memory_backend import MemoryBackend

from xefm.filter_list_dialog import show_filter_list


def _settle(b, panel):
    for _ in range(40):
        b.run_animation_ticks()
    panel.render()


def test_the_palette_shrinks_and_recenters_with_the_window():
    b = MemoryBackend(width=80, height=40)
    b.open()
    try:
        panel = Panel(b)
        dialog = show_filter_list(panel, ["a", "b", "c"], title="Commands")
        _settle(b, panel)
        r = panel._layers[0].rect
        assert (r.h, r.y) == (24, 8)
        b._width, b._height = 80, 16          # a keyboard came up below
        _settle(b, panel)
        r = panel._layers[0].rect
        # A window that short gets the rows a list needs rather than its
        # share (xefm.dialog_geometry.dialog_height), a margin kept above and
        # below, to the whole cell a grid snaps a layer to.
        from xefm.dialog_geometry import DIALOG_MARGIN
        assert abs(r.h - (16 - 2 * DIALOG_MARGIN)) <= 0.5
        assert r.y >= 0 and r.y + r.h <= 16
        assert dialog in [s.widget for s in panel._layers]
    finally:
        b.close()


def test_a_picker_never_opens_taller_or_wider_than_its_window():
    b = MemoryBackend(width=30, height=6)
    b.open()
    try:
        panel = Panel(b)
        show_filter_list(panel, ["a"], title="Tiny")
        r = panel._layers[0].rect
        assert r.w <= 30 and r.h <= 6 and r.x >= 0 and r.y >= 0
    finally:
        b.close()
