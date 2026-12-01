"""Which screen holds the panes on a two-screen device, and one screen or two
(xefm/screen_layout.py, XeFM Pocket)."""

import os
import types

import pytest

from puikit import DeviceScreen

from xefm import screen_layout

TOP = DeviceScreen("default", (768, 432), inches=(4.8, 2.7), main=True)
BOTTOM = DeviceScreen("other", (472, 411), inches=(2.95, 2.57))


class State:
    def __init__(self):
        self.values = {}

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value):
        self.values[key] = value


def _backend(*screens):
    moved = []
    return types.SimpleNamespace(
        device_screens=lambda: list(screens),
        update_platform_options=lambda platform_options=None: moved.append(platform_options),
        moved=moved)


def test_unchosen_the_panes_take_the_physically_larger_screen():
    # The bottom screen has more dp at a lower density, but fewer inches.
    small_dense = DeviceScreen("default", (900, 500), inches=(2.0, 1.1), main=True)
    big = DeviceScreen("other", (600, 400), inches=(4.0, 2.6))
    assert screen_layout.plan(_backend(small_dense, big), State()) == ("other", True)


def test_one_screen_has_nothing_to_choose():
    backend = _backend(TOP)
    assert not screen_layout.available(backend)
    assert screen_layout.plan(backend, State()) == (None, True)
    assert not screen_layout.available(types.SimpleNamespace())   # no device_screens


def test_the_choice_wins_while_its_screen_is_there():
    state = State()
    state.set_state(screen_layout.STATE_KEY, {"main": "other", "dual": False})
    assert screen_layout.plan(_backend(TOP, BOTTOM), state) == ("other", False)
    state.set_state(screen_layout.STATE_KEY, {"main": "gone", "dual": False})
    assert screen_layout.plan(_backend(TOP, BOTTOM), state) == ("default", True)


def test_place_main_moves_the_panes_only_when_they_are_elsewhere():
    state = State()
    backend = _backend(TOP, BOTTOM)
    app = types.SimpleNamespace(backend=backend, state_manager=state)
    assert not screen_layout.place_main(app)                      # already on the larger
    screen_layout.save(app, "other", True)
    assert screen_layout.place_main(app)
    assert backend.moved == [{"android": {"screen": "other"}}]


def test_one_screen_chosen_docks_the_panel():
    state = State()
    app = types.SimpleNamespace(backend=_backend(TOP, BOTTOM), state_manager=state)
    assert screen_layout.panel_options(app) is None
    screen_layout.save(app, "default", False)
    assert screen_layout.single(app)
    assert screen_layout.panel_options(app) == {"android": {"display": "main"}}


@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "s.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    yield a
    backend.close()


def test_the_chooser_answers_for_the_screen_it_is_pressed_on(app, monkeypatch):
    monkeypatch.setattr(app.backend, "device_screens", lambda: [TOP, BOTTOM], raising=False)
    answers = []
    assert screen_layout.choose(app, lambda main, dual: answers.append((main, dual)))
    boxes = [layer for layer in _layers(app.panel)]
    assert boxes, "a box on the panes' screen"
    # The memory backend opens the second window too: a box on each screen.
    other = [w for w in app.backend._windows.values()] if hasattr(app.backend, "_windows") else []
    boxes[-1].press("Only This Screen")
    assert answers == [("default", False)]
    assert all(w.closed for w in other)


def _layers(panel):
    from puikit.widgets.message_box import MessageBox
    return [slot.widget for slot in panel._layers if isinstance(slot.widget, MessageBox)]
