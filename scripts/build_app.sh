#!/bin/bash
# Builds "Music Rename.app" with its own Python.
#
#   scripts/build_app.sh             signed for this Mac (Apple Development)
#   scripts/build_app.sh --debug     same, debug build (accepts --demo app/fixtures)
#   scripts/build_app.sh --release   Developer ID, notarized .dmg in app/dist
#
# --release reads the App Store Connect key from ~/.appstoreconnect
# (config.json with key_id/issuer_id, private_keys/AuthKey_<key_id>.p8).
set -euo pipefail

TEAM_ID=92C82JCL3V
PY_VERSION=3.12.16
PY_BUILD=20261215
PY_SHA256=608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255
PY_NAME="cpython-${PY_VERSION}+${PY_BUILD}-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_BUILD}/${PY_NAME/+/%2B}"

mode=${1:-}
config=release
case "$mode" in
  "" | --release) ;;
  --debug) config=debug ;;
  *) echo "unknown option: $mode" >&2; exit 2 ;;
esac

root=$(cd "$(dirname "$0")/.." && pwd)
cache="$root/app/.build/bundle"
dist="$root/app/dist"
app="$dist/Music Rename.app"
res="$app/Contents/Resources"
mkdir -p "$cache" "$dist"

# --- signing identity: chosen by certificate type, then checked against the team
kind="Apple Development"
[ "$mode" = --release ] && kind="Developer ID Application"
identity=
while read -r hash; do
  team=$(security find-certificate -a -Z -p | awk -v h="$hash" '
      /^SHA-1 hash:/ { on = ($3 == h) } on && !/^SHA/ { print }' |
    openssl x509 -noout -subject -nameopt multiline | awk '/organizationalUnitName/ { print $3 }')
  [ "$team" = "$TEAM_ID" ] && identity=$hash && break
done < <(security find-identity -v -p codesigning | awk -v k="\"$kind" 'index($0, k) { print $2 }')
if [ -z "$identity" ]; then
  echo "No \"$kind\" certificate of team $TEAM_ID in the keychain." >&2
  exit 1
fi

# --- Python runtime (pinned, verified)
archive="$cache/$PY_NAME"
[ -f "$archive" ] || curl -fsSL --retry 3 -o "$archive" "$PY_URL"
echo "$PY_SHA256  $archive" | shasum -a 256 -c - >/dev/null || { echo "Python archive: wrong checksum" >&2; exit 1; }

# --- assemble
swift build --package-path "$root/app" -c "$config" --arch arm64
bin=$(swift build --package-path "$root/app" -c "$config" --arch arm64 --show-bin-path)
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$res/app"
cp "$bin/MusicRenameApp" "$app/Contents/MacOS/MusicRename"
cp "$root/app/Resources/Info.plist" "$app/Contents/Info.plist"
version=$(sed -n 's/^version = "\(.*\)"/\1/p' "$root/pyproject.toml")
plutil -replace CFBundleShortVersionString -string "$version" "$app/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$version" "$app/Contents/Info.plist"

tar -xzf "$archive" -C "$res"
py="$res/python"
lib="$py/lib/python3.12"
rm -rf "$py"/{include,share} "$py"/lib/{itcl*,tcl*,tk*,thread*,pkgconfig,libtcl*,libtk*} \
  "$lib"/{test,idlelib,tkinter,turtledemo,turtle.py,ensurepip,lib2to3,pydoc_data,site-packages} \
  "$lib"/lib-dynload/_tkinter*
find "$py/bin" -mindepth 1 ! -name python3.12 -delete
cp "$root/app/python/run_bridge.py" "$res/app/"
cp -R "$root/src/music_rename" "$res/app/"
# lets importlib.metadata report the version, as in a normal install
info="$res/app/music_rename-$version.dist-info"
mkdir "$info"
printf 'Metadata-Version: 2.1\nName: music-rename\nVersion: %s\n' "$version" >"$info/METADATA"
find "$res" -name __pycache__ -type d -prune -exec rm -rf {} +
mkdir -p "$res/licenses"
cp "$root/LICENSE" "$res/licenses/music-rename.txt"
cp "$root"/app/Resources/licenses/* "$res/licenses/"

iconset="$cache/AppIcon.iconset"
rm -rf "$iconset"
swift "$root/scripts/make_icon.swift" "$iconset"
iconutil -c icns "$iconset" -o "$res/AppIcon.icns"

# --- sign, innermost first
stamp=--timestamp=none
[ "$mode" = --release ] && stamp=--timestamp
sign() { codesign --force --sign "$identity" --options runtime "$stamp" "$@" 2>&1 | { grep -v "replacing existing signature" || true; }; }
find "$py" -type f \( -name '*.so' -o -name '*.dylib' \) -print0 | while IFS= read -r -d '' f; do sign "$f"; done
sign "$py/bin/python3.12"
sign --entitlements "$root/app/Resources/entitlements.plist" "$app"
codesign --verify --deep --strict "$app"
signed=$(codesign -dv "$app" 2>&1 | sed -n 's/^TeamIdentifier=//p')
[ "$signed" = "$TEAM_ID" ] || { echo "signed by the wrong team: $signed" >&2; exit 1; }
echo "Built $app ($(du -sh "$app" | cut -f1 | tr -d ' '))"
[ "$mode" = --release ] || exit 0

# --- disk image, notarization
dmg="$dist/MusicRename-$version.dmg"
stage="$cache/dmg"
rm -rf "$stage" "$dmg"
mkdir -p "$stage"
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
hdiutil create -quiet -volname "Music Rename" -srcfolder "$stage" -format UDZO "$dmg"
codesign --sign "$identity" --timestamp "$dmg"
asc="$HOME/.appstoreconnect"
key_id=$(plutil -extract key_id raw "$asc/config.json")
xcrun notarytool submit "$dmg" --wait --key "$asc/private_keys/AuthKey_$key_id.p8" \
  --key-id "$key_id" --issuer "$(plutil -extract issuer_id raw "$asc/config.json")"
xcrun stapler staple "$dmg"
spctl --assess --type open --context context:primary-signature --verbose "$dmg"
echo "Ready: $dmg"
