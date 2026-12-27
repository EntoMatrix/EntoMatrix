#!/bin/sh
# Run at GitHub after the build: install from the .dmg, start, update. The collection must stay.
set -eu
app="/Applications/Collection Database.app"
data="$HOME/Jörg Müller/Sammlung 100%"
install() {
    hdiutil attach -nobrowse -mountpoint /tmp/dmg "$1"
    rm -rf "$app"
    cp -R "/tmp/dmg/Collection Database.app" /Applications/
    hdiutil detach /tmp/dmg
}
check() {
    DYLD_FALLBACK_LIBRARY_PATH="$app/Contents/Resources/pango" \
        "$app/Contents/Resources/python/bin/python3" packaging/check.py "$app/Contents/Resources" "$data" "$@"
}
install "$1"
touch /tmp/installed
check
# As Finder does it.
"$app/Contents/MacOS/Collection Database" --no-browser &
for i in $(seq 90); do curl -fs http://127.0.0.1:8080/ >/dev/null && break; sleep 1; done
curl -fs http://127.0.0.1:8080/ >/dev/null || { cat "$HOME/Library/Application Support/Collection Database/log.txt"; exit 1; }
kill $!
sleep 2
# Printing and starting changed nothing in it.
codesign --verify --verbose=4 "$app" || { find "$app" -newer /tmp/installed; exit 1; }
install "$1"
check --again
echo "All fine."
