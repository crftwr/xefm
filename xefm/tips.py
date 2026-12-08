"""The Tip of the Day content (issue #261): a rotation of short feature
introductions shown by :mod:`xefm.tips_dialog`.

Each tip is a ``(title, body)`` pair. The body is Markdown (rendered by PuiKit's
``MarkdownView``), and may reference key bindings as ``{key:action}``
placeholders — :func:`render_tip` resolves those against the *live* keymap at
display time, so a tip never quotes a key the user has rebound away. Actions are
the same names the help dialog uses (``XeFMApp._HELP_SECTIONS``); an unbound
action renders as ``—``, exactly like help.

Adding a tip is appending a pair of ``[tip]`` IDs to :data:`_TIP_IDS`, with
its English in the core's ``en.toml`` (#882). The Welcome tip must stay
first (a fresh install starts the rotation at index 0), and — once a release
has shipped this list — new tips go at the **end, before the closing GitHub
tip**, rather than reordering: the app persists a position *into* this list,
so reordering makes a returning user see repeats or skips. The index is taken
modulo :func:`tip_count`, so growth itself is always safe.
"""

from __future__ import annotations

import re
from typing import Callable

from xefm import i18n as _i18n
from xefm.const import GITHUB_URL
from xefm.i18n import core as _tr, ids as _ids

#: ``{key:action}`` — the action name a placeholder carries. Dots included: an
#: action owned by one surface is qualified with it (``toggle_wrap``).
_KEY_REF = re.compile(r"\{key:([a-z0-9_.]+)\}")

#: The rotation, in display order: (title, Markdown body). The first entry is
#: the Welcome tip and must stay first — a fresh install starts the rotation at
#: index 0. Keep bodies to a few sentences; the dialog body scrolls, but a tip
#: should not need it.
#: The rotation as ``(title, body)`` ``[tip]`` IDs (#882): the English is in
#: the core's ``en.toml``, the translations beside it (a language may leave a
#: tip out; it then shows in English). ``{github}`` in a body is the project's
#: URL, put in when the tip is shown.
_TIP_IDS: tuple[tuple[str, str], ...] = (
    (_ids.tip("tip.welcome_to_xefm.title"), _ids.tip("tip.welcome_to_xefm.body")),
    (_ids.tip("tip.two_panes_one_target.title"), _ids.tip("tip.two_panes_one_target.body")),
    (_ids.tip("tip.select_several_files_at_once.title"), _ids.tip("tip.select_several_files_at_once.body")),
    (_ids.tip("tip.select_a_whole_run_of_files.title"), _ids.tip("tip.select_a_whole_run_of_files.body")),
    (_ids.tip("tip.jump_to_a_file_by_typing.title"), _ids.tip("tip.jump_to_a_file_by_typing.body")),
    (_ids.tip("tip.filter_the_listing.title"), _ids.tip("tip.filter_the_listing.body")),
    (_ids.tip("tip.search_the_whole_tree.title"), _ids.tip("tip.search_the_whole_tree.body")),
    (_ids.tip("tip.favorites.title"), _ids.tip("tip.favorites.body")),
    (_ids.tip("tip.jump_to_any_path.title"), _ids.tip("tip.jump_to_any_path.body")),
    (_ids.tip("tip.straight_to_the_top.title"), _ids.tip("tip.straight_to_the_top.body")),
    (_ids.tip("tip.revisit_recent_directories.title"), _ids.tip("tip.revisit_recent_directories.body")),
    (_ids.tip("tip.keep_the_panes_in_sync.title"), _ids.tip("tip.keep_the_panes_in_sync.body")),
    (_ids.tip("tip.sorting_fast_and_slow.title"), _ids.tip("tip.sorting_fast_and_slow.body")),
    (_ids.tip("tip.hidden_files.title"), _ids.tip("tip.hidden_files.body")),
    (_ids.tip("tip.pick_a_look.title"), _ids.tip("tip.pick_a_look.body")),
    (_ids.tip("tip.the_built_in_viewer.title"), _ids.tip("tip.the_built_in_viewer.body")),
    (_ids.tip("tip.hand_off_to_the_os.title"), _ids.tip("tip.hand_off_to_the_os.body")),
    (_ids.tip("tip.edit_in_your_editor.title"), _ids.tip("tip.edit_in_your_editor.body")),
    (_ids.tip("tip.archives_are_directories.title"), _ids.tip("tip.archives_are_directories.body")),
    (_ids.tip("tip.compare_files_and_directories.title"), _ids.tip("tip.compare_files_and_directories.body")),
    (_ids.tip("tip.compare_and_select.title"), _ids.tip("tip.compare_and_select.body")),
    (_ids.tip("tip.names_and_paths_to_the_clipboard.title"), _ids.tip("tip.names_and_paths_to_the_clipboard.body")),
    (_ids.tip("tip.a_shell_where_you_are.title"), _ids.tip("tip.a_shell_where_you_are.body")),
    (_ids.tip("tip.batch_rename_with_a_regex.title"), _ids.tip("tip.batch_rename_with_a_regex.body")),
    (_ids.tip("tip.remote_file_systems.title"), _ids.tip("tip.remote_file_systems.body")),
    (_ids.tip("tip.drives_and_locations.title"), _ids.tip("tip.drives_and_locations.body")),
    (_ids.tip("tip.connect_to_a_nas_without_leaving.title"), _ids.tip("tip.connect_to_a_nas_without_leaving.body")),
    (_ids.tip("tip.disconnect_and_eject_from_the_drives.title"), _ids.tip("tip.disconnect_and_eject_from_the_drives.body")),
    (_ids.tip("tip.rich_viewers_for_data_files.title"), _ids.tip("tip.rich_viewers_for_data_files.body")),
    (_ids.tip("tip.file_details_with_live_sizes.title"), _ids.tip("tip.file_details_with_live_sizes.body")),
    (_ids.tip("tip.sync_the_cursor_not_just_the.title"), _ids.tip("tip.sync_the_cursor_not_just_the.body")),
    (_ids.tip("tip.a_photo_tour_from_a_search.title"), _ids.tip("tip.a_photo_tour_from_a_search.body")),
    (_ids.tip("tip.fix_differences_right_in_the_diff.title"), _ids.tip("tip.fix_differences_right_in_the_diff.body")),
    (_ids.tip("tip.reuse_a_filter.title"), _ids.tip("tip.reuse_a_filter.body")),
    (_ids.tip("tip.complete_the_path.title"), _ids.tip("tip.complete_the_path.body")),
    (_ids.tip("tip.locked_archives.title"), _ids.tip("tip.locked_archives.body")),
    (_ids.tip("tip.your_ssh_hosts_ready_to_go.title"), _ids.tip("tip.your_ssh_hosts_ready_to_go.body")),
    (_ids.tip("tip.a_gui_in_the_browser_even.title"), _ids.tip("tip.a_gui_in_the_browser_even.body")),
    (_ids.tip("tip.start_where_you_mean_to.title"), _ids.tip("tip.start_where_you_mean_to.body")),
    (_ids.tip("tip.the_log_pane_is_a_pane.title"), _ids.tip("tip.the_log_pane_is_a_pane.body")),
    (_ids.tip("tip.take_the_log_with_you.title"), _ids.tip("tip.take_the_log_with_you.body")),
    (_ids.tip("tip.copy_here_paste_there.title"), _ids.tip("tip.copy_here_paste_there.body")),
    (_ids.tip("tip.make_xefm_yours.title"), _ids.tip("tip.make_xefm_yours.body")),
    (_ids.tip("tip.your_own_tools_one_keystroke_away.title"), _ids.tip("tip.your_own_tools_one_keystroke_away.body")),
    (_ids.tip("tip.associate_your_favorite_apps.title"), _ids.tip("tip.associate_your_favorite_apps.body")),
    (_ids.tip("tip.a_theme_of_your_very_own.title"), _ids.tip("tip.a_theme_of_your_very_own.body")),
    (_ids.tip("tip.walk_through_your_selection.title"), _ids.tip("tip.walk_through_your_selection.body")),
    (_ids.tip("tip.legacy_text_encodings.title"), _ids.tip("tip.legacy_text_encodings.body")),
    (_ids.tip("tip.japanese_search_without_an_ime.title"), _ids.tip("tip.japanese_search_without_an_ime.body")),
    (_ids.tip("tip.select_files_while_searching.title"), _ids.tip("tip.select_files_while_searching.body")),
    (_ids.tip("tip.every_action_one_search_away.title"), _ids.tip("tip.every_action_one_search_away.body")),
    (_ids.tip("tip.tabs_in_each_pane.title"), _ids.tip("tip.tabs_in_each_pane.body")),
    (_ids.tip("tip.preview_in_the_other_pane.title"), _ids.tip("tip.preview_in_the_other_pane.body")),
    (_ids.tip("tip.the_whole_tree_as_one_list.title"), _ids.tip("tip.the_whole_tree_as_one_list.body")),
    (_ids.tip("tip.deleted_but_not_gone.title"), _ids.tip("tip.deleted_but_not_gone.body")),
    (_ids.tip("tip.select_by_pattern.title"), _ids.tip("tip.select_by_pattern.body")),
    (_ids.tip("tip.rename_in_your_editor.title"), _ids.tip("tip.rename_in_your_editor.body")),
    (_ids.tip("tip.ask_the_os_index.title"), _ids.tip("tip.ask_the_os_index.body")),
    (_ids.tip("tip.bring_a_list_in.title"), _ids.tip("tip.bring_a_list_in.body")),
    (_ids.tip("tip.tag_your_files.title"), _ids.tip("tip.tag_your_files.body")),
    (_ids.tip("tip.find_duplicates_and_look_alikes.title"), _ids.tip("tip.find_duplicates_and_look_alikes.body")),
    (_ids.tip("tip.keep_working_while_it_copies.title"), _ids.tip("tip.keep_working_while_it_copies.body")),
    (_ids.tip("tip.documents_as_text.title"), _ids.tip("tip.documents_as_text.body")),
    (_ids.tip("tip.extensions.title"), _ids.tip("tip.extensions.body")),
    (_ids.tip("tip.let_an_ai_agent_do_it.title"), _ids.tip("tip.let_an_ai_agent_do_it.body")),
    (_ids.tip("tip.tabs_for_everything.title"), _ids.tip("tip.tabs_for_everything.body")),
    (_ids.tip("tip.every_screen_in_one_list.title"), _ids.tip("tip.every_screen_in_one_list.body")),
    (_ids.tip("tip.an_ai_agent_beside_your_files.title"), _ids.tip("tip.an_ai_agent_beside_your_files.body")),
    (_ids.tip("tip.ask_about_the_selection.title"), _ids.tip("tip.ask_about_the_selection.body")),
    (_ids.tip("tip.closing_loses_nothing.title"), _ids.tip("tip.closing_loses_nothing.body")),
    (_ids.tip("tip.xefm_from_the_shell.title"), _ids.tip("tip.xefm_from_the_shell.body")),
    (_ids.tip("tip.columns_your_way.title"), _ids.tip("tip.columns_your_way.body")),
    (_ids.tip("tip.open_with_another_app.title"), _ids.tip("tip.open_with_another_app.body")),
    (_ids.tip("tip.the_touch_bar.title"), _ids.tip("tip.the_touch_bar.body")),
    (_ids.tip("tip.tap_double_tap_long_press.title"), _ids.tip("tip.tap_double_tap_long_press.body")),
    (_ids.tip("tip.the_gamepad.title"), _ids.tip("tip.the_gamepad.body")),
    (_ids.tip("tip.two_screens.title"), _ids.tip("tip.two_screens.body")),
    (_ids.tip("tip.typing_on_a_touch_screen.title"), _ids.tip("tip.typing_on_a_touch_screen.body")),
    (_ids.tip("tip.back_on_android.title"), _ids.tip("tip.back_on_android.body")),
    (_ids.tip("tip.recipes_and_show_and_tell.title"), _ids.tip("tip.recipes_and_show_and_tell.body")),
    (_ids.tip("tip.bugs_ideas_requests.title"), _ids.tip("tip.bugs_ideas_requests.body")),
)

#: What a tip needs to be worth showing, by its title ID: a tip about a
#: feature this XeFM does not have is left out of the rotation. Each name is a
#: question the app answers (``XeFMApp._TIP_NEEDS``) the way its menus
#: decide whether the feature is there - a capability, not a platform - so a
#: tip goes wherever its feature does. A tip not named here is for everyone.
NEEDS: dict[str, tuple[str, ...]] = {
    # The system's file manager to reveal in (Finder, Explorer, xdg-open).
    "tip.hand_off_to_the_os.title": ("os_file_manager",),
    # Mounting a network share through the system (macOS, Windows).
    "tip.connect_to_a_nas_without_leaving.title": ("network_mount",),
    "tip.disconnect_and_eject_from_the_drives.title": ("network_mount",),
    # The ``xefm`` command (pip, Homebrew, a source checkout).
    "tip.a_gui_in_the_browser_even.title": ("cli",),
    "tip.start_where_you_mean_to.title": ("cli",),
    "tip.ask_the_os_index.title": ("os_index",),
    "tip.tag_your_files.title": ("tags",),
    # An AI agent installed to run.
    "tip.let_an_ai_agent_do_it.title": ("agents",),
    "tip.an_ai_agent_beside_your_files.title": ("agents",),
    "tip.ask_about_the_selection.title": ("agents",),
    "tip.closing_loses_nothing.title": ("agents",),
    # Extension packages from GitHub (XeFM Pocket downloads no code).
    "tip.extensions.title": ("downloads",),
    # The log under the panes, rather than on the Activity screen.
    "tip.the_log_pane_is_a_pane.title": ("log_pane",),
    # XeFM Pocket's own: a touch screen, a gamepad, two screens.
    "tip.the_touch_bar.title": ("touch",),
    "tip.tap_double_tap_long_press.title": ("touch",),
    "tip.the_gamepad.title": ("gamepad",),
    "tip.two_screens.title": ("two_screens",),
    "tip.typing_on_a_touch_screen.title": ("touch",),
    "tip.back_on_android.title": ("touch",),
}

_SOURCE = _i18n.read_source(_i18n.CORE_LOCALES).get("tip", {})

#: The tips in English, ``(title, body)`` - what the tests and
#: :func:`referenced_actions` read.
TIPS: tuple[tuple[str, str], ...] = tuple(
    (_SOURCE.get(t, t), _SOURCE.get(b, b).replace("{github}", GITHUB_URL))
    for t, b in _TIP_IDS)


def tip_count() -> int:
    """How many tips are in the rotation."""
    return len(TIPS)


def referenced_actions() -> set[str]:
    """Every keymap action named by a ``{key:...}`` placeholder across all
    tips — for tests to check against the real keymap, so a typo'd action name
    can't silently render as unbound."""
    actions: set[str] = set()
    for _title, body in TIPS:
        actions.update(_KEY_REF.findall(body))
    return actions


def rotation(has: Callable[[str], bool] | None = None) -> list[int]:
    """The tips worth showing, as indices into the whole list in its order:
    every tip whose :data:`NEEDS` ``has`` says yes to (``None``: every tip).
    The Welcome tip needs nothing, so the rotation is never empty."""
    if has is None:
        return list(range(len(_TIP_IDS)))
    return [i for i, (title_id, _body) in enumerate(_TIP_IDS)
            if all(has(need) for need in NEEDS.get(title_id, ()))]


def render_tip(index: int, resolve: Callable[[str], str] | None = None,
               reference: Callable[[str], str] | None = None) -> str:
    """The Markdown source for tip ``index`` (taken modulo the rotation):
    a heading from the title, then the body with every ``{key:action}``
    placeholder replaced.

    ``reference`` maps an action name to the Markdown that names it - the
    app's ``XeFMApp._tip_reference``: its keys, gamepad buttons and place in
    the menu bar - and wins over ``resolve``, which maps it to a key label put
    in a ``code`` span. With neither, the action name itself, keeping the text
    legible without an app around."""
    title_id, body_id = _TIP_IDS[index % len(_TIP_IDS)]
    title = _tr.tip(title_id)
    body = str(_tr.tip(body_id)).replace("{github}", GITHUB_URL)

    def sub(match: re.Match[str]) -> str:
        action = match.group(1)
        if reference is not None:
            return reference(action)
        label = resolve(action) if resolve is not None else action
        return f"`{label}`"

    return f"### {title}\n\n{_KEY_REF.sub(sub, body)}"
