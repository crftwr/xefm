# XeFM User Guide

English \| [日本語](XEFM_USER_GUIDE.ja.md)

## Table of Contents

- [Getting Started](#getting-started)
- [Installation](#installation)
- [Desktop Mode (Windows, macOS)](#desktop-mode-windows-macos)
- [Basic Usage](#basic-usage)
- [Core Features](#core-features)
- [File Operations](#file-operations)
- [Navigation](#navigation)
- [Search and Filtering](#search-and-filtering)
- [Text Viewing and Editing](#text-viewing-and-editing)
- [AWS S3 Integration](#aws-s3-integration)
- [Advanced Features](#advanced-features)
- [Customization](#customization)
- [Command Line Options](#command-line-options)
- [Troubleshooting](#troubleshooting)
- [Feature Documentation](#feature-documentation)

---

## Getting Started

XeFM (*Xenolith File Manager*) is a powerful dual-pane file manager that runs both as a native desktop app (Windows, macOS) and in the terminal (Windows, macOS, Linux). It provides efficient file management with cloud storage integration, advanced search capabilities, and extensive customization options.

### What Makes XeFM Special

- **Dual-pane interface** for efficient file operations between directories
- **Desktop *and* terminal** - the same app as a native window on Windows/macOS or as a TUI on Windows/macOS/Linux
- **AWS S3 integration** for seamless cloud storage management
- **Advanced search** with content search and filtering
- **Extensible** with external programs, custom key bindings, Python actions in `config.py`, and installable [extension packages](EXTENSIONS_FEATURE.md)
- **Cross-platform** support for macOS, Linux, and Windows

---

## Installation

**Desktop app (Windows, macOS).** Install from the
[Microsoft Store](https://apps.microsoft.com/detail/9PK2X44W810V) on Windows, or
download the `-macos.dmg` from the
[latest release](https://github.com/crftwr/xefm/releases/latest) on macOS, or
run `brew install --cask crftwr/tap/xefm` —
Python is bundled in. This is the recommended way to run XeFM on the desktop;
see the [Desktop Mode Guide](DESKTOP_MODE_GUIDE.md#installing-the-desktop-app-package).

**Terminal app (Windows, macOS, Linux).** From PyPI:

```bash
pipx install xefm     # or:  uv tool install xefm,  or:  pip install xefm
xefm
```

[pipx](https://pipx.pypa.io) and [uv](https://docs.astral.sh/uv/) keep XeFM in
its own environment while putting the `xefm` command on your PATH — the right
shape for an application. Or run `uvx xefm` to try it once without installing
anything. Python 3.11 or later is all you need; every dependency, including the
platform-specific ones, comes with it.

**Terminal app with Homebrew (macOS, Linux).**

```bash
brew install crftwr/tap/xefm
```

If your `config.py` imports a library XeFM doesn't ship, or you want a Pillow
plugin such as `pillow-heif`, list it in `~/.xefm/requirements.txt` and run
`xefm deps sync` (or Tools → Advanced → Sync Python Packages). This works for every
install, Homebrew and the desktop apps included, and survives upgrades; see
[Extra Python Libraries](PYTHON_PACKAGES_FEATURE.md).

The two installs coexist and share `~/.xefm/`; installing both is a perfectly
normal setup. The **[README](../README.md#from-source)** covers working from a
source checkout.

### Upgrading and uninstalling

**Use the tool you installed with**, so pick the row you started from:

| Installed with | Upgrade | Uninstall |
|----------------|---------|-----------|
| `pipx install xefm` | `pipx upgrade xefm` | `pipx uninstall xefm` |
| `uv tool install xefm` | `uv tool upgrade xefm` | `uv tool uninstall xefm` |
| `pip install xefm` | `pip install --upgrade xefm` | `pip uninstall xefm` |
| `brew install crftwr/tap/xefm` | `brew upgrade xefm` | `brew uninstall xefm` |
| `brew install --cask crftwr/tap/xefm` | `brew upgrade --cask xefm` | `brew uninstall --cask xefm` |

These are not interchangeable: each tool only knows about what it installed
itself. `uv tool upgrade xefm` on a pipx- or pip-installed copy fails with
`` `xefm` is not installed ``, and `uvx xefm` installs nothing at all, so there
is never anything for it to upgrade.

The desktop packages upgrade through their own channel: the Microsoft Store
updates automatically, and on macOS you install the new DMG over the old app
(or, if Homebrew installed it, run `brew upgrade --cask xefm`). A DMG copy
already in *Applications* can be handed over to Homebrew with
`brew install --cask --adopt crftwr/tap/xefm`.

**Help → Check for Updates…** asks PyPI whether a newer XeFM is out and, if
one is, shows the row of this table that fits the way this copy was installed
(or the download, for the DMG and the Windows zip). It reaches the network only
when you choose it; XeFM never looks on its own. The Microsoft Store version
does not offer it, because the Store keeps that one current.

### Installation troubleshooting

- `xefm: command not found` after `pip install xefm` — the console script landed
  in an environment that is not on your PATH; `pipx install xefm` or
  `uv tool install xefm` handle that for you (or run it as `python3 -m xefm`)
- `error: externally-managed-environment` from pip —
  [PEP 668](https://peps.python.org/pep-0668/) is protecting a system Python
  (Homebrew, Debian/Ubuntu); use pipx, uv, or a virtualenv
- `` `xefm` is not installed `` from `uv tool upgrade xefm` — uv only manages
  what `uv tool install` put there, so this means pipx or pip owns your copy
  (or `uvx` ran it without installing). Upgrade with the tool you installed
  with — see the table above

**First run:** XeFM asks which keymap preset you want (see
[Keymap Presets](KEYMAP_PRESETS_FEATURE.md)). Then arrow keys navigate, `Tab`
switches panes, `F1` opens help, and **File → Quit** quits.

---

## Desktop Mode (Windows, macOS)

XeFM can run as a native desktop application with GPU acceleration, providing a modern windowed experience while maintaining the same keyboard-driven interface.

### Quick Start

Install the desktop package (see [Installation](#installation)) and open **XeFM**
from Launchpad / Spotlight on macOS, or the Start menu on Windows.

Running `xefm --backend gui` from a terminal opens the same window, but that is
the *development* path — it gives the wrong app icon and, on macOS, attributes
file permissions to your terminal rather than to XeFM. See
[Why not `xefm --backend gui`?](DESKTOP_MODE_GUIDE.md#why-not-xefm---backend-gui).

### Features

Desktop mode provides several advantages over terminal mode:

- **Native Window**: Resizable Windows or macOS window with standard window controls
- **High-Quality Rendering**: Smooth native rendering instead of a character grid
- **Better Colors**: True RGB color support with accurate color reproduction
- **Font Customization**: Choose your preferred monospace font and size
- **Full-Screen Support**: Native full-screen mode on macOS
- **Window Persistence**: Window size and position are remembered

### Configuration

Desktop-mode font settings live in `~/.xefm/config.py` (they are ignored in terminal mode):

```python
# GUI fonts and size — the grid is derived from the monospace face
MONO_FONT_NAME = 'Menlo'   # monospaced face for aligned columns (None = bundled default)
UI_FONT_NAME  = None       # proportional face for names/labels (None = bundled/OS default)
FONT_SIZE     = 12         # point size applied to both faces (8–72)
```

The window's size and position are remembered **automatically** across runs (via
the native window's own autosave on Windows and macOS) — there are no
window-geometry config keys.

#### Available Fonts

With `MONO_FONT_NAME = None` (the default), XeFM uses its bundled monospace
font, Noto Sans Mono. Any monospace font installed on the system can be named
instead, for example `Consolas` on Windows, or one of these on macOS:
- `Menlo` - Apple's default monospace font
- `Monaco` - Classic Mac monospace font
- `SF Mono` - San Francisco Mono (if installed)
- `Courier New` - Traditional monospace font
- `Fira Code` - Popular programming font (if installed)
- `JetBrains Mono` - Modern programming font (if installed)

### Backend Selection

The backend is chosen only by the `--backend` flag; there is no configuration-file
preference. The default is terminal mode:

- `--backend tui` — terminal, the default (`--backend curses` selects the
  classic curses renderer instead, as a fallback for unusual terminals; macOS
  and Linux only, and deprecated: it goes away in a later release)
- `--backend gui` — native window on Windows (alias `windows`) or macOS (alias `macos`)

On Linux there is no desktop backend; use terminal mode.

### Keyboard Shortcuts

It is one keymap in both terminal and desktop mode. Two actions get a second,
platform-native chord in a desktop window — opening a file with the OS app, and
copying text on macOS — and everything else is shared; see "Three cases" in
`~/.xefm/config.py`.

Press **F1** at any time for the built-in help, which is built from your own
`KEY_BINDINGS` and is therefore always the truth for your config.

### Performance

Desktop mode provides excellent performance:
- **Rendering**: 60 FPS with GPU acceleration
- **Responsiveness**: Immediate input handling
- **Large Directories**: Smooth scrolling even with thousands of files
- **Search Operations**: Non-blocking UI updates

### Troubleshooting Desktop Mode

**Desktop mode doesn't start:**
- Verify you're on Windows or macOS (Linux is terminal-mode only)
- Check Python version (3.11+ required)

**Window doesn't appear:**
- Check console output for error messages
- Verify PyObjC installation: `python3 -c "import objc; print('OK')"`
- Try terminal mode first to verify XeFM works: `python3 -m xefm`

**Font issues:**
- Verify font name is correct (case-sensitive)
- Use `Font Book.app` to check installed fonts
- Fall back to default: Remove `MONO_FONT_NAME` from config (or set it to `None`)

**Performance issues:**
- Desktop mode should run at 60 FPS
- Check Activity Monitor for CPU/GPU usage
- Try reducing window size in configuration

---

## Basic Usage

### First Launch
When you first run XeFM, you'll see:
- **Left Pane**: Current directory
- **Right Pane**: Home directory
- **Log Pane**: System messages at the bottom
- **Status Bar**: Current path and file information

### Essential Keys
- **Arrow keys**: Navigate files and directories
- `switch_pane`: Switch between left and right panes
- `open_item`: Enter a directory or view a text file
- `go_parent`: Go to the parent directory
- `go_root`: Go to the root of the current drive or location
- `help`: Show the help dialog — and the key every other action is on

Press `F1` (`help`) first: that dialog is built from your own `KEY_BINDINGS`, so
it is the one list of keys that is always right for your config.
- `quit`: Quit XeFM (**File → Quit**)

---

## Core Features

### Dual Pane System
- **Left and Right Panes**: Independent file browsing with synchronized operations
- **Active Pane Highlighting**: Visual indication of currently focused pane
- **Tab Switching**: Quick pane switching with Tab key
- **Pane Synchronization**: Sync directories and cursor positions between panes
- **Resizable Layout**: Adjustable pane boundaries with bracket keys

**See detailed documentation**: [Status Bar Feature](STATUS_BAR_FEATURE.md)

### Display and Visualization
- **File Information**: Size, date, permissions display
- **Hidden Files Toggle**: Show/hide hidden files with `toggle_hidden` — dot-names on
  every platform, plus files and folders carrying the hidden attribute on Windows
- **Color Schemes**: Dark and Light themes with runtime switching
- **Status Bar**: Current path, file count, operation status
- **Log Pane**: Bottom pane for system messages and output
- **Wide Character Support**: Proper display of international filenames and Unicode characters

**See detailed documentation**: 
- [Color Schemes Feature](COLOR_SCHEMES_FEATURE.md)
- [Wide Character Support Feature](WIDE_CHARACTER_SUPPORT_FEATURE.md)

---

## File Operations

### Basic Operations

| Action | What it does |
|--------|--------------|
| `toggle_select_down` | Select/deselect the file and step down |
| `select_range` | Select everything between the nearest selected item and the cursor |
| `copy_files` | Copy selected files to the other pane |
| `move_files` | Move selected files |
| `copy_files_to` / `move_files_to` | Copy / move selected files to a directory you type |
| `create_directory` | Create a directory (the same key, with nothing selected) |
| `delete_files` | Delete selected files |
| `rename` | Rename a file (or batch-rename several) |
| `edit_files` | Edit the selection (or the focused file) in the external editor |
| `edit_file` | Edit only the focused file in the external editor |
| `create_file` | Create a new file |
| `create_from_template` | Create a file or folder from one of your templates ([New from Template](NEW_FROM_TEMPLATE_FEATURE.md)) |

**See detailed documentation**: 
- [File Operations Feature](FILE_OPERATIONS_FEATURE.md)

### Multi-Selection
1. `toggle_select_down` selects individual files
2. `select_range` selects a whole run: mark the first file, move the cursor to
   the last one, and everything between them is selected
3. `toggle_select_files` selects/deselects all files
4. `toggle_select_items` selects/deselects all items (files + directories)
5. `select_by_pattern` / `unselect_by_pattern` select or unselect the files
   matching a pattern (`*.jpg *.png`), and `select_same_extension` selects
   every file with the cursor file's extension — see
   [Select by Pattern](SELECT_BY_PATTERN_FEATURE.md)
6. `selection_mode` (**Select > Selection Mode**, or **select** on a touch
   screen's status bar) makes a tap or click mark the item instead of moving
   the cursor, for marking without a keyboard - see
   [XeFM Pocket](XEFM_POCKET_FEATURE.md#touch)
7. `cursor_next_selected` / `cursor_prev_selected` jump between what you selected
8. Perform operations on the selection

`select_range` takes its anchor from the nearest selected item above the cursor,
or — when nothing above is selected — the nearest one below, so it reads the same
whether you moved down or up from the file you marked. It only ever adds: items
outside the run keep whatever they were, so several runs add up.

Getting the cursor to the far end of the run can be a search as well as an arrow
key: run `isearch`, type enough of the name, and `isearch.accept` (Enter) leaves
the search with the cursor on the file it found — then `select_range` fills the
run. The search bar has no range key of its own, deliberately: its cursor is a
match, but the item you marked earlier is not, so a range there would take in
files the pattern never matched. Leave the search first and the key means what it
says.

Its default key is `Shift-Space`, and a terminal cannot deliver that one: there
is no room for a modifier on a printable key, so a POSIX terminal reports a plain
space and toggles one item instead. In Terminal.app, iTerm2 or a Linux terminal,
bind it to a chord the terminal can carry, or use **Select → Select to Cursor**:

```python
KEY_BINDINGS = {
    'select_range': ['Ctrl-LEFT'],   # or 'F6', 'Ctrl-Y' …
}
```

**See detailed documentation**: [Key Bindings Feature](KEY_BINDINGS_FEATURE.md)

### Advanced Operations
- **Batch Rename**: Regex-based renaming for multiple files
- **Archive Creation**: Create ZIP, TAR.GZ, TGZ archives (`create_archive`)
- **Archive Extraction**: Extract archives to opposite pane (`extract_archive`)
- **File Comparison**: Compare selected files between panes

**See detailed documentation**: [Batch Rename Feature](BATCH_RENAME_FEATURE.md)

### Safety Features
- **Confirmation Dialogs**: User confirmation for destructive operations
- **Conflict Resolution**: See both files' size and date, then Overwrite, Overwrite older, Skip, Keep both, Compare, or Cancel — once or for all remaining conflicts
- **Permission Checks**: Validate file system permissions
- **Undo Prevention**: Clear warnings about irreversible operations

**See detailed documentation**: [File Operations Feature](FILE_OPERATIONS_FEATURE.md)

---

## Navigation

### Directory Navigation

The arrows move the cursor and `nav_left` / `nav_right` walk between the panes
and in and out of directories; `open_item` enters a directory or views a file,
`go_parent` goes up, `go_root` jumps to the root of the current drive or
location, and `cursor_top` / `cursor_bottom` go to the first / last item.

### Quick Navigation

| Action | What it opens |
|--------|---------------|
| `favorites` | Your favorite directories and files |
| `jump_to_path` | Jump to a path (a file path lands the cursor on the file) |
| `history` | Directories visited in either pane |
| `sync_current_to_other` | Point the other pane at this one's directory |
| `sync_other_to_current` | Point this pane at the other one's directory |

**See detailed documentation**: 
- [Navigation Dialogs Feature](NAVIGATION_DIALOGS_FEATURE.md)

---

## Search and Filtering

### Search Methods

| Action | What it does |
|--------|--------------|
| `isearch` | Incremental search (match as you type) |
| `find_files` | Threaded filename search dialog |
| `find_in_files` | Content search (grep) dialog |
| `filter` | Filter the pane (a pattern, or a filter from your config) |
| `clear_filter` | Clear the current filter |

### Sorting
`sort` opens the sort dialog (key + order), and `quick_sort_name`,
`quick_sort_ext`, `quick_sort_size` and `quick_sort_date` each sort in one press.

See [Sort Dialog Feature](SORT_DIALOG_FEATURE.md) for the dialog's controls
(a key is chosen by its initial; Left/Right choose ascending/descending).

### Incremental search keys

Run `isearch`, then type. While the search bar is open:

| Action | What it does |
|--------|--------------|
| `isearch.prev_match` / `isearch.next_match` | Previous / next match |
| `isearch.toggle_select_down` | Select the file, then move to the next match |
| `isearch.select_matches` | Select every match at once — again to clear them |
| `isearch.accept` | Stop at the current match |
| `isearch.cancel` | Cancel and go back to where the cursor was |

The search stops where its matches do: a character that would leave nothing
matching is refused, so the pattern stays on the last file it found instead of
running on into an empty list. Backspace always takes you back out. (Typing
romaji for Japanese keeps a couple of characters of leeway, since `ni` finds
Japanese only once it is `nih` — see [Migemo Search](MIGEMO_SEARCH_FEATURE.md).)

Space types a space — it separates the pattern's words (`re 24` finds
`report_2024.txt`), which is why marking a file here is `Ctrl-Space` rather than
the bare Space that marks a file in the file list under most presets: Space
types here, and Ctrl is what makes a command of a key that would otherwise type. Marking *backwards* has no default key in either
surface; bind `isearch.toggle_select_up` if you want it.
`isearch.select_matches` marks the whole set the counter on the right is showing:
type `.log`, run it, and every log file is selected. Files selected outside the search are left alone, so a second search
adds to them. Every one of these keys can be rebound; see
[Customization](CUSTOMIZATION_FEATURE.md#the-incremental-search-bar).

### Search Tips
- **Incremental search**: Start typing to filter files immediately
- **Japanese by romaji (Migemo)**: In incremental search, typing `kensaku`
  also finds `検索` — no IME needed. See [Migemo Search](MIGEMO_SEARCH_FEATURE.md).
- **Pattern filtering**: Use wildcards like `*.txt` or `test_*`. Several
  patterns separated by spaces (or `;`) show a file matching any of them —
  `*.jpg *.png *.svg`; quote a pattern that contains a space: `"my file*"`
- **Your own filters**: The `filter` prompt also lists the filters your config
  defines, pinned under *clear filter*. They can match on anything about a file,
  not just its name — "modified today", "over 100 MB". See
  [Customization](CUSTOMIZATION_FEATURE.md#your-own-filters-filters).
- **Filename search** (`find_files`): The query is an *exact* glob matched against the
  whole filename — `report.txt` matches only that name. Add wildcards for partial
  matches: `report*`, `*.py`, or `*report*` for the old "contains" behaviour.
- **Content search**: Search inside files with progress tracking. An active
  pane filter narrows the search to the files it matches — filter to
  `*.txt` and only `.txt` files are grepped (subdirectories are still walked).
  The dialog title shows the pattern while it applies. Unicode files with a
  BOM (UTF-8, UTF-16, UTF-32) are searched as text, not skipped as binary.
- **Quick sort**: the `quick_sort_*` actions sort in one press
- **ESC**: Cancel any search operation

**See detailed documentation**: [Search Animation Feature](SEARCH_ANIMATION_FEATURE.md)

---

## Text Viewing and Editing

### Built-in Text Viewer

`view_file` opens the focused file in the built-in viewer; `open_item` does too,
for a file with no `enter` rule of its own.

### Text Viewer Controls

The arrows, paging and Home/End scroll; `toggle_wrap` turns line wrapping on and
off, `toggle_view_mode` switches between the rendered and raw view of a Markdown
or other rich file, `change_encoding` picks the text encoding, `isearch` searches
inside the file and `edit_files` hands it to your editor. `quit` (or Esc) closes
the viewer. The viewer draws its own keys along the bottom, and `F1` inside it
lists them all — see
[Text Viewer Feature](TEXT_VIEWER_FEATURE.md).

### External Editor

`edit_files` edits the selection (or the focused file), and `edit_file` only the
focused file; `create_file` makes a new one.

With several files selected, `edit_files` opens them all — files sharing an editor
are passed to it in one launch (`vim a.txt b.txt`).

Configure your preferred editor in `~/.xefm/config.py`:
```python
TEXT_EDITOR = 'vim'  # or 'nano', 'code', etc.
```

**See detailed documentation**: [Text Editor Feature](TEXT_EDITOR_FEATURE.md)

### Subshell

`subshell` opens a shell in the current directory.

In terminal mode, exit the shell to return to XeFM. The desktop app has no
terminal to hand over, so it runs the shell in a terminal session of its own,
which you can hide to keep it running behind the panes — see
[Terminal](TERMINAL_FEATURE.md). The shell sees the `XEFM_*` environment
variables (pane directories and selections) and a `[XeFM]` prompt prefix.

The prefix is passed via the `PS1`/`PROMPT` environment variables, so a shell
whose startup files set their own prompt overwrites it. zsh always does — on
macOS, `/etc/zshrc` resets the prompt for every interactive shell, even if you
have no `~/.zshrc` — so key off `XEFM_ACTIVE` at the **end** of your
`~/.zshrc` instead:

```zsh
if [[ -n $XEFM_ACTIVE ]]; then
  PROMPT="[XeFM] $PROMPT"
fi
```

A framework that rebuilds the prompt before every command (powerlevel10k,
starship) overwrites even this; put the marker in its own config instead —
e.g. starship's `env_var` module, or a custom powerlevel10k segment.

Which variable carries the prefix follows the shell being launched: `cmd.exe`
reads `PROMPT` in its own `$`-code syntax, so it gets `[XeFM] $P$G` (or your
existing `PROMPT`, prefixed). PowerShell builds its prompt from a `prompt`
function that no environment variable can reach, so it gets no prefix — define
one in your profile keyed off `XEFM_ACTIVE`:

```powershell
if ($env:XEFM_ACTIVE) {
  function prompt { "[XeFM] $($executionContext.SessionState.Path.CurrentLocation)$('>' * ($nestedPromptLevel + 1)) " }
}
```

By default XeFM launches `$SHELL`, falling back to the platform default
(`cmd.exe` on Windows, `/bin/sh` elsewhere). Override it in
`~/.xefm/config.py`:
```python
SUBSHELL = 'zsh'                     # a single command...
SUBSHELL = ['powershell', '-NoLogo'] # ...or a command with arguments
```

---

## AWS S3 Integration

XeFM provides native AWS S3 integration for seamless cloud storage management. For comprehensive S3 documentation including setup, usage, troubleshooting, and advanced features, see the **[AWS S3 Support Feature Guide](S3_SUPPORT_FEATURE.md)**.

### Quick Start

1. Configure AWS credentials — `aws configure`, the `AWS_ACCESS_KEY_ID` /
   `AWS_SECRET_ACCESS_KEY` / `AWS_DEFAULT_REGION` environment variables, or an
   IAM role (nothing to set up on EC2)
2. Navigate to S3 buckets using s3:// URIs

### S3 Navigation
```bash
# Navigate to S3 bucket
s3://my-bucket/

# Navigate to specific path
s3://my-bucket/path/to/files/
```

### S3 Operations
- All standard file operations work with S3 objects
- Copy between local and S3 storage
- View S3 text files and images directly (editing is local-only — copy the
  file to a local pane, edit it there, and copy it back)
- Create/extract archives with S3 objects

### S3 Examples
```bash
# Copy local files to S3
# 1. Select files in left pane (local directory)
# 2. Navigate right pane to s3://bucket/path
# 3. Run copy_files (File → Copy to Other Pane)

# View S3 text file
# 1. Navigate to s3://bucket/file.txt
# 2. Run view_file (File → Open With ▸ Viewer); editing needs a local copy
```

---

## Advanced Features

### Sub-shell Mode
`subshell` enters sub-shell mode (in the desktop app, a terminal session —
see [Terminal](TERMINAL_FEATURE.md)) with environment variables:
- `XEFM_LEFT_DIR`: Left pane directory
- `XEFM_RIGHT_DIR`: Right pane directory
- `XEFM_THIS_DIR`: Current pane directory
- `XEFM_OTHER_DIR`: Other pane directory
- `XEFM_THIS_SELECTED`: Files selected in the current pane — empty when nothing
  is selected
- `XEFM_THIS_FOCUSED`: The item under the cursor in the current pane, whatever
  is selected (`*_FOCUSED` exists for the other three panes too)

### External Programs
`programs` shows the external-programs menu. Programs have access to XeFM
environment variables.

**See detailed documentation**: [External Programs Feature](EXTERNAL_PROGRAMS_FEATURE.md)

### Pane Layout

`adjust_pane_left` / `adjust_pane_right` move the boundary between the panes and
`reset_pane_boundary` puts it back at 50/50; `adjust_log_up` / `adjust_log_down`
resize the log pane and `reset_log_height` restores it.

### File Comparison

`diff_files` shows the diff between two selected text files, `diff_directories`
compares the two panes' current directories recursively, and
`compare_selection` opens the file and directory comparison options.

**See detailed documentation**: [Diff Viewer Feature](DIFF_VIEWER_FEATURE.md) (file and directory diff)

### View and Display Options

`toggle_hidden` shows or hides hidden files.

Other display settings — sorting, hidden files, themes — are also in the
menu bar under **View**.

Color themes are switched from the menu bar (**View → Theme**); assign a key to
`toggle_color_scheme` in `~/.xefm/config.py` to cycle them from the keyboard.

### Progress Animation
XeFM shows animated progress indicators during long-running operations like searching files.

**See detailed documentation**: [Search Animation Feature](SEARCH_ANIMATION_FEATURE.md)

---

## Customization

### Configuration File
XeFM creates `~/.xefm/config.py` on first run. Access it via:
- **Tools → Edit Configuration…** in the menu bar
- Or edit `~/.xefm/config.py` directly

**For comprehensive configuration documentation**, see the **[Configuration Feature Guide](CONFIGURATION_FEATURE.md)** which covers all available options, examples, and best practices.

### Key Bindings

XeFM supports powerful key binding customization with modifier keys and multiple keys per action:

```python
KEY_BINDINGS = {
    # An action can have several keys — add your own alongside the defaults
    'quit': ['Q'],
    'help': ['F1'],

    # e.g. add vim-style movement next to the arrow keys
    'cursor_up': ['UP', 'k'],
    'cursor_down': ['DOWN', 'j'],

    # Modifier key combinations
    'page_up': ['PAGE_UP', 'Shift-UP'],
    'page_down': ['PAGE_DOWN', 'Shift-DOWN'],

    # Extended form with a selection requirement
    'delete_files': {
        'keys': ['K', 'DELETE'],
        'selection': 'required'  # only when files are selected
    },
    'create_directory': {
        'keys': ['M'],
        'selection': 'none'      # only when nothing is selected
    },
}
```

**Key features:**
- **Modifier keys**: Shift, Control, Alt, Command
- **Multiple keys per action**: Assign several keys to the same action
- **Selection requirements**: Control when actions are available
- **Case-insensitive keys**: special key names ('ENTER' = 'enter') and bare letter keys ('q' = 'Q') bind the same physical key; use 'Shift-Q' to bind the shifted variant
- **Order-independent modifiers**: 'Command-Shift-X' = 'Shift-Command-X'

**See detailed documentation**: [Key Bindings Feature](KEY_BINDINGS_FEATURE.md)

### Themes
XeFM ships with several built-in themes (Dark+, Light+, Monokai, Dracula, Nord,
Solarized, Gruvbox Dark, Solarized Light) and remembers the last one you used.
Cycle themes at runtime with **View → Theme ▸ Next Theme**, or pick one from **View → Theme**.
Define your own with the `THEMES` dict in config.

**See detailed documentation**: [Color Schemes Feature](COLOR_SCHEMES_FEATURE.md)

### Favorites
```python
FAVORITES = [
    {'name': 'Projects', 'path': '~/dev'},
    {'name': 'Documents', 'path': '~/Documents'},
    {'name': 'S3 Bucket', 'path': 's3://my-bucket/'},
]
```

**See detailed documentation**: [Navigation Dialogs Feature](NAVIGATION_DIALOGS_FEATURE.md)

### External Programs
```python
PROGRAMS = [
    {'name': 'Git Status', 'command': ['git', 'status']},
    {'name': 'Open in VSCode', 'command': ['code', '.']},
    {'name': 'View with less', 'command': ['less'], 'terminal': True},
]
```

**See detailed documentation**: [External Programs Feature](EXTERNAL_PROGRAMS_FEATURE.md)

---

## Command Line Options

These apply to the terminal install and to source checkouts. The desktop
packages take no command-line arguments — their launcher starts the native
backend directly.

### Basic Usage
```bash
python3 -m xefm                    # Terminal mode — the default
python3 -m xefm --left ~/projects  # Set the left pane's startup directory
python3 -m xefm --right ~/docs     # Set the right pane's startup directory
```

### Backend Selection
`--backend` chooses the rendering backend:

```bash
python3 -m xefm --backend tui      # Terminal — default (--backend curses: classic curses fallback, macOS/Linux, deprecated)
python3 -m xefm --backend gui      # Native window (aliases: --backend macos / windows)
```

`--backend gui` is the development path for desktop mode; for everyday use
install the desktop package instead
([why](DESKTOP_MODE_GUIDE.md#why-not-xefm---backend-gui)).

### All Options
```bash
--backend {tui,curses,gui,macos,windows}  # Rendering backend (default: tui)
--left DIR                        # Left pane startup directory
--right DIR                       # Right pane startup directory
--version                         # Show version and exit
--help                            # Show help and exit
```

### Combined Options
```bash
# Desktop window with custom startup directories (from a checkout)
python3 -m xefm --backend gui --left ~/projects --right ~/docs
```

Startup directories set with `--left`/`--right` override any saved pane history for that session; an invalid path falls back to the saved (or home) directory.

---

## Troubleshooting

### Common Issues

#### Desktop mode not starting (Windows / macOS)
- Check Python version: `python3 --version` (3.11+ required)
- Try terminal mode first: `xefm`
- Check console output for error messages

#### Desktop mode on Linux
Desktop mode works on Windows and macOS only. On Linux, `--backend gui` does not
fall back to terminal mode — it fails to start; run XeFM without it to use
terminal mode.

#### Colors not working
Check your terminal's color support and TERM environment variable

#### Wide characters display incorrectly
Check terminal Unicode support and locale settings

**See detailed documentation**: [Wide Character Support Feature](WIDE_CHARACTER_SUPPORT_FEATURE.md)

#### Keys not responding
Check terminal key mappings and ESCDELAY setting

#### S3 access denied
Verify AWS credentials and bucket permissions

#### File operations failing
Check file permissions and disk space

#### Performance issues
- Desktop mode provides better performance with GPU acceleration
- Install `pygments` for faster syntax highlighting
- Check available memory for large directory operations

### Getting Help
- Press **F1** for built-in help
- Open **Tools → Command Palette…** (the [command palette](COMMAND_PALETTE_FEATURE.md)):
  find any action by name, see its key, and run it
- Check feature documentation below
- Use `--help` command line option
- The [XeFM wiki](https://github.com/crftwr/xefm/wiki) collects recipes and community extensions
- Ask questions and share what you have built in [Discussions](https://github.com/crftwr/xefm/discussions); report bugs in [Issues](https://github.com/crftwr/xefm/issues)

**See detailed documentation**: [Help Dialog Feature](HELP_DIALOG_FEATURE.md)

---

## Feature Documentation

For detailed information about specific features, see these dedicated guides:

### File Operations
- [File Operations Feature](FILE_OPERATIONS_FEATURE.md) - Copy, move, duplicate, rename-conflict handling, and progress
- [Deleting to the Trash](TRASH_FEATURE.md) - Delete to the Trash / Recycle Bin, or for good
- [File Clipboard](FILE_CLIPBOARD_FEATURE.md) - Copy or cut now, paste wherever you go next (and with Finder / Explorer)
- [Background Tasks](BACKGROUND_TASKS_FEATURE.md) - Keep working while a copy, move or delete runs
- [Find Similar Files](FIND_SIMILAR_FILES_FEATURE.md) - Identical files and similar images, videos and audio, in scans that outlive XeFM
- [Batch Rename Feature](BATCH_RENAME_FEATURE.md) - Regex-based renaming for multiple files
- [Rename in the Editor](RENAME_IN_EDITOR_FEATURE.md) - Rename many files by editing their names in your text editor
- [New from Template](NEW_FROM_TEMPLATE_FEATURE.md) - Start a file or a project folder from your own templates, with the name and date filled in
- [Select by Pattern](SELECT_BY_PATTERN_FEATURE.md) - Select or unselect every file matching a pattern
- [File Tags](FILE_TAGS_FEATURE.md) - Read and write the tags your system keeps, and search by tag
- [File List Layouts](FILE_LIST_LAYOUTS_FEATURE.md) - Choose and define which columns a row shows, folder sizes, and your own values such as a Git status
- [Archive Feature](ARCHIVE_FEATURE.md) - Create, extract, and browse archives (incl. password-protected)
- [File Details Feature](FILE_DETAILS_FEATURE.md) - Viewing detailed file information
- [Programs Using a File](FILE_USERS_FEATURE.md) - Which program holds a file a delete or move could not remove, and Retry
- [Control Panel](CONTROL_PANEL_FEATURE.md) - A second window of touch controls: the window's tabs, the menus as buttons, a keyboard; and the Activity tab (the log and the background tasks on a tab of their own)
- [XeFM Pocket](XEFM_POCKET_FEATURE.md) - XeFM on Android handhelds: two screens, a gamepad, touch (in development)
- [Installing XeFM Pocket](XEFM_POCKET_INSTALL_FEATURE.md) - join the Google Play test, or install the APK from GitHub Releases
- [Searching the OS Index](OS_INDEX_SEARCH_FEATURE.md) - Spotlight and Windows Search, results as a list
- [File Lists](FILE_LIST_IMPORT_FEATURE.md) - Show a list of paths from the clipboard, a file, or a command in a pane
- [Documents as Text](DOCUMENT_VIEWER_FEATURE.md) - PDF, Office and EPUB files in the viewer and in content search
- [Quick View](QUICK_VIEW_FEATURE.md) - The other pane previews the item under the cursor
- [Tree Files](TREE_FILES_FEATURE.md) - Browse .xft groups of references, act on the real files
- [File Monitoring Feature](FILE_MONITORING_FEATURE.md) - Automatic refresh when directories change on disk
- [Directory Sync](DIRECTORY_SYNC_FEATURE.md) - Make one directory match another, from the directory diff

### Remote and Cloud Storage
- [AWS S3 Support Feature](S3_SUPPORT_FEATURE.md) - Cloud storage integration and S3 bucket management
- [SFTP Support Feature](SFTP_SUPPORT_FEATURE.md) - Remote server access over SSH
- [Editing Remote Files](REMOTE_EDIT_FEATURE.md) - Edit files on SSH and S3 in your local editor

### Navigation and Search
- [Navigation Dialogs Feature](NAVIGATION_DIALOGS_FEATURE.md) - Favorites, jump, history, and drives pickers
- [Keymap Presets](KEYMAP_PRESETS_FEATURE.md) - AFX style, Orthodox, OS native and Vim style, with every key of each side by side
- [Folder Tabs](FOLDER_TABS_FEATURE.md) - Several places kept open in each pane
- [Flat View](FLAT_VIEW_FEATURE.md) - Every file below a directory as one flat list
- [Connect to Server](CONNECT_TO_SERVER_FEATURE.md) - Mount a NAS or file server from inside XeFM
- [Tab Completion Feature](TAB_COMPLETION_FEATURE.md) - Path completion in input dialogs
- [Migemo Search Feature](MIGEMO_SEARCH_FEATURE.md) - Japanese matching from typed romaji in incremental search
- [Search Options](SEARCH_OPTIONS_FEATURE.md) - Options for file name and content search
- [Search Animation Feature](SEARCH_ANIMATION_FEATURE.md) - Progress indicators during search

### Viewers
- [Text Viewer Feature](TEXT_VIEWER_FEATURE.md) - Syntax highlighting, selection, and search in the built-in text viewer
- [Markdown Viewer Feature](MARKDOWN_VIEWER_FEATURE.md) - Rendered Markdown view
- [JSON / CSV Viewers Feature](JSON_CSV_VIEWERS_FEATURE.md) - Rendered structured-file views
- [Image Viewer Feature](IMAGE_VIEWER_FEATURE.md) - Built-in zoom / pan image viewer
- [Diff Viewer Feature](DIFF_VIEWER_FEATURE.md) - File and directory diff viewers
- [Text Encoding](TEXT_ENCODING_FEATURE.md) - Legacy encodings detected in the viewer, and choosing one by hand
- [Text Editor Feature](TEXT_EDITOR_FEATURE.md) - External editor integration

### Interface and Display
- [Dual Pane Feature](DUAL_PANE_FEATURE.md) - The two-pane layout and pane operations
- [Menu Bar Feature](MENU_BAR_FEATURE.md) - Native / in-window menu bar
- [Status Bar Feature](STATUS_BAR_FEATURE.md) - Viewer status information display
- [Help Dialog Feature](HELP_DIALOG_FEATURE.md) - Built-in help system
- [Command Palette Feature](COMMAND_PALETTE_FEATURE.md) - Search every action by name and run it
- [Context Menus](CONTEXT_MENU_FEATURE.md) - Right-click menus for an item and for the directory, from the mouse or the keyboard
- [Tip of the Day](TIPS_FEATURE.md) - A short tip about one feature at startup
- [Mouse & Interaction Feature](MOUSE_EVENT_SUPPORT_FEATURE.md) - Mouse, double-click, and drag-and-drop
- [Color Schemes & Visual Effects](COLOR_SCHEMES_FEATURE.md) - Themes, background animations, and motion
- [Wide Character Support Feature](WIDE_CHARACTER_SUPPORT_FEATURE.md) - International character display
- [Interface Language](LOCALIZATION_FEATURE.md) - Menus and action descriptions in 19 languages
- [Desktop Mode Guide](DESKTOP_MODE_GUIDE.md) - Native desktop app setup and options

### Configuration and Customization
- [Configuration Feature](CONFIGURATION_FEATURE.md) - Complete configuration reference and customization guide
- [Key Bindings Feature](KEY_BINDINGS_FEATURE.md) - Customizable keyboard shortcuts
- [Customization](CUSTOMIZATION_FEATURE.md) - Rebind viewer keys, bind keys to your own Python functions, run functions on events
- [File Associations](FILE_ASSOCIATIONS_FEATURE.md) - Which program opens, views and edits each file type
- [Open With](OPEN_WITH_FEATURE.md) - Choose which application opens a file this time
- [Share](SHARE_FEATURE.md) - Send files to another app through the system's share sheet
- [Extra Python Libraries](PYTHON_PACKAGES_FEATURE.md) - Libraries your `config.py` or extensions need, from `~/.xefm/requirements.txt`
- [Logging](LOGGING_FEATURE.md) - The log pane and log files

### Integration and Extensions
- [Extension Packages](EXTENSIONS_FEATURE.md) - Install, upgrade and write packages that add actions, themes, sort orders, syntax highlighting and more; the official ones live in [crftwr/xefm-extensions](https://github.com/crftwr/xefm-extensions), others on the [wiki](https://github.com/crftwr/xefm/wiki/Extensions)
- [The XeFM Skill for AI Agents](AGENT_SKILL_FEATURE.md) - Let an AI coding agent edit your configuration and write extensions
- [Trying XeFM in a Throwaway Home](TRY_FEATURE.md) - `xefm try`: run XeFM in a temporary home, leaving your own `~/.xefm` untouched
- [External Programs Feature](EXTERNAL_PROGRAMS_FEATURE.md) - Custom program integration (incl. the VSCode recipe)
- [Terminal](TERMINAL_FEATURE.md) - The subshell and terminal programs, terminal sessions in the desktop app
- [xefmctl](XEFMCTL_FEATURE.md) - Asking and driving XeFM from a shell it started
- [AI agent sessions](AI_AGENT_SESSIONS_FEATURE.md) - An AI agent beside the file manager
- [Virtual Folders](VIRTUAL_FOLDERS_FEATURE.md) - Browse something that is not a directory - a registry, a database, an API - as if it were one

---

## Keyboard Shortcuts Reference

**The reference is in XeFM.** Press `F1` for the help dialog: it is generated from
the keymap your config actually produced, action by action, so it can never drift
from what your keys do. The menu bar shows the same keys next to the items they
run.

This guide names **actions** rather than keys for that reason — `copy_files`,
`find_files`, `jump_to_path` — because the keys depend on the
[keymap preset](KEYMAP_PRESETS_FEATURE.md) you chose. Every key of every preset
is listed side by side in
[Keymap Presets](KEYMAP_PRESETS_FEATURE.md#every-key-side-by-side). To
change a key, add the action to `KEY_BINDINGS` in `~/.xefm/config.py`.

- Which chords work where (a terminal cannot send everything a window can), and
  which ones your terminal or editor takes first:
  [Key Bindings](KEY_BINDINGS_FEATURE.md)
- Viewer- and dialog-local actions, and how to rebind them:
  [Customization](CUSTOMIZATION_FEATURE.md)

### Customizing Key Bindings

All key bindings can be customized in your configuration file (`~/.xefm/config.py`). The enhanced key binding system supports:

- **Modifier keys**: Shift, Control, Alt, Command (e.g., 'Shift-UP', 'Command-Q')
- **Multiple keys per action**: Assign several keys to the same action
- **Selection requirements**: Control when actions are available based on file selection
- **Case-insensitive keys**: special key names (`ENTER`) and bare letter keys (`q` = `Q`) bind the same physical key; use `Shift-Q` for the shifted variant

**Examples:**
```python
KEY_BINDINGS = {
    'page_up': ['PAGE_UP', 'Shift-UP'],  # Two ways to page up
    'cursor_up': ['UP', 'k'],            # add a vim-style alternative
    'delete_files': {
        'keys': ['K', 'DELETE'],
        'selection': 'required'          # Only when files selected
    },
}
```

See the [Configuration](#customization) section and [Key Bindings Feature](KEY_BINDINGS_FEATURE.md) for complete documentation.

---

## Tips and Tricks

### Efficiency Tips
1. **Use Tab frequently**: Quick pane switching is key to efficiency
2. **Learn multi-selection**: Select multiple files with `toggle_select_down`, then operate
3. **Use incremental search**: Run `isearch` (**View → Find…**) and start typing to filter files
4. **Customize key bindings**: Adapt XeFM to your workflow
5. **Use favorites**: Set up bookmarks for frequently accessed directories

### Workflow Examples

#### File Organization
1. Navigate to source directory in left pane
2. Navigate to destination in right pane
3. Select files with `toggle_select_down`
4. Copy them with **File → Copy to Other Pane**, or move them with **File → Move to Other Pane**

#### Development Workflow
1. Set up favorites for project directories
2. Use external programs for git operations
3. Edit files with `edit_files` (**File → Open With ▸ Text Editor**)
4. Use content search to find code

#### S3 Data Management
1. Navigate to local directory in left pane
2. Navigate to s3://bucket/path in right pane
3. Copy files between local and cloud storage
4. Edit S3 configuration files directly

---

This comprehensive user guide covers all aspects of using XeFM effectively. For technical implementation details, see the developer documentation in the `doc/dev/` directory.