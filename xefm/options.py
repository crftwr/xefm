"""Surface options — one declaration, read by four things.

An option here is a small live setting that belongs to *the surface in front of
you* rather than to the app: whether this search reads case, whether it descends
into subfolders. They are deliberately not config-file settings — the moment you
want to change one is the moment you are looking at the results it changes.

**Why they share one key.** A dialog with a query field has no keys to spare:
every printable key belongs to the query (the rule ``xefm.actions`` already
states for ``isearch`` and ``filter_list``), and what is left is countable —
Ctrl, minus what the text field owns (A/C/X/V), minus what a terminal renames
(Ctrl+I/M/J/H/[). Spending three of those on one
dialog's options leaves nothing for the next dialog that wants some. So options
are not reached by a key each: they are reached by *one* key — ``options``,
Ctrl-O — which opens :mod:`xefm.options_dialog`, a surface with no text field,
where every plain letter is free. One key, spent once, for as many options as
any surface ever grows.

**Every option is on or off.** Not a simplification of a richer thing that was
tried and cut down: two states is what makes the whole idiom legible. A chip can
say "on" by being filled, a row can say it in a word, and a key can *toggle*
rather than cycle through states a user has to press repeatedly to find. Where a
setting has three answers, the surface owns three declared options or a picker of
its own — it does not go here.

**What one declaration feeds.** A surface declares its options once and four
readers use that same list, so they cannot drift apart:

1. the always-visible chip strip (:meth:`OptionSet.chips`), which is how an
   option is seen before anyone needs it;
2. the options dialog's rows and their letters;
3. an unbound ``toggle_<name>`` action per option (``xefm.actions``), so a
   config can still put a direct chord on the one option it changes hourly;
4. the search itself, which reads the values out of :class:`OptionSet`.

:class:`Option` is the declaration and is immutable; :class:`OptionSet` is the
live half that holds the values and tells its owner when one changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence
from xefm.i18n import core as _tr


@dataclass(frozen=True)
class Option:
    """One declared on/off option.

    ``flag`` names the chip in the strip; ``label`` names the row in the options
    dialog, and **its initial is the key that toggles it** — the Sort dialog's
    convention, where the hotkey is not drawn because the word already carries
    it. ``accel`` overrides that initial for the case where two labels on one
    surface start with the same letter.

    ``modes`` gates the option to the surface modes it applies to — the search
    dialog's ``"filename"`` / ``"content"`` — and empty means "always". A gated
    option is not dimmed but *absent*: an option that cannot do anything must
    not look like one that is merely off.

    ``persist`` is whether the value outlives one opening of the surface.
    Options that change how a query is read persist for the session; options
    that change *what is walked* do not, because a scope narrowed for one search
    must not silently narrow the next one.
    """

    name: str
    label: str
    flag: str
    default: Any = False
    modes: tuple[str, ...] = ()
    accel: str = ""
    persist: bool = True
    #: ``((value, label), …)`` for an option with more than two values — a
    #: search filter's "Any kind / Images / …" (#609). Empty for an on/off
    #: option. A choice option's default is its first value, and "toggling"
    #: it steps to the next one.
    choices: tuple[tuple[str, str], ...] = ()
    #: The ``[label]`` IDs of ``label``, ``flag`` and each choice's label, as
    #: shown in the language in force (#882). ``label`` itself stays English:
    #: its initial is the key, which does not move with the language.
    label_id: str = ""
    flag_id: str = ""
    choice_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if self.choices and self.default is False:
            object.__setattr__(self, "default", self.choices[0][0])

    @property
    def is_choice(self) -> bool:
        return bool(self.choices)

    @property
    def shown_label(self) -> str:
        """``label`` in the language in force."""
        return _tr.label(self.label_id) if self.label_id else self.label

    @property
    def shown_flag(self) -> str:
        """``flag`` in the language in force."""
        return _tr.label(self.flag_id) if self.flag_id else self.flag

    def choice_label(self, value: Any) -> str:
        """A choice's label, in the language in force."""
        for i, (v, label) in enumerate(self.choices):
            if v == value:
                if i < len(self.choice_ids) and self.choice_ids[i]:
                    return _tr.label(self.choice_ids[i])
                return label
        return str(value)

    def is_set(self, value: Any) -> bool:
        """Whether ``value`` reads as "on": true for an on/off option, anything
        but the first value for a choice option."""
        return value != self.default if self.is_choice else bool(value)

    @property
    def key(self) -> str:
        """The letter that toggles this option in the options box."""
        return (self.accel or self.label[:1]).lower()

    def applies(self, mode: str | None) -> bool:
        """Whether this option means anything in ``mode`` (always, if it named
        no modes, or if the surface has none)."""
        return not self.modes or mode is None or mode in self.modes


def state_label(value: Any, option: "Option | None" = None) -> str:
    """How a value reads in the options dialog's right-hand column: on/off,
    or a choice option's value label."""
    if option is not None and option.is_choice:
        return option.choice_label(value)
    return _tr.label("options.on") if value else _tr.label("options.off")


class OptionSet:
    """The live values for one surface's declared options.

    Mutating one fires ``on_change(name, value)``, which is how a surface re-runs
    what the option changed. The owner assigns that callback rather than passing
    it in, because the surface that *shows* the options (the dialog) is usually
    not the one that *declared* them (the app).
    """

    def __init__(self, options: Iterable[Option],
                 values: dict[str, Any] | None = None,
                 on_change: Callable[[str, Any], None] | None = None):
        self.options: tuple[Option, ...] = tuple(options)
        self._by_name = {o.name: o for o in self.options}
        self.values: dict[str, Any] = {o.name: o.default for o in self.options}
        if values:
            for name, value in values.items():
                if name in self._by_name:
                    self.values[name] = self._coerce(self._by_name[name], value)
        self.on_change = on_change

    # --- reading -------------------------------------------------------------

    def __contains__(self, name: str) -> bool:
        return name in self._by_name

    def __getitem__(self, name: str) -> bool:
        return self.values[name]

    def get(self, name: str, default: Any = None) -> Any:
        return self.values.get(name, default)

    def option(self, name: str) -> Option | None:
        return self._by_name.get(name)

    def visible(self, mode: str | None = None) -> list[Option]:
        """The options that apply in ``mode``, in declaration order."""
        return [o for o in self.options if o.applies(mode)]

    def chips(self, mode: str | None = None) -> list[tuple[Option, bool]]:
        """``(option, on)`` for the strip — one entry per applicable option, in
        declaration order, so the strip never reorders itself under the eye.

        The whole option rather than just its ``flag``: a chip is a control, not
        a readout — the surface drawing it needs the name to hand back when one
        is clicked."""
        return [(o, o.is_set(self.values[o.name])) for o in self.visible(mode)]

    def snapshot(self) -> dict[str, Any]:
        return dict(self.values)

    # --- writing -------------------------------------------------------------

    @staticmethod
    def _coerce(option: Option, value: Any) -> Any:
        if option.is_choice:
            return value if any(v == value for v, _l in option.choices) else option.default
        return bool(value)

    def set(self, name: str, value: Any) -> bool:
        """Set one value. Returns whether it actually changed — the caller's cue
        to re-run, and what keeps a no-op keystroke from restarting a search."""
        option = self._by_name.get(name)
        if option is None:
            return False
        value = self._coerce(option, value)
        if self.values[name] == value:
            return False
        self.values[name] = value
        if self.on_change is not None:
            self.on_change(name, value)
        return True

    def toggle(self, name: str, step: int = 1) -> Any:
        """Flip one option and return its new value (``False`` for a name this
        set does not know, which is also what an unknown option is worth). A
        choice option steps to its next value — or its previous one with
        ``step=-1`` — wrapping round."""
        option = self._by_name.get(name)
        if option is None:
            return False
        if option.is_choice:
            values = [v for v, _l in option.choices]
            i = values.index(self.values[name]) if self.values[name] in values else 0
            self.set(name, values[(i + step) % len(values)])
        else:
            self.set(name, not self.values[name])
        return self.values[name]

    def reset_transient(self) -> None:
        """Restore every ``persist=False`` option to its default — what a
        surface calls as it opens, so a scope narrowed for one search does not
        quietly narrow the next."""
        for option in self.options:
            if not option.persist:
                self.values[option.name] = option.default


def accel_map(options: Sequence[Option]) -> dict[str, Option]:
    """``{letter: option}`` for the options dialog. First declaration wins, so a
    duplicated initial degrades to "the second one has no letter" rather than
    stealing the first one's — which is what ``Option.accel`` is for."""
    table: dict[str, Option] = {}
    for option in options:
        key = option.key
        if key and key not in table:
            table[key] = option
    return table
