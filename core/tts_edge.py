"""Pure Python 3.10+ stdlib Microsoft Edge ReadAloud TTS client with disk LRU cache.

Zero external dependencies: implements RFC 6455 WebSocket handshake/framing,
Sec-MS-GEC token generation, SSML escaping & chunking, and atomic LRU caching
using only the Python standard library.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
import hashlib
import html
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid

TRUSTED_CLIENT_TOKEN = "6A5AA1D4EAFF4E9FB37E23D68491D6F4"
CHROMIUM_FULL_VERSION = "143.0.3650.75"
CHROMIUM_MAJOR_VERSION = CHROMIUM_FULL_VERSION.split(".", 1)[0]
SEC_MS_GEC_VERSION = f"2-{CHROMIUM_FULL_VERSION}"
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"

EDGE_WSS_HOST = "speech.platform.bing.com"
EDGE_WSS_PORT = 443
EDGE_WSS_PATH = "/consumer/speech/synthesize/readaloud/edge/v1"
EDGE_ORIGIN = "chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold"
EDGE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    f"Chrome/{CHROMIUM_MAJOR_VERSION}.0.0.0 Safari/537.36 "
    f"Edg/{CHROMIUM_MAJOR_VERSION}.0.0.0"
)
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WIN_EPOCH = 11644473600
_CLOCK_SKEW_LOCK = threading.Lock()
_CLOCK_SKEW_SECONDS = 0.0

DEFAULT_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / ".cache" / "tts_edge"
DEFAULT_MAX_FILES = 200
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
MAX_CHUNK_CHARS = 800
MAX_TEXT_CHARS = 12000

EDGE_VOICES: list[dict[str, str]] = [
    {
        "name": "zh-CN-XiaoxiaoNeural",
        "short_name": "zh-CN-XiaoxiaoNeural",
        "label": "晓晓 · 温柔女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "自然温柔（推荐）",
    },
    {
        "name": "zh-CN-YunxiNeural",
        "short_name": "zh-CN-YunxiNeural",
        "label": "云希 · 阳光男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "清朗叙事",
    },
    {
        "name": "zh-CN-XiaoyiNeural",
        "short_name": "zh-CN-XiaoyiNeural",
        "label": "晓伊 · 灵动女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "活泼甜美",
    },
    {
        "name": "zh-CN-YunyangNeural",
        "short_name": "zh-CN-YunyangNeural",
        "label": "云扬 · 播音男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "专业新闻/旁白",
    },
    {
        "name": "zh-CN-YunjianNeural",
        "short_name": "zh-CN-YunjianNeural",
        "label": "云健 · 沉稳旁白",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "低沉有力",
    },
    {
        "name": "zh-CN-XiaohanNeural",
        "short_name": "zh-CN-XiaohanNeural",
        "label": "晓涵 · 沉稳女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "知性细腻",
    },
    {
        "name": "zh-CN-XiaoxuanNeural",
        "short_name": "zh-CN-XiaoxuanNeural",
        "label": "晓萱 · 知性女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "柔和舒缓",
    },
    {
        "name": "zh-CN-liaoning-XiaobeiNeural",
        "short_name": "zh-CN-liaoning-XiaobeiNeural",
        "label": "晓北 · 东北女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "东北方言",
    },
    {
        "name": "zh-CN-shaanxi-XiaoniNeural",
        "short_name": "zh-CN-shaanxi-XiaoniNeural",
        "label": "晓妮 · 陕西女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "关中方言",
    },
    {
        "name": "zh-TW-HsiaoChenNeural",
        "short_name": "zh-TW-HsiaoChenNeural",
        "label": "晓臻 · 台湾女声",
        "locale": "zh-TW",
        "gender": "Female",
        "style": "国语温柔",
    },
    {
        "name": "zh-TW-YunJheNeural",
        "short_name": "zh-TW-YunJheNeural",
        "label": "云哲 · 台湾男声",
        "locale": "zh-TW",
        "gender": "Male",
        "style": "国语自然",
    },
    {
        "name": "zh-HK-HiuGaaiNeural",
        "short_name": "zh-HK-HiuGaaiNeural",
        "label": "晓佳 · 粤语女声",
        "locale": "zh-HK",
        "gender": "Female",
        "style": "粤语自然",
    },
    {
        "name": "zh-HK-WanLungNeural",
        "short_name": "zh-HK-WanLungNeural",
        "label": "云龙 · 粤语男声",
        "locale": "zh-HK",
        "gender": "Male",
        "style": "粤语沉稳",
    },
    {
        "name": "zh-CN-XiaochenNeural",
        "short_name": "zh-CN-XiaochenNeural",
        "label": "晓辰 · 自然女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "亲切聊天",
    },
    {
        "name": "zh-CN-XiaomengNeural",
        "short_name": "zh-CN-XiaomengNeural",
        "label": "晓梦 · 甜美女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "轻快叙事",
    },
    {
        "name": "zh-CN-XiaomoNeural",
        "short_name": "zh-CN-XiaomoNeural",
        "label": "晓墨 · 多情女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "有声小说演播",
    },
    {
        "name": "zh-CN-XiaoqiuNeural",
        "short_name": "zh-CN-XiaoqiuNeural",
        "label": "晓秋 · 温润女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "抒情长篇",
    },
    {
        "name": "zh-CN-XiaoruiNeural",
        "short_name": "zh-CN-XiaoruiNeural",
        "label": "晓睿 · 资深女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "厚重说书",
    },
    {
        "name": "zh-CN-XiaoshuangNeural",
        "short_name": "zh-CN-XiaoshuangNeural",
        "label": "晓双 · 活泼少女",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "清脆童真",
    },
    {
        "name": "zh-CN-XiaoyanNeural",
        "short_name": "zh-CN-XiaoyanNeural",
        "label": "晓颜 · 柔和女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "温柔舒缓",
    },
    {
        "name": "zh-CN-XiaoyouNeural",
        "short_name": "zh-CN-XiaoyouNeural",
        "label": "晓悠 · 可爱童声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "软萌声线",
    },
    {
        "name": "zh-CN-XiaozhenNeural",
        "short_name": "zh-CN-XiaozhenNeural",
        "label": "晓甄 · 清晰女声",
        "locale": "zh-CN",
        "gender": "Female",
        "style": "干练清晰",
    },
    {
        "name": "zh-CN-YunfengNeural",
        "short_name": "zh-CN-YunfengNeural",
        "label": "云枫 · 磁性男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "情感旁白",
    },
    {
        "name": "zh-CN-YunhaoNeural",
        "short_name": "zh-CN-YunhaoNeural",
        "label": "云皓 · 温暖男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "清亮热情",
    },
    {
        "name": "zh-CN-YunxiaNeural",
        "short_name": "zh-CN-YunxiaNeural",
        "label": "云夏 · 少年男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "轻小说少年",
    },
    {
        "name": "zh-CN-YunzeNeural",
        "short_name": "zh-CN-YunzeNeural",
        "label": "云泽 · 纪录片男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "深沉沧桑",
    },
    {
        "name": "zh-CN-henan-YundengNeural",
        "short_name": "zh-CN-henan-YundengNeural",
        "label": "云登 · 河南男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "中原方言",
    },
    {
        "name": "zh-CN-shandong-YunxiangNeural",
        "short_name": "zh-CN-shandong-YunxiangNeural",
        "label": "云翔 · 山东男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "齐鲁方言",
    },
    {
        "name": "zh-CN-sichuan-YunxiNeural",
        "short_name": "zh-CN-sichuan-YunxiNeural",
        "label": "云希 · 四川男声",
        "locale": "zh-CN",
        "gender": "Male",
        "style": "西南方言",
    },
    {
        "name": "zh-TW-HsiaoYuNeural",
        "short_name": "zh-TW-HsiaoYuNeural",
        "label": "晓雨 · 台湾女声",
        "locale": "zh-TW",
        "gender": "Female",
        "style": "清甜国语",
    },
    {
        "name": "zh-HK-HiuMaanNeural",
        "short_name": "zh-HK-HiuMaanNeural",
        "label": "晓曼 · 粤语女声",
        "locale": "zh-HK",
        "gender": "Female",
        "style": "温柔粤语",
    },
]

_VOICE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
_SPEAKABLE_CHAR_RE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_SENTENCE_SPLIT_RE = re.compile(r"([。！？；!?;…\n]+)")
_RATE_PCT_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*%$")
_RATE_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_PITCH_HZ_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*Hz$", re.IGNORECASE)

_CACHE_LOCK = threading.Lock()
_KEY_LOCKS_GUARD = threading.Lock()
_KEY_LOCKS: dict[str, threading.Lock] = {}


class EdgeTtsError(RuntimeError):
    """Raised when Edge ReadAloud synthesis fails or returns an invalid stream."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        server_date: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.server_date = server_date


def list_voices() -> list[dict[str, str]]:
    """Return a copy of built-in Edge neural voices."""
    return [dict(item) for item in EDGE_VOICES]


def is_rate_str(rate: float | int | str | None) -> str:
    """Normalize a speech rate multiplier or percentage string into Edge SSML format.

    Examples:
        1.25 -> "+25%"
        0.8  -> "-20%"
        "1.5" -> "+50%"
        "+30%" -> "+30%"
    """
    if rate is None or rate == "":
        return "+0%"

    pct: float | None = None
    if isinstance(rate, (int, float)) and not isinstance(rate, bool):
        mult = float(rate)
        if mult <= 0:
            mult = 1.0
        pct = (mult - 1.0) * 100.0
    else:
        raw = str(rate).strip()
        if not raw:
            return "+0%"
        m_pct = _RATE_PCT_RE.match(raw)
        if m_pct:
            pct = float(m_pct.group(1))
        elif _RATE_NUM_RE.match(raw):
            mult = float(raw)
            if mult <= 0:
                mult = 1.0
            pct = (mult - 1.0) * 100.0
        else:
            return "+0%"

    if not (-1000.0 <= pct <= 1000.0):
        pct = 0.0
    clamped = max(-50, min(100, round(pct)))
    return f"{clamped:+d}%"


normalize_rate = is_rate_str


def normalize_pitch(pitch: float | int | str | None) -> str:
    """Normalize pitch value into clamped Edge SSML Hz format (e.g. '+0Hz')."""
    if pitch is None or pitch == "":
        return "+0Hz"
    hz: float = 0.0
    if isinstance(pitch, (int, float)) and not isinstance(pitch, bool):
        hz = float(pitch)
    else:
        raw = str(pitch).strip()
        m = _PITCH_HZ_RE.match(raw)
        if m:
            hz = float(m.group(1))
        elif _RATE_NUM_RE.match(raw):
            hz = float(raw)
        else:
            return "+0Hz"
    clamped = max(-50, min(50, round(hz)))
    return f"{clamped:+d}Hz"


def normalize_voice(voice: str | None) -> str:
    """Validate and normalize an Edge voice short name."""
    raw = str(voice or "").strip()
    if raw and _VOICE_NAME_RE.match(raw):
        return raw
    return DEFAULT_VOICE


def _voice_locale(voice: str) -> str:
    parts = voice.split("-")
    if len(parts) >= 2 and parts[0] and parts[1]:
        return f"{parts[0]}-{parts[1]}"
    return "zh-CN"


_U32_MASK = 0xFFFFFFFF
_SHA256_INITIAL = (
    0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
    0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19,
)
_SHA256_STATE = (
    0xFD9FBEA2, 0x91243CE7, 0xBE499094, 0xCD2E1E0A,
    0x6C006F49, 0x04BD35AB, 0xFEB0A7E4, 0x03EFFBD2,
)
_SHA256_SCHEDULE = (
    0xEB24BF9E, 0x1558691F, 0xA0C09EE2, 0x0CFA32BA,
    0xA622EE8C, 0xD1DD9491, 0xC0DD25A0, 0xF9E70AB6,
    0xF0C31573, 0x7058CE4E, 0x7188E606, 0x00E5AB33,
    0xD258B060, 0x72766564,
)
_SHA256_ROUND_CONSTANTS = (
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
    0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
    0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
    0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
    0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
    0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
    0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
    0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
)
_SHA256_ADJUSTMENT = 0xC9DC06A7
_SHA256_BLOCK_CONSTANTS = (
    *_SHA256_ROUND_CONSTANTS[:14],
    _SHA256_ADJUSTMENT,
    *_SHA256_ROUND_CONSTANTS[15:],
)
_SHA256_SIGMA0_ADJUSTMENT = 0x059C0B80
_SHA256_SIGMA1_ADJUSTMENT = 0x000B92C0
_CS64_COEFFICIENTS = (
    (0xE82E91B1, 0xB32700D0), (0x44DE24C6, 0x88DFF51D),
    (0x3BEB65BC, 0x29514038), (0xC89C5933, 0xB328CBDF),
    (0x8D1EC211, 0xD405B4D5), (0x314EF5D5, 0x26E55F3C),
    (0xE92491B1, 0x607801C6), (0xF0A5B9D5, 0x82B2C1FB),
    (0x06064CF3, 0xFA51A3DA), (0xDA79FA60, 0x207CC464),
    (0xBED20560, 0x3C3C74F3), (0x89F9C9F8, 0xD2D14B61),
    (0x35FA38C6, 0xBB04A2C1), (0xCB49E3C6, 0xC5626167),
)
_CS64_FACTOR = 0x82893933
_CS64_ADJUSTMENT0 = 0xF2F90B1A
_CS64_ADJUSTMENT1 = 0x0B1A0000


def _rol16(value: int) -> int:
    value &= _U32_MASK
    return ((value << 16) | (value >> 16)) & _U32_MASK


def _words_le4_even(data: bytes) -> list[int]:
    padded = data + b"\x00" * ((-len(data)) % 4)
    if not padded:
        return []
    words = list(struct.unpack(f"<{len(padded) // 4}I", padded))
    if len(words) % 2:
        words.append(0)
    return words


def _sigma0(value: int) -> int:
    return ((value >> 7) ^ (value << 25) ^ (value >> 18) ^ (value << 14) ^ (value >> 3)) & _U32_MASK


def _sigma1(value: int) -> int:
    return ((value >> 17) ^ (value << 15) ^ (value >> 19) ^ (value << 13) ^ (value >> 10)) & _U32_MASK


def _sha256_rounds(state: tuple[int, ...], words: list[int], first_round: int = 0) -> tuple[int, ...]:
    a, b, c, d, e, f, g, h = state
    mask = _U32_MASK
    constants = _SHA256_BLOCK_CONSTANTS if first_round == 14 else _SHA256_ROUND_CONSTANTS
    for idx in range(first_round, 64):
        rot_e = e * 0x100000001
        rot_a = a * 0x100000001
        t1 = (
            h
            + ((rot_e >> 6) ^ (rot_e >> 11) ^ (rot_e >> 25))
            + (g ^ (e & (f ^ g)))
            + constants[idx]
            + words[idx]
        )
        t2 = ((rot_a >> 2) ^ (rot_a >> 13) ^ (rot_a >> 22)) + ((a & b) | (c & (a | b)))
        a, b, c, d, e, f, g, h = (t1 + t2) & mask, a, b, c, (d + t1) & mask, e, f, g
    return a, b, c, d, e, f, g, h


def _expand_sha256_schedule(words: list[int], first_word: int = 16) -> None:
    mask = _U32_MASK
    for idx in range(first_word, 64):
        x, y = words[idx - 2], words[idx - 15]
        s1 = (x >> 17) ^ (x << 15) ^ (x >> 19) ^ (x << 13) ^ (x >> 10)
        s0 = (y >> 7) ^ (y << 25) ^ (y >> 18) ^ (y << 14) ^ (y >> 3)
        words.append((s1 + words[idx - 7] + s0 + words[idx - 16]) & mask)


@lru_cache(maxsize=4)
def _sha256_init_v2(data: bytes) -> tuple[int, ...]:
    mask = _U32_MASK
    words = [0] * 14 + [int.from_bytes(data[:3], "big"), int.from_bytes(data[3:7], "big")]
    for idx in range(16, 30):
        val = _SHA256_SCHEDULE[idx - 16]
        if idx - 2 >= 14:
            val += (_sigma1(words[idx - 2]) ^ _SHA256_SIGMA1_ADJUSTMENT) if idx == 16 else _sigma1(words[idx - 2])
        if idx - 7 >= 14:
            val += words[idx - 7]
        if idx - 15 >= 14:
            val += (_sigma0(words[idx - 15]) ^ _SHA256_SIGMA0_ADJUSTMENT) if idx == 29 else _sigma0(words[idx - 15])
        words.append(val & mask)
    words.append(
        (_sigma1(words[28]) + words[23] + _sigma0(words[15]) + words[14] + _SHA256_ADJUSTMENT - _SHA256_ROUND_CONSTANTS[14])
        & mask
    )
    _expand_sha256_schedule(words, 31)
    working = _sha256_rounds(_SHA256_STATE, words, 14)
    return tuple((x + y) & mask for x, y in zip(_SHA256_INITIAL, working))


def _sha256_digest_v2(data: bytes) -> bytes:
    mask = _U32_MASK
    length = 57 + len(data)
    padded = data[7:] + b"\x80" + b"\x00" * ((55 - length) % 64) + struct.pack(">Q", length * 8)
    state = _sha256_init_v2(data[:7])
    for offset in range(0, len(padded), 64):
        words = list(struct.unpack(">16I", padded[offset : offset + 64]))
        _expand_sha256_schedule(words)
        working = _sha256_rounds(state, words)
        state = tuple((x + y) & mask for x, y in zip(state, working))
    return struct.pack(">8I", *state)


def _cs64_digest(data: bytes, digest: bytes) -> tuple[int, int]:
    mask = _U32_MASK
    key_a, key_b = struct.unpack_from("<II", digest)
    key_a |= 1
    key_b |= 1
    factors = ((key_a * _CS64_FACTOR) & mask, (key_b * _CS64_FACTOR) & mask)
    terms = [(coeff * factors[i % 2]) & mask for i, (coeff, _) in enumerate(_CS64_COEFFICIENTS)]
    offsets = [off for _, off in _CS64_COEFFICIENTS]
    for idx, word in enumerate(_words_le4_even(b"\x00" + data)):
        term = word * (key_a if idx % 2 == 0 else key_b)
        off = _rol16(word) * (0xEF0569FB if idx % 2 == 0 else 0xC31713DB)
        if idx == 0:
            term += _CS64_ADJUSTMENT0 * factors[0]
            off += _CS64_ADJUSTMENT1
        terms.append(term & mask)
        offsets.append(off & mask)
    swap_acc = swap_last = state = acc = 0
    for idx in range(0, len(terms), 2):
        x, y = terms[idx], terms[idx + 1]
        t = _rol16((offsets[idx] + x) & mask)
        q = (t * 0x76F50F34) & mask
        swap_acc += (_rol16(q) * 0xC3EFEA97 + q) & mask
        t = _rol16((offsets[idx + 1] + y) & mask)
        q = (t * 0x1881CE3C) & mask
        swap_last = (_rol16(q) * 0x35BD1EC9 + q) & mask
        swap_acc = (swap_acc + swap_last) & mask

        state = (state * key_a + x) & mask
        state = (_rol16(state) * 0xCF98B111) & mask
        state = (_rol16(state) * 0x87085B9F) & mask
        state = (_rol16(state) * 0x12CEB96D) & mask
        state = (_rol16(state) * 0x257E1D83) & mask
        acc += state
        t = (state * key_b + y) & mask
        t = (_rol16(t) * 0xA27416F5) & mask
        t = (_rol16(t) * 0xD38396FF) & mask
        state = (_rol16((_rol16(t) * 0x7C932B89) & mask) * 0xBFA49F69) & mask
        acc = (acc + state) & mask
    return swap_last ^ state, swap_acc ^ acc


@lru_cache(maxsize=8)
def _token_hash_v2(data: bytes) -> tuple[str, str]:
    digest = _sha256_digest_v2(data)
    cs64 = struct.pack("<II", *_cs64_digest(data, digest)).hex().upper()
    return cs64, digest.hex().upper()


def generate_muid() -> str:
    """Generate a random 32-character uppercase hex MUID cookie value."""
    return secrets.token_hex(16).upper()


def _adjust_clock_skew_from_date(server_date: str | None) -> bool:
    """Update module clock skew from an HTTP Date header; returns True if updated."""
    global _CLOCK_SKEW_SECONDS
    if not server_date:
        return False
    try:
        parsed = parsedate_to_datetime(server_date)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        server_ts = parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return False
    with _CLOCK_SKEW_LOCK:
        client_ts = time.time() + _CLOCK_SKEW_SECONDS
        diff = server_ts - client_ts
        if abs(diff) < 1.0:
            return False
        _CLOCK_SKEW_SECONDS += diff
        return True


def generate_sec_ms_gec(
    clock_skew: float | None = None,
    trusted_token: str = TRUSTED_CLIENT_TOKEN,
    *,
    version: str = SEC_MS_GEC_VERSION,
) -> str:
    """Compute the 5-minute rounded Windows FileTime Sec-MS-GEC token (v2 by default)."""
    if clock_skew is None:
        with _CLOCK_SKEW_LOCK:
            skew = _CLOCK_SKEW_SECONDS
    else:
        skew = float(clock_skew)
    ticks = time.time() + skew + WIN_EPOCH
    ticks -= ticks % 300
    ticks_100ns = int(ticks * 10_000_000)
    raw = f"{ticks_100ns}{trusted_token}".encode("ascii")
    if str(version or "").startswith("1-"):
        return hashlib.sha256(raw).hexdigest().upper()
    cs64, sha256 = _token_hash_v2(raw)
    return f"{cs64}-{sha256}"


def _date_to_edge_str() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%a %b %d %Y %H:%M:%S GMT+0000 (Coordinated Universal Time)")


def _clean_text(text: str) -> str:
    raw = _CTRL_CHARS_RE.sub("", str(text or ""))
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw).strip()
    return raw


def _split_text_chunks(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    clean = _clean_text(text)
    if not clean:
        return []
    if len(clean) > MAX_TEXT_CHARS:
        clean = clean[:MAX_TEXT_CHARS]
    if len(clean) <= max_chars:
        return [clean]

    parts = _SENTENCE_SPLIT_RE.split(clean)
    chunks: list[str] = []
    buf = ""
    for piece in parts:
        if not piece:
            continue
        if len(buf) + len(piece) <= max_chars:
            buf += piece
        else:
            if buf.strip():
                chunks.append(buf.strip())
            if len(piece) > max_chars:
                for idx in range(0, len(piece), max_chars):
                    sub = piece[idx : idx + max_chars].strip()
                    if sub:
                        chunks.append(sub)
                buf = ""
            else:
                buf = piece
    if buf.strip():
        chunks.append(buf.strip())
    speakable = [c for c in chunks if _SPEAKABLE_CHAR_RE.search(c)]
    return speakable if speakable else chunks


def _build_ssml(text: str, voice: str, rate: str, pitch: str) -> str:
    escaped = html.escape(text, quote=True)
    locale = _voice_locale(voice)
    return (
        f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{locale}'>"
        f"<voice name='{voice}'>"
        f"<prosody pitch='{pitch}' rate='{rate}' volume='+0%'>{escaped}</prosody>"
        f"</voice></speak>"
    )


def _parse_headers(header_text: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in header_text.split("\r\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return headers


def _detect_http_proxy() -> tuple[str, int, str | None] | None:
    """Detect system/env HTTP(S) proxy for CONNECT tunnel fallback."""
    candidates: list[str] = []
    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = str(os.environ.get(env_key) or "").strip()
        if val:
            candidates.append(val)
    try:
        sys_proxies = urllib.request.getproxies() or {}
        for key in ("https", "http", "all"):
            val = str(sys_proxies.get(key) or "").strip()
            if val:
                candidates.append(val)
    except Exception:
        pass

    for raw in candidates:
        url = raw if "://" in raw else f"http://{raw}"
        parsed = urllib.parse.urlparse(url)
        scheme = (parsed.scheme or "http").lower()
        if scheme not in ("http", "https"):
            continue
        host = parsed.hostname
        if not host:
            continue
        port = parsed.port or (443 if scheme == "https" else 8080)
        auth_header: str | None = None
        if parsed.username is not None:
            user = urllib.parse.unquote(parsed.username)
            pwd = urllib.parse.unquote(parsed.password or "")
            token = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
            auth_header = f"Basic {token}"
        return (host, int(port), auth_header)
    return None


class _EdgeWebSocketClient:
    """Minimal RFC 6455 TLS WebSocket client using only stdlib socket + ssl."""

    def __init__(
        self,
        host: str,
        port: int,
        path_with_query: str,
        *,
        timeout: float = 15.0,
    ) -> None:
        self.host = host
        self.port = port
        self.path_with_query = path_with_query
        self.timeout = max(1.0, float(timeout))
        self.deadline = time.monotonic() + self.timeout
        self._sock: ssl.SSLSocket | None = None
        self._recv_buf = bytearray()

    def _remaining(self) -> float:
        rem = self.deadline - time.monotonic()
        if rem <= 0:
            raise EdgeTtsError("Edge-TTS connection timed out", status_code=504)
        return rem

    def _set_sock_timeout(self) -> None:
        if self._sock is not None:
            self._sock.settimeout(self._remaining())

    def _connect_via_direct(self, connect_timeout: float) -> ssl.SSLSocket:
        raw_sock = socket.create_connection((self.host, self.port), timeout=connect_timeout)
        try:
            ctx = ssl.create_default_context()
            return ctx.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise

    def _connect_via_http_proxy(
        self,
        proxy_host: str,
        proxy_port: int,
        proxy_auth: str | None,
        connect_timeout: float,
    ) -> ssl.SSLSocket:
        raw_sock = socket.create_connection((proxy_host, proxy_port), timeout=connect_timeout)
        try:
            raw_sock.settimeout(connect_timeout)
            connect_lines = [
                f"CONNECT {self.host}:{self.port} HTTP/1.1",
                f"Host: {self.host}:{self.port}",
                "Proxy-Connection: Keep-Alive",
            ]
            if proxy_auth:
                connect_lines.append(f"Proxy-Authorization: {proxy_auth}")
            connect_lines.extend(["", ""])
            raw_sock.sendall("\r\n".join(connect_lines).encode("ascii"))

            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = raw_sock.recv(4096)
                if not chunk:
                    raise OSError("HTTP proxy closed connection during CONNECT")
                buf.extend(chunk)
                if len(buf) > 16384:
                    raise OSError("HTTP proxy CONNECT response too large")
            status_line = bytes(buf).split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
            parts = status_line.split(" ", 2)
            code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
            if code != 200:
                raise OSError(f"HTTP proxy CONNECT rejected: {status_line}")

            ctx = ssl.create_default_context()
            return ctx.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            try:
                raw_sock.close()
            except OSError:
                pass
            raise

    def connect(self) -> None:
        proxy = _detect_http_proxy()
        direct_timeout = min(self._remaining(), 8.0) if proxy else self._remaining()
        direct_exc: Exception | None = None
        try:
            self._sock = self._connect_via_direct(direct_timeout)
            self._set_sock_timeout()
            self._handshake()
            return
        except EdgeTtsError as exc:
            self.close()
            if proxy and exc.status_code in (403, 502, 503, 504) and (self.deadline - time.monotonic()) > 2.0:
                direct_exc = exc
            else:
                raise
        except (socket.timeout, OSError, ssl.SSLError) as exc:
            self.close()
            if proxy and (self.deadline - time.monotonic()) > 2.0:
                direct_exc = exc
            elif isinstance(exc, socket.timeout):
                raise EdgeTtsError(f"Edge-TTS socket timeout: {exc}", status_code=504) from exc
            else:
                raise EdgeTtsError(f"Edge-TTS network error: {exc}", status_code=502) from exc

        # Fallback: HTTP CONNECT tunnel via detected system/env proxy
        assert proxy is not None
        proxy_host, proxy_port, proxy_auth = proxy
        self._recv_buf.clear()
        try:
            self._sock = self._connect_via_http_proxy(
                proxy_host, proxy_port, proxy_auth, self._remaining()
            )
            self._set_sock_timeout()
            self._handshake()
        except EdgeTtsError:
            self.close()
            if isinstance(direct_exc, EdgeTtsError) and direct_exc.status_code == 403:
                raise direct_exc
            raise
        except socket.timeout as exc:
            self.close()
            raise EdgeTtsError(
                f"Edge-TTS timeout (direct & proxy {proxy_host}:{proxy_port}): {exc}",
                status_code=504,
            ) from exc
        except (OSError, ssl.SSLError) as exc:
            self.close()
            detail = f"direct failed ({direct_exc}); proxy {proxy_host}:{proxy_port} failed ({exc})"
            raise EdgeTtsError(f"Edge-TTS network error: {detail}", status_code=502) from exc

    def _handshake(self) -> None:
        assert self._sock is not None
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()
        ).decode("ascii")

        req_lines = [
            f"GET {self.path_with_query} HTTP/1.1",
            f"Host: {self.host}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {ws_key}",
            "Sec-WebSocket-Version: 13",
            f"Origin: {EDGE_ORIGIN}",
            f"User-Agent: {EDGE_USER_AGENT}",
            "Accept-Encoding: gzip, deflate, br, zstd",
            "Accept-Language: en-US,en;q=0.9",
            "Pragma: no-cache",
            "Cache-Control: no-cache",
            f"Cookie: muid={generate_muid()};",
            "",
            "",
        ]
        self._sock.sendall("\r\n".join(req_lines).encode("ascii"))

        raw_head = bytearray()
        while b"\r\n\r\n" not in raw_head:
            self._set_sock_timeout()
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EdgeTtsError("Edge-TTS handshake closed before response", status_code=502)
            raw_head.extend(chunk)
            if len(raw_head) > 32768:
                raise EdgeTtsError("Edge-TTS handshake header too large", status_code=502)

        sep_idx = bytes(raw_head).find(b"\r\n\r\n")
        head_bytes = bytes(raw_head[:sep_idx])
        leftover = bytes(raw_head[sep_idx + 4 :])
        if leftover:
            self._recv_buf.extend(leftover)

        lines = head_bytes.decode("latin-1", errors="replace").split("\r\n")
        status_line = lines[0] if lines else ""
        parts = status_line.split(" ", 2)
        try:
            status_code = int(parts[1]) if len(parts) >= 2 else 0
        except ValueError:
            status_code = 0
        reason_phrase = parts[2].strip() if len(parts) >= 3 else ""
        resp_headers = _parse_headers("\r\n".join(lines[1:]))

        if status_code != 101:
            body_bytes = bytearray(leftover[:512])
            if len(body_bytes) < 512:
                try:
                    self._sock.settimeout(min(0.4, self._remaining()))
                    extra = self._sock.recv(512 - len(body_bytes))
                    if extra:
                        body_bytes.extend(extra)
                except Exception:
                    pass
            body_text = re.sub(r"\s+", " ", body_bytes.decode("utf-8", errors="replace")).strip()[:200]
            err_code = status_code if status_code in (400, 401, 403, 404, 429, 500, 502, 503, 504) else 502
            status_desc = f"HTTP {status_code or 'invalid'}"
            if reason_phrase:
                status_desc = f"{status_desc} {reason_phrase}"
            if body_text:
                status_desc = f"{status_desc}: {body_text}"
            raise EdgeTtsError(
                f"Edge-TTS handshake failed: {status_desc}",
                status_code=err_code,
                server_date=resp_headers.get("date"),
            )

        accept_val = resp_headers.get("sec-websocket-accept", "")
        if accept_val != expected_accept:
            raise EdgeTtsError("Edge-TTS invalid Sec-WebSocket-Accept header", status_code=502)

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._recv_buf) < n:
            self._set_sock_timeout()
            chunk = self._sock.recv(max(4096, n - len(self._recv_buf)))
            if not chunk:
                raise EOFError("WebSocket connection closed by peer")
            self._recv_buf.extend(chunk)
        out = bytes(self._recv_buf[:n])
        del self._recv_buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self._sock is not None
        self._set_sock_timeout()
        first_byte = 0x80 | (opcode & 0x0F)
        length = len(payload)
        mask_key = os.urandom(4)

        header = bytearray([first_byte])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)

        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def send_pong(self, payload: bytes = b"") -> None:
        self._send_frame(0xA, payload[:125])

    def send_close(self, code: int = 1000) -> None:
        try:
            self._send_frame(0x8, struct.pack("!H", code))
        except Exception:
            pass

    def recv_message(self) -> tuple[int, bytes]:
        """Receive one complete WebSocket message (handling fragments and control frames)."""
        msg_opcode: int | None = None
        chunks: list[bytes] = []

        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F

            if length == 126:
                (length,) = struct.unpack("!H", self._recv_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._recv_exact(8))

            if length > 16 * 1024 * 1024:
                raise EdgeTtsError("Edge-TTS frame exceeds 16MB limit", status_code=502)

            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked and payload:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x9:  # Ping
                self.send_pong(payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode == 0x8:  # Close
                return (0x8, payload)

            if opcode != 0x0:
                if msg_opcode is not None:
                    raise EdgeTtsError("Unexpected non-continuation WebSocket frame", status_code=502)
                msg_opcode = opcode
            elif msg_opcode is None:
                raise EdgeTtsError("Orphan continuation WebSocket frame", status_code=502)

            chunks.append(payload)
            if fin:
                return (msg_opcode, b"".join(chunks))

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


def _synthesize_chunk(
    chunk_text: str,
    *,
    voice: str,
    rate: str,
    pitch: str,
    timeout: float,
    output_format: str = DEFAULT_OUTPUT_FORMAT,
    trusted_token: str = TRUSTED_CLIENT_TOKEN,
    sec_ms_gec: str | None = None,
    sec_ms_gec_version: str = SEC_MS_GEC_VERSION,
    _retried_skew: bool = False,
    max_attempts: int = 3,
) -> bytes:
    attempts = max(1, int(max_attempts))
    total_budget = max(4.0, float(timeout))
    overall_deadline = time.monotonic() + total_budget + (attempts - 1) * 4.0
    last_exc: EdgeTtsError | None = None
    skew_adjusted = bool(_retried_skew)

    for attempt in range(attempts):
        remaining = overall_deadline - time.monotonic()
        if remaining <= 1.0 and attempt > 0:
            break
        attempt_timeout = min(total_budget, max(4.0, remaining))
        conn_id = uuid.uuid4().hex
        gec = sec_ms_gec or generate_sec_ms_gec(
            trusted_token=trusted_token,
            version=sec_ms_gec_version,
        )
        query = (
            f"TrustedClientToken={trusted_token}"
            f"&Sec-MS-GEC={gec}"
            f"&Sec-MS-GEC-Version={sec_ms_gec_version}"
            f"&ConnectionId={conn_id}"
        )
        ws = _EdgeWebSocketClient(
            EDGE_WSS_HOST,
            EDGE_WSS_PORT,
            f"{EDGE_WSS_PATH}?{query}",
            timeout=attempt_timeout,
        )
        audio_parts: list[bytes] = []
        turn_ended = False

        try:
            ws.connect()
            ts = _date_to_edge_str()
            config_payload = (
                f"X-Timestamp:{ts}\r\n"
                "Content-Type:application/json; charset=utf-8\r\n"
                "Path:speech.config\r\n\r\n"
                '{"context":{"synthesis":{"audio":{"metadataoptions":'
                '{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},'
                f'"outputFormat":"{output_format}"'
                "}}}}"
            )
            ws.send_text(config_payload)

            req_id = uuid.uuid4().hex
            ssml = _build_ssml(chunk_text, voice=voice, rate=rate, pitch=pitch)
            ssml_payload = (
                f"X-RequestId:{req_id}\r\n"
                "Content-Type:application/ssml+xml\r\n"
                f"X-Timestamp:{ts}Z\r\n"
                "Path:ssml\r\n\r\n"
                f"{ssml}"
            )
            ws.send_text(ssml_payload)

            while not turn_ended:
                try:
                    opcode, payload = ws.recv_message()
                except EOFError:
                    break
                except socket.timeout as exc:
                    raise EdgeTtsError(f"Edge-TTS stream timed out: {exc}", status_code=504) from exc

                if opcode == 0x8:
                    break
                if opcode == 0x1:
                    text_msg = payload.decode("utf-8", errors="replace")
                    head_text = text_msg.split("\r\n\r\n", 1)[0]
                    headers = _parse_headers(head_text)
                    if headers.get("path", "").lower() == "turn.end":
                        turn_ended = True
                elif opcode == 0x2:
                    if len(payload) < 2:
                        continue
                    (header_len,) = struct.unpack("!H", payload[:2])
                    if 2 + header_len > len(payload):
                        continue
                    bin_head = payload[2 : 2 + header_len].decode("utf-8", errors="replace")
                    headers = _parse_headers(bin_head)
                    if headers.get("path", "").lower() == "audio":
                        audio_bytes = payload[2 + header_len :]
                        if audio_bytes:
                            audio_parts.append(audio_bytes)

            ws.send_close()
            audio = b"".join(audio_parts)
            if not audio:
                raise EdgeTtsError("Edge-TTS returned empty audio stream", status_code=502)
            return audio
        except EdgeTtsError as exc:
            last_exc = exc
            if (
                exc.status_code == 403
                and not skew_adjusted
                and sec_ms_gec is None
                and _adjust_clock_skew_from_date(exc.server_date)
            ):
                skew_adjusted = True
            retryable = exc.status_code in (403, 429, 500, 502, 503, 504)
            if not retryable or attempt + 1 >= attempts:
                raise
        except (OSError, ssl.SSLError) as exc:
            last_exc = EdgeTtsError(f"Edge-TTS stream error: {exc}", status_code=502)
            if attempt + 1 >= attempts:
                raise last_exc from exc
        finally:
            ws.close()

        # Brief backoff with fresh ConnectionId / MUID / Sec-MS-GEC on transient glitches
        delay = 0.25 if attempt == 0 else 0.6
        if overall_deadline - time.monotonic() > delay + 1.0:
            time.sleep(delay)

    if last_exc is not None:
        raise last_exc
    raise EdgeTtsError("Edge-TTS synthesis failed", status_code=502)


def _get_key_lock(cache_key: str) -> threading.Lock:
    with _KEY_LOCKS_GUARD:
        lock = _KEY_LOCKS.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            if len(_KEY_LOCKS) > 512:
                # Evict unheld locks to bound memory
                idle = [k for k, lk in _KEY_LOCKS.items() if not lk.locked()]
                for k in idle[:256]:
                    _KEY_LOCKS.pop(k, None)
            _KEY_LOCKS[cache_key] = lock
        return lock


def _prune_cache(
    cache_path: Path,
    *,
    keep_name: str | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> None:
    with _CACHE_LOCK:
        entries: list[tuple[float, int, Path]] = []
        total_size = 0
        try:
            for item in cache_path.iterdir():
                if not item.is_file() or item.suffix != ".mp3":
                    continue
                try:
                    st = item.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, item))
                total_size += st.st_size
        except OSError:
            return

        if len(entries) <= max_files and total_size <= max_bytes:
            return

        entries.sort(key=lambda row: row[0])
        count = len(entries)
        for _mtime, size, item in entries:
            if count <= max_files and total_size <= max_bytes:
                break
            if keep_name and item.name == keep_name:
                continue
            try:
                item.unlink(missing_ok=True)
                count -= 1
                total_size -= size
            except OSError:
                continue


def synthesize_bytes(
    text: str,
    voice: str = DEFAULT_VOICE,
    rate: str | float = "+0%",
    pitch: str | float = "+0Hz",
    cache_dir: Path | str | None = None,
    timeout: float = 15.0,
    *,
    use_cache: bool = True,
    sec_ms_gec: str | None = None,
    sec_ms_gec_version: str = SEC_MS_GEC_VERSION,
) -> bytes:
    """Synthesize speech into MP3 bytes using Edge ReadAloud (cached by default)."""
    if use_cache and sec_ms_gec is None and sec_ms_gec_version == SEC_MS_GEC_VERSION:
        path = synthesize_to_file(
            text,
            voice=voice,
            rate=rate,
            pitch=pitch,
            cache_dir=cache_dir,
            timeout=timeout,
        )
        return path.read_bytes()

    norm_voice = normalize_voice(voice)
    norm_rate = is_rate_str(rate)
    norm_pitch = normalize_pitch(pitch)
    chunks = _split_text_chunks(text)
    if not chunks:
        raise EdgeTtsError("Text to synthesize is empty", status_code=400)

    parts: list[bytes] = []
    for chunk in chunks:
        parts.append(
            _synthesize_chunk(
                chunk,
                voice=norm_voice,
                rate=norm_rate,
                pitch=norm_pitch,
                timeout=timeout,
                sec_ms_gec=sec_ms_gec,
                sec_ms_gec_version=sec_ms_gec_version,
            )
        )
    return b"".join(parts)


def synthesize_to_file(
    text: str,
    voice: str = DEFAULT_VOICE,
    rate: str | float = "+0%",
    pitch: str | float = "+0Hz",
    cache_dir: Path | str | None = None,
    timeout: float = 15.0,
) -> Path:
    """Synthesize speech to an LRU-cached MP3 file and return its Path."""
    norm_voice = normalize_voice(voice)
    norm_rate = is_rate_str(rate)
    norm_pitch = normalize_pitch(pitch)
    clean = _clean_text(text)
    if not clean:
        raise EdgeTtsError("Text to synthesize is empty", status_code=400)
    if len(clean) > MAX_TEXT_CHARS:
        clean = clean[:MAX_TEXT_CHARS]

    target_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    cache_key = hashlib.sha256(
        f"{norm_voice}\n{norm_rate}\n{norm_pitch}\n{clean}".encode("utf-8")
    ).hexdigest()
    target_path = target_dir / f"{cache_key}.mp3"

    if target_path.is_file() and target_path.stat().st_size > 0:
        try:
            os.utime(target_path, None)
        except OSError:
            pass
        return target_path

    key_lock = _get_key_lock(cache_key)
    with key_lock:
        if target_path.is_file() and target_path.stat().st_size > 0:
            try:
                os.utime(target_path, None)
            except OSError:
                pass
            return target_path

        chunks = _split_text_chunks(clean)
        parts: list[bytes] = []
        for chunk in chunks:
            parts.append(
                _synthesize_chunk(
                    chunk,
                    voice=norm_voice,
                    rate=norm_rate,
                    pitch=norm_pitch,
                    timeout=timeout,
                )
            )
        audio_bytes = b"".join(parts)

        tmp_path = target_dir / f"{cache_key}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp_path.write_bytes(audio_bytes)
            os.replace(tmp_path, target_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        _prune_cache(target_dir, keep_name=target_path.name)
        return target_path
