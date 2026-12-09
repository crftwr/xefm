#!/usr/bin/env python3
"""
XeFM action registry — named actions, grouped by the surface that consumes keys.

Every key-driven behavior in XeFM is a **named action**. Until this module
existed the names lived in two disconnected places: the main window resolved a
key to a name through ``KEY_BINDINGS`` and then ran it through a long ``if/elif``
chain, while each modal viewer compared raw keys inline — so a viewer's ``n``
(next diff block) or ``PAGE_DOWN`` (scroll) was invisible to the config and
could not be rebound.

The registry closes that gap. It holds, per **context**, the metadata for each
action: its name, a one-line description, the keys it is bound to out of the box
and its selection requirement. Key resolution (:mod:`xefm.config`) and the help
dialogs read those tables; the *behavior* stays with whoever owns the surface —
:class:`xefm.app.XeFMApp` and each viewer keep a ``{name: handler}`` table of
bound methods, since a bound method cannot exist at import time. ``Action.func``
is therefore ``None`` for built-ins and holds the callable only for user actions
loaded from a config's ``ACTIONS`` (see :mod:`xefm.user_api`).

Contexts
--------

A context names one key-consuming surface. ``common`` holds the handful of
actions every surface understands — ``quit``, ``help``, ``search``,
``edit_file`` / ``edit_files`` — and every other context inherits it, so one rebind of ``quit``
applies in the file list and inside every viewer, exactly as before.

Names
-----

``KEY_BINDINGS`` stays one flat dictionary, so context lives in the *name*.
Every action a surface owns is dot-qualified with its context
(``file_diff.next_block``, ``image_viewer.zoom_in``), which keeps the one flat
namespace collision-free and reads properly in the help dialog. The file list's
own actions stay unqualified: ``filer`` is the namespace's incumbent, every
config in existence binds those names, and letting the dot mean "not the file
list" is worth more than uniformity.

Names that have changed keep their old spelling in ``Action.aliases``. A config
binding an alias still resolves to the action, and XeFM says so once at load —
which is what makes correcting a name possible at all. Aliases are permanent;
never reuse one for a different action.

The same dotted form also *scopes* an inherited action: a config may write
``'file_diff.quit': ['x']`` to rebind ``quit`` inside the file diff viewer only,
leaving it alone everywhere else. See ``KeyBindings._context_entries``.

Defaults
--------

``_copy_missing_fields`` fills in whole config *fields*, not missing keys inside
one — so a config written before an action existed has no entry for it, and
never will. Each action therefore carries its own default keys, used whenever the
config does not mention the name. For actions that already ship in the
``_config.py`` template the defaults are read straight from it, so the two can
never drift; the new dotted actions declare theirs here.
"""

from dataclasses import dataclass
from typing import Callable, Iterable

from xefm import i18n as _i18n
from xefm.log_manager import getLogger
from xefm.search_options import SEARCH_OPTIONS
from xefm.search_filters import SEARCH_FILTERS


logger = getLogger("Actions")


# --------------------------------------------------------------------------- #
# Contexts
# --------------------------------------------------------------------------- #

#: Actions every surface understands. Inherited by every context below.
COMMON = "common"
#: The main window (the two file panes).
FILER = "filer"
#: The modal text / rich-content viewer.
TEXT_VIEWER = "text_viewer"
#: The modal image viewer.
IMAGE_VIEWER = "image_viewer"
#: The modal two-file diff viewer. Named for what it diffs rather than after
#: its module, so it pairs with ``dir_diff`` — the two are symmetric surfaces
#: and reading ``diff_viewer`` next to ``dir_diff`` never made clear which was
#: which.
FILE_DIFF = "file_diff"
#: The modal recursive directory-diff viewer.
DIR_DIFF = "dir_diff"
#: The incremental-search bar — the footer overlay the file panes and the
#: viewers share (``xefm.isearch_bar.ISearchBar``). A surface like any other
#: while it is up: it is the focus root and every key goes to it first. It is
#: also the one context whose keys compete with *typing*, which is why the bar
#: resolves a key here only after the text field has had its say, and runs only
#: the actions it owns — see ``ISearchBar.handle_event``.
ISEARCH = "isearch"
#: The modal searchable-list picker (``xefm.filter_list_dialog``) behind
#: Favorites, Drives, History, External Programs and the ';' Filter prompt. Its
#: keys compete with typing for the same reason ``isearch``'s do — the query
#: field holds focus and every printable key belongs to the query — so only
#: modified or non-printable keys can reach an action here.
FILTER_LIST = "filter_list"
#: The modal live search dialog (``xefm.progressive_search_dialog``) behind
#: ``find_files`` / ``find_in_files``. A third surface whose keys compete with
#: typing, for the
#: same reason ``isearch``'s and ``filter_list``'s do — and the first one to
#: carry live options, which is why it is where the ``options`` key starts.
SEARCH = "search"
#: XeFM's terminal (``xefm.terminal``, #900): the desktop app's stand-in for
#: terminal mode handing over its own terminal. A program in it needs every key
#: it could read, so the terminal takes a key only when the binding is explicit
#: for this context (a ``terminal.*`` action, or a context-qualified
#: ``'terminal.<action>'`` entry), or when an inherited ``common`` binding is a
#: chord no terminal program receives (Command, Ctrl+Shift, Ctrl+Tab).
TERMINAL = "terminal"
#: The AI agent conversation XeFM draws (``xefm.agent_chat_view``, #959): a
#: screen of the window like a terminal's, with a message field that types
#: text. It takes a key the way the terminal does - an ``agent_chat.*``
#: action, a context-qualified ``'agent_chat.<action>'`` entry, or an
#: inherited ``common`` binding on a chord no text field types - with its own
#: names, so its keys can differ from a shell's.
AGENT_CHAT = "agent_chat"

#: Every context a binding or a user action may name, most-specific first.
#: ``common`` is deliberately included: a config may bind (or a future release
#: may allow overriding) an action there.
CONTEXTS = (FILER, TEXT_VIEWER, IMAGE_VIEWER, FILE_DIFF, DIR_DIFF, ISEARCH,
            FILTER_LIST, SEARCH, TERMINAL, AGENT_CHAT, COMMON)

#: The contexts whose keys compete with a text field. Every one of them is
#: subject to the printable-key rule stated on ``isearch`` below, and
#: ``xefm.config.printable_text_bindings`` reports a config that breaks it.
TEXT_SURFACES = (ISEARCH, FILTER_LIST, SEARCH)


# --------------------------------------------------------------------------- #
# Action
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Action:
    """One named action within one context.

    ``func`` is the callable for a **user** action (``source == "user"``), loaded
    from a config's ``ACTIONS``. Built-in actions leave it ``None``: their
    behavior is a bound method of the live app or viewer, looked up by name in
    that object's own handler table. What the registry stores for a built-in is
    everything that must be known *without* a running instance — the name, what
    it does, and how it is bound by default.

    ``default_keys`` of ``None`` means "read the AFX keymap table"
    (:mod:`xefm.keymaps.afx`, the common table with AFX's letters), which names
    every built-in action.
    An explicit tuple (including an empty one, for a deliberately unbound
    action) overrides that lookup.
    """

    name: str
    context: str = FILER
    description: str = ""
    default_keys: tuple[str, ...] | None = None
    selection: str = "any"
    func: Callable | None = None
    source: str = "builtin"
    #: Names this action used to have. A config binding an alias still works,
    #: resolving to this action; XeFM says so once at load. Aliases are how a
    #: name can be corrected without breaking the configs that already use it,
    #: so they are permanent — never reuse one for a different action.
    aliases: tuple[str, ...] = ()
    #: What the one-line ``description`` leaves out, in Markdown: what the
    #: action needs, how it treats the selection, what else touches it. Shown
    #: on the command palette's help page (``describe_list_item``); empty where
    #: the one line says it all. The pair is a docstring's two halves — summary
    #: line and body — and a user action's are split from its docstring that
    #: way (see :func:`xefm.user_api._build_action`).
    details: str = ""

    @property
    def is_user(self) -> bool:
        return self.source == "user"

    def resolved_default_keys(self) -> tuple[str, ...]:
        """The keys this action is bound to when the config never mentions it."""
        if self.default_keys is not None:
            return self.default_keys
        keys, _selection = _template_binding(self.name)
        return keys

    def resolved_selection(self) -> str:
        """The selection requirement ('any' / 'required' / 'none') for this
        action's default binding."""
        if self.default_keys is not None:
            return self.selection
        _keys, selection = _template_binding(self.name)
        return selection or self.selection


# --------------------------------------------------------------------------- #
# Built-in defaults
# --------------------------------------------------------------------------- #

_template_cache: dict[str, tuple[tuple[str, ...], str]] | None = None


def _template_bindings() -> dict[str, tuple[tuple[str, ...], str]]:
    """``{name: (keys, selection)}`` from the AFX keymap table
    (:mod:`xefm.keymaps.afx`) — what an action is bound to when the table in
    force never mentions it. Every preset's table starts from the common table
    (:mod:`xefm.keymaps.common`), which names every action this one does, so
    only an action no table names reaches this.

    Read lazily and cached: importing the table at module import would drag
    the backend-detection stack into every consumer of this module, and tests
    import the registry standalone.
    """
    global _template_cache
    if _template_cache is not None:
        return _template_cache
    table: dict[str, tuple[tuple[str, ...], str]] = {}
    try:
        from xefm import keymap_presets
        raw = keymap_presets.table(keymap_presets.AFX)
        for name, binding in raw.items():
            if isinstance(binding, dict):
                keys = tuple(binding.get("keys") or ())
                selection = binding.get("selection", "any")
            elif isinstance(binding, (list, tuple)):
                keys, selection = tuple(binding), "any"
            else:
                continue
            table[name] = (keys, selection)
    except Exception as exc:  # pragma: no cover - a broken template is fatal elsewhere
        logger.error(f"Could not read template key bindings: {exc}")
    _template_cache = table
    return table


def _template_binding(name: str) -> tuple[tuple[str, ...], str]:
    return _template_bindings().get(name, ((), "any"))


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #

class ActionRegistry:
    """Per-context action tables.

    Lookup walks the named context first and then ``common``, so an inherited
    action is visible everywhere while a context keeps the right to define its
    own action of the same name.

    ``generation`` bumps on every mutation. :class:`xefm.config.KeyBindings`
    caches a compiled per-context key table and re-derives it when the number
    changes, which is what makes a config reload — where every ``source ==
    "user"`` entry is dropped and rebuilt — take effect without a restart.
    """

    def __init__(self) -> None:
        self._tables: dict[str, dict[str, Action]] = {}
        #: Built-ins a user action has shadowed, kept so ``invoke()`` can still
        #: reach them and so dropping the user entry restores them.
        self._overridden: dict[str, dict[str, Action]] = {}
        #: ``{context: {old_name: current_name}}``, rebuilt on demand.
        self._aliases: dict[str, dict[str, str]] = {}
        self._alias_generation: int | None = None
        self.generation = 0

    # --- mutation ---------------------------------------------------------- #

    def register(self, action: Action, *, override: bool = False) -> bool:
        """Add ``action`` to its context. Returns whether it was accepted.

        A name already taken *in the same context* is refused unless ``override``
        is set — the guard that stops a user action from silently shadowing a
        built-in. Overriding does not discard the built-in: it is kept aside so
        ``ActionContext.invoke()`` can still reach it, which is what makes
        before/after decoration of a built-in possible.
        """
        table = self._tables.setdefault(action.context, {})
        existing = table.get(action.name)
        if existing is not None and not override:
            return False
        if existing is not None and existing.source == "builtin":
            self._overridden.setdefault(action.context, {})[action.name] = existing
        table[action.name] = action
        self.generation += 1
        return True

    def register_many(self, actions: Iterable[Action]) -> None:
        for action in actions:
            self.register(action)

    def unregister_source(self, source: str) -> int:
        """Drop every action with the given ``source`` (``"user"`` on reload) and
        restore any built-in they had overridden. Returns how many were removed."""
        removed = 0
        for context, table in self._tables.items():
            for name in [n for n, a in table.items() if a.source == source]:
                del table[name]
                removed += 1
                shadowed = self._overridden.get(context, {}).pop(name, None)
                if shadowed is not None:
                    table[name] = shadowed
        if removed:
            self.generation += 1
        return removed

    # --- lookup ------------------------------------------------------------ #

    def resolve(self, context: str, name: str) -> Action | None:
        """The action ``name`` means in ``context`` — its own table first, then
        ``common``. ``None`` when the context does not understand the name."""
        action = self._tables.get(context, {}).get(name)
        if action is not None:
            return action
        if context != COMMON:
            return self._tables.get(COMMON, {}).get(name)
        return None

    def builtin(self, context: str, name: str) -> Action | None:
        """The built-in ``name`` in ``context``, even when a user action has
        overridden it — what ``ActionContext.invoke()`` falls back to."""
        shadowed = self._overridden.get(context, {}).get(name)
        if shadowed is not None:
            return shadowed
        action = self.resolve(context, name)
        if action is not None and not action.is_user:
            return action
        if context != COMMON:
            return self._overridden.get(COMMON, {}).get(name)
        return None

    def _alias_table(self, context: str) -> dict[str, str]:
        """``{old_name: current_name}`` for one context, its own actions before
        the inherited ``common`` ones."""
        if self._alias_generation != self.generation:
            self._aliases.clear()
            self._alias_generation = self.generation
        table = self._aliases.get(context)
        if table is None:
            table = {}
            for action in self.actions(context):
                for alias in action.aliases:
                    table.setdefault(alias, action.name)
            self._aliases[context] = table
        return table

    def canonical(self, context: str, name: str) -> str | None:
        """The action ``name`` refers to in ``context``: itself when it is a
        current name, the current name when it is an alias, ``None`` when the
        context does not understand it at all.

        A current name always wins — a config carrying both an old and a new
        name for the same action gets the new one, not whichever it listed
        first."""
        if self.resolve(context, name) is not None:
            return name
        return self._alias_table(context).get(name)

    def aliases_in(self, context: str) -> dict[str, str]:
        """Every ``{old_name: current_name}`` pair this context understands."""
        return dict(self._alias_table(context))

    def actions(self, context: str) -> list[Action]:
        """Every action ``context`` understands, its own before the inherited
        ``common`` ones, each in registration order."""
        own = list(self._tables.get(context, {}).values())
        if context == COMMON:
            return own
        inherited = [a for a in self._tables.get(COMMON, {}).values()
                     if a.name not in self._tables.get(context, {})]
        return own + inherited

    def names(self, context: str) -> list[str]:
        return [a.name for a in self.actions(context)]

    def user_actions(self, context: str | None = None) -> list[Action]:
        contexts = [context] if context else list(self._tables)
        return [a for c in contexts
                for a in self._tables.get(c, {}).values() if a.is_user]

    def has_context(self, context: str) -> bool:
        return context in self._tables

    def contexts(self) -> list[str]:
        """Every context with an action table, ``common`` included."""
        return list(self._tables)


def _new_registry() -> ActionRegistry:
    """A registry holding only the built-in actions — the process-wide one
    below, and a clean slate for tests that need their own."""
    registry = ActionRegistry()
    registry.register_many(_BUILTIN_ACTIONS)
    return registry


# --------------------------------------------------------------------------- #
# Built-in action tables
# --------------------------------------------------------------------------- #
#
# Order matters: it is the order two actions of the same context are tried in
# when a key matches both, and the order the generated help lists them. Actions
# whose ``default_keys`` are omitted read them from the AFX keymap table.

#: The built-in actions' one-line descriptions, in English: ``[action]`` of the
#: core's ``en.toml``, keyed by :func:`xefm.i18n.action_id` (#882). The screen
#: shows them in the user's language; this English is what the CLI, xefmctl and
#: ``ctx.actions()`` report.
_DESCRIPTIONS: dict[str, str] = _i18n.read_source(_i18n.CORE_LOCALES).get("action", {})


def _a(name, context, **kw) -> Action:
    if context in (FILER, COMMON):
        kw.setdefault("details", _DETAILS.get(name, ""))
    description = _DESCRIPTIONS.get(_i18n.action_id(name, context), "")
    if not description:
        logger.warning(f"No description for the built-in action {name!r} "
                       f"({context}) in en.toml")
    return Action(name=name, context=context, description=description, **kw)


# The command palette's help page for the file list's actions (``Action.details``):
# ``[details]`` of the core's ``en.toml``, keyed by the action's name (#882) - a
# language may leave an entry out, and the page then shows the English. Kept apart
# rather than inline so the tables below stay readable as the list
# of what each surface can do. Only actions with more to say than their
# one-line description have an entry; the page shows the description, the keys
# and the selection requirement on its own. Read for the ``filer`` and
# ``common`` contexts only: ``copy_files`` in ``dir_diff`` is the same name
# doing a different thing.
#
# Written for the person running the action — what it acts on, where the
# result goes, what it refuses — never how it is built.
_DETAILS: dict[str, str] = _i18n.read_source(_i18n.CORE_LOCALES).get("details", {})


_COMMON_ACTIONS = [
    _a("quit", COMMON),
    # The platform's way to quit (Cmd-Q, Alt-F4, the close button): from
    # anywhere — a dialog or a viewer open too — and asking only while a task
    # runs. ``quit`` always asks, and in a viewer closes the viewer.
    _a("quit_app", COMMON),
    _a("help", COMMON),
    _a("isearch", COMMON,
       aliases=("search",)),
    _a("edit_file", COMMON),
    _a("edit_files", COMMON),
]

_FILER_ACTIONS = [
    # Navigation
    _a("cursor_up", FILER),
    _a("cursor_down", FILER),
    _a("page_up", FILER),
    _a("page_down", FILER),
    # Vim's Ctrl-D / Ctrl-U (#587): half of what the pane shows.
    _a("half_page_up", FILER),
    _a("half_page_down", FILER),
    _a("cursor_top", FILER),
    _a("cursor_bottom", FILER),
    _a("open_item", FILER),
    _a("open_with_os", FILER),
    _a("open_items_with_os", FILER),
    _a("open_with", FILER),
    _a("reveal_in_os", FILER),
    _a("go_parent", FILER),
    _a("go_root", FILER),
    _a("switch_pane", FILER),
    _a("nav_left", FILER),
    _a("nav_right", FILER),
    _a("focus_left", FILER),
    _a("focus_right", FILER),
    # Selection
    _a("toggle_select_down", FILER,
       aliases=("select_file",)),
    _a("toggle_select_up", FILER,
       aliases=("select_file_up",)),
    # vifm's t (#587): mark or unmark, and stay.
    _a("toggle_select_in_place", FILER),
    _a("select_all", FILER),
    _a("unselect_all", FILER),
    _a("toggle_select_files", FILER,
       aliases=("select_all_files",)),
    _a("toggle_select_items", FILER,
       aliases=("select_all_items",)),
    # The keyboard's Shift-click: mark one item, move the cursor, and this fills
    # the span between them. Shift is what other applications spend on a range,
    # and Space is already "select" here, so Shift-Space is the one key both
    # halves of that sentence agree on — which is why it took the key
    # 'toggle_select_up' used to hold (see the File Selection block of
    # _config.py). A POSIX terminal cannot deliver it: it has no room for a
    # modifier on a printable, so Shift-Space arrives there as a plain Space.
    # Deliberate, and documented for rebinding — the desktop app and the Windows
    # console, where the gesture is a convention users already have, are worth
    # more than a key no surface reads as "range".
    _a("select_range", FILER),
    # Vim's n / N (#587): the last incremental search's pattern, again, with
    # the bar closed.
    _a("search_next", FILER),
    _a("search_prev", FILER),
    # #544. ' and " (Shift-') are cfiler's keys for the same thing, next to the
    # filter's ; and : — see the File Selection block of _config.py.
    _a("select_by_pattern", FILER),
    _a("unselect_by_pattern", FILER),
    # Unbound: the Select menu and the palette carry it.
    _a("select_same_extension", FILER, default_keys=()),
    _a("cursor_next_selected", FILER),
    _a("cursor_prev_selected", FILER),
    # Clipboard
    _a("copy_names", FILER),
    _a("copy_paths", FILER),
    # File operations
    _a("copy_files", FILER),
    _a("move_files", FILER),
    _a("copy_files_to", FILER),
    _a("move_files_to", FILER),
    _a("duplicate_files", FILER,
       default_keys=()),
    _a("delete_files", FILER),
    _a("delete_permanently", FILER),
    _a("rename", FILER,
       aliases=("rename_file",)),
    _a("rename_in_editor", FILER),
    _a("create_file", FILER),
    _a("create_from_template", FILER),
    _a("create_directory", FILER),
    # Viewing
    _a("view_file", FILER),
    _a("view_files", FILER),
    _a("file_details", FILER),
    _a("show_file_users", FILER),
    _a("diff_files", FILER),
    _a("diff_directories", FILER),
    # Archives
    _a("create_archive", FILER),
    _a("extract_archive", FILER),
    # Search and filter
    _a("find_files", FILER,
       aliases=("search_dialog",)),
    _a("find_in_files", FILER,
       aliases=("search_content",)),
    _a("filter", FILER),
    _a("clear_filter", FILER),
    # Sorting
    _a("sort", FILER,
       aliases=("sort_menu",)),
    _a("quick_sort_name", FILER),
    _a("quick_sort_ext", FILER),
    _a("quick_sort_size", FILER),
    _a("quick_sort_date", FILER),
    # Directory navigation
    _a("favorites", FILER),
    _a("add_favorite", FILER),
    # The right-click menus from the keyboard, cfiler's pair: the item's, and
    # the directory's.
    _a("context_menu", FILER),
    _a("context_menu_dir", FILER),
    _a("jump_to_path", FILER),
    _a("history", FILER),
    _a("go_back", FILER),
    _a("go_forward", FILER),
    _a("drives", FILER,
       aliases=("drives_dialog",)),
    _a("connect_server", FILER,
       aliases=("connect_to_server",)),
    # Every file below the directory as one list (#547). Shift-B rather than
    # Ctrl-B, which is tmux's prefix and would never reach XeFM inside it.
    _a("flat_view", FILER),
    # A list of paths in place of a directory (Go > Open List), "open" as
    # open_item opens an archive: the pane shows something else, and
    # go_parent leaves it. Unbound. Not "paste" -- nothing is written, and a
    # paste-like key is what #342's paste will want.
    _a("open_list_from_clipboard", FILER, default_keys=()),
    _a("open_list_from_command", FILER, default_keys=()),
    _a("open_list_from_file", FILER,
       default_keys=()),
    # The OS search index (#579): Spotlight on macOS, Windows Search on Windows.
    _a("index_search", FILER),
    _a("find_by_tag", FILER),
    # The file clipboard (#577): copy / cut now, paste wherever you go next.
    # Letters (Y, Shift-Y, G) as well as chords, so it is an expert path too.
    _a("clipboard_copy", FILER),
    _a("clipboard_cut", FILER),
    _a("clipboard_paste", FILER),
    _a("clipboard_clear", FILER, default_keys=()),
    _a("clipboard_show", FILER, default_keys=()),
    # Quick view (#569): the other pane previews the cursor item.
    _a("quick_view", FILER),
    # Background tasks (#567). Ctrl-G: a plain Ctrl+letter every terminal
    # sends and nothing else uses. "jobs" until the UI said "task" throughout
    # (#1155).
    _a("tasks", FILER, aliases=("jobs",)),
    # Similar-file scans (#571), run by similar-files as their own process.
    # Unbound: the Tools menu and the palette reach them.
    _a("find_similar", FILER,
       default_keys=()),
    _a("similar_scans", FILER,
       default_keys=()),
    # Folder tabs (#563), per pane. All on keys a terminal delivers: Ctrl-TAB
    # never arrives there, so next/previous are Ctrl-PAGE_DOWN / Ctrl-PAGE_UP.
    _a("new_tab", FILER),
    _a("open_in_new_tab", FILER),
    _a("close_tab", FILER),
    _a("next_tab", FILER),
    _a("prev_tab", FILER),
    _a("move_tab_left", FILER),
    _a("move_tab_right", FILER),
    # Panes
    _a("sync_current_to_other", FILER),
    _a("sync_other_to_current", FILER),
    _a("compare_selection", FILER),
    _a("adjust_pane_left", FILER),
    _a("adjust_pane_right", FILER),
    _a("reset_pane_boundary", FILER),
    # Log pane
    _a("adjust_log_up", FILER),
    _a("adjust_log_down", FILER),
    _a("reset_log_height", FILER),
    _a("scroll_log_up", FILER),
    _a("scroll_log_down", FILER),
    _a("scroll_log_page_up", FILER),
    _a("scroll_log_page_down", FILER),
    # Both reach into the log without needing focus, exactly as the seven above
    # do — see XeFMApp.copy_log_selection. The selection one carries the copy
    # chord it has always answered (Cmd-C / Ctrl-C, issue #360); the whole-log
    # one ships unbound and is reached from the Edit menu.
    _a("copy_log_selection", FILER),
    _a("copy_log_all", FILER),
    # Appearance
    _a("toggle_hidden", FILER),
    _a("toggle_color_scheme", COMMON),
    _a("increase_font_size", COMMON),
    _a("decrease_font_size", COMMON),
    _a("reset_font_size", COMMON),
    _a("choose_layout", FILER, default_keys=()),
    _a("choose_extras", FILER,
       default_keys=()),
    _a("resolve_attribute", FILER,
       default_keys=()),
    _a("redraw", FILER),
    _a("reread", FILER, default_keys=()),
    _a("menu", FILER),
    # Every action of the file list, searchable and runnable — the long tail
    # the menu bar deliberately leaves out (discussion #550).
    # Common since #900: the palette opens over a viewer or the terminal too,
    # offering that surface's actions first.
    _a("command_palette", COMMON),
    _a("choose_keymap", COMMON),
    _a("setup_gamepad", COMMON),
    # External programs and configuration
    _a("programs", FILER),
    _a("subshell", FILER),
    _a("new_shell", FILER),
    _a("screens", COMMON),
    _a("switch_screen", COMMON),
    _a("next_screen", COMMON),
    _a("prev_screen", COMMON),
    _a("move_screen_left", COMMON),
    _a("move_screen_right", COMMON),
    _a("agent", FILER),
    _a("new_agent", FILER),
    _a("resume_agent", COMMON),
    _a("ask_agent", FILER),
    _a("edit_config", COMMON),
    _a("reload_config", COMMON),
    _a("install_extension", FILER),
    _a("extensions", FILER),
    _a("check_extension_updates", FILER),
    _a("sync_python_packages", FILER),
    # Help
    _a("open_documentation", FILER),
    _a("release_notes", FILER),
    _a("report_issue", FILER),
    _a("check_for_updates", FILER),
    _a("about", FILER),
    _a("swap_displays", FILER),
    # SSH: a session to a host in ~/.ssh/config, and the public key a
    # server asks for (Tools menu). Unbound.
    _a("ssh_session", FILER),
    _a("show_ssh_key", FILER),
]

_TEXT_VIEWER_ACTIONS = [
    # Unqualified on purpose. These name *capabilities*, not this viewer's use
    # of them: the diff viewer already reads through the same decoder and could
    # grow the encoding picker, and a renderer with its own wrap already takes
    # the wrap binding here. Registering one of them in a second context later
    # is then a no-op for every existing config — same name, another handler,
    # the way ``copy_files`` already works in both ``filer`` and ``dir_diff``.
    # Qualifying them would have spent the very names that makes possible.
    _a("toggle_wrap", TEXT_VIEWER),
    _a("toggle_view_mode", TEXT_VIEWER),
    _a("change_encoding", TEXT_VIEWER),
    # XeFM's terminal (#900)
    _a("terminal.close", TERMINAL),
    _a("terminal.screens", TERMINAL),
    _a("terminal.switch_screen", TERMINAL),
    _a("terminal.new", TERMINAL),
    # The AI agent conversation XeFM draws (#959): the same moves as the
    # terminal's, under its own names.
    _a("agent_chat.close", AGENT_CHAT),
    _a("agent_chat.screens", AGENT_CHAT),
    _a("agent_chat.switch_screen", AGENT_CHAT),
    _a("agent_chat.new", AGENT_CHAT),
    _a("text_viewer.scroll_up", TEXT_VIEWER,
       default_keys=("UP",)),
    _a("text_viewer.scroll_down", TEXT_VIEWER,
       default_keys=("DOWN",)),
    _a("text_viewer.page_up", TEXT_VIEWER,
       default_keys=("PAGE_UP",)),
    _a("text_viewer.page_down", TEXT_VIEWER,
       default_keys=("PAGE_DOWN",)),
    _a("text_viewer.scroll_top", TEXT_VIEWER,
       default_keys=("HOME",)),
    _a("text_viewer.scroll_bottom", TEXT_VIEWER,
       default_keys=("END",)),
    _a("text_viewer.scroll_left", TEXT_VIEWER,
       default_keys=("LEFT",)),
    _a("text_viewer.scroll_right", TEXT_VIEWER,
       default_keys=("RIGHT",)),
    # Qualified, unlike the file list's 'search_next': the Vim style's 'n' is
    # that one, and the diff viewer's 'n' jumps blocks. Unbound by default;
    # the Orthodox and OS native presets give them their viewers' keys (#737).
    _a("text_viewer.search_next", TEXT_VIEWER, default_keys=()),
    _a("text_viewer.search_prev", TEXT_VIEWER, default_keys=()),
]

_IMAGE_VIEWER_ACTIONS = [
    # 'pan_*', not 'scroll_*': these move the viewport over a zoomed image,
    # which the code (``_pan_by``) and the help have always called panning.
    _a("image_viewer.zoom_in", IMAGE_VIEWER,
       aliases=("image_zoom_in",)),
    _a("image_viewer.zoom_out", IMAGE_VIEWER,
       aliases=("image_zoom_out",)),
    _a("image_viewer.zoom_reset", IMAGE_VIEWER,
       aliases=("image_zoom_reset",)),
    _a("image_viewer.next", IMAGE_VIEWER,
       aliases=("image_next",)),
    _a("image_viewer.prev", IMAGE_VIEWER,
       aliases=("image_prev",)),
    _a("image_viewer.pan_up", IMAGE_VIEWER,
       aliases=("image_scroll_up",)),
    _a("image_viewer.pan_down", IMAGE_VIEWER,
       aliases=("image_scroll_down",)),
    _a("image_viewer.pan_left", IMAGE_VIEWER,
       aliases=("image_scroll_left",)),
    _a("image_viewer.pan_right", IMAGE_VIEWER,
       aliases=("image_scroll_right",)),
    _a("image_viewer.first", IMAGE_VIEWER,
       default_keys=("HOME",)),
    _a("image_viewer.last", IMAGE_VIEWER,
       default_keys=("END",)),
]

_FILE_DIFF_ACTIONS = [
    _a("file_diff.next_block", FILE_DIFF,
       default_keys=("n",)),
    # 'Shift-N', not 'N': a bare letter token means the unshifted key (see
    # KeyBindings._parse_key_expression), so 'N' would be the same binding as
    # 'n'. The shifted form is what the raw ``event.char == "N"`` test this
    # replaced actually matched.
    _a("file_diff.prev_block", FILE_DIFF,
       default_keys=("Shift-N",)),
    _a("file_diff.scroll_up", FILE_DIFF,
       default_keys=("UP",)),
    _a("file_diff.scroll_down", FILE_DIFF,
       default_keys=("DOWN",)),
    _a("file_diff.page_up", FILE_DIFF,
       default_keys=("PAGE_UP",)),
    _a("file_diff.page_down", FILE_DIFF,
       default_keys=("PAGE_DOWN",)),
    _a("file_diff.scroll_top", FILE_DIFF,
       default_keys=("HOME",)),
    _a("file_diff.scroll_bottom", FILE_DIFF,
       default_keys=("END",)),
    _a("file_diff.scroll_left", FILE_DIFF,
       default_keys=("LEFT",)),
    _a("file_diff.scroll_right", FILE_DIFF,
       default_keys=("RIGHT",)),
    _a("file_diff.search_next", FILE_DIFF, default_keys=()),
    _a("file_diff.search_prev", FILE_DIFF, default_keys=()),
]

_DIR_DIFF_ACTIONS = [
    # The file operations the directory-diff viewer runs on the focused node.
    # Registered here under the same names the file list uses, so one rebind of
    # 'copy_files' moves both. The focused node stands in for a selection, hence
    # the 'required' bindings still firing.
    _a("copy_files", DIR_DIFF),
    _a("move_files", DIR_DIFF),
    _a("delete_files", DIR_DIFF),
    _a("view_file", DIR_DIFF),
    _a("dir_diff.cursor_up", DIR_DIFF,
       default_keys=("UP",)),
    _a("dir_diff.cursor_down", DIR_DIFF,
       default_keys=("DOWN",)),
    _a("dir_diff.page_up", DIR_DIFF,
       default_keys=("PAGE_UP",)),
    _a("dir_diff.page_down", DIR_DIFF,
       default_keys=("PAGE_DOWN",)),
    _a("dir_diff.cursor_top", DIR_DIFF,
       default_keys=("HOME",)),
    _a("dir_diff.cursor_bottom", DIR_DIFF,
       default_keys=("END",)),
    _a("dir_diff.expand", DIR_DIFF,
       default_keys=("RIGHT",)),
    _a("dir_diff.collapse", DIR_DIFF,
       default_keys=("LEFT",)),
    _a("dir_diff.activate", DIR_DIFF,
       default_keys=("ENTER",)),
    _a("dir_diff.switch_side", DIR_DIFF,
       default_keys=("TAB",)),
    _a("dir_diff.next_change", DIR_DIFF,
       default_keys=("n",)),
    _a("dir_diff.prev_change", DIR_DIFF,
       default_keys=("Shift-N",)),
    _a("dir_diff.rescan", DIR_DIFF,
       default_keys=("r",)),
    _a("dir_diff.split_left", DIR_DIFF,
       default_keys=("[",)),
    _a("dir_diff.split_right", DIR_DIFF,
       default_keys=("]",)),
    # Sync (#560): s opens a plan from the active side and, pressed again,
    # runs it; Space changes one node's action. Not f: that is isearch, which
    # every surface inherits from common.
    _a("dir_diff.sync", DIR_DIFF,
       default_keys=("s",)),
    _a("dir_diff.cycle_sync_action", DIR_DIFF,
       default_keys=("SPACE",)),
    _a("dir_diff.toggle_identical", DIR_DIFF, default_keys=("d",)),
]

_ISEARCH_ACTIONS = [
    # Every key the search bar itself answers. They were fixed in the widget
    # until now — the same gap the viewers had, and closed the same way.
    #
    # Two constraints shape the defaults, and any rebinding of them:
    #
    # 1. A printable key cannot be one. The pattern field takes every glyph
    #    (SPACE included — it is the pattern's token separator, which is exactly
    #    why the file list's SPACE cannot mark a file here, issue #347), so a
    #    binding on one would silently stop that character from being typed.
    #    ``xefm.config.printable_isearch_bindings`` reports any the config has.
    # 2. It has to survive the terminal. Ctrl/Shift+Enter do not reach a TUI
    #    (no kitty keyboard protocol on the VT input path), and macOS has no
    #    Insert key at all, so neither can carry a default.
    #
    # Ctrl+Space satisfies both and says what it does: Space is "select" in the
    # file list, and Ctrl is what turns it into a command on a surface where a
    # bare Space types. It costs a terminal nothing either — it is the NUL byte,
    # decoded since PuiKit 1.7.2.
    #
    # This was Shift+Down, which worked but read as the log pane's scroll keys,
    # since that is what the same chord does in the file list a row away. Marking
    # backwards lost its default in the move (as it did in the file list): a
    # search walks forwards, the action is still registered, and either surface
    # can have one back with a line in KEY_BINDINGS.
    #
    # There is deliberately no range key here, though the file list has one
    # ('select_range', Shift-Space). A range would have to be the *positional*
    # span to be worth anything — its anchor is an item marked before the search
    # began, so it is not a match — and a span of rows the search is not talking
    # about is a promise this surface should not make. 'isearch.accept' (Enter)
    # keeps the cursor on the current match, so the range is one keystroke away
    # in the surface that owns it.
    _a("isearch.next_match", ISEARCH,
       default_keys=("DOWN",)),
    _a("isearch.prev_match", ISEARCH,
       default_keys=("UP",)),
    _a("isearch.toggle_select_down", ISEARCH,
       default_keys=("Ctrl-SPACE",)),
    _a("isearch.toggle_select_up", ISEARCH,
       default_keys=()),
    # Named for what it selects: the file list's own 'select_all' means every
    # *item* in the pane, and the dotted form of a shorter name is how a config
    # scopes that same action to one context — so reusing it here would read as
    # "select_all, but in the search bar", which is not what this does.
    #
    # Ctrl-A, not Cmd-A: XeFM's own convention is Ctrl for its actions, and a
    # Command chord only where the desktop platform owns the gesture outright
    # (opening a file, copying text).
    # It costs the pattern field its select-all-text chord on Windows and in the
    # terminal — a one-line field, where Esc and retyping is the shorter move —
    # and leaves Cmd-A doing exactly that on macOS.
    _a("isearch.select_matches", ISEARCH,
       default_keys=("Ctrl-A",)),
    _a("isearch.accept", ISEARCH,
       default_keys=("ENTER",)),
    _a("isearch.cancel", ISEARCH,
       default_keys=("ESCAPE",)),
]

_FILTER_LIST_ACTIONS = [
    # Named for the operation, not for the dialog that first offers it: "drop the
    # highlighted row from the list in front of you" is something other surfaces
    # will want, and the registry keeps a separate table per context — so this
    # exact name can be registered again elsewhere, each context carrying its own
    # default key while a config can still rebind them all at once by naming it
    # unqualified.
    #
    # Deliberately not "delete_*": in the file list that word means erasing files
    # from disk (``delete_files``), and a name in KEY_BINDINGS must not leave a
    # reader guessing which of the two they are binding. Nothing here touches the
    # filesystem — only the remembered list.
    _a("remove_list_item", FILTER_LIST,
       default_keys=("Shift-DELETE",)),
    # "Tell me about the highlighted entry" — a different question from
    # ``help`` ("which keys does this screen answer to"), so a name of its own
    # rather than an overload, which would also blur what rebinding ``help``
    # means. Named for the operation like the action above, for the same
    # reason. F1 is free inside the picker: the dialog does not handle
    # ``help``, and it claims this key by action, ahead of the query field.
    # Offered only by a picker that can describe its rows (``to_help``).
    _a("describe_list_item", FILTER_LIST,
       default_keys=("F1",)),
    # Named for the operation like the two above. F2 is the rename key of
    # Windows Explorer and of most file managers, and a terminal sends it.
    # Offered only by a picker whose rows can be renamed (Screens, #1019).
    _a("rename_list_item", FILTER_LIST,
       default_keys=("F2",)),
]

_SEARCH_ACTIONS = [
    # The one key that opens a surface's live options, and the reason there is
    # only one: see xefm/options.py. Named unqualified on purpose — the same
    # rationale as 'remove_list_item' above. "Open the options for the thing in
    # front of you" is an operation other surfaces will grow (the diff viewers
    # want it next), the registry keeps a table per context, so this exact name
    # can be registered again elsewhere with its own default while a config
    # naming it unqualified rebinds every one of them at once.
    #
    # Ctrl-O, and the same two constraints that shaped the isearch defaults:
    #
    # 1. Not a printable key -- the query field takes every glyph first.
    # 2. It has to survive the terminal, which rules out more than it looks
    #    like. Alt is out: macOS keyboards spend Option on glyphs and IME, and
    #    an Alt chord the VT input path does not recognize arrives as ESCAPE,
    #    which would *close the dialog* instead of opening its options.
    #    Ctrl-comma (the desktop preferences chord) cannot be encoded by a
    #    terminal at all, and on macOS Command-comma means the application's
    #    settings -- a different promise from this one. Ctrl+letter is what is
    #    left, and it arrives identically on all four backends.
    #
    # F10 already opens the menu bar, so F9 rides along as the second binding:
    # on a keyboard where it is a plain function key it reads as "the options
    # next to the menu", and where it is not (macOS ships F-keys as media keys)
    # Ctrl-O is the one that works.
    _a("options", SEARCH,
       default_keys=("Ctrl-O", "F9")),
] + [
    # One unbound action per declared option, so the default keymap stays a
    # single chord while a config can still put a direct key on the option it
    # changes hourly ('search.toggle_case': ['Ctrl-A']). Generated from the
    # declarations rather than written out, because a hand-written list would be
    # the one place that silently fell behind when an option is added.
    _a(f"toggle_{option.name}", SEARCH,
       default_keys=())
    for option in SEARCH_OPTIONS + SEARCH_FILTERS
]

_BUILTIN_ACTIONS = (_COMMON_ACTIONS + _FILER_ACTIONS + _TEXT_VIEWER_ACTIONS
                    + _IMAGE_VIEWER_ACTIONS + _FILE_DIFF_ACTIONS
                    + _DIR_DIFF_ACTIONS + _ISEARCH_ACTIONS
                    + _FILTER_LIST_ACTIONS + _SEARCH_ACTIONS)


#: The process-wide registry. Built-ins populate it at import; user actions are
#: loaded onto it from the config (see :func:`xefm.user_api.load_user_entries`)
#: and dropped again on every reload.
registry = _new_registry()
