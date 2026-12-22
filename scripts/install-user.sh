#!/usr/bin/env bash
# Install RikOSD desktop integration for the current user (no root needed):
#   - ~/.local/bin/rikosd symlink to this checkout
#   - application launcher + icon in the desktop menus
#   - systemd user service unit for the OSD daemon (enabled, not started)
#
#   scripts/install-user.sh              install
#   scripts/install-user.sh --uninstall  remove
#   scripts/install-user.sh --no-service skip the systemd user unit
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
LAUNCHER="$REPO_ROOT/bin/rikosd"

BIN_DIR="$HOME/.local/bin"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_DIR/applications"
ICON_DIR="$DATA_DIR/icons/hicolor/scalable/apps"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
UNIT_DIR="$CONFIG_DIR/systemd/user"
APP_ID="dev.riktek.RikOSD"
SERVICE_NAME="rikosd-osd.service"

MODE="install"
WITH_SERVICE=1
for arg in "$@"; do
  case "$arg" in
    --uninstall) MODE="uninstall" ;;
    --no-service) WITH_SERVICE=0 ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "install-user.sh: unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

systemctl_user() {
  if [[ "${RIKOSD_NO_SYSTEMCTL:-0}" == "1" ]]; then
    return 1
  fi
  command -v systemctl >/dev/null 2>&1 || return 1
  systemctl --user "$@"
}

refresh_caches() {
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "$DATA_DIR/icons/hicolor" >/dev/null 2>&1 || true
  fi
}

if [[ "$MODE" == "uninstall" ]]; then
  rm -f "$BIN_DIR/rikosd" "$APP_DIR/$APP_ID.desktop" "$ICON_DIR/$APP_ID.svg"
  if [[ "$WITH_SERVICE" -eq 1 ]]; then
    systemctl_user disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
    rm -f "$UNIT_DIR/$SERVICE_NAME"
    systemctl_user daemon-reload >/dev/null 2>&1 || true
  fi
  refresh_caches
  echo "Removed RikOSD desktop integration for this user."
  exit 0
fi

if [[ ! -f "$LAUNCHER" ]]; then
  echo "install-user.sh: launcher not found: $LAUNCHER" >&2
  exit 1
fi
chmod +x "$LAUNCHER" 2>/dev/null || true

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"
ln -sfn "$LAUNCHER" "$BIN_DIR/rikosd"

install -m 0644 "$REPO_ROOT/assets/rikosd.svg" "$ICON_DIR/$APP_ID.svg"

# Point the launcher at the symlink explicitly so it works even when
# ~/.local/bin is not on the desktop session's PATH.
desktop_tmp="$(mktemp)"
trap 'rm -f "$desktop_tmp"' EXIT
sed -e "s|^Exec=rikosd gui\$|Exec=\"$BIN_DIR/rikosd\" gui|" \
    -e "s|^Exec=rikosd gui --page firmware\$|Exec=\"$BIN_DIR/rikosd\" gui --page firmware|" \
    "$REPO_ROOT/packaging/$APP_ID.desktop" > "$desktop_tmp"
install -m 0644 "$desktop_tmp" "$APP_DIR/$APP_ID.desktop"

echo "Installed launcher:  $BIN_DIR/rikosd -> $LAUNCHER"
echo "Installed desktop:   $APP_DIR/$APP_ID.desktop"
echo "Installed icon:      $ICON_DIR/$APP_ID.svg"

if [[ "$WITH_SERVICE" -eq 1 ]]; then
  mkdir -p "$UNIT_DIR"
  install -m 0644 "$REPO_ROOT/packaging/$SERVICE_NAME" "$UNIT_DIR/$SERVICE_NAME"
  echo "Installed unit:      $UNIT_DIR/$SERVICE_NAME"
  if systemctl_user daemon-reload; then
    if systemctl_user enable "$SERVICE_NAME" >/dev/null 2>&1; then
      echo "Enabled $SERVICE_NAME for the next graphical login."
      echo "Start it now with:   systemctl --user start $SERVICE_NAME"
    else
      echo "Note: could not enable $SERVICE_NAME; enable it manually if wanted."
    fi
  else
    echo "Note: systemd user manager not reachable; unit file installed only."
  fi
fi

refresh_caches
echo "Done. Start the controller with: rikosd gui"
echo "Firmware Lab & Boot Animation Studio: rikosd gui --page firmware"
echo "  (Boot Animation Studio preview/GIF export needs Pillow: sudo apt install python3-pil or pip install Pillow)"
