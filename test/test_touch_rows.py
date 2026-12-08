"""On a touch screen a row is as tall as a finger needs (PuiKit's
tap_height, #1155): the file pane counts rows of that height, a tap or a
wheel notch finds the row under it, and a dialog that would not fit the
screen gives the height back."""

import os
import shutil
import tempfile
from types import SimpleNamespace

import pytest
from puikit import Panel, PROFILE_GUI_DESKTOP
from puikit.backends.memory_backend import MemoryBackend
from puikit.capability import CapabilityProfile
from puikit.event import Event, EventType

from xefm.dialog_geometry import fit_pitch, tap_height, tap_pitch
from xefm.file_list_manager import FileListManager
from xefm.file_pane import FilePane
from xefm.path import Path

TOUCH = CapabilityProfile({**PROFILE_GUI_DESKTOP, "touch": True})


class _TouchBackend(MemoryBackend):
    @property
    def tap_height(self) -> float:
        return 2.0


class _Config:
    SHOW_HIDDEN_FILES = True
    DATE_FORMAT = "short"
    SEPARATE_EXTENSIONS = True
    MAX_EXTENSION_LENGTH = 5
    DEFAULT_SORT_MODE = "filename"


def test_the_helpers_read_any_puikit():
    assert tap_height(SimpleNamespace()) == 0.0          # a PuiKit before tap_height
    assert tap_height(SimpleNamespace(tap_height=2.0)) == 2.0
    assert tap_pitch(SimpleNamespace(tap_height=2.0), 1.4) == 2.0
    assert tap_pitch(SimpleNamespace(tap_height=2.0), 2.5) == 2.5


def test_a_dialog_too_tall_for_the_screen_gives_the_height_back():
    assert fit_pitch(2.0, 1.4, 6, 0.0) == 2.0            # it fits
    assert fit_pitch(2.0, 1.4, 6, 1.2) == pytest.approx(1.8)
    assert fit_pitch(2.0, 1.4, 6, 30.0) == 1.4           # never under a pointer's


@pytest.fixture
def pane():
    tmp = os.path.realpath(tempfile.mkdtemp())
    for i in range(20):
        with open(os.path.join(tmp, f"file{i:02d}.txt"), "w") as f:
            f.write("x")
    flm = FileListManager(_Config())
    data = {"path": Path(tmp), "focused_index": 0, "selected_files": set(),
            "filter_pattern": "", "sort_mode": "filename", "sort_reverse": False,
            "layout": None}
    flm.apply_listing(data, flm.compute_listing(Path(tmp)))
    yield data
    shutil.rmtree(tmp, ignore_errors=True)


def _drawn(pane, backend):
    view = FilePane(pane, config=_Config())
    view.active = True
    panel = Panel(backend)
    panel.add(view, x=0, y=0, w=60, h=12, hints={"surface": "content"})
    panel.render()
    return view


def test_a_touch_pane_counts_rows_of_the_tap_height(pane):
    view = _drawn(pane, _TouchBackend(width=60, height=12, capabilities=TOUCH))
    assert view._pitch == 2.0
    plain = _drawn(pane, MemoryBackend(width=60, height=12, capabilities=PROFILE_GUI_DESKTOP))
    assert plain._pitch == 1.0
    assert view._viewport_rows < plain._viewport_rows


def test_a_tap_finds_the_row_under_it(pane):
    view = _drawn(pane, _TouchBackend(width=60, height=12, capabilities=TOUCH))
    my = view._margin_y
    tap = lambda y: Event(EventType.MOUSE_CLICK, x=5.0, y=my + y, button="left")  # noqa: E731
    assert view._row_at(tap(0.5)) == 0
    assert view._row_at(tap(1.9)) == 0                   # still the first, tall row
    assert view._row_at(tap(2.1)) == 1
    view.offset = 3.0                                     # scrolled three rows
    assert view._row_at(tap(0.5)) == 3


def test_a_scroll_moves_by_units_and_a_notch_by_a_row(pane):
    view = _drawn(pane, _TouchBackend(width=60, height=12, capabilities=TOUCH))
    view.scroll_by(4.0)                                   # a 4-unit drag
    assert view.offset == 2.0
    view.handle_event(Event(EventType.MOUSE_SCROLL, x=5.0, y=1.0, scroll=-1))
    assert view.offset == 3.0


def test_the_chrome_is_as_tall_as_a_finger_needs():
    from xefm.app import _path_row_height
    from xefm.screen_strip import strip_height
    from xefm.tab_strip import TAB_HEIGHT_GUI, tab_height
    touch = SimpleNamespace(tap_height=2.0, vector_shapes=True)
    plain = SimpleNamespace(tap_height=0.0, vector_shapes=True)
    assert tab_height(touch) == 2.0 and tab_height(plain) == TAB_HEIGHT_GUI
    assert _path_row_height(touch, 0.3) == 2.0 and _path_row_height(plain, 0.3) == 1.3
    backend = SimpleNamespace(capabilities=PROFILE_GUI_DESKTOP, base_size=(10, 20))
    assert strip_height(backend, 2.0) == pytest.approx(strip_height(backend) + 2.0 - TAB_HEIGHT_GUI)


def test_the_touch_bar_keeps_its_buttons_a_finger_tall():
    from xefm import hint_bar
    from xefm.control_panel import TOUCH_BAR_HEIGHT
    hint_bar.set_touch(hint_bar.Touch(height=TOUCH_BAR_HEIGHT))
    try:
        inset = 2 * hint_bar._BUTTON_INSET
        assert hint_bar.touch_bar_height_for(0.0) == TOUCH_BAR_HEIGHT
        assert hint_bar.touch_bar_height_for(1.0) == TOUCH_BAR_HEIGHT    # already taller
        assert hint_bar.touch_bar_height_for(3.0) == 3.0 + inset         # a smaller font
        ctx = SimpleNamespace(vector_shapes=True, tap_height=3.0)
        assert hint_bar.touch_bar_height(ctx) == 3.0 + inset
    finally:
        hint_bar.set_touch(None)


def test_the_control_panels_menu_bar_is_a_finger_tall(tmp_path, monkeypatch):
    from test_control_panel import _opened, _touch_app
    from xefm import control_panel
    from xefm.hint_bar import set_touch
    app = _touch_app(tmp_path)
    try:
        monkeypatch.setattr(control_panel, "single_touch_screen", lambda backend: False)
        panel = _opened(app)
        monkeypatch.setattr(type(panel.panel), "tap_height", property(lambda self: 4.0))
        panel._fit()
        slot = next(s for s in panel.panel._children if s.widget is panel.menu_bar)
        assert slot.rect.h >= 4.0
    finally:
        app._settle_listings()
        app.backend.close()
        set_touch(None)


def test_an_empty_panes_line_is_a_whole_row(pane):
    """"(empty)" fills the row's full height and sits in its middle, like
    the file rows around it would."""
    view = _drawn(pane, _TouchBackend(width=60, height=12, capabilities=TOUCH))
    calls = []
    ctx = SimpleNamespace(
        vector_shapes=True, colored_underlines=False, size_units=(60.0, 12.0),
        background=None, theme=SimpleNamespace(muted_text=None),
        measure_text=lambda t: float(len(t)),
        fill_rect=lambda x, y, w, h, style: calls.append(("fill", y, h)),
        draw_text=lambda x, y, text, style: calls.append(("text", y, text)))
    view._draw_cursor = lambda *a, **k: None
    view._draw_message(ctx, "(empty)", 0.0, 1.0, 0.0)
    assert ("fill", 1.0, 2.0) in calls
    assert ("text", 1.5, "(empty)") in calls


def test_a_long_press_opens_the_rows_context_menu(pane):
    """A long press (PuiKit's CONTEXT_MENU) asks the pane for the menu a
    right click opens, on the row under the finger."""
    if not hasattr(EventType, "CONTEXT_MENU"):
        pytest.skip("PuiKit before CONTEXT_MENU")
    view = _drawn(pane, _TouchBackend(width=60, height=12, capabilities=TOUCH))
    asked = []
    view.on_context = lambda index, x, y: asked.append(index)
    my = view._margin_y
    assert view.handle_event(Event(EventType.CONTEXT_MENU, x=5.0, y=my + 2.5))
    assert asked == [1]
