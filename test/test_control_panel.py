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
    app._control_panel = panel   # as XeFMApp.run keeps it
    return panel


def test_opens_a_secondary_window_headed_by_the_menu_bar(app):
    panel = _opened(app)
    text = _window_text(panel)
    assert text.splitlines()[1].split()[:2] == ["File", "Edit"]
    assert "a.txt" not in text                # the panes are above, not here
    # The window's tabs stay over the panes (L1 / R1 step through them).
    assert "Files" not in text
    main = "\n".join("".join(r) for r in app.backend.snapshot())
    assert "Files" in main and "Activity" in main


def test_the_panel_follows_a_theme_switch(app):
    panel = _opened(app)
    assert panel.panel.theme is app.panel.theme
    app._apply_theme(app._theme_index + 1)
    app.panel.render()                        # repaints the panel too
    assert panel.panel.theme is app.themes[app._theme_index][1]


def test_the_panel_inks_text_as_the_main_window_does(app):
    """The status bar moves to the panel, and its accent-coloured parts (a
    finished scan, the file clipboard) vanished on a status bar that is the
    accent itself: the panel had no legibility floor."""
    panel = _opened(app)
    assert app.panel.auto_ink and panel.panel.auto_ink


def test_the_panel_is_the_menu_bar_over_the_keyboard(app):
    panel = _opened(app)
    bar = panel.menu_bar
    assert bar.menu is app.menu_bar.menu      # the main window's menu, drawn here
    titles = [str(item.label) for item in app.menu_bar.menu.items]
    assert titles[:2] == ["File", "Edit"]
    bar_h = next(s.rect.h for s in panel.panel._children if s.widget is bar)
    view = next(s.rect for s in panel.panel._children if s.widget is panel.view)
    assert view.y == pytest.approx(bar_h)     # the keyboard under the bar
    keys = [h for h in panel.view._hits if h[4][0] == "keyboard"]
    assert keys


@pytest.mark.parametrize("h", [40.0, 80.0])    # the same screen, the font halved
def test_the_margins_are_shares_of_the_window_not_of_the_font(h):
    rows = control_panel.layout(h)
    assert rows.top / h == pytest.approx(control_panel.MARGIN_SHARE)
    assert (h - rows.bottom) / h == pytest.approx(control_panel.MARGIN_SHARE)


def test_the_margin_over_the_keyboard_is_the_one_under_it():
    rows = control_panel.layout(60.0)
    assert rows.top == pytest.approx(60.0 - rows.bottom)


def test_a_short_window_keeps_its_margins():
    rows = control_panel.layout(control_panel.WINDOW_HEIGHT)
    assert rows.top >= control_panel.MARGIN_MIN
    assert control_panel.WINDOW_HEIGHT - rows.bottom >= control_panel.MARGIN_MIN


def test_the_keyboard_fills_the_view(app):
    panel = _opened(app)
    view = next(s.rect for s in panel.panel._children if s.widget is panel.view)
    rows = control_panel.layout(view.h)
    keys = [k for k in panel.view._hits if k[4][0] == "keyboard"]
    assert min(k[1] for k in keys) == pytest.approx(rows.top)
    assert max(k[1] + k[3] for k in keys) == pytest.approx(rows.bottom)


def _tap_at(panel, x, y):
    from puikit import Event, EventType
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def _popup(panel):
    return panel.panel._layers[-1].widget


def _row(popup, label):
    return next(i for i, item in enumerate(popup.menu.items)
                if str(getattr(item, "label", "")).rstrip(".…") == label)


def _title(panel, index):
    """The centre of the panel's menu bar entry ``index``, in window units."""
    x0, x1, _item = panel.menu_bar._entry_x[index]
    rx, ry, _rw, rh = panel.menu_bar._abs
    return rx + (x0 + x1) / 2, ry + rh / 2


def test_a_tapped_menu_opens_on_the_panel_and_its_item_runs(app, monkeypatch):
    panel = _opened(app)
    _tap_at(panel, *_title(panel, 0))                  # File
    assert panel.menu_open and not app.panel.has_layers
    popup = _popup(panel)
    assert popup.menu is app.menu_bar.menu.items[0].submenu
    hints = panel.panel._layers[-1].hints   # fitted to this window, not the main one
    assert hints["y"] + hints["h"] <= panel.window.size_units[1]
    ran = []
    row = _row(popup, "New Folder")
    monkeypatch.setattr(popup.menu.items[row], "on_select", lambda: ran.append("mkdir"))
    px, py = panel.panel._layers[-1].hints["x"], panel.panel._layers[-1].hints["y"]
    _tap_at(panel, px + 1, py + (row + 0.5) * popup._row_h)
    assert ran == ["mkdir"] and not panel.menu_open


def test_keys_reaching_the_main_window_drive_the_panels_menu(app):
    from puikit import Event, EventType
    panel = _opened(app)
    _tap_at(panel, *_title(panel, 2))                  # Go
    before = app.active_pane()["focused_index"]
    app.on_event(Event(EventType.KEY, key="down"))     # a gamepad's D-pad
    assert panel.menu_open and app.active_pane()["focused_index"] == before
    assert _popup(panel).cursor >= 0
    app.on_event(Event(EventType.KEY, key="back"))     # Android's Back closes it
    assert not panel.menu_open


def test_the_menu_action_opens_the_first_pulldown_and_right_left_walk_the_bar(app):
    from puikit import Event, EventType
    panel = _opened(app)
    menus = app.menu_bar.menu.items
    app.dispatch("menu")
    assert panel.menu_open and not app.panel.has_layers
    assert _popup(panel).menu is menus[0].submenu       # File
    app.on_event(Event(EventType.KEY, key="right"))
    assert _popup(panel).menu is menus[1].submenu       # Edit
    app.on_event(Event(EventType.KEY, key="left"))
    app.on_event(Event(EventType.KEY, key="left"))      # past File: wraps
    assert _popup(panel).menu is menus[-1].submenu
    assert len(panel.panel._layers) == 1
    app.on_event(Event(EventType.KEY, key="escape"))
    assert not panel.menu_open


def test_the_panels_bar_follows_a_rebuilt_menu(app):
    panel = _opened(app)
    app.menu_bar.set_menu(app._build_menu())            # a config reload
    panel.render()
    assert panel.menu_bar.menu is app.menu_bar.menu


def _tap_key(panel, value):
    from puikit import Event, EventType
    view = panel.view
    hit = next(h for h in view._hits if h[4][0] == "keyboard" and h[4][1][1] == value)
    x, y = hit[0] + hit[2] / 2, _view_top(panel) + hit[1] + hit[3] / 2
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def test_the_keyboard_types_into_the_main_window(app, monkeypatch):
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    panel.render()
    _tap_key(panel, "a")
    _tap_key(panel, "shift")
    _tap_key(panel, "a")          # Shift-A: "A", and a binding of its own
    _tap_key(panel, "shift")
    _tap_key(panel, "1")          # Shift-1 types "!"
    _tap_key(panel, "ctrl")
    _tap_key(panel, "c")          # a chord: no text
    _tap_key(panel, "backspace")
    assert [(e.key, e.char, e.modifiers) for e in sent] == [
        ("a", "a", frozenset()), ("a", "A", frozenset({"shift"})), ("!", "!", frozenset()),
        ("c", None, frozenset({"ctrl"})), ("backspace", None, frozenset())]


def test_the_keyboard_is_laid_out_like_a_physical_one(app):
    """Esc, Tab, the editing keys and Backspace sit above the number row, the
    letter rows are staggered as on a physical keyboard, the modifiers sit at
    the bottom left and the arrows make an inverted T at the bottom right."""
    panel = _opened(app)
    panel.render()
    keys = {h[4][1][1]: h for h in panel.view._hits if h[4][0] == "keyboard"}
    assert keys["escape"][1] == keys["tab"][1] == keys["backspace"][1] < keys["1"][1]
    assert keys["shift"][0] < keys["z"][0] and keys["shift"][1] == keys["z"][1]
    assert keys[""][0] < keys["ctrl"][0] and keys[""][1] == keys["ctrl"][1]   # あ
    assert keys["\\"][0] > keys["]"][0] and keys["\\"][1] == keys["]"][1]
    key = keys["2"][0] - keys["1"][0]
    for upper, lower, step in (("1", "q", 0.5), ("q", "a", 0.25), ("a", "z", 0.5)):
        assert keys[lower][0] - keys[upper][0] == pytest.approx(key * step)
    for name in ("home", "end", "pageup", "pagedown", "delete"):
        assert keys[name][1] == keys["backspace"][1]
    edge = keys["backspace"][0] + keys["backspace"][2]
    for name in ("\\", "enter", "right"):
        assert keys[name][0] + keys[name][2] == pytest.approx(edge)
    assert keys["ctrl"][0] < keys[" "][0] < keys["left"][0]
    assert keys["ctrl"][1] == keys["down"][1] > keys["up"][1]
    assert keys["up"][0] == pytest.approx(keys["down"][0])
    assert keys["left"][0] < keys["down"][0] < keys["right"][0]


def test_a_double_tapped_modifier_stays_on_until_tapped_again(app, monkeypatch):
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    clock = {"now": 100.0}
    monkeypatch.setattr(control_panel.time, "monotonic", lambda: clock["now"])
    panel.render()
    _tap_key(panel, "ctrl")
    clock["now"] += 0.2
    _tap_key(panel, "ctrl")       # a double tap: locked
    clock["now"] += 1
    _tap_key(panel, "c")
    _tap_key(panel, "v")          # still Ctrl
    _tap_key(panel, "shift")      # a one-shot beside the lock
    _tap_key(panel, "a")
    _tap_key(panel, "a")
    clock["now"] += 1
    _tap_key(panel, "ctrl")       # released
    _tap_key(panel, "a")
    clock["now"] += 1
    _tap_key(panel, "alt")
    clock["now"] += 1
    _tap_key(panel, "alt")        # a slow second tap only turns it off
    _tap_key(panel, "a")
    assert [(e.key, e.modifiers) for e in sent] == [
        ("c", frozenset({"ctrl"})), ("v", frozenset({"ctrl"})),
        ("a", frozenset({"ctrl", "shift"})), ("a", frozenset({"ctrl"})),
        ("a", frozenset()), ("a", frozenset())]


def _view_top(panel):
    """Where the view (the keyboard) starts in the window: under the menu bar."""
    return next(s.rect.y for s in panel.panel._children if s.widget is panel.view)


def _centre(panel, what):
    """A target's rectangle in the view, and its centre in the window."""
    hit = next(h for h in panel.view._hits if h[4] == what)
    return hit[:4], hit[0] + hit[2] / 2, _view_top(panel) + hit[1] + hit[3] / 2


def _asking(app, panel, monkeypatch):
    """An agent's question on the panel, its buttons in the keyboard's place;
    the answers pressed, and the question's id."""
    pressed = []
    box = type("Box", (), {"buttons": ("Allow", "Deny"), "press": lambda self, b: pressed.append(b)})()
    app.pending_approvals.append({"view": object(), "box": box, "buttons": ("Allow", "Deny"),
                                  "text": "rm -rf build", "tool": "Bash"})
    monkeypatch.setattr(panel, "approvals", lambda: list(app.pending_approvals))
    panel.render()
    return pressed, id(app.pending_approvals[0])


def test_a_button_shows_pressed_while_the_finger_is_on_it(app, monkeypatch):
    from puikit import Event, EventType

    panel = _opened(app)
    pressed, target = _asking(app, panel, monkeypatch)
    rect, x, y = _centre(panel, ("approve", (target, "Deny")))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    assert panel.view._pressed == rect and not pressed
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert panel.view._pressed is None and pressed == ["Deny"]


def test_a_cancelled_press_runs_nothing(app, monkeypatch):
    # The platform turned the touch into a scroll: a release flagged cancel.
    from puikit import Event, EventType

    panel = _opened(app)
    pressed, target = _asking(app, panel, monkeypatch)
    _rect, x, y = _centre(panel, ("approve", (target, "Deny")))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=-1e6, y=-1e6, button="left",
                          hints={"cancel": True}))
    assert not pressed
    assert panel.view._pressed is None


def test_sliding_off_a_button_runs_neither(app, monkeypatch):
    from puikit import Event, EventType

    panel = _opened(app)
    pressed, target = _asking(app, panel, monkeypatch)
    _r, x, y = _centre(panel, ("approve", (target, "Allow")))
    _r2, x2, y2 = _centre(panel, ("approve", (target, "Deny")))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_DRAG, x=x2, y=y2, button="left"))
    assert panel.view._pressed is None        # the feedback left with the finger
    panel._on_event(Event(EventType.MOUSE_UP, x=x2, y=y2, button="left"))
    assert not pressed


def test_the_menu_bar_moves_to_the_panel_and_the_log_to_the_activity_tab(app):
    from xefm.app import LOG_ERROR_SOURCE
    panel = _opened(app)
    assert app._chrome_elsewhere
    activity = app._screens.activity
    assert activity is not None and app._screens.tabs()[1] is activity
    # An error while another screen is on marks the Activity tab - on the
    # main window's tabs - and shows on the status line for a while.
    app._log_queue.put((LOG_ERROR_SOURCE, "12:00:00 [Test] ERROR: it broke"))
    app._drain_captured_output()
    assert app.activity_unread == 1
    assert "it broke" in app.status._text()
    assert app.status._parts()[0].color == tuple(app._STDERR_STYLE.fg)[:3]   # the log's colour
    app.panel.render()
    assert "⚠ Activity" in "\n".join("".join(r) for r in app.backend.snapshot())
    # The shoulder button (R1) shows the log on the main screen.
    app.dispatch("next_screen")
    assert app._screens.current is activity and app.activity_unread == 0


def test_closing_the_panel_gives_the_chrome_back(app):
    panel = _opened(app)
    panel.window.close()
    panel._on_close()
    assert not app._chrome_elsewhere
    assert app._screens.activity is None         # the log is under the panes again


def test_the_status_line_names_keys_only_with_a_keyboard(app, monkeypatch):
    """Touch only: the control panel shows what to press, so the status line
    says where you are. A physical keyboard brings the key hints back."""
    _opened(app)
    keyboard = {"on": False}
    monkeypatch.setattr(app, "_keyboard_in_hand", lambda: keyboard["on"])
    where = app.status._text()
    assert str(app.active_pane()["path"]) in where
    keyboard["on"] = True
    hints = app.status._text()
    assert hints != where and str(app.active_pane()["path"]) not in hints
    keyboard["on"] = False
    assert app.status._text() == where


def _touch_app(tmp_path, width=120):
    """An XeFMApp on a touch device's capabilities: a vector backend that
    takes touch and has secondary windows (the memory backend still draws
    to a grid, readable with snapshot())."""
    from puikit import CapabilityProfile, PROFILE_GUI_DESKTOP
    from puikit.backends.memory_backend import MemoryBackend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    for name in ("a.txt", "b.txt", "c.txt"):
        open(os.path.join(root, name), "w").close()
    class TouchBackend(MemoryBackend):
        # The memory backend masks vector_shapes off (it draws to a grid);
        # a touch screen's bars are drawn on a vector backend.
        @property
        def capabilities(self):
            return CapabilityProfile({**super().capabilities, "vector_shapes": True,
                                      "touch": True, "multi_window": True,
                                      "pixel_layout": True, "images": True})

    backend = TouchBackend(width=width, height=40)
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    return a


@pytest.fixture
def touch_app(tmp_path):
    a = _touch_app(tmp_path)
    yield a
    a._settle_listings()
    a.backend.close()
    from xefm.hint_bar import set_touch
    set_touch(None)


@pytest.fixture
def single(touch_app, monkeypatch):
    """A touch device with one screen."""
    app = touch_app
    monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: True)
    monkeypatch.setattr(app.backend, "screen_frames",
                        lambda: [((0, 0, 768, 432), (0, 0, 768, 432))], raising=False)
    sizes = []
    panel = _opened(app)
    resize = panel.window.resize_to_px

    def recorded(w, h):
        sizes.append(h)
        resize(w, h)
    monkeypatch.setattr(panel.window, "resize_to_px", recorded, raising=False)
    return panel, sizes


def _main_text(app):
    app.panel.render()
    return "\n".join(app.backend.snapshot())


def _click_button(app):
    from puikit import Event, EventType
    button = app._keyboard_button
    for kind in (EventType.MOUSE_DOWN, EventType.MOUSE_UP, EventType.MOUSE_CLICK):
        button.handle_event(Event(kind, x=1.0, y=0.5, button="left"))


def test_one_screen_keeps_the_bars_at_the_top_and_puts_the_keyboard_away(single, touch_app):
    app = touch_app
    """One screen is the panes' and the controls' both, laid out as any app's:
    the menu bar (with the keyboard button at its right end) and the tabs at
    the top of the main window; no buttons under the panes."""
    panel, sizes = single
    assert panel.compact
    assert not app._chrome_elsewhere and app._panel_attached
    assert app._keyboard_button is panel.keyboard_button
    top = _main_text(app).splitlines()[:5]
    assert "File" in top[0]
    assert app._screens.activity is not None        # the log is still a tab of its own
    # The keyboard button is at the status bar's right end.
    button, (bx, _by, bw, _bh) = app.status.__dict__["_touch_keyboard"]
    assert button is panel.keyboard_button
    sw = app.panel.backend.size_units[0]
    assert sw * 0.85 < bx and bx + bw <= sw      # at the right end, after the hints
    panel.render()
    assert panel.view._hits == []                  # nothing drawn in the docked window
    assert "Copy" not in _window_text(panel)


def test_one_screen_makes_the_bar_taller_with_icons(single, touch_app):
    app = touch_app
    assert app.menu_bar.height == control_panel.TOUCH_MENU_HEIGHT
    assert all(callable(item.icon) for item in app.menu_bar.menu.selectable)
    panel, _sizes = single
    panel.window.close()
    panel._on_close()                              # gone: the desktop's bar again
    assert app.menu_bar.height is None
    assert all(item.icon is None for item in app.menu_bar.menu.selectable)


def test_one_screen_shows_no_field_over_the_keyboard(single, touch_app, monkeypatch):
    app = touch_app
    """The field typed into is in sight above the keyboard on the same screen."""
    panel, _sizes = single

    class Field:
        wants_text_input = True
        text = "report.txt"
        cursor = 3
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: Field())
    panel.render()
    assert panel.expanded and "report.txt" not in _window_text(panel)


def test_the_keyboard_button_shows_the_keyboard_and_puts_it_away(single, touch_app):
    app = touch_app
    panel, sizes = single
    _click_button(app)
    assert panel.expanded and sizes[-1] > 0
    kinds = {h[4][0] for h in panel.view._hits}
    assert kinds == {"keyboard"}                   # the keyboard alone: no tabs, no menu row
    _click_button(app)
    assert panel.compact and sizes[-1] == 0


def test_the_keyboard_button_takes_a_tap_while_a_session_is_on(single, touch_app):
    app = touch_app
    """A session's screen is a layer over the window: a tap on the menu bar's
    row reaches the button there, the rest of the row the bar."""
    from puikit import Event, EventType
    panel, sizes = single
    _main_text(app)
    sw, sh = app.panel.backend.size_units
    top, bottom = app._content_band(sh)
    screen = type("Screen", (), {"_chrome_held": None})()
    # The view's own units: its top is the content band's.
    y = (bottom + sh) / 2 - top
    _button, (bx, _by, _bw, _bh) = app.status.__dict__["_touch_keyboard"]
    for kind in (EventType.MOUSE_DOWN, EventType.MOUSE_UP, EventType.MOUSE_CLICK):
        app._chrome_event(screen, Event(kind, x=bx + 1, y=y, button="left"))
    assert panel.expanded


def test_one_screen_leaves_the_menu_to_the_main_windows_bar(single, touch_app):
    app = touch_app
    panel, _sizes = single
    assert not panel.open_menu()
    opened = []
    app.menu_bar.open_menu = lambda index=0: opened.append(index) or True
    app.open_menu()
    assert opened == [0]


def test_typing_brings_the_keyboard_up_and_puts_it_away(single, touch_app, monkeypatch):
    app = touch_app
    panel, sizes = single

    class Field:
        wants_text_input = True
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: Field())
    panel.render()
    assert panel.expanded
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: None)
    panel.render()
    assert panel.compact and sizes[-1] == 0


def test_an_agents_question_brings_the_one_screen_panel_up(single, touch_app, monkeypatch):
    app = touch_app
    panel, sizes = single
    asking = [{"view": object(), "box": None, "buttons": ("Allow",), "text": "ls", "tool": "Bash"}]
    monkeypatch.setattr(panel, "approvals", lambda: list(asking))
    panel.render()
    assert panel.expanded and sizes[-1] > 0
    assert "ls" in _window_text(panel)
    asking.clear()
    panel.render()
    assert panel.compact and sizes[-1] == 0


def test_two_screens_never_fold(app):
    panel = _opened(app)
    assert not panel.single and not panel.compact


# --- the window's tabs, what each screen shows -----------------------------------

def _tap(panel, what):
    from puikit import Event, EventType
    _rect, x, y = _centre(panel, what)
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def test_every_screen_shows_the_menu_bar_over_the_keyboard(app, monkeypatch):
    # No pages: a terminal's screen shows what the file manager's does.
    panel = _opened(app)
    monkeypatch.setattr(panel, "screen_kind", lambda: "terminal")
    panel.render()
    assert {h[4][0] for h in panel.view._hits} == {"keyboard"}
    assert any(s.widget is panel.menu_bar for s in panel.panel._children)


def test_shift_reaches_every_symbol_of_a_us_keyboard(app, monkeypatch):
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    panel.render()
    for key in "`\\[]":
        _tap_key(panel, "shift")
        _tap_key(panel, key)
    assert [e.char for e in sent] == ["~", "|", "{", "}"]


def _keyboard_values(view):
    return {h[4][1][1] for h in view._hits if h[4][0] == "keyboard"}


def test_the_platform_keyboard_puts_ours_away_but_for_one_row(app, monkeypatch):
    from puikit import Event, EventType
    panel = _opened(app)
    shown = []
    monkeypatch.setattr(app.backend, "set_soft_keyboard", shown.append, raising=False)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    panel.render()
    assert "a" in _keyboard_values(panel.view)
    _tap_key(panel, "")                          # the IME key
    panel.render()
    assert shown == [True]
    assert _keyboard_values(panel.view) == {"", "escape", "tab", "ctrl", "alt",
                                            "left", "down", "up", "right"}
    _tap_key(panel, "escape")                    # what the platform's lacks
    assert sent[-1].key == "escape"
    _tap_key(panel, "")                          # and back
    panel.render()
    assert shown == [True, False]
    # Not the whole keyboard squeezed into the rows the platform's covered:
    # the row stays until the window has them back.
    assert "a" not in _keyboard_values(panel.view)
    panel._on_event(Event(type=EventType.RESIZE))
    assert "a" in _keyboard_values(panel.view)


def test_the_row_outlasts_the_platform_keyboard_only_so_long(app, monkeypatch):
    panel = _opened(app)
    later = []
    monkeypatch.setattr(app.panel, "call_later", lambda delay, fn: later.append(fn) or (lambda: None))
    monkeypatch.setattr(app.backend, "set_soft_keyboard", lambda visible: None, raising=False)
    panel.toggle_ime()
    panel.toggle_ime()
    panel.render()
    assert "a" not in _keyboard_values(panel.view)
    later[-1]()                                  # no RESIZE came (one screen)
    assert "a" in _keyboard_values(panel.view)


def test_an_agents_question_takes_the_keyboards_place_until_answered(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    pressed, target = _asking(app, panel, monkeypatch)
    assert "rm -rf build" in _window_text(panel)
    assert "keyboard" not in {h[4][0] for h in view._hits}
    _tap(panel, ("approve", (target, "Deny")))
    assert pressed == ["Deny"]
    app.pending_approvals.clear()                # the dialog closed
    panel.render()
    assert "keyboard" in {h[4][0] for h in view._hits}


def test_a_physical_keyboard_puts_the_one_screen_keyboard_away(single, touch_app, monkeypatch):
    app = touch_app
    panel, sizes = single
    _click_button(app)
    monkeypatch.setattr(app.backend, "hardware_keyboard", lambda: True, raising=False)
    panel.render()
    assert panel.hidden and sizes[-1] == 0
    _click_button(app)                             # the button brings it back
    assert panel.expanded and sizes[-1] > 0


def test_every_icon_is_there_and_tints():
    pytest.importorskip("PIL")
    for name in set(control_panel.ICONS.values()):
        icon = control_panel.tinted_icon(name, (10, 200, 30))
        assert icon is not None and icon.size == (96, 96), name
        # The ink takes the color asked for; the background stays clear.
        data = bytes(icon.data)
        pixels = [data[i:i + 4] for i in range(0, len(data), 4)]
        assert any(p[3] == 255 and p[:3] == bytes((10, 200, 30)) for p in pixels), name
        assert any(p[3] == 0 for p in pixels), name


def test_buttons_draw_their_icons_where_images_are_drawn(app, monkeypatch):
    pytest.importorskip("PIL")
    panel = _opened(app)
    caps = app.backend.capabilities
    fake = type("Caps", (), {"supports": lambda self, n: n == "images" or caps.supports(n)})()
    monkeypatch.setattr(type(app.backend), "capabilities", property(lambda self: fake))
    view = panel.view
    assert view._icon("menu", "file", (255, 255, 255)) is not None
    assert view._icon("menu", "no_such_menu", (255, 255, 255)) is None


# --- the panes moving to the other screen (swap_displays) ----------------------

def _touch(app, monkeypatch, frames):
    """A touch backend reporting ``frames`` (screen sizes, main first)."""
    monkeypatch.setattr(type(app.backend), "capabilities",
                        property(lambda self: _caps("touch", "multi_window")))
    monkeypatch.setattr(app.backend, "screen_frames",
                        lambda: [((0, 0, w, h), (0, 0, w, h)) for w, h in frames()], raising=False)


def test_the_panes_moving_to_the_other_screen_reopens_the_panel_once(app, monkeypatch):
    frames = [(768, 432), (472, 411)]
    _touch(app, monkeypatch, lambda: frames)
    panel = _opened(app)
    assert panel._screens_seen == control_panel.touch_screens(app.backend)
    later, reopened = [], []
    monkeypatch.setattr(app.panel, "call_later", lambda delay, fn: later.append(fn))
    monkeypatch.setattr(panel, "_reopen", lambda: reopened.append(True))
    panel.render()
    assert later == []                                  # nothing moved
    frames = [(472, 411), (768, 432)]                   # same screens, the panes swapped
    for _ in range(3):
        panel.render()
    assert len(later) == 1                              # asked for once, not per render


def test_the_desktop_has_no_touch_screens_to_follow(app):
    # The memory backend has no touch: a monitor change never moves the panel.
    assert control_panel.touch_screens(app.backend) == ()


def test_swap_displays_says_so_where_there_is_nothing_to_swap(app, monkeypatch):
    logged = []
    monkeypatch.setattr(app, "log_info", logged.append)
    app.swap_displays()
    assert logged == ["There is only one display: nothing to swap"]


def test_key_caps_read_on_a_light_key_face(app):
    """Pelagic's secondary face is shell white: a cap in the theme's white
    button text would vanish on it, so it is inked against the face."""
    from puikit.color import LC_BODY, apca_lc
    from xefm.app import THEMES
    panel = _opened(app)
    app._apply_theme(next(i for i, (name, _t) in enumerate(app.themes) if name == "Pelagic"))
    theme = dict(THEMES)["Pelagic"]
    drawn = []
    real_draw = type(panel.view)._draw_keyboard

    class Ctx:
        def __init__(self, ctx):
            self._ctx = ctx

        def __getattr__(self, name):
            return getattr(self._ctx, name)

        def draw_text(self, x, y, text, style, **kw):
            drawn.append((text, style.fg))
            self._ctx.draw_text(x, y, text, style, **kw)

    def recording(view, ctx, *args, **kwargs):
        return real_draw(view, Ctx(ctx), *args, **kwargs)

    type(panel.view)._draw_keyboard = recording
    try:
        app.panel.render()
    finally:
        type(panel.view)._draw_keyboard = real_draw
    caps = [fg for text, fg in drawn if text == "q"]
    assert caps, drawn[:5]
    assert abs(apca_lc(caps[0], theme.button_secondary_bg)) >= LC_BODY - 1


def test_key_caps_reach_the_screen_inked_against_their_face(app, monkeypatch):
    """What reaches the backend, auto-ink included: a cap's label states its
    face as its background, so nothing re-inks it against the panel's dark
    surface around the cap (a light label on a light cap, puikit#88)."""
    from puikit.color import LC_BODY, apca_lc
    from xefm.app import THEMES
    panel = _opened(app)
    app._apply_theme(next(i for i, (name, _t) in enumerate(app.themes) if name == "Pelagic"))
    theme = dict(THEMES)["Pelagic"]
    panel.panel.auto_ink = True
    shown = []
    real_text = app.backend.draw_text

    def draw_text(x, y, text, style=None, *a, **kw):
        shown.append((text, style))
        return real_text(x, y, text, style, *a, **kw)
    monkeypatch.setattr(app.backend, "draw_text", draw_text)
    app.panel.render()
    caps = [style.fg for text, style in shown if text == "q"]
    assert caps, shown[:5]
    assert abs(apca_lc(caps[0], theme.button_secondary_bg)) >= LC_BODY - 1


def test_key_caps_keep_their_size_whatever_the_font_size(app):
    """The caps are lettered at a point size of their own - the arrows, small
    in the mono face, larger: stepping the font size changes the panes' text,
    not the keyboard's."""
    panel = _opened(app)
    sizes = []
    real_draw = type(panel.view)._draw_keyboard

    class Ctx:
        def __init__(self, ctx):
            self._ctx = ctx

        def __getattr__(self, name):
            return getattr(self._ctx, name)

        def draw_text(self, x, y, text, style, **kw):
            if text in ("q", "←"):
                sizes.append((text, style.font.size if style.font else None))
            self._ctx.draw_text(x, y, text, style, **kw)

    def recording(view, ctx, *args, **kwargs):
        return real_draw(view, Ctx(ctx), *args, **kwargs)

    type(panel.view)._draw_keyboard = recording
    try:
        app.panel.render()
        app._step_font_size(+4)
        app.panel.render()
    finally:
        type(panel.view)._draw_keyboard = real_draw
    pt = control_panel.KEY_TEXT_PT
    assert sizes == [("q", pt), ("←", pt * 1.6)] * 2, sizes


def test_the_keyboard_is_a_share_of_the_screens_shorter_side(single, touch_app, monkeypatch):
    app = touch_app
    """About as tall as a platform keyboard, held either way."""
    panel, sizes = single
    _click_button(app)
    # Sideways (768 x 432): the top row down the sides, one row lower.
    assert panel.landscape
    assert sizes[-1] == pytest.approx(control_panel.LANDSCAPE_KEYBOARD_SHARE * 432)
    # Turned upright: still shown, its height the shorter side's share again.
    monkeypatch.setattr(app.backend, "screen_frames",
                        lambda: [((0, 0, 432, 768), (0, 0, 432, 768))], raising=False)
    panel._relocate()
    assert not panel.landscape
    assert panel.expanded and sizes[-1] == pytest.approx(control_panel.DOCKED_KEYBOARD_SHARE * 432)


def test_sideways_the_top_row_goes_down_the_sides(single, touch_app, monkeypatch):
    app = touch_app
    panel, _sizes = single
    _click_button(app)
    app.panel.render()
    panel.render()

    def keys():
        return {what[1][1]: (x, y, w, h) for x, y, w, h, what in panel.view._hits
                if what[0] == "keyboard"}

    side = keys()
    w = panel.window.size_units[0]
    esc, tab, bs, one = side["escape"], side["tab"], side["backspace"], side["1"]
    assert esc[0] < one[0] and esc[0] == tab[0] and tab[1] > esc[1]   # down the left
    assert bs[0] + bs[2] > w - 1.0 and bs[0] > side["\\"][0]          # down the right
    assert esc[1] == pytest.approx(one[1])          # the numbers are the top row now
    # Upright: the top row is a row again, over the numbers.
    monkeypatch.setattr(app.backend, "screen_frames",
                        lambda: [((0, 0, 432, 768), (0, 0, 432, 768))], raising=False)
    panel._relocate()
    panel.render()
    up = keys()
    assert up["escape"][1] < up["1"][1] and up["escape"][0] <= up["1"][0]


def test_the_keyboard_stands_on_the_scenes_colour_and_the_band_on_the_bars():
    from xefm.control_panel import _surface, backdrop, menu_bar_color
    from xefm.app import THEMES
    themes = dict(THEMES)
    pelagic = themes["Pelagic"]
    # The sea on the whole, not the deep water the scene is mixed over.
    assert _surface(pelagic) == backdrop(pelagic) == tuple(pelagic.extras["ambient"])
    # A theme without a scene: its page colour, and the bar as declared.
    solarized = themes["Solarized"]
    assert backdrop(solarized) == tuple(solarized.surface_bg("content"))[:3]
    assert menu_bar_color(solarized) == tuple(solarized.popup_bg)[:3]
    # Over a scene the bar is two translucent fills: the shell white shows
    # strongly (it measured (203, 206, 201) on a tablet).
    r, g, b = menu_bar_color(pelagic)
    assert 190 < r < 215 and 195 < g < 215 and 190 < b < 210


def test_the_system_bar_takes_the_menu_bars_colour(tmp_path, monkeypatch):
    from xefm.control_panel import menu_bar_color
    app = _touch_app(tmp_path)
    try:
        sent = []
        monkeypatch.setattr(app.backend, "set_system_bar_color", sent.append, raising=False)
        app._apply_theme(0)
        assert sent and sent[-1] == menu_bar_color(app.themes[0][1])
    finally:
        app._settle_listings()
        app.backend.close()
        from xefm import hint_bar
        hint_bar.set_touch(None)


# --- the status bar at the bottom of the panel (two screens) -------------------------

def test_the_status_bar_is_at_the_bottom_of_the_panel(app):
    panel = _opened(app)
    slot = next(s for s in panel.panel._children if s.widget is app.status)
    assert slot.rect.y + slot.rect.h == pytest.approx(panel.window.size_units[1])
    view = next(s.rect for s in panel.panel._children if s.widget is panel.view)
    assert view.y + view.h == pytest.approx(slot.rect.y)   # the keyboard over it
    assert app._chrome_bands()[2] == 0.0                   # none in the main window
    panel.window.close()
    panel._on_close()
    assert app._chrome_bands()[2] > 0.0                    # back with the panel gone


def test_a_viewers_hints_go_to_the_panels_status_bar(touch_app):
    from puikit.widgets import Widget
    from xefm.hint_bar import _target, key, run_target, status_elsewhere
    from xefm.text_viewer import draw_status_bar, footer_height, footer_rect
    app = touch_app
    _opened(app)
    assert status_elsewhere()
    pressed = []

    class Viewer(Widget):
        def draw(self, ctx):
            self.footer = footer_height(ctx), footer_rect(ctx, ctx.size_units[1])
            draw_status_bar(ctx, ctx.size_units[1], [key("q", "close")], owner=self)

        def handle_event(self, event):
            pressed.append(event.key)
            return True

    viewer = Viewer()
    sw, sh = app.backend.size_units
    app.panel.push_layer(viewer, z=10, hints={"x": 0, "y": 0, "w": sw, "h": sh})
    app.panel.render()
    height, rect = viewer.footer
    assert height == 0.0                       # no bar of its own over the viewer
    assert rect[3] > 0 and rect[1] + rect[3] == pytest.approx(sh)   # its search bar's place
    parts = app.status._parts()
    assert [p.label for p in parts] == ["close"]
    # A tapped key goes to the viewer, the top layer.
    run_target(_target(parts[0].keys[0]), app.panel.dispatch_event)
    assert pressed == ["q"]


def test_a_key_held_down_repeats_until_it_is_let_go(app, monkeypatch):
    from puikit import Event, EventType
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    timers = []

    def call_later(delay, fn):
        timer = {"delay": delay, "fn": fn, "live": True}
        timers.append(timer)
        return lambda: timer.update(live=False)

    monkeypatch.setattr(app.panel, "call_later", call_later)
    panel.render()
    hit = next(h for h in panel.view._hits if h[4][0] == "keyboard" and h[4][1][1] == "a")
    x, y = hit[0] + hit[2] / 2, _view_top(panel) + hit[1] + hit[3] / 2
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    assert len(sent) == 1 and timers[-1]["delay"] == control_panel.KEY_REPEAT_DELAY
    for _ in range(2):                       # the delay ran out, then an interval
        timer = timers[-1]
        timer["live"] = False                # fired
        timer["fn"]()
    assert len(sent) == 3 and timers[-1]["delay"] == control_panel.KEY_REPEAT_INTERVAL
    # A long press's right click types nothing more.
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="right"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    repeats = [t for t in timers if t["delay"] in (control_panel.KEY_REPEAT_DELAY,
                                                   control_panel.KEY_REPEAT_INTERVAL)]
    assert not any(t["live"] for t in repeats) and len(sent) == 3


def test_two_screens_keep_the_panes_dense_and_one_screen_does_not(touch_app, monkeypatch):
    """With the controls on a screen of their own the panes' screen is mostly
    looked at, so it keeps its dense rows; docked under the panes, the panes
    are tapped too (PuiKit's tap_height, #1155). Closing the panel gives the
    main window its finger-sized parts back."""
    app = touch_app
    monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: False)
    panel = _opened(app)
    assert app.panel.tap_targets is False and panel.panel.tap_targets is True
    monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: True)
    panel._relocate()
    assert app.panel.tap_targets is True
    panel._on_close()
    assert app.panel.tap_targets is True
