#!/usr/bin/env bash
# Build clean distributable RikOSD release artifacts into dist/
# Strictly excludes firmware dumps, derived sectors/, .tools/, and dev caches.
#
# Usage:
#   scripts/build-release.sh                 tarball + .deb (if dpkg-deb exists)
#   scripts/build-release.sh --all           tarball + .deb + AppImage + Flatpak
#   scripts/build-release.sh --appimage      also build the AppImage
#   scripts/build-release.sh --flatpak       also build the Flatpak bundle
#   scripts/build-release.sh --tarball-only  only build the portable tarball
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

BUILD_DEB=1
BUILD_APPIMAGE=0
BUILD_FLATPAK=0
for arg in "$@"; do
  case "$arg" in
    --all) BUILD_DEB=1; BUILD_APPIMAGE=1; BUILD_FLATPAK=1 ;;
    --deb) BUILD_DEB=1 ;;
    --appimage) BUILD_APPIMAGE=1 ;;
    --flatpak) BUILD_FLATPAK=1 ;;
    --no-deb) BUILD_DEB=0 ;;
    --no-appimage) BUILD_APPIMAGE=0 ;;
    --no-flatpak) BUILD_FLATPAK=0 ;;
    --tarball-only) BUILD_DEB=0; BUILD_APPIMAGE=0; BUILD_FLATPAK=0 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "build-release.sh: unknown argument: $arg" >&2; exit 2 ;;
  esac
done

VERSION="$(python3 -c 'import sys; sys.path.insert(0, "src"); import rikosd; print(rikosd.__version__)')"
DIST_DIR="$REPO_ROOT/dist"
NAME="rikosd-${VERSION}-linux"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$DIST_DIR" "$STAGE/$NAME"

# Copy distributable source, scripts, packaging, firmware tools, and docs.
cp -a README.md LICENSE CONTRIBUTING.md FINDINGS.md pyproject.toml \
      assets bin captures docs packaging scripts src tools tests \
      "$STAGE/$NAME/"

# Strip any Python bytecode / local scratch files.
find "$STAGE/$NAME" -type d -name "__pycache__" -exec rm -rf {} +
find "$STAGE/$NAME" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete

# Safety check: guarantee NO 512 KiB / 1 MiB firmware dumps or sectors/ leaked!
LEAKS="$(find "$STAGE/$NAME" -type f -name "*.bin" ! -path "*/captures/edid-RTK-0x1920.bin" -o -type d -name "sectors")"
if [[ -n "$LEAKS" ]]; then
  echo "ABORT: unexpected firmware binary or sectors/ found in bundle:" >&2
  echo "$LEAKS" >&2
  exit 1
fi

# Create clean tar.gz + sha256 checksum
TAR_PATH="$DIST_DIR/${NAME}.tar.gz"
tar -C "$STAGE" -czf "$TAR_PATH" "$NAME"
(cd "$DIST_DIR" && sha256sum "${NAME}.tar.gz" > "${NAME}.tar.gz.sha256")

echo "Built release tarball: $TAR_PATH"
echo "Checksum:              $DIST_DIR/${NAME}.tar.gz.sha256"

# Optional PEP 517 wheel/sdist if python-build is installed
if python3 -c "import build" >/dev/null 2>&1; then
  python3 -m build --outdir "$DIST_DIR"
  echo "Built Python wheel & sdist in $DIST_DIR"
else
  echo "Note: python3-build not installed; created portable tarball (run directly via ./bin/rikosd or ./scripts/install-user.sh)."
fi

if [[ "$BUILD_DEB" == 1 ]]; then
  if command -v dpkg-deb >/dev/null 2>&1; then
    "$REPO_ROOT/scripts/build-deb.sh"
  else
    echo "Note: dpkg-deb not installed; skipped .deb (install dpkg or run scripts/build-deb.sh on Debian/Ubuntu)."
  fi
fi
if [[ "$BUILD_APPIMAGE" == 1 ]]; then
  "$REPO_ROOT/scripts/build-appimage.sh"
fi
if [[ "$BUILD_FLATPAK" == 1 ]]; then
  "$REPO_ROOT/scripts/build-flatpak.sh"
fi
