#!/bin/bash
# Build Inspoh.app (with its widget) and install it in ~/Applications.
# Your Apple developer team ID is read from $INSPOH_DEVELOPMENT_TEAM or a git-ignored mac/.team file.
set -euo pipefail
cd "$(dirname "$0")"
export INSPOH_DEVELOPMENT_TEAM="${INSPOH_DEVELOPMENT_TEAM:-$(cat .team 2>/dev/null || true)}"
[ -n "$INSPOH_DEVELOPMENT_TEAM" ] || { echo "Set INSPOH_DEVELOPMENT_TEAM or put your team ID in mac/.team"; exit 1; }
xcodegen generate >/dev/null
xcodebuild -project InspohMac.xcodeproj -scheme Inspoh -configuration Release -derivedDataPath build -allowProvisioningUpdates build | grep -E "error:|BUILD" || true
osascript -e 'tell application "Inspoh" to quit' >/dev/null 2>&1 || true
sleep 1
rm -rf ~/Applications/Inspoh.app
ditto build/Build/Products/Release/Inspoh.app ~/Applications/Inspoh.app
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f ~/Applications/Inspoh.app
pluginkit -a ~/Applications/Inspoh.app/Contents/PlugIns/InspohWidget.appex
killall chronod 2>/dev/null || true   # refresh widgets
echo "Installed ~/Applications/Inspoh.app"
