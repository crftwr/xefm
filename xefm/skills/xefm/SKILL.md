---
name: xefm
description: Work with the XeFM file manager on the user's behalf - edit its configuration file (~/.xefm/config.py), write, check and install extension packages, and, in a terminal session XeFM started (XEFM_SESSION is set), see what the user is looking at, search, show results and change files through xefmctl. Use when the user wants to change how XeFM behaves or looks ("bind Ctrl-T to ...", "make the editor code --wait", "add a favorite", "open .log files with less", "add an external program", "use the function-key keymap", "define a theme", "use Codex as the AI agent"), or wants a new XeFM feature that can live outside the core ("add an XeFM action that...", "make an XeFM extension", "turn my config.py action into an extension"), asks to fix an extension that `xefm ext check` rejects, or wants a skill for XeFM's agent sessions only ("make an XeFM skill that...", "install it as an XeFM skill").
metadata:
  xefm-version: "{XEFM_VERSION}"
---

# Working with XeFM

XeFM is a dual-pane file manager that runs as a desktop app (macOS, Windows)
and in the terminal (macOS, Windows, Linux). Everything the user customizes
lives in one folder, `~/.xefm/`, shared by every XeFM install on the machine:

```
~/.xefm/
  config.py          # the configuration: a Python file with `class Config:`
  extensions/        # installed extension packages (managed by `xefm ext`)
  tools/             # the user's own scripts for PROGRAMS entries
  skills/            # the user's skills for the agent sessions XeFM starts
```

On Windows `~` is the user's profile folder (`C:\Users\<name>`).

## Which XeFM this describes

This skill was packaged from **XeFM {XEFM_VERSION}** and describes that
version's settings, actions and extension API. An installed skill does not
update itself when XeFM does. In a session XeFM started (`XEFM_SESSION` is
set) XeFM handed you this skill itself, so it matches: skip this check. Else,
if `xefm` is on PATH, `xefm --version` prints the XeFM the user runs
(`XeFM X.Y.Z`); if it is not, skip this check.

- **Same major.minor** (patch and `+dev` parts aside): carry on. Patch
  releases do not change what this skill describes.
- **Different:** tell the user **once, in one sentence**, to install the skill
  from their release (`xefm skill --install <skills dir>` does it), then carry
  on, treating the names this skill gives as unconfirmed. If XeFM or
  `xefm ext check` rejects a setting, action or API name taken from here, name
  the version mismatch as the likely cause instead of working around it.

## Ground rules

- **Never launch XeFM.** `xefm`, `python -m xefm` and the app itself open an
  interactive file manager that blocks until a person quits it. `xefm ext ...`,
  `xefm keys` and `xefm skill` are safe: they never open a window. The one
  exception is `xefm try --keys steps.json`, which runs XeFM in a temporary
  home and a pseudo-terminal and exits when the script ends
  (`references/try.md`); without `--keys` it blocks like `xefm`.
- **XeFM applies a change when the user asks it to.** Finish with: run
  **Tools > Reload Configuration** in XeFM, or restart it. Say which of the two
  the change needs (the config reference lists what only a restart applies).
- `xefm` may not be on PATH (`xefm --version` tells). Editing `config.py`
  never needs it; the `xefm ext ...` commands and `xefm keys` do. **In a
  session XeFM started, use xefmctl's instead** (the table below): they need
  no `xefm` on PATH, which a desktop-app install does not put there. Outside
  a session, if `xefm` is missing, tell the user rather than searching the
  disk for an XeFM to run.

## Inside an XeFM session

When `XEFM_SESSION` is set, you run in a terminal session XeFM started,
beside a user looking at XeFM's window, and `xefmctl` talks to that XeFM:

If the session has XeFM's tools `xefmctl_read` and `xefmctl` (an MCP server whose
name starts with `xefm_`), run the commands below with them instead of the shell:
`["state"]` is `xefmctl state`. They work where a sandbox keeps your shell from
XeFM (*cannot reach XeFM*, exit status 3).

1. Run `xefmctl state` first: both panes, the cursor, the selection, what is
   open. "This file", "these", "here" mean what XeFM shows - read it, never
   guess.
2. Search and read through XeFM when the place is not on the local disk
   (`ssh://`, `s3://`, archives, virtual folders): `xefmctl entries`,
   `find-files`, `find-in-files`, `read`, `fetch`. XeFM holds the connections.
3. Show results in XeFM, not as long terminal output: `--show` on a search,
   `xefmctl pane open-list -`, `view`, `diff`, `show-markdown`, or a tree
   file of groups (`references/tree-files.md`).
4. Change files only with `xefmctl copy|move|trash --wait`, so the user
   confirms each change in XeFM; never delete for good. `fetch` to a file you
   name, `terminal-session start`, opening files with other programs and
   reading a file outside the session's folder are confirmed too. Ask with `xefmctl confirm|choose|input`.
5. To use an action, `xefmctl action list`, then `action show NAME` (with an
   extension's guide for agents, when it has one), then `xefmctl invoke NAME`
   after `pane select` / `pane cd` put the operands in place.

**When XeFM is suspended.** In terminal mode XeFM gives its terminal to
your shell and waits until the shell exits. `xefmctl state` then says *XeFM
is suspended* (`"suspended": true` with `--json`), and for the whole session
only the commands that read work: `state`, `pane path|entries|focused|selected`,
`entries`, the searches (`--show` is ignored), `read`, `fetch` (what would have
to be asked first is refused), `action list|show`.
Everything that needs XeFM's screen - pane changes, `view`, `diff`,
`show-markdown`, `confirm|choose|input`, `message`, `invoke`, `copy|move|trash`
- ends with exit status 6. Don't retry it. Instead, show results in the
terminal (or in a file the user can open later), ask in the chat, and don't
change files: give the user the copy/move/trash steps to carry out in XeFM
afterwards.

**The references name `xefm` commands; in a session use these.** They answer
from the XeFM you run in, and the user agrees to an install in XeFM:

| Outside a session | In a session |
|---|---|
| `xefm ext check <dir>` | `xefmctl ext check <dir>` (a folder or a .zip on this disk) |
| `xefm ext install <source>` | `xefmctl ext install <source> --wait` (no `--yes`: the user sees what it adds and agrees in XeFM; the configuration is reloaded) |
| `xefm ext list` | `xefmctl ext list` |
| `xefm keys [KEY_OR_ACTION]` | `xefmctl invoke reload_config`, then `xefmctl keys [KEY_OR_ACTION]` (what XeFM has loaded) |
| `xefm deps sync` | `xefmctl invoke sync_python_packages` |

`xefm ext new`, `xefm try` and the rest have no xefmctl form: without `xefm`,
write the files yourself and see a change in the XeFM you run in.

Add `--json` to any command for one JSON object per line. A refusal (exit
status 5) says why: pass it on to the user. Exit status 4 (busy) is worth one
retry; 6 (suspended) is not. Every command, its options and
its exit statuses: `references/xefmctl.md` (generated), or `xefmctl help`.

## Which reference to read

| The user wants... | Read |
|---|---|
| a setting changed: keys, editor, diff tool, favorites, file associations, external programs, themes, confirmations, fonts, the keymap preset | `references/config.md` |
| the AI agents XeFM starts: which agent CLIs, their options, rules for every session, saved requests (`AGENTS`, `AGENT_RULES`, `AGENT_PROMPTS`) | `references/config.md` (*AI agents*) |
| a small function of their own bound to a key, in their config | `references/config.md` (*Actions*) |
| an action's exact name, or which keys a preset already uses | `references/actions.md` (generated from XeFM) |
| what a setting is called, its default, what it does | `references/config-template.md` (XeFM's template, generated) |
| a feature to package, share, or keep apart from their config; anything with settings of its own, tests, or several files | `references/extensions.md` |
| an extension fixed that `xefm ext check` rejects | `references/extensions.md` |
| to know what the user is looking at, search where XeFM can go, show them something, or change files with their confirmation, from a session XeFM started | `references/xefmctl.md` (generated from XeFM) |
| a skill of their own that only the agent sessions XeFM starts get ("an XeFM skill"): to write one, or to install one from a link | `references/skills.md` |
| to hand back a grouped result as a tree file (`.xft`): search hits by kind, duplicates, a review list | `references/tree-files.md` |
| to see a change work in XeFM itself - an extension's dialogs, a key a config edit bound - or a recorded demo | `references/try.md` |

**`config.py` or an extension?** Edit `config.py` for the user's own settings
and for a short function only they will use. Write an extension instead when
the code is more than a screenful, needs its own settings or saved state,
should be shared or tested, or depends on another library. To move an action
from `config.py` into a package, follow *Start a package* in
`references/extensions.md`.
