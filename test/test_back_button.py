"""The platform's Back button (Android, PuiKit key "back").

It closes what is on top - a dialog, a viewer, the incremental search - as
Escape would. On the file list (or a session's screen) there is nothing to
close, so it is the system's Back: the main window hides and XeFM keeps
running.
"""

import os

import pytest
from puikit import Event, EventType


@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    open(os.path.join(root, "a.txt"), "w").close()
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


def _back(app):
    app.on_event(Event(EventType.KEY, key="back"))


def test_on_the_file_list_back_hides_the_window(app):
    assert app.backend.is_main_window_visible()
    _back(app)
    assert not app.backend.is_main_window_visible()


def test_over_a_dialog_back_closes_it_and_the_window_stays(app):
    app._menu("help")
    assert app.panel.has_layers
    _back(app)
    assert not app.panel.has_layers
    assert app.backend.is_main_window_visible()


def test_shoulder_taps_step_through_the_window_tabs(app):
    from xefm import actions as A
    assert app.keys.is_action_for_event(Event(EventType.KEY, key="r1"), "next_screen",
                                        context=A.COMMON)
    assert app.keys.is_action_for_event(Event(EventType.KEY, key="l1"), "prev_screen",
                                        context=A.COMMON)
