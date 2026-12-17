"""Zero-dependency multi-format novel parser (.txt / .epub / .docx / .md / .html) using Python stdlib."""

from __future__ import annotations

import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from .novel import decode_novel_bytes, estimate_tokens, split_chapters

SUPPORTED_NOVEL_EXTS: tuple[str, ...] = (".txt", ".epub", ".docx", ".md", ".html", ".htm")

_HEADING_STYLE_RE = re.compile(r"^(?:heading\s*[12]|标题\s*[12]|title)$", re.IGNORECASE)
_MD_HEADING_RE = re.compile(r"^(#{1,2})\s+(.+?)\s*#*\s*$")
_IMAGE_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _normalize_chapters(raw_chapters: list[dict[str, str]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for idx, ch in enumerate(raw_chapters, start=1):
        content = str(ch.get("content") or "").strip()
        if not content:
            continue
        title = re.sub(r"\s+", " ", str(ch.get("title") or f"第 {idx} 章").strip())[:80]
        c_len = len(content)
        preview = re.sub(r"\s+", " ", content)[:120]
        result.append(
            {
                "index": len(result) + 1,
                "title": title,
                "chars": c_len,
                "est_tokens": estimate_tokens(c_len),
                "preview": preview,
                "content": content,
            }
        )
    return result


class _HTMLBlockParser(HTMLParser):
    """Extract clean headings and paragraphs from HTML/XHTML while stripping script/style."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template"})
    _HEADING_TAGS = frozenset({"h1", "h2", "h3"})
    _BLOCK_TAGS = frozenset({"p", "div", "li", "blockquote", "section", "article", "tr", "dt", "dd", "pre"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.doc_title: str = ""
        self.blocks: list[tuple[str, str]] = []  # ("h" | "p", text)
        self._skip_depth = 0
        self._in_title = False
        self._in_heading: str | None = None
        self._buf: list[str] = []

    def _flush(self, kind: str = "p") -> None:
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(self._buf))
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        cleaned = "\n".join(lines).strip()
        self._buf.clear()
        if cleaned:
            self.blocks.append((kind, cleaned))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
            return
        if t in self._HEADING_TAGS:
            self._flush("p")
            self._in_heading = t
        elif t == "br":
            self._buf.append("\n")
        elif t in self._BLOCK_TAGS:
            self._flush("h" if self._in_heading else "p")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
            return
        if self._in_heading and t == self._in_heading:
            self._flush("h")
            self._in_heading = None
        elif t in self._BLOCK_TAGS:
            self._flush("p")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.doc_title += data
            return
        self._buf.append(data)

    def finalize(self) -> list[tuple[str, str]]:
        self._flush("h" if self._in_heading else "p")
        return self.blocks


def parse_html_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse .html / .htm into chapters using <h1>-<h3> headings with fallback."""
    text, encoding = decode_novel_bytes(raw_bytes)
    parser = _HTMLBlockParser()
    parser.feed(text)
    parser.close()
    blocks = parser.finalize()

    raw_chapters: list[dict[str, str]] = []
    cur_title: str | None = None
    cur_paras: list[str] = []
    all_lines: list[str] = []

    for kind, content in blocks:
        all_lines.append(content)
        if kind == "h":
            if cur_paras:
                body = "\n\n".join(cur_paras).strip()
                if cur_title:
                    raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{body}"})
                elif len(body) >= 120:
                    raw_chapters.append({"title": "开篇 / 序言", "content": body})
                cur_paras = []
            cur_title = content[:80]
        else:
            cur_paras.append(content)

    if cur_paras and cur_title:
        body = "\n\n".join(cur_paras).strip()
        raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{body}"})

    full_text = "\n\n".join(all_lines).strip()
    if len(raw_chapters) >= 2:
        chapters = _normalize_chapters(raw_chapters)
    else:
        chapters = split_chapters(full_text)

    return {
        "format": "html",
        "encoding": f"html/{encoding}",
        "book_title": parser.doc_title.strip(),
        "full_text": full_text,
        "chapters": chapters,
        "cover_bytes": None,
        "cover_ext": "",
    }


def parse_markdown_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse .md prioritizing # / ## headings, falling back to CHAPTER_RE."""
    text, encoding = decode_novel_bytes(raw_bytes)
    raw_chapters: list[dict[str, str]] = []
    cur_title: str | None = None
    cur_lines: list[str] = []
    in_fence = False

    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            cur_lines.append(line)
            continue
        m = None if in_fence else _MD_HEADING_RE.match(line)
        if m:
            body = "\n".join(cur_lines).strip()
            if body:
                if cur_title:
                    raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{body}"})
                elif len(body) >= 120:
                    raw_chapters.append({"title": "开篇 / 序言", "content": body})
            cur_title = m.group(2).strip()[:80]
            cur_lines = []
        else:
            cur_lines.append(line)

    tail = "\n".join(cur_lines).strip()
    if tail and cur_title:
        raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{tail}"})

    if len(raw_chapters) >= 2:
        chapters = _normalize_chapters(raw_chapters)
    else:
        chapters = split_chapters(text)

    return {
        "format": "md",
        "encoding": f"markdown/{encoding}",
        "book_title": "",
        "full_text": text,
        "chapters": chapters,
        "cover_bytes": None,
        "cover_ext": "",
    }


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_docx_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse .docx via word/document.xml using Heading1/Heading2/标题1 styles with CHAPTER_RE fallback."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"无法读取 .docx 文件（非有效 ZIP/OOXML 结构）: {exc}") from exc

    with zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("该 .docx 文件缺少 word/document.xml。")
        xml_bytes = zf.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    paragraphs: list[tuple[bool, str]] = []
    for elem in root.iter():
        if _local_tag(elem.tag) != "p":
            continue
        is_heading = False
        text_parts: list[str] = []
        for child in elem.iter():
            ltag = _local_tag(child.tag)
            if ltag == "pStyle":
                for k, v in child.attrib.items():
                    if _local_tag(k) == "val" and _HEADING_STYLE_RE.match(str(v or "").strip()):
                        is_heading = True
            elif ltag == "t" and child.text:
                text_parts.append(child.text)
            elif ltag == "tab":
                text_parts.append("    ")
            elif ltag in ("br", "cr"):
                text_parts.append("\n")
        para = "".join(text_parts).strip()
        if para:
            paragraphs.append((is_heading, para))

    raw_chapters: list[dict[str, str]] = []
    cur_title: str | None = None
    cur_paras: list[str] = []
    all_paras = [p for _, p in paragraphs]

    for is_heading, para in paragraphs:
        if is_heading and len(para) <= 100:
            if cur_paras:
                body = "\n\n".join(cur_paras).strip()
                if cur_title:
                    raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{body}"})
                elif len(body) >= 120:
                    raw_chapters.append({"title": "开篇 / 序言", "content": body})
                cur_paras = []
            cur_title = para[:80]
        else:
            cur_paras.append(para)

    if cur_paras and cur_title:
        body = "\n\n".join(cur_paras).strip()
        raw_chapters.append({"title": cur_title, "content": f"{cur_title}\n\n{body}"})

    full_text = "\n\n".join(all_paras).strip()
    if len(raw_chapters) >= 2:
        chapters = _normalize_chapters(raw_chapters)
    else:
        chapters = split_chapters(full_text)

    return {
        "format": "docx",
        "encoding": "docx/utf-8",
        "book_title": "",
        "full_text": full_text,
        "chapters": chapters,
        "cover_bytes": None,
        "cover_ext": "",
    }


def _resolve_epub_path(base_dir: str, href: str) -> str:
    clean = unquote(str(href or "").split("#", 1)[0]).strip().replace("\\", "/")
    if not clean:
        return ""
    if not base_dir or base_dir == ".":
        return posixpath.normpath(clean).lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, clean)).lstrip("/")


def _parse_ncx_titles(zf: zipfile.ZipFile, ncx_path: str) -> dict[str, str]:
    titles: dict[str, str] = {}
    if ncx_path not in zf.namelist():
        return titles
    try:
        root = ET.fromstring(zf.read(ncx_path))
    except Exception:
        return titles
    base_dir = posixpath.dirname(ncx_path)
    for nav_pt in root.iter():
        if _local_tag(nav_pt.tag) != "navPoint":
            continue
        label_txt = ""
        src_href = ""
        for ch in nav_pt:
            lt = _local_tag(ch.tag)
            if lt == "navLabel":
                for sub in ch.iter():
                    if _local_tag(sub.tag) == "text" and sub.text:
                        label_txt = sub.text.strip()
                        break
            elif lt == "content":
                src_href = ch.attrib.get("src", "")
        if label_txt and src_href:
            norm = _resolve_epub_path(base_dir, src_href)
            if norm and norm not in titles:
                titles[norm] = label_txt
    return titles


class _NavXhtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self._href = v
                    self._buf.clear()
                    break

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if txt:
                self.links.append((self._href, txt))
            self._href = None
            self._buf.clear()

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._buf.append(data)


def _parse_nav_xhtml_titles(zf: zipfile.ZipFile, nav_path: str) -> dict[str, str]:
    titles: dict[str, str] = {}
    if nav_path not in zf.namelist():
        return titles
    try:
        html_txt, _ = decode_novel_bytes(zf.read(nav_path))
        p = _NavXhtmlParser()
        p.feed(html_txt)
        p.close()
    except Exception:
        return titles
    base_dir = posixpath.dirname(nav_path)
    for href, label in p.links:
        norm = _resolve_epub_path(base_dir, href)
        if norm and norm not in titles:
            titles[norm] = label
    return titles


def parse_epub_bytes(raw_bytes: bytes) -> dict[str, Any]:
    """Parse .epub via container.xml -> .opf -> manifest/spine/toc + extract cover image."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"无法读取 .epub 文件（非有效 ZIP/EPUB 容器）: {exc}") from exc

    with zf:
        names = set(zf.namelist())
        opf_path = ""
        if "META-INF/container.xml" in names:
            try:
                c_root = ET.fromstring(zf.read("META-INF/container.xml"))
                for elem in c_root.iter():
                    if _local_tag(elem.tag) == "rootfile" and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"].strip().lstrip("/")
                        break
            except Exception:
                opf_path = ""
        if not opf_path or opf_path not in names:
            opfs = [n for n in sorted(names) if n.lower().endswith(".opf")]
            if not opfs:
                raise ValueError("该 .epub 文件缺少 .opf 元数据目录文件。")
            opf_path = opfs[0]

        try:
            opf_root = ET.fromstring(zf.read(opf_path))
        except ET.ParseError as exc:
            raise ValueError(f"该 .epub 文件的 .opf 元数据 XML 已损坏: {exc}") from exc
        opf_dir = posixpath.dirname(opf_path)

        book_title = ""
        cover_meta_id = ""
        manifest: dict[str, dict[str, str]] = {}
        spine_ids: list[str] = []
        spine_toc_id = ""

        for elem in opf_root.iter():
            lt = _local_tag(elem.tag)
            if lt == "title" and not book_title and elem.text:
                book_title = elem.text.strip()
            elif lt == "meta":
                if elem.attrib.get("name", "").lower() == "cover" and elem.attrib.get("content"):
                    cover_meta_id = elem.attrib["content"].strip()
            elif lt == "item" and elem.attrib.get("id"):
                iid = elem.attrib["id"]
                manifest[iid] = {
                    "href": elem.attrib.get("href", ""),
                    "media_type": elem.attrib.get("media-type", "").lower(),
                    "properties": elem.attrib.get("properties", "").lower(),
                }
            elif lt == "spine":
                spine_toc_id = elem.attrib.get("toc", "")
            elif lt == "itemref" and elem.attrib.get("idref"):
                spine_ids.append(elem.attrib["idref"])

        # Collect TOC chapter titles from nav.xhtml (EPUB3) and toc.ncx (EPUB2)
        toc_titles: dict[str, str] = {}
        for item in manifest.values():
            if "nav" in item["properties"].split():
                nav_p = _resolve_epub_path(opf_dir, item["href"])
                toc_titles.update(_parse_nav_xhtml_titles(zf, nav_p))
        if spine_toc_id and spine_toc_id in manifest:
            ncx_p = _resolve_epub_path(opf_dir, manifest[spine_toc_id]["href"])
            for k, v in _parse_ncx_titles(zf, ncx_p).items():
                toc_titles.setdefault(k, v)
        else:
            for item in manifest.values():
                if item["media_type"] == "application/x-dtbncx+xml" or item["href"].lower().endswith(".ncx"):
                    ncx_p = _resolve_epub_path(opf_dir, item["href"])
                    for k, v in _parse_ncx_titles(zf, ncx_p).items():
                        toc_titles.setdefault(k, v)

        # Extract embedded cover image if present
        cover_bytes: bytes | None = None
        cover_ext = ""
        cover_candidates: list[dict[str, str]] = []
        for iid, item in manifest.items():
            if "cover-image" in item["properties"].split():
                cover_candidates.insert(0, item)
            elif cover_meta_id and iid == cover_meta_id:
                cover_candidates.append(item)
            elif item["media_type"].startswith("image/") and (
                "cover" in iid.lower() or "cover" in item["href"].lower()
            ):
                cover_candidates.append(item)
        for cand in cover_candidates:
            cpath = _resolve_epub_path(opf_dir, cand["href"])
            if cpath in names:
                ext = _IMAGE_MIME_TO_EXT.get(cand["media_type"]) or Path(cpath).suffix.lower()
                if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                    cover_bytes = zf.read(cpath)
                    cover_ext = ".jpg" if ext == ".jpeg" else ext
                    break

        # Extract chapters in exact spine order
        raw_chapters: list[dict[str, str]] = []
        all_parts: list[str] = []
        for idref in spine_ids:
            item = manifest.get(idref)
            if not item:
                continue
            if "nav" in item["properties"].split():
                continue
            full_p = _resolve_epub_path(opf_dir, item["href"])
            if full_p not in names:
                continue
            html_str, _ = decode_novel_bytes(zf.read(full_p))
            hp = _HTMLBlockParser()
            hp.feed(html_str)
            hp.close()
            blocks = hp.finalize()
            if not blocks:
                continue
            first_h = next((txt for kind, txt in blocks if kind == "h"), "")
            body_text = "\n\n".join(txt for _, txt in blocks).strip()
            if len(body_text) < 25:
                continue
            title = toc_titles.get(full_p) or first_h or hp.doc_title.strip() or f"第 {len(raw_chapters) + 1} 章"
            raw_chapters.append({"title": title[:80], "content": body_text})
            all_parts.append(body_text)

    full_text = "\n\n".join(all_parts).strip()
    if len(raw_chapters) <= 2 and len(full_text) >= 12000:
        resplit = split_chapters(full_text)
        chapters = resplit if len(resplit) > len(raw_chapters) else _normalize_chapters(raw_chapters)
    else:
        chapters = _normalize_chapters(raw_chapters) if raw_chapters else split_chapters(full_text)
    return {
        "format": "epub",
        "encoding": "epub/utf-8",
        "book_title": book_title,
        "full_text": full_text,
        "chapters": chapters,
        "cover_bytes": cover_bytes,
        "cover_ext": cover_ext,
    }


def parse_novel_bytes(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    """Dispatch novel parsing by file extension (.txt / .epub / .docx / .md / .html / .htm)."""
    ext = Path(str(filename or "novel.txt")).suffix.lower()
    if ext == ".epub":
        return parse_epub_bytes(raw_bytes)
    if ext == ".docx":
        return parse_docx_bytes(raw_bytes)
    if ext == ".md":
        return parse_markdown_bytes(raw_bytes)
    if ext in (".html", ".htm"):
        return parse_html_bytes(raw_bytes)
    # Default: plain text (.txt)
    text, encoding = decode_novel_bytes(raw_bytes)
    return {
        "format": "txt",
        "encoding": encoding,
        "book_title": "",
        "full_text": text,
        "chapters": split_chapters(text),
        "cover_bytes": None,
        "cover_ext": "",
    }
