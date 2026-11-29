#!/usr/bin/env python3
"""The sort keys a pane can order by — the four built in, and any a config adds.

XeFM sorts by codepoint, which is not how either shell orders a directory:
Explorer puts symbols before digits and orders kanji by the platform's collation,
Finder differs again (#380). Rather than build one of those in — the native
routes are comparators, `CompareStringW` and `localizedStandardCompare:`, and a
comparator costs O(N log N) calls where a key costs O(N) — this exposes the
choice, so a config can write the order it wants and pay for exactly what it asks
for.

A config supplies ``SORT_KEYS``:

```python
def explorer(entry):
    # digit runs numerically, text runs through the platform's collation
    parts = re.split(r'(\\d+)', entry.name)
    return [int(p) if i % 2 else locale.strxfrm(p) for i, p in enumerate(parts)]

SORT_KEYS = {
    "explorer": {"label": "Explorer order", "key": explorer},
    "filename": {"key": explorer, "override": True},   # replace the built-in
}
```

A bare callable is shorthand for ``{"key": ...}``. Naming a built-in mode
replaces it, which needs ``"override": True`` for the same reason ``ACTIONS``
does — otherwise a typo silently changes what Filename means.

**The contract.**

* The key takes one :class:`~xefm.user_api.EntryInfo`. Its ``name`` is the name
  the pane *shows* — composed, and on a search-results pane the whole path below
  the search root (:mod:`xefm.name_key`) — so a key sorts by the string the user
  is reading. ``entry.path`` is the verbatim one, for anything that has to reach
  the filesystem. It returns anything sortable. Tuples and lists are fine and are the usual answer — they compare
  element by element, which is how a "text, number, text" natural order is built.
  Every key in one sort must be mutually comparable: an ``int`` meeting a ``str``
  at the same position raises, which is why the built-in natural key splits on
  a capture group, keeping text at even positions.
* **Directories first and reverse are not the key's business.** The pane splits
  directories from files and sorts each group, then reverses if asked; a key only
  has to order entries within one group.
* ``entry.size`` and ``entry.mtime`` are free here — the listing's own attribute
  record is seeded into the entry, so reading them costs no ``stat`` even over a
  network mount (see :meth:`~xefm.user_api.EntryInfo._from_attrs`).
* **It may run on a worker thread**, and does for the first listing of a
  directory. It must not touch the UI or anything else the UI thread owns. This
  is the opposite of the promise ``ACTIONS`` and ``EVENT_HOOKS`` make, and
  deliberately: sorting is the slow, per-entry work, so it is the one thing that
  cannot be pinned to the UI thread.
* A key that raises, or returns values that will not compare, loses the whole
  sort — not one entry. The pane falls back to the built-in name order and says
  so once in the log, rather than emitting a traceback per file.
"""

from __future__ import annotations

from typing import Any, Callable
from xefm.i18n import core as _tr
from xefm.i18n import ids as _ids

#: The built-in keys in row order: (``sort_mode`` value, label, hotkey).
#:
#: The mode is the label in lower case, deliberately. It used to be XeFM's own
#: shorthand — ``name`` / ``ext`` / ``date`` — which cost nothing while it stayed
#: internal, and started costing something the moment a config had to write one:
#: a user reads "Timestamp" in the dialog and has no way to guess ``date``.
#: :data:`ALIASES` keeps the old spellings working.
BUILTIN: tuple[tuple[str, str, str], ...] = (
    ("filename", "Filename", "F"),
    ("extension", "Extension", "E"),
    ("size", "Size", "S"),
    ("timestamp", "Timestamp", "T"),
)

#: What a built-in key reads as on screen (#882); ``BUILTIN`` keeps the
#: English, which configs and the CLI see.
_BUILTIN_IDS = {"filename": _ids.label("sort_key.filename"), "extension": _ids.label("sort_key.extension"),
                "size": _ids.label("sort_key.size"), "timestamp": _ids.label("sort_key.timestamp")}

#: Old spellings of a built-in mode, accepted wherever one arrives from outside.
#: ``name`` / ``ext`` / ``date`` are what XeFM called these before the modes took
#: the dialog's own names; ``type`` is older still — the pre-dialog menu's suffix
#: sort. Saved pane state and configs on disk carry all four, so they resolve
#: rather than falling back.
ALIASES: dict[str, str] = {
    "name": "filename",
    "ext": "extension",
    "type": "extension",
    "date": "timestamp",
}

BUILTIN_NAMES = frozenset(m for m, _l, _h in BUILTIN) | set(ALIASES)

#: The explanation line per (mode, reverse) the sort dialog draws: three values
#: in the order the list would show them, plus the plain-words reading.
# non-ASCII: drawn in the sort dialog, never printed to a stream.
BUILTIN_EXPLANATIONS: dict[tuple[str, bool], str] = {
    ("filename", False): _ids.label("sort_key.explain.filename"),
    ("filename", True): _ids.label("sort_key.explain.filename.reversed"),
    ("extension", False): _ids.label("sort_key.explain.extension"),
    ("extension", True): _ids.label("sort_key.explain.extension.reversed"),
    ("size", False): _ids.label("sort_key.explain.size"),
    ("size", True): _ids.label("sort_key.explain.size.reversed"),
    ("timestamp", False): _ids.label("sort_key.explain.timestamp"),
    ("timestamp", True): _ids.label("sort_key.explain.timestamp.reversed"),
}

#: ``mode -> {"label", "key", "explain", "hotkey"}``, in registration order.
#: Rebuilt wholesale on a config reload, exactly as ``EVENT_HOOKS`` is.
_user: dict[str, dict[str, Any]] = {}


def canonical(mode: str) -> str:
    """``mode`` under its current spelling.

    Applied wherever a mode arrives from outside — saved pane state, a config's
    ``DEFAULT_SORT_MODE`` or ``SORT_KEYS``, an action — so everything past that
    point compares against one set of names. A mode nothing recognizes is
    returned unchanged: it may be one a config registered, and if it is not,
    :func:`is_known` is what decides.
    """
    return ALIASES.get(mode, mode)


def clear() -> None:
    """Drop every registration. A config reload rebuilds from scratch, so a key
    removed from the config stops being offered."""
    _user.clear()


def register(name: str, key: Callable, *, label: str | None = None,
             explain: str | None = None, hotkey: str | None = None) -> None:
    """Add or replace one sort key. Later registration wins, as in
    :mod:`xefm.viewer_registry`.

    ``label`` is stored as given, ``None`` included: "no label" has to survive to
    :func:`rows`, where it means two different things. Overriding Filename
    without naming it keeps *Filename*; adding a mode without naming it falls
    back to the mode itself."""
    _user[canonical(name)] = {"label": label, "key": key,
                              "explain": explain, "hotkey": hotkey}


def get(name: str) -> dict[str, Any] | None:
    """The registered entry for ``name``, or ``None`` when the built-in applies."""
    return _user.get(canonical(name))


def key_for(name: str) -> Callable | None:
    """The user key function for ``name``, or ``None`` to use the built-in."""
    entry = _user.get(canonical(name))
    return entry["key"] if entry else None


def is_known(name: str) -> bool:
    """Whether ``name`` still names a sort a pane can use.

    A pane's mode is remembered across sessions (``state_manager``), so a config
    that registered ``"explorer"`` and no longer does leaves a saved mode naming
    nothing. Callers restoring one ask this and fall back rather than sorting by
    a key that is gone."""
    return name in BUILTIN_NAMES or canonical(name) in _user


def rows() -> list[tuple[str, str, str | None]]:
    """``(mode, label, hotkey)`` for every sort a pane can use, in the order the
    dialog and the menu list them: the built-ins first, in their fixed order and
    keeping their hotkeys, then whatever the config added.

    A config entry naming a built-in *replaces its label in place* rather than
    adding a row, so overriding Filename still reads as Filename unless the
    config renamed it too."""
    out: list[tuple[str, str, str | None]] = []
    taken = {h for _m, _l, h in BUILTIN}
    for mode, label, hotkey in BUILTIN:
        label = _tr.label(_BUILTIN_IDS[mode])
        entry = _user.get(mode)
        if entry:
            label = entry["label"] or label
            hotkey = entry["hotkey"] or hotkey
        out.append((mode, label, hotkey))
    for mode, entry in _user.items():
        if mode in BUILTIN_NAMES:
            continue
        label = entry["label"] or mode
        hotkey = entry["hotkey"] or _free_hotkey(label, taken)
        if hotkey:
            taken.add(hotkey)
        out.append((mode, label, hotkey))
    return out


def explanation(mode: str, reverse: bool) -> str:
    """The dialog's line under the order segments, for any mode."""
    mode = canonical(mode)
    entry = _user.get(mode)
    if entry is None:
        return _tr.label(BUILTIN_EXPLANATIONS.get(
            (mode, reverse), BUILTIN_EXPLANATIONS[("filename", reverse)]))
    text = entry["explain"] or _tr.label("sort_key.explain.config")
    if reverse:
        return _tr.label("sort_key.explain.custom.reversed", text=text)
    return _tr.label("sort_key.explain.custom", text=text)


def label(mode: str) -> str:
    """``mode``'s label for the status bar, falling back to the mode itself."""
    mode = canonical(mode)
    for name, text, _hotkey in rows():
        if name == mode:
            return text
    return mode


def _free_hotkey(text: str, taken: set) -> str | None:
    """``text``'s initial, when no other row has claimed it — otherwise ``None``.

    Only the initial. The dialog deliberately does not draw the hotkeys, because
    each row's initial *is* its key; picking some later letter would give a row a
    shortcut nothing on screen hints at. A row with none is still reachable with
    the arrow keys, and a config that wants one anyway passes ``"hotkey"``."""
    initial = text[:1].upper()
    return initial if initial.isalpha() and initial not in taken else None
