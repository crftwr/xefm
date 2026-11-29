# Interface Language

English \| [日本語](LOCALIZATION_FEATURE.ja.md)

XeFM's menus and action descriptions can be shown in your language, and
extensions can ship their own translations too. The language follows your OS
unless you choose one.

| Language | `LANGUAGE` |
|---|---|
| English | `'en'` |
| 日本語 (Japanese) | `'ja'` |
| 简体中文 (Chinese, Simplified) | `'zh-Hans'` |
| 繁體中文 (Chinese, Traditional) | `'zh-Hant'` |
| 한국어 (Korean) | `'ko'` |
| Español (Spanish) | `'es'` |
| Français (French) | `'fr'` |
| Deutsch (German) | `'de'` |
| Português do Brasil (Portuguese, Brazil) | `'pt-BR'` |
| Русский (Russian) | `'ru'` |
| Italiano (Italian) | `'it'` |
| Nederlands (Dutch) | `'nl'` |
| Polski (Polish) | `'pl'` |
| Türkçe (Turkish) | `'tr'` |
| Українська (Ukrainian) | `'uk'` |
| Svenska (Swedish) | `'sv'` |
| Tiếng Việt (Vietnamese) | `'vi'` |
| Bahasa Indonesia (Indonesian) | `'id'` |
| ไทย (Thai) | `'th'` |

The Japanese translation is reviewed; the others were drafted by machine and
are waiting for native speakers' corrections - an issue or a pull request on
`xefm/locales/<language>.toml` is welcome.

## What is translated

In this release:

- the menu bar, its submenus, and the context menus of a file and of a folder
- the one-line description of each action, which the **Command Palette** and an
  action's help page show
- the **Keyboard Shortcuts** help, and the facts on an action's help page
  (its keys, what it needs, where it is defined)
- the titles, buttons, questions and most messages of XeFM's dialogs: the
  confirmations before a copy, a move or a delete, the quit confirmation, the
  name prompts, and the rest
- the key hints: the status bar under the file lists, a terminal's or an AI
  agent's screen, the viewers' bottom bars and every dialog's hint row
- what the dialogs and viewers show besides that: the search box and its
  options and filters, Compare and Select, Connect to Server, Sort By, the
  file details, the progress of a running task, the viewers' key lists and
  their notices, and the names of the sort keys and the list's columns
- the messages in the log pane: what an action did, a copy's or a move's
  per-file lines and summary, and the list of what failed. The log file keeps
  the English

- an extension's install dialog and the list of loaded extensions

The **Tip of the Day** and the longer explanation on an action's help page are
long texts, translated language by language: Japanese has them now, and in the
other languages they show in English until they are translated.

Some things always stay in English:

- action names (`copy_files`), setting names (`KEY_BINDINGS`), theme names and
  key names, which you type in `config.py`
- what XeFM writes to a terminal or a file: the `xefm` commands, the log file
  and what `xefmctl` reports to an AI agent

## Choosing the language

The `LANGUAGE` setting in `config.py`:

```python
LANGUAGE = 'auto'   # follow the OS (the default)
LANGUAGE = 'en'     # English
LANGUAGE = 'ja'     # Japanese - or any code in the table above
```

With `'auto'`, XeFM uses the language of your OS. In a terminal, the locale
variables come first (`LC_ALL`, `LC_MESSAGES`, `LANG`), so `LANG=ja_JP.UTF-8`
gives Japanese, and `zh_TW` Traditional Chinese. Without them, which is the usual case for the desktop app, XeFM
reads the OS's preferred language: the first language in **System Settings →
General → Language & Region** on macOS, or the Windows display language. A
language XeFM has no translation for shows English.

**Tools → Reload Configuration** applies a change without restarting.

## Menu letters

In the terminal and in the Windows desktop app, `Alt` with a letter opens a menu
and a letter picks an item, by the first letter of its name. In a language
written in an alphabet (Spanish, Russian, ...) that is the translated name's
own first letter: Spanish **Archivo** is `Alt-A`. Where two menu-bar titles
start alike, one takes a later letter of its name, as Windows menus in that
language do: Spanish **Ayuda** is `Alt-U`. In Japanese, Chinese, Korean and
Thai the menus keep the English letters and show each one after the name,
the way Windows does: **ファイル(F)**, **反対側のペインへコピー(C)**, so `Alt-F` opens
the File menu as in English. The macOS menu bar shows no letters, as in other
Mac apps.

## Extensions

An extension shows its menu items and action descriptions in your language when
it ships a translation for it, and English otherwise.

### Translating your extension

Translating is optional. An extension that shows only English works for
everyone, and nothing in XeFM asks for more. These are the levels, and each
one is complete on its own:

1. **English in the code.** Fine for a package you keep for yourself.
2. **English in `locales/en.toml`.** The text the user reads lives in a
   catalog, asked for by ID. It costs a few minutes and nothing for your
   users, and it makes the next level a matter of adding a file - you, a
   user or an AI assistant can translate without touching the code. Worth it
   for a package you publish.
3. **More catalogs** - `ja.toml`, `de.toml`, ... - for the languages you can
   offer. Partial is fine: whatever a catalog lacks is shown in English.

Put the text in catalogs in a `locales/` folder beside `xefm-extension.toml`:
`en.toml` holds the English, and each other language has a file named for it
(`ja.toml`). Each entry has an ID, grouped in tables by the kind of text:
`menu`, `button`, `title`, `label`, `action`, `message`, `prompt`.

```toml
# locales/en.toml
[message]
"hash.done" = "Hashed {count} files"

[prompt]
"hash.overwrite" = "Overwrite {name}?"
```

```toml
# locales/ja.toml
[menu]
"hash.compute" = "ハッシュを計算…"     # your [contributes.menus] label

[action]
"hash.compute" = "選択したファイルのハッシュを計算"   # its description

[message]
"hash.done" = "{count} 個のファイルのハッシュを計算しました"

[prompt]
"hash.overwrite" = "{name} を上書きしますか？"
```

Get the text in your code from your package's translator, `tr`:

```python
from xefm.user_api import extension

def compute(ctx):
    tr = extension(__name__).tr
    ...
    ctx.message(tr.message("hash.done", count=len(paths)))
```

In a `[menu]` translation, `&` before a letter makes it the item's keyboard
letter (`"Ay&uda"`, shown as "Ayuda"); `&&` is a literal `&`.

Each kind has a method of its own (`tr.menu`, `tr.button`, … `tr.prompt`). It
takes the ID and the values for the `{…}` fields, and returns the text in the
user's language, or the English when that language has no translation.

The label and description in your manifest are already English, so they need
no entry in `en.toml`. A translation names them by the action's name: `[menu]`
for its menu label and `[action]` for its description.

`xefm ext check` reports an ID your code uses that `en.toml` lacks (it would
show as the bare ID), an entry nothing uses, and text a language does not
translate yet. When the package is a git checkout, it also reports translations
whose English was changed after them.

Good practice:

- **What to translate**: what the user reads on screen - menu labels,
  descriptions, dialog titles, buttons, questions, messages. Not names the
  user types (actions, settings), file names, or what goes to a log file.
- **Name IDs by place**, prefixed with your package
  (`hash.confirm_overwrite`), so two places that say the same in English can
  differ in another language.
- **Keep every `{name}` field** of the English in each translation; a
  translation with a field the English lacks is refused and the English shown.
- **Write a whole sentence per ID** rather than gluing pieces together in
  code: word order differs between languages.
- **Call your translator `tr`** (`tr = extension(__name__).tr`) - that is the
  name `xefm ext check` reads IDs from.
- **Try it** with `LANGUAGE = 'ja'` (or another code) in `config.py` and
  **Tools → Reload Configuration**, or `xefm try --ext ./your-package --config CONFIG`, where `CONFIG` is a
  `config.py` with that line.
- **Say which languages you ship** in your README and your entry on the
  [Extensions](https://github.com/crftwr/xefm/wiki/Extensions) wiki page, and
  say so when a translation is machine-drafted, so native speakers know a
  correction is welcome.
- **Style**: for Japanese, follow XeFM's own rules - short form in menus and
  descriptions, です・ます in messages
  ([TRANSLATION.md](dev/TRANSLATION.md), "UI text").

## Related

- [Configuration](CONFIGURATION_FEATURE.md)
- [Extensions](EXTENSIONS_FEATURE.md)
- [Menu Bar](MENU_BAR_FEATURE.md)
- [Command Palette](COMMAND_PALETTE_FEATURE.md)
