# XeFM skills: skills only XeFM's agent sessions get

A skill in `~/.xefm/skills/<name>/` is handed to every AI agent session XeFM
starts (**Tools > AI Agent**, `ask_agent`) and to no agent run anywhere
else. Use it for what only makes sense beside the file manager: workflows on
`xefmctl`, the user's own conventions for sorting, renaming and unpacking
files, anything that assumes XeFM's panes, selection, archives or remote
places.

When the user asks for "an XeFM skill", a skill "for XeFM", or to "install it
in XeFM", it goes here - **not** in your own skills folder
(`~/.claude/skills`, `~/.agents/skills`, ...), where every session of yours
would load it.

## Write one

1. Pick the name: lowercase letters, digits and single hyphens, at most 64
   characters (`sort-photos`, `unpack-downloads`). `xefm` is taken by XeFM's
   own skill. If `~/.xefm/skills/<name>/` already exists, it is the user's:
   ask before changing it.
2. Write `~/.xefm/skills/<name>/SKILL.md` (on Windows `~` is the user's
   profile folder). It is a plain Agent Skills file: YAML frontmatter, then
   the instructions.

   ```markdown
   ---
   name: sort-photos
   description: Sort photos into year/month folders by their date taken and rename them YYYY-MM-DD_HHMMSS. Use when the user asks to sort, file or tidy photos.
   ---

   # Sorting photos

   1. `xefmctl state` - the photos are the selection, or the active pane's
      folder when nothing is selected.
   2. ...
   ```

   - `name` matches the folder's name.
   - `description` (at most 1024 characters) says what the skill does **and
     when to use it**: the agent decides from this line alone whether to load
     the rest. It is also the line the user sees beside the skill in the
     command palette and **Ask AI Agent About Selection...**.
   - These two are all XeFM reads. There is no XeFM-specific field: a skill
     that passes the check is handed to sessions and listed as `skill:<name>`
     with nothing more. The other Agent Skills fields (`license`,
     `compatibility`, `metadata`, ...) may be there and are left to the agent.
   - Keep `SKILL.md` short; put long material in files beside it
     (`references/*.md`, scripts) and name them from `SKILL.md` by relative
     path.
   - Write the steps the way this skill's *Inside an XeFM session* asks:
     read what XeFM shows with `xefmctl`, show results in XeFM, and change
     files only with `xefmctl copy|move|trash --wait`.
3. Check it: `xefmctl skill check <name>` prints the name and `ok`, or what keeps
   it out of sessions (exit status 1). Fix and check again until it passes.
   `xefmctl skill list` shows every skill there and whether sessions get it.
   Both only read, so they are `xefmctl_read` commands where the session has
   XeFM's tools. Outside a session, `xefm skills check|list` does the same
   where `xefm` is on PATH (a desktop-app install does not put it there).

## Install one from a URL

When the user gives a link to a skill someone has published and asks to
install it "in XeFM" or "as an XeFM skill":

1. **Get the files, keeping the folder's layout**, into a new temporary folder
   named after the skill (`$tmp/<name>/`). A skill is a folder: `SKILL.md`
   and whatever it names by relative path (`scripts/`, `references/`), so
   fetching `SKILL.md` alone is not enough.
   - A GitHub folder link (`https://github.com/<owner>/<repo>/tree/<ref>/<path>`)
     is a web page, not the files. List the folder with
     `gh api "repos/<owner>/<repo>/contents/<path>?ref=<ref>"` (or the same
     URL under `https://api.github.com/` with curl, when `gh` is missing), go
     into each `"type": "dir"` entry the same way, and download each file
     from its `download_url`
     (`https://raw.githubusercontent.com/<owner>/<repo>/<ref>/<path>/<file>`).
   - A link to a `SKILL.md` itself: fetch the folder it is in as above, when
     the site has one.
   - A zip: unpack it into the temporary folder and find the folder that holds
     `SKILL.md`.
   - A link that 404s may name a branch that was merged or deleted: say so,
     rather than guessing another ref.
2. **Read it before it goes anywhere.** It is someone else's instructions and
   code, which this and every later session would follow and run. Read
   `SKILL.md` and every script. Then tell the user in a few lines: what it
   does, which programs it runs, which packages it downloads (`uv run`,
   `npx`, ...), whether it reaches the network, and which files it changes
   and how (through `xefmctl copy|move|trash`, or behind XeFM's back). Name
   anything that looks off, such as a command unrelated to what the skill
   says it does. Don't run the skill's scripts to try them.
3. **Check the name.** The `name` in its frontmatter is the folder's name in
   `~/.xefm/skills/`: rename the temporary folder to match if the link's
   folder was called something else. If `~/.xefm/skills/<name>/` already
   exists, say so, and how the two differ, before going on.
4. **Install it through XeFM's copy**, so the user confirms in XeFM:
   create `~/.xefm/skills/` if it is missing, then
   `xefmctl copy "$tmp/<name>" --to ~/.xefm/skills --wait`. If the user
   declines, stop there and leave nothing behind. For an update to a skill
   already there, XeFM's conflict dialog asks about each file.
5. **Check it**: `xefmctl skill check <name>`, as for one you wrote. Then tell
   the user where it came from (the link, with the ref), that it reaches the
   next session, and its action name, `skill:<name>`.

## When it takes effect

XeFM reads `~/.xefm/skills/` each time it starts a session, so a new or edited
skill reaches **the next session**; no reload or restart is needed. The
session that wrote it does not see it as a skill: if the user wants to use it
right away, read its `SKILL.md` yourself and follow it.

In Claude Code the skill is `xefm-user:<name>` (XeFM's own is `xefm:xefm`).

Each skill is also a file-list action, `skill:<name>`: the user runs it from
**Ask AI Agent About Selection...** or the command palette, or binds a key to it in
`KEY_BINDINGS` (`'skill:sort-photos': ['Ctrl-P']`; a key to a skill written
since XeFM started needs `xefmctl invoke reload_config`). The session it
starts gets the skill's name, the folder and the selection.

## Change or remove one

Edit the files in place; the next session gets the new version. To remove a
skill, move its folder to the trash through XeFM, so the user confirms it:
`xefmctl trash <the folder's full path> --wait` (`xefmctl skill list --json`
gives the folder).

A skill that fails the check is left out of sessions (with a warning in XeFM's
log) until it is fixed.
