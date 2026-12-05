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


def test_opens_a_secondary_window_with_the_pages(app):
    panel = _opened(app)
    text = _window_text(panel)
    assert "Controls" in text and "Activity" in text
    assert "a.txt" not in text                # the panes are above, not here


def test_the_panel_follows_a_theme_switch(app):
    panel = _opened(app)
    assert panel.panel.theme is app.panel.theme
    app._apply_theme(app._theme_index + 1)
    app.panel.render()                        # repaints the panel too
    assert panel.panel.theme is app.themes[app._theme_index][1]


def test_the_controls_page_is_the_menu_bar_over_the_keyboard(app):
    panel = _opened(app)
    assert panel.view.page_id == "controls"
    titles = [str(item.label) for item in app.menu_bar.menu.items]
    assert titles[:2] == ["File", "Edit"]
    cells = [h for h in panel.view._hits if h[4][0] == "menu"]
    assert [h[4][1] for h in cells] == list(range(len(titles)))
    assert len({h[1] for h in cells}) == 1    # one row, across
    assert all(a[0] < b[0] for a, b in zip(cells, cells[1:]))
    rows = control_panel.layout(panel.window.size_units[1])
    assert cells[0][1] == pytest.approx(rows.content_top)   # right under the tabs
    keys = [h for h in panel.view._hits if h[4][0] == "keyboard"]
    assert keys and min(k[1] for k in keys) >= cells[0][1] + cells[0][3]


@pytest.mark.parametrize("h", [40.0, 80.0])    # the same screen, the font halved
def test_the_rows_are_shares_of_the_window_not_of_the_font(h):
    rows = control_panel.layout(h)
    assert rows.session_h / h == pytest.approx(control_panel.SESSION_SHARE)
    assert rows.tabs_h / h == pytest.approx(control_panel.TABS_SHARE)
    assert rows.menu_h / h == pytest.approx(control_panel.MENU_SHARE)
    assert rows.keyboard_h / h == pytest.approx(control_panel.KEYBOARD_SHARE)
    assert rows.tabs_y == rows.session_h and rows.content_top > rows.tabs_y + rows.tabs_h


def test_a_short_window_keeps_the_text_whole():
    rows = control_panel.layout(control_panel.WINDOW_HEIGHT)   # docked on one screen
    assert rows.session_h >= control_panel.ROW_MIN and rows.tabs_h >= control_panel.ROW_MIN
    assert rows.menu_h >= control_panel.MENU_MIN
    assert control_panel.WINDOW_HEIGHT - rows.bottom >= control_panel.DOTS_MIN


def test_the_keyboard_takes_its_share_at_the_bottom(app, monkeypatch):
    panel = _opened(app)
    w, h = panel.window.size_units
    rows = control_panel.layout(h)
    keys = [k for k in panel.view._hits if k[4][0] == "keyboard"]
    top = min(k[1] for k in keys)
    assert max(k[1] + k[3] for k in keys) == pytest.approx(rows.bottom)
    assert rows.bottom - top <= rows.keyboard_h + 1e-6


def _tap_at(panel, x, y):
    from puikit import Event, EventType
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def _popup(panel):
    return panel.panel._layers[-1].widget


def _row(popup, label):
    return next(i for i, item in enumerate(popup.menu.items)
                if str(getattr(item, "label", "")).rstrip(".…") == label)


def test_a_tapped_menu_opens_on_the_panel_and_its_item_runs(app, monkeypatch):
    panel = _opened(app)
    _rect, x, y = _centre(panel.view, ("menu", 0))      # File
    _tap_at(panel, x, y)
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
    _rect, x, y = _centre(panel.view, ("menu", 2))      # Go
    _tap_at(panel, x, y)
    before = app.active_pane()["focused_index"]
    app.on_event(Event(EventType.KEY, key="down"))     # a gamepad's D-pad
    assert panel.menu_open and app.active_pane()["focused_index"] == before
    assert _popup(panel).cursor >= 0
    app.on_event(Event(EventType.KEY, key="back"))     # Android's Back closes it
    assert not panel.menu_open


def test_right_and_left_walk_the_menu_row_rather_than_run_the_row(app, monkeypatch):
    # A pulldown from the menu row is a menu bar's: right on an item with no
    # submenu opens the next menu (it used to run the item), left the one before.
    from puikit import Event, EventType
    panel = _opened(app)
    menus = app.menu_bar.menu.items
    _rect, x, y = _centre(panel.view, ("menu", 0))      # File
    _tap_at(panel, x, y)
    popup = _popup(panel)
    row = _row(popup, "New Folder")
    ran = []
    monkeypatch.setattr(popup.menu.items[row], "on_select", lambda: ran.append("mkdir"))
    popup.cursor = row
    app.on_event(Event(EventType.KEY, key="right"))
    assert ran == [] and panel.menu_open
    assert _popup(panel).menu is menus[1].submenu        # Edit
    assert panel.panel._layers[-1].hints["x"] == pytest.approx(panel.view.menu_rect(1)[0])
    app.on_event(Event(EventType.KEY, key="left"))
    app.on_event(Event(EventType.KEY, key="left"))       # past File: wraps
    assert _popup(panel).menu is menus[-1].submenu
    assert len(panel.panel._layers) == 1


def test_right_on_a_plain_item_of_the_whole_bar_runs_nothing(app, monkeypatch):
    from puikit import Event, EventType
    panel = _opened(app)
    app.dispatch("menu")
    app.on_event(Event(EventType.KEY, key="right"))    # into File
    popup = _popup(panel)
    row = _row(popup, "New Folder")
    ran = []
    monkeypatch.setattr(popup.menu.items[row], "on_select", lambda: ran.append("mkdir"))
    popup.cursor = row
    app.on_event(Event(EventType.KEY, key="right"))
    assert ran == [] and _popup(panel) is popup
    app.on_event(Event(EventType.KEY, key="left"))     # back to the bar
    assert len(panel.panel._layers) == 1


def test_a_menu_button_opens_on_the_release(app):
    from puikit import Event, EventType
    panel = _opened(app)
    _rect, x, y = _centre(panel.view, ("menu", 0))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    assert not panel.menu_open
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))
    assert panel.menu_open


def test_the_menu_action_opens_the_whole_bar_on_the_panel(app):
    from puikit import Event, EventType
    panel = _opened(app)
    panel.view.show("activity")
    app.dispatch("menu")
    assert panel.view.page_id == "controls" and panel.menu_open
    popup = _popup(panel)
    hints = panel.panel._layers[-1].hints
    assert hints["y"] + hints["h"] <= panel.window.size_units[1]
    assert [str(i.label) for i in popup.menu.items] == [str(i.label) for i in app.menu_bar.menu.items]
    app.on_event(Event(EventType.KEY, key="right"))    # into File
    assert len(panel.panel._layers) == 2
    app.on_event(Event(EventType.KEY, key="escape"))
    app.on_event(Event(EventType.KEY, key="escape"))
    assert not panel.menu_open


def test_a_swipe_turns_the_page(app):
    from puikit import Event, EventType

    panel = _opened(app)
    panel.view.show("activity")
    panel.render()
    panel._on_event(Event(EventType.MOUSE_DOWN, x=30, y=3.5, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=10, y=3.5, button="left"))
    assert panel.view.page_id == "controls"
    panel.view.show("activity")
    panel.render()
    panel._on_event(Event(EventType.MOUSE_DOWN, x=10, y=3.5, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=30, y=3.5, button="left"))
    assert panel.view.page_id == "controls"   # two pages: either way wraps to it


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
    panel.view.page = control_panel.CONTROLS_PAGE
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
    panel.view.page = control_panel.CONTROLS_PAGE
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
    panel.view.page = control_panel.CONTROLS_PAGE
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


def test_the_keyboard_comes_up_while_the_main_window_takes_text(app, monkeypatch):
    import types as _types
    panel = _opened(app)
    panel.view.page = 1
    field = _types.SimpleNamespace(wants_text_input=True)
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: field)
    panel.render()
    assert panel.view.page == control_panel.CONTROLS_PAGE
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: None)
    panel.render()
    assert panel.view.page == 1     # back where it was


def _centre(view, what):
    hit = next(h for h in view._hits if h[4] == what)
    return hit[:4], hit[0] + hit[2] / 2, hit[1] + hit[3] / 2


def test_a_button_shows_pressed_while_the_finger_is_on_it(app):
    from puikit import Event, EventType

    panel = _opened(app)
    rect, x, y = _centre(panel.view, ("menu", 0))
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
    _rect, x, y = _centre(panel.view, ("menu", 0))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=-1e6, y=-1e6, button="left",
                          hints={"cancel": True}))
    assert not panel.menu_open
    assert panel.view._pressed is None and panel.view.page == 0


def test_sliding_off_a_button_runs_neither(app):
    from puikit import Event, EventType

    panel = _opened(app)
    _r, x, y = _centre(panel.view, ("menu", 0))
    _r2, x2, y2 = _centre(panel.view, ("menu", 1))
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_DRAG, x=x2, y=y2, button="left"))
    assert panel.view._pressed is None        # the feedback left with the finger
    panel._on_event(Event(EventType.MOUSE_UP, x=x2, y=y2, button="left"))
    assert not panel.menu_open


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
    assert panel.expanded and panel.view.page == control_panel.CONTROLS_PAGE
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: None)
    panel.render()
    assert panel.compact


def test_two_screens_never_fold(app):
    panel = _opened(app)
    assert not panel.single and not panel.compact


# --- the window's tabs, per-screen pages, the terminal's and agent's pages ---

def _tap(panel, what):
    from puikit import Event, EventType
    _rect, x, y = _centre(panel.view, what)
    panel._on_event(Event(EventType.MOUSE_DOWN, x=x, y=y, button="left"))
    panel._on_event(Event(EventType.MOUSE_UP, x=x, y=y, button="left"))


def test_the_window_tabs_head_the_panel_and_plus_starts_a_shell(app, monkeypatch):
    panel = _opened(app)
    ran = []
    monkeypatch.setattr(panel, "run", ran.append)
    assert any(h[4] == ("screen", 0) for h in panel.view._hits)
    _tap(panel, ("new_session", None))
    assert ran == ["new_shell"]


def test_each_kind_of_screen_has_its_pages_and_keeps_its_page(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    view.show("activity")
    assert view.page_id == "activity"
    files_key = view._screen_key()
    monkeypatch.setattr(panel, "screen_kind", lambda: "terminal")
    monkeypatch.setattr(view, "_screen_key", lambda: "term-1")
    assert view.pages[0] == "keyboard" and "composer" in view.pages and "hosts" in view.pages
    monkeypatch.setattr(panel, "screen_kind", lambda: "files")
    monkeypatch.setattr(view, "_screen_key", lambda: files_key)
    assert view.page_id == "activity"          # the file manager's page, kept


def test_the_composer_builds_a_command_and_sends_it_whole(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    monkeypatch.setattr(panel, "screen_kind", lambda: "terminal")
    monkeypatch.setattr(view, "_screen_key", lambda: "term-1")
    sent = []
    monkeypatch.setattr(panel, "type_text", lambda text, enter=False: sent.append((text, enter)))
    view.show("composer")
    panel.render()
    for value in ("l", "s"):
        _tap_key(panel, value)
    assert view.composer == "ls"
    _tap_key(panel, "enter")
    assert sent == [("ls", True)] and view.composer == ""
    _tap_key(panel, "up")                        # history
    assert view.composer == "ls"


def test_shift_reaches_every_symbol_of_a_us_keyboard(app, monkeypatch):
    panel = _opened(app)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    panel.view.page = control_panel.CONTROLS_PAGE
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
    panel.view.page = control_panel.CONTROLS_PAGE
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
    panel.view.page = control_panel.CONTROLS_PAGE
    panel.toggle_ime()
    panel.toggle_ime()
    panel.render()
    assert "a" not in _keyboard_values(panel.view)
    later[-1]()                                  # no RESIZE came (one screen)
    assert "a" in _keyboard_values(panel.view)


def test_with_the_platform_keyboard_the_composer_types_into_the_terminal(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    monkeypatch.setattr(panel, "screen_kind", lambda: "terminal")
    monkeypatch.setattr(view, "_screen_key", lambda: "term-1")
    monkeypatch.setattr(app.backend, "set_soft_keyboard", lambda visible: None, raising=False)
    sent = []
    monkeypatch.setattr(panel, "type_key", sent.append)
    view.show("composer")
    panel.render()
    _tap_key(panel, "")
    panel.render()
    _tap_key(panel, "up")
    assert sent[-1].key == "up" and view.composer == ""


def test_an_agents_question_is_answered_from_the_approval_page(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    pressed = []
    box = type("Box", (), {"buttons": ("Allow", "Deny"), "press": lambda self, b: pressed.append(b)})()
    agent_view = object()
    app.pending_approvals.append({"view": agent_view, "box": box, "buttons": ("Allow", "Deny"),
                                  "text": "rm -rf build", "tool": "Bash"})
    monkeypatch.setattr(panel, "screen_kind", lambda: "agent")
    monkeypatch.setattr(view, "_screen_key", lambda: "agent-1")
    monkeypatch.setattr(panel, "approvals", lambda: list(app.pending_approvals))
    panel.render()
    assert view.page_id == "approval"            # brought forward
    assert "rm -rf build" in _window_text(panel)
    target = id(app.pending_approvals[0])
    _tap(panel, ("approve", (target, "Deny")))
    assert pressed == ["Deny"]


def test_a_job_that_starts_brings_the_activity_page_forward(app, monkeypatch):
    panel = _opened(app)
    view = panel.view
    view.show("controls")
    monkeypatch.setattr(app.tasks, "background_tasks",
                        lambda: [type("T", (), {"title": "Copying", "detail": ""})()])
    panel.render()
    assert view.page_id == "activity"
    view.show("controls")
    panel.render()                               # the same job: not again
    assert view.page_id == "controls"


def test_a_physical_keyboard_puts_the_one_screen_panel_away(single, app, monkeypatch):
    panel, sizes = single
    monkeypatch.setattr(app.backend, "hardware_keyboard", lambda: True, raising=False)
    panel.render()
    assert panel.hidden and sizes[-1] == 0
    monkeypatch.setattr(app.backend, "hardware_keyboard", lambda: False, raising=False)
    panel.render()
    assert not panel.hidden and sizes[-1] > 0


def test_a_page_chosen_while_text_is_wanted_stays(app, monkeypatch):
    # A terminal always takes text: the keyboard comes up when that starts,
    # and another page chosen afterwards is not taken away again.
    panel = _opened(app)

    class Field:
        wants_text_input = True
    monkeypatch.setattr(app.panel, "focused_leaf", lambda: Field())
    panel.render()
    assert panel.view.page_id == "controls"
    panel.view.show("activity")
    panel.render()
    assert panel.view.page_id == "activity"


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
    assert view._icon("action", "copy_files", (255, 255, 255)) is not None
    assert view._icon("action", "no_such_action", (255, 255, 255)) is None
    assert view._icon("host", "nas", (255, 255, 255)) is not None
    assert view._icon("menu", "file", (255, 255, 255)) is not None


# --- the panes moving to the other screen (choose_screens) ---------------------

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


def test_choose_screens_says_so_where_there_is_nothing_to_choose(app, monkeypatch):
    logged = []
    monkeypatch.setattr(app, "log_info", logged.append)
    app.choose_screens()
    assert logged == ["There is only one screen: nothing to choose"]


def test_choosing_one_screen_moves_the_same_window_and_folds_it(app, monkeypatch):
    from xefm import screen_layout
    frames = [(768, 432), (472, 411)]
    _touch(app, monkeypatch, lambda: frames)
    panel = _opened(app)
    window = panel.window
    assert not panel.single
    moves, sizes = [], []
    monkeypatch.setattr(window, "update_platform_options", moves.append, raising=False)
    monkeypatch.setattr(window, "resize_to_px", lambda w, h: sizes.append(h), raising=False)
    monkeypatch.setattr(screen_layout, "single", lambda app: True)
    panel.reopen()
    assert panel.window is window                       # moved, not opened again
    assert moves == [{"android": {"display": "main"}}]
    assert panel.single and panel.compact and sizes
    monkeypatch.setattr(screen_layout, "single", lambda app: False)
    panel.reopen()
    assert moves[-1] == {"android": {"display": None}} and not panel.single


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

        def draw_text(self, x, y, text, style):
            drawn.append((text, style.fg))
            self._ctx.draw_text(x, y, text, style)

    def recording(view, ctx, *args, **kwargs):
        return real_draw(view, Ctx(ctx), *args, **kwargs)

    type(panel.view)._draw_keyboard = recording
    try:
        panel.view.show("keyboard")
        app.panel.render()
    finally:
        type(panel.view)._draw_keyboard = real_draw
    caps = [fg for text, fg in drawn if text == "q"]
    assert caps, drawn[:5]
    assert abs(apca_lc(caps[0], theme.button_secondary_bg)) >= LC_BODY - 1
