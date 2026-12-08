"""
The in-process customization API (Preview) and the action registry under it.

Three layers, tested from the bottom up:

1. :mod:`xefm.actions` — per-context action tables, override and restore.
2. :class:`xefm.config.KeyBindings` context resolution — which keys a surface
   sees, where their defaults come from, and the guarantee that the file list
   resolves exactly as it did before contexts existed.
3. :mod:`xefm.user_api` — ``ACTIONS`` / ``EVENT_HOOKS`` loaded from a config and
   driven through a live :class:`~xefm.app.XeFMApp`.
"""

import os
import shutil
import sys
import tempfile

import pytest
from unittest.mock import patch
from puikit import Event, EventType
from puikit.backends import create_backend

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from xefm import keymap_presets  # noqa: E402
from xefm import actions as xa  # noqa: E402
from xefm import app as xefm_app  # noqa: E402
from xefm import migemo_search  # noqa: E402
from xefm import user_api  # noqa: E402
from xefm._config import Config as DefaultConfig  # noqa: E402
from xefm.config import KeyBindings, config_manager  # noqa: E402
from xefm.path import Path  # noqa: E402
from xefm.state_manager import XeFMStateManager  # noqa: E402


def key(name, char=None, mods=()):
    return Event(type=EventType.KEY, key=name, char=char, modifiers=frozenset(mods))


# --------------------------------------------------------------------------- #
# 1. The registry
# --------------------------------------------------------------------------- #

def test_builtin_actions_are_registered_per_context():
    r = xa._new_registry()
    assert r.resolve(xa.FILER, "cursor_up").context == xa.FILER
    assert r.resolve(xa.TEXT_VIEWER, "toggle_wrap").context == xa.TEXT_VIEWER
    # A viewer action is invisible to the file list and vice versa — the whole
    # point of contexts.
    assert r.resolve(xa.FILER, "toggle_wrap") is None
    assert r.resolve(xa.TEXT_VIEWER, "cursor_up") is None


def test_common_actions_are_inherited_by_every_context():
    r = xa._new_registry()
    for context in (xa.FILER, xa.TEXT_VIEWER, xa.IMAGE_VIEWER,
                    xa.FILE_DIFF, xa.DIR_DIFF):
        assert r.resolve(context, "quit").context == xa.COMMON, context
        assert r.resolve(context, "help") is not None, context


def test_defaults_for_pre_registry_actions_come_from_the_template():
    # 'copy_files' keeps its keys and its selection requirement in one place —
    # the shipped _config.py — so the registry can never drift from it.
    action = xa._new_registry().resolve(xa.FILER, "copy_files")
    assert action.resolved_default_keys() == ("C",)
    assert action.resolved_selection() == "required"


def test_new_dotted_actions_declare_their_own_defaults():
    r = xa._new_registry()
    assert r.resolve(xa.FILE_DIFF, "file_diff.next_block").resolved_default_keys() == ("n",)
    assert r.resolve(xa.TEXT_VIEWER, "text_viewer.page_down").resolved_default_keys() == ("PAGE_DOWN",)


def test_register_refuses_a_collision_without_override():
    r = xa._new_registry()
    mine = xa.Action(name="cursor_up", context=xa.FILER, func=lambda ctx: None,
                     source="user")
    assert r.register(mine) is False
    assert r.resolve(xa.FILER, "cursor_up").source == "builtin"
    assert r.register(mine, override=True) is True
    assert r.resolve(xa.FILER, "cursor_up").source == "user"


def test_dropping_user_actions_restores_the_builtin_they_shadowed():
    r = xa._new_registry()
    r.register(xa.Action(name="cursor_up", context=xa.FILER,
                         func=lambda ctx: None, source="user"), override=True)
    # The built-in stays reachable while shadowed — that is what makes wrapping
    # one possible instead of replacing it outright.
    assert r.builtin(xa.FILER, "cursor_up").source == "builtin"
    assert r.unregister_source("user") == 1
    assert r.resolve(xa.FILER, "cursor_up").source == "builtin"


def test_generation_bumps_on_every_mutation():
    r = xa._new_registry()
    before = r.generation
    r.register(xa.Action(name="mine", context=xa.FILER, func=lambda ctx: None,
                         source="user"))
    assert r.generation > before
    after = r.generation
    r.unregister_source("user")
    assert r.generation > after


# --------------------------------------------------------------------------- #
# 2. Context key resolution
# --------------------------------------------------------------------------- #

@pytest.fixture
def kb():
    return KeyBindings(keymap_presets.table(keymap_presets.AFX))


def test_filer_resolves_every_default_key_exactly_as_the_flat_table_did(kb):
    """The compatibility guarantee for the registry refactor: for the shipped
    keymap, resolving in the ``filer`` context gives the same answer the old
    context-free lookup gave, for every key it binds and both selection states."""
    def event_for(parsed):
        identity, mods, mode = parsed
        if mode == "char":
            return key(identity, identity, mods)
        char = identity if len(identity) == 1 else None
        if char and "shift" in mods:
            char = char.upper()
        return key(identity, char, mods)

    seen = set()
    for parsed, _name, _sel in kb._context_entries(xa.FILER):
        if parsed in seen:
            continue
        seen.add(parsed)
        event = event_for(parsed)
        for has_sel in (False, True):
            assert (kb.find_action_for_event(event, has_sel)
                    == kb.find_action_for_event(event, has_sel, xa.FILER)), parsed
    assert len(seen) > 50  # the keymap really was walked


def test_viewer_local_keys_resolve_without_any_config_entry(kb):
    """Nothing in KEY_BINDINGS mentions these, and they still work — the
    defaults come off the action itself."""
    assert "file_diff.next_block" not in keymap_presets.table(keymap_presets.AFX)
    assert kb.find_action_for_event(key("n", "n"), False,
                                    xa.FILE_DIFF) == "file_diff.next_block"
    assert kb.find_action_for_event(key("pagedown"), False,
                                    xa.TEXT_VIEWER) == "text_viewer.page_down"
    assert kb.find_action_for_event(key("tab"), False,
                                    xa.DIR_DIFF) == "dir_diff.switch_side"


def test_the_same_key_means_different_things_in_different_contexts(kb):
    """``-`` is the file list's pane reset and the image viewer's zoom out; the
    arrows are the file list's cursor and the diff viewer's scroll. Under the
    flat table which one won came down to dict order."""
    assert kb.find_action_for_event(key("-", "-"), False, xa.FILER) == "reset_pane_boundary"
    assert kb.find_action_for_event(key("-", "-"), False, xa.IMAGE_VIEWER) == "image_viewer.zoom_out"
    assert kb.find_action_for_event(key("down"), False, xa.FILER) == "cursor_down"
    assert kb.find_action_for_event(key("down"), False, xa.FILE_DIFF) == "file_diff.scroll_down"
    assert kb.find_action_for_event(key("down"), False, xa.IMAGE_VIEWER) == "image_viewer.next"


def test_a_rebound_viewer_action_wins_over_its_default():
    bindings = dict(keymap_presets.table(keymap_presets.AFX))
    bindings["file_diff.next_block"] = ["j"]
    kb = KeyBindings(bindings)
    assert kb.find_action_for_event(key("j", "j"), False, xa.FILE_DIFF) == "file_diff.next_block"
    assert kb.find_action_for_event(key("n", "n"), False, xa.FILE_DIFF) is None
    # ...and the sibling default it did not touch is unaffected.
    assert kb.find_action_for_event(key("n", "N", {"shift"}), False,
                                    xa.FILE_DIFF) == "file_diff.prev_block"


def test_a_dotted_prefix_scopes_a_shared_action_to_one_context():
    """``'file_diff.quit'`` rebinds quit inside the file diff viewer only."""
    bindings = dict(keymap_presets.table(keymap_presets.AFX))
    bindings["file_diff.quit"] = ["X"]
    kb = KeyBindings(bindings)
    assert kb.find_action_for_event(key("x", "x"), False, xa.FILE_DIFF) == "quit"
    # The scoped entry replaces the inherited one in that context...
    assert kb.find_action_for_event(key("q", "q"), False, xa.FILE_DIFF) is None
    # ...and leaves every other surface alone.
    assert kb.find_action_for_event(key("q", "q"), False, xa.FILER) == "quit"
    assert kb.find_action_for_event(key("q", "q"), False, xa.TEXT_VIEWER) == "quit"


@pytest.mark.parametrize("context", [xa.FILER, xa.TEXT_VIEWER, xa.IMAGE_VIEWER,
                                     xa.FILE_DIFF, xa.DIR_DIFF])
def test_no_two_actions_in_a_context_fight_over_a_key(context, kb):
    """Within one surface a key must mean one thing — the exception being a pair
    whose selection requirements are disjoint ('M' is move-files with a
    selection and create-directory without one), which is deliberate."""
    from collections import defaultdict
    by_key = defaultdict(list)
    for parsed, name, selection in kb._context_entries(context):
        by_key[parsed].append((name, selection))
    for parsed, bound in by_key.items():
        if len(bound) == 1:
            continue
        requirements = {selection for _name, selection in bound}
        assert requirements == {"required", "none"}, (context, parsed, bound)


def test_get_keys_for_action_reports_what_the_context_will_use(kb):
    assert kb.get_keys_for_action("file_diff.next_block", xa.FILE_DIFF) == (["n"], "any")
    # Without a context the flat dict alone answers, and it has no such entry.
    assert kb.get_keys_for_action("file_diff.next_block") == ([], "any")


def test_a_config_missing_an_action_still_gets_its_keys():
    """``_copy_missing_fields`` can add a missing config *field* but never a
    missing key inside ``KEY_BINDINGS``, so an action added after a user wrote
    their config would otherwise be unreachable forever."""
    bindings = dict(keymap_presets.table(keymap_presets.AFX))
    del bindings["image_viewer.zoom_in"]
    kb = KeyBindings(bindings)
    assert kb.find_action_for_event(key("+", "+"), False,
                                    xa.IMAGE_VIEWER) == "image_viewer.zoom_in"


def test_the_context_table_is_rebuilt_when_the_registry_changes(kb):
    assert kb.find_action_for_event(key("z", "z"), False, xa.FILER) is None
    kb._bindings = dict(kb._bindings, mine=["Z"])
    xa.registry.register(xa.Action(name="mine", context=xa.FILER,
                                   func=lambda ctx: None, source="user"))
    try:
        assert kb.find_action_for_event(key("z", "z"), False, xa.FILER) == "mine"
    finally:
        xa.registry.unregister_source("user")
    assert kb.find_action_for_event(key("z", "z"), False, xa.FILER) is None


# --------------------------------------------------------------------------- #
# 2b. Renamed actions and their aliases
# --------------------------------------------------------------------------- #

# Every rename that has shipped, as (old name, current name, context). An entry
# here may never be deleted: the alias is the only thing keeping a config that
# predates the rename working.
SHIPPED_RENAMES = [
    ("search", "isearch", xa.FILER),
    ("search_dialog", "find_files", xa.FILER),
    ("search_content", "find_in_files", xa.FILER),
    ("sort_menu", "sort", xa.FILER),
    ("drives_dialog", "drives", xa.FILER),
    ("rename_file", "rename", xa.FILER),
    ("select_file", "toggle_select_down", xa.FILER),
    ("select_file_up", "toggle_select_up", xa.FILER),
    ("select_all_files", "toggle_select_files", xa.FILER),
    ("select_all_items", "toggle_select_items", xa.FILER),
    ("image_zoom_in", "image_viewer.zoom_in", xa.IMAGE_VIEWER),
    ("image_zoom_out", "image_viewer.zoom_out", xa.IMAGE_VIEWER),
    ("image_zoom_reset", "image_viewer.zoom_reset", xa.IMAGE_VIEWER),
    ("image_next", "image_viewer.next", xa.IMAGE_VIEWER),
    ("image_prev", "image_viewer.prev", xa.IMAGE_VIEWER),
    ("image_scroll_up", "image_viewer.pan_up", xa.IMAGE_VIEWER),
    ("image_scroll_down", "image_viewer.pan_down", xa.IMAGE_VIEWER),
    ("image_scroll_left", "image_viewer.pan_left", xa.IMAGE_VIEWER),
    ("image_scroll_right", "image_viewer.pan_right", xa.IMAGE_VIEWER),
]


@pytest.mark.parametrize("old, current, context", SHIPPED_RENAMES)
def test_every_shipped_rename_keeps_its_alias(old, current, context):
    r = xa._new_registry()
    assert r.resolve(context, current) is not None, f"{current} is not registered"
    assert r.canonical(context, old) == current, f"{old} lost its alias"


def test_a_config_binding_an_old_name_still_works():
    """The whole point of aliases: a config written before a rename keeps
    working, key for key."""
    bindings = {old: ["Z"] for old, _c, _x in SHIPPED_RENAMES if _x == xa.FILER}
    kb = KeyBindings(bindings)
    for old, current, context in SHIPPED_RENAMES:
        if context is not xa.FILER:
            continue
        assert kb.find_action_for_event(key("z", "z"), True, context) is not None
        assert kb.get_keys_for_action(current, context)[0] == ["Z"], current


def test_an_old_viewer_name_still_reaches_its_viewer():
    # A config from before the rename: the old spelling, and only the old one.
    bindings = dict(keymap_presets.table(keymap_presets.AFX))
    del bindings["image_viewer.zoom_in"]
    bindings["image_zoom_in"] = ["Z"]
    kb = KeyBindings(bindings)
    assert kb.find_action_for_event(key("z", "z"), False,
                                    xa.IMAGE_VIEWER) == "image_viewer.zoom_in"
    assert kb.get_keys_for_action("image_viewer.zoom_in",
                                  xa.IMAGE_VIEWER)[0] == ["Z"]


def test_the_current_name_wins_when_a_config_has_both():
    """A config half-migrated — the new name added, the old one left behind —
    must not depend on which the dict happens to list first."""
    for order in (("image_zoom_in", "image_viewer.zoom_in"),
                  ("image_viewer.zoom_in", "image_zoom_in")):
        bindings = {}
        for name in order:
            bindings[name] = ["Y"] if name == "image_zoom_in" else ["Z"]
        kb = KeyBindings(bindings)
        assert kb.get_keys_for_action("image_viewer.zoom_in",
                                      xa.IMAGE_VIEWER)[0] == ["Z"], order
        assert kb.find_action_for_event(key("z", "z"), False,
                                        xa.IMAGE_VIEWER) == "image_viewer.zoom_in"
        assert kb.find_action_for_event(key("y", "y"), False,
                                        xa.IMAGE_VIEWER) is None


def test_the_shipped_template_uses_only_current_names():
    from xefm.config import deprecated_binding_names
    assert deprecated_binding_names(keymap_presets.table(keymap_presets.AFX)) == []


def test_an_old_name_is_reported_once_as_a_single_line():
    from xefm.config import deprecated_binding_names, deprecated_names_notice
    bindings = dict(keymap_presets.table(keymap_presets.AFX))
    for name in ("image_viewer.zoom_in", "image_viewer.pan_up", "sort"):
        del bindings[name]
    bindings.update({"image_zoom_in": ["+"], "image_scroll_up": ["Shift-UP"],
                     "sort_menu": ["S"]})

    pairs = dict(deprecated_binding_names(bindings))
    assert pairs == {"image_zoom_in": "image_viewer.zoom_in",
                     "image_scroll_up": "image_viewer.pan_up",
                     "sort_menu": "sort"}
    notice = deprecated_names_notice(bindings)
    assert notice.count("\n") == 0 and "3 old action name(s)" in notice


def test_a_name_spelled_both_ways_is_not_reported():
    from xefm.config import deprecated_binding_names
    bindings = dict(keymap_presets.table(keymap_presets.AFX), image_zoom_in=["+"])
    assert "image_viewer.zoom_in" in bindings   # the current spelling is there
    assert deprecated_binding_names(bindings) == []


def test_no_alias_collides_with_a_current_name():
    """An alias that is also somebody's current name would make resolution
    depend on lookup order — and would mean a rename had quietly reused a
    retired name for a different action."""
    r = xa._new_registry()
    for context in xa.CONTEXTS:
        current = {a.name for a in r.actions(context)}
        for old in r.aliases_in(context):
            assert old not in current, (context, old)


# --------------------------------------------------------------------------- #
# 3. Loading ACTIONS / EVENT_HOOKS
# --------------------------------------------------------------------------- #

@pytest.fixture
def clean_registry():
    """Keep the process-wide registry and hook table out of other tests."""
    yield
    xa.registry.unregister_source("user")
    user_api.hooks.clear()


def config_with(**attrs):
    cfg = DefaultConfig()
    for name, value in attrs.items():
        setattr(cfg, name, value)
    return cfg


def test_a_bare_callable_is_the_simple_form(clean_registry):
    def mine(ctx):
        pass

    warnings, actions_n, hooks_n, *_ = user_api.load_user_entries(config_with(ACTIONS={"mine": mine}))
    assert warnings == []
    assert (actions_n, hooks_n) == (1, 0)
    loaded = xa.registry.resolve(xa.FILER, "mine")
    assert loaded.func is mine and loaded.is_user


def test_shadowing_a_builtin_needs_an_explicit_override(clean_registry):
    def mine(ctx):
        pass

    warnings, actions_n, *_ = user_api.load_user_entries(config_with(ACTIONS={"quit": mine}))
    assert actions_n == 0
    assert len(warnings) == 1 and "override" in warnings[0]
    assert xa.registry.resolve(xa.FILER, "quit").source == "builtin"

    warnings, actions_n, *_ = user_api.load_user_entries(
        config_with(ACTIONS={"quit": {"func": mine, "override": True}}))
    assert warnings == [] and actions_n == 1
    assert xa.registry.resolve(xa.FILER, "quit").func is mine


def test_reloading_replaces_every_previous_user_entry(clean_registry):
    user_api.load_user_entries(config_with(ACTIONS={"first": lambda ctx: None}))
    user_api.load_user_entries(config_with(ACTIONS={"second": lambda ctx: None}))
    assert xa.registry.resolve(xa.FILER, "first") is None
    assert xa.registry.resolve(xa.FILER, "second") is not None


@pytest.mark.parametrize("spec, fragment", [
    (42, "must be a function or a dict"),
    ({"description": "no func here"}, "no callable 'func'"),
    ({"func": lambda ctx: None, "context": "nope"}, "unknown context"),
    ({"func": lambda ctx: None, "context": "text_viewer"}, "accepted only in"),
])
def test_a_malformed_action_is_one_warning_not_a_failure(spec, fragment, clean_registry):
    warnings, actions_n, *_ = user_api.load_user_entries(
        config_with(ACTIONS={"mine": spec, "fine": lambda ctx: None}))
    assert actions_n == 1  # the good one still loaded
    assert len(warnings) == 1 and fragment in warnings[0]


def test_hooks_load_and_unknown_events_warn(clean_registry):
    def hook(ctx, event):
        pass

    warnings, _, hooks_n, *_ = user_api.load_user_entries(config_with(
        EVENT_HOOKS={"startup": [hook], "quit": hook, "nope": [hook]}))
    assert hooks_n == 2  # a bare callable is accepted alongside a list
    assert len(warnings) == 1 and "not a known event" in warnings[0]
    assert user_api.hooks.get("startup") == [hook]
    assert user_api.hooks.get("quit") == [hook]


def test_validation_reports_without_loading(clean_registry):
    cfg = config_with(ACTIONS={"quit": lambda ctx: None})
    assert len(user_api.validate_user_entries(cfg)) == 1
    assert xa.registry.user_actions() == []          # nothing was installed
    assert config_manager.validate_config(cfg)       # and it reaches validate_config


def test_the_preview_notice_only_appears_when_a_preview_table_is_used():
    assert user_api.preview_notice() is None
    notice = user_api.preview_notice(hooks=1, menu_items=2)
    assert "Preview" in notice and "1 event hook(s)" in notice \
        and "2 menu item(s)" in notice
    assert "action" not in notice


def test_a_hook_that_raises_is_logged_not_propagated(clean_registry):
    ran = []

    def boom(ctx, event):
        raise RuntimeError("nope")

    def after(ctx, event):
        ran.append(event.name)

    user_api.load_user_entries(config_with(EVENT_HOOKS={"startup": [boom, after]}))
    # The bad hook does not abort the ones behind it.
    assert user_api.hooks.fire("startup", None) is False
    assert ran == ["startup"]


def test_a_hook_written_for_the_old_arguments_is_refused_at_load(clean_registry):
    """Every hook is fn(ctx, event). One that cannot be called that way would
    fail on every firing, so it is named once, at load, and left out."""
    def old_style(ctx, pane, old, new):
        pass

    def bare(ctx):
        pass

    def fine(ctx, event, *rest):
        pass

    warnings, _, hooks_n, *_ = user_api.load_user_entries(config_with(
        EVENT_HOOKS={"directory_changed": [old_style, fine], "startup": bare}))
    assert hooks_n == 1
    assert user_api.hooks.get("directory_changed") == [fine]
    assert len(warnings) == 2
    assert all("cannot be called as fn(ctx, event)" in w for w in warnings)


def test_an_action_that_cannot_take_ctx_is_refused(clean_registry):
    warnings, actions_n, *_ = user_api.load_user_entries(config_with(
        ACTIONS={"mine": lambda: None, "ok": lambda ctx, extra=1: None}))
    assert actions_n == 1
    assert "cannot be called as fn(ctx)" in warnings[0]


def test_hook_event_carries_the_facts_as_attributes():
    event = user_api.HookEvent("directory_changed", pane="p", old_path=1, new_path=2)
    assert (event.name, event.pane, event.old_path, event.new_path) == \
        ("directory_changed", "p", 1, 2)
    assert "new_path=2" in repr(event)


# --------------------------------------------------------------------------- #
# 4. The façade, against a live app
# --------------------------------------------------------------------------- #

@pytest.fixture
def app_with(request):
    """Build a real XeFMApp over a memory backend, with a config of the test's
    choosing, and restore the shared singletons afterwards."""
    made = []

    def build(**config_attrs):
        tmp = tempfile.mkdtemp()
        cfgdir = tempfile.mkdtemp()
        for name in ("a.txt", "b.docx", "c.docx", "d.pdf"):
            with open(os.path.join(tmp, name), "w") as fh:
                fh.write("x")
        os.makedirs(os.path.join(tmp, "sub"), exist_ok=True)

        cfg = config_with(**config_attrs)
        saved = (config_manager.config, config_manager._key_bindings)
        config_manager.config = cfg
        config_manager._key_bindings = None

        sm = XeFMStateManager(db_path=os.path.join(cfgdir, "state.db"))
        backend = create_backend("memory")
        backend.open()
        app = xefm_app.XeFMApp(backend, tmp, tmp, left_provided=True,
                               right_provided=True, state_manager=sm)
        app._settle_listings()
        made.append((app, backend, sm, tmp, cfgdir, saved))
        return app, tmp

    yield build

    for app, backend, sm, tmp, cfgdir, saved in made:
        try:
            app._restore_streams()
            app.file_monitor.stop_monitoring()
            backend.close()
            if hasattr(sm, "close"):
                sm.close()
        except Exception:
            pass
        config_manager.config, config_manager._key_bindings = saved
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(cfgdir, ignore_errors=True)
    xa.registry.unregister_source("user")
    user_api.hooks.clear()


def test_a_user_action_runs_from_the_key_it_is_bound_to(app_with):
    def select_docs(ctx):
        ctx.pane.select(lambda e: e.suffix == ".docx")

    bindings = dict(keymap_presets.table(keymap_presets.AFX), **{"select-docs": ["Shift-Z"]})
    app, tmp = app_with(ACTIONS={"select-docs": select_docs}, KEY_BINDINGS=bindings)

    app.on_event(key("z", "Z", {"shift"}))
    chosen = sorted(os.path.basename(p) for p in app.active_pane()["selected_files"])
    assert chosen == ["b.docx", "c.docx"]


def test_invoke_from_an_overriding_action_reaches_the_builtin(app_with):
    seen = []

    def loud_quit(ctx):
        seen.append("user")
        ctx.invoke("quit")

    app, _ = app_with(ACTIONS={"quit": {"func": loud_quit, "override": True}})
    app.confirm_quit = lambda: seen.append("builtin")
    app.dispatch("quit")
    assert seen == ["user", "builtin"]


def test_invoke_runs_a_builtin_by_name(app_with):
    def to_the_end(ctx):
        ctx.invoke("select_all")

    app, _ = app_with(ACTIONS={"pick-all": to_the_end})
    app.dispatch("pick-all")
    assert len(app.active_pane()["selected_files"]) == 5


def test_actions_describe_each_action_with_its_current_keys(app_with):
    captured = {}

    def probe(ctx):
        captured["infos"] = {a.name: a for a in ctx.actions()}
        captured["names"] = ctx.action_names()

    # select_all rebound, so the keys read back are the config's own
    bindings = dict(keymap_presets.table(keymap_presets.AFX), select_all=["Shift-Z"])
    app, _ = app_with(ACTIONS={"probe": {"func": probe, "description": "Look around"}},
                      KEY_BINDINGS=bindings)
    app.dispatch("probe")
    infos = captured["infos"]
    assert list(infos) == captured["names"]
    assert infos["select_all"].keys == ("Shift-Z",)
    assert "isearch" in infos and "search" in infos["isearch"].aliases
    assert infos["select_all"].description
    assert infos["probe"].description == "Look around"
    assert infos["probe"].keys == ()


def test_an_action_that_raises_leaves_the_app_running(app_with):
    def boom(ctx):
        raise ValueError("bad action")

    app, _ = app_with(ACTIONS={"boom": boom})
    assert app.dispatch("boom") is True   # handled, screen repainted
    assert app.dispatch("cursor_down") is True   # and the app still works


def test_pane_api_reads_and_moves_the_cursor(app_with):
    captured = {}

    def probe(ctx):
        captured["names"] = [e.name for e in ctx.pane.entries]
        captured["dirs"] = [e.name for e in ctx.pane.entries if e.is_dir]
        ctx.pane.cursor = 999                      # clamped, not an error
        captured["cursor"] = ctx.pane.cursor
        captured["focused"] = ctx.pane.focused.name
        captured["other_is_other"] = ctx.other.name != ctx.pane.name
        captured["size"] = ctx.pane.entries[0].size

    app, _ = app_with(ACTIONS={"probe": probe})
    app.dispatch("probe")
    assert captured["dirs"] == ["sub"]
    assert captured["cursor"] == len(captured["names"]) - 1
    assert captured["focused"] == captured["names"][-1]
    assert captured["other_is_other"] is True
    assert captured["size"] >= 0


def test_pane_api_select_and_unselect_are_additive(app_with):
    counts = {}

    def probe(ctx):
        counts["added"] = ctx.pane.select(lambda e: e.suffix == ".docx")
        counts["again"] = ctx.pane.select(lambda e: e.suffix == ".docx")
        counts["selected"] = len(ctx.pane.selected())
        counts["removed"] = ctx.pane.unselect(lambda e: e.name == "b.docx")
        counts["left"] = [e.name for e in ctx.pane.selected()]
        ctx.pane.unselect()
        counts["cleared"] = len(ctx.pane.selected())

    app, _ = app_with(ACTIONS={"probe": probe})
    app.dispatch("probe")
    assert counts["added"] == 2
    assert counts["again"] == 0        # already selected, not double counted
    assert counts["selected"] == 2
    assert counts["removed"] == 1
    assert counts["left"] == ["c.docx"]
    assert counts["cleared"] == 0


def test_a_predicate_that_raises_matches_nothing(app_with):
    result = {}

    def probe(ctx):
        result["n"] = ctx.pane.select(lambda e: 1 / 0)

    app, _ = app_with(ACTIONS={"probe": probe})
    app.dispatch("probe")
    assert result["n"] == 0


def test_pane_api_cd_navigates(app_with):
    def go(ctx):
        ctx.pane.cd(ctx.pane.path / "sub")

    app, tmp = app_with(ACTIONS={"go": go})
    app.dispatch("go")
    app._settle_listings()
    assert app.active_pane()["path"].name == "sub"


def test_pane_api_cd_accepts_a_pathlib_path(app_with):
    # #506: a pathlib.Path has iterdir() but none of XeFM's Path methods, so
    # storing it as the pane's path failed every frame on path.is_remote().
    import pathlib

    holder = {}
    app, tmp = app_with(ACTIONS={
        "go": lambda ctx: ctx.other.cd(pathlib.Path(holder["tmp"]) / "sub")})
    holder["tmp"] = tmp
    app.dispatch("go")
    app._settle_listings()
    other = app.pm.get_inactive_pane()["path"]
    assert isinstance(other, Path)
    assert other.name == "sub"
    app.panel.render()


# --- events ---------------------------------------------------------------- #

def test_startup_and_quit_hooks_fire(app_with):
    seen = []
    app, _ = app_with(EVENT_HOOKS={"startup": [lambda ctx, e: seen.append(e.name)],
                                   "quit": [lambda ctx, e: seen.append(e.name)]})
    app.backend.run_event_loop = lambda cb: None
    app.run()
    assert seen == ["startup"]
    app.backend.quit = lambda: None
    app._quit()
    assert seen == ["startup", "quit"]


def test_directory_changed_fires_once_per_real_change(app_with):
    seen = []

    def hook(ctx, event):
        seen.append((event.pane.name, os.path.basename(str(event.old_path)),
                     os.path.basename(str(event.new_path))))

    app, tmp = app_with(EVENT_HOOKS={"directory_changed": [hook]})
    assert seen == []                      # the startup listings are not a change

    pane = app.active_pane()
    app._go_to_dir(pane, Path(os.path.join(tmp, "sub")), None)
    app._settle_listings()
    assert len(seen) == 1
    assert seen[0][0] == "left" and seen[0][2] == "sub"

    # A re-list of the same directory is not a directory change.
    app._relist(pane)
    app._settle_listings()
    assert len(seen) == 1


def test_file_open_can_claim_the_open(app_with):
    seen = []

    def route(ctx, event):
        seen.append(event.path.name)
        return event.path.suffix == ".pdf"

    app, _ = app_with(EVENT_HOOKS={"file_open": [route]})
    opened = []
    app._open_viewer = lambda *a, **k: opened.append("viewer")

    pane = app.active_pane()
    names = [f.name for f in pane["files"]]

    pane["focused_index"] = names.index("d.pdf")
    app._open(pane)
    assert seen == ["d.pdf"] and opened == []       # claimed

    pane["focused_index"] = names.index("a.txt")
    app._open(pane)
    assert seen == ["d.pdf", "a.txt"] and opened == ["viewer"]   # fell through


def test_a_file_association_runs_an_action_for_any_verb(app_with):
    """FILE_ASSOCIATIONS can name an action instead of a handler or a program:
    an extension's (os-preview's preview.show) or the config's own. From
    Enter, open and view it acts on the entry under the cursor alone, marks
    or not; from edit, on the selection, as edit_file does."""
    seen = []

    def peek(ctx):
        marked = ctx.pane.selected()
        seen.append([e.name for e in marked] if marked else ctx.pane.focused.name)

    app, _ = app_with(
        ACTIONS={"peek.show": peek},
        FILE_ASSOCIATIONS=[
            {"pattern": "*.pdf", "enter|open|view|edit": {"action": "peek.show"}},
            {"pattern": "*.docx", "enter": {"action": "peek.show"}},
        ])
    opened, launched = [], []
    app._open_viewer = lambda *a, **k: opened.append("viewer")
    app._launch_associated = lambda entries, command: launched.append(command) or True
    pane = app.active_pane()
    names = [f.name for f in pane["files"]]

    pane["focused_index"] = names.index("d.pdf")
    app._open(pane)
    app.view_file()
    app.open_with_os()
    app.edit_file()
    pane["focused_index"] = names.index("b.docx")
    app._open(pane)
    assert seen == [["d.pdf"]] * 4 + [["b.docx"]]
    assert opened == [] and launched == []

    # With marks, Enter/open/view still reach the cursor's entry alone, and
    # the marks are back afterwards.
    seen.clear()
    marks = {str(f) for f in pane["files"] if f.name in ("a.txt", "d.pdf")}
    pane["selected_files"] = set(marks)
    pane["focused_index"] = names.index("d.pdf")
    app._open(pane)
    app.view_file()
    app.open_with_os()
    assert seen == [["d.pdf"]] * 3
    assert pane["selected_files"] == marks


def test_edit_runs_an_action_on_its_own_files_only(app_with):
    """edit_files batches an action like a command: it gets the selected files
    whose rule names it, and the rest go to TEXT_EDITOR."""
    seen = []
    app, _ = app_with(
        ACTIONS={"peek.show": lambda ctx: seen.append(
            sorted(e.name for e in ctx.pane.selected()))},
        FILE_ASSOCIATIONS=[{"pattern": "*.pdf", "edit": {"action": "peek.show"}}])
    launched = []
    app._launch_associated = lambda entries, command: launched.append(
        [e.name for e in entries]) or True
    app._run_editor = lambda argv, label: launched.append(
        [os.path.basename(a) for a in argv[1:]]) or True
    pane = app.active_pane()
    marks = {str(f) for f in pane["files"] if f.name in ("a.txt", "d.pdf")}
    pane["selected_files"] = set(marks)
    app.edit_files()
    assert seen == [["d.pdf"]]
    assert launched == [["a.txt"]]
    assert pane["selected_files"] == marks


def _mark(pane, *names):
    pane["selected_files"] = {str(f) for f in pane["files"] if f.name in names}


def _focus(pane, name):
    pane["focused_index"] = [f.name for f in pane["files"]].index(name)


def test_view_files_sends_each_file_by_its_rule(app_with):
    """view_files: a command gets its files in one launch; the built-in
    viewer shows the first file left for it and names the rest."""
    app, _ = app_with(FILE_ASSOCIATIONS=[{"pattern": "*.pdf", "view": "pdfview"}])
    opened, launched, logged = [], [], []
    app._open_viewer = lambda entry, *a, **k: opened.append(entry.name)
    app._launch_associated = lambda entries, command, terminal=None: launched.append(
        (command[0], [e.name for e in entries])) or True
    app.log_info = app.log_warning = app.log_error = logged.append
    pane = app.active_pane()
    _mark(pane, "a.txt", "b.docx", "c.docx", "d.pdf", "sub")
    app.view_files()
    assert launched == [("pdfview", ["d.pdf"])]
    assert opened == ["a.txt"]
    assert "Not shown: b.docx, c.docx - the built-in viewer shows one file at a time" in logged
    assert "sub is a directory" in logged


def test_view_file_still_views_the_cursor_alone(app_with):
    app, _ = app_with()
    opened = []
    app._open_viewer = lambda entry, *a, **k: opened.append(entry.name)
    pane = app.active_pane()
    _mark(pane, "a.txt", "b.docx")
    _focus(pane, "d.pdf")
    app.view_file()
    assert opened == ["d.pdf"]


def test_open_items_with_os_sends_each_item_by_its_rule(app_with):
    seen = []
    app, _ = app_with(
        ACTIONS={"peek.show": lambda ctx: seen.append(
            sorted(e.name for e in ctx.pane.selected()))},
        FILE_ASSOCIATIONS=[{"pattern": "*.pdf", "open": {"action": "peek.show"}},
                           {"pattern": "c.docx", "open": None}])
    system = []
    app._open_with_system = lambda entries: system.append([e.name for e in entries])
    pane = app.active_pane()
    _mark(pane, "a.txt", "b.docx", "c.docx", "d.pdf")
    app.open_items_with_os()
    assert seen == [["d.pdf"]]
    assert system == [["a.txt", "b.docx"]]


def test_open_items_with_os_asks_before_many(app_with, monkeypatch):
    app, tmp = app_with()
    for i in range(12):
        with open(os.path.join(tmp, f"n{i:02}.txt"), "w") as fh:
            fh.write("x")
    app.reread()
    app._settle_listings()
    asked, system = [], []
    monkeypatch.setattr(xefm_app, "show_message_box",
                        lambda panel, text, **k: asked.append(k["on_result"]))
    app._open_with_system = lambda entries: system.append(len(entries))
    pane = app.active_pane()
    pane["selected_files"] = {str(f) for f in pane["files"] if f.name.endswith(".txt")}
    assert len(pane["selected_files"]) > app._OPEN_MANY
    app.open_items_with_os()
    assert system == [] and len(asked) == 1
    asked[0]("Open")
    assert system == [len(pane["selected_files"])]


def test_edit_file_edits_the_cursor_alone(app_with):
    app, _ = app_with()
    edited = []
    app._run_editor = lambda argv, label: edited.append(
        [os.path.basename(a) for a in argv[1:]]) or True
    pane = app.active_pane()
    _mark(pane, "b.docx", "d.pdf")
    _focus(pane, "a.txt")
    app.edit_file()
    assert edited == [["a.txt"]]


def test_a_file_association_naming_a_verb_action_is_ignored(app_with):
    """Enter running open_item would run Enter again; the rule is ignored and
    the default stands."""
    app, _ = app_with(FILE_ASSOCIATIONS=[
        {"pattern": "*.txt", "enter": {"action": "open_item"},
         "view": {"action": "view_file"}}])
    opened = []
    app._open_viewer = lambda *a, **k: opened.append("viewer")
    pane = app.active_pane()
    pane["focused_index"] = [f.name for f in pane["files"]].index("a.txt")
    app._open(pane)
    app.view_file()
    assert opened == ["viewer", "viewer"]


def test_file_open_does_not_fire_for_directories(app_with):
    seen = []
    app, _ = app_with(EVENT_HOOKS={"file_open": [lambda ctx, e: seen.append(e.path.name)]})
    pane = app.active_pane()
    pane["focused_index"] = [f.name for f in pane["files"]].index("sub")
    app._open(pane)
    app._settle_listings()
    assert seen == []
    assert app.active_pane()["path"].name == "sub"


def test_the_help_dialog_lists_the_config_s_own_actions(app_with):
    shown = {}

    def mine(ctx):
        pass

    app, _ = app_with(
        ACTIONS={"select-docs": {"func": mine, "description": "Select documents"}},
        KEY_BINDINGS=dict(keymap_presets.table(keymap_presets.AFX), **{"select-docs": ["Shift-Z"]}))
    app.panel.render = lambda *a, **k: None
    import xefm.app as module
    original = module.show_markdown
    module.show_markdown = lambda panel, text, **kw: shown.setdefault("text", text)
    try:
        app.show_help()
    finally:
        module.show_markdown = original
    assert "Your Actions (config.py)" in shown["text"]
    assert "Select documents" in shown["text"]
    assert "Shift-Y" in shown["text"]


def test_the_help_dialog_has_no_user_section_without_user_actions(app_with):
    shown = {}
    app, _ = app_with()
    app.panel.render = lambda *a, **k: None
    import xefm.app as module
    original = module.show_markdown
    module.show_markdown = lambda panel, text, **kw: shown.setdefault("text", text)
    try:
        app.show_help()
    finally:
        module.show_markdown = original
    assert "Your Actions" not in shown["text"]


# --- reload ----------------------------------------------------------------- #

def test_reload_config_installs_the_edited_actions_and_hooks(app_with, tmp_path):
    """Iterating on an action is edit-then-reload: the whole user layer is
    dropped and rebuilt from the file just read, with no restart."""
    import textwrap

    app, _ = app_with()
    saved_file = config_manager.config_file

    def write(body):
        path = tmp_path / "config.py"
        path.write_text(textwrap.dedent(body))
        config_manager.config_file = Path(str(path))

    try:
        write("""
            def first(ctx):
                ctx.message("first")

            class Config:
                ACTIONS = {'first': first}
                EVENT_HOOKS = {'startup': [lambda ctx, event: None]}
        """)
        app.reload_config()
        assert xa.registry.resolve(xa.FILER, "first") is not None
        assert len(user_api.hooks.get("startup")) == 1

        write("""
            def second(ctx):
                ctx.message("second")

            class Config:
                ACTIONS = {'second': second}
        """)
        app.reload_config()
        assert xa.registry.resolve(xa.FILER, "first") is None
        assert xa.registry.resolve(xa.FILER, "second") is not None
        assert user_api.hooks.get("startup") == []
    finally:
        config_manager.config_file = saved_file


def test_the_preview_notice_reaches_the_log_pane(app_with):
    lines = []
    app, _ = app_with(EVENT_HOOKS={"startup": lambda ctx, event: None})
    app.log_info = app.log_warning = app.log_error = lines.append          # replaced after startup logged its own
    app._load_user_entries(app.config)
    assert any("Preview" in line and "event hook" in line for line in lines)


def test_a_config_on_the_stable_tables_gets_no_preview_notice(app_with):
    lines = []
    app, _ = app_with(ACTIONS={"mine": lambda ctx: None})
    app.log_info = app.log_warning = app.log_error = lines.append
    # The developer's installed extensions report their own Preview use.
    with patch.object(config_manager, "extension_report", None):
        app._load_user_entries(app.config)
    assert not any("Preview" in line for line in lines)


def test_a_config_that_uses_none_of_it_says_nothing(app_with):
    lines = []
    app, _ = app_with()
    app.log_info = app.log_warning = app.log_error = lines.append
    # The developer's installed extension packages are reported here too, and
    # so is their ~/.xefm Python-packages sync (which goes stale whenever the
    # venv's own packages change); this test is about a config.py that uses
    # none of the API.
    with patch.object(config_manager, "extension_report", None), \
            patch.object(app, "_report_python_packages", lambda: None):
        app._load_user_entries(app.config)
    assert lines == []


# --- ctx.input(complete=...) (#717) ---------------------------------------- #

def _input_completer(app):
    app.dispatch("ask")
    return app.panel._layers[-1].widget._completion.completer


@pytest.mark.parametrize("complete, expected", [
    ("path", ["a.txt", "b.docx", "c.docx", "d.pdf", "sub" + os.sep]),
    ("directory", ["sub" + os.sep]),
])
def test_input_completes_paths_against_the_active_pane(app_with, complete, expected):
    app, _ = app_with(ACTIONS={"ask": lambda ctx: ctx.input("Where:", complete=complete)})
    completer = _input_completer(app)
    assert completer.get_candidates("", 0) == expected
    # Typed with "/", a directory ends with "/" on Windows too (#787).
    assert completer.get_candidates("./", 2) == [
        e.replace(os.sep, "/") for e in expected], "'.' is the pane's directory"


def test_input_without_complete_has_no_completion(app_with):
    app, _ = app_with(ACTIONS={"ask": lambda ctx: ctx.input("Name:")})
    app.dispatch("ask")
    assert app.panel._layers[-1].widget._completion is None


def test_an_unknown_complete_is_one_log_line_not_a_crash(app_with):
    app, _ = app_with(ACTIONS={"ask": lambda ctx: ctx.input("Where:", complete="url")})
    assert app.dispatch("ask") is True
    assert not app.panel.has_layers


# --- ctx.choose and its two dialogs (#467) ---------------------------------- #

def _top(app):
    return type(app.panel._layers[-1].widget).__name__


def test_choose_opens_the_compact_dialog_by_default(app_with):
    app, _ = app_with(ACTIONS={"pick": lambda ctx: ctx.choose("Pick", ["a", "b"])})
    app.dispatch("pick")
    assert _top(app) == "ChoiceDialog"


def test_choose_type_filter_opens_the_searchable_picker(app_with):
    def pick(ctx):
        ctx.choose("Pick", ["a", "b"], type="filter")

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    assert _top(app) == "FilterListDialog"


@pytest.mark.parametrize("dialog_type", ["choice", "filter"])
def test_choose_reports_the_chosen_index(app_with, dialog_type):
    got = []

    def pick(ctx):
        ctx.choose("Pick", ["alpha", "beta", "gamma"], type=dialog_type,
                   on_result=got.append)

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    dialog = app.panel._layers[-1].widget
    # Land on the third row and take it — the index is what the config gets,
    # whichever dialog drew it.
    for _ in range(2):
        dialog.handle_event(key("down"))
    dialog.handle_event(key("enter"))
    assert got == [2]


@pytest.mark.parametrize("dialog_type", ["choice", "filter"])
def test_choose_reports_none_on_cancel(app_with, dialog_type):
    got = []

    def pick(ctx):
        ctx.choose("Pick", ["alpha"], type=dialog_type, on_result=got.append)

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    app.panel._layers[-1].widget.handle_event(key("escape"))
    assert got == [None]


def test_the_filter_picker_searches_rather_than_times_out(app_with):
    """The reason ``type='filter'`` exists: the typed query narrows the list and
    stays, where the compact dialog's type-ahead is a jump that a second of
    quiet forgets."""
    def pick(ctx):
        ctx.choose("Pick", ["alpha", "beta", "gamma"], type="filter")

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    dialog = app.panel._layers[-1].widget
    for char in "mm":
        dialog.handle_event(key(char, char))
    assert dialog.list.items == ["gamma"]
    assert dialog.filter_edit.text == "mm"


def test_the_filter_picker_takes_the_pane_s_query_language(app_with):
    """Its filter is ``xefm.search_match``, so a config's list answers to
    whitespace-separated AND tokens and wildcards, exactly as the pane does."""
    def pick(ctx):
        ctx.choose("Pick", ["report 2024.txt", "report 2025.txt", "notes.md"],
                   type="filter")

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    dialog = app.panel._layers[-1].widget
    dialog._refilter("*.txt 2025")
    assert dialog.list.items == ["report 2025.txt"]


@pytest.mark.skipif(migemo_search._load_engine() is None,
                    reason="pymigemo not installed")
def test_the_filter_picker_finds_japanese_labels_from_romaji(app_with):
    """And it inherits Migemo with the matcher — the ask behind #467: a config's
    own list is searched in romaji, no IME."""
    def pick(ctx):
        ctx.choose("Pick", ["写真", "書類", "音楽"], type="filter")

    app, _ = app_with(ACTIONS={"pick": pick})
    app.dispatch("pick")
    dialog = app.panel._layers[-1].widget
    dialog._refilter("shashin")
    assert dialog.list.items == ["写真"]


def test_an_unknown_choose_type_is_one_log_line_not_a_crash(app_with):
    def pick(ctx):
        ctx.choose("Pick", ["a"], type="fancy")

    app, _ = app_with(ACTIONS={"pick": pick})
    assert app.dispatch("pick") is True
    assert not app.panel.has_layers


# --- the dispatch table ----------------------------------------------------- #

def test_every_registered_filer_action_has_a_handler(app_with):
    """The registry and the app must agree on what the file list can do — a name
    in one and not the other is a key that resolves to nothing."""
    app, _ = app_with()
    handlers = set(app._filer_handlers())
    # An action that carries its own func (a skill's, a theme's) needs none.
    registered = {a.name for a in xa.registry.actions(xa.FILER) if a.func is None}
    assert registered - handlers == set()
    assert handlers - registered == set()
