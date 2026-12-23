#!/usr/bin/env bash
# Build a Debian/Ubuntu .deb package into dist/ (no root or extra tools needed).
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "build-deb.sh: dpkg-deb is required (install dpkg-dev / dpkg)." >&2
  exit 1
fi

VERSION="$(python3 -c 'import sys; sys.path.insert(0, "src"); import rikosd; print(rikosd.__version__)')"
PKG="rikosd"
ARCH="all"
DIST_DIR="$REPO_ROOT/dist"
DEB_NAME="${PKG}_${VERSION}_${ARCH}.deb"
DEB_PATH="$DIST_DIR/$DEB_NAME"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

ROOT="$STAGE/root"
LIBDIR="$ROOT/usr/lib/rikosd"
mkdir -p "$LIBDIR" "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/share/doc/$PKG"

# Mirror the portable checkout under /usr/lib/rikosd so bin/rikosd resolves
# src/ and tools/firmware/ relative to itself at runtime.
cp -a bin src tools assets captures scripts docs packaging \
      README.md LICENSE CONTRIBUTING.md FINDINGS.md pyproject.toml \
      "$LIBDIR/"
find "$LIBDIR" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$LIBDIR" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete
chmod 0755 "$LIBDIR/bin/rikosd"

# Safety check: never ship firmware dumps, derived sectors/, or build caches.
LEAKS="$(find "$LIBDIR" -type f -name "*.bin" ! -path "$LIBDIR/captures/edid-RTK-0x1920.bin" -o -type d -name "sectors")"
if [[ -n "$LEAKS" ]]; then
  echo "ABORT: unexpected firmware binary or sectors/ found in package:" >&2
  echo "$LEAKS" >&2
  exit 1
fi

ln -s "/usr/lib/rikosd/bin/rikosd" "$ROOT/usr/bin/rikosd"
install -Dm644 packaging/dev.riktek.RikOSD.desktop \
  "$ROOT/usr/share/applications/dev.riktek.RikOSD.desktop"
install -Dm644 packaging/dev.riktek.RikOSD.metainfo.xml \
  "$ROOT/usr/share/metainfo/dev.riktek.RikOSD.metainfo.xml"
install -Dm644 assets/rikosd.svg \
  "$ROOT/usr/share/icons/hicolor/scalable/apps/dev.riktek.RikOSD.svg"
install -Dm644 assets/rikosd-256.png \
  "$ROOT/usr/share/icons/hicolor/256x256/apps/dev.riktek.RikOSD.png"
install -Dm644 packaging/60-rikosd-i2c.rules \
  "$ROOT/usr/lib/udev/rules.d/60-rikosd-i2c.rules"
install -Dm644 README.md "$ROOT/usr/share/doc/$PKG/README.md"
install -Dm644 LICENSE "$ROOT/usr/share/doc/$PKG/LICENSE"

INSTALLED_SIZE="$(du -sk "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Maintainer: RikOSD Contributors <ezyway@users.noreply.github.com>
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1
Recommends: python3-pil, i2c-tools
Homepage: https://github.com/ezyway/RikOSD
Description: Linux DDC/CI controller for Realtek portable monitors
 RikOSD controls the Riitek 15.6" 1080p portable monitor (RTK 0x1920,
 Realtek RTD2556-class scaler) directly over /dev/i2c-N DDC/CI without
 external tools.
 .
 It includes a GTK4/libadwaita controller app, a scriptable CLI, EDID/MCCS
 inspection, profiles, and optional experimental firmware tooling (Firmware
 Lab and Boot Animation Studio). Firmware writes are dry-run by default and
 can damage or brick the monitor if misused.
EOF

cat > "$ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
  if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
    udevadm trigger --subsystem-match=i2c-dev >/dev/null 2>&1 || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
  fi
fi
exit 0
EOF

cat > "$ROOT/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
  if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
  fi
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
  fi
fi
exit 0
EOF
chmod 0755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"

mkdir -p "$DIST_DIR"
rm -f "$DEB_PATH" "$DEB_PATH.sha256"
dpkg-deb --build --root-owner-group "$ROOT" "$DEB_PATH" >/dev/null
(cd "$DIST_DIR" && sha256sum "$DEB_NAME" > "$DEB_NAME.sha256")

echo "Built Debian package: $DEB_PATH"
echo "Checksum:             $DIST_DIR/$DEB_NAME.sha256"
