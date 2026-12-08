"""An action per theme, ``theme:<name>`` (#1061).

The theme in use is kept in XeFM's state, not in ``config.py``, and the only
other action, ``toggle_color_scheme``, cycles; so an agent, a script or a key
binding that wants one particular theme had no way to ask for it. Each theme,
built-in or registered in ``THEMES``, is therefore a file-list action:
``KEY_BINDINGS`` binds a key to it, ``xefmctl invoke 'theme:Earth'`` runs it,
the command palette lists it. Running one does what picking the theme in
**View > Theme** does, remembered across restarts the same way.

The actions are registered when the configuration is read, beside the user's
skills (:mod:`xefm.agent_skills`), so a ``KEY_BINDINGS`` entry and
``xefm keys`` find them.
"""

from __future__ import annotations

from xefm.log_manager import getLogger


logger = getLogger("Themes")

#: What a theme's action name starts with.
ACTION_PREFIX = "theme:"

#: The registry ``source`` of those actions: dropped and rebuilt together.
SOURCE = "theme"

#: The built-in themes, in the order View > Theme lists them. The specs are
#: ``xefm.app._THEME_SPECS``, which a test holds this to: reading them here
#: would import the UI to check a configuration.
BUILTIN_THEMES = (
    "Dark+", "Monokai", "Dracula", "Nord", "Solarized", "Gruvbox Dark",
    "Light+", "Solarized Light", "Sci-Fi", "Cyber", "Segment LCD",
    "Shinagawa", "Earth", "Blocks", "Crystal", "Pelagic",
)


def action_name(theme: str) -> str:
    """The file-list action that switches to ``theme``."""
    return ACTION_PREFIX + theme


def theme_names(config) -> list[str]:
    """Every theme's name: the built-ins, then each new one ``THEMES``
    registers (one that names a built-in tweaks it and adds nothing)."""
    names = list(BUILTIN_THEMES)
    user = getattr(config, "THEMES", None)
    if isinstance(user, dict):
        names += [n for n in user if isinstance(n, str) and n and n not in names]
    return names


def _runner(theme: str):
    def run(ctx) -> None:
        ctx._app.set_theme(theme)
    run.__name__ = "set_theme_" + "".join(c if c.isalnum() else "_" for c in theme)
    return run


def register_actions(registry=None, names: list[str] | None = None) -> bool:
    """Make the actions ``theme:<name>`` for ``names``, replacing the ones
    made before; returns whether anything changed. Left as they are when the
    names are the same, so a reload does not throw away the keymap's cache."""
    from xefm import actions
    registry = registry if registry is not None else actions.registry
    names = list(BUILTIN_THEMES) if names is None else names
    have = {a.name for a in registry.actions(actions.FILER) if a.source == SOURCE}
    if have == {action_name(n) for n in names}:
        return False
    registry.unregister_source(SOURCE)
    for theme in names:
        name = action_name(theme)
        if registry.resolve(actions.FILER, name) is not None:
            logger.warning(f"Theme {theme}: the action {name} is taken; not added")
            continue
        registry.register(actions.Action(
            name=name, context=actions.FILER,
            description=f"Switch to the {theme} theme",
            default_keys=(), func=_runner(theme), source=SOURCE))
    return True
