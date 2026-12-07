"""A new config.py leaves out the settings that do nothing on its platform
(``# @platform:`` blocks of xefm/_config.py, ``template_for_platform``)."""

import sys

import pytest

from xefm.config import (TEMPLATE_PLATFORMS, ConfigManager,
                         _load_template_config, template_for_platform)
from xefm.path import Path

TEMPLATE = (Path(__file__).parent.parent / 'xefm' / '_config.py').read_text(encoding='utf-8')
PLATFORMS = sorted(set(TEMPLATE_PLATFORMS.values()))


def _config_class(text):
    namespace = {}
    exec(compile(text, '<config.py>', 'exec'), namespace)
    return namespace['Config']


@pytest.mark.parametrize('platform_name', PLATFORMS + [None])
def test_every_platform_gets_a_working_config(platform_name):
    text = template_for_platform(TEMPLATE, platform_name)
    assert '# @platform:' not in text
    assert '# @end' not in text
    assert _config_class(text).FAVORITES


def test_left_out_fields_still_have_their_defaults():
    """A field a platform's config leaves out is one the template still has,
    so the loaded config gets it from there like any missing field."""
    template = _load_template_config()
    for platform_name in PLATFORMS:
        user = _config_class(template_for_platform(TEMPLATE, platform_name))
        missing = {n for n in vars(template) if not n.startswith('_')} - set(vars(user))
        for name in missing:
            assert hasattr(template, name)


def test_fields_by_platform():
    def fields(platform_name):
        return set(vars(_config_class(template_for_platform(TEMPLATE, platform_name))))

    assert 'GAMEPAD_MODIFIERS' in fields('android')
    assert 'GAMEPAD_MODIFIERS' not in fields('macos')
    assert 'CONTROL_PANEL' in fields('android')
    assert 'CONTROL_PANEL' not in fields('windows')
    # LOG_PLACEMENT's 'tab' works on every backend.
    assert 'LOG_PLACEMENT' in fields('macos')
    assert 'TERMINAL_CTRL_CLIPBOARD' in fields('windows')
    assert 'TERMINAL_CTRL_CLIPBOARD' not in fields('linux')
    assert 'NETWORK_SERVERS' in fields('macos')
    assert 'NETWORK_SERVERS' not in fields('android')
    # Every platform keeps what is not marked.
    for platform_name in PLATFORMS:
        assert 'FAVORITES' in fields(platform_name)


def test_template_is_every_block_when_the_platform_is_unknown():
    full = template_for_platform(TEMPLATE, None)
    assert 'GAMEPAD_MODIFIERS' in full and 'TERMINAL_CTRL_CLIPBOARD' in full


@pytest.mark.parametrize('text', [
    "# @platform: android\n# @platform: macos\n# @end\n",   # nested
    "# @end\n",                                              # stray end
    "# @platform: android\nX = 1\n",                         # unterminated
    "# @platform:\n# @end\n",                                # no platform
    "# @platform: beos\n# @end\n",                           # unknown platform
])
def test_malformed_blocks_raise(text):
    with pytest.raises(ValueError):
        template_for_platform(text, 'macos')


def test_create_default_config_filters_for_this_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    manager = ConfigManager()
    manager.config_dir = Path(str(tmp_path))
    manager.config_file = manager.config_dir / 'config.py'
    assert manager.create_default_config()
    written = manager.config_file.read_text(encoding='utf-8')
    assert written == template_for_platform(TEMPLATE, 'macos')
    assert 'GAMEPAD_MODIFIERS' not in written
