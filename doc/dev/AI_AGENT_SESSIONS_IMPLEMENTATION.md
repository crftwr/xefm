# AI agent sessions: Implementation

`AGENTS`, `agent`, `ask_agent` (discussion #880, the "open an agent
here" step, made concrete in #952). User documentation:
[AI_AGENT_SESSIONS_FEATURE.md](../AI_AGENT_SESSIONS_FEATURE.md).

## Shape

XeFM runs an agent CLI the user installed and signed in to, as it runs an
editor: no SDK, no credentials, no provider. What it adds is what the agent
needs to work *in XeFM*: the skill, the rules, and limits it cannot talk
its way around.

- `xefm/agents.py`: `AGENTS` normalized (`entries`, `normalize`), the rules
  (`DEFAULT_RULES` + `AGENT_RULES`), the files a session is handed
  (`prepare`), the command line (`argv`), and `ask_agent`'s request with its
  context (`prompt_with_context`).
- `XeFMApp.open_agent` / `ask_agent` / `_pick_agent` / `_start_agent`: pick
  the entry (a `ctx.choose` when there are several), prepare, build the
  argv, take `_program_env` for the active pane (the home directory when it
  shows a remote place or a list), and start it: `_start_session(...,
  policy=)` on the desktop, `_run_in_terminal` after `_with_remote_env(env,
  "agent", policy)` in terminal mode.
- The policy rides the session key (see
  [XEFMCTL_IMPLEMENTATION.md](XEFMCTL_IMPLEMENTATION.md)): `agent` for an
  entry with `restrict` (the default), `user` without.

## The user's own skills (#1009)

`xefm/agent_skills.py` reads `~/.xefm/skills/<name>/SKILL.md`: plain Agent
Skills, picked up by being there, so "install it as an XeFM skill" asked in a
session is the agent writing a folder (the rules name the folder, the `xefm`
skill's `references/skills.md` says how) and running `xefmctl skill check`.
That is xefmctl, not the `xefm` CLI: a desktop-app install (DMG, MSIX, zip)
puts no `xefm` on PATH, while every session has xefmctl's shim and tools.
`skill list|check` are READ and ALLOWED (a name and a description from the
folder sessions are handed; `check` takes names, never paths), so they work
through `xefmctl_read` and while XeFM is suspended. `xefm skills list|check|path`
(`xefm/skills_cli.py`) is the same check for a shell outside a session. The check is the spec's: a
`name` of lowercase letters, digits and single hyphens that matches the folder,
a `description` of at most 1024 characters; `xefm` is refused, since Codex
and Antigravity do not keep plugins' skills apart. The frontmatter reader is
the subset a skill uses (no YAML dependency).

`prepare()` copies the skills that pass (`found()`; the others are logged)
into `user-plugin/skills/` beside a `plugin.json` named `xefm-user`, afresh at
every launch through `user-plugin.tmp` and a rename, like XeFM's own: the user
edits them between sessions, and a session reads its copy at start. Dot files
and folders are left out. The folder exists with an empty `skills/` when there
are none, so a wiki entry's `command` can always name it. `values["user_skills"]`
is `(name, description, folder)` per skill.

| Agent | How they get in |
|---|---|
| Claude Code, Copilot (terminal and drawn) | a second `--plugin-dir`, only when there is a skill; in Claude Code they are `xefm-user:<name>` |
| Codex, drawn | `skills/extraRoots/set` with both folders (`CodexClient.skills_roots`) |
| Codex, terminal | `codex_instructions` lists each skill's name, description and `SKILL.md` path |
| Antigravity | copied into the session's workspace `.agents/skills/` beside `xefm` (`_antigravity_workspace` takes a list of folders) |

A skill written during a session reaches the next one; the rules say to read
the new `SKILL.md` directly meanwhile. Extensions shipping skills
(`[contributes.agent_skills]`) are left for later: the delivery takes a list
of folders already.


### Skills as file-list actions

`agent_skills.register_actions()` makes each usable skill an `Action`
`skill:<name>` in the `filer` context, `source="skill"`, `default_keys=()`,
`details` = the description, `func` calling `XeFMApp.run_skill(name)`. Being
in the registry is what gives the palette row, `KEY_BINDINGS`, the help
dialog's "Your Skills" section and `xefmctl invoke` without code of their own;
`_run_action` runs any registered action that carries a `func` (built-ins
carry none), not only `source="user"` ones.

It is called from `user_api._process_user_entries` (apply only), after
`ACTIONS` so a config action of the same name wins, and before the keymap is
built, so a binding reaches it - the same reason the user's actions are
registered first (#662). `_palette_actions` calls it again on each open (with
`usable()`, which does not log the skills that fail; `found()` does, once per
load), so a skill written since the load is listed; it re-registers only when
the set or a description changed, since each change bumps
`registry.generation` and drops the keymap's cache. A key to a skill written
since the load needs a reload: the keymap was built without it.

`run_skill` checks the skill still exists, then `_pick_agent` and
`_start_agent` as `ask_agent` does, with
`agents.skill_request(entry, name)` wrapped by `prompt_with_context`. The
request depends on the agent picked, so it is built inside the `_pick_agent`
callback: `/xefm-user:<name>` for Claude Code (the user plugin's namespace),
`/<name>` for a drawn Codex (`CodexProtocol` turns it into a `skill` input)
or Antigravity, else a sentence naming the skill (Copilot has no command for a
plugin's skill; a terminal Codex or Antigravity is not known to take one).
`ask_agent` appends `usable()` to the saved prompts as rows with a `skill` key
and sends those through `run_skill`.

## Entry points and availability

Opening an agent parallels opening a shell: the action `agent` (`>` in
every preset: the prompt an agent's CLI shows, a glyph no type-ahead takes)
beside `subshell`, **Tools > Go to AI Agent** beside Subshell Here, and a
"New <agent> in <dir>" row per installed entry in the Screens switcher
beside "New shell in <dir>".

`agents.turned_off()` is `AGENTS` empty (`[]`, or `None`/`{}`): a config.py
without `AGENTS` gets the template's through `_copy_missing_fields`, so an
empty one was written on purpose. `_agent_menu` then leaves both Tools items
out of the menu it builds (rebuilt by `_rebuild_keymap` on a config reload,
as MenuItem has no visibility predicate), and `_agents_ready` logs that
agents are off rather than how to set one up.

`agents.available()` is the entries whose program `shutil.which` finds.
The menu items' `enabled` asks it each time the menu opens (cheap, and a
fresh install counts without a restart); `_agents_ready()` says in the log
why nothing can start, for a key or the palette, which a greyed menu item
cannot explain.

`ask_agent` is a filter list of `agents.prompts()` - `AGENT_PROMPTS`, name
-> request or `{prompt, agent}`, config.py's and the extensions'
(`[contributes.agent_prompts]`, merged like any dict table) - with
`on_accept_text` for a request typed instead. A prompt's `agent` picks its
entry without asking. A contributed prompt is text: `_value_for` returns
it as is and `Manifest.references()` skips the kind, so a colon in it is
never taken for `module:name`.

## What a session is handed

`prepare()` writes under `~/.xefm/cache/agents/<skill_version>/`:

- `plugin/`: the `xefm` skill as a Claude Code plugin -
  `.claude-plugin/plugin.json` and `skills/xefm/` (`extensions._skill_files`,
  the version token resolved). Rewritten on every launch through
  `plugin.tmp` and a rename: a development tree keeps its version while the
  skill changes, and a session already running has read its copy.
- `sessions/rules.md`: the rules. They name the skill (`xefm:xefm` in Claude
  Code): a copy of an older `xefm` skill installed in the agent's own
  folders, or uploaded to the user's account, is listed beside it.
- `sessions/settings-<name>.json`: the entry's `settings`, else
  `CLAUDE_DEFAULT_SETTINGS` for a restricted entry (deny `rm`, `rmdir`,
  `unlink`, `shred`, `mv`, `trash`, `srm`, `git clean`, `xefmctl delete`),
  else `{}`. For the `claude-code` preset without the entry's own
  `settings`, `_with_skills_readable` adds `permissions.allow`
  `Read(//<folder>/**)` for `plugin/` and `user-plugin/`, as written and with
  links resolved (Claude Code checks both): they are outside the session's
  folder, so every reference a skill names was asked about. A Read rule
  widens no sandbox (`test_agent_sandbox` holds that the allow list is only
  these); on Windows the path is written `//c/...`, which is not yet checked
  against a real Claude Code there.
- `user-plugin/`: the user's own skills (below), a plugin of their own.

The placeholders' values (`{plugin_dir}`, `{skills_dir}`, `{skill_dir}`,
`{user_plugin_dir}`, `{user_skills_dir}`, `{rules}`, `{rules_file}`,
`{settings_file}`, `{prompt}`) are filled into
`command` and `prompt_args` by plain replacement, so a brace elsewhere in
an argument is left alone.

The `claude-code` preset appends `--plugin-dir`, `--append-system-prompt`
(the rules as text: Claude Code 2.1 has no `-file` form of it),
`--settings`, and the request as the last argument (`claude "request"`
starts an interactive session with it).

The `codex` preset appends `-c developer_instructions=<TOML string>` and
the request as the last argument (`codex "request"` starts the TUI with
it). Codex (0.171) has no option that adds a skills folder: `skills.config`
only enables or disables skills Codex already found, and its user folder
`~/.agents/skills` is global. So the instructions (`codex_instructions`)
are the rules plus a paragraph naming `{skill_dir}/SKILL.md` - the same
thing Codex's own skill list gives the model, a name and a path to read.
The value is always written as a quoted TOML string (`_toml_string`):
`-c` takes an unparsable value raw, but rules that happened to parse as
TOML would be silently changed. It replaces a `developer_instructions` in
the user's `~/.codex/config.toml` for the session; `AGENTS.md` still
applies. Codex is a native `codex.exe` on Windows (the standalone
installer), so the multi-line request reaches it intact; an npm install's
`codex.cmd` goes through cmd.exe, which cuts an argument at its first
newline.

The `copilot` preset (GitHub Copilot CLI 1.0.114) appends `--plugin-dir`
(Copilot loads the Claude Code plugin folder as is: `copilot --plugin-dir
<dir> skill list` lists `xefm` as a plugin skill), a `--deny-tool=` per
`COPILOT_DENY_TOOLS` for a restricted entry, and `-i <request>` (interactive,
starting with the request; `-p` would exit after it). Copilot matches a
shell rule by the command name as typed, aliases not included, so the list
names PowerShell's `Remove-Item`, `ri`, `del`, `erase`, `rd`, `Move-Item`,
`mi`, `move` beside the POSIX names; `xefmctl delete` is left to XeFM, which
refuses it (a `shell(xefmctl)` rule would deny every xefmctl command).
Copilot has no option for system-prompt text, so the rules go in
`sessions/instructions/xefm.instructions.md` with `applyTo: "**"`, a folder
`session_env` appends to `COPILOT_CUSTOM_INSTRUCTIONS_DIRS` (after the
user's own, comma-separated). An `AGENTS.md` in that folder is listed as a
"nested" one, read only when the agent works under it, and a
`.github/copilot-instructions.md` there is not read at all; an
`*.instructions.md` file is. `--no-custom-instructions` in the user's
`command` turns the rules off.

The `antigravity` preset (Antigravity CLI `agy` 1.5.14, Gemini CLI's
successor) appends `--add-dir <workspace>`, `--settings <settings file>`
and `-i <request>`. Antigravity has no option for a skills folder or for
system-prompt text, but it reads a workspace's `AGENTS.md` (always on, no
frontmatter) and `.agents/skills/`, and a folder added with `--add-dir`
counts: `prepare` writes `sessions/antigravity-<pid>-<random>/` with the
rules as `AGENTS.md` and a copy of the skill under `.agents/skills/xefm/`
(`sessions/antigravity-drawn/`, shared, for drawn sessions). With such a folder its
shell starts in whichever workspace folder sorts first by path, and `~/.xefm`
sorts before nearly all (1.5.16, measured on Windows, #1001); over ACP it
starts in the session's. No order of `--add-dir` changes that, but the order is
a plain comparison of the strings, case included (1.5.27): on Windows `argv`
passes the rules folder with a lower-case drive letter and `start_folder` gives
the session's folder an upper-case one, so the session's comes first (`C:` <
`c:`; `D:` and `\\server` should too, not tried). Measured with `agy -p`: from `c:\...\xefm` the
shell started in `C:\...\xefm`, and the rules and skill were still read; with
both drives in the same case the rules folder won again. Elsewhere there is no
drive letter, so a terminal session's rules also name its folder
(`_FOLDER_RULES`) and say to change to it; it is up to the model to follow them
(it did, `--sandbox` too, 3 runs of 3 on Windows). The folder is one session's alone and readable
by the user alone (`tempfile.mkdtemp`), so it can hold what no other session
should see. `agents.discard` deletes it when the session ends or XeFM quits (the
session's `cleanup`); what an XeFM that crashed left behind is deleted by a
later start, once its process is gone and a day has passed
(`_prune_session_folders`).
`--settings` takes a session-only settings JSON (inline or a file; it is in
`agy --help` though not in the online reference); a restricted entry gets
`ANTIGRAVITY_DEFAULT_SETTINGS`, `permissions.deny` of `command(<name>)` for
each of `DENIED_COMMANDS` (the list Copilot's rules are made from too), and
the entry's own `settings` replace it. A deny rule wins over an allow:
with `command(hostname)` in both, agy answered "Permission denied for
command(hostname). Matches user-configured deny rule."

Checked against the real CLIs. Codex: `codex debug prompt-input`, which
prints the model-visible input without calling the model: the rules arrive
as a developer message and the request whole. Copilot: a `-p` run answered
from the rules and quoted the skill, and `rm` was denied with
`--allow-all-tools` on; on a ConPTY the session loaded "1 instruction, 1
plugin" and answered a two-line request after the folder-trust question.
Antigravity: a `-p` run with the workspace answered from the rules and
named the skill; on a ConPTY, from a trusted folder, the preset's argv
answered from the rules, listed `xefm` and quoted a two-line request.

## The two hard layers

1. **The agent's own permissions** (Claude Code: the settings file above;
   Copilot: the `--deny-tool` rules; Antigravity: its `--settings` file).
   Only the preset knows how to say it; other agents get `{settings_file}`
   to pass if their CLI has an equivalent. Codex 0.171 has no
   command-line option that denies a command: its sandbox and approvals
   apply as configured. In a drawn conversation, where the agent's questions
   come to XeFM, `agents.refusal` declines the same commands without asking
   the user, for every agent that speaks JSON-RPC: it is what Codex and
   `agy acp` (which ignores `--settings`) have instead of the agent's own.
   It sees only what the agent asks to run, so in Antigravity's `auto` mode it
   reaches less. The mode is left alone all the same: `default` turns
   Antigravity's sandbox off, which is not XeFM's to do
   ([AI_AGENT_SANDBOX_SYSTEM.md](AI_AGENT_SANDBOX_SYSTEM.md)).
2. **XeFM's** (any agent): in `remote_dispatch`, for policy `agent`:
   - `copy`, `move`, `trash`: the operation's own confirmation, shown
     whatever `CONFIRM_*` says (`_ALWAYS_CONFIRM` forced for the call, read
     when the operation starts). The question is the operation's, naming
     what and where; a separate "the agent wants to..." dialog asked the
     same thing twice. The user is taken to the file manager for it and
     back when the operation ends or is declined (its `on_done`).
   - `delete`, and `invoke` of `delete_permanently`, `quit`, `quit_app`:
     refused (exit 5).
   - `invoke`: run with `AGENT_FORCED_SETTINGS` set on `app.config` (every
     `CONFIRM_*` on, `DELETE_TO_TRASH` on) for the synchronous part, where
     the actions read them.
   - `read`, `fetch`, `find-in-files` outside the local disk (a UNC path is
     outside): one question per session (`app._remote_read_sessions`).
   - `read`, `fetch`, `find-in-files` on the local disk outside the session's
     folder: one question per folder (`_local_read_allowed`).
   - `terminal-session close` of another session: confirmed.
   - `fetch` to a named file, `terminal-session start`, and `invoke` of
     `AGENT_ASKED_ACTIONS` or of an action that is not built in (they run
     programs or code and have no confirmation of their own): `_ask_first`. The question shows all of the command or the
     paths, with nothing unprintable in it, or the request is refused
     (`ASK_LIMIT`, `ASK_ITEMS`). With the terminal handed over there is no
     screen to ask on, so these are refused (exit 6).
   - A session an agent starts gets the agent's policy
     (`app._new_session_policy`, read by `_start_session`): with the user's,
     a program in it could do through `xefmctl` what the agent may not.
   - `fetch` without a name writes into a new temporary folder under
     `_file_name`: a server's file name may hold what this OS takes for a
     separator.

   Every confirmation an agent's request opens, an operation's own included,
   starts with no button selected (`_start_unselected`, in `_ui`; PuiKit's
   `MessageBox` `default=None`): the agent asks whenever it likes, and the user
   may be typing. A default of Cancel would turn the request down by accident.
   A drawn session's permission and plan dialogs open the same way.

   Every command has its class in `remote_commands.AGENT_CLASS`; one added
   without it fails. `test/test_agent_restrictions.py` holds them.
   An answer waiting for the user is acknowledged at once (`_late`), so the
   client does not time out on any of them.

An agent can still change files with its own tools where layer 1 does not
reach (another CLI, an editor tool writing a file). Layer 2 holds for
everything that goes through XeFM; the rules ask the agent to go through
XeFM.

## Conversations drawn by XeFM (`'terminal': False`, #959)

Step 2 of #880. Each agent through the mode its own CLI has for being run by
a program, so nothing is needed beyond the CLI the user installed: Claude
Code's stream-json (its ACP adapter would be an npm package to install; the
Agent SDK a dependency in the core, which #880 ruled out), Codex's
app-server, and the Agent Client Protocol for Copilot (`copilot --acp`) and
Antigravity (`agy acp`). What follows is the shared part and Claude Code;
[the JSON-RPC agents](#the-json-rpc-agents-codex-copilot-antigravity) come
after it.

- `agents.normalize` takes `terminal` (a bool); its default is whether the
  preset is missing from `DRAWN_PRESETS`, so a preset is drawn as soon as
  it joins that tuple, and `False` with any other preset is refused. The
  key replaced `'ui': 'terminal' | 'xefm'` before it shipped (the app's
  name read oddly as a value, and drawn is meant to become the default);
  an entry still saying `ui` gets a message naming the new key. `agents.chat_argv` is `command` +
  `agent_chat.CLAUDE_STREAM_ARGS` (`-p --input-format stream-json
  --output-format stream-json --verbose --include-partial-messages
  --permission-prompt-tool stdio`) + the same `--plugin-dir`, rules and
  `--settings` a terminal session gets. The rules go through
  `drawn_rules`, which drops what speaks of a terminal (for Copilot and
  Antigravity too, whose files are kept apart from a terminal session's). The first request is
  sent as a message, never on the command line.
- `xefm/agent_chat.py` (no UI): `ChatClient` runs the process (its own
  process group / `CREATE_NEW_PROCESS_GROUP`, so closing stops what its
  tools started; stdin closed, then SIGTERM to the group after 2 s), reads
  stdout on a thread and hands each JSON object to the UI thread through
  `post` (`XeFMApp._call_later`). It opens with the `initialize` control
  request, as Claude Code's SDKs do. `Conversation` folds the messages into
  `Item`s: `stream_event` deltas open and grow blocks per message id; the
  finished `assistant` blocks that follow are matched to them by position
  within the message (each arrives as an `assistant` message of its own,
  sharing the id); `user` tool results close tool items; `result` ends a
  turn (`pending_turns`: a message sent mid-turn queues in the CLI and gets
  its own `result`). `to_markdown` renders the items: a user message in
  a MarkdownView `::: box field` (a panel drawn as the message field below
  looks - its fill, border, corner and insets, PuiKit's `box field` variant,
  #1019 hand check; a plain box on an older PuiKit; in a terminal the
  rows between half-block bands, as the message field has there - a row above
  and below it, each half in the field, `▄` / `▀`; its fence longer than any
  colon run in the text), each thing the agent did in a
  `::: bullet <role>` whose dot is green for a tool that worked, red for one
  that failed or was declined, the accent while it runs, muted for text. A
  Bash call is one `console` block: the command after `$` (continuation lines
  after `>`), its output under it, the agent's `description` in the head.
- Typing aids in `ChatView`: `/` at the start of the message lists
  `_LOCAL_COMMANDS` plus `Conversation.commands` (the initialize answer:
  name, description, argumentHint); `@` lists `mention_paths()` (the app's
  `_agent_mention_paths`: selected files in both panes, else the cursors'),
  the folder named so far, and names from a file index walked once on a
  thread (`_SKIP_DIRS`, `_INDEX_LIMIT`). The list is `_Menu`, drawn over the
  field; Enter runs a command without an argument hint.
- Permission mode: Shift+Tab sends `set_permission_mode` (default ->
  acceptEdits -> plan); the CLI reports the mode in the initialize answer
  (`current_permission_mode`), `system init` and `system status`
  (`permissionMode`). A restart passes `--permission-mode` to keep it.
  `ExitPlanMode` gets its own dialog (`_agent_chat_plan`): Approve, Approve
  with accept edits (then `set_mode`), Keep Planning (a deny asking what to
  change).
- Links in the transcript with `LINK_SCHEME` (`xefm-agent:`) are the view's:
  `expand/N` and `collapse/N` toggle `Item.expanded` (up to
  `EXPANDED_LINES`), `diff/N` calls `on_diff` - the app's `_agent_chat_diff`,
  which undoes the edit on the file as it is now (`edit_before`) and opens
  that against the file in the diff viewer, or the two texts alone when the
  file has changed since. A tool result is clipped to `RESULT_LINES` and fenced with
  `~~~` when it holds a backtick fence itself. `ChatView` keeps about 5% of
  the width as a margin on each side.
- Subagents: a message with `parent_tool_use_id` comes from inside the
  `Agent` / `Task` call of that id (no `stream_event`s, only finished
  blocks). `Conversation._sub` nests its tool calls and text as
  `Item.children` of that call (registered in `_tools`, so their results and
  permission answers find them) and drops its prompt; `system
  task_progress` sets `Item.progress`. The transcript lists the latest
  `SUBAGENT_STEPS` under the call, the rest behind `expand/N`.
- Finished thinking with text folds to `[Thought ›](xefm-agent:expand/N)`;
  Claude Code often sends `thinking` blocks with an empty text and only a
  signature, which shows nothing.
- Context and model: `Conversation.context_tokens` is the last main-thread
  `assistant` usage (input + cache creation + cache read);
  `context_window` comes from the turn `result`'s `modelUsage[model]
  .contextWindow`. `models` is the initialize answer's list; `/model <value>`
  (a `_Menu` of kind `model`) sends `set_model`, whose answer carries the
  resolved `model` and whose refusal (`model_request`) becomes a notice.
  `model_choice` is passed as `--model` on a restart.
- Commands XeFM does not handle go to the CLI as a user message. Its reply
  is an `assistant` message with `model` `<synthetic>` (`SYNTHETIC_MODEL`):
  `Item.plain`, shown by `_plain_markdown` (punctuation escaped, hard
  breaks, inner runs of spaces as no-break spaces; a line's indent is lost,
  as MarkdownView strips it). `system notification` becomes a notice (an
  error when `color` is `error`). `/effort <level>` and fast mode
  (`system init` `fast_mode_state`, off again on the
  `fast-mode-overage-rejected` notification) last for the CLI's process
  only - checked in the session file, a resumed process went back to the
  default effort - so `_restart` passes `--effort` and, as there is no flag
  for it, sends `/fast on` as a turn of its own.
- The to-do list: `Conversation.todos()` is the last main-thread
  `TodoWrite`'s list while any of it is not completed; `ChatView._draw_todos`
  pins it over the field (in progress and after, `_TODO_ROWS`). The
  transcript's dots are joined by PuiKit's timeline line (MarkdownView
  `::: bullet` in a row).
- Permissions: `--permission-prompt-tool stdio` makes the CLI send a
  `control_request` `can_use_tool` wherever it would ask in its own UI; its
  settings (the deny list) decide first, so a denied `rm` never reaches
  XeFM. `XeFMApp._agent_chat_ask` answers with a `show_message_box` on the
  session's screen (`_on_screen_of` points the default layer parent at its
  group when it is hidden, and the status bar says it is asking).
  **Always Allow** returns the CLI's `permission_suggestions` with
  `destination` forced to `session`: XeFM never writes the user's or the
  project's settings. The question says what that lets through
  (`Permission.remembers`): Claude Code's rules as `Tool(content)`, folders
  and modes (`agent_chat.rules_remembered`), Codex's `acceptForSession` in
  words, and for ACP the programs Copilot names in a shell request's
  `rawInput.commands` (it remembers those with any arguments), else the
  `allow_always` option's name where it says more than "Always allow" (ACP
  has no field for it). Codex 0.171.0 offers no `acceptForSession` for a
  command, only a rule for the user's settings, which XeFM leaves out.
  `test_agent_cli.py` checks both against the real CLIs. A command's line
  does not show how far a rule reaches (`Bash(ssh:*)` for one `ssh` to one
  host); a suggestion of an unknown kind is not guessed at, and the
  question says the agent did not say. `AskUserQuestion` comes the same way and is answered
  with `updatedInput.answers` (question -> label, several joined with
  ", ") from one `agent_question_dialog.QuestionDialog` per question: radio
  rows, checkbox rows for `multiSelect`, an Other row with a field. The
  answers are kept in the tool item's input, so the transcript shows each
  question with its answer rather than the input as JSON. A `control_cancel_request` withdraws a question.
- `xefm/agent_chat_view.py`: `ChatView`, a full-window layer with the
  viewers' hints, header / `MarkdownView` transcript (`follow_end`, fed by
  `update_source`, which re-wraps only the changed tail) / PuiKit
  `TextArea` (`submit_on_enter`) / status bar. It duck-types what
  `Session` reads from a terminal view (`running`, `busy`, `exit_code`,
  `shown`, `closing`, `close`, `start`) plus `chat_state`, which
  `Session.state` reports for kind `AGENT`. Keys a binding in the
  `agent_chat` context takes win, as the terminal's do there
  (`agent_chat.close`, `agent_chat.screens`, a context-qualified
  `'agent_chat.<action>'` entry, user actions there); an inherited binding
  only on a chord no text field types (`terminal.no_program_receives`). Its
  own context since #1019 - it borrowed the terminal's before, so a shell's
  keys and the conversation's could not differ.
- The app: `_start_agent` branches to `_start_agent_chat` for a drawn entry,
  in both modes (no `_terminal_ready`, no hand-over). The session registry
  and screens are the terminal sessions' own, so the switcher, `xefmctl
  terminal-session list`, the quit check (`busy` = mid-turn) and remote
  dispatch's "back to the asking screen" work unchanged. `screens` works in
  terminal mode when there is a drawn session or entry. `_agent_chat_for`
  sends the agent key back to a live session of the same entry in the same
  folder. When the process ends unasked, the transcript stays and the next
  message restarts it with `--resume <session_id>`.

Checked against Claude Code 2.1.323: the event shapes in
`test/test_agent_chat.py`'s stand-in CLI were taken from a real run; a live
run with the preset's argv loaded the plugin (`xefm:xefm`), followed the
rules, and had `rm` denied by the settings without asking.

### The JSON-RPC agents: Codex, Copilot, Antigravity

`C.Protocol` is what `ChatView` drives an agent through: the empty
conversation, the client, folding a message, the mode, the model, the plan's
approval, commands XeFM runs, starting again. `ClaudeProtocol` (the default)
is what the view did itself before there were others; `agents.protocol(entry,
values)` picks one for an entry.

- `xefm/agent_rpc.py`: `RpcClient(ChatClient)` - requests with callbacks,
  one turn at a time with the messages typed meanwhile queued in XeFM (the
  agents steer the running turn, or refuse, when sent a second), the
  questions waiting for an answer (`_ask` / `respond`; an answer to one
  withdrawn goes nowhere), `refuse`. `RpcProtocol` keeps what the user set
  (`mode_choice`, `model_choice`, `effort_choice`) in the conversation; the
  client sets it again once a new process's session is open. The program is
  resolved with `shutil.which` first: an npm install's `codex.cmd` does not
  start by its bare name on Windows. Nothing with a newline is on these
  command lines, so cmd.exe cutting an argument there does not matter.
- The transcript's items are the same. A shell command is the tool `Shell`
  (`SHELL_TOOLS`), an edit has `Item.patch` (a diff to show) beside the
  `old_string` / `new_string` or `edits` that `edit_before` undoes: ACP gives
  both texts whole, Codex a diff whose hunks become `edits` (`hunk_edits`).
  A plan (`turn/plan/updated`, ACP `plan`) is a `TodoWrite` item changed in
  place. `Item.open` alone says a tool is running: these agents stream a
  command's output.

**Codex** (`xefm/agent_codex.py`): `codex app-server`, protocol v2, with
`experimentalApi` (plan mode). `initialize`, `account/read` (not signed in:
say `codex login`), `skills/extraRoots/set` with the session's skills folder
(the app-server has what the command line lacks), `thread/start` with
`developerInstructions` (`codex_instructions`), or `thread/resume` with
`excludeTurns`. `sandbox` and `approvalPolicy` are not sent: passing a
writable `sandbox` to `thread/start` would decide for the user. The modes are
overrides on the next `turn/start`, which the thread then keeps: accept edits
is `workspaceWrite` + `on-request`, plan is `collaborationMode: plan`, the
default is what `thread/start` answered. The collaboration mode's settings
carry the model and effort as well and win over the turn's, so a change of
those rewrites them. A plan item in plan mode ends the turn; XeFM then asks
as Codex's screen does, and Approve sends `IMPLEMENT`. `-m`, `-s`, `-a`, `-p`
before `app-server` are ignored by Codex, so `app_server_argv` turns them
into `-c`. Approvals are answered `accept` / `acceptForSession` (only when
`availableDecisions` has it: the other way to remember,
`acceptWithExecpolicyAmendment`, writes the user's rules) / `decline`, which
lets the turn go on where `cancel` would end it. A subagent's thread sends
its own items; they nest under the `subAgentActivity` (or
`collabAgentToolCall`) that started it. An MCP server's empty form is a yes
or no; another form is declined with a notice.

**ACP** (`xefm/agent_acp.py`): `session/new`, or `session/resume` when the
agent has it, else `session/load` with its playback dropped. The end of a
turn is the answer to `session/prompt`; stopping is `session/cancel`, with
`cancelled` for the questions still open. XeFM declares no `fs` or
`terminal` capability. The model and effort are config options by category
(`model`, `thought_level`), the model falling back to `session/set_model`.
Shift+Tab leaves out the modes in `_UNASKED`. Differences met:

- Copilot's mode ids are URLs (`...#agent`); its `/` replies are plain text
  in chunks without a `messageId`; it has no model option, no question tool
  and no plan approval in this mode (1.0.114). A denied tool ends the turn.
  `allow_always` was checked to change nothing under `~/.copilot` but its
  session store.
- Antigravity ignores the root options before `acp` (`--settings`, `--model`,
  `--mode`), so `agents.ANTIGRAVITY_FIRST` sets those that have a place in
  the session; `--add-dir` after `acp` is read, rules and skill both. It asks
  its questions as `elicitation/create` forms (`_ask_form`; a `<field>_other`
  takes a typed answer). Its paths come as `/C:/...` on Windows
  (`normal_path`), its command output with a report before it.

Checked with the real CLIs on Windows (codex-cli 0.171, Copilot 1.0.114,
agy 1.5.14) through `ChatView` itself: the rules and the skill reach each,
commands and edits are asked about and shown, refused commands declined, a
turn stopped, the process killed and the conversation gone back to; plans,
questions, subagents, `/compact` and the effort where the agent has them.
The shapes in `test/test_agent_rpc.py`'s stand-ins come from those runs.

Open: the terms-of-use check #880 asks for before this leaves Preview;
per-tool rendering beyond shell/Read/Edit/TodoWrite; images in the
conversation; resuming an older conversation; editing or rewinding a
message; closing a question's dialog when the agent withdraws it.

## Knowledge of extensions

`xefmctl action list` gives each action's summary, context, keys and source
(`extension <id>` via `extensions.package_of(func)`, `config.py`, or
`builtin`); `action show` adds `details` and the package's
`[extension] agent_guide` (Preview manifest key; checked to be a file in
the package). `xefm ext guide <id>` prints the guide without a running
XeFM, and `xefm ext check` warns about an action with neither a description
nor a docstring (read with `ast`, not imported).

## Not yet

- Built-in presets beyond Claude Code, Codex, Copilot and Antigravity: the wiki page "AI agents"
  for now, kept up by their users (CLAUDE.md, "Core or extension?").
- #880's step 3: proposals confirmed in XeFM's own dialogs beyond
  copy/move/trash. (Step 2, the drawn conversation, is above.)

## Tests

`test/test_agent_chat.py`: the conversation folding, the transcript, the
answers, `terminal` checking and `chat_argv`, the client and the view against a
stand-in CLI, and `agent` opening (and going back to) a drawn session in
both modes.

The sandboxes, the way to XeFM and the token:
[AI_AGENT_SANDBOX_SYSTEM.md](AI_AGENT_SANDBOX_SYSTEM.md).

`test/test_agent_rpc.py`: a Codex app-server and an ACP agent as stand-ins
behind a real view - opening, replies, approvals and their answers, refused
commands, edits, questions, plans, stopping, going back, the modes, models
and efforts - and what each preset is handed when drawn.

`test/test_terminal_sessions.py`: the `codex` preset (the TOML value
parsed back, the skill path, the request last, the default `AGENTS`), the
`copilot` preset (plugin folder, deny rules and `restrict: False`, `-i`,
the instructions file and the folder added to the user's own), the
`antigravity` preset (the workspace with `AGENTS.md` and the skill, the
settings file, the entry's `settings`, `restrict: False`),
`agent` (argv, the plugin folder,
the rules with `AGENT_RULES`, the settings, the `agent` policy, the session
and its screen), `ask_agent` (the request with the selection, placeholders,
`restrict: False`), entry checking; the policy tests named in
XEFMCTL_IMPLEMENTATION.md. `test/test_agent_guide.py`: the manifest key and
the description warning.
