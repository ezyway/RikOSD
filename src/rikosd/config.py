"""Configuration, paths and runtime helpers for RikOSD."""

from __future__ import annotations

import copy
import os
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any

from .errors import ConfigError

DEFAULTS: dict[str, Any] = {
    "device": {
        "bus": None,
    },
    "osd": {
        "monitor": "HDMI-1",
        "position": "bottom-center",
        "margin": 64,
        "hide_after_ms": 1600,
        "accent": "#5ac8fa",
        "width": 472,
    },
}

_VALID_POSITIONS = {
    "bottom-center",
    "bottom-right",
    "bottom-left",
    "top-center",
    "top-right",
    "center",
}


def repo_root() -> Path:
    # src/rikosd/config.py -> repo root
    return Path(__file__).resolve().parents[2]


def config_path() -> Path:
    env = os.environ.get("RIKOSD_CONFIG")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".config" / "rikosd" / "config.toml"


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        path = Path(base) / "rikosd"
    else:
        path = Path(tempfile.gettempdir()) / f"rikosd-{os.getuid()}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def socket_path() -> Path:
    return runtime_dir() / "osd.sock"


def daemon_log_path() -> Path:
    return runtime_dir() / "osd.log"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: str | os.PathLike | None = None, *, strict: bool = False) -> dict[str, Any]:
    """Load TOML config merged over DEFAULTS. Missing file -> defaults."""
    cfg_file = Path(path).expanduser() if path else config_path()
    if not cfg_file.exists():
        return copy.deepcopy(DEFAULTS)
    try:
        with open(cfg_file, "rb") as fh:
            user = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        if strict:
            raise ConfigError(f"Invalid config file {cfg_file}: {exc}") from exc
        print(f"rikosd: warning: ignoring invalid config {cfg_file}: {exc}", file=sys.stderr)
        return copy.deepcopy(DEFAULTS)
    if not isinstance(user, dict):
        if strict:
            raise ConfigError(f"Invalid config file {cfg_file}: root must be a table")
        return copy.deepcopy(DEFAULTS)
    cfg = _deep_merge(DEFAULTS, user)
    osd = cfg.get("osd", {})
    if osd.get("position") not in _VALID_POSITIONS:
        if strict:
            raise ConfigError(
                f"Invalid osd.position {osd.get('position')!r}; "
                f"expected one of {sorted(_VALID_POSITIONS)}"
            )
        print(
            f"rikosd: warning: invalid osd.position {osd.get('position')!r}, "
            "using 'bottom-center'",
            file=sys.stderr,
        )
        osd["position"] = "bottom-center"
    for key, lo, hi in (("hide_after_ms", 300, 30000), ("margin", 0, 1000), ("width", 320, 720)):
        val = osd.get(key)
        if not isinstance(val, int) or not (lo <= val <= hi):
            if strict:
                raise ConfigError(f"osd.{key} must be an integer in {lo}..{hi}")
            osd[key] = DEFAULTS["osd"][key]
    if not isinstance(osd.get("accent"), str):
        osd["accent"] = DEFAULTS["osd"]["accent"]
    bus = cfg.get("device", {}).get("bus")
    if bus is not None and not isinstance(bus, int):
        try:
            cfg["device"]["bus"] = int(bus)
        except (TypeError, ValueError):
            cfg["device"]["bus"] = None
    return cfg


def resolve_bus(cli_bus: int | None = None, cfg: dict[str, Any] | None = None) -> int | None:
    if cli_bus is not None:
        return cli_bus
    env = os.environ.get("RIKOSD_BUS")
    if env:
        try:
            return int(env)
        except ValueError:
            pass
    if cfg:
        bus = cfg.get("device", {}).get("bus")
        if bus is not None:
            return bus
    return None


def env_mock(cli_mock: bool = False) -> bool:
    if cli_mock:
        return True
    return os.environ.get("RIKOSD_MOCK", "").lower() in ("1", "true", "yes", "on")
