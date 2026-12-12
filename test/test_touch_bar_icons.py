"""Every button on a touch bar - a dialog's hint band, a viewer's status bar -
has an icon. A key with a modifier, a letter or a function key has none of
its own (hint_bar.key_icon), so the dialogs and viewers that name one give
its button an icon by what it does. A pair of keys that do different things
(``+/- zoom``, ``n/Shift-N jump``) is a button for each, not one that only
presses the first."""

import os
from types import SimpleNamespace

import pytest
from puikit import Event, EventType

from xefm import _config, hint_bar, keymap_presets
from xefm.choice_dialog import ChoiceDialog
from xefm.config import config_manager
from xefm.diff_viewer import DiffViewer
from xefm.directory_diff_viewer import DirectoryDiffView
from xefm.filter_list_dialog import FilterListDialog
from xefm.history_input_dialog import HistoryInputDialog
from xefm.image_viewer import ImageViewer
from xefm.options import OptionSet
from xefm.path import Path
from xefm.progressive_search_dialog import ProgressiveSearchDialog
from xefm.search_options import SEARCH_OPTIONS
from xefm.text_viewer import TextViewer
from xefm.touch_icons import _ICON_DIR


class _Ctx:
    images = True

    def measure_text(self, text, style=None):
        return len(text)


def _buttons(hints) -> list[tuple[str, str, object]]:
    """``(label, icon, target)`` per button the touch strip would draw."""
    items = hint_bar.HintStrip()._items(_Ctx(), hints, False, None)
    return [(text, icon, target) for kind, text, icon, target, _w in items if kind == "button"]


def _check(hints) -> list[str]:
    """The buttons' icons, each one there and drawn from a committed PNG."""
    buttons = _buttons(hints)
    assert buttons
    for text, icon, target in buttons:
        assert icon, f"no icon on {text!r}"
        assert target is not None, text
        assert os.path.exists(os.path.join(_ICON_DIR, f"{icon}.png")), icon
    return [icon for _text, icon, _target in buttons]


@pytest.fixture(params=[keymap_presets.AFX, keymap_presets.ORTHODOX,
                        keymap_presets.NATIVE, keymap_presets.VIM])
def preset(request, monkeypatch):
    config = _config.Config()
    keymap_presets.apply(config, request.param)
    monkeypatch.setattr(config_manager, "config", config)
    monkeypatch.setattr(config_manager, "_key_bindings", None)
    return request.param


# --- the dialogs ----------------------------------------------------------------


def test_a_pickers_remove_help_and_rename_keys_have_icons():
    d = FilterListDialog(["a", "b"], on_remove=lambda v: True, to_help=str,
                         on_rename=lambda v: True)
    icons = _check(d.hint())
    assert {"delete", "help_outline", "edit"} <= set(icons)


@pytest.mark.parametrize("icon", ["eject", "close"])
def test_a_remove_key_that_does_something_else_says_so(icon):
    d = FilterListDialog(["a"], on_remove=lambda v: True, remove_icon=icon)
    assert icon in _check(d.hint())


def test_a_choice_dialogs_remove_key_has_an_icon():
    d = ChoiceDialog("t", [(1, "one")], on_remove=lambda v: True)
    assert "delete" in _check(d._hint())


def test_the_history_prompts_remove_key_has_an_icon():
    d = HistoryInputDialog(["x", "y"], on_remove=lambda v: True)
    d.handle_event(Event(type=EventType.KEY, key="down", modifiers=frozenset()))
    assert d.browsing
    assert "delete" in _check(d.hint())


def test_the_search_dialogs_recent_and_options_keys_have_icons():
    d = ProgressiveSearchDialog(
        search_iter=lambda mode, q, cancel: iter([]), to_label=lambda mode, v: v,
        options=OptionSet(SEARCH_OPTIONS), history=lambda mode: [])
    assert {"history", "tune"} <= set(_check(d.hint()))


# --- the viewers ----------------------------------------------------------------


def _text_file(tmp_path, name="a.txt"):
    p = Path(str(tmp_path)) / name
    p.write_text("one\ntwo\n")
    return p


def test_the_text_viewers_scroll_and_pan_are_a_button_per_key(tmp_path, preset):
    viewer = TextViewer(_text_file(tmp_path))
    hints = viewer._scroll_hint_segment() + viewer._pan_hint_segment()
    assert _check(hints) == ["arrow_upward", "arrow_downward", "arrow_back", "arrow_forward"]
    assert _check([viewer._close_hint()]) == ["close"]


def test_the_image_viewers_buttons_have_icons(tmp_path, preset):
    fake = SimpleNamespace(zoom=2.0, paths=["a", "b"], _can_render=lambda ctx: True)
    icons = _check(ImageViewer._hint(fake, _Ctx()))
    assert icons[:2] == ["zoom_in", "zoom_out"]
    assert {"fit_screen", "skip_previous", "skip_next", "help_outline", "close",
            "arrow_upward"} <= set(icons)


def test_the_diff_viewers_buttons_have_icons(tmp_path, preset):
    viewer = DiffViewer(_text_file(tmp_path, "a.txt"), _text_file(tmp_path, "b.txt"))
    icons = _check(viewer._footer())
    assert icons[:2] == ["expand_more", "expand_less"]
    assert {"search", "edit", "arrow_back", "arrow_forward", "close"} <= set(icons)


def test_the_directory_diffs_buttons_have_icons(tmp_path, preset):
    left = Path(str(tmp_path)) / "L"
    left.mkdir()
    right = Path(str(tmp_path)) / "R"
    right.mkdir()
    icons = _check(DirectoryDiffView(left, right, background=False)._footer())
    assert {"expand_more", "expand_less", "unfold_less", "unfold_more", "west", "east",
            "merge_type", "sync"} <= set(icons)


# --- the parts ------------------------------------------------------------------


def test_a_pair_of_two_actions_is_a_button_each_but_shown_as_a_pair():
    part = hint_bar.pair("n", "Shift-N", "jump", ("expand_more", "expand_less"))
    assert hint_bar.hints_text([part]) == "n/Shift-N jump"
    assert [icon for _t, icon, _x in _buttons([part])] == ["expand_more", "expand_less"]
    assert hint_bar.hints_text([hint_bar.pair("↑", "↓", "scroll")]) == "↑↓ scroll"
    assert hint_bar.hints_text([hint_bar.pair("", "↓", "scroll")]) == "↓ scroll"


def test_a_pair_of_one_keys_names_presses_one_it_can():
    # Vim's quit is a sequence this module cannot press: Esc closes instead.
    part = hint_bar.key("Shift-Z Shift-Z/Esc", "close", icon="close")
    assert hint_bar.hints_text([part]) == "Shift-Z Shift-Z/Esc close"
    [(_text, icon, target)] = _buttons([part])
    assert icon == "close" and target.key == "escape"


def test_a_modified_arrow_clusters_buttons_show_their_arrows():
    part = hint_bar.key("Shift-↑↓←→", "pan")
    assert [icon for _t, icon, _x in _buttons([part])] == [
        "arrow_upward", "arrow_downward", "arrow_back", "arrow_forward"]


# --- the agent chat -------------------------------------------------------------


@pytest.mark.parametrize("state", ["starting", "waiting for you", "working",
                                   "asking you", "exited"])
@pytest.mark.parametrize("pixel_layout", [True, False])
def test_the_agent_chats_buttons_have_icons(state, pixel_layout):
    from xefm.agent_chat_view import ChatView
    fake = SimpleNamespace(conversation=SimpleNamespace(state=state), _pixel_layout=pixel_layout,
                           interrupt=lambda: None, cycle_mode=lambda: None,
                           _recall=lambda step: None, on_close_request=lambda view: None)
    _check(ChatView.status_parts.fget(fake))


def test_the_agent_chats_page_keys_are_a_button_each():
    from xefm.agent_chat_view import ChatView
    fake = SimpleNamespace(conversation=SimpleNamespace(state="working"), _pixel_layout=True,
                           interrupt=lambda: None)
    parts = ChatView.status_parts.fget(fake)
    assert hint_bar.hints_text(parts).endswith("PgUp/PgDn scroll")
    assert _check(parts)[-2:] == ["expand_less", "expand_more"]
