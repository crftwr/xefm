"""GAMEPAD_MODIFIERS: which gamepad buttons are modifiers, and the gamepad's
keys following them (XeFM Pocket, #1059)."""

from types import SimpleNamespace

from xefm import keymap_presets
from xefm.keymaps import gamepad


def test_the_default_is_l1_and_r1():
    assert gamepad.modifiers(SimpleNamespace()) == ("L1", "R1")
    assert gamepad.bindings() == gamepad.bindings(("L1", "R1"))
    assert gamepad.bindings()["go_back"] == ["L1-DPAD_LEFT"]


def test_the_triggers_trade_places_with_the_shoulders():
    keys = gamepad.bindings(("L2", "R2"))
    assert keys["go_back"] == ["L2-DPAD_LEFT"]
    assert keys["menu"] == ["SELECT"]                   # no modifier: untouched
    assert keys["prev_screen"] == ["L2"] and keys["next_screen"] == ["R2"]
    # The shoulders take the triggers' old part, which is none.
    assert not any(k in ("L1", "R1") for keys_ in keys.values() for k in keys_)
    assert keys["command_palette"] == ["START"]          # untouched


def test_swapped_order_and_a_three_way_trade():
    assert gamepad.bindings(("R1", "L1"))["go_back"] == ["R1-DPAD_LEFT"]
    keys = gamepad.bindings(("R2", "L1"))
    assert keys["go_back"] == ["R2-DPAD_LEFT"]           # first role: R2
    assert keys["next_screen"] == ["L1"]                 # second role: L1


def test_one_modifier_leaves_out_what_the_second_would_hold():
    keys = gamepad.bindings(("L2",))
    assert keys["go_back"] == ["L2-DPAD_LEFT"]
    assert keys["next_screen"] == ["R1"]                 # R1 is a plain button
    assert "go_back" not in gamepad.bindings(())


def test_a_wrong_setting_falls_back_with_a_warning(caplog):
    for wrong in (["SOUTH"], ["L1", "L1"], 3, ["START"]):
        caplog.clear()
        assert gamepad.modifiers(SimpleNamespace(GAMEPAD_MODIFIERS=wrong)) == ("L1", "R1")
        assert "GAMEPAD_MODIFIERS" in caplog.text
    assert gamepad.modifiers(SimpleNamespace(GAMEPAD_MODIFIERS="l2")) == ("L2",)


def test_the_preset_takes_the_setting():
    config = SimpleNamespace(KEY_BINDINGS={}, GAMEPAD_MODIFIERS=["L2", "R2"])
    keymap_presets.apply(config, keymap_presets.FALLBACK)
    assert "L2-DPAD_LEFT" in config.KEY_BINDINGS["go_back"]
    assert "L1-DPAD_LEFT" not in config.KEY_BINDINGS["go_back"]


def test_a_trigger_combination_parses_as_a_modifier():
    from xefm.config import _parse_key
    problems = []
    key, mods, _mode = _parse_key("L2-DPAD_LEFT", problems)
    assert (key, mods, problems) == ("dpad_left", frozenset({"l2"}), [])
    key, mods, _mode = _parse_key("THUMB_R-SOUTH", problems)
    assert (key, mods, problems) == ("south", frozenset({"thumb_r"}), [])


def test_the_app_hands_the_backend_the_same_modifiers(tmp_path):
    import os
    import pytest
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    try:
        app = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                               state_manager=XeFMStateManager(db_path=os.path.join(root, "s.db")))
        app.file_monitor.stop_monitoring()
        app.file_monitor.enabled = False
        assert backend.gamepad.modifiers == ("l1", "r1")
        app.config.GAMEPAD_MODIFIERS = ["L2", "R2"]
        app._apply_keymap_preset()
        assert backend.gamepad.modifiers == ("l2", "r2")
        assert app.keys.get_keys_for_action("go_back")[0][-1] == "L2-DPAD_LEFT"
        assert backend.gamepad.position("a") == "south"
        app.config.GAMEPAD_LAYOUT = "a-right"
        app._apply_keymap_preset()
        assert backend.gamepad.position("a") == "east"
        assert backend.gamepad.position("b") == "south"
        assert backend.gamepad.modifiers == ("l2", "r2")
    finally:
        backend.close()


def test_layout_is_a_bottom_unless_set():
    assert gamepad.layout(SimpleNamespace()) == "a-bottom"
    assert gamepad.layout(SimpleNamespace(GAMEPAD_LAYOUT="A-Right")) == "a-right"


def test_a_wrong_layout_warns_and_keeps_a_bottom(caplog):
    with caplog.at_level("WARNING"):
        assert gamepad.layout(SimpleNamespace(GAMEPAD_LAYOUT="nintendo")) == "a-bottom"
    assert "GAMEPAD_LAYOUT" in caplog.text


def test_each_layout_places_every_face_button_once():
    for table in gamepad.LAYOUTS.values():
        assert sorted(table) == ["a", "b", "x", "y"]
        assert sorted(table.values()) == ["east", "north", "south", "west"]


# --- CONFIRM / CANCEL: the confirm and cancel buttons, standing for ENTER / ESCAPE


def _key(name):
    from puikit import Event, EventType
    return Event(type=EventType.KEY, key=name)


def test_cancel_goes_up_a_level_in_the_file_list():
    assert gamepad.bindings()["go_parent"] == ["CANCEL"]
    assert "L1-EAST" not in sum(gamepad.bindings().values(), [])


def test_cancel_unbound_does_what_escape_does():
    from xefm.config import KeyBindings
    # go_parent rebound without CANCEL, which the defaults give it
    kb = KeyBindings({"unselect_all": ["ESCAPE"], "go_parent": ["BACKSPACE"]})
    assert kb.find_action_for_event(_key("cancel"), context="filer") == "unselect_all"
    assert kb.find_action_for_event(_key("confirm"), context="filer") == \
        kb.find_action_for_event(_key("enter"), context="filer")
    assert kb.is_action_for_event(_key("cancel"), "unselect_all", context="filer")
    assert kb.sequence_lookup([_key("cancel")], context="filer") == ("unselect_all", False)


def test_cancel_bound_keeps_its_own_meaning_and_escape_its_own():
    from xefm.config import KeyBindings
    kb = KeyBindings({"unselect_all": ["ESCAPE"], "go_parent": ["CANCEL"]})
    assert kb.find_action_for_event(_key("cancel"), context="filer") == "go_parent"
    assert kb.find_action_for_event(_key("escape"), context="filer") == "unselect_all"
    assert not kb.is_action_for_event(_key("cancel"), "unselect_all", context="filer")
    assert kb.sequence_lookup([_key("cancel")], context="filer") == ("go_parent", False)


def test_confirm_with_a_modifier_is_read_as_the_confirm_button():
    # PuiKit delivers a face button held with L1 by where it sits (no key
    # stands for the combination): 'L1-CONFIRM' is written by meaning and
    # matches it; CONFIRM alone stays the key PuiKit sends.
    from xefm.config import _parse_key
    assert _parse_key("L1-CONFIRM", []) == ("south", frozenset({"l1"}), "key")
    assert _parse_key("R1-CANCEL", []) == ("east", frozenset({"r1"}), "key")
    assert _parse_key("CONFIRM", []) == ("confirm", frozenset(), "key")
    assert gamepad.bindings()["open_with_os"] == ["L1-CONFIRM"]
