# Tip of the Day — Implementation

Issue #261. Two new modules plus a small wiring in `app.py`.

## Modules

- **`xefm/tips.py`** — the content. `TIPS` is a tuple of `(title, body)`
  pairs; bodies are Markdown and may reference key bindings as `{key:action}`
  placeholders. `render_tip(index, resolve)` produces the final Markdown
  (`### title` + body), resolving each placeholder through `resolve` — the app
  passes `XeFMApp._keys_label`, the same live-keymap labeler the help dialog
  uses, so tips always quote the user's actual keys. `referenced_actions()`
  exists for the tests. The index is taken modulo `tip_count()` everywhere, so
  the list can grow or shrink between versions without invalidating a saved
  rotation position.

- **`xefm/tips_dialog.py`** — `TipsDialog`, the standard XeFM modal shape
  (a `Widget` pushed as a Panel layer; `sort_dialog.py` is the template). Body
  is a PuiKit `MarkdownView` (`set_source` on navigation resets the scroll),
  the opt-out is a PuiKit `Checkbox`, footer is the usual muted hint line plus
  a right-aligned position counter. Fixed box size — tips differ in length and a
  box that resized on every ←/→ would jitter; the body scrolls instead. On
  close it reports `(index, dont_show)` through `on_result` and touches no
  storage itself.

## App wiring (`app.py`)

- `show_tips()` — opens the dialog at the persisted rotation index, with
  `rotation=self._tip_rotation()` and `reference=self._tip_reference`; wired to
  **Help ▸ Tip of the Day…** and used by startup.
- `_tips_closed(index, dont_show)` — the `on_result` handler; persists
  `tips.index = (index + 1) % tip_count()` and `tips.enabled = not dont_show`.
  Best-effort, like the other state writes.
- `_maybe_show_startup_tip()` — called from `run()` after the first render
  (not `__init__`, so tests constructing `XeFMApp` directly never get a
  surprise layer). Returns quietly unless `tips.enabled` (default `True`) and
  `tips.last_shown` differs from today's local date; writes the date *before*
  opening, so a same-day relaunch stays quiet regardless of how the dialog is
  closed.

## Which tips show (#1155)

`tips.NEEDS` maps a tip's title ID to the needs it has — one name per feature
the tip is about (`agents`, `cli`, `os_index`, `touch`, `gamepad`,
`two_screens`, …). `tips.rotation(has)` is the indices of the tips whose needs
`has` answers true, still in the whole list's order, so the persisted
`tips.index` means the same tip whatever is left out. `XeFMApp._TIP_NEEDS`
answers each need with a capability-style check (a backend capability, the
install kind through `updates.has_cli()` / `fetches_code()`, whether
`os_index.engine()` has an engine, whether the log moved to the control
panel's Activity screen, …). A need it does not know, or one whose check
raises, leaves the tip out and logs a warning. The dialog steps through the
rotation and its counter counts it; it opens at the first rotation tip at or
after `tips.index`.

XeFM Pocket's own tips (touch bar, tap/press, typing, Back, gamepad, two
screens) need `touch`, `gamepad` or `two_screens`, so a desktop never shows
them. They are English only for now (tips are a partial kind, `i18n.PARTIAL_KINDS`).

## How a tip names an action

`render_tip(index, resolve, reference)`: `reference(action)` returns Markdown
used verbatim and wins over `resolve` (which is wrapped in backticks). The app
passes `_tip_reference`, which joins three parts through `[label]` templates
(`tips.ref.keys`, `tips.ref.buttons`, `tips.ref.menu`, `tips.ref.both`):

- the keyboard keys bound to the action (first context that binds it, the
  filer first, like `_keys_label`);
- the gamepad buttons bound to it (`keymaps.gamepad.is_button`), only when
  `_has_gamepad()`;
- its menu bar path, from `menu_when.path_to(menu_bar.menu, action)`. Every
  menu item built from an action carries it: `_menu_shortcut` returns a
  `menu_when.Shortcut` (a `str` holding the action, empty when unbound), and
  `MenuItem` takes its `action` from it.

Buttons show by letter (`keymaps.gamepad.set_letters`, called from
`_apply_gamepad`; `format_key_for_display` asks `gamepad.letter`). The F1
help's Key(s) cell (`_help_keys_cell`) puts `tips.ref.buttons` after each
button too, so `B` the button and `B` the key differ there:
"`Space` key / `X` button and `Select ▸ Toggle Selection` in menu bar";
an action in none of them reads `—`.

## State keys (state DB, `state_manager`)

| Key | Meaning |
| --- | --- |
| `tips.enabled` | Startup dialog on/off (the checkbox, inverted). Default `True`. |
| `tips.index` | Next unseen tip. Advanced past the last tip *viewed* on close. |
| `tips.last_shown` | ISO date of the last startup showing (once-per-day gate). |

There is no config-file switch: the opt-out is app-written state, and the
dialog itself (opened from the menu) is the UI to flip it back.

## Adding a tip

Append a `(title, body)` pair to `TIPS`, before the closing GitHub tip. Keep
the Welcome tip first — a fresh install starts at index 0 — and once a release
has shipped the list, **append only, never reorder**: the persisted `tips.index`
points into this list, so reordering makes a returning user see repeats or
skips. Only reference `{key:action}` for actions that are
**bound in the template keymap** (`xefm/_config.py` `KEY_BINDINGS`); actions
shipped unbound must be in the menu bar (its path is then the reference), or
described in words, or they render as `—`. A tip about a feature some XeFM
lacks gets an entry in `tips.NEEDS`.
`test_tips_dialog.py::test_all_referenced_actions_are_bound_by_default`
enforces this.

## Tests

`test/test_tips_dialog.py` — content checks (rotation size, Welcome first,
placeholder resolution, template-keymap coverage) and app-integration tests via
MemoryBackend + a temp state DB (navigation and wrapping, rotation
persistence, the opt-out round-trip, checkbox click, once-per-day startup).
`test/test_tips_needs.py` — `NEEDS` and the rotation, `menu_when.path_to` /
`Shortcut`, the reference format (keys, buttons with a gamepad, menu only,
unbound), and what a desktop and a touch device leave out.
