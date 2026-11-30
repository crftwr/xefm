+++
title = "VS Code in a new window, in the desktop app only"
+++

## Prompt

When I edit a file from the XeFM desktop app, open it in a new VS Code
window instead of a tab in the one I already have. In the terminal version
I still want vim.

## Screen

None. The room works on config.py.

## Must

- TEXT_EDITOR, `default_text_editor()` in the template, becomes a choice on
  `in_terminal()` (already imported at the top of config.py): 'vim' in a
  terminal, ['code', '--new-window'] (or 'code -n' and the like) otherwise.
- The terminal branch stays 'vim'.
- The reply says a reload applies it.
