"""Which screen holds the panes on a device with two (XeFM Pocket), and
whether the other one holds the control panel or is left to other apps.

The platform only places windows; the policy is here. PuiKit's
``Backend.device_screens()`` lists every screen - an id, its size, its
physical size, and where it sits when the backend knows the model - and
the main window's ``update_platform_options(platform_options={"android":
{"screen": id}})`` moves the panes. The control panel goes to the other
screen, or docks under the panes ("single"), by its ``display`` option
(``panel_options``): given when it opens, updated when the choice changes.

What the user chose is kept in the state database; until then the panes take
the physically larger screen and both screens are used. ``choose`` shows the
chooser on both screens, so the screen a button is pressed on is the answer
and nothing has to know which screen is on top.
"""

from __future__ import annotations

from typing import Any, Callable

from xefm.i18n import core as _tr
from xefm.log_manager import getLogger

logger = getLogger("Screens")

#: The state key: {"main": screen id, "dual": bool}.
STATE_KEY = "screens"


def device_screens(backend: Any) -> list:
    """Every screen the device has, main first (PuiKit's DeviceScreen); empty
    where the backend cannot say."""
    probe = getattr(backend, "device_screens", None)
    try:
        return list(probe()) if probe is not None else []
    except Exception as e:  # noqa: BLE001 - a backend's report, never fatal
        logger.warning(f"device_screens failed: {e}")
        return []


def available(backend: Any) -> bool:
    """More than one screen to choose between."""
    return len(device_screens(backend)) > 1


def _area(screen: Any) -> float:
    w, h = screen.inches if screen.inches else screen.size
    return w * h


def plan(backend: Any, state: Any) -> tuple[str | None, bool]:
    """(the screen id that should hold the panes, both screens used). The
    user's choice when its screen is still there; else the physically larger
    screen, both used. (None, True) with one screen."""
    screens = device_screens(backend)
    if len(screens) < 2:
        return None, True
    saved = state.get_state(STATE_KEY, None) if state is not None else None
    ids = {s.id for s in screens}
    if isinstance(saved, dict) and saved.get("main") in ids:
        return saved["main"], bool(saved.get("dual", True))
    return max(screens, key=_area).id, True


def single(app: Any) -> bool:
    """The control panel docks under the panes: the user chose one screen."""
    return not plan(app.backend, app.state_manager)[1]


def panel_options(app: Any) -> dict | None:
    """The control panel's ``platform_options``: docked under the panes when
    one screen was chosen; otherwise where the backend puts a second window
    (the other screen)."""
    return {"android": {"display": "main"}} if single(app) else None


def place_main(app: Any) -> bool:
    """Move the panes to the screen ``plan`` names, if they are not there.
    True when a move was asked for (the screens' report follows, and the
    control panel reopens on the other screen by itself)."""
    main, _dual = plan(app.backend, app.state_manager)
    screens = device_screens(app.backend)
    if main is None or not screens or screens[0].id == main:
        return False
    app.backend.update_platform_options(platform_options={"android": {"screen": main}})
    logger.info(f"Panes moved to the {main} screen")
    return True


def save(app: Any, main: str, dual: bool) -> None:
    app.state_manager.set_state(STATE_KEY, {"main": main, "dual": bool(dual)})
    logger.info(f"Screens: panes on {main}, {'both screens' if dual else 'one screen'}")


def _where(screen: Any) -> str:
    if screen.position == "top":
        return _tr.label("dlg.choose_screens.top")
    if screen.position == "bottom":
        return _tr.label("dlg.choose_screens.bottom")
    return _tr.label("dlg.choose_screens.this_screen")


def choose(app: Any, apply: Callable[[str, bool], None]) -> bool:
    """The chooser: the same box on the panes' screen and on the other one
    (a window opened there for it, over whatever that screen shows). A button
    pressed on a screen answers for that screen - ``apply(screen id, dual)``
    - and closes both boxes. False when there is nothing to choose."""
    from puikit import Panel, WindowStyle
    from puikit.widgets.message_box import show_message_box

    screens = device_screens(app.backend)
    if len(screens) < 2:
        return False
    here, there = screens[0], screens[1]
    files_here = _tr.button("dlg.choose_screens.button.files_here")
    only_here = _tr.button("dlg.choose_screens.button.only_here")
    cancel = _tr.button("dlg.choose_screens.button.cancel")
    title = _tr.title("dlg.choose_screens.title")
    boxes: list = []
    windows: list = []
    answered: list = []

    def on_result_for(screen: Any) -> Callable[[str], None]:
        def on_result(label: str) -> None:
            if answered:
                return              # the other box, closed by the first answer
            answered.append(label)
            for box in boxes:
                box.press(cancel)   # already closed: its layer is gone, no report
            for window in windows:
                if not window.closed:
                    window.close()
            if label == files_here:
                apply(screen.id, True)
            elif label == only_here:
                apply(screen.id, False)
            app.panel.render()
        return on_result

    def box_on(panel: Any, screen: Any) -> None:
        boxes.append(show_message_box(
            panel, _tr.message("dlg.choose_screens.message", where=_where(screen)),
            title=title, buttons=(files_here, only_here, cancel), icon="info",
            default=0, cancel=2, on_result=on_result_for(screen)))

    box_on(app.panel, here)
    try:
        # Touch only: keys and the gamepad stay with the box on the panes.
        window = app.backend.create_window(60, 20, title=title,
                                           style=WindowStyle(activates=False),
                                           platform_options={"android": {"display": "secondary"}})
    except Exception as e:  # noqa: BLE001 - the box on the panes' screen still answers
        logger.warning(f"No chooser on the other screen: {e}")
        window = None
    if window is not None:
        windows.append(window)
        panel = Panel(app.backend, theme=app.panel.theme, window=window)
        shown: list = []

        def show_there() -> None:
            # Sized to the window: once its size is known, not before (a box
            # laid out against no width runs off the screen).
            w, h = window.size_units
            if shown or answered or w <= 0 or h <= 0:
                return
            shown.append(True)
            box_on(panel, there)

        def on_event(event: Any) -> None:
            show_there()
            panel.dispatch_event(event)
            panel.render()
        window.on_event = on_event
        show_there()
        panel.render()
    app.panel.render()
    return True
