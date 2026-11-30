"""Skills video, take 2 (Crystal): a one-off search no feature does - the
Markdown files with a table of three or more columns, as a tree file."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    # Kept short and typed slowly: a long fast prompt lost a run of keys once.
    {"submit": "List the Markdown files here that have a table with 3+ columns, as tables.xft "
               "grouped by column count (crftwr.github.io/xefm/doc/XFT_FORMAT.html).", "delay": 0.06},
    *answered(4.0),
    *to_files(), {"hold": 1.5},
    *["Down"] * 14, {"hold": 1.2},                                 # tables.xft, the last entry
    "Enter", {"hold": 2.5}, {"still": "tree"},
    "Down", {"hold": 0.6}, "Enter", {"hold": 2.5}, {"still": "group"},   # the second group
    "V", {"hold": 2.5}, "M", {"hold": 4.0}, {"still": "viewer"},
    "Esc", {"hold": 1.5},
]
