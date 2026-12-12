"""The touch bar's recent slots: what a finger went looking for elsewhere.

A touch bar (:mod:`xefm.hint_bar`) holds a fixed set of buttons, chosen by
XeFM. Behind them, each bar keeps a few slots of its own for the actions the
user reached through the menus or the command palette although the bar did
not hold them - the ones a finger went looking for - so the next time they are
one tap away (#1155, "Customizable touch bar").

What a finger needs from a bar is that a button stays where it was, so the
slots never reorder: an action that comes in takes a free slot, or the slot of
the one used longest ago, and every other slot keeps its place. Using an
action again - from the bar, a menu or the palette - only makes it the most
recently used, which is what decides who goes next.

The slots are app state, not configuration: they are kept between runs in
the state database (:mod:`xefm.state_manager`) and nothing in ``config.py``
describes them, so the bar's design stays free to change.
"""

from __future__ import annotations

from typing import Any, Iterable

from xefm.log_manager import getLogger

logger = getLogger("TouchBar")

#: How many recent slots a bar has.
SLOTS = 4

#: The state database key the slots are kept under.
STATE_KEY = "touch_bar_recent"

#: Actions that are never put in a slot: the ways of reaching an action
#: themselves.
NEVER = frozenset({"command_palette", "menu"})


class RecentSlots:
    """The recent slots of every touch bar, by bar name (``filer``,
    ``activity``, ``terminal``).

    ``store`` is what keeps them between runs: anything with the state
    manager's ``get_state`` / ``set_state``, or None to keep them in memory
    only."""

    def __init__(self, store: Any = None, size: int = SLOTS) -> None:
        self._store = store
        self._size = size
        #: bar -> its slots, in the order they are shown.
        self._slots: dict[str, list[str]] = {}
        #: bar -> its slots' actions, least recently used first.
        self._lru: dict[str, list[str]] = {}
        self._load()

    def slots(self, bar: str) -> list[str]:
        """The actions in ``bar``'s slots, in the order they are shown."""
        return list(self._slots.get(bar, ()))

    def reached(self, bar: str, action: str, fixed: Iterable[str] = ()) -> bool:
        """``action`` was reached through a menu or the palette while ``bar``
        was the bar on screen. Returns whether the slots changed (a new
        action came in), so the bar needs building anew.

        An action the bar already holds as a fixed button (``fixed``) stays
        out. One already in a slot keeps its slot and only becomes the most
        recently used."""
        if not action or action in NEVER or action in set(fixed):
            return False
        slots = self._slots.setdefault(bar, [])
        lru = self._lru.setdefault(bar, [])
        if action in slots:
            self._touch(lru, action)
            self._save()
            return False
        if len(slots) < self._size:
            slots.append(action)
        else:
            # The slot of the one used longest ago, in its place: the other
            # buttons do not move.
            oldest = lru.pop(0)
            slots[slots.index(oldest)] = action
        lru.append(action)
        self._save()
        return True

    def used(self, bar: str, action: str) -> None:
        """``action``'s slot on ``bar`` was tapped: it becomes the most
        recently used, which keeps it from being the next to go."""
        lru = self._lru.get(bar)
        if lru and action in lru:
            self._touch(lru, action)
            self._save()

    def forget(self, bar: str, action: str) -> None:
        """Take ``action`` out of ``bar``'s slots - one that can no longer
        run there (an extension removed, a skill deleted). The others keep
        their places."""
        slots = self._slots.get(bar)
        if not slots or action not in slots:
            return
        slots.remove(action)
        self._lru[bar] = [a for a in self._lru.get(bar, ()) if a != action]
        self._save()

    @staticmethod
    def _touch(lru: list[str], action: str) -> None:
        lru.remove(action)
        lru.append(action)

    # --- between runs ---------------------------------------------------------

    def _load(self) -> None:
        if self._store is None:
            return
        try:
            saved = self._store.get_state(STATE_KEY, {})
        except Exception as e:
            logger.warning(f"Could not read the touch bar's recent slots: {e}")
            return
        if not isinstance(saved, dict):
            return
        for bar, entry in saved.items():
            if not isinstance(bar, str) or not isinstance(entry, dict):
                continue
            slots = [a for a in entry.get("slots", ()) if isinstance(a, str) and a not in NEVER]
            slots = list(dict.fromkeys(slots))[:self._size]
            # The order of use, for the slots there are; one missing from it
            # (an older state) counts as the least recently used.
            order = [a for a in entry.get("lru", ()) if a in slots]
            order = list(dict.fromkeys(order))
            self._slots[bar] = slots
            self._lru[bar] = [a for a in slots if a not in order] + order

    def _save(self) -> None:
        if self._store is None:
            return
        state = {bar: {"slots": slots, "lru": self._lru.get(bar, [])}
                 for bar, slots in self._slots.items()}
        try:
            self._store.set_state(STATE_KEY, state)
        except Exception as e:
            logger.warning(f"Could not keep the touch bar's recent slots: {e}")


def fallback_label(action: str) -> str:
    """A button's name for ``action`` when neither a touch bar label nor a
    menu item names it: the action's own name, read as words."""
    name = action.split(":", 1)[-1].rsplit(".", 1)[-1]
    return name.replace("_", " ").replace("-", " ").strip() or action


def menu_label(label: str) -> str:
    """A menu item's label as a button's name: without the trailing ellipsis
    that says a dialog follows."""
    text = label.strip()
    for tail in ("…", "..."):
        if text.endswith(tail):
            text = text[:-len(tail)].rstrip()
    return text
