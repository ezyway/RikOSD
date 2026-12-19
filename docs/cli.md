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
| `set FEATURE VALUE [--force] [--no-verify] [--osd]` | Write one VCP feature, verify by reading back |
| `adjust FEATURE DELTA [--force] [--no-verify] [--osd]` | Relative change for continuous controls, clamped to range |
| `controls` | List known features, value labels and safety status |
| `caps` | Read and parse the MCCS capabilities string (always live) |
| `probe [CODES ...]` | Raw read-only probe of VCP codes (default: every known code) |
| `watch [--interval S] [--count N] [--codes ...]` | Poll controls and print changes (one JSON line per event with `--json`) |
| `save` | Send the "save current settings" VCP command |
| `buses` | List I2C adapters and accessibility |
| `osd ...` | Control the OSD overlay daemon (`serve`, `ping`, `show`, `notify`, `demo`, `hide`, `reload`, `quit`) |
| `gui` | Launch the GTK4/libadwaita controller app |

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
./bin/rikosd set brightness 80 --osd   # also pops the custom OSD card
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | DDC/CI or transport failure (no display, unsupported feature, OSD failure) |
| `2` | Usage or argument error (bad feature name, value out of range, bad label) |
| `3` | Refused by a safety rule (use `--force` to override where allowed) |

## Safety rules

Writes are blocked with exit code `3` unless `--force` is passed for:

- **Input source** (`0x60`) — switching can blank the display; the stock
  firmware also advertises nonexistent VGA/DVI/DP/HDMI-2 sources.
- **Power mode** (`0xD6`) — can blank or sleep the display.
- **OSD / button control** (`0xCA`) — stock Realtek default `0x0001`
  (host power control unsupported).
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
