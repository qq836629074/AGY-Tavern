"""Zero-dependency local long-term Memory Recall with Alias Expansion,
Dynamic Entity Cards, and Importance-Tiered Key Facts.

Features:
- BM25 + CJK 2-gram/3-gram retrieval over all older historical floors
- Alias-aware query expansion (bridges colloquial nicknames/synonyms to verbatim history)
- Dynamic Entity Memory Cards (NPCs, items, locations — 0 tokens until mentioned)
- Importance (1-5) + Pinning split for Key Facts (core vows pinned; trivia recalled on demand)
"""

from __future__ import annotations

import hashlib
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


def _safe_int(val: Any, default: int) -> int:
    try:
        if isinstance(val, bool):
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def normalize_fact(raw: Any, default_floor: int = 0, default_node_id: str = "") -> dict[str, Any]:
    """Normalize legacy string facts or structured fact dicts with importance/pin/aliases/node_id/id."""
    safe_default_floor = _safe_int(default_floor, 0)
    if isinstance(raw, str):
        return {
            "text": raw.strip(),
            "importance": 4,
            "pinned": False,
            "aliases": [],
            "floor": safe_default_floor,
            "node_id": default_node_id,
        }
    if isinstance(raw, dict):
        aliases = raw.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]
        out: dict[str, Any] = {
            "text": str(raw.get("text") or "").strip(),
            "importance": max(1, min(5, _safe_int(raw.get("importance", 4), 4))),
            "pinned": bool(raw.get("pinned", False)),
            "aliases": [str(a).strip() for a in aliases if str(a).strip()],
            "floor": _safe_int(raw.get("floor", safe_default_floor), safe_default_floor),
            "node_id": str(raw.get("node_id") or default_node_id or "").strip(),
        }
        raw_id = raw.get("id")
        if raw_id is not None and str(raw_id).strip():
            out["id"] = str(raw_id).strip()
        return out
    return {
        "text": "",
        "importance": 3,
        "pinned": False,
        "aliases": [],
        "floor": safe_default_floor,
        "node_id": default_node_id,
    }


def prune_key_facts_with_evicted(
    raw_facts: list[Any], max_total: int = 120
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deduplicate facts and enforce `max_total`, returning `(kept, evicted)` while protecting pinned & high-importance facts."""
    dedup: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for raw in raw_facts or []:
        f = normalize_fact(raw)
        txt = f["text"]
        if not txt:
            continue
        if txt in dedup:
            ex = dedup[txt]
            ex["importance"] = max(ex["importance"], f["importance"])
            ex["pinned"] = ex["pinned"] or f["pinned"]
            ex["aliases"] = list(dict.fromkeys(ex["aliases"] + f["aliases"]))
            if not ex.get("id") and f.get("id"):
                ex["id"] = f["id"]
            if not ex.get("node_id") and f.get("node_id"):
                ex["node_id"] = f["node_id"]
            if f["floor"] > ex["floor"]:
                ex["floor"] = f["floor"]
        else:
            dedup[txt] = f
            order.append(txt)

    facts = [dedup[k] for k in order]
    if max_total <= 0:
        return [], facts
    if len(facts) <= max_total:
        return facts, []

    pinned_list = [f for f in facts if f.get("pinned")]
    normal_list = [f for f in facts if not f.get("pinned")]
    if len(pinned_list) >= max_total:
        # Keep highest-importance & earliest/latest core vows safely
        pinned_list.sort(key=lambda f: (-f["importance"], f["floor"]))
        kept = pinned_list[:max_total]
        evicted = pinned_list[max_total:] + normal_list
        return kept, evicted

    remain = max_total - len(pinned_list)
    # Keep higher-importance & newer normal facts
    normal_list.sort(key=lambda f: (-f["importance"], -f["floor"]))
    kept_normal = normal_list[:remain]
    evicted_normal = normal_list[remain:]
    kept_normal.sort(key=lambda f: f["floor"])
    evicted_normal.sort(key=lambda f: f["floor"])
    return pinned_list + kept_normal, evicted_normal


def prune_key_facts(raw_facts: list[Any], max_total: int = 120) -> list[dict[str, Any]]:
    """Deduplicate facts and enforce `max_total` while ALWAYS protecting pinned & high-importance facts."""
    kept, _ = prune_key_facts_with_evicted(raw_facts, max_total=max_total)
    return kept


def build_memoirs_from_evicted_facts(
    evicted_facts: list[Any],
    entities: dict[str, dict[str, Any]] | list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Archive character-relevant evicted facts into keyword-activated memoir entries."""
    ent_dicts = _iter_entity_dicts(entities)
    if not evicted_facts or not ent_dicts:
        return []

    norm_facts = [normalize_fact(f) for f in evicted_facts]
    norm_facts = [f for f in norm_facts if f["text"]]
    if not norm_facts:
        return []

    grouped: dict[str, dict[str, Any]] = {}
    for ent in ent_dicts:
        ename = str(ent.get("name") or "").strip()
        if not ename:
            continue
        ent_aliases = [str(a).strip() for a in (ent.get("aliases") or []) if str(a).strip()]
        match_terms = ([ename] if len(ename) >= 2 else []) + [a for a in ent_aliases if len(a) >= 2]
        if not match_terms:
            continue

        matched_facts: list[dict[str, Any]] = []
        seen_texts: set[str] = set()
        for f in norm_facts:
            blob = (f["text"] + " " + " ".join(f.get("aliases") or [])).lower()
            if any(term.lower() in blob for term in match_terms):
                if f["text"] not in seen_texts:
                    seen_texts.add(f["text"])
                    matched_facts.append(f)

        if not matched_facts:
            continue

        if ename not in grouped:
            grouped[ename] = {
                "entity_name": ename,
                "aliases": list(ent_aliases),
                "facts": matched_facts,
            }
        else:
            existing_texts = {x["text"] for x in grouped[ename]["facts"]}
            for mf in matched_facts:
                if mf["text"] not in existing_texts:
                    grouped[ename]["facts"].append(mf)
                    existing_texts.add(mf["text"])
            grouped[ename]["aliases"] = list(dict.fromkeys(grouped[ename]["aliases"] + ent_aliases))

    memoirs: list[dict[str, Any]] = []
    for ename, bundle in grouped.items():
        facts_list = sorted(bundle["facts"], key=lambda x: int(x.get("floor", 0)))
        floors = [int(x.get("floor", 0)) for x in facts_list]
        min_f = min(floors) if floors else 0
        max_f = max(floors) if floors else 0

        extra_aliases: list[str] = []
        for f in facts_list:
            extra_aliases.extend(f.get("aliases") or [])
        keys = list(
            dict.fromkeys(
                [ename]
                + [a for a in bundle["aliases"] if a]
                + [str(a).strip() for a in extra_aliases if str(a).strip()]
            )
        )

        lines = [f"- [F{int(f.get('floor', 0))}] {f['text']}" for f in facts_list]
        span = f"F{min_f}" if min_f == max_f else f"F{min_f}~F{max_f}"
        content = f"【早期人物记忆归档 · {ename} ({span})】\n" + "\n".join(lines)
        digest_src = f"{ename}:{min_f}:{max_f}:" + "|".join(f["text"] for f in facts_list)
        uid = f"mem_{hashlib.sha1(digest_src.encode('utf-8')).hexdigest()[:10]}"
        memoirs.append(
            {
                "uid": uid,
                "entity_name": ename,
                "keys": keys,
                "floor_range": [min_f, max_f],
                "content": content,
                "enabled": True,
            }
        )
    return memoirs


def merge_summary_safely(old_summary: str, incoming_summary: str, max_chars: int = 8000) -> str:
    """Protect long-running memory_summary from being wiped by a short/lazy model summary_update."""
    old_s = str(old_summary or "").strip()
    new_s = str(incoming_summary or "").strip()
    if not new_s:
        return old_s
    if not old_s:
        return new_s[:max_chars]
    if new_s == old_s:
        return old_s
    if new_s in old_s:
        return old_s

    # Guard: if existing summary is substantial (>= 180 chars) and incoming text shrank drastically
    # (e.g. model output a 70-char snippet of just the latest turn), append instead of overwriting!
    shrink_threshold = max(140, int(len(old_s) * 0.52))
    if len(old_s) >= 180 and len(new_s) < shrink_threshold:
        merged = f"{old_s}\n{new_s}"
        if len(merged) > max_chars:
            # Preserve opening anchor + latest progression
            head_keep = min(650, max_chars // 4)
            tail_keep = max_chars - head_keep - 6
            merged = merged[:head_keep].rstrip() + "\n……\n" + merged[-tail_keep:].lstrip()
        return merged

    if len(new_s) > max_chars:
        return new_s[:max_chars]
    return new_s


def quarantine_facts_for_timeline(
    active_facts: list[Any],
    quarantined_facts: list[Any],
    active_chain: list[dict[str, Any]],
    target_floor: int,
    max_total: int = 120,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition key facts between active timeline and quarantine on rewind / branch switch.

    Facts originating from future floors or non-ancestor branches are moved to quarantine
    (never permanently lost, so switching back to that branch restores them cleanly).
    """
    cap = max(0, _safe_int(max_total, 120))
    if cap <= 0:
        merged_raw = list(active_facts or []) + list(quarantined_facts or [])
        if not merged_raw:
            return [], []
        preserved = prune_key_facts(merged_raw, max_total=max(240, len(merged_raw)))
        return [], preserved
    valid_node_ids = {str(n.get("id") or "") for n in (active_chain or []) if n.get("id")}
    combined_cap = max(240, cap * 2)
    combined = prune_key_facts(list(active_facts or []) + list(quarantined_facts or []), max_total=combined_cap)
    kept: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    for f in combined:
        nid = str(f.get("node_id") or "").strip()
        fl = _safe_int(f.get("floor", 0), 0)
        if fl > target_floor:
            quarantined.append(f)
        elif nid and valid_node_ids and nid not in valid_node_ids:
            quarantined.append(f)
        else:
            kept.append(f)
    return prune_key_facts(kept, max_total=cap), quarantined[-cap:]


def split_facts_by_tier(
    raw_facts: list[Any],
    query_text: str = "",
    max_pinned: int = 20,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split facts into (pinned_core_facts, on_demand_recalled_cold_facts).

    - max_pinned <= 0: inject nothing (returns `([], [])`).
    - Pinned or importance >= 4: stay in permanent core facts (capped at `max_pinned`).
    - Importance <= 3 (unpinned): stay in cold pool (0 tokens unless matched by alias/text!).
    """
    cap = max(0, int(max_pinned))
    if cap <= 0:
        return [], []
    facts = [normalize_fact(f) for f in (raw_facts or [])]
    facts = [f for f in facts if f["text"]]

    pinned_pool = [f for f in facts if f["pinned"] or f["importance"] >= 4]
    cold_pool = [f for f in facts if not (f["pinned"] or f["importance"] >= 4)]

    # Sort pinned by pinned-first, higher importance, newer floor
    pinned_pool.sort(key=lambda f: (0 if f["pinned"] else 1, -f["importance"], -f["floor"]))
    active_pinned = pinned_pool[:cap]
    # Overflow high-importance facts fall into the cold recall pool instead of being lost
    cold_pool.extend(pinned_pool[cap:])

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


def _iter_entity_dicts(entities: Any) -> list[dict[str, Any]]:
    if isinstance(entities, dict):
        return [e for e in entities.values() if isinstance(e, dict)]
    if isinstance(entities, list):
        return [e for e in entities if isinstance(e, dict)]
    return []


def match_entities(
    entities: dict[str, dict[str, Any]] | list[dict[str, Any]],
    scan_text: str,
) -> list[dict[str, Any]]:
    """Activate dynamic Entity Memory Cards (NPCs/items/places) when name or alias appears."""
    if not entities or not scan_text:
        return []
    sl = scan_text.lower()
    hits: list[dict[str, Any]] = []
    for ent in _iter_entity_dicts(entities):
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

    for ent in _iter_entity_dicts(entities):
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
    top_k: int = 5,
    min_score: float = 2.2,
    max_chars_per_hit: int = 600,
    entities: dict[str, dict[str, Any]] | None = None,
    raw_facts: list[Any] | None = None,
    exclude_floors: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve the top-K most relevant historical floors outside the recent window (alias-aware)."""
    if not query_text:
        return []

    if exclude_floors is not None:
        older_nodes = [n for n in chain if int(n.get("floor", -1)) not in exclude_floors]
    else:
        if len(chain) <= exclude_recent:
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
