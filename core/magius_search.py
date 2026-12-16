"""MadeInMagius / PixEz Pulse Multi-Site Tag Search & Co-occurrence Engine.

100% pure Python 3.10+ standard library (zero third-party dependencies).
Integrates MadeInMagius's keyless Cloudflare Pages edge gateway
(`https://madeinmagius-site.pages.dev/api/pixiv`) into AGY-Tavern:
- Supports Pixiv / Danbooru / Sankaku / Safebooru / Yande.re / Konachan / Zerochan / Rule34
- Full detailed filter options: order, age mode, match mode (s_mode), work type,
  AI filter, minimum bookmarks, included tags, excluded tags, and pagination
- Real-time CJK/JP/EN tag autocomplete
- Co-occurrence tag frequency aggregation & semantic categorization
  (character / series_ip / attribute_xp / bookmark_milestone / ai_meta / meta_general)
- Polite bandwidth design: single-chunk sampling (`chunkPages <= 2`) and
  direct `i.pixiv.re` high-res `master1200` image delivery with proxy fallback.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_MAGIUS_API_BASE = "https://madeinmagius-site.pages.dev/api/pixiv"
NSFW_UNLOCK_PASSPHRASE = "暗号"


def is_nsfw_passphrase_valid(passphrase: str | None) -> bool:
    """Validate whether caller supplied the secret unlock passphrase for non-safe modes."""
    return str(passphrase or "").strip() == NSFW_UNLOCK_PASSPHRASE

MAGIUS_SUB_SOURCES: tuple[dict[str, str], ...] = (
    {"id": "pixiv", "label": "Pixiv", "hint": "支持中日英文标签与热度排序"},
    {"id": "danbooru", "label": "Danbooru", "hint": "精细二次元英文 Tag，支持中日文自动映射"},
    {"id": "sankaku", "label": "Sankaku", "hint": "高覆盖二次元综合站，支持中日文映射"},
    {"id": "safebooru", "label": "Safebooru", "hint": "全年龄图库，适合透明底与干净立绘"},
    {"id": "yandere", "label": "Yande.re", "hint": "超高清插画与壁纸图站"},
    {"id": "konachan", "label": "Konachan", "hint": "高清动漫壁纸与横屏场景"},
    {"id": "zerochan", "label": "Zerochan", "hint": "角色官图/精修同人精选"},
    {"id": "rule34", "label": "Rule34", "hint": "泛二次元扩展标签库"},
)

VALID_SUB_SOURCES: frozenset[str] = frozenset(s["id"] for s in MAGIUS_SUB_SOURCES)
VALID_ORDERS: frozenset[str] = frozenset(("popular_d", "date_d", "date"))
VALID_MODES: frozenset[str] = frozenset(("safe", "all", "r18"))
VALID_S_MODES: frozenset[str] = frozenset(("s_tag", "s_tag_full", "s_tc"))
VALID_WORK_TYPES: frozenset[str] = frozenset(("all", "illust", "illust_and_ugoira", "manga", "ugoira"))
VALID_AI_FILTERS: frozenset[str] = frozenset(("all", "exclude", "only"))

TAG_CATEGORIES: tuple[dict[str, str], ...] = (
    {"id": "all", "label": "全部标签"},
    {"id": "character", "label": "角色 / CP"},
    {"id": "series_ip", "label": "作品 / IP"},
    {"id": "attribute_xp", "label": "外观 / 服装 / 构图"},
    {"id": "bookmark_milestone", "label": "收藏梯队"},
    {"id": "ai_meta", "label": "AI 标记"},
    {"id": "meta_general", "label": "通用 / 其他"},
)

# Quick selectable tag presets tailored for Tavern sprite / avatar / scene workflows
QUICK_TAG_PRESETS: dict[str, list[dict[str, str]]] = {
    "sprite": [
        {"tag": "立ち絵", "label": "立绘", "category": "attribute_xp"},
        {"tag": "全身", "label": "全身", "category": "attribute_xp"},
        {"tag": "白背景", "label": "白底", "category": "attribute_xp"},
        {"tag": "女の子", "label": "少女", "category": "attribute_xp"},
        {"tag": "男の子", "label": "少年", "category": "attribute_xp"},
        {"tag": "笑顔", "label": "笑容", "category": "attribute_xp"},
        {"tag": "制服", "label": "制服", "category": "attribute_xp"},
        {"tag": "1000users入り", "label": "千赞精选", "category": "bookmark_milestone"},
        {"tag": "5000users入り", "label": "五千赞神作", "category": "bookmark_milestone"},
    ],
    "avatar": [
        {"tag": "顔アップ", "label": "面部特写", "category": "attribute_xp"},
        {"tag": "アイコン", "label": "头像", "category": "attribute_xp"},
        {"tag": "笑顔", "label": "笑容", "category": "attribute_xp"},
        {"tag": "女の子", "label": "少女", "category": "attribute_xp"},
        {"tag": "男の子", "label": "少年", "category": "attribute_xp"},
        {"tag": "白髪", "label": "白发", "category": "attribute_xp"},
        {"tag": "黒髪", "label": "黑发", "category": "attribute_xp"},
        {"tag": "1000users入り", "label": "千赞精选", "category": "bookmark_milestone"},
    ],
    "scene": [
        {"tag": "背景", "label": "背景", "category": "attribute_xp"},
        {"tag": "風景", "label": "风景", "category": "attribute_xp"},
        {"tag": "夜景", "label": "夜景", "category": "attribute_xp"},
        {"tag": "空", "label": "天空", "category": "attribute_xp"},
        {"tag": "室内", "label": "室内", "category": "attribute_xp"},
        {"tag": "ファンタジー", "label": "奇幻", "category": "attribute_xp"},
        {"tag": "サイバーパンク", "label": "赛博朋克", "category": "attribute_xp"},
        {"tag": "1000users入り", "label": "千赞精选", "category": "bookmark_milestone"},
    ],
}

_AI_TAG_RE = re.compile(
    r"(?:^ai(?:イラスト|生成|art|絵|漫画|画像)?$|novelai|stable.?diffusion|midjourney|nai.?diffusion|ai.?generated)",
    re.I,
)
_BOOKMARK_RE = re.compile(r"(?:\d+users入り|users入り|\d+bookmarks?)", re.I)
_R18_TAG_RE = re.compile(r"(?:^r-?18g?$|^nsfw$|^explicit$)", re.I)
_SERIES_HINTS: tuple[str, ...] = (
    "アークナイツ", "明日方舟", "arknights",
    "ブルーアーカイブ", "碧蓝档案", "blue_archive", "ブルアカ",
    "原神", "genshin", "崩壊", "スターレイル", "星穹铁道", "honkai", "zenless", "ゼンゼロ", "绝区零",
    "アズールレーン", "碧蓝航线", "azur_lane", "艦これ", "fate", "fgo", "東方", "touhou",
    "初音ミク", "vocaloid", "ボカロ", "hololive", "ホロライブ", "にじさんじ",
    "ウマ娘", "赛马娘", "アイドルマスター", "ラブライブ", "魔法少女まどか", "マギレコ",
    "チェンソーマン", "呪術廻戦", "鬼滅の刃", "ぼっち・ざ・ろっく", "リゼロ", "エヴァ",
    "オリジナル", "original", "原创", "鳴潮", "wuthering", "少女前線", "ドルフロ", "ニケ", "nikke",
)
_ATTR_HINTS: tuple[str, ...] = (
    "女の子", "男の子", "美少女", "少女", "少年", "立ち絵", "全身", "半身", "顔アップ", "アイコン",
    "背景", "風景", "夜景", "夕焼け", "青空", "空", "海", "森", "街", "室内", "学校", "教室",
    "白背景", "透過", "png", "透明", "制服", "水着", "ドレス", "メイド", "和服", "着物", "私服",
    "パーカー", "スーツ", "眼鏡", "メガネ", "ケモミミ", "猫耳", "狐耳", "ウサ耳", "尻尾", "翼",
    "白髪", "銀髪", "黒髪", "金髪", "赤髪", "青髪", "ピンク髪", "ロング", "ショート", "ツインテール",
    "ポニーテール", "赤目", "青目", "金目", "オッドアイ", "笑顔", "泣き顔", "照れ", "赤面", "ウィンク",
    "1girl", "1boy", "solo", "long_hair", "short_hair", "white_hair", "silver_hair", "black_hair",
    "blonde_hair", "blue_eyes", "red_eyes", "school_uniform", "dress", "swimsuit", "smile", "scenery",
    "landscape", "transparent_background", "simple_background", "white_background", "full_body", "upper_body",
    "portrait", "night", "sky", "clouds", "fantasy", "cyberpunk", "indoors", "outdoors", "cat_ears",
    "animal_ears", "kemonomimi", "looking_at_viewer", "chibi", "sd", "sketch", "monochrome",
)
_META_HINTS: tuple[str, ...] = (
    "fanart", "ファンアート", "イラスト", "illustration", "落書き", "らくがき", "漫画", "manga",
    "4コマ", "pixiv", "wip", "commission", "highres", "absurdres", "commentary", "translated",
    "bad_id", "comic", "doujin", "sketch", "練習", "厚塗り", "水彩", "アニメ塗り",
)


def normalize_magius_api_base(base_url: str | None) -> str:
    """Normalize custom or default MadeInMagius API base URL."""
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        return DEFAULT_MAGIUS_API_BASE
    if raw.endswith("/analyze-stream"):
        raw = raw[: -len("/analyze-stream")].rstrip("/")
    elif raw.endswith("/pixez"):
        raw = raw[: -len("/pixez")].rstrip("/") + "/api/pixiv"
    return raw or DEFAULT_MAGIUS_API_BASE


def classify_tag_semantic(tag: str) -> str:
    """Classify a Pixiv/Booru tag into MadeInMagius-style semantic categories."""
    t = str(tag or "").strip()
    if not t:
        return "meta_general"
    low = t.lower()
    if _BOOKMARK_RE.search(t):
        return "bookmark_milestone"
    if _AI_TAG_RE.search(low) or "ai生成" in low or "aiイラスト" in low:
        return "ai_meta"
    # Character tags on Pixiv / Booru very commonly include parenthetical series disambiguation
    # e.g. "アーミヤ(アークナイツ)" or "amiya_(arknights)" — check BEFORE bare series hints!
    if ("(" in t and ")" in t) or ("（" in t and "）" in t):
        return "character"
    if any(k in low for k in _SERIES_HINTS):
        return "series_ip"
    if any(k in low for k in _ATTR_HINTS):
        return "attribute_xp"
    if any(k in low for k in _META_HINTS):
        return "meta_general"
    if re.search(r"[\u30a0-\u30ff]{2,}", t) and len(t) <= 14:
        return "character"
    return "meta_general"


def convert_pixiv_urls(
    raw_thumb: str,
    raw_large: str = "",
    api_base: str = DEFAULT_MAGIUS_API_BASE,
) -> tuple[str, str, str]:
    """Convert raw Pixiv/Booru URLs into (high_res_url, thumb_url, fallback_url).

    Prefers `i.pixiv.re` for Pixiv assets so high-res master1200 images load directly
    without stressing MadeInMagius's Cloudflare Pages proxy bandwidth, while keeping
    `/image?url=...` as fallback.
    """
    thumb_src = str(raw_thumb or "").strip()
    large_src = str(raw_large or "").strip()
    base = normalize_magius_api_base(api_base)

    def _pximg_to_master(u: str) -> str:
        # e.g. https://i.pximg.net/c/360x360_70/img-master/img/.../12345_p0_square1200.jpg
        # ->   https://i.pximg.net/img-master/img/.../12345_p0_master1200.jpg
        out = re.sub(r"https?://i\.pximg\.net/c/[^/]+/", "https://i.pximg.net/", u, flags=re.I)
        out = re.sub(r"_square1200(\.[a-z0-9]+)$", r"_master1200\1", out, flags=re.I)
        out = re.sub(r"_custom1200(\.[a-z0-9]+)$", r"_master1200\1", out, flags=re.I)
        return out

    if "i.pximg.net" in (large_src or thumb_src):
        px_master = _pximg_to_master(large_src or thumb_src)
        px_thumb = thumb_src or px_master
        hi_url = re.sub(r"^https?://i\.pximg\.net/", "https://i.pixiv.re/", px_master, flags=re.I)
        th_url = re.sub(r"^https?://i\.pximg\.net/", "https://i.pixiv.re/", px_thumb, flags=re.I)
        fb_url = f"{base}/image?url={urllib.parse.quote(px_master, safe='')}"
        return hi_url, th_url, fb_url

    hi_url = large_src or thumb_src
    th_url = thumb_src or large_src
    fb_url = f"{base}/image?url={urllib.parse.quote(hi_url, safe='')}" if hi_url.startswith("http") else hi_url
    return hi_url, th_url, fb_url


def _clean_tag_list(tags: Any) -> list[str]:
    if isinstance(tags, str):
        raw = [p.strip() for p in re.split(r"[,，\n]+", tags) if p.strip()]
    elif isinstance(tags, list):
        raw = [str(p or "").strip() for p in tags if str(p or "").strip()]
    else:
        raw = []
    out: list[str] = []
    seen: set[str] = set()
    for t in raw:
        k = t.lower()
        if k not in seen and len(t) <= 64:
            seen.add(k)
            out.append(t)
    return out[:16]


def compose_magius_query(
    query: str,
    include_tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    sub_source: str = "pixiv",
) -> str:
    """Build combined query string from base query + included/excluded tags."""
    inc = _clean_tag_list(include_tags or [])
    exc = _clean_tag_list(exclude_tags or [])
    base_q = str(query or "").strip()
    parts: list[str] = []
    seen_low: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if not t:
            return
        k = t.lower()
        if k not in seen_low:
            seen_low.add(k)
            parts.append(t)

    if base_q:
        _add(base_q)
    for t in inc:
        _add(t.replace(" ", "_") if sub_source != "pixiv" else t)
    for t in exc:
        clean_t = t.lstrip("-").strip()
        if not clean_t:
            continue
        if sub_source != "pixiv":
            clean_t = clean_t.replace(" ", "_")
        _add(f"-{clean_t}")
    return " ".join(parts).strip()


def _parse_sse_complete_payload(raw_text: str) -> dict[str, Any]:
    """Parse MadeInMagius analyze-stream SSE response, returning the richest payload."""
    complete_data: dict[str, Any] = {}
    snapshot_data: dict[str, Any] = {}
    error_msg = ""
    for block in re.split(r"\r?\n\r?\n", raw_text or ""):
        if not block.strip():
            continue
        ev_type = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_type = line[6:].strip().lower()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if not data_lines:
            continue
        joined = "\n".join(data_lines)
        try:
            payload = json.loads(joined)
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        if ev_type == "complete":
            complete_data = payload
        elif ev_type == "snapshot":
            if len(payload.get("artworks") or []) >= len(snapshot_data.get("artworks") or []):
                snapshot_data = payload
        elif ev_type == "error":
            error_msg = str(payload.get("error") or payload.get("message") or "")
    if complete_data:
        return complete_data
    if snapshot_data:
        return snapshot_data
    if error_msg:
        raise RuntimeError(error_msg)
    return {}


def compute_cooccurrence_tags(
    artworks: list[dict[str, Any]],
    *,
    primary_query: str = "",
    limit: int = 80,
) -> list[dict[str, Any]]:
    """Aggregate tag co-occurrence frequency & semantic categories across artworks."""
    q_tokens = {
        tok.strip().lstrip("-").lower()
        for tok in re.split(r"\s+", str(primary_query or "").strip())
        if tok.strip()
    }
    stats: dict[str, dict[str, Any]] = {}
    total_works = max(1, len(artworks))

    for art in artworks:
        bmk = int(art.get("bookmark_count") or art.get("bookmarkCount") or 0)
        seen_in_art: set[str] = set()
        for raw_tag in art.get("tags") or []:
            t = str(raw_tag or "").strip()
            if not t or len(t) > 60:
                continue
            low = t.lower()
            if low in seen_in_art:
                continue
            seen_in_art.add(low)
            entry = stats.get(low)
            if entry is None:
                stats[low] = {
                    "tag": t,
                    "count": 1,
                    "bookmark_sum": bmk,
                    "category": classify_tag_semantic(t),
                    "is_primary": low in q_tokens,
                }
            else:
                entry["count"] += 1
                entry["bookmark_sum"] += bmk

    rows = list(stats.values())
    for r in rows:
        r["ratio"] = round(r["count"] / total_works, 3)

    rows.sort(
        key=lambda x: (
            1 if x["is_primary"] else 0,
            -int(x["count"]),
            -int(x["bookmark_sum"]),
            x["tag"].lower(),
        )
    )
    return rows[: max(10, min(160, int(limit or 80)))]


def magius_autocomplete(
    query: str,
    *,
    sub_source: str = "pixiv",
    api_base: str = DEFAULT_MAGIUS_API_BASE,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Fetch CJK/JP/EN tag suggestions (direct Booru APIs for non-Pixiv, Magius gateway for Pixiv)."""
    from .image_sources import DEFAULT_HEADERS, _open_public_url

    q = str(query or "").strip()
    src = sub_source if sub_source in VALID_SUB_SOURCES else "pixiv"
    if not q:
        return {"ok": True, "source": src, "candidates": []}

    if src in ("danbooru", "sankaku", "safebooru", "yandere", "konachan"):
        try:
            from .booru_direct import direct_booru_autocomplete

            direct_items = direct_booru_autocomplete(q, src, timeout=timeout)
            if direct_items:
                for it in direct_items:
                    it["category"] = classify_tag_semantic(it.get("tag", ""))
                return {"ok": True, "source": src, "candidates": direct_items}
        except Exception:
            pass

    base = normalize_magius_api_base(api_base)
    params = urllib.parse.urlencode({"q": q, "source": src})
    url = f"{base}/autocomplete?{params}"
    req = urllib.request.Request(url, headers=dict(DEFAULT_HEADERS))
    try:
        with _open_public_url(req, timeout=timeout) as resp:
            data = json.loads(resp.read(256 * 1024).decode("utf-8", errors="replace"))
    except Exception as exc:
        return {"ok": False, "source": src, "candidates": [], "error": str(exc)[:100]}

    raw_list = data.get("candidates") if isinstance(data, dict) else []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_list or []:
        if not isinstance(item, dict):
            continue
        tname = str(item.get("tag_name") or item.get("tag") or "").strip()
        if not tname or tname.lower() in seen:
            continue
        seen.add(tname.lower())
        out.append({
            "tag": tname,
            "translation": str(item.get("tag_translation") or "").strip(),
            "count": str(item.get("access_count") or "").strip(),
            "category": classify_tag_semantic(tname),
        })
        if len(out) >= 16:
            break
    return {"ok": True, "source": src, "candidates": out}


def _resolve_pixiv_jp_primary_tag(query: str, api_base: str, timeout: float = 4.0) -> tuple[str, str]:
    """Upgrade a pure Chinese character/series name to its official Japanese Pixiv tag for 4x~10x more works."""
    q = str(query or "").strip()
    if not q or " " in q or len(q) > 16:
        return q, ""
    if not re.search(r"[\u4e00-\u9fff]", q) or re.search(r"[\u3040-\u30ff]", q):
        return q, ""
    try:
        ac = magius_autocomplete(q, sub_source="pixiv", api_base=api_base, timeout=timeout)
        cands = ac.get("candidates") or []
        for c in cands[:4]:
            t = str(c.get("tag") or "").strip()
            tr = str(c.get("translation") or "").strip()
            if not t or t == q:
                continue
            if re.search(r"[\u3040-\u30ff]", t) and (q in tr or tr in q or c is cands[0]):
                return t, f"{q}→{t}"
    except Exception:
        pass
    return q, ""


def magius_search_artworks(
    query: str,
    *,
    kind: str = "sprite",
    sub_source: str = "pixiv",
    include_tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    order: str = "popular_d",
    mode: str = "safe",
    s_mode: str = "s_tag",
    work_type: str = "illust",
    ai_filter: str = "all",
    min_bookmarks: int = 0,
    page: int = 1,
    chunk_pages: int = 3,
    limit: int = 72,
    auto_map_jp: bool = True,
    api_base: str = DEFAULT_MAGIUS_API_BASE,
    source_id: str = "magius_pixez",
    source_name: str = "Pixiv / Magius",
    nsfw_passphrase: str = "",
    timeout: float = 18.0,
) -> dict[str, Any]:
    """Detailed multi-site search combining Magius Pixiv gateway + direct Booru APIs."""
    from .image_sources import DEFAULT_HEADERS, _open_public_url

    nsfw_unlocked = is_nsfw_passphrase_valid(nsfw_passphrase)
    src = sub_source if sub_source in VALID_SUB_SOURCES else "pixiv"
    if src == "rule34" and not nsfw_unlocked:
        src = "safebooru"
    ord_val = order if order in VALID_ORDERS else "popular_d"
    mode_val = mode if mode in VALID_MODES else "safe"
    if not nsfw_unlocked:
        mode_val = "safe"
    s_mode_val = s_mode if s_mode in VALID_S_MODES else "s_tag"
    type_val = work_type if work_type in VALID_WORK_TYPES else "illust"
    ai_val = ai_filter if ai_filter in VALID_AI_FILTERS else "all"
    min_bmk = max(0, int(min_bookmarks or 0))
    page_num = max(1, int(page or 1))
    eff_chunks = max(1, min(4, int(chunk_pages or 3)))
    lim = max(4, min(100, int(limit or 72)))

    inc_tags = _clean_tag_list(include_tags or [])
    exc_tags = _clean_tag_list(exclude_tags or [])
    base = normalize_magius_api_base(api_base)

    mapped_note = ""
    effective_query = str(query or "").strip()
    payload: dict[str, Any] = {}
    raw_works: list[dict[str, Any]] = []
    composed_q = ""

    # Path A: Direct Booru APIs (avoids Cloudflare Pages IP blocks & auto-translates CJK -> EN)
    if src in ("danbooru", "sankaku", "safebooru", "yandere", "konachan"):
        if not effective_query and not inc_tags:
            return {
                "ok": True, "source": src, "query": "", "composed_query": "", "mapped_note": "",
                "candidates": [], "cooccurrence_tags": [],
                "quick_presets": QUICK_TAG_PRESETS.get(kind, QUICK_TAG_PRESETS["sprite"]),
                "categories": list(TAG_CATEGORIES), "sub_sources": list(MAGIUS_SUB_SOURCES),
                "has_more": False, "next_page": page_num, "engine": "", "nsfw_unlocked": nsfw_unlocked,
            }
        try:
            from .booru_direct import query_direct_booru

            direct_works, engine_label, direct_q, mapped_note = query_direct_booru(
                src,
                effective_query,
                include_tags=inc_tags,
                exclude_tags=exc_tags,
                order=ord_val,
                mode=mode_val,
                page=page_num,
                limit=max(40, lim),
                timeout=min(timeout, 14.0),
            )
            raw_works = direct_works
            composed_q = direct_q or compose_magius_query(effective_query, inc_tags, exc_tags, sub_source=src)
            payload = {
                "engine": engine_label,
                "nextPage": page_num + 1,
                "hasMore": len(direct_works) >= 20,
                "pixivTotal": len(direct_works),
            }
        except Exception:
            raw_works = []

    # Path B: Pixiv (with automatic CN -> JP official tag upgrade) or gateway fallback
    if not raw_works:
        if src == "pixiv" and auto_map_jp and effective_query:
            jp_q, jp_note = _resolve_pixiv_jp_primary_tag(effective_query, base, timeout=4.0)
            if jp_note:
                effective_query = jp_q
                mapped_note = jp_note

        composed_q = compose_magius_query(effective_query, inc_tags, exc_tags, sub_source=src)
        if not composed_q:
            return {
                "ok": True,
                "source": src,
                "query": "",
                "composed_query": "",
                "mapped_note": "",
                "candidates": [],
                "cooccurrence_tags": [],
                "quick_presets": QUICK_TAG_PRESETS.get(kind, QUICK_TAG_PRESETS["sprite"]),
                "categories": list(TAG_CATEGORIES),
                "sub_sources": list(MAGIUS_SUB_SOURCES),
                "has_more": False,
                "next_page": page_num,
                "engine": "",
                "nsfw_unlocked": nsfw_unlocked,
            }

        qs_dict: dict[str, str] = {
            "q": composed_q,
            "source": src,
            "order": ord_val,
            "startPage": str(page_num),
            "chunkPages": str(eff_chunks),
            "mode": mode_val,
            "s_mode": s_mode_val,
            "type": type_val,
            "includePopular": "1" if ord_val == "popular_d" else "0",
        }
        if ai_val == "exclude":
            qs_dict["aiFilter"] = "1"
        elif ai_val == "only":
            qs_dict["aiFilter"] = "2"
        else:
            qs_dict["aiFilter"] = "0"

        req_url = f"{base}/analyze-stream?{urllib.parse.urlencode(qs_dict)}"
        req = urllib.request.Request(
            req_url,
            headers={
                **DEFAULT_HEADERS,
                "Accept": "text/event-stream,application/json,*/*;q=0.8",
            },
        )
        with _open_public_url(req, timeout=timeout) as resp:
            raw_sse = resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace")

        payload = _parse_sse_complete_payload(raw_sse)
        raw_works = payload.get("artworks") if isinstance(payload, dict) else []
        if not isinstance(raw_works, list):
            raw_works = []

    exc_low = {t.lstrip("-").lower() for t in exc_tags if t.lstrip("-")}
    normalized_all: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for w in raw_works:
        if not isinstance(w, dict):
            continue
        raw_thumb = str(w.get("thumbUrl") or w.get("previewUrl") or w.get("url") or "").strip()
        raw_large = str(
            w.get("largeUrl")
            or w.get("originalUrl")
            or w.get("sampleUrl")
            or w.get("fileUrl")
            or ""
        ).strip()
        if not raw_thumb and not raw_large:
            continue

        tags_list = [str(t).strip() for t in (w.get("tags") or []) if str(t).strip()]
        tags_low = {t.lower() for t in tags_list}
        x_restrict = int(w.get("xRestrict") or 0)
        is_ai = bool(w.get("isAi")) or any(_AI_TAG_RE.search(t) for t in tags_low)
        bmk = int(w.get("bookmarkCount") or w.get("score") or w.get("favCount") or 0)

        # Enforce client-requested filters deterministically on returned items too
        if mode_val == "safe" and (x_restrict > 0 or any(_R18_TAG_RE.search(t) for t in tags_low)):
            continue
        if mode_val == "r18" and x_restrict <= 0 and not any(_R18_TAG_RE.search(t) for t in tags_low):
            continue
        if ai_val == "exclude" and is_ai:
            continue
        if ai_val == "only" and not is_ai:
            continue
        if min_bmk > 0 and bmk < min_bmk:
            continue
        if exc_low and any(ex in tl for ex in exc_low for tl in tags_low):
            continue

        hi_url, th_url, fb_url = convert_pixiv_urls(raw_thumb, raw_large, api_base=base)
        if not hi_url or hi_url in seen_urls:
            continue
        seen_urls.add(hi_url)

        art_id = str(w.get("id") or "").strip()
        art_src = str(w.get("source") or src).strip().lower()
        artwork_page = ""
        if art_src == "pixiv" and art_id:
            artwork_page = f"https://www.pixiv.net/artworks/{art_id}"
        elif art_src == "danbooru" and art_id:
            artwork_page = f"https://danbooru.donmai.us/posts/{art_id}"
        elif art_src == "sankaku" and art_id:
            artwork_page = f"https://beta.sankakucomplex.com/post/show/{art_id}"
        elif art_src == "yandere" and art_id:
            artwork_page = f"https://yande.re/post/show/{art_id}"
        elif art_src == "konachan" and art_id:
            artwork_page = f"https://konachan.com/post/show/{art_id}"
        elif art_src == "safebooru" and art_id:
            artwork_page = f"https://safebooru.org/index.php?page=post&s=view&id={art_id}"

        src_label = next((s["label"] for s in MAGIUS_SUB_SOURCES if s["id"] == art_src), source_name)
        pcount = max(1, int(w.get("pageCount") or 1))
        pages_list: list[dict[str, Any]] = []
        if art_src == "pixiv" and pcount > 1 and "_p0_" in hi_url:
            for pi in range(min(pcount, 24)):
                p_hi = hi_url.replace("_p0_", f"_p{pi}_", 1)
                p_th = th_url.replace("_p0_", f"_p{pi}_", 1) if "_p0_" in th_url else p_hi
                p_fb = fb_url.replace("_p0_", f"_p{pi}_", 1) if "_p0_" in fb_url else fb_url
                pages_list.append({
                    "page": pi + 1,
                    "url": p_hi,
                    "thumb_url": p_th,
                    "fallback_url": p_fb,
                })
        normalized_all.append({
            "id": art_id,
            "url": hi_url,
            "thumb_url": th_url,
            "fallback_url": fb_url,
            "source_id": source_id,
            "source_name": f"{src_label} · Magius",
            "sub_source": art_src,
            "title": str(w.get("title") or query or art_id),
            "author": str(w.get("userName") or w.get("author") or ""),
            "tags": tags_list[:24],
            "bookmark_count": bmk,
            "is_ai": is_ai,
            "x_restrict": x_restrict,
            "width": int(w.get("width") or 0),
            "height": int(w.get("height") or 0),
            "transparent": hi_url.lower().endswith(".png"),
            "artwork_url": artwork_page,
            "create_date": str(w.get("createDate") or ""),
            "page_count": pcount,
            "pages": pages_list,
        })

    if ord_val == "popular_d":
        normalized_all.sort(key=lambda x: (-int(x.get("bookmark_count") or 0), str(x.get("id") or "")))

    co_tags = compute_cooccurrence_tags(normalized_all, primary_query=composed_q, limit=90)
    return {
        "ok": True,
        "source": src,
        "query": str(query or "").strip(),
        "composed_query": composed_q,
        "mapped_note": mapped_note,
        "include_tags": inc_tags,
        "exclude_tags": exc_tags,
        "order": ord_val,
        "mode": mode_val,
        "nsfw_unlocked": nsfw_unlocked,
        "s_mode": s_mode_val,
        "work_type": type_val,
        "ai_filter": ai_val,
        "min_bookmarks": min_bmk,
        "page": page_num,
        "next_page": int(payload.get("nextPage") or (page_num + eff_chunks)),
        "has_more": bool(payload.get("hasMore", len(raw_works) >= 10)),
        "total_matches": int(payload.get("pixivTotal") or payload.get("totalMatches") or len(normalized_all)),
        "engine": str(payload.get("engine") or "MAGIUS-EDGE"),
        "candidates": normalized_all[:lim],
        "cooccurrence_tags": co_tags,
        "quick_presets": QUICK_TAG_PRESETS.get(kind, QUICK_TAG_PRESETS["sprite"]),
        "categories": list(TAG_CATEGORIES),
        "sub_sources": list(MAGIUS_SUB_SOURCES),
    }


def query_magius_as_image_source(
    src: dict[str, Any],
    query: str,
    kind: str,
    limit: int = 8,
    timeout: float = 8.0,
    page: int = 0,
) -> list[dict[str, Any]]:
    """Lightweight adapter so `magius_pixez` works inside general multi-source search."""
    q = str(query or "").strip()
    if not q:
        return []
    sub_src = str(src.get("sub_source") or "pixiv").strip().lower()
    if sub_src not in VALID_SUB_SOURCES:
        sub_src = "pixiv"
    res = magius_search_artworks(
        q,
        kind=kind,
        sub_source=sub_src,
        order="popular_d",
        mode="safe",
        work_type="illust",
        ai_filter="all",
        page=max(1, int(page or 0) + 1),
        chunk_pages=1,
        limit=max(4, min(16, int(limit or 8))),
        api_base=str(src.get("base_url") or DEFAULT_MAGIUS_API_BASE),
        source_id=str(src.get("id") or "magius_pixez"),
        source_name=str(src.get("name") or "Pixiv / Magius"),
        timeout=max(6.0, float(timeout or 8.0)),
    )
    return list(res.get("candidates") or [])
