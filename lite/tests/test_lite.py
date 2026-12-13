"""Inspoh Lite tests: import, de-duplication, extension API compatibility, FTS search and MCP tools.

Run:  python3 -m unittest discover -s lite/tests -v
All data is synthetic and lives in a temporary directory.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path

LITE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LITE))

ORIGIN = "chrome-extension://mhgbakaknipemflkfjgonbhpadggblnd"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="inspoh-lite-test-"))
        os.environ["INSPOH_LITE_DIR"] = str(self.tmp)
        import store
        self.store = store
        self.conn = store.connect()

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------------------- de-dup
class CanonicalTests(Base):
    def test_tracking_noise_and_cosmetic_differences_collapse(self):
        c = self.store.canonical
        self.assertEqual(c("https://www.Example.com/tools/?utm_source=chatgpt.com&gclid=1"), c("https://example.com/tools"))
        self.assertEqual(c("https://youtu.be/abc123XYZ"), c("https://www.youtube.com/watch?v=abc123XYZ&t=40s"))
        self.assertNotEqual(c("https://example.com/a?page=2"), c("https://example.com/a?page=3"))

    def test_x_and_twitter_aliases_share_one_post(self):
        c = self.store.canonical
        self.assertEqual(c("https://twitter.com/someone/status/123?s=20"), "x:123")
        self.assertEqual(c("https://x.com/i/web/status/123"), "x:123")

    def test_merge_keeps_earliest_date_appends_note_and_unions_tags(self):
        s = self.store
        first, created = s.upsert(self.conn, url="https://www.seesaw.website/", title="SEESAW", note="Gallery",
                                  saved_at="2026-03-01T00:00:00Z", tags=["Design"], boards=["Inspiration"])
        second, created2 = s.upsert(self.conn, url="https://seesaw.website/?utm_source=x", title="Other title",
                                    note="Daily picks", saved_at="2026-01-15T00:00:00Z", tags=["Chrome"], boards=["Galleries"])
        self.assertTrue(created)
        self.assertFalse(created2)
        self.assertEqual(first, second)
        item = s.get_item(self.conn, first)
        self.assertEqual(item["title"], "SEESAW")
        self.assertEqual(item["savedAt"], "2026-01-15T00:00:00Z")
        self.assertIn("Gallery", item["note"])
        self.assertIn("Daily picks", item["note"])
        self.assertEqual(sorted(item["tags"]), ["Chrome", "Design"])
        self.assertEqual(sorted(b["name"] for b in item["boards"]), ["Galleries", "Inspiration"])
        # The same note again is not duplicated.
        s.upsert(self.conn, url="https://seesaw.website", note="Daily picks")
        self.assertEqual(s.get_item(self.conn, first)["note"].count("Daily picks"), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 1)


# ---------------------------------------------------------------------------- imports
class SearchTests(Base):
    def setUp(self):
        super().setUp()
        s = self.store
        s.upsert(self.conn, url="https://motion.dev/", title="Motion (prev Framer Motion)", note="React animation library",
                 tags=["Animation"], boards=["UI components & libraries"])
        s.upsert(self.conn, url="https://trailshotai.com/", title="TrailShot AI", note="Trail Runner competitor", boards=["Trail Runner"])
        s.upsert(self.conn, url="https://x.com/i/web/status/99", title="post", body="Seedance 2.5 makes cinematic shorts", author="Ana @ana")
        self.conn.commit()

    def test_prefix_multiword_and_field_search(self):
        s = self.store
        self.assertEqual(s.list_items(self.conn, q="anim")["total"], 1)               # prefix + tag + note
        self.assertEqual(s.list_items(self.conn, q="trail runner")["total"], 1)        # AND across words
        self.assertEqual(s.list_items(self.conn, q="seedance cinematic")["items"][0]["kind"], "x")  # X body text
        self.assertEqual(s.list_items(self.conn, q="framer react")["total"], 1)
        self.assertEqual(s.list_items(self.conn, q="nothing-like-this")["total"], 0)
        self.assertEqual(s.list_items(self.conn, q='"); DROP TABLE items; --')["total"], 0)

    def test_board_filter_and_board_names_are_searchable(self):
        s = self.store
        board = self.conn.execute("SELECT id FROM boards WHERE name='Trail Runner'").fetchone()[0]
        self.assertEqual(s.list_items(self.conn, q="trail", board=board)["total"], 1)
        self.assertEqual(s.list_items(self.conn, q="motion", board=board)["total"], 0)
        self.assertEqual(s.list_items(self.conn, q="libraries")["total"], 1)

    def test_edits_reindex(self):
        s = self.store
        item = s.list_items(self.conn, q="trailshot")["items"][0]
        s.update_item(self.conn, item["id"], {"note": "racket sports video analysis", "tags": ["Sports"]})
        self.assertEqual(s.list_items(self.conn, q="racket")["total"], 1)
        self.assertEqual(s.list_items(self.conn, q="competitor")["total"], 0)


# ---------------------------------------------------------------------------- HTTP + extension API
class ServerTests(Base):
    def setUp(self):
        super().setUp()
        import server
        server._conn = None
        self.server_mod = server
        self.httpd = server.make_server(0)
        self.port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.server_mod._conn:
            self.server_mod._conn.close()
            self.server_mod._conn = None
        super().tearDown()

    def call(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        hdrs = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=hdrs)
        res = conn.getresponse()
        raw = res.read()
        result = (res.status, json.loads(raw) if raw and res.getheader("Content-Type", "").startswith("application/json") else raw, dict(res.getheaders()))
        conn.close()
        return result

    def ui(self, path, body):
        return self.call("POST", path, body, {"X-Hub-CSRF": "local", "Origin": f"http://127.0.0.1:{self.port}"})

    def ext(self, path, body, token=None, origin=ORIGIN):
        headers = {"Origin": origin}
        if token:
            headers["Authorization"] = "Bearer " + token
        return self.call("POST", path, body, headers)

    def pair(self):
        status, started, _ = self.ui("/api/x/pair/start", {})
        self.assertEqual(status, 200)
        status, paired, headers = self.ext("/api/x/pair", {"code": started["code"]})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), ORIGIN)
        return paired["token"]

    def test_extension_pairing_and_ingest_match_the_hub_contract(self):
        status, _, headers = self.call("OPTIONS", "/api/x/sync/batch", headers={"Origin": ORIGIN})
        self.assertEqual(status, 204)
        self.assertIn("Authorization", headers["Access-Control-Allow-Headers"])
        token = self.pair()
        # Only the hash of the token is stored.
        raw_db = (self.tmp / "inspoh.db").read_bytes() + (self.tmp / "inspoh.db-wal").read_bytes() if (self.tmp / "inspoh.db-wal").exists() else (self.tmp / "inspoh.db").read_bytes()
        self.assertNotIn(token.encode(), raw_db)
        self.assertIn(hashlib.sha256(token.encode()).hexdigest().encode(), raw_db)
        # A pairing code works once.
        status, _, _ = self.ext("/api/x/sync/status", {}, token)
        self.assertEqual(status, 200)
        self.assertEqual(self.ext("/api/x/sync/intent", {"phase": "started", "mode": "recent", "counts": {"scanned": 0}}, token)[0], 200)
        record = {"id": "555", "url": "https://x.com/i/web/status/555", "text": "A lovely motion reel",
                  "author": {"username": "Studio @studio · 2h", "displayName": "Studio @studio · 2h"},
                  "postCreatedAt": "2026-12-01T10:00:00Z", "media": {"images": ["https://pbs.twimg.com/media/z.jpg"], "videos": []},
                  "quotedPosts": [], "capturedAt": "2026-12-10T08:00:00Z", "origin": "Inspoh Chrome extension"}
        status, result, _ = self.ext("/api/x/sync/batch", {"mode": "recent", "records": [record]}, token)
        self.assertEqual(status, 200)
        self.assertEqual(result["accepted"], [{"id": "555", "state": "saved"}])
        self.assertEqual(result["counts"]["created"], 1)
        self.assertEqual(result["status"]["uniqueImported"], 1)
        status, again, _ = self.ext("/api/x/sync/batch", {"mode": "recent", "records": [record]}, token)
        self.assertEqual(again["counts"], {"created": 0, "existing": 1, "invalid": 0, "failed": 0})
        status, items, _ = self.call("GET", "/api/items?kind=x")
        self.assertEqual(items["total"], 1)
        self.assertEqual(items["items"][0]["author"], "Studio @studio")
        self.assertEqual(items["items"][0]["boards"][0]["name"], "X bookmarks")
        status, done, _ = self.ext("/api/x/sync/intent", {"phase": "success", "mode": "recent", "counts": {}, "reason": "recent_overlap"}, token)
        self.assertEqual(done["state"], "success")
        self.assertTrue(done["lastSuccessAt"])
        status, gone, _ = self.ext("/api/x/sync/disconnect", {}, token)
        self.assertFalse(gone["connected"])
        self.assertEqual(self.ext("/api/x/sync/status", {}, token)[0], 401)

    def test_extension_safety_properties(self):
        token = self.pair()
        self.assertEqual(self.ext("/api/x/pair", {"code": "ABCD-EFGH"})[0], 400)                 # wrong/used code
        self.assertEqual(self.ext("/api/x/sync/status", {}, token, origin="chrome-extension://evil")[0], 403)
        self.assertEqual(self.call("OPTIONS", "/api/x/pair", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.ext("/api/x/sync/status", {}, "wrong-token")[0], 401)
        bad = {"url": "https://x.com/i/web/status/1", "cookies": "ct0=secret"}
        self.assertEqual(self.ext("/api/x/sync/batch", {"records": [bad]}, token)[0], 400)
        self.assertEqual(self.ext("/api/x/sync/batch", {"records": [{"url": "https://example.com/"}]}, token)[0], 400)
        self.assertEqual(self.ext("/api/x/sync/batch", {"records": [{"url": f"https://x.com/i/web/status/{i}"} for i in range(201)]}, token)[0], 400)
        # Pairing codes can only be created from the local UI with the CSRF header.
        self.assertEqual(self.call("POST", "/api/x/pair/start", {})[0], 403)
        self.assertEqual(self.ext("/api/x/pair/start", {})[0], 403)

    def test_ui_api_guards_quick_save_edit_and_media_ranges(self):
        self.assertEqual(self.call("GET", "/api/status", host="evil.example:3434")[0], 403)          # DNS rebinding
        self.assertEqual(self.call("POST", "/api/items", {"url": "https://example.com"})[0], 403)    # no CSRF header
        status, saved, _ = self.ui("/api/items", {"url": "https://example.com/tool", "title": "A tool", "note": "try later"})
        self.assertEqual(status, 201)
        item_id = saved["item"]["id"]
        self.assertEqual(self.ui("/api/items", {"url": "javascript:alert(1)"})[0], 400)
        status, again, _ = self.ui("/api/items", {"url": "https://www.example.com/tool/"})
        self.assertEqual((status, again["created"]), (200, False))
        status, board, _ = self.ui("/api/boards", {"name": "Tools"})
        status, edited, _ = self.ui(f"/api/items/{item_id}", {"title": "Better", "tags": ["a", "b"], "boards": [board["id"]], "needs_review": True})
        self.assertEqual(edited["title"], "Better")
        self.assertEqual([b["name"] for b in edited["boards"]], ["Tools"])
        self.assertEqual(self.call("GET", "/api/items?review=1")[1]["total"], 1)
        status, boards, _ = self.call("GET", "/api/boards")
        self.assertEqual(boards["boards"][0]["count"], 1)
        clip = self.tmp / "media" / "clips"
        clip.mkdir(parents=True)
        (clip / "c1.mp4").write_bytes(bytes(range(256)) * 4)
        status, body, headers = self.call("GET", "/media/clips/c1.mp4", headers={"Range": "bytes=10-19"})
        self.assertEqual(status, 206)
        self.assertEqual(body, bytes(range(10, 20)))
        self.assertEqual(headers["Content-Range"], "bytes 10-19/1024")
        self.assertEqual(self.call("GET", "/media/../inspoh.db")[0], 404)
        status, page, headers = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(self.call("GET", "/manifest.webmanifest")[0], 200)
        self.assertEqual(self.ui(f"/api/items/{item_id}/delete", {})[0], 200)

    def test_tailnet_access_only_for_listed_login_via_tailscale_serve(self):
        ts = "mac.tail1.ts.net:8443"
        proxied = {"X-Forwarded-Host": ts, "X-Forwarded-Proto": "https", "Tailscale-User-Login": "me@example.com"}
        self.assertEqual(self.call("GET", "/api/status", headers=proxied, host=ts)[0], 403)   # no remote.json: off
        (self.tmp / "remote.json").write_text(json.dumps({"host": ts, "logins": ["Me@example.com"]}))
        self.assertEqual(self.call("GET", "/api/status", headers=proxied, host=ts)[0], 200)
        self.assertEqual(self.call("GET", "/api/status", headers={**proxied, "Tailscale-User-Login": "other@example.com"}, host=ts)[0], 403)
        self.assertEqual(self.call("GET", "/api/status", headers={k: v for k, v in proxied.items() if k != "Tailscale-User-Login"}, host=ts)[0], 403)
        self.assertEqual(self.call("GET", "/api/status", headers={**proxied, "X-Forwarded-Proto": "http"}, host=ts)[0], 403)
        self.assertEqual(self.call("GET", "/api/status", headers=proxied, host="evil.example:8443")[0], 403)
        self.assertEqual(self.call("GET", "/api/status", headers={**proxied, "Sec-Fetch-Site": "cross-site"}, host=ts)[0], 403)
        write = {**proxied, "X-Hub-CSRF": "local"}
        self.assertEqual(self.call("POST", "/api/boards", {"name": "A"}, {**write, "Origin": "http://" + ts}, host=ts)[0], 403)
        self.assertEqual(self.call("POST", "/api/boards", {"name": "A"}, {**write, "Origin": "https://evil.example"}, host=ts)[0], 403)
        self.assertEqual(self.call("POST", "/api/boards", {"name": "A"}, {**write, "Origin": "https://" + ts}, host=ts)[0], 201)
        self.assertEqual(self.ext("/api/x/pair", {"code": "x"}, origin=ORIGIN)[0] in (400, 401), True)   # extension stays local-only
        status, _, _ = self.call("POST", "/api/x/pair", {"code": "x"}, {**proxied, "Origin": ORIGIN}, host=ts)
        self.assertEqual(status, 403)

    def make_items(self, n, board_names):
        ids = []
        for i in range(n):
            status, saved, _ = self.ui("/api/items", {"url": f"https://example.com/p{i}", "title": f"P{i}"})
            ids.append(saved["item"]["id"])
        boards = {name: self.ui("/api/boards", {"name": name})[1]["id"] for name in board_names}
        return ids, boards

    def test_board_delete_keeps_items_or_deletes_everything_with_typed_confirmation(self):
        ids, boards = self.make_items(3, ["Old", "Keep"])
        for item_id in ids:
            self.ui(f"/api/items/{item_id}", {"boards": [boards["Old"]]})
        self.ui(f"/api/items/{ids[0]}", {"boards": [boards["Old"], boards["Keep"]]})
        thumbs = self.tmp / "media" / "thumbs"
        thumbs.mkdir(parents=True, exist_ok=True)
        (thumbs / f"c{ids[1]}.webp").write_bytes(b"x")
        self.server_mod.db().execute("UPDATE items SET thumb=? WHERE id=?", (f"thumbs/c{ids[1]}.webp", ids[1]))
        self.server_mod.db().commit()
        self.assertEqual(self.call("GET", f"/api/boards/{boards['Old']}/stats")[1], {"items": 3, "alsoElsewhere": 1})
        # Deleting everything needs the typed word, checked on the server too.
        self.assertEqual(self.ui(f"/api/boards/{boards['Old']}/delete", {"items": True})[0], 400)
        self.assertEqual(self.ui(f"/api/boards/{boards['Old']}/delete", {"items": True, "confirm": "delete"})[0], 400)
        self.assertEqual(self.call("GET", "/api/items")[1]["total"], 3)
        status, result, _ = self.ui(f"/api/boards/{boards['Old']}/delete", {"items": True, "confirm": "DELETE"})
        self.assertEqual((status, result["itemsDeleted"]), (200, 3))
        self.assertEqual(self.call("GET", "/api/items")[1]["total"], 0)
        self.assertFalse((thumbs / f"c{ids[1]}.webp").exists())
        self.assertEqual(self.ui(f"/api/boards/{boards['Old']}/delete", {})[0], 404)
        # Board only: items stay.
        ids, boards = self.make_items(2, ["Temp"])
        for item_id in ids:
            self.ui(f"/api/items/{item_id}", {"boards": [boards["Temp"]]})
        status, result, _ = self.ui(f"/api/boards/{boards['Temp']}/delete", {})
        self.assertEqual((result["itemsKept"], result["itemsDeleted"]), (2, 0))
        self.assertEqual(self.call("GET", "/api/items")[1]["total"], 2)

    def test_bulk_move_add_remove_and_delete(self):
        ids, boards = self.make_items(4, ["A", "B"])
        for item_id in ids:
            self.ui(f"/api/items/{item_id}", {"boards": [boards["A"]]})
        # Move two from A to B.
        status, result, _ = self.ui("/api/items/bulk", {"action": "boards", "ids": ids[:2], "add": boards["B"], "remove": boards["A"]})
        self.assertEqual((status, result["changed"]), (200, 2))
        self.assertEqual(self.call("GET", f"/api/items?board={boards['A']}")[1]["total"], 2)
        self.assertEqual(self.call("GET", f"/api/items?board={boards['B']}")[1]["total"], 2)
        # Add (copy) one more to B; it stays in A.
        self.ui("/api/items/bulk", {"action": "boards", "ids": [ids[2]], "add": boards["B"]})
        self.assertEqual(self.call("GET", f"/api/items?board={boards['A']}")[1]["total"], 2)
        self.assertEqual(self.call("GET", f"/api/items?board={boards['B']}")[1]["total"], 3)
        # Board names stay searchable after moves.
        self.assertEqual(self.call("GET", "/api/items?q=B")[1]["total"] >= 3, True)
        # Remove from a board only.
        self.ui("/api/items/bulk", {"action": "boards", "ids": [ids[2]], "remove": boards["B"]})
        self.assertEqual(self.call("GET", f"/api/items?board={boards['B']}")[1]["total"], 2)
        # Bad input.
        self.assertEqual(self.ui("/api/items/bulk", {"action": "boards", "ids": ids, "add": 99999})[0], 404)
        self.assertEqual(self.ui("/api/items/bulk", {"action": "boards", "ids": ids})[0], 400)
        self.assertEqual(self.ui("/api/items/bulk", {"action": "delete", "ids": []})[0], 400)
        self.assertEqual(self.ui("/api/items/bulk", {"action": "delete", "ids": ["1; DROP"]})[0], 400)
        self.assertEqual(self.ui("/api/items/bulk", {"action": "nuke", "ids": ids})[0], 400)
        self.assertEqual(self.call("POST", "/api/items/bulk", {"action": "delete", "ids": ids})[0], 403)   # no CSRF header
        # Delete.
        status, result, _ = self.ui("/api/items/bulk", {"action": "delete", "ids": ids[:3]})
        self.assertEqual(result["deleted"], 3)
        self.assertEqual(self.call("GET", "/api/items")[1]["total"], 1)


# ---------------------------------------------------------------------------- MCP
class McpTests(Base):
    def setUp(self):
        super().setUp()
        s = self.store
        s.upsert(self.conn, url="https://eyecannndy.com/", title="Eyecandy", note="Visual technique library", boards=["Inspiration galleries"])
        s.upsert(self.conn, url="https://gsap.com/", title="GSAP", note="Animation library", boards=["UI components & libraries"], needs_review=True)
        self.conn.commit()
        import mcp_server
        self.mcp = mcp_server
        self.lib = mcp_server.Library(self.tmp / "inspoh.db")

    def rpc(self, method, params=None, mid=1):
        return self.mcp.handle(self.lib, {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})

    def test_protocol_and_tools(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["capabilities"])
        self.assertIsNone(self.mcp.handle(self.lib, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in self.rpc("tools/list")["result"]["tools"]]
        self.assertEqual(names, ["search_inspoh", "list_boards", "get_item", "recent_items"])
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in self.rpc("tools/list")["result"]["tools"]))

    def test_search_boards_item_and_errors(self):
        found = self.rpc("tools/call", {"name": "search_inspoh", "arguments": {"query": "visual technique"}})["result"]["structuredContent"]
        self.assertEqual(found["items"][0]["title"], "Eyecandy")
        scoped = self.rpc("tools/call", {"name": "search_inspoh", "arguments": {"query": "library", "board": "UI components"}})["result"]["structuredContent"]
        self.assertEqual([i["title"] for i in scoped["items"]], ["GSAP"])
        loose = self.rpc("tools/call", {"name": "search_inspoh", "arguments": {"query": "where is that eyecandy gallery"}})["result"]["structuredContent"]
        self.assertEqual(loose["matched"], "any word")
        boards = self.rpc("tools/call", {"name": "list_boards", "arguments": {}})["result"]["structuredContent"]
        self.assertEqual(boards["needsReview"], 1)
        self.assertEqual(sorted(b["name"] for b in boards["boards"]), ["Inspiration galleries", "UI components & libraries"])
        item = self.rpc("tools/call", {"name": "get_item", "arguments": {"id": found["items"][0]["id"]}})["result"]["structuredContent"]
        self.assertEqual(item["url"], "https://eyecannndy.com/")
        recent = self.rpc("tools/call", {"name": "recent_items", "arguments": {"needs_review": True}})["result"]["structuredContent"]
        self.assertEqual([i["title"] for i in recent["items"]], ["GSAP"])
        self.assertTrue(self.rpc("tools/call", {"name": "get_item", "arguments": {"id": 9999}})["result"]["isError"])
        self.assertTrue(self.rpc("tools/call", {"name": "search_inspoh", "arguments": {"query": "x", "board": "Nope"}})["result"]["isError"])
        self.assertEqual(self.rpc("tools/call", {"name": "delete_everything", "arguments": {}})["error"]["code"], -32602)
        self.assertEqual(self.rpc("nope/method")["error"]["code"], -32601)

    def test_connection_is_read_only(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.lib.db().execute("DELETE FROM items")



class CaptureRuleTests(unittest.TestCase):
    def test_sign_in_only_pages_are_not_screenshotted(self):
        import capture
        for url in ("https://chatgpt.com/c/abc", "https://gemini.google.com/u/4/app/x", "https://claude.ai/chat/1",
                    "https://console.firebase.google.com/u/5/project/p", "https://app.poki.dev/signin/",
                    "https://example.com/account/login?next=/", "https://my.gamepix.com/games"):
            self.assertTrue(capture.login_wall(url), url)
        for url in ("https://21st.dev/", "https://itch.io/developers", "https://consoleplus.com/x",
                    "https://www.krea.ai/image/1", "https://example.com/blog/login-design-patterns"):
            self.assertFalse(capture.login_wall(url), url)


if __name__ == "__main__":
    unittest.main()
