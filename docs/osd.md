# Custom OSD

RikOSD's OSD is a transparent, always-on-top GTK3 card rendered on
X11/XWayland so it can be positioned on the portable monitor with absolute
coordinates. It is a daemon controlled over a Unix socket
(`$XDG_RUNTIME_DIR/rikosd/osd.sock`, mode `0600`, newline-delimited JSON).

## Commands

```bash
./bin/rikosd osd demo                       # cycle sample cards
./bin/rikosd osd show --title "Input" --text "HDMI-1"
./bin/rikosd --mock osd notify volume       # card for a feature's current value
./bin/rikosd adjust brightness -5 --osd     # write + pop OSD
./bin/rikosd osd menu                       # toggle interactive floating menu
./bin/rikosd osd ping | hide | reload | quit
./bin/rikosd osd serve                      # run daemon in the foreground
```

`show`/`notify`/`--osd` auto-start the daemon if it is not running (unless
`--no-autostart`). Only one daemon runs per runtime directory, enforced with
a lock file (`osd.sock.lock`). Daemon output is written to
`$XDG_RUNTIME_DIR/rikosd/osd.log`.

Cards fade in/out and auto-hide after `hide_after_ms` (default 1600 ms;
`--timeout` overrides per card). Progress bars are hidden for menu features
such as color preset.

`osd reload` re-reads the config in the running daemon and
repositions/re-renders the OSD. `osd quit` stops the daemon cleanly.

## Interactive OSD menu

`./bin/rikosd osd menu` (`--open` / `--close`, `--no-autostart`) toggles a
centered, interactive floating control panel on the target monitor with:

- brightness, contrast, sharpness, volume and color preset controls,
- keyboard navigation (`Up`/`Down` or `j`/`k` to select, `Left`/`Right` or
  `h`/`l` to adjust, `R` to refresh, `Esc`/`q` to close),
- large `−`/`+` buttons suitable for mouse or touchscreen input,
- quick-apply buttons for saved scene profiles (`config.toml` / `profiles.json`).

Passive notification cards (`show`/`notify`/`--osd`) remain non-focus-stealing;
only the explicit menu window takes focus while open. All DDC/CI work in the
menu runs on a background thread with 120 ms write coalescing.

## Configuration

OSD settings live in the `[osd]` section of the config file — see
[Configuration](configuration.md#example) for the full TOML example and
[Environment variables](configuration.md#environment-variables).

## Positioning

The daemon parses `xrandr --listmonitors`, prefers the monitor whose name or
output matches `[osd] monitor` (default `HDMI-1`), then falls back to any HDMI
monitor, then a non-primary monitor, then the last monitor — and clamps the
window position to that monitor's geometry.

## OSD socket protocol

Each connection sends one JSON object plus `\n` and receives one JSON object
reply:

```json
{"cmd": "show", "title": "Brightness", "text": "95%", "fraction": 0.95,
 "icon": "display-brightness-symbolic", "accent": "#5ac8fa", "timeout_ms": 1600}
```

Other commands: `{"cmd": "menu", "action": "toggle"}` (also `"open"` / `"close"`,
optional `"mock"` / `"bus"`), `{"cmd": "hide"}`, `{"cmd": "ping"}`,
`{"cmd": "reload"}`, `{"cmd": "quit"}`.
