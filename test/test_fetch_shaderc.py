"""tools/fetch_shaderc.py: the shader compiler the Windows build fetches to
make its HLSL bundle. Offline: downloads are faked; the real assets are pinned
by hash."""

import hashlib
import io
import os
import pathlib
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import fetch_shaderc as fs  # noqa: E402

pytestmark = pytest.mark.host_only


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _asset(target: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{fs.TAG}-{target}/{fs.library_name(target)}", b"the library")
    return buf.getvalue()


def _serve(monkeypatch, target: str, body: bytes) -> list:
    monkeypatch.setitem(fs.PINS, target, hashlib.sha256(body).hexdigest())
    fetched = []
    monkeypatch.setattr(fs.urllib.request, "urlopen",
                        lambda req, timeout=None: fetched.append(req.full_url) or _Resp(body))
    return fetched


def test_every_target_is_pinned_by_hash():
    assert set(fs.PINS) == {"macos-universal", "windows-x64", "windows-arm64"}
    for sha in fs.PINS.values():
        assert len(sha) == 64 and int(sha, 16) >= 0


def test_the_pins_are_puikits_own_when_its_checkout_is_beside():
    script = pathlib.Path(__file__).resolve().parents[2] / "puikit" / "scripts" / "fetch_shaderc.py"
    if not script.exists():
        pytest.skip("no ../puikit checkout")
    text = script.read_text(encoding="utf-8")
    assert f'TAG = "{fs.TAG}"' in text
    for target, sha in fs.PINS.items():
        assert f'"{target}": "{sha}"' in text


def test_the_library_lands_in_dest_and_a_second_fetch_downloads_nothing(tmp_path, monkeypatch):
    body = _asset("windows-x64")
    fetched = _serve(monkeypatch, "windows-x64", body)
    out = fs.fetch(str(tmp_path), "windows-x64")
    assert pathlib.Path(out) == tmp_path / "puikit-shaderc.dll"
    assert pathlib.Path(out).read_bytes() == b"the library"
    assert fs.fetch(str(tmp_path), "windows-x64") == out
    assert len(fetched) == 1 and fs.TAG in fetched[0] and fetched[0].endswith("-windows-x64.zip")


def test_a_download_off_its_pin_is_refused(tmp_path, monkeypatch):
    _serve(monkeypatch, "windows-arm64", _asset("windows-arm64"))
    monkeypatch.setitem(fs.PINS, "windows-arm64", "0" * 64)
    with pytest.raises(SystemExit, match="SHA-256"):
        fs.fetch(str(tmp_path), "windows-arm64")
    assert not list(tmp_path.glob("*.zip")) and not list(tmp_path.glob("*.dll"))


def test_the_target_is_this_pythons(monkeypatch):
    monkeypatch.setattr(fs.sys, "platform", "win32")
    monkeypatch.setattr(fs.sysconfig, "get_platform", lambda: "win-amd64")
    assert fs.host_target() == "windows-x64"
    monkeypatch.setattr(fs.sysconfig, "get_platform", lambda: "win-arm64")
    assert fs.host_target() == "windows-arm64"
    monkeypatch.setattr(fs.sys, "platform", "linux")
    assert fs.host_target() is None
