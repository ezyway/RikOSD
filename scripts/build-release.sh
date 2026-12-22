#!/usr/bin/env bash
# Build clean distributable RikOSD release artifacts into dist/
# Strictly excludes firmware dumps, derived sectors/, .tools/, and dev caches.
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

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
