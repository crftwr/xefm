"""The generic pick-one list dialog (xefm.choice_dialog): row seeding, result
reporting, and the type-ahead jump — prefix beats substring, the buffer
accumulates, times out after a second of quiet, and Backspace trims it.
Headless: the dialog is constructed directly and driven with plain key events.

Run with: python -m pytest test/test_choice_dialog.py -v
"""

import pytest

from puikit.event import Event, EventType

from xefm.choice_dialog import ChoiceDialog
from xefm.hint_bar import hints_text

ROWS = [
    ("auto", "Auto  (Shift-JIS)"),
    ("utf-8", "UTF-8"),
    ("cp932", "Shift-JIS"),
    ("euc-jp", "EUC-JP"),
    ("iso-2022-jp", "ISO-2022-JP"),
    ("latin-1", "Latin-1"),
]


def _key(key, char=None, mods=frozenset()):
    return Event(EventType.KEY, key=key, char=char, modifiers=frozenset(mods))


def _type(dialog, text):
    for ch in text:
        dialog.handle_event(_key(ch.lower(), char=ch))


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def dialog():
    d = ChoiceDialog("Encoding", ROWS)
    d._clock = FakeClock()
    return d


class TestSelection:
    def test_seeds_on_current_value(self):
        d = ChoiceDialog("Encoding", ROWS, current="cp932")
        assert d._rows[d._index][0] == "cp932"

    def test_seeds_on_first_row_without_current(self):
        assert ChoiceDialog("Encoding", ROWS)._index == 0

    def test_unknown_current_falls_back_to_first_row(self):
        assert ChoiceDialog("Encoding", ROWS, current="nope")._index == 0

    def test_up_down_wrap(self, dialog):
        dialog.handle_event(_key("up"))
        assert dialog._index == len(ROWS) - 1
        dialog.handle_event(_key("down"))
        assert dialog._index == 0

    def test_enter_reports_the_selected_value(self):
        results = []
        d = ChoiceDialog("Encoding", ROWS, current="euc-jp",
                         on_result=results.append)
        d.handle_event(_key("enter"))
        assert results == ["euc-jp"]

    def test_escape_reports_none(self):
        results = []
        d = ChoiceDialog("Encoding", ROWS, on_result=results.append)
        d.handle_event(_key("escape"))
        assert results == [None]


class TestTypeAhead:
    def test_single_letter_jumps_by_prefix(self, dialog):
        _type(dialog, "e")
        assert dialog._rows[dialog._index][0] == "euc-jp"

    def test_buffer_accumulates(self, dialog):
        """"u" alone hits UTF-8; "ut" must stay there, not restart matching."""
        _type(dialog, "ut")
        assert dialog._rows[dialog._index][0] == "utf-8"
        assert dialog._typeahead_buffer() == "ut"

    def test_prefix_beats_substring(self, dialog):
        # "S" is a substring of "ISO-2022-JP" (earlier row) but the prefix of
        # "Shift-JIS" — the prefix match must win.
        _type(dialog, "s")
        assert dialog._rows[dialog._index][0] == "cp932"

    def test_substring_matches_as_a_fallback(self, dialog):
        _type(dialog, "tin")  # no label starts with it; "Latin-1" contains it
        assert dialog._rows[dialog._index][0] == "latin-1"

    def test_case_insensitive(self, dialog):
        _type(dialog, "LAT")
        assert dialog._rows[dialog._index][0] == "latin-1"

    def test_no_match_keeps_selection_and_shows_the_miss(self, dialog):
        _type(dialog, "e")
        before = dialog._index
        _type(dialog, "zz")
        assert dialog._index == before
        assert dialog._typeahead_buffer() == "ezz"

    def test_quiet_timeout_resets_the_buffer(self, dialog):
        _type(dialog, "e")
        dialog._clock.now += 1.5
        assert dialog._typeahead_buffer() == ""
        _type(dialog, "u")  # a fresh jump, not "eu"
        assert dialog._rows[dialog._index][0] == "utf-8"

    def test_quick_keystrokes_keep_the_buffer(self, dialog):
        _type(dialog, "e")
        dialog._clock.now += 0.5
        _type(dialog, "u")
        assert dialog._typeahead_buffer() == "eu"
        assert dialog._rows[dialog._index][0] == "euc-jp"

    def test_backspace_trims_and_rejumps(self, dialog):
        _type(dialog, "eu")
        dialog.handle_event(_key("backspace"))
        assert dialog._typeahead_buffer() == "e"
        assert dialog._rows[dialog._index][0] == "euc-jp"

    def test_backspace_on_an_empty_buffer_is_inert(self, dialog):
        dialog.handle_event(_key("backspace"))
        assert dialog._typeahead_buffer() == ""

    def test_modified_keys_do_not_type(self, dialog):
        dialog.handle_event(_key("e", char="e", mods={"ctrl"}))
        assert dialog._typeahead_buffer() == ""
        assert dialog._index == 0

    def test_shifted_letters_do_type(self, dialog):
        dialog.handle_event(_key("e", char="E", mods={"shift"}))
        assert dialog._rows[dialog._index][0] == "euc-jp"

    def test_arrow_keys_do_not_feed_the_buffer(self, dialog):
        dialog.handle_event(_key("down"))
        assert dialog._typeahead_buffer() == ""


# --- a list taller than the box (#792) -------------------------------------------


def _drawn(width=40, height=14, rows=30, index=0):
    from puikit import Panel
    from puikit.backends.memory_backend import MemoryBackend
    from xefm.choice_dialog import show_choice_dialog
    backend = MemoryBackend(width=width, height=height)
    backend.open()
    panel = Panel(backend)
    dialog = show_choice_dialog(panel, "Many", [(i, f"Row {i:02d}") for i in range(rows)],
                                current=index)
    panel.render()
    return panel, dialog


def _shown(dialog):
    return [i for i, _y0, _y1 in dialog._row_hits]


def test_a_tall_list_scrolls_with_the_selection():
    panel, dialog = _drawn()
    first = _shown(dialog)
    assert first[0] == 0 and len(first) < 30, "only what fits is drawn"
    for _ in range(len(first) + 2):
        dialog.handle_event(_key("down"))
    shown = _shown(dialog)
    assert dialog._index in shown and shown[0] > 0
    dialog.handle_event(_key("up"))   # moving back inside the window keeps it
    assert _shown(dialog) == shown
    dialog.handle_event(_key("up"))
    dialog._index = 0
    panel.render()
    assert _shown(dialog)[0] == 0


def test_wrapping_to_the_last_row_shows_it():
    panel, dialog = _drawn()
    dialog.handle_event(_key("up"))   # wraps to the end
    assert _shown(dialog)[-1] == 29


def test_a_short_list_shows_every_row():
    panel, dialog = _drawn(rows=3)
    assert _shown(dialog) == [0, 1, 2]


def test_runs_in_a_label_draw_and_jump():
    from puikit import Panel
    from puikit.backends.memory_backend import MemoryBackend
    from xefm.choice_dialog import label_text, show_choice_dialog
    backend = MemoryBackend(width=40, height=14)
    backend.open()
    panel = Panel(backend)
    rows = [("a", [("●", (255, 0, 0)), " Alpha"]), ("b", [("●", None), " Beta"])]
    dialog = show_choice_dialog(panel, "Runs", rows)
    panel.render()
    assert label_text(rows[0][1]) == "● Alpha"
    _type(dialog, "be")
    assert dialog._index == 1


class TestRemove:
    """``on_remove`` binds the remove key (#822): the row goes only when the
    owner says it removed the thing, and the last one closes the dialog."""

    def _remove_key(self):
        return _key("delete", mods={"shift"})

    def test_an_accepted_row_leaves_and_the_selection_stays_in_place(self):
        removed = []
        d = ChoiceDialog("Encoding", ROWS, current="cp932",
                         on_remove=lambda v: removed.append(v) or True)
        d.handle_event(self._remove_key())
        assert removed == ["cp932"]
        assert [v for v, _l in d._rows] == ["auto", "utf-8", "euc-jp",
                                             "iso-2022-jp", "latin-1"]
        assert d._rows[d._index][0] == "euc-jp"

    def test_a_declined_row_stays(self):
        d = ChoiceDialog("Encoding", ROWS, on_remove=lambda v: False)
        d.handle_event(self._remove_key())
        assert len(d._rows) == len(ROWS)

    def test_removing_the_last_row_closes_with_no_result(self):
        results = []
        d = ChoiceDialog("One", [("a", "A")], on_result=results.append,
                         on_remove=lambda v: True)
        d.handle_event(self._remove_key())
        assert d._closed and results == [None]

    def test_live_rows_are_read_again_after_a_removal(self):
        rows = list(ROWS[:3])

        def remove(value):
            rows[:] = [r for r in rows if r[0] != value]
            return True

        d = ChoiceDialog("Encoding", list(rows), refresh=lambda: list(rows),
                         on_remove=remove)
        d.handle_event(self._remove_key())
        assert [v for v, _l in d._rows] == ["utf-8", "cp932"]

    def test_the_hint_names_the_key_only_when_rows_can_go(self):
        assert "remove" not in hints_text(ChoiceDialog("Encoding", ROWS)._hint())
        hint = hints_text(ChoiceDialog("Encoding", ROWS, on_remove=lambda v: True,
                            remove_label="delete scan")._hint())
        assert "delete scan" in hint and hint.endswith("Esc cancel")

    def test_a_list_that_only_shows_says_close_not_cancel(self):
        # The tasks list: "Esc cancel" read as cancelling the task (#1155).
        assert hints_text(ChoiceDialog("Tasks", ROWS, close_only=True)._hint()).endswith("Esc close")
        hint = hints_text(ChoiceDialog("Scans", ROWS, on_remove=lambda v: True,
                                       remove_label="delete scan", close_only=True)._hint())
        assert "delete scan" in hint and hint.endswith("Esc close")

    def test_without_on_remove_the_key_does_nothing(self, dialog):
        dialog.handle_event(self._remove_key())
        assert len(dialog._rows) == len(ROWS) and not dialog._closed
