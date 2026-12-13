#!/usr/bin/env python3
"""Read-only MCP server for Inspoh Lite (stdio, JSON-RPC 2.0, standard library only).

Lets AI assistants search your saved inspiration first. It opens the SQLite
library read-only and exposes four tools: search_inspoh, list_boards,
get_item and recent_items. Nothing is written and nothing leaves this Mac.

Register:  claude mcp add -s user inspoh -- python3 "<abs path>/mcp_server.py"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import store  # noqa: E402

SERVER = {"name": "inspoh", "title": "Inspoh library (read-only)", "version": "1.0.0"}
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "Inspoh is the user's private library of saved websites, tools, design and motion inspiration and X bookmarks. "
    "Search it first (search_inspoh) whenever the user asks for references, tools, examples or 'that thing I saved'. "
    "Results include the user's own notes, tags and boards. Read-only."
)
TOOLS = [
    {
        "name": "search_inspoh",
        "title": "Search Inspoh",
        "description": "Full-text search over the user's saved links, notes, tags, boards and X bookmark text. "
                       "Use before searching the web when the user wants references, tools or inspiration they may have saved.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Words to search for, e.g. 'motion design prompts' or 'pricing pages'."},
            "board": {"type": "string", "description": "Optional board name or id to search within."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}},
            "required": ["query"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "list_boards",
        "title": "List Inspoh boards",
        "description": "List the user's boards (folders) with item counts and descriptions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "get_item",
        "title": "Get an Inspoh item",
        "description": "Full details of one saved item: link, title, note, tags, boards, dates and X post text.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer", "description": "Item id from search results."}},
                        "required": ["id"], "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "recent_items",
        "title": "Recently saved in Inspoh",
        "description": "The most recently saved items, optionally within one board or only those flagged 'needs review'.",
        "inputSchema": {"type": "object", "properties": {
            "board": {"type": "string", "description": "Optional board name or id."},
            "needs_review": {"type": "boolean", "default": False},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15}}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


class UnknownTool(Exception):
    pass


def compact(item, full=False):
    out = {k: item.get(k) for k in ("id", "title", "url", "note", "tags") if item.get(k) not in (None, "", [])}
    out["boards"] = [b["name"] for b in item.get("boards", [])]
    if item.get("kind") == "x":
        out["xPost"] = True
        out["author"] = item.get("author")
        out["text"] = item.get("body") if full else item.get("text")
    elif item.get("description"):
        out["description"] = item["description"][: (4000 if full else 300)]
    saved = item.get("savedAt") or item.get("savedEstimate")
    if saved:
        out["saved"] = saved[:10]
    if item.get("needsReview"):
        out["needsReview"] = True
    if item.get("clip"):
        out["hasLivePreview"] = True
    if full:
        for key in ("publishedAt", "importedAt", "source", "imageText"):
            if item.get(key):
                out[key] = item[key]
    return out


class Library:
    def __init__(self, path=None):
        self.path = Path(path or store.data_dir() / "inspoh.db")
        self.conn = None

    def db(self):
        if self.conn is None:
            if not self.path.exists():
                raise RuntimeError("The Inspoh Lite library was not found at " + str(self.path))
            self.conn = store.connect(self.path, readonly=True)
        return self.conn

    def board(self, value):
        if value in (None, ""):
            return None
        conn = self.db()
        if str(value).isdigit():
            row = conn.execute("SELECT id FROM boards WHERE id=?", (int(value),)).fetchone()
        else:
            row = conn.execute("SELECT id FROM boards WHERE name=? COLLATE NOCASE", (str(value),)).fetchone() or \
                conn.execute("SELECT id FROM boards WHERE name LIKE ? COLLATE NOCASE ORDER BY length(name) LIMIT 1", ("%" + str(value) + "%",)).fetchone()
        if not row:
            raise ValueError("No board called %r. Use list_boards to see board names." % value)
        return row[0]

    def call(self, name, args):
        conn = self.db()
        limit = max(1, min(int(args.get("limit") or 10), 50))
        if name == "search_inspoh":
            query = str(args.get("query") or "").strip()
            if not query:
                raise ValueError("Give a search query.")
            result = store.list_items(conn, q=query, board=self.board(args.get("board")), limit=limit)
            if not result["total"] and len(query.split()) > 1:
                # Fall back to any-word matching for long questions.
                words = [w for w in query.split() if len(w) > 2][:8]
                ids = {}
                for word in words:
                    for item in store.list_items(conn, q=word, board=self.board(args.get("board")), limit=limit)["items"]:
                        ids.setdefault(item["id"], [item, 0])[1] += 1
                ranked = sorted(ids.values(), key=lambda pair: -pair[1])[:limit]
                return {"query": query, "matched": "any word", "total": len(ids), "items": [compact(i) for i, _ in ranked]}
            return {"query": query, "total": result["total"], "items": [compact(i) for i in result["items"]]}
        if name == "list_boards":
            boards = store.list_boards(conn, covers=0)
            review = conn.execute("SELECT COUNT(*) FROM items WHERE needs_review=1").fetchone()[0]
            return {"boards": [{"id": b["id"], "name": b["name"], "items": b["count"], "description": b["description"] or None,
                                "livePreviews": b["clips"] or None} for b in boards],
                    "needsReview": review, "totalItems": conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]}
        if name == "get_item":
            return compact(store.get_item(conn, int(args["id"])), full=True)
        if name == "recent_items":
            result = store.list_items(conn, board=self.board(args.get("board")), review=bool(args.get("needs_review")), limit=max(1, min(int(args.get("limit") or 15), 50)))
            return {"total": result["total"], "items": [compact(i) for i in result["items"]]}
        raise UnknownTool("Unknown tool: " + str(name))


def handle(library, message):
    """Return a JSON-RPC response dict, or None for notifications."""
    method, mid = message.get("method"), message.get("id")
    if mid is None:
        return None
    try:
        if method == "initialize":
            requested = (message.get("params") or {}).get("protocolVersion")
            version = requested if requested in PROTOCOLS else PROTOCOLS[0]
            result = {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": SERVER, "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = message.get("params") or {}
            try:
                data = library.call(params.get("name"), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}],
                          "structuredContent": data, "isError": False}
            except UnknownTool as error:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(error)}}
            except (ValueError, KeyError, TypeError, RuntimeError) as error:
                result = {"content": [{"type": "text", "text": str(error).strip("'\"")}], "isError": True}
        elif method in ("resources/list", "prompts/list"):
            result = {method.split("/")[0]: []}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found: " + str(method)}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    except Exception as error:  # noqa: BLE001 - never crash the stdio loop
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": type(error).__name__ + ": " + str(error)[:300]}}


def main():
    library = Library()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except ValueError:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        batch = message if isinstance(message, list) else [message]
        replies = [r for r in (handle(library, m) for m in batch if isinstance(m, dict)) if r]
        if replies:
            sys.stdout.write(json.dumps(replies if isinstance(message, list) else replies[0], ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
