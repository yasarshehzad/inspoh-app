"""X bookmark pairing and ingest for the Inspoh Chrome extension, backed by SQLite.

How it works: a one-time eight-character pairing code (stored only as a hash,
ten-minute expiry), a long-lived extension token of which only the SHA-256 hash
is kept, batches of at most 200 posts / 5 MB, credential-like keys refused and
only canonical X post URLs accepted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time

import store

MAX_BATCH_ITEMS = 200
MAX_BATCH_BYTES = 5 * 1024 * 1024
MAX_KNOWN_IDS = 12000
PAIR_TTL_SECONDS = 10 * 60
STALL_SECONDS = 3 * 60
PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ERROR_CODES = {"AUTH_REQUIRED", "RATE_LIMITED", "X_UNAVAILABLE", "NETWORK", "BACKEND", "INTERRUPTED"}
FORBIDDEN_KEYS = {"auth_token", "authorization", "cookie", "cookies", "csrf_token", "ct0", "headers", "set-cookie"}
MEDIA_HOSTS = ("https://pbs.twimg.com/", "https://video.twimg.com/")
X_BOARD = "X bookmarks"
X_TAGS = ["X bookmarks", "X automatic sync"]
META_KEY = "xsync"


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _forbidden(value):
    if isinstance(value, dict):
        return any(str(k).strip().lower() in FORBIDDEN_KEYS or _forbidden(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_forbidden(v) for v in value)
    return False


def _counts(value):
    out = {}
    for key in ("scanned", "new", "existing", "invalid", "created", "failed", "pending"):
        number = value.get(key, 0) if isinstance(value, dict) else 0
        out[key] = max(0, min(int(number), 1_000_000)) if type(number) is int else 0
    return out


def record_item(record):
    """Map one captured X record (extension or Bookmark X backup) to item fields."""
    url = next((record.get(k) for k in ("url", "tweetUrl", "postUrl", "permalink") if record.get(k)), "")
    ident = store.x_status_id(url)
    if not ident:
        raise ValueError("Every captured record must contain a canonical X post URL.")
    text = str(record.get("text") or record.get("fullText") or "").strip()
    author = record.get("author") or {}
    if isinstance(author, dict):
        handle = str(author.get("username") or "").strip().lstrip("@")
        name = str(author.get("displayName") or author.get("name") or "").strip()
        # Older captures stored "Name @handle · date" in both fields.
        m = re.search(r"@([A-Za-z0-9_]{1,15})\b", handle + " " + name)
        if m:
            handle = m.group(1)
            name = re.split(r"\s*@", name)[0].strip() or name
        author_text = (name + " @" + handle).strip() if handle else name
    else:
        author_text = str(author)
    media = []
    raw_media = record.get("media") or {}
    for value in (raw_media.get("images") or []) + [v.get("thumbnailUrl") for v in raw_media.get("videos") or [] if isinstance(v, dict)]:
        if isinstance(value, str) and value.startswith(MEDIA_HOSTS):
            media.append(value)
    has_video = bool(raw_media.get("videos"))
    title = re.sub(r"\s+", " ", text)[:140] or (author_text + " on X" if author_text else "X post")
    return {
        "url": "https://x.com/i/web/status/" + ident, "canon": "x:" + ident, "kind": "x",
        "title": title, "body": text, "author": author_text[:200],
        "published_at": record.get("postCreatedAt") or record.get("createdAt"),
        "saved_at": record.get("bookmarkedAt") or record.get("firstSavedAt"),
        "media": list(dict.fromkeys(media))[:10],
        "tags": [t for t in record.get("tags", []) if isinstance(t, str)] + X_TAGS,
        "extra": {"x": {"id": ident, "quoted": [q.get("url") for q in record.get("quotedPosts") or [] if isinstance(q, dict)][:4],
                         "capturedAt": record.get("capturedAt"), "hasVideo": has_video, "origin": record.get("origin")}},
        "captured_at": record.get("capturedAt"),
    }


class XSync:
    def __init__(self, conn, clock=time.time):
        self.conn = conn
        self.clock = clock

    def _default(self):
        return {"pairCodeHash": "", "pairExpiresAt": 0, "tokenHash": "", "pairedAt": None, "extensionsSeenAt": None,
                "lastSuccessAt": None, "lastFullSuccessAt": None, "state": "disconnected", "mode": None,
                "counts": _counts({}), "historyStatus": "incomplete", "timelineIds": [], "pages": 0,
                "completionReason": None, "error": None, "totalImported": 0, "knownIds": []}

    def _load(self):
        state = {**self._default(), **(store.get_meta(self.conn, META_KEY, {}) or {})}
        if state.get("state") == "running":
            progress = state.get("lastProgressAt")
            if not isinstance(progress, (int, float)) or self.clock() - progress > STALL_SECONDS:
                state["state"], state["error"] = "error", "INTERRUPTED"
                if state.get("mode") == "full":
                    state["historyStatus"] = "interrupted"
                self._save(state)
        return state

    def _save(self, state):
        store.set_meta(self.conn, META_KEY, state)
        self.conn.commit()

    def start_pairing(self):
        with store.LOCK:
            state = self._load()
            code = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
            state["pairCodeHash"] = _digest(code)
            state["pairExpiresAt"] = self.clock() + PAIR_TTL_SECONDS
            self._save(state)
            return {"code": code[:4] + "-" + code[4:], "expiresIn": PAIR_TTL_SECONDS}

    def pair(self, code):
        clean = str(code or "").strip().upper().replace("-", "").replace(" ", "")
        if not re.fullmatch(r"[A-Z2-9]{8}", clean):
            raise ValueError("Enter the eight-character pairing code from Inspoh.")
        with store.LOCK:
            state = self._load()
            expected = state.get("pairCodeHash", "")
            if not expected or self.clock() > float(state.get("pairExpiresAt", 0)):
                raise ValueError("This pairing code has expired. Create a new code in Inspoh.")
            if not hmac.compare_digest(_digest(clean), expected):
                raise ValueError("That pairing code is not valid.")
            token = secrets.token_urlsafe(32)
            state.update({"pairCodeHash": "", "pairExpiresAt": 0, "tokenHash": _digest(token), "pairedAt": store.now_iso(),
                          "extensionsSeenAt": store.now_iso(), "state": "ready", "error": None})
            self._save(state)
            return {"token": token, "status": self._public(state)}

    def _verify(self, state, token):
        expected = state.get("tokenHash", "")
        if not isinstance(token, str) or not expected or not hmac.compare_digest(_digest(token), expected):
            raise PermissionError("Pair the Inspoh Chrome extension first.")

    def _public(self, state):
        return {
            "connected": bool(state.get("tokenHash")), "pairedAt": state.get("pairedAt"),
            "extensionsSeenAt": state.get("extensionsSeenAt"), "lastSuccessAt": state.get("lastSuccessAt"),
            "lastFullSuccessAt": state.get("lastFullSuccessAt"), "state": state.get("state") or "disconnected",
            "mode": state.get("mode"), "historyStatus": state.get("historyStatus", "incomplete"),
            "completionReason": state.get("completionReason"), "pages": state.get("pages", 0),
            "viewport": state.get("viewport"), "uniqueImported": len(state.get("knownIds", [])),
            "counts": _counts(state.get("counts")), "error": state.get("error"),
            "totalImported": int(state.get("totalImported", 0)), "knownIds": len(state.get("knownIds", [])),
            "automaticEnabled": bool(state.get("tokenHash")) and state.get("state") != "error",
        }

    def public_status(self):
        with store.LOCK:
            return self._public(self._load())

    def token_status(self, token):
        with store.LOCK:
            state = self._load()
            self._verify(state, token)
            state["extensionsSeenAt"] = store.now_iso()
            self._save(state)
            return self._public(state)

    def intent(self, token, payload):
        with store.LOCK:
            state = self._load()
            self._verify(state, token)
            phase, mode = payload.get("phase"), payload.get("mode")
            if phase not in {"started", "progress", "success", "error", "heartbeat", "incomplete"}:
                raise ValueError("Unknown X sync state.")
            if mode not in (None, "full", "recent"):
                raise ValueError("Unknown X sync mode.")
            state["extensionsSeenAt"] = store.now_iso()
            if phase == "success" and (mode or state.get("mode")) == "full" and not (
                    payload.get("complete") is True and payload.get("reason") == "x_terminal_response"):
                phase = "incomplete"
            ordered = payload.get("orderedIds")
            if isinstance(ordered, list) and len(ordered) <= MAX_KNOWN_IDS and all(isinstance(i, str) and re.fullmatch(r"\d{1,30}", i) for i in ordered):
                state["timelineIds"] = list(dict.fromkeys(ordered + state.get("timelineIds", [])))[:MAX_KNOWN_IDS]
            viewport = payload.get("viewport")
            if isinstance(viewport, dict):
                state["viewport"] = {k: min(max(v, 0), 100000000) for k, v in viewport.items() if k in {"top", "height", "total"} and isinstance(v, (int, float))}
            if type(payload.get("pages")) is int:
                state["pages"] = max(0, min(10000, payload["pages"]))
            if isinstance(payload.get("reason"), str):
                state["completionReason"] = payload["reason"][:80]
            if phase in {"started", "progress"}:
                state["lastProgressAt"] = self.clock()
            if phase == "started":
                state.update({"state": "running", "mode": mode, "error": None, "counts": _counts(payload.get("counts"))})
                if mode == "full":
                    state["historyStatus"] = "running"
            elif phase == "progress":
                state.update({"state": "running", "mode": mode or state.get("mode"), "counts": _counts(payload.get("counts"))})
            elif phase == "success":
                state.update({"state": "success", "mode": mode or state.get("mode"), "counts": _counts(payload.get("counts")),
                              "error": None, "lastSuccessAt": store.now_iso()})
                if state["mode"] == "full":
                    state["lastFullSuccessAt"] = state["lastSuccessAt"]
                    state["historyStatus"] = "complete"
            elif phase == "incomplete":
                state.update({"state": "incomplete", "historyStatus": "incomplete", "counts": _counts(payload.get("counts")), "error": None})
            elif phase == "error":
                code = payload.get("errorCode", "INTERRUPTED")
                state.update({"state": "error", "mode": mode or state.get("mode"), "counts": _counts(payload.get("counts")),
                              "error": code if code in ERROR_CODES else "INTERRUPTED"})
                if state.get("mode") == "full":
                    state["historyStatus"] = "interrupted"
            self._save(state)
            return self._public(state)

    def receive_batch(self, token, records):
        if not isinstance(records, list) or not records:
            raise ValueError("Send between 1 and 200 captured X posts.")
        if len(records) > MAX_BATCH_ITEMS:
            raise ValueError("Send at most 200 captured X posts per batch.")
        if len(json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_BATCH_BYTES:
            raise ValueError("This captured X batch is too large.")
        if _forbidden(records):
            raise ValueError("Session credentials, cookies and request headers are not accepted.")
        mapped = []
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("Every captured X post must be an object.")
            if "tags" in record and not isinstance(record.get("tags"), list):
                raise ValueError("Captured X tags must be a list.")
            mapped.append(record_item(record))
        with store.LOCK:
            state = self._load()
            self._verify(state, token)
            accepted, created, existing = [], 0, 0
            for item in mapped:
                ident = item["extra"]["x"]["id"]
                item_id, was_new = store.upsert(
                    self.conn, url=item["url"], canon=item["canon"], kind="x", title=item["title"], body=item["body"],
                    author=item["author"], source="X", saved_at=item["saved_at"], published_at=item["published_at"],
                    tags=item["tags"], boards=[X_BOARD], media=item["media"], extra=item["extra"],
                    saved_estimate=item["captured_at"] if not item["saved_at"] else None)
                if was_new:
                    self.conn.execute("UPDATE items SET capture_state='pending' WHERE id=? AND thumb IS NULL", (item_id,))
                created += was_new
                existing += not was_new
                accepted.append({"id": ident, "state": "saved"})
            state["knownIds"] = list(dict.fromkeys(state.get("knownIds", []) + [a["id"] for a in accepted]))[-MAX_KNOWN_IDS:]
            state["totalImported"] = int(state.get("totalImported", 0)) + created
            state["lastProgressAt"] = self.clock()
            state["extensionsSeenAt"] = store.now_iso()
            self._save(state)  # commits the items too
            return {"accepted": accepted, "failed": [],
                    "counts": {"created": created, "existing": existing, "invalid": 0, "failed": 0},
                    "status": self._public(state)}

    def disconnect(self, token):
        with store.LOCK:
            state = self._load()
            self._verify(state, token)
            state.update({"tokenHash": "", "state": "disconnected", "error": None, "counts": _counts({})})
            self._save(state)
            return self._public(state)

    def adopt(self, hub_state):
        """Carry an earlier install's pairing over (token hash, history), so the extension needs no re-pair."""
        with store.LOCK:
            state = self._load()
            for key in ("tokenHash", "pairedAt", "extensionsSeenAt", "lastSuccessAt", "lastFullSuccessAt", "historyStatus",
                        "timelineIds", "pages", "completionReason", "totalImported", "knownIds"):
                if hub_state.get(key) not in (None, "", []):
                    state[key] = hub_state[key]
            state["state"] = "ready" if state.get("tokenHash") else "disconnected"
            state["error"] = None
            state["pairCodeHash"], state["pairExpiresAt"] = "", 0
            self._save(state)
            return self._public(state)
