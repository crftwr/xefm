"""A menu item's shortcut names the input in hand (#1155): a keyboard key
while there is a keyboard, a gamepad button once a pad is in use, nothing on
a bare touch screen - and the menu is named again when that changes."""

from xefm.app import XeFMApp


class _Keys:
    def format_key_for_display(self, key):
        return key


class _App:
    def __init__(self, keyboard, pad):
        self.keyboard, self.pad = keyboard, pad
        self.keys = _Keys()
        self.built = 0
        self.menu_bar = self

    def _keyboard_in_hand(self):
        return self.keyboard

    def _pad_in_hand(self):
        return self.pad

    def set_menu(self, menu):
        self.built += 1

    def _build_menu(self):
        return None

    _shortcut_for_input = XeFMApp._shortcut_for_input
    _sync_menu_inputs = XeFMApp._sync_menu_inputs


BOUND = ["C", "WEST"]


def test_a_keyboard_names_its_key():
    assert _App(True, True)._shortcut_for_input(BOUND) == "C"
    assert _App(True, False)._shortcut_for_input(BOUND) == "C"


def test_a_pad_alone_names_its_button():
    assert _App(False, True)._shortcut_for_input(BOUND) == "WEST"
    assert _App(False, True)._shortcut_for_input(["C"]) == ""


def test_a_bare_touch_screen_names_nothing():
    assert _App(False, False)._shortcut_for_input(BOUND) == ""


def test_a_keyboard_without_a_key_for_it_names_the_pads_button():
    assert _App(True, True)._shortcut_for_input(["WEST"]) == "WEST"
    assert _App(True, False)._shortcut_for_input(["WEST"]) == ""


def test_the_menu_is_named_again_when_the_input_changes():
    app = _App(False, False)
    app._sync_menu_inputs()           # never built: nothing to redo
    assert app.built == 0
    app._shortcut_for_input(BOUND)    # built for touch alone
    app._sync_menu_inputs()
    assert app.built == 0
    app.keyboard = True               # a keyboard attached
    app._sync_menu_inputs()
    assert app.built == 1
