#!/bin/sh
# The .dmg for macOS (Apple silicon), from the folder of packaging/build_folder.py:
#   packaging/macos/build.sh <version> <folder> <output folder>
# Signed only for itself: Apple's own signature needs a paid account, so macOS asks at the first
# start (readme). The name must be app/paths.py APP_NAME.
set -eu
name="Collection Database"
repo="$(cd "$(dirname "$0")/../.." && pwd)"
version="$1" source="$2" out="$3"
mkdir -p "$out"
stage="$(mktemp -d)"
app="$stage/$name.app/Contents"
mkdir -p "$app/MacOS"
cp -R "$source" "$app/Resources"
cp "$repo/packaging/macos/launcher.sh" "$app/MacOS/$name"
chmod +x "$app/MacOS/$name"
uv run --frozen python "$repo/packaging/icons.py" "$app/Resources/app.icns"
cat > "$app/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$name</string>
  <key>CFBundleExecutable</key><string>$name</string>
  <key>CFBundleIdentifier</key><string>org.curculio-institute.collection-database</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>app</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
codesign --force --deep --sign - "$stage/$name.app"
codesign --verify "$stage/$name.app"
ln -s /Applications "$stage/Applications"
hdiutil create -volname "$name" -srcfolder "$stage" -ov -format UDZO "$out/CollectionDatabase-$version-macOS.dmg"
