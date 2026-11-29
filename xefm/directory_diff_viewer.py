"""DirectoryDiffView — recursive side-by-side directory diff for the PuiKit port.

Compares two directories recursively and shows the union of their trees side by
side, each
node classified (only-left, only-right, content-different, contains-difference,
identical) with a centre separator glyph carrying the verdict. Directories
expand/collapse; ``n``/``N`` jump between differences; Enter on a differing file
opens the per-file diff (reusing :func:`xefm.diff_viewer.show_diff_viewer`).

Scanning is **progressive** and breadth-first: on open the viewer scans only the
top level of both roots (so items appear at once), then a background *scanner*
worker pulls directories off a queue level-by-level, inserting nodes into the
shared tree as they're discovered — the tree grows live, top-down. A decoupled
*comparator* worker resolves each two-sided file's content verdict off its own
queue. Both queues are priority queues so **visible / expanded** directories are
scanned first (re-prioritised on scroll / expand / collapse). Tree mutation
happens under a lock and raises a dirty flag; a per-frame tick registered via
``panel.request_animation_ticks`` runs on the main thread and re-renders when the
flag is set, so nothing blocks the UI. Pass ``background=False`` (tests) to scan
synchronously (full walk + one-shot classification).

This module keeps the backend-agnostic scanning/classification logic and renders
via a :class:`~puikit.widgets.base.Widget`, following the
:mod:`xefm.diff_viewer` pattern. Push it with :func:`show_directory_diff_viewer`.
"""

from __future__ import annotations

from xefm import i18n as _i18n
from xefm.i18n import core as _tr

import itertools
import os
import queue
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from puikit.backend import Style, TextAttribute
from puikit.event import Event, EventType
from puikit.panel import Rect
from puikit.text import elide, truncate_to_width
from puikit.widgets import DragBar, show_message_box
from puikit.widgets.base import Widget

from xefm.dir_scan import is_hidden_path
from xefm.external_programs import command_argv, resolve_command
from xefm.path import Path
from xefm.str_format import abbreviate_path, format_size, format_timestamp
from xefm.text_viewer import (MONO, _ScrollBody, _header_bg, draw_status_bar,
                             footer_key, footer_pair, looks_binary,
                             viewer_layer_hints, viewer_pad)
from xefm.binary_compare import ByteComparison, compare_bytes, show_byte_comparison
from xefm.dialog_geometry import animate_viewer_open, close_viewer
from xefm.hint_bar import click_hint, key, note
from xefm.diff_viewer import show_diff_viewer
from xefm.text_dialog import keys_markdown, show_markdown
from xefm import surface_actions
from xefm.actions import DIR_DIFF as _CONTEXT
from xefm.config import (KeyBindings, find_action_for_event,
                         format_key_for_display, get_keys_for_action)
from xefm.file_operations import FileOperationService, compare_mtimes
from xefm.task import TaskManager
from xefm import dir_sync
from xefm import trash as trash_mod
from xefm.choice_dialog import show_choice_dialog


class DifferenceType(Enum):
    """Classification of a node's difference between the two directories."""
    IDENTICAL = "identical"
    ONLY_LEFT = "only_left"
    ONLY_RIGHT = "only_right"
    CONTENT_DIFFERENT = "content_different"
    CONTAINS_DIFFERENCE = "contains_difference"
    PENDING = "pending"  # not yet scanned / compared


#: Centre separator glyph per verdict.
_SEPARATOR = {
    DifferenceType.IDENTICAL: " = ",
    DifferenceType.ONLY_LEFT: " < ",
    DifferenceType.ONLY_RIGHT: " > ",
    DifferenceType.CONTENT_DIFFERENT: " ! ",
    DifferenceType.CONTAINS_DIFFERENCE: " ! ",
    DifferenceType.PENDING: " ? ",
}
#: Verdicts that read as a "difference" (drive next/prev-diff and red tinting).
_IS_DIFF = frozenset({
    DifferenceType.ONLY_LEFT, DifferenceType.ONLY_RIGHT,
    DifferenceType.CONTENT_DIFFERENT, DifferenceType.CONTAINS_DIFFERENCE,
})


@dataclass
class FileInfo:
    """Metadata for a single scanned file or directory."""
    path: Path
    relative_path: str
    is_directory: bool
    size: int
    mtime: float
    is_accessible: bool
    error_message: Optional[str] = None


@dataclass
class TreeNode:
    """A single node in the unified directory tree."""
    name: str
    left_path: Optional[Path]
    right_path: Optional[Path]
    is_directory: bool
    difference_type: DifferenceType
    depth: int
    is_expanded: bool
    children: list["TreeNode"] = field(default_factory=list)
    parent: Optional["TreeNode"] = None
    #: Progressive-scan bookkeeping (background mode). ``children_scanned`` guards
    #: against a directory being scanned twice; ``_hi_pri`` against re-enqueuing
    #: an already-prioritised directory on every scroll.
    children_scanned: bool = False
    content_compared: bool = False
    _hi_pri: bool = False
    #: Each side's modification time as scanned, for the sync plan's "newer on
    #: the target" check — None where the side is absent or unreadable.
    left_mtime: Optional[float] = None
    right_mtime: Optional[float] = None
    #: A file on one side and a directory of the same name on the other: a
    #: difference of its own, never scanned or compared, not expandable, each
    #: side drawn as what it is (``dir_side`` names the directory's side). A
    #: sync never copies one over the other.
    type_mismatch: bool = False
    dir_side: Optional[str] = None
    #: The byte compare behind a two-sided file's verdict, kept so Enter on a
    #: binary file can report it without reading the files again (#631).
    comparison: Optional[ByteComparison] = None

    def is_dir_on(self, side_is_left: bool) -> bool:
        """Whether this node is a directory on that side — which differs from
        :attr:`is_directory` only for a type mismatch."""
        if self.type_mismatch:
            return self.dir_side == ("left" if side_is_left else "right")
        return self.is_directory


#: Scan-task priorities (higher = pulled off the queue first).
_PRIO_IMMEDIATE = 1000  # user just expanded this directory
_PRIO_VISIBLE = 100     # currently in the viewport
_PRIO_NORMAL = 10       # discovered but off-screen


# --- scanning / classification (backend-agnostic) ---------------------------


class DirectoryScanner:
    """Recursively lists a directory into ``{relative_path: FileInfo}``.

    Iterative (stack-based) to avoid deep recursion; records inaccessible entries
    rather than aborting. ``show_hidden`` skips hidden entries when false — a
    dot-name anywhere, plus whatever the platform marks hidden by attribute
    (Windows, issue #284). Supports cancellation via :meth:`cancel` (the
    progressive worker cancels on close)."""

    def __init__(self, show_hidden: bool = True):
        self.show_hidden = show_hidden
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def scan(self, root_path: Path,
             on_progress: Optional[Callable[[int], None]] = None) -> dict[str, FileInfo]:
        files: dict[str, FileInfo] = {}
        stack = [root_path]
        count = 0
        while stack and not self._cancel:
            current = stack.pop()
            try:
                relative = "" if current == root_path else str(current.relative_to(root_path))
                # Keyed with '/' on every platform: the tree splits on it, and a
                # Windows key of 'sub\a.txt' matched no node (Windows names
                # cannot hold a backslash, so the swap loses nothing).
                relative = relative.replace(os.sep, "/")
                try:
                    st = current.stat()
                    is_dir = current.is_dir()
                    info = FileInfo(current, relative, is_dir,
                                    0 if is_dir else st.st_size, st.st_mtime, True)
                except (OSError, PermissionError) as exc:
                    info = FileInfo(current, relative, False, 0, 0.0, False, str(exc))
                if relative:
                    files[relative] = info
                    count += 1
                    if on_progress is not None and count % 50 == 0:
                        on_progress(count)
                if info.is_directory and info.is_accessible:
                    try:
                        for child in current.iterdir():
                            if not self.show_hidden and is_hidden_path(child):
                                continue
                            stack.append(child)
                    except (OSError, PermissionError) as exc:
                        info.is_accessible = False
                        info.error_message = f"Cannot read directory: {exc}"
            except Exception:
                continue
        if on_progress is not None:
            on_progress(count)
        return files

    def scan_level(self, directory: Path) -> dict[str, FileInfo]:
        """List only the *immediate* children of ``directory`` (non-recursive),
        keyed by bare filename. Powers the progressive breadth-first scan: each
        level is scanned on demand so the tree can grow top-down without a full
        upfront walk. Inaccessible entries are recorded, not raised.

        Honours :meth:`cancel` between entries, so a viewer closing mid-listing
        stops rather than stat-ing the rest of a large or remote directory
        (issue #438). The result is then **partial** and the caller must discard
        it — the progressive workers do, via their staleness check. ``iterdir()``
        is a single call and stays uninterruptible."""
        files: dict[str, FileInfo] = {}
        if self._cancel:
            return files
        try:
            children = list(directory.iterdir())
        except (OSError, PermissionError):
            return files
        for child in children:
            if self._cancel:
                return files
            name = child.name
            if not self.show_hidden and is_hidden_path(child):
                continue
            try:
                st = child.stat()
                is_dir = child.is_dir()
                files[name] = FileInfo(child, name, is_dir,
                                       0 if is_dir else st.st_size, st.st_mtime, True)
            except (OSError, PermissionError) as exc:
                files[name] = FileInfo(child, name, False, 0, 0.0, False, str(exc))
        return files


class DiffEngine:
    """Builds the unified tree from two scan dictionaries and classifies it.

    With ``compare_content=False`` two-sided files are left ``PENDING`` (their
    content comparison is deferred to the progressive comparison phase) and
    directories summarise their children — so the tree structure appears before
    any file is read."""

    def __init__(self, left_files: dict[str, FileInfo], right_files: dict[str, FileInfo],
                 compare_content: bool = True):
        self.left_files = left_files
        self.right_files = right_files
        self.compare_content = compare_content

    def build_tree(self) -> TreeNode:
        root = TreeNode("", None, None, True, DifferenceType.IDENTICAL, 0, True)
        for relative in sorted(set(self.left_files) | set(self.right_files)):
            self._add_path(root, relative)
        self._sort(root)
        self._classify(root)
        return root

    def _add_path(self, root: TreeNode, relative_path: str) -> None:
        node = root
        current_path = ""
        parts = relative_path.split("/")
        for i, part in enumerate(parts):
            current_path = f"{current_path}/{part}" if current_path else part
            existing = next((c for c in node.children if c.name == part), None)
            if existing is not None:
                if existing.type_mismatch:
                    return  # the directory side's contents are not compared
                node = existing
                continue
            left = self.left_files.get(current_path)
            right = self.right_files.get(current_path)
            is_last = i == len(parts) - 1
            is_dir = (not is_last
                      or bool(left and left.is_directory)
                      or bool(right and right.is_directory))
            child = TreeNode(part, left.path if left else None, right.path if right else None,
                             is_dir, DifferenceType.IDENTICAL, node.depth + 1, False,
                             parent=node)
            _record_sides(child, left, right)
            node.children.append(child)
            node = child

    def _sort(self, node: TreeNode) -> None:
        node.children.sort(key=lambda c: (not c.is_directory, c.name.lower()))
        for child in node.children:
            self._sort(child)

    def _classify(self, node: TreeNode) -> None:
        for child in node.children:
            self._classify(child)
        node.difference_type = self.classify_node(node)

    def classify_node(self, node: TreeNode) -> DifferenceType:
        if node.type_mismatch:
            return DifferenceType.CONTENT_DIFFERENT
        if node.depth > 0:
            exists_left = node.left_path is not None
            exists_right = node.right_path is not None
            if exists_left and not exists_right:
                return DifferenceType.ONLY_LEFT
            if exists_right and not exists_left:
                return DifferenceType.ONLY_RIGHT
            if not node.is_directory:
                if not self.compare_content:
                    return DifferenceType.PENDING
                node.comparison = self.compare_file_bytes(node.left_path,
                                                          node.right_path)
                return (DifferenceType.IDENTICAL if node.comparison.identical
                        else DifferenceType.CONTENT_DIFFERENT)
        return summarize_directory(node)

    @staticmethod
    def compare_file_bytes(left_path: Path, right_path: Path) -> ByteComparison:
        """Byte comparison of two files (size check first, then chunks), with
        the offset of the first difference — see :func:`compare_bytes`."""
        return compare_bytes(left_path, right_path)

    @staticmethod
    def compare_file_content(left_path: Path, right_path: Path) -> bool:
        """Byte-equality of two files; unreadable counts as different."""
        return compare_bytes(left_path, right_path).identical


def _record_sides(node: TreeNode, left: Optional[FileInfo],
                  right: Optional[FileInfo]) -> None:
    """Copy what the scan learned about each side onto ``node``: the mtimes,
    and whether the two sides disagree on being a directory."""
    if left is not None:
        node.left_mtime = left.mtime if left.is_accessible else None
    if right is not None:
        node.right_mtime = right.mtime if right.is_accessible else None
    if left is not None and right is not None:
        node.type_mismatch = left.is_directory != right.is_directory
        if node.type_mismatch:
            # Neither a directory to descend nor a file to compare (#603).
            node.is_directory = False
            node.dir_side = "left" if left.is_directory else "right"
            node.children = []


def summarize_directory(node: TreeNode) -> DifferenceType:
    """A directory's (or the root's) verdict from its children: any real
    difference → contains-difference; else any pending child → pending; else
    identical."""
    has_difference = has_pending = False
    for child in node.children:
        if child.difference_type == DifferenceType.PENDING:
            has_pending = True
        elif child.difference_type != DifferenceType.IDENTICAL:
            has_difference = True
            break
    if has_difference:
        return DifferenceType.CONTAINS_DIFFERENCE
    if not has_pending:
        return DifferenceType.IDENTICAL
    return DifferenceType.PENDING


# --- rendering / interaction (PuiKit widget) ---------------------------------

#: Foreground for a node that differs (only-one-side / content-different).
_DIFF_FG = (222, 120, 110)
#: Horizontal base units reserved per tree depth level (the connector column).
_INDENT = 2
#: GUI/vector disclosure chevron: reserved column width, and the gap between the
#: chevron and the label, both in base units. The chevron fills the column; the
#: gap gives the name breathing room (the grid path keeps the ▸/▾ glyph instead).
_CHEVRON_W = 1.1
_CHEVRON_GAP = 0.4
#: Minimum width (base units) either pane may be shrunk to by the split drag.
_MIN_PANE = 8
#: Width (base units) of the centre gutter / splitter band holding the verdict
#: glyphs. Wide enough to read as a bar, not a hairline.
_GUTTER_W = 3
#: Max seconds between two clicks on the same row to count as a double-click.
_DOUBLE_CLICK_S = 0.4


def _mix(a: tuple, b: tuple, t: float) -> tuple:
    """Linear blend of two RGB colors, ``t`` in [0, 1] toward ``b``."""
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


class DirectoryDiffView(Widget):
    """Full-window modal recursive directory diff. Construct via
    :func:`show_directory_diff_viewer`."""

    focusable = True

    #: Class-level defaults for the sync plan state (set per instance in
    #: __init__), so a view built without it — tests use ``__new__`` — still
    #: flattens and draws.
    _plan = None
    _diff_only = False

    _MOUSE = frozenset({
        EventType.MOUSE_DOWN, EventType.MOUSE_UP,
        EventType.MOUSE_CLICK, EventType.MOUSE_DRAG,
    })

    def __init__(self, left_path: Path, right_path: Path, show_hidden: bool = True,
                 background: bool = True, config: Any = None, monitor: Any = None):
        self.left_path = left_path
        self.right_path = right_path
        self.show_hidden = show_hidden
        self._config = config
        # File-op keys resolve through the same config-driven KeyBindings the main
        # file manager uses (C / M / K / DELETE / E / V), so bindings stay in one
        # place; the copy/move/delete engine and progress dialog are the shared
        # FileOperationService. ``background`` doubles as the ops' sync/async flag
        # (tests construct with background=False → deterministic inline ops).
        self._keys = KeyBindings(config.KEY_BINDINGS) if config is not None else None
        #: Viewer-local action handlers, built on first key (see _handlers_table).
        self._handlers: dict | None = None
        self._fileops = FileOperationService(config, monitor=monitor) if config is not None else None
        self._op_background = background
        self._panel: Any = None
        # An empty tree until the worker's first build; navigation state.
        self.root = TreeNode("", None, None, True, DifferenceType.PENDING, 0, True)
        self.visible: list[TreeNode] = []
        self.cursor = 0
        self.top = 0.0
        self.active = "left"
        self._view_h = 1
        self._body_widget: Optional[_ScrollBody] = None
        # Chrome bars fill the window; text and row columns inset (see draw). _pad
        # is the resolved inset, cached for row/column pointer hit-testing.
        self._pad = (0.0, 0.0)
        # Movable centre split: fraction of the content width given to the left
        # pane. Draggable by the gutter; nudged by ``[`` / ``]``. The shared
        # DragBar carries the grab mechanics (offset-preserving drag, hover dwell,
        # and the neutral band brighten) so the gutter feels identical to the main
        # window's footer divider, which delegates to the same helper.
        self._split_ratio = 0.5
        self._resizable = False       # set each draw once geometry is known
        self._drag = DragBar()
        self._avail = 2               # content width (excludes gutter/scrollbar)
        # Double-click bookkeeping (no backend click-count; detect by time+row).
        self._last_click_row = -1
        self._last_click_t = 0.0
        # Nested modals (confirm boxes, the per-file diff) must sit *above* this
        # full-window layer; show_directory_diff_viewer raises it to (push z + 10).
        self._child_z = 90
        # Progressive-scan state shared with the worker threads. ``_lock`` guards
        # all tree mutation + reflow; ``visible`` is swapped atomically so draw
        # reads it lock-free. ``_dirty`` requests a main-thread re-render.
        self._lock = threading.RLock()
        self._dirty = True
        self._scanning = True
        self._cancel = False
        self._scanners: list[DirectoryScanner] = []
        self._phase = "scan"
        # Breadth-first directory-scan queue and decoupled file-comparison queue.
        # Both are priority queues holding ``(-priority, seq, node)`` — the seq
        # keeps items unique so ``TreeNode``s are never compared, and negating the
        # priority turns the min-heap into "highest priority first".
        self._scan_q: queue.PriorityQueue = queue.PriorityQueue()
        self._cmp_q: queue.PriorityQueue = queue.PriorityQueue()
        self._seq = itertools.count()
        # Which scan run owns the state above. A rescan bumps it and hands the
        # next coordinator fresh queues; everything still running under the old
        # number is stale and stops touching the view (see _stale).
        self._run = 0
        # Progress counters surfaced in the footer / status screen.
        self._scanned = 0        # files + dirs discovered
        self._dirs_scanned = 0   # directories whose level has been listed
        self._dirs_total = 0     # directories queued for scanning
        self._compared = 0
        self._compare_total = 0
        self._thread: Optional[threading.Thread] = None  # the coordinator
        self._workers: list[threading.Thread] = []       # scanner + comparator
        # A rescan (after copy/delete) restores the prior expansion + cursor
        # across the freshly built tree so the user keeps their place.
        self._restore_expanded: Optional[set[str]] = None
        self._restore_cursor_path: Optional[str] = None
        #: The open sync plan (#560), or None. While one is open the verdict
        #: gutter shows each node's action instead of its verdict.
        self._plan: Optional[dir_sync.SyncPlan] = None
        #: Hide identical nodes, so a large tree shows only what differs.
        self._diff_only = False
        if background:
            self._start_coordinator()
        else:
            self._scan_sync()

    # --- synchronous scan (tests) --------------------------------------------

    def _scan_sync(self) -> None:
        """Full recursive walk + one-shot classification, for ``background=False``
        (deterministic tests). Converges to the same finished tree the background
        workers produce, then finalises (restore on rescan; else collapsed)."""
        left_scanner = DirectoryScanner(self.show_hidden)
        right_scanner = DirectoryScanner(self.show_hidden)
        self._scanners = [left_scanner, right_scanner]
        left_files = left_scanner.scan(self.left_path)
        right_files = right_scanner.scan(self.right_path)
        with self._lock:
            self.root = DiffEngine(left_files, right_files, compare_content=True).build_tree()
            # The tree is fully built, so no branch needs an on-expand lazy scan.
            self.root.children_scanned = True
            for node in self._iter_nodes(self.root):
                if node.is_directory:
                    node.children_scanned = True
            self._scanned = len(left_files) + len(right_files)
            self._compared = self._compare_total = sum(
                1 for n in self._iter_nodes(self.root)
                if not n.is_directory and not n.type_mismatch
                and n.left_path is not None and n.right_path is not None)
            self._finalize_locked()
            self._dirty = True
            self._scanning = False

    # --- progressive background scanning -------------------------------------

    def _enqueue_scan(self, node: TreeNode, priority: int) -> None:
        self._scan_q.put((-priority, next(self._seq), node))

    def _enqueue_cmp(self, node: TreeNode, priority: int) -> None:
        self._cmp_q.put((-priority, next(self._seq), node))

    def _stale(self, run: int) -> bool:
        """Whether a scan run has been cancelled or superseded by a rescan. Every
        background step asks this before it touches the view: ``_cancel`` alone
        cannot answer it, because a rescan clears that flag for its own run while
        the previous run's threads are still finishing (issue #429)."""
        return self._cancel or run != self._run

    def _start_coordinator(self) -> None:
        """Spawn the coordinator for the current run, handing it the queues and
        the :class:`DirectoryScanner` that run owns, so a later rescan swapping in
        fresh ones cannot reach it. Registering the scanner is what gives
        ``cancel()`` something to cancel: the listing in flight stops between
        entries instead of running to completion (issue #438)."""
        lister = DirectoryScanner(self.show_hidden)
        self._scanners = [lister]
        self._thread = threading.Thread(
            target=self._scan_coordinator, daemon=True,
            args=(self._run, self._scan_q, self._cmp_q, lister))
        self._thread.start()

    def _scan_coordinator(self, run: int, scan_q: queue.PriorityQueue,
                          cmp_q: queue.PriorityQueue, lister: DirectoryScanner) -> None:
        """Background driver (the joinable thread). Scans the roots' top level so
        items appear immediately, starts the scanner + comparator workers, waits
        for both queues to drain (breadth-first, visible-first), then finalises.

        The queues and the lister arrive as arguments rather than being read off
        ``self`` each time: this run's threads must live and die on the set they
        started with, whatever a rescan has since installed. One lister serves the
        whole run — it holds nothing but ``show_hidden`` and its cancel flag, and
        the seed finishes before the worker that follows it starts."""
        try:
            self._seed_root(run, lister)
            if self._stale(run):
                return
            scanner = threading.Thread(target=self._scanner_worker, daemon=True,
                                       args=(run, scan_q, lister))
            comparator = threading.Thread(target=self._comparator_worker, daemon=True,
                                          args=(run, cmp_q))
            self._workers = [scanner, comparator]
            scanner.start()
            comparator.start()
            scan_q.join()                # every directory level listed
            if self._stale(run):
                return
            self._phase = "compare"
            cmp_q.join()                 # every two-sided file compared
        finally:
            # Dirty *before* clearing scanning so the tick paints the final state
            # before it unregisters (see _tick). A superseded run leaves all of
            # this to the run that replaced it.
            with self._lock:
                if run == self._run:
                    if not self._cancel:
                        self._finalize_locked()
                    self._dirty = True
                    self._scanning = False

    def _seed_root(self, run: int, lister: DirectoryScanner) -> None:
        """Build the top level of the unified tree (both roots' immediate
        children) and queue every two-sided subdirectory for background scanning."""
        left = lister.scan_level(self.left_path)
        right = lister.scan_level(self.right_path)
        with self._lock:
            if self._stale(run):          # a rescan already seeded its own root
                return
            self.root = TreeNode("", self.left_path, self.right_path, True,
                                 DifferenceType.PENDING, 0, True)
            self.root.children_scanned = True
            self._insert_children_locked(self.root, left, right)
            self._reflow_locked()
            self._dirty = True

    def _scanner_worker(self, run: int, q: queue.PriorityQueue,
                        lister: DirectoryScanner) -> None:
        """Pull directories off this run's scan queue and list one level each,
        enqueuing child directories (breadth-first) and file comparisons as it
        goes. ``q`` is the queue the run started with, so ``get`` and
        ``task_done`` always name the same object (issue #429); once the run is
        stale the loop just drains it — its ``join`` is waiting on that — and
        leaves the tree to whoever superseded it."""
        while self._scanning or run != self._run:
            try:
                _, _, node = q.get(timeout=0.1)
            except queue.Empty:
                if self._stale(run):
                    return
                continue
            try:
                if not self._stale(run):
                    self._scan_node(node, run, lister)
            finally:
                q.task_done()

    def _scan_node(self, node: TreeNode, run: int, lister: DirectoryScanner) -> None:
        with self._lock:
            if node.children_scanned or self._stale(run):
                return
            node.children_scanned = True      # claim it so duplicates skip
            left_root, right_root = node.left_path, node.right_path
        left = lister.scan_level(left_root) if left_root else {}
        right = lister.scan_level(right_root) if right_root else {}
        with self._lock:
            # A cancelled listing returns a partial level, so this check is what
            # keeps it out of the tree (see DirectoryScanner.scan_level).
            if self._stale(run):
                return
            self._insert_children_locked(node, left, right)
            self._dirs_scanned += 1
            # Reflow only if this directory's new children are actually on screen.
            if node.is_expanded and self._rendered_locked(node):
                self._reflow_locked()
            self._dirty = True

    def _comparator_worker(self, run: int, q: queue.PriorityQueue) -> None:
        """Resolve two-sided files' content verdicts off this run's comparison
        queue, decoupled from directory scanning so neither blocks the other.
        Same queue discipline as :meth:`_scanner_worker`: a file compare cannot
        be interrupted mid-read, so this thread may well outlive the rescan that
        retired it, and must not report into the run that replaced it."""
        while self._scanning or run != self._run:
            try:
                _, _, node = q.get(timeout=0.1)
            except queue.Empty:
                if self._stale(run):
                    return
                continue
            try:
                if not self._stale(run):
                    self._compare_node(node, run)
            finally:
                q.task_done()

    def _compare_node(self, node: TreeNode, run: int) -> None:
        if node.left_path is None or node.right_path is None:
            return
        comparison = DiffEngine.compare_file_bytes(node.left_path, node.right_path)
        with self._lock:
            if self._stale(run):
                return
            node.comparison = comparison
            node.difference_type = (DifferenceType.IDENTICAL if comparison.identical
                                    else DifferenceType.CONTENT_DIFFERENT)
            node.content_compared = True
            self._compared += 1
            self._reclassify_ancestors_locked(node)
            self._dirty = True

    # --- incremental tree mutation (call under _lock) ------------------------

    def _insert_children_locked(self, parent: TreeNode,
                                left: dict[str, FileInfo],
                                right: dict[str, FileInfo]) -> None:
        """Merge a freshly scanned level into ``parent``: create/attach new child
        nodes, classify them (queuing follow-up scans/comparisons), re-sort, and
        re-summarise the ancestor chain."""
        existing = {c.name: c for c in parent.children}
        for name in set(left) | set(right):
            li, ri = left.get(name), right.get(name)
            child = existing.get(name)
            if child is not None:
                if li is not None:
                    child.left_path = li.path
                if ri is not None:
                    child.right_path = ri.path
                _record_sides(child, li, ri)
                continue
            is_dir = bool((li and li.is_directory) or (ri and ri.is_directory))
            child = TreeNode(name, li.path if li else None, ri.path if ri else None,
                             is_dir, DifferenceType.PENDING, parent.depth + 1, False,
                             parent=parent)
            _record_sides(child, li, ri)
            parent.children.append(child)
            self._classify_new_locked(child)
        parent.children.sort(key=lambda c: (not c.is_directory, c.name.lower()))
        self._scanned += len(left) + len(right)
        # Re-summarise the scanned directory itself (an empty two-sided directory
        # has no children to trigger a later reclassify, so resolve it now) and
        # its ancestors.
        self._reclassify_self_and_ancestors_locked(parent)

    def _classify_new_locked(self, node: TreeNode) -> None:
        """Assign a newly created node's initial verdict and queue any follow-up
        work: two-sided directories go on the scan queue, two-sided files on the
        comparison queue; one-sided nodes are already fully classified."""
        left = node.left_path is not None
        right = node.right_path is not None
        if node.type_mismatch:
            # A file against a directory differs, whatever either holds.
            node.difference_type = DifferenceType.CONTENT_DIFFERENT
        elif left and not right:
            node.difference_type = DifferenceType.ONLY_LEFT
        elif right and not left:
            node.difference_type = DifferenceType.ONLY_RIGHT
        elif node.is_directory:
            node.difference_type = DifferenceType.PENDING
            self._dirs_total += 1
            self._enqueue_scan(node, _PRIO_NORMAL)
        else:
            node.difference_type = DifferenceType.PENDING
            self._compare_total += 1
            self._enqueue_cmp(node, _PRIO_NORMAL)

    def _reclassify_ancestors_locked(self, node: TreeNode) -> None:
        """Re-summarise every two-sided directory (and the root) strictly *above*
        ``node``, so PENDING ancestors flip to identical / contains-difference as
        leaves resolve."""
        self._resummarize_chain_locked(node.parent)

    def _reclassify_self_and_ancestors_locked(self, node: TreeNode) -> None:
        """Like :meth:`_reclassify_ancestors_locked` but starting at ``node``
        itself (used after scanning a directory's level)."""
        self._resummarize_chain_locked(node)

    @staticmethod
    def _resummarize_chain_locked(node: Optional[TreeNode]) -> None:
        while node is not None:
            two_sided = node.left_path is not None and node.right_path is not None
            if node.depth == 0 or two_sided:
                node.difference_type = summarize_directory(node)
            node = node.parent

    def _rendered_locked(self, node: TreeNode) -> bool:
        """True if every ancestor of ``node`` is expanded (so ``node`` and its
        children currently contribute to the flattened ``visible`` list)."""
        cur = node.parent
        while cur is not None and cur.depth > 0:
            if not cur.is_expanded:
                return False
            cur = cur.parent
        return True

    def _finalize_locked(self) -> None:
        """One-shot tree finish (both scan paths). Directories stay collapsed —
        only the root is open (the user drills down themselves). A
        rescan restores the pre-rescan expansion + cursor so the user keeps their
        place across a copy/delete."""
        if self._restore_expanded is not None:
            self._restore_expansion(self._restore_expanded)
            self._restore_expanded = None
        self._reflow_locked()
        if self._restore_cursor_path is not None:
            self._restore_cursor(self._restore_cursor_path)
            self._restore_cursor_path = None

    def _lazy_scan(self, node: TreeNode) -> None:
        """Scan a directory's single level on the main thread (used when the
        background pass has already finished — one-sided branches are scanned
        on demand as the user drills into them)."""
        left = (DirectoryScanner(self.show_hidden).scan_level(node.left_path)
                if node.left_path else {})
        right = (DirectoryScanner(self.show_hidden).scan_level(node.right_path)
                 if node.right_path else {})
        with self._lock:
            node.children_scanned = True
            self._insert_children_locked(node, left, right)

    def _update_priorities(self) -> None:
        """Re-enqueue viewport directories at higher priority so what the user is
        looking at fills in first (called on scroll / expand / collapse). The
        scanner dedups via ``children_scanned``; ``_hi_pri`` bounds re-enqueues to
        one per node."""
        if not self._scanning:
            return
        first = int(self.top)
        for node in self.visible[first:first + self._view_h]:
            # Two-sided directories only — they're already queued (at NORMAL), so
            # this just bumps the on-screen ones ahead. One-sided branches stay
            # lazy (scanned on expand), so touching them here would skew progress.
            if (node.is_directory and not node.children_scanned and not node._hi_pri
                    and node.left_path is not None and node.right_path is not None):
                node._hi_pri = True
                self._enqueue_scan(node, _PRIO_VISIBLE)

    def _tick(self) -> bool:
        """Animation-tick callback (main thread): re-render when the worker has
        flagged a change; keep ticking while the scan runs."""
        if self._cancel:
            return False
        if self._dirty:
            self._dirty = False
            if self._panel is not None:
                self._panel.render()
        return self._scanning or self._dirty

    def join(self, timeout: float = 5.0) -> None:
        """Block until the background scan finishes (tests / teardown)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def cancel(self) -> None:
        """Stop the current run: the flag the threads poll, plus the listers they
        are inside right now — a directory level can be a network round trip, and
        the flag alone is only read between levels (issue #438)."""
        self._cancel = True
        for scanner in self._scanners:
            scanner.cancel()

    def _restart_scan(self) -> None:
        """Re-run the scan after a copy/delete, preserving the expanded set and
        the focused node so the user keeps their place."""
        self._restore_expanded = self._save_expansion()
        node = self._current()
        self._restore_cursor_path = self._node_rel_path(node) if node is not None else None
        # Retire the old run rather than waiting for it: this is the UI thread,
        # and a comparator part-way through a large file cannot be interrupted,
        # so joining it would freeze the view for as long as that read takes. The
        # new run number is what makes the old threads harmless — they hold their
        # own queues and stop reporting into the view (see _stale). cancel() also
        # cuts short the level the old run is listing, before _start_coordinator
        # registers a fresh lister for the new one.
        self.cancel()
        with self._lock:
            self._run += 1
            self._cancel = False
            self._scanning = True
            self._dirty = True
            self._phase = "scan"
            self._scan_q = queue.PriorityQueue()
            self._cmp_q = queue.PriorityQueue()
            self._scanned = self._dirs_scanned = self._dirs_total = 0
            self._compared = self._compare_total = 0
            self._workers = []
        self._start_coordinator()   # installs this run's lister in _scanners
        if self._panel is not None:
            self._panel.request_animation_ticks(self._tick)

    # --- tree state ----------------------------------------------------------

    def _iter_nodes(self, node: TreeNode) -> Iterator[TreeNode]:
        for child in node.children:
            yield child
            yield from self._iter_nodes(child)

    def _node_rel_path(self, node: TreeNode) -> str:
        """The node's path relative to the compared roots (``sub/a.txt``)."""
        parts: list[str] = []
        cur: Optional[TreeNode] = node
        while cur is not None and cur.depth > 0:
            parts.append(cur.name)
            cur = cur.parent
        return "/".join(reversed(parts))

    def _save_expansion(self) -> set[str]:
        expanded: set[str] = set()
        for node in self._iter_nodes(self.root):
            if node.is_directory and node.is_expanded:
                expanded.add(self._node_rel_path(node))
        return expanded

    def _restore_expansion(self, expanded: set[str]) -> None:
        for node in self._iter_nodes(self.root):
            if node.is_directory:
                node.is_expanded = self._node_rel_path(node) in expanded

    def _restore_cursor(self, rel_path: str) -> None:
        for i, node in enumerate(self.visible):
            if self._node_rel_path(node) == rel_path:
                self.cursor = i
                self._ensure_cursor_visible()
                return

    def _reflow(self) -> None:
        with self._lock:
            self._reflow_locked()

    def _reflow_locked(self) -> None:
        """Rebuild the flattened visible list (call under ``_lock``); assigns
        ``visible`` atomically so a concurrent draw sees a consistent list."""
        flat: list[TreeNode] = []
        self._flatten(self.root, flat)
        self.visible = flat
        if self.cursor >= len(flat):
            self.cursor = max(0, len(flat) - 1)

    def _flatten(self, node: TreeNode, out: list[TreeNode]) -> None:
        if node.depth > 0:
            if self._diff_only and node.difference_type == DifferenceType.IDENTICAL:
                return
            out.append(node)
        if node.is_expanded:
            for child in node.children:
                self._flatten(child, out)

    def _connector_chain(self, node: TreeNode) -> list[TreeNode]:
        """The ancestor chain from the top ancestor down to ``node`` (length ==
        ``node.depth``); each entry's ``parent`` owns the sibling list a connector
        column represents. Drives the drawn connector lines (vector) and the
        box-drawing skeleton (grid)."""
        nodes: list[TreeNode] = []
        cur: Optional[TreeNode] = node
        while cur is not None and cur.depth > 0:
            nodes.insert(0, cur)
            cur = cur.parent
        return [n for n in nodes if n.parent is not None]

    @staticmethod
    def _present_on_side(node: Optional[TreeNode], side_is_left: bool) -> bool:
        """Whether ``node`` exists on the given side (so a connector bar for its
        child list is meaningful there). The synthetic root (depth 0) holds no
        paths but is the shared container both panes derive from, so it counts as
        present on both sides; a directory missing on this side returns False."""
        if node is None:
            return False
        if node.depth == 0:
            return True
        return (node.left_path if side_is_left else node.right_path) is not None

    def _present_sibling_after(self, node: TreeNode, side_is_left: bool) -> bool:
        """Whether a sibling ordered after ``node`` is present on this side — i.e.
        the parent's connector line continues below ``node``'s row here."""
        parent = node.parent
        if parent is None:
            return False
        seen = False
        for sib in parent.children:
            if sib is node:
                seen = True
            elif seen and self._present_on_side(sib, side_is_left):
                return True
        return False

    def _present_sibling_before(self, node: TreeNode, side_is_left: bool) -> bool:
        """Whether a sibling ordered before ``node`` is present on this side — i.e.
        the parent's connector line has already started above ``node``'s row."""
        parent = node.parent
        if parent is None:
            return False
        for sib in parent.children:
            if sib is node:
                return False
            if self._present_on_side(sib, side_is_left):
                return True
        return False

    def _tree_lines(self, node: TreeNode, *, branch: bool, side_is_left: bool) -> str:
        """Box-drawing prefix showing ``node``'s place in the tree on the given
        side. Each level draws its column only where that level's sibling line
        actually spans this row on this side — a present sibling both above and
        below — so an absent subtree, and any leading/trailing run of absent rows,
        draw no floating skeleton. With ``branch`` the node's own level adds a
        ├─/└─ elbow (the present-side render); without it (a missing node) that
        level is a bare bar or blank like the ancestors."""
        if node.depth == 0:
            return ""
        chain = self._connector_chain(node)
        depth = len(chain)
        out = []
        for i, anc in enumerate(chain):
            if not self._present_on_side(anc.parent, side_is_left):
                out.append("  ")  # this level's sibling list is absent here
                continue
            after = self._present_sibling_after(anc, side_is_left)
            if i == depth - 1 and branch:
                out.append("├─" if after else "└─")
            else:
                # Root's spine reaches up to the pane header (the parent dir), so
                # its top-level line "starts" above even a leading absent row.
                before = (anc.parent.depth == 0
                          or self._present_on_side(anc, side_is_left)
                          or self._present_sibling_before(anc, side_is_left))
                out.append("│ " if (after and before) else "  ")
        return "".join(out)

    # --- navigation ----------------------------------------------------------

    def _clamp_scroll(self) -> None:
        self.top = max(0.0, min(self.top, float(max(0, len(self.visible) - self._view_h))))

    def _ensure_cursor_visible(self) -> None:
        top = int(self.top)
        if self.cursor < top:
            self.top = float(self.cursor)
        elif self.cursor >= top + self._view_h:
            self.top = float(self.cursor - self._view_h + 1)
        self._clamp_scroll()

    # The scanner and comparator workers swap in a new ``visible`` list as
    # they classify nodes, and with differences-only on it can get shorter.
    # So a handler on the UI thread takes the list once and uses only that,
    # as _draw_rows does: read twice, it can raise IndexError in between.

    def _move_cursor(self, delta: int) -> None:
        rows = self.visible
        if not rows:
            return
        self.cursor = max(0, min(self.cursor + delta, len(rows) - 1))
        self._ensure_cursor_visible()

    def _current(self) -> Optional[TreeNode]:
        rows, cursor = self.visible, self.cursor
        if 0 <= cursor < len(rows):
            return rows[cursor]
        return None

    def _row_of(self, node: TreeNode) -> Optional[int]:
        """``node``'s row in the visible list, or None when it is not shown."""
        try:
            return self.visible.index(node)
        except ValueError:
            return None

    def _toggle(self, expand: Optional[bool] = None) -> None:
        """Expand/collapse the focused directory. ``expand`` forces a direction;
        None toggles. Preserves the focused node across the reflow."""
        node = self._current()
        if node is None or not node.is_directory:
            return
        node.is_expanded = (not node.is_expanded) if expand is None else expand
        # Expanding a not-yet-scanned directory (a one-sided branch, or one still
        # queued): pull it in now. During the background pass a scanner worker
        # handles it at top priority; once idle, scan the single level inline.
        if node.is_expanded and not node.children_scanned:
            if self._scanning:
                self._dirs_total += 1
                self._enqueue_scan(node, _PRIO_IMMEDIATE)
            else:
                self._lazy_scan(node)
        self._reflow()
        row = self._row_of(node)
        if row is not None:
            self.cursor = row
        self._ensure_cursor_visible()
        self._update_priorities()

    def _step_diff(self, delta: int) -> None:
        """Move the cursor to the next/previous node that is a difference."""
        rows = self.visible
        n = len(rows)
        if n == 0:
            return
        for step in range(1, n + 1):
            idx = (self.cursor + delta * step) % n
            if rows[idx].difference_type in _IS_DIFF:
                self.cursor = idx
                self._ensure_cursor_visible()
                return

    def _open_file_diff(self) -> None:
        """Enter/`d` on a two-sided differing file opens the per-file diff — or,
        when either side is binary, reports the byte compare in a message box,
        from the verdict already held when there is one (#631)."""
        node = self._current()
        if node is not None and node.type_mismatch:
            self._notify(_tr.message("dir_diff.type_mismatch"))
            return
        if (node is not None and not node.is_directory
                and node.left_path is not None and node.right_path is not None
                and self._panel is not None):
            if looks_binary(node.left_path) or looks_binary(node.right_path):
                tasks = self._fileops.tasks if self._fileops is not None else TaskManager()
                show_byte_comparison(self._panel, tasks, node.left_path, node.right_path,
                                     config=self._config, z=self._child_z,
                                     background=self._op_background,
                                     known=node.comparison)
                return
            show_diff_viewer(self._panel, node.left_path, node.right_path, z=self._child_z,
                             on_edited=self._restart_scan)

    # --- file operations across sides ----------------------------------------

    def _active_side_path(self, node: TreeNode) -> Optional[Path]:
        return node.left_path if self.active == "left" else node.right_path

    def _opposite_root(self) -> Path:
        return self.right_path if self.active == "left" else self.left_path

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.render()

    def _notify(self, message: str, title: str | None = None) -> None:
        if self._panel is not None:
            show_message_box(self._panel, message, title=title or _tr.title("dir_diff.title"),
                             icon="info", z=self._child_z)

    def _mirror_dest_dir(self, node: TreeNode) -> Path:
        """The directory on the opposite side that mirrors ``node``'s parent, so a
        copy/move keeps the two trees aligned (``sub/a.txt`` on the active side
        lands under ``sub/`` on the other side)."""
        dest_root = self._opposite_root()
        parent = node.parent
        parent_rel = self._node_rel_path(parent) if parent is not None and parent.depth > 0 else ""
        return (dest_root / parent_rel) if parent_rel else dest_root

    def _on_op_complete(self, result: dict) -> None:
        """Shared completion for a viewer file op: rescan (re-evaluates verdicts,
        keeping the user's place) and surface any failures."""
        if result.get("failed"):
            self._notify(_tr.message("dir_diff.failed", count=result['failed']))
        self._restart_scan()
        self._render()

    def _transfer_focused(self, kind: str) -> None:
        """Copy or move the focused node from the active side to its mirrored
        location on the opposite side, via the shared file-op service (which owns
        the confirm dialog, conflict prompt, and progress)."""
        node = self._current()
        if node is None or self._panel is None or self._fileops is None:
            return
        src = self._active_side_path(node)
        if src is None:
            self._notify(_tr.message("dir_diff.missing_left", name=node.name) if self.active == "left"
                         else _tr.message("dir_diff.missing_right", name=node.name))
            return
        op = self._fileops.copy if kind == "copy" else self._fileops.move
        op(self._panel, [src], self._mirror_dest_dir(node),
           on_complete=self._on_op_complete, z=self._child_z,
           background=self._op_background)

    def _copy_focused(self) -> None:
        """Copy the focused node from the active side to the mirrored location on
        the opposite side, then rescan."""
        self._transfer_focused("copy")

    def _move_focused(self) -> None:
        """Move the focused node from the active side to the mirrored location on
        the opposite side, then rescan."""
        self._transfer_focused("move")

    def _delete_focused(self) -> None:
        """Delete the focused node from the active side (recursively) via the
        shared file-op service, then rescan."""
        node = self._current()
        if node is None or self._panel is None or self._fileops is None:
            return
        path = self._active_side_path(node)
        if path is None:
            self._notify(_tr.message("dir_diff.missing_left", name=node.name) if self.active == "left"
                         else _tr.message("dir_diff.missing_right", name=node.name))
            return
        # The file list's K goes to the trash where there is one; this K does
        # the same (#603).
        op = self._fileops.trash if self._fileops.goes_to_trash(path) else self._fileops.delete
        op(self._panel, [path], on_complete=self._on_op_complete,
           z=self._child_z, background=self._op_background)

    def _edit_merge(self) -> None:
        """Launch the configured ``TEXT_DIFF`` tool (e.g. ``vimdiff`` / ``code
        --diff``) on the focused file's two sides so the user can merge them,
        then rescan once it exits (a merged file's verdict flips ``!`` → ``=``
        live). It runs through the app's launcher, as the file diff viewer's
        does: an unmarked tool gets the terminal in terminal mode and is
        started without one in the desktop app, so ``code --diff --wait`` does
        not freeze the window. Two-sided local files only."""
        node = self._current()
        if node is None or node.is_directory or self._panel is None:
            return
        if node.type_mismatch:
            self._notify(_tr.message("dir_diff.merge_needs_files"))
            return
        if node.left_path is None or node.right_path is None:
            self._notify(_tr.message("dir_diff.merge_needs_both"))
            return
        if "://" in str(node.left_path) or "://" in str(node.right_path):
            self._notify(_tr.message("dir_diff.merge_local_only"))
            return
        tool = getattr(self._config, "TEXT_DIFF", None) if self._config is not None else None
        if not tool:
            self._notify(_tr.message("viewer.no_text_diff"))
            return
        from xefm.external_programs import command_terminal, configured_runner
        runner = configured_runner()
        if runner is not None:
            # The app's launcher (#900): the desktop app no longer waits for
            # the tool inside a suspended backend, which froze the window on
            # `code --diff --wait`; the rescan follows the tool's exit.
            def done(_code) -> None:
                if self._panel is None or not self._panel.has_layer(self):
                    return  # closed meanwhile
                self._restart_scan()
                self._render()

            runner(command_argv(tool), [str(node.left_path), str(node.right_path)],
                   terminal=command_terminal(tool), subject=self._node_rel_path(node),
                   on_exit=done)
            return
        argv = command_argv(tool)
        argv = argv + [str(node.left_path), str(node.right_path)]
        backend = getattr(self._panel, "backend", None)
        try:
            with backend.suspended():
                subprocess.run(resolve_command(argv))
        except FileNotFoundError:
            self._notify(_tr.message("viewer.command_not_found", command=argv[0]))
            return
        except Exception as exc:  # noqa: BLE001
            self._notify(_tr.message("dir_diff.merge_tool_failed", error=exc))
            return
        self._restart_scan()
        self._render()

    #: Config-driven actions the viewer handles (resolved through the shared
    #: KeyBindings, so their keys match the main file manager) mapped to handlers.
    def _file_op_handlers(self) -> dict:
        return {
            "copy_files": self._copy_focused,
            "move_files": self._move_focused,
            "delete_files": self._delete_focused,
            "edit_file": self._edit_merge,
            "edit_files": self._edit_merge,
            "view_file": self._open_file_diff,
        }

    def _resolve_action(self, event, has_selection: bool = False) -> Any:
        """Action bound to ``event`` in the ``dir_diff`` context — the injected
        config's bindings when present, else the shared singleton — so the whole
        keymap, close and help included, honours the user's rebinds even when
        the viewer is constructed without a config."""
        if self._keys is not None:
            return self._keys.find_action_for_event(event, has_selection, _CONTEXT)
        return find_action_for_event(event, has_selection, _CONTEXT)

    def _keys_label(self, action: str, fallback: str = "") -> str:
        """Display string for an action's key(s) as this viewer resolves them,
        formatted for the UI (``DOWN`` -> ↓), or ``fallback`` when the action is
        unbound. Uses the injected config's bindings when present, else the
        shared singleton."""
        if self._keys is not None:
            keys, _ = self._keys.get_keys_for_action(action, _CONTEXT)
        else:
            keys, _ = get_keys_for_action(action, _CONTEXT)
        if not keys:
            return fallback
        return " / ".join(format_key_for_display(k) for k in keys)

    def _keys_pair(self, first: str, second: str) -> str:
        """One help row's label for two actions that read as a pair. A side left
        unbound drops out rather than printing a bare separator."""
        labels = [lab for lab in (self._keys_label(first),
                                  self._keys_label(second)) if lab]
        return " / ".join(labels)

    def _footer_key(self, action: str, fallback: str = "") -> str:
        """One footer key label for ``action`` — its first binding only, since
        the bar elides and the help dialog is where every binding is listed."""
        return footer_key(action, _CONTEXT, fallback, keys=self._keys)

    def _footer_pair(self, first: str, second: str) -> str:
        """One compact footer label for two actions that read as a pair."""
        return footer_pair(first, second, _CONTEXT, keys=self._keys)

    def _show_help(self) -> None:
        if self._panel is None:
            return
        copy = self._keys_label("copy_files", "C")
        move = self._keys_label("move_files", "M")
        delete = self._keys_label("delete_files", "K / Del")
        merge = self._keys_label("edit_files", "E")
        rows = [
            (f'{self._keys_pair("dir_diff.cursor_up", "dir_diff.cursor_down")} · '
             f'{self._keys_pair("dir_diff.page_up", "dir_diff.page_down")} · '
             f'{self._keys_pair("dir_diff.cursor_top", "dir_diff.cursor_bottom")}',
             _tr.label("viewer_help.dir_diff.move_cursor")),
            (self._keys_pair("dir_diff.expand", "dir_diff.collapse"),
             _tr.label("viewer_help.dir_diff.expand_collapse")),
            (self._keys_label("dir_diff.activate", "Enter"), _tr.label("viewer_help.dir_diff.open_dir_diff_file")),
            (self._keys_pair("dir_diff.next_change", "dir_diff.prev_change"),
             _tr.label("viewer_help.dir_diff.next_prev_difference")),
            (self._keys_label("dir_diff.switch_side", "Tab"), _tr.label("viewer_help.dir_diff.switch_active_side")),
            (self._keys_pair("dir_diff.split_left", "dir_diff.split_right"),
             _tr.label("viewer_help.dir_diff.move_centre_split_drag_gutter_too")),
            (_tr.label("viewer_help.dir_diff.key_click_double_click"), _tr.label("viewer_help.dir_diff.focus_side_open_dir_diff")),
            (copy, _tr.label("viewer_help.dir_diff.copy_focused_other_side")),
            (move, _tr.label("viewer_help.dir_diff.move_focused_other_side")),
            (delete, _tr.label("viewer_help.dir_diff.delete_focused_active_side")),
            (merge, _tr.label("viewer_help.dir_diff.merge_sides_in_text_diff")),
            (self._keys_label("dir_diff.sync", "s"),
             _tr.label("viewer_help.dir_diff.sync_plan_from_active_side_again")),
            (self._keys_label("dir_diff.cycle_sync_action", "Space"),
             _tr.label("viewer_help.dir_diff.change_the_focused_node_s_sync")),
            (self._keys_label("dir_diff.toggle_identical", "d"),
             _tr.label("viewer_help.dir_diff.show_only_differences_everything")),
            (self._keys_label("dir_diff.rescan", "r"), _tr.label("viewer_help.dir_diff.rescan")),
            (self._keys_label("quit", "q") + " / Esc", _tr.label("viewer_help.dir_diff.close")),
        ]
        show_markdown(
            self._panel, keys_markdown(rows),
            title=_tr.title("dlg.show_help.title"), z=self._child_z)

    # --- drawing -------------------------------------------------------------

    def draw(self, ctx) -> None:
        self._panel = ctx.panel
        theme = ctx.theme
        w, h = ctx.width, ctx.height
        wu, hu = ctx.size_units  # exact (sub-cell) extent — anchor chrome to it
        # Like the main window: the chrome bars (header, details, footer) fill the
        # window edge to edge; only their text and the row columns inset — pad_x
        # left/right, pad_y at the header top and the footer bottom. Events stay in
        # window coords (the pad is baked into the column geometry below), so
        # hit-testing needs no translation.
        pad_x, pad_y = viewer_pad(ctx)
        self._pad = (pad_x, pad_y)
        head_h = 1.0 + pad_y      # header bar height (reaches the top; text at pad_y)
        foot_y = hu - 1.0 - pad_y  # footer text row; its status surface reaches hu
        det_y = foot_y - 1.0       # details line, just above the footer
        accent = theme.accent if theme is not None else (0, 122, 204)
        muted = theme.muted_text if theme is not None else (150, 150, 150)
        # Surfaces: chrome (header/footer) sits on the lighter popup surface; the
        # content body sits on the app's darker editor surface (so the viewer
        # reads as part of XeFM, not a floating menu). The gutter spine is a small
        # lift off the content so the centre split is visible on its own.
        text_fg = theme.text if theme is not None else (212, 212, 212)
        chrome_bg = getattr(theme, "popup_bg", None) if theme is not None else (37, 37, 38)
        content_bg = (30, 30, 38)
        if theme is not None and getattr(theme, "surfaces", None):
            content_bg = theme.surfaces.get("content", content_bg)
        self._chrome_bg = chrome_bg
        self._bg = content_bg
        self._gutter_bg = _mix(content_bg, text_fg, 0.14)
        self._empty_bg = _mix(content_bg, (0, 0, 0), 0.4)
        self._divider = getattr(theme, "divider_color", muted) if theme else muted
        bg = content_bg
        self._text_fg = text_fg
        self._muted = muted
        self._accent = accent
        self._sel_active = getattr(theme, "selection_active_bg", accent) if theme else accent
        self._sel_inactive = getattr(theme, "selection_inactive_bg", muted) if theme else muted
        # Chrome surfaces fill the window edge to edge; text/columns inset over them.
        header_bg = _header_bg(theme)   # the main window's 'header' role, distinct
        # The page fill is dropped over a wallpaper so the scene reads at full
        # strength (see TextViewer.draw); the bars and row tints below still paint,
        # dissolving at the theme's surface opacity like the main window's chrome.
        if not ctx.wallpaper:
            ctx.fill_rect(0, 0, wu, hu, Style(bg=content_bg))
        ctx.fill_rect(0, 0, wu, head_h, Style(bg=header_bg))    # header bar
        ctx.fill_rect(0, det_y, wu, 1.0, Style(bg=chrome_bg))   # details bar
        # (the footer row below the details is painted as the themed status bar)

        # Column geometry: [pad] [left tree] [ gutter ] [right tree] [scrollbar] [pad].
        # The split is user-movable and *pixel-smooth* — the split position is a
        # fractional base-unit x (not a whole cell), so a GUI drag glides rather
        # than snapping column-by-column. Clamped so neither pane collapses;
        # too-narrow windows fall back to an even split.
        reserve = 1 if self.visible else 0
        # ``avail`` is the split-able width — the exact sub-cell extent minus the
        # gutter, the scrollbar, and the left/right content pad.
        avail = max(2.0, wu - _GUTTER_W - reserve - 2 * pad_x)
        self._avail = avail
        if avail >= 2 * _MIN_PANE:
            split_x = avail * self._split_ratio
            split_x = max(float(_MIN_PANE), min(avail - _MIN_PANE, split_x))
            self._resizable = True
        else:
            split_x = avail / 2
            self._resizable = False
        self._left_x = pad_x
        self._sep_x = pad_x + split_x
        self._right_x = pad_x + split_x + _GUTTER_W
        self._left_w = split_x
        self._right_w = avail - split_x

        # Rows sit between the header (one row + its top pad) and the details +
        # footer rows (the footer's surface reaching the bottom edge).
        body_h = det_y - head_h
        self._view_h = max(1, int(body_h))

        # The gutter spine: a full-height band (header top → details top) in its
        # own tone. This *is* the divider — several pixels wide, not a stroke.
        ctx.fill_rect(self._sep_x, 0, float(_GUTTER_W), det_y, Style(bg=self._gutter_bg))

        # Header: the two directory paths, active side in accent, inset by the pad,
        # on the distinct 'header' surface band.
        left_head = Style(fg=accent if self.active == "left" else self._text_fg, bg=header_bg,
                          attr=TextAttribute.BOLD)
        right_head = Style(fg=accent if self.active == "right" else self._text_fg, bg=header_bg,
                           attr=TextAttribute.BOLD)
        # Abbreviate by whole path components: a plain truncation silently drops
        # the tail, which is exactly the part that says which directory this is.
        ctx.draw_text(self._left_x, pad_y,
                      abbreviate_path(str(self.left_path), self._left_w,
                                      measure=ctx.measure_text), left_head)
        ctx.draw_text(self._right_x, pad_y,
                      abbreviate_path(str(self.right_path), self._right_w,
                                      measure=ctx.measure_text), right_head)

        self._clamp_scroll()

        if not self.visible:
            self._draw_status_screen(ctx, w, h, muted, bg)
        else:
            # The body clips to the exact fractional height, so the last row is a
            # partial sliver that reaches the footer. Full width (x=0); the rows
            # inset themselves via the pad-baked column x's.
            ctx.draw_child(self._body, 0, head_h, wu, body_h)
            if len(self.visible) > self._view_h:
                denom = len(self.visible) - self._view_h
                # Thumb size from the *fractional* visible height, so it reflects
                # the real viewport, not a whole-row-snapped count.
                ratio = min(1.0, body_h / len(self.visible))
                ctx.draw_scrollbar(wu - pad_x - 1, head_h, body_h,
                                   max(0.0, min(1.0, self.top / denom if denom else 0.0)), ratio)

        ctx.draw_text(self._left_x, det_y,
                      truncate_to_width(self._details_line(), int(max(1.0, wu - 2 * pad_x))),
                      Style(fg=self._text_fg, bg=chrome_bg))
        # Bottom status bar — full-width 'status' surface reaching the bottom edge,
        # its text inset, matching the main window (and the text / diff viewers).
        self._hint_hits = draw_status_bar(ctx, foot_y, self._footer(), pad_x=pad_x,
                                          bottom_pad=pad_y)

        # Gutter feedback. The cursor is immediate on hover/drag; the neutral band
        # brighten dwells (DragBar) so a pointer merely sweeping across does not
        # flash it. Drawn last so the wash overlays the gutter spine and its
        # verdict glyphs. This is a full-window modal, so we claim the pointer
        # shape every frame — otherwise the resize cursor of the pane Splitter
        # *underneath* leaks through at its fixed centre.
        hovered = self._gutter_hovered(ctx, hu)
        ctx.set_cursor("col-resize" if (hovered or self._drag.dragging) else None)
        active = self._drag.dragging or self._drag.hover_active(ctx, hovered)
        self._drag.draw_highlight(ctx, self._sep_x, 0, float(_GUTTER_W), det_y, active)

    def _gutter_hovered(self, ctx, h: float) -> bool:
        """True when the pointer is over the gutter band and the split is
        resizable, so the cursor and the band brighten can respond."""
        if not self._resizable:
            return False
        pointer_in = getattr(ctx, "pointer_in", None)
        if pointer_in is not None:
            # Asked as a sub-rect, so only crossing the gutter redraws the viewer
            # (PuiKit's Panel.dispatch_event); older PuiKit reads the pointer.
            return pointer_in(self._sep_x, 0, self._right_x - self._sep_x, h - 2)
        panel = getattr(ctx, "panel", None)
        p = panel.pointer if panel is not None else None
        if p is None:
            return False
        sx, sy, _sw, _sh = ctx.screen_rect
        lx, ly = p[0] - sx, p[1] - sy
        return self._sep_x <= lx < self._right_x and 0 <= ly < h - 2

    def _draw_status_screen(self, ctx, w: int, h: int, muted, bg) -> None:
        if self._scanning:
            msg = f"Scanning… ({self._scanned} items)"
        else:
            msg = "Directories are identical — no differences found"
        ctx.draw_text(max(0, (w - len(msg)) // 2), h // 2, msg[:w], Style(fg=muted, bg=bg))

    @staticmethod
    def _pct(done: int, total: int) -> int:
        return int(100 * done / total) if total else 100

    def _footer(self) -> list:
        if self._scanning:
            if self._phase == "compare" and self._compare_total:
                queued = self._cmp_q.qsize()
                return [note(_tr.label("hint.directory_diff_viewer.comparing", done=self._compared,
                                       total=self._compare_total,
                                       pct=self._pct(self._compared, self._compare_total))),
                        note(_tr.label("hint.directory_diff_viewer.queued", count=queued)), key("Esc", _tr.label("hint.directory_diff_viewer.cancel"))]
            queued = self._scan_q.qsize()
            return [note(_tr.label("hint.directory_diff_viewer.scanning", count=self._scanned)),
                    note(_tr.label("hint.directory_diff_viewer.dirs", done=self._dirs_scanned, total=self._dirs_total,
                                   pct=self._pct(self._dirs_scanned, self._dirs_total))),
                    note(_tr.label("hint.directory_diff_viewer.queued", count=queued)), key("Esc", _tr.label("hint.directory_diff_viewer.cancel"))]
        if self._plan is not None:
            return self._plan_footer()
        diffs = sum(1 for n in self.visible if n.difference_type in _IS_DIFF)
        # Every key named here comes from the live keymap, so a rebind reads the
        # same in the footer as it does in the help dialog (issue #382); an
        # action left unbound drops its hint rather than naming a dead key.
        hints = (
            (self._footer_pair("dir_diff.next_change", "dir_diff.prev_change"),
             _tr.label("hint.directory_diff_viewer.jump")),
            (self._footer_pair("dir_diff.collapse", "dir_diff.expand"),
             _tr.label("hint.directory_diff_viewer.expand")),
            (self._footer_pair("dir_diff.split_left", "dir_diff.split_right"),
             _tr.label("hint.directory_diff_viewer.resize")),
            (self._footer_key("dir_diff.switch_side", "Tab"), _tr.label("hint.directory_diff_viewer.side")),
            (self._footer_key("dir_diff.activate", "Enter"), _tr.label("hint.directory_diff_viewer.diff")),
            (self._footer_key("edit_files", "E"), _tr.label("hint.directory_diff_viewer.merge")),
            (self._footer_key("dir_diff.sync", "s"), _tr.label("hint.directory_diff_viewer.sync")),
            (self._footer_key("quit", "q"), _tr.label("hint.directory_diff_viewer.close")),
        )
        parts = [note(_tr.label("hint.directory_diff_viewer.nodes", count=len(self.visible))),
                 note(_tr.label("hint.directory_diff_viewer.differences", count=diffs))]
        parts += [key(keys, word) for keys, word in hints if keys]
        return parts

    def _details_line(self) -> str:
        """The focused node's size and modification time on each side (the
        details pane, condensed to a single row), the newer side marked by the
        rule "Overwrite older" decides with (:func:`compare_mtimes`)."""
        node = self._current()
        if node is None:
            return ""

        def stat(path: Optional[Path]):
            if path is None:
                return None
            try:
                return path.is_dir(), path.stat()
            except Exception:
                return False, None

        left, right = stat(node.left_path), stat(node.right_path)

        def mtime(info) -> Optional[float]:
            return info[1].st_mtime if info is not None and info[1] is not None else None

        newer = compare_mtimes(mtime(left), mtime(right))

        def side(info, mark: bool) -> str:
            if info is None:
                return "—"
            is_dir, st = info
            if st is None:
                return "?"
            size = "dir" if is_dir else format_size(st.st_size)
            text = f"{size}  {format_timestamp(st.st_mtime)}"
            return text + "  newer" if mark else text

        return (f" {node.name}    L: {side(left, newer > 0)}"
                f"    R: {side(right, newer < 0)}")

    @property
    def _body(self) -> _ScrollBody:
        if self._body_widget is None:
            self._body_widget = _ScrollBody(self._draw_rows)
        return self._body_widget

    def _draw_rows(self, ctx) -> None:
        rows = self.visible  # atomic snapshot (worker swaps the list wholesale)
        first = int(self.top)
        vfrac = self.top - first
        # Two extra rows: a fractional body height plus the fractional scroll
        # offset can push the visible span up to two rows past the whole count,
        # so the partial bottom row is drawn to be clipped, not dropped early.
        for vis in range(self._view_h + 2):
            ri = first + vis
            if ri >= len(rows):
                break
            self._draw_row(ctx, rows[ri], vis - vfrac, ri == self.cursor)

    def _draw_row(self, ctx, node: TreeNode, y: float, focused: bool) -> None:
        bg = self._bg
        verdict = node.difference_type
        is_diff = verdict in _IS_DIFF
        base_fg = _DIFF_FG if is_diff else self._text_fg
        # A directory that contains a difference reads as accent, not red.
        if verdict == DifferenceType.CONTAINS_DIFFERENCE:
            base_fg = self._accent
        # A pending file/dir is dimmed until its verdict resolves.
        pending = verdict == DifferenceType.PENDING
        suffix = " …" if (pending and not node.is_directory) else ""
        # KNOWN DEVIATION from PuiKit's capability rule (its
        # docs/rendering_system.md §5): reading a capability may drop a
        # pixel-only ornament, never switch drawing models — and the two branches
        # below are whole renderers, pixel strokes against box-drawing glyphs.
        # It sits here because PuiKit has no tree-connector primitive to resolve
        # it (``draw_hairline`` makes exactly this choice for a single rule and
        # proves the model; a connector is that plus the elbow/tee/stem cases).
        # Audited in doc/dev/CAPABILITY_BRANCHING_AUDIT.md.
        vector = ctx.vector_shapes
        chain = self._connector_chain(node)

        def side(x: int, col_w: int, path, is_active: bool, side_is_left: bool) -> None:
            row_bg = bg
            fg = self._muted if pending else base_fg
            if focused:
                row_bg = self._sel_active if is_active else self._sel_inactive
                fg = (255, 255, 255)
                ctx.fill_rect(x, y, col_w, 1.0, Style(bg=row_bg))
            elif path is None:
                ctx.fill_rect(x, y, col_w, 1.0, Style(bg=self._empty_bg))
            if vector:
                self._draw_side_vector(ctx, x, col_w, node, chain, path, y,
                                       fg, row_bg, suffix, side_is_left)
            else:
                self._draw_side_grid(ctx, x, col_w, node, path, y, fg, row_bg,
                                     suffix, side_is_left)

        side(self._left_x, self._left_w, node.left_path, self.active == "left", True)
        # The verdict glyph rides on the full-height splitter band (painted once
        # in draw()); its bg matches so the band stays continuous behind it.
        sep = _SEPARATOR.get(verdict, " ! ")
        sep_fg = _DIFF_FG if is_diff else self._muted
        planned = self._plan.glyph(node) if self._plan is not None else None
        if planned is not None:
            sep = planned
            sep_fg = {" × ": _DIFF_FG, " · ": self._muted}.get(planned, self._accent)
        ctx.draw_text(self._sep_x, y, sep,
                      Style(fg=sep_fg, bg=self._gutter_bg, attr=TextAttribute.BOLD, font=MONO))
        side(self._right_x, self._right_w, node.right_path, self.active == "right", False)

    def _draw_side_grid(self, ctx, x, col_w, node, path, y, fg, row_bg, suffix,
                        side_is_left) -> None:
        """Terminal / character-grid tree column: box-drawing connectors in the
        cell grid (monospace, so ├ └ │ align and column-count truncation is
        exact)."""
        col_w = int(col_w)  # a fractional split width still slices whole cells
        if path is None:
            # Missing on this side: draw only the connector bars whose parent is
            # present here (an absent subtree is blanked), so the tree stays
            # connected without floating skeleton in an empty column.
            lines = self._tree_lines(node, branch=False, side_is_left=side_is_left)
            if lines.strip():
                ctx.draw_text(x, y, lines[:col_w], Style(fg=self._muted, bg=row_bg, font=MONO))
            return
        lines = self._tree_lines(node, branch=True, side_is_left=side_is_left)
        marker = ("▾ " if node.is_expanded else "▸ ") if node.is_directory else ""
        slash = "/" if node.is_dir_on(side_is_left) else ""
        label = lines + marker + node.name + slash + suffix
        ctx.draw_text(x, y, truncate_to_width(label, col_w), Style(fg=fg, bg=row_bg, font=MONO))
        if lines:  # redraw the tree lines muted over the label's start
            ctx.draw_text(x, y, lines[:col_w], Style(fg=self._muted, bg=row_bg, font=MONO))

    def _draw_side_vector(self, ctx, x, col_w, node, chain, path, y,
                          fg, row_bg, suffix, side_is_left) -> None:
        """GUI / pixel tree column: connectors drawn as thin lines (aligned to a
        base-unit grid regardless of the proportional font) with the name in the
        proportional UI font, indented a fixed distance per depth and elided to
        the column by measured width."""
        depth = len(chain)
        line_style = Style(bg=self._muted)
        lw = 1.0 / max(1, ctx.base_size[0])   # ~1 device-pixel vertical stroke
        lh = 1.0 / max(1, ctx.base_size[1])   # ~1 device-pixel horizontal stroke
        mid = y + 0.5
        label_x = x + depth * _INDENT
        for i, anc in enumerate(chain):
            # A level's column exists here only if its sibling list does (parent
            # present on this side); otherwise the whole absent subtree would draw
            # a column of floating bars.
            if not self._present_on_side(anc.parent, side_is_left):
                continue
            after = self._present_sibling_after(anc, side_is_left)
            # The sibling line has "started" above this row when a sibling precedes
            # it on this side, or the node itself is present — or the list is the
            # root's, whose spine runs up to the pane header (the header names the
            # parent directory), so the top-level line reaches it even across
            # leading rows that are absent here.
            before = (anc.parent.depth == 0
                      or self._present_on_side(anc, side_is_left)
                      or self._present_sibling_before(anc, side_is_left))
            cx = x + i * _INDENT + 0.5
            if i < depth - 1:
                # Ancestor level: a continuation bar only where the sibling line
                # spans this row — present both below (``after``) and above.
                if after and before:
                    ctx.fill_rect(cx, y, lw, 1.0, line_style)
            elif path is not None:
                # The node's own level: a stem to the middle (full height when a
                # present sibling follows, so the line runs on), plus an elbow to
                # the label.
                ctx.fill_rect(cx, y, lw, 1.0 if after else 0.5, line_style)
                ctx.fill_rect(cx, mid, max(0.0, label_x - cx), lh, line_style)
            elif after and before:
                # Missing here but the line spans this row (bridging two present
                # siblings, or reaching the header): a bare bar, no elbow.
                ctx.fill_rect(cx, y, lw, 1.0, line_style)
        if path is None:
            return
        label = node.name + ("/" if node.is_dir_on(side_is_left) else "") + suffix
        name_x = label_x
        avail = col_w - depth * _INDENT
        if node.is_directory:
            # A right-angle disclosure chevron (UI chrome) filling a reserved
            # column, then a gap before the name — vs. the ▸/▾ glyph the grid
            # path draws inline.
            ctx.draw_chevron(label_x, y, _CHEVRON_W, 1.0,
                             expanded=node.is_expanded, style=Style(fg=fg))
            name_x = label_x + _CHEVRON_W + _CHEVRON_GAP
            avail -= _CHEVRON_W + _CHEVRON_GAP
        if avail > 0:
            ctx.draw_text(name_x, y, elide(label, float(avail), measure=ctx.measure_text),
                          Style(fg=fg, bg=row_bg))

    # --- events --------------------------------------------------------------

    # --- mouse ---------------------------------------------------------------

    def _row_at(self, y: float) -> Optional[int]:
        """Visible-list index under widget-local ``y``, or None if the click is
        outside the row area. The body begins below the header (one row plus its
        top pad), matching where ``draw`` placed the body child."""
        head_h = 1.0 + self._pad[1]
        if y < head_h or y >= head_h + self._view_h:
            return None
        ri = int(self.top + (y - head_h))
        return ri if 0 <= ri < len(self.visible) else None

    def _side_at(self, x: float) -> Optional[str]:
        """Which pane column ``x`` falls in ('left'/'right'), or None for the
        gutter / scrollbar."""
        if self._left_x <= x < self._left_x + self._left_w:
            return "left"
        if self._right_x <= x < self._right_x + self._right_w:
            return "right"
        return None

    def _set_split_from_x(self, x: float) -> None:
        # ``x`` is a window sep position; the split-able range starts after the
        # left content pad, so undo it. Keep the fractional pointer position (no
        # cell rounding) so the split tracks the cursor pixel-for-pixel on GUI.
        split_x = max(float(_MIN_PANE), min(self._avail - _MIN_PANE, x - self._pad[0]))
        self._split_ratio = split_x / self._avail
        self._render()

    def _nudge_split(self, delta: float) -> None:
        if not self._resizable:
            return
        lo, hi = _MIN_PANE / self._avail, 1.0 - _MIN_PANE / self._avail
        self._split_ratio = max(lo, min(hi, self._split_ratio + delta))
        self._render()

    def _handle_mouse(self, event: Event) -> bool:
        # Events stay in window coords; the l/r pad is baked into the column
        # geometry (_left_x/_sep_x/_right_x) and _row_at, so no translation.
        x = event.x if event.x is not None else 0.0
        y = event.y if event.y is not None else 0.0
        in_gutter = self._sep_x <= x < self._right_x
        if event.type is EventType.MOUSE_DOWN:
            if in_gutter and self._resizable:
                # Grab the gutter: the DragBar records where in the band the press
                # landed relative to the divider so the split tracks the pointer's
                # motion (no jump to the pressed point).
                self._drag.begin(x, self._sep_x)
                return True
            # Click-to-select: move the cursor to the row and focus its side.
            ri = self._row_at(y)
            if ri is not None:
                self.cursor = ri
                side = self._side_at(x)
                if side is not None:
                    self.active = side
                self._ensure_cursor_visible()
                self._update_priorities()
                self._render()
            return True
        if event.type is EventType.MOUSE_DRAG:
            if self._drag.dragging:
                self._set_split_from_x(self._drag.position_for(x))
            return True
        if event.type is EventType.MOUSE_UP:
            self._drag.end()
            return True
        if event.type is EventType.MOUSE_CLICK:
            # A release over the same widget the press began on. Double-click
            # (two on the same row within the window) activates like Enter:
            # expand/collapse a directory, or open a file's diff.
            ri = self._row_at(y)
            now = time.monotonic()
            if (ri is not None and ri == self._last_click_row
                    and now - self._last_click_t <= _DOUBLE_CLICK_S):
                self.cursor = ri
                node = self._current()
                if node is not None and node.is_directory:
                    self._toggle()
                elif node is not None:
                    self._open_file_diff()
                self._last_click_row = -1
                self._render()
            else:
                self._last_click_row = ri if ri is not None else -1
                self._last_click_t = now
            return True
        return True

    def _close(self) -> None:
        self.cancel()
        panel = self._panel
        if panel is not None and panel.has_layer(self):
            close_viewer(panel, self, lambda: panel.remove_layer(self))

    #: The keys the footer names, as drawn: a click on one presses it
    #: (:mod:`xefm.hint_bar`).
    _hint_hits: list = []

    def handle_event(self, event: Event) -> bool:
        if click_hint(self, self._hint_hits, event):
            return True
        if event.type is EventType.MOUSE_SCROLL:
            uy = event.hints.get("scroll_units")
            self.top -= float(uy) if uy is not None else float(event.scroll)
            self._clamp_scroll()
            self._update_priorities()  # scan what scrolled into view first
            return True
        if event.type in self._MOUSE:
            return self._handle_mouse(event)
        if event.type is not EventType.KEY:
            return True
        # Every key this viewer understands is a named action in the ``dir_diff``
        # context (xefm.actions) — the tree navigation, n/N, r and the split
        # nudges included, which used to be raw comparisons here and so could not
        # be rebound. The focused node stands in for a selection, hence
        # has_selection=True: that is what lets the selection-gated copy / move /
        # delete bindings fire on it, each handler then checking the active side
        # itself. Esc is the universal modal dismiss and stays hardcoded.
        action = self._resolve_action(event, has_selection=True)
        # File operations need the injected config (they run through the shared
        # FileOperationService), so they are only offered when one was passed in.
        if self._keys is not None:
            handler = self._file_op_handlers().get(action) if action else None
            if handler is not None:
                handler()
                self._update_priorities()
                return True
        if (event.key == "escape" or action == "quit") and self._plan is not None:
            self._leave_plan()
        elif event.key == "escape" or action == "quit":
            self._close()
        else:
            handler = self._handlers_table().get(action)
            if handler is not None:
                handler()
        self._update_priorities()  # bias scanning toward the new viewport
        return True

    #: The command palette's view of this surface (#900): its action context,
    #: the actions it can run by name, and running one without a key - so the
    #: palette opened over it offers what this surface does first.
    palette_context = _CONTEXT

    def palette_actions(self) -> set:
        names = {"quit", *self._handlers_table()}
        if self._keys is not None:
            names |= set(self._file_op_handlers())
        return names

    def run_action(self, name: str) -> bool:
        if self._keys is not None and name in self._file_op_handlers():
            self._file_op_handlers()[name]()
        elif name == "quit":
            self._leave_plan() if self._plan is not None else self._close()
        else:
            handler = self._handlers_table().get(name)
            if handler is None:
                return False
            handler()
        self._update_priorities()
        return True

    def _handlers_table(self) -> dict:
        """The viewer-local actions, by name."""
        if self._handlers is None:
            self._handlers = {
                "help": self._show_help,
                "dir_diff.cursor_down": lambda: self._move_cursor(1),
                "dir_diff.cursor_up": lambda: self._move_cursor(-1),
                "dir_diff.page_down": lambda: self._move_cursor(self._view_h),
                "dir_diff.page_up": lambda: self._move_cursor(-self._view_h),
                "dir_diff.cursor_top": lambda: self._go_row(0),
                "dir_diff.cursor_bottom": lambda: self._go_row(len(self.visible) - 1),
                "dir_diff.expand": lambda: self._toggle(expand=True),
                "dir_diff.collapse": self._collapse_or_up,
                "dir_diff.activate": self._activate,
                "dir_diff.switch_side": self._switch_side,
                "dir_diff.next_change": lambda: self._step_diff(1),
                "dir_diff.prev_change": lambda: self._step_diff(-1),
                "dir_diff.rescan": self._restart_scan,
                "dir_diff.split_left": lambda: self._nudge_split(-0.05),
                "dir_diff.split_right": lambda: self._nudge_split(0.05),
                "dir_diff.sync": self._sync,
                "dir_diff.cycle_sync_action": self._cycle_focused,
                "dir_diff.toggle_identical": self._toggle_identical,
            }
            # The app-wide actions any surface may run (#900).
            self._handlers.update(surface_actions.handlers())
        return self._handlers

    def _go_row(self, index: int) -> None:
        self.cursor = max(0, index)
        self._ensure_cursor_visible()

    def _collapse_or_up(self) -> None:
        """Collapse an expanded directory; on anything else, move to the parent
        row — the conventional tree-view LEFT."""
        node = self._current()
        if node is not None and node.is_directory and node.is_expanded:
            self._toggle(expand=False)
        elif node is not None and node.parent is not None and node.parent.depth > 0:
            row = self._row_of(node.parent)
            if row is not None:
                self._go_row(row)

    def _activate(self) -> None:
        """Enter on a row: expand/collapse a directory, diff a file."""
        node = self._current()
        if node is not None and node.is_directory:
            self._toggle()
        else:
            self._open_file_diff()

    def _switch_side(self) -> None:
        self.active = "right" if self.active == "left" else "left"
        if self._plan is not None:
            # The active side is the plan's source, so switching turns the
            # plan around. Changes made for the other direction mean nothing
            # in this one.
            self._plan.source = self.active
            self._plan.overrides.clear()

    # --- sync plan (#560) ----------------------------------------------------

    def _toggle_identical(self) -> None:
        """Show only what differs, or everything again. The cursor stays on
        its node when that node is still shown."""
        node = self._current()
        self._diff_only = not self._diff_only
        self._reflow()
        row = self._row_of(node) if node is not None else None
        if row is not None:
            self.cursor = row
        self._ensure_cursor_visible()

    def _sync(self) -> None:
        """The sync key: open a plan, or — with one open — confirm and run it."""
        if self._plan is None:
            self._open_plan()
        else:
            self._confirm_plan()

    def _open_plan(self) -> None:
        """Ask for a mode and open a plan from the active side to the other.
        Only once the comparison has finished: a plan made earlier would miss
        whatever had not been compared yet."""
        if self._panel is None:
            return
        if self._fileops is None:
            self._notify(_tr.message("dir_diff.sync_unavailable"))
            return
        if self._scanning or not dir_sync.is_settled(self.root):
            self._notify(_tr.message("dir_diff.still_running"))
            return
        src, dst = self.active, "right" if self.active == "left" else "left"
        rows = [
            (dir_sync.UPDATE, f"Update — copy new and changed files {src} → {dst}"),
            (dir_sync.MIRROR, f"Mirror — the same, and delete what only "
                              f"{dst} has"),
        ]

        def chosen(mode) -> None:
            if mode is not None:
                self._plan = dir_sync.SyncPlan(mode, self.active,
                                               self.left_path, self.right_path)
                self._diff_only = True
                self._reflow()
                self._ensure_cursor_visible()
            self._render()

        show_choice_dialog(self._panel, _tr.title("dlg.open_plan.title"), rows, on_result=chosen,
                           z=self._child_z)
        self._render()

    def _leave_plan(self) -> None:
        self._plan = None
        self._render()

    def _cycle_focused(self) -> None:
        """Change the focused node's action to its next choice."""
        node = self._current()
        if self._plan is None or node is None:
            return
        self._plan.cycle(node)

    def _plan_footer(self) -> list:
        plan = self._plan
        ops = plan.operations(self.root)
        mode = dir_sync.MODE_LABELS[plan.mode]
        parts = [note(f"{mode} {plan.source} → {plan.target}"),
                 note(_tr.label("hint.directory_diff_viewer.plan_copy", count=len(ops.copies))),
                 note(_tr.label("hint.directory_diff_viewer.plan_delete", count=len(ops.deletes))),
                 note(_tr.label("hint.directory_diff_viewer.plan_skip", count=ops.skipped + ops.mismatched))]
        hints = (
            (self._footer_key("dir_diff.cycle_sync_action", "Space"),
             _tr.label("hint.directory_diff_viewer.change")),
            (self._footer_key("dir_diff.toggle_identical", "d"), _tr.label("hint.directory_diff_viewer.all_diff")),
            (self._footer_key("dir_diff.sync", "s"), _tr.label("hint.directory_diff_viewer.run")),
            ("Esc", _tr.label("hint.directory_diff_viewer.leave_plan")),
        )
        parts += [key(keys, word) for keys, word in hints if keys]
        return parts

    def _plan_summary(self, ops: dir_sync.Operations) -> str:
        """The confirmation's text: what will be written where, with the
        deletions apart from the copies."""
        plan = self._plan
        src = self.left_path if plan.source == "left" else self.right_path
        dst = self.right_path if plan.source == "left" else self.left_path
        lines = [f"**{dir_sync.MODE_LABELS[plan.mode]}** `{src}` → `{dst}`", ""]
        if ops.new:
            lines.append(f"- Copy **{ops.new}** new item(s)")
        if ops.replaced:
            lines.append(f"- Replace **{ops.replaced}** changed file(s)")
        if ops.back:
            lines.append(f"- Copy **{ops.back}** item(s) back the other way")
        if ops.skipped:
            newer = (f", {ops.newer_kept} of them newer on {plan.target}"
                     if ops.newer_kept else "")
            lines.append(f"- Skip {ops.skipped} item(s){newer}")
        if ops.mismatched:
            lines.append(f"- Skip {ops.mismatched} name(s) that are a file on "
                         f"one side and a folder on the other")
        trashed, gone = self._split_deletes(ops.deletes)
        if trashed:
            lines += ["", f"Move **{len(trashed)}** item(s) on {plan.target} "
                          f"to the {trash_mod.NAME}."]
        if gone:
            lines += ["", f"**Delete {len(gone)} item(s) on {plan.target}. "
                          f"There is no {trash_mod.NAME} there: this cannot be "
                          f"undone.**"]
        return "\n".join(lines)

    def _split_deletes(self, deletes: list) -> tuple[list, list]:
        """``deletes`` as ``(to the trash, for good)`` — what the sync will do
        with each (#603)."""
        if self._fileops is None:
            return [], list(deletes)
        trashed = [p for p in deletes if self._fileops.goes_to_trash(p)]
        return trashed, [p for p in deletes if p not in trashed]

    def _confirm_plan(self) -> None:
        if self._panel is None or self._plan is None:
            return
        if self._scanning:
            self._notify(_tr.message("dir_diff.still_running"))
            return
        ops = self._plan.operations(self.root)
        if ops.empty:
            self._notify(_tr.message("dir_diff.nothing_to_sync"))
            return
        # Asking twice is for what cannot be undone: a deletion to the trash
        # can be (#603).
        deleting = bool(self._split_deletes(ops.deletes)[1])

        def on_result(label: str) -> None:
            if _i18n.is_button(label, "dlg.confirm_plan.button.sync"):
                self._fileops.sync(self._panel, ops.copies, ops.deletes,
                                   on_complete=self._on_sync_complete,
                                   z=self._child_z,
                                   background=self._op_background)
            self._render()

        show_message_box(self._panel, self._plan_summary(ops), title=_tr.title("dlg.confirm_plan.title"),
                         icon="warning" if deleting else "info",
                         buttons=(_tr.button("dlg.confirm_plan.button.sync"), _tr.button("dlg.confirm_plan.button.cancel")),
                         default=1 if deleting else 0, cancel=1,
                         on_result=on_result, z=self._child_z, markdown=True)
        self._render()

    def _on_sync_complete(self, result: dict) -> None:
        """The plan has run: close it, say what went wrong, and rescan so the
        verdicts show what is now on disk."""
        self._plan = None
        if result.get("cancelled"):
            self._notify(_tr.message("dir_diff.sync_cancelled"))
        elif result.get("failed") or result.get("errors"):
            errors = result.get("errors") or []
            shown = "\n".join(f"- {name}: {msg}" for name, msg in errors[:5])
            more = ("\n- " + _tr.label("dir_diff.and_more", count=len(errors) - 5)) if len(errors) > 5 else ""
            self._notify(_tr.message("dir_diff.failed", count=len(errors) or result['failed']) + f"\n\n{shown}{more}")
        self._restart_scan()
        self._render()


def show_directory_diff_viewer(panel: Any, left_path: Path, right_path: Path,
                               show_hidden: bool = True, background: bool = True,
                               z: int = 80, config: Any = None,
                               monitor: Any = None) -> DirectoryDiffView:
    """Push a full-window modal :class:`DirectoryDiffView` for two directories.

    Scanning runs in the background and repaints live via an animation tick (see
    the module docstring). On a still backend without animation ticks the tick
    simply never fires; the tree still fills in and repaints on the next user
    event. Pass ``config`` to enable the config-driven file-operation keys and the
    shared copy/move/delete engine (the main app supplies its ``Config``), and
    ``monitor`` (the app's FileMonitorManager) so those operations silence the
    pane watchers on the directories they mutate (issue #243)."""
    viewer = DirectoryDiffView(left_path, right_path, show_hidden=show_hidden,
                               background=background, config=config, monitor=monitor)
    viewer._child_z = z + 10
    sw, sh = panel.backend.size_units
    viewer._panel = panel
    panel.push_layer(viewer, z=z, hints=viewer_layer_hints(sw, sh),
                     reflow=lambda sw, sh: Rect(0, 0, sw, sh))
    panel.request_animation_ticks(viewer._tick)
    animate_viewer_open(panel, viewer)
    return viewer
