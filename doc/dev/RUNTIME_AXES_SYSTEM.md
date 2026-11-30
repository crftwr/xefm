# How XeFM tells one way of running from another

XeFM runs as a terminal app, as a desktop app on macOS and Windows, in a
browser, and on Android. Code that behaves differently between them asks one
of four kinds of question. This page says which, so a new difference goes to
the right one and the number of "modes" stays small.

## 1. Inside a terminal or not - `in_terminal()`

The one axis XeFM keeps of its own (`xefm.backend_detector.in_terminal`,
published as `xefm.user_api.in_terminal`, Preview).

- **True** - terminal mode (the VT backend, or curses by name). A program that
  needs a terminal (`'terminal': True`, a subshell, the diff tool) is handed
  this terminal while it runs; the terminal draws in its own font; only the
  keys a terminal can deliver arrive, so the keymaps leave out chords like
  Ctrl-Shift-P and Command-Enter.
- **False** - XeFM draws in a window of its own: the desktop app, a browser,
  Android. Such a program runs in a terminal session inside XeFM; output of a
  background program goes to the log pane.

It is decided from the backend's name (`XEFM_BACKEND`, `--backend`) before any
backend exists, because `config.py` reads it at load time - which is also why
it is not a backend capability. It is about where the process sits, not about
what the surface can draw.

## 2. What the surface can do - PuiKit capabilities

Asked of `backend.capabilities` once the backend exists, never of a backend
name or an OS:

| Question | Capability / call |
|---|---|
| Can XeFM change the font size? (View > Font Size) | `fonts` |
| Is there touch, a second screen, a physical keyboard? (the control panel) | `touch`, `multi_window`, `screen_frames()`, `hardware_keyboard()` |
| Can a URL or file be handed to the OS? | `os_open` / `open_url` |

## 3. What the machine has - look for it

OS differences are asked as "is the program or the feature there", not "which
OS is this": `shutil.which("xdg-open")`, `shutil.which("code")` (the
`TEXT_EDITOR` default, `default_text_editor()`), `os.getxattr` (tags),
`/proc/self/fd` (file users), `/bin/sh` vs `/system/bin/sh`. An OS name stays
where the knowledge really is the OS's: Finder tags on macOS, the Recycle Bin
on Windows, a platform's key idioms (Command on macOS).

## 4. How XeFM was installed - `updates.install_kind()`

pip, Homebrew, the DMG, the Windows zip, the Microsoft Store (MSIX). It
decides whether Check for Updates is offered and what the MSIX sandbox allows
(`remote_server`). It stays inside those modules; nothing in the UI asks it.
A Google Play build would add one kind there.

## Not axes

- **Desktop vs mobile.** A touch laptop and a tablet with a keyboard defeat
  any such switch; ask the capabilities in section 2.
- **The backend's name** outside the startup tables (`_BACKENDS`,
  `_WINDOWED_BACKENDS` in `app.py`, `_DESKTOP_BACKEND_NAMES` here).

## `is_desktop_mode()`

The older name for "not in a terminal", stable API since API_VERSION 1. It
had come to stand for four questions - in a terminal, fonts, deliverable keys,
desktop applications exist - and Android, a window without desktop
applications, answered them differently. XeFM itself no longer calls it.
It is to be removed (`doc/dev/STABLE_API_PLAN.md` section 9): once
`in_terminal()` is stable, `is_desktop_mode` is marked
`@deprecated("use in_terminal() instead")`, kept for at least one minor
release, then removed with an `API_VERSION` bump.
