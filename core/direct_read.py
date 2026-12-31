"""AGY-Tavern v0.6.0 Direct-Read & Play-As-You-Distill Engine (pure Python stdlib).

Provides:
1. Zero-token chapter-boundary act slicing (`build_fast_act_slices`)
2. Zero-token spoiler-free foreshadowing radar (`scan_foreshadowing_radar`)
3. Act-level completed-grounding eviction (`evict_completed_act_grounding`)
4. Act-close live consolidation into dynamic chronicle lore (`consolidate_cleared_act_to_lore`)
5. Direct-read instant 4-piece world builder (`create_direct_read_world`)
6. Long-session early floor dossier archiver (`archive_early_floors_to_dossier`)
"""

from __future__ import annotations

import json
import re
import os
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import normalize_character_card, safe_id_path, slugify

_CN_SURNAME_CHARS = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    "戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐"
    "费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁"
    "杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍"
    "虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    "程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓"
    "牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙"
    "叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴郁胥能苍双"
    "闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍郤璩桑桂濮牛寿通边扈燕冀郏浦尚农"
    "温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘"
    "匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷辛阚那简饶空曾"
    "毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公司马欧阳夏侯诸葛慕容"
)
_CN_NAME_STOPWORDS = frozenset(
    {
        "一个", "这个", "那个", "什么", "怎么", "为什么", "不是", "没有", "已经", "自己",
        "他们", "她们", "我们", "你们", "大家", "现在", "时候", "地方", "事情", "问题",
        "世界", "时间", "知道", "觉得", "看着", "说道", "问道", "笑道", "听到", "看到",
        "但是", "不过", "虽然", "因为", "所以", "如果", "虽然", "而且", "还是", "或者",
        "突然", "立刻", "马上", "终于", "其实", "本来", "一直", "一定", "可能", "应该",
        "今天", "明天", "昨天", "晚上", "上午", "下午", "清晨", "凌晨", "夜里", "刚刚",
        "工作室", "办公室", "会议室", "休息室", "卫生间", "发布会", "电视台", "公司里",
        "所有人", "很多人", "一个人", "两个人", "三个人", "每个人", "年轻人", "老头子",
        "林总", "陈总", "王总", "张总", "李总", "刘总", "周总", "主任", "经理", "老师",
    }
)
_CN_NAME_LEAD = r"的了着过和与跟同向对给把被让叫唤问见看望找遇回离开说笑道喊称名为是在有从由朝冲拉牵抱拍听懂想记起认得"
_CN_NAME_TAIL_BAD = frozenset("的了呢吗吧啊哦嗯呀着过在地得和与及是就也都又还才把被让给向往从到于对为说问笑看听走来去上下前后左右大小多少里外中")
_CN_NAME_RE = re.compile(
    rf"(?:^|(?<![\u4e00-\u9fff])|(?<=[{_CN_NAME_LEAD}]))([{_CN_SURNAME_CHARS}][\u4e00-\u9fff]{{1,2}})(?=$|[^\u4e00-\u9fff]|[{_CN_NAME_LEAD}，。！？、：；“”‘’（）()…])"
)
_ACT_SOURCE_TAG_RE = re.compile(
    r"<act_source_grounding\s+act=\"([^\"]+)\">[\s\S]*?</act_source_grounding>",
    re.IGNORECASE,
)
_LEGACY_GROUNDING_BLOCK_RE = re.compile(
    r"【当前幕原著参考素材（第\d+[～\-~]\d+章[^】]*）】[\s\S]*?(?=\n【|\n</turn_context>|$)"
)
_NOVEL_CHAPTER_CACHE_LOCK = threading.Lock()
_NOVEL_CHAPTER_INDEX_CACHE: OrderedDict[str, tuple[tuple[int, int], int, list[dict[str, Any]]]] = OrderedDict()
_NOVEL_CHAPTER_CACHE_MAX_BOOKS = 8
_NOVEL_CHAPTER_CACHE_MAX_CHARS = 12_000_000

_PREFETCH_LOCK = threading.Lock()
_PREFETCH_STATE: dict[str, dict[str, Any]] = {}
_PREFETCH_COOLDOWN_UNTIL: dict[str, float] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_int(val: Any, default: int = 0) -> int:
    """Safely coerce numeric/string IDs, indices, and orders without crashing on string UIDs."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    s = str(val).strip()
    if not s:
        return default
    try:
        return int(s)
    except (TypeError, ValueError):
        try:
            return int(float(s))
        except (TypeError, ValueError):
            return default


def _save_character_file(store: Any, card: dict[str, Any]) -> None:
    with store._store_lock():
        store._write_json(safe_id_path(store.chars_dir, card["id"], ".json"), card)


def _save_lorebook_file(store: Any, book: dict[str, Any]) -> None:
    with store._store_lock():
        store._write_json(safe_id_path(store.lore_dir, book["id"], ".json"), book)


def _save_persona_file(store: Any, persona: dict[str, Any]) -> None:
    with store._store_lock():
        store._write_json(safe_id_path(store.personas_dir, persona["id"], ".json"), persona)


def _resolve_chapter_file(
    ch_dir_res: Path,
    novel_dir_res: Path,
    item: dict[str, Any],
    idx: int,
) -> Path | None:
    """Resolve a chapter text file safely within the novel directory."""
    rel_file = str(item.get("file") or "").strip()
    if rel_file:
        for base_dir in (ch_dir_res, novel_dir_res):
            try:
                cand = (base_dir / rel_file).resolve()
                if cand.is_relative_to(base_dir) and cand.is_file():
                    return cand
            except (OSError, ValueError):
                continue
    for fallback_name in (f"ch_{idx:04d}.txt", f"{idx:04d}.txt"):
        cand = (ch_dir_res / fallback_name).resolve()
        if cand.is_relative_to(ch_dir_res) and cand.is_file():
            return cand
    return None


def load_single_novel_chapter(
    root: Path,
    novel_id: str,
    index: int = 1,
    *,
    include_toc: bool = False,
) -> dict[str, Any]:
    """Load only a single chapter + metadata for lightweight mobile/desktop reading.

    Uses `safe_id_path` to block path traversal (raises ValueError on invalid novel_id,
    FileNotFoundError when the novel or chapter list does not exist).
    """
    nid = str(novel_id or "").strip()
    if not nid:
        raise ValueError("缺少 novel_id 参数")
    novels_dir = root / "data" / "novels"
    novel_dir = safe_id_path(novels_dir, nid, "")
    manifest_path = novel_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"未找到小说：{nid}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise FileNotFoundError(f"小说索引损坏：{nid}") from exc

    raw_items = [
        item
        for item in (manifest.get("chapters") or [])
        if isinstance(item, dict) and _safe_int(item.get("index"), 0) > 0
    ]
    if not raw_items:
        raise FileNotFoundError(f"该小说暂无可阅读章节：{nid}")

    idx_list = [_safe_int(item.get("index"), 0) for item in raw_items]
    req_idx = _safe_int(index, idx_list[0]) if index not in (None, "", 0) else idx_list[0]
    pos = 0
    if req_idx in idx_list:
        pos = idx_list.index(req_idx)
    elif req_idx < idx_list[0]:
        pos = 0
    elif req_idx > idx_list[-1]:
        pos = len(raw_items) - 1
    else:
        for i, v in enumerate(idx_list):
            if v >= req_idx:
                pos = i
                break

    item = raw_items[pos]
    actual_idx = _safe_int(item.get("index"), idx_list[pos])
    ch_dir_res = (novel_dir / "chapters").resolve()
    novel_dir_res = novel_dir.resolve()
    fp = _resolve_chapter_file(ch_dir_res, novel_dir_res, item, actual_idx)
    content = ""
    if fp is not None and fp.is_file():
        try:
            content = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""

    result: dict[str, Any] = {
        "novel_id": nid,
        "title": str(manifest.get("title") or nid).strip(),
        "total_chapters": len(raw_items),
        "index": actual_idx,
        "chapter_title": str(item.get("title") or f"第{actual_idx}章").strip(),
        "chars": _safe_int(item.get("chars"), 0) or len(re.sub(r"\s+", "", content)),
        "content": content,
        "prev_index": idx_list[pos - 1] if pos > 0 else None,
        "next_index": idx_list[pos + 1] if pos + 1 < len(raw_items) else None,
    }
    if include_toc:
        result["toc"] = [
            {
                "index": _safe_int(it.get("index"), 0),
                "title": str(it.get("title") or f"第{_safe_int(it.get('index'), 0)}章").strip(),
                "chars": _safe_int(it.get("chars"), 0),
            }
            for it in raw_items
        ]
    return result


def search_novel_text(
    root: Path,
    novel_id: str,
    query: str,
    *,
    limit: int = 40,
) -> dict[str, Any]:
    """Search keyword across all chapters of a local novel with safe path validation."""
    nid = str(novel_id or "").strip()
    q = str(query or "").strip()
    if not nid:
        raise ValueError("缺少 novel_id 参数")
    safe_id_path(root / "data" / "novels", nid, "")
    if not q:
        return {"novel_id": nid, "query": "", "matches": [], "total_matches": 0}
    manifest, chapters = _load_novel_chapters(root, nid)
    if manifest is None:
        raise FileNotFoundError(f"未找到小说：{nid}")
    q_low = q.lower()
    cap = max(1, min(_safe_int(limit, 40) or 40, 100))
    matches: list[dict[str, Any]] = []
    total_hits = 0
    for ch in chapters:
        idx = _safe_int(ch.get("index"), 0)
        title = str(ch.get("title") or f"第{idx}章").strip()
        text = str(ch.get("text") or "")
        low = text.lower()
        title_hit = q_low in title.lower()
        pos = low.find(q_low)
        if pos == -1 and not title_hit:
            continue
        cnt = low.count(q_low) + (1 if title_hit and pos == -1 else 0)
        total_hits += cnt
        if len(matches) < cap:
            if pos >= 0:
                s = max(0, pos - 28)
                e = min(len(text), pos + len(q) + 52)
                snippet = re.sub(r"\s+", " ", text[s:e]).strip()
                if s > 0:
                    snippet = "…" + snippet
                if e < len(text):
                    snippet = snippet + "…"
            else:
                snippet = re.sub(r"\s+", " ", text[:72]).strip()
            matches.append(
                {
                    "index": idx,
                    "title": title,
                    "snippet": snippet,
                    "count": cnt,
                    "chars": _safe_int(ch.get("chars"), 0) or len(text),
                }
            )
    return {
        "novel_id": nid,
        "query": q,
        "matches": matches,
        "total_matches": total_hits,
    }


def _load_novel_chapters(root: Path, novel_id: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Load novel manifest and ordered chapter texts from `data/novels/<novel_id>`."""
    novels_dir = root / "data" / "novels"
    try:
        novel_dir = safe_id_path(novels_dir, novel_id, "")
    except ValueError:
        return None, []
    manifest_path = novel_dir / "manifest.json"
    if not manifest_path.is_file():
        return None, []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None, []

    cache_key = f"{root.resolve()}::{novel_id}"
    ch_dir = novel_dir / "chapters"
    ch_sig = 0
    if ch_dir.is_dir():
        try:
            ch_sig = sum(p.stat().st_size for p in ch_dir.iterdir() if p.is_file())
        except OSError:
            ch_sig = 0
    mtime_sig = (int(manifest_path.stat().st_mtime_ns), ch_sig)
    with _NOVEL_CHAPTER_CACHE_LOCK:
        cached = _NOVEL_CHAPTER_INDEX_CACHE.get(cache_key)
        if cached and cached[0] == mtime_sig:
            _NOVEL_CHAPTER_INDEX_CACHE.move_to_end(cache_key)
            return manifest, cached[2]

    ch_dir_res = ch_dir.resolve()
    novel_dir_res = novel_dir.resolve()
    chapters: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    total_chars = 0
    for seq, item in enumerate(manifest.get("chapters") or [], start=1):
        if not isinstance(item, dict):
            continue
        idx = _safe_int(item.get("index"), 0)
        if idx <= 0:
            raw_cidx = item.get("chapter_index")
            if raw_cidx is not None and raw_cidx != "":
                idx = _safe_int(raw_cidx, -1) + 1
        if idx <= 0:
            idx = seq
        if idx in seen_indices:
            continue
        seen_indices.add(idx)
        fp = _resolve_chapter_file(ch_dir_res, novel_dir_res, item, idx)
        txt = ""
        if fp is not None and fp.is_file():
            try:
                txt = fp.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                txt = ""
        total_chars += len(txt)
        chapters.append(
            {
                "index": idx,
                "title": str(item.get("title") or f"第{idx}章").strip(),
                "chars": _safe_int(item.get("chars") or item.get("char_count"), 0) or len(txt),
                "text": txt,
            }
        )
    chapters.sort(key=lambda c: int(c["index"]))
    with _NOVEL_CHAPTER_CACHE_LOCK:
        _NOVEL_CHAPTER_INDEX_CACHE[cache_key] = (mtime_sig, total_chars, chapters)
        _NOVEL_CHAPTER_INDEX_CACHE.move_to_end(cache_key)
        cur_chars = sum(v[1] for v in _NOVEL_CHAPTER_INDEX_CACHE.values())
        while (
            len(_NOVEL_CHAPTER_INDEX_CACHE) > _NOVEL_CHAPTER_CACHE_MAX_BOOKS
            or (cur_chars > _NOVEL_CHAPTER_CACHE_MAX_CHARS and len(_NOVEL_CHAPTER_INDEX_CACHE) > 1)
        ):
            _, evicted = _NOVEL_CHAPTER_INDEX_CACHE.popitem(last=False)
            cur_chars -= evicted[1]
    return manifest, chapters


def build_fast_act_slices(
    chapters: list[dict[str, Any]],
    *,
    target_chars: int = 12000,
    max_chapters_per_act: int = 6,
    max_acts: int | None = 40,
    first_active: bool = True,
) -> list[dict[str, Any]]:
    """Pure-Python zero-token chapter-boundary act slicer for Direct-Read mode."""
    target = max(4000, min(20000, _safe_int(target_chars, 12000) or 12000))
    max_ch = max(1, min(15, _safe_int(max_chapters_per_act, 6) or 6))
    act_cap = _safe_int(max_acts, 0) if max_acts is not None else 0
    has_cap = act_cap > 0
    acts: list[dict[str, Any]] = []
    if not chapters:
        return acts

    buf: list[dict[str, Any]] = []
    buf_chars = 0

    def _flush() -> None:
        nonlocal buf, buf_chars
        if not buf:
            return
        s_idx = _safe_int(buf[0].get("index"), 0)
        e_idx = _safe_int(buf[-1].get("index"), s_idx)
        act_id = f"ch{s_idx:02d}_{e_idx:02d}" if s_idx != e_idx else f"ch{s_idx:02d}"
        first_title = re.sub(r"^第\s*[0-9零〇一二两三四五六七八九十百千]+\s*章[\s·:：\-—]*", "", buf[0]["title"]).strip()
        ch_span = f"第{s_idx}-{e_idx}章" if s_idx != e_idx else f"第{s_idx}章"
        title = f"{ch_span} · {first_title}" if first_title else f"{ch_span} · 剧情推进"
        titles_preview = " / ".join(c["title"] for c in buf[:4])
        opening_raw = str(buf[0].get("text") or "").strip()
        opening_snip = opening_raw[:420].rstrip() + ("……" if len(opening_raw) > 420 else "")
        is_first = first_active and (not acts)
        src_chs = [_safe_int(c.get("index"), 0) for c in buf if _safe_int(c.get("index"), 0) > 0]
        acts.append(
            {
                "id": act_id,
                "title": title,
                "goal": f"沿着原著 {ch_span} 核心脉络自由演绎，允许合理蝴蝶效应并推进至本幕自然收束。",
                "hints": f"覆盖章节：{titles_preview}（本幕合计约 {buf_chars} 字；新登场关键人物请顺手记入档案，换幕时自动沉淀活摘要）",
                "location": "原著场景",
                "time": ch_span,
                "opening": opening_snip if is_first else "",
                "status": "active" if is_first else "pending",
                "source_chapters": src_chs,
            }
        )
        buf = []
        buf_chars = 0

    for ch in chapters:
        c_len = _safe_int(ch.get("chars"), 0) or len(ch.get("text") or "")
        c_idx = _safe_int(ch.get("index"), 0)
        prev_idx = _safe_int(buf[-1].get("index"), 0) if buf else 0
        has_gap = bool(buf and c_idx > 0 and prev_idx > 0 and c_idx > prev_idx + 1)
        if buf and (has_gap or buf_chars + c_len > target or len(buf) >= max_ch):
            _flush()
            if has_cap and len(acts) >= act_cap:
                break
        buf.append(ch)
        buf_chars += c_len
    if buf and (not has_cap or len(acts) < act_cap):
        _flush()
    return acts


def _take_contiguous_chapters(chapters: list[dict[str, Any]], start_index: int) -> list[dict[str, Any]]:
    """Return the longest contiguous run of chapters starting at `start_index` (1-based)."""
    by_idx: dict[int, dict[str, Any]] = {}
    for ch in chapters:
        idx = _safe_int(ch.get("index"), 0)
        if idx > 0 and idx not in by_idx:
            by_idx[idx] = ch
    out: list[dict[str, Any]] = []
    expected = max(1, int(start_index))
    while expected in by_idx:
        out.append(by_idx[expected])
        expected += 1
    return out


def _sync_scenario_act_count_in_name(sc: dict[str, Any]) -> None:
    """Keep trailing `（N幕）` / `(N幕)` suffix in scenario name aligned with actual act count."""
    if not isinstance(sc, dict):
        return
    name = str(sc.get("name") or "")
    acts = sc.get("acts") or []
    if not name or not acts:
        return
    new_name = re.sub(r"([（(])\s*\d+\s*幕([）)])", lambda m: f"{m.group(1)}{len(acts)}幕{m.group(2)}", name)
    if new_name != name:
        sc["name"] = new_name


def _extract_act_max_chapter(act: dict[str, Any]) -> int:
    from .chapter_grounding import parse_act_chapter_range

    best = 0
    rng = parse_act_chapter_range(act)
    if rng:
        best = max(best, int(rng[1]))
    for key in ("chapter_end", "end_chapter", "ch_end"):
        val = _safe_int(act.get(key), 0)
        if val > best:
            best = val
    raw_chs = act.get("chapters")
    if isinstance(raw_chs, list):
        for item in raw_chs:
            if isinstance(item, dict):
                v = _safe_int(item.get("index"), 0)
                if v <= 0 and item.get("chapter_index") is not None:
                    v = _safe_int(item.get("chapter_index"), -1) + 1
            else:
                v = _safe_int(item, 0)
            if v > best:
                best = v
    return best


def get_scenario_coverage(root: str | Path, sc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Compute transparent chapter/act coverage metadata for direct-read & online-bridge scenarios."""
    if not isinstance(sc, dict):
        return None
    nid = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    acts = [a for a in (sc.get("acts") or []) if isinstance(a, dict)]
    if not nid and not sc.get("direct_read_mode"):
        return None

    root_path = Path(root)
    manifest: dict[str, Any] | None = None
    chapters: list[dict[str, Any]] = []
    if nid:
        manifest, chapters = _load_novel_chapters(root_path, nid)

    ready_chapters = len(chapters)
    is_online_bridge = bool(
        nid.startswith("rdr_")
        or (isinstance(manifest, dict) and (manifest.get("source_format") == "online_bridge" or manifest.get("book_id")))
    )
    book_id = str((manifest or {}).get("book_id") or "").strip()
    total_chapters = max(
        ready_chapters,
        _safe_int((manifest or {}).get("total_book_chapters"), 0),
        _safe_int((manifest or {}).get("chapter_count"), 0),
    )

    if is_online_bridge and book_id:
        try:
            from .reader_db import get_reader_db

            db = get_reader_db(root_path)
            bk = db.get_book(book_id)
            if isinstance(bk, dict):
                total_chapters = max(total_chapters, _safe_int(bk.get("total_chapters"), 0))
            db_ch_rows = db.list_chapters(book_id) or []
            total_chapters = max(total_chapters, len(db_ch_rows))
        except Exception:
            pass

    max_act_ch = max((_extract_act_max_chapter(a) for a in acts), default=0)
    sliced_until = max(_safe_int(sc.get("sliced_until_chapter"), 0), max_act_ch)
    max_ready_idx = max((_safe_int(c.get("index"), 0) for c in chapters), default=0)
    has_more_chapters = (sliced_until < max_ready_idx) or (total_chapters > ready_chapters)

    return {
        "novel_id": nid,
        "ready_chapters": ready_chapters,
        "total_chapters": max(total_chapters, ready_chapters),
        "act_count": len(acts),
        "sliced_until_chapter": sliced_until,
        "is_online_bridge": is_online_bridge,
        "book_id": book_id,
        "has_more_chapters": has_more_chapters,
        "has_more_acts": bool(sc.get("has_more_acts", False)) or has_more_chapters,
        "extend_warning": str(sc.get("last_extend_error") or "").strip(),
    }


def append_free_continue_act(
    store: Any,
    scenario_id_or_dict: str | dict[str, Any],
    *,
    title: str = "",
    goal: str = "",
    hints: str = "",
    location: str = "",
    time: str = "",
    activate: bool = True,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a single AI free-continuation act without overwriting existing acts."""
    is_str_input = isinstance(scenario_id_or_dict, str)
    if is_str_input:
        sc = store.get_scenario(str(scenario_id_or_dict).strip())
    elif isinstance(scenario_id_or_dict, dict):
        sc = scenario_id_or_dict
    else:
        raise ValueError("invalid scenario target")
    if not isinstance(sc, dict):
        raise ValueError("scenario not found")

    acts = [a for a in (sc.get("acts") or []) if isinstance(a, dict)]
    next_num = len(acts) + 1
    used_ids = {str(a.get("id") or "") for a in acts if a.get("id")}
    base_id = f"act_free_{next_num}"
    aid = base_id
    suffix = 2
    while aid in used_ids:
        aid = f"{base_id}_{suffix}"
        suffix += 1

    prev_title = str(acts[-1].get("title") or "").strip() if acts else ""
    clean_title = str(title or "").strip() or f"自由续幕 · 第{next_num}幕"
    clean_goal = str(goal or "").strip() or (
        f"承接「{prev_title}」之后的余波，按玩家当前选择与蝴蝶效应自由演进下一阶段主线。"
        if prev_title
        else "基于当前世界状态与玩家意志自由展开新一阶段剧情。"
    )
    hint_parts = [str(hints or "").strip()]
    if location and str(location).strip():
        hint_parts.append(f"地点：{str(location).strip()}")
    if time and str(time).strip():
        hint_parts.append(f"时间：{str(time).strip()}")
    clean_hints = " | ".join(p for p in hint_parts if p)

    has_active = any(a.get("status") == "active" for a in acts)
    status = "active" if (activate and not has_active) else "pending"

    new_act: dict[str, Any] = {
        "id": aid,
        "title": clean_title,
        "goal": clean_goal,
        "hints": clean_hints,
        "location": str(location or "").strip(),
        "time": str(time or "").strip(),
        "status": status,
        "source": "ai_continue",
        "free_continue": True,
        "micro_distilled": True,
    }
    acts.append(new_act)
    sc["acts"] = acts
    _sync_scenario_act_count_in_name(sc)
    sc["last_extend_source"] = "ai_continue"
    sc["last_extend_error"] = ""

    sc_id = str(sc.get("id") or (session.get("scenario_id") if isinstance(session, dict) else "") or "").strip()
    if is_str_input:
        if hasattr(store, "save_scenario"):
            store.save_scenario(sc)
    elif sc_id and hasattr(store, "get_scenario") and hasattr(store, "save_scenario"):
        try:
            with store._store_lock():
                disk_sc = store.get_scenario(sc_id)
                if isinstance(disk_sc, dict):
                    disk_acts = [a for a in (disk_sc.get("acts") or []) if isinstance(a, dict)]
                    if str(new_act["id"]) not in {str(a.get("id") or "") for a in disk_acts}:
                        disk_acts.append(dict(new_act))
                    disk_sc["acts"] = disk_acts
                    _sync_scenario_act_count_in_name(disk_sc)
                    store.save_scenario(disk_sc)
        except Exception:
            pass

    if isinstance(session, dict) and session.get("id") and hasattr(store, "save_session"):
        try:
            if isinstance(session.get("scenario"), dict):
                session["scenario"] = sc
            store.save_session(session)
        except Exception:
            pass

    return new_act


def extend_direct_read_acts(
    store: Any,
    scenario_id_or_dict: str | dict[str, Any],
    novel_id: str | None = None,
    batch_size: int = 40,
    *,
    target_chars_per_act: int | None = None,
    fetch_online: bool = True,
) -> list[dict[str, Any]]:
    """Lazily slice and append the next batch of acts for long Direct-Read novels.

    Supports either a scenario ID string or an in-memory scenario dict (e.g. `session['scenario']`).
    For online-bridge novels (`rdr_*`), automatically pulls subsequent cached (or lazily fetched)
    chapters from `reader.db` into `data/novels/rdr_*` before slicing new acts.
    Updates `acts`, `sliced_until_chapter`, and `has_more_acts`, persists to disk, and returns
    only the newly appended act list.
    """
    is_str_input = isinstance(scenario_id_or_dict, str)
    if is_str_input:
        sc = store.get_scenario(str(scenario_id_or_dict).strip())
    elif isinstance(scenario_id_or_dict, dict):
        sc = scenario_id_or_dict
    else:
        return []
    if not isinstance(sc, dict):
        return []

    nid = str(novel_id or sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not nid:
        return []

    manifest, chapters = _load_novel_chapters(store.root, nid)
    existing_acts = [a for a in (sc.get("acts") or []) if isinstance(a, dict)]
    max_act_ch = max((_extract_act_max_chapter(a) for a in existing_acts), default=0)
    cur_max_ch = max(_safe_int(sc.get("sliced_until_chapter"), 0), max_act_ch)
    max_novel_ch = max((_safe_int(c.get("index"), 0) for c in chapters), default=0)
    next_expected_ch = cur_max_ch + 1
    remaining = _take_contiguous_chapters(chapters, next_expected_ch)
    has_gap_ahead = bool(not remaining and any(_safe_int(c.get("index"), 0) > cur_max_ch for c in chapters))

    extend_source = "novel"
    bridge_warning = ""
    total_book_chapters = max(
        len(chapters),
        _safe_int((manifest or {}).get("total_book_chapters"), 0),
    )

    is_online_bridge = bool(
        nid.startswith("rdr_")
        or (isinstance(manifest, dict) and (manifest.get("source_format") == "online_bridge" or manifest.get("book_id")))
    )
    if not remaining and is_online_bridge:
        try:
            from .reader_bridge import extend_online_bridge_novel
            from .reader_db import get_reader_db

            db = get_reader_db(store.root)
            br_res = extend_online_bridge_novel(
                store.root,
                db,
                nid,
                after_one_based_index=cur_max_ch,
                batch_chapters=max(35, _safe_int(batch_size, 40)),
                fetch_online=fetch_online,
            )
            total_book_chapters = max(total_book_chapters, _safe_int(br_res.get("total_book_chapters"), 0))
            if br_res.get("warning"):
                bridge_warning = str(br_res["warning"])
            if _safe_int(br_res.get("added_chapters"), 0) > 0:
                extend_source = str(br_res.get("source") or "online_cache")
                manifest, chapters = _load_novel_chapters(store.root, nid)
                max_novel_ch = max((_safe_int(c.get("index"), 0) for c in chapters), default=0)
                remaining = _take_contiguous_chapters(chapters, next_expected_ch)
                has_gap_ahead = bool(not remaining and any(_safe_int(c.get("index"), 0) > cur_max_ch for c in chapters))
        except Exception as exc:
            bridge_warning = f"书源章节续补异常：{exc}"

    if not chapters:
        sc["has_more_acts"] = False
        sc["last_extend_error"] = bridge_warning or "未找到关联原著章节文件"
        return []

    if not remaining:
        # Never jump sliced_until_chapter across a missing chapter gap!
        sc["sliced_until_chapter"] = cur_max_ch
        still_more = bool(has_gap_ahead or (is_online_bridge and total_book_chapters > cur_max_ch))
        sc["has_more_acts"] = still_more
        if bridge_warning:
            sc["last_extend_error"] = bridge_warning
        elif has_gap_ahead or (is_online_bridge and total_book_chapters > cur_max_ch):
            sc["last_extend_error"] = (
                f"第 {next_expected_ch} 章尚未缓存（当前连续就绪至第 {cur_max_ch} 章），"
                "请先在阅读器离线缓存后续章节，或点击「✦ AI续写」自由推进"
            )
        else:
            sc["last_extend_error"] = ""
        if is_str_input and hasattr(store, "save_scenario"):
            store.save_scenario(sc)
        return []

    eff_batch = _safe_int(batch_size, 40)
    max_acts_arg: int | None = eff_batch if eff_batch > 0 else None
    t_chars = _safe_int(target_chars_per_act or sc.get("target_chars_per_act"), 12000) or 12000
    new_acts = build_fast_act_slices(
        remaining,
        target_chars=t_chars,
        max_acts=max_acts_arg,
        first_active=not bool(existing_acts),
    )
    if not new_acts:
        sc["sliced_until_chapter"] = max(cur_max_ch, max_novel_ch)
        sc["has_more_acts"] = bool(is_online_bridge and total_book_chapters > len(chapters))
        return []

    used_ids = {str(a.get("id") or "") for a in existing_acts if a.get("id")}
    for na in new_acts:
        if existing_acts:
            na["status"] = "pending"
            na["opening"] = ""
        base_aid = str(na.get("id") or "act")
        cand = base_aid
        suffix = 2
        while cand in used_ids:
            cand = f"{base_aid}_{suffix}"
            suffix += 1
        na["id"] = cand
        used_ids.add(cand)

    existing_acts.extend(new_acts)
    sc["acts"] = existing_acts
    _sync_scenario_act_count_in_name(sc)
    new_max_ch = max((_extract_act_max_chapter(a) for a in new_acts), default=cur_max_ch)
    sc["sliced_until_chapter"] = new_max_ch
    sc["has_more_acts"] = (new_max_ch < max_novel_ch) or bool(is_online_bridge and total_book_chapters > new_max_ch)
    sc["last_extend_source"] = extend_source
    sc["last_extend_error"] = ""

    # Persist back to disk scenario file without dropping existing statuses on live session dict
    if is_str_input:
        if hasattr(store, "save_scenario"):
            store.save_scenario(sc)
    else:
        sc_id = str(sc.get("id") or "").strip()
        if sc_id and hasattr(store, "get_scenario") and hasattr(store, "save_scenario"):
            try:
                with store._store_lock():
                    disk_sc = store.get_scenario(sc_id)
                    if isinstance(disk_sc, dict):
                        disk_acts = [a for a in (disk_sc.get("acts") or []) if isinstance(a, dict)]
                        disk_ids = {str(a.get("id") or "") for a in disk_acts}
                        for na in new_acts:
                            if str(na.get("id") or "") not in disk_ids:
                                disk_acts.append(dict(na))
                        disk_sc["acts"] = disk_acts
                        _sync_scenario_act_count_in_name(disk_sc)
                        disk_sc["sliced_until_chapter"] = sc["sliced_until_chapter"]
                        disk_sc["has_more_acts"] = sc["has_more_acts"]
                        store.save_scenario(disk_sc)
            except FileNotFoundError:
                pass
            except Exception:
                pass

    return new_acts


def scan_foreshadowing_radar(
    root: Path,
    novel_id: str,
    start_ch: int,
    end_ch: int,
    *,
    known_names: set[str] | None = None,
    min_future_hits: int = 12,
    min_future_chapters: int = 3,
    max_alerts: int = 5,
) -> list[dict[str, Any]]:
    """Zero-token, spoiler-free foreshadowing radar.

    Detects Chinese character names appearing in `start_ch..end_ch` (especially brief cameos)
    that recur frequently in later unread chapters, warning the director not to treat them
    as disposable one-off extras or kill them off casually.
    """
    _, chapters = _load_novel_chapters(root, novel_id)
    if not chapters:
        return []

    cur_texts = [c["text"] for c in chapters if start_ch <= c["index"] <= end_ch]
    future_chapters = [c for c in chapters if c["index"] > end_ch]
    if not cur_texts or not future_chapters:
        return []

    cur_blob = "\n".join(cur_texts)
    cur_counts: Counter[str] = Counter()
    for m in _CN_NAME_RE.finditer(cur_blob):
        cand = m.group(1)
        if cand in _CN_NAME_STOPWORDS or cand[-1] in _CN_NAME_TAIL_BAD:
            continue
        cur_counts[cand] += 1

    # Prioritize cameo / newly introduced names in current act (1..12 mentions) not already in core roster
    skip = {str(x).strip() for x in (known_names or set()) if str(x).strip()}
    candidates = [
        (name, cnt)
        for name, cnt in cur_counts.items()
        if 1 <= cnt <= 14 and name not in skip
    ]
    if not candidates:
        return []

    alerts: list[dict[str, Any]] = []
    for name, cur_cnt in candidates:
        fut_hits = 0
        fut_ch_cnt = 0
        first_fut_ch = 0
        for fc in future_chapters:
            c_txt = fc["text"]
            hits = c_txt.count(name)
            if hits > 0:
                fut_hits += hits
                fut_ch_cnt += 1
                if not first_fut_ch:
                    first_fut_ch = _safe_int(fc.get("index"), 0)
        if fut_hits >= min_future_hits and fut_ch_cnt >= min_future_chapters:
            alerts.append(
                {
                    "name": name,
                    "current_hits": cur_cnt,
                    "future_hits": fut_hits,
                    "future_chapters": fut_ch_cnt,
                    "next_return_ch": first_fut_ch,
                }
            )
    alerts.sort(key=lambda x: (-x["future_hits"], x["current_hits"]))
    return alerts[:max_alerts]


def evict_completed_act_grounding(api_content: str, *, active_act_id: str) -> str:
    """Strip completed acts' bulky original novel excerpts from historical messages while
    keeping the active act's grounding 100% verbatim for Prefix Caching."""
    raw = str(api_content or "")
    if not raw:
        return ""
    active_key = str(active_act_id or "").strip()

    # 1. Tagged blocks: `<act_source_grounding act="...">...</act_source_grounding>`
    def _replace_tagged(m: re.Match[str]) -> str:
        tag_act = str(m.group(1) or "").strip()
        if active_key and tag_act == active_key:
            return m.group(0)
        return f"【已通关幕（{tag_act}）原著原文已自动卸载，请严格以本幕沉淀摘要、关键事实与回忆卷宗为准】"

    if "<act_source_grounding" in raw:
        return _ACT_SOURCE_TAG_RE.sub(_replace_tagged, raw)

    # 2. Legacy untagged blocks: keep if this message belongs to the active act briefing
    if "【当前幕原著参考素材（第" in raw:
        if active_key and f"[ACT_BRIEFING:{active_key}:" in raw:
            return raw
        return _LEGACY_GROUNDING_BLOCK_RE.sub(
            "【已通关幕原著原文已自动卸载，请严格以记忆摘要与关键事实为准】",
            raw,
        )
    return raw


def consolidate_cleared_act_to_lore(
    store: Any,
    session: dict[str, Any],
    cleared_act: dict[str, Any],
    *,
    summary_update: str = "",
    facts_added: list[str] | None = None,
    discovered_npcs: list[str] | None = None,
    floor: int = 0,
) -> dict[str, Any] | None:
    """Persist a completed act's lived butterfly-effect summary + facts into a session chronicle lorebook."""
    if not isinstance(cleared_act, dict):
        return None
    act_id = str(cleared_act.get("id") or "").strip() or f"act_f{floor}"
    act_title = str(cleared_act.get("title") or act_id).strip()
    sess_id = str(session.get("id") or "session").strip()
    book_id = f"chronicle_{slugify(sess_id)}"

    try:
        book = store.get_lorebook(book_id)
    except Exception:
        book = {
            "id": book_id,
            "name": f"📜 活存档回忆录 · {sess_id[:28]}",
            "description": "换幕时自动沉淀的带玩家蝴蝶效应活摘要与卷宗，防长对话压缩忘细节。",
            "entries": [],
        }

    entries = list(book.get("entries") or [])
    # Build concise, high-density chronicle body
    lines = [f"【已通关幕：{act_title}（截至 F{floor}）】"]
    brief = str(summary_update or session.get("memory_summary") or "").strip()
    if brief:
        lines.append(f"- 实际演化摘要（含玩家蝴蝶效应）：{brief[:600]}")
    clean_facts = [str(f).strip() for f in (facts_added or []) if str(f).strip()]
    if clean_facts:
        lines.append("- 本幕关键事实：" + "；".join(clean_facts[:8]))
    clean_npcs = [str(n).strip() for n in (discovered_npcs or []) if str(n).strip()]
    if clean_npcs:
        lines.append("- 本幕新登场/变动人物：" + "、".join(clean_npcs[:10]))
    body = "\n".join(lines)

    # Trigger keys: act title chunks + newly discovered NPCs + location
    keys: list[str] = []
    for k in [act_title, str(cleared_act.get("location") or "").strip(), *clean_npcs]:
        k = k.strip()
        if len(k) >= 2 and k not in keys:
            keys.append(k)
    # Extract meaningful Chinese keywords from title
    for tok in re.findall(r"[\u4e00-\u9fff]{2,8}", act_title):
        if tok not in keys and not tok.startswith("第"):
            keys.append(tok)
    if not keys:
        keys = [act_title or act_id]

    comment = f"幕结活存档 · {act_title}"
    existing = next((e for e in entries if e.get("_act_id") == act_id), None)
    if existing:
        existing["content"] = body
        existing["keys"] = keys[:16]
        existing["enabled"] = True
        existing["updated_at"] = _now_iso()
    else:
        max_uid = max((_safe_int(e.get("uid"), 0) for e in entries if isinstance(e, dict)), default=0)
        entries.append(
            {
                "uid": max_uid + 1,
                "comment": comment,
                "keys": keys[:16],
                "content": body,
                "constant": False,
                "enabled": True,
                "order": 95,
                "sticky": 2,
                "_act_id": act_id,
                "updated_at": _now_iso(),
            }
        )
    book["entries"] = entries
    _save_lorebook_file(store, book)

    lb_ids = list(session.get("lorebook_ids") or [])
    if book_id not in lb_ids:
        lb_ids.append(book_id)
        session["lorebook_ids"] = lb_ids
    return {"lorebook_id": book_id, "entry_comment": comment, "keys": keys[:16]}


def create_direct_read_world(
    store: Any,
    novel_id: str,
    *,
    target_chars_per_act: int = 12000,
    player_role: str = "",
    protagonist_name: str = "",
    start_chapter: int = 1,
    auto_start: bool = False,
    extra_note: str = "",
    use_light_llm: bool = False,
    profile_id: str | None = None,
    build_agy_prompt: bool = False,
) -> dict[str, Any]:
    """Create a playable 4-piece AGY-Tavern world in Direct-Read mode:
    - `use_light_llm=False`: 0-Token instant build in <1s using pure Python slicing & quote mining.
    - `use_light_llm=True`: 10% ultra-light pre-distill (outline + anti-OOC core cast redlines only).
    - `start_chapter`: optional chapter index to jump into (e.g. from /m novel reader).
    - `auto_start`: immediately start a session positioned at `start_chapter`'s act.
    """
    from .chapter_grounding import parse_act_chapter_range
    from .novel_distill import (
        extract_character_dialogue_quotes,
        extract_json_object,
        format_mes_example_blocks,
    )

    manifest, chapters = _load_novel_chapters(store.root, novel_id)
    if not manifest or not chapters:
        raise ValueError(f"未找到小说或章节内容：{novel_id}")

    title = str(manifest.get("title") or novel_id).strip()
    req_start_ch = max(1, _safe_int(start_chapter, 1) or 1)
    base_slug = slugify(f"{novel_id}_dr")
    acts = build_fast_act_slices(chapters, target_chars=target_chars_per_act, max_acts=40)
    if not acts:
        raise ValueError("小说章节为空，无法生成极速直读分幕")

    # Locate the act covering `req_start_ch`; for very long novels where `req_start_ch`
    # falls beyond the initial 40-act cap, slice starting from `req_start_ch`.
    def _find_act_for_chapter(act_list: list[dict[str, Any]], ch_idx: int) -> dict[str, Any] | None:
        for a in act_list:
            span = parse_act_chapter_range(a)
            if span and span[0] <= ch_idx <= span[1]:
                return a
        return None

    start_act_obj = _find_act_for_chapter(acts, req_start_ch)
    if start_act_obj is None and req_start_ch > 1:
        tail_chapters = [c for c in chapters if _safe_int(c.get("index"), 0) >= req_start_ch]
        if tail_chapters:
            acts = build_fast_act_slices(tail_chapters, target_chars=target_chars_per_act, max_acts=40)
            start_act_obj = acts[0] if acts else None
            base_slug = slugify(f"{novel_id}_dr_ch{req_start_ch}")
    if start_act_obj is None:
        start_act_obj = acts[0]
    start_act_id = str(start_act_obj.get("id") or acts[0]["id"])
    target_ch_obj = next((c for c in chapters if _safe_int(c.get("index"), 0) == req_start_ch), chapters[0])
    max_novel_ch = max((_safe_int(c.get("index"), 0) for c in chapters), default=0)
    sliced_until_ch = max(
        (rng[1] for a in acts for rng in [parse_act_chapter_range(a)] if rng),
        default=_safe_int(target_ch_obj.get("index"), 1),
    )
    total_book_ch = max(len(chapters), _safe_int((manifest or {}).get("total_book_chapters"), 0))
    is_bridge_src = bool(novel_id.startswith("rdr_") or (manifest or {}).get("source_format") == "online_bridge")
    has_more_acts = (sliced_until_ch < max_novel_ch) or (is_bridge_src and total_book_ch > len(chapters))
    if req_start_ch > 1 and not str(start_act_obj.get("opening") or "").strip():
        raw_open = str(target_ch_obj.get("text") or "").strip()
        start_act_obj["opening"] = (
            raw_open[:420].rstrip() + ("……" if len(raw_open) > 420 else "")
            if raw_open
            else f"从《{title}》{target_ch_obj.get('title') or f'第{req_start_ch}章'}切入世界线……"
        )

    # Mine top recurring character names across the whole novel (zero token)
    name_counts: Counter[str] = Counter()
    for ch in chapters[:120]:
        for m in _CN_NAME_RE.finditer(ch["text"]):
            cand = m.group(1)
            if cand not in _CN_NAME_STOPWORDS and cand[-1] not in _CN_NAME_TAIL_BAD:
                name_counts[cand] += 1
    top_names = [n for n, c in name_counts.most_common(12) if c >= 5]

    world_rules = (
        f"本世界线采用 AGY-Tavern【⚡ 极速直读模式（边跑边蒸）】驱动《{title}》全书 {len(chapters)} 章。"
        "进入每一幕时引擎会自动注入当前幕原著完整原文以还原语感与事件节拍；"
        "请允许玩家制造合理蝴蝶效应，切勿用死剧本强行掰回；"
        "遇到新登场的重要 NPC 请及时记入图鉴档案，通关换幕时自动沉淀活摘要与关键事实。"
    )
    core_cast_notes = (
        "全书高频核心人物（防 OOC 焦点）：" + "、".join(top_names[:10])
        if top_names
        else "请忠实还原当前幕原著中登场人物的性格底色与说话语感。"
    )
    first_opening = str(start_act_obj.get("opening") or acts[0].get("opening") or f"《{title}》的故事缓缓拉开帷幕……")
    initial_choices = [
        "A. 顺着原著开局节拍切入现场，先观察周围局势与关键人物",
        "B. 主动出击打破常规，先试探眼前最有悬念的线索或角色",
        "C. 放慢节奏细细感受当下氛围，自由规划你的第一步行动",
    ]
    clean_protag = str(protagonist_name or "").strip()
    persona_name = clean_protag or (top_names[0] if top_names else f"《{title}》主角")
    persona_desc = (
        player_role.strip()
        or f"《{title}》世界线核心主角（{persona_name}），身处原著第{_safe_int(target_ch_obj.get('index'), 1)}章局势之中，允许按玩家意志自由推进命运与改写关键节点。"
    )
    preset_name = f"《{title}》· 原著语感文风"
    preset_sys = (
        f"你是《{title}》极速直读世界线的剧场导演与叙事者。"
        "每一幕都会附带对应原著完整原文作为语感与事件锚点；"
        "请深度贴合原著的叙事节奏、人物说话口癖、氛围质感与世界观逻辑，同时完全尊重玩家的选择与蝴蝶效应。"
    )
    preset_style = (
        "1. 紧贴当前幕注入的原著原文语感与镜头调度，自然还原人物微动作、语气停顿与生活气息，杜绝翻译腔与套路化网文水词。\n"
        "2. 对话自然克制有活人感，重点角色严格守住性格底色与后期伏笔红线，不把后期重戏人物当一次性路人草率打发。\n"
        "3. 充分接住玩家引发的蝴蝶效应，不拿死剧本强行掰回；推进至本幕自然收束节点时触发换幕并沉淀活摘要。"
    )
    llm_used = False
    book_anchor = ""

    if use_light_llm:
        from .llm_api import LLMApiManager, stream_llm_completion

        api_mgr = LLMApiManager(store)
        try:
            profile = api_mgr.resolve_role_client("extractor") if not profile_id else api_mgr.get_active_profile(profile_id)
        except Exception:
            profile = None
        if profile:
            toc_lines = [f"{c['index']}. {c['title']} ({c['chars']}字)" for c in chapters[:80]]
            sample_head = "\n\n".join(
                f"=== {c['title']} ===\n{c['text'][:1800]}" for c in chapters[:2]
            )
            sys_p = (
                "你是 AGY-Tavern 极速直读总纲师。只需输出一份极薄的防 OOC 总纲、专属主角人设与原著文风 JSON（不写逐章细纲，不写路人卡）。"
                "JSON 字符串内严禁出现未转义英文双引号 \"，台词请用中文引号 “”。"
            )
            usr_p = (
                f"小说：《{title}》（共 {len(chapters)} 章）\n"
                f"主角定位：{player_role or '按原著自然主角身份'}\n"
                f"额外要求：{extra_note or '无'}\n"
                f"全书高频人名参考：{', '.join(top_names[:12]) or '无'}\n"
                f"前80章目录：\n" + "\n".join(toc_lines) + "\n\n"
                f"开篇样张：\n{sample_head[:3600]}\n\n"
                "请只返回如下精简 JSON：\n"
                '{"book_anchor": "<=450字全书总基调+主角初始人设+世界观底线（后续每幕微蒸馏的统一锚点）", '
                '"world_rules": "300-600字世界观铁律与核心基调", '
                '"core_cast_redlines": [{"name": "核心角色名", "keys": ["角色名"], "redline": "性格底色、真实身份与长线伏笔红线"}], '
                '"protagonist": {"name": "主角名", "description": "80-180字主角身份、性格与初始处境"}, '
                '"writing_style": {"name": "原著专属文风名", "system_instructions": "100-220字导演定位与原著基调", "style_guidelines": "3条贴合原著的文笔/对白/节奏规范"}, '
                '"opening": "200-400字沉浸式开场白", '
                '"initial_choices": ["A. ...", "B. ...", "C. ..."]}'
            )
            try:
                run_profile = dict(profile)
                run_profile["max_tokens"] = max(2600, _safe_int(profile.get("max_tokens"), 2600) or 2600)
                run_profile["temperature"] = 0.4
                raw_resp = "".join(
                    stream_llm_completion(
                        run_profile,
                        sys_p,
                        [{"role": "user", "content": usr_p}],
                    )
                )
                parsed = extract_json_object(raw_resp)
                if parsed.get("book_anchor"):
                    book_anchor = str(parsed["book_anchor"]).strip()[:500]
                if parsed.get("world_rules"):
                    world_rules = str(parsed["world_rules"]).strip()
                if parsed.get("opening"):
                    first_opening = str(parsed["opening"]).strip()
                    acts[0]["opening"] = first_opening
                if isinstance(parsed.get("initial_choices"), list) and parsed["initial_choices"]:
                    initial_choices = [str(c).strip() for c in parsed["initial_choices"] if str(c).strip()][:4]
                redlines = parsed.get("core_cast_redlines")
                if isinstance(redlines, list) and redlines:
                    core_cast_notes = "\n".join(
                        f"- {r.get('name', '')}：{r.get('redline', '')}"
                        for r in redlines[:10]
                        if isinstance(r, dict) and r.get("name")
                    )
                prot = parsed.get("protagonist")
                if isinstance(prot, dict):
                    if str(prot.get("name") or "").strip():
                        persona_name = str(prot["name"]).strip()
                    if str(prot.get("description") or "").strip():
                        persona_desc = str(prot["description"]).strip()
                wstyle = parsed.get("writing_style")
                if isinstance(wstyle, dict):
                    if str(wstyle.get("name") or "").strip():
                        preset_name = str(wstyle["name"]).strip()
                    if str(wstyle.get("system_instructions") or "").strip():
                        preset_sys = str(wstyle["system_instructions"]).strip()
                    if str(wstyle.get("style_guidelines") or "").strip():
                        preset_style = str(wstyle["style_guidelines"]).strip()
                llm_used = True
            except Exception:
                # Gracefully fall back to pure zero-token build if light LLM fails
                llm_used = False

    if not book_anchor:
        anchor_parts = [
            f"《{title}》全书总基调与防OOC锚点（共{len(chapters)}章）。",
            f"主角初始定位：{player_role.strip() or '按原著自然主角身份切入'}。",
        ]
        if extra_note.strip():
            anchor_parts.append(f"玩家额外约定：{extra_note.strip()[:120]}。")
        anchor_parts.append(f"世界观底线：{world_rules[:180]}")
        if top_names:
            anchor_parts.append(f"核心人物焦点：{'、'.join(top_names[:8])}。")
        book_anchor = "\n".join(anchor_parts)[:500]

    # Zero-token original novel dialogue quote extraction for mes_example
    mes_blocks: list[str] = []
    if top_names:
        ch_texts = [c["text"] for c in chapters[: min(20, len(chapters))]]
        quotes = extract_character_dialogue_quotes(ch_texts, top_names[0], [top_names[0]], max_quotes=5)
        if quotes:
            mes_blocks.append(format_mes_example_blocks(quotes))

    char_id = f"{base_slug}_director"
    lore_id = f"{base_slug}_lore"
    scen_id = f"{base_slug}_main"
    persona_id = f"{base_slug}_protagonist"
    preset_id = f"{base_slug}_style"

    lore_entries: list[dict[str, Any]] = [
        {
            "uid": 1,
            "comment": f"《{title}》极速直读世界观与防 OOC 总纲（常驻）",
            "keys": [title],
            "content": world_rules + "\n\n" + core_cast_notes,
            "constant": True,
            "enabled": True,
            "order": 100,
        }
    ]
    # Preserve existing non-initial entries (e.g. micro-distilled or user-edited lore) when re-creating from another chapter
    try:
        existing_lore = store.get_lorebook(lore_id)
    except Exception:
        existing_lore = None
    if isinstance(existing_lore, dict) and isinstance(existing_lore.get("entries"), list):
        used_uids = {"1"}
        base_comment = lore_entries[0]["comment"]
        for old_e in existing_lore["entries"]:
            if not isinstance(old_e, dict):
                continue
            old_uid = str(old_e.get("uid", "")).strip()
            old_comment = str(old_e.get("comment") or "").strip()
            if old_uid == "1" or old_comment == base_comment:
                continue
            entry_copy = dict(old_e)
            if not old_uid or old_uid in used_uids:
                new_uid = f"kept_{len(lore_entries) + 1}"
                while new_uid in used_uids:
                    new_uid += "_"
                entry_copy["uid"] = new_uid
                used_uids.add(new_uid)
            else:
                used_uids.add(old_uid)
            lore_entries.append(entry_copy)
    lorebook = {
        "id": lore_id,
        "name": f"⚡ 《{title}》极速直读总纲",
        "description": f"AGY-Tavern 极速直读模式自动生成（覆盖全书 {len(chapters)} 章，共 {len(acts)} 幕）",
        "entries": lore_entries,
    }
    store.save_lorebook(lorebook) if hasattr(store, "save_lorebook") else _save_lorebook_file(store, lorebook)

    saved_preset = store.save_preset(
        {
            "id": preset_id,
            "name": preset_name,
            "system_instructions": preset_sys,
            "style_guidelines": preset_style,
        }
    )
    preset_id = saved_preset["id"]

    persona_obj = {
        "id": persona_id,
        "name": persona_name,
        "world": title,
        "description": persona_desc,
        "default_lorebooks": [lore_id],
        "default_preset": preset_id,
        "tags": ["极速直读", title],
    }
    _save_persona_file(store, persona_obj)

    char_card = normalize_character_card(
        {
            "name": f"《{title}》· 极速直读导演",
            "description": world_rules,
            "personality": core_cast_notes,
            "scenario": f"《{title}》全书极速直读世界线（边跑边蒸，支持自由蝴蝶效应）",
            "first_mes": first_opening,
            "alternate_greetings": [],
            "mes_example": "\n".join(mes_blocks),
            "system_prompt": "",
            "tags": ["极速直读", "边跑边蒸", title],
            "initial_choices": initial_choices,
        },
        card_id=char_id,
    )
    _save_character_file(store, char_card)

    scenario = {
        "id": scen_id,
        "name": f"⚡ 《{title}》极速直读（{len(acts)}幕）",
        "world": title,
        "description": f"极速直读模式：纯 Python 全书整章切幕（共 {len(chapters)} 章 → {len(acts)} 幕），进幕自动直喂原著原文、换幕自动卸载并实时沉淀活摘要，零剧透伏笔雷达全程护航。",
        "source_novel_id": novel_id,
        "source_novel": novel_id,
        "direct_read_mode": True,
        "target_chars_per_act": target_chars_per_act,
        "sliced_until_chapter": sliced_until_ch,
        "has_more_acts": has_more_acts,
        "book_anchor": book_anchor,
        "recommended_char": char_id,
        "recommended_persona": persona_id,
        "recommended_preset": preset_id,
        "recommended_lorebooks": [lore_id],
        "opening": first_opening,
        "initial_choices": initial_choices,
        "acts": acts,
    }
    store.save_scenario(scenario)
    coverage = get_scenario_coverage(store.root, scenario)

    result: dict[str, Any] = {
        "novel_id": novel_id,
        "title": title,
        "mode": "agy_light" if (build_agy_prompt and not llm_used) else ("light_llm" if llm_used else "zero_token"),
        "chapters_count": len(chapters),
        "total_book_chapters": (coverage or {}).get("total_chapters", len(chapters)),
        "acts_count": len(acts),
        "sliced_until_chapter": sliced_until_ch,
        "has_more_acts": has_more_acts,
        "coverage": coverage,
        "start_chapter": _safe_int(target_ch_obj.get("index"), 1),
        "start_act": start_act_id,
        "top_names": top_names[:10],
        "character_id": char_id,
        "lorebook_id": lore_id,
        "scenario_id": scen_id,
        "persona_id": persona_id,
        "preset_id": preset_id,
        "book_anchor": book_anchor,
    }

    if auto_start:
        sess = store.start_session(
            char_id=char_id,
            lorebook_ids=[lore_id],
            persona_id=persona_id,
            preset_id=preset_id,
            scenario_id=scen_id,
            start_act=start_act_id,
        )
        result["session_id"] = sess["id"]

    if build_agy_prompt:
        drafts_dir = store.data_dir / "drafts"
        drafts_dir.mkdir(parents=True, exist_ok=True)
        brief_path = drafts_dir / f"dr_light_{base_slug}.md"
        toc_text = "\n".join(f"- 第{c['index']}章：{c['title']}（{c['chars']}字）" for c in chapters[:120])
        sample_head = "\n\n".join(f"### {c['title']}\n{c['text'][:2200]}" for c in chapters[:2])
        brief_md = (
            f"# 《{title}》10% 超轻预蒸参考素材（共 {len(chapters)} 章 · 已自动切为 {len(acts)} 幕）\n\n"
            f"- 主角定位：{player_role or '按原著自然主角身份'}\n"
            f"- 额外偏好：{extra_note or '无'}\n"
            f"- 全书高频人名候选：{', '.join(top_names[:14]) or '无'}\n"
            f"- 目标角色卡：`data/characters/{char_id}.json`\n"
            f"- 目标总纲世界书：`data/lorebooks/{lore_id}.json`\n"
            f"- 目标极速直读剧本：`data/scenarios/{scen_id}.json`\n"
            f"- 目标主角人设卡：`data/personas/{persona_id}.json`\n"
            f"- 目标专属文风预设：`data/presets/{preset_id}.json`\n\n"
            f"## 章节目录（前 120 章）\n{toc_text}\n\n"
            f"## 开篇原著样张\n{sample_head}\n"
        )
        brief_path.write_text(brief_md, encoding="utf-8")
        result["brief_path"] = str(brief_path)
        result["agy_prompt"] = (
            f"请帮我为《{title}》完成【AGY-Tavern 10% 超轻预蒸（极速直读五件套精修）】！\n"
            f"全书 {len(chapters)} 章已由引擎自动切好 {len(acts)} 幕并建好完整五件套骨架：\n"
            f"- 精简目录与开篇样张已保存在：`{brief_path}`\n"
            f"- 请阅读该素材（无需逐章精蒸细纲，也无需给路人建卡），直接精修写入以下五个文件：\n"
            f"  1. `data/lorebooks/{lore_id}.json`：补全常驻世界观铁律总纲 + 核心主要角色的「性格底色与长线伏笔红线」词条；\n"
            f"  2. `data/personas/{persona_id}.json`：按原著精修主角 `name` 与 `description`（身份、性格、初始处境）；\n"
            f"  3. `data/presets/{preset_id}.json`：提炼贴合《{title}》原著文笔的 `name`、`system_instructions` 与 `style_guidelines`；\n"
            f"  4. `data/characters/{char_id}.json`：润色 `description`、`personality` 与 250~400 字沉浸式 `first_mes` 及 3 个风格各异的 `initial_choices`；\n"
            f"  5. `data/scenarios/{scen_id}.json`：同步更新首幕 `opening`、`initial_choices`，若目录中有更合理的事件边界也可微调各幕起止章 `id`/`title`（保留 `direct_read_mode: true`、`source_novel_id`、`recommended_persona`、`recommended_preset`）。"
        )
    return result


_INLINE_OOC_RE = re.compile(
    r"(?:\(\s*OOC\s*[:：][^)]*\)|（\s*OOC\s*[:：][^）]*）|\[\s*OOC\s*[:：][^\]]*\]|【\s*OOC\s*[:：][^】]*】)",
    re.IGNORECASE,
)
_PURE_OOC_HEAD_RE = re.compile(
    r"^\s*(?:[\(\[（【]\s*OOC\b|OOC\s*[:：]|/debug\b|/ooc\b|系统测试|重新生成|请重试|重写这一段)",
    re.IGNORECASE,
)


def _strip_ooc_text(text: str) -> str:
    return _INLINE_OOC_RE.sub("", str(text or "")).strip()


def _is_pure_ooc_or_debug(text: str) -> bool:
    s = str(text or "").strip()
    if not s:
        return True
    if _PURE_OOC_HEAD_RE.match(s):
        return True
    return not _strip_ooc_text(s)


def _try_llm_dossier_digest(
    store: Any,
    label: str,
    f_start: int,
    f_end: int,
    excerpt: str,
) -> tuple[str, list[str]]:
    """Call an auxiliary LLM outside store lock to build a causal, OOC-free dossier digest."""
    if not excerpt.strip():
        return ("", [])
    from core.llm_api import LLMApiManager, stream_llm_completion

    api_mgr = LLMApiManager(store)
    profile = None
    for role in ("extractor", "summarizer"):
        try:
            cand = api_mgr.resolve_role_client(role)
            if isinstance(cand, dict) and (cand.get("api_key") or cand.get("base_url")):
                profile = cand
                break
        except Exception:
            continue
    if profile is None:
        try:
            cand = api_mgr.get_active_profile()
            if isinstance(cand, dict) and (cand.get("api_key") or cand.get("base_url")):
                profile = cand
        except Exception:
            profile = None
    if not isinstance(profile, dict) or (not profile.get("api_key") and not profile.get("base_url")):
        return ("", [])

    run_p = dict(profile)
    run_p["temperature"] = 0.25
    run_p["max_tokens"] = 1200
    run_p["timeout"] = min(35, int(run_p.get("timeout") or 35))
    if str(run_p.get("provider") or "openai_compat").lower() in ("openai_compat", "gemini", "anthropic"):
        run_p["reasoning_effort"] = "none"

    sys_prompt = (
        "你是 AGY-Tavern 的剧情卷宗归档助手。请根据给定的旧楼层对话摘录，提炼一份高信息密度、客观准确的剧情纪要。"
        "必须包含：因果结果、关键抉择、人物关系变化与未解悬念；严禁收录 OOC、调试指令、报错或重Roll闲聊。"
        '只输出严格 JSON：{"summary":"...","keywords":["准确实体/人名/地点/事件词"]}'
    )
    usr_prompt = f"卷宗：{label}（F{f_start}~F{f_end}）\n对话摘录：\n{excerpt[:9000]}"
    raw = "".join(
        stream_llm_completion(
            run_p,
            sys_prompt,
            [{"role": "user", "content": usr_prompt}],
        )
    )
    parsed = extract_json_object(raw)
    if not isinstance(parsed, dict):
        return ("", [])
    summary = str(parsed.get("summary") or "").strip()
    raw_kw = parsed.get("keywords") or []
    keywords = [str(k).strip() for k in raw_kw if str(k).strip()] if isinstance(raw_kw, list) else []
    return (summary, keywords)


def archive_early_floors_to_dossier(
    store: Any,
    session_id: str | None = None,
    *,
    keep_recent: int = 40,
    dossier_title: str = "",
    use_llm: bool = True,
) -> dict[str, Any]:
    """Archive early floors of a long session into a compact Chronicle Dossier lorebook entry
    and mark those nodes with `archived_dossier_id` so the UI can collapse them without deleting any data."""
    # Phase 1: snapshot candidate nodes under lock (never hold lock across LLM calls)
    with store._store_lock():
        sid = store.resolve_session_id(session_id=session_id)
        if not sid:
            raise ValueError("当前没有激活的会话")
        session = store.get_session(sid)
        if not session:
            raise ValueError("当前没有激活的会话")
        nodes = session.get("nodes") or {}
        ab = session.get("active_branch") or "main"
        head_id = (session.get("branches") or {}).get(ab)
        if not head_id or head_id not in nodes:
            raise ValueError("会话分支为空，无法归档")

        chain: list[dict[str, Any]] = []
        cur = head_id
        seen: set[str] = set()
        while cur and cur in nodes and cur not in seen:
            seen.add(cur)
            chain.append(nodes[cur])
            cur = nodes[cur].get("parent")
        chain.reverse()

        keep_n = max(1, _safe_int(keep_recent, 40) or 40)
        if keep_n >= len(chain):
            raise ValueError(f"当前分支共 {len(chain)} 楼，保留最近 {keep_n} 楼后暂无需要归档的早期楼层")

        candidates = [n for n in chain[:-keep_n] if not n.get("archived_dossier_id") and _safe_int(n.get("floor"), 0) > 0]
        if not candidates:
            raise ValueError("可归档的早期楼层均已归档进卷宗啦")

        candidate_ids = [str(n.get("id") or "") for n in candidates if n.get("id")]
        f_start = _safe_int(candidates[0].get("floor"), 1) or 1
        f_end = _safe_int(candidates[-1].get("floor"), f_start) or f_start
        dossier_id = f"dossier_f{f_start}_f{f_end}"
        label = dossier_title.strip() or f"剧情卷宗 F{f_start}～F{f_end}"

        digest_lines = [f"【{label}（共归档 {len(candidates)} 楼）】"]
        llm_excerpt_lines: list[str] = []
        key_pool: Counter[str] = Counter()
        for n in candidates:
            fl = _safe_int(n.get("floor"), 0)
            role = n.get("role")
            swipes = n.get("swipes") or []
            act = _safe_int(n.get("active_swipe"), 0)
            raw_txt = str(swipes[act] if 0 <= act < len(swipes) else "").strip()
            if _is_pure_ooc_or_debug(raw_txt):
                continue
            txt = _strip_ooc_text(raw_txt)
            ntitle = str(n.get("title") or "").strip()
            if role == "user":
                snip = txt.replace("\n", " ")[:90]
                if snip:
                    digest_lines.append(f"- F{fl} [玩家] {snip}")
                llm_excerpt_lines.append(f"F{fl} [玩家] {txt[:260]}")
            else:
                lead = ntitle or txt.replace("\n", " ")[:110]
                if lead:
                    digest_lines.append(f"- F{fl} [剧情] {lead}")
                llm_excerpt_lines.append(f"F{fl} [剧情] {txt[:480]}")
                for m in _CN_NAME_RE.finditer(txt[:400]):
                    cand = m.group(1)
                    if cand not in _CN_NAME_STOPWORDS and cand[-1] not in _CN_NAME_TAIL_BAD:
                        key_pool[cand] += 1

    # Phase 2: optional LLM structured digest (lock-free)
    summary_mode = "local"
    llm_summary = ""
    llm_keywords: list[str] = []
    if use_llm and llm_excerpt_lines:
        try:
            llm_summary, llm_keywords = _try_llm_dossier_digest(
                store,
                label,
                f_start,
                f_end,
                "\n".join(llm_excerpt_lines),
            )
            if llm_summary:
                summary_mode = "llm"
        except Exception:
            summary_mode = "local"

    if summary_mode == "llm":
        body = f"【{label}（共归档 {len(candidate_ids)} 楼 · AI因果纪要）】\n{llm_summary}"
        if len(body) > 3600:
            body = body[:3600] + "\n……（原楼层完整保留于存档，可随时展开查看）"
        merged_keys = list(dict.fromkeys([label, f"F{f_start}-F{f_end}"] + llm_keywords + [k for k, _ in key_pool.most_common(6)]))
    else:
        body = "\n".join(digest_lines)
        if len(body) > 3600:
            step = max(1, len(digest_lines) // 36)
            sampled = [digest_lines[0]] + digest_lines[1::step]
            body = "\n".join(sampled)[:3600] + "\n……（原楼层完整保留于存档，可随时展开查看）"
        merged_keys = [label, f"F{f_start}-F{f_end}"] + [k for k, _ in key_pool.most_common(10)]

    # Phase 3: persist lorebook entry and archive flags under lock
    with store._store_lock():
        session = store.get_session(sid)
        if not session:
            raise ValueError("当前没有激活的会话")
        nodes = session.get("nodes") or {}
        id_set = set(candidate_ids)
        targets = [nodes[nid] for nid in id_set if nid in nodes and not nodes[nid].get("archived_dossier_id")]
        if not targets:
            raise ValueError("可归档的早期楼层均已归档进卷宗啦")

        sess_id = str(session.get("id") or "session")
        book_id = f"chronicle_{slugify(sess_id)}"
        try:
            book = store.get_lorebook(book_id)
        except Exception:
            book = {
                "id": book_id,
                "name": f"📜 活存档回忆录 · {sess_id[:28]}",
                "description": "换幕自动沉淀的活摘要与早期楼层卷宗归档。",
                "entries": [],
            }
        entries = list(book.get("entries") or [])
        existing_entry = next(
            (e for e in entries if isinstance(e, dict) and e.get("_dossier_id") == dossier_id),
            None,
        )
        if existing_entry is not None:
            existing_entry.update(
                {
                    "comment": f"📚 {label}",
                    "keys": merged_keys[:14],
                    "content": body,
                    "enabled": True,
                    "summary_mode": summary_mode,
                    "updated_at": _now_iso(),
                }
            )
        else:
            max_uid = max((_safe_int(e.get("uid"), 0) for e in entries if isinstance(e, dict)), default=0)
            entries.append(
                {
                    "uid": max_uid + 1,
                    "comment": f"📚 {label}",
                    "keys": merged_keys[:14],
                    "content": body,
                    "constant": False,
                    "enabled": True,
                    "order": 90,
                    "sticky": 1,
                    "_dossier_id": dossier_id,
                    "summary_mode": summary_mode,
                    "updated_at": _now_iso(),
                }
            )
        book["entries"] = entries
        store._write_json(safe_id_path(store.lore_dir, book["id"], ".json"), book)

        for n in targets:
            n["archived_dossier_id"] = dossier_id
            n["archived_dossier_label"] = label

        lb_ids = list(session.get("lorebook_ids") or [])
        if book_id not in lb_ids:
            lb_ids.append(book_id)
            session["lorebook_ids"] = lb_ids

        prev_auto_floor = _safe_int(session.get("last_auto_summary_floor"), -1)
        if f_end > prev_auto_floor:
            session["last_auto_summary_floor"] = f_end

        dossiers = list(session.get("archived_dossiers") or [])
        existing_dossier = next(
            (d for d in dossiers if isinstance(d, dict) and d.get("id") == dossier_id),
            None,
        )
        dossier_record = {
            "id": dossier_id,
            "label": label,
            "floor_start": f_start,
            "floor_end": f_end,
            "count": len(targets),
            "lorebook_id": book_id,
            "summary_mode": summary_mode,
            "created_at": _now_iso(),
        }
        if existing_dossier is not None:
            existing_dossier.update(dossier_record)
        else:
            dossiers.append(dossier_record)
        session["archived_dossiers"] = dossiers
        store.save_session(session)

        return {
            "dossier_id": dossier_id,
            "label": label,
            "floor_start": f_start,
            "floor_end": f_end,
            "archived_count": len(targets),
            "kept_recent": keep_n,
            "lorebook_id": book_id,
            "summary_mode": summary_mode,
        }

def _build_default_book_anchor(scenario: dict[str, Any], session: dict[str, Any]) -> str:
    existing = str(scenario.get("book_anchor") or "").strip()
    if existing:
        return existing[:500]
    world = str(scenario.get("world") or scenario.get("name") or "未命名世界").strip()
    desc = str(scenario.get("description") or "").strip()
    pp = session.get("player_profile") if isinstance(session.get("player_profile"), dict) else {}
    p_name = str(pp.get("name") or "").strip()
    p_bio = str(pp.get("bio") or pp.get("identity") or "").strip()
    parts = [f"《{world}》全书总基调与世界观锚点。"]
    if p_name or p_bio:
        parts.append(f"主角初始人设：{p_name} {p_bio[:120]}".strip())
    if desc:
        parts.append(f"世界观底线：{desc[:260]}")
    return "\n".join(parts)[:500]


def _collect_butterfly_effects(session: dict[str, Any], store: Any = None) -> str:
    """Summarize established player facts, character status/relationship changes, and summary."""
    lines: list[str] = []
    mem = session.get("memory") if isinstance(session.get("memory"), dict) else {}
    summary = str(session.get("memory_summary") or mem.get("summary") or "").strip()
    if summary:
        lines.append(f"- 剧情摘要：{summary[:500]}")
    inject_limit = 20
    if store is not None and hasattr(store, "get_memory_settings"):
        try:
            inject_limit = max(0, int(store.get_memory_settings(session).get("key_facts_inject_limit", 20)))
        except Exception:
            inject_limit = 20
    elif isinstance(session, dict) and session.get("key_facts_inject_limit") is not None:
        try:
            inject_limit = max(0, int(session["key_facts_inject_limit"]))
        except (TypeError, ValueError):
            inject_limit = 20
    raw_facts = session.get("key_facts")
    if not isinstance(raw_facts, list) or not raw_facts:
        raw_facts = mem.get("facts") or []
    facts: list[str] = []
    for item in raw_facts:
        if isinstance(item, dict):
            ft = str(item.get("text") or item.get("fact") or "").strip()
        else:
            ft = str(item or "").strip()
        if ft:
            facts.append(ft)
    if facts and inject_limit > 0:
        lines.append("- 已发生关键事实（必须严格遵守）：")
        for f in facts[-inject_limit:]:
            lines.append(f"  * {f}")
    entities = session.get("entities") if isinstance(session.get("entities"), dict) else {}
    rel_lines: list[str] = []
    for ent in list(entities.values())[:24]:
        if not isinstance(ent, dict):
            continue
        name = str(ent.get("name") or "").strip()
        if not name:
            continue
        status = str(ent.get("status") or "").strip()
        rel = str(ent.get("relationship") or ent.get("attitude") or "").strip()
        aff = ent.get("affection")
        bits = [b for b in (status, rel, f"好感{aff}" if aff not in (None, "") else "") if b]
        if bits:
            rel_lines.append(f"{name}（{' / '.join(bits)}）")
    if rel_lines:
        lines.append("- 当前已登场角色状态/关系：" + "；".join(rel_lines[:15]))
    return "\n".join(lines) if lines else "暂无显著蝴蝶效应（按原著初始世界线正常推进）。"


def _parse_micro_distill_json(raw_text: str) -> dict[str, Any]:
    """Parse structured JSON using core.novel_distill._loads_tolerant_json."""
    from .novel_distill import _loads_tolerant_json

    cleaned = str(raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```\s*$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    candidate = cleaned[start : end + 1] if (start >= 0 and end > start) else cleaned
    parsed = _loads_tolerant_json(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("微蒸馏返回内容不是合法 JSON 对象")
    return parsed


def _upsert_lorebook_ops(
    store: Any,
    session: dict[str, Any],
    scenario: dict[str, Any],
    lore_ops: list[dict[str, Any]],
    *,
    act_title: str,
) -> dict[str, Any]:
    """Upsert keyword-triggered lore entries into the scenario's dedicated lorebook (never constant)."""
    if not lore_ops:
        return {"lorebook_id": "", "added": 0, "updated": 0}

    book_id = ""
    rec_lbs = scenario.get("recommended_lorebooks") or []
    if isinstance(rec_lbs, list) and rec_lbs:
        book_id = str(rec_lbs[0]).strip()
    if not book_id:
        for lid in (session.get("lorebook_ids") or []):
            lid_s = str(lid).strip()
            if lid_s and not lid_s.startswith("chronicle_"):
                book_id = lid_s
                break
    if not book_id:
        sc_id = str(scenario.get("id") or session.get("id") or "direct_read")
        book_id = slugify(f"{sc_id}_lore")

    book: dict[str, Any] | None = None
    try:
        book = store.get_lorebook(book_id)
    except Exception:
        book = None
    if not isinstance(book, dict):
        world_name = str(scenario.get("world") or scenario.get("name") or "极速直读").strip()
        book = {
            "id": book_id,
            "name": f"⚡ 《{world_name}》极速直读世界书",
            "description": "AGY-Tavern 边玩边蒸单幕微蒸馏自动沉淀世界书（关键词触发，保障高缓存命中率）",
            "entries": [],
        }

    entries = list(book.get("entries") or [])
    max_uid = max([_safe_int(e.get("uid"), 0) for e in entries if isinstance(e, dict)] or [0])
    cat_order = {"rule": 95, "faction": 85, "char": 80, "item": 75}
    added = 0
    updated = 0
    skipped_constant = 0

    for item in lore_ops:
        if not isinstance(item, dict):
            continue
        op = str(item.get("op") or "add").strip().lower()
        comment = str(item.get("comment") or "").strip()
        content = str(item.get("content") or "").strip()
        cat = str(item.get("category") or "char").strip().lower()
        raw_keys = item.get("keys")
        if isinstance(raw_keys, str):
            keys = [k.strip() for k in re.split(r"[,，、;；\n]+", raw_keys) if k.strip()]
        elif isinstance(raw_keys, list):
            keys = [str(k).strip() for k in raw_keys if str(k).strip()]
        else:
            keys = []
        if not comment and keys:
            comment = keys[0]
        if not comment or not content:
            continue
        if not keys:
            keys = [comment]
        keys = list(dict.fromkeys(keys))[:12]
        primary_key = keys[0].lower()
        comment_low = comment.lower()

        # Match existing entry by comment or primary key
        match_idx = -1
        for idx, e in enumerate(entries):
            if not isinstance(e, dict):
                continue
            ec = str(e.get("comment") or "").strip().lower()
            ek = [str(k).strip().lower() for k in (e.get("keys") or []) if str(k).strip()]
            if ec == comment_low or (primary_key and ek and ek[0] == primary_key):
                match_idx = idx
                break

        if match_idx >= 0:
            target = dict(entries[match_idx])
            # #4: Never update or overwrite constant entries (protects Prefix Cache static prefix)
            if bool(target.get("constant")):
                skipped_constant += 1
                continue
            # Update in-place (prevents duplicate fighting entries even if model emitted op="add")
            old_keys = [str(k).strip() for k in (target.get("keys") or []) if str(k).strip()]
            merged_keys = list(dict.fromkeys(old_keys + keys))[:16]
            old_content = str(target.get("content") or "").strip()
            if content not in old_content:
                if op == "update" and len(content) >= len(old_content) * 0.6:
                    target["content"] = content
                else:
                    target["content"] = f"{old_content}\n[{act_title}更新] {content}" if old_content else content
            target["keys"] = merged_keys
            target["enabled"] = True
            # Never force-upgrade a keyword entry to constant (preserves 97%+ prefix cache)
            if "constant" not in target:
                target["constant"] = False
            entries[match_idx] = target
            updated += 1
        else:
            max_uid += 1
            entries.append(
                {
                    "uid": max_uid,
                    "comment": comment,
                    "keys": keys,
                    "content": content,
                    "constant": False,
                    "enabled": True,
                    "order": cat_order.get(cat, 80),
                    "category": cat,
                    "source_act": act_title,
                }
            )
            added += 1

    book["entries"] = entries
    store.save_lorebook(book) if hasattr(store, "save_lorebook") else _save_lorebook_file(store, book)

    lb_ids = list(session.get("lorebook_ids") or [])
    if book_id not in lb_ids:
        lb_ids.append(book_id)
        session["lorebook_ids"] = lb_ids
    return {"lorebook_id": book_id, "added": added, "updated": updated, "skipped_constant": skipped_constant}


def make_distill_task_key(novel_id: str, session_id: str, act_idx: int) -> str:
    """Canonical deduplication key for per-act background pre-distillation."""
    return f"distill:{str(novel_id or '').strip()}:{str(session_id or '').strip()}:{int(act_idx)}"


_PENDING_ACT_LOCK = threading.RLock()


def _pending_act_file_path(root: Path, novel_id: str, act_idx: int, session_id: str = "") -> Path:
    novel_dir = safe_id_path(root / "data" / "novels", str(novel_id or "").strip(), "")
    sid = str(session_id or "").strip()
    if sid:
        sess_dir = safe_id_path(novel_dir / "pending_acts", sid, "")
        return sess_dir / f"act_{int(act_idx)}.json"
    return novel_dir / "pending_acts" / f"act_{int(act_idx)}.json"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        tmp_path.write_text(data, encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_pending_act_payload(
    root: Path,
    novel_id: str,
    act_idx: int,
    session_id: str = "",
) -> dict[str, Any] | None:
    sid = str(session_id or "").strip()
    with _PENDING_ACT_LOCK:
        candidates: list[tuple[Path, bool]] = []
        if sid:
            try:
                candidates.append((_pending_act_file_path(root, novel_id, act_idx, session_id=sid), False))
            except ValueError:
                pass
        try:
            candidates.append((_pending_act_file_path(root, novel_id, act_idx, session_id=""), bool(sid)))
        except ValueError:
            pass
        for fp, is_legacy in candidates:
            if not fp.is_file():
                continue
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                if is_legacy:
                    owner = str(raw.get("session_id") or "").strip()
                    if owner and owner != sid:
                        continue
                return raw
            except Exception:
                continue
    return None


def _is_pending_act_valid(payload: dict[str, Any] | None, *, act_id: str = "") -> bool:
    if not isinstance(payload, dict):
        return False
    if str(payload.get("status") or "").strip().lower() != "ready":
        return False
    if not isinstance(payload.get("act_patch"), dict):
        return False
    want_id = str(act_id or "").strip()
    have_id = str(payload.get("act_id") or "").strip()
    if want_id and have_id and want_id != have_id:
        return False
    return True


def _is_rate_limit_or_timeout_error(exc: Exception) -> bool:
    msg = str(exc or "").lower()
    markers = (
        "429",
        "rate limit",
        "ratelimit",
        "too many requests",
        "quota",
        "限流",
        "频率",
        "timeout",
        "timed out",
        "read timeout",
        "connect timeout",
        "503",
        "502",
    )
    return isinstance(exc, TimeoutError) or any(m in msg for m in markers)


def _get_cooldown_remaining(novel_id: str) -> float:
    now = time.time()
    with _PREFETCH_LOCK:
        until = max(
            float(_PREFETCH_COOLDOWN_UNTIL.get(str(novel_id or ""), 0.0)),
            float(_PREFETCH_COOLDOWN_UNTIL.get("__global__", 0.0)),
        )
    return max(0.0, until - now)


def _set_prefetch_cooldown(novel_id: str, cooldown_sec: int) -> float:
    sec = max(0, int(cooldown_sec or 0))
    if sec <= 0:
        return 0.0
    until = time.time() + sec
    with _PREFETCH_LOCK:
        if novel_id:
            _PREFETCH_COOLDOWN_UNTIL[str(novel_id)] = max(
                float(_PREFETCH_COOLDOWN_UNTIL.get(str(novel_id), 0.0)),
                until,
            )
        _PREFETCH_COOLDOWN_UNTIL["__global__"] = max(
            float(_PREFETCH_COOLDOWN_UNTIL.get("__global__", 0.0)),
            until,
        )
    return until


def _update_prefetch_state(task_key: str, **fields: Any) -> None:
    if not task_key:
        return
    with _PREFETCH_LOCK:
        cur = dict(_PREFETCH_STATE.get(task_key) or {})
        cur.update(fields)
        cur["updated_at"] = time.time()
        _PREFETCH_STATE[task_key] = cur


def _collect_lore_index_lines(store: Any, sc: dict[str, Any], session: dict[str, Any]) -> list[str]:
    lore_index_lines: list[str] = []
    lb_candidates = list(
        dict.fromkeys(
            [str(x) for x in (sc.get("recommended_lorebooks") or []) if x]
            + [str(x) for x in (session.get("lorebook_ids") or []) if x]
        )
    )
    for lid in lb_candidates[:4]:
        try:
            lb = store.get_lorebook(lid)
        except Exception:
            lb = None
        if not isinstance(lb, dict):
            continue
        for ent in (lb.get("entries") or [])[:80]:
            if not isinstance(ent, dict):
                continue
            cm = str(ent.get("comment") or "").strip()
            ks = [str(k).strip() for k in (ent.get("keys") or []) if str(k).strip()][:6]
            if cm or ks:
                lore_index_lines.append(f"- {cm or ks[0]}（关键词：{', '.join(ks)}）")
    return lore_index_lines[:60]


def _extract_act_chapters_text(
    store: Any,
    novel_id: str,
    acts: list[dict[str, Any]],
    target_act: dict[str, Any],
    target_idx: int,
) -> tuple[str, str]:
    from .chapter_grounding import parse_act_chapter_range

    _, chapters = _load_novel_chapters(store.root, novel_id)
    if not chapters:
        return "", f"未找到原著章节内容：{novel_id}"

    ch_map = {_safe_int(c.get("index"), 0): c for c in chapters}
    src_idxs = [n for n in (_safe_int(i, 0) for i in (target_act.get("source_chapters") or [])) if n > 0]
    if not src_idxs:
        parsed_rng = parse_act_chapter_range(target_act)
        if parsed_rng:
            src_idxs = list(range(parsed_rng[0], parsed_rng[1] + 1))
    if src_idxs:
        act_chapters = [ch_map[i] for i in src_idxs if i in ch_map]
    else:
        act_chapters = []
    if not act_chapters:
        per = max(1, len(chapters) // max(1, len(acts)))
        st_i = target_idx * per
        act_chapters = chapters[st_i : st_i + per] or chapters[:2]

    act_raw_text = "\n\n".join(f"=== 第{c['index']}章 {c['title']} ===\n{c['text']}" for c in act_chapters)
    if len(act_raw_text) > 28000:
        act_raw_text = act_raw_text[:28000] + "\n……（本幕原著过长，后半段已截断）"
    return act_raw_text, ""


def _apply_act_patch_to_dict(act_dict: dict[str, Any], act_patch: dict[str, Any]) -> None:
    if act_patch.get("title"):
        act_dict["title"] = str(act_patch["title"]).strip()
    if act_patch.get("goal"):
        act_dict["goal"] = str(act_patch["goal"]).strip()
    if act_patch.get("key_beats"):
        act_dict["key_beats"] = [str(b).strip() for b in act_patch["key_beats"] if str(b).strip()][:5]
    if act_patch.get("ending_condition"):
        act_dict["ending_condition"] = str(act_patch["ending_condition"]).strip()
    if act_patch.get("butterfly_notes"):
        act_dict["butterfly_notes"] = str(act_patch["butterfly_notes"]).strip()
    act_dict["micro_distilled"] = True
    act_dict["micro_distilled_at"] = _now_iso()
    act_dict["micro_distill_status"] = "ok"
    act_dict.pop("micro_distill_error", None)


def pre_distill_act_to_pending(
    store: Any,
    session_id: str,
    act_idx: int,
    *,
    profile_id: str = "",
    force: bool = False,
    ctx: Any = None,
) -> dict[str, Any]:
    """Background Spoiler-Guard pre-distillation for a future act `act_idx`.

    Strictly isolates output in `data/novels/<novel_id>/pending_acts/act_<idx>.json` and
    NEVER mutates active `session['scenario']['acts']` or active lorebooks.
    Silently degrades on 429/rate-limit/network errors without interrupting gameplay.
    """
    from .chapter_grounding import resolve_source_novel_id
    from .llm_api import LLMApiManager, stream_llm_completion
    from .session import get_distill_prefetch_config

    sid = store.resolve_session_id(session_id=session_id)
    if not sid:
        return {"ok": False, "status": "failed", "error": "当前没有激活的会话"}
    session = store.get_session(sid)
    if not isinstance(session, dict):
        return {"ok": False, "status": "failed", "error": "会话不存在"}
    sc = session.get("scenario")
    if not isinstance(sc, dict) or not isinstance(sc.get("acts"), list):
        return {"ok": False, "status": "failed", "error": "当前会话未绑定分幕剧本"}
    acts = sc["acts"]
    idx = int(act_idx)
    if idx < 0 or idx >= len(acts) or not isinstance(acts[idx], dict):
        return {"ok": False, "status": "failed", "error": f"无效的幕次下标：{idx}"}

    target_act = acts[idx]
    aid = str(target_act.get("id") or f"act_{idx + 1}")
    atitle = str(target_act.get("title") or aid)
    sc_id = str(session.get("scenario_id") or sc.get("id") or "").strip()
    novel_id = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not novel_id:
        novel_id = resolve_source_novel_id(store.root, sc, scenario_id=sc_id) or ""
    if not novel_id:
        return {"ok": False, "status": "failed", "act_id": aid, "act_idx": idx, "error": "当前剧本未绑定原著小说"}

    task_key = make_distill_task_key(novel_id, sid, idx)
    cfg = get_distill_prefetch_config(store, session)

    if target_act.get("micro_distilled") and not force:
        _update_prefetch_state(task_key, status="ready", error="", act_id=aid, act_idx=idx)
        res = {"ok": True, "skipped": True, "status": "ready", "act_id": aid, "act_idx": idx, "task_key": task_key}
        if ctx is not None:
            ctx.emit({"type": "done", **res})
        return res

    existing_pending = _read_pending_act_payload(store.root, novel_id, idx, session_id=sid)
    if not force and _is_pending_act_valid(existing_pending, act_id=aid):
        _update_prefetch_state(task_key, status="ready", error="", act_id=aid, act_idx=idx)
        res = {
            "ok": True,
            "skipped": True,
            "already_pending": True,
            "status": "ready",
            "act_id": aid,
            "act_idx": idx,
            "task_key": task_key,
        }
        if ctx is not None:
            ctx.emit({"type": "done", **res})
        return res

    if not force:
        rem = _get_cooldown_remaining(novel_id)
        if rem > 0:
            _update_prefetch_state(task_key, status="cooldown", retry_after=round(rem, 1), act_id=aid, act_idx=idx)
            res = {
                "ok": False,
                "status": "cooldown",
                "retry_after": round(rem, 1),
                "act_id": aid,
                "act_idx": idx,
                "task_key": task_key,
                "error": f"预蒸馏处于限流冷却期（剩余 {int(rem)} 秒）",
            }
            if ctx is not None:
                ctx.emit({"type": "error", **res})
            return res

    act_raw_text, ch_err = _extract_act_chapters_text(store, novel_id, acts, target_act, idx)
    if ch_err:
        _update_prefetch_state(task_key, status="failed", error=ch_err, act_id=aid, act_idx=idx)
        res = {"ok": False, "status": "failed", "act_id": aid, "act_idx": idx, "task_key": task_key, "error": ch_err}
        if ctx is not None:
            ctx.emit({"type": "error", **res})
        return res

    # Spoiler Guard: only read established base canon anchors (book_anchor + existing lorebook titles/keys)
    book_anchor = _build_default_book_anchor(sc, session)
    lore_index_lines = _collect_lore_index_lines(store, sc, session)
    lore_index_txt = "\n".join(lore_index_lines) if lore_index_lines else "（暂无已有世界书词条）"
    base_canon_anchors = {
        "book_anchor": book_anchor,
        "lore_index": lore_index_lines,
    }

    api_mgr = LLMApiManager(store)
    try:
        profile = api_mgr.resolve_role_client("extractor") if not profile_id else api_mgr.get_active_profile(profile_id)
    except Exception:
        profile = None
    if not profile or not str(profile.get("model") or "").strip():
        err_msg = "未配置可用 API 模型，跳过后台预蒸馏"
        _update_prefetch_state(task_key, status="failed", error=err_msg, act_id=aid, act_idx=idx)
        res = {"ok": False, "status": "failed", "act_id": aid, "act_idx": idx, "task_key": task_key, "error": err_msg}
        if ctx is not None:
            ctx.emit({"type": "error", **res})
        return res

    _update_prefetch_state(
        task_key,
        status="running",
        error="",
        act_id=aid,
        act_idx=idx,
        task_id=getattr(ctx, "task_id", "") if ctx is not None else "",
    )
    if ctx is not None:
        ctx.emit(
            {
                "type": "status",
                "status": "running",
                "act_id": aid,
                "act_idx": idx,
                "act_title": atitle,
                "task_key": task_key,
                "message": f"正在后台预蒸馏「{atitle}」…",
            }
        )

    sys_prompt = (
        "你是 AGY-Tavern 后台预蒸馏导演。你的任务是将即将到达的下一幕原著正文提炼为结构化单幕导演补丁与增量世界书操作。\n"
        "硬性规则：\n"
        "1. 严格保持防剧透隔离：只提炼本幕覆盖章节内的信息，严禁提前剧透本幕之后章节的底牌或结局。\n"
        "2. 对照【已有世界书标题与关键词清单】，若某角色/势力/设定已存在且本幕有新进展，使用 op=\"update\" 并沿用原 comment 标题合并更新；全新重要设定用 op=\"add\"，不收录路人杂鱼。\n"
        "3. 只输出一个合法 JSON 对象，字符串内严禁出现未转义英文双引号 \"，台词请用中文引号 “”。"
    )
    user_prompt = (
        f"【全书总基调与锚点（<=500字）】\n{book_anchor}\n\n"
        f"【目标预蒸馏幕】{atitle}（id={aid}，act_idx={idx}）\n\n"
        f"【当前世界书已有词条标题与关键词清单（仅标题，防重复新增）】\n{lore_index_txt}\n\n"
        f"【本幕原著章节原文】\n{act_raw_text}\n\n"
        "请只返回如下结构 JSON：\n"
        "{\n"
        '  "act_patch": {\n'
        '    "title": "精炼本幕标题",\n'
        '    "goal": "本幕核心游玩目标",\n'
        '    "key_beats": ["关键节拍1", "关键节拍2", "关键节拍3"],\n'
        '    "ending_condition": "进入下一幕的自然触发/通关条件",\n'
        '    "butterfly_notes": "预蒸馏阶段填写无"\n'
        "  },\n"
        '  "lore_ops": [\n'
        '    {"op": "add", "comment": "词条标题", "keys": ["主关键词", "别名"], "content": "截至本幕的精炼设定/人物状态（禁剧透后续）", "category": "char"}\n'
        "  ]\n"
        "}"
    )

    try:
        run_profile = dict(profile)
        run_profile["max_tokens"] = max(2400, _safe_int(profile.get("max_tokens"), 4096) or 4096)
        run_profile["temperature"] = 0.35
        run_profile["timeout"] = min(_safe_int(profile.get("timeout"), 90) or 90, 90)
        chunks: list[str] = []
        for delta in stream_llm_completion(
            run_profile,
            sys_prompt,
            [{"role": "user", "content": user_prompt}],
        ):
            if ctx is not None and ctx.is_cancelled():
                _update_prefetch_state(task_key, status="cancelled", error="已取消", act_id=aid, act_idx=idx)
                return {"ok": False, "status": "cancelled", "act_id": aid, "act_idx": idx, "task_key": task_key}
            if delta:
                chunks.append(delta)
                if ctx is not None:
                    ctx.emit({"type": "delta", "text": delta})
        parsed = _parse_micro_distill_json("".join(chunks))
    except Exception as exc:
        is_rl = _is_rate_limit_or_timeout_error(exc)
        retry_after = 0.0
        if is_rl:
            cd_sec = int(cfg.get("cooldown_sec_on_rate_limit", 30) or 30)
            _set_prefetch_cooldown(novel_id, cd_sec)
            retry_after = float(cd_sec)
        err_str = str(exc)[:240]
        _update_prefetch_state(
            task_key,
            status="failed",
            error=err_str,
            retry_after=retry_after,
            act_id=aid,
            act_idx=idx,
        )
        res = {
            "ok": False,
            "status": "failed",
            "rate_limited": is_rl,
            "retry_after": retry_after,
            "act_id": aid,
            "act_idx": idx,
            "task_key": task_key,
            "error": err_str,
        }
        if ctx is not None:
            ctx.emit({"type": "error", **res})
        return res

    raw_patch = parsed.get("act_patch") if isinstance(parsed.get("act_patch"), dict) else {}
    raw_ops = parsed.get("lore_ops") if isinstance(parsed.get("lore_ops"), list) else []
    clean_beats = [str(b).strip() for b in (raw_patch.get("key_beats") or []) if str(b).strip()][:5]
    act_patch = {
        "title": str(raw_patch.get("title") or atitle).strip() or atitle,
        "goal": str(raw_patch.get("goal") or target_act.get("goal") or "").strip(),
        "key_beats": clean_beats,
        "ending_condition": str(raw_patch.get("ending_condition") or "").strip(),
        "butterfly_notes": str(raw_patch.get("butterfly_notes") or "").strip(),
    }
    clean_lore_ops = [dict(op) for op in raw_ops if isinstance(op, dict)]
    source_tag = "direct_read" if bool(sc.get("direct_read_mode")) else "workshop"

    pending_payload: dict[str, Any] = {
        "schema_version": 1,
        "novel_id": novel_id,
        "session_id": sid,
        "scenario_id": sc_id,
        "act_idx": idx,
        "act_id": aid,
        "status": "ready",
        "act_patch": act_patch,
        "lore_ops": clean_lore_ops,
        "base_canon_anchors": base_canon_anchors,
        "created_at": _now_iso(),
        "source": source_tag,
    }
    try:
        with _PENDING_ACT_LOCK:
            pending_path = _pending_act_file_path(store.root, novel_id, idx, session_id=sid)
            _atomic_write_json(pending_path, pending_payload)
    except Exception as exc:
        err_str = f"写入隔离预蒸馏文件失败：{exc}"[:240]
        _update_prefetch_state(task_key, status="failed", error=err_str, act_id=aid, act_idx=idx)
        res = {"ok": False, "status": "failed", "act_id": aid, "act_idx": idx, "task_key": task_key, "error": err_str}
        if ctx is not None:
            ctx.emit({"type": "error", **res})
        return res

    _update_prefetch_state(task_key, status="ready", error="", retry_after=0.0, act_id=aid, act_idx=idx)
    done_res = {
        "ok": True,
        "status": "ready",
        "act_id": aid,
        "act_idx": idx,
        "act_title": act_patch["title"],
        "task_key": task_key,
        "pending_path": str(pending_path),
        "source": source_tag,
    }
    if ctx is not None:
        ctx.emit({"type": "done", **done_res})
    return done_res


def commit_pending_act_if_ready(
    store: Any,
    session: dict[str, Any],
    act_idx: int,
) -> dict[str, Any] | None:
    """Atomically commit a ready Spoiler-Guard pending act into the live session, disk scenario, and lorebook."""
    from .chapter_grounding import resolve_source_novel_id

    if not isinstance(session, dict):
        return None
    sc = session.get("scenario")
    if not isinstance(sc, dict) or not isinstance(sc.get("acts"), list):
        return None
    acts = sc["acts"]
    idx = int(act_idx)
    if idx < 0 or idx >= len(acts) or not isinstance(acts[idx], dict):
        return None

    target_act = acts[idx]
    aid = str(target_act.get("id") or f"act_{idx + 1}")
    sid = str(session.get("id") or "").strip()
    sc_id = str(session.get("scenario_id") or sc.get("id") or "").strip()
    novel_id = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not novel_id:
        novel_id = resolve_source_novel_id(store.root, sc, scenario_id=sc_id) or ""
    if not novel_id:
        return None

    payload = _read_pending_act_payload(store.root, novel_id, idx, session_id=sid)
    if not _is_pending_act_valid(payload, act_id=aid):
        return None
    assert payload is not None

    raw_patch = payload.get("act_patch") if isinstance(payload.get("act_patch"), dict) else {}
    raw_ops = payload.get("lore_ops") if isinstance(payload.get("lore_ops"), list) else []
    atitle = str(target_act.get("title") or aid)
    clean_beats = [str(b).strip() for b in (raw_patch.get("key_beats") or []) if str(b).strip()][:5]
    act_patch = {
        "title": str(raw_patch.get("title") or atitle).strip() or atitle,
        "goal": str(raw_patch.get("goal") or target_act.get("goal") or "").strip(),
        "key_beats": clean_beats,
        "ending_condition": str(raw_patch.get("ending_condition") or "").strip(),
        "butterfly_notes": str(raw_patch.get("butterfly_notes") or "").strip(),
    }

    anchors = payload.get("base_canon_anchors") if isinstance(payload.get("base_canon_anchors"), dict) else {}
    book_anchor = str(anchors.get("book_anchor") or "").strip()

    with store._store_lock():
        if book_anchor and not sc.get("book_anchor"):
            sc["book_anchor"] = book_anchor
        _apply_act_patch_to_dict(target_act, act_patch)

        lore_res = _upsert_lorebook_ops(
            store,
            session,
            sc,
            raw_ops,
            act_title=act_patch["title"],
        )

        persisted_scenario = False
        if sc_id and hasattr(store, "get_scenario") and hasattr(store, "save_scenario"):
            try:
                disk_sc = store.get_scenario(sc_id)
                if isinstance(disk_sc, dict):
                    if book_anchor and not disk_sc.get("book_anchor"):
                        disk_sc["book_anchor"] = book_anchor
                    disk_acts = disk_sc.get("acts") or []
                    matched_disk = False
                    for da in disk_acts:
                        if isinstance(da, dict) and str(da.get("id") or "") == aid:
                            _apply_act_patch_to_dict(da, act_patch)
                            matched_disk = True
                            break
                    if not matched_disk and 0 <= idx < len(disk_acts) and isinstance(disk_acts[idx], dict):
                        _apply_act_patch_to_dict(disk_acts[idx], act_patch)
                    store.save_scenario(disk_sc)
                    persisted_scenario = True
            except Exception:
                persisted_scenario = False

        try:
            with _PENDING_ACT_LOCK:
                pending_path = _pending_act_file_path(store.root, novel_id, idx, session_id=sid)
                pending_path.unlink(missing_ok=True)
                if sid:
                    legacy_path = _pending_act_file_path(store.root, novel_id, idx, session_id="")
                    if legacy_path.is_file():
                        try:
                            legacy_raw = json.loads(legacy_path.read_text(encoding="utf-8"))
                            owner = str((legacy_raw or {}).get("session_id") or "").strip() if isinstance(legacy_raw, dict) else ""
                            if not owner or owner == sid:
                                legacy_path.unlink(missing_ok=True)
                        except Exception:
                            pass
        except Exception:
            pass

    task_key = make_distill_task_key(novel_id, sid, idx)
    _update_prefetch_state(task_key, status="committed", error="", retry_after=0.0, act_id=aid, act_idx=idx)
    return {
        "ok": True,
        "committed": True,
        "from_pending": True,
        "fallback": False,
        "act_id": aid,
        "act_idx": idx,
        "act_title": act_patch["title"],
        "act_patch": act_patch,
        "lore_ops_applied": lore_res,
        "persisted_scenario": persisted_scenario,
    }


def trigger_act_prefetch(
    store: Any,
    session_id: str | None = None,
    *,
    act_idx: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Idempotently schedule background pre-distillation for upcoming acts via TASK_MANAGER."""
    from .chapter_grounding import resolve_source_novel_id
    from .session import get_distill_prefetch_config
    from .task_manager import TASK_MANAGER

    sid = store.resolve_session_id(session_id=session_id)
    if not sid:
        return {"ok": False, "applicable": False, "all_distilled": False, "enabled": False, "lookahead_steps": 0, "novel_id": "", "current_act_idx": -1, "items": [], "error": "当前没有激活的会话"}
    session = store.get_session(sid)
    if not isinstance(session, dict):
        return {"ok": False, "applicable": False, "all_distilled": False, "enabled": False, "lookahead_steps": 0, "novel_id": "", "current_act_idx": -1, "items": [], "error": "会话不存在"}
    sc = session.get("scenario")
    if not isinstance(sc, dict) or not isinstance(sc.get("acts"), list) or not sc["acts"]:
        return {"ok": True, "applicable": False, "all_distilled": False, "enabled": False, "lookahead_steps": 0, "novel_id": "", "current_act_idx": -1, "items": []}

    cfg = get_distill_prefetch_config(store, session)
    acts = sc["acts"]
    cur_idx = next((i for i, a in enumerate(acts) if isinstance(a, dict) and a.get("status") == "active"), 0)
    if not sc.get("direct_read_mode"):
        return {
            "ok": True,
            "applicable": False,
            "all_distilled": False,
            "enabled": bool(cfg["enabled"]),
            "lookahead_steps": int(cfg["lookahead_steps"]),
            "config": cfg,
            "cached_count": 0,
            "total_acts": len(acts),
            "novel_id": "",
            "current_act_idx": cur_idx,
            "items": [],
        }

    later_acts = [a for a in acts[cur_idx + 1 :] if isinstance(a, dict)]
    all_distilled = (not bool(sc.get("has_more_acts"))) and all(bool(a.get("micro_distilled")) for a in later_acts)

    sc_id = str(session.get("scenario_id") or sc.get("id") or "").strip()
    novel_id = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not novel_id:
        novel_id = resolve_source_novel_id(store.root, sc, scenario_id=sc_id) or ""

    if not novel_id or not cfg["enabled"]:
        return {
            "ok": True,
            "applicable": bool(novel_id),
            "all_distilled": all_distilled if novel_id else False,
            "enabled": bool(cfg["enabled"]),
            "lookahead_steps": int(cfg["lookahead_steps"]),
            "config": cfg,
            "cached_count": 0,
            "total_acts": len(acts),
            "novel_id": novel_id,
            "current_act_idx": cur_idx,
            "items": [],
        }

    if act_idx is not None:
        t_idx = int(act_idx)
        target_indices = [t_idx] if 0 <= t_idx < len(acts) else []
    else:
        steps = int(cfg["lookahead_steps"])
        if steps <= 0:
            return {
                "ok": True,
                "applicable": True,
                "all_distilled": all_distilled,
                "enabled": True,
                "lookahead_steps": 0,
                "config": cfg,
                "cached_count": 0,
                "total_acts": len(acts),
                "novel_id": novel_id,
                "current_act_idx": cur_idx,
                "items": [],
            }
        target_indices = list(range(cur_idx + 1, min(len(acts), cur_idx + 1 + steps)))

    items: list[dict[str, Any]] = []
    for idx in target_indices:
        act = acts[idx]
        if not isinstance(act, dict):
            continue
        aid = str(act.get("id") or f"act_{idx + 1}")
        atitle = str(act.get("title") or aid)
        task_key = make_distill_task_key(novel_id, sid, idx)

        if act.get("micro_distilled") and not force:
            items.append(
                {
                    "act_idx": idx,
                    "act_id": aid,
                    "title": atitle,
                    "status": "ready",
                    "started": False,
                    "task_id": "",
                    "task_key": task_key,
                    "retry_after": 0.0,
                    "error": "",
                }
            )
            continue

        pending = _read_pending_act_payload(store.root, novel_id, idx, session_id=sid)
        if not force and _is_pending_act_valid(pending, act_id=aid):
            items.append(
                {
                    "act_idx": idx,
                    "act_id": aid,
                    "title": atitle,
                    "status": "ready",
                    "started": False,
                    "task_id": "",
                    "task_key": task_key,
                    "retry_after": 0.0,
                    "error": "",
                }
            )
            continue

        rem = _get_cooldown_remaining(novel_id) if not force else 0.0
        if rem > 0:
            items.append(
                {
                    "act_idx": idx,
                    "act_id": aid,
                    "title": atitle,
                    "status": "cooldown",
                    "started": False,
                    "task_id": "",
                    "task_key": task_key,
                    "retry_after": round(rem, 1),
                    "error": "",
                }
            )
            continue

        def _make_worker(_sid: str, _idx: int, _force: bool):
            def _worker(ctx: Any) -> None:
                pre_distill_act_to_pending(store, _sid, _idx, force=_force, ctx=ctx)

            return _worker

        rec, started = TASK_MANAGER.start_or_attach_task(
            "distill_prefetch",
            _make_worker(sid, idx, bool(force)),
            task_key=task_key,
            session_id=sid,
            meta={"novel_id": novel_id, "act_idx": idx, "act_id": aid, "title": atitle},
        )
        items.append(
            {
                "act_idx": idx,
                "act_id": aid,
                "title": atitle,
                "status": "running",
                "started": started,
                "task_id": rec.task_id,
                "task_key": task_key,
                "retry_after": 0.0,
                "error": "",
            }
        )

    cached_count = 0
    if novel_id:
        for idx, act in enumerate(acts):
            if not isinstance(act, dict):
                continue
            aid = str(act.get("id") or f"act_{idx + 1}")
            if act.get("micro_distilled") or _is_pending_act_valid(_read_pending_act_payload(store.root, novel_id, idx, session_id=sid), act_id=aid):
                cached_count += 1

    return {
        "ok": True,
        "applicable": bool(novel_id),
        "all_distilled": all_distilled if novel_id else False,
        "enabled": bool(cfg["enabled"]),
        "lookahead_steps": int(cfg["lookahead_steps"]),
        "config": cfg,
        "cached_count": cached_count,
        "total_acts": len(acts),
        "novel_id": novel_id,
        "current_act_idx": cur_idx,
        "items": items,
    }


def get_act_prefetch_status(store: Any, session_id: str | None = None) -> dict[str, Any]:
    """Return current pre-distillation status for the active session's lookahead window."""
    from .chapter_grounding import resolve_source_novel_id
    from .session import get_distill_prefetch_config
    from .task_manager import TASK_MANAGER

    sid = store.resolve_session_id(session_id=session_id)
    if not sid:
        return {
            "ok": True,
            "applicable": False,
            "all_distilled": False,
            "enabled": False,
            "lookahead_steps": 0,
            "novel_id": "",
            "current_act_idx": -1,
            "items": [],
        }
    session = store.get_session(sid)
    if not isinstance(session, dict):
        return {
            "ok": True,
            "applicable": False,
            "all_distilled": False,
            "enabled": False,
            "lookahead_steps": 0,
            "novel_id": "",
            "current_act_idx": -1,
            "items": [],
        }
    sc = session.get("scenario")
    cfg = get_distill_prefetch_config(store, session)
    if not isinstance(sc, dict) or not isinstance(sc.get("acts"), list) or not sc["acts"]:
        return {
            "ok": True,
            "applicable": False,
            "all_distilled": False,
            "enabled": bool(cfg["enabled"]),
            "lookahead_steps": int(cfg["lookahead_steps"]),
            "config": cfg,
            "cached_count": 0,
            "total_acts": 0,
            "novel_id": "",
            "current_act_idx": -1,
            "items": [],
        }

    acts = sc["acts"]
    cur_idx = next((i for i, a in enumerate(acts) if isinstance(a, dict) and a.get("status") == "active"), 0)
    if not sc.get("direct_read_mode"):
        return {
            "ok": True,
            "applicable": False,
            "all_distilled": False,
            "enabled": bool(cfg["enabled"]),
            "lookahead_steps": int(cfg["lookahead_steps"]),
            "config": cfg,
            "cached_count": 0,
            "total_acts": len(acts),
            "novel_id": "",
            "current_act_idx": cur_idx,
            "items": [],
        }

    later_acts = [a for a in acts[cur_idx + 1 :] if isinstance(a, dict)]
    all_distilled = (not bool(sc.get("has_more_acts"))) and all(bool(a.get("micro_distilled")) for a in later_acts)

    sc_id = str(session.get("scenario_id") or sc.get("id") or "").strip()
    novel_id = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not novel_id:
        novel_id = resolve_source_novel_id(store.root, sc, scenario_id=sc_id) or ""

    steps = max(1, int(cfg["lookahead_steps"])) if cfg["enabled"] else int(cfg["lookahead_steps"])
    indices = list(range(cur_idx + 1, min(len(acts), cur_idx + 1 + steps))) if novel_id and steps > 0 else []
    cooldown_rem = _get_cooldown_remaining(novel_id) if novel_id else 0.0

    items: list[dict[str, Any]] = []
    for idx in indices:
        act = acts[idx]
        if not isinstance(act, dict):
            continue
        aid = str(act.get("id") or f"act_{idx + 1}")
        atitle = str(act.get("title") or aid)
        task_key = make_distill_task_key(novel_id, sid, idx)
        running_rec = TASK_MANAGER.find_by_key(task_key, running_only=True)
        with _PREFETCH_LOCK:
            st_rec = dict(_PREFETCH_STATE.get(task_key) or {})

        status = "idle"
        task_id = ""
        error = str(st_rec.get("error") or "")
        retry_after = round(cooldown_rem, 1) if cooldown_rem > 0 else 0.0

        if act.get("micro_distilled"):
            status = "ready"
            error = ""
        elif _is_pending_act_valid(_read_pending_act_payload(store.root, novel_id, idx, session_id=sid), act_id=aid):
            status = "ready"
            error = ""
        elif running_rec is not None:
            status = "running"
            task_id = running_rec.task_id
            error = ""
        elif cooldown_rem > 0:
            status = "cooldown"
        elif st_rec.get("status") == "failed":
            status = "failed"

        items.append(
            {
                "act_idx": idx,
                "act_id": aid,
                "title": atitle,
                "status": status,
                "task_id": task_id,
                "task_key": task_key,
                "retry_after": retry_after,
                "error": error,
            }
        )

    cached_count = 0
    if novel_id:
        for idx, act in enumerate(acts):
            if not isinstance(act, dict):
                continue
            aid = str(act.get("id") or f"act_{idx + 1}")
            if act.get("micro_distilled") or _is_pending_act_valid(_read_pending_act_payload(store.root, novel_id, idx, session_id=sid), act_id=aid):
                cached_count += 1

    return {
        "ok": True,
        "applicable": bool(novel_id),
        "all_distilled": all_distilled if novel_id else False,
        "enabled": bool(cfg["enabled"]),
        "lookahead_steps": int(cfg["lookahead_steps"]),
        "config": cfg,
        "cached_count": cached_count,
        "total_acts": len(acts),
        "novel_id": novel_id,
        "current_act_idx": cur_idx,
        "items": items,
    }


def micro_distill_act(
    store: Any,
    session_id: str | None = None,
    act_id: str = "",
    *,
    profile_id: str = "",
    force: bool = False,
    wait: bool = False,
) -> dict[str, Any]:
    """Play-As-You-Distill v2: micro-distill a single act on entry using original chapters,
    book anchor, existing lorebook index (titles/keys only), and player butterfly effects.
    Gracefully falls back to pure Direct-Read on any API/parse error without blocking gameplay.
    """
    from .llm_api import LLMApiManager, stream_llm_completion
    from .chapter_grounding import parse_act_chapter_range, resolve_source_novel_id

    sid = store.resolve_session_id(session_id=session_id)
    if not sid:
        return {"ok": False, "fallback": True, "error": "当前没有激活的会话"}
    session = store.get_session(sid)
    if not isinstance(session, dict):
        return {"ok": False, "fallback": True, "error": "会话不存在"}
    sc = session.get("scenario")
    if not isinstance(sc, dict) or not isinstance(sc.get("acts"), list) or not sc["acts"]:
        return {"ok": False, "fallback": True, "error": "当前会话未绑定分幕剧本"}

    acts = sc["acts"]
    target_act: dict[str, Any] | None = None
    target_idx = -1
    want_id = str(act_id or "").strip()
    for idx, a in enumerate(acts):
        if not isinstance(a, dict):
            continue
        if want_id and str(a.get("id") or "") == want_id:
            target_act = a
            target_idx = idx
            break
    if target_act is None:
        for idx, a in enumerate(acts):
            if isinstance(a, dict) and a.get("status") == "active":
                target_act = a
                target_idx = idx
                break
    if target_act is None:
        return {"ok": False, "fallback": True, "error": "未找到可微蒸馏的目标幕"}

    aid = str(target_act.get("id") or f"act_{target_idx + 1}")
    atitle = str(target_act.get("title") or aid)
    if target_act.get("micro_distilled") and not force:
        return {
            "ok": True,
            "skipped": True,
            "already_distilled": True,
            "act_id": aid,
            "act_title": atitle,
            "act_patch": {
                "title": target_act.get("title", ""),
                "goal": target_act.get("goal", ""),
                "key_beats": target_act.get("key_beats") or [],
                "ending_condition": target_act.get("ending_condition", ""),
                "butterfly_notes": target_act.get("butterfly_notes", ""),
            },
        }

    # Resolve original novel chapters for this act
    novel_id = str(sc.get("source_novel_id") or sc.get("source_novel") or "").strip()
    if not novel_id:
        novel_id = resolve_source_novel_id(store.root, sc, scenario_id=str(session.get("scenario_id") or sc.get("id") or ""))
    if not novel_id:
        return {"ok": False, "fallback": True, "act_id": aid, "error": "当前剧本未绑定原著小说，跳过微蒸馏"}

    from .task_manager import TASK_MANAGER

    task_key = make_distill_task_key(novel_id, sid, target_idx)
    if not force:
        if _is_pending_act_valid(_read_pending_act_payload(store.root, novel_id, target_idx, session_id=sid), act_id=aid):
            with store._store_lock():
                fresh_sess = store.get_session(sid)
                committed = commit_pending_act_if_ready(store, fresh_sess, target_idx) if isinstance(fresh_sess, dict) else None
                if committed is not None:
                    store.save_session(fresh_sess)
                    return committed

        running_rec = TASK_MANAGER.find_by_key(task_key, running_only=True)
        if running_rec is not None:
            if wait:
                for _ in TASK_MANAGER.iter_events(running_rec.task_id, after_seq=-1, heartbeat_sec=5.0):
                    pass
                with store._store_lock():
                    fresh_sess = store.get_session(sid)
                    committed = commit_pending_act_if_ready(store, fresh_sess, target_idx) if isinstance(fresh_sess, dict) else None
                    if committed is not None:
                        store.save_session(fresh_sess)
                        return committed
            else:
                return {
                    "ok": True,
                    "attached": True,
                    "task_id": running_rec.task_id,
                    "task_key": task_key,
                    "act_id": aid,
                    "act_idx": target_idx,
                    "act_title": atitle,
                }

    _, chapters = _load_novel_chapters(store.root, novel_id)
    if not chapters:
        return {"ok": False, "fallback": True, "act_id": aid, "error": f"未找到原著章节内容：{novel_id}"}

    ch_map = {_safe_int(c.get("index"), 0): c for c in chapters}
    src_idxs = [n for n in (_safe_int(i, 0) for i in (target_act.get("source_chapters") or [])) if n > 0]
    if not src_idxs:
        parsed_rng = parse_act_chapter_range(target_act)
        if parsed_rng:
            src_idxs = list(range(parsed_rng[0], parsed_rng[1] + 1))
    if src_idxs:
        act_chapters = [ch_map[i] for i in src_idxs if i in ch_map]
    else:
        act_chapters = []
    if not act_chapters:
        # Fallback: pick proportional slice only if no chapter range could be matched
        per = max(1, len(chapters) // max(1, len(acts)))
        st_i = target_idx * per
        act_chapters = chapters[st_i : st_i + per] or chapters[:2]

    act_raw_text = "\n\n".join(
        f"=== 第{c['index']}章 {c['title']} ===\n{c['text']}" for c in act_chapters
    )
    if len(act_raw_text) > 28000:
        act_raw_text = act_raw_text[:28000] + "\n……（本幕原著过长，后半段已截断）"

    # Build book anchor (<=500 chars)
    book_anchor = _build_default_book_anchor(sc, session)

    # Collect existing lorebook titles & keys ONLY (no full entry content!)
    lore_index_lines: list[str] = []
    lb_candidates = list(dict.fromkeys(
        [str(x) for x in (sc.get("recommended_lorebooks") or []) if x]
        + [str(x) for x in (session.get("lorebook_ids") or []) if x]
    ))
    for lid in lb_candidates[:4]:
        try:
            lb = store.get_lorebook(lid)
        except Exception:
            lb = None
        if not isinstance(lb, dict):
            continue
        for ent in (lb.get("entries") or [])[:80]:
            if not isinstance(ent, dict):
                continue
            cm = str(ent.get("comment") or "").strip()
            ks = [str(k).strip() for k in (ent.get("keys") or []) if str(k).strip()][:6]
            if cm or ks:
                lore_index_lines.append(f"- {cm or ks[0]}（关键词：{', '.join(ks)}）")
    lore_index_txt = "\n".join(lore_index_lines[:60]) if lore_index_lines else "（暂无已有世界书词条）"

    # Collect player butterfly effects
    butterfly_txt = _collect_butterfly_effects(session, store=store)

    # Resolve active API profile
    api_mgr = LLMApiManager(store)
    try:
        profile = api_mgr.resolve_role_client("extractor") if not profile_id else api_mgr.get_active_profile(profile_id)
    except Exception:
        profile = None
    if not profile or not str(profile.get("model") or "").strip():
        return {"ok": False, "fallback": True, "act_id": aid, "error": "未配置可用 API 模型，已静默降级为纯切章直读"}

    sys_prompt = (
        "你是 AGY-Tavern「边玩边蒸」单幕微蒸馏导演。你的任务是把当前幕的原著正文提炼为精准可玩的单幕导演补丁与增量世界书操作。\n"
        "硬性规则：\n"
        "1. 必须严格参考【玩家已发生的蝴蝶效应】；若原著原文与玩家实际世界线冲突（例如关键反派已死、盟友反目、关系逆转），必须按玩家实际世界线自适应改编本幕目标、关键节拍与通关条件，绝不强行掰回原著。\n"
        "2. 只记录截至本幕已公开的信息，严禁剧透后续未到达章节的底牌或结局。\n"
        "3. 对照【已有世界书标题与关键词清单】，若某角色/势力/设定已存在且本幕有新进展，使用 op=\"update\" 并沿用原 comment 标题合并更新；只有全新重要设定才用 op=\"add\"，且不要塞路人杂鱼。\n"
        "4. 只输出一个合法 JSON 对象，字符串内严禁出现未转义英文双引号 \"，台词请用中文引号 “”。"
    )
    user_prompt = (
        f"【全书总基调与锚点（<=500字）】\n{book_anchor}\n\n"
        f"【当前目标幕】{atitle}（id={aid}）\n\n"
        f"【玩家已发生的蝴蝶效应（最高优先级）】\n{butterfly_txt}\n\n"
        f"【当前世界书已有词条标题与关键词清单（仅标题，防重复新增）】\n{lore_index_txt}\n\n"
        f"【本幕原著章节原文】\n{act_raw_text}\n\n"
        "请只返回如下结构 JSON：\n"
        "{\n"
        '  "act_patch": {\n'
        '    "title": "精炼本幕标题",\n'
        '    "goal": "本幕核心游玩目标（结合蝴蝶效应自适应）",\n'
        '    "key_beats": ["关键节拍1", "关键节拍2", "关键节拍3"],\n'
        '    "ending_condition": "进入下一幕的自然触发/通关条件",\n'
        '    "butterfly_notes": "若与原著有偏离，说明本幕如何顺应玩家世界线改编；无偏离写无"\n'
        "  },\n"
        '  "lore_ops": [\n'
        '    {"op": "add", "comment": "词条标题", "keys": ["主关键词", "别名"], "content": "截至本幕的精炼设定/人物状态（禁剧透后续）", "category": "char"}\n'
        "  ]\n"
        "}"
    )

    try:
        run_profile = dict(profile)
        run_profile["max_tokens"] = max(2400, _safe_int(profile.get("max_tokens"), 4096) or 4096)
        run_profile["temperature"] = 0.35
        run_profile["timeout"] = min(_safe_int(profile.get("timeout"), 90) or 90, 90)
        raw_out = "".join(
            stream_llm_completion(
                run_profile,
                sys_prompt,
                [{"role": "user", "content": user_prompt}],
            )
        )
        parsed = _parse_micro_distill_json(raw_out)
    except Exception as exc:
        # Silent graceful fallback — record status without crashing gameplay
        with store._store_lock():
            fresh_sess = store.get_session(sid)
            if isinstance(fresh_sess, dict) and isinstance(fresh_sess.get("scenario"), dict):
                for a in (fresh_sess["scenario"].get("acts") or []):
                    if isinstance(a, dict) and str(a.get("id") or "") == aid:
                        a["micro_distill_status"] = "fallback"
                        a["micro_distill_error"] = str(exc)[:240]
                        break
                store.save_session(fresh_sess)
        return {
            "ok": False,
            "fallback": True,
            "act_id": aid,
            "act_title": atitle,
            "error": f"微蒸馏暂未完成（已静默降级为纯直读，可随时重试）：{exc}",
        }

    raw_patch = parsed.get("act_patch") if isinstance(parsed.get("act_patch"), dict) else {}
    raw_ops = parsed.get("lore_ops") if isinstance(parsed.get("lore_ops"), list) else []

    clean_beats = [
        str(b).strip()
        for b in (raw_patch.get("key_beats") or [])
        if str(b).strip()
    ][:5]
    act_patch = {
        "title": str(raw_patch.get("title") or atitle).strip() or atitle,
        "goal": str(raw_patch.get("goal") or target_act.get("goal") or "").strip(),
        "key_beats": clean_beats,
        "ending_condition": str(raw_patch.get("ending_condition") or "").strip(),
        "butterfly_notes": str(raw_patch.get("butterfly_notes") or "").strip(),
    }

    with store._store_lock():
        fresh_sess = store.get_session(sid)
        if not isinstance(fresh_sess, dict) or not isinstance(fresh_sess.get("scenario"), dict):
            return {"ok": False, "fallback": True, "act_id": aid, "error": "保存时会话状态已变更"}
        fresh_sc = fresh_sess["scenario"]
        if not fresh_sc.get("book_anchor"):
            fresh_sc["book_anchor"] = book_anchor

        for a in (fresh_sc.get("acts") or []):
            if isinstance(a, dict) and str(a.get("id") or "") == aid:
                a["title"] = act_patch["title"]
                if act_patch["goal"]:
                    a["goal"] = act_patch["goal"]
                if act_patch["key_beats"]:
                    a["key_beats"] = act_patch["key_beats"]
                if act_patch["ending_condition"]:
                    a["ending_condition"] = act_patch["ending_condition"]
                if act_patch["butterfly_notes"]:
                    a["butterfly_notes"] = act_patch["butterfly_notes"]
                a["micro_distilled"] = True
                a["micro_distilled_at"] = _now_iso()
                a["micro_distill_status"] = "ok"
                a.pop("micro_distill_error", None)
                break

        lore_res = _upsert_lorebook_ops(
            store,
            fresh_sess,
            fresh_sc,
            raw_ops,
            act_title=act_patch["title"],
        )
        store.save_session(fresh_sess)

        # Persist act_patch & book_anchor back to disk scenario file (reusable for NG+ & .agypack.zip!)
        sc_id = str(fresh_sess.get("scenario_id") or fresh_sc.get("id") or "").strip()
        persisted_scenario = False
        if sc_id:
            try:
                disk_sc = store.get_scenario(sc_id)
                if isinstance(disk_sc, dict):
                    if not disk_sc.get("book_anchor"):
                        disk_sc["book_anchor"] = book_anchor
                    for da in (disk_sc.get("acts") or []):
                        if isinstance(da, dict) and str(da.get("id") or "") == aid:
                            da["title"] = act_patch["title"]
                            if act_patch["goal"]:
                                da["goal"] = act_patch["goal"]
                            if act_patch["key_beats"]:
                                da["key_beats"] = act_patch["key_beats"]
                            if act_patch["ending_condition"]:
                                da["ending_condition"] = act_patch["ending_condition"]
                            if act_patch["butterfly_notes"]:
                                da["butterfly_notes"] = act_patch["butterfly_notes"]
                            da["micro_distilled"] = True
                            da["micro_distilled_at"] = _now_iso()
                            break
                    store.save_scenario(disk_sc)
                    persisted_scenario = True
            except Exception:
                persisted_scenario = False

    return {
        "ok": True,
        "fallback": False,
        "act_id": aid,
        "act_title": act_patch["title"],
        "act_patch": act_patch,
        "lore_ops_applied": lore_res,
        "persisted_scenario": persisted_scenario,
    }
