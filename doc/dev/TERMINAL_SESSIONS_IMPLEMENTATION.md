# Terminal Sessions and Screens: Implementation

The desktop app's terminal (discussion #900) and the screens it switches
between (#951). User documentation:
[TERMINAL_FEATURE.md](../TERMINAL_FEATURE.md).

## One kind of session

Everything the desktop app runs in its terminal is a terminal session:
PuiKit's `TerminalView` (libghostty-vt over a pty) wrapped by
`xefm.terminal.TerminalView`, registered in
`xefm.terminal_sessions.SessionRegistry` (`XeFMApp._sessions`). Started by:

| | kind | how |
|---|---|---|
| `subshell`, the switcher's "New shell" row | shell | `_new_shell_session` → `_start_session(shell=True)` |
| `'terminal': True` from `PROGRAMS`, Open With, `ctx.run_program`, `TEXT_EDITOR`, `TEXT_DIFF`, `FILE_ASSOCIATIONS` | program | `_start_program` / `_run_configured` → `_start_session(shell=False)` |

Each runs on a screen of its own and keeps running while another screen is
on (the switcher: `_hide_session`). The kind decides only the end:

| | shell | program |
|---|---|---|
| clean exit (shown or hidden) | session closes | session closes, then `on_done(code)` |
| non-zero exit after the user typed into it (`view.typed`) | session closes | exit bar; Enter / Esc close, then `on_done(code)` |
| non-zero exit before anything was typed | exit bar; Enter / Esc close | the same |
| failed while hidden | `attention` in the status bar | the same |

A shell's non-zero exit is not a failure once the user typed into it:
`exit` passes on the last command's status, and cmd's ERRORLEVEL stays set
from a failure long before. Treated as a failure, it kept the exit bar, and
a stray Enter restarted the shell (PuiKit's own exit bar restarts on Enter).
`TerminalView` therefore takes Enter itself and closes; the shell left on
the bar is one that could not start, which a restart would only repeat, and
**Subshell Here** opens a new one in the pane's directory now.

This replaced two policies, a modal one-shot (`_run_in_terminal_view`) and
the persistent "console", which were one mechanism with two names. A
subshell started for a quick look closes on `exit` as before; one that
turned into a long task is hidden instead of being restarted elsewhere.

An earlier draft kept result-returning launches (`on_done`, pickers) modal.
That was unnecessary: `on_done` fires when the session ends, shown or not.
What a late result may then do to the panes is Discussion #946's question,
not this module's.

Terminal mode has no sessions: `_run_in_terminal` hands the terminal over and
waits. `screens` is in `_BACKEND_GATED`
(palette, help) and `_terminal_menu` (menu) for the desktop only, and log a
note when a binding reaches them in terminal mode (`_desktop_only`). The
parity difference is that one: the desktop can keep a shell running behind
the panes.

## Screens and the layer tree

A *screen* is what fills the window: the file manager's or a session's. It is
a `LayerGroup` in PuiKit's layer tree (puikit#233), kept by
`xefm.screens.ScreenManager` (`XeFMApp._screens`, made with the Panel, in
both modes):

- The file manager's group (z 0) holds what is opened over the panes; the
  panes themselves are the Panel's base. A session's group (z 10, above, so
  the entrance and exit cross the right way) holds its terminal view (z 1
  inside the group) and what is opened over it.
- Only the current screen's group is shown; the others are hidden with
  `set_layer_hidden`, **not removed**, so a viewer over the panes is still
  there when the file manager comes back, and a dialog that closes itself
  while its screen is out of view (a progress dialog finishing) is simply
  gone. The self-closing dialogs and the viewers remove themselves with
  `remove_layer` wherever they sit (`has_layer`), not "pop if on top".
- The current screen's group is the Panel's default layer parent
  (`set_default_layer_parent`), so a dialog opened by code that knows nothing
  of screens lands on it. `_over_top_layer` narrows it to the topmost layer
  for the command palette and an app-wide action run from a viewer or the
  terminal: their dialogs are children of that surface instead of computing
  a z above it (the old `max(top + 1)`, `_child_z` and `slot.z` rewriting).
- Screen and session are separate objects linked both ways
  (`Screen.session`, `Session.screen`): the session is the process, the
  screen what shows it. A failed session keeps its screen; `_close_session`
  removes the group (`ScreenManager.remove`) before `view.close()`.
- `ScreenManager.recent()` is the most-recently-shown order the switcher and
  `ctx.screens()` use; `make_current` keeps it, the default parent and every
  `view.shown`.
- A viewer is a child of one screen, never a screen. `xefmctl view` switches
  to the file manager, closes a viewer already open there (a screen shows
  one viewer at a time) and opens the new one: `xefmctl` acts on the file
  manager.

`xefm/terminal_sessions.py` stays UI-free: `Session` (the view, `kind`,
`name`, `cwd`, the process-unique `id` that `XEFM_SESSION` says, `on_done`,
`program`, `started_at`, `command`, `job_title`; `state`, `running`, `busy`,
`activity`, `directory`, `label`) and `SessionRegistry` (start order,
`for_view`, `running()`, `busy()`, `next_name`).

## Showing, leaving, closing

`_show_screen(screen)` makes the screen current at once and hides the rest -
a tab switch since #1019 (it used to play the terminal coming from behind
the file manager); coming back to the file manager re-reads the panes.

`_close_session` forgets the session, and the screen shown before it
(`ScreenManager.after_close`) comes on at once. Then the group goes,
`view.close()` (a view closed under a running child would start a fresh one
on its next draw), the panes re-read and `on_done(view.exit_code)` runs.

A session started with `show=False` (`ctx.start_terminal_session`) is pushed
hidden and started with PuiKit's `TerminalView.start(panel)`, since a hidden
layer is never drawn and PuiKit otherwise starts the program on the first
draw.

## Environment

`_shell_launch` gives a shell XeFM's environment with the common `PATH`
entries, the `XEFM_*` snapshot (`build_xefm_env`), `XEFM_ACTIVE` and the
prompt marker - the same for the terminal-mode subshell and every shell
session. The snapshot goes stale in a session kept for a while; the live
channel is `xefmctl` ([XEFMCTL_IMPLEMENTATION.md](XEFMCTL_IMPLEMENTATION.md)).
`_start_session` adds the socket variables with `XEFM_SESSION` = the
session's `id`, allocated (`next_id`) before the view is built.

## Shell integration

`xefm/shell_integration.py` `apply(argv, env)` runs in `_start_session` for
shells. It makes the shell emit OSC 133 A/B/C/D and OSC 7:

- zsh: `ZDOTDIR` → a per-process temp dir whose `.zshenv`, `.zprofile`,
  `.zshrc`, `.zlogin` source the user's own file (from `XEFM_USER_ZDOTDIR`,
  the `ZDOTDIR` the user had, else `$HOME`), following a `ZDOTDIR` the user's
  `.zshenv` sets. `.zshrc` adds `precmd` / `preexec` hooks after the user's
  rc (themes are set up by then); the last file read gives `ZDOTDIR` back.
  `precmd` re-appends the B mark when a theme rebuilt `PS1`.
- bash ≥ 4.4: `--rcfile`; `-l` is dropped and `XEFM_BASH_LOGIN=1` makes the
  rc read `/etc/profile` and the first profile file instead of `~/.bashrc`.
  C comes from `PS0`, which bash < 4.4 lacks, so there the rc adds nothing:
  without C, libghostty would keep reporting "at prompt" while a command runs.
- C carries the command line as `cmdline_url=` (percent-encoded `%`, `;`,
  newline, BEL, ESC): zsh from `preexec`'s `$1`, bash from `history 1` in
  `PS0` (empty with history off, then C goes alone). libghostty hands it to
  `on_prompt` with `OUTPUT_START`; `_session_prompt` keeps it in
  `session.command` until `COMMAND_END` (#954).
- Android's sh (mksh, Pocket): no marks (mksh has no pre-command hook, so
  no C), only a short prompt. `/system/etc/mkshrc` overwrites `PS1` with
  `$HOSTNAME:$PWD $` (the `[XeFM]` prefix from `prefix_prompt_markers` never
  shows), so `ENV` names XeFM's rc, which sources that file and then sets a
  `${|...}` `PS1`: `[status|]basename $`, `sdcard` for
  `/storage/emulated/<n>`. Only when `sys.platform == "android"` and the
  caller's env has no `ENV`.
- Left alone: `-c` commands, `--norc` / `--rcfile` / `--posix`, any other
  shell.

PuiKit binds libghostty's semantic-prompt callback, `CURSOR_AT_PROMPT`,
notifications and progress, and `TerminalView` passes them on (`on_prompt`,
`at_prompt`, `on_notification`, `on_progress`). `xefm.terminal.TerminalView`
forwards only the keywords the installed PuiKit takes (`_supported_kwargs`).

## Quitting

`confirm_quit` asks only about `self._sessions.busy()`. `TerminalView.busy`:
a program running is busy; a shell is not when it is idle at its prompt -
`idle_at_prompt` (shell integration) or, without it, PuiKit's
`child_in_foreground` (the pty's foreground process group is the shell's
own; POSIX only). A shell neither can read (cmd.exe, PowerShell, an old
bash on Windows) counts as busy, so quitting asks. `_quit` hangs every
session up in `_close_terminal_sessions`.

## Reopening the tabs (`RESTORE_SESSIONS`)

Just before that, `_save_session_tabs` writes the session tabs, in tab
order, to the app state key `sessions.tabs` (an empty list when the setting
is off). `terminal_sessions.tab_state` decides what a tab is saved as:

- a shell still running: `{"kind": "shell", "cwd", "name"?}`. `cwd` is
  `Session.directory` (OSC 7) when that is a local path, else where it
  started (a shell over ssh reports `host:/path`). `name` only when chosen.
- a drawn agent whose conversation had a user turn: `{"kind": "agent"}` plus
  `ClosedAgent.to_state()`.
- anything else - a program, an exited shell, an agent in a terminal - is not
  saved. A program run again repeats its command, and what it was run for
  is gone: `on_done` and `cleanup` are closures (a remote edit's upload, its
  temporary copy), and an editor killed at quit leaves its own leftovers (a
  vim swap file).

At start, `_restore_session_tabs` (the end of `__init__`, after the first
listings) reads them back with `saved_tabs` and makes each tab hidden, the
file manager staying on screen:

- a shell through `_new_shell_session(..., show=False, start=False)`: the view
  is pushed but not started, so PuiKit starts the shell on the first draw -
  the first time its tab is shown. A missing folder gives the home folder.
  Desktop app with libghostty only. `TerminalView.busy` is False while not
  started, so quitting does not ask about a tab never opened.
- an agent through `_start_agent(entry, resume=record, lazy=True)`, only when
  its `AGENTS` entry is still there and drawn. `_start_agent_chat` makes the
  view and screen, sets the title and keeps the record in
  `Session.restore_record`, and leaves `_resume_into` in
  `Session.pending_start`, which `_show_screen` runs once. The token and
  channel are made at start (`agents.prepare`); only the process waits. The
  record is taken off the closed list (quitting put it there), and goes back
  through `_remember_closed`, which reads `restore_record`, if the tab is
  closed - or XeFM quits - before it was ever shown.

## Attention

`_session_prompt` times commands between `OUTPUT_START` and `COMMAND_END`;
one of at least `_LONG_COMMAND_S` (10 s) ending while the session is hidden
sets `session.attention` (`done` / `failed`). A failed exit while hidden, a
notification while hidden, and progress (`session.progress`) do the same.
`_session_parts` adds those to `_task_parts`, so they share the task
segment's drawing; a click goes to `_task_part_clicked`, which shows the
session (or the list) when nothing else is in the segment. Showing a session
clears its `attention`.

## The switcher

Screens is no longer the switcher: since #1019 the way between screens is
the group keys, the strip's tabs and `switch_screen`, and Screens is the
overview of every session. See
[WINDOW_TABS_IMPLEMENTATION.md](WINDOW_TABS_IMPLEMENTATION.md). What a
row says is unchanged:

`Session.label` is `activity` (else the shell's program, `zsh`, or a program
session's name) and `directory`; a name given with `name=` (`named`) comes
first, and a title (#1019) before everything. Rows that would read the same
take `Session.full_label` (name, title, `activity`, `directory`:
`zsh 2 - ~/src`), so two idle shells in one directory stay apart.

`activity`, first that answers:

1. `job_title`, the last title (OSC 0/2, `on_title`), while it is current:
   with shell integration, set after the command started (the shell's own
   title at its prompt is not); without, set by the program still in the
   foreground, or by the session's own process while it still holds it - a
   shell that runs its jobs on ptys of its own (eosh) relays their titles
   and is the only one that can say what runs. This is what a terminal's
   tab shows (`* Claude`).
2. The shell integration command line (`cmdline_url`).
3. PuiKit's `foreground_program` (POSIX), unless the session's own process
   holds the foreground (`child_in_foreground`, so a shell written in
   Python is not called `python3.14`) or it has the session's program name.
4. A shell's title (cmd, PowerShell: no foreground to read).

`directory` is PuiKit's `view.pwd` (OSC 7, a `file://host/path` URL,
which the zsh and bash integration sends at every prompt) as a path -
`host:/path` for another machine - else `cwd`, where the session started.
`TerminalSession.cwd` stays the start directory; `.directory` is the
current one, and `xefmctl terminal-session list` prints it.

## The public API

`ctx.screens(order=)`, `ctx.current_screen`, `ctx.terminal_sessions()` and
`ctx.start_terminal_session(...)` (all Preview) hand out `user_api.Screen`
and `user_api.TerminalSession`, thin wrappers over the internal objects (no
PuiKit type crosses). In terminal mode `start_terminal_session` hands the
terminal over through `_run_in_terminal` and returns a `TerminalSession`
over an `_EndedSession`; `on_done` is scheduled with `_call_later` in both
modes, so it never runs before the call returns. `ACTIONS` may name the
`terminal` context; `xefm.terminal.TerminalView` runs those through
`on_user_action` (`_run_terminal_user_action` → `_run_action(TERMINAL, ...)`)
and takes their keys from the program like a `terminal.*` action.

## Without libghostty

`_terminal_ready` logs why (`terminal.unavailable`) and what to do instead
(the app bundles include it; terminal mode); nothing starts, and an
`on_done` gets `None`. A PyPI install has no libghostty, so its desktop app
has no terminal. The `TERMINAL` application that used to stand in is gone,
with its wrappers (`external_terminal.py`); a config that still sets
`TERMINAL` gets a warning from `validate_config`.

## Not yet

Agent presets (#880); what a late `on_done` may change on screen (#946).
Panes do not follow the shell's `cd` (decided in #900): OSC 7 is emitted for
libghostty but nothing reads it; `xefmctl pane cd` moves a pane explicitly.

## Tests

`test/test_terminal_sessions.py`: the registry; the switcher, subshell, switch,
exit, program sessions' `on_done`, quit only when busy, terminal mode's
hand-over and missing actions, no libghostty; screens (closing back to the
previous one, hidden start, a dialog closing out of view, row labels), the
`ctx` API in both modes, `xefmctl screen` / `terminal-session` / `view`, the terminal
context - against a PuiKit Panel on the memory backend and a stand-in view.
`test/test_terminal_transition.py`: switches and closes are immediate, and a
viewer over the panes stays. `test/test_shell_integration.py`: `apply` per shell, a real zsh in a
pty read through libghostty (skipped without zsh or a PuiKit with prompt
marks), attention. `test/test_configured_commands.py`: the marking and the
launcher. `test/test_restore_sessions.py`: what a tab is saved as, the round
trip, nothing started before its tab is shown, the closed list kept whole.
