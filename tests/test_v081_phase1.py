"""Unit tests for v0.8.1 Phase 1:
- Updater source backup, max-3 retention, restore-only-source, git dirty guard
- Deleted built-in asset tombstones (no resurrection) & restore defaults
- P0 security: TTS prefetch path traversal guard & bounded 403/503 error decompression
"""

from __future__ import annotations

import gzip
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import legado_net, updater
from core.session import TavernStore
from routes import reader_tools


def _make_release_zip(files: dict[str, bytes], top_dir: str = "AGY-Tavern_v0.8.1") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(f"{top_dir}/{rel}", content)
    return buf.getvalue()


class _FakeHTTPResp:
    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args) -> None:
        return None


class TestV081Phase1(unittest.TestCase):
    def test_updater_backup_retention_and_restore_only_source(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            (root / "core").mkdir(parents=True)
            (root / "data" / "sessions").mkdir(parents=True)
            (root / "web_ui.py").write_bytes(b"# v0\n")
            (root / "core" / "mod.py").write_bytes(b"VER = 0\n")
            (root / "data" / "sessions" / "s1.json").write_text('{"keep":"v0"}', encoding="utf-8")

            dl_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.8.1/pkg.zip"
            backup_ids: list[str] = []
            for ver in (1, 2, 3, 4):
                zbytes = _make_release_zip(
                    {
                        "web_ui.py": f"# v{ver}\n".encode("utf-8"),
                        "core/mod.py": f"VER = {ver}\n".encode("utf-8"),
                        "data/sessions/s1.json": f'{{"hijack":{ver}}}'.encode("utf-8"),
                    }
                )
                with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp(zbytes)):
                    res = updater.apply_hot_update(
                        root, download_url=dl_url, prefer_git=False, mirrors=("",)
                    )
                self.assertTrue(res["ok"])
                self.assertTrue(res.get("backup_id"))
                backup_ids.append(res["backup_id"])

            self.assertEqual((root / "web_ui.py").read_bytes(), b"# v4\n")
            self.assertTrue(updater.is_protected_user_path("data/update_backups/abc/web_ui.py"))
            self.assertTrue(updater.is_protected_user_path("data/deleted_builtins.json"))

            # Max 3 backups retained
            backups = updater.list_update_backups(root)
            self.assertEqual(len(backups), 3)

            # Reject path traversal backup_id
            bad = updater.restore_update_backup(root, "../sessions")
            self.assertFalse(bad["ok"])

            # Restore newest backup (which holds v3 source) without touching data/
            (root / "data" / "sessions" / "s1.json").write_text('{"keep":"live_save"}', encoding="utf-8")
            rst = updater.restore_update_backup(root, backups[0]["id"])
            self.assertTrue(rst["ok"])
            self.assertEqual((root / "web_ui.py").read_bytes(), b"# v3\n")
            self.assertEqual((root / "core" / "mod.py").read_bytes(), b"VER = 3\n")
            self.assertEqual(
                (root / "data" / "sessions" / "s1.json").read_text(encoding="utf-8"),
                '{"keep":"live_save"}',
            )

    def test_updater_blocks_dirty_git_workspace(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            (root / "web_ui.py").write_text("# clean\n", encoding="utf-8")
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            # Dirty the workspace
            (root / "web_ui.py").write_text("# local edit\n", encoding="utf-8")
            dl_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.8.1/pkg.zip"
            res = updater.apply_hot_update(root, download_url=dl_url, prefer_git=False, mirrors=("",))
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("git_dirty"))
            self.assertTrue(res.get("dirty_files"))

    def test_deleted_builtins_not_resurrected_and_restore_defaults(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            store = TavernStore(root)
            store.save_scenario({"id": "builtin_sc", "name": "内置剧本", "acts": [{"id": "a1", "title": "幕一"}]})
            store.save_preset({"id": "p_keep", "name": "保留预设"})
            store.save_preset({"id": "p_del", "name": "待删预设"})
            (store.chars_dir / "c_del.json").write_text('{"id":"c_del","name":"待删角色"}', encoding="utf-8")
            (store.lore_dir / "l_del.json").write_text('{"id":"l_del","name":"待删世界书","entries":[]}', encoding="utf-8")

            # Commit baseline so git HEAD restore works
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "seed"], cwd=str(root), check=True, capture_output=True)

            # Delete assets via TavernStore methods
            self.assertTrue(store.delete_scenario("builtin_sc"))
            self.assertTrue(store.delete_preset("p_del"))
            self.assertTrue(store.delete_character("c_del"))
            self.assertTrue(store.delete_lorebook("l_del"))

            deleted = updater.load_deleted_builtins(root)
            self.assertIn("data/scenarios/builtin_sc.json", deleted)
            self.assertIn("data/presets/p_del.json", deleted)
            self.assertIn("data/characters/c_del.json", deleted)
            self.assertIn("data/lorebooks/l_del.json", deleted)

            # Hot update must NOT resurrect deleted built-ins (allow_dirty_git=True because test deleted files)
            zbytes = _make_release_zip(
                {
                    "web_ui.py": b"# updated\n",
                    "core/__init__.py": b"",
                    "data/scenarios/builtin_sc.json": b'{"id":"builtin_sc","name":"resurrected"}',
                    "data/presets/p_del.json": b'{"id":"p_del","name":"resurrected"}',
                    "data/characters/c_del.json": b'{"id":"c_del","name":"resurrected"}',
                    "data/lorebooks/l_del.json": b'{"id":"l_del","name":"resurrected"}',
                    "data/scenarios/brand_new_sc.json": b'{"id":"brand_new_sc","name":"new"}',
                }
            )
            dl_url = "https://github.com/qq836629074/AGY-Tavern/releases/download/v0.8.1/pkg.zip"
            with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp(zbytes)):
                res = updater.apply_hot_update(
                    root, download_url=dl_url, prefer_git=False, mirrors=("",), allow_dirty_git=True
                )
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(res["skipped_deleted_builtins_count"], 4)
            self.assertFalse((store.scenarios_dir / "builtin_sc.json").exists())
            self.assertFalse((store.presets_dir / "p_del.json").exists())
            self.assertTrue((store.scenarios_dir / "brand_new_sc.json").exists())

            # Re-saving unrecords tombstone
            store.save_preset({"id": "p_del", "name": "重建预设"})
            self.assertNotIn("data/presets/p_del.json", updater.load_deleted_builtins(root))

            # Restore defaults clears tombstones and restores missing files from git HEAD without overwriting existing
            rst = updater.restore_default_builtins(root)
            self.assertTrue(rst["ok"])
            self.assertEqual(updater.load_deleted_builtins(root), set())
            self.assertTrue((store.scenarios_dir / "builtin_sc.json").exists())
            self.assertTrue((store.chars_dir / "c_del.json").exists())
            self.assertEqual(
                json.loads((store.presets_dir / "p_del.json").read_text(encoding="utf-8"))["name"],
                "重建预设",
            )

    def test_tts_prefetch_blocks_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            secret_file = root / "secret.txt"
            secret_file.write_text("TOP_SECRET", encoding="utf-8")
            novel_dir = root / "data" / "novels" / "safe_book"
            (novel_dir / "chapters").mkdir(parents=True)
            (novel_dir / "manifest.json").write_text(
                json.dumps({"chapters": [{"title": "第一章", "file": "../../../secret.txt"}]}),
                encoding="utf-8",
            )

            class _FakeStore:
                def __init__(self, r: Path) -> None:
                    self.root = r

            class _FakeHandler:
                store = _FakeStore(root)

            # Traversal book_id
            self.assertFalse(reader_tools._is_safe_book_id("../sessions"))
            self.assertFalse(reader_tools._is_safe_book_id("a/b"))
            self.assertEqual(reader_tools._load_chapter_texts_for_tts_prefetch(_FakeHandler(), "../sessions", 0, 1), [])

            # Traversal manifest chapter filename
            self.assertEqual(reader_tools._load_chapter_texts_for_tts_prefetch(_FakeHandler(), "safe_book", 0, 1), [])

            # Traversal DB content_path outside data/
            class _FakeConn:
                def execute(self, *args, **kwargs):
                    class _Cur:
                        def fetchone(self_inner):
                            return ("章节", str(secret_file), 1)
                    return _Cur()

            class _FakeDB:
                def _get_conn(self):
                    return _FakeConn()

            with mock.patch("routes.reader_tools.ensure_reader_db", return_value=_FakeDB()):
                out = reader_tools._load_chapter_texts_for_tts_prefetch(_FakeHandler(), "online_book", 0, 1)
            self.assertEqual(out, [])

    def test_legado_net_bounded_error_body_decompression(self) -> None:
        small_gz = gzip.compress(b"<html>Just a moment</html>")
        out = legado_net._decompress_error_body_bounded(
            small_gz, content_encoding="gzip", max_decompressed_bytes=1024
        )
        self.assertEqual(out, b"<html>Just a moment</html>")

        # Gzip bomb (> 1024 bytes when decompressed, tiny compressed payload)
        bomb_gz = gzip.compress(b"A" * 100_000)
        self.assertLess(len(bomb_gz), 500)
        with self.assertRaises(legado_net.NetworkFetchError):
            legado_net._decompress_error_body_bounded(
                bomb_gz, content_encoding="gzip", max_decompressed_bytes=1024
            )


if __name__ == "__main__":
    unittest.main()
