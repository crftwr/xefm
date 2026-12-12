#!/usr/bin/env python3
"""
XeFM File List Manager - Manages file lists, sorting, filtering, and selection
"""

import os
import stat
from xefm import filters
from xefm import name_key
from xefm import path_list
from xefm import search_match
from xefm import sort_keys
from xefm.dir_scan import is_hidden
from xefm.vanished_dir import is_gone_error
from xefm.path import Path, attrs_via_path, listdir_attrs
from datetime import datetime
from xefm.str_format import format_size
from xefm.i18n import core as _tr


def file_extension(name):
    """The extension of ``name`` for grouping files by it: from the last dot,
    composed and lowercased — ``''`` for a name with none, or with only a
    leading dot (``.bashrc``)."""
    name = name_key.nfc(name)
    dot = name.rfind('.')
    return name[dot:].lower() if dot > 0 else ""


class FileListManager:
    """Manages file lists, sorting, filtering, and selection.
    
    This class handles all file list management operations for file panes,
    including refreshing directory contents, sorting entries, applying filters,
    and managing file selection state.
    """
    
    def __init__(self, config):
        self.config = config
        self.show_hidden = config.SHOW_HIDDEN_FILES
        self.log_manager = None  # Will be set by FileManager if available
        # Use module-level getLogger - no need to check if log_manager exists
        from xefm.log_manager import getLogger
        self.logger = getLogger("FileList")
    
    def refresh_files(self, pane_data):
        """Refresh a pane's file list synchronously: read the directory, apply
        the filter, sort, and reconcile the cursor/selection.

        This is ``compute_listing`` (the blocking I/O) followed by
        ``apply_listing`` (the pane mutation). The two are split so a caller can
        run the I/O on a worker thread and apply the result on the UI thread
        without freezing on a slow remote directory; ``refresh_files`` keeps the
        simple synchronous contract for local paths and existing callers.

        For a **virtual pane** (a search-results feed, ``pane_data['virtual']``
        set) there is no directory to read: the listing is rebuilt from the
        explicit result set — surviving paths are re-stat'd (vanished ones dropped),
        then filtered/sorted in memory. This is the single choke point that makes
        sort, filter, and post-op reconciliation Just Work on a virtual pane.

        Args:
            pane_data: Dictionary containing pane state (``path``,
                ``filter_pattern``, ``sort_mode``, ``sort_reverse``, cursor,
                selection).

        Updates ``pane_data['files']`` and ``pane_data['file_info']``, and
        reconciles ``focused_index`` / ``selected_files``.
        """
        virtual = pane_data.get('virtual')
        if virtual:
            result = self.compute_virtual_listing(
                virtual['results'],
                filter_pattern=pane_data.get('filter_pattern'),
                sort_mode=pane_data['sort_mode'],
                sort_reverse=pane_data['sort_reverse'],
                rel_root=virtual.get('root'),
            )
            self.prune_virtual(virtual, result)
            self.apply_listing(pane_data, result)
            return
        result = self.compute_listing(
            pane_data['path'],
            filter_pattern=pane_data.get('filter_pattern'),
            sort_mode=pane_data['sort_mode'],
            sort_reverse=pane_data['sort_reverse'],
        )
        self.apply_listing(pane_data, result)

    @staticmethod
    def prune_virtual(virtual, result):
        """Drop the paths a :meth:`compute_virtual_listing` pass found gone from
        the virtual set it was computed for, and their metadata in step — so a
        file moved or deleted by an operation leaves the set rather than coming
        back on the next refresh. Mutates pane state: UI thread only."""
        survivors = result['survivors']
        virtual['results'] = survivors
        keys = {str(p) for p in survivors}
        virtual['meta'] = {k: v for k, v in virtual.get('meta', {}).items()
                           if k in keys}

    def compute_listing(self, path, *, filter_pattern=None, sort_mode='filename',
                        sort_reverse=False, overlay=None):
        """Read ``path`` and return its listing as a plain dict — **no pane
        mutation**, so this is safe to call on a worker thread.

        Does the blocking work (``iterdir`` + per-entry ``is_dir``/``stat`` for
        the sort and the display cache), honouring ``self.show_hidden`` and the
        optional ``filter_pattern``. Returns
        ``{"ok": bool, "files": [...], "file_info": {...}}``; on any error
        ``ok`` is False with empty lists, and ``error`` says why in a few words
        for the pane to show in place of "(empty)" (the error is logged too).
        The caller installs the result with :meth:`apply_listing`.
        """
        reason = "Cannot read this folder"
        try:
            # Import archive exceptions for specific error handling
            from xefm.archive import (
                ArchiveError, ArchiveNavigationError, ArchiveCorruptedError,
                ArchivePermissionError
            )

            # Read the directory and every entry's attributes in one pass, so a
            # large directory on a network mount costs one bulk enumeration
            # rather than a round trip per file (see xefm.dir_scan).
            all_entries = listdir_attrs(path)

            # Filter hidden files if needed — a leading dot, or the platform's
            # own mark, which on Windows is a file attribute the one-pass scan
            # already collected (issue #284).
            if not self.show_hidden:
                all_entries = [(entry, attrs) for entry, attrs in all_entries
                               if not is_hidden(entry.name, attrs)]

            return self._assemble_listing(
                all_entries, filter_pattern=filter_pattern,
                sort_mode=sort_mode, sort_reverse=sort_reverse, overlay=overlay)

        except ArchiveNavigationError as e:
            # Archive navigation error - path doesn't exist in archive
            user_msg = getattr(e, 'user_message', str(e))
            self.logger.error(f"Archive navigation error: {user_msg}")
            self.logger.error(f"Archive navigation error: {path}: {e}")
            reason = "Not found in the archive"
        except ArchiveCorruptedError as e:
            # Archive is corrupted
            user_msg = getattr(e, 'user_message', str(e))
            self.logger.error(f"Corrupted archive: {user_msg}")
            self.logger.error(f"Corrupted archive: {path}: {e}")
            reason = "Corrupted archive"
        except ArchivePermissionError as e:
            # Permission denied for archive
            user_msg = getattr(e, 'user_message', str(e))
            self.logger.error(f"Permission denied: {user_msg}")
            self.logger.error(f"Archive permission denied: {path}: {e}")
            reason = "Permission denied"
        except ArchiveError as e:
            # Generic archive error
            user_msg = getattr(e, 'user_message', str(e))
            self.logger.error(f"Archive error: {user_msg}")
            self.logger.error(f"Archive error: {path}: {e}")
            reason = "Cannot read the archive"
        # One line, and the path in it once. These reach the log pane, where a
        # failed navigation should read as a single fact — not as the three
        # copies of the path that ``{path}: {e}`` produced, the errno text
        # having already named it twice.
        except PermissionError:
            self.logger.error(f"Permission denied: {path}")
            reason = "Permission denied"
        except NotADirectoryError:
            # Not logged here: a navigation that may name a file (a favorite)
            # goes to its directory instead, and apply_listing — which knows
            # whether the pane asked for that — reports the rest.
            return {"ok": False, "files": [], "file_info": {},
                    "not_a_directory": True, "error": "Not a folder"}
        except FileNotFoundError:
            self.logger.error(f"Directory not found: {path}")
            return {"ok": False, "files": [], "file_info": {},
                    "missing": True, "error": "Folder not found"}
        except OSError as e:
            # Here the errno text is the whole story ("Operation timed out",
            # "Host is down"), so it stays — but on its own, without the
            # filename pathlib appends to it.
            self.logger.error(f"Cannot read directory {path}: {e.strerror or e}")
            if e.strerror:
                reason = f"Cannot read this folder: {e.strerror}"
            if is_gone_error(e):
                return {"ok": False, "files": [], "file_info": {},
                        "missing": True, "error": reason}
        except Exception as e:
            self.logger.error(f"Unexpected error reading directory {path}: {e}")
        return {"ok": False, "files": [], "file_info": {}, "error": reason}

    def compute_virtual_listing(self, paths, *, filter_pattern=None,
                                sort_mode='filename', sort_reverse=False,
                                rel_root=None, derive_root=False, cancel=None,
                                entries=None, overlay=None):
        """Build a listing dict from an explicit list of ``Path`` objects — a
        virtual pane (a search-results feed, an imported list) — instead of
        reading a directory. **No pane mutation**, so a worker thread can call
        it; blocking I/O, so one should.

        Each path's attributes are read once, and that read is the existence
        check too (:func:`xefm.path_list.probe`): a path that is gone is left out
        of the listing, and ``survivors`` in the result names what is left, for
        :meth:`prune_virtual` to write back on the UI thread. ``missing`` and
        ``unreachable`` count what was left out, and why.

        Applies the filename filter and the sort in memory and builds the
        display-info cache, mirroring :meth:`compute_listing`'s tail so
        :meth:`apply_listing` installs it unchanged. Always ``ok``: there is no
        directory whose read could fail, only rows that are or are not there.

        ``derive_root`` names the rows relative to the survivors' common
        ancestor instead of ``rel_root``, and returns that ancestor as ``root``
        — :data:`~xefm.name_key.WHOLE_PATH` where there is none.

        Unlike :meth:`compute_listing` this does **not** apply the hidden-file
        filter: a list someone produced, or a search that already honoured
        ``show_hidden``, has no single directory whose dotfiles to hide.

        ``entries`` — ``[(Path, attrs), …]`` already read, by a walk that had
        them from its own listings (flat view) — stands in for the probe:
        reading every row again would double the round trips on a remote tree,
        to learn nothing the walk did not."""
        if entries is not None:
            probed = path_list.Probed(list(entries), 0, 0)
        else:
            probed = path_list.probe(paths, cancel=cancel)
        if derive_root:
            rel_root = path_list.common_root(
                [p for p, _ in probed.entries]) or name_key.WHOLE_PATH
        result = self._assemble_listing(
            probed.entries, filter_pattern=filter_pattern,
            sort_mode=sort_mode, sort_reverse=sort_reverse, rel_root=rel_root,
            overlay=overlay)
        result['root'] = rel_root
        result['survivors'] = [p for p, _ in probed.entries]
        result['missing'] = probed.missing
        result['unreachable'] = probed.unreachable
        return result

    def _assemble_listing(self, entries, *, filter_pattern=None,
                          sort_mode='filename', sort_reverse=False, rel_root=None,
                          overlay=None):
        """Turn ``[(Path, attrs), …]`` into a listing dict: apply the filename
        filter, sort, and build the display cache — all from ``attrs``, with no
        filesystem access at all.

        This is the half of a listing that does not depend on the disk, split
        out so it can run twice: once behind :meth:`compute_listing`, and again
        on every later sort or filter change straight from the snapshot it
        returns in ``entries`` (see :meth:`recompute_listing`).
        """
        attrs = {str(p): a for p, a in entries}
        paths = [p for p, _ in entries]

        # The compared name — NFC, and relative to ``rel_root`` where there is
        # one (see :mod:`xefm.name_key`) — filled into the attribute record the
        # first time a listing is assembled. For a directory pane that is a
        # worker thread, and the record travels on in ``entries``, so every
        # later re-sort, filter keystroke and i-search pass reads it back
        # instead of re-normalizing the whole pane on the UI thread.
        for p, a in entries:
            if 'cmp_name' not in a:
                a['cmp_name'] = name_key.compare_name(p, rel_root)

        # Apply the filter if active (only to files, not directories)
        if filter_pattern:
            paths = self._apply_filter_pattern(paths, attrs, filter_pattern)

        files = self.sort_entries(paths, sort_mode, sort_reverse, attrs=attrs)
        if overlay is not None:
            files = self._sort_by_overlay(files, attrs, overlay)
        return {"ok": True, "files": files,
                "file_info": self._build_file_info(files, attrs=attrs),
                "entries": entries}

    def _apply_filter_pattern(self, paths, attrs, filter_pattern):
        """Keep the entries ``filter_pattern`` shows — a typed ``fnmatch`` glob,
        or a filter a config registered (:mod:`xefm.filters`), which is the same
        string either way.

        Directories are kept whatever the filter says, as they always have been:
        one that hid them would strand navigation. A registered predicate that
        raises loses the filter rather than the listing — every entry stays
        visible and the failure is logged once, the same granularity
        :meth:`_sort_by_user_key` uses and for the same reason. It fails *open*
        deliberately: a filter that quietly hides half a directory is how a file
        gets caught in an operation its user could not see.
        """
        try:
            match = filters.matcher(filter_pattern)
            return [p for p in paths
                    if attrs[str(p)]['is_dir'] or match(p, attrs[str(p)])]
        except Exception as e:
            self.logger.error(
                f"Filter '{filter_pattern}' failed ({e}); showing every entry")
            return paths

    def recompute_listing(self, pane_data, *, filter_pattern=None,
                          sort_mode='filename', sort_reverse=False):
        """Re-filter and re-sort a pane from the snapshot its last listing left
        behind — **no filesystem access**, so it costs microseconds where a
        re-read of the same directory on a NAS costs seconds.

        A sort or filter change needs no information the previous listing did
        not already collect: ``entries`` holds every entry with its
        ``is_dir``/``size``/``mtime``. Returns a listing dict for
        :meth:`apply_listing`, or ``None`` if the pane has no snapshot yet
        (nothing listed, or the listing failed) and the caller must re-list.

        The snapshot is taken *before* the filename filter, so widening or
        clearing a filter restores entries without re-reading. It is taken
        *after* the hidden-file filter, so toggling ``show_hidden`` does need a
        real re-list.

        Reads the pane, so it belongs on the UI thread; a caller running the
        re-sort on a worker pulls the snapshot out first and calls
        :meth:`recompute_from_snapshot`.
        """
        entries = pane_data.get('_listing_entries')
        if entries is None:
            return None
        virtual = pane_data.get('virtual')
        return self.recompute_from_snapshot(
            entries, filter_pattern=filter_pattern,
            sort_mode=sort_mode, sort_reverse=sort_reverse,
            rel_root=virtual.get('root') if virtual else None)

    def recompute_from_snapshot(self, entries, *, filter_pattern=None,
                                sort_mode='filename', sort_reverse=False,
                                rel_root=None, overlay=None):
        """:meth:`recompute_listing` with the pane taken out of it — every input
        passed in, nothing read from pane state, so a worker thread can call it.

        That matters now that a sort key can come from a user's config: the
        built-in keys are microseconds of arithmetic over data already in hand,
        but a registered one is arbitrary code over every entry, and it must not
        be able to hold the UI thread."""
        return self._assemble_listing(
            entries, filter_pattern=filter_pattern,
            sort_mode=sort_mode, sort_reverse=sort_reverse, rel_root=rel_root,
            overlay=overlay)

    def _sort_by_overlay(self, files, attrs, overlay):
        """Re-order an already sorted listing by an attribute's values — the
        sort a pane puts over its own for this directory only.

        ``overlay`` is ``(name, values, reverse)``, ``values`` a snapshot of
        what the pane already had (``{str(path): value}``): nothing here
        computes one. Directories still lead; within each group the rows with a
        value come in its order, then the rest, last whichever way the sort
        runs, in the order the pane's own sort gave them. Values that will not
        compare lose the overlay rather than the listing, logged once."""
        from xefm import attributes
        name, values, reverse = overlay
        attr = attributes.get(name)
        kind = attr.type if attr is not None else "text"

        def group(members):
            known = [e for e in members if attributes.has_value(values.get(str(e)))]
            rest = [e for e in members if not attributes.has_value(values.get(str(e)))]
            known.sort(key=lambda e: attributes.sort_key(kind, values[str(e)]),
                       reverse=reverse)
            return known + rest

        try:
            dirs = [e for e in files if attrs.get(str(e), {}).get('is_dir')]
            others = [e for e in files if not attrs.get(str(e), {}).get('is_dir')]
            return group(dirs) + group(others)
        except Exception as e:
            self.logger.error(f"Sort by '{name}' failed ({e}); keeping the pane's own order")
            return files

    def _build_file_info(self, files, attrs=None):
        """Populate the per-entry display cache (size/date strings, is_dir) once
        at load time, so rendering never issues a ``stat``. Shared by the
        directory listing and the virtual (search-results) listing.

        ``attrs`` maps ``str(path)`` to the record the listing already collected
        (see :mod:`xefm.dir_scan`); an entry missing from it is read per file, so
        a caller that has no attributes still works.
        """
        attrs = attrs or {}
        file_info = {}
        for file_path in files:
            file_key = str(file_path)
            a = attrs.get(file_key) or attrs_via_path(file_path)
            try:
                if a['ok']:
                    size_str = "<DIR>" if a['is_dir'] else format_size(
                        a['size'], compact=True)
                    date_str = self._format_date(a['mtime'])
                else:
                    # Unreadable (typically a broken symlink): is_link stays
                    # true, describing the link rather than its missing target.
                    size_str = date_str = '---'
            except Exception:
                # One entry that will not format (an out-of-range timestamp, say)
                # shows as unknown rather than costing the whole listing.
                size_str = date_str = '---'
            file_info[file_key] = {
                'size_str': size_str,
                'date_str': date_str,
                'is_dir': a['is_dir'],
                'is_link': a['is_link'],
                # The same predicate the hidden-files toggle filters on — a
                # leading dot *or* the platform attribute — so an entry the
                # toggle calls hidden is also the one the pane renders as hidden
                # (issue #354). Free: the attribute is already in the record.
                'hidden': is_hidden(getattr(file_path, 'name', '')
                                    or os.path.basename(file_key), a),
                'cmp_name': a.get('cmp_name') or name_key.compare_name(file_path),
            }
        return file_info

    def apply_listing(self, pane_data, result):
        """Install a :meth:`compute_listing` result into ``pane_data`` and
        reconcile the cursor and selection — the pane-mutating tail of a refresh,
        run on the UI thread. On an error result (``ok`` False) the pane is
        emptied and the cursor reset, matching the old ``refresh_files`` error
        path (selection is left untouched)."""
        # Whether the directory could be read at all. A caller cannot infer it
        # from the installed listing — an empty directory and an unreadable one
        # both leave ``files`` empty — and a navigation needs to know, because
        # one that failed should not have moved the pane (see
        # ``XeFMApp._jump_pane_to``).
        pane_data['listing_ok'] = bool(result.get("ok"))
        # A path that turned out to be a file: a navigation that accepts one
        # (``_lands_on_file``, set by ``XeFMApp._jump_pane_to``) goes to its
        # directory instead, so only everyone else is told it failed.
        pane_data['listing_not_dir'] = bool(result.get("not_a_directory"))
        lands_on_file = pane_data.pop('_lands_on_file', False)
        if pane_data['listing_not_dir'] and not lands_on_file:
            self.logger.error(f"Not a directory: {pane_data.get('path')}")
        # Shown in place of "(empty)" (``FilePane.draw``), so a folder that
        # cannot be listed does not pass for an empty one (#909).
        pane_data['error'] = None if result.get("ok") else (
            result.get("error") or "Cannot read this folder")
        if not result.get("ok"):
            pane_data['files'] = []
            pane_data['focused_index'] = 0
            # Drop the snapshot: a failed listing must not leave a later sort
            # re-filtering entries from a directory we can no longer read.
            pane_data['_listing_entries'] = None
            return
        pane_data['files'] = result['files']
        pane_data['file_info'] = result['file_info']
        # Keep the pre-filter entry snapshot so a later sort or filter change
        # rebuilds from it instead of re-reading the directory (#183).
        pane_data['_listing_entries'] = result.get('entries')

        # Ensure focused index is valid
        if pane_data['files']:
            pane_data['focused_index'] = min(pane_data['focused_index'], len(pane_data['files']) - 1)
        else:
            pane_data['focused_index'] = 0

        # Clean up selected files - remove any that no longer exist
        current_file_paths = {str(f) for f in pane_data['files']}
        pane_data['selected_files'] = pane_data['selected_files'] & current_file_paths
    
    def _natural_sort_key(self, text):
        """
        Generate a natural sort key that handles numeric parts as numbers.
        
        Converts "Test10.txt" into ['test', 10, '.txt'] so it sorts numerically.
        
        Args:
            text: String to convert to natural sort key
            
        Returns:
            List of alternating strings and integers for natural sorting
        """
        import re
        
        def convert(part):
            """Convert numeric strings to integers, leave others as lowercase strings"""
            return int(part) if part.isdigit() else part.lower()
        
        # Split on digit sequences, keeping the digits
        parts = re.split(r'(\d+)', text)
        return [convert(part) for part in parts]
    
    def sort_entries(self, entries, sort_mode, reverse=False, attrs=None):
        """Sort file entries based on the specified mode

        Args:
            entries: List of Path objects to sort
            sort_mode: 'filename', 'extension', 'size' or 'timestamp' — or a
                mode a config registered. Old spellings ('name', 'ext', 'date',
                'type') resolve through :func:`xefm.sort_keys.canonical`.
            reverse: Whether to reverse the sort order
            attrs: Optional ``{str(path): record}`` from the listing that
                produced ``entries`` (see :mod:`xefm.dir_scan`). Every key the
                sort needs — is_dir, size, mtime — comes from here, so sorting
                issues no filesystem calls. Entries missing from it are read per
                file, so callers with no attributes still work.

        Returns:
            Sorted list with directories always first

        The name sort orders by the entry's *compared* name — NFC, and relative
        to the pane root on a search-results pane — which the listing left in
        ``attrs['cmp_name']``. See :mod:`xefm.name_key` for why that is not the
        same string as the one on disk.

        ``sort_mode`` may also name a key a config registered (:mod:`xefm.sort_keys`),
        which then replaces the built-in for that mode. A registered key that
        raises, or returns values that will not compare with each other, loses
        the whole sort rather than one entry: the order falls back to the
        built-in name sort and the failure is logged once. Per-entry isolation
        would be the wrong granularity here — a key that is broken is broken for
        every file, and would otherwise emit one traceback per row.
        """
        # One canonicalization for the whole sort: callers reach this from a
        # config, from saved state and from tests, all of which may carry an old
        # spelling (xefm.sort_keys.ALIASES).
        sort_mode = sort_keys.canonical(sort_mode)
        attrs = dict(attrs) if attrs else {}
        for entry in entries:
            key = str(entry)
            a = attrs.get(key)
            if a is None:
                a = attrs[key] = attrs_via_path(entry)
            if 'cmp_name' not in a:
                # A caller with no listing behind it — a direct ``sort_entries``
                # call, or an entry the listing never saw — still orders by the
                # compared name rather than by the raw one.
                a['cmp_name'] = name_key.compare_name(entry)

        user_key = sort_keys.key_for(sort_mode)
        if user_key is not None:
            ordered = self._sort_by_user_key(entries, attrs, sort_mode,
                                             user_key, reverse)
            if ordered is not None:
                return ordered
            sort_mode = 'filename'  # the fallback the failure was logged against

        def get_sort_key(entry):
            """Generate sort key for an entry, from the cached attributes"""
            a = attrs[str(entry)]
            if sort_mode == 'size':
                # Directories and unreadable entries sort as 0, as before.
                return a['size']
            elif sort_mode == 'timestamp':
                return a['mtime']
            elif sort_mode == 'extension':
                if a['is_dir']:
                    return ""  # Directories first (no extension)
                else:
                    # Use the same extension logic as rendering
                    filename = name_key.nfc(entry.name)
                    dot_index = filename.rfind('.')
                    if dot_index <= 0:
                        return ""  # No extension
                    extension = filename[dot_index:]
                    # Check extension length limit (same as rendering)
                    max_ext_length = self.config.MAX_EXTENSION_LENGTH
                    if len(extension) > max_ext_length:
                        return ""  # Extension too long, treat as no extension
                    return extension.lower()
            else:  # filename (default)
                return self._natural_sort_key(a['cmp_name'])

        # Separate directories and files using the cached attributes
        directories = [e for e in entries if attrs[str(e)]['is_dir']]
        files = [e for e in entries if not attrs[str(e)]['is_dir']]

        # Sort each group separately
        sorted_dirs = sorted(directories, key=get_sort_key, reverse=reverse)
        sorted_files = sorted(files, key=get_sort_key, reverse=reverse)
        
        # Always put directories first
        return sorted_dirs + sorted_files
    
    def _sort_by_user_key(self, entries, attrs, sort_mode, user_key, reverse):
        """Order ``entries`` with a config-registered key, or ``None`` if it
        could not be done — the caller then falls back to the built-in name sort.

        Directories still lead and ``reverse`` still applies: a registered key
        only decides the order within a group, so a config never has to
        re-implement either. Entries are handed
        :meth:`~xefm.user_api.EntryInfo._from_attrs` objects built from the
        listing's own records, so a key reading ``size`` or ``mtime`` costs no
        filesystem call.
        """
        from xefm.user_api import EntryInfo   # imported here: user_api imports us
        try:
            def key(entry):
                return user_key(EntryInfo._from_attrs(entry, attrs[str(entry)]))

            directories = [e for e in entries if attrs[str(e)]['is_dir']]
            files = [e for e in entries if not attrs[str(e)]['is_dir']]
            return (sorted(directories, key=key, reverse=reverse)
                    + sorted(files, key=key, reverse=reverse))
        except Exception as e:
            self.logger.error(
                f"Sort key '{sort_mode}' failed ({e}); sorting by filename")
            return None

    def get_sort_description(self, pane_data):
        """Get a human-readable description of the current sort mode, using the
        same key names the sort dialog and the menu show (Filename / Extension /
        Size / Timestamp)."""
        overlay = pane_data.get('sort_overlay')
        if overlay and overlay.get('path') == str(pane_data.get('path')):
            from xefm import attributes
            attr = attributes.get(overlay['attr'])
            arrow = '↓' if overlay['reverse'] else '↑'
            return f"{attributes.shown_label(attr) if attr else overlay['attr']} {arrow} (this folder)"
        mode = pane_data['sort_mode']
        reverse = pane_data['sort_reverse']

        description = sort_keys.label(mode)
        if reverse:
            description += ' ↓'
        else:
            description += ' ↑'
        
        return description
    def _format_date(self, timestamp):
        """Format date/time based on configured format.
        
        Args:
            timestamp: Unix timestamp
            
        Returns:
            str: Formatted date/time string
        """
        from xefm.const import DATE_FORMAT_FULL, DATE_FORMAT_SHORT
        
        dt = datetime.fromtimestamp(timestamp)
        date_format = self.config.DATE_FORMAT
        
        if date_format == DATE_FORMAT_FULL:
            # YYYY-MM-DD HH:mm:ss
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        else:  # DATE_FORMAT_SHORT (default)
            # YY-MM-DD HH:mm
            return dt.strftime("%y-%m-%d %H:%M")
    
    def get_file_info(self, path, pane_data=None):
        """Get file information for display.
        
        This method first checks the file_info cache to avoid filesystem calls
        during rendering. If cache miss, falls back to stat() call.
        
        Args:
            path: Path object for the file
            pane_data: Optional pane data dictionary containing file_info cache
            
        Returns:
            Tuple of (size_str, date_str)
        """
        # Try cache first if pane_data provided
        if pane_data and 'file_info' in pane_data:
            file_key = str(path)
            if file_key in pane_data['file_info']:
                info = pane_data['file_info'][file_key]
                return info['size_str'], info['date_str']
        
        # Cache miss or no pane_data - fall back to stat()
        try:
            stat_info = path.stat()
            
            # Format size - display "<DIR>" for directories
            if path.is_dir():
                size_str = "<DIR>"
            else:
                size_str = format_size(stat_info.st_size, compact=True)
            
            # Format date based on configured format
            date_str = self._format_date(stat_info.st_mtime)
            
            return size_str, date_str
        except Exception:
            # Catch all exceptions including SSH errors, permission errors, etc.
            # Return placeholder values instead of propagating the error
            return "---", "---"
    
    def toggle_selection(self, pane_data, move_cursor=True, direction=1):
        """Toggle selection of current file/directory and optionally move cursor.
        
        This method toggles the selection state of the currently focused file
        and optionally moves the cursor to the next/previous file.
        
        Args:
            pane_data: Dictionary containing pane state
            move_cursor: If True, move cursor after toggling selection
            direction: Direction to move cursor (1 for down, -1 for up)
        
        Returns:
            Tuple of (success: bool, message: str)
        
        Updates:
            - pane_data['selected_files']: Set of selected file paths
            - pane_data['focused_index']: Current cursor position (if move_cursor=True)
        """
        if not pane_data['files']:
            return False, "No files to select"
            
        focused_file = pane_data['files'][pane_data['focused_index']]
        file_path_str = str(focused_file)
        
        if file_path_str in pane_data['selected_files']:
            pane_data['selected_files'].remove(file_path_str)
            message = f"Deselected: {focused_file.name}"
        else:
            pane_data['selected_files'].add(file_path_str)
            message = f"Selected: {focused_file.name}"
        
        # Move cursor if requested
        if move_cursor:
            if direction > 0 and pane_data['focused_index'] < len(pane_data['files']) - 1:
                pane_data['focused_index'] += 1
            elif direction < 0 and pane_data['focused_index'] > 0:
                pane_data['focused_index'] -= 1
        
        return True, message
    
    def toggle_all_files_selection(self, pane_data):
        """Toggle selection status of all files (not directories) in current pane"""
        if not pane_data['files']:
            return False, "No files to select in current directory"
        
        # Get all files (not directories) in current pane
        files_only = []
        for file_path in pane_data['files']:
            if not file_path.is_dir():
                files_only.append(file_path)
        
        if not files_only:
            return False, "No files to select in current directory"
        
        # Inverse selection status for each file
        files_only_str = {str(f) for f in files_only}
        selected_count = 0
        deselected_count = 0
        
        for file_str in files_only_str:
            if file_str in pane_data['selected_files']:
                # Currently selected, deselect it
                pane_data['selected_files'].discard(file_str)
                deselected_count += 1
            else:
                # Currently not selected, select it
                pane_data['selected_files'].add(file_str)
                selected_count += 1
        
        message = f"Inversed selection: {selected_count} selected, {deselected_count} deselected"
        return True, message
    
    def toggle_all_items_selection(self, pane_data):
        """Toggle selection status of all items (files and directories) in current pane"""
        if not pane_data['files']:
            return False, "No items to select in current directory"
        
        # Get all items
        all_items = pane_data['files']
        
        if not all_items:
            return False, "No items to select in current directory"
        
        # Inverse selection status for each item
        all_items_str = {str(f) for f in all_items}
        selected_count = 0
        deselected_count = 0
        
        for item_str in all_items_str:
            if item_str in pane_data['selected_files']:
                # Currently selected, deselect it
                pane_data['selected_files'].discard(item_str)
                deselected_count += 1
            else:
                # Currently not selected, select it
                pane_data['selected_files'].add(item_str)
                selected_count += 1
        
        message = f"Inversed selection: {selected_count} selected, {deselected_count} deselected"
        return True, message

    def toggle_matches_selection(self, pane_data, indices):
        """Select every item at ``indices``, or clear them when all of them are
        already selected.

        The bulk half of incremental search: the bar has just counted the matches
        for a pattern, and this marks that whole set in one key (issue #347).

        Not an item-by-item inversion like ``toggle_all_*_selection``: half a
        match set flipping each way is not a useful outcome for a search, where
        the question is "mark these" and the answer to a second press is "no,
        undo that". Items *outside* the match set keep their selection either
        way, so narrowing the pattern and marking again accumulates.

        Args:
            pane_data: Pane data dictionary
            indices: Indices into ``pane_data['files']`` (what ``find_matches``
                returns with ``return_indices_only``)

        Returns:
            Tuple of (success: bool, message: str)
        """
        files = pane_data['files']
        paths = [str(files[i]) for i in indices if 0 <= i < len(files)]
        if not paths:
            return False, "No matches to select"
        selected = pane_data['selected_files']
        plural = "" if len(paths) == 1 else "es"
        if all(p in selected for p in paths):
            selected.difference_update(paths)
            return True, f"Deselected {len(paths)} match{plural}"
        selected.update(paths)
        return True, f"Selected {len(paths)} match{plural}"

    def select_by_pattern(self, pane_data, pattern, select=True):
        """Add every *file* whose name ``pattern`` matches to the selection, or
        remove them when ``select`` is false (issue #544).

        ``pattern`` is read exactly as the ';' filter reads it — space- or
        ``;``-separated globs, or the name of a filter a config defines — and
        goes through :func:`xefm.filters.matcher`, so the comparison is the
        filter's: composed, case-insensitive, and against the pane-relative name
        a search-results pane shows. A pattern that filters a pane down to some
        files selects those same files here.

        Directories are left alone, as ``toggle_select_files`` leaves them: the
        filter keeps them visible whatever the pattern says, so it has never had
        an answer for them to borrow.

        Returns:
            Tuple of (success: bool, message: str)
        """
        pattern = pattern.strip()
        if not pattern:
            return False, "No pattern given"
        files = pane_data['files']
        info_cache = pane_data.get('file_info') or {}
        # The listing's own attribute records, so a defined filter's predicate
        # sees real sizes and dates; a pane without a snapshot falls back to the
        # display cache, which has the two fields a glob needs.
        records = {str(p): a for p, a in (pane_data.get('_listing_entries') or ())}
        try:
            match = filters.matcher(pattern)
            hits = []
            for p in files:
                key = str(p)
                a = records.get(key) or info_cache.get(key) or {}
                if 'cmp_name' not in a:
                    a = {**a, 'cmp_name': name_key.compare_name(p)}
                is_dir = a['is_dir'] if 'is_dir' in a else p.is_dir()
                if not is_dir and match(p, a):
                    hits.append(key)
        except Exception as e:
            self.logger.error(f"Pattern '{pattern}' failed: {e}")
            return False, f"Pattern '{filters.label(pattern)}' failed: {e}"
        return self._apply_bulk_selection(
            pane_data, hits, select, f"matching '{filters.label(pattern)}'")

    def select_same_extension(self, pane_data):
        """Add every file with the focused file's extension to the selection
        (issue #544) — no prompt, the cursor is the question.

        The extension is everything from the last dot of the name, compared
        case-insensitively, so the cursor on ``a.JPG`` selects ``b.jpg`` too.
        A name with no extension (or only a leading dot, ``.bashrc``) selects
        the other files with none. Unlike the extension column and sort, there
        is no length cap: ``MAX_EXTENSION_LENGTH`` decides what fits on screen,
        not which files belong together.

        Returns:
            Tuple of (success: bool, message: str)
        """
        files = pane_data['files']
        if not files:
            return False, "No files in current directory"
        info_cache = pane_data.get('file_info') or {}

        def is_dir(p):
            info = info_cache.get(str(p))
            return info['is_dir'] if info else p.is_dir()

        focused = files[min(pane_data['focused_index'], len(files) - 1)]
        if is_dir(focused):
            return False, "The cursor is not on a file"
        ext = file_extension(focused.name)
        hits = [str(p) for p in files
                if not is_dir(p) and file_extension(p.name) == ext]
        return self._apply_bulk_selection(
            pane_data, hits, True,
            f"with extension '{ext}'" if ext else "without an extension")

    @staticmethod
    def _apply_bulk_selection(pane_data, hits, select, what):
        """Add ``hits`` to, or remove them from, the pane's selection and say how
        many actually changed — the part select/unselect-by-pattern and
        same-extension share."""
        if not hits:
            return False, f"No files {what}"
        chosen = pane_data['selected_files']
        if select:
            changed = [k for k in hits if k not in chosen]
            chosen.update(changed)
            verb = "Selected"
        else:
            changed = [k for k in hits if k in chosen]
            chosen.difference_update(changed)
            verb = "Unselected"
        noun = "file" if len(changed) == 1 else "files"
        return True, f"{verb} {len(changed)} {noun} {what}"

    def select_range(self, pane_data):
        """Select every item between the nearest already-selected item and the
        cursor, inclusive — the keyboard's answer to a Shift-click (issue #266).

        The anchor is the nearest selected item *above* the cursor, and only when
        there is none above, the nearest one below: marking an item and then
        moving either way reaches the same run with the same key, so there is no
        dead end to learn. Everything in the span is added; nothing outside it is
        touched and nothing is ever deselected, so several runs accumulate the
        way repeated searches do in ``toggle_matches_selection``.

        The span is read from ``focused_index`` and the cursor is left alone: the
        item under it is the end of the run, not a step on the way.

        Args:
            pane_data: Pane data dictionary

        Returns:
            Tuple of (success: bool, message: str)
        """
        files = pane_data['files']
        if not files:
            return False, "No items to select"
        selected = pane_data['selected_files']
        if not selected:
            return False, "No selection"

        cursor = pane_data['focused_index']
        anchor = next((i for i in range(cursor - 1, -1, -1)
                       if str(files[i]) in selected), None)
        if anchor is None:
            anchor = next((i for i in range(cursor + 1, len(files))
                           if str(files[i]) in selected), None)
        if anchor is None:
            # Something is selected, but it is the item under the cursor and
            # nothing else: there is no span to fill.
            return False, "No other selected item"

        low, high = (anchor, cursor) if anchor < cursor else (cursor, anchor)
        added = [str(files[i]) for i in range(low, high + 1)
                 if str(files[i]) not in selected]
        if not added:
            return True, f"Range already selected ({high - low + 1} items)"
        selected.update(added)
        plural = "" if len(added) == 1 else "s"
        return True, f"Selected {len(added)} item{plural}"

    def find_matches(self, pane_data, pattern, match_all=False, return_indices_only=False):
        """Find all files matching the search pattern in the current pane.

        The pattern is the shared incremental-search query (``xefm.search_match``):
        whitespace-separated tokens, each matching a name as a "contains" glob or
        through Migemo (romaji -> Japanese, #302), so ``kensaku`` finds
        ``検索結果.txt``. The same matcher backs the filter-list dialogs (#349).

        Args:
            pane_data: Pane data dictionary
            pattern: Search pattern (supports multiple patterns separated by spaces)
            match_all: If True, all patterns must match (AND logic). If False, any pattern can match (OR logic)
            return_indices_only: If True, return list of indices. If False, return list of (index, filename) tuples

        Returns:
            List of matches (either indices or (index, filename) tuples based on
            return_indices_only)
        """
        if not pattern or not pane_data['files']:
            return []

        # Compiled once for the whole pane: the Migemo regex per token is the
        # expensive step, and it does not depend on the file being tested.
        tokens = search_match.compile_query(pattern)
        if not tokens:
            return []

        matches = []
        # The compared name the listing cached, so a keystroke over a large pane
        # costs a dict lookup per entry rather than a fresh normalization. A
        # pane assembled some other way (a bare ``{"files": [...]}``, as the
        # tests build) falls back to deriving it.
        info_cache = pane_data.get('file_info') or {}
        for i, file_path in enumerate(pane_data['files']):
            info = info_cache.get(str(file_path))
            cmp_name = (info or {}).get('cmp_name') or name_key.compare_name(file_path)
            if search_match.hit(tokens, cmp_name, match_all=match_all):
                if return_indices_only:
                    matches.append(i)
                else:
                    matches.append((i, file_path.name))

        return matches
    
    def set_filter(self, pane_data, pattern):
        """Set a pane's filename filter and reset the view state a filter change
        invalidates — **without** re-reading the directory.

        Split out of :meth:`apply_filter` for the same reason ``compute_listing``
        is split out of ``refresh_files``: a caller that re-lists on a worker
        thread still gets the pane-state half in one place, so "what a filter
        change resets" is defined once. See ``XeFMApp._apply_filter``.

        Args:
            pane_data: Dictionary containing pane state
            pattern: Filename pattern (e.g., "*.txt", "test*")
                    Empty string clears the filter
        """
        pane_data['filter_pattern'] = pattern

        # Reset selection and scroll when filter changes
        pane_data['focused_index'] = 0
        pane_data['scroll_offset'] = 0
        pane_data['selected_files'].clear()  # Clear selections when filter changes

    def apply_filter(self, pane_data, pattern):
        """Apply filename filter pattern to the specified pane, synchronously.

        This method sets the filter pattern and refreshes the file list to
        show only files matching the pattern. Directories are always shown.

        Args:
            pane_data: Dictionary containing pane state
            pattern: Filename pattern (e.g., "*.txt", "test*")
                    Empty string clears the filter

        Updates:
            - pane_data['filter_pattern']: Current filter pattern
            - pane_data['files']: Filtered file list (via refresh_files)
        """
        self.set_filter(pane_data, pattern)

        # Refresh files with new filter
        self.refresh_files(pane_data)

        return len(pane_data['files'])
    
    def clear_filter(self, pane_data):
        """Clear the filter for the specified pane"""
        if pane_data['filter_pattern']:
            pane_data['filter_pattern'] = ""
            pane_data['focused_index'] = 0
            pane_data['scroll_offset'] = 0
            self.refresh_files(pane_data)
            return True
        return False
    
    def toggle_hidden_files(self):
        """Toggle showing hidden files"""
        self.show_hidden = not self.show_hidden
        return self.show_hidden
