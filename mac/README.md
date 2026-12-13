# Inspoh for Mac

A native window for Inspoh Lite (WKWebView on http://127.0.0.1:3434) with its own Dock icon, plus a desktop widget
(small, medium, large and extra large) showing recent saves and boards, with live previews marked.

Build and install (needs Xcode and `brew install xcodegen`):

    echo YOUR_TEAM_ID > mac/.team   # Apple developer team, kept out of git
    mac/build.sh

Links: `inspoh://open?route=all|live|review|board/<id>` opens a view; `inspoh://visit?url=<https url>` opens a saved site in the default browser.
Links to other sites open in your default browser; Inspoh pages stay in the app window.
