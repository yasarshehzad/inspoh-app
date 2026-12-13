# Inspoh X Bookmarks extension

This unpacked Chrome extension captures your X bookmarks from your own
signed-in Chrome session. On X's bookmark pages it reads two things: the
bookmark cards X has rendered, and the bookmark data responses X's own page
loads (it wraps the page's `fetch`/`XMLHttpRequest` to observe only responses
whose path names a Bookmarks timeline). It sends the post URL, author, text,
timestamps, quoted-post URLs and best-effort image/video poster URLs to the
local Inspoh server, and nowhere else.

It does not request cookie access, read passwords, collect authorization
headers, make its own requests to X, write to X, download media or contact another server.
The extension token is stored in `chrome.storage.local`; server-side, Inspoh
stores only its SHA-256 hash.

## Install

1. Start Inspoh and open its **X bookmarks** section.
2. Choose **Connect Chrome** and leave the one-time code visible.
3. Open `chrome://extensions`, enable **Developer mode**, choose **Load
   unpacked**, and select this `extension` folder.
4. Open the Inspoh X Bookmarks extension, paste the code and choose **Pair**.
5. Keep Chrome running and remain signed in to X for background checks.

The first run is a full scan. Later checks start at the newest X bookmarks and
stop after finding a stable run of already-imported posts. Inspoh saves every
completed batch, so an interrupted scan can resume safely on a later run.

## Limits

- The X tab must be openable while Chrome runs. Background throttling can delay
  a check.
- X DOM changes, protected posts, expired sign-in and X access restrictions can
  interrupt capture. The extension never tries to bypass them.
- Posts that disappear from X remain in Inspoh because imported text and source
  metadata are stored locally.
- Bookmark folders are not inferred from X's unstable page DOM.
- This is incremental periodic sync, not a guarantee of continuous or
  real-time synchronization.

The MIT-licensed Bookmark X project supplied the capture model and informs the
DOM extraction. See `LICENSE-BOOKMARK-X.txt`.
