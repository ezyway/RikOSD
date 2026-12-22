# Installation

RikOSD runs straight from a checkout with `./bin/rikosd ...`; no build step or
packaging is required. `scripts/install-user.sh` adds it to your desktop.

## Requirements

- Linux with `i2c-dev` and read/write access to the monitor's `/dev/i2c-N`
  (see [Permissions](#permissions)).
- Python **3.11+** (uses `tomllib`; tested with 3.14). No pip packages are
  required.
- GUI/OSD: PyGObject with GTK 4, libadwaita 1 and GTK 3
  (`python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-gtk-3.0` on
  Debian/Ubuntu) plus `xrandr` for OSD positioning. The CLI and tests work
  without them.
- **Optional:** Pillow (`python3-pil` or `pip install Pillow`) enables the GUI
  Boot Animation Studio and `rikosd fw bootanim` rendering/GIF export. The
  rest of `rikosd fw` (`status`, `inspect`, `manifest`, manifest patches) works
  without it.
- Optional reference tools: `ddcutil` and `edid-decode`. They are **not**
  invoked by RikOSD; `scripts/setup-deps.sh` unpacks them into `.tools/` for
  manual comparison without root (run with
  `PATH=$PWD/.tools/usr/bin:$PATH LD_LIBRARY_PATH=$PWD/.tools/usr/lib/x86_64-linux-gnu`).

Tested hardware and desktops are listed in
[Hardware notes](hardware.md#tested-on).

## Permissions

`/dev/i2c-*` is normally root-only or accessible only to the active local
session via logind ACLs. `rikosd buses` shows which adapters are accessible.

Install the persistent udev rule (gives local sessions a `uaccess` ACL and a
group fallback for headless setups):

```bash
sudo scripts/install-udev.sh      # installs /etc/udev/rules.d/60-rikosd-i2c.rules
./bin/rikosd buses                # reconnect the monitor or re-login if needed
sudo scripts/install-udev.sh --uninstall
```

The rule is in
[`packaging/60-rikosd-i2c.rules`](../packaging/60-rikosd-i2c.rules). Until it
is installed, a temporary `sudo chmod a+rw /dev/i2c-9` works but is reset on
reboot or reconnect.

If the bus is not passed with `--bus N`, `RIKOSD_BUS=N` or `[device] bus = N`
in the config (see [Configuration](configuration.md)), RikOSD auto-detects
the display bus by probing adapters for VCP `0xC8` (RealTek controller,
observed `0x09`) and falls back to the first adapter where any DDC/CI feature
answers.

## Desktop integration

```bash
scripts/install-user.sh                 # ~/.local/bin/rikosd, app launcher, icon, systemd user unit
scripts/install-user.sh --no-service    # skip the systemd user unit
scripts/install-user.sh --uninstall
```

This is user-level only (no root). It installs:

- `~/.local/bin/rikosd` symlink to this checkout,
- `~/.local/share/applications/dev.riktek.RikOSD.desktop` (including the
  right-click **Boot Animation & Firmware Studio** desktop action) and
  `~/.local/share/icons/hicolor/scalable/apps/dev.riktek.RikOSD.svg`,
- `~/.config/systemd/user/rikosd-osd.service` (enabled for the next graphical
  login; start now with `systemctl --user start rikosd-osd.service`).

From a release tarball, unpack `rikosd-0.2.0-linux.tar.gz` and run
`./bin/rikosd ...` or `scripts/install-user.sh` inside the extracted folder.
To build one from the checkout, run `./scripts/build-release.sh` (creates
`dist/rikosd-0.2.0-linux.tar.gz` + `.sha256` and refuses leaked dumps or
`sectors/`).

The session integration assets live in [`packaging/`](../packaging).

## Hotkeys

CLI hotkey examples for any desktop/WM (run from the checkout, or use
`rikosd` from `~/.local/bin` after desktop integration):

```bash
rikosd adjust brightness -5 --osd
rikosd adjust brightness +5 --osd
rikosd adjust volume -5 --osd
rikosd adjust volume +5 --osd
```

On GNOME, `scripts/install-gnome-shortcuts.py` registers those four commands
on `Super+Alt+Arrow` keys through GSettings, touching only its own
`/rikosd-*` entries:

```bash
scripts/install-gnome-shortcuts.py --print
scripts/install-gnome-shortcuts.py
scripts/install-gnome-shortcuts.py --uninstall
```
