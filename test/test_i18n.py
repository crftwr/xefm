"""Localization (#882): ``xefm.i18n``, the core's catalogs, the menus and
action descriptions that read them, and an extension's own catalogs."""

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from xefm import actions, i18n
from xefm.menu_when import MenuItem

ROOT = Path(__file__).resolve().parent.parent
#: The kinds the core translates so far: each language translates every ID
#: of these. The other kinds join as the dialogs and messages are converted.
COMPLETE_KINDS = ("menu", "title", "label", "action")


@pytest.fixture
def language():
    """Set a language for one test, and put English back after it."""
    yield i18n.set_language
    i18n.set_language(i18n.SOURCE)


def _write(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


# --- the core catalogs ---------------------------------------------------------

def _wanted() -> dict[str, set[str]]:
    """Every ID the core asks for: the literal translator calls (and
    ``ids`` marks) in the source, and the built-in actions' descriptions."""
    wanted: dict[str, set[str]] = {}
    for use in i18n.uses_in_files(sorted((ROOT / "xefm").rglob("*.py")), ROOT):
        wanted.setdefault(use.kind, set()).add(use.ident)
    descriptions = wanted.setdefault("action", set())
    for context in actions.registry.contexts():
        for action in actions.registry.actions(context):
            if action.source == "builtin" and action.context == context:
                descriptions.add(i18n.action_id(action.name, context))
                if action.details:
                    wanted.setdefault("details", set()).add(action.name)
    return wanted


def test_core_catalogs_define_and_translate_every_id():
    errors, warnings = i18n.check_locales(i18n.CORE_LOCALES, _wanted())
    assert errors == [], "\n".join(f"{e.where}: {e.message}" for e in errors)
    relevant = [w for w in warnings
                if any(f"[{kind}]" in w.where for kind in COMPLETE_KINDS)
                or "not used" in w.message or "is not in" in w.message]
    assert relevant == [], "\n".join(f"{w.where}: {w.message}" for w in relevant)


def test_every_built_in_action_has_its_english_description():
    for context in actions.registry.contexts():
        for action in actions.registry.actions(context):
            if action.source == "builtin":
                assert action.description, f"{context}: {action.name}"


def test_the_registry_keeps_english_whatever_the_language(language):
    language("ja")
    copy = actions.registry.resolve(actions.FILER, "copy_files")
    assert copy.description == "Copy the selection to the other pane"


# --- lookups -------------------------------------------------------------------

def test_lookup_by_id_falls_back_to_english_and_remembers_it(tmp_path, language):
    _write(tmp_path, "en.toml", '''
        [menu]
        "edit.copy" = "Copy"
        "edit.paste" = "Paste"
        [button]
        "copy" = "Copy"
    ''')
    _write(tmp_path, "ja.toml", '[menu]\n"edit.copy" = "コピー"\n')
    tr = i18n.Translator(tmp_path)
    language("ja")
    shown = tr.menu("edit.copy")
    assert shown == "コピー" and shown.english == "Copy"
    untranslated = tr.menu("edit.paste")
    assert untranslated == "Paste" and untranslated.english == "Paste"
    assert tr.button("copy") == "Copy"   # another kind, another ID
    language("en")
    assert tr.menu("edit.copy") == "Copy"


def test_an_id_with_no_english_shows_itself_or_the_default(tmp_path, language):
    tr = i18n.Translator(tmp_path)
    language("ja")
    assert tr.menu("nowhere.item") == "nowhere.item"
    assert tr.lookup("menu", "ext.greet", default="Greet") == "Greet"


def test_values_fill_both_the_translation_and_the_english(tmp_path, language):
    _write(tmp_path, "en.toml", '[message]\n"copied" = "Copied {count} files"\n')
    _write(tmp_path, "ja.toml", '[message]\n"copied" = "{count} 個のファイルをコピーしました"\n')
    tr = i18n.Translator(tmp_path)
    language("ja")
    shown = tr.message("copied", count=3)
    assert shown == "3 個のファイルをコピーしました"
    assert shown.english == "Copied 3 files"


def test_a_translation_with_a_value_the_english_lacks_is_refused(tmp_path, language):
    _write(tmp_path, "en.toml", '[message]\n"copied" = "Copied {count} files"\n')
    _write(tmp_path, "ja.toml", '[message]\n"copied" = "{total} 個をコピー"\n')
    tr = i18n.Translator(tmp_path)
    language("ja")
    assert tr.message("copied", count=2) == "Copied 2 files"


def test_a_regional_catalog_overrides_the_general_one(tmp_path, language):
    _write(tmp_path, "en.toml", '[menu]\n"copy" = "Copy"\n"paste" = "Paste"\n')
    _write(tmp_path, "pt.toml", '[menu]\n"copy" = "Copiar"\n"paste" = "Colar"\n')
    _write(tmp_path, "pt-BR.toml", '[menu]\n"paste" = "Colar (BR)"\n')
    tr = i18n.Translator(tmp_path)
    language("pt_BR")
    assert tr.menu("copy") == "Copiar"
    assert tr.menu("paste") == "Colar (BR)"


def test_broken_entries_are_reported_and_skipped(tmp_path):
    path = _write(tmp_path, "ja.toml", '''
        [menu]
        "a" = "{unclosed"
        "b" = 3
        "c" = "ok"
        [colours]
        "x" = "y"
    ''')
    tables, problems = i18n.read_catalog(path)
    assert tables == {"menu": {"c": "ok"}}
    assert sorted(p.where for p in problems) == [
        "ja.toml [colours]", "ja.toml [menu] a", "ja.toml [menu] b"]


def test_an_unreadable_catalog_leaves_english(tmp_path, language):
    _write(tmp_path, "en.toml", '[menu]\n"copy" = "Copy"\n')
    _write(tmp_path, "ja.toml", "[menu\n")
    tr = i18n.Translator(tmp_path)
    language("ja")
    assert tr.menu("copy") == "Copy"


def test_ids_marks_without_translating():
    assert i18n.ids.menu("view.sort_by.size") == "view.sort_by.size"
    with pytest.raises(AttributeError):
        i18n.ids.colour("x")


def test_action_ids_are_qualified_once():
    assert i18n.action_id("copy_files", "filer") == "filer.copy_files"
    assert i18n.action_id("copy_files", "dir_diff") == "dir_diff.copy_files"
    assert i18n.action_id("file_diff.next_block", "file_diff") == "file_diff.next_block"


def test_uses_in_source_finds_literal_calls_only():
    found = i18n.uses_in_source(
        'tr.menu("edit.copy")\n'
        'extension(__name__).tr.message("done", n=1)\n'
        'ids.label("trash")\n'
        'tr.menu(name)\n'
        'tr.colour("x")\n'
        'ctx.message("hi")\n'
        'self._tr.title("t")\n')
    assert [(u.kind, u.ident, u.line) for u in found] == [
        ("menu", "edit.copy", 1), ("message", "done", 2), ("label", "trash", 3),
        ("title", "t", 7)]


def test_check_locales_reports_what_is_missing_unused_or_broken(tmp_path):
    _write(tmp_path, "en.toml", '''
        [menu]
        "copy" = "Copy"
        "old" = "Old"
        [message]
        "copied" = "Copied {count}"
    ''')
    _write(tmp_path, "ja.toml", '''
        [menu]
        "copy" = "コピー"
        "gone" = "消えた"
        [message]
        "copied" = "{total} 個"
    ''')
    _write(tmp_path, "japanese!.toml", "")
    errors, warnings = i18n.check_locales(
        tmp_path, {"menu": {"copy", "paste"}, "message": {"copied"}})
    got = {(p.where, p.message) for p in errors}
    assert ("en.toml [menu] paste", "is used but not defined - it would show as its ID") in got
    assert ("ja.toml [message] copied",
            "uses total, which the English does not provide") in got
    assert any(p.where == "japanese!.toml" for p in errors)
    got = {(p.where, p.message) for p in warnings}
    assert ("en.toml [menu] old", "is not used") in got
    assert ("ja.toml [menu] gone", "is not in en.toml") in got


def test_defaults_stand_in_for_en_toml(tmp_path):
    _write(tmp_path, "ja.toml", '[menu]\n"ext.greet" = "挨拶"\n')
    errors, warnings = i18n.check_locales(
        tmp_path, {"menu": {"ext.greet"}}, defaults={"menu": {"ext.greet"}})
    assert errors == [] and warnings == []


# --- stale translations ----------------------------------------------------------

def _git(cwd, *args, when=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"{when} +0000"
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True,
                   capture_output=True)


def _git_works() -> bool:
    """A git that runs - not merely one on PATH: macOS ships a stub that only
    offers to install the command line tools (the qa-mac guest has it)."""
    if shutil.which("git") is None:
        return False
    try:
        return subprocess.run(["git", "--version"], capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@pytest.mark.skipif(not _git_works(), reason="needs a working git")
def test_a_translation_older_than_its_english_is_stale(tmp_path):
    locales = tmp_path / "locales"
    _write(locales, "en.toml", '[menu]\n"copy" = "Copy"\n"paste" = "Paste"\n')
    _write(locales, "ja.toml", '[menu]\n"copy" = "コピー"\n"paste" = "貼り付け"\n')
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "one", when=1_700_000_000)
    assert i18n.stale_translations(locales) == []
    # The English of "copy" changes in a later commit: its translation is stale.
    _write(locales, "en.toml", '[menu]\n"copy" = "Copy Files"\n"paste" = "Paste"\n')
    _git(tmp_path, "commit", "-qam", "two", when=1_700_000_100)
    stale = i18n.stale_translations(locales)
    assert [p.where for p in stale] == ["ja.toml [menu] copy"]
    # Retranslated, even before it is committed: no longer stale.
    _write(locales, "ja.toml", '[menu]\n"copy" = "ファイルをコピー"\n"paste" = "貼り付け"\n')
    assert i18n.stale_translations(locales) == []
    # An English edit in progress makes its committed translation stale.
    _git(tmp_path, "commit", "-qam", "three", when=1_700_000_200)
    _write(locales, "en.toml", '[menu]\n"copy" = "Copy Files"\n"paste" = "Paste Here"\n')
    assert [p.where for p in i18n.stale_translations(locales)] == ["ja.toml [menu] paste"]


def test_no_git_means_nothing_to_compare(tmp_path):
    _write(tmp_path, "en.toml", '[menu]\n"copy" = "Copy"\n')
    assert i18n.stale_translations(tmp_path) is None


# --- the language setting ------------------------------------------------------

@pytest.mark.parametrize("value, valid", [
    ("auto", True), ("en", True), ("ja", True), ("pt-BR", True), ("zh_Hant", True),
    ("", False), ("japanese!", False), (None, False), (3, False)])
def test_language_setting_validation(value, valid):
    assert i18n.is_valid_setting(value) is valid


def test_auto_follows_the_locale_variables(monkeypatch):
    # conftest stubs system_language for every other test, keeping the real
    # one aside; this test checks that one.
    real = i18n.real_system_language
    for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "ja_JP.UTF-8")
    assert real() == "ja-JP"
    monkeypatch.setenv("LC_ALL", "de_DE@euro")
    assert real() == "de-DE"
    monkeypatch.setenv("LANGUAGE", "fr:en")
    assert real() == "fr"
    # C names no language: the OS is asked instead.
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LANG", "C")
    monkeypatch.setattr(i18n.sys, "platform", "linux")
    assert real() == "en"


def test_resolve_takes_a_tag_or_asks_the_os(monkeypatch):
    monkeypatch.setattr(i18n, "system_language", lambda: "ja")
    assert i18n.resolve("auto") == "ja"
    assert i18n.resolve("not valid!") == "ja"
    assert i18n.resolve("JA") == "ja"
    assert i18n.resolve("pt_br") == "pt-BR"


@pytest.mark.parametrize("tag, chain", [
    ("zh_CN", ["zh-Hans-CN", "zh-Hans", "zh"]),
    ("zh-TW", ["zh-Hant-TW", "zh-Hant", "zh"]),
    ("zh-Hant-TW", ["zh-Hant-TW", "zh-Hant", "zh"]),
    ("zh_HK", ["zh-Hant-HK", "zh-Hant", "zh"]),
    ("zh", ["zh-Hans", "zh"]),
    ("pt_br", ["pt-BR", "pt"]),
])
def test_chinese_reaches_its_script_catalog(tag, chain):
    assert i18n._fallbacks(i18n.normalize(tag)) == chain


#: Every language the core ships, by its catalog's name.
LANGUAGES = sorted(p.stem for p in i18n.CORE_LOCALES.glob("*.toml") if p.stem != "en")


def test_the_shipped_languages():
    assert set(LANGUAGES) >= {"ja", "zh-Hans", "zh-Hant", "ko", "es", "fr", "de",
                              "pt-BR", "ru", "it", "nl", "pl", "tr", "uk", "sv",
                              "vi", "id", "th"}


def test_take_mnemonic():
    assert i18n.take_mnemonic("Ay&uda") == ("Ayuda", "u")
    assert i18n.take_mnemonic("R&&D") == ("R&D", None)
    assert i18n.take_mnemonic("Plain") == ("Plain", None)


def _letter(item):
    """The letter Alt opens ``item`` by: its mnemonic, else its first letter."""
    return (item.mnemonic or str(item.label).lstrip()[:1]).lower()


@pytest.mark.parametrize("tag", ["en", *LANGUAGES])
def test_every_menu_bar_title_opens_by_its_own_letter(tag, language):
    """Two bar titles with one Alt letter would leave the second unreachable
    from the keyboard (Spanish Archivo / Ayuda): the catalog marks another
    letter with ``&`` (``Ay&uda``)."""
    language(tag)
    titles = [MenuItem(i18n.core.menu(ident)) for ident in
              ("file", "edit", "go", "select", "view", "tools", "help")]
    letters = [_letter(t) for t in titles]
    assert len(set(letters)) == len(letters), \
        f"{tag}: {[(str(t.label), l) for t, l in zip(titles, letters)]}"
    for title in titles:
        assert "&" not in str(title.label)


# --- menus -----------------------------------------------------------------------

def test_a_translated_menu_item_keeps_the_english_mnemonic(language):
    language("ja")
    item = MenuItem(i18n.core.menu("file"))
    assert item.label == "ファイル"
    assert item.mnemonic == "F"
    # A cased script keeps its own first letter, as its menus do.
    language("es")
    assert MenuItem(i18n.core.menu("file")).mnemonic is None   # Archivo -> A
    language("ru")
    assert MenuItem(i18n.core.menu("file")).mnemonic is None   # Файл -> Ф
    language("zh-Hans")
    assert MenuItem(i18n.core.menu("file")).mnemonic == "F"
    # An English label needs none: its first letter already is one.
    language("en")
    assert MenuItem(i18n.core.menu("file")).mnemonic is None
    assert MenuItem("Plain").mnemonic is None


class TestAppInJapanese:
    """The real app, built with LANGUAGE = 'auto' on a Japanese OS."""

    def setup_method(self):
        from puikit.backends import create_backend
        from xefm import app as xefm_app
        from xefm.state_manager import XeFMStateManager
        i18n.system_language = lambda: "ja"
        self.dirs = [tempfile.mkdtemp() for _ in range(3)]
        self.sm = XeFMStateManager(db_path=os.path.join(self.dirs[2], "state.db"))
        self.b = create_backend("memory")
        self.b.open()
        self.app = xefm_app.XeFMApp(self.b, self.dirs[0], self.dirs[1],
                                    left_provided=True, right_provided=True,
                                    state_manager=self.sm)
        self.app.panel.set_text_effect(False)
        self.app.file_monitor.stop_monitoring()
        self.app.file_monitor.enabled = False

    def teardown_method(self):
        i18n.system_language = lambda: i18n.SOURCE
        i18n.set_language(i18n.SOURCE)
        try:
            self.app.file_monitor.stop_monitoring()
        except Exception:
            pass
        self.b.close()
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_menu_bar_is_in_japanese(self):
        titles = [item.label for item in self.app.menu_bar.menu.selectable]
        assert titles == ["ファイル", "編集", "移動", "選択", "表示", "ツール", "ヘルプ"]
        file_menu = self.app.menu_bar.menu.selectable[0].submenu
        assert "反対側のペインへコピー" in [i.label for i in file_menu.selectable]

    def test_no_menu_item_shows_a_bare_id(self):
        def walk(menu):
            for item in menu.selectable:
                yield item
                if item.submenu is not None:
                    yield from walk(item.submenu)
        pane = self.app.active_pane()
        for menu in (self.app._build_menu(), self.app._item_context_menu(pane),
                     self.app._dir_context_menu(pane)):
            for item in walk(menu):
                assert not (item.label.isascii() and ("." in item.label or "_" in item.label)), \
                    item.label

    def test_alt_letter_still_opens_the_menu_it_did_in_english(self):
        from puikit.menu import MenuItem as PuiKitItem
        if not hasattr(PuiKitItem, "mnemonic_letter"):
            pytest.skip("needs PuiKit's MenuItem.mnemonic (1.35.0)")
        from puikit.event import Event, EventType
        self.app.panel.render()
        self.app.on_event(Event(EventType.KEY, key="g", modifiers=frozenset({"alt"})))
        assert self.app.menu_bar._index == 2   # 移動 (Go)

    def test_action_descriptions_are_translated_where_shown(self):
        action = actions.registry.resolve(actions.FILER, "copy_files")
        assert self.app._action_description(action) == "選択項目を反対側のペインへコピー"
        from xefm import theme_actions
        theme_actions.register_actions(actions.registry, ["Gruvbox Dark"])
        theme = actions.registry.resolve(actions.FILER, "theme:gruvbox-dark")
        assert self.app._action_description(theme) == "Gruvbox Dark テーマに切り替え"
        theme_actions.register_actions(actions.registry)


# --- an extension's catalogs -------------------------------------------------------

class TestExtension:
    def setup_method(self):
        from xefm import extensions as ext
        self.ext = ext
        self.home = Path(os.path.realpath(tempfile.mkdtemp()))
        self.layout = ext.Layout(self.home)
        self.mod = f"xefm_test_i18n_{os.getpid()}_{id(self)}"
        self.root = self.layout.packages / "hello-i18n"
        _write(self.root, ext.MANIFEST, f'''
            [extension]
            id = "hello-i18n"
            version = "0.1.0"
            api_version = 1

            [contributes.actions]
            "hello.greet" = {{ entry = "{self.mod}.actions:greet", description = "Say hello" }}

            [contributes.menus]
            "hello.greet" = {{ menus = ["file"], label = "Greet" }}
        ''')
        _write(self.root / self.mod, "__init__.py", "")
        _write(self.root / self.mod, "actions.py", '''
            from xefm.user_api import extension

            def greet(ctx):
                """Say hello."""
                return extension(__name__).tr.message("greeting", name="XeFM")
        ''')
        self._path = list(sys.path)

    def teardown_method(self):
        sys.path[:] = self._path
        i18n.set_language(i18n.SOURCE)
        shutil.rmtree(self.home, ignore_errors=True)

    def _locales(self, en, ja):
        _write(self.root / "locales", "en.toml", en)
        _write(self.root / "locales", "ja.toml", ja)

    def _problems(self):
        _manifest, problems = self.ext.check_package(self.root, machine=False)
        return [(p.severity, p.where, p.message) for p in problems
                if p.where.startswith("locales")]

    def test_an_id_the_code_uses_must_be_in_en_toml(self):
        assert ("error", "locales/en.toml [message] greeting",
                "is used but not defined - it would show as its ID") in self._problems()

    def test_a_complete_package_passes_and_manifest_text_needs_no_en_entry(self):
        self._locales('[message]\n"greeting" = "Hello, {name}"\n',
                      '[message]\n"greeting" = "こんにちは、{name}"\n'
                      '[menu]\n"hello.greet" = "挨拶"\n'
                      '[action]\n"hello.greet" = "挨拶する"\n')
        assert self._problems() == []

    def test_untranslated_text_is_a_warning(self):
        self._locales('[message]\n"greeting" = "Hello, {name}"\n',
                      '[message]\n"greeting" = "こんにちは、{name}"\n')
        problems = self._problems()
        assert ("warning", "locales/ja.toml [menu] hello.greet", "has no translation") in problems
        assert all(severity == "warning" for severity, _, _ in problems)

    def test_the_handle_translates_and_falls_back_to_the_manifest(self, language):
        self._locales('[message]\n"greeting" = "Hello, {name}"\n',
                      '[message]\n"greeting" = "こんにちは、{name}"\n'
                      '[menu]\n"hello.greet" = "挨拶"\n')
        from xefm.user_api import extension
        report = self.ext.load(SimpleNamespace(KEY_BINDINGS={}), self.layout)
        assert [m.id for m in report.loaded] == ["hello-i18n"]
        tr = extension(f"{self.mod}.actions").tr
        language("ja")
        assert tr.message("greeting", name="XeFM") == "こんにちは、XeFM"
        assert tr.lookup("menu", "hello.greet", default="Greet") == "挨拶"
        assert tr.lookup("action", "hello.greet", default="Say hello") == "Say hello"
        language("en")
        assert tr.message("greeting", name="XeFM") == "Hello, XeFM"


@pytest.mark.parametrize("tag", LANGUAGES)
def test_every_language_builds_the_menus_without_a_bare_id(tag):
    """The real app in each shipped language: every menu item and title
    comes from the catalog (none falls back to an ID)."""
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    i18n.system_language = lambda: tag
    dirs = [tempfile.mkdtemp() for _ in range(3)]
    backend = create_backend("memory")
    backend.open()
    try:
        app = xefm_app.XeFMApp(backend, dirs[0], dirs[1], left_provided=True,
                               right_provided=True, state_manager=XeFMStateManager(
                                   db_path=os.path.join(dirs[2], "state.db")))
        app.file_monitor.stop_monitoring()

        def walk(menu):
            for item in menu.selectable:
                yield item
                if item.submenu is not None:
                    yield from walk(item.submenu)
        pane = app.active_pane()
        en = i18n.read_source(i18n.CORE_LOCALES)["menu"]
        for menu in (app._build_menu(), app._item_context_menu(pane),
                     app._dir_context_menu(pane)):
            for item in walk(menu):
                assert str(item.label) not in en, f"{tag}: {item.label}"
        # The help dialog and an action's page: no ID left showing.
        import re
        bare = re.compile(r"\b(?:help|action_page)\.[a-z_.]+")
        page = app._action_page(actions.registry.resolve(actions.FILER, "copy_files"))
        for text in (app._help_markdown(), page):
            assert not bare.findall(text), f"{tag}: {bare.findall(text)[:5]}"
    finally:
        i18n.system_language = lambda: i18n.SOURCE
        i18n.set_language(i18n.SOURCE)
        backend.close()
        for d in dirs:
            shutil.rmtree(d, ignore_errors=True)


@pytest.mark.parametrize("tag", LANGUAGES)
def test_every_catalog_covers_exactly_the_english_ids(tag):
    """Every language translates every ID of en.toml, of every kind but the
    long-form ones (``i18n.PARTIAL_KINDS``: tips, action help pages), and
    nothing else - the policy is "translate all every time", so a release
    never ships a dialog or a menu that mixes in English. Runs in the release
    test (make tag), with ``make check-locales STRICT=1`` before it."""
    english = i18n.read_source(i18n.CORE_LOCALES)
    tables, problems = i18n.read_catalog(i18n.CORE_LOCALES / f"{tag}.toml")
    assert problems == []
    want = {(kind, ident) for kind, table in english.items() for ident in table
            if kind not in i18n.PARTIAL_KINDS}
    have = {(kind, ident) for kind, table in tables.items() for ident in table}
    assert not want - have, f"{tag} lacks: {sorted(want - have)[:10]}"
    known = {(kind, ident) for kind, table in english.items() for ident in table}
    assert not have - known, f"{tag} has IDs en.toml does not: {sorted(have - known)[:10]}"


def test_a_class_hint_line_follows_the_language(language):
    """A dialog's hint line is a ``per_language`` class attribute: read after
    the language changes, from the class or an instance, it says the new
    language's words, not the ones in force at import."""
    from xefm.hint_bar import hints_text
    from xefm.sort_dialog import SortDialog
    english = hints_text(SortDialog._HINT)
    assert "apply" in english and "cancel" in english
    language("ja")
    japanese = hints_text(SortDialog._HINT)
    assert "適用" in japanese and "キャンセル" in japanese
    assert "apply" not in japanese


def test_widget_text_follows_the_language(language):
    """The compare and search dialogs, the search options and filters, and
    the sort keys read their words from the catalog (#882 hand check):
    Japanese once the language is Japanese, while the keys an option
    answers to stay on its English initial."""
    from xefm import search_filters, search_options, sort_keys
    from xefm.compare_dialog import CompareSelectDialog
    language("ja")
    assert CompareSelectDialog(lambda _c: None).title == "比較して選択"
    assert i18n.core.title("search_dialog.title.filename") == "ファイルを検索"
    assert i18n.core.label("search_dialog.type_to_search") == "入力して検索"
    case = search_options.SEARCH_OPTIONS[0]
    assert case.shown_label == "大文字と小文字を区別" and case.key == "c"
    kind = search_filters.SEARCH_FILTERS[0]
    assert kind.choice_label(search_filters.IMAGE) == "画像"
    assert dict((m, l) for m, l, _h in sort_keys.rows())["filename"] == "ファイル名"


def test_uses_in_source_counts_both_branches_of_a_chosen_id():
    src = 'tr.message("x.one" if n == 1 else "x.many", count=n)\n'
    assert {u.ident for u in i18n.uses_in_source(src)} == {"x.one", "x.many"}


def test_a_log_line_is_translated_on_screen_and_english_in_the_event_log(language):
    """The pane shows the language in force; what the event log keeps - for
    tests, tools and agents - is the English (#882)."""
    from xefm import file_operations
    language("ja")
    summary = file_operations.format_op_summary("Copy", {"done": 2})
    assert summary == "コピー: 完了 2 件"
    assert i18n.english(summary) == "Copy: 2 done"


def test_long_form_text_is_translated(language):
    """Every catalog carries the tips and action help pages (#882)."""
    from xefm import tips
    language("ja")
    assert tips.render_tip(0).startswith("### XeFM へようこそ")
    assert "ファイル一覧では" in i18n.core.details("quit")
    language("de")
    assert tips.render_tip(0).startswith("### Willkommen bei XeFM")
    assert i18n.core.details("quit").startswith("Fragt in der Dateiliste")


def test_long_form_text_falls_back_to_english_where_untranslated(tmp_path, language):
    """Tips and action help pages are partial kinds (#882): a catalog that
    has not translated one yet shows the English."""
    _write(tmp_path, "en.toml", """\
        [tip]
        "tip.a.title" = "Welcome"
        [details]
        quit = "In the file list, asks first."
        """)
    _write(tmp_path, "de.toml", """\
        [tip]
        "tip.a.title" = "Willkommen"
        """)
    tr = i18n.Translator(tmp_path)
    language("de")
    assert tr.tip("tip.a.title") == "Willkommen"
    assert tr.details("quit") == "In the file list, asks first."
