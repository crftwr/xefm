"""xefm.screen_edge: the room the outermost widgets keep along a touch
screen's edges."""

from types import SimpleNamespace

import pytest

from xefm import screen_edge


class _Caps:
    def __init__(self, touch):
        self.touch = touch

    def supports(self, name):
        return name == "touch" and self.touch or name == "vector_shapes"


def _ctx(panel, rect, vector=True):
    return SimpleNamespace(panel=panel, screen_rect=rect, vector_shapes=vector,
                           base_size=(10.0, 20.0))


def _panel(touch=True):
    return SimpleNamespace(backend=SimpleNamespace(capabilities=_Caps(touch)))


def test_a_widget_keeps_room_only_along_the_edges_it_touches():
    panel = _panel()
    screen_edge.register(panel, lambda: (100.0, 40.0), top=False)
    try:
        ix = screen_edge.INSET * 20.0 / 10.0
        # The left pane's list: the left edge only.
        assert screen_edge.sides(_ctx(panel, (0, 3, 50, 30))) == (ix, 0.0, 0.0, 0.0)
        # A bar along the whole bottom: both sides and the bottom.
        assert screen_edge.sides(_ctx(panel, (0, 38, 100, 2))) == \
            (ix, 0.0, ix, screen_edge.INSET)
        # The top does not count here (Android's status bar is over it).
        assert screen_edge.sides(_ctx(panel, (0, 0, 100, 2)))[1] == 0.0
    finally:
        screen_edge.unregister(panel)


def test_a_window_whose_top_counts():
    panel = _panel()
    screen_edge.register(panel, lambda: (100.0, 40.0), top=True)
    try:
        assert screen_edge.sides(_ctx(panel, (0, 0, 100, 2)))[1] == screen_edge.INSET
    finally:
        screen_edge.unregister(panel)


@pytest.mark.parametrize("touch, vector", [(False, True), (True, False)])
def test_none_off_a_touch_screen_or_on_a_grid(touch, vector):
    panel = _panel(touch)
    screen_edge.register(panel, lambda: (100.0, 40.0), top=True)
    try:
        assert screen_edge.sides(_ctx(panel, (0, 0, 100, 40), vector)) == (0.0,) * 4
    finally:
        screen_edge.unregister(panel)


def test_an_unregistered_window_keeps_none():
    assert screen_edge.sides(_ctx(_panel(), (0, 0, 100, 40))) == (0.0,) * 4
