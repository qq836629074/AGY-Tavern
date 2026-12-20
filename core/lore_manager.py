"""Lorebook & Embedded Character Book Manager backend for AGY-Tavern v0.5.0.

Provides:
- Collapsible lorebook overview with enabled/total counts and embedded card book discovery
- One-click batch enable-all / disable-all per lorebook
- Instant entry search across title (comment), keys, secondary_keys, and content
- 2-tier multi-lorebook conflict detector (high=duplicate name / identical key set, warn=keyword >= 3 entries)
- One-click embedded character_book extraction to standalone lorebook JSON with auto-mount & double-injection prevention
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from .lorebook import detect_lorebook_conflicts
from .models import normalize_lorebook, safe_id_path, slugify
from .session import TavernStore


def _load_all_json(store: TavernStore, folder: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not folder.is_dir():
        return items
    for p in sorted(folder.glob("*.json")):
        try:
            obj = store._read_json(p)
            if isinstance(obj, dict):
                obj.setdefault("id", p.stem)
                items.append(obj)
        except Exception:
            continue
    return items


def _summarize_book_counts(book: dict[str, Any]) -> dict[str, int]:
    entries = [e for e in (book.get("entries") or []) if isinstance(e, dict)]
    total = len(entries)
    enabled = sum(1 for e in entries if e.get("enabled", True))
    constant = sum(1 for e in entries if e.get("enabled", True) and e.get("constant"))
    total_chars = sum(len(str(e.get("content") or "")) for e in entries if e.get("enabled", True))
    return {
        "total_entries": total,
        "enabled_entries": enabled,
        "disabled_entries": total - enabled,
        "constant_entries": constant,
        "enabled_chars": total_chars,
    }


def _get_active_or_target_session(
    store: TavernStore, session_id: str | None = None
) -> dict[str, Any] | None:
    try:
        if session_id:
            return store.get_session(session_id)
        cfg = store.get_config()
        if cfg.get("active_session"):
            return store.get_session()
    except Exception:
        return None
    return None


def _collect_books_for_conflict_check(
    store: TavernStore,
    book_ids: list[str] | None = None,
    include_embedded: bool = True,
    session_id: str | None = None,
) -> list[dict[str, Any]]:
    books: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    if book_ids is not None:
        for bid in book_ids:
            bid_s = str(bid or "").strip()
            if not bid_s or bid_s in seen_ids:
                continue
            try:
                books.append(store.get_lorebook(bid_s))
                seen_ids.add(bid_s)
            except FileNotFoundError:
                continue
    else:
        for item in _load_all_json(store, store.lore_dir):
            bid_s = str(item.get("id") or "")
            if bid_s and bid_s not in seen_ids:
                books.append(item)
                seen_ids.add(bid_s)

    if include_embedded:
        sess = _get_active_or_target_session(store, session_id=session_id)
        target_char_ids: list[str] = []
        if sess:
            if sess.get("character_id"):
                target_char_ids.append(str(sess["character_id"]))
            for cid in sess.get("cast_ids") or []:
                if str(cid) not in target_char_ids:
                    target_char_ids.append(str(cid))
        else:
            for card in _load_all_json(store, store.chars_dir):
                if card.get("character_book"):
                    target_char_ids.append(str(card.get("id") or ""))

        for cid in target_char_ids:
            if not cid:
                continue
            try:
                card = store.get_character(cid)
            except FileNotFoundError:
                continue
            cb = card.get("character_book")
            if isinstance(cb, dict) and (cb.get("entries") or []):
                cb_copy = copy.deepcopy(cb)
                cb_copy["id"] = f"embedded:{cid}"
                cb_copy["name"] = f"{card.get('name') or cid}（角色卡内嵌世界书）"
                cb_copy["_embedded"] = True
                books.append(cb_copy)

    return books


def analyze_lorebook_conflicts(
    store: TavernStore,
    book_ids: list[str] | None = None,
    include_embedded: bool = True,
    session_id: str | None = None,
    keyword_bloat_threshold: int = 3,
) -> dict[str, Any]:
    """Run 2-tier conflict detection across standalone & embedded lorebooks."""
    books = _collect_books_for_conflict_check(
        store,
        book_ids=book_ids,
        include_embedded=include_embedded,
        session_id=session_id,
    )
    report = detect_lorebook_conflicts(
        books, keyword_bloat_threshold=keyword_bloat_threshold
    )
    return {"ok": True, **report}


def get_lore_manager_overview(
    store: TavernStore,
    session_id: str | None = None,
    include_entries: bool = True,
) -> dict[str, Any]:
    """Return structured overview for the collapsible Lorebook Manager UI."""
    sess = _get_active_or_target_session(store, session_id=session_id)
    mounted_ids = set(str(x) for x in ((sess or {}).get("lorebook_ids") or []))

    books_out: list[dict[str, Any]] = []
    for book in _load_all_json(store, store.lore_dir):
        counts = _summarize_book_counts(book)
        item: dict[str, Any] = {
            "id": book.get("id"),
            "name": book.get("name") or book.get("id"),
            "scan_depth": int(book.get("scan_depth", 4)),
            "token_budget": int(book.get("token_budget", 2400)),
            "mounted_in_session": str(book.get("id")) in mounted_ids,
            "count_label": f"{counts['enabled_entries']}/{counts['total_entries']} 已启用",
            **counts,
        }
        if include_entries:
            item["entries"] = book.get("entries") or []
        books_out.append(item)

    embedded_cards: list[dict[str, Any]] = []
    for card in _load_all_json(store, store.chars_dir):
        cb = card.get("character_book")
        if not isinstance(cb, dict):
            continue
        entries = [e for e in (cb.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            continue
        cid = str(card.get("id") or "")
        cname = str(card.get("name") or cid)
        counts = _summarize_book_counts(cb)
        emb_item: dict[str, Any] = {
            "book_id": f"embedded:{cid}",
            "embedded": True,
            "char_id": cid,
            "char_name": cname,
            "book_name": cb.get("name") or f"{cname}_book",
            "count_label": f"{counts['enabled_entries']}/{counts['total_entries']} 已启用",
            "has_active_entries": counts["enabled_entries"] > 0,
            "extracted_lorebook_id": card.get("extracted_lorebook_id") or cb.get("extracted_to") or "",
            "linked_lorebooks": list(card.get("linked_lorebooks") or []),
            **counts,
        }
        if include_entries:
            emb_entries: list[dict[str, Any]] = []
            for e in entries:
                ec = copy.deepcopy(e)
                ec.setdefault("char_id", cid)
                ec.setdefault("embedded", True)
                emb_entries.append(ec)
            emb_item["entries"] = emb_entries
        embedded_cards.append(emb_item)

    conflicts = analyze_lorebook_conflicts(
        store,
        include_embedded=True,
        session_id=session_id,
    )

    return {
        "ok": True,
        "active_session_id": (sess or {}).get("id"),
        "mounted_lorebook_ids": sorted(mounted_ids),
        "lorebooks": books_out,
        "embedded_cards": embedded_cards,
        "conflicts": {
            "summary": conflicts["summary"],
            "high": conflicts["high"],
            "warn": conflicts["warn"],
        },
    }


def batch_toggle_lorebook(
    store: TavernStore,
    book_id: str,
    enabled: bool,
) -> dict[str, Any]:
    """One-click enable-all or disable-all entries inside a standalone lorebook."""
    bid = str(book_id or "").strip()
    if not bid:
        raise ValueError("缺少 book_id 参数")
    target_state = bool(enabled)
    changed = 0
    with store._store_lock():
        book = store.get_lorebook(bid)
        entries = book.get("entries") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            prev = bool(entry.get("enabled", True))
            if prev != target_state:
                changed += 1
            entry["enabled"] = target_state
        store._write_json(safe_id_path(store.lore_dir, bid, ".json"), book)
        counts = _summarize_book_counts(book)

    return {
        "ok": True,
        "book_id": bid,
        "enabled": target_state,
        "changed_count": changed,
        "count_label": f"{counts['enabled_entries']}/{counts['total_entries']} 已启用",
        **counts,
    }


def search_lore_entries(
    store: TavernStore,
    query: str,
    book_id: str | None = None,
    enabled_only: bool = False,
    limit: int = 100,
) -> dict[str, Any]:
    """Instant keyword search across lorebook entry titles, keys, secondary_keys, and content."""
    raw_q = str(query or "").strip()
    terms = [t.lower() for t in raw_q.split() if t.strip()]
    cap = max(1, min(300, int(limit or 100)))

    if book_id:
        bid_str = str(book_id).strip()
        if bid_str.startswith("embedded:"):
            cid = bid_str[len("embedded:"):].strip()
            card = store.get_character(cid)
            cb = copy.deepcopy(card.get("character_book") or {})
            cb["id"] = bid_str
            cb["name"] = cb.get("name") or f"{card.get('name') or cid}（内嵌世界书）"
            books = [cb]
        else:
            books = [store.get_lorebook(bid_str)]
    else:
        books = _load_all_json(store, store.lore_dir)

    matches: list[dict[str, Any]] = []
    total_matched = 0

    for book in books:
        bid = str(book.get("id") or "")
        bname = str(book.get("name") or bid)
        for entry in book.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            is_enabled = bool(entry.get("enabled", True))
            if enabled_only and not is_enabled:
                continue

            comment = str(entry.get("comment") or "")
            keys = [str(k) for k in (entry.get("keys") or [])]
            sec_keys = [str(k) for k in (entry.get("secondary_keys") or [])]
            content = str(entry.get("content") or "")

            if terms:
                title_l = comment.lower()
                keys_l = " ".join(keys + sec_keys).lower()
                content_l = content.lower()
                haystack = f"{title_l}\n{keys_l}\n{content_l}"
                if not all(t in haystack for t in terms):
                    continue
                matched_in: list[str] = []
                if any(t in title_l for t in terms):
                    matched_in.append("title")
                if any(t in keys_l for t in terms):
                    matched_in.append("keys")
                if any(t in content_l for t in terms):
                    matched_in.append("content")
            else:
                matched_in = []

            total_matched += 1
            if len(matches) < cap:
                snippet = content[:240] + ("..." if len(content) > 240 else "")
                matches.append(
                    {
                        "book_id": bid,
                        "book_name": bname,
                        "uid": str(entry.get("uid") or ""),
                        "comment": comment,
                        "keys": keys,
                        "secondary_keys": sec_keys,
                        "enabled": is_enabled,
                        "constant": bool(entry.get("constant", False)),
                        "order": int(entry.get("order", 100)),
                        "matched_in": matched_in,
                        "snippet": snippet,
                    }
                )

    return {
        "ok": True,
        "query": raw_q,
        "total_matches": total_matched,
        "truncated": total_matched > len(matches),
        "matches": matches,
    }


def extract_embedded_character_book(
    store: TavernStore,
    char_id: str,
    *,
    new_book_id: str | None = None,
    new_book_name: str | None = None,
    disable_embedded: bool = True,
    clear_embedded: bool = False,
    mount_to_session: bool = True,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Extract a character card's embedded character_book into a standalone lorebook JSON.

    Automatically mounts the extracted lorebook to the character card (linked_lorebooks) and
    the active/target session (lorebook_ids), and by default disables (or clears) the embedded
    copy on the character card to prevent double token injection.
    """
    cid = str(char_id or "").strip()
    if not cid:
        raise ValueError("缺少 char_id 参数")

    with store._store_lock():
        card = store.get_character(cid)
        cb = card.get("character_book")
        if not isinstance(cb, dict) or not (cb.get("entries") or []):
            raise ValueError(f"角色卡「{card.get('name') or cid}」不包含可提取的内嵌世界书（character_book）")

        raw_book_copy = copy.deepcopy(cb)
        # Ensure extracted standalone entries preserve their original enabled flags;
        # if all entries were already disabled from an earlier extraction, keep them as-is unless empty.
        book_name = str(new_book_name or cb.get("name") or f"{card.get('name') or cid} 世界书").strip()
        raw_book_copy["name"] = book_name
        standalone = normalize_lorebook(raw_book_copy, default_name=book_name)

        base_bid = slugify(str(new_book_id or f"{cid}_lore" or standalone["id"]))
        bid = base_bid
        suffix = 2
        while safe_id_path(store.lore_dir, bid, ".json").exists():
            bid = f"{base_bid}_{suffix}"
            suffix += 1
        standalone["id"] = bid
        standalone["source_character_id"] = cid
        store._write_json(safe_id_path(store.lore_dir, bid, ".json"), standalone)

        # Link standalone lorebook onto character card metadata
        linked = [str(x) for x in (card.get("linked_lorebooks") or []) if str(x).strip()]
        if bid not in linked:
            linked.append(bid)
        card["linked_lorebooks"] = linked
        card["extracted_lorebook_id"] = bid

        # Prevent double token injection
        if clear_embedded:
            card["character_book"] = None
            embedded_action = "cleared"
        elif disable_embedded:
            for entry in cb.get("entries") or []:
                if isinstance(entry, dict):
                    entry["enabled"] = False
            cb["extracted_to"] = bid
            card["character_book"] = cb
            embedded_action = "disabled"
        else:
            embedded_action = "kept"

        store._write_json(safe_id_path(store.chars_dir, card["id"], ".json"), card)

        # Auto-mount to target/active session if requested
        mounted_session_id = None
        if mount_to_session:
            sess = _get_active_or_target_session(store, session_id=session_id)
            if sess is not None:
                lids = [str(x) for x in (sess.get("lorebook_ids") or []) if str(x).strip()]
                if bid not in lids:
                    lids.append(bid)
                    sess["lorebook_ids"] = lids
                    store.save_session(sess)
                mounted_session_id = sess.get("id")

    conflicts = analyze_lorebook_conflicts(store, include_embedded=True, session_id=session_id)
    return {
        "ok": True,
        "char_id": cid,
        "char_name": card.get("name") or cid,
        "book_id": bid,
        "book_name": standalone["name"],
        "entries_count": len(standalone.get("entries") or []),
        "mounted_session_id": mounted_session_id,
        "linked_lorebooks": linked,
        "embedded_action": embedded_action,
        "conflicts_summary": conflicts["summary"],
    }


def _parse_key_list(raw: Any) -> list[str]:
    """Normalize keys/secondary_keys from either a list or comma/newline-separated string."""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw).replace("，", ",").replace("；", ",").replace(";", ",")
    parts = re.split(r"[,\n]+", text)
    return [p.strip() for p in parts if p.strip()]


def create_lorebook(
    store: TavernStore,
    *,
    name: str,
    description: str = "",
    mount_to_session: bool = False,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Create a new standalone Lorebook JSON under data/lorebooks/."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("世界书名称不能为空")

    base_slug = slugify(clean_name)[:40] or "lorebook"
    with store._store_lock():
        book_id = base_slug
        idx = 2
        while (store.lore_dir / f"{book_id}.json").exists():
            book_id = f"{base_slug}_{idx}"
            idx += 1

        book_obj: dict[str, Any] = {
            "id": book_id,
            "name": clean_name,
            "description": str(description or "").strip(),
            "entries": [],
        }
        store._write_json(safe_id_path(store.lore_dir, book_id, ".json"), book_obj)

        mounted = False
        if mount_to_session:
            sess = _get_active_or_target_session(store, session_id)
            if sess is not None:
                cur = [str(x) for x in (sess.get("lorebook_ids") or []) if str(x).strip()]
                if book_id not in cur:
                    cur.append(book_id)
                    sess["lorebook_ids"] = cur
                    store.save_session(sess)
                mounted = True

    return {"ok": True, "book_id": book_id, "book": book_obj, "mounted": mounted}


def rename_lorebook(
    store: TavernStore,
    book_id: str,
    *,
    name: str,
    description: str | None = None,
) -> dict[str, Any]:
    """Rename a standalone Lorebook (and optionally update its description)."""
    bid = str(book_id or "").strip()
    clean_name = str(name or "").strip()
    if not bid:
        raise ValueError("缺少 book_id")
    if not clean_name:
        raise ValueError("世界书名称不能为空")

    with store._store_lock():
        book = store.get_lorebook(bid)
        book["name"] = clean_name
        if description is not None:
            book["description"] = str(description).strip()
        store._write_json(safe_id_path(store.lore_dir, bid, ".json"), book)

    return {"ok": True, "book_id": bid, "name": clean_name, "book": book}


_VALID_SELECTIVE_LOGICS = {"AND_ANY", "NOT_ALL", "NOT_ANY", "AND_ALL"}


def _apply_entry_patch(found: dict[str, Any], patch: dict[str, Any]) -> None:
    """Apply partial updates onto a lorebook or embedded character_book entry in-place."""
    if "comment" in patch:
        found["comment"] = str(patch.get("comment") or "").strip() or "未命名词条"
    if "content" in patch:
        found["content"] = str(patch.get("content") or "")
    if "state_condition" in patch:
        found["state_condition"] = str(patch.get("state_condition") or "").strip()
    if "keys" in patch:
        found["keys"] = _parse_key_list(patch.get("keys"))
    if "secondary_keys" in patch:
        sec = _parse_key_list(patch.get("secondary_keys"))
        found["secondary_keys"] = sec
        if "selective" not in patch:
            found["selective"] = bool(sec)
    if "selective" in patch:
        found["selective"] = bool(patch.get("selective"))
    if "selective_logic" in patch or "selectiveLogic" in patch:
        raw_logic = patch.get("selective_logic", patch.get("selectiveLogic", "AND_ANY"))
        logic = str(raw_logic or "AND_ANY").strip().upper()
        found["selective_logic"] = logic if logic in _VALID_SELECTIVE_LOGICS else "AND_ANY"
    if "constant" in patch:
        found["constant"] = bool(patch.get("constant"))
    if "enabled" in patch:
        found["enabled"] = bool(patch.get("enabled"))
    if "case_sensitive" in patch or "caseSensitive" in patch:
        found["case_sensitive"] = bool(patch.get("case_sensitive", patch.get("caseSensitive")))
    if "match_whole_words" in patch or "matchWholeWords" in patch:
        found["match_whole_words"] = bool(patch.get("match_whole_words", patch.get("matchWholeWords")))
    if "prevent_recursion" in patch or "preventRecursion" in patch:
        found["prevent_recursion"] = bool(patch.get("prevent_recursion", patch.get("preventRecursion")))
    if "exclude_recursion" in patch or "excludeRecursion" in patch:
        found["exclude_recursion"] = bool(patch.get("exclude_recursion", patch.get("excludeRecursion")))
    if "position" in patch and patch.get("position") is not None:
        pos = str(patch.get("position") or "").strip()
        if pos:
            found["position"] = pos

    for int_field, lo, hi, default_val in (
        ("order", 0, 10000, 100),
        ("depth", 0, 999, 4),
        ("sticky", 0, 99, 0),
        ("cooldown", 0, 99, 0),
        ("delay", 0, 99, 0),
        ("probability", 0, 100, 100),
    ):
        if int_field in patch and patch.get(int_field) not in (None, ""):
            try:
                val = int(patch[int_field])
            except (TypeError, ValueError):
                val = default_val
            found[int_field] = max(lo, min(hi, val))


def get_embedded_character_book(
    store: TavernStore,
    char_id: str,
) -> dict[str, Any]:
    """Read a character card's embedded character_book with full entry content and metadata."""
    cid = str(char_id or "").strip()
    if not cid:
        raise ValueError("缺少 char_id 参数")
    card = store.get_character(cid)
    cb = card.get("character_book")
    if not isinstance(cb, dict):
        return {
            "ok": True,
            "char_id": cid,
            "char_name": card.get("name") or cid,
            "book_id": f"embedded:{cid}",
            "book_name": f"{card.get('name') or cid}_book",
            "embedded": True,
            "entries": [],
        }
    entries = [copy.deepcopy(e) for e in (cb.get("entries") or []) if isinstance(e, dict)]
    for e in entries:
        e.setdefault("char_id", cid)
        e.setdefault("embedded", True)
    counts = _summarize_book_counts(cb)
    return {
        "ok": True,
        "char_id": cid,
        "char_name": card.get("name") or cid,
        "book_id": f"embedded:{cid}",
        "book_name": cb.get("name") or f"{card.get('name') or cid}_book",
        "embedded": True,
        "count_label": f"{counts['enabled_entries']}/{counts['total_entries']} 已启用",
        **counts,
        "entries": entries,
    }


def update_embedded_lore_entry(
    store: TavernStore,
    char_id: str,
    uid: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """Atomically update an entry inside a character card's embedded `character_book`.

    Preserves all other fields on the character card intact.
    """
    cid = str(char_id or "").strip()
    target_uid = str(uid or "").strip()
    if not cid or not target_uid:
        raise ValueError("缺少 char_id 或 uid")
    if not isinstance(patch, dict):
        raise ValueError("无效的词条更新数据")

    with store._store_lock():
        card = store.get_character(cid)
        cb = card.get("character_book")
        if not isinstance(cb, dict) or not isinstance(cb.get("entries"), list):
            raise FileNotFoundError(f"角色卡 {cid} 不包含可编辑的内嵌世界书")
        entries = cb["entries"]
        found: dict[str, Any] | None = None
        for entry in entries:
            if isinstance(entry, dict) and str(entry.get("uid")) == target_uid:
                found = entry
                break
        if found is None:
            raise FileNotFoundError(f"未在角色卡 {cid} 的内嵌世界书中找到词条 {target_uid}")

        _apply_entry_patch(found, patch)
        card["character_book"] = cb
        store._write_json(safe_id_path(store.chars_dir, cid, ".json"), card)

    return {
        "ok": True,
        "embedded": True,
        "char_id": cid,
        "book_id": f"embedded:{cid}",
        "uid": target_uid,
        "entry": found,
    }


def update_lore_entry(
    store: TavernStore,
    book_id: str,
    uid: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    """Edit an existing Lorebook entry in-place while preserving untouched fields."""
    bid = str(book_id or "").strip()
    target_uid = str(uid or "").strip()
    if not bid or not target_uid:
        raise ValueError("缺少 book_id 或 uid")
    if not isinstance(patch, dict):
        raise ValueError("无效的词条更新数据")

    if bid.startswith("embedded:"):
        return update_embedded_lore_entry(store, bid[len("embedded:"):], target_uid, patch)

    with store._store_lock():
        book = store.get_lorebook(bid)
        entries = book.get("entries") or []
        found: dict[str, Any] | None = None
        for entry in entries:
            if isinstance(entry, dict) and str(entry.get("uid")) == target_uid:
                found = entry
                break
        if found is None:
            raise FileNotFoundError(f"未在世界书 {bid} 中找到词条 {target_uid}")

        _apply_entry_patch(found, patch)
        book["entries"] = entries
        store._write_json(safe_id_path(store.lore_dir, bid, ".json"), book)

    return {"ok": True, "book_id": bid, "uid": target_uid, "entry": found}
