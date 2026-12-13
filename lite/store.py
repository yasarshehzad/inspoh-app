"""Inspoh Lite storage: one SQLite file with FTS5 search. Standard library only.

Everything Lite knows lives in ``inspoh.db`` inside the data directory
(default ``~/Library/Application Support/Inspoh Lite``). Preview stills and
clips live next to it in ``media/``. The server, importers, capture job and the
read-only MCP server all go through this module.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import threading
import urllib.parse
from pathlib import Path

SCHEMA_VERSION = 1
DEFAULT_DIR = Path.home() / "Library" / "Application Support" / "Inspoh Lite"
TRACKING_PARAMS = re.compile(r"^(utm_[a-z]+|gclid|gbraid|wbraid|gad_source|gad_campaignid|fbclid|mc_cid|mc_eid|ref_src|igshid|si)$", re.I)
X_HOSTS = {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com", "mobile.x.com"}
REVIEW_BOARD = "Needs review"


def data_dir() -> Path:
    return Path(os.getenv("INSPOH_LITE_DIR") or DEFAULT_DIR)


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def iso(value) -> str | None:
    """Normalise ISO strings, epoch seconds/ms or RFC dates to UTC ISO, else None."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or re.fullmatch(r"\d+(?:\.\d+)?", str(value)):
            number = float(value)
            if number > 1e12:
                number /= 1000
            stamp = dt.datetime.fromtimestamp(number, dt.timezone.utc)
        else:
            stamp = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.timezone.utc)
        return stamp.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError, OSError):
        try:
            import email.utils
            return iso(email.utils.parsedate_to_datetime(str(value)).isoformat())
        except (ValueError, TypeError, IndexError):
            return None


def valid_url(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a web link.")
    value = value.strip()
    if not value or len(value) > 2048 or re.search(r"[\x00-\x20\x7f]", value):
        raise ValueError("Enter a valid web link.")
    parts = urllib.parse.urlsplit(value)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("Only http and https links can be saved.")
    return value


def x_status_id(url) -> str | None:
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return None
    if (parts.hostname or "").lower() not in X_HOSTS:
        return None
    match = re.fullmatch(r"/(?:[^/]+/status|i/web/status)/(\d{1,30})(?:/.*)?", parts.path)
    return match.group(1) if match else None


def canonical(url: str) -> str:
    """Duplicate key for a link: same page, ignoring tracking noise and cosmetic differences."""
    ident = x_status_id(url)
    if ident:
        return "x:" + ident
    parts = urllib.parse.urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    try:
        host = host.encode("idna").decode()
    except UnicodeError:
        pass
    if host.startswith("www."):
        host = host[4:]
    if host == "m.youtube.com":
        host = "youtube.com"
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    if host in ("youtube.com",) and parts.path == "/watch":
        query = [(k, v) for k, v in query if k == "v"]
    if host == "youtu.be":
        host, query, path = "youtube.com", [("v", parts.path.strip("/"))], "/watch"
    else:
        path = re.sub(r"/{2,}", "/", parts.path or "/")
        if len(path) > 1:
            path = path.rstrip("/")
    port = parts.port
    if port and port not in (80, 443):
        host += ":" + str(port)
    return "web:" + host + path + ("?" + urllib.parse.urlencode(sorted(query)) if query else "")


def domain(url: str) -> str:
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL DEFAULT '',
  canon TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'link',
  title TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  saved_at TEXT,
  published_at TEXT,
  imported_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  sort_at TEXT NOT NULL,
  favourite INTEGER NOT NULL DEFAULT 0,
  needs_review INTEGER NOT NULL DEFAULT 0,
  thumb TEXT,
  clip TEXT,
  media TEXT NOT NULL DEFAULT '[]',
  capture_state TEXT,
  captured_at TEXT,
  origin_id TEXT,
  extra TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS items_sort ON items(sort_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS items_review ON items(needs_review, sort_at DESC);
CREATE INDEX IF NOT EXISTS items_origin ON items(origin_id);
CREATE TABLE IF NOT EXISTS tags(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS item_tags(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, PRIMARY KEY(item_id, tag_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS item_tags_tag ON item_tags(tag_id);
CREATE TABLE IF NOT EXISTS boards(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 1000, created_at TEXT NOT NULL, origin_id TEXT);
CREATE TABLE IF NOT EXISTS board_items(board_id INTEGER NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE, added_at TEXT NOT NULL,
  PRIMARY KEY(board_id, item_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS board_items_item ON board_items(item_id);
CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
  title, note, description, body, author, url, tags, boards,
  tokenize='unicode61 remove_diacritics 2', prefix='2 3');
"""

LOCK = threading.RLock()


def connect(path: Path | None = None, readonly: bool = False) -> sqlite3.Connection:
    path = Path(path or data_dir() / "inspoh.db")
    if readonly:
        conn = sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema', ?)", (str(SCHEMA_VERSION),))
        conn.commit()
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA cache_size=-2000")  # ~2 MB page cache keeps idle memory small
    return conn


# ---------------------------------------------------------------- meta

def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except ValueError:
        return default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value, ensure_ascii=False, sort_keys=True)))


# ---------------------------------------------------------------- tags and boards

def clean_tags(values) -> list[str]:
    if isinstance(values, str):
        values = values.split(",")
    out = []
    for value in values or []:
        if not isinstance(value, str):
            continue
        tag = re.sub(r"\s+", " ", value).strip().lstrip("#")[:80]
        if tag and not re.search(r"[\x00-\x1f\x7f]", tag) and tag.lower() not in {t.lower() for t in out}:
            out.append(tag)
    return out[:60]


def tag_id(conn, name):
    conn.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (name,))
    return conn.execute("SELECT id FROM tags WHERE name=? COLLATE NOCASE", (name,)).fetchone()[0]


def board_id(conn, name, position=None, description="", origin_id=None):
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:100]
    if not name:
        raise ValueError("Board names need at least one character.")
    row = conn.execute("SELECT id FROM boards WHERE name=? COLLATE NOCASE", (name,)).fetchone()
    if row:
        if position is not None:
            conn.execute("UPDATE boards SET position=? WHERE id=?", (position, row[0]))
        if description:
            conn.execute("UPDATE boards SET description=? WHERE id=? AND description=''", (description, row[0]))
        return row[0]
    cur = conn.execute("INSERT INTO boards(name, description, position, created_at, origin_id) VALUES(?,?,?,?,?)",
                       (name, description, 1000 if position is None else position, now_iso(), origin_id))
    return cur.lastrowid


def item_tags(conn, item_id):
    return [r[0] for r in conn.execute(
        "SELECT t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE it.item_id=? ORDER BY t.name COLLATE NOCASE", (item_id,))]


def item_boards(conn, item_id):
    return [dict(r) for r in conn.execute(
        "SELECT b.id, b.name FROM board_items bi JOIN boards b ON b.id=bi.board_id WHERE bi.item_id=? ORDER BY b.position, b.name", (item_id,))]


def set_tags(conn, item_id, tags, replace=False):
    if replace:
        conn.execute("DELETE FROM item_tags WHERE item_id=?", (item_id,))
    for tag in clean_tags(tags):
        conn.execute("INSERT OR IGNORE INTO item_tags(item_id, tag_id) VALUES(?, ?)", (item_id, tag_id(conn, tag)))


def set_boards(conn, item_id, boards, replace=False, added_at=None):
    """Boards are names or ids. Unknown names are created."""
    if replace:
        conn.execute("DELETE FROM board_items WHERE item_id=?", (item_id,))
    for board in boards or []:
        if isinstance(board, int) or (isinstance(board, str) and board.isdigit()):
            if not conn.execute("SELECT 1 FROM boards WHERE id=?", (int(board),)).fetchone():
                raise ValueError("That board no longer exists.")
            bid = int(board)
        else:
            bid = board_id(conn, board)
        conn.execute("INSERT OR IGNORE INTO board_items(board_id, item_id, added_at) VALUES(?,?,?)", (bid, item_id, added_at or now_iso()))


def reindex(conn, item_id):
    row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    conn.execute("DELETE FROM items_fts WHERE rowid=?", (item_id,))
    if not row:
        return
    extra = json.loads(row["extra"] or "{}")
    conn.execute("INSERT INTO items_fts(rowid, title, note, description, body, author, url, tags, boards) VALUES(?,?,?,?,?,?,?,?,?)", (
        item_id, row["title"], row["note"], row["description"],
        "\n".join(filter(None, [row["body"], extra.get("imageText", "")])),
        row["author"], row["url"] + " " + domain(row["url"]),
        " ".join(item_tags(conn, item_id)), " ".join(b["name"] for b in item_boards(conn, item_id))))


# ---------------------------------------------------------------- items

def sort_key(saved, published, imported, estimate=None):
    return saved or estimate or published or imported


def upsert(conn, *, url, title="", note="", description="", body="", author="", source="", kind=None,
           saved_at=None, published_at=None, imported_at=None, tags=(), boards=(), needs_review=None,
           favourite=None, thumb=None, media=None, origin_id=None, extra=None, canon=None, saved_estimate=None):
    """Insert or merge one item. Returns (item_id, created).

    Merging never loses information: the earliest known saved date wins, an
    existing title is kept, new notes are appended when they add something,
    tags and boards are unioned and extra metadata is merged.
    """
    with LOCK:
        key = canon or canonical(url)
        kind = kind or ("x" if key.startswith("x:") else "link")
        stamp = now_iso()
        imported_at = iso(imported_at) or stamp
        saved_at, published_at = iso(saved_at), iso(published_at)
        row = conn.execute("SELECT * FROM items WHERE canon=?", (key,)).fetchone()
        title, note, description, body = (str(v or "").strip() for v in (title, note, description, body))
        title = re.sub(r"\s+", " ", title)
        if row is None:
            sort_at = sort_key(saved_at, published_at, imported_at, iso(saved_estimate))
            cur = conn.execute("""INSERT INTO items(url, canon, kind, title, note, description, body, author, source,
                saved_at, published_at, imported_at, updated_at, sort_at, favourite, needs_review, thumb, media, origin_id, extra)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                url, key, kind, title[:1000], note[:20000], description[:4000], body[:20000], author[:200], source[:200],
                saved_at, published_at, imported_at, stamp, sort_at, int(bool(favourite)), int(bool(needs_review)),
                thumb, json.dumps(list(media or [])), origin_id, json.dumps(extra or {}, ensure_ascii=False)))
            item_id, created = cur.lastrowid, True
        else:
            item_id, created = row["id"], False
            merged_extra = {**json.loads(row["extra"] or "{}"), **(extra or {})}
            old_note = row["note"]
            if note and note not in old_note:
                note = (old_note + "\n\n" + note).strip() if old_note else note
            else:
                note = old_note
            saved = min(filter(None, [row["saved_at"], saved_at]), default=None)
            published = row["published_at"] or published_at
            imported = min(filter(None, [row["imported_at"], imported_at]))
            estimate = merged_extra.get("savedEstimate") or iso(saved_estimate)
            if saved_estimate and not merged_extra.get("savedEstimate"):
                merged_extra["savedEstimate"] = iso(saved_estimate)
            media_list = list(dict.fromkeys(json.loads(row["media"] or "[]") + list(media or [])))
            conn.execute("""UPDATE items SET title=?, note=?, description=?, body=?, author=?, source=?, saved_at=?,
                published_at=?, imported_at=?, updated_at=?, sort_at=?, favourite=?, needs_review=?, thumb=?, media=?,
                origin_id=?, extra=?, url=? WHERE id=?""", (
                row["title"] or title[:1000], note[:20000], row["description"] or description[:4000],
                row["body"] or body[:20000], row["author"] or author[:200], row["source"] or source[:200],
                saved, published, imported, stamp, sort_key(saved, published, imported, estimate),
                int(bool(row["favourite"] or favourite)),
                int(bool(row["needs_review"] if needs_review is None else needs_review)),
                row["thumb"] or thumb, json.dumps(media_list), row["origin_id"] or origin_id,
                json.dumps(merged_extra, ensure_ascii=False), row["url"] or url, item_id))
        set_tags(conn, item_id, tags)
        set_boards(conn, item_id, boards)
        reindex(conn, item_id)
        return item_id, created


def update_item(conn, item_id, changes: dict):
    with LOCK:
        row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise KeyError("That item no longer exists.")
        fields = {}
        if "title" in changes:
            title = str(changes["title"] or "").strip()
            if len(title) > 1000 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", title):
                raise ValueError("Use a title up to 1,000 characters.")
            fields["title"] = title
        if "note" in changes:
            note = str(changes["note"] or "")
            if len(note) > 20000:
                raise ValueError("Use notes up to 20,000 characters.")
            fields["note"] = note.strip()
        for flag in ("needs_review", "favourite"):
            if flag in changes:
                if not isinstance(changes[flag], bool):
                    raise ValueError("Use true or false.")
                fields[flag] = int(changes[flag])
        if fields:
            fields["updated_at"] = now_iso()
            conn.execute("UPDATE items SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(), item_id))
        if "tags" in changes:
            set_tags(conn, item_id, changes["tags"], replace=True)
        if "boards" in changes:
            if not isinstance(changes["boards"], list):
                raise ValueError("Boards must be a list.")
            set_boards(conn, item_id, changes["boards"], replace=True)
        reindex(conn, item_id)
        conn.commit()
        return get_item(conn, item_id)


def delete_item(conn, item_id):
    delete_items(conn, [item_id])


MAX_BULK = 5000


def clean_ids(values) -> list[int]:
    if not isinstance(values, list) or not values:
        raise ValueError("Choose at least one item.")
    if len(values) > MAX_BULK:
        raise ValueError(f"At most {MAX_BULK} items at once.")
    ids = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit():
            raise ValueError("Invalid item id.")
        ids.append(int(value))
    return list(dict.fromkeys(ids))


def _remove_media(conn, paths):
    """Delete preview files no remaining item points at. Only touches media/thumbs and media/clips."""
    root = data_dir() / "media"
    for rel in paths:
        if not rel or not re.fullmatch(r"(thumbs|clips)/[A-Za-z0-9_-]{1,80}\.(webp|jpg|png|mp4|webm)", rel):
            continue
        if conn.execute("SELECT 1 FROM items WHERE thumb=? OR clip=? LIMIT 1", (rel, rel)).fetchone():
            continue
        try:
            (root / rel).unlink()
        except OSError:
            pass


def delete_items(conn, item_ids) -> int:
    """Delete items for good, with their search entries and preview files. Returns how many existed."""
    with LOCK:
        media_paths, deleted = [], 0
        for item_id in item_ids:
            row = conn.execute("SELECT thumb, clip FROM items WHERE id=?", (item_id,)).fetchone()
            if not row:
                continue
            media_paths += [row["thumb"], row["clip"]]
            conn.execute("DELETE FROM items_fts WHERE rowid=?", (item_id,))
            conn.execute("DELETE FROM items WHERE id=?", (item_id,))
            deleted += 1
        conn.commit()
        _remove_media(conn, media_paths)
        return deleted


def delete_board(conn, board_id_, with_items=False) -> dict:
    """Delete a board. Its items stay in the library unless with_items is True."""
    with LOCK:
        if not conn.execute("SELECT 1 FROM boards WHERE id=?", (board_id_,)).fetchone():
            raise KeyError("That board no longer exists.")
        members = [r[0] for r in conn.execute("SELECT item_id FROM board_items WHERE board_id=?", (board_id_,))]
        conn.execute("DELETE FROM boards WHERE id=?", (board_id_,))
        if with_items:
            deleted = delete_items(conn, members)
            return {"deleted": True, "itemsDeleted": deleted, "itemsKept": 0}
        for item_id in members:
            reindex(conn, item_id)
        conn.commit()
        return {"deleted": True, "itemsDeleted": 0, "itemsKept": len(members)}


def board_stats(conn, board_id_) -> dict:
    """How many items a board holds, and how many of those also sit in another board."""
    row = conn.execute("""SELECT COUNT(*) AS n,
        SUM(EXISTS(SELECT 1 FROM board_items o WHERE o.item_id=bi.item_id AND o.board_id<>bi.board_id)) AS shared
        FROM board_items bi WHERE bi.board_id=?""", (board_id_,)).fetchone()
    return {"items": row["n"] or 0, "alsoElsewhere": row["shared"] or 0}


def bulk_boards(conn, item_ids, *, add=None, remove=None) -> int:
    """Add the items to board `add` and/or take them out of board `remove` (a move does both)."""
    with LOCK:
        for bid in (add, remove):
            if bid is not None and not conn.execute("SELECT 1 FROM boards WHERE id=?", (bid,)).fetchone():
                raise KeyError("That board no longer exists.")
        changed = 0
        stamp = now_iso()
        for item_id in item_ids:
            if not conn.execute("SELECT 1 FROM items WHERE id=?", (item_id,)).fetchone():
                continue
            if add is not None:
                conn.execute("INSERT OR IGNORE INTO board_items(board_id, item_id, added_at) VALUES(?,?,?)", (add, item_id, stamp))
            if remove is not None and remove != add:
                conn.execute("DELETE FROM board_items WHERE board_id=? AND item_id=?", (remove, item_id))
            conn.execute("UPDATE items SET updated_at=? WHERE id=?", (stamp, item_id))
            reindex(conn, item_id)
            changed += 1
        conn.commit()
        return changed


def media_url(path):
    return "/media/" + path if path else None


def public(conn, row, full=False):
    extra = json.loads(row["extra"] or "{}")
    item = {
        "id": row["id"], "url": row["url"], "kind": row["kind"], "title": row["title"] or domain(row["url"]) or "Untitled",
        "domain": domain(row["url"]), "note": row["note"], "description": row["description"],
        "author": row["author"], "source": row["source"],
        "savedAt": row["saved_at"], "publishedAt": row["published_at"], "importedAt": row["imported_at"], "sortAt": row["sort_at"],
        "savedEstimate": extra.get("savedEstimate") if not row["saved_at"] else None,
        "favourite": bool(row["favourite"]), "needsReview": bool(row["needs_review"]),
        "thumb": media_url(row["thumb"]), "clip": media_url(row["clip"]),
        "tags": item_tags(conn, row["id"]), "boards": item_boards(conn, row["id"]),
        "text": row["body"][:600] if row["kind"] == "x" else "",
    }
    if full:
        item["body"] = row["body"]
        item["captureState"] = row["capture_state"]
        item["capturedAt"] = row["captured_at"]
        item["imageText"] = extra.get("imageText", "")
        item["originalNoteRecord"] = bool(extra.get("snapshots"))
    return item


def get_item(conn, item_id, full=True):
    row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise KeyError("That item no longer exists.")
    return public(conn, row, full=full)


def fts_query(text: str) -> str:
    words = re.findall(r"[\w][\w'.+#-]*", text.lower(), re.UNICODE)[:12]
    terms = []
    for word in words:
        word = word.strip("'.-")
        if word:
            terms.append('"' + word.replace('"', "") + '"*')
    return " AND ".join(terms)


def list_items(conn, *, q="", board=None, review=False, tag=None, kind=None, media=None, limit=60, offset=0, sort="saved"):
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    where, params, join = [], [], ""
    order = "i.sort_at DESC, i.id DESC"
    if sort == "oldest":
        order = "i.sort_at ASC, i.id ASC"
    elif sort == "updated":
        order = "i.updated_at DESC, i.id DESC"
    if q:
        expr = fts_query(q)
        if not expr:
            return {"items": [], "total": 0}
        join = " JOIN items_fts f ON f.rowid=i.id "
        where.append("items_fts MATCH ?")
        params.append(expr)
        order = "bm25(items_fts, 10.0, 4.0, 2.0, 1.0, 3.0, 2.0, 6.0, 3.0), i.sort_at DESC"
    if board:
        where.append("i.id IN (SELECT item_id FROM board_items WHERE board_id=?)")
        params.append(int(board))
    if review:
        where.append("i.needs_review=1")
    if tag:
        where.append("i.id IN (SELECT it.item_id FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE t.name=? COLLATE NOCASE)")
        params.append(tag)
    if kind in ("x", "link", "image", "text"):
        where.append("i.kind=?")
        params.append(kind)
    if media == "clip":
        where.append("i.clip IS NOT NULL")
    elif media == "thumb":
        where.append("i.thumb IS NOT NULL")
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute("SELECT COUNT(*) FROM items i" + join + clause, params).fetchone()[0]
    rows = conn.execute("SELECT i.* FROM items i" + join + clause + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                        (*params, limit, offset)).fetchall()
    return {"items": [public(conn, r) for r in rows], "total": total}


def list_boards(conn, covers=4):
    boards = []
    for b in conn.execute("""SELECT b.id, b.name, b.description, b.position, COUNT(bi.item_id) AS count
            FROM boards b LEFT JOIN board_items bi ON bi.board_id=b.id GROUP BY b.id ORDER BY b.position, b.name COLLATE NOCASE"""):
        tiles = conn.execute("""SELECT i.thumb, i.clip, i.kind, i.title, i.body, i.url FROM board_items bi JOIN items i ON i.id=bi.item_id
            WHERE bi.board_id=? ORDER BY (i.clip IS NOT NULL) DESC, (i.thumb IS NOT NULL) DESC, i.sort_at DESC LIMIT ?""", (b["id"], covers)).fetchall()
        clips = conn.execute("SELECT COUNT(*) FROM board_items bi JOIN items i ON i.id=bi.item_id WHERE bi.board_id=? AND i.clip IS NOT NULL", (b["id"],)).fetchone()[0]
        boards.append({
            "id": b["id"], "name": b["name"], "description": b["description"], "count": b["count"], "clips": clips,
            "covers": [{"thumb": media_url(t["thumb"]), "clip": media_url(t["clip"]),
                        "label": (t["title"] or t["body"] or domain(t["url"]))[:80]} for t in tiles],
        })
    return boards


def counts(conn):
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "items": one("SELECT COUNT(*) FROM items"),
        "x": one("SELECT COUNT(*) FROM items WHERE kind='x'"),
        "boards": one("SELECT COUNT(*) FROM boards"),
        "needsReview": one("SELECT COUNT(*) FROM items WHERE needs_review=1"),
        "thumbs": one("SELECT COUNT(*) FROM items WHERE thumb IS NOT NULL"),
        "clips": one("SELECT COUNT(*) FROM items WHERE clip IS NOT NULL"),
    }
