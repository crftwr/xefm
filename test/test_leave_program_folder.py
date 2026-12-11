"""XeFM moves off its own install folder as working directory (#1174), so a
program it starts does not keep that folder in use.

Run with: python -m pytest test/test_leave_program_folder.py -v
"""

import os

from xefm.app import _leave_program_folder


def _tree(tmp_path):
    install = tmp_path / "XeFM"
    (install / "runtime").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    return str(install), str(install / "XeFM.exe"), str(home), str(work)


def test_started_in_the_install_folder_moves_home(tmp_path):
    install, exe, home, _ = _tree(tmp_path)
    assert _leave_program_folder(install, exe, home) == home


def test_started_inside_the_install_folder_moves_home(tmp_path):
    install, exe, home, _ = _tree(tmp_path)
    assert _leave_program_folder(os.path.join(install, "runtime"), exe, home) == home


def test_a_folder_the_user_chose_is_kept(tmp_path):
    _, exe, home, work = _tree(tmp_path)
    assert _leave_program_folder(work, exe, home) is None


def test_a_sibling_with_the_same_prefix_is_not_inside(tmp_path):
    install, exe, home, _ = _tree(tmp_path)
    sibling = install + "-data"
    os.mkdir(sibling)
    assert _leave_program_folder(sibling, exe, home) is None


def test_no_move_without_a_home_to_go_to(tmp_path):
    install, exe, _, _ = _tree(tmp_path)
    assert _leave_program_folder(install, exe, str(tmp_path / "missing")) is None


def test_no_move_when_home_is_the_program_folder(tmp_path):
    install, exe, _, _ = _tree(tmp_path)
    assert _leave_program_folder(install, exe, install) is None
