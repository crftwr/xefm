"""XeFM Pocket fetches no code (Google Play's policy on downloaded code,
doc/dev/ANDROID_PLAY_RELEASE_SYSTEM.md section 6): no extension from GitHub
or a URL, no online upgrade, no pip, no Check for Updates. A package already
on the device still installs."""

import os

import pytest

from xefm import updates


def test_android_is_an_install_kind_of_its_own():
    assert updates.install_kind("/data/user/0/dev.xefm.pocket/files/chaquopy/xefm",
                                platform="android") == "android"


def test_android_fetches_no_code_and_offers_no_update_check():
    assert not updates.fetches_code("android")
    assert not updates.offers_update_check("android")
    for kind in ("pip", "zip", "dmg", "msix", "source"):
        assert updates.fetches_code(kind)


@pytest.fixture
def pocket_app(tmp_path, monkeypatch):
    from puikit.backends import create_backend
    from xefm import app as xefm_app
    from xefm.state_manager import XeFMStateManager
    monkeypatch.setattr(updates, "install_kind", lambda *a, **k: "android")
    root = os.path.realpath(str(tmp_path))
    backend = create_backend("memory")
    backend.open()
    try:
        app = xefm_app.XeFMApp(backend, root, root, left_provided=True, right_provided=True,
                               state_manager=XeFMStateManager(db_path=os.path.join(root, "s.db")))
        app.file_monitor.stop_monitoring()
        app.file_monitor.enabled = False
        logged = []
        monkeypatch.setattr(app, "log_info", logged.append)
        monkeypatch.setattr(app, "log_warning", logged.append)
        monkeypatch.setattr(app, "log_error", logged.append)
        yield app, logged
    finally:
        backend.close()


@pytest.mark.parametrize("source", ["github:someone/ext", "https://example.com/ext.zip"])
def test_a_remote_extension_is_refused_before_anything_is_fetched(pocket_app, source):
    app, logged = pocket_app
    heard = []
    app._fetch_extension(source, done=heard.append)
    assert not app._ext_fetch_busy
    assert heard[0]["status"] == "refused" and source in heard[0]["message"]
    assert logged == [heard[0]["message"]]


def test_a_package_on_the_device_still_goes_to_the_check(pocket_app, tmp_path):
    app, _logged = pocket_app
    heard = []
    app._fetch_extension(str(tmp_path / "no-such-package"), done=heard.append)
    assert app._ext_fetch_busy or heard  # fetched (and failing), not refused
    assert not heard or heard[0]["status"] != "refused"


def test_extension_updates_python_packages_and_update_check_do_nothing(pocket_app):
    app, logged = pocket_app
    app.check_extension_updates()
    app.sync_python_packages()
    app.check_for_updates()
    assert not app._ext_updates_busy and not app._python_packages_syncing
    assert not app._update_check_busy
    assert len(logged) == 3 and all("XeFM for Android" in m for m in logged)


def test_the_menus_leave_out_what_would_fetch(pocket_app):
    app, _logged = pocket_app

    def labels(items):
        for item in items:
            yield getattr(item, "label", "")
            submenu = getattr(item, "submenu", None)
            if submenu is not None:
                yield from labels(submenu.items)

    shown = list(labels(app._build_menu().items))
    assert "Install Extension…" in shown
    for gone in ("Check for Extension Updates", "Sync Python Packages", "Check for Updates"):
        assert not any(label.startswith(gone) for label in shown), gone
