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


def evaluate_lorebooks(
    lorebooks: list[dict[str, Any]],
    recent_messages: list[str],
    current_floor: int,
    timed_effects: dict[str, dict[str, int]] | None = None,
    scan_depth_override: int | None = None,
    budget_chars: int | None = None,
    freeze_probability: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, int]]]:
    """Evaluate all active lorebooks and return (triggered_entries, updated_timed_effects).

    `timed_effects` tracks per-entry sticky & cooldown expiration floors:
    `{ "<book_id>:<uid>": {"sticky_until": int, "cooldown_until": int} }`
    """
    effects: dict[str, dict[str, int]] = {
        k: dict(v) for k, v in (timed_effects or {}).items()
    }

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
            if entry.get("enabled", True) and entry.get("content"):
                all_entries.append((bid, entry))

    if budget_chars is None:
        # Honor configured lorebook token_budget (~1.4 chars/token for mixed CJK), clamped cleanly
        if book_token_budgets:
            effective_budget = max(400, min(20000, int(max(book_token_budgets) * 1.4)))
        else:
            effective_budget = 8000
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
        key=lambda e: (0 if e.get("constant") else 1, -int(e.get("order", 100)), e["uid"]),
    )

    # Enforce character budget while always keeping constant entries
    kept: list[dict[str, Any]] = []
    used = 0
    kept_keys: set[str] = set()
    for item in ordered:
        size = len(item["content"])
        if item.get("constant") or used + size <= effective_budget:
            kept.append(item)
            kept_keys.add(item["entry_key"])
            used += size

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
