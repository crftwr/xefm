"""Gamepad setup: where the pad's A sits, and whether A or B confirms.

A platform names a pad's face buttons by letter, but which button carries
which letter is not fixed: an Xbox-style pad has A at the bottom, a
Nintendo-style one on the right, and a handheld can swap them in its own
settings (the Retroid's Controller Style). What is printed on a button says
nothing reliable about the letter it reports, so XeFM asks by pressing: the
first time a gamepad button arrives with nothing settled, it asks for the
bottom button - the letter it reports places the four - and then for the
button the user confirms with, A or B.

The answers are kept in the state database; ``GAMEPAD_LAYOUT`` and
``GAMEPAD_CONFIRM`` in config.py, where set, decide instead and the question
is never asked. **Tools > Advanced > Gamepad...** asks again.
"""

from __future__ import annotations

from typing import Any, Callable

from xefm.keymaps import gamepad as _keys
from xefm.log_manager import getLogger

logger = getLogger("Gamepad")

LAYOUT_STATE = "gamepad.layout"
CONFIRM_STATE = "gamepad.confirm"

#: What GAMEPAD_CONFIRM may name.
CONFIRM_CHOICES = ("a", "b")
DEFAULT_CONFIRM = "a"

#: The four face buttons' letters, as a platform reports them.
_FACE_LETTERS = ("a", "b", "x", "y")


def confirm_letter(config, warn: bool = True) -> str | None:
    """``GAMEPAD_CONFIRM`` as ``'a'`` or ``'b'``; None when it is unset (or
    wrong, with a warning unless ``warn`` is False)."""
    raw = getattr(config, "GAMEPAD_CONFIRM", None)
    if raw is None:
        return None
    letter = str(raw).lower()
    if letter not in CONFIRM_CHOICES:
        if warn:
            logger.warning(f"GAMEPAD_CONFIRM: {raw!r} - must be 'A' or 'B'; "
                           "the saved choice is used")
        return None
    return letter


def configured_layout(config, warn: bool = True) -> str | None:
    """``GAMEPAD_LAYOUT`` when config.py sets it to a known layout, else None."""
    if getattr(config, "GAMEPAD_LAYOUT", None) is None:
        return None
    name = _keys.layout(config, warn=warn)
    return name if str(config.GAMEPAD_LAYOUT).lower() == name else None


def resolve(config, state, warn: bool = False) -> tuple[str, str]:
    """The layout name and the confirming letter in force: config.py's where
    it says, else the saved answers, else A at the bottom confirming."""
    layout = configured_layout(config, warn) or state.get_state(LAYOUT_STATE, None)
    if layout not in _keys.LAYOUTS:
        layout = _keys.DEFAULT_LAYOUT
    confirm = confirm_letter(config, warn) or state.get_state(CONFIRM_STATE, None)
    if confirm not in CONFIRM_CHOICES:
        confirm = DEFAULT_CONFIRM
    return layout, confirm


def confirm_position(layout: str, confirm: str) -> str:
    """Where the confirming button sits (``'south'`` or ``'east'``)."""
    return _keys.LAYOUTS[layout][confirm]


def settled(config, state) -> bool:
    """Whether both answers are known - from config.py or saved - so there is
    nothing to ask."""
    layout = configured_layout(config, warn=False) or state.get_state(LAYOUT_STATE, None)
    confirm = confirm_letter(config, warn=False) or state.get_state(CONFIRM_STATE, None)
    return layout in _keys.LAYOUTS and confirm in CONFIRM_CHOICES


def letter_of(event, layout: str) -> str | None:
    """The face-button letter a gamepad press reported, or None for any other
    button: PuiKit's ``gamepad_button`` hint, or - from an older PuiKit -
    the position read back through ``layout``, the one in force."""
    button = event.hints.get("gamepad_button")
    if button is not None:
        button = str(button).lower()
        return button if button in _FACE_LETTERS else None
    position = event.hints.get("gamepad")
    for letter, where in _keys.LAYOUTS[layout].items():
        if where == position:
            return letter
    return None


def is_gamepad_press(event) -> bool:
    """A key event that came from a gamepad button."""
    return bool(getattr(event, "hints", None)) and event.hints.get("gamepad") is not None


class Setup:
    """The two questions, asked by pressing. ``ask(step, note)`` shows a step
    (``'bottom'`` or ``'confirm'``, ``note`` a nudge after a wrong press or
    None); ``done(layout, confirm)`` takes the answers. ``layout`` is the one
    in force while asking, to read a press with."""

    def __init__(self, layout: str, ask: Callable[[str, Any], None],
                 done: Callable[[str, str], None]):
        self.layout = layout
        self._ask = ask
        self._done = done
        self.step = "bottom"
        self.answer_layout: str | None = None

    def start(self) -> None:
        self._ask(self.step, None)

    def press(self, event) -> None:
        """A gamepad button went down while asking."""
        letter = letter_of(event, self.layout)
        if letter is None:
            return  # the D-pad, a shoulder: not an answer, and not a mistake
        if self.step == "bottom":
            if letter in ("a", "b"):
                self.answer_layout = "a-bottom" if letter == "a" else "a-right"
                self.step = "confirm"
                self._ask(self.step, None)
            else:
                self._ask(self.step, ("not_bottom", letter.upper()))
            return
        if letter in CONFIRM_CHOICES:
            self._done(self.answer_layout, letter)
        else:
            self._ask(self.step, ("not_a_or_b", letter.upper()))
