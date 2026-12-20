"""Modular HTTP route dispatchers for AGY-Tavern Web UI.

Each module exposes `handle_get / handle_raw_post / handle_post` returning True when the
request was handled. `web_ui.TavernRequestHandler` mounts them in the order below.
"""

from __future__ import annotations

from routes import (
    backup,
    chat,
    legado_sources,
    lore,
    novel,
    reader_ai_sync,
    reader_shelf,
    reader_tools,
    system,
)

GET_DISPATCHERS = (
    system.handle_get,
    backup.handle_get,
    chat.handle_get,
    novel.handle_get,
    lore.handle_get,
    reader_shelf.handle_get,
    legado_sources.handle_get,
    reader_tools.handle_get,
    reader_ai_sync.handle_get,
)
# Raw (non-JSON body) POSTs: system (LAN PIN login) runs BEFORE the LAN auth gate, the rest after it.
PRE_AUTH_RAW_POST_DISPATCHERS = (system.handle_raw_post,)
RAW_POST_DISPATCHERS = (backup.handle_raw_post, novel.handle_raw_post)
POST_DISPATCHERS = (
    system.handle_post,
    chat.handle_post,
    novel.handle_post,
    lore.handle_post,
    reader_shelf.handle_post,
    legado_sources.handle_post,
    reader_tools.handle_post,
    reader_ai_sync.handle_post,
)

__all__ = [
    "GET_DISPATCHERS",
    "PRE_AUTH_RAW_POST_DISPATCHERS",
    "RAW_POST_DISPATCHERS",
    "POST_DISPATCHERS",
    "backup",
    "chat",
    "legado_sources",
    "lore",
    "novel",
    "reader_ai_sync",
    "reader_shelf",
    "reader_tools",
    "system",
]
