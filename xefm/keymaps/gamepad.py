"""The keys a gamepad adds to every keymap preset (XeFM Pocket, #1059).

A gamepad's confirm button (SOUTH), cancel button (EAST) and plain D-pad
already arrive as ENTER, ESCAPE and the arrows (PuiKit ``puikit.gamepad``),
so every preset answers them. What is left arrives under the button's own
name - the face buttons by compass point, the rest by name, with L1 / R1 held
as modifiers (``L1-DPAD_LEFT``) - and is bound here.

These are *added* to whatever the preset binds (``keymap_presets.apply``), not
laid over it: a preset never names a gamepad key, and a pad should work the
same whichever preset the keyboard uses. ``config.py``'s ``KEY_BINDINGS``
still has the last word. Tentative: the mapping is to be settled on a real
device.
"""


def bindings() -> dict:
    """Action name -> gamepad keys to add."""
    return {
        'toggle_select_down': ['NORTH'],           # Y on most pads: mark and move on
        'context_menu': ['WEST'],                  # X on most pads
        'command_palette': ['START'],
        # SELECT flips between the panes and the session used last, as
        # Ctrl-` does - the way back from a terminal, whose keys otherwise
        # all go to the program in it.
        'switch_screen': ['SELECT'],
        'terminal.switch_screen': ['SELECT'],
        'agent_chat.switch_screen': ['SELECT'],
        'menu': ['L1-SELECT'],
        'go_parent': ['L1-EAST'],                  # L1 + cancel: one level up
        'go_back': ['L1-DPAD_LEFT'],
        'go_forward': ['L1-DPAD_RIGHT'],
        # L1 / R1 tapped alone step through the window's tabs (the file
        # manager and each session); held, they are modifiers.
        'prev_screen': ['L1'],
        'next_screen': ['R1'],
        'control_panel_prev_page': ['L2'],
        'control_panel_next_page': ['R2'],
    }
