"""The gamepad setup (xefm.gamepad_setup): asked by pressing - the bottom
button's letter places the four, then A or B confirms."""

from types import SimpleNamespace

from puikit.event import Event, EventType

from xefm import gamepad_setup


class _State:
    def __init__(self, **values):
        self.values = dict(values)

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value):
        self.values[key] = value


def _press(button, position=None):
    hints = {"gamepad": position or "south"}
    if button is not None:
        hints["gamepad_button"] = button
    return Event(EventType.KEY, key="confirm", hints=hints)


def _run(*buttons):
    asked, answers = [], []
    setup = gamepad_setup.Setup("a-bottom", lambda step, note: asked.append((step, note)),
                                lambda layout, confirm: answers.append((layout, confirm)))
    setup.start()
    for b in buttons:
        setup.press(_press(b))
    return asked, answers


def test_a_at_the_bottom_confirming():
    asked, answers = _run("a", "a")
    assert [s for s, _ in asked] == ["bottom", "confirm"]
    assert answers == [("a-bottom", "a")]


def test_b_at_the_bottom_means_a_on_the_right():
    _asked, answers = _run("b", "a")
    assert answers == [("a-right", "a")]
    assert gamepad_setup.confirm_position("a-right", "a") == "east"
    assert gamepad_setup.confirm_position("a-right", "b") == "south"


def test_a_wrong_button_asks_again_and_the_dpad_is_ignored():
    asked, answers = _run("y", "dpad_up", "a", "x", "b")
    assert asked == [("bottom", None), ("bottom", ("not_bottom", "Y")),
                     ("confirm", None), ("confirm", ("not_a_or_b", "X"))]
    assert answers == [("a-bottom", "b")]


def test_without_the_hint_the_position_is_read_back():
    event = Event(EventType.KEY, key="cancel", hints={"gamepad": "east"})
    assert gamepad_setup.letter_of(event, "a-bottom") == "b"
    assert gamepad_setup.letter_of(event, "a-right") == "a"


def test_config_wins_over_the_saved_answers():
    state = _State(**{gamepad_setup.LAYOUT_STATE: "a-right", gamepad_setup.CONFIRM_STATE: "a"})
    assert gamepad_setup.resolve(SimpleNamespace(), state) == ("a-right", "a")
    config = SimpleNamespace(GAMEPAD_LAYOUT="a-bottom", GAMEPAD_CONFIRM="B")
    assert gamepad_setup.resolve(config, state) == ("a-bottom", "b")


def test_settled_only_with_both_answers():
    assert not gamepad_setup.settled(SimpleNamespace(), _State())
    assert not gamepad_setup.settled(SimpleNamespace(), _State(**{gamepad_setup.LAYOUT_STATE: "a-right"}))
    assert gamepad_setup.settled(SimpleNamespace(GAMEPAD_LAYOUT="a-right", GAMEPAD_CONFIRM="A"), _State())
    assert gamepad_setup.resolve(SimpleNamespace(), _State()) == ("a-bottom", "a")


def test_only_a_gamepad_press_counts():
    assert gamepad_setup.is_gamepad_press(_press("a"))
    assert not gamepad_setup.is_gamepad_press(Event(EventType.KEY, key="enter"))
