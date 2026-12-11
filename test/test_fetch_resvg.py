"""tools/fetch_resvg.py: the SVG decoder the desktop bundles ship inside their
PuiKit. Offline: downloads are faked; the real assets are pinned by hash."""

import hashlib
import io
import os
import pathlib
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import fetch_resvg as fr  # noqa: E402

pytestmark = pytest.mark.host_only


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _asset(lib_name: str) -> bytes:
    """A stand-in for a release zip: the library and two crates' licenses."""
    top = "puikit-resvg-x"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{top}/{lib_name}", b"the library")
        z.writestr(f"{top}/manifest.json", "{}")
        z.writestr(f"{top}/licenses/INDEX.txt", "Crates linked into puikit-resvg\n")
        z.writestr(f"{top}/licenses/resvg-0.51.0/LICENSE-MIT", "MIT text of resvg")
        z.writestr(f"{top}/licenses/tiny-skia-0.12.0/LICENSE", "BSD text of tiny-skia")
    return buf.getvalue()


def _serve(monkeypatch, target: str, body: bytes) -> list:
    monkeypatch.setitem(fr.PINS, target, (hashlib.sha256(body).hexdigest(), fr.PINS[target][1]))
    fetched = []
    monkeypatch.setattr(fr.urllib.request, "urlopen",
                        lambda req, timeout=None: fetched.append(req.full_url) or _Resp(body))
    return fetched


def test_every_desktop_target_is_pinned_by_hash():
    assert set(fr.PINS) == set(fr.ASSET_TARGET) == {"macos", "windows-x64", "windows-arm64"}
    for sha, name in fr.PINS.values():
        assert len(sha) == 64 and int(sha, 16) >= 0
        assert name in ("libpuikit-resvg.dylib", "puikit-resvg.dll")
    assert fr.RESVG_VERSION in fr.TAG


def test_the_pins_are_puikits_own_when_its_checkout_is_beside():
    script = pathlib.Path(__file__).resolve().parents[2] / "puikit" / "scripts" / "fetch_resvg.py"
    if not script.exists():
        pytest.skip("no ../puikit checkout")
    text = script.read_text(encoding="utf-8")
    assert f'TAG = "{fr.TAG}"' in text
    for target, (sha, _name) in fr.PINS.items():
        assert f'"{fr.ASSET_TARGET[target]}": "{sha}"' in text


@pytest.mark.parametrize("target", sorted(fr.PINS))
def test_fetch_puts_the_library_in_dest_and_joins_the_licenses(tmp_path, monkeypatch, target):
    lib_name = fr.PINS[target][1]
    fetched = _serve(monkeypatch, target, _asset(lib_name))
    out = fr.fetch(target, str(tmp_path / "bin"), str(tmp_path / "cache"))
    assert fetched and fr.TAG in fetched[0] and fr.ASSET_TARGET[target] in fetched[0]
    assert out == str(tmp_path / "bin" / lib_name)
    assert open(out, "rb").read() == b"the library"
    notice = open(fr.notice_path(target, str(tmp_path / "cache")), encoding="utf-8").read()
    assert notice.startswith("Crates linked into puikit-resvg")
    assert "resvg-0.51.0/LICENSE-MIT" in notice and "MIT text of resvg" in notice
    assert "BSD text of tiny-skia" in notice
    fetched.clear()
    fr.fetch(target, str(tmp_path / "bin"), str(tmp_path / "cache"))  # cached: no fetch
    assert not fetched


def test_print_notices_names_the_joined_licenses(tmp_path, monkeypatch, capsys):
    _serve(monkeypatch, "windows-x64", _asset("puikit-resvg.dll"))
    assert fr.main(["--target", "windows-x64", "--cache", str(tmp_path), "--print-notices"]) == 0
    name, path = capsys.readouterr().out.strip().split("=", 1)
    assert name == fr.NOTICE_NAME and "resvg" in name
    assert "MIT text of resvg" in open(path, encoding="utf-8").read()


def test_a_download_that_does_not_match_its_pin_stops_the_build(tmp_path, monkeypatch):
    monkeypatch.setitem(fr.PINS, "macos", ("0" * 64, "libpuikit-resvg.dylib"))
    monkeypatch.setattr(fr.urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp(b"something else"))
    with pytest.raises(SystemExit, match="SHA-256"):
        fr.download("macos", str(tmp_path))
    assert not list(tmp_path.iterdir())


def test_an_asset_without_licenses_stops_the_build(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x/puikit-resvg.dll", b"lib")
    _serve(monkeypatch, "windows-arm64", buf.getvalue())
    with pytest.raises(SystemExit, match="license"):
        fr.fetch("windows-arm64", str(tmp_path / "bin"), str(tmp_path / "cache"))


def test_the_installed_puikit_has_the_resvg_binding():
    fr.require_puikit_resvg()


def test_a_puikit_without_the_binding_stops_the_build(tmp_path, monkeypatch):
    class _Spec:
        submodule_search_locations = [str(tmp_path)]
    monkeypatch.setattr(fr.importlib.util, "find_spec", lambda name: _Spec())
    with pytest.raises(SystemExit, match="1.56.0"):
        fr.require_puikit_resvg()
