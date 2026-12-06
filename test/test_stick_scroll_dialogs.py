"""A gamepad's right stick scrolls an open dialog (XeFM Pocket).

The stick's scroll is a MOUSE_SCROLL with no position, which PuiKit aims at
the focus (``puikit.event.aimed_at_focus``) - for a modal, the dialog. The
dialogs routed mouse events by where they landed, so a scroll that landed
nowhere was swallowed and the Help dialog could not be scrolled with the stick.

Run with: python -m pytest test/test_stick_scroll_dialogs.py -v
"""

from puikit import Panel
from puikit.backends.memory_backend import MemoryBackend
from puikit.event import Event, EventType

from xefm.keymaps import gamepad
from xefm.text_dialog import show_markdown


def _stick(units):
    # What the Android backend sends for a tilted right stick.
    return Event(EventType.MOUSE_SCROLL, scroll=0,
                 hints={"scroll_units": units, "scroll_units_x": 0.0, "source": "stick"})


def test_the_stick_scrolls_a_markdown_dialog():
    backend = MemoryBackend(width=80, height=20)
    backend.open()
    try:
        panel = Panel(backend)
        panel.set_reduced_motion(True)
        source = "\n\n".join(f"line {i}" for i in range(200))
        dialog = show_markdown(panel, source, title="Help")
        panel.render()
        assert dialog.md.offset == 0
        panel.dispatch_event(_stick(-5.0))     # tilted down: reveal what is below
        panel.render()
        assert dialog.md.offset > 0
        assert panel.has_layer(dialog)         # scrolled, not closed
    finally:
        backend.close()


def test_the_top_button_opens_the_menu_and_the_left_one_marks():
    keys = gamepad.bindings()
    assert (keys["context_menu"], keys["context_menu_dir"]) == (["NORTH"], ["L1-NORTH"])
    assert (keys["toggle_select_down"], keys["select_by_pattern"]) == (["WEST"], ["L1-WEST"])
