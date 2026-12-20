"""Pure Python 3.10+ stdlib Microsoft Edge ReadAloud TTS client with disk LRU cache.

Zero external dependencies: implements RFC 6455 WebSocket handshake/framing,
Sec-MS-GEC token generation, SSML escaping & chunking, and atomic LRU caching
using only the Python standard library.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import html
import os
from pathlib import Path
import re
import socket
import ssl
import struct
import threading
import time
import uuid

TRUSTED_CLIENT_TOKEN = "6A5AA1D4EAFF4E9FB37E23D68491D6F4"
SEC_MS_GEC_VERSION = "1-130.0.2849.68"
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"

EDGE_WSS_HOST = "speech.platform.bing.com"
EDGE_WSS_PORT = 443
EDGE_WSS_PATH = "/consumer/speech/synthesize/readaloud/edge/v1"
EDGE_ORIGIN = "chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold"
EDGE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0"
)
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WIN_EPOCH = 11644473600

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
]

_VOICE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
_SENTENCE_SPLIT_RE = re.compile(r"([。！？；!?;…\n]+)")
_RATE_PCT_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*%$")
_RATE_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_PITCH_HZ_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*Hz$", re.IGNORECASE)

_CACHE_LOCK = threading.Lock()
_KEY_LOCKS_GUARD = threading.Lock()
_KEY_LOCKS: dict[str, threading.Lock] = {}


class EdgeTtsError(RuntimeError):
    """Raised when Edge ReadAloud synthesis fails or returns an invalid stream."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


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


def generate_sec_ms_gec(
    clock_skew: float = 0.0,
    trusted_token: str = TRUSTED_CLIENT_TOKEN,
) -> str:
    """Compute the 5-minute rounded Windows FileTime SHA-256 Sec-MS-GEC token."""
    ticks = time.time() + float(clock_skew) + WIN_EPOCH
    ticks -= ticks % 300
    ticks_100ns = int(ticks * 10_000_000)
    raw = f"{ticks_100ns}{trusted_token}".encode("ascii")
    return hashlib.sha256(raw).hexdigest().upper()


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
    return chunks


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

    def connect(self) -> None:
        raw_sock: socket.socket | None = None
        try:
            raw_sock = socket.create_connection((self.host, self.port), timeout=self._remaining())
            ctx = ssl.create_default_context()
            self._sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
            raw_sock = None
            self._set_sock_timeout()
            self._handshake()
        except EdgeTtsError:
            self.close()
            raise
        except socket.timeout as exc:
            self.close()
            raise EdgeTtsError(f"Edge-TTS socket timeout: {exc}", status_code=504) from exc
        except (OSError, ssl.SSLError) as exc:
            if raw_sock is not None:
                try:
                    raw_sock.close()
                except OSError:
                    pass
            self.close()
            raise EdgeTtsError(f"Edge-TTS network error: {exc}", status_code=502) from exc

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
            "Pragma: no-cache",
            "Cache-Control: no-cache",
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

        if status_code != 101:
            err_code = status_code if status_code in (400, 401, 403, 404, 429, 500, 502, 503, 504) else 502
            raise EdgeTtsError(f"Edge-TTS handshake failed: HTTP {status_code or 'invalid'}", status_code=err_code)

        resp_headers = _parse_headers("\r\n".join(lines[1:]))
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
) -> bytes:
    conn_id = uuid.uuid4().hex
    gec = sec_ms_gec or generate_sec_ms_gec(trusted_token=trusted_token)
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
        timeout=timeout,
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
    except EdgeTtsError:
        raise
    except (OSError, ssl.SSLError) as exc:
        raise EdgeTtsError(f"Edge-TTS stream error: {exc}", status_code=502) from exc
    finally:
        ws.close()

    audio = b"".join(audio_parts)
    if not audio:
        raise EdgeTtsError("Edge-TTS returned empty audio stream", status_code=502)
    return audio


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
