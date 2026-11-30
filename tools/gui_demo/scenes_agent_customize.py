"""Skills video, take 4 (Blocks): the agent changes XeFM itself - a key for
the skill from take 3, and the interface in Japanese."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    {"submit": "Bind the skill:photo-tiles action to F6, and switch XeFM to Japanese.", "delay": 0.06},
    # XeFM asks before the agent reloads the configuration.
    {"approve": r"reload|Reload", "look": 2.5},     # then XeFM is back on the agent's screen
    {"hold": 1.5}, {"still": "answered"}, {"hold": 5.0},
    *to_files(), {"hold": 2.0}, {"still": "japanese"},
    "Ctrl-T", {"hold": 1.2}, {"text": "tiles"}, {"hold": 3.0}, {"still": "palette"},
    "Esc", {"hold": 1.0},
    {"click": FILE_MENU_JA}, {"hold": 3.5}, {"still": "menu"},     # ファイル (File)
    "Esc", {"hold": 2.0},
]
