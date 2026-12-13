# Inspoh

**Find the good stuff you saved.**

Inspoh is a free, open-source library for creative references. Save a link or
bring in your X bookmarks, organise them into boards, and revisit them through
screenshots and short motion previews. Your library lives on your computer.

![Inspoh showing six fictional creative references, including three live previews](docs/library-demo.png)

## What you can do

- **Browse by sight.** See how a site looked when you captured it. On pages with
  supported animation or video, browse a short, silent clip.
- **Find a reference again.** Search titles, notes, tags and saved post text.
  Use boards to collect references and the review queue to sort new saves.
- **Bring in your X bookmarks.** Pair the optional Chrome extension to import
  bookmarks from your signed-in browser session.
- **Search from an AI assistant.** Connect the optional read-only MCP tool when
  you want an assistant to look up something you saved.
- **Keep a board on your Mac desktop.** The optional macOS widget can show
  recent saves, live previews or a board, with paging and shuffle.

## Quick start

The browser app needs Python 3.9 or newer with SQLite FTS5. The preview tools,
Chrome extension and Mac app are optional.

Clone this repository using the green **Code** button, then run this from the
repository directory.

```sh
python3 lite/server.py
```

Open [Inspoh on localhost](http://127.0.0.1:3434), then paste a URL into **Paste a link to save** and choose **Save**. No Inspoh account is required.

On macOS, run `lite/install.sh` if you want the server to start at login.
Run `lite/install.sh uninstall` to remove the login item and keep your library.

Your database and preview files are stored in
`~/Library/Application Support/Inspoh Lite` by default. Set
`INSPOH_LITE_DIR` before starting the server to use a separate library.

## Capture previews on macOS

Install Node.js 18 or newer, FFmpeg and WebP tools (on macOS with Homebrew,
`brew install ffmpeg webp`). Then install Playwright's Chromium and run the
capture command from the repository.

```sh
npx playwright install chromium
python3 lite/capture.py --pending
```

Capture is on demand. It opens saved pages in a fresh browser context without
your browser's cookies. Some pages produce a still image, and supported moving
pages can also produce a silent clip. Sign-in walls and unsupported pages can
appear as text cards.

## X bookmarks

Load `extension/` as an unpacked Chrome extension and pair it from Inspoh's **X bookmarks** section. It reads only the bookmark pages you are already signed in to and sends them to your local Inspoh, nowhere else. See [extension/README.md](extension/README.md).

## AI assistants (MCP)

```sh
claude mcp add -s user inspoh -- python3 "$PWD/lite/mcp_server.py"
```

The server exposes four tools: `search_inspoh`, `list_boards`, `get_item` and `recent_items`. It opens the database read-only. `plugins/inspoh` packages the same server as a plugin.

## Mac app and widget

The Mac app and widget are available as a developer build for macOS 15 or
later. The build requires Xcode, XcodeGen and your Apple development team.
See [mac/README.md](mac/README.md).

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
- The app has no analytics or telemetry. It can look up a saved page’s title,
  load or download preview media, and visit saved pages when you open them or
  run capture. If you connect an AI client, its own data policy applies to the
  information it receives through MCP.

## Tests

```sh
python3 -m unittest discover -s lite/tests
node --test extension/tests/*.mjs
```

## Contributing

Issues and pull requests are welcome. Before your first commit, enable the hooks with `git config core.hooksPath .githooks`. They run `scripts/privacy_check.py`, which blocks absolute home paths and real email addresses in commits. You can add your own patterns in `~/.config/inspoh-public/denylist.txt`.

## License

MIT. The X capture model is adapted from the MIT-licensed Bookmark X project; see `extension/LICENSE-BOOKMARK-X.txt`.
