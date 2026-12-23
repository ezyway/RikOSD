# Installation

RikOSD runs straight from a checkout with `./bin/rikosd ...`, from the portable
tarball, or from Linux packages (`.deb`, AppImage, Flatpak).
`scripts/install-user.sh` adds a checkout to your desktop.

## Requirements

- Linux with `i2c-dev` and read/write access to the monitor's `/dev/i2c-N`
  (see [Permissions](#permissions)).
- Python **3.11+** (uses `tomllib`; tested with 3.14). No pip packages are
  required.
- GUI: PyGObject with GTK 4 and libadwaita 1 (`python3-gi`,
  `gir1.2-gtk-4.0`, `gir1.2-adw-1` on Debian/Ubuntu). The CLI and tests work
  without them.
- **Optional:** Pillow (`python3-pil` or `pip install Pillow`) enables the GUI
  Boot Animation Studio and `rikosd fw bootanim` rendering/GIF export. The
  rest of `rikosd fw` (`status`, `inspect`, `manifest`, manifest patches) works
  without it.
- **Experimental notice:** the Firmware Lab, Boot Animation Studio and
  `rikosd fw` commands are experimental. Writing flash can damage or brick the
  monitor; keep a verified 512 KiB backup off-device and use at your own risk.
- Optional reference tools: `ddcutil` and `edid-decode`. They are **not**
  invoked by RikOSD; `scripts/setup-deps.sh` unpacks them into `.tools/` for
  manual comparison without root (run with
  `PATH=$PWD/.tools/usr/bin:$PATH LD_LIBRARY_PATH=$PWD/.tools/usr/lib/x86_64-linux-gnu`).

Tested hardware and desktops are listed in
[Hardware notes](hardware.md#tested-on).

## Packaged installs (`.deb`, AppImage, Flatpak)

Build the Linux artifacts into `dist/` (each gets a `.sha256` checksum):

```bash
./scripts/build-release.sh --all        # tarball + .deb + AppImage + Flatpak
./scripts/build-deb.sh                  # dist/rikosd_0.3.0_all.deb
./scripts/build-appimage.sh             # dist/rikosd-0.3.0-x86_64.AppImage
./scripts/build-flatpak.sh              # dist/rikosd-0.3.0-x86_64.flatpak
```

`scripts/build-release.sh` builds the portable tarball and `.deb` by default;
pass `--appimage` / `--flatpak` (or `--all`) for the other formats. Every
package builder runs the same leak check as the tarball builder and excludes
firmware dumps, derived `sectors/`, `.tools/`, caches and tests.

### Debian / Ubuntu `.deb`

```bash
sudo apt install ./dist/rikosd_0.3.0_all.deb
rikosd --version
rikosd gui
```

- Installs `/usr/bin/rikosd` (wrapper into `/usr/lib/rikosd/`), the desktop
  entry, scalable + 256 px icons, AppStream metainfo, docs and
  `/usr/lib/udev/rules.d/60-rikosd-i2c.rules`. The post-install script reloads
  udev and refreshes desktop/icon caches, so `/dev/i2c-*` gets the `uaccess`
  ACL on the next reconnect/login.
- Depends on `python3 (>= 3.11)`, `python3-gi`, `gir1.2-gtk-4.0`,
  `gir1.2-adw-1`; recommends `python3-pil` (Boot Animation Studio rendering)
  and `i2c-tools`.
- Remove with `sudo apt remove rikosd`.

### AppImage

```bash
chmod +x dist/rikosd-0.3.0-x86_64.AppImage
./dist/rikosd-0.3.0-x86_64.AppImage --version
./dist/rikosd-0.3.0-x86_64.AppImage gui
```

The AppImage bundles the application tree, desktop entry, icon and metainfo,
but uses the host's Python 3.11+, PyGObject, GTK 4 and libadwaita (and host
Pillow for animation preview/GIF export). It does not install the udev rule;
use the `.deb`, copy `packaging/60-rikosd-i2c.rules` into
`/etc/udev/rules.d/` and reload udev, or run `sudo scripts/install-udev.sh`
from a checkout if `/dev/i2c-*` is not accessible. Building the AppImage uses
`appimagetool` from `PATH`/`$APPIMAGETOOL`, or downloads it into `.tools/`
(along with the AppImage type-2 runtime) on first build; set
`APPIMAGETOOL=/path/to/appimagetool` for an offline build.

### Flatpak

```bash
flatpak-builder --user --install --force-clean build packaging/flatpak/dev.riktek.RikOSD.yml
flatpak run dev.riktek.RikOSD
# or install the bundled single-file build:
flatpak install --user ./dist/rikosd-0.3.0-x86_64.flatpak
```

- Manifest: `packaging/flatpak/dev.riktek.RikOSD.yml`, targeting
  `org.gnome.Platform` / `org.gnome.Sdk` `50` (adjust `runtime-version` if
  your Flathub mirror differs). Build requires `flatpak` and
  `flatpak-builder`; `scripts/build-flatpak.sh` fetches missing runtime/SDK
  dependencies from Flathub and produces a single-file bundle with the
  Flathub runtime repo embedded for `flatpak install`.
- Sandbox permissions: `--device=all` for `/dev/i2c-*` DDC/CI and ISP,
  `--filesystem=home` for config/profiles and `~/rikosd-dumps` backups and
  sectors, plus Wayland/X11 and DRI access for the GTK app.
- Flatpak cannot install host udev rules. If `/dev/i2c-*` is not already
  accessible to your user (logind `uaccess` or `i2c` group), install the rule
  from the `.deb`, a checkout's `sudo scripts/install-udev.sh`, or manually
  copy `packaging/60-rikosd-i2c.rules` to `/etc/udev/rules.d/`.
- Uses the GNOME runtime's Python/PyGObject/GTK/libadwaita. Pillow is not
  bundled by the manifest, so the optional Boot Animation Studio preview/GIF
  rendering needs Pillow available; the controller, CLI, and manifest/ISP
  firmware tooling work without it.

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
scripts/install-user.sh                 # ~/.local/bin/rikosd, app launcher, icon
scripts/install-user.sh --uninstall
```

This is user-level only (no root). It installs:

- `~/.local/bin/rikosd` symlink to this checkout,
- `~/.local/share/applications/dev.riktek.RikOSD.desktop` (including the
  right-click **Firmware Lab & Boot Animation Studio (Experimental)** desktop
  action) and
  `~/.local/share/icons/hicolor/scalable/apps/dev.riktek.RikOSD.svg`.

From a release tarball, unpack `rikosd-0.3.0-linux.tar.gz` and run
`./bin/rikosd ...` or `scripts/install-user.sh` inside the extracted folder.
To build one from the checkout, run `./scripts/build-release.sh` (creates
`dist/rikosd-0.3.0-linux.tar.gz` + `.sha256` and refuses leaked dumps or
`sectors/`).

The session integration assets live in [`packaging/`](../packaging).

## Hotkeys

CLI hotkey examples for any desktop/WM (run from the checkout, or use
`rikosd` from `~/.local/bin` after desktop integration):

```bash
rikosd adjust brightness -5
rikosd adjust brightness +5
rikosd adjust volume -5
rikosd adjust volume +5
```

On GNOME, `scripts/install-gnome-shortcuts.py` registers those four commands
on `Super+Alt+Arrow` keys through GSettings, touching only its own
`/rikosd-*` entries:

```bash
scripts/install-gnome-shortcuts.py --print
scripts/install-gnome-shortcuts.py
scripts/install-gnome-shortcuts.py --uninstall
```
