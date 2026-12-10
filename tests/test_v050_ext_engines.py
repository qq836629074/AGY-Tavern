"""Comprehensive unit tests for v0.5.0 Pillar 5 — External Engine Extension Center.

Uses pure stdlib `http.server.ThreadingHTTPServer` mocks (zero external network calls) to verify:
- Default-disabled safety & secret redaction (`core/ext_config.py`)
- ComfyUI checkpoint fetch, workflow placeholder rendering, async 6-expression sprite forge,
  single-slot reroll, mid-batch cancel, and 16:9 floor CG generation (`core/ext_image.py`)
- SD Forge checkpoint fetch, txt2img, neural rembg success & failure graceful fallback
- GPT-SoVITS v2 + legacy v1 auto-fallback, SiliconFlow CosyVoice2, Custom HTTP TTS template,
  quotes-only extraction, built-in BA/Arknights 5s cache reuse, and deterministic cache hits (`core/ext_voice.py`).
"""

from __future__ import annotations

import base64
import json
import struct
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.ext_config import (
    ext_config_path,
    load_ext_config,
    probe_image_engine,
    probe_voice_engine,
    redact_ext_config,
    save_ext_config,
)
from core.ext_image import (
    DEFAULT_COMFYUI_PORTRAIT_WORKFLOW,
    SPRITE_FORGE_SLOTS,
    ExtEngineDisabledError,
    cancel_image_job,
    fetch_checkpoints,
    generate_single_image,
    get_image_job_status,
    list_floor_cgs,
    render_workflow_template,
    resolve_cg_file,
    start_floor_cg_job,
    start_sprite_forge_job,
    start_sprite_slot_reroll,
)
from core.ext_voice import (
    clear_voice_cache,
    extract_spoken_dialogue,
    find_builtin_voice_ref,
    get_voice_cache_stats,
    resolve_cached_voice_file,
    synthesize_speech,
)
from core.session import TavernStore


def _make_valid_png(tag: bytes = b"RAW") -> bytes:
    """Create a minimal valid PNG byte sequence (>= 64 bytes) carrying a marker tag."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    txt_data = b"tag\x00" + tag + b"_" + (b"x" * 32)
    txt = struct.pack(">I", len(txt_data)) + b"tEXt" + txt_data + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\xaeB`\x82"
    return sig + ihdr + txt + iend


def _make_valid_wav(payload_len: int = 256) -> bytes:
    """Create a minimal valid RIFF WAVE header + PCM payload."""
    data = b"\x00\x01" * (payload_len // 2)
    riff_size = 36 + len(data)
    hdr = (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
        + b"data"
        + struct.pack("<I", len(data))
    )
    return hdr + data


def _make_valid_mp3(size: int = 512) -> bytes:
    """Create a minimal valid ID3-tagged MP3 byte sequence."""
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + (b"\xff\xfb\x90\x00" * (size // 4))


PNG_RAW = _make_valid_png(b"RAW")
PNG_REMBG = _make_valid_png(b"REMBG_CUTOUT")
WAV_BYTES = _make_valid_wav(256)
MP3_BYTES = _make_valid_mp3(512)


class _MockServer:
    """Lightweight ThreadingHTTPServer wrapper for deterministic local endpoint tests."""

    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _wait_job(job_id: str, timeout: float = 8.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = get_image_job_status(job_id)
        if st.get("status") not in ("queued", "running"):
            return st
        time.sleep(0.03)
    return get_image_job_status(job_id)


class TestExtConfigAndDefaultSafety(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = TavernStore(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_disabled_and_never_calls_remote(self) -> None:
        cfg = load_ext_config(self.store)
        self.assertFalse(cfg["image"]["enabled"])
        self.assertFalse(cfg["voice"]["enabled"])
        self.assertEqual(cfg["image"]["provider"], "comfyui")
        self.assertEqual(cfg["voice"]["provider"], "gpt_sovits")
        self.assertTrue(cfg["voice"]["quotes_only"])
        self.assertTrue(cfg["voice"]["reuse_builtin_voice_ref"])
        self.assertFalse(ext_config_path(self.store).exists())

        with self.assertRaises(ExtEngineDisabledError):
            generate_single_image(self.store, prompt="1girl")

        with self.assertRaises(ExtEngineDisabledError):
            start_sprite_forge_job(self.store, avatar_key="alice", character_prompt="1girl")

        with self.assertRaises(ExtEngineDisabledError):
            start_floor_cg_job(self.store, session_id="s1", floor=1, scene_prompt="sunset")

        vres = synthesize_speech(self.store, text="“你好！”", actor="日奈")
        self.assertFalse(vres["ok"])
        self.assertTrue(vres["disabled"])
        self.assertTrue(vres["skipped"])

    def test_secret_redaction_and_preserve_on_masked_save(self) -> None:
        saved = save_ext_config(self.store, {
            "image": {
                "api_key": "sk-image-secret-9876",
                "headers": {"X-Api-Key": "hdr-secret-4321", "X-Custom": "plain"},
            },
            "voice": {
                "api_key": "sk-voice-secret-5555",
                "custom_http_template": {
                    "url": "http://127.0.0.1:9999/tts",
                    "headers": {"Authorization": "Bearer super-secret-token"},
                },
            },
        })
        self.assertEqual(saved["image"]["api_key"], "sk-image-secret-9876")
        redacted = redact_ext_config(saved)
        self.assertTrue(redacted["image"]["has_api_key"])
        self.assertIn("****", redacted["image"]["api_key"])
        self.assertNotIn("98765", redacted["image"]["api_key"])
        self.assertNotEqual(redacted["image"]["api_key"], "sk-image-secret-9876")
        self.assertIn("****", redacted["image"]["headers"]["X-Api-Key"])
        self.assertEqual(redacted["image"]["headers"]["X-Custom"], "plain")
        self.assertIn("****", redacted["voice"]["api_key"])
        self.assertIn("****", redacted["voice"]["custom_http_template"]["headers"]["Authorization"])

        # Re-saving frontend redacted payload MUST NOT overwrite raw secrets!
        resaved = save_ext_config(self.store, {
            "image": {
                "enabled": True,
                "api_key": redacted["image"]["api_key"],
                "headers": redacted["image"]["headers"],
            },
            "voice": {
                "api_key": redacted["voice"]["api_key"],
                "custom_http_template": {
                    "headers": redacted["voice"]["custom_http_template"]["headers"],
                },
            },
        })
        self.assertTrue(resaved["image"]["enabled"])
        self.assertEqual(resaved["image"]["api_key"], "sk-image-secret-9876")
        self.assertEqual(resaved["image"]["headers"]["X-Api-Key"], "hdr-secret-4321")
        self.assertEqual(resaved["voice"]["api_key"], "sk-voice-secret-5555")
        self.assertEqual(
            resaved["voice"]["custom_http_template"]["headers"]["Authorization"],
            "Bearer super-secret-token",
        )

        # Explicit clear_api_key clears it
        cleared = save_ext_config(self.store, {"voice": {"clear_api_key": True}})
        self.assertEqual(cleared["voice"]["api_key"], "")

    def test_invalid_url_rejected(self) -> None:
        with self.assertRaises(ValueError):
            save_ext_config(self.store, {"image": {"base_url": "file:///etc/passwd"}})


class TestComfyUIAndForgeImageEngines(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = TavernStore(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_workflow_placeholder_rendering_with_quotes_and_numbers(self) -> None:
        rendered = render_workflow_template(
            DEFAULT_COMFYUI_PORTRAIT_WORKFLOW,
            {
                "prompt": '1girl, "silver hair"\nsmiling',
                "negative_prompt": "lowres",
                "ckpt_name": "animagineXL_v31.safetensors",
                "width": 768,
                "height": 1152,
                "seed": 424242,
            },
        )
        self.assertEqual(rendered["1"]["inputs"]["ckpt_name"], "animagineXL_v31.safetensors")
        self.assertEqual(rendered["2"]["inputs"]["text"], '1girl, "silver hair"\nsmiling')
        self.assertIsInstance(rendered["4"]["inputs"]["width"], int)
        self.assertEqual(rendered["4"]["inputs"]["width"], 768)
        self.assertEqual(rendered["4"]["inputs"]["height"], 1152)
        self.assertEqual(rendered["5"]["inputs"]["seed"], 424242)

    def test_comfyui_checkpoints_sprite_batch_reroll_cancel_and_floor_cg(self) -> None:
        state: dict[str, Any] = {
            "prompts": [],
            "history_polls": {},
            "delay_prompt": 0.0,
            "interrupted": 0,
        }

        class ComfyHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/object_info/CheckpointLoaderSimple":
                    body = json.dumps({
                        "CheckpointLoaderSimple": {
                            "input": {
                                "required": {
                                    "ckpt_name": [["animagineXL_v31.safetensors", "ponyV6.safetensors"]]
                                }
                            }
                        }
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parsed.path.startswith("/history/"):
                    pid = parsed.path.split("/history/", 1)[1]
                    n = state["history_polls"].get(pid, 0) + 1
                    state["history_polls"][pid] = n
                    if n == 1:
                        # First poll returns empty (still running)
                        body = b"{}"
                    else:
                        body = json.dumps({
                            pid: {
                                "status": {"status_str": "success", "completed": True},
                                "outputs": {
                                    "7": {
                                        "images": [
                                            {"filename": f"{pid}.png", "subfolder": "", "type": "output"}
                                        ]
                                    }
                                },
                            }
                        }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parsed.path == "/view":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.end_headers()
                    self.wfile.write(PNG_RAW)
                    return

                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length else b"{}"
                if self.path == "/interrupt":
                    state["interrupted"] += 1
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                if self.path == "/prompt":
                    if state["delay_prompt"] > 0:
                        time.sleep(state["delay_prompt"])
                    obj = json.loads(raw_body.decode("utf-8"))
                    pid = f"pid_{len(state['prompts']) + 1}"
                    state["prompts"].append(obj["prompt"])
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"prompt_id": pid}).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

        srv = _MockServer(ComfyHandler)
        self.addCleanup(srv.close)

        save_ext_config(self.store, {
            "image": {
                "enabled": True,
                "provider": "comfyui",
                "base_url": srv.base_url,
                "checkpoint": "animagineXL_v31.safetensors",
            }
        })

        # 1. Auto-fetch checkpoints
        ck = fetch_checkpoints(self.store)
        self.assertTrue(ck["ok"])
        self.assertEqual(ck["checkpoints"], ["animagineXL_v31.safetensors", "ponyV6.safetensors"])

        # 2. 6-expression consistent-seed async sprite forge
        job = start_sprite_forge_job(
            self.store,
            avatar_key="hina_test",
            character_prompt="1girl, purple hair, halo",
            base_seed=777888,
            poll_interval=0.02,
        )
        done = _wait_job(job["job_id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["succeeded"], 6)
        self.assertEqual(done["percent"], 100)
        for slot in SPRITE_FORGE_SLOTS:
            fp = self.store.avatars_dir / "hina_test" / "sprites" / f"{slot}.png"
            self.assertTrue(fp.is_file(), f"missing sprite slot {slot}")
            self.assertEqual(done["slots"][slot]["seed"], 777888)
        # Verify fixed base_seed sent across all 6 ComfyUI prompts
        seeds_sent = [p["5"]["inputs"]["seed"] for p in state["prompts"]]
        self.assertEqual(seeds_sent, [777888] * 6)

        # 3. Single-slot reroll with fresh seed
        reroll = start_sprite_slot_reroll(
            self.store,
            avatar_key="hina_test",
            slot="shy",
            character_prompt="1girl, purple hair, halo",
            seed=999111,
            poll_interval=0.02,
        )
        rdone = _wait_job(reroll["job_id"])
        self.assertEqual(rdone["status"], "done")
        self.assertEqual(rdone["total"], 1)
        self.assertEqual(rdone["slots"]["shy"]["seed"], 999111)

        # 4. 16:9 Floor story CG generation + index metadata + traversal check
        cg_job = start_floor_cg_job(
            self.store,
            session_id="sess_demo",
            floor=12,
            scene_prompt="rooftop sunset sakura",
            seed=333444,
            poll_interval=0.02,
        )
        cg_done = _wait_job(cg_job["job_id"])
        self.assertEqual(cg_done["status"], "done")
        cg_rec = cg_done["result"]
        self.assertEqual(cg_rec["width"], 1280)
        self.assertEqual(cg_rec["height"], 720)
        self.assertEqual(cg_rec["floor"], 12)
        cgs = list_floor_cgs(self.store, session_id="sess_demo")
        self.assertEqual(len(cgs), 1)
        self.assertIsNotNone(resolve_cg_file(self.store, cg_rec["filename"]))
        self.assertIsNone(resolve_cg_file(self.store, "../ext_engines.json"))

        # 5. Mid-batch cancellation stops remaining slots cleanly
        state["delay_prompt"] = 0.15
        c_job = start_sprite_forge_job(
            self.store,
            avatar_key="cancel_char",
            character_prompt="1girl, blue hair",
            base_seed=101,
            poll_interval=0.02,
        )
        time.sleep(0.05)
        cancel_image_job(c_job["job_id"])
        c_done = _wait_job(c_job["job_id"])
        self.assertEqual(c_done["status"], "cancelled")
        self.assertLess(c_done["succeeded"], 6)

    def test_sd_forge_txt2img_and_rembg_success_and_fallback(self) -> None:
        forge_state = {"rembg_fail": False, "last_txt2img": None}

        class ForgeHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/sdapi/v1/sd-models":
                    models = [
                        {"title": "illustriousXL_v1.safetensors [abc123]", "model_name": "illustriousXL_v1"},
                        {"title": "novaAnimeXL.safetensors [def456]", "model_name": "novaAnimeXL"},
                    ]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(models).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                obj = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/sdapi/v1/txt2img":
                    forge_state["last_txt2img"] = obj
                    resp = {"images": [base64.b64encode(PNG_RAW).decode("ascii")]}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode("utf-8"))
                    return
                if self.path == "/sdapi/v1/extra-single-image":
                    if forge_state["rembg_fail"]:
                        self.send_response(404)
                        self.end_headers()
                        self.wfile.write(b'{"detail":"rembg extension not installed"}')
                        return
                    resp = {"image": base64.b64encode(PNG_REMBG).decode("ascii")}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(resp).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

        srv = _MockServer(ForgeHandler)
        self.addCleanup(srv.close)

        save_ext_config(self.store, {
            "image": {
                "enabled": True,
                "provider": "sd_forge",
                "base_url": srv.base_url,
                "checkpoint": "illustriousXL_v1.safetensors [abc123]",
                "neural_rembg": True,
            }
        })

        probe = probe_image_engine(self.store)
        self.assertTrue(probe["ok"])
        self.assertEqual(probe["count"], 2)
        self.assertIn("illustriousXL_v1.safetensors [abc123]", probe["checkpoints"])

        # Neural rembg succeeds
        res_ok = generate_single_image(self.store, mode="sprite", prompt="1girl, smile", seed=12345)
        self.assertEqual(res_ok["bytes"], PNG_REMBG)
        self.assertTrue(res_ok["rembg_applied"])
        self.assertFalse(res_ok["rembg_fallback"])
        self.assertEqual(
            forge_state["last_txt2img"]["override_settings"]["sd_model_checkpoint"],
            "illustriousXL_v1.safetensors [abc123]",
        )

        # Neural rembg unavailable -> graceful fallback (raw PNG + rembg_fallback=True, NEVER crashes)
        forge_state["rembg_fail"] = True
        res_fb = generate_single_image(self.store, mode="sprite", prompt="1girl, smile", seed=12345)
        self.assertEqual(res_fb["bytes"], PNG_RAW)
        self.assertFalse(res_fb["rembg_applied"])
        self.assertTrue(res_fb["rembg_fallback"])


class TestExtVoiceEngines(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = TavernStore(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_quotes_only_extraction(self) -> None:
        mixed = '她轻轻叹了口气，望向窗外。“今晚的星光真温柔啊。”随后又笑着补充道：「明天记得早点来找我！」'
        spoken = extract_spoken_dialogue(mixed, quotes_only=True)
        self.assertEqual(spoken, "今晚的星光真温柔啊。 明天记得早点来找我！")

        pure_narration = "微风拂过寂静的庭院，樱花缓缓飘落在石阶上，四周鸦雀无声。"
        self.assertEqual(extract_spoken_dialogue(pure_narration, quotes_only=True), "")
        self.assertIn("微风拂过", extract_spoken_dialogue(pure_narration, quotes_only=False))

        jp_double = '『准备好了吗？』她问。"Yes, let us go!"'
        self.assertEqual(extract_spoken_dialogue(jp_double, quotes_only=True), "准备好了吗？ Yes, let us go!")

    def test_builtin_ba_and_arknights_cache_reuse(self) -> None:
        ba_clip = self.store.root / "data" / "sfx" / "online_cache" / "ba" / "audio" / "jp_hina" / "hina_title.mp3"
        ba_clip.parent.mkdir(parents=True, exist_ok=True)
        ba_clip.write_bytes(MP3_BYTES)

        ak_clip = self.store.root / "data" / "sfx" / "online_cache" / "ak" / "cn" / "char_002_amiya" / "cn_021.mp3"
        ak_clip.parent.mkdir(parents=True, exist_ok=True)
        ak_clip.write_bytes(MP3_BYTES)

        hit_ba = find_builtin_voice_ref(self.store, "空崎日奈")
        self.assertIsNotNone(hit_ba)
        self.assertEqual(Path(hit_ba["path"]).resolve(), ba_clip.resolve())
        self.assertEqual(hit_ba["source"], "online_ba")
        self.assertEqual(hit_ba["prompt_lang"], "ja")

        hit_ak = find_builtin_voice_ref(self.store, "阿米娅")
        self.assertIsNotNone(hit_ak)
        self.assertEqual(Path(hit_ak["path"]).resolve(), ak_clip.resolve())
        self.assertEqual(hit_ak["source"], "online_ak_cn")
        self.assertEqual(hit_ak["prompt_lang"], "zh")

    def test_gpt_sovits_v2_and_v1_autofallback_and_deterministic_cache(self) -> None:
        ba_clip = self.store.root / "data" / "sfx" / "online_cache" / "ba" / "audio" / "jp_hina" / "hina_title.mp3"
        ba_clip.parent.mkdir(parents=True, exist_ok=True)
        ba_clip.write_bytes(MP3_BYTES)

        rec = {"v2_hits": 0, "v1_hits": 0, "disable_v2": False, "last_v2": None, "last_v1": None}

        class SoVitsHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/openapi.json" and not rec["disable_v2"]:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"paths":{"/tts":{}}}')
                    return
                if self.path == "/":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"ok")
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/tts":
                    if rec["disable_v2"]:
                        self.send_response(404)
                        self.end_headers()
                        return
                    rec["v2_hits"] += 1
                    rec["last_v2"] = body
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.end_headers()
                    self.wfile.write(WAV_BYTES)
                    return
                if self.path == "/":
                    rec["v1_hits"] += 1
                    rec["last_v1"] = body
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.end_headers()
                    self.wfile.write(WAV_BYTES)
                    return
                self.send_response(404)
                self.end_headers()

        srv = _MockServer(SoVitsHandler)
        self.addCleanup(srv.close)

        save_ext_config(self.store, {
            "voice": {
                "enabled": True,
                "provider": "gpt_sovits",
                "base_url": srv.base_url,
                "api_mode": "auto",
                "quotes_only": True,
                "reuse_builtin_voice_ref": True,
            }
        })

        probe = probe_voice_engine(self.store)
        self.assertTrue(probe["ok"])
        self.assertEqual(probe["detected_mode"], "v2")

        # Pure narration skipped without hitting server
        skip_res = synthesize_speech(self.store, text="风轻轻吹过走廊，没有发出声音。", actor="日奈")
        self.assertTrue(skip_res["ok"])
        self.assertTrue(skip_res["skipped"])
        self.assertEqual(rec["v2_hits"], 0)

        # First call hits v2 and reuses BA cached audio path
        r1 = synthesize_speech(self.store, text="她抬头看向你。“老师，今天也要按时休息。”", actor="日奈")
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["cached"])
        self.assertEqual(r1["spoken_text"], "老师，今天也要按时休息。")
        self.assertEqual(Path(r1["ref_audio_used"]).resolve(), ba_clip.resolve())
        self.assertEqual(rec["v2_hits"], 1)
        self.assertEqual(rec["last_v2"]["text"], "老师，今天也要按时休息。")
        self.assertEqual(Path(rec["last_v2"]["ref_audio_path"]).resolve(), ba_clip.resolve())

        # Second identical call MUST hit deterministic cache (zero extra HTTP calls!)
        r2 = synthesize_speech(self.store, text="另一段旁白。“老师，今天也要按时休息。”", actor="日奈")
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["cached"])
        self.assertEqual(r2["audio_url"], r1["audio_url"])
        self.assertEqual(rec["v2_hits"], 1)

        resolved = resolve_cached_voice_file(self.store, r1["filename"])
        self.assertIsNotNone(resolved)
        self.assertIsNone(resolve_cached_voice_file(self.store, "../ext_engines.json"))
        self.assertEqual(get_voice_cache_stats(self.store)["files"], 1)

        # Clear cache & simulate legacy api.py server (v2 returns 404 -> auto-fallback to v1)
        clear_voice_cache(self.store)
        rec["disable_v2"] = True
        r3 = synthesize_speech(self.store, text="「旧版接口也能流畅工作。」", actor="日奈")
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["mode_used"], "v1")
        self.assertEqual(rec["v1_hits"], 1)
        self.assertEqual(rec["last_v1"]["text"], "旧版接口也能流畅工作。")
        self.assertEqual(Path(rec["last_v1"]["refer_wav_path"]).resolve(), ba_clip.resolve())

    def test_siliconflow_cosyvoice2_and_custom_http_tts(self) -> None:
        sf_state: dict[str, Any] = {"auth": "", "payload": None, "hits": 0}
        custom_state: dict[str, Any] = {"last_body": None, "json_mode": False}

        class SiliconHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/v1/models":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"data":[]}')
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                if self.path == "/v1/audio/speech":
                    sf_state["hits"] += 1
                    sf_state["auth"] = str(self.headers.get("Authorization") or "")
                    length = int(self.headers.get("Content-Length") or 0)
                    sf_state["payload"] = json.loads(self.rfile.read(length).decode("utf-8"))
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.end_headers()
                    self.wfile.write(MP3_BYTES)
                    return
                if self.path == "/custom/tts":
                    length = int(self.headers.get("Content-Length") or 0)
                    custom_state["last_body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                    if custom_state["json_mode"]:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(
                            json.dumps({"audio": base64.b64encode(WAV_BYTES).decode("ascii")}).encode("utf-8")
                        )
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", "audio/wav")
                        self.end_headers()
                        self.wfile.write(WAV_BYTES)
                    return
                self.send_response(404)
                self.end_headers()

        srv = _MockServer(SiliconHandler)
        self.addCleanup(srv.close)

        # 1. SiliconFlow CosyVoice2
        save_ext_config(self.store, {
            "voice": {
                "enabled": True,
                "provider": "siliconflow_cosyvoice2",
                "base_url": f"{srv.base_url}/v1/audio/speech",
                "api_key": "sk-sf-test-1234",
                "model": "FunAudioLLM/CosyVoice2-0.5B",
                "voice": "FunAudioLLM/CosyVoice2-0.5B:claire",
            }
        })
        p = probe_voice_engine(self.store)
        self.assertTrue(p["ok"])

        sf_res = synthesize_speech(self.store, text="“云端 CosyVoice2 启动成功！”", actor="claire")
        self.assertTrue(sf_res["ok"])
        self.assertFalse(sf_res["cached"])
        self.assertEqual(sf_state["auth"], "Bearer sk-sf-test-1234")
        self.assertEqual(sf_state["payload"]["model"], "FunAudioLLM/CosyVoice2-0.5B")
        self.assertEqual(sf_state["payload"]["input"], "云端 CosyVoice2 启动成功！")
        self.assertEqual(sf_res["content_type"], "audio/mpeg")

        # 2. Custom HTTP TTS template (raw audio + JSON base64)
        save_ext_config(self.store, {
            "voice": {
                "enabled": True,
                "provider": "custom_http",
                "custom_http_template": {
                    "url": f"{srv.base_url}/custom/tts",
                    "method": "POST",
                    "headers": {"Content-Type": "application/json", "X-Custom": "agy"},
                    "body_template": (
                        '{"text": "{{text}}", "speaker": "{{speaker}}", '
                        '"ref_audio": "{{ref_audio}}", "prompt_text": "{{prompt_text}}", '
                        '"lang": "{{lang}}"}'
                    ),
                    "response_format": "audio",
                },
            }
        })
        c1 = synthesize_speech(
            self.store,
            text='「鱼声音频测试，"带引号"也不炸 JSON！」',
            actor="fish_speaker",
            prompt_text_override="参考台词",
        )
        self.assertTrue(c1["ok"])
        self.assertEqual(custom_state["last_body"]["speaker"], "fish_speaker")
        self.assertEqual(custom_state["last_body"]["prompt_text"], "参考台词")
        self.assertIn("带引号", custom_state["last_body"]["text"])

        # JSON base64 mode
        custom_state["json_mode"] = True
        save_ext_config(self.store, {
            "voice": {
                "custom_http_template": {
                    "response_format": "json_base64",
                    "json_audio_field": "audio",
                }
            }
        })
        c2 = synthesize_speech(self.store, text="“JSON Base64 返回模式验证。”", actor="index_tts")
        self.assertTrue(c2["ok"])
        self.assertEqual(c2["mode_used"], "custom_http_json")
        self.assertEqual(c2["content_type"], "audio/wav")


if __name__ == "__main__":
    unittest.main()
