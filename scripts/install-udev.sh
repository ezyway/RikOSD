#!/usr/bin/env bash
# Install (or remove) the RikOSD udev rule that grants DDC/CI access on
# /dev/i2c-* without running as root every time.
#
#   sudo scripts/install-udev.sh              install rule, reload udev
#   sudo scripts/install-udev.sh --uninstall  remove rule, reload udev
#
# For testing without root, point RIKOSD_UDEV_RULES_DIR at a writable directory.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
RULE_NAME="60-rikosd-i2c.rules"
RULE_SRC="$REPO_ROOT/packaging/$RULE_NAME"
DEFAULT_DIR="/etc/udev/rules.d"
RULES_DIR="${RIKOSD_UDEV_RULES_DIR:-$DEFAULT_DIR}"
RULE_DST="$RULES_DIR/$RULE_NAME"
MODE="install"

for arg in "$@"; do
  case "$arg" in
    --uninstall) MODE="uninstall" ;;
    -h|--help)
      sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "install-udev.sh: unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

if [[ "$RULES_DIR" == "$DEFAULT_DIR" && "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "install-udev.sh must be run as root to write to $DEFAULT_DIR:" >&2
  echo "  sudo \"$0\"${1:+ $*}" >&2
  exit 1
fi

reload_udev() {
  if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
    udevadm trigger --subsystem-match=i2c-dev >/dev/null 2>&1 || true
  fi
}

if [[ "$MODE" == "uninstall" ]]; then
  rm -f "$RULE_DST"
  reload_udev
  echo "Removed $RULE_DST"
  exit 0
fi

if [[ ! -f "$RULE_SRC" ]]; then
  echo "install-udev.sh: rule source not found: $RULE_SRC" >&2
  exit 1
fi

mkdir -p "$RULES_DIR"
install -m 0644 "$RULE_SRC" "$RULE_DST"
echo "Installed $RULE_DST"

# Group fallback: create the i2c group if possible and add the invoking user.
if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
  if getent group i2c >/dev/null 2>&1 || groupadd --system i2c >/dev/null 2>&1; then
    target_user="${SUDO_USER:-}"
    if [[ -n "$target_user" && "$target_user" != "root" ]]; then
      if id -nG "$target_user" 2>/dev/null | tr ' ' '\n' | grep -qx "i2c"; then
        echo "User $target_user is already in group i2c."
      elif usermod -aG i2c "$target_user" >/dev/null 2>&1; then
        echo "Added $target_user to group i2c (log out and back in for it to take effect)."
      else
        echo "Note: could not add $target_user to group i2c; uaccess ACL should still apply." >&2
      fi
    fi
  fi
fi

reload_udev
echo "Reloaded udev rules for i2c-dev."
echo "If the monitor bus still shows 'no access', reconnect the monitor or re-login."
echo "Check with: $REPO_ROOT/bin/rikosd buses"
