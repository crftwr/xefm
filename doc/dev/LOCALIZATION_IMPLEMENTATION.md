# Localization — Implementation

How XeFM and its extensions show text in more than one language (#882,
Discussion #882). User-facing: [LOCALIZATION_FEATURE.md](../LOCALIZATION_FEATURE.md).
Translation style: [TRANSLATION.md](TRANSLATION.md), "UI text".

## Model

- **IDs, English in `en.toml` only.** Code names text by an ID; the English
  lives in `locales/en.toml` and nowhere else, each other language in
  `locales/<tag>.toml` keyed by the same IDs. Rewording English is an edit to
  `en.toml`, never to code.
- **One ID per place used.** `[menu]` `file.copy_to_other_pane` and
  `context.item.copy_to_other_pane` are two IDs even though the English is
  the same, so each place can be translated for where it stands. The ID says
  where the text appears, which is what a translator needs to know.
- **Kinds are tables.** `menu`, `button`, `title`, `label`, `action`, `message`,
  `prompt` (`i18n.KINDS`). Each has one style rule, so a translator decides per
  kind rather than per word. The kind is part of the lookup: `tr.menu(id)`
  reads `[menu]`.
- **English is the fallback.** A language without an entry shows the English;
  an ID that `en.toml` lacks shows the ID. The checks keep the latter from
  shipping.

The decisions and the alternatives weighed (English text as the key, gettext,
recording the source English beside each translation) are in Discussion #882.

## Files

| File | What |
|---|---|
| `xefm/i18n.py` | language resolution, `Translator`, `Text`, the `ids` marker, `action_id`, the checks, git-based staleness |
| `xefm/locales/en.toml` | the core's English |
| `xefm/locales/ja.toml` | the core's Japanese |
| `tools/check_locales.py` | `make check-locales`: the checks plus staleness |
| `test/test_i18n.py` | the checks as tests, the Japanese app, an extension's catalogs |

`pyproject.toml` ships `locales/*.toml` as package data and `MANIFEST.in` puts
it in the sdist.

## Language

`LANGUAGE` in `config.py` (`'auto'`, the default, or a tag). `i18n.set_language`
resolves it — `'auto'` through `system_language()`: `LC_ALL` / `LC_MESSAGES` /
`LANG` (and GNU `LANGUAGE` beside a real locale), then CoreFoundation's
`CFLocaleCopyPreferredLanguages` on macOS and `GetUserDefaultUILanguage` on
Windows, then English. `XeFMApp.__init__` calls it before the first menu is
built, `reload_config` before the menu is rebuilt. Each call bumps a
generation, and every `Translator` re-reads its catalogs on next use, so a
reload also picks up a catalog edited meanwhile.

`i18n.normalize` puts a tag in BCP 47 case (`pt-BR`, `zh-Hant-TW`) and
gives Chinese its script when only a region names it - `zh_TW` / `zh-HK` →
`zh-Hant`, `zh_CN` / `zh` → `zh-Hans` - because its catalogs are by script.
A tag then falls back through its prefixes: `zh-Hant-TW` reads `zh.toml`,
`zh-Hant.toml`, then `zh-Hant-TW.toml`, each over the one before. `en` reads
nothing but `en.toml`.

Shipped: `ja` (reviewed), `zh-Hans`, `zh-Hant`, `ko`, `es`, `fr`, `de`,
`pt-BR`, `ru`, `it`, `nl`, `pl`, `tr`, `uk`, `sv`, `vi`, `id`, `th`
(machine-drafted, each file's header says so). Thai has no spaces between
words; the menus are single lines, and a description wraps where the text
layer can break it.
`test_every_language_builds_the_menus_without_a_bare_id` builds the real app
in every one.

`test/conftest.py` stubs `system_language` to English (keeping the real one as
`i18n.real_system_language`), so a runner whose OS is Japanese builds English
apps.

## Text

`Translator.lookup(kind, id, default=None, **values)` returns a `Text`: a `str`
of the shown text with `.english` beside it. The menu reads `.english` for the
mnemonic (below). Values fill both with `str.format`. A translation using a
field its English lacks is dropped at load, and one that fails to format falls
back to the English, each logged once. `default` is the English when
`en.toml` has none — an extension's manifest label.

## What is translated now

Round one covers the menus and the action descriptions:

- **Menus.** Every `MenuItem` label and `Menu` title in `app.py` is
  `_tr.menu("<place>.<item>")`: `file.*`, `edit.*`, `go.*`, `select.*`,
  `view.*`, `tools.*`, `help.*`, `context.item.*`, `context.dir.*`. Labels
  that were composed from a value got one ID per value
  (`file.move_to_trash` / `file.move_to_recycle_bin`, `view.search_spotlight` /
  `view.search_windows_search`), because each OS has its own word in each
  language. Menus listed from data (sort modes, layouts, extras) translate
  their built-ins by tables of IDs marked with `_ids.menu(...)`
  (`_SORT_MENU_IDS`, `_LAYOUT_MENU_IDS`, `_EXTRA_MENU_IDS`); a config's or an
  extension's own entries show their label.
- **Action descriptions.** `[action]` holds every built-in's one-line
  description, keyed `i18n.action_id(name, context)`: the name when it is
  already qualified (`file_diff.next_block`), else `<context>.<name>`
  (`filer.copy_files`, `dir_diff.copy_files`). `actions._a` reads the English
  from `en.toml` at import (`i18n.read_source`) into `Action.description`,
  which stays English for the CLI, `xefmctl` and `ctx.actions()`.
  `XeFMApp._action_description` translates it where the screen shows it: the
  palette's detail line and the action's help page.

- **The help dialog** (round 2). `XeFMApp._HELP_SECTIONS` holds IDs:
  `_ids.title("help.section.<name>")` per section and
  `_ids.action("help.<action>")` per row - worded apart from the action
  descriptions, so their own IDs (`help.delete_files.recycle_bin` per OS, as in
  the menu). `_help_markdown` translates them; the config's and the skills'
  sections stay in their author's words. The column headers, the markers
  legend, the archive section and the facts on an action's page
  (`action_page.*`) are IDs too.

- **Dialogs** (round 2). `dlg.<method>.<role>` per place, under the kind
  that fits: `[title]`, `[label]` (an input's prompt), `[button]`, `[prompt]`
  (the question) and `[message]`. A dialog reports the pressed button as the
  object it was given, so a translated `Text` comes back with its `.ident`;
  compare with `i18n.is_button(label, "dlg....button.ok")`, which matches the
  ident, or the English or translated text when a caller (a test, a remote
  command) passes a plain string. Texts that vary in count or OS get one ID
  each (`confirm_quit.sessions_one` / `_many`, `confirm_op.trash` /
  `trash_recycle_bin`), never an English fragment spliced into a template.
  The questions XeFM asks on an agent's behalf (`xefmctl`, `remote_dispatch`)
  are whole sentences per case - `xefmctl.ask.read_folder`,
  `xefmctl.ask.session_command_in` - with the asker and the paths as values,
  never an English verb phrase spliced into "{asker} wants to ...". What goes
  back to the agent (a refusal's `note`) stays English: a program reads it.

- **Key hints** (round 2). A hint part's words are `[label]` IDs,
  `hint.<module>.<word>` (`hint.filer.copy_files` for the status bar's
  `_HINTS` table, `hint.isearch.*`, `hint.terminal.*`), the counts as values
  (`hint.diff_viewer.rows` = `{count} rows`). A dialog's hint line kept as a
  class attribute is a `hint_bar.per_language` descriptor, rebuilt on every
  read, so it is in the language in force rather than the one at import; a
  label a caller passes (`remove_label=`, `accept_label=`) is an ID at the
  call, its default looked up when the dialog is made. The status bar's cache
  is dropped with the keymap's, which a config reload rebuilds after setting
  the language. A viewer's own key list (the image viewer's help) is still
  English? No longer: the image viewer's help rows are `viewer_help.image.*`.

- **Widget text** (round 2). What a dialog or viewer draws itself - a
  title, a placeholder, a row, a task's name - is an ID at the place it is
  made, never at import: a class attribute is a `per_language` descriptor, a
  module constant a function. Data that the CLI, the API or a config also
  reads keeps its English and gains a shown form beside it:
  `Option.label_id` / `flag_id` / `choice_ids` (`shown_label`, `shown_flag`,
  `choice_label`; `Option.key` stays the English initial, so the keys do not
  move with the language), `attributes.shown_label`, `sort_keys.rows()`
  (built-in labels; a config's own label wins), `keymap_presets.shown_label`
  / `shown_description`, `similar_scan.shown_label`. A button a handler
  compares is a `_tr.button` and compared with `is_button`. A task's busy
  label is a `[label]` too (`task.busy.*`).

- **Log messages** (round 2). `log_info` takes `_tr.message("log.<method>.<words>", ...)`
  (file operations: `op.*`); the pane shows the translation and the event
  log - what tests, tools and agents read - gets `i18n.english(message)`.
  For that to hold through composition, `lookup` fills the English with each
  value's English, and `i18n.join` joins translated parts keeping theirs. A
  count that changes the English picks one of two IDs (`..._one` /
  `..._many`); `uses_in_source` counts both literals of
  `tr.message("a" if n == 1 else "b")`. Verbs passed around as English keys
  (`"Copy"`, `"Trash"`) are shown through `file_operations.shown_verb`.

- **Long-form text** (round 2). The Tip of the Day is `[tip]`
  (`tip.<slug>.title` / `.body`; `tips._TIP_IDS` keeps the order, `tips.TIPS`
  the English) and an action's help-page explanation is `[details]` keyed by
  the action's name (`actions._DETAILS` reads it from `en.toml`; the page
  translates it only when the action's details are that English, so a
  same-named action elsewhere keeps its own). Both are `i18n.PARTIAL_KINDS`:
  a catalog may leave entries out and they show in English. `check_locales`
  does not report them missing, and the release's parity test exempts them -
  but what a catalog has is still checked (placeholders, unknown IDs,
  staleness). Every catalog has both now (Japanese reviewed, the others
  machine-drafted).

## Mnemonics

PuiKit's menus take an item's mnemonic from its label's first letter (Alt+F →
File). That still works for a translation in a cased script - Latin,
Cyrillic, Greek: Spanish Archivo is Alt+A, as Spanish menus are. A label in an
uncased script (Japanese, Chinese, Korean: `c.lower() == c.upper()` for its
first character) has no letter to type, so `menu_when.MenuItem.__post_init__`
sets `mnemonic` to the first letter of `label.english`.

Two titles of one menu bar sharing a first letter would leave the second
unreachable by Alt (`mnemonic_index` opens the first match). A `[menu]` entry
then marks another letter Windows-style, `"Ay&uda"`: `i18n.take_mnemonic`
strips it (`&&` is a literal `&`) into `Text.mnemonic`, which
`menu_when.MenuItem` prefers. PuiKit 1.36.0 treats a mnemonic the label
contains as standing where it is (`Ay&uda` in Win32, no `(U)` suffix); 1.35.0
still opens by it, drawn as `Ayuda(U)`.
`test_every_menu_bar_title_opens_by_its_own_letter` holds every language to
distinct bar letters. PuiKit 1.35.0 (`MenuItem.mnemonic`) matches on it and draws it the
Windows way — `ファイル(F)`, `コピー(C)…` — in the drawn menu, marks it with `&` in
Win32 menus, and ignores it on macOS. `menu_when.MenuItem` declares the field
itself, so an older PuiKit still accepts it and just draws no letter.

## Extensions

- **Catalogs** in `<package>/locales/`, like the core's.
- **Code** asks `extension(__name__).tr` (`ExtensionHandle.tr`,
  `extensions.translator_for(root)`, one `Translator` per package root).
- **Manifest text** keeps its English in the manifest. Its translation is
  `[menu] <action name>` for a `[contributes.menus]` label and
  `[action] <action name>` for a description. `XeFMApp._owner_translator`
  finds the contributing package from `extension_report.owners` and looks the
  text up with the manifest's English as `default`. config.py's own
  `MENU_ITEMS` and `ACTIONS` are shown as written.
- **`xefm ext check`** (`extensions.check_locales`): errors for an ID the code
  uses that `en.toml` lacks and for broken entries; warnings for unused IDs,
  untranslated text and, in a git checkout, stale translations.

## The checks

`i18n.uses_in_source` reads the IDs code asks for from the AST: every
`<x>.<kind>("literal")` call whose receiver is named `tr`, `_tr`, `ids` or
`_ids` (`TRANSLATOR_NAMES`), so `ctx.message("hi")`, an API that shares a
kind's name, is not one. A non-literal ID cannot be checked: write the IDs out
with `ids.<kind>(...)` where one is chosen at run time.

`i18n.check_locales(locales, wanted, defaults=...)`:

- error: an ID in `wanted` that `en.toml` lacks and `defaults` does not cover;
  an unreadable or malformed entry; a catalog not named for a language; a
  translation using a field its English lacks
- warning: an `en.toml` ID nothing wants; a translated ID `en.toml` lacks; a
  wanted ID a language does not translate

The core's test treats the warnings for `menu`, `title`, `label` and `action`
as failures: those kinds are translated completely. The others join that list
as their round lands.

## Stale translations

An ID outlives a change to its English, so a translation can go stale with
nothing failing. `i18n.stale_translations(locales)` compares `git blame
--line-porcelain` of `en.toml` and each `<tag>.toml`, per `(kind, id)` line: a
translation is stale when its English line was committed after it. A line not
yet committed counts as newer than any commit (as `tools/check_translations.py`
counts a doc edit in progress), so retranslating clears it before the commit,
and a catalog not yet added to git counts as all new. Outside a work tree — an
installed extension — it returns `None` and nothing is compared.

It runs in `make check-locales` and `xefm ext check`, not in the test suite: a
release test runs from an sdist, which has no history.

## At release

Every language translates every ID ("translate all every time"), so a
release must not ship one that lags. `make tag` runs `make check-locales
STRICT=1` after the preflight - any warning fails it: an untranslated or
unused ID, or a translation older than its English - and then the release
test, where `test_every_catalog_covers_exactly_the_english_ids` holds each
catalog to en.toml's exact set of `(kind, id)` in every guest.

## Adding text

1. Pick the kind and an ID for the place: `tr.message("archive.extracted",
   count=n)`.
2. Add the English to `en.toml` under `[message]`.
3. Add the translation to `ja.toml` (or leave it: English shows until then).
4. `python -m pytest test/test_i18n.py`, then `make check-locales`.

Changing an English string: edit `en.toml`, then update `ja.toml`'s entry —
`make check-locales` lists it as stale until you do.
