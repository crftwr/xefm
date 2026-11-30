"""Japanese skills video, take 1 (Earth): summarize three notes, then
translate one into Japanese. Requests are pasted (VNC cannot type Japanese)."""
from agent_common import *  # noqa: F403
SCENES = [
    {"hold": 2.0},
    "Down", "Down", {"hold": 0.4}, "Enter", {"hold": 1.5},       # docs/
    "Down", "Down", {"hold": 0.3}, "Space", {"hold": 0.3},        # camera-options
    "Down", {"hold": 0.3}, "Space", {"hold": 0.3},                # faq
    "Down", {"hold": 0.3}, "Space", {"hold": 1.2},                # setup-guide
    *menu(JA_TOOLS_MENU, JA_ASK_AGENT), {"hold": 2.0}, {"still": "ask"},
    "Enter",                                                      # 要約 (saved request)
    *answered(7.0),
    *to_files(), {"hold": 1.0},
    *menu(JA_SELECT_MENU, JA_UNSELECT_ALL), {"hold": 0.6},
    "Up", {"hold": 1.0},                                          # setup-guide.md
    *menu(JA_TOOLS_MENU, JA_ASK_AGENT), {"hold": 1.2},
    {"paste": "これを日本語に訳して、隣に setup-guide.ja.md として保存し、XeFM のビューアで開いて。"},
    {"hold": 2.5}, "Enter",
    {"wait_stop": 300}, {"hold": 1.0}, {"still": "viewer"}, {"hold": 3.0},
    "M", {"hold": 4.5}, {"still": "markdown"},
    "Esc", {"hold": 1.2},
    *to_files(), {"hold": 2.5}, {"still": "files"},
]
