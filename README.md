# Inspoh

**A private, local library for everything you save for inspiration.** Links, X bookmarks, tools, sites and motion references go into one searchable place on your own computer, with live previews, boards and a search your AI assistant can use.

No account, no cloud, no tracking. One Python file serves it at `http://127.0.0.1:3434`, and your library is a single SQLite file you own.

## What it does

- **Save anything.** Paste links, bulk-add a list or connect the Chrome extension. Your X bookmarks sync in the background.
- **See it, don't just list it.** Inspoh captures a still of every page. When a page moves (video, canvas, animation), it records a short silent clip, so you can browse motion work as motion.
- **Find it again.** Full-text search covers titles, notes, tags and post text. Boards group things, tags cut across boards, and a review queue helps you sort new saves.
- **Ask your AI.** A read-only MCP server lets Claude, Codex and other MCP clients search your library before they search the web ("find that pricing page I saved").
- **On your Mac.** An optional native app has its own Dock icon. A desktop widget (small to extra large) shows recent saves, live previews or any board, with paging and shuffle.
- **On your phone (optional).** Reach it privately from your own devices through Tailscale Serve. It is never exposed to the internet.

## Quick start

Needs Python 3.9+ with SQLite FTS5 (the macOS system Python has it).

```sh
git clone <this repo> inspoh && cd inspoh
python3 lite/server.py            # open http://127.0.0.1:3434
```

On macOS, install it as a login item so it is always running:

```sh
lite/install.sh                   # installs and starts it; lite/install.sh uninstall removes it
```

Your library lives in `~/Library/Application Support/Inspoh Lite` (set `INSPOH_LITE_DIR` to change it).

## Previews

Previews are captured on demand, never in the background. You need Node 18+ and Playwright's Chromium (`npx playwright install chromium`).

```sh
python3 lite/capture.py --pending        # everything without a preview yet
python3 lite/capture.py --board 3        # one board
python3 lite/capture.py --x-media        # images from saved X posts
```

Capture uses a fresh, cookie-less headless browser. It never opens your own browser profiles, and it skips pages that only show a sign-in wall.

## X bookmarks

Load `extension/` as an unpacked Chrome extension and pair it from Inspoh's **X bookmarks** section. It reads only the bookmark pages you are already signed in to and sends them to your local Inspoh, nowhere else. See [extension/README.md](extension/README.md).

## AI assistants (MCP)

```sh
claude mcp add -s user inspoh -- python3 "$PWD/lite/mcp_server.py"
```

The server exposes four tools: `search_inspoh`, `list_boards`, `get_item` and `recent_items`. It opens the database read-only. `plugins/inspoh` packages the same server as a plugin.

## Mac app and widget

Needs Xcode and `brew install xcodegen`. See [mac/README.md](mac/README.md).

```sh
echo YOUR_TEAM_ID > mac/.team && mac/build.sh
```

## Access from your phone (optional)

1. Run `tailscale serve --bg --https=8443 http://127.0.0.1:3434`.
2. Create `remote.json` in the library folder:

   ```json
   {"host": "your-mac.your-tailnet.ts.net:8443", "logins": ["you@example.com"]}
   ```

Only the logins you list get in, and only through Tailscale Serve on your tailnet. Don't use Tailscale Funnel, which would make it public.

## Privacy and security

- It listens on loopback only. Requests must carry a localhost `Host` header (or pass the Tailscale check above).
- Writes need a CSRF header and a same-origin check.
- The extension token is stored only as a SHA-256 hash.
- There are no analytics, no telemetry and no outbound calls apart from the preview captures you run.

## Tests

```sh
python3 -m unittest discover -s lite/tests
node --test extension/tests/*.mjs
```

## Contributing

Issues and pull requests are welcome. Before your first commit, enable the hooks with `git config core.hooksPath .githooks`. They run `scripts/privacy_check.py`, which blocks absolute home paths and real email addresses in commits. You can add your own patterns in `~/.config/inspoh-public/denylist.txt`.

## License

MIT. The X capture model is adapted from the MIT-licensed Bookmark X project; see `extension/LICENSE-BOOKMARK-X.txt`.
