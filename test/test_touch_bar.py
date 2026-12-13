"""A status bar on a touch device (xefm.hint_bar's touch bar): its hints are
buttons with icons, a sideways swipe scrolls them whatever the window's
width, and a full-window viewer's bar is one too."""

import pytest
from puikit import Event, EventType

from xefm import hint_bar
from test_control_panel import _touch_app, single, touch_app  # noqa: F401 - fixtures


@pytest.fixture
def narrow(tmp_path):
    """A touch device too narrow for the file manager's hints in one row."""
    app = _touch_app(tmp_path, width=50)
    app.panel.render()
    yield app
    app._settle_listings()
    app.backend.close()
    hint_bar.set_touch(None)


@pytest.fixture
def tiny(tmp_path):
    """A touch device too narrow for the file list's buttons as cells."""
    app = _touch_app(tmp_path, width=24)
    app.panel.render()
    yield app
    app._settle_listings()
    app.backend.close()
    hint_bar.set_touch(None)


@pytest.fixture
def scrolling(tmp_path, monkeypatch):
    """A narrow touch device that cannot draw the buttons' icons: its row
    of buttons scrolls sideways instead of keeping cells (no Pillow)."""
    from xefm import touch_icons
    monkeypatch.setattr(touch_icons, "tinted_icon", lambda name, color: None)
    app = _touch_app(tmp_path, width=50)
    app.panel.render()
    yield app
    app._settle_listings()
    app.backend.close()
    hint_bar.set_touch(None)


def _gesture(app, *steps):
    for kind, x in steps:
        app.status.pointer(Event(kind, x=x, y=1.0, button="left"))


def test_the_status_bar_is_taller_with_buttons(tiny):
    app = tiny
    assert hint_bar.touch() is not None
    # Its height, and the screen edge's room under it (xefm.screen_edge).
    from xefm import screen_edge
    assert app._chrome_bands()[2] == pytest.approx(hint_bar.touch().height + screen_edge.INSET)
    strip = app.status.__dict__["_hint_strip"]
    # More buttons than the bar holds: the last cell holds the rest.
    assert strip._hits and isinstance(strip._hits[-1].target, hint_bar.MoreTarget)
    assert strip._content_w <= strip._rect[2]


def test_the_cells_are_one_width(tiny):
    # Evenly spaced: every cell, "more" too, is as wide as the next.
    strip = tiny.status.__dict__["_hint_strip"]
    widths = {round(hit.x1 - hit.x0, 6) for hit in strip._hits}
    assert len(widths) == 1


def test_with_more_shown_the_gaps_are_even(tiny):
    strip = tiny.status.__dict__["_hint_strip"]
    hits = strip._hits
    gaps = {round(b.x0 - a.x1, 6) for a, b in zip(hits, hits[1:])}
    assert len(gaps) == 1
    assert hits[-1].x1 == pytest.approx(strip._rect[2])


def test_a_pairs_words_go_once_under_both_its_buttons(narrow):
    # "↑/↓ select" in a dialog: two arrow buttons, "select" under them -
    # not a word of its own beside them, with no icon.
    from xefm.hint_bar import HintStrip, key
    strip = HintStrip()

    class Ctx:
        images = True

        def measure_text(self, text, style=None):
            return len(text)

    items = strip._items(Ctx(), [key("↑/↓", "select")], False, None)
    buttons = [i for i in items if i.kind == "button"]
    assert [b.icon for b in buttons] == ["arrow_upward", "arrow_downward"]
    assert {b.caption for b in buttons} == {"select"} and buttons[0].group == buttons[1].group
    assert [i.of_group for i in items if i.kind == "note"] == [True]


def test_more_lists_the_buttons_with_no_room_by_their_whole_names(tiny, monkeypatch):
    app = tiny
    strip = app.status.__dict__["_hint_strip"]
    more = strip._hits[-1].target
    names = [str(name) for name, _icon, _target, _chosen in more.entries]
    # The ones that take turns go first, the one used longest ago first;
    # the fixed buttons and the command palette stay in sight.
    assert "Drives…" in names and "History…" in names
    shown = [str(p.label) for p in app.status._parts()]
    assert "cmds" in shown and "Command Palette…" not in names
    assert "Parent Directory" not in names and "Back" not in names
    # Tapped, it lists them above the bar; choosing one runs its button
    # and brings it to the front of the ones that take turns.
    popped = []
    monkeypatch.setattr(app.panel, "popup_menu", lambda menu, x, y: popped.append((menu, x, y)))
    ran = []
    monkeypatch.setattr(app, "_run_action", lambda ctx, action: ran.append(action))
    x = strip._rect[0] + (strip._hits[-1].x0 + strip._hits[-1].x1) / 2
    _gesture(app, (EventType.MOUSE_DOWN, x), (EventType.MOUSE_UP, x),
             (EventType.MOUSE_CLICK, x))
    menu, _x, y = popped[-1]
    assert [str(item.label) for item in menu.items] == names
    assert y < app.panel.backend.size[1] - strip._rect[3]   # above the bar
    menu.items[names.index("Drives…")].activate()
    assert ran == ["drives"]
    assert app.touch_pool()[0] == "drives"
    labels = [str(p.label) for p in app.status._parts()]
    assert labels.index("drives") == labels.index("mkdir") + 1


def test_the_order_of_the_ones_that_take_turns_is_kept(tmp_path):
    from xefm.state_manager import XeFMStateManager
    from test_control_panel import _touch_app
    app = _touch_app(tmp_path)
    try:
        app.touch_pool_used("history")
        rest = ["share_files", "sync_current_to_other"]
        assert app.touch_pool() == ["history", "isearch", "favorites", "drives", *rest]
        db = app.state_manager
        again = type(app).touch_pool(type("A", (), {"_touch_pool": None, "state_manager": db})())
        assert again == ["history", "isearch", "favorites", "drives", *rest]
    finally:
        app._settle_listings()
        app.backend.close()
        hint_bar.set_touch(None)


def test_the_menu_brings_one_that_takes_turns_to_the_front(narrow, monkeypatch):
    app = narrow
    monkeypatch.setattr(app, "show_drives", lambda: None)

    def find(menu):
        for item in menu.items:
            sub = getattr(item, "submenu", None)
            if sub is not None:
                found = find(sub)
                if found:
                    return found
            elif getattr(item, "action", None) == "drives":
                return item

    app.menu_bar.set_menu(app._build_menu())
    find(app.menu_bar.menu).activate()
    assert app.touch_pool()[0] == "drives"


def test_the_commands_button_holds_the_right_end(narrow):
    labels = [str(p.label) for p in narrow.status._parts()]
    assert labels[-1] == "cmds"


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
    assert ran == ["go_parent"]


def test_the_file_lists_buttons_are_the_ones_used_often(narrow):
    # Not help or quit (the menu bar has them); rename and commands are
    # there whether or not a key is bound to them.
    app = narrow
    actions = [a for a, _label in app.status._TOUCH_HINTS]
    assert "help" not in actions and "quit" not in actions
    assert "rename" in actions and "command_palette" in actions
    labels = [h.label for h in app.status._parts()]
    assert "rename" in labels and "cmds" in labels and "help" not in labels


def test_a_swipe_scrolls_the_buttons_and_runs_nothing(scrolling, monkeypatch):
    app = scrolling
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
    start = strip._rect[0] + 0.5
    _gesture(app, (EventType.MOUSE_DOWN, start), (EventType.MOUSE_DRAG, start + 40.0),
             (EventType.MOUSE_UP, start + 40.0), (EventType.MOUSE_CLICK, start + 40.0))
    assert strip.offset == 0.0


def test_a_swipe_stops_at_the_last_button(scrolling):
    app = scrolling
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


def test_a_swipe_let_go_fast_keeps_going_and_slows(scrolling, monkeypatch):
    app = scrolling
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


def test_an_end_with_more_past_it_shows_a_chevron(scrolling):
    app = scrolling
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


def test_isearch_prev_and_next_are_buttons_of_their_own(narrow):
    app = narrow
    parts = app.status._isearch_hints()
    walk = next(p for p in parts if len(p.keys) == 2)
    assert walk.joiner == "" and [k.icon for k in walk.keys] == ["expand_less", "expand_more"]
    assert any(p.icon == "close" for p in parts)


def test_a_terminals_buttons_run_with_no_key_bound(narrow):
    app = narrow

    class View:
        running = True
        status_parts = None

        def takes_key(self, key, action):
            return False          # the program takes every key

        def run_action(self, action):
            pass

    session = type("S", (), {"view": View()})()
    parts = app._session_status_parts(session)
    assert [p.icon for p in parts] == ["folder", "close", "add", "apps"]
    assert all(p.keys[0].run is not None for p in parts)


def test_a_dialogs_hint_band_is_a_touch_bar(narrow):
    from xefm.dialog_geometry import draw_hint_row

    class Owner:
        pass

    drawn = []

    class Ctx:
        size_units = (50.0, 12.0)
        vector_shapes = True
        theme = narrow.panel.theme

        def line_height(self, style):
            return 1.0

        def measure_text(self, text, style=None):
            return len(text)

        def draw_frame_divider(self, y, style=None):
            drawn.append(("rule", y))

        def draw_child(self, widget, x, y, w, h, hints=None):
            drawn.append(("child", y, h))

        def draw_text(self, *a, **k):
            pass

    owner = Owner()
    hits = draw_hint_row(Ctx(), [hint_bar.key("Esc", "cancel", icon="close")],
                         surface_bg=(40, 40, 40), border=(80, 80, 80), owner=owner)
    height = hint_bar.touch().height
    assert hits == [] and "_hint_strip" in owner.__dict__
    assert ("rule", 12.0 - height) in drawn and any(d[0] == "child" and d[2] == height for d in drawn)


def test_a_button_with_no_icon_of_its_own_takes_its_keys(narrow):
    assert hint_bar.key_icon("Enter") == "keyboard_return"
    assert hint_bar.key_icon("Esc") == "close"
    assert hint_bar.key_icon("↓") == "arrow_downward"
    assert hint_bar.key_icon("Ctrl-Enter") == "" and hint_bar.key_icon("q") == ""


def test_the_status_bars_keyboard_button_steps_aside_for_a_dialog(single, touch_app):
    from test_control_panel import _main_text
    app = touch_app
    _main_text(app)
    assert app.status.__dict__["_touch_keyboard"] is not None
    from puikit.widgets import Label
    app.panel.push_layer(Label("dialog"), z=70, hints={"x": 10, "y": 10, "w": 20, "h": 3})
    _main_text(app)
    assert app.status.__dict__["_touch_keyboard"] is None


def test_the_right_stick_scrolls_the_active_pane(narrow, monkeypatch):
    # A scroll with no position (a gamepad's stick) goes to what has focus:
    # the active pane, whichever pane the pointer was last over.
    app = narrow
    for name in ("left", "right"):
        app.pm.active_pane = name
        app._sync_active()
        scrolled = []
        monkeypatch.setattr(app._active_view(), "scroll_by", scrolled.append)
        app.on_event(Event(EventType.MOUSE_SCROLL, hints={"scroll_units": -2.0}))
        assert scrolled == [2.0], name


def test_the_file_list_has_buttons_to_get_somewhere(narrow):
    """Back and forward right after parent; favorites, history, drives and
    find take turns before the command palette (#1155). Each has an icon of
    its own, shipped with XeFM."""
    import os
    from xefm import touch_icons
    actions = [a for a, _label in narrow.status._TOUCH_HINTS]
    assert actions[:3] == ["go_parent", "go_back", "go_forward"]
    assert actions[-1] == "command_palette"
    pool = [a for a, _label in narrow.status._TOUCH_POOL]
    assert sorted(pool) == ["drives", "favorites", "history", "isearch", "share_files",
                            "sync_current_to_other"]
    for action in ["go_back", "go_forward", *pool]:
        name = touch_icons.ACTION_ICONS[action]
        assert os.path.exists(os.path.join(touch_icons._ICON_DIR, f"{name}.png"))


def _actions(parts):
    """The actions a touch bar's buttons run, by their long names' owners."""
    return [str(p.long) for p in parts]


def test_share_is_a_button_only_where_there_is_a_share_sheet(narrow, monkeypatch):
    """Share takes turns on the file list and follows delete in selection
    mode (#1155) - but a platform with no share sheet (the web backend)
    shows no button that could only fail."""
    app = narrow
    monkeypatch.setattr(type(app), "_can_share", lambda self: True)
    app.status.invalidate()
    assert "Share…" in _actions(app.status._touch_hints())
    selection = _actions(app.status._selection_hints())
    assert selection.index("Share…") == selection.index("Move to Trash…") + 1
    monkeypatch.setattr(type(app), "_can_share", lambda self: False)
    app.status.invalidate()
    assert "Share…" not in _actions(app.status._touch_hints())
    assert "Share…" not in _actions(app.status._selection_hints())


def test_sync_takes_turns_and_has_a_whole_name(narrow):
    """Going to the other pane's directory has no menu item: its whole name
    in the "more" list is a label as short as a menu item's."""
    longs = _actions(narrow.status._touch_hints())
    assert "Other Pane's Folder" in longs
    labels = [str(p.label) for p in narrow.status._touch_hints()]
    assert "sync" in labels


def test_a_bar_whose_buttons_all_fit_reaches_the_right_end_too(tmp_path):
    """Selection mode's buttons fit with room to spare: the room goes evenly
    between them, as on a bar with "more", not left over at the right."""
    from test_control_panel import _touch_app
    app = _touch_app(tmp_path, width=90)
    try:
        app._run_action("filer", "selection_mode")
        app.status.invalidate()
        app.panel.render()
        args = app.status.__dict__["_hint_strip"]._buttons.args
        cells, full_w, gap = args[1], args[9], args[-1]
        assert not any(i.icon == hint_bar.MORE_ICON for i, _w in cells)
        used = sum(w for _i, w in cells) + gap * (len(cells) - 1)
        assert used == pytest.approx(full_w)
        assert gap > hint_bar._CELL_GAP
    finally:
        app._settle_listings()
        app.backend.close()
        hint_bar.set_touch(None)
