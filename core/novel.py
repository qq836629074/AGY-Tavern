"""Zero-dependency TXT novel decoder, chapter slicer, term extractor, and distillation bundle manager."""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import safe_id_path, slugify


CHAPTER_RE = re.compile(
    r"^\s*(?:"
    r"(?:第[零〇一二三四五六七八九十百千万两0-9]{1,8}[章节回卷集部篇话](?:[ \t　:：\-—·、].{0,42})?)"
    r"|(?:(?:序章|楔子|引子|前言|终章|尾声|后记|番外[零〇一二三四五六七八九十0-9]*)(?:[ \t　:：\-—·].{0,36})?)"
    r"|(?:(?:Chapter|CHAPTER|Episode|EP|Prologue|Epilogue)[ \t._\-]*[0-9IVX]+(?:[ \t:：\-—].{0,42})?)"
    r")\s*$",
    re.MULTILINE,
)

QUOTED_TERM_RE = re.compile(r"[「『《]([^「」『』《》\n]{2,10})[」』》]")
SUFFIX_TERM_RE = re.compile(
    r"([\u4e00-\u9fff]{2,5}(?:宗|派|教|殿|阁|城|国|族|境|阶|诀|术|军|团|院|会|盟|谷|山|海|岛|宫|府|门|帮|社))"
)

STOP_TERMS = {
    "什么东西", "这个时候", "这种情况", "没有办法", "不知为何", "不可思议",
    "无论如何", "与此同时", "不仅如此", "也就是说", "换句话说", "毫无疑问",
}


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def estimate_tokens(char_count: int) -> int:
    """Estimate Gemini token count for mixed Chinese/ASCII novel prose (~0.72 tok/char)."""
    return max(1, int(round(char_count * 0.72)))


def decode_novel_bytes(raw: bytes) -> tuple[str, str]:
    """Decode uploaded Chinese/English TXT bytes cleanly without mojibake (BOM & BOM-less UTF-16 aware)."""
    # 1. Explicit BOM detection first
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            text = raw.decode("utf-8-sig")
            return text.replace("\r\n", "\n").replace("\r", "\n"), "utf-8-sig"
        except UnicodeDecodeError:
            pass
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            text = raw.decode("utf-16")
            return text.replace("\r\n", "\n").replace("\r", "\n"), "utf-16"
        except UnicodeDecodeError:
            pass

    # 2. Heuristic detection for BOM-less UTF-16LE / UTF-16BE (prevents decoding as NUL-ridden UTF-8/GBK)
    if len(raw) >= 4 and len(raw) % 2 == 0:
        sample = raw[:4096]
        even_zeros = sample[0::2].count(0)
        odd_zeros = sample[1::2].count(0)
        pairs = max(1, len(sample) // 2)
        prefer_u16: list[str] = []
        if (odd_zeros >= max(2, pairs // 8) and odd_zeros > even_zeros * 2) or (
            b"\n\x00" in sample and b"\x00\n" not in sample
        ):
            prefer_u16 = ["utf-16-le", "utf-16-be"]
        elif (even_zeros >= max(2, pairs // 8) and even_zeros > odd_zeros * 2) or (
            b"\x00\n" in sample and b"\n\x00" not in sample
        ):
            prefer_u16 = ["utf-16-be", "utf-16-le"]
        for enc in prefer_u16:
            try:
                text = raw.decode(enc)
                if "\x00" not in text:
                    return text.replace("\r\n", "\n").replace("\r", "\n"), enc
            except UnicodeDecodeError:
                continue

    # 3. Standard single/multi-byte encodings (reject NUL-polluted decodes)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16-le", "utf-16-be", "utf-16"):
        try:
            text = raw.decode(enc)
            if "\x00" in text and enc not in ("utf-16-le", "utf-16-be", "utf-16"):
                continue
            return text.replace("\r\n", "\n").replace("\r", "\n"), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n"), "utf-8-replace"


def split_chapters(text: str, fallback_chunk_chars: int = 5000) -> list[dict[str, Any]]:
    """Split raw novel text into clean chapters (or paragraph-aligned chunks if untitled)."""
    cleaned = text.strip()
    if not cleaned:
        return []

    matches = list(CHAPTER_RE.finditer(cleaned))
    chapters: list[dict[str, Any]] = []

    if len(matches) >= 2:
        # Optional preamble before first heading if substantial
        first_start = matches[0].start()
        preamble = cleaned[:first_start].strip()
        if len(preamble) >= 300:
            chapters.append({"title": "开篇 / 序言", "content": preamble})

        for i, m in enumerate(matches):
            heading = re.sub(r"\s+", " ", m.group(0).strip())
            body_start = m.end()
            body_end = matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)
            body = cleaned[body_start:body_end].strip()
            # Skip TOC-like empty heading lines with tiny bodies (< 40 chars)
            if len(body) < 40:
                continue
            chapters.append({"title": heading[:60], "content": f"{heading}\n\n{body}"})

    # Fallback: paragraph-aligned chunking when headings aren't present or yielded < 1 chapter
    if not chapters:
        paras = [p.strip() for p in cleaned.split("\n") if p.strip()]
        buf: list[str] = []
        buf_len = 0
        idx = 1
        for p in paras:
            buf.append(p)
            buf_len += len(p)
            if buf_len >= fallback_chunk_chars:
                chapters.append({"title": f"第 {idx} 节", "content": "\n\n".join(buf)})
                idx += 1
                buf = []
                buf_len = 0
        if buf:
            chapters.append({"title": f"第 {idx} 节", "content": "\n\n".join(buf)})

    # Normalize indices & stats
    result: list[dict[str, Any]] = []
    for idx, ch in enumerate(chapters, start=1):
        content = ch["content"].strip()
        c_len = len(content)
        preview = re.sub(r"\s+", " ", content)[:120]
        result.append(
            {
                "index": idx,
                "title": ch["title"],
                "chars": c_len,
                "est_tokens": estimate_tokens(c_len),
                "preview": preview,
                "content": content,
            }
        )
    return result


def extract_candidate_terms(text: str, limit: int = 24) -> list[str]:
    """Extract high-frequency quoted / faction / realm proper-noun candidates at 0 LLM tokens."""
    counts: Counter[str] = Counter()
    sample = text[:350000]  # Fast scan cap for huge multi-million char files
    for m in QUOTED_TERM_RE.finditer(sample):
        t = m.group(1).strip()
        if 2 <= len(t) <= 8 and t not in STOP_TERMS:
            counts[t] += 3
    for m in SUFFIX_TERM_RE.finditer(sample):
        t = m.group(1).strip()
        if t not in STOP_TERMS:
            counts[t] += 1
    return [term for term, cnt in counts.most_common(limit) if cnt >= 2]


class NovelWorkshop:
    def __init__(self, root: Path):
        self.root = root
        self.novels_dir = root / "data" / "novels"
        self.novels_dir.mkdir(parents=True, exist_ok=True)

    def _novel_dir(self, novel_id: str) -> Path:
        return safe_id_path(self.novels_dir, novel_id, suffix="")

    def _manifest_path(self, novel_id: str) -> Path:
        return self._novel_dir(novel_id) / "manifest.json"

    def list_novels(self, *, include_bridge: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in sorted(self.novels_dir.glob("*/manifest.json"), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    continue
                if not include_bridge and (
                    data.get("hidden_in_shelf")
                    or str(data.get("source_format") or "") == "online_bridge"
                ):
                    continue
                if not data.get("id"):
                    data["id"] = str(data.get("novel_id") or p.parent.name)
                out.append(data)
            except Exception:
                continue

        def _sort_ts(item: dict[str, Any]) -> str:
            val = item.get("updated_at")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                try:
                    from datetime import datetime, timezone

                    sec = float(val) / 1000.0 if abs(float(val)) >= 1e11 else float(val)
                    return datetime.fromtimestamp(sec, tz=timezone.utc).isoformat()
                except Exception:
                    return str(val)
            return str(val or "")

        out.sort(key=_sort_ts, reverse=True)
        return out

    def get_novel(self, novel_id: str) -> dict[str, Any]:
        mp = self._manifest_path(novel_id)
        if not mp.exists():
            raise FileNotFoundError(f"Novel not found: {novel_id}")
        return json.loads(mp.read_text(encoding="utf-8"))

    def save_manifest(self, manifest: dict[str, Any]) -> None:
        manifest["updated_at"] = now_iso()
        mp = self._manifest_path(manifest["id"])
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    def import_novel_bytes(self, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        from .novel_parsers import parse_novel_bytes

        stem = Path(filename).stem.strip() or "untitled_novel"
        novel_id = slugify(stem)
        parsed = parse_novel_bytes(filename, raw_bytes)
        text = str(parsed.get("full_text") or "")
        encoding = str(parsed.get("encoding") or "utf-8")
        chapters = list(parsed.get("chapters") or [])
        source_format = str(parsed.get("format") or "txt")
        book_title = str(parsed.get("book_title") or "").strip() or stem
        if not chapters:
            raise ValueError(f"上传的 {source_format.upper()} 小说文件为空或未能读取有效文本内容。")

        novel_dir = self.novels_dir / novel_id
        ch_dir = novel_dir / "chapters"
        if ch_dir.exists():
            shutil.rmtree(ch_dir)
        ch_dir.mkdir(parents=True, exist_ok=True)
        (novel_dir / "bundles").mkdir(parents=True, exist_ok=True)

        # Save embedded cover (e.g. from .epub) if present
        cover_file = ""
        cover_bytes = parsed.get("cover_bytes")
        cover_ext = str(parsed.get("cover_ext") or "").lower()
        if isinstance(cover_bytes, (bytes, bytearray)) and cover_bytes and cover_ext in (".png", ".jpg", ".webp", ".gif"):
            for old_cov in novel_dir.glob("cover.*"):
                try:
                    old_cov.unlink()
                except OSError:
                    pass
            cover_file = f"cover{cover_ext}"
            (novel_dir / cover_file).write_bytes(bytes(cover_bytes))

        # Preserve prior distillation metadata if re-importing same book
        prev_distilled: list[dict[str, Any]] = []
        prev_targets: dict[str, str] = {}
        if self._manifest_path(novel_id).exists():
            try:
                old = self.get_novel(novel_id)
                prev_distilled = list(old.get("distilled_ranges") or [])
                prev_targets = dict(old.get("targets") or {})
            except Exception:
                pass

        ch_meta: list[dict[str, Any]] = []
        total_chars = 0
        for ch in chapters:
            fname = f"ch_{ch['index']:04d}.txt"
            (ch_dir / fname).write_text(ch["content"], encoding="utf-8")
            total_chars += ch["chars"]
            ch_meta.append(
                {
                    "index": ch["index"],
                    "title": ch["title"],
                    "chars": ch["chars"],
                    "est_tokens": ch["est_tokens"],
                    "preview": ch["preview"],
                    "file": fname,
                }
            )

        manifest = {
            "id": novel_id,
            "title": book_title,
            "filename": filename,
            "source_format": source_format,
            "encoding": encoding,
            "cover_file": cover_file,
            "chapter_count": len(ch_meta),
            "total_chars": total_chars,
            "est_tokens": estimate_tokens(total_chars),
            "top_terms": extract_candidate_terms(text),
            "chapters": ch_meta,
            "distilled_ranges": prev_distilled,
            "targets": prev_targets,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        self.save_manifest(manifest)
        return manifest

    def get_cover_path(self, novel_id: str) -> Path | None:
        """Return extracted cover image Path for a novel (e.g. from .epub), if present."""
        try:
            manifest = self.get_novel(novel_id)
        except Exception:
            return None
        cov = str(manifest.get("cover_file") or "").strip()
        if not cov:
            return None
        p = self._novel_dir(novel_id) / cov
        return p if p.is_file() else None

    def delete_novel(self, novel_id: str) -> None:
        target = self._novel_dir(novel_id)
        if not target.is_relative_to(self.novels_dir.resolve()):
            raise ValueError("Invalid novel ID")
        if target.exists():
            shutil.rmtree(target)

    def prepare_distill_bundle(
        self,
        novel_id: str,
        start_ch: int,
        end_ch: int,
        mode: str = "create",
        player_role: str = "",
        extra_note: str = "",
    ) -> dict[str, Any]:
        manifest = self.get_novel(novel_id)
        total = manifest["chapter_count"]
        s = max(1, min(total, int(start_ch)))
        e = max(s, min(total, int(end_ch)))

        ch_dir = self.novels_dir / novel_id / "chapters"
        selected = [c for c in manifest["chapters"] if s <= c["index"] <= e]
        bundle_lines = [
            f"# 《{manifest['title']}》蒸馏切片：第 {s} 章 ～ 第 {e} 章（共 {len(selected)} 章）",
            f"- 高频候选词条（本地0-Token预提取）：{', '.join(manifest.get('top_terms') or []) or '无'}",
            "",
        ]
        slice_chars = 0
        for c in selected:
            body = (ch_dir / c["file"]).read_text(encoding="utf-8")
            slice_chars += c["chars"]
            bundle_lines.append(f"===== [CH {c['index']}] {c['title']} =====")
            bundle_lines.append(body)
            bundle_lines.append("")

        bundles_dir = self.novels_dir / novel_id / "bundles"
        bundles_dir.mkdir(parents=True, exist_ok=True)
        bundle_path = bundles_dir / f"ch_{s:04d}_{e:04d}.txt"
        bundle_path.write_text("\n".join(bundle_lines), encoding="utf-8")

        est_tok = estimate_tokens(slice_chars)
        targets = manifest.get("targets") or {}
        role_hint = player_role.strip() or "由你根据原著设定最自然的主角身份（支持自由改写命运）"
        note_hint = f"\n补充要求：{extra_note.strip()}" if extra_note.strip() else ""

        if mode == "append" and targets:
            prompt = (
                f"请使用 agy-tavern 的「小说增量蒸馏」流程，读取本地切片文件：`{bundle_path}`\n"
                f"小说名：《{manifest['title']}》（novel_id=`{novel_id}`），本次增量范围：第 {s}～{e} 章（约 {slice_chars} 字 / ~{est_tok} Token）。\n"
                f"请在不破坏现有存档与人物图鉴的前提下：\n"
                f"1. 往已有世界书 `{targets.get('lorebook_id', novel_id + '_lore')}` 追加本段新出现的地理、势力、力量体系与专有名词词条（关键词精准防误触）；\n"
                f"2. 往已有主线剧本 `{targets.get('scenario_id', novel_id + '_main')}` 顺延追加本段新章节大纲（acts）与暗处待登场人物池（cast_pool）；\n"
                f"3. 完成后执行 `tavern.py novel-mark-distilled {novel_id} --range {s}-{e}` 同步网页端已蒸馏进度！{note_hint}"
            )
        else:
            prompt = (
                f"请使用 agy-tavern 的「原创小说一键蒸馏」流程，读取本地切片文件：`{bundle_path}`\n"
                f"小说名：《{manifest['title']}》（novel_id=`{novel_id}`），本次范围：第 {s}～{e} 章（约 {slice_chars} 字 / ~{est_tok} Token）。\n"
                f"主角身份设定：{role_hint}\n"
                f"请一次性生成并写入 AGY-Tavern 四件套（均自动绑定关联）：\n"
                f"1. 通用世界线卡（World Card，带世界卡标签与3个经典降落点开场白）；\n"
                f"2. 世界书（Lorebook，常驻规则设 prevent_recursion=true，关键词精准多字防误触）；\n"
                f"3. 原著分章主线剧本（Scenario，按本段剧情拆成清晰递进章节 + 暗处待登场人物池 cast_pool，由上述世界卡驱动）；\n"
                f"4. 对应玩家人设卡（自动绑定该世界书与合适文风预设）。\n"
                f"完成后执行 `tavern.py novel-mark-distilled {novel_id} --range {s}-{e} --world <world_id> --scenario <scenario_id> --lore <lore_id>` 标记已蒸馏进度！{note_hint}"
            )

        return {
            "novel_id": novel_id,
            "start_ch": s,
            "end_ch": e,
            "chapter_count": len(selected),
            "chars": slice_chars,
            "est_tokens": est_tok,
            "bundle_path": str(bundle_path),
            "prompt": prompt,
        }

    def mark_distilled(
        self,
        novel_id: str,
        range_str: str,
        world_id: str | None = None,
        scenario_id: str | None = None,
        lorebook_id: str | None = None,
    ) -> dict[str, Any]:
        manifest = self.get_novel(novel_id)
        m = re.match(r"^\s*(\d+)\s*[-~～]\s*(\d+)\s*$", range_str)
        if not m:
            raise ValueError(f"Invalid range format (use e.g. 1-20): {range_str}")
        s, e = int(m.group(1)), int(m.group(2))
        ranges = list(manifest.get("distilled_ranges") or [])
        rec = {"start": s, "end": e, "distilled_at": now_iso()}
        if not any(r.get("start") == s and r.get("end") == e for r in ranges):
            ranges.append(rec)
        manifest["distilled_ranges"] = ranges
        targets = dict(manifest.get("targets") or {})
        if world_id:
            targets["world_id"] = world_id
        if scenario_id:
            targets["scenario_id"] = scenario_id
        if lorebook_id:
            targets["lorebook_id"] = lorebook_id
        manifest["targets"] = targets
        self.save_manifest(manifest)
        return manifest
