# XeFM — a dual-pane file manager with AI agents built in, for the desktop and the terminal

<!-- pypi-exclude-start -->
English \| [日本語](README.ja.md)
<!-- pypi-exclude-end -->

XeFM — short for *Xenolith File Manager* — is a keyboard-driven dual-pane file manager that runs as a native desktop application on **Windows and macOS**, and in the terminal on **Windows, macOS, and Linux**. SSH servers, S3 buckets and archives open like any folder, and almost everything is yours to change in Python: install [ready-made extensions](https://github.com/crftwr/xefm/wiki/Extensions), write your own, or ask an AI coding agent to write one.

**An AI coding agent works right beside the panes.** Claude Code, Codex, GitHub Copilot CLI or Antigravity CLI opens inside XeFM, sees the files you selected, searches anywhere XeFM can go, and shows you what it found — while every change it makes waits for your OK. Turn the requests you repeat into skills and run them on the selection with one key. See [AI agents built in](#ai-agents-built-in).

<!-- pypi-exclude-start -->
<p>
  <a href="https://apps.microsoft.com/detail/9PK2X44W810V">
    <img src="doc/images/download-windows.svg" alt="Download XeFM for Windows from the Microsoft Store" />
  </a>
  &nbsp;
  <a href="https://github.com/crftwr/xefm/releases/latest">
    <img src="doc/images/download-macos.svg" alt="Download XeFM for macOS (.dmg) from GitHub Releases" />
  </a>
  &nbsp;
  <a href="https://pypi.org/project/xefm/">
    <img src="doc/images/install-pypi.svg" alt="Install the XeFM terminal app from PyPI with pip" />
  </a>
  &nbsp;
  <a href="https://crftwr.github.io/xefm/doc/XEFM_POCKET_INSTALL_FEATURE.html">
    <img src="doc/images/get-android.svg" alt="Get XeFM for Android: join the Google Play test or download the APK" />
  </a>
</p>
<!-- pypi-exclude-end -->

![title](doc/images/xefm-page-title.jpg)

<table>
  <tr>
    <th width="50%">GUI (macOS)</th>
    <th width="50%">TUI</th>
  </tr>
  <tr>
    <td>

https://github.com/user-attachments/assets/f121401d-990b-445d-aa79-526d34e4a44e

</td>
    <td><img src="doc/images/xefm-tui-demo.gif" alt="XeFM in the terminal: browsing, viewers, search, directory compare and themes"></td>
  </tr>
  <tr>
    <th colspan="2">Android (beta)</th>
  </tr>
  <tr>
    <td colspan="2"><img src="doc/images/xefm-android.webp" alt="XeFM on Android: the two panes and the control panel on a dual-screen handheld, renaming with the on-screen keyboard on a phone, and an editor in the built-in terminal"></td>
  </tr>
</table>

## AI Agents Built In

<a href="https://youtu.be/0jgQiIAbLO8">
  <img src="doc/images/ai-agent-video.jpg" alt="Claude Code working inside XeFM: summarizing the selected files, asking before it runs a command, and writing a skill: play the video on YouTube" />
</a>

*Watch on YouTube: an agent summarizes and translates the selection, builds a
virtual folder of the Markdown files with tables, writes a skill that tiles
photos, and binds it to a key.*

- **An agent beside the panes** - **Tools → Go to AI Agent** opens Claude
  Code, Codex, GitHub Copilot CLI or Antigravity CLI in a tab of its own,
  on a chat screen that looks the same in the desktop app and in the
  terminal. Say "these files" and it reads what you selected; it searches
  SSH servers, S3 buckets and archives as easily as your disk, and opens
  what it found in XeFM's file list, viewer or diff.
- **You stay in charge** - Every copy, move or trash the agent asks for
  shows XeFM's own confirmation with the items listed, and goes ahead only
  if you allow it. Deleting for good is refused, the agent's shell may not
  `rm` or `mv`, and XeFM asks before the agent first reads a remote server,
  a cloud bucket or an archive. These limits hold whatever the agent
  decides; they are not just instructions it could ignore.
- **Skills as one-key actions** - Ask the agent to write a skill ("sort
  these photos into year/month folders") and it lands in `~/.xefm/skills/`.
  Each skill becomes an action, `skill:<name>`: run it on the selection
  from **Tools → Ask AI Agent…**, the command palette, or a key of your own.
  Requests you repeat can be saved in `AGENT_PROMPTS` too.
- **XeFM it can drive** - Every session gets `xefmctl` and the `xefm` skill,
  so the agent knows how XeFM works: it reads the panes and moves them,
  runs searches and actions, and shows you the results - within the limits
  above.
- **An agent that customizes XeFM** - The same skill teaches it your
  `config.py` and the extension API: ask for a key binding, a theme or a
  whole new feature, and it edits your configuration or writes an extension
  package that `xefm ext check` confirms. This works with an agent you run
  on your own, too.

See [AI Agent Sessions](doc/AI_AGENT_SESSIONS_FEATURE.md),
[xefmctl](doc/XEFMCTL_FEATURE.md) and
[The XeFM Skill for AI Agents](doc/AGENT_SKILL_FEATURE.md). Each agent's
program is installed and signed in to on its own; XeFM never sees its
account or its model.

## Key Features

- **AI agent sessions** - Open Claude Code, Codex, GitHub Copilot CLI or Antigravity CLI beside the file manager: it sees the panes and the selection, searches anywhere XeFM can go, and asks you before it copies, moves or trashes a file ([details](doc/AI_AGENT_SESSIONS_FEATURE.md))
- **AI skills** - Your own agent skills run on the selection from a menu, the command palette or a key; ask an agent to write one ([details](doc/AI_AGENT_SESSIONS_FEATURE.md#your-own-skills-xefmskills))
- **xefmctl** - Ask XeFM and drive it from a shell it started, or let an agent do it: read and move the panes, search anywhere XeFM can go, open the viewer or a diff ([details](doc/XEFMCTL_FEATURE.md))
- **Cross-platform** - Native desktop app on **Windows and macOS**; terminal (TUI) app on **Windows, macOS, and Linux**
- **Dual-pane interface** with independent navigation and cross-pane operations
- **Archive browsing** - Navigate ZIP, TAR, and compressed archives as virtual directories
- **SFTP support** - Browse and manage remote servers via SSH with optimized performance
- **AWS S3 support** for cloud storage operations
- **Connect to Server** - Find file servers on the network, browse their shares, and mount one from inside XeFM, with no Finder or Explorer detour (macOS and Windows)
- **Advanced search** with real-time filtering, background processing, and multi-selection bulk operations
- **OS index search** - Search Spotlight (macOS) or Windows Search from the search dialog and work with the hits as a file list ([details](doc/OS_INDEX_SEARCH_FEATURE.md))
- **Favorites & tags** - Bookmark directories and files; read and write the tags your system already keeps, so tags set in Finder show up in XeFM and back ([details](doc/FILE_TAGS_FEATURE.md))
- **Rich built-in viewers** - Syntax-highlighted text, images, Markdown, JSON, and CSV/TSV
- **Compare & sync** - Side-by-side text diff down to the exact characters that changed; recursive directory compare, and a one-step sync (update or mirror) with the whole plan shown before anything is written ([diff](doc/DIFF_VIEWER_FEATURE.md), [sync](doc/DIRECTORY_SYNC_FEATURE.md))
- **Find similar files** - Find duplicates, and images, videos and audio that are the same media resized, re-encoded or retagged ([details](doc/FIND_SIMILAR_FILES_FEATURE.md))
- **Built-in terminal** - In the desktop app, the subshell and terminal programs (`vim`, `less`, a REPL) run inside the XeFM window as sessions that keep running behind the panes; **Screens…** switches between them and the file manager ([details](doc/TERMINAL_FEATURE.md))
- **Themes & visual effects** - Fifteen built-in themes; desktop mode adds moving 3D pictures behind the panes ([video](https://www.youtube.com/watch?v=ZTpk-sUsPIk)), GPU background animations, CRT/phosphor screen effects, and text-reveal animations
- **19 interface languages** - Menus, dialogs, hints and messages follow your OS language ([list](#interface-languages))
- **Four keymap presets** - AFX style (one letter, one command), Orthodox (function keys), OS native (Finder's or Explorer's keys) or Vim style, chosen at first launch ([details](doc/KEYMAP_PRESETS_FEATURE.md))
- **Customizable** - Fully configurable key bindings, settings, and external program launchers; a command palette finds every action by name
- **Extensions** - Install packages that add actions, themes, filters, syntax highlighting and more — [browse the list](https://github.com/crftwr/xefm/wiki/Extensions) — or let an AI agent write one with the XeFM skill
- **XeFM on Android (beta)** - The same XeFM - panes, terminal, SFTP, AI agents, your `config.py` - on Android, made for dual-screen gamepad handhelds such as the AYN Thor and the Retroid Pocket Duo, and usable on a phone or tablet too. It is in a closed test on Google Play - [join the test](doc/XEFM_POCKET_INSTALL_FEATURE.md), or install the APK from the [GitHub Releases](https://github.com/crftwr/xefm/releases/latest) ([details](doc/XEFM_POCKET_FEATURE.md))

## Quick Start

### Installation

Pick the install that matches how you want to run XeFM:

| | Get it from | Gives you |
|---|---|---|
| **Desktop app** — Windows | the **[Microsoft Store](https://apps.microsoft.com/detail/9PK2X44W810V)** | A real installed application, signed by Microsoft: one click, automatic updates, no SmartScreen prompt. No Python needed. |
| **Desktop app** — macOS | the [latest release](https://github.com/crftwr/xefm/releases/latest), or Homebrew: `brew install --cask crftwr/tap/xefm` | A real installed application: own icon, Dock entry, own file permissions. No Python needed. |
| **Terminal app** — Windows, macOS, Linux | [PyPI](https://pypi.org/project/xefm/) | The `xefm` command in any terminal, including over SSH. Needs Python 3.11+. |
| **Terminal app** — macOS, Linux | Homebrew: `brew install crftwr/tap/xefm` | The same `xefm` command, managed by Homebrew. Use PyPI instead if you want to add Python libraries of your own. |
| **Android app** (beta) | the [Google Play closed test](doc/XEFM_POCKET_INSTALL_FEATURE.md), or the APK on the [latest release](https://github.com/crftwr/xefm/releases/latest) | XeFM on Android 10 or later, made for dual-screen gamepad handhelds and usable on a phone or tablet. Play keeps it updated. No Python needed. |

The desktop and terminal apps coexist and share their settings in `~/.xefm/` —
installing both is a perfectly normal setup.

### Desktop app (Windows, macOS)

The desktop packages bundle their own Python, so there is nothing else to install.

**Windows** — install from the
**[Microsoft Store](https://apps.microsoft.com/detail/9PK2X44W810V)**, or run
`winget install --id 9PK2X44W810V --source msstore`: XeFM lands in the Start
menu, updates automatically, and uninstalls from *Settings → Apps*. An unsigned
**portable zip** also ships with every
[release](https://github.com/crftwr/xefm/releases/latest); it needs
[unblocking once](doc/DESKTOP_MODE_GUIDE.md#windows--the-portable-zip).

**macOS** — download `XeFM-<version>-macos.dmg` from the
**[latest release](https://github.com/crftwr/xefm/releases/latest)**, drag
**XeFM** to *Applications*, and launch it from Launchpad or Spotlight. It is
signed with the author's Apple Developer ID. Or let Homebrew install and
upgrade it:

```bash
brew install --cask crftwr/tap/xefm
```

Full install details, including Gatekeeper notes, are in the
**[Desktop Mode Guide](doc/DESKTOP_MODE_GUIDE.md#installing-the-desktop-app-package)**.

> **Use the package, not `xefm --backend gui`** — that path is for developing
> XeFM, not for using it: the Dock / taskbar icon and, on macOS, the file
> permissions get attributed to Python / your terminal instead of to XeFM. See
> [Why not `xefm --backend gui`?](doc/DESKTOP_MODE_GUIDE.md#why-not-xefm---backend-gui).

### Terminal app (Windows, macOS, Linux)

XeFM is on [PyPI](https://pypi.org/project/xefm/). Install it as a tool and run
it — no checkout and no virtualenv to manage:

```bash
pipx install xefm     # or:  uv tool install xefm,  or:  pip install xefm
xefm
```

[pipx](https://pipx.pypa.io) and [uv](https://docs.astral.sh/uv/) keep XeFM in
its own environment while putting the `xefm` command on your PATH; `uvx xefm`
tries it once without installing anything. Python 3.11+ is the only
prerequisite — the install for SSH sessions, remote servers, and
terminal-centric workflows.

On macOS and Linux, Homebrew can install the terminal app instead:

```bash
brew install crftwr/tap/xefm
```

If your `config.py` imports a library XeFM doesn't ship, or you want a Pillow
plugin such as `pillow-heif`, list it in `~/.xefm/requirements.txt` and run
`xefm deps sync` (or Tools → Advanced → Sync Python Packages). That works the same for
every install, the desktop apps included, and survives upgrades. See
[Extra Python Libraries](doc/PYTHON_PACKAGES_FEATURE.md).

**Upgrade with the same tool you installed with** (`pipx upgrade xefm`,
`uv tool upgrade xefm`, `pip install --upgrade xefm`, or `brew upgrade xefm`) — they are not
interchangeable. Details and fixes for common install errors are in the
[User Guide](doc/XEFM_USER_GUIDE.md#upgrading-and-uninstalling).

### From source

Working on XeFM itself? Use a checkout instead:

```bash
git clone https://github.com/crftwr/xefm.git
cd xefm
make venv        # creates .venv with every dependency
make run         # launch XeFM through it, no activation needed
```

`make help` lists the rest — editable install, PuiKit co-development, and the
macOS / Windows app bundles.

### Essential Controls

The first launch asks which of four [keymap presets](doc/KEYMAP_PRESETS_FEATURE.md)
you want: AFX style, Orthodox, OS native or Vim style.
**Tools → Advanced → Keymap…** switches later. These work in all of them:

- **Navigate:** the arrow keys move the cursor, `Enter` opens, `Backspace` goes
  to the parent directory, and `Tab` switches panes
- **Help:** `F1` opens the help dialog with every key of your preset, organized
  by category — no need to memorize
- **Everything else:** the menu bar (`F10`) and the command palette (**Tools →
  Command Palette…**) list every command with its key
- **Remote paths:** open `ssh://hostname/path` or `s3://bucket/path` like any directory

The [Keymap Presets](doc/KEYMAP_PRESETS_FEATURE.md#every-key-side-by-side) page
lists every key of all four side by side.

## Documentation

### User Documentation
- **[Complete User Guide](doc/XEFM_USER_GUIDE.md)** - Comprehensive guide covering all features, configuration, and usage
- **[AI Agent Sessions](doc/AI_AGENT_SESSIONS_FEATURE.md)** - An AI coding agent beside the file manager, your own skills, and the limits XeFM holds it to
- **[The XeFM Skill for AI Agents](doc/AGENT_SKILL_FEATURE.md)** - Let an AI coding agent edit your configuration and write extensions
- **[Configuration](doc/CONFIGURATION_FEATURE.md)** - Complete configuration reference and customization guide
- **[Desktop Mode](doc/DESKTOP_MODE_GUIDE.md)** - Native Windows / macOS desktop app setup and options
- **[Keymap Presets](doc/KEYMAP_PRESETS_FEATURE.md)** - The four keymaps, and every key of each side by side
- **[Interface Language](doc/LOCALIZATION_FEATURE.md)** - The interface in 19 languages, for XeFM and its extensions
- **[Color Schemes & Visual Effects](doc/COLOR_SCHEMES_FEATURE.md)** - Themes, themeable GPU background scenes, and screen effects
- **[Image Viewer](doc/IMAGE_VIEWER_FEATURE.md)**, **[Markdown Viewer](doc/MARKDOWN_VIEWER_FEATURE.md)** & **[JSON / CSV Viewers](doc/JSON_CSV_VIEWERS_FEATURE.md)** - Built-in viewers
- **[Diff Viewer](doc/DIFF_VIEWER_FEATURE.md)** & **[Batch Rename](doc/BATCH_RENAME_FEATURE.md)** - File / directory diffs and regex-based multi-file renaming
- **[SFTP Support](doc/SFTP_SUPPORT_FEATURE.md)** - Remote server access via SSH with file operations and search
- **[AWS S3 Support](doc/S3_SUPPORT_FEATURE.md)** - Cloud storage integration and S3 bucket management
- **[Connect to Server](doc/CONNECT_TO_SERVER_FEATURE.md)** - Mount SMB / WebDAV shares, and disconnect or eject volumes, without leaving XeFM
- **[Archives](doc/ARCHIVE_FEATURE.md)** - Create, extract, and browse archives as directories
- **[Migemo Search](doc/MIGEMO_SEARCH_FEATURE.md)** - Japanese matching from typed romaji in incremental search
- **[Search Animation](doc/SEARCH_ANIMATION_FEATURE.md)** - Advanced search features and visual feedback
- **[Folder Tabs](doc/FOLDER_TABS_FEATURE.md)**, **[Quick View](doc/QUICK_VIEW_FEATURE.md)** & **[Command Palette](doc/COMMAND_PALETTE_FEATURE.md)** - Several places per pane, a live preview in the other pane, and every action by name
- **[Searching the OS Index](doc/OS_INDEX_SEARCH_FEATURE.md)** & **[File Lists](doc/FILE_LIST_IMPORT_FEATURE.md)** - Spotlight / Windows Search results, or any tool's list of paths, as a pane
- **[Find Similar Files](doc/FIND_SIMILAR_FILES_FEATURE.md)** - Identical files and similar images, videos and audio
- **[Terminal](doc/TERMINAL_FEATURE.md)** & **[xefmctl](doc/XEFMCTL_FEATURE.md)** - Terminal sessions and screens, and XeFM from the shell
- **[Extension Packages](doc/EXTENSIONS_FEATURE.md)** - Install, upgrade and write extensions

Every feature guide is listed at the end of the [User Guide](doc/XEFM_USER_GUIDE.md#feature-documentation).
Recipes and community extensions are collected on the **[XeFM wiki](https://github.com/crftwr/xefm/wiki)**.

### Developer Documentation
- **[Project Structure](doc/dev/PROJECT_STRUCTURE.md)** - Repository layout and where things live
- **[Path Polymorphism System](doc/dev/PATH_POLYMORPHISM_SYSTEM.md)** - Storage-agnostic architecture and extensibility
- **[Navigation System](doc/dev/NAVIGATION_SYSTEM.md)** - Core navigation implementation
- **[External Programs](doc/dev/EXTERNAL_PROGRAMS_SYSTEM.md)** - Program integration system

## Archive Virtual Directory Browsing

Press `Enter` on an archive file (`.zip`, `.tar`, `.tar.gz`, `.tgz`, `.tar.bz2`,
`.tar.xz`) to browse it as if it were a regular directory — no extraction
needed. Navigate nested directories, view files, search by name or content, and
copy files out as from any directory; `Backspace` leaves the archive.
**File → Create Archive…** and **File → Extract Archive…** make and unpack
one. See the
[Archive Feature Guide](doc/ARCHIVE_FEATURE.md).

## Built-in File Viewers

Press `Enter` on a file to view it. XeFM picks the right viewer
for the file type: syntax-highlighted text (20+ formats, line numbers, wrapping,
in-file search), images with zoom / pan (inline in iTerm2 / kitty / sixel
terminals and in desktop mode), and *rendered* views for Markdown, JSON, and
CSV/TSV, each with a key to switch to the raw text. All viewers work on local files, inside
archives, and on remote SFTP / S3 paths without extraction or download.

![Text viewer](doc/images/text-viewer.jpg)

| Markdown | JSON / JSONL | CSV / TSV |
|:---:|:---:|:---:|
| <img src="doc/images/markdown-viewer.jpg" width="280"> | <img src="doc/images/json-viewer.jpg" width="280"> | <img src="doc/images/csv-viewer.jpg" width="280"> |
| Rendered headings, lists, code, and links | Collapsible, syntax-colored tree (`.json`, `.jsonl`, `.ndjson`) | Column-aligned table grid (`.csv`, `.tsv`) |

![Image viewer](doc/images/image-viewer.jpg)

## Themes & Visual Effects

XeFM ships fifteen built-in themes. Pick one from the **View → Theme** menu — your choice is remembered across restarts. Define your own in `~/.xefm/config.py` and they appear in the picker alongside the built-ins.

| | | |
|:---:|:---:|:---:|
| <img src="doc/images/theme-dark.jpg" width="260"><br>**Dark+** | <img src="doc/images/theme-monokai.jpg" width="260"><br>**Monokai** | <img src="doc/images/theme-dracula.jpg" width="260"><br>**Dracula** |
| <img src="doc/images/theme-nord.jpg" width="260"><br>**Nord** | <img src="doc/images/theme-solarized.jpg" width="260"><br>**Solarized** | <img src="doc/images/theme-gruvbox.jpg" width="260"><br>**Gruvbox Dark** |
| <img src="doc/images/theme-light.jpg" width="260"><br>**Light+** | <img src="doc/images/theme-solarized-light.jpg" width="260"><br>**Solarized Light** | <img src="doc/images/theme-sci-fi.jpg" width="260"><br>**Sci-Fi** |
| <img src="doc/images/theme-cyber.jpg" width="260"><br>**Cyber** | <img src="doc/images/theme-segment-lcd.jpg" width="260"><br>**Segment LCD** | <img src="doc/images/theme-shinagawa.jpg" width="260"><br>**Shinagawa** |

Four more, **Earth**, **Blocks**, **Crystal** and **Pelagic**, put a slowly moving 3D
picture behind the panes: the planet from orbit, a field of dark metal columns, a
macro study of crystals in black rock, and open water full of jellyfish, seen
from below. The picture is drawn by the desktop app; a terminal shows their
palette alone. Watch the first three on YouTube:

<a href="https://www.youtube.com/watch?v=ZTpk-sUsPIk">
  <img src="doc/images/theme-picture-video.jpg" alt="Earth, Blocks and Crystal themes behind the XeFM panes: play the video on YouTube" />
</a>

In desktop mode a theme can also carry **visual effects** the GPU renders behind
and over the interface: background animations (`starfield`, `rain`, `hologram`,
…), CRT / phosphor screen post-effects, text-reveal animations, and translucent
surfaces. Effects are pure theme data — a custom theme can mix and match them,
and terminal mode ignores them. See
[Color Schemes & Visual Effects](doc/COLOR_SCHEMES_FEATURE.md).

## Built-in Terminal & Screens

The desktop app has a terminal of its own. **Tools → Go to Terminal** opens your
shell in it, in the active pane's directory, and so does every program marked
`'terminal': True` (`vim`, `less`, a REPL). Each one is a *terminal session*
on a *screen* of its own, and it keeps running while you go back to the panes.
**Tools → Switch Screen** goes between the file manager and the session you
used last, and while sessions run, tabs under the menu bar show them all -
the file manager first - on every screen. A viewer you opened stays open
while you visit a terminal, so you can compare the two by switching back and
forth.

In the terminal app, XeFM hands its own terminal to the shell or program and
waits until it exits. See [Terminal](doc/TERMINAL_FEATURE.md).

## Sub-shell Mode

The subshell's environment describes the current panes and selection
(`XEFM_LEFT_DIR`, `XEFM_THIS_DIR`, `XEFM_LEFT_SELECTED`, …); type `exit` to
return to XeFM. The full variable list is in the
[User Guide](doc/XEFM_USER_GUIDE.md#sub-shell-mode).

In the subshell, or any shell XeFM started, `xefmctl` asks XeFM about the panes
as they are now and acts on them:

```bash
xefmctl pane selected           # the items selected in the active pane
xefmctl pane cd ~/src           # point the active pane at a folder
xefmctl find-files '*.md' .     # search anywhere XeFM can go, SSH and S3 included
xefmctl view README.md          # open a file in XeFM's viewer
```

`xefmctl help` lists every command. See [xefmctl](doc/XEFMCTL_FEATURE.md).

## Command Line Options

These apply to the terminal install and to source checkouts (where every command
also works as `python3 -m xefm …`); the desktop packages take no arguments.

```bash
xefm                                    # terminal mode (the default)
xefm --left /path/a --right /path/b     # startup directories
xefm --backend gui                      # desktop window — development path only
```

The full flag set is `--backend {tui,curses,gui,macos,windows}`, `--left DIR`,
`--right DIR`, `--version`, and `--help`. Backend details are in the
[Desktop Mode Guide](doc/DESKTOP_MODE_GUIDE.md#choosing-the-backend).

## Interface Languages

XeFM shows its menus, dialogs, key hints and messages in the language of your
OS, or in the one `LANGUAGE` in `config.py` names. It speaks 19 languages:

English, 日本語 (Japanese), 简体中文 (Chinese, Simplified), 繁體中文 (Chinese, Traditional), 한국어 (Korean), Español, Français, Deutsch, Português (Brasil), Русский (Russian), Italiano, Nederlands, Polski, Türkçe, Українська (Ukrainian), Svenska, Tiếng Việt, Bahasa Indonesia, ไทย (Thai).

Japanese has been reviewed; the other languages were drafted by machine, so
some wording may read unnaturally. Corrections are very welcome — open an
[issue](https://github.com/crftwr/xefm/issues), or send a pull request that
edits `xefm/locales/<language>.toml`. The Tip of the Day and the action help
pages are in English and Japanese so far. See
**[Interface Language](doc/LOCALIZATION_FEATURE.md)**.

## Configuration

XeFM is highly configurable through `~/.xefm/config.py` — themes and visual
effects, key bindings, external programs and file associations, favorite
directories, and behavior settings. Open it with **Tools → Edit Configuration…**
in the menu bar, or edit the file directly. See the
**[Configuration Feature Guide](doc/CONFIGURATION_FEATURE.md)**.

## Extensions

Extension packages add actions, event hooks, themes, sort orders, filters,
picture formats, locations or syntax highlighting without touching
`config.py`, and install, upgrade and uninstall as one unit:

```bash
xefm ext install github:crftwr/xefm-extensions/compute-hash
xefm ext list
```

In the desktop apps, use **Tools → Advanced → Install Extension…** instead.
The wiki's **[Extensions](https://github.com/crftwr/xefm/wiki/Extensions)**
page lists what is available — the official packages in
[crftwr/xefm-extensions](https://github.com/crftwr/xefm-extensions), from
hashes and line counts to presigned S3 links and a classic blue theme, and the
community's.
To write your own, see [Extension Packages](doc/EXTENSIONS_FEATURE.md) — or
give an AI coding agent [the XeFM skill](doc/AGENT_SKILL_FEATURE.md) and ask
it for the feature. The extension API is a Preview, so the format may still
change.

## Troubleshooting

- *"Windows protected your PC"* when launching the portable `XeFM.exe` — the zip is not code-signed; click **More info** → **Run anyway**, or [unblock the zip](doc/DESKTOP_MODE_GUIDE.md#windows--the-portable-zip) before extracting. The [Microsoft Store](https://apps.microsoft.com/detail/9PK2X44W810V) install is signed and never shows this prompt
- *"XeFM cannot be opened because the developer cannot be verified"* on macOS — right-click `XeFM.app` in *Applications* and choose **Open**, then confirm once
- Install problems (`command not found`, `externally-managed-environment`, upgrade errors) — see [Installation troubleshooting](doc/XEFM_USER_GUIDE.md#installation-troubleshooting)

More in the [User Guide](doc/XEFM_USER_GUIDE.md#troubleshooting) and the [Desktop Mode Guide](doc/DESKTOP_MODE_GUIDE.md#troubleshooting).

## Contact & Support

- **GitHub Issues**: [Report bugs or request features](https://github.com/crftwr/xefm/issues)
- **GitHub Discussions**: [Ask questions and show what you have built](https://github.com/crftwr/xefm/discussions)
- **Wiki**: [Recipes and community extensions](https://github.com/crftwr/xefm/wiki)
- **Microsoft Store**: [XeFM on the Store](https://apps.microsoft.com/detail/9PK2X44W810V) — the Windows desktop app
- **PyPI**: [pypi.org/project/xefm](https://pypi.org/project/xefm/) — released versions (`pipx install xefm`)
- **Author's X (Twitter)**: [@crftwr](https://x.com/crftwr)

## License

MIT License - see [LICENSE](LICENSE) file for details.
