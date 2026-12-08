"""The keys a gamepad adds to every keymap preset (XeFM Pocket, #1059).

A gamepad's plain D-pad arrives as the arrows (PuiKit ``puikit.gamepad``).
Its confirm button (SOUTH) and cancel button (EAST) arrive as CONFIRM and
CANCEL, which stand for ENTER and ESCAPE: where nothing binds them, the ENTER
or ESCAPE binding answers them (``config._KEY_EQUIVALENTS``), so every preset
and dialog answers them, and this table can still give them a meaning of
their own. What is left arrives under the button's own name - the face buttons
by compass point, the rest by name, with L1 / R1 held as modifiers
(``L1-DPAD_LEFT``) - and is bound here.

These are *added* to whatever the preset binds (``keymap_presets.apply``), not
laid over it: a preset never names a gamepad key, and a pad should work the
same whichever preset the keyboard uses. ``config.py``'s ``KEY_BINDINGS``
still has the last word. Tentative: the mapping is to be settled on a real
device.

Which buttons are the modifiers is ``GAMEPAD_MODIFIERS`` (L1 and R1 unless it
says otherwise). The table below is written for L1 and R1; with others the
buttons trade roles (:func:`bindings`), so ``['L2', 'R2']`` makes L2 the
modifier ``go_back`` is held with and the tap for ``prev_screen``, and L1 a
button with no part of its own, as L2 was.
"""

from puikit import gamepad as _gamepad

from xefm.log_manager import getLogger

logger = getLogger("Keymap")

#: The names a gamepad's buttons are bound under, lower-cased: PuiKit's
#: positions, and the confirm and cancel buttons as they arrive.
_BUTTONS = frozenset(_gamepad.POSITIONS) | {"confirm", "cancel"}


def is_button(key_expr: str) -> bool:
    """Whether a binding's key is a gamepad's (``WEST``, ``L1-NORTH``,
    ``CANCEL``) rather than a keyboard's: its last key's own name is a
    button's."""
    last = key_expr.split()[-1] if key_expr.split() else key_expr
    return last.split("-")[-1].lower() in _BUTTONS


#: How a face button shows on screen: its letter, as the pad reports it
#: (:func:`set_letters`). Empty - the position names - until the app says
#: where the letters sit.
_LETTERS: dict = {}


def set_letters(layout_name: str, confirm: str) -> None:
    """Show the face buttons by letter (``WEST`` -> ``X``) for the layout in
    force (a :data:`LAYOUTS` name) and the confirming letter (``'a'`` or
    ``'b'``): CONFIRM shows as that letter and CANCEL as the other one. A
    binding is still written by position; only what the help, the tips and the
    hints say changes. The letter is the one the pad reports, which matches
    what is printed on it while the device's own setting does."""
    letters = {where: letter.upper() for letter, where in LAYOUTS[layout_name].items()}
    letters["confirm"] = confirm.upper()
    letters["cancel"] = ("b" if confirm == "a" else "a").upper()
    _LETTERS.clear()
    _LETTERS.update(letters)


def letter(name: str) -> str | None:
    """The letter a button ``name`` (``WEST``, ``cancel``) shows as, or None
    for one that is not a face button or before :func:`set_letters`."""
    return _LETTERS.get(name.lower())


#: The modifiers the table below is written for, in role order.
DEFAULT_MODIFIERS = ("L1", "R1")

#: What GAMEPAD_MODIFIERS may name (PuiKit's ``gamepad.MODIFIER_CHOICES``):
#: never a face button, the D-pad, START or SELECT.
CHOICES = ("L1", "R1", "L2", "R2", "THUMB_L", "THUMB_R")


def modifiers(config, warn: bool = True) -> tuple:
    """``GAMEPAD_MODIFIERS``, as upper-case button names; L1 and R1 when it is
    missing or wrong (with a warning, unless ``warn`` is False)."""
    raw = getattr(config, "GAMEPAD_MODIFIERS", None)
    if raw is None:
        return DEFAULT_MODIFIERS
    names = (raw,) if isinstance(raw, str) else raw
    try:
        names = tuple(str(name).upper() for name in names)
    except TypeError:
        names = None
    if names is None or any(n not in CHOICES for n in names) or len(set(names)) != len(names):
        if warn:
            logger.warning(f"GAMEPAD_MODIFIERS: {raw!r} - each must be one of "
                           f"{', '.join(CHOICES)}, none twice; L1 and R1 are used")
        return DEFAULT_MODIFIERS
    return names


#: GAMEPAD_LAYOUT: where the pad's lettered face buttons sit, as PuiKit's
#: layout table (letter -> position). The bindings name positions, so the
#: bottom button confirms and the right one cancels whatever letters they
#: carry; this tells XeFM which letter that is when the pad reports letters.
LAYOUTS = {
    "a-bottom": {"a": "south", "b": "east", "x": "west", "y": "north"},
    "a-right": {"a": "east", "b": "south", "x": "north", "y": "west"},
}
DEFAULT_LAYOUT = "a-bottom"


def layout(config, warn: bool = True) -> str:
    """``GAMEPAD_LAYOUT``, one of :data:`LAYOUTS`' names; ``'a-bottom'`` when
    it is missing or wrong (with a warning, unless ``warn`` is False)."""
    raw = getattr(config, "GAMEPAD_LAYOUT", None)
    if raw is None:
        return DEFAULT_LAYOUT
    name = str(raw).lower()
    if name not in LAYOUTS:
        if warn:
            logger.warning(f"GAMEPAD_LAYOUT: {raw!r} - must be one of "
                           f"{', '.join(repr(n) for n in LAYOUTS)}; 'a-bottom' is used")
        return DEFAULT_LAYOUT
    return name


def _roles(chosen: tuple) -> dict:
    """Button -> the button it stands in for: each chosen modifier takes the
    role of the default one in its place (the first L1's, the second R1's),
    and a button it displaced takes the role it left free."""
    roles = dict(zip(DEFAULT_MODIFIERS, chosen))
    displaced = [b for b in chosen[:len(DEFAULT_MODIFIERS)] if b not in DEFAULT_MODIFIERS]
    free = [r for r in DEFAULT_MODIFIERS if r not in chosen[:len(DEFAULT_MODIFIERS)]]
    roles.update(zip(displaced, free))
    return roles


def bindings(chosen: tuple = DEFAULT_MODIFIERS) -> dict:
    """Action name -> gamepad keys to add, with ``chosen`` as the modifiers
    (``GAMEPAD_MODIFIERS``). A combination held with a role that has no
    modifier any more (fewer than two chosen) is left out."""
    roles = _roles(tuple(chosen))
    result = {}
    for action, keys in _table().items():
        renamed = []
        for key in keys:
            parts = [roles.get(part, part) for part in key.split("-")]
            if all(part in chosen for part in parts[:-1]):
                renamed.append("-".join(parts))
        if renamed:
            result[action] = renamed
    return result


def _table() -> dict:
    """The gamepad's keys with L1 and R1 as the modifiers."""
    return {
        # The face buttons by position, not letter (GAMEPAD_LAYOUT places
        # the letters): the top one opens the menu, the left one marks.
        'context_menu': ['NORTH'],
        'context_menu_dir': ['L1-NORTH'],          # the same for the folder itself
        'toggle_select_down': ['WEST'],            # mark and move on
        'select_by_pattern': ['L1-WEST'],          # the same for every match
        # Confirm opens; with L1 it opens with the OS's own app, as
        # Ctrl-Enter does.
        'open_with_os': ['L1-CONFIRM'],
        'command_palette': ['START'],
        # SELECT opens the menu bar - on two screens the control panel's,
        # under the thumbs - from a terminal too: no program receives a
        # gamepad's own buttons. The way back from a terminal is L1 / R1.
        'menu': ['SELECT'],
        # Cancel in the file list goes up a level; a dialog still closes on
        # it, being Escape there. An open quick view closes first (app.py).
        'go_parent': ['CANCEL'],
        'go_back': ['L1-DPAD_LEFT'],
        'go_forward': ['L1-DPAD_RIGHT'],
        # L1 / R1 tapped alone step through the window's tabs (the file
        # manager and each session); held, they are modifiers.
        'prev_screen': ['L1'],
        'next_screen': ['R1'],
    }
