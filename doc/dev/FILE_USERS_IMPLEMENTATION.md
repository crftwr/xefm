# Programs Using a File — Implementation

User-facing behavior: [`doc/FILE_USERS_FEATURE.md`](../FILE_USERS_FEATURE.md).
Origin: Discussion #916 (the idea behind PowerToys' File Locksmith, built on
OS APIs rather than on PowerToys).

## Pieces

| Where | What |
|-------|------|
| `xefm/file_users.py` | The lookup (`find_users`) and the error classification (`is_in_use_error`, `may_be_in_use`) |
| `xefm/file_operations.py` | `OpError` tags each recorded failure; `name_holders` looks up holders at the end of `_run`; `_submit` turns `result["retry"]` into a callable; `format_op_errors` lists holders |
| `xefm/app.py` | `_report_op_failures` adds **Retry**; `show_file_users` (the action); `_log_file_users` after a failed rename |
| `xefm/trash.py` | `SHFileOperationW` returning 32 / 33 raises `EBUSY`, so a trash failure is classified like the rest |

## The lookup

`find_users(paths)` blocks, so it always runs off the UI thread: on the file
operation's worker, in the action's `Task`, or in a daemon thread for a rename.
It skips anything with a `scheme://` prefix, de-duplicates by PID, marks
XeFM's own PID (`is_self`), and raises `LookupUnavailable` only when the OS
offers no way to look at all.

- **Windows — Restart Manager.** `RmStartSession` → `RmRegisterResources`
  (files only) → `RmGetList`, looping on `ERROR_MORE_DATA`. A directory is
  expanded to the files under it (not through symlinks or junctions), capped
  at `MAX_DIR_FILES`. Each PID gets its executable name from
  `QueryFullProcessImageNameW` and a title from its first visible, unowned
  top-level window (`EnumWindows`), falling back to Restart Manager's
  `strAppName`. Restart Manager does not see a process whose current
  directory is the folder; that is a documented limit, not worked around.
  Restart Manager takes about 0.1 s for each read-only file and next to
  nothing for the others (#1209), and Git's object files are read-only, so a
  repository took 25 s or more in one call nothing could interrupt.
  `_expand_windows_split` therefore returns the read-only files apart, and
  `_rm_lookup` registers each group a batch at a time - one session per
  batch, sized from the last batch's time per file to take about 0.5 s, and
  starting small again for the read-only group - checking the timeout and
  `cancelled` between batches. A lookup stopped either way returns what it
  found so far.
- **macOS / Linux — `lsof -w +c 0 -F pc`.** One run per path: `+f --` for a
  mount point, `+D` for a directory, `--` for a file. Exit status 1 means
  "nothing found". `parse_lsof` reads the `p` / `c` fields. A run that
  exceeds its timeout is skipped, not fatal.
- **Linux without `lsof` — `/proc`.** `proc_users` reads `/proc/<pid>/fd/*`
  and `/proc/<pid>/cwd` links and matches them (a directory matches anything
  under it). It takes the `/proc` root as a parameter so the test can build a
  fake one.

## Which failures trigger it

Every failure a file operation records goes through `_error(path, exc)`,
which builds an `OpError`: a 2-tuple subclass, so every reader that unpacks
`(name, message)` — `format_op_errors`, `ItemResult` in `ctx.copy` / `ctx.move`
outcomes — is unchanged. It carries two flags:

- `in_use` — the OS said so: Windows `winerror` 32 / 33, or `errno` `EBUSY` /
  `ETXTBSY`, anywhere in the exception's `__cause__` / `__context__` chain.
- `lookup` — a lookup could explain it: `in_use`, or on Windows access denied
  (`winerror` 5) on a directory, which is how renaming, moving or removing a
  folder with an open file inside fails. Never set for a non-local path.

The decision against "every `PermissionError`": an access denied on a file is
almost always a real permissions problem, and on macOS / Linux open files
never cause one. The directory case on Windows is the exception that matters,
and it is safe because the dialog shows holders only when the lookup finds
some.

## After a failed operation

`name_holders(result, cancelled, on_start)` runs at the end of `FileOperationService._run`
on the worker thread, before the completion is called. It looks up at most
`_HOLDER_LOOKUPS` (12, what the dialog lists) failed paths flagged `lookup`,
through `find_users_within`, which also says whether it looked at everything.
The lookups share one budget, `_HOLDER_TIMEOUT` (2 s, #1209): each gets what is
left of it, and once it is spent the rest are not started. It stores:

- `result["holders"]` — `{failed path: [FileUser, ...]}`, only the found ones;
- `result["retry"]` — the top-level targets with an `in_use` error or a found
  holder. An in-use error with no holder found (another user's process) is
  still retried: closing something may still help.
- `result["holders_unfinished"]` — the failed paths whose lookup the budget or
  a cancel cut short, or never started.

By then `finish_operation()` has cleared the progress, so the dialog would show
the task's busy label, "Preparing..."; `on_start` swaps it for
`file_users.looking_for_holders` before the first lookup.

`_submit` replaces a non-empty `retry` list with a callable that submits the
same kind, destination and completion again for those targets — through
`_submit`, so the confirmation is skipped. A copy or a move retried onto a
partial destination goes through the conflict dialog as usual.

`XeFMApp._report_op_failures(..., retry=True)` logs one line per holder and,
when `result["retry"]` is callable, shows **Retry** / **OK** with Retry as the
default. The `ctx.copy` / `ctx.move` / `ctx.trash` / `ctx.delete` paths pass
`retry=False`: their `on_done` contract is "called once", and a retry would
call it a second time.

When `holders_unfinished` is not empty the box also says so
(`op.errors.lookup_unfinished`) and offers **Find Programs** before **OK**;
it calls `show_file_users` on those paths - the on-demand lookup, a task with
no time limit (`timeout=None`) that a cancel still stops between batches.

`operation sync` (`_run_sync`) records its errors through `_error` too but does
not look up holders: the directory diff reports its own failures.

## The action

`show_file_users` (filer context, unbound in every preset) is on
**File → Programs Using It…**, the item context menu, and the directory context
menu (with the pane's own directory). It filters out non-local and archive
paths, runs `find_users` in a non-exclusive `Task`, and shows the result in a
message box (names escaped with `md_escape`).

## Not done

- Ending a process — out of scope on purpose.
- An operation journal entry ("failed: in use by X", #888) — there is no
  journal yet; `result["holders"]` is what it would record.
- A lookup in the eject / disconnect path of **Connect to Server** — the
  directory-menu item on the mount point covers it by hand for now.

## Tests

`test/test_file_users.py`: the classification, labels, `lsof` parsing and
argument choice (with `subprocess.run` faked), a real `lsof` lookup of the
test's own open file where `lsof` exists, the `/proc` fallback on a fake
tree, the Windows directory expansion, a Restart Manager lookup on Windows
only, `OpError` tagging, `name_holders`, the error body, and a delete held
open end to end through the service, retried after the "program" lets go.
