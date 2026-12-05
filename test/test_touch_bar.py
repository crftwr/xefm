"""A status bar on a touch device (xefm.hint_bar's touch bar): its hints are
buttons with icons, a sideways swipe scrolls them whatever the window's
width, and a full-window viewer's bar is one too."""

import pytest
from puikit import Event, EventType

from xefm import hint_bar
from test_control_panel import _touch_app


@pytest.fixture
def narrow(tmp_path):
    """A touch device too narrow for the file manager's hints in one row."""
    app = _touch_app(tmp_path, width=50)
    app.panel.render()
    yield app
    app._settle_listings()
    app.backend.close()
    hint_bar.set_touch(None)


def _gesture(app, *steps):
    for kind, x in steps:
        app.status.pointer(Event(kind, x=x, y=1.0, button="left"))


def test_the_status_bar_is_taller_with_buttons(narrow):
    app = narrow
    assert hint_bar.touch() is not None
    assert app._chrome_bands()[2] == hint_bar.touch().height
    strip = app.status.__dict__["_hint_strip"]
    assert strip._hits and strip._content_w > 40     # more than the bar holds


def test_a_tap_on_a_button_runs_its_action(narrow, monkeypatch):
    app = narrow
    ran = []
    monkeypatch.setattr(app, "_run_action", lambda ctx, action: ran.append(action))
    strip = app.status.__dict__["_hint_strip"]
    x0, y0, _w, _h = strip._rect
    first = strip._hits[0]
    x = x0 + (first.x0 + first.x1) / 2
    _gesture(app, (EventType.MOUSE_DOWN, x), (EventType.MOUSE_UP, x),
             (EventType.MOUSE_CLICK, x))
    assert ran == ["help"]


def test_a_swipe_scrolls_the_buttons_and_runs_nothing(narrow, monkeypatch):
    app = narrow
    ran = []
    monkeypatch.setattr(app, "_run_action", lambda ctx, action: ran.append(action))
    strip = app.status.__dict__["_hint_strip"]
    _gesture(app, (EventType.MOUSE_DOWN, 30.0), (EventType.MOUSE_DRAG, 20.0),
             (EventType.MOUSE_DRAG, 5.0), (EventType.MOUSE_UP, 5.0),
             (EventType.MOUSE_CLICK, 5.0))
    # The row follows the finger from where the swipe set in (the slop).
    assert strip.offset == pytest.approx(25.0 - hint_bar._SWIPE_SLOP) and ran == []
    app.panel.render()
    # Swiped back past the start, it stops there.
    _gesture(app, (EventType.MOUSE_DOWN, 5.0), (EventType.MOUSE_DRAG, 45.0),
             (EventType.MOUSE_UP, 45.0), (EventType.MOUSE_CLICK, 45.0))
    assert strip.offset == 0.0


def test_a_swipe_stops_at_the_last_button(narrow):
    app = narrow
    strip = app.status.__dict__["_hint_strip"]
    _gesture(app, (EventType.MOUSE_DOWN, 40.0), (EventType.MOUSE_DRAG, -400.0),
             (EventType.MOUSE_UP, -400.0), (EventType.MOUSE_CLICK, -400.0))
    assert strip.offset == pytest.approx(strip.max_offset) and strip.offset > 0


def test_a_viewers_status_bar_is_a_touch_bar(narrow):
    from xefm.text_viewer import draw_status_bar, footer_height

    class Owner:
        pass

    drawn = []

    class Ctx:
        size_units = (50.0, 30.0)
        vector_shapes = True
        theme = narrow.panel.theme

        def fill_rect(self, *a, **k):
            pass

        def draw_child(self, widget, x, y, w, h, hints=None):
            drawn.append((x, y, w, h))

    owner = Owner()
    assert footer_height(Ctx()) == hint_bar.touch().height
    hits = draw_status_bar(Ctx(), 27.0, [hint_bar.key("q", "close", icon="close")], owner=owner)
    assert hits == [] and "_hint_strip" in owner.__dict__
    assert drawn and drawn[-1][3] == hint_bar.touch().height


def test_a_swipe_let_go_fast_keeps_going_and_slows(narrow, monkeypatch):
    app = narrow
    strip = app.status.__dict__["_hint_strip"]
    ticks = []
    monkeypatch.setattr(app.panel, "request_animation_ticks", lambda fn: ticks.append(fn) or True)
    clock = [100.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    _gesture(app, (EventType.MOUSE_DOWN, 30.0))
    for x in (28.0, 26.0, 24.0):           # 20 units a second, leftward
        clock[0] += 0.1 / 3
        _gesture(app, (EventType.MOUSE_DRAG, x))
    _gesture(app, (EventType.MOUSE_UP, 24.0))
    assert len(ticks) == 1
    after_drag = strip.offset
    clock[0] += 0.05
    assert ticks[0]() and strip.offset > after_drag
    speed = strip._fling_v
    clock[0] += 0.05
    ticks[0]()
    assert 0 < strip._fling_v < speed            # slowing down
    # A finger on the row stops it.
    _gesture(app, (EventType.MOUSE_DOWN, 10.0))
    assert ticks[0]() is False


def test_an_end_with_more_past_it_shows_a_chevron(narrow):
    app = narrow
    strip = app.status.__dict__["_hint_strip"]
    assert strip.chevrons == (False, True)
    strip._scroll_to(strip.max_offset)
    app.panel.render()
    assert strip.chevrons == (True, False)
    # The chevrons have margins of their own: no button is under them.
    left, _width = strip._inner
    assert left > 0 and all(hit.x1 > left for hit in strip._hits)


def test_the_button_under_the_finger_shows_pressed(narrow):
    app = narrow
    strip = app.status.__dict__["_hint_strip"]
    first = strip._hits[0]
    x = strip._rect[0] + (first.x0 + first.x1) / 2
    _gesture(app, (EventType.MOUSE_DOWN, x))
    assert strip._pressed == 0
    _gesture(app, (EventType.MOUSE_DRAG, x - 5))      # turned into a swipe
    assert strip._pressed is None


def test_the_activity_screen_has_buttons_too(tmp_path, monkeypatch):
    """The Activity screen's own: jobs, paging the log, copying it, the
    palette - tapped whether or not a key is bound."""
    from xefm import control_panel
    app = _touch_app(tmp_path, width=200)
    try:
        monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: True)
        monkeypatch.setattr(app.backend, "screen_frames",
                            lambda: [((0, 0, 768, 432), (0, 0, 768, 432))], raising=False)
        panel = control_panel.ControlPanel(app)
        assert panel.open()
        app._control_panel = panel
        app._show_screen(app._screens.activity)
        app.panel.render()
        strip = app.status.__dict__["_hint_strip"]
        assert len(strip._hits) == 6
        ran = []
        monkeypatch.setattr(app, "_run_action", lambda ctx, action: ran.append(action))
        hit = strip._hits[4]
        x = strip._rect[0] + (hit.x0 + hit.x1) / 2
        _gesture(app, (EventType.MOUSE_DOWN, x), (EventType.MOUSE_UP, x),
                 (EventType.MOUSE_CLICK, x))
        assert ran == ["copy_log_all"]
    finally:
        app._settle_listings()
        app.backend.close()
        hint_bar.set_touch(None)
