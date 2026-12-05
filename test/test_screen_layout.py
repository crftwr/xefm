"""Which display holds the panes on a two-display device, and swapping them
(xefm/screen_layout.py, XeFM Pocket)."""

import types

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
        main_window=types.SimpleNamespace(update_platform_options=moved.append),
        moved=moved)


def test_unswapped_the_panes_take_the_physically_larger_screen():
    # The bottom screen has more dp at a lower density, but fewer inches.
    small_dense = DeviceScreen("default", (900, 500), inches=(2.0, 1.1), main=True)
    big = DeviceScreen("other", (600, 400), inches=(4.0, 2.6))
    assert screen_layout.plan(_backend(small_dense, big), State()) == "other"


def test_one_screen_has_nothing_to_swap():
    backend = _backend(TOP)
    assert not screen_layout.available(backend)
    assert screen_layout.plan(backend, State()) is None
    assert not screen_layout.available(types.SimpleNamespace())   # no device_screens
    app = types.SimpleNamespace(backend=backend, state_manager=State())
    assert not screen_layout.swap(app)
    assert backend.moved == []


def test_the_swapped_screen_wins_while_it_is_there():
    state = State()
    state.set_state(screen_layout.STATE_KEY, {"main": "other"})
    assert screen_layout.plan(_backend(TOP, BOTTOM), state) == "other"
    state.set_state(screen_layout.STATE_KEY, {"main": "gone"})
    assert screen_layout.plan(_backend(TOP, BOTTOM), state) == "default"
    # Kept before both screens were always used: the screen still counts.
    state.set_state(screen_layout.STATE_KEY, {"main": "other", "dual": False})
    assert screen_layout.plan(_backend(TOP, BOTTOM), state) == "other"


def test_place_main_moves_the_panes_only_when_they_are_elsewhere():
    state = State()
    backend = _backend(TOP, BOTTOM)
    app = types.SimpleNamespace(backend=backend, state_manager=state)
    assert not screen_layout.place_main(app)                      # already on the larger
    state.set_state(screen_layout.STATE_KEY, {"main": "other"})
    assert screen_layout.place_main(app)
    assert backend.moved == [{"android": {"screen": "other"}}]


def test_swap_puts_the_panes_on_the_screen_they_are_not_on_and_keeps_it():
    state = State()
    backend = _backend(TOP, BOTTOM)                               # panes on "default"
    app = types.SimpleNamespace(backend=backend, state_manager=state)
    assert screen_layout.swap(app)
    assert state.get_state(screen_layout.STATE_KEY) == {"main": "other"}
    assert backend.moved == [{"android": {"screen": "other"}}]
    # The screens' report now lists "other" first: the next swap goes back.
    moved_back = _backend(BOTTOM, TOP)
    app.backend = moved_back
    assert screen_layout.swap(app)
    assert state.get_state(screen_layout.STATE_KEY) == {"main": "default"}
    assert moved_back.moved == [{"android": {"screen": "default"}}]
