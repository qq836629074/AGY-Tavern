"""AGY-Tavern Decentralized Creative Workshop Engine (100% pure Python stdlib).

Supports:
- Built-in official registry (`qq836629074/AGY-Tavern-Workshop`) with GitHub mirror acceleration
- User-subscribed custom community workshop URLs (`data/workshop_sources.json`)
- Pure-data security audit (blocks executable/script files, Zip-Slip, oversize packs, SHA-256 verify)
- One-click install & lossless update (never touches `data/sessions/` user saves)
- Creator one-click submission packager (`export_workshop_submission`) producing CI-ready
  `.agypack.zip` + `meta.json` ready for Pull Request submission
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .image_sources import DEFAULT_HEADERS, _open_public_url, _validate_public_http_url
from .pack import PACK_FORMAT, _detect_pack_avatar_ext, _safe_zip_member_name, import_world_pack
from .session import safe_id_path
from .updater import build_download_candidates, is_newer_version

if TYPE_CHECKING:
    from .session import TavernStore

OFFICIAL_WORKSHOP_REPO = "qq836629074/AGY-Tavern-Workshop"
OFFICIAL_WORKSHOP_INDEX_URL = (
    f"https://raw.githubusercontent.com/{OFFICIAL_WORKSHOP_REPO}/main/index.json"
)
OFFICIAL_WORKSHOP_SUBMIT_URL = (
    f"https://github.com/{OFFICIAL_WORKSHOP_REPO}/issues/new?template=submit_pack.yml"
)
OFFICIAL_WORKSHOP_GUIDE_URL = (
    f"https://github.com/{OFFICIAL_WORKSHOP_REPO}#-%E5%88%9B%E4%BD%9C%E8%80%85-2-%E6%AD%A5%E5%85%8D-fork-%E6%8A%95%E7%A8%BF"
)
MAX_COVER_IMAGE_BYTES = 3 * 1024 * 1024

WORKSHOP_CATEGORIES: tuple[dict[str, str], ...] = (
    {"id": "all", "label": "全部作品", "icon": "✨"},
    {"id": "scenario", "label": "导演剧本", "icon": "📜"},
    {"id": "character", "label": "精品角色卡", "icon": "🎭"},
    {"id": "lorebook", "label": "世界书", "icon": "📚"},
    {"id": "preset", "label": "文风预设", "icon": "✍️"},
    {"id": "theme", "label": "外观与快捷包", "icon": "🎨"},
)
VALID_CATEGORIES = frozenset(c["id"] for c in WORKSHOP_CATEGORIES if c["id"] != "all")

FORBIDDEN_PACK_EXTS = frozenset((
    ".js", ".mjs", ".cjs", ".ts", ".py", ".pyc", ".sh", ".bat", ".cmd",
    ".ps1", ".exe", ".dll", ".so", ".html", ".htm", ".svg", ".php",
    ".epub", ".docx", ".doc", ".mobi", ".azw3", ".pdf",
))
FORBIDDEN_TOP_FOLDERS = frozenset(("novels", "sessions"))
MAX_WORKSHOP_ZIP_BYTES = 25 * 1024 * 1024
SAFE_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,62}$")

DEFAULT_WORKSHOP_SOURCES: list[dict[str, Any]] = [
    {
        "id": "official_agy_workshop",
        "name": "AGY-Tavern 官方创意工坊",
        "url": OFFICIAL_WORKSHOP_INDEX_URL,
        "repo_url": f"https://github.com/{OFFICIAL_WORKSHOP_REPO}",
        "enabled": True,
        "builtin": True,
        "note": "官方审核的全年龄精选剧本、角色卡、世界书与文风预设",
    }
]

# Simple in-memory catalog cache: url -> (fetched_ts, parsed_dict)
_CATALOG_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 120.0
_COVER_CACHE_TTL_SEC = 86400.0
_COVER_CACHE_MAX_FILES = 200
_RAW_GITHUB_RE = re.compile(
    r"^https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$",
    re.IGNORECASE,
)


def _cover_cache_dir(store: TavernStore) -> Path:
    return store.data_dir / "workshop_cover_cache"


def _detect_cover_image_mime(raw: bytes) -> tuple[str, str] | None:
    """Detect real raster image format via magic bytes (rejects HTML error pages / SVG)."""
    if not raw or len(raw) < 12:
        return None
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    return None


def _build_cover_download_candidates(url: str) -> list[str]:
    """Build ordered mirror/CDN candidates for workshop cover images."""
    cands: list[str] = []
    m = _RAW_GITHUB_RE.match(url.strip())
    if m:
        owner, repo, ref, rel_path = m.groups()
        cands.append(f"https://cdn.jsdelivr.net/gh/{owner}/{repo}@{ref}/{rel_path}")
        cands.append(f"https://fastly.jsdelivr.net/gh/{owner}/{repo}@{ref}/{rel_path}")
    for c in build_download_candidates(url):
        if c not in cands:
            cands.append(c)
    return cands


def _try_local_workshop_cover(store: TavernStore, url: str) -> tuple[bytes, str] | None:
    """Dev/offline fallback: read cover from sibling AGY-Tavern-Workshop checkout when available."""
    prefix = f"https://raw.githubusercontent.com/{OFFICIAL_WORKSHOP_REPO}/main/"
    if not url.startswith(prefix):
        return None
    rel = urllib.parse.unquote(url[len(prefix):]).strip().lstrip("/")
    if not rel or ".." in Path(rel).parts or "\\" in rel:
        return None
    ws_root = (store.root.parent / "AGY-Tavern-Workshop").resolve()
    if not ws_root.is_dir():
        return None
    target = (ws_root / rel).resolve()
    if not target.is_relative_to(ws_root) or not target.is_file():
        return None
    try:
        raw = target.read_bytes()
    except Exception:
        return None
    if len(raw) > MAX_COVER_IMAGE_BYTES:
        return None
    detected = _detect_cover_image_mime(raw)
    if not detected:
        return None
    return raw, detected[1]


def _prune_cover_cache(cache_dir: Path) -> None:
    try:
        files = [p for p in cache_dir.iterdir() if p.is_file()]
        if len(files) <= _COVER_CACHE_MAX_FILES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for old in files[: len(files) - _COVER_CACHE_MAX_FILES]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def fetch_workshop_cover(
    store: TavernStore,
    cover_url: str,
    *,
    timeout: float = 8.0,
) -> tuple[bytes, str]:
    """Fetch a workshop cover image through GitHub CDN/mirror fallback with local disk cache."""
    safe_url = _validate_public_http_url(cover_url)
    cache_dir = _cover_cache_dir(store)
    key = hashlib.sha256(safe_url.encode("utf-8")).hexdigest()[:32]
    now = time.time()

    # 1) Fast local disk cache hit
    if cache_dir.is_dir():
        for ext, mime in ((".jpg", "image/jpeg"), (".png", "image/png"), (".webp", "image/webp"), (".gif", "image/gif")):
            cp = cache_dir / f"{key}{ext}"
            if cp.is_file():
                try:
                    if now - cp.stat().st_mtime < _COVER_CACHE_TTL_SEC:
                        cached_raw = cp.read_bytes()
                        detected = _detect_cover_image_mime(cached_raw)
                        if detected:
                            return cached_raw, detected[1]
                except Exception:
                    pass

    # 2) Mirror / CDN fallback with strict magic-byte validation
    candidates = _build_cover_download_candidates(safe_url)
    last_err: Exception | None = None
    for cand in candidates:
        try:
            headers = dict(DEFAULT_HEADERS)
            headers["Accept"] = "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8,*/*;q=0.1"
            req = urllib.request.Request(cand, headers=headers)
            with _open_public_url(req, timeout=timeout) as resp:
                raw = resp.read(MAX_COVER_IMAGE_BYTES + 1)
            if len(raw) > MAX_COVER_IMAGE_BYTES:
                raise ValueError("封面体积超过 3MB 安全上限")
            detected = _detect_cover_image_mime(raw)
            if not detected:
                raise ValueError("镜像返回的不是有效图片（可能为限流或错误页）")
            ext, mime = detected
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_dir / f"{key}{ext}.tmp"
                dst = cache_dir / f"{key}{ext}"
                tmp.write_bytes(raw)
                tmp.replace(dst)
                _prune_cover_cache(cache_dir)
            except Exception:
                pass
            return raw, mime
        except Exception as exc:
            last_err = exc
            continue

    # 3) Local dev checkout fallback
    local_hit = _try_local_workshop_cover(store, safe_url)
    if local_hit:
        return local_hit

    raise RuntimeError(f"封面拉取失败（所有加速节点均不可达）: {last_err}")


def _sources_path(store: TavernStore) -> Path:
    return store.data_dir / "workshop_sources.json"


def _installed_path(store: TavernStore) -> Path:
    return store.data_dir / "workshop_installed.json"


def load_workshop_sources(store: TavernStore) -> list[dict[str, Any]]:
    """Load built-in + user-subscribed workshop registry URLs."""
    builtins = {s["id"]: copy.deepcopy(s) for s in DEFAULT_WORKSHOP_SOURCES}
    p = _sources_path(store)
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

    merged: dict[str, dict[str, Any]] = {k: v for k, v in builtins.items()}
    for item in saved:
        if not isinstance(item, dict):
            continue
        sid = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(item.get("id") or "").strip())[:48]
        if not sid:
            continue
        if sid in builtins:
            cur = copy.deepcopy(builtins[sid])
            cur["enabled"] = bool(item.get("enabled", True))
            if item.get("url"):
                cur["url"] = str(item["url"]).strip()
            merged[sid] = cur
        else:
            u = str(item.get("url") or "").strip()
            if not u:
                continue
            merged[sid] = {
                "id": sid,
                "name": str(item.get("name") or sid).strip()[:64],
                "url": u,
                "repo_url": str(item.get("repo_url") or "").strip(),
                "enabled": bool(item.get("enabled", True)),
                "builtin": False,
                "note": str(item.get("note") or "社区自定义工坊源").strip()[:140],
            }
    return list(merged.values())


def save_workshop_sources(store: TavernStore, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Persist workshop registry sources cleanly."""
    clean: list[dict[str, Any]] = []
    seen: set[str] = set()
    builtin_ids = {s["id"] for s in DEFAULT_WORKSHOP_SOURCES}
    for raw in sources or []:
        if not isinstance(raw, dict):
            continue
        sid = re.sub(r"[^a-zA-Z0-9_\-]", "_", str(raw.get("id") or "").strip())[:48]
        if not sid:
            sid = f"ws_{int(time.time() * 1000) % 1000000}"
        if sid in seen:
            continue
        seen.add(sid)
        url = str(raw.get("url") or "").strip()
        if url:
            _validate_public_http_url(url)
        clean.append({
            "id": sid,
            "name": str(raw.get("name") or sid).strip()[:64],
            "url": url,
            "repo_url": str(raw.get("repo_url") or "").strip(),
            "enabled": bool(raw.get("enabled", True)),
            "builtin": sid in builtin_ids,
            "note": str(raw.get("note") or "").strip()[:140],
        })
    p = _sources_path(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"sources": clean}, ensure_ascii=False, indent=2), encoding="utf-8")
    return load_workshop_sources(store)


def load_installed_records(store: TavernStore) -> dict[str, dict[str, Any]]:
    p = _installed_path(store)
    if not p.is_file():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _save_installed_records(store: TavernStore, records: dict[str, dict[str, Any]]) -> None:
    p = _installed_path(store)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


def _fetch_bytes_with_mirrors(url: str, *, timeout: float = 12.0, max_bytes: int = MAX_WORKSHOP_ZIP_BYTES) -> tuple[bytes, str]:
    """Download public URL with GitHub mirror fallback & SSRF protection."""
    safe_url = _validate_public_http_url(url)
    candidates = build_download_candidates(safe_url)
    last_err: Exception | None = None
    for cand in candidates:
        try:
            req = urllib.request.Request(cand, headers=dict(DEFAULT_HEADERS))
            with _open_public_url(req, timeout=timeout) as resp:
                raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("远程文件体积超过安全上限 (25MB)")
            if not raw:
                raise ValueError("远程返回空内容")
            return raw, cand
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"下载失败（所有加速节点均不可达）: {last_err}")


def _fetch_registry_index(src: dict[str, Any], *, force_refresh: bool = False, timeout: float = 10.0) -> tuple[dict[str, Any], str]:
    url = str(src.get("url") or "").strip()
    if not url:
        raise ValueError("工坊源地址为空")
    now = time.monotonic()
    if not force_refresh and url in _CATALOG_CACHE:
        ts, cached = _CATALOG_CACHE[url]
        if now - ts < _CACHE_TTL_SEC:
            return cached, url
    raw, used_url = _fetch_bytes_with_mirrors(url, timeout=timeout, max_bytes=4 * 1024 * 1024)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("工坊索引 JSON 格式无效（缺少 items 数组）")
    _CATALOG_CACHE[url] = (now, data)
    return data, used_url


def _fallback_local_seed_items(store: TavernStore) -> list[dict[str, Any]]:
    """Optional dev/offline fallback: if sibling AGY-Tavern-Workshop/index.json exists locally."""
    sibling = store.root.parent / "AGY-Tavern-Workshop" / "index.json"
    if not sibling.is_file():
        return []
    try:
        data = json.loads(sibling.read_text(encoding="utf-8"))
        return list(data.get("items") or []) if isinstance(data, dict) else []
    except Exception:
        return []


def fetch_workshop_catalog(
    store: TavernStore,
    *,
    force_refresh: bool = False,
    category: str = "all",
    query: str = "",
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Fetch & merge all enabled workshop sources, annotate install/update status."""
    sources = load_workshop_sources(store)
    installed_map = load_installed_records(store)
    all_items: list[dict[str, Any]] = []
    source_status: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for src in sources:
        if not src.get("enabled", True):
            source_status.append({
                "id": src["id"],
                "name": src["name"],
                "ok": True,
                "disabled": True,
                "count": 0,
                "error": "",
            })
            continue
        try:
            idx_obj, used_url = _fetch_registry_index(src, force_refresh=force_refresh, timeout=timeout)
            raw_items = idx_obj.get("items") or []
            cnt = 0
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                pid = str(raw.get("id") or "").strip()
                dl_url = str(raw.get("download_url") or "").strip()
                if not pid or not dl_url:
                    continue
                key = f"{src['id']}::{pid}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                inst = installed_map.get(pid) or installed_map.get(key)
                inst_ver = str((inst or {}).get("version") or "")
                cur_ver = str(raw.get("version") or "1.0.0").strip()
                upd_avail = bool(inst and inst_ver and is_newer_version(cur_ver, inst_ver))
                all_items.append({
                    "id": pid,
                    "key": key,
                    "registry_id": src["id"],
                    "registry_name": src["name"],
                    "name": str(raw.get("name") or pid).strip(),
                    "category": str(raw.get("category") or "scenario").strip().lower(),
                    "author": str(raw.get("author") or "社区作者").strip(),
                    "author_url": str(raw.get("author_url") or "").strip(),
                    "version": cur_ver,
                    "min_app_version": str(raw.get("min_app_version") or "0.6.0").strip(),
                    "description": str(raw.get("description") or "").strip(),
                    "tags": [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:10],
                    "rating": str(raw.get("rating") or "safe").strip().lower(),
                    "featured": bool(raw.get("featured", False)),
                    "updated_at": str(raw.get("updated_at") or "").strip(),
                    "download_url": dl_url,
                    "filename": str(raw.get("filename") or f"{pid}.agypack.zip").strip(),
                    "size_bytes": int(raw.get("size_bytes") or 0),
                    "sha256": str(raw.get("sha256") or "").strip().lower(),
                    "cover_url": str(raw.get("cover_url") or "").strip(),
                    "counts": raw.get("counts") if isinstance(raw.get("counts"), dict) else {},
                    "changelog": str(raw.get("changelog") or "").strip(),
                    "installed": bool(inst),
                    "installed_version": inst_ver,
                    "update_available": upd_avail,
                })
                cnt += 1
            source_status.append({
                "id": src["id"],
                "name": src["name"],
                "ok": True,
                "disabled": False,
                "count": cnt,
                "used_url": used_url,
                "error": "",
            })
        except Exception as exc:
            # Offline/local-dev graceful fallback only when official repo isn't pushed yet
            local_items = _fallback_local_seed_items(store) if src["id"] == "official_agy_workshop" else []
            if local_items:
                cnt = 0
                for raw in local_items:
                    pid = str(raw.get("id") or "").strip()
                    if not pid:
                        continue
                    key = f"{src['id']}::{pid}"
                    inst = installed_map.get(pid) or installed_map.get(key)
                    inst_ver = str((inst or {}).get("version") or "")
                    cur_ver = str(raw.get("version") or "1.0.0").strip()
                    all_items.append({
                        **raw,
                        "key": key,
                        "registry_id": src["id"],
                        "registry_name": src["name"] + "（本地镜像预览）",
                        "installed": bool(inst),
                        "installed_version": inst_ver,
                        "update_available": bool(inst and inst_ver and is_newer_version(cur_ver, inst_ver)),
                    })
                    cnt += 1
                source_status.append({
                    "id": src["id"],
                    "name": src["name"],
                    "ok": True,
                    "disabled": False,
                    "count": cnt,
                    "error": f"远端暂不可达，已加载本地预览 ({str(exc)[:60]})",
                })
            else:
                source_status.append({
                    "id": src["id"],
                    "name": src["name"],
                    "ok": False,
                    "disabled": False,
                    "count": 0,
                    "error": str(exc)[:120],
                })

    cat_filter = str(category or "all").strip().lower()
    q_low = str(query or "").strip().lower()
    filtered: list[dict[str, Any]] = []
    for it in all_items:
        if cat_filter and cat_filter != "all" and it.get("category") != cat_filter:
            continue
        if q_low:
            hay = " ".join([
                str(it.get("name") or ""),
                str(it.get("author") or ""),
                str(it.get("description") or ""),
                " ".join(it.get("tags") or []),
            ]).lower()
            if q_low not in hay:
                continue
        filtered.append(it)

    filtered.sort(key=lambda x: (0 if x.get("featured") else 1, x.get("name", "")))
    return {
        "ok": True,
        "categories": list(WORKSHOP_CATEGORIES),
        "sources": sources,
        "source_status": source_status,
        "total_count": len(all_items),
        "items": filtered,
        "submit_url": OFFICIAL_WORKSHOP_SUBMIT_URL,
    }


def _audit_downloaded_pack_bytes(zip_bytes: bytes, expected_sha256: str = "") -> None:
    """Strict pure-data security audit before installing any workshop package."""
    if not zip_bytes or len(zip_bytes) > MAX_WORKSHOP_ZIP_BYTES:
        raise ValueError("工坊资源包体积异常（超出 25MB 限制）")
    if expected_sha256:
        actual = hashlib.sha256(zip_bytes).hexdigest().lower()
        if actual != expected_sha256.strip().lower():
            raise ValueError("资源包 SHA-256 校验不一致，已中止安装")
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            clean = _safe_zip_member_name(info.filename)
            top = clean.split("/", 1)[0].lower() if "/" in clean else ""
            if top in FORBIDDEN_TOP_FOLDERS:
                raise ValueError(f"安全拦截：工坊包禁止携带原著小说或私人存档目录 ({clean})")
            ext = Path(clean).suffix.lower()
            if ext in FORBIDDEN_PACK_EXTS:
                raise ValueError(f"安全拦截：工坊包禁止包含可执行脚本或原著电子书文件 ({clean})")


def install_workshop_item(
    store: TavernStore,
    *,
    pack_id: str,
    download_url: str,
    name: str = "",
    version: str = "1.0.0",
    registry_id: str = "official_agy_workshop",
    expected_sha256: str = "",
    conflict_policy: str = "overwrite",
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Download, security-audit, and install a workshop `.agypack.zip` cleanly."""
    pid = str(pack_id or "").strip()
    if not pid:
        raise ValueError("缺少 pack_id")
    if not SAFE_PACK_ID_RE.match(pid):
        raise ValueError("非法的 pack_id（仅允许小写字母、数字、下划线与连字符）")
    dl_url = str(download_url or "").strip()
    if not dl_url:
        raise ValueError("缺少 download_url")

    # Download via mirror fallback; fallback to sibling local pack if offline preview
    try:
        zip_bytes, used_url = _fetch_bytes_with_mirrors(dl_url, timeout=timeout)
    except Exception:
        packs_root = (store.root.parent / "AGY-Tavern-Workshop" / "packs").resolve()
        local_pack = (packs_root / pid / f"{pid}.agypack.zip").resolve()
        if local_pack.is_relative_to(packs_root) and local_pack.is_file():
            zip_bytes = local_pack.read_bytes()
            used_url = f"local://workshop-preview/{pid}"
        else:
            raise

    _audit_downloaded_pack_bytes(zip_bytes, expected_sha256=expected_sha256)
    report = import_world_pack(store, zip_bytes, conflict_policy=conflict_policy)

    records = load_installed_records(store)
    records[pid] = {
        "id": pid,
        "registry_id": registry_id,
        "name": name or report.get("name") or pid,
        "version": version or "1.0.0",
        "sha256": hashlib.sha256(zip_bytes).hexdigest(),
        "installed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "installed_assets": list(report.get("installed") or []) + list(report.get("overwritten") or []),
    }
    _save_installed_records(store, records)

    return {
        "ok": True,
        "pack_id": pid,
        "version": version,
        "used_url": used_url,
        "report": report,
    }


def _detect_cover_image_ext(raw: bytes) -> str:
    """Detect Workshop cover image extension (PNG/JPEG/WebP only) by magic bytes."""
    if not raw or len(raw) < 12:
        return ""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return ""


def export_workshop_submission(
    store: TavernStore,
    *,
    pack_id: str,
    name: str,
    category: str = "scenario",
    author: str = "",
    author_url: str = "",
    version: str = "1.0.0",
    description: str = "",
    tags: list[str] | None = None,
    scenario_ids: list[str] | None = None,
    character_ids: list[str] | None = None,
    lorebook_ids: list[str] | None = None,
    persona_ids: list[str] | None = None,
    preset_ids: list[str] | None = None,
    directive_ids: list[str] | None = None,
    include_directives: bool = False,
    cover_bytes: bytes | None = None,
    auto_cover_from_avatar: bool = True,
) -> tuple[str, bytes, dict[str, Any]]:
    """Build a CI-ready `.agypack.zip` + `meta.json` (+ optional `cover.*`) bundle for Workshop submission."""
    clean_pid = re.sub(r"[^a-z0-9_\-]", "_", str(pack_id or "").strip().lower()).strip("_-")[:60]
    if not clean_pid or not SAFE_PACK_ID_RE.match(clean_pid):
        raise ValueError("作品英文 ID 格式无效（需 2~62 位小写字母、数字、下划线或连字符，如 my_cool_story）")
    clean_name = str(name or "").strip()
    clean_desc = str(description or "").strip()
    if not clean_name or not clean_desc:
        raise ValueError("请填写作品名称与简介")
    cat = str(category or "scenario").strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "scenario"
    clean_author = str(author or "AGY Community").strip()[:48]
    clean_ver = str(version or "1.0.0").strip()[:24]
    clean_tags = [str(t).strip() for t in (tags or []) if str(t).strip()][:10]

    sc_ids = set(str(x).strip() for x in (scenario_ids or []) if str(x).strip())
    ch_ids = set(str(x).strip() for x in (character_ids or []) if str(x).strip())
    lb_ids = set(str(x).strip() for x in (lorebook_ids or []) if str(x).strip())
    pe_ids = set(str(x).strip() for x in (persona_ids or []) if str(x).strip())
    pr_ids = set(str(x).strip() for x in (preset_ids or []) if str(x).strip())
    dir_ids = {str(x).strip() for x in (directive_ids or []) if str(x).strip()}

    # Validate optional uploaded cover image up front
    resolved_cover_bytes: bytes | None = None
    resolved_cover_ext = ""
    if cover_bytes:
        if len(cover_bytes) > MAX_COVER_IMAGE_BYTES:
            raise ValueError("封面图片超过 3 MB 上限，请压缩后再上传")
        ext_cov = _detect_cover_image_ext(cover_bytes)
        if not ext_cov:
            raise ValueError("封面图片仅支持 PNG / JPG / WebP 格式")
        resolved_cover_bytes = cover_bytes
        resolved_cover_ext = ext_cov

    # Auto-pull scenario dependencies (lead/cast characters + linked lorebooks + custom persona) so exported scenarios work out of box
    all_scenarios: dict[str, dict[str, Any]] = {}
    for sid in list(sc_ids):
        try:
            sc = store.get_scenario(sid)
        except Exception:
            sc = None
        if not isinstance(sc, dict):
            continue
        all_scenarios[sid] = sc
        for ck in ("lead_character_id", "recommended_char"):
            if sc.get(ck):
                ch_ids.add(str(sc[ck]).strip())
        for cid_cast in sc.get("recommended_cast") or []:
            if cid_cast:
                ch_ids.add(str(cid_cast).strip())
        for lk in ("lorebook_ids", "recommended_lorebooks"):
            for lid in sc.get(lk) or []:
                if lid:
                    lb_ids.add(str(lid).strip())
        rec_pe = str(sc.get("recommended_persona") or "").strip()
        if rec_pe and rec_pe != "default_user":
            pe_ids.add(rec_pe)

    if not (sc_ids or ch_ids or lb_ids or pe_ids or pr_ids or dir_ids or include_directives):
        raise ValueError("请至少勾选一项要打包的内容（剧本 / 角色卡 / 世界书 / 人设 / 预设 / 规则）")

    now_day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pack_manifest = {
        "format": PACK_FORMAT,
        "version": 1,
        "id": clean_pid,
        "name": clean_name,
        "category": cat,
        "author": clean_author,
        "pack_version": clean_ver,
        "description": clean_desc,
        "tags": clean_tags,
        "exported_at": now_day,
    }

    inner_buf = io.BytesIO()
    counts: dict[str, int] = {}
    with zipfile.ZipFile(inner_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(pack_manifest, ensure_ascii=False, indent=2))

        for sid in sorted(sc_ids):
            sc = all_scenarios.get(sid)
            if sc:
                sc_clean = copy.deepcopy(sc)
                # Strip local novel IDs & any cached source text; emit lightweight BYOB book_binding metadata only
                src_nid = str(
                    sc_clean.pop("source_novel_id", "") or sc_clean.pop("source_novel", "") or ""
                ).strip()
                sc_clean.pop("source_novel", None)
                sc_clean.pop("cached_raw_chapters", None)
                if src_nid or sc_clean.get("direct_read_mode"):
                    rec_title = ""
                    if src_nid:
                        nm = store.data_dir / "novels" / src_nid / "manifest.json"
                        if nm.is_file():
                            try:
                                rec_title = str(json.loads(nm.read_text(encoding="utf-8")).get("title") or "").strip()
                            except Exception:
                                rec_title = ""
                    existing_bb = sc_clean.get("book_binding") if isinstance(sc_clean.get("book_binding"), dict) else {}
                    sc_clean["book_binding"] = {
                        "recommended_book_title": rec_title or str(existing_bb.get("recommended_book_title") or sc_clean.get("name") or "").strip(),
                        "direct_read_supported": True,
                        "note": "仅含蒸馏骨架，不含原著正文；玩家可在本地小说工坊导入自有原著并一键挂载。",
                    }
                zf.writestr(f"scenarios/{sid}.json", json.dumps(sc_clean, ensure_ascii=False, indent=2))
                counts["scenarios"] = counts.get("scenarios", 0) + 1

        for cid in sorted(ch_ids):
            cp = safe_id_path(store.chars_dir, cid, ".json")
            if cp.is_file():
                zf.writestr(f"characters/{cid}.json", cp.read_bytes())
                counts["characters"] = counts.get("characters", 0) + 1
                for ext in (".png", ".webp", ".jpg", ".jpeg", ".gif"):
                    av = safe_id_path(store.avatars_dir, cid, ext)
                    if av.is_file():
                        raw_av = av.read_bytes()
                        if _detect_pack_avatar_ext(raw_av):
                            zf.writestr(f"avatars/{cid}{ext}", raw_av)
                            counts["avatars"] = counts.get("avatars", 0) + 1
                            if (
                                auto_cover_from_avatar
                                and not resolved_cover_bytes
                                and len(raw_av) <= MAX_COVER_IMAGE_BYTES
                            ):
                                cov_ext = _detect_cover_image_ext(raw_av)
                                if cov_ext:
                                    resolved_cover_bytes = raw_av
                                    resolved_cover_ext = cov_ext
                        break

        for lid in sorted(lb_ids):
            lp = safe_id_path(store.lore_dir, lid, ".json")
            if lp.is_file():
                zf.writestr(f"lorebooks/{lid}.json", lp.read_bytes())
                counts["lorebooks"] = counts.get("lorebooks", 0) + 1

        for pe_id in sorted(pe_ids):
            pep = safe_id_path(store.personas_dir, pe_id, ".json")
            if pep.is_file():
                zf.writestr(f"personas/{pe_id}.json", pep.read_bytes())
                counts["personas"] = counts.get("personas", 0) + 1

        for pid_item in sorted(pr_ids):
            pp = safe_id_path(store.presets_dir, pid_item, ".json")
            if pp.is_file():
                zf.writestr(f"presets/{pid_item}.json", pp.read_bytes())
                counts["presets"] = counts.get("presets", 0) + 1

        if dir_ids or include_directives:
            all_dirs = store.list_directives()
            if dir_ids:
                selected_dirs = [d for d in all_dirs if str(d.get("id") or "") in dir_ids]
            else:
                selected_dirs = all_dirs
            if selected_dirs:
                zf.writestr("directives/directives.json", json.dumps(selected_dirs, ensure_ascii=False, indent=2))
                counts["directives"] = len(selected_dirs)

    inner_bytes = inner_buf.getvalue()
    meta_obj = {
        "name": clean_name,
        "category": cat,
        "author": clean_author,
        "author_url": str(author_url or "").strip(),
        "version": clean_ver,
        "min_app_version": "0.6.0",
        "featured": False,
        "rating": "safe",
        "tags": clean_tags,
        "description": clean_desc,
        "changelog": f"v{clean_ver} 投稿发布",
        "updated_at": now_day,
    }

    # Wrap into a ready-to-submit archive containing `packs/<id>/<id>.agypack.zip` + `meta.json` (+ optional cover)
    outer_buf = io.BytesIO()
    with zipfile.ZipFile(outer_buf, "w", compression=zipfile.ZIP_DEFLATED) as ozf:
        ozf.writestr(f"packs/{clean_pid}/{clean_pid}.agypack.zip", inner_bytes)
        ozf.writestr(f"packs/{clean_pid}/meta.json", json.dumps(meta_obj, ensure_ascii=False, indent=2) + "\n")
        if resolved_cover_bytes and resolved_cover_ext:
            ozf.writestr(f"packs/{clean_pid}/cover{resolved_cover_ext}", resolved_cover_bytes)
        ozf.writestr(
            "投稿说明.txt",
            (
                f"AGY-Tavern 创意工坊投稿包：{clean_name} ({clean_pid})\n\n"
                "【推荐方式：免 Fork 一键拖拽投稿（10 秒搞定）】\n"
                f"1. 打开投稿页：{OFFICIAL_WORKSHOP_SUBMIT_URL}\n"
                f"2. 把本压缩包（{clean_pid}_workshop_submit.zip）直接拖进表单输入框并提交 Issue；\n"
                "3. 维护者审核并贴上 approved 标签后，机器人会自动安检并全网上架！\n\n"
                "【进阶方式：GitHub Pull Request】\n"
                f"也可将压缩包内的 packs/{clean_pid}/ 目录提交 PR 到 https://github.com/{OFFICIAL_WORKSHOP_REPO}\n\n"
                f"提示：packs/{clean_pid}/{clean_pid}.agypack.zip 也可以直接拖进酒馆离线分享给好友。\n"
            ),
        )

    filename = f"{clean_pid}_workshop_submit.zip"
    return filename, outer_buf.getvalue(), {
        "pack_id": clean_pid,
        "meta": meta_obj,
        "counts": counts,
        "has_cover": bool(resolved_cover_bytes and resolved_cover_ext),
        "submit_url": OFFICIAL_WORKSHOP_SUBMIT_URL,
    }


def bind_local_novel_to_scenario(
    store: TavernStore,
    *,
    scenario_id: str,
    novel_id: str = "",
) -> dict[str, Any]:
    """BYOB: Bind (or unbind) a user's local novel in `data/novels/` to an imported scenario."""
    sid = str(scenario_id or "").strip()
    if not sid:
        raise ValueError("缺少 scenario_id")
    sc_path = safe_id_path(store.scenarios_dir, sid, ".json")
    if not sc_path.is_file():
        raise FileNotFoundError(f"未找到剧本：{sid}")
    sc = json.loads(sc_path.read_text(encoding="utf-8"))
    if not isinstance(sc, dict):
        raise ValueError("剧本数据格式异常")

    nid = str(novel_id or "").strip()
    bound_title = ""
    if nid:
        novel_dir = safe_id_path(store.data_dir / "novels", nid, "")
        manifest_path = novel_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"本地小说库中未找到该书：{nid}，请先在「📚 小说工坊」导入本地原著")
        try:
            bound_title = str(json.loads(manifest_path.read_text(encoding="utf-8")).get("title") or nid).strip()
        except Exception:
            bound_title = nid
        sc["source_novel_id"] = nid
        sc["source_novel"] = nid
        sc["direct_read_mode"] = True
        bb = sc.get("book_binding") if isinstance(sc.get("book_binding"), dict) else {}
        if not bb.get("recommended_book_title"):
            bb["recommended_book_title"] = bound_title
        bb["direct_read_supported"] = True
        sc["book_binding"] = bb
    else:
        sc.pop("source_novel_id", None)
        sc.pop("source_novel", None)

    sc_path.write_text(json.dumps(sc, ensure_ascii=False, indent=2), encoding="utf-8")
    from .chapter_grounding import parse_act_chapter_range
    acts_list = sc.get("acts") if isinstance(sc.get("acts"), list) else []
    mapped_acts = sum(1 for a in acts_list if parse_act_chapter_range(a) is not None)
    return {
        "ok": True,
        "scenario_id": sid,
        "source_novel_id": nid,
        "source_novel": nid,
        "bound_title": bound_title,
        "direct_read_mode": bool(sc.get("direct_read_mode")),
        "mapped_acts_count": mapped_acts,
        "total_acts_count": len(acts_list),
    }
