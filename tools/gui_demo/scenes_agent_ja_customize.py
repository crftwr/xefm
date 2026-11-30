"""Japanese skills video, take 4 (Blocks): the agent changes XeFM itself - a
key for the skill from take 3, and a larger font (FONT_SIZE, applied by the
reload). A theme cannot be chosen by name from outside XeFM."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    {"submit": "skill:photo-tiles アクションを F6 に割り当てて、文字をひと回り大きくして。",
     "paste": True, "read": 3.0},
    {"approve": r"reload|Reload|再読み込み", "look": 2.5},
    {"hold": 1.5}, {"still": "answered"}, {"hold": 5.0},
    *to_files(), {"hold": 3.0}, {"still": "bigger"},
    "Ctrl-T", {"hold": 1.2}, {"text": "tiles"}, {"hold": 3.0}, {"still": "palette"},
    "Esc", {"hold": 3.0},
]
