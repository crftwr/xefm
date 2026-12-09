# External Programs System

## Overview

The External Programs system lets users run configured external programs from
within XeFM with access to the current file-manager state through environment
variables. It also provides the interactive sub-shell feature.

The live launch path for the picker (**X**) is `XeFMApp._run_program` /
`_watch_program` in `xefm/app.py`; the shared helpers (environment building,
tool resolution) and the sub-shell live in `xefm/external_programs.py`. That
module's `ExternalProgramManager.execute_external_program` is the **legacy**
blocking launcher — it suspends the renderer and hands the terminal to the
child — and is currently not wired to the picker.

This document covers the implementation. For the interactive shell in
particular, see [SUBSHELL_SYSTEM.md](SUBSHELL_SYSTEM.md); for the user-facing
description see [External Programs Feature](../EXTERNAL_PROGRAMS_FEATURE.md).

## Architecture

### `ExternalProgramManager`

```python
ExternalProgramManager(config, log_manager, renderer=None)
```

The class holds the config, the log manager, and the active renderer, and
exposes two entry points:

| Method | Purpose |
|---|---|
| `execute_external_program(pane_manager, program)` | Run one configured program with XeFM environment variables set. |
| `enter_subshell_mode(pane_manager)` | Start an interactive shell (`$SHELL`) with the same environment. |

Both follow the same shape: set up the XeFM environment, suspend the renderer,
run the child process, then restore the renderer and stdio in a `finally` block.

### Module-level helpers

- `xefm_tool(tool_name)` — resolve a tool script to an absolute path, searching
  `~/.xefm/tools/` (user tools, highest priority) then the `tools/` directory
  next to the module (bundled tools; `xefm/tools/` in a source checkout). Returns
  the original name if not found, so execution fails later with a clear error.
- `xefm_python` — path to the correct Python interpreter, resolved once at
  import by `_resolve_xefm_python()`. In an app bundle `sys.executable` names
  the bundle's own launcher, which ignores a script argument, so each bundle
  gets the interpreter shipped inside it: `bin/python3` under `sys.base_prefix`
  on macOS (the embedded framework's `Versions/Current`, `PythonT.framework`
  for the free-threaded build), `runtime\python.exe` on Windows.
  Everywhere else it is `sys.executable`.
- `SUBPROCESS_NO_WINDOW` — `{'creationflags': CREATE_NO_WINDOW}` on Windows,
  empty elsewhere, spread into every *piped* launch (`_run_program`, the legacy
  manager's desktop path). Without it a console program started from the GUI
  backend — which has no console of its own to lend — pops a window for the
  duration of the run, even though its output is already going to pipes. This
  is the reason the Windows bundle can use the console `python.exe`: a tool
  that itself shells out (`code.cmd`, `git`) passes on its pipes only if it has
  a console, so `pythonw.exe` would swallow the grandchild's output and flash
  the grandchild's own window instead. Not applied where the program is meant
  to own the terminal (`options {'terminal': True}`, the sub-shell).
- `build_xefm_env(left_pane, right_pane, current_pane, other_pane)` — the
  `XEFM_*` variables as a dict, ready to merge into a subprocess environment.
  The single source of truth, shared by `_run_program`, the legacy manager,
  and the sub-shell.
- `quote_filenames_with_double_quotes(filenames)` — quote filenames with double
  quotes (escaping `"` and `\`) for safe use in the `XEFM_*_SELECTED` variables.
- `get_selected_or_cursor_files(pane_data)` — the selected files, or the file
  under the cursor when nothing is selected.
- `ensure_common_paths_in_env(env)` — on macOS, prepend common binary paths
  (`/usr/local/bin`, `/opt/homebrew/bin`, …) to `PATH`, since an app launched
  from Finder/Dock does not inherit the user's shell `PATH`. `main()` applies
  it to `os.environ` once at startup, so lookups in XeFM's own process
  (similar-files' `ffmpeg`/`fpcalc`, extensions' required programs) see the
  same `PATH` as launched children (#627).
- `resolve_command(command, env=None)` — replace the program name with the full
  path `shutil.which` finds for it, searching the launch environment's `PATH`
  (the one `ensure_common_paths_in_env` just extended) rather than ours.
  Windows' `CreateProcess` — what `subprocess` calls — searches `PATH` but only
  ever appends `.exe`; it never reads `PATHEXT`. So a bare `code` misses the
  `code.cmd` that a scoop shim, or VS Code's own installer, leaves on `PATH`,
  and the launch fails with "Command not found" even though the same name runs
  from the sub-shell, where cmd.exe *does* read `PATHEXT` (#345). `shutil.which`
  applies `PATHEXT`, and `CreateProcess` runs a `.cmd` handed to it by full
  path. A name `PATH` cannot answer comes back untouched, so the launch still
  fails exactly as it always has and the error still names what the user wrote.
  Every launch goes through it: `_run_program`, `_run_in_terminal` (editor,
  `options {'terminal': True}`, sub-shell), `_launch_associated`, the legacy
  manager, and the `TEXT_DIFF` tool in both diff viewers.

## Configuration

External programs are configured as a `PROGRAMS` list in the config
(`xefm/_config.py`, overridable in `~/.xefm/config.py`). Each entry:

- `name` — display name.
- `command` — command as a list of arguments (executed without a shell, so no
  shell injection).
- `options` (optional) — `terminal` (bool, default `False`): divert the launch
  to `_run_in_terminal` so a full-screen program gets the tty (terminal mode
  only; desktop mode refuses the launch). `auto_return` is deprecated and ignored —
  `validate_config` emits a config warning naming the entries that still carry
  it (the legacy blocking launcher honored it; the picker never blocks).

```python
PROGRAMS = [
    {'name': 'Git Status', 'command': ['git', 'status']},
    {'name': 'Git Log', 'command': ['git', 'log', '--oneline', '-10']},
    {'name': 'My Tool', 'command': [xefm_python, xefm_tool('my_script.py')]},
    {'name': 'Python REPL', 'command': ['python3'],
     'terminal': True},
]
```

## Environment variables

Before running a program (or the sub-shell), `ExternalProgramManager` copies the
current environment and adds:

- `XEFM_ACTIVE` — set to `'1'` to indicate XeFM launched the program.
- `XEFM_LEFT_DIR` / `XEFM_RIGHT_DIR` — left / right pane directory paths.
- `XEFM_THIS_DIR` / `XEFM_OTHER_DIR` — active / inactive pane directory paths.
- `XEFM_LEFT_SELECTED` / `XEFM_RIGHT_SELECTED` — space-separated, double-quoted
  selected filenames in the left / right panes.
- `XEFM_THIS_SELECTED` / `XEFM_OTHER_SELECTED` — same for the active / inactive
  panes.
- `XEFM_LEFT_FOCUSED` / `XEFM_RIGHT_FOCUSED` / `XEFM_THIS_FOCUSED` /
  `XEFM_OTHER_FOCUSED` — the file under the cursor in that pane, in the same
  double-quoted form; empty only when the pane has no rows.

A `*_SELECTED` variable is exactly what Space selected and is **empty when
nothing is selected** — it no longer substitutes the file under the cursor (it
did through XeFM 1.1.0); that file is in `*_FOCUSED` instead, so a program can
require a real selection (`build_xefm_env`, #348). The argv the picker appends
still follows the old rule — the selection, else the focused entry
(`get_selected_or_cursor_files`) — because one argument list cannot carry both.

The working directory is set to the active pane's directory, except when that
pane is browsing a remote path (e.g. S3), in which case it falls back to XeFM's
own working directory.

## Execution flow

### Live path: `XeFMApp._run_program`

The picker launches the program without blocking the UI, identically in
terminal and desktop mode:

1. Resolve arguments and working directory from the active pane (a virtual
   search-results pane passes absolute paths and runs from the search root;
   its `XEFM_THIS_DIR` / `XEFM_THIS_SELECTED` are overridden to match).
2. Build the environment: `ensure_common_paths_in_env` + `build_xefm_env`.
   An entry marked `'terminal': True` (or `options {'terminal': True}`, the
   older spelling; `program_wants_terminal` reads both) diverts here in
   terminal mode:
   `_run_in_terminal(command + args, cwd, env, pause_on_error=True)` suspends
   the display via `backend.suspended()` and blocks until the child exits —
   the same hand-off `edit_file` and the sub-shell use — and a nonzero exit
   holds the terminal until Enter (the prompt goes to `sys.__stdout__`, since
   `sys.stdout` is captured into the log pane). In desktop mode there is no
   terminal, so `_start_session` runs the same command as a terminal session
   in XeFM's own terminal instead and `None` comes back at once — see
   [TERMINAL_SESSIONS_IMPLEMENTATION.md](TERMINAL_SESSIONS_IMPLEMENTATION.md).
3. `subprocess.Popen` — the program name resolved through `resolve_command`
   first — with `stdin=DEVNULL`, `stdout=PIPE`, `stderr=PIPE`, so the
   child never touches the terminal. In TUI mode a direct write would corrupt
   the screen the backend owns (newlines without carriage returns under raw
   mode); in
   desktop mode there may be no terminal at all.
4. `_watch_program` starts daemon reader threads that post complete lines to
   `XeFMApp._log_queue` — the same thread-safe channel as the app's own
   captured stdout/stderr, drained only by the UI thread — tagged `STDOUT`
   (dim) or `STDERR` (red). A waiter thread reports a nonzero exit code once
   the program has exited, giving the pipes `_OUTPUT_DRAIN_S` to empty: a
   launcher such as `code` can leave the editor it started holding them.

Because stdin reads EOF on the piped path, interactive terminal programs must
opt into the hand-off with `'terminal': True`.

### Commands from config.py: `XeFMApp._run_configured`

`TEXT_EDITOR`, `TEXT_DIFF` and the `FILE_ASSOCIATIONS` verbs share one rule
(#900). `command_terminal(value)` reads the marking of a command written
`{'command': ..., 'terminal': bool}`: True, False, or None when unmarked.
`_run_configured(argv, args, terminal=, subject=, on_exit=)`:

| Marking | Terminal mode | Desktop |
|---|---|---|
| True | `_run_in_terminal` (hand-over, waits) | `_start_session` |
| False | `_start_program` background | the same |
| None | as True | as False |

The background launch here is `outlives=True`: a child that may stay after
XeFM quits (an editor) gets `start_new_session=True` and
`restore_signals=False` on POSIX, so the terminal hanging up does not reach
it and SIGPIPE stays ignored - when XeFM is gone and the log pane's pipe
breaks, a write fails with EPIPE rather than killing the editor. It replaced
`_spawn_detached` (a bare `Popen`: output lost, exit unknown, and a console
window flashing on Windows for a `.cmd` launcher, #933).

The viewers reach it through `external_programs.configured_runner()`, which
the app registers at startup (`set_configured_runner`): the diff viewers run
`TEXT_DIFF` there and re-read on `on_exit`, so the directory diff merge no
longer waits inside `backend.suspended()` in the desktop app. Without an app
(a viewer under test) they keep their own launch.

### Legacy path: `ExternalProgramManager.execute_external_program`

Branches on `is_desktop_mode()`: in terminal mode it restores stdio, suspends
the renderer and gives the child the terminal, then waits for Enter unless
`auto_return` is set; in desktop mode it runs with `capture_output=True` and
echoes output to the log pane. Errors are logged with a hint to use
`xefm_tool()`, and a `finally` block resumes the renderer, re-initializes
colors, and restores stdio capture. Kept as the reference implementation for a
future terminal hand-off; not called by the app today.

### A background program is a job (#1155)

A program started without a terminal (`PROGRAMS`, Open With's XeFM rows,
`ctx.run_program`) runs as a `Task` of `kind="program"`, submitted
`detached=True` and `exclusive=False`: no dialog, never queued, listed in the
tasks list and the status bar (as *running*, not a percentage). Its worker polls
`proc.wait()` every `_PROGRAM_POLL` seconds and, once the task is cancelled
(the tasks list, its dialog, Quit's `cancel_all`), stops the whole tree:
`xefm/process_tree.py` starts the child in a session of its own on POSIX
(`killpg`) and in a job object on Windows (`taskkill /T` as the fallback) -
the code the command list (`xefm/command_list.py`) already used, moved there.
The nonzero-exit line and `on_exit` come from the task's `on_done`, on a tick.
Commands from `config.py` (`_run_configured`: `TEXT_EDITOR`, `TEXT_DIFF`,
`FILE_ASSOCIATIONS`) start with `outlives=True` and stay outside: they may be
left open after XeFM quits, so `_watch_program` follows them as before.

## Comparison with sub-shell mode

| | External program | Sub-shell mode |
|---|---|---|
| Purpose | Run one specific program | Interactive shell session |
| Configuration | Pre-configured `PROGRAMS` list | Uses `$SHELL` |
| Environment | XeFM variables set | XeFM variables + `[XeFM]` prompt hint |
| Interaction | Program runs and exits | Full shell session |
| Use case | Quick operations, scripts | Extended command-line work |

`enter_subshell_mode` additionally sets a `[XeFM]` prefix on the prompt variable
the launched shell actually reads — `PS1`/`PROMPT` for a POSIX shell, cmd.exe's
`$`-code `PROMPT` for cmd, nothing for PowerShell — and logs snippets the user
can add to their shell config to show the marker themselves. See
[SUBSHELL_SYSTEM.md](SUBSHELL_SYSTEM.md).

## Authoring external programs

Standards for scripts that integrate with XeFM, folded in from the former
External Programs Policy.

### Use environment variables, not arguments

External programs **must** read XeFM's environment variables rather than expect
command-line arguments. This keeps every program integrated with XeFM's
selection and navigation state in the same way, and lets a program adapt to the
user's current context automatically. (The picker *also* appends the selected
filenames as argv — a convenience for generic launchers like `open` — but XeFM
tools must not rely on it: the environment carries the full four-pane state,
argv only the active selection.)

Directory variables: `XEFM_THIS_DIR`, `XEFM_OTHER_DIR`, `XEFM_LEFT_DIR`,
`XEFM_RIGHT_DIR`. Selection variables (space-separated, double-quoted filenames):
`XEFM_THIS_SELECTED`, `XEFM_OTHER_SELECTED`, `XEFM_LEFT_SELECTED`,
`XEFM_RIGHT_SELECTED` (empty when nothing is selected). Cursor variables (the
focused file, same form): `XEFM_THIS_FOCUSED`, `XEFM_OTHER_FOCUSED`,
`XEFM_LEFT_FOCUSED`, `XEFM_RIGHT_FOCUSED`. Status: `XEFM_ACTIVE` (set to `"1"`
under XeFM).

### Script placement

Bundled end-user programs live in **`xefm/tools/`** and may be executable shell
scripts; user-specific tools go in `~/.xefm/tools/`. Reference them from a
`PROGRAMS` entry via `xefm_tool('script_name.sh')`, which resolves either
location to an absolute path. Follow a descriptive naming convention
(`descriptive_name.sh`).

`ConfigManager.ensure_user_tools_dir()` (called from `load_config()`, i.e. on
every launch) seeds `~/.xefm/tools/` with a copy of the bundled
`example_tool.py` — but only when the directory does not exist yet, so a
deleted example is never resurrected and user files are never overwritten. It
runs before the config module executes, so `xefm_tool('example_tool.py')` in a
config resolves to the user copy from the very first launch.

### Script structure

```bash
#!/bin/bash
# script_name.sh - Brief description
# Uses XeFM environment variables for integration.

# Validate the XeFM environment.
if [ -z "$XEFM_THIS_DIR" ]; then
    echo "Error: XeFM environment variables not set"
    echo "This script should be run from within XeFM"
    exit 1
fi

CURRENT_DIR="$XEFM_THIS_DIR"

if [ -n "$XEFM_THIS_SELECTED" ]; then
    # Parse selected files (properly handles quoted filenames).
    eval "SELECTED_FILES=($XEFM_THIS_SELECTED)"
    for file in "${SELECTED_FILES[@]}"; do
        [ -n "$file" ] && process_file "$CURRENT_DIR/$file"
    done
else
    # No selection — operate on the current directory.
    process_directory "$CURRENT_DIR"
fi
```

Guidelines:

- Always validate that XeFM variables are set; provide clear error messages and
  meaningful exit codes.
- Support both the "files selected" and "no selection" cases, and validate file
  existence before operating.
- Use `eval` to parse the quoted selection variables, and build absolute paths
  by joining `XEFM_THIS_DIR` with each filename, so spaces and special
  characters are handled correctly.
- When launching a GUI application, `unset` the `XEFM_*` variables first so
  they don't leak into an unrelated long-lived process.

### Registering the program

Add it to the `PROGRAMS` list in `xefm/_config.py` (or the user's
`~/.xefm/config.py`). Platform-specific programs can be appended conditionally:

```python
import platform

if platform.system() == 'Darwin':
    PROGRAMS.append({'name': 'macOS Program',
                     'command': [xefm_tool('macos_program.sh')]})
```

`auto_return: True` is deprecated and ignored (the picker never blocks); use
`terminal: True` for programs that need the tty.

## Related documentation

- [External Programs Feature](../EXTERNAL_PROGRAMS_FEATURE.md) — user documentation
- [Subshell System](SUBSHELL_SYSTEM.md) — interactive sub-shell details
- [Terminal Sessions](TERMINAL_SESSIONS_IMPLEMENTATION.md) — desktop mode's terminal
- [Configuration System](CONFIGURATION_SYSTEM.md) — configuration management
