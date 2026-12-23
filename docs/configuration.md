# Configuration

RikOSD reads an optional TOML config file from `~/.config/rikosd/config.toml`
(override with `--config PATH` or `$RIKOSD_CONFIG`). All keys are optional;
missing keys use defaults.

## Example

```toml
[device]
# bus = 9                  # I2C bus number; default auto-detect

[profiles.night]
brightness = 30
color_preset = "5000 K"
volume = 10
```

## Validation

- `[device] bus`: integer bus number, or omit for auto-detection. A numeric
  string is converted; anything else becomes `None`.
- `[profiles.<name>]`: optional named scene profiles mapping control keys to
  integers or strings (for example `color_preset = "5000 K"`). Profiles saved
  via `rikosd profile save` live in `profiles.json` next to `config.toml` and
  override entries of the same name.

Invalid values print a warning and fall back to defaults (`load_config(...,
strict=True)` raises `ConfigError` internally).

## Environment variables

| Variable | Effect |
|---|---|
| `RIKOSD_BUS` | Default I2C bus number (`--bus` wins) |
| `RIKOSD_MOCK` | `1/true/yes/on` enables the mock monitor |
| `RIKOSD_DEBUG` | `1/true/yes` logs raw DDC/CI frames to stderr |
| `RIKOSD_CONFIG` | Config file path |
| `RIKOSD_GUI_PAGE` | Initial GUI page (`controls`, `color`, `info`, `explore`, `firmware`) |
| `RIKOSD_GUI_X11` | Force the GUI onto X11 (`GDK_BACKEND=x11`) |
| `XDG_RUNTIME_DIR` | Runtime lock and capabilities cache location (`rikosd/` inside) |

Precedence for the I2C bus: `--bus` → `RIKOSD_BUS` → `[device] bus` →
auto-detect.

## Runtime files

`$XDG_RUNTIME_DIR/rikosd/` (falling back to `$TMPDIR/rikosd-$UID/`) holds:

- `i2c-bus-N.lock` — per-bus advisory lock serializing concurrent DDC/CI access across CLI/GUI processes,
- `caps-bus-N.json` — 7-day capabilities cache per bus (see
  [CLI reference](cli.md#capabilities-cache)).
