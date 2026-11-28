# New from Template

English \| [日本語](NEW_FROM_TEMPLATE_FEATURE.ja.md)

Most new files start from something: a script with its header, a note with
front matter, a `.gitignore`, a project folder with `src/` and `tests/` already
in it. **File → New from Template…** (`create_from_template`) makes a copy of
one of your own templates in the active pane's directory, with the date, the
new name and other values filled in.

It is also in the pane's context menu and in the command palette (**Tools →
Command Palette…**). No keymap preset gives it a key; bind one in `KEY_BINDINGS`
if you use it often — see [Keymap Presets](KEYMAP_PRESETS_FEATURE.md).

## Your templates

Every file and folder in `~/.xefm/templates/` is a template. The first time you
run **New from Template…** with none there, XeFM creates the folder and tells
you where it is.

```
~/.xefm/templates/
    01-note.md
    02-script.py
    .gitignore
    10-project/
        README.md
        src/{{name}}/__init__.py
        tests/
```

- **A file** is copied as one file.
- **A folder** is copied whole, everything inside it included — a project
  skeleton in one step.
- **A sort prefix** — digits followed by `-`, `_` or a space, as in `01-note.md`
  — orders the list and is not part of the name: the list shows `note.md`, and
  that is the name the copy is offered under. Without one, templates are listed
  by name.

## Creating a file

1. Run **File → New from Template…**. The list of templates opens; type to
   narrow it.
2. Pick one. The name prompt opens with the template's name in it, the part
   before the extension selected, so typing replaces it and keeps the
   extension.
3. Edit the name and press **Enter**. The copy is made and the cursor lands on
   it.

A name that is already taken in the directory is refused in the prompt. The
name is one entry in the current directory, so it cannot contain `/` or `\`.

The destination may be on SSH or S3 too: the values are filled in first, and
the result is written there.

## Variables

Write `{{variable}}` in a template — in a file or folder name, or in the
contents of a text file — and the copy has it filled in:

| Variable | Becomes |
|---|---|
| `{{name}}` | The name you typed, without its extension (`report` for `report.md`); the whole name for a folder |
| `{{date}}` | Today, as `2026-11-28` |
| `{{time}}` | The time, as `09:05` |
| `{{datetime}}` | Both, as `2026-11-28 09:05` |
| `{{year}}` | The year, as `2026` |
| `{{user}}` | Your user name on this computer |
| `{{clipboard}}` | The text on the clipboard |

A template `01-note.md` containing

```markdown
---
title: {{name}}
date: {{date}}
---

# {{name}}
```

created as `standup.md` becomes

```markdown
---
title: standup
date: 2026-11-28
---

# standup
```

Spaces inside the braces are allowed: `{{ date }}` works too.

### What is left alone

- **A name that is not a variable stays as written.** `{{title}}` with no
  `title` variable comes out as `{{title}}`, so a Jinja or Handlebars file kept
  as a template is copied as it is. Single braces (`{name}`) are never touched.
- **Files that are not text are copied byte for byte**: images, archives,
  anything that is not UTF-8. Text files keep their line endings (CRLF stays
  CRLF) and a UTF-8 BOM.
- An executable script stays executable.

## Your own variables

Add variables in `config.py` with `TEMPLATE_VARIABLES`. A value is either text
or a function that takes no arguments and returns text; a function is called
only when a template uses its variable.

```python
import datetime

class Config:
    TEMPLATE_VARIABLES = {
        'author': 'Jane Doe',
        'week': lambda: datetime.date.today().strftime('%G-W%V'),
    }
```

An entry with a built-in variable's name replaces it — `'date'` with a
function of your own changes the date format everywhere. A function that fails
leaves its `{{variable}}` unfilled and says why in the log pane.

## Related

- [File Operations](FILE_OPERATIONS_FEATURE.md) — **New File…** and
  **New Folder…** make empty ones.
- [Customization](CUSTOMIZATION_FEATURE.md) — `config.py`.
