"""Skills video, take 3 (Pelagic): have the agent write an XeFM-only skill,
then run it from Ask AI Agent on a selection of photos."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    {"submit": "Write an XeFM skill, photo-tiles: tile the selected images into one picture near "
               "16:9 with no gaps, and ask me whether to save it in the left or right pane.", "delay": 0.06},
    *answered(5.0),
    *to_files(), {"hold": 1.0},
    "Down", "Down", "Down", "Down", {"hold": 0.4}, "Enter", {"hold": 1.2},   # photos/
    *menu(SELECT_MENU, SELECT_ALL), {"hold": 1.5},
    *menu(TOOLS_MENU, ASK_AGENT), {"hold": 1.5},
    {"text": "tiles"}, {"hold": 1.5}, {"still": "pick"}, "Enter",            # the skill
    {"wait_ask": 300}, {"hold": 3.0}, {"still": "ask"},
    "Down", {"hold": 0.8}, "Enter",                                          # right
    {"approve": r"Copy|onflict|Replace|Overwrite", "look": 2.5},                                        # then it opens the picture
    {"hold": 1.0}, {"still": "image"}, {"hold": 5.0},
    "Esc", {"hold": 1.2},
    *to_files(), {"hold": 2.5}, {"still": "saved"},
]
