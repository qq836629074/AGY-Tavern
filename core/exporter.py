"""Offline single-file HTML & Markdown Story Exporter for AGY-Tavern.

100% pure Python stdlib (html, re, json). Produces zero-external-dependency
archival ebooks from any active branch of a Tavern session.
"""

from __future__ import annotations

import base64
import html
import io
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .agy_transcript import needs_prose_recovery, recover_antigravity_prose
from .avatar_gen import detect_image_mime
from .models import safe_id_path, slugify

if TYPE_CHECKING:
    from .session import TavernStore


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _strip_meta_noise(text: str) -> str:
    """Ensure no stray hidden meta blocks leak into exported story prose."""
    cleaned = re.sub(r"<!--\s*META[\s\S]*?META\s*-->", "", str(text or ""))
    return cleaned.strip()


_OOC_LINE_RE = re.compile(
    r"^\s*(?:[（(\[【]\s*OOC\s*[:：]?[\s\S]*?[）)\]】]|OOC\s*[:：].*)$",
    re.IGNORECASE,
)
_OPTIONS_HEADER_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:行动选项|可选行动|接下来你可以|你的选择|分支选项|下一步行动)(?:\*{1,2})?\s*[:：]?\s*$"
)
_OPTION_ITEM_RE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:[A-Da-d1-4][.、．\)\]]\s+|\[\s*[A-Da-d1-4]\s*\]\s*|\*\*[A-Da-d1-4][.、．]\*\*)"
)


def _strip_story_noise(text: str, *, strip_ooc: bool = True) -> str:
    """Remove META blocks, optional standalone OOC debug lines, and trailing action-choice blocks."""
    cleaned = _strip_meta_noise(text).replace("\r\n", "\n")
    if not strip_ooc or not cleaned:
        return cleaned
    lines = cleaned.split("\n")
    # 1. Strip standalone OOC lines
    kept = [ln for ln in lines if not _OOC_LINE_RE.match(ln)]
    # 2. Trim trailing option blocks if introduced by a recognized heading
    cut_idx = len(kept)
    for i in range(len(kept) - 1, max(-1, len(kept) - 14), -1):
        s = kept[i].strip()
        if not s:
            continue
        if _OPTIONS_HEADER_RE.match(s):
            tail = [t for t in kept[i + 1 :] if t.strip()]
            if tail and sum(1 for t in tail if _OPTION_ITEM_RE.match(t)) >= max(1, len(tail) - 1):
                cut_idx = i
                break
    out = "\n".join(kept[:cut_idx])
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _load_character_avatar_bytes(store: TavernStore, char_id: str) -> tuple[bytes, str, str] | None:
    """Return (raw_bytes, ext, mime) for the character's local avatar if present."""
    cid = str(char_id or "").strip()
    if not cid:
        return None
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        try:
            p = safe_id_path(store.avatars_dir, cid, ext)
        except ValueError:
            return None
        if p.exists() and p.is_file():
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if not raw or len(raw) > 4 * 1024 * 1024:
                continue
            mime = detect_image_mime(raw)
            if mime:
                norm_ext = ".jpg" if mime == "image/jpeg" else ext
                return raw, norm_ext, mime
    return None


def _load_character_avatar_data_url(store: TavernStore, char_id: str) -> str:
    """Return an inline Base64 data URL for the character's local avatar if present."""
    found = _load_character_avatar_bytes(store, char_id)
    if not found:
        return ""
    raw, _ext, mime = found
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _collect_export_context(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    include_player_turns: bool = True,
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    session = store.get_session(session_id=session_id)
    char = store.get_character(session["character_id"])
    persona = store.get_persona(session["persona_id"])
    char_avatar_data_url = _load_character_avatar_data_url(store, str(session.get("character_id") or ""))
    chain = store.get_branch_chain(session)
    scenario = session.get("scenario") if isinstance(session.get("scenario"), dict) else None
    raw_ents = session.get("entities")
    if isinstance(raw_ents, dict):
        entities = [e for e in raw_ents.values() if isinstance(e, dict)]
    elif isinstance(raw_ents, list):
        entities = [e for e in raw_ents if isinstance(e, dict)]
    else:
        entities = []

    recovery = (
        recover_antigravity_prose(store, session, chain, brain_dir=brain_dir)
        if recover_antigravity
        else {
            "prose_by_floor": {},
            "summary_only_total": sum(
                1
                for n in chain
                if needs_prose_recovery(n)
            ),
            "recovered_count": 0,
            "missing_floors": [
                int(n.get("floor", 0))
                for n in chain
                if needs_prose_recovery(n)
            ],
            "sources": [],
        }
    )
    prose_by_floor: dict[int, str] = recovery.get("prose_by_floor") or {}

    title = (
        str(scenario.get("name") or "").strip()
        if scenario
        else f"{char.get('name', '未知角色')} · 剧场物语"
    )
    world = (
        str(scenario.get("world") or "").strip()
        if scenario
        else str(persona.get("world") or "AGY-Tavern 剧场")
    )

    items: list[dict[str, Any]] = []
    total_chars = 0
    for node in chain:
        role = str(node.get("role") or "assistant")
        if role == "user" and not include_player_turns:
            continue
        floor_num = int(node.get("floor", 0))
        was_summary_only = needs_prose_recovery(node)
        recovered_text = prose_by_floor.get(floor_num, "") if was_summary_only else ""
        if recovered_text:
            text = _strip_meta_noise(recovered_text)
            is_summary_only = False
            recovered_from_agy = True
        else:
            text = _strip_meta_noise(store.node_text(node))
            is_summary_only = was_summary_only
            recovered_from_agy = False
        if not text:
            continue
        total_chars += len(text)
        st = node.get("state") or {}
        items.append(
            {
                "id": str(node.get("id") or ""),
                "floor": floor_num,
                "role": role,
                "speaker": char.get("name", "角色") if role == "assistant" else persona.get("name", "主角"),
                "title": str(node.get("title") or (f"第 {floor_num} 楼" if role == "assistant" else "")),
                "text": text,
                "is_summary_only": is_summary_only,
                "recovered_from_agy": recovered_from_agy,
                "time": str(st.get("time") or ""),
                "location": str(st.get("location") or ""),
                "weather": str(st.get("weather") or ""),
                "chapter": str((st.get("custom") or {}).get("当前章节") or ""),
                "act_clear": node.get("act_clear") if isinstance(node.get("act_clear"), dict) else None,
                "discovered_npcs": list(node.get("discovered_npcs") or []),
                "promoted_companions": list(node.get("promoted_companions") or []),
                "timestamp": str(node.get("timestamp") or ""),
            }
        )

    return {
        "session_id": session["id"],
        "character_id": str(session.get("character_id") or ""),
        "branch": str(session.get("active_branch") or "main"),
        "title": title,
        "world": world,
        "character_name": str(char.get("name") or ""),
        "character_avatar_data_url": char_avatar_data_url,
        "persona_name": str(persona.get("name") or "主角"),
        "summary": str(session.get("memory_summary") or "").strip(),
        "entities": entities,
        "items": items,
        "total_chars": total_chars,
        "summary_only_total": int(recovery.get("summary_only_total") or 0),
        "recovered_count": int(recovery.get("recovered_count") or 0),
        "missing_floors": list(recovery.get("missing_floors") or []),
        "exported_at": _now_iso()[:19].replace("T", " "),
    }


def inspect_session_export(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Preview export metrics including Antigravity fast-play transcript recovery."""
    ctx_recovered = _collect_export_context(
        store,
        session_id=session_id,
        recover_antigravity=recover_antigravity,
        include_player_turns=True,
        brain_dir=brain_dir,
    )
    asst_items = [it for it in ctx_recovered["items"] if it["role"] == "assistant"]
    return {
        "session_id": ctx_recovered["session_id"],
        "title": ctx_recovered["title"],
        "branch": ctx_recovered["branch"],
        "total_items": len(ctx_recovered["items"]),
        "scene_count": len(asst_items),
        "total_chars": ctx_recovered["total_chars"],
        "summary_only_total": ctx_recovered["summary_only_total"],
        "recovered_count": ctx_recovered["recovered_count"],
        "missing_count": len(ctx_recovered["missing_floors"]),
        "missing_floors": ctx_recovered["missing_floors"][:12],
    }


def _export_filename(title: str, branch: str, ext: str) -> str:
    base = slugify(title)[:64].strip("_") or "story"
    br = slugify(branch)[:24].strip("_") or "main"
    return f"{base}_{br}.{ext}"


def export_session_markdown(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    include_player_turns: bool = True,
    brain_dir: Path | str | None = None,
) -> tuple[str, str]:
    """Export current branch of a session as clean archival Markdown."""
    ctx = _collect_export_context(
        store,
        session_id=session_id,
        recover_antigravity=recover_antigravity,
        include_player_turns=include_player_turns,
        brain_dir=brain_dir,
    )
    lines: list[str] = [
        f"# {ctx['title']}",
        "",
        f"> **世界观**：{ctx['world']}  ",
        f"> **主角**：{ctx['persona_name']} · **领衔角色**：{ctx['character_name']}  ",
        f"> **时间线分支**：`{ctx['branch']}` · **共 {len(ctx['items'])} 条记录 / {ctx['total_chars']:,} 字** · 导出于 {ctx['exported_at']}",
        "",
    ]
    if ctx["recovered_count"] > 0:
        lines.insert(
            5,
            f"> **反重力正文还原**：已从本地 Antigravity 对话日志无损恢复 {ctx['recovered_count']} / {ctx['summary_only_total']} 幕完整长文  ",
        )
    if ctx["summary"]:
        lines.extend(["## 故事提要", "", ctx["summary"], ""])

    companions = [e for e in ctx["entities"] if e.get("tier") == "companion"]
    if companions:
        lines.append("## 同行伙伴")
        lines.append("")
        for c in companions:
            role_txt = f"（{c.get('role')}）" if c.get("role") else ""
            lines.append(f"- **{c.get('name', '未命名')}**{role_txt} · 好感 {int(c.get('affection', 50))}")
        lines.append("")

    lines.extend(["---", ""])

    for it in ctx["items"]:
        if it["role"] == "user":
            lines.append(f"> **{it['speaker']}**：")
            for p in it["text"].splitlines():
                lines.append(f"> {p}")
            lines.append("")
        else:
            heading = it["title"] or f"第 {it['floor']} 楼"
            meta_bits = [b for b in (it["time"], it["location"], it["weather"]) if b]
            if it.get("is_summary_only"):
                meta_bits.append("⚡ 极速速记节选")
            lines.append(f"### F{it['floor']} · {heading}")
            if meta_bits:
                lines.append(f"*{' · '.join(meta_bits)}*")
            lines.append("")
            lines.append(it["text"])
            lines.append("")
            ac = it.get("act_clear")
            if ac:
                clr_title = ac.get("cleared_title") or "阶段目标"
                nxt_title = ac.get("next_title") or "全章完结"
                lines.append(f"> 🏆 **章节通关**：已完成「{clr_title}」 → 下一幕：{nxt_title}")
                lines.append("")
            lines.extend(["---", ""])

    fname = _export_filename(ctx["title"], ctx["branch"], "md")
    return fname, "\n".join(lines).strip() + "\n"


def _render_inline_md_html(text: str) -> str:
    safe = html.escape(text)
    safe = re.sub(r"`([^`\n]+?)`", r"<code>\1</code>", safe)
    safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
    safe = re.sub(r"\*([^*\n]+?)\*", r"<em>\1</em>", safe)
    return safe


def _render_prose_paragraphs_html(raw_text: str) -> str:
    """Safely render story prose (escaped HTML + quotes, rules, headings, bold/italic/code)."""
    blocks = re.split(r"\n{2,}", raw_text.replace("\r\n", "\n").strip())
    out: list[str] = []
    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        if re.fullmatch(r"[-*_]{3,}", blk):
            out.append('<hr class="scene-sep" />')
            continue
        hm = re.match(r"^(#{1,4})\s+(.+)$", blk)
        if hm and "\n" not in blk:
            out.append(f'<h3 class="prose-h3">{_render_inline_md_html(hm.group(2).strip())}</h3>')
            continue
        blk_lines = blk.splitlines()
        if all(ln.lstrip().startswith(">") for ln in blk_lines):
            q_lines = [re.sub(r"^\s*>\s?", "", ln) for ln in blk_lines]
            inner = "<br>".join(_render_inline_md_html(ql) for ql in q_lines)
            out.append(f"<blockquote>{inner}</blockquote>")
            continue
        rendered_lines = [_render_inline_md_html(ln) for ln in blk_lines]
        out.append(f"<p>{'<br>'.join(rendered_lines)}</p>")
    return "\n".join(out)


def export_session_html(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    include_player_turns: bool = True,
    brain_dir: Path | str | None = None,
) -> tuple[str, str]:
    """Export current branch of a session as a self-contained offline hardcover HTML ebook."""
    ctx = _collect_export_context(
        store,
        session_id=session_id,
        recover_antigravity=recover_antigravity,
        include_player_turns=include_player_turns,
        brain_dir=brain_dir,
    )
    e = html.escape

    toc_links: list[str] = []
    body_blocks: list[str] = []

    for it in ctx["items"]:
        anchor = f"floor-{it['floor']}-{e(it['id'])}"
        if it["role"] == "user":
            body_blocks.append(
                f"""<div class="player-turn">
  <div class="player-label">✦ {e(it['speaker'])} 的行动</div>
  <div class="player-text">{_render_prose_paragraphs_html(it['text'])}</div>
</div>"""
            )
            continue

        heading = it["title"] or f"第 {it['floor']} 幕"
        toc_links.append(
            f'<a class="toc-item" href="#{anchor}"><span class="toc-f">F{it["floor"]}</span><span>{e(heading)}</span></a>'
        )
        meta_bits = [b for b in (it["time"], it["location"], it["weather"], it["chapter"]) if b]
        meta_html = (
            f'<div class="scene-meta">{" · ".join(e(b) for b in meta_bits)}</div>'
            if meta_bits
            else ""
        )

        clear_html = ""
        ac = it.get("act_clear")
        if ac:
            clr_title = e(str(ac.get("cleared_title") or "阶段章节"))
            nxt_title = e(str(ac.get("next_title") or "全章完结"))
            clear_html = f"""<div class="act-clear-card">
  <div class="act-clear-badge">🏆 ACT CLEAR · 章节通关</div>
  <div class="act-clear-title">已完成：{clr_title}</div>
  <div class="act-clear-next">下一幕启程 → {nxt_title}</div>
</div>"""

        badges: list[str] = []
        if it.get("is_summary_only"):
            badges.append('<span class="badge summary">⚡ 极速速记节选（未命中本地原对话日志）</span>')
        for nm in it.get("discovered_npcs") or []:
            badges.append(f'<span class="badge">✨ 新登场：{e(str(nm))}</span>')
        for nm in it.get("promoted_companions") or []:
            badges.append(f'<span class="badge gold">🤝 结伴同行：{e(str(nm))}</span>')
        badge_html = f'<div class="scene-badges">{"".join(badges)}</div>' if badges else ""

        body_blocks.append(
            f"""<article class="scene" id="{anchor}">
  <header class="scene-head">
    <div class="scene-floor">FLOOR {it['floor']}</div>
    <h2>{e(heading)}</h2>
    {meta_html}
  </header>
  <div class="prose">{_render_prose_paragraphs_html(it['text'])}</div>
  {badge_html}
  {clear_html}
</article>"""
        )

    companions = [x for x in ctx["entities"] if x.get("tier") == "companion"]
    cast_html = ""
    if companions:
        chips = "".join(
            f'<span class="cast-chip">⭐ {e(str(c.get("name", "")))} · 好感 {int(c.get("affection", 50))}</span>'
            for c in companions[:12]
        )
        cast_html = f'<div class="cast-row">{chips}</div>'

    cover_avatar_html = (
        f'<img class="cover-avatar-img" src="{ctx["character_avatar_data_url"]}" alt="{e(ctx["character_name"])}" />'
        if ctx.get("character_avatar_data_url")
        else '<div class="cover-avatar-fallback" aria-hidden="true">🔮</div>'
    )

    summary_html = (
        f'<section class="summary-box"><h3>📖 故事提要</h3><p>{e(ctx["summary"])}</p></section>'
        if ctx["summary"]
        else ""
    )

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{e(ctx['title'])} — AGY-Tavern 精装典藏书</title>
<style>
  :root {{
    --bg: #0e1019; --paper: #161926; --card: #1d2133; --border: rgba(255,255,255,0.09);
    --text: #e7e9f5; --muted: #98a0be; --accent: #9b87ff; --gold: #eab96d;
    --player-bg: rgba(155,135,255,0.10);
  }}
  body.paper-theme {{
    --bg: #efe8d8; --paper: #faf5e8; --card: #f2ead8; --border: rgba(74,56,34,0.16);
    --text: #2c241b; --muted: #6d5c48; --accent: #7a4c9e; --gold: #a86b18;
    --player-bg: rgba(122,76,158,0.08);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; background: var(--bg); color: var(--text);
    font-family: "Noto Serif SC", "Songti SC", "Microsoft YaHei", Georgia, serif;
    line-height: 1.9; transition: background 0.2s, color 0.2s;
  }}
  .layout {{ display: flex; min-height: 100vh; }}
  .sidebar {{
    width: 260px; flex-shrink: 0; background: var(--paper); border-right: 1px solid var(--border);
    padding: 20px 14px; position: sticky; top: 0; height: 100vh; overflow-y: auto;
  }}
  .sidebar h4 {{ margin: 0 0 12px; font-size: 13px; color: var(--muted); letter-spacing: 0.08em; }}
  .toc-item {{
    display: flex; gap: 8px; align-items: baseline; padding: 6px 8px; border-radius: 7px;
    color: var(--text); text-decoration: none; font-size: 13px; line-height: 1.45;
  }}
  .toc-item:hover {{ background: var(--card); color: var(--accent); }}
  .toc-f {{ font-family: monospace; font-size: 11px; color: var(--accent); flex-shrink: 0; }}
  .main {{ flex: 1; padding: 36px 24px 80px; max-width: 860px; margin: 0 auto; width: 100%; }}
  .toolbar {{
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
    margin-bottom: 24px; font-family: system-ui, -apple-system, sans-serif;
  }}
  .btn {{
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 6px 12px; cursor: pointer; font-size: 12.5px;
  }}
  .btn:hover {{ border-color: var(--accent); }}
  .cover {{
    background: var(--paper); border: 1px solid var(--border); border-radius: 16px;
    padding: 28px 30px; margin-bottom: 28px;
  }}
  .cover-head {{ display: flex; align-items: center; gap: 18px; }}
  .cover-avatar-img, .cover-avatar-fallback {{
    width: 68px; height: 68px; border-radius: 16px; flex-shrink: 0;
    border: 1.5px solid rgba(155,135,255,0.42);
    box-shadow: 0 6px 20px rgba(0,0,0,0.28);
  }}
  .cover-avatar-img {{ object-fit: cover; display: block; background: var(--card); }}
  .cover-avatar-fallback {{
    display: flex; align-items: center; justify-content: center;
    font-size: 30px; background: linear-gradient(135deg, rgba(155,135,255,0.22), rgba(234,185,109,0.16));
  }}
  .cover-title-wrap {{ min-width: 0; flex: 1; }}
  .cover-world {{ font-size: 12px; color: var(--accent); letter-spacing: 0.12em; text-transform: uppercase; }}
  .cover h1 {{ margin: 6px 0 10px; font-size: 28px; line-height: 1.3; }}
  .cover-meta {{ font-size: 13px; color: var(--muted); font-family: system-ui, sans-serif; }}
  .cast-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; font-family: system-ui, sans-serif; }}
  .cast-chip {{
    font-size: 12px; padding: 3px 10px; border-radius: 999px;
    background: var(--card); border: 1px solid var(--border);
  }}
  .summary-box {{
    background: var(--card); border-left: 3px solid var(--accent); border-radius: 10px;
    padding: 14px 18px; margin-bottom: 28px; font-size: 14.5px;
  }}
  .summary-box h3 {{ margin: 0 0 6px; font-size: 14px; color: var(--accent); }}
  .player-turn {{
    background: var(--player-bg); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 18px; margin: 22px 0; font-family: system-ui, sans-serif; font-size: 14.5px;
  }}
  .player-label {{ font-size: 12px; color: var(--accent); font-weight: 700; margin-bottom: 4px; }}
  .player-text p {{ margin: 4px 0; }}
  .scene {{
    background: var(--paper); border: 1px solid var(--border); border-radius: 14px;
    padding: 26px 30px; margin-bottom: 24px;
  }}
  .scene-head {{ border-bottom: 1px dashed var(--border); padding-bottom: 12px; margin-bottom: 18px; }}
  .scene-floor {{ font-size: 11px; color: var(--accent); font-family: monospace; letter-spacing: 0.1em; }}
  .scene-head h2 {{ margin: 4px 0 4px; font-size: 20px; }}
  .scene-meta {{ font-size: 12.5px; color: var(--muted); font-family: system-ui, sans-serif; }}
  .prose p {{ margin: 0 0 14px; text-indent: 0; font-size: 16px; }}
  .prose blockquote {{
    margin: 14px 0; padding: 10px 16px; border-left: 3px solid var(--accent);
    background: var(--card); border-radius: 0 10px 10px 0; color: var(--text); font-size: 15px;
  }}
  .prose hr.scene-sep {{ border: 0; border-top: 1px dashed var(--border); margin: 20px 0; }}
  .prose h3.prose-h3 {{ margin: 18px 0 10px; font-size: 17px; color: var(--accent); }}
  .prose code {{
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.9em;
    padding: 1px 6px; border-radius: 5px; background: var(--card); border: 1px solid var(--border);
  }}
  .scene-badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; font-family: system-ui, sans-serif; }}
  .badge {{
    font-size: 12px; padding: 3px 10px; border-radius: 999px;
    background: rgba(155,135,255,0.14); color: var(--accent);
  }}
  .badge.gold {{ background: rgba(234,185,109,0.16); color: var(--gold); }}
  .badge.summary {{ background: rgba(255,193,102,0.14); color: var(--gold); }}
  .act-clear-card {{
    margin-top: 18px; padding: 16px 20px; border-radius: 12px; text-align: center;
    background: linear-gradient(135deg, rgba(234,185,109,0.16), rgba(155,135,255,0.14));
    border: 1px solid rgba(234,185,109,0.45); font-family: system-ui, sans-serif;
  }}
  .act-clear-badge {{ font-size: 11px; letter-spacing: 0.16em; color: var(--gold); font-weight: 700; }}
  .act-clear-title {{ font-size: 17px; font-weight: 700; margin: 6px 0 4px; }}
  .act-clear-next {{ font-size: 13px; color: var(--muted); }}
  @media (max-width: 820px) {{
    .sidebar {{ display: none; }}
    .main {{ padding: 20px 14px 60px; }}
    .scene {{ padding: 18px 16px; }}
  }}
</style>
</head>
<body>
<div class="layout">
  <aside class="sidebar">
    <h4>📑 章节目录（{len(toc_links)} 幕）</h4>
    {"".join(toc_links)}
  </aside>
  <main class="main">
    <div class="toolbar">
      <span style="font-size:12px;color:var(--muted);">AGY-Tavern 离线精装典藏书 · 分支 {e(ctx['branch'])}</span>
      <button class="btn" onclick="document.body.classList.toggle('paper-theme')">🌗 切换星夜 / 羊皮纸主题</button>
    </div>
    <section class="cover">
      <div class="cover-head">
        {cover_avatar_html}
        <div class="cover-title-wrap">
          <div class="cover-world">✦ {e(ctx['world'])}</div>
          <h1>{e(ctx['title'])}</h1>
          <div class="cover-meta">
            主角：{e(ctx['persona_name'])} · 领衔：{e(ctx['character_name'])} ·
            共 {len(ctx['items'])} 条记录 · 约 {ctx['total_chars']:,} 字 · 导出于 {e(ctx['exported_at'])}
          </div>
        </div>
      </div>
      {cast_html}
    </section>
    {summary_html}
    {"".join(body_blocks)}
  </main>
</div>
</body>
</html>
"""
    fname = _export_filename(ctx["title"], ctx["branch"], "html")
    return fname, doc


def _render_prose_paragraphs_xhtml(raw_text: str) -> str:
    """Render story prose as valid XHTML 1.1 / EPUB 3 paragraphs (self-closing tags)."""
    blocks = re.split(r"\n{2,}", raw_text.replace("\r\n", "\n").strip())
    out: list[str] = []
    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        if re.fullmatch(r"[-*_]{3,}", blk):
            out.append('<hr class="scene-sep"/>')
            continue
        hm = re.match(r"^(#{1,4})\s+(.+)$", blk)
        if hm and "\n" not in blk:
            out.append(f'<h3 class="prose-h3">{_render_inline_md_html(hm.group(2).strip())}</h3>')
            continue
        blk_lines = blk.splitlines()
        if all(ln.lstrip().startswith(">") for ln in blk_lines):
            q_lines = [re.sub(r"^\s*>\s?", "", ln) for ln in blk_lines]
            inner = "<br/>".join(_render_inline_md_html(ql) for ql in q_lines)
            out.append(f"<blockquote>{inner}</blockquote>")
            continue
        rendered_lines = [_render_inline_md_html(ln) for ln in blk_lines]
        out.append(f"<p>{'<br/>'.join(rendered_lines)}</p>")
    return "\n".join(out)


def _build_story_chapters(ctx: dict[str, Any], *, strip_ooc: bool = True) -> list[dict[str, Any]]:
    """Group session items into clean novel chapters (by act/chapter name when >=2 distinct, else per scene)."""
    raw_items = ctx.get("items") or []
    distinct_chapters: list[str] = []
    for it in raw_items:
        ch_name = str(it.get("chapter") or "").strip()
        if it.get("role") == "assistant" and ch_name and ch_name not in distinct_chapters:
            distinct_chapters.append(ch_name)
    group_by_chapter = len(distinct_chapters) >= 2

    def _entry_to_parts(it: dict[str, Any]) -> tuple[str, str]:
        cleaned = _strip_story_noise(str(it.get("text") or ""), strip_ooc=strip_ooc)
        if not cleaned:
            return "", ""
        if it.get("role") == "user":
            spk = str(it.get("speaker") or "主角")
            plain = f"【{spk}】{cleaned}"
            xh = (
                f'<div class="player-turn">'
                f'<div class="player-label">✦ {html.escape(spk)}</div>'
                f'{_render_prose_paragraphs_xhtml(cleaned)}'
                f'</div>'
            )
            return plain, xh
        plain = cleaned
        xh = _render_prose_paragraphs_xhtml(cleaned)
        ac = it.get("act_clear")
        if isinstance(ac, dict):
            clr_title = str(ac.get("cleared_title") or "阶段章节").strip()
            nxt_title = str(ac.get("next_title") or "全章完结").strip()
            plain += f"\n\n—— 章节通关：已完成「{clr_title}」 → {nxt_title} ——"
            xh += (
                f'<div class="act-clear-box">'
                f'<strong>🏆 章节通关</strong>：已完成「{html.escape(clr_title)}」 → {html.escape(nxt_title)}'
                f'</div>'
            )
        return plain, xh

    chapters: list[dict[str, Any]] = []
    pending_user: list[tuple[str, str]] = []

    if group_by_chapter:
        cur_title = ""
        cur_plain: list[str] = []
        cur_xh: list[str] = []

        def _flush() -> None:
            if not cur_plain:
                return
            full_plain = "\n\n".join(cur_plain).strip()
            idx = len(chapters) + 1
            chapters.append({
                "index": idx,
                "title": cur_title or f"第 {idx} 章",
                "plain_text": full_plain,
                "xhtml_body": "\n".join(cur_xh),
                "chars": len(full_plain),
            })

        for it in raw_items:
            plain, xh = _entry_to_parts(it)
            if not plain:
                continue
            if it.get("role") == "user":
                if cur_plain:
                    cur_plain.append(plain)
                    cur_xh.append(xh)
                else:
                    pending_user.append((plain, xh))
                continue
            ch_label = str(it.get("chapter") or "").strip() or cur_title or f"第 {len(chapters) + 1} 章"
            if cur_plain and ch_label != cur_title:
                _flush()
                cur_plain = []
                cur_xh = []
            cur_title = ch_label
            if pending_user:
                for up, ux in pending_user:
                    cur_plain.append(up)
                    cur_xh.append(ux)
                pending_user = []
            sub_title = str(it.get("title") or "").strip()
            if sub_title and sub_title != cur_title:
                cur_plain.append(f"◆ {sub_title}")
                cur_xh.append(f'<h3 class="scene-sub">{html.escape(sub_title)}</h3>')
            cur_plain.append(plain)
            cur_xh.append(xh)
        _flush()
    else:
        for it in raw_items:
            plain, xh = _entry_to_parts(it)
            if not plain:
                continue
            if it.get("role") == "user":
                pending_user.append((plain, xh))
                continue
            idx = len(chapters) + 1
            raw_title = str(it.get("title") or "").strip()
            ch_title = raw_title if raw_title.startswith("第") else (f"第 {idx} 章 · {raw_title}" if raw_title else f"第 {idx} 章")
            parts_plain: list[str] = []
            parts_xh: list[str] = []
            if pending_user:
                for up, ux in pending_user:
                    parts_plain.append(up)
                    parts_xh.append(ux)
                pending_user = []
            parts_plain.append(plain)
            parts_xh.append(xh)
            full_plain = "\n\n".join(parts_plain).strip()
            chapters.append({
                "index": idx,
                "title": ch_title,
                "plain_text": full_plain,
                "xhtml_body": "\n".join(parts_xh),
                "chars": len(full_plain),
            })

    if not chapters and pending_user:
        full_plain = "\n\n".join(p for p, _ in pending_user).strip()
        chapters.append({
            "index": 1,
            "title": "第 1 章",
            "plain_text": full_plain,
            "xhtml_body": "\n".join(x for _, x in pending_user),
            "chars": len(full_plain),
        })

    return chapters


def export_session_epub(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    include_player_turns: bool = True,
    strip_ooc: bool = True,
    brain_dir: Path | str | None = None,
) -> tuple[str, bytes]:
    """Export current branch of a session as a standard EPUB 2/3 compatible ebook (pure stdlib)."""
    ctx = _collect_export_context(
        store,
        session_id=session_id,
        recover_antigravity=recover_antigravity,
        include_player_turns=include_player_turns,
        brain_dir=brain_dir,
    )
    chapters = _build_story_chapters(ctx, strip_ooc=strip_ooc)
    if not chapters:
        raise ValueError("当前存档还没有可导出的正文内容")

    e = html.escape
    book_title = str(ctx["title"] or "AGY-Tavern 剧场物语").strip()
    author_name = str(ctx["persona_name"] or "AGY-Tavern").strip()
    uid_seed = f"agy-tavern:{ctx['session_id']}:{ctx['branch']}"
    book_uid = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, uid_seed)}"
    modified_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    avatar_info = _load_character_avatar_bytes(store, str(ctx.get("character_id") or ""))

    style_css = """body {
  font-family: "Noto Serif SC", "Songti SC", "STSong", "Microsoft YaHei", serif;
  line-height: 1.8;
  margin: 0;
  padding: 0.8em 1em;
  color: #1f2329;
}
h1, h2, h3 { line-height: 1.35; margin: 0.8em 0 0.5em; }
h1.book-title { font-size: 1.6em; text-align: center; margin-top: 0.5em; }
h2.ch-title { font-size: 1.3em; border-bottom: 1px solid #d8dde6; padding-bottom: 0.35em; }
h3.scene-sub { font-size: 1.05em; color: #5b4bb7; margin-top: 1.1em; }
p { margin: 0.55em 0; text-indent: 2em; }
.meta-line { text-align: center; font-size: 0.9em; color: #5c667a; text-indent: 0; }
.cover-wrap { text-align: center; margin: 1em 0; }
.cover-wrap img { max-width: 56%; max-height: 260px; border-radius: 10px; }
.summary-box { margin: 1em 0; padding: 0.7em 0.9em; border-left: 3px solid #7c69ef; background: #f4f3fc; }
.summary-box p { text-indent: 0; }
.player-turn { margin: 0.9em 0; padding: 0.6em 0.85em; border-left: 3px solid #8a7ae6; background: #f5f6fa; }
.player-turn p { text-indent: 0; }
.player-label { font-size: 0.85em; font-weight: bold; color: #5b4bb7; margin-bottom: 0.25em; }
blockquote { margin: 0.7em 0; padding: 0.5em 0.85em; border-left: 3px solid #9aa4bf; color: #3d4452; }
hr.scene-sep { border: 0; border-top: 1px dashed #c8cdd8; margin: 1.2em 0; }
.act-clear-box { margin: 1em 0; padding: 0.65em 0.9em; border: 1px solid #e0be79; background: #fdf7e9; text-align: center; font-size: 0.92em; }
.cast-list { margin-top: 0.8em; font-size: 0.92em; }
"""

    def _xhtml_doc(doc_title: str, body_inner: str, *, extra_nav: bool = False) -> bytes:
        ns_epub = ' xmlns:epub="http://www.idpf.org/2007/ops"' if extra_nav else ""
        text = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE html>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml"{ns_epub} xml:lang="zh-CN" lang="zh-CN">\n'
            '<head>\n'
            f'  <meta charset="utf-8"/>\n'
            f'  <title>{e(doc_title)}</title>\n'
            '  <link rel="stylesheet" type="text/css" href="style.css"/>\n'
            '</head>\n'
            f'<body>\n{body_inner}\n</body>\n</html>\n'
        )
        return text.encode("utf-8")

    cover_xhtml = ""
    cover_manifest = ""
    cover_meta = ""
    cover_arc = ""
    if avatar_info:
        cov_bytes, cov_ext, cov_mime = avatar_info
        cover_arc = f"OEBPS/cover{cov_ext}"
        cover_xhtml = f'<div class="cover-wrap"><img src="cover{cov_ext}" alt="{e(ctx["character_name"] or book_title)}"/></div>'
        cover_manifest = f'    <item id="cover-img" href="cover{cov_ext}" media-type="{cov_mime}" properties="cover-image"/>\n'
        cover_meta = '    <meta name="cover" content="cover-img"/>\n'

    companions = [x for x in ctx["entities"] if x.get("tier") == "companion"]
    cast_xhtml = ""
    if companions:
        li_html = "".join(
            f'<li>{e(str(c.get("name") or ""))}（好感 {int(c.get("affection", 50))}）</li>'
            for c in companions[:12]
        )
        cast_xhtml = f'<div class="cast-list"><strong>同行伙伴</strong><ul>{li_html}</ul></div>'

    summary_xhtml = (
        f'<div class="summary-box"><strong>故事提要</strong><p>{e(ctx["summary"])}</p></div>'
        if ctx["summary"]
        else ""
    )

    title_body = (
        f'{cover_xhtml}\n'
        f'<h1 class="book-title">{e(book_title)}</h1>\n'
        f'<p class="meta-line">世界观：{e(ctx["world"])}</p>\n'
        f'<p class="meta-line">主角：{e(author_name)} · 领衔：{e(ctx["character_name"] or "角色")} · 分支：{e(ctx["branch"])}</p>\n'
        f'<p class="meta-line">共 {len(chapters)} 章 · 约 {sum(c["chars"] for c in chapters):,} 字 · 导出于 {e(ctx["exported_at"])}</p>\n'
        f'{summary_xhtml}\n'
        f'{cast_xhtml}'
    )

    manifest_items = [
        '    <item id="style" href="style.css" media-type="text/css"/>\n',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>\n',
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n',
        '    <item id="titlepage" href="title.xhtml" media-type="application/xhtml+xml"/>\n',
    ]
    spine_items = [
        '    <itemref idref="titlepage"/>\n',
    ]
    nav_lis: list[str] = ['      <li><a href="title.xhtml">扉页</a></li>']
    ncx_points: list[str] = [
        '    <navPoint id="np-0" playOrder="1"><navLabel><text>扉页</text></navLabel><content src="title.xhtml"/></navPoint>'
    ]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # 1. EPUB requires `mimetype` as the FIRST entry, uncompressed (ZIP_STORED)
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
                '  <rootfiles>\n'
                '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
                '  </rootfiles>\n'
                '</container>\n'
            ).encode("utf-8"),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr("OEBPS/style.css", style_css.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        if avatar_info and cover_arc:
            zf.writestr(cover_arc, avatar_info[0], compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/title.xhtml", _xhtml_doc(book_title, title_body), compress_type=zipfile.ZIP_DEFLATED)

        for ch in chapters:
            idx = ch["index"]
            fname = f"ch_{idx:04d}.xhtml"
            ch_id = f"ch{idx:04d}"
            ch_body = f'<h2 class="ch-title">{e(ch["title"])}</h2>\n{ch["xhtml_body"]}'
            zf.writestr(f"OEBPS/{fname}", _xhtml_doc(ch["title"], ch_body), compress_type=zipfile.ZIP_DEFLATED)
            manifest_items.append(f'    <item id="{ch_id}" href="{fname}" media-type="application/xhtml+xml"/>\n')
            spine_items.append(f'    <itemref idref="{ch_id}"/>\n')
            nav_lis.append(f'      <li><a href="{fname}">{e(ch["title"])}</a></li>')
            ncx_points.append(
                f'    <navPoint id="np-{idx}" playOrder="{idx + 1}">'
                f'<navLabel><text>{e(ch["title"])}</text></navLabel>'
                f'<content src="{fname}"/></navPoint>'
            )

        nav_body = (
            '<nav epub:type="toc" id="toc">\n'
            '  <h2>目录</h2>\n'
            '  <ol>\n' + "\n".join(nav_lis) + '\n  </ol>\n'
            '</nav>'
        )
        zf.writestr("OEBPS/nav.xhtml", _xhtml_doc("目录", nav_body, extra_nav=True), compress_type=zipfile.ZIP_DEFLATED)

        toc_ncx = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
            '  <head>\n'
            f'    <meta name="dtb:uid" content="{e(book_uid)}"/>\n'
            '    <meta name="dtb:depth" content="1"/>\n'
            '    <meta name="dtb:totalPageCount" content="0"/>\n'
            '    <meta name="dtb:maxPageNumber" content="0"/>\n'
            '  </head>\n'
            f'  <docTitle><text>{e(book_title)}</text></docTitle>\n'
            '  <navMap>\n' + "\n".join(ncx_points) + '\n  </navMap>\n'
            '</ncx>\n'
        )
        zf.writestr("OEBPS/toc.ncx", toc_ncx.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

        content_opf = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">\n'
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
            f'    <dc:identifier id="uid">{e(book_uid)}</dc:identifier>\n'
            f'    <dc:title>{e(book_title)}</dc:title>\n'
            f'    <dc:creator>{e(author_name)}</dc:creator>\n'
            '    <dc:language>zh-CN</dc:language>\n'
            f'    <meta property="dcterms:modified">{modified_iso}</meta>\n'
            f'{cover_meta}'
            '  </metadata>\n'
            '  <manifest>\n'
            f'{cover_manifest}'
            + "".join(manifest_items)
            + '  </manifest>\n'
            '  <spine toc="ncx">\n'
            + "".join(spine_items)
            + '  </spine>\n'
            '</package>\n'
        )
        zf.writestr("OEBPS/content.opf", content_opf.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

    fname = _export_filename(book_title, ctx["branch"], "epub")
    return fname, buf.getvalue()


def publish_session_to_bookshelf(
    store: TavernStore,
    session_id: str | None = None,
    *,
    recover_antigravity: bool = True,
    include_player_turns: bool = True,
    strip_ooc: bool = True,
    custom_title: str = "",
    brain_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Convert current session branch into a clean novel inside `data/novels/` for /m reader & TTS."""
    from .novel import NovelWorkshop, estimate_tokens, extract_candidate_terms

    ctx = _collect_export_context(
        store,
        session_id=session_id,
        recover_antigravity=recover_antigravity,
        include_player_turns=include_player_turns,
        brain_dir=brain_dir,
    )
    chapters = _build_story_chapters(ctx, strip_ooc=strip_ooc)
    if not chapters:
        raise ValueError("当前存档还没有可收录的正文内容")

    book_title = str(custom_title or "").strip() or str(ctx["title"] or "AGY-Tavern 剧场物语").strip()
    nid_slug = slugify(f"{ctx['session_id']}_{ctx['branch']}")[:44].strip("_") or "session"
    novel_id = f"story_{nid_slug}"

    nw = NovelWorkshop(store.root)
    novel_dir = nw.novels_dir / novel_id
    ch_dir = novel_dir / "chapters"
    if ch_dir.exists():
        shutil.rmtree(ch_dir)
    ch_dir.mkdir(parents=True, exist_ok=True)
    (novel_dir / "bundles").mkdir(parents=True, exist_ok=True)

    cover_file = ""
    avatar_info = _load_character_avatar_bytes(store, str(ctx.get("character_id") or ""))
    if avatar_info:
        cov_bytes, cov_ext, _mime = avatar_info
        for old_cov in novel_dir.glob("cover.*"):
            try:
                old_cov.unlink()
            except OSError:
                pass
        cover_file = f"cover{cov_ext}"
        (novel_dir / cover_file).write_bytes(cov_bytes)

    ch_meta: list[dict[str, Any]] = []
    full_text_parts: list[str] = []
    total_chars = 0
    for ch in chapters:
        fname = f"ch_{ch['index']:04d}.txt"
        body_text = ch["plain_text"]
        (ch_dir / fname).write_text(body_text, encoding="utf-8")
        c_len = len(body_text)
        total_chars += c_len
        full_text_parts.append(body_text)
        ch_meta.append({
            "index": ch["index"],
            "title": ch["title"],
            "chars": c_len,
            "est_tokens": estimate_tokens(c_len),
            "preview": body_text[:120].replace("\n", " "),
            "file": fname,
        })

    now_str = _now_iso()
    created_at = now_str
    mp = novel_dir / "manifest.json"
    if mp.is_file():
        try:
            old_m = __import__("json").loads(mp.read_text(encoding="utf-8-sig"))
            if isinstance(old_m, dict) and old_m.get("created_at"):
                created_at = str(old_m["created_at"])
        except Exception:
            pass

    manifest = {
        "id": novel_id,
        "title": book_title,
        "filename": f"{novel_id}.epub",
        "source_format": "tavern_story",
        "source_session_id": ctx["session_id"],
        "source_branch": ctx["branch"],
        "encoding": "utf-8",
        "cover_file": cover_file,
        "chapter_count": len(ch_meta),
        "total_chars": total_chars,
        "est_tokens": estimate_tokens(total_chars),
        "top_terms": extract_candidate_terms("\n\n".join(full_text_parts)),
        "chapters": ch_meta,
        "distilled_ranges": [],
        "targets": {},
        "created_at": created_at,
        "updated_at": now_str,
    }
    nw.save_manifest(manifest)

    return {
        "ok": True,
        "novel_id": novel_id,
        "title": book_title,
        "chapter_count": len(ch_meta),
        "total_chars": total_chars,
        "reader_url": f"/m?novel={quote(novel_id)}",
    }
