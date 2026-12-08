"""Which tips a Tip of the Day shows, and how a tip names an action (#1155):
a tip about a feature this XeFM lacks is left out, XeFM Pocket's own tips show
on a touch screen only, and a ``{key:...}`` placeholder names the action's
keys, its gamepad buttons and its place in the menu bar."""

import os

import pytest

from xefm import tips, updates
from xefm.menu_when import MenuItem, Shortcut, path_to
from puikit import Menu


def _title(index):
    return tips._TIP_IDS[index][0]


def _index(title_id):
    return next(i for i, (t, _b) in enumerate(tips._TIP_IDS) if t == title_id)


# --- the rotation --------------------------------------------------------------

def test_every_need_named_is_one_the_app_answers():
    from xefm.app import XeFMApp
    named = {need for needs in tips.NEEDS.values() for need in needs}
    assert named <= set(XeFMApp._TIP_NEEDS)
    titles = {t for t, _b in tips._TIP_IDS}
    assert set(tips.NEEDS) <= titles, "a need for a tip that is not in the list"


def test_the_rotation_keeps_the_tips_whose_needs_hold():
    everything = tips.rotation()
    assert everything == list(range(tips.tip_count()))
    nothing = tips.rotation(lambda need: False)
    assert 0 in nothing                          # Welcome needs nothing
    assert _index("tip.ask_the_os_index.title") not in nothing
    assert _index("tip.the_touch_bar.title") not in nothing
    touch_only = tips.rotation(lambda need: need == "touch")
    assert _index("tip.the_touch_bar.title") in touch_only
    assert _index("tip.the_gamepad.title") not in touch_only
    # Still in the whole list's order: the persisted position means one tip.
    assert touch_only == sorted(touch_only)


def test_the_closing_github_tips_stay_last():
    assert _title(tips.tip_count() - 1) == "tip.bugs_ideas_requests.title"
    assert _title(tips.tip_count() - 2) == "tip.recipes_and_show_and_tell.title"


def test_only_installs_with_the_command_have_the_cli():
    assert updates.has_cli("pip") and updates.has_cli("formula") and updates.has_cli("source")
    assert not updates.has_cli("dmg") and not updates.has_cli("msix")
    assert not updates.has_cli("android")


# --- menu items know their action ------------------------------------------------

def test_a_menu_item_learns_its_action_from_its_shortcut():
    keyed = MenuItem("Toggle Selection", shortcut=Shortcut("Space", "toggle_select_down"))
    unbound = MenuItem("Swap Displays", shortcut=Shortcut("", "swap_displays"))
    plain = MenuItem("About", shortcut="F1")
    assert keyed.action == "toggle_select_down" and keyed.shortcut == "Space"
    assert unbound.action == "swap_displays" and not unbound.shortcut
    assert plain.action is None


def test_path_to_finds_the_item_under_the_bar():
    bar = Menu(
        MenuItem("File", submenu=Menu(MenuItem("Quit", shortcut=Shortcut("Q", "quit")))),
        MenuItem("View", submenu=Menu(
            MenuItem("Theme", submenu=Menu(MenuItem("Next", action="next_theme"))))),
    )
    assert path_to(bar, "quit") == ["File", "Quit"]
    assert path_to(bar, "next_theme") == ["View", "Theme", "Next"]
    assert path_to(bar, "nothing") is None


# --- how a tip names an action -------------------------------------------------------

@pytest.fixture
def app(tmp_path):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    a = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                         state_manager=XeFMStateManager(db_path=os.path.join(root, "state.db")))
    a.file_monitor.stop_monitoring()
    a.file_monitor.enabled = False
    a._settle_listings()
    yield a
    backend.close()


@pytest.fixture
def bind(app, monkeypatch):
    """Bind ``action`` to ``keys`` in the filer, whatever the preset says."""
    real = app.keys.get_keys_for_action
    bound = {}

    def get(action, context):
        if action in bound:
            return (bound[action], None) if context == "filer" else ([], None)
        return real(action, context)
    monkeypatch.setattr(app.keys, "get_keys_for_action", get)
    return bound.__setitem__


def test_a_reference_names_the_keys_and_the_menu(app, bind):
    bind("switch_pane", ["TAB"])
    assert app._tip_reference("switch_pane") == "`Tab` key and `Go ▸ Switch Pane` in menu bar"


def test_gamepad_buttons_show_only_where_a_gamepad_works(app, bind, monkeypatch, letters):
    letters.set_letters("a-bottom", "a")
    bind("toggle_select_down", ["SPACE", "WEST"])
    without = app._tip_reference("toggle_select_down")
    assert "`X`" not in without and without.startswith("`Space` key and ")
    monkeypatch.setattr(app, "_has_gamepad", lambda: True)
    assert app._tip_reference("toggle_select_down") == \
        "`Space` key / `X` button and `Select ▸ Toggle Selection` in menu bar"


def test_an_action_with_no_key_is_named_by_its_menu_item(app, bind):
    bind("jump_to_path", [])
    assert app._tip_reference("jump_to_path") == "`Go ▸ Jump to Path…` in menu bar"


def test_an_action_with_neither_reads_unbound(app):
    from xefm.app import UNBOUND_KEYS
    assert app._tip_reference("no_such_action") == f"`{UNBOUND_KEYS}`"


def test_the_dialog_renders_references(app, bind):
    bind("switch_pane", ["TAB"])
    text = tips.render_tip(1, reference=app._tip_reference)
    assert "Press `Tab` key and `Go ▸ Switch Pane` in menu bar to switch" in text


# --- what the app leaves out ----------------------------------------------------------

def test_the_desktop_leaves_out_the_touch_tips(app):
    shown = app._tip_rotation()
    assert _index("tip.the_touch_bar.title") not in shown
    assert _index("tip.two_screens.title") not in shown
    assert 0 in shown


def test_a_touch_device_shows_its_tips_and_not_the_log_pane(tmp_path, monkeypatch):
    from test_control_panel import _opened, _touch_app
    from xefm.hint_bar import set_touch
    app = _touch_app(tmp_path)
    try:
        _opened(app)                             # the log moves to Activity
        monkeypatch.setattr(app, "_has_gamepad", lambda: True)
        monkeypatch.setattr(app, "_agent_installed", lambda: False)
        shown = app._tip_rotation()
        assert _index("tip.the_touch_bar.title") in shown
        assert _index("tip.the_gamepad.title") in shown
        assert _index("tip.the_log_pane_is_a_pane.title") not in shown
        assert _index("tip.an_ai_agent_beside_your_files.title") not in shown
    finally:
        app._settle_listings()
        app.backend.close()
        set_touch(None)


def test_a_need_that_fails_leaves_its_tip_out(app, monkeypatch):
    def broken(self):
        raise RuntimeError("no")
    monkeypatch.setitem(app._TIP_NEEDS, "os_index", broken)
    assert _index("tip.ask_the_os_index.title") not in app._tip_rotation()


# --- face buttons by letter ---------------------------------------------------------

@pytest.fixture
def letters():
    from xefm.keymaps import gamepad
    saved = dict(gamepad._LETTERS)
    yield gamepad
    gamepad._LETTERS.clear()
    gamepad._LETTERS.update(saved)


def test_face_buttons_show_the_letter_the_pad_reports(letters):
    from xefm.config import KeyBindings
    fmt = KeyBindings({}).format_key_for_display
    letters._LETTERS.clear()
    assert fmt("WEST") == "West"                 # nothing settled: positions
    letters.set_letters("a-bottom", "a")
    assert [fmt(k) for k in ("WEST", "NORTH", "CONFIRM", "CANCEL", "L1-WEST", "START")] == \
        ["X", "Y", "A", "B", "L1-X", "Start"]
    letters.set_letters("a-right", "b")
    assert [fmt(k) for k in ("WEST", "NORTH", "CONFIRM", "CANCEL")] == ["Y", "X", "B", "A"]
    # The D-pad shows as its arrows, the stick clicks as L3 / R3.
    assert [fmt(k) for k in ("L1-DPAD_LEFT", "DPAD_UP", "THUMB_L", "THUMB_R-WEST")] == \
        ["L1-←", "↑", "L3", "R3-Y"]


def test_the_help_says_which_keys_are_buttons(app, bind, letters):
    letters.set_letters("a-bottom", "a")
    bind("go_parent", ["BACKSPACE", "CANCEL"])
    assert app._help_keys_cell("go_parent") == "`Backspace`, `B` button"
    assert "| `Backspace`, `B` button |" in app._help_markdown()
    assert app._help_keys_cell("no_such_action") == ""
