#!/usr/bin/env python3
"""
XeFM in-process customization API.

``~/.xefm/config.py`` is an executed Python module, so it can already hold real
logic. This module is the step that makes it a scripting surface: a config may
define plain functions and bind them to keys (``ACTIONS``) or to moments in the
app's life (``EVENT_HOOKS``), and those functions are handed a small, stable
object through which they read and manipulate the panes.

    def select_docs(ctx):
        ctx.pane.select(lambda entry: entry.name.endswith(".docx"))

    class Config:
        ACTIONS = {"select-docs": select_docs}
        KEY_BINDINGS = {"select-docs": ["U"], ...}

It may also define what the panes *show*: ``SORT_KEYS`` and ``FILTERS`` are
functions over one entry, ``IMAGE_DECODERS`` is how a picture in a format XeFM
does not read becomes one it does, and ``PATH_SCHEMES`` is a browsable location
that is not a directory at all — a class, named by its scheme, that XeFM then
treats as a place. ``LEXERS`` names the Pygments lexer that colors a file in
the text viewer (:mod:`xefm.lexer_registry`).

An action can also be put in a menu — the File menu, a row's context menu —
with ``MENU_ITEMS``, keyed by the action's name:

    class Config:
        MENU_ITEMS = {"select-docs": {"menus": ["context"], "label": "Select Documents"}}

    class Config:
        IMAGE_DECODERS = {".dcm": open_dicom}
        PATH_SCHEMES = {"reg": RegistryPathImpl}
        LEXERS = {"*.dcl": DclLexer, "*.mnl": "newlisp"}

The class to inherit is :class:`xefm.path_base.ReadOnlyPathImpl`, never
:class:`~xefm.path.PathImpl`: the intermediate class is where a method added to
the storage interface later arrives carrying a default, so a config written
against today's XeFM keeps loading. See ``doc/VIRTUAL_FOLDERS_FEATURE.md``.

The public names
----------------

**What an extension or a config may use is exactly** ``__all__`` **below** —
``xefm ext check`` refuses any other name taken from this module, and
``help(xefm.user_api)`` lists only these. Everything else here (the loader,
the registries, ``run_guarded``, the names imported from elsewhere such as
``Path``) is XeFM's own and moves without notice, however public it looks.
On the objects, the same line runs through the leading underscore:
``ctx.pane`` is the API, ``ctx._app`` is not.

Stable and Preview
------------------

``API_VERSION`` is ``1``: what is not Preview is stable, and a breaking change
to it bumps the number. Stable today are the ``ACTIONS``, ``SORT_KEYS`` and
``FILTERS`` tables, :class:`EntryInfo`, :class:`PaneApi` and the core of
:class:`ActionContext` — the panes, ``invoke``, ``run_program``, ``message``,
``action_names``. Additions to them do not bump it.

Everything else is Preview, marked one API at a time (:mod:`xefm.preview`):
``open_list``, the prompts (``input`` / ``choose`` / ``confirm`` — whether
the callback shape is livable is not settled), ``run_task`` and its job and
outcome, ``show_markdown`` / ``copy_text`` and the Markdown helpers,
``actions()`` and :class:`ActionInfo`, the searches beyond the stable
core and what ``xefmctl`` mirrors (``index_search``, ``entries``,
``find_similar``, ``path_schemes``, tags, attributes, ``rename``,
``pane.pick``) with :class:`SchemeInfo`, :class:`TagInfo` and
:class:`AttributeInfo`,
``extension()``, ``EVENT_HOOKS`` and :class:`HookEvent`, and the
``IMAGE_DECODERS``, ``PATH_SCHEMES``, ``LEXERS`` and ``MENU_ITEMS`` tables.
A config that uses a Preview table gets one line in the log pane saying so at
load time; nothing else gates it.

The firewall
------------

**No PuiKit type, widget or :class:`~xefm.app.XeFMApp` internal appears in any
signature here.** That is the whole point of the module: XeFM's internals stay
free to move as long as the small surface below keeps meaning the same thing.
The pane is reached as :class:`PaneApi` — a model-level view of one file pane —
never as the dict the app actually keeps, and never as the widget that draws it.
Additions to this surface are cheap; removals break configs, so it starts
minimal.

Threading
---------

Actions and hooks run **on the UI thread**, synchronously, while XeFM waits.
Long work belongs in :meth:`ActionContext.run_task`, which runs a function on a
worker thread behind XeFM's progress dialog — Cancel, *Run in background* and
all — and hands its outcome back on the UI thread. The worker touches only the
:class:`TaskHandle` it is given, never ``ctx``. Prompts are the same story from the
other side: the app never blocks on a modal, so :meth:`ActionContext.input`,
:meth:`~ActionContext.choose` and :meth:`~ActionContext.confirm` hand their
answer to a callback rather than returning it.

Failure isolation
-----------------

An exception raised by a user action or hook is caught at the boundary, logged
with its traceback, and dropped — a crashing action never takes the file manager
down with it. A malformed entry in any of the tables above is a validation
warning that skips that entry, never a load failure.
"""

import contextlib
import inspect
import os
import re
import threading
import traceback
from types import MappingProxyType
from typing import Any, Callable, Iterable, Iterator, Mapping, NamedTuple

from xefm import actions as _actions
from xefm import attributes as _attributes
from xefm import filters as _filters
from xefm import image_decoders as _image_decoders
from xefm import layouts as _layouts
from xefm import lexer_registry as _lexers
from xefm import name_key
from xefm import path_schemes as _path_schemes
from xefm import sort_keys as _sort_keys
from xefm.backend_detector import in_terminal as _in_terminal
from xefm.backend_detector import is_desktop_mode
from xefm.external_programs import default_text_diff as _default_text_diff
from xefm.external_programs import default_text_editor as _default_text_editor
from xefm.external_programs import xefm_python, xefm_tool
from xefm.log_manager import getLogger
from xefm.path import Path, PathImpl
from xefm.path_base import UriPathImpl
from xefm.preview import DEPRECATED_APIS as _DEPRECATED_APIS
from xefm.preview import PREVIEW_APIS as _PREVIEW_APIS, preview


#: Whether XeFM draws inside a terminal (:func:`xefm.backend_detector.in_terminal`):
#: the one way of running XeFM tells apart. Readable from config.py.
in_terminal = preview(_in_terminal)
_PREVIEW_APIS.add("xefm.user_api.in_terminal")
#: ``TEXT_EDITOR`` / ``TEXT_DIFF``'s defaults, by what is installed.
default_text_editor = preview(_default_text_editor)
_PREVIEW_APIS.add("xefm.user_api.default_text_editor")
default_text_diff = preview(_default_text_diff)
_PREVIEW_APIS.add("xefm.user_api.default_text_diff")


#: A piece of formatted text and its look — what a ``LAYOUTS`` format may
#: return. Defined beside the layouts that draw it; published here.
Cell = preview(_layouts.Cell)
_PREVIEW_APIS.add("xefm.user_api.Cell")


class _SeededStat(NamedTuple):
    """The two fields :class:`EntryInfo` reads off a ``stat`` result, filled from
    a listing's attribute record instead of a syscall."""

    st_size: int
    st_mtime: float


logger = getLogger("UserAPI")

#: The public API: the only names an extension or a config may take from this
#: module (see *The public names* above). ``xefm ext check`` reads this list.
__all__ = [
    # versioning: what is promised, what is not yet, and what is on its way out
    "API_VERSION", "PREVIEW_APIS", "DEPRECATED_APIS",
    # what an action or a hook is handed
    "ActionContext", "PaneApi", "EntryInfo", "HookEvent",
    # an extension package's own settings, state and files
    "extension",
    # background work
    "TaskHandle", "TaskOutcome",
    # what ctx.copy / ctx.move report per item
    "ItemResult",
    # what ctx.actions(), path_schemes(), tags() and attributes() describe
    "ActionInfo", "SchemeInfo", "TagInfo", "AttributeInfo",
    # what ctx.screens() and ctx.start_terminal_session() hand out
    "Screen", "TerminalSession",
    # building Markdown for ctx.show_markdown
    "md_code_block", "md_escape",
    # what a LAYOUTS format may return
    "Cell",
    # for PROGRAMS and the rest of config.py; also importable, for configs
    # written before they lived here, from xefm.external_programs and
    # xefm.backend_detector — those three names only
    "xefm_tool", "xefm_python", "is_desktop_mode",
    # how XeFM runs, and the defaults that follow from it
    "in_terminal", "default_text_editor", "default_text_diff",
]


#: Bumped only on a breaking change to an API that is not Preview. Each API is
#: Preview on its own (:data:`PREVIEW_APIS`); ``0`` was the version in which
#: every one of them still was, and ``1`` the first with a stable part.
API_VERSION = 1

#: ``PREVIEW_APIS`` — which APIs are Preview — is set at the foot of this
#: module, once every ``@preview`` below has run.

#: The keys each table's dict form accepts — the schema the API snapshot fixes
#: (test/test_api_snapshot.py). A builder reads the ones it uses and ignores a
#: key not listed, except ``MENU_ITEMS``, which refuses one.
TABLE_KEYS: dict[str, tuple[str, ...]] = {
    "ACTIONS": ("func", "context", "description", "override"),
    "SORT_KEYS": ("key", "label", "explain", "hotkey", "override"),
    "FILTERS": ("match", "pattern", "label"),
    "IMAGE_DECODERS": ("open", "label"),
    "PATH_SCHEMES": ("class", "override"),
    "MENU_ITEMS": ("menus", "label", "when"),
    "ATTRIBUTES": ("label", "type", "read", "values", "where", "compute"),
    "LAYOUTS": _layouts.LAYOUT_KEYS,
    "LAYOUT_EXTRAS": _layouts.EXTRA_KEYS,
    # name -> the request, or a table with these keys (Preview, #880).
    "AGENT_PROMPTS": ("prompt", "agent"),
}

#: The menus ``MENU_ITEMS`` can put an action in: the menu bar's File menu, and
#: the context menu of a file-list row.
MENUS = ("file", "context")

#: When a ``MENU_ITEMS`` entry is enabled, mapped to what that means. An item
#: whose condition fails is greyed out, as the built-in items are, not hidden.
MENU_WHEN = {
    "always": "always",
    "entry": "there is an entry under the cursor",
    "selection": "at least one entry is selected",
}

#: The events ``EVENT_HOOKS`` understands, mapped to the extra arguments each
#: passes after ``ctx``. Used for validation messages and for the docs.
EVENTS: dict[str, str] = {
    "startup": "after the app is up, before the first key",
    "quit": "before XeFM shuts down",
    "directory_changed": "a pane moved - event.pane, event.old_path, event.new_path",
    "file_open": "Enter on a file - event.path; return True to claim the open",
}


# --------------------------------------------------------------------------- #
# Entries
# --------------------------------------------------------------------------- #

class EntryInfo:
    """One item in a pane — a file, a directory or a symlink.

    ``path`` is XeFM's :class:`~xefm.path.Path`, which behaves like
    ``pathlib.Path`` and also addresses entries inside archives and on remote
    (S3 / SFTP) storage, so ``entry.path.suffix`` and friends work as expected
    everywhere.

    ``is_dir`` and ``is_link`` come from the listing the pane already read, so
    they cost nothing. ``size`` and ``mtime`` are *not* in that cache — the pane
    only keeps them pre-formatted for display — so they ``stat`` on first access
    and are then remembered. A predicate that only looks at names therefore
    touches the filesystem not at all, which is what keeps
    :meth:`PaneApi.select` cheap over a large directory.

    **``name`` is the name the pane shows, not the bytes on disk.** It is the
    compared name (:mod:`xefm.name_key`): composed, and on a search-results pane
    the whole path below the search root, exactly as the row reads and exactly
    what the built-in sorts order by. Handing over the raw name instead would put
    the bug that module exists to fix inside every config that touched
    ``entry.name`` — a decomposed ``が`` never matching the ``が`` its author
    typed. ``stem`` and ``suffix`` are composed for the same reason.

    ``path`` is the one verbatim thing here, and is what a filesystem call must
    use. On a volume that matches names byte for byte, opening ``entry.name``
    would fail on precisely the entries this distinction exists for.
    """

    __slots__ = ("path", "name", "is_dir", "is_link", "_stat")

    def __init__(self, path, *, is_dir: bool = False, is_link: bool = False,
                 name: str | None = None):
        self.path = path
        #: The listing knows the compared name and passes it; a caller holding
        #: only a path composes the basename, which is the same answer wherever
        #: there is no pane root to be relative to.
        self.name = name or name_key.compare_name(path)
        self.is_dir = is_dir
        self.is_link = is_link
        self._stat: Any = None

    @property
    def is_file(self) -> bool:
        return not self.is_dir

    @property
    def suffix(self) -> str:
        """The extension including its dot, ``''`` when there is none. Composed,
        like :attr:`name` — a predicate comparing it is comparing text."""
        return name_key.nfc(self.path.suffix)

    @property
    def stem(self) -> str:
        """The name without its extension, composed. This is the *file's* own
        stem even on a search-results pane, where :attr:`name` is the whole
        relative path."""
        return name_key.nfc(self.path.stem)

    @classmethod
    def _from_attrs(cls, path, attrs: Mapping[str, Any]):
        """An entry whose ``size`` and ``mtime`` come from a listing's attribute
        record instead of a fresh ``stat``.

        The sort hands user keys these. A key is called once per entry, and the
        whole point of the listing snapshot is that it already read is_dir, size
        and mtime for every one of them — letting a key go back to disk would put
        10,000 round trips on a network mount behind an ordering that needs none.
        An entry the listing could not read reports zeroes rather than retrying,
        the same answer :meth:`_stat_result` gives for a broken symlink."""
        entry = cls(path, is_dir=bool(attrs.get("is_dir")),
                    is_link=bool(attrs.get("is_link")),
                    name=attrs.get("cmp_name"))
        entry._stat = (_SeededStat(int(attrs.get("size") or 0),
                                   float(attrs.get("mtime") or 0.0))
                       if attrs.get("ok") else False)
        return entry

    def _stat_result(self):
        if self._stat is None:
            try:
                self._stat = self.path.stat()
            except Exception:
                # An entry that cannot be stat'ed (a broken symlink, a file that
                # vanished between the listing and now) reports zeroes rather
                # than raising through a user predicate.
                self._stat = False
        return self._stat or None

    @property
    def size(self) -> int:
        st = self._stat_result()
        return int(getattr(st, "st_size", 0) or 0)

    @preview
    def attr(self, name: str):
        """The value of attribute ``name`` (``config.ATTRIBUTES``, or a built-in
        such as ``'tags'`` or ``'size'``) for this entry, as far as XeFM
        already knows it — ``None`` while it is being computed, when it was
        never asked for, or when there is none. Never computes and never waits,
        so it is as cheap in an action on the UI thread as in a sort key.

        ``'name'``, ``'ext'`` and ``'mtime'`` are always known, and so is a
        file's ``'size'``; a folder's is its total once it has been counted."""
        if name in ("name", "ext", "mtime") or (name == "size" and not self.is_dir):
            record = {"cmp_name": self.name, "is_dir": self.is_dir, "ok": True,
                      "size": self.size, "mtime": self.mtime}
            return _attributes.sync_value(name, self.path, record)
        return _attributes.lookup(str(self.path), name)

    @property
    def mtime(self) -> float:
        st = self._stat_result()
        return float(getattr(st, "st_mtime", 0.0) or 0.0)

    def __str__(self) -> str:
        return str(self.path)

    def __repr__(self) -> str:
        kind = "dir" if self.is_dir else "file"
        return f"<EntryInfo {kind} {self.name!r}>"


# --------------------------------------------------------------------------- #
# Panes
# --------------------------------------------------------------------------- #

class PaneApi:
    """One file pane, at the model level.

    Everything here is expressed in entries, paths and indices — never in
    widgets — so a config written against it behaves identically in the terminal
    and in the desktop window.
    """

    def __init__(self, app, pane_name: str):
        self._app = app
        self._name = pane_name

    # --- identity ----------------------------------------------------------- #

    @property
    def _pane(self) -> dict:
        return self._app.pane(self._name)

    @property
    def name(self) -> str:
        """``'left'`` or ``'right'``."""
        return self._name

    @property
    def is_active(self) -> bool:
        """Whether this is the pane the cursor is in."""
        return self._app.pm.active_pane == self._name

    def activate(self) -> None:
        """Move the cursor into this pane. Does nothing if it is already there.

        ``ctx.pane`` and ``ctx.other`` follow on the next read; a ``PaneApi``
        already in hand keeps naming the pane it was made for.
        """
        self._app._activate_pane(self._name)

    def __repr__(self) -> str:
        return f"<PaneApi {self._name} {self.path}>"

    # --- location ----------------------------------------------------------- #

    @property
    def path(self):
        """The directory this pane is showing."""
        return self._pane["path"]

    def cd(self, path, focus_name: str | None = None) -> None:
        """Show ``path`` in this pane, optionally landing the cursor on the entry
        called ``focus_name``.

        The listing runs on a worker thread, exactly as ordinary navigation does,
        so ``pane.entries`` is empty for a moment after this returns — read the
        new listing from a later action rather than from the next line.
        """
        target = path if isinstance(path, Path) else Path(str(path))
        self._app._go_to_dir(self._pane, target, focus_name)

    def refresh(self) -> None:
        """Re-read the directory. Also asynchronous — see :meth:`cd`."""
        self._app._relist(self._pane)

    @preview
    def open_list(self, paths, *, title: str) -> None:
        """Open ``paths`` in this pane as a flat list headed ``title``, in place
        of a directory — the door a search of your own comes through.

        *Open* in the sense ``open_item`` opens an archive: the pane now holds
        something other than a directory, every file operation works on it,
        and ``go_parent`` leaves it. Not *show*, which in XeFM means a dialog.

        ``paths`` are strings, ``Path`` objects or entries, absolute or
        relative to :attr:`path`; URIs (``ssh://…``, ``s3://…``) stand as they
        are, and one list may mix drives, hosts and schemes. Rows are named
        relative to the deepest directory they all share, or by their whole
        path where they share none. Nothing on disk changes: every file operation works on the
        rows, and ``go_parent`` returns to :attr:`path`.

        Which paths exist is found on a worker thread, and the pane changes
        only once that lands — to the ones that do, or not at all if none do,
        with the status line saying how many were left out. Like :meth:`cd`,
        then, :attr:`entries` does not hold the list on the next line.

        Producing ``paths`` is the caller's work, and runs where every action
        runs — on the UI thread (see *Threading* above). A search that takes
        seconds freezes the window for those seconds.
        """
        self._app.open_path_list(self._name, list(paths), title=str(title))

    # --- entries ------------------------------------------------------------ #

    @property
    def entries(self) -> list[EntryInfo]:
        """Every item currently listed, in the pane's own sort order."""
        pane = self._pane
        info = pane.get("file_info") or {}
        out = []
        for entry in pane["files"]:
            meta = info.get(str(entry)) or {}
            out.append(EntryInfo(entry,
                                 is_dir=bool(meta.get("is_dir")),
                                 is_link=bool(meta.get("is_link")),
                                 name=meta.get("cmp_name")))
        return out

    @property
    def cursor(self) -> int:
        """The focused row's index. Assigning clamps to the listing."""
        return self._pane["focused_index"]

    @cursor.setter
    def cursor(self, index: int) -> None:
        pane = self._pane
        last = max(0, len(pane["files"]) - 1)
        pane["focused_index"] = max(0, min(int(index), last))
        self._app.pm.adjust_scroll_for_focus(pane, self._app._display_height())

    @property
    def focused(self) -> EntryInfo | None:
        """The entry under the cursor, or ``None`` in an empty directory."""
        entries = self.entries
        index = self.cursor
        return entries[index] if 0 <= index < len(entries) else None

    # --- selection ---------------------------------------------------------- #

    def selected(self) -> list[EntryInfo]:
        """The selected entries, in listing order. Empty when nothing is
        selected — this never falls back to the focused entry, so a caller can
        tell the two states apart and apply its own rule."""
        chosen = self._pane["selected_files"]
        return [e for e in self.entries if str(e.path) in chosen]

    def select(self, predicate: Callable[[EntryInfo], bool] | None = None) -> int:
        """Add every entry matching ``predicate`` to the selection, leaving what
        was already selected alone. With no predicate, selects everything.
        Returns how many entries were newly selected.

        A predicate that raises is reported once and treated as "no match", so
        one bad entry cannot abort the sweep.
        """
        pane = self._pane
        chosen = pane["selected_files"]
        added = 0
        for entry in self.entries:
            key = str(entry.path)
            if key in chosen:
                continue
            if predicate is None or _match(predicate, entry):
                chosen.add(key)
                added += 1
        return added

    def unselect(self, predicate: Callable[[EntryInfo], bool] | None = None) -> int:
        """Remove every entry matching ``predicate`` from the selection. With no
        predicate, clears the selection. Returns how many were removed."""
        pane = self._pane
        chosen = pane["selected_files"]
        if predicate is None:
            removed = len(chosen)
            chosen.clear()
            return removed
        removed = 0
        for entry in self.entries:
            key = str(entry.path)
            if key in chosen and _match(predicate, entry):
                chosen.discard(key)
                removed += 1
        return removed


    @preview
    def selected_or_focused(self) -> list[EntryInfo]:
        """What an action works on: the selected entries, or the one under the
        cursor when nothing is selected (never the ``..`` row). Empty in an
        empty folder."""
        chosen = self.selected()
        if chosen:
            return chosen
        focused = self.focused
        if focused is None or focused.path.name == "..":
            return []
        return [focused]

    @property
    @preview
    def shows_list(self) -> bool:
        """Whether the pane shows a list - search results, ``open_list``'s
        paths - rather than a folder. Its :attr:`path` then names no folder
        that holds those entries; :attr:`entries` are what it shows."""
        return bool(self._pane.get("virtual"))

    @preview
    def pick(self, *, prompt: str | None = None,
             on_result: Callable[[list[EntryInfo] | None], None]) -> None:
        """Let the user choose items in the panes: this pane becomes the
        active one, ``prompt`` is written to the log pane, and every key works
        as usual (move, select, change folders, switch panes) until **Enter**,
        which hands ``on_result`` the active pane's
        :meth:`selected_or_focused`, or **Esc**, which hands it ``None``.
        Returns at once. One pick at a time: a new one cancels the one still
        open (its ``on_result`` gets ``None``)."""
        callback = _guard("pick callback", on_result, arity=1) or (lambda _r: None)
        self._app._start_pick(self._name, prompt, callback)


def _match(predicate: Callable[[EntryInfo], bool], entry: EntryInfo) -> bool:
    try:
        return bool(predicate(entry))
    except Exception as exc:
        logger.error(f"Selection predicate failed on {entry.name}: {exc}")
        return False


# --------------------------------------------------------------------------- #
# Markdown
# --------------------------------------------------------------------------- #

@preview
def md_code_block(text: str, lang: str = "") -> str:
    """``text`` as a fenced Markdown code block, shown exactly as written.

    The fence is one backtick longer than the longest run of backticks in
    ``text``, and never shorter than three, so no line of ``text`` can close
    the block early — a file name with backticks in it, or text that is itself
    Markdown. ``lang`` names the language for syntax coloring (``"python"``).

    In :meth:`ActionContext.show_markdown` the block gets a Copy button, which
    is how a result meant to be pasted elsewhere is best shown::

        ctx.show_markdown("Compute Hash",
                          "**SHA-256**\\n\\n" + md_code_block("\\n".join(lines)))
    """
    text = str(text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{lang}\n{text}\n{fence}"


#: Characters that mean something to Markdown anywhere in a line.
_MD_INLINE = re.compile(r"([\\`*_{}\[\]()<>!|~])")
#: What makes a line a block — a heading, quote, list item or rule — once the
#: inline characters are escaped: ``#``, ``>``, ``-``, ``+``, ``=``, or a number
#: followed by ``.`` or ``)``, after any indentation.
_MD_LINE_START = re.compile(r"^(\s*)(?:([#>+=-])|(\d+)([.)]))")


@preview
def md_escape(text: str) -> str:
    """``text`` with its Markdown-special characters backslash-escaped, so it
    reads literally in prose: ``md_escape("a_b*.txt")`` shows ``a_b*.txt``,
    not an italic ``b``, and a name that starts ``# `` or ``1.`` stays a
    name rather than becoming a heading or a list. For a file name in a
    sentence; a name in a code block (:func:`md_code_block`) needs no
    escaping, and a URL should not be escaped at all."""
    def line(text: str) -> str:
        text = _MD_INLINE.sub(r"\\\1", text)
        return _MD_LINE_START.sub(
            lambda m: m.group(1) + (f"\\{m.group(2)}" if m.group(2)
                                    else f"{m.group(3)}\\{m.group(4)}"), text)
    return "\n".join(line(part) for part in str(text).split("\n"))


# --------------------------------------------------------------------------- #
# Background tasks
# --------------------------------------------------------------------------- #

@preview
class TaskHandle:
    """The handle a :meth:`ActionContext.run_task` worker is given — the one
    thing it may touch, on its own thread.

    It is small on purpose and grows by addition: report progress, and stop
    when asked to."""

    def __init__(self, task):
        self._task = task

    def progress(self, done: int, total: int, *, detail: str = "") -> None:
        """Say how far the work is: ``done`` of ``total`` units, and ``detail``
        (what it is on now — a file name, say) under the title. Until the first
        call, or while ``total`` is 0, the dialog shows a spinner instead of a
        bar. Cheap enough to call once per item."""
        from xefm.progress_manager import OperationType
        pm = self._task.progress
        total = max(0, int(total))
        op = pm.get_current_operation()
        if op is None:
            pm.start_operation(OperationType.TASK, total)
            op = pm.get_current_operation()
        if total <= 0:
            return
        if op["counting"] or op["total_items"] != total:
            pm.update_operation_total(total)
        pm.update_progress(str(detail), processed_items=max(0, int(done)))

    def item_progress(self, done: int, total: int) -> None:
        """Say how far the work is *inside* the current item, in bytes:
        ``done`` of the item's ``total`` bytes. The dialog adds a second bar
        under the item count, with the sizes (``1.2 GB / 30.0 GB``) — what a
        copy shows for a large file. :meth:`progress` starts the next item
        and clears it. Without a :meth:`progress` call first, the work counts
        as one item (#680)."""
        pm = self._task.progress
        if pm.get_current_operation() is None:
            self.progress(0, 1)
        pm.update_file_byte_progress(max(0, int(done)), max(0, int(total)))

    def checkpoint(self) -> None:
        """Stop here if the user cancelled: raises an exception that unwinds
        the worker, and the outcome says ``"cancelled"``. Call it between
        units of work. Let it propagate — a broad ``except Exception`` around
        it would swallow it (the outcome still says cancelled, but the work
        goes on for nothing)."""
        self._task.checkpoint()

    def cancelled(self) -> bool:
        """Whether the user cancelled — for a worker that would rather wind
        down on its own than be unwound by :meth:`checkpoint`."""
        return self._task.cancelled()


#: The name :class:`TaskHandle` had before XeFM said "task" throughout
#: (#1155) - an extension that names the type in an annotation keeps working.
#: Not in ``__all__``: new code says ``TaskHandle``.
TaskJob = TaskHandle
_PREVIEW_APIS.add("xefm.user_api.TaskJob")


@preview
class TaskOutcome:
    """How a :meth:`ActionContext.run_task` ended, handed to its ``on_done`` —
    and likewise how a :meth:`ActionContext.copy` or ``move`` ended.

    ``status`` is ``"done"`` (``value`` is what the work returned),
    ``"cancelled"`` or ``"failed"`` (``error`` is the exception, whose
    traceback XeFM has already logged)."""

    __slots__ = ("status", "value", "error")

    def __init__(self, status: str, value: Any = None,
                 error: BaseException | None = None):
        self.status = status
        self.value = value
        self.error = error

    @property
    def ok(self) -> bool:
        return self.status == "done"

    def __repr__(self) -> str:
        return f"<TaskOutcome {self.status}>"


@preview
class ItemResult:
    """How one item fared in a file operation started from the API —
    :meth:`ActionContext.copy`, :meth:`~ActionContext.move`,
    :meth:`~ActionContext.trash` or :meth:`~ActionContext.delete` — a list of
    which is the ``value`` of the :class:`TaskOutcome` its ``on_done`` gets.

    ``source`` is the item as given; ``dest`` where it went (or would have),
    always ``None`` for a trash or a delete; ``status`` is ``"done"``,
    ``"skipped"`` (passed over in the conflict dialog, or kept when the offer
    to delete it for good was declined) or ``"failed"``. ``errors`` lists
    ``(name, message)`` for what went wrong under it: a folder can be
    ``"done"`` with a file inside it in ``errors``, and is ``"failed"`` only
    when nothing of it got through. ``permanent`` is True when the item was
    deleted for good rather than moved to the trash."""

    __slots__ = ("source", "dest", "status", "errors", "permanent")

    def __init__(self, source: Path, dest: Path | None, status: str,
                 errors: Iterable[tuple[str, str]] = (), *,
                 permanent: bool = False):
        self.source = source
        self.dest = dest
        self.status = status
        self.errors = list(errors)
        self.permanent = permanent

    @property
    def ok(self) -> bool:
        return self.status == "done"

    def __repr__(self) -> str:
        return f"<ItemResult {self.status} {self.source}>"


@preview
class ActionInfo:
    """One action, as :meth:`ActionContext.actions` describes it.

    ``name`` is what ``invoke()`` takes; ``description`` the one line the
    command palette shows; ``aliases`` the names it used to have, which still
    resolve to it; ``keys`` the keys bound to it in the file list right now —
    the keymap preset's, with ``KEY_BINDINGS`` applied — empty when unbound;
    ``details`` the Markdown that says more than the one line (the command
    palette's help page; for an action of your own, what follows the first
    paragraph of its docstring or ``'description'``), or ""."""

    __slots__ = ("name", "description", "aliases", "keys", "details")

    def __init__(self, name: str, description: str = "",
                 aliases: tuple[str, ...] = (), keys: tuple[str, ...] = (),
                 details: str = ""):
        self.name = name
        self.description = description
        self.aliases = tuple(aliases)
        self.keys = tuple(keys)
        self.details = details

    def __repr__(self) -> str:
        return f"<ActionInfo {self.name}>"


@preview
class SchemeInfo:
    """One kind of place XeFM can open, as :meth:`ActionContext.path_schemes`
    describes it: ``name`` is the URL scheme (``ssh`` for ``ssh://``);
    ``source`` is ``"builtin"``, ``"config"`` (``PATH_SCHEMES``) or
    ``"extension <id>"``."""

    __slots__ = ("name", "source")

    def __init__(self, name: str, source: str = "builtin"):
        self.name = name
        self.source = source

    def __repr__(self) -> str:
        return f"<SchemeInfo {self.name}>"


@preview
class TagInfo:
    """One file tag: its ``name``, and its ``color`` - one of ``"gray"``,
    ``"green"``, ``"purple"``, ``"blue"``, ``"yellow"``, ``"red"``,
    ``"orange"``, or ``None`` - where the storage keeps colors (Finder tags)."""

    __slots__ = ("name", "color")

    def __init__(self, name: str, color: str | None = None):
        self.name = name
        self.color = color

    def __eq__(self, other) -> bool:
        return (isinstance(other, TagInfo) and self.name == other.name
                and self.color == other.color)

    def __hash__(self) -> int:
        return hash((self.name, self.color))

    def __repr__(self) -> str:
        return f"<TagInfo {self.name}{' ' + self.color if self.color else ''}>"


def _tag_info(tag) -> TagInfo:
    from xefm import tags as _tags
    return TagInfo(tag.name, _tags.COLORS.get(tag.color))


@preview
class AttributeInfo:
    """One attribute, as :meth:`ActionContext.attributes` describes it:
    ``name`` is what :meth:`EntryInfo.attr` and
    :meth:`ActionContext.get_attributes` take; ``label`` the column heading;
    ``type`` one of ``text``, ``count``, ``size``, ``time``, ``duration``,
    ``ratio``, ``enum``, ``tags``; ``compute`` ``"sync"`` (known from the
    listing), ``"auto"`` or ``"on_request"``; ``source`` ``"builtin"``,
    ``"config"`` (``ATTRIBUTES``) or ``"file"`` (an ``.xft`` tree)."""

    __slots__ = ("name", "label", "type", "compute", "source")

    def __init__(self, name: str, label: str = "", type: str = "text",
                 compute: str = "auto", source: str = "builtin"):
        self.name = name
        self.label = label
        self.type = type
        self.compute = compute
        self.source = source

    def __repr__(self) -> str:
        return f"<AttributeInfo {self.name}>"


# --------------------------------------------------------------------------- #
# Extension packages
# --------------------------------------------------------------------------- #

@preview
def extension(module: str):
    """The extension package that ``module`` belongs to — call it with
    ``__name__``::

        from xefm.user_api import extension

        def compute(ctx):
            state = extension(__name__).state

    It returns a handle with ``id``, ``version``, ``settings`` (the package's
    defaults overlaid with the plain ``config.py`` class named after it, e.g.
    ``ComputeHashConfig``), ``state`` (a key-value store in XeFM's state
    database, safe from any thread), ``data_dir`` (its own directory under
    ``~/.xefm/extension-data/``) and ``tr`` (its translator, over the
    ``locales/<language>.toml`` catalogs beside its manifest, #882)::

        tr = extension(__name__).tr
        ctx.message(tr.message("hash.done", count=len(paths)))
        if ctx.confirm(tr.prompt("hash.overwrite", name=entry.name),
                       title=tr.title("hash.confirm")):
            ...

    ``tr`` has one method per kind of text - ``menu``, ``button``, ``title``,
    ``label``, ``action``, ``message``, ``prompt`` - each taking an ID and the
    values to fill in. ``locales/en.toml`` holds the English of every ID
    (``[message] "hash.done" = "Hashed {count} files"``), another language's
    catalog its translation; the user's ``LANGUAGE`` picks one, English when it
    has none. ``None`` for code that is not in a loaded package — ``config.py``
    itself, or a hand-written module.

    The package is found from the module's own name, not from what is running
    at the moment, so the answer is the same in an action, a prompt's callback,
    a ``run_task`` worker or a sort key — the places a value handed in through
    ``ctx`` could not reach. Nothing is written twice: the id stays in the
    manifest alone."""
    from xefm.extensions import handle_for_module
    return handle_for_module(module)


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #

@preview
class HookEvent:
    """What an ``EVENT_HOOKS`` function is handed after ``ctx``: every hook is
    ``fn(ctx, event)``, whatever the event.

    ``event.name`` is the event's name; the rest is what happened, as
    attributes — ``pane``, ``old_path`` and ``new_path`` for
    ``directory_changed``, ``path`` for ``file_open`` (see ``EVENTS``).

    One object rather than one argument per fact is what lets an event say
    more later: a new fact is a new attribute, and a hook that does not read
    it never notices. A hook written ``fn(ctx, pane, old, new)`` would break
    the day a fifth argument arrived."""

    def __init__(self, name: str, **facts: Any):
        self.name = name
        for key, value in facts.items():
            setattr(self, key, value)

    def __repr__(self) -> str:
        facts = ", ".join(f"{k}={v!r}" for k, v in vars(self).items() if k != "name")
        return f"<HookEvent {self.name}{': ' + facts if facts else ''}>"


def _call_problem(func: Callable, n_args: int, shape: str) -> str | None:
    """Why ``func`` cannot be called with ``n_args`` positional arguments — the
    way XeFM calls the callback documented as ``shape`` — or None. A function
    whose signature cannot be read is given the benefit of the doubt."""
    try:
        inspect.signature(func).bind(*range(n_args))
    except TypeError:
        name = getattr(func, "__name__", repr(func))
        return f"{name} cannot be called as {shape}"
    except ValueError:
        return None
    return None


def _operation_path(item: Any, what: str) -> Path:
    """An item or destination of a file operation as a :class:`Path`: an
    :class:`EntryInfo`'s path, a :class:`Path` as is, a string only when it is
    absolute (a local path or a URI) — a relative one would resolve against
    whatever XeFM's own working directory happens to be."""
    if isinstance(item, EntryInfo):
        return item.path
    if isinstance(item, Path):
        return item
    if isinstance(item, os.PathLike):
        item = os.fspath(item)
    if isinstance(item, str):
        if "://" not in item and not os.path.isabs(item):
            raise ValueError(f"{what}: {item!r} is not an absolute path")
        return Path(item)
    raise ValueError(f"{what}: expected an EntryInfo, a Path or a str, "
                     f"not {type(item).__name__}")


# --------------------------------------------------------------------------- #
# Screens and terminal sessions (#951)
# --------------------------------------------------------------------------- #

@preview
class Screen:
    """What fills the window, and what the screen switcher switches between:
    the file manager (``kind == "files"``) or a terminal session
    (``kind == "terminal"``). A screen keeps what is open on it - a viewer,
    a dialog - while another one is on.

    Both modes have screens; in terminal mode the file manager's is the only
    one (:meth:`ActionContext.screens`). A screen is not a terminal session:
    the session is a process, the screen is what shows it, and a failed
    session keeps its screen after its process is gone
    (:attr:`terminal_session`, :attr:`TerminalSession.screen`).

    Handed out by :meth:`ActionContext.screens` and
    :attr:`ActionContext.current_screen`; compare two with ``==``."""

    __slots__ = ("_app", "_screen")

    def __init__(self, app, screen):
        self._app = app
        self._screen = screen

    @property
    def id(self) -> str:
        """``"files"`` for the file manager; a terminal session's id
        (``"1"``, ``"2"``, ... - what ``XEFM_SESSION`` says in it)
        otherwise. What ``xefmctl screen show`` takes."""
        return self._screen.id

    @property
    def kind(self) -> str:
        """``"files"`` or ``"terminal"``."""
        return self._screen.kind

    @property
    def name(self) -> str:
        """``"File manager"``, or the session's name (``"zsh 2"``)."""
        return self._screen.name

    @property
    def last_shown_at(self) -> float:
        """When it was last on (``time.time()``); when it was made, for one
        never shown."""
        return self._screen.last_shown_at

    @property
    def terminal_session(self) -> "TerminalSession | None":
        """The session it shows; None for the file manager."""
        session = self._screen.session
        return TerminalSession(self._app, session) if session is not None else None

    @property
    def shown(self) -> bool:
        """Whether it is the screen on now."""
        return self._app._screens.current is self._screen

    def show(self) -> None:
        """Bring it on, in place of the one on now (which keeps what is open
        on it). Raises RuntimeError once the screen is gone (its session
        closed), and off the UI thread."""
        ActionContext(self._app)._require_ui_thread("Screen.show")
        if self._app._screens.by_id(self._screen.id) is not self._screen:
            raise RuntimeError(f"Screen.show: screen {self.id!r} is gone")
        self._app._show_screen(self._screen)
        self._app.panel.render()

    def __eq__(self, other) -> bool:
        return isinstance(other, Screen) and other._screen is self._screen

    def __hash__(self) -> int:
        return id(self._screen)

    def __repr__(self) -> str:
        return f"<Screen {self.id} {self.name!r}>"


@preview
class TerminalSession:
    """A program in XeFM's terminal - a shell or a terminal program - started
    by the subshell, a ``{'terminal': True}`` command, the screen switcher or
    :meth:`ActionContext.start_terminal_session`.

    In the desktop app a session runs on a screen of its own
    (:attr:`screen`) and keeps running while another screen is on. In
    terminal mode XeFM hands its terminal over instead, so a session lives
    only while it has it: :meth:`ActionContext.start_terminal_session`
    returns one that has already ended, and :meth:`ActionContext.terminal_sessions`
    holds only AI agent sessions XeFM draws itself (``kind == "agent"``;
    those of an ``AGENTS`` entry with a preset, unless it says
    ``'terminal': True``), which need no terminal and have a screen in both modes.

    Compare two with ``==``."""

    __slots__ = ("_app", "_session")

    def __init__(self, app, session):
        self._app = app
        self._session = session

    @property
    def id(self) -> str:
        """What ``XEFM_SESSION`` says in it; its screen's id."""
        return str(self._session.id)

    @property
    def name(self) -> str:
        """Its name in the switcher (``"zsh"``, ``"zsh 2"``, ``"vim"``)."""
        return self._session.name

    @property
    def kind(self) -> str:
        """``"shell"``, ``"program"`` or ``"agent"``: a shell's ``exit`` ends
        the session whatever its status, a program's failure keeps its last
        screen; an agent session is a conversation XeFM draws (#959)."""
        return self._session.kind

    @property
    def cwd(self) -> str:
        """The directory it started in."""
        return self._session.cwd

    @property
    def directory(self) -> str:
        """Where it is now: the directory its shell last reported (with
        shell integration, at every prompt), else :attr:`cwd`. On another
        machine (a shell over ssh) it reads ``host:/path``."""
        return self._session.directory

    @property
    def state(self) -> str:
        """``"at prompt"``, ``"running a command"`` (both known only from
        shell integration), ``"running"``, ``"exited"`` or ``"exited (N)"``;
        for an agent session ``"starting"``, ``"working"``, ``"asking you"``,
        ``"waiting for you"`` or ``"exited"``."""
        return self._session.state

    @property
    def running(self) -> bool:
        """Whether its program still runs."""
        return self._session.running

    @property
    def started_at(self) -> float:
        """When it was started (``time.time()``)."""
        return self._session.started_at

    @property
    def screen(self) -> Screen | None:
        """Its screen while it has one; None in terminal mode and once it is
        closed."""
        screen = getattr(self._session, "screen", None)
        if screen is None or self._app._screens.by_id(screen.id) is not screen:
            return None
        return Screen(self._app, screen)

    def close(self) -> None:
        """End it: its program is hung up if it still runs - without asking
        - and its screen goes away. ``on_done`` runs as for any end. Does
        nothing once it has ended. Raises RuntimeError off the UI thread."""
        ActionContext(self._app)._require_ui_thread("TerminalSession.close")
        if self._app._sessions.for_view(self._session.view) is self._session:
            self._app._close_session(self._session)
            self._app.panel.render()

    def __eq__(self, other) -> bool:
        return isinstance(other, TerminalSession) and other._session is self._session

    def __hash__(self) -> int:
        return id(self._session)

    def __repr__(self) -> str:
        return f"<TerminalSession {self.id} {self.name!r} {self.state}>"


class _EndedSession:
    """What terminal mode's :meth:`ActionContext.start_terminal_session`
    returns a :class:`TerminalSession` over: the session ran with the
    terminal handed over, and has ended."""

    def __init__(self, kind: str, name: str, cwd: str, code: int | None, started: float):
        self.id = "subshell" if kind == "shell" else "program"
        self.kind = kind
        self.name = name
        self.cwd = cwd
        self.started_at = started
        self.screen = None
        self.view = None
        self._code = code

    @property
    def state(self) -> str:
        return "exited" if self._code in (0, None) else f"exited ({self._code})"

    running = False


# --------------------------------------------------------------------------- #
# Action context
# --------------------------------------------------------------------------- #

class ActionContext:
    """What a user action or event hook is handed when it fires.

    It is created per invocation and is cheap; hold on to one past the call at
    your own risk — the panes it points at keep changing underneath it.
    """

    def __init__(self, app):
        self._app = app
        #: Names currently executing as *user* actions. ``invoke()`` consults it
        #: so that an action which overrides a built-in and then invokes its own
        #: name reaches the built-in rather than recurring into itself.
        self._invoking: set[str] = set()

    # --- panes -------------------------------------------------------------- #

    @property
    def pane(self) -> PaneApi:
        """The active pane — the one the cursor is in."""
        return PaneApi(self._app, self._app.pm.active_pane)

    @property
    def other(self) -> PaneApi:
        """The inactive pane."""
        return PaneApi(self._app, "right" if self._app.pm.active_pane == "left" else "left")

    @property
    def left(self) -> PaneApi:
        return PaneApi(self._app, "left")

    @property
    def right(self) -> PaneApi:
        return PaneApi(self._app, "right")

    # --- running other actions ---------------------------------------------- #

    @preview
    def view(self, path: "EntryInfo | Path | str", *, line: int | None = None) -> None:
        """Open ``path`` in XeFM's built-in viewer - the one ``view_file``
        opens for it (text, image, document) - over whatever is shown, at
        ``line`` (1-based) in a text file. A local path or a URI
        (``ssh://...``, ``archive://...``)."""
        self._require_ui_thread("view")
        target = _operation_path(path, "view")
        if target.is_dir():
            raise ValueError(f"view: {target} is a folder")
        app = self._app
        app._open_viewer(target)
        if line:
            from xefm.screen_strip import top_surface
            panel = app.panel
            top = top_surface(panel)
            scroll = getattr(top, "_scroll_to_line", None)
            if scroll is not None:
                scroll(max(0, int(line) - 1))
                panel.render()

    @preview
    def find_files(self, root: "Path | str", pattern: str, *, case: bool = False,
                   recursive: bool = True, cancel: Any = None):
        """The files below ``root`` whose names match ``pattern``, as
        :class:`Path` objects, found the way ``find_files`` finds them: a glob
        (``*.psd``) or a part of the name, on any storage XeFM can open.
        A file given as ``root`` is itself the one candidate. A generator: it reads as it goes, so run it off the UI thread (from
        :meth:`run_task`). ``cancel``, a ``threading.Event``, stops it."""
        import threading as _threading
        cancel = cancel if cancel is not None else _threading.Event()
        root = root if isinstance(root, Path) else Path(str(root))
        yield from self._app._iter_filename_matches(root, pattern or "*", cancel,
                                                    case=case, recursive=recursive,
                                                    named_root=True)

    @preview
    def find_in_files(self, root: "Path | str", pattern: str, *, case: bool = False,
                      word: bool = False, regex: bool = False, recursive: bool = True,
                      cancel: Any = None):
        """The lines that match ``pattern`` in the files below ``root``, as
        ``{"path": Path, "line": int, "text": str}``, found the way
        ``find_in_files`` finds them, on any storage XeFM can open; a file
        given as ``root`` is searched itself. A generator, like
        :meth:`find_files`. An invalid regular expression
        raises ``re.error`` before anything is read."""
        import threading as _threading
        from xefm import search_options as _search_opts
        compiled = _search_opts.content_regex(pattern, case=case, word=word, regex=regex)
        cancel = cancel if cancel is not None else _threading.Event()
        root = root if isinstance(root, Path) else Path(str(root))
        yield from self._app._iter_content_matches(root, compiled, cancel,
                                                   recursive=recursive,
                                                   named_root=True)

    @preview
    def index_search(self, root: "Path | str", query: str, *, cancel: Any = None):
        """The files under ``root`` the OS index (Spotlight, Windows Search)
        finds for ``query``, as :class:`Path` objects - what
        ``index_search`` finds. A generator, like :meth:`find_files`. Raises
        OSError at once where there is no index to ask (and for a ``root``
        that is not on the local disk)."""
        import threading as _threading
        from xefm import os_index
        why = os_index.unavailable()
        if why:
            from xefm.i18n import english
            raise OSError(english(why))
        if _path_schemes.is_uri(str(root)):
            raise OSError(f"{os_index.engine()} searches local folders, not {root}")
        cancel = cancel if cancel is not None else _threading.Event()
        return self._app._iter_index_matches(str(root), query, cancel, {})

    @preview
    def entries(self, root: "Path | str", *, recursive: bool = False,
                depth: int | None = None, cancel: Any = None):
        """What the folder ``root`` holds, anywhere XeFM can go, as
        :class:`EntryInfo` objects whose ``size`` and ``mtime`` come from the
        listing; with ``recursive``, the folders below too (``depth`` levels
        of them, all when ``None``), without following links. A file given as
        ``root`` is itself the one entry. A generator: run it off the UI
        thread. A ``root`` that is not there raises FileNotFoundError."""
        import threading as _threading
        from xefm import path as _xpath
        from xefm import tree_walk as _tree_walk
        from xefm.path import attrs_via_path
        cancel = cancel if cancel is not None else _threading.Event()
        root = root if isinstance(root, Path) else Path(str(root))

        def parts(p) -> int:
            return len([x for x in str(p).replace("\\", "/").split("/") if x])

        def walk():
            attrs = attrs_via_path(root)
            if not attrs.get("ok"):
                raise FileNotFoundError(f"no such file or directory: {root}")
            if not attrs.get("is_dir"):
                yield EntryInfo._from_attrs(root, attrs)
                return
            if recursive:
                base = parts(root)

                def descend(entry, a):
                    if not a.get("is_dir") or a.get("is_link"):
                        return False
                    return depth is None or parts(entry) - base < depth
                pairs = _tree_walk.walk(root, cancel, descend)
            else:
                pairs = iter(_xpath.listdir_attrs(root))
            for entry, a in pairs:
                if cancel.is_set():
                    return
                yield EntryInfo._from_attrs(entry, dict(a, ok=a.get("ok", True)))
        return walk()

    @preview
    def path_schemes(self) -> list[SchemeInfo]:
        """The kinds of place XeFM can open besides the local disk - the
        built-in ``ssh``, ``s3`` and ``archive``, and every scheme
        ``PATH_SCHEMES`` or an extension adds - as :class:`SchemeInfo`."""
        from xefm import extensions as _ext
        out = []
        for name in _path_schemes.schemes():
            entry = _path_schemes._schemes.get(name) or {}
            source = entry.get("source", "builtin")
            factory = entry.get("factory")
            if factory is not None and source != "builtin":
                package = _ext.package_of(factory)
                source = f"extension {package.id}" if package is not None else "config"
            out.append(SchemeInfo(name, source))
        return out

    # --- tags and attributes ---------------------------------------------------- #

    @preview
    def tags(self) -> list[TagInfo]:
        """The tags XeFM knows - the ones it applied, most recent first, then
        the ones seen on files this session - as :class:`TagInfo`: what the
        tag dialog offers."""
        return [_tag_info(t) for t in self._app._known_tags()]

    @preview
    def add_tags(self, items: Iterable["EntryInfo | Path | str"], names: Iterable[str], *,
                 color: str | None = None,
                 on_done: Callable[["ActionContext", TaskOutcome], None] | None = None
                 ) -> None:
        """Give ``items`` the tags ``names``, where the operating system keeps
        tags (Finder tags, ``user.xdg.tags``, S3 object tags; see the file
        tags feature). A tag new to XeFM takes ``color`` (a :class:`TagInfo`
        color name) where the storage keeps colors, else the color it already
        has, or the one its name spells. Returns at once.

        ``on_done(ctx, outcome)`` follows the rules of :meth:`copy`: ``value``
        is a list of :class:`ItemResult`, one per item, ``dest`` always
        ``None``. Wrong arguments raise ValueError at once: no names, a
        relative path string, an unknown color, or items with no tag storage
        (or on two different ones)."""
        self._tags_change("add", items, names, color, on_done)

    @preview
    def remove_tags(self, items: Iterable["EntryInfo | Path | str"], names: Iterable[str], *,
                    on_done: Callable[["ActionContext", TaskOutcome], None] | None = None
                    ) -> None:
        """Take the tags ``names`` (any case) off ``items``. Otherwise as
        :meth:`add_tags`."""
        self._tags_change("remove", items, names, None, on_done)

    def _tags_change(self, kind: str, items, names, color, on_done) -> None:
        from xefm import tags as _tags
        self._require_ui_thread(f"{kind}_tags")
        app = self._app
        targets = [_operation_path(item, f"{kind}_tags: item") for item in items]
        wanted = [str(n).strip() for n in names if str(n).strip()]
        if not wanted:
            raise ValueError(f"{kind}_tags: which tags? names is empty")
        if any("," in n or "\n" in n for n in wanted):
            raise ValueError(f"{kind}_tags: a tag name cannot hold a comma or a newline")
        index = None
        if color is not None:
            by_name = {v: k for k, v in _tags.COLORS.items() if v}
            index = by_name.get(str(color).lower())
            if index is None:
                raise ValueError(f"{kind}_tags: color {color!r} is not one of "
                                 f"{', '.join(by_name)}")

        def report(outcome: TaskOutcome) -> None:
            if on_done is not None:
                run_guarded(f"{kind}_tags completion", on_done, ActionContext(app), outcome)

        if not targets:
            app._call_later(lambda: report(TaskOutcome("done", [])))
            return

        def complete(res: dict) -> None:
            error = res.get("error")
            if error is not None:
                report(TaskOutcome("failed", error=error))
                return
            if res.get("cancelled"):
                report(TaskOutcome("cancelled", []))
                return
            failed = res.get("failed", [])
            value = []
            for t in targets:
                errors = [(t.name, line.split(": ", 1)[-1]) for line in failed
                          if line.startswith(f"{t}: ") or line.startswith(f"{t.name}: ")]
                value.append(ItemResult(t, None, "failed" if errors else "done", errors))
            report(TaskOutcome("done", value))

        if kind == "add":
            app._change_tags_for_api(targets, add=wanted, color=index, on_complete=complete)
        else:
            app._change_tags_for_api(targets, remove=wanted, on_complete=complete)

    @preview
    def attributes(self) -> list[AttributeInfo]:
        """Every attribute XeFM knows - the built-in ones, ``ATTRIBUTES``'
        and the ones an ``.xft`` tree declared - as :class:`AttributeInfo`."""
        out = []
        for name in _attributes.names():
            a = _attributes.get(name)
            if a is None:
                continue
            compute = "sync" if a.is_sync else a.compute
            source = ("file" if _attributes.is_declarable(name)
                      else "builtin" if name in _attributes.BUILTIN else "config")
            out.append(AttributeInfo(a.name, a.label, a.type, compute, source))
        return out

    @preview
    def get_attributes(self, items: Iterable["EntryInfo | Path | str"],
                       names: Iterable[str] | None = None, *, cancel: Any = None):
        """The values of the attributes ``names`` (all of them when ``None``)
        for ``items``, **computed now** - unlike :meth:`EntryInfo.attr`, which
        only reads what XeFM already knows: an on-request attribute is
        computed, and a folder's ``size`` is its total. Yields
        ``{"path": Path, "values": {name: value}}`` a folder at a time; a tag
        list comes as :class:`TagInfo`, an attribute that does not apply to an
        item is ``None``. A generator: run it off the UI thread. An unknown
        name raises ValueError at once."""
        import threading as _threading
        paths = [_operation_path(item, "get_attributes: item") for item in items]
        wanted = list(_attributes.names() if names is None else names)
        unknown = [n for n in wanted if not _attributes.is_known(n)]
        if unknown:
            raise ValueError(f"get_attributes: no attribute {', '.join(unknown)} "
                             f"(see attributes())")
        cancel = cancel if cancel is not None else _threading.Event()

        def values():
            for path, found in _attributes.compute(wanted, paths, cancel):
                yield {"path": path, "values": {
                    k: ([_tag_info(t) for t in v] if isinstance(v, list)
                        and _attributes.get(k).type == "tags" else v)
                    for k, v in found.items()}}
        return values()

    # --- similar files ----------------------------------------------------------- #

    @preview
    def find_similar(self, roots: Iterable["Path | str"], *, method: str,
                     threshold: float | None = None, cancel: Any = None):
        """Groups of similar files under ``roots`` (local folders or files),
        found by the similar-files scan Find Similar Files starts: ``method``
        is ``"identical"``, ``"image"``, ``"video"`` or ``"audio"``;
        ``threshold`` (0-1) replaces the method's default, and is ignored for
        identical files. The scan runs in a process of its own and shows in
        XeFM's tasks list like any other. A generator that yields once the scan
        has ended: ``{"group": n, "name": str, "paths": [Path, ...],
        "similarity": [float, ...]}``, the group's anchor first. Setting
        ``cancel`` stops the scan, which still yields the groups found so far.

        Raises ValueError at once for an unknown method, a ``threshold``
        outside 0-1, or a root that is not on the local disk; OSError when the
        method cannot run here (its packages are missing) or the scan could
        not start, and from the generator when the scan failed."""
        import threading as _threading
        from xefm import similar_scan as _scan
        methods = [m for m, _label in _scan.METHODS]
        if method not in methods:
            raise ValueError(f"find_similar: method {method!r} is not one of "
                             f"{', '.join(methods)}")
        if threshold is not None and not 0 <= float(threshold) <= 1:
            raise ValueError("find_similar: threshold is a number from 0 to 1")
        paths = [_operation_path(r, "find_similar: root") for r in roots]
        if not paths:
            raise ValueError("find_similar: roots is empty")
        for p in paths:
            if _path_schemes.is_uri(str(p)):
                raise ValueError(f"find_similar: the scan reads local folders "
                                 f"(a mounted share counts), not {p}")
        why = _scan.unavailable(method)
        if why:
            from xefm.i18n import english
            raise OSError(english(why))
        cancel = cancel if cancel is not None else _threading.Event()
        job = _scan.start(_scan.merge_roots([str(p) for p in paths]), method,
                          threshold=None if threshold is None else float(threshold))
        app = self._app
        # In the tasks list like a scan started from the menu (#1155).
        app._call_later(lambda: app._watch_scan(job))

        def groups():
            import json as _json
            import time as _time
            from xefm import xft as _xft
            stopped = False
            while job.state() not in _scan.FINISHED:
                if cancel.is_set() and not stopped:
                    job.stop()
                    stopped = True
                _time.sleep(0.25)
            state = job.state()
            if state not in (_scan.DONE, _scan.CANCELLED):
                raise OSError(f"the scan {state} - see its log: {job.log_path}")
            try:
                doc = _xft.parse(_json.loads(job.result_path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                raise OSError(f"the scan's result could not be read: {exc}") from None
            n = 0
            for node in doc.root.children or ():
                kids = [c for c in node.children or () if c.target]
                if not kids:
                    continue
                n += 1
                yield {"group": n, "name": node.name,
                       "paths": [Path(c.target) for c in kids],
                       "similarity": [c.extra.get("similarity") for c in kids],
                       "result": str(job.result_path)}
        return groups()

    # --- rename ---------------------------------------------------------------- #

    @preview
    def rename(self, plan: Iterable[tuple["EntryInfo | Path | str", str]], *,
               on_done: Callable[["ActionContext", TaskOutcome], None] | None = None
               ) -> None:
        """Rename items to names the caller chose: ``plan`` is
        ``(item, new_name)`` pairs, each a new name in the item's own folder
        (this renames, it does not move). The plan is checked the way Rename
        in Editor checks an edited list - swaps and chains go through
        temporary names - and the user confirms it in the same review before
        anything moves. Returns at once.

        ``on_done(ctx, outcome)`` follows the rules of :meth:`copy`:
        ``"done"`` with a list of :class:`ItemResult` (``dest`` the new path),
        ``"cancelled"`` when the user declined. Wrong arguments raise
        ValueError at once: a relative path string, an item inside an archive,
        a name that is not valid or holds a separator, an item given twice,
        and a plan the review refuses (two items landing on one name, a name
        already taken)."""
        self._require_ui_thread("rename")
        app = self._app
        pairs = []
        seen = set()
        for item, new in plan:
            path = _operation_path(item, "rename: item")
            new = str(new)
            if "/" in new or "\\" in new:
                raise ValueError(f"rename: {new!r} is a path; give a name in "
                                 f"{path.name}'s own folder")
            if str(path) in seen:
                raise ValueError(f"rename: {path} is in the plan twice")
            seen.add(str(path))
            pairs.append((path, new))
        files = [p for p, _n in pairs]
        names = [n for _p, n in pairs]

        def report(outcome: TaskOutcome) -> None:
            if on_done is not None:
                run_guarded("rename completion", on_done, ActionContext(app), outcome)

        def complete(renamed, errors) -> None:
            if renamed is None:
                report(TaskOutcome("cancelled", []))
                return
            value = []
            for path, new in pairs:
                if str(path) in renamed:
                    value.append(ItemResult(path, path.parent / renamed[str(path)], "done"))
                elif new == name_key.nfc(path.name) or new == path.name:
                    value.append(ItemResult(path, path, "skipped"))
                else:
                    msgs = [(path.name, e) for e in errors if path.name in e]
                    value.append(ItemResult(path, path.parent / new, "failed", msgs))
            report(TaskOutcome("done", value))

        if not pairs:
            app._call_later(lambda: report(TaskOutcome("done", [])))
            return
        app._rename_for_api(files, names, complete)

    def invoke(self, action_name: str) -> None:
        """Run another action by name, in the file-list context.

        This is the way to reuse built-in behavior instead of reimplementing it,
        and the way an action that *overrides* a built-in still gets at what it
        replaced: invoking your own name from inside your own action runs the
        built-in, not you again.
        """
        self._app._run_action(_actions.FILER, action_name, ctx=self)

    # --- running external programs ------------------------------------------ #

    def run_program(self, command, *, terminal: bool = False,
                    cwd: str | None = None,
                    env: Mapping[str, str] | None = None,
                    on_done: Callable[["ActionContext", int | None], None]
                    | None = None) -> int | None:
        """Run an external program the way a ``PROGRAMS`` entry runs — but from
        an action, so it can have a key of its own.

        ``command`` is a list (argv, taken as written) or a string (a command
        line, split like a shell would). Unlike a ``PROGRAMS`` entry, **no file
        names are appended**: build the argv yourself from
        ``ctx.pane.selected()`` / ``ctx.pane.focused`` if the program wants
        them. The program sees the same ``XEFM_*`` variables either way, merged
        under ``env``. ``cwd`` defaults to the active pane's directory (XeFM's
        own when the pane is not on the local disk).

        - ``terminal=False`` (the default) starts the program in the
          background, streams its output into the log pane, and returns
          ``None`` at once.
        - ``terminal=True`` hands the terminal over to the program — an editor,
          a pager, anything that draws a screen or reads the keyboard — and
          waits for it. The panes are re-read on return, and the exit code is
          returned (``None`` if it could not be started). A nonzero exit holds
          the screen until Enter so its last words stay readable. The desktop
          window has no terminal to lend, so there the program runs in a
          terminal session of XeFM's own, which the user can hide while it
          runs, and ``None`` comes back at once; ``on_done`` tells you when it
          is done.

        ``on_done(ctx, code)`` (**Preview**) runs on the UI thread once the
        program has exited, in every one of those cases and both modes, with
        a new ``ctx`` and the exit code (``None`` when the program could not
        be started or its exit could not be learned) - and never before
        ``run_program`` returns. It is how the desktop app, which does not
        wait, tells you a terminal program is done: re-read a file it wrote,
        or apply what a picker printed to a file you gave it.

        Never call :mod:`subprocess` directly for an interactive program: XeFM
        owns the terminal, and a child drawing on it unannounced leaves the
        screen corrupted and the keyboard fought over (#454). To run one
        yourself — to feed it input or read what it prints — do it inside
        :meth:`terminal_backend_suspended`.

        Call it on the UI thread, as an action or hook runs; from any other
        thread it raises RuntimeError.
        """
        self._require_ui_thread("run_program")
        from xefm.external_programs import command_argv
        argv = command_argv(command)
        if not argv:
            raise ValueError("run_program: the command is empty")
        launch = self.program_env()
        if env:
            launch["env"].update({str(k): str(v) for k, v in env.items()})
        if cwd is None:
            cwd = launch["cwd"]
        on_exit = None
        if on_done is not None:
            app = self._app

            def on_exit(code: int | None) -> None:
                run_guarded(f"'{argv[0]}' completion", on_done,
                            ActionContext(app), code)
                app.panel.render()
        return self._app._launch_program(
            argv[0], argv, cwd=str(cwd) if cwd is not None else None,
            env=launch["env"], terminal=terminal, on_exit=on_exit)

    @preview
    def program_env(self) -> dict[str, Any]:
        """``{"cwd": ..., "env": ...}`` for a program you start yourself with
        :mod:`subprocess` — ``subprocess.run(argv, **ctx.program_env())`` —
        what :meth:`run_program` gives its own: the active pane's directory
        (``None`` when the pane is not on the local disk, so the program runs in
        XeFM's) and XeFM's environment with the ``XEFM_*`` variables added. The
        dict is new on every call; change it as you like.

        It reads the panes, so call it on the UI thread; from any other thread
        it raises RuntimeError.
        """
        self._require_ui_thread("program_env")
        env, cwd = self._app._program_env(self._app.active_pane())
        return {"cwd": str(cwd) if self._app._is_local(cwd) else None,
                "env": env}

    @property
    @preview
    def is_terminal_backend(self) -> bool:
        """Whether XeFM is drawing in a terminal — the terminal app — so that
        :meth:`terminal_backend_suspended` has a terminal to hand over. False in
        the desktop app."""
        return _in_terminal()

    @preview
    @contextlib.contextmanager
    def terminal_backend_suspended(self) -> Iterator[None]:
        """Hand the terminal to programs you run yourself, inside a ``with``::

            with ctx.terminal_backend_suspended():
                r = subprocess.run(["fzf"], input="\\n".join(names), text=True,
                                   stdout=subprocess.PIPE, **ctx.program_env())
            if r.returncode == 0:
                ctx.pane.cd(r.stdout.strip())

        Inside, XeFM's terminal backend is suspended: the screen and the
        keyboard belong to the terminal, and anything :mod:`subprocess` can do —
        ``input``, capturing ``stdout`` or ``stderr`` on its own, ``Popen``,
        several programs in a row — works as it would in a shell. On the way
        out, an exception included, XeFM takes the terminal back, re-reads both
        panes and repaints. It yields nothing.

        The re-read is done by the time the ``with`` exits: ``ctx.pane.entries``
        right after it lists the directory as your programs left it, so you can
        go on to select or open what a picker returned. On storage slow enough
        that the re-read takes more than a moment (a remote host, a sleeping
        disk), the entries are the ones from before the ``with`` until it lands.

        Raises RuntimeError in the desktop app, which has no terminal to hand
        over (check :attr:`is_terminal_backend` first), when called off the UI
        thread, and when the terminal is already handed over.

        What :meth:`run_program` does on top is yours to do here: hold the
        screen after a failure if you want it held — a picker that exits
        nonzero on Esc usually does not — and on Windows resolve a ``.cmd``
        program with :func:`shutil.which`, since :mod:`subprocess` does not
        search PATHEXT.
        """
        self._require_ui_thread("terminal_backend_suspended")
        if not self.is_terminal_backend:
            raise RuntimeError("terminal_backend_suspended: the desktop app "
                               "has no terminal to hand over")
        with self._app._terminal_suspended():
            yield

    # --- screens and terminal sessions (#951) ------------------------------- #

    @preview
    def screens(self, order: str = "recent") -> list[Screen]:
        """Every screen: the file manager's and each terminal session's.

        ``order="recent"`` (the default) puts the screen on now first, then
        the rest most recently shown first - what the screen switcher lists,
        so ``ctx.screens()[1].show()`` goes back to the previous screen.
        ``order="started"`` lists them in the order they were made, the file
        manager first. In terminal mode the file manager's is the only one
        but for AI agent sessions XeFM draws (those of a preset, unless
        ``'terminal': True``), so code walking this list needs no mode check."""
        if order not in ("recent", "started"):
            raise ValueError(f"screens: order is 'recent' or 'started', not {order!r}")
        manager = self._app._screens
        found = manager.recent() if order == "recent" else manager.started()
        return [Screen(self._app, s) for s in found]

    @property
    @preview
    def current_screen(self) -> Screen:
        """The screen on now."""
        return Screen(self._app, self._app._screens.current)

    @preview
    def terminal_sessions(self) -> list[TerminalSession]:
        """The terminal sessions there are, in the order they were started.
        In terminal mode, where a terminal session lives only while it has
        the terminal and XeFM runs nothing meanwhile, only AI agent sessions
        XeFM draws (``kind == "agent"``) are listed."""
        return [TerminalSession(self._app, s) for s in self._app._sessions]

    @preview
    def start_terminal_session(self, command=None, *, cwd: str | None = None,
                               env: Mapping[str, str] | None = None,
                               name: str | None = None, show: bool = True,
                               on_done: Callable[["ActionContext", int | None], None]
                               | None = None) -> TerminalSession:
        """Start a shell or a program in XeFM's terminal.

        ``command=None`` starts the shell the subshell starts (``SUBSHELL``),
        with shell integration; a list (argv) or a string (a command line)
        starts that program, as :meth:`run_program` takes it. ``cwd`` defaults
        to the active pane's directory (the home directory when it is not on
        the local disk); ``env`` is merged over what the subshell or a
        program gets (the ``XEFM_*`` variables, ``xefmctl``'s address).
        ``name`` names it in the switcher.

        In the desktop app the session runs on a screen of its own, brought on
        at once - or, with ``show=False``, left out of view, running - and
        this returns at once. In terminal mode XeFM hands its terminal over
        and returns once the session has ended, with a session that has
        (``show`` means nothing there: a terminal cannot be hidden). Either
        way ``on_done(ctx, code)`` runs on the UI thread once it ends, with a
        new ``ctx`` and the exit code, never before this returns - so code
        that goes on in ``on_done`` behaves the same in both modes.

        Raises RuntimeError when the desktop app's terminal is unavailable
        (the log says why), and off the UI thread."""
        self._require_ui_thread("start_terminal_session")
        import time as _time
        from xefm.external_programs import command_argv
        app = self._app
        shell = command is None
        if shell:
            argv, launch_env = app._shell_launch()
            default_name = os.path.splitext(os.path.basename(argv[0]))[0] or "shell"
            if cwd is None:
                cwd = app._session_dir()
        else:
            argv = command_argv(command)
            if not argv:
                raise ValueError("start_terminal_session: the command is empty")
            launch = self.program_env()
            launch_env = launch["env"]
            default_name = os.path.splitext(os.path.basename(argv[0]))[0] or "program"
            if cwd is None:
                cwd = launch["cwd"]
        if env:
            launch_env.update({str(k): str(v) for k, v in env.items()})
        cwd = str(cwd) if cwd is not None else None

        def on_exit(code: int | None) -> None:
            if on_done is not None:
                run_guarded(f"'{argv[0]}' completion", on_done, ActionContext(app), code)
                app.panel.render()

        if not _in_terminal():
            if not app._terminal_ready():
                raise RuntimeError("start_terminal_session: XeFM's terminal is "
                                   "unavailable here (see the log)")
            session = app._start_session(argv, cwd=cwd, env=launch_env,
                                         name=name or default_name, named=bool(name),
                                         shell=shell,
                                         on_done=on_exit, show=show)
            return TerminalSession(app, session)
        if shell:
            app._with_remote_env(launch_env, "subshell")
        started = _time.time()
        code = app._run_in_terminal(argv, cwd=cwd or os.path.expanduser("~"),
                                    env=launch_env, pause_on_error=not shell)
        ended = _EndedSession("shell" if shell else "program", name or default_name,
                              cwd or os.path.expanduser("~"), code, started)
        app._call_later(lambda: on_exit(code))
        return TerminalSession(app, ended)

    def _require_ui_thread(self, api: str) -> None:
        """Raise unless called on the thread that runs XeFM's UI. An API that
        lends the terminal or reads the panes must not run beside the UI thread
        that owns them."""
        ui_thread = getattr(self._app, "_ui_thread", None)
        if ui_thread is not None and threading.current_thread() is not ui_thread:
            raise RuntimeError(
                f"{api} must be called on XeFM's UI thread - from the action "
                f"or hook itself, not from run_task's work or a thread of yours")

    # --- background work ---------------------------------------------------- #

    @preview
    def run_task(self, title: str, work: Callable[[TaskHandle], Any], *,
                 on_done: Callable[["ActionContext", TaskOutcome], None] | None = None,
                 read_only: bool = False) -> None:
        """Run ``work(task)`` on a worker thread, the way XeFM runs a copy: a
        progress dialog headed ``title``, with Cancel and *Run in background*.
        Returns at once.

        ``work`` may touch only ``task`` (:class:`TaskHandle`) — never ``ctx``, a
        pane, or anything else of XeFM's, which belong to the UI thread. What
        it reads (an ``EntryInfo.path``, a setting) it should take from the
        action before the task starts.

        ``on_done(ctx, outcome)`` runs on the UI thread when the work ends, with
        a new ``ctx`` — the one the action held is stale by then — and a
        :class:`TaskOutcome`. It runs whether the work finished, was cancelled
        or raised; a raised exception is logged with its traceback first.

        ``read_only=True`` states that the work changes nothing on disk. XeFM
        then lets it run beside a background copy rather than queue behind one,
        and in front it does not pause that copy. Without it, the work counts
        as writing: XeFM runs one writer at a time, so in front it starts once
        a running background copy has paused at its next file. How such tasks
        are scheduled is XeFM's to decide, and may change.
        """
        from xefm.i18n import core as _tr
        from xefm.task import Task
        app = self._app
        task = Task(str(title), config=app.config, kind="user",
                    busy_label=_tr.label("task.busy.working"), exclusive=not read_only)
        handle = TaskHandle(task)

        def run(_task) -> dict:
            return {"value": work(handle)}

        def done(result: dict) -> None:
            if task.error is not None and not task.cancelled():
                _report_exception(f"Task '{task.title}'", task.error)
                outcome = TaskOutcome("failed", error=task.error)
            elif task.cancelled():
                outcome = TaskOutcome("cancelled")
            else:
                outcome = TaskOutcome("done", result.get("value"))
            if on_done is not None:
                ctx = ActionContext(app)
                run_guarded(f"'{task.title}' completion", on_done, ctx, outcome)
            app.panel.render()

        app.tasks.submit(task, app.panel, run=run, on_done=done)

    # --- file operations ---------------------------------------------------- #

    @preview
    def copy(self, items: Iterable["EntryInfo | Path | str"], dest: "Path | str",
             *, on_done: Callable[["ActionContext", TaskOutcome], None]
             | None = None) -> None:
        """Copy ``items`` into the directory ``dest`` the way the built-in copy
        does — its confirmation, the conflict dialog, the job queue, progress
        with Cancel and *Run in background* — then re-list the panes showing
        ``dest``. Returns at once.

        ``items`` takes what ``ctx.pane.selected()`` returns, paths, or
        absolute path strings; which items to copy is yours to decide (an empty
        list copies nothing). ``dest`` is a directory, created if missing; it
        may be on SSH or S3, never inside an archive.

        ``on_done(ctx, outcome)`` runs on the UI thread once the operation is
        over — not when it is handed to the queue — and never before ``copy``
        returns, with a new ``ctx``. ``outcome`` is a :class:`TaskOutcome`:
        ``"done"`` with ``value`` a list of :class:`ItemResult`, one per item;
        ``"cancelled"`` (at the confirmation, in the conflict dialog or during
        the run) with the items settled so far; ``"failed"`` with ``error``
        when the operation itself broke.

        Wrong arguments raise ValueError at once: a relative path string, an
        archive destination, or an item whose own folder is ``dest``.
        """
        self._transfer("copy", items, dest, on_done)

    @preview
    def move(self, items: Iterable["EntryInfo | Path | str"], dest: "Path | str",
             *, on_done: Callable[["ActionContext", TaskOutcome], None]
             | None = None) -> None:
        """Move ``items`` into the directory ``dest`` — :meth:`copy`, but a
        move: the panes showing an item's old folder are re-listed too, and an
        item inside an archive is a ValueError, since an archive cannot give
        one up."""
        self._transfer("move", items, dest, on_done)

    def _transfer(self, kind: str, items, dest, on_done) -> None:
        self._require_ui_thread(kind)
        app = self._app
        targets = [_operation_path(item, f"{kind}: item") for item in items]
        dest_dir = _operation_path(dest, f"{kind}: dest")
        if app._is_archive(dest_dir):
            raise ValueError(f"{kind}: {dest_dir} is inside an archive, "
                             f"which is read-only")
        for target in targets:
            if str(target.parent) == str(dest_dir):
                raise ValueError(f"{kind}: {target} is already in {dest_dir}")
            if kind == "move" and app._is_archive(target):
                raise ValueError(f"move: {target} is inside an archive - "
                                 f"copy it instead")

        def report(outcome: TaskOutcome) -> None:
            if on_done is not None:
                run_guarded(f"{kind} completion", on_done,
                            ActionContext(app), outcome)

        def complete(result: dict) -> None:
            error = result.get("error")
            if error is not None:
                _report_exception(f"{kind.capitalize()}", error)
                outcome = TaskOutcome("failed", error=error)
            else:
                value = [ItemResult(t, d, status, errors)
                         for t, d, status, errors in result.get("targets", [])]
                outcome = TaskOutcome(
                    "cancelled" if result.get("cancelled") else "done", value)
            app._call_later(lambda: report(outcome))

        def declined() -> None:
            app._call_later(lambda: report(TaskOutcome("cancelled", [])))

        if not targets:
            app._call_later(lambda: report(TaskOutcome("done", [])))
            return
        app._transfer_for_api(kind, targets, dest_dir, complete, declined)

    @preview
    def trash(self, items: Iterable["EntryInfo | Path | str"], *,
              on_done: Callable[["ActionContext", TaskOutcome], None]
              | None = None) -> None:
        """Move ``items`` to the system's trash the way the built-in delete
        does with the trash on — its confirmation, progress with Cancel — then
        re-list the panes showing their folders. Returns at once.

        Where an item has no trash (storage that keeps none), the confirmation
        says so and everything is deleted for good instead; an item that turns
        out to have none part-way (an online-only file in cloud storage) is
        offered a permanent delete afterwards, as the built-in does. Such
        items come back with ``permanent`` set; one kept by declining that
        offer comes back ``"skipped"``. ``DELETE_TO_TRASH`` is the built-in
        key's setting and does not apply: calling ``trash`` asks for it.

        ``items`` takes what ``ctx.pane.selected()`` returns, paths, or
        absolute path strings; which items to remove is yours to decide (an
        empty list removes nothing). ``on_done(ctx, outcome)`` follows the
        rules of :meth:`copy`: ``value`` is a list of :class:`ItemResult`, one
        per item, with ``dest`` always ``None``; ``"cancelled"`` (at the
        confirmation or during the run) carries the items settled so far.

        Wrong arguments raise ValueError at once: a relative path string, or
        an item inside an archive.
        """
        self._remove("trash", items, on_done)

    @preview
    def delete(self, items: Iterable["EntryInfo | Path | str"], *,
               on_done: Callable[["ActionContext", TaskOutcome], None]
               | None = None) -> None:
        """Delete ``items`` for good, folders with their contents, the way the
        built-in permanent delete does — its confirmation, whose default
        button is Cancel, and progress with Cancel. Otherwise as
        :meth:`trash`: every item that is ``"done"`` has ``permanent`` set."""
        self._remove("delete", items, on_done)

    def _remove(self, kind: str, items, on_done) -> None:
        self._require_ui_thread(kind)
        app = self._app
        targets = [_operation_path(item, f"{kind}: item") for item in items]
        for target in targets:
            if app._is_archive(target):
                raise ValueError(f"{kind}: {target} is inside an archive, "
                                 f"which is read-only")

        def report(outcome: TaskOutcome) -> None:
            if on_done is not None:
                run_guarded(f"{kind} completion", on_done,
                            ActionContext(app), outcome)

        def complete(result: dict) -> None:
            error = result.get("error")
            if error is not None:
                _report_exception(f"{kind.capitalize()}", error)
                outcome = TaskOutcome("failed", error=error)
            else:
                permanent = result.get("permanent", set())
                value = [ItemResult(t, None, status, errors,
                                    permanent=status == "done"
                                    and str(t) in permanent)
                         for t, _d, status, errors in result.get("targets", [])]
                outcome = TaskOutcome(
                    "cancelled" if result.get("cancelled") else "done", value)
            app._call_later(lambda: report(outcome))

        def declined() -> None:
            app._call_later(lambda: report(TaskOutcome("cancelled", [])))

        if not targets:
            app._call_later(lambda: report(TaskOutcome("done", [])))
            return
        app._remove_for_api(kind, targets, complete, declined)

    # --- talking to the user ------------------------------------------------ #

    def message(self, text: str) -> None:
        """Write one line to the log pane."""
        self._app.log_info(str(text))

    @preview
    def show_markdown(self, title: str, source: str, *,
                      on_close: Callable[[], None] | None = None) -> None:
        """Show ``source``, Markdown, in a scrollable dialog headed ``title`` —
        the one Help and File Details use. Returns at once; the user closes it
        with Esc or Enter.

        ``on_close()`` runs on the UI thread once the dialog has closed,
        however it was closed — for what lasts only as long as the dialog is
        up: a server the page points at, a temporary file an image in it was
        read from.

        Every fenced code block in it gets a Copy button (a Tab stop, so Enter
        copies it from the keyboard too), and any part of the text can be
        selected and copied. Build the source with :func:`md_code_block` for
        text to be copied and :func:`md_escape` for names in prose."""
        from xefm.text_dialog import show_markdown
        show_markdown(self._app.panel, str(source), title=str(title),
                      on_close=_guard("show_markdown callback", on_close, arity=0))
        self._app.panel.render()

    @preview
    def diff(self, left: "EntryInfo | Path | str", right: "EntryInfo | Path | str",
             *, left_title: str | None = None,
             right_title: str | None = None,
             on_close: Callable[[], None] | None = None) -> None:
        """Compare two files the way **Compare Selected Files** does, without
        their being selected: side by side in the diff viewer when both are
        text, byte for byte in a message box when either is binary. Returns at
        once.

        ``left`` and ``right`` take entries, paths or absolute path strings, on
        anything XeFM can read — the local disk, an archive, SSH, S3 or a
        virtual folder of your own, so a file can be compared with an older
        version of itself that a ``PATH_SCHEMES`` class serves. Each side's
        header shows the file name unless ``left_title`` / ``right_title``
        names it (``"HEAD"``, ``"Working tree"``).

        ``on_close()`` runs on the UI thread once the comparison is over: the
        viewer was closed, or the byte comparison's message was dismissed or
        its reading cancelled. The files may have been edited from the viewer
        by then, so it is the place to refresh what was derived from them, or
        to remove a temporary file that was one of the sides.

        A folder on either side, or one that does not exist, is not compared:
        the log pane says so, and ``on_close`` is not called, nothing having
        been opened. Wrong argument types raise ValueError at once.
        """
        self._require_ui_thread("diff")
        paths = [_operation_path(left, "diff: left"),
                 _operation_path(right, "diff: right")]
        for path in paths:
            try:
                is_file = path.is_file()
            except OSError:
                is_file = False
            if not is_file:
                from xefm.i18n import core as _tr
                self._app.log_warning(_tr.message("log.ctx_diff.not_a_file", path=path))
                return
        self._app.open_diff(paths[0], paths[1], titles=(left_title, right_title),
                            on_close=_guard("diff callback", on_close, arity=0))

    @preview
    def copy_text(self, text: str) -> None:
        """Put ``text`` on the clipboard — the system one where XeFM can reach
        it. Like any copy, it replaces files XeFM's clipboard was holding."""
        self._app._set_text_clipboard(str(text))

    @preview
    def input(self, prompt: str, default: str = "", *,
              title: str = "", on_accept: Callable[[str], None] | None = None,
              on_cancel: Callable[[], None] | None = None,
              complete: str | None = None) -> None:
        """Ask for a line of text.

        XeFM never blocks on a modal, so this returns immediately and the answer
        arrives in ``on_accept``; ``on_cancel`` fires on Esc. Write the rest of
        the action inside the callback.

        ``complete`` gives the field Tab completion of paths, the one Jump to
        Path and Copy to Path use, remote paths included:

        - ``"path"`` — files and folders.
        - ``"directory"`` — folders only.

        A relative path — ``./``, ``../``, or a bare name — completes against
        the active pane's directory, and hidden entries follow the panes'
        toggle. The answer is the text as typed; resolving a relative one
        against ``ctx.pane.path`` is the action's to do. An unknown
        ``complete`` is a ValueError, which the action boundary logs.
        """
        from xefm.input_dialog import show_input
        completer = None
        if complete is not None:
            if complete not in ("path", "directory"):
                raise ValueError(
                    f"input(complete={complete!r}): expected 'path' or 'directory'")
            from xefm.completion import FilepathCompleter
            completer = FilepathCompleter(
                base_directory=str(self._app.active_pane()["path"]),
                directories_only=complete == "directory",
                show_hidden=self._app.flm.show_hidden)
        show_input(self._app.panel, title=title or "XeFM", prompt=prompt,
                   text=default,
                   on_accept=_guard("input callback", on_accept, arity=1),
                   on_cancel=_guard("input callback", on_cancel, arity=0),
                   completer=completer)
        self._app.panel.render()

    @preview
    def choose(self, title: str, items: Iterable[Any], *, type: str = "choice",
               on_result: Callable[[int | None], None] | None = None) -> None:
        """Offer a list to pick from. The chosen item's **index** — or ``None``
        on cancel — is handed to ``on_result``. Items are shown via ``str()``.

        ``type`` names the dialog, because a list of three and a list of three
        hundred want different ones:

        - ``"choice"`` — a compact box sized to its items, where typing jumps
          the selection and a second of quiet forgets what was typed. The
          default, and right for a handful of alternatives.
        - ``"filter"`` — the picker the built-in Favorites and History lists
          use: a filter field over a scrolling list, anchored over the active
          pane. It takes the same query the file pane's incremental search
          takes — whitespace-separated tokens, wildcards, and Migemo, so romaji
          finds Japanese labels — and holds it until it is erased. For a list
          long enough to search (#467).

        An unknown ``type`` is a ValueError, which the action boundary logs.
        """
        callback = _guard("choose callback", on_result, arity=1)
        if type == "choice":
            from xefm.choice_dialog import show_choice_dialog
            rows = [(i, str(item)) for i, item in enumerate(items)]
            show_choice_dialog(self._app.panel, title, rows, on_result=callback)
        elif type == "filter":
            # The dialog reports the *value* it was given, so the values are the
            # indices themselves and the labels are read off a list built once —
            # `items` is an Iterable and may well be a generator.
            from xefm.filter_list_dialog import show_filter_list
            labels = [str(item) for item in items]
            show_filter_list(
                self._app.panel, range(len(labels)), title=title,
                to_label=lambda i: labels[i],
                on_accept=callback,
                on_cancel=(lambda: callback(None)) if callback else None,
                region=self._app._active_pane_region(),
            )
        else:
            raise ValueError(
                f"choose(type={type!r}): expected 'choice' or 'filter'")
        self._app.panel.render()

    @preview
    def confirm(self, prompt: str, *, title: str = "Confirm",
                on_result: Callable[[bool], None] | None = None) -> None:
        """Ask a yes/no question. ``on_result`` receives ``True`` for OK."""
        from puikit.widgets import show_message_box
        callback = _guard("confirm callback", on_result, arity=1)
        show_message_box(
            self._app.panel, prompt, title=title, icon="question",
            buttons=("OK", "Cancel"), default=0, cancel=1,
            on_result=(lambda label: callback(label == "OK")) if callback else None,
        )
        self._app.panel.render()

    # --- introspection ------------------------------------------------------- #

    @property
    def api_version(self) -> int:
        return API_VERSION

    def action_names(self) -> list[str]:
        """Every action name ``invoke()`` accepts — the file list's."""
        return _actions.registry.names(_actions.FILER)

    @preview
    def actions(self) -> list[ActionInfo]:
        """Every action ``invoke()`` accepts, as :class:`ActionInfo` — in the
        order :meth:`action_names` lists them."""
        keys = self._app.keys
        return [ActionInfo(a.name, a.description, a.aliases,
                           keys.get_keys_for_action(a.name, _actions.FILER)[0],
                           getattr(a, "details", "") or "")
                for a in _actions.registry.actions(_actions.FILER)]


def _guard(what: str, func: Callable | None, *, arity: int) -> Callable | None:
    """Wrap a user callback so an exception inside it is logged, not raised into
    the dialog machinery — where it would leave a modal layer stuck open."""
    if func is None:
        return None

    def wrapper(*args):
        run_guarded(what, func, *args[:arity])

    return wrapper


def report_user_failure(what: str, exc: BaseException) -> None:
    """Log a failure in config-supplied code, with its traceback.

    Split out of :func:`run_guarded` because not every crossing into user code
    can be a call-and-discard: a ``PATH_SCHEMES`` backend is asked questions
    whose *answer* the caller needs — does this path exist, is it a directory —
    so the caller has to see that the question failed, and only the reporting is
    shared. Must be called while the exception is being handled; the traceback
    comes from :func:`sys.exc_info`.
    """
    logger.error(f"{what} failed: {exc.__class__.__name__}: {exc}")
    for line in traceback.format_exc().rstrip().splitlines():
        logger.error(f"  {line}")


def _report_exception(what: str, exc: BaseException) -> None:
    """:func:`report_user_failure` for an exception caught somewhere else — on
    a worker thread — and reported later, from its own traceback."""
    logger.error(f"{what} failed: {exc.__class__.__name__}: {exc}")
    for chunk in traceback.format_exception(type(exc), exc, exc.__traceback__):
        for line in chunk.rstrip().splitlines():
            logger.error(f"  {line}")


def run_guarded(what: str, func: Callable, *args) -> Any:
    """Call ``func``, reporting any exception instead of letting it escape.

    Every crossing into user code goes through here — that is what keeps a
    config's mistake to one logged traceback rather than a dead file manager.
    """
    try:
        return func(*args)
    except Exception as exc:
        report_user_failure(what, exc)
        return None


# --------------------------------------------------------------------------- #
# Loading ACTIONS / EVENT_HOOKS from a config
# --------------------------------------------------------------------------- #

class EventHooks:
    """The ``EVENT_HOOKS`` table, as loaded. Rebuilt wholesale on reload."""

    def __init__(self) -> None:
        self._hooks: dict[str, list[Callable]] = {}

    def clear(self) -> None:
        self._hooks.clear()

    def set(self, event: str, funcs: list[Callable]) -> None:
        self._hooks[event] = list(funcs)

    def get(self, event: str) -> list[Callable]:
        return self._hooks.get(event, [])

    def count(self) -> int:
        return sum(len(v) for v in self._hooks.values())

    def fire(self, event: str, ctx: "ActionContext", **facts) -> bool:
        """Run every hook for ``event`` in order, as ``fn(ctx, HookEvent)``
        carrying ``facts``. Returns ``True`` as soon as one claims the event by
        returning ``True`` — the remaining hooks still run, so a claim never
        silently disables another hook's side effect."""
        claimed = False
        info = HookEvent(event, **facts)
        for func in self.get(event):
            if run_guarded(f"'{event}' hook", func, ctx, info) is True:
                claimed = True
        return claimed


#: The process-wide hook table, populated from the config alongside the actions.
hooks = EventHooks()


class MenuEntry(NamedTuple):
    """One loaded ``MENU_ITEMS`` entry: put ``action`` in each of ``menus``,
    labeled ``label``, enabled per ``when`` (a :data:`MENU_WHEN` key)."""

    action: str
    label: str
    menus: tuple[str, ...]
    when: str


#: The loaded ``MENU_ITEMS``, in the config's order. Rebuilt on reload.
menu_entries: list[MenuEntry] = []


def menu_items(menu: str) -> list[MenuEntry]:
    """The loaded entries that go in ``menu`` (one of :data:`MENUS`)."""
    return [entry for entry in menu_entries if menu in entry.menus]


class LoadResult(NamedTuple):
    """What :func:`load_user_entries` loaded: the warnings, then how many
    entries of each table. ``scheme_overrides`` counts the ``PATH_SCHEMES``
    entries that replace a built-in scheme — the Preview part of a table that
    is otherwise stable."""

    warnings: list
    actions: int
    hooks: int
    sort_keys: int
    filters: int
    image_decoders: int
    path_schemes: int
    lexers: int
    menu_items: int = 0
    scheme_overrides: int = 0
    attributes: int = 0
    layouts: int = 0
    extras: int = 0


def load_user_entries(config, registry=None) -> LoadResult:
    """Install a config's ``ACTIONS``, ``EVENT_HOOKS``, ``SORT_KEYS``,
    ``FILTERS``, ``IMAGE_DECODERS``, ``PATH_SCHEMES`` and ``LEXERS``.

    Every previously loaded user entry is dropped first, so this doubles as the
    reload path: edit the config, reload, and the new definitions replace the old
    ones with no restart and no idempotence contract on the config's part.

    Returns a :class:`LoadResult`. Its warnings are the same kind of non-fatal,
    report-them-all diagnostics the rest of ``validate_config`` produces; a
    warned entry is skipped, never fatal.
    """
    return _process_user_entries(config, registry, apply=True)


def validate_user_entries(config, registry=None) -> list[str]:
    """The warnings :func:`load_user_entries` *would* produce, without loading
    anything — what ``ConfigManager.validate_config`` reports."""
    return _process_user_entries(config, registry, apply=False)[0]


def _process_user_entries(config, registry, apply: bool) -> LoadResult:
    registry = registry if registry is not None else _actions.registry
    if apply:
        registry.unregister_source("user")
        hooks.clear()
        _sort_keys.clear()
        _filters.clear()
        _image_decoders.clear()
        _path_schemes.unregister_source("user")
        _lexers.clear()
        menu_entries.clear()
        _attributes.clear()
        _layouts.clear()

    warnings: list[str] = []
    count = 0
    for name, spec in _items(getattr(config, "ACTIONS", None), "ACTIONS", warnings):
        action, problem = _build_action(name, spec)
        if problem:
            warnings.append(problem)
            continue
        existing = registry.resolve(action.context, action.name)
        override = _override_requested(spec)
        if existing is not None and not existing.is_user and not override:
            warnings.append(
                f"ACTIONS['{name}'] would shadow the built-in action '{name}' in "
                f"context '{action.context}' and was ignored - pass "
                f"{{'func': ..., 'override': True}} if that is intended")
            continue
        if apply:
            registry.register(action, override=True)
        count += 1
    if apply:
        # The user's agent skills (~/.xefm/skills/) as actions skill:<name>,
        # after ACTIONS so a name taken there stays the config's: registered
        # here, before the keymap is built, a KEY_BINDINGS entry reaches one.
        from xefm import agent_skills
        agent_skills.register_actions(registry, agent_skills.found())
        # A theme's action, theme:<name> (#1061), for the built-ins and THEMES.
        from xefm import theme_actions
        theme_actions.register_actions(registry, theme_actions.theme_names(config))

    hook_count = 0
    for event, spec in _items(getattr(config, "EVENT_HOOKS", None), "EVENT_HOOKS", warnings):
        if event not in EVENTS:
            warnings.append(
                f"EVENT_HOOKS['{event}'] is not a known event and was ignored - "
                f"known events: {', '.join(sorted(EVENTS))}")
            continue
        funcs = [spec] if callable(spec) else list(spec) if isinstance(spec, (list, tuple)) else None
        if funcs is None:
            warnings.append(
                f"EVENT_HOOKS['{event}'] must be a function or a list of "
                f"functions, not {type(spec).__name__}")
            continue
        good = [f for f in funcs if callable(f)]
        if len(good) != len(funcs):
            warnings.append(
                f"EVENT_HOOKS['{event}'] contains "
                f"{len(funcs) - len(good)} entr(y/ies) that are not callable; "
                f"they were ignored")
        # Every hook is fn(ctx, event). One written for the old per-event
        # arguments (fn(ctx, pane, old_path, new_path)) would fail on every
        # firing; say so once, here, and leave it out.
        for func in list(good):
            problem = _call_problem(func, 2, "fn(ctx, event)")
            if problem:
                warnings.append(
                    f"EVENT_HOOKS['{event}']: {problem} and was ignored - every "
                    f"hook takes (ctx, event) and reads what happened from "
                    f"the event's attributes")
                good.remove(func)
        if good:
            if apply:
                hooks.set(event, good)
            hook_count += len(good)

    sort_count = 0
    for name, spec in _items(getattr(config, "SORT_KEYS", None), "SORT_KEYS", warnings):
        entry, problem = _build_sort_key(name, spec)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            _sort_keys.register(name, entry["key"], label=entry["label"],
                                explain=entry["explain"], hotkey=entry["hotkey"])
        sort_count += 1

    filter_count = 0
    for name, spec in _items(getattr(config, "FILTERS", None), "FILTERS", warnings):
        entry, problem = _build_filter(name, spec)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            _filters.register(name, match=entry["match"], globs=entry["globs"],
                              label=entry["label"])
        filter_count += 1

    decoder_count = 0
    for name, spec in _items(getattr(config, "IMAGE_DECODERS", None),
                             "IMAGE_DECODERS", warnings):
        entry, problem = _build_image_decoder(name, spec)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            _image_decoders.register(entry["suffix"], entry["open"],
                                     label=entry["label"])
        decoder_count += 1

    scheme_count = scheme_overrides = 0
    for name, spec in _items(getattr(config, "PATH_SCHEMES", None), "PATH_SCHEMES", warnings):
        impl, problem = _build_path_scheme(name, spec)
        if problem:
            warnings.append(problem)
            continue
        if not issubclass(impl, UriPathImpl):
            # Loaded anyway: it worked yesterday, and refusing it would take the
            # user's folder away over a promise, not a fault.
            warnings.append(
                f"PATH_SCHEMES['{name}'] is {impl.__name__}, which does not "
                f"build on xefm.path_base.ReadOnlyPathImpl or UriPathImpl - "
                f"subclassing PathImpl directly is not supported and breaks "
                f"whenever XeFM's storage interface grows")
        if name in _path_schemes.schemes("builtin"):
            scheme_overrides += 1
        if apply:
            _path_schemes.register(name, impl, source="user")
        scheme_count += 1

    lexer_count = 0
    lexer_items = _items(getattr(config, "LEXERS", None), "LEXERS", warnings)
    if lexer_items and not _lexers.PYGMENTS:
        warnings.append("LEXERS was ignored: Pygments is not installed, so "
                        "nothing is syntax-highlighted")
        lexer_items = []
    # Classes before aliases, so '*.dclx': 'dcl' finds the DclLexer registered
    # in the same table whichever line comes first. Without applying, there is
    # no table to find it in: check the classes' own aliases instead.
    lexer_items.sort(key=lambda item: isinstance(item[1], str))
    table_aliases = {a.lower() for _, v in lexer_items if isinstance(v, type)
                     for a in getattr(v, "aliases", ())}
    for pattern, spec in lexer_items:
        problem = _check_lexer(pattern, spec, None if apply else table_aliases)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            _lexers.register(pattern, spec)
        lexer_count += 1

    # After ACTIONS, so an item can name an action the same config defines.
    # Without applying, those are not registered: take their names from the
    # table instead.
    table = getattr(config, "ACTIONS", None)
    own = set(table) if isinstance(table, dict) and not apply else set()
    menu_count = 0
    for name, spec in _items(getattr(config, "MENU_ITEMS", None), "MENU_ITEMS", warnings):
        entry, problem = _build_menu_entry(name, spec, registry, own)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            menu_entries.append(entry)
        menu_count += 1

    attr_count = 0
    attr_names = set(_attributes.BUILTIN)
    for name, spec in _items(getattr(config, "ATTRIBUTES", None), "ATTRIBUTES", warnings):
        attr, problem = _attributes.build(name, spec)
        if problem:
            warnings.append(problem)
            continue
        if apply:
            _attributes.register(attr)
        attr_names.add(name)
        attr_count += 1

    layout_count = 0
    layout_names = {_layouts.DEFAULT}
    for name, spec in _items(getattr(config, "LAYOUTS", None), "LAYOUTS", warnings):
        layout, problem = _layouts.build(name, spec)
        if problem:
            warnings.append(problem)
            continue
        unknown = sorted(n for n in layout.attributes() if n not in attr_names
                         and not _attributes.is_declarable(n))
        if unknown:
            # Loaded anyway: the rest of the layout is fine, and the column
            # appears once the attribute does (an extension enabled later).
            warnings.append(
                f"LAYOUTS['{name}'] names attribute(s) nothing defines: "
                f"{', '.join(unknown)} - those columns are left out"
                f"{_renamed_hint(unknown)}")
        if apply:
            _layouts.register(layout)
        layout_names.add(name)
        layout_count += 1

    if getattr(config, "LAYOUT_RULES", None):
        warnings.append("LAYOUT_RULES is gone: an entry of LAYOUT_EXTRAS says where it "
                        "applies with 'when', and a tab's layout is chosen with "
                        "View > Layout (DEFAULT_LAYOUT for new tabs)")

    default = getattr(config, "DEFAULT_LAYOUT", None) or _layouts.DEFAULT
    if default not in layout_names:
        warnings.append(f"DEFAULT_LAYOUT names '{default}', which LAYOUTS does not "
                        f"define; 'default' is used")
        default = _layouts.DEFAULT
    if apply:
        _layouts.set_default(default)

    # A name an extension or the built-ins already define is overridden key by
    # key: config.py names only what it changes.
    extra_count = 0
    built = [e for e in (_layouts.build_extra(n, spec, source="builtin")[0]
                         for n, spec in _layouts.BUILTIN_EXTRA_SPECS.items()) if e]
    built = {e.name: e for e in built}
    for name, spec in _items(getattr(config, "LAYOUT_EXTRAS", None), "LAYOUT_EXTRAS", warnings):
        if _attributes.is_declarable(name):
            # A tree file's extra, declared when the file is read: kept
            # and merged over it then, key by key.
            if not isinstance(spec, dict):
                warnings.append(f"LAYOUT_EXTRAS['{name}'] must be a dict of the keys it changes")
                continue
            if apply:
                _layouts.override_declared(name, spec)
            extra_count += 1
            continue
        base = _layouts.BUILTIN_EXTRA_SPECS.get(name)
        if base is not None and isinstance(spec, dict):
            spec = {**base, **spec}
        extra, problem = _layouts.build_extra(name, spec)
        if problem:
            warnings.append(problem)
            continue
        unknown = sorted(n for n in extra.attributes() if n not in attr_names
                         and not _attributes.is_declarable(n))
        if unknown:
            warnings.append(
                f"LAYOUT_EXTRAS['{name}'] names attribute(s) nothing defines: "
                f"{', '.join(unknown)} - those are left out"
                f"{_renamed_hint(unknown)}")
        if apply:
            _layouts.register_extra(extra)
        built[name] = extra
        extra_count += 1
    if apply:
        # The sample entry a user format is handed, when the check renders
        # each value — never a real file.
        warnings.extend(_layouts.collisions(
            list(built.values()), lambda: EntryInfo(Path("."))))

    return LoadResult(warnings, count, hook_count, sort_count, filter_count,
                      decoder_count, scheme_count, lexer_count, menu_count,
                      scheme_overrides, attr_count, layout_count, extra_count)


def _renamed_hint(unknown) -> str:
    """A note for an attribute name a release has since renamed."""
    return " ('total_size' is now 'size')" if "total_size" in unknown else ""


def _items(value, label: str, warnings: list[str]):
    """``value.items()`` when it is a dict, nothing (with a warning) otherwise."""
    if value is None:
        return []
    if not isinstance(value, dict):
        warnings.append(f"{label} must be a dictionary, not {type(value).__name__}")
        return []
    return list(value.items())


def _build_menu_entry(name, spec, registry, own: set) -> tuple[MenuEntry | None, str | None]:
    """Validate one ``MENU_ITEMS`` entry, or explain why it cannot be one.

    Where an item goes is a fact XeFM places, not a position the config
    picks: an action's items gather in a group of their own near the foot of
    each menu, in table order, so a menu XeFM later rearranges cannot leave a
    config pointing at a slot that moved."""
    if not isinstance(name, str) or not name:
        return None, f"MENU_ITEMS keys must be action names; ignored {name!r}"
    if not isinstance(spec, dict):
        return None, (f"MENU_ITEMS['{name}'] must be a dict with 'menus' and "
                      f"'label', not {type(spec).__name__}")
    if name not in own and registry.resolve(_actions.FILER, name) is None:
        return None, (f"MENU_ITEMS['{name}'] names no action - define it in "
                      f"ACTIONS, or name a built-in one")
    unknown = sorted(set(spec) - set(TABLE_KEYS["MENU_ITEMS"]))
    if unknown:
        return None, (f"MENU_ITEMS['{name}'] has unknown keys "
                      f"{', '.join(unknown)} - known: "
                      f"{', '.join(sorted(TABLE_KEYS['MENU_ITEMS']))}")
    menus = spec.get("menus")
    if isinstance(menus, str):
        menus = [menus]
    if not isinstance(menus, (list, tuple)) or not menus \
            or not all(m in MENUS for m in menus):
        return None, (f"MENU_ITEMS['{name}'] needs 'menus', a list of "
                      f"{', '.join(MENUS)}")
    label = spec.get("label")
    if not isinstance(label, str) or not label.strip():
        return None, f"MENU_ITEMS['{name}'] needs a 'label', the text the menu shows"
    when = spec.get("when", "always")
    if when not in MENU_WHEN:
        return None, (f"MENU_ITEMS['{name}'] has 'when' {when!r} - known: "
                      f"{', '.join(MENU_WHEN)}")
    return MenuEntry(name, label.strip(), tuple(dict.fromkeys(menus)), when), None


def _build_sort_key(name, spec) -> tuple[dict | None, str | None]:
    """Validate one ``SORT_KEYS`` entry, or explain why it cannot be one.

    Shadowing a built-in mode needs ``"override": True``, as an action does: the
    four built-in names are short and ordinary, and a config that meant to add
    ``"size_then_name"`` and wrote ``"size"`` should hear about it rather than
    quietly redefine what the Size row does."""
    if not isinstance(name, str) or not name:
        return None, f"SORT_KEYS keys must be non-empty strings; ignored {name!r}"
    if callable(spec):
        spec = {"key": spec}
    if not isinstance(spec, dict):
        return None, (f"SORT_KEYS['{name}'] must be a function or a dict with a "
                      f"'key' key, not {type(spec).__name__}")
    func = spec.get("key")
    if not callable(func):
        return None, f"SORT_KEYS['{name}'] has no callable 'key'"
    if name in _sort_keys.BUILTIN_NAMES and not _override_requested(spec):
        return None, (
            f"SORT_KEYS['{name}'] would replace the built-in '{name}' sort and "
            f"was ignored - pass {{'key': ..., 'override': True}} if that is "
            f"intended")
    hotkey = spec.get("hotkey")
    if hotkey is not None:
        hotkey = str(hotkey)[:1].upper()
        if not hotkey.isalpha():
            return None, f"SORT_KEYS['{name}'] has a 'hotkey' that is not a letter"
    return {"label": (str(spec["label"]) if spec.get("label") else None),
            "key": func,
            "explain": (str(spec["explain"]) if spec.get("explain") else None),
            "hotkey": hotkey}, None


def _build_filter(name, spec) -> tuple[dict | None, str | None]:
    """Validate one ``FILTERS`` entry, or explain why it cannot be one.

    Three shorthands collapse into one shape: a callable is a ``match``
    predicate, a string or a list of strings is a ``pattern`` (globs, any one of
    which is enough), and a dict carries either plus a ``label``. There is no
    ``override`` here — unlike a sort mode or an action, a filter name collides
    with nothing built in.
    """
    if not isinstance(name, str) or not name:
        return None, f"FILTERS keys must be non-empty strings; ignored {name!r}"
    if any(c in name for c in _filters.GLOB_CHARS):
        return None, (
            f"FILTERS['{name}'] must not contain the glob characters "
            f"{' '.join(_filters.GLOB_CHARS)} - a filter is remembered under its "
            f"name where a typed pattern is remembered as itself, so a name that "
            f"reads as a pattern could not be told from one; put the glob in "
            f"{{'pattern': '{name}'}} and give the filter a plain name")
    if callable(spec):
        spec = {"match": spec}
    elif isinstance(spec, (str, list, tuple)):
        spec = {"pattern": spec}
    if not isinstance(spec, dict):
        return None, (f"FILTERS['{name}'] must be a function, a pattern, or a "
                      f"dict with a 'match' or 'pattern' key, not "
                      f"{type(spec).__name__}")
    match, pattern = spec.get("match"), spec.get("pattern")
    if match is not None and pattern is not None:
        return None, (f"FILTERS['{name}'] has both 'match' and 'pattern'; a "
                      f"filter is one or the other")
    if match is None and pattern is None:
        return None, f"FILTERS['{name}'] has no 'match' function and no 'pattern'"
    if match is not None and not callable(match):
        return None, f"FILTERS['{name}'] has a 'match' that is not callable"
    globs = None
    if pattern is not None:
        globs = (pattern,) if isinstance(pattern, str) else tuple(pattern)
        if not globs or not all(isinstance(g, str) and g for g in globs):
            return None, (f"FILTERS['{name}'] has a 'pattern' that is not a "
                          f"non-empty string or list of them")
    return {"label": (str(spec["label"]) if spec.get("label") else None),
            "match": match, "globs": globs}, None


def _build_image_decoder(name, spec) -> tuple[dict | None, str | None]:
    """Validate one ``IMAGE_DECODERS`` entry, or explain why it cannot be one.

    The key is a file suffix, normalized the way :mod:`xefm.image_decoders`
    normalizes every suffix it is asked about, so ``'heic'``, ``'.heic'`` and
    ``'.HEIC'`` are one entry and a config need not know which spelling is meant.
    There is no ``override`` here: registering a decoder for a format XeFM
    already reads *is* the statement that yours should be used — that is the only
    way to replace Pillow's reading of one — so asking a second time would be
    asking about the thing the entry says.
    """
    if not isinstance(name, str) or not name.strip():
        return None, f"IMAGE_DECODERS keys must be file suffixes; ignored {name!r}"
    suffix = _image_decoders.normalize(name)
    if len(suffix) < 2 or not suffix[1:].replace(".", "").isalnum():
        return None, (f"IMAGE_DECODERS['{name}'] is not a file suffix - it must "
                      f"read like '.heic', letters and digits after the dot")
    if callable(spec):
        spec = {"open": spec}
    if not isinstance(spec, dict):
        return None, (f"IMAGE_DECODERS['{name}'] must be a function or a dict "
                      f"with an 'open' key, not {type(spec).__name__}")
    func = spec.get("open")
    if not callable(func):
        return None, f"IMAGE_DECODERS['{name}'] has no callable 'open'"
    return {"suffix": suffix, "open": func,
            "label": (str(spec["label"]) if spec.get("label") else None)}, None


def _check_lexer(pattern, spec, table_aliases: set[str] | None) -> str | None:
    """Why one ``LEXERS`` entry cannot be used, or ``None``.

    The key is a file-name pattern as Pygments writes them in a lexer's
    ``filenames`` (``'*.dcl'``, ``'Jenkinsfile'``), or a bare suffix (``'.dcl'``)
    as the other tables take. The value is a Pygments lexer class or the alias of
    one. ``table_aliases`` is set when validating without loading, standing in
    for the classes the same table would have registered first. There is no
    ``override``: naming a pattern Pygments already claims is the way to color it
    differently."""
    if not isinstance(pattern, str) or not pattern.strip():
        return f"LEXERS keys must be file-name patterns like '*.dcl'; ignored {pattern!r}"
    if table_aliases is not None and isinstance(spec, str) \
            and spec.strip().lower() in table_aliases:
        return None
    try:
        _lexers.resolve(spec)
    except ValueError as e:
        return f"LEXERS['{pattern}'] was ignored: {e}"
    return None


def _override_requested(spec) -> bool:
    return isinstance(spec, dict) and bool(spec.get("override"))


def _build_action(name, spec) -> tuple[_actions.Action | None, str | None]:
    """Turn one ``ACTIONS`` entry into an :class:`~xefm.actions.Action`, or
    explain why it cannot be one."""
    if not isinstance(name, str) or not name:
        return None, f"ACTIONS keys must be non-empty strings; ignored {name!r}"
    if callable(spec):
        spec = {"func": spec}
    if not isinstance(spec, dict):
        return None, (f"ACTIONS['{name}'] must be a function or a dict with a "
                      f"'func' key, not {type(spec).__name__}")
    func = spec.get("func")
    if not callable(func):
        return None, f"ACTIONS['{name}'] has no callable 'func'"
    problem = _call_problem(func, 1, "fn(ctx)")
    if problem:
        return None, f"ACTIONS['{name}']: {problem} - an action takes ctx alone"
    context = spec.get("context", _actions.FILER)
    if context not in _actions.CONTEXTS:
        return None, (f"ACTIONS['{name}'] names unknown context '{context}' - "
                      f"known contexts: {', '.join(_actions.CONTEXTS)}")
    if context not in (_actions.FILER, _actions.TERMINAL, _actions.AGENT_CHAT):
        # Deliberate for this version: a user function running inside a viewer
        # would need a per-view API (scroll position, block list, zoom) that has
        # not been designed yet, and shipping a half-one would freeze it by
        # accident. Rebinding a viewer's *built-in* actions is unaffected. The
        # terminal and the drawn agent conversation need no API of their own:
        # ctx.current_screen says which session it is (#951).
        return None, (f"ACTIONS['{name}'] targets context '{context}'; user "
                      f"functions are accepted only in '{_actions.FILER}', "
                      f"'{_actions.TERMINAL}' and '{_actions.AGENT_CHAT}' in this "
                      f"preview (viewer key bindings are rebindable via KEY_BINDINGS)")
    # The action is described the way any Python function is: by its
    # docstring, whose summary line is the one-liner the help dialog and the
    # command palette show, and whose body is the palette's help page. A
    # 'description' entry is read the same way and replaces the docstring
    # whole — for a function that cannot carry one, such as a lambda.
    text = spec.get("description")
    if text is None:
        text = inspect.getdoc(func) or ""
    summary, details = _split_description(str(text))
    return _actions.Action(
        name=name,
        context=context,
        description=summary or f"User action '{name}'",
        default_keys=(),
        func=func,
        source="user",
        details=details,
    ), None


def _split_description(text: str) -> tuple[str, str]:
    """``(summary, details)`` from a description, split the PEP 257 way: the
    first paragraph is the summary — joined onto one line, in case it was
    wrapped — and everything after the first blank line is the details. Used
    alike for a docstring and for an ``ACTIONS`` entry's 'description'."""
    summary, _, details = inspect.cleandoc(text).partition("\n\n")
    return " ".join(summary.split()), details.strip()


def _build_path_scheme(name, spec) -> tuple[type | None, str | None]:
    """Validate one ``PATH_SCHEMES`` entry, or explain why it cannot be one.

    The failures worth catching here are the ones that would otherwise show up
    as something else entirely: an abstract class raises ``TypeError`` from
    whichever pane first tries to list it, and a class whose ``SCHEME``
    disagrees with the key it is registered under builds paths under a prefix
    the registry does not answer to — so its own ``parent`` leaves the folder.
    """
    problem = _path_schemes.validate_scheme(name)
    if problem:
        return None, f"PATH_SCHEMES keys must be schemes: {problem}"

    override = _override_requested(spec)
    if isinstance(spec, dict):
        spec = spec.get("class")

    if not isinstance(spec, type) or not issubclass(spec, PathImpl):
        return None, (f"PATH_SCHEMES['{name}'] must be a PathImpl subclass, or "
                      f"a dict with a 'class' key, not {type(spec).__name__} - "
                      f"see xefm.path_base.ReadOnlyPathImpl")

    missing = sorted(getattr(spec, "__abstractmethods__", ()))
    if missing:
        return None, (f"PATH_SCHEMES['{name}'] cannot be used: "
                      f"{spec.__name__} does not implement "
                      f"{', '.join(missing)}")

    # Built-ins only: on a reload, validate_config checks the new config while
    # the old one's 'user' schemes are still registered, and those are not
    # what this refusal protects.
    if name in _path_schemes.schemes("builtin") and not override:
        return None, (f"PATH_SCHEMES['{name}'] would replace the built-in "
                      f"'{name}://' backend and was ignored - pass "
                      f"{{'class': ..., 'override': True}} if that is intended")

    declared = getattr(spec, "SCHEME", "")
    if declared and declared != name:
        return None, (f"PATH_SCHEMES['{name}'] is {spec.__name__}, whose SCHEME "
                      f"is '{declared}' - a class registered under one scheme "
                      f"cannot build paths under another")
    if not declared:
        # The key already said it. Filling it in beats asking for the same
        # word twice, and a class left with the empty default reports its
        # scheme as '' — which file operations read as "same storage as
        # everything else that forgot".
        if "get_scheme" not in vars(spec):
            spec.SCHEME = name

    return spec, None


def preview_notice(*, hooks: int = 0, image_decoders: int = 0,
                   lexers: int = 0, menu_items: int = 0,
                   scheme_overrides: int = 0, attributes: int = 0,
                   layouts: int = 0, extras: int = 0) -> str | None:
    """The one line a config gets in the log pane when it uses a Preview
    table, or ``None`` when it uses none. ``ACTIONS``, ``SORT_KEYS``,
    ``FILTERS`` and ``PATH_SCHEMES`` (short of replacing a built-in scheme)
    are stable and take no part: a config that keeps to them has nothing to be
    told."""
    parts = [f"{count} {label}" for count, label in (
        (hooks, "event hook(s)"),
        (image_decoders, "image decoder(s)"),
        (lexers, "lexer(s)"),
        (menu_items, "menu item(s)"),
        (attributes, "attribute(s)"),
        (layouts, "layout(s)"),
        (extras, "extra(s)"),
        (scheme_overrides, "built-in scheme override(s)")) if count]
    if not parts:
        return None
    return (f"Customization API {API_VERSION}: {', '.join(parts)} loaded from "
            f"Preview tables - these may change in any release.")


#: The names of the APIs that are Preview — free to change in any release —
#: such as ``xefm.user_api.ActionContext.run_task``, ``config.MENU_ITEMS`` or
#: ``manifest.contributes.menus``. A class's entry covers its members. Each
#: Preview function, method and class also opens its docstring saying so. Set
#: last, so every ``@preview`` in this module is in it; ``xefm.path_base``,
#: imported at the top, has registered its own by then.
PREVIEW_APIS = frozenset(_PREVIEW_APIS)

#: The deprecated APIs, mapped to what to use instead — still working, and
#: removed no earlier than the next minor release, with an ``API_VERSION``
#: bump. Read-only; set last for the same reason as :data:`PREVIEW_APIS`.
DEPRECATED_APIS = MappingProxyType(dict(_DEPRECATED_APIS))
