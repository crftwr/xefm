# New from Template — implementation

User doc: [NEW_FROM_TEMPLATE_FEATURE.md](../NEW_FROM_TEMPLATE_FEATURE.md).
Origin: discussion #917 (PowerToys' New+ as the reference point).

## Where it lives

| Piece | File |
|---|---|
| Listing, variables, expansion, writing | `xefm/templates.py` |
| `create_from_template` action, dialogs, worker task | `XeFMApp.create_from_template` and helpers in `xefm/app.py` |
| `TEMPLATE_VARIABLES` default + comment | `xefm/_config.py` |
| `TEMPLATE_VARIABLES` shape check | `templates.check_user_variables`, called from `ConfigManager.validate_config` |
| Action registration | `xefm/actions.py` (`_a(...)` + long description), `xefm/keymaps/common.py` (unbound) |
| Tests | `test/test_templates.py` |

## Why core, not an extension

The discussion first sketched it as an extension. It went into the core
because it sits beside **New File…** / **New Folder…**, needs nothing
third-party and nothing platform-specific (so it is fully testable here), and
a file manager without it sends people to the shell for the most common way a
file is made. The extension point it does carry is `TEMPLATE_VARIABLES`.

`TEMPLATE_VARIABLES` is a plain config setting like `TEXT_EDITOR`, not a
contribution table: it is not in `extensions.CONTRIBUTION_TABLES`, not in
`user_api`, and so not in the API snapshot. Making it contributable by
extensions would be a later, separate decision.

## Flow

1. `create_from_template` refuses a search-results pane and an archive, lists
   `templates_dir(config_manager.config_dir)`; when empty it creates the folder
   and shows where it is.
2. `show_filter_list` picks a `Template`; `_name_from_template` opens
   `show_input` seeded with `proposed_name(template)` and the stem selected
   (`_stem_selection`, shared with rename). Validation refuses empty names,
   separators and an existing entry.
3. `_write_from_template` reads the clipboard on the UI thread (backends own
   their clipboard there), builds the `Variables`, and submits a
   non-exclusive `Task` whose worker runs `templates.materialize`. `on_done`
   logs problems, re-lists the pane and lands the cursor on the new name.

## Design decisions

- **`{{name}}` syntax, unknown names untouched.** `{name}` collides with
  Python format strings and many config files; `${name}` with shell and
  Makefiles. `{{…}}` collides with Jinja/Handlebars, which is why a
  placeholder naming no known variable is left exactly as written — such a
  template survives a round trip. The pattern is
  `\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}`.
- **Lazy variables.** `Variables` calls a function value on first use and
  caches it, so `{{clipboard}}` and user functions cost nothing when unused,
  and a function is called once per creation however many files use it. A
  function that raises leaves its placeholder and adds one message to
  `problems` (logged as a warning and shown in the log pane).
- **Text detection.** Contents expand only if they contain `{{`, contain no
  NUL, and decode as UTF-8. Decoding with no newline translation keeps CRLF;
  a BOM decodes to U+FEFF and encodes back.
- **Names.** Every path component under a folder template is expanded. A
  component whose expansion is empty, `.`/`..`, or contains a separator falls
  back to the unexpanded name, so a variable can never move a file out of the
  destination. Sort prefixes (`^\d+[-_ ]`) are stripped from the top-level
  name only; a dot is not a separator so `2024.log` keeps its name.
- **Writing through `xefm.path.Path`.** `materialize` uses `mkdir` and
  `write_bytes` on the destination, so SSH and S3 work like local disk, with
  expansion done locally first. The execute bit is copied with `chmod` when
  the source has one; a storage without modes is ignored.
- **The proposal runs no user code.** `proposed_name` expands only the
  built-in string values with `{{name}}` as `untitled`; `{{user}}`,
  `{{clipboard}}` and `TEMPLATE_VARIABLES` wait until the name is chosen.
- **Ignored entries.** `.DS_Store`, `Thumbs.db`, `desktop.ini` are skipped at
  every depth. Other dotfiles are templates (`.gitignore`, `.editorconfig`).
- **Cancel.** The task's checkpoint runs between entries of a folder
  template; a cancel leaves what was written and says so.

## Not done

- Per-directory templates (a project's own `.xefm-templates/`).
- Offering templates from **New File…** itself.
- Contributing templates or variables from extension packages.
