#!/usr/bin/env python3
"""
XeFM Configuration System

Manages user configuration for the Two-File Manager.
Configuration is stored in ~/.xefm/config.py as a Python class.
"""

import fnmatch
import importlib.util
import os
import platform
import sys
import types
from xefm.path import Path
from xefm import path_schemes
from xefm import sort_keys
from xefm.log_manager import getLogger




# Module-level logger
logger = getLogger("Config")


# --------------------------------------------------------------------------- #
# Key-binding tables (PuiKit keyboard contract)
#
# Key matching follows the PuiKit keyboard contract (puikit/docs/keyboard_contract.md;
# XeFM's side in doc/dev/KEY_BINDINGS_IMPLEMENTATION.md): events carry a canonical
# ``key`` string, the produced ``char``, and a ``modifiers`` set.
# A config token resolves to (identity, modifiers, mode):
#   mode "key"  -> match on event.key + exact modifiers (shift significant);
#                  letters and named keys.
#   mode "char" -> match on event.char (case-sensitive), ignoring shift, and alt
#                  unless the binding names it;
#                  digits and punctuation (the produced glyph is the identity).
# --------------------------------------------------------------------------- #

# Config modifier token (upper) -> contract modifier name.
_MODIFIER_ALIASES = {
    "SHIFT": "shift", "CONTROL": "ctrl", "CTRL": "ctrl",
    "ALT": "alt", "OPTION": "alt", "COMMAND": "cmd", "CMD": "cmd",
    # A gamepad's shoulder buttons held as modifiers (PuiKit puikit.gamepad):
    # 'L1-DPAD_LEFT' is L1 held, then the D-pad's left.
    # Which are modifiers is GAMEPAD_MODIFIERS (keymaps/gamepad.py); any of
    # these may be one.
    "L1": "l1", "R1": "r1", "L2": "l2", "R2": "r2",
    "THUMB_L": "thumb_l", "THUMB_R": "thumb_r",
}

# Named non-text keys: config token (upper) -> PuiKit key identity.
_NAMED_KEYS = {
    "ENTER": "enter", "RETURN": "enter", "ESCAPE": "escape", "ESC": "escape",
    "TAB": "tab", "BACKSPACE": "backspace", "DELETE": "delete", "DEL": "delete",
    "INSERT": "insert", "SPACE": "space",
    "UP": "up", "DOWN": "down", "LEFT": "left", "RIGHT": "right",
    "HOME": "home", "END": "end",
    "PAGE_UP": "pageup", "PAGEUP": "pageup",
    "PAGE_DOWN": "pagedown", "PAGEDOWN": "pagedown",
    # A *bare Alt tap* — pressed and released with nothing in between — is a
    # named key of its own on the Windows terminal (PuiKit keyboard contract
    # §1), distinct from ALT the modifier prefix; XeFM binds it to 'menu'.
    "ALT": "alt",
    # The PC keyboard's context-menu key (VK_APPS). Windows, the Windows
    # terminal, a PC keyboard on macOS and the web backend deliver it; a POSIX
    # terminal sends nothing, which is why '/' carries the same action.
    "APPS": "apps",
}
_NAMED_KEYS.update({f"F{n}": f"f{n}" for n in range(1, 13)})
# A gamepad's buttons, by where they sit (PuiKit puikit.gamepad): the four face
# buttons by compass point - which letter is where differs between pads - and
# the rest by name. The plain D-pad arrives as the arrows. Confirm (SOUTH) and
# cancel (EAST) pressed alone arrive as CONFIRM and CANCEL, keys of their own
# that stand for ENTER and ESCAPE: where nothing binds them, the ENTER or
# ESCAPE binding answers them (_KEY_EQUIVALENTS), so a dialog closes on cancel
# while the file list can give it a meaning of its own.
_NAMED_KEYS.update({name.upper(): name for name in (
    "confirm", "cancel",
    "south", "east", "west", "north",
    "dpad_up", "dpad_down", "dpad_left", "dpad_right",
    "l1", "r1",   # a shoulder pressed and released alone (held, a modifier)
    "l2", "r2", "start", "select", "thumb_l", "thumb_r",
)})

# Named punctuation: config token (upper) -> base (unshifted) glyph.
_PUNCT_NAMES = {
    "MINUS": "-", "EQUAL": "=", "EQUALS": "=",
    "LEFT_BRACKET": "[", "RIGHT_BRACKET": "]", "BACKSLASH": "\\",
    "SEMICOLON": ";", "QUOTE": "'", "APOSTROPHE": "'",
    "COMMA": ",", "PERIOD": ".", "DOT": ".", "SLASH": "/",
    "GRAVE": "`", "BACKTICK": "`", "BACKQUOTE": "`",
}

# US-layout shifted glyphs: a "Shift-<punct>" / "Shift-<digit>" token resolves
# to the character that key actually produces (matched on char).
_SHIFT_SYMBOL = {
    "-": "_", "=": "+", "[": "{", "]": "}", "\\": "|", ";": ":",
    "'": '"', ",": "<", ".": ">", "/": "?", "`": "~",
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
    "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
}

# Identity aliases for key names that differ from the contract vocabulary.
_KEY_ALIASES = {"page_up": "pageup", "page_down": "pagedown"}

# The gamepad's modifiers (contract names), and the button each meaning sits
# on (PuiKit gamepad.DEFAULT_KEYS: confirm is the bottom face button, cancel
# the right one): 'L1-CONFIRM' is the confirm button with L1 held, which
# PuiKit delivers by position, as no key stands for the combination.
_GAMEPAD_MODIFIERS = frozenset({"l1", "r1", "l2", "r2", "thumb_l", "thumb_r"})
_MEANING_POSITIONS = {"confirm": "south", "cancel": "east"}

# Keys that stand for another where nothing binds them (PuiKit
# event.KEY_EQUIVALENTS): a gamepad's confirm and cancel.
_KEY_EQUIVALENTS = {"confirm": "enter", "cancel": "escape"}


def _as_equivalent(event):
    """``event`` as the keyboard key it stands for (CANCEL as ESCAPE), or None
    when it stands for no other key."""
    import dataclasses

    stands_for = _KEY_EQUIVALENTS.get(getattr(event, "key", None) or "")
    if stands_for is None:
        return None
    return dataclasses.replace(event, key=stands_for)


def _punct_binding(glyph: str, mods: set) -> tuple:
    """Build a char-mode binding for a punctuation/digit glyph, folding a
    Shift modifier into the produced (shifted) glyph so the identity is the
    character the key actually emits."""
    mods = set(mods)
    if "shift" in mods:
        glyph = _SHIFT_SYMBOL.get(glyph, glyph)
        mods.discard("shift")
    return (glyph, frozenset(mods), "char")


def _parse_key(key_expr: str, problems: list) -> tuple:
    """:meth:`KeyBindings._parse_key_expression`, with what it does not know
    appended to ``problems`` as ``(kind, part, key_expr)`` — ``kind`` being
    ``"modifier"`` or ``"key"`` — instead of logged — so :func:`key_problem` judges a key exactly
    as a binding is resolved."""
    parts = key_expr.split()
    if len(parts) > 1:
        return (tuple(_parse_key(part, problems) for part in parts),
                frozenset(), "seq")
    # Single-character token: letter -> key mode (lowercased); anything else
    # (digit or punctuation) -> char mode on the produced glyph.
    if len(key_expr) == 1:
        if key_expr.isalpha():
            return (key_expr.lower(), frozenset(), "key")
        return (key_expr, frozenset(), "char")

    # Modifier-prefixed token: split into modifier parts + the final key.
    parts = key_expr.split('-')
    key_part = parts[-1]
    mods = set()
    for part in parts[:-1]:
        name = _MODIFIER_ALIASES.get(part.upper())
        if name:
            mods.add(name)
        else:
            problems.append(("modifier", part, key_expr))

    upper = key_part.upper()
    if upper in _NAMED_KEYS:
        name = _NAMED_KEYS[upper]
        if mods & _GAMEPAD_MODIFIERS:
            # CONFIRM / CANCEL held with a gamepad modifier: PuiKit delivers
            # the button by where it sits (``L1-SOUTH``), so the meaning is
            # read as the button that carries it.
            name = _MEANING_POSITIONS.get(name, name)
        return (name, frozenset(mods), "key")
    if upper in _PUNCT_NAMES:
        return _punct_binding(_PUNCT_NAMES[upper], mods)
    if len(key_part) == 1 and key_part.isalpha():
        return (key_part.lower(), frozenset(mods), "key")
    if len(key_part) == 1:
        # Digit or literal punctuation carrying a modifier.
        return _punct_binding(key_part, mods)

    problems.append(("key", key_part, key_expr))
    return (key_part.lower(), frozenset(mods), "key")


def key_problem(key_expr) -> str | None:
    """Why XeFM would not understand ``key_expr`` as a ``KEY_BINDINGS`` key —
    an unknown modifier or key name, which the app only logs and never fires —
    or None when it would."""
    if not isinstance(key_expr, str) or not key_expr.strip():
        return f"{key_expr!r} is not a key"
    problems: list = []
    _parse_key(key_expr, problems)
    if not problems:
        return None
    kind, part, _expr = problems[0]
    if not part:
        return f"{key_expr!r}: write the minus key as MINUS"
    if kind == "modifier":
        return f"{key_expr!r}: unknown modifier '{part}'"
    if len(key_expr.split()) > 1:
        return (f"{key_expr!r}: unknown key '{part}' (a space makes a key "
                f"sequence: one key, then the next)")
    return f"{key_expr!r}: unknown key '{part}'"


class KeyBindings:
    """
    Manages key bindings and provides lookup functionality.
    
    This class encapsulates all key binding logic, including:
    - Parsing key expressions with modifiers
    - Matching KeyEvents against configured bindings
    - Looking up actions from key events
    - Looking up key expressions from actions
    """
    
    def __init__(self, key_bindings_config: dict):
        """
        Initialize KeyBindings with configuration.
        
        Args:
            key_bindings_config: KEY_BINDINGS dictionary from Config
        """
        self.logger = getLogger("KeyBindings")
        self._bindings = key_bindings_config
        
        # Build reverse lookup: (main_key, modifiers) -> [(action, selection_req), ...]
        self._key_to_actions = self._build_key_lookup()

        # Per-context compiled tables (see _context_entries), built on first use
        # and dropped whenever the action registry changes — which is what makes
        # a config reload's new user actions bindable without a restart.
        self._context_cache: dict = {}
        self._context_generation = None
    
    def _parse_key_expression(self, key_expr: str) -> tuple:
        """
        Parse a config key token into ``(identity, modifiers, mode)`` per the
        PuiKit keyboard contract (puikit/docs/keyboard_contract.md §2; XeFM's
        token map in doc/dev/KEY_BINDINGS_IMPLEMENTATION.md).

        Returns:
            Tuple ``(identity, modifiers, mode)``
            - identity: PuiKit key name (``"a"``, ``"enter"``, ``"pageup"``) for
              ``mode == "key"``, or the produced glyph (``"?"``, ``"="``, ``"+"``)
              for ``mode == "char"``.
            - modifiers: ``frozenset`` of contract modifier names
              (``shift``/``ctrl``/``alt``/``cmd``).
            - mode: ``"key"`` (match on ``event.key`` + exact modifiers; letters
              and named keys) or ``"char"`` (match on ``event.char``, ignoring
              shift, and alt unless named; digits and punctuation).

        Examples:
            "Q" / "q"      -> ("q", frozenset(), "key")         # lowercase press
            "Shift-A"      -> ("a", {"shift"}, "key")           # uppercase press
            "?"            -> ("?", frozenset(), "char")
            "Shift-Down"   -> ("down", {"shift"}, "key")
            "EQUAL"        -> ("=", frozenset(), "char")
            "Shift-EQUAL"  -> ("+", frozenset(), "char")        # shifted glyph
            "Command-ENTER"-> ("enter", {"cmd"}, "key")         # GUI-only chord
            "g g"          -> ((("g", ∅, "key"), ("g", ∅, "key")), ∅, "seq")

        A token holding whitespace is a **key sequence** (#587): each part is
        parsed on its own and the result is a ``"seq"`` triple whose identity is
        the tuple of parts. It never matches a single event
        (:meth:`_matches`); :meth:`sequence_lookup` is what matches it, one key
        at a time.
        """
        problems: list = []
        parsed = _parse_key(key_expr, problems)
        for kind, part, expr in problems:
            if kind == "modifier":
                self.logger.warning(f"Unknown modifier in key expression: {part}")
            else:
                self.logger.warning(f"Unknown key in expression: {expr}")
        return parsed

    @staticmethod
    def _event_identity(event) -> tuple:
        """Reduce a PuiKit ``Event`` to the contract triple
        ``(key, char, modifiers)``. Only ``page_up``/``page_down`` need
        aliasing; the rest of the vocabulary already matches."""
        key = getattr(event, "key", None)
        char = getattr(event, "char", None)
        mods = frozenset(getattr(event, "modifiers", ()) or ())
        if key in _KEY_ALIASES:
            key = _KEY_ALIASES[key]
        return key, char, mods

    @staticmethod
    def _matches(parsed: tuple, key, char, mods) -> bool:
        """Match a parsed binding against an event's contract triple."""
        identity, required, mode = parsed
        if mode == "seq":
            return False
        if mode == "char":
            # Ignore shift (the glyph already encodes it); honour ctrl/cmd only
            # if the binding named them. Alt is ignored unless the binding names
            # it: on macOS Option types the glyph ('@' is Opt-L on a German
            # layout), so a bare '@' must still match it, but 'Alt-+' (Orthodox's
            # select_same_extension) is a chord, not the '+' of select_by_pattern.
            if "alt" in required and "alt" not in mods:
                return False
            sig = frozenset(m for m in mods if m in ("ctrl", "cmd"))
            want = frozenset(m for m in required if m in ("ctrl", "cmd"))
            return char is not None and char == identity and sig == want
        return key == identity and frozenset(mods) == required

    @staticmethod
    def _alt_exact(parsed: tuple, mods) -> bool:
        """Whether a binding that matched an event agrees with it on Alt. Only a
        char-mode binding can match without doing so (it ignores an Alt it does
        not name); for an Alt chord the binding naming Alt is tried first, so
        'Alt-+' wins over '+' wherever the two are listed."""
        return parsed[2] != "char" or ("alt" in parsed[1]) == ("alt" in mods)

    def _build_key_lookup(self) -> dict:
        """
        Build a reverse lookup table from key expressions to actions.
        
        Returns:
            Dictionary mapping (main_key, modifier_flags) to list of (action, selection_req) tuples
        """
        lookup = {}
        
        for action, binding in self._bindings.items():
            # Extract keys and selection requirement
            if isinstance(binding, list):
                keys = binding
                selection_req = 'any'
            elif isinstance(binding, dict) and 'keys' in binding:
                keys = binding['keys']
                selection_req = binding.get('selection', 'any')
            else:
                continue
            
            # Process each key expression
            for key_expr in keys:
                # Parse to (identity, modifiers, mode) and index by it.
                parsed = self._parse_key_expression(key_expr)
                lookup.setdefault(parsed, []).append((action, selection_req))

        return lookup

    def _check_selection_requirement(self, requirement: str, has_selection: bool) -> bool:
        """
        Check if selection requirement is satisfied.
        
        Args:
            requirement: 'required', 'none', or 'any'
            has_selection: Whether files are currently selected
        
        Returns:
            True if requirement is satisfied
        """
        if requirement == 'required':
            return has_selection
        elif requirement == 'none':
            return not has_selection
        else:  # 'any'
            return True
    
    # --- per-context resolution ------------------------------------------- #

    @staticmethod
    def _binding_parts(binding) -> tuple:
        """Split a ``KEY_BINDINGS`` value into ``(keys, selection)``, accepting
        both the plain-list and the extended-dict forms."""
        if isinstance(binding, (list, tuple)):
            return (list(binding), 'any')
        if isinstance(binding, dict) and 'keys' in binding:
            return (list(binding['keys'] or ()), binding.get('selection', 'any'))
        return ([], 'any')

    def _add_entries(self, entries: list, keys, name: str, selection: str) -> None:
        for key_expr in keys or ():
            entries.append((self._parse_key_expression(key_expr), name, selection))

    def _context_entries(self, context: str) -> list:
        """The compiled match table for one context: ``[(parsed_key, action,
        selection), ...]`` in the order a key is tried against them.

        Three sources feed it, each supplying the keys for any action the
        previous one did not:

        1. **Context-qualified** config entries (``'diff_viewer.quit': ['x']``) —
           a rebind that applies in this context alone, so it wins over the
           unqualified one.
        2. **Config entries under the action's own name**, in the config's own
           order, which is what makes two file-list actions sharing a key resolve
           exactly as they always have - the context's own actions first, then
           the inherited ones.
        3. **The action's built-in defaults**, for every name the config never
           mentions — the case that matters most in practice, because
           ``_copy_missing_fields`` can add a whole missing *field* to an old
           config but never a missing key inside ``KEY_BINDINGS``.

        Sources 1 and 2 accept an action's **old** names as well as its current
        one (``Action.aliases``), so a config written before a rename keeps
        working. Current names are matched first, so a config carrying both
        spellings gets the current one rather than whichever it happened to list
        first.

        Only names the context understands (its own, plus the inherited
        ``common`` ones) are considered at all. That is the substantive change
        from the flat table: the file list can no longer be hijacked by a key
        bound to a viewer-only action, and vice versa, regardless of dict order.
        """
        from xefm.actions import registry

        if self._context_generation != registry.generation:
            self._context_cache.clear()
            self._context_generation = registry.generation
        cached = self._context_cache.get(context)
        if cached is not None:
            return cached

        entries: list = []
        claimed: set = set()
        prefix = context + "."

        for key_name, binding in self._bindings.items():
            if not isinstance(key_name, str) or not key_name.startswith(prefix):
                continue
            # A dotted name that is itself a registered action (the viewer-local
            # actions) is an ordinary binding, handled in the next pass — not a
            # scoped override of some shorter name.
            if registry.resolve(context, key_name) is not None:
                continue
            target = registry.canonical(context, key_name[len(prefix):])
            if target is None or target in claimed:
                continue
            keys, selection = self._binding_parts(binding)
            self._add_entries(entries, keys, target, selection)
            claimed.add(target)

        # Current names before old ones, so a config carrying both spellings of
        # a renamed action resolves to the current entry. Within each, the
        # context's own actions (``terminal.screens``) before the ones it
        # inherits (``screens``): on a key bound to both, the surface's own
        # wins, whatever order the table lists them in - a preset's table put
        # ``screens`` first, and Ctrl-` in an agent session went to typing.
        own = [k for k in self._bindings if isinstance(k, str) and k.startswith(prefix)]
        ordered = own + [k for k in self._bindings
                         if isinstance(k, str) and not k.startswith(prefix)]
        for exact_only in (True, False):
            for key_name in ordered:
                binding = self._bindings[key_name]
                if exact_only:
                    target = key_name if registry.resolve(context, key_name) else None
                else:
                    target = registry.canonical(context, key_name)
                if target is None or target in claimed:
                    continue
                keys, selection = self._binding_parts(binding)
                self._add_entries(entries, keys, target, selection)
                claimed.add(target)

        for action in registry.actions(context):
            if action.name in claimed:
                continue
            self._add_entries(entries, action.resolved_default_keys(),
                              action.name, action.resolved_selection())

        self._context_cache[context] = entries
        return entries

    def _context_binding(self, context: str, action: str) -> tuple:
        """``(keys, selection)`` for one action in one context, using the same
        three-source order as :meth:`_context_entries`."""
        from xefm.actions import registry

        name = registry.canonical(context, action)
        if name is None:
            # A name this context does not understand has no keys *here*, even
            # when KEY_BINDINGS binds it — otherwise this would disagree with
            # _context_entries, which never considers such a name at all.
            return ([], 'any')
        resolved = registry.resolve(context, name)
        # Every spelling the config may have used, current first.
        spellings = [name] + [old for old, current
                              in registry.aliases_in(context).items()
                              if current == name]
        for spelling in spellings:
            qualified = f"{context}.{spelling}"
            if qualified in self._bindings and registry.resolve(context, qualified) is None:
                return self._binding_parts(self._bindings[qualified])
        for spelling in spellings:
            if spelling in self._bindings:
                return self._binding_parts(self._bindings[spelling])
        return (list(resolved.resolved_default_keys()),
                resolved.resolved_selection())

    def find_action_for_event(self, event, has_selection: bool = False,
                              context: str | None = None):
        """
        Find the action bound to a key event, respecting selection requirements.

        Args:
            event: PuiKit ``Event``
            has_selection: Whether files are currently selected
            context: The key-consuming surface asking (``'filer'``,
                ``'text_viewer'``, …). With ``None`` the historical flat lookup
                over the whole ``KEY_BINDINGS`` dict is used, which is what
                callers that predate contexts still want.

        Returns:
            Action name if found, None otherwise
        """
        if not event:
            return None
        action = self._find_action(event, has_selection, context)
        if action is None:
            # CANCEL unbound here: whatever ESCAPE does.
            equivalent = _as_equivalent(event)
            if equivalent is not None:
                action = self._find_action(equivalent, has_selection, context)
        return action

    def _find_action(self, event, has_selection: bool, context: str | None):
        """:meth:`find_action_for_event` for the event's own key alone."""
        key, char, mods = self._event_identity(event)

        if context is not None:
            loose = None
            for parsed, action, selection_req in self._context_entries(context):
                if (self._matches(parsed, key, char, mods)
                        and self._check_selection_requirement(selection_req, has_selection)):
                    if self._alt_exact(parsed, mods):
                        return action
                    loose = loose or action
            return loose

        # Try to match against all key bindings
        loose = None
        for parsed, actions in self._key_to_actions.items():
            if self._matches(parsed, key, char, mods):
                # Found a matching key - check selection requirements
                for action, selection_req in actions:
                    if self._check_selection_requirement(selection_req, has_selection):
                        if self._alt_exact(parsed, mods):
                            return action
                        loose = loose or action
                        break

        return loose

    def sequence_lookup(self, events, has_selection: bool = False,
                        context: str = "filer") -> tuple:
        """What the keys pressed so far mean in ``context``: ``(action,
        longer)``, where ``action`` is the action bound to exactly these keys
        (None if none) and ``longer`` says whether some longer sequence begins
        with them. One key alone is matched against single-key bindings too,
        in the order :meth:`find_action_for_event` tries them, CANCEL falling
        back to ESCAPE the same way."""
        found = self._sequence_lookup(events, has_selection, context)
        if found == (None, False) and len(events) == 1:
            equivalent = _as_equivalent(events[0])
            if equivalent is not None:
                return self._sequence_lookup([equivalent], has_selection, context)
        return found

    def _sequence_lookup(self, events, has_selection: bool, context: str) -> tuple:
        ids = [self._event_identity(event) for event in events]
        count = len(ids)
        exact = None
        loose = None
        longer = False
        for parsed, action, selection_req in self._context_entries(context):
            if not self._check_selection_requirement(selection_req, has_selection):
                continue
            if parsed[2] == "seq":
                parts = parsed[0]
            elif count == 1:
                parts = (parsed,)
            else:
                continue
            if len(parts) < count or not all(
                    self._matches(part, *ids[i]) for i, part in enumerate(parts[:count])):
                continue
            if len(parts) == count:
                if all(self._alt_exact(part, ids[i][2]) for i, part in enumerate(parts)):
                    exact = exact or action
                else:
                    loose = loose or action
            else:
                longer = True
        return exact or loose, longer

    def is_action_for_event(self, event, action: str, has_selection: bool = False,
                            context: str | None = None) -> bool:
        """Whether ``event`` triggers a *specific* ``action``.

        Unlike :meth:`find_action_for_event` — which returns the single,
        globally-first action bound to a key — this tests one named action, so a
        caller can safely handle a key that another action also uses elsewhere.
        The text viewer's ``toggle_wrap`` and the file list's
        ``compare_selection`` both bind ``W``; asking about one by name gets the
        right answer regardless of dict order.

        Passing a ``context`` is the better tool for that job now — a surface
        resolving in its own context cannot see another's actions at all — but
        this stays for callers that want to test a single name.

        Args:
            event: PuiKit ``Event``
            action: The action name to test.
            has_selection: Whether files are currently selected.

        Returns:
            True when ``event`` matches one of ``action``'s configured keys and
            the action's selection requirement is satisfied.
        """
        if not event:
            return False
        keys, selection_req = self.get_keys_for_action(action, context)
        if not keys or not self._check_selection_requirement(selection_req, has_selection):
            return False
        parsed = [self._parse_key_expression(k) for k in keys]
        key, char, mods = self._event_identity(event)
        if any(self._matches(p, key, char, mods) for p in parsed):
            return True
        # CANCEL triggers an ESCAPE action unless something binds CANCEL itself.
        equivalent = _as_equivalent(event)
        if equivalent is None or self._find_action(event, has_selection, context):
            return False
        key, char, mods = self._event_identity(equivalent)
        return any(self._matches(p, key, char, mods) for p in parsed)

    def get_keys_for_action(self, action: str, context: str | None = None) -> tuple:
        """
        Get the key expressions and selection requirement for an action.
        
        Args:
            action: Action name
            context: Resolve as that context would (honouring a scoped
                ``'<context>.<action>'`` rebind and the action's built-in
                defaults). ``None`` reads the flat ``KEY_BINDINGS`` dict alone.
        
        Returns:
            Tuple of (key_expressions, selection_requirement)
            - key_expressions: List of key expression strings
            - selection_requirement: 'required', 'none', or 'any'
        """
        if context is not None:
            return self._context_binding(context, action)

        if action not in self._bindings:
            return ([], 'any')
        
        binding = self._bindings[action]
        
        # Extract keys and selection requirement
        if isinstance(binding, list):
            return (binding, 'any')
        elif isinstance(binding, dict) and 'keys' in binding:
            keys = binding['keys']
            selection_req = binding.get('selection', 'any')
            return (keys, selection_req)
        
        return ([], 'any')
    
    #: Display labels for named (non-literal) key tokens, so the keymap's
    #: internal names render as conventional UI labels rather than raw
    #: uppercase tokens (e.g. ``ENTER`` -> ``Enter``, ``UP`` -> ``↑``).
    # non-ASCII: drawn in menus and help, never printed to a stream.
    _KEY_DISPLAY = {
        'ENTER': 'Enter', 'RETURN': 'Enter',
        'BACKSPACE': 'Backspace',
        'TAB': 'Tab',
        'SPACE': 'Space',
        'DELETE': 'Del',
        'ESCAPE': 'Esc', 'ESC': 'Esc',
        'INSERT': 'Ins',
        'UP': '↑', 'DOWN': '↓', 'LEFT': '←', 'RIGHT': '→',
        'PAGE_UP': 'PgUp', 'PAGE_DOWN': 'PgDn',
        'HOME': 'Home', 'END': 'End',
        'EQUAL': '=',
        # A gamepad's D-pad as the arrows it carries ("L1-←" button), and
        # the stick clicks by their usual names.
        'DPAD_UP': '↑', 'DPAD_DOWN': '↓', 'DPAD_LEFT': '←', 'DPAD_RIGHT': '→',
        'THUMB_L': 'L3', 'THUMB_R': 'R3',
    }

    #: Modifier display names, abbreviated to conventional short forms and keyed
    #: by upper-case form.
    _MOD_DISPLAY = {
        'COMMAND': 'Cmd', 'CMD': 'Cmd',
        'CONTROL': 'Ctrl', 'CTRL': 'Ctrl',
        'OPTION': 'Opt', 'ALT': 'Alt',
        'SHIFT': 'Shift', 'META': 'Meta',
        'THUMB_L': 'L3', 'THUMB_R': 'R3',   # a stick click held as a gamepad modifier
    }

    def format_key_for_display(self, key_expr: str) -> str:
        """
        Format a key expression for display in UI.

        Args:
            key_expr: Key expression string

        Returns:
            Formatted string suitable for display

        Examples:
            "q" -> "q"
            "ENTER" -> "Enter"
            "Shift-EQUAL" -> "Shift-="
            "Command-MINUS" -> "Cmd--"
            "Command-Shift-X" -> "Cmd-Shift-X"
        """
        # Single literal character (letter, digit, punctuation) - return as-is.
        if len(key_expr) == 1:
            return key_expr
        # A key sequence: each key as it would show alone (#587).
        if len(key_expr.split()) > 1:
            return " ".join(self.format_key_for_display(part) for part in key_expr.split())

        parts = key_expr.split('-')
        base = parts[-1]

        # Base key: map a named token (ENTER, UP, EQUAL, …) to its UI label;
        # keep a bare literal char as-is; title-case any other multi-char token.
        # Punctuation named in the config (MINUS, LEFT_BRACKET, …) shows as its
        # glyph, as it would written that way: "Cmd-[" rather than
        # "Cmd-Left_bracket", which a native menu cannot read as a key either.
        from xefm.keymaps import gamepad as _gamepad
        base_disp = (_gamepad.letter(base) or self._KEY_DISPLAY.get(base.upper())
                     or _PUNCT_NAMES.get(base.upper()))
        if base_disp is None:
            base_disp = base if len(base) == 1 else base.capitalize()

        # Modifiers: abbreviate to conventional short forms (Command -> Cmd, …).
        mods = [self._MOD_DISPLAY.get(part.upper(), part.capitalize())
                for part in parts[:-1]]

        return '-'.join(mods + [base_disp])


#: The platforms a ``# @platform:`` block of ``_config.py`` can name, by
#: ``sys.platform``. A platform not listed here keeps every block.
TEMPLATE_PLATFORMS = {
    'win32': 'windows',
    'darwin': 'macos',
    'linux': 'linux',
    'android': 'android',
}

_PLATFORM_MARK = '# @platform:'
_END_MARK = '# @end'


def template_for_platform(text, platform_name, keep_lines=False):
    """``_config.py``'s text as a new ``config.py`` on *platform_name* (a
    value of :data:`TEMPLATE_PLATFORMS`, or None for every block).

    A block between ``# @platform: <name> [<name>...]`` and ``# @end`` lines
    is dropped on the platforms it does not name - settings that do nothing
    there, which only make a new config longer to read. The marker lines are
    dropped everywhere. The fields stay in the template's ``Config``, so a
    config without them still gets their defaults (:func:`_copy_missing_fields`).
    Blocks do not nest; a malformed one raises ``ValueError``.

    Two blocks may set the same field for different platforms (FAVORITES:
    the desktop's folders, or Android's shared storage), which is why the
    template's own defaults are read through this too
    (:func:`_load_template_config`). ``keep_lines`` leaves an empty line for
    each dropped one, so a line number still points into ``_config.py``."""
    out = []
    keep = True
    in_block = False
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        mark = line.strip()
        if mark.startswith(_PLATFORM_MARK):
            if in_block:
                raise ValueError(f"_config.py:{number}: nested {_PLATFORM_MARK} block")
            names = mark[len(_PLATFORM_MARK):].split()
            unknown = set(names) - set(TEMPLATE_PLATFORMS.values())
            if not names or unknown:
                raise ValueError(f"_config.py:{number}: bad platform list {names!r}")
            in_block = True
            keep = platform_name is None or platform_name in names
            if keep_lines:
                out.append('\n')
            continue
        if mark == _END_MARK:
            if not in_block:
                raise ValueError(f"_config.py:{number}: {_END_MARK} without a block")
            in_block = False
            keep = True
            if keep_lines:
                out.append('\n')
            continue
        if keep:
            out.append(line)
        elif keep_lines:
            out.append('\n')
    if in_block:
        raise ValueError(f"_config.py: unterminated {_PLATFORM_MARK} block")
    return ''.join(out)


def _load_template_config():
    """
    Load the Config class from _config.py template.
    
    Returns:
        Config class from _config.py, or None if loading fails
    """
    try:
        # Get the directory where this module is located
        current_dir = Path(__file__).parent
        template_file = current_dir / '_config.py'
        
        # Check if template file exists
        if not template_file.exists():
            logger.warning(f"Template file not found at {template_file}")
            return None
        
        # Load the template module, as this platform's config.py would read:
        # a field two platform blocks set takes this platform's value.
        text = template_for_platform(template_file.read_text(encoding='utf-8'),
                                     TEMPLATE_PLATFORMS.get(sys.platform),
                                     keep_lines=True)
        template_module = types.ModuleType("_config_template")
        template_module.__file__ = str(template_file)
        exec(compile(text, str(template_file), 'exec'), template_module.__dict__)
        
        # Get the Config class
        if hasattr(template_module, 'Config'):
            return template_module.Config
        else:
            logger.warning("Config class not found in template file")
            return None
    
    except Exception as e:
        logger.error(f"Error loading template config: {e}")
        return None


def _copy_missing_fields(user_config, template_config_class):
    """
    Copy missing fields from template Config class to user config instance.
    
    Args:
        user_config: User's config instance (may be incomplete or empty)
        template_config_class: Template Config class from _config.py
    """
    if template_config_class is None:
        return
    
    # A config written before FAVORITE_DIRECTORIES became FAVORITES: its own
    # list is the favorites, not the template's defaults it never asked for.
    if (not hasattr(user_config, 'FAVORITES')
            and hasattr(user_config, _LEGACY_FAVORITES)):
        setattr(user_config, 'FAVORITES', getattr(user_config, _LEGACY_FAVORITES))
        logger.info(f"Reading {_LEGACY_FAVORITES} as FAVORITES, its new name")

    # Get all class attributes from template (excluding private/magic attributes)
    template_attrs = {
        name: value 
        for name, value in vars(template_config_class).items()
        if not name.startswith('_')
    }
    
    # Copy missing attributes to user config
    copied_count = 0
    for name, value in template_attrs.items():
        if not hasattr(user_config, name):
            setattr(user_config, name, value)
            copied_count += 1
            logger.debug(f"Added missing config field: {name}")
    
    if copied_count > 0:
        logger.debug(f"Copied {copied_count} missing fields from template config")


class ConfigManager:
    """Manages XeFM configuration loading and saving"""
    
    def __init__(self):
        self.logger = getLogger("Config")
        self.config_dir = Path.home() / '.xefm'
        self.extension_report = None
        self.python_packages_status = None
        self.config_file = self.config_dir / 'config.py'
        self.user_tools_dir = self.config_dir / 'tools'
        self.user_extensions_dir = self.config_dir / 'extensions'
        self.config = None
        self.load_error = None
        self._key_bindings = None
        
    def ensure_config_dir(self):
        """Ensure the configuration directory exists"""
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            return True
        except Exception as e:
            self.logger.warning(f"Could not create config directory {self.config_dir}: {e}")
            return False
    
    def ensure_user_tools_dir(self):
        """Create ~/.xefm/tools/ with the bundled example tool, first time only.

        Acts only when the directory does not exist yet, so a user who
        deletes the example never has it resurrected; existing files are
        never overwritten. Returns True when the directory was created."""
        if self.user_tools_dir.exists():
            return False

        try:
            self.user_tools_dir.mkdir(parents=True, exist_ok=True)
            self.logger.info(f"Created user tools directory: {self.user_tools_dir}")
        except Exception as e:
            self.logger.warning(f"Could not create user tools directory {self.user_tools_dir}: {e}")
            return False

        try:
            example_src = Path(__file__).parent / 'tools' / 'example_tool.py'
            example_dst = self.user_tools_dir / 'example_tool.py'
            if example_src.exists() and not example_dst.exists():
                with open(example_src, 'r', encoding='utf-8') as f:
                    content = f.read()
                with open(example_dst, 'w', encoding='utf-8') as f:
                    f.write(content)
                self.logger.info(f"Created example tool: {example_dst}")
        except Exception as e:
            self.logger.warning(f"Could not copy example tool to {self.user_tools_dir}: {e}")

        return True

    def prepare_user_extensions(self, create: bool = True):
        """Make ~/.xefm/extensions/ importable from config.py, and re-importable.

        *Appended* to sys.path, not prepended: a module named after what it
        does (``email.py``, ``queue.py``) would otherwise shadow the standard
        library for the whole process. ~/.xefm itself stays off the path, since
        ``config`` is too common a module name, and ~/.xefm/tools/ holds
        external programs, not in-process code.

        Modules already imported from the directory are dropped from
        sys.modules, bytecode included, so reloading the config picks up an
        edited extension instead of silently running the previous one."""
        try:
            if create:
                self.user_extensions_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self.logger.warning(f"Could not create user extensions directory {self.user_extensions_dir}: {e}")

        resolved = os.path.realpath(self.user_extensions_dir)
        if resolved not in (os.path.realpath(entry) for entry in sys.path if entry):
            sys.path.append(resolved)

        prefix = resolved + os.sep
        for name, module in list(sys.modules.items()):
            path = getattr(module, '__file__', None)
            if not path or not os.path.realpath(path).startswith(prefix):
                continue
            del sys.modules[name]
            try:
                os.remove(importlib.util.cache_from_source(path))
            except (OSError, NotImplementedError):
                pass
        importlib.invalidate_caches()

    def prepare_python_packages(self):
        """Put ~/.xefm/site-packages/X.Y on sys.path and check it against
        requirements.txt (#664). Unlike the extensions directory it is never
        purged on reload: numpy and C extensions do not re-import."""
        from xefm import python_packages
        self.python_packages_status = python_packages.activate(
            python_packages.Layout(self.config_dir))

    def create_default_config(self):
        """Create a default configuration file by copying from template"""
        if not self.ensure_config_dir():
            return False
        
        try:
            # Get the directory where this module is located
            current_dir = Path(__file__).parent
            template_file = current_dir / '_config.py'
            
            # Check if template file exists
            if not template_file.exists():
                self.logger.warning(f"Template file not found at {template_file}")
                return False
            
            # Read the template file
            with open(template_file, 'r', encoding='utf-8') as f:
                template_content = f.read()
            # Leave out the settings that do nothing on this platform.
            template_content = template_for_platform(
                template_content, TEMPLATE_PLATFORMS.get(sys.platform))

            # Write to user config file
            with open(self.config_file, 'w', encoding='utf-8') as f:
                f.write(template_content)
            
            self.logger.info(f"Created default configuration at: {self.config_file}")
            return True
            
        except Exception as e:
            self.logger.error(f"Error creating default config: {e}")
            return False
    
    def load_config(self, create: bool = True):
        """Load configuration from file or create default if not exists.

        ``create=False`` loads without writing anything: no ``tools`` or
        ``extensions`` directory is made and a missing ``config.py`` is not
        written — the template stands in for it, as when it cannot be
        written. What ``xefm keys`` reads a home with."""
        # First launch: seed ~/.xefm/tools/ before the config module executes,
        # so xefm_tool('example_tool.py') in a config resolves to the user copy.
        if create:
            self.ensure_user_tools_dir()
        self.prepare_user_extensions(create=create)
        # Before config.py runs, which may import what requirements.txt brought.
        self.prepare_python_packages()
        self._config_namespace = {}
        #: Why ``config.py`` could not be loaded (the template stands in), or None.
        self.load_error = None

        # Load template config class for filling in missing fields
        template_config_class = _load_template_config()
        
        # Check if config file exists
        if not self.config_file.exists():
            self.logger.info(f"Configuration file not found at: {self.config_file}")
            if create and self.create_default_config():
                self.logger.info("Created default configuration file")
            else:
                if create:
                    self.logger.warning("Could not create default configuration file")
                # Create empty config and fill from template
                class EmptyConfig:
                    pass
                self.config = EmptyConfig()
                _copy_missing_fields(self.config, template_config_class)
                self._load_extensions()
                return self.config
        
        # Try to load the configuration file
        try:
            # Load the config module dynamically
            spec = importlib.util.spec_from_file_location("user_config", self.config_file)
            if spec is None or spec.loader is None:
                raise ImportError("Could not load config file")
                
            config_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(config_module)
            # Extension settings are classes beside Config, found by name.
            self._config_namespace = vars(config_module)
            
            # Get the Config class
            if hasattr(config_module, 'Config'):
                self.config = config_module.Config()
                self.logger.info(f"Loaded configuration from: {self.config_file}")
            else:
                raise AttributeError("Config class not found in configuration file")
                
        except Exception as e:
            self.load_error = e
            self.logger.error(f"Error loading configuration: {e}")
            self.logger.info("Creating empty config and filling from template")
            # Create empty config and fill from template
            class EmptyConfig:
                pass
            self.config = EmptyConfig()
        
        # Copy any missing fields from template
        _copy_missing_fields(self.config, template_config_class)
        self._load_extensions()

        return self.config

    def _load_extensions(self):
        """Fold the enabled extension packages into the loaded config, after
        the template has filled what ``config.py`` left out — so "config.py
        wins" compares against the user's own entries and the defaults both.
        The report is kept for the app to put in the log pane."""
        from xefm import extensions as _extensions
        try:
            self.extension_report = _extensions.load(
                self.config, _extensions.Layout(self.config_dir),
                namespace=getattr(self, "_config_namespace", {}))
        except Exception as e:
            self.logger.error(f"Could not load extensions: {e}")
            self.extension_report = None
    
    def get_config(self):
        """Get the current configuration, loading if necessary"""
        if self.config is None:
            self.load_config()
        return self.config
    
    def reload_config(self):
        """Reload configuration from file"""
        self.config = None
        self._key_bindings = None
        return self.load_config()
    
    def get_key_bindings(self) -> KeyBindings:
        """Get the KeyBindings instance for current configuration."""
        config = self.get_config()
        
        # Rebuild if config changed or not yet built
        if self._key_bindings is None:
            self._key_bindings = KeyBindings(config.KEY_BINDINGS)
        
        return self._key_bindings
    
    def validate_config(self, config):
        """Validate configuration values.

        Overlay the given config onto a complete default ``Config`` first (as
        loading does), so a config that overrides only some settings validates
        just those fields instead of raising ``AttributeError`` on the ones it
        omits."""
        from xefm._config import Config as _DefaultConfig
        merged = _DefaultConfig()
        for name in dir(config):
            if name.isupper():
                setattr(merged, name, getattr(config, name))
        config = merged

        errors = []

        # Validate desktop mode fonts (GUI only; TUI has no font feature). Each
        # names one family; missing glyphs fall back to the OS's native
        # substitution. `None` = the OS system default face for that role.
        if config.UI_FONT_NAME is not None and (
            not isinstance(config.UI_FONT_NAME, str) or not config.UI_FONT_NAME.strip()
        ):
            errors.append("UI_FONT_NAME must be a non-empty string or None")
        if config.MONO_FONT_NAME is not None and (
            not isinstance(config.MONO_FONT_NAME, str) or not config.MONO_FONT_NAME.strip()
        ):
            errors.append("MONO_FONT_NAME must be a non-empty string or None")
        
        if not isinstance(config.FONT_SIZE, int) or config.FONT_SIZE < 8 or config.FONT_SIZE > 72:
            errors.append("FONT_SIZE must be an integer between 8 and 72")

        from xefm import i18n
        if not i18n.is_valid_setting(getattr(config, "LANGUAGE", i18n.AUTO)):
            errors.append("LANGUAGE must be 'auto' or a language code such as "
                          "'en' or 'ja' - following the OS instead")

        # Validate ratios
        if not (0.1 <= config.DEFAULT_LEFT_PANE_RATIO <= 0.9):
            errors.append("DEFAULT_LEFT_PANE_RATIO must be between 0.1 and 0.9")
        
        if not (0.1 <= config.DEFAULT_LOG_HEIGHT_RATIO <= 0.5):
            errors.append("DEFAULT_LOG_HEIGHT_RATIO must be between 0.1 and 0.5")
        
        # Validate sort mode
        # Old spellings still validate: a config on disk predating the rename
        # says 'name' or 'date', and sort_keys.canonical resolves both.
        if not sort_keys.is_known(config.DEFAULT_SORT_MODE):
            errors.append("DEFAULT_SORT_MODE must be 'filename', 'extension', "
                          "'size' or 'timestamp'")

        # Validate the text viewer's encoding picker list. Only the shape is
        # checked here — an unknown codec name is a per-entry warning when the
        # picker builds (see xefm.text_encoding.picker_encodings), not a config
        # error that would block loading.
        if not isinstance(config.TEXT_ENCODINGS, (list, tuple)) or not all(
            isinstance(e, str) and e.strip() for e in config.TEXT_ENCODINGS
        ):
            errors.append("TEXT_ENCODINGS must be a list of non-empty encoding names")

        # Validate motion settings
        if not isinstance(config.REDUCED_MOTION, bool):
            errors.append("REDUCED_MOTION must be a boolean")

        # Validate incremental search settings
        if not isinstance(config.MIGEMO_SEARCH, bool):
            errors.append("MIGEMO_SEARCH must be a boolean")

        if not isinstance(config.MIGEMO_MIN_LENGTH, int) or config.MIGEMO_MIN_LENGTH < 1:
            errors.append("MIGEMO_MIN_LENGTH must be a positive integer")

        if config.MIGEMO_ROMAJI_TABLE not in ['default', 'azik']:
            errors.append("MIGEMO_ROMAJI_TABLE must be 'default' or 'azik'")

        # Validate file monitoring settings
        if not isinstance(config.FILE_MONITORING_ENABLED, bool):
            errors.append("FILE_MONITORING_ENABLED must be a boolean")
        
        if not isinstance(config.FILE_MONITORING_COALESCE_DELAY_MS, int) or config.FILE_MONITORING_COALESCE_DELAY_MS < 0:
            errors.append("FILE_MONITORING_COALESCE_DELAY_MS must be a non-negative integer")
        
        if not isinstance(config.FILE_MONITORING_MAX_RELOADS_PER_SECOND, int) or config.FILE_MONITORING_MAX_RELOADS_PER_SECOND < 1:
            errors.append("FILE_MONITORING_MAX_RELOADS_PER_SECOND must be a positive integer")
        
        if not isinstance(config.FILE_MONITORING_FALLBACK_POLL_INTERVAL_S, (int, float)) or config.FILE_MONITORING_FALLBACK_POLL_INTERVAL_S <= 0:
            errors.append("FILE_MONITORING_FALLBACK_POLL_INTERVAL_S must be a positive number")

        wide = getattr(config, 'WIDE_CHARS', None)
        if wide is not None and not _wide_chars_shape_ok(wide):
            errors.append("WIDE_CHARS must be a string of characters, or a list of "
                          "one-character strings")

        from xefm.templates import check_user_variables
        errors.extend(check_user_variables(getattr(config, 'TEMPLATE_VARIABLES', None)))

        # ACTIONS / EVENT_HOOKS / SORT_KEYS / FILTERS / ... / LEXERS (the Preview customization
        # API). Shape problems are reported here like every other config field —
        # all of them in one pass, each one skipping just its own entry — so a
        # typo in one action never costs a user the rest of their config.
        from xefm.user_api import validate_user_entries
        errors.extend(validate_user_entries(config))

        # 'auto_return' predates the non-blocking program launcher and is
        # ignored; surface it once per load so configs migrate off it.
        legacy = [prog.get('name', '?') for prog in (getattr(config, 'PROGRAMS', None) or [])
                  if isinstance(prog, dict) and 'auto_return' in (prog.get('options') or {})]
        if legacy:
            errors.append(
                "PROGRAMS option 'auto_return' is deprecated and ignored - launches "
                "never block XeFM; remove it, or use {'terminal': True} for "
                "full-screen terminal programs. Entries: " + ", ".join(legacy))

        # TERMINAL picked the application the desktop app ran terminal
        # programs in; XeFM's own terminal runs them now (#900).
        if getattr(config, 'TERMINAL', None):
            errors.append(
                "TERMINAL is no longer used - the desktop app runs the subshell "
                "and terminal programs in its own terminal. To open another "
                "terminal application, add a PROGRAMS entry for it; then remove "
                "TERMINAL from config.py")

        return errors
    
    def get_key_for_action(self, action):
        """Get the key binding for a specific action"""
        config = self.get_config()
        
        if action in config.KEY_BINDINGS:
            binding = config.KEY_BINDINGS[action]
        else:
            return []
        
        # Handle both simple and extended formats
        if isinstance(binding, list):
            return binding
        elif isinstance(binding, dict) and 'keys' in binding:
            return binding['keys']
        
        return []
    
    def get_selection_requirement(self, action):
        """Get the selection requirement for a specific action"""
        config = self.get_config()

        if action in config.KEY_BINDINGS:
            binding = config.KEY_BINDINGS[action]
        else:
            return 'any'

        # Handle extended format
        if isinstance(binding, dict) and 'selection' in binding:
            return binding['selection']

        # Simple format defaults to 'any'
        return 'any'

    def is_key_bound_to_action_with_selection(self, key, action, has_selection):
        """Whether ``key`` triggers ``action`` given the current selection state.

        A key is "available" for an action when it is one of the action's bound
        keys AND the action's selection requirement is met: ``required`` needs a
        selection, ``none`` needs no selection, ``any`` always applies. ``key``
        may be a single-character string or an ``ord()`` keycode."""
        return is_key_bound_to_with_selection(key, action, has_selection)




# Global configuration manager instance
config_manager = ConfigManager()


def get_config():
    """Get the current configuration"""
    return config_manager.get_config()


def _wide_chars_shape_ok(value) -> bool:
    if isinstance(value, str):
        return True
    return (isinstance(value, (list, tuple, set, frozenset))
            and all(isinstance(ch, str) and len(ch) == 1 for ch in value))


def apply_wide_chars(config) -> None:
    """Hand ``WIDE_CHARS`` to PuiKit, which counts each of those characters as
    two columns (#611): the East Asian Ambiguous symbols a font draws
    full-width on a terminal that advances one column for them.

    An advanced setting, read with ``getattr`` and absent from the template.
    Applied once at startup, before anything is measured; a reload does not
    re-measure what is already laid out, so it takes effect on the next
    launch."""
    value = getattr(config, 'WIDE_CHARS', None)
    if not value or not _wide_chars_shape_ok(value):
        return
    from puikit.text import set_wide_chars
    widened = set_wide_chars(value)
    skipped = sorted(set(value) - widened)
    if skipped:
        logger.warning("WIDE_CHARS: left at their usual width (ASCII, or already "
                       "zero or two columns): " + " ".join(repr(ch) for ch in skipped))


def reload_config():
    """Reload configuration from file"""
    return config_manager.reload_config()


def find_action_for_event(event, has_selection: bool = False,
                          context: str | None = None):
    """
    Find the action bound to a KeyEvent.
    
    Args:
        event: PuiKit key ``Event``
        has_selection: Whether files are currently selected
        context: The key-consuming surface asking (see
            :meth:`KeyBindings.find_action_for_event`); ``None`` keeps the flat,
            context-free lookup.
    
    Returns:
        Action name if found, None otherwise
    """
    key_bindings = config_manager.get_key_bindings()
    return key_bindings.find_action_for_event(event, has_selection, context)


def is_action_for_event(event, action: str, has_selection: bool = False,
                        context: str | None = None) -> bool:
    """Whether ``event`` triggers a specific ``action`` (see
    :meth:`KeyBindings.is_action_for_event`). Lets a caller handle a key that a
    different action also binds elsewhere — e.g. the text viewer's
    ``toggle_wrap`` vs the file list's ``compare_selection``, both
    on ``W``."""
    key_bindings = config_manager.get_key_bindings()
    return key_bindings.is_action_for_event(event, action, has_selection, context)


def get_keys_for_action(action: str, context: str | None = None) -> tuple:
    """
    Get the key expressions and selection requirement for an action.

    Args:
        action: Action name
        context: Resolve as that context would, falling back to the action's
            built-in defaults for a config that never names it.

    Returns:
        Tuple of (key_expressions, selection_requirement)
    """
    key_bindings = config_manager.get_key_bindings()
    return key_bindings.get_keys_for_action(action, context)


def deprecated_binding_names(bindings: dict) -> list[tuple[str, str]]:
    """The ``(old_name, current_name)`` pairs a ``KEY_BINDINGS`` dict still uses.

    An old name keeps working — that is what :attr:`xefm.actions.Action.aliases`
    is for — so this is a nudge, not an error. It exists because a config is
    hand-written and long-lived: the only way its owner learns a name has been
    corrected is if XeFM says so.

    A name the config spells *both* ways is not reported: the current spelling
    already wins, and telling someone to rename what they have already renamed
    would be noise.
    """
    from xefm.actions import registry, CONTEXTS

    found: dict[str, str] = {}
    for context in CONTEXTS:
        aliases = registry.aliases_in(context)
        for name in bindings:
            if not isinstance(name, str):
                continue
            current = aliases.get(name)
            if current is not None and current not in bindings:
                found[name] = current
    return sorted(found.items())


def deprecated_names_notice(bindings: dict, limit: int = 3) -> str | None:
    """One line naming the old action names a config still uses, or ``None``.

    Deliberately one line however many there are: a config that predates several
    renames would otherwise open every session with a wall of warnings about
    bindings that all still work.
    """
    pairs = deprecated_binding_names(bindings)
    if not pairs:
        return None
    shown = ", ".join(f"'{old}' -> '{new}'" for old, new in pairs[:limit])
    more = len(pairs) - limit
    if more > 0:
        shown += f", and {more} more"
    return (f"KEY_BINDINGS uses {len(pairs)} old action name(s) - they still "
            f"work, but the current names are: {shown}. "
            f"See doc/KEY_BINDINGS_FEATURE.md for the full list.")


def printable_text_bindings(bindings: dict,
                            contexts: tuple = None) -> list[tuple[str, str]]:
    """The ``(action, key)`` pairs where a config has bound an action on a
    text-entry surface to a key that types a character.

    Those surfaces — the search bar, the list pickers, the search dialog — give
    their text field first refusal on every printable key (that is what keeps
    ``Q``, ``?`` and SPACE typeable while ``quit``, ``help`` and
    ``toggle_select_down`` own them in the file list), so such a binding can
    never fire — and the character it names would go on being typed. Reported
    once at startup rather than silently ignored, because the config is
    hand-written and this is the mistake these contexts invite.

    Scanning all of them together is what an *unqualified* binding requires: a
    config writing ``'options': ['O']`` silences one key on three surfaces at
    once, and a check that knew only about ``isearch`` would report none of it.

    Only actions a context owns are checked; the ones it inherits from
    ``common`` are the file list's and are bound for it. A chord holding Ctrl or
    Cmd is not printable and is not reported: the field reads those as commands,
    so the surface sees them.
    """
    from xefm.actions import TEXT_SURFACES, registry

    key_bindings = KeyBindings(bindings)
    found: list[tuple[str, str]] = []
    for context in (TEXT_SURFACES if contexts is None else contexts):
        for action in registry.actions(context):
            if action.context != context:
                continue  # inherited from 'common'; this surface never runs it
            keys, _ = key_bindings.get_keys_for_action(action.name, context)
            for expr in keys:
                identity, mods, mode = key_bindings._parse_key_expression(expr)
                if mods & {"ctrl", "cmd"}:
                    continue
                if mode == "char" or identity == "space" or (
                        len(identity) == 1 and identity.isprintable()):
                    found.append((action.name, expr))
    return found


def printable_isearch_bindings(bindings: dict) -> list[tuple[str, str]]:
    """The search bar's share of :func:`printable_text_bindings`."""
    from xefm.actions import ISEARCH

    return printable_text_bindings(bindings, (ISEARCH,))


def printable_text_notice(bindings: dict, limit: int = 3) -> str | None:
    """One line naming bindings that a typed character will swallow, or ``None``
    (see :func:`printable_text_bindings`)."""
    pairs = printable_text_bindings(bindings)
    if not pairs:
        return None
    shown = ", ".join(f"'{action}' -> '{key}'" for action, key in pairs[:limit])
    more = len(pairs) - limit
    if more > 0:
        shown += f", and {more} more"
    return (f"KEY_BINDINGS binds {len(pairs)} action(s) on a surface that takes "
            f"typing to a key that types a character, so they will never fire: "
            f"{shown}. Use a modified or non-printable key "
            f"(Shift-DOWN, F2, Ctrl-Y).")


def printable_isearch_notice(bindings: dict, limit: int = 3) -> str | None:
    """One line naming isearch bindings that a typed character will swallow, or
    ``None`` (see :func:`printable_isearch_bindings`)."""
    pairs = printable_isearch_bindings(bindings)
    if not pairs:
        return None
    shown = ", ".join(f"'{action}' -> '{key}'" for action, key in pairs[:limit])
    more = len(pairs) - limit
    if more > 0:
        shown += f", and {more} more"
    return (f"KEY_BINDINGS binds {len(pairs)} isearch action(s) to a key that "
            f"types a character, so they will never fire: {shown}. "
            f"Use a modified or non-printable key (Shift-DOWN, F2, Ctrl-Y).")


#: Ctrl+letters a terminal cannot send: their control codes are the bytes of
#: these keys, which is what arrives (PuiKit keyboard contract §4a).
TERMINAL_SHADOWED_CTRL_LETTERS = {"i": "Tab", "j": "Enter", "m": "Enter", "h": "Backspace"}


def terminal_shadowed_bindings(bindings: dict) -> list[tuple[str, str]]:
    """The ``(action, key)`` pairs where a config binds Ctrl-I, Ctrl-J, Ctrl-M or
    Ctrl-H — keys that never fire in most terminals, where they arrive as Tab,
    Enter and Backspace. They work in the desktop app and in the Windows
    consoles that name the key pressed, so this is reported only
    where the backend says so (PuiKit's ``ctrl_letter_keys``), and only for what
    ``config.py`` binds itself: a preset's keys are documented, not the user's
    to fix. A key sequence is reported when any of its keys is one.
    """
    key_bindings = KeyBindings(bindings)
    found: list[tuple[str, str]] = []
    for action in bindings:
        keys, _ = key_bindings.get_keys_for_action(action)
        if isinstance(keys, str):
            keys = [keys]
        for expr in keys:
            identity, mods, mode = key_bindings._parse_key_expression(expr)
            parts = identity if mode == "seq" else ((identity, mods, mode),)
            if any(part_mode == "key" and part_id in TERMINAL_SHADOWED_CTRL_LETTERS
                   and "ctrl" in part_mods and "cmd" not in part_mods
                   for part_id, part_mods, part_mode in parts):
                found.append((action, expr))
    return found


def terminal_shadowed_notice(bindings: dict, limit: int = 3) -> str | None:
    """One line naming bindings a terminal cannot deliver, or ``None`` (see
    :func:`terminal_shadowed_bindings`)."""
    pairs = terminal_shadowed_bindings(bindings)
    if not pairs:
        return None
    shown = ", ".join(f"'{action}' -> '{key}'" for action, key in pairs[:limit])
    more = len(pairs) - limit
    if more > 0:
        shown += f", and {more} more"
    return (f"KEY_BINDINGS binds {len(pairs)} action(s) to Ctrl-I, Ctrl-J, Ctrl-M "
            f"or Ctrl-H, which this terminal sends as Tab, Enter and Backspace, so "
            f"here they never fire: {shown}. They work in the desktop app and, on "
            f"Windows, in Windows Terminal; add another key for this terminal.")


def keys_label_for_action(action: str, fallback: str = "",
                          context: str | None = None) -> str:
    """Display string for an action's configured key(s) (so help/footers match
    the user's KEY_BINDINGS), or ``fallback`` when the action is unbound."""
    keys, _ = get_keys_for_action(action, context)
    return " / ".join(keys) if keys else fallback


def _key_char(key) -> str:
    """Normalize a key to a single-character string; accepts an ``ord()`` int."""
    return chr(key) if isinstance(key, int) else key


def _key_matches(key, keys) -> bool:
    """Case-insensitive membership test — the keymap normalizes a bare letter to
    its upper form (see ``KeyBindings`` parsing), so ``m`` and ``M`` both match a
    binding of ``M``."""
    k = _key_char(key).upper()
    return any(k == expr.upper() for expr in keys)


def is_key_bound_to(key, action: str) -> bool:
    """Whether ``key`` is one of the keys bound to ``action`` (ignoring selection
    state). ``key`` may be a character string or an ``ord()`` keycode."""
    keys, _requirement = get_keys_for_action(action)
    return _key_matches(key, keys)


def is_key_bound_to_with_selection(key, action: str, has_selection: bool) -> bool:
    """Whether ``key`` triggers ``action`` given the selection state — i.e. the
    key is bound to the action and the action's selection requirement is met
    (``required`` needs a selection, ``none`` needs none, ``any`` always)."""
    keys, requirement = get_keys_for_action(action)
    if not _key_matches(key, keys):
        return False
    if requirement == 'required':
        return has_selection
    if requirement == 'none':
        return not has_selection
    return True


def format_key_for_display(key_expr: str) -> str:
    """
    Format a key expression for display in UI.
    
    Args:
        key_expr: Key expression string
    
    Returns:
        Formatted string suitable for display
    """
    key_bindings = config_manager.get_key_bindings()
    return key_bindings.format_key_for_display(key_expr)



#: The name ``FAVORITES`` had when it could only hold directories (#525).
_LEGACY_FAVORITES = 'FAVORITE_DIRECTORIES'


def _favorite_rows(config) -> list:
    """``FAVORITES``, then any rows still written under the old name. A config
    that only has the old name had it adopted as ``FAVORITES`` when it loaded
    (:func:`_copy_missing_fields`), so the same list is not read twice."""
    rows = list(getattr(config, 'FAVORITES', None) or [])
    legacy = getattr(config, _LEGACY_FAVORITES, None)
    if legacy and legacy is not getattr(config, 'FAVORITES', None):
        rows.extend(legacy)
    return rows


def get_config_favorites():
    """The rows the favorites picker shows — listed exactly as configured, with
    **no filesystem access at all**.

    Nothing here is probed. A favorite is as likely to be a network share, a
    removable volume or an ``ssh://`` URL as a local directory, and confirming
    one exists costs a round trip that lands on the UI thread *before* the
    picker can be drawn: a few unreachable shares used to stack their timeouts
    into minutes of dead UI just to open a list (issue #430). It was three round
    trips per row, too — ``resolve()``, ``exists()``, ``is_dir()``.

    A favorite is proved by being *used*. Selecting a row lists the directory on
    a worker thread, where the wait is one the user asked for and can walk away
    from, and a failure is reported from there (the listing logs it, and the log
    pane shows it). This is how the History picker has always worked, and how
    the drives picker already treats its remote rows.

    ``~`` is still expanded, which is string work, not I/O. What is *not* done
    any more is ``resolve()``: it was I/O, and it also changed what the picker
    showed, printing a symlinked favorite's target instead of the path the user
    wrote. No other navigation in XeFM resolves the path it lands on.
    """
    config = get_config()

    favorites = []

    for fav in _favorite_rows(config):
        if not (isinstance(fav, dict) and 'name' in fav and 'path' in fav):
            logger.warning(f"Invalid favorite entry: {fav!r}")
            continue
        name, raw = str(fav['name']), str(fav['path'])
        try:
            # A remote location goes through as written. Even *constructing*
            # a Path for one pulls in its backend module — ``import boto3`` for
            # an s3:// row, which is not a cheap import — for a row that may
            # never be selected.
            if path_schemes.is_uri(raw):
                favorites.append({'name': name, 'path': raw})
            else:
                favorites.append({'name': name,
                                  'path': str(Path(raw).expanduser())})
        except Exception as e:
            logger.warning(f"Invalid favorite path: {name} -> {raw}: {e}")

    return favorites


def _default_drive_locations():
    """The fixed drive-picker rows XeFM ships with, used when a config leaves
    ``DRIVE_LOCATIONS`` at None. Root is POSIX-only: on Windows the drive
    letters already cover it, and ``/`` there is just another name for the
    current drive."""
    if sys.platform == 'android':
        return _android_drive_locations()
    locations = [{'name': 'Home', 'path': '~'}]
    if platform.system() != 'Windows':
        locations.append({'name': 'Root', 'path': '/'})
    for name in ('Documents', 'Downloads', 'Desktop'):
        locations.append({'name': name, 'path': f'~/{name}'})
    return locations


#: The internal shared storage's standard folders, in the order the drives
#: picker lists them on Android (``Environment.DIRECTORY_*``).
_ANDROID_STORAGE_FOLDERS = ('Download', 'Documents', 'DCIM', 'Pictures', 'Music', 'Movies')


def _android_drive_locations():
    """The drive picker's fixed rows on Android: the internal shared storage
    and its standard folders - where files are - then XeFM's home, the app's
    own folder (its config, ``~/.ssh``). The home comes last because almost
    nothing a user handles is there; Root is left out, since an app can read
    next to nothing outside its folders and the shared storage. The storage
    is ``$EXTERNAL_STORAGE`` (``/sdcard``) with its links followed, so a row
    names the folder the panes show (``/storage/emulated/0``, or another
    user's number)."""
    storage = os.path.realpath(os.environ.get('EXTERNAL_STORAGE') or '/sdcard')
    locations = [{'name': 'Internal storage', 'path': storage}]
    for name in _ANDROID_STORAGE_FOLDERS:
        locations.append({'name': name, 'path': os.path.join(storage, name)})
    locations.append({'name': 'XeFM home', 'path': '~'})
    return locations


def get_drive_locations():
    """The fixed locations listed above the mounted volumes in the drives picker.

    ``DRIVE_LOCATIONS = None`` (the default) means the built-in set; a list
    replaces it wholesale, so ``[]`` leaves the picker showing only what is
    discovered — volumes, ``~/.ssh/config`` hosts, S3 buckets. A local path that
    is missing is skipped (that is how Documents / Downloads / Desktop drop out
    on a machine without them), but only an explicitly configured one is worth a
    warning: a missing default is normal, a missing hand-written entry is a typo.
    """
    config = get_config()
    configured = getattr(config, 'DRIVE_LOCATIONS', None)
    entries = _default_drive_locations() if configured is None else configured

    locations = []
    for entry in entries:
        if not (isinstance(entry, dict) and 'name' in entry and 'path' in entry):
            logger.warning(f"Invalid drive location entry: {entry!r}")
            continue
        name, raw = str(entry['name']), str(entry['path'])
        try:
            if path_schemes.is_uri(raw):
                locations.append({'name': name, 'path': raw})
                continue
            path = Path(raw).expanduser()
            if path.exists() and path.is_dir():
                locations.append({'name': name, 'path': str(path)})
            elif configured is not None:
                logger.warning(f"Drive location does not exist: {name} -> {raw}")
        except Exception as e:
            logger.warning(f"Invalid drive location path: {name} -> {raw}: {e}")

    return locations


def get_network_servers():
    """The servers listed in ``NETWORK_SERVERS``, as ``{name, url, user}`` rows
    for the Connect to Server picker.

    Nothing is probed and nothing is connected — the same rule the favorites
    picker follows (issue #430). These are addresses of machines that may be
    switched off, and the list has to open instantly either way.

    A row with no ``url`` is dropped with a warning; a row with no ``name`` is
    named after its address, since an unnamed server is a typo in the label and
    not a reason to hide the entry. Only ``xefm.server_list`` reads this —
    passwords are never part of it, and a ``password`` key is ignored with a
    warning rather than silently honoured.
    """
    config = get_config()
    servers = []
    for entry in getattr(config, 'NETWORK_SERVERS', None) or []:
        if not (isinstance(entry, dict) and entry.get('url')):
            logger.warning(f"Invalid network server entry: {entry!r}")
            continue
        if 'password' in entry:
            logger.warning(
                "NETWORK_SERVERS entries cannot carry a password; ignoring it "
                f"for {entry.get('name') or entry['url']}. Tick 'Save password' "
                "in the connection form to keep it in the system keychain.")
        url = str(entry['url']).strip()
        servers.append({'name': str(entry.get('name') or url),
                        'url': url,
                        'user': str(entry.get('user') or '')})
    return servers


def _program_entry(prog):
    """One ``PROGRAMS``-shaped entry (``name`` / ``command`` / ``options``),
    normalized — ``options`` always a dict — or None, having warned, when it
    is malformed. Shared by ``PROGRAMS`` and the ``open_with`` lists of
    FILE_ASSOCIATIONS, which take the same shape."""
    if isinstance(prog, dict) and 'name' in prog and 'command' in prog:
        if isinstance(prog['command'], list) and prog['command']:
            options = prog.get('options')
            options = dict(options) if isinstance(options, dict) else {}
            if 'terminal' in prog:
                # {'name': ..., 'command': ..., 'terminal': True}: marked the way
                # TEXT_EDITOR and FILE_ASSOCIATIONS commands are (#900).
                options['terminal'] = bool(prog['terminal'])
            return {
                'name': prog['name'],
                'command': prog['command'],
                'options': options,
            }
        logger.warning(f"Program command must be a non-empty list: {prog['name']}")
    else:
        logger.warning(f"Invalid program configuration: {prog}")
    return None


def get_programs():
    """Get the list of external programs from configuration"""
    config = get_config()
    entries = (_program_entry(prog) for prog in config.PROGRAMS)
    return [entry for entry in entries if entry is not None]


def get_file_associations():
    """Get the file extension associations from configuration"""
    config = get_config()
    
    return config.FILE_ASSOCIATIONS


#: Built-in handlers selectable via the ``enter`` action -- the casual open
#: that stays inside XeFM. Unlike the external actions (``open``/``view``/
#: ``edit``), whose values are command lines, these name a handler XeFM
#: implements itself:
#:   'viewer'   -- the built-in text/markdown viewer
#:   'navigate' -- browse the file as an archive, told apart by its bytes
#:   'list'     -- open the file as a file list, one path per line (m3u8, lst)
BUILTIN_HANDLERS = ('viewer', 'navigate', 'list')

#: The actions that read FILE_ASSOCIATIONS themselves: Enter, Open with OS,
#: View and Edit. A rule naming one of them as its action could run it again,
#: or run another that runs it back (an 'enter' rule naming view_file, and a
#: 'view' rule naming open_item), round and round. Such a rule is ignored with
#: a warning.
VERB_ACTIONS = ('open_item', 'open_with_os', 'open_items_with_os', 'view_file',
                'view_files', 'edit_file', 'edit_files')

#: Entry keys that configure the entry itself rather than naming an action.
#: 'terminal' is obsolete -- whether to hand over the display follows from
#: the backend, not the config -- but stays reserved so a leftover key in a
#: hand-written config is inert instead of becoming a phantom action name.
_RESERVED_KEYS = ('pattern', 'terminal', 'open_with')


def _entry_matches(filename_lower, entry):
    """Whether one FILE_ASSOCIATIONS entry's pattern(s) match a filename.

    A malformed entry simply does not match, so a single bad entry in a user's
    config degrades that one rule rather than breaking lookup for every file.
    """
    if not isinstance(entry, dict) or 'pattern' not in entry:
        return False

    patterns = entry['pattern']
    if isinstance(patterns, str):
        patterns = [patterns]
    elif not isinstance(patterns, list):
        return False

    return any(fnmatch.fnmatch(filename_lower, str(p).lower()) for p in patterns)


def _lookup_action(filename, action):
    """Resolve one action for one file against FILE_ASSOCIATIONS.

    Entries are checked top to bottom. The first entry that both matches the
    filename *and* defines the action wins. A matching entry that does not
    mention the action falls through to later entries -- that is what lets a
    general rule supply an action a more specific rule deliberately left out.

    Args:
        filename: The filename to match (patterns are case-insensitive).
        action: Action name, e.g. 'enter', 'open', 'view', 'edit'.

    Returns:
        ``(found, value, entry)``. ``found`` is what separates "explicitly
        configured as None" from "not configured at all" -- indistinguishable
        by ``value`` alone, and they mean opposite things to a caller.
    """
    associations = get_file_associations()
    if not associations:
        return (False, None, None)

    filename_lower = filename.lower()

    for entry in associations:
        if not _entry_matches(filename_lower, entry):
            continue

        for key, value in entry.items():
            if key in _RESERVED_KEYS:
                continue
            # A key may combine actions, as in 'open|view'.
            if action in (a.strip() for a in str(key).split('|')):
                return (True, value, entry)

    return (False, None, None)


def _command_value(value):
    """``(argv, terminal)`` for a FILE_ASSOCIATIONS command value - a command
    line, an argv list, or ``{'command': ..., 'terminal': bool}`` - or None
    when ``value`` is not a command. ``terminal`` is None when unmarked."""
    from xefm.external_programs import command_argv, command_terminal
    if isinstance(value, dict) and 'command' not in value:
        return None
    if not isinstance(value, (str, list, tuple, dict)):
        return None
    argv = command_argv(value)
    return (argv, command_terminal(value)) if argv else None


def get_command_for_file(filename, action='open'):
    """The external command configured for a file and action, as ``(argv,
    terminal)``: ``terminal`` is the rule's ``'terminal'`` marking (True,
    False, or None when the command is a bare string or list). None when no
    command is configured, as for :func:`get_program_for_file`."""
    _found, value, _entry = _lookup_action(filename, action)
    return _command_value(value)


def get_program_for_file(filename, action='open'):
    """The external command configured for a file and action.

    Args:
        filename: The filename to check (e.g., 'document.pdf').
        action: The action to perform ('open', 'view', or 'edit').

    Returns:
        Command as a list, or None if no command is configured. Note that None
        is also what an explicit ``None`` in the config produces -- use
        :func:`has_explicit_association` when the difference matters.
    """
    command = get_command_for_file(filename, action)
    return command[0] if command else None


def has_action_for_file(filename, action='open'):
    """Whether a runnable program is configured for a file and action.

    An explicitly-``None`` association reads False here: there is no program to
    run. That is deliberately *not* the same as "unconfigured" -- see
    :func:`has_explicit_association`.
    """
    return get_program_for_file(filename, action) is not None


def has_explicit_association(filename, action='open'):
    """Whether the config mentions this action for this file *at all*.

    True even when the configured value is ``None``, which is how a user says
    "handle this with the built-in viewer rather than an external program".
    """
    found, _value, _entry = _lookup_action(filename, action)
    return found


def get_open_with_for_file(filename):
    """The programs a rule's ``open_with`` list offers for a file (#634).

    Unlike the actions, where the first matching rule wins, every matching
    rule contributes: the lists are concatenated top to bottom, so a ``'*'``
    rule's entries join every file's list. An entry takes the shape of a
    ``PROGRAMS`` entry, and a name declared twice keeps its first entry.

    Returns:
        A list of normalized entries (see :func:`_program_entry`), empty when
        no matching rule has an ``open_with`` list.
    """
    filename_lower = filename.lower()
    programs, names = [], set()
    for entry in get_file_associations() or []:
        if not _entry_matches(filename_lower, entry):
            continue
        offered = entry.get('open_with')
        if offered is None:
            continue
        if not isinstance(offered, list):
            logger.warning(f"'open_with' must be a list of programs: {offered!r}")
            continue
        for prog in offered:
            program = _program_entry(prog)
            if program is not None and program['name'] not in names:
                names.add(program['name'])
                programs.append(program)
    return programs


def get_builtin_handler_for_file(filename, action='enter'):
    """The handler configured for the casual (Enter) open.

    This is the inside-XeFM tier: the value names a handler XeFM implements, or
    an action, not a program to launch. Kept separate from
    :func:`get_program_for_file` because that function coerces bare strings
    into command lists, which would silently turn the handler name 'viewer'
    into the command ``['viewer']``.

    An action is written ``{'action': 'preview.show'}``, as in every verb; a
    bare string is only ever a handler name, so the two never collide. See
    :func:`get_action_for_file`.

    Returns:
        ``(configured, handler)``. ``configured`` False means no rule matched,
        so the caller should apply its own default dispatch; ``(True, None)``
        means a rule explicitly asked for nothing to happen. ``handler`` is a
        built-in handler's name or an action's current name; the caller tells
        them apart by :data:`BUILTIN_HANDLERS`. A name that is neither is
        warned about and treated as unconfigured, so a typo (or an extension
        that is not loaded) falls back to sensible behavior instead of silently
        doing nothing.
    """
    found, value, _entry = _lookup_action(filename, action)
    if not found:
        return (False, None)
    if value is None:
        return (True, None)

    if not isinstance(value, dict):
        handler = str(value).strip().lower()
        if handler not in BUILTIN_HANDLERS:
            logger.warning(
                f"Unknown '{action}' handler {value!r} for {filename!r}; "
                f"expected one of {', '.join(BUILTIN_HANDLERS)}, "
                f"{{'action': '<name>'}} or None"
            )
            return (False, None)
        return (True, handler)
    name = _resolve_action(filename, action, value)
    return (True, name) if name is not None else (False, None)


def get_action_for_file(filename, action):
    """The action a rule runs for a file and verb, or ``None``.

    Any verb can run an action instead of a program:
    ``'view': {'action': 'preview.show'}``. The name is a file-list action, a
    built-in one or an extension's. It runs as its key would run it, on the
    selection or the entry under the cursor. The dict marks it, because a bare
    string in ``open``/``view``/``edit`` is a command line (``'open'``,
    ``'code'``), and an action can share a program's name (``rename``).

    ``None`` when no rule matches, when the rule is a program or ``None``, and
    when the name is not an action or is one of :data:`VERB_ACTIONS` (warned
    about): the caller then goes on as before, with the program or its
    default.
    """
    found, value, _entry = _lookup_action(filename, action)
    if not found or not isinstance(value, dict) or 'command' in value:
        return None  # a {'command': ...} value is a program (get_command_for_file)
    return _resolve_action(filename, action, value)


def _resolve_action(filename, verb, value):
    """The current name of the action ``value`` (``{'action': name}``) names,
    or ``None`` with a warning when it cannot be run for ``verb``."""
    raw = value.get('action')
    if not isinstance(raw, str) or not raw.strip() or set(value) != {'action'}:
        logger.warning(
            f"'{verb}' rule for {filename!r}: {value!r} is not an action - "
            f"write {{'action': '<name>'}}")
        return None
    from xefm import actions as _actions
    name = _actions.registry.canonical(_actions.FILER, raw.strip())
    if name is None:
        logger.warning(
            f"'{verb}' rule for {filename!r} names {raw!r}, which is not "
            "an action here (not a built-in, or its extension is not loaded)")
        return None
    if name in VERB_ACTIONS:
        logger.warning(
            f"'{verb}' rule for {filename!r} names {raw!r}, which reads "
            f"FILE_ASSOCIATIONS itself and could run again; ignored")
        return None
    return name
