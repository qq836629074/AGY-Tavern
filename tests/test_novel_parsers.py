"""Unit tests for Module 2 zero-dependency multi-format novel parsers."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.novel import NovelWorkshop
from core.novel_parsers import parse_novel_bytes


def _build_sample_epub() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
            <container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
              <rootfiles>
                <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
              </rootfiles>
            </container>""",
        )
        zf.writestr(
            "OEBPS/content.opf",
            """<?xml version="1.0" encoding="utf-8"?>
            <package xmlns="http://www.idpf.org/2007/opf" version="2.0">
              <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                <dc:title>星海纪元</dc:title>
                <meta name="cover" content="cover-img"/>
              </metadata>
              <manifest>
                <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
                <item id="cover-img" href="images/cover.png" media-type="image/png" properties="cover-image"/>
                <item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>
                <item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine toc="ncx">
                <itemref idref="ch1"/>
                <itemref idref="ch2"/>
              </spine>
            </package>""",
        )
        zf.writestr(
            "OEBPS/toc.ncx",
            """<?xml version="1.0" encoding="utf-8"?>
            <ncx xmlns="http://www.daisy.org/z3986/2005/ncx/">
              <navMap>
                <navPoint id="n1"><navLabel><text>第一章 启航星港</text></navLabel><content src="text/ch1.xhtml"/></navPoint>
                <navPoint id="n2"><navLabel><text>第二章 跃迁风暴</text></navLabel><content src="text/ch2.xhtml"/></navPoint>
              </navMap>
            </ncx>""",
        )
        zf.writestr("OEBPS/images/cover.png", b"\x89PNG\r\n\x1a\nFAKECOVERDATA123456")
        zf.writestr(
            "OEBPS/text/ch1.xhtml",
            "<html><body><h1>启航</h1><p>星舰缓缓离开轨道船坞，舷窗外是无尽的深蓝星云，船员们屏息凝望远方。</p></body></html>",
        )
        zf.writestr(
            "OEBPS/text/ch2.xhtml",
            "<html><body><h1>风暴</h1><p>跃迁引擎轰鸣启动，空间曲率剧烈震荡，舰桥警报瞬间照亮了整片指挥甲板。</p></body></html>",
        )
    return buf.getvalue()


def _build_sample_docx() -> bytes:
    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第一章 初入江城</w:t></w:r></w:p>
        <w:p><w:r><w:t>秋风拂过江城艺术大学的梧桐大道，阳光透过树梢洒在青石板路上。</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="标题 1"/></w:pPr><w:r><w:t>第二章 画室重逢</w:t></w:r></w:p>
        <w:p><w:r><w:t>推开三楼素描室的木门，淡淡的松节油气味扑面而来，窗边站着一道熟悉的背影。</w:t></w:r></w:p>
      </w:body>
    </w:document>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


class TestNovelParsers(unittest.TestCase):
    def test_epub_chapters_and_cover_extraction(self) -> None:
        raw = _build_sample_epub()
        with tempfile.TemporaryDirectory() as td:
            nw = NovelWorkshop(Path(td))
            manifest = nw.import_novel_bytes("star_era.epub", raw)
            self.assertEqual(manifest["source_format"], "epub")
            self.assertEqual(manifest["title"], "星海纪元")
            self.assertEqual(manifest["chapter_count"], 2)
            self.assertEqual(manifest["chapters"][0]["title"], "第一章 启航星港")
            self.assertEqual(manifest["chapters"][1]["title"], "第二章 跃迁风暴")
            self.assertEqual(manifest["cover_file"], "cover.png")
            cov = nw.get_cover_path(manifest["id"])
            self.assertIsNotNone(cov)
            self.assertTrue(cov.read_bytes().startswith(b"\x89PNG"))

    def test_docx_heading_split(self) -> None:
        raw = _build_sample_docx()
        parsed = parse_novel_bytes("jiangcheng.docx", raw)
        self.assertEqual(parsed["format"], "docx")
        self.assertEqual(len(parsed["chapters"]), 2)
        self.assertEqual(parsed["chapters"][0]["title"], "第一章 初入江城")
        self.assertIn("梧桐大道", parsed["chapters"][0]["content"])
        self.assertEqual(parsed["chapters"][1]["title"], "第二章 画室重逢")

    def test_markdown_split_ignores_fenced_code(self) -> None:
        md = (
            "# 序幕\n\n夜色沉沉，雨滴敲打着阁楼的玻璃窗，炉火映出微弱的橘红光芒。\n\n"
            "```python\n# not a chapter\nprint('hi')\n```\n\n"
            "## 第二幕 黎明\n\n晨光穿透云层，远处的钟声回荡在宁静的港口小镇上空。\n"
        ).encode("utf-8")
        parsed = parse_novel_bytes("story.md", md)
        self.assertEqual(parsed["format"], "md")
        self.assertEqual(len(parsed["chapters"]), 2)
        self.assertEqual(parsed["chapters"][0]["title"], "序幕")
        self.assertEqual(parsed["chapters"][1]["title"], "第二幕 黎明")

    def test_html_strips_script_style_and_splits_headings(self) -> None:
        html = (
            "<html><head><title>古堡夜话</title><style>body{color:red}</style>"
            "<script>alert('xss')</script></head><body>"
            "<h1>第一章 雾中来客</h1><p>马车停在铁门前。<br/>门环发出沉闷的声响。</p>"
            "<h2>第二章 密室钥匙</h2><p>书架后隐藏着一道狭窄的螺旋石阶。</p>"
            "</body></html>"
        ).encode("utf-8")
        parsed = parse_novel_bytes("castle.html", html)
        self.assertEqual(parsed["format"], "html")
        self.assertEqual(len(parsed["chapters"]), 2)
        self.assertNotIn("alert", parsed["full_text"])
        self.assertNotIn("color:red", parsed["full_text"])
        self.assertIn("螺旋石阶", parsed["chapters"][1]["content"])


if __name__ == "__main__":
    unittest.main()
