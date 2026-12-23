#!/usr/bin/env bash
# Build a single-file Flatpak bundle into dist/ using packaging/flatpak/.
# Requires flatpak-builder, flatpak, and the org.gnome.Platform/Sdk runtime
# (flatpak-builder can fetch missing SDK/runtime from Flathub).
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! command -v flatpak-builder >/dev/null 2>&1; then
  cat >&2 <<'EOF'
build-flatpak.sh: flatpak-builder is required.
  Debian/Ubuntu: sudo apt install flatpak flatpak-builder
  Then add Flathub (if not already):
    flatpak remote-add --if-not-exists --user flathub https://flathub.org/repo/flathub.flatpakrepo
EOF
  exit 1
fi
if ! command -v flatpak >/dev/null 2>&1; then
  echo "build-flatpak.sh: flatpak is required." >&2
  exit 1
fi

VERSION="$(python3 -c 'import sys; sys.path.insert(0, "src"); import rikosd; print(rikosd.__version__)')"
APP_ID="dev.riktek.RikOSD"
ARCH="$(flatpak --default-arch)"
MANIFEST="$REPO_ROOT/packaging/flatpak/${APP_ID}.yml"
DIST_DIR="$REPO_ROOT/dist"
OUT="$DIST_DIR/rikosd-${VERSION}-${ARCH}.flatpak"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
REPO_DIR="$STAGE/repo"
BUILD_DIR="$STAGE/build"

mkdir -p "$DIST_DIR"
rm -f "$OUT" "$OUT.sha256"

FLATPAK_BUILDER_ARGS=(
  --force-clean
  --disable-rofiles-fuse
  --default-branch="$VERSION"
  --repo="$REPO_DIR"
)
if [[ "${RIKOSD_FLATPAK_INSTALL_DEPS:-1}" != "0" ]]; then
  FLATPAK_BUILDER_ARGS+=(--install-deps-from=flathub)
fi
flatpak-builder "${FLATPAK_BUILDER_ARGS[@]}" "$BUILD_DIR" "$MANIFEST"

flatpak build-bundle \
  --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo \
  --arch="$ARCH" \
  "$REPO_DIR" "$OUT" "$APP_ID" "$VERSION"
chmod 0644 "$OUT"
(cd "$DIST_DIR" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")

echo "Built Flatpak bundle: $OUT"
echo "Checksum:             $OUT.sha256"
echo "Install locally with: flatpak install --user \"$OUT\""
