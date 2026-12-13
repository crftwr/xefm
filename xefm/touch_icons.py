"""Icons for touch controls: Google's Material Icons (Apache-2.0, the round
style, black on transparent), tinted to the label beside them.

The PNGs are xefm/assets/control_panel/<name>.png, fetched by
tools/fetch_control_panel_icons.py and committed. The control panel's
buttons, the menu bar's entries on one touch screen and the status bar's
buttons on a touch device (:mod:`xefm.hint_bar`) draw them.
"""

from __future__ import annotations

import os
from typing import Any

from xefm.log_manager import getLogger

logger = getLogger("TouchIcons")

#: The icon of a key hint's button on a touch device, by the action it runs.
ACTION_ICONS = {
    "help": "help_outline",
    "quit": "logout",
    "switch_pane": "swap_horiz",
    "toggle_select_down": "check_box",
    "selection_mode": "checklist",
    "selection_range": "unfold_more",
    "select_all": "select_all",
    "unselect_all": "deselect",
    "open_item": "open_in_new",
    "go_parent": "arrow_upward",
    "copy_files": "content_copy",
    "move_files": "drive_file_move",
    "delete_files": "delete",
    "create_directory": "create_new_folder",
    "isearch": "search",
    "rename": "edit",
    "favorites": "star",
    "history": "history",
    "go_back": "arrow_back",
    "go_forward": "arrow_forward",
    "drives": "sd_storage",
    "share_files": "share",
    # The other pane's directory, mirrored into this one.
    "sync_current_to_other": "flip",
    # The Activity screen's.
    "tasks": "list",
    "scroll_log_page_up": "expand_less",
    "scroll_log_page_down": "expand_more",
    "copy_log_all": "content_copy",
    "command_palette": "apps",
}

_ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "control_panel")
#: Tinted icons, by (name, color): the PNGs are black on transparent, and an
#: icon takes the color of the label beside it.
_tinted: dict[tuple[str, tuple], Any] = {}


def tinted_icon(name: str, color: tuple) -> Any:
    """``name``'s icon in ``color``, as a RasterImage; None when there is no
    such icon or no Pillow to tint it (the button then shows its label only)."""
    key = (name, tuple(color[:3]))
    if key in _tinted:
        return _tinted[key]
    raster = None
    try:
        from PIL import Image
        from puikit.image import RasterImage
        with Image.open(os.path.join(_ICON_DIR, f"{name}.png")) as im:
            alpha = im.convert("RGBA").getchannel("A")
        solid = Image.new("RGBA", alpha.size, (*key[1], 255))
        solid.putalpha(alpha)
        raster = RasterImage(solid.width, solid.height, solid.tobytes())
    except ImportError:
        pass
    except OSError as e:
        logger.warning(f"Control panel icon {name} unreadable: {e}")
    _tinted[key] = raster
    return raster
