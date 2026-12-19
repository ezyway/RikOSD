"""Configuration, paths and runtime helpers for RikOSD."""

from __future__ import annotations

import copy
import json
import os
import re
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
    "profiles": {},
}

_VALID_POSITIONS = {
    "bottom-center",
    "bottom-right",
    "bottom-left",
    "top-center",
    "top-left",
    "top-right",
    "center",
}

_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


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


def bus_lock_path(bus: int) -> Path:
    return runtime_dir() / f"i2c-bus-{bus}.lock"


def profiles_path(cfg_file: str | os.PathLike | None = None) -> Path:
    base = Path(cfg_file).expanduser() if cfg_file else config_path()
    return base.with_name("profiles.json")


def validate_profile_name(name: str) -> str:
    raw = str(name).strip()
    if not _PROFILE_NAME_RE.match(raw):
        raise ConfigError(
            f"Invalid profile name {name!r}; use 1-40 chars of letters, digits, '.', '_' or '-'"
        )
    return raw


def _sanitize_profile_values(name: str, values: Any, *, strict: bool = False) -> dict[str, Any] | None:
    if not isinstance(values, dict):
        if strict:
            raise ConfigError(f"Profile {name!r} must be a table/object")
        print(f"rikosd: warning: ignoring invalid profile {name!r}: expected table", file=sys.stderr)
        return None
    clean: dict[str, Any] = {}
    for key, val in values.items():
        if not isinstance(key, str) or isinstance(val, bool) or not isinstance(val, (int, str)):
            if strict:
                raise ConfigError(f"Profile {name!r} entry {key!r} must be an integer or string")
            print(
                f"rikosd: warning: ignoring invalid entry {key!r} in profile {name!r}",
                file=sys.stderr,
            )
            continue
        clean[key] = val
    return clean


def load_saved_profiles(path: str | os.PathLike | None = None) -> dict[str, dict[str, Any]]:
    """Load user-saved scene profiles from profiles.json."""
    file_path = Path(path).expanduser() if path else profiles_path()
    if not file_path.exists():
        return {}
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"rikosd: warning: ignoring invalid profiles file {file_path}: {exc}", file=sys.stderr)
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, values in raw.items():
        if not isinstance(name, str) or not _PROFILE_NAME_RE.match(name):
            continue
        clean = _sanitize_profile_values(name, values, strict=False)
        if clean:
            out[name] = clean
    return out


def _write_saved_profiles(file_path: Path, data: dict[str, dict[str, Any]]) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, file_path)


def save_profile(
    name: str,
    values: dict[str, Any],
    path: str | os.PathLike | None = None,
) -> Path:
    valid_name = validate_profile_name(name)
    clean = _sanitize_profile_values(valid_name, values, strict=True) or {}
    if not clean:
        raise ConfigError(f"Profile {valid_name!r} has no values to save")
    file_path = Path(path).expanduser() if path else profiles_path()
    existing = load_saved_profiles(file_path)
    existing[valid_name] = clean
    _write_saved_profiles(file_path, existing)
    return file_path


def delete_profile(name: str, path: str | os.PathLike | None = None) -> bool:
    valid_name = validate_profile_name(name)
    file_path = Path(path).expanduser() if path else profiles_path()
    existing = load_saved_profiles(file_path)
    if valid_name not in existing:
        return False
    del existing[valid_name]
    _write_saved_profiles(file_path, existing)
    return True


def all_profiles(
    cfg: dict[str, Any] | None = None,
    *,
    cfg_file: str | os.PathLike | None = None,
) -> dict[str, tuple[str, dict[str, Any]]]:
    """Return {name: (source, values)} merging config.toml and profiles.json.

    Saved profiles in profiles.json override config.toml entries of the same name.
    """
    merged: dict[str, tuple[str, dict[str, Any]]] = {}
    cfg_profiles = (cfg or {}).get("profiles") or {}
    if isinstance(cfg_profiles, dict):
        for name, values in sorted(cfg_profiles.items()):
            clean = _sanitize_profile_values(str(name), values, strict=False)
            if clean:
                merged[str(name)] = ("config.toml", clean)
    saved_path = profiles_path(cfg_file)
    for name, values in sorted(load_saved_profiles(saved_path).items()):
        merged[name] = ("profiles.json", values)
    return merged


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
        if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
            if strict:
                raise ConfigError(f"osd.{key} must be an integer in {lo}..{hi}")
            osd[key] = DEFAULTS["osd"][key]
    if not isinstance(osd.get("accent"), str):
        osd["accent"] = DEFAULTS["osd"]["accent"]
    raw_profiles = cfg.get("profiles", {})
    clean_profiles: dict[str, dict[str, Any]] = {}
    if not isinstance(raw_profiles, dict):
        if strict:
            raise ConfigError("profiles must be a table of named profile tables")
        print("rikosd: warning: ignoring invalid [profiles] section", file=sys.stderr)
    else:
        for name, values in raw_profiles.items():
            if not isinstance(name, str) or not _PROFILE_NAME_RE.match(name):
                if strict:
                    raise ConfigError(f"Invalid profile name {name!r}")
                print(f"rikosd: warning: ignoring invalid profile name {name!r}", file=sys.stderr)
                continue
            clean = _sanitize_profile_values(name, values, strict=strict)
            if clean:
                clean_profiles[name] = clean
    cfg["profiles"] = clean_profiles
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
