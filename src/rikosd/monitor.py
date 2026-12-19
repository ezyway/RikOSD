"""High-level monitor API: readings, guarded writes, snapshots, identity info."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

import json
import os

from .config import env_mock, load_config, resolve_bus, runtime_dir
from .device import DdcDevice, Timing
from .display import bus_info, detect_bus, find_edid_for_mode
from .edid import EdidInfo
from .errors import (
    DdcError,
    SafetyError,
    UnsupportedFeatureError,
)
from .features import (
    FEATURES,
    FEATURES_BY_CODE,
    FeatureSpec,
    Capabilities,
    adhoc_spec,
    describe_value,
    parse_feature_token,
    parse_value,
    parse_value_for_set,
    safety_reason,
    spec_for,
    value_fraction,
)
from .mock import MockTransport
from .protocol import VcpResponse
from .transport import I2CTransport

# Ordered list of controls shown by `status`, the OSD daemon client and the GUI.
CONTROL_KEYS: tuple[str, ...] = (
    "brightness",
    "contrast",
    "sharpness",
    "volume",
    "color_preset",
    "color_temp",
    "red_gain",
    "green_gain",
    "blue_gain",
    "red_black",
    "green_black",
    "blue_black",
    "input_source",
    "language",
    "power_mode",
)

# Controls that make sense to show in the custom OSD overlay.
OSD_KEYS: tuple[str, ...] = (
    "brightness",
    "contrast",
    "sharpness",
    "volume",
    "color_preset",
)

# Read-only identity/firmware facts highlighted by `info`.
INFO_FACT_CODES: tuple[tuple[int, str], ...] = (
    (0xC8, "controller"),
    (0xC9, "firmware"),
    (0xDF, "vcp_version"),
    (0xB6, "panel_type"),
    (0xB2, "subpixel_layout"),
    (0xAC, "h_freq"),
    (0xAE, "v_freq"),
    (0x0B, "color_temp_increment"),
    (0x0C, "color_temp"),
    (0xCA, "osd_control"),
)


@dataclass
class Reading:
    """Result of reading a VCP feature (or of writing it and reading back)."""

    spec: FeatureSpec
    code: int
    supported: bool
    value: int = 0
    max_value: int = 0
    typecode: int = 0
    declared: bool = False
    raw: bytes = b""
    error: str | None = None

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def unit(self) -> str:
        return self.spec.unit

    @property
    def ok(self) -> bool:
        return self.supported and self.error is None

    def text(self, *, color_temp_increment: int = 100) -> str:
        if self.error and not self.supported:
            return f"error: {self.error}"
        if not self.supported:
            return "unsupported"
        return describe_value(
            self.spec,
            self.value,
            self.max_value,
            color_temp_increment=color_temp_increment,
        )

    def fraction(self) -> float | None:
        return value_fraction(self.spec, self.value, self.max_value)

    def to_dict(self, *, color_temp_increment: int = 100) -> dict[str, Any]:
        return {
            "code": f"0x{self.code:02X}",
            "key": self.spec.key,
            "name": self.spec.name,
            "group": self.spec.group,
            "kind": self.spec.kind,
            "unit": self.spec.unit,
            "supported": self.supported,
            "declared": self.declared,
            "value": self.value,
            "max": self.max_value,
            "typecode": self.typecode,
            "text": self.text(color_temp_increment=color_temp_increment),
            "raw": self.raw.hex(" "),
            "error": self.error,
        }


@dataclass
class ProbeResult:
    code: int
    name: str
    ok: bool
    supported: bool = False
    value: int = 0
    max_value: int = 0
    typecode: int = 0
    raw: bytes = b""
    error: str | None = None
    elapsed_ms: float = 0.0
    declared: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": f"0x{self.code:02X}",
            "name": self.name,
            "ok": self.ok,
            "supported": self.supported,
            "value": self.value,
            "max": self.max_value,
            "raw": self.raw.hex(" "),
            "error": self.error,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "declared": self.declared,
        }


class Monitor:
    """A DDC/CI monitor. Thread-safe: all device access is serialized."""

    def __init__(self, device: DdcDevice, *, mock: bool = False, bus: int | None = None):
        self.device = device
        self.mock = mock
        self.bus = bus
        self._caps = Capabilities.empty()
        self._caps_loaded = False
        self._lock = threading.RLock()
        self._color_temp_increment = 100

    # -- construction ------------------------------------------------------
    @classmethod
    def open(
        cls,
        *,
        bus: int | None = None,
        mock: bool = False,
        timing: Timing | None = None,
        debug: bool | None = None,
        config: dict[str, Any] | None = None,
    ) -> "Monitor":
        if env_mock(mock):
            transport = MockTransport()
            device = DdcDevice(
                transport,
                timing=timing or Timing.instant(),
                debug=debug,
            )
            return cls(device, mock=True)

        cfg = config if config is not None else load_config()
        resolved = resolve_bus(bus, cfg)
        if resolved is None:
            resolved = detect_bus(None).bus
        transport = I2CTransport(resolved)
        try:
            device = DdcDevice(
                transport,
                bus=resolved,
                timing=timing or Timing(),
                debug=debug,
            )
        except Exception:
            transport.close()
            raise
        return cls(device, mock=False, bus=resolved)

    def close(self) -> None:
        self.device.close()

    def __enter__(self) -> "Monitor":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- description -------------------------------------------------------
    def connection_label(self) -> str:
        if self.mock:
            return "mock device (RTK 0x1920, /dev/i2c-9 emulated)"
        info = bus_info(self.bus) if self.bus is not None else None
        base = f"/dev/i2c-{self.bus}" if self.bus is not None else "unknown bus"
        if info and info.adapter:
            return f"{base} ({info.adapter})"
        return base

    # -- capabilities ------------------------------------------------------
    def _caps_cache_path(self):
        key = "mock" if self.mock else f"bus-{self.bus if self.bus is not None else 'auto'}"
        return runtime_dir() / f"caps-{key}.json"

    def _load_caps_cache(self, *, max_age: float | None = 7 * 24 * 3600.0) -> Capabilities | None:
        if self.mock:
            return None
        path = self._caps_cache_path()
        try:
            raw = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        saved_at = raw.get("saved_at")
        if max_age is not None:
            if not isinstance(saved_at, (int, float)) or (time.time() - saved_at) > max_age:
                return None
        text = raw.get("raw")
        if not isinstance(text, str) or not text:
            return None
        caps = Capabilities.parse(text)
        return caps if caps.vcp else None

    def _save_caps_cache(self, caps: Capabilities) -> None:
        if self.mock or not caps.raw:
            return
        path = self._caps_cache_path()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"saved_at": time.time(), "raw": caps.raw}))
            os.replace(tmp, path)
        except OSError:
            pass

    def capabilities(self, refresh: bool = False) -> Capabilities:
        """Return the parsed capabilities string (cached on disk for 7 days).

        The stock Realtek firmware only returns 10 characters per capabilities
        fragment, so a full live read takes ~2 s. `refresh=True` (used by
        `rikosd caps` and `info --refresh-caps`) forces a live read.
        """
        with self._lock:
            if self._caps_loaded and not refresh:
                return self._caps
            if not refresh:
                cached = self._load_caps_cache()
                if cached is not None:
                    self._caps = cached
                    self._caps_loaded = True
                    return cached
            text = ""
            try:
                text = self.device.get_capabilities()
            except DdcError:
                text = ""
            caps = Capabilities.parse(text)
            if caps.vcp:
                self._save_caps_cache(caps)
            else:
                stale = self._load_caps_cache(max_age=None)
                if stale is not None:
                    caps = stale
            self._caps = caps
            self._caps_loaded = True
            return caps

    def spec(self, token: str | int) -> FeatureSpec:
        if isinstance(token, int):
            code = token
        else:
            code = parse_feature_token(token)
        known = FEATURES_BY_CODE.get(code)
        if known is not None:
            return known
        declared = False
        if self._caps_loaded:
            declared = self._caps.declared(code)
        return adhoc_spec(code, declared=declared)

    # -- reads -------------------------------------------------------------
    def _read_spec(self, spec: FeatureSpec, attempts: int | None = None) -> Reading:
        declared = self._caps.declared(spec.code) if self._caps_loaded else spec.declared
        try:
            resp = self.device.query_vcp(spec.code, attempts=attempts)
        except DdcError as exc:
            return Reading(
                spec=spec,
                code=spec.code,
                supported=False,
                declared=declared,
                error=str(exc),
            )
        return self._reading_from_response(spec, resp, declared)

    def _reading_from_response(
        self, spec: FeatureSpec, resp: VcpResponse, declared: bool
    ) -> Reading:
        return Reading(
            spec=spec,
            code=spec.code,
            supported=resp.supported,
            value=resp.current_value if resp.supported else 0,
            max_value=resp.max_value if resp.supported else 0,
            typecode=resp.typecode if resp.supported else 0,
            declared=declared,
            raw=resp.raw,
            error=None,
        )

    def read(self, token: str | int) -> Reading:
        """Read a feature; never raises for unsupported/broken codes."""
        with self._lock:
            self.capabilities()
            spec = self.spec(token)
            reading = self._read_spec(spec)
            self._absorb_increment(reading)
            return reading

    def read_many(self, tokens: Iterable[str | int]) -> list[Reading]:
        with self._lock:
            self.capabilities()
            out = []
            for token in tokens:
                spec = self.spec(token)
                reading = self._read_spec(spec)
                self._absorb_increment(reading)
                out.append(reading)
            return out

    def _absorb_increment(self, reading: Reading) -> None:
        if reading.code == 0x0B and reading.ok and reading.value > 0:
            self._color_temp_increment = reading.value

    @property
    def color_temp_increment(self) -> int:
        return self._color_temp_increment

    def color_temp_kelvin(self, value: int) -> int:
        return 3000 + value * self._color_temp_increment

    # -- writes ------------------------------------------------------------
    def _require_writable(self, spec: FeatureSpec, force: bool) -> None:
        reason = safety_reason(spec)
        if reason and not force:
            label = spec.name
            if f"0x{spec.code:02X}" not in label:
                label = f"{label} (VCP 0x{spec.code:02X})"
            raise SafetyError(
                f"refusing to write {label}: {reason.rstrip('.')}. "
                "Pass --force (CLI) or confirm explicitly to override."
            )

    def _validate_value(
        self,
        spec: FeatureSpec,
        value: int,
        reading: Reading,
        caps: Capabilities,
        force: bool,
    ) -> None:
        if spec.is_menu:
            sub = caps.subvalues(spec.code)
            allowed = list(sub) if sub else ([v for v, _ in spec.values] if spec.values else [])
            if allowed and value not in allowed:
                labels = ", ".join(
                    f"{spec.label(v) if spec.values else hex(v)} (0x{v:02X})"
                    for v in allowed
                )
                if not force:
                    raise ValueError(
                        f"invalid value 0x{value:02X} for {spec.name}; allowed: {labels}"
                    )
            return
        # Continuous/other numeric controls: respect the reported maximum.
        if reading.max_value and value > reading.max_value and not force:
            raise ValueError(
                f"value {value} exceeds maximum {reading.max_value} for {spec.name} "
                "(pass --force to try anyway)"
            )

    def _apply(
        self,
        spec: FeatureSpec,
        value: int,
        *,
        force: bool,
        verify: bool,
        current: Reading | None = None,
        caps: Capabilities | None = None,
    ) -> Reading:
        caps = caps or self.capabilities()
        reading = current or self._read_spec(spec)
        declared = caps.declared(spec.code)
        if reading.error and not reading.supported:
            raise DdcError(f"cannot read {spec.name} before writing: {reading.error}")
        # With --force, allow writing a code that Get VCP reports unsupported:
        # some firmware accepts writes for controls it refuses to read back.
        if not reading.supported and not force:
            raise UnsupportedFeatureError(spec.code)
        if value < 0 or value > 0xFFFF:
            raise ValueError("value must be in 0..65535")
        self._validate_value(spec, value, reading, caps, force)

        resp = self.device.set_vcp(spec.code, value, verify=verify)
        if resp is not None:
            return self._reading_from_response(spec, resp, declared)
        # Not verified (or verify disabled): read back for the caller.
        after = self._read_spec(spec)
        self._absorb_increment(after)
        return after

    def set(
        self,
        token: str | int,
        value: str | int,
        *,
        force: bool = False,
        verify: bool = True,
    ) -> Reading:
        """Write a feature value (guarded for dangerous/unknown controls)."""
        with self._lock:
            self.capabilities()
            spec = self.spec(token)
            self._require_writable(spec, force)
            if isinstance(value, str):
                try:
                    parsed = parse_value_for_set(value, spec)
                except ValueError:
                    if not force:
                        raise
                    # --force also allows raw numeric values outside a menu's
                    # known choices (e.g. `set color_preset 0x03 --force`).
                    parsed = parse_value(value, None)
            else:
                parsed = int(value)
            if not 0 <= parsed <= 0xFFFF:
                raise ValueError("value must be in 0..65535")
            return self._apply(spec, parsed, force=force, verify=verify)

    def adjust(
        self,
        token: str | int,
        delta: int,
        *,
        force: bool = False,
        verify: bool = True,
    ) -> Reading:
        """Adjust a continuous control by delta, clamped to [0, max]."""
        with self._lock:
            self.capabilities()
            spec = self.spec(token)
            self._require_writable(spec, force)
            if not spec.is_continuous:
                raise ValueError(f"{spec.name} is not a continuous control")
            current = self._read_spec(spec)
            self._absorb_increment(current)
            if current.error and not current.supported:
                raise DdcError(f"cannot read {spec.name}: {current.error}")
            if not current.supported:
                raise UnsupportedFeatureError(spec.code)
            target = current.value + int(delta)
            target = max(0, min(current.max_value or 0xFFFF, target))
            if target == current.value:
                return current
            return self._apply(
                spec, target, force=force, verify=verify, current=current
            )

    def save_settings(self) -> None:
        with self._lock:
            self.device.save_settings()

    # -- probing -----------------------------------------------------------
    def probe(self, token: str | int, *, attempts: int = 2) -> ProbeResult:
        with self._lock:
            self.capabilities()
            code = parse_feature_token(token) if isinstance(token, str) else int(token)
            spec = FEATURES_BY_CODE.get(code) or adhoc_spec(
                code, declared=self._caps.declared(code)
            )
            start = time.monotonic()
            try:
                resp = self.device.query_vcp(spec.code, attempts=attempts)
            except DdcError as exc:
                return ProbeResult(
                    code=spec.code,
                    name=spec.name,
                    ok=False,
                    error=str(exc),
                    elapsed_ms=(time.monotonic() - start) * 1000.0,
                    declared=self._caps.declared(spec.code),
                )
            elapsed = (time.monotonic() - start) * 1000.0
            return ProbeResult(
                code=spec.code,
                name=spec.name,
                ok=True,
                supported=resp.supported,
                value=resp.current_value if resp.supported else 0,
                max_value=resp.max_value if resp.supported else 0,
                typecode=resp.typecode if resp.supported else 0,
                raw=resp.raw,
                elapsed_ms=elapsed,
                declared=self._caps.declared(spec.code),
            )

    # -- aggregate views ---------------------------------------------------
    def status(self, tokens: Iterable[str | int] | None = None) -> list[Reading]:
        keys = tuple(tokens) if tokens is not None else CONTROL_KEYS
        return self.read_many(keys)

    def snapshot(self, tokens: Iterable[str | int] | None = None) -> dict[int, Reading]:
        return {r.code: r for r in self.status(tokens)}

    def info(self, *, refresh_caps: bool = False) -> dict[str, Any]:
        with self._lock:
            caps = self.capabilities(refresh=refresh_caps)
            _path, edid = find_edid_for_mode(self.mock)
            facts: dict[str, Reading] = {}
            for code, key in INFO_FACT_CODES:
                spec = FEATURES_BY_CODE.get(code) or adhoc_spec(code)
                reading = self._read_spec(spec)
                facts[key] = reading
                if reading.code == 0x0B:
                    self._absorb_increment(reading)
            return {
                "connection": self.connection_label(),
                "bus": self.bus,
                "mock": self.mock,
                "edid": edid,
                "capabilities": caps,
                "facts": facts,
                "color_temp_increment": self._color_temp_increment,
            }
