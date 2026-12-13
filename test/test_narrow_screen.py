"""A phone held upright: what gives way on a narrow screen.

Two panes side by side on a portrait phone leave each about twenty columns,
and XeFM Pocket's control panel splits the same width into five buttons. The
pane footer kept its free-space readout and cut the counts to their first
digit ("2"), and the buttons showed a letter and an ellipsis ("C..."). Now
the counts come first - the readout drops its total, then goes - and a button
whose label does not fit shows its icon alone.

Run with: python -m pytest test/test_narrow_screen.py -v
"""

import os
import shutil
import tempfile

import pytest

from puikit.backends import create_backend

from xefm import app as xefm_app
from xefm.state_manager import XeFMStateManager

GB = 1024 ** 3


@pytest.fixture
def app_at():
    made = []

    def make(width):
        tmp = os.path.realpath(tempfile.mkdtemp())
        state = tempfile.mkdtemp()
        for n in ("a", "b"):
            os.mkdir(os.path.join(tmp, n))
        b = create_backend("memory", width=width, height=24)
        b.open()
        app = xefm_app.XeFMApp(b, tmp, tmp, left_provided=True, right_provided=True,
                               state_manager=XeFMStateManager(db_path=os.path.join(state, "s.db")))
        app.file_monitor.stop_monitoring()
        app._settle_listings()
        app.disk_free_total = lambda pane: (int(4.4 * GB), int(5.8 * GB))
        made.append((app, b, tmp, state))
        return app, b

    yield make
    for app, b, tmp, state in made:
        app.file_monitor.stop_monitoring()
        b.close()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(state, ignore_errors=True)


def _footer_line(app, b):
    app.panel.render()
    x, y, w, _h = app._footers["left"].rect
    row = b.snapshot()[int(y)]
    return "".join(row[int(x):int(x + w)])


def test_a_wide_pane_shows_counts_and_the_whole_readout(app_at):
    app, b = app_at(120)
    line = _footer_line(app, b)
    assert "2 dirs, 0 files" in line and "free /" in line


def test_a_narrow_pane_keeps_the_counts_whole(app_at):
    app, b = app_at(44)
    line = _footer_line(app, b)
    assert "2 dirs, 0 files" in line
    assert "free /" not in line


def test_a_row_of_short_buttons_goes_bare_when_one_label_does_not_fit():
    from xefm.control_panel import _ControlPanelView

    class Ctx:
        def __init__(self):
            self.drawn = []

        def measure_text(self, text, style=None):
            return float(len(text))

        def draw_text(self, x, y, text, style=None, **kw):
            self.drawn.append(text)

        def draw_image(self, *a, **k):
            self.drawn.append("icon")

    class Owner:
        class app:
            class backend:
                base_pixel_size = (10.0, 20.0)

    view = _ControlPanelView.__new__(_ControlPanelView)
    view.owner = Owner
    assert view._fits_beside(Ctx(), 20.0, 2.0, "Copy", None)
    assert not view._fits_beside(Ctx(), 7.0, 2.0, "Commands", None)
    assert view._fits_beside(Ctx(), 7.0, 3.0, "Commands", None)    # tall: label below
    ctx = Ctx()
    view._draw_face(ctx, 0, 0, 7.0, 2.0, "Copy", None, object(), bare=True)
    assert ctx.drawn == ["icon"]
    ctx = Ctx()
    view._draw_face(ctx, 0, 0, 20.0, 2.0, "Copy", None, object())
    assert ctx.drawn == ["icon", "Copy"]
