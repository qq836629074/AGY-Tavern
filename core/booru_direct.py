"""Direct Booru Adapters & CJK-to-EN/JP Tag Bridge for AGY-Tavern Tag Workbench.

100% pure Python 3.10+ stdlib. Solves two real-world limitations of third-party
Cloudflare Pages proxies:
1. Booru sites (Danbooru, Sankaku, Safebooru, Yande.re, Konachan) block shared
   Cloudflare Worker IPs; calling their official public JSON APIs directly from
   the user's machine with an honest App User-Agent returns 40~60 artworks per page.
2. Automatic CJK -> English Booru Tag resolution using AGY's built-in ACG dictionary
   + Danbooru `wiki_pages.json` (`other_names_match`) + Sankaku autosuggest.
"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from typing import Any

from .image_sources import _open_public_url

BOORU_APP_UA = "AGY-Tavern/0.6 (+https://github.com/qq836629074/AGY-Tavern)"
_HAS_NON_ASCII_RE = re.compile(r"[^\x00-\x7F]")


def _booru_get_json(url: str, *, timeout: float = 10.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": BOORU_APP_UA,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    with _open_public_url(req, timeout=timeout) as resp:
        raw = resp.read(3 * 1024 * 1024).decode("utf-8", errors="replace")
    return json.loads(raw)


def resolve_cjk_to_booru_tag(raw_token: str, *, timeout: float = 5.0) -> tuple[str, bool]:
    """Resolve a Chinese/Japanese character or attribute term to a standard English Booru tag."""
    tok = str(raw_token or "").strip()
    if not tok:
        return "", False
    is_neg = tok.startswith("-")
    core = tok.lstrip("-").strip()
    if not core:
        return "", False
    if not _HAS_NON_ASCII_RE.search(core):
        norm = re.sub(r"\s+", "_", core.lower())
        return (f"-{norm}" if is_neg else norm), False

    # 1. Instant local ACG dictionary hit (0ms)
    try:
        from . import auto_sprite

        hit = auto_sprite._lookup_acg_booru_tag(core)
        if hit and not _HAS_NON_ASCII_RE.search(hit):
            return (f"-{hit}" if is_neg else hit), True
    except Exception:
        pass

    # 2. Danbooru Wiki official CJK/JP -> EN alias database
    try:
        qs = urllib.parse.urlencode({
            "search[other_names_match]": core,
            "limit": "6",
            "only": "title,other_names,tag[name,category,post_count]",
        })
        items = _booru_get_json(f"https://danbooru.donmai.us/wiki_pages.json?{qs}", timeout=timeout)
        if isinstance(items, list) and items:
            items.sort(key=lambda x: int(((x.get("tag") or {}).get("post_count") or 0)), reverse=True)
            title = str(items[0].get("title") or "").strip()
            if title and not _HAS_NON_ASCII_RE.search(title):
                return (f"-{title}" if is_neg else title), True
    except Exception:
        pass

    # 3. Sankaku bilingual tag autosuggest fallback
    try:
        qs = urllib.parse.urlencode({"tag": core})
        s_items = _booru_get_json(f"https://sankakuapi.com/tags/autosuggestCreating?{qs}", timeout=timeout)
        if isinstance(s_items, list) and s_items:
            s_items.sort(key=lambda x: int(x.get("count") or 0), reverse=True)
            name = str(s_items[0].get("name") or "").strip()
            if name and not _HAS_NON_ASCII_RE.search(name):
                return (f"-{name}" if is_neg else name), True
    except Exception:
        pass

    return tok, False


def direct_booru_autocomplete(query: str, sub_source: str, *, timeout: float = 5.0) -> list[dict[str, Any]]:
    """Direct autocomplete for Danbooru / Sankaku / Safebooru / Yande.re / Konachan."""
    q = str(query or "").strip()
    if not q:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    if _HAS_NON_ASCII_RE.search(q):
        # Query Danbooru wiki other_names with wildcard for rich CJK/JP -> EN suggestions
        try:
            qs = urllib.parse.urlencode({
                "search[other_names_match]": f"{q}*",
                "limit": "10",
                "only": "title,other_names,tag[name,category,post_count]",
            })
            items = _booru_get_json(f"https://danbooru.donmai.us/wiki_pages.json?{qs}", timeout=timeout)
            if isinstance(items, list):
                items.sort(key=lambda x: int(((x.get("tag") or {}).get("post_count") or 0)), reverse=True)
                for it in items:
                    title = str(it.get("title") or "").strip()
                    if not title or title.lower() in seen:
                        continue
                    seen.add(title.lower())
                    aliases = [str(a) for a in (it.get("other_names") or []) if _HAS_NON_ASCII_RE.search(str(a))]
                    cnt = int(((it.get("tag") or {}).get("post_count") or 0))
                    out.append({
                        "tag": title,
                        "translation": aliases[0] if aliases else title.replace("_", " "),
                        "count": f"{cnt:,}" if cnt > 0 else "",
                    })
        except Exception:
            pass
    else:
        try:
            qs = urllib.parse.urlencode({"search[query]": q, "search[type]": "tag_query", "limit": "12"})
            items = _booru_get_json(f"https://danbooru.donmai.us/autocomplete.json?{qs}", timeout=timeout)
            if isinstance(items, list):
                for it in items:
                    val = str(it.get("value") or it.get("label") or "").strip()
                    if not val or val.lower() in seen:
                        continue
                    seen.add(val.lower())
                    cnt = int(it.get("post_count") or 0)
                    out.append({
                        "tag": val,
                        "translation": str(it.get("antecedent") or ""),
                        "count": f"{cnt:,}" if cnt > 0 else "",
                    })
        except Exception:
            pass

    if not out and sub_source == "sankaku":
        try:
            qs = urllib.parse.urlencode({"tag": q})
            items = _booru_get_json(f"https://sankakuapi.com/tags/autosuggestCreating?{qs}", timeout=timeout)
            if isinstance(items, list):
                for it in items[:12]:
                    val = str(it.get("name") or "").strip()
                    if not val or val.lower() in seen:
                        continue
                    seen.add(val.lower())
                    cnt = int(it.get("count") or 0)
                    out.append({
                        "tag": val,
                        "translation": str(it.get("name_ja") or it.get("name_en") or ""),
                        "count": f"{cnt:,}" if cnt > 0 else "",
                    })
        except Exception:
            pass

    return out[:14]


def _translate_booru_tokens(
    query: str,
    include_tags: list[str],
    exclude_tags: list[str],
    *,
    timeout: float = 5.0,
) -> tuple[list[str], str]:
    """Translate CJK tokens into English Booru tags and return (tag_list, mapped_note)."""
    raw_tokens: list[str] = []
    q = str(query or "").strip()
    if q:
        for part in re.split(r"[\s,，]+", q):
            if part.strip():
                raw_tokens.append(part.strip())
    for t in include_tags:
        if t.strip():
            raw_tokens.append(t.strip())
    for t in exclude_tags:
        clean = t.lstrip("-").strip()
        if clean:
            raw_tokens.append(f"-{clean}")

    out: list[str] = []
    seen: set[str] = set()
    mapped_pairs: list[str] = []
    for tok in raw_tokens:
        resolved, was_mapped = resolve_cjk_to_booru_tag(tok, timeout=timeout)
        if not resolved:
            continue
        k = resolved.lower()
        if k not in seen:
            seen.add(k)
            out.append(resolved)
            if was_mapped:
                mapped_pairs.append(f"{tok}→{resolved}")
    return out, (" · ".join(mapped_pairs))


def query_direct_booru(
    sub_source: str,
    query: str,
    *,
    include_tags: list[str],
    exclude_tags: list[str],
    order: str = "popular_d",
    mode: str = "safe",
    page: int = 1,
    limit: int = 60,
    timeout: float = 12.0,
) -> tuple[list[dict[str, Any]], str, str, str]:
    """Directly query Danbooru / Sankaku / Safebooru / Yande.re / Konachan public JSON APIs.

    Returns `(raw_artworks, engine_label, effective_tags_str, mapped_note)`.
    """
    tags_list, mapped_note = _translate_booru_tokens(query, include_tags, exclude_tags, timeout=min(timeout, 5.0))
    if not tags_list:
        return [], f"{sub_source.upper()}-DIRECT", "", mapped_note

    # Note: Danbooru anonymous search allows max 2 tags (including metatags like rating:/order:),
    # so keep primary tags concise when querying Danbooru directly and do extra filtering locally!
    lim = max(20, min(80, int(limit or 60)))
    page_num = max(1, int(page or 1))
    artworks: list[dict[str, Any]] = []

    if sub_source == "danbooru":
        pos_tags = [t for t in tags_list if not t.startswith("-")]
        q_tags = list(pos_tags[:1])
        if mode == "safe":
            q_tags.append("rating:g")
        elif mode == "r18":
            q_tags.append("rating:e")
        elif len(pos_tags) >= 2:
            q_tags.append(pos_tags[1])
        tag_str = " ".join(q_tags)
        qs = urllib.parse.urlencode({"tags": tag_str, "limit": str(lim), "page": str(page_num)})
        data = _booru_get_json(f"https://danbooru.donmai.us/posts.json?{qs}", timeout=timeout)
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            hi = str(p.get("large_file_url") or p.get("file_url") or "").strip()
            th = str(p.get("preview_file_url") or hi).strip()
            if not hi and not th:
                continue
            rating = str(p.get("rating") or "g").lower()
            tstr = str(p.get("tag_string") or "")
            artworks.append({
                "id": str(p.get("id") or ""),
                "source": "danbooru",
                "title": str(p.get("tag_string_character") or p.get("tag_string_copyright") or f"Danbooru #{p.get('id')}"),
                "userName": str(p.get("tag_string_artist") or ""),
                "thumbUrl": th,
                "largeUrl": hi,
                "tags": [t for t in tstr.split() if t][:32],
                "bookmarkCount": int(p.get("fav_count") or p.get("score") or 0),
                "xRestrict": 0 if rating in ("g", "s") else 1,
                "isAi": "ai-generated" in tstr or "ai_generated" in tstr,
                "width": int(p.get("image_width") or 0),
                "height": int(p.get("image_height") or 0),
                "createDate": str(p.get("created_at") or ""),
            })
        return artworks, "DANBOORU-DIRECT", tag_str, mapped_note

    if sub_source == "sankaku":
        q_tags = list(tags_list[:4])
        if mode == "safe" and not any(t.startswith("rating:") for t in q_tags):
            q_tags.append("rating:safe")
        elif mode == "r18" and not any(t.startswith("rating:") for t in q_tags):
            q_tags.append("rating:explicit")
        if order == "popular_d" and not any(t.startswith("order:") for t in q_tags):
            q_tags.append("order:popular")
        tag_str = " ".join(q_tags)
        qs = urllib.parse.urlencode({"tags": tag_str, "limit": str(min(40, lim)), "page": str(page_num)})
        res = _booru_get_json(f"https://sankakuapi.com/posts/keyset?{qs}", timeout=timeout)
        rows = res.get("data") if isinstance(res, dict) else (res if isinstance(res, list) else [])
        for p in rows or []:
            if not isinstance(p, dict):
                continue
            ftype = str(p.get("file_type") or "").lower()
            if ftype and not ftype.startswith("image/"):
                continue
            hi = str(p.get("sample_url") or p.get("file_url") or "").strip()
            prev = str(p.get("preview_url") or "").strip()
            # Prefer s.sankakucomplex.com signed image URLs when available; v.sankakucomplex.com often returns 403/HTML
            th = hi if ("s.sankakucomplex.com" in hi and "v.sankakucomplex.com" in prev) else (prev or hi)
            if not hi and not th:
                continue
            rating = str(p.get("rating") or "s").lower()
            tags_arr = [str(t.get("name") or "") for t in (p.get("tags") or []) if isinstance(t, dict) and t.get("name")]
            author_obj = p.get("author") if isinstance(p.get("author"), dict) else {}
            artworks.append({
                "id": str(p.get("id") or ""),
                "source": "sankaku",
                "title": f"Sankaku #{p.get('id') or ''}",
                "userName": str(author_obj.get("name") or ""),
                "thumbUrl": th,
                "largeUrl": hi,
                "tags": tags_arr[:32],
                "bookmarkCount": int(p.get("fav_count") or p.get("total_score") or 0),
                "xRestrict": 0 if rating == "s" else 1,
                "isAi": any("ai_generated" in t.lower() or "ai-generated" in t.lower() for t in tags_arr),
                "width": int(p.get("sample_width") or p.get("width") or 0),
                "height": int(p.get("sample_height") or p.get("height") or 0),
                "createDate": "",
            })
        return artworks, "SANKAKU-DIRECT", tag_str, mapped_note

    if sub_source == "safebooru":
        q_tags = [t for t in tags_list[:5] if not t.startswith("rating:")]
        tag_str = " ".join(q_tags)
        qs = urllib.parse.urlencode({
            "page": "dapi",
            "s": "post",
            "q": "index",
            "json": "1",
            "limit": str(min(60, lim)),
            "pid": str(max(0, page_num - 1)),
            "tags": tag_str,
        })
        data = _booru_get_json(f"https://safebooru.org/index.php?{qs}", timeout=timeout)
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            directory = str(p.get("directory") or "").strip()
            image = str(p.get("image") or "").strip()
            if not directory or not image:
                continue
            hi = f"https://safebooru.org/images/{directory}/{image}"
            sample = str(p.get("sample") or "")
            th = f"https://safebooru.org/samples/{directory}/sample_{image}" if sample == "1" else hi
            tstr = str(p.get("tags") or "")
            artworks.append({
                "id": str(p.get("id") or ""),
                "source": "safebooru",
                "title": f"Safebooru #{p.get('id') or ''}",
                "userName": str(p.get("owner") or ""),
                "thumbUrl": th,
                "largeUrl": hi,
                "tags": [t for t in tstr.split() if t][:32],
                "bookmarkCount": int(p.get("score") or 0),
                "xRestrict": 0,
                "isAi": "ai_generated" in tstr.lower() or "ai-generated" in tstr.lower(),
                "width": int(p.get("width") or 0),
                "height": int(p.get("height") or 0),
                "createDate": "",
            })
        return artworks, "SAFEBOORU-DIRECT", tag_str, mapped_note

    if sub_source in ("yandere", "konachan"):
        base_ep = "https://yande.re/post.json" if sub_source == "yandere" else "https://konachan.net/post.json"
        q_tags = list(tags_list[:4])
        if mode == "safe" and not any(t.startswith("rating:") for t in q_tags):
            q_tags.append("rating:s")
        elif mode == "r18" and not any(t.startswith("rating:") for t in q_tags):
            q_tags.append("rating:e")
        if order == "popular_d" and not any(t.startswith("order:") for t in q_tags):
            q_tags.append("order:score")
        tag_str = " ".join(q_tags)
        qs = urllib.parse.urlencode({"tags": tag_str, "limit": str(min(60, lim)), "page": str(page_num)})
        data = _booru_get_json(f"{base_ep}?{qs}", timeout=timeout)
        for p in data if isinstance(data, list) else []:
            if not isinstance(p, dict):
                continue
            hi = str(p.get("sample_url") or p.get("file_url") or "").strip()
            th = str(p.get("preview_url") or hi).strip()
            if hi.startswith("//"):
                hi = "https:" + hi
            if th.startswith("//"):
                th = "https:" + th
            if not hi and not th:
                continue
            rating = str(p.get("rating") or "s").lower()
            tstr = str(p.get("tags") or "")
            artworks.append({
                "id": str(p.get("id") or ""),
                "source": sub_source,
                "title": f"{sub_source.title()} #{p.get('id') or ''}",
                "userName": str(p.get("author") or ""),
                "thumbUrl": th,
                "largeUrl": hi,
                "tags": [t for t in tstr.split() if t][:32],
                "bookmarkCount": int(p.get("score") or 0),
                "xRestrict": 0 if rating == "s" else 1,
                "isAi": "ai_generated" in tstr.lower() or "ai-generated" in tstr.lower(),
                "width": int(p.get("sample_width") or p.get("width") or 0),
                "height": int(p.get("sample_height") or p.get("height") or 0),
                "createDate": "",
            })
        return artworks, f"{sub_source.upper()}-DIRECT", tag_str, mapped_note

    return [], "", "", mapped_note
