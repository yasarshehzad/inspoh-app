#!/usr/bin/env python3
"""On-demand preview capture for Inspoh Lite. Run it by hand or in small batches; it is never always-on.

For each chosen item it makes a 1280×800 screenshot → small WebP still and, when
the page has video, canvas or animation, records about five seconds → a muted
480 px MP4 clip. Clips that turn out not to move are discarded. X posts use the
post's own media; YouTube videos use YouTube's poster frame.

Uses Playwright's cached headless Chromium (~/Library/Caches/ms-playwright) in a
fresh, cookie-less context. It never opens or reads your own browser profiles.

    python3 lite/capture.py --pending            # items without a preview yet
    python3 lite/capture.py --tag "Tab review 2026-12-10"
    python3 lite/capture.py --board 12 --force   # recapture one board
    python3 lite/capture.py --ids 5,9,14 --force
    python3 lite/capture.py --x-media            # download X post images only
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import media  # noqa: E402
import store  # noqa: E402

PW_CACHE = Path.home() / "Library" / "Caches" / "ms-playwright"
MEDIA_HOSTS = ("pbs.twimg.com", "i.ytimg.com")


def cached_shell():
    """Path of the newest Chromium headless shell already in the Playwright cache, or None."""
    shells = sorted(PW_CACHE.glob("chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell"),
                    key=lambda p: int(re.sub(r"\D", "", p.parts[-3]) or 0))
    return str(shells[-1]) if shells else None


def find_playwright() -> str:
    """A Playwright package whose Chromium build is already in the local cache (no downloads)."""
    if os.getenv("INSPOH_PLAYWRIGHT"):
        return os.environ["INSPOH_PLAYWRIGHT"]
    candidates = glob.glob(str(Path.home() / ".npm" / "_npx" / "*" / "node_modules" / "playwright"))
    for root in (subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip(),):
        if root:
            candidates.append(os.path.join(root, "playwright"))
    for candidate in candidates:
        try:
            browsers = json.loads(Path(candidate, "..", "playwright-core", "browsers.json").resolve().read_text())["browsers"]
        except (OSError, ValueError, KeyError):
            continue
        rev = next((b["revision"] for b in browsers if b["name"] == "chromium-headless-shell"), None) or \
            next((b["revision"] for b in browsers if b["name"] == "chromium"), None)
        if rev and (PW_CACHE / f"chromium_headless_shell-{rev}").exists():
            return str(Path(candidate).resolve())
    # Other tools update the shared npx Playwright now and then, leaving no exact match. Any package can
    # still drive an already-downloaded headless shell (see cached_shell), so use the newest one.
    if cached_shell():
        usable = [c for c in candidates if Path(c, "package.json").exists()]
        if usable:
            newest = max(usable, key=lambda c: tuple(int(x) for x in re.findall(r"\d+", json.loads(Path(c, "package.json").read_text()).get("version", "0"))[:3]))
            return str(Path(newest).resolve())
    raise SystemExit("No Playwright package matches the cached Chromium. Run `npx playwright --version` once, or set INSPOH_PLAYWRIGHT.")


def youtube_id(url: str):
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.endswith("youtube.com") and parts.path == "/watch":
        return (urllib.parse.parse_qs(parts.query).get("v") or [None])[0]
    if host == "youtu.be":
        return parts.path.strip("/") or None
    return None


def download(url: str, dest: Path, limit=8_000_000) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if urllib.parse.urlsplit(url).scheme != "https" or host not in MEDIA_HOSTS:
        return False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 InspohLite/1.0"})
        with urllib.request.urlopen(req, timeout=20) as res:
            data = res.read(limit + 1)
        if len(data) > limit or not data:
            return False
        dest.write_bytes(data)
        return True
    except OSError:
        return False


def x_media_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if "/media/" in parts.path:
        query = dict(urllib.parse.parse_qsl(parts.query))
        query.update({"name": "small"})
        if "." in parts.path.rsplit("/", 1)[-1]:
            query.pop("format", None)
        else:
            query.setdefault("format", "jpg")
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), ""))
    return url


# Pages that only show a sign-in screen to a fresh browser: a screenshot of them is just a login form,
# so they keep a plain text card instead.
LOGIN_WALL = re.compile(r"^https://(?:"
    r"(?:chatgpt\.com|chat\.openai\.com|claude\.ai|gemini\.google\.com|grok\.com)/"
    r"|(?:console\.firebase\.google\.com|play\.google\.com/console|[a-z0-9.-]*console\.[a-z0-9.-]+)/"
    r"|(?:app\.poki\.dev|developer\.playgama\.com|my\.gamepix\.com|gamealia\.app/developers|app\.clipchamp\.com)"
    r"|[^/]+/(?:[^?#]*/)?(?:signin|sign-in|login|log-in)(?:[/?#]|$)"
    r")", re.I)


def login_wall(url):
    return bool(LOGIN_WALL.match(url or ""))


def select(conn, args):
    where, params = [], []
    if args.ids:
        ids = [int(i) for i in re.findall(r"\d+", args.ids)]
        where.append("id IN (%s)" % ",".join("?" * len(ids)))
        params += ids
    if args.board:
        where.append("id IN (SELECT item_id FROM board_items WHERE board_id=?)")
        params.append(args.board)
    if args.tag:
        where.append("id IN (SELECT it.item_id FROM item_tags it JOIN tags t ON t.id=it.tag_id WHERE t.name=? COLLATE NOCASE)")
        params.append(args.tag)
    if args.pending:
        where.append("(thumb IS NULL OR capture_state='pending')")
    if args.x_media:
        where.append("kind='x' AND thumb IS NULL AND media != '[]'")
    if not args.force and not args.pending and not args.x_media:
        where.append("(capture_state IS NULL OR capture_state IN ('pending','karakeep') OR capture_state LIKE 'failed%')")
    if args.retry_failed:
        where.append("capture_state LIKE 'failed%'")
    sql = "SELECT id, url, kind, media, thumb FROM items" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY sort_at DESC"
    if args.limit:
        sql += " LIMIT %d" % args.limit
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    return rows if args.force else [r for r in rows if r["kind"] == "x" or not login_wall(r["url"])]


def finish(conn, item_id, *, thumb=None, clip=None, clear_clip=False, state="done"):
    with store.LOCK:
        sets, params = ["capture_state=?", "captured_at=?"], [state, store.now_iso()]
        if thumb:
            sets.append("thumb=?")
            params.append(thumb)
        if clip:
            sets.append("clip=?")
            params.append(clip)
        elif clear_clip:
            sets.append("clip=NULL")
        conn.execute("UPDATE items SET " + ", ".join(sets) + " WHERE id=?", (*params, item_id))
        conn.commit()


def media_capture(conn, item, root: Path, work: Path) -> bool:
    """X posts and YouTube videos: use the platform's own image instead of screenshotting."""
    urls = []
    if item["kind"] == "x":
        urls = [x_media_url(u) for u in json.loads(item["media"] or "[]") if urllib.parse.urlsplit(u).hostname == "pbs.twimg.com"]
    else:
        vid = youtube_id(item["url"])
        if vid and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", vid):
            urls = [f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"]
    for url in urls[:2]:
        raw = work / f"m{item['id']}.img"
        dest = root / "thumbs" / f"c{item['id']}.webp"
        if download(url, raw) and media.make_thumb(raw, dest):
            finish(conn, item["id"], thumb="thumbs/" + dest.name, state="media")
            return True
    return False


def run_worker(playwright: str, jobs: list, work: Path):
    job_file = work / f"jobs-{os.getpid()}-{time.time_ns()}.json"
    job_file.write_text(json.dumps(jobs))
    env = {**os.environ, "INSPOH_PLAYWRIGHT": playwright, "PLAYWRIGHT_BROWSERS_PATH": str(PW_CACHE)}
    if cached_shell():
        env.setdefault("INSPOH_CHROMIUM", cached_shell())
    proc = subprocess.Popen(["node", str(BASE / "capture_worker.mjs"), str(job_file)], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, env=env)
    for raw in proc.stdout:
        try:
            yield json.loads(raw)
        except ValueError:
            continue
    proc.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Capture preview stills and live clips for Inspoh Lite.")
    parser.add_argument("--ids")
    parser.add_argument("--board", type=int)
    parser.add_argument("--tag")
    parser.add_argument("--pending", action="store_true", help="items with no preview yet")
    parser.add_argument("--x-media", action="store_true", help="download X post images only")
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--force", action="store_true", help="recapture even if a preview exists")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch", type=int, default=12, help="pages per browser session")
    parser.add_argument("--parallel", type=int, default=2, help="browser sessions at once")
    args = parser.parse_args(argv)

    conn = store.connect()
    root = store.data_dir() / "media"
    (root / "thumbs").mkdir(parents=True, exist_ok=True)
    (root / "clips").mkdir(parents=True, exist_ok=True)
    items = select(conn, args)
    stats = {"selected": len(items), "media": 0, "stills": 0, "clips": 0, "failed": 0, "static": 0}
    work = Path(tempfile.mkdtemp(prefix="inspoh-capture-"))
    started = time.time()
    try:
        web = []
        for item in items:
            if item["kind"] == "x" or youtube_id(item["url"] or ""):
                if media_capture(conn, item, root, work):
                    stats["media"] += 1
                elif item["kind"] == "x":
                    finish(conn, item["id"], state="text")
                    continue
                else:
                    web.append(item)
                continue
            if item["url"].startswith("http"):
                web.append(item)
        if args.x_media or not web:
            print(json.dumps(stats))
            return stats
        playwright = find_playwright()
        jobs = [{"id": str(i["id"]), "url": i["url"], "workDir": str(work)} for i in web]
        has_thumb = {i["id"]: bool(i["thumb"]) for i in web}
        batches = [jobs[i:i + args.batch] for i in range(0, len(jobs), args.batch)]

        def handle(result):
            item_id = int(result["id"])
            still = None
            # A failed load (DNS, TLS, timeout) only yields a browser error page: never let it replace a real preview.
            usable = result.get("ok") or (result.get("partial") and "net::ERR" not in str(result.get("error")) and not has_thumb.get(item_id))
            if usable and result.get("screenshot") and Path(result["screenshot"]).exists():
                dest = root / "thumbs" / f"c{item_id}.webp"
                if media.make_thumb(Path(result["screenshot"]), dest):
                    still = "thumbs/" + dest.name
            clip = None
            frames = 0
            if result.get("video") and Path(result["video"]).exists():
                dest = root / "clips" / f"c{item_id}.mp4"
                kept, frames = media.make_clip(Path(result["video"]), dest, float(result.get("offset") or 0))
                clip = "clips/" + dest.name if kept else None
                shutil.rmtree(Path(result["video"]).parent, ignore_errors=True)
            if result.get("screenshot"):
                Path(result["screenshot"]).unlink(missing_ok=True)
            state = "done" if result.get("ok") else "failed: " + str(result.get("error") or "unknown")[:120]
            if still or clip:
                finish(conn, item_id, thumb=still, clip=clip, clear_clip=not clip, state=state if result.get("ok") else "partial")
            else:
                finish(conn, item_id, state=state)
            return still, clip, result, frames

        def batch_runner(batch):
            return [handle(r) for r in run_worker(playwright, batch, work)]

        with ThreadPoolExecutor(max(1, args.parallel)) as pool:
            for results in pool.map(batch_runner, batches):
                for still, clip, result, frames in results:
                    stats["stills"] += bool(still)
                    stats["clips"] += bool(clip)
                    stats["failed"] += not (still or clip)
                    stats["static"] += bool(result.get("moving") and not clip)
                    print(json.dumps({"id": result["id"], "still": bool(still), "clip": bool(clip), "frames": frames,
                                      "motion": result.get("motion"), "t": result.get("t"), "error": result.get("error")}), flush=True)
        stats["seconds"] = round(time.time() - started)
        print(json.dumps(stats))
        return stats
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
