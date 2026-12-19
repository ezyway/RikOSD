#!/usr/bin/env bash
# Run the RikOSD unit test suite (no hardware, I2C access or display needed;
# the GUI test skips itself if GTK4/libadwaita is not installed).
#
# Extra arguments are passed to unittest, e.g.:
#   scripts/test.sh -v
#   scripts/test.sh -k cli
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 -m unittest discover -s tests -t . "$@"
