"""合法公版演示书源（严格符合 Legado 3.0 JSON Schema）。

仅包含公版合法来源：
1. 中文维基文库（Wikisource）
2. Project Gutenberg（Gutendex 公开 JSON API）
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from core.reader_db import ReaderDB


def get_demo_book_sources() -> List[Dict[str, Any]]:
    """返回 2 个 100% 公版合法的 Legado 3.0 演示书源。"""
    return [
        {
            "bookSourceName": "中文维基文库（公版演示）",
            "bookSourceUrl": "https://zh.wikisource.org",
            "bookSourceGroup": "公版演示",
            "bookSourceType": 0,
            "enabled": True,
            "enabledExplore": True,
            "weight": 100,
            "searchUrl": "https://zh.wikisource.org/w/api.php?action=query&list=search&format=json&srlimit=15&srsearch={{key}}",
            "exploreUrl": "唐诗::https://zh.wikisource.org/w/api.php?action=query&list=search&format=json&srlimit=15&srsearch=唐诗\n红楼梦::https://zh.wikisource.org/w/api.php?action=query&list=search&format=json&srlimit=15&srsearch=红楼梦\n三国演义::https://zh.wikisource.org/w/api.php?action=query&list=search&format=json&srlimit=15&srsearch=三国演义",
            "ruleSearch": {
                "bookList": "$.query.search[*]",
                "name": "$.title",
                "author": "",
                "kind": "公版古籍/文学",
                "intro": "$.snippet",
                "bookUrl": "https://zh.wikisource.org/wiki/{{$.title}}",
            },
            "ruleBookInfo": {
                "name": "#firstHeading@text",
                "author": "",
                "intro": ".mw-parser-output p.0@text",
                "tocUrl": "",
            },
            "ruleToc": {
                "chapterList": ".mw-parser-output ul li a",
                "chapterName": "text",
                "chapterUrl": "href",
            },
            "ruleContent": {
                "content": ".mw-parser-output@html",
                "replaceRegex": "",
            },
        },
        {
            "bookSourceName": "Project Gutenberg（Gutendex 公版 API）",
            "bookSourceUrl": "https://gutendex.com",
            "bookSourceGroup": "公版演示",
            "bookSourceType": 0,
            "enabled": True,
            "enabledExplore": True,
            "weight": 90,
            "searchUrl": "https://gutendex.com/books/?search={{key}}&page={{page}}",
            "exploreUrl": "热门公版书::https://gutendex.com/books/?sort=popular&page={{page}}\n科幻::https://gutendex.com/books/?topic=science%20fiction&page={{page}}",
            "ruleSearch": {
                "bookList": "$.results[*]",
                "name": "$.title",
                "author": "$.authors[0].name",
                "kind": "$.subjects[0]",
                "coverUrl": "$.formats['image/jpeg']",
                "bookUrl": "https://gutendex.com/books/{{$.id}}/",
            },
            "ruleBookInfo": {
                "name": "$.title",
                "author": "$.authors[0].name",
                "kind": "$.subjects[0]",
                "coverUrl": "$.formats['image/jpeg']",
                "intro": "$.summaries[0]",
                "tocUrl": "https://gutendex.com/books/{{$.id}}/",
            },
            "ruleToc": {
                "chapterList": "$",
                "chapterName": "$.title",
                "chapterUrl": "$.formats['text/plain; charset=utf-8']||$.formats['text/plain; charset=us-ascii']||$.formats['text/html']",
            },
            "ruleContent": {
                "content": "body@html||$",
                "replaceRegex": "",
            },
        },
    ]


def seed_demo_sources_if_empty(db: ReaderDB) -> int:
    """仅当 book_sources 表为空时写入 2 个公版演示书源，返回写入条数。"""
    import time

    with db.transaction() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM book_sources WHERE deleted_at IS NULL"
        ).fetchone()
        if row and int(row[0]) > 0:
            return 0
        sources = get_demo_book_sources()
        now_ms = int(time.time() * 1000)
        count = 0
        for idx, src in enumerate(sources):
            conn.execute(
                """
                INSERT OR IGNORE INTO book_sources
                (source_url, source_name, source_group, book_source_type, enabled,
                 enabled_explore, health_level, health_note, custom_order, weight, raw_json, updated_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, 1, 'green', '公版演示书源', ?, 0, ?, ?, NULL)
                """,
                (
                    src["bookSourceUrl"],
                    src["bookSourceName"],
                    src.get("bookSourceGroup", ""),
                    int(src.get("bookSourceType", 0)),
                    1 if src.get("enabled", True) else 0,
                    idx,
                    json.dumps(src, ensure_ascii=False),
                    now_ms,
                ),
            )
            count += 1
        return count
