# XeFM — Claude Code Instructions

XeFM is a dual-pane file manager. It is **not terminal-only**: the same widget code runs as a native desktop app on Windows and macOS *and* as a terminal (TUI) app on Windows, macOS and Linux, selected with `--backend`. That comes from its rendering/UI layer, **[PuiKit](https://github.com/crftwr/puikit)** — an external, capability-based framework whose backends (VT, curses, macOS, Windows, web) each realize one widget model. PuiKit is **not vendored** here; it is installed editable from `../puikit` (see `make install-puikit`).

XeFM itself is a single Python package, `xefm/`, at the repo root (flat layout, matching PuiKit's own repo): `xefm/app.py` is the entry module holding the `XeFMApp` shell, and its siblings (`xefm/config.py`, `xefm/path.py`, …) hold the storage-agnostic business logic. Tests live in `test/`, docs in `doc/`.

---

## Terminal session rules

### Virtual environment

- A venv lives at `.venv/`. Assume it is active in ongoing sessions; only activate when starting fresh.
- If you do activate, run it as a separate command (not chained with `&&`):
  ```bash
  source .venv/bin/activate
  python script.py
  ```

### Import path

Run everything **from the repo root**. `python -m <mod>` puts the working directory on `sys.path`, so the root-level `xefm` package resolves with no install and no `PYTHONPATH`. PuiKit comes from its editable install in `.venv/`.

```bash
python -m pytest test/test_file.py -v     # `-m` puts the repo root on sys.path
```

Running a script **directly** puts the *script's* directory on the path instead, not the repo root, so those need `PYTHONPATH=.`:

```bash
PYTHONPATH=. python tools/some_script.py
```

### Git pager

Use `--no-pager` for any git command that may page output: `diff`, `log`, `show`, `branch`, `tag`, `blame`, `grep`. `status`/`add`/`commit`/`push`/`pull` don't need it.

### Don't run TUIs

- **Never execute `python -m xefm` (or `xefm/app.py`)** — it launches the interactive file manager (VT terminal / native PuiKit backend) and blocks indefinitely. Read the source instead.
- Anything importing `curses`, PuiKit backends, or the `xefm` UI modules is blocking. PuiKit demos (`../puikit/demo/*.py`) block too.
- `test/test_*.py` are safe — run them with `pytest`, not `python` directly.
  A test that takes focus, opens or moves windows, sends real input, or
  changes the clipboard, the trash or the input source gets the `desktop`
  mark and runs only in a VM (`--desktop`); a test of the host-side tooling
  gets `host_only`. A release runs the suite in the guests, not here
  (`make release-test`, `doc/dev/VM_TESTING_SYSTEM.md`).
- If the user explicitly wants to see the app or a demo, tell them to run it manually rather than starting it yourself.
- Last-resort timeout wrapper: `python3 tools/timeout.py 5 python <script>`.

---

## Project file placement

| File type | Location | Naming |
|-----------|----------|--------|
| XeFM app entry | `xefm/` | `app.py` (plus `__main__.py` for `python -m xefm`) |
| XeFM source | `xefm/` | `*.py`, imported as `xefm.<module>` |
| XeFM tests | `test/` | `test_*.py` |
| Dev tools (internal) | `tools/` | `*.sh`, `*.py` |
| End-user external programs | `xefm/tools/` | `*.sh`, `*.py` |
| XeFM end-user docs | `doc/` | `FEATURE_NAME_FEATURE.md` |
| XeFM developer docs | `doc/dev/` | `SYSTEM_NAME_SYSTEM.md`, `FEATURE_NAME_IMPLEMENTATION.md` |
| Temporary files | `temp/` | `temp_*`, `TEMP_*` |

- `tools/` is for internal/dev utilities. `xefm/tools/` is for end-user-facing external programs (different audience).
- PuiKit is a separate project (`../puikit`, its own repo). Don't add UI-toolkit / backend / renderer code to XeFM — that belongs in PuiKit.
- Use `temp/` for any throwaway file produced during development.

### Documentation policy

- User-facing features → write **both** `doc/<NAME>_FEATURE.md` and `doc/dev/<NAME>_IMPLEMENTATION.md`.
- Internal-only changes → `doc/dev/` only.
- Don't put implementation details in end-user docs; don't put basic usage in developer docs.
- Only create docs when the user asks or the change clearly warrants it — don't generate docs for every edit.
- **Keys belong to one page.** The keys depend on the keymap preset, so only
  `doc/KEYMAP_PRESETS_FEATURE.md` lists them — every key of every preset, side by
  side. Elsewhere, name the action (`copy_files`) or the menu item
  (**File → Copy to Other Pane**) and link to that page where the key matters.
  Keys that are the same in every preset (`Enter`, `Esc`, `F1`, the arrows) are
  fine anywhere. When a preset's keys change, update that page's table in both
  languages.

### Japanese translations

`README.md` and `doc/*.md` have Japanese translations next to them as `.ja.md`
(`doc/dev/` does not). English is the source; the Japanese is a translation of it.

- When `README.md` or a `doc/*.md` with a `.ja.md` changes, update the `.ja.md`
  **in the same commit**. A new user doc gets its `.ja.md` too.
- Links in a `.ja.md` point to the other page's `.ja.md` when one exists, with
  anchors matching the Japanese headings.
- Follow the style rules and glossary in `doc/dev/TRANSLATION.md`; run
  `make check-docs` before committing doc changes.

### UI text

The menus and action descriptions are translated (#882,
`doc/dev/LOCALIZATION_IMPLEMENTATION.md`); the rest of the UI is converted
round by round. Text in a converted part is an ID, never an English literal:

- Ask by kind and an ID for the place: `_tr.menu("file.copy_to_other_pane")`.
  Put its English in `xefm/locales/en.toml` - the only place English lives -
  and its translation in every other catalog in the same commit (Japanese
  reviewed, the rest machine-drafted), styled per `doc/dev/TRANSLATION.md`
  ("UI text").
- To reword English, edit `en.toml` and update every catalog;
  `make check-locales` lists translations whose English changed after them,
  and `make tag` refuses a release while any catalog lags (`STRICT=1`).
- A built-in action's description is `[action]` in `en.toml`, keyed
  `<context>.<name>` (`filer.copy_files`); a new action needs one.

---

## Coding standards

### Logging

**All XeFM source files MUST use the unified logger.** `print()` is prohibited in production code under `xefm/`.

```python
from xefm.log_manager import getLogger

# Class-based:
class MyComponent:
    def __init__(self):
        self.logger = getLogger("ComponentName")
    def foo(self):
        self.logger.info("...")

# Module-level:
logger = getLogger("ModuleName")
```

Logger names: PascalCase, descriptive, ≤15 chars (e.g. `Main`, `FileOp`, `Archive`, `Cache`, `UILayer`, `ExtProg`).

Levels:
- `error` — failures, exceptions, data loss
- `warning` — degraded behavior the user should know about
- `info` — normal operation, user actions (most common)
- `debug` — rarely used

Don't gate calls on `if self.logger:` — the logger is always present.

When migrating `print()` → logger, **preserve the exact message string**.

### Text written to stdout/stderr is ASCII

Redirected to a file or a pipe on Windows, stdout takes the ANSI code page
(cp932 in Japan), and one em dash in a warning crashed `xefm keys > keys.txt`
(#829). So every message XeFM writes to a stream is ASCII: write ` - `, `...`,
`->` and `>` (a menu path: **Tools > Advanced**), not `—`, `…`, `→` and `▸`.
That covers the CLI subcommands and everything whose messages they print:
config and extension checks, table validation in `user_api`, `layouts`, and
the rest. Docstrings, comments and text drawn only on screen keep whatever
they like.

`test/test_stream_text_ascii.py` holds the rule: it lists the modules whose
messages reach a stream and checks their string literals. A literal in one of
them that is only ever drawn (a glyph table) takes a `# non-ASCII: <why>`
comment on the line before its statement. A module that starts printing gets
added to that list. What XeFM does not write itself (a config's names, a
path) is replaced with `?` by `main()`'s `errors="replace"`, not refused.

### Exceptions

- Prefer specific exception types over bare `except:`.
- When catching `Exception`, always log with context via `self.logger.error(...)`.

```python
try:
    risky()
except FileNotFoundError as e:
    self.logger.error(f"File not found: {e}")
except Exception as e:
    self.logger.error(f"Unexpected error: {e}")
```

### Imports

Before adding an import, check whether the module is already imported at the top of the file.

### The public API (`xefm.user_api`, `xefm.path_base`)

`API_VERSION` 1 has a stable part; what is not stable is marked `@preview`
(see `doc/dev/STABLE_API_PLAN.md`). Two tests hold the stable part still:

- `test/test_api_snapshot.py` fails on **any** change to a public name,
  signature, table key or manifest key. Regenerate with `make api-snapshot`
  and commit the snapshot with the change; the tool refuses a breaking change
  to the stable part unless `API_VERSION` was bumped.
- `test/test_stable_api_contract.py` states what the stable APIs mean.
  **Changing an expectation in it is a breaking change to the stable API** —
  undo the change, or bump `API_VERSION` and call it out in the release notes.
  Adding a test there is always fine.

A new public API starts as `@preview` unless the user decides otherwise. A
stable API is never removed or changed incompatibly in one step: mark it
`@deprecated("use … instead")`, keep it for at least one minor release, then
remove it with an `API_VERSION` bump (`doc/dev/STABLE_API_PLAN.md` §9).

### File permissions

Python files should NOT be executable. Run them via `python3 script.py`, not `./script.py`. Shell scripts in `xefm/tools/` (end-user external programs) may be executable.

---

## What belongs in the core

The rules above are mechanical; these need judgment. Before each release,
`tools/release_review.py` checks the mechanical ones over everything since the
last tag and points at what these need looked at (the `xefm-release` skill,
step 2). It reports; the user decides what to fix. Apply them to every change
too — this section is the one place they are written down.

- **Core or extension?** The core carries the extension point; a feature
  that can live on it is an extension. One stays out of the tree when it
  cannot be tested here (a platform not used day to day, a third-party
  program to install), or when shipping it would imply support nobody gives —
  an extension or a wiki page can be kept up by whoever actually runs it.
- **The PuiKit boundary.** No UI-toolkit, backend or renderer code in XeFM.
  A capability read decides only whether a pixel ornament is worth drawing,
  never a different drawing model — a visible-vs-grid branch belongs in a
  PuiKit intent (`doc/dev/CAPABILITY_BRANCHING_AUDIT.md`).
- **The `user_api` firewall.** No PuiKit type, widget or `XeFMApp` internal
  appears in a public signature (`xefm.user_api`, `xefm.path_base`).
- **Generalize rather than solve one case.** A registry or table instead of
  the second one-off; a capability check (`path_base`'s capability set)
  instead of a scheme check.
- **TUI / desktop parity of capability.** What one backend can do, the other
  can too, each in its own medium. An exception (the OS clipboard bridge is
  desktop-only) is a decision, written in the feature's doc.
- **Keys a terminal can actually deliver.** A default binding in the shared
  table must reach XeFM through a terminal (many cannot send Ctrl-Shift-letter,
  Ctrl-ENTER or Ctrl-digit); desktop-only keys go in the desktop overrides.
- **New dependencies: supported, not required.** XeFM starts and works
  without one; the feature it serves is disabled with a hint. No GPL
  licenses — check PyPI before adding a package. A compiled one is
  required only on the OS and machine pairs it has wheels for, so the
  install never fails elsewhere (`doc/dev/BINARY_DEPENDENCIES_SYSTEM.md`).
- **The public API across a release.** Each change passes `make api-snapshot`
  against the commit before it; the release is also compared against the last
  tag, so a deprecation must ship in a release before its removal, and
  `API_VERSION` moves at most once per release.

---

## Release notes

`make release-github` opens the Release with `--generate-notes`, which here lists
every merged PR — two dozen lines of "Cg optimization 20251214" that tell a user
nothing. Rewrite it once the Release exists:

```bash
gh release edit vX.Y.Z --notes-file notes.md
```

These are read by people who run a file manager, not by people reading the diff.
**At most three bullets**, one for each change a user would actually notice, one
to three sentences each: what changed for them, not how it was built. Name the
platform or backend when a change is specific to one (macOS, Windows, GUI, TUI).
Then fold everything else — smaller fixes, packaging, docs — into one short
"Also" paragraph, so nothing is dropped silently but nothing minor gets a
headline either. Close with the `**Full Changelog**` compare link.

The shape, sketched from work already on `main`:

```markdown
## XeFM 1.0.2

- **Directory listings no longer block the UI** — a directory is read in one pass
  on a worker thread and sorted from that same pass, instead of being scanned on
  the UI thread and re-read to sort.
- **Comparing two panes reuses what they already hold** — the compare no longer
  re-reads either side from disk.

Also: the conflict dialog's accent moved to the button Enter actually presses.

**Full Changelog**: https://github.com/crftwr/xefm/compare/v1.0.1...v1.0.2
```

The reasoning behind a change belongs in the commit body and in `doc/`, where it
is already written at length — notes that restate it are the failure mode to
avoid.

---

## References

- Logging system: `doc/dev/LOGGING_SYSTEM.md`
- Logging feature: `doc/LOGGING_FEATURE.md`
- Log manager: `xefm/log_manager.py`
