"""Fetch the touch controls' icons: Google's Material Icons (Apache-2.0), the
"round" style, 48 dp at 2x (96 px), black on transparent - XeFM tints them to
the theme. Writes xefm/assets/control_panel/<name>.png and the license.

    python tools/fetch_control_panel_icons.py

Run it again after adding a name to ICONS; the files are committed.
"""

import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DEST = os.path.join(ROOT, "xefm", "assets", "control_panel")
BASE = "https://raw.githubusercontent.com/google/material-design-icons/master"
CATEGORIES = ("action", "alert", "av", "communication", "content", "device", "editor",
              "file", "hardware", "home", "image", "maps", "navigation", "notification",
              "places", "search", "social", "toggle")

#: The icons the control panel draws (xefm/control_panel.py ICONS).
ICONS = (
    "folder_open", "edit", "explore", "check_box", "visibility", "build", "help_outline",
    "keyboard", "keyboard_hide",
    # A status bar's buttons on a touch device (xefm/touch_icons.py ACTION_ICONS,
    # and the viewers' hints).
    "logout", "swap_horiz", "open_in_new", "arrow_upward", "content_copy",
    "drive_file_move", "delete", "create_new_folder", "search", "close",
    "wrap_text", "translate", "article", "star", "history", "sd_storage",
    "chevron_left", "chevron_right", "list", "expand_less", "expand_more", "apps",
    "folder", "add", "select_all", "done", "checklist", "unfold_more", "deselect",
    "share", "flip",
    # The dialogs' keys that have no icon of their own (a picker's remove,
    # help and rename keys, the search dialog's recent and options).
    "eject", "tune",
    # The viewers' keys likewise: zoom, fit, prev/next image, the diffs'
    # fold, resize, merge and sync.
    "zoom_in", "zoom_out", "fit_screen", "skip_previous", "skip_next",
    "unfold_less", "west", "east", "merge_type", "sync",
    # The agent chat's: send, new line, stop, commands, files, mode, again.
    "send", "subdirectory_arrow_left", "stop", "terminal", "attach_file", "cached",
    "replay",
    # A touch bar's last cell, holding the buttons that did not fit
    # (xefm/hint_bar.py MORE_ICON).
    "more_horiz",
    # By the key a button presses (xefm/hint_bar.py _KEY_ICONS).
    "keyboard_return", "keyboard_tab", "space_bar", "backspace", "arrow_downward",
    "arrow_back", "arrow_forward",
    # The keyboard's arrow keys, drawn as triangles (xefm/control_panel.py
    # _CAP_ICONS).
    "arrow_left", "arrow_right", "arrow_drop_up", "arrow_drop_down",
)


def fetch(name: str) -> bytes:
    for category in CATEGORIES:
        url = (f"{BASE}/png/{category}/{name}/materialiconsround/48dp/2x/"
               f"round_{name}_black_48dp.png")
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    raise SystemExit(f"{name}: not found in any category")


def main() -> None:
    os.makedirs(DEST, exist_ok=True)
    for name in ICONS:
        data = fetch(name)
        with open(os.path.join(DEST, f"{name}.png"), "wb") as f:
            f.write(data)
        print(f"{name}.png  {len(data)} bytes")
    with urllib.request.urlopen(f"{BASE}/LICENSE", timeout=30) as r:
        license_text = r.read()
    with open(os.path.join(DEST, "LICENSE.txt"), "wb") as f:
        f.write(b"Material Icons by Google, from github.com/google/material-design-icons\n"
                b"(the round style). Licensed under the Apache License 2.0:\n\n" + license_text)


if __name__ == "__main__":
    sys.exit(main())
