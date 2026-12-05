"""Which display holds the panes on a device with two (XeFM Pocket). Both
are always used: the panes on one, the control panel on the other.

The platform only places windows; the policy is here. PuiKit's
``Backend.device_screens()`` lists every display - an id, its size, its
physical size, and where it sits when the backend knows the model - and
``main_window.update_platform_options({"android": {"screen": id}})`` moves
the panes. The control panel follows to the other display by itself (it
watches the screens' report).

The display the user swapped the panes to is kept in the state database;
until then the panes take the physically larger one. ``swap`` moves them to
the other display - one action, so nothing has to ask which display is on
top.
"""

from __future__ import annotations

from typing import Any

from xefm.log_manager import getLogger

logger = getLogger("Screens")

#: The state key: {"main": display id}.
STATE_KEY = "screens"


def device_screens(backend: Any) -> list:
    """Every display the device has, the panes' first (PuiKit's
    DeviceScreen); empty where the backend cannot say."""
    probe = getattr(backend, "device_screens", None)
    try:
        return list(probe()) if probe is not None else []
    except Exception as e:  # noqa: BLE001 - a backend's report, never fatal
        logger.warning(f"device_screens failed: {e}")
        return []


def available(backend: Any) -> bool:
    """More than one display to put the panes on."""
    return len(device_screens(backend)) > 1


def _area(screen: Any) -> float:
    w, h = screen.inches if screen.inches else screen.size
    return w * h


def plan(backend: Any, state: Any) -> str | None:
    """The display id that should hold the panes: the one they were swapped
    to while it is still there; else the physically larger one. None with
    one display."""
    screens = device_screens(backend)
    if len(screens) < 2:
        return None
    saved = state.get_state(STATE_KEY, None) if state is not None else None
    ids = {s.id for s in screens}
    if isinstance(saved, dict) and saved.get("main") in ids:
        return saved["main"]
    return max(screens, key=_area).id


def place_main(app: Any) -> bool:
    """Move the panes to the display ``plan`` names, if they are not there.
    True when a move was asked for (the screens' report follows, and the
    control panel moves to the other display by itself)."""
    main = plan(app.backend, app.state_manager)
    screens = device_screens(app.backend)
    if main is None or not screens or screens[0].id == main:
        return False
    app.backend.main_window.update_platform_options({"android": {"screen": main}})
    logger.info(f"Panes moved to the {main} screen")
    return True


def swap(app: Any) -> bool:
    """Put the panes on the other display, and keep that. False with one
    display."""
    screens = device_screens(app.backend)
    if len(screens) < 2:
        return False
    other = screens[1].id
    app.state_manager.set_state(STATE_KEY, {"main": other})
    logger.info(f"Displays swapped: panes on {other}")
    place_main(app)
    return True
