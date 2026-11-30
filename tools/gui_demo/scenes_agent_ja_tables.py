"""Japanese skills video, take 2 (Crystal): Markdown files with a table of
three or more columns, as a tree file."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    {"submit": "このフォルダー以下で、3列以上の表を含む Markdown ファイルを列数ごとにまとめて、"
               "tables.xft に保存して（形式: crftwr.github.io/xefm/doc/XFT_FORMAT.html）。",
     "paste": True, "read": 3.5},
    *answered(4.0),
    *to_files(), {"hold": 1.5},
    *["Down"] * 14, {"hold": 1.2},                                 # tables.xft, the last entry
    "Enter", {"hold": 2.5}, {"still": "tree"},
    "Down", {"hold": 0.6}, "Enter", {"hold": 2.5}, {"still": "group"},   # the second group
    "V", {"hold": 2.5}, "M", {"hold": 4.0}, {"still": "viewer"},
    "Esc", {"hold": 1.5},
]
