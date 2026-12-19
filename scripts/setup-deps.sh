#!/usr/bin/env bash
# Fetch ddcutil + edid-decode into .tools/ without needing root.
# The app looks here automatically if ddcutil is not installed system-wide.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .tools /tmp/rikosd-debs
cd /tmp/rikosd-debs
apt-get download ddcutil edid-decode
for deb in ddcutil_*.deb edid-decode_*.deb; do
  dpkg-deb -x "$deb" "$OLDPWD/.tools"
done
echo "Local tools ready in $OLDPWD/.tools"
