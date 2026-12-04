"""Offline single-file HTML & Markdown Story Exporter for AGY-Tavern.

100% pure Python stdlib (html, re, json). Produces zero-external-dependency
archival ebooks from any active branch of a Tavern session.
"""

from __future__ import annotations

import base64
import html
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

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


def _load_character_avatar_data_url(store: TavernStore, char_id: str) -> str:
    """Return an inline Base64 data URL for the character's local avatar if present."""
    cid = str(char_id or "").strip()
    if not cid:
        return ""
    for ext in (".png", ".jpg", ".jpeg", ".webp"):
        try:
            p = safe_id_path(store.avatars_dir, cid, ext)
        except ValueError:
            return ""
        if p.exists() and p.is_file():
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if not raw or len(raw) > 4 * 1024 * 1024:
                continue
            mime = detect_image_mime(raw)
            if mime:
                return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
    return ""


def _collect_export_context(store: TavernStore, session_id: str | None = None) -> dict[str, Any]:
    session = store.get_session(session_id=session_id)
    char = store.get_character(session["character_id"])
    persona = store.get_persona(session["persona_id"])
    char_avatar_data_url = _load_character_avatar_data_url(store, str(session.get("character_id") or ""))
    chain = store.get_branch_chain(session)
    scenario = session.get("scenario") if isinstance(session.get("scenario"), dict) else None
    entities = list((session.get("entities") or {}).values())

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
        text = _strip_meta_noise(store.node_text(node))
        if not text:
            continue
        total_chars += len(text)
        role = str(node.get("role") or "assistant")
        st = node.get("state") or {}
        items.append(
            {
                "id": str(node.get("id") or ""),
                "floor": int(node.get("floor", 0)),
                "role": role,
                "speaker": char.get("name", "角色") if role == "assistant" else persona.get("name", "主角"),
                "title": str(node.get("title") or (f"第 {node.get('floor', 0)} 楼" if role == "assistant" else "")),
                "text": text,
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
        "exported_at": _now_iso()[:19].replace("T", " "),
    }


def export_session_markdown(store: TavernStore, session_id: str | None = None) -> tuple[str, str]:
    """Export current branch of a session as clean archival Markdown."""
    ctx = _collect_export_context(store, session_id=session_id)
    lines: list[str] = [
        f"# {ctx['title']}",
        "",
        f"> **世界观**：{ctx['world']}  ",
        f"> **主角**：{ctx['persona_name']} · **领衔角色**：{ctx['character_name']}  ",
        f"> **时间线分支**：`{ctx['branch']}` · **共 {len(ctx['items'])} 幕 / {ctx['total_chars']} 字** · 导出于 {ctx['exported_at']}",
        "",
    ]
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

    fname = f"{slugify(ctx['title'])}_{slugify(ctx['branch'])}.md"
    return fname, "\n".join(lines).strip() + "\n"


def _render_prose_paragraphs_html(raw_text: str) -> str:
    """Safely render story prose paragraphs (escaped HTML + lightweight bold/italic)."""
    blocks = re.split(r"\n{2,}", raw_text.strip())
    out: list[str] = []
    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        safe = html.escape(blk)
        safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
        safe = re.sub(r"\*([^*\n]+?)\*", r"<em>\1</em>", safe)
        safe = safe.replace("\n", "<br>")
        out.append(f"<p>{safe}</p>")
    return "\n".join(out)


def export_session_html(store: TavernStore, session_id: str | None = None) -> tuple[str, str]:
    """Export current branch of a session as a self-contained offline hardcover HTML ebook."""
    ctx = _collect_export_context(store, session_id=session_id)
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
  .scene-badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; font-family: system-ui, sans-serif; }}
  .badge {{
    font-size: 12px; padding: 3px 10px; border-radius: 999px;
    background: rgba(155,135,255,0.14); color: var(--accent);
  }}
  .badge.gold {{ background: rgba(234,185,109,0.16); color: var(--gold); }}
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
    fname = f"{slugify(ctx['title'])}_{slugify(ctx['branch'])}.html"
    return fname, doc
