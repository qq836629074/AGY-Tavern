"""Legado 3.0 compatible ReplaceRule purification engine and TxtTocRule engine.

Provides:
- Bidirectional ReplaceRule normalization/export compatible with Legado 3.0 JSON.
- Java replacement group conversion ($0..$99 -> \\g<0>..\\g<99>).
- Basic ReDoS protection and safe regex substitution with time budget.
- Non-destructive real-time purification pipeline (source replaceRegex,
  ordered ReplaceRule list, duplicate title stripping).
- SQLite CRUD helpers for replace_rules and txt_toc_rules.
- Local TXT TOC splitting with exact char_offset and 32-char fingerprint
  remapping so reading progress, bookmarks, and AI virtual chapter anchors
  do not drift after re-splitting.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
from typing import Any

from core.legado_engine import _apply_source_replace_regex
from core.reader_db import ReaderDB, now_ms

# ---------------------------------------------------------------------------
# ReplaceRule normalization & export
# ---------------------------------------------------------------------------

_UNESCAPED_DOLLAR_GROUP_RE = re.compile(r"(?<!\\)\$(\d{1,2})")
_NESTED_QUANTIFIER_RE = re.compile(
    r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*[+*{]"
)
_DUPLICATE_QUANTIFIER_RE = re.compile(r"(?:[+*]|\{\d+,?\d*\})\s*(?:[+*]|\{\d+,?\d*\})")


def _make_rule_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha1(seed.encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "y"}
    return bool(value)


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_replace_rule(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Legado 3.0 or legacy ReplaceRule dict to our DB schema."""
    data = dict(raw or {})
    name = str(data.get("name") or data.get("description") or "").strip()
    pattern = str(
        data.get("pattern")
        if data.get("pattern") is not None
        else (data.get("regex") if data.get("regex") is not None else "")
    )
    replacement = str(data.get("replacement") if data.get("replacement") is not None else "")
    is_regex = _as_bool(data.get("isRegex", data.get("is_regex", True)), True)
    scope = str(data.get("scope") or "").strip()
    scope_title = _as_bool(data.get("scopeTitle", data.get("scope_title", False)), False)
    scope_content = _as_bool(
        data.get("scopeContent", data.get("scope_content", True)), True
    )
    exclude_scope = str(
        data.get("excludeScope")
        if data.get("excludeScope") is not None
        else (data.get("exclude_scope") or "")
    ).strip()
    enabled = _as_bool(
        data.get("isEnabled", data.get("enable", data.get("enabled", True))), True
    )
    rule_order = _as_int(
        data.get("order", data.get("serialNumber", data.get("rule_order", 0))), 0
    )

    raw_id = data.get("rule_id") or data.get("id")
    if raw_id is not None and str(raw_id).strip():
        rule_id = str(raw_id).strip()
    else:
        rule_id = _make_rule_id("rr", f"{name}|{pattern}|{scope}|{rule_order}")

    raw_json = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return {
        "rule_id": rule_id,
        "name": name or pattern[:40] or "Unnamed Rule",
        "pattern": pattern,
        "replacement": replacement,
        "is_regex": int(is_regex),
        "scope": scope,
        "scope_title": int(scope_title),
        "scope_content": int(scope_content),
        "exclude_scope": exclude_scope,
        "enabled": int(enabled),
        "rule_order": rule_order,
        "raw_json": raw_json,
    }


def export_replace_rule_legado(row: dict[str, Any]) -> dict[str, Any]:
    """Export a DB replace_rule row as standard Legado 3.0 ReplaceRule JSON."""
    return {
        "name": str(row.get("name") or ""),
        "pattern": str(row.get("pattern") or ""),
        "replacement": str(row.get("replacement") or ""),
        "isRegex": bool(row.get("is_regex", True)),
        "scope": str(row.get("scope") or ""),
        "scopeTitle": bool(row.get("scope_title", False)),
        "scopeContent": bool(row.get("scope_content", True)),
        "excludeScope": str(row.get("exclude_scope") or ""),
        "isEnabled": bool(row.get("enabled", True)),
        "order": _as_int(row.get("rule_order", 0), 0),
    }


# ---------------------------------------------------------------------------
# Java capture group conversion & ReDoS protection
# ---------------------------------------------------------------------------


def java_replacement_to_python(rep: str) -> str:
    """Convert unescaped Java regex groups ($0..$99) to Python \\g<0>..\\g<99>."""
    if not rep or "$" not in rep:
        return rep or ""
    return _UNESCAPED_DOLLAR_GROUP_RE.sub(lambda m: f"\\g<{m.group(1)}>", rep)


def is_unsafe_regex(pattern: str) -> tuple[bool, str]:
    """Detect obvious catastrophic backtracking patterns or oversized regexes."""
    if not isinstance(pattern, str):
        return True, "pattern must be a string"
    if len(pattern) > 2000:
        return True, f"pattern too long ({len(pattern)} > 2000)"
    if _NESTED_QUANTIFIER_RE.search(pattern):
        return True, "nested quantifier detected"
    if _DUPLICATE_QUANTIFIER_RE.search(pattern):
        return True, "adjacent duplicate quantifier detected"
    if pattern.count("|") > 80:
        return True, "too many alternation branches"
    return False, ""


def _safe_regex_sub(
    pattern: str,
    repl: str,
    text: str,
    *,
    timeout_ms: int = 120,
) -> tuple[str, bool]:
    """Safely run re.sub with static ReDoS checks and a per-rule time budget.

    Returns ``(new_text, skipped)``. On invalid/unsafe regex or budget overrun
    it returns the original ``text`` and ``skipped=True``.
    """
    unsafe, _reason = is_unsafe_regex(pattern)
    if unsafe:
        return text, True
    try:
        compiled = re.compile(pattern, re.MULTILINE)
    except re.error:
        return text, True

    py_repl = java_replacement_to_python(repl)
    budget_sec = max(0.01, timeout_ms / 1000.0)
    start = time.monotonic()

    # For very large texts, process in line-aligned chunks so we can enforce
    # the time budget without hanging on pathological inputs.
    chunk_size = 50_000
    if len(text) <= chunk_size:
        try:
            out = compiled.sub(py_repl, text)
        except re.error:
            return text, True
        if (time.monotonic() - start) > budget_sec:
            return text, True
        return out, False

    out_parts: list[str] = []
    pos = 0
    total = len(text)
    while pos < total:
        if (time.monotonic() - start) > budget_sec:
            return text, True
        end = min(total, pos + chunk_size)
        if end < total:
            nl = text.find("\n", end)
            if nl != -1 and nl - end < 4096:
                end = nl + 1
        chunk = text[pos:end]
        try:
            out_parts.append(compiled.sub(py_repl, chunk))
        except re.error:
            return text, True
        pos = end
    return "".join(out_parts), False


# ---------------------------------------------------------------------------
# Non-destructive real-time purification pipeline
# ---------------------------------------------------------------------------


def _split_scope_tokens(scope: str) -> list[str]:
    if not scope:
        return []
    parts = re.split(r"[,;\n]+", scope)
    return [p.strip() for p in parts if p.strip()]


def rule_matches_book(rule: dict[str, Any], book_name: str, source_url: str) -> bool:
    """Return True if rule scope applies to (book_name, source_url)."""
    bn = (book_name or "").strip().lower()
    su = (source_url or "").strip().lower()

    exclude_tokens = _split_scope_tokens(
        str(rule.get("exclude_scope") or rule.get("excludeScope") or "")
    )
    for tok in exclude_tokens:
        t = tok.lower()
        if (bn and (t == bn or t in bn)) or (su and (t == su or t in su)):
            return False

    scope_tokens = _split_scope_tokens(str(rule.get("scope") or ""))
    if not scope_tokens:
        return True
    for tok in scope_tokens:
        t = tok.lower()
        if (bn and (t == bn or t in bn)) or (su and (t == su or t in su)):
            return True
    return False


def _strip_leading_duplicate_title(text: str, title: str) -> tuple[str, bool]:
    if not text or not title:
        return text, False
    lines = text.splitlines()
    if not lines:
        return text, False
    first_idx = None
    for i, line in enumerate(lines[:5]):
        if line.strip():
            first_idx = i
            break
    if first_idx is None:
        return text, False

    def _clean(s: str) -> str:
        return re.sub(r"[\s\u3000#*_`]+", "", s).lower()

    cleaned_first = _clean(lines[first_idx])
    cleaned_title = _clean(title)
    if not cleaned_first or not cleaned_title:
        return text, False

    ratio = difflib.SequenceMatcher(None, cleaned_first, cleaned_title).ratio()
    if ratio >= 0.8:
        remaining = lines[first_idx + 1 :]
        # Strip leading blank lines and excess leading full-width spaces
        while remaining and not remaining[0].strip():
            remaining.pop(0)
        if remaining:
            remaining[0] = remaining[0].lstrip("\u3000")
        return "\n".join(remaining), True
    return text, False


def purify_text(
    text: str,
    rules: list[dict[str, Any]],
    *,
    book_name: str = "",
    source_url: str = "",
    is_title: bool = False,
    source_replace_regex: str = "",
    strip_duplicate_title: str = "",
) -> dict[str, Any]:
    """Run the non-destructive text purification pipeline."""
    result = text or ""
    applied_rules: list[str] = []
    skipped_rules: list[str] = []
    removed_duplicate_title = False

    # 1. Source-level replaceRegex (content only)
    if not is_title and source_replace_regex:
        try:
            updated = _apply_source_replace_regex(result, source_replace_regex)
            if updated != result:
                applied_rules.append("source_replace_regex")
            result = updated
        except Exception:
            skipped_rules.append("source_replace_regex")

    # 2. Ordered ReplaceRule list
    ordered = sorted(
        rules or [],
        key=lambda r: (_as_int(r.get("rule_order", r.get("order", 0)), 0), str(r.get("rule_id") or "")),
    )
    for rule in ordered:
        enabled = _as_bool(rule.get("enabled", rule.get("isEnabled", True)), True)
        if not enabled:
            continue
        scope_title = _as_bool(rule.get("scope_title", rule.get("scopeTitle", False)), False)
        scope_content = _as_bool(rule.get("scope_content", rule.get("scopeContent", True)), True)
        if is_title and not scope_title:
            continue
        if not is_title and not scope_content:
            continue
        if not rule_matches_book(rule, book_name, source_url):
            continue

        pattern = str(rule.get("pattern") or "")
        if not pattern:
            continue
        replacement = str(rule.get("replacement") if rule.get("replacement") is not None else "")
        is_regex = _as_bool(rule.get("is_regex", rule.get("isRegex", True)), True)
        label = str(rule.get("name") or rule.get("rule_id") or pattern[:24])

        if is_regex:
            updated, skipped = _safe_regex_sub(pattern, replacement, result)
            if skipped:
                skipped_rules.append(label)
                continue
            if updated != result:
                applied_rules.append(label)
            result = updated
        else:
            updated = result.replace(pattern, replacement)
            if updated != result:
                applied_rules.append(label)
            result = updated

    # 3. Strip duplicate leading chapter title if similar >= 0.8
    if not is_title and strip_duplicate_title:
        result, removed_duplicate_title = _strip_leading_duplicate_title(
            result, strip_duplicate_title
        )

    return {
        "text": result,
        "applied_rules": applied_rules,
        "skipped_rules": skipped_rules,
        "removed_duplicate_title": removed_duplicate_title,
    }


# ---------------------------------------------------------------------------
# DB CRUD helpers for replace_rules
# ---------------------------------------------------------------------------


def list_replace_rules(db: ReaderDB, enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = (
        "SELECT rule_id, name, pattern, replacement, is_regex, scope, "
        "scope_title, scope_content, exclude_scope, enabled, rule_order, "
        "raw_json, updated_at, deleted_at "
        "FROM replace_rules WHERE deleted_at IS NULL"
    )
    if enabled_only:
        sql += " AND enabled = 1"
    sql += " ORDER BY rule_order ASC, updated_at DESC"
    rows = db.conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def upsert_replace_rule(db: ReaderDB, raw: dict[str, Any]) -> dict[str, Any]:
    norm = normalize_replace_rule(raw)
    ts = now_ms()
    db.conn.execute(
        """
        INSERT INTO replace_rules (
            rule_id, name, pattern, replacement, is_regex, scope,
            scope_title, scope_content, exclude_scope, enabled,
            rule_order, raw_json, updated_at, deleted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        ON CONFLICT(rule_id) DO UPDATE SET
            name = excluded.name,
            pattern = excluded.pattern,
            replacement = excluded.replacement,
            is_regex = excluded.is_regex,
            scope = excluded.scope,
            scope_title = excluded.scope_title,
            scope_content = excluded.scope_content,
            exclude_scope = excluded.exclude_scope,
            enabled = excluded.enabled,
            rule_order = excluded.rule_order,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at,
            deleted_at = NULL
        """,
        (
            norm["rule_id"],
            norm["name"],
            norm["pattern"],
            norm["replacement"],
            norm["is_regex"],
            norm["scope"],
            norm["scope_title"],
            norm["scope_content"],
            norm["exclude_scope"],
            norm["enabled"],
            norm["rule_order"],
            norm["raw_json"],
            ts,
        ),
    )
    db.conn.commit()
    norm["updated_at"] = ts
    norm["deleted_at"] = None
    return norm


def import_replace_rules(db: ReaderDB, items: list[dict[str, Any]]) -> dict[str, Any]:
    imported = 0
    skipped = 0
    rule_ids: list[str] = []
    for item in items or []:
        if not isinstance(item, dict):
            skipped += 1
            continue
        pattern = item.get("pattern") if item.get("pattern") is not None else item.get("regex")
        if not pattern:
            skipped += 1
            continue
        saved = upsert_replace_rule(db, item)
        rule_ids.append(saved["rule_id"])
        imported += 1
    return {"imported": imported, "skipped": skipped, "rule_ids": rule_ids}


def soft_delete_replace_rule(db: ReaderDB, rule_id: str) -> bool:
    cur = db.conn.execute(
        "UPDATE replace_rules SET deleted_at = ?, updated_at = ? "
        "WHERE rule_id = ? AND deleted_at IS NULL",
        (now_ms(), now_ms(), rule_id),
    )
    db.conn.commit()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# TxtTocRule helpers & anchor-preserving re-split
# ---------------------------------------------------------------------------


def get_default_txt_toc_rules() -> list[dict[str, Any]]:
    return [
        {
            "rule_id": "txt_toc_zh_chapter",
            "name": "标准中文章节（第X章/回/节/卷/话）",
            "rule": r"^[ \t\u3000]*(?:第[ \t]{0,3}[零一二三四五六七八九十百千万〇两0-9]+[ \t]{0,3}[章回节卷集部篇话幕])(?:[ \t\u3000:：\-—、.].*)?$",
            "example": "第一章 启程 / 第12话 异变",
            "enabled": 1,
            "rule_order": 10,
            "serial_number": 1,
        },
        {
            "rule_id": "txt_toc_num_chapter",
            "name": "数字分隔标题（1. / 01、/ 12：）",
            "rule": r"^[ \t\u3000]*\d{1,5}[.、:：\-—\s]+[^\n]{1,40}$",
            "example": "01. 序幕 / 12、暗流涌动",
            "enabled": 1,
            "rule_order": 20,
            "serial_number": 2,
        },
        {
            "rule_id": "txt_toc_cn_num_chapter",
            "name": "大写数字分隔标题（一、/ 二十四章）",
            "rule": r"^[ \t\u3000]*[零一二两三四五六七八九十百千万〇]{1,10}(?:[章回节卷话]|[、.:：\s]+)[^\n]{0,36}$",
            "example": "一、初见 / 二十四章 风起",
            "enabled": 1,
            "rule_order": 25,
            "serial_number": 3,
        },
        {
            "rule_id": "txt_toc_en_chapter",
            "name": "英文 Chapter / Section / Episode",
            "rule": r"^[ \t]*(?:Chapter|CHAPTER|Section|SECTION|Part|PART|Episode|EPISODE)\s*[0-9IVX]+(?:[ \t:\-\.].*)?$",
            "example": "Chapter 1: Beginning",
            "enabled": 1,
            "rule_order": 30,
            "serial_number": 4,
        },
        {
            "rule_id": "txt_toc_extra",
            "name": "序章 / 楔子 / 番外 / 尾声 / 后记",
            "rule": r"^[ \t\u3000]*(?:序章|序言|楔子|前言|引子|终章|尾声|后记|番外[零一二三四五六七八九十百千〇两0-9]*)(?:[ \t\u3000:：\-—].*)?$",
            "example": "番外一 旧日 / 楔子",
            "enabled": 1,
            "rule_order": 40,
            "serial_number": 5,
        },
        {
            "rule_id": "txt_toc_vol_prefix",
            "name": "卷/章/部前置（卷五 / 上卷 / 正文）",
            "rule": r"^[ \t\u3000]*(?:(?:上|中|下|外|前|后)?[卷部篇]|正文(?!完|结))[ \t\u3000]*[零一二两三四五六七八九十百千〇0-9]*[ \t\u3000:：\-—][^\n]{1,36}$",
            "example": "卷五 群星归位 / 正文 初始",
            "enabled": 1,
            "rule_order": 45,
            "serial_number": 6,
        },
        {
            "rule_id": "txt_toc_bracket_chapter",
            "name": "方括号/书名号章节（【第一章】/『第1话』）",
            "rule": r"^[ \t\u3000]*[【\[『「〈](?:第?[零一二两三四五六七八九十百千〇0-9]+[章回节卷话]?|序章|楔子|番外)[^\n]{0,36}[】\]』」〉]?$",
            "example": "【第一章 黎明】",
            "enabled": 1,
            "rule_order": 50,
            "serial_number": 7,
        },
        {
            "rule_id": "txt_toc_symbol_star",
            "name": "星标/符号章节（☆、/ ★ / ◆ 晋江常见）",
            "rule": r"^[ \t\u3000]*[☆★◇◆●○※][\u3000\s、.:：]*[^\n]{1,36}$",
            "example": "☆、第1章 偶遇",
            "enabled": 1,
            "rule_order": 55,
            "serial_number": 8,
        },
        {
            "rule_id": "txt_toc_suffix_paren_num",
            "name": "标题末尾括号序号（正文(12) / 标题（3））",
            "rule": r"^[ \t\u3000]*[^\s\n]{1,24}[(（]\d{1,5}[)）][ \t\u3000]*$",
            "example": "长夜将明(12)",
            "enabled": 0,
            "rule_order": 60,
            "serial_number": 9,
        },
        {
            "rule_id": "txt_toc_decor_line",
            "name": "装饰符包裹标题（===标题=== / ---第1章---）",
            "rule": r"^[ \t\u3000]*[=\-\*#]{2,6}[ \t]*[^\n]{1,36}[ \t]*[=\-\*#]{2,6}[ \t]*$",
            "example": "=== 第一章 初入江湖 ===",
            "enabled": 0,
            "rule_order": 65,
            "serial_number": 10,
        },
        {
            "rule_id": "txt_toc_pure_num",
            "name": "纯数字标题（1 / 012）",
            "rule": r"^[ \t\u3000]*\d{1,5}\.?[ \t\u3000]*$",
            "example": "12",
            "enabled": 0,
            "rule_order": 70,
            "serial_number": 11,
        },
    ]


def seed_default_txt_toc_rules_if_empty(db: ReaderDB) -> int:
    row = db.conn.execute(
        "SELECT COUNT(*) AS cnt FROM txt_toc_rules WHERE deleted_at IS NULL"
    ).fetchone()
    if row and int(row["cnt"]) > 0:
        return 0
    defaults = get_default_txt_toc_rules()
    ts = now_ms()
    for r in defaults:
        db.conn.execute(
            """
            INSERT OR REPLACE INTO txt_toc_rules (
                rule_id, name, rule, example, enabled,
                rule_order, serial_number, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                r["rule_id"],
                r["name"],
                r["rule"],
                r["example"],
                r["enabled"],
                r["rule_order"],
                r["serial_number"],
                ts,
            ),
        )
    db.conn.commit()
    return len(defaults)


def list_txt_toc_rules(db: ReaderDB, enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = (
        "SELECT rule_id, name, rule, example, enabled, rule_order, "
        "serial_number, updated_at, deleted_at "
        "FROM txt_toc_rules WHERE deleted_at IS NULL"
    )
    if enabled_only:
        sql += " AND enabled = 1"
    sql += " ORDER BY rule_order ASC, serial_number ASC"
    rows = db.conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def import_txt_toc_rules(db: ReaderDB, items: list[dict[str, Any]]) -> dict[str, Any]:
    imported = 0
    skipped = 0
    rule_ids: list[str] = []
    ts = now_ms()
    for item in items or []:
        if not isinstance(item, dict):
            skipped += 1
            continue
        rule_text = str(item.get("rule") or "").strip()
        if not rule_text:
            skipped += 1
            continue
        name = str(item.get("name") or rule_text[:30]).strip()
        example = str(item.get("example") or "").strip()
        enabled = int(_as_bool(item.get("enabled", item.get("enable", True)), True))
        rule_order = _as_int(item.get("rule_order", item.get("order", 0)), 0)
        serial_number = _as_int(item.get("serial_number", item.get("serialNumber", 0)), 0)
        raw_id = item.get("rule_id") or item.get("id")
        rule_id = str(raw_id).strip() if raw_id else _make_rule_id("tr", f"{name}|{rule_text}")

        db.conn.execute(
            """
            INSERT INTO txt_toc_rules (
                rule_id, name, rule, example, enabled,
                rule_order, serial_number, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(rule_id) DO UPDATE SET
                name = excluded.name,
                rule = excluded.rule,
                example = excluded.example,
                enabled = excluded.enabled,
                rule_order = excluded.rule_order,
                serial_number = excluded.serial_number,
                updated_at = excluded.updated_at,
                deleted_at = NULL
            """,
            (rule_id, name, rule_text, example, enabled, rule_order, serial_number, ts),
        )
        rule_ids.append(rule_id)
        imported += 1
    db.conn.commit()
    return {"imported": imported, "skipped": skipped, "rule_ids": rule_ids}


def soft_delete_txt_toc_rule(db: ReaderDB, rule_id: str) -> bool:
    cur = db.conn.execute(
        "UPDATE txt_toc_rules SET deleted_at = ?, updated_at = ? "
        "WHERE rule_id = ? AND deleted_at IS NULL",
        (now_ms(), now_ms(), rule_id),
    )
    db.conn.commit()
    return cur.rowcount > 0


def split_txt_with_toc_rule(full_text: str, rule_regex: str) -> list[dict[str, Any]]:
    """Split full_text into chapters using rule_regex with exact char_offset.

    Falls back to fixed 4000-character chunks when the regex matches nothing.
    """
    text = full_text or ""
    if not text:
        return []

    matches: list[re.Match[str]] = []
    if rule_regex:
        unsafe, _ = is_unsafe_regex(rule_regex)
        if not unsafe:
            try:
                compiled = re.compile(rule_regex, re.MULTILINE)
                matches = list(compiled.finditer(text))
            except re.error:
                matches = []

    chapters: list[dict[str, Any]] = []
    if not matches:
        chunk_size = 4000
        for idx, start in enumerate(range(0, len(text), chunk_size)):
            end = min(len(text), start + chunk_size)
            content = text[start:end]
            chapters.append(
                {
                    "chapter_index": idx,
                    "title": f"第 {idx + 1} 段",
                    "content": content,
                    "char_offset": start,
                    "char_count": len(content),
                }
            )
        return chapters

    # Preserve preamble if first match starts well after offset 0
    if matches[0].start() > 0 and text[: matches[0].start()].strip():
        pre_content = text[: matches[0].start()]
        chapters.append(
            {
                "chapter_index": 0,
                "title": "前言",
                "content": pre_content,
                "char_offset": 0,
                "char_count": len(pre_content),
            }
        )

    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        title = m.group(0).strip()[:120] or f"第 {len(chapters) + 1} 章"
        content = text[start:end]
        chapters.append(
            {
                "chapter_index": len(chapters),
                "title": title,
                "content": content,
                "char_offset": start,
                "char_count": len(content),
            }
        )
    return chapters


def make_text_fingerprint(text: str, local_offset: int = 0, length: int = 32) -> str:
    """Extract a whitespace-stripped fingerprint of up to `length` chars."""
    if not text:
        return ""
    start = max(0, min(local_offset, len(text)))
    compact = re.sub(r"\s+", "", text[start : start + max(length * 4, 128)])
    return compact[:length]


def _find_fingerprint_offset(
    full_text: str,
    fingerprint: str,
    hint_offset: int,
    window: int = 5000,
) -> int | None:
    if not full_text or not fingerprint or len(fingerprint) < 6:
        return None
    target_fp = re.sub(r"\s+", "", fingerprint)
    if len(target_fp) < 6:
        return None

    def _search_range(lo: int, hi: int) -> int | None:
        sub = full_text[lo:hi]
        pos = sub.find(target_fp)
        if pos != -1:
            return lo + pos
        # Fallback: map whitespace-stripped characters back to original indices
        stripped_chars: list[str] = []
        orig_indices: list[int] = []
        for idx, ch in enumerate(sub):
            if not ch.isspace():
                stripped_chars.append(ch)
                orig_indices.append(lo + idx)
        stripped = "".join(stripped_chars)
        spos = stripped.find(target_fp)
        if spos != -1:
            return orig_indices[spos]
        return None

    lo = max(0, hint_offset - window)
    hi = min(len(full_text), hint_offset + window)
    hit = _search_range(lo, hi)
    if hit is not None:
        return hit
    return _search_range(0, len(full_text))


def remap_offset_to_new_chapters(
    full_text: str,
    new_chapters: list[dict[str, Any]],
    old_char_offset: int,
    old_fingerprint: str = "",
) -> tuple[int, int, str]:
    """Map an old global char offset/fingerprint to (chapter_index, local_offset, title)."""
    if not new_chapters:
        return 0, max(0, int(old_char_offset or 0)), ""

    hint = max(0, min(int(old_char_offset or 0), len(full_text)))
    resolved_offset = _find_fingerprint_offset(full_text, old_fingerprint or "", hint)
    global_offset = resolved_offset if resolved_offset is not None else hint

    chosen = new_chapters[0]
    for i, ch in enumerate(new_chapters):
        start = int(ch.get("char_offset", 0))
        next_start = (
            int(new_chapters[i + 1].get("char_offset", len(full_text)))
            if i + 1 < len(new_chapters)
            else len(full_text) + 1
        )
        if start <= global_offset < next_start:
            chosen = ch
            break
        if global_offset >= start:
            chosen = ch

    new_idx = int(chosen.get("chapter_index", 0))
    new_local = max(0, global_offset - int(chosen.get("char_offset", 0)))
    new_title = str(chosen.get("title") or "")
    return new_idx, new_local, new_title


def re_split_local_book_toc(
    db: ReaderDB,
    book_id: str,
    full_text: str,
    rule_id: str,
    rule_regex: str,
) -> dict[str, Any]:
    """Re-split a local TXT book's chapters and remap all progress/bookmark/anchor offsets."""
    new_chapters = split_txt_with_toc_rule(full_text, rule_regex)
    ts = now_ms()

    # Load old chapter offsets before replacing them
    old_chapters_rows = db.conn.execute(
        "SELECT chapter_index, char_offset FROM chapters WHERE book_id = ? ORDER BY chapter_index ASC",
        (book_id,),
    ).fetchall()
    old_offset_map = {int(r["chapter_index"]): int(r["char_offset"] or 0) for r in old_chapters_rows}

    def _old_global(chap_idx: int, local_off: int) -> int:
        return old_offset_map.get(int(chap_idx or 0), 0) + max(0, int(local_off or 0))

    # Replace chapters table rows for book_id
    db.conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
    for ch in new_chapters:
        db.conn.execute(
            """
            INSERT INTO chapters (
                book_id, chapter_index, title, char_offset, char_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                ch["chapter_index"],
                ch["title"],
                ch["char_offset"],
                ch["char_count"],
                ts,
            ),
        )

    # 1. Remap books reading progress
    book_updated = False
    book_row = db.conn.execute(
        "SELECT dur_chapter_index, dur_chapter_title, dur_char_offset, dur_text_fingerprint "
        "FROM books WHERE book_id = ?",
        (book_id,),
    ).fetchone()
    if book_row is not None:
        old_g = _old_global(book_row["dur_chapter_index"] or 0, book_row["dur_char_offset"] or 0)
        new_idx, new_local, new_title = remap_offset_to_new_chapters(
            full_text, new_chapters, old_g, book_row["dur_text_fingerprint"] or ""
        )
        new_fp = make_text_fingerprint(full_text, old_g)
        db.conn.execute(
            """
            UPDATE books
            SET total_chapters = ?, toc_rule_id = ?,
                dur_chapter_index = ?, dur_chapter_title = ?, dur_char_offset = ?,
                dur_text_fingerprint = ?, updated_at = ?
            WHERE book_id = ?
            """,
            (len(new_chapters), rule_id, new_idx, new_title, new_local, new_fp, ts, book_id),
        )
        book_updated = True

    # 2. Remap bookmarks
    bm_rows = db.conn.execute(
        "SELECT bookmark_id, chapter_index, char_offset, text_fingerprint "
        "FROM bookmarks WHERE book_id = ?",
        (book_id,),
    ).fetchall()
    bookmarks_remapped = 0
    for bm in bm_rows:
        old_g = _old_global(bm["chapter_index"] or 0, bm["char_offset"] or 0)
        new_idx, new_local, new_title = remap_offset_to_new_chapters(
            full_text, new_chapters, old_g, bm["text_fingerprint"] or ""
        )
        db.conn.execute(
            """
            UPDATE bookmarks
            SET chapter_index = ?, chapter_title = ?, char_offset = ?, updated_at = ?
            WHERE bookmark_id = ?
            """,
            (new_idx, new_title, new_local, ts, bm["bookmark_id"]),
        )
        bookmarks_remapped += 1

    # 3. Remap AI virtual chapter anchors
    vc_rows = db.conn.execute(
        "SELECT vchap_id, after_chapter_index, anchor_char_offset, anchor_fingerprint "
        "FROM ai_virtual_chapters WHERE book_id = ?",
        (book_id,),
    ).fetchall()
    anchors_remapped = 0
    for vc in vc_rows:
        old_g = _old_global(vc["after_chapter_index"] or 0, vc["anchor_char_offset"] or 0)
        new_idx, new_local, _ = remap_offset_to_new_chapters(
            full_text, new_chapters, old_g, vc["anchor_fingerprint"] or ""
        )
        db.conn.execute(
            """
            UPDATE ai_virtual_chapters
            SET after_chapter_index = ?, anchor_char_offset = ?, updated_at = ?
            WHERE vchap_id = ?
            """,
            (new_idx, new_local, ts, vc["vchap_id"]),
        )
        anchors_remapped += 1

    db.conn.commit()
    return {
        "book_id": book_id,
        "rule_id": rule_id,
        "chapter_count": len(new_chapters),
        "total_chapters": len(new_chapters),
        "book_progress_remapped": book_updated,
        "bookmarks_remapped": bookmarks_remapped,
        "virtual_anchors_remapped": anchors_remapped,
    }
