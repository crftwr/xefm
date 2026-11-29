"""The control panel (CONTROL_PANEL, xefm/control_panel.py): a second window
of touch controls, opened through backend.create_window."""

import os
import types

import pytest

from xefm import control_panel


def _caps(*names):
    return types.SimpleNamespace(supports=lambda name: name in names)


@pytest.mark.parametrize("setting, caps, expected", [
    ("auto", ("touch", "multi_window"), True),
    ("auto", ("multi_window",), False),        # the desktop: windows, no touch
    ("auto", ("touch",), False),               # touch, but nowhere to open it
    (True, (), True),
    (False, ("touch", "multi_window"), False),
])
def test_wanted_is_a_capability_test(setting, caps, expected):
    config = types.SimpleNamespace(CONTROL_PANEL=setting)
    assert control_panel.wanted(config, _caps(*caps)) is expected


def test_wanted_defaults_to_auto():
    assert control_panel.wanted(types.SimpleNamespace(), _caps("touch", "multi_window"))


@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    for name in ("a.txt", "b.txt", "c.txt"):
        open(os.path.join(root, name), "w").close()
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


def _window_text(panel):
    return "\n".join("".join(row) for row in panel.window.snapshot())


def _opened(app):
    panel = control_panel.ControlPanel(app)
    assert panel.open()
    return panel


def test_opens_a_secondary_window_with_the_pages(app):
    panel = _opened(app)
    text = _window_text(panel)
    assert "Navigate" in text and "Operate" in text and "Activity" in text
    assert "a.txt" in text                    # the focused entry of a pane


def test_a_button_runs_its_action_and_both_windows_follow(app):
    from puikit import Event, EventType

    panel = _opened(app)
    view = panel.view
    before = app.active_pane()["focused_index"]
    hit = next(h for h in view._hits if h[4] == ("action", "cursor_down"))
    x, y = hit[0] + hit[2] / 2, hit[1] + hit[3] / 2
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert app.active_pane()["focused_index"] == before + 1
    assert "b.txt" in _window_text(panel)     # repainted with the new cursor


def test_a_swipe_turns_the_page(app):
    from puikit import Event, EventType

    panel = _opened(app)
    panel._on_event(Event(EventType.MOUSE_DOWN, x=30, y=6, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=10, y=6, button="left"))
    assert panel.view.page == 1
    assert "Rename" in _window_text(panel)


def test_main_window_repaints_reach_the_panel(app):
    panel = _opened(app)
    app.active_pane()["focused_index"] = 2
    app.panel.render()
    assert "c.txt" in _window_text(panel)


def _tap_key(panel, value):
    from puikit import Event, EventType
    view = panel.view
    hit = next(h for h in view._hits if h[4][0] == "keyboard" and h[4][1][1] == value)
    x, y = hit[0] + hit[2] / 2, hit[1] + hit[3] / 2
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def test_the_keyboard_types_into_the_main_window(app, monkeypatch):
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    panel.view.page = control_panel.KEYBOARD_PAGE
    panel.render()
    _tap_key(panel, "a")
    _tap_key(panel, "shift")
    _tap_key(panel, "1")          # Shift-1 types "!"
    _tap_key(panel, "ctrl")
    _tap_key(panel, "c")          # a chord: no text
    _tap_key(panel, "backspace")
    assert [(e.key, e.char, e.modifiers) for e in sent] == [
        ("a", "a", frozenset()), ("!", "!", frozenset()),
        ("c", None, frozenset({"ctrl"})), ("backspace", None, frozenset())]


def test_the_keyboard_comes_up_while_the_main_window_takes_text(app, monkeypatch):
    import types as _types
    panel = _opened(app)
    panel.view.page = 1
    field = _types.SimpleNamespace(wants_text_input=True)
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: field)
    panel.render()
    assert panel.view.page == control_panel.KEYBOARD_PAGE
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: None)
    panel.render()
    assert panel.view.page == 1     # back where it was


def _centre(view, what):
    hit = next(h for h in view._hits if h[4] == what)
    return hit[:4], hit[0] + hit[2] / 2, hit[1] + hit[3] / 2


def test_a_button_shows_pressed_while_the_finger_is_on_it(app):
    from puikit import Event, EventType

    panel = _opened(app)
    rect, x, y = _centre(panel.view, ("action", "cursor_down"))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    assert panel.view._pressed == rect
    pressed_hits = list(panel.view._hits)   # drawn pressed, same layout
    assert any(h[:4] == rect for h in pressed_hits)
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert panel.view._pressed is None


def test_a_cancelled_press_runs_nothing(app):
    # The platform turned the touch into a scroll: a release flagged cancel.
    from puikit import Event, EventType

    panel = _opened(app)
    before = app.active_pane()["focused_index"]
    _rect, x, y = _centre(panel.view, ("action", "cursor_down"))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=-1e6, y=-1e6, button="left",
                          hints={"cancel": True}))
    assert app.active_pane()["focused_index"] == before
    assert panel.view._pressed is None and panel.view.page == 0


def test_sliding_off_a_button_runs_neither(app):
    from puikit import Event, EventType

    panel = _opened(app)
    before = app.active_pane()["focused_index"]
    _r, x, y = _centre(panel.view, ("action", "cursor_down"))
    _r2, x2, y2 = _centre(panel.view, ("action", "cursor_up"))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_DRAG, x=x2, y=y2, button="left"))
    assert panel.view._pressed is None        # the feedback left with the finger
    panel._on_event(Event(EventType.MOUSE_UP, x=x2, y=y2, button="left"))
    assert app.active_pane()["focused_index"] == before


def test_the_log_and_menu_bar_move_to_the_panel(app):
    from xefm.app import LOG_ERROR_SOURCE
    panel = _opened(app)
    assert app._chrome_elsewhere
    # An error while another page shows marks the Activity tab and the status line
    app._log_queue.put((LOG_ERROR_SOURCE, "12:00:00 [Test] ERROR: it broke"))
    app._drain_captured_output()
    assert panel.view.unread == 1
    assert "it broke" in app.status._text()
    # Opening the Activity page puts the log there and clears the mark
    panel.view.page = control_panel.ACTIVITY_PAGE
    panel.render()
    assert panel._log_rect is not None and panel.view.unread == 0
    assert "it broke" in _window_text(panel)


def test_closing_the_panel_gives_the_chrome_back(app):
    panel = _opened(app)
    panel.window.close()
    panel._on_close()
    assert not app._chrome_elsewhere


@pytest.fixture
def single(app, monkeypatch):
    """A touch device with one screen."""
    monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: True)
    monkeypatch.setattr(app.backend, "screen_frames",
                        lambda: [((0, 0, 768, 432), (0, 0, 768, 432))], raising=False)
    sizes = []
    panel = _opened(app)
    monkeypatch.setattr(panel.window, "resize_to_px", lambda w, h: sizes.append(h), raising=False)
    return panel, sizes


def test_one_screen_folds_the_panel_to_a_row(single):
    panel, sizes = single
    assert panel.compact
    text = _window_text(panel)
    assert "Copy" in text and "Commands" in text and "More" in text
    assert "Navigate" not in text


def test_more_opens_it_up_and_the_fold_button_closes_it(single, app):
    from puikit import Event, EventType
    panel, sizes = single
    _rect, x, y = _centre(panel.view, ("expand", None))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert panel.expanded and sizes[-1] > 0
    full = sizes[-1]
    _rect, x, y = _centre(panel.view, ("collapse", None))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert panel.compact and sizes[-1] < full


def test_typing_opens_it_up_and_folds_it_back(single, app, monkeypatch):
    panel, sizes = single

    class Field:
        wants_text_input = True
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: Field())
    panel.render()
    assert panel.expanded and panel.view.page == control_panel.KEYBOARD_PAGE
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: None)
    panel.render()
    assert panel.compact


def test_two_screens_never_fold(app):
    panel = _opened(app)
    assert not panel.single and not panel.compact
