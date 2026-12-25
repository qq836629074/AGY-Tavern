"""GitHub release checker & mirror-accelerated lossless hot updater (pure Python stdlib)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import concurrent.futures
from pathlib import Path
from typing import Any, Callable, Sequence
from datetime import datetime

from .win_subproc import hidden_subprocess_kwargs

APP_VERSION = "0.8.2"
GITHUB_REPO = "qq836629074/AGY-Tavern"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
MAX_UPDATE_ZIP_BYTES = 80 * 1024 * 1024
MAX_UPDATE_EXTRACT_BYTES = 200 * 1024 * 1024

ALLOWED_UPDATE_URL_PREFIXES: tuple[str, ...] = (
    f"https://github.com/{GITHUB_REPO}/",
    f"https://api.github.com/repos/{GITHUB_REPO}/",
    f"https://codeload.github.com/{GITHUB_REPO}/",
    "https://objects.githubusercontent.com/",
    "https://release-assets.githubusercontent.com/",
)

# Ordered mirror prefixes tried before direct GitHub download ("" = direct).
DEFAULT_MIRROR_PREFIXES: tuple[str, ...] = (
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
    "https://gh.llkk.cc/",
    "",
)

# Paths that must NEVER be overwritten or deleted during hot update.
PROTECTED_EXACT_FILES: frozenset[str] = frozenset(
    {
        "data/api_config.json",
        "data/config.json",
        "data/directives.json",
        "data/image_api_config.json",
        "data/image_sources.json",
        "data/voice_pack.json",
        "data/ext_engines.json",
        "data/agy_cli_config.json",
        "data/agy_cli_cache.json",
        "data/reader_progress.json",
        "data/reader_bookshelf_meta.json",
        "data/webdav_config.json",
        "data/deleted_builtins.json",
        "data/codex_templates.json",
        "data/asset_groups.json",
        "data/workshop_catalog_cache.json",
        "data/workshop_sources.json",
        "data/workshop_installed.json",
        ".env",
    }
)

PROTECTED_DIR_PREFIXES: tuple[str, ...] = (
    "data/sessions/",
    "data/avatars/",
    "data/backgrounds/",
    "data/novels/",
    "data/reader/",
    "data/reader_covers/",
    "data/workshop_cover_cache/",
    "data/agy_cli_sandbox/",
    "data/.history/",
    "data/sfx/",
    "data/cg/",
    "data/voice_cache_ext/",
    "data/update_backups/",
    "runtime/",
    ".git/",
    "__pycache__/",
    ".venv/",
    "venv/",
)

# User-editable asset folders: never overwrite existing files on disk.
PRESERVE_EXISTING_PREFIXES: tuple[str, ...] = (
    "data/characters/",
    "data/lorebooks/",
    "data/personas/",
    "data/presets/",
    "data/scenarios/",
)

UPDATE_BACKUPS_DIR_REL = "data/update_backups"
MAX_UPDATE_BACKUPS = 3
BACKUP_META_FILENAME = ".backup_meta.json"
DELETED_BUILTINS_REL = "data/deleted_builtins.json"

_ANDROID_BUILTINS_RESTORER: Callable[[Path], list[str]] | None = None


def register_android_builtins_restorer(fn: Callable[[Path], list[str]] | None) -> None:
    """Register native Android asset restorer for deleted/missing default builtins."""
    global _ANDROID_BUILTINS_RESTORER
    _ANDROID_BUILTINS_RESTORER = fn


def _is_preserve_existing_rel(rel_posix: str) -> bool:
    norm = _normalize_rel_posix(rel_posix)
    return any(norm.startswith(prefix) for prefix in PRESERVE_EXISTING_PREFIXES)


def _is_safe_backup_id(backup_id: str) -> bool:
    bid = str(backup_id or "").strip()
    if not bid or bid in (".", ".."):
        return False
    if "/" in bid or "\\" in bid or ".." in bid or "\x00" in bid:
        return False
    return True


def _resolve_backups_root(root: Path) -> Path:
    return (Path(root).resolve() / UPDATE_BACKUPS_DIR_REL).resolve()


def _resolve_safe_backup_dir(root: Path, backup_id: str) -> Path:
    if not _is_safe_backup_id(backup_id):
        raise ValueError("无效的备份 ID")
    broot = _resolve_backups_root(root)
    candidate = (broot / backup_id.strip()).resolve()
    if candidate == broot or broot not in candidate.parents:
        raise ValueError("备份路径越界")
    return candidate


def load_deleted_builtins(root: Path) -> set[str]:
    """Load user-deleted built-in asset relative paths from data/deleted_builtins.json."""
    path = Path(root).resolve() / DELETED_BUILTINS_REL
    if not path.is_file():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return set()
    items: list[Any] = []
    if isinstance(raw, dict):
        cand = raw.get("paths")
        if isinstance(cand, list):
            items = cand
    elif isinstance(raw, list):
        items = raw
    result: set[str] = set()
    for item in items:
        norm = _normalize_rel_posix(str(item or ""))
        if norm and _is_preserve_existing_rel(norm) and ".." not in Path(norm).parts:
            result.add(norm)
    return result


def save_deleted_builtins(root: Path, paths: Sequence[str] | set[str]) -> list[str]:
    """Atomically persist deduplicated deleted built-in asset paths."""
    cleaned = sorted(
        {
            _normalize_rel_posix(str(p or ""))
            for p in (paths or ())
            if str(p or "").strip()
            and _is_preserve_existing_rel(_normalize_rel_posix(str(p or "")))
            and ".." not in Path(_normalize_rel_posix(str(p or ""))).parts
        }
    )
    path = Path(root).resolve() / DELETED_BUILTINS_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    payload = {"version": 1, "paths": cleaned}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return cleaned


def record_deleted_builtin(root: Path, rel_posix: str) -> list[str]:
    """Record a deleted built-in asset path so updates/unpacking never resurrect it."""
    norm = _normalize_rel_posix(rel_posix)
    if not norm or not _is_preserve_existing_rel(norm):
        return sorted(load_deleted_builtins(root))
    cur = load_deleted_builtins(root)
    if norm in cur:
        return sorted(cur)
    cur.add(norm)
    return save_deleted_builtins(root, cur)


def unrecord_deleted_builtin(root: Path, rel_posix: str) -> list[str]:
    """Remove a path from deleted_builtins.json when user recreates or imports it."""
    norm = _normalize_rel_posix(rel_posix)
    cur = load_deleted_builtins(root)
    if not norm or norm not in cur:
        return sorted(cur)
    cur.discard(norm)
    return save_deleted_builtins(root, cur)


def restore_default_builtins(
    root: Path,
    *,
    fetch_remote: bool = False,
    timeout: float = 45.0,
    mirrors: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Clear deleted built-in tombstones and restore missing default assets without overwriting existing files."""
    root = Path(root).resolve()
    deleted_paths = sorted(load_deleted_builtins(root))
    save_deleted_builtins(root, [])
    restored: list[str] = []
    source = "none"

    if _ANDROID_BUILTINS_RESTORER is not None:
        source = "android_assets"
        try:
            got = _ANDROID_BUILTINS_RESTORER(root) or []
            for rel in got:
                norm = _normalize_rel_posix(str(rel or ""))
                if norm and _is_preserve_existing_rel(norm):
                    restored.append(norm)
        except Exception as exc:
            return {"ok": False, "error": f"恢复安卓内置资产失败: {exc}", "cleared_count": len(deleted_paths)}
    elif (root / ".git").exists():
        source = "git_head"
        candidates: set[str] = set(deleted_paths)
        try:
            proc = subprocess.run(
                ["git", "ls-tree", "-r", "--name-only", "HEAD", "--", *PRESERVE_EXISTING_PREFIXES],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
                **hidden_subprocess_kwargs(),
            )
            if proc.returncode == 0:
                for line in (proc.stdout or "").splitlines():
                    norm = _normalize_rel_posix(line.strip())
                    if norm and _is_preserve_existing_rel(norm):
                        candidates.add(norm)
        except Exception:
            pass
        for rel in sorted(candidates):
            dst = (root / rel).resolve()
            if root not in dst.parents or dst.exists():
                continue
            try:
                show = subprocess.run(
                    ["git", "show", f"HEAD:{rel}"],
                    cwd=str(root),
                    capture_output=True,
                    timeout=15,
                    check=False,
                    **hidden_subprocess_kwargs(),
                )
                if show.returncode == 0 and show.stdout:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_name(f".{dst.name}.rst_tmp")
                    tmp.write_bytes(show.stdout)
                    os.replace(tmp, dst)
                    restored.append(rel)
            except Exception:
                continue
    elif fetch_remote:
        source = "remote_release"
        info = check_for_updates(timeout=8.0)
        if not info.get("ok"):
            return {
                "ok": False,
                "cleared_count": len(deleted_paths),
                "error": info.get("error") or "无法连接 GitHub 获取默认预设",
            }
        dl_url = str(info.get("download_url") or "").strip()
        if not dl_url:
            return {
                "ok": False,
                "cleared_count": len(deleted_paths),
                "error": "最新 Release 未包含可下载的 .zip 资产",
            }
        dl_url = validate_update_download_url(dl_url)
        with tempfile.TemporaryDirectory(prefix="agy_tavern_rst_") as td:
            tmp_dir = Path(td)
            zip_path = tmp_dir / "release.zip"
            download_release_zip(dl_url, zip_path, timeout=timeout, mirrors=mirrors)
            extract_root = _safe_extract_zip(zip_path, tmp_dir / "extracted")
            for src in sorted(extract_root.rglob("*")):
                if not src.is_file():
                    continue
                rel = _normalize_rel_posix(src.relative_to(extract_root).as_posix())
                if not _is_preserve_existing_rel(rel):
                    continue
                dst = (root / rel).resolve()
                if root not in dst.parents or dst.exists():
                    continue
                _atomic_copy_file(src, dst)
                restored.append(rel)

    missing_after = [
        rel for rel in deleted_paths if not (root / rel).exists()
    ]
    needs_remote_fetch = bool(missing_after) and source == "none"
    if restored:
        msg = f"已清空删除记录（{len(deleted_paths)} 条），并恢复 {len(restored)} 个缺失的默认内置资产（未覆盖任何现有文件）。"
    elif needs_remote_fetch:
        msg = f"已清空 {len(deleted_paths)} 条删除记录。当前为便携版，如需补齐缺失文件可允许从官方 Release 拉取。"
    else:
        msg = f"已清空 {len(deleted_paths)} 条删除记录，当前没有需要补齐的缺失内置资产。"
    return {
        "ok": True,
        "source": source,
        "cleared_count": len(deleted_paths),
        "restored_count": len(restored),
        "restored_files": restored,
        "needs_remote_fetch": needs_remote_fetch,
        "message": msg,
    }


def parse_semver(version_text: str) -> tuple[int, ...]:
    """Parse version strings like 'v0.4.0', '0.4.1-beta.1' into comparable int tuples."""
    cleaned = str(version_text or "").strip()
    if cleaned.lower().startswith("v"):
        cleaned = cleaned[1:]
    core = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    nums = [int(part) for part in re.findall(r"\d+", core)]
    return tuple(nums) if nums else (0, 0, 0)


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Return True when `latest` is strictly newer than `current`."""
    a = parse_semver(latest)
    b = parse_semver(current)
    max_len = max(len(a), len(b))
    a_pad = a + (0,) * (max_len - len(a))
    b_pad = b + (0,) * (max_len - len(b))
    return a_pad > b_pad


def _http_headers(accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {
        "User-Agent": f"AGY-Tavern/{APP_VERSION}",
        "Accept": accept,
    }


def is_android_runtime() -> bool:
    """Detect whether Python is running inside Android (Chaquopy / Termux / AGY APK)."""
    if os.environ.get("ANDROID_ROOT") or os.environ.get("ANDROID_ARGUMENT") or os.environ.get("CHAQUOPY_APP"):
        return True
    try:
        import sys as _sys

        return hasattr(_sys, "getandroidapilevel") or ("android" in str(_sys.platform).lower())
    except Exception:
        return False


def _pick_release_apk_asset(release: dict[str, Any]) -> tuple[str, str, int]:
    """Select the best .apk asset URL from a GitHub Release payload."""
    assets = release.get("assets") or []
    apk_assets: list[dict[str, Any]] = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name.lower().endswith(".apk") and url:
            apk_assets.append(item)
    if not apk_assets:
        return ("", "", 0)
    apk_assets.sort(
        key=lambda a: (
            0 if "agy-tavern" in str(a.get("name", "")).lower() else 1,
            0 if "android" in str(a.get("name", "")).lower() else 1,
            len(str(a.get("name", ""))),
        )
    )
    chosen = apk_assets[0]
    return (
        str(chosen.get("name") or "AGY-Tavern.apk"),
        str(chosen.get("browser_download_url") or ""),
        int(chosen.get("size") or 0),
    )


def _pick_release_zip_asset(release: dict[str, Any]) -> tuple[str, str, int]:
    """Select the best .zip asset URL from a GitHub Release payload."""
    assets = release.get("assets") or []
    zip_assets: list[dict[str, Any]] = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name.lower().endswith(".zip") and url:
            zip_assets.append(item)

    if zip_assets:
        # Prefer portable Windows release zip with AGY-Tavern in name
        zip_assets.sort(
            key=lambda a: (
                0 if "agy-tavern" in str(a.get("name", "")).lower() else 1,
                0 if "windows" in str(a.get("name", "")).lower() else 1,
                len(str(a.get("name", ""))),
            )
        )
        chosen = zip_assets[0]
        return (
            str(chosen.get("name") or "release.zip"),
            str(chosen.get("browser_download_url") or ""),
            int(chosen.get("size") or 0),
        )

    zipball = str(release.get("zipball_url") or "")
    tag = str(release.get("tag_name") or "latest")
    return (f"AGY-Tavern-{tag}.zip", zipball, 0)


def check_for_updates(
    timeout: float = 8.0,
    current_version: str = APP_VERSION,
    api_url: str = LATEST_RELEASE_API,
) -> dict[str, Any]:
    """Query GitHub latest release API and compare semantic versions."""
    req = urllib.request.Request(api_url, headers=_http_headers())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        payload = json.loads(raw)
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "current_version": current_version,
            "has_update": False,
            "error": f"GitHub API HTTP {exc.code}: {exc.reason}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "current_version": current_version,
            "has_update": False,
            "error": f"检查更新失败（网络超时或无法访问 GitHub）: {exc}",
        }

    tag_name = str(payload.get("tag_name") or "").strip()
    latest_version = tag_name.lstrip("vV") if tag_name else current_version
    asset_name, download_url, asset_size = _pick_release_zip_asset(payload)
    apk_name, apk_url, apk_size = _pick_release_apk_asset(payload)
    apk_candidates = build_download_candidates(apk_url) if apk_url else []
    apk_best = ""
    apk_best_label = ""
    if apk_candidates and is_newer_version(str(payload.get("tag_name") or ""), current_version):
        apk_best = pick_fastest_url(apk_candidates) or apk_url or ""
        apk_best_label = "GitHub 直链" if apk_best == apk_url else "镜像加速"
    elif apk_url:
        apk_best, apk_best_label = apk_url, "GitHub 直链"
    has_update = bool(tag_name) and is_newer_version(latest_version, current_version)
    return {
        "ok": True,
        "is_android": is_android_runtime(),
        "current_version": current_version,
        "latest_version": latest_version,
        "tag_name": tag_name or f"v{current_version}",
        "has_update": has_update,
        "release_name": str(payload.get("name") or tag_name or ""),
        "release_notes": str(payload.get("body") or ""),
        "release_url": str(
            payload.get("html_url")
            or f"https://github.com/{GITHUB_REPO}/releases"
        ),
        "published_at": str(payload.get("published_at") or ""),
        "asset_name": asset_name,
        "download_url": download_url,
        "asset_size": asset_size,
        "apk_asset_name": apk_name,
        "apk_download_url": apk_url,
        "apk_asset_size": apk_size,
        "apk_mirror_urls": apk_candidates,
        "apk_best_url": apk_best,
        "apk_best_label": apk_best_label,
    }


_COMMON_GH_MIRROR_PREFIXES: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://ghproxy.com/",
    "https://mirror.ghproxy.com/",
    "https://ghp.ci/",
    "https://gh.ddlc.top/",
    "https://github.moeyy.xyz/",
)
_BLOCKED_PROBE_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/plain",
    }
)
_HTML_SNIFF_PREFIXES: tuple[bytes, ...] = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<script",
    b"<body",
)
_NESTED_GH_URL_RE = re.compile(
    r"^https?://[^/]+/(https://(?:[\w.-]+\.)?(?:github\.com|githubusercontent\.com)/.+)$",
    re.IGNORECASE,
)


def _strip_mirror_prefixes(url: str, extra_prefixes: Sequence[str] = ()) -> str:
    """Strip any known/nested GitHub mirror prefixes so mirror URLs never stack twice."""
    cur = str(url or "").strip()
    if not cur:
        return ""
    known = [
        f"{str(p).strip().rstrip('/')}/"
        for p in (*DEFAULT_MIRROR_PREFIXES, *_COMMON_GH_MIRROR_PREFIXES, *extra_prefixes)
        if str(p or "").strip()
    ]
    for _ in range(5):
        changed = False
        for pref in known:
            if cur.lower().startswith(pref.lower()):
                cur = cur[len(pref) :].lstrip("/")
                changed = True
                break
        if changed:
            continue
        m = _NESTED_GH_URL_RE.match(cur)
        if m:
            cur = m.group(1)
            continue
        break
    return cur


def _is_valid_probe_payload(resp: Any, status_code: int) -> bool:
    """Reject fake-200/206 HTML/text error pages returned by hijacked/failing mirrors."""
    if status_code in (301, 302, 303, 307, 308):
        return True
    if status_code not in (200, 206):
        return False
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        raw_ct = headers.get("Content-Type") or headers.get("content-type") or ""
        ctype = str(raw_ct).split(";", 1)[0].strip().lower()
        if ctype in _BLOCKED_PROBE_CONTENT_TYPES:
            return False
    if hasattr(resp, "read"):
        try:
            head = resp.read(512) or b""
        except Exception:
            head = b""
        if isinstance(head, (bytes, bytearray)) and head:
            head_low = bytes(head).lstrip(b"\xef\xbb\xbf\r\n\t ").lower()
            if head_low.startswith(_HTML_SNIFF_PREFIXES):
                return False
    return True


def _probe_url(url: str, timeout: float = 2.0) -> bool:
    """Lightweight reachability probe: Range 0-511 GET, rejecting fake-200 HTML error pages."""
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": f"AGY-Tavern/{APP_VERSION}", "Range": "bytes=0-511"}
        )
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None)
            if status is None and hasattr(resp, "getcode"):
                status = resp.getcode()
            return _is_valid_probe_payload(resp, int(status or 0))
    except urllib.error.HTTPError as exc:
        try:
            code = int(getattr(exc, "code", 0) or 0)
            if code in (301, 302, 303, 307, 308):
                return True
            if code == 206:
                return _is_valid_probe_payload(exc, code)
            return False
        finally:
            try:
                exc.close()
            except Exception:
                pass
    except Exception:
        return False


def pick_fastest_url(candidates: Sequence[str], timeout: float = 2.0) -> str:
    """Race candidate URLs concurrently; return the first reachable one, else ''."""
    urls = [u for u in candidates if u]
    if not urls:
        return ""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(urls)))
    try:
        futs = {pool.submit(_probe_url, u, timeout): u for u in urls}
        for fut in concurrent.futures.as_completed(futs, timeout=timeout + 1.0):
            try:
                if fut.result():
                    return futs[fut]
            except Exception:
                continue
    except Exception:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return ""


def build_download_candidates(
    download_url: str,
    mirrors: Sequence[str] | None = None,
) -> list[str]:
    """Build mirror-first fallback URL queue for GitHub release downloads."""
    raw_url = str(download_url or "").strip()
    if not raw_url:
        return []
    prefixes = tuple(DEFAULT_MIRROR_PREFIXES if mirrors is None else mirrors)
    url = _strip_mirror_prefixes(raw_url, extra_prefixes=prefixes) or raw_url
    is_github = (
        "github.com/" in url.lower()
        or "githubusercontent.com/" in url.lower()
    )
    candidates: list[str] = []
    if is_github:
        for prefix in prefixes:
            p = str(prefix or "").strip()
            candidate = f"{p.rstrip('/')}/{url}" if p else url
            if candidate not in candidates:
                candidates.append(candidate)
    if url not in candidates:
        candidates.append(url)
    return candidates


def validate_update_download_url(url: str) -> str:
    """Strictly restrict hot-update downloads to official AGY-Tavern HTTPS GitHub URLs (or built-in mirrors)."""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("缺少可用的 Release 下载地址")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError("热更新下载地址必须使用 HTTPS 官方地址")

    # Strip known built-in mirror prefix if caller passed a mirrored official URL
    inner = raw
    for prefix in DEFAULT_MIRROR_PREFIXES:
        p = str(prefix or "").strip()
        if p and inner.startswith(p):
            inner = inner[len(p):]
            break

    inner_parsed = urllib.parse.urlparse(inner)
    if inner_parsed.scheme.lower() != "https" or not inner_parsed.netloc:
        raise ValueError("热更新下载地址必须指向官方 HTTPS 仓库")

    if any(inner.startswith(allowed) for allowed in ALLOWED_UPDATE_URL_PREFIXES):
        return raw
    raise ValueError(f"拒绝从非官方来源下载热更新包（仅允许 {GITHUB_REPO} 官方发布源）")


def _normalize_rel_posix(rel_posix: str) -> str:
    """Safely normalize relative POSIX paths without stripping leading dots from `.env` or `.git/`."""
    norm = str(rel_posix or "").replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def download_release_zip(
    download_url: str,
    dest_zip: Path,
    timeout: float = 45.0,
    mirrors: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Download release zip via mirror fallback queue and verify ZIP integrity & size cap."""
    safe_url = validate_update_download_url(download_url)
    candidates = build_download_candidates(safe_url, mirrors=mirrors)
    if not candidates:
        raise ValueError("缺少可用的 Release 下载地址")

    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    for url in candidates:
        tmp_path = dest_zip.with_suffix(".part")
        try:
            req = urllib.request.Request(
                url,
                headers=_http_headers(accept="application/octet-stream, application/zip, */*"),
            )
            total_read = 0
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                with tmp_path.open("wb") as fh:
                    while True:
                        chunk = resp.read(128 * 1024)
                        if not chunk:
                            break
                        total_read += len(chunk)
                        if total_read > MAX_UPDATE_ZIP_BYTES:
                            raise ValueError(f"更新包体积超过安全上限（{MAX_UPDATE_ZIP_BYTES // (1024 * 1024)} MB）")
                        fh.write(chunk)

            if not tmp_path.exists() or tmp_path.stat().st_size < 128:
                raise ValueError("下载文件过小，疑似镜像返回错误页面")
            with zipfile.ZipFile(tmp_path, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise zipfile.BadZipFile(f"损坏的压缩成员: {bad}")

            os.replace(tmp_path, dest_zip)
            return {
                "ok": True,
                "source_url": url,
                "bytes": dest_zip.stat().st_size,
                "tried": len(errors) + 1,
            }
        except Exception as exc:
            errors.append(f"{url} -> {exc}")
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    raise RuntimeError("所有镜像与直连源均下载失败: " + " | ".join(errors[:4]))


def is_protected_user_path(rel_posix: str) -> bool:
    """Return True if a relative POSIX path belongs to protected user data or runtime."""
    norm = _normalize_rel_posix(rel_posix)
    if not norm or norm.startswith("..") or norm.endswith(".pyc"):
        return True
    if norm in PROTECTED_EXACT_FILES:
        return True
    for prefix in PROTECTED_DIR_PREFIXES:
        if norm == prefix.rstrip("/") or norm.startswith(prefix):
            return True
    if "/__pycache__/" in f"/{norm}/":
        return True
    return False


def _should_preserve_existing(rel_posix: str, target_path: Path) -> bool:
    """Protect user-created/edited assets under data/* if already present on disk."""
    norm = _normalize_rel_posix(rel_posix)
    if not target_path.exists():
        return False
    for prefix in PRESERVE_EXISTING_PREFIXES:
        if norm.startswith(prefix):
            return True
    return False


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    """Safely extract zip (blocking path traversal, symlinks & zip bombs) and return detected project root."""
    base = extract_dir.resolve()
    total_extracted = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            # Block Unix symlinks inside zip archives
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ".." in Path(name).parts:
                continue
            target = (base / name).resolve()
            if base != target and base not in target.parents:
                continue
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                if info.file_size > MAX_UPDATE_EXTRACT_BYTES:
                    raise ValueError("更新包内单文件体积超过安全上限，已中止解压")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as dst:
                    while True:
                        chunk = src.read(128 * 1024)
                        if not chunk:
                            break
                        total_extracted += len(chunk)
                        if total_extracted > MAX_UPDATE_EXTRACT_BYTES:
                            raise ValueError("更新包解压总大小超过安全上限，已中止解压")
                        dst.write(chunk)

    # Detect project root (flat or nested 1 level inside release folder)
    if (base / "web_ui.py").is_file() and (base / "core").is_dir():
        return base
    for child in sorted(base.iterdir()):
        if child.is_dir() and (child / "web_ui.py").is_file() and (child / "core").is_dir():
            return child
    raise ValueError("解压后的更新包缺少 web_ui.py 或 core/，已取消覆盖以保护本地文件")


def _atomic_copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.upd_tmp")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def _try_git_fast_forward(root: Path) -> dict[str, Any] | None:
    """Try `git pull --ff-only` when running inside a clean git checkout."""
    if not (root / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
            **hidden_subprocess_kwargs(),
        )
        if proc.returncode == 0:
            return {
                "ok": True,
                "method": "git",
                "message": (proc.stdout or "Git 快速拉取完成").strip(),
                "restart_required": True,
            }
    except Exception:
        return None
    return None


def _check_git_dirty(root: Path) -> tuple[bool, list[str]]:
    """Return (is_dirty, changed_lines) when root is a git checkout with uncommitted changes."""
    if not (root / ".git").exists():
        return (False, [])
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            **hidden_subprocess_kwargs(),
        )
        if proc.returncode != 0:
            return (False, [])
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return (bool(lines), lines[:10])
    except Exception:
        return (False, [])


def _prune_old_backups(broot: Path, keep: int = MAX_UPDATE_BACKUPS) -> None:
    if not broot.exists():
        return
    dirs = [d for d in broot.iterdir() if d.is_dir()]
    dirs.sort(key=lambda d: (d.name, d.stat().st_mtime_ns), reverse=True)
    for old_dir in dirs[max(0, keep) :]:
        try:
            shutil.rmtree(old_dir, ignore_errors=True)
        except Exception:
            pass


def _backup_files_before_overwrite(
    root: Path,
    to_apply: list[tuple[Path, Path, str]],
    *,
    to_version: str = "",
) -> dict[str, Any] | None:
    """Back up existing non-data source files that are about to be overwritten."""
    sources_to_backup: list[tuple[Path, str]] = []
    for _src, dst, rel in to_apply:
        norm = _normalize_rel_posix(rel)
        if not norm or norm.startswith("data/") or not dst.is_file():
            continue
        sources_to_backup.append((dst, norm))
    if not sources_to_backup:
        return None

    broot = _resolve_backups_root(root)
    broot.mkdir(parents=True, exist_ok=True)
    safe_ver = re.sub(r"[^A-Za-z0-9._-]+", "_", APP_VERSION).strip("_") or "unknown"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base_id = f"{ts}_v{safe_ver}"
    backup_id = base_id
    seq = 1
    while (broot / backup_id).exists():
        seq += 1
        backup_id = f"{base_id}_{seq}"
    backup_dir = broot / backup_id
    backup_dir.mkdir(parents=True, exist_ok=True)

    backed_up: list[str] = []
    for dst, norm in sources_to_backup:
        out_path = (backup_dir / norm).resolve()
        if backup_dir.resolve() not in out_path.parents:
            continue
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst, out_path)
        backed_up.append(norm)

    meta = {
        "id": backup_id,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "from_version": APP_VERSION,
        "to_version": str(to_version or "").strip(),
        "file_count": len(backed_up),
        "files": backed_up,
    }
    meta_path = backup_dir / BACKUP_META_FILENAME
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    _prune_old_backups(broot, keep=MAX_UPDATE_BACKUPS)
    return meta


def list_update_backups(root: Path) -> list[dict[str, Any]]:
    """List saved source-code backups under data/update_backups/, newest first."""
    broot = _resolve_backups_root(root)
    if not broot.exists():
        return []
    entries: list[dict[str, Any]] = []
    for d in broot.iterdir():
        if not d.is_dir():
            continue
        meta: dict[str, Any] = {}
        meta_path = d / BACKUP_META_FILENAME
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {}
        file_count = int(meta.get("file_count") or 0)
        size_bytes = 0
        counted = 0
        for f in d.rglob("*"):
            if f.is_file() and f.name != BACKUP_META_FILENAME:
                counted += 1
                try:
                    size_bytes += f.stat().st_size
                except OSError:
                    pass
        if not file_count:
            file_count = counted
        created_at = str(meta.get("created_at") or "").strip()
        if not created_at:
            try:
                created_at = datetime.fromtimestamp(d.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            except OSError:
                created_at = ""
        entries.append(
            {
                "id": d.name,
                "created_at": created_at,
                "from_version": str(meta.get("from_version") or "").strip(),
                "to_version": str(meta.get("to_version") or "").strip(),
                "file_count": file_count,
                "size_bytes": size_bytes,
                "path": str(d),
            }
        )
    entries.sort(key=lambda x: (x.get("id") or "", x.get("created_at") or ""), reverse=True)
    return entries


def restore_update_backup(root: Path, backup_id: str) -> dict[str, Any]:
    """Restore source files from a backup directory without ever touching data/."""
    if is_android_runtime():
        return {"ok": False, "error": "Android 客户端不支持源码备份还原，请直接覆盖安装对应版本 APK。"}
    root = Path(root).resolve()
    try:
        backup_dir = _resolve_safe_backup_dir(root, backup_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not backup_dir.is_dir():
        return {"ok": False, "error": f"未找到指定的备份目录：{backup_id}"}

    restored: list[str] = []
    skipped: list[str] = []
    for src in sorted(backup_dir.rglob("*")):
        if not src.is_file() or src.name == BACKUP_META_FILENAME:
            continue
        rel = _normalize_rel_posix(src.relative_to(backup_dir).as_posix())
        if (
            not rel
            or ".." in Path(rel).parts
            or rel.startswith("data/")
            or is_protected_user_path(rel)
        ):
            skipped.append(rel)
            continue
        dst = (root / rel).resolve()
        if dst == root or root not in dst.parents:
            skipped.append(rel)
            continue
        _atomic_copy_file(src, dst)
        restored.append(rel)

    return {
        "ok": True,
        "backup_id": backup_dir.name,
        "restored_count": len(restored),
        "skipped_count": len(skipped),
        "restart_required": True,
        "message": f"已从备份 {backup_dir.name} 还原 {len(restored)} 个源码文件（未触碰 data/ 存档）。请重启酒馆生效。",
    }


def open_update_backups_dir(root: Path, backup_id: str | None = None) -> dict[str, Any]:
    """Open data/update_backups (or a specific backup subdir) in the host OS file manager."""
    if is_android_runtime():
        return {"ok": False, "error": "Android 端不支持打开桌面资源管理器"}
    root = Path(root).resolve()
    broot = _resolve_backups_root(root)
    broot.mkdir(parents=True, exist_ok=True)
    target = broot
    if backup_id:
        try:
            cand = _resolve_safe_backup_dir(root, backup_id)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        if cand.is_dir():
            target = cand
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif hasattr(os, "uname") and os.uname().sysname == "Darwin":
            subprocess.Popen(["open", str(target)], **hidden_subprocess_kwargs())
        else:
            subprocess.Popen(["xdg-open", str(target)], **hidden_subprocess_kwargs())
    except Exception as exc:
        return {"ok": False, "error": f"打开备份目录失败: {exc}", "path": str(target)}
    return {"ok": True, "path": str(target)}


def apply_hot_update(
    root: Path,
    download_url: str | None = None,
    prefer_git: bool = False,
    timeout: float = 45.0,
    mirrors: Sequence[str] | None = None,
    allow_dirty_git: bool = False,
) -> dict[str, Any]:
    """Apply lossless hot update while strictly preserving all user data & runtime."""
    if is_android_runtime():
        raise RuntimeError("Android 客户端内置代码为只读包，不支持 ZIP 文件热覆写，请直接下载最新固定签名版 APK 覆盖安装（100% 保留本地存档）。")
    root = Path(root).resolve()

    if not allow_dirty_git:
        is_dirty, dirty_files = _check_git_dirty(root)
        if is_dirty:
            return {
                "ok": False,
                "git_dirty": True,
                "dirty_files": dirty_files,
                "error": "检测到 Git 工作区存在未提交改动，已拦截热更新覆盖以防覆盖本地修改。请先提交或暂存改动后再试。",
            }

    if prefer_git and not download_url:
        git_res = _try_git_fast_forward(root)
        if git_res is not None:
            return git_res

    resolved_url = str(download_url or "").strip()
    latest_version = ""
    if not resolved_url:
        info = check_for_updates(timeout=8.0)
        if not info.get("ok"):
            return {"ok": False, "error": info.get("error") or "无法获取最新版本信息"}
        resolved_url = str(info.get("download_url") or "")
        latest_version = str(info.get("latest_version") or "")
        if not resolved_url:
            return {"ok": False, "error": "最新 Release 未包含可下载的 .zip 资产"}
    try:
        resolved_url = validate_update_download_url(resolved_url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    deleted_builtins = load_deleted_builtins(root)
    with tempfile.TemporaryDirectory(prefix="agy_tavern_upd_") as td:
        tmp_dir = Path(td)
        zip_path = tmp_dir / "release.zip"
        dl = download_release_zip(resolved_url, zip_path, timeout=timeout, mirrors=mirrors)
        extract_root = _safe_extract_zip(zip_path, tmp_dir / "extracted")

        to_apply: list[tuple[Path, Path, str]] = []
        skipped_protected: list[str] = []
        skipped_deleted_builtins: list[str] = []

        for src in sorted(extract_root.rglob("*")):
            if not src.is_file():
                continue
            rel = _normalize_rel_posix(src.relative_to(extract_root).as_posix())
            dst = root / rel
            if is_protected_user_path(rel) or _should_preserve_existing(rel, dst):
                skipped_protected.append(rel)
                continue
            if rel in deleted_builtins:
                skipped_deleted_builtins.append(rel)
                skipped_protected.append(rel)
                continue
            to_apply.append((src, dst, rel))

        backup_meta = _backup_files_before_overwrite(root, to_apply, to_version=latest_version)
        updated_files: list[str] = []
        for src, dst, rel in to_apply:
            _atomic_copy_file(src, dst)
            updated_files.append(rel)

    backup_id = str((backup_meta or {}).get("id") or "")
    backup_file_count = int((backup_meta or {}).get("file_count") or 0)
    backup_note = f"（覆盖前已备份 {backup_file_count} 个旧源码文件至 data/update_backups/{backup_id}）" if backup_id else ""
    return {
        "ok": True,
        "method": "zip",
        "latest_version": latest_version,
        "source_url": dl.get("source_url", resolved_url),
        "downloaded_bytes": dl.get("bytes", 0),
        "updated_count": len(updated_files),
        "skipped_protected_count": len(skipped_protected),
        "skipped_deleted_builtins_count": len(skipped_deleted_builtins),
        "backup_id": backup_id,
        "backup_file_count": backup_file_count,
        "restart_required": True,
        "message": (
            f"无损热更新完成！已更新 {len(updated_files)} 个程序文件，"
            f"完整保留 {len(skipped_protected)} 项个人数据与自建资产{backup_note}。请重启酒馆以生效。"
        ),
    }
