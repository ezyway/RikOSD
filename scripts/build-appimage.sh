#!/usr/bin/env bash
# Build a portable x86_64 AppImage into dist/.
#
# Uses appimagetool from PATH, $APPIMAGETOOL, or .tools/appimagetool. If none
# exists, a pinned AppImage/appimagetool release is downloaded into .tools/
# (outside git) once; set APPIMAGETOOL=/path/to/appimagetool to build offline.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

ARCH="${ARCH:-x86_64}"
if [[ "$ARCH" != "x86_64" ]]; then
  echo "build-appimage.sh: only x86_64 is configured (got ARCH=$ARCH)." >&2
  exit 1
fi

VERSION="$(python3 -c 'import sys; sys.path.insert(0, "src"); import rikosd; print(rikosd.__version__)')"
APP_ID="dev.riktek.RikOSD"
DIST_DIR="$REPO_ROOT/dist"
OUT="$DIST_DIR/rikosd-${VERSION}-${ARCH}.AppImage"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
APPDIR="$STAGE/${APP_ID}.AppDir"
LIBDIR="$APPDIR/usr/lib/rikosd"

mkdir -p "$LIBDIR" "$APPDIR/usr/bin"
cp -a bin src tools assets captures scripts docs packaging \
      README.md LICENSE CONTRIBUTING.md FINDINGS.md pyproject.toml \
      "$LIBDIR/"
find "$LIBDIR" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$LIBDIR" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete
chmod 0755 "$LIBDIR/bin/rikosd"

# Safety check: guarantee no firmware dumps or derived sectors/ leak into AppDir.
LEAKS="$(find "$LIBDIR" -type f -name "*.bin" ! -path "$LIBDIR/captures/edid-RTK-0x1920.bin" -o -type d -name "sectors")"
if [[ -n "$LEAKS" ]]; then
  echo "ABORT: unexpected firmware binary or sectors/ found in AppDir:" >&2
  echo "$LEAKS" >&2
  exit 1
fi

ln -s "/usr/lib/rikosd/bin/rikosd" "$APPDIR/usr/bin/rikosd"
install -Dm644 packaging/dev.riktek.RikOSD.desktop \
  "$APPDIR/usr/share/applications/dev.riktek.RikOSD.desktop"
install -Dm644 packaging/dev.riktek.RikOSD.desktop \
  "$APPDIR/${APP_ID}.desktop"
install -Dm644 packaging/dev.riktek.RikOSD.metainfo.xml \
  "$APPDIR/usr/share/metainfo/dev.riktek.RikOSD.metainfo.xml"
install -Dm644 assets/rikosd.svg \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps/${APP_ID}.svg"
install -Dm644 assets/rikosd-256.png \
  "$APPDIR/usr/share/icons/hicolor/256x256/apps/${APP_ID}.png"
install -m 0755 assets/rikosd-256.png "$APPDIR/${APP_ID}.png"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(cd -- "$(dirname -- "$0")" && pwd)"
export PATH="$HERE/usr/bin:$PATH"
exec "$HERE/usr/lib/rikosd/bin/rikosd" "$@"
EOF
chmod 0755 "$APPDIR/AppRun"

find_appimagetool() {
  if [[ -n "${APPIMAGETOOL:-}" ]]; then
    printf '%s\n' "$APPIMAGETOOL"
    return 0
  fi
  if command -v appimagetool >/dev/null 2>&1; then
    command -v appimagetool
    return 0
  fi
  local cached="$REPO_ROOT/.tools/appimagetool"
  if [[ -x "$cached" ]]; then
    printf '%s\n' "$cached"
    return 0
  fi

  mkdir -p "$REPO_ROOT/.tools"
  local url="${APPIMAGETOOL_URL:-https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage}"
  echo "appimagetool not found; downloading $url" >&2
  if ! curl -fsSL "$url" -o "$cached.part"; then
    rm -f "$cached.part"
    echo "build-appimage.sh: could not download appimagetool;" >&2
    echo "  install it or set APPIMAGETOOL=/path/to/appimagetool and re-run." >&2
    return 1
  fi
  chmod 0755 "$cached.part"
  mv "$cached.part" "$cached"
  printf '%s\n' "$cached"
}

TOOL="$(find_appimagetool)"
# If FUSE is unavailable (common in containers/CI), extract the tool once and
# invoke its AppRun directly.
run_tool() {
  if ARCH="$ARCH" "$TOOL" --version >/dev/null 2>&1; then
    ARCH="$ARCH" "$TOOL" "$@"
    return
  fi
  local extract_dir="$REPO_ROOT/.tools/appimagetool-extracted"
  if [[ ! -x "$extract_dir/squashfs-root/AppRun" ]]; then
    rm -rf "$extract_dir"
    mkdir -p "$extract_dir"
    (cd "$extract_dir" && "$TOOL" --appimage-extract >/dev/null)
  fi
  ARCH="$ARCH" "$extract_dir/squashfs-root/AppRun" "$@"
}

mkdir -p "$DIST_DIR"
rm -f "$OUT" "$OUT.sha256"
echo "Building AppImage from $APPDIR"
run_tool --no-appstream "$APPDIR" "$OUT"
chmod 0755 "$OUT"
(cd "$DIST_DIR" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")

echo "Built AppImage: $OUT"
echo "Checksum:       $OUT.sha256"
