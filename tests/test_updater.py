"""Unit tests for Module 0 hardening and Module 1 GitHub updater (pure stdlib + mocks)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import updater


class _FakeHTTPResponse:
    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def _make_release_zip_bytes(files: dict[str, bytes], top_dir: str = "AGY-Tavern_v0.4.1") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(f"{top_dir}/{rel}", content)
    return buf.getvalue()


class TestUpdater(unittest.TestCase):
    def test_semver_comparison(self) -> None:
        self.assertEqual(updater.parse_semver("v0.4.0"), (0, 4, 0))
        self.assertTrue(updater.is_newer_version("v0.4.1", "0.4.0"))
        self.assertTrue(updater.is_newer_version("v1.0.0", "0.9.9"))
        self.assertFalse(updater.is_newer_version("v0.4.0", "0.4.0"))
        self.assertFalse(updater.is_newer_version("v0.3.2", "0.4.0"))

    def test_build_download_candidates_mirror_order(self) -> None:
        url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.4.1/AGY-Tavern_v0.4.1_Windows.zip"
        cands = updater.build_download_candidates(url)
        self.assertGreaterEqual(len(cands), 3)
        self.assertTrue(cands[0].startswith(updater.DEFAULT_MIRROR_PREFIXES[0]))
        self.assertEqual(cands[-1], url)

    def test_check_for_updates_mocked(self) -> None:
        fake_release = {
            "tag_name": "v0.4.5",
            "name": "v0.4.5 Release",
            "body": "## What's New\n- Amazing update",
            "html_url": "https://github.com/qq836629074/AGY-Tavern/releases/tag/v0.4.5",
            "assets": [
                {
                    "name": "AGY-Tavern_v0.4.5_Windows.zip",
                    "browser_download_url": "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.4.5/AGY-Tavern_v0.4.5_Windows.zip",
                    "size": 1024000,
                }
            ],
        }
        payload = json.dumps(fake_release).encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
            res = updater.check_for_updates(current_version="0.4.0")
        self.assertTrue(res["ok"])
        self.assertTrue(res["has_update"])
        self.assertEqual(res["latest_version"], "0.4.5")
        self.assertIn("AGY-Tavern_v0.4.5_Windows.zip", res["download_url"])

    def test_apply_hot_update_preserves_user_data_and_falls_back_mirror(self) -> None:
        zip_bytes = _make_release_zip_bytes(
            {
                "web_ui.py": b"# new web_ui v0.4.5\n",
                "core/updater.py": b"APP_VERSION = '0.4.5'\n",
                "web/app.js": b"// updated app\n",
                "data/api_config.json": b'{"secret":"SHOULD_NOT_OVERWRITE"}',
                "data/config.json": b'{"tavern_mode":false}',
                "data/directives.json": b"[]",
                "data/sessions/s1.json": b'{"hijack":true}',
                "data/avatars/hero.png": b"FAKEPNG",
                "data/backgrounds/custom_bg.webp": b"FAKEBG",
                "data/novels/book1.json": b"{}",
                "data/characters/custom_oc.json": b'{"name":"overwrite_attempt"}',
                "data/characters/brand_new_official.json": b'{"name":"new_card"}',
                "runtime/python.exe": b"BAD",
            }
        )

        calls: list[str] = []

        def fake_urlopen(req, timeout=45.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            calls.append(url)
            if len(calls) == 1:
                # First mirror returns HTML error page -> must fail zip check & fallback
                return _FakeHTTPResponse(b"<html>502 Bad Gateway</html>")
            return _FakeHTTPResponse(zip_bytes)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "core").mkdir()
            (root / "web").mkdir()
            (root / "runtime").mkdir()
            for sub in ("sessions", "avatars", "backgrounds", "novels", "characters"):
                (root / "data" / sub).mkdir(parents=True)

            (root / "web_ui.py").write_bytes(b"# old web_ui\n")
            (root / "data" / "api_config.json").write_text('{"key":"MY_REAL_KEY"}', encoding="utf-8")
            (root / "data" / "config.json").write_text('{"user":true}', encoding="utf-8")
            (root / "data" / "directives.json").write_text('["keep"]', encoding="utf-8")
            (root / "data" / "sessions" / "s1.json").write_text('{"keep":"save"}', encoding="utf-8")
            (root / "data" / "avatars" / "hero.png").write_bytes(b"REAL_AVATAR")
            (root / "data" / "backgrounds" / "custom_bg.webp").write_bytes(b"REAL_BG")
            (root / "data" / "novels" / "book1.json").write_text('{"real":1}', encoding="utf-8")
            (root / "data" / "characters" / "custom_oc.json").write_text('{"name":"MY_OC"}', encoding="utf-8")
            (root / "runtime" / "python.exe").write_bytes(b"REAL_PYTHON")

            dl_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.4.5/AGY-Tavern.zip"
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                res = updater.apply_hot_update(
                    root,
                    download_url=dl_url,
                    prefer_git=False,
                    mirrors=("https://ghfast.top/", ""),
                )

            self.assertTrue(res["ok"])
            self.assertEqual(len(calls), 2)
            # Source files updated
            self.assertEqual((root / "web_ui.py").read_bytes(), b"# new web_ui v0.4.5\n")
            self.assertEqual((root / "core" / "updater.py").read_bytes(), b"APP_VERSION = '0.4.5'\n")
            self.assertTrue((root / "data" / "characters" / "brand_new_official.json").exists())
            # User personal data & existing OC preserved
            self.assertEqual((root / "data" / "api_config.json").read_text(encoding="utf-8"), '{"key":"MY_REAL_KEY"}')
            self.assertEqual((root / "data" / "sessions" / "s1.json").read_text(encoding="utf-8"), '{"keep":"save"}')
            self.assertEqual((root / "data" / "avatars" / "hero.png").read_bytes(), b"REAL_AVATAR")
            self.assertEqual((root / "data" / "backgrounds" / "custom_bg.webp").read_bytes(), b"REAL_BG")
            self.assertEqual((root / "data" / "characters" / "custom_oc.json").read_text(encoding="utf-8"), '{"name":"MY_OC"}')
            self.assertEqual((root / "runtime" / "python.exe").read_bytes(), b"REAL_PYTHON")

    def test_security_url_whitelist_dotfile_protection_and_symlink_block(self) -> None:
        # 1) Reject arbitrary/non-HTTPS/non-official URLs
        for bad in (
            "http://github.com/qq836629074/AGY-Tavern/releases/download/v0.4.0/a.zip",
            "https://evil.example.com/AGY-Tavern.zip",
            "file:///C:/Windows/win.ini",
            "https://ghfast.top/https://evil.example.com/payload.zip",
        ):
            with self.assertRaises(ValueError):
                updater.validate_update_download_url(bad)
            res = updater.apply_hot_update(Path(tempfile.gettempdir()), download_url=bad, prefer_git=False)
            self.assertFalse(res["ok"])

        # Official & mirrored official URLs pass
        ok_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.4.1/AGY-Tavern.zip"
        self.assertEqual(updater.validate_update_download_url(ok_url), ok_url)
        self.assertTrue(updater.validate_update_download_url(updater.DEFAULT_MIRROR_PREFIXES[0] + ok_url))

        # 2) Dotfile protection (.env and .git/) must NOT be defeated by leading-dot stripping
        for protected in (".env", "./.env", ".git/config", "./.git/HEAD", "data/sessions/s1.json"):
            self.assertTrue(updater.is_protected_user_path(protected), f"Must protect {protected}")
        self.assertFalse(updater.is_protected_user_path("./web_ui.py"))

        # 3) ZIP Unix symlink entry must be ignored during extraction
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            zpath = Path(td) / "mal.zip"
            with zipfile.ZipFile(zpath, "w") as zf:
                zf.writestr("pkg/web_ui.py", b"# ok\n")
                zf.writestr("pkg/core/__init__.py", b"")
                sym = zipfile.ZipInfo("pkg/evil_link")
                sym.create_system = 3
                sym.external_attr = (0o120777 << 16)
                zf.writestr(sym, b"/etc/passwd")
            extracted = updater._safe_extract_zip(zpath, Path(td) / "out")
            self.assertTrue((extracted / "web_ui.py").is_file())
            self.assertFalse((extracted / "evil_link").exists())


if __name__ == "__main__":
    unittest.main()
