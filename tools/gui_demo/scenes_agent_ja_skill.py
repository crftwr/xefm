"""Japanese skills video, take 3 (Pelagic): the agent writes an XeFM-only
skill, then it is run from Ask AI Agent on a selection of photos."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    ">", {"hold": 2.5},
    {"submit": "XeFM 専用のスキル photo-tiles を作って。選択した画像を、隙間なく 16:9 に近い"
               "1枚の画像に敷き詰める。保存先は左右どちらのペインか、私に聞くようにして。",
     "paste": True, "read": 3.5},
    *answered(5.0),
    *to_files(), {"hold": 1.0},
    "Down", "Down", "Down", "Down", {"hold": 0.4}, "Enter", {"hold": 1.2},   # photos/
    *menu(JA_SELECT_MENU, JA_SELECT_ALL), {"hold": 1.5},
    *menu(JA_TOOLS_MENU, JA_ASK_AGENT), {"hold": 1.5},
    {"text": "tiles"}, {"hold": 1.5}, {"still": "pick"}, "Enter",            # the skill
    {"wait_ask": 300}, {"hold": 3.0}, {"still": "ask"},
    "Down", {"hold": 0.8}, "Enter",                                          # the right pane
    {"approve": r"Copy|onflict|Replace|Overwrite|コピー|上書き", "look": 2.5},
    {"hold": 1.0}, {"still": "image"}, {"hold": 5.0},
    "Esc", {"hold": 1.2},
    *to_files(), {"hold": 2.5}, {"still": "saved"},
]
