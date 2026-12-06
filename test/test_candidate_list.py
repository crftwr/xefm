"""The completion candidate list scrolls by the wheel or a finger."""

from puikit.event import Event, EventType

from xefm.candidate_list import MAX_ROWS, CandidateListOverlay


def _scroll(units: float) -> Event:
    return Event(EventType.MOUSE_SCROLL, x=1.0, y=1.0, scroll=0,
                 hints={"scroll_units": units})


def test_a_swipe_slides_the_rows_and_keeps_the_highlight():
    overlay = CandidateListOverlay()
    names = [f"name{i}" for i in range(20)]
    overlay.set_state(names, 0)
    assert overlay.handle_event(_scroll(-3.4)) is True   # finger up: later rows
    assert overlay.offset == 3
    assert overlay.focused_index == 0
    overlay.handle_event(_scroll(-0.7))                  # the rest adds up
    assert overlay.offset == 4
    overlay.handle_event(_scroll(-100.0))
    assert overlay.offset == len(names) - MAX_ROWS
    overlay.handle_event(Event(EventType.MOUSE_SCROLL, x=1.0, y=1.0, scroll=2))
    assert overlay.offset == len(names) - MAX_ROWS - 2


def test_the_same_state_again_keeps_the_scroll():
    overlay = CandidateListOverlay()
    names = [f"name{i}" for i in range(20)]
    overlay.set_state(names, 0)
    overlay.handle_event(_scroll(-5.0))
    overlay.set_state(names, 0)        # the host syncs every draw
    assert overlay.offset == 5
    overlay.set_state(names, 1)        # a new highlight is brought into view
    assert overlay.offset == 1
