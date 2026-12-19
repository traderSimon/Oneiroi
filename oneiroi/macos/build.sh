#!/bin/bash
# Build a standalone macOS client outside the source tree. Requires Command Line Tools.
set -euo pipefail
cd "$(dirname "$0")"
src="$(cd .. && pwd -P)"
product=Oneiroi
identifier=io.oneiroi.mac
if [[ "${1:-}" == --trial ]]; then
  shift
  product="Oneiroi 试用"
  identifier=io.oneiroi.mac.trial
fi
dest="${1:-$(cd ../../.. && pwd -P)/$product.app}"
if [[ $# -gt 1 || "${dest##*/}" != "$product.app" || -L "$dest" ]]; then
  echo "Expected a non-symlink destination named $product.app" >&2
  exit 1
fi
if [[ -e "$dest" ]] && [[ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$dest/Contents/Info.plist" 2>/dev/null || true)" != "$identifier" ]]; then
  echo "Refusing to replace an unrelated bundle" >&2
  exit 1
fi
work="${ONEIROI_BUILD_DIR:-${TMPDIR:-/tmp}}"
mkdir -p "$work" "$(dirname "$dest")"
temp="$(mktemp -d "$work/oneiroi-mac.XXXXXXXX")"
trap 'rm -rf "$temp"' EXIT
export TMPDIR="$temp/" CLANG_MODULE_CACHE_PATH="$temp/modules" COPYFILE_DISABLE=1
bundle="$temp/Oneiroi.app"
resources="$bundle/Contents/Resources"
mkdir -p "$bundle/Contents/MacOS" "$resources/oneiroi/web"
cp Info.plist "$bundle/Contents/"
if [[ "$identifier" != io.oneiroi.mac ]]; then
  plutil -replace CFBundleIdentifier -string "$identifier" "$bundle/Contents/Info.plist"
  plutil -replace CFBundleName -string "$product" "$bundle/Contents/Info.plist"
  plutil -replace CFBundleDisplayName -string "$product" "$bundle/Contents/Info.plist"
fi
cp "$src/LICENSE" "$resources/oneiroi/LICENSE"
plutil -lint "$bundle/Contents/Info.plist"
swiftc -O -target "$(uname -m)-apple-macosx13.0" -module-cache-path "$temp/modules" \
  -module-name Oneiroi main.swift -o "$bundle/Contents/MacOS/Oneiroi"
for file in "$src"/*.py; do
  [[ "${file##*/}" == test_* || -L "$file" ]] || cp "$file" "$resources/oneiroi/"
done
rsync -r --exclude '.*' --exclude '__pycache__' --exclude '*.pyc' "$src/web/" "$resources/oneiroi/web/"
if [[ -n "${ONEIROI_GH_DIR:-}" ]]; then
  mkdir -p "$resources/oneiroi/vendor/gh"
  cp "$ONEIROI_GH_DIR/bin/gh" "$ONEIROI_GH_DIR/LICENSE" "$resources/oneiroi/vendor/gh/"
  codesign --verify --strict "$resources/oneiroi/vendor/gh/gh" ||
    codesign --force --sign - --timestamp=none "$resources/oneiroi/vendor/gh/gh"
fi
if [[ -f Oneiroi.icns ]]; then
  cp Oneiroi.icns "$resources/"
else
  icons="$temp/Oneiroi.iconset"
  mkdir "$icons"
  for size in 16 32 128 256 512; do
    sips -z "$size" "$size" Oneiroi.png --out "$icons/icon_${size}x${size}.png" >/dev/null
    sips -z "$((size*2))" "$((size*2))" Oneiroi.png --out "$icons/icon_${size}x${size}@2x.png" >/dev/null
  done
  iconutil -c icns -o "$resources/Oneiroi.icns" "$icons"
fi
codesign --force --sign - --timestamp=none "$bundle"
codesign --verify --strict --deep "$bundle"
if [[ -e "$dest" ]]; then mv "$dest" "$temp/previous.app"; fi
if ! mv "$bundle" "$dest"; then
  if [[ -d "$temp/previous.app" ]]; then mv "$temp/previous.app" "$dest"; fi
  exit 1
fi
printf 'Built %s\n' "$dest"
