"""Shared bits of the AI agent takes (points on the 960x600 screen)."""
SELECT_MENU, SELECT_ALL = [249, 14], [278, 96]
UNSELECT_ALL = [278, 120]
FILE_MENU = [60, 14]
TOOLS_MENU, ASK_AGENT = [354, 14], [382, 214]
SCREENS = "Ctrl-`"


def menu(title, item):
    return [{"click": title}, {"pause": 0.5}, {"move": item}, {"pause": 0.35}, {"click": item}]


def back_to_previous_screen():
    """Ctrl-` switches straight to the screen shown before this one (screens
    are tabs since 1.18; Screens... is the list)."""
    return [SCREENS, {"hold": 1.4}]


def answered(read=5.0):
    return [{"wait_stop": 300}, {"hold": 1.5}, {"still": "answered"}, {"hold": read}]


FILES_TAB = [34, 77]   # the first tab, "Files" in any language


def to_files():
    """The file manager's tab, clicked: right whatever screen is on."""
    return [{"move": FILES_TAB, "duration": 0.4}, {"pause": 0.3}, {"click": FILES_TAB},
            {"hold": 0.8}, {"move": [600, 360], "duration": 0.3}]


# The Japanese interface (the Japanese video): menu titles and items move.
# Measured on 960x600 from stills of the menus.
JA_SELECT_MENU, JA_SELECT_ALL, JA_UNSELECT_ALL = [283, 14], [325, 96], [325, 120]
JA_TOOLS_MENU, JA_ASK_AGENT = [380, 14], [430, 214]


# Terminal mode (DEMO_UI=tui: XeFM in Ghostty, 137x34, font size 12): the
# menu bar and the tabs are the first two rows under the window's title bar.
import os  # noqa: E402
FILE_MENU_JA = [133, 14]
if os.environ.get("DEMO_UI") == "tui":
    SELECT_MENU, SELECT_ALL, UNSELECT_ALL = [149, 72], [190, 120], [187, 136]
    TOOLS_MENU, ASK_AGENT = [243, 72], [278, 200]
    FILES_TAB = [42, 88]
    FILE_MENU_JA = [40, 72]
