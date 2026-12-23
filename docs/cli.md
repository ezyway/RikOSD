# CLI reference

The `rikosd` launcher supports the same commands against the real monitor and
the built-in mock monitor (`--mock`). Add `--json` for machine-readable output
and `--debug` to log raw DDC/CI frames to stderr.

## Synopsis

```
rikosd [--bus N] [--mock] [--debug] [--json] [--config PATH] COMMAND ...
```

Global options may be given before or after the subcommand.

## Commands

| Command | Purpose |
|---|---|
| `info [--raw-caps] [--refresh-caps]` | EDID, controller, firmware, panel facts and parsed capabilities |
| `status [--all]` | Read all known controls (`--all` adds identity VCPs and undeclared codes) |
| `get FEATURE [--raw]` | Read one VCP feature (name/alias or hex code) |
| `set FEATURE VALUE [--force] [--no-verify]` | Write one VCP feature, verify by reading back |
| `adjust FEATURE DELTA [--force] [--no-verify]` | Relative change for continuous controls, clamped to range |
| `controls` | List known features, value labels and safety status |
| `caps` | Read and parse the MCCS capabilities string (always live) |
| `timing [--raw]` | Query the live DDC/CI timing report (opcode `0x07` → `0x4E`) |
| `probe [--all] [--attempts N] [--only-supported] [--save PATH] [--diff PATH] [CODES ...]` | Raw read-only probe, full `0x00..0xFF` sweep, snapshot save and diff |
| `watch [--interval S] [--count N] [--codes ...] [--new-control]` | Poll controls and optionally poll VCP `0x02` for button events |
| `profile list \| show \| apply \| save \| delete` | Manage and apply saved scene profiles (`config.toml` + `profiles.json`) |
| `save` | Send the "save current settings" VCP command |
| `buses` | List I2C adapters and accessibility |
| `gui [--page controls\|color\|info\|explore\|firmware]` | Launch the GTK4/libadwaita controller app |
| `fw status` | Read-only ISP probe over DDC ISP `0x4A` (JEDEC, `SR1`, `WP#`) |
| `fw inspect [BACKUP]` | Offline inspection of a 512 KiB backup dump (banks, EDIDs, caps, FlashDB) |
| `fw manifest` | List verified delta features and descriptions from `tools/firmware/manifest.json` |
| `fw bootanim [OPTIONS]` | Build/preview/dry-run/flash a Bank 5 boot animation |
| `fw nosignal [OPTIONS]` | Set no-signal screen RGB (`CR6D`) and optional dedicated Palette 0 black/white no-signal OSD |

`buses` also prints the shell command for installing the udev rule when an
adapter is inaccessible.

## Features and values

Feature arguments accept names or aliases (`brightness`, `bri`, `contrast`,
`volume`, `sharpness`, `color_preset`, `language`, `input_source`,
`power_mode`, `osd_control`, `color_temp`, `red_gain`, `red_black`, …) or hex
VCP codes (`0x10`, `10`). Menu features accept labels or hex values:

```bash
./bin/rikosd set color_preset "6500 K"
./bin/rikosd set color_preset user1
./bin/rikosd set language German
./bin/rikosd adjust volume +5          # clamped at 0..100
./bin/rikosd adjust brightness 5       # plain integers are deltas too
./bin/rikosd probe 0x10 0xc0 0xf1
./bin/rikosd get brightness --json
./bin/rikosd timing --raw
./bin/rikosd probe --all --only-supported --save base.json
./bin/rikosd probe --all --diff base.json
./bin/rikosd watch --new-control
./bin/rikosd profile save night
./bin/rikosd profile apply night
./bin/rikosd gui --page firmware     # open experimental Firmware Lab directly
```

## Firmware Lab & Boot Animation Studio (`rikosd fw`) — EXPERIMENTAL

> **Experimental firmware tooling:** writing flash can damage or brick the
> monitor. Keep an off-device copy of a verified 512 KiB backup and use these
> commands at your own risk. Every `rikosd fw` command prints an experimental
> warning to stderr. Never commit firmware dumps, derived `sectors/`, or
> decoded OEM PNGs.

The `fw` commands wrap the guarded scripts in [`tools/firmware/`](../tools/firmware/README.md).
They are read-only or dry-run by default and never commit firmware dumps,
derived `sectors/` directories, or decoded OEM PNGs. Backups and CLI build
outputs live outside git in `~/rikosd-dumps/`.

```bash
./bin/rikosd --mock fw status        # simulate ISP probe without hardware
./bin/rikosd fw status               # live read-only probe: JEDEC/SR1/WP# 0xFE1D
./bin/rikosd fw inspect              # auto-detect ~/rikosd-dumps/riitek-rtk1920-dump1.bin
./bin/rikosd fw inspect path/to/backup.bin --json
./bin/rikosd fw manifest             # list verified delta patch features
./bin/rikosd --mock fw manifest --json
```

Build and preview a Bank 5 boot animation (requires Pillow):

```bash
./bin/rikosd fw bootanim --style glider --theme linear --gif /tmp/preview.gif
./bin/rikosd fw bootanim --style terminal --theme matrix \
    --title "RikHack 15.6\"" --badge1 ">HACK" --badge2 "RTK::0x1920" \
    --status "hack the planet" --hold-ms 1700 \
    --out-dir ~/rikosd-dumps/my-bootanim
./bin/rikosd fw bootanim --style custom_gif --import ~/my.gif --theme linear
```

Without `--write`, `fw bootanim` validates the generated `sectors/` directory
and prints the dry-run summary; it does not touch the flash (and exits cleanly
after building/GIF export if no backup is present). To flash:

```bash
./bin/rikosd --mock fw bootanim --style pulse --theme cyberpunk --out-dir /tmp/out
./bin/rikosd fw bootanim --style glider --theme linear --backup ~/rikosd-dumps/riitek-rtk1920-dump1.bin --write
```

Customize the no-signal screen background color and give only the No-Signal /
Power-Saving popups their own dedicated black-background / white-text palette
(Palette 0 at `0x54060`, leaving normal menus on Palette 1):

```bash
./bin/rikosd fw nosignal --screen '#000000' --osd-bg '#000000' --osd-fg '#FFFFFF'
./bin/rikosd fw nosignal --screen '#0D1117' --osd-bg '#000000' --osd-fg '#FFFFFF' --write
./bin/rikosd fw nosignal --screen '#0000FF' --no-osd-override --write   # back to stock blue
```

`--write` requires a verified 512 KiB backup, reads live `ORIG` sectors before
flashing (so differences from the backup are captured for rollback),
writes `0x0F000` + `0x5B000`–`0x5F000` (plus `0x54000` unless
`--no-palette-sync`), and enforces JEDEC `85 60 13`, `WP#` GPIO `0xFE1D`,
20 ms NVIDIA RM yield, per-bus lock, read-back verification, rollback on
failure, `SR1`/`WP#` restore, and `0xEE <- 0x02` soft-reset exit.

Boot animation styles: `glider`, `terminal`, `pulse`, `custom_gif`.
Themes: `linear`, `matrix`, `cyberpunk`, `amber`, `mono`.
Relevant flags: `--title`, `--badge1`, `--badge2`, `--status`, `--hold-ms`,
`--import PATH` (for `custom_gif`), `--no-palette-sync`, `--gif PATH`,
`--backup PATH`, `--out-dir PATH`, `--write`.

The GUI exposes the same experimental workflow in its **Firmware** tab
(`./bin/rikosd gui --page firmware`, see [GUI guide](gui.md#pages)).

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | DDC/CI or transport failure (no display, unsupported feature) |
| `2` | Usage or argument error (bad feature name, value out of range, bad label) |
| `3` | Refused by a safety rule (use `--force` to override where allowed) |

## Safety rules

Writes are blocked with exit code `3` unless `--force` is passed for:

- **Input source** (`0x60`) — switching can blank the display; the stock
  firmware also advertises nonexistent VGA/DVI/DP/HDMI-2 sources.
- **Power mode** (`0xD6`) — can blank or sleep the display.
- **OSD / button control** (`0xCA`) — monitor's built-in OSD/button events;
  stock Realtek default `0x0001` (host power control unsupported).
- **Factory reset commands** (`0x04`, `0x05`, `0x06`, `0x08`) — declared
  momentary reset commands.
- **Color temperature request** (`0x0C`) — treated as read-only.
- **Unknown / undeclared raw VCP codes** — e.g. `set 0x6d 5 --force`.

Even with `--force`, a failing Get VCP read aborts before anything is written.
Safe write paths are verified by reading the value back after the monitor's
~220 ms busy window (retries included); `--no-verify` skips the read-back.
`--force` also allows raw numeric values outside a menu feature's known
choices, such as `set color_preset 0x03 --force`.

Controls verified on the Riitek monitor, and known broken codes, are listed
in [Hardware notes](hardware.md#verified-controls-on-this-monitor).

## Capabilities cache

Reading the capabilities string on this stock firmware takes ~2 s (10-byte
fragments). RikOSD caches the parsed string for 7 days in
`$XDG_RUNTIME_DIR/rikosd/caps-bus-N.json`. `rikosd caps` and
`rikosd info --refresh-caps` always read live.
