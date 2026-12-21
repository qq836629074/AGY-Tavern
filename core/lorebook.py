"""SillyTavern-grade World Info / Lorebook activation engine.

Supports:
- Constant entries
- Primary keys (substring + /regex/flags)
- Selective secondary keys (AND_ANY, AND_ALL, NOT_ANY, NOT_ALL)
- Scan depth over recent chat turns
- Recursive activation with cycle protection & max depth
- Sticky (stay active N turns), Cooldown (wait N turns), Delay (skip until floor N)
- Priority ordering & character/token budget enforcement
"""

from __future__ import annotations

import random
import re
from typing import Any


def _match_key(key: str, text: str, case_sensitive: bool = False) -> bool:
    if not key:
        return False
    # Support JS/SillyTavern regex syntax: /pattern/flags
    m = re.match(r"^/(.+)/([ims]*)$", key)
    if m:
        pattern, flags_str = m.group(1), m.group(2)
        flags = 0
        if "i" in flags_str:
            flags |= re.IGNORECASE
        if "m" in flags_str:
            flags |= re.MULTILINE
        if "s" in flags_str:
            flags |= re.DOTALL
        try:
            return re.search(pattern, text, flags) is not None
        except re.error:
            return False

    if case_sensitive:
        return key in text
    return key.lower() in text.lower()


def _check_secondary(entry: dict[str, Any], text: str) -> bool:
    sec_keys = entry.get("secondary_keys") or []
    if not entry.get("selective") or not sec_keys:
        return True
    cs = bool(entry.get("case_sensitive", False))
    logic = str(entry.get("selective_logic", "AND_ANY")).upper()
    hits = [_match_key(k, text, cs) for k in sec_keys]

    if logic == "AND_ANY":
        return any(hits)
    if logic == "AND_ALL":
        return all(hits)
    if logic == "NOT_ANY":
        return not any(hits)
    if logic == "NOT_ALL":
        return not all(hits)
    return any(hits)



_STATE_COND_RE = re.compile(
    r"^\s*([A-Za-z0-9_.\u4e00-\u9fff-]+)\s*(==|!=|>=|<=|>|<|!contains|contains|不包含|包含)\s*(.+?)\s*$",
    re.IGNORECASE,
)


def _resolve_state_value(state: dict[str, Any], key_path: str) -> Any:
    """Resolve a dotted or flat field path against session state (incl. custom fields & entity affection)."""
    if not isinstance(state, dict) or not key_path:
        return None
    parts = [p.strip() for p in key_path.split(".") if p.strip()]
    if not parts:
        return None
    cur: Any = state
    for idx, p in enumerate(parts):
        if isinstance(cur, dict):
            # Convenience lookup for affection.<name> in state["entities"] BEFORE flat `p in cur`
            # because state["affection"] is normally a scalar int (global affection).
            if idx == 0 and p == "affection" and len(parts) == 2:
                target_name = parts[1]
                aff_val = cur.get("affection")
                if isinstance(aff_val, dict) and target_name in aff_val:
                    return aff_val[target_name]
                ents = cur.get("entities")
                if isinstance(ents, dict):
                    for ev in ents.values():
                        if isinstance(ev, dict) and (ev.get("name") == target_name or ev.get("id") == target_name):
                            return ev.get("affection")
                if isinstance(ents, list):
                    for ev in ents:
                        if isinstance(ev, dict) and (ev.get("name") == target_name or ev.get("id") == target_name):
                            return ev.get("affection")
                return None
            if p in cur:
                cur = cur[p]
                continue
            # Convenience lookup in state["custom"] on first hop
            if idx == 0 and isinstance(cur.get("custom"), dict) and p in cur["custom"]:
                cur = cur["custom"][p]
                continue
            return None
        return None
    return cur


def _check_state_condition(entry: dict[str, Any], state: dict[str, Any] | None) -> bool:
    """Safely evaluate declarative state_condition (zero eval / zero JS sandbox).

    Examples:
      - `location contains 妖怪之山`
      - `time == 夜晚 && chapter >= 2`
      - `affection.稗田阿求 >= 10`
    """
    raw = str(entry.get("state_condition") or "").strip()
    if not raw:
        return True
    if not isinstance(state, dict):
        return False

    clauses = [c.strip() for c in re.split(r"&&|\band\b|;", raw, flags=re.IGNORECASE) if c.strip()]
    if not clauses:
        return True

    for clause in clauses:
        m = _STATE_COND_RE.match(clause)
        if not m:
            # Unparseable condition fails closed? Better: ignore malformed clauses? No, fail safe False.
            return False
        field_path, op, expected_raw = m.group(1), m.group(2).lower(), m.group(3).strip().strip('"').strip("'")
        actual = _resolve_state_value(state, field_path)
        if op in ("contains", "包含"):
            if actual is None or expected_raw.lower() not in str(actual).lower():
                return False
        elif op in ("!contains", "不包含"):
            if actual is not None and expected_raw.lower() in str(actual).lower():
                return False
        elif op in ("==", "!="):
            eq = (actual is not None) and (str(actual).strip().lower() == expected_raw.lower())
            if not eq and actual is not None:
                try:
                    eq = float(actual) == float(expected_raw)
                except (TypeError, ValueError):
                    pass
            if op == "==" and not eq:
                return False
            if op == "!=" and eq:
                return False
        else:
            try:
                a_num = float(actual)
                e_num = float(expected_raw)
            except (TypeError, ValueError):
                return False
            if op == ">=" and not (a_num >= e_num):
                return False
            if op == "<=" and not (a_num <= e_num):
                return False
            if op == ">" and not (a_num > e_num):
                return False
            if op == "<" and not (a_num < e_num):
                return False
    return True


def evaluate_lorebooks(
    lorebooks: list[dict[str, Any]],
    recent_messages: list[str],
    current_floor: int,
    timed_effects: dict[str, dict[str, int]] | None = None,
    scan_depth_override: int | None = None,
    budget_chars: int | None = None,
    freeze_probability: bool = False,
    state: dict[str, Any] | None = None,
    diagnostics: dict[str, Any] | None = None,
    worldline_overlay: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """Evaluate all active lorebooks and return (triggered_entries, updated_timed_effects).

    `timed_effects` tracks per-entry sticky & cooldown expiration floors:
    `{ "<book_id>:<uid>": {"sticky_until": int, "cooldown_until": int} }`
    """
    effects: dict[str, dict[str, int]] = {
        k: dict(v) for k, v in (timed_effects or {}).items()
    }

    # Build Worldline Overlay rules (suppress / override / append) + standalone/memoir pools
    overlay_entries_raw: list[dict[str, Any]] = []
    overlay_memoirs_raw: list[dict[str, Any]] = []
    rules_by_target: dict[str, dict[str, Any]] = {}
    matched_rule_ids: set[int] = set()
    suppressed_base_uids: list[str] = []

    if isinstance(worldline_overlay, dict):
        for idx, raw_oe in enumerate(worldline_overlay.get("entries") or []):
            if not isinstance(raw_oe, dict) or not raw_oe.get("enabled", True):
                continue
            oe = dict(raw_oe)
            oe["_idx"] = idx
            overlay_entries_raw.append(oe)
            t_uid = str(oe.get("target_base_uid") or "").strip()
            mode = str(oe.get("mode") or "add").strip().lower()
            if t_uid and mode in ("suppress", "override", "append"):
                rules_by_target[t_uid] = oe

        for raw_mem in worldline_overlay.get("memoirs") or []:
            if isinstance(raw_mem, dict) and raw_mem.get("enabled", True):
                overlay_memoirs_raw.append(raw_mem)

    all_entries: list[tuple[str, dict[str, Any]]] = []
    max_recursion = 0
    recursive_enabled = False
    default_scan_depth = 4
    book_token_budgets: list[int] = []

    for book in lorebooks:
        if not book:
            continue
        bid = book.get("id", "book")
        default_scan_depth = max(default_scan_depth, int(book.get("scan_depth", 4)))
        tb = int(book.get("token_budget") or 0)
        if tb > 0:
            book_token_budgets.append(tb)
        if book.get("recursive_scanning", True):
            recursive_enabled = True
            max_recursion = max(max_recursion, int(book.get("max_recursion_steps", 3)))
        for entry in book.get("entries", []):
            if not entry.get("enabled", True):
                continue
            raw_uid = str(entry.get("uid") or "")
            full_uid = f"{bid}:{raw_uid}"
            rule = rules_by_target.get(full_uid) or rules_by_target.get(raw_uid)
            if rule is not None:
                matched_rule_ids.add(int(rule["_idx"]))
                rmode = str(rule.get("mode") or "").strip().lower()
                if rmode == "suppress":
                    sup_id = str(rule.get("target_base_uid") or raw_uid)
                    if sup_id and sup_id not in suppressed_base_uids:
                        suppressed_base_uids.append(sup_id)
                    continue
                if rmode == "override":
                    ov_entry = dict(entry)
                    ov_content = str(rule.get("content") or "").strip()
                    if ov_content:
                        ov_entry["content"] = ov_content
                    ov_title = str(rule.get("title") or "").strip()
                    if ov_title:
                        ov_entry["comment"] = ov_title
                    rule_keys = [str(k).strip() for k in (rule.get("keys") or []) if str(k).strip()]
                    if rule_keys:
                        ov_entry["keys"] = list(
                            dict.fromkeys(list(entry.get("keys") or []) + rule_keys)
                        )
                    ov_entry["order"] = max(int(entry.get("order", 100)), 950)
                    ov_entry["_worldline_mode"] = "override"
                    if ov_entry.get("content"):
                        all_entries.append((bid, ov_entry))
                    continue
                if rmode == "append":
                    ap_entry = dict(entry)
                    ap_content = str(rule.get("content") or "").strip()
                    base_content = str(entry.get("content") or "")
                    if ap_content and base_content:
                        ap_entry["content"] = f"{base_content}\n\n[世界线演化补充] {ap_content}"
                    elif ap_content:
                        ap_entry["content"] = ap_content
                    rule_keys = [str(k).strip() for k in (rule.get("keys") or []) if str(k).strip()]
                    if rule_keys:
                        ap_entry["keys"] = list(
                            dict.fromkeys(list(entry.get("keys") or []) + rule_keys)
                        )
                    ap_entry["order"] = max(int(entry.get("order", 100)), 900)
                    ap_entry["_worldline_mode"] = "append"
                    if ap_entry.get("content"):
                        all_entries.append((bid, ap_entry))
                    continue
            if entry.get("content"):
                all_entries.append((bid, entry))

    # Inject synthetic dynamic lorebooks for standalone overlay entries & character memoirs
    if overlay_entries_raw:
        added_standalone = False
        for oe in overlay_entries_raw:
            rmode = str(oe.get("mode") or "add").strip().lower()
            if rmode == "suppress":
                continue
            was_matched = int(oe["_idx"]) in matched_rule_ids
            if rmode != "add" and was_matched:
                continue
            content = str(oe.get("content") or "").strip()
            if not content:
                continue
            keys = [str(k).strip() for k in (oe.get("keys") or []) if str(k).strip()]
            syn_entry = {
                "uid": str(oe.get("uid") or f"wl_{oe['_idx']}"),
                "comment": str(oe.get("title") or oe.get("category") or oe.get("uid") or "世界线演化"),
                "content": content,
                "keys": keys,
                "constant": False,
                "enabled": True,
                "order": 920,
                "_worldline_mode": rmode,
                "_worldline_category": str(oe.get("category") or ""),
                "_source_floor": int(oe.get("source_floor") or 0),
            }
            all_entries.append(("__worldline_overlay__", syn_entry))
            added_standalone = True
        if added_standalone:
            recursive_enabled = True
            max_recursion = max(max_recursion, 3)

    if overlay_memoirs_raw:
        added_memoirs = False
        for m_idx, mem in enumerate(overlay_memoirs_raw):
            content = str(mem.get("content") or "").strip()
            if not content:
                continue
            entity_name = str(mem.get("entity_name") or "").strip()
            raw_keys = [str(k).strip() for k in (mem.get("keys") or []) if str(k).strip()]
            merged_keys = list(dict.fromkeys(([entity_name] if entity_name else []) + raw_keys))
            if not merged_keys:
                continue
            syn_mem = {
                "uid": str(mem.get("uid") or f"mem_{m_idx}"),
                "comment": f"人物回忆录·{entity_name}" if entity_name else str(mem.get("uid") or "人物回忆录"),
                "content": content,
                "keys": merged_keys,
                "constant": False,
                "enabled": True,
                "order": 880,
                "_worldline_mode": "memoir",
                "_entity_name": entity_name,
                "_floor_range": mem.get("floor_range") or [0, 0],
            }
            all_entries.append(("__character_memoirs__", syn_mem))
            added_memoirs = True
        if added_memoirs:
            recursive_enabled = True
            max_recursion = max(max_recursion, 3)

    if budget_chars is None:
        # Honor configured lorebook token_budget (~1.4 chars/token for mixed CJK), clamped cleanly
        if book_token_budgets:
            effective_budget = max(400, min(100000, int(max(book_token_budgets) * 1.4)))
        else:
            effective_budget = 24000
    else:
        effective_budget = int(budget_chars)

    scan_depth = scan_depth_override if scan_depth_override is not None else default_scan_depth
    base_corpus = "\n".join(recent_messages[-scan_depth:]) if scan_depth > 0 else ""

    activated: dict[str, dict[str, Any]] = {}
    pending_effects: dict[str, dict[str, int]] = {}
    recursion_corpus_parts: list[str] = []

    def try_activate(bid: str, entry: dict[str, Any], corpus: str, is_recursive: bool) -> bool:
        ekey = f"{bid}:{entry['uid']}"
        if ekey in activated:
            return False

        # Delay check
        delay = int(entry.get("delay") or 0)
        if delay > 0 and current_floor < delay:
            return False

        # Declarative state condition gate (zero JS sandbox)
        if entry.get("state_condition") and not _check_state_condition(entry, state):
            return False

        te = effects.get(ekey, {})
        sticky_until = int(te.get("sticky_until", -1))
        cooldown_until = int(te.get("cooldown_until", -1))

        reason = None
        if entry.get("constant"):
            reason = "constant"
        elif sticky_until >= current_floor:
            reason = f"sticky(until F{sticky_until})"
        else:
            # Cooldown prevents fresh keyword triggers
            if cooldown_until >= current_floor:
                return False
            if is_recursive and entry.get("exclude_recursion"):
                return False

            keys = entry.get("keys") or []
            cs = bool(entry.get("case_sensitive", False))
            matched_keys = [k for k in keys if _match_key(k, corpus, cs)]
            if not matched_keys:
                return False
            if not _check_secondary(entry, corpus):
                return False

            prob = int(entry.get("probability", 100))
            if not freeze_probability and prob < 100 and random.randint(1, 100) > prob:
                return False

            reason = ("recursive:" if is_recursive else "key:") + ",".join(matched_keys[:3])

            # Stage new sticky / cooldown timers; commit only if entry survives token_budget pruning
            sticky_len = int(entry.get("sticky") or 0)
            cooldown_len = int(entry.get("cooldown") or 0)
            if sticky_len > 0 or cooldown_len > 0:
                new_sticky_until = current_floor + sticky_len if sticky_len > 0 else -1
                cooldown_start = new_sticky_until if new_sticky_until >= current_floor else current_floor
                new_cooldown_until = cooldown_start + cooldown_len if cooldown_len > 0 else -1
                pending_effects[ekey] = {
                    "sticky_until": new_sticky_until,
                    "cooldown_until": new_cooldown_until,
                }

        activated[ekey] = {
            **entry,
            "book_id": bid,
            "entry_key": ekey,
            "trigger_reason": reason,
        }
        if not entry.get("prevent_recursion"):
            recursion_corpus_parts.append(entry["content"])
        return True

    # Pass 0: base chat scan + constants + active stickies
    for bid, entry in all_entries:
        try_activate(bid, entry, base_corpus, is_recursive=False)

    # Recursive passes
    if recursive_enabled and max_recursion > 0:
        for _step in range(max_recursion):
            if not recursion_corpus_parts:
                break
            rec_text = "\n".join(recursion_corpus_parts)
            recursion_corpus_parts = []
            triggered_any = False
            for bid, entry in all_entries:
                if try_activate(bid, entry, rec_text, is_recursive=True):
                    triggered_any = True
            if not triggered_any:
                break

    # Sort by insertion order (higher order = higher priority, or SillyTavern order)
    ordered = sorted(
        activated.values(),
        key=lambda e: (0 if e.get("constant") else 1, -int(e.get("order", 100)), str(e.get("uid", ""))),
    )

    # Split budget pools: Constant entries NEVER starve dynamic keyword/sticky entries
    kept: list[dict[str, Any]] = []
    constant_chars = 0
    dynamic_used = 0
    kept_keys: set[str] = set()
    dropped_entries: list[dict[str, Any]] = []
    for item in ordered:
        size = len(item["content"])
        if item.get("constant"):
            kept.append(item)
            kept_keys.add(item["entry_key"])
            constant_chars += size
        elif dynamic_used + size <= effective_budget:
            kept.append(item)
            kept_keys.add(item["entry_key"])
            dynamic_used += size
        else:
            dropped_entries.append(
                {
                    "book_id": item.get("book_id", ""),
                    "uid": item.get("uid", ""),
                    "comment": item.get("comment") or item.get("uid") or "",
                    "chars": size,
                    "reason": "budget_exceeded",
                }
            )

    if isinstance(diagnostics, dict):
        diagnostics["constant_chars"] = constant_chars
        diagnostics["dynamic_chars"] = dynamic_used
        diagnostics["effective_budget"] = effective_budget
        diagnostics["dropped_entries"] = dropped_entries
        if worldline_overlay is not None or suppressed_base_uids:
            diagnostics["suppressed_base_uids"] = suppressed_base_uids

    # Commit staged sticky/cooldown timers ONLY for entries that survived budget pruning
    for ek, eff in pending_effects.items():
        if ek in kept_keys:
            effects[ek] = eff

    # Prune expired timed effects
    cleaned_effects = {
        k: v
        for k, v in effects.items()
        if v.get("sticky_until", -1) >= current_floor
        or v.get("cooldown_until", -1) >= current_floor
    }
    return kept, cleaned_effects


def normalize_lore_key(key: str) -> str:
    """Normalize a lorebook trigger keyword for conflict comparison."""
    return re.sub(r"\s+", " ", str(key or "").strip()).lower()


def detect_lorebook_conflicts(
    lorebooks: list[dict[str, Any]],
    *,
    keyword_bloat_threshold: int = 3,
) -> dict[str, Any]:
    """Detect 2-tier conflicts across enabled entries in the given lorebooks.

    Severity tiers:
    - high (red): duplicate entry names (comment) or identical non-empty key sets
      across or within enabled lorebooks (likely duplicate import / override clash).
    - warn (yellow): a single core trigger keyword shared by >= keyword_bloat_threshold
      (default 3) enabled entries (token bloat warning).
    """
    threshold = max(2, int(keyword_bloat_threshold or 3))
    by_name: dict[str, list[dict[str, Any]]] = {}
    by_keyset: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    by_keyword: dict[str, list[dict[str, Any]]] = {}
    total_enabled = 0
    books_scanned = 0

    for book in lorebooks or []:
        if not isinstance(book, dict):
            continue
        books_scanned += 1
        bid = str(book.get("id") or "book")
        bname = str(book.get("name") or bid)
        is_embedded = bool(book.get("_embedded"))
        for entry in book.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            if not entry.get("enabled", True):
                continue
            total_enabled += 1
            uid = str(entry.get("uid") or "")
            comment = str(entry.get("comment") or "").strip()
            raw_keys = entry.get("keys") or []
            norm_keys = sorted({normalize_lore_key(k) for k in raw_keys if normalize_lore_key(k)})
            ref = {
                "book_id": bid,
                "book_name": bname,
                "uid": uid,
                "comment": comment or f"entry_{uid}",
                "keys": list(raw_keys),
                "constant": bool(entry.get("constant", False)),
                "embedded": is_embedded,
            }

            norm_name = re.sub(r"\s+", " ", comment).lower()
            if norm_name and not re.fullmatch(r"entry_\d+", norm_name):
                by_name.setdefault(norm_name, []).append(ref)

            if norm_keys:
                by_keyset.setdefault(tuple(norm_keys), []).append(ref)
                for nk in norm_keys:
                    by_keyword.setdefault(nk, []).append(ref)

    high: list[dict[str, Any]] = []
    warn: list[dict[str, Any]] = []

    for norm_name, refs in sorted(by_name.items()):
        if len(refs) >= 2:
            books_involved = sorted({r["book_name"] for r in refs})
            high.append(
                {
                    "severity": "high",
                    "type": "duplicate_entry_name",
                    "title": f"重复词条名「{refs[0]['comment']}」",
                    "message": (
                        f"发现 {len(refs)} 条已启用词条使用相同名称「{refs[0]['comment']}」"
                        f"（涉及：{'、'.join(books_involved[:4])}），疑似重复导入或覆盖冲突。"
                    ),
                    "key": norm_name,
                    "count": len(refs),
                    "entries": refs,
                }
            )

    for keyset, refs in sorted(by_keyset.items()):
        if len(refs) >= 2:
            books_involved = sorted({r["book_name"] for r in refs})
            display_keys = ", ".join(keyset[:6]) + ("..." if len(keyset) > 6 else "")
            high.append(
                {
                    "severity": "high",
                    "type": "identical_key_set",
                    "title": f"完全相同的触发词集合（{display_keys}）",
                    "message": (
                        f"{len(refs)} 条已启用词条共享完全一致的关键词集合 [{display_keys}]"
                        f"（涉及：{'、'.join(books_involved[:4])}），可能造成重复注入或互相覆盖。"
                    ),
                    "keys": list(keyset),
                    "count": len(refs),
                    "entries": refs,
                }
            )

    for kw, refs in sorted(by_keyword.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(refs) >= threshold:
            books_involved = sorted({r["book_name"] for r in refs})
            warn.append(
                {
                    "severity": "warn",
                    "type": "shared_keyword_bloat",
                    "title": f"高频共用关键词「{kw}」（{len(refs)} 条）",
                    "message": (
                        f"关键词「{kw}」同时触发 {len(refs)} 条已启用词条"
                        f"（涉及：{'、'.join(books_involved[:4])}），单次命中可能导致 Token 膨胀。"
                    ),
                    "keyword": kw,
                    "count": len(refs),
                    "entries": refs,
                }
            )

    return {
        "summary": {
            "high_count": len(high),
            "warn_count": len(warn),
            "total_enabled_entries": total_enabled,
            "books_scanned": books_scanned,
            "keyword_bloat_threshold": threshold,
        },
        "high": high,
        "warn": warn,
    }
