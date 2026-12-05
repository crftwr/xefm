"""PANE_ARRANGEMENT: the panes one above the other in an upright window.

The default, 'side_by_side', keeps the panes side by side in any window.
With 'auto' they stack while the window is taller than it is wide (a phone
held upright, where side by side leaves each a handful of columns), and go
back side by side when it turns; 'stacked' fixes them one above the other.

Run with: python -m pytest test/test_pane_arrangement.py -v
"""

import os
import shutil
import tempfile

import pytest

from puikit import Event, EventType
from puikit.backends import create_backend

from xefm import app as xefm_app
from xefm.state_manager import XeFMStateManager


@pytest.fixture
def make_app(monkeypatch):
    made = []

    def make(width, height, setting=None):
        tmp = os.path.realpath(tempfile.mkdtemp())
        state = tempfile.mkdtemp()
        b = create_backend("memory", width=width, height=height)
        b.open()
        app = xefm_app.XeFMApp(b, tmp, tmp, left_provided=True, right_provided=True,
                               state_manager=XeFMStateManager(db_path=os.path.join(state, "s.db")))
        app.file_monitor.stop_monitoring()
        app._settle_listings()
        if setting is not None:
            # The config may be shared (a class): put it back after the test.
            monkeypatch.setattr(app.config, "PANE_ARRANGEMENT", setting, raising=False)
            app.on_event(Event(EventType.RESIZE))
        app.panel.render()
        made.append((app, b, tmp, state))
        return app, b

    yield make
    for app, b, tmp, state in made:
        app.file_monitor.stop_monitoring()
        b.close()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(state, ignore_errors=True)


def _rects(app):
    left = app._footers["left"].rect
    right = app._footers["right"].rect
    return left, right


def test_a_wide_window_has_the_panes_side_by_side(make_app):
    app, b = make_app(100, 30)
    left, right = _rects(app)
    assert not app._stacked
    assert left[0] < right[0] and left[1] == right[1]


def test_an_upright_window_keeps_them_side_by_side_by_default(make_app):
    app, b = make_app(30, 40)                    # 30 x 80 cell pixels: upright
    left, right = _rects(app)
    assert not app._stacked
    assert left[0] < right[0] and left[1] == right[1]


def test_auto_stacks_them_upright_and_turning_it_puts_them_back(make_app):
    app, b = make_app(30, 40, setting="auto")    # 30 x 80 cell pixels: upright
    left, right = _rects(app)
    assert app._stacked
    assert left[0] == right[0] and left[1] < right[1]
    assert app._active_pane_region() == (0.0, 30.0)
    b._width, b._height = 100, 30
    app.on_event(Event(EventType.RESIZE))
    left, right = _rects(app)
    assert not app._stacked and left[0] < right[0]


def test_the_setting_fixes_the_arrangement(make_app):
    app, b = make_app(100, 30, setting="stacked")
    assert app._stacked
    app, b = make_app(30, 40, setting="side_by_side")
    assert not app._stacked
