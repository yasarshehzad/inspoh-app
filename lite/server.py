#!/usr/bin/env python3
"""Inspoh: a standard-library web app on 127.0.0.1:3434.

Serves the single-page UI, the JSON API, preview media and the pairing/ingest
endpoints the Inspoh Chrome extension uses for X bookmarks. Loopback only, no
cloud services; optional private access from your other devices via Tailscale.
"""
from __future__ import annotations

import ipaddress
import json
import mimetypes
import os
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import store  # noqa: E402
import xsync  # noqa: E402

VERSION = "lite-1.0.0"
PORT = int(os.getenv("INSPOH_LITE_PORT", "3434"))
HOST = "127.0.0.1"
STATIC = BASE / "static"
MAX_BODY = 1_500_000
X_EXTENSION_ID = "mhgbakaknipemflkfjgonbhpadggblnd"
X_EXTENSION_ORIGIN = "chrome-extension://" + X_EXTENSION_ID
EXTENSION_PATHS = {"/api/x/pair", "/api/x/sync/status", "/api/x/sync/batch", "/api/x/sync/intent", "/api/x/sync/disconnect"}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/apple-touch-icon.png": ("icon-192.png", "image/png"),
    "/favicon.svg": ("icon.svg", "image/svg+xml"),
}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; "
       "connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'self'")

_conn = None


def db():
    global _conn
    if _conn is None:
        _conn = store.connect()
    return _conn


def remote_config():
    """remote.json in the data folder: {"host": "name.tailnet.ts.net:8443", "logins": ["you@example.com"]}."""
    try:
        cfg = json.loads((store.data_dir() / "remote.json").read_text())
        host = str(cfg.get("host", "")).strip().lower()
        logins = {str(x).strip().lower() for x in cfg.get("logins", []) if str(x).strip()}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return {"host": host, "logins": logins} if host and logins else None


def media_root() -> Path:
    return store.data_dir() / "media"


def public_host(hostname: str) -> bool:
    """Only fetch titles from public internet hosts (never this Mac or the LAN)."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def fetch_title(item_id: int, url: str):
    """Best-effort page title for a quick save. Runs in the background, 6 s, 512 KB max."""
    import html
    import urllib.parse
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urllib.parse.urljoin(req.full_url, newurl)
            parts = urllib.parse.urlsplit(target)
            if parts.scheme not in ("http", "https") or not public_host(parts.hostname or ""):
                return None
            return super().redirect_request(req, fp, code, msg, headers, target)

    try:
        host = urllib.parse.urlsplit(url).hostname or ""
        if not public_host(host):
            return
        opener = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh) InspohLite/1.0", "Accept": "text/html"})
        with opener.open(req, timeout=6) as res:
            if "html" not in res.headers.get("Content-Type", ""):
                return
            raw = res.read(512_000).decode(res.headers.get_content_charset() or "utf-8", "replace")
        title = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
        desc = re.search(r'<meta[^>]+(?:name|property)=["\'](?:og:)?description["\'][^>]+content=["\']([^"\']*)', raw, re.I)
        with store.LOCK:
            conn = db()
            row = conn.execute("SELECT title, description FROM items WHERE id=?", (item_id,)).fetchone()
            if not row:
                return
            if title and not row["title"]:
                conn.execute("UPDATE items SET title=? WHERE id=?", (html.unescape(re.sub(r"\s+", " ", title.group(1))).strip()[:300], item_id))
            if desc and not row["description"]:
                conn.execute("UPDATE items SET description=? WHERE id=?", (html.unescape(desc.group(1)).strip()[:1000], item_id))
            store.reindex(conn, item_id)
            conn.commit()
    except Exception:  # noqa: BLE001 - a title is optional
        return


class Handler(BaseHTTPRequestHandler):
    server_version = "InspohLite/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Paths only: never log queries, links or note text.
        if os.getenv("INSPOH_LITE_LOG"):
            print("[lite]", self.command, self.path.split("?")[0], flush=True)

    # ------------------------------------------------------------ responses
    def respond(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None, cache="no-store"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if getattr(self, "extension_cors", False) else "same-origin")
        if getattr(self, "extension_cors", False):
            self.send_header("Access-Control-Allow-Origin", X_EXTENSION_ORIGIN)
            self.send_header("Vary", "Origin")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def error(self, status, message):
        return self.respond(status, {"error": message})

    def json_body(self, limit=MAX_BODY):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if n <= 0 or n > limit:
            raise ValueError("Request body is empty or too large.")
        obj = json.loads(self.rfile.read(n))
        if not isinstance(obj, dict):
            raise ValueError("Expected a JSON object.")
        return obj

    # ------------------------------------------------------------ guards
    def local_host(self):
        host = self.headers.get("Host", "").lower()
        allowed = {f"{name}:{self.server.server_port}" for name in ("localhost", "127.0.0.1", "[::1]")}
        return host in allowed and len(self.headers.get_all("Host", [])) == 1 and "X-Forwarded-Host" not in self.headers

    def remote_user(self):
        """Tailnet access through `tailscale serve`: the proxy runs on this Mac, replaces any
        client-sent Tailscale-User-Login with the verified login, and sets the X-Forwarded-*
        headers. Only logins listed in remote.json get in."""
        cfg = remote_config()
        h = self.headers
        if not cfg or self.client_address[0] != "127.0.0.1" or len(h.get_all("Host", [])) != 1:
            return False
        host = h.get("Host", "").lower()
        login = h.get("Tailscale-User-Login", "").lower()
        return (host == cfg["host"] and h.get("X-Forwarded-Host", "").lower() == cfg["host"]
                and h.get("X-Forwarded-Proto") == "https" and len(h.get_all("Tailscale-User-Login", [])) == 1
                and login in cfg["logins"])

    def check_local(self):
        self.remote = False
        if self.headers.get("Sec-Fetch-Site") != "cross-site":
            if self.local_host():
                return True
            if self.remote_user():
                self.remote = True
                return True
        self.error(403, "Open Inspoh Lite on this Mac at http://127.0.0.1:3434, or on a device signed in to your Tailscale.")
        return False

    def check_write(self):
        if self.headers.get("X-Hub-CSRF") != "local" or len(self.headers.get_all("Origin", [])) > 1:
            return False
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        return not origin or origin == ("https://" if self.remote else "http://") + host

    def check_extension(self):
        self.extension_cors = False
        if not self.local_host() or self.headers.get("Origin", "") != X_EXTENSION_ORIGIN:
            self.error(403, "The Inspoh extension pairing origin was rejected.")
            return False
        self.extension_cors = True
        return True

    # ------------------------------------------------------------ static and media
    def send_static(self, name, mime):
        path = STATIC / name
        if not path.exists():
            return self.error(404, "Not found")
        cache = "no-cache"   # always revalidate: a local server is instant, and fixes reach the Mac app at once
        return self.respond(200, path.read_bytes(), mime, cache=cache)

    def send_media(self, rel):
        if not re.fullmatch(r"(thumbs|clips)/[A-Za-z0-9_-]{1,80}\.(webp|jpg|png|mp4|webm)", rel):
            return self.error(404, "Not found")
        path = media_root() / rel
        if not path.is_file():
            return self.error(404, "Not found")
        size = path.stat().st_size
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".webp":
            mime = "image/webp"
        rng = self.headers.get("Range", "")
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
        headers = {"Accept-Ranges": "bytes"}
        with path.open("rb") as stream:
            if match and (match.group(1) or match.group(2)):
                if match.group(1):
                    start = int(match.group(1))
                    end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
                else:
                    start, end = max(0, size - int(match.group(2))), size - 1
                if start >= size or start > end:
                    return self.respond(416, b"", mime, headers={"Content-Range": f"bytes */{size}"})
                stream.seek(start)
                data = stream.read(end - start + 1)
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                return self.respond(206, data, mime, headers=headers, cache="max-age=86400")
            return self.respond(200, stream.read(), mime, headers=headers, cache="max-age=86400")

    # ------------------------------------------------------------ verbs
    def do_HEAD(self):
        return self.do_GET()

    def do_GET(self):
        if not self.check_local():
            return
        path, _, query = self.path.partition("?")
        if path in STATIC_FILES:
            return self.send_static(*STATIC_FILES[path])
        if path.startswith("/media/"):
            return self.send_media(path[len("/media/"):])
        import urllib.parse
        args = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        try:
            with store.LOCK:
                conn = db()
                if path == "/api/status":
                    return self.respond(200, {"connected": True, "lite": True, "version": VERSION, "counts": store.counts(conn)})
                if path == "/api/boards":
                    return self.respond(200, {"boards": store.list_boards(conn), "counts": store.counts(conn)})
                if path == "/api/items":
                    q = args.get("q", "").strip()
                    if len(q) > 500:
                        raise ValueError("Search is too long.")
                    board = args.get("board") or None
                    if board and not board.isdigit():
                        raise ValueError("Invalid board.")
                    return self.respond(200, store.list_items(
                        conn, q=q, board=board, review=args.get("review") == "1", tag=args.get("tag") or None,
                        kind=args.get("kind") or None, media=args.get("media") or None,
                        limit=int(args.get("limit", 60)), offset=int(args.get("offset", 0)), sort=args.get("sort", "saved")))
                match = re.fullmatch(r"/api/items/(\d{1,12})", path)
                if match:
                    return self.respond(200, store.get_item(conn, int(match.group(1))))
                match = re.fullmatch(r"/api/boards/(\d{1,12})/stats", path)
                if match:
                    return self.respond(200, store.board_stats(conn, int(match.group(1))))
                if path == "/api/tags":
                    rows = conn.execute("""SELECT t.name, COUNT(it.item_id) AS n FROM tags t JOIN item_tags it ON it.tag_id=t.id
                        GROUP BY t.id ORDER BY n DESC, t.name LIMIT 300""").fetchall()
                    return self.respond(200, {"tags": [{"name": r[0], "count": r[1]} for r in rows]})
                if path == "/api/x/status":
                    return self.respond(200, xsync.XSync(conn).public_status())
            return self.error(404, "Not found")
        except KeyError as e:
            return self.error(404, str(e).strip("'\""))
        except ValueError as e:
            return self.error(400, str(e))

    def do_OPTIONS(self):
        if not self.check_extension():
            return
        if self.path not in EXTENSION_PATHS:
            return self.error(404, "Not found")
        return self.respond(204, headers={"Access-Control-Allow-Methods": "POST, OPTIONS",
                                          "Access-Control-Allow-Headers": "Authorization, Content-Type",
                                          "Access-Control-Max-Age": "600"})

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path in EXTENSION_PATHS:
            return self.extension_post(path)
        if not self.check_local():
            return
        if not self.check_write():
            return self.error(403, "Same-origin request required")
        try:
            data = self.json_body()
            with store.LOCK:
                conn = db()
                if path == "/api/items":
                    url = store.valid_url(data.get("url"))
                    boards = data.get("boards") or ([data["board"]] if data.get("board") else [])
                    item_id, created = store.upsert(conn, url=url, title=str(data.get("title") or ""), note=str(data.get("note") or ""),
                                                    tags=store.clean_tags(data.get("tags") or []) + ["Quick save"],
                                                    boards=boards, source="Quick save", saved_at=store.now_iso(),
                                                    needs_review=bool(data.get("needsReview", False)))
                    if created:
                        conn.execute("UPDATE items SET capture_state='pending' WHERE id=?", (item_id,))
                    conn.commit()
                    item = store.get_item(conn, item_id)
                    if created and not data.get("title"):
                        threading.Thread(target=fetch_title, args=(item_id, url), daemon=True).start()
                    return self.respond(201 if created else 200, {"item": item, "created": created})
                match = re.fullmatch(r"/api/items/(\d{1,12})", path)
                if match:
                    return self.respond(200, store.update_item(conn, int(match.group(1)), data))
                match = re.fullmatch(r"/api/items/(\d{1,12})/delete", path)
                if match:
                    store.delete_item(conn, int(match.group(1)))
                    return self.respond(200, {"deleted": True})
                if path == "/api/boards":
                    bid = store.board_id(conn, data.get("name"), description=str(data.get("description") or "")[:300])
                    conn.commit()
                    return self.respond(201, {"id": bid})
                match = re.fullmatch(r"/api/boards/(\d{1,12})", path)
                if match:
                    name = re.sub(r"\s+", " ", str(data.get("name") or "")).strip()[:100]
                    if not name:
                        raise ValueError("Board names need at least one character.")
                    conn.execute("UPDATE boards SET name=? WHERE id=?", (name, int(match.group(1))))
                    for (item_id,) in conn.execute("SELECT item_id FROM board_items WHERE board_id=?", (int(match.group(1)),)).fetchall():
                        store.reindex(conn, item_id)
                    conn.commit()
                    return self.respond(200, {"saved": True})
                match = re.fullmatch(r"/api/boards/(\d{1,12})/delete", path)
                if match:
                    with_items = data.get("items") is True
                    if with_items and data.get("confirm") != "DELETE":
                        raise ValueError("Type DELETE to delete a board and everything in it.")
                    return self.respond(200, store.delete_board(conn, int(match.group(1)), with_items=with_items))
                if path == "/api/items/bulk":
                    ids = store.clean_ids(data.get("ids"))
                    action = data.get("action")
                    if action == "delete":
                        return self.respond(200, {"deleted": store.delete_items(conn, ids)})
                    if action == "boards":
                        add, remove = data.get("add"), data.get("remove")
                        for value in (add, remove):
                            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                                raise ValueError("Invalid board.")
                        if add is None and remove is None:
                            raise ValueError("Choose a board.")
                        return self.respond(200, {"changed": store.bulk_boards(conn, ids, add=add, remove=remove)})
                    raise ValueError("Unknown action.")
                if path == "/api/x/pair/start":
                    return self.respond(200, xsync.XSync(conn).start_pairing())
            return self.error(404, "Not found")
        except KeyError as e:
            return self.error(404, str(e).strip("'\""))
        except (ValueError, TypeError) as e:
            return self.error(400, str(e))
        except Exception as e:  # sqlite3.IntegrityError for duplicate board names, etc.
            return self.error(409, type(e).__name__ + ": " + str(e)[:200])

    def extension_post(self, path):
        if not self.check_extension():
            return
        try:
            data = self.json_body(xsync.MAX_BATCH_BYTES + 65536 if path == "/api/x/sync/batch" else 16_384)
            with store.LOCK:
                sync = xsync.XSync(db())
                if path == "/api/x/pair":
                    return self.respond(200, sync.pair(data.get("code", "")))
                header = self.headers.get("Authorization", "")
                if not header.startswith("Bearer "):
                    raise PermissionError("Pair the Inspoh Chrome extension first.")
                token = header[7:].strip()
                if path == "/api/x/sync/status":
                    return self.respond(200, sync.token_status(token))
                if path == "/api/x/sync/intent":
                    return self.respond(200, sync.intent(token, data))
                if path == "/api/x/sync/disconnect":
                    return self.respond(200, sync.disconnect(token))
                return self.respond(200, sync.receive_batch(token, data.get("records")))
        except PermissionError as e:
            return self.error(401, str(e))
        except (ValueError, KeyError, TypeError) as e:
            return self.error(400, str(e))


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    # Through `tailscale serve` the browser speaks HTTP/2 and the proxy opens dozens of backend
    # connections at once for thumbnails; the default backlog of 5 refused them (502s).
    request_queue_size = 128


def make_server(port=PORT):
    return Server((HOST, port), Handler)


def serve():
    httpd = make_server()
    print(f"Inspoh Lite on http://{HOST}:{httpd.server_port} (data: {store.data_dir()})", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    serve()
