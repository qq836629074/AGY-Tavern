"""Zero-dependency local long-term Memory Recall with Alias Expansion,
Dynamic Entity Cards, and Importance-Tiered Key Facts.

Features:
- BM25 + CJK 2-gram/3-gram retrieval over all older historical floors
- Alias-aware query expansion (bridges colloquial nicknames/synonyms to verbatim history)
- Dynamic Entity Memory Cards (NPCs, items, locations — 0 tokens until mentioned)
- Importance (1-5) + Pinning split for Key Facts (core vows pinned; trivia recalled on demand)
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_STOP_TOKENS = {
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那",
    "一个", "什么", "怎么", "没有", "不是", "可以", "已经", "但是", "因为",
    "所以", "如果", "虽然", "然后", "只是", "就是", "还是", "一下", "一点",
    "这里", "那里", "自己", "知道", "觉得", "时候", "现在", "今天", "刚才",
    "the", "and", "that", "this", "with", "from", "your", "have", "what", "when",
}

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-zA-Z0-9_]{2,}")


def tokenize(text: str) -> list[str]:
    """Produce CJK bigrams/trigrams + lowercase alphanumeric words for fast local recall."""
    if not text:
        return []
    tokens: list[str] = []

    for run in _CJK_RUN_RE.findall(text):
        n = len(run)
        if n == 1:
            if run not in _STOP_TOKENS:
                tokens.append(run)
        else:
            for i in range(n - 1):
                bg = run[i : i + 2]
                if bg not in _STOP_TOKENS:
                    tokens.append(bg)
            for i in range(n - 2):
                tg = run[i : i + 3]
                tokens.append(tg)

    for w in _WORD_RE.findall(text.lower()):
        if w not in _STOP_TOKENS:
            tokens.append(w)

    return tokens


def normalize_fact(raw: Any, default_floor: int = 0) -> dict[str, Any]:
    """Normalize legacy string facts or structured fact dicts with importance/pin/aliases."""
    if isinstance(raw, str):
        return {
            "text": raw.strip(),
            "importance": 4,
            "pinned": False,
            "aliases": [],
            "floor": default_floor,
        }
    if isinstance(raw, dict):
        aliases = raw.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        return {
            "text": str(raw.get("text") or "").strip(),
            "importance": max(1, min(5, int(raw.get("importance", 4)))),
            "pinned": bool(raw.get("pinned", False)),
            "aliases": [str(a).strip() for a in aliases if str(a).strip()],
            "floor": int(raw.get("floor", default_floor)),
        }
    return {"text": "", "importance": 3, "pinned": False, "aliases": [], "floor": default_floor}


def split_facts_by_tier(
    raw_facts: list[Any],
    query_text: str = "",
    max_pinned: int = 10,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split facts into (pinned_core_facts, on_demand_recalled_cold_facts).

    - Pinned or importance >= 4: stay in permanent core facts (capped at `max_pinned`).
    - Importance <= 3 (unpinned): stay in cold pool (0 tokens unless matched by alias/text!).
    """
    facts = [normalize_fact(f) for f in (raw_facts or [])]
    facts = [f for f in facts if f["text"]]

    pinned_pool = [f for f in facts if f["pinned"] or f["importance"] >= 4]
    cold_pool = [f for f in facts if not (f["pinned"] or f["importance"] >= 4)]

    # Sort pinned by pinned-first, higher importance, newer floor
    pinned_pool.sort(key=lambda f: (0 if f["pinned"] else 1, -f["importance"], -f["floor"]))
    active_pinned = pinned_pool[:max_pinned]
    # Overflow high-importance facts fall into the cold recall pool instead of being lost
    cold_pool.extend(pinned_pool[max_pinned:])

    recalled_cold: list[dict[str, Any]] = []
    if query_text and cold_pool:
        ql = query_text.lower()
        q_toks = set(tokenize(query_text))
        for f in cold_pool:
            alias_hit = [a for a in f["aliases"] if a and a.lower() in ql]
            if alias_hit:
                recalled_cold.append({**f, "match_reason": f"alias:{','.join(alias_hit[:2])}"})
                continue
            f_toks = set(tokenize(f["text"]))
            overlap = q_toks & f_toks
            if len(overlap) >= 2:
                recalled_cold.append({**f, "match_reason": f"text:{','.join(list(overlap)[:2])}"})

    return active_pinned, recalled_cold


def match_entities(
    entities: dict[str, dict[str, Any]],
    scan_text: str,
) -> list[dict[str, Any]]:
    """Activate dynamic Entity Memory Cards (NPCs/items/places) when name or alias appears."""
    if not entities or not scan_text:
        return []
    sl = scan_text.lower()
    hits: list[dict[str, Any]] = []
    for ent in entities.values():
        name = str(ent.get("name") or "").strip()
        aliases = [str(a).strip() for a in (ent.get("aliases") or []) if len(str(a).strip()) >= 2]
        candidates = ([name] if len(name) >= 2 else []) + aliases
        matched = [c for c in candidates if c and c.lower() in sl]
        if matched:
            hits.append({**ent, "matched_by": matched[:3]})
    hits.sort(key=lambda e: -int(e.get("last_floor", 0)))
    return hits


def expand_query_with_aliases(
    query_text: str,
    entities: dict[str, dict[str, Any]] | None = None,
    raw_facts: list[Any] | None = None,
) -> tuple[str, list[str]]:
    """Expand colloquial aliases in `query_text` into canonical names & sibling terms for BM25."""
    if not query_text:
        return "", []
    ql = query_text.lower()
    extras: list[str] = []

    for ent in (entities or {}).values():
        name = str(ent.get("name") or "").strip()
        aliases = [str(a).strip() for a in (ent.get("aliases") or []) if len(str(a).strip()) >= 2]
        group = [t for t in (([name] if len(name) >= 2 else []) + aliases) if t]
        if any(t.lower() in ql for t in group):
            extras.extend(group)

    for raw in raw_facts or []:
        f = normalize_fact(raw)
        aliases = [a for a in (f.get("aliases") or []) if len(a.strip()) >= 2]
        if aliases and any(a.lower() in ql for a in aliases):
            extras.extend(aliases)
            extras.append(f["text"])

    dedup_extras = list(dict.fromkeys(extras))
    expanded = query_text + (" " + " ".join(dedup_extras) if dedup_extras else "")
    return expanded, dedup_extras


def recall_older_floors(
    chain: list[dict[str, Any]],
    query_text: str,
    exclude_recent: int = 10,
    top_k: int = 3,
    min_score: float = 2.2,
    max_chars_per_hit: int = 240,
    entities: dict[str, dict[str, Any]] | None = None,
    raw_facts: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve the top-K most relevant historical floors outside the recent window (alias-aware)."""
    if not query_text or len(chain) <= exclude_recent:
        return []

    older_nodes = chain[:-exclude_recent] if exclude_recent > 0 else list(chain)
    if not older_nodes:
        return []

    expanded_query, _ = expand_query_with_aliases(query_text, entities=entities, raw_facts=raw_facts)
    q_tokens = tokenize(expanded_query)
    if not q_tokens:
        return []
    q_unique = set(q_tokens)

    docs: list[tuple[dict[str, Any], str, Counter[str], int]] = []
    df: Counter[str] = Counter()
    total_len = 0

    for node in older_nodes:
        swipes = node.get("swipes") or [""]
        idx = min(max(0, int(node.get("active_swipe", 0))), len(swipes) - 1)
        text = swipes[idx]
        toks = tokenize(text)
        tf = Counter(toks)
        total_len += len(toks)
        for t in tf:
            df[t] += 1
        docs.append((node, text, tf, len(toks)))

    num_docs = len(docs)
    avgdl = max(1.0, total_len / max(1, num_docs))
    k1 = 1.5
    b = 0.75

    scored: list[tuple[float, list[str], dict[str, Any], str]] = []
    for node, text, tf, dl in docs:
        score = 0.0
        matched: list[str] = []
        for term in q_unique:
            f = tf.get(term, 0)
            if f <= 0:
                continue
            idf = math.log((num_docs - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
            weight = 1.35 if len(term) >= 3 else 1.0
            tf_norm = (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
            score += idf * tf_norm * weight
            matched.append(term)

        if score >= min_score and matched:
            scored.append((score, matched, node, text))

    scored.sort(key=lambda x: (-x[0], x[2]["floor"]))
    results: list[dict[str, Any]] = []
    for score, matched, node, text in scored[:top_k]:
        snippet = text.strip()
        if len(snippet) > max_chars_per_hit:
            snippet = snippet[: max_chars_per_hit - 1].rstrip() + "…"
        results.append(
            {
                "floor": node["floor"],
                "role": node["role"],
                "score": round(score, 2),
                "matched_terms": sorted(matched, key=len, reverse=True)[:4],
                "snippet": snippet,
            }
        )

    results.sort(key=lambda r: r["floor"])
    return results
