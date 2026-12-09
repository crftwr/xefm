# XeFM Configuration Feature

English \| [日本語](CONFIGURATION_FEATURE.ja.md)

## Overview

XeFM is customized through a Python configuration file. On first run XeFM creates it
from a template; edit it to change appearance, behavior, key bindings, and
external-program integration. Every option below is a real attribute of the
config class — see `xefm/_config.py` for the authoritative, fully-commented
template.

The file XeFM creates leaves out the settings that do nothing on your platform
(the gamepad settings outside XeFM Pocket, for example). They still have their
defaults, and you can add any of them from the template.

## Configuration File Location

XeFM stores its configuration in:

```
~/.xefm/config.py
```

On first run, XeFM creates this file with default settings. You can edit it with
any text editor.

Python modules you put in `~/.xefm/extensions/` can be imported from it — see
[Your own modules](CUSTOMIZATION_FEATURE.md#your-own-modules-xefmextensions).

## Quick Start

```bash
# View it
cat ~/.xefm/config.py

# Edit it
vim ~/.xefm/config.py        # or: nano / code / your editor of choice
```

Changes take effect the next time you start XeFM.

## Editing and Reloading Config

You can also edit and apply your config without leaving XeFM. Both actions live
under the **Tools** menu (neither is bound to a key by default):

- **Edit Configuration…** opens `~/.xefm/config.py` in your configured
  `TEXT_EDITOR`, creating it from the template first if needed. With a terminal
  editor (e.g. `vim`) XeFM reloads automatically when you save and quit; with a
  GUI editor (e.g. VS Code) XeFM can't tell when you're done, so save and then run
  **Reload Configuration**.
- **Reload Configuration** re-reads `~/.xefm/config.py` from disk and applies it
  without opening an editor — handy when you edit the file in a separate window.

To bind either action, add it to `KEY_BINDINGS`:

```python
KEY_BINDINGS = {
    'edit_config':   ['Y'],
    'reload_config': ['Ctrl-Y'],
}
```

Reloading applies **live** to key bindings, file associations, external programs,
favorites, confirmation prompts, the text-editor / diff-tool settings, themes,
and `MONO_FONT_NAME` / `FONT_SIZE` (desktop mode). `UI_FONT_NAME`, the
pane-split and log-height ratios, and file-monitoring intervals are read once at
startup and only apply on the **next launch**. XeFM logs a reminder after each
reload.

If your edited config has a Python error, XeFM logs it and falls back to built-in
defaults rather than crashing; out-of-range values are still applied but logged
as a `Config warning:`.

## Language

```python
LANGUAGE = 'auto'   # 'auto' follows the OS; 'en', 'ja', 'zh-Hans', 'es', ... chooses one
```

The language of the menus and the action descriptions, and of the extensions
that ship a translation. **Tools → Reload Configuration** applies it. See
[Interface Language](LOCALIZATION_FEATURE.md).

## Appearance

### Fonts (GUI / desktop mode only)

These apply in desktop mode (the native macOS / Windows backend); the terminal
backend uses your terminal's font and ignores them.

```python
UI_FONT_NAME  = None   # proportional face for names/labels (None = bundled/OS default)
MONO_FONT_NAME = None  # monospaced face for the aligned grid (None = bundled default)
FONT_SIZE      = 12    # point size applied to BOTH faces (8-72)
```

`MONO_FONT_NAME` must be a monospaced font; the on-screen grid takes its column
width from it. A row is tall enough for both faces, and text in either face sits on
the same baseline, so any pair lines up; a `UI_FONT_NAME` taller than the
monospaced face makes rows taller. A change to `MONO_FONT_NAME` or `FONT_SIZE`
applies when you reload the configuration; a change to `UI_FONT_NAME` applies at
the next launch.

To make the text larger or smaller for a while without editing `config.py`, use
**View → Font Size** (**Larger**, **Smaller**, **Default Size**); the keys are on
[Keymap Presets](KEYMAP_PRESETS_FEATURE.md#every-key-side-by-side). The size
changes one point at a time, between 8 and 72, and is not saved: the next launch
starts from `FONT_SIZE` again. Changing `FONT_SIZE` and reloading also replaces
it. In a terminal this menu is not there; use the terminal's own font setting.

### Symbols your terminal font draws full-width (advanced)

Some terminal fonts (HackGen, for one) draw symbols such as `○ □ ★ ●` at full
width. Unicode leaves their width "ambiguous", and the terminal still moves on
one column after each, so the symbol overlaps the next character. Name those
characters in `WIDE_CHARS` and XeFM gives each one two columns:

```python
WIDE_CHARS = '○□★●'   # a string, or a list of single characters
```

- Leave the terminal's ambiguous width at **narrow**, its default. Setting it to
  wide breaks XeFM's frames, scrollbars and shadows, which are drawn with
  ambiguous characters too.
- Name only the symbols your font actually draws wide. A character named here
  that the font draws narrow is followed by a blank column.
- Don't name box-drawing characters (`─ │ ┌` …): frames would come apart.
- ASCII, and characters that are already two columns (kanji, kana), are left
  as they are, and the log says which ones were skipped.
- It is read at startup. After changing it, restart XeFM; a configuration
  reload does not apply it.

The setting is not in the generated `config.py`; add the line yourself. It
needs PuiKit 1.12 or later; an older PuiKit logs a warning and ignores it.

### Themes / colors

XeFM ships with built-in themes (Dark+, Monokai, Dracula, Nord, Solarized, Gruvbox
Dark, Light+, Solarized Light). Switch at runtime via **View → Theme** or
**View → Theme ▸ Next Theme**; XeFM starts on Dark+ and remembers the last theme across restarts. There is no
`COLOR_SCHEME` string setting — instead you register your own named themes:

```python
THEMES = {
    'Ocean': {                    # builds on Dark+ by default
        'accent':     (0, 120, 160),
        'background': (18, 26, 32),
    },
}
```

See [Color Schemes](COLOR_SCHEMES_FEATURE.md) for the full theme key reference
(including the optional GUI `post_effect` CRT/phosphor look).

## Display and Layout

```python
SHOW_HIDDEN_FILES       = False  # show hidden files (toggle at runtime with toggle_hidden)
DEFAULT_LEFT_PANE_RATIO = 0.5    # left pane width as a ratio (0.1 - 0.9)
PANE_ARRANGEMENT        = 'side_by_side' # 'side_by_side', 'stacked' or 'auto' (stacked in an upright window)
DEFAULT_LOG_HEIGHT_RATIO = 0.25  # log pane height as a ratio (0.1 - 0.5)
LOG_PLACEMENT           = 'auto' # 'pane', 'tab' or 'auto' (the tab while the control panel is open)
DATE_FORMAT             = 'short'  # 'short' (YY-MM-DD HH:mm) or 'full' (YYYY-MM-DD HH:mm:ss)
SEPARATE_EXTENSIONS     = True   # show extensions in their own column
MAX_EXTENSION_LENGTH    = 5      # longer extensions stay with the filename
```

Adjust the pane split at runtime with `[` / `]`, and the log-pane height with
`{` / `}`. `DEFAULT_LOG_HEIGHT_RATIO` sets the log pane's height as long as you
haven't dragged or `{`/`}`-adjusted it — a height you set by hand persists
across restarts and wins over the config. The `reset_log_height` action returns
to the configured default (which also makes the height follow the config again). Layout ratios
are read at launch, so changing them in the config takes effect on the next
start.

`PANE_ARRANGEMENT` decides how the two file panes share the window. The
default, `'side_by_side'`, keeps them side by side whatever the window's shape;
`'stacked'` keeps them one above the other. With `'auto'` they sit side by
side, and one above the other while the window is taller than it is wide - a
phone held upright, where side by side would leave each pane a handful of
columns - following the window as it turns. Stacked, the left pane is the
upper one and `DEFAULT_LEFT_PANE_RATIO` is its share of the height.

`LOG_PLACEMENT` decides where the log goes. `'pane'` keeps it under the file
panes. `'tab'` puts it on the **Activity** tab, with the background tasks over
it: a tab of the window that stays beside the file manager's and cannot be
closed, so the panes have the window to themselves. The default, `'auto'`, is
`'tab'` while the [control panel](CONTROL_PANEL_FEATURE.md#the-activity-tab)
is open and `'pane'` otherwise. **Tools → Reload Configuration** applies a
change.

`DATE_FORMAT` chooses how modification times are shown in the file panes:
`'short'` gives `YY-MM-DD HH:mm` (compact, no seconds) and `'full'` gives
`YYYY-MM-DD HH:mm:ss` (four-digit year plus seconds). Both use ISO-8601 ordering,
and the date column widens automatically for the longer form. After editing the
setting, **Tools → Reload Configuration** applies it without restarting.

## Incremental search (Migemo)

```python
MIGEMO_SEARCH    = True  # add Migemo (romaji -> Japanese) matches to incremental search
MIGEMO_MIN_LENGTH = 3    # shortest pattern handed to Migemo
```

With Migemo on, incremental search (the file panes, the text/diff viewers,
and the filter-list dialogs) also matches Japanese names from typed romaji —
`kensaku` finds `検索`. Plain matching always still applies, glob patterns
(`* ? [`) keep their exact wildcard behavior, and patterns shorter than
`MIGEMO_MIN_LENGTH` skip Migemo. See
[Migemo Search](MIGEMO_SEARCH_FEATURE.md).

## Text viewer encodings

```python
TEXT_ENCODINGS = ['utf-8', 'cp932', 'euc-jp', 'iso-2022-jp', 'latin-1']
```

The encodings offered by the text viewer's manual encoding picker (`change_encoding` in
the viewer). Automatic detection is built in and always the default; this list only
feeds the picker, for when detection gets a file wrong. Any
[Python codec name](https://docs.python.org/3/library/codecs.html#standard-encodings)
works. See [Text Encodings](TEXT_ENCODING_FEATURE.md).

## Sorting

```python
DEFAULT_SORT_MODE    = 'filename'  # 'filename', 'extension', 'size', 'timestamp'
DEFAULT_SORT_REVERSE = False
```

Change sorting at runtime via **View → Sort By ▸**, the sort dialog (`sort`) or
the `quick_sort_*` actions.

Name sorting is **natural** (alphanumeric): embedded numbers are compared as
numbers, so `file2` sorts before `file10`, and leading zeros (`Report001`,
`Report010`) order as expected. It is case-insensitive, always applies to the
`'filename'` sort mode, and can't be turned off; the `'size'` and `'timestamp'` modes are
unaffected. Directories are always listed before files regardless of sort mode.

## Confirmations

```python
CONFIRM_DELETE          = True   # before deleting files/directories
CONFIRM_QUIT            = True   # before quitting XeFM
CONFIRM_COPY            = True   # before copying
CONFIRM_MOVE            = True   # before moving
CONFIRM_EXTRACT_ARCHIVE = True   # before extracting an archive
CONFIRM_ARCHIVE_CREATE  = True   # before creating an archive
```

## Key Bindings

```python
KEY_BINDINGS = {
    'quit': ['Q'],
    'help': ['F1'],
    'toggle_hidden': ['.'],
    # ... many more actions
}
```

Each action maps to a list of keys. Keys can be single characters (`'a'`, `'Q'`)
or special names (`'HOME'`, `'END'`, `'F1'`…`'F12'`, `'UP'`, `'DELETE'`, …). Letter
keys are **case-insensitive**: a bare `'q'` and a bare `'Q'` bind the *same*
physical key (the default template simply happens to spell them uppercase, e.g.
`'Q'`, `'C'`, `'M'`, `'K'`). To bind the shifted/uppercase variant on its own, use
`Shift-<letter>` (e.g. `'Shift-F'`). Non-alphabet characters such as `'?'` and
`'/'` stay case-sensitive.

Some actions use the extended, selection-aware form:

```python
KEY_BINDINGS = {
    'copy_files':       {'keys': ['C'], 'selection': 'required'},
    'create_directory': {'keys': ['M'], 'selection': 'none'},
}
```

Selection modes: `'any'` (default), `'required'` (only with a selection), `'none'`
(only without one). See [Key Bindings](KEY_BINDINGS_FEATURE.md) for the full
action list. Which keys each action has to begin with depends on your keymap
preset — see [Keymap Presets](KEYMAP_PRESETS_FEATURE.md#every-key-side-by-side).

The keys *inside* the modal viewers are named actions too, and rebindable the
same way — as is binding a key to a function of your own. Both are covered in
[Customization](CUSTOMIZATION_FEATURE.md).

## Customization

```python
ACTIONS = {}       # your own functions, bound by name in KEY_BINDINGS
EVENT_HOOKS = {}   # your own functions, run when something happens
```

An API for turning this config file into a scripting surface: bind a key to a
Python function that manipulates the panes, or run one at startup, on quit, on
a directory change, or when a file is opened. `ACTIONS` is stable;
`EVENT_HOOKS` is still Preview — see [Customization](CUSTOMIZATION_FEATURE.md)
for which parts are which.

## Favorites

```python
FAVORITES = [
    {'name': 'Home', 'path': '~'},
    {'name': 'Documents', 'path': '~/Documents'},
    {'name': 'Projects', 'path': '~/Projects'},
]
```

Open favorites with **Go → Go to Favorite…** (`favorites`). See [Navigation Dialogs](NAVIGATION_DIALOGS_FEATURE.md).

## Drive Locations

```python
DRIVE_LOCATIONS = None   # built-in: Home, Root, Documents, Downloads, Desktop (Android: shared storage folders)
```

The fixed locations at the top of the drives dialog (**Go → Drives…**). Set a list to replace
them with your own, or `[]` to show only the mounted volumes:

```python
DRIVE_LOCATIONS = [
    {'name': 'Work', 'path': '~/work'},
    {'name': 'NAS', 'path': 'ssh://nas/'},
]
```

See [Navigation Dialogs](NAVIGATION_DIALOGS_FEATURE.md).

## History and Logging

```python
MAX_HISTORY_ENTRIES = 100    # directory-history entries kept
MAX_LOG_MESSAGES    = 1000   # messages retained in the log pane
```

See [Logging](LOGGING_FEATURE.md).

## Progress Animation

```python
PROGRESS_ANIMATION_PATTERN = 'spinner'  # spinner, dots, progress, bounce, pulse, wave, clock, arrow
PROGRESS_ANIMATION_SPEED   = 0.2        # frame interval in seconds
```

## External Tools

```python
# Editor launched by edit_files / edit_file. String ('vim') or list (['code', '--wait']).
# The default goes by what is installed: 'vim' in the terminal; in XeFM's own
# window 'code' where VS Code's command is found, else micro, vim or vi in a
# terminal session.
TEXT_EDITOR = default_text_editor()
# Different editors in the terminal and the window:
# TEXT_EDITOR = 'vim' if in_terminal() else 'code'

# Diff tool launched from the diff viewers. Same string/list forms; chosen like TEXT_EDITOR.
TEXT_DIFF   = default_text_diff()
```

### External Programs

```python
PROGRAMS = [
    {'name': 'Git Status', 'command': ['git', 'status']},
    {'name': 'Disk Usage', 'command': ['du', '-sh', '*']},
]
```

Each entry has a `name`, a `command` (list or string), and optional `options`
(e.g. `{'terminal': True}` for full-screen programs like `vim` or `less`).
Open programs with **Tools → External Programs…** (`programs`). See
[External Programs](EXTERNAL_PROGRAMS_FEATURE.md).

### AI agents

```python
AGENTS = [
    {'name': 'Claude Code', 'command': ['claude'], 'preset': 'claude-code'},
]
AGENT_RULES = ""   # your own rules for every agent session
AGENT_PROMPTS = {  # requests listed in Ask AI Agent...
    'Summarize': 'Summarize these files, a few lines each.',
}
```

The agents **Tools → Go to AI Agent** (`agent`), **New AI Agent Here**
(`new_agent`) and **Ask AI Agent…** (`ask_agent`) start, and what they may do. See
[AI agent sessions](AI_AGENT_SESSIONS_FEATURE.md).

### File Associations

```python
FILE_ASSOCIATIONS = [
    {'pattern': '*.pdf', 'open|view': ['open', '-a', 'Preview']},
    {'pattern': ['*.jpg', '*.jpeg', '*.png', '*.gif'], 'open|view': ['open', '-a', 'Preview']},
]
```

Each entry has a `pattern` (single fnmatch string or list) and one or more of
`open` / `view` / `edit` (or the combined `open|view`). Commands are lists or
strings. See [File Associations](FILE_ASSOCIATIONS_FEATURE.md).

## Caches

```python
S3_CACHE_TTL          = 60    # S3 directory-listing cache TTL (seconds)
SSH_CACHE_TTL         = 30    # SSH/SFTP cache TTL for successful results (seconds)
SSH_CACHE_ERROR_TTL   = 300   # SSH/SFTP cache TTL for cached errors (seconds)
ARCHIVE_CACHE_MAX_OPEN = 5    # idle archives kept open at once
ARCHIVE_CACHE_TTL      = 300  # how long an idle remote archive's download is kept (seconds)
```

## File Monitoring

Automatic reloading of a pane when its directory changes on disk:

```python
FILE_MONITORING_ENABLED                  = True  # enable/disable auto-reload
FILE_MONITORING_COALESCE_DELAY_MS        = 200   # event coalescing window (ms)
FILE_MONITORING_MAX_RELOADS_PER_SECOND   = 5     # rate limit
FILE_MONITORING_FALLBACK_POLL_INTERVAL_S = 5     # polling interval when native events are unavailable (s)
```

See [File Monitoring](FILE_MONITORING_FEATURE.md).

## Backend and Window

The rendering backend is **not** a config option — it is chosen only by the
`--backend` command-line flag (`tui`, the default, `curses` (deprecated, not on Windows), or `gui`/`macos`). In
desktop mode the window's size and position are remembered automatically across
runs; there are no window-geometry config keys. See
[Desktop Mode Guide](DESKTOP_MODE_GUIDE.md).

## Configuration Examples

### Faster workflow (fewer prompts)

```python
SHOW_HIDDEN_FILES = False
CONFIRM_COPY = False
CONFIRM_MOVE = False
MAX_LOG_MESSAGES = 500
```

### Power user

```python
DATE_FORMAT = 'full'
SHOW_HIDDEN_FILES = True
DEFAULT_LEFT_PANE_RATIO = 0.5
DEFAULT_LOG_HEIGHT_RATIO = 0.3
MAX_LOG_MESSAGES = 2000
PROGRESS_ANIMATION_PATTERN = 'wave'
```

### Desktop appearance (macOS)

```python
MONO_FONT_NAME = 'Menlo'
UI_FONT_NAME   = 'Helvetica Neue'
FONT_SIZE      = 14
TEXT_EDITOR    = 'code'
```

## Troubleshooting

### Changes don't take effect
1. Confirm the file path: `~/.xefm/config.py`
2. Check for Python syntax errors
3. Restart XeFM

### XeFM fails to start after editing
Likely a syntax error (missing quote/comma/bracket). Restore defaults:

```bash
rm ~/.xefm/config.py   # XeFM recreates it from the template on next run
```

### Can't find an option
Check `xefm/_config.py` — it is the authoritative, fully-commented list of every
available setting, including those your `config.py` left out because they do
nothing on your platform.

## Related Documentation

- [Color Schemes](COLOR_SCHEMES_FEATURE.md) - Themes and colors
- [Logging](LOGGING_FEATURE.md) - Logging configuration
- [External Programs](EXTERNAL_PROGRAMS_FEATURE.md) - External program integration
- [File Associations](FILE_ASSOCIATIONS_FEATURE.md) - File type associations
- [File Monitoring](FILE_MONITORING_FEATURE.md) - Automatic directory reloading
- [Key Bindings](KEY_BINDINGS_FEATURE.md) - Key binding configuration
- [Customization](CUSTOMIZATION_FEATURE.md) - Your own actions and event hooks
- [Desktop Mode](DESKTOP_MODE_GUIDE.md) - Desktop mode (macOS)
- [XeFM User Guide](XEFM_USER_GUIDE.md) - Complete user guide
