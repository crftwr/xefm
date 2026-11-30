"""Skills video, take 1 (Earth): simple requests on the selection -
summarize three notes, then translate one into Japanese."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    "Down", "Down", {"hold": 0.4}, "Enter", {"hold": 1.5},       # docs/
    "Down", "Down", {"hold": 0.3}, "Space", {"hold": 0.3},        # camera-options
    "Down", {"hold": 0.3}, "Space", {"hold": 0.3},                # faq
    "Down", {"hold": 0.3}, "Space", {"hold": 1.2},                # setup-guide
    *menu(TOOLS_MENU, ASK_AGENT), {"hold": 2.0}, {"still": "ask"},
    "Enter",                                                      # Summarize (saved request)
    *answered(7.0),
    *to_files(), {"hold": 1.0},
    *menu(SELECT_MENU, UNSELECT_ALL), {"hold": 0.6},
    "Up", {"hold": 1.0},                                          # setup-guide.md
    *menu(TOOLS_MENU, ASK_AGENT), {"hold": 1.2},
    {"text": "Translate this into Japanese, save it next to it as setup-guide.ja.md, "
             "and open it in XeFM's viewer.", "delay": 0.04},
    {"hold": 0.8}, "Enter",
    {"wait_stop": 300}, {"hold": 1.0}, {"still": "viewer"}, {"hold": 3.0},
    "M", {"hold": 4.5}, {"still": "markdown"},
    "Esc", {"hold": 1.2},
    *to_files(), {"hold": 2.5}, {"still": "files"},
]
