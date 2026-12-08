"""An action per theme, theme:<name> (#1061)."""

from types import SimpleNamespace

from xefm import actions as A
from xefm import theme_actions


def test_the_builtin_names_are_the_themes_xefm_has():
    from xefm import app
    assert list(theme_actions.BUILTIN_THEMES) == [name for name, _spec in app._THEME_SPECS]


def test_themes_adds_its_new_names_after_the_builtins():
    config = SimpleNamespace(THEMES={"Dark+": {"bg": (0, 0, 0)}, "Mine": {}, "": {}})
    names = theme_actions.theme_names(config)
    assert names[:len(theme_actions.BUILTIN_THEMES)] == list(theme_actions.BUILTIN_THEMES)
    assert names[len(theme_actions.BUILTIN_THEMES):] == ["Mine"]
    assert theme_actions.theme_names(SimpleNamespace()) == list(theme_actions.BUILTIN_THEMES)


def test_each_theme_is_an_action_of_the_file_list():
    registry = A._new_registry()
    assert theme_actions.register_actions(registry, ["Earth", "Gruvbox Dark"]) is True
    action = registry.resolve(A.FILER, "theme:Earth")
    assert action is not None and action.source == theme_actions.SOURCE
    assert action.default_keys == () and action.description == "Switch to the Earth theme"
    assert registry.resolve(A.FILER, "theme:Gruvbox Dark") is not None
    # The same names again change nothing (the keymap keeps its cache) ...
    generation = registry.generation
    assert theme_actions.register_actions(registry, ["Earth", "Gruvbox Dark"]) is False
    assert registry.generation == generation
    # ... and a theme gone takes its action with it.
    assert theme_actions.register_actions(registry, ["Earth"]) is True
    assert registry.resolve(A.FILER, "theme:Gruvbox Dark") is None


def test_a_theme_action_asks_the_app_for_its_theme():
    registry = A._new_registry()
    theme_actions.register_actions(registry, ["Earth"])
    asked = []
    registry.resolve(A.FILER, "theme:Earth").func(SimpleNamespace(_app=SimpleNamespace(set_theme=asked.append)))
    assert asked == ["Earth"]


def test_a_config_action_keeps_its_name_over_a_theme():
    registry = A._new_registry()
    registry.register(A.Action(name="theme:Earth", func=lambda ctx: None, source="user"))
    theme_actions.register_actions(registry, ["Earth"])
    assert registry.resolve(A.FILER, "theme:Earth").source == "user"


def test_reading_the_config_registers_them_so_a_key_can_bind_one(monkeypatch):
    from xefm import agent_skills, user_api
    monkeypatch.setattr(agent_skills, "found", lambda: [])
    registry = A._new_registry()
    user_api.load_user_entries(SimpleNamespace(THEMES={"Mine": {}}), registry)
    assert registry.resolve(A.FILER, "theme:Mine") is not None
    assert registry.resolve(A.FILER, "theme:Earth") is not None
