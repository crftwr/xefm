"""The touch bars' recent slots (#1155, xefm.touch_recent): an action reached
through a menu or the command palette on a touch device gets a button of its
own after the bar's fixed ones, which keeps its place."""

import os

import pytest
from puikit.menu import Menu

from xefm import hint_bar
from xefm.state_manager import XeFMStateManager
from xefm.touch_recent import RecentSlots, fallback_label, menu_label
from test_control_panel import _touch_app


# --- the slots ----------------------------------------------------------------


def test_an_action_takes_a_free_slot():
    recent = RecentSlots(size=3)
    assert recent.reached("filer", "a")
    assert recent.reached("filer", "b")
    assert recent.slots("filer") == ["a", "b"]


def test_a_fixed_button_stays_out():
    recent = RecentSlots(size=3)
    assert not recent.reached("filer", "copy_files", fixed={"copy_files"})
    assert recent.slots("filer") == []


def test_the_ways_of_reaching_stay_out():
    recent = RecentSlots(size=3)
    assert not recent.reached("filer", "command_palette")
    assert recent.slots("filer") == []


def test_reached_again_it_keeps_its_slot():
    recent = RecentSlots(size=3)
    for action in ("a", "b", "c"):
        recent.reached("filer", action)
    assert not recent.reached("filer", "a")
    assert recent.slots("filer") == ["a", "b", "c"]


def test_a_new_one_takes_the_slot_used_longest_ago_in_its_place():
    recent = RecentSlots(size=3)
    for action in ("a", "b", "c"):
        recent.reached("filer", action)
    recent.reached("filer", "a")         # a is the most recently used now
    assert recent.reached("filer", "d")  # b goes, and d sits where b was
    assert recent.slots("filer") == ["a", "d", "c"]


def test_a_tap_keeps_a_slot_from_going_next():
    recent = RecentSlots(size=2)
    recent.reached("filer", "a")
    recent.reached("filer", "b")
    recent.used("filer", "a")
    recent.reached("filer", "c")
    assert recent.slots("filer") == ["a", "c"]


def test_each_bar_has_its_own_slots():
    recent = RecentSlots(size=3)
    recent.reached("filer", "a")
    recent.reached("terminal", "b")
    assert recent.slots("filer") == ["a"] and recent.slots("terminal") == ["b"]


def test_forgetting_one_leaves_the_others_in_place():
    recent = RecentSlots(size=3)
    for action in ("a", "b", "c"):
        recent.reached("filer", action)
    recent.forget("filer", "b")
    assert recent.slots("filer") == ["a", "c"]


def test_the_slots_are_kept_between_runs(tmp_path):
    store = XeFMStateManager(db_path=os.path.join(str(tmp_path), "state.db"))
    recent = RecentSlots(store, size=2)
    recent.reached("filer", "a")
    recent.reached("filer", "b")
    recent.used("filer", "a")
    again = RecentSlots(store, size=2)
    assert again.slots("filer") == ["a", "b"]
    again.reached("filer", "c")          # b was used longest ago
    assert again.slots("filer") == ["a", "c"]


def test_a_broken_state_starts_empty():
    class Store:
        def get_state(self, key, default=None):
            return {"filer": {"slots": ["a", 3, "a", "command_palette"], "lru": "x"},
                    "bad": [1]}

        def set_state(self, key, value):
            pass

    recent = RecentSlots(Store(), size=3)
    assert recent.slots("filer") == ["a"] and recent.slots("bad") == []


def test_labels():
    assert menu_label("Details...") == "Details"
    assert menu_label("詳細…") == "詳細"
    assert fallback_label("copy_paths_to_clipboard") == "copy paths to clipboard"
    assert fallback_label("skill:tidy-up") == "tidy up"
    assert fallback_label("my_ext.do_it") == "do it"


# --- on the bars ----------------------------------------------------------------


@pytest.fixture
def touch(tmp_path):
    app = _touch_app(tmp_path)
    app.panel.render()
    yield app
    app._settle_listings()
    app.backend.close()
    hint_bar.set_touch(None)


def _item(menu: Menu, action: str):
    for item in menu.items:
        sub = getattr(item, "submenu", None)
        if sub is not None:
            found = _item(sub, action)
            if found is not None:
                return found
        elif getattr(item, "action", None) == action:
            return item
    return None


def _labels(app):
    return [str(p.label) for p in app.status._parts()]


def test_a_menu_item_puts_its_action_on_the_bar(touch):
    app = touch
    item = _item(app.menu_bar.menu, "toggle_hidden")
    assert item is not None
    item.activate()
    assert app.touch_recent.slots("filer") == ["toggle_hidden"]
    parts = app.status._touch_hints()
    assert [str(p.label) for p in parts][-1] == menu_label(str(item.label))
    assert parts[-1].icon == app.status._RECENT_ICON


def test_an_action_the_bar_holds_does_not_come_in_again(touch, monkeypatch):
    app = touch
    before = _labels(app)
    monkeypatch.setattr(app, "_run_action", lambda *a, **k: False)
    app._menu("copy_files")
    assert _labels(app) == before


def test_a_recent_button_runs_its_action(touch, monkeypatch):
    app = touch
    monkeypatch.setattr(app, "_run_action", lambda *a, **k: False)
    app._menu("toggle_hidden")
    ran = []
    monkeypatch.setattr(app, "_run_action", lambda ctx, action: ran.append(action))
    app.status._parts()[-1].keys[0].run()
    assert ran == ["toggle_hidden"]


def test_the_palette_puts_its_action_on_the_bar(touch, monkeypatch):
    app = touch
    from xefm import app as xefm_app
    shown = {}
    monkeypatch.setattr(xefm_app, "show_filter_list",
                        lambda panel, rows, **kw: shown.update(rows=rows, **kw))
    app.show_command_palette()
    row = next(r for r in shown["rows"] if r.name == "toggle_hidden")
    monkeypatch.setattr(app, "_run_action", lambda *a, **k: False)
    shown["on_accept"](row)
    assert "toggle_hidden" in app.touch_recent.slots("filer")


def test_nothing_is_kept_off_a_touch_device(touch, monkeypatch):
    app = touch
    hint_bar.set_touch(None)
    monkeypatch.setattr(app, "_run_action", lambda *a, **k: False)
    app._menu("toggle_hidden")
    assert app.touch_recent.slots("filer") == []


def test_the_activity_screen_keeps_only_what_it_runs(touch, monkeypatch):
    app = touch
    monkeypatch.setattr(app, "_activity_on", lambda: True)
    monkeypatch.setattr(app, "_run_action", lambda *a, **k: False)
    app._menu("toggle_hidden")         # acts on the panes: not here
    assert app.touch_recent.slots("activity") == []
    assert app.touch_recent.slots("filer") == []


def test_a_slot_that_cannot_run_any_more_is_let_go(touch):
    app = touch
    app.touch_recent.reached("filer", "gone_extension.action")
    app.status.invalidate()
    assert "gone extension" not in " ".join(_labels(app))
    assert app.touch_recent.slots("filer") == []


def test_a_terminals_bar_has_its_recent_slots(touch):
    app = touch
    ran = []

    class View:
        running = True
        status_parts = None

        def takes_key(self, key, action):
            return False

        def palette_actions(self):
            return {"terminal.paste"}

        def run_action(self, action):
            ran.append(action)
            return True

    app.touch_recent.reached("terminal", "terminal.paste")
    session = type("S", (), {"view": View()})()
    parts = app._session_status_parts(session)
    assert [p.icon for p in parts][:4] == ["folder", "close", "add", "apps"]
    assert str(parts[-1].label) == "paste"
    parts[-1].keys[0].run()
    assert ran == ["terminal.paste"]


def test_a_context_menu_item_puts_its_action_on_the_bar(touch, monkeypatch):
    app = touch
    monkeypatch.setattr(app, "show_sort_menu", lambda: None)
    menu = app._tracked_menu(app._dir_context_menu(app.active_pane()))
    item = _item(menu, "sort")
    assert item is not None
    item.activate()
    assert app.touch_recent.slots("filer") == ["sort"]
