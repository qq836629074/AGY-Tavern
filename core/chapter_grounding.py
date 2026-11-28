"""Zero-dependency Chapter Grounding engine: on-demand BM25 retrieval of original novel excerpts
for the active scenario act, preserving Prefix Caching and avoiding spoiler/railroading drift.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .memory import tokenize
from .models import safe_id_path

GROUNDING_CHAR_BUDGETS: dict[str, int] = {
    "off": 0,
    "compact": 1500,
    "rich": 3000,
}

_ACT_ID_RANGE_RE = re.compile(r"ch0*(\d+)(?:[_\-～~]0*(\d+))?", re.IGNORECASE)
_ACT_TITLE_RANGE_RE = re.compile(r"第\s*(\d+)\s*(?:[\-—～~到至]\s*(\d+))?\s*章")
_DIALOGUE_MARKS = ("「", "」", "“", "”", '"')


def normalize_grounding_level(level: str | None) -> str:
    lv = str(level or "compact").strip().lower()
    return lv if lv in GROUNDING_CHAR_BUDGETS else "compact"


def parse_act_chapter_range(act: dict[str, Any] | None) -> tuple[int, int] | None:
    """Extract inclusive `(start_ch, end_ch)` from an act's `id` or `title`."""
    if not isinstance(act, dict):
        return None
    for text, pattern in (
        (str(act.get("id") or ""), _ACT_ID_RANGE_RE),
        (str(act.get("title") or ""), _ACT_TITLE_RANGE_RE),
    ):
        m = pattern.search(text)
        if m:
            s = max(1, int(m.group(1)))
            e = max(s, int(m.group(2))) if m.group(2) else s
            return s, e
    return None


def resolve_source_novel_id(
    root: Path,
    scenario: dict[str, Any] | None,
    scenario_id: str | None = None,
) -> str | None:
    """Resolve the local novel ID on disk for a scenario (returns None cleanly if novel files don't exist)."""
    novels_dir = root / "data" / "novels"
    if not novels_dir.exists():
        return None

    cand = str((scenario or {}).get("source_novel") or "").strip()
    if cand:
        try:
            ndir = safe_id_path(novels_dir, cand, suffix="")
            if (ndir / "chapters").is_dir():
                return cand
        except ValueError:
            pass

    target_sid = str(scenario_id or (scenario or {}).get("id") or "").strip()
    if not target_sid:
        return None

    for mf in sorted(novels_dir.glob("*/manifest.json")):
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        targets = m.get("targets") or {}
        if targets.get("scenario_id") == target_sid and (mf.parent / "chapters").is_dir():
            return str(m.get("id") or mf.parent.name)
    return None


def _split_scene_blocks(chapter_text: str, min_chars: int = 160, max_chars: int = 440) -> tuple[str, list[str]]:
    """Group consecutive paragraphs into coherent ~200-440 char scene/dialogue blocks."""
    lines = [ln.strip() for ln in (chapter_text or "").splitlines() if ln.strip()]
    if not lines:
        return "", []
    title = lines[0][:60]
    body_lines = lines[1:] if len(lines) > 1 else lines

    blocks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for para in body_lines:
        if len(para) > max_chars + 120:
            if buf:
                blocks.append("\n".join(buf))
                buf, buf_len = [], 0
            # Soft sentence split for oversized single paragraphs
            for start in range(0, len(para), max_chars):
                chunk = para[start : start + max_chars].strip()
                if chunk:
                    blocks.append(chunk)
            continue
        if buf and buf_len + len(para) > max_chars:
            blocks.append("\n".join(buf))
            buf, buf_len = [], 0
        buf.append(para)
        buf_len += len(para)
        if buf_len >= min_chars and buf_len >= 280:
            blocks.append("\n".join(buf))
            buf, buf_len = [], 0
    if buf:
        if blocks and buf_len < 90 and len(blocks[-1]) + buf_len <= max_chars + 100:
            blocks[-1] = blocks[-1] + "\n" + "\n".join(buf)
        else:
            blocks.append("\n".join(buf))
    return title, blocks


def retrieve_chapter_excerpts(
    root: Path,
    novel_id: str,
    start_ch: int,
    end_ch: int,
    query_text: str,
    budget_chars: int = 1500,
) -> dict[str, Any] | None:
    """BM25-retrieve the most relevant scene/dialogue blocks from chapters `[start_ch..end_ch]`."""
    if budget_chars <= 0:
        return None
    novels_dir = root / "data" / "novels"
    try:
        ch_dir = safe_id_path(novels_dir, novel_id, suffix="") / "chapters"
    except ValueError:
        return None
    if not ch_dir.is_dir():
        return None

    s = max(1, int(start_ch))
    e = min(s + 11, max(s, int(end_ch)))  # Safety cap at 12 chapters per act

    docs: list[dict[str, Any]] = []
    for ch_idx in range(s, e + 1):
        fp = ch_dir / f"ch_{ch_idx:04d}.txt"
        if not fp.exists():
            continue
        try:
            raw = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ch_title, blocks = _split_scene_blocks(raw)
        for b_idx, blk in enumerate(blocks):
            toks = tokenize(blk)
            if not toks:
                continue
            docs.append(
                {
                    "chapter": ch_idx,
                    "chapter_title": ch_title,
                    "order": (ch_idx, b_idx),
                    "text": blk,
                    "tf": Counter(toks),
                    "dl": len(toks),
                    "has_dialogue": any(m in blk for m in _DIALOGUE_MARKS),
                }
            )

    if not docs:
        return None

    q_toks = tokenize(query_text or "")
    n_docs = len(docs)
    avgdl = sum(d["dl"] for d in docs) / max(1, n_docs)

    scored: list[tuple[float, int, dict[str, Any]]] = []
    if q_toks:
        q_counts = Counter(q_toks)
        df: dict[str, int] = {}
        for qt in q_counts:
            df[qt] = sum(1 for d in docs if qt in d["tf"])
        k1, b = 1.4, 0.7
        for idx, d in enumerate(docs):
            score = 0.0
            for qt, qf in q_counts.items():
                f = d["tf"].get(qt, 0)
                if not f:
                    continue
                idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
                denom = f + k1 * (1.0 - b + b * d["dl"] / max(1.0, avgdl))
                score += idf * (f * (k1 + 1.0) / denom) * (1.0 + 0.15 * min(qf - 1, 3))
            if score > 0 and d["has_dialogue"]:
                score *= 1.12  # Mildly favor dialogue/banter scenes
            scored.append((score, idx, d))
        scored.sort(key=lambda x: (-x[0], x[1]))
    else:
        scored = [(0.0, idx, d) for idx, d in enumerate(docs)]

    # If BM25 had zero hits (e.g. brand-new act opening), take opening scene blocks from start_ch
    top_score = scored[0][0] if scored else 0.0
    candidates = [d for sc, _, d in scored if sc > 0] if top_score > 0 else docs

    picked: list[dict[str, Any]] = []
    used = 0
    for d in candidates:
        tlen = len(d["text"])
        if picked and used + tlen > budget_chars:
            if budget_chars - used < 180:
                break
            continue
        snippet = d["text"][:budget_chars] if not picked and tlen > budget_chars else d["text"]
        picked.append({"chapter": d["chapter"], "chapter_title": d["chapter_title"], "order": d["order"], "text": snippet})
        used += len(snippet)
        if used >= budget_chars:
            break

    # Restore chronological reading order for smooth LLM comprehension
    picked.sort(key=lambda x: x["order"])
    excerpts = [{"chapter": x["chapter"], "chapter_title": x["chapter_title"], "text": x["text"]} for x in picked]
    return {
        "novel_id": novel_id,
        "chapter_range": [s, e],
        "chars": used,
        "excerpts": excerpts,
    }


def get_chapter_grounding_for_turn(
    root: Path,
    session: dict[str, Any],
    recent_history: list[dict[str, Any]],
    user_input: str,
) -> dict[str, Any] | None:
    """Resolve active act & retrieve on-demand chapter excerpts for `prepare_turn`."""
    sc = session.get("scenario")
    if not isinstance(sc, dict):
        return None
    level = normalize_grounding_level(session.get("chapter_grounding"))
    budget = GROUNDING_CHAR_BUDGETS.get(level, 0)
    if budget <= 0:
        return None

    novel_id = resolve_source_novel_id(root, sc, scenario_id=session.get("scenario_id"))
    if not novel_id:
        return None

    acts = sc.get("acts") or []
    cur_act = next((a for a in acts if a.get("status") == "active"), None)
    if not cur_act:
        return None
    ch_range = parse_act_chapter_range(cur_act)
    if not ch_range:
        return None

    # Build focused query from user input + last 2 dialogue turns + active act title/hints
    q_parts = [
        str(user_input or ""),
        *[str(m.get("content") or "")[-400:] for m in (recent_history or [])[-2:]],
        str(cur_act.get("title") or ""),
        str(cur_act.get("hints") or "")[:240],
    ]
    res = retrieve_chapter_excerpts(
        root=root,
        novel_id=novel_id,
        start_ch=ch_range[0],
        end_ch=ch_range[1],
        query_text="\n".join(q_parts),
        budget_chars=budget,
    )
    if res:
        res["level"] = level
        res["act_id"] = cur_act.get("id")
        res["act_title"] = cur_act.get("title")
    return res
