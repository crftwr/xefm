#!/usr/bin/env python3
"""XeFM — a dual-pane file manager for the desktop and the terminal.

One widget model, realized per backend by PuiKit: a native desktop window on
Windows and macOS, a VT-terminal TUI on Windows, macOS and Linux, or a browser
tab. Pick with ``--backend``; nothing above the backend seam branches on it.

The storage-agnostic core is backend-independent — ``xefm.path.Path`` for
listing (local, S3, SFTP, archives), ``PaneManager`` / ``FileListManager`` for
pane state, ``xefm.config``'s keymap — and the view renders through a custom
``FilePane`` widget hosted in a PuiKit ``Panel`` layout.

Navigation (cursor, pane switch, arrow-key focus, descend / go up), selection,
sort, hidden-file toggle, filename filter and incremental search, the built-in
text and diff viewers, and the create / rename / batch-rename / favorites /
jump-to-path dialogs are all wired — as are file operations (copy / move /
delete, threaded with progress and per-conflict resolution via ``xefm.task``),
archive browsing, and remote storage (S3 / SFTP).

    python -m xefm                       # terminal (VT) — the default
    python -m xefm --backend gui         # native desktop window (Windows/macOS)
    python -m xefm --backend web         # browser tab
    python -m xefm --left ./xefm --right ./test
"""

# First, so the startup clock starts before the imports below (#1058).
from xefm import startup_timing as _startup

import argparse
import getpass
import importlib.util
import itertools
import contextlib
import os
import platform
import queue
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import types
import sys
import sysconfig
from pathlib import Path as _StdPath
from urllib.parse import quote, unquote, urlsplit

from puikit import EventType, Font, Item, Panel, PostEffect, Style, TextAttribute, Theme, VSplit, WindowStyle, derive_theme, mix
from puikit.panel import DrawContext

#: Whether the Panel answers if a pointer move changed what it drew (PuiKit's
#: ``dispatch_event`` for MOUSE_MOVE, which came with ``DrawContext.pointer_in``);
#: before that it always said False and every move had to redraw.

#: Starting a status poller and a poller deciding to end take this lock, so a
#: poller on its way out is never taken for one still watching (no GIL keeps
#: the check and the exit together).
_POLLER_LOCK = threading.Lock()


def _set_shader_cache_dir(path) -> None:
    """Where PuiKit keeps compiled shaders."""
    from puikit.background import set_shader_cache_dir
    set_shader_cache_dir(path)
from puikit.background import Scene, Shader, Wallpaper
from puikit.posteffect import PRESETS as _POST_EFFECT_PRESETS
from puikit.backends import create_backend
from puikit.menu import Menu, SEPARATOR
from puikit.text import elide
from puikit.layout import SizeRequest
from puikit.widgets import (BusyIndicator, LayoutView, LogView, MenuBar, Splitter,
                            show_message_box)
from puikit.widgets.base import Widget

from xefm import menu_when, surface_actions
from xefm import i18n as _i18n
from xefm.i18n import core as _tr, ids as _ids
from xefm.menu_when import MenuItem, Shortcut
from xefm import __version__ as _VERSION
from xefm import actions as _ctx
from xefm.actions import registry as _action_registry
from xefm.archive import (ArchiveFormatError, archive_format_for_name,
                          archive_format_label, archive_readable_formats,
                          archive_strip_suffix, archive_writable_formats,
                          get_archive_cache, get_member_archive_path,
                          release_archives_under, tar_zstd_supported)
from xefm.backend_detector import in_terminal
from xefm import updates
from xefm.keymaps import gamepad as _gamepad_keys
from xefm import gamepad_setup
# Every background scene XeFM offers is a render graph; a theme's ``animation`` key
# names one of these and ``_resolve_background`` turns it into a puikit ``Scene``.
from xefm.background_shaders import FOREGROUND_KINDS, SCENE_OPTIONS, SHADER_KINDS, is_graph
from xefm.config import (BUILTIN_HANDLERS, KeyBindings, apply_wide_chars, config_manager,
                         deprecated_names_notice,
                         get_action_for_file, get_builtin_handler_for_file,
                         get_config,
                         get_drive_locations,
                         get_command_for_file, has_explicit_association,
                         keys_label_for_action, printable_text_notice,
                         terminal_shadowed_notice)
from xefm.dir_scan import is_hidden, alloc_from_stat
from xefm.disk_usage import UsageScan, reports_allocation
from xefm.file_list_manager import FileListManager
from xefm.file_monitor_manager import FileMonitorManager
from xefm.file_pane import LC_BODY, LC_LARGE, FilePane, _mix
from xefm.filter_list_dialog import show_filter_list
from xefm.hint_bar import (draw_hints, draw_touch_bar, draw_touch_keyboard, hints_text, hover_part,
                           keyboard_width, note, run_target, touch_bar_event, touch_bar_height,
                           touch_bar_height_for)
from xefm.hint_bar import touch as hint_touch
from xefm.hint_bar import Hint, Key as HintKey, split
from xefm.dialog_geometry import panel_size, tap_height, tap_pitch
from xefm.touch_icons import ACTION_ICONS
from xefm.touch_recent import fallback_label, menu_label
from xefm.hint_bar import key as hint_key
from xefm.history_input_dialog import show_history_input
from xefm.completion import FilepathCompleter
from xefm.connect_dialog import open_connect_server, run_connecting
from xefm.input_dialog import show_input
from xefm.choice_dialog import show_choice_dialog
from xefm import favorites
from xefm import theme_actions
from xefm import attributes
from xefm import layouts
from xefm import file_users, tags
from xefm import trash
from xefm import netmount
from xefm import templates as templates_mod
from xefm import open_with
from xefm.options import OptionSet
from xefm.progressive_search_dialog import SearchFailed, show_progressive_search
from xefm import search_options as search_opts
from xefm import search_filters
from xefm.isearch_bar import ISearchBar
from xefm import filters
from xefm import name_key
from xefm import (content_read, document_text, keymap_presets, os_index,
                  similar_scan, tree_walk, xft)
from xefm.file_clipboard import FileClipboard, conflicts as clipboard_conflicts
from xefm.quick_view import QuickView
from xefm import event_log
from xefm import key_sequence
from xefm import screen_edge
from xefm.logging_handlers import without_timestamp
from xefm.log_manager import (LOG_ERROR_SOURCE, LOG_SOURCE, LOG_WARNING_SOURCE, clear_log_sink,
                              getLogger, route_library_logger, set_log_sink)
from xefm.pane_manager import PaneManager
from xefm import command_list
from xefm import path_list
from xefm import path_schemes
from xefm import vanished_dir
from xefm.path import Path
from xefm import search_match
from xefm import sort_keys
from xefm.state_manager import get_state_manager
from xefm.str_format import abbreviate_path, format_size
from xefm.tab_strip import NEW_TAB, Tab, TabStrip, strip_colors, tab_height
from xefm.terminal_sessions import ClosedAgent
from xefm.user_api import (ActionContext, PaneApi, hooks as _hooks,
                           load_user_entries, md_escape, menu_items as user_menu_items,
                           preview_notice, report_user_failure, run_guarded)
from xefm.batch_rename_dialog import show_batch_rename
from xefm.rename_check import obstacle
from xefm.remote_edit import EditSessions, RemoteChanged, can_write_back
from xefm.rename_in_editor import (UnlistableName, apply_plan, names_text,
                                   parse_plan)
from xefm.compare_dialog import show_compare_select
from xefm.compare_selection import compute_compare_selection
from xefm.sort_dialog import show_sort_dialog
from xefm.progress_manager import OperationType
from xefm.diff_viewer import show_diff_viewer
from xefm.directory_diff_viewer import show_directory_diff_viewer
from xefm.worker_pool import DaemonPool
from xefm.file_operations import shown_verb as _shown_verb
from xefm.file_operations import (CloseGate, FileOperationService,
                                  format_op_errors, format_op_summary,
                                  serialized_log, transfer_workers)
from xefm.task import Cancelled, Task, TaskManager, TaskStatus
from xefm.terminal_sessions import SessionRegistry
from xefm.text_dialog import show_markdown
from xefm.tips import rotation as tip_rotation, tip_count
from xefm.tips_dialog import show_tips_dialog
from xefm import image_decoders
from xefm.image_viewer import is_image_file, show_image_viewer
from xefm.text_viewer import looks_binary, show_text_viewer
from xefm.binary_compare import show_byte_comparison
from xefm.viewer_registry import rich_renderer_for

#: Share of the content area given to the file panes (vs the log pane) before
#: ``DEFAULT_LOG_HEIGHT_RATIO`` became the configurable default (#316). Kept as
#: the fallback default assumed for saved layouts that predate the config wiring
#: (see ``_restore_layout_and_paths``) and for a config that fails to load.
PANES_FRACTION = 0.74

#: Persistent, most-recent-first history of filename-filter patterns (fed by the
#: ';' Filter prompt), and the cap kept in the store.
_FILTER_HISTORY_KEY = "filter.history"
_FILTER_HISTORY_MAX = 100

#: Cap on the recent-directory history behind the History picker, applied both
#: in memory (``_record_history_path``) and when persisted to the state DB.
_HISTORY_MAX = 100

#: Tip-of-the-day rotation state (issue #261): whether the startup dialog is
#: enabled (the dialog's "Don't show tips at startup" checkbox writes it), the
#: index of the next unseen tip, and the local date it last opened at startup —
#: several launches in one day surface at most one tip.
#: What a key label reads when no context binds the action — the help dialog
#: and the tips both render this, and the help tells it apart from a real
#: binding by comparing against it rather than by how it looks.
UNBOUND_KEYS = "—"

#: The scheme of a Help-dialog link to an action's page
#: (``xefm-action:copy_files``). XeFM's own: the dialog's link handler takes
#: it and declines every other link, which PuiKit then opens as usual.
_ACTION_LINK = "xefm-action:"

_TIPS_ENABLED_KEY = "tips.enabled"
_TIPS_INDEX_KEY = "tips.index"
_TIPS_LAST_SHOWN_KEY = "tips.last_shown"


# --- theme palettes ----------------------------------------------------------
#
# Theme switching is pure intent, exactly as in PuiKit's demo catalog: the shell
# tags its panes with semantic surface roles (header / content / status) instead
# of hardcoded colors, and every widget reads its accent / selection / text
# colors from ``panel.theme`` at draw time (see ``PaneHeader`` / ``PaneFooter`` /
# ``StatusBar`` below). So cycling the active ``Theme`` (the ``toggle_color_scheme``
# action, bound to ``T``) recolors the whole file manager — chrome and file lists
# alike — with one assignment and no per-widget repaint logic; the surface
# backgrounds re-resolve from the new theme on the next render.
#
# Each theme is the base colors ``derive_theme`` needs; it computes the rest
# (hovers, borders, inactive selections, dividers) by lighten/darken/blend rules.
#   background — content surface (its luminance also picks the lift direction)
#   foreground — primary text          muted     — secondary text / dividers
#   accent     — focus / default bars  surface   — raised panels (header/popup)
#   selection  — active selection fill accent2   — secondary hue for chrome recipes
#
# The two chrome bars — the global ``status`` bar and each pane's ``footer`` — are
# separate surface roles, and both default to the accent. A theme overrides either
# with its own *recipe*: ``status``/``footer`` may be a Color or a callable taking
# the palette namespace ``p`` (``p["bg"]``, ``p["accent2"]``, …), so a bar can be a
# neutral gray, an accent2 blend, or anything expressible over the palette. Recipes
# blend with ``mix`` / ``lift`` (from puikit); the theme's headroom pass then keeps
# whatever a recipe produces legible. See puikit ``docs/color_system.md`` §7.


def _resolve_post_effect(value) -> "PostEffect | None":
    """Turn a theme's ``post_effect`` recommendation into a ``PostEffect`` (or
    ``None``). Accepts a named preset (``'crt'`` — see ``puikit.posteffect.PRESETS``),
    a params dict (``{'bloom': 0.3, 'scanline': 0.15, ...}``), an already-built
    ``PostEffect``, or ``None``/``''`` for "no effect". An unknown name or malformed
    dict resolves to ``None`` so a typo in config.py degrades to "no effect" rather
    than blocking startup."""
    if value is None or value == "":
        return None
    if isinstance(value, PostEffect):
        return value
    if isinstance(value, str):
        return _POST_EFFECT_PRESETS.get(value.strip().lower())
    if isinstance(value, dict):
        try:
            return PostEffect(**value)
        except TypeError:
            return None
    return None


#: XeFM's tuning for an animation background: slow and subdued, since it sits behind
#: a working file manager. ``color`` (theme foreground) and ``backdrop`` (theme
#: background) are filled per theme by ``_resolve_background`` so a scene stays
#: on-palette and legible. How opaque the UI is (so the background reads *through*
#: the panes where < 1) is a separate theme value (``opacity``), pushed via
#: ``set_surface_opacity`` — see ``_apply_surface_opacity``.
_ANIM_DEFAULTS = dict(speed=0.6, opacity=0.6)

#: The animation used when a theme asks for one without naming a type
#: (``animation: True``). The scenes themselves live in ``xefm.background_shaders``;
#: puikit's own ``'cube'`` remains valid but is a toolkit reference scene rather than
#: a production look.
_ANIM_DEFAULT_KIND = "starfield"

#: Per-kind param keys carried from the theme spec onto the puikit descriptor.
_ANIM_PARAMS = ("speed", "opacity", "color")
_WALLPAPER_PARAMS = ("fit", "opacity")


def _resolve_background(animation, wallpaper, *, color, backdrop):
    """Turn a theme's background choice into a puikit descriptor — a ``Scene``
    (animation), a ``Wallpaper`` (image), or ``None`` (solid) — mirroring
    ``_resolve_post_effect``. A theme names at most one, both separate from the base
    ``background`` *color*:

    * ``animation`` — the scene *type* string (``'starfield'``, ``'rain'``,
      ``'constellation'``, ``'grid'``, ``'wave'``; see ``xefm.background_shaders``),
      ``True`` (the tuned default, ``_ANIM_DEFAULT_KIND``), or a params dict
      (``{'type': 'rain', 'speed': ..., ...}`` merged onto the tuned default). The
      line ``color`` (theme fg) and ``backdrop`` (theme bg) are filled from the theme;
      a shader receives the former as its ``ink`` uniform, the name the GPU contract
      uses for the same intent. A scene listed in ``SCENE_OPTIONS`` also reads its
      own keys from the dict (``earth``: ``shot``, ``lens``, ``clouds``,
      ``exposure``).
    * ``wallpaper`` — an image path string, or a params dict
      (``{'image': 'path', 'fit': ..., 'opacity': ...}``).

    A name that is not one of XeFM's scenes resolves to ``None`` — a plain solid
    background — so a config typo costs the scene, not startup. (There is nowhere
    else for it to go: a scene *is* a shader, and puikit no longer has a second
    background kind to fall through to.)

    Either may also be a pre-built ``Scene`` / ``Wallpaper`` (or a ``Shader``,
    which PuiKit deprecates), used as-is. A
    malformed value resolves to ``None`` for the same reason."""
    try:
        if wallpaper:
            if isinstance(wallpaper, (Scene, Shader, Wallpaper)):
                return wallpaper
            spec = wallpaper if isinstance(wallpaper, dict) else {"image": wallpaper}
            params = {k: spec[k] for k in _WALLPAPER_PARAMS if k in spec}
            params.setdefault("backdrop", backdrop)
            return Wallpaper(image=spec.get("image") or spec["wallpaper"], **params)
        if animation:
            if isinstance(animation, (Scene, Shader, Wallpaper)):
                return animation
            params = dict(_ANIM_DEFAULTS)
            options: dict = {}
            if isinstance(animation, dict):
                atype = animation.get("type", _ANIM_DEFAULT_KIND)
                params.update({k: animation[k] for k in _ANIM_PARAMS if k in animation})
                keys = SCENE_OPTIONS.get(atype, ((), None))[0]
                options = {k: animation[k] for k in keys if k in animation}
            else:  # a type string, or True for the tuned default
                atype = animation if isinstance(animation, str) else _ANIM_DEFAULT_KIND
            if atype not in SHADER_KINDS:
                return None
            # A scene with options of its own (earth's shot and lens) rebuilds its
            # fields from them; the rest take their registry entry as it stands.
            builder = SCENE_OPTIONS.get(atype, ((), None))[1]
            fields = builder(**options) if options else SHADER_KINDS[atype]
            # A test device's tuning overrides (absent elsewhere).
            from xefm.background_experiment import apply as _experiment
            rebuild = (lambda **o: builder(**{**options, **o})) if builder else None
            fields = _experiment(atype, fields, rebuild, options=options)
            params.setdefault("color", color)
            params.setdefault("backdrop", backdrop)
            if not is_graph(fields):
                return None                  # every scene is a render graph
            # Compiled ahead where the shader tools are absent (Pocket, a
            # packaged Windows app): tools/make_shader_bundle.py.
            from xefm.background_graph import load_bundle, theme_params
            load_bundle()
            # The theme's colours reach a graph as parameters, where it
            # declares them (Blocks' leak light and fog). ``label`` names the
            # scene in PuiKit's GPU failure report (#892).
            scene = {**fields, "label": atype}
            scene["params"] = {**(fields.get("params") or {}), **theme_params(
                fields["graph"], params["color"], params["backdrop"])} or None
            return Scene(speed=params["speed"], opacity=params["opacity"],
                         backdrop=params["backdrop"], **scene)
    except (TypeError, KeyError):
        return None
    return None


#: The share of the GPU's time a scene may take unless the theme says
#: (PuiKit's set_scene_budget): a quarter each.
_SCENE_BUDGET = 0.25

#: The background's share on XeFM Pocket unless the theme sets
#: ``pocket_animation_budget``: a handheld shows one app at a time, so the
#: scene may take most of the GPU (it drew at its softest on a quarter).
_POCKET_SCENE_BUDGET = 0.6


def _resolve_foreground(foreground_animation, *, color):
    """A theme's ``foreground_animation`` - a scene drawn *over* the file
    manager (PuiKit's set_foreground; back to front: background, UI, post
    effect, foreground) - as a puikit ``Scene``, or ``None``. The scene type
    string (see ``FOREGROUND_KINDS`` in ``xefm.background_shaders``, empty
    for now) or a params dict (``{'type': ..., 'speed': ..., 'opacity': ...,
    'color': ...}``). Only foreground scenes: a
    backdrop scene paints the whole frame and would cover the UI. An unknown
    name or a malformed value resolves to ``None``, so a typo costs the scene,
    not startup. ``color`` (the theme foreground) reaches the graph as its
    ink parameter, where it declares one. A pre-built ``Scene`` (or a
    ``Shader``, which PuiKit deprecates) is used as-is."""
    try:
        if not foreground_animation:
            return None
        if isinstance(foreground_animation, (Scene, Shader)):
            return foreground_animation
        params = {"speed": 1.0, "opacity": 1.0}
        if isinstance(foreground_animation, dict):
            ftype = foreground_animation.get("type")
            params.update({k: foreground_animation[k] for k in _ANIM_PARAMS if k in foreground_animation})
        else:
            ftype = foreground_animation
        if ftype not in FOREGROUND_KINDS:
            return None
        params.setdefault("color", color)
        fields = FOREGROUND_KINDS[ftype]
        if not is_graph(fields):
            return None                      # every scene is a render graph
        from xefm.background_graph import load_bundle, theme_params
        load_bundle()
        scene = {**fields, "label": f"foreground:{ftype}"}
        scene["params"] = {**(fields.get("params") or {}), **theme_params(
            fields["graph"], params["color"], (0, 0, 0))} or None
        return Scene(speed=params["speed"], opacity=params["opacity"], **scene)
    except (TypeError, KeyError):
        return None


def _budget(value) -> float:
    """A theme's ``animation_budget`` / ``foreground_animation_budget``: a
    share of the GPU's time, 0.01..1, or the default for anything else."""
    try:
        return min(1.0, max(0.01, float(value)))
    except (TypeError, ValueError):
        return _SCENE_BUDGET


def _theme(bg, fg, muted, accent, surface, selection, *, accent2=None,
           status=None, footer=None, directory=None, isearch_match=None,
           syntax=None, file_types=None, cursor=None, selection_fill=None,
           post_effect=None, animation=None, wallpaper=None, opacity=1.0,
           pane_frame=None, pane_dim=None, text_effect=None,
           dialog_effect=None, appearance=None, theme_fields=None,
           foreground_animation=None, animation_budget=None,
           foreground_animation_budget=None, pocket_animation_budget=None,
           ambient=None) -> Theme:
    ac2 = accent if accent2 is None else accent2
    p = {"bg": bg, "fg": fg, "muted": muted, "accent": accent, "accent2": ac2,
         "surface": surface}
    surfaces = {}
    for role, spec in (("status", status), ("footer", footer)):
        if spec is not None:
            surfaces[role] = spec(p) if callable(spec) else spec
    # App-specific themed colors carried in ``Theme.extras`` (read off ``ctx.theme``
    # by the widgets): the file-pane ``file_types`` name palette (directory / file /
    # link) and ``cursor`` cue palette (active / inactive) — both the sub-dict shape
    # of ``syntax`` — the i-search ``isearch_match`` base hue, and a partial
    # ``syntax`` palette (token → Color) the text/diff viewers merge onto the VS Code
    # default. ``isearch_match`` may be a Color or a callable over the palette
    # namespace ``p`` (like the chrome recipes); ``directory`` is a legacy shorthand
    # for ``file_types['directory']`` and may likewise be a callable, with an
    # explicit ``file_types`` entry winning.
    extras: dict = {}
    ft = dict(file_types) if file_types else {}
    if directory is not None and "directory" not in ft:
        ft["directory"] = directory(p) if callable(directory) else directory
    if ft:
        extras["file_types"] = ft
    if cursor is not None:
        extras["cursor"] = dict(cursor)
    # Pane focus chrome (see xefm.file_pane): corner brackets framing the focused
    # pane, and how far the resting pane's ink recedes. Both are opt-in — a theme
    # that names neither renders exactly as it did before they existed.
    if pane_frame is not None:
        extras["pane_frame"] = dict(pane_frame) if isinstance(pane_frame, dict) else pane_frame
    if pane_dim is not None:
        extras["pane_dim"] = pane_dim
    # How text arrives (puikit.textfx): a kind name or a params dict. PuiKit
    # coerces and validates it, so a bad value here disables the effect rather
    # than raising — themes are data, often hand-written in a user's config.py.
    if text_effect is not None:
        extras["text_effect"] = text_effect
    # Whether modals play the app-wide entrance (see xefm.dialog_geometry). Every
    # theme wants it except one whose metaphor has no growing box, so this is an
    # opt-*out* flag: ``dialog_effect=False`` and dialogs simply appear.
    if dialog_effect is not None:
        extras["dialog_effect"] = bool(dialog_effect)
    if isearch_match is not None:
        extras["isearch_match"] = isearch_match(p) if callable(isearch_match) else isearch_match
    # A pinned file-pane selection fill: used verbatim as the selected-row bg
    # instead of the accent-tinted, legibility-corrected default. For a 2-colour
    # theme (black accent) that default corrects itself to invisibility; a dark
    # pinned fill gives a bold, inverted selection (the row text auto-inks light).
    if selection_fill is not None:
        extras["selection_fill"] = selection_fill(p) if callable(selection_fill) else selection_fill
    if syntax is not None:
        extras["syntax"] = dict(syntax)
    # What the animated background looks like on the whole (its average
    # colour), where that is far from ``bg``: what a surface without the scene
    # under it - XeFM Pocket's keyboard, the band under Android's status bar -
    # is filled with, so it looks of a piece with the window that has it.
    if ambient is not None:
        extras["ambient"] = tuple(ambient)
    # A theme may *recommend* a post-processing effect (a CRT/phosphor look), a
    # ``background`` behind the UI (a cube animation or a wallpaper image), and/or a
    # UI ``opacity`` (how opaque the surfaces are, so the background shows through
    # where < 1): all ride in extras and XeFMApp pushes them to the backend on theme
    # switch, so a pixel backend (macOS GUI) auto-adjusts while a terminal ignores
    # them. ``opacity`` is kept separate from ``background`` on purpose — one
    # per-theme value, reusable across background kinds.
    effect = _resolve_post_effect(post_effect)
    if effect is not None:
        extras["post_effect"] = effect
    bg_obj = _resolve_background(animation, wallpaper, color=fg, backdrop=bg)
    if bg_obj is not None:
        extras["background"] = bg_obj
    if opacity != 1.0:
        extras["opacity"] = min(1.0, max(0.0, float(opacity)))
    # A scene over the UI, and each scene's share of the GPU - pushed on a
    # theme switch by XeFMApp._apply_foreground / _apply_scene_budget.
    fg_obj = _resolve_foreground(foreground_animation, color=fg)
    if fg_obj is not None:
        extras["foreground"] = fg_obj
    if animation_budget is not None or foreground_animation_budget is not None:
        extras["scene_budget"] = (_budget(animation_budget) if animation_budget is not None else _SCENE_BUDGET,
                                  _budget(foreground_animation_budget)
                                  if foreground_animation_budget is not None else _SCENE_BUDGET)
    # The background's share on XeFM Pocket, where it takes the place of
    # animation_budget: a handheld's GPU needs more of its time for the same
    # scene, and a fixed share would draw it far softer than on a desktop.
    if pocket_animation_budget is not None:
        extras["pocket_scene_budget"] = _budget(pocket_animation_budget)
    # Whether the OS draws its part of the window (the title bar; on macOS the
    # native menus too) light or dark, pushed by ``XeFMApp._apply_appearance``.
    # The background's polarity unless the theme says otherwise: Pelagic's white
    # shell sits over dark water, and the title bar meets the shell.
    extras["appearance"] = _theme_appearance(appearance, bg)
    kw: dict = {}
    # Any other derived Theme field, pinned (``control_bg``, ``popup_border``,
    # ...): for a theme whose chrome is far from its background's polarity, like
    # Pelagic's white shell over dark water, where the fields derived from the
    # background (an input inside a white dialog) would land dark.
    if theme_fields:
        kw.update(theme_fields)
    if surfaces:
        kw["surfaces"] = surfaces
    if extras:
        kw["extras"] = extras
    return derive_theme(background=bg, foreground=fg, muted=muted, accent=accent,
                        surface=surface, selection=selection, accent2=ac2, **kw)


def _theme_appearance(appearance, bg) -> str:
    """``"light"`` or ``"dark"``: ``appearance`` when it is one of them,
    otherwise the polarity of ``bg`` (Rec. 601 luma split at 128, as PuiKit's
    ``derive_theme`` decides its own light/dark direction). Any other value a
    hand-written theme names falls back to ``bg`` rather than raising."""
    if appearance in ("light", "dark"):
        return appearance
    luma = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    return "dark" if luma < 128 else "light"


# Theme palettes as data: each spec is the keyword set ``_theme`` needs, kept
# separate from the built ``THEMES`` so the active theme can be rebuilt with a
# user's ``config.py`` ``THEME`` overrides merged in (see ``XeFMApp.__init__`` /
# ``_merge_theme_override``). Beyond the six base colors a spec may name the two
# chrome-bar recipes (``status`` / ``footer``) and the app-specific colors:
# ``file_types`` (a file-pane name palette — directory / file / link, with a flat
# ``directory`` accepted as shorthand), ``cursor`` (the file-pane cursor cue —
# active / inactive), ``isearch_match`` (the i-search wash base — defaults to
# ``accent2``), and ``syntax`` (a partial text-viewer palette).
_THEME_SPECS: list[tuple[str, dict]] = [
    # The i-search wash on Dark+, Light+ and Solarized is a warm hue rather than
    # accent2: washed into the pane it otherwise landed beside the blue selection
    # fill, and a match row read as a selected one (Light+ ΔE 0.04, #847). Orange
    # is VS Code's own find-match color.
    ("Dark+", dict(bg=(30, 30, 30), fg=(212, 212, 212), muted=(157, 157, 157),
                   accent=(0, 122, 204), surface=(48, 48, 52), selection=(10, 105, 178),
                   accent2=(78, 201, 176), isearch_match=(234, 128, 0))),
    ("Monokai", dict(bg=(39, 40, 34), fg=(248, 248, 242), muted=(140, 140, 130),
                     accent=(166, 226, 46), surface=(56, 57, 48), selection=(86, 122, 38),
                     accent2=(249, 38, 114))),
    ("Dracula", dict(bg=(40, 42, 54), fg=(248, 248, 242), muted=(98, 114, 164),
                     accent=(189, 147, 249), surface=(56, 59, 76), selection=(120, 86, 175),
                     accent2=(255, 121, 198),
                     isearch_match=(255, 184, 108))),   # Dracula orange, clear of the purple
    # Nord: status stays the frost accent, footer is a neutral gray (a blend of
    # the background toward the text) — the "accent bar + gray footer" recipe.
    ("Nord", dict(bg=(46, 52, 64), fg=(216, 222, 233), muted=(76, 86, 106),
                  accent=(136, 192, 208), surface=(62, 70, 88), selection=(76, 128, 158),
                  accent2=(180, 142, 173),
                  footer=lambda p: mix(p["bg"], p["fg"], 0.16))),
    # Solarized: both bars are an 80/20 blend of the background and the secondary
    # accent (cyan) rather than the primary accent — the "accent2 blend" recipe.
    ("Solarized", dict(bg=(0, 43, 54), fg=(147, 161, 161), muted=(88, 110, 117),
                       accent=(38, 139, 210), surface=(10, 62, 78), selection=(26, 102, 150),
                       accent2=(42, 161, 152), isearch_match=(181, 137, 0),  # yellow
                       status=lambda p: mix(p["bg"], p["accent2"], 0.20),
                       footer=lambda p: mix(p["bg"], p["accent2"], 0.20))),
    # Sample theme — the *simple* per-theme color config: on top of the six base
    # colors it names a file_types palette (directory + link hues), a secondary
    # accent, the i-search match base (red: the orange accent2 washed in beside
    # the aqua selection read too much like it), and a few syntax tokens; everything else
    # falls back to the defaults. _config.py carries the fully spelled-out config.
    ("Gruvbox Dark", dict(bg=(40, 40, 40), fg=(235, 219, 178), muted=(146, 131, 116),
                          accent=(131, 165, 152), surface=(60, 56, 54), selection=(80, 73, 69),
                          accent2=(254, 128, 25),
                          isearch_match=(251, 73, 52),       # red — i-search match base
                          file_types={"directory": (250, 189, 47),  # gruvbox yellow
                                      "link": (131, 165, 152)},      # gruvbox aqua
                          syntax={"keyword": (251, 73, 52),   # red
                                  "string": (184, 187, 38),   # green
                                  "comment": (146, 131, 116)})),  # gray
    # --- light variants: same bases, opposite polarity (panels sink, text
    # defaults dark). Each names a darker directory yellow that reads on a light
    # surface (the default soft yellow is tuned for dark themes).
    ("Light+", dict(bg=(255, 255, 255), fg=(30, 30, 30), muted=(110, 110, 110),
                    accent=(0, 122, 204), surface=(235, 235, 238), selection=(120, 180, 240),
                    accent2=(0, 128, 128), directory=(160, 120, 0),
                    isearch_match=(234, 128, 0))),
    ("Solarized Light", dict(bg=(253, 246, 227), fg=(88, 110, 117), muted=(147, 161, 161),
                             accent=(38, 139, 210), surface=(234, 228, 206), selection=(150, 195, 230),
                             accent2=(211, 54, 130), directory=(181, 137, 0),
                             isearch_match=(181, 137, 0))),
    # --- retro hardware looks: each pairs a period-correct palette with a
    # recommended GUI-backend ``post_effect`` — an emissive screen texture (glow /
    # bloom / scanline / vignette) composited over the whole frame on a pixel
    # backend (macOS / Windows GUI), and silently ignored by a terminal. The theme
    # carries the color identity; the effect adds the screen's material feel. No
    # effect sets a ``tint`` — each palette is already the color it wants to be, so
    # the effect only textures it (unlike a mono theme that forces a hue via tint).
    #
    # Sci-Fi: a tactical-HUD look (à la a mission-select map screen) — soft
    # cyan-white text on a deep tactical navy, cool cyan chrome, and a warm amber
    # selection accent (the cursor) that pops against the cyan. A strong, wide bloom
    # halo + glow give the emissive holographic feel; NO scanlines and NO rolling
    # band (with no scanlines the bloom is free to spread into a broad glow).
    # status/footer are a cyan blend of the navy, not a solid bar.
    # The list selection on the scene themes (Sci-Fi, Cyber, Blocks) is a
    # saturated mid blue or teal, not a lighter step of the navy: a dialog sits
    # over the moving scene, and a selection in the scene's own hue and chroma
    # read as one more patch of it.
    ("Sci-Fi", dict(bg=(16, 30, 50), fg=(200, 224, 245), muted=(98, 128, 164),
                    accent=(96, 186, 255), surface=(26, 46, 74), selection=(40, 96, 190),
                    accent2=(255, 158, 54),
                    status=lambda p: mix(p["bg"], p["accent"], 0.20),
                    footer=lambda p: mix(p["bg"], p["accent"], 0.20),
                    file_types={"directory": (130, 205, 255), "link": (176, 186, 255)},
                    # Only the focused pane's cue is amber; the resting pane's is
                    # the derived gray (file_pane._cursor_fg). A dimmed amber next
                    # to a bright one is the same cue twice.
                    cursor={"active": (255, 158, 54)},
                    syntax={"keyword": (96, 186, 255), "string": (255, 182, 98),
                            "comment": (98, 128, 164), "number": (255, 158, 54),
                            "operator": (176, 186, 255), "builtin": (140, 212, 255)},
                    post_effect={"bloom": 0.45, "vignette": 0.26, "glow": 0.22},
                    animation="starfield",  # stars streaming past (GUI backend)
                    opacity=0.6,            # chrome at 60% so the field reads through
                    # The focus pair that completes the tactical-HUD look, and the
                    # proof that a purely visual change needs no app code: cyan
                    # corner brackets mark the focused pane, and the resting pane's
                    # ink recedes toward the navy. Both are plain theme data —
                    # every other theme leaves them unset and renders exactly as
                    # before. The bracket color is the accent by default; named
                    # explicitly here because the HUD wants the brighter cyan.
                    pane_frame={"color": (130, 205, 255), "arm": 2},
                    pane_dim=True,
                    # Text *arrives* rather than appearing: a pane's listing, a
                    # dialog's labels and a viewer's first screen decode into
                    # place when they show up. Theme data, so it costs no app code
                    # and no other theme is affected — and PuiKit applies it inside
                    # draw_text, so no XeFM widget knows it exists.
                    #
                    # ``typewriter`` — a clean left-to-right reveal with nothing
                    # in the tail. ``decode`` (the tail churning as junk glyphs
                    # until the head passes over it) is the louder alternative and
                    # stays available; swap the kind here or in config.py to get
                    # it. Plain reading of a filename wins for the default: the
                    # pane's job is to be read, and a decoding tail competes with
                    # the text that has already resolved.
                    #
                    # Short and lightly staggered on purpose: this fires on every
                    # directory change, so anything longer would sit between the
                    # user and their file list. ``stagger_ms`` steps per ROW, so
                    # the cascade tracks the window height rather than how many
                    # strings a widget spends per row, and ``max_rows`` is only a
                    # backstop for a very tall window (120 x 8ms ≈ 1s).
                    text_effect={"kind": "typewriter", "duration_ms": 260,
                                 "stagger_ms": 8, "max_rows": 120})),
    # Cyber: a data-wall look — near-black navy under dense cyan telemetry, with a
    # warm amber for the things that need to be found (cursor, i-search, numbers) and
    # a magenta reserved for links, over the ``hologram`` scene (see
    # xefm.background_shaders).
    #
    # Purely emissive: no ``scanline``, and no ``roll`` glitch. Those two are what
    # read as a *CRT* — a physical tube being scanned — and this look is a projected
    # hologram, which has no scan to show. Dropping them also buys the glow it wants:
    # a scanline darkens every other row and so holds the bloom tight against the
    # geometry, and without it the halo is free to spread (the same reasoning Sci-Fi
    # spells out, taken further — the bloom and glow here are roughly double).
    ("Cyber", dict(bg=(9, 17, 28), fg=(198, 230, 244), muted=(94, 128, 154),
                   accent=(64, 214, 236), surface=(17, 31, 48), selection=(0, 112, 140),
                   accent2=(255, 196, 84),
                   status=lambda p: mix(p["bg"], p["accent"], 0.18),
                   footer=lambda p: mix(p["bg"], p["accent"], 0.18),
                   file_types={"directory": (120, 230, 248), "link": (236, 132, 200)},
                   # Focused pane only — the resting one takes the derived gray
                   # (see Sci-Fi above).
                   cursor={"active": (255, 196, 84)},
                   syntax={"keyword": (64, 214, 236), "string": (255, 196, 84),
                           "comment": (94, 128, 154), "number": (255, 224, 138),
                           "operator": (236, 132, 200), "builtin": (140, 240, 250)},
                   post_effect={"bloom": 0.78, "glow": 0.60, "vignette": 0.30},
                   # The one theme that overrides the scene's ink. A shader defaults
                   # to the theme *foreground*, which here is a near-white blue —
                   # right for text, but it renders the panels as grey haze. The
                   # identity of this look is that the data is *cyan*, so the scene
                   # is anchored on the accent instead. (``color`` is the theme-side
                   # name for what the GPU contract calls ``ink``.) The scene derives
                   # its amber accent by swapping that colour's red and blue, so the
                   # choice of cyan here is what puts the warm marks on screen too.
                   # ``opacity`` is how strongly the scene reads against the backdrop
                   # — the brightness knob for a background that is composited rather
                   # than lit. Kept low: this scene is busy, and it sits behind a
                   # working file list that has to stay the thing you look at.
                   animation={"type": "hologram", "color": (64, 214, 236),
                              "opacity": 0.21},
                   opacity=0.62,           # chrome at 62% so the traffic reads through
                   pane_frame={"color": (64, 214, 236), "arm": 2},
                   pane_dim=True,
                   # Sci-Fi picks ``typewriter`` because a decoding tail competes with
                   # the filename that has already resolved. Cyber takes the opposite
                   # side of that trade on purpose — the churn *is* the theme's
                   # identity — and pays for it by being quicker, so the noisier
                   # effect spends less time between the user and their file list.
                   text_effect={"kind": "decode", "duration_ms": 220,
                                "stagger_ms": 7, "max_rows": 120})),
    # Segment LCD: a positive/reflective digital display — a sage-green base with
    # near-black "segments" (just two colors: the green + black). A light-polarity
    # mono theme; because the text is genuine black (maximally dark), the app's
    # legibility auto-ink never needs to lift it, so it stays black on every green.
    # Its only effect is a soft `drop_shadow` — every drawn element (the black
    # segments, the cursor outline, fills) casts a shadow, the embossed look of a
    # reflective LCD. No scanline / glow / low-res.
    # The green is a *light* sage on purpose, for two reasons. (1) The app's
    # legibility auto-ink keeps text black only where black out-contrasts white on
    # the surface — a mid/dark green flips it to white — so a light green keeps
    # genuine black segments on every surface. (2) The file pane's selection fill is
    # the pane bg nudged toward the accent (here black) but pulled back until black
    # row text is legible; on a green that only *just* clears that floor it gets
    # pulled all the way back to the bg and the selection vanishes. Extra lightness
    # gives it headroom, so the selection settles a visibly darker shade.
    ("Segment LCD", dict(bg=(209, 225, 173), fg=(22, 32, 22), muted=(72, 90, 58),
                         accent=(22, 32, 22), surface=(220, 233, 188), selection=(176, 196, 132),
                         accent2=(22, 32, 22),
                         # Chrome bars are a slightly darker sage (still green) with black
                         # text, not a black strip — the whole screen stays one green.
                         status=lambda p: mix(p["bg"], p["muted"], 0.16),
                         footer=lambda p: mix(p["bg"], p["muted"], 0.16),
                         file_types={"directory": (22, 32, 22), "link": (58, 82, 48)},
                         # Bold inverted selection (row text auto-inks light over it),
                         # so selected files read clearly in the two-colour palette —
                         # the accent-tinted default corrects itself invisible here.
                         selection_fill=(70, 100, 58),
                         # The one theme that still names its resting cue. Everywhere
                         # else it is a neutral gray, which a two-colour LCD panel does
                         # not have — and it needs none: near-black beside mid-green is
                         # already as far apart as this palette goes.
                         cursor={"active": (22, 32, 22), "inactive": (120, 140, 95)},
                         syntax={"keyword": (22, 32, 22), "string": (58, 82, 48),
                                 "comment": (110, 128, 92), "number": (22, 32, 22),
                                 "operator": (72, 90, 58), "builtin": (22, 32, 22)},
                         post_effect={"drop_shadow": 0.6},
                         # The one theme with no modal entrance. Every other look
                         # has a surface that can plausibly move — a window, a
                         # projection, a tube. This one is a fixed sheet of glass
                         # with fixed segments behind it, and the only thing such a
                         # display can do is switch them on. A box that grows from
                         # 92% and fades in is the one gesture the metaphor cannot
                         # produce, so dialogs here appear whole, instantly.
                         dialog_effect=False)),
    # Shinagawa: a bay-at-night look — white text over a deep marine blue, with the
    # ``wave`` sheet rolling behind it (see xefm.background_shaders). Named for the
    # Tokyo waterfront. The base is one hue (blue → white), but the *content* colors
    # are deliberately not: a warm orange for directories with a full-spectrum syntax
    # palette, so the file list and the code viewer stay maximally sortable at a
    # glance. Blue backdrop + orange marks is the complementary pairing that buys the
    # most separation per unit of color, which is why the directories get the orange.
    ("Shinagawa", dict(bg=(14, 34, 74), fg=(244, 248, 253), muted=(128, 156, 196),
                       accent=(92, 168, 236), surface=(24, 52, 100), selection=(38, 84, 148),
                       # accent2 is the i-search wash base, and it takes the same warm
                       # orange as the directories — the "things to find" hue, held
                       # apart from the blue chrome (the Sci-Fi / Cyber recipe).
                       accent2=(255, 168, 76),
                       status=lambda p: mix(p["bg"], p["accent"], 0.20),
                       footer=lambda p: mix(p["bg"], p["accent"], 0.20),
                       file_types={"directory": (255, 168, 76),   # orange
                                   "link": (94, 234, 214)},        # turquoise
                       # Red, leaning crimson: not the near-white it was, which is
                       # the file names' own white and framed them invisibly
                       # (#846), and not a yellow, which sat beside the
                       # directories' orange (ΔE 0.14). The blue in it holds it
                       # off that orange (0.17) at the brightness the navy needs
                       # for a thin line (Lc 45); on a selected row the cue is
                       # lifted to a light red (_cue_on).
                       cursor={"active": (255, 100, 120)},
                       # A full spread of hues, one per token class, each held above
                       # 4.5:1 on the navy. ``comment`` is the deliberate exception —
                       # it keeps the muted slate, because a comment's job is to
                       # recede while the code around it is loud.
                       syntax={"keyword": (198, 148, 255),   # violet
                               "string": (158, 232, 138),    # green
                               "comment": (118, 146, 186),   # slate — recedes
                               "number": (255, 186, 110),    # amber
                               "operator": (255, 138, 178),  # pink
                               "builtin": (108, 224, 240)},  # cyan
                       # The one effect, and it earns its place twice: Segment LCD uses
                       # a text shadow for an embossed look, and here the same shadow is
                       # what lifts white glyphs off a *moving* background — the classic
                       # reason to shadow text over imagery. No bloom or glow: this is a
                       # flat, lit UI floating over water, not an emissive screen.
                       post_effect={"drop_shadow": 0.5},
                       # Like Cyber, this overrides the scene's ink rather than letting
                       # it default to the theme foreground.
                       #
                       # Two separate knobs, and it is worth not confusing them. How
                       # *visible* the sheet is comes from ``opacity`` alone — that is
                       # the term the shader composites over the backdrop with — so it
                       # is the one raised here. ``color`` only sets where on the
                       # spectrum the sheet sits.
                       #
                       # And it cannot sit on white. The wave shader builds its gradient
                       # by pushing ``ink`` apart into a violet and a cyan through fixed
                       # channel scales (see WAVE_GLSL); the violet end scales green by
                       # 0.42, so its green is capped at 42% no matter how bright the
                       # ink — even a pure-white ink resolves to magenta↔cyan, not
                       # white. What a near-white ink *does* buy is luminance, so this
                       # is a pale ice blue: bright enough to read as lit water
                       # (violet≈(180,97,255), cyan≈(61,253,255)) while keeping the red
                       # channel low enough that the violet end stays blue-violet rather
                       # than going orchid. The genuine white is the shader's own crest
                       # term, which lifts the leading edges up to 70% toward white
                       # independently of the ink — that is the foam, and raising the
                       # opacity is what makes it show.
                       animation={"type": "wave", "color": (180, 230, 255),
                                  "opacity": 0.5},
                       opacity=0.7)),   # chrome at 70% so the swell reads through
    # NB: no ``text_effect`` — text arrives instantly here. Water is the thing that
    # moves in this theme; having the filenames type themselves in as well would put
    # two independent animations on screen competing for the same attention.
    #
    # Earth: the planet from orbit behind the panes (the ``earth`` scene, see
    # xefm.background_earth) — a deep-space navy for the base, the pale blue of the
    # lit limb for the chrome, and the amber of a sunrise on the atmosphere for the
    # things to find. The scene is physically coloured and ignores ``ink``, so
    # nothing here is chosen to steer it; the palette is chosen to sit on it.
    ("Earth", dict(bg=(6, 10, 20), fg=(226, 234, 244), muted=(140, 158, 186),
                   accent=(126, 190, 250), surface=(16, 24, 40), selection=(30, 62, 104),
                   accent2=(255, 184, 108),
                   status=lambda p: mix(p["bg"], p["accent"], 0.16),
                   footer=lambda p: mix(p["bg"], p["accent"], 0.16),
                   # Links are pink, not the amber: the amber is the cursor's,
                   # and a frame the color of the name inside it disappears (#846).
                   file_types={"directory": (150, 206, 255), "link": (236, 132, 200)},
                   cursor={"active": (255, 184, 108)},
                   syntax={"keyword": (150, 206, 255), "string": (255, 196, 128),
                           "comment": (140, 158, 186), "number": (255, 222, 150),
                           "operator": (196, 176, 255), "builtin": (128, 226, 214)},
                   # Shinagawa's reason, more so: the text sits over imagery, some of
                   # it a sunlit disc, and a shadow is what keeps a glyph's edge.
                   post_effect={"drop_shadow": 0.5},
                   # Every scene is a random pairing of a composition and a lens
                   # look (the scene's defaults), held for about 40 s at this speed
                   # while the camera drifts, then eased into the next over about
                   # 20 s; a new random one on every launch and every return from
                   # idle. The
                   # picture is shown whole (``opacity`` 1) and kept off the text by
                   # the scene's own ceiling instead: no pixel brighter than half
                   # white (its ``brightness`` default), so even a sunlit ocean
                   # cannot wash out a file name. Dimming by opacity would grey the
                   # night side toward the navy while leaving the glint hot.
                   animation={"type": "earth", "speed": 0.8, "opacity": 1.0},
                   opacity=0.72)),   # chrome at 72%: the planet reads, the list wins
    # Blocks: a field of blue-black metal columns in blue fog (the ``blocks``
    # scene, see xefm.background_blocks), rising and falling at their own uneven
    # pace, with light leaking up between them now and then. The base is the
    # scene's own fog, which it takes from the theme background; the leaks are
    # the accent cyan, which the scene takes as its ink; amber, the warm leak of
    # the prototype's palette, marks the things to find.
    ("Blocks", dict(bg=(10, 22, 38), fg=(214, 230, 244), muted=(136, 160, 186),
                    accent=(99, 214, 255), surface=(18, 34, 54), selection=(20, 96, 200),
                    accent2=(255, 179, 92),
                    # The lit fog on the whole, brighter than its base.
                    ambient=(24, 38, 52),
                    status=lambda p: mix(p["bg"], p["accent"], 0.16),
                    footer=lambda p: mix(p["bg"], p["accent"], 0.16),
                    file_types={"directory": (130, 214, 255), "link": (236, 132, 200)},
                    # The file pane's selection too: the accent tint it derives
                    # is the cyan-gray of the lit columns behind it.
                    selection_fill=(20, 96, 200),
                    cursor={"active": (255, 179, 92)},
                    syntax={"keyword": (130, 214, 255), "string": (255, 196, 128),
                            "comment": (136, 160, 186), "number": (255, 222, 150),
                            "operator": (196, 176, 255), "builtin": (128, 226, 214)},
                    post_effect={"drop_shadow": 0.5},
                    # Tuned at speed 1: the camera's loop is about five minutes.
                    animation={"type": "blocks", "color": (99, 214, 255), "speed": 1.0,
                               "opacity": 1.0},
                    opacity=0.66)),
    # Crystal: the brand's own scene — cyan crystals growing out of black basalt,
    # filmed as a macro (the ``crystal`` scene, see xefm.background_crystal). XeFM
    # is named for the xenolith, the foreign stone caught in rock. Graphite base,
    # the icon's cyan for the accent and for the glass (the scene's ink), amber
    # for what to find.
    ("Crystal", dict(bg=(21, 24, 27), fg=(214, 221, 224), muted=(138, 151, 159),
                     accent=(88, 199, 222), surface=(30, 35, 39), selection=(28, 70, 82),
                     accent2=(255, 154, 82),
                     status=lambda p: mix(p["bg"], p["accent"], 0.14),
                     footer=lambda p: mix(p["bg"], p["accent"], 0.14),
                     file_types={"directory": (88, 199, 222), "link": (236, 132, 200)},
                     cursor={"active": (255, 154, 82)},
                     syntax={"keyword": (88, 199, 222), "string": (255, 182, 120),
                             "comment": (138, 151, 159), "number": (255, 214, 150),
                             "operator": (196, 176, 255), "builtin": (140, 222, 170)},
                     post_effect={"drop_shadow": 0.5},
                     # Tuned at speed 1: one orbit of the rock is about 140 s.
                     animation={"type": "crystal", "color": (88, 199, 222), "speed": 1.0,
                                "opacity": 1.0},
                     opacity=0.6)),
    # Pelagic: open water about ten metres down, looking up (the ``pelagic``
    # scene, see xefm.background_pelagic) — jellyfish drifting through sun
    # shafts, Snell's window overhead, now and then a turtle far off. The panes
    # stay the dark water; the chrome is a white shell: the bars and pane headers
    # translucent white over the sea, dialogs and menus opaque shell white, and a
    # selected file a white shell row, so nothing that marks or frames the list
    # is the colour of the water behind it. Text over the white is inked dark by
    # the panel's auto_ink. Physically coloured like Earth: the scene ignores
    # ``ink``.
    ("Pelagic", dict(bg=(3, 22, 26), fg=(207, 230, 234), muted=(127, 166, 173),
                     accent=(40, 120, 136), surface=(238, 232, 224), selection=(190, 178, 164),
                     accent2=(255, 154, 82),
                     # The sea on the whole: a lit teal, far from the deep
                     # water of ``bg`` that the scene is mixed over.
                     ambient=(10, 62, 67),
                     status=(238, 232, 224), footer=(220, 212, 202),
                     file_types={"directory": (170, 222, 232), "link": (244, 160, 190)},
                     cursor={"active": (232, 112, 72)},
                     selection_fill=(236, 230, 222),
                     syntax={"keyword": (120, 210, 228), "string": (255, 182, 120),
                             "comment": (127, 166, 173), "number": (255, 214, 150),
                             "operator": (196, 176, 255), "builtin": (140, 222, 170)},
                     # Inside a white dialog: light fields and secondary buttons,
                     # and a frame a step darker than the shell (derived from the
                     # dark background they would be dark).
                     theme_fields=dict(control_bg=(250, 247, 242), control_hover_bg=(255, 253, 249),
                                       control_border=(196, 188, 178),
                                       button_secondary_bg=(226, 219, 210),
                                       button_secondary_hover_bg=(214, 206, 196),
                                       button_secondary_border=(190, 182, 172),
                                       popup_border=(200, 192, 182),
                                       # rows under the pointer and unfocused
                                       # selections, mostly drawn on the shell
                                       hover_bg=(224, 216, 206),
                                       selection_inactive_bg=(214, 206, 196),
                                       # Text selected with the mouse (viewers,
                                       # inputs): a deep coral that reads on the dark
                                       # water and on the white shell alike.
                                       text_selection_bg=(166, 78, 62),
                                       text_selection_inactive_bg=(214, 206, 196)),
                     post_effect={"drop_shadow": 0.5},
                     # The title bar meets the white shell, not the water.
                     appearance="light",
                     # Tuned at speed 1: the turtle's pass is locked to the
                     # camera's tilt cycle in scene time, so any speed keeps it.
                     animation={"type": "pelagic", "speed": 1.0, "opacity": 1.0},
                     opacity=0.6)),
]

THEMES: list[tuple[str, Theme]] = [(name, _theme(**spec)) for name, spec in _THEME_SPECS]

#: Friendly ``config.py`` theme key → ``_theme`` keyword. Covers the base
#: palette, the two chrome-bar recipes, and the app-specific colors (``file_types``
#: sub-dict, ``directory`` shorthand, ``cursor`` sub-dict, ``isearch_match``,
#: ``syntax``); an unknown key is ignored (forward-compatible).
_THEME_OVERRIDE_MAP = {
    "background": "bg", "foreground": "fg", "muted": "muted", "accent": "accent",
    "accent2": "accent2", "surface": "surface", "selection": "selection",
    "status": "status", "footer": "footer", "directory": "directory",
    "isearch_match": "isearch_match", "syntax": "syntax", "file_types": "file_types",
    "cursor": "cursor", "selection_fill": "selection_fill", "post_effect": "post_effect",
    "ambient": "ambient",
    # Pane focus chrome: corner brackets on the focused pane, ink wash on the
    # resting one. Both pure data — a theme (or a user's config) turns them on
    # without a line of app code.
    "pane_frame": "pane_frame", "pane_dim": "pane_dim",
    "text_effect": "text_effect", "dialog_effect": "dialog_effect",
    # "light" / "dark": what the OS draws around the window (the title bar, and
    # on macOS the native menus); the background's polarity when left out.
    "appearance": "appearance",
    # NB: config ``background`` is the base *color* (→ bg, above). The content behind
    # the UI is a separate choice — ``animation`` (a type / params) or ``wallpaper``
    # (an image path / params) — so it never collides with the color key.
    "animation": "animation", "wallpaper": "wallpaper", "opacity": "opacity",
    # A scene over the UI (``foreground`` is the text colour, above), and each
    # scene's share of the GPU.
    "foreground_animation": "foreground_animation",
    "animation_budget": "animation_budget",
    "foreground_animation_budget": "foreground_animation_budget",
    "pocket_animation_budget": "pocket_animation_budget",
}

#: Sub-dict theme keys that deep-merge (the user recolors only the entries they
#: name, keeping the base's other choices) rather than replacing wholesale.
_THEME_SUBDICT_KEYS = frozenset({"syntax", "file_types", "cursor"})


def _tuple_colors(val):
    """``val`` with every color written as a list — ``[r, g, b]`` or
    ``[r, g, b, a]`` — turned into the tuple PuiKit expects, at the top level
    and inside nested dicts. A theme contributed as a TOML table can only spell
    a color as a list, and PuiKit hashes colors, so a list one crashed the first
    draw after the theme was selected (#708). Other values pass through."""
    if isinstance(val, dict):
        return {k: _tuple_colors(v) for k, v in val.items()}
    if isinstance(val, list):
        if len(val) in (3, 4) and all(
                isinstance(c, (int, float)) and not isinstance(c, bool) for c in val):
            return tuple(val)
        return [_tuple_colors(v) for v in val]
    return val


def _merge_theme_override(spec: dict, override: dict) -> dict:
    """Merge one user theme's overrides (config.py, friendly keys) onto a base
    theme ``spec`` (``_theme`` keywords). Colors replace; the sub-dict palettes
    (``syntax``, ``file_types``) deep-merge so the user recolors only the entries
    they name (keeping the base's other choices). ``base`` is consumed by the
    caller; unknown keys are ignored. Colors written as lists (the only form a
    TOML manifest has) become tuples."""
    merged = dict(spec)
    for key, kw in _THEME_OVERRIDE_MAP.items():
        if key not in override:
            continue
        val = _tuple_colors(override[key])
        if kw in _THEME_SUBDICT_KEYS and isinstance(val, dict) and isinstance(merged.get(kw), dict):
            merged[kw] = {**merged[kw], **val}
        else:
            merged[kw] = val
    return merged


def _build_theme_list(config) -> list[tuple[str, Theme]]:
    """The runtime theme list: the built-ins plus every theme the user registered
    in ``config.THEMES`` — all selectable at run time from the View ▸ Theme menu
    and the ``T`` cycle.

    ``config.THEMES`` is ``{name: overrides}``. Each theme inherits a base spec and
    overrides it: ``overrides['base']`` names the base (any built-in or an
    already-registered theme); with no ``base`` it builds on the theme of the same
    name when one exists (so ``{'Dark+': {...}}`` tweaks the built-in) and on
    ``Dark+`` otherwise. A registered name that matches an existing theme replaces
    it in place (keeping its slot); a new name is appended. A theme that fails to
    build (e.g. a from-scratch palette missing a base color) is skipped with a
    logged warning rather than blocking startup."""
    specs: list[list] = [[name, dict(spec)] for name, spec in _THEME_SPECS]
    index = {name: i for i, (name, _s) in enumerate(specs)}
    user = getattr(config, "THEMES", None) or {}
    changed: set[str] = set()
    for name, override in user.items():
        changed.add(name)
        override = dict(override)
        base_name = override.pop("base", None) or (name if name in index else "Dark+")
        base_spec = dict(specs[index.get(base_name, index["Dark+"])][1])
        merged = _merge_theme_override(base_spec, override)
        if name in index:
            specs[index[name]][1] = merged
        else:
            index[name] = len(specs)
            specs.append([name, merged])
    # A built-in the user left alone is the one THEMES already holds: a Theme
    # is frozen, and deriving all of them again cost ~30 ms a launch (#1058).
    builtin = dict(THEMES)
    themes: list[tuple[str, Theme]] = []
    for name, spec in specs:
        if name in builtin and name not in changed:
            themes.append((name, builtin[name]))
            continue
        try:
            themes.append((name, _theme(**spec)))
        except Exception as exc:  # a bad user theme must not block startup
            print(f"Skipping theme {name!r}: {exc}", file=sys.stderr)
    return themes


def _base_font(config, size=None) -> Font:
    """The pixel backends' base (grid) font from ``config``: ``MONO_FONT_NAME``
    at ``FONT_SIZE``, or at ``size`` when the user has adjusted it for this run
    (``XeFMApp._step_font_size``). Given to the backend at launch and again
    whenever either changes."""
    return Font(family=config.MONO_FONT_NAME,
                size=float(config.FONT_SIZE if size is None else size),
                monospace=True)


#: The range ``FONT_SIZE`` is validated against, which the temporary
#: adjustment keeps to as well.
_FONT_SIZE_MIN, _FONT_SIZE_MAX = 8, 72


#: Between a search's banner and the root its rows are named from.
#: The directory context menu's "open this directory in the OS" item, named
#: for the file manager the platform actually has.
#: View > Show > <extra>: each state's menu row.
_EXTRA_STATE_IDS = {"auto": _ids.menu("view.show.auto"), "on": _ids.menu("view.show.on"),
                    "off": _ids.menu("view.show.off")}

#: The built-ins of the menus listed from data (#882): sort modes, the
#: default layout, the extras. A config's or an extension's own entries show
#: the label they were given.
_SORT_MENU_IDS = {"filename": _ids.menu("view.sort_by.filename"),
                  "extension": _ids.menu("view.sort_by.extension"),
                  "size": _ids.menu("view.sort_by.size"),
                  "timestamp": _ids.menu("view.sort_by.timestamp")}
_LAYOUT_MENU_IDS = {"default": _ids.menu("view.layout.default")}
_EXTRA_MENU_IDS = {"tags": _ids.menu("view.show.tags")}


def _builtin_label(table: dict, name: str, label: str, source: str = "builtin") -> str:
    """``label`` translated by its ID in ``table`` when ``name`` is a
    built-in there, else as given."""
    ident = table.get(name) if source == "builtin" else None
    return _tr.menu(ident) if ident else label


def _file_manager_open_label() -> str:
    """The directory context menu's "open this directory in the OS" item,
    named for the file manager the platform actually has."""
    system = platform.system()
    if system == "Darwin":
        return _tr.menu("context.dir.open_in_finder")
    if system == "Windows":
        return _tr.menu("context.dir.open_in_explorer")
    return _tr.menu("context.dir.open_in_file_manager")

_VIRTUAL_ROOT_SEP = "  ·  "

#: The narrowest a list's title is cut to before its root starts giving way.
_MIN_TITLE = "Cl…"


def _virtual_header_text(virtual: dict, avail: float, measure=len) -> str:
    """The header of a virtual pane, fitted to ``avail``: what the pane holds,
    and the root its rows are named relative to. No row count — the footer
    already has it.

    **A list** — or a flat view, titled ``Flat view`` — reads ``[title] root``,
    in the bracket style of an archive's
    ``[foo.zip]/sub``, and the root has priority. It is derived from the paths,
    not from where the pane was, so the header is the one place that says what
    a row's ``src/main.py`` is relative to. When space runs out the title is
    cut first, down to :data:`_MIN_TITLE`, and only then is the root shortened
    — by whole components, as a directory header is. A list whose rows share
    no root shows the title alone: each row already carries its whole path.

    **A search** reads ``⌕ "query" (mode)  ·  root``, and there the banner has
    priority: the root is the directory the search was started from, which the
    user chose, and it is dropped rather than shown as a fragment."""
    root = virtual.get("root")
    has_root = root is not None and root is not name_key.WHOLE_PATH

    if virtual.get("kind") in ("list", "flat"):
        title = virtual["title"]
        if not has_root:
            return elide(f"[{title}]", avail, where="end", measure=measure)
        root_str = str(root)
        room = avail - measure(f"[] {root_str}")
        if measure(title) > room:
            title = elide(title, max(room, measure(_MIN_TITLE)), where="end",
                          measure=measure)
        tag = f"[{title}] "
        shown = abbreviate_path(root_str, avail - measure(tag), measure=measure)
        return elide(tag + shown, avail, where="end", measure=measure)

    mode = {"content": "content", "index": os_index.engine() or "index"}.get(
        virtual["mode"], "filename")
    narrowed = virtual.get("filters") or ""
    query = virtual["query"]
    if query:
        label = f'⌕ "{query}" ({mode}{" · " + narrowed if narrowed else ""})'
    else:
        label = f'⌕ {narrowed} ({mode})'
    if has_root:
        room = avail - measure(label + _VIRTUAL_ROOT_SEP)
        # Enough for a short leaf; anything less would be a fragment.
        if room >= measure("x" * 8):
            shown = abbreviate_path(str(root), room, measure=measure)
            if measure(shown) <= room:
                return label + _VIRTUAL_ROOT_SEP + shown
    return elide(label, avail, where="end", measure=measure)


def _xft_header_text(path, avail: float, measure=len) -> str:
    """``[results.xft]/group`` for a pane inside an ``.xft`` tree, and —
    while its producer is still rewriting it — that the groups may change,
    with the producer's progress. That part has priority over the path: acting
    on a provisional group without knowing it is the mistake to prevent."""
    file_path, key = xft.split(path)
    label = f"[{_StdPath(file_path).name}]" + (f"/{key}" if key else "")
    try:
        doc = xft.load(file_path)
    except OSError:
        doc = None
    if doc is None or not doc.provisional:
        return abbreviate_path(label, avail, measure=measure)
    pct = doc.progress_text()
    note = f"  ·  scanning{' ' + pct if pct else ''} — groups may change"
    room = avail - measure(note)
    if room < measure("x" * 8):
        return elide(note.strip(" ·"), avail, where="end", measure=measure)
    return abbreviate_path(label, room, measure=measure) + note


#: How many closed AI conversations are kept to resume (#1019), and the app
#: state key they are kept under for the next run.
_CLOSED_AGENTS_MAX = 20
_CLOSED_AGENTS_KEY = "agents.closed"
#: The session tabs open at the last exit, to reopen (RESTORE_SESSIONS).
_SESSION_TABS_KEY = "sessions.tabs"


def _tab_label(pane: dict) -> str:
    """What a tab is called in the strip: a directory's last component (the
    whole path at a root, so ``/`` and ``s3://bucket/`` still say something),
    an archive by its file name, a list by its title, a search by its query."""
    virtual = pane.get("virtual")
    if virtual:
        if virtual.get("kind") == "search":
            return f'⌕ {virtual.get("query", "")}'
        root = virtual.get("root")
        name = getattr(root, "name", "") if root is not name_key.WHOLE_PATH else ""
        title = virtual.get("title", "")
        return f"[{title}] {name}" if name else f"[{title}]"
    path_str = str(pane["path"])
    if path_str.startswith("archive://"):
        label = _archive_header_label(path_str)
        return label.rsplit("/", 1)[-1] or label
    return pane["path"].name or path_str


#: A folder tab's icon by what the pane shows (#1019): a directory, an
#: archive, a search's results, an imported list. Glyphs every terminal font
#: has.

_PANE_TAB_ICONS = {"dir": "▸", "archive": "▣", "search": "⌕", "list": "≡"}


def _tab_parts(pane: dict) -> tuple[str, str]:
    """A folder tab's ``(icon, label)`` in the strip: what :func:`_tab_label`
    says, its kind as the icon (a search's ``⌕`` leaves the label for it)."""
    virtual = pane.get("virtual")
    if virtual:
        if virtual.get("kind") == "search":
            return _PANE_TAB_ICONS["search"], virtual.get("query", "")
        return _PANE_TAB_ICONS["list"], _tab_label(pane)
    if str(pane["path"]).startswith("archive://"):
        return _PANE_TAB_ICONS["archive"], _tab_label(pane)
    return _PANE_TAB_ICONS["dir"], _tab_label(pane)


def _archive_header_label(path_str: str) -> str:
    """Render an ``archive://…#internal`` URI for the pane header as
    ``[archive.zip]/internal/path`` (or ``[archive.zip]`` at the archive root),
    so a browsed archive reads as a location rather than a raw URI. Assumes
    ``path_str`` starts with ``archive://`` (the caller checks)."""
    path_part = path_str[len("archive://"):]
    archive_path, sep, internal = path_part.partition("#")
    archive_name = _StdPath(archive_path).name
    if not sep:  # malformed (no '#'); fall back to the raw string
        return path_str
    return f"[{archive_name}]/{internal}" if internal else f"[{archive_name}]"


def _stem_selection(name: str, is_dir: bool) -> tuple[int, int] | None:
    """The rename prompt's initial selection: the span of ``name``'s stem, or
    None to select the whole name. Selecting only the stem lets typing replace
    the name body while the extension survives. Directories, dotfiles, and
    extensionless names have no extension to protect, so they keep the
    whole-name selection."""
    stem = name if is_dir else os.path.splitext(name)[0]
    return (0, len(stem)) if 0 < len(stem) < len(name) else None


def _subshell_command(config) -> list[str]:
    """The command the subshell action launches: ``SUBSHELL`` from the config
    if set, else ``$SHELL``, else the platform default — ``%COMSPEC%``
    (cmd.exe) on Windows, else ``/bin/sh``, or ``/system/bin/sh`` where
    there is no ``/bin`` (Android) (issue #288). A string names a
    single command; a list carries arguments. No shlex-splitting: a Windows
    path like ``C:\\Windows\\system32\\cmd.exe`` must survive intact."""
    shell = getattr(config, "SUBSHELL", None) or os.environ.get("SHELL")
    if not shell:
        if os.name == "nt":
            shell = os.environ.get("COMSPEC", "cmd.exe")
        else:
            # Android keeps its shell in /system/bin and has no /bin.
            shell = next((sh for sh in ("/bin/sh", "/system/bin/sh") if os.path.exists(sh)),
                         "/bin/sh")
    return list(shell) if isinstance(shell, (list, tuple)) else [shell]


#: Content inset for the chrome bars (pane header / footer, global status), in
#: device pixels on a vector backend. This replaces the old window-level margin
#: (``Panel.set_layout(margin_px=…)``): each bar's *surface* fills its whole slot
#: — edge to edge — while only its *text* is inset by this much, so the colored
#: bars reach the window frame with no gap and the content still breathes. See
#: ``_bar_pad`` for the grid fallback and the FilePane's own ``CONTENT_PAD_CELLS``.
BAR_PAD_PX = 4.0

#: How long (seconds) a pane's disk-usage reading is cached before the footer
#: re-queries the filesystem. The footer redraws every frame, so an uncached
#: ``statvfs`` per draw would be wasteful — and could stall on a slow network
#: mount. A short TTL keeps the readout fresh without hammering the syscall.
DISK_USAGE_TTL = 5.0


def _bar_pad(ctx) -> tuple[float, float]:
    """``(x, y)`` content inset for a chrome bar, in base units, from its
    DrawContext. On a vector backend both are ``BAR_PAD_PX`` device pixels. On a
    character grid the horizontal inset is one whole cell (matching the single
    leading space the bars carried before) and the vertical inset is zero — a
    grid cannot spend a fraction of a row, and a whole extra row would waste
    space on a terminal."""
    if not ctx.vector_shapes:
        return (1.0, 0.0)
    bw, bh = ctx.base_size
    return (BAR_PAD_PX / bw if bw else 0.0, BAR_PAD_PX / bh if bh else 0.0)


#: Shared with the viewers' and dialogs' hint rows (#1019).
_hover_part = hover_part


def _bar_height(ctx) -> SizeRequest:
    """Height request (base units) for a ``size="content"`` chrome bar that
    reserves ``BAR_PAD_PX`` of vertical padding on top of its single text row —
    the header pads its top, the status bar its bottom. Vector backends only;
    a grid keeps the bare one-row height (``ctx.snap``)."""
    pad = 0.0 if ctx.snap else (BAR_PAD_PX / ctx.base_h if ctx.base_h else 0.0)
    h = 1.0 + pad
    return SizeRequest(min=h, preferred=h, max=h)



def _path_row_height(ctx, pad: float) -> float:
    """The header's path row: one line and its inset (``pad``, none on a
    grid), or as tall as a finger needs on a touch screen (PuiKit's
    tap_height) - the path's names are places to tap."""
    return tap_pitch(ctx, 1.0 + pad)


def _same_volume(sources: list, dest_dir) -> bool:
    """Whether every source lives on the volume ``dest_dir`` is on — the test
    Finder and Explorer use to pick move over copy for an unmodified drop.
    Anything not local, or not stat-able, counts as another volume (copy)."""
    if path_schemes.is_uri(str(dest_dir)):
        return False
    try:
        dest_dev = os.stat(str(dest_dir)).st_dev
    except OSError:
        return False
    for src in sources:
        if path_schemes.is_uri(str(src)):
            return False
        try:
            if os.lstat(str(src)).st_dev != dest_dev:
                return False
        except OSError:
            return False
    return True


def _breadcrumbs(text: str, path, pad_x: float, measure, spans: list | None = None) -> list:
    """The clickable components of a header ``text`` showing ``path``.

    The text is what the header drew — possibly abbreviated (``/…/b/c``,
    ``~/x``, ``[a.zip]/d``) — so components are matched to directories from
    the right: the last name is ``path``, the one before it its parent, and so
    on up ``Path.parent``, which walks archives and remote locations the same
    way Backspace does. An ellipsis is not a place; a leading separator is the
    root. ``spans``, when given, gets each crumb's ``(start, end)`` in
    ``text``, in the same order."""
    ancestors, seen, p = [], set(), path
    while p is not None and str(p) not in seen:
        ancestors.append(p)
        seen.add(str(p))
        try:
            parent = p.parent
        except Exception:  # noqa: BLE001 — a backend without parents: stop
            break
        if str(parent) == str(p):
            break
        p = parent
    runs = [(m.start(), m.end()) for m in re.finditer(r"[^/\\]+", text)]
    crumbs = []
    for k, (a, b) in enumerate(reversed(runs)):
        if k >= len(ancestors):
            break
        if "…" in text[a:b]:
            continue
        child = ancestors[k - 1].name if k > 0 else None
        crumbs.append((pad_x + measure(text[:a]), pad_x + measure(text[:b]),
                       ancestors[k], child))
        if spans is not None:
            spans.append((a, b))
    if text[:1] in ("/", "\\") and len(ancestors) > len(runs):
        root = ancestors[-1]
        child = ancestors[-2].name if len(ancestors) > 1 else None
        crumbs.append((pad_x, pad_x + measure(text[:1]), root, child))
        if spans is not None:
            spans.append((0, 1))
    return crumbs

#: How much of the hover's backing a path name's chip shows on a touch
#: screen, where there is no hover: enough to read as a button, faint enough
#: that the hovered (pressed) one still stands out.
CRUMB_CHIP_STRENGTH = 0.5
#: On a touch screen, the room inside a path name's chip, either side of the
#: name, and the room either side of a separator, in pixels (#1155).
CRUMB_CHIP_PAD_PX = 6.0
CRUMB_SEP_GAP_PX = 4.0


def _crumb_spacing(ctx) -> tuple[float, float]:
    """(chip pad, separator gap) in base units."""
    bw = (getattr(ctx, "base_size", None) or (0, 0))[0]
    if not bw:
        return 0.5, 0.3
    return CRUMB_CHIP_PAD_PX / bw, CRUMB_SEP_GAP_PX / bw


def _spaced_layout(ctx, text: str, measure, x: float = 0.0) -> list:
    """The path ``text`` as a touch screen lays it out: ``[(start, end,
    x0, x1, text_x)]`` per name and separator. A name that will wear a chip
    - any but the last (the directory you are in) and an ellipsis - takes
    :data:`CRUMB_CHIP_PAD_PX` of room either side; a separator takes
    :data:`CRUMB_SEP_GAP_PX`. ``(x0, x1)`` is the chip of a name."""
    chip_pad, sep_gap = _crumb_spacing(ctx)
    tokens = list(re.finditer(r"[^/\\]+|[/\\]", text))
    names = [m for m in tokens if m.group() not in ("/", "\\")]
    last = names[-1].start() if names else -1
    out = []
    for m in tokens:
        token = m.group()
        w = measure(token)
        if token in ("/", "\\"):
            room = sep_gap
        elif m.start() == last or "\u2026" in token:
            room = 0.0
        else:
            room = chip_pad
        out.append((m.start(), m.end(), x, x + w + 2 * room, x + room))
        x += w + 2 * room
    return out


def _spaced_measure(ctx, measure):
    """``measure`` for a whole path as :func:`_spaced_layout` lays it out
    (what abbreviating it to the bar's width needs)."""
    def spaced(text, *args):
        layout = _spaced_layout(ctx, text, lambda t: measure(t, *args))
        return layout[-1][3] if layout else 0.0
    return spaced


class PaneHeader(Widget):
    """The location bar above a pane: its current path, brighter when active."""

    def __init__(self, app: "XeFMApp", pane_name: str):
        self.app = app
        self.pane_name = pane_name
        # Captured each draw, for menu_anchor: the bar's screen rect and the
        # path text's left inset.
        self._abs: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self._pad_x = 0.0
        #: The path's clickable components from the last draw:
        #: ``(x0, x1, directory, child name)`` — a click between x0 and x1 goes
        #: to ``directory`` with the cursor on ``child`` (#589).
        self._crumbs: list = []
        self._path_row: tuple[float, float] | None = None
        #: The tab strip, which keeps where each tab landed for a click.
        self._strip = TabStrip()

    def _tabs(self) -> list:
        return self.app.pm.tabs[self.pane_name]

    def menu_anchor(self) -> tuple[float, float]:
        """Where the directory's context menu opens from the keyboard: hanging
        from this bar — the line that names the directory — under the start of
        the path, so it reads as a menu for the directory rather than for the
        first row of the listing below."""
        x, y, _w, h = self._abs
        return x + self._pad_x, y + h

    def draw(self, ctx) -> None:
        pane = self.app.pane(self.pane_name)
        active = self.app.pm.active_pane == self.pane_name
        # Inset the text from the top/left/right; the surface fills the whole slot.
        pad_x, pad_y = _bar_pad(ctx)
        self._abs = ctx.screen_rect
        # Along a screen's edge the inset grows on that side (xefm.screen_edge).
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        avail = max(0.0, ctx.size_units[0] - 2 * pad_x - edge_l - edge_r)
        pad_x += edge_l
        self._pad_x = pad_x
        virtual = pane.get("virtual")
        # On a touch screen the path is laid out wider (the names as chips,
        # room around each separator), so it is abbreviated to fit that.
        spaced = (not virtual) and ctx.vector_shapes and self._touch()
        fit = _spaced_measure(ctx, ctx.measure_text) if spaced else ctx.measure_text
        if virtual:
            # Not a directory: a search-results feed or an imported list. Say so
            # (and which pane an operation will hit) first, then the root its
            # rows are named from.
            text = _virtual_header_text(virtual, avail, measure=ctx.measure_text)
        elif self.app._is_archive(pane["path"]):
            # A browsed archive: show [archive.zip]/sub rather than the raw URI.
            label = _archive_header_label(str(pane["path"]))
            text = abbreviate_path(label, avail, measure=fit)
        elif xft.is_xft_path(pane["path"]):
            text = _xft_header_text(pane["path"], avail, measure=fit)
        else:
            # Drop whole directory components rather than cutting mid-name, so
            # every name still on screen is one the user can actually read.
            text = abbreviate_path(str(pane["path"]), avail, measure=fit)
        fg = ctx.theme.accent if active else ctx.theme.text
        # The path centred in its row's one inset - half above, half below -
        # rather than padded on top only, where it sat low (#1019 hand check).
        # On a touch screen the row is as tall as a finger needs - its names
        # are places to tap - and the path is centred in that.
        row_h = _path_row_height(ctx, pad_y)
        row_top = 0.0
        tabs = self._tabs()
        if len(tabs) > 1:
            self._draw_tabs(ctx, tabs, pad_x, pad_y, avail, active)
            # The same inset below the tabs as above them (#1019 hand check).
            row_top = tab_height(ctx) + 2 * pad_y
        else:
            self._strip.clear()
        path_y = row_top + (row_h - 1.0) / 2
        path_style = Style(fg=fg, attr=TextAttribute.BOLD)
        self._path_row = (row_top, row_top + row_h)
        # Measured in the bold the path is drawn in, so a click and the
        # hover below land on the names, not to their left.
        spans: list = []
        bold = lambda t: ctx.measure_text(t, path_style)  # noqa: E731
        if spaced:
            # A finger has no hover to find the names by: each one above the
            # current directory is a chip, with room inside it and around the
            # separators, so the places to tap read apart (#1155). Measured
            # the same spaced way, a crumb's span is its chip.
            crumbs = _breadcrumbs(text, pane["path"], pad_x, bold, spans)
            layout = {a: (x0, x1) for a, _b, x0, x1, _tx
                      in _spaced_layout(ctx, text, bold, pad_x)}
            self._crumbs = [(*layout[a], target, child)
                            for (_x0, _x1, target, child), (a, _b) in zip(crumbs, spans)]
            self._draw_spaced_path(ctx, text, spans, pane["path"], pad_x,
                                   path_y, path_style)
            return
        self._crumbs = ([] if virtual else
                        _breadcrumbs(text, pane["path"], pad_x, bold, spans))
        ctx.draw_text(pad_x, path_y, text, path_style)
        # A name in the path is a place to go: it shows so under the pointer,
        # as the status bar's hints do (#1019 hand check).
        for (x0, _x1, _target, _child), (a, b) in zip(self._crumbs, spans):
            if _hover_part(ctx, x0, text[a:b], path_style, path_y):
                break

    def _touch(self) -> bool:
        caps = getattr(self.app.backend, "capabilities", None)
        return bool(caps is not None and caps.supports("touch"))

    def _draw_spaced_path(self, ctx, text, spans, path, x, y, style) -> None:
        """The path laid out for a finger: each name with
        :data:`CRUMB_CHIP_PAD_PX` of room either side, each separator with
        :data:`CRUMB_SEP_GAP_PX` (:func:`_spaced_layout`), and behind every
        name that is a place to go - all but the current directory - a chip
        of the hover's backing, faint (:data:`CRUMB_CHIP_STRENGTH`), full
        while the finger is on it. The current directory has no chip and no
        room of its own.
        ``self._crumbs`` was placed by the same layout, so each crumb's
        ``(x0, x1)`` is its chip."""
        from xefm.file_pane import DEFAULT_BG, _mix
        from xefm.tab_strip import hover_backing
        theme = ctx.theme
        bar = ctx.background or theme.surface_bg("status") or DEFAULT_BG
        opacity = getattr(ctx, "surface_opacity", 1.0)
        pressed = hover_backing(theme, bar, opacity)
        faint = _mix(tuple(bar)[:3], pressed, CRUMB_CHIP_STRENGTH)
        here = str(path)
        # Not the directory you are in, nor the root's lone separator, which
        # touches the first name and would merge into its chip.
        chips = {a for (_x0, _x1, target, _c), (a, b) in zip(self._crumbs, spans)
                 if str(target) != here and text[a:b] not in ("/", "\\")}
        for a, b, x0, x1, text_x in _spaced_layout(
                ctx, text, lambda t: ctx.measure_text(t, style), x):
            if a in chips:
                on = ctx.pointer_in(x0, y, x1 - x0, 1.0)
                ctx.round_rect(x0, y, x1 - x0, 1.0, Style(bg=pressed if on else faint),
                               radius=4.0, hints={"fill": True})
                if on:
                    ctx.set_cursor("pointer")
            ctx.draw_text(text_x, y, text[a:b], style)

    def _draw_tabs(self, ctx, tabs, pad_x, y, avail, active) -> None:
        """The tab strip (:mod:`xefm.tab_strip`), as a screen's (#1019): one
        chip per tab - its kind's icon, its name, ``×`` to close it - then
        ``+`` for another, the current one bold, in the accent on the active
        pane as the path is. Its ground runs over the bar's inset above the
        tabs and the same inset below them, so the strip reads as one band
        above the path, the tabs centred in it; its colours are the window's
        strip's (:func:`~xefm.tab_strip.strip_colors`)."""
        current = self.app.pm.tab_index[self.pane_name]
        chips = [Tab(label, icon=icon, closable=True)
                 for icon, label in (_tab_parts(t) for t in tabs)]
        height = tab_height(ctx)
        colors = strip_colors(ctx.theme, pane=True,
                              opacity=getattr(ctx, "surface_opacity", 1.0))
        self._strip.draw(ctx, [*chips, Tab(NEW_TAB)], current, pad_x, y, avail,
                         emphasis=active, height=height, ground_height=y + height + y,
                         colors=colors)

    def handle_event(self, event) -> bool:
        """A click on a tab shows it, a tab dragged along the strip moves
        there (#1019); a click on a path component goes there — the mouse's
        Backspace and Jump (#589). Anywhere else on the bar just makes the
        pane active."""
        if getattr(event, "button", "left") not in ("left", None):
            return False
        count = len(self._tabs()) if self._strip.row is not None else 0
        if event.type is EventType.MOUSE_DOWN:
            self._strip.press(event.x or 0.0, event.y or 0.0, count)
            return False  # the press→click gesture still runs
        if event.type is EventType.MOUSE_DRAG:
            if self._strip.drag(event.x or 0.0, count):
                self.app.panel.render()  # the line where it would land moved
            return self._strip.dragging
        if event.type is EventType.MOUSE_UP:
            dragging = self._strip.dragging
            move = self._strip.release()
            if move is not None:
                self.app.pm.move_tab(self.pane_name, *move)
            if dragging:
                self.app.panel.render()
            return dragging
        if event.type is not EventType.MOUSE_CLICK or not self._strip.take_click():
            return False
        y = event.y or 0.0
        if self._strip.on_row(y):
            x = event.x or 0.0
            closing = self._strip.hit_close(x, y)
            index = self._strip.hit(x, y)
            if closing is not None:
                self.app.close_tab_at(self.pane_name, closing)
            elif index == len(self._tabs()):  # the + after the tabs
                self.app.pm.active_pane = self.pane_name
                self.app._sync_active()
                self.app.new_tab()
            elif index is not None:
                self.app.select_tab(self.pane_name, index)
            else:
                return False
            self.app.panel.render()
            return True
        app = self.app
        app.pm.active_pane = self.pane_name
        app._sync_active()
        row = self._path_row
        if row is not None and row[0] <= y < row[1]:
            x = event.x or 0.0
            for x0, x1, target, child in self._crumbs:
                if x0 <= x < x1:
                    pane = app.pane(self.pane_name)
                    if str(target) != str(pane["path"]):
                        app._go_to_dir(pane, target, child)
                    break
        return True

    def measure(self, ctx, axis, available) -> SizeRequest:
        # The path's row and one inset, which draw() splits above and below it
        # (vector backends; none on a grid). The bar is placed with
        # size="content" so this height wins. A pane with more than one tab
        # adds the tab strip with that inset above and below it.
        if axis != "y":
            return SizeRequest()
        pad = 0.0 if ctx.snap else (BAR_PAD_PX / ctx.base_h if ctx.base_h else 0.0)
        h = _path_row_height(ctx, pad)
        if len(self._tabs()) > 1:
            h += tab_height(ctx) + 2 * pad
        return SizeRequest(min=h, preferred=h, max=h)


class PaneFooter(Widget):
    """The info bar below a pane: dir/file counts, selection, sort, filter."""

    def __init__(self, app: "XeFMApp", pane_name: str):
        self.app = app
        self.pane_name = pane_name
        #: This footer's absolute rect (base units), captured each draw, so the
        #: controller can position the isearch overlay exactly on top of it.
        self.rect: tuple[float, float, float, float] | None = None
        #: Clickable segments from the last draw: ``(x0, x1, action)``.
        self._hits: list = []

    def draw(self, ctx) -> None:
        self.rect = ctx.screen_rect
        pane = self.app.pane(self.pane_name)
        active = self.app.pm.active_pane == self.pane_name
        pad_x, _ = _bar_pad(ctx)  # left/right inset; the surface fills the slot
        # Along a screen's edge the inset grows on that side (xefm.screen_edge);
        # at its bottom the bar is taller under the text.
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        avail = max(0.0, ctx.size_units[0] - 2 * pad_x - edge_l - edge_r)
        pad_x += edge_l
        dirs, files = self.app.counts(pane)
        nsel = len(pane["selected_files"])
        sel = f" ({nsel} selected)" if nsel else ""
        # Selection mode (#1155) leads the line, where a narrow pane still
        # shows it: a tap means something else while it is on, and an armed
        # range waits for the tap that ends it.
        mode = ""
        if self.app.selecting(pane):
            mode = _tr.label("pane_footer.selection_range" if pane.get("_selection_range")
                             else "pane_footer.selection_mode") + "  |  "
        # A registered filter is stored under its name and read back under its
        # label, so the bar says "Images", not "images" (xefm.filters).
        filt = (f"  |  Filter: {filters.label(pane['filter_pattern'])}"
                if pane["filter_pattern"] else "")
        sort = self.app.flm.get_sort_description(pane)
        preview = self.app._paste_preview(pane)
        paste = f"  |  {preview}" if preview else ""
        text = f"{mode}{dirs} dirs, {files} files{sel}  |  {sort}{filt}{paste}"
        fg = ctx.theme.text if active else ctx.theme.muted_text
        style = Style(fg=fg, attr=TextAttribute.BOLD if active else TextAttribute.NORMAL)
        # Centred in a row as tall as a finger needs on a touch screen: the
        # sort and the filter are places to tap.
        ty = (tap_pitch(ctx, 1.0) - 1.0) / 2

        # Free/total space of the pane's filesystem, right-aligned so it stays put
        # (and readable) while the left summary elides as the pane narrows. Absent
        # for remote panes (S3/SCP) or a filesystem that can't be queried.
        reserved = 0.0
        disk = self.app.disk_free_total(pane)
        if disk is not None:
            free, total = disk
            gap = ctx.measure_text("   ")
            # The counts come first: the readout is drawn only where they still
            # fit whole beside it, dropping the total before giving up on it -
            # on a narrow pane (a phone held upright) "2 dirs, 0 files" says
            # more than a free space with the counts cut to "2".
            # (With room for the ellipsis the rest of the line elides to.)
            counts_w = ctx.measure_text(f"{mode}{dirs} dirs, {files} files{sel} …", style)
            for disk_text in (f"{format_size(free)} free / {format_size(total)}",
                              f"{format_size(free)} free"):
                disk_w = ctx.measure_text(disk_text, style)
                if counts_w + gap + disk_w <= avail:
                    ctx.draw_text(pad_x + avail - disk_w, ty, disk_text, style)
                    reserved = disk_w + gap
                    break

        left = elide(text, max(0.0, avail - reserved), measure=ctx.measure_text)
        ctx.draw_text(pad_x, ty, left, style)
        # The sort and the filter read as settings, so a click opens them (#589)
        # — where they are still on screen after eliding.
        self._hits = []
        for part, action in ((sort, "sort"), (filt.strip(" |"), "filter")):
            start = text.find(part) if part else -1
            if start < 0 or start + len(part) > len(left):
                continue
            # Measured in the style the line is drawn in: bold on the active
            # pane, and a proportional bold is wider — measured plain, the
            # targets drifted left of the words on the desktop.
            x0 = pad_x + ctx.measure_text(text[:start], style)
            self._hits.append((x0, x0 + ctx.measure_text(part, style), action))
            _hover_part(ctx, x0, part, style)

    def handle_event(self, event) -> bool:
        if event.type is not EventType.MOUSE_CLICK or event.button != "left":
            return False
        self.app.pm.active_pane = self.pane_name
        self.app._sync_active()
        x = event.x or 0.0
        for x0, x1, action in self._hits:
            if x0 <= x < x1:
                self.app._run_action(_ctx.FILER, action)
                break
        return True

    def measure(self, ctx, axis, available) -> SizeRequest:
        # One row; along the screen's bottom (a touch device whose status bar
        # is on the control panel's screen) the edge's room under it.
        if axis != "y":
            return SizeRequest()
        h = tap_pitch(ctx, 1.0) + self.app._bottom_edge_room(ctx, status_in_window=False)
        return SizeRequest(min=h, preferred=h, max=h)


class StatusBar(Widget):
    """The bottom bar: global key hints (XeFM's dynamic status line, simplified).

    The key labels are derived from the live keymap (§2.3) so the bar tracks
    user rebindings rather than repeating hardcoded strings."""

    #: (action, label) pairs shown as ``<key> <label>``, in bar order. The key
    #: for each is looked up from the keymap and formatted for display.
    #: ``help`` leads: the bar elides from the right on narrow windows, and the
    #: help dialog is the hint that reveals every other binding.
    _HINTS = (
        ("help", _ids.label("hint.filer.help")),
        ("quit", _ids.label("hint.filer.quit")),
        ("switch_pane", _ids.label("hint.filer.switch_pane")),
        ("toggle_select_down", _ids.label("hint.filer.toggle_select_down")),
        ("open_item", _ids.label("hint.filer.open_item")),
        ("go_parent", _ids.label("hint.filer.go_parent")),
        ("copy_files", _ids.label("hint.filer.copy_files")),
        ("move_files", _ids.label("hint.filer.move_files")),
        ("delete_files", _ids.label("hint.filer.delete_files")),
        ("create_directory", _ids.label("hint.filer.create_directory")),
        ("isearch", _ids.label("hint.filer.isearch")),
    )

    #: The file list's buttons on a touch device (xefm.hint_bar), in place of
    #: ``_HINTS``: what a finger reaches for often - not help or quit, which
    #: the menu bar holds and which are rarely wanted once known, nor open or
    #: switch, which a double tap and a tap on the other pane do. Shown whether
    #: or not a key is bound to it: a tap runs it.
    _TOUCH_HINTS = (
        ("go_parent", _ids.label("hint.filer.go_parent")),
        # A finger marks in selection mode (#1155), where a tap marks.
        ("selection_mode", _ids.label("hint.filer.selection_mode")),
        ("copy_files", _ids.label("hint.filer.copy_files")),
        ("move_files", _ids.label("hint.filer.move_files")),
        ("rename", _ids.label("hint.filer.rename")),
        ("delete_files", _ids.label("hint.filer.delete_files")),
        ("create_directory", _ids.label("hint.filer.create_directory")),
        ("isearch", _ids.label("hint.filer.isearch")),
        # Getting somewhere: a finger has no Alt-Left or F-key for these.
        ("favorites", _ids.label("hint.filer.favorites")),
        ("history", _ids.label("hint.filer.history")),
        ("go_back", _ids.label("hint.filer.go_back")),
        ("go_forward", _ids.label("hint.filer.go_forward")),
        ("drives", _ids.label("hint.filer.drives")),
        ("command_palette", _ids.label("hint.filer.commands")),
    )

    #: The file list's buttons while its pane is in selection mode (#1155),
    #: on a touch device or not: the way out, the marking a tap cannot do, and
    #: what the marks are usually for. The rest is in the menu bar and the
    #: commands.
    _SELECTION_HINTS = (
        ("selection_mode", _ids.label("hint.selection_mode.done"), "done"),
        ("selection_range", _ids.label("hint.selection_mode.range")),
        ("select_all", _ids.label("hint.selection_mode.all")),
        ("unselect_all", _ids.label("hint.selection_mode.none")),
        ("copy_files", _ids.label("hint.filer.copy_files")),
        ("move_files", _ids.label("hint.filer.move_files")),
        ("delete_files", _ids.label("hint.filer.delete_files")),
        ("command_palette", _ids.label("hint.filer.commands")),
    )

    #: The Activity screen's buttons on a touch device (xefm.hint_bar): what
    #: works there, shown whether or not a key is bound to it - a tap runs it.
    _ACTIVITY_HINTS = (
        ("help", _ids.label("hint.filer.help")),
        ("tasks", _ids.label("hint.activity.tasks")),
        ("scroll_log_page_up", _ids.label("hint.activity.page_up")),
        ("scroll_log_page_down", _ids.label("hint.activity.page_down")),
        ("copy_log_all", _ids.label("hint.activity.copy_log")),
        ("command_palette", _ids.label("hint.activity.commands")),
    )

    #: A terminal session's buttons on a touch device, ``(action, label,
    #: icon)``: run in the ``terminal`` context (keys named only where the
    #: program lets XeFM have them: XeFMApp._session_status_parts).
    _TERMINAL_HINTS = (
        ("terminal.switch_screen", _ids.label("hint.terminal.files"), "folder"),
        ("terminal.close", _ids.label("hint.terminal.close"), "close"),
        ("terminal.new", _ids.label("hint.terminal.new"), "add"),
        ("command_palette", _ids.label("hint.terminal.commands"), "apps"),
    )

    #: A recent slot's icon where its action has none of its own.
    _RECENT_ICON = "replay"

    #: Shown in place of the hints while the footer isearch is open, so the bottom
    #: bar explains the isearch keys rather than the (now-inaccessible) global
    #: ones. ``(action, action, label)`` — a pair renders as ``k1/k2 label``, a
    #: lone action (second entry ``None``) as ``k label``. Read from the keymap
    #: like ``_HINTS``, since the isearch keys are rebindable actions of their
    #: own context.
    _ISEARCH_HINTS = (
        ("isearch.prev_match", "isearch.next_match", _ids.label("hint.isearch.prev_next_match")),
        ("isearch.toggle_select_up", "isearch.toggle_select_down", _ids.label("hint.isearch.select")),
        ("isearch.select_matches", None, _ids.label("hint.isearch.all")),
        ("isearch.accept", None, _ids.label("hint.isearch.stop")),
        ("isearch.cancel", None, _ids.label("hint.isearch.cancel")),
    )

    def __init__(self, app: "XeFMApp"):
        self.app = app
        self._hints_cache: list | None = None
        self._touch_cache: list | None = None
        self._selection_cache: list | None = None
        self._isearch_cache: tuple | None = None   # (touch, parts)
        #: Clickable hints from the last draw (#589): :class:`HintHit` targets -
        #: what each runs (a file-list action, a session's part), or the key
        #: it presses.
        self._hits: list = []
        #: The spinner in front of a running task (#599 hand check): PuiKit's
        #: own, so it turns on its own and is one cell wide everywhere.
        self._busy = BusyIndicator()
        #: A task waiting on an answer (#887 hand check): what its part says,
        #: and when it began to, so the part blinks for a while and then
        #: stays highlighted. ``_attention_ticking`` while a blink tick runs.
        self._attention_text: str | None = None
        self._attention_since = 0.0
        self._attention_ticking = False

    def invalidate(self) -> None:
        """Drop both cached lines, so the next draw rebuilds them from the
        keymap as it stands now. Called when a config reload rebinds keys —
        the one moment the keymap changes under a running bar (issue #382)."""
        self._hints_cache = None
        self._touch_cache = None
        self._selection_cache = None
        self._isearch_cache = None

    def _hints(self) -> list:
        """Build (and cache) the hint line from the keymap — the bar redraws
        every frame, so the lookups are done once and kept until
        :meth:`invalidate` says the keymap has moved. Each part runs its
        action when clicked (#589)."""
        if self._hints_cache is None:
            parts = []
            for action, label in self._HINTS:
                keys, _ = self.app.keys.get_keys_for_action(action)
                if keys:
                    shown = self.app.keys.format_key_for_display(keys[0])
                    parts.append(hint_key(shown, _tr.label(label), self._runner(action),
                                          icon=ACTION_ICONS.get(action, "")))
            self._hints_cache = parts
        return self._hints_cache

    def _activity_hints(self) -> list:
        """The Activity screen's buttons (a touch device only): each names its
        key where one is bound, and runs its action when tapped; then its
        recent slots."""
        return self._buttons(self._ACTIVITY_HINTS) + self.recent_buttons("activity")

    def _touch_hints(self) -> list:
        """The file list's buttons on a touch device (:attr:`_TOUCH_HINTS`)
        and its recent slots (:mod:`xefm.touch_recent`), cached as
        :meth:`_hints` is."""
        if self._touch_cache is None:
            self._touch_cache = (self._buttons(self._TOUCH_HINTS)
                                 + self.recent_buttons("filer"))
        return self._touch_cache

    def recent_buttons(self, bar: str, run=None, takes=None, view=None) -> list:
        """``bar``'s recent slots as buttons, after its fixed ones: each
        names its key where one is bound and runs its action when tapped -
        through ``run`` (given the action's name) when given, else as a file
        list action; ``takes`` filters the keys named, as a terminal's own
        buttons are (only a key the program lets XeFM have). A slot whose
        action can no longer run there (an extension gone, a skill deleted)
        is let go. ``view`` is the terminal whose bar it is."""
        app = self.app
        recent = getattr(app, "touch_recent", None)
        if recent is None:
            return []
        context = _ctx.TERMINAL if bar == "terminal" else _ctx.FILER
        parts = []
        for action in recent.slots(bar):
            if not app._touch_bar_runs(bar, action, view):
                recent.forget(bar, action)
                continue
            keys, _ = app.keys.get_keys_for_action(action, context)
            if takes is not None:
                keys = [k for k in keys if takes(k, action)]
            shown = app.keys.format_key_for_display(keys[0]) if keys else ""
            parts.append(Hint((HintKey(shown, run=self._recent_runner(bar, action, run)),),
                              self._recent_label(action),
                              icon=ACTION_ICONS.get(action, self._RECENT_ICON)))
        return parts

    def _recent_runner(self, bar: str, action: str, run):
        """What a tap on ``action``'s recent slot runs: the action, after
        marking it the most recently used."""
        def tapped():
            self.app.touch_recent.used(bar, action)
            if run is not None:
                return run(action)
            return self.app._run_action(_ctx.FILER, action)
        return tapped

    def _recent_label(self, action: str) -> str:
        """A recent slot's name: the bars' own short label for the action
        where one of them has it, else the menu item's, else the action's
        name read as words."""
        for table in (self._TOUCH_HINTS, self._HINTS, self._ACTIVITY_HINTS,
                      self._TERMINAL_HINTS):
            for row in table:
                if row[0] == action:
                    return _tr.label(row[1])
        label = self.app._reached_labels.get(action)
        return label if label else fallback_label(action)

    def _selection_hints(self) -> list:
        """The buttons of a pane in selection mode (:attr:`_SELECTION_HINTS`),
        cached as :meth:`_hints` is."""
        if self._selection_cache is None:
            self._selection_cache = self._buttons(self._SELECTION_HINTS)
        return self._selection_cache

    def _buttons(self, table) -> list:
        """A touch bar's buttons for ``(action, label)`` rows: each names its
        key where one is bound, and runs its action when tapped. A row may
        name its own icon third, where the action's (``ACTION_ICONS``) says
        the wrong thing there (``selection_mode`` ending the mode: done)."""
        parts = []
        for action, label, *icon in table:
            keys, _ = self.app.keys.get_keys_for_action(action)
            shown = self.app.keys.format_key_for_display(keys[0]) if keys else ""
            parts.append(Hint((HintKey(shown, run=self._runner(action)),), _tr.label(label),
                              icon=icon[0] if icon else ACTION_ICONS.get(action, "")))
        return parts

    def _runner(self, action: str):
        """What a click on ``action``'s hint runs: the action, in the file
        list's context."""
        return lambda: self.app._run_action(_ctx.FILER, action)

    def _isearch_key(self, action: str) -> str:
        """The first key bound to ``action`` in the isearch context, display-
        formatted — empty when the action is unbound there."""
        keys, _ = self.app.keys.get_keys_for_action(action, _ctx.ISEARCH)
        return self.app.keys.format_key_for_display(keys[0]) if keys else ""

    #: Each isearch action's button icon on a touch device.
    _ISEARCH_ICONS = {
        "isearch.prev_match": "expand_less", "isearch.next_match": "expand_more",
        "isearch.toggle_select_up": "check_box", "isearch.toggle_select_down": "check_box",
        "isearch.select_matches": "select_all", "isearch.accept": "done",
        "isearch.cancel": "close",
    }

    def _isearch_hints(self) -> list:
        """The isearch hint line, cached from the isearch keymap like
        :meth:`_hints`. An unbound action drops out of the line entirely rather
        than printing a label nothing triggers. A click presses the key, which
        the search bar answers. On a touch device each is a button with its
        icon, and a pair (prev/next) a button for each of its keys."""
        touch = hint_touch() is not None
        if self._isearch_cache is None or self._isearch_cache[0] != touch:
            parts = [note(_tr.label("hint.isearch.title"))]
            for first, second, label in self._ISEARCH_HINTS:
                actions = [a for a in (first, second) if a and self._isearch_key(a)]
                if not actions:
                    continue
                if touch and len(actions) == 2:
                    parts.append(split(*(HintKey(self._isearch_key(a),
                                                 icon=self._ISEARCH_ICONS.get(a, ""))
                                         for a in actions), label=_tr.label(label)))
                    continue
                parts.append(hint_key("/".join(self._isearch_key(a) for a in actions),
                                      _tr.label(label),
                                      icon=self._ISEARCH_ICONS.get(actions[0], "")))
            self._isearch_cache = (touch, parts)
        return self._isearch_cache[1]

    def _quick_hints(self) -> list:
        """The Orthodox type-ahead search's line: it owns only these keys, and
        every other one acts on the file list — which is what the line has to
        say."""
        walk_keys = [(a, k) for a in ("isearch.prev_match", "isearch.next_match")
                     if (k := self._isearch_key(a))]
        close = self._isearch_key("isearch.cancel")
        parts = [note(_tr.label("hint.isearch.title"))]
        if len(walk_keys) == 2 and hint_touch() is not None:
            parts.append(split(*(HintKey(k, icon=self._ISEARCH_ICONS[a]) for a, k in walk_keys),
                               label=_tr.label("hint.isearch.quick_prev_next")))
        elif walk_keys:
            parts.append(hint_key("/".join(k for _a, k in walk_keys),
                                  _tr.label("hint.isearch.quick_prev_next")))
        if close:
            parts.append(hint_key(close, _tr.label("hint.isearch.quick_close"), icon="close"))
        parts.append(note(_tr.label("hint.isearch.other_keys")))
        return parts

    def _parts(self) -> list:
        """What the bar says right now, as :class:`Hint` parts.

        A modal owns the keyboard while it is up, and names its own keys in its
        own hint row — so the bar goes quiet rather than listing the file list's
        keys, none of which would do anything (issue #271 follow-up). The search
        bar is the exception: it is a layer too, but it hands its keys to the bar
        to show, which is the point of a footer overlay.
        """
        alert_fn = getattr(self.app, "_alert_on_status", None)
        alert = alert_fn() if alert_fn is not None else None
        if alert is not None:
            # An error or warning, in its level's colour.
            return [note(alert, color=self.app._alert_color())]
        if (getattr(self.app, "_panel_attached", False) and not self.app._isearch_active
                and not self.app._keyboard_in_hand() and hint_touch() is None):
            # The control panel shows what to press; this line only says
            # where you are (the concept's thin, non-interactive status line).
            # With a physical keyboard attached the keys matter again, and
            # the line names them as on the desktop.
            return [note(self.app._where_text())]
        viewer = self._viewer_hints()
        if viewer is not None:
            # The status bar on the control panel's screen: a full-window
            # viewer on top hands it its hints; a key one presses goes to the
            # viewer (the top layer) through the panel.
            return [note(viewer)] if isinstance(viewer, str) else list(viewer)
        if self.app._isearch_active:
            if getattr(self.app, "_isearch_quick", False):
                return self._quick_hints()
            return self._isearch_hints()
        session = self._session_on_screen()
        if session is not None:
            # A session's screen draws this bar too (#1019): its keys, unless
            # a dialog over it owns the keyboard.
            top = self.app._screens.top_layer()
            if top is not session.view:
                return []
            return self.app._session_status_parts(session)
        if self.app.panel.has_layers:
            return []
        if getattr(self.app, "_activity_on", lambda: False)():
            # The log's own keys: buttons on a touch device; on the desktop the
            # keys are the window's, named in the help.
            return self._activity_hints() if hint_touch() is not None else []
        sequence = getattr(self.app, "key_sequence", None)
        if sequence is not None and sequence.pending:
            # Vim's showcmd: the keys of a sequence not finished yet (#587).
            return [note(f"{sequence.pending_text()} …"), hint_key("Esc", _tr.label("hint.filer.pending_cancel"))]
        selecting = getattr(self.app, "selecting", None)
        if selecting is not None and selecting(self.app.active_pane()):
            return self._selection_hints()
        if hint_touch() is not None:
            return self._touch_hints()
        return self._hints()

    def _text(self) -> str:
        """What the bar says right now, as plain text."""
        return hints_text(self._parts())

    def _modal_up(self) -> bool:
        """Whether a dialog (or a menu) is up over what the bar belongs to -
        not the search bar, which hands the bar its keys, nor a session's
        view, which is the screen itself."""
        if not self.app.panel.has_layers or self.app._isearch_active:
            return False
        session = self._session_on_screen()
        if session is not None:
            return self.app._screens.top_layer() is not session.view
        return True

    def _session_on_screen(self):
        """The session whose screen is on now, or None (the file manager)."""
        screens = getattr(self.app, "_screens", None)
        return screens.current.session if screens is not None else None

    def draw(self, ctx) -> None:
        # Left/right inset; the bottom padding is the extra row height reserved
        # by measure(), so the text stays at the top (y=0) of the taller slot.
        # On a touch device the bar is buttons, its text centred in it.
        pad_x, _ = _bar_pad(ctx)
        touch_h = touch_bar_height(ctx)
        # Along the screen's edges (a touch device: the bar is always the
        # lowest one) it keeps their room: its buttons above the bottom's,
        # its ends in from the sides (xefm.screen_edge).
        edge_l, _t, edge_r, _b = screen_edge.sides(ctx)
        bar_h = max(1.0, ctx.size_units[1] - screen_edge.inset(ctx)[1])
        ty = 0.0 if touch_h is None else max(0.0, (bar_h - 1.0) / 2.0)
        # Plus one whole cell on vector backends: the bar sits in the window's
        # bottom corners, which the OS rounds (16pt on macOS Tahoe) — deep
        # enough to shave the first/last glyph's ink at BAR_PAD_PX alone. A
        # terminal keeps the bare inset; the emulator owns its window corners.
        if ctx.vector_shapes:
            pad_x += 1.0
        avail = max(0.0, ctx.size_units[0] - 2 * pad_x - edge_l - edge_r)
        pad_x += edge_l
        # What the file clipboard carries leads the bar (#577), in every state
        # the bar has — a search included, since "search for the destination,
        # then paste" is how it is used.
        x = pad_x
        carried = self.app.clipboard.status()
        self._clip_hit = None
        if carried:
            carried = elide(carried, avail, where="end", measure=ctx.measure_text)
            carried_style = Style(fg=ctx.theme.accent, attr=TextAttribute.BOLD)
            ctx.draw_text(x, ty, carried, carried_style)
            # A click on it shows what is held (#577 hand check).
            carried_w = ctx.measure_text(carried, carried_style)
            self._clip_hit = (x, x + carried_w)
            _hover_part(ctx, x, carried, carried_style, y=ty)
            # Measured in its own bold style: bold is wider on a proportional
            # font, and measuring it plain ate the gap before the hints.
            used = carried_w + ctx.measure_text("  ")
            x += used
            avail = max(0.0, avail - used)
        # Background tasks (#567) take the right end, ahead of the hints: the
        # hints are always the same, a task's progress is news.
        # On a touch device the keyboard button takes the very right end.
        # Not while a dialog is up: it takes every tap, and draws its own.
        kb = keyboard_width(avail) if touch_h is not None and not self._modal_up() else 0.0
        self.__dict__["_touch_keyboard"] = None
        if kb:
            draw_touch_keyboard(ctx, self, x + avail - kb, 0.0, kb, bar_h,
                                base=getattr(ctx, "background", None))
            avail = max(0.0, avail - kb - 0.6)
        parts = self.app._task_parts()
        if parts:
            jw = self._draw_tasks(ctx, parts, x, avail, y=ty)
            avail = max(0.0, avail - jw - 2.0)
        else:
            self._tasks_hit = None
            self._attention_text = None
        # Each part runs what it says when clicked (#589): the bar is
        # generated from the live keymap, so the targets follow the user's
        # bindings. A session's screen lays its own parts out the same way
        # (#1019 hand check), and the viewers and dialogs draw theirs with the
        # same draw_hints.
        if touch_h is not None:
            self._hits = []
            draw_touch_bar(ctx, self, x, 0.0, avail, bar_h, self._parts(),
                           base=getattr(ctx, "background", None), keyboard=False)
            return
        self._hits = draw_hints(ctx, x, 0.0, self._parts(), avail=avail,
                                muted=Style(fg=ctx.theme.muted_text),
                                base=getattr(ctx, "background", None))

    #: The glyph in front of a task part that is not running; a running one
    #: gets the spinner instead.
    _JOB_MARKS = {"attention": "⚠", "done": "✓", "failed": "⚠"}
    _JOB_GAP = "  "
    #: A task waiting on an answer is easy to miss as one more accent-colored
    #: word in the bar (#887 hand check), so its part is drawn highlighted —
    #: the bar's colors swapped — and blinks for the first few seconds. One
    #: blink a second (half on, half off): slow enough not to be the flashing
    #: that troubles people sensitive to it. Then it holds still, so a task
    #: left waiting for an hour does not repaint the window for an hour.
    _ATTENTION_BLINK_S = 10.0
    _ATTENTION_PERIOD_S = 1.0

    def _attention_lit(self) -> bool:
        """Whether the waiting task's part is highlighted right now: in the
        "on" half of each blink, and for good once the blinking is over."""
        elapsed = time.monotonic() - self._attention_since
        if elapsed >= self._ATTENTION_BLINK_S:
            return True
        return (elapsed % self._ATTENTION_PERIOD_S) < self._ATTENTION_PERIOD_S / 2

    def _watch_attention(self, parts) -> None:
        """Note when a task starts waiting on an answer, and blink its part:
        a tick repaints at each flip until the blinking is over."""
        text = next((t for kind, t in parts if kind == "attention"), None)
        if text != self._attention_text:
            self._attention_text = text
            self._attention_since = time.monotonic()
        if text is None or self._attention_ticking:
            return
        if time.monotonic() - self._attention_since >= self._ATTENTION_BLINK_S:
            return
        panel = self.app.panel
        lit = [self._attention_lit()]

        def tick() -> bool:
            if self._attention_text is None:
                self._attention_ticking = False
                return False
            done = time.monotonic() - self._attention_since >= self._ATTENTION_BLINK_S
            now = self._attention_lit()
            if now != lit[0] or done:
                lit[0] = now
                panel.render()
            if done:
                self._attention_ticking = False
                return False
            return True

        # A backend that cannot tick gets the still highlight at once.
        self._attention_ticking = bool(panel.request_animation_ticks(tick))
        if not self._attention_ticking:
            self._attention_since -= self._ATTENTION_BLINK_S

    def _draw_tasks(self, ctx, parts, x: float, avail: float, y: float = 0.0) -> float:
        """Draw the task segment flush right in what is left of the bar and
        return its width: each part's mark — the spinner for a running one —
        then its text. The text gives way, elided at its end, before the
        marks do. A click anywhere on it opens the tasks list."""
        style = Style(fg=ctx.theme.accent, attr=TextAttribute.BOLD)
        self._watch_attention(parts)
        # The highlight: the bar's background as the ink, on the text color.
        bar_bg = ctx.theme.surface_bg("status") or ctx.theme.accent
        lit = Style(fg=bar_bg, bg=ctx.theme.text, attr=TextAttribute.BOLD)
        mark_w = ctx.measure_text("⠋")
        gap_w = ctx.measure_text(self._JOB_GAP, style)
        fixed = len(parts) * (mark_w + 1.0) + gap_w * (len(parts) - 1)
        text = self._JOB_GAP.join(t for _kind, t in parts)
        room = max(0.0, avail - fixed)
        if ctx.measure_text(text, style) > room:
            # Elide the joined texts as one run, then hand each part its share.
            text = elide(text, room, where="end", measure=ctx.measure_text)
        texts = text.split(self._JOB_GAP)
        texts += [""] * (len(parts) - len(texts))
        width = fixed + sum(ctx.measure_text(t, style) for t in texts)
        jx = x + avail - width
        cx = jx
        for i, ((kind, _t), shown) in enumerate(zip(parts, texts)):
            if i:
                cx += gap_w
            part_style = style
            if kind == "attention" and self._attention_lit():
                part_style = lit
            if part_style is lit:
                # One fill under the mark, the gap and the text: drawn as text
                # runs, the gap was only as wide as a space, which on a
                # proportional font falls short of the cell the mark is given
                # and left a sliver of bar between the two (#887 hand check).
                ctx.fill_rect(cx, y, mark_w + 1.0 + ctx.measure_text(shown, lit),
                              1.0, lit, opacity=1.0)
            if kind == "busy":
                ctx.draw_child(self._busy, cx, y, mark_w, 1.0)
            elif part_style is lit:
                ctx.draw_text(cx, y, self._JOB_MARKS[kind], lit)
            else:
                ctx.draw_text(cx, y, self._JOB_MARKS.get(kind, "•"), style)
            cx += mark_w + 1.0
            ctx.draw_text(cx, y, shown, part_style)
            cx += ctx.measure_text(shown, part_style)
        # A click on it opens the tasks list (#599 hand check).
        self._tasks_hit = (jx, jx + width)
        return width

    def handle_event(self, event) -> bool:
        if self.app.panel.has_layers and not self._hosted_elsewhere_and_live():
            return False
        return self.pointer(event)

    def _viewer_hints(self):
        """With the bar on the control panel's screen (two screens), the hints
        the full-window viewer on top kept for it (``draw_status_bar``), or
        None."""
        if not getattr(self.app, "_chrome_elsewhere", False) or not self.app.panel.has_layers:
            return None
        top = self.app.panel.top_layer()
        return getattr(top, "__dict__", {}).get("_footer_hints")

    def _hosted_elsewhere_and_live(self) -> bool:
        """On the control panel's screen, the bar takes taps over a session's
        screen and a viewer as well - not under a dialog, which owns them."""
        if not getattr(self.app, "_chrome_elsewhere", False):
            return False
        return not self._modal_up() or self._viewer_hints() is not None

    def pointer(self, event) -> bool:
        """A pointer event on the bar, in its own units - from its layout
        slot, or from a session's screen, which draws this bar too (#1019).
        On a touch device the touch bar takes it first (a swipe, a button,
        the keyboard button)."""
        target = touch_bar_event(self, event)
        if target is not None:
            if target is not True:
                # A swipe repaints itself as it goes (HintStrip).
                run_target(target, self.app.panel.dispatch_event)
                self.app.panel.render()
            return True
        if event.type is not EventType.MOUSE_CLICK or event.button not in (None, "left"):
            return False
        return self.click_at(event.x or 0.0)

    def click_at(self, x: float) -> bool:
        """A click at ``x`` on the bar - from its own layout slot, or from a
        session's screen, which draws this bar too (#1019)."""
        clip = getattr(self, "_clip_hit", None)
        if clip is not None and clip[0] <= x < clip[1]:
            self.app.clipboard_show()
            return True
        tasks = getattr(self, "_tasks_hit", None)
        if tasks is not None and tasks[0] <= x < tasks[1]:
            self.app._task_part_clicked()
            return True
        for hit in self._hits:
            if hit.x0 <= x < hit.x1:
                # A key is pressed where keys go: the file list, the search
                # bar, the session's screen.
                run_target(hit.target, self.app.panel.dispatch_event)
                self.app.panel.render()
                return True
        return False

    def measure(self, ctx, axis, available) -> SizeRequest:
        # Reserve a strip of bottom padding below the hints (vector backends);
        # placed with size="content" so this height wins. See _bar_height.
        # A touch device's bar is taller: buttons for a finger.
        if axis != "y":
            return SizeRequest()
        touch_h = touch_bar_height(ctx)
        if touch_h is not None:
            touch_h += screen_edge.room(self.app.backend)[1]   # the screen's bottom
            return SizeRequest(min=touch_h, preferred=touch_h, max=touch_h)
        return _bar_height(ctx)


def _focus_down(node, target) -> bool:
    """Set focus along the path from ``node`` (the Panel, a container) to
    ``target``, through the focusable children each container lists; False
    when ``target`` is not under ``node``."""
    if node is target:
        return True
    for child in getattr(node, "focus_children", lambda: [])():
        if _focus_down(child, target):
            setter = getattr(node, "set_focused", None)
            if setter is not None:
                setter(child)
            return True
    return False


#: The main window's content slot: the page surface, dropped where a
#: wallpaper shows through (``_apply_main_layout``).
_CONTENT_HINTS = {"surface": "content", "reveal_mode": "transparent"}


class _EdgeLogView(LogView):
    """The log, which on the Activity screen fills the window side to side:
    on a touch device it keeps the screen edge's room (xefm.screen_edge) as
    well as its inset."""

    def draw(self, ctx) -> None:
        self.padding_px = BAR_PAD_PX + screen_edge.inset(ctx)[1] * ctx.base_size[1]
        super().draw(ctx)


class _StreamToLog:
    """A ``sys.stdout`` / ``sys.stderr`` stand-in that funnels writes into the
    log pane, mirroring the terminal build's stdout/stderr capture so real-world
    output — a stray ``print``, a library warning, an uncaught traceback — stays
    visible even when there is no terminal behind the GUI. XeFM's own loggers do
    not come this way: they reach the same queue through the log sink (see
    ``_enqueue_log``), already formatted.

    Writes are line-buffered (a ``print`` that emits its text and its newline as
    two writes becomes one log line) and complete lines are handed to a
    thread-safe queue rather than the ``LogView`` directly: output can originate
    on worker threads (async listings, file ops, archives) that must never touch
    the widget. The UI thread drains the queue on its monitoring pump."""

    def __init__(self, source: str, sink: "queue.Queue", on_write=None):
        self.source = source  # "STDOUT" or "STDERR"
        self._sink = sink
        self._on_write = on_write  # wakes the UI thread to drain (event-driven mode)
        self._buffer = ""
        self._lock = threading.Lock()

    def write(self, text: str) -> int:
        wrote_line = False
        with self._lock:
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                self._sink.put((self.source, line))
                wrote_line = True
        # Wake outside the lock: a worker thread posted a line; the UI thread must
        # drain it. No-op when nothing is draining the queue on a timer already.
        if wrote_line and self._on_write is not None:
            self._on_write()
        return len(text)

    def drain_partial(self) -> None:
        """Emit any buffered text not yet terminated by a newline. Called on
        restore so a trailing partial line is not silently dropped."""
        with self._lock:
            if self._buffer:
                self._sink.put((self.source, self._buffer))
                self._buffer = ""

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


class _ExtractionPool:
    """Extraction workers that outlive any one archive of a batch.

    Workers used to be started and joined per archive, and that boundary cost
    the tail of every one of them: the last members' closes ran with the other
    workers already idle, and the next archive could not begin reading until
    they finished. Where the destination defers a file's transfer to its close,
    that tail is the expensive part of the archive.

    Here the workers are started once and *park* between archives. The batch's
    own thread keeps everything it had — the password gate, the title, one
    archive read at a time — because it still publishes one archive and waits.
    What it waits for is that archive's **reading**: it moves on to open and
    decompress the next while the previous one's files are still landing.

    Concurrency stays at ``workers`` throughout, which is the point of the
    setting — it says how many writes the destination will take, and a boundary
    that briefly doubled it would be a worse bargain than the one it removed.

    A member that fails takes its archive out of the batch and no more:
    ``_retire`` ends that archive early, the error is kept against its key, and
    the workers go on to the next archive. Cancellation is the batch's, so it
    stops everything. Both are reported by :meth:`close`, because neither is
    known while the archive that caused it is still being read.

    ``close_gate`` is the same :class:`~xefm.file_operations.CloseGate` a copy
    uses, and for the same reason: a member's close is a transfer the
    destination may not want two of. Its own documentation says why."""

    def __init__(self, workers: int, *, task=None, prog=None, log=None,
                 close_gate=None):
        self._task = task
        self._prog = prog
        self._log = log
        self._close_gate = close_gate or CloseGate()
        self._cond = threading.Condition()
        self._job = None           # (key, pass, root, archive path, dest dir)
        self._exhausted = True     # nothing published yet
        self._closed = False
        self._cancelled = None     # the Cancelled that ended the batch
        self._results: dict = {}   # key -> [members written, first error]
        self._threads = [
            threading.Thread(target=self._work, name="xefm-extract", daemon=True)
            for _ in range(max(1, workers))]
        for thread in self._threads:
            thread.start()

    # --- the batch thread's side ---------------------------------------------

    def run_archive(self, key, pass_, root, archive_path, dest_dir) -> None:
        """Hand this archive to the workers and return once it has been *read*
        to the end — or abandoned. Its files may still be landing."""
        with self._cond:
            self._results.setdefault(key, [0, None])
            self._job = (key, pass_, root, archive_path, dest_dir)
            self._exhausted = False
            self._cond.notify_all()
            while not self._exhausted and self._cancelled is None:
                self._cond.wait()
            self._job = None
            cancelled = self._cancelled
        if cancelled is not None:
            raise cancelled

    def close(self) -> dict:
        """Stop the workers once their outstanding files have landed, and report
        ``{key: (members written, first error)}`` — the tally no archive could
        give while it was still being read."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        for thread in self._threads:
            thread.join()
        return {key: tuple(value) for key, value in self._results.items()}

    # --- a worker's side ------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._cond:
                while self._job is None or self._exhausted:
                    if self._closed or self._cancelled is not None:
                        return
                    self._cond.wait()
                job = self._job
            self._one_member(job)

    def _one_member(self, job) -> None:
        """Claim one member and carry it to a closed file — the whole of its
        life on this thread, which is what keeps its handle's lifetime local and
        lets an error be raised where the member is still known."""
        key, pass_, root, archive_path, dest_dir = job
        name = archive_path.name if archive_path is not None else ""
        pending = None
        slot = -1
        entry = None
        try:
            with pass_.claim_next() as member:
                if member is None:
                    self._retire(job)
                    return
                if self._task is not None:
                    self._task.checkpoint()
                entry = member.entry
                written = 0
                if self._prog is not None:
                    slot = self._prog.file_begin(
                        XeFMApp._member_label(name, entry.internal_path),
                        0 if entry.is_dir else entry.size)

                def on_bytes(count: int) -> None:
                    nonlocal written
                    written += count
                    self._prog.file_bytes(slot, written)

                pending = member.write_to(
                    root, on_bytes if self._prog is not None else None)
            # The claim is released; the rest is this member's alone.
            if pending is not None:
                if self._prog is not None:
                    # Where the destination defers a file's transfer to its
                    # close, everything below this line is that transfer — and
                    # the row would otherwise hold at its total, showing none of
                    # it. Marked before any queueing below, so the row accounts
                    # for the whole wait rather than only its own turn.
                    self._prog.file_closing(slot)
                with self._close_gate.closing():
                    pending.finish()
                pending = None
            if self._prog is not None:
                self._prog.file_end(slot)
            if self._log is not None and not entry.is_dir:
                self._log(XeFMApp._extracted_line(entry.internal_path,
                                                  archive_path, dest_dir))
            with self._cond:
                self._results[key][0] += 1
        except Cancelled as exc:
            with self._cond:
                if self._cancelled is None:
                    self._cancelled = exc
                self._cond.notify_all()
        except BaseException as exc:  # noqa: BLE001 — reported by close()
            with self._cond:
                if self._results[key][1] is None:
                    self._results[key][1] = exc
            self._retire(job)  # this archive is over; the batch is not
        finally:
            if pending is not None:
                pending.discard()

    def _retire(self, job) -> None:
        """This archive has no more members to give — read to the end, or ended
        early by a failure. Releases the batch thread to publish the next one."""
        with self._cond:
            if self._job is job:
                self._exhausted = True
                self._cond.notify_all()


class _StepBehindLog:
    """Logs one unit of work at a time, always one behind.

    ``zipfile.extractall``, ``tarfile.add`` and libarchive's writer drive their
    own member loop and hand out a seam only at the *start* of a member. A line
    written there would call a member done before it was — and would call the
    one that then failed done when it wasn't. Holding each line until the next
    member begins, and flushing whatever is left when the run finishes, makes
    every line mean what it says: what it names has landed. A run that dies
    mid-member never flushes that member's line, which is the right silence.

    Where a seam does exist after the member — the zip create loop, and the
    extraction workers, which own their member from claim to closed file — the
    line is written directly and this is not needed."""

    __slots__ = ("_log", "_pending")

    def __init__(self, log):
        self._log = log
        self._pending = None

    def announce(self, message: str) -> None:
        """The previous member landed; this one is starting."""
        self.flush()
        self._pending = message

    def flush(self) -> None:
        """The run ended cleanly — the member still held did land after all."""
        pending, self._pending = self._pending, None
        if pending is not None and self._log is not None:
            self._log(pending)



def _search_rules(show_hidden: bool, recursive: bool):
    """``(shows, descend)`` for a search walk: ``shows(entry, attrs)`` says
    whether the search looks at an entry at all (not a hidden one, unless the
    pane is showing them), ``descend`` whether the walk goes into it — every
    directory the search looks at, unless it searches this directory alone."""
    def shows(entry, attrs) -> bool:
        return show_hidden or not is_hidden(entry.name, attrs)

    def descend(entry, attrs) -> bool:
        return recursive and attrs["is_dir"] and shows(entry, attrs)

    return shows, descend

def _real_entry(entry):
    """The file an entry stands for, where that is not the entry itself: a
    ``.xft`` tree's entries are references (#573), and anything that leaves
    XeFM — the OS's open and reveal, an editor, a copied path — needs the real
    file, not the ``xft://`` address (#612). None for a reference that
    points nowhere."""
    if entry is not None and xft.is_xft_path(entry):
        return entry.target()
    return entry


def _tag_dot(color: int) -> tuple:
    """A tag's dot as a dialog run or mark (#792): in its Finder color, or the
    muted ink for none — as the file list draws it."""
    return (layouts.TAG_DOT, tags.RGB.get(tags.COLORS.get(color)))


#: Listing generations, unique across every pane and tab. A result names the
#: side it was listed for and the generation it was started under; with tabs, a
#: side's pane can be a different dict by the time it lands, and per-pane
#: counters could hand that dict a number matching the stale result (#563).
_LOAD_GENS = itertools.count(1)


def _flat_files(root, cancel, show_hidden: bool):
    """Yield ``(entry, attrs)`` for every file below ``root`` — flat view's
    walk. A hidden entry is skipped unless the pane shows them, and is not
    descended either; a symbolic link to a directory is neither listed nor
    descended, so a link pointing back up the tree cannot loop."""
    def shows(entry, attrs) -> bool:
        return show_hidden or not is_hidden(entry.name, attrs)

    def descend(entry, attrs) -> bool:
        return attrs["is_dir"] and not attrs["is_link"] and shows(entry, attrs)

    for entry, attrs in tree_walk.walk(root, cancel, descend):
        if not attrs["is_dir"] and shows(entry, attrs):
            yield entry, attrs



def _has_os_file_manager() -> bool:
    """Whether there is a system file manager to reveal a file in: Finder,
    Explorer, or a Linux desktop's (through xdg-open). Android has none an
    app can point at a file."""
    if sys.platform == "android":
        return False
    return platform.system() in ("Darwin", "Windows") or shutil.which("xdg-open") is not None


def _has_network_mount() -> bool:
    """Whether Go > Connect to Server can mount a share here - the cheap
    platform test, not :mod:`xefm.netmount`'s (which loads a framework)."""
    return platform.system() in ("Darwin", "Windows")

class XeFMApp:
    """Controller: owns pane state and maps key actions onto it."""

    #: Default until ``__init__`` resolves it from the backend's capabilities.
    #: False means "drain queues via the polling tick" — also the right behavior
    #: for a partially constructed app (unit tests that drive listings manually).
    _event_driven = False
    #: The font size adjusted from View > Font Size for this run, or None to
    #: use ``FONT_SIZE``. Never saved: a launch starts from config.py.
    _font_size_override: int | None = None

    def __init__(self, backend, left_dir: str, right_dir: str, *,
                 left_provided: bool = True, right_provided: bool = True,
                 state_manager=None):
        self.backend = backend
        # counts() per pane: the listing it was computed from, and the answer.
        self._counts_memo: dict[int, tuple] = {}
        # Load via ConfigManager (the shared singleton): this creates
        # ~/.xefm/config.py from the template on first run and reads the user's
        # config, filling any missing fields from the template. Instantiating
        # _config.Config() directly (as the port did) skipped both — the file was
        # never created and the user's settings were ignored.
        self.config = get_config()
        # Compiled background shaders live with the rest of XeFM's data, in
        # ~/.xefm/shader-cache, set before any theme sets a background. Only the
        # Windows (Direct3D) backend compiles slowly enough to keep them.
        _set_shader_cache_dir(config_manager.config_dir / "shader-cache")
        # Before anything is measured: the characters WIDE_CHARS names count as
        # two columns from the first layout on (#611).
        apply_wide_chars(self.config)
        # The UI language (#882), before the first menu or label is built.
        _i18n.set_language(getattr(self.config, "LANGUAGE", _i18n.AUTO))
        self.keys = KeyBindings(self.config.KEY_BINDINGS)
        # Central registry of running background tasks (file ops today; the seam
        # for future queued / non-modal tasks + a task-management UI).
        #: Agents' questions waiting on an answer: {"view", "box" (the dialog),
        #: "buttons", "text", "tool"}; the control panel answers them too.
        self.pending_approvals: list = []
        self.tasks = TaskManager()
        self.tasks.listeners.append(self._on_task_event)
        self._work_tokens: dict = {}
        # Shared copy/move/delete engine (confirm dialogs + threaded progress),
        # used by both this view and the directory diff viewer; submits through
        # the shared task manager.
        self._fileops = FileOperationService(self.config, self.tasks)
        # Persistent cross-session state (window layout, pane dirs, cursor
        # positions, recent dirs). Injectable so tests can supply a temp-db
        # manager instead of touching ~/.xefm/state.db.
        self.state_manager = state_manager if state_manager is not None else get_state_manager()
        # The touch bars' recent slots (#1155): what was reached through a
        # menu or the palette, kept between runs.
        from xefm.touch_recent import RecentSlots
        self.touch_recent = RecentSlots(self.state_manager)
        #: Action -> the label of the menu item that runs it, for a recent
        #: slot's button (filled as the menus are built).
        self._reached_labels: dict[str, str] = {}
        # The keymap preset (Tools > Advanced > Keymap, or KEY_PRESET in config.py) is
        # written into KEY_BINDINGS itself, so every surface reads one table.
        self._apply_keymap_preset()
        self._left_provided = left_provided
        self._right_provided = right_provided
        self.flm = FileListManager(self.config)
        self.pm = PaneManager(self.config, self._resolve_dir(left_dir),
                              self._resolve_dir(right_dir),
                              state_manager=self.state_manager,
                              file_list_manager=self.flm)
        # Restore saved window layout and pane paths/sort/filter *before* the
        # splitters are built (they read ``pm.left_pane_ratio`` /
        # ``_panes_fraction``) and before anything lists a directory — the
        # listing reads the restored path, sort and filter.
        self._restore_layout_and_paths()
        # The first listings are NOT started here: like every other listing they
        # run on a worker thread, and that needs the panel, the result queue and
        # the pump — none of which exist yet. See ``_start_initial_listings``,
        # kicked at the end of __init__.
        #: Recent-directory history for the History picker — a bounded, in-order
        #: list of visited paths, recorded on every directory change (see
        #: ``_record_history_path``) and persisted across restarts (#220).
        self._seed_history()

        #: Pane footers by name, so ``enter_isearch`` can read the active footer's
        #: captured rect and position the isearch overlay exactly on it.
        self._footers: dict[str, PaneFooter] = {}
        self._headers: dict[str, PaneHeader] = {}
        #: TTL cache for the footer's disk-usage readout, keyed by directory
        #: string → ``(monotonic_timestamp, (free, total) | None)``. See
        #: ``disk_free_total`` and ``DISK_USAGE_TTL``.
        self._disk_usage_cache: dict[str, tuple[float, tuple[int, int] | None]] = {}
        #: Incremental-search state. The prompt is an overlay layer pinned to the
        #: pane footer (``ISearchBar``); the list above stays visible and its
        #: cursor keeps moving as you type. ``_isearch_origin`` is the pre-search
        #: cursor (restored on cancel); ``_isearch_matches`` caches the current
        #: hit indices for Up/Down navigation; ``_isearch_active`` only drives the
        #: bottom status-bar hint line.
        self._isearch_quick = False
        self._isearch_active = False
        self._isearch_origin = 0
        self._isearch_matches: list[int] = []
        #: The last pattern the search bar closed on, for search_next/_prev.
        self._last_isearch_pattern = ""
        #: Whether the pane being searched holds a name Migemo could match at
        #: all (any non-ASCII one), captured when the bar opens.
        self._isearch_migemo = True
        self._isearch_bar: "ISearchBar | None" = None

        #: The pane a native file-drag started from — set by ``_start_drag`` and
        #: cleared once the session ends in ``_on_drag_complete``. Lets a drop
        #: routed back to the *same* pane be recognised as a released-in-place
        #: gesture and cancelled silently rather than treated as a copy (#230).
        self._drag_source_pane: "str | None" = None
        #: Set by ``_on_drop`` when that drag was released in place on its source
        #: pane, so ``_on_drag_complete`` (which the OS still ends as ``copy``)
        #: suppresses its "Dragged … out" log for the cancelled no-op (#230).
        self._drag_cancelled_in_place = False

        self.panel = Panel(backend)
        # The window's edges are its screen's on a touch device; its top lies
        # under Android's status bar already (xefm.screen_edge).
        screen_edge.register(self.panel, lambda: panel_size(self.panel), top=False)
        # Bindings of more than one key ('g g', #587) in the file list: the keys
        # pressed so far, shown in the status bar until the sequence ends.
        self.key_sequence = key_sequence.KeySequencer(
            lambda: self.keys, _ctx.FILER,
            timeout=lambda: getattr(self.config, "KEY_SEQUENCE_TIMEOUT",
                                    key_sequence.DEFAULT_TIMEOUT),
            call_later=self.panel.call_later,
            on_timeout=self._sequence_timed_out,
            on_change=self.panel.render)
        #: True while the quit confirm is up, so a second request (the close
        #: button pressed again) does not stack a second one.
        self._quit_confirming = False
        #: True once _quit has started, so a second request does not repeat it.
        self._quitting = False
        # The platform's own ways to quit -- the macOS application menu's Quit
        # and the Dock's, the window's close button -- go through the quit action
        # like the keymap's quit key: asked, background tasks stopped, state saved.
        # The menu's Quit item shows, and answers to, the keymap's key for it.
        self.panel.set_quit_handler(self._on_quit_request, self._quit_shortcut())
        # Android ends a backgrounded app without a quit request, so save as
        # it goes to the background too.
        self.panel.set_background_handler(self._on_background)
        # The file clipboard (#577): XeFM's own, with the OS one as a bridge
        # where the backend has it (macOS / Windows desktop).
        self.clipboard = FileClipboard(self.panel)
        # Where to learn which image formats this backend draws from a path —
        # ImageIO's list on macOS, the installed WIC codecs on Windows, Pillow's
        # registry in a terminal. It decides both which files the image viewer
        # offers to open and which of them XeFM has to decode itself, and it is a
        # fact about the machine, so it is read from the backend rather than
        # assumed. Handed over *uncalled*: the backend is asked at the first
        # question anyone has, not while it is still starting up.
        image_decoders.set_native_suffixes(self.panel.image_formats)
        # Guarantee text legibility across every theme: each run is lifted to a
        # readability floor against its own background at draw time (floor-only,
        # so designed colors that already read are untouched). This is what keeps
        # directory names, the log, dialogs, and the diff views readable on the
        # light themes and the low-contrast accents without per-widget tuning.
        self.panel.auto_ink = True
        # The selectable theme list — built-ins plus any the user registered in
        # config.THEMES — held on the instance so the picker (View ▸ Theme) and the
        # T cycle switch among all of them at run time. Resolved before the menu
        # (which lists them) and the widgets (which read the active theme) are
        # built. Restore the theme the user last switched to (persisted by
        # ``_apply_theme``); default to the first theme (Dark+) on a fresh profile
        # or if that theme no longer exists.
        self.themes = _build_theme_list(self.config)
        # Motion preference, before any theme is applied: a reduced-motion launch
        # must never play the opening beat even once, and the background the theme
        # is about to set has to come up already stopped rather than animate and
        # then coast down.
        self.panel.set_reduced_motion(bool(getattr(self.config, "REDUCED_MOTION", False)))
        start = self.state_manager.get_state("theme")
        self._theme_index = next(
            (i for i, (name, _t) in enumerate(self.themes) if name == start), 0)
        self.panel.theme = self.themes[self._theme_index][1]
        # Apply the restored theme's recommended post effect at launch too (the
        # backend stores it and re-attaches it once its window opens).
        self._apply_post_effect(self.themes[self._theme_index][1])
        self._apply_background(self.themes[self._theme_index][1])
        self._apply_foreground(self.themes[self._theme_index][1])
        self._apply_scene_budget(self.themes[self._theme_index][1])
        self._apply_surface_opacity(self.themes[self._theme_index][1])
        self._apply_appearance(self.themes[self._theme_index][1])
        self.left_view = FilePane(
            self.pm.left_pane,
            config=self.config,
            on_click=lambda i, mods=frozenset(), clicks=1: self._on_click("left", i, mods, clicks),
            on_context=lambda i, x, y: self._show_context_menu("left", i, x, y),
            on_drag=lambda i, ev: self._start_drag("left", i, ev),
            on_drop=lambda i, paths, op=None: self._on_drop("left", i, paths, op),
            on_middle=lambda i: self._on_middle_click("left", i),
            on_drop_query=lambda i, paths, op: self._drop_effect("left", i, paths, op),
            on_nav=lambda step: self._on_nav_button("left", step),
            empty_notice=self._storage_notice,
        )
        self.right_view = FilePane(
            self.pm.right_pane,
            config=self.config,
            on_click=lambda i, mods=frozenset(), clicks=1: self._on_click("right", i, mods, clicks),
            on_context=lambda i, x, y: self._show_context_menu("right", i, x, y),
            on_drag=lambda i, ev: self._start_drag("right", i, ev),
            on_drop=lambda i, paths, op=None: self._on_drop("right", i, paths, op),
            on_middle=lambda i: self._on_middle_click("right", i),
            on_drop_query=lambda i, paths, op: self._drop_effect("right", i, paths, op),
            on_nav=lambda step: self._on_nav_button("right", step),
            empty_notice=self._storage_notice,
        )
        # Attribute values (#633) — tags, a layout's extra columns — are
        # computed on workers, which flag a repaint through the pump when they
        # land.
        self._attrs_dirty = False
        attributes.on_ready = self._on_attrs_ready
        # The app-wide actions a viewer or the terminal runs on our behalf - by
        # its keys and from the palette over it (#900).
        surface_actions.set_runner(self._run_app_action, self._app_action_available)
        # Same chrome inset as the bars: the log's surface fills its slot, its
        # text breathes in from the frame (BAR_PAD_PX on GUI, flush on the grid).
        self.log = _EdgeLogView(max_lines=2000, auto_scroll=True, wrap=True, padding_px=BAR_PAD_PX)
        self.status = StatusBar(self)
        # One Menu model drives the OS-native menu bar on macOS (an NSMenu) and an
        # in-window strip in the terminal — the Panel resolves which, so we never branch.
        # Empty until _rebuild_keymap() below, once config.py's actions are
        # registered: a menu built here was thrown away unseen (#1058).
        self.menu_bar = MenuBar(Menu())
        # The window's tab strip (#1019): the file manager and every session,
        # under the menu bar while there is a session - here, and drawn at the
        # same place by each session's screen (SessionFrame).
        from xefm.screen_strip import ScreenStrip
        self.window_tabs = ScreenStrip(self._window_tabs, on_event=self._tab_event,
                                       pinned=lambda: self._screens.pinned())
        # The Activity screen (LOG_PLACEMENT): the tasks over the log, on a tab
        # of its own pinned beside the file manager's.
        from xefm.activity_view import ActivitySurface, TaskRows
        self.activity_tasks = TaskRows(self)
        self._activity_surface = ActivitySurface(self)
        #: Errors and warnings logged since the Activity screen was last on.
        self.activity_unread = 0
        self.activity_unread_level = None
        self._sync_active()

        # Two draggable splitters: the file panes side-by-side (vertical handle),
        # and the panes-over-log split (horizontal handle). The status bar stays
        # a fixed bottom row outside the splitters.
        self.pane_splitter = Splitter(
            self._pane_column("left", self.left_view),
            self._pane_column("right", self.right_view),
            orientation="horizontal",
            fraction=self.pm.left_pane_ratio,
            min_first=10, min_second=10,
        )
        self.content_splitter = Splitter(
            self.pane_splitter, self.log,
            orientation="vertical",
            fraction=self._panes_fraction,
            min_first=5, min_second=2,
            # No handle row on the grid: the pane footer already sits directly
            # above the log and serves as the divider, so a separate handle cell
            # would waste a row. Still draggable via the grab margin; the vector
            # backend keeps its hairline.
            flat=True,
            # The footer IS the visible divider, so make its whole height (the
            # 1-base-unit ``Item(footer, size=1)`` slot in ``_pane_column``)
            # grabbable — not just the hairline at its bottom edge. Without this
            # the vector backend's grab margin is a few pixels and the footer
            # reads as draggable but mostly isn't. Only the first (upper) side is
            # widened; the log below keeps the default margin.
            grab_first=1.0,
        )
        self._chrome_elsewhere = False
        self._panel_attached = False
        self._keyboard_button = None
        self._sync_touch_bars()
        self._stacked = False
        self._arrange_panes()
        self._apply_main_layout()
        # (the theme + picker list were resolved above, before the menu / widgets)
        self.log_info(_tr.message("log.init.xefm", path=self.pm.left_pane['path']))
        # Scans run on without XeFM (#571): say what finished while it was
        # closed, and watch what is still running as a task again (#1155).
        self._refresh_scans()
        unseen = [j for j, st, _t in self._scan_rows
                  if st in similar_scan.FINISHED and not j.seen]
        running = [j for j, st, _t in self._scan_rows if st not in similar_scan.FINISHED]
        if unseen or running:
            parts = []
            if unseen:
                parts.append(f"{len(unseen)} finished while XeFM was closed")
            if running:
                parts.append(f"{len(running)} still running")
            self.log_info(_tr.message("log.init.similar_file_scans_shows_them", join=', '.join(parts), keys_label=self._similar_scans_hint()))

        # Filesystem monitoring: observer threads post pane names to
        # ``reload_queue``; the main thread drains it via an animation tick (and
        # opportunistically on every event). ``_sync_monitored_dirs`` re-points
        # the watchers whenever a pane navigates, so navigation code stays
        # unaware of monitoring. Auto-disables cleanly if watchdog is missing.
        self.reload_queue: queue.Queue = queue.Queue()
        # Completed async directory listings (remote panes list off the UI
        # thread; see ``_list_pane``): worker threads post
        # ``(pane_name, gen, result, on_ready)`` here and the main thread drains
        # it on the same tick as ``reload_queue``.
        self._result_queue: queue.Queue = queue.Queue()
        self.file_monitor = FileMonitorManager(self.config, self)
        # File operations silence the watchers on the directories they mutate
        # for their duration (issue #243); the monitor doesn't exist yet where
        # ``_fileops`` is built, so it is attached here.
        self._fileops.monitor = self.file_monitor
        self._monitored: dict[str, object] = {"left": None, "right": None}
        self._sync_monitored_dirs()
        # A pane inside an archive owns it: the archive stays open while the
        # pane is there and closes soon after it leaves (issue #516).
        get_archive_cache().add_pin_source(self._archive_pins)

        # Idle-CPU strategy. When the backend can accept work from other threads
        # (native run loop → ``dispatches_to_main_thread``), go fully event-driven:
        # each producer (fs watcher, listing worker, stdout/stderr streams) wakes
        # the UI thread to drain, so there is NO idle polling timer at all. A burst
        # of producer signals coalesces into at most one pending main-thread hop
        # (``_wake_lock``/``_wake_pending``). On a poll-loop backend (the TUI) that
        # can't dispatch, fall back to the animation-tick pump that drains queues
        # each frame. See ``_wake_pump`` / ``_reload_tick``.
        self._event_driven = self.panel.dispatches_to_main_thread
        self._wake_lock = threading.Lock()
        self._wake_pending = False
        # Guard against a render that feeds itself: see ``_wake_pump``. The UI
        # thread is whichever thread builds the app — the same one that runs the
        # backend's event loop.
        self._rendering = False
        self._ui_thread_ident = threading.get_ident()
        if not self._event_driven:
            self.panel.request_animation_ticks(self._reload_tick)
        # A pane's directory can go away without a word from the watcher - a
        # USB drive or an SD card pulled out, a volume ejected elsewhere - so
        # the panes' directories are checked now and then (_probe_pane_dirs).
        self._dir_probe_busy = False
        self._schedule_dir_probe()

        # Route stdout/stderr into the log pane (as the terminal build does), so
        # output that would otherwise vanish behind the GUI surfaces here: worker
        # threads post complete lines to ``_log_queue`` and the UI thread drains
        # it on the monitoring pump. Redirected last, once everything above has
        # initialized, and undone in ``run``'s finally.
        self._log_queue: queue.Queue = queue.Queue()
        #: Callables :meth:`_call_later` queued for the UI thread's next pump.
        self._later: queue.Queue = queue.Queue()
        #: The thread that builds the app runs its event loop and is the only
        #: one that may touch the LogView; ``log_info`` queues from any other.
        self._ui_thread = threading.current_thread()
        #: Set while :meth:`_terminal_suspended` has the terminal handed over.
        self._terminal_handed_over = False
        #: The desktop app's terminal sessions (#900).
        self._sessions = SessionRegistry()
        from xefm.screens import ScreenManager
        #: The file manager's screen and one per terminal session (#951).
        self._screens = ScreenManager(self.panel)
        self._sync_activity_screen()
        # The viewers launch TEXT_DIFF through the same path as TEXT_EDITOR.
        from xefm.external_programs import set_configured_runner
        set_configured_runner(self._run_configured)
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        sys.stdout = _StreamToLog("STDOUT", self._log_queue, on_write=self._wake_pump)
        sys.stderr = _StreamToLog("STDERR", self._log_queue, on_write=self._wake_pump)
        # ...and the loggers onto the same queue. Everything logged before this
        # point - module imports, ``get_config()`` above, the whole of app
        # construction - was buffered by the sink and is replayed here, so a
        # startup diagnostic (a config that failed to load, say) lands in the
        # pane instead of on a stderr the GUI backends do not have.
        set_log_sink(self._enqueue_log)

        # The customization API (Preview). ``_handlers`` is the filer's
        # name -> bound-method table, built on first dispatch; ``_user_ctx`` is
        # the single ActionContext handed to every user action and hook.
        self._handlers: dict | None = None
        self._user_ctx = ActionContext(self)
        self._load_user_entries(self.config)
        # Again, now that config.py's own actions are registered: a key bound
        # to one is taken off the preset action that had it only once the
        # keymap can tell where that action is reached (#662).
        self._rebuild_keymap()

        # Everything the listing path needs is up: read the two directories.
        self._start_initial_listings()
        self._restore_session_tabs()

    def _load_user_entries(self, config) -> None:
        """Install the config's ``ACTIONS`` / ``EVENT_HOOKS`` / ``SORT_KEYS`` /
        ``FILTERS`` / ``IMAGE_DECODERS`` / ``PATH_SCHEMES`` / ``LEXERS`` and
        report on them.

        Shared by startup and reload — the loader drops every previously loaded
        user entry first, so re-running it *is* the reload. Problems are reported
        as ordinary log lines, one per bad entry, and a config that uses a
        Preview table gets the one-line preview notice: that part may still
        change, and the log pane is where a user finds that out."""
        self._report_extensions()
        self._report_python_packages()
        loaded = load_user_entries(config)
        for warning in loaded.warnings:
            self.log_warning(_tr.message("log.load_user_entries.config_warning", warning=warning))
        notice = preview_notice(hooks=loaded.hooks,
                                image_decoders=loaded.image_decoders,
                                lexers=loaded.lexers,
                                menu_items=loaded.menu_items,
                                attributes=loaded.attributes,
                                layouts=loaded.layouts,
                                extras=loaded.extras,
                                scheme_overrides=loaded.scheme_overrides)
        if notice:
            self.log_info(notice)
        # Action names that have been corrected since this config was written.
        # The old spellings still resolve, so this is a nudge — and one line
        # however many there are, since a config predating several renames would
        # otherwise open every session with a wall of warnings.
        renamed = deprecated_names_notice(getattr(config, "KEY_BINDINGS", None) or {})
        if renamed:
            self.log_warning(_tr.message("log.load_user_entries.config_warning2", renamed=renamed))
        # A key bound to a printable one on a surface that takes typing — the
        # search bar, a list picker, the search dialog — can never fire, since
        # the field takes every glyph first, and would look like the binding was
        # ignored at random. Say so once, for the same reason as the rename
        # nudge above: nothing else tells the author.
        swallowed = printable_text_notice(
            getattr(config, "KEY_BINDINGS", None) or {})
        if swallowed:
            self.log_warning(_tr.message("log.load_user_entries.config_warning3", swallowed=swallowed))
        # Ctrl-I/J/M/H arrive as Tab/Enter/Backspace in a terminal, so a binding
        # there looks ignored at random too. Only where the backend says so: a
        # PuiKit too old to declare ctrl_letter_keys is not taken as a terminal.
        caps = self.backend.capabilities
        if "ctrl_letter_keys" in caps and not caps.supports("ctrl_letter_keys"):
            shadowed = terminal_shadowed_notice(keymap_presets.overrides(config))
            if shadowed:
                self.log_warning(_tr.message("log.load_user_entries.config_warning4", shadowed=shadowed))

    def install_extension(self) -> None:
        """Ask for an extension package to install: a folder holding
        ``xefm-extension.toml``, a ``.zip`` of one, an ``https://`` zip URL or
        ``github:owner/repo[/path][@ref]`` — pasted, typed, or the package
        under the cursor, which fills the field. It is fetched and checked on
        a worker thread (a GitHub source is a download), then what it adds is
        shown before anything is installed. A package that fails the check
        ``xefm ext check`` runs is refused with every finding listed."""
        pane = self.active_pane()
        entry = self._focused_entry()
        text = ""
        if entry is not None and self._is_local(entry) and (
                str(entry).lower().endswith(".zip")
                or _StdPath(str(entry), "xefm-extension.toml").is_file()):
            text = str(entry)
        base = str(pane["path"]) if self._is_local(pane["path"]) else None

        def accept(value: str) -> None:
            source = value.strip()
            if not source:
                self.panel.render()
                return
            # A relative path is the active pane's, as everywhere else.
            if base and not source.startswith(("github:", "https://", "~")) \
                    and not os.path.isabs(source):
                source = os.path.join(base, source)
            self._fetch_extension(source)
            self.panel.render()

        show_input(self.panel,
                   title=_tr.title("dlg.install_extension.title"),
                   prompt=_tr.label("dlg.install_extension.prompt"), text=text, on_accept=accept, width=100.0)
        self.panel.render()

    #: Set while Install Extension fetches and checks a package; the worker
    #: leaves ``(source, work dir, root, manifest, problems)`` or an exception
    #: in ``_ext_fetch_done`` for the pump.
    _ext_fetch_busy = False
    _ext_fetch_done = None
    #: ``(done, around, asker)`` of the fetch running: see _fetch_extension.
    _ext_fetch_hooks = (None, None, None)

    def _fetch_extension(self, source: str, *, done=None, around=None,
                         asker: str | None = None) -> None:
        """Fetch and check the package at ``source``, then ask to install it.
        For ``xefmctl ext install`` (#1017): ``done(outcome)`` hears how it
        ended, a dict with ``status`` (installed, declined, refused, failed,
        busy), ``message``, and ``id``/``version`` or ``problems``;
        ``around(show)`` opens the question (on the file manager's screen);
        ``asker`` is named in it. A package refused for ``done`` is reported to
        it rather than in a message box."""
        from xefm import extensions as _ext
        if source.startswith(("github:", "https://")) and not updates.fetches_code():
            message = _tr.message("log.fetch_extension.xefm_pocket_installs_extensions_only_fro",
                                  source=source)
            self.log_warning(message)
            if done is not None:
                done({"status": "refused", "message": message})
            return
        if self._ext_fetch_busy:
            self.log_info(_tr.message("log.fetch_extension.install_extension_is_already_fetching_a"))
            if done is not None:
                done({"status": "busy",
                      "message": "Install Extension is already fetching a package"})
            return
        self._ext_fetch_busy = True
        self._ext_fetch_hooks = (done, around, asker)
        if source.startswith(("github:", "https://")):
            self.log_info(_tr.message("log.fetch_extension.install_extension_downloading", source=source))
        layout = _ext.Layout(config_manager.config_dir)

        def worker() -> None:
            work = tempfile.mkdtemp(prefix="xefm-ext-")
            try:
                root = _ext.fetch(source, _StdPath(work))
                manifest = _ext.read_manifest(root)
                problems = _ext.check_manifest(
                    manifest, others=[m for m in _ext.discover(layout)
                                      if m.id != manifest.id])
                outcome = (source, work, root, manifest, problems)
            except Exception as e:
                shutil.rmtree(work, ignore_errors=True)
                outcome = e
            self._ext_fetch_done = outcome
            self._wake_pump()

        threading.Thread(target=worker, name="xefm-ext-fetch", daemon=True).start()

    def _pump_extension_fetch(self) -> bool:
        """On the UI thread: refuse a package that failed, or show what it adds
        and install it on Install."""
        from xefm import extensions as _ext
        # Read, then clear only what was read: a swap could clear an outcome
        # the worker stored between its load and its store (no GIL to keep the
        # two together), and the busy flag would stay set for good. One
        # worker runs per busy spell, so nothing lands after the read.
        outcome = self._ext_fetch_done
        if outcome is None:
            return False
        self._ext_fetch_done = None
        self._ext_fetch_busy = False
        done, around, asker = self._ext_fetch_hooks
        self._ext_fetch_hooks = (None, None, None)
        report = done or (lambda outcome: None)
        if isinstance(outcome, (_ext.InstallError, _ext.ManifestError, OSError)):
            self.log_error(_tr.message("log.pump_extension_fetch.install_extension", outcome=outcome))
            report({"status": "failed", "message": str(outcome)})
            return True
        if isinstance(outcome, Exception):
            getLogger("Main").error(f"Install Extension failed: {outcome}")
            report({"status": "failed", "message": str(outcome)})
            return True
        source, work, root, manifest, problems = outcome
        if _ext.errors(problems):
            shutil.rmtree(work, ignore_errors=True)
            if done is not None:
                self.log_error(_tr.message("log.pump_extension_fetch.install_extension_cannot_be_installed", value=manifest.id or source))
                done({"status": "refused", "problems": [str(p) for p in problems],
                      "message": f"{manifest.id or source} cannot be installed"})
                return True
            show_message_box(
                self.panel, "\n".join(str(p) for p in problems),
                title=_tr.title("ext_install.cannot_install", name=manifest.id or source), icon="error")
            return True
        lines = _ext.summarize(manifest) or [_tr.label("ext_install.nothing")]
        warnings = [f"⚠ {p.where}: {p.message}" for p in problems]

        def answered(label: str) -> None:
            try:
                if not _i18n.is_button(label, "dlg.pump_extension_fetch.button.install"):
                    report({"status": "declined", "message": "the user did not install it"})
                    return
                try:
                    installed = _ext.install(source, _ext.Layout(config_manager.config_dir),
                                             fetched=root)
                except (_ext.InstallError, _ext.ManifestError, OSError) as exc:
                    self.log_error(_tr.message("log.pump_extension_fetch.install_extension_failed", exc=exc))
                    report({"status": "failed", "message": str(exc)})
                    return
                self.log_info(_tr.message("log.pump_extension_fetch.installed_extension", id=installed.id, version=installed.version))
                self.reload_config()
                report({"status": "installed", "id": installed.id,
                        "version": installed.version,
                        "message": f"installed {installed.id} {installed.version}; "
                                   "the configuration was reloaded"})
                # Its packages come from PyPI; the dialog said so, and Install
                # was the consent. The sync reloads the config again when done.
                if installed.requires.get("python_packages"):
                    self.sync_python_packages()
            finally:
                shutil.rmtree(work, ignore_errors=True)
                self.panel.render()

        pypi = (["", _tr.message("ext_install.pypi")]
                if manifest.requires.get("python_packages") else [])
        asked = [_tr.message("ext_install.asks", asker=asker), ""] if asker else []
        (around or (lambda show: show()))(lambda: show_message_box(
            self.panel,
            "\n".join(asked + [_tr.message("ext_install.from", source=source), ""] + lines
                      + warnings + pypi + ["", _tr.message("ext_install.permissions")]),
            title=_tr.title("dlg.pump_extension_fetch.title", name=manifest.name, version=manifest.version),
            icon="question", buttons=(_tr.button("dlg.pump_extension_fetch.button.install"), _tr.button("dlg.pump_extension_fetch.button.cancel")), default=1, cancel=1,
            on_result=answered))
        return True

    def show_extensions(self) -> None:
        """What the last config load did with each extension package: loaded,
        disabled, or left out and why. Managing them is ``xefm ext``."""
        from xefm import extensions as _ext
        report = getattr(config_manager, "extension_report", None)
        rows = []
        if report is not None:
            rows += [f"✓ {m.id} {m.version}" for m in report.loaded]
            rows += [f"– {label}: {reason}" for label, reason in report.skipped]
            rows += [f"⚠ {w}" for w in report.warnings]
        if not rows:
            rows = [_tr.message("ext_list.none", path=str(_ext.Layout(config_manager.config_dir).packages))]
        rows += ["", _tr.message("ext_list.check_updates",
                                 item=str(_tr.menu("tools.advanced.check_for_extension_updates")).rstrip("…"),
                                 menu=_tr.menu("tools") + " ▸ " + _tr.menu("tools.advanced")),
                 _tr.message("ext_list.manage")]
        show_message_box(self.panel, "\n".join(rows), title=_tr.title("dlg.show_extensions.title"))
        self.panel.render()

    #: Set while Check for Extension Updates is looking or upgrading (#676);
    #: the worker leaves ``(stage, outcome)`` in ``_ext_updates_done`` for the
    #: pump — stage "checked" with the checks, "upgraded" with report lines.
    _ext_updates_busy = False
    _ext_updates_done = None

    def check_extension_updates(self) -> None:
        """Ask each installed package's update source for a newer version, on
        a worker thread: it reaches GitHub. Only ever run when the user asks —
        XeFM never looks on its own (#676). What it finds is offered in a
        dialog; Upgrade installs through the same check an install runs."""
        from xefm import extensions as _ext
        if not updates.fetches_code():
            self.log_warning(_tr.message("log.check_extension_updates.xefm_pocket_does_not_look_for_extension_"))
            return
        if self._ext_updates_busy:
            self.log_info(_tr.message("log.check_extension_updates.check_for_extension_updates_is_already_r"))
            return
        layout = _ext.Layout(config_manager.config_dir)
        self._ext_updates_busy = True
        self.log_info(_tr.message("log.check_extension_updates.checking_extension_packages_for_newer_ve"))

        def worker() -> None:
            try:
                outcome = _ext.check_updates(layout)
            except Exception as e:
                outcome = e
            self._ext_updates_done = ("checked", outcome)
            self._wake_pump()

        threading.Thread(target=worker, name="xefm-ext-updates", daemon=True).start()
        self.panel.render()

    def _upgrade_extensions(self, checks: list) -> None:
        from xefm import extensions as _ext
        layout = _ext.Layout(config_manager.config_dir)
        self._ext_updates_busy = True
        self.log_info(_tr.message("log.ext.upgrading", list=_i18n.join(", ", (_tr.label("log.ext.upgrade_item", id=c.id, version=c.latest) for c in checks))))

        def worker() -> None:
            lines, needs_packages = [], False
            for check in checks:
                try:
                    manifest = _ext.upgrade(check, layout)
                except Exception as e:
                    lines.append(f"Could not upgrade {check.id}: {e}")
                    continue
                lines.append(f"Upgraded extension {manifest.id} to {manifest.version}")
                needs_packages |= bool(manifest.requires.get("python_packages"))
            self._ext_updates_done = ("upgraded", (lines, needs_packages))
            self._wake_pump()

        threading.Thread(target=worker, name="xefm-ext-upgrade", daemon=True).start()

    def _pump_extension_updates(self) -> bool:
        """On the UI thread: show what a check found, or report an upgrade
        and reload the config so the new versions load."""
        done = self._ext_updates_done          # read, then clear (_pump_extension_fetch)
        if done is None:
            return False
        self._ext_updates_done = None
        self._ext_updates_busy = False
        stage, outcome = done
        if stage == "upgraded":
            lines, needs_packages = outcome
            for line in lines:
                self.log_info(line)
            self.reload_config()
            # Their packages come from PyPI; the dialog said so, and Upgrade
            # was the consent. The sync reloads the config again when done.
            if needs_packages:
                self.sync_python_packages()
            return True
        if isinstance(outcome, Exception):
            self.log_error(_tr.message("log.pump_extension_updates.check_for_extension_updates_failed", outcome=outcome))
            return True
        newer = [c for c in outcome if c.outdated]
        notes = [f"{c.id}: could not check — {c.problem}" for c in outcome if c.failed]
        notes += [f"{c.id}: not checked — {c.problem}"
                  for c in outcome if c.problem and not c.failed]
        if not newer:
            current = [c for c in outcome if c.updates and not c.problem]
            head = ([f"Every extension is up to date ({len(current)} checked)."]
                    if current else ["No newer versions found."]) if outcome \
                else ["No extension packages are installed."]
            show_message_box(self.panel, "\n".join(head + ([""] + notes if notes else [])),
                             title=_tr.title("dlg.pump_extension_updates.title"))
            return True

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.pump_extension_updates.button.upgrade"):
                self._upgrade_extensions(newer)
            self.panel.render()

        rows = [f"{c.id}  {c.version} → {c.latest}" for c in newer]
        show_message_box(
            self.panel,
            "\n".join(rows + ([""] + notes if notes else [])
                      + ["", "Each new version is checked before it replaces the "
                         "old one.", "Extensions run inside XeFM with your permissions."]),
            title=(_tr.title("dlg.pump_extension_updates.title_many", count=len(newer))
                   if len(newer) > 1 else _tr.title("dlg.pump_extension_updates.title_one")),
            icon="question", buttons=(_tr.button("dlg.pump_extension_updates.button.upgrade"), _tr.button("dlg.pump_extension_updates.button.cancel")), default=0, cancel=1,
            on_result=answered)
        return True

    def _report_extensions(self) -> None:
        """One log line for the extension packages the config load folded in,
        and one per package that was left out or had an entry skipped, with
        the reason — the only place a user learns why an extension is quiet."""
        from xefm import extensions as _extensions
        _extensions.state_manager_for_handles = self.state_manager
        report = getattr(config_manager, "extension_report", None)
        if report is None:
            return
        if report.loaded:
            names = ", ".join(f"{m.id} {m.version}" for m in report.loaded)
            self.log_info(_tr.message("log.report_extensions.extensions_api", names=names, api_version=_extensions._api_version()))
            for manifest in report.loaded:
                sections = _extensions.preview_sections(manifest)
                if sections:
                    self.log_info(_tr.message("log.report_extensions.extension_uses_preview_manifest_sections", id=manifest.id, join=', '.join(sections)))
        for label, reason in report.skipped:
            if reason != "disabled":
                self.log_warning(_tr.message("log.report_extensions.extension_not_loaded", label=label, reason=reason))
        for warning in report.warnings:
            self.log_warning(_tr.message("log.report_extensions.extension_warning", warning=warning))

    #: Set while a Sync Python Packages runs; the worker leaves its outcome
    #: (a SyncResult or the exception) in ``_python_packages_done`` for the pump.
    _python_packages_syncing = False
    _python_packages_done = None

    def _report_python_packages(self) -> None:
        """One log line when ~/.xefm/requirements.txt and the directory synced
        from it disagree (#664). The check is offline and never syncs: a sync
        reaches the network, so it waits to be asked for."""
        status = getattr(config_manager, "python_packages_status", None)
        if status is not None and status.message:
            self.log_info(status.message)

    def sync_python_packages(self) -> None:
        """Install what ~/.xefm/requirements.txt lists into
        ~/.xefm/site-packages, on a worker thread: pip reaches the network and
        can take minutes. Its output streams into the log as it comes; the
        outcome is reported, and the config reloaded, by the pump."""
        from xefm import python_packages
        if not updates.fetches_code():
            self.log_warning(_tr.message("log.sync_python_packages.xefm_pocket_cannot_install_python_packag"))
            return
        if self._python_packages_syncing:
            self.log_info(_tr.message("log.sync_python_packages.sync_python_packages_is_already_running"))
            return
        layout = python_packages.Layout(config_manager.config_dir)
        self._python_packages_syncing = True
        self.log_info(_tr.message("log.sync_python_packages.syncing_python_packages_from", requirements=layout.requirements))

        def pip_line(line: str) -> None:
            self._log_queue.put(("STDOUT", line))
            self._wake_pump()

        def worker() -> None:
            try:
                outcome = python_packages.sync(layout, log=pip_line)
            except Exception as e:
                outcome = e
            self._python_packages_done = outcome
            self._wake_pump()

        threading.Thread(target=worker, name="xefm-deps-sync", daemon=True).start()
        self.panel.render()

    def _pump_python_packages(self) -> bool:
        """On the UI thread: report a finished sync and reload the config, so a
        config.py import that failed for want of a package gets another try."""
        from xefm import python_packages
        outcome = self._python_packages_done   # read, then clear (_pump_extension_fetch)
        if outcome is None:
            return False
        self._python_packages_done = None
        self._python_packages_syncing = False
        if isinstance(outcome, python_packages.SyncError):
            self.log_error(_tr.message("log.pump_python_packages.sync_python_packages_failed", outcome=outcome))
            return True
        if isinstance(outcome, Exception):
            getLogger("Main").error(f"Sync Python Packages failed: {outcome}")
            return True
        names = ", ".join(outcome.installed) or "nothing"
        self.log_info(_tr.message("log.pump_python_packages.python_packages_synced", names=names))
        if outcome.pruned:
            self.log_info(_tr.message("log.pump_python_packages.already_provided_by_xefm_left_out", join=', '.join(outcome.pruned)))
        if outcome.pending_restart:
            self.log_info(_tr.message("log.pump_python_packages.the_packages_in_use_are_replaced_when_xe"))
            return True
        self.log_info(_tr.message("log.pump_python_packages.packages_already_imported_keep_their_old"))
        self.reload_config()
        return True

    def _start_initial_listings(self) -> None:
        """Kick off the two startup listings, on worker threads like every other
        listing — so launching into a slow mount, a spun-down disk or a remote
        (S3/SSH) startup directory brings the window up immediately instead of
        freezing before the first frame.

        Deferred to the very end of ``__init__`` because ``_list_pane`` needs the
        panel, the result queue and the pump, all of which are built after the
        panes. The saved cursor is matched *by filename*, so it can only be placed
        once the files are in — it rides along as each pane's ``on_ready`` rather
        than running inline as it did when startup listed synchronously."""
        for name in ("left", "right"):
            self._list_pane(name, on_ready=self._restore_remembered_cursor)

    def _pane_column(self, name: str, view: FilePane) -> LayoutView:
        # A LayoutView wraps the header/list/footer sub-layout as a single widget
        # so it can be a Splitter child (Splitter hosts widgets, not layouts).
        # A "subtle" divider draws a hairline between the path/info bars and the
        # file list on GUI (zero base-unit cost) — without it the footer's status
        # surface matches the content background and the boundary vanishes; on TUI
        # nothing is reserved and the surface-role contrast does the separating.
        footer = PaneFooter(self, name)
        # Kept so enter_isearch can read the footer's captured rect and drop the
        # isearch overlay exactly on it.
        self._footers[name] = footer
        header = PaneHeader(self, name)
        # Kept so context_menu_dir can open its menu from the path bar.
        self._headers[name] = header
        return LayoutView(VSplit(
            # "content" (not size=1): the header measures itself a touch taller so
            # it can pad the path text down from the window's top edge (§_bar_pad).
            Item(header, size="content", hints={"surface": "header"}),
            Item(view, weight=1, hints={"surface": "content"}),
            Item(footer, size="content", hints={"surface": "footer"}),
            divider="subtle",
        ))

    @staticmethod
    def _resolve_dir(path_str: str) -> Path:
        """Make a startup directory absolute (expanding ``~``) so the pane header
        and every path derived from it — parents on ``go_parent``, children from
        ``iterdir``, the ``selected_files`` keys, history entries, and file-op
        destinations — is a full path, not one relative to the launch directory.
        Falls back to ``absolute`` (a plain cwd join, no symlink resolution) if
        ``resolve`` fails for an odd input."""
        p = Path(path_str).expanduser()
        try:
            return p.resolve()
        except Exception:
            return p.absolute()

    # --- persistent state ----------------------------------------------------

    def _default_log_height(self) -> float:
        """The configured default log-pane height (``DEFAULT_LOG_HEIGHT_RATIO``),
        clamped to its documented 0.1–0.5 range so an out-of-range value degrades
        to the nearest legal one (validation already warned about it)."""
        try:
            ratio = float(self.config.DEFAULT_LOG_HEIGHT_RATIO)
        except (AttributeError, TypeError, ValueError):
            ratio = 1.0 - PANES_FRACTION
        return max(0.1, min(0.5, ratio))

    def _restore_layout_and_paths(self) -> None:
        """Restore window layout and each pane's directory / sort / filter from
        the saved session, *before* the splitters and file lists are built.

        A pane's saved directory is only re-applied when the user did not pass an
        explicit startup directory for it on the command line, and only if that
        directory still exists; sort mode and filter are always restored. Fully
        best-effort — the log view does not exist yet, so failures stay silent
        rather than blocking startup on a corrupt or absent state store."""
        # The log pane starts at the configured DEFAULT_LOG_HEIGHT_RATIO (#316).
        # A saved height only overrides it when the user actually dragged the
        # splitter away from whatever the default was when that layout was saved
        # (the layout carries that default too) — a layout saved untouched keeps
        # following the config, so editing the config and restarting works.
        self._panes_fraction = max(0.1, min(0.95, 1.0 - self._default_log_height()))
        try:
            self.state_manager.update_session_heartbeat()
            self.state_manager.cleanup_non_existing_directories()

            layout = self.state_manager.load_window_layout()
            if layout:
                ratio = layout.get('left_pane_ratio', self.pm.left_pane_ratio)
                self.pm.left_pane_ratio = max(0.1, min(0.9, ratio))
                log_h = layout.get('log_height_ratio')
                # Layouts saved before #316 carry no default; they were saved
                # under the old hardcoded share, so assume that.
                saved_default = layout.get('log_height_default', 1.0 - PANES_FRACTION)
                if log_h is not None and abs(log_h - saved_default) > 1e-4:
                    self._panes_fraction = max(0.1, min(0.95, 1.0 - log_h))

            self._restore_one_pane('left', self.pm.left_pane, self._left_provided)
            self._restore_one_pane('right', self.pm.right_pane, self._right_provided)
            self._restore_tabs('left', self._left_provided)
            self._restore_tabs('right', self._right_provided)
        except Exception:
            pass

    def _restore_one_pane(self, name: str, pane: dict, cmdline_provided: bool) -> None:
        state = self.state_manager.load_pane_state(name)
        if not state:
            return
        if not cmdline_provided:
            try:
                saved = Path(state['path'])
                if saved.exists():
                    pane['path'] = saved
            except Exception:
                pass
        # A registered sort can disappear between sessions — the config that
        # defined it was edited. Fall back rather than restore a mode nothing
        # answers to, which would leave the pane's own listing unsorted and the
        # status bar naming a key that no longer exists.
        saved_mode = sort_keys.canonical(state.get('sort_mode', pane['sort_mode']))
        pane['sort_mode'] = (saved_mode if sort_keys.is_known(saved_mode)
                             else pane['sort_mode'])
        pane['sort_reverse'] = state.get('sort_reverse', pane['sort_reverse'])
        pane['layout'] = state.get('layout') if isinstance(state.get('layout'), str) else None
        pane['extras'] = self._saved_extras(state.get('extras'))
        pane['filter_pattern'] = state.get('filter_pattern', pane['filter_pattern'])

    def _display_height(self) -> int:
        """Rows available for a file list, used to keep a restored cursor on
        screen. Best-effort: falls back to a sane default before first layout."""
        try:
            _w, h = self.backend.size
            return max(1, int(h) - 4)
        except Exception:
            return 20

    def _remember_cursor(self, pane: dict) -> None:
        """Persist the cursor position of the directory ``pane`` currently shows so
        a later revisit (entering a child, jumping to a favorite/drive/history) can
        land the cursor back on the same file. Left and right panes are remembered
        independently. No-op for a virtual (search-results) pane, whose rows aren't
        a single directory's listing. Call this *before* changing ``pane['path']``."""
        if pane.get("virtual"):
            return
        try:
            self.pm.save_cursor_position(pane)
        except Exception:
            pass

    def _restore_remembered_cursor(self, pane: dict) -> None:
        """``on_ready`` hook for a directory change: land the cursor on the file
        remembered for this pane's new directory, or leave it at the top when
        nothing is remembered."""
        try:
            self.pm.restore_cursor_position(pane, self._display_height())
        except Exception:
            pass

    def _save_application_state(self, end_session: bool = True) -> None:
        """Persist window layout, pane state, cursor positions, and recent dirs.
        Called on quit; best-effort so a state-store failure never blocks exit.
        ``end_session=False`` (going to the background) keeps this instance's
        session row, since XeFM goes on running."""
        try:
            self.state_manager.save_window_layout(
                self.pane_splitter.fraction,
                1.0 - self.content_splitter.fraction,
                # Stored alongside so the next launch can tell an untouched
                # height (keep following the config) from a dragged one (#316).
                log_height_default=self._default_log_height(),
            )
            self.state_manager.save_pane_state('left', self.pm.left_pane)
            self.state_manager.save_pane_state('right', self.pm.right_pane)
            self.pm.save_cursor_position(self.pm.left_pane)
            self.pm.save_cursor_position(self.pm.right_pane)
            self._save_tabs()

            # Persist the full visited-directory trail (most-recent-first,
            # de-duplicated) so the History picker survives restarts (#220),
            # rather than only the two panes' final paths.
            self.state_manager.save_recent_directories(
                self._recent_dirs_most_recent_first(), _HISTORY_MAX)

            if end_session:
                self.state_manager.cleanup_session()
        except Exception as e:
            self.log_error(_tr.message("log.save_application_state.could_not_save_application_state", e=e))

    def _on_background(self) -> None:
        """The app went to the background where the platform may end it
        without a quit (Android: Back, Home, another app). Save what ``_quit``
        would, so the next launch picks up here; nothing is torn down, as XeFM
        may come back to the front."""
        if self._quitting:
            return
        self._save_session_tabs()
        self._save_application_state(end_session=False)

    def _quit(self) -> None:
        """Stop monitoring, save state, then end the event loop. Once only:
        Alt-F4 can arrive both as a key and as the window's close request."""
        if self._quitting:
            return
        self._quitting = True
        # Before anything is torn down, so a 'quit' hook still sees live panes
        # (saving a session is the motivating case).
        _hooks.fire("quit", self._user_ctx)
        if getattr(self, "file_monitor", None) is not None:
            self.file_monitor.stop_monitoring()
        self._close_edit_sessions()
        self._save_session_tabs()
        self._close_terminal_sessions()
        if getattr(self, "_remote_server", None) is not None:
            self._remote_server.close()
        if getattr(self, "_mcp_server", None) is not None:
            self._mcp_server.close()
        self._save_application_state()
        self.backend.quit()

    # --- filesystem monitoring -----------------------------------------------

    def _sync_monitored_dirs(self) -> None:
        """Point each pane's watcher at that pane's current directory, (re)starting
        monitoring on the ones that changed. Called on every tick, so navigating a
        pane transparently moves its watcher — no navigation site needs to know."""
        if not self.file_monitor.is_monitoring_enabled():
            return
        for name in ("left", "right"):
            path = self.pane(name)["path"]
            if path != self._monitored[name]:
                self._monitored[name] = path
                self.file_monitor.update_monitored_directory(name, path)

    def _pump_monitoring(self) -> bool:
        """Re-point watchers, apply queued reloads, and install any async remote
        listings that have completed. Returns True if a pane changed (so the
        caller re-renders)."""
        self._sync_monitored_dirs()
        # A watcher can die under a pane (a volume goes away, the OS drops the
        # stream) and say nothing about it, leaving the pane quietly stale for
        # the rest of the session. Only a liveness check finds that; the manager
        # rate-limits itself, so asking on every drain is free (#416).
        self.file_monitor.check_observer_health()
        # Drained for its side effect only — *starting* a reload no longer changes
        # anything on screen, because the pane keeps its entries throughout the
        # re-read (see _list_pane's keep_visible). Whether a frame is owed is
        # decided when the result lands, and only if it differs from what is
        # already drawn; counting the start as a change re-rendered the pane once
        # per spurious event, which is most of them (#239).
        self._process_reload_queue()
        listed = self._process_result_queue()
        loading = self._pump_loading_indicator()
        captured = self._drain_captured_output()
        trees = self._pump_xft()
        tagged, self._attrs_dirty = getattr(self, "_attrs_dirty", False), False
        synced = self._pump_python_packages()
        updates = self._pump_extension_updates()
        fetched = self._pump_extension_fetch()
        later = self._pump_later()
        return (listed or loading or captured or trees or tagged or synced
                or updates or fetched or later)

    def _call_later(self, fn: "Callable[[], None]") -> None:
        """Run ``fn`` on the UI thread on a later pump, never inside the current
        call — what lets a public API promise its ``on_done`` never runs before
        the call that took it returns (#716). Callable from any thread."""
        self._later.put(fn)
        self._wake_pump()

    def _pump_later(self) -> bool:
        """UI thread: run what :meth:`_call_later` queued. Returns True if
        anything ran, so the pump repaints."""
        ran = False
        later = getattr(self, "_later", None)
        while later is not None:
            try:
                fn = later.get_nowait()
            except queue.Empty:
                return ran
            ran = True
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 — one callback, not the pump
                getLogger("Main").error(f"Deferred call failed: {exc}")
        return ran

    def _on_attrs_ready(self) -> None:
        """Worker thread: attribute values landed; ask for a repaint."""
        self._attrs_dirty = True
        self._wake_pump()

    #: Log-pane styles for captured streams. stdout leaves its color unset so it
    #: resolves to ``theme.text`` at draw time (tracking the theme like
    #: ``log_info``) but dimmed, so captured output reads as recessive under XeFM's
    #: own messages. stderr keeps a fixed warning red so an error stands out on
    #: any theme.
    _STDERR_STYLE = Style(fg=(230, 130, 120))
    _STDOUT_STYLE = Style(attr=TextAttribute.DIM)

    #: Queue source -> style. Logger records join captured output on the same
    #: queue and read the same way: diagnostics recessive under XeFM's own
    #: ``log_info`` lines, a warning or error in the same red as stderr. They are
    #: still told apart at a glance by their ``HH:MM:SS [Name] LEVEL:`` prefix.
    #: ``log_info`` from a worker thread, queued: drawn in the log's own style
    #: (None), like the lines ``log_info`` appends on the UI thread.
    _LOG_INFO_SOURCE = "LOG_INFO"
    #: ``log_warning`` / ``log_error``: a user-facing line, like ``log_info``,
    #: for an operation the user asked for that was refused here (warning) or
    #: failed (error). Drawn in the red of the logger's warnings and errors.
    _LOG_USER_WARNING_SOURCE = "LOG_USER_WARNING"
    _LOG_USER_ERROR_SOURCE = "LOG_USER_ERROR"
    #: Queue source -> the ``source`` an event-log message carries (#682):
    #: ``info`` / ``user_warning`` / ``user_error`` for ``log_info`` /
    #: ``log_warning`` / ``log_error``, ``log`` / ``error`` for logger records
    #: below and at WARNING, ``stdout`` / ``stderr`` for captured output.
    _EVENT_SOURCES = {_LOG_INFO_SOURCE: "info", _LOG_USER_WARNING_SOURCE: "user_warning",
                      _LOG_USER_ERROR_SOURCE: "user_error", LOG_SOURCE: "log",
                      LOG_WARNING_SOURCE: "error", LOG_ERROR_SOURCE: "error",
                      "STDOUT": "stdout", "STDERR": "stderr"}
    _LOG_STYLES = {
        "STDERR": _STDERR_STYLE,
        LOG_ERROR_SOURCE: _STDERR_STYLE,
        LOG_WARNING_SOURCE: _STDERR_STYLE,
        "STDOUT": _STDOUT_STYLE,
        LOG_SOURCE: _STDOUT_STYLE,
        _LOG_INFO_SOURCE: None,
        _LOG_USER_WARNING_SOURCE: _STDERR_STYLE,
        _LOG_USER_ERROR_SOURCE: _STDERR_STYLE,
    }
    #: The lines XeFM wrote for the user (translated): the event log keeps
    #: their English (#882).
    _USER_SOURCES = frozenset({_LOG_INFO_SOURCE, _LOG_USER_WARNING_SOURCE,
                               _LOG_USER_ERROR_SOURCE})
    #: The lines that flag on the status line and the Activity tab while the
    #: log is out of view, and how loud: ``warning`` or ``error``.
    _ALERT_LEVELS = {_LOG_USER_WARNING_SOURCE: "warning", LOG_WARNING_SOURCE: "warning",
                     _LOG_USER_ERROR_SOURCE: "error", LOG_ERROR_SOURCE: "error",
                     "STDERR": "error"}
    #: An alert's colour by its level: on the status line and the Activity
    #: tab's mark. The error's is the log's red for errors.
    _ALERT_COLORS = {"error": tuple(_STDERR_STYLE.fg)[:3], "warning": (240, 165, 70)}

    def _enqueue_log(self, source: str, line: str) -> None:
        """Sink for :func:`xefm.log_manager.set_log_sink`: put a formatted record
        on the same queue the captured streams feed. Called from whichever thread
        logged, so it does exactly what ``_StreamToLog.write`` does and no more -
        the ``LogView`` is touched only by the UI thread, in the drain below."""
        self._log_queue.put((source, line))
        self._wake_pump()

    def _drain_captured_output(self) -> bool:
        """Append any stdout/stderr lines captured since the last pump to the log
        pane. Runs on the UI thread (only place the ``LogView`` is touched); the
        queue is fed by the ``_StreamToLog`` streams and by the log sink, possibly
        from worker threads. Returns True if anything was appended (so the caller
        redraws)."""
        appended = False
        while True:
            try:
                source, line = self._log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(source, line)
            appended = True
        return appended

    def _append_log(self, source: str, line: str) -> None:
        """Put one line from ``source`` in the log pane and the event log, and
        flag a warning or error on the status line. UI thread only."""
        self.log.append(line, self._LOG_STYLES.get(source, self._STDOUT_STYLE))
        # The pane shows the language in force; the event log - read by tests,
        # tools and agents - keeps the English (#882).
        event_log.write("message", source=self._EVENT_SOURCES.get(source, "stdout"),
                        text=_i18n.english(line) if source in self._USER_SOURCES else line)
        level = self._ALERT_LEVELS.get(source)
        if level is not None:
            # The status line is gone in seconds: the record's time is noise there.
            self._log_alert(without_timestamp(line) if source in (LOG_WARNING_SOURCE, LOG_ERROR_SOURCE)
                            else line, level)

    def _pane_name_of(self, pane: dict) -> str:
        """The side ``pane`` belongs to, whichever of its tabs it is."""
        return self.pm.side_of(pane) or "right"

    def _hold_if_hidden(self, pane: dict) -> bool:
        """For a pane that is a tab not on screen: note that it owes a re-list,
        and return True so the caller does nothing now — a listing is installed
        on whichever tab its side is showing, so it must not start for another.
        :meth:`_show_tab` re-lists it on the way in."""
        if self.pm.is_shown(pane):
            return False
        pane["_stale"] = True
        return True

    #: How long a listing may run before the pane shows a "Loading…" indicator.
    #: Below this, a fast (local) listing lands and swaps in with no flash; only a
    #: genuinely slow directory (a network mount, a spun-down disk, a huge dir, or
    #: a remote path) ever shows the indicator. See ``_pump_loading_indicator``.
    _LOADING_INDICATOR_DELAY = 0.12

    def _list_pane(self, pane_name: str, *, on_ready=None,
                   keep_visible: bool = False) -> None:
        """(Re)list a pane's directory on a worker thread, so the UI never blocks
        on the ``iterdir`` + per-entry ``stat`` — no matter whether the path is
        local, a slow network mount, a spun-down disk, or a remote (S3/SSH) URL.
        The result is installed on the UI thread by ``_process_result_queue``.

        A fast (typically local) listing completes within a tick and swaps in with
        no visible change; only one still pending past ``_LOADING_INDICATOR_DELAY``
        shows a "Loading…" state (``_pump_loading_indicator``), so ordinary
        navigation never flashes an indicator.

        Single-flight per pane: each call bumps the pane's ``_load_gen``; a result
        whose generation no longer matches (a newer navigation superseded it) is
        dropped. ``on_ready(pane)`` runs once the files are in place (on the tick),
        for cursor placement etc.

        ``keep_visible`` re-reads the directory *without* first emptying the pane —
        the current listing stays on screen and stays actionable for the whole
        re-read, and no "Loading…" indicator is armed. It is for a re-list nothing
        asked for, where the expected outcome is "identical to what is already
        shown": a filesystem-monitor reload (see ``_handle_reload_request``). The
        blanking below is right for a *navigation*, where the old directory's
        entries must not stay actionable under the new path, but on a monitor
        reload it empties the pane for the length of a full re-scan in response to
        a change the user never made — see #239."""
        pane = self.pane(pane_name)
        if xft.is_xft_path(pane["path"]):
            self._note_xft_anchor(pane)
        self._note_pane_moving(pane)
        gen = pane["_load_gen"] = next(_LOAD_GENS)
        # The listing that may commit a directory change once it lands — see
        # ``_fire_directory_changed``. A re-sort or a virtual listing that
        # supersedes it is no move.
        pane["_dir_change_gen"] = gen
        # "A listing is in flight", tracked separately from ``loading`` because
        # the two answer different questions: ``loading`` means "this pane is
        # blanked and showing (or about to show) an indicator", which a
        # keep_visible re-list deliberately never does. Callers that must know
        # whether the filesystem read has landed — ``_listings_pending`` — need
        # this one, or a keep_visible listing looks settled the moment it starts.
        pane["_load_pending"] = True
        if not keep_visible:
            pane["loading"] = True
            pane["_load_started"] = time.monotonic()
            pane["_loading_shown"] = False
            # Clear the old listing so a stale entry can't be acted on under the
            # new path; the pane shows blank (then "Loading…" only if slow) until
            # the result lands.
            pane["files"] = []
            pane["file_info"] = {}
        # Snapshot the inputs so the worker never reads the pane dict — the UI
        # thread owns it.
        path = pane["path"]
        filter_pattern = pane["filter_pattern"]
        sort_mode = pane["sort_mode"]
        sort_reverse = pane["sort_reverse"]
        overlay = self._sort_overlay(pane)
        climb = self._may_climb_out(pane)

        def worker() -> None:
            listed = path
            result = self.flm.compute_listing(
                path, filter_pattern=filter_pattern,
                sort_mode=sort_mode, sort_reverse=sort_reverse,
                overlay=overlay,
            )
            if climb and not result.get("ok") and result.get("missing"):
                # The directory the pane was showing is gone: list where it
                # goes instead (see _may_climb_out).
                target = vanished_dir.nearest_existing_dir(path)
                target = Path(target) if target is not None else Path.home()
                moved = self.flm.compute_listing(
                    target, filter_pattern=filter_pattern,
                    sort_mode=sort_mode, sort_reverse=sort_reverse,
                    overlay=overlay,
                )
                if moved.get("ok"):
                    moved["relocated"] = (path, target)
                    result, listed = moved, target
            if result.get("ok"):
                # An extra's 'when' may touch the filesystem (is this a Git
                # working tree?), so it is asked here rather than on the UI
                # thread.
                result["extras_auto"] = layouts.extras_for(listed)
            # drop_if_unchanged tracks keep_visible here: a re-list nobody
            # asked for is the case worth dropping. The re-sort path posts False.
            self._result_queue.put((pane_name, gen, result, on_ready,
                                    keep_visible, keep_visible))
            self._wake_pump()  # wake the UI thread to install the listing

        threading.Thread(target=worker, name=f"xefm-list-{pane_name}", daemon=True).start()

        # Event-driven mode has no permanent tick, so a slow listing would never
        # surface its "Loading…" indicator; a transient tick runs while any pane
        # is loading and retires itself the moment the listing lands. A
        # keep_visible re-list shows no indicator, so it needs no tick — the
        # worker's _wake_pump still delivers the result.
        if self._event_driven and not keep_visible:
            self.panel.request_animation_ticks(self._loading_tick)

    def _may_climb_out(self, pane: dict) -> bool:
        """Whether a listing of ``pane`` that finds its directory gone moves the
        pane up to the nearest directory that still exists, instead of showing
        "Folder not found" in place.

        Only for the directory the pane is already showing - a monitor reload,
        a refresh, the probe of :meth:`_probe_pane_dirs` - which is where a
        pulled-out drive or a folder deleted by another program is found. A
        navigation to a path that is not there is a different case and keeps
        its own answer: a jump goes back to where it came from
        (:meth:`_jump_pane_to`). Local paths only; a URI's parent is not on
        this filesystem, and an archive member has the archive to answer."""
        path = pane.get("path")
        if path is None or pane.get("virtual"):
            return False
        if not self._is_local(path) or xft.is_xft_path(path):
            return False
        return str(path) == str(pane.get("_hook_path"))

    #: Seconds between two checks that the panes' directories still exist.
    _DIR_PROBE_SECONDS = 5.0

    def _schedule_dir_probe(self) -> None:
        call_later = getattr(self.panel, "call_later", None)
        if call_later is not None:
            call_later(self._DIR_PROBE_SECONDS, self._probe_pane_dirs)

    def _probe_pane_dirs(self) -> None:
        """UI thread, every few seconds: check on a worker that each pane's
        directory still exists, and re-list a pane whose directory went away,
        which moves it out (:meth:`_may_climb_out`).

        The filesystem watcher cannot be relied on for this. A volume that is
        unmounted under it may say nothing at all (macOS FSEvents keeps a
        stream on a path that no longer exists), and a pane with no watcher
        (monitoring off, or exhausted) would never hear of it. One ``stat``
        per pane is the whole cost; it runs off the UI thread because the
        directory may be on a mount that hangs, and one probe at a time, so a
        hung one never piles up threads behind it."""
        self._schedule_dir_probe()
        if self._dir_probe_busy or self._quitting:
            return
        candidates = []
        for name in ("left", "right"):
            pane = self.pane(name)
            # A pane that shows an error or is mid-listing is left alone: the
            # listing in flight answers for it, and an error already says why.
            if (pane.get("listing_ok", True) and not pane.get("_load_pending")
                    and self._may_climb_out(pane)):
                candidates.append((name, str(pane["path"])))
        if not candidates:
            return
        self._dir_probe_busy = True

        def worker() -> None:
            gone = []
            try:
                for name, path in candidates:
                    try:
                        os.stat(path)
                    except OSError as e:
                        if vanished_dir.is_gone_error(e):
                            gone.append(name)
                for name in gone:
                    self.reload_queue.put(name)
            finally:
                self._dir_probe_busy = False
            if gone:
                self._wake_pump()

        threading.Thread(target=worker, name="xefm-dir-probe", daemon=True).start()

    def _note_pane_moving(self, pane: dict) -> None:
        """A pane is about to list ``pane['path']``: seed ``_hook_path`` and
        tell the agent sandbox who sent it there.

        Seeding here rather than when the listing lands keeps the startup
        listings silent even when one fails: the first directory a pane is given
        is where it starts, read or not, and 'startup' is the event for that.

        ``pane_moved`` stays ahead of the read — it decides what an agent may
        read there unasked, and the read is the first thing that needs it."""
        new_path = pane.get("path")
        old_path = pane.setdefault("_hook_path", new_path)
        if str(old_path) != str(new_path):
            from xefm import remote_dispatch
            remote_dispatch.pane_moved(self, new_path)

    def _fire_directory_changed(self, pane_name: str, pane: dict) -> None:
        """Commit a move once the new directory's listing has landed: the back /
        forward stacks, ``_hook_path`` and the 'directory_changed' hook.

        Every listing funnels through ``_list_pane``, and the ones that read a
        directory successfully come here from ``_process_result_queue`` — which
        makes this the one place that sees every move: navigation, the O-sync
        that lists directly, a jump, a drive change. Comparing against the last
        reported path is what keeps the event meaning "changed": a
        post-operation reload, a filesystem-monitor reload and a sort change all
        re-list the same directory and must stay silent.

        Only a directory that was read counts, as in History (``_refresh``): a
        jump that failed and went back, or a folder entered but not listable,
        leaves no trace in Back / Forward and fires nothing (#982, #984).
        Committing before the read — as this once did — pushed the old path,
        emptied Forward and fired the hook for moves that never happened."""
        new_path = pane.get("path")
        # Recorded unconditionally, hooks or not, so a hook added by a config
        # reload mid-session starts from where the pane actually is rather than
        # missing the first change after it loaded.
        old_path = pane.get("_hook_path", new_path)
        pane["_hook_path"] = new_path
        # Consumed by the listing it was set for, change or not, so it can never
        # leak onto a later move.
        history_step = pane.pop("_history_step", False)
        if str(old_path) != str(new_path):
            # The back / forward history (#589): a step through it moves the
            # entry itself; any other change starts a new branch.
            if history_step:
                pass
            elif old_path is not None:
                back = pane.setdefault("_back", [])
                back.append(old_path)
                del back[:-self._BACK_MAX]
                pane["_forward"] = []
        if str(old_path) == str(new_path) or not _hooks.get("directory_changed"):
            return
        _hooks.fire("directory_changed", self._user_ctx,
                    pane=PaneApi(self, pane_name), old_path=old_path,
                    new_path=new_path)

    @staticmethod
    def _listing_unchanged(pane: dict, result: dict) -> bool:
        """True if ``result`` would redraw the pane exactly as it already looks.

        ``files`` is the rows and their order; ``file_info`` is every column drawn
        from disk (size, date, dir/link flags). Together they are precisely what a
        pane renders, so comparing equal means installing the result could not
        change one cell on screen.

        Deliberately ignores anything the listing read but never shows — an xattr
        write, a permission change, a `chmod`, a same-minute mtime bump. Those are
        what makes a monitor reload spurious in the first place (#239): macOS
        reports them as ordinary "modified" events, indistinguishable from a real
        write, and playing a video file emits a stream of them."""
        if not result.get("ok"):
            return False  # an error result really does change the pane
        return (result.get("files") == pane.get("files")
                and result.get("file_info") == pane.get("file_info"))

    def _process_result_queue(self) -> bool:
        """Install completed async listings on the UI thread, dropping any that a
        newer navigation superseded (stale generation) or that would not change
        anything on screen (a spurious monitor reload)."""
        applied = False
        while True:
            try:
                item = self._result_queue.get_nowait()
            except queue.Empty:
                break
            (pane_name, gen, result, on_ready, keep_visible,
             drop_if_unchanged) = item[:6]
            # An optional seventh element: ``prepare(pane, result) -> bool``,
            # run on this thread before the listing is installed. It readies the
            # pane for what is landing (a virtual listing's set, pruned) and may
            # refuse it outright — an imported list none of whose paths exist
            # leaves the pane as it was.
            prepare = item[6] if len(item) > 6 else None
            pane = self.pane(pane_name)
            if gen != pane.get("_load_gen"):
                # Superseded by a newer navigation. Leave _load_pending set — it
                # tracks the *latest* generation, which is still in flight.
                continue
            pane["_load_pending"] = False
            if prepare is not None and not prepare(pane, result):
                # Refused, but a refusal says why in the log pane, and that
                # line is owed a frame.
                applied = True
                continue

            # Only a keep_visible re-list can be dropped, and only while the pane
            # is actually showing the listing it is compared against: one still
            # blanked by an in-flight navigation must install the result even when
            # it compares equal (an empty directory would otherwise match the
            # blank pane and leave it stuck "loading" forever).
            if "extras_auto" in result and \
                    result["extras_auto"] != pane.get("_extras_auto"):
                pane["_extras_auto"] = result["extras_auto"]
                applied = True
            if (drop_if_unchanged and not pane.get("loading")
                    and self._listing_unchanged(pane, result)):
                # Nothing to redraw, but the entries are a fresher snapshot than
                # the one held — keep it current so a later sort or filter change
                # rebuilds from what is on disk now, at no cost.
                pane["_listing_entries"] = result.get("entries")
                continue

            relocated = result.get("relocated")
            if relocated is not None:
                # The directory was gone; the pane moves to where the worker
                # listed instead. The cursor the caller would restore belonged
                # to the old directory, so it starts at the top.
                gone, target = relocated
                pane["path"] = target
                pane["focused_index"] = 0
                pane["scroll_offset"] = 0
                pane["selected_files"] = set()
                on_ready = None
                self.log_warning(_tr.message("log.jump.dir_gone", path=gone, target=target))
            self.flm.apply_listing(pane, result)
            pane["loading"] = False
            pane["_loading_shown"] = False
            if relocated is not None:
                self._record_history_path(str(pane["path"]))
            if gen == pane.get("_dir_change_gen"):
                pane.pop("_dir_change_gen", None)
                if result.get("ok"):
                    # The directory was read: the move happened (#982, #984).
                    self._fire_directory_changed(pane_name, pane)
                else:
                    # It did not, and a Back / Forward step that led here is
                    # spent — it must not make the next real move look like one.
                    pane.pop("_history_step", None)
            self._animate_pane_text(pane_name)
            if on_ready:
                on_ready(pane)
            applied = True
        if applied:
            # A directory change settles its cursor when the listing lands,
            # after the key that asked for it — follow it then too, or the
            # preview stays on the empty, still-loading pane (#569 hand check).
            self._quick_view_follow()
        return applied

    def _animate_pane_text(self, pane_name: str) -> None:
        """Replay the theme's arriving-text effect over a pane whose listing was
        just replaced.

        The pane widget stays on screen across a directory change, so PuiKit's
        automatic "animate on appear" trigger correctly does not fire — that
        trigger deliberately ignores content changing in place, or scrolling a
        listing would re-decode every row on every keypress. A wholesale swap is
        the case only the app can recognize, so it says so here. One call for the
        pane, not one per row, and a no-op unless a theme opted in.

        Silent no-op before the views exist: the first listings are requested in
        ``__init__`` and can land before the FilePanes are constructed. Nothing is
        lost — a pane that has never been drawn animates on its first draw
        anyway, through the appear trigger this method exists to supplement."""
        view = getattr(self, f"{pane_name}_view", None)
        if view is not None:
            self.panel.animate_text(view)

    def _listings_pending(self) -> bool:
        """True while any pane's async listing is still in flight (worker running
        or its result not yet drained) — including a keep_visible re-list, which
        never raises ``loading``."""
        return any(self.pane(n).get("_load_pending") for n in ("left", "right"))

    def _settle_listings(self, timeout: float = 2.0) -> None:
        """Block until every in-flight async listing has completed and been
        installed, draining results as workers post them.

        The interactive UI drains listings on the idle tick (``_reload_tick``)
        so it never blocks. This is for callers that need a directory listed
        before they can proceed deterministically: unit tests, which navigate
        and then assert on ``pane["files"]``, and :meth:`_terminal_suspended`,
        whose caller was blocked already and reads the panes next (#872)."""
        deadline = time.monotonic() + timeout
        self._process_result_queue()
        while self._listings_pending():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                item = self._result_queue.get(timeout=remaining)
            except queue.Empty:
                break
            self._result_queue.put(item)
            self._process_result_queue()

    def _pump_loading_indicator(self) -> bool:
        """Reveal the "Loading…" indicator on any pane whose listing has been
        pending past ``_LOADING_INDICATOR_DELAY``, forcing exactly one re-render as
        it crosses the threshold (so a slow directory shows the indicator without a
        fast one ever flashing it). Returns True if a pane just crossed."""
        crossed = False
        now = time.monotonic()
        for name in ("left", "right"):
            pane = self.pane(name)
            if (pane.get("loading") and not pane.get("_loading_shown")
                    and now - pane.get("_load_started", now) >= self._LOADING_INDICATOR_DELAY):
                pane["_loading_shown"] = True
                crossed = True
        return crossed

    def _reload_tick(self) -> bool:
        """Animation-tick pump: drains reload requests on idle. Stays registered
        for the app's lifetime (returns True). Used only on backends that can't
        dispatch to the main thread; the event-driven path uses ``_wake_pump``."""
        if self._pump_monitoring():
            self._pump_render()
        return True

    # --- event-driven pump (no idle timer) -----------------------------------

    def _wake_pump(self) -> None:
        """Ask the UI thread to drain the monitoring queues. Thread-safe and
        callable from any producer thread (fs watcher, listing worker, log
        streams). Coalesces a burst of signals into at most one pending
        main-thread hop. No-op on a poll-loop backend, where the animation-tick
        pump drains queues each frame instead."""
        if not self._event_driven:
            return
        # A write from the UI thread *during* a render must not schedule another
        # render. stdout/stderr and the loggers are routed into the log pane, so a
        # single stray write from the draw path (a `logger.warning`, a stray
        # `print`) would otherwise self-sustain:
        # render → write → wake → drain → render → …, pegging a core while the
        # UI still responds. The line is not lost — it stays queued and the next
        # pump drains it; it just no longer causes the frame that re-emits it.
        # Only the UI thread is skipped: a worker racing a render is exactly the
        # case this method exists to serve, and must still wake it.
        if self._rendering and threading.get_ident() == self._ui_thread_ident:
            return
        with self._wake_lock:
            if self._wake_pending:
                return
            self._wake_pending = True
        self.panel.call_on_main_thread(self._on_pump_wake)

    def _on_pump_wake(self) -> None:
        """Main thread: clear the pending flag BEFORE draining so a producer that
        enqueues mid-drain re-arms a fresh wake (never a lost update), then drain
        and render if anything changed."""
        with self._wake_lock:
            self._wake_pending = False
        if self._pump_monitoring():
            self._pump_render()

    def _pump_render(self) -> None:
        """Render a pump-driven frame with the self-feeding guard raised, so
        output written from the draw path cannot schedule the next frame. Only
        the pump's own renders need this: a handler-triggered render that writes
        schedules at most one wake, and that wake lands here, where the chain
        stops."""
        self._rendering = True
        try:
            self.panel.render()
        finally:
            self._rendering = False

    def _any_pane_loading(self) -> bool:
        return any(self.pane(n).get("loading") for n in ("left", "right"))

    def _loading_tick(self) -> bool:
        """Transient tick, registered only while a listing is in flight in
        event-driven mode: reveals the "Loading…" indicator at the delay
        threshold and installs a completed listing. Unregisters (returns False)
        once no pane is loading, so it never runs at idle."""
        if self._pump_monitoring():
            self._pump_render()
        return self._any_pane_loading()

    def _process_reload_queue(self) -> bool:
        reloaded = False
        while True:
            try:
                pane_name = self.reload_queue.get_nowait()
            except queue.Empty:
                break
            if self._handle_reload_request(pane_name):
                reloaded = True
        return reloaded

    def _handle_reload_request(self, pane_name: str) -> bool:
        """Reload one pane's file list while preserving user context: keep the
        cursor on the same file if it survives, otherwise on the row that took
        its place (:meth:`_apply_cursor_anchor`), and hold the scroll offset
        where it can still show it.

        Re-lists with ``keep_visible``: the pane nobody asked to reload keeps
        showing its entries throughout, and the result is dropped outright unless
        it differs from them (see ``_listing_unchanged``). Most reloads reaching
        here change nothing on screen — macOS reports a metadata-only write
        (xattr, permissions) as an ordinary "modified" event, so merely opening a
        file in an app fires one (#239).

        Returns True if a re-list was started, False for an unknown pane name."""
        if pane_name == "left":
            pane = self.pm.left_pane
        elif pane_name == "right":
            pane = self.pm.right_pane
        else:
            return False

        # A virtual (search-results) pane isn't a directory listing — a
        # filesystem event on its old watched root must not re-list and blow the
        # result set away. Monitoring is effectively suspended while it is virtual;
        # a mutating op reconciles it explicitly via _relist, which rebuilds the
        # result set in memory rather than reading a directory.
        if pane.get("virtual"):
            return False

        # A listing is already in flight for this pane (a navigation, a sort, a
        # post-operation refresh). It will install contents at least as fresh as
        # this request, and superseding it would throw away the cursor placement
        # its on_ready carries — landing on the child you came up from, say.
        if pane.get("loading"):
            return False

        anchor = self._cursor_anchor(pane)

        def restore(pane: dict) -> None:
            self._apply_cursor_anchor(pane, anchor)

        # Always on a worker, local or remote, so a reload nobody asked for can
        # never block the tick. ``restore`` runs on the UI thread when the result
        # lands — and only if it lands: a result matching what the pane already
        # shows is dropped, leaving the cursor and scroll exactly where the user
        # put them.
        self._list_pane(pane_name, on_ready=restore, keep_visible=True)
        return True

    # --- state ---------------------------------------------------------------

    def active_pane(self) -> dict:
        return self.pm.get_current_pane()

    def pane(self, name: str) -> dict:
        return self.pm.left_pane if name == "left" else self.pm.right_pane

    def _archive_pins(self):
        """The archive files the panes are inside, for the archive cache. Called
        from the cache's reaper thread, so it only reads (issue #516)."""
        for name in ("left", "right"):
            archive = get_member_archive_path(self.pane(name).get("path"))
            if archive is not None:
                yield f"shown in the {name} pane", archive

    def counts(self, pane: dict) -> tuple[int, int]:
        """(dirs, files) in a pane, read from the file-info cache.

        The footer asks every frame, and the count walks the whole listing —
        a stringified path and a dict lookup per entry, a few milliseconds a
        frame in a large directory — so the answer is kept until the pane's
        ``files`` or ``file_info`` is replaced (a listing replaces both, never
        edits them in place) or changes length."""
        files = pane["files"]
        info = pane.get("file_info", {})
        memo = self._counts_memo.get(id(pane))
        if (memo is not None and memo[0] is files and memo[1] is info
                and memo[2] == (len(files), len(info))):
            return memo[3]
        dirs = sum(1 for f in files if info.get(str(f), {}).get("is_dir"))
        result = (dirs, len(files) - dirs)
        self._counts_memo[id(pane)] = (files, info, (len(files), len(info)), result)
        return result

    def disk_free_total(self, pane: dict) -> tuple[int, int] | None:
        """``(free_bytes, total_bytes)`` for the pane's filesystem, or ``None``
        when the path is remote (S3/SCP) or the filesystem can't be queried
        (e.g. the directory was just deleted, or it's a browsed archive).

        Cached per path with a short TTL (:data:`DISK_USAGE_TTL`): the footer
        calls this every frame, and an uncached ``statvfs`` per draw would be
        wasteful and could stall on a slow network mount."""
        path = pane["path"]
        if path.is_remote():
            return None
        key = str(path)
        now = time.monotonic()
        cached = self._disk_usage_cache.get(key)
        if cached is not None and now - cached[0] < DISK_USAGE_TTL:
            return cached[1]
        try:
            usage = shutil.disk_usage(key)
            result = (usage.free, usage.total)
        except OSError:
            # Expected/benign for a display-only readout (missing path, archive
            # URI, unsupported filesystem): fall back to showing nothing.
            result = None
        self._disk_usage_cache[key] = (now, result)
        return result

    def log_info(self, message: str) -> None:
        """Append a line to the log pane in the theme's primary text color. The
        color is left unset so the LogView resolves it to ``theme.text`` at draw
        time — the whole log then tracks the active theme (green on a monochrome
        theme, dark on a light one) and recolors on a theme switch, instead of a
        fixed near-white that clashes with monochrome themes like Phosphor.

        For what the user is told; a failure the user should notice goes to
        :meth:`log_warning` or :meth:`log_error` instead, and a diagnostic for
        a developer to a logger (``doc/dev/LOGGING_SYSTEM.md``)."""
        self._log_user(self._LOG_INFO_SOURCE, message)

    def log_warning(self, message: str) -> None:
        """Like :meth:`log_info`, for an operation the user asked for that
        cannot be done here or was only partly done (a read-only archive, no
        program configured, some items failed). In red, and while the log is
        out of view (XeFM Pocket's Activity screen) on the status line too."""
        self._log_user(self._LOG_USER_WARNING_SOURCE, message)

    def log_error(self, message: str) -> None:
        """Like :meth:`log_warning`, for an operation the user asked for that
        failed (an OSError, a command that would not start, a save that did
        not happen)."""
        self._log_user(self._LOG_USER_ERROR_SOURCE, message)

    def _log_user(self, source: str, message: str) -> None:
        queue_ = getattr(self, "_log_queue", None)
        if queue_ is not None and threading.current_thread() is not self._ui_thread:
            # A file operation logs every file from its worker. LogView is not
            # thread-safe: an append that trims the buffer while the UI thread
            # draws it raised in the draw — inside a background task's tick, which
            # PuiKit then dropped, so the task never released the queue (#620).
            queue_.put((source, message))
            self._wake_pump()
            return
        self._append_log(source, message)

    def _log_op_summary(self, verb: str, result: dict) -> None:
        """The one-line summary of a finished file operation: a warning when
        something in it failed."""
        failed = result.get("failed") or result.get("errors")
        (self.log_warning if failed else self.log_info)(format_op_summary(verb, result))

    def _log_result(self, result) -> None:
        """Log the (success, message) a FileListManager action returns."""
        if isinstance(result, tuple) and len(result) == 2 and result[1]:
            self.log_info(result[1])

    def _sync_active(self) -> None:
        self.left_view.active = self.pm.active_pane == "left"
        self.right_view.active = self.pm.active_pane == "right"
        # The Panel's focus follows down to the active pane's list: a scroll
        # with no position (a gamepad's stick, PuiKit) goes there.
        _focus_down(self.panel, self._active_view())
        # The preview is not a pane to work in: making its side active —
        # Tab, a click, focus_left / focus_right — closes it.
        if getattr(self, "_quick_view", None) is not None \
                and self.pm.active_pane == self._quick_view_side:
            self._close_quick_view()

    # --- quick view (#569) ---------------------------------------------------

    _quick_view = None

    #: Actions aimed at the other pane, refused while quick view stands in for
    #: it: the target directory would be one that is not on screen.
    _OTHER_PANE_ACTIONS = frozenset({
        "copy_files", "move_files", "sync_current_to_other",
        "sync_other_to_current", "compare_selection", "diff_files",
        "diff_directories",
    })

    def quick_view(self) -> None:
        """Toggle the inactive pane into a preview of the active pane's cursor
        item (:mod:`xefm.quick_view`). The inactive pane's own directory,
        cursor and selection are untouched, and come back when it closes."""
        if self._quick_view is not None:
            self._close_quick_view()
            self.log_info(_tr.message("log.quick_view.quick_view_closed"))
            return
        side = "right" if self.pm.active_pane == "left" else "left"
        view = QuickView(self.panel)
        column = LayoutView(VSplit(Item(view, weight=1, hints={"surface": "content"})))
        if side == "left":
            self._quick_view_saved = self.pane_splitter.first
            self.pane_splitter.first = column
        else:
            self._quick_view_saved = self.pane_splitter.second
            self.pane_splitter.second = column
        self._quick_view = view
        self._quick_view_side = side
        self._quick_view_follow()
        self.log_info(_tr.message("log.quick_view.quick_view_or_esc_closes_it", keys_label=self._keys_label('quick_view')))

    def _close_quick_view(self) -> None:
        view = self._quick_view
        if view is None:
            return
        view.close()
        if self._quick_view_side == "left":
            self.pane_splitter.first = self._quick_view_saved
        else:
            self.pane_splitter.second = self._quick_view_saved
        self._quick_view = None
        self._quick_view_saved = None

    def _quick_view_follow(self) -> None:
        """Tell the preview where the cursor is; it decides whether that is
        news. Called after every event the file list handles."""
        view = self._quick_view
        if view is None:
            return
        pane = self.active_pane()
        entry = self._focused_entry()
        info = (pane.get("file_info") or {}).get(str(entry)) if entry else None
        view.follow(entry, info)

    def _on_click(self, pane_name: str, index: int,
                  modifiers: frozenset = frozenset(), clicks: int = 1) -> None:
        """A FilePane was left-clicked: make it active and move the cursor.

        ``index`` is ``-1`` when the click landed past the last row — the empty
        space below a short listing, or anywhere in a pane showing an empty
        directory. The pane still becomes the active one, which is what the
        click was asking for; the cursor stays where it is, there being no row
        to put it on (issue #371).

        On a row, the mouse maps onto XeFM's cursor-and-marks model (#589):

        - a plain click moves the cursor and leaves the marks alone — marks are
          deliberate, often built up over a while, and a stray click must not
          wipe them;
        - Cmd-click (Ctrl-click off macOS; on the Mac, Control-click is the
          secondary click) toggles that row's mark;
        - Shift-click marks every row from the anchor — the last plain or
          Cmd/Ctrl-clicked row, else the cursor — to this one, adding to the
          marks as every other way of marking does;
        - a plain double-click opens what the row holds, as Enter does;
        - in selection mode (#1155) a plain click - a tap - toggles the row's
          mark instead, or marks the span up to it when the range is armed
          (:meth:`_selection_tap`)."""
        self.pm.active_pane = pane_name
        self._sync_active()
        if index < 0:
            pane = self.active_pane()
            if not pane["files"] and self._storage_notice(str(pane["path"])):
                self._explain_storage_access()   # what the pane says to tap
            return
        pane = self.active_pane()
        toggle = bool({"cmd", "ctrl"} & set(modifiers))
        if "shift" in modifiers:
            self._mark_span(pane, pane.get("_click_anchor"), index)
            return
        if not toggle and self.selecting(pane):
            # Selection mode (#1155): each tap marks, a double tap included;
            # nothing opens until the mode is done.
            self._selection_tap(pane, index)
            return
        pane["focused_index"] = index
        pane["_click_anchor"] = index
        if toggle:
            self._toggle_mark(pane, index)
            return
        if clicks == 2:
            self._open(pane)

    def _on_middle_click(self, pane_name: str, index: int) -> None:
        """Middle-click on a directory row opens it in the other pane — the
        two-pane reading of "open in a new tab"."""
        pane = self.pane(pane_name)
        files = pane["files"]
        if not 0 <= index < len(files):
            return
        entry = files[index]
        info = pane.get("file_info", {}).get(str(entry), {})
        if not info.get("is_dir") or entry.name == "..":
            return
        other_name = "right" if pane_name == "left" else "left"
        other = self.pane(other_name)
        self.pm.active_pane = other_name
        self._sync_active()
        self._go_to_dir(other, entry, None)
        self.panel.render()

    def _on_nav_button(self, pane_name: str, step: str) -> None:
        """The mouse's back / forward buttons, over a pane: step that pane
        through the directories it has shown."""
        self.pm.active_pane = pane_name
        self._sync_active()
        if step == "back":
            self.go_back()
        else:
            self.go_forward()

    # --- back / forward (#589) ---------------------------------------------

    #: How many directories each pane remembers to step back through.
    _BACK_MAX = 100

    def go_back(self) -> None:
        """Step the active pane back to the directory it showed before, the
        way a browser's Back does. Distinct from Backspace (the parent) and
        from H (any recent directory)."""
        self._step_history("_back", "_forward", "back")

    def go_forward(self) -> None:
        """Undo a :meth:`go_back`."""
        self._step_history("_forward", "_back", "forward")

    def _step_history(self, source: str, other: str, word: str) -> None:
        pane = self.active_pane()
        stack = pane.get(source) or []
        if not stack:
            self.log_info(_tr.message("log.step_history.nothing_back" if word == "back"
                                      else "log.step_history.nothing_forward"))
            return
        # The stacks move now, not when the listing lands, so a second press
        # before then steps on from here rather than repeating this one.
        target = stack.pop()
        here = pane.get("path")
        pane.setdefault(other, []).append(here)
        pane["_history_step"] = True
        # Land on the directory we came from when stepping back to its parent.
        focus = here.name if here is not None and str(here.parent) == str(target) else None

        def failed(p: dict) -> None:
            # Provisional, like any jump: a folder that is gone or cannot be
            # listed sends the pane back to what it showed. The entry led
            # nowhere, so it stays dropped; ``here`` goes back off the other
            # stack, since the step did not leave it.
            back_to = p.get(other) or []
            if back_to and back_to[-1] is here:
                back_to.pop()

        self._jump_pane_to(pane, target, log=None, select_name=focus,
                           follow_file=False, on_failed=failed)

    @staticmethod
    def _cursor_anchor(pane: dict):
        """Snapshot what the cursor is on — the focused row *and the rows around
        it*, in the order they are shown — so a re-list can put it back.

        The whole order goes in, not just the focused entry, because the focused
        entry may be precisely what the re-list will not find: it was the file
        just deleted, moved or renamed. What the cursor should then fall to is
        defined by the order the user was looking at, which only this snapshot
        still holds. Returns None when there is no cursor to restore — an empty
        pane, or one already blanked by a listing in flight."""
        files = pane.get("files") or []
        index = pane.get("focused_index", 0)
        if not files or not 0 <= index < len(files):
            return None
        return ([str(f) for f in files], index)

    def _apply_cursor_anchor(self, pane: dict, anchor) -> None:
        """Put the cursor back where :meth:`_cursor_anchor` found it.

        Exact when the focused entry is still listed. When it is gone the cursor
        walks the *old* order outward from it — the first surviving row below it,
        then the first above — which is the "next item" a delete should land on,
        and is right under any sort order. Guessing by name instead would only be
        right for a name-sorted pane, and this one may be sorted by size or date,
        or reversed. Falls back to the old row number when nothing around it
        survived, and to the top when the directory is now empty."""
        files = pane.get("files") or []
        if not files:
            pane["focused_index"] = 0
            pane["scroll_offset"] = 0
            return
        if anchor is None:
            return
        old, index = anchor
        row_of = {str(f): i for i, f in enumerate(files)}
        # Outward from the anchor: down first (the row that took its place),
        # then up, so the first survivor found is the nearest one below it.
        outward = list(range(index, len(old))) + list(range(index - 1, -1, -1))
        landing = next((row_of[old[j]] for j in outward if old[j] in row_of), None)
        pane["focused_index"] = (landing if landing is not None
                                 else min(index, len(files) - 1))
        self._scroll_to_focus(pane)

    def _scroll_to_focus(self, pane: dict) -> None:
        """Clamp the pane's scroll offset to a listing that may have shrunk, then
        pull the focused row back into view."""
        height = self._display_height()
        max_offset = max(0, len(pane.get("files") or []) - height)
        pane["scroll_offset"] = max(0, min(pane.get("scroll_offset", 0), max_offset))
        self.pm.adjust_scroll_for_focus(pane, height)

    def _relist(self, pane: dict, *, keep_cursor: bool = True, on_ready=None,
                keep_visible: bool = False) -> None:
        """Re-list ``pane`` **in place** — same directory, cursor held on the same
        file — on a worker thread (see ``_list_pane``), so a sort change, a filter
        change or a post-operation reload never blocks the UI on a slow mount.
        ``on_ready(pane)`` runs once the files are in place, on the UI thread;
        anything that reads the new listing (an item count, a cursor placed by
        name) belongs there, because ``pane['files']`` is empty from here until
        the result lands — and it runs *after* the cursor is restored, so a
        caller that places the cursor itself still wins.

        ``keep_cursor`` anchors the cursor to the focused **file** rather than to
        its row number (:meth:`_cursor_anchor`): the listing this re-reads is
        usually one an operation just changed, and a row number means something
        different once entries above it have come or gone. False is for the two
        callers that reset the cursor on purpose — :meth:`_refresh`, and a filter
        change reaching here through :meth:`_resort`.

        For a **virtual pane** (a search-results feed, an imported list) there
        is no directory to read: the flat listing is rebuilt from the set,
        re-reading each path's attributes on a worker thread
        (:meth:`_list_virtual`), and ``on_ready`` fires when it lands.

        ``keep_visible`` is :meth:`_list_pane`'s: the pane keeps its current
        rows until the re-read lands instead of going blank (a virtual pane
        always does).

        This is the "no directory change" sibling of :meth:`_refresh`, which adds
        the cursor reset and the history record a navigation needs."""
        if self._hold_if_hidden(pane):
            return
        anchor = self._cursor_anchor(pane) if keep_cursor else None

        def landed(p: dict) -> None:
            if keep_cursor:
                self._apply_cursor_anchor(p, anchor)
            if on_ready is not None:
                on_ready(p)

        virtual = pane.get("virtual")
        if virtual:
            self._list_virtual(pane, virtual, on_ready=landed)
            return
        self._list_pane(self._pane_name_of(pane), on_ready=landed,
                        keep_visible=keep_visible)

    def _list_virtual(self, pane: dict, virtual: dict, *, on_ready=None,
                      on_empty=None, on_result=None, load=None,
                      entries=None) -> None:
        """(Re)build a virtual pane's listing from ``virtual['results']`` on a
        worker thread — the virtual counterpart of :meth:`_list_pane`.

        Each path's attributes are read once, and that read is the existence
        check (:meth:`FileListManager.compute_virtual_listing`). That is N
        round trips for N rows, which on an ``ssh://`` or ``s3://`` list — or
        a long local one — is exactly what must not run on the UI thread. The
        pane keeps showing its rows while the worker runs, as a monitor reload
        does: nothing about it is navigating anywhere.

        Two callers, told apart by whether ``virtual`` is already the pane's:

        - **Entering** — a search feed or an imported list. The pane changes
          only once the listing lands, and only if at least one path survived;
          if none did, ``on_empty(result)`` runs instead and the pane is left
          as it was. Entering starts unfiltered, with no selection, cursor at
          the top.
        - **Refreshing** — after an operation. Paths found gone leave the set,
          so they do not come back on the next refresh; a result that lands
          after the pane left this set (⌫, a navigation) is dropped.

        A ``virtual`` entering with no ``root`` has one derived on the worker,
        from the paths that survived (:func:`xefm.path_list.common_root`) — a
        path that turned out not to exist must not drag the root up — or
        :data:`~xefm.name_key.WHOLE_PATH` where they share none.

        ``load()``, when given, runs first on the worker and returns the
        :class:`~xefm.path_list.Resolved` set to list in place of
        ``virtual['results']`` — for a source whose reading is itself I/O, such
        as a list file on a remote host. Its ``relative`` count and
        ``problems`` ride along in the result, with ``total``, the number of
        paths listed.

        ``entries`` — ``[(Path, attrs), …]`` a walk has already read (flat
        view) — are installed as they are, with no probe: the walk's own
        listings were the existence check.

        ``on_result(result)`` runs just before a listing is installed, for a
        caller that reports what was left out (``missing``, ``unreachable``);
        ``on_ready(pane)`` runs once the rows are in place. Both on the UI
        thread; so does ``on_empty(result)``."""
        if self._hold_if_hidden(pane):
            return
        pane_name = self._pane_name_of(pane)
        gen = pane["_load_gen"] = next(_LOAD_GENS)
        pane["_load_pending"] = True
        entering = pane.get("virtual") is not virtual
        # Snapshot every input: the worker must not read the pane dict.
        paths = list(virtual["results"])
        filter_pattern = "" if entering else pane.get("filter_pattern")
        sort_mode = pane["sort_mode"]
        sort_reverse = pane["sort_reverse"]
        rel_root = virtual.get("root")
        derive_root = entering and rel_root is None
        overlay = None if entering else self._sort_overlay(pane)

        def prepare(p: dict, result: dict) -> bool:
            if entering:
                if not result["survivors"]:
                    if on_empty is not None:
                        on_empty(result)
                    return False
                if derive_root:
                    virtual["root"] = result["root"]
                p["virtual"] = virtual
                p["filter_pattern"] = ""
                p["focused_index"] = 0
                p["scroll_offset"] = 0
                p["selected_files"].clear()
            elif p.get("virtual") is not virtual:
                return False
            self.flm.prune_virtual(virtual, result)
            if on_result is not None:
                on_result(result)
            return True

        def worker() -> None:
            listed, extra = paths, {}
            if load is not None:
                resolved = load()
                listed = resolved.paths
                extra = {"relative": resolved.relative,
                         "problems": list(resolved.problems)}
            read = {} if entries is None else {"entries": entries}
            result = self.flm.compute_virtual_listing(
                listed, filter_pattern=filter_pattern, sort_mode=sort_mode,
                sort_reverse=sort_reverse, rel_root=rel_root,
                derive_root=derive_root, overlay=overlay, **read)
            result["total"] = len(listed)
            result.update(extra)
            self._result_queue.put((pane_name, gen, result, on_ready,
                                    True, False, prepare))
            self._wake_pump()

        threading.Thread(target=worker, name=f"xefm-list-{pane_name}",
                         daemon=True).start()

    def _resort(self, pane: dict, *, keep_cursor: bool = True, on_ready=None) -> None:
        """Re-sort / re-filter ``pane`` from the snapshot its last listing left
        behind, without touching the filesystem — the path every sort and filter
        change takes.

        A sort change needs nothing the previous listing did not already read:
        the entry list and each entry's size, date and type are still in hand, so
        the new order is derived from that snapshot. That matters most where it
        used to hurt most — re-sorting a 1,680-entry directory on a NAS cost a
        full re-read (tens of seconds of per-file round trips, #183) to produce a
        list the pane could already have derived.

        **On a worker thread**, like every other listing. It used to land
        synchronously, because the work was microseconds of arithmetic over data
        in hand and landing on the tick avoided the blank-then-repopulate flicker
        of ``_relist``. A sort key can now come from a user's config
        (``SORT_KEYS``), which makes it arbitrary code run once per entry — a
        thing that must never be able to hold the UI thread. The flicker argument
        still holds and is answered differently: this posts its result the way a
        filesystem-monitor reload does, **without blanking the pane**, so the
        current rows stay on screen and stay actionable for the whole re-sort
        rather than the pane emptying. Unlike that reload it is never dropped as
        an unchanged redraw, because a caller waiting on ``on_ready`` — the filter
        path, reporting a count — must hear back even when the order is identical.

        Falls back to :meth:`_relist` when the pane has no snapshot (nothing
        listed yet, or the last listing failed), so behaviour is unchanged when
        there is nothing to reuse.

        ``keep_cursor`` holds the cursor on the *same file* across the reorder
        rather than the same row number. Callers that deliberately reset the
        cursor — a filter change, via ``FileListManager.set_filter`` — pass
        False. The file is the one focused when the sort was *asked for*: the old
        rows stay live while the worker runs, so a cursor moved in the meantime
        lands back on what the user was looking at when they pressed the key."""
        if self._hold_if_hidden(pane):
            return
        entries = pane.get("_listing_entries")
        if entries is None:
            self._relist(pane, keep_cursor=keep_cursor, on_ready=on_ready)
            return

        pane_name = self._pane_name_of(pane)
        gen = pane["_load_gen"] = next(_LOAD_GENS)
        pane["_load_pending"] = True

        # Snapshot every input: the worker must not read the pane dict, which the
        # UI thread owns and goes on mutating (cursor, selection) while it runs.
        filter_pattern = pane.get("filter_pattern")
        sort_mode = pane["sort_mode"]
        sort_reverse = pane["sort_reverse"]
        virtual = pane.get("virtual")
        rel_root = virtual.get("root") if virtual else None
        overlay = self._sort_overlay(pane)

        anchor = self._cursor_anchor(pane) if keep_cursor else None

        def landed(p: dict) -> None:
            if keep_cursor:
                self._apply_cursor_anchor(p, anchor)
            if on_ready is not None:
                on_ready(p)

        def worker() -> None:
            result = self.flm.recompute_from_snapshot(
                entries, filter_pattern=filter_pattern, sort_mode=sort_mode,
                sort_reverse=sort_reverse, rel_root=rel_root, overlay=overlay)
            self._result_queue.put((pane_name, gen, result, landed, True, False))
            self._wake_pump()

        threading.Thread(target=worker, name=f"xefm-sort-{pane_name}",
                         daemon=True).start()

    def _sort_overlay(self, pane: dict):
        """``(name, values, reverse)`` for the attribute sort put over
        ``pane``'s own, or None.

        An attribute sort holds for the directory it was chosen in, across
        re-reads of it, and is dropped the moment the pane is somewhere else —
        the pane's own sort mode, which it never replaced, applies again. The
        values are what the pane already has (``AttributeStore.snapshot``): a
        sort never waits for one, and a row without one goes last."""
        spec = pane.get("sort_overlay")
        if not spec:
            return None
        if spec["path"] != str(pane["path"]) or not attributes.is_known(spec["attr"]):
            pane["sort_overlay"] = None
            return None
        entries = pane.get("_listing_entries") or ()
        records = {str(p): a for p, a in entries}
        values = attributes.store_of(pane).snapshot(
            spec["attr"], [p for p, _a in entries], records)
        return (spec["attr"], values, spec["reverse"])

    def _refresh(self, pane: dict, *, on_ready=None) -> None:
        """Re-list ``pane`` after a directory change: reset the cursor, record
        history, and (re)list on a worker thread (see :meth:`_relist`).
        ``on_ready(pane)`` runs once the files are in place, for callers that then
        place the cursor by name.

        A **virtual pane** (a search-results feed) is rebuilt from its result set
        rather than re-listed, and keeps its cursor rather than resetting it —
        there is no directory here to have navigated to. This is the post-op
        reconciliation path — every existing ``self._refresh(pane)`` call site
        keeps working after a mutating op."""
        if pane.get("virtual"):
            # Nothing navigated: hold the cursor on its file, the way every other
            # post-operation reload does.
            self._relist(pane, on_ready=on_ready)
            return
        pane["focused_index"] = 0
        pane["scroll_offset"] = 0

        def landed(p: dict) -> None:
            # History is the list of directories the user has *been* in, and a
            # directory that could not be read is not one of them — recording it
            # before the listing landed put unreachable paths in the History
            # picker, where selecting one would fail all over again.
            if p.get("listing_ok", True):
                self._record_history_path(str(p["path"]))
            if on_ready is not None:
                on_ready(p)

        self._relist(pane, keep_cursor=False, on_ready=landed)

    def _apply_filter(self, pane: dict, pattern: str, *, on_count=None) -> None:
        """Set ``pane``'s filename filter and re-list it off the UI thread — the
        async counterpart of ``FileListManager.apply_filter`` (which stays as the
        synchronous API for non-UI callers).

        ``on_count(n)`` runs once the filtered listing is in place, with the
        number of visible items. A caller that reports the count must go through
        it: the count does not exist until the listing lands, so reading
        ``pane['files']`` straight after this call sees an empty pane."""
        self.flm.set_filter(pane, pattern)
        on_ready = None if on_count is None else (lambda p: on_count(len(p["files"])))
        # set_filter has just reset the cursor to the top, which a filter change
        # should do — so don't restore it over that.
        self._resort(pane, keep_cursor=False, on_ready=on_ready)

    def _seed_history(self) -> None:
        """Populate the recent-directory history from the persisted
        ``recent.directories`` (oldest first, so the History picker survives
        restarts, #220), then the two current pane directories, which thus become
        the most-recent entries."""
        self._history: list[str] = []
        for p in reversed(self.state_manager.load_recent_directories()):
            self._record_history_path(str(p))
        for p in (self.pm.left_pane["path"], self.pm.right_pane["path"]):
            self._record_history_path(str(p))

    def _record_history_path(self, path: str) -> None:
        """Append ``path`` to the recent-directory history, coalescing an
        immediate repeat (a same-directory refresh from create/rename doesn't add
        a duplicate) and capping the list length."""
        if not self._history or self._history[-1] != path:
            self._history.append(path)
            del self._history[:-_HISTORY_MAX]

    def _forget_history_path(self, path: str) -> bool:
        """Drop ``path`` from the recent-directory history (the History picker's
        remove key). Returns whether anything went, which is what tells the
        picker to drop the row.

        *Every* occurrence goes. ``_history`` keeps one entry per visit and the
        picker shows the de-duplicated view, so the single row the user is
        looking at stands for all of them — removing only the last would leave
        the row on screen, apparently untouched.

        Persisted immediately rather than at quit, where the rest of the history
        is written: a directory the user has just asked to forget must not come
        back because the session ended badly. It can still return on the next
        visit — this forgets where you have been, it does not blacklist.
        """
        remaining = [p for p in self._history if p != path]
        if len(remaining) == len(self._history):
            return False
        self._history = remaining
        try:
            self.state_manager.save_recent_directories(
                self._recent_dirs_most_recent_first(), _HISTORY_MAX)
        except Exception as e:
            self.log_error(_tr.message("log.forget_history_path.could_not_save_directory_history", e=e))
        self.log_info(_tr.message("log.forget_history_path.removed_from_history", path=path))
        return True

    def _recent_dirs_most_recent_first(self) -> list[str]:
        """The visited-directory history as a most-recent-first, de-duplicated
        list — the order the History picker shows and the form persisted to the
        state DB (``recent.directories``)."""
        seen: set[str] = set()
        out: list[str] = []
        for p in reversed(self._history):
            if p not in seen:
                seen.add(p)
                out.append(p)
        return out

    # --- actions -------------------------------------------------------------

    def _filer_handlers(self) -> dict:
        """The ``filer`` context's ``{action name: (handler, redraw)}`` table —
        what the long ``if/elif`` chain in ``dispatch`` used to be.

        ``redraw`` says what running the handler means for the screen: ``True``
        for an action that changes the panes and wants a repaint, ``False`` for
        one that hands off to a dialog, a viewer or another process and drives
        its own redraw, and ``None`` for the handful that decide per call and
        return the flag themselves.

        Built once per app and cached: the values are bound methods, so the table
        cannot live in :mod:`xefm.actions` alongside the action *metadata* — the
        registry describes what an action is, this says how this app performs it.
        """
        if self._handlers is None:
            self._handlers = {
                # --- application ---
                "quit": (self.confirm_quit, False),
                "quit_app": (lambda: self.confirm_quit(only_if_busy=True), False),
                "help": (self.show_help, False),
                "command_palette": (self.show_command_palette, False),
                "quick_view": (self.quick_view, True),
                "tasks": (self.show_tasks, False),
                "similar_scans": (self.show_similar_scans, False),
                "find_similar": (self.find_similar, False),
                "menu": (self.open_menu, None),
                "redraw": (lambda: None, True),
                "reread": (self.reread, False),
                "choose_layout": (self.choose_layout, False),
                "choose_extras": (self.choose_extras, False),
                "resolve_attribute": (self.resolve_attribute, False),
                "choose_keymap": (self.choose_keymap, False),
                "setup_gamepad": (self.setup_gamepad, False),
                # --- cursor ---
                "cursor_up": (self._act_cursor_up, True),
                "cursor_down": (self._act_cursor_down, True),
                "page_up": (self._act_page_up, True),
                "page_down": (self._act_page_down, True),
                "half_page_up": (lambda: self._act_half_page(-1), True),
                "half_page_down": (lambda: self._act_half_page(+1), True),
                "search_next": (lambda: self._act_search_again(+1), True),
                "search_prev": (lambda: self._act_search_again(-1), True),
                "cursor_top": (self._act_cursor_top, True),
                "cursor_bottom": (self._act_cursor_bottom, True),
                "cursor_next_selected": (
                    lambda: self._focus_adjacent_selected(self.active_pane(), +1), True),
                "cursor_prev_selected": (
                    lambda: self._focus_adjacent_selected(self.active_pane(), -1), True),
                # --- selection (reuses FileListManager) ---
                "toggle_select_down": (self._act_select_file, True),
                "toggle_select_up": (self._act_select_file_up, True),
                "toggle_select_in_place": (self._toggle_select_in_place, True),
                "select_range": (self._act_select_range, True),
                "selection_mode": (self._act_selection_mode, True),
                "selection_range": (self._act_selection_range, True),
                "toggle_select_files": (self._act_select_all_files, True),
                "toggle_select_items": (self._act_select_all_items, True),
                "select_all": (self._act_select_all, True),
                "unselect_all": (self._act_unselect_all, True),
                "select_by_pattern": (lambda: self.select_by_pattern(True), False),
                "unselect_by_pattern": (lambda: self.select_by_pattern(False), False),
                "select_same_extension": (self._act_select_same_extension, True),
                # --- navigation ---
                "switch_pane": (self._act_switch_pane, True),
                "open_item": (lambda: self._open(self.active_pane()), True),
                "go_parent": (lambda: self._go_parent(self.active_pane()), True),
                "go_root": (lambda: self._go_root(self.active_pane()), True),
                "new_tab": (self.new_tab, True),
                "open_in_new_tab": (self.open_in_new_tab, True),
                "close_tab": (self.close_tab, True),
                "next_tab": (self.next_tab, True),
                "prev_tab": (self.prev_tab, True),
                "flat_view": (self.flat_view, True),
                "nav_left": (self._act_nav_left, True),
                "nav_right": (self._act_nav_right, True),
                "focus_left": (lambda: self._activate_pane("left"), True),
                "focus_right": (lambda: self._activate_pane("right"), True),
                "sync_current_to_other": (self._act_sync_current_to_other, True),
                "sync_other_to_current": (self._act_sync_other_to_current, True),
                # --- listing ---
                "toggle_hidden": (self._act_toggle_hidden, True),
                "toggle_color_scheme": (self._cycle_theme, True),
                "quick_sort_name": (lambda: self._quick_sort("filename"), True),
                "quick_sort_size": (lambda: self._quick_sort("size"), True),
                "quick_sort_date": (lambda: self._quick_sort("timestamp"), True),
                "quick_sort_ext": (lambda: self._quick_sort("extension"), True),
                "sort": (self.show_sort_menu, False),
                "clear_filter": (self._act_clear_filter, True),
                "filter": (self.enter_filter, False),
                "isearch": (self.enter_isearch, False),
                # --- layout ---
                "adjust_pane_left": (
                    lambda: self._nudge(self.pane_splitter, -self._PANE_STEP), True),
                "adjust_pane_right": (
                    lambda: self._nudge(self.pane_splitter, +self._PANE_STEP), True),
                "reset_pane_boundary": (self._act_reset_pane_boundary, True),
                "adjust_log_up": (
                    lambda: self._nudge(self.content_splitter, -self._LOG_STEP), True),
                "adjust_log_down": (
                    lambda: self._nudge(self.content_splitter, +self._LOG_STEP), True),
                "reset_log_height": (self._act_reset_log_height, True),
                "increase_font_size": (lambda: self._step_font_size(+1), True),
                "decrease_font_size": (lambda: self._step_font_size(-1), True),
                "reset_font_size": (lambda: self._step_font_size(0), True),
                "scroll_log_up": (lambda: self.log.scroll_by(-1.0), True),
                "scroll_log_down": (lambda: self.log.scroll_by(+1.0), True),
                "scroll_log_page_up": (
                    lambda: self.log.scroll_by(-self._LOG_PAGE), True),
                "scroll_log_page_down": (
                    lambda: self.log.scroll_by(+self._LOG_PAGE), True),
                "copy_log_selection": (self.copy_log_selection, True),
                "copy_log_all": (self.copy_log_all, True),
                # --- dialogs and pickers ---
                "file_details": (self.file_details, False),
                "show_file_users": (self.show_file_users, False),
                "drives": (self.show_drives, False),
                "connect_server": (self.show_connect_server, False),
                "find_files": (self.show_search, False),
                "index_search": (self.index_search, False),
                "find_by_tag": (self.show_tag_search, False),
                "find_in_files": (self.show_content_search, False),
                "history": (self.show_history, False),
                "go_back": (self.go_back, False),
                "go_forward": (self.go_forward, False),
                "programs": (self.show_programs, False),
                "favorites": (self.show_favorites, False),
                "add_favorite": (self.add_favorite, False),
                "context_menu": (self.context_menu, False),
                "context_menu_dir": (self.context_menu_dir, False),
                "jump_to_path": (self.jump_to_path, False),
                "compare_selection": (self.compare_selection, False),
                # --- opening things ---
                "open_with_os": (self.open_with_os, False),
                "open_with": (self.open_with, False),
                "reveal_in_os": (self.reveal_in_os, False),
                "open_items_with_os": (self.open_items_with_os, False),
                "share_files": (self.share_files, False),
                "edit_file": (self.edit_file, False),
                "edit_files": (self.edit_files, False),
                "view_file": (self.view_file, False),
                "view_files": (self.view_files, False),
                "diff_files": (self.diff_files, False),
                "diff_directories": (self.diff_directories, False),
                "subshell": (self.subshell, False),
                "move_tab_left": (self.move_tab_left, False),
                "move_tab_right": (self.move_tab_right, False),
                "new_shell": (self.new_shell, False),
                "screens": (self.screens, False),
                "switch_screen": (self.switch_screen, False),
                "resume_agent": (self.resume_agent, False),
                "next_screen": (self.next_screen, False),
                "prev_screen": (self.prev_screen, False),
                "move_screen_left": (self.move_screen_left, False),
                "move_screen_right": (self.move_screen_right, False),
                "agent": (self.open_agent, False),
                "new_agent": (self.new_agent, False),
                "ask_agent": (self.ask_agent, False),
                "edit_config": (self.edit_config, False),
                "reload_config": (self.reload_config, False),
                "install_extension": (self.install_extension, False),
                "extensions": (self.show_extensions, False),
                "check_extension_updates": (self.check_extension_updates, False),
                "sync_python_packages": (self.sync_python_packages, False),
                "open_documentation": (self.open_documentation, False),
                "release_notes": (self.open_release_notes, False),
                "report_issue": (self.report_issue, False),
                "check_for_updates": (self.check_for_updates, False),
                "about": (self.show_about, False),
                "swap_displays": (self.swap_displays, False),
                "ssh_session": (self.ssh_session, False),
                "show_ssh_key": (self.show_ssh_key, False),
                # --- file operations ---
                "create_directory": (self.create_directory, False),
                "create_file": (self.create_file, False),
                "create_from_template": (self.create_from_template, False),
                "rename": (self.rename, False),
                "rename_in_editor": (self.rename_in_editor, False),
                "copy_names": (self.copy_names_to_clipboard, True),
                "clipboard_copy": (lambda: self.clipboard_put(cut=False), True),
                "clipboard_cut": (lambda: self.clipboard_put(cut=True), True),
                "clipboard_paste": (self.clipboard_paste, True),
                "clipboard_clear": (self.clipboard_clear, True),
                "clipboard_show": (self.clipboard_show, False),
                "copy_paths": (self.copy_paths_to_clipboard, True),
                "open_list_from_clipboard": (self.open_list_from_clipboard, True),
                "open_list_from_command": (self.open_list_from_command, False),
                "open_list_from_file": (self.open_list_from_file, True),
                "copy_files": (self.copy_files, None),
                "move_files": (self.move_files, None),
                "copy_files_to": (self.copy_files_to, None),
                "move_files_to": (self.move_files_to, None),
                "duplicate_files": (self.duplicate_files, None),
                "delete_files": (self.delete_files, None),
                "delete_permanently": (self.delete_permanently, None),
                "create_archive": (self.create_archive, None),
                "extract_archive": (self.extract_archive, None),
            }
        return self._handlers

    def dispatch(self, action: str | None) -> bool:
        """Apply an action to the active pane. Returns True if a redraw is needed."""
        if action is None:
            return False
        return self._run_action(_ctx.FILER, action)

    def _run_action(self, context: str, action: str,
                    ctx: "ActionContext | None" = None) -> bool:
        """Run one named action in one context, user definitions first.

        ``context`` is always ``filer`` today — the viewers own their surfaces
        and run their own handler tables, and user functions are accepted only
        in the file list for now (see :func:`xefm.user_api._build_action`). It is
        a parameter rather than a constant because widening either of those is
        the expected next step, and this is where it lands.

        A config's ``ACTIONS`` entry wins over the built-in of the same name only
        when it asked to (``'override': True``) — the registry has already
        refused it otherwise. The ``_invoking`` guard is what lets an overriding
        action reach the built-in it replaced: ``ctx.invoke('quit')`` from inside
        the user's ``quit`` finds its own name already running and falls through
        to the built-in rather than recurring. The guard lives on the app's own
        context object, so it holds however the caller reached here.

        Returns whether the screen needs a repaint.
        """
        user = _action_registry.resolve(context, action)
        # A config's action, or one of the user's agent skills (skill:<name>):
        # the built-ins carry no func.
        if (user is not None and user.func is not None
                and action not in self._user_ctx._invoking):
            ctx = ctx if ctx is not None else self._user_ctx
            self._user_ctx._invoking.add(action)
            try:
                run_guarded(f"action '{action}'", user.func, ctx)
            finally:
                self._user_ctx._invoking.discard(action)
            # A user action can change anything about the panes, and has no way
            # to say so — always repaint.
            return True

        handler, redraw = self._filer_handlers().get(action, (None, False))
        if handler is None:
            return False
        if self._quick_view is not None and action in self._OTHER_PANE_ACTIONS:
            # The other pane is a preview: its directory is hidden behind it,
            # so an operation aimed there would land somewhere not on screen.
            self.log_warning(_tr.message("log.run_action.quick_view_is_open_close_it_or_esc_to_wo", keys_label=self._keys_label('quick_view')))
            return True
        # Guarded like a user action, and for the same reason: a built-in
        # handler reads the config too, so a mistake there (#428) must cost one
        # logged traceback in the log pane, not the running file manager.
        result = run_guarded(f"action '{action}'", handler)
        return bool(result) if redraw is None else redraw

    # --- filer action handlers ------------------------------------------------
    #
    # One method per action that is more than a call to an existing one. They
    # stay small on purpose: the table above is meant to be read as the list of
    # what the file list can do, which only works while the entries are names.

    def open_menu(self) -> None:
        """The ``menu`` action: the menu bar, from the keyboard or a gamepad.
        While a control panel holds the bar's place, it opens there; either way
        the bar's first pulldown, ←/→ walking the bar."""
        panel = getattr(self, "_control_panel", None)
        if panel is not None and self._chrome_elsewhere and panel.open_menu():
            return
        self.menu_bar.open_menu()

    def _act_cursor_up(self) -> None:
        pane = self.active_pane()
        pane["focused_index"] = max(0, pane["focused_index"] - 1)

    def _act_cursor_down(self) -> None:
        pane = self.active_pane()
        last = max(0, len(pane["files"]) - 1)
        pane["focused_index"] = min(last, pane["focused_index"] + 1)

    def _act_page_up(self) -> None:
        pane = self.active_pane()
        pane["focused_index"] = max(0, pane["focused_index"] - 10)

    def _act_page_down(self) -> None:
        pane = self.active_pane()
        last = max(0, len(pane["files"]) - 1)
        pane["focused_index"] = min(last, pane["focused_index"] + 10)

    def _act_half_page(self, direction: int) -> None:
        """Vim's Ctrl-D / Ctrl-U: half the rows the pane shows."""
        pane = self.active_pane()
        step = max(1, self._display_height() // 2)
        last = max(0, len(pane["files"]) - 1)
        pane["focused_index"] = max(0, min(last, pane["focused_index"] + direction * step))

    def _act_search_again(self, direction: int) -> None:
        """Vim's n / N: the next (or previous) entry matching the last
        incremental search, wrapping at the ends, with the bar closed. The
        match is the bar's own (``find_matches``), so romaji still finds
        Japanese."""
        pattern = self._last_isearch_pattern
        if not pattern:
            self.log_info(_tr.message("log.act_search_again.no_previous_search"))
            return
        pane = self.active_pane()
        matches = self.flm.find_matches(
            pane, pattern, match_all=True, return_indices_only=True)
        if not matches:
            self.log_info(_tr.message("log.act_search_again.not_found", pattern=pattern))
            return
        cur = pane["focused_index"]
        if direction > 0:
            pane["focused_index"] = next((m for m in matches if m > cur), matches[0])
        else:
            pane["focused_index"] = next((m for m in reversed(matches) if m < cur),
                                         matches[-1])

    def _act_cursor_top(self) -> None:
        self.active_pane()["focused_index"] = 0

    def _act_cursor_bottom(self) -> None:
        pane = self.active_pane()
        pane["focused_index"] = max(0, len(pane["files"]) - 1)

    def _act_select_file(self) -> None:
        """SPACE: toggle the focused item, then move down."""
        self._log_result(self.flm.toggle_selection(
            self.active_pane(), move_cursor=True, direction=1))

    def _act_select_file_up(self) -> None:
        """``toggle_select_up``: toggle, then move up."""
        self._log_result(self.flm.toggle_selection(
            self.active_pane(), move_cursor=True, direction=-1))

    def _toggle_select_in_place(self) -> None:
        """The context menu's Select / Deselect, and ``toggle_select_in_place``
        (vifm's ``t``): toggle the item and leave the cursor on it. SPACE moves
        down so a run of presses marks a run of rows; a menu names one row, and
        stepping off it made the menu's subject look like the next one."""
        self._log_result(self.flm.toggle_selection(self.active_pane(), move_cursor=False))
        self.panel.render()

    def _act_select_range(self) -> None:
        """``select_range``: fill the span between the nearest marked item and the
        cursor (#266) — a Shift-click done with the keyboard, which is why its
        default key is Shift-SPACE.

        The cursor stays where it is: the item under it is the end of the span,
        not a step on the way. Deliberately a file-list action alone: an open
        search has no range key, because its cursor is a match and the span
        between a mark and a match is not something the search is talking about
        (see the isearch block of xefm/actions.py). Enter leaves the search with
        the cursor on the match, which is where this key applies."""
        self._log_result(self.flm.select_range(self.active_pane()))

    # --- selection mode: marking by touch (#1155) -----------------------------
    #
    # A pane's mode is kept in its pane data as the directory it was turned on
    # in, so leaving the directory ends it without a hook on every way of
    # leaving. It ends as well when the last mark goes once there were marks:
    # copy, move and delete clear the marks they acted on, and the job the mode
    # was for is then done.

    def selecting(self, pane: dict) -> bool:
        """Whether ``pane`` is in selection mode: a tap (a click) toggles a
        mark there, and the touch bar holds the selection's buttons. Ends the
        mode where it no longer holds (another directory, the marks gone)."""
        where = pane.get("_selection_mode")
        if where is None:
            return False
        if where != str(pane["path"]):
            self._end_selection(pane)
            return False
        if pane["selected_files"]:
            pane["_selection_marked"] = True
        elif pane.get("_selection_marked"):
            self._end_selection(pane)
            return False
        return True

    def _end_selection(self, pane: dict) -> None:
        for key in ("_selection_mode", "_selection_marked", "_selection_range"):
            pane.pop(key, None)

    def _act_selection_mode(self) -> None:
        """``selection_mode``: turn the active pane's selection mode on or off.
        Turning it off leaves the marks as they are: they are what the mode
        made, and the file operations still act on them."""
        pane = self.active_pane()
        if self.selecting(pane):
            self._end_selection(pane)
            return
        pane["_selection_mode"] = str(pane["path"])
        pane["_selection_marked"] = bool(pane["selected_files"])
        # The span of a range tapped first thing starts at the cursor.
        pane["_click_anchor"] = pane.get("focused_index", 0)

    def _act_selection_range(self) -> None:
        """``selection_range``: the next tap marks from the last marked item to
        the one tapped - the touch screen's Shift-click. Turns selection mode
        on first when it is off; pressed again, the range is called off."""
        pane = self.active_pane()
        if not self.selecting(pane):
            self._act_selection_mode()
        pane["_selection_range"] = not pane.get("_selection_range")

    def _mark_span(self, pane: dict, anchor, index: int) -> None:
        """Mark every row from ``anchor`` (the cursor when it is no row) to
        ``index``, adding to the marks, and put the cursor on ``index``."""
        files = pane["files"]
        if not isinstance(anchor, int) or not 0 <= anchor < len(files):
            anchor = pane.get("focused_index", index)
        lo, hi = sorted((anchor, index))
        for entry in files[lo:hi + 1]:
            if entry.name != "..":
                pane["selected_files"].add(str(entry))
        pane["focused_index"] = index

    def _toggle_mark(self, pane: dict, index: int) -> None:
        entry = pane["files"][index]
        if entry.name != "..":
            key = str(entry)
            if key in pane["selected_files"]:
                pane["selected_files"].discard(key)
            else:
                pane["selected_files"].add(key)

    def _selection_tap(self, pane: dict, index: int) -> None:
        """A tap (a plain click) on row ``index`` in selection mode: toggle its
        mark, or with the range armed, mark the span up to it. The cursor
        follows the finger, so the tapped row is where the keys act next."""
        if pane.pop("_selection_range", False):
            self._mark_span(pane, pane.get("_click_anchor"), index)
        else:
            self._toggle_mark(pane, index)
        pane["focused_index"] = index
        pane["_click_anchor"] = index
        self.selecting(pane)   # the last mark gone ends the mode

    def _act_select_all_files(self) -> None:
        """A: toggle selection of every file."""
        self._log_result(self.flm.toggle_all_files_selection(self.active_pane()))

    def _act_select_all_items(self) -> None:
        """``toggle_select_items``: toggle selection of every item (files + dirs)."""
        self._log_result(self.flm.toggle_all_items_selection(self.active_pane()))

    def _act_select_all(self) -> None:
        pane = self.active_pane()
        pane["selected_files"] = {str(f) for f in pane["files"]}

    def _act_unselect_all(self) -> None:
        self.active_pane()["selected_files"].clear()

    def _act_select_same_extension(self) -> None:
        self._log_result(self.flm.select_same_extension(self.active_pane()))

    def _act_switch_pane(self) -> None:
        self.pm.active_pane = "right" if self.pm.active_pane == "left" else "left"
        self._sync_active()

    def _activate_pane(self, name: str) -> None:
        # Unlike nav_left / nav_right, focusing the pane already active is a
        # no-op rather than a trip to the parent (#509).
        if self.pm.active_pane != name:
            self.pm.active_pane = name
            self._sync_active()

    def _act_nav_left(self) -> None:
        # Context-aware LEFT: from the right pane, move focus to the
        # left pane; already in the left pane, go to its parent directory.
        if self.pm.active_pane == "right":
            self.pm.active_pane = "left"
            self._sync_active()
        else:
            self._go_parent(self.active_pane())

    def _act_nav_right(self) -> None:
        # Context-aware RIGHT: from the left pane, move focus to the
        # right pane; already in the right pane, go to its parent directory.
        if self.pm.active_pane == "left":
            self.pm.active_pane = "right"
            self._sync_active()
        else:
            self._go_parent(self.active_pane())

    def _act_toggle_hidden(self) -> None:
        self.flm.show_hidden = not self.flm.show_hidden
        # _relist, not _list_pane: on a virtual (search-results) pane a raw
        # directory read would replace the result set with the search root's
        # listing while the pane still claimed to be a results view (#259).
        # The virtual-aware path keeps the set; the new flag applies to the
        # next real listing (the hidden filter never applies to a result set).
        self._relist(self.active_pane())
        self.log_info(_tr.message("log.hidden_files.shown") if self.flm.show_hidden else _tr.message("log.hidden_files.hidden"))

    def _act_clear_filter(self) -> None:
        pane = self.active_pane()
        if pane["filter_pattern"]:
            self._apply_filter(pane, "")
            self.log_info(_tr.message("log.act_clear_filter.filter_cleared"))
        else:
            self.log_info(_tr.message("log.act_clear_filter.no_filter_to_clear"))

    def _act_reset_pane_boundary(self) -> None:
        self.pane_splitter.fraction = 0.5

    def _act_reset_log_height(self) -> None:
        self.content_splitter.fraction = 1.0 - self._default_log_height()

    def _act_sync_current_to_other(self) -> None:
        # O = go to the other pane's location, landing the cursor there.
        pane = self.active_pane()
        other = self.pm.get_inactive_pane()
        other_hit = self._virtual_focused_entry(other)
        if other_hit is not None:
            # Other pane is a results view: its "location" is the highlighted
            # hit's directory, cursor on that file.
            self._go_to_dir(pane, other_hit.parent, other_hit.name)
            self.log_info(_tr.message("log.act_sync_current_to_other.go_to", other_hit=other_hit))
        elif pane.get("virtual"):
            # Standing on the results view: O behaves like a normal pane —
            # leave the results and open the other pane's directory (cursor
            # synced to the other pane's cursor).
            self._go_to_dir(pane, other["path"], self._focused_name(other))
            self.log_info(_tr.message("log.act_sync_current_to_other.go_to2", path=other['path']))
        elif pane["path"] == other["path"]:
            # Both panes already show the same directory: a second O moves
            # this pane's cursor onto the file the other pane is highlighting.
            self.pm.sync_cursor_to_other_pane(self.log_info)
        elif self.pm.sync_current_to_other(self.log_info):
            self._list_pane(self._pane_name_of(self.active_pane()))

    def _act_sync_other_to_current(self) -> None:
        # From the results pane, this reveals the highlighted result in the
        # *other* pane, keeping the results here. If instead the *other* pane
        # is the results view, there is nowhere to send a directory — block it.
        pane = self.active_pane()
        if self._reveal_result_other():
            pass
        elif self.pm.get_inactive_pane().get("virtual"):
            self.log_warning(_tr.message("log.act_sync_other_to_current.the_other_pane_is_a_search_results_view"))
        elif pane["path"] == self.pm.get_inactive_pane()["path"]:
            # Both panes already show the same directory: a second press
            # moves the other pane's cursor onto this pane's focused file.
            self.pm.sync_cursor_from_current_pane(self.log_info)
        elif self.pm.sync_other_to_current(self.log_info):
            self._list_pane(self._pane_name_of(self.pm.get_inactive_pane()))

    def _focus_adjacent_selected(self, pane: dict, direction: int) -> None:
        """Move the cursor to the nearest selected entry below (``+1``) or
        above (``-1``) the current position (#265). The cursor stays put — with
        a log line saying why — when there is no selected item that way; the
        pane widget auto-scrolls to the cursor whenever it moves."""
        files = pane["files"]
        selected = pane["selected_files"]
        idx = pane["focused_index"]
        span = (range(idx + 1, len(files)) if direction > 0
                else range(idx - 1, -1, -1))
        for i in span:
            if str(files[i]) in selected:
                pane["focused_index"] = i
                return
        if not selected:
            self.log_info(_tr.message("log.focus_adjacent_selected.no_selection"))
        else:
            self.log_info(_tr.message("log.no_selected_below") if direction > 0 else _tr.message("log.no_selected_above"))

    def _exit_virtual(self, pane: dict) -> None:
        """Drop a pane out of virtual (search-results) mode so a subsequent
        ``_refresh`` lists a real directory. Called by every navigation that sets
        a real ``pane['path']``; a no-op on a normal pane."""
        pane["virtual"] = None

    #: The pane state a provisional jump puts back when the destination turns
    #: out to be unreadable — everything the pane was showing, which is enough
    #: to restore it without reading the old directory again.
    _PANE_VIEW_KEYS = ("path", "virtual", "files", "file_info",
                       "_listing_entries", "focused_index", "scroll_offset",
                       "error")

    def _jump_pane_to(self, pane: dict, path: Path, *, log: str | None,
                      select_name: str | None = None,
                      follow_file: bool = True,
                      on_failed=None) -> None:
        """Send ``pane`` to ``path`` — the move behind every picker that names a
        directory the user cannot see: favorites, drives, history.

        The destination is not probed first. Probing is what made the pickers
        themselves slow to open (#430), and it would be the wrong place for the
        wait anyway. So the move is **provisional**: the pane goes to ``path``,
        the directory is read on a worker thread like any other, and if it
        cannot be read the pane goes back to exactly what it was showing —
        directory, entries, cursor and all, with no second read, because the
        listing it had was never thrown away.

        Without that, picking a favorite that is gone left the pane parked on a
        path that was never there: no entries, no way to tell why, and a
        filesystem watcher working its way down a retry ladder against it. The
        one line the user gets now is the listing's own ("Directory not found:
        …"), which is the whole story.

        ``log`` is the line to write once the move has actually happened
        (None: nothing). ``select_name`` lands the cursor on that entry instead
        of where the pane last left it — a favorite that names a file.

        A ``path`` that turns out to be a file is taken the same way: the pane
        goes to its directory and lands on it. That is how a favorite written in
        ``FAVORITES`` can name a file (#525) without anything being
        probed up front — the listing that would have shown it is the probe.
        ``follow_file=False`` refuses a file like any other unreadable path —
        Back and Forward, whose entries were directories when they were made.

        Nothing about a jump that failed is recorded: Back / Forward, History
        and 'directory_changed' all wait for a listing that succeeded
        (``_fire_directory_changed``). ``on_failed(pane)`` runs after the pane
        is restored, for a caller with state of its own to put back.
        """
        before = {k: pane.get(k) for k in self._PANE_VIEW_KEYS}
        # Copied, not referenced: the clear() below empties the very set the
        # pane holds, so a restore has to have its own.
        marked = set(pane["selected_files"])
        self._remember_cursor(pane)
        self._exit_virtual(pane)
        pane["path"] = path
        pane["selected_files"].clear()
        if select_name is None and follow_file:
            pane["_lands_on_file"] = True

        def landed(p: dict) -> None:
            if p.get("listing_ok", True):
                if log is not None:
                    self.log_info(log)
                if select_name:
                    self._select_by_name(p, select_name)
                else:
                    self._restore_remembered_cursor(p)
            elif (p.get("listing_not_dir") and select_name is None
                  and follow_file):
                # A file: go to where it is and land on it. The pane is restored
                # first so that, should the directory fail too, it goes back to
                # what it was showing and not to the file.
                p.update(before)
                p["selected_files"].update(marked)
                self._jump_pane_to(p, path.parent, log=log, select_name=path.name,
                                   on_failed=on_failed)
                return
            else:
                # The navigation did not happen — so nothing about it happened,
                # marked files included. compute_listing has already said why,
                # in one line, and nothing is added to it here.
                p.update(before)
                p["selected_files"].update(marked)
                if on_failed is not None:
                    on_failed(p)
            self.panel.render()

        self._refresh(pane, on_ready=landed)
        self.panel.render()

    def _open(self, pane: dict) -> None:
        files = pane["files"]
        if not files:
            return
        entry = files[pane["focused_index"]]
        # A 'file_open' hook sees the entry before XeFM decides what to do with
        # it and may claim it by returning True — which is how a config routes
        # one file type somewhere of its own without touching FILE_ASSOCIATIONS.
        # Directories are excluded: entering one is navigation, not opening.
        try:
            if _hooks.get("file_open") and not entry.is_dir():
                if _hooks.fire("file_open", self._user_ctx, path=entry):
                    return
        except Exception as exc:
            self.log_error(_tr.message("log.open.cannot_open", name=entry.name, exc=exc))
            return
        try:
            if entry.is_dir():
                self._remember_cursor(pane)  # remember where we were in this dir
                self._exit_virtual(pane)  # entering a dir leaves the result set
                pane["path"] = entry
                self._refresh(pane, on_ready=self._restore_remembered_cursor)
                self.log_info(_tr.message("log.open.entered", name=entry.name))
            elif (self._readable_archive_format(entry.name) and not self._is_archive(entry)
                  and not get_builtin_handler_for_file(entry.name)[0]):
                # A recognised archive file with no 'enter' rule of its own (a
                # rule can say 'viewer' or None for an .apk, #776, and _enter_file
                # browses it the same way for 'navigate'): browse it as a virtual
                # directory via
                # its archive:// URI. The listing/navigation machinery then treats
                # it like any other (remote) directory — ArchivePathImpl backs
                # iterdir/is_dir/read_bytes and returns the real containing dir as
                # its parent, so "up" exits the archive on its own. Nested archives
                # (already inside one) are skipped: the backend can't open an
                # archive from within an archive.
                self._remember_cursor(pane)  # remember the archive file's cursor
                self._exit_virtual(pane)
                pane["path"] = Path(f"archive://{entry.absolute()}#")
                self._refresh(pane, on_ready=self._restore_remembered_cursor)
                self.log_info(_tr.message("log.open.entered_archive", name=entry.name))
            else:
                # A plain file. Enter is the *casual* open: it stays inside XeFM
                # (``open_with_os`` is the one that hands off to another app), so
                # a FILE_ASSOCIATIONS 'enter' rule selects a built-in handler
                # or an action rather than a program to launch.
                self._enter_file(pane, entry)
        except Exception as exc:
            self.log_error(_tr.message("log.open.cannot_open", name=entry.name, exc=exc))

    def _enter_file(self, pane: dict, entry) -> None:
        """Handle Enter on a plain file, inside XeFM.

        An ``enter`` rule in FILE_ASSOCIATIONS picks the handler: ``'viewer'``
        for the built-in viewer, ``'navigate'`` to browse the file as an
        archive (for one whose name XeFM does not recognise; the archive cache
        then tells the format from its bytes, #776), ``'list'`` to open it as a file
        list (an ``.m3u8`` playlist, a ``.lst``), an action to run on it
        (``{'action': 'preview.show'}``, an extension's), or ``None`` to do
        nothing.

        With no rule, the default stands: the built-in viewer — the same one V
        uses, which routes *.md to the Markdown renderer and shows a
        placeholder for binaries (issue #212). A file inside a
        password-protected zip prompts for the password first (#180).
        """
        # A Finder saved search (Smart Folder) is a query, not a document:
        # Enter runs it (#579).
        if getattr(entry, "suffix", "") == ".savedSearch" and os_index.engine() == "Spotlight":
            self._open_saved_search(pane, entry)
            return
        # A reference in an .xft tree that points at a directory goes there:
        # wrapping the real directory inside the tree would turn a snapshot
        # into a live view (#573).
        target = entry.target()
        if target is not None:
            try:
                is_dir = target.is_dir()
            except Exception:  # noqa: BLE001 — unreachable: open it as a file
                is_dir = False
            if is_dir:
                self._go_to_dir(pane, target, None)
                self.log_info(_tr.message("log.enter_file.go_to", target=target))
                return
        # A .xft file is entered like an archive, whatever FILE_ASSOCIATIONS
        # says: the extension means nothing else, and a config written before
        # it existed has no rule for it.
        if xft.is_tree_file(entry.name) and not xft.is_xft_path(entry):
            self._remember_cursor(pane)
            self._exit_virtual(pane)
            pane["path"] = Path(xft.uri_for(entry.absolute()))
            self._refresh(pane, on_ready=self._restore_remembered_cursor)
            self.log_info(_tr.message("log.enter_file.opened", name=entry.name))
            self._watch_xft()
            return
        configured, handler = get_builtin_handler_for_file(entry.name)
        if configured and handler is None:
            self.log_warning(_tr.message("log.enter_file.nothing_configured_to_open", name=entry.name))
            return
        if configured and handler not in BUILTIN_HANDLERS:
            # An action: an extension's ('preview.show') or a built-in one,
            # aimed at this entry alone. The rule was resolved against the
            # registry, so the action exists.
            if self._run_action_on(pane, handler, [entry]):
                self.panel.render()
            return
        if handler == "navigate" and not self._is_archive(entry):
            self._remember_cursor(pane)
            self._exit_virtual(pane)
            pane["path"] = Path(f"archive://{entry.absolute()}#")
            self._refresh(pane, on_ready=self._restore_remembered_cursor)
            self.log_info(_tr.message("log.enter_file.entered_archive", name=entry.name))
            return
        if handler == "list":
            self._open_list_files(self._pane_name_of(pane), [entry])
            return
        # Nothing built in can render this: warn in the log rather than spending
        # a full-screen viewer on a placeholder. Images are binary but the image
        # viewer renders them, and a rich renderer likewise claims its type even
        # when binary — so both bypass this guard.
        if handler != "viewer" and rich_renderer_for(entry) is None \
                and not is_image_file(entry) and not document_text.handles(entry) \
                and looks_binary(entry):
            self.log_warning(self._no_builtin_viewer_message(entry))
            return
        self._ensure_archive_password(entry, lambda: self._open_viewer(entry, pane))

    def _run_action_on(self, pane, action: str, entries) -> bool:
        """Run ``action`` on exactly ``entries``: the files a FILE_ASSOCIATIONS
        rule resolved to it.

        An action reads the selection (``ctx.pane.selected()``, a built-in's
        marked files) and falls back to the cursor only when nothing is
        marked. So while it runs the selection is those entries alone: the
        one under the cursor for Enter, or one batch of the files an open,
        view or edit action resolved to it, which may not include the
        cursor's. The marks are
        put back afterwards, unless the action changed the selection itself.
        Returns whether to repaint."""
        marked = pane["selected_files"]
        scoped = {str(e) for e in entries}
        pane["selected_files"] = set(scoped)
        try:
            return self._run_action(_ctx.FILER, action)
        finally:
            if pane["selected_files"] == scoped:
                pane["selected_files"] = marked

    @staticmethod
    def _no_builtin_viewer_message(entry) -> str:
        """Warning for a file XeFM has no built-in way to display.

        Names the key actually bound to ``open_with_os`` rather than assuming
        one — that binding is configurable, and the desktop cases add a chord the
        terminal cannot have. Says nothing about a key at all when the action is
        unbound.
        """
        keys = keys_label_for_action("open_with_os")
        if keys:
            return _tr.message("log.no_viewer.press", name=entry.name, keys=keys)
        return _tr.message("log.no_viewer.bind", name=entry.name)

    def _go_parent(self, pane: dict) -> None:
        # From a virtual pane, "up" leaves the result set and lists the search
        # root (pane['path'] still holds it). A list opened from a directory
        # lands back on the row it was opened from — the list file, so walking a
        # folder of lists is up, down, Enter; otherwise the cursor lands
        # generically.
        virtual = pane.get("virtual")
        if virtual:
            back_to = virtual.get("return_to")
            self._exit_virtual(pane)

            def land_on_origin(p: dict) -> None:
                for i, f in enumerate(p["files"]):
                    if f.name == back_to:
                        p["focused_index"] = i
                        break

            self._refresh(pane, on_ready=land_on_origin if back_to else None)
            self.log_info(_tr.message("log.go_parent.up_to", path=pane['path']))
            return
        parent = pane["path"].parent
        if str(parent) != str(pane["path"]):
            child_name = pane["path"].name
            self._remember_cursor(pane)  # remember the child's cursor for later
            pane["path"] = parent

            # Land the cursor on the directory we came from — once the listing is
            # in place (deferred for a remote pane that lists on a worker).
            def land_on_child(p: dict) -> None:
                for i, f in enumerate(p["files"]):
                    if f.name == child_name:
                        p["focused_index"] = i
                        break

            self._refresh(pane, on_ready=land_on_child)
            self.log_info(_tr.message("log.go_parent.up_to2", parent=parent))

    @staticmethod
    def _top_level_name(path, root) -> str | None:
        """The name of the branch directly under ``root`` that ``path`` sits in,
        so a jump to the root can land the cursor the way ``go_parent`` lands on
        the child it came from. ``None`` when the walk never meets ``root``.

        The walk is bounded rather than trusting every backend's chain to
        terminate: this runs on the UI thread, and a path implementation whose
        parents never reach a fixed point would otherwise hang the app.
        """
        node = path
        for _ in range(256):
            parent = node.parent
            if str(parent) == str(node):
                return None
            if str(parent) == str(root):
                return node.name
            node = parent
        return None

    def _go_root(self, pane: dict) -> None:
        """Jump straight to the top of wherever the pane is.

        ``Path.anchor`` names that place for every backend — the drive root on
        Windows, ``/`` on POSIX, the bucket root on S3, the host root over SFTP
        — so the one behavior is right on every platform without a branch, which
        is what made the feature worth building in (#353) rather than leaving to
        a per-OS favorite.
        """
        path = pane["path"]
        root = Path(path.anchor)
        if not pane.get("virtual") and str(root) == str(path):
            self.log_info(_tr.message("log.go_root.already_at", root=root))
            return
        self._go_to_dir(pane, root, self._top_level_name(path, root))
        self.log_info(_tr.message("log.go_root.up_to", root=root))

    # --- folder tabs (#563) --------------------------------------------------

    def new_tab(self) -> None:
        """Open a new tab in the active pane at the place it shows, after the
        current one, cursor on the same row. A virtual pane's new tab is its
        directory: the results stay where they are, in their own tab."""
        side = self.pm.active_pane
        pane = self.pane(side)
        files = pane["files"]
        idx = pane["focused_index"]
        focus = files[idx].name if files and 0 <= idx < len(files) \
            and not pane.get("virtual") else None
        self._open_tab(side, pane["path"], focus=focus)

    def open_in_new_tab(self) -> None:
        """Open the directory under the cursor in a new tab of the active pane
        — the tab to go into it in, keeping this one where it is."""
        pane = self.active_pane()
        entry = self._focused_entry()
        info = (pane.get("file_info") or {}).get(str(entry)) if entry else None
        if entry is None or not (info or {}).get("is_dir"):
            self.log_warning(_tr.message("log.open_in_new_tab.open_in_new_folder_tab_put_the_cursor_on"))
            return
        self._open_tab(self.pm.active_pane, entry)

    def _open_tab(self, side: str, path, *, focus: str | None = None) -> None:
        pane = self.pane(side)
        self._remember_cursor(pane)
        tab = self.pm.new_pane(path, like=pane)
        self.pm.open_tab(side, tab)
        self._show_tab(side, focus=focus)
        n = len(self.pm.tabs[side])
        self.log_info(_tr.message("log.open_tab.new_tab_of", path=path, value=self.pm.tab_index[side] + 1, n=n))

    def close_tab(self) -> None:
        """Close the active pane's current tab and show the next one. A pane's
        only tab stays: a pane always shows something."""
        side = self.pm.active_pane
        pane = self.pane(side)
        if len(self.pm.tabs[side]) < 2:
            self.log_info(_tr.message("log.close_tab.this_is_the_pane_s_only_tab"))
            return
        self._remember_cursor(pane)
        self.pm.close_tab(side)
        self._show_tab(side)
        self.log_info(_tr.message("log.close_tab.closed_tab", tab_label=_tab_label(pane)))

    def close_tab_at(self, side: str, index: int) -> None:
        """Close tab ``index`` of ``side`` - its ``×`` in the strip. The
        current one closes as ``close_tab`` does; one out of view just goes.
        A pane's only tab stays."""
        tabs = self.pm.tabs[side]
        if not 0 <= index < len(tabs):
            return
        if index == self.pm.tab_index[side]:
            self.pm.active_pane = side
            self._sync_active()
            self.close_tab()
            return
        if len(tabs) < 2:
            return
        closed = tabs.pop(index)
        if index < self.pm.tab_index[side]:
            self.pm.tab_index[side] -= 1
        self.log_info(_tr.message("log.close_tab_at.closed_tab", tab_label=_tab_label(closed)))

    def move_tab_left(self) -> None:
        """``move_tab_left``: the active pane's current tab one place left."""
        self._move_tab(-1)

    def move_tab_right(self) -> None:
        """``move_tab_right``: the active pane's current tab one place right."""
        self._move_tab(+1)

    def _move_tab(self, delta: int) -> None:
        side = self.pm.active_pane
        index = self.pm.tab_index[side]
        self.pm.move_tab(side, index, index + delta)

    def next_tab(self) -> None:
        self._step_tab(+1)

    def prev_tab(self) -> None:
        self._step_tab(-1)

    def _step_tab(self, delta: int) -> None:
        side = self.pm.active_pane
        if len(self.pm.tabs[side]) < 2:
            self.log_info(_tr.message("log.step_tab.this_pane_has_one_tab_opens_another", keys_label=self._keys_label('new_tab')))
            return
        self.select_tab(side, self.pm.tab_index[side] + delta)

    def select_tab(self, side: str, index: int) -> None:
        """Show tab ``index`` of ``side`` (wrapping), and make that pane
        active — what a click on a tab means."""
        self.pm.active_pane = side
        self._sync_active()
        if index % len(self.pm.tabs[side]) == self.pm.tab_index[side]:
            return
        self._remember_cursor(self.pane(side))
        self.pm.select_tab(side, index)
        self._show_tab(side)

    def _show_tab(self, side: str, *, focus: str | None = None) -> None:
        """Put ``side``'s current tab on screen.

        A directory tab is re-read on the way in, keeping its rows on screen
        while it is (a monitor reload's ``keep_visible``): its directory went
        unwatched while hidden, and a file operation in the other pane may
        have changed it. A tab never listed yet — a new one, or one restored
        from the last session — is listed like a navigation. A virtual tab is
        re-read only if something asked it to be while it was hidden (see
        :meth:`_hold_if_hidden`); otherwise it is shown as it was left."""
        pane = self.pane(side)
        view = self.left_view if side == "left" else self.right_view
        view.pane = pane
        stale = pane.pop("_stale", False)
        if pane.get("virtual"):
            if stale or pane.get("_load_pending"):
                self._relist(pane)
            return
        if pane.get("_listing_entries") is None and not pane.get("files"):
            def landed(p: dict) -> None:
                if focus is not None:
                    self._select_by_name(p, focus)
                else:
                    self._restore_remembered_cursor(p)

            self._refresh(pane, on_ready=landed)
            return
        anchor = self._cursor_anchor(pane)
        self._list_pane(side, keep_visible=True,
                        on_ready=lambda p: self._apply_cursor_anchor(p, anchor))

    def _save_tabs(self) -> None:
        """Every pane's tabs — path, sort, filter — and which is current, for
        the next session. A virtual tab is saved as its directory."""
        for side in ("left", "right"):
            tabs = [{"path": str(t["path"]), "sort_mode": t["sort_mode"],
                     "sort_reverse": t["sort_reverse"],
                     "layout": t.get("layout"),
                     "extras": dict(t.get("extras") or {}),
                     "filter_pattern": t.get("filter_pattern", "")}
                    for t in self.pm.tabs[side]]
            self.state_manager.set_state(
                f"tabs.{side}", {"active": self.pm.tab_index[side], "tabs": tabs})

    def _restore_tabs(self, side: str, cmdline_provided: bool) -> None:
        """Rebuild ``side``'s saved tabs around its current one, which
        :meth:`_restore_one_pane` already restored. Nothing is read here: the
        others are listed the first time they are shown, so a tab on a remote
        host does not connect at startup. A pane opened on a directory from the
        command line opens that alone."""
        if cmdline_provided:
            return
        saved = self.state_manager.get_state(f"tabs.{side}", None)
        if not isinstance(saved, dict):
            return
        entries = saved.get("tabs")
        active = saved.get("active", 0)
        if (not isinstance(entries, list) or len(entries) < 2
                or not isinstance(active, int) or not 0 <= active < len(entries)):
            return
        current = self.pane(side)
        tabs = []
        for i, entry in enumerate(entries):
            if i == active:
                tabs.append(current)
                continue
            try:
                tab = self.pm.new_pane(Path(entry["path"]), like=current)
            except Exception:  # noqa: BLE001 — a bad entry costs that tab only
                continue
            mode = sort_keys.canonical(entry.get("sort_mode", tab["sort_mode"]))
            if sort_keys.is_known(mode):
                tab["sort_mode"] = mode
            tab["sort_reverse"] = bool(entry.get("sort_reverse", tab["sort_reverse"]))
            layout = entry.get("layout")
            tab["layout"] = layout if isinstance(layout, str) else None
            tab["extras"] = self._saved_extras(entry.get("extras"))
            tab["filter_pattern"] = entry.get("filter_pattern", "") or ""
            tabs.append(tab)
        self.pm.tabs[side] = tabs
        self.pm.tab_index[side] = next(i for i, t in enumerate(tabs) if t is current)

    # --- menus & dialogs -----------------------------------------------------

    def _build_menu(self) -> Menu:
        """The app menu model — one tree, realized as the macOS menu bar or an
        in-window strip. Items reuse the same callbacks the keymap and context
        menu drive, and ``checked``/``enabled`` predicates re-evaluate on open so
        the menu always mirrors live pane state."""
        def has_log_selection() -> bool:
            return bool(self.log.selection_text())

        def has_log_lines() -> bool:
            return bool(self.log.lines)

        # Shortcut hints are derived from the live keymap (§2.3) so menu labels
        # track user rebindings instead of drifting from hardcoded strings.
        sc = self._menu_shortcut
        fetches_code = updates.fetches_code()
        from xefm import screen_layout
        sort_menu = self._sort_menu()

        tabs_open = lambda: len(self.pm.tabs[self.pm.active_pane]) > 1  # noqa: E731
        file_menu = Menu(
            MenuItem(_tr.menu("file.open"), on_select=lambda: self._menu("open_item"),
                     when="entry", shortcut=sc("open_item")),
            # Which program opens it — XeFM's viewer, the text editor, the
            # system's choice — one level down: Open itself (Enter) is the one
            # reached for most, and File has to fit 23 rows with room for
            # MENU_ITEMS.
            MenuItem(_tr.menu("file.open_with"), submenu=Menu(
                MenuItem(_tr.menu("file.open_with.viewer"), on_select=self.view_file,
                         when="entry", shortcut=sc("view_file")),
                MenuItem(_tr.menu("file.open_with.text_editor"), on_select=self.edit_files,
                         when="entry", shortcut=sc("edit_files")),
                MenuItem(_tr.menu("file.open_with.default_app"), on_select=self.open_with_os,
                         when="entry", shortcut=sc("open_with_os")),
                MenuItem(_tr.menu("file.open_with.choose_app"), on_select=self.open_with,
                         when="entry", shortcut=sc("open_with")),
                title=_tr.menu("file.open_with"))),
            MenuItem(_tr.menu("file.details"), on_select=self.file_details, when="entry",
                     shortcut=sc("file_details")),
            MenuItem(_tr.menu("file.programs_using_it"), on_select=self.show_file_users,
                     when="entry", shortcut=sc("show_file_users")),
            # What the platform has no way to do is left out, not greyed
            # (#1155): a greyed item says "not now", and this is never.
            *([MenuItem(_tr.menu("file.reveal_in_file_manager"), on_select=self.reveal_in_os,
                        when="entry", shortcut=sc("reveal_in_os"))]
              if _has_os_file_manager() else []),
            # The share sheet is the platform's (PuiKit's os_share): none in a
            # terminal, so left out there as Reveal is where it has nothing.
            *([MenuItem(_tr.menu("file.share"), on_select=self.share_files,
                        when="entry", shortcut=sc("share_files"))]
              if self._can_share() else []),
            SEPARATOR,
            MenuItem(_tr.menu("file.new_folder"), on_select=self.create_directory, shortcut=sc("create_directory")),
            MenuItem(_tr.menu("file.new_file"), on_select=self.create_file, shortcut=sc("create_file")),
            MenuItem(_tr.menu("file.new_from_template"), on_select=self.create_from_template,
                     shortcut=sc("create_from_template")),
            MenuItem(_tr.menu("file.rename"), submenu=Menu(
                MenuItem(_tr.menu("file.rename.rename"), on_select=self.rename, when="entry",
                         shortcut=sc("rename")),
                MenuItem(_tr.menu("file.rename.rename_in_editor"), on_select=self.rename_in_editor,
                         when="entry", shortcut=sc("rename_in_editor")),
                title=_tr.menu("file.rename"))),
            MenuItem(_tr.menu("file.duplicate"), on_select=self.duplicate_files,
                     when="entry", shortcut=sc("duplicate_files")),
            MenuItem(_tr.menu("file.copy_to_other_pane"), on_select=self.copy_files,
                     when="entry", shortcut=sc("copy_files")),
            MenuItem(_tr.menu("file.move_to_other_pane"), on_select=self.move_files,
                     when="entry", shortcut=sc("move_files")),
            MenuItem(_tr.menu("file.copy_to"), on_select=self.copy_files_to,
                     when="entry", shortcut=sc("copy_files_to")),
            MenuItem(_tr.menu("file.move_to"), on_select=self.move_files_to,
                     when="entry", shortcut=sc("move_files_to")),
            MenuItem(_tr.menu("file.move_to_recycle_bin") if sys.platform == "win32"
                     else _tr.menu("file.move_to_trash"), on_select=self.delete_files,
                     when="entry", shortcut=sc("delete_files")),
            MenuItem(_tr.menu("file.delete_permanently"), on_select=self.delete_permanently,
                     when="entry", shortcut=sc("delete_permanently")),
            MenuItem(_tr.menu("file.archive"), submenu=Menu(
                MenuItem(_tr.menu("file.archive.create"), on_select=self.create_archive,
                         when="entry", shortcut=sc("create_archive")),
                MenuItem(_tr.menu("file.archive.extract"), on_select=self.extract_archive,
                         when="entry", shortcut=sc("extract_archive")),
                title=_tr.menu("file.archive"))),
            *self._user_menu_items("file"),
            SEPARATOR,
            MenuItem(_tr.menu("file.quit"), on_select=self.confirm_quit, shortcut=sc("quit")),
            title=_tr.menu("file"),
        )
        # Everything that ends on the clipboard, in the menu users look in for
        # it: the file-name / path copies that used to sit in File, and the log
        # pane's own two (#360). The log items need a menu more than most —
        # a log selection is made with the mouse, and "Copy All Logs" ships
        # unbound — so this is where that feature is discovered at all.
        #
        # All four go through _menu (dispatch + render) rather than the bare
        # method: their only feedback is a log line, and a native menu
        # activation renders nothing on its own, so the line would sit
        # unpainted until the next event (#253).
        edit_menu = Menu(
            MenuItem(_tr.menu("edit.copy"), on_select=lambda: self._menu("clipboard_copy"),
                     when="entry", shortcut=sc("clipboard_copy")),
            MenuItem(_tr.menu("edit.cut"), on_select=lambda: self._menu("clipboard_cut"),
                     when="entry", shortcut=sc("clipboard_cut")),
            MenuItem(_tr.menu("edit.paste"), on_select=lambda: self._menu("clipboard_paste"),
                     when=lambda: self.clipboard.contents() is not None,
                     shortcut=sc("clipboard_paste")),
            MenuItem(_tr.menu("edit.show_clipboard"), on_select=lambda: self._menu("clipboard_show"),
                     shortcut=sc("clipboard_show")),
            MenuItem(_tr.menu("edit.clear_clipboard"), on_select=lambda: self._menu("clipboard_clear"),
                     when=lambda: bool(self.clipboard.paths),
                     shortcut=sc("clipboard_clear")),
            SEPARATOR,
            MenuItem(_tr.menu("edit.copy_names"), on_select=lambda: self._menu("copy_names"),
                     when="entry", shortcut=sc("copy_names")),
            MenuItem(_tr.menu("edit.copy_full_paths"), on_select=lambda: self._menu("copy_paths"),
                     when="entry", shortcut=sc("copy_paths")),
            SEPARATOR,
            MenuItem(_tr.menu("edit.copy_log_selection"),
                     on_select=lambda: self._menu("copy_log_selection"),
                     when=has_log_selection, shortcut=sc("copy_log_selection")),
            MenuItem(_tr.menu("edit.copy_all_logs"), on_select=lambda: self._menu("copy_log_all"),
                     when=has_log_lines, shortcut=sc("copy_log_all")),
            title=_tr.menu("edit"),
        )
        go_menu = Menu(
            MenuItem(_tr.menu("go.parent_directory"), on_select=lambda: self._menu("go_parent"),
                     shortcut=sc("go_parent")),
            MenuItem(_tr.menu("go.root_directory"), on_select=lambda: self._menu("go_root"),
                     shortcut=sc("go_root")),
            MenuItem(_tr.menu("go.go_to_favorite"), on_select=self.show_favorites, shortcut=sc("favorites")),
            MenuItem(_tr.menu("go.add_to_favorites"), on_select=self.add_favorite,
                     shortcut=sc("add_favorite")),
            MenuItem(_tr.menu("go.jump_to_path"), on_select=self.jump_to_path, shortcut=sc("jump_to_path")),
            MenuItem(_tr.menu("go.drives"), on_select=self.show_drives, shortcut=sc("drives")),
            # Only where the OS mounts shares; the cheap platform test rather
            # than ``netmount.is_supported()``, which loads a system framework
            # the user may never need. The action itself asks properly, and
            # says so if the answer is no.
            *([MenuItem(_tr.menu("go.connect_to_server"), on_select=self.show_connect_server,
                        shortcut=sc("connect_server"))]
              if _has_network_mount() else []),
            MenuItem(_tr.menu("go.history"), on_select=self.show_history, shortcut=sc("history")),
            MenuItem(_tr.menu("go.back"), on_select=self.go_back, shortcut=sc("go_back")),
            MenuItem(_tr.menu("go.forward"), on_select=self.go_forward, shortcut=sc("go_forward")),
            SEPARATOR,
            # Folder tabs (#563), per pane, all five together. Not in File,
            # where Finder and the browsers open and close theirs: File is the
            # longest menu, and three more rows took it past the 23 rows an
            # 80x24 terminal has under the bar, so its pulldown covered the bar.
            # Switching panes heads the group: it moves between the two
            # panes as the tab items move within one.
            MenuItem(_tr.menu("go.switch_pane"), on_select=lambda: self._menu("switch_pane"),
                     shortcut=sc("switch_pane")),
            MenuItem(_tr.menu("go.new_folder_tab"), on_select=lambda: self._menu("new_tab"),
                     shortcut=sc("new_tab")),
            MenuItem(_tr.menu("go.open_in_new_folder_tab"), on_select=lambda: self._menu("open_in_new_tab"),
                     when="entry", shortcut=sc("open_in_new_tab")),
            MenuItem(_tr.menu("go.close_folder_tab"), on_select=lambda: self._menu("close_tab"),
                     when=tabs_open, shortcut=sc("close_tab")),
            MenuItem(_tr.menu("go.next_folder_tab"), on_select=lambda: self._menu("next_tab"),
                     when=tabs_open, shortcut=sc("next_tab")),
            MenuItem(_tr.menu("go.previous_folder_tab"), on_select=lambda: self._menu("prev_tab"),
                     when=tabs_open, shortcut=sc("prev_tab")),
            SEPARATOR,
            # A list of paths in place of a directory (#453): where the pane
            # goes, like everything above, and left again with Parent
            # Directory. One submenu for the three sources rather than three
            # rows each starting "Open List from".
            MenuItem(_tr.menu("go.open_list"), submenu=Menu(
                MenuItem(_tr.menu("go.open_list.from_clipboard"),
                         on_select=lambda: self._menu("open_list_from_clipboard"),
                         shortcut=sc("open_list_from_clipboard")),
                MenuItem(_tr.menu("go.open_list.from_command"), on_select=self.open_list_from_command,
                         shortcut=sc("open_list_from_command")),
                MenuItem(_tr.menu("go.open_list.from_file"),
                         on_select=lambda: self._menu("open_list_from_file"),
                         when="entry", shortcut=sc("open_list_from_file")),
            )),
            title=_tr.menu("go"),
        )
        tools_menu = Menu(
            MenuItem(_tr.menu("tools.command_palette"), on_select=self.show_command_palette,
                     shortcut=sc("command_palette"), when="always"),
            # One group each: the terminal's screens, the AI agents', the
            # switch between screens - then what runs work and where that
            # work is followed. A group left empty (agents turned off, no
            # screens in terminal mode) takes its separator with it.
            *[entry for group in (self._shell_menu(sc), self._agent_menu(sc),
                                  self._terminal_menu(sc)) if group
              for entry in (SEPARATOR, *group)],
            SEPARATOR,
            MenuItem(_tr.menu("tools.external_programs"), on_select=self.show_programs, shortcut=sc("programs")),
            MenuItem(_tr.menu("tools.find_similar_files"), on_select=self.find_similar,
                     shortcut=sc("find_similar")),
            MenuItem(_tr.menu("tools.similar_scans"), on_select=self.show_similar_scans,
                     when=("always", lambda: bool(self._scan_rows)),
                     shortcut=sc("similar_scans")),
            MenuItem(_tr.menu("tools.background_tasks"), on_select=self.show_tasks,
                     when=("always", lambda: bool(self.tasks.background_tasks())),
                     shortcut=sc("tasks")),
            SEPARATOR,
            # Editing the config and reloading it are the loop a user tuning
            # XeFM goes round, so they stay at the top. What is set up once or
            # now and then — the keymap, extensions, Python packages — waits
            # one level down.
            MenuItem(_tr.menu("tools.edit_configuration"), on_select=self.edit_config,
                     shortcut=sc("edit_config"), when="always"),
            MenuItem(_tr.menu("tools.reload_configuration"), on_select=self.reload_config,
                     shortcut=sc("reload_config"), when="always"),
            # The setup there serves every screen, but for Install
            # Extension, which starts from the file under the cursor.
            MenuItem(_tr.menu("tools.advanced"), when="always", submenu=Menu(
                # A preset is how the keys work, not how things look, so it
                # sits with the configuration rather than the theme.
                # The presets' names say little alone; the dialog shows what
                # each one does.
                MenuItem(_tr.menu("tools.advanced.keymap"), on_select=self.choose_keymap,
                         shortcut=sc("choose_keymap")),
                # Only where a pad can be read (XeFM Pocket).
                *([MenuItem(_tr.menu("tools.advanced.gamepad"), on_select=self.setup_gamepad,
                            shortcut=sc("setup_gamepad"))] if self._has_gamepad() else []),
                # The public key a server asks for: set up once per server.
                MenuItem(_tr.menu("tools.advanced.ssh_key"), on_select=lambda: self._menu("show_ssh_key"),
                         shortcut=sc("show_ssh_key")),
                SEPARATOR,
                MenuItem(_tr.menu("tools.advanced.extensions"), on_select=self.show_extensions,
                         shortcut=sc("extensions")),
                # XeFM Pocket fetches no code (updates.fetches_code): no
                # online upgrade, no pip; a package on the device installs.
                *([MenuItem(_tr.menu("tools.advanced.check_for_extension_updates"),
                            on_select=self.check_extension_updates,
                            when=lambda: not self._ext_updates_busy,
                            shortcut=sc("check_extension_updates"))]
                  if fetches_code else []),
                MenuItem(_tr.menu("tools.advanced.install_extension"), on_select=self.install_extension,
                         when=("files", lambda: not self._ext_fetch_busy),
                         shortcut=sc("install_extension")),
                *([MenuItem(_tr.menu("tools.advanced.sync_python_packages"),
                            on_select=self.sync_python_packages,
                            when=lambda: not self._python_packages_syncing,
                            shortcut=sc("sync_python_packages"))]
                  if fetches_code else []),
            )),
            title=_tr.menu("tools"),
        )
        select_menu = Menu(
            MenuItem(_tr.menu("select.toggle_selection"), on_select=lambda: self._menu("toggle_select_down"),
                     when="entry", shortcut=sc("toggle_select_down")),
            MenuItem(_tr.menu("select.select_to_cursor"), on_select=lambda: self._menu("select_range"),
                     when="selection",
                     shortcut=sc("select_range")),
            MenuItem(_tr.menu("select.selection_mode"), on_select=lambda: self._menu("selection_mode"),
                     when="files", checked=lambda: self.selecting(self.active_pane()),
                     shortcut=sc("selection_mode")),
            MenuItem(_tr.menu("select.select_all_items"), on_select=lambda: self._menu("select_all"),
                     shortcut=sc("select_all")),
            MenuItem(_tr.menu("select.clear_selection"), on_select=lambda: self._menu("unselect_all"),
                     when="selection",
                     shortcut=sc("unselect_all")),
            MenuItem(_tr.menu("select.select_by_pattern"), on_select=lambda: self._menu("select_by_pattern"),
                     when="entry", shortcut=sc("select_by_pattern")),
            MenuItem(_tr.menu("select.unselect_by_pattern"), on_select=lambda: self._menu("unselect_by_pattern"),
                     when="selection",
                     shortcut=sc("unselect_by_pattern")),
            MenuItem(_tr.menu("select.select_same_extension"),
                     on_select=lambda: self._menu("select_same_extension"),
                     when="entry", shortcut=sc("select_same_extension")),
            MenuItem(_tr.menu("select.compare_and_select"), on_select=self.compare_selection,
                     when="entry", shortcut=sc("compare_selection")),
            SEPARATOR,
            MenuItem(_tr.menu("select.compare_selected_files"), on_select=self.diff_files, shortcut=sc("diff_files")),
            MenuItem(_tr.menu("select.compare_directories"), on_select=self.diff_directories,
                     shortcut=sc("diff_directories")),
            title=_tr.menu("select"),
        )
        view_menu = Menu(
            MenuItem(_tr.menu("view.find"), on_select=self.enter_isearch, when="entry", shortcut=sc("isearch")),
            MenuItem(_tr.menu("view.filter"), on_select=self.enter_filter, shortcut=sc("filter")),
            MenuItem(_tr.menu("view.search_files"), on_select=self.show_search, shortcut=sc("find_files")),
            MenuItem(_tr.menu("view.search_content"), on_select=self.show_content_search, shortcut=sc("find_in_files")),
            # The OS index (#579): named for what it is on this platform, and
            # left out where there is none.
            *([MenuItem(_tr.menu("view.search_spotlight") if os_index.engine() == "Spotlight"
                        else _tr.menu("view.search_windows_search"),
                        on_select=lambda: self._menu("index_search"),
                        shortcut=sc("index_search"))]
              if os_index.engine() is not None else []),
            MenuItem(_tr.menu("view.search_tags"), on_select=lambda: self._menu("find_by_tag"),
                     when=lambda: tags.store_for(self.active_pane()["path"]) is not None,
                     shortcut=sc("find_by_tag")),
            SEPARATOR,
            MenuItem(_tr.menu("view.reread"), on_select=lambda: self._menu("reread"),
                     shortcut=sc("reread")),
            MenuItem(_tr.menu("view.show_hidden_files"), on_select=lambda: self._menu("toggle_hidden"),
                     checked=lambda: self.flm.show_hidden, shortcut=sc("toggle_hidden")),
            MenuItem(_tr.menu("view.layout"), submenu=self._layout_menu()),
            MenuItem(_tr.menu("view.show"), submenu=self._extras_menu()),
            MenuItem(_tr.menu("view.resolve_attribute"), on_select=lambda: self._menu("resolve_attribute"),
                     when="entry", shortcut=sc("resolve_attribute")),
            MenuItem(_tr.menu("view.sort_by"), submenu=sort_menu),
            SEPARATOR,
            MenuItem(_tr.menu("view.theme"), submenu=self._theme_menu(sc), when="always"),
            *self._font_size_menu(sc),
            # A dual-display device's: the files and the control panel trade
            # displays.
            *([MenuItem(_tr.menu("view.swap_displays"), on_select=lambda: self._menu("swap_displays"),
                        shortcut=sc("swap_displays"), when="always")]
              if screen_layout.available(self.backend) else []),
            SEPARATOR,
            MenuItem(_tr.menu("view.quick_view"), on_select=lambda: self._menu("quick_view"),
                     checked=lambda: self._quick_view is not None,
                     shortcut=sc("quick_view")),
            # How the folder is shown, not where the pane goes: beside Quick
            # View rather than in Go.
            MenuItem(_tr.menu("view.flat_view"), on_select=lambda: self._menu("flat_view"),
                     checked=lambda: (self.active_pane().get("virtual") or {})
                     .get("kind") == "flat",
                     shortcut=sc("flat_view")),
            title=_tr.menu("view"),
        )
        help_menu = Menu(
            MenuItem(_tr.menu("help.keyboard_shortcuts"), on_select=self.show_help, shortcut=sc("help"),
                     when="always"),
            MenuItem(_tr.menu("help.tip_of_the_day"), on_select=self.show_tips, when="always"),
            SEPARATOR,
            MenuItem(_tr.menu("help.xefm_documentation"), on_select=lambda: self._menu("open_documentation"),
                     shortcut=sc("open_documentation"), when="always"),
            MenuItem(_tr.menu("help.release_notes"), on_select=lambda: self._menu("release_notes"),
                     shortcut=sc("release_notes"), when="always"),
            MenuItem(_tr.menu("help.report_an_issue"), on_select=lambda: self._menu("report_issue"),
                     shortcut=sc("report_issue"), when="always"),
            SEPARATOR,
            # Not where the Microsoft Store keeps XeFM current.
            *([MenuItem(_tr.menu("help.check_for_updates"), on_select=lambda: self._menu("check_for_updates"),
                        shortcut=sc("check_for_updates"), when="always")]
              if updates.offers_update_check() else []),
            MenuItem(_tr.menu("help.about_xefm"), on_select=lambda: self._menu("about"),
                     shortcut=sc("about"), when="always"),
            title=_tr.menu("help"),
        )
        bar = Menu(
            MenuItem(_tr.menu("file"), submenu=file_menu),
            MenuItem(_tr.menu("edit"), submenu=edit_menu),
            MenuItem(_tr.menu("go"), submenu=go_menu),
            MenuItem(_tr.menu("select"), submenu=select_menu),
            MenuItem(_tr.menu("view"), submenu=view_menu),
            MenuItem(_tr.menu("tools"), submenu=tools_menu),
            MenuItem(_tr.menu("help"), submenu=help_menu),
        )
        menu_when.apply_bar(bar, self._menu_presets())
        self._menu_bar_icons(bar)
        # Each item reports what it ran to the touch bar's recent slots.
        return self._tracked_menu(bar)

    def _menu_bar_icons(self, bar: Menu) -> None:
        """With a control panel (a touch device: the bar at the top of the
        main window on one screen, on the panel on two) the bar's entries
        carry the control panel's menu icons, tinted to their labels, for a
        finger to find."""
        if not getattr(self, "_panel_attached", False):
            return
        from xefm.control_panel import menu_icon
        from xefm.i18n import ident
        for item in bar.selectable:
            item.icon = menu_icon(ident(item.label))

    def _menu_presets(self) -> dict:
        """What the menu bar's ``when`` presets mean now
        (:mod:`xefm.menu_when`): the file manager on screen, an entry under
        its cursor, a selection in its active pane."""
        def on_files() -> bool:
            from xefm.screens import FILES
            screens = self.__dict__.get("_screens")
            return screens is None or screens.current.kind == FILES

        return {
            "files": on_files,
            "entry": lambda: bool(self.active_pane()["files"]),
            "selection": lambda: bool(self.active_pane()["selected_files"]),
        }

    def _menu(self, action: str) -> None:
        """Run a keymap action from a menu/context-menu selection and redraw."""
        self._reached(action)
        if self.dispatch(action):
            self.panel.render()

    # --- the touch bars' recent slots (#1155) ---------------------------------

    def _touch_bar_name(self) -> str | None:
        """Which touch bar is on screen now, by the name its recent slots go
        under: ``terminal`` on a terminal session's screen, ``activity`` on
        the Activity screen, ``filer`` over the file list - or None, where a
        viewer is up (its bar names the viewer's own keys and has no slots)
        or a session draws its own bar (a drawn agent)."""
        screens = getattr(self, "_screens", None)
        session = screens.current.session if screens is not None else None
        for layer in getattr(self.panel, "shown_layers", lambda: [])():
            context = getattr(layer, "palette_context", None)
            if context is not None and context not in (_ctx.FILER, _ctx.TERMINAL):
                return None
        if session is not None:
            view = session.view
            if getattr(view, "palette_context", None) != _ctx.TERMINAL:
                return None
            return "terminal"
        if self._activity_on():
            return "activity"
        return "filer"

    def _touch_bar_fixed(self, bar: str) -> set[str]:
        """The actions ``bar`` already holds as fixed buttons."""
        tables = {"filer": StatusBar._TOUCH_HINTS, "activity": StatusBar._ACTIVITY_HINTS,
                  "terminal": StatusBar._TERMINAL_HINTS}
        return {row[0] for row in tables.get(bar, ())}

    def _touch_bar_runs(self, bar: str, action: str, view=None) -> bool:
        """Whether ``action`` can run from ``bar``'s button: one of the file
        list's (a built-in, a config's or an extension's, a skill), on the
        Activity screen only those it runs, on a terminal's what its palette
        offers (``view``'s, else the terminal on screen's)."""
        if bar == "activity":
            return action in self._activity_surface.palette_actions()
        if bar == "terminal":
            if view is None:
                session = self._screens.current.session
                view = session.view if session is not None else None
            names = getattr(view, "palette_actions", None)
            return names is not None and action in names()
        if action in self._filer_handlers():
            return True
        user = _action_registry.resolve(_ctx.FILER, action)
        return user is not None and user.func is not None

    def _reached(self, action: str, bar: str | None = None) -> None:
        """``action`` was run from a menu or the command palette: on a touch
        device, it goes into the recent slots of the bar on screen (``bar``,
        read now when not given) unless that bar holds it already."""
        if hint_touch() is None:
            return
        bar = bar if bar is not None else self._touch_bar_name()
        if bar is None or not self._touch_bar_runs(bar, action):
            return
        if self.touch_recent.reached(bar, action, self._touch_bar_fixed(bar)):
            self.status.invalidate()

    def _tracked_menu(self, menu: Menu) -> Menu:
        """``menu`` with each item that runs a file-list action reporting it
        (:meth:`_reached`) - the action its shortcut names
        (:class:`xefm.menu_when.Shortcut`) - and the items' labels kept as the
        names of the actions' buttons. (An item that goes through
        :meth:`_menu` reports twice; the second only makes it the most
        recently used again.)"""
        def walk(m: Menu) -> None:
            for item in m.items:
                if not isinstance(item, MenuItem):
                    continue
                if item.submenu is not None:
                    walk(item.submenu)
                    continue
                if item.on_select is None:
                    continue
                name = getattr(item, "action", None)
                if name is None:
                    continue
                self._reached_labels[name] = menu_label(item.label)
                item.on_select = self._reporting(name, item.on_select)

        walk(menu)
        return menu

    def _reporting(self, action: str, run):
        """``run``, reporting ``action`` as reached first."""
        def reporting():
            self._reached(action)
            return run()
        return reporting

    def _user_menu_items(self, menu: str) -> list:
        """The config's and the extensions' ``MENU_ITEMS`` for ``menu``
        (#632), as a group of their own behind a separator — nothing when
        there are none, and a Custom submenu when there are more than
        ``_USER_MENU_INLINE``. Each runs its action as a key bound to it would, and
        shows the key when one is."""
        items = []
        for entry in user_menu_items(menu):
            # An extension's label is translated by its action's name in
            # the package's catalogs, the manifest's English the fallback.
            tr = self._owner_translator("MENU_ITEMS", entry.action)
            items.append(MenuItem(
                tr.lookup("menu", entry.action, default=entry.label) if tr else entry.label,
                on_select=lambda name=entry.action: self._menu(name),
                enabled=self._menu_condition(entry.when),
                shortcut=self._menu_shortcut(entry.action)))
        if len(items) > self._USER_MENU_INLINE:
            # More than a few would push the menu past what a terminal shows
            # (File is near its 23 rows), so they gather one level down.
            items = [MenuItem(_tr.menu("custom"), submenu=Menu(*items, title=_tr.menu("custom")))]
        return [SEPARATOR, *items] if items else []

    @staticmethod
    def _owner_translator(table: str, key: str):
        """The translator of the extension that contributed ``key`` to
        ``table`` (``MENU_ITEMS``, ``ACTIONS``), or None for config.py's own
        entries, which are written in the language their author reads (#882)."""
        from xefm import extensions as _ext
        report = getattr(config_manager, "extension_report", None)
        owner = report.owners.get((table, key)) if report else None
        if owner is None:
            return None
        manifest = next((m for m in report.loaded if m.id == owner), None)
        root = getattr(manifest, "root", None)
        return _ext.translator_for(root) if root is not None else None

    def _action_description(self, action) -> str:
        """``action``'s one-line description as the screen shows it: a
        built-in's from the core catalog, an extension's from its own (#882),
        config.py's and a skill's as written."""
        text = action.description
        if not text:
            return ""
        if action.source == "builtin":
            return _tr.action(_i18n.action_id(action.name, action.context))
        if action.source == theme_actions.SOURCE:
            return _tr.action("filer.theme", name=theme_actions.theme_of(action.name)
                              or action.name[len(theme_actions.ACTION_PREFIX):])
        tr = self._owner_translator("ACTIONS", action.name)
        return tr.lookup("action", action.name, default=text) if tr else text

    #: How many MENU_ITEMS a menu lists inline before they go under Custom ▸.
    _USER_MENU_INLINE = 3

    def _menu_condition(self, when: str):
        """A ``MENU_ITEMS`` ``when`` as the predicate a MenuItem re-evaluates
        on open (see :data:`xefm.user_api.MENU_WHEN`)."""
        if when == "entry":
            return lambda: self._focused_entry() is not None
        if when == "selection":
            return lambda: bool(self.active_pane()["selected_files"])
        return True

    def _menu_shortcut(self, action: str) -> Shortcut:
        """The display-formatted first key bound to ``action`` for a MenuItem
        shortcut hint, empty when unbound — so menu labels track the live
        keymap (and user rebindings) instead of hardcoded strings. It carries
        ``action`` either way: the item learns which action it runs from it
        (:func:`xefm.menu_when.path_to`, for the tips).

        Resolved in the ``filer`` context (every menu item dispatches a file-list
        action), which is what makes the hint right for a name the user's config
        never mentions: the flat lookup reads ``KEY_BINDINGS`` alone and would
        show nothing at all for an action added after that config was written."""
        keys, _ = self.keys.get_keys_for_action(action, _ctx.FILER)
        return Shortcut(self._shortcut_for_input(keys), action)

    def _shortcut_for_input(self, keys) -> str:
        """The key a menu item names, for the input in hand (#1155): a
        keyboard's key while there is a keyboard, else a gamepad button once
        a pad is in use, else nothing - a touch screen alone has no key to
        name, and "Ctrl-C" beside an item only says what cannot be pressed."""
        from xefm.keymaps import gamepad
        inputs = (self._keyboard_in_hand(), self._pad_in_hand())
        self._menu_inputs = inputs   # what the built menu was named for
        board = [k for k in keys if not gamepad.is_button(k)]
        pad = [k for k in keys if gamepad.is_button(k)]
        if inputs[0] and board:
            return self.keys.format_key_for_display(board[0])
        if inputs[1] and pad:
            return self.keys.format_key_for_display(pad[0])
        return ""

    def _sync_menu_inputs(self) -> None:
        """A keyboard or a pad came (or a keyboard went): name the menu's
        keys for what is in hand now."""
        before = self.__dict__.get("_menu_inputs")
        if before is None or before == (self._keyboard_in_hand(), self._pad_in_hand()):
            return
        self.menu_bar.set_menu(self._build_menu())
        for session in self.__dict__.get("_sessions", ()):
            self._share_menu_bar(session.view)

    def _focused_entry(self):
        """The entry under the cursor in the active pane, or None if empty."""
        pane = self.active_pane()
        files = pane["files"]
        if not files:
            return None
        return files[pane["focused_index"]]

    @classmethod
    def _is_local(cls, path) -> bool:
        """Whether ``path`` is a plain local-filesystem path — the only kind a
        terminal editor or subshell can operate on directly.

        Which prefixes are not is :mod:`xefm.path_schemes`' business. Keeping a
        second copy here is how ``reg://`` used to reach Jump to Path as a
        *relative* path and come back "does not exist"."""
        return not path_schemes.is_uri(str(path))

    @staticmethod
    def _is_archive(path) -> bool:
        """Whether ``path`` is inside a browsed archive (an ``archive://`` URI).
        Such paths are read-only, so write-side operations refuse them."""
        return str(path).startswith("archive://")

    def _run_in_terminal(self, argv: list, cwd: str | None = None,
                         env: dict | None = None,
                         pause_on_error: bool = False) -> int | None:
        """Run a full-screen child process (editor / shell) with the display
        handed over via ``backend.suspended()``, then refresh both panes and
        repaint — the child may have changed files while we were away. With
        ``pause_on_error``, a nonzero exit holds the terminal until Enter, so
        the child's parting error output stays readable before the repaint
        wipes it. Returns the child's exit code, or ``None`` when it could not
        be started."""
        from xefm.external_programs import resolve_command
        result = None
        try:
            with self._terminal_suspended():
                result = subprocess.run(resolve_command(argv, env),
                                        cwd=cwd, env=env)
                if pause_on_error and result.returncode != 0:
                    # sys.stdout is captured into the log pane; the prompt must
                    # reach the real tty the child just wrote its errors to.
                    print(f"\n{argv[0]} exited with code {result.returncode}"
                          " - press Enter to return to XeFM",
                          file=sys.__stdout__)
                    input()
        except FileNotFoundError:
            self.log_error(_tr.message("log.run_in_terminal.command_not_found", value=argv[0]))
        except Exception as exc:
            self.log_error(_tr.message("log.run_in_terminal.command_failed", exc=exc))
        return result.returncode if result is not None else None

    #: Seconds :meth:`_terminal_suspended` waits for the panes' re-read
    #: before giving control back.
    _TERMINAL_RELIST_TIMEOUT = 2.0

    @contextlib.contextmanager
    def _terminal_suspended(self):
        """Hand the terminal to whatever runs inside, then take it back: the
        backend's ``suspended()``, and on the way out — an exception included —
        both panes re-read and a repaint, since the child may have changed files
        while we were away. Shared by :meth:`_run_in_terminal` and
        ``ctx.terminal_backend_suspended()`` (#755).

        The re-read has landed by the time the ``with`` exits, so code right
        after it - an extension reading ``ctx.pane.entries`` - sees the
        directory as the child left it (#872). The UI thread was blocked for
        the whole hand-over anyway, so waiting for the listing costs nothing a
        user can see. The panes keep their rows while it runs
        (``keep_visible``): a listing slower than
        :attr:`_TERMINAL_RELIST_TIMEOUT` (a remote or sleeping disk) lands
        later, and until then the pane shows what it showed before, never
        nothing.

        Not reentrant: a second hand-over while the terminal is already handed
        over is a RuntimeError — there is nothing left to hand."""
        if self._terminal_handed_over:
            raise RuntimeError("the terminal is already handed over")
        self._terminal_handed_over = True
        try:
            with self.backend.suspended():
                yield
        finally:
            self._terminal_handed_over = False
            self._relist(self.pm.left_pane, keep_visible=True)
            self._relist(self.pm.right_pane, keep_visible=True)
            self._settle_listings(self._TERMINAL_RELIST_TIMEOUT)
            self.panel.render()

    def _launch_associated(self, entries, command: list,
                           terminal: bool | None = None) -> bool:
        """Run the FILE_ASSOCIATIONS program ``command`` on ``entries`` — one
        launch, with every path appended to the argv — the way its rule's
        ``'terminal'`` marking asks (see :meth:`_run_configured`): unmarked,
        terminal mode hands it the terminal and waits (right for ``less`` or
        ``vim``; a launcher like ``open -a`` just returns at once) and the
        desktop app starts it without one.

        Returns False — having logged why — when the program could not be run,
        so callers can fall back to their built-in behavior rather than leaving
        the key press doing nothing. An external program needs a real path on
        disk, so remote and in-archive entries always take that fallback.
        """
        for entry in entries:
            if not self._is_local(entry):
                self.log_warning(_tr.message("log.launch_associated.external_programs_need_a_local_file", name=entry.name))
                return False
        return self._run_configured(list(command), [str(e) for e in entries],
                                    terminal=terminal,
                                    subject=self._files_label(entries))

    def _blocks(self, terminal: bool | None) -> bool:
        """Whether a configured command marked ``terminal`` is waited for:
        only a terminal program in terminal mode, which holds the terminal
        until it exits."""
        if terminal is None:
            terminal = in_terminal()
        return terminal and in_terminal()

    def _run_configured(self, argv: list, args: list, *, terminal: bool | None,
                        subject: str, on_exit=None) -> bool:
        """Run a command from config.py — TEXT_EDITOR, TEXT_DIFF, a
        FILE_ASSOCIATIONS verb — with ``args`` appended, in the active pane's
        directory, the way its ``'terminal'`` marking asks (#900):

        - True: terminal mode hands it the terminal and waits; the desktop app
          runs it in a terminal session of its own.
        - False: started without a terminal in both modes, never waited for,
          its output in the log pane. It may outlive XeFM (an editor left
          open), so it is started in a session of its own with SIGPIPE left
          ignored: its pipe to the log pane breaking when XeFM quits does not
          kill it.
        - None (unmarked): terminal mode as True, the desktop app as False —
          what an unmarked command has always done.

        ``on_exit(code)`` runs once the program has exited, in every one of
        those ways. Returns whether it was started (logged when not). A
        terminal-mode run returns once it is done; anything else at once."""
        from xefm.external_programs import ensure_common_paths_in_env
        if not argv:
            return False
        if terminal is None:
            terminal = in_terminal()
        env = os.environ.copy()
        ensure_common_paths_in_env(env)
        path = self.active_pane()["path"]
        cwd = str(path) if self._is_local(path) else None
        if terminal and in_terminal():
            code = self._run_in_terminal(list(argv) + list(args), cwd=cwd, env=env)
            if on_exit is not None:
                self._call_later(lambda: on_exit(code))
            return code is not None
        started, _code = self._start_program(
            subject, list(argv) + list(args), cwd=cwd, env=env, terminal=terminal,
            on_exit=on_exit, announce=False, outlives=not terminal,
            name=os.path.basename(argv[0]))
        return started

    def _editor_terminal(self) -> bool:
        """Whether ``TEXT_EDITOR`` gets a terminal: marked ``'terminal':
        True``, or unmarked in terminal mode (see :meth:`_run_configured`)."""
        from xefm.external_programs import command_terminal
        terminal = command_terminal(getattr(self.config, "TEXT_EDITOR", None))
        return (in_terminal()) if terminal is None else terminal

    def _editor_blocks(self) -> bool:
        """Whether running ``TEXT_EDITOR`` returns only once it has exited:
        a terminal editor in terminal mode. Anything else returns at once."""
        return self._editor_terminal() and in_terminal()

    def _editor_in_terminal_view(self) -> bool:
        """Whether the desktop app runs ``TEXT_EDITOR`` in a terminal session
        of its own (marked ``{'terminal': True}``: vim, nano), so its exit
        tells XeFM the editing is done (#900)."""
        return (not in_terminal() and self._editor_terminal()
                and self._terminal_unavailable() is None)

    def _run_editor(self, argv: list, subject: str,
                    on_done=None) -> bool:
        """Run ``TEXT_EDITOR`` (``argv`` already carries the paths) the way its
        marking asks (:meth:`_run_configured`): in terminal mode an unmarked
        or terminal editor gets the tty and we wait; in the desktop app a
        terminal editor runs in a terminal session and anything else is
        started without a terminal, so an editor told to wait for the file to
        close (``code --wait``, ``subl -w``) cannot freeze the window.
        ``on_done(code)`` runs once a terminal session's editor has exited -
        the one case where XeFM learns that editing is done without blocking;
        a detached editor's exit says nothing about it. Returns whether the
        editor was started. A launch that returns at once does not repaint on
        success: the caller logs what happened first, then repaints, or its
        line would wait for some later repaint to appear."""
        if self._editor_blocks():
            return self._run_in_terminal(argv) is not None
        terminal = self._editor_terminal()
        launched = self._run_configured(
            argv[:1], argv[1:], terminal=terminal,
            subject=subject, on_exit=on_done if terminal else None)
        if not launched:
            self.panel.render()
        return launched

    @staticmethod
    def _files_label(entries) -> str:
        """A log-message subject for a batch of entries: the file's name for
        one, a count for several."""
        return entries[0].name if len(entries) == 1 else \
            _tr.label("log.files_label", count=len(entries))

    def _editor_argv(self) -> list:
        """The configured ``TEXT_EDITOR`` as an argv list — a string command
        line (``'code --wait'``) or a list already in argv form
        (``['wt', 'nt', 'vim']``), both of which the config template offers.
        Empty when the setting is unset; see :func:`command_argv` for why we
        do not hand that straight to shlex."""
        from xefm.external_programs import command_argv
        return command_argv(getattr(self.config, "TEXT_EDITOR", "vim"))

    def edit_files(self) -> None:
        """Open the selected files — or the focused file when nothing is
        selected — for editing (#273). See :meth:`_edit_entries`;
        :meth:`edit_file` is the same for the file under the cursor alone."""
        targets = [_real_entry(t) for t in self._selected_or_focused(self.active_pane())]
        self._edit_entries([t for t in targets if t is not None])

    def edit_file(self) -> None:
        """:meth:`edit_files` for the file under the cursor alone, whatever is
        selected. Inside a viewer the same action name edits the viewed file
        (the text viewer) or merges in TEXT_DIFF (the diff viewers); those
        surfaces run their own handlers."""
        focused = self._focused_entry()
        entry = _real_entry(focused)
        if entry is None:
            if focused is not None:
                self.log_warning(_tr.message("log.edit_file.points_at_no_file", name=focused.name))
            return
        self._edit_entries([entry])

    def _edit_entries(self, targets: list, on_done=None) -> None:
        """Open ``targets`` for editing — the ``edit_file``/``edit_files``
        machinery, shared by the file list and the text viewer (which passes the viewed file as
        the single target).

        Per file, a matching ``edit`` entry in FILE_ASSOCIATIONS wins;
        otherwise the configured ``TEXT_EDITOR`` gets the terminal via
        suspend/resume. Files resolving to the same program are handed to it
        in one launch (``vim a b``), so a multi-file edit is one editor
        session, not a chain of them. An association set explicitly to
        ``None`` means "no editor for this kind of file" and is honored rather
        than falling back. Directories are skipped. A remote file is edited
        through a local copy that is uploaded on each save
        (:meth:`_edit_remote`); one in an archive or another read-only place is
        skipped with a note."""
        files = []
        remote = []
        for entry in targets:
            if not self._is_local(entry):
                if self._is_archive(entry) or not can_write_back(entry):
                    self.log_warning(_tr.message("log.edit_entries.read_only_here_copy_it_out_to_edit_it", name=entry.name))
                else:
                    remote.append(entry)
                continue
            try:
                if entry.is_dir():
                    self.log_warning(_tr.message("log.edit_entries.is_a_directory", name=entry.name))
                    continue
            except Exception:
                pass
            files.append(entry)
        if remote:
            self._edit_remote(remote)
        if not files:
            return
        # Resolve each file's editor, batching files that share one. A failed
        # associated launch falls back to TEXT_EDITOR, as it always has.
        fallback: list = []
        groups: dict[tuple, list] = {}
        actions: dict[str, list] = {}
        for entry in files:
            action = get_action_for_file(entry.name, "edit")
            command = None if action else get_command_for_file(entry.name, "edit")
            if action:
                # Batched like a command: the action runs once, on the files
                # whose rule names it.
                actions.setdefault(action, []).append(entry)
            elif command:
                argv, terminal = command
                groups.setdefault((tuple(argv), terminal), []).append(entry)
            elif has_explicit_association(entry.name, "edit"):
                # Explicitly None: the config says this type has no editor (a
                # PDF, say). Falling back to TEXT_EDITOR would ignore that on
                # purpose.
                self.log_warning(_tr.message("log.edit_entries.no_editor_configured_for", name=entry.name))
            else:
                fallback.append(entry)
        for action, group in actions.items():
            self._run_action_on(self.active_pane(), action, group)
        # A run that blocks logs once the editor is done; one that returns at
        # once, before anything is edited, says what it did instead.
        for (command, terminal), batch in groups.items():
            if self._launch_associated(batch, list(command), terminal):
                self.log_info(_tr.message(
                    "log.edit_entries.edited_with" if self._blocks(terminal) else "log.edit_entries.opened_with",
                    files_label=self._files_label(batch), value=command[0]))
            else:
                fallback.extend(batch)
        if fallback:
            argv = self._editor_argv()
            if not argv:
                self.log_warning(_tr.message("log.edit_entries.no_editor_configured_set_text_editor_in"))
                self.panel.render()
                return
            label = self._files_label(fallback)
            # on_done only when the caller has one (the viewer's re-read), so
            # a _run_editor of the plain (argv, subject) shape still fits.
            extra = {"on_done": on_done} if on_done is not None else {}
            if self._run_editor(argv + [str(e) for e in fallback], label, **extra):
                self.log_info(_tr.message("log.edit.edited", label=label) if self._editor_blocks()
                              else _tr.message("log.edit.opened_in", label=label, editor=argv[0]))
        self.panel.render()

    # --- edit anywhere (#581) ---------------------------------------------------

    #: Seconds between looks at the edited copies of remote files.
    _EDIT_POLL_SECONDS = 1.0

    @property
    def edit_sessions(self) -> EditSessions:
        sessions = getattr(self, "_edit_sessions", None)
        if sessions is None:
            sessions = self._edit_sessions = EditSessions(
                config_manager.config_dir / "edit")
        return sessions

    def _edit_remote(self, entries: list) -> None:
        """Edit remote ``entries`` through local copies: download them (a task —
        the remote may be slow), open the copies with the ordinary editor
        machinery, and from then on upload each copy whenever it is saved
        (:meth:`_poll_edit_sessions`). Skipping the directories happens here,
        on the worker, because asking a remote is a round trip."""
        sessions = self.edit_sessions
        task = Task(_tr.label("task.downloading_for_edit"), config=self.config, kind="edit_download",
                    exclusive=False)

        def run(t: Task) -> dict:
            opened, failed = [], []
            for entry in entries:
                t.checkpoint()
                try:
                    if entry.is_dir():
                        failed.append(f"{entry.name} is a directory")
                        continue
                    opened.append(sessions.open(entry))
                except Exception as exc:
                    failed.append(f"{entry.name}: {exc}")
            return {"opened": opened, "failed": failed, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            for message in res.get("failed", []):
                self.log_error(_tr.message("log.edit_remote.could_not_open_for_editing", message=message))
            opened = res.get("opened", [])
            if not opened:
                self.panel.render()
                return
            for session in opened:
                self.log_info(_tr.message("log.edit_remote.editing_saves_are_uploaded_from", remote=session.remote, local=session.local))
            self._edit_entries([Path(str(s.local)) for s in opened])
            # A terminal editor has returned by now, so its saves are already on
            # disk: send them without waiting for the next poll.
            self._poll_edit_sessions(reschedule=False)
            self._schedule_edit_poll()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _schedule_edit_poll(self) -> None:
        """Keep one poll timer running while any edit session lives."""
        if getattr(self, "_edit_poll_cancel", None) is not None:
            return
        if not len(self.edit_sessions):
            return
        self._edit_poll_cancel = self.panel.call_later(
            self._EDIT_POLL_SECONDS, self._poll_edit_sessions)

    def _poll_edit_sessions(self, reschedule: bool = True) -> None:
        """Upload the copies saved since the last look. One upload task at a
        time: while another task owns the screen the saves wait for the next
        poll — they are found again, since an unsent copy stays pending."""
        if reschedule:
            self._edit_poll_cancel = None
        if self.tasks.has_active():
            if reschedule:
                self._schedule_edit_poll()
            return
        saved = self.edit_sessions.saved()
        if saved:
            self._upload_edits(saved)
        if reschedule:
            self._schedule_edit_poll()

    def _upload_edits(self, sessions: list) -> None:
        """Send saved copies back, asking first about any whose remote file
        changed since it was downloaded or last uploaded. Failures are loud — a
        message box naming the copy that still holds the edit — because a quiet
        one would lose the user's work the moment they stopped looking."""
        manager = self.edit_sessions
        task = Task(_tr.label("task.uploading_edit"), config=self.config, kind="edit_upload")

        def ask_overwrite(session):
            def show(panel, deliver):
                show_message_box(
                    panel,
                    _tr.message("dlg.upload_edits.message", remote=session.remote, local=session.local),
                    title=_tr.title("dlg.upload_edits.title"), icon="warning",
                    buttons=(_tr.button("dlg.upload_edits.button.overwrite"), _tr.button("dlg.upload_edits.button.keep_remote")), default=1, cancel=1,
                    on_result=lambda label: deliver(_i18n.is_button(label, "dlg.upload_edits.button.overwrite")))
            return show

        def run(t: Task) -> dict:
            sent, kept = [], []
            for session in sessions:
                t.checkpoint()
                try:
                    try:
                        manager.upload(session)
                    except RemoteChanged:
                        if not t.ask(ask_overwrite(session), headless=False):
                            session.error = "the remote file changed; not overwritten"
                            kept.append(session)
                            continue
                        manager.upload(session, force=True)
                    sent.append(session)
                except Cancelled:
                    raise
                except Exception as exc:
                    session.error = str(exc)
                    kept.append(session)
            return {"sent": sent, "kept": kept, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            for session in res.get("sent", []):
                self.log_info(_tr.message("log.upload_edits.uploaded", remote=session.remote))
                self._relist_showing(session.remote)
            kept = res.get("kept", [])
            for session in kept:
                self.log_error(_tr.message("log.upload_edits.upload_of_failed_the_edit_is_kept_in", remote=session.remote, error=session.error, local=session.local))
            if kept:
                body = "\n\n".join(f"{s.remote}: {s.error}\nYour edit is in "
                                    f"{s.local}" for s in kept)
                show_message_box(self.panel, body, title=_tr.title("dlg.upload_edits.title2"),
                                 icon="error")
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _relist_showing(self, path) -> None:
        """Re-read each pane that lists ``path``'s directory, so an upload's new
        size and time show without waiting out a remote listing cache."""
        parent = str(path.parent)
        for pane in (self.pm.left_pane, self.pm.right_pane):
            if str(pane["path"]) == parent:
                self._relist(pane)

    def _close_edit_sessions(self) -> None:
        """End every edit session at exit: copies the remote already matches are
        removed; a copy holding an unsent edit stays, and the log says where."""
        sessions = getattr(self, "_edit_sessions", None)
        if sessions is None:
            return
        for session in sessions.close_all():
            self.log_warning(_tr.message("log.close_edit_sessions.unsent_edit_of_kept_in", remote=session.remote, local=session.local))

    def _shell_launch(self) -> tuple[list, dict]:
        """The shell the subshell and every terminal session's shell run, and
        its environment: XeFM's own with the common ``PATH`` entries, the
        ``XEFM_*`` variables (pane directories, selections, ``XEFM_ACTIVE``)
        as they are when it starts, and a best-effort ``[XeFM]`` prefix on the
        prompt variable that *that* shell reads - ``PS1``/``PROMPT`` for a
        POSIX shell, cmd.exe's ``$``-code ``PROMPT``, nothing for PowerShell.
        The shell is ``SUBSHELL`` from the config, falling back to ``$SHELL``
        and then the platform default - see :func:`_subshell_command`. What
        the panes hold *now* is ``xefmctl``'s to say."""
        from xefm.external_programs import (build_xefm_env,
                                           ensure_common_paths_in_env,
                                           prefix_prompt_markers)
        command = _subshell_command(self.config)
        env = os.environ.copy()
        ensure_common_paths_in_env(env)
        env.update(build_xefm_env(self.pm.left_pane, self.pm.right_pane,
                                  self.pm.get_current_pane(),
                                  self.pm.get_inactive_pane()))
        prefix_prompt_markers(env, command)
        return command, env

    def subshell(self) -> None:
        """An interactive shell in the active pane's directory. In terminal
        mode the terminal is handed over and the panes re-read when the shell
        exits. The desktop app goes back to the terminal screen used last
        (#1019), and starts a terminal session in its own terminal only when
        there is none (#900): exiting the shell closes it, and it can be
        hidden to keep running behind the panes. Local directories only."""
        from xefm.terminal_sessions import GROUP_TERMINAL
        if not in_terminal() and self._go_to_group(GROUP_TERMINAL):
            return
        path = self.active_pane()["path"]
        if not self._is_local(path):
            self.log_warning(_tr.message("log.subshell.subshell_is_only_available_for_local_dir"))
            return
        if not in_terminal():
            self._new_shell_session(str(path))
            return
        command, env = self._shell_launch()
        self._with_remote_env(env, "subshell")
        self.log_info(_tr.message("log.subshell.subshell_in_exit_the_shell_to_return", path=path))
        self._run_in_terminal(command, cwd=str(path), env=env)

    # --- XeFM's terminal: terminal sessions (#900) and screens (#951) -----------

    def _terminal_unavailable(self) -> str | None:
        from xefm.terminal import unavailable
        return unavailable(self.config)

    def _terminal_ready(self) -> bool:
        """Whether the desktop app can run something in its terminal here;
        when it cannot, the log says why and what to do instead."""
        reason = self._terminal_unavailable()
        if reason is None:
            return True
        self.log_warning(_tr.message("log.terminal_ready.xefm_s_terminal_is_unavailable_the_app_b", reason=reason))
        self.panel.render()
        return False

    def _desktop_only(self, what: str) -> bool:
        """Whether this is the desktop app; in terminal mode the log says that
        ``what`` is not there (a key bound in config.py still reaches it)."""
        if not in_terminal():
            return True
        self.log_warning(_tr.message("log.desktop_only.is_only_in_the_desktop_app_in_a_terminal", what=what))
        self.panel.render()
        return False

    def _start_session(self, argv: list, *, cwd: str | None, env: dict, name: str,
                       named: bool = False,
                       shell: bool, on_done=None, show: bool = True,
                       policy: str | None = None, cleanup=None, start: bool = True):
        """Run ``argv`` as a new terminal session on a screen of its own, shown
        unless ``show`` is False (then it starts out of view). ``shell`` marks
        a shell (shell integration; its ``exit`` is never a failure once typed
        into) as opposed to a program; ``on_done(code)`` runs once the session ends,
        and ``cleanup()`` then and when XeFM quits with it running.
        ``policy`` is what it may do through ``xefmctl``: the user's, unless an
        agent's session asked for it (:mod:`xefm.remote_dispatch`).
        ``start=False`` leaves a hidden one's program to start when it is
        first shown (a restored tab).
        The caller has checked :meth:`_terminal_ready`."""
        from xefm import shell_integration
        from xefm.terminal_sessions import PROGRAM, SHELL, Session, next_id
        sid = next_id()
        if policy is None:
            policy = getattr(self, "_new_session_policy", "user")
        self._with_remote_env(env, str(sid), policy)
        program = os.path.splitext(os.path.basename(str(argv[0])))[0] if argv else ""
        if shell:
            argv = shell_integration.apply(argv, env)
        name = self._sessions.next_name(name or "terminal")
        cwd = cwd or os.path.expanduser("~")
        view = self._make_session_view(argv, cwd=cwd, env=env, label=name, shell=shell)
        session = self._sessions.add(Session(
            view=view, kind=SHELL if shell else PROGRAM, name=name, cwd=cwd,
            id=sid, on_done=on_done, cleanup=cleanup, program=program, named=named))
        # The viewers' hints: the terminal covers the panes and paints the
        # content surface itself, so over an animated background it leaves its
        # page unpainted and the scene shows through (ctx.wallpaper).
        screen = self._add_session_screen(session, view)
        if show:
            self._show_screen(screen)
        elif start:
            # Hidden, it draws nothing, and PuiKit starts the program on the
            # first draw: start it now.
            begin = getattr(view, "start", None)
            if begin is not None:
                begin(self.panel)
        return session

    def _add_session_screen(self, session, view):
        """A new, hidden screen for ``session`` with ``view`` on it, between
        the window's chrome (#1019): a :class:`~xefm.screen_strip.SessionFrame`
        over it draws the menu bar (where the window has it), the tab strip
        and the status bar - the file manager's own - and the view is laid
        out between them."""
        from puikit.panel import Rect
        from xefm.screen_strip import SessionFrame
        from xefm.text_viewer import viewer_layer_hints

        def reflow(sw, sh):
            top, bottom = self._content_band(sh)
            return Rect(0, top, sw, max(0.0, bottom - top))

        sw, sh = panel_size(self.panel)
        screen = self._screens.add_terminal(
            session, view, hints=viewer_layer_hints(sw, sh), reflow=reflow)
        frame = SessionFrame(self)
        # Over the view (z 2 against its 1, dialogs come at 70): PuiKit draws a
        # screen from its topmost cover layer up, and the view is one. Not
        # interactive, so the keys and the focus stay the view's.
        # Translucent: the chrome is the file manager's own, so over a scene it
        # shows the scene through as there (an ordinary layer is opaque).
        self.panel.push_layer(frame, z=2, interactive=False, parent=screen.group,
                              hints={"translucent": True},
                              reflow=lambda sw, sh: Rect(0, 0, sw, sh))
        screen.frame = frame
        view.on_strip_event = lambda event: self._chrome_event(screen, event)
        view.on_screen_action = self._screen_action
        if hasattr(view, "chrome_status"):
            view.chrome_status = True  # its hints go to the status bar
        self._share_menu_bar(view)
        return screen

    def _share_menu_bar(self, view) -> None:
        """Make the window's menu bar ``view``'s too (#1019): PuiKit greys an
        OS menu bar while a layer that does not own it is on top - a dialog's
        guard (xefm#388) - and a session's view is a layer, but a screen of
        the window, which shows the very same bar; the items' ``when`` say
        what each can do there (:mod:`xefm.menu_when`)."""
        self.panel.set_menu_bar(self.menu_bar.menu, owner=view)

    def _chrome_bands(self) -> tuple[float, float, float]:
        """The heights of the window's chrome now: the menu bar in the window
        (none where the OS has it), the tab strip (none without a session),
        the status bar."""
        from xefm.screen_strip import chrome_bands
        touch = hint_touch()
        return chrome_bands(self.panel.backend,
                            menu_height=getattr(self.menu_bar, "height", None),
                            status_height=(touch_bar_height_for(tap_height(self.panel))
                                           + screen_edge.room(self.backend)[1]
                                           if touch is not None else None),
                            status_in_window=not getattr(self, "_chrome_elsewhere", False),
                            menu_in_window=(self.menu_bar.takes_activation_key
                                            and not getattr(self, "_chrome_elsewhere", False)),
                            strip=len(self._screens.tabs()) > 1,
                            tap=tap_height(self.panel))

    def _content_band(self, sh: float) -> tuple[float, float]:
        """``(top, bottom)`` of what a session's screen shows between the
        chrome, in a window ``sh`` units high."""
        menu_h, strip_h, status_h = self._chrome_bands()
        return menu_h + strip_h, max(menu_h + strip_h, sh - status_h)

    def _new_shell_session(self, cwd: str | None, *, show: bool = True, name: str = "",
                           start: bool = True):
        """A new shell session in ``cwd`` (the home directory when None)."""
        if not self._terminal_ready():
            return None
        command, env = self._shell_launch()
        named = bool(name)
        name = name or os.path.splitext(os.path.basename(command[0]))[0] or "shell"
        return self._start_session(command, cwd=cwd, env=env, name=name, named=named,
                                   shell=True,
                                   show=show, start=start)

    # --- AI agent sessions (AGENTS, #880) ----------------------------------------

    def open_agent(self) -> None:
        """``agent``: start an ``AGENTS`` entry as a terminal session in
        the active pane's folder (terminal mode hands it the terminal), with
        the skill, the rules and a restricted ``xefmctl`` key
        (:mod:`xefm.agents`). With an agent session open, it goes back to the
        one used last instead (#1019); ``new_agent`` starts another."""
        from xefm.terminal_sessions import GROUP_AGENT
        if self._go_to_group(GROUP_AGENT):
            return
        self._pick_agent(lambda entry: self._start_agent(entry))

    def ask_agent(self) -> None:
        """``ask_agent``: a request - one of ``AGENT_PROMPTS``, or typed - then
        the agent started with it and what the active pane shows (its
        folder, the selection)."""
        from xefm import agent_skills, agents
        if not self._agents_ready():
            return
        saved = agents.prompts(self.config)
        # The user's skills follow the saved requests: one is asked for by
        # name, the way the agent picked takes it (run_skill).
        saved += [{"name": s.name, "prompt": " ".join(s.description.split()),
                   "agent": None, "skill": s.name} for s in agent_skills.usable()]

        def send(text: str, agent: str | None = None) -> None:
            if not text.strip():
                return
            request = self._agent_request(text)
            self._pick_agent(lambda entry: self._start_agent(entry, prompt=request),
                             prefer=agent)

        def accept(p: dict) -> None:
            if p.get("skill"):
                self.run_skill(p["skill"])
            else:
                send(p["prompt"], p["agent"])

        show_filter_list(
            self.panel, saved, title=_tr.title("dlg.ask_agent.title"),
            to_label=lambda p: p["name"],
            # What a row is: a skill, or a saved request (with the agent it
            # goes to, when it names one).
            to_right=lambda p: "skill" if p.get("skill") else
                     f"prompt · {p['agent']}" if p["agent"] else "prompt",
            to_detail=lambda p: p["prompt"],
            on_accept=accept,
            on_accept_text=send,
            field_label=_tr.label("ask_agent.prompt"),
            placeholder=((_tr.label("dlg.ask_agent.placeholder_a") if saved else _tr.label("dlg.ask_agent.placeholder_b"))),
            z=70)
        self.panel.render()

    def run_skill(self, name: str) -> None:
        """``skill:<name>``: an agent session asked to use the user's skill
        ``name`` (``~/.xefm/skills/``) on what the active pane shows - the
        session already open in the folder when there is one."""
        from xefm import agent_skills, agents
        if not self._agents_ready():
            return
        if name not in {s.name for s in agent_skills.usable()}:
            self.log_warning(_tr.message("log.run_skill.no_skill_in_or_it_fails_xefm_skills_chec", name=name, skills_dir=agent_skills.skills_dir(), name2=name))
            self.panel.render()
            return
        self._pick_agent(lambda entry: self._start_agent(
            entry, prompt=self._agent_request(agents.skill_request(entry, name))))

    def _agents_ready(self) -> bool:
        """Whether an ``AGENTS`` entry can start; when none can, the log pane
        says why (none set up, or none installed)."""
        from xefm import agents
        found = agents.entries(self.config)
        if agents.turned_off(self.config):
            self.log_warning(_tr.message("log.agents_ready.ai_agents_are_turned_off_agents_is_empty"))
        elif not found:
            self.log_warning(_tr.message("log.agents_ready.no_ai_agent_is_set_up_add_one_to_agents"))
        elif not agents.available(self.config):
            missing = ", ".join(f"{e['name']} ({e['command'][0]})" for e in found)
            self.log_warning(_tr.message("log.agents_ready.no_ai_agent_is_installed_not_found_on_pa", missing=missing))
        else:
            return True
        self.panel.render()
        return False

    def _pick_agent(self, then, prefer: str | None = None) -> None:
        """Run ``then(entry)`` with the ``AGENTS`` entry to use: ``prefer``
        when it names an installed one, else the only installed one, or the
        one the user picks."""
        from xefm import agents
        if not self._agents_ready():
            return
        found = agents.available(self.config)
        if prefer:
            chosen = next((e for e in found if e["name"] == prefer), None)
            if chosen is not None:
                then(chosen)
                return
            self.log_warning(_tr.message("log.pick_agent.is_not_set_up_or_not_installed_choose_an", prefer=prefer))
        if len(found) == 1:
            then(found[0])
            return

        def picked(index) -> None:
            if index is not None:
                then(found[index])
        self._user_ctx.choose("AI agent", [e["name"] for e in found], on_result=picked)

    def _shell_menu(self, sc) -> list:
        """The Tools menu's shell items. The desktop app goes back to its
        terminal screens, or starts another shell (#1019); terminal mode hands
        its terminal to a subshell."""
        if in_terminal():
            return [MenuItem(_tr.menu("tools.subshell_here"), on_select=self.subshell,
                             shortcut=sc("subshell"))]
        # "Go to": the terminal screen used last - a shell or a program in
        # it - and a new shell only when there is none; "New ... Here" always
        # starts one. The terminal is the group, a shell one kind in it.
        return [
            MenuItem(_tr.menu("tools.go_to_terminal"), on_select=self.subshell, shortcut=sc("subshell")),
            MenuItem(_tr.menu("tools.new_shell_here"), on_select=self.new_shell, shortcut=sc("new_shell")),
            MenuItem(_tr.menu("tools.ssh_session"), on_select=lambda: self._menu("ssh_session"),
                     shortcut=sc("ssh_session"), when="always"),
        ]

    def _agent_menu(self, sc) -> list:
        """The Tools menu's agent items: none when ``AGENTS = []`` turned
        agents off (the menu is rebuilt on a config reload); otherwise both,
        greyed while no entry's program is installed, so the menu still says
        the feature is there."""
        from xefm import agents
        if agents.turned_off(self.config):
            return []
        return [
            # Starting one is the file manager's: it starts in the active
            # pane's folder (a session's screen has the tabs' + for that).
            MenuItem(_tr.menu("tools.go_to_ai_agent"), on_select=self.open_agent, shortcut=sc("agent"),
                     when=self._agent_installed),
            MenuItem(_tr.menu("tools.new_ai_agent_here"), on_select=self.new_agent, shortcut=sc("new_agent"),
                     when=self._agent_installed),
            MenuItem(_tr.menu("tools.resume_ai_conversation"), on_select=self.resume_agent,
                     shortcut=sc("resume_agent"),
                     when=("always", lambda: self._agent_installed()
                           and bool(self._closed_agents()))),
            MenuItem(_tr.menu("tools.ask_ai_agent"), on_select=self.ask_agent,
                     shortcut=sc("ask_agent"), when=self._agent_installed),
        ]

    def _agent_installed(self) -> bool:
        """For the menu: whether an ``AGENTS`` entry's program is on PATH,
        checked each time the menu opens."""
        from xefm import agents
        return bool(agents.available(self.config))

    def _agent_request(self, text: str) -> str:
        """``ask_agent``'s request, with where it was asked from."""
        from xefm import agents
        pane = self.active_pane()
        picked = [str(f) for f in pane["files"] if str(f) in pane["selected_files"]]
        focused = self._focused_entry()
        return agents.prompt_with_context(text, str(pane["path"]), picked,
                                          str(focused) if focused is not None else None)

    def _start_agent(self, entry: dict, prompt: str | None = None, *,
                     resume=None, lazy: bool = False) -> None:
        """Start ``entry`` in the active pane's folder, with ``prompt`` as its
        first message; ``resume`` (a closed conversation, #1019) goes back to
        that conversation in its own folder instead. ``lazy`` (a drawn agent
        resuming, a restored tab) makes its tab hidden and starts the agent
        when the tab is first shown."""
        from xefm import agents
        from xefm.remote_dispatch import AGENT, USER
        if not agents.installed(entry):
            self.log_warning(_tr.message("log.start_agent.is_not_installed_not_found_on_path", name=entry['name'], value=entry['command'][0]))
            self.panel.render()
            return
        pane = self.active_pane()
        env, cwd = self._program_env(pane)
        if pane.get("virtual") or path_schemes.is_uri(str(cwd)):
            cwd = os.path.expanduser("~")  # an agent works on the local disk
        if resume is not None and os.path.isdir(resume.cwd):
            cwd = resume.cwd
        cwd = agents.start_folder(entry, cwd)
        policy = AGENT if entry["restrict"] else USER
        channel = self._agent_channel(policy, str(cwd))
        values = {"channel": channel}
        try:
            values = agents.prepare(self.config, entry, cwd=str(cwd), channel=channel)
        except OSError as exc:
            self._agent_ended(values)
            self.log_error(_tr.message("log.start_agent.could_not_prepare_the_session", name=entry['name'], exc=exc))
            self.panel.render()
            return
        argv = agents.argv(entry, values, prompt)
        env.update(entry["env"])
        env.update(agents.session_env(entry, values, env))
        if agents.drawn(entry):
            self._start_agent_chat(entry, values, cwd=str(cwd), env=env,
                                   policy=policy, prompt=prompt, resume=resume,
                                   lazy=lazy and resume is not None)
            return
        self.log_info(_tr.message("log.start_agent.starting_in", name=entry['name'], cwd=cwd))
        if not in_terminal():
            if not self._terminal_ready():
                self._agent_ended(values)
                return
            session = self._start_session(argv, cwd=cwd, env=env, name=entry["name"],
                                          shell=False, policy=policy,
                                          cleanup=lambda: self._agent_ended(values))
            session.sandbox = agents.sandbox_state(entry)
            session.agent = True  # one of the AI agents' screens (#1019)
            self._agent_started(values, str(session.id), str(cwd))
            return
        self._with_remote_env(env, "agent", policy)
        self._agent_started(values, "agent", str(cwd), sandbox=agents.sandbox_state(entry))
        try:
            self._run_in_terminal(argv, cwd=cwd, env=env, pause_on_error=True)
        finally:
            self._agent_ended(values)

    def _agent_channel(self, policy: str, cwd: str):
        """A new agent session's way to XeFM from outside its sandbox
        (:mod:`xefm.mcp_server`), the server started the first time. None where
        it cannot be (logged once): ``xefmctl`` in its shell is left."""
        server = getattr(self, "_mcp_server", None)
        if server is None and not getattr(self, "_mcp_failed", False):
            from xefm import extensions, mcp_server
            server = mcp_server.start(self._remote_handle, version=extensions.skill_version())
            self._mcp_server = server
            self._mcp_failed = server is None
        return server.open(policy, cwd) if server is not None else None

    def _agent_started(self, values: dict, sid: str, cwd: str, *, sandbox: str = "") -> None:
        """An agent's session has its id: what ``xefmctl`` knows of it."""
        values["session_id"] = sid
        if values.get("channel") is not None:
            values["channel"].session = sid
        self.__dict__.setdefault("_agent_folders", {})[sid] = cwd
        self.__dict__.setdefault("_agent_sandboxes", {})[sid] = sandbox

    def _agent_ended(self, values: dict) -> None:
        """An agent's session is over, or never began: its token is dead, and
        what was written or agreed to for it alone goes."""
        from xefm import agents
        agents.discard(values)
        if values.get("channel") is not None:
            self._mcp_server.forget(values["channel"])
        sid = values.get("session_id")
        for name in ("_agent_folders", "_agent_sandboxes", "_read_folders"):
            self.__dict__.get(name, {}).pop(sid, None)
        self.__dict__.get("_remote_read_sessions", set()).discard(sid)

    # --- AI agent sessions XeFM draws ('terminal': False, #959) --------------------------

    def _agent_chat_for(self, entry: dict, cwd: str):
        """A drawn session of ``entry`` already open in ``cwd`` and not ended,
        or None: a request (``ask_agent``) goes to it rather than starting
        another."""
        from xefm.terminal_sessions import AGENT
        for session in self._sessions:
            if session.kind == AGENT and session.cwd == cwd \
                    and getattr(session.view, "entry_name", None) == entry["name"] \
                    and session.view.running:
                return session
        return None

    def _start_agent_chat(self, entry: dict, values: dict, *, cwd: str, env: dict,
                          policy: str, prompt: str | None = None, resume=None,
                          lazy: bool = False):
        """Start (or go back to) a drawn agent session: a screen of its own,
        in the desktop app and in terminal mode alike, with the conversation
        drawn by :class:`xefm.agent_chat_view.ChatView`. A request
        (``prompt``) goes to a session already open in the folder; ``resume``
        (:class:`ClosedAgent`) starts the agent on that conversation again."""
        from xefm import agents
        try:
            from xefm.agent_chat_view import ChatView
        except ImportError as e:  # a PuiKit before TextArea
            self.log_warning(_tr.message("log.start_agent_chat.the_chat_screen_needs_a_newer_puikit_set", name=entry['name'], e=e))
            self._agent_ended(values)
            self.panel.render()
            return None
        from xefm.terminal_sessions import AGENT, Session, next_id
        existing = self._agent_chat_for(entry, cwd) if prompt and resume is None else None
        if existing is not None:
            self._agent_ended(values)
            self._show_session(existing)
            if prompt:
                existing.view.send(prompt)
            self.panel.render()
            return existing
        sid = next_id()
        self._with_remote_env(env, str(sid), policy)
        self._agent_started(values, str(sid), cwd)
        argv = agents.chat_argv(entry, values)
        name = self._sessions.next_name(entry["name"])
        if not lazy:
            self.log_info(_tr.message("log.start_agent_chat.starting_in", name=entry['name'], cwd=cwd))
        view = ChatView(
            argv, cwd=cwd, env=env, name=name,
            post=self._call_later,
            ask=self._agent_chat_ask,
            on_close_request=self._agent_chat_close_request,
            on_screens_request=self.screens,
            on_user_action=self._run_agent_chat_user_action,
            on_link=self._agent_chat_link,
            on_change=lambda v: self._agent_chat_changed(v),
            restart_argv=lambda session_id: argv + ["--resume", session_id],
            on_diff=self._agent_chat_diff,
            mention_paths=self._agent_mention_paths,
            protocol=agents.protocol(entry, values))
        view.entry_name = entry["name"]
        session = self._sessions.add(Session(
            view=view, kind=AGENT, name=name, cwd=cwd, id=sid,
            cleanup=lambda: self._agent_ended(values),
            program=os.path.basename(entry["command"][0]), named=True))
        screen = self._add_session_screen(session, view)
        if lazy:
            # A restored tab: named now, the agent started when first shown.
            session.title = resume.title
            session.restore_record = resume

            def begin() -> None:
                session.restore_record = None
                self._resume_into(session, view, resume)

            session.pending_start = begin
            return session
        self._show_screen(screen)
        if resume is None:
            view.start(self.panel)
        else:
            self._resume_into(session, view, resume)
        if prompt:
            view.send(prompt)
        self.panel.render()
        return session

    def _agent_chat_changed(self, view) -> None:
        """The conversation moved on: once its first turn is over the session
        gets its title, and a hidden session says so in the status bar when
        it wants the user (a question, a turn finished)."""
        from xefm import agent_chat as C
        session = self._sessions.for_view(view)
        if session is None:
            return
        self._name_agent_session(session)
        if view.shown:
            return
        state = view.conversation.state
        if state == C.ASKING:
            session.attention = ("attention", f"{session.name}: asking you")
        elif state == C.IDLE and session.attention is None \
                and view.conversation.items:
            session.attention = ("done", f"{session.name}: done")
        elif state == C.EXITED:
            session.attention = ("failed", f"{session.name}: ended")

    def _on_screen_of(self, view, open_dialog) -> None:
        """Run ``open_dialog()`` with what it opens landing on ``view``'s
        screen, shown or not: a question from a hidden agent waits there."""
        session = self._sessions.for_view(view)
        screen = session.screen if session is not None else None
        if screen is None or screen is self._screens.current \
                or not self.panel.has_layer(screen.group):
            open_dialog()
            return
        before = self.panel.default_layer_parent()
        self.panel.set_default_layer_parent(screen.group)
        try:
            open_dialog()
        finally:
            self.panel.set_default_layer_parent(before)

    def _agent_chat_ask(self, view, perm) -> None:
        """The agent asks whether a tool may run: an XeFM dialog on its screen,
        the answer sent back. Multiple-choice questions to the user come
        the same way and are answered with a list each, and so does a plan to
        approve. No button starts selected: the dialog comes up when the agent
        gets there, over what the user may be typing."""
        from xefm import agent_chat as C
        if perm.tool == C.ASK_USER_TOOL:
            self._agent_chat_questions(view, perm)
            return
        if perm.tool == C.PLAN_TOOL:
            self._agent_chat_plan(view, perm)
            return
        what = C.summary(perm.tool, perm.input)
        lines = [_tr.message("agent_perm.wants_to_use", name=view.name, tool=C.tool_label_md(perm.tool))]
        if perm.description and perm.description != what:
            lines.append(perm.description)
        if perm.tool in C.SHELL_TOOLS and isinstance(perm.input.get("command"), str):
            what = perm.input["command"].strip()  # all of it: it is what they allow
        for text, lang in ((what, ""), (perm.patch, "diff")):
            if text:
                shown, more = C._clip(text, C.PERMISSION_LINES)
                lines.append(C._code(shown, lang)
                             + ("\n\n_" + _tr.label("agent_perm.more_lines", count=more) + "_" if more else ""))
        if perm.blocked_path:
            lines.append(_tr.message("agent_perm.path", path=perm.blocked_path))
        if perm.leaves_sandbox:
            lines.append(_tr.message("agent_perm.outside_sandbox"))
        if perm.suggestions:
            lines.append(C.always_allow_line(view.name, perm))
        allow, always, deny = _tr.button("agent_perm.allow"), _tr.button("agent_perm.always_allow"), _tr.button("agent_perm.deny")
        buttons = [allow, always, deny] if perm.suggestions else [allow, deny]

        approvals = getattr(self, "pending_approvals", None)
        if approvals is None:  # a stand-in app (tests)
            approvals = self.pending_approvals = []
        pending = {"view": view, "box": None, "buttons": buttons,
                   "text": what if isinstance(what, str) else str(what),
                   "tool": perm.tool}

        def answered(label: str) -> None:
            if pending in approvals:
                approvals.remove(pending)
            if _i18n.is_button(label, "agent_perm.allow"):
                view.answer(perm, C.allow(perm))
            elif _i18n.is_button(label, "agent_perm.always_allow"):
                view.answer(perm, C.allow(perm, always=True))
            else:
                view.answer(perm, C.deny())
            self.panel.render()

        def open_dialog() -> None:
            pending["box"] = show_message_box(
                self.panel, "\n\n".join(lines), title=_tr.title("dlg.agent_chat_ask.title"),
                icon="question", buttons=buttons, default=None,
                cancel=len(buttons) - 1, markdown=True,
                on_result=answered)
        # A second place may answer it too: the control panel's Approval page.
        approvals.append(pending)
        self._on_screen_of(view, open_dialog)
        self.panel.render()

    def _agent_chat_plan(self, view, perm) -> None:
        """A plan (Claude Code's ``ExitPlanMode``, Codex's plan mode) to approve - going on asking before
        each tool, or accepting edits - or to send back for more planning."""
        from xefm import agent_chat as C
        plan = str(perm.input.get("plan") or "").strip() or "_" + _tr.label("agent_perm.no_plan_text") + "_"
        buttons = [_tr.button("agent_perm.approve"), _tr.button("agent_perm.approve_accept_edits"), _tr.button("agent_perm.keep_planning")]

        def answered(label: str) -> None:
            if _i18n.is_button(label, "agent_perm.keep_planning"):
                view.answer(perm, C.deny("The user wants to keep planning: the plan is "
                                         "not approved yet. Ask what to change."))
            else:
                view.approve_plan(perm, "acceptEdits" if _i18n.is_button(label, "agent_perm.approve_accept_edits")
                                  else "default")
            self.panel.render()

        def open_dialog() -> None:
            show_message_box(self.panel, _tr.message("dlg.agent_chat_plan.message", name=view.name, plan=plan),
                             title=_tr.title("dlg.agent_chat_plan.title"), icon="question", buttons=buttons,
                             default=None, cancel=len(buttons) - 1, markdown=True,
                             on_result=answered)
        self._on_screen_of(view, open_dialog)
        self.panel.render()

    def _agent_chat_diff(self, view, item) -> None:
        """An agent's edit in the diff viewer: the whole file as it was before
        (the edit undone on what is on disk) against the file now; just the
        replaced text against its replacement when the file has changed again
        since."""
        import tempfile
        from xefm import agent_chat as C
        path = str(item.input.get("file_path") or "")
        try:
            with open(path, encoding="utf-8", newline="") as f:
                current = f.read()
        except (OSError, UnicodeDecodeError) as e:
            self.log_error(_tr.message("log.agent_chat_diff.compare_cannot_read", path=path, e=e))
            current = None
        before = C.edit_before(item, current) if current is not None else None
        tmp = tempfile.mkdtemp(prefix="xefm-agent-diff-")
        name = os.path.basename(path) or "edit.txt"

        def write(sub: str, text: str) -> str:
            os.makedirs(os.path.join(tmp, sub), exist_ok=True)
            out = os.path.join(tmp, sub, name)
            with open(out, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            return out

        if before is not None:
            left, right = write("before", before), path
            titles = (f"{name} (before the edit)", f"{name} (now)")
        else:
            edits = list(item.input.get("edits") or []) if "edits" in item.input \
                else [item.input]
            left = write("old", "\n".join(str(e.get("old_string", "")) for e in edits
                                          if isinstance(e, dict)))
            right = write("new", "\n".join(str(e.get("new_string", "")) for e in edits
                                           if isinstance(e, dict)))
            titles = (_tr.label("agent_diff.replaced_text"), _tr.label("agent_diff.replacement"))

        def cleanup() -> None:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)

        self._on_screen_of(view, lambda: self.open_diff(Path(left), Path(right),
                                                        titles=titles, on_close=cleanup))
        self.panel.render()

    def _agent_mention_paths(self) -> list[str]:
        """What ``@`` lists first in a drawn agent session: the files selected
        in the panes (the active one first), else the ones under the cursors -
        local ones only, a path the agent can open."""
        ctx = self._user_ctx
        out: list[str] = []
        for pane in (ctx.pane, ctx.other):
            try:
                entries = pane.selected or ([pane.focused] if pane.focused else [])
            except Exception as e:
                getLogger("AgentChat").error(f"Agent mentions: cannot read a pane: {e}")
                continue
            for entry in entries:
                p = str(entry.path)
                if entry.name != ".." and os.path.isabs(p) and os.path.exists(p) \
                        and p not in out:
                    out.append(p)
        return out

    def _agent_chat_questions(self, view, perm) -> None:
        """The agent's questions to the user: one dialog per question, in turn - radio rows,
        or checkboxes for a ``multiSelect`` one, and a row for a typed
        answer; the answers filled into the tool's input (several joined
        with ", "). Escape on any declines."""
        from xefm import agent_chat as C
        from xefm.agent_question_dialog import show_question_dialog
        qs = C.questions(perm)
        answers: dict = {}

        def ask(i: int) -> None:
            if i >= len(qs):
                view.answer(perm, C.allow(perm, updated_input=dict(perm.input, answers=answers)))
                self.panel.render()
                return
            q = qs[i]

            def picked(labels) -> None:
                if labels is None:
                    view.answer(perm, C.deny("The user did not answer."))
                    self.panel.render()
                    return
                answers[q["question"]] = ", ".join(labels)
                perm.picked[q["question"]] = list(labels)
                ask(i + 1)

            title = str(q.get("header") or _tr.title("question_dialog.title"))
            if len(qs) > 1:
                title += f" ({i + 1}/{len(qs)})"
            self._on_screen_of(view, lambda: show_question_dialog(
                self.panel, q["question"], q["options"], multi=bool(q.get("multiSelect")),
                title=title, on_result=picked))
            self.panel.render()
        ask(0)

    def _agent_chat_close_request(self, view) -> None:
        """``/exit``, ``agent_chat.close``: end the session, asking first while
        the agent is in the middle of a turn."""
        session = self._sessions.for_view(view)
        if session is None:
            return
        if not view.busy:
            self._close_session(session)
            return

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.agent_chat_close_request.button.close"):
                self._close_session(session)
            self.panel.render()

        show_message_box(
            self.panel, _tr.prompt("dlg.agent_chat_close_request.message", name=session.name),
            title=_tr.title("dlg.agent_chat_close_request.title"), icon="warning", buttons=(_tr.button("dlg.agent_chat_close_request.button.close"), _tr.button("dlg.agent_chat_close_request.button.cancel")),
            default=1, cancel=1, on_result=answered)
        self.panel.render()

    def _agent_chat_link(self, href: str) -> bool:
        """A link in the agent's reply: a local file or folder opens in the
        active pane (the file manager comes up); anything else opens as
        usual."""
        target = href
        if target.startswith("file://"):
            from urllib.parse import unquote, urlsplit
            target = unquote(urlsplit(target).path)
            if os.name == "nt" and len(target) > 2 and target[0] == "/" and target[2] == ":":
                target = target[1:]
        from xefm.agent_rpc import normal_path
        target = normal_path(target)
        if not os.path.exists(target):
            # With the line it means: Codex writes /path/file.py:12.
            target = re.sub(r"(?:#L\d+(?:-L?\d+)?|:\d+(?:[-:]\d+)?)$", "", target)
        if not os.path.isabs(target) or not os.path.exists(target):
            return False
        self._show_screen(self._screens.files)
        if os.path.isdir(target):
            self._user_ctx.pane.cd(target)
        else:
            self._user_ctx.pane.cd(os.path.dirname(target), os.path.basename(target))
        self.panel.render()
        return True

    def _make_session_view(self, argv: list, *, cwd: str, env: dict, label: str,
                           shell: bool):
        from xefm.terminal import TerminalView
        box: dict = {}
        view = TerminalView(
            argv, cwd=cwd, env=env, label=label, shell=shell,
            on_exited=self._session_exited,
            on_close_request=self._session_close_request,
            on_screens_request=self.screens,
            on_user_action=self._run_terminal_user_action,
            on_prompt=lambda kind, code, cmd: self._session_prompt(box["view"], kind, code, cmd),
            on_title=lambda title: self._session_title(box["view"], title),
            on_notification=lambda title, body: self._session_notification(
                box["view"], title, body),
            on_progress=lambda state, pct: self._session_progress(box["view"], state, pct),
            ctrl_clipboard=bool(getattr(self.config, "TERMINAL_CTRL_CLIPBOARD", True)))
        box["view"] = view
        return view

    def _run_agent_chat_user_action(self, name: str) -> bool:
        """An action a config or extension put in the drawn agent
        conversation's context (``agent_chat``), run with the usual ``ctx``."""
        self._run_action(_ctx.AGENT_CHAT, name)
        self.panel.render()
        return True

    def _run_terminal_user_action(self, name: str) -> bool:
        """An action a config or extension put in the terminal's context,
        run with the usual ``ctx``."""
        from xefm.actions import TERMINAL
        self._run_action(TERMINAL, name)
        self.panel.render()
        return True

    def _relist_both(self) -> None:
        self._relist(self.pm.left_pane, keep_visible=True)
        self._relist(self.pm.right_pane, keep_visible=True)

    def new_terminal_session(self) -> None:
        """Start another shell, in the active pane's directory (the home
        directory when that is not a local one)."""
        if not self._desktop_only("Terminal sessions"):
            return
        self._new_shell_session(self._session_dir())

    def _session_dir(self) -> str | None:
        """Where a new shell session starts: the active pane's directory, or
        None (the home directory) when that is not a local one."""
        path = self.active_pane()["path"]
        return str(path) if self._is_local(path) else None

    def _shown_session(self):
        """The terminal session whose screen is on now, or None."""
        return self._screens.current.session

    def _show_session(self, session) -> None:
        """Bring ``session``'s screen on."""
        if session.screen is not None:
            self._show_screen(session.screen)

    def _show_screen(self, screen) -> None:
        """Bring ``screen`` on, in place of the one on now; the one left keeps
        what is open on it, out of view. A tab switch (#1019): at once, the
        window's chrome staying where it is. Coming back to the file manager
        re-reads the panes: what ran may have changed files."""
        from xefm.screens import FILES
        screens = self._screens
        current = screens.current
        if screen is current:
            return
        if screen.session is not None:
            screen.session.attention = None  # seen
            screen.session.view.closing = False
        screens.make_current(screen)
        if screens.activity is not None and screens.activity in (screen, current):
            # The Activity screen's tasks and log, or the panes, in the base.
            if screen is screens.activity:
                self.activity_unread = 0
                self.activity_unread_level = None
            self._apply_main_layout()
        session = screen.session
        if session is not None and session.pending_start is not None:
            begin, session.pending_start = session.pending_start, None
            begin()  # a restored tab's agent, first shown (RESTORE_SESSIONS)
        if screen.kind == FILES:
            self._relist_both()
        self.panel.render()

    def _hide_session(self, view) -> None:
        """Put a session back behind the file manager; its program, if any,
        keeps running."""
        session = self._sessions.for_view(view)
        if session is None or session.screen is not self._screens.current or view.closing:
            return
        self._show_screen(self._screens.files)

    # --- screen groups, the screen strip, closed conversations (#1019) ---------------

    def _go_to_group(self, group: str) -> bool:
        """Show the screen of ``group`` used last; False when it has none."""
        screen = self._screens.last_in_group(group)
        if screen is None:
            return False
        self._show_screen(screen)
        self.panel.render()
        return True

    def switch_screen(self) -> None:
        """``switch_screen``: from the file manager to the screen used last,
        and from any other screen back to the file manager. With no session
        yet it starts a terminal (#1019): a shell session in the desktop app,
        the subshell in a terminal - never an AI agent, which only ``agent``
        starts."""
        from xefm.screens import FILES
        screens = self._screens
        if screens.current.kind != FILES:
            self._show_screen(screens.files)
            self.panel.render()
            return
        others = [s for s in screens.recent() if s.kind != FILES and not s.closing]
        if others:
            self._show_screen(others[0])
            self.panel.render()
        elif not in_terminal():
            self.new_terminal_session()
        else:
            self.subshell()

    def next_screen(self) -> None:
        """``next_screen``: the window's next tab (#1019), the file manager's
        included, wrapping - Ctrl-Tab, as in a browser."""
        self._step_screen(+1)

    def prev_screen(self) -> None:
        """``prev_screen``: the window's previous tab."""
        self._step_screen(-1)

    def move_screen_left(self) -> None:
        """``move_screen_left``: the window's current tab one place left
        (Files stays first)."""
        self._move_screen(-1)

    def move_screen_right(self) -> None:
        """``move_screen_right``: the window's current tab one place right."""
        self._move_screen(+1)

    def _move_screen(self, step: int) -> None:
        tabs = self._screens.tabs()
        current = self._screens.current
        if current in tabs:
            self._screens.move_tab(current, tabs.index(current) + step)
        self.panel.render()

    def _step_screen(self, step: int) -> None:
        tabs = self._screens.tabs()
        current = self._screens.current
        if len(tabs) > 1 and current in tabs:
            self._show_screen(tabs[(tabs.index(current) + step) % len(tabs)])
        self.panel.render()

    def new_shell(self) -> None:
        """``new_shell``: another shell session, in the active pane's
        directory, even when one is open."""
        self.new_terminal_session()

    def new_agent(self) -> None:
        """``new_agent``: another AI agent session, in the active pane's
        folder, even when one is open."""
        self._pick_agent(lambda entry: self._start_agent(entry))

    def _screen_action(self, name: str) -> bool:
        """A move between screens from inside a session's view - ``"switch_screen"``
        or ``"new"`` (:data:`xefm.terminal.SCREEN_ACTIONS`), whichever view's
        context named it."""
        if name == "switch_screen":
            self._show_screen(self._screens.files)
        elif name == "new":
            self._new_tab_menu()
        else:
            return False
        self.panel.render()
        return True

    def _new_kinds(self) -> list:
        """What the ``+`` after the tabs can start: ``(label, start)`` for a
        shell (in the desktop app, where XeFM has a terminal) and each AI agent
        installed (drawn ones only in a terminal)."""
        from xefm import agents
        kinds = []
        if not in_terminal() and self._terminal_unavailable() is None:
            kinds.append((_tr.label("new_session.shell"), self.new_terminal_session))
        found = agents.available(self.config) if not agents.turned_off(self.config) else []
        if in_terminal():
            found = [e for e in found if agents.drawn(e)]
        for entry in found:
            kinds.append((_tr.label("new_session.agent", name=entry['name']),
                          lambda entry=entry: self._start_agent(entry)))
        return kinds

    def _new_tab_menu(self) -> None:
        """The ``+`` after the tabs (and ``terminal.new`` / ``agent_chat.new``): start what can be
        started - at once when that is one thing, else the one picked."""
        kinds = self._new_kinds()
        if not kinds:
            self.log_warning(_tr.message("log.new_tab_menu.nothing_to_start_here_no_terminal_and_no"))
            self.panel.render()
            return
        if len(kinds) == 1:
            kinds[0][1]()
            return

        def picked(index) -> None:
            if index is not None:
                kinds[index][1]()
            self.panel.render()
        self._user_ctx.choose(_tr.label("new_session.title"), [label for label, _start in kinds], on_result=picked)
        self.panel.render()

    def _window_tabs(self) -> tuple[list, int]:
        """The window's tab strip (#1019): the file manager's tab, pinned,
        then each session's, and the index of the one on screen."""
        from xefm.screens import ACTIVITY, FILES
        if "_screens" not in self.__dict__:
            return [], 0  # measured before the screens exist
        tabs = self._screens.tabs()

        def chip(s):
            if s.kind == FILES:
                return Tab(_tr.label("screens.files_tab"), icon=XeFMApp._TAB_ICONS["files"])
            if s.kind == ACTIVITY:
                # Marked while an error or a warning waits unseen, as a
                # session's tab is while it waits on you; a task running shows
                # as a busy session's does.
                level = self.activity_unread_level if self.activity_unread else None
                mark = StatusBar._JOB_MARKS["attention"] if self.activity_unread else (
                    "…" if self.tasks.background_tasks() else "")
                return Tab(_tr.label("screens.activity_tab"), mark,
                           icon=XeFMApp._TAB_ICONS["activity"],
                           mark_color=self._ALERT_COLORS.get(level))
            return Tab(s.session.tab_label, self._tab_mark(s.session),
                       icon=self._tab_icon(s.session), closable=True)
        chips = [chip(s) for s in tabs]
        current = self._screens.current
        return chips, tabs.index(current) if current in tabs else 0

    #: A tab's icon by what it shows: the file manager, the Activity screen, a
    #: shell, a terminal program, an AI agent. Glyphs every terminal font has.
    _TAB_ICONS = {"files": "▤", "activity": "≡", "shell": "$", "program": ">", "agent": "✦"}

    def _tab_icon(self, session) -> str:
        from xefm.terminal_sessions import GROUP_AGENT, SHELL
        if session.group == GROUP_AGENT:
            return XeFMApp._TAB_ICONS["agent"]
        return XeFMApp._TAB_ICONS["shell" if session.kind == SHELL else "program"]

    def _tab_mark(self, session) -> str:
        """A tab's mark: what the status bar would say of the session out of
        view - waiting on you, done, failed - and nothing for one on screen."""
        if session.view.shown:
            return ""
        if session.attention is not None:
            return StatusBar._JOB_MARKS.get(session.attention[0], "")
        return "…" if session.progress is not None else ""

    def _session_hints(self, session) -> str:
        """What the status bar says on ``session``'s screen, as one line."""
        return hints_text(self._session_status_parts(session))

    def _session_status_parts(self, session) -> list:
        """The status bar's parts on ``session``'s screen: :class:`Hint` parts,
        the keys for what can be done there now, each running what its key
        does when clicked - laid out and clicked as the file manager's hints
        are (#1019 hand check). A drawn agent's are its own (it owns the
        keyboard); a terminal's are the few XeFM takes from the program."""
        view = session.view
        parts = getattr(view, "status_parts", None)
        if isinstance(parts, list):
            return parts
        if not getattr(view, "running", True):
            return [hint_key("Enter", _tr.label("hint.terminal.close_finished"),
                             lambda: view.on_close_request(view), icon="close")]
        out = []
        touch = hint_touch() is not None
        for action, label, icon in StatusBar._TERMINAL_HINTS:
            label = _tr.label(label)
            keys, _ = self.keys.get_keys_for_action(action, _ctx.TERMINAL)
            takes = getattr(view, "takes_key", None)
            if takes is not None:
                # Only a key that reaches XeFM from the program, as the
                # palette shows them (TerminalView.takes_binding).
                keys = [k for k in keys if takes(k, action)]
            if not keys and not touch:
                # A touch device's button runs it with no key at all.
                continue
            if action == "command_palette":
                run = self.show_command_palette
            else:
                def run(action=action):
                    view.run_action(action)
                    self.panel.render()
            if keys:
                out.append(hint_key(self.keys.format_key_for_display(keys[0]), label, run,
                                    icon=icon))
            else:
                out.append(Hint((HintKey("", run=run),), label, icon=icon))
        if touch:
            # Then its recent slots (#1155): what was reached from its
            # palette - the terminal's own actions and the app-wide ones.
            def run_recent(action):
                if not view.run_action(action):
                    self._run_app_action(action)
                self.panel.render()
            out += self.status.recent_buttons("terminal", run=run_recent,
                                              takes=getattr(view, "takes_key", None),
                                              view=view)
        return out

    def _tab_event(self, event, x: float, y: float) -> bool:
        """A pointer event on the window's tab strip, at ``(x, y)`` in its own
        units: a click on a tab shows that screen, one on its ``×`` closes it
        (asking first when that would stop something), one on ``+`` starts
        another session; a tab dragged along the strip moves where the line
        shows when it is dropped."""
        from xefm.screen_strip import CLOSE, NEW_TAB
        strip = self.window_tabs
        if getattr(event, "button", "left") not in ("left", None):
            return False
        tabs = self._screens.tabs()
        if event.type is EventType.MOUSE_DOWN:
            strip.press(x, y)
            return False  # the press->click gesture still runs
        if event.type is EventType.MOUSE_DRAG:
            if strip.drag(x):
                self.panel.render()  # the line where it would land moved
            return strip._strip.dragging
        if event.type is EventType.MOUSE_UP:
            dragging = strip._strip.dragging
            move = strip.release()
            if move is not None and 0 <= move[0] < len(tabs):
                self._screens.move_tab(tabs[move[0]], move[1])
            self.panel.render()
            return dragging
        if event.type is not EventType.MOUSE_CLICK or not strip.take_click():
            return False
        hit = strip.hit(x, y)
        if hit == NEW_TAB:
            self._new_tab_menu()
        elif isinstance(hit, tuple) and hit[0] == CLOSE:
            if 0 <= hit[1] < len(tabs) and tabs[hit[1]].session is not None:
                view = tabs[hit[1]].session.view
                view.on_close_request(view)
        elif hit is not None and 0 <= hit < len(tabs):
            self._show_screen(tabs[hit])
        else:
            return False
        self.panel.render()
        return True

    def _chrome_event(self, screen, event) -> bool:
        """A pointer event a session's view got, in its own units: when it
        lands on the chrome around the view - the menu bar, the tab strip,
        the status bar - that widget takes it, and True. A press there keeps
        the gesture (its drags, its release and the click after it) wherever
        the pointer goes, so a tab dragged down into the terminal never
        selects text there."""
        from dataclasses import replace
        sw, sh = panel_size(self.panel)
        menu_h, strip_h, status_h = self._chrome_bands()
        top, bottom = self._content_band(sh)
        gy = event.y + top
        held = getattr(screen, "_chrome_held", None)
        kind = event.type
        if held is not None and kind in (EventType.MOUSE_DRAG, EventType.MOUSE_UP,
                                         EventType.MOUSE_CLICK):
            part = held
            if kind is EventType.MOUSE_CLICK:
                screen._chrome_held = None
        else:
            screen._chrome_held = None
            if gy < menu_h:
                part = "menu"
            elif gy < top:
                part = "strip"
            elif gy >= bottom:
                part = "status"
            else:
                return False
            if kind is EventType.MOUSE_DOWN:
                screen._chrome_held = part
        if part == "menu":
            self.menu_bar.handle_event(replace(event, y=gy))
        elif part == "strip":
            self._tab_event(event, event.x, gy - menu_h)
        else:
            self.status.pointer(replace(event, y=gy - (sh - status_h)))
        self.panel.render()
        return True

    # Closed AI conversations: kept so closing one loses nothing (#1019).

    def _closed_agents(self) -> list:
        """The closed conversations that can be resumed, closed last first:
        this run's, then those kept from earlier runs."""
        closed = self.__dict__.get("_closed_agent_list")
        if closed is None:
            closed = []
            sm = getattr(self, "state_manager", None)
            stored = sm.get_state(_CLOSED_AGENTS_KEY, []) if sm is not None else []
            for raw in stored if isinstance(stored, list) else []:
                record = ClosedAgent.from_state(raw)
                if record is not None:
                    closed.append(record)
            self._closed_agent_list = closed
        return closed

    def _save_closed_agents(self) -> None:
        sm = getattr(self, "state_manager", None)
        if sm is None:
            return
        try:
            sm.set_state(_CLOSED_AGENTS_KEY,
                         [r.to_state() for r in self._closed_agents()])
        except Exception as e:
            getLogger("Terminal").error(f"Could not keep the closed conversations: {e}")

    def _remember_closed(self, session) -> None:
        """Keep a drawn agent session that had a conversation, to resume."""
        from xefm.terminal_sessions import AGENT
        view = session.view
        conv = getattr(view, "conversation", None)
        if session.kind == AGENT and session.restore_record is not None:
            # A restored tab never shown: its conversation, as it was saved.
            record = session.restore_record
            record.closed_at = time.time()
        elif session.kind != AGENT or conv is None or not conv.session_id \
                or not any(getattr(i, "kind", "") == "user" for i in conv.items):
            return
        else:
            record = ClosedAgent(
                agent=getattr(view, "entry_name", "") or session.name, cwd=session.cwd,
                session_id=conv.session_id, title=session.title or session.name,
                closed_at=time.time(), conversation=conv)
        closed = [r for r in self._closed_agents() if r.session_id != record.session_id]
        closed.insert(0, record)
        del closed[_CLOSED_AGENTS_MAX:]
        self._closed_agent_list = closed
        self._save_closed_agents()

    def _forget_closed(self, record) -> None:
        closed = self._closed_agents()
        if record in closed:
            closed.remove(record)
            self._save_closed_agents()

    def _resume_agent(self, record) -> None:
        """Start a closed conversation's agent on it again, in its folder."""
        from xefm import agents
        if not self._agents_ready():
            return
        entry = next((e for e in agents.available(self.config)
                      if e["name"] == record.agent and agents.drawn(e)), None)
        if entry is None:
            self.log_warning(_tr.message("log.resume_agent.is_not_set_up_or_not_installed_or_runs_i", agent=record.agent, title=record.title))
            self.panel.render()
            return
        self._forget_closed(record)
        self._start_agent(entry, resume=record)

    def _resume_into(self, session, view, record) -> None:
        """Start ``view``'s agent on ``record``'s conversation: the one
        closed in this run comes back as it was, one from an earlier run
        comes back with its history from the agent."""
        from xefm import agent_chat as C
        session.title = record.title
        if record.conversation is not None:
            view.conversation = record.conversation
            view._source = ""
            view._dirty = True
        else:
            # From an earlier run: the history comes from the agent. Codex and
            # an ACP agent send it when resumed into an empty conversation (so
            # nothing goes in before); Claude Code keeps it in a file.
            conv = view.conversation
            conv.session_id = record.session_id
            if isinstance(view.protocol, C.ClaudeProtocol):
                C.load_claude_history(conv, record.session_id, record.cwd)
                conv.add_notice(f"Resumed: {record.title}")
        view.conversation.state = C.STARTING
        view._panel = self.panel
        self.log_info(_tr.message("log.resume_into.resuming_in", title=record.title, agent=record.agent, cwd=record.cwd))
        view.protocol.restart(view, resume=True)

    def _name_agent_session(self, session) -> None:
        """Give a drawn agent session its title once its first turn is over
        (#1019): the agent's own title for the conversation, else the start
        of the first request. Fixed from then on."""
        from xefm import agent_chat as C
        from xefm.terminal_sessions import title_from_request
        conv = getattr(session.view, "conversation", None)
        if session.title or conv is None:
            return
        own = (getattr(conv, "title", "") or "").strip()
        if own:
            session.title = title_from_request(own)
            return
        if conv.state not in (C.IDLE, C.ASKING):
            return
        first = next((i for i in conv.items if i.kind == "user"), None)
        if first is not None:
            session.title = title_from_request(first.text)

    #: A command in a hidden shell session that ran at least this long is
    #: worth a word in the status bar when it ends (#900).
    _LONG_COMMAND_S = 10.0

    def _session_title(self, view, title: str) -> None:
        """A session's program set the terminal's title (OSC 0/2)."""
        session = self._sessions.for_view(view)
        if session is not None:
            session.title_changed(title)
            if session.agent and not session.title:
                # An agent's CLI titles its terminal by the task (#1019): the
                # first title that says more than the program's name names
                # the session, for good.
                from xefm.terminal_sessions import title_from_terminal
                base = re.sub(r" \d+$", "", session.name)
                session.title = title_from_terminal(
                    title, {base, session.program, "claude", "claude code", "codex"})

    def _session_prompt(self, view, kind: int, code, cmd: str = "") -> None:
        """A shell integration mark from a session (OSC 133)."""
        from xefm import terminal as T
        session = self._sessions.for_view(view)
        if session is None:
            return
        if kind == T.OUTPUT_START:
            session.command_since = time.monotonic()
            session.command = cmd or ""
        elif kind == T.COMMAND_END:
            since, session.command_since = session.command_since, None
            session.command = ""
            if (not view.shown and since is not None
                    and time.monotonic() - since >= self._LONG_COMMAND_S):
                ok = code in (0, None)
                text = (_tr.message("log.session.finished", name=session.name) if ok
                        else _tr.message("log.session.failed", name=session.name, code=code))
                session.attention = ("done" if ok else "failed", text)
                (self.log_info if ok else self.log_warning)(text)
                self.panel.render()

    def _session_notification(self, view, title: str, body: str) -> None:
        """A program in a session asked for a notification (OSC 9 / OSC 777):
        the log, and the status bar while the session is hidden."""
        session = self._sessions.for_view(view)
        if session is None:
            return
        text = f"{session.name}: {body or title}"
        self.log_info(text)
        if not view.shown:
            session.attention = ("attention", text)
        self.panel.render()

    def _session_progress(self, view, state: int, pct) -> None:
        """A progress report from a session (OSC 9;4)."""
        from xefm import terminal as T
        session = self._sessions.for_view(view)
        if session is None:
            return
        if state in (T.PROGRESS_SET, T.PROGRESS_INDETERMINATE, T.PROGRESS_PAUSE):
            session.progress = pct if state == T.PROGRESS_SET else "-"
        else:
            session.progress = None
            if state == T.PROGRESS_ERROR and not view.shown:
                session.attention = ("failed", f"{session.name}: failed")
        if not view.shown:
            self.panel.render()

    def _session_exited(self, view, code) -> None:
        """A session's program exited. A clean exit (a program done) ends the
        session, shown or hidden; a failure keeps its last screen and the exit
        bar, which Enter or Escape closes. A hidden one says so in the status
        bar.

        A shell the user typed into ends the session whatever its exit
        status: ``exit`` there was asked for, and passes on the last
        command's status (cmd's ERRORLEVEL, which stays set until a command
        resets it, so a failure long before made ``exit`` look like a crash
        and the next Enter restarted the shell). A shell that ends before
        anything was typed could not start, and keeps its screen."""
        session = self._sessions.for_view(view)
        if session is None:
            return  # already closed
        if code in (0, None) or (getattr(view, "shell", False)
                                 and getattr(view, "typed", False)):
            self._close_session(session)
            return
        self.log_info(_tr.message("log.session_exited.exited_with_code", name=session.name, code=code))
        if not view.shown:
            session.attention = ("failed", f"{session.name}: failed ({code})")
        self.panel.render()

    def _session_close_request(self, view) -> None:
        """``terminal.close``, or Enter / Escape on a finished program: end the
        session, asking first only when that would interrupt something - a
        program running, a shell in a command, an agent mid-turn."""
        session = self._sessions.for_view(view)
        if session is None:
            return
        if not session.busy:
            # Nothing to interrupt (#1019): a program that ended, a shell at
            # its prompt, an agent between turns - whose conversation is
            # kept to resume.
            self._close_session(session)
            return

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.session_close_request.button.close"):
                self._close_session(session)
            self.panel.render()

        show_message_box(
            self.panel, _tr.prompt("dlg.session_close_request.message", name=session.name),
            title=_tr.title("dlg.session_close_request.title"), icon="warning", buttons=(_tr.button("dlg.session_close_request.button.close"), _tr.button("dlg.session_close_request.button.cancel")),
            default=1, cancel=1, on_result=answered)
        self.panel.render()

    def _close_session(self, session) -> None:
        """End ``session``: forget it, take its screen away, hang up its
        program, re-read the panes (what ran may have changed files), then its
        ``on_done``. On screen, the screen shown before it comes on at once. The
        program is hung up only once the layer is gone, since PuiKit's view
        starts a fresh child on its next draw once closed under a program
        still running."""
        view = session.view
        if self._sessions.for_view(view) is not session:
            return  # already on its way out
        self._sessions.remove(session)
        self._remember_closed(session)
        screen = session.screen
        if screen is not None:
            screen.closing = True  # no longer a tab

        def finish() -> None:
            if screen is not None and self.panel.has_layer(screen.group):
                self._screens.remove(screen)
                activity = self._screens.activity
                if activity is not None and self._screens.current is activity:
                    self._apply_main_layout()   # back to the tasks and the log
            view.shown = False
            view.closing = True
            code = view.exit_code
            view.close()
            self._relist_both()
            self.panel.render()
            if session.cleanup is not None:
                session.cleanup()
            done, session.on_done = session.on_done, None
            if done is not None:
                done(code)

        # A tab closing (#1019): the one shown before it comes on at once.
        finish()

    def _save_session_tabs(self) -> None:
        """At exit, before the sessions close: the session tabs to reopen next
        time (``RESTORE_SESSIONS``), in tab order - nothing when it is off."""
        from xefm.terminal_sessions import tab_state
        tabs: list = []
        if getattr(self.config, "RESTORE_SESSIONS", True):
            for screen in self._screens.tabs():
                if screen.session is None:
                    continue
                try:
                    entry = tab_state(screen.session)
                except Exception as e:
                    getLogger("Terminal").error(
                        f"Could not keep the tab of {screen.session.name}: {e}")
                    continue
                if entry is not None:
                    tabs.append(entry)
        try:
            self.state_manager.set_state(_SESSION_TABS_KEY, tabs)
        except Exception as e:
            getLogger("Terminal").error(f"Could not keep the session tabs: {e}")

    def _restore_session_tabs(self) -> None:
        """At start: reopen the session tabs saved at the last exit, hidden,
        each started the first time it is shown - a shell anew in its folder
        (the home folder when that is gone), a drawn agent on its
        conversation. A shell needs the desktop app's terminal, an agent its
        ``AGENTS`` entry: a tab whose either is missing is left out."""
        from xefm import agents
        from xefm.terminal_sessions import AGENT, SHELL, saved_tabs
        if not getattr(self.config, "RESTORE_SESSIONS", True):
            return
        try:
            saved = saved_tabs(self.state_manager.get_state(_SESSION_TABS_KEY, []))
        except Exception as e:
            getLogger("Terminal").error(f"Could not read the session tabs: {e}")
            return
        if not saved:
            return
        terminal = not in_terminal() and self._terminal_unavailable() is None
        drawn: dict = {}
        if any(kind == AGENT for kind, *_ in saved) and not agents.turned_off(self.config):
            drawn = {e["name"]: e for e in agents.available(self.config) if agents.drawn(e)}
        restored = 0
        for kind, *rest in saved:
            try:
                if kind == SHELL and terminal:
                    cwd, name = rest
                    if not os.path.isdir(cwd):
                        cwd = os.path.expanduser("~")
                    if self._new_shell_session(cwd, show=False, name=name,
                                               start=False) is not None:
                        restored += 1
                elif kind == AGENT and rest[0].agent in drawn:
                    record = rest[0]
                    self._forget_closed(next(
                        (r for r in self._closed_agents()
                         if r.session_id == record.session_id), None))
                    before = len(self._sessions)
                    self._start_agent(drawn[record.agent], resume=record, lazy=True)
                    restored += len(self._sessions) > before
            except Exception as e:
                getLogger("Terminal").error(f"Could not reopen a session tab: {e}")
        if restored:
            self.log_info(_tr.message("log.sessions.reopened_one") if restored == 1
                          else _tr.message("log.sessions.reopened_many", count=restored))

    def _close_terminal_sessions(self) -> None:
        """At exit: hang up every session (the quit confirm said so). A
        drawn agent's conversation is kept, to resume next time."""
        for session in self._sessions:
            self._sessions.remove(session)
            try:
                self._remember_closed(session)
            except Exception as e:
                getLogger("Terminal").error(
                    f"Could not keep the conversation of {session.name}: {e}")
            try:
                session.view.close()
            except Exception as e:
                getLogger("Terminal").error(
                    f"Could not close terminal session {session.name}: {e}")
            if session.cleanup is not None:
                session.cleanup()

    def _screen_label(self, screen, *, full: bool = False) -> str:
        """A screen's row in the switcher: the file manager or the session
        (what runs in it, where), then what is open on top of it. ``full``
        puts the session's name first, to tell apart rows that read the
        same."""
        from xefm.screens import ACTIVITY, FILES
        if screen.kind == FILES:
            base = _tr.label("screens.file_manager")
        elif screen.kind == ACTIVITY:
            base = _tr.label("screens.activity_tab")
        else:
            base = screen.session.full_label if full else screen.session.label
        on_top = self._screen_top_text(screen)
        return f"{base} - {on_top}" if on_top else base

    def _screen_top_text(self, screen) -> str:
        """``viewing NAME`` when a viewer is open on ``screen``, else ""."""
        for layer in reversed(self._screens.layers(screen)):
            path = getattr(layer, "path", None) or getattr(layer, "left_path", None)
            if path is not None and hasattr(layer, "palette_actions") \
                    and layer is not getattr(screen.session, "view", None):
                return f"viewing {os.path.basename(str(path)) or path}"
        return ""

    def screens(self) -> None:
        """Screens (#1019): every screen there is now - the file manager's and
        each session's - to go to, close or rename; the overview, not the way
        between them (that is the tabs, ``switch_screen`` and the kind keys).
        Starting a session is the ``+`` after the tabs, and a closed AI
        conversation comes back from ``resume_agent``.

        The file manager first, then every session, terminal and AI alike,
        the ones waiting on you first, then the rest used last first; the
        cursor starts on the screen used last that is not on now. Then a row
        that closes every idle session at once. The remove key closes a
        session, the rename key renames it. In terminal mode the sessions are
        the AI agent conversations XeFM draws."""
        from xefm.screens import FILES
        from xefm.terminal_sessions import GROUP_AGENT, ago
        sessions = list(self._sessions)
        if not self._has_screens() and not sessions:
            self._desktop_only("Screens")
            return
        current = self._screens.current
        # Every session, as the tabs hold them whatever their kind: the ones
        # waiting on you first, then the one used last first.
        rows = sorted(sessions, key=lambda s: (
            s.attention is None or s.attention[0] != "attention", -s.last_used_at))
        idle = [s for s in rows if not s.busy]
        close_idle = object()
        files = self._screens.files
        # The Activity screen (the log and the tasks, LOG_PLACEMENT 'tab') is a
        # screen like the file manager's: listed to go to, never closed.
        activity = self._screens.activity
        fixed = [files, *([activity] if activity is not None else [])]
        items = [*fixed, *rows, *([close_idle] if idle else [])]

        def is_fixed(item) -> bool:
            return any(item is screen for screen in fixed)

        short = [s.label for s in rows]
        labels = {s: (s.full_label if short.count(s.label) > 1 else s.label) for s in rows}

        def screen_of(item):
            return item if is_fixed(item) else item.screen

        def label(item) -> str:
            if item is close_idle:
                n = len(idle)
                return (_tr.label("screens.close_idle_one") if n == 1
                        else _tr.label("screens.close_idle_many", count=n))
            if item is files:
                text = _tr.label("screens.file_manager")
            elif item is activity:
                text = _tr.label("screens.activity_tab")
            else:
                text = labels.get(item, item.label)
            screen = screen_of(item)
            if screen is not None:
                on_top = self._screen_top_text(screen)
                if on_top:
                    text = f"{text} - {on_top}"
            return text

        def right(item) -> str:
            if item is close_idle:
                return ""
            shown = screen_of(item) is current
            if is_fixed(item):
                return "shown" if shown else ""
            kind = "AI" if item.group == GROUP_AGENT else "shell"
            when = "shown" if shown else ago(item.last_used_at)
            return ", ".join(p for p in (kind, item.state, when) if p)

        def accept(item) -> None:
            if item is close_idle:
                self._close_idle_sessions()
            else:
                screen = screen_of(item)
                if screen is not None and self._screens.by_id(screen.id) is screen:
                    self._show_screen(screen)
            self.panel.render()

        def remove(item) -> bool:
            if is_fixed(item) or item is close_idle:
                return False
            self._close_session(item)
            self.log_info(_tr.message("log.remove.closed_terminal_session", name=item.name))
            return True

        def rename(item) -> bool:
            if is_fixed(item) or item is close_idle:
                self.screens()
                return False
            self._rename_screen(item, back=self.screens)
            return True

        dialog = show_filter_list(self.panel, items, title=_tr.title("dlg.screens.title"),
                                  to_label=label, to_right=right, on_accept=accept,
                                  on_remove=remove, remove_label=_tr.label("hint.screens.close"), remove_icon="close", on_rename=rename,
                                  z=70)
        # The screen used last that is not on now: where you most likely go.
        shown = [*fixed, *rows]
        start = next((i for i, s in enumerate(self._screens.recent())
                      if s is not current), None)
        target = self._screens.recent()[start] if start is not None else None
        dialog.list.selected = next(
            (i for i, item in enumerate(shown) if screen_of(item) is target), 0)
        self.panel.render()

    def resume_agent(self) -> None:
        """``resume_agent``: the AI conversations closed in XeFM (#1019) - in
        this run, and kept from earlier ones - to pick one up where it left
        off, in its folder. The closed last first; the remove key forgets one,
        the rename key renames it."""
        from xefm import agents
        from xefm.terminal_sessions import _short, ago
        found = agents.available(self.config)
        drawn = {e["name"] for e in found if agents.drawn(e)}
        closed = [r for r in self._closed_agents() if r.agent in drawn]
        if not closed:
            self.log_info(_tr.message("log.resume_agent.no_closed_ai_conversation_to_resume"))
            self.panel.render()
            return

        def remove(record) -> bool:
            self._forget_closed(record)
            return True

        def rename(record) -> bool:
            self._rename_screen(record, back=self.resume_agent)
            return True

        show_filter_list(self.panel, closed, title=_tr.title("dlg.resume_agent.title"),
                         to_label=lambda r: f"{r.title} - {_short(r.cwd)}",
                         to_right=lambda r: f"{r.agent}, closed {ago(r.closed_at)}",
                         on_accept=lambda r: self._resume_agent(r),
                         on_remove=remove, remove_label=_tr.label("hint.resume_agent.forget"), on_rename=rename, z=70)
        self.panel.render()

    def _close_idle_sessions(self) -> None:
        """Close every session closing would not interrupt: a shell at its
        prompt, a program that ended, an agent between turns (kept to
        resume)."""
        idle = [s for s in self._sessions if not s.busy]
        for session in idle:
            self._close_session(session)
        if idle:
            self.log_info(_tr.message("log.sessions.closed_idle_one") if len(idle) == 1
                          else _tr.message("log.sessions.closed_idle_many", count=len(idle)))
        self.panel.render()

    def _rename_screen(self, item, back=None) -> None:
        """Ask for a new title for a session or a closed conversation, then
        go back to the list it was asked from (``back``)."""
        back = back or self.screens
        current = item.title if isinstance(item, ClosedAgent) else \
            (item.title or item.tab_label)

        def done(text) -> None:
            text = (text or "").strip()
            if text:
                item.title = text
                if isinstance(item, ClosedAgent):
                    self._save_closed_agents()
            back()

        show_input(self.panel, title=_tr.title("dlg.rename_screen.title"), prompt=_tr.label("dlg.rename_screen.prompt"), text=current,
                   on_accept=done, on_cancel=back)
        self.panel.render()

    # --- xefmctl: shells talking back (#900) ------------------------------------

    def _remote(self):
        """The socket ``xefmctl pane selected`` and friends reach this XeFM on, started
        the first time a shell is about to be given its address. None where
        it cannot be started (logged once)."""
        server = getattr(self, "_remote_server", None)
        if server is None and not getattr(self, "_remote_failed", False):
            from xefm import remote_server
            from xefm.external_programs import xefm_python
            server = remote_server.start(self._remote_handle, python=xefm_python)
            self._remote_server = server
            self._remote_failed = server is None
        return server

    def _with_remote_env(self, env: dict, session: str, policy: str = "user") -> dict:
        """``env`` plus what a shell needs to run ``xefmctl`` against
        this XeFM, as ``session`` with ``policy`` (``"agent"`` restricts what
        it may do; see :mod:`xefm.remote_dispatch`)."""
        server = self._remote()
        if server is not None:
            server.apply_env(env, session, policy)
            env["XEFM_BIN"] = server.bin_dir
        return env

    def _remote_handle(self, req: dict):
        """A request from :mod:`xefm.remote_cli`, on the listener's thread
        (see :mod:`xefm.remote_dispatch`)."""
        from xefm import remote_dispatch
        return remote_dispatch.handle(self, req)

    def edit_config(self) -> None:
        """Open the user's ``~/.xefm/config.py`` in the configured editor
        (``TEXT_EDITOR``), creating it from the template on first use.

        In terminal mode the editor takes over the terminal and blocks, so we
        reload on return (see :meth:`reload_config`). In GUI mode the editor is
        detached into a window of its own (:meth:`_run_editor`) and we return
        before any edit is saved, so auto-reloading here would be premature. We
        leave it to the user to apply changes via Tools ▸ Reload Configuration
        once saved."""
        path = config_manager.config_file
        if not path.exists():
            if config_manager.create_default_config():
                self.log_info(_tr.message("log.edit_config.created_default_config_at", path=path))
            else:
                self.log_error(_tr.message("log.edit_config.could_not_create_config_file_at", path=path))
                return
        argv = self._editor_argv()
        if not argv:
            self.log_warning(_tr.message("log.edit_config.no_editor_configured_set_text_editor_in", path=path))
            return
        if self._editor_in_terminal_view():
            # The editor's exit is known, as in terminal mode: reload then.
            self._run_editor(argv + [str(path)], path.name,
                             on_done=lambda code: self.reload_config())
            return
        if not self._run_editor(argv + [str(path)], path.name):
            return
        if self._editor_blocks():
            self.reload_config()
        else:
            self.log_info(_tr.message("log.edit_config.opened_config_use_tools_reload_configura"))
            self.panel.render()

    #: State key for the keymap preset chosen at first launch or from View >
    #: Keymap.
    _KEYMAP_STATE = "keymap.preset"
    def _apply_keymap_preset(self) -> None:
        """Lay the preset in force over ``config.KEY_BINDINGS`` and rebuild
        every keymap built from it: the app's, and the shared one the help
        dialog and the menus resolve through. ``_keymap_preset`` is None until
        a preset has been chosen; :data:`keymap_presets.FALLBACK` stands in
        until :meth:`run` has asked."""
        chosen = self.state_manager.get_state(self._KEYMAP_STATE, None)
        self._keymap_preset = keymap_presets.resolve(self.config, chosen)
        keymap_presets.apply(self.config, self._keymap_preset)
        self.keys = KeyBindings(self.config.KEY_BINDINGS)
        self._apply_gamepad()
        config_manager._key_bindings = None

    def _apply_gamepad(self) -> None:
        """The backend reads the pad with the same modifiers
        (GAMEPAD_MODIFIERS), face-button layout and confirm button
        (GAMEPAD_LAYOUT / GAMEPAD_CONFIRM, else the setup's answers)."""
        layout, confirm = gamepad_setup.resolve(self.config, self.state_manager)
        kwargs = dict(
            modifiers=tuple(m.lower() for m in _gamepad_keys.modifiers(self.config, warn=False)),
            layout=_gamepad_keys.LAYOUTS[layout])
        # The help, the tips and the hints name a face button by the letter
        # the pad reports (WEST -> X), not by where it sits.
        _gamepad_keys.set_letters(layout, confirm)
        try:
            self.backend.set_gamepad(
                **kwargs, confirm=gamepad_setup.confirm_position(layout, confirm))
        except TypeError:
            # A PuiKit before set_gamepad(confirm=): the bottom button confirms.
            self.backend.set_gamepad(**kwargs)

    #: The gamepad setup being asked (gamepad_setup.Setup), or None.
    _gamepad_setup = None
    #: Asked once this session already: "Later" waits for the next launch.
    _gamepad_asked = False

    def _has_gamepad(self) -> bool:
        caps = getattr(getattr(self, "backend", None), "capabilities", None)
        return bool(caps is not None and caps.supports("gamepad"))

    def _pad_in_hand(self) -> bool:
        """Whether a gamepad is in use, not just possible: the platform takes
        one (Android always says it can) and one was set up or pressed. A
        tablet without a pad never names a button."""
        if not self._has_gamepad():
            return False
        if self.__dict__.get("_gamepad_pressed"):
            return True
        state = getattr(self, "state_manager", None)
        return state is not None and gamepad_setup.settled(self.config, state)

    def setup_gamepad(self) -> None:
        """Tools > Advanced > Gamepad...: ask where the pad's A sits and
        whether A or B confirms, by having the user press the buttons
        (xefm.gamepad_setup). Also asked by itself the first time a gamepad
        button arrives with nothing settled. GAMEPAD_LAYOUT / GAMEPAD_CONFIRM
        in config.py win over the answers, and are said to."""
        if self._gamepad_setup is not None:
            return
        self._gamepad_asked = True
        layout, _confirm = gamepad_setup.resolve(self.config, self.state_manager)
        shown: dict = {"box": None}

        def close_box() -> None:
            box = shown["box"]
            shown["box"] = None
            if box is not None and self.panel.has_layer(box):
                self.panel.remove_layer(box)

        def ask(step: str, note) -> None:
            close_box()
            lines = [_tr.message("gamepad_setup.bottom") if step == "bottom"
                     else _tr.message("gamepad_setup.confirm")]
            if note is not None:
                kind, letter = note
                lines += ["", _tr.message("gamepad_setup.not_bottom", letter=letter)
                          if kind == "not_bottom"
                          else _tr.message("gamepad_setup.not_a_or_b", letter=letter)]
            lines += ["", _tr.message("gamepad_setup.later_hint")]

            def later(_label: str) -> None:
                if shown["box"] is None:
                    return  # replaced by the next step, not answered
                shown["box"] = None
                self._gamepad_setup = None
                self.log_info(_tr.message("log.gamepad_setup.later"))
                self.panel.render()

            shown["box"] = show_message_box(
                self.panel, "\n".join(lines), title=_tr.title("dlg.gamepad_setup.title"),
                icon="question", buttons=(_tr.button("gamepad_setup.later"),),
                default=0, cancel=0, on_result=later, markdown=True)
            self.panel.render()

        def done(answer_layout: str, confirm: str) -> None:
            close_box()
            self._gamepad_setup = None
            self.state_manager.set_state(gamepad_setup.LAYOUT_STATE, answer_layout)
            self.state_manager.set_state(gamepad_setup.CONFIRM_STATE, confirm)
            self._apply_gamepad()
            where = _tr.message("gamepad_setup.where_bottom" if answer_layout == "a-bottom"
                                else "gamepad_setup.where_right")
            self.log_info(_tr.message("log.gamepad_setup.done", where=where,
                                      confirm=confirm.upper()))
            configured = [name for name, value in (
                ("GAMEPAD_LAYOUT", gamepad_setup.configured_layout(self.config, warn=False)),
                ("GAMEPAD_CONFIRM", gamepad_setup.confirm_letter(self.config, warn=False)))
                if value is not None]
            if configured:
                self.log_info(_tr.message("log.gamepad_setup.configured",
                                          settings=", ".join(configured)))
            self.panel.render()

        self._gamepad_setup = gamepad_setup.Setup(layout, ask, done)
        self._gamepad_setup.start()

    def _gamepad_setup_event(self, event) -> bool:
        """A gamepad button: an answer while the setup asks, or - the first
        one with nothing settled - what starts it. True when it was taken."""
        if not (event.type is EventType.KEY and gamepad_setup.is_gamepad_press(event)):
            return False
        if not self.__dict__.get("_gamepad_pressed"):
            self._gamepad_pressed = True
            self._sync_menu_inputs()   # the menu names buttons from now on
        if self._gamepad_setup is not None:
            self._gamepad_setup.press(event)
            self.panel.render()
            return True
        if self._gamepad_asked or gamepad_setup.settled(self.config, self.state_manager):
            return False
        self.setup_gamepad()
        return True

    def _rebuild_keymap(self) -> None:
        """:meth:`_apply_keymap_preset`, then the two surfaces that quote a key
        name instead of reading one on demand: the status bar caches its hint
        line, and the menu holds the shortcut strings resolved when it was
        built. Both were left naming the pre-reload key — the help dialog said
        'D' while the bar and the menu still said 'K' (issue #382)."""
        self._apply_keymap_preset()
        self.key_sequence.cancel()
        self.panel.set_quit_handler(self._on_quit_request, self._quit_shortcut())
        self.status.invalidate()
        self.menu_bar.set_menu(self._build_menu())
        for session in self.__dict__.get("_sessions", ()):
            self._share_menu_bar(session.view)  # the rebuilt bar

    def _keyboard_in_hand(self) -> bool:
        """Whether keys come from a physical keyboard: always on a desktop and
        in a terminal; on a touch device only while one is attached. A keymap
        is a choice about such keys - touch and the gamepad work the same
        under every preset."""
        caps = getattr(self.backend, "capabilities", None)
        if caps is None or not caps.supports("touch"):
            return True
        probe = getattr(self.backend, "hardware_keyboard", None)
        return bool(probe is not None and probe())

    def _maybe_ask_keymap_preset(self, at_launch: bool = False) -> bool:
        """Ask for a keymap once none is chosen and a physical keyboard is in
        hand: at launch, or on a touch device when the first keyboard is
        attached. Without one, :data:`keymap_presets.FALLBACK` stands in and
        nothing is asked. True when the dialog opened.

        A keyboard attached later finds the user in the middle of something -
        a viewer, a dialog, a rename, a terminal. The question waits for the
        bare file list rather than landing on top of that: a key meant for
        the other dialog would answer this one."""
        self._keymap_pending = False
        if self._keymap_preset is not None or self.__dict__.get("_keymap_asked"):
            return False
        if not self._keyboard_in_hand():
            return False
        if not at_launch and not self._on_bare_file_list():
            self._keymap_pending = True    # on_event looks again
            return False
        self._keymap_asked = True
        self._ask_keymap_preset()
        return True

    def _on_bare_file_list(self) -> bool:
        """Nothing over the file list: no dialog, menu, viewer or session
        screen, and no typing into a field or an incremental search."""
        if self.panel.has_layers or self.__dict__.get("_isearch_active"):
            return False
        leaf = self.panel.focused_leaf()
        return not getattr(leaf, "wants_text_input", False)

    def _ask_keymap_preset(self) -> None:
        """Which keymap, asked at the first launch with none chosen — a new
        install and one from before presets alike (#597) — or, on a touch
        device, when the first physical keyboard is attached. None is the
        default, so there is no Cancel and Esc does nothing; one must be
        chosen. Quit before choosing, and the next launch asks again."""
        self._keymap_dialog(first_launch=True)

    def choose_keymap(self) -> None:
        """Tools > Advanced > Keymap…: the first launch's dialog, with each
        preset described, the current one under the cursor, and a Cancel."""
        self._keymap_dialog(first_launch=False)

    def _keymap_dialog(self, first_launch: bool) -> None:
        names = list(keymap_presets.PRESETS)
        labels = [keymap_presets.shown_label(n) for n in names]
        lines = [_tr.message("keymap_dialog.intro"), ""]
        for name, label in zip(names, labels):
            if not first_launch and name == self._keymap_preset:
                lines.append(_tr.message("keymap_dialog.row_current", label=label,
                                         description=keymap_presets.shown_description(name)))
            else:
                lines.append(_tr.message("keymap_dialog.row", label=label,
                                         description=keymap_presets.shown_description(name)))
        lines.append("")
        configured = keymap_presets.canonical(getattr(self.config, "KEY_PRESET", None))
        if not first_launch and configured in keymap_presets.PRESETS:
            lines.append(_tr.message("keymap_dialog.configured", setting=f"KEY_PRESET = {configured!r}"))

        def answered(label: str) -> None:
            if label in labels:
                self.set_keymap_preset(names[labels.index(label)])
            self.panel.render()

        buttons = labels if first_launch else labels + [_tr.button("keymap_dialog.cancel")]
        current = names.index(self._keymap_preset) \
            if self._keymap_preset in names else 0
        show_message_box(
            self.panel, "\n".join(lines).rstrip(), title=_tr.title("dlg.keymap_dialog.title"),
            icon="question", buttons=tuple(buttons),
            default=0 if first_launch else current,
            cancel=None if first_launch else len(labels),
            on_result=answered, markdown=True, dismissable=not first_launch)
        self.panel.render()

    def set_keymap_preset(self, name: str) -> None:
        """Switch to keymap preset ``name`` now and for later sessions. Help,
        the menus and the status bar relabel at once. ``KEY_PRESET`` in
        ``config.py`` wins over this, and is said to."""
        configured = keymap_presets.canonical(getattr(self.config, "KEY_PRESET", None))
        name = keymap_presets.canonical(name)
        if configured and configured != name:
            self.log_warning(_tr.message("log.set_keymap_preset.key_preset_in_config_py_decides_the_keym", configured=f"{configured!r}"))
            return
        self.state_manager.set_state(self._KEYMAP_STATE, name)
        self._rebuild_keymap()
        hint = (" — typing a letter searches; F1 lists every key"
                if keymap_presets.type_ahead(self.config) else "")
        self.log_info(_tr.message("log.set_keymap_preset.keymap", value=keymap_presets.LABELS[self._keymap_preset], hint=hint))
        replaced = keymap_presets.replaced(self.config, name)
        if replaced:
            # A config.py from before the presets were peers carries the whole
            # AFX table, which now replaces this preset's keys too.
            self.log_warning(_tr.message("log.keymap.key_bindings_replace", count=len(replaced), actions=', '.join(replaced[:5]) + (' …' if len(replaced) > 5 else '')))
        self.panel.render()

    def _type_ahead(self, event) -> bool:
        """Under a preset that frees the letters, an unbound typed key starts
        incremental search with that character. True when it did."""
        if not keymap_presets.type_ahead(self.config):
            return False
        char = getattr(event, "char", None)
        if (not char or len(char) != 1 or not char.isprintable() or char == " "
                or set(event.modifiers or ()) & {"ctrl", "alt", "cmd"}):
            return False
        self.enter_isearch(quick=True)
        if not self._isearch_active:
            return False
        # The bar is the top layer now; the key that opened it is its first
        # character.
        self.panel.dispatch_event(event)
        return True

    def choose_layout(self) -> None:
        """View > Layout…: how the active pane presents its rows (#756) — a
        matter of taste and width, chosen per tab and kept across sessions.
        What the folder adds (Git status, tags) is :meth:`choose_extras`."""
        pane = self.active_pane()
        rows = [(layout.name, layout.label) for layout in layouts.all_layouts()]

        def chosen(value) -> None:
            if value is not None:
                self._set_layout(pane, value)
            self.panel.render()

        show_choice_dialog(self.panel, _tr.title("dlg.choose_layout.title"), rows,
                           current=layouts.layout_of(pane).name, on_result=chosen)
        self.panel.render()

    def _set_layout(self, pane: dict, name: str) -> None:
        pane["layout"] = name
        self.log_info(_tr.message("log.set_layout.layout", label=layouts.layout_of(pane).label))
        self.panel.render()

    def _layout_menu(self) -> Menu:
        """View > Layout ▸ — the same choice as :meth:`choose_layout`, rebuilt
        on open so a config reload's layouts appear in it."""
        def is_current(name):
            return lambda: layouts.layout_of(self.active_pane()).name == name
        return Menu(*[
            MenuItem(_builtin_label(_LAYOUT_MENU_IDS, layout.name, layout.label,
                                    layout.source),
                     on_select=(lambda n=layout.name: self._set_layout(self.active_pane(), n)),
                     checked=is_current(layout.name))
            for layout in layouts.all_layouts()], title=_tr.menu("view.layout"))

    @staticmethod
    def _saved_extras(saved) -> dict:
        """A tab's saved extra states, keeping only well-formed ones. A state
        for an extra the config no longer has is kept: it applies again if the
        extra comes back."""
        if not isinstance(saved, dict):
            return {}
        return {k: v for k, v in saved.items()
                if isinstance(k, str) and v in ("on", "off")}

    def _set_extra(self, pane: dict, name: str, state: str) -> None:
        """Auto / On / Off for one extra in ``pane``'s tab, as sort and filter
        are the tab's."""
        extras = dict(pane.get("extras") or {})
        if state == "auto":
            extras.pop(name, None)
        else:
            extras[name] = state
        pane["extras"] = extras
        extra = layouts.get_extra(name)
        shown = extra in layouts.active_extras(pane)
        self.log_info((_tr.message("log.extra.state_shown", extra=extra.label if extra else name, state=state.capitalize())) if shown
                      else _tr.message("log.extra.state_not_shown", extra=extra.label if extra else name, state=state.capitalize()))
        self.panel.render()

    def _extras_menu(self) -> Menu:
        """View > Show ▸ — one submenu per extra with Auto / On / Off, for the
        active pane's tab."""
        def item(extra):
            def is_state(state):
                return lambda: layouts.extra_state(self.active_pane(), extra.name) == state
            label = _builtin_label(_EXTRA_MENU_IDS, extra.name, extra.label, extra.source)
            return MenuItem(label, submenu=Menu(*[
                MenuItem(_tr.menu(_EXTRA_STATE_IDS[state]),
                         on_select=(lambda st=state: self._set_extra(
                             self.active_pane(), extra.name, st)),
                         checked=is_state(state))
                for state in layouts.EXTRA_STATES], title=label))
        return Menu(*[item(e) for e in layouts.all_extras()], title=_tr.menu("view.show"))

    def choose_extras(self) -> None:
        """Pick an extra, then Auto / On / Off for it in this tab — the same
        choice as View > Show ▸, from the keyboard."""
        pane = self.active_pane()
        active = layouts.active_extras(pane)

        def label(extra) -> str:
            state = layouts.extra_state(pane, extra.name).capitalize()
            return f"{extra.label} — {state}{', shown here' if extra in active else ''}"

        rows = [(e.name, label(e)) for e in layouts.all_extras()]

        def picked(name) -> None:
            if name is None:
                self.panel.render()
                return
            states = [(st, st.capitalize()) for st in layouts.EXTRA_STATES]
            show_choice_dialog(
                self.panel, layouts.get_extra(name).label, states,
                current=layouts.extra_state(pane, name),
                on_result=lambda st: (self._set_extra(pane, name, st)
                                      if st else self.panel.render()))
            self.panel.render()

        show_choice_dialog(self.panel, _tr.title("dlg.choose_extras.title"), rows, on_result=picked)
        self.panel.render()

    def resolve_attribute(self) -> None:
        """Resolve an attribute the active pane shows that is worked out only
        when asked — a folder's total size, an ``ATTRIBUTES`` entry with
        ``'compute': 'on_request'`` — for the selection, or the item under the
        cursor. A dialog names the targets and lists those values by name,
        even when there is one, so what is about to run is never a guess.
        Leaving the folder stops it."""
        pane = self.active_pane()
        targets = self._selected_or_focused(pane)
        names = self._resolvable(pane)
        if not names:
            self.log_info(_tr.message("log.resolve_attribute.nothing_to_resolve_this_pane_shows_no_at"))
            return
        if not targets:
            self.log_info(_tr.message("log.resolve_attribute.nothing_to_resolve_no_item_selected_or_u"))
            return
        what = (f"{len(targets)} selected item(s)" if pane["selected_files"]
                else f"'{name_key.compare_name(targets[0])}'")
        rows = [(n, attributes.get(n).label) for n in names]

        def chosen(name) -> None:
            if name is not None:
                self._resolve(pane, name, targets)
            self.panel.render()

        show_choice_dialog(self.panel, _tr.title("dlg.resolve_attribute.title", what=what), rows,
                           on_result=chosen)
        self.panel.render()

    @staticmethod
    def _resolvable(pane: dict) -> list:
        """The on-request attributes ``pane`` shows, in the order it shows them."""
        names = []
        layout = layouts.effective(pane)
        for col in layout.columns:
            for n in [col.attr, *(m.attr for m in col.markers)]:
                attr = attributes.get(n)
                if attr is not None and attr.compute == "on_request" and n not in names:
                    names.append(n)
        return names

    def _resolve(self, pane: dict, name: str, targets: list) -> None:
        """Run one on-request attribute over ``targets`` in the background,
        logging the start and the end."""
        attr = attributes.get(name)
        records = {str(p): a for p, a in pane.get("_listing_entries") or ()}
        if name == "size":
            # A file's size is already shown: only folders count.
            targets = [p for p in targets if records.get(str(p), {}).get("is_dir")]
            if not targets:
                self.log_info(_tr.message("log.resolve.size_no_folder_among_the_items"))
                return
        self.log_info(_tr.message("log.resolve.resolving_for_item_s", label=attr.label, count=len(targets)))

        def done(count: int, cancelled: bool) -> None:
            self._call_later(lambda: self.log_info(
                _tr.message("log.resolve.stopped", attribute=attributes.shown_label(attr)) if cancelled
                else _tr.message("log.resolve.resolved", attribute=attributes.shown_label(attr), count=count)))

        attributes.store_of(pane).request(name, targets, records, on_done=done)

    def reread(self) -> None:
        """Read both panes' directories again — Total Commander's F2. File
        monitoring usually makes it unnecessary; it is for a location nothing
        watches (a network share, a remote) and for a listing in doubt. Every
        attribute value is asked for again too (#633)."""
        attributes.store_of(self.pm.left_pane).clear()
        attributes.store_of(self.pm.right_pane).clear()
        self._relist(self.pm.left_pane)
        self._relist(self.pm.right_pane)
        self.log_info(_tr.message("log.reread.re_read_both_panes"))
        self.panel.render()

    def reload_config(self) -> None:
        """Re-read ``~/.xefm/config.py`` and apply what can change at runtime.

        Key bindings and the config reference threaded through the running
        subsystems (file ops, panes, monitoring, views) are refreshed live, so
        rebindings, file associations, external programs, favorites and editor
        settings take effect immediately, and so do themes and the base font
        (``MONO_FONT_NAME`` / ``FONT_SIZE``). What is read once at launch —
        ``UI_FONT_NAME``, pane and log ratios, monitoring intervals — only
        applies on the next start; we say so rather than pretend otherwise."""
        old_config = self.config
        new_config = config_manager.reload_config()
        # Surface non-fatal validation problems (out-of-range ratios, bad sort
        # mode, …) but still apply — a reload should reflect what's on disk.
        for err in config_manager.validate_config(new_config):
            self.log_warning(_tr.message("log.reload_config.config_warning", err=err))

        self.config = new_config
        # User actions and event hooks reload the same way everything else does:
        # every 'user' entry is dropped and rebuilt from the file just read, so
        # iterating on a custom action is edit-then-reload, with no restart.
        # Before the keymap, which needs them registered to know where a key
        # bound to one of them is reached (#662).
        self._load_user_entries(new_config)
        # The theme list as well, before the menu that lists it is rebuilt:
        # a theme added in config.py or by a newly installed extension joins
        # the picker and the cycle without a restart (#708).
        self._reload_themes(new_config)
        self._apply_base_font(old_config, new_config)
        # The language, and the catalogs read again: the menu rebuilt with the
        # keymap below comes up in it (#882).
        _i18n.set_language(getattr(new_config, "LANGUAGE", _i18n.AUTO))
        # Rebuild the keymap from the (possibly rebound) KEY_BINDINGS, with
        # the keymap preset laid over it again.
        self._rebuild_keymap()
        # Re-point the config reference every long-lived subsystem holds so
        # their on-demand reads pick up the new values without a rebuild.
        for holder in (self._fileops, self.flm, self.pm, self.file_monitor,
                       self.left_view, self.right_view):
            holder.config = new_config

        self._arrange_panes()
        self._sync_activity_screen()   # lays the window out
        self.log_info(_tr.message("log.reload_config.configuration_reloaded_key_bindings_them"))
        self.panel.render()

    def _apply_base_font(self, old_config, new_config) -> None:
        """Hand the backend the new base font when a reload changed
        ``MONO_FONT_NAME`` or ``FONT_SIZE``, so the text resizes without a
        restart (#857). The backend sends every window a RESIZE, on which the
        next frame lays out again, and the file panes measure again because
        PuiKit's ``measure_epoch`` moved with the font. ``UI_FONT_NAME`` is not part of the
        base font and still waits for the next launch. A backend with one
        font (a terminal) or none to change at run time (the browser)
        inherits the base no-op."""
        if (getattr(old_config, "MONO_FONT_NAME", None) == new_config.MONO_FONT_NAME
                and getattr(old_config, "FONT_SIZE", None) == new_config.FONT_SIZE):
            return
        size, family = new_config.FONT_SIZE, new_config.MONO_FONT_NAME
        if (not isinstance(size, int) or not _FONT_SIZE_MIN <= size <= _FONT_SIZE_MAX
                or (family is not None and (not isinstance(family, str) or not family.strip()))):
            return  # validate_config has already said what is wrong
        if getattr(old_config, "FONT_SIZE", None) != size:
            # The size just written in config.py is the one wanted now, over
            # one adjusted from the menu; a new face alone keeps that one.
            self._font_size_override = None
        self._push_base_font(new_config)

    def _push_base_font(self, config) -> None:
        """Give the backend the base font for ``config`` at the size in force.
        The file panes measure again on their own: PuiKit moves its
        ``measure_epoch`` with the new font, and they key their widths on it."""
        self.backend.set_base_font(_base_font(config, self._font_size_override))

    def _configured_font_size(self) -> int:
        """``FONT_SIZE`` from the config, or the default 12 when it is not a
        valid size (``validate_config`` reports that one)."""
        size = getattr(self.config, "FONT_SIZE", 12)
        if isinstance(size, int) and _FONT_SIZE_MIN <= size <= _FONT_SIZE_MAX:
            return size
        return 12

    def _step_font_size(self, step: int) -> None:
        """Make the text one point larger (``step`` 1) or smaller (-1) for
        this run, or put it back to ``FONT_SIZE`` (0). Not saved: the next
        launch starts from ``config.py`` again. A terminal draws in its own
        font, which XeFM cannot change, so there this only says so."""
        if not self._fonts_adjustable():
            self.log_warning(_tr.message("log.step_font_size.font_size_set_by_the_terminal_use_the_te"))
            return
        base = self._configured_font_size()
        current = self._font_size_override or base
        size = base if step == 0 else max(_FONT_SIZE_MIN, min(_FONT_SIZE_MAX, current + step))
        if size == current:
            if step:
                limit = "largest" if step > 0 else "smallest"
                self.log_info(_tr.message("log.step_font_size.font_size_pt_is_the", size=size, limit=limit))
            return
        self._font_size_override = None if size == base else size
        self._push_base_font(self.config)
        note = " (FONT_SIZE)" if size == base else " until XeFM quits"
        self.log_info(_tr.message("log.step_font_size.font_size_pt", size=size, note=note))

    def _reload_themes(self, config) -> None:
        """Rebuild ``self.themes`` from ``config`` and stay on the active theme by
        name, re-applied so edits to it show at once. A theme that is gone falls
        back to the first one, as a launch would."""
        name = self.themes[self._theme_index][0]
        self.themes = _build_theme_list(config)
        index = next((i for i, (n, _t) in enumerate(self.themes) if n == name), 0)
        self._apply_theme(index)

    def _log_file_users(self, path) -> None:
        """Name in the log who holds ``path`` open, after a single-file
        operation (a rename) failed because it is in use (#916). The lookup
        runs off the UI thread; nothing is logged when it finds no one."""
        def worker() -> None:
            try:
                users = file_users.find_users([path], timeout=10.0)
            except file_users.LookupUnavailable:
                return
            if users:
                line = _tr.message("log.file_users.in_use", path=path, users=file_users.describe(users))
                self._call_later(lambda: (self.log_info(line), self.panel.render()))

        threading.Thread(target=worker, name="xefm-file-users", daemon=True).start()

    def show_file_users(self, paths: list | None = None) -> None:
        """List the programs that have the selection (or the cursor's item)
        open — or, given ``paths``, those (#916). A directory counts what is
        open inside it, a mount point what is open on the volume. The lookup
        runs as a task (``lsof`` on a large tree takes a while) and its answer
        comes up as a message box; only items on this computer are looked
        up."""
        if paths is None:
            paths = self._selected_or_focused(self.active_pane())
        local = [p for p in paths
                 if file_users.is_local(p) and not self._is_archive(p)]
        if not local:
            if paths:
                self.log_warning(_tr.message("log.file_users.local_only"))
            else:
                self.log_info(_tr.message("log.file_users.no_item"))
            self.panel.render()
            return
        what = (local[0].name or str(local[0])) if len(local) == 1 \
            else f"{len(local)} items"
        task = Task(_tr.label("file_users.task", what=what), config=self.config,
                    kind="file_users", busy_label=_tr.label("file_users.looking"), exclusive=False)

        def run(t: Task) -> dict:
            try:
                return {"users": file_users.find_users(local, cancelled=t.cancelled)}
            except file_users.LookupUnavailable as exc:
                return {"unavailable": str(exc)}

        def on_done(res: dict) -> None:
            if "users" not in res:
                why = res.get("unavailable") or res.get("error") or "cancelled"
                self.log_warning(_tr.message("log.show_file_users.cannot_list_the_programs_using", what=what, why=why))
                self.panel.render()
                return
            users = res["users"]
            if users:
                lines = [f"**{len(users)}** program(s) have {md_escape(what)} open:", ""]
                lines += [f"- {md_escape(u.label())}" for u in users]
                self.log_info(_tr.message("log.show_file_users.is_in_use_by", what=what, describe=file_users.describe(users)))
            else:
                lines = [f"No program has {md_escape(what)} open."]
                self.log_info(_tr.message("log.show_file_users.no_program_has_open", what=what))
            show_message_box(self.panel, "\n".join(lines), title=_tr.title("dlg.show_file_users.title"),
                             icon="info", buttons=(_tr.button("dlg.show_file_users.button.ok"),), markdown=True)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def file_details(self) -> None:
        """Show stat details for the focused entry — or an aggregate summary plus
        per-item details for a multi-file selection — in a scrollable Markdown
        dialog, reusing the shared text-dialog.

        Each entry renders as a heading followed by a GFM table of its stat
        fields, so the values line up in a real column instead of hand-padded.

        Directories additionally get live "Total size" / "On disk" / "Contents"
        rows: a background walk (:class:`xefm.disk_usage.UsageScan`) totals their
        recursive size and item counts while the dialog is already open, and a
        throttled animation tick swaps updated Markdown in place — the dialog
        opens instantly and the numbers climb until the walk finishes. Closing
        the dialog cancels the walk.

        "Total size" and "On disk" are Finder's two numbers — how long the files
        are, and how much of the volume they take up. They only differ on a tree
        holding something sparse, compressed or cloned, and one row called "Disk
        usage" used to show the former under the latter's name (issue #275). The
        "On disk" row appears only for a backend that can report an allocation,
        decided per root before the document is built so its shape stays fixed
        across the in-place swaps."""
        import datetime as _dt
        import stat as _stat
        pane = self.active_pane()
        files = pane["files"]
        if not files:
            self.log_info(_tr.message("log.file_details.no_file_to_show_details_for"))
            return
        selected = [f for f in files if str(f) in pane["selected_files"]]
        targets = selected if selected else [files[pane["focused_index"]]]

        # Content search-results panes carry a per-file matched line/text map;
        # empty for a normal or filename-results pane (no extra row then).
        virtual = pane.get("virtual")
        match_meta = virtual["meta"] if virtual and virtual.get("mode") == "content" else {}

        def _md_escape(text: str) -> str:
            # Keep a filename with Markdown-significant characters (``|`` splits a
            # table cell, ``*``/``_``/`` ` `` are emphasis) rendering literally.
            for ch in "\\`*_[]|":
                text = text.replace(ch, "\\" + ch)
            return text

        # Directories whose recursive size/counts the background walk fills in.
        # Symlinks to directories are excluded — the walk never follows links.
        dir_roots = []
        for t in targets:
            try:
                if t.is_dir() and not t.is_symlink():
                    dir_roots.append(t)
            except Exception:
                pass
        scan = UsageScan(dir_roots)
        # Which roots get an "On disk" row. Settled before the document exists,
        # so a rebuild never adds or drops a line under the restored scroll
        # offset — see reports_allocation.
        alloc_roots = {str(r) for r in dir_roots if reports_allocation(r)}

        def _size_cell(nbytes, done, errors) -> str:
            value = _tr.label("details.size_value", size=format_size(nbytes), bytes=f"{nbytes:,}")
            if done:
                return value + (" — *" + _tr.label("details.unreadable", count=errors) + "*" if errors else "")
            if scan.cancelled:
                # Only visible on a backend with no animation ticks (the walk
                # was dropped before it started) — never claim "scanning".
                return "*" + _tr.label("details.na") + "*"
            return value + " — *" + _tr.label("details.scanning") + "*"

        def _alloc_cell(nbytes, done) -> str:
            # None means the walk met an entry whose allocation the volume did
            # not report, so the sum is missing terms — say so rather than show
            # a total that reads low.
            if nbytes is None:
                return "*" + _tr.label("details.unavailable") + "*"
            return _size_cell(nbytes, done, 0)

        def _usage_rows(root):
            # Two or three live table rows bound to one root's running totals;
            # called on every rebuild, so it reads the counters fresh each time.
            totals = scan.totals[str(root)]
            on_disk_row = str(root) in alloc_roots
            def rows() -> str:
                if scan.cancelled and not totals.done:
                    counts = "*" + _tr.label("details.na") + "*"
                else:
                    counts = _tr.label('details.counts', files=f"{totals.files:,}", folders=f"{totals.dirs:,}")
                # The unreadable-directories note belongs to the pair of size
                # rows once, not to each of them.
                out = [f"| {_tr.label('details.total_size')} | {_size_cell(totals.bytes, totals.done, totals.errors)} |"]
                if on_disk_row:
                    out.append(f"| {_tr.label('details.on_disk')} | {_alloc_cell(totals.on_disk, totals.done)} |")
                out.append(f"| {_tr.label('details.contents')} | {counts} |")
                return "\n".join(out)
            return rows

        # The attributes the entries have beyond the table's own fields — tags,
        # an ATTRIBUTES entry, an extension's (#789). What the pane already
        # holds shows at once; the rest is computed for these entries while the
        # dialog is open, as their folder totals are.
        store = attributes.store_of(pane)
        records = {str(p): a for p, a in pane.get("_listing_entries") or ()}
        shown = ("name", "ext", "size", "mtime")
        attr_names = [n for n in attributes.names() if n not in shown]
        fill = {"names": set(), "cancel": None, "done": True}

        def _attr_rows(entry):
            key = str(entry)
            names = [n for n in attr_names if attributes.get(n).applies_to(entry)]
            if not names:
                return None
            # A synchronous value (a .xft tree's declared one) is never in
            # the store: it is read where it is, never waited for.
            fill["names"].update(n for n in names if not attributes.get(n).is_sync
                                 and not store.value(key, n)[0])
            def rows() -> str:
                out, pending = [], False
                for n in names:
                    if attributes.get(n).is_sync:
                        found, value = True, store.get(entry, records.get(key, {}), n)
                    else:
                        found, value = store.value(key, n)
                    if not found:
                        pending = True
                    elif attributes.has_value(value):
                        attr = attributes.get(n)
                        out.append(f"| {_md_escape(attributes.shown_label(attr))} | "
                                   f"{_md_escape(layouts.words(attr, value))} |")
                if pending and not fill["done"]:
                    out.append(f"| {_tr.label('details.attributes')} | *{_tr.label('details.reading')}* |")
                return "\n".join(out)
            return rows

        def details(entry) -> list:
            out = [f"### {_md_escape(entry.name)}", ""]
            try:
                is_symlink = entry.is_symlink()
            except Exception:
                is_symlink = False
            try:
                st = entry.stat()
            except Exception as exc:
                # A broken symlink can't be stat()'d (the target is gone), so
                # fall back to the link's own metadata rather than bailing out.
                try:
                    st = entry.lstat() if is_symlink else None
                except Exception:
                    st = None
                if st is None:
                    out += ["*" + _tr.label("details.stat_unavailable", error=_md_escape(str(exc))) + "*", ""]
                    return out
            # ``is_dir``/``is_file`` follow the link, so check ``is_symlink``
            # first — otherwise a symlink to a directory reads as "Directory".
            try:
                if is_symlink:
                    kind = _tr.label("details.kind.symlink_dir") if entry.is_dir() else \
                           (_tr.label("details.kind.symlink_file") if entry.is_file() else _tr.label("details.kind.symlink_broken"))
                elif entry.is_dir():
                    kind = _tr.label("details.kind.directory")
                else:
                    kind = _tr.label("details.kind.file")
            except Exception:
                kind = _tr.label("details.kind.symlink") if is_symlink else _tr.label("details.kind.file")
            mtime = _dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            out += [
                f"| {_tr.label('details.field')} | {_tr.label('details.value')} |",
                "| --- | --- |",
                f"| {_tr.label('details.path')} | `{entry}` |",
                f"| {_tr.label('details.type')} | {kind} |",
                f"| {_tr.label('details.size')} | {_tr.label('details.bytes', count=f'{st.st_size:,}')} |",
            ]
            if str(entry) in scan.totals:
                out.append(_usage_rows(entry))
            out += [
                f"| {_tr.label('details.modified')} | {mtime} |",
                f"| {_tr.label('details.permissions')} | `{_stat.filemode(st.st_mode)}` |",
            ]
            # On a content search-results pane, surface the matched line as extra
            # metadata (kept in virtual['meta']; not shown in the list itself).
            m = match_meta.get(str(entry))
            if m is not None:
                out.append(f"| {_tr.label('details.match')} | {_tr.label('details.match_line', line=m['line'])}: `{_md_escape(m['text'])}` |")
            # Last in the table: the rows come and go as values land, and an
            # empty line here would end the table early only where nothing
            # follows it.
            rows = _attr_rows(entry)
            if rows is not None:
                out.append(rows)
            out.append("")
            return out

        if len(targets) == 1:
            segments = details(targets[0])
        else:
            # Non-directory targets' own sizes, summed once; the directories'
            # recursive share comes from the scan's live grand totals. Their
            # allocations are summed the same way, and one target that cannot
            # report its own leaves the selection's on-disk figure unknown —
            # the same rule RootTotals.on_disk applies inside a directory.
            plain_bytes = 0
            plain_alloc = 0
            plain_alloc_known = True
            plain_files = 0
            for t in targets:
                if str(t) in scan.totals:
                    continue
                plain_files += 1
                try:
                    st = t.stat()
                except Exception:
                    plain_alloc_known = False
                    continue
                plain_bytes += st.st_size
                alloc = alloc_from_stat(st)
                if alloc is None:
                    plain_alloc_known = False
                else:
                    plain_alloc += alloc

            # The aggregate can only name an on-disk figure when every part of
            # the selection reports one — every plain file, and every directory
            # whose walk contributes to the total.
            show_alloc = (plain_alloc_known and
                          len(alloc_roots) == len(dir_roots))

            def totals_lines() -> str:
                b, f, d, errors = scan.grand_totals()
                total_files = plain_files + f
                total_dirs = len(dir_roots) + d
                if scan.cancelled and not scan.done:
                    items = "*n/a*"
                else:
                    items = (f"{total_files + total_dirs:,} "
                             f"({total_files:,} files, {total_dirs:,} folders)")
                lines = [
                    f"**Total size:** {_size_cell(plain_bytes + b, scan.done, errors)}"]
                if show_alloc:
                    walked = scan.grand_alloc()
                    lines.append(
                        "**On disk:** " + _alloc_cell(
                            None if walked is None else plain_alloc + walked,
                            scan.done))
                lines.append(f"**Total items:** {items}")
                return "\n\n".join(lines)

            segments = [f"# {len(targets)} items selected", "", totals_lines, ""]
            for t in targets:
                segments += details(t)

        # The document is a mix of fixed lines and callables for the live rows:
        # a rebuild re-renders only the counters, never re-stats the entries.
        def render() -> str:
            return "\n".join(s if isinstance(s, str) else s() for s in segments)

        if fill["names"]:
            fill["done"] = False
        source = render()
        closed = []

        def close() -> None:
            closed.append(True)
            scan.cancel()
            if fill["cancel"] is not None:
                fill["cancel"].set()

        dialog = show_markdown(self.panel, source, title=_tr.title("dlg.file_details.title"), on_close=close)

        if dir_roots or not fill["done"]:
            cache = {"src": source}

            def refresh() -> None:
                src = render()
                if src == cache["src"]:
                    return
                cache["src"] = src
                # set_source resets the scroll to the top; put it back before
                # the next draw so an update never yanks the view.
                offset = dialog.md.offset
                dialog.md.set_source(src)
                dialog.md.offset = offset
                self.panel.render()

            # Ticks fire every frame, but re-parsing the document that often is
            # waste — ~5 Hz reads live; a big multi-selection document (one
            # table per entry) re-parses slower still.
            interval = 0.2 if source.count("\n") < 400 else 0.5
            deadline = [time.monotonic() + interval]

            def tick() -> bool:
                if closed:
                    return False
                if (scan.done or not dir_roots) and fill["done"]:
                    refresh()
                    return False
                now = time.monotonic()
                if now >= deadline[0]:
                    deadline[0] = now + interval
                    refresh()
                return True

            if self.panel.request_animation_ticks(tick):
                if dir_roots:
                    scan.start()
                if not fill["done"]:
                    fill["cancel"] = store.fill(
                        fill["names"], targets, records,
                        on_done=lambda cancelled: fill.update(done=True))
            else:
                # Still backend (no timer to repaint on): drop the walk and
                # the attribute reads rather than leave "scanning…" or
                # "reading…" up forever.
                scan.cancel()
                fill["done"] = True
                refresh()
        self.panel.render()

    def open_with_os(self) -> None:
        """Hand the focused entry to an external program — the deliberate open,
        as opposed to ``open_item``'s open-inside-XeFM. See
        :meth:`_open_entries`; :meth:`open_items_with_os` is the same for the
        selection."""
        focused = self._focused_entry()
        entry = _real_entry(focused)
        if entry is None:
            if focused is not None:
                self.log_warning(_tr.message("log.open_with_os.points_at_no_file", name=focused.name))
            return
        self._open_entries([entry])

    #: More items than this at once are opened only after a question.
    _OPEN_MANY = 10

    def open_items_with_os(self) -> None:
        """:meth:`open_with_os` for the selection, or the entry under the
        cursor when nothing is selected. Each item goes where its own rule (or
        the OS) sends it. More than :attr:`_OPEN_MANY` items ask first, since
        a stray Select All would otherwise start a program per file."""
        entries = []
        for item in self._selected_or_focused(self.active_pane()):
            real = _real_entry(item)
            if real is None:
                self.log_warning(_tr.message("log.open_items_with_os.points_at_no_file", name=item.name))
            else:
                entries.append(real)
        if not entries:
            return
        if len(entries) <= self._OPEN_MANY:
            self._open_entries(entries)
            return

        def answered(button: str) -> None:
            self.panel.render()
            if _i18n.is_button(button, "dlg.open_items_with_os.button.open"):
                self._open_entries(entries)

        show_message_box(self.panel,
                         _tr.prompt("dlg.open_items_with_os.message", count=len(entries)),
                         title=_tr.title("dlg.open_items_with_os.title"), icon="question",
                         buttons=(_tr.button("dlg.open_items_with_os.button.open"), _tr.button("dlg.open_items_with_os.button.cancel")), default=0, cancel=1,
                         on_result=answered)
        self.panel.render()

    def _open_entries(self, entries: list) -> None:
        """Open ``entries`` outside XeFM, each by its ``open`` rule.

        A rule naming an action runs it on the files it names; a command
        launches once per command, with every file that shares it (falling
        back to the OS default when it cannot be run); an explicit ``None``
        opens nothing; no rule hands the file to the OS default application
        ('open' / 'xdg-open' / ShellExecute). Errors are logged, not raised."""
        pane = self.active_pane()
        actions: dict[str, list] = {}
        groups: dict[tuple, list] = {}
        refused, system = [], []
        for entry in entries:
            action = get_action_for_file(entry.name, "open")
            if action:
                actions.setdefault(action, []).append(entry)
                continue
            command = get_command_for_file(entry.name, "open")
            if command:
                argv, terminal = command
                groups.setdefault((tuple(argv), terminal), []).append(entry)
            elif has_explicit_association(entry.name, "open"):
                refused.append(entry)
            else:
                system.append(entry)
        redraw = False
        for action, group in actions.items():
            redraw = self._run_action_on(pane, action, group) or redraw
        for (command, terminal), batch in groups.items():
            if self._launch_associated(batch, list(command), terminal):
                self.log_info(_tr.message("log.open_entries.opened_with", files_label=self._files_label(batch), value=command[0]))
            else:
                system.extend(batch)
        if refused:
            self.log_warning(_tr.message("log.open_entries.no_external_program_configured_for", files_label=self._files_label(refused)))
        if system:
            self._open_with_system(system)
        if redraw:
            self.panel.render()

    def _open_with_system(self, entries: list) -> None:
        """Hand ``entries`` to the OS default application. macOS ``open``
        takes them all in one call; ShellExecute and ``xdg-open`` take one
        path each."""
        system = platform.system()
        batches = [entries] if system == "Darwin" else [[e] for e in entries]
        opened = []
        for batch in batches:
            try:
                if system == "Darwin":
                    subprocess.run(["open", *[str(e) for e in batch]], check=True)
                elif system == "Windows":
                    # ShellExecute directly, not cmd.exe's `start`: the
                    # shell=True command line quotes only ASCII blanks, so
                    # cmd.exe split a name at a full-width space (U+3000) and
                    # opened its first half (#508).
                    os.startfile(str(batch[0]), cwd=_launch_folder(str(batch[0])))
                else:
                    self._xdg_open(str(batch[0]))
            except Exception as exc:
                self.log_error(_tr.message("log.open_with_system.failed_to_open", files_label=self._files_label(batch), exc=exc))
            else:
                opened.extend(batch)
        if opened:
            self.log_info(_tr.message("log.open_with_system.opened_with_the_default_app", files_label=self._files_label(opened)))

    def _xdg_open(self, path: str) -> None:
        """Open ``path`` in its default app on a system other than macOS and
        Windows: ``xdg-open`` where there is one (a Linux desktop); without it
        (Android, a server) the backend's ``open_url``, which an app platform
        answers (Android hands it to another app) and a terminal backend
        turns into a copy of the path."""
        if shutil.which("xdg-open"):
            subprocess.run(["xdg-open", path], check=True, cwd=_launch_folder(path))
        elif not self.panel.open_url(path):
            raise OSError("xdg-open not found; the path was copied to the clipboard")

    #: State key of the app last chosen in Open With, per file type.
    _OPEN_WITH_STATE = "open_with.last"

    def open_with(self) -> None:
        """Choose, this time, the application that opens the selected files —
        or the focused file (#634). See :mod:`xefm.open_with` for where the
        candidates come from.

        XeFM's ``open_with`` entries are listed first, then the OS's
        applications where they mean something. For several files only the
        candidates that open every one of them are offered, and all the files
        go to the chosen one in one launch. Directories are skipped, and so are
        remote and in-archive files: an application needs a path on disk. The
        app chosen last for a file type is listed first next time."""
        pane = self.active_pane()
        files = []
        for target in self._selected_or_focused(pane):
            entry = _real_entry(target)
            if entry is None:
                self.log_warning(_tr.message("log.open_with.points_at_no_file", name=target.name))
                continue
            if not self._is_local(entry):
                self.log_warning(_tr.message("log.open_with.external_programs_need_a_local_file", name=entry.name))
                continue
            try:
                if entry.is_dir():
                    self.log_warning(_tr.message("log.open_with.is_a_directory", name=entry.name))
                    continue
            except Exception:
                pass
            files.append(entry)
        if not files:
            self.panel.render()
            return
        paths = [str(e) for e in files]
        candidates = open_with.xefm_candidates([e.name for e in files])
        if open_with.os_apps_available(not in_terminal()):
            candidates += open_with.os_candidates(paths)
        if not candidates:
            message = ("No app can open all selected files." if len(files) > 1
                       else f"No app to open {files[0].name} with.")
            show_message_box(self.panel, message, title=_tr.title("dlg.open_with.title2"), icon="info")
            self.panel.render()
            return
        kind = open_with.type_key(paths)
        remembered = self.state_manager.get_state(self._OPEN_WITH_STATE, None)
        remembered = remembered if isinstance(remembered, dict) else {}
        candidates = open_with.remembered_first(candidates, remembered.get(kind))

        def on_accept(candidate) -> None:
            self.state_manager.set_state(self._OPEN_WITH_STATE,
                                         {**remembered, kind: candidate.key})
            self._open_with_candidate(candidate, files, pane)

        show_filter_list(
            self.panel, candidates,
            title=(_tr.title("dlg.open_with.title", name=files[0].name) if len(files) == 1
                   else _tr.title("dlg.open_with.title_many", count=len(files))),
            to_label=lambda c: c.name,
            to_right=lambda c: "default" if c.default else "",
            to_detail=lambda c: c.detail,
            on_accept=on_accept, region=self._active_pane_region())
        self.panel.render()

    def _can_share(self) -> bool:
        """Whether there is a share sheet to offer files to (PuiKit's
        ``os_share``): the desktop app on macOS and Windows, and XeFM Pocket.
        A terminal has none, and the command is left out there."""
        caps = getattr(getattr(self, "backend", None), "capabilities", None)
        return bool(caps is not None and caps.supports("os_share"))

    def share_files(self) -> None:
        """Offer the selected files - or the focused file - to other apps
        through the platform's share sheet (mail, messages, AirDrop, Nearby
        Sharing, Quick Share, ...). The sheet hangs from the cursor row where
        it is a popover. Directories are skipped, and so are remote and
        in-archive files: the sheet takes files on disk, as Open With does."""
        if not self._can_share():
            return
        pane = self.active_pane()
        files = []
        for target in self._selected_or_focused(pane):
            entry = _real_entry(target)
            if entry is None:
                self.log_warning(_tr.message("log.share_files.points_at_no_file", name=target.name))
                continue
            if not self._is_local(entry):
                self.log_warning(_tr.message("log.share_files.needs_a_local_file", name=entry.name))
                continue
            try:
                if entry.is_dir():
                    self.log_warning(_tr.message("log.share_files.is_a_directory", name=entry.name))
                    continue
            except Exception:
                pass
            files.append(entry)
        if not files:
            self.panel.render()
            return
        anchor = None
        if pane["files"]:
            anchor = self._active_view().row_rect(pane["focused_index"])
        label = self._files_label(files)
        if self.panel.share_files([str(e) for e in files], anchor=anchor):
            self.log_info(_tr.message("log.share_files.offered", files_label=label))
        else:
            self.log_warning(_tr.message("log.share_files.not_offered", files_label=label))
        self.panel.render()

    def _open_with_candidate(self, candidate, files: list, pane: dict) -> None:
        """Launch the Open With row ``candidate`` on ``files``. XeFM's entries
        run as a ``PROGRAMS`` entry does — the pane's directory, the ``XEFM_*``
        environment, ``'terminal': True`` honored — but with absolute paths;
        the OS's applications get the files the way Finder or Explorer hands
        them over."""
        from xefm.external_programs import program_wants_terminal
        label = self._files_label(files)
        if candidate.source == open_with.XEFM:
            program = candidate.program
            env, cwd = self._program_env(pane)
            self._launch_program(program["name"],
                                 list(program["command"]) + [str(e) for e in files],
                                 cwd=cwd, env=env,
                                 terminal=program_wants_terminal(program))
            return
        try:
            open_with.launch(candidate, [str(e) for e in files])
        except Exception as exc:
            self.log_error(_tr.message("log.open_with_candidate.failed_to_open_with", label=label, name=candidate.name, exc=exc))
        else:
            self.log_info(_tr.message("log.open_with_candidate.opened_with", label=label, name=candidate.name))
        self.panel.render()

    def reveal_in_os(self) -> None:
        """Reveal the focused entry in the OS file manager (Finder / Explorer),
        falling back to opening its parent directory elsewhere."""
        focused = self._focused_entry()
        entry = _real_entry(focused)
        if entry is None:
            if focused is not None:
                self.log_warning(_tr.message("log.reveal_in_os.points_at_no_file", name=focused.name))
            return
        if not _has_os_file_manager():
            # Android, or a Linux without xdg-open: nothing to show it in.
            self.log_warning(_tr.message("log.reveal_in_os.no_file_manager", name=entry.name))
            return
        system = platform.system()
        try:
            if system == "Darwin":
                subprocess.run(["open", "-R", str(entry)], check=True)
            elif system == "Windows":
                subprocess.run(["explorer", "/select,", str(entry)], check=True)
            else:
                subprocess.run(["xdg-open", str(entry.parent)], check=True)
        except Exception as exc:
            self.log_error(_tr.message("log.reveal_in_os.failed_to_reveal", name=entry.name, exc=exc))
        else:
            self.log_info(_tr.message("log.reveal_in_os.revealed", name=entry.name))

    def _sort_menu(self) -> Menu:
        """The menu-bar's 'Sort By' submenu, over the same keys the sort dialog
        offers (the keyboard path — ``show_sort_menu`` — opens the specialized
        dialog instead, see :mod:`xefm.sort_dialog`). A live ``checked``
        predicate marks the active pane's current mode.

        Built from :func:`xefm.sort_keys.rows` rather than a fixed four, so a key
        a config registered appears here as well as in the dialog. The menu is
        rebuilt on demand, which is what makes a config reload show up in it."""
        return Menu(*[
            MenuItem(_builtin_label(_SORT_MENU_IDS, mode, label,
                                    "user" if (sort_keys.get(mode) or {}).get("label") else "builtin"),
                     on_select=(lambda m=mode: self._set_sort(m)),
                     checked=(lambda m=mode: self.active_pane()["sort_mode"] == m))
            for mode, label, _hotkey in sort_keys.rows()
        ], SEPARATOR,
            MenuItem(_tr.menu("view.sort_by.reverse"), on_select=self._toggle_reverse,
                     checked=lambda: self.active_pane()["sort_reverse"]),
            title=_tr.menu("view.sort_by"))

    def show_sort_menu(self) -> None:
        """Open the sort dialog over the active pane (the 's' key): Up/Down pick
        the key, Left/Right the order, F/E/S/T apply a key directly, with an
        example of the resulting order at the bottom (issue #237)."""
        pane = self.active_pane()
        overlay = self._sort_overlay(pane)

        def on_result(result) -> None:
            if result is not None:
                mode, reverse = result
                if mode.startswith(self._ATTR_SORT):
                    pane["sort_overlay"] = {"attr": mode[len(self._ATTR_SORT):],
                                            "reverse": reverse,
                                            "path": str(pane["path"])}
                else:
                    pane["sort_mode"], pane["sort_reverse"] = mode, reverse
                    pane["sort_overlay"] = None
                self._resort(pane)
                self.log_info(_tr.message("log.on_result.sort", get_sort_description=self.flm.get_sort_description(pane)))
            self.panel.render()

        if overlay is not None:
            mode, reverse = self._ATTR_SORT + overlay[0], overlay[2]
        else:
            mode, reverse = pane["sort_mode"], pane["sort_reverse"]
        show_sort_dialog(self.panel, mode=mode, reverse=reverse,
                         extra=self._attribute_sort_rows(pane),
                         region=self._active_pane_region(), on_result=on_result)
        self.panel.render()

    #: The sort dialog's mode prefix for an attribute sort (``attr:git.status``).
    _ATTR_SORT = "attr:"

    def _attribute_sort_rows(self, pane: dict) -> list:
        """The sort dialog's rows for what the pane shows: one per column of
        its layout, and per attribute of its active extras, that is not already
        a sort key — offered once every row has its value (an on-request one
        at once — rows not computed go last)."""
        layout = layouts.layout_of(pane)
        store = attributes.store_of(pane)
        entries = pane.get("_listing_entries") or ()
        records = {str(p): a for p, a in entries}
        files = pane.get("files") or []
        names = [c.attr for c in layout.columns]
        for extra in layouts.active_extras(pane):
            names += [c.column.attr for c in extra.columns]
            names += [m.marker.attr for m in extra.markers]
        rows, seen = [], set()
        for name in names:
            attr = attributes.get(name)
            if attr is None or name in seen:
                continue
            if name in attributes.SORT_MODE_OF and attr.compute != "on_request":
                continue
            seen.add(name)
            ready = store.ready(name, files, records)
            note = ("this folder only" if ready
                    else "still computing — this folder only")
            label = attributes.shown_label(attr)
            if attr.compute == "on_request":
                note = "this folder only — rows not calculated go last"
            if name in attributes.SORT_MODE_OF:
                # Beside the built-in Size, which orders files only.
                label, note = (f"{label} with folder totals",
                               "this folder only — folders not calculated go last")
            rows.append((self._ATTR_SORT + name, label, ready, note))
        return rows

    #: Keyboard nudge for the pane boundary / log height (fraction of the split),
    #: and the page size (lines) for keyboard log scrolling.
    _PANE_STEP = 0.05
    _LOG_STEP = 0.05
    _LOG_PAGE = 10.0

    @staticmethod
    def _nudge(splitter, delta: float) -> None:
        """Shift a Splitter's fraction by ``delta`` from the keyboard, clamped to
        a sane range so a pane can't be nudged to nothing (the mouse-drag path has
        its own base-unit min-size clamp; this keeps the keyboard path safe too)."""
        splitter.fraction = max(0.1, min(0.9, splitter.fraction + delta))

    def _theme_menu(self, sc=lambda _name: None) -> Menu:
        """The View menu's 'Theme' submenu: Next Theme first, then every theme
        — built-in and user-registered (``config.THEMES``) — with a live
        ``checked`` predicate marking the active one (mirrors ``_sort_menu``).
        ``sc`` gives an action's shortcut label."""
        return Menu(
            MenuItem(_tr.menu("view.theme.next"), on_select=lambda: self._menu("toggle_color_scheme"),
                     shortcut=sc("toggle_color_scheme")),
            SEPARATOR,
            *[MenuItem(name, on_select=(lambda i=i: self._select_theme(i)),
                       checked=(lambda i=i: self._theme_index == i))
              for i, (name, _theme) in enumerate(self.themes)],
            title=_tr.menu("view.theme"))

    def _has_screens(self) -> bool:
        """Whether there are screens to switch between: always in the desktop
        app (terminal sessions); in terminal mode, which hands its terminal
        over (#900), only with an AI agent XeFM draws set up (#959)."""
        if not in_terminal():
            return True
        config = getattr(self, "config", None)
        if config is None:
            return False
        from xefm import agents
        return any(agents.drawn(e) for e in agents.entries(config))

    def _terminal_menu(self, sc) -> list:
        """Tools > Screens: in the desktop app, and in terminal mode with an
        AI agent XeFM draws (#959); terminal mode otherwise hands its
        terminal over and has no screens to show (#900). It is enabled with
        no session too - it starts one."""
        if not self._has_screens():
            return []
        return [
            MenuItem(_tr.menu("tools.switch_screen"), on_select=self.switch_screen,
                     shortcut=sc("switch_screen"), when="always"),
            MenuItem(_tr.menu("tools.screens"), on_select=self.screens,
                     shortcut=sc("screens"), when="always"),
        ]

    def _fonts_adjustable(self) -> bool:
        """Whether XeFM chooses the faces and sizes it draws in (the backend's
        ``fonts`` capability) - not a terminal, which draws in its own."""
        caps = getattr(getattr(self, "backend", None), "capabilities", None)
        return bool(caps is not None and caps.supports("fonts"))

    def _font_size_menu(self, sc) -> list:
        """View > Font Size, in the desktop app only: a terminal draws in its
        own font, so there is nothing for it to change there."""
        if not self._fonts_adjustable():
            return []
        return [MenuItem(_tr.menu("view.font_size"), when="always", submenu=Menu(
            MenuItem(_tr.menu("view.font_size.larger"), on_select=lambda: self._menu("increase_font_size"),
                     shortcut=sc("increase_font_size")),
            MenuItem(_tr.menu("view.font_size.smaller"), on_select=lambda: self._menu("decrease_font_size"),
                     shortcut=sc("decrease_font_size")),
            MenuItem(_tr.menu("view.font_size.default_size"), on_select=lambda: self._menu("reset_font_size"),
                     when=lambda: self._font_size_override is not None,
                     shortcut=sc("reset_font_size")),
            title=_tr.menu("view.font_size")))]

    def _apply_theme(self, index: int) -> None:
        """Switch the active palette. One assignment recolors every widget: the
        chrome and file lists read the theme at draw time, and the surface-role
        backgrounds re-resolve on the next render. The choice is persisted so the
        next launch reopens on it (see the theme restore in ``__init__``)."""
        self._theme_index = index % len(self.themes)
        name, theme = self.themes[self._theme_index]
        self.panel.theme = theme
        self._apply_post_effect(theme)
        self._apply_background(theme)
        self._apply_foreground(theme)
        self._apply_scene_budget(theme)
        self._apply_surface_opacity(theme)
        self._apply_appearance(theme)
        self.state_manager.set_state("theme", name)  # remember across restarts
        self.log_info(_tr.message("log.apply_theme.theme", name=name))

    def _apply_post_effect(self, theme: Theme) -> None:
        """Push the theme's recommended post-processing effect (or ``None`` to
        clear) to the backend, so switching to a CRT-style theme turns the effect
        on and switching away turns it off. A backend without the ``post_effects``
        capability (a terminal) inherits the base no-op, so this never branches on
        the backend."""
        self.backend.set_post_effect(theme.extras.get("post_effect"))

    def _apply_background(self, theme: Theme) -> None:
        """Push the theme's recommended background behind the UI to the backend, or
        ``None`` to clear it — an animated scene (see ``xefm.background_shaders``)
        or a wallpaper image (only Sci-Fi opts in among the built-in themes, and the
        sample Phosphor in ``_config.py``), turned on when the theme becomes active and off when
        you switch away, exactly like ``_apply_post_effect``. The descriptor was
        built per theme in ``_theme`` with its color (theme foreground) and backdrop
        (theme background) baked in, so an animation stays on-palette and reads on
        light themes too. A backend without the ``background_shader`` capability (a
        terminal) inherits the base no-op, so this never branches on the backend."""
        self.backend.set_background(theme.extras.get("background"))

    def _apply_foreground(self, theme: Theme) -> None:
        """Push the theme's scene over the UI (``foreground_animation``) to the
        backend, or ``None`` to clear it, as ``_apply_background`` does the one
        behind. A backend without the ``foreground_shader`` capability (a
        terminal) inherits the base no-op."""
        self.backend.set_foreground(theme.extras.get("foreground"))

    def _apply_scene_budget(self, theme: Theme) -> None:
        """Push each scene's share of the GPU (``animation_budget``,
        ``foreground_animation_budget``; a quarter each unless the theme says).
        On XeFM Pocket the background takes ``pocket_animation_budget``, 60%
        unless the theme says."""
        bg, fg = theme.extras.get("scene_budget", (_SCENE_BUDGET, _SCENE_BUDGET))
        if sys.platform == "android":
            bg = theme.extras.get("pocket_scene_budget", _POCKET_SCENE_BUDGET)
        # A test device's override (xefm.background_experiment; absent elsewhere).
        from xefm.background_experiment import budget as _experiment_budget
        override = _experiment_budget()
        if override is not None:
            bg = override
        self.backend.set_scene_budget(background=bg, foreground=fg)

    def _apply_surface_opacity(self, theme: Theme) -> None:
        """Push the theme's ``opacity`` — how opaque the UI's surface fills are, so a
        wallpaper (the 3D cube today, a static image later) shows *through* them where
        it is < 1 — to the backend, ``1`` (fully opaque, the default) when the theme
        names none. Deliberately separate from ``_apply_background``: it is one
        per-theme knob reused across background kinds, not a property of the cube. A
        backend that can't composite (a terminal) inherits the base no-op."""
        self.backend.set_surface_opacity(theme.extras.get("opacity", 1.0))

    def _apply_appearance(self, theme: Theme) -> None:
        """Tell the OS whether the theme is light or dark, so what it draws for
        XeFM -- the title bar, and on macOS the native menus -- matches the
        theme instead of the OS setting: Light+ no longer sits under a dark
        title bar (#857). Called while the backend is open (``main`` builds
        the app inside ``with backend``), which Windows needs to recolor a
        title bar. Windows' native menus stay light whatever this says. A
        backend without an OS appearance (a terminal, the browser) inherits
        the base no-op."""
        self.backend.set_appearance(theme.extras.get("appearance"))
        # Android's status bar, where it stays (one screen), sits on a band of
        # the menu bar's colour as it is seen (PuiKit 1.47).
        set_bar = getattr(self.backend, "set_system_bar_color", None)
        if set_bar is not None:
            from xefm.control_panel import menu_bar_color
            set_bar(menu_bar_color(theme))

    def _cycle_theme(self) -> None:
        """Advance to the next palette (the ``toggle_color_scheme`` action)."""
        self._apply_theme(self._theme_index + 1)

    def _select_theme(self, index: int) -> None:
        """Pick a specific palette from the menu, then redraw."""
        self._apply_theme(index)
        self.panel.render()

    def set_theme(self, name: str) -> bool:
        """Switch to the theme called ``name``, as View > Theme does (the
        ``theme:<name>`` actions, #1061). Its case need not match, and its
        action's slug (``gruvbox-dark``) is taken too. A theme
        that is not there - one THEMES names but that failed to build - is
        said in the log; returns whether it was found."""
        names = [n for n, _theme in self.themes]
        index = (names.index(name) if name in names else
                 next((i for i, n in enumerate(names) if n.casefold() == name.casefold()
                       or theme_actions.slug(n) == name), None))
        if index is None:
            self.log_warning(_tr.message("log.set_theme.no_such_theme", name=name))
            return False
        self._select_theme(index)
        return True

    def _quick_sort(self, mode: str) -> None:
        """Set the active pane's sort mode from a quick-sort key; pressing the
        same mode again toggles the sort direction.
        The current reverse setting is kept when switching to a new mode."""
        pane = self.active_pane()
        pane["sort_overlay"] = None
        if pane["sort_mode"] == mode:
            pane["sort_reverse"] = not pane["sort_reverse"]
        else:
            pane["sort_mode"] = mode
        self._resort(pane)
        self.log_info(_tr.message("log.quick_sort.sort", get_sort_description=self.flm.get_sort_description(pane)))

    def _set_sort(self, mode: str) -> None:
        pane = self.active_pane()
        pane["sort_overlay"] = None
        pane["sort_mode"] = mode
        self._resort(pane)
        self.log_info(_tr.message("log.set_sort.sort", get_sort_description=self.flm.get_sort_description(pane)))
        self.panel.render()

    def _toggle_reverse(self) -> None:
        pane = self.active_pane()
        if self._sort_overlay(pane) is not None:
            pane["sort_overlay"]["reverse"] = not pane["sort_overlay"]["reverse"]
            self._resort(pane)
            self.panel.render()
            return
        pane["sort_reverse"] = not pane["sort_reverse"]
        self._resort(pane)
        self.log_info(_tr.message("log.toggle_reverse.sort", get_sort_description=self.flm.get_sort_description(pane)))
        self.panel.render()

    def _quit_shortcut(self) -> str | None:
        """The keymap's first key for the platform's way to quit
        (``quit_app``), as the macOS application menu's Quit item shows
        it — ``Cmd-Q`` under the OS native preset — or None when nothing binds
        it."""
        keys, _ = self.keys.get_keys_for_action("quit_app", _ctx.FILER)
        return self.keys.format_key_for_display(keys[0]) if keys else None

    def _on_quit_request(self) -> None:
        """The platform asked to quit — the application menu's Quit, the Dock,
        the window's close button — or a ``quit_app`` key was pressed (Cmd-Q,
        Alt-F4), whatever was open. It asks only while a task runs, and always
        saves the state on the way out. A second request while the confirm is
        up is the same question."""
        if self._quit_confirming:
            return
        self.confirm_quit(only_if_busy=True)
        self.panel.render()

    def _busy_tasks(self) -> list:
        """Every task quitting would stop: running in front or in the
        background, or waiting for its turn. A task watching work that goes
        on without XeFM (a similar-file scan, :attr:`Task.outlives_app`) is
        not one of them."""
        tasks = list(self.tasks.active_tasks())
        tasks += [t for t in self.tasks.background_tasks() if t not in tasks]
        return [t for t in tasks if not t.outlives_app]

    def confirm_quit(self, only_if_busy: bool = False) -> None:
        """A modal confirm before quitting — the canonical message-box pattern.

        ``quit`` always asks. ``quit_app`` — the platform's Cmd-Q,
        Alt-F4 and close button — asks only when quitting would stop a task,
        and otherwise quits at once (the state is saved either way).

        With tasks running or queued, in front or in the background, it says
        so and defaults to Cancel: quitting stops a copy part-way, which is not
        what a reflexive Enter should do."""
        if self._quit_confirming:
            return
        tasks = self._busy_tasks()
        # A shell idle at its prompt loses nothing (#900): only a program
        # running, or a shell in the middle of a command, is worth asking.
        sessions = self._sessions.busy()
        if only_if_busy and not tasks and not sessions:
            self._quit()
            return
        self._quit_confirming = True
        if not tasks and sessions:
            # Programs in XeFM's own terminal end with it (#900): say so, and
            # default to Cancel - a shell may be in the middle of a build.
            n = len(sessions)

            def answered_sessions(label: str) -> None:
                self._quit_confirming = False
                if _i18n.is_button(label, "dlg.confirm_quit.button.quit"):
                    self._quit()

            show_message_box(
                self.panel,
                (_tr.message("dlg.confirm_quit.sessions_one") if n == 1
                 else _tr.message("dlg.confirm_quit.sessions_many", count=n)),
                title=_tr.title("dlg.confirm_quit.title"), icon="warning", buttons=(_tr.button("dlg.confirm_quit.button.quit"), _tr.button("dlg.confirm_quit.button.cancel")),
                default=1, cancel=1, on_result=answered_sessions, markdown=True)
            self.panel.render()
            return
        if not tasks:
            def answered(label: str) -> None:
                self._quit_confirming = False
                if _i18n.is_button(label, "dlg.confirm_quit.button.quit"):
                    self._quit()

            show_message_box(
                self.panel, _tr.prompt("dlg.confirm_quit.message"), title=_tr.title("dlg.confirm_quit.title3"), icon="warning",
                buttons=(_tr.button("dlg.confirm_quit.button.quit"), _tr.button("dlg.confirm_quit.button.cancel")), default=0, cancel=1,
                on_result=answered,
            )
            self.panel.render()
            return
        n = len(tasks)

        def on_result(label: str) -> None:
            self._quit_confirming = False
            if _i18n.is_button(label, "dlg.confirm_quit.button.quit"):
                # Let each worker reach its next checkpoint and remove the
                # file it was half-way through, rather than die mid-write.
                if not self.tasks.cancel_all(timeout=3.0):
                    getLogger("Main").warning("A task did not stop in time; "
                                              "a partly written file may be left behind")
                self._quit()

        show_message_box(
            self.panel,
            (_tr.message("dlg.confirm_quit.tasks_one") if n == 1
             else _tr.message("dlg.confirm_quit.tasks_many", count=n))
            + ((" " + (_tr.message("dlg.confirm_quit.and_sessions_one") if len(sessions) == 1
                       else _tr.message("dlg.confirm_quit.and_sessions_many",
                                        count=len(sessions))))
               if sessions else ""),
            title=_tr.title("dlg.confirm_quit.title"), icon="warning", buttons=(_tr.button("dlg.confirm_quit.button.quit"), _tr.button("dlg.confirm_quit.button.cancel")),
            default=1, cancel=1, on_result=on_result, markdown=True)
        self.panel.render()

    # --- background tasks (#567) ---------------------------------------------

    #: Tasks with nothing to count until they say how much there is: they show
    #: what they are doing (their busy label) rather than "0%".
    _UNCOUNTED_KINDS = frozenset({"program", "similar_scan"})

    def _task_percent(self, task) -> str | None:
        """How far a task is, ``"42%"`` - or None for one with nothing
        counted yet, which shows what it is doing instead."""
        op = task.progress.get_current_operation() or {}
        if task.kind in self._UNCOUNTED_KINDS and not op.get("total_items"):
            return None
        return f"{int(task.progress.get_progress_percentage())}%"

    def _task_parts(self) -> list:
        """The status bar's task segment, kept short (#599 hand check), as
        ``(kind, text)`` parts: ``busy`` for the running task - its progress
        and how many more run or wait beside it, ``Copy 42% +2`` - or
        ``attention`` when one waits on a prompt; then the similar-file scans
        that finished and were not looked at yet (``done`` / ``failed``, #571;
        a running scan is a task like any other, #1155). The bar draws the
        spinner or a mark in front of each. No key hint: a click on it opens
        the list."""
        parts = []
        tasks = self.tasks.background_tasks()
        waiting = next((t for t in tasks if t.needs_attention), None)
        running = self.tasks.running_task()
        shown = waiting or running
        others = len(tasks) - (1 if shown in tasks else 0)
        more = f" +{others}" if others else ""
        if waiting is not None:
            parts.append(("attention", f"{waiting.title.rstrip('… ')}{more}"))
        elif running is not None:
            # Short: a task with nothing counted yet shows no "Running…".
            percent = self._task_percent(running)
            pct = f" {percent}" if percent else ""
            held = " paused" if running.suspended else ""
            parts.append(("busy", f"{running.title.rstrip('… ')}{pct}{held}{more}"))
        elif others:
            parts.append(("busy", f"+{others}"))
        # One part for the unseen finished scans, however many there are
        # (#822): a part each crowded the hints out of the bar.
        unseen = [(j, st, tx) for j, st, tx in self._scan_rows
                  if st in similar_scan.FINISHED and not j.seen]
        # Stopping is the user's own doing, not a problem: only a scan that
        # failed or was lost gets the warning mark.
        failed = sum(st in (similar_scan.FAILED, similar_scan.LOST)
                     for _j, st, _t in unseen)
        kind = "failed" if failed else "done"
        if len(unseen) == 1:
            job, _state, text = unseen[0]
            parts.append((kind, f"{job.label}: {text}"))
        elif unseen:
            text = f"{len(unseen)} scans finished"
            if failed:
                text += f", {failed} failed"
            parts.append((kind, text))
        parts += self._session_parts()
        return parts

    def _session_parts(self) -> list:
        """The status bar's word from terminal sessions out of view (#900):
        only what needs attention - a notification, a long command that
        finished or failed - and the progress a program reports."""
        parts = []
        for session in getattr(self, "_sessions", ()):
            if session.view.shown:
                continue
            if session.attention is not None:
                parts.append(session.attention)
            elif session.progress is not None:
                pct = session.progress
                parts.append(("busy", f"{session.name} {pct}%" if isinstance(pct, int)
                              else session.name))
        return parts

    def _task_part_clicked(self) -> None:
        """A click on the status bar's task segment: the tasks list; the
        similar-file scans when only a finished one has something to say; or
        the terminal session that has, when that is all there is."""
        if self.tasks.background_tasks() or self.tasks.running_task():
            self.show_tasks()
            return
        if any(st in similar_scan.FINISHED and not j.seen
               for j, st, _t in self._scan_rows):
            self.show_similar_scans()
            return
        if self._session_parts():
            noisy = [s for s in self._sessions if not s.view.shown
                     and (s.attention or s.progress is not None)]
            if len(noisy) == 1:
                self._show_session(noisy[0])
            else:
                self.screens()
            return
        self.show_tasks()

    # --- similar-file scans (#571) -------------------------------------------

    #: Every scan folder as ``(job, state, text)``, for the status bar's
    #: finished-scan part and the scans list - re-read by
    #: :meth:`_refresh_scans` when something may have changed (a scan started
    #: or ended, the list opened), not on every frame. A running scan's own
    #: progress is its watching task's (:meth:`_watch_scan`).
    _scan_rows: list = []
    _scans_base = None
    #: How often a scan's watching task reads its status file, in seconds.
    _SCAN_POLL = 1.0

    def _refresh_scans(self) -> bool:
        """Re-read the scan folders; True when what they say changed. A
        running scan with no task watching it - found at launch, or started
        by ``ctx.find_similar`` - gets one."""
        rows = []
        try:
            for job in similar_scan.jobs(self._scans_base):
                state = job.state()
                if state in similar_scan.FINISHED and job.seen and len(rows) >= 5:
                    continue
                rows.append((job, state, job.summary()))
        except Exception as e:  # noqa: BLE001 — a scan folder never breaks the bar
            getLogger("Main").error(f"Could not read the scan folders: {e}")
        changed = [(j.id, st, t) for j, st, t in rows] != \
            [(j.id, st, t) for j, st, t in self._scan_rows]
        self._scan_rows = rows
        for job, state, _t in rows:
            if state not in similar_scan.FINISHED:
                self._watch_scan(job)
        return changed

    def _similar_scans_hint(self) -> str:
        """How to reach the scans list, for the log: its key, or - unbound,
        as it ships - its menu item."""
        return keys_label_for_action(
            "similar_scans",
            fallback=_tr.menu("tools") + " ▸ " + _tr.menu("tools.similar_scans"))

    def _watch_scan(self, job) -> None:
        """Follow a running similar-file scan as a task (#1155): in the tasks
        list, the Activity tab and the status bar with its progress, and
        stopped - its groups so far kept - when the task is cancelled. The
        scan is its own process (#571), so the task outlives nothing:
        quitting leaves the scan running, and the next XeFM watches it
        again."""
        watchers = self.__dict__.setdefault("_scan_watchers", {})
        if job.id in watchers:
            return
        task = Task(job.title, config=self.config, kind="similar_scan",
                    busy_label=_tr.label("task.busy.scanning"), exclusive=False,
                    outlives_app=True)
        roots = job.info().get("roots") or []
        if roots:
            task.detail = roots[0] + (f" +{len(roots) - 1}" if len(roots) > 1 else "")
        watchers[job.id] = task

        def run(t: Task) -> dict:
            stopping = False
            while True:
                similar_scan.reap()
                if not job.folder.exists():
                    return {"gone": True}
                state = job.state()
                if state in similar_scan.FINISHED:
                    return {"state": state}
                if t.cancelled() and not stopping:
                    job.stop()
                    stopping = True
                status = job.status() or {}
                total = int(status.get("total") or 0)
                pm = t.progress
                op = pm.get_current_operation()
                if op is None:
                    pm.start_operation(OperationType.TASK, total)
                    op = pm.get_current_operation()
                if total > 0:
                    if op["counting"] or op["total_items"] != total:
                        pm.update_operation_total(total)
                    pm.update_progress(str(status.get("phase") or ""),
                                       processed_items=int(status.get("done") or 0))
                time.sleep(self._SCAN_POLL)

        def done(res: dict) -> None:
            watchers.pop(job.id, None)
            self._refresh_scans()
            state = job.state() if job.folder.exists() else None
            if state in similar_scan.FINISHED:
                self.log_info(_tr.message("log.pump_scans.scan_to_open_it", label=job.label, text=job.summary(), keys_label=self._similar_scans_hint()))
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=done, detached=True)

    def _similar_roots(self, pane: dict) -> tuple[list, list, str | None]:
        """What a scan of ``pane`` covers: ``(roots, selected, why_not)`` —
        the selection, or the folder when nothing is selected. ``why_not``
        says why the pane cannot be scanned: it shows a list, or it is not
        local (a mounted share counts as local)."""
        if pane.get("virtual"):
            return [], [], _tr.label("similar.why.list")
        selected = [f for f in pane["files"] if str(f) in pane["selected_files"]]
        roots = selected or [pane["path"]]
        if any(path_schemes.is_uri(str(r)) for r in roots):
            return [], [], _tr.label("similar.why.not_local", path=roots[0])
        return [str(r) for r in roots], selected, None

    def find_similar(self) -> None:
        """Start a similar-files scan of the selection — or of the directory —
        that keeps running after XeFM closes (#571). Three steps: the method;
        the threshold, for a method that has one (#889); and a confirmation
        that lists what will be scanned, where the other pane can be scanned
        along with this one (#890). Its groups open from the tasks list."""
        pane = self.active_pane()
        roots, selected, why = self._similar_roots(pane)
        if why is not None:
            self.log_warning(_tr.message("log.find_similar.find_similar_files", why=why))
            return
        rows = []
        for method, _label in similar_scan.METHODS:
            label = similar_scan.shown_label(method)
            why = similar_scan.unavailable(method)
            rows.append((method, label if why is None else f"{label} — {why}"))

        def chosen(method) -> None:
            self.panel.render()
            if method is None:
                return
            why = similar_scan.unavailable(method)
            if why is not None:
                self.log_warning(_tr.message("log.find_similar.x", value=similar_scan.LABELS[method], why=why))
                return
            if similar_scan.threshold_steps(method):
                self._ask_similar_threshold(method)
            else:
                self._confirm_similar_scan(method, None)

        show_choice_dialog(self.panel, _tr.title("dlg.find_similar.title"), rows, on_result=chosen)
        self.panel.render()

    #: What each threshold step means, for the threshold question (#889).
    _THRESHOLD_HINTS = {
        similar_scan.LOOSE: _ids.label("similar.hint.loose"),
        similar_scan.STANDARD: _ids.label("similar.hint.standard"),
        similar_scan.STRICT: _ids.label("similar.hint.strict"),
    }

    _STEP_IDS = {similar_scan.LOOSE: _ids.label("similar.step.loose"),
                 similar_scan.STANDARD: _ids.label("similar.step.standard"),
                 similar_scan.STRICT: _ids.label("similar.step.strict")}

    def _ask_similar_threshold(self, method: str) -> None:
        """Step two of :meth:`find_similar`: loose, standard or strict, or a
        number typed in (#889)."""
        steps = similar_scan.threshold_steps(method)
        standard = dict(steps)[similar_scan.STANDARD]
        fmt = similar_scan.format_threshold
        rows = [(value, _tr.label("similar.step_row", step=_tr.label(self._STEP_IDS[step]),
                                  value=fmt(value), hint=_tr.label(self._THRESHOLD_HINTS[step])))
                for step, value in steps]
        rows.append(("other", _tr.label("similar.another_value")))

        def typed(text: str) -> None:
            self._confirm_similar_scan(method, similar_scan.parse_threshold(text))

        def picked(value) -> None:
            self.panel.render()
            if value is None:
                return
            if value == "other":
                show_input(self.panel, title=_tr.title("dlg.ask_similar_threshold.title", label=similar_scan.shown_label(method)),
                           prompt=_tr.label("dlg.ask_similar_threshold.prompt"),
                           text=fmt(standard), on_accept=typed,
                           validate=lambda t: None if similar_scan.parse_threshold(t) is not None
                           else "Enter a number from 0 to 1")
                self.panel.render()
                return
            self._confirm_similar_scan(method, value)

        show_choice_dialog(self.panel, _tr.title("dlg.ask_similar_threshold.title", label=similar_scan.shown_label(method)),
                           rows, current=standard, on_result=picked)
        self.panel.render()

    @staticmethod
    def _similar_roots_text(roots: list, selected: list, folder) -> str:
        """One pane's part of the confirmation, in Markdown: the folder, and
        under it the selected items, the first few by name."""
        def code(text) -> str:
            return f"`{str(text).replace('`', '')}`"

        if not selected:
            return code(roots[0])
        names = [code(f.name) for f in selected[:5]]
        more = len(selected) - len(names)
        text = (_tr.message("similar.selected_in", count=len(selected), folder=code(folder))
                + "\\\n" + ", ".join(names))
        if more:
            text += " " + _tr.label("similar.and_more", count=more)
        return text

    def _confirm_similar_scan(self, method: str, threshold) -> None:
        """Step three of :meth:`find_similar`: say what will be scanned, and
        start it. When the other pane can be scanned too and adds something,
        a second button scans both (#890); a place both panes hold, or a
        folder inside the other root, is scanned once."""
        pane = self.active_pane()
        roots, selected, why = self._similar_roots(pane)
        if why is not None:
            self.log_warning(_tr.message("log.confirm_similar_scan.find_similar_files", why=why))
            return
        other = self.pm.get_inactive_pane()
        o_roots, o_selected, o_why = self._similar_roots(other)
        both = similar_scan.merge_roots(roots + o_roots) if o_why is None else roots
        offer_both = o_why is None and set(both) != set(similar_scan.merge_roots(roots))
        what = similar_scan.shown_label(method)
        if threshold is not None:
            what = _tr.label("similar.with_threshold", label=what,
                             threshold=similar_scan.format_threshold(threshold))
        lines = [f"**{what}**", "",
                 _tr.message("similar.this_pane", roots=self._similar_roots_text(roots, selected, pane["path"]))]
        lines.append("")
        if o_why is not None:
            lines.append(_tr.message("similar.other_unscannable", why=o_why))
        else:
            lines.append(_tr.message("similar.other_pane", roots=self._similar_roots_text(
                o_roots, o_selected, other["path"])))
            if not offer_both:
                lines += ["", _tr.message("similar.other_adds_nothing")]
        if offer_both:
            buttons = (_tr.button("similar.scan_this"), _tr.button("similar.scan_both"), _tr.button("similar.cancel"))
        else:
            buttons = (_tr.button("similar.scan"), _tr.button("similar.cancel"))

        def answered(button: str) -> None:
            self.panel.render()
            if _i18n.is_button(button, "similar.cancel") or button not in buttons:
                return
            both_panes = _i18n.is_button(button, "similar.scan_both")
            scan = both if both_panes else similar_scan.merge_roots(roots)
            self._start_similar_scan(method, threshold, scan,
                                     "both panes" if both_panes else
                                     (f"{len(selected)} selected item(s)" if selected
                                      else str(pane["path"])))

        show_message_box(self.panel, "\n".join(lines), title=_tr.title("dlg.confirm_similar_scan.title"),
                         icon="question", buttons=buttons, default=0,
                         cancel=len(buttons) - 1, on_result=answered, markdown=True)
        self.panel.render()

    def _start_similar_scan(self, method: str, threshold, roots: list, what: str) -> None:
        try:
            job = similar_scan.start(roots, method, threshold=threshold,
                                     base=self._scans_base)
        except OSError as e:
            self.log_error(_tr.message("log.start_similar_scan.could_not_start_the_scan", e=e))
            return
        self._refresh_scans()     # watches it, as a task (#1155)
        self.log_info(_tr.message("log.start_similar_scan.scan_of_started_it_keeps_running_if_you", title=job.title, what=what, keys_label=self._keys_label('tasks')))
        self.panel.render()

    def _open_scan(self, job) -> None:
        """A scan chosen in the scans list: a running one offers to stop; a
        finished one takes the pane to its groups — Enter opens a group as a
        list — or, when it did not finish, to its log."""
        state = job.state()
        if state in (similar_scan.RUNNING, similar_scan.STARTING):
            rows = []
            if job.result_path.exists():
                # The tree is rewritten with provisional groups as the scan
                # goes (#573): they can be looked at already.
                rows.append(("look", _tr.label("similar.job.look")))
            rows += [("stop", _tr.label("similar.job.stop")), ("log", _tr.label("similar.job.log"))]

            def act(choice) -> None:
                if choice == "look":
                    self._open_scan_result(job)
                elif choice == "stop":
                    job.stop()
                    self.log_info(_tr.message("log.act.scan_stopping_the_groups_found_so_far_wi", label=job.label))
                elif choice == "log":
                    self._show_scan_log(job)
                self.panel.render()

            show_choice_dialog(self.panel, _tr.title("dlg.open_scan.title", title=job.title, progress_text=job.progress_text()),
                               rows, on_result=act)
            return
        job.mark_seen()
        self._refresh_scans()
        if state in (similar_scan.DONE, similar_scan.CANCELLED) and job.result_path.exists():
            self._open_scan_result(job)
            self.log_info(_tr.message("log.open_scan.enter_opens_a_group", title=job.title, summary=job.summary()))
        elif state in (similar_scan.DONE, similar_scan.CANCELLED):
            self.log_info(_tr.message("log.open_scan.nothing_found", label=job.label))
        else:
            self._show_scan_log(job)

    def _open_scan_result(self, job) -> None:
        """Open a scan's tree file in a **new tab** of the active pane: its
        groups are folders, ``Shift-O`` reaches the real files (#573). A tab,
        so the folder the pane was in stays where it was, and closing the tab
        is the way back (#612)."""
        self._open_tab(self.pm.active_pane, Path(xft.uri_for(job.result_path)))

    def _show_scan_log(self, job) -> None:
        if job.log_path.exists():
            show_text_viewer(self.panel, Path(str(job.log_path)))
        else:
            self.log_info(_tr.message("log.show_scan_log.no_log", label=job.label))

    def show_tasks(self) -> None:
        """List the background tasks. Choosing a running one brings it
        forward - its progress dialog, where a waiting prompt is answered and
        Esc can cancel it; a queued one is dropped from the queue. A
        similar-file scan is listed while it runs, as the task watching it
        (#1155); its results are in :meth:`show_similar_scans`."""
        if not self.tasks.background_tasks():
            self.log_info(_tr.message("log.show_tasks.no_background_tasks"))
            return

        def label(task) -> str:
            """What the task does, where, and how far it is (#599): "Copy 12
            items  ~/photos → s3://bucket/ — 42% (1.2 GB / 2.9 GB)"."""
            name = task.title.rstrip("… ")
            if task.detail:
                name = f"{name} {task.detail}"
            if self.tasks.is_queued(task):
                if task.status is TaskStatus.RUNNING:
                    return f"{name} — paused, queued (Enter runs it now)"
                return f"{name} — queued (Enter removes it)"
            if task.needs_attention:
                return f"{name} — needs you"
            state = self._task_percent(task) or str(task.busy_label)
            if task.suspended:
                # Held while an operation in front writes (#887).
                state += ", paused"
            op = task.progress.get_current_operation() or {}
            if op.get("total_bytes"):
                state += (f" ({format_size(op.get('processed_bytes', 0), compact=True)}"
                          f" / {format_size(op['total_bytes'], compact=True)})")
            return f"{name} — {state}"

        def chosen(task) -> None:
            if task is not None:
                dropped = (self.tasks.is_queued(task)
                           and task.status is not TaskStatus.RUNNING)
                self.tasks.bring_forward(task)
                if dropped:
                    self.log_info(_tr.message("log.show_tasks.removed_from_the_queue", rstrip=task.title.rstrip('… ')))
            self.panel.render()

        def rows() -> list:
            """The list as it stands now: the dialog asks again a few times a
            second, so the progress moves while it is open (#599)."""
            return [(t, label(t)) for t in self.tasks.background_tasks()]

        show_choice_dialog(self.panel, _tr.title("dlg.show_tasks.title"), rows(),
                           on_result=chosen, refresh=rows, close_only=True)
        self.panel.render()

    def show_similar_scans(self) -> None:
        """List the similar-file scans (#571), running and finished, newest
        first. A finished one opens its groups; a running one offers its
        groups so far, to stop it, or its log.

        Finished scans are cleared here without opening each one (#822): the
        remove key deletes a finished scan's folder, and a last row marks
        every unseen one seen."""
        self._refresh_scans()
        if not self._scan_rows:
            self.log_info(_tr.message("log.show_similar_scans.none"))
            return

        def scan_label(job, state, text) -> str:
            when = job.id[:13].replace("-", " ")
            new = "" if job.seen or state not in similar_scan.FINISHED else " · new"
            return f"{job.title} — {text}{new}  ({when[:4]}-{when[4:6]}-{when[6:8]} {when[9:11]}:{when[11:13]})"

        def chosen(value) -> None:
            if value is not None:
                kind, job = value
                if kind == "seen":
                    for scan, state, _t in self._scan_rows:
                        if state in similar_scan.FINISHED:
                            scan.mark_seen()
                    self._refresh_scans()
                else:
                    self._open_scan(job)
            self.panel.render()

        def rows() -> list:
            """The list as it stands now, re-read as the dialog refreshes, so
            a running scan's progress moves while it is open."""
            self._refresh_scans()
            items = [(("scan", j), scan_label(j, st, tx))
                     for j, st, tx in self._scan_rows]
            unseen = sum(st in similar_scan.FINISHED and not j.seen
                         for j, st, _t in self._scan_rows)
            if unseen:
                items.append((("seen", None),
                              _tr.label("similar.job.mark_seen_one") if unseen == 1
                              else _tr.label("similar.job.mark_seen_many", count=unseen)))
            return items

        def remove(value) -> bool:
            """The remove key: delete a finished scan — its groups and log."""
            kind, job = value
            if kind != "scan":
                return False
            try:
                job.remove()
            except ValueError:
                self.log_warning(_tr.message("log.remove.scan_is_still_running_stop_it_first", label=job.label))
                return False
            except OSError as e:
                getLogger("Main").error(f"Could not delete the {job.label} scan: {e}")
                self.log_error(_tr.message("log.remove.could_not_delete_the_scan", label=job.label, e=e))
                return False
            self.log_info(_tr.message("log.remove.deleted_the_scan", label=job.label, id=job.id))
            self._refresh_scans()
            return True

        show_choice_dialog(self.panel, _tr.title("dlg.show_similar_scans.title"), rows(),
                           on_result=chosen, refresh=rows, on_remove=remove,
                           remove_label=_tr.label("hint.show_similar_scans.delete_scan"),
                           close_only=True)
        self.panel.render()

    def show_favorites(self) -> None:
        """The modal filter-list dialog: pick a favorite and jump the active pane
        there. The canonical searchable-list-picker pattern (XeFM's
        ``BaseListDialog`` workhorse), built from PuiKit's TextEdit + ListView.

        The rows are ``FAVORITES`` followed by the favorites added
        with :meth:`add_favorite` (see :mod:`xefm.favorites`). The picker's
        remove key forgets an added one; a config row stays, since the next
        config load would only bring it back."""
        rows = list(favorites.get_favorites())
        if not rows:
            key = keys_label_for_action("add_favorite")
            show_message_box(self.panel,
                             (_tr.message("dlg.show_favorites.message_key", key=key) if key
                              else _tr.message("dlg.show_favorites.message")),
                             title=_tr.title("dlg.show_favorites.title2"), icon="info")
            self.panel.render()
            return

        # Middle-elide the "name — path" rows so a long path keeps its tail (the
        # leaf directory) rather than being clipped away (issue #211).
        show_filter_list(
            self.panel, rows, title=_tr.title("dlg.show_favorites.title"),
            to_label=lambda row: f"{row.name}  —  {row.path}",
            on_accept=self._jump_to_favorite,
            on_remove=self._forget_favorite,
            region=self._active_pane_region(),
            elide_where="middle",
        )
        self.panel.render()

    def _forget_favorite(self, fav: favorites.FavoriteEntry) -> bool:
        if not favorites.remove_favorite(fav):
            if not fav.removable:
                self.log_warning(_tr.message("log.forget_favorite.is_set_in_favorites_in_config_py_remove", name=fav.name))
            return False
        self.log_info(_tr.message("log.forget_favorite.removed_favorite", name=fav.name, path=fav.path))
        return True

    def add_favorite(self) -> None:
        """B: mark something — a place in the favorites picker (J), or files
        with tags (#585, the tag rows after the favorite ones).

        Two favorite candidates, offered as a choice: the directory the pane is showing
        (first, so Enter alone takes it) and the item under the cursor — which
        may be a file, so a favorite can name the thing to land on and not only
        the place to go. Where there is only one candidate (a search-results
        pane has no directory of its own; an empty directory has nothing under
        the cursor) the choice is skipped.

        Whether the cursor item is a file comes from the listing the pane
        already holds, so adding reads nothing from disk."""
        pane = self.active_pane()
        candidates = []
        if not pane.get("virtual"):
            here = pane["path"]
            candidates.append((("fav", (here, False)),
                               _tr.label("mark.favorite_here", name=here.name or str(here))))
        cursor = self._cursor_favorite_target(pane)
        if cursor is not None:
            entry, is_file = cursor
            label = entry.name + ("" if is_file else "/")
            candidates.append((("fav", cursor), _tr.label("mark.favorite_cursor", name=label)))
        # The same key marks things in the other way too: tags (#585), on the
        # selection or the cursor item, where their storage keeps tags at all.
        candidates += self._tag_rows(pane)
        if not candidates:
            self.log_info(_tr.message("log.add_favorite.nothing_to_add_to_favorites"))
            return
        # Manage tags… is always there where tags are, so it does not count
        # against going straight to the one favorite there is.
        marks = [c for c in candidates if c[0][0] != "tag-manage"]
        if len(marks) == 1 and marks[0][0][0] == "fav":
            self._name_favorite(*marks[0][0][1])
            return

        def on_result(choice) -> None:
            if choice is None:
                self.panel.render()
                return
            kind, value = choice
            if kind == "fav":
                self._name_favorite(*value)
            elif kind == "tag-toggle":
                self._toggle_tag(self._tag_targets(pane), *value)
            elif kind == "tag-edit":
                self._edit_tags(self._tag_targets(pane))
            elif kind == "tag-manage":
                self._manage_tags(pane["path"])

        show_choice_dialog(self.panel, _tr.title("dlg.add_favorite.title"), candidates,
                           on_result=on_result)
        self.panel.render()

    # --- tags (#585) ------------------------------------------------------------

    #: How many known tags the B dialog offers as one-key toggles.
    _TAG_ROWS = 8
    #: How many tags XeFM remembers having applied, for the pickers.
    _KNOWN_TAGS_MAX = 40
    #: Above this many targets, B skips reading their tags to mark the rows.
    _TAG_MARK_LIMIT = 200

    def _tag_targets(self, pane: dict) -> list:
        """What a tag operation acts on: the selection, else the cursor item."""
        return [e for e in self._selected_or_focused(pane) if e.name != ".."]

    def _tag_store_of(self, targets: list):
        """The one store all ``targets`` share, or None (unsupported, or mixed)."""
        stores = {id(s): s for s in (tags.store_for(t) for t in targets)}
        if len(stores) != 1:
            return None
        return next(iter(stores.values()))

    def _known_tags(self) -> list:
        """Tags to offer: the ones XeFM applied (most recent first), then the
        ones seen on files this session."""
        out, seen = [], set()
        for item in self.state_manager.get_state("tags.known", []) or []:
            try:
                tag = tags.Tag(str(item[0]), int(item[1]))
            except (TypeError, ValueError, IndexError):
                continue
            if tag.name.casefold() not in seen:
                seen.add(tag.name.casefold())
                out.append(tag)
        for key, tag in list(tags.SEEN.items()):
            if key not in seen:
                seen.add(key)
                out.append(tag)
        return out

    def _remember_tags(self, applied: list) -> None:
        known = [[t.name, t.color] for t in applied]
        names = {t.name.casefold() for t in applied}
        for item in self.state_manager.get_state("tags.known", []) or []:
            if isinstance(item, list) and item and str(item[0]).casefold() not in names:
                known.append(item)
        self.state_manager.set_state("tags.known", known[:self._KNOWN_TAGS_MAX])

    def _forget_known_tag(self, tag) -> bool:
        self._drop_known_tag(tag.name)
        self.log_info(_tr.message("log.forget_known_tag.forgot_tag_files_keep_it", name=tag.name))
        return True

    def _drop_known_tag(self, name: str) -> None:
        known = [i for i in self.state_manager.get_state("tags.known", []) or []
                 if not (isinstance(i, list) and i
                         and str(i[0]).casefold() == name.casefold())]
        self.state_manager.set_state("tags.known", known)
        tags.SEEN.pop(name.casefold(), None)

    def _tag_rows(self, pane: dict) -> list:
        """The B dialog's tag rows for the current targets: one toggle per known
        tag, checked where every target has it, then a free-form editor, then
        Manage tags… (#792), which acts on tags, not on the targets — so it is
        offered wherever the pane's directory keeps tags."""
        manage = []
        if not pane.get("virtual") and tags.store_for(pane["path"]) is not None:
            manage = [(("tag-manage", None), _tr.label("mark.manage_tags"))]
        targets = self._tag_targets(pane)
        store = self._tag_store_of(targets) if targets else None
        if store is None:
            return manage
        current = None
        if store.cheap and len(targets) <= self._TAG_MARK_LIMIT:
            found = store.read_many(targets)
            if not any(isinstance(v, Exception) for v in found.values()):
                current = {t.name.casefold() for t in tags.common(list(found.values()))}
        rows = []
        for tag in self._known_tags()[:self._TAG_ROWS]:
            on = current is not None and tag.name.casefold() in current
            mark = "✓" if on else " "
            rows.append((("tag-toggle", (tag, on if current is not None else None)),
                         [_tr.label("mark.tag_prefix", mark=mark) + " ", _tag_dot(tag.color), f" {tag.name}"]))
        what = targets[0].name if len(targets) == 1 else f"{len(targets)} selected"
        rows.append((("tag-edit", None), f"Tag: Edit tags… ({what})"))
        return rows + manage

    def _read_tags_then(self, targets: list, then) -> None:
        """Read ``targets``' tags — inline from a cheap store, in a task from
        one that pays per call (S3, SSH) — and hand ``{path: tags}`` to
        ``then``; a target that failed maps to its error. A task the user
        cancels stops reading, and ``then`` is not called (#1155): it would
        decide on tags it never saw."""
        store = self._tag_store_of(targets)
        if store is None:
            self.log_warning(_tr.message("log.read_tags_then.tags_are_not_supported_here"))
            return
        if store.cheap:
            then(store.read_many(targets))
            return
        task = Task(_tr.label("tags.task.reading"), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.reading"), exclusive=False)
        def done(res: dict) -> None:
            if task.cancelled() or res.get("cancelled"):
                self.log_info(_tr.message("log.read_tags_then.cancelled"))
            elif res.get("error") is not None:
                getLogger("Main").error(f"Reading tags failed: {res['error']}")
                self.log_error(_tr.message("log.read_tags_then.failed", e=res["error"]))
            else:
                then(res.get("found", {}))
            self.panel.render()

        self.tasks.submit(task, self.panel,
                          run=lambda t: {"found": store.read_many(targets, checkpoint=t.checkpoint)},
                          on_done=done)

    def _write_tags(self, targets: list, compute, message: str) -> None:
        """Read the targets' tags, give each the list ``compute(current)``
        returns, write them back, and report — inline or as a task, as
        :meth:`_read_tags_then` reads."""
        store = self._tag_store_of(targets)
        if store is None:
            self.log_warning(_tr.message("log.write_tags.tags_are_not_supported_here"))
            return

        def done(res: dict) -> None:
            self._report_tag_writes(targets, res, message)
            self.panel.render()

        if store.cheap:
            done(self._rewrite_tags(store, targets, compute))
            return
        task = Task(_tr.label("tags.task.writing"), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.writing"))
        self.tasks.submit(task, self.panel,
                          run=lambda t: self._rewrite_tags(store, targets, compute, t.checkpoint),
                          on_done=done)

    @staticmethod
    def _rewrite_tags(store, targets: list, compute, checkpoint=lambda: None) -> dict:
        """Give each of ``targets`` the tags ``compute(current)`` returns,
        writing only those that change. Safe off the UI thread."""
        found = store.read_many(targets, checkpoint=checkpoint)
        checkpoint()
        changes, failed = [], []
        for target in targets:
            current = found.get(str(target), [])
            if isinstance(current, Exception):
                failed.append(f"{target.name}: {current}")
                continue
            new = compute(current)
            if new != current:
                changes.append((target, new))
        failed += store.write_many(changes)
        return {"changed": len(changes) - len(failed), "failed": failed}

    def _report_tag_writes(self, targets: list, res: dict, message: str) -> None:
        """Log what :meth:`_rewrite_tags` did and let every tab redraw the
        targets' tags."""
        for line in res.get("failed", []):
            self.log_error(_tr.message("log.report_tag_writes.tags_not_changed", line=line))
        self.log_info(message + " " + _tr.message("log.tags.changed_count", count=res.get('changed', 0)))
        for side in ("left", "right"):
            for tab in self.pm.tabs[side]:
                attributes.store_of(tab).forget(targets, "tags")

    def _change_tags_for_api(self, targets: list, *, add=(), remove=(),
                             color=None, on_complete=None) -> None:
        """``ctx.add_tags`` / ``ctx.remove_tags`` (#962): the write the tag
        dialog makes, on targets and names the caller chose, with no dialog.
        A new tag takes ``color`` where the store keeps colors, else the color
        it already has elsewhere or its name spells. ``on_complete(result)``
        gets :meth:`_rewrite_tags`' result (or ``{"error": exc}``) on the UI
        thread. Raises ValueError when the targets have no tag store, or more
        than one."""
        store = self._tag_store_of(targets)
        if store is None:
            raise ValueError("tags are not supported for these items "
                             "(or they are on different storages)")
        known = self._known_tags()
        new = [tags.Tag(n, color) if (color is not None and store.has_colors)
               else tags.new_tag(n, store, known) for n in add]
        if new:
            self._remember_tags(new)
        gone = list(remove)

        def compute(cur):
            return tags.apply_change(cur, add=new, remove=gone)

        names = ", ".join([t.name for t in new] + gone)
        message = (f"Added tag(s) {names}" if new else f"Removed tag(s) {names}")

        def done(res: dict) -> None:
            if "failed" in res:
                self._report_tag_writes(targets, res, message)
            if on_complete is not None:
                on_complete(res)
            self.panel.render()

        if store.cheap:
            try:
                res = self._rewrite_tags(store, targets, compute)
            except Exception as exc:
                getLogger("Main").error(f"Writing tags failed: {exc}")
                res = {"error": exc}
            self._call_later(lambda: done(res))
            return
        task = Task(_tr.label("tags.task.writing"), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.writing"))
        self.tasks.submit(task, self.panel,
                          run=lambda t: self._rewrite_tags(store, targets, compute,
                                                           t.checkpoint),
                          on_done=done)

    def _toggle_tag(self, targets: list, tag, on) -> None:
        """B's tag row: take ``tag`` off when every target has it, else put it
        on every target. ``on`` is None when B could not afford to look; the
        write reads the tags anyway, so it decides there."""
        store = self._tag_store_of(targets)
        if store is None:
            return
        self._remember_tags([tag])

        def decide(found: dict) -> None:
            lists = [v for v in found.values() if not isinstance(v, Exception)]
            has_all = bool(lists) and all(
                any(t.name.casefold() == tag.name.casefold() for t in l) for l in lists)
            if has_all:
                self._write_tags(targets, lambda cur: tags.apply_change(cur, remove=[tag.name]),
                                 f"Removed tag {tag.name}")
            else:
                new = tags.new_tag(tag.name, store, [tag])
                self._write_tags(targets, lambda cur: tags.apply_change(cur, add=[new]),
                                 f"Tagged {tag.name}")

        if on is not None:
            decide({"_": [tag]} if on else {"_": []})
        else:
            self._read_tags_then(targets, decide)

    def _edit_tags(self, targets: list) -> None:
        """B's "Edit tags…": the tags every target shares, as a comma-separated
        line to edit. Names taken out are removed from every target, names
        added are added to every target; tags only some targets have are left
        as they are."""
        store = self._tag_store_of(targets)
        if store is None:
            self.log_warning(_tr.message("log.edit_tags.tags_are_not_supported_here"))
            return

        def show(found: dict) -> None:
            lists = [v for v in found.values() if not isinstance(v, Exception)]
            shared = tags.common(lists) if lists else []
            known = self._known_tags() + [t for l in lists for t in l]

            def accept(text: str) -> None:
                names = tags.parse_names(text)
                before = {t.name.casefold() for t in shared}
                after = {n.casefold() for n in names}
                add = [tags.new_tag(n, store, known) for n in names
                       if n.casefold() not in before]
                remove = [t.name for t in shared if t.name.casefold() not in after]
                if not add and not remove:
                    self.panel.render()
                    return
                # A tag new to XeFM gets its color chosen now (#792), where
                # the store keeps one; a known tag or a color's own name
                # already has its color.
                known_names = {t.name.casefold() for t in known}
                fresh = [i for i, t in enumerate(add) if store.has_colors
                         and t.name.casefold() not in known_names
                         and not tags.names_color(t.name)]

                def commit() -> None:
                    self._remember_tags(add + [t for t in shared
                                               if t.name.casefold() in after])
                    self._write_tags(
                        targets, lambda cur: tags.apply_change(cur, add=add, remove=remove),
                        "Tags updated")

                def ask(k: int) -> None:
                    if k == len(fresh):
                        commit()
                        return
                    i = fresh[k]

                    def chosen(color: int) -> None:
                        add[i] = tags.Tag(add[i].name, color)
                        ask(k + 1)
                    self._choose_tag_color(add[i].name, add[i].color, chosen)

                ask(0)

            what = targets[0].name if len(targets) == 1 else f"{len(targets)} items"
            show_input(self.panel, title=_tr.title("dlg.edit_tags.title", what=what),
                       prompt=_tr.label("dlg.edit_tags.prompt"),
                       text=", ".join(t.name for t in shared), on_accept=accept,
                       region=self._active_pane_region())
            self.panel.render()

        self._read_tags_then(targets, show)

    def _choose_tag_color(self, name: str, current: int, then) -> None:
        """Pick a color for tag ``name`` from Finder's seven plus none, and
        hand its index to ``then``; Esc cancels and calls nothing."""
        rows = [(c, [_tag_dot(c), " " + (tags.COLORS[c] or "none").capitalize()])
                for c in tags.COLOR_CHOICES]

        def on_result(color) -> None:
            if color is None:
                self.panel.render()
                return
            then(color)

        show_choice_dialog(self.panel, _tr.title("dlg.choose_tag_color.title", name=name), rows,
                           current=current, on_result=on_result)
        self.panel.render()

    def _manage_tags(self, root) -> None:
        """B's "Manage tags…" (#792): pick a tag, then change its color,
        rename it or delete it. Each acts on the tag itself, as Finder's do:
        every file carrying it, not only the selection."""
        store = tags.store_for(root)
        if store is None:
            self.log_warning(_tr.message("log.manage_tags.tags_are_not_supported_here"))
            return
        known = self._known_tags()
        if not known:
            self.log_info(_tr.message("log.manage_tags.no_tags_yet_add_one_with_edit_tags"))
            self.panel.render()
            return

        def on_result(tag) -> None:
            if tag is None:
                self.panel.render()
                return
            self._manage_tag(root, store, tag)

        show_choice_dialog(self.panel, _tr.title("dlg.manage_tags.title"),
                           [(tag, [_tag_dot(tag.color), f" {tag.name}"]) for tag in known],
                           on_result=on_result)
        self.panel.render()

    def _manage_tag(self, root, store, tag) -> None:
        rows = []
        if store.has_colors:
            rows.append(("color", _tr.label("tags.manage.color")))
        rows.append(("rename", _tr.label("tags.manage.rename")))
        rows.append(("delete", _tr.label("tags.manage.delete")))

        def on_result(choice) -> None:
            if choice == "color":
                self._choose_tag_color(
                    tag.name, tag.color,
                    lambda color: self._recolor_tag(root, store, tag.name, color))
            elif choice == "rename":
                self._ask_tag_rename(root, store, tag)
            elif choice == "delete":
                self._delete_tag(root, store, tag.name)
            else:
                self.panel.render()

        show_choice_dialog(self.panel, _tr.title("dlg.manage_tag.title", name=tag.name), rows, on_result=on_result)
        self.panel.render()

    def _find_tagged(self, t, root, store, name: str) -> tuple[list, str]:
        """Every file carrying tag ``name`` that XeFM can reach, and where it
        looked: the store's index everywhere (Spotlight), else its index or a
        walk under ``root``. Each hit is read back, so an index's loose match
        never changes a file without the tag. Runs in a task."""
        hits, where = store.find_everywhere(name), "found by Spotlight"
        if hits is None:
            hits, where = store.find(root, name, checkpoint=t.checkpoint), f"under {root}"
            if hits is None:
                hits = self._walk_for_tag(t, root, store, name)
        paths = list(path_list.resolve(hits, root).paths)
        t.checkpoint()
        found = store.read_many(paths, checkpoint=t.checkpoint)
        folded = name.casefold()
        return [p for p in paths if isinstance(found.get(str(p)), list)
                and any(tg.name.casefold() == folded for tg in found[str(p)])], where

    def _recolor_tag(self, root, store, name: str, color: int) -> None:
        """Make tag ``name`` this color: on every file that carries it, and for
        the next time XeFM adds it."""
        tag = tags.Tag(name, color)
        self._remember_tags([tag])
        if name.casefold() in tags.SEEN:
            tags.SEEN[name.casefold()] = tag
        what = tag.color_name or "no color"
        task = Task(_tr.label("tags.task.coloring", name=name), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.coloring"))

        def run(t: Task) -> dict:
            paths, where = self._find_tagged(t, root, store, name)
            res = self._rewrite_tags(store, paths, lambda cur: tags.recolor(cur, name, color),
                                     t.checkpoint)
            return {**res, "paths": paths, "where": where}

        def on_done(res: dict) -> None:
            if "paths" not in res:
                why = res.get("error") or "cancelled"
                self.log_warning(_tr.message("log.recolor_tag.tag_is_now_for_new_tags_files_not_change", name=name, what=what, why=why))
            else:
                self._report_tag_writes(res["paths"], res,
                                        f"Tag {name} is now {what}, {res['where']}")
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _ask_tag_rename(self, root, store, tag) -> None:
        def accept(text: str) -> None:
            names = tags.parse_names(text)
            if len(names) != 1 or names[0] == tag.name:
                if len(names) > 1:
                    self.log_warning(_tr.message("log.ask_tag_rename.a_tag_name_cannot_contain_a_comma"))
                self.panel.render()
                return
            self._rename_tag(root, store, tag, names[0])

        show_input(self.panel, title=_tr.title("dlg.ask_tag_rename.title", name=tag.name), prompt=_tr.label("dlg.ask_tag_rename.prompt"),
                   text=tag.name, on_accept=accept, region=self._active_pane_region())
        self.panel.render()

    def _rename_tag(self, root, store, tag, new: str) -> None:
        """Call tag ``tag`` ``new`` on every file that carries it, keeping its
        color, and in XeFM's list. Where a file already has ``new``, the two
        become one."""
        old = tag.name
        self._drop_known_tag(old)
        self._remember_tags([tags.Tag(new, tag.color)])
        task = Task(_tr.label("tags.task.renaming", name=old), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.renaming"))

        def run(t: Task) -> dict:
            paths, where = self._find_tagged(t, root, store, old)
            res = self._rewrite_tags(store, paths, lambda cur: tags.rename(cur, old, new),
                                     t.checkpoint)
            return {**res, "paths": paths, "where": where}

        def on_done(res: dict) -> None:
            if "paths" not in res:
                (self.log_error if res.get('error') else self.log_info)(_tr.message("log.rename_tag.rename_tag_files_not_changed", old=old, value=res.get('error') or 'cancelled'))
            else:
                self._report_tag_writes(res["paths"], res,
                                        f"Renamed tag {old} to {new}, {res['where']}")
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _delete_tag(self, root, store, name: str) -> None:
        """Take tag ``name`` off every file that carries it, after saying how
        many and where, and forget it."""
        task = Task(_tr.label("tags.task.finding", name=name), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.searching"), exclusive=False)

        def run(t: Task) -> dict:
            paths, where = self._find_tagged(t, root, store, name)
            return {"paths": paths, "where": where}

        def found(res: dict) -> None:
            if "paths" not in res:
                (self.log_error if res.get('error') else self.log_info)(_tr.message("log.found.delete_tag", name=name, value=res.get('error') or 'cancelled'))
                self.panel.render()
                return
            paths, where = res["paths"], res["where"]
            if not paths:
                self._drop_known_tag(name)
                self.log_info(_tr.message("log.found.deleted_tag_no_files_carry_it", name=name, where=where))
                self.panel.render()
                return

            def answered(label: str) -> None:
                if _i18n.is_button(label, "dlg.delete_tag.button.delete"):
                    self._drop_known_tag(name)
                    self._untag_all(store, paths, name, where)
                else:
                    self.panel.render()

            show_message_box(
                self.panel,
                _tr.prompt("dlg.delete_tag.message", name=name, count=len(paths), where=where),
                title=_tr.title("dlg.delete_tag.title"), icon="warning",
                buttons=(_tr.button("dlg.delete_tag.button.delete"), _tr.button("dlg.delete_tag.button.cancel")), default=1, cancel=1,
                on_result=answered)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=found)

    def _untag_all(self, store, paths: list, name: str, where: str) -> None:
        """The second half of :meth:`_delete_tag`, once confirmed."""
        task = Task(_tr.label("tags.task.deleting", name=name), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.writing"))

        def on_done(res: dict) -> None:
            self._report_tag_writes(paths, res, f"Deleted tag {name}, {where}")
            self.panel.render()

        self.tasks.submit(
            task, self.panel,
            run=lambda t: self._rewrite_tags(
                store, paths, lambda cur: tags.apply_change(cur, remove=[name]), t.checkpoint),
            on_done=on_done)

    def show_tag_search(self) -> None:
        """Search Tags (#605): pick a tag — or type one not listed — and the
        pane lists the files under its directory that carry it. A search, so
        it has its own action rather than riding the favorites picker (J),
        which goes to places. The remove key forgets a tag from the list; the
        files keep it."""
        root = self.active_pane()["path"]
        if tags.store_for(root) is None:
            self.log_warning(_tr.message("log.show_tag_search.tags_are_not_supported_here"))
            self.panel.render()
            return
        rows = self._known_tags()
        show_filter_list(
            self.panel, rows, title=_tr.title("dlg.show_tag_search.title"),
            to_label=lambda tag: tag.name,
            to_marks=lambda tag: [_tag_dot(tag.color)],
            on_accept=lambda tag: self.find_by_tag(tag.name),
            on_accept_text=lambda text: text.strip() and self.find_by_tag(text.strip()),
            on_remove=self._forget_known_tag,
            region=self._active_pane_region())
        self.panel.render()

    def find_by_tag(self, name: str) -> None:
        """List the files under the active pane's directory that carry tag
        ``name``, as a virtual listing. An index answers where one exists
        (Spotlight on macOS, locally or on a macOS host over SSH; getfattr -R
        on a Linux host); otherwise the tree is walked, reading tags as it
        goes, in a cancellable task."""
        pane_name = self.pm.active_pane
        root = self.active_pane()["path"]
        store = tags.store_for(root)
        if store is None:
            self.log_warning(_tr.message("log.find_by_tag.tags_are_not_supported_here"))
            return
        task = Task(_tr.label("tags.task.finding", name=name), config=self.config, kind="tags",
                    busy_label=_tr.label("tags.busy.searching"), exclusive=False)

        def run(t: Task) -> dict:
            hits = store.find(root, name, checkpoint=t.checkpoint)
            if hits is None:
                hits = self._walk_for_tag(t, root, store, name)
            return {"hits": hits, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            hits = res.get("hits") or []
            if res.get("cancelled"):
                self.log_info(_tr.message("log.find_by_tag.finding_tag_cancelled", name=name))
            elif not hits:
                self.log_info(_tr.message("log.find_by_tag.no_files_tagged_under", name=name, root=root))
            else:
                self.open_path_list(pane_name, hits, title=_tr.label("tags.list_title", name=name))
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    @staticmethod
    def _walk_for_tag(t, root, store, name: str) -> list:
        """The walk :meth:`find_by_tag` falls back on, batching reads so a
        per-call store reads a directory's worth at a time."""
        folded, hits, stack = name.casefold(), [], [root]
        while stack:
            t.checkpoint()
            directory = stack.pop()
            try:
                children = list(directory.iterdir())
            except (OSError, Exception):  # noqa: BLE001 — unreadable: skip
                continue
            found = store.read_many(children)
            for child in children:
                got = found.get(str(child))
                if isinstance(got, list) and any(tg.name.casefold() == folded for tg in got):
                    hits.append(str(child))
                try:
                    if child.is_dir() and not child.is_symlink():
                        stack.append(child)
                except Exception:  # noqa: BLE001
                    pass
            t.counted += len(children)
        return hits

    def _cursor_favorite_target(self, pane: dict):
        """``(entry, is_file)`` for the item under ``pane``'s cursor, or ``None``
        when there is none. ``is_file`` comes from the pane's own listing, so
        nothing is read from disk."""
        files = pane["files"]
        idx = pane["focused_index"]
        if not (files and 0 <= idx < len(files)):
            return None
        entry = files[idx]
        is_dir = pane.get("file_info", {}).get(str(entry), {}).get("is_dir", False)
        return entry, not is_dir

    def _add_cursor_favorite(self) -> None:
        """The context menu's Add to Favorites: a right-click names its row, so
        that row is what is added — no "this directory or the cursor item"
        choice, which :meth:`add_favorite` (B) still offers."""
        cursor = self._cursor_favorite_target(self.active_pane())
        if cursor is not None:
            self._name_favorite(*cursor)

    def _name_favorite(self, path, is_file: bool) -> None:
        """Ask for the name ``path`` is listed under, then save it. A path that
        is already a saved favorite opens as a rename, prefilled with its
        current name; one the config lists is left alone."""
        existing = favorites.find_favorite(str(path))
        if existing is not None and not existing.removable:
            self.log_info(_tr.message("log.name_favorite.already_a_favorite_from_config_py", name=existing.name))
            self.panel.render()
            return

        def accept(text: str) -> None:
            name = text.strip()
            status = favorites.add_favorite(name, str(path), is_file=is_file)
            if status == favorites.ADDED:
                self.log_info(_tr.message("log.name_favorite.added_favorite", name=name, path=path))
            elif status == favorites.RENAMED:
                self.log_info(_tr.message("log.name_favorite.renamed_favorite", name=name, path=path))
            else:
                self.log_error(_tr.message("log.name_favorite.could_not_save_favorite", path=path))
            self.panel.render()

        default = existing.name if existing else (path.name or str(path))
        show_input(self.panel,
                   title=(_tr.title("dlg.name_favorite.title_a") if existing else _tr.title("dlg.name_favorite.title_b")),
                   prompt=_tr.label("dlg.name_favorite.prompt"), text=default, on_accept=accept,
                   on_cancel=self.panel.render,
                   validate=lambda t: None if t.strip() else "Name cannot be empty",
                   region=self._active_pane_region())
        self.panel.render()

    def _active_pane_region(self) -> tuple[float, float]:
        """The ``(x, width)`` column span of the active pane, in base units, for
        anchoring pane-targeting dialogs over the pane they act on. Mirrors the
        pane_splitter geometry: the left pane gets ``left_pane_ratio`` of the
        width, the right pane the remainder."""
        sw, _ = panel_size(self.panel)
        if self._stacked:
            return (0.0, sw)       # panes stacked: each is the whole width
        left_w = sw * self.pm.left_pane_ratio
        if self.pm.active_pane == "left":
            return (0.0, left_w)
        return (left_w, sw - left_w)

    def _local_drives(self) -> list[dict]:
        """Fixed locations + mounted volumes, as ``{name, path}`` rows for the
        drives picker. The fixed part comes from ``DRIVE_LOCATIONS`` in the
        config — Home / Root / Documents / Downloads / Desktop unless the user
        defines their own list (issue #356) — while the volumes below it are
        always whatever the machine has mounted. SSH hosts are added by
        ``_ssh_drives``; S3 buckets (a credentialed network scan) stream in
        afterwards via ``_s3_drives_iter`` on the picker's loader thread."""
        system = platform.system()
        drives = get_drive_locations()
        if system == "Windows":
            for root in self._windows_drive_roots():
                drives.append({"name": root.rstrip("\\/"), "path": root})
        else:
            skip = ()
            if system == "Darwin":
                vol_roots = ["/Volumes"]
            elif sys.platform == "android":
                # An SD card or a USB drive is /storage/<its id>; the internal
                # storage (emulated, and its per-user alias self) is a fixed row.
                vol_roots = ["/storage"]
                skip = ("emulated", "self")
            else:
                vol_roots = [f"/media/{os.environ.get('USER', '')}", "/media", "/mnt"]
            for root in vol_roots:
                try:
                    rp = Path(root)
                    if rp.exists() and rp.is_dir():
                        for v in rp.iterdir():
                            if v.name not in skip and v.is_dir():
                                drives.append({"name": v.name, "path": str(v)})
                except Exception:
                    pass
        drives.extend(self._network_mount_drives())
        seen, out = set(), []
        for d in drives:
            if d["path"] not in seen:
                seen.add(d["path"])
                out.append(d)
        return out

    @staticmethod
    def _network_mount_drives() -> list[dict]:
        """Live network mounts as picker rows (issue #406).

        On macOS these are already in the ``/Volumes`` scan above and dedupe
        away. Windows is why this exists: XeFM connects **deviceless** by
        default, and a connection with no drive letter appears in no
        drive-letter listing — so without this row the picker could neither
        reach the share nor offer to disconnect it.

        Cheap by contract (``netmount.list_mounts`` is one syscall on macOS and
        the mount table on Windows); nothing here may grow into a probe.
        """
        rows = []
        for info in netmount.list_mounts():
            if info.kind != netmount.NETWORK:
                continue
            rows.append({"name": XeFMApp._volume_name(info.path),
                         "path": info.path})
        return rows

    @staticmethod
    def _volume_name(path: str) -> str:
        """The last component of a mount path, for a label.

        Both separators are handled rather than ``os.path.basename``: the paths
        that reach here include Windows UNC connections, and on a POSIX host
        ``basename`` would hand back the whole ``\\\\nas\\photo`` unsplit.
        That matters for the tests as much as for a machine — the naming is
        worth being able to check anywhere.
        """
        trimmed = path.rstrip("/\\")
        return trimmed.replace("\\", "/").rsplit("/", 1)[-1] or path

    @staticmethod
    def _windows_drive_roots() -> list[str]:
        """Drive roots (``C:\\``, ``D:\\``, …) on Windows. ``os.listdrives`` on
        Python ≥ 3.12, the ``GetLogicalDrives`` bitmask below that; both only ask
        the OS which letters exist, so an unready removable or network drive
        cannot stall the picker. Best-effort: an empty list on failure."""
        try:
            return list(os.listdrives())
        except AttributeError:
            pass
        except OSError:
            return []
        try:
            import ctypes
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        except Exception:
            return []
        return [f"{chr(ord('A') + i)}:\\" for i in range(26) if bitmask & (1 << i)]

    def _ssh_drives(self) -> list[dict]:
        """SSH hosts from ``~/.ssh/config`` as ``ssh://host/`` rows for the drives
        picker. Reads only the local config file (no network); best-effort, so a
        missing or unreadable config — or an absent SSH layer — yields nothing.
        ``Host *`` wildcard blocks are dropped by the parser, not connectable."""
        try:
            from xefm.ssh_config import SSHConfigParser
            hosts = SSHConfigParser().parse()
        except Exception:
            return []
        out = []
        for hostname, cfg in hosts.items():
            user = cfg.get("User", "")
            actual = cfg.get("HostName", hostname)
            label = f"{user}@{actual}" if user else actual
            out.append({"name": label, "path": f"ssh://{hostname}/"})
        return out

    @staticmethod
    def _aws_configured() -> bool:
        """Whether AWS credentials are plausibly available *locally* — env vars or
        an ``~/.aws`` config/credentials file. Used to skip the S3 scan entirely
        when there's nothing to scan, so the picker never blocks (and never waits
        on the IMDS endpoint) for the common no-AWS case."""
        if os.environ.get("AWS_ACCESS_KEY_ID") or os.environ.get("AWS_PROFILE"):
            return True
        aws = Path.home() / ".aws"
        try:
            return (aws / "credentials").exists() or (aws / "config").exists()
        except Exception:
            return False

    def _s3_scan_available(self) -> bool:
        """Whether the drives picker should scan S3 at all: boto3 importable and
        AWS credentials plausibly present locally. Checked before attaching the
        background scan, so the common no-AWS case starts no thread and shows no
        spinner."""
        try:
            from xefm.s3 import HAS_BOTO3
        except Exception:
            return False
        return HAS_BOTO3 and self._aws_configured()

    def _s3_drives_iter(self, cancel: threading.Event):
        """S3 buckets as ``s3://bucket/`` rows for the drives picker, yielded as
        they arrive. Runs on the picker's background loader thread (never the UI
        thread — issue #274), so the dialog opens instantly and bucket rows
        stream in below the local ones. Pages through ``ListBuckets`` where the
        SDK supports it, so a large account fills progressively rather than all
        at once. Bounded by short timeouts and best-effort: any AWS error simply
        ends the scan with the rows yielded so far.

        Note: EC2 instance-role (IMDS-only) credentials are intentionally not
        probed — ``_s3_scan_available`` requires an env var or ``~/.aws`` file —
        so that endpoint is never waited on."""
        try:
            from xefm.s3 import get_s3_probe_client, note_bucket_region
            client = get_s3_probe_client()
            if client.can_paginate("list_buckets"):
                pages = client.get_paginator("list_buckets").paginate()
            else:  # older botocore: ListBuckets has no paginator — one full call
                pages = [client.list_buckets()]
            for page in pages:
                if cancel.is_set():
                    return
                for b in page.get("Buckets", []):
                    # ListBuckets says where each bucket lives, which spares the
                    # first request to it a cross-region redirect (issue #418).
                    note_bucket_region(b["Name"], b.get("BucketRegion"))
                    yield {"name": b["Name"], "path": f"s3://{b['Name']}/"}
        except Exception:
            return

    def show_drives(self) -> None:
        """The drives picker: choose a volume / common location / SSH host / S3
        bucket and jump the active pane there (reuses the searchable-list dialog,
        like favorites). Local and SSH rows are ready instantly; S3 buckets — a
        credentialed network scan — stream in on the dialog's background loader
        while it is already open (issue #274). Selecting an ``ssh://`` or
        ``s3://`` row connects on first listing.

        The picker's remove key (``remove_list_item``) here **disconnects** a
        network mount or **ejects** a
        removable volume (issue #406). That rides the picker's existing remove
        hook: a row it declines stays put, which is exactly the behaviour every
        other row needs.
        """
        drives = self._local_drives() + self._ssh_drives()
        if platform.system() in ("Darwin", "Windows"):
            # First row, because it is the one thing in this list that is not
            # already reachable — everything else is somewhere the machine can
            # already go.
            drives.insert(0, {"name": _tr.label("drives.connect_server"), "path": "",
                              "action": "connect_server"})
        self._drives_dialog = show_filter_list(
            self.panel, drives, title=_tr.title("dlg.show_drives.title"),
            to_label=self._drive_label,
            on_accept=self._go_to_drive,
            on_remove=self._drive_remove,
            remove_label=_tr.label("hint.show_drives.disconnect"),
            remove_icon="eject",
            region=self._active_pane_region(),
            elide_where="middle",  # keep the path tail visible (issue #211)
            load_more=self._s3_drives_iter if self._s3_scan_available() else None)
        self.panel.render()

    @staticmethod
    def _drive_label(drive: dict) -> str:
        """``name — path``, or just the name for the action row, which has no
        path to show."""
        path = drive.get("path") or ""
        return f"{drive['name']}  —  {path}" if path else drive["name"]

    def _go_to_drive(self, drive: dict) -> None:
        if drive.get("action") == "connect_server":
            self.show_connect_server()
            return
        self._jump_pane_to(self.active_pane(), Path(drive["path"]),
                           log=_tr.message("log.jump.drive", path=drive['path']))

    # --- connecting to a server (issue #406) ---------------------------------

    def show_connect_server(self) -> None:
        """The Connect to Server picker: saved servers, which of them are
        mounted, and a way to reach one that is not in the list yet. Mounting is
        the operating system's (``xefm.netmount``), so what comes back is an
        ordinary local path and the pane goes there like any other."""
        if not netmount.is_supported():
            show_message_box(
                self.panel,
                _tr.message("dlg.show_connect_server.message"),
                title=_tr.title("dlg.show_connect_server.title"), icon="info")
            self.panel.render()
            return
        open_connect_server(self.panel, on_connected=self._connected_to_server,
                            region=self._active_pane_region())

    def _connected_to_server(self, path: str, label: str) -> None:
        """A share is mounted (or already was): send the pane into it."""
        self._jump_pane_to(self.active_pane(), Path(path),
                           log=_tr.message("log.jump.connected", label=label, path=path))

    def _drive_remove(self, drive: dict) -> bool:
        """The drives picker's remove key (``remove_list_item``): disconnect a
        share, eject a disk, or decline the row.

        Always returns False, for two different reasons. A row that is neither a
        network mount nor a removable volume — Home, a drive letter, an S3
        bucket, an SSH host — has nothing to remove, and declining is what
        leaves it in the list. A row that *does* have something to remove is not removed here
        either: unmounting can take real time (a server that has gone away is
        precisely when someone reaches for this), so it runs on a worker thread,
        and a row that vanished before the work finished would be claiming an
        outcome nobody knows yet. The picker closes instead, and the log says
        what happened.
        """
        path = drive.get("path") or ""
        info = netmount.classify(path) if path else None
        if info is None or info.kind not in (netmount.NETWORK, netmount.REMOVABLE):
            return False
        dialog = getattr(self, "_drives_dialog", None)
        if dialog is not None:
            self.panel.remove_layer(dialog)
            self._drives_dialog = None
        self._release_volume(info)
        return False

    def _release_volume(self, info) -> None:
        """Let go of a volume, then unmount or eject it on a worker thread.

        XeFM's own hold on the volume is the likeliest reason for a "resource
        busy" refusal, and the only one XeFM can do something about: a pane
        sitting inside it and the filesystem watcher pointed at that directory.
        So the panes are moved out first — to the volume's parent, which is
        where the user would have gone anyway — and the watcher is re-pointed
        before the unmount is attempted. Re-pointing is asynchronous (#410), so
        the worker waits for the monitor to settle rather than racing it.
        """
        ejecting = info.kind == netmount.REMOVABLE
        name = self._volume_name(info.path)
        escape = Path(self._volume_parent(info.path))
        for pane in (self.pm.left_pane, self.pm.right_pane):
            if self._inside_volume(pane.get("path"), info.path):
                self._jump_pane_to(pane, escape,
                                   log=_tr.message("log.jump.left_before_disconnect", path=info.path))
        self._sync_monitored_dirs()

        def work(_cancel) -> str:
            self.file_monitor.wait_for_idle(2.0)
            if ejecting:
                netmount.eject(info.path)
            else:
                netmount.unmount(info.path)
            return info.path

        def done(_result, error, cancelled) -> None:
            if cancelled:
                return
            if error is None:
                self.log_info(_tr.message("log.drives.ejected", path=info.path) if ejecting
                              else _tr.message("log.drives.disconnected", path=info.path))
            else:
                show_message_box(self.panel, str(error),
                                 title=(_tr.title("dlg.release_volume.title_a") if ejecting else _tr.title("dlg.release_volume.title_b")),
                                 icon="error")
            self.panel.render()

        run_connecting(self.panel,
                       _tr.label("drives.ejecting", name=name) if ejecting else _tr.label("drives.disconnecting", name=name),
                       work, done, title=_tr.title("drives.eject") if ejecting else _tr.title("drives.disconnect"))

    @staticmethod
    def _volume_parent(volume: str) -> str:
        """Where to send a pane that is standing on a volume about to go away.

        ``/Volumes`` for a Mac volume: local, instant, and where the user would
        have gone anyway. Home for everything else, because the alternatives are
        not directories to stand in — the parent of a deviceless UNC connection
        is the *server* (``\\\\nas``), and listing that would be a network
        round trip against the very machine being disconnected from, while the
        parent of ``Z:\\`` is nothing at all.
        """
        parent = os.path.dirname(volume.rstrip("/\\"))
        if parent and not parent.startswith("\\\\"):
            return parent
        return os.path.expanduser("~")

    @staticmethod
    def _inside_volume(pane_path, volume: str) -> bool:
        """Whether a pane is standing on the volume or somewhere below it.
        String comparison, not ``resolve()``: this is asked about a volume that
        may be half gone already, and no navigation in XeFM resolves paths."""
        try:
            path = str(pane_path)
        except Exception:
            return False
        root = volume.rstrip("/\\")
        if not root:
            return False
        return path == root or path == volume or path.startswith(root + os.sep)

    def show_search(self) -> None:
        """Live filename search under the active pane (``find_files``): opens
        the progressive search dialog in filename mode. Typing walks the tree
        (bounded, honouring the hidden-file setting) and streams matching entries
        into the list as you type; Tab switches to content search; Enter feeds the
        *whole* result set into the pane and lands the cursor on the hit you were
        standing on (``_feed_search_results``)."""
        self._open_search("filename")

    def show_content_search(self) -> None:
        """Live content (grep) search under the active pane (``find_in_files``):
        opens the progressive search dialog in content mode. Typing walks the tree
        reading text files and streams each matching line; Tab switches to
        filename search; Enter feeds the *whole* result set into the pane —
        collapsed to one row per file — and lands the cursor on the hit you were
        standing on (``_feed_search_results``)."""
        self._open_search("content")

    #: State keys for each search mode's query history (#609). The index's is
    #: the one #579 already kept.
    _SEARCH_HISTORY = {"filename": "search.history.filename",
                       "content": "search.history.content",
                       "index": "index_search.history"}

    def _index_scope(self, pane: dict) -> str | None:
        """Why the OS index cannot search ``pane``, or None when it can."""
        why = os_index.unavailable()
        if why:
            return why
        scope = pane["path"]
        if pane.get("virtual") or path_schemes.is_uri(str(scope)):
            return _tr.message("log.index_search.not_local", engine=os_index.engine(), scope=scope)
        return None

    def _open_search(self, initial_mode: str) -> None:
        """Open the progressive search dialog anchored over the active pane.
        ``find_files``, ``find_in_files`` and ``index_search`` all land here —
        they differ only in the starting mode, and Tab steps through the modes
        in place: filenames, content, and the OS index where this pane can use
        it (#609). The dialog runs ``search_iter`` on a worker thread and
        streams results in, so a huge tree never blocks the UI; each keystroke
        supersedes the previous search.

        An active pane filter narrows *content* search to the files it matches
        (issue #305) — the same files the user is looking at — and the dialog
        title names the pattern so the narrowing is visible. Filename search
        ignores it: its query is itself a filename pattern.

        The dialog's live options (issue #312) are read here, in the closure the
        dialog runs, rather than by the dialog itself: it shows them and re-runs
        when one changes, and this is the only place that knows what they mean.
        Their meaning is :mod:`xefm.search_options`, and the filter chips' —
        kind, date, size, in every mode — :mod:`xefm.search_filters`."""
        pane = self.active_pane()
        root = pane["path"]
        root_str = str(root)
        name_filter = pane.get("filter_pattern") or ""
        options = self._search_option_set()
        engine = os_index.engine() or _tr.label("search_dialog.index_engine")
        modes = ("filename", "content")
        if self._index_scope(pane) is None:
            modes += ("index",)
        if initial_mode not in modes:
            initial_mode = "filename"

        def keep():
            return search_filters.predicate(options.snapshot())

        def can_search(mode, query):
            if query:
                return True
            # The chips can search on their own — "every image here, changed
            # this week" — except in content, which needs words to look for.
            return mode != "content" and search_filters.active(options.snapshot())

        def search_iter(mode, query, cancel):
            case = options[search_opts.CASE]
            recursive = options[search_opts.SUBDIRS]
            if mode == "content":
                # re.error still surfaces in the dialog — and a search with the
                # regex option off can no longer raise one at all.
                pattern = search_opts.content_regex(
                    query, case=case, word=options[search_opts.WORD],
                    regex=options[search_opts.REGEX])
                yield from self._iter_content_matches(root, pattern, cancel,
                                                      name_filter=name_filter,
                                                      recursive=recursive,
                                                      keep=keep())
            elif mode == "index":
                yield from self._iter_index_matches(root_str, query, cancel,
                                                    options.snapshot())
            else:
                yield from self._iter_filename_matches(root, query or "*", cancel,
                                                       case=case,
                                                       recursive=recursive,
                                                       keep=keep())

        def rel(s: str) -> str:
            # os.sep too: a local path on Windows continues with "\".
            return s[len(root_str):].lstrip("/" + os.sep) if s.startswith(root_str) else s

        def to_label(mode, value):
            if mode == "content":
                return f"{rel(str(value['path']))}:{value['line']}: {value['text']}"
            return rel(str(value))

        def on_accept(mode, value):
            # Feed-by-default: accepting doesn't navigate to the one hit — it
            # feeds the *whole* result set into the active pane as a flat virtual
            # listing, so every file operation can act on it. Read the dialog's
            # full results + current query; the accepted ``value`` only decides
            # which row the cursor lands on (issue #224).
            query = dialog.query_edit.text.strip()
            if query:
                self._record_history(self._SEARCH_HISTORY[mode], query)
            self._feed_search_results(mode, list(dialog.results), root, query,
                                      focus=value,
                                      filters=search_filters.describe(options.snapshot()))

        titles = {"filename": _tr.title("search_dialog.title.filename"),
                  "content": _tr.title("search_dialog.title.content"),
                  "index": _tr.title("search_dialog.title.index", engine=engine)}
        if name_filter:
            titles["content"] = _tr.title("search_dialog.title.content_filtered",
                                          filter=filters.label(name_filter))
        dialog = show_progressive_search(
            self.panel, initial_mode=initial_mode,
            search_iter=search_iter, to_label=to_label, on_accept=on_accept,
            titles=titles, accept_hint=_tr.label("hint.open_search.feed"), options=options,
            region=self._active_pane_region(), modes=modes,
            mode_names={"filename": _tr.label("search_dialog.mode.filename"),
                        "content": _tr.label("search_dialog.mode.content"),
                        "index": engine},
            can_search=can_search,
            history=lambda mode: self._query_history(self._SEARCH_HISTORY[mode]),
            on_history_remove=lambda mode, query: self._forget_history(
                self._SEARCH_HISTORY[mode], query))
        self.panel.render()

    def _iter_index_matches(self, root: str, query: str, cancel, values: dict):
        """The OS index's answer for ``query`` under ``root``, checked against
        the filter chips (#609). With no words, the chips alone are the query.
        A failure is said in the dialog's status line."""
        engine = os_index.engine() or ""
        text = query or search_filters.index_query(engine, values)
        if not text:
            return
        result = os_index.search(text, root, cancelled=cancel.is_set)
        if result.cancelled or cancel.is_set():
            return
        if result.error:
            raise SearchFailed(result.error)
        keep = search_filters.predicate(values)
        for raw in result.paths:
            if cancel.is_set():
                return
            if keep is not None:
                attrs = search_filters.stat_attrs(raw)
                if attrs is None or not keep(os.path.basename(raw), attrs):
                    continue
            yield Path(raw)

    def _search_option_set(self) -> OptionSet:
        """The search dialog's options, built once and kept for the session.

        Kept on the app rather than on the dialog so a case choice survives
        closing and reopening the search — the one thing a per-dialog set would
        lose that anyone would miss. What does *not* survive is anything the
        declaration marked transient: ``reset_transient`` puts the walk's scope
        back to "everything under here" on every open, so a search narrowed to
        one directory never silently narrows the next one
        (:mod:`xefm.search_options`)."""
        options = getattr(self, "_search_options", None)
        if options is None:
            options = self._search_options = OptionSet(
                search_opts.SEARCH_OPTIONS + search_filters.SEARCH_FILTERS)
        options.reset_transient()
        return options

    def _feed_search_results(self, mode: str, results: list, root, query: str,
                             focus=None, filters: str = "") -> None:
        """Turn a search result set into the active pane's flat, virtual listing
        (feed-by-default; see the search dialog's ``on_accept``). Filename results
        are ``Path`` objects; content results are ``{path, line, text}`` hits,
        collapsed to **one entry per file** (ops act on files, not lines) with the
        *first* match's line/text kept in ``virtual['meta']`` for the Info dialog
        and reveal-at-line. Starts unfiltered, keeping the pane's current sort.

        ``focus`` is the hit that was accepted in the dialog (a ``Path``, or a
        content hit dict); the cursor lands on its row rather than at the top, so
        the file you picked is the one under the cursor (issue #224)."""
        pane = self.active_pane()
        meta: dict[str, dict] = {}
        if mode == "content":
            paths, seen = [], set()
            for hit in results:
                p = hit["path"]
                key = str(p)
                if key in seen:
                    continue  # first match per file wins; later lines drop
                seen.add(key)
                paths.append(p)
                meta[key] = {"line": hit["line"], "text": hit["text"]}
        else:
            paths = list(results)
        if not paths:
            self.log_info(_tr.message("log.feed_search_results.no_results_to_open"))
            self.panel.render()
            return
        virtual = {
            "kind": "search", "root": Path(root), "mode": mode,
            "query": query, "results": paths, "meta": meta,
            # The filter chips in force, in words, for the header (#609).
            "filters": filters,
        }
        said = " · ".join(part for part in (f'"{query}"' if query else "", filters) if part)

        def landed(p: dict) -> None:
            self._focus_result(p, focus)
            self.log_info(_tr.message("log.landed.search_results_for_item_s", said=said, count=len(virtual["results"]), virtual_keys_hint=self._virtual_keys_hint()))

        self._list_virtual(pane, virtual, on_ready=landed,
                           on_empty=lambda _result: self.log_info(_tr.message("log.feed_search_results.no_results_to_open")))
        self.panel.render()

    def _virtual_keys_hint(self) -> str:
        """The keys that work a virtual pane, for the line announcing one."""
        return (f'{self._keys_label("sync_current_to_other")} go to location · '
                f'{self._keys_label("sync_other_to_current")} reveal in other '
                f'pane · {self._keys_label("go_parent")} back')

    def _focus_result(self, pane: dict, focus) -> None:
        """Land ``pane``'s cursor on the fed result ``focus`` (a ``Path`` or a
        content-hit dict), scrolling it into view. Matching is by full path — a
        search set spans directories, so names alone can collide. A missing or
        unmatched ``focus`` leaves the cursor where it is (the top)."""
        if focus is None:
            return
        target = focus["path"] if isinstance(focus, dict) else focus
        target = str(target)
        for i, entry in enumerate(pane["files"]):
            if str(entry) == target:
                pane["focused_index"] = i
                self.pm.adjust_scroll_for_focus(pane, self._display_height())
                return

    def _iter_filename_matches(self, root, pattern, cancel, *,
                               case: bool = False, recursive: bool = True,
                               keep=None, named_root: bool = False):
        """Walk under ``root`` (:func:`xefm.tree_walk.walk` — several directories
        at once over SSH) yielding entries whose name matches
        ``pattern`` (a glob), checking ``cancel`` between entries so
        a superseded search stops promptly. The pattern is matched against the
        *whole* filename — an exact glob (issue #231): ``report.txt`` matches only
        that name, and wildcards are used explicitly for partial matches
        (``*.py``, ``report*``, or ``*report*`` for the old "contains" behaviour).
        Hidden entries are skipped unless the pane is showing them. The walk is
        unbounded (issue #305 — a size cap silently hid far-away matches); the
        result cap and cancellation are applied by the dialog consuming this
        generator.

        ``case`` is the dialog's case option, off by default, so a pattern
        matches either case unless it is turned on. ``recursive=False`` searches
        this directory alone: subdirectories still *match* by name, they are
        just not descended.

        ``named_root`` is for a root the caller named (the public API, #962):
        a file there is searched as itself (:func:`tree_walk.walk_root`)."""
        match = search_opts.filename_matcher(pattern, case=case)
        # One listing per directory answers both questions asked of every entry
        # — is it hidden, is it a directory to descend — instead of a stat
        # apiece; the walk lists several at once where that pays (SSH).
        shows, descend = _search_rules(self.flm.show_hidden, recursive)
        walk = tree_walk.walk_root if named_root else tree_walk.walk
        for e, attrs in walk(root, cancel, descend):
            if (attrs.get("explicit") or shows(e, attrs)) \
                    and match(name_key.compare_name(e)) \
                    and (keep is None or keep(e.name, attrs)):
                yield e

    def _go_to_result(self, entry) -> None:
        pane = self.active_pane()
        pane["path"] = entry.parent
        self._refresh(pane, on_ready=lambda p: self._select_by_name(p, entry.name))
        self.log_info(_tr.message("log.go_to_result.found", entry=entry))
        self.panel.render()

    @staticmethod
    def _virtual_focused_entry(pane: dict):
        """The real ``Path`` under the cursor of a ``pane`` that shows entries
        standing for places elsewhere — the row of a virtual (search-results)
        pane, or the target of a reference in an ``.xft`` tree (#573) — or
        ``None``. Used by the reveal keys to find *which* place to open."""
        files = pane["files"]
        idx = pane["focused_index"]
        if not (files and 0 <= idx < len(files)):
            return None
        if pane.get("virtual"):
            return files[idx]
        if xft.is_xft_path(pane["path"]):
            return files[idx].target()
        return None
        files = pane["files"]
        idx = pane["focused_index"]
        if files and 0 <= idx < len(files):
            return files[idx]
        return None

    @staticmethod
    def _focused_name(pane: dict):
        """The name of the entry under a pane's cursor, or ``None`` if empty."""
        files = pane["files"]
        idx = pane["focused_index"]
        if files and 0 <= idx < len(files):
            return files[idx].name
        return None

    def _go_to_dir(self, dest: dict, target_dir, target_name) -> None:
        """Point ``dest`` at ``target_dir`` and land the cursor on ``target_name``
        (or the top if it's None/gone). Leaves virtual mode if ``dest`` was in it,
        and always re-lists — so it is correct even when ``dest``'s path already
        equals ``target_dir`` (a stale virtual listing still gets replaced, and an
        'already there' sync just moves the cursor)."""
        self._remember_cursor(dest)
        self._exit_virtual(dest)
        dest["path"] = target_dir
        dest["selected_files"].clear()
        self._refresh(
            dest,
            on_ready=(lambda p: self._select_by_name(p, target_name)) if target_name
            else self._restore_remembered_cursor,
        )
        self.panel.render()

    def _reveal_result_other(self) -> bool:
        """``sync_other_to_current`` from the results pane: open the result's real
        directory in the *other* pane (landing on the file), keeping the result
        set intact here — reveal without leaving virtual mode. Only meaningful when
        the active pane is the virtual one; returns False otherwise."""
        pane = self.active_pane()
        if xft.is_xft_path(pane["path"]) and pane["selected_files"]:
            return self._reveal_selected_targets(pane)
        entry = self._virtual_focused_entry(pane)
        if entry is None:
            return False
        other = self.pm.get_inactive_pane()
        self._remember_cursor(other)
        self._exit_virtual(other)
        other["path"] = entry.parent
        other["selected_files"].clear()
        self._refresh(other, on_ready=lambda p: self._select_by_name(p, entry.name))
        self.log_info(_tr.message("log.reveal_result_other.revealed_in_other_pane", parent=entry.parent))
        self.panel.render()
        return True

    def _reveal_selected_targets(self, pane: dict) -> bool:
        """``sync_other_to_current`` over a selection in an ``.xft`` tree:
        open every selected reference's real file in the other pane as one
        list, where duplicates spread over many folders can be dealt with
        together (#549 decision 4). A provisional tree asks first — its groups
        may still change under the selection."""
        selected = [f for f in pane["files"] if str(f) in pane["selected_files"]]
        targets = []
        for entry in selected:
            target = entry.target()
            if target is not None:
                targets.append(target)
            elif entry.is_dir():
                targets.extend(t for t in (c.target() for c in entry.iterdir()) if t)
        if not targets:
            self.log_info(_tr.message("log.reveal_selected_targets.nothing_selected_points_at_a_file"))
            return True
        file_path, _key = xft.split(pane["path"])
        title = f"{_StdPath(file_path).name}: {len(targets)} selected"
        other_name = "right" if self.pm.active_pane == "left" else "left"

        def go() -> None:
            self.open_path_list(other_name, [str(t) for t in targets], title=title)
            self.panel.render()

        try:
            doc = xft.load(file_path)
        except OSError:
            doc = None
        if doc is not None and doc.provisional:
            def on_result(label: str) -> None:
                if _i18n.is_button(label, "dlg.reveal_selected_targets.button.open"):
                    go()
                self.panel.render()

            show_message_box(
                self.panel,
                f"This tree is still being written ({doc.progress_text() or 'in progress'}), "
                f"and its groups may change.\n\nOpen the **{len(targets)}** selected "
                f"file(s) in the other pane anyway?",
                title=_tr.title("dlg.reveal_selected_targets.title"), icon="warning", buttons=(_tr.button("dlg.reveal_selected_targets.button.open"), _tr.button("dlg.reveal_selected_targets.button.cancel")),
                default=1, cancel=1, on_result=on_result, markdown=True)
            self.panel.render()
            return True
        go()
        return True

    # --- .xft trees being rewritten (#573) ---------------------------------

    _xft_poller = None

    def _watch_xft(self) -> None:
        """While a pane shows a provisional ``.xft`` tree, look at the file
        every two seconds and re-read the pane when a producer has rewritten
        it. The poller ends once no pane shows a provisional tree."""
        with _POLLER_LOCK:
            poller = self._xft_poller
            if poller is not None and poller.is_alive():
                return
            self._start_xft_poller()

    def _start_xft_poller(self) -> None:
        """Start _watch_xft's poller (under _POLLER_LOCK)."""

        def provisional_files() -> set:
            files = set()
            for name in ("left", "right"):
                path = self.pane(name)["path"]
                if xft.is_xft_path(path):
                    file_path, _key = xft.split(path)
                    try:
                        if xft.load(file_path).provisional:
                            files.add(file_path)
                    except OSError:
                        pass
            return files

        def poll() -> None:
            stamps = {}
            while True:
                time.sleep(2.0)
                with _POLLER_LOCK:               # as the scan poller (_ensure_scan_poller)
                    files = provisional_files()
                    if not files:
                        self._xft_poller = None
                if not files:
                    self._xft_dirty = True
                    self._wake_pump()
                    return
                for f in files:
                    try:
                        stamp = xft.load(f).stamp
                    except OSError:
                        continue
                    if stamps.get(f) not in (None, stamp):
                        self._xft_dirty = True
                        self._wake_pump()
                    stamps[f] = stamp

        self._xft_poller = threading.Thread(target=poll, name="xefm-xft-poll",
                                              daemon=True)
        self._xft_poller.start()

    def _pump_xft(self) -> bool:
        """On the UI thread: re-read every pane inside an ``.xft`` tree that
        changed. A pane whose group a rewrite renamed follows it by its
        anchor; one whose group is gone returns to the top, and says why."""
        if not getattr(self, "_xft_dirty", False):
            return False
        self._xft_dirty = False
        changed = False
        for name in ("left", "right"):
            pane = self.pane(name)
            if not xft.is_xft_path(pane["path"]):
                continue
            changed = True
            file_path, key = xft.split(pane["path"])
            if pane["path"].exists():
                self._relist(pane)
                continue
            top = key.split("/", 1)[0]
            old = pane.get("_xft_anchor")
            try:
                doc = xft.load(file_path)
                moved = xft.find_group(doc, old) if old else None
            except OSError:
                moved = None
            if moved:
                rest = key.split("/", 1)[1] if "/" in key else ""
                new = Path(xft.uri_for(file_path) + moved + (f"/{rest}" if rest else ""))
                pane["path"] = new if new.exists() else Path(xft.uri_for(file_path) + moved)
                self._refresh(pane)
            else:
                pane["path"] = Path(xft.uri_for(file_path))
                self._refresh(pane)
                self.log_info(_tr.message("log.pump_xft.the_group_changed_while_the_scan_went_on", top=top))
        return changed

    def _note_xft_anchor(self, pane: dict) -> None:
        """Called as a pane lists an ``.xft`` path: remember the anchor of the
        group it is in, so a rewrite that renames the group can be followed
        (:meth:`_pump_xft`), and watch the file if it is provisional."""
        path = pane["path"]
        pane["_xft_anchor"] = None
        if not xft.is_xft_path(path):
            return
        file_path, key = xft.split(path)
        try:
            doc = xft.load(file_path)
        except OSError:
            return
        if doc.provisional:
            self._watch_xft()
        top = key.split("/", 1)[0]
        node = doc.root.child(top) if top else None
        if node is not None and node.is_group:
            pane["_xft_anchor"] = node.anchor_target()

    @staticmethod
    def _sniff_text_encoding(path, sample_size: int = 1024) -> str | None:
        """The codec content search reads ``path`` with, or ``None`` for a file
        with nothing to grep (binary, empty, unreadable) — see
        :func:`xefm.content_read.text_encoding`. The search itself sniffs from
        the handle it reads with (:func:`xefm.content_read.open_text`)."""
        try:
            with path.open("rb") as f:
                chunk = f.read(sample_size)
        except Exception:
            return None
        return content_read.text_encoding(chunk)

    def _iter_content_matches(self, root, regex, cancel, max_line: int = 200,
                              name_filter: str = "", *, recursive: bool = True,
                              keep=None, named_root: bool = False):
        """Walk under ``root`` (:func:`xefm.tree_walk.walk`) yielding
        ``{path, line, text}`` for each
        line of a text file that matches ``regex`` (compiled), checking ``cancel``
        between entries so a superseded search stops promptly. ``name_filter`` is
        the pane's filter (issue #305): when set, only the files it shows are
        read — resolved through :mod:`xefm.filters`, so a typed glob and a filter
        the config defined narrow the search alike — while directories are still
        descended. Binary and (unless
        the pane shows them) hidden entries are skipped, with Unicode BOMs
        deciding text-ness before the binary sniff (``_sniff_text_encoding``).
        The walk is unbounded (issue #305 — a size cap silently hid far-away
        matches); the result cap and cancellation are applied by the dialog
        consuming this generator. ``recursive=False`` greps this directory
        alone — the dialog's subfolder option, and the one that changes what the
        search *costs* rather than how it reads the query.

        Case sensitivity, word boundaries and whether the query is a regular
        expression at all are not decided here: the pattern arrives compiled,
        which is what keeps three of the dialog's four options out of the walk
        entirely (:mod:`xefm.search_options`).

        ``named_root`` is for a root the caller named (the public API, #962):
        a file there is searched as itself (:func:`tree_walk.walk_root`)."""
        # The pane's filter, whichever kind it is — a typed glob or a filter the
        # config registered — applied to the same entries the pane would show.
        match = filters.matcher(name_filter) if name_filter else None
        shows, descend = _search_rules(self.flm.show_hidden, recursive)

        # On a remote storage the walk's listings and the read-ahead share
        # one pool, so the search as a whole stays within what the storage
        # serves at once (#539). Locally there is no pool: one file at a time.
        # Daemon threads: quitting mid-search drops the reads in flight.
        workers = tree_walk.parallel_reads(root)
        pool = (DaemonPool(workers, name="xefm-search-read")
                if workers > 1 else None)

        walk = tree_walk.walk_root if named_root else tree_walk.walk

        def candidates():
            for e, attrs in walk(root, cancel, descend, pool=pool):
                if attrs["is_dir"] or not (attrs.get("explicit") or shows(e, attrs)):
                    continue
                # The filter chips (#609), before a byte is read.
                if keep is not None and not keep(e.name, attrs):
                    continue
                try:
                    if match is not None and not match(e, attrs):
                        continue
                except Exception:
                    continue
                yield e, attrs

        if pool is None:
            files = ((e, attrs, None) for e, attrs in candidates())
        else:
            files = content_read.read_ahead(
                candidates(), cancel, pool, workers,
                lambda e, _attrs: not document_text.handles(e))
        try:
            for e, _attrs, read in files:
                stream = None
                try:
                    if document_text.handles(e):
                        # A PDF or an Office file is searched through its
                        # text, the same text the viewer shows (#575).
                        lines = document_text.extract(e).lines
                    else:
                        if read is not None and not content_read.finished(
                                read, cancel):
                            return
                        data = read.result() if read is not None else None
                        stream = lines = (
                            content_read.text_of(data) if data is not None
                            else content_read.open_text(e))
                        if lines is None:
                            continue
                    for line_num, line in enumerate(lines, 1):
                        if cancel.is_set():
                            return
                        if regex.search(line):
                            yield {"path": e, "line": line_num,
                                   "text": line.strip()[:max_line]}
                except Exception:
                    continue
                finally:
                    if stream is not None:
                        stream.close()
        finally:
            if pool is not None:
                # Reads and listings not started are dropped; ones running
                # finish on their own and are discarded.
                pool.shutdown(wait=False, cancel_futures=True)

    def _go_to_content_hit(self, hit) -> None:
        entry = hit["path"]
        pane = self.active_pane()
        pane["path"] = entry.parent
        self._refresh(pane, on_ready=lambda p: self._select_by_name(p, entry.name))
        self.log_info(_tr.message("log.go_to_content_hit.match", entry=entry, line=hit['line']))
        self.panel.render()

    def show_history(self) -> None:
        """The recent-directory picker: pick a previously visited directory and
        jump the active pane there. Shows most-recent-first, de-duplicated.

        The picker's remove key forgets the highlighted directory (#271) — see
        :meth:`_forget_history_path`."""
        items = self._recent_dirs_most_recent_first()
        if not items:
            show_message_box(self.panel, _tr.message("dlg.show_history.message"),
                             title=_tr.title("dlg.show_history.title"), icon="info")
            self.panel.render()
            return
        # Middle-elide long paths ("/Users/…/deep/dir") so the tail — the actual
        # destination directory — stays visible, instead of an end clip that
        # hides it (issue #211).
        show_filter_list(
            self.panel, items, title=_tr.title("dlg.show_history.title"), to_label=lambda p: p,
            on_accept=self._go_to_history, on_remove=self._forget_history_path,
            region=self._active_pane_region(), elide_where="middle")
        self.panel.render()

    def _go_to_history(self, path: str) -> None:
        self._jump_pane_to(self.active_pane(), Path(path),
                           log=_tr.message("log.jump.history", path=path))

    def show_programs(self) -> None:
        """The external-programs picker: choose a configured program and launch it
        on the selection (or the focused entry). Launched without blocking the UI,
        with the active pane as the working directory, the ``XEFM_*`` variables in
        the environment, and stdout/stderr streamed into the log pane. An entry
        marked ``'terminal': True`` instead gets the terminal via suspend/resume
        (like ``edit_file``) so full-screen programs (vim, less) work — in the
        desktop app, a terminal session of its own. Other programs' stdin reads
        EOF."""
        programs = getattr(self.config, "PROGRAMS", None) or []
        if not programs:
            show_message_box(self.panel, _tr.message("dlg.show_programs.message"),
                             title=_tr.title("dlg.show_programs.title2"), icon="info")
            self.panel.render()
            return
        show_filter_list(
            self.panel, programs, title=_tr.title("dlg.show_programs.title"),
            to_label=lambda p: p.get("name", "?"),
            on_accept=self._run_program, region=self._active_pane_region())
        self.panel.render()

    def _run_program(self, program: dict) -> None:
        from xefm.external_programs import (get_selected_or_cursor_files,
                                           program_wants_terminal)
        pane = self.active_pane()
        command = list(program.get("command", []))
        if not command:
            self.log_warning(_tr.message("log.run_program.program_has_no_command", get=program.get('name')))
            return
        env, cwd = self._program_env(pane)
        if pane.get("virtual"):
            # A virtual (search-results) pane has no single directory: bare names
            # resolved via one cwd can't reach files scattered across the tree.
            # Pass absolute paths, and run from the search root.
            args = [str(p) for p in self._selected_or_focused(pane)]
        else:
            args = get_selected_or_cursor_files(pane)  # bare names, resolved via cwd
        self._launch_program(program.get("name", "?"), command + args,
                             cwd=cwd, env=env,
                             terminal=program_wants_terminal(program))

    def _program_env(self, pane: dict) -> tuple[dict, str]:
        """``(env, cwd)`` for an external program launched from ``pane``: our
        environment plus the ``XEFM_*`` variables, and the pane's directory —
        the root on a virtual pane (a search-results feed, an imported list).
        Shared by the ``PROGRAMS`` picker and ``ctx.run_program()`` so the two can never hand
        a program different contracts."""
        from xefm.external_programs import (build_xefm_env,
                                           ensure_common_paths_in_env,
                                           quote_filenames_with_double_quotes)
        env = os.environ.copy()
        ensure_common_paths_in_env(env)
        env.update(build_xefm_env(self.pm.left_pane, self.pm.right_pane,
                                  self.pm.get_current_pane(),
                                  self.pm.get_inactive_pane()))
        # A program can ask for the panes as they are now, too (#900).
        self._with_remote_env(env, "program")
        virtual = pane.get("virtual")
        if not virtual:
            return env, str(pane["path"])
        # Same env contract as anywhere else — SELECTED is the selection
        # alone, FOCUSED the cursor — but spelled with absolute paths from
        # the search root rather than bare names, mirroring the argv
        # _run_program builds. A list with no common root runs from the
        # directory the pane showed before it, the one ⌫ goes back to.
        root = virtual["root"]
        cwd = str(pane["path"] if root is name_key.WHOLE_PATH else root)
        env["XEFM_THIS_DIR"] = cwd
        picked = [f for f in pane["files"] if str(f) in pane["selected_files"]]
        env["XEFM_THIS_SELECTED"] = " ".join(
            quote_filenames_with_double_quotes([str(f) for f in picked]))
        hit = self._virtual_focused_entry(pane)
        env["XEFM_THIS_FOCUSED"] = " ".join(
            quote_filenames_with_double_quotes([str(hit)] if hit else []))
        return env, cwd

    def _launch_program(self, name: str, argv: list, *, cwd: str | None,
                        env: dict, terminal: bool, on_exit=None) -> int | None:
        """Launch ``argv`` one of two ways (``PROGRAMS``, Open With,
        ``ctx.run_program``). ``terminal`` hands the child the tty via
        suspend/resume and waits, returning its exit code — or, in the desktop
        app, runs it in a terminal session of its own and returns ``None`` at
        once. Otherwise it runs in the background with stdout/stderr streamed
        into the log pane, and this returns ``None`` at once.

        ``on_exit(code)``, when given, runs on the UI thread once the program
        has exited, in every one of those ways, and never before this
        returns (#900). ``code`` is None when it could not be started or the
        exit could not be learned."""
        _started, code = self._start_program(name, argv, cwd=cwd, env=env,
                                             terminal=terminal, on_exit=on_exit,
                                             pause_on_error=True)
        return code

    def _start_program(self, label: str, argv: list, *, cwd: str | None, env: dict,
                       terminal: bool, on_exit=None, pause_on_error: bool = False,
                       announce: bool = True, outlives: bool = False,
                       name: str | None = None) -> tuple[bool, int | None]:
        """:meth:`_launch_program`'s work: ``(started, exit code)``, the code
        known only for terminal mode's hand-over. ``announce`` logs the
        background launch; ``outlives`` starts a background child that may
        outlive XeFM (see :meth:`_run_configured`). ``name`` names a terminal
        session (``label`` when None)."""
        from xefm.external_programs import SUBPROCESS_NO_WINDOW, resolve_command

        def exited(code) -> None:
            if on_exit is not None:
                self._call_later(lambda: on_exit(code))

        if terminal:
            if not in_terminal():
                # A terminal session (#900): the program runs in the window,
                # like terminal mode's hand-over, can be hidden while it runs,
                # and the panes re-read when it ends. Not waited for: the UI
                # thread is ours.
                if not self._terminal_ready():
                    exited(None)
                    return False, None
                self._start_session(argv, cwd=cwd, env=env, name=name or label,
                                    named=bool(name),
                                    shell=False,
                                    on_done=exited if on_exit else None)
                return True, None
            # Full-screen child (vim, less, a REPL): hand over the tty and wait.
            code = self._run_in_terminal(argv, cwd=cwd, env=env,
                                         pause_on_error=pause_on_error)
            exited(code)
            return code is not None, code
        extra: dict = {}
        if outlives and os.name != "nt":
            # It may stay open after XeFM quits (an editor): a session of its
            # own, so the terminal hanging up does not reach it, and SIGPIPE
            # left ignored as XeFM has it, so the log pane's pipe breaking does
            # not kill it - a write then fails with EPIPE instead.
            extra = {"start_new_session": True, "restore_signals": False}
        # One that is XeFM's to run and stop (#1155): a background task, and
        # the root of a process tree, so stopping it stops what it started.
        # An editor that may outlive XeFM is not a job.
        from xefm.process_tree import tree_popen_kwargs
        popen_extra, job = ((dict(SUBPROCESS_NO_WINDOW, **extra), None) if outlives
                            else tree_popen_kwargs(dict(SUBPROCESS_NO_WINDOW)))
        try:
            # Pipes, never the terminal: in TUI mode a direct write would corrupt
            # the screen we own; in desktop mode there may be no terminal at all.
            # stdin reads EOF so an interactive program can't hang on input.
            # SUBPROCESS_NO_WINDOW keeps a console program - a .cmd launcher
            # like code.cmd too (#933) - from flashing a window of its own on
            # Windows, where the GUI backend has no console to lend.
            proc = subprocess.Popen(
                resolve_command(argv, env), cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, errors="replace",
                **popen_extra)
        except FileNotFoundError:
            if job is not None:
                job.close()
            self.log_error(_tr.message("log.start_program.command_not_found", value=argv[0]))
            exited(None)
            self.panel.render()
            return False, None
        except Exception as exc:
            if job is not None:
                job.close()
            self.log_error(_tr.message("log.start_program.failed_to_launch", label=label, exc=exc))
            exited(None)
            self.panel.render()
            return False, None
        if job is not None:
            job.attach(proc.pid)
        if announce:
            self.log_info(_tr.message("log.start_program.launched", label=label))
        if outlives:
            self._watch_program(label, proc, on_exit=exited if on_exit else None)
        else:
            self._run_program_task(label, proc, job, on_exit=exited if on_exit else None)
        if announce:
            self.panel.render()
        return True, None

    #: Seconds the exit report waits, after the program has exited, for the
    #: rest of its output: a child it started may hold the pipe for longer.
    _OUTPUT_DRAIN_S = 1.0

    #: Seconds between a program task's looks at whether it was cancelled.
    _PROGRAM_POLL = 0.2

    def _run_program_task(self, name: str, proc: subprocess.Popen, job,
                          on_exit=None) -> None:
        """Follow a background program as a task (#1155): in the tasks list and
        the status bar while it runs, its output streamed into the log as
        :meth:`_watch_program` does, and stopped - with everything it
        started (:mod:`xefm.process_tree`) - when the task is cancelled, from
        the tasks list, its progress dialog, or Quit."""
        from xefm.process_tree import kill_tree
        readers = self._stream_program_output(proc)
        task = Task(name, config=self.config, kind="program",
                    busy_label=_tr.label("task.busy.running_program"), exclusive=False)

        def run(t: Task) -> dict:
            try:
                while True:
                    try:
                        code = proc.wait(timeout=self._PROGRAM_POLL)
                        break
                    except subprocess.TimeoutExpired:
                        if t.cancelled():
                            kill_tree(proc, job)
                            return {"cancelled": True, "code": proc.wait()}
                deadline = time.monotonic() + self._OUTPUT_DRAIN_S
                for reader in readers:
                    reader.join(max(0.0, deadline - time.monotonic()))
                return {"code": code}
            finally:
                if job is not None:
                    job.close()

        def done(res: dict) -> None:
            code = res.get("code")
            if res.get("cancelled"):
                self.log_info(_tr.message("log.start_program.stopped", label=name))
            elif code:
                self._log_queue.put(("STDERR", f"'{name}' exited with code {code}"))
                self._wake_pump()
            if on_exit is not None:
                on_exit(code)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=done, detached=True)

    def _stream_program_output(self, proc: subprocess.Popen) -> list:
        """Reader threads posting ``proc``'s output, line by line, to the log
        pane's queue - drained only by the UI thread."""
        def reader(stream, source):
            for line in stream:
                self._log_queue.put((source, line.rstrip("\n")))
                self._wake_pump()
            stream.close()

        readers = [
            threading.Thread(target=reader, args=(proc.stdout, "STDOUT"),
                             name="xefm-program-out", daemon=True),
            threading.Thread(target=reader, args=(proc.stderr, "STDERR"),
                             name="xefm-program-err", daemon=True),
        ]
        for t in readers:
            t.start()
        return readers

    def _watch_program(self, name: str, proc: subprocess.Popen,
                       on_exit=None) -> None:
        """Stream a launched program's output into the log pane without blocking
        the UI. Reader threads post complete lines to ``_log_queue`` — the same
        channel as captured stdout/stderr, drained only by the UI thread — and a
        waiter thread reports a nonzero exit code once the program has exited.

        The exit is the program's own, not the pipes closing: a launcher such
        as ``code`` may leave the editor it started holding them for as long
        as it runs. The report waits briefly for the output still in flight;
        anything later still reaches the log."""
        readers = self._stream_program_output(proc)

        def waiter():
            code = proc.wait()
            deadline = time.monotonic() + self._OUTPUT_DRAIN_S
            for t in readers:
                t.join(max(0.0, deadline - time.monotonic()))
            if code != 0:
                self._log_queue.put(("STDERR", f"'{name}' exited with code {code}"))
                self._wake_pump()
            if on_exit is not None:
                on_exit(code)  # queues itself onto the UI thread

        threading.Thread(target=waiter, name="xefm-program-wait",
                         daemon=True).start()

    def _jump_to_favorite(self, fav: favorites.FavoriteEntry) -> None:
        log = f"Jumped to {fav.name} ({fav.path})"
        target = Path(fav.path)
        if fav.is_file:
            self._jump_pane_to(self.active_pane(), target.parent, log=log,
                               select_name=target.name)
        else:
            self._jump_pane_to(self.active_pane(), target, log=log)

    def _select_by_name(self, pane: dict, name: str) -> None:
        """Land the cursor on the entry called ``name`` (after create/rename).

        Compared composed, because ``name`` came from a dialog field and the
        listing holds whatever the filesystem stored."""
        name = name_key.nfc(name)
        for i, entry in enumerate(pane["files"]):
            if name_key.nfc(entry.name) == name:
                pane["focused_index"] = i
                break

    def create_directory(self) -> None:
        """Prompt for a name and create a directory in the active pane — the
        canonical text-input dialog."""
        pane = self.active_pane()
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.create_directory.cannot_create_a_directory_inside_a_read"))
            return

        def validate(name: str) -> str | None:
            name = name.strip()
            if not name:
                return "Directory name cannot be empty"
            if (pane["path"] / name).exists():
                return f"'{name}' already exists"
            return None

        def accept(name: str) -> None:
            name = name.strip()
            try:
                (pane["path"] / name).mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                self.log_error(_tr.message("log.create_directory.failed_to_create_directory", name=name, exc=exc))
            else:
                self.log_info(_tr.message("log.create_directory.created_directory", name=name))
                # mkdir(parents=True) accepts "a/b"; the entry that appears in
                # this pane is the first component.
                top = _StdPath(name).parts[0]
                self._relist(pane, on_ready=lambda p: self._select_by_name(p, top))
            self.panel.render()

        show_input(self.panel, title=_tr.title("dlg.create_directory.title"), prompt=_tr.label("dlg.create_directory.prompt"),
                   on_accept=accept, validate=validate,
                   completer=FilepathCompleter(base_directory=str(pane["path"]),
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()

    def create_file(self) -> None:
        """Prompt for a name and create an empty file in the active pane."""
        pane = self.active_pane()
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.create_file.cannot_create_a_file_inside_a_read_only"))
            return

        def validate(name: str) -> str | None:
            name = name.strip()
            if not name:
                return "File name cannot be empty"
            if (pane["path"] / name).exists():
                return f"'{name}' already exists"
            return None

        def accept(name: str) -> None:
            name = name.strip()
            try:
                (pane["path"] / name).touch()
            except OSError as exc:
                self.log_error(_tr.message("log.create_file.failed_to_create_file", name=name, exc=exc))
            else:
                self.log_info(_tr.message("log.create_file.created_file", name=name))
                self._relist(pane, on_ready=lambda p: self._select_by_name(p, name))
            self.panel.render()

        show_input(self.panel, title=_tr.title("dlg.create_file.title"), prompt=_tr.label("dlg.create_file.prompt"),
                   on_accept=accept, validate=validate,
                   completer=FilepathCompleter(base_directory=str(pane["path"]),
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()

    def create_from_template(self) -> None:
        """Pick a template from ``~/.xefm/templates/``, name the copy, and
        write it into the active pane with its ``{{variables}}`` expanded
        (:mod:`xefm.templates`, discussion #917)."""
        pane = self.active_pane()
        if pane.get("virtual"):
            self.log_warning(_tr.message("log.create_from_template.a_search_results_pane_has_no_folder_to_c"))
            return
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.create_from_template.cannot_create_a_file_inside_a_read_only"))
            return
        folder = templates_mod.templates_dir(config_manager.config_dir)
        found = templates_mod.list_templates(folder)
        if not found:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.log_error(_tr.message("log.create_from_template.could_not_create", folder=folder, exc=exc))
            show_message_box(
                self.panel,
                _tr.message("dlg.create_from_template.message", folder=folder),
                title=_tr.title("dlg.create_from_template.title"), icon="info")
            self.panel.render()
            return
        show_filter_list(
            self.panel, found, title=_tr.title("dlg.create_from_template.title"),
            to_label=lambda t: t.display,
            on_accept=lambda t: self._name_from_template(pane, t),
            region=self._active_pane_region())
        self.panel.render()

    def _name_from_template(self, pane: dict, template) -> None:
        """The name prompt of :meth:`create_from_template`, seeded with the
        template's own name with its extension left unselected."""
        directory = pane["path"]
        initial = templates_mod.proposed_name(template)

        def validate(name: str) -> str | None:
            name = name.strip()
            if not name:
                return "Name cannot be empty"
            if "/" in name or "\\" in name:
                return "Name cannot contain a path separator"
            if (directory / name).exists():
                return f"'{name}' already exists"
            return None

        def accept(name: str) -> None:
            self._write_from_template(pane, directory, template, name.strip())

        show_input(self.panel, title=_tr.title("dlg.name_from_template.title"), prompt=_tr.label("dlg.name_from_template.prompt"),
                   text=initial, on_accept=accept, validate=validate,
                   select_range=_stem_selection(initial, template.is_dir),
                   region=self._active_pane_region())
        self.panel.render()

    def _write_from_template(self, pane: dict, directory, template,
                             name: str) -> None:
        """Expand and write on a worker: the destination may be remote, and a
        folder template may be many files. The clipboard is read here, before
        the worker starts, since a backend's clipboard belongs to the UI
        thread."""
        try:
            clipboard = self.panel.get_clipboard() or ""
        except Exception as exc:
            getLogger("Main").error(f"Could not read the clipboard: {exc}")
            clipboard = ""
        variables = templates_mod.make_variables(
            name=templates_mod.name_stem(name, template.is_dir),
            user=getattr(self.config, "TEMPLATE_VARIABLES", None),
            clipboard=clipboard)
        task = Task(f"Creating {name}", config=self.config,
                    kind="create_from_template", exclusive=False)
        dest = directory / name

        def run(t: Task) -> dict:
            try:
                problems = templates_mod.materialize(
                    template, dest, variables, checkpoint=t.checkpoint)
            except Cancelled:
                return {"cancelled": True}
            except Exception as exc:
                return {"error": exc}
            return {"problems": problems}

        def on_done(res: dict) -> None:
            error = res.get("error")
            if res.get("cancelled"):
                self.log_info(_tr.message("log.write_from_template.cancelled_creating_what_was_written_stay", name=name))
            elif error is not None:
                self.log_error(_tr.message("log.write_from_template.failed_to_create_from_template", name=name, error=error))
            else:
                for problem in res.get("problems", []):
                    self.log_warning(_tr.message("log.write_from_template.template", label=template.label, problem=problem))
                self.log_info(_tr.message("log.write_from_template.created_from_template", name=name, display=template.display))
            self._relist(pane, on_ready=lambda p: self._select_by_name(p, name))
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def rename(self) -> None:
        """Rename in the active pane. With more than one file selected this opens
        the batch-rename dialog; otherwise it prompts for the focused entry."""
        pane = self.active_pane()
        files = pane["files"]
        if not files:
            self.log_info(_tr.message("log.rename.no_file_to_rename"))
            return
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.rename.cannot_rename_inside_a_read_only_archive"))
            return
        selected = [f for f in files if str(f) in pane["selected_files"]]
        if len(selected) > 1:
            self.batch_rename(selected)
            return
        entry = files[pane["focused_index"]]
        # The name the pane shows, which is the composed one (xefm.name_key), so
        # the field seeds with what the user is looking at and an untouched name
        # compares equal below — no rename, no re-spelling. Editing it writes the
        # composed form back, as a batch rename does.
        original = name_key.nfc(entry.name)
        select_range = _stem_selection(original, entry.is_dir())

        def validate(name: str) -> str | None:
            name = name.strip()
            if not name:
                return "Name cannot be empty"
            if name == original:
                return None  # unchanged is allowed (a no-op on accept)
            if obstacle(entry, name):
                return f"'{name}' already exists"
            return None

        def accept(name: str) -> None:
            name = name.strip()
            if name == original:
                self.panel.render()
                return
            try:
                release_archives_under(entry)
                entry.rename(entry.parent / name)
            except OSError as exc:
                self.log_error(_tr.message("log.rename.failed_to_rename", original=original, exc=exc))
                if file_users.is_local(entry) and file_users.may_be_in_use(exc, entry):
                    self._log_file_users(entry)
            else:
                self.log_info(_tr.message("log.rename.renamed_to", original=original, name=name))
                self._relist(pane, on_ready=lambda p: self._select_by_name(p, name))
            self.panel.render()

        show_input(self.panel, title=_tr.title("dlg.rename.title"), prompt=_tr.label("dlg.rename.prompt"), text=original,
                   on_accept=accept, validate=validate, select_range=select_range,
                   completer=FilepathCompleter(base_directory=str(entry.parent),
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()

    def batch_rename(self, files: list) -> None:
        """Open the regex batch-rename dialog over the given selected files."""
        pane = self.active_pane()
        # The cursor entry, captured before the modal opens (it owns the keyboard
        # until it closes, so this is still the row the cursor is on then).
        entry = self._focused_entry()
        focused = str(entry) if entry is not None else None

        def done(success: int, errors: list[str], renamed: dict[str, str]) -> None:
            for err in errors:
                self.log_error(_tr.message("log.batch_rename.rename_failed", err=err))
            (self.log_warning if errors else self.log_info)(_tr.message("log.batch_rename.done_failed", count=success, failed=len(errors)) if errors
                          else _tr.message("log.batch_rename.done", count=success))
            pane["selected_files"].clear()
            # The focused file is usually one of the renamed ones, so the generic
            # "same file" anchor cannot find it — follow it to its new name, and
            # leave the rest to the anchor (#414).
            new_name = renamed.get(focused) if focused else None
            self._relist(pane, on_ready=(
                (lambda p: self._select_by_name(p, new_name)) if new_name else None))
            self.panel.render()

        show_batch_rename(self.panel, files, on_done=done)
        self.panel.render()

    #: An editor that hands control back faster than this, leaving the list
    #: untouched, is taken to have opened a window of its own and not to be
    #: done yet — so the user is asked to say when they are.
    _EDITOR_RETURNED_AT_ONCE = 1.0
    #: Changes listed by name in the rename confirmation; the rest are counted.
    _RENAME_PREVIEW_ROWS = 20

    def rename_in_editor(self) -> None:
        """Rename the selection — or the focused entry — by editing its names
        in ``TEXT_EDITOR`` (#581): the names go to a temp file one per line, and
        every line changed when the editor is done is a rename of the file that
        line stood for, confirmed before anything moves. Planning and applying
        live in :mod:`xefm.rename_in_editor`; this is the editor round trip."""
        pane = self.active_pane()
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.rename_in_editor.cannot_rename_inside_a_read_only_archive"))
            return
        files = [f for f in self._selected_or_focused(pane) if f.name != ".."]
        if not files:
            self.log_info(_tr.message("log.rename_in_editor.no_file_to_rename"))
            return
        try:
            text = names_text(files)
        except UnlistableName as exc:
            self.log_error(_tr.message("log.rename_in_editor.cannot_rename_in_the_editor", exc=exc))
            return
        argv = self._editor_argv()
        if not argv:
            self.log_warning(_tr.message("log.rename_in_editor.no_editor_configured_set_text_editor_in"))
            return
        fd, name = tempfile.mkstemp(prefix="xefm-rename-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        self._rename_edit_round(pane, files, name, argv, text)

    def _rename_edit_round(self, pane: dict, files: list, list_path: str,
                           argv: list, written: str) -> None:
        """One trip to the editor and back for :meth:`rename_in_editor`; the
        review that follows may send the user round again ("Edit Again")."""
        if self._editor_in_terminal_view():
            # The terminal tells us when the editor is done: review then, as
            # after a terminal-mode editor that blocked until it was.
            self._run_editor(argv + [list_path], "the name list",
                             on_done=lambda code: self._review_rename_list(
                                 pane, files, list_path, argv))
            return
        started = time.monotonic()
        if not self._run_editor(argv + [list_path], "the name list"):
            self._discard_rename_list(list_path, _tr.message("log.rename_list.cancelled"))
            return
        quick = time.monotonic() - started < self._EDITOR_RETURNED_AT_ONCE
        if self._read_rename_list(list_path) == written and (
                not self._editor_blocks() or quick):
            # The editor came straight back without the list changing: a
            # window of its own, still open — always so in desktop mode, where
            # it is detached. Wait for the user to say so.
            def answered(label: str) -> None:
                if _i18n.is_button(label, "dlg.rename_edit_round.button.apply"):
                    self._review_rename_list(pane, files, list_path, argv)
                else:
                    self._discard_rename_list(list_path, _tr.message("log.rename_list.cancelled"))

            show_message_box(
                self.panel,
                _tr.message("dlg.rename_edit_round.message", list_path=list_path),
                title=_tr.title("dlg.rename_edit_round.title"), icon="info",
                buttons=(_tr.button("dlg.rename_edit_round.button.apply"), _tr.button("dlg.rename_edit_round.button.cancel")), default=0, cancel=1,
                on_result=answered)
            self.panel.render()
            return
        self._review_rename_list(pane, files, list_path, argv)

    @staticmethod
    def _read_rename_list(list_path: str) -> str | None:
        try:
            with open(list_path, encoding="utf-8", newline="") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def _discard_rename_list(self, list_path: str, message: str, *,
                             failed: bool = False) -> None:
        try:
            os.unlink(list_path)
        except OSError:
            pass
        (self.log_warning if failed else self.log_info)(message)
        self.panel.render()

    def _review_rename_list(self, pane: dict, files: list, list_path: str,
                            argv: list) -> None:
        """Read the edited list back, refuse it with reasons or list what it
        would rename, and rename only on the user's say-so."""
        text = self._read_rename_list(list_path)
        if text is None:
            self._discard_rename_list(list_path, _tr.message("log.rename_list.not_utf8"), failed=True)
            return
        plan = parse_plan(files, text)

        def again_or_cancel(label: str) -> None:
            if _i18n.is_button(label, "dlg.review_rename_list.button.edit_again"):
                self._rename_edit_round(pane, files, list_path, argv,
                                        self._read_rename_list(list_path))
            elif _i18n.is_button(label, "dlg.review_rename_list.button.rename"):
                self._apply_rename_plan(pane, plan, list_path)
            else:
                self._discard_rename_list(list_path, _tr.message("log.rename_list.cancelled"))

        if not plan.ok:
            show_message_box(self.panel, "\n".join(plan.errors),
                             title=_tr.title("dlg.review_rename_list.title2"), icon="error",
                             buttons=(_tr.button("dlg.review_rename_list.button.edit_again"), _tr.button("dlg.review_rename_list.button.cancel")), default=0,
                             cancel=1, on_result=again_or_cancel)
            self.panel.render()
            return
        if not plan.renames:
            self._discard_rename_list(list_path, _tr.message("log.rename_list.no_change"))
            return
        rows = [f"{name_key.nfc(e.name)}  →  {new}"
                for e, new in plan.renames[:self._RENAME_PREVIEW_ROWS]]
        more = len(plan.renames) - len(rows)
        if more:
            rows.append(f"… and {more} more")
        show_message_box(self.panel, "\n".join(rows),
                         title=_tr.title("dlg.review_rename_list.title", count=len(plan.renames)),
                         icon="question",
                         buttons=(_tr.button("dlg.review_rename_list.button.rename"), _tr.button("dlg.review_rename_list.button.edit_again"), _tr.button("dlg.review_rename_list.button.cancel")), default=0,
                         cancel=2, on_result=again_or_cancel)
        self.panel.render()

    def _apply_rename_plan(self, pane: dict, plan, list_path: str) -> None:
        entry = self._focused_entry()
        focused = str(entry) if entry is not None else None

        def rename(src, dst) -> None:
            release_archives_under(src)
            src.rename(dst)

        renamed, errors = apply_plan(plan, rename)
        for err in errors:
            self.log_error(_tr.message("log.apply_rename_plan.rename_failed", err=err))
        self._discard_rename_list(
            list_path, _tr.message("log.rename_list.done_failed", count=len(renamed), failed=len(errors)) if errors
            else _tr.message("log.rename_list.done", count=len(renamed)), failed=bool(errors))
        pane["selected_files"].clear()
        new_name = renamed.get(focused) if focused else None
        self._relist(pane, on_ready=(
            (lambda p: self._select_by_name(p, new_name)) if new_name else None))
        self.panel.render()

    def _rename_for_api(self, files: list, names: list, on_complete) -> None:
        """``ctx.rename`` (#962): a rename table the caller wrote, checked the
        way an edited name list is (:func:`parse_plan`) and confirmed in the
        same review before anything moves. ``on_complete(renamed, errors)``
        gets :func:`apply_plan`'s answer, or ``None`` when the user declined.
        Raises ValueError for a table the review would refuse."""
        for f in files:
            if self._is_archive(f):
                raise ValueError(f"rename: {f} is inside an archive, which is read-only")
        plan = parse_plan(files, "\n".join(names) + "\n")
        if not plan.ok:
            raise ValueError("rename: " + "; ".join(plan.errors))
        if not plan.renames:
            self._call_later(lambda: on_complete({}, []))
            return

        def answered(label: str) -> None:
            if not _i18n.is_button(label, "dlg.rename_for_api.button.rename"):
                self.log_info(_tr.message("log.rename_for_api.rename_cancelled"))
                on_complete(None, [])
                self.panel.render()
                return

            def rename(src, dst) -> None:
                release_archives_under(src)
                src.rename(dst)

            renamed, errors = apply_plan(plan, rename)
            for err in errors:
                self.log_error(_tr.message("log.rename_for_api.rename_failed", err=err))
            (self.log_warning if errors else self.log_info)(_tr.message("log.rename.done_failed", count=len(renamed), failed=len(errors)) if errors
                          else _tr.message("log.rename.done", count=len(renamed)))
            folders = {str(e.parent) for e, _new in plan.renames}
            for pane in (self.pm.left_pane, self.pm.right_pane):
                if str(pane["path"]) in folders or pane.get("virtual"):
                    pane["selected_files"].clear()
                    self._relist(pane)
            on_complete(renamed, errors)
            self.panel.render()

        rows = [f"{name_key.nfc(e.name)}  →  {new}"
                for e, new in plan.renames[:self._RENAME_PREVIEW_ROWS]]
        more = len(plan.renames) - len(rows)
        if more:
            rows.append(f"… and {more} more")
        show_message_box(self.panel, "\n".join(rows),
                         title=_tr.title("dlg.rename_for_api.title", count=len(plan.renames)),
                         icon="question", buttons=(_tr.button("dlg.rename_for_api.button.rename"), _tr.button("dlg.rename_for_api.button.cancel")),
                         default=0, cancel=1, on_result=answered)
        self.panel.render()

    # --- picking in a pane (ctx.pane.pick, #962) ---------------------------------

    def _start_pick(self, pane_name: str, prompt: str | None, on_result) -> None:
        """Let the user select in the panes as usual until Enter (the active
        pane's selection, or the item under its cursor) or Esc (``None``);
        ``on_result`` gets the answer. Every other key does what it always
        does. A pick still open is cancelled first: one at a time."""
        self._cancel_pick()
        self._pick = (on_result,)
        if self.pm.active_pane != pane_name:
            self._activate_pane(pane_name)
        text = (prompt or "Select items").strip()
        self.log_info(_tr.message("log.start_pick.enter_to_finish_esc_to_cancel", text=text))
        self.panel.render()

    def _cancel_pick(self) -> None:
        pick = getattr(self, "_pick", None)
        if pick is not None:
            self._pick = None
            pick[0](None)

    def _pick_key(self, event) -> bool:
        """Enter or Esc while a pick is open: finish it. Whether the key was
        taken."""
        pick = getattr(self, "_pick", None)
        if pick is None or getattr(event, "key", None) not in (
                "enter", "escape", "confirm", "cancel"):
            return False
        if getattr(event, "modifiers", None):
            return False
        self._pick = None
        if event.key in ("escape", "cancel"):
            self.log_info(_tr.message("log.pick_key.pick_cancelled"))
            pick[0](None)
        else:
            from xefm.user_api import PaneApi
            pick[0](PaneApi(self, self.pm.active_pane).selected_or_focused())
        self.panel.render()
        return True

    def _ensure_archive_password(self, entry, on_ready) -> None:
        """Gate opening ``entry`` when it lives inside an encrypted archive.

        For a file inside a password-protected archive with no password yet known,
        prompt (masked), verify, remember it for the session, then run
        ``on_ready()``. Archives whose encryption XeFM cannot decrypt at all — a
        WinZip AES zip, or any encrypted 7z, since libarchive decrypts only zip —
        are refused with a message instead of a prompt no password could satisfy.
        Ordinary files, unencrypted archive entries, and archives whose password is
        already known run ``on_ready()`` at once.

        ``on_ready`` is responsible for its own redraw, since the prompt path
        reaches it from an asynchronous dialog callback."""
        from xefm.archive import (
            archive_password_state, get_member_archive_path, try_archive_password)
        state = archive_password_state(entry)
        if state == "ok":
            on_ready()
            return
        if state == "unsupported":
            self.log_warning(_tr.message("log.ensure_archive_password.cannot_open_its_encryption_is_not_suppor", name=entry.name))
            self.panel.render()
            return
        # state == "need": prompt for the password.
        archive = get_member_archive_path(entry)
        archive_name = archive.name if archive is not None else entry.name

        def accept(password: str) -> None:
            if not password:
                self.panel.render()
                return
            if try_archive_password(entry, password):
                on_ready()
            else:
                prompt(_tr.label("archive.wrong_password"))

        def prompt(error: str | None = None) -> None:
            show_input(
                self.panel, title=_tr.title("dlg.ensure_archive_password.title"),
                prompt=error or _tr.label("archive.password_for", name=archive_name), password=True,
                on_accept=accept, on_cancel=self.panel.render, select_all=False,
                region=self._active_pane_region())
            self.panel.render()

        prompt()

    def _open_viewer(self, entry, pane: dict | None = None) -> None:
        """Open ``entry`` in the matching built-in viewer and redraw.

        An image opens in the image viewer, handed the other images from ``pane``
        so its prev/next walks the list the user is looking at, in the order they
        see it (already sorted and filtered — see ``xefm.file_list_manager``). The
        list is snapshotted by the viewer, so a background refresh mutating the
        pane cannot shift the index underneath it. Everything else opens in the
        text viewer."""
        if is_image_file(entry):
            siblings = [f for f in (pane or {}).get("files", []) if is_image_file(f)]
            if entry not in siblings:  # a pane we were not given, or a stale list
                siblings = [entry]
            # Prev/next in the viewer drags the pane's cursor along, so the list
            # beneath tracks the tour and closing lands on the image last shown.
            on_navigate = None
            if pane is not None and len(siblings) > 1:
                on_navigate = lambda path: self._follow_viewer_cursor(pane, path)
            # Suspend the theme's post-effect while a picture is up: on a
            # CRT/Pip-Boy theme the effect is a full-view Core Image filter, so it
            # would tint the image and lay scanlines over it. Show the real
            # pixels instead; _restore_post_effect puts the effect back on close.
            # A no-op on themes without an effect and on terminals (set_post_effect
            # is a no-op there), so this never branches on the backend.
            theme = self.themes[self._theme_index][1]
            has_effect = (theme.extras.get("post_effect") is not None
                          or theme.extras.get("foreground") is not None)
            if has_effect:
                # The scene over the UI too: nothing crosses the picture.
                self.backend.set_post_effect(None)
                self.backend.set_foreground(None)
            show_image_viewer(self.panel, entry, siblings=siblings,
                              index=siblings.index(entry),
                              on_close=self._restore_post_effect if has_effect else None,
                              on_navigate=on_navigate)
        elif document_text.handles(entry):
            # A PDF or an Office file: read its text first, on a task, since a
            # document is parsed whole and may be large or remote (#575).
            self._open_document(entry)
            return
        else:
            show_text_viewer(self.panel, entry, state_manager=self.state_manager,
                             on_edit=lambda path, on_done=None: self._edit_entries([path], on_done=on_done))
        self.panel.render()

    def _open_document(self, entry) -> None:
        """Extract ``entry``'s text (:mod:`xefm.document_text`) on a task —
        the progress dialog shows, Esc stops it — then open the text viewer on
        it: raw mode its plain text, rich mode its structure."""
        task = Task(_tr.label("task.reading_name", name=entry.name), config=self.config, kind="document",
                    busy_label=_tr.label("task.reading"), exclusive=False)

        def run(t: Task) -> dict:
            extracted = document_text.extract(entry)
            return {"document": extracted, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            doc = res.get("document")
            if res.get("cancelled") or doc is None:
                self.log_info(_tr.message("log.open_document.not_opened", name=entry.name))
            else:
                if doc.problem:
                    key = keys_label_for_action("open_with_os")
                    hint = f" — {key} opens it in its application" if key else ""
                    self.log_warning(_tr.message("log.open_document.x", name=entry.name, problem=doc.problem, hint=hint))
                show_text_viewer(self.panel, entry, state_manager=self.state_manager,
                                 on_edit=lambda path, on_done=None: self._edit_entries([path], on_done=on_done),
                                 document=doc)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _restore_post_effect(self) -> None:
        """Re-apply the active theme's post-effect and its scene over the UI,
        and repaint — the close hook for the image viewer, which suspends both
        for a faithful picture."""
        self._apply_post_effect(self.themes[self._theme_index][1])
        self._apply_foreground(self.themes[self._theme_index][1])
        self.panel.render()

    @staticmethod
    def _follow_viewer_cursor(pane: dict, path) -> None:
        """The image viewer stepped to another file: land ``pane``'s cursor on
        it. Matched by full path — a virtual (search-results) pane lists hits
        from many directories, where names alone can collide. A file the pane no
        longer lists (a refresh happened under the viewer) is a no-op; the pane
        widget auto-scrolls to a moved cursor on the next draw."""
        for i, f in enumerate(pane["files"]):
            if str(f) == str(path):
                pane["focused_index"] = i
                return

    def view_file(self) -> None:
        """View the focused file (directories are skipped). See
        :meth:`_view_entries`; :meth:`view_files` is the same for the
        selection."""
        pane = self.active_pane()
        files = pane["files"]
        if not files:
            return
        self._view_entries([files[pane["focused_index"]]], pane)

    def view_files(self) -> None:
        """:meth:`view_file` for the selection, or the entry under the cursor
        when nothing is selected."""
        pane = self.active_pane()
        self._view_entries(self._selected_or_focused(pane), pane)

    def _view_entries(self, entries: list, pane: dict) -> None:
        """View ``entries``, each by its ``view`` rule.

        A rule naming an action runs it on the files it names; a command
        launches once per command with every file that shares it. Everything
        else goes to the built-in viewer: no rule, ``None`` (which selects it
        explicitly), a command that could not be run, and a remote or
        in-archive file, which an external viewer has no path for. The
        built-in viewer shows one file, so only the first of those opens and
        the rest are named in the log. A file inside a password-protected zip
        prompts for the password first."""
        files, dirs = [], []
        for entry in entries:
            try:
                is_dir = entry.is_dir()
            except Exception:
                is_dir = False
            (dirs if is_dir else files).append(entry)
        if dirs:
            self.log_warning(_tr.message("log.view.is_directory", name=dirs[0].name) if len(dirs) == 1
                          else _tr.message("log.view.skipped_directories", count=len(dirs)))
        actions: dict[str, list] = {}
        groups: dict[tuple, list] = {}
        builtin = []
        for entry in files:
            action = get_action_for_file(entry.name, "view")
            if action:
                actions.setdefault(action, []).append(entry)
                continue
            command = get_command_for_file(entry.name, "view")
            if command and (len(files) == 1 or self._is_local(entry)):
                argv, terminal = command
                groups.setdefault((tuple(argv), terminal), []).append(entry)
            else:
                builtin.append(entry)
        redraw = False
        for action, group in actions.items():
            redraw = self._run_action_on(pane, action, group) or redraw
        for (command, terminal), batch in groups.items():
            if self._launch_associated(batch, list(command), terminal):
                self.log_info(_tr.message("log.view_entries.viewing_with", files_label=self._files_label(batch), value=command[0]))
            else:
                builtin.extend(batch)
        if not builtin:
            if redraw:
                self.panel.render()
            return
        builtin.sort(key=files.index)
        first, rest = builtin[0], builtin[1:]
        if rest:
            self.log_info(_tr.message("log.view_entries.not_shown_the_built_in_viewer_shows_one", join=', '.join(e.name for e in rest)))
        self._ensure_archive_password(first, lambda: self._open_viewer(first, pane))

    def diff_files(self) -> None:
        """Compare exactly two selected files side by side. Files may be selected
        across both panes."""
        selected: list = []
        for name in ("left", "right"):
            pane = self.pane(name)
            for entry in pane["files"]:
                if str(entry) in pane["selected_files"]:
                    selected.append(entry)
        files = []
        for entry in selected:
            try:
                if not entry.is_dir():
                    files.append(entry)
            except Exception:
                pass
        if len(files) != 2:
            self.log_warning(_tr.message("log.diff_files.select_exactly_2_files_to_compare_select", count=len(files)))
            return
        self.open_diff(files[0], files[1])

    def open_diff(self, left, right, titles: tuple[str | None, str | None] = (None, None),
                  on_close=None) -> None:
        """Compare two files: side by side when both are text, byte for byte
        when either is binary. ``diff_files`` and ``ctx.diff`` (#824) both end
        here, so the two cannot drift. ``on_close`` is called once whichever of
        the two was shown has gone."""
        if looks_binary(left) or looks_binary(right):
            # A text diff of two placeholders answers nothing; say whether the
            # bytes match instead (#631).
            show_byte_comparison(self.panel, self.tasks, left, right,
                                 config=self.config, on_close=on_close)
            return
        show_diff_viewer(self.panel, left, right, titles=titles, on_close=on_close)
        self.panel.render()

    def diff_directories(self) -> None:
        """Recursively compare the two panes' current directories side by side."""
        left = self.pane("left")["path"]
        right = self.pane("right")["path"]
        show_directory_diff_viewer(self.panel, left, right,
                                   show_hidden=self.flm.show_hidden, config=self.config,
                                   monitor=self.file_monitor)
        self.panel.render()

    # --- file operations (copy / move / delete) ------------------------------

    def _selected_or_focused(self, pane: dict) -> list:
        """The operation targets: the explicitly selected entries, or — when the
        selection is empty — the single entry under the cursor. Returns Path
        objects (``selected_files`` stores string paths), preserving list order."""
        selected = [f for f in pane["files"] if str(f) in pane["selected_files"]]
        if selected:
            return selected
        entry = self._focused_entry()
        return [entry] if entry is not None else []

    def copy_names_to_clipboard(self) -> None:
        """Copy the active pane's selected file name(s) — or the cursor entry's
        name when nothing is selected — to the system clipboard, one per line.
        In terminal mode the copy rides OSC 52, so it reaches the user's own
        clipboard on terminals that honor it (and stays process-local on the
        ones that don't, e.g. Terminal.app); either way the copy succeeds.

        The name copied is the one the pane *shows*: on a virtual (search-results)
        pane that is the path relative to the search root — ``sub/dir/a.txt``,
        not a bare, location-less ``a.txt`` that says nothing about which of
        several hits it was (issue #433). Verbatim, though, not the NFC form the
        name column renders: a copied name gets pasted into a shell or an editor,
        where it has to address the file that is actually on disk (see
        :mod:`xefm.name_key`)."""
        virtual = self.active_pane().get("virtual")
        root = virtual["root"] if virtual else None
        self._copy_to_clipboard(lambda f: name_key.rel_name(f, root), "name")

    # --- the file clipboard (#577) ------------------------------------------------

    def clipboard_put(self, *, cut: bool) -> None:
        """Copy (or cut) the selection — or the cursor item — to the file
        clipboard. Nothing on disk changes: the files are copied or moved when
        they are pasted, wherever the user is standing then.

        With text selected in the log pane, the copy chord copies that text
        instead — the highlight is on screen, so the chord acts on what can
        be seen, as it did before the file clipboard existed."""
        if not cut and self.log.selection_text():
            self.copy_log_selection()
            return
        pane = self.active_pane()
        targets = self._selected_or_focused(pane)
        if not targets:
            self.log_info(_tr.message("log.clipboard.nothing_to_copy") if not cut else _tr.message("log.clipboard.nothing_to_cut"))
            return
        local = [str(t) for t in targets if self._is_local(t)]
        to_os = self.clipboard.put(targets, cut=cut, local_paths=local)
        n = len(targets)
        paste = self._keys_label("clipboard_paste")
        key = ("log.clipboard_put.cut" if cut else "log.clipboard_put.copied") + \
            ("_os" if to_os else "")
        self.log_info(_tr.message(key, count=n, paste=paste))
        # The four ids the key above is built from, named for the catalog check.
        _ids.message("log.clipboard_put.cut"), _ids.message("log.clipboard_put.cut_os")
        _ids.message("log.clipboard_put.copied"), _ids.message("log.clipboard_put.copied_os")
        self._clipboard_changed()

    #: Paths the clipboard dialog lists before "and N more".
    _CLIPBOARD_SHOW_MAX = 20

    def clipboard_clear(self) -> None:
        self.clipboard.clear()
        self.log_info(_tr.message("log.clipboard_clear.clipboard_cleared"))
        self._clipboard_changed()

    def clipboard_paste(self) -> None:
        """Paste the clipboard into the active pane's folder: copy what was
        copied, move what was cut, through the shared engine (confirmation
        and conflict dialog as for C / M). Files another application put on
        the system clipboard after XeFM's last copy are what is pasted then,
        and the log says so."""
        contents = self.clipboard.contents()
        if contents is None:
            self.log_info(_tr.message("log.clipboard_paste.the_clipboard_is_empty"))
            return
        pane = self.active_pane()
        if pane.get("virtual"):
            self.log_warning(_tr.message("log.clipboard_paste.cannot_paste_here_this_pane_is_a_list_of"))
            return
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.clipboard_paste.cannot_paste_here_this_is_a_read_only_ar"))
            return
        dest = pane["path"]
        sources = list(contents.paths)
        if contents.cut:
            # A cut pasted where it already is moves nothing.
            sources = [p for p in sources if str(p.parent) != str(dest)]
            if not sources:
                self.log_info(_tr.message("log.clipboard_paste.nothing_to_move_the_cut_items_are_alread"))
                return
        origin = (" " + _tr.label("log.paste.from_other_app")) if contents.from_other_app else ""
        kind = "move" if contents.cut else "copy"

        def on_complete(result: dict) -> None:
            self._relist(self.pm.left_pane)
            self._relist(self.pm.right_pane)
            failed = result.get("failed") or result.get("errors")
            (self.log_warning if failed else self.log_info)(
                format_op_summary(kind.capitalize(), result) + origin)
            self._report_op_failures(kind.capitalize(), result)
            if not result.get("cancelled"):
                if contents.from_other_app:
                    if contents.cut:
                        self.clipboard.take_os()
                else:
                    self.clipboard.consume()
            self._clipboard_changed()
            self._clipboard_ramp_hint()
            self.panel.render()

        op = self._fileops.move if contents.cut else self._fileops.copy
        op(self.panel, sources, dest, on_complete=on_complete, log=self.log_info)
        self.panel.render()

    _clipboard_ramp_shown = False

    def _clipboard_ramp_hint(self) -> None:
        """Once per session, after a paste: the two-pane way is one key. The
        clipboard is a ramp, not a destination (#342)."""
        if self._clipboard_ramp_shown:
            return
        self._clipboard_ramp_shown = True
        c, m = self._keys_label("copy_files"), self._keys_label("move_files")
        if c and m:
            self.log_info(_tr.message("log.clipboard_ramp_hint.tip_copy_or_move_the_selection_straight", c=c, m=m))

    def _clipboard_changed(self) -> None:
        """Re-mark the rows on the clipboard in both panes."""
        marks = self.clipboard.marks()
        for view in (self.left_view, self.right_view):
            view.clipboard_source = self.clipboard
            view.clipboard_marks = marks
            view.clipboard_cut = self.clipboard.cut
        self.status.invalidate()

    def _set_text_clipboard(self, text: str) -> None:
        """Put ``text`` on the clipboard. It is one clipboard: a text copy
        replaces the files XeFM was holding, here as on the OS clipboard —
        explicitly, so it holds where there is no OS bridge (Linux) too."""
        self.panel.set_clipboard(text)
        if self.clipboard.paths:
            self.clipboard.clear()
            self._clipboard_changed()

    def clipboard_show(self) -> None:
        """What the clipboard holds, with Paste Here and Clear — also what a
        click on the status bar's ``[COPY n]`` opens."""
        contents = self.clipboard.contents()
        if contents is None:
            self.log_info(_tr.message("log.clipboard_show.the_clipboard_is_empty"))
            self.panel.render()
            return
        where = _tr.label("dlg.clipboard_show.from_other_app") if contents.from_other_app else ""
        shown = [str(p) for p in contents.paths[:self._CLIPBOARD_SHOW_MAX]]
        more = len(contents.paths) - len(shown)
        lines = shown + ([f"… and {more} more"] if more else [])

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.clipboard_show.button.paste_here"):
                self.clipboard_paste()
            elif _i18n.is_button(label, "dlg.clipboard_show.button.clear"):
                self.clipboard_clear()
            self.panel.render()

        show_message_box(
            self.panel, "\n".join(lines),
            title=(_tr.title("dlg.clipboard_show.title_cut", count=len(contents.paths), where=where)
                   if contents.cut else
                   _tr.title("dlg.clipboard_show.title_copied", count=len(contents.paths),
                             where=where)),
            icon="info", buttons=(_tr.button("dlg.clipboard_show.button.paste_here"), _tr.button("dlg.clipboard_show.button.clear"), _tr.button("dlg.clipboard_show.button.close")),
            default=0, cancel=2, on_result=answered)
        self.panel.render()

    def _paste_preview(self, pane: dict) -> str:
        """The pane footer's "paste: 2 conflicts" — from the names the pane
        already lists, cached until the clipboard or the listing changes."""
        if pane.get("virtual"):
            return ""
        contents = self.clipboard.contents()
        if contents is None:
            return ""
        key = (id(pane["files"]), len(pane["files"]), str(pane["path"]),
               self.clipboard.version, contents.paths)
        cache = pane.get("_paste_preview")
        if cache is not None and cache[0] == key:
            return cache[1]
        n = clipboard_conflicts(contents, pane["path"], (f.name for f in pane["files"]))
        text = f"paste: {n} conflict{'' if n == 1 else 's'}" if n else ""
        pane["_paste_preview"] = (key, text)
        return text

    def copy_paths_to_clipboard(self) -> None:
        """Copy the active pane's selected full path(s) — or the cursor entry's
        path when nothing is selected — to the system clipboard, one per
        line."""
        self._copy_to_clipboard(lambda f: str(_real_entry(f) or f), "path")

    def open_list_from_clipboard(self) -> None:
        """Show the paths on the clipboard, one per line, as the active pane's
        listing — the inverse of ``copy_paths`` (#453).

        The list comes from anywhere that can put text on a clipboard: a
        search tool's "copy full paths", ``find … | pbcopy``, a column out of a
        spreadsheet, a list pasted in chat. Nothing is touched on disk — this
        changes what the pane *shows*, and ⌫ goes back to the directory. That is
        the line between this and a paste: "show me these files", not "put
        these files here".

        A relative line resolves against the directory the pane is showing,
        because the clipboard carries no anchor of its own."""
        lines = path_list.parse(self.panel.get_clipboard())
        if not lines:
            self.log_info(_tr.message("log.open_list_from_clipboard.the_clipboard_holds_no_paths_to_import"))
            return
        self.open_path_list(self.pm.active_pane, lines,
                            title=_tr.label("clipboard.list_title"))

    #: State key for the commands ``open_list_from_command`` has run, most
    #: recent first — the commonest next command is one already run.
    _LIST_COMMAND_STATE = "list_command.history"
    _LIST_COMMAND_HISTORY_MAX = 100

    def open_list_from_command(self) -> None:
        """Run a command and show the paths it prints, one per line, as the
        active pane's listing — Midnight Commander's *External panelize*
        (#453 ③).

        ``rg -l TODO``, ``git ls-files -m``, ``fd -e py``, ``es.exe <query>``:
        any tool that prints paths becomes a search XeFM can show, with no
        clipboard in between. The command runs through the shell in the
        pane's directory, with the same ``XEFM_*`` environment a ``PROGRAMS``
        entry gets, and relative lines resolve against that same directory.
        The dialog is a command field over the command history, most recent
        first (:mod:`xefm.history_input_dialog`): typing narrows the history,
        ↓ copies a command into the field to run or change, and Enter runs
        whatever the field holds — never a row the typing merely matched.
        Shift-Delete forgets a command while browsing."""
        pane = self.active_pane()
        _env, cwd = self._program_env(pane)
        if path_schemes.is_uri(cwd):
            self.log_warning(_tr.message("log.open_list_from_command.commands_run_in_a_local_directory_this_p", cwd=cwd))
            return

        def run(text: str) -> None:
            command = text.strip()
            if command:
                self._run_list_command(self.pm.active_pane, command)
            self.panel.render()

        show_history_input(
            self.panel, self._list_command_history(),
            title=_tr.title("dlg.open_list_from_command.title"), prompt=_tr.label("dlg.open_list_from_command.prompt"),
            accept_label=_tr.label("hint.open_list_from_command.run"), on_accept=run,
            on_remove=self._forget_list_command, on_cancel=self.panel.render,
            region=self._active_pane_region())
        self.panel.render()

    # --- the OS search index (#579) ----------------------------------------------

    _INDEX_STATE = "index_search.history"

    def index_search(self) -> None:
        """Search the index the OS keeps — Spotlight on macOS, Windows Search
        on Windows — under the active pane's folder (#579): the search dialog
        in its index mode (#609), results streaming in as the query is typed,
        Enter feeding them to the pane. The query is the engine's own language
        — Spotlight reads it as its search field does (words, ``kind:pdf``,
        metadata predicates); Windows Search matches words against names and
        contents, or takes ``where …`` as raw SQL — and the filter chips need
        none of it."""
        why = self._index_scope(self.active_pane())
        if why:
            self.log_warning(why)
            self.panel.render()
            return
        self._open_search("index")

    def _query_history(self, key: str) -> list:
        """The queries stored under state ``key``, most recent first. Not
        ``_history``: that is the directory history list, set per instance,
        which shadowed this method and broke the index search (#607)."""
        history = self.state_manager.get_state(key, [])
        return [c for c in history if isinstance(c, str)] if isinstance(history, list) else []

    def _record_history(self, key: str, entry: str) -> None:
        history = [c for c in self._query_history(key) if c != entry]
        history.insert(0, entry)
        self.state_manager.set_state(key, history[:self._LIST_COMMAND_HISTORY_MAX])

    def _forget_history(self, key: str, entry: str) -> bool:
        history = self._query_history(key)
        if entry not in history:
            return False
        history.remove(entry)
        self.state_manager.set_state(key, history)
        return True

    def _run_index_search(self, pane_name: str, query: str, scope: str, *,
                          title: str | None = None, run_search=None) -> None:
        """Query the OS index on a task — the progress dialog counts matches,
        Esc stops it — and open what it found as ``pane_name``'s list."""
        engine = os_index.engine() or _tr.label("search_dialog.index_engine")
        title = title or f"{engine}: {query}"
        task = Task(title, config=self.config, kind="index_search", busy_label=_tr.label("task.busy.searching"),
                    exclusive=False)
        search = run_search or (lambda t: os_index.search(
            query, scope, cancelled=t.cancelled,
            on_count=lambda n: setattr(t, "counted", n)))

        def run(t: Task) -> dict:
            return {"result": search(t), "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            result = res.get("result")
            if res.get("cancelled") or result is None or result.cancelled:
                self.log_info(_tr.message("log.run_index_search.stopped", title=title))
            elif result.error:
                self.log_error(_tr.message("log.run_index_search.x", title=title, error=result.error))
            elif not result.paths:
                self.log_info(_tr.message("log.run_index_search.nothing_found", title=title))
            else:
                self.open_path_list(pane_name, result.paths, title=title, base=scope)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _open_saved_search(self, pane: dict, entry) -> None:
        """``Enter`` on a Finder saved search (a Smart Folder's
        ``.savedSearch``): run its query in its scopes and show the matches as
        a list, titled with its name."""
        try:
            query, scopes = os_index.read_saved_search(entry.read_bytes())
        except (OSError, ValueError) as e:
            self.log_error(_tr.message("log.open_saved_search.x", name=entry.name, e=e))
            return
        self._run_index_search(
            self._pane_name_of(pane), query, str(pane["path"]), title=entry.stem,
            run_search=lambda t: os_index.search_saved(
                query, scopes, cancelled=t.cancelled,
                on_count=lambda n: setattr(t, "counted", n)))

    def _list_command_history(self) -> list:
        """The commands run so far, most recent first."""
        history = self.state_manager.get_state(self._LIST_COMMAND_STATE, [])
        return [c for c in history if isinstance(c, str)] \
            if isinstance(history, list) else []

    def _record_list_command(self, command: str) -> None:
        """Put ``command`` at the head of the history, once."""
        history = [c for c in self._list_command_history() if c != command]
        history.insert(0, command)
        self.state_manager.set_state(self._LIST_COMMAND_STATE,
                                     history[:self._LIST_COMMAND_HISTORY_MAX])

    def _forget_list_command(self, command: str) -> bool:
        """Drop ``command`` from the history (the picker's remove key)."""
        history = self._list_command_history()
        if command not in history:
            return False
        history.remove(command)
        self.state_manager.set_state(self._LIST_COMMAND_STATE, history)
        return True

    def _run_list_command(self, pane_name: str, command: str) -> None:
        """Run ``command`` for :meth:`open_list_from_command` on a task, with
        the progress dialog counting the lines it prints and Esc stopping it —
        the whole process tree, not only the shell — then hand its output to
        :meth:`open_path_list`.

        The command runs once. A refresh after a file operation drops the rows
        that are gone, as for any list; it does not run the command again,
        which after every delete would be slow and would reorder the rows
        under the cursor."""
        pane = self.pane(pane_name)
        env, cwd = self._program_env(pane)
        self._record_list_command(command)
        task = Task(command, config=self.config, kind="list_command",
                    busy_label=_tr.label("task.running"), exclusive=False)

        def run(t: Task) -> dict:
            output = command_list.run(
                command, cwd=cwd, env=env, cancelled=t.cancelled,
                on_count=lambda n: setattr(t, "counted", n))
            return {"output": output, "cancelled": output.cancelled}

        def on_done(res: dict) -> None:
            output = res.get("output")
            if output is None or output.cancelled:
                self.log_info(_tr.message("log.run_list_command.cancelled", command=command))
            elif output.code is None:
                self.log_error(_tr.message("log.run_list_command.could_not_run", command=command, error=output.error))
            else:
                self._open_command_output(pane_name, command, cwd, output)
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _open_command_output(self, pane_name: str, command: str, cwd: str,
                             output) -> None:
        """Show what ``command`` printed, or say why there is nothing to show.

        A nonzero exit is not by itself a failure: ``grep`` and ``rg`` exit 1
        for "no match", and a ``find`` that met one unreadable directory exits
        1 having printed everything else. So paths that arrived are shown
        whatever the code, and the code is only reported when nothing did —
        together with the command's last words on stderr, which is where it
        says why."""
        for line in output.stderr_tail:
            self._log_queue.put(("STDERR", line))
        self._wake_pump()
        lines = path_list.parse(output.stdout)
        if not lines:
            code = f" (exit code {output.code})" if output.code else ""
            self.log_info(_tr.message("log.open_command_output.printed_no_paths", command=command, code=code))
            return
        self.open_path_list(pane_name, lines, title=command, base=cwd)

    def open_path_list(self, pane_name: str, paths, *, title: str,
                       base=None) -> None:
        """Open ``paths`` in pane ``pane_name`` as a virtual listing headed
        ``title`` — the one door every file-list source comes through: the
        clipboard import, and ``PaneApi.open_list`` for a config's own.

        ``paths`` are strings or ``Path`` objects. A relative one resolves
        against ``base`` (the pane's directory when not given); absolute paths
        and URIs stand as they are, so one list can span drives, hosts and
        schemes. Which of them exist is found on a worker thread, and the pane
        changes only once that answer lands — to the ones that do, or not at
        all if none do. The status line says how many were left out, and how
        many were resolved relatively, since a relative path resolved against
        the wrong directory finds a real file that is not the one meant."""
        pane = self.pane(pane_name)
        if base is None:
            base = pane["path"]
        lines = [str(p) for p in paths]
        self._open_list(pane_name, title=title,
                        load=lambda: path_list.resolve(lines, base),
                        relative_to=str(base))

    def _open_list(self, pane_name: str, *, title: str, load,
                   relative_to: str) -> None:
        """Open the set ``load()`` resolves as pane ``pane_name``'s listing,
        headed ``title``, and report it — the tail every file-list source
        shares. ``load`` runs on the worker (:meth:`_list_virtual`), so a source
        may do its reading there. ``relative_to`` names what relative lines
        were resolved against, for the report."""
        pane = self.pane(pane_name)
        # The row go_parent lands back on, by name in pane["path"]'s listing:
        # the one the list was opened from, or — opened over another list —
        # wherever that one would have returned.
        previous = pane.get("virtual")
        if previous:
            return_to = previous.get("return_to")
        else:
            files = pane["files"]
            return_to = files[pane["focused_index"]].name if files else None
        virtual = {"kind": "list", "title": title, "root": None,
                   "results": [], "meta": {}, "return_to": return_to}
        report = {}

        def details() -> str:
            parts = []
            if report.get("missing"):
                parts.append(f'{report["missing"]} not found')
            if report.get("unreachable"):
                parts.append(f'{report["unreachable"]} unreachable')
            if report.get("relative"):
                parts.append(f'{report["relative"]} resolved relative to '
                             f'{relative_to}')
            parts.extend(f"could not read {p}" for p in report.get("problems", ()))
            return f" ({', '.join(parts)})" if parts else ""

        def counted(result: dict) -> None:
            report.update({k: result.get(k) for k in
                           ("missing", "unreachable", "relative", "problems",
                            "total")})

        def landed(p: dict) -> None:
            n = len(virtual["results"])
            self.log_info(_tr.message("log.list.items_one" if n == 1 else "log.list.items_many", title=title, count=n, details=details(), hint=self._virtual_keys_hint()))

        def empty(result: dict) -> None:
            counted(result)
            total = report.get("total") or 0
            if not total:
                self.log_info(_tr.message("log.empty.no_paths_to_show", title=title, details=details()))
                return
            self.log_info(_tr.message("log.list.none_shown_one" if total == 1 else "log.list.none_shown_many", title=title, count=total, details=details()))

        self.log_info(_tr.message("log.open_list.reading", title=title))
        self._list_virtual(pane, virtual, on_ready=landed, on_empty=empty,
                           on_result=counted, load=load)
        self.panel.render()

    def open_list_from_file(self) -> None:
        """Open the list file under the cursor — or every selected one, as one
        list — as the active pane's listing: one path per line (#453 ②).

        A relative line resolves against the directory its own list file is
        in, the convention of M3U playlists and ``.gitignore``: a list kept
        beside the files it names keeps working wherever the folder goes, and
        reads the same from whichever pane it is opened. The file is read on
        the listing worker, so a list on a remote host does not hold the UI.
        Directories among the selection are skipped."""
        pane = self.active_pane()
        info = pane.get("file_info") or {}
        files = [f for f in self._selected_or_focused(pane)
                 if not (info.get(str(f)) or {}).get("is_dir")]
        if not files:
            self.log_warning(_tr.message("log.open_list_from_file.open_list_from_file_put_the_cursor_on_a"))
            return
        self._open_list_files(self.pm.active_pane, files)

    def _open_list_files(self, pane_name: str, files) -> None:
        """Open the list files ``files`` as one list in pane ``pane_name`` —
        behind both Open List from File and an ``'enter': 'list'`` rule."""
        title = files[0].name if len(files) == 1 else \
            f"{files[0].name} +{len(files) - 1}"
        relative_to = (str(files[0].parent) if len(files) == 1
                       else "each list's folder")
        self._open_list(pane_name, title=title,
                        load=lambda: path_list.read_lists(files),
                        relative_to=relative_to)

    def flat_view(self) -> None:
        """Show every file below the active pane's directory as one flat list —
        flat view (#547) — or, on a pane already showing one, go back.

        Everything that works on a list works here: sort by size to find what
        takes the space, by date to see what changed across the tree, filter by
        ``*.jpg`` and copy the matches into one folder. Rows are named relative
        to the directory, as search results are.

        With a selection, only that is flattened: each selected directory's
        files, and each selected file as itself — the narrower view, without a
        second key. Files only: a directory has no row of its own, since every
        file below it is already there.

        The walk is :func:`xefm.tree_walk.walk`, on a task with the progress
        dialog counting what it found and Esc stopping it, so a large or remote
        tree never holds the window. Hidden entries follow the pane: what it
        does not show is neither listed nor descended. Symbolic links to
        directories are not descended, so a link back up the tree cannot make
        the walk endless. The list is a snapshot — leave it and come back to
        see what has changed since."""
        pane = self.active_pane()
        virtual = pane.get("virtual")
        if virtual and virtual.get("kind") == "flat":
            self._go_parent(pane)
            return
        if virtual:
            self.log_info(_tr.message("log.flat_view.flat_view_lists_a_directory_s_files_this"))
            return
        info = pane.get("file_info") or {}
        selected = [f for f in pane["files"] if str(f) in pane["selected_files"]]
        roots = [f for f in selected if (info.get(str(f)) or {}).get("is_dir")]
        picked = [f for f in selected if f not in roots]
        if not selected:
            roots = [pane["path"]]
        self._run_flat_walk(self.pm.active_pane, roots, picked)

    def _run_flat_walk(self, pane_name: str, roots: list, picked: list) -> None:
        """Walk ``roots`` for :meth:`flat_view` on a task and open what it
        finds, together with the files ``picked`` from the selection, as pane
        ``pane_name``'s flat list. Esc stops the walk and leaves the pane as
        it was: a part of a tree, in whatever order the storage answered,
        would look complete and not be."""
        pane = self.pane(pane_name)
        root = pane["path"]
        show_hidden = self.flm.show_hidden
        # The selected files' records from the listing the pane already has —
        # copied without the compared name, which was made for a directory pane
        # and is recomputed relative to the listing's root.
        records = {str(p): a for p, a in (pane.get("_listing_entries") or ())}
        picked_entries = [(f, {k: v for k, v in records[str(f)].items()
                               if k != "cmp_name"})
                          for f in picked if str(f) in records]
        task = Task(_tr.label("task.flat_view", root=root), config=self.config,
                    kind="flat_view", busy_label=_tr.label("task.reading"), exclusive=False)

        def run(t: Task) -> dict:
            flag = types.SimpleNamespace(is_set=t.cancelled)
            found = list(picked_entries)
            for r in roots:
                for entry, attrs in _flat_files(r, flag, show_hidden):
                    found.append((entry, attrs))
                    t.counted = len(found)
            return {"entries": found, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            if res.get("cancelled") or "entries" not in res:
                self.log_info(_tr.message("log.run_flat_walk.flat_view_cancelled"))
            else:
                self._open_flat(pane_name, root, res["entries"])
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _open_flat(self, pane_name: str, root, entries: list) -> None:
        """Install ``entries`` — the walk's ``(Path, attrs)`` — as pane
        ``pane_name``'s flat list, named relative to ``root``. Go to parent,
        or the flat view key again, lands back on the row the cursor was on."""
        pane = self.pane(pane_name)
        if not entries:
            self.log_info(_tr.message("log.open_flat.flat_view_no_files_below", root=root))
            return
        files = pane["files"]
        idx = pane["focused_index"]
        return_to = files[idx].name if files and 0 <= idx < len(files) else None
        virtual = {"kind": "flat", "title": "Flat view", "root": root,
                   "results": [p for p, _ in entries], "meta": {},
                   "return_to": return_to}

        def landed(p: dict) -> None:
            n = len(virtual["results"])
            self.log_info(_tr.message("log.flat_view.files_one" if n == 1 else "log.flat_view.files_many", count=n, root=root, key=self._keys_label('flat_view'), back=self._keys_label('go_parent')))

        self._list_virtual(pane, virtual, on_ready=landed, entries=entries)
        self.panel.render()

    def _copy_to_clipboard(self, render, label: str) -> None:
        """Shared body of the clipboard-copy actions: gather the selection (or
        cursor entry), join ``render(entry)`` for each with newlines, push it to
        the clipboard, and report the count. ``label`` names the unit for the log
        message ("name" / "path")."""
        targets = self._selected_or_focused(self.active_pane())
        if not targets:
            self.log_info(_tr.message("log.clipboard.no_names") if label == "name" else _tr.message("log.clipboard.no_paths"))
            return
        text = "\n".join(render(f) for f in targets)
        self._set_text_clipboard(text)
        count = len(targets)
        if label == "name":
            self.log_info(_tr.message("log.clipboard.copied_names_one" if count == 1 else "log.clipboard.copied_names_many", count=count))
        else:
            self.log_info(_tr.message("log.clipboard.copied_paths_one" if count == 1 else "log.clipboard.copied_paths_many", count=count))

    def copy_log_selection(self) -> None:
        """Copy the log pane's selected text — dragged out with the mouse — to
        the clipboard, then drop the highlight.

        Focus-independent, like every other action that reaches into the log
        (``scroll_log_up`` and friends drive the pane from the file list): the
        highlight is on screen, so the chord acts on what the user can see
        rather than on wherever focus happens to sit. A no-op when nothing is
        selected, which is what keeps the chord from meaning anything at all in
        the common case."""
        text = self.log.selection_text()
        if not text:
            return
        self._set_text_clipboard(text)
        self.log.clear_selection()

    def copy_log_all(self) -> None:
        """Copy the whole log — every line still in the pane's buffer, not only
        the ones on screen — to the clipboard (issue #360).

        Selecting log text is mouse-only, so this is the one a keyboard user can
        reach, and it is what "paste your log into the issue" actually wants."""
        lines = [text for text, _style in self.log.lines]
        if not lines:
            self.log_info(_tr.message("log.copy_log_all.log_is_empty"))
            return
        self._set_text_clipboard("\n".join(lines))
        count = len(lines)
        self.log_info(_tr.message("log.clipboard.copied_log_lines_one" if count == 1 else "log.clipboard.copied_log_lines_many", count=count))

    def copy_files(self) -> bool:
        """Copy the active pane's selection (or cursor entry) into the other
        pane's directory (the 'C' key).
        Returns True when a guard bailed out synchronously (see ``_transfer``)."""
        return self._transfer("copy")

    def move_files(self) -> bool:
        """Move the active pane's selection (or cursor entry) into the other
        pane's directory (the 'M' key, when a selection exists).
        Returns True when a guard bailed out synchronously (see ``_transfer``)."""
        return self._transfer("move")

    def copy_files_to(self) -> bool:
        """Copy the active pane's selection (or cursor entry) into a directory
        typed in a prompt (the 'Shift-C' key) — cfiler's CopyInput.
        Returns True when a guard bailed out synchronously (see ``_transfer``)."""
        return self._transfer_to_path("copy")

    def move_files_to(self) -> bool:
        """Move the active pane's selection (or cursor entry) into a directory
        typed in a prompt (the 'Shift-M' key) — cfiler's MoveInput.
        Returns True when a guard bailed out synchronously (see ``_transfer``)."""
        return self._transfer_to_path("move")

    def duplicate_files(self) -> bool:
        """Duplicate the active pane's selection (or cursor entry) in place — a
        Finder-style copy into the same directory, auto-renamed with the shared
        ` (N)` scheme. Reachable from the menu bar and context menu (no default
        key). Returns True when a guard bailed out synchronously (see
        ``_transfer`` for why the caller then needs to redraw), False once the
        operation is handed off to the shared engine."""
        pane = self.active_pane()
        if pane.get("virtual"):
            # A search-results feed spans many directories — there is no single
            # directory to duplicate into. Reveal a real directory first.
            self.log_warning(_tr.message("log.duplicate_files.cannot_duplicate_this_pane_is_a_search_r"))
            return True
        if self._is_archive(pane["path"]):
            self.log_warning(_tr.message("log.duplicate_files.cannot_duplicate_inside_a_read_only_arch"))
            return True
        targets = self._selected_or_focused(pane)
        if not targets:
            self.log_info(_tr.message("log.duplicate_files.no_file_to_duplicate"))
            return True
        return self._run_duplicate(pane, targets)

    def _run_duplicate(self, pane: dict, targets: list) -> bool:
        """Hand a duplicate off to the shared engine, refreshing ``pane`` and
        landing the cursor on the new copy on completion. Callers must have
        already validated the pane (real directory, writable). Always returns
        False — the confirm dialog then drives its own redraws."""
        def on_complete(result: dict) -> None:
            pane["selected_files"].clear()
            created = result.get("created") or []
            on_ready = (lambda p: self._select_by_name(p, created[0])) if created else None
            self._relist(pane, on_ready=on_ready)
            self._relist_others_showing({str(pane["path"])}, besides=pane)
            self._log_op_summary("Duplicate", result)
            self._report_op_failures("Duplicate", result)
            self.panel.render()

        self._fileops.duplicate(self.panel, targets, pane["path"],
                                on_complete=on_complete, log=self.log_info)
        return False

    def _relist_others_showing(self, dirs: set, besides: dict | None) -> None:
        """Re-list every pane but ``besides`` that shows one of ``dirs`` (as
        strings) — the completion rule every file operation shares. An
        operation silences the watchers of the directories it changes and drops
        their events (#243), so the other pane, when it is on one of them, is
        brought up to date only here.

        A virtual pane (search results, an imported list, a flat view) is never
        re-listed from here: it is a snapshot, updated by what is done *in* it
        and by Reread, not by an operation in the other pane."""
        for pane in (self.pm.left_pane, self.pm.right_pane):
            if (pane is not besides and not pane.get("virtual")
                    and str(pane["path"]) in dirs):
                self._relist(pane)

    #: The error dialog's title per operation (#882): the verb is English in
    #: the code that runs the operation, so it picks an ID here.
    _OP_ERROR_TITLES = {
        "Copy": _ids.title("dlg.op_errors.copy"),
        "Move": _ids.title("dlg.op_errors.move"),
        "Duplicate": _ids.title("dlg.op_errors.duplicate"),
        "Trash": _ids.title("dlg.op_errors.trash"),
        "Delete": _ids.title("dlg.op_errors.delete"),
    }

    def _op_errors_title(self, verb: str) -> str:
        ident = self._OP_ERROR_TITLES.get(verb)
        return _tr.title(ident) if ident else _tr.title("dlg.op_errors.other", verb=verb)

    def _report_op_failures(self, verb: str, result: dict, z: int = 70, *,
                            retry: bool = True) -> None:
        """Pop a message box naming the items that failed (and why), so a failure
        buried in a long run of per-file log lines isn't missed.

        A file another program holds open says which program (#916), and the
        box then offers **Retry**: the same operation again on what failed
        that way, once the user has closed it. ``retry=False`` leaves the
        button out — for a caller whose completion must run only once (the
        ``ctx`` operations)."""
        for name, users in (result.get("holders") or {}).items():
            self.log_info(_tr.message("log.report_op_failures.is_in_use_by", name=name, describe=file_users.describe(users)))
        again = result.get("retry") if retry else None
        if not callable(again):
            again = None
        body = format_op_errors(verb, result, retry=again is not None)
        if body is None:
            return
        if again is None:
            show_message_box(self.panel, body, title=self._op_errors_title(verb),
                             icon="warning", buttons=(_tr.button("dlg.report_op_failures.button.ok"),), markdown=True, z=z)
            return

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.report_op_failures.button.retry"):
                again()
            self.panel.render()

        show_message_box(self.panel, body, title=self._op_errors_title(verb),
                         icon="warning", buttons=(_tr.button("dlg.report_op_failures.button.retry"), _tr.button("dlg.report_op_failures.button.ok")), default=0,
                         cancel=1, on_result=answered, markdown=True, z=z)

    def _transfer(self, kind: str) -> bool:
        """Resolve the copy/move targets and destination from the panes, apply the
        pane-specific guards, then hand the run off to the shared
        :class:`~xefm.file_operations.FileOperationService` (which owns the confirm
        dialog, conflict prompt, and threaded progress). ``on_complete`` refreshes
        the panes and logs the summary.

        Returns True when a guard bailed out synchronously — the caller (``dispatch``)
        must then redraw so the just-logged reason is shown at once rather than on
        the next stray event. Returns False once the operation is handed off: the
        confirm dialog then drives its own redraws."""
        verb = "Copy" if kind == "copy" else "Move"
        src_pane = self.active_pane()
        dst_pane = self.pm.get_inactive_pane()
        if dst_pane.get("virtual"):
            # The other pane is a search-results feed, not a directory — there is
            # nowhere to write. Reveal a real destination first (the pane-sync
            # actions).
            self.log_warning(_tr.message("log.transfer.other_is_results", verb=_shown_verb(kind.capitalize())))
            return True
        if self._is_archive(dst_pane["path"]):
            # Browsed archives are read-only — copy/move out, never in.
            self.log_warning(_tr.message("log.transfer.other_is_archive", verb=_shown_verb(kind.capitalize())))
            return True
        if kind == "move" and self._is_archive(src_pane["path"]):
            # Move = copy + delete source; the archive source can't be deleted.
            self.log_warning(_tr.message("log.transfer.cannot_move_out_of_an_archive_use_copy_i"))
            return True
        targets = self._selected_or_focused(src_pane)
        if not targets:
            self.log_info(_tr.message("log.transfer.no_file", verb=_shown_verb(kind.capitalize())))
            return True
        return self._run_transfer(kind, src_pane, targets, dst_pane["path"])

    def _run_transfer(self, kind: str, src_pane: dict, targets: list, dest_dir) -> bool:
        """Copy or move ``targets`` from ``src_pane`` into ``dest_dir`` — the other
        pane's directory for C / M, a typed one for Shift-C / Shift-M. Callers
        have already cleared the destination as a writable directory. On
        completion, every pane showing ``dest_dir`` is re-listed, and on a move
        the source pane and every pane showing a source directory too
        (:meth:`_relist_others_showing`). Same return contract as
        ``_transfer``."""
        verb = "Copy" if kind == "copy" else "Move"
        # A virtual source spans many directories, so the single "same directory"
        # guard doesn't apply — the per-target dest-exists check below still holds.
        if not src_pane.get("virtual") and str(dest_dir) == str(src_pane["path"]):
            if kind == "copy":
                # Copying into the source's own directory is a duplicate: auto-rename
                # with ` (N)` instead of erroring (the dest/archive guards above have
                # already cleared this directory as writable).
                return self._run_duplicate(src_pane, targets)
            self.log_warning(_tr.message("log.run_transfer.same_dir", verb=_shown_verb(kind.capitalize())))
            return True

        def on_complete(result: dict) -> None:
            changed = {str(dest_dir)}
            if kind == "move":
                # The source directories lost entries too: the other pane may
                # show one of them when the destination was typed (Shift-M).
                changed |= {str(t.parent) for t in targets}
                self._relist(src_pane)
            self._relist_others_showing(changed, besides=src_pane if kind == "move" else None)
            src_pane["selected_files"].clear()
            self._log_op_summary(verb, result)
            self._report_op_failures(verb, result)
            self.panel.render()

        op = self._fileops.copy if kind == "copy" else self._fileops.move
        op(self.panel, targets, dest_dir, on_complete=on_complete, log=self.log_info)
        return False

    def _transfer_for_api(self, kind: str, targets: list, dest_dir,
                          on_complete: "Callable[[dict], None]",
                          on_declined: "Callable[[], None]") -> None:
        """``ctx.copy`` / ``ctx.move`` (#716): the same operation C / M start —
        confirmation, conflict dialog, job queue, progress — on targets and a
        destination the caller chose, then the same completion: every pane
        showing the destination or a moved item's directory is re-listed, the
        summary logged and failures reported. ``on_complete(result)`` follows
        with the service's result; ``on_declined()`` instead when the user
        cancels at the confirmation. The caller has already checked the
        arguments."""
        verb = "Copy" if kind == "copy" else "Move"

        def done(result: dict) -> None:
            changed = {str(dest_dir)}
            if kind == "move":
                changed |= {str(t.parent) for t in targets}
            self._relist_others_showing(changed, besides=None)
            self._log_op_summary(verb, result)
            self._report_op_failures(verb, result, retry=False)
            on_complete(result)
            self.panel.render()

        op = self._fileops.copy if kind == "copy" else self._fileops.move
        op(self.panel, targets, dest_dir, on_complete=done, log=self.log_info,
           on_declined=on_declined)

    def _transfer_to_path(self, kind: str) -> bool:
        """Prompt for a destination directory, then copy / move the active pane's
        targets there (#528). The prompt is Jump to Path's: prefilled with the
        other pane's directory, TAB-completing directories, and resolving a
        relative path — ``.`` included — against the *active* pane, so ``.``
        means "here" and ``..`` its parent. Same return contract as
        ``_transfer``; the source-side guards are its, the destination ones run
        as the prompt's validation."""
        verb = "Copy" if kind == "copy" else "Move"
        src_pane = self.active_pane()
        if kind == "move" and self._is_archive(src_pane["path"]):
            self.log_warning(_tr.message("log.transfer_to_path.cannot_move_out_of_an_archive_use_copy_i"))
            return True
        targets = self._selected_or_focused(src_pane)
        if not targets:
            self.log_info(_tr.message("log.transfer.no_file", verb=_shown_verb(kind.capitalize())))
            return True
        current = str(src_pane["path"])

        def resolve(text: str) -> Path:
            return self._resolve_jump_target(text, current)

        def validate(text: str) -> str | None:
            if not text.strip():
                return "Path cannot be empty"
            target = resolve(text)
            if self._is_archive(target):
                return f"Cannot {kind} into a read-only archive"
            try:
                is_dir = target.is_dir()
            except Exception as exc:
                # A hand-written PATH_SCHEMES backend can raise anything; left
                # unguarded it escapes the dialog's key handler (see jump_to_path).
                report_user_failure(f"{verb} to {text!r}", exc)
                return f"{exc.__class__.__name__}: {exc}"
            if not is_dir:
                return f"Not a directory: {target}"
            return None

        def accept(text: str) -> None:
            self._run_transfer(kind, src_pane, targets, resolve(text))
            self.panel.render()

        # Prefill with the other pane's directory — C / M's destination, ready to
        # edit — unless that pane is a search-results feed with none of its own.
        dst_pane = self.pm.get_inactive_pane()
        start = current if dst_pane.get("virtual") else str(dst_pane["path"])
        sep = os.sep if self._is_local(start) else "/"
        initial = start if start.endswith(sep) else start + sep
        copying = kind == "copy"
        show_input(self.panel,
                   title=(_tr.title("dlg.transfer_to_path.title_copy") if copying
                          else _tr.title("dlg.transfer_to_path.title_move")),
                   prompt=(_tr.label("dlg.transfer_to_path.prompt_copy") if copying
                           else _tr.label("dlg.transfer_to_path.prompt_move")),
                   text=initial,
                   on_accept=accept, validate=validate, select_all=False,
                   completer=FilepathCompleter(base_directory=current, directories_only=True,
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()
        return False

    def delete_files(self) -> bool:
        """K / Delete: send the selection (or cursor entry) to the system's
        trash (#591) where every item has one, else delete for good — after a
        confirmation that says there is no trash here. ``DELETE_TO_TRASH =
        False`` makes it :meth:`delete_permanently`."""
        config = getattr(self, "config", None)
        return self._delete(permanent=not getattr(config, "DELETE_TO_TRASH", True))

    def delete_permanently(self) -> bool:
        """Shift-K / Shift-Delete: delete the selection for good, skipping the
        trash, via the shared :class:`~xefm.file_operations.FileOperationService`
        (confirm honouring ``CONFIRM_DELETE``, directories removed
        recursively); refresh the pane and log the summary on completion.

        Returns True when a guard bailed out synchronously (see ``_transfer`` for
        why the caller then needs to redraw)."""
        return self._delete(permanent=True)

    def _delete(self, permanent: bool) -> bool:
        pane = self.active_pane()
        targets = self._selected_or_focused(pane)
        if not targets:
            self.log_info(_tr.message("log.delete.no_file_to_delete"))
            return True
        if any(self._is_archive(t) for t in targets):
            self.log_warning(_tr.message("log.delete.cannot_delete_inside_a_read_only_archive"))
            return True

        to_trash = not permanent and all(trash.available(t) for t in targets)
        verb = "Trash" if to_trash else "Delete"

        def on_complete(result: dict, verb: str = verb) -> None:
            pane["selected_files"].clear()
            # _relist, not _refresh: nothing navigated, so the cursor stays on
            # what it was on — or, when that was one of the files just deleted,
            # on the entry that took its place (#414).
            self._relist(pane)
            self._relist_others_showing({str(t.parent) for t in targets}, besides=pane)
            self._log_op_summary(verb, result)
            # What turned out to have no trash (#765) is offered a permanent
            # delete below, so it is not also reported as a failure.
            no_trash = result.get("no_trash") or []
            self._report_removal_failures(verb, result)
            if no_trash:
                self._fileops.delete(
                    self.panel, no_trash, log=self.log_info,
                    on_complete=lambda r: on_complete(r, "Delete"),
                    note=self._ONLINE_ONLY_NOTE.format(trash=trash.NAME))
            self.panel.render()

        if to_trash:
            self._fileops.trash(self.panel, targets, on_complete=on_complete,
                                log=self.log_info)
            return False
        note = None
        if not permanent:
            # K was pressed expecting the trash; say plainly that there is none.
            note = self._NO_TRASH_NOTE.format(trash=trash.NAME)
        self._fileops.delete(self.panel, targets, on_complete=on_complete,
                             log=self.log_info, note=note)
        return False

    #: The line a permanent-delete confirmation adds when the trash was wanted.
    _NO_TRASH_NOTE = "There is no {trash} here, so these are deleted for good."
    _ONLINE_ONLY_NOTE = ("These are online-only files in cloud storage, which "
                         "the {trash} does not take. Download them first to "
                         "keep them recoverable.")

    def _report_removal_failures(self, verb: str, result: dict, *,
                                 retry: bool = True) -> None:
        """Report a delete's or a trash's failures — leaving out what turned
        out to have no trash (#765), which is offered a permanent delete
        instead of being reported."""
        names = {str(t) for t in result.get("no_trash") or []}
        self._report_op_failures(verb, {**result, "errors": [
            e for e in result.get("errors", []) if e[0] not in names]},
            retry=retry)

    def _remove_for_api(self, kind: str, targets: list,
                        on_complete: "Callable[[dict], None]",
                        on_declined: "Callable[[], None]") -> None:
        """``ctx.trash`` / ``ctx.delete`` (#782): what K (with the trash on)
        and Shift-K do, on targets the caller chose. ``"trash"`` deletes for
        good when some target has no trash — after the confirmation that says
        so — and offers a permanent delete for what turns out to have none
        (online-only files, #765); ``"delete"`` skips the trash. Every pane
        showing a target's folder is re-listed and each step's summary logged.

        ``on_complete(result)`` follows once, with the service's result for
        the whole call: its ``targets`` hold one entry per target, the second
        step's where there was one, and ``permanent`` the ``str`` of each
        target that was deleted for good. ``on_declined()`` instead when the
        user cancels at the first confirmation. The caller has already checked
        the arguments."""
        parents = {str(t.parent) for t in targets}

        def settle(verb: str, result: dict) -> None:
            self._relist_others_showing(parents, besides=None)
            self._log_op_summary(verb, result)
            self._report_removal_failures(verb, result, retry=False)

        def deleted(result: dict, first: dict | None = None) -> None:
            settle("Delete", result)
            done = {str(t) for t, _d, status, _e in result.get("targets", [])
                    if status == "done"}
            if first is not None:
                result = self._merge_removal(first, result)
                done |= first.get("permanent", set())
            on_complete({**result, "permanent": done})
            self.panel.render()

        def trashed(result: dict) -> None:
            settle("Trash", result)
            result = {**result, "permanent": set()}
            no_trash = result.get("no_trash") or []
            if not no_trash or result.get("cancelled"):
                on_complete(result)
                self.panel.render()
                return

            def kept() -> None:
                # The offer was declined: those items stay where they are.
                kept_names = {str(t) for t in no_trash}
                on_complete({**result, "targets": [
                    (t, d, "skipped", []) if str(t) in kept_names
                    else (t, d, s, e)
                    for t, d, s, e in result.get("targets", [])]})
                self.panel.render()

            self._fileops.delete(
                self.panel, no_trash, log=self.log_info,
                on_complete=lambda r: deleted(r, first=result),
                on_declined=kept,
                note=self._ONLINE_ONLY_NOTE.format(trash=trash.NAME))

        if kind == "trash" and all(trash.available(t) for t in targets):
            self._fileops.trash(self.panel, targets, on_complete=trashed,
                                log=self.log_info, on_declined=on_declined)
            return
        note = (self._NO_TRASH_NOTE.format(trash=trash.NAME)
                if kind == "trash" else None)
        self._fileops.delete(self.panel, targets, on_complete=deleted,
                             log=self.log_info, note=note,
                             on_declined=on_declined)

    @staticmethod
    def _merge_removal(first: dict, second: dict) -> dict:
        """One result for a trash whose leftovers a permanent delete then
        took: the trash's, with each leftover's entry replaced by the
        delete's, and the delete's errors and cancel added."""
        later = {str(t): (t, d, s, e) for t, d, s, e in second.get("targets", [])}
        targets = [later.get(str(t), (t, d, s, e))
                   for t, d, s, e in first.get("targets", [])]
        names = set(later)
        return {**first, "targets": targets,
                "cancelled": bool(first.get("cancelled") or second.get("cancelled")),
                "errors": [e for e in first.get("errors", []) if e[0] not in names]
                + list(second.get("errors", []))}

    # --- archives (create / extract) -----------------------------------------

    # Creation has two implementations, so "what can P create" has two sources.
    # zip and tar are written right here through zipfile / tarfile — that is
    # where the byte-counting subclasses in xefm.archive_progress attach and
    # where this code has always lived — and the table below is theirs. Anything
    # else is written by the engine that reads it and registers a writer with its
    # format, so whether .7z can be created depends on the libarchive that
    # loaded, exactly as reading it does. ``_writable_formats`` is the union, and
    # the reason it is computed rather than written down.

    #: Archive extensions zipfile / tarfile can create → format label. The
    #: Zstandard rows appear only on a Python whose tarfile has it (3.14+), the
    #: same condition the readable table applies — see
    #: :func:`xefm.archive.tar_zstd_supported`.
    _ARCHIVE_EXTS = (
        (".tar.gz", "tar.gz"), (".tgz", "tar.gz"),
        (".tar.bz2", "tar.bz2"), (".tbz2", "tar.bz2"),
        (".tar.xz", "tar.xz"), (".txz", "tar.xz"),
        (".zip", "zip"), (".tar", "tar"),
        *(((".tar.zst", "tar.zst"), (".tzst", "tar.zst"))
          if tar_zstd_supported() else ()),
    )
    #: tarfile write modes per format label (zip is handled separately).
    _TAR_MODES = {
        "tar": "w", "tar.gz": "w:gz", "tar.bz2": "w:bz2", "tar.xz": "w:xz",
        **({"tar.zst": "w:zst"} if tar_zstd_supported() else {}),
    }

    @classmethod
    def _writable_formats(cls) -> list:
        """``(suffix, label)`` for every format P can create, longest suffix
        first — the stdlib table plus whatever the registry's writers add.

        Sorted rather than concatenated in a fixed order for the same reason the
        read registry sorts: ``.tar.gz`` has to beat ``.tar`` whichever list each
        came from, and a future format is exactly the thing that would otherwise
        find the wrong one."""
        rows = list(cls._ARCHIVE_EXTS)
        rows += [(suffix, fmt.label) for fmt in archive_writable_formats()
                 for suffix in fmt.suffixes]
        rows.sort(key=lambda row: -len(row[0]))
        return rows

    @classmethod
    def _archive_format(cls, name: str) -> str | None:
        """The format label XeFM can *create* ``name`` as, or None. The write
        side — see :meth:`_readable_archive_format` for the other one."""
        low = name.lower()
        return next((label for suffix, label in cls._writable_formats()
                     if low.endswith(suffix)), None)

    @staticmethod
    def _readable_archive_format(name: str) -> str | None:
        """The format label XeFM can *read* ``name`` as, or None — what Enter
        browses and what U extracts. Comes from the registry rather than a table
        here, because which formats are readable depends on the libarchive that
        loaded at startup."""
        return archive_format_label(name)

    @staticmethod
    def _archive_basename(name: str) -> str:
        """``name`` with its recognised archive extension stripped (the default
        extraction subdirectory), or unchanged if none matches. Strips by the
        readable table, since extraction is what asks."""
        return archive_strip_suffix(name)

    @staticmethod
    def _entry_size(path) -> int:
        """``path``'s size in bytes for the byte bar, or 0 if it can't be read —
        the archive writer is what reports a genuinely unreadable file."""
        try:
            return int(path.stat().st_size)
        except Exception:  # noqa: BLE001 — a missing size just hides the bar
            return 0

    @staticmethod
    def _add_to_zip(zf, path, arcname: str, *, task=None, prog=None,
                    bytes_=None, log=None, archive_path=None) -> int:
        """Add ``path`` to an open ZipFile under ``arcname``, recursing into
        directories (tarfile recurses on its own; zipfile does not). Returns the
        number of files written.

        ``task`` / ``prog`` make each file a cancellation checkpoint and a
        progress update, and ``bytes_`` (a
        :class:`~xefm.archive_progress.ByteProgress`) opens each file's byte bar;
        all three default to None, which writes exactly as before."""
        if path.is_dir() and not path.is_symlink():
            count = 0
            for child in path.iterdir():
                count += XeFMApp._add_to_zip(zf, child, f"{arcname}/{child.name}",
                                             task=task, prog=prog, bytes_=bytes_,
                                             log=log, archive_path=archive_path)
            return count
        if task is not None:
            task.checkpoint()
        if bytes_ is not None:
            bytes_.begin(arcname, XeFMApp._entry_size(path))
        zf.write(str(path), arcname)
        if log is not None:
            log(XeFMApp._added_line(arcname, archive_path))
        return 1

    def _write_archive(self, sources: list, archive_path, fmt: str, *,
                       task=None, prog=None, log=None) -> int:
        """Write ``sources`` into a new archive at ``archive_path`` in ``fmt``.
        Local filesystem paths (this phase); returns the number of files added.

        ``task`` (a :class:`~xefm.task.Task`) and ``prog`` (its
        :class:`~xefm.progress_manager.ProgressManager`) make the write
        cancellable and progress-reporting, entry by entry — and, through the
        :mod:`xefm.archive_progress` file subclasses, byte by byte within an
        entry, so a single huge member still moves something. ``Cancelled``
        unwinds out of here mid-archive, leaving the caller to drop the partial
        file. Both default to None, which writes exactly as before.

        ``log``, when given, gets one line per file added, the same grain the
        copy engine logs at. tar and 7z hand out a seam only at the start of a
        member, so those lines are held one step behind (:class:`_StepBehindLog`)
        and a member that fails is never claimed as added."""
        import zipfile
        from xefm.archive_progress import ByteProgress, ProgressTarFile, ProgressZipFile
        bytes_ = ByteProgress(prog) if prog is not None else None
        if fmt != "zip" and fmt not in self._TAR_MODES:
            return self._write_via_handler(sources, archive_path, task=task,
                                           prog=prog, bytes_=bytes_, log=log)
        if fmt == "zip":
            with ProgressZipFile(str(archive_path), "w", zipfile.ZIP_DEFLATED) as zf:
                zf.byte_progress = bytes_
                count = sum(self._add_to_zip(zf, s, s.name, task=task, prog=prog,
                                             bytes_=bytes_, log=log,
                                             archive_path=archive_path)
                            for s in sources)
                self._writing_out(task, bytes_, archive_path)
            return count
        added = 0

        def report(tarinfo):
            # tarfile.add()'s own per-member filter hook, called as it recurses —
            # the one seam it offers for progress and cancellation, since (unlike
            # zipfile) it walks directories itself. Never skips a member, so the
            # count matches the getmembers() this replaces.
            nonlocal added
            if task is not None:
                task.checkpoint()
            added += 1
            if bytes_ is not None:
                bytes_.begin(tarinfo.name, tarinfo.size)
            if tarinfo.isreg():
                unit.announce(self._added_line(tarinfo.name, archive_path))
            return tarinfo

        unit = _StepBehindLog(log)
        with ProgressTarFile.open(str(archive_path), self._TAR_MODES[fmt]) as tf:
            tf.byte_progress = bytes_
            for s in sources:
                tf.add(str(s), arcname=s.name, filter=report)  # recurses into dirs
            self._writing_out(task, bytes_, archive_path)
        unit.flush()
        return added

    def _write_via_handler(self, sources: list, archive_path, *, task=None,
                           prog=None, bytes_=None, log=None) -> int:
        """Create a format neither zipfile nor tarfile can write — 7z — through
        the writer its registry entry brought with it.

        The writer takes two callbacks instead of being driven as a loop from
        here, because it holds the output archive open for its whole run; what
        this method supplies is the same per-entry bookkeeping ``report`` does for
        tar, and ``bytes_.advance`` for the payload. ``task.checkpoint()`` inside
        ``on_entry`` is what makes the create cancellable: ``Cancelled`` unwinds
        through the writer, which closes the partial file on the way out for
        ``create_archive`` to remove."""
        fmt = archive_format_for_name(archive_path.name)
        if fmt is None or fmt.writer is None:  # guarded by the caller
            raise ArchiveFormatError(
                f"Cannot create archive format: {archive_path.name}")
        written = 0

        def on_entry(arcname: str, size: int, is_dir: bool = False) -> None:
            nonlocal written
            if task is not None:
                task.checkpoint()
            written += 1
            if bytes_ is not None:
                bytes_.begin(arcname, size)
            if not is_dir:
                unit.announce(self._added_line(arcname, archive_path))

        unit = _StepBehindLog(log)
        count = fmt.writer(
            archive_path, sources, on_entry=on_entry,
            on_bytes=bytes_.advance if bytes_ is not None else None,
            on_finish=lambda: self._writing_out(task, bytes_, archive_path))
        unit.flush()
        return count

    @classmethod
    def _count_archive_entries(cls, sources: list, *, include_dirs: bool,
                               task=None) -> int:
        """Recursively count the entries writing ``sources`` will produce, so the
        progress bar is determinate rather than a spinner.

        ``include_dirs`` follows the format: zip writes leaf files only (see
        ``_add_to_zip``), tar adds a member per directory too. A directory that
        cannot be listed is counted as itself and not descended — the write is
        what surfaces the error, not the count."""
        total = 0

        def walk(path) -> None:
            nonlocal total
            if task is not None:
                task.checkpoint()
            is_dir = path.is_dir() and not path.is_symlink()
            if include_dirs or not is_dir:
                total += 1
                if task is not None:
                    task.counted = total
            if not is_dir:
                return
            try:
                children = list(path.iterdir())
            except Exception:  # noqa: BLE001 — the write reports the real error
                return
            for child in children:
                walk(child)

        for s in sources:
            walk(s)
        return total

    @staticmethod
    def _member_label(archive_name: str, internal_path: str) -> str:
        """How a member names itself while it is being extracted:
        ``photos.7z › 2019/summer/beach.jpg``.

        Both halves are wanted. The archive alone cannot say what the operation
        is doing right now — a big archive would sit on one unchanging line for
        minutes — and the member alone cannot say which archive it came out of,
        which a batch needs and even a single extraction has to be read out of
        the dialog's title to know. The dialog abbreviates a row that will not
        fit by cutting the middle, so a long label keeps the archive at one end
        and the member's own name at the other."""
        return f"{archive_name} \u203a {internal_path}" if archive_name else internal_path

    @staticmethod
    def _writing_out(task, bytes_, archive_path) -> None:
        """Every member is in; the archive itself is now being written.

        On a mounted volume that holds a file until it is closed, this is one
        transfer of the whole archive and the only part of the run with no
        member left to report — the bars have nothing more to say, so the title
        does. Closes the last member's row first, so its item is counted before
        the wait rather than after it."""
        if bytes_ is not None:
            bytes_.finish()
        if task is not None:
            task.title = f"Writing {archive_path.name}…"

    @staticmethod
    def _extracted_line(internal_path: str, archive_path, dest_dir) -> str:
        """One extracted member, in the shape the copy engine logs a file in:
        the thing once in quotes, then where it came from and where it went."""
        return f"Extracted '{internal_path}': {archive_path.name} → {dest_dir}"

    @staticmethod
    def _added_line(arcname: str, archive_path) -> str:
        """One member added to a new archive. No source directory: unlike a copy,
        every member comes from the one pane the selection was made in, and the
        arcname already carries its place in that tree."""
        return f"Added '{arcname}' → {archive_path.name}"

    @staticmethod
    def _reporting_members(members, describe, task, prog, bytes_=None, unit=None):
        """Yield ``members`` one at a time, checkpointing and reporting each —
        ``describe(member)`` gives its ``(name, size, log line)``, the last None
        for a member that should not be logged (a directory, which the copy
        engine does not log either).

        ``unit`` is a :class:`_StepBehindLog`: extractall hands out no seam after
        a member, so each line waits for the next member to start and the caller
        flushes the last one when extractall returns.

        Handed to ``extractall(members=…)`` so extraction gets per-entry progress
        and cancellation *without* reimplementing its loop: tar's deferred
        directory-permission fixup is subtle enough (permissions on a directory
        would otherwise block writing into it) that a hand-rolled per-member
        ``extract()`` would be a regression. The member's bytes are counted by the
        :mod:`xefm.archive_progress` subclass doing the reading; this only opens
        the bar, after ``update_progress`` has cleared the previous member's."""
        for member in members:
            if task is not None:
                task.checkpoint()
            name, size, logged = describe(member)
            if bytes_ is not None:
                bytes_.begin(name, size)
            if unit is not None and logged is not None:
                unit.announce(logged)
            yield member

    def _extract_archive(self, archive_path, dest_dir, fmt: str, pwd: bytes | None = None,
                         *, task=None, prog=None, owns_total: bool = True,
                         log=None, pool=None, key=0) -> int:
        """Extract ``archive_path`` into ``dest_dir`` (created if absent). Returns
        the number of entries. Tar extraction uses the ``data`` filter where
        available (Python 3.12+) to reject unsafe member paths.

        ``pwd`` (bytes) is the password for an encrypted archive; it is verified
        up front — by :func:`xefm.archive.verify_zip_password` for a zip, by the
        handler's own ``verify_password`` otherwise — so a missing/wrong password
        raises *before* any file is written, rather than leaving a half-extracted
        directory behind. A missing/wrong password raises ``RuntimeError``;
        encryption XeFM cannot decrypt at all raises ``NotImplementedError``.
        ``on_done`` dispatches on exactly those two types.

        ``task`` / ``prog``, when given, report each member and make it a
        cancellation point (see ``_reporting_members``); both default to None,
        which extracts exactly as before.

        ``owns_total`` says whether this call may publish the operation's totals.
        A batch counts every archive up front and publishes one total for the lot
        (:meth:`_survey_archives`), which each archive must then not overwrite
        with its own; a lone call keeps the default and scales the bar itself.

        ``log``, when given, gets one line per file member as it lands — the same
        grain the copy engine logs at, and for the same reason: a run's record
        should say what it actually wrote, not only how many things it wrote.
        Directory members are not logged, again matching copy."""
        from xefm.archive import open_zip, verify_zip_password
        from xefm.archive_progress import ByteProgress, ProgressTarFile, ProgressZipFile
        bytes_ = ByteProgress(prog) if prog is not None else None
        dest_dir.mkdir(parents=True, exist_ok=True)
        unit = _StepBehindLog(log)
        if fmt != "zip" and fmt not in self._TAR_MODES:
            return self._extract_via_handler(archive_path, dest_dir, pwd,
                                             task=task, prog=prog, bytes_=bytes_,
                                             owns_total=owns_total, log=log,
                                             pool=pool, key=key)
        if fmt == "zip":
            with open_zip(str(archive_path), ProgressZipFile) as zf:
                verify_zip_password(zf, pwd)  # no-op unless the zip is encrypted
                zf.byte_progress = bytes_     # after the probe, which reads a little
                members = zf.infolist()
                if prog is not None and owns_total:
                    prog.update_operation_total(
                        len(members),
                        total_bytes=sum(m.file_size for m in members))
                zf.extractall(
                    str(dest_dir), pwd=pwd,
                    members=self._reporting_members(
                        members,
                        lambda m: (self._member_label(archive_path.name, m.filename),
                                   m.file_size,
                                   None if m.is_dir() else self._extracted_line(
                                       m.filename, archive_path, dest_dir)),
                        task, prog, bytes_, unit))
                unit.flush()
                if bytes_ is not None:
                    bytes_.finish()
                return len(members)
        with ProgressTarFile.open(str(archive_path)) as tf:
            tf.byte_progress = bytes_
            # getmembers() reads the whole (compressed) archive to build the list;
            # that is the operation's counting phase, and why it runs on the worker.
            members = tf.getmembers()
            if prog is not None and owns_total:
                # Only regular files report bytes on the way past, so only they
                # may promise any — a directory member's size would never be paid.
                prog.update_operation_total(
                    len(members),
                    total_bytes=sum(m.size for m in members if m.isreg()))

            def reported():
                return self._reporting_members(
                    members,
                    lambda m: (self._member_label(archive_path.name, m.name), m.size,
                               self._extracted_line(m.name, archive_path, dest_dir)
                               if m.isreg() else None),
                    task, prog, bytes_, unit)

            try:
                tf.extractall(str(dest_dir), filter="data", members=reported())
            except TypeError:  # older Python without the extraction filter
                # Raised on the call itself (unknown keyword), before the members
                # generator is touched, so a fresh one is the whole retry.
                tf.extractall(str(dest_dir), members=reported())
            unit.flush()
            if bytes_ is not None:
                bytes_.finish()
            return len(members)

    def _extract_via_handler(self, archive_path, dest_dir, pwd: bytes | None,
                             *, task=None, prog=None, bytes_=None,
                             owns_total: bool = True, log=None,
                             pool=None, key=0) -> int:
        """Extract a format neither zipfile nor tarfile reads — 7z, and whatever
        else the loaded libarchive contributes — through its registered handler.

        These formats have no random access, so the archive is read in a single
        forward pass rather than one entry at a time: a per-entry loop would
        rescan from the beginning for every member. Members are taken off that
        pass by :meth:`_extract_members`' workers, each of which then carries its
        own member to a closed file; the gate below runs first because nothing
        should be written before it is known whether the archive can be read at
        all."""
        fmt = archive_format_for_name(archive_path.name)
        if fmt is None:  # guarded by the caller; a table change could still get here
            raise ArchiveFormatError(f"Unsupported archive format: {archive_path.name}")
        handler = fmt.factory(archive_path)
        try:
            handler.open()
            # Same up-front verification the zip path does, and reported the same
            # way so on_done's dispatch does not need to know the format.
            status = handler.encryption_status()
            if status == "unsupported":
                raise NotImplementedError(
                    f"{archive_path.name}: encryption XeFM cannot decrypt")
            if status == "password" and (pwd is None or not handler.verify_password(pwd)):
                raise RuntimeError(f"{archive_path.name}: password required")

            if prog is not None and owns_total:
                items, size = handler.extraction_totals()
                prog.update_operation_total(items, total_bytes=size)
            if getattr(handler, "extraction_pass", None) is None:
                # A handler that offers no claimable pass — none XeFM registers
                # today — keeps the one-member-at-a-time contract instead.
                count = 0
                for entry in handler.iter_extract(
                        dest_dir, password=pwd,
                        on_bytes=bytes_.advance if bytes_ is not None else None):
                    if task is not None:
                        task.checkpoint()
                    if bytes_ is not None:
                        bytes_.begin(entry.internal_path,
                                     0 if entry.is_dir else entry.size)
                    count += 1
                if bytes_ is not None:
                    bytes_.finish()
                return count
            return self._extract_members(handler, dest_dir, pwd,
                                         task=task, prog=prog, log=log,
                                         archive_path=archive_path,
                                         pool=pool, key=key)
        finally:
            handler.close()

    def _extract_workers(self, dest_dir=None) -> int:
        """How many members an extraction may have in flight.

        The destination's write ceiling, through the same rule a copy uses
        (:func:`~xefm.file_operations.transfer_workers`) — the archive's own end
        is not in it, because the reader is serialised by the handler's claim
        whatever this returns, so the only thing a worker count can overlap here
        is the writing. No destination is a local one."""
        dest = dest_dir if dest_dir is not None else Path(".")
        return transfer_workers(getattr(self, "config", None), (), dest)

    def _close_gate(self) -> CloseGate:
        """This extraction's gate on closing files — the copy engine's, because
        the constraint belongs to the destination rather than to the operation
        writing it."""
        return CloseGate()

    def _extract_members(self, handler, dest_dir, pwd: bytes | None,
                         *, task=None, prog=None, log=None, archive_path=None,
                         pool=None, key=0) -> int:
        """Extract every member of ``handler``'s archive with symmetric workers.

        Each worker carries one member from claim to closed file, so a member's
        whole life — and its file handle's — stays on one thread. The archive is
        claimed one member at a time because libarchive's reader is a cursor, but
        that lock lives with the cursor, inside the handler
        (``LibarchiveHandler.extraction_pass``): nothing here knows why claims
        serialise, which is what lets the worker count be chosen for the
        destination rather than for the archive.

        What overlaps is therefore everything *after* the claim. On a filesystem
        that holds a file in a local cache until it is closed — WebDAV, NFS's
        close-to-open flush — that is the whole transfer, and two workers were
        measured to halve a batch's wall clock. On one that does not, the workers
        queue on the claim and the run is what it always was; the design does not
        have to know which it is dealing with.

        Progress goes through the copy engine's transfer slots rather than the
        single current-item fields: several members are in flight, so there is no
        one current member to name. The item is counted at ``file_end``, after
        the file is closed, so a member counts when it has actually landed — and
        ``log`` gets its line there too, for the same reason. ``log`` must
        already be serialised (:func:`~xefm.file_operations.serialized_log`).

        ``pool``, when a batch supplies one, is workers already running over its
        other archives. This then returns once the archive has been *read*, its
        files still landing, and the count and any failure are the pool's to
        report when it closes — hence the 0 here. Without one, a pool is made for
        this archive alone and joined before returning: the same code path with
        the batch's overlap left out."""
        root = handler.extraction_root(dest_dir)
        if pool is not None:
            with handler.extraction_pass(dest_dir, password=pwd) as pass_:
                pool.run_archive(key, pass_, root, archive_path, dest_dir)
            return 0
        own = _ExtractionPool(self._extract_workers(dest_dir), task=task,
                              prog=prog, log=log, close_gate=self._close_gate())
        try:
            with handler.extraction_pass(dest_dir, password=pwd) as pass_:
                own.run_archive(key, pass_, root, archive_path, dest_dir)
        finally:
            results = own.close()
        count, error = results.get(key, (0, None))
        if error is not None:
            raise error
        return count

    def _survey_archives(self, plan, task=None) -> list[tuple]:
        """Open every archive in the batch once, up front, and report what
        extracting it will cost: ``(encryption status, members, bytes)`` each.

        One open per archive, not two. The encryption gate already had to open
        each of them — ``archive_encryption_status_path`` did it inside the loop,
        one archive at a time, just before extracting that one — and the same
        open knows how many members it stores and how many bytes they hold. So
        the batch's totals cost nothing beyond a probe that was happening
        anyway, which is what lets the progress bar span the whole batch instead
        of restarting at zero for each archive, and be weighted by bytes rather
        than by member count alone.

        An archive that will not open contributes nothing and is *not* recorded
        as a failure: the extraction that follows opens it again and reports what
        is wrong with it, in the place that can attribute the error to it. The
        bar is then short by that archive's share, which is the right way round —
        a bar that promised bytes nothing will deliver would end up stuck.

        Runs on the task worker: for a compressed tar this is a full read of the
        file, and even where it is only a header pass it is still I/O — and it is
        a cancellation point per archive, so a batch aimed at the wrong pane can
        be stopped before it opens all of them."""
        from xefm.archive import archive_extraction_survey
        surveys: list[tuple] = []
        for entry, _target, _fmt in plan:
            if task is not None:
                task.checkpoint()
            survey = archive_extraction_survey(str(entry))
            surveys.append(survey)
            if task is not None:
                # What the progress dialog's "Preparing… (n items)" line reads.
                task.counted += survey[1]
        return surveys

    @staticmethod
    def _unlink_quietly(path) -> bool:
        """Remove ``path``, returning whether it went. Cleanup after a cancelled
        write, where the cancel is the news and a failed tidy-up is not — but the
        caller still says which of the two happened."""
        try:
            path.unlink()
            return True
        except Exception:  # noqa: BLE001 — best effort
            return False

    def _submit_archive_task(self, task: Task, run, on_done, dest_dir) -> None:
        """Run an archive operation on the task worker, silencing ``dest_dir``'s
        filesystem watcher for its duration.

        The operation writes into the directory the other pane is showing, and its
        own writes would otherwise re-list that pane for the whole run, competing
        with it for I/O; ``on_done``'s refresh is the reconciliation (the same
        bracket :class:`~xefm.file_operations.FileOperationService` puts around
        copy / move / delete — issue #243)."""
        monitor = getattr(self, "file_monitor", None)

        def run_bracketed(t: Task) -> dict:
            # Suppression is taken on the worker (it is refcounted and lock-guarded,
            # so any thread may) rather than before submit, so it cannot be leaked
            # by a task that never starts.
            if monitor is not None:
                monitor.suppress_path(dest_dir)
            try:
                return run(t)
            finally:
                if monitor is not None:
                    monitor.release_path(dest_dir)

        self.tasks.submit(task, self.panel, run=run_bracketed, on_done=on_done)

    def create_archive(self) -> bool:
        """Create an archive from the active pane's selection (or cursor entry)
        in the other pane's directory (the 'P' key). Prompts for a filename whose
        extension picks the format; an unrecognised extension defaults to
        ``.tar.gz``. An extension the registry reads but brought no writer for is
        refused with a message rather than silently becoming a ``.tar.gz``.

        Returns True when a guard bailed out synchronously (see ``_transfer`` for
        why the caller then needs to redraw)."""
        pane = self.active_pane()
        sources = self._selected_or_focused(pane)
        if not sources:
            self.log_info(_tr.message("log.create_archive.no_files_to_archive"))
            return True
        if any(self._is_archive(s) for s in sources):
            self.log_warning(_tr.message("log.create_archive.cannot_archive_files_that_live_inside_a"))
            return True
        dest_dir = self.pm.get_inactive_pane()["path"]
        if self._is_archive(dest_dir):
            self.log_warning(_tr.message("log.create_archive.cannot_create_an_archive_inside_a_read_o"))
            return True
        # Prefill a single item's name plus a dot, ready for the extension.
        initial = ""
        if len(sources) == 1:
            base = sources[0].stem if sources[0].is_file() else sources[0].name
            initial = f"{base}."

        def accept(name: str) -> None:
            name = name.strip()
            if not name:
                self.panel.render()
                return
            fmt = self._archive_format(name)
            if fmt is None:
                readable = self._readable_archive_format(name)
                if readable is not None:
                    # A format the registry reads but brought no writer for: a
                    # read-only format like rar, or a libarchive whose 7z writer
                    # is missing. Better to say so than to append ".tar.gz" to a
                    # name the user clearly meant as something else.
                    self.log_warning(_tr.message("log.create_archive.cannot_create_archives_xefm_reads_that_f", readable=readable))
                    self.panel.render()
                    return
                name += ".tar.gz"  # no recognised extension → default to .tar.gz
                fmt = "tar.gz"
            archive_path = dest_dir / name

            def go() -> None:
                # Compression is slow enough on a large tree (and .tar.xz slow
                # enough on a small one) that doing it here would freeze the UI for
                # its whole duration, so it runs as a task: worker thread, progress
                # dialog, Esc to cancel.
                task = Task(_tr.label("archive.task.create"), config=self.config,
                            kind="archive_create")
                task.progress.start_operation(OperationType.ARCHIVE_CREATE, 0,
                                              description=name)

                def run(t: Task) -> dict:
                    prog = t.progress
                    try:
                        prog.update_operation_total(self._count_archive_entries(
                            sources, include_dirs=(fmt != "zip"), task=t))
                        added = self._write_archive(sources, archive_path, fmt,
                                                    log=self.log_info,
                                                    task=t, prog=prog)
                    except Cancelled:
                        # A half-written archive is not a usable one, and the file
                        # did not exist before (an overwrite truncated whatever was
                        # there the moment it opened): drop it rather than leave
                        # rubble behind. Cancelling during the count precedes the
                        # file, hence "removed" rather than an unconditional claim.
                        return {"cancelled": True,
                                "removed": self._unlink_quietly(archive_path)}
                    except Exception as exc:  # noqa: BLE001 — reported on the main thread
                        return {"error": exc}
                    finally:
                        prog.finish_operation()
                    return {"added": added}

                def on_done(res: dict) -> None:
                    if res.get("cancelled"):
                        self.log_info(_tr.message("log.create_archive.cancelled_removed", name=name)
                                      if res.get("removed") else
                                      _tr.message("log.create_archive.cancelled"))
                    elif res.get("error") is not None:
                        self.log_error(_tr.message("log.create_archive.archive_creation_failed", error=res['error']))
                    else:
                        self.log_info(
                            _tr.message("log.create_archive.created_file_s_in", name=name, get=res.get('added', 0), dest_dir=dest_dir))
                    self._relist(self.pm.get_inactive_pane())
                    self.panel.render()

                self._submit_archive_task(task, run, on_done, dest_dir)

            if archive_path.exists():
                show_message_box(
                    self.panel, _tr.prompt("dlg.create_archive.message", name=name),
                    title=_tr.title("dlg.create_archive.title"), icon="warning", buttons=(_tr.button("dlg.create_archive.button.overwrite"), _tr.button("dlg.create_archive.button.cancel")),
                    default=1, cancel=1, markdown=True,
                    on_result=lambda l: go() if _i18n.is_button(l, "dlg.create_archive.button.overwrite") else self.panel.render())
                self.panel.render()
            else:
                go()

        def validate(name: str) -> str | None:
            return None if name.strip() else "Archive name cannot be empty"

        show_input(self.panel, title=_tr.title("dlg.create_archive.title"), prompt=_tr.label("dlg.create_archive.prompt"),
                   text=initial, on_accept=accept, validate=validate, select_all=False,
                   completer=FilepathCompleter(base_directory=str(dest_dir),
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()
        return False

    def extract_archive(self) -> bool:
        """Extract the active pane's selected archives — or, with nothing
        selected, the one under the cursor — each into a subdirectory named after
        it in the other pane's directory (the 'U' key). Confirms when
        ``CONFIRM_EXTRACT_ARCHIVE`` is set or a destination already exists.

        The selection is what every other file operation acts on, and U ignoring
        it was #408. Selected entries that are not readable archives are skipped
        and reported rather than sinking the whole batch, and the batch runs as
        *one* task: one progress dialog, one Cancel, one summary. Each archive's
        password (when it needs one) is asked for from the worker through the
        task's UI bridge, which is also what moves the encryption probe — a full
        open of the file — off the main thread.

        Returns True when a guard bailed out synchronously (see ``_transfer`` for
        why the caller then needs to redraw)."""
        targets = self._selected_or_focused(self.active_pane())
        if not targets:
            self.log_info(_tr.message("log.extract_archive.no_file_to_extract"))
            return True
        if any(self._is_archive(t) for t in targets):
            self.log_warning(_tr.message("log.extract_archive.cannot_extract_an_archive_nested_inside"))
            return True
        dest_dir = self.pm.get_inactive_pane()["path"]
        if self._is_archive(dest_dir):
            self.log_warning(_tr.message("log.extract_archive.cannot_extract_into_a_read_only_archive"))
            return True

        plan: list[tuple] = []    # (entry, target, fmt) — what will be extracted
        skipped: list[tuple] = []  # (entry, reason) — what the selection swept up
        for entry in targets:
            try:
                is_file = entry.is_file()
            except Exception:  # noqa: BLE001 — an unreadable stat is not a verdict
                is_file = True
            if not is_file:
                skipped.append((entry, _tr.message("log.extract.not_a_file", name=entry.name)))
                continue
            fmt = self._readable_archive_format(entry.name)
            if fmt is None:
                skipped.append((entry, _tr.message("log.extract.not_an_archive", name=entry.name)))
                continue
            plan.append((entry, dest_dir / self._archive_basename(entry.name), fmt))
        if not plan:
            # A single target keeps its own diagnosis — it says *why* that file
            # cannot be extracted, which a count would throw away.
            self.log_warning(skipped[0][1] if len(skipped) == 1 else
                          _tr.message("log.extract.none_archive", count=len(skipped)))
            return True
        if skipped:
            self.log_warning(_tr.message("log.extract_archive.skipping_selected_item_s_that_are_not_ar", count=len(skipped)))
        single = len(plan) == 1

        def password_prompt(entry, error: str | None):
            """A ``show_fn(panel, deliver)`` for :meth:`Task.ask`: the masked
            password field for ``entry``, stacked above the progress dialog (the
            same ``z + 5`` the conflict dialog uses). Cancelling delivers None."""
            def show(panel, deliver) -> None:
                show_input(
                    panel, title=_tr.title("dlg.extract_archive.title"),
                    prompt=error or _tr.label("archive.password_for", name=entry.name), password=True,
                    on_accept=deliver, on_cancel=lambda: deliver(None),
                    select_all=False, region=self._active_pane_region(), z=75)
                panel.render()
            return show

        def go() -> None:
            """Run the whole batch on the task worker — decompressing a large
            archive would otherwise freeze the UI for its whole duration, and
            building a compressed tar's member list (the counting phase) is itself
            a full read of the file."""
            task = Task(_tr.label("archive.task.extract"), config=self.config,
                        kind="archive_extract")
            task.progress.start_operation(OperationType.ARCHIVE_EXTRACT, 0,
                                          description=plan[0][0].name)

            def run(t: Task) -> dict:
                prog = t.progress
                # Workers write into the same log sink, which copes with one
                # background writer and not several — the copy engine takes the
                # same wrapper for the same reason.
                log = serialized_log(self.log_info)
                # The archive being *read* when a cancel lands, for the cancel
                # message: what landed stays (the destination may be a directory
                # the user already had files in — the confirm box says as much —
                # so removing it wholesale could take those with it). A hint
                # rather than an inventory, and slightly more so now that the pool
                # spans archives: the one before this may still have had files in
                # flight. Naming the archive the cancel interrupted is the useful
                # half.
                partial = None

                def extract_one(entry, target, fmt, status, key) -> int:
                    """One archive, asking for its password if it needs one.

                    A wrong password re-asks *here*, in place, rather than
                    unwinding the task and resubmitting it: nothing is written
                    until the password verifies (see ``_extract_archive``), so the
                    retry costs only the prompt.

                    ``status`` is the survey's verdict on this archive's
                    encryption — which of "needs a password" and "XeFM cannot
                    decrypt this at all" applies is the format's own handler's
                    answer, taken during the counting pass because that opened
                    every archive anyway."""
                    nonlocal partial
                    from xefm.archive import set_archive_password
                    if status == "unsupported":
                        raise NotImplementedError(
                            f"{entry.name}: encryption XeFM cannot decrypt")
                    pwd = None
                    error = None
                    while True:
                        if status == "password":
                            answer = t.ask(password_prompt(entry, error),
                                           headless=None)
                            if not answer:  # Esc, or an empty password
                                raise Cancelled()
                            pwd = answer.encode("utf-8")
                        partial = target
                        try:
                            count = self._extract_archive(entry, target, fmt,
                                                          pwd=pwd, task=t, prog=prog,
                                                          owns_total=False, log=log,
                                                          pool=pool, key=key)
                        except NotImplementedError:
                            # Defensive: the probe above already refused these, and
                            # NotImplementedError *is* a RuntimeError, so it must
                            # not fall into the wrong-password branch below.
                            raise
                        except RuntimeError:
                            if status != "password":
                                raise
                            error = _tr.label("archive.wrong_password")
                            partial = None  # verified before anything was written
                            continue
                        partial = None
                        if pwd is not None:
                            # Remember the working password so browsing this same
                            # archive later doesn't prompt again this session.
                            set_archive_password(entry, pwd)
                        return count

                # One pool for the batch. Started here rather than per
                # archive so no archive's tail is waited on before the next one
                # is opened: on a destination that uploads at close, the last
                # members of an archive were landing while every other worker sat
                # idle and the next archive could not begin reading.
                pool = _ExtractionPool(
                    self._extract_workers(dest_dir), task=t, prog=prog, log=log,
                    close_gate=self._close_gate())
                entries = 0
                failures: list[tuple] = []
                started: list[tuple] = []
                cancelled = False
                try:
                    # Count the whole batch before writing any of it, and publish
                    # it as one total. The operation started with the task and is
                    # never restarted, so the bar runs once from end to end — it
                    # used to be started afresh per archive and rewind to zero
                    # each time — and it is weighted by bytes as well as members,
                    # so a 4 GiB member no longer goes past at the same speed as
                    # a 4 KiB one.
                    surveys = self._survey_archives(plan, task=t)
                    prog.update_operation_total(
                        sum(items for _st, items, _by in surveys),
                        total_bytes=sum(by for _st, _it, by in surveys))
                    for index, ((entry, target, fmt), (status, _i, _b)) in enumerate(
                            zip(plan, surveys), 1):
                        t.checkpoint()
                        if not single:
                            # Read live by the progress dialog each frame.
                            t.title = _tr.label("archive.task.extract_n", index=index, total=len(plan))
                        try:
                            entries += extract_one(entry, target, fmt, status,
                                                   index)
                        except Cancelled:
                            raise  # Cancel is the batch's, not this archive's
                        except Exception as exc:  # noqa: BLE001 — on the main thread
                            # One bad archive does not sink the rest of the batch;
                            # every failure is reported when the task lands.
                            failures.append((entry, exc))
                            continue
                        started.append((index, entry))
                except Cancelled:
                    cancelled = True
                finally:
                    # Draining the pool is what makes the tallies knowable: an
                    # archive's last files land after its reading ended, so
                    # neither its count nor its failure existed when the loop
                    # moved on from it.
                    results = pool.close()
                    prog.finish_operation()
                done = 0
                for index, entry in started:
                    count, error = results.get(index, (0, None))
                    entries += count
                    if error is not None:
                        failures.append((entry, error))
                    else:
                        done += 1
                if cancelled:
                    return {"cancelled": True, "done": done, "entries": entries,
                            "failures": failures, "partial": partial}
                return {"done": done, "entries": entries, "failures": failures}

            def on_done(res: dict) -> None:
                for entry, exc in res.get("failures") or []:
                    if isinstance(exc, NotImplementedError):
                        self.log_warning(_tr.message("log.extract_archive.cannot_extract_its_encryption_is_not_sup", name=entry.name))
                    elif single:
                        self.log_error(_tr.message("log.extract_archive.extraction_failed", exc=exc))
                    else:
                        self.log_error(_tr.message("log.extract_archive.extraction_failed_for", name=entry.name, exc=exc))
                done = res.get("done", 0)
                entries = res.get("entries", 0)
                if res.get("cancelled"):
                    partial = res.get("partial")
                    detail = []
                    if not single:
                        detail.append(f"{done} of {len(plan)} archive(s) extracted")
                    if partial is not None:
                        detail.append(_tr.label("log.extract.partly_written", name=partial.name))
                    self.log_info(_tr.message("log.extract.cancelled_detail", detail=_i18n.join(", ", detail)) if detail
                                  else _tr.message("log.extract.cancelled"))
                elif done and single:
                    entry, target, _ = plan[0]
                    self.log_info(
                        _tr.message("log.extract_archive.extracted_entries", name=entry.name, name2=target.name, entries=entries))
                elif done:
                    self.log_info(_tr.message("log.extract_archive.extracted_archive_s_entries", done=done, dest_dir=dest_dir, entries=entries))
                self._relist(self.pm.get_inactive_pane())
                self.panel.render()

            self._submit_archive_task(task, run, on_done, dest_dir)

        existing = [target for _, target, _ in plan if target.exists()]
        if existing or getattr(self.config, "CONFIRM_EXTRACT_ARCHIVE", True):
            # Markdown message: the archive name and destination render as `code`
            # chips (backticks also shield a path's _ / * from markdown). A blank
            # line makes the warning a separate paragraph, not a folded-in clause.
            if single:
                message = _tr.prompt("archive.extract_one", name=plan[0][0].name, dest=str(plan[0][1]))
                if existing:
                    message += "\n\n" + _tr.message("archive.dest_exists")
            else:
                message = _tr.prompt("archive.extract_many", count=len(plan), dest=str(dest_dir))
                if existing:
                    message += "\n\n" + _tr.message("archive.dests_exist", count=len(existing))
            show_message_box(
                self.panel, message, title=_tr.title("dlg.extract_archive.title"), icon="info",
                buttons=(_tr.button("dlg.extract_archive.button.extract"), _tr.button("dlg.extract_archive.button.cancel")), default=0, cancel=1, markdown=True,
                on_result=lambda l: go() if _i18n.is_button(l, "dlg.extract_archive.button.extract") else self.panel.render())
            self.panel.render()
        else:
            go()
        return False

    def _active_view(self) -> FilePane:
        return self.left_view if self.pm.active_pane == "left" else self.right_view

    #: First row of the Filter picker — selecting it clears the filter. ``*`` is
    #: the pattern that would show everything anyway, so the row reads as the
    #: thing it does rather than as a glyph too small to identify (#385); the
    #: label around it is what keeps a real glob from colliding with the row.
    _FILTER_CLEAR = "*  (clear filter)"

    def enter_filter(self) -> None:
        """Filter picker for the active pane (the ';' key).

        A pattern field over a list of three bands, in this order: the "clear
        filter" row, the filters the config defines (``FILTERS``,
        :mod:`xefm.filters`), and the patterns applied here before. The middle
        band is *fixed* — a defined filter sits in the same place every time
        rather than ageing down a history it was never part of.

        ``Enter`` applies what the field holds (:mod:`xefm.history_input_dialog`):
        typed text narrows the list, and ``↓`` copies a row into the field — a
        defined filter as its name, the clear row as nothing — to apply as it
        is or change first. So a new pattern is applied as typed even where it
        matches an old one. Directories are always shown; an applied *pattern*
        is (re)recorded most-recent-first, a defined filter is not (it already
        has a row of its own)."""
        pane = self.active_pane()

        def apply(pattern: str) -> None:
            pattern = pattern.strip()
            if pattern:
                self._record_filter_pattern(pattern)
                name = filters.label(pattern)
                # The item count only exists once the (async) listing lands, so
                # the summary is logged from there — and redrawn by the same pump.
                self._apply_filter(pane, pattern, on_count=lambda count:
                                   self.log_info(_tr.message("log.apply.filter_item_s", name=name, count=count)))
            else:
                self._apply_filter(pane, pattern)
                self.log_info(_tr.message("log.apply.filter_cleared"))
            self.panel.render()

        def text_of(value) -> str:
            # The text a row stands for: a defined filter by its name (which is
            # what applying it types), the clear row as nothing at all.
            if isinstance(value, filters.Row):
                return value.name
            return "" if value == self._FILTER_CLEAR else value

        items = [self._FILTER_CLEAR, *filters.rows(), *self._filter_history()]
        show_history_input(
            self.panel, items, title=_tr.title("dlg.enter_filter.title"), prompt=_tr.label("dlg.enter_filter.prompt"),
            heading=_tr.label("filter_dialog.heading"), accept_label=_tr.label("hint.enter_filter.apply"),
            to_label=lambda v: v.label if isinstance(v, filters.Row) else v,
            to_text=text_of, on_accept=apply,
            on_remove=self._forget_filter_pattern, on_cancel=self.panel.render,
            region=self._active_pane_region())
        self.panel.render()

    def enter_isearch(self, quick: bool = False) -> None:
        """Incremental search over the active pane (the 'F' key).

        The prompt is not a centered modal: an ``ISearchBar`` overlay is pinned to
        the active pane's footer bar (same slot, same size), so the list above
        stays visible and its cursor keeps moving as you type.

        Type a case-insensitive *contains* pattern (space-separated tokens all
        match); every hit is highlighted and the cursor jumps to the nearest match
        at/after its current position. ``isearch.prev_match`` /
        ``isearch.next_match`` walk the matches; ``isearch.toggle_select_up`` /
        ``isearch.toggle_select_down`` mark the current item on the way (the file
        list's own toggle key cannot: a printable key here separates the
        pattern's tokens — issue #347) and ``isearch.select_matches`` marks every
        match at once; ``isearch.accept`` stops at the current match;
        ``isearch.cancel`` restores the pre-search cursor. Reuses
        ``FileListManager.find_matches`` for the hits.

        ``quick`` is the Orthodox keymap's type-ahead. It matches as above, and
        closes the way the function-key file managers' quick search does: Esc
        leaves the cursor on the match, and any other key that is not typing —
        Enter, F5, an arrow sideways — closes the search and acts on the file
        list, so Enter opens the match and F5 copies it. Up / Down still walk
        the matches."""
        if self._isearch_active or not self.active_pane()["files"]:
            return
        footer = self._footers.get(self.pm.active_pane)
        if footer is None or footer.rect is None:
            return  # footer not drawn yet — nothing to anchor to
        x, y, w, h = footer.rect
        self._isearch_active = True
        self._isearch_quick = quick
        self._isearch_origin = self.active_pane()["focused_index"]
        self._isearch_matches = []
        # Migemo only ever matches a *non-ASCII* name (migemo_search.has_hit),
        # so a listing without one leaves no romaji token undecided — which is
        # what lets _isearch_recompute refuse a miss on the first character
        # there rather than at the third. Read once: the listing does not
        # change under an open search.
        self._isearch_migemo = any(
            not f.name.isascii() for f in self.active_pane()["files"])
        self._active_view().search_matches = set()
        if quick:
            self._isearch_bar = ISearchBar(
                on_change=self._isearch_recompute,
                on_navigate=self._isearch_step,
                on_cancel=self._isearch_stop,
                get_status=self._isearch_status,
                on_passthrough=self._isearch_passthrough,
            )
        else:
            self._isearch_bar = ISearchBar(
                on_change=self._isearch_recompute,
                on_navigate=self._isearch_step,
                on_select=self._isearch_toggle_select,
                on_select_all=self._isearch_select_matches,
                on_submit=self._isearch_stop,
                on_cancel=self._isearch_cancel,
                get_status=self._isearch_status,
            )
        # Positioned exactly over the footer, with its "status" surface so it
        # reads as the footer bar. No shadow/dim: the pane stays fully lit.
        # Placed again on every frame from where the footer was just drawn
        # (layers are placed after the base): the window may change height
        # under it - on a touch screen the keyboard comes up as it opens.
        from puikit.panel import Rect

        def over_footer(_sw, _sh, footer=footer, last=[(x, y, w, h)]):
            if footer.rect is not None:
                last[0] = footer.rect
            return Rect(*last[0])

        self.panel.push_layer(self._isearch_bar, z=70,
                              hints={"surface": "status", "x": x, "y": y, "w": w, "h": h},
                              reflow=over_footer)
        self.panel.render()

    def _isearch_recompute(self, pattern: str) -> None:
        """Recompute the match set for ``pattern`` (fired live on every edit),
        repaint the pane's highlights, and jump the cursor to the nearest match
        at/after the current position (or back to the origin when nothing
        matches).

        A typed character that would leave the search with no candidate at all
        is refused instead (issue #370): the bar rolls the pattern back to the
        last one that had matches, so the search stays on its hit rather than
        running on past it while the counter reads 0. Backspace always gets you
        out again — only an edit that *added* text is rolled back — and a
        pattern Migemo has yet to reach is never called a dead end
        (``search_match.dead_end``), because two characters of romaji find
        Japanese only once they are three — in a listing that holds Japanese at
        all."""
        pane = self.active_pane()
        matches = self.flm.find_matches(
            pane, pattern, match_all=True, return_indices_only=True)
        if (not matches and search_match.dead_end(pattern,
                                                  migemo=self._isearch_migemo)
                and self._isearch_bar is not None
                and self._isearch_bar.reject_edit()):
            return  # pattern, matches, highlights and cursor all stay put
        self._isearch_matches = matches
        self._active_view().search_matches = set(matches)
        if matches:
            cur = pane["focused_index"]
            pane["focused_index"] = next((m for m in matches if m >= cur), matches[0])
        else:
            pane["focused_index"] = self._isearch_origin
        self.panel.render()

    def _isearch_step(self, delta: int) -> None:
        """Move the cursor to the previous (``delta<0``) or next (``delta>0``)
        match, wrapping around the ends. A no-op when there are no matches."""
        matches = self._isearch_matches
        if not matches:
            return
        pane = self.active_pane()
        cur = pane["focused_index"]
        if cur in matches:
            idx = (matches.index(cur) + delta) % len(matches)
        elif delta > 0:
            idx = next((i for i, m in enumerate(matches) if m > cur), 0)
        else:
            idx = next((i for i in range(len(matches) - 1, -1, -1)
                        if matches[i] < cur), len(matches) - 1)
        pane["focused_index"] = matches[idx]
        self.panel.render()

    def _isearch_toggle_select(self, delta: int) -> None:
        """Toggle the focused item's selection, then walk to the previous
        (``delta<0``) / next (``delta>0``) match — the file list's
        ``toggle_select_down`` / ``toggle_select_up``, whose "move" is one row
        where this one is one match.

        The pattern field owns SPACE itself (it separates the pattern's tokens),
        which is what left marking unreachable during a search until now."""
        self._log_result(self.flm.toggle_selection(
            self.active_pane(), move_cursor=False))
        if self._isearch_matches:
            self._isearch_step(delta)   # renders
        else:
            self.panel.render()

    def _isearch_select_matches(self) -> None:
        """``isearch.select_matches``: mark every match found — the counter's whole
        "n" in one key — or clear them when they are all marked already.

        The bulk answer to the same need the mark-and-move keys cover one file
        at a time:
        the search has already worked out which files you mean. Items outside the
        match set are left alone, so a second search adds to the marks rather
        than replacing them, and the bar stays open to make that the obvious
        move."""
        self._log_result(self.flm.toggle_matches_selection(
            self.active_pane(), self._isearch_matches))
        self.panel.render()

    def _isearch_status(self) -> tuple[int, int]:
        """``(position, total)`` for the bar's match counter: the 1-based index of
        the cursor within the current matches (0 when it sits off any match) and
        the total number of matches."""
        matches = self._isearch_matches
        cur = self.active_pane()["focused_index"]
        pos = matches.index(cur) + 1 if cur in matches else 0
        return (pos, len(matches))

    def _isearch_close(self) -> None:
        """Tear down the isearch overlay and clear the pane's match highlights."""
        if self._isearch_bar is not None and self._isearch_bar.pattern:
            # What search_next / search_prev (Vim's n / N) search for again.
            self._last_isearch_pattern = self._isearch_bar.pattern
        self._isearch_active = False
        self._isearch_quick = False
        self._isearch_matches = []
        self._active_view().search_matches = set()
        if (self.panel.has_layers
                and self.panel._layers[-1].widget is self._isearch_bar):
            self.panel.pop_layer()
        self._isearch_bar = None

    def _isearch_stop(self) -> None:
        """Enter in the field: keep the current match and close.

        The pattern is deliberately *not* added to the ';' filter history (#385).
        The two are different languages — isearch's space-separated tokens are an
        order-free AND and its romaji reaches Japanese through Migemo, neither of
        which has an ``fnmatch`` spelling — so a translated entry would recall
        something the search never matched. And isearch is a *navigation* key,
        optimized for typing fast: every Enter on the way to a file would push a
        real, deliberately composed filter out of the history.
        """
        self._isearch_close()
        self.panel.render()

    def _isearch_passthrough(self, event) -> None:
        """Quick search: a key the bar does not own ends the search at the
        current match and then does what it does in the file list."""
        self._isearch_close()
        self.on_event(event)
        self.panel.render()

    def _isearch_cancel(self) -> None:
        """Esc / outside click: restore the pre-search cursor and close."""
        self.active_pane()["focused_index"] = self._isearch_origin
        self._isearch_close()
        self.panel.render()

    def select_by_pattern(self, select: bool = True) -> None:
        """Select (or, with ``select`` false, unselect) the active pane's files
        matching a typed pattern (issue #544).

        The pattern language is the ';' filter's, so the prompt is the Filter
        picker's too, less its "clear filter" row: the filters a config defines,
        then the shared pattern history. A pattern applied here is recorded in
        that same history — what you typed to filter a pane is what you will
        want to select by, and the other way round. Matching goes through
        :meth:`FileListManager.select_by_pattern`, i.e. through the filter's own
        comparison."""
        pane = self.active_pane()

        def apply(pattern: str) -> None:
            pattern = pattern.strip()
            if pattern:
                self._record_filter_pattern(pattern)
                self._log_result(self.flm.select_by_pattern(pane, pattern, select))
            self.panel.render()

        show_history_input(
            self.panel, [*filters.rows(), *self._filter_history()],
            title=(_tr.title("dlg.select_by_pattern.title_a") if select else _tr.title("dlg.select_by_pattern.title_b")),
            prompt=_tr.label("dlg.select_by_pattern.prompt"), heading=_tr.label("filter_dialog.heading"),
            accept_label=_tr.label("hint.select_by_pattern.select") if select else _tr.label("hint.select_by_pattern.unselect"),
            to_label=lambda v: v.label if isinstance(v, filters.Row) else v,
            to_text=lambda v: v.name if isinstance(v, filters.Row) else v,
            on_accept=apply, on_remove=self._forget_filter_pattern,
            on_cancel=self.panel.render, region=self._active_pane_region())
        self.panel.render()

    def _record_filter_pattern(self, pattern: str) -> None:
        """Add ``pattern`` to the most-recent-first filter history (persisted via
        the state manager, capped), so the ';' Filter prompt can recall it. Silent
        and best-effort — a history write must never break the filter.

        The name of a filter the config defines is not a pattern and is not
        recorded: the picker pins it a row of its own, and recording it would
        show it twice and push a typed pattern out of the history to do it."""
        pattern = pattern.strip()
        if not pattern or filters.is_known(pattern):
            return          # a defined filter has a fixed row; it never ages
        try:
            hist = [p for p in self.state_manager.get_state(_FILTER_HISTORY_KEY, [])
                    if p != pattern]
            hist.insert(0, pattern)
            self.state_manager.set_state(_FILTER_HISTORY_KEY, hist[:_FILTER_HISTORY_MAX])
        except Exception:
            pass

    def _forget_filter_pattern(self, pattern: str) -> bool:
        """Drop ``pattern`` from the saved filter history (the Filter picker's
        remove key, #271). Returns whether anything went — which is also how the
        picker's "clear filter" row survives the key: it is not a saved pattern,
        so nothing matches it and the row stays."""
        try:
            hist = self._filter_history()
            kept = [p for p in hist if p != pattern]
            if len(kept) == len(hist):
                return False
            self.state_manager.set_state(_FILTER_HISTORY_KEY, kept)
        except Exception as e:
            self.log_error(_tr.message("log.forget_filter_pattern.could_not_update_filter_history", e=e))
            return False
        self.log_info(_tr.message("log.forget_filter_pattern.removed_from_filter_history", pattern=pattern))
        return True

    def _filter_history(self) -> list[str]:
        """The saved filter patterns, most-recent first (best-effort)."""
        try:
            hist = self.state_manager.get_state(_FILTER_HISTORY_KEY, [])
            return [p for p in hist if isinstance(p, str)]
        except Exception:
            return []

    @classmethod
    def _resolve_jump_target(cls, text: str, current: str) -> Path:
        """Resolve the Jump-to-Path dialog's input against the pane's current
        directory ``current``. Accepts ``~``, relative (to ``current``) and
        absolute local paths, plus full remote URIs (``s3://…``, ``ssh://…``):
        a remote URI is taken as-is, and any remote result skips
        ``os.path.normpath``, which would collapse its ``scheme://`` separator
        to ``scheme:/`` (#318)."""
        text = text.strip()
        if path_schemes.is_uri(text):
            return Path(text)
        if text.startswith("~"):
            # os.sep too: "~\Documents" left as "\Documents" is rooted on
            # Windows, and joining it to home gave C:\Documents.
            target = Path.home() / text[1:].lstrip("/" + os.sep)
        elif not (os.path.isabs(text) or text.startswith(("/", os.sep))):
            # A rooted "\usr\lib" counts as absolute here: Python 3.13 stopped
            # calling a path with no drive absolute on Windows, and joining it
            # to an S3 pane gave s3://bucket/dir//usr/lib.
            target = Path(current) / text
        else:
            target = Path(text)
        if not cls._is_local(target):
            return target
        return Path(os.path.normpath(str(target)))

    def jump_to_path(self) -> None:
        """Prompt for a path and navigate the active pane there.
        Accepts ``~``, relative (to the current path), and absolute paths,
        plus remote URIs (``s3://…``, ``ssh://…``) in
        the jump-to-path dialog. TAB completes names via
        :class:`xefm.completion.FilepathCompleter`.

        A **file** path is accepted too (#351): the pane goes to the file's
        directory and the cursor lands on the file, which is what pasting a full
        path from somewhere else is nearly always meant to do. Completion
        therefore offers files as well as directories."""
        pane = self.active_pane()
        current = str(pane["path"])

        def resolve(text: str) -> Path:
            return self._resolve_jump_target(text, current)

        def probe(text: str, question):
            """Ask a path one question, reporting a backend that cannot answer.

            A scheme from ``PATH_SCHEMES`` is code someone wrote by hand, and
            this prompt is the first place a typed URI reaches it. Left
            unguarded, whatever it raises leaves through the dialog's key
            handler: Enter does nothing, and nothing says why. Returns
            ``(ok, answer)``."""
            try:
                return True, question(resolve(text))
            except Exception as exc:
                report_user_failure(f"Jump to Path {text!r}", exc)
                return False, f"{exc.__class__.__name__}: {exc}"

        def validate(text: str) -> str | None:
            if not text.strip():
                return "Path cannot be empty"
            ok, exists = probe(text, lambda target: target.exists())
            if not ok:
                return exists            # the message, not an answer
            if not exists:
                return f"Path does not exist: {resolve(text)}"
            return None

        def accept(text: str) -> None:
            # A file names where to *go* and what to land on; a directory only
            # the former. is_dir() is the one filesystem call either way.
            ok, is_dir = probe(text, lambda target: target.is_dir())
            if not ok:
                return                   # already reported, with its traceback
            target = resolve(text)
            if is_dir:
                target_dir, target_name = target, None
            else:
                target_dir, target_name = target.parent, target.name
            self.log_info(_tr.message("log.jump_to_path.jumped_to", target=target))
            self._go_to_dir(pane, target_dir, target_name)  # renders

        # Prefill with the current path plus a trailing separator, ready to type
        # a child name. Remote URIs always use ``/``, whatever os.sep is.
        sep = os.sep if self._is_local(current) else "/"
        initial = current if current.endswith(sep) else current + sep
        show_input(self.panel, title=_tr.title("dlg.jump_to_path.title"), prompt=_tr.label("dlg.jump_to_path.prompt"), text=initial,
                   on_accept=accept, validate=validate, select_all=False,
                   completer=FilepathCompleter(base_directory=current, directories_only=False,
                                               show_hidden=self.flm.show_hidden),
                   region=self._active_pane_region())
        self.panel.render()

    def compare_selection(self) -> None:
        """W: open the Compare & Select dialog, then mark items in the active pane
        by comparing each with the same-named item in the other pane.

        Either side may be a virtual (search-results) pane: its rows are real
        ``Path``s, so the engine's name join applies to them exactly as it does to
        a directory listing — the compared feed is the pane's *displayed* listing
        (sorted + filtered) on both sides. A result set spans directories, so the
        other side may hold several same-named candidates; the engine selects an
        entry when any of them matches.

        With a virtual pane on either side the dialog grows a "Match the whole
        path shown" row (#383): a result set can hold a dozen files called
        ``index.html``, which all collapse onto one another under the default
        name join, and only the path below the search root separates them. Two
        directory panes never see the row — their entries are direct children,
        whose path below the pane is the basename already.

        Both sides' attributes come from the snapshot each pane's listing left
        behind, so a compare reads nothing but file *contents* — see
        :meth:`_pane_attrs`."""
        pane = self.active_pane()
        other = self.pm.get_inactive_pane()
        if not pane["files"]:
            self.log_info(_tr.message("log.compare_selection.no_items_to_compare"))
            return

        def on_result(criteria) -> None:
            if criteria is None:
                self.log_info(_tr.message("log.on_result.compare_select_cancelled"))
            elif criteria.needs_content:
                self._compare_with_content(pane, other, criteria)
                return  # the task drives its own redraw
            else:
                result = compute_compare_selection(
                    pane["files"], other["files"], criteria,
                    current_attrs=self._pane_attrs(pane),
                    other_attrs=self._pane_attrs(other),
                    current_root=self._pane_root(pane),
                    other_root=self._pane_root(other))
                self._apply_compare_result(pane, criteria, result)
            self.panel.render()

        show_compare_select(self.panel, region=self._active_pane_region(),
                            on_result=on_result,
                            allow_path_match=bool(pane.get("virtual")
                                                  or other.get("virtual")))
        self.panel.render()

    @staticmethod
    def _pane_root(pane: dict):
        """The directory a pane's rows are named relative to: the search root on a
        virtual pane, the pane's own directory otherwise.

        Only the compare's path-match option reads this, and each side brings its
        own — which is what makes the option mean what it looks like it means. A
        directory listing of ``/a`` and a search rooted at ``/a`` then agree on
        ``x.txt`` for a hit sitting in ``/a``, and disagree on ``sub/x.txt`` for
        one a level down, exactly as the two panes show them."""
        virtual = pane.get("virtual")
        return virtual["root"] if virtual else pane.get("path")

    @staticmethod
    def _pane_attrs(pane: dict) -> dict:
        """``{str(path): attrs}`` for everything a pane last listed — the
        :mod:`xefm.dir_scan` records ``apply_listing`` kept, handed to the compare
        engine so it answers is_dir/size/mtime without touching the filesystem.

        The snapshot is taken before the filename filter, so it covers every
        displayed row and then some. Empty when the pane has no snapshot (nothing
        listed yet, or the listing failed); the engine then reads per file, which
        is what it always did.

        These are the same attributes the pane's own size and date columns are
        drawn from, so a comparison now agrees with what the user is looking at —
        and carries that display's staleness, which the file monitor and every
        re-listing already exist to clear."""
        entries = pane.get("_listing_entries")
        if not entries:
            return {}
        return {str(p): a for p, a in entries}

    def _compare_with_content(self, pane: dict, other: dict, criteria) -> None:
        """Content-comparison path: reads files, so it runs on the task worker with
        a cancellable progress dialog. Snapshots the pane feeds and their attributes
        up front (the worker must not touch the panel) and applies the result on the
        main thread."""
        current_files = list(pane["files"])
        other_files = list(other["files"])
        current_attrs = self._pane_attrs(pane)
        other_attrs = self._pane_attrs(other)
        current_root = self._pane_root(pane)
        other_root = self._pane_root(other)
        task = Task(_tr.label("task.comparing_contents"), config=self.config, kind="compare",
                    exclusive=False)

        def run(t: Task) -> dict:
            prog = t.progress
            prog.start_operation(OperationType.COPY, len(current_files),
                                 description="Comparing")
            prog.update_operation_total(len(current_files))  # leave the counting phase
            processed = [0]

            def advance(entry) -> None:
                processed[0] += 1
                prog.update_progress(entry.name, processed[0])

            result = compute_compare_selection(
                current_files, other_files, criteria,
                current_attrs=current_attrs, other_attrs=other_attrs,
                current_root=current_root, other_root=other_root,
                checkpoint=t.checkpoint, on_advance=advance)
            return {"result": result, "cancelled": t.cancelled()}

        def on_done(res: dict) -> None:
            if res.get("cancelled"):
                self.log_info(_tr.message("log.compare_with_content.compare_select_cancelled"))
            elif res.get("result") is not None:
                self._apply_compare_result(pane, criteria, res["result"])
            self.panel.render()

        self.tasks.submit(task, self.panel, run=run, on_done=on_done)

    def _apply_compare_result(self, pane: dict, criteria, result) -> None:
        """Fold the compared selection into the pane (replace or add) and log a
        file/dir summary."""
        if criteria.mode == "replace":
            pane["selected_files"] = set(result.paths)
        else:
            pane["selected_files"].update(result.paths)

        if result.total == 0:
            self.log_info(_tr.message("log.apply_compare_result.compare_select_no_matching_items"))
            return
        parts = []
        if result.files:
            parts.append(_tr.label("log.compare.files_one" if result.files == 1 else
                                   "log.compare.files_many", count=result.files))
        if result.dirs:
            parts.append(_tr.label("log.compare.dirs_one" if result.dirs == 1 else
                                   "log.compare.dirs_many", count=result.dirs))
        what = (_tr.label("log.compare.and", first=parts[0], second=parts[1])
                if len(parts) == 2 else "".join(parts))
        n = result.total
        if criteria.mode == "replace":
            self.log_info(_tr.message("log.compare.selected_one" if n == 1 else
                                      "log.compare.selected_many", count=n, what=what))
        else:
            self.log_info(_tr.message("log.compare.added_one" if n == 1 else
                                      "log.compare.added_many", count=n, what=what))

    #: Help layout: (section title, [(action, description)]). Only actions the
    #: PuiKit port actually handles are listed, so the help never promises a
    #: feature that isn't wired yet.
    _HELP_SECTIONS = (
        (_ids.title("help.section.navigation"), (
            ("cursor_up", _ids.action("help.cursor_up")),
            ("cursor_down", _ids.action("help.cursor_down")),
            ("page_up", _ids.action("help.page_up")),
            ("page_down", _ids.action("help.page_down")),
            ("cursor_top", _ids.action("help.cursor_top")),
            ("cursor_bottom", _ids.action("help.cursor_bottom")),
            ("open_item", _ids.action("help.open_item")),
            ("go_parent", _ids.action("help.go_parent")),
            ("go_root", _ids.action("help.go_root")),
            ("switch_pane", _ids.action("help.switch_pane")),
            ("quick_view", _ids.action("help.quick_view")),
            ("tasks", _ids.action("help.tasks")),
            ("find_similar", _ids.action("help.find_similar")),
            ("similar_scans", _ids.action("help.similar_scans")),
            ("new_tab", _ids.action("help.new_tab")),
            ("open_in_new_tab", _ids.action("help.open_in_new_tab")),
            ("close_tab", _ids.action("help.close_tab")),
            ("next_tab", _ids.action("help.next_tab")),
            ("prev_tab", _ids.action("help.prev_tab")),
            ("nav_left", _ids.action("help.nav_left")),
            ("nav_right", _ids.action("help.nav_right")),
            ("favorites", _ids.action("help.favorites")),
            ("add_favorite", _ids.action("help.add_favorite")),
            ("context_menu", _ids.action("help.context_menu")),
            ("context_menu_dir", _ids.action("help.context_menu_dir")),
            ("jump_to_path", _ids.action("help.jump_to_path")),
            ("drives", _ids.action("help.drives")),
            ("history", _ids.action("help.history")),
            ("go_back", _ids.action("help.go_back")),
            ("go_forward", _ids.action("help.go_forward")),
            ("flat_view", _ids.action("help.flat_view")),
            ("open_list_from_clipboard", _ids.action("help.open_list_from_clipboard")),
            ("open_list_from_command", _ids.action("help.open_list_from_command")),
            ("open_list_from_file", _ids.action("help.open_list_from_file")),
            ("sync_current_to_other", _ids.action("help.sync_current_to_other")),
            ("sync_other_to_current", _ids.action("help.sync_other_to_current")),
        )),
        (_ids.title("help.section.selection"), (
            ("toggle_select_down", _ids.action("help.toggle_select_down")),
            ("select_range", _ids.action("help.select_range")),
            ("selection_mode", _ids.action("help.selection_mode")),
            ("toggle_select_files", _ids.action("help.toggle_select_files")),
            ("toggle_select_items", _ids.action("help.toggle_select_items")),
            ("select_all", _ids.action("help.select_all")),
            ("unselect_all", _ids.action("help.unselect_all")),
            ("select_by_pattern", _ids.action("help.select_by_pattern")),
            ("unselect_by_pattern", _ids.action("help.unselect_by_pattern")),
            ("select_same_extension", _ids.action("help.select_same_extension")),
            ("cursor_next_selected", _ids.action("help.cursor_next_selected")),
            ("cursor_prev_selected", _ids.action("help.cursor_prev_selected")),
            ("compare_selection", _ids.action("help.compare_selection")),
        )),
        (_ids.title("help.section.file_operations"), (
            ("create_directory", _ids.action("help.create_directory")),
            ("create_file", _ids.action("help.create_file")),
            ("create_from_template", _ids.action("help.create_from_template")),
            ("rename", _ids.action("help.rename")),
            ("rename_in_editor", _ids.action("help.rename_in_editor")),
            ("copy_files", _ids.action("help.copy_files")),
            ("clipboard_copy", _ids.action("help.clipboard_copy")),
            ("clipboard_cut", _ids.action("help.clipboard_cut")),
            ("clipboard_paste", _ids.action("help.clipboard_paste")),
            ("clipboard_show", _ids.action("help.clipboard_show")),
            ("clipboard_clear", _ids.action("help.clipboard_clear")),
            ("copy_names", _ids.action("help.copy_names")),
            ("copy_paths", _ids.action("help.copy_paths")),
            ("move_files", _ids.action("help.move_files")),
            ("copy_files_to", _ids.action("help.copy_files_to")),
            ("move_files_to", _ids.action("help.move_files_to")),
            ("delete_files", _ids.action("help.delete_files.recycle_bin")
             if sys.platform == "win32" else _ids.action("help.delete_files")),
            ("delete_permanently", _ids.action("help.delete_permanently")),
            ("create_archive", _ids.action("help.create_archive")),
            ("extract_archive", _ids.action("help.extract_archive")),
            ("file_details", _ids.action("help.file_details")),
            ("show_file_users", _ids.action("help.show_file_users")),
            ("edit_files", _ids.action("help.edit_files")),
            ("subshell", _ids.action("help.subshell")),
            ("new_shell", _ids.action("help.new_shell")),
            ("switch_screen", _ids.action("help.switch_screen")),
            ("next_screen", _ids.action("help.next_screen")),
            ("prev_screen", _ids.action("help.prev_screen")),
            ("move_screen_left", _ids.action("help.move_screen_left")),
            ("move_screen_right", _ids.action("help.move_screen_right")),
            ("screens", _ids.action("help.screens")),
            ("open_with_os", _ids.action("help.open_with_os")),
            ("open_with", _ids.action("help.open_with")),
            ("share_files", _ids.action("help.share_files")),
            ("reveal_in_os", _ids.action("help.reveal_in_os")),
            ("programs", _ids.action("help.programs")),
        )),
        (_ids.title("help.section.search"), (
            ("isearch", _ids.action("help.isearch")),
            ("filter", _ids.action("help.filter")),
            ("clear_filter", _ids.action("help.clear_filter")),
            ("find_files", _ids.action("help.find_files")),
            ("find_in_files", _ids.action("help.find_in_files")),
            ("index_search", _ids.action("help.index_search")),
            ("options", _ids.action("help.options")),
        )),
        (_ids.title("help.section.incremental_search"), (
            ("isearch.next_match", _ids.action("help.isearch.next_match")),
            ("isearch.prev_match", _ids.action("help.isearch.prev_match")),
            ("isearch.toggle_select_down", _ids.action("help.isearch.toggle_select_down")),
            ("isearch.select_matches", _ids.action("help.isearch.select_matches")),
            ("isearch.accept", _ids.action("help.isearch.accept")),
            ("isearch.cancel", _ids.action("help.isearch.cancel")),
        )),
        (_ids.title("help.section.view"), (
            ("view_file", _ids.action("help.view_file")),
            ("diff_files", _ids.action("help.diff_files")),
            ("toggle_hidden", _ids.action("help.toggle_hidden")),
            ("toggle_color_scheme", _ids.action("help.toggle_color_scheme")),
            ("increase_font_size", _ids.action("help.increase_font_size")),
            ("decrease_font_size", _ids.action("help.decrease_font_size")),
            ("reset_font_size", _ids.action("help.reset_font_size")),
            ("swap_displays", _ids.action("help.swap_displays")),
            ("sort", _ids.action("help.sort")),
            ("quick_sort_name", _ids.action("help.quick_sort_name")),
            ("quick_sort_size", _ids.action("help.quick_sort_size")),
            ("quick_sort_date", _ids.action("help.quick_sort_date")),
            ("quick_sort_ext", _ids.action("help.quick_sort_ext")),
        )),
        (_ids.title("help.section.log_pane"), (
            ("scroll_log_up", _ids.action("help.scroll_log_up")),
            ("scroll_log_down", _ids.action("help.scroll_log_down")),
            ("scroll_log_page_up", _ids.action("help.scroll_log_page_up")),
            ("scroll_log_page_down", _ids.action("help.scroll_log_page_down")),
            ("adjust_log_up", _ids.action("help.adjust_log_up")),
            ("adjust_log_down", _ids.action("help.adjust_log_down")),
            ("reset_log_height", _ids.action("help.reset_log_height")),
            ("copy_log_selection", _ids.action("help.copy_log_selection")),
            ("copy_log_all", _ids.action("help.copy_log_all")),
        )),
        (_ids.title("help.section.other"), (
            ("menu", _ids.action("help.menu")),
            ("command_palette", _ids.action("help.command_palette")),
            ("edit_config", _ids.action("help.edit_config")),
            ("reload_config", _ids.action("help.reload_config")),
            ("install_extension", _ids.action("help.install_extension")),
            ("extensions", _ids.action("help.extensions")),
            ("check_extension_updates", _ids.action("help.check_extension_updates")),
            ("sync_python_packages", _ids.action("help.sync_python_packages")),
            ("open_documentation", _ids.action("help.open_documentation")),
            ("release_notes", _ids.action("help.release_notes")),
            ("report_issue", _ids.action("help.report_issue")),
            ("check_for_updates", _ids.action("help.check_for_updates")),
            ("about", _ids.action("help.about")),
            ("help", _ids.action("help.help")),
            ("quit", _ids.action("help.quit")),
        )),
    )

    #: Rows of :data:`_HELP_SECTIONS` that only some frontends can honor, each
    #: mapped to the test for "this one can". The help is one table for two
    #: frontends, and an action the running one refuses is worse than a missing
    #: row: ``menu`` answers nothing once an OS menu bar has taken the menu
    #: over. It stays in the sections above — it is a real action, and the
    #: *other* frontend lists it — so the filter lives here rather than as a
    #: branch in the table. (``subshell`` used to be gated too, until desktop
    #: mode learned to open it in an external terminal — #472.)
    #:
    #: The menu bar is asked about itself, not the backend about its
    #: capabilities: which menus a platform has is PuiKit's business, and XeFM
    #: only wants to know whether the key it would print does anything.
    _BACKEND_GATED = {
        "menu": lambda self: self.menu_bar.takes_activation_key,
        # A terminal draws in its own font (View > Font Size is not there).
        "increase_font_size": lambda self: self._fonts_adjustable(),
        "decrease_font_size": lambda self: self._fonts_adjustable(),
        "reset_font_size": lambda self: self._fonts_adjustable(),
        # Terminal sessions are the desktop app's (terminal mode hands its
        # terminal over, #900); in terminal mode the screens are the AI
        # agent conversations XeFM draws (#959).
        "screens": lambda self: self._has_screens(),
        "switch_screen": lambda self: self._has_screens(),
        "next_screen": lambda self: self._has_screens(),
        "prev_screen": lambda self: self._has_screens(),
        "move_screen_left": lambda self: self._has_screens(),
        "move_screen_right": lambda self: self._has_screens(),
        "new_shell": lambda self: not in_terminal(),
        "setup_gamepad": lambda self: self._has_gamepad(),
        # What the platform has to offer (#1155: Android has none of these).
        # The menu, the help and the palette all leave it out.
        "reveal_in_os": lambda self: _has_os_file_manager(),
        "share_files": lambda self: self._can_share(),
        "index_search": lambda self: os_index.engine() is not None,
        "connect_server": lambda self: _has_network_mount(),
    }

    def _help_entries(self, entries):
        """``entries`` minus the rows this backend cannot perform."""
        return [(action, desc) for action, desc in entries
                if action not in self._BACKEND_GATED
                or self._BACKEND_GATED[action](self)]

    def _keys_label(self, action: str) -> str:
        """Comma-joined, display-formatted key(s) bound to ``action`` ("—" if
        unbound), for the help dialog and the tips.

        The ``filer`` context answers first, so a name the file list also owns
        shows what the file list will do with the key. Falling through to the
        other contexts is what lets a surface-qualified name resolve at all —
        the help's isearch section (``isearch.select_matches``) and the tips,
        which talk about the viewers too (``{key:image_viewer.next}``), would
        otherwise render every one of those as "—"."""
        for context in (_ctx.FILER,) + _ctx.CONTEXTS:
            keys, _ = self.keys.get_keys_for_action(action, context)
            if keys:
                return ", ".join(self.keys.format_key_for_display(k) for k in keys)
        return UNBOUND_KEYS

    def _help_keys_cell(self, action: str) -> str:
        """The help's Key(s) cell for ``action``, as Markdown: each key as
        code, and a gamepad button followed by "button" - "`Backspace`, `B`
        button" - since a button shown by its letter reads as the keyboard's
        letter key otherwise (the B *key* is add_favorite). Empty when
        nothing binds it. Contexts as in :meth:`_keys_label`."""
        from xefm.keymaps import gamepad
        for context in (_ctx.FILER,) + _ctx.CONTEXTS:
            bound, _ = self.keys.get_keys_for_action(action, context)
            if bound:
                break
        cells = []
        for k in bound:
            code = "`" + self.keys.format_key_for_display(k).replace("|", "\\|") + "`"
            cells.append(_tr.label("tips.ref.buttons", buttons=code)
                         if gamepad.is_button(k) else code)
        return ", ".join(cells)

    def _tip_reference(self, action: str) -> str:
        """How a tip names ``action`` (a ``{key:...}`` placeholder), as
        Markdown: its keyboard keys, the gamepad buttons bound to it where a
        gamepad can be used, and where it is in the menu bar - "`Space` key /
        `West` button and `Select ▸ Toggle Selection` in menu bar". The menu
        bar is how to reach an action with no key, and with a gamepad (SELECT
        opens it); an action in none of them reads "—", as in the help."""
        from xefm.keymaps import gamepad
        from xefm.menu_when import path_to
        bound: list[str] = []
        for context in (_ctx.FILER,) + _ctx.CONTEXTS:
            bound, _ = self.keys.get_keys_for_action(action, context)
            if bound:
                break
        fmt = self.keys.format_key_for_display
        keys = [fmt(k) for k in bound if not gamepad.is_button(k)]
        buttons = [fmt(k) for k in bound if gamepad.is_button(k)] if self._has_gamepad() else []
        inputs = []
        if keys:
            inputs.append(_tr.label("tips.ref.keys", keys=", ".join(f"`{k}`" for k in keys)))
        if buttons:
            inputs.append(_tr.label("tips.ref.buttons",
                                    buttons=", ".join(f"`{b}`" for b in buttons)))
        path = path_to(self.menu_bar.menu, action)
        menu = _tr.label("tips.ref.menu", path="`" + " ▸ ".join(path) + "`") if path else ""
        said = " / ".join(inputs)
        if said and menu:
            return _tr.label("tips.ref.both", inputs=said, menu=menu)
        return said or menu or f"`{UNBOUND_KEYS}`"

    def show_help(self) -> None:
        """A scrollable key-binding reference, built live from the port's keymap.

        A row whose action has details links to its page
        (:meth:`_action_link`): click it, or Tab to it and press Enter, and the
        page opens over the help; Esc returns to the help where it was."""
        show_markdown(self.panel, self._help_markdown(), title=_tr.title("help"),
                      on_link=self._follow_action_link)
        self.panel.render()

    def _action_link(self, name: str, text: str) -> str:
        """``text`` as a link to action ``name``'s page, when there is a page
        worth opening — the action has details beyond the line already in the
        row; otherwise ``text`` unchanged. Only the file list's actions (and the
        shared ones) carry details, so a viewer's row stays plain."""
        action = _action_registry.resolve(_ctx.FILER, name)
        if action is None or not action.details:
            return text
        label = text.replace("[", "\\[").replace("]", "\\]")
        return f"[{label}]({_ACTION_LINK}{quote(name, safe='')})"

    def _follow_action_link(self, url: str) -> bool:
        """The Help dialog's link handler: an ``xefm-action:`` link opens that
        action's page over the help; any other link is declined, so PuiKit opens
        it the usual way (a browser, or the clipboard in a terminal)."""
        if not url.startswith(_ACTION_LINK):
            return False
        name = unquote(url[len(_ACTION_LINK):])
        action = _action_registry.resolve(_ctx.FILER, name)
        if action is None:
            self.log_warning(_tr.message("log.follow_action_link.no_action_named", name=name))
        else:
            # Over the dialog the link is in — the topmost layer, since only it
            # takes events — so the page is inset and dims the help behind it.
            help_dialog = self.panel._layers[-1].widget if self.panel.has_layers else None
            show_markdown(self.panel, self._action_page(action), title=name,
                          over=help_dialog)
        self.panel.render()
        return True

    # --- command palette (#550) ---------------------------------------------

    def show_command_palette(self) -> None:
        """Every action in a searchable picker, run on Enter.

        Built on the shared ``FilterListDialog`` so it matches the way every
        other picker does (tokens ANDed, Migemo), with three of its opt-in
        hooks: the key each action is bound to as a right-hand column, its
        one-line description under the list, and a help page on F1
        (``describe_list_item``).

        Over the file list the rows are the actions it can run - the
        ``filer`` context's own, the inherited ``common`` ones, and the
        config's ``ACTIONS``. Over a viewer or the terminal (#900) they are what
        that surface runs - its own actions and the app-wide ones it takes
        (xefm.surface_actions) - and never a file-list action, which would act
        on panes hidden behind it."""
        surface = self._palette_surface()
        if surface is not None:
            # Over a viewer or the terminal: what that surface runs, and nothing
            # else - a file-list action would act on panes the user cannot see.
            names = surface.palette_actions()
            rows = [a for a in _action_registry.actions(surface.palette_context)
                    if a.name in names and a.name != "command_palette"]
            own = {a.name for a in rows}
        else:
            rows = self._palette_actions()
            own = set()

        # Over a session, only the keys that work there: a key the terminal
        # leaves to its program, or the conversation to its message field,
        # would read as a shortcut that does nothing (#1019).
        takes = getattr(surface, "takes_key", None) if surface is not None else None

        def keys(action) -> str:
            ctx = surface.palette_context if action.name in own else _ctx.FILER
            found, _ = self.keys.get_keys_for_action(action.name, ctx)
            if takes is not None:
                found = [k for k in found if takes(k, action.name)]
            return ", ".join(self.keys.format_key_for_display(k) for k in found)

        # Which touch bar a run from here puts in its recent slots, read now:
        # by the time a row is chosen the palette is the screen's top layer.
        bar = self._touch_bar_name()

        def accept(action) -> None:
            self._reached(action.name, bar=bar)
            if action.name in own:
                surface.run_action(action.name)
                self.panel.render()
            else:
                self._menu(action.name)

        # Over the surface it was opened from: a child of it in the layer tree.
        with self._over_top_layer():
            show_filter_list(
                self.panel, rows, title=_tr.title("command_palette"),
                to_label=lambda a: a.name,
                to_right=keys,
                to_detail=self._action_description,
                to_help=self._action_page,
                on_accept=accept, z=70)
        self.panel.render()

    def _run_app_action(self, name: str) -> None:
        """Run an app-wide action for the surface on top (xefm.surface_actions).
        A dialog it opens is pushed under that surface in the layer tree, so it
        comes up over it (a viewer is z 80 in its screen, a dialog 70) and
        goes away with it."""
        with self._over_top_layer():
            self.dispatch(name)
        self.panel.render()

    @contextlib.contextmanager
    def _over_top_layer(self):
        """Inside, a layer pushed without a parent goes under the topmost
        layer shown - a viewer, the terminal - so it comes up over it and goes
        with it. Afterwards they go to the screen on now again (which what ran
        inside may have changed)."""
        from xefm.screen_strip import top_surface
        surface = top_surface(self.panel)
        if surface is not None:
            self.panel.set_default_layer_parent(surface)
        try:
            yield
        finally:
            if surface is not None and self.panel.default_layer_parent is surface:
                self.panel.set_default_layer_parent(self._screens.current.group)

    def _app_action_available(self, name: str) -> bool:
        """Whether this app runs ``name`` here: it has a handler, and the
        frontend does not refuse it (the text size is desktop-only)."""
        if name not in self._filer_handlers():
            return False
        gate = self._BACKEND_GATED.get(name)
        return gate is None or gate(self)

    def _on_back(self) -> None:
        """The platform's Back button (Android): close what is on top - a
        dialog, a menu, a viewer, the incremental search - as Escape would.
        On the file list it ends selection mode (#1155). On the file list or a
        session's screen (a terminal, an agent chat) there is nothing else to
        close, so it is the system's Back: the window
        hides and XeFM keeps running, as an Android app does at its root."""
        from puikit import Event
        from xefm.screen_strip import top_surface
        if self.panel.has_layers:
            top = top_surface(self.panel)
            transient = getattr(top, "palette_context", None) not in (_ctx.TERMINAL, _ctx.AGENT_CHAT)
        else:
            leaf = self.panel.focused_leaf()
            transient = bool(getattr(leaf, "wants_text_input", False))
        if transient:
            self.on_event(Event(EventType.KEY, key="escape"))
        elif not self.panel.has_layers and self.selecting(self.active_pane()):
            # Selection mode is on top of the file list (#1155): Back ends
            # it, keeping the marks, as its done button does.
            self._end_selection(self.active_pane())
            self.panel.render()
        else:
            self.backend.main_window.hide()

    def _apply_main_layout(self) -> None:
        """Lay the main window out: the menu bar, the tab strip, the panes
        over the log, the status bar. While a control panel holds the chrome
        (:meth:`move_chrome_to_control_panel`), the menu bar and the tab strip
        are left out: they are on the panel. While the log is on the Activity
        screen (``LOG_PLACEMENT``), the panes have the window to themselves,
        and that screen, while it is on, shows the tasks over the log in their
        place."""
        screens = self.__dict__.get("_screens")
        if screens is not None and screens.activity is not None:
            if screens.current is screens.activity:
                # A split's own hints reach no slot - only its items' do - so
                # each item names the content surface itself; without it the
                # screen has no fill at all, black under a light theme's ink.
                content = VSplit(Item(self.activity_tasks, size="content", hints=_CONTENT_HINTS),
                                 Item(self.log, weight=1, hints=_CONTENT_HINTS),
                                 divider="subtle")
            else:
                content = self.pane_splitter
        else:
            content = self.content_splitter
        self.panel.set_layout(
            VSplit(
                # The MenuBar self-sizes via "content": a 1-row strip in the terminal,
                # zero height on macOS (it installs the native bar instead), so
                # no row branch. Without "content" the item would flex and eat
                # half the window. It carries no divider after it — when it
                # collapses to 0 height (macOS), a divider here would float at the
                # very top — so the subtle divider lives on the nested split below,
                # only between the content and the status bar.
                *([Item(self.menu_bar, size="content", hints={"surface": "header"})]
                  if not self._chrome_elsewhere else []),
                # Zero high without a session: no row branch here either. It
                # stays here with a control panel too: on two screens the
                # menu bar goes to the panel, the tabs stay over the panes
                # (L1 / R1 step through them).
                Item(self.window_tabs, size="content"),
                Item(
                    VSplit(
                        # ``reveal_mode: transparent`` drops the content surface fill
                        # entirely whenever a wallpaper (the cube) is present — so the
                        # file / log panes show it at full strength at any ``opacity``,
                        # even 1 — while the chrome bars (header / footer / status)
                        # keep their opacity-dissolved fill (``opacity`` tunes those).
                        Item(content, weight=1, hints=_CONTENT_HINTS),
                        # "content" (not size=1): the status bar measures itself a
                        # touch taller to pad its hints up from the window's bottom.
                        # On two screens it is at the bottom of the control panel's.
                        *([Item(self.status, size="content", hints={"surface": "status"})]
                          if not self._chrome_elsewhere else []),
                        divider="subtle",
                    ),
                    weight=1,
                ),
            ),
        )

        # The new layout's containers start without focus: down to the
        # active pane's list again (_sync_active).
        _focus_down(self.panel, self._active_view())

    def _wants_stacked_panes(self) -> bool:
        """Whether the panes go one above the other (PANE_ARRANGEMENT):
        ``'stacked'``, ``'side_by_side'``, or ``'auto'`` - stacked while the
        window is taller than it is wide, as a phone held upright, where two
        panes side by side would leave each a handful of columns."""
        setting = getattr(self.config, "PANE_ARRANGEMENT", "side_by_side")
        if setting == "stacked":
            return True
        if setting != "auto":
            return False
        sw, sh = panel_size(self.panel)
        bw, bh = getattr(self.backend, "base_pixel_size", (1.0, 2.0))
        return sh * bh > sw * bw

    def _arrange_panes(self) -> bool:
        """Put the panes side by side or one above the other, as
        :meth:`_wants_stacked_panes` says; True when that changed (the caller
        lays the window out again). The splitter keeps its panes and its
        fraction - the left pane is the upper one when stacked."""
        stacked = self._wants_stacked_panes()
        if stacked == self._stacked:
            return False
        self._stacked = stacked
        old = self.pane_splitter
        self.pane_splitter = Splitter(
            old.first, old.second,
            orientation="vertical" if stacked else "horizontal",
            fraction=old.fraction,
            min_first=4 if stacked else 10, min_second=4 if stacked else 10,
        )
        self.content_splitter.first = self.pane_splitter
        return True

    def move_chrome_to_control_panel(self, on: bool = True, keyboard_button=None) -> None:
        """A control panel (XeFM Pocket's bottom screen) takes the menu bar's
        place, and with ``LOG_PLACEMENT = 'auto'`` the log goes on the
        Activity screen; the status bar keeps only what is happening, not
        keyboard hints. The tab strip stays at the top of this window, where
        L1 / R1 step through it. ``on=False`` puts them back.

        With a ``keyboard_button`` (one touch screen, shared with the panes)
        the menu bar stays at the top of this window too, the button at the
        status bar's right end showing the panel's keyboard."""
        button = keyboard_button if on else None
        if self._panel_attached == on and self._keyboard_button is button:
            return
        self._panel_attached = on
        self._chrome_elsewhere = on and button is None
        self._keyboard_button = button
        # One touch screen: the bar taller; with a panel its entries carry
        # icons (_menu_bar_icons), here or on the panel's bar.
        from xefm.control_panel import TOUCH_MENU_HEIGHT
        self.menu_bar.height = TOUCH_MENU_HEIGHT if button is not None else None
        self.menu_bar.set_menu(self._build_menu())
        self._sync_touch_bars()
        self.status.invalidate()
        self._sync_activity_screen()
        self.panel.render()

    def _sync_touch_bars(self) -> None:
        """On a touch device the status bars are inputs (xefm.hint_bar): taller,
        their hints buttons, and on one touch screen the control panel's
        keyboard button at their right end."""
        from xefm.hint_bar import Touch, set_touch
        caps = getattr(self.backend, "capabilities", None)
        if caps is None or not caps.supports("touch"):
            set_touch(None)
            return
        from xefm.control_panel import TOUCH_BAR_HEIGHT
        set_touch(Touch(height=TOUCH_BAR_HEIGHT, keyboard=self._keyboard_button,
                        show_keys=self._keyboard_in_hand, elsewhere=self._chrome_elsewhere))

    #: Whether a control panel holds the menu bar's place (two screens).
    _chrome_elsewhere = False
    #: Whether a control panel is open (touch: the log on the Activity screen,
    #: the status line without key hints) - holding the bars or not.
    _panel_attached = False
    #: The control panel's keyboard button, beside the menu bar (one screen).
    _keyboard_button = None

    def _sync_activity_screen(self) -> None:
        """Open or close the Activity screen as ``LOG_PLACEMENT`` now says
        (at start, when the control panel opens or closes, on a config
        reload), and lay the window out for it."""
        from xefm import activity_view
        screens = self.__dict__.get("_screens")
        if screens is None:
            return
        if activity_view.wanted(self.config, self._panel_attached):
            screens.add_activity()
        elif screens.activity is not None:
            screens.remove_activity()
            self.activity_unread = 0
            self.activity_unread_level = None
        self._apply_main_layout()

    def _activity_on(self) -> bool:
        """Whether the Activity screen is the one on."""
        screens = self.__dict__.get("_screens")
        return screens is not None and screens.activity is not None \
            and screens.current is screens.activity

    #: Seconds an error or warning stays on the status line while the log is
    #: out of view on the Activity screen.
    _ALERT_SECONDS = 5.0

    def _log_alert(self, line: str, level: str = "error") -> None:
        """An error or warning (``level``) reached the log. While the log is on
        the Activity screen and another screen is on, the status line shows it
        for a while and the Activity tab is marked until that screen comes on,
        both in the level's colour - the tab's in the worst level unseen."""
        screens = self.__dict__.get("_screens")
        if screens is None or screens.activity is None or self._activity_on():
            return
        self._alert_text = line.strip()
        self._alert_level = level
        self._alert_until = time.monotonic() + self._ALERT_SECONDS
        self.activity_unread += 1
        if level == "error" or self.activity_unread_level is None:
            self.activity_unread_level = level
        self.panel.call_later(self._ALERT_SECONDS + 0.1, self.panel.render)

    def open_ssh_session(self, host: str):
        """``ssh host`` in a terminal session of its own (a host from
        ``~/.ssh/config``, picked by ``ssh_session``)."""
        if not self._terminal_ready():
            return None
        _command, env = self._shell_launch()
        return self._start_session(["ssh", host], cwd=None, env=env, name=host,
                                   named=True, shell=False)

    def ssh_session(self) -> None:
        """``ssh_session``: a host from ``~/.ssh/config``, picked, opened with
        ``ssh`` in a terminal session of its own."""
        from xefm.ssh_config import SSHConfigParser
        if not self._terminal_ready():
            return
        try:
            hosts = [h for h in SSHConfigParser().parse() if not any(c in h for c in "*?!")]
        except Exception as e:
            getLogger("SSH").warning(f"Reading ~/.ssh/config failed: {e}")
            hosts = []
        if not hosts:
            self.log_info(_tr.message("log.ssh_session.no_hosts"))
            self._explain_no_ssh_hosts()
            self.panel.render()
            return

        def picked(index) -> None:
            if index is not None:
                self.open_ssh_session(hosts[index])
            self.panel.render()
        self._user_ctx.choose(_tr.title("dlg.ssh_session"), hosts, on_result=picked)
        self.panel.render()

    #: The ``~/.ssh/config`` entry the no-hosts dialog shows, to copy.
    _SSH_HOST_EXAMPLE = ("Host myserver\n"
                         "    HostName server.example.com\n"
                         "    User me\n")

    def _explain_no_ssh_hosts(self) -> None:
        """Say why ``ssh_session`` offers nothing, and how to add a host: a
        log line alone goes unseen where the log is on the Activity tab
        (XeFM Pocket), and the user asked for something."""
        from xefm.user_api import md_code_block
        path = os.path.expanduser("~/.ssh/config")
        menu = str(_tr.menu("tools.ssh_session")).rstrip(".…")
        body = str(_tr.message("ssh_session.no_hosts.body", menu=menu, path=path))
        show_markdown(self.panel, body + "\n\n" + md_code_block(self._SSH_HOST_EXAMPLE),
                      title=_tr.title("dlg.ssh_session.no_hosts"))

    # --- shared storage on Android (#1155) -------------------------------------

    #: Seconds between looks at whether All files access was given, while it
    #: is not: the setting is another app's page, and nothing says when the
    #: user comes back from it.
    _STORAGE_RECHECK = 2.0

    def _check_storage_access(self, at_launch: bool = False) -> bool:
        """Note whether XeFM may read Android's shared storage, and watch
        for the answer to change. At launch, without it, explain and offer
        the setting; True when that dialog opened. Elsewhere (None) nothing
        happens."""
        from xefm import android_storage
        access = android_storage.all_files_access()
        before = self.__dict__.get("_storage_access")
        self._storage_access = access
        if access is False:
            if at_launch:
                getLogger("Storage").warning("No all files access: shared storage is out of reach")
            self.panel.call_later(self._STORAGE_RECHECK, self._check_storage_access)
            if at_launch:
                self._explain_storage_access()
                return True
        elif access and before is False:
            # Given in the setting: the panes read their folders again.
            getLogger("Storage").info("All files access given; reading the panes again")
            self._relist_both()
            self.panel.render()
        return False

    def _storage_notice(self, path: str) -> str | None:
        """What an empty pane on shared storage says while XeFM may not read
        it (FilePane.empty_notice), instead of "(empty)"."""
        if self.__dict__.get("_storage_access") is not False:
            return None
        from xefm import android_storage
        if not android_storage.is_shared(path):
            return None
        return str(_tr.label("file_pane.no_storage_access"))

    def _explain_storage_access(self) -> None:
        """Say why shared storage looks empty, and offer the system setting
        that opens it."""
        from xefm import android_storage

        def answered(label) -> None:
            if _i18n.is_button(label, "dlg.storage_access.open"):
                android_storage.open_settings()

        show_message_box(self.panel, _tr.message("storage_access.body"),
                         title=_tr.title("dlg.storage_access"),
                         buttons=(_tr.button("dlg.storage_access.open"),
                                  _tr.button("dlg.storage_access.later")),
                         default=0, cancel=1, on_result=answered, markdown=True)
        self.panel.render()

    def show_ssh_key(self) -> None:
        """``show_ssh_key``: the public key a server needs (made first, with
        ``ssh-keygen``, when there is none), shown and put on the clipboard."""
        home = os.path.expanduser("~")
        key = os.path.join(home, ".ssh", "id_ed25519")
        if not os.path.exists(key + ".pub"):
            try:
                os.makedirs(os.path.dirname(key), mode=0o700, exist_ok=True)
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key],
                               check=True, capture_output=True, timeout=30)
                getLogger("SSH").info(f"Made an SSH key: {key}")
            except (OSError, subprocess.SubprocessError) as e:
                getLogger("SSH").error(f"Making an SSH key failed: {e}")
                return
        try:
            with open(key + ".pub", encoding="utf-8") as f:
                public = f.read().strip()
        except OSError as e:
            getLogger("SSH").error(f"Reading the SSH key failed: {e}")
            return
        self.backend.set_clipboard(public)
        show_message_box(self.panel,
                         _tr.message("dlg.ssh_key", path=key + ".pub", key=public),
                         title=_tr.title("dlg.ssh_key"), buttons=(_tr.button("dlg.ssh_key.ok"),),
                         markdown=True)
        self.panel.render()

    def _on_task_event(self, event: str, task) -> None:
        """A task started on a thread or ended. While one runs the platform is
        told work is under way (Android keeps the app alive out of sight);
        one that ends while the window is hidden is announced with a
        notification."""
        backend = self.backend
        if event == "started":
            self._work_tokens[task.id] = backend.begin_background_work(task.title.rstrip("… "))
            return
        if task.id not in self._work_tokens:
            return
        backend.end_background_work(self._work_tokens.pop(task.id))
        if backend.main_window.is_visible():
            return
        from xefm.task import TaskStatus
        outcome = {TaskStatus.FAILED: _ids.label("notify.task.failed"),
                   TaskStatus.CANCELLED: _ids.label("notify.task.cancelled")}.get(
                       task.status, _ids.label("notify.task.done"))
        backend.post_notification(task.title.rstrip("… "), _tr.label(outcome))

    def _bottom_edge_room(self, _ctx=None, status_in_window: bool = True) -> float:
        """The room along the screen's bottom (xefm.screen_edge) for the
        lowest bar of this window: the status bar while it is here
        (``status_in_window``), else - the status bar on the control panel's
        screen - the pane footers."""
        if status_in_window == self._chrome_elsewhere:
            return 0.0
        return screen_edge.room(self.backend)[1]

    def _where_text(self) -> str:
        """Where you are, for the status line while a control panel holds the
        chrome: the screen on now and its folder."""
        session = self.status._session_on_screen()
        if session is not None:
            return session.full_label
        if self._activity_on():
            return _tr.label("screens.activity_tab")
        path = self.active_pane()["path"]
        return f"{_tr.label('screens.files_tab')} · {path}"

    def _alert_on_status(self) -> str | None:
        if getattr(self, "_alert_text", None) and time.monotonic() < self._alert_until:
            return self._alert_text
        return None

    def _alert_color(self) -> tuple:
        """The colour of the alert on the status line: its level's."""
        return self._ALERT_COLORS[getattr(self, "_alert_level", "error")]

    #: The worst level among the alerts the Activity screen holds unseen
    #: (``warning`` / ``error``), None while there is none.
    activity_unread_level = None

    def _palette_surface(self):
        """The viewer or terminal on top, when it can tell the palette what it
        does (``palette_context`` / ``palette_actions`` / ``run_action``) - not
        the chrome a session's screen draws over its view (#1019)."""
        from xefm.screen_strip import top_surface
        if not self.panel.has_layers:
            # The Activity screen's base: the log and the window's actions,
            # never the panes' hidden behind it.
            return self._activity_surface if self._activity_on() else None
        top = top_surface(self.panel)
        return top if hasattr(top, "palette_actions") else None

    def _palette_actions(self) -> list:
        """The rows the palette offers, in registry order (which is the order
        the help dialog reads in, grouped by what the actions do).

        A built-in needs a handler in this app to be runnable, and an action
        the running frontend refuses (``_BACKEND_GATED``) is left out for the
        same reason the help leaves it out. The palette itself is left out
        too — opening it from inside it would only stack a second one."""
        from xefm import agent_skills, agents
        # Skills written since the config was loaded are listed too: the
        # folder is read each time the palette opens.
        agent_skills.register_actions()
        skills_off = agents.turned_off(self.config)
        handlers = self._filer_handlers()
        rows = []
        for action in _action_registry.actions(_ctx.FILER):
            name = action.name
            if name == "command_palette":
                continue
            if action.source == agent_skills.SOURCE and skills_off:
                continue
            if action.func is None and name not in handlers:
                continue
            gate = self._BACKEND_GATED.get(name)
            if gate is not None and not gate(self):
                continue
            rows.append(action)
        return rows

    def _palette_keys(self, action) -> str:
        """The palette's right-hand column: the key(s) bound to ``action`` in the
        file list, or nothing — an empty column reads as "no key" at a glance,
        where a dash on half the rows would be noise."""
        keys, _ = self.keys.get_keys_for_action(action.name, _ctx.FILER)
        return ", ".join(self.keys.format_key_for_display(k) for k in keys)

    def _action_page(self, action) -> str:
        """One action's help page: what it does, its keys, what it needs, and
        the details where the action has some (a built-in's ``Action.details``,
        the body of a user action's docstring).

        Shared by the two surfaces that explain an action — the command
        palette (F1 on a row) and the Help dialog (a row's link) — and owned
        by neither: the page is the action's, built from the registry."""
        paragraphs = [self._action_description(action) or action.name]
        if action.details:
            # A built-in's explanation is in [details] by its name (#882); a
            # language without it shows the English. A user action's is its own.
            builtin = (action.source == "builtin"
                       and _tr.english("details", action.name) == action.details)
            paragraphs.append(_tr.details(action.name) if builtin else action.details)
        # The facts as labelled lines in one paragraph, joined by hard breaks:
        # a list would hang a lone bullet off the common case, which has only
        # the keys to state. The name is not repeated — it is the title.
        keys = self._palette_keys(action)
        facts = [_tr.label("action_page.keys", keys=keys) if keys else
                 _tr.message("action_page.no_keys")]
        if action.resolved_selection() == "required":
            facts.append(_tr.message("action_page.needs_selection"))
        elif action.resolved_selection() == "none":
            facts.append(_tr.message("action_page.only_without_selection"))
        if action.is_user:
            facts.append(_tr.label("action_page.defined_in", origin=self._action_origin(action)))
        elif action.func is not None:  # a skill (xefm.agent_skills)
            facts.append(_tr.label("action_page.defined_in_skills"))
        if action.aliases:
            old = ", ".join(f"`{a}`" for a in action.aliases)
            facts.append(_tr.label("action_page.formerly", names=old))
        paragraphs.append("\\\n".join(facts))
        return "\n\n".join(paragraphs)

    def _action_origin(self, action) -> str:
        """Where a user action came from, for its help page: the extension
        package that placed it in ``ACTIONS``, or config.py. Both register
        with ``source == "user"``; the extension loader's report is what tells
        them apart (#709) — and it is the user's first clue which package to
        update or disable when the action misbehaves."""
        report = getattr(config_manager, "extension_report", None)
        owner = report.owners.get(("ACTIONS", action.name)) if report else None
        if owner is None:
            return _tr.label("action_page.origin_config")
        manifest = next((m for m in report.loaded if m.id == owner), None)
        if manifest is None:
            return _tr.label("action_page.origin_extension_id", id=owner)
        return _tr.label("action_page.origin_extension", name=manifest.name, id=owner,
                         version=manifest.version)

    def _help_markdown(self) -> str:
        """The help dialog's whole body.

        Each section renders as a Markdown heading over a two-column table
        (Key(s) / Action), so bindings align in a real column and the section
        titles stand out. Each action ends with its own name (``cursor_up``) —
        what ``KEY_BINDINGS`` and ``ctx.invoke`` take, so a key can be rebound
        without looking the name up elsewhere.

        Split from :meth:`show_help` so the content can be built — and checked —
        without a panel to push it onto."""
        from xefm.const import VERSION
        lines = ["# XeFM", _tr.label("help.version", version=VERSION), ""]
        lines += self._help_markers_section()
        # The built-in sections hold IDs (#882); the config's and the skills'
        # sections are written in their author's words.
        sections = [(_tr.title(title), [(action, _tr.action(desc)) for action, desc in entries])
                    for title, entries in self._HELP_SECTIONS]
        sections += list(self._user_help_sections())
        header = (f"| {_tr.label('help.column.keys')} | "
                  f"{_tr.label('help.column.action')} |")
        for title, entries in sections:
            rows = self._help_entries(entries)
            if not rows:
                continue
            lines += [f"## {title}", "", header, "| --- | --- |"]
            for action, desc in rows:
                # Only a real binding is set as code. An unbound action's "—" in
                # the same code style reads as a key you could press — and next
                # to reset_log_height, whose binding *is* an underscore, the two
                # are a glyph apart.
                keys = self._help_keys_cell(action) or UNBOUND_KEYS
                # The name rides in the action's cell rather than a column of
                # its own: at 80 columns a third column breaks
                # toggle_select_in_place mid-word, while here the whole name
                # moves down a line.
                lines.append(f"| {keys} | {self._action_link(action, desc)} "
                             f"· `{action}` |")
            lines.append("")
        lines.append(self._archive_help_section())
        return "\n".join(lines)

    def _help_markers_section(self) -> list[str]:
        """The legend (#789): what the marks and extra columns in the active
        pane mean, first in Help because they are what is on screen. Only the
        extras active in this tab; nothing at all when there are none.

        Each mark is the extra's own format run on each value it declares, so
        the legend shows what the pane draws. Help is Markdown, which has no
        color, so a mark's color is named beside it."""
        from xefm.user_api import EntryInfo   # imported here: user_api imports us
        sample = lambda: EntryInfo(Path("."))   # noqa: E731
        if getattr(self, "pm", None) is None:
            return []                       # built without panes (tests)
        out = []
        for extra in layouts.active_extras(self.active_pane()):
            rows = layouts.glyphs(extra, sample)
            columns = [attributes.get(c.column.attr) for c in extra.columns]
            columns = [attributes.shown_label(a) for a in columns if a is not None]
            if not rows and not columns:
                continue
            def side(m):
                target = _tr.label("help.markers.name") if m.on == "name" else m.on
                return (_tr.label("help.markers.before", target=target)
                        if m.marker.side == "before"
                        else _tr.label("help.markers.after", target=target))
            place = ", ".join(side(m) for m in extra.markers)
            label = _builtin_label(_EXTRA_MENU_IDS, extra.name, extra.label, extra.source)
            out.append(f"**{label}**" + (" — " + _tr.label("help.markers.marks", place=place)
                                          if place else ""))
            out.append("")
            # A list, not a table: kept short, so the key list's links are
            # still on the first screen, where Tab and Shift-Tab start.
            for cells, meaning in rows:
                mark = "".join(c.text for c in cells)
                colors = {c.color for c in cells if c.color is not None}
                color = f" {', '.join(sorted(map(str, colors)))}" if colors else ""
                out.append(f"- `{mark}`{color} — {meaning}")
            if rows:
                out.append("")
            if columns:
                out += [_tr.label("help.markers.column", columns=", ".join(columns)), ""]
        if not out:
            return []
        return [f"## {_tr.title('help.section.markers')}", ""] + out

    def _archive_help_section(self) -> str:
        """The archive formats *this run* supports, as a closing help section.

        Generated rather than written down, because neither list is fixed: what
        libarchive contributes depends on the library that loaded, and
        ``.tar.zst`` on the Python version. A list kept anywhere else would drift
        the moment either changed.

        This is also where the loaded library is named. A bug report needs that
        and it used to be an info line at every startup, which was more than the
        normal case deserved — here it is one dialog away instead, and only when
        someone goes looking."""
        creatable = {label for _sfx, label in self._writable_formats()}
        lines = [f"## {_tr.title('help.section.archive_formats')}", "",
                 f"| {_tr.label('help.column.format')} | {_tr.label('help.column.extensions')} "
                 f"| {_tr.label('help.column.create')} |", "| --- | --- | --- |"]
        yes = _tr.label("help.yes")
        for fmt in archive_readable_formats():
            extensions = " ".join(f"`{sfx}`" for sfx in fmt.suffixes)
            lines.append(f"| {fmt.description or fmt.label} | {extensions} | "
                         f"{yes if fmt.label in creatable else '—'} |")
        lines += ["", self._libarchive_help_line(), ""]
        return "\n".join(lines)

    @staticmethod
    def _libarchive_help_line() -> str:
        """One sentence naming the libarchive behind the formats above, or saying
        why there is none. The formats it would add are named in the negative
        case so the sentence is useful to someone who does not know what
        libarchive is for."""
        try:
            from xefm.archive_libarchive import libarchive_info
            info = libarchive_info()
        except Exception as exc:  # noqa: BLE001 — the binding is optional
            return _tr.message("help.libarchive_missing", reason=exc)
        if not info.available:
            return _tr.message("help.libarchive_missing", reason=info.error)
        return _tr.message("help.libarchive_using", details=info.details,
                           path=info.library_path)

    def _user_help_sections(self) -> tuple:
        """The config's own actions as a final help section, or nothing when it
        defines none. A user who binds a key deserves to find it in the same
        place as every built-in one; the description is the action's docstring
        summary (or an explicit ``description`` entry)."""
        from xefm import agent_skills
        user = _action_registry.user_actions(_ctx.FILER)
        skills = [a for a in _action_registry.actions(_ctx.FILER)
                  if a.source == agent_skills.SOURCE]
        sections = []
        if user:
            sections.append((_tr.title("help.section.your_actions"),
                             tuple((a.name, a.description) for a in user)))
        if skills:
            sections.append((_tr.title("help.section.your_skills"),
                             tuple((a.name, a.details or a.description) for a in skills)))
        return tuple(sections)

    @staticmethod
    def _about_text(notices: bool = False) -> str:
        """The About box body: name, version, the Python it runs on, and project URL (mirrors the legacy
        About dialog's content; its cosmetic Matrix-rain background is answered
        now by the theme's arriving-text effect, not a background animation).

        Written as Markdown: the trailing backslash is a hard line break keeping
        name, version and Python on their own rows, and the URL sits in its own paragraph
        so it renders as a real clickable link on every backend — the desktop
        About showed it as inert text while the terminal auto-linked it (#307).
        With ``notices``, a last paragraph links to the app's third-party
        notices (:meth:`_third_party_notices`), which ``show_about`` opens."""
        from xefm.const import VERSION, GITHUB_URL
        text = (f"XeFM — a dual-pane file manager for desktop and terminal\\\n"
                f"Version {VERSION}\\\n"
                f"{XeFMApp._system_text()}\\\n"
                f"{XeFMApp._python_text()}\n\n"
                f"{GITHUB_URL}")
        if notices:
            text += f"\n\n[Third-party notices]({XeFMApp._NOTICES_LINK})"
        return text

    #: The About box's link to the third-party notices: an href of XeFM's own,
    #: which ``show_about``'s ``on_link`` keeps from the browser.
    _NOTICES_LINK = "xefm:third-party-notices"

    @staticmethod
    def _third_party_notices(package_dir: str | None = None) -> str | None:
        """The THIRD_PARTY_NOTICES.txt an app build ships, or None (a pip
        install or a checkout, which bundle nothing). Every build puts it near
        the ``xefm`` package: inside it in the Android app (Chaquopy extracts
        only the package's own files), beside it in the macOS bundle
        (Resources/), one level further up in the Windows bundle (``app/xefm``
        under the bundle root). ``package_dir`` stands in for the package's
        directory in tests."""
        if package_dir is None:
            package_dir = os.path.dirname(os.path.abspath(__file__))
        parent = os.path.dirname(package_dir)
        for folder in (package_dir, parent, os.path.dirname(parent)):
            path = os.path.join(folder, "THIRD_PARTY_NOTICES.txt")
            if os.path.isfile(path):
                return path
        return None

    @staticmethod
    def _system_text(platform_name: str | None = None, android: object = None) -> str:
        """The system XeFM runs on, for the About box - what a bug report
        needs and a user cannot easily look up on a handheld: on Android the
        release, the API level and the device (``Android 15 (API 35) -
        Retroid Pocket Duo``). The arguments stand in for the running system
        in tests."""
        if platform_name is None:
            platform_name = sys.platform
        try:
            if platform_name == "android":
                info = android if android is not None else platform.android_ver()
                maker, model = info.manufacturer or "", info.model or ""
                # The model often carries the maker's name already.
                if model.lower().startswith(maker.lower()):
                    maker = ""
                device = " ".join(p for p in (maker, model) if p)
                text = f"Android {info.release} (API {info.api_level})"
                if info.is_emulator:
                    device = f"{device} emulator".strip()
                return f"{text} - {device}" if device else text
            if platform_name == "darwin":
                return f"macOS {platform.mac_ver()[0]}"
            if platform_name == "win32":
                return f"Windows {platform.release()} ({platform.version()})"
            return f"{platform.system()} {platform.release()}"
        except Exception as e:  # noqa: BLE001 - the box opens whatever the system says
            getLogger("Main").warning(f"Reading the system version failed: {e}")
            return platform.platform(terse=True)

    @staticmethod
    def _python_text(version: str | None = None, free_threaded: bool | None = None,
                     gil: bool | None = None, arch: str | None = None) -> str:
        """The Python XeFM runs on, for the About box: its version, the CPU
        architecture it was built for, and whether the GIL is off - what tells
        a free-threaded app build from one that is not, and an x64 Python
        running emulated on an ARM machine from a native one. A free-threaded
        build can still run with the GIL on (an extension module that does not
        support running without it turns it back on, as does ``PYTHON_GIL=1``),
        so build and state are both told. The arguments stand in for the
        running interpreter in tests."""
        if version is None:
            version = platform.python_version()
        if arch is None:
            arch = XeFMApp._python_arch()
        if free_threaded is None:
            free_threaded = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))
        if gil is None:
            gil = getattr(sys, "_is_gil_enabled", lambda: True)()
        if not free_threaded:
            state = "GIL on"
        elif gil:
            state = "free-threaded build, GIL on"
        else:
            state = "free-threaded, GIL off"
        arch = f" {arch}" if arch else ""
        return f"Python {version}{arch} ({state})"

    # The spellings each OS reports, to the one name a user knows the CPU by.
    _ARCH_NAMES = {
        "amd64": "x64", "x86_64": "x64", "x64": "x64",
        "arm64": "arm64", "aarch64": "arm64",
        "win32": "x86", "x86": "x86", "i386": "x86", "i686": "x86",
    }

    @staticmethod
    def _python_arch(platform_tag: str | None = None, machine: str | None = None) -> str:
        """The CPU architecture the running Python was built for: ``x64``,
        ``arm64``, ``x86``, or the OS's own word for anything else.

        On Windows that is the interpreter's build tag (``win-amd64``,
        ``win-arm64``, ``win32``), not ``platform.machine()``: an x64 Python
        emulated on an ARM64 machine must say x64, and the build tag is fixed
        when the interpreter is built. Elsewhere ``platform.machine()`` already
        names the process's architecture (``x86_64`` under Rosetta), where the
        build tag can be ``universal2``. The arguments stand in for the
        running interpreter in tests."""
        if platform_tag is None:
            platform_tag = sysconfig.get_platform()
        if platform_tag.startswith("win"):
            raw = platform_tag.split("-", 1)[-1]
        else:
            raw = machine if machine is not None else platform.machine()
        return XeFMApp._ARCH_NAMES.get(raw.lower(), raw)

    def swap_displays(self) -> None:
        """On a device with two displays: the files go to the other one and
        the control panel follows to the one they left (xefm/screen_layout.py).
        Kept for the next start."""
        from xefm import screen_layout
        if not screen_layout.swap(self):
            self.log_info(_tr.message("log.swap_displays.only_one_display"))

    def show_about(self) -> None:
        """The About box.

        Deliberately a plain call: under a theme carrying a ``text_effect``
        (Sci-Fi) the body decodes into place because the box *appeared*, and
        under every other theme it opens plainly. That is the whole point of the
        text-animation system — the effect is theme data, so no call site in XeFM
        asks for it or knows it exists.

        ``markdown=True`` so the project URL is a real link — clickable on the
        desktop backends, not just auto-detected by the terminal (#307).
        """
        ok = _tr.button("dlg.show_about.button.ok")
        notices = self._third_party_notices()
        box = None

        def on_link(url: str) -> bool:
            if url != self._NOTICES_LINK:
                return False
            box.press(ok)
            # Read-only: the built-in viewer, full window, on every backend.
            show_text_viewer(self.panel, Path(notices))
            self.panel.render()
            return True

        extra = {"on_link": on_link} if notices is not None else {}
        box = show_message_box(self.panel, self._about_text(notices is not None),
                               title=_tr.title("dlg.show_about.title"), icon="info",
                               buttons=(ok,), markdown=True, **extra)
        self.panel.render()

    # --- Help: links out and Check for Updates (xefm/updates.py) -----------

    def _open_link(self, url: str, what: str) -> None:
        """Open ``url`` in the browser. A terminal backend cannot launch one,
        so PuiKit copies the link instead and the log says where it went."""
        if self.panel.open_url(url):
            self.log_info(_tr.message("log.open_link.opened_in_the_browser", what=what))
        else:
            self.log_info(_tr.message("log.open_link.copied_the_link_to_to_the_clipboard", what=what, url=url))
        self.panel.render()

    def open_documentation(self) -> None:
        self._open_link(updates.DOCS_URL, "the XeFM documentation")

    def open_release_notes(self) -> None:
        from xefm.const import VERSION
        self._open_link(updates.release_notes_url(VERSION), f"the XeFM {VERSION} release notes")

    def report_issue(self) -> None:
        """Open the bug report form with the version, install, OS and terminal
        filled in. Nothing is sent: the user sees and edits the form in the
        browser, and the log is theirs to paste."""
        terminal = "" if not in_terminal() else updates.terminal_description()
        url = updates.issue_url(terminal=terminal, python=self._python_text())
        self._open_link(url, "a new XeFM bug report")

    #: Set while Check for Updates is asking PyPI.
    _update_check_busy = False

    def check_for_updates(self) -> None:
        """Ask PyPI for a newer XeFM, on a worker thread, and say what to do
        about it. Only when the user asks: XeFM never looks on its own."""
        if not updates.offers_update_check():
            if updates.install_kind() == "android":
                self.log_info(_tr.message("log.check_for_updates.xefm_pocket_is_updated_as_an_app_not_by_"))
            else:
                self.log_info(_tr.message("log.check_for_updates.the_microsoft_store_keeps_this_xefm_up_t"))
            return
        if self._update_check_busy:
            self.log_info(_tr.message("log.check_for_updates.check_for_updates_is_already_running"))
            return
        self._update_check_busy = True
        self.log_info(_tr.message("log.check_for_updates.checking_for_a_newer_xefm"))

        def worker() -> None:
            try:
                outcome = updates.check_for_updates()
            except Exception as e:  # noqa: BLE001 - reported in the dialog
                outcome = e
            self._call_later(lambda: self._show_update_check(outcome))

        threading.Thread(target=worker, name="xefm-update-check", daemon=True).start()
        self.panel.render()

    def _show_update_check(self, outcome) -> None:
        self._update_check_busy = False
        if isinstance(outcome, Exception):
            self.log_error(_tr.message("log.show_update_check.check_for_updates_failed", outcome=outcome))
            show_message_box(self.panel, _tr.message("dlg.show_update_check.message", outcome=outcome),
                             title=_tr.title("dlg.show_update_check.title2"), icon="warning")
            self.panel.render()
            return
        if not outcome.available:
            self.log_info(_tr.message("log.show_update_check.xefm_is_the_latest_version", current=outcome.current))
            show_message_box(self.panel, _tr.message("dlg.show_update_check.message2", current=outcome.current),
                             title=_tr.title("dlg.show_update_check.title3"), icon="info")
            self.panel.render()
            return
        self.log_info(_tr.message("log.show_update_check.xefm_is_available_this_is", latest=outcome.latest, current=outcome.current))
        body = (f"XeFM **{outcome.latest}** is available. This is {outcome.current}.\n\n"
                + updates.upgrade_instructions(outcome.kind, outcome.latest))

        def answered(label: str) -> None:
            if _i18n.is_button(label, "dlg.show_update_check.button.release_notes"):
                self._open_link(updates.release_notes_url(outcome.latest),
                                f"the XeFM {outcome.latest} release notes")

        show_message_box(self.panel, body, title=_tr.title("dlg.show_update_check.title"), icon="info",
                         buttons=(_tr.button("dlg.show_update_check.button.release_notes"), _tr.button("dlg.show_update_check.button.close")), default=0, cancel=1,
                         markdown=True, on_result=answered)
        self.panel.render()

    def show_tips(self) -> None:
        """The Tip of the Day dialog (Help menu, and once a day at startup),
        opened at the next unseen tip in the persisted rotation. The dialog's
        "Don't show tips at startup" checkbox arrives reflecting the current
        setting, so opening from the menu and unchecking it re-enables the
        startup tips."""
        try:
            index = int(self.state_manager.get_state(_TIPS_INDEX_KEY, 0))
        except Exception:
            index = 0
        try:
            dont_show = not self.state_manager.get_state(_TIPS_ENABLED_KEY, True)
        except Exception:
            dont_show = False
        show_tips_dialog(self.panel, index=index, dont_show=dont_show,
                         resolve=self._keys_label, on_result=self._tips_closed,
                         rotation=self._tip_rotation(), reference=self._tip_reference)
        self.panel.render()

    #: What :data:`xefm.tips.NEEDS` names, as the question this XeFM answers
    #: for each - the way its menus decide whether the feature is there.
    _TIP_NEEDS = {
        "os_file_manager": lambda self: _has_os_file_manager(),
        # As Go > Connect to Server decides (the cheap test, not netmount's).
        "network_mount": lambda self: _has_network_mount(),
        "cli": lambda self: updates.has_cli(),
        "os_index": lambda self: os_index.engine() is not None,
        "tags": lambda self: tags.store_for(self.active_pane()["path"]) is not None,
        "agents": lambda self: self._agent_installed(),
        "downloads": lambda self: updates.fetches_code(),
        "log_pane": lambda self: getattr(self.__dict__.get("_screens"), "activity", None) is None,
        "touch": lambda self: self.backend.capabilities.supports("touch"),
        "gamepad": lambda self: self._has_gamepad(),
        "two_screens": lambda self: len(self._touch_screens()) >= 2,
    }

    def _tip_rotation(self) -> list[int]:
        """The tips worth showing here (:func:`xefm.tips.rotation`). A need
        nobody answers for, or a question that fails, leaves its tip out."""
        def has(need: str) -> bool:
            check = self._TIP_NEEDS.get(need)
            if check is None:
                return False
            try:
                return bool(check(self))
            except Exception as e:  # noqa: BLE001 - a tip never breaks the dialog
                getLogger("Main").warning(f"Tip need {need!r} could not be checked: {e}")
                return False
        return tip_rotation(has)

    def _touch_screens(self) -> tuple:
        from xefm import control_panel
        return control_panel.touch_screens(self.backend)

    def _tips_closed(self, index: int, dont_show: bool) -> None:
        """Persist the tips rotation as the dialog closes: the rotation resumes
        after the last tip *viewed* (browsing with ←/→ advances it), and the
        checkbox decides the startup dialog. Silent and best-effort — a state
        write must never break closing a dialog."""
        try:
            self.state_manager.set_state(_TIPS_INDEX_KEY, (index + 1) % tip_count())
            self.state_manager.set_state(_TIPS_ENABLED_KEY, not dont_show)
        except Exception:
            pass

    def _maybe_show_startup_tip(self) -> None:
        """Show the Tip of the Day on the first launch of the day, unless the
        user opted out. The shown-today marker is written before the dialog
        opens, so a same-day relaunch stays quiet either way."""
        from datetime import date
        try:
            if not self.state_manager.get_state(_TIPS_ENABLED_KEY, True):
                return
            today = date.today().isoformat()
            if self.state_manager.get_state(_TIPS_LAST_SHOWN_KEY) == today:
                return
            self.state_manager.set_state(_TIPS_LAST_SHOWN_KEY, today)
        except Exception:
            return
        self.show_tips()

    def _show_context_menu(self, pane_name: str, index: int, x: float, y: float) -> None:
        """Right-click in a pane: activate it, then pop a context menu at the
        pointer (native on macOS, a widget popup in the terminal). On a row,
        that row becomes the cursor and gets the item menu; below the last row
        (``index`` -1) the click is on the directory, and gets its menu."""
        self.pm.active_pane = pane_name
        self._sync_active()
        pane = self.active_pane()
        if 0 <= index < len(pane["files"]):
            pane["focused_index"] = index
            menu = self._tracked_menu(self._item_context_menu(pane))
        else:
            menu = self._tracked_menu(self._dir_context_menu(pane))
        # Render *before* the menu opens: a native menu holds the UI thread
        # until it closes, so a render after it showed the cursor on the
        # clicked row only once the menu was gone — while it was open nothing
        # said which row it was for.
        self.panel.render()
        self.panel.popup_menu(menu, x, y)
        self.panel.render()

    def _active_view(self):
        return self.left_view if self.pm.active_pane == "left" else self.right_view

    def context_menu(self) -> None:
        """The item context menu from the keyboard ('/', the Menu key), opened
        just under the cursor row — what a right-click on that row opens. An
        empty pane has no row to talk about, so it gets the directory's menu."""
        pane = self.active_pane()
        if not pane["files"]:
            self.context_menu_dir()
            return
        x, y = self._active_view().menu_anchor(pane["focused_index"])
        self.panel.popup_menu(self._tracked_menu(self._item_context_menu(pane)), x, y)
        self.panel.render()

    def context_menu_dir(self) -> None:
        """The directory context menu from the keyboard ('?', Shift + the Menu
        key), hanging from the pane's path bar — what a right-click below the
        last row opens."""
        x, y = self._headers[self.pm.active_pane].menu_anchor()
        self.panel.popup_menu(self._tracked_menu(self._dir_context_menu(self.active_pane())), x, y)
        self.panel.render()

    def _item_context_menu(self, pane: dict) -> Menu:
        """The menu for the row under the cursor (and the selection, for the
        operations that take one)."""
        entry = self._focused_entry()
        selected = entry is not None and str(entry) in pane["selected_files"]
        return Menu(
            MenuItem(_tr.menu("context.item.open"), on_select=lambda: self._menu("open_item")),
            MenuItem(_tr.menu("context.item.view_file"), on_select=self.view_file, action="view_file", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.open_with"), on_select=self.open_with, action="open_with", enabled=entry is not None),
            *([MenuItem(_tr.menu("context.item.share"), on_select=self.share_files, action="share_files",
                        enabled=entry is not None)] if self._can_share() else []),
            MenuItem(_tr.menu("context.item.deselect") if selected else _tr.menu("context.item.select"),
                     on_select=self._toggle_select_in_place),
            SEPARATOR,
            MenuItem(_tr.menu("context.item.rename"), on_select=self.rename, action="rename", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.duplicate"), on_select=self.duplicate_files, action="duplicate_files", enabled=entry is not None),
            SEPARATOR,
            MenuItem(_tr.menu("context.item.copy_to_other_pane"), on_select=self.copy_files, action="copy_files", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.move_to_other_pane"), on_select=self.move_files, action="move_files", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.copy_to"), on_select=self.copy_files_to, action="copy_files_to", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.move_to"), on_select=self.move_files_to, action="move_files_to", enabled=entry is not None),
            MenuItem(_tr.menu("context.item.move_to_recycle_bin") if sys.platform == "win32"
                     else _tr.menu("context.item.move_to_trash"), on_select=self.delete_files, action="delete_files",
                     enabled=entry is not None),
            MenuItem(_tr.menu("context.item.delete_permanently"), on_select=self.delete_permanently, action="delete_permanently",
                     enabled=entry is not None),
            MenuItem(_tr.menu("context.item.programs_using_it"), on_select=self.show_file_users, action="show_file_users",
                     enabled=entry is not None),
            SEPARATOR,
            MenuItem(_tr.menu("context.item.copy_names"), on_select=self.copy_names_to_clipboard, action="copy_names",
                     enabled=entry is not None),
            MenuItem(_tr.menu("context.item.copy_full_paths"), on_select=self.copy_paths_to_clipboard, action="copy_paths",
                     enabled=entry is not None),
            MenuItem(_tr.menu("context.item.open_as_list"), on_select=lambda: self._menu("open_list_from_file"),
                     enabled=entry is not None),
            *self._user_menu_items("context"),
            SEPARATOR,
            MenuItem(_tr.menu("context.item.add_to_favorites"), on_select=self._add_cursor_favorite,
                     enabled=entry is not None),
            SEPARATOR,
            MenuItem(_tr.menu("context.item.show_hidden_files"), on_select=lambda: self._menu("toggle_hidden"),
                     checked=lambda: self.flm.show_hidden),
        )

    def _dir_context_menu(self, pane: dict) -> Menu:
        """The menu for the directory the pane is showing. A search-results
        pane has no directory of its own, so the items about one are disabled
        there; what is left (sorting, hidden files) still applies to its rows."""
        has_dir = not pane.get("virtual")
        local = has_dir and self._is_local(pane["path"])
        return Menu(
            MenuItem(_tr.menu("context.dir.new_directory"), on_select=self.create_directory, action="create_directory", enabled=has_dir),
            MenuItem(_tr.menu("context.dir.new_file"), on_select=self.create_file, action="create_file", enabled=has_dir),
            MenuItem(_tr.menu("context.dir.new_from_template"), on_select=self.create_from_template, action="create_from_template",
                     enabled=has_dir),
            SEPARATOR,
            MenuItem(_tr.menu("context.dir.add_to_favorites"),
                     on_select=lambda: self._name_favorite(pane["path"], False),
                     enabled=has_dir),
            MenuItem(_tr.menu("context.dir.copy_full_path"), on_select=lambda: self._copy_dir_path(pane),
                     enabled=has_dir),
            MenuItem(_file_manager_open_label(),
                     on_select=lambda: self._open_dir_in_os(pane), enabled=local),
            MenuItem(_tr.menu("context.dir.subshell_here"),
                     on_select=self.new_shell if not in_terminal() else self.subshell,
                     enabled=local),
            # What keeps this folder (or the volume, at its root) busy (#916).
            MenuItem(_tr.menu("context.dir.programs_using_it"),
                     on_select=lambda: self.show_file_users([pane["path"]]),
                     enabled=local and not self._is_archive(pane["path"])),
            SEPARATOR,
            MenuItem(_tr.menu("context.dir.sort"), on_select=self.show_sort_menu, action="sort"),
            MenuItem(_tr.menu("context.dir.show_hidden_files"), on_select=lambda: self._menu("toggle_hidden"),
                     checked=lambda: self.flm.show_hidden),
        )

    def _copy_dir_path(self, pane: dict) -> None:
        self._set_text_clipboard(str(pane["path"]))
        self.log_info(_tr.message("log.copy_dir_path.copied_path_to_clipboard", path=pane['path']))

    def _open_dir_in_os(self, pane: dict) -> None:
        """Open the pane's directory in the OS file manager (Finder / Explorer
        / the desktop's own)."""
        path = str(pane["path"])
        system = platform.system()
        try:
            if system == "Darwin":
                subprocess.run(["open", path], check=True)
            elif system == "Windows":
                os.startfile(path)
            else:
                self._xdg_open(path)
        except Exception as exc:
            self.log_error(_tr.message("log.open_dir_in_os.failed_to_open", path=path, exc=exc))
        else:
            self.log_info(_tr.message("log.open_dir_in_os.opened_in_the_file_manager", path=path))

    def _start_drag(self, pane_name: str, index: int, event) -> None:
        """A file row was dragged out: export it (or the whole selection, when the
        dragged row is part of it) as a native OS file drag, so it can be dropped
        onto Finder or another app. Local files only — a remote / archive entry
        has no OS file URL to hand over. On a backend without a drag source (the
        TUI), ``panel.begin_file_drag`` copies the paths to the clipboard instead;
        the caller never branches."""
        pane = self.pane(pane_name)
        files = pane["files"]
        if not (0 <= index < len(files)):
            return
        dragged = files[index]
        selected = pane["selected_files"]
        if selected and str(dragged) in selected:
            # Dragging any selected row carries the whole selection, in list order.
            entries = [f for f in files if str(f) in selected]
        else:
            entries = [dragged]
        paths = [str(f) for f in entries if self._is_local(f)]
        if not paths:
            self.log_warning(_tr.message("log.start_drag.only_local_files_can_be_dragged_out"))
            return
        # Remember which pane this drag came from *before* starting the session:
        # the TUI clipboard fallback fires on_complete synchronously, which would
        # otherwise clear the source right after we set it (see _on_drag_complete).
        self._drag_source_pane = pane_name
        self._drag_cancelled_in_place = False
        self.panel.begin_file_drag(
            paths, event=event, operations=("copy", "move"),
            on_complete=lambda op: self._on_drag_complete(paths, op),
        )

    def _on_drag_complete(self, paths: list[str], operation: str) -> None:
        """Log the outcome once a drag-out session ends. PuiKit never deletes the
        originals (only ``copy`` is offered), so this is purely informational; a
        cancelled drop reports ``"none"`` and is ignored, as is a drag released in
        place on its own pane (the OS still ends it as ``copy``, but ``_on_drop``
        already cancelled the no-op — #230)."""
        # The session is over; forget its source pane so a later external drop
        # (no drag of ours in flight) is never mistaken for a released-in-place one.
        cancelled_in_place = self._drag_cancelled_in_place
        self._drag_source_pane = None
        self._drag_cancelled_in_place = False
        if cancelled_in_place:
            return
        if operation and operation != "none":
            n = len(paths)
            self.log_info(_tr.message("log.drag.out_move_one" if n == 1 else "log.drag.out_move_many", count=n) if operation == "move"
                          else _tr.message("log.drag.out_copy_one" if n == 1 else "log.drag.out_copy_many", count=n))
            if operation == "move":
                # The receiver moved them (Finder does the move itself), so the
                # source listing is stale.
                self._relist(self.pm.left_pane)
                self._relist(self.pm.right_pane)

    def _on_drop(self, pane_name: str, index: int, paths: list,
                 operation: str | None = None) -> None:
        """Files were dropped onto a pane — from another app (Finder, an
        editor) or from the other pane: copy or move them into the drop target.

        ``operation`` is what the platform's drag modifiers asked for
        (:mod:`puikit` reports it: Command/Shift moves, Option/Ctrl copies).
        With none held, the platform default applies: a move when the files
        are on the same volume as the target, a copy otherwise — Finder's and
        Explorer's rule (#589). A link request is refused; XeFM does not make
        aliases. The target is the directory *row* under
        the drop when it is a folder (like Finder), otherwise the pane's own
        directory. Refuses read-only destinations (a browsed archive) and a
        search-results (virtual) pane, and skips any source already sitting in the
        destination so a drop back onto its own folder is a no-op, not a conflict
        prompt. Reuses the shared copy engine (confirm + conflict resolution +
        threaded progress)."""
        plan = self._drop_plan(pane_name, index, paths, operation)
        if plan["kind"] == "in_place":
            # Released back onto the pane the drag started from, over its own
            # directory: the files are already here, so cancel the drag
            # silently rather than reporting a no-op copy (#230). Flag it so
            # _on_drag_complete also drops its "Dragged … out" log.
            self._drag_cancelled_in_place = True
            return
        if plan["kind"] == "refuse":
            self.log_warning(plan["message"])
            return
        targets, dest_dir, operation = plan["targets"], plan["dest"], plan["operation"]
        verb = "Move" if operation == "move" else "Copy"

        def on_complete(result: dict) -> None:
            self._relist(self.pm.left_pane)
            self._relist(self.pm.right_pane)
            self._log_op_summary(verb, result)
            self._report_op_failures(verb, result)
            self.panel.render()

        run = self._fileops.move if operation == "move" else self._fileops.copy
        run(self.panel, targets, dest_dir, on_complete=on_complete, log=self.log_info)
        self.panel.render()

    # --- run -----------------------------------------------------------------

    def _drop_plan(self, pane_name: str, index: int, paths: list,
                   operation: str | None) -> dict:
        """What dropping ``paths`` at row ``index`` of a pane does — shared by
        the drop itself and the hover query that sets the cursor's badge, so
        the badge cannot promise one thing and the drop do another.

        ``{"kind": "do", "operation", "targets", "dest"}``, or
        ``{"kind": "refuse", "message"}``, or ``{"kind": "in_place"}`` for a
        drag released over the folder it came from."""
        pane = self.pane(pane_name)
        if pane.get("virtual"):
            return {"kind": "refuse",
                    "message": _tr.message("log.drop.refused_results")}
        if self._is_archive(pane["path"]):
            return {"kind": "refuse",
                    "message": _tr.message("log.drop.refused_archive")}
        dest_dir = pane["path"]
        files = pane["files"]
        if 0 <= index < len(files):
            entry = files[index]
            info = pane.get("file_info", {}).get(str(entry), {})
            is_dir = info.get("is_dir")
            if is_dir is None:
                try:
                    is_dir = entry.is_dir()
                except Exception:
                    is_dir = False
            if is_dir:
                dest_dir = entry  # drop onto a folder row targets that folder
        targets = [Path(p) for p in paths if str(Path(p).parent) != str(dest_dir)]
        if not targets:
            if pane_name == self._drag_source_pane:
                return {"kind": "in_place"}
            return {"kind": "refuse",
                    "message": _tr.message("log.drop.already_here")}
        if operation == "link":
            return {"kind": "refuse",
                    "message": _tr.message("log.drop.no_link")}
        if operation is None:
            operation = "move" if self._same_volume_cached(targets, dest_dir) else "copy"
        return {"kind": "do", "operation": operation, "targets": targets,
                "dest": dest_dir}

    def _same_volume_cached(self, targets: list, dest_dir) -> bool:
        """:func:`_same_volume`, remembered for the last question: the hover
        query asks it on every pointer move of a drag, with the same files."""
        key = (tuple(str(t) for t in targets), str(dest_dir))
        cached = getattr(self, "_same_volume_memo", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        answer = _same_volume(targets, dest_dir)
        self._same_volume_memo = (key, answer)
        return answer

    def _drop_effect(self, pane_name: str, index: int, paths: list,
                     operation: str | None) -> str:
        """The hover answer for the cursor's badge: what :meth:`_on_drop` would
        do here — "move", "copy", or "none" where it would refuse."""
        plan = self._drop_plan(pane_name, index, paths, operation)
        return plan["operation"] if plan["kind"] == "do" else "none"

    #: Positioned events routed to the widget under the pointer (the FilePanes own
    #: click + wheel/trackpad scroll and accept an OS FILE_DROP); keyboard uses
    #: XeFM's global keymap.
    _MOUSE = frozenset({
        EventType.MOUSE_DOWN, EventType.MOUSE_UP, EventType.MOUSE_CLICK,
        EventType.MOUSE_DRAG, EventType.MOUSE_SCROLL, EventType.FILE_DROP,
        EventType.FILE_DRAG_OVER,
        # A touch screen's long press (PuiKit 1.50); None before it.
        getattr(EventType, "CONTEXT_MENU", None),
    }) - {None}

    def _menu_mnemonic(self, event) -> bool:
        """Alt+letter opens the menu whose title starts with that letter
        (Alt+F → File, Alt+G → Go) — the desktop accelerator convention,
        brought to the terminal menu (#304). Tried only after the keymap had
        no binding for the chord, so a user's own Alt-<letter> bindings keep
        winning; a no-op on native-menu backends, where the OS bar owns Alt.
        With a menu already open, the modal popup handles Alt+letter itself
        (the layer branch above), jumping between the bar's menus."""
        key = event.key
        if (frozenset(event.modifiers or ()) == frozenset({"alt"})
                and isinstance(key, str) and len(key) == 1 and key.isalpha()):
            return self.menu_bar.open_menu_mnemonic(key)
        return False

    def on_event(self, event) -> None:
        # A keymap question waiting for the file list: look again once this
        # event is handled - it may be the one that closed what was on top.
        if self.__dict__.get("_keymap_pending"):
            self._keymap_pending = False
            self.panel.call_later(0, self._maybe_ask_keymap_preset)
        # Flush any filesystem reloads that landed since the last frame, so user
        # input and idle ticks both surface them; render if a pane changed.
        if self._pump_monitoring():
            self.panel.render()
        if event.type is EventType.RESIZE:
            # A screen or a physical keyboard came or went; the keyboard may be
            # the first one, which asks for a keymap. With PANE_ARRANGEMENT
            # 'auto', a window turned upright stacks the panes.
            if self._arrange_panes():
                self._apply_main_layout()
            self._sync_menu_inputs()
            self._maybe_ask_keymap_preset()
            self.panel.render()
            return
        if event.type is EventType.MOUSE_MOVE:
            # Pointer movement only updates hover state — let the Splitters under
            # the cursor swap in their resize cursor (and drop it again on the way
            # out). Every backend emits these: the GUI ones, the Windows console,
            # and a POSIX terminal under PuiKit's all-motion tracking (unless
            # PUIKIT_VT_HOVER=0), so hover cues work in the TUI too.
            # The Panel says whether the move changed anything the last frame drew
            # from the pointer; redrawing the window for every move that did not
            # held the frame's time hostage to the mouse (the background stopped
            # while it moved).
            if self.panel.dispatch_event(event):
                self.panel.render()
            return
        # The gamepad setup reads the buttons themselves, before any widget
        # takes them as Enter or Escape.
        if self._gamepad_setup_event(event):
            return
        # quit_app (Cmd-Q, Alt-F4) is the window's close button as a key: it
        # works over a dialog or a viewer too, so it is answered before any
        # layer sees the key.
        if (event.type is EventType.KEY
                and self.keys.is_action_for_event(event, "quit_app", context=_ctx.FILER)):
            self.key_sequence.cancel()
            self._on_quit_request()
            return
        # A menu open on the control panel takes the keys: that window never
        # takes the keyboard, so they - and a gamepad's buttons - arrive here.
        control_panel = self.__dict__.get("_control_panel")
        if event.type is EventType.KEY and control_panel is not None and control_panel.menu_open:
            self.key_sequence.cancel()
            control_panel.menu_key(event)
            return
        # The platform's Back (Android): close what is on top, else leave.
        if event.type is EventType.KEY and event.key == "back" and not event.modifiers:
            self._on_back()
            return
        # The command palette opens over a viewer or the terminal too (#900),
        # by the key bound to it in that surface's context - offering the
        # surface's own actions first. The terminal takes it only on a chord a
        # terminal never receives.
        if event.type is EventType.KEY and self.panel.has_layers:
            surface = self._palette_surface()
            if (surface is not None
                    and self.keys.is_action_for_event(event, "command_palette",
                                                      context=surface.palette_context)
                    and getattr(surface, "takes_binding",
                                lambda e, a: True)(event, "command_palette")):
                self.key_sequence.cancel()
                self.show_command_palette()
                return
            # The menu bar, which a session's screen shows too (#1019), opens
            # from there by its key - from a drawn agent's conversation, which
            # owns the keyboard; a terminal's program keeps F10 unless it is
            # a chord no program receives.
            if (surface is not None and self._screens.current.session is not None
                    and surface is self._screens.current.session.view
                    and self.menu_bar.takes_activation_key
                    and self.keys.is_action_for_event(event, "menu",
                                                      context=surface.palette_context)
                    and getattr(surface, "takes_binding",
                                lambda e, a: True)(event, "menu")):
                self.key_sequence.cancel()
                self.open_menu()
                self.panel.render()
                return
        # A modal layer (message box, menu popup) owns events while open: route
        # everything to it and let XeFM's global keymap stand down.
        if self.panel.has_layers:
            self.key_sequence.cancel()
            if self.panel.dispatch_event(event):
                self.panel.render()
            return
        if event.type is EventType.KEY and self._activity_on():
            self._activity_key(event)
            return
        if event.type is EventType.KEY:
            if self._pick_key(event):
                self.key_sequence.cancel()
                return
            # A gamepad's cancel closes the quick view before it does what the
            # file list binds it to (going up a level): Escape's first job here.
            if (event.key == "cancel" and not event.modifiers
                    and self._quick_view is not None and not self.key_sequence.pending):
                self._close_quick_view()
                self.log_info(_tr.message("log.on_event.quick_view_closed"))
                self.panel.render()
                return
            has_sel = bool(self.active_pane()["selected_files"])
            outcome, sequence_action = self.key_sequence.feed(event, has_sel)
            if outcome == key_sequence.WAIT:
                return
            if outcome == key_sequence.ACT:
                if self.dispatch(sequence_action):
                    self.panel.render()
                self._quick_view_follow()
                return
            if sequence_action is not None and self.dispatch(sequence_action):
                self.panel.render()
            action = self.keys.find_action_for_event(event, has_sel, _ctx.FILER)
            if self.dispatch(action):
                self.panel.render()
            elif action is None and self._menu_mnemonic(event):
                self.panel.render()
            elif (action is None and event.means("escape")
                    and self._quick_view is not None):
                self._close_quick_view()
                self.log_info(_tr.message("log.on_event.quick_view_closed"))
                self.panel.render()
            elif action is None and self._type_ahead(event):
                self.panel.render()
            self._quick_view_follow()
            return
        if event.type in self._MOUSE:
            if self.panel.dispatch_event(event):
                self.panel.render()
            self._quick_view_follow()

    def _sequence_timed_out(self, action: str) -> None:
        """A key that is also the start of a longer sequence ran on its own,
        once KEY_SEQUENCE_TIMEOUT passed with nothing following."""
        if self.dispatch(action):
            self.panel.render()
        self._quick_view_follow()

    def _activity_key(self, event) -> None:
        """A key on the Activity screen: an action that means something there
        (:data:`xefm.activity_view.ACTIONS` - the window's, the log's), else
        the log's own keys (the arrows scroll it). Nothing reaches the panes
        hidden behind it."""
        from xefm.activity_view import ACTIONS
        self.key_sequence.cancel()
        action = self.keys.find_action_for_event(event, False, _ctx.FILER)
        if action in ACTIONS:
            self.dispatch(action)
        else:
            self.log.handle_event(event)
        self.panel.render()

    def run(self) -> None:
        self.panel.render()
        _startup.mark("first render")
        # The control panel (CONTROL_PANEL): a second window of touch controls,
        # opened against the drawn main window so it can follow its repaints.
        from xefm import control_panel, screen_layout
        # Two displays: the panes to the one swapped to (or the larger) first,
        # so the control panel opens on the other.
        screen_layout.place_main(self)
        self._control_panel = None
        if control_panel.wanted(self.config, self.backend.capabilities):
            panel = control_panel.ControlPanel(self)
            if panel.open():
                self._control_panel = panel
        # 'startup' fires against a fully live app — panes listed, panel drawn —
        # which is the whole reason the event exists: a config's module body runs
        # long before any of that is true.
        _hooks.fire("startup", self._user_ctx)
        # After the first full render, so the dialog opens over a live UI.
        # Here rather than __init__: tests construct the app without run().
        # The first launch's keymap question comes before any tip of the day.
        if not self._maybe_ask_keymap_preset(at_launch=True) \
                and not self._check_storage_access(at_launch=True):
            self._maybe_show_startup_tip()
        self._layout_refresh_tick(first=True)
        # The first idle turn of the loop: the window is up and drawn.
        self.panel.call_later(0, lambda: _startup.report(getLogger("Main")))
        try:
            self.backend.run_event_loop(self.on_event)
        finally:
            self._restore_streams()

    def _layout_refresh_tick(self, first: bool = False) -> None:
        """Repaint while a pane draws a column that goes stale on its own — a
        relative time ("5 min ago") — at the shortest interval one asked for;
        otherwise just look again later."""
        due = [v.refresh_interval for v in (self.left_view, self.right_view)
               if v.refresh_interval]
        if due and not first:
            self.panel.render()
        self.panel.call_later(min(due) if due else 30.0, self._layout_refresh_tick)

    def _restore_streams(self) -> None:
        """Put the real stdout/stderr back so anything printed after the event
        loop (a shutdown traceback, teardown warnings) reaches the terminal
        again. Idempotent: safe if the streams were already restored."""
        # Loggers go back to buffering too: the pane is no longer being drawn, so
        # a teardown warning belongs on the restored stderr, not on a dead queue.
        clear_log_sink()
        for stream in (sys.stdout, sys.stderr):
            if isinstance(stream, _StreamToLog):
                stream.drain_partial()
        if isinstance(sys.stdout, _StreamToLog):
            sys.stdout = self._orig_stdout
        if isinstance(sys.stderr, _StreamToLog):
            sys.stderr = self._orig_stderr


# XeFM-friendly spellings -> PuiKit backend names. Anything absent passes
# through verbatim, which is how the concrete names stay reachable — notably
# "curses", the escape hatch now that "tui" resolves to the VT backend
# everywhere (mapping it to "tui" here would silently take that hatch away).
_BACKENDS = {"tui": "tui", "gui": "gui", "macos": "gui",
             "web": "web", "webbrowser": "web", "browser": "web",
             "android": "android"}

#: The backends that draw XeFM in a window of their own (a native window, a
#: browser tab, an Android app) rather than in the terminal it was started
#: from: they take the pixel fonts and the title, and never ask about a nested
#: launch. "android" is created by name once the app's launcher has given
#: PuiKit its bridge (puikit.backends.android_backend.set_bridge).
_WINDOWED_BACKENDS = ("gui", "web", "android")


def _launch_folder(path: str) -> str | None:
    """The working directory a file opened with its default application gets:
    the folder holding it, as Explorer gives it - a script opened from XeFM
    runs where it lives, and the app does not inherit XeFM's own working
    directory (#1174). ``None`` where that folder is not a local one."""
    folder = os.path.dirname(path)
    return folder if folder and os.path.isdir(folder) else None


def _leave_program_folder(cwd: str, program: str, home: str) -> str | None:
    """Where to move the working directory, or ``None`` to stay.

    Started from Explorer, or from a shortcut whose working directory is the
    install folder, XeFM runs with its own install folder as its current
    directory, and every program it starts inherits it: an app opened with the
    default application or Open with, an external program, a terminal. On
    Windows a folder that is some process's current directory cannot be
    removed, so an app opened from XeFM kept the install in use long after
    XeFM closed, and a reinstall deleted every file in it and then failed on
    the folder (#1174). So when the working directory is inside the folder
    holding the program, move to the home folder; one the user chose - a
    terminal's - is left alone."""
    def norm(path: str) -> str:
        return os.path.normcase(os.path.realpath(path))
    here, folder = norm(cwd), norm(os.path.dirname(program))
    if here != folder and not here.startswith(folder.rstrip(os.sep) + os.sep):
        return None
    if not os.path.isdir(home) or norm(home) == here:
        return None
    return home


def _curses_backend_notice(backend_name: str, platform: str) -> str | None:
    """What to tell a user who asked for ``--backend curses``, or ``None``.

    PuiKit 1.19.0 deprecated the curses backend (removed in PuiKit 2.0) and
    dropped windows-curses, which has no arm64 wheel: on Windows it is not
    supported at all, elsewhere it still runs, with a warning in the log.
    See doc/dev/BINARY_DEPENDENCIES_SYSTEM.md.
    """
    if backend_name != "curses":
        return None
    if platform == "win32":
        return "--backend curses is not supported on Windows; use --backend tui (the default)"
    return ("--backend curses is deprecated and goes away with PuiKit 2.0; "
            "--backend tui (the default) is the terminal backend")


#: ``--help`` blurb. Deliberately *not* ``__doc__``: the module docstring is
#: written for readers of the source (RST markup, architecture notes), and
#: argparse would reflow the whole thing into an unreadable wall of text.
_CLI_DESCRIPTION = """\
XeFM - a dual-pane file manager for the desktop and the terminal.

The same app runs as a native desktop window on Windows and macOS, as a TUI on
Windows, macOS and Linux, or in a browser tab. Choose with --backend.
"""

_CLI_EPILOG = """\
examples:
  xefm                            terminal - the default
  xefm --backend gui              native desktop window (Windows/macOS)
  xefm --backend web              browser tab
  xefm --left ~/projects --right ~/downloads
  xefm ext --help                 manage extension packages
  xefm skill --help               the skill that teaches AI agents XeFM
  xefm skills --help              your own skills for XeFM's agent sessions
  xefm try --help                 XeFM in a throwaway home - to try, test or record a demo

Project home: https://github.com/crftwr/xefm
"""


def create_parser() -> argparse.ArgumentParser:
    """Build the command-line parser. Factored out of ``main`` so the entry
    point's argument contract (``--version``, ``--help``, the pane flags) can be
    unit-tested without launching the app."""
    parser = argparse.ArgumentParser(
        prog="xefm",
        description=_CLI_DESCRIPTION,
        epilog=_CLI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-v", "--version", action="version",
                        version=f"XeFM {_VERSION}")
    parser.add_argument("--backend", default="tui",
                        help="tui (terminal, the default) | gui (native desktop, Windows/macOS) | web (browser tab)")
    # A developer diagnostic, not a preference: it belongs on the command line
    # of the run being investigated rather than in the config file.
    parser.add_argument("--ui-watchdog", nargs="?", const="1", default=None, metavar="MS",
                        help="log a stack trace whenever the UI thread stalls, with an "
                             "optional threshold in milliseconds (default 250)")
    # ``default=None`` lets us tell an explicit ``--left .`` from no flag: an
    # explicitly given directory wins over the one saved from the last session.
    parser.add_argument("--left", default=None, help="left pane startup directory")
    parser.add_argument("--right", default=None, help="right pane startup directory")
    return parser


def _web_access_message(url: str) -> str:
    """The startup notice for ``--backend web``: where the UI is being served,
    and how to reach it from another machine. PuiKit's web server binds
    127.0.0.1 only, so a remote browser needs an SSH tunnel to this host — the
    command below is ready to paste, carrying this run's actual (ephemeral)
    port. The user/host part is a best guess (``getpass`` / ``gethostname``);
    a user whose ssh address differs substitutes their own."""
    port = urlsplit(url).port
    try:
        user_host = f"{getpass.getuser()}@{socket.gethostname()}"
    except Exception:
        # getuser() has no username to report (stripped container / odd env) —
        # a placeholder keeps the hint useful rather than failing startup.
        user_host = "USER@HOST"
    return (
        f"XeFM web UI: {url} - reachable from this machine only.\n"
        f"To use it from another machine, start a tunnel there:\n"
        f"\n"
        f"    ssh -N -L {port}:127.0.0.1:{port} {user_host}\n"
        f"\n"
        f"then open {url} in that machine's browser."
    )


def main() -> None:
    _startup.mark("import")
    # Redirected to a file or a pipe on Windows, stdout takes the ANSI code page
    # (cp932 in Japan), which cannot hold every character a config, a path or an
    # extension may carry: write "?" for those rather than crash (#829). XeFM's
    # own messages are ASCII for the same reason (test_stream_text_ascii.py).
    # stderr already backslash-escapes instead of raising.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    # Before anything can open a connection: HTTPS is verified by the OS on
    # macOS and Windows, every channel alike (#676, xefm/tls.py).
    from xefm.tls import use_os_trust_store
    use_os_trust_store()
    # XeFM.app started from Finder/Dock runs with launchd's bare PATH, not the
    # login shell's, so Homebrew's ffmpeg/fpcalc were invisible to anything that
    # searches *our* PATH: similar-files, an extension's required-program check
    # (#627). Extending the child-process env alone was not enough - extend our
    # own, once, before anything looks a program up.
    from xefm.external_programs import ensure_common_paths_in_env
    ensure_common_paths_in_env(os.environ)
    _startup.mark("env")
    # `xefm ext …` manages extension packages and never opens a window, so it
    # is dispatched before the UI's own arguments are parsed.
    if len(sys.argv) > 1 and sys.argv[1] == "ext":
        from xefm.extension_cli import main as ext_main
        sys.exit(ext_main(sys.argv[2:]))
    # `xefm skill` writes or installs the AI-agent skill — no window either.
    if len(sys.argv) > 1 and sys.argv[1] == "skill":
        from xefm.extension_cli import skill_main
        sys.exit(skill_main(sys.argv[2:]))
    # `xefm skills` lists and checks the user's own session skills (#1009).
    if len(sys.argv) > 1 and sys.argv[1] == "skills":
        from xefm.skills_cli import main as skills_main
        sys.exit(skills_main(sys.argv[2:]))
    # `xefm try` runs XeFM itself, but in a throwaway home and, with --keys, in
    # a pseudo-terminal of its own — never in this process's window.
    if len(sys.argv) > 1 and sys.argv[1] == "try":
        from xefm.try_cli import main as try_main
        sys.exit(try_main(sys.argv[2:]))
    # `xefm keys` reads the config and prints what each key does — no window.
    if len(sys.argv) > 1 and sys.argv[1] == "keys":
        from xefm.keys_cli import main as keys_main
        sys.exit(keys_main(sys.argv[2:]))
    # `xefm deps sync|status` — the packages ~/.xefm/requirements.txt declares.
    if len(sys.argv) > 1 and sys.argv[1] == "deps":
        from xefm.deps_cli import main as deps_main
        sys.exit(deps_main(sys.argv[2:]))
    args = create_parser().parse_args()
    # Before anything starts a program that would inherit the install folder
    # as its current directory (#1174). Pane paths given on the command line
    # keep meaning what they meant where XeFM was started.
    try:
        moved = _leave_program_folder(os.getcwd(), sys.executable, os.path.expanduser("~"))
    except OSError:
        moved = None
    if moved is not None:
        if args.left is not None and not path_schemes.is_uri(args.left):
            args.left = os.path.abspath(args.left)
        if args.right is not None and not path_schemes.is_uri(args.right):
            args.right = os.path.abspath(args.right)
        os.chdir(moved)
        getLogger("Main").info(f"Working directory: {moved} (started in the program folder)")

    backend_name = _BACKENDS.get(args.backend, args.backend)
    curses_notice = _curses_backend_notice(backend_name, sys.platform)
    if curses_notice is not None:
        if sys.platform == "win32":
            create_parser().error(curses_notice)
        getLogger("Main").warning(curses_notice)
    # Publish the resolved backend so in_terminal() (used by the config,
    # e.g. TEXT_EDITOR = 'code' in GUI vs 'vim' in terminal) reads it directly
    # rather than re-sniffing sys.argv. Set before get_config()/XeFMApp load the
    # config below.
    os.environ["XEFM_BACKEND"] = backend_name
    # PuiKit's UI-thread stall detector reports work that blocks the event loop
    # (see doc/dev/UI_WATCHDOG_SYSTEM.md). Off unless asked for, and set here
    # because PuiKit reads the variable when the backend opens, below.
    if args.ui_watchdog is not None:
        os.environ["PUIKIT_UI_WATCHDOG"] = args.ui_watchdog
    # Those reports - and PuiKit's own warnings - are logged under "puikit",
    # which is not one of XeFM's loggers and so has no route into the log pane
    # until it is given one.
    route_library_logger("puikit")
    backend_kwargs = {}
    if backend_name == "gui":
        # Both kwargs are the native window's business, which is why they are
        # only passed here: the terminal has no window to speak of and the web
        # backend's is a browser tab (WebBackend takes neither).
        #
        # Position and size persist and are restored across runs, via the
        # NSWindow frame-autosave feature.
        backend_kwargs["frame_autosave_name"] = "XeFMMainWindow"
        # Take the click that brings XeFM forward, rather than letting the window
        # system spend it on activation alone. A drag starts on the press, so a
        # swallowed press started nothing: the first drag out of a background XeFM
        # did nothing at all, and the user had to click the window forward and
        # begin again (issue #431). Finder's bargain, and Finder's cost — that
        # click now also lands on the row it is over.
        backend_kwargs["style"] = WindowStyle(takes_first_click=True)
    # Ground the pixel backends' base (grid) font in the user's config: the base
    # unit — hence the on-screen text size — is derived from this font's glyph
    # box, so MONO_FONT_NAME and FONT_SIZE take effect here. The base font must be
    # monospaced; MONO_FONT_NAME=None falls back to PuiKit's bundled Noto Sans
    # Mono. Both the native GUI and the browser backend read it; the TUI has one
    # terminal font and no base_font parameter, so this is skipped there.
    if backend_name in _WINDOWED_BACKENDS:
        cfg = get_config()
        # Name the window / tab (and, on native GUI, the macOS app menu, e.g.
        # "Quit XeFM"); without this the backend falls back to its default "PuiKit".
        backend_kwargs["title"] = "XeFM"
        backend_kwargs["base_font"] = _base_font(cfg)
        # The default proportional face that PuiKit's widgets (markdown, message
        # boxes, text fields) — and XeFM's own proportional draws — resolve to via
        # an unnamed Font(). family=None lets PuiKit fall back to its bundled
        # default (Noto Sans, metrics-matched with the mono grid font), or the OS
        # UI font if the bundled files are unavailable; size comes from base_font
        # (both share FONT_SIZE).
        backend_kwargs["ui_font"] = Font(family=cfg.UI_FONT_NAME)
        _startup.mark("config")
    backend = create_backend(backend_name, **backend_kwargs)
    with backend:
        _startup.mark("backend")
        if backend_name == "web":
            # A deliberate console print, not the unified logger: the notice
            # must reach the terminal the user launched from (over SSH that
            # terminal is all they have), and the log pipeline that print()
            # is normally routed into — XeFMApp redirects the streams in
            # __init__ — doesn't exist yet. The port is only known here, after
            # open() has bound the server.
            print(_web_access_message(backend.url), flush=True)
        app = XeFMApp(
            backend,
            args.left if args.left is not None else ".",
            args.right if args.right is not None else ".",
            left_provided=args.left is not None,
            right_provided=args.right is not None,
        )
        _startup.mark("app")
        app.run()


if __name__ == "__main__":
    main()
