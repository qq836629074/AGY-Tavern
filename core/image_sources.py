"""Configurable Multi-Source Image Search, Health Tester & Cropper Backend.

100% pure Python 3.10+ stdlib. Supports:
- Built-in keyless sources: PRTS Wiki (allimages/立绘+头像), BiliGame Wiki (blhx/ys/sr/ba),
  Bangumi v0 API, Moegirl mirrors (moegirl.uk / moegirl.icu), Wallhaven, Konachan, Yande.re,
  Safebooru.
- User-added custom sources persisted in `data/image_sources.json`.
- Parallel source connectivity & latency diagnostics.
- Multi-candidate gallery aggregation + direct candidate apply + cropped base64 saving.
"""

from __future__ import annotations

import base64
import concurrent.futures
import copy
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .session import TavernStore


# RFC 2544 benchmarking range (198.18.0.0/15) and Clash/Mihomo IPv6 FakeIP range (fc00::/18)
# are used by local TUN/FakeIP proxy clients (Clash, Mihomo, sing-box, v2rayN) for DNS answers
# of public domains. Allow them ONLY when returned by DNS for a public hostname, while strictly
# blocking literal private/FakeIP URLs and all loopback/RFC1918/link-local/metadata addresses.
_DNS_FAKEIP_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fc00::/18"),
)


def _is_blocked_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_dns_fakeip: bool = False,
) -> bool:
    if (
        ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    if allow_dns_fakeip and any(ip_obj in net for net in _DNS_FAKEIP_NETS):
        return False
    return not bool(ip_obj.is_global)


def _validate_public_http_url_static(url: str) -> str:
    """Static-only URL validation (scheme, host, literal IP) without live DNS resolution."""
    u = str(url or "").strip()
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("仅支持 http/https 公网地址")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "ip6-localhost", "ip6-loopback") or host.endswith((".local", ".localhost", ".internal")):
        raise ValueError("拒绝访问本地/内网地址")
    try:
        ip_lit = ipaddress.ip_address(host)
    except ValueError:
        return u
    if _is_blocked_ip(ip_lit, allow_dns_fakeip=False):
        raise ValueError("拒绝访问本地或局域网私有 IP 地址")
    return u


def _validate_public_http_url(url: str) -> str:
    """Validate that a URL is public http/https with live DNS fail-closed SSRF checks."""
    u = _validate_public_http_url_static(url)
    host = (urllib.parse.urlparse(u).hostname or "").strip().lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return u
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for item in infos:
            addr_str = item[4][0]
            try:
                ip_resolved = ipaddress.ip_address(addr_str.split("%", 1)[0])
            except ValueError:
                continue
            if _is_blocked_ip(ip_resolved, allow_dns_fakeip=True):
                raise ValueError("目标域名解析到内网/本地地址，已拦截")
    except socket.gaierror as exc:
        raise ValueError("目标域名无法解析，已拒绝访问") from exc
    return u


class _PublicOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every 3xx redirect target against public-IP SSRF rules."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, str(newurl or ""))
        _validate_public_http_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _open_public_url(req: urllib.request.Request, timeout: float = 8.0):
    _validate_public_http_url(req.full_url)
    # Respect unittest mocks of urllib.request.urlopen while keeping redirect SSRF protection in production
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout)
    opener = urllib.request.build_opener(_PublicOnlyRedirectHandler())
    return opener.open(req, timeout=timeout)


from collections import OrderedDict
import threading

_PROXY_IMG_CACHE: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
_PROXY_CACHE_LOCK = threading.Lock()
_PROXY_CACHE_MAX = 128


def _download_single_public_image(url: str, timeout: float = 12.0) -> tuple[bytes, str]:
    """Download one remote image safely with SSRF & 3xx redirect protection."""
    from . import auto_sprite

    safe_url = _validate_public_http_url(url)
    host = (urllib.parse.urlparse(safe_url).hostname or "").lower()
    ua = (
        "AGY-Tavern/0.6 (+https://github.com/qq836629074/AGY-Tavern)"
        if "donmai.us" in host
        else auto_sprite.USER_AGENT
    )
    hdrs = {
        "User-Agent": ua,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    ref = auto_sprite._referer_for_image_url(safe_url)
    if ref:
        hdrs["Referer"] = ref
    req = urllib.request.Request(safe_url, headers=hdrs)
    with _open_public_url(req, timeout=timeout) as resp:
        data = resp.read(auto_sprite.MAX_REMOTE_IMAGE_BYTES + 1)
    if len(data) < 64 or len(data) > auto_sprite.MAX_REMOTE_IMAGE_BYTES:
        raise ValueError("远程图片体积异常")
    ext = auto_sprite.detect_ext_from_bytes(
        data, fallback=Path(urllib.parse.urlparse(safe_url).path).suffix or ".png"
    )
    is_avif = len(data) >= 12 and data[4:8] == b"ftyp" and any(k in data[8:16] for k in (b"avif", b"avis", b"mif1"))
    if not (
        data.startswith(b"\x89PNG\r\n\x1a\n")
        or data[:3] == b"\xff\xd8\xff"
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or data[:6] in (b"GIF87a", b"GIF89a")
        or is_avif
    ):
        raise ValueError("远程响应不是有效图片")
    if is_avif:
        ext = ".avif"
    return data, ext


def _build_image_retry_urls(url: str, fallback_url: str = "") -> list[str]:
    """Build multi-mirror fallback queue for Pixiv & Booru image URLs."""
    urls: list[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        s = str(u or "").strip()
        if s and s not in seen:
            seen.add(s)
            urls.append(s)

    _add(url)
    if fallback_url:
        _add(fallback_url)
    low = str(url or "").lower()
    if "i.pixiv.re/" in low:
        px_orig = re.sub(r"^https?://i\.pixiv\.re/", "https://i.pximg.net/", url, flags=re.I)
        _add("https://madeinmagius-site.pages.dev/api/pixiv/image?url=" + urllib.parse.quote(px_orig, safe=""))
        _add(re.sub(r"^https?://i\.pixiv\.re/", "https://i.pixiv.cat/", url, flags=re.I))
    elif "i.pximg.net/" in low:
        _add(re.sub(r"^https?://i\.pximg\.net/", "https://i.pixiv.re/", url, flags=re.I))
        _add("https://madeinmagius-site.pages.dev/api/pixiv/image?url=" + urllib.parse.quote(url, safe=""))
    return urls


def _download_public_image(url: str, timeout: float = 12.0, fallback_url: str = "") -> tuple[bytes, str]:
    """Download remote image safely with automatic mirror fallback."""
    last_err: Exception | None = None
    for cand in _build_image_retry_urls(url, fallback_url=fallback_url):
        try:
            return _download_single_public_image(cand, timeout=timeout)
        except Exception as exc:
            last_err = exc
            continue
    raise last_err or ValueError("远程图片下载失败")

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/html,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

DEFAULT_IMAGE_SOURCES: list[dict[str, Any]] = [
    {
        "id": "prts_wiki",
        "name": "PRTS 明日方舟 Wiki",
        "type": "prts_mediawiki",
        "base_url": "https://prts.wiki/api.php",
        "test_url": "https://prts.wiki/api.php?action=query&list=allimages&aiprefix=%E7%AB%8B%E7%BB%98_%E5%87%AF%E5%B0%94%E5%B8%8C&ailimit=1&format=json",
        "roles": ["sprite", "avatar"],
        "enabled": True,
        "priority": 8,
        "builtin": True,
        "note": "官方高清透明 PNG 干员与 NPC 立绘/头像（支持博士等 NPC 词条页抓图）",
    },
    {
        "id": "bing_cn",
        "name": "必应图片（中文通用）",
        "type": "bing_images",
        "base_url": "https://cn.bing.com/images/async",
        "test_url": "https://cn.bing.com/images/async?q=%E4%BA%8C%E6%AC%A1%E5%85%83&first=1&count=2&mmasync=1",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 10,
        "builtin": True,
        "note": "国内极速直连中文自然语言搜图（知名角色与原创外貌描述皆可精准搜）",
    },
    {
        "id": "baidu_img",
        "name": "百度图片（中文通用）",
        "type": "baidu_images",
        "base_url": "https://image.baidu.com/search/acjson",
        "test_url": "https://image.baidu.com/search/acjson?tn=resultjson_com&word=%E4%BA%8C%E6%AC%A1%E5%85%83&rn=2&pn=0",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 14,
        "builtin": True,
        "note": "国内极速中文二次元头像/立绘/场景补充图库",
    },
    {
        "id": "magius_pixez",
        "name": "Pixiv / Magius 标签聚合",
        "type": "magius_pixez",
        "base_url": "https://madeinmagius-site.pages.dev/api/pixiv",
        "test_url": "https://madeinmagius-site.pages.dev/api/pixiv/autocomplete?q=amiya&source=pixiv",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 15,
        "builtin": True,
        "note": "免登录直搜 Pixiv / Danbooru / Sankaku 等 8 站，支持自由勾选共现标签与热度筛选",
    },
    {
        "id": "biligame_wiki",
        "name": "B站 GameWiki（星铁/原神/碧蓝/BA）",
        "type": "biligame_wiki",
        "base_url": "https://wiki.biligame.com",
        "test_url": "https://wiki.biligame.com/sr/api.php?action=query&meta=siteinfo&format=json",
        "roles": ["sprite", "avatar"],
        "enabled": True,
        "priority": 16,
        "builtin": True,
        "wikis": ["sr", "ys", "blhx", "ba"],
        "note": "国内极速直连官方二游 Wiki 图片库",
    },
    {
        "id": "bgm_api",
        "name": "Bangumi 番组计划 API",
        "type": "bangumi",
        "base_url": "https://api.bgm.tv/v0/search/characters",
        "test_url": "https://api.bgm.tv/v0/characters/1",
        "roles": ["sprite", "avatar"],
        "enabled": True,
        "priority": 20,
        "builtin": True,
        "note": "二次元全作品角色官图 API（网页关闭不影响 API）",
    },
    {
        "id": "moegirl_uk",
        "name": "萌娘百科镜像 (moegirl.uk)",
        "type": "mediawiki",
        "base_url": "https://moegirl.uk/api.php",
        "test_url": "https://moegirl.uk/api.php?action=query&meta=siteinfo&format=json",
        "roles": ["sprite", "avatar"],
        "enabled": True,
        "priority": 24,
        "builtin": True,
        "note": "萌娘百科可用镜像节点 1",
    },
    {
        "id": "moegirl_icu",
        "name": "萌娘百科镜像 (moegirl.icu)",
        "type": "mediawiki",
        "base_url": "https://moegirl.icu/api.php",
        "test_url": "https://moegirl.icu/api.php?action=query&meta=siteinfo&format=json",
        "roles": ["sprite", "avatar"],
        "enabled": True,
        "priority": 26,
        "builtin": True,
        "note": "萌娘百科可用镜像节点 2",
    },
    {
        "id": "wallhaven",
        "name": "Wallhaven 高清场景壁纸",
        "type": "wallhaven",
        "base_url": "https://wallhaven.cc/api/v1/search",
        "test_url": "https://wallhaven.cc/api/v1/search?q=anime+scenery&purity=100",
        "roles": ["scene"],
        "enabled": True,
        "priority": 12,
        "builtin": True,
        "note": "全年龄高质量动漫/都市/奇幻/自然场景背景图",
    },
    {
        "id": "safebooru",
        "name": "Safebooru 全年龄图库",
        "type": "gelbooru",
        "base_url": "https://safebooru.org/index.php",
        "test_url": "https://safebooru.org/index.php?page=dapi&s=post&q=index&json=1&limit=1&tags=solo",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 30,
        "builtin": True,
        "note": "英文 Tag 精准搜透明底/白底立绘与场景",
    },
    {
        "id": "konachan",
        "name": "Konachan 全年龄插画",
        "type": "moebooru",
        "base_url": "https://konachan.net/post.json",
        "test_url": "https://konachan.net/post.json?limit=1&tags=rating:s",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 35,
        "builtin": True,
        "note": "高清全年龄二次元角色插画与风景壁纸",
    },
    {
        "id": "yandere",
        "name": "Yande.re 全年龄高清图",
        "type": "moebooru",
        "base_url": "https://yande.re/post.json",
        "test_url": "https://yande.re/post.json?limit=1&tags=rating:s",
        "roles": ["sprite", "avatar", "scene"],
        "enabled": True,
        "priority": 40,
        "builtin": True,
        "note": "超高清二次元角色插画与壁纸补充库",
    },
]

SUPPORTED_SOURCE_TYPES: tuple[str, ...] = (
    "prts_mediawiki",
    "bing_images",
    "baidu_images",
    "magius_pixez",
    "biligame_wiki",
    "bangumi",
    "mediawiki",
    "gelbooru",
    "moebooru",
    "wallhaven",
    "custom_json",
)


def get_magius_api_base(store: TavernStore) -> str:
    """Resolve configured MadeInMagius API base URL from image sources config."""
    from .magius_search import DEFAULT_MAGIUS_API_BASE, normalize_magius_api_base

    for s in load_image_sources(store):
        if s.get("id") == "magius_pixez" or s.get("type") == "magius_pixez":
            url = str(s.get("base_url") or "").strip()
            if url:
                return normalize_magius_api_base(url)
    return DEFAULT_MAGIUS_API_BASE


def _sources_config_path(store: TavernStore) -> Path:
    return store.root / "data" / "image_sources.json"


def _normalize_source_entry(raw: dict[str, Any], *, builtin: bool = False) -> dict[str, Any]:
    sid = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(raw.get("id") or "").strip())[:48]
    if not sid:
        sid = f"custom_{int(time.time() * 1000) % 1000000}"
    stype = str(raw.get("type") or "custom_json").strip().lower()
    if stype not in SUPPORTED_SOURCE_TYPES:
        stype = "custom_json"
    roles_raw = raw.get("roles") or ["sprite", "avatar"]
    roles = [r for r in roles_raw if r in ("sprite", "avatar", "scene")] or ["sprite", "avatar"]
    base_url = str(raw.get("base_url") or "").strip()
    test_url = str(raw.get("test_url") or "").strip() or base_url.replace("{query}", "solo")
    entry: dict[str, Any] = {
        "id": sid,
        "name": str(raw.get("name") or sid).strip()[:64],
        "type": stype,
        "base_url": base_url,
        "test_url": test_url,
        "roles": roles,
        "enabled": bool(raw.get("enabled", True)),
        "priority": int(raw.get("priority", 50)),
        "builtin": bool(builtin or raw.get("builtin", False)),
        "note": str(raw.get("note") or "").strip()[:140],
    }
    if raw.get("wikis"):
        entry["wikis"] = [str(w).strip() for w in raw["wikis"] if str(w).strip()]
    return entry


def load_image_sources(store: TavernStore) -> list[dict[str, Any]]:
    """Load built-in + user-customized image sources merged in priority order."""
    builtins = {s["id"]: copy.deepcopy(s) for s in DEFAULT_IMAGE_SOURCES}
    p = _sources_config_path(store)
    saved: list[dict[str, Any]] = []
    if p.is_file():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and isinstance(obj.get("sources"), list):
                saved = obj["sources"]
            elif isinstance(obj, list):
                saved = obj
        except Exception:
            saved = []

    merged: dict[str, dict[str, Any]] = {}
    for sid, b in builtins.items():
        merged[sid] = b

    for item in saved:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        if sid in builtins:
            cur = copy.deepcopy(builtins[sid])
            cur["enabled"] = bool(item.get("enabled", cur["enabled"]))
            if "priority" in item:
                try:
                    cur["priority"] = int(item["priority"])
                except Exception:
                    pass
            if item.get("base_url"):
                cur["base_url"] = str(item["base_url"]).strip()
            if item.get("test_url"):
                cur["test_url"] = str(item["test_url"]).strip()
            merged[sid] = cur
        else:
            norm = _normalize_source_entry(item, builtin=False)
            if norm["base_url"]:
                merged[norm["id"]] = norm

    out = sorted(merged.values(), key=lambda x: (int(x.get("priority", 50)), x["id"]))
    return out


def save_image_sources(store: TavernStore, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Persist user overrides & custom image sources to `data/image_sources.json`."""
    builtin_ids = {s["id"] for s in DEFAULT_IMAGE_SOURCES}
    clean_list: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in sources:
        if not isinstance(item, dict):
            continue
        norm = _normalize_source_entry(item, builtin=(str(item.get("id") or "") in builtin_ids))
        if not norm["base_url"] or norm["id"] in seen:
            continue
        _validate_public_http_url_static(norm["base_url"].replace("{query}", "solo"))
        if norm.get("test_url"):
            _validate_public_http_url_static(str(norm["test_url"]).replace("{query}", "solo"))
        seen.add(norm["id"])
        clean_list.append(norm)

    p = _sources_config_path(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps({"sources": clean_list}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return load_image_sources(store)


def _probe_single_source(src: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
    url = str(src.get("test_url") or src.get("base_url") or "").strip()
    if "{query}" in url:
        url = url.replace("{query}", "solo")
    t0 = time.monotonic()
    try:
        url = _validate_public_http_url(url)
    except ValueError as exc:
        return {
            "id": src["id"],
            "name": src["name"],
            "ok": False,
            "status_code": 0,
            "latency_ms": 0,
            "message": str(exc),
        }
    req = urllib.request.Request(url, headers=dict(DEFAULT_HEADERS), method="GET")
    try:
        with _open_public_url(req, timeout=timeout) as resp:
            code = int(getattr(resp, "status", 200) or 200)
            sample = resp.read(256)
            ms = int((time.monotonic() - t0) * 1000)
            ok = 200 <= code < 400 and len(sample) > 0
            return {
                "id": src["id"],
                "name": src["name"],
                "ok": ok,
                "status_code": code,
                "latency_ms": ms,
                "message": f"连通正常 ({ms}ms)" if ok else f"返回空响应 (HTTP {code})",
            }
    except urllib.error.HTTPError as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return {
            "id": src["id"],
            "name": src["name"],
            "ok": False,
            "status_code": int(exc.code or 0),
            "latency_ms": ms,
            "message": f"HTTP {exc.code} 受限/拒绝",
        }
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        msg = str(exc)
        short = "连接超时" if ("timed out" in msg.lower() or "timeout" in msg.lower()) else msg[:80]
        return {
            "id": src["id"],
            "name": src["name"],
            "ok": False,
            "status_code": 0,
            "latency_ms": ms,
            "message": short,
        }


def test_image_sources(
    store: TavernStore,
    source_ids: list[str] | None = None,
    timeout: float = 5.0,
) -> list[dict[str, Any]]:
    """Concurrently probe image sources for reachability, HTTP status, and latency."""
    sources = load_image_sources(store)
    if source_ids:
        wanted = set(source_ids)
        targets = [s for s in sources if s["id"] in wanted]
    else:
        targets = sources
    if not targets:
        return []
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        futs = {pool.submit(_probe_single_source, s, timeout): s["id"] for s in targets}
        for fut in concurrent.futures.as_completed(futs):
            sid = futs[fut]
            try:
                results[sid] = fut.result()
            except Exception as exc:
                results[sid] = {"id": sid, "ok": False, "status_code": 0, "latency_ms": 0, "message": str(exc)[:80]}
    return [results[s["id"]] for s in targets if s["id"] in results]


_MAX_REMOTE_JSON_BYTES = 4 * 1024 * 1024


def _fetch_json(url: str, *, timeout: float = 5.0, data: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    hdrs = dict(DEFAULT_HEADERS)
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data is not None else "GET")
    with _open_public_url(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_REMOTE_JSON_BYTES + 1)
    if len(raw) > _MAX_REMOTE_JSON_BYTES:
        raise ValueError("远程 JSON 响应超过 4MB 安全上限")
    return json.loads(raw.decode("utf-8", errors="replace"))


def _query_prts_mediawiki(src: dict[str, Any], query: str, kind: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    from . import auto_sprite

    ip_hint, core = auto_sprite.parse_acg_query(query)
    if ip_hint and ip_hint != "arknights":
        return []
    q = str(core or query or "").strip()
    if not q or len(q) > 20:
        return []
    base = src["base_url"]
    prefixes = [f"立绘_{q}", f"头像_{q}"] if kind == "sprite" else [f"头像_{q}", f"立绘_{q}"]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for prefix in prefixes:
        params = urllib.parse.urlencode({
            "action": "query",
            "list": "allimages",
            "aiprefix": prefix,
            "ailimit": str(max(4, limit)),
            "format": "json",
        })
        try:
            res = _fetch_json(f"{base}?{params}", timeout=timeout)
        except Exception:
            continue
        for item in (res.get("query") or {}).get("allimages") or []:
            u = str(item.get("url") or "").strip()
            if not u or u in seen:
                continue
            seen.add(u)
            out.append({
                "url": u,
                "thumb_url": u,
                "source_id": src["id"],
                "source_name": src["name"],
                "title": str(item.get("name") or q),
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "transparent": u.lower().endswith(".png"),
            })
            if len(out) >= limit:
                return out

    # Step 2: Inspect the PRTS wiki page itself for NPC official PNGs (e.g. "博士" -> 文件:Npc doctor.png)
    if len(out) < limit:
        try:
            p_params = urllib.parse.urlencode({
                "action": "query",
                "titles": q,
                "prop": "images",
                "imlimit": "25",
                "redirects": "1",
                "format": "json",
            })
            pres = _fetch_json(f"{base}?{p_params}", timeout=min(timeout, 4.0))
            img_titles: list[str] = []
            for pdata in ((pres.get("query") or {}).get("pages") or {}).values():
                for im in (pdata.get("images") or []):
                    t = str(im.get("title") or "")
                    low_t = t.lower()
                    if not any(low_t.endswith(ext) for ext in (".png", ".webp", ".jpg", ".jpeg")):
                        continue
                    if any(bad in t for bad in ("干员档案", "图标", "技能", "道具", "阵营", "职业", "星级", "背景", "logo", "Logo")):
                        continue
                    if any(good in low_t for good in ("npc", "avg", "char", "立绘", "头像", "doctor", q.lower())):
                        img_titles.append(t)
            if img_titles:
                ii_params = urllib.parse.urlencode({
                    "action": "query",
                    "titles": "|".join(img_titles[:6]),
                    "prop": "imageinfo",
                    "iiprop": "url|size",
                    "format": "json",
                })
                ires = _fetch_json(f"{base}?{ii_params}", timeout=min(timeout, 4.0))
                for pdata in ((ires.get("query") or {}).get("pages") or {}).values():
                    ii = (pdata.get("imageinfo") or [{}])[0]
                    u = str(ii.get("url") or "").strip()
                    w = int(ii.get("width") or 0)
                    h = int(ii.get("height") or 0)
                    if not u or u in seen or (w > 0 and w < 120):
                        continue
                    seen.add(u)
                    out.append({
                        "url": u,
                        "thumb_url": u,
                        "source_id": src["id"],
                        "source_name": src["name"],
                        "title": str(pdata.get("title") or q).replace("文件:", ""),
                        "width": w,
                        "height": h,
                        "transparent": u.lower().endswith(".png"),
                    })
                    if len(out) >= limit:
                        return out
        except Exception:
            pass
    return out


def _query_bing_images(src: dict[str, Any], query: str, kind: str, limit: int, timeout: float, page: int = 0) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    # Enrich bare Chinese queries with anime sprite/avatar/scene keywords if not already included
    q_search = q
    if re.search(r"[\u4e00-\u9fff]", q):
        if kind == "scene":
            if not any(k in q for k in ("场景", "背景", "壁纸", "风景")):
                q_search = f"{q} 二次元 场景 壁纸"
        elif kind == "avatar":
            if "头像" not in q:
                q_search = f"{q} 二次元 头像"
        else:
            if not any(k in q for k in ("立绘", "全身", "半身", "插画")):
                q_search = f"{q} 二次元 立绘"

    first_offset = 1 + max(0, int(page)) * 18
    params = urllib.parse.urlencode({
        "q": q_search,
        "first": str(first_offset),
        "count": str(max(18, limit * 3)),
        "mmasync": "1",
    })
    req = urllib.request.Request(
        f"{src['base_url']}?{params}",
        headers={**DEFAULT_HEADERS, "Referer": "https://cn.bing.com/images/search"},
    )
    try:
        with _open_public_url(req, timeout=timeout) as resp:
            raw = resp.read(_MAX_REMOTE_JSON_BYTES + 1)
        if len(raw) > _MAX_REMOTE_JSON_BYTES:
            return []
        html = raw.decode("utf-8", errors="replace")
    except Exception:
        return []

    import html as _html_lib

    # Parse paired tile metadata m="{...}" so every murl gets its fast Microsoft CDN turl thumbnail!
    raw_tiles = re.findall(r'\bm="(\{[^"]+\})"', html)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_m in raw_tiles:
        try:
            obj = json.loads(_html_lib.unescape(raw_m))
        except Exception:
            continue
        murl = str(obj.get("murl") or "").strip()
        turl = str(obj.get("turl") or "").strip()
        title = str(obj.get("t") or q_search).strip()[:60]
        u = murl or turl
        if not u or not u.startswith("http") or u in seen:
            continue
        low_u = u.lower()
        if any(bad in low_u for bad in (".svg", ".ico", "watermark", "shutterstock", "gettyimages")):
            continue
        seen.add(u)
        out.append({
            "url": u,
            "thumb_url": turl if turl.startswith("http") else u,
            "source_id": src["id"],
            "source_name": src["name"],
            "title": title or q_search,
            "width": 0,
            "height": 0,
            "transparent": low_u.endswith(".png"),
        })
        if len(out) >= limit:
            break
    return out


def _query_baidu_images(src: dict[str, Any], query: str, kind: str, limit: int, timeout: float, page: int = 0) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    q_search = q
    if re.search(r"[\u4e00-\u9fff]", q):
        if kind == "scene":
            if not any(k in q for k in ("场景", "背景", "壁纸", "风景")):
                q_search = f"{q} 二次元 场景 壁纸"
        elif kind == "avatar":
            if "头像" not in q:
                q_search = f"{q} 二次元 头像"
        else:
            if not any(k in q for k in ("立绘", "全身", "半身", "插画")):
                q_search = f"{q} 二次元 立绘"

    params = urllib.parse.urlencode({
        "tn": "resultjson_com",
        "word": q_search,
        "rn": str(max(18, limit * 2)),
        "pn": str(max(0, int(page)) * 18),
    })
    try:
        res = _fetch_json(
            f"{src['base_url']}?{params}",
            timeout=timeout,
            headers={"Referer": "https://image.baidu.com/"},
        )
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in (res.get("data") or []):
        if not isinstance(item, dict):
            continue
        u = str(item.get("middleURL") or item.get("thumbURL") or "").strip()
        thumb = str(item.get("thumbURL") or u).strip()
        if not u or not u.startswith("http") or u in seen:
            continue
        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        if kind == "scene" and w > 0 and h > 0 and w < h:
            continue
        seen.add(u)
        title = re.sub(r"<[^>]+>", "", str(item.get("fromPageTitle") or q_search)).strip()[:56]
        out.append({
            "url": u,
            "thumb_url": thumb or u,
            "source_id": src["id"],
            "source_name": src["name"],
            "title": title or q_search,
            "width": w,
            "height": h,
            "transparent": "f=png" in u.lower() or u.lower().endswith(".png"),
        })
        if len(out) >= limit:
            break
    return out


def _query_biligame_wiki(src: dict[str, Any], query: str, kind: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    from . import auto_sprite

    ip_hint, core = auto_sprite.parse_acg_query(query)
    q = str(core or query or "").strip()
    if not q or len(q) > 20:
        return []
    all_wikis = src.get("wikis") or ["sr", "ys", "blhx", "ba"]
    if ip_hint:
        if ip_hint in all_wikis:
            wikis = [ip_hint]
        else:
            # Explicit other IP (e.g. arknights) should NOT query Genshin/StarRail wikis!
            return []
    else:
        wikis = all_wikis
    base_root = src["base_url"].rstrip("/")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    want_kw = ("立绘", "全身", "半身", "角色", "皮肤") if kind == "sprite" else ("头像", "图标", "立绘", "角色")

    def _probe_one_wiki(w: str) -> list[dict[str, Any]]:
        api = f"{base_root}/{w}/api.php"
        qs = urllib.parse.urlencode({
            "action": "query",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": q,
            "gsrlimit": "8",
            "prop": "imageinfo",
            "iiprop": "url|size",
            "format": "json",
        })
        try:
            res = _fetch_json(f"{api}?{qs}", timeout=min(timeout, 4.0))
        except Exception:
            return []
        hits: list[tuple[int, dict[str, Any]]] = []
        for p in ((res.get("query") or {}).get("pages") or {}).values():
            title = str(p.get("title") or "")
            ii = (p.get("imageinfo") or [{}])[0]
            u = str(ii.get("url") or "").strip()
            width = int(ii.get("width") or 0)
            height = int(ii.get("height") or 0)
            if not u or width < 120 or height < 120:
                continue
            low_u = u.lower()
            if not any(low_u.endswith(ext) for ext in (".png", ".webp", ".jpg", ".jpeg")):
                continue
            sc = 0
            if q in title:
                sc += 30
            if any(k in title for k in want_kw):
                sc += 25
            if low_u.endswith(".png"):
                sc += 15
            if kind == "sprite" and height >= width:
                sc += 10
            hits.append((sc, {
                "url": u,
                "thumb_url": u,
                "source_id": src["id"],
                "source_name": f"{src['name']} ({w})",
                "title": title.replace("文件:", ""),
                "width": width,
                "height": height,
                "transparent": low_u.endswith(".png"),
            }))
        hits.sort(key=lambda x: x[0], reverse=True)
        return [h[1] for h in hits[:3]]

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(wikis))) as pool:
        for res_list in pool.map(_probe_one_wiki, wikis):
            for item in res_list:
                if item["url"] not in seen:
                    seen.add(item["url"])
                    out.append(item)
                    if len(out) >= limit:
                        return out
    return out


def _query_mediawiki(src: dict[str, Any], query: str, kind: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    base = src["base_url"]
    params = urllib.parse.urlencode({
        "action": "query",
        "titles": q,
        "prop": "pageimages",
        "pithumbsize": "900",
        "piprop": "thumbnail|original",
        "redirects": "1",
        "format": "json",
    })
    out: list[dict[str, Any]] = []
    try:
        res = _fetch_json(f"{base}?{params}", timeout=timeout)
        pages = (res.get("query") or {}).get("pages") or {}
        for pdata in pages.values():
            if not isinstance(pdata, dict):
                continue
            orig = ((pdata.get("original") or {}).get("source")) or ""
            thumb = ((pdata.get("thumbnail") or {}).get("source")) or ""
            url = str(orig or thumb).strip()
            if url:
                out.append({
                    "url": url,
                    "thumb_url": str(thumb or url),
                    "source_id": src["id"],
                    "source_name": src["name"],
                    "title": str(pdata.get("title") or q),
                    "width": int((pdata.get("original") or pdata.get("thumbnail") or {}).get("width") or 0),
                    "height": int((pdata.get("original") or pdata.get("thumbnail") or {}).get("height") or 0),
                    "transparent": url.lower().endswith(".png"),
                })
                if len(out) >= limit:
                    break
    except Exception:
        pass
    return out


def _query_bangumi(src: dict[str, Any], query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    body = json.dumps({"keyword": q, "limit": max(3, limit)}).encode("utf-8")
    try:
        res = _fetch_json(
            src["base_url"],
            timeout=timeout,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": "AGY-Tavern/0.4.0 (https://github.com/qq836629074/AGY-Tavern)"},
        )
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for item in (res.get("data") or []):
        if not isinstance(item, dict):
            continue
        imgs = item.get("images") or {}
        url = str(imgs.get("large") or imgs.get("medium") or imgs.get("grid") or "").strip()
        thumb = str(imgs.get("medium") or imgs.get("grid") or url).strip()
        if url.startswith("//"):
            url = "https:" + url
        if thumb.startswith("//"):
            thumb = "https:" + thumb
        if url:
            out.append({
                "url": url,
                "thumb_url": thumb or url,
                "source_id": src["id"],
                "source_name": src["name"],
                "title": str(item.get("name") or q),
                "width": 0,
                "height": 0,
                "transparent": False,
            })
        if len(out) >= limit:
            break
    return out


def _query_wallhaven(src: dict[str, Any], tags: list[str], limit: int, timeout: float, page: int = 0) -> list[dict[str, Any]]:
    clean = [re.sub(r"[^a-zA-Z0-9\s\-]", "", t.replace("_", " ")) for t in tags if t and not t.startswith("-")]
    q = " ".join([c for c in clean if c not in ("rating:general", "no humans", "scenery")][:3]).strip() or "anime scenery"
    if "anime" not in q.lower():
        q = f"anime {q}"
    params = urllib.parse.urlencode({
        "q": q,
        "categories": "010",  # Anime category
        "purity": "100",      # SFW only
        "atleast": "1280x720",
        "ratios": "16x9,16x10",
        "sorting": "relevance",
        "page": str(max(1, int(page) + 1)),
    })
    try:
        res = _fetch_json(f"{src['base_url']}?{params}", timeout=timeout)
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for item in (res.get("data") or []):
        if not isinstance(item, dict):
            continue
        url = str(item.get("path") or "").strip()
        thumbs = item.get("thumbs") or {}
        thumb = str(thumbs.get("large") or thumbs.get("original") or thumbs.get("small") or url).strip()
        if not url:
            continue
        out.append({
            "url": url,
            "thumb_url": thumb or url,
            "source_id": src["id"],
            "source_name": src["name"],
            "title": str(item.get("id") or q),
            "width": int(item.get("dimension_x") or 0),
            "height": int(item.get("dimension_y") or 0),
            "transparent": False,
        })
        if len(out) >= limit:
            break
    return out


def _query_moebooru(src: dict[str, Any], tags: list[str], kind: str, limit: int, timeout: float, page: int = 0) -> list[dict[str, Any]]:
    clean = [re.sub(r"[^a-zA-Z0-9_:\-()'.]", "", t) for t in tags if t and not t.startswith("rating:")]
    pos = [t for t in clean if not t.startswith("-")]
    attempts = [pos[:3]]
    if len(pos) > 2:
        attempts.append(pos[:2])
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for att in attempts:
        q_tags = ["rating:s"] + att
        params = urllib.parse.urlencode({
            "limit": str(max(18, limit * 3)),
            "page": str(max(1, int(page) + 1)),
            "tags": " ".join(q_tags),
        })
        try:
            res = _fetch_json(f"{src['base_url']}?{params}", timeout=timeout)
        except Exception:
            continue
        if not isinstance(res, list):
            continue
        for item in res:
            if not isinstance(item, dict):
                continue
            if str(item.get("rating") or "s").lower() != "s":
                continue
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            if kind == "scene" and w > 0 and h > 0 and w < h:
                continue
            url = str(item.get("sample_url") or item.get("file_url") or "").strip()
            thumb = str(item.get("preview_url") or url).strip()
            if url.startswith("//"):
                url = "https:" + url
            if thumb.startswith("//"):
                thumb = "https:" + thumb
            if not url or url in seen:
                continue
            seen.add(url)
            out.append({
                "url": url,
                "thumb_url": thumb or url,
                "source_id": src["id"],
                "source_name": src["name"],
                "title": str(item.get("tags") or "")[:60],
                "width": w,
                "height": h,
                "transparent": url.lower().endswith(".png"),
            })
            if len(out) >= limit:
                return out
        if len(out) >= max(4, limit // 2):
            break
    return out


def _query_custom_json(src: dict[str, Any], query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
    tpl = str(src.get("base_url") or "").strip()
    if not tpl:
        return []
    enc_q = urllib.parse.quote(str(query or "solo").strip())
    url = tpl.replace("{query}", enc_q) if "{query}" in tpl else tpl
    try:
        safe_url = _validate_public_http_url(url)
    except ValueError:
        return []
    req = urllib.request.Request(safe_url, headers=dict(DEFAULT_HEADERS))
    try:
        with _open_public_url(req, timeout=timeout) as resp:
            text = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
    except Exception:
        return []
    found = re.findall(r"https?://[^\s\"'<>\\]+\.(?:png|webp|jpg|jpeg)(?:\?[^\s\"'<>\\]*)?", text, re.I)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for u in found:
        if u in seen:
            continue
        seen.add(u)
        out.append({
            "url": u,
            "thumb_url": u,
            "source_id": src["id"],
            "source_name": src["name"],
            "title": query,
            "width": 0,
            "height": 0,
            "transparent": u.lower().endswith(".png"),
        })
        if len(out) >= limit:
            break
    return out


def suggest_tags_with_llm(
    store: TavernStore,
    *,
    kind: str,
    name: str = "",
    description: str = "",
    location: str = "",
) -> list[str]:
    """Optional lightweight LLM helper to convert character/scene description into accurate Danbooru English tags."""
    try:
        from .llm_api import LLMApiManager, stream_llm_completion
    except Exception:
        return []
    try:
        mgr = LLMApiManager(store)
        prof = mgr.get_aux_profile(mgr.get_active_profile())
    except Exception:
        return []
    if not isinstance(prof, dict) or not prof.get("base_url") or not prof.get("model"):
        return []
    if not prof.get("api_key") and str(prof.get("id") or "") != "ollama_local":
        return []
    if kind == "scene":
        prompt = (
            f"Convert this visual novel location into 3 to 5 concise English Danbooru/Wallhaven scenery tags "
            f"(lowercase, underscore-separated, comma-delimited, NO explanation, NO characters): {location or name}"
        )
    else:
        prompt = (
            f"Convert this anime/novel character into 3 to 5 concise English Danbooru tags "
            f"(if famous ACG character, include exact character_name_(series) tag first; otherwise hair/eye/outfit tags; "
            f"lowercase, underscore-separated, comma-delimited, NO explanation): "
            f"Name={name}; Desc={description[:240]}"
        )
    try:
        req_prof = dict(prof)
        req_prof["max_tokens"] = 60
        req_prof["temperature"] = 0.2
        req_prof["timeout"] = 10
        raw = "".join(
            stream_llm_completion(
                req_prof,
                "You output only comma-separated lowercase Danbooru tags with no extra text.",
                [{"role": "user", "content": prompt}],
            )
        )
        parts = [re.sub(r"[^a-zA-Z0-9_:\-()'.]", "", p.strip().lower().replace(" ", "_")) for p in re.split(r"[,\n;]+", raw)]
        return [p for p in parts if p and len(p) <= 48][:5]
    except Exception:
        return []


_RANDOM_FEMALE_QUERIES: tuple[str, ...] = (
    "二次元 美少女",
    "日系 动漫 少女 插画",
    "二次元 校园 少女",
    "二次元 幻想 美少女",
    "日系 轻小说 女主 插画",
    "二次元 银发 美少女",
    "二次元 黑发 长发 少女",
    "二次元 萌妹 角色",
    "日系 视觉小说 女角色",
    "二次元 治愈系 少女",
    "二次元 酷飒 少女",
    "二次元 魔法少女 插画",
)
_RANDOM_MALE_QUERIES: tuple[str, ...] = (
    "二次元 美少年",
    "日系 动漫 少年 插画",
    "二次元 帅哥 角色",
    "二次元 银发 美少年",
    "日系 乙女 男主 插画",
    "二次元 高冷 青年",
    "二次元 校园 少年",
    "二次元 幻想 少年 骑士",
    "二次元 黑发 美少年",
    "日系 动漫 俊美 青年",
)
_RANDOM_FEMALE_BOORU_MODS: tuple[str, ...] = (
    "", "long_hair", "short_hair", "silver_hair", "black_hair", "blonde_hair",
    "school_uniform", "dress", "smile", "blue_eyes", "red_eyes", "twintails",
)
_RANDOM_MALE_BOORU_MODS: tuple[str, ...] = (
    "", "short_hair", "black_hair", "white_hair", "blonde_hair",
    "suit", "coat", "school_uniform", "blue_eyes", "smile",
)


def search_media_candidates(
    store: TavernStore,
    *,
    kind: str = "sprite",
    query: str = "",
    name: str = "",
    description: str = "",
    personality: str = "",
    role: str = "",
    location: str = "",
    time_str: str = "",
    limit: int = 28,
    page: int = 0,
    source_ids: list[str] | None = None,
    use_llm_tags: bool = False,
    search_mode: str = "auto",
    timeout: float = 5.5,
) -> dict[str, Any]:
    """Aggregate multi-source image candidates in parallel with pagination for interactive player selection."""
    from . import auto_sprite

    kind = kind if kind in ("sprite", "avatar", "scene") else "sprite"
    page = max(0, int(page or 0))
    limit = max(4, min(36, int(limit or 28)))
    mode_req = str(search_mode or "auto").strip().lower()
    if mode_req not in ("auto", "visual", "name", "random"):
        mode_req = "auto"

    sources = load_image_sources(store)
    wanted = set(source_ids) if source_ids else None
    active_sources = [
        s for s in sources
        if s.get("enabled", True)
        and kind in (s.get("roles") or [])
        and (wanted is None or s["id"] in wanted)
    ]

    q_input = str(query or "").strip()
    base_name = str(name or "").strip()
    q_raw = q_input or (location if kind == "scene" else base_name)
    q_clean = auto_sprite._clean_character_query_name(q_raw) if kind != "scene" else q_raw

    # Smart Original Character (OC) detection & Chinese visual appearance query synthesis
    oc_visual_query = (
        auto_sprite.build_oc_visual_query(
            name=base_name or q_clean,
            description=description,
            personality=personality,
            role=role,
            kind=kind,
        )
        if kind != "scene"
        else ""
    )
    is_oc = (
        auto_sprite.is_likely_original_character(
            name=base_name or q_clean,
            description=description,
            personality=personality,
            role=role,
        )
        if kind != "scene"
        else False
    )

    user_typed_custom = bool(q_input and base_name and q_input != base_name)
    is_male_hint = bool(re.search(r"男|少年|青年|大叔|兄|哥|叔|师兄|公子|皇帝|将军|王子|boy|male|man", f"{base_name} {description} {personality} {role}", re.I))
    generic_kind_zh = "头像" if kind == "avatar" else "立绘"
    rand_pool = _RANDOM_MALE_QUERIES if is_male_hint else _RANDOM_FEMALE_QUERIES
    generic_bystander_zh = f"{rand_pool[page % len(rand_pool)]} {generic_kind_zh}"

    if kind == "scene":
        effective_mode = "scene"
        effective_zh_query = q_raw
    elif mode_req == "random":
        effective_mode = "random"
        effective_zh_query = generic_bystander_zh
    elif mode_req == "visual":
        effective_mode = "visual"
        effective_zh_query = q_input if (user_typed_custom and q_input != oc_visual_query) else (oc_visual_query or generic_bystander_zh)
    elif mode_req == "name":
        effective_mode = "name"
        effective_zh_query = q_raw
    else:
        # auto: for Original Characters, search by visual traits (or fallback to anime bystander pool so user can freely pick!)
        if is_oc and not user_typed_custom:
            effective_mode = "visual"
            effective_zh_query = oc_visual_query or generic_bystander_zh
        else:
            effective_mode = "name"
            effective_zh_query = q_raw

    # Build English tag query for booru/wallhaven sources
    llm_tags: list[str] = []
    if use_llm_tags:
        llm_tags = suggest_tags_with_llm(
            store,
            kind=kind,
            name=q_clean or base_name,
            description=description,
            location=q_clean or location,
        )

    is_english_query = bool(q_raw and re.fullmatch(r"[a-zA-Z0-9_\-:\s()'.,]+", q_raw))
    booru_tags: list[str] = []
    has_specific_booru = False
    if llm_tags:
        booru_tags = list(llm_tags)
        has_specific_booru = True
    elif is_english_query:
        booru_tags = [t.strip().replace(" ", "_") for t in re.split(r"[,\s]+", q_raw) if t.strip()]
        has_specific_booru = bool(booru_tags)
    elif kind == "scene":
        booru_tags = auto_sprite.extract_scene_tags(q_clean or location, time_str=time_str) + ["-1girl", "-1boy"]
        has_specific_booru = True
    elif effective_mode == "random":
        mod_pool = _RANDOM_MALE_BOORU_MODS if is_male_hint else _RANDOM_FEMALE_BOORU_MODS
        mod_tag = mod_pool[page % len(mod_pool)]
        booru_tags = ["1boy" if is_male_hint else "1girl", "solo"] + ([mod_tag] if mod_tag else [])
        has_specific_booru = True
    else:
        acg_tag = "" if effective_mode == "visual" else auto_sprite._lookup_acg_booru_tag(q_raw or base_name)
        if acg_tag:
            booru_tags = [acg_tag, "solo"]
            has_specific_booru = True
        else:
            # Extract concrete visual traits from user query + description/personality/role
            vis_desc = f"{effective_zh_query if effective_mode == 'visual' else ''} {q_input if user_typed_custom else ''} {description}".strip()
            extracted = auto_sprite.extract_visual_tags(
                name="" if effective_mode == "visual" else (q_clean or base_name),
                description=vis_desc,
                personality=personality,
                role=role,
            )
            concrete = [t for t in extracted if t not in ("1girl", "1boy", "solo")]
            if concrete:
                booru_tags = extracted
                has_specific_booru = True
            elif is_oc or effective_mode == "visual":
                # For Original Characters, explicitly allow general anime girl/boy pool so the player can freely pick!
                booru_tags = extracted or ["1boy" if is_male_hint else "1girl", "solo"]
                has_specific_booru = True
            else:
                # For known ACG name searches without booru tag, avoid polluting with unrelated random girls
                booru_tags = []
                has_specific_booru = False

    skip_wiki_for_oc = effective_mode in ("visual", "random")
    src_page = page // len(rand_pool) if effective_mode == "random" else page
    booru_page = page * 2 if effective_mode == "random" else page

    def _run_one(src: dict[str, Any]) -> tuple[str, list[dict[str, Any]], str]:
        stype = src["type"]
        try:
            if stype == "prts_mediawiki":
                if skip_wiki_for_oc or is_english_query or page > 0:
                    return src["id"], [], ""
                hits = _query_prts_mediawiki(src, q_raw, kind, limit=6, timeout=timeout)
            elif stype == "bing_images":
                hits = _query_bing_images(src, effective_zh_query or " ".join(booru_tags[:3]), kind, limit=10, timeout=timeout, page=src_page)
            elif stype == "baidu_images":
                hits = _query_baidu_images(src, effective_zh_query or " ".join(booru_tags[:3]), kind, limit=10, timeout=timeout, page=src_page)
            elif stype == "magius_pixez":
                from .magius_search import query_magius_as_image_source

                mag_q = effective_zh_query or q_clean or " ".join(booru_tags[:2])
                hits = query_magius_as_image_source(
                    src,
                    mag_q,
                    kind,
                    limit=10,
                    timeout=max(timeout, 9.0),
                    page=src_page,
                )
            elif stype == "biligame_wiki":
                if skip_wiki_for_oc or is_english_query or page > 0:
                    return src["id"], [], ""
                hits = _query_biligame_wiki(src, q_raw, kind, limit=6, timeout=timeout)
            elif stype == "bangumi":
                if skip_wiki_for_oc or is_english_query or page > 0:
                    return src["id"], [], ""
                _, stripped_q = auto_sprite.parse_acg_query(q_raw)
                hits = _query_bangumi(src, stripped_q or q_clean, limit=5, timeout=timeout)
            elif stype == "mediawiki":
                if skip_wiki_for_oc or is_english_query or page > 0:
                    return src["id"], [], ""
                _, stripped_q = auto_sprite.parse_acg_query(q_raw)
                hits = _query_mediawiki(src, stripped_q or q_clean, kind, limit=4, timeout=timeout)
            elif stype == "wallhaven":
                hits = _query_wallhaven(src, booru_tags, limit=8, timeout=timeout, page=page)
            elif stype == "gelbooru":
                if not has_specific_booru:
                    return src["id"], [], ""
                if src["id"] == "safebooru":
                    extra = ["transparent_background"] if kind == "sprite" else (["upper_body"] if kind == "avatar" else [])
                    raw_hits = auto_sprite.search_safebooru_images(
                        booru_tags[:4] + extra,
                        limit=9,
                        landscape_only=(kind == "scene"),
                        timeout=timeout,
                        for_sprite=(kind == "sprite"),
                        pid=booru_page,
                    )
                    if len(raw_hits) < 4 and extra:
                        more_hits = auto_sprite.search_safebooru_images(
                            booru_tags[:3],
                            limit=9,
                            landscape_only=(kind == "scene"),
                            timeout=timeout,
                            for_sprite=(kind == "sprite"),
                            pid=booru_page,
                        )
                        seen_u = {h["url"] for h in raw_hits}
                        for mh in more_hits:
                            if mh["url"] not in seen_u:
                                seen_u.add(mh["url"])
                                raw_hits.append(mh)
                    hits = [{
                        "url": h["url"],
                        "thumb_url": h["url"],
                        "source_id": src["id"],
                        "source_name": src["name"],
                        "title": h.get("tags") or q_raw,
                        "width": 0,
                        "height": 0,
                        "transparent": bool(h.get("transparent")),
                    } for h in raw_hits[:9]]
                else:
                    hits = _query_custom_json(src, " ".join(booru_tags[:3]), limit=8, timeout=timeout)
            elif stype == "moebooru":
                if not has_specific_booru:
                    return src["id"], [], ""
                hits = _query_moebooru(src, booru_tags, kind, limit=8, timeout=timeout, page=booru_page)
            else:
                hits = _query_custom_json(src, effective_zh_query or " ".join(booru_tags[:2]), limit=8, timeout=timeout)
            return src["id"], hits, ""
        except Exception as exc:
            return src["id"], [], str(exc)[:80]

    per_source: dict[str, list[dict[str, Any]]] = {}
    source_summary: list[dict[str, Any]] = []
    if active_sources:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(active_sources))) as pool:
            futs = [pool.submit(_run_one, s) for s in active_sources]
            for src, fut in zip(active_sources, futs):
                try:
                    sid, hits, err = fut.result()
                except Exception as exc:
                    sid, hits, err = src["id"], [], str(exc)[:80]
                per_source[sid] = hits
                source_summary.append({"id": sid, "name": src["name"], "count": len(hits), "error": err})

    # Priority-ordered round-robin merge so official wikis + Chinese search + booru all surface cleanly
    merged: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    # First take top 2 from highest-priority official wiki hit (e.g. PRTS Npc_doctor.png)
    for src in active_sources:
        if src["type"] in ("prts_mediawiki", "biligame_wiki", "bangumi"):
            for h in per_source.get(src["id"], [])[:2]:
                u = str(h.get("url") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    merged.append(h)
    # Then round-robin across all sources so every hit source is represented
    round_idx = 0
    while len(merged) < limit:
        added_any = False
        for src in active_sources:
            items = per_source.get(src["id"], [])
            if round_idx < len(items):
                u = str(items[round_idx].get("url") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    merged.append(items[round_idx])
                    added_any = True
                    if len(merged) >= limit:
                        break
        if not added_any:
            break
        round_idx += 1

    return {
        "ok": True,
        "kind": kind,
        "query": q_raw,
        "page": page,
        "effective_query": effective_zh_query,
        "search_mode_used": effective_mode,
        "is_oc": is_oc,
        "oc_visual_query": oc_visual_query,
        "effective_tags": booru_tags,
        "llm_tags": llm_tags,
        "candidates": merged,
        "sources": source_summary,
    }


def decode_data_url_image(data_url: str) -> tuple[bytes, str]:
    """Decode `data:image/...;base64,...` into raw bytes and verified raster image extension."""
    s = str(data_url or "").strip()
    m = re.match(r"^data:image/([a-zA-Z0-9+.\-]+);base64,(.+)$", s, re.S)
    if not m:
        raise ValueError("图片数据格式无效（需要 Base64 DataURL）")
    raw = base64.b64decode(m.group(2))
    if len(raw) < 64 or len(raw) > 10 * 1024 * 1024:
        raise ValueError("裁切后的图片体积超出限制")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif raw.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        ext = ".webp"
    elif raw.startswith((b"GIF87a", b"GIF89a")):
        ext = ".gif"
    else:
        raise ValueError("仅支持 PNG / JPEG / WebP / GIF 光栅图片")
    return raw, ext


def fetch_remote_image_for_proxy(url: str, timeout: float = 14.0, fallback_url: str = "") -> tuple[bytes, str]:
    """Safely download remote image bytes for same-origin Canvas cropping & fallback proxy (with LRU cache)."""
    cache_key = str(url or "").strip()
    with _PROXY_CACHE_LOCK:
        hit = _PROXY_IMG_CACHE.get(cache_key)
        if hit is not None:
            _PROXY_IMG_CACHE.move_to_end(cache_key)
            return hit
    raw, ext = _download_public_image(url, timeout=timeout, fallback_url=fallback_url)
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".avif": "image/avif",
    }
    res = (raw, mime_map.get(ext, "image/png"))
    with _PROXY_CACHE_LOCK:
        _PROXY_IMG_CACHE[cache_key] = res
        _PROXY_IMG_CACHE.move_to_end(cache_key)
        while len(_PROXY_IMG_CACHE) > _PROXY_CACHE_MAX:
            _PROXY_IMG_CACHE.popitem(last=False)
    return res


def apply_media_selection(
    store: TavernStore,
    *,
    kind: str,
    target_key: str = "",
    location: str = "",
    slot: str = "normal",
    image_url: str = "",
    fallback_url: str = "",
    image_b64: str = "",
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Save either a chosen remote candidate URL or a user-cropped Base64 image into avatar/sprite/scene."""
    from . import auto_sprite

    if image_b64:
        raw, ext = decode_data_url_image(image_b64)
    elif image_url:
        _validate_public_http_url(image_url)
        try:
            raw, ext = _download_public_image(image_url, timeout=timeout)
        except Exception:
            if fallback_url and fallback_url != image_url:
                _validate_public_http_url(fallback_url)
                raw, ext = _download_public_image(fallback_url, timeout=timeout)
            else:
                raise
    else:
        raise ValueError("请提供候选图片链接或裁剪后的图片数据")

    if kind == "scene":
        return auto_sprite.save_custom_scene_bg(store, location=location or target_key or "default_scene", raw=raw, fallback_ext=ext)
    if not target_key:
        raise ValueError("缺少目标角色键 target_key")
    if kind == "avatar":
        dest = auto_sprite._save_main_avatar_bytes(store.avatars_dir, target_key, raw, fallback_ext=ext)
        ver = dest.stat().st_mtime_ns // 1_000_000
        return {
            "ok": True,
            "kind": "avatar",
            "key": target_key,
            "avatar_url": f"/api/avatars/{dest.name}?v={ver}",
        }
    clean_slot = auto_sprite.match_emotion_slot(slot or "normal")
    auto_sprite._save_sprite_slot_bytes(store.avatars_dir, target_key, clean_slot, raw, fallback_ext=ext)
    info = auto_sprite.list_character_sprites(store.avatars_dir, target_key)
    return {"ok": True, "kind": "sprite", "slot": clean_slot, **info}
