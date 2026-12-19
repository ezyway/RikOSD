"""VCP feature definitions, value labels, safety rules and capabilities parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# Feature specification
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeatureSpec:
    code: int
    key: str
    name: str
    group: str = "display"  # display | audio | color | device | info
    kind: str = "continuous"  # continuous | menu | readonly
    unit: str = ""
    values: tuple[tuple[int, str], ...] = ()
    writable: bool = True
    declared: bool = True  # observed in the stock capabilities string
    dangerous: bool = False
    danger_note: str = ""
    osd: bool = False
    icon: str = "emblem-system-symbolic"
    hidden: bool = False
    description: str = ""

    @property
    def is_menu(self) -> bool:
        return self.kind == "menu"

    @property
    def is_continuous(self) -> bool:
        return self.kind == "continuous"

    @property
    def allowed_values(self) -> tuple[int, ...]:
        return tuple(v for v, _ in self.values)

    def label(self, value: int) -> str:
        for v, name in self.values:
            if v == value:
                return name
        return f"0x{value:02X}"


# Values that could strand or confuse the display, or that we have not verified.
# Writing them is blocked unless the caller explicitly passes --force.
FEATURES: tuple[FeatureSpec, ...] = (
    # --- Primary controls -------------------------------------------------
    FeatureSpec(
        0x10, "brightness", "Brightness", "display", "continuous", "%",
        osd=True, icon="display-brightness-symbolic",
        description="Backlight brightness (verified writable)",
    ),
    FeatureSpec(
        0x12, "contrast", "Contrast", "display", "continuous", "%",
        osd=True, icon="video-display-symbolic",
        description="Display contrast",
    ),
    FeatureSpec(
        0x87, "sharpness", "Sharpness", "display", "continuous", "",
        osd=True, icon="applications-graphics-symbolic",
        description="Sharpness level",
    ),
    FeatureSpec(
        0x62, "volume", "Volume", "audio", "continuous", "%",
        declared=False, osd=True, icon="audio-volume-high-symbolic",
        description="Speaker volume (works, but not listed in capabilities)",
    ),
    FeatureSpec(
        0x14, "color_preset", "Color preset", "color", "menu",
        values=(
            (0x01, "sRGB"),
            (0x02, "Native"),
            (0x04, "5000 K"),
            (0x05, "6500 K"),
            (0x06, "7500 K"),
            (0x08, "9300 K"),
            (0x0B, "User 1"),
        ),
        osd=True, icon="preferences-color-symbolic",
        description="Picture color preset",
    ),
    FeatureSpec(
        0x0C, "color_temp", "Color temperature", "color", "readonly",
        declared=True, writable=False, icon="preferences-color-symbolic",
        description="Requested color temperature in Kelvin",
    ),
    FeatureSpec(
        0x16, "red_gain", "Red gain", "color", "continuous", "%",
        icon="preferences-color-symbolic", description="White balance red gain",
    ),
    FeatureSpec(
        0x18, "green_gain", "Green gain", "color", "continuous", "%",
        icon="preferences-color-symbolic", description="White balance green gain",
    ),
    FeatureSpec(
        0x1A, "blue_gain", "Blue gain", "color", "continuous", "%",
        icon="preferences-color-symbolic", description="White balance blue gain",
    ),
    FeatureSpec(
        0x6C, "red_black", "Red black level", "color", "continuous", "%",
        declared=False, icon="color-select-symbolic",
        description="Red black level (undeclared, works)",
    ),
    FeatureSpec(
        0x6E, "green_black", "Green black level", "color", "continuous", "%",
        declared=False, icon="color-select-symbolic",
        description="Green black level (undeclared, works)",
    ),
    FeatureSpec(
        0x70, "blue_black", "Blue black level", "color", "continuous", "%",
        declared=False, icon="color-select-symbolic",
        description="Blue black level (undeclared, works)",
    ),
    # --- Device / input ---------------------------------------------------
    FeatureSpec(
        0x60, "input_source", "Input source", "device", "menu",
        values=(
            (0x01, "VGA-1"),
            (0x03, "DVI-1"),
            (0x04, "DVI-2"),
            (0x0F, "DisplayPort-1"),
            (0x10, "DisplayPort-2"),
            (0x11, "HDMI-1"),
            (0x12, "HDMI-2"),
        ),
        dangerous=True,
        danger_note=(
            "Firmware advertises generic Realtek inputs (VGA/DVI/DP/HDMI-2) "
            "that may not exist on this monitor. Switching away from the active "
            "input can blank the display until reset."
        ),
        icon="video-display-symbolic",
        description="Active video input (HDMI-1 is the live mini-HDMI input)",
    ),
    FeatureSpec(
        0xCC, "language", "OSD language", "device", "menu",
        values=(
            (0x01, "Chinese (Traditional)"),
            (0x02, "English"),
            (0x03, "French"),
            (0x04, "German"),
            (0x06, "Japanese"),
            (0x0A, "Spanish"),
            (0x0D, "Chinese (Simplified)"),
        ),
        icon="preferences-desktop-locale-symbolic",
        description="Language of the monitor's built-in OSD",
    ),
    FeatureSpec(
        0xD6, "power_mode", "Power mode", "device", "menu",
        values=(
            (0x01, "DPM: On, DPMS: Off"),
            (0x02, "DPM: Off, DPMS: Standby"),
            (0x03, "DPM: Off, DPMS: Suspend"),
            (0x04, "DPM: Off, DPMS: Off"),
            (0x05, "Write-only: turn off display"),
        ),
        dangerous=True,
        danger_note="Changing power mode can blank or power down the display.",
        icon="system-shutdown-symbolic",
        hidden=False,
        description="Display power management state",
    ),
    FeatureSpec(
        0xCA, "osd_control", "OSD / button control", "device", "readonly",
        declared=True, writable=False, dangerous=True,
        danger_note=(
            "Controls the monitor's built-in OSD and physical button events; "
            "not verified on this firmware."
        ),
        icon="input-keyboard-symbolic",
        description="Built-in OSD and button event state",
    ),
    # --- Identity / read-only firmware facts (info page / raw probing) ----
    FeatureSpec(
        0x02, "new_control_value", "New control value", "info", "readonly",
        declared=True, writable=False, hidden=True,
        description="DDC/CI event flag polled while watching for events",
    ),
    FeatureSpec(
        0x04, "restore_factory_defaults", "Restore factory defaults", "info",
        "readonly", declared=True, writable=False, dangerous=True, hidden=True,
        danger_note="Momentary reset command; writing 1 restores all factory defaults.",
        description="Declared momentary factory reset (VCP 0x04)",
    ),
    FeatureSpec(
        0x05, "restore_brightness_contrast", "Restore brightness/contrast", "info",
        "readonly", declared=True, writable=False, dangerous=True, hidden=True,
        danger_note="Momentary reset command; writing 1 resets brightness and contrast.",
        description="Declared momentary brightness/contrast reset (VCP 0x05)",
    ),
    FeatureSpec(
        0x06, "restore_geometry", "Restore geometry defaults", "info",
        "readonly", declared=True, writable=False, dangerous=True, hidden=True,
        danger_note="Momentary reset command; writing 1 resets geometry settings.",
        description="Declared momentary geometry reset (VCP 0x06)",
    ),
    FeatureSpec(
        0x08, "restore_color_defaults", "Restore color defaults", "info",
        "readonly", declared=True, writable=False, dangerous=True, hidden=True,
        danger_note="Momentary reset command; writing 1 resets color settings.",
        description="Declared momentary color reset (VCP 0x08)",
    ),
    FeatureSpec(
        0x0B, "color_temp_increment", "Color temperature increment", "info",
        "readonly", declared=True, writable=False, hidden=True,
        description="Step size for VCP 0x0C, in Kelvin",
    ),
    FeatureSpec(
        0x1E, "auto_setup", "Auto setup", "info", "readonly",
        declared=False, writable=False, hidden=True, dangerous=True,
        description="Auto adjustment action (analog inputs only)",
    ),
    FeatureSpec(
        0x20, "h_position", "Horizontal position", "info", "readonly",
        declared=False, writable=False, hidden=True,
        description="Horizontal position / phase",
    ),
    FeatureSpec(
        0x30, "v_position", "Vertical position", "info", "readonly",
        declared=False, writable=False, hidden=True,
        description="Vertical position / phase",
    ),
    FeatureSpec(
        0x52, "active_control", "Active control", "info", "readonly",
        declared=True, writable=False, hidden=True, dangerous=True,
        description="Active control (firmware answers unreliably)",
    ),
    FeatureSpec(
        0xAC, "h_freq", "Horizontal frequency", "info", "readonly",
        declared=True, writable=False, hidden=True,
        description="Horizontal scan frequency as reported by firmware",
    ),
    FeatureSpec(
        0xAE, "v_freq", "Vertical frequency", "info", "readonly",
        declared=True, writable=False, hidden=True,
        description="Vertical refresh rate",
    ),
    FeatureSpec(
        0xB2, "subpixel_layout", "Sub-pixel layout", "info", "readonly",
        declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xB6, "display_technology", "Display technology", "info", "readonly",
        declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xC6, "application_enable_key", "Application enable key", "info",
        "readonly", declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xC8, "controller_type", "Display controller type", "info", "readonly",
        declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xC9, "firmware_level", "Firmware level", "info", "readonly",
        declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xDF, "vcp_version", "VCP version", "info", "readonly",
        declared=True, writable=False, hidden=True,
    ),
    FeatureSpec(
        0xF1, "manufacturer_specific", "Manufacturer specific", "info",
        "readonly", declared=False, writable=False, hidden=True,
    ),
)

FEATURES_BY_CODE: dict[int, FeatureSpec] = {f.code: f for f in FEATURES}
FEATURES_BY_KEY: dict[str, FeatureSpec] = {f.key: f for f in FEATURES}

# Extra lookup labels for menu-like identity values
_LABELS_EXTRA: dict[int, dict[int, str]] = {
    0xB2: {
        0x00: "Not defined",
        0x01: "RGB vertical stripe",
        0x02: "RGB horizontal stripe",
        0x03: "BGR vertical stripe",
        0x04: "BGR horizontal stripe",
        0x05: "Quad pixel, red top left",
        0x06: "Quad pixel, red bottom left",
        0x07: "Delta (triad)",
        0x08: "Mosaic",
    },
    0xB6: {
        0x01: "CRT (shadow mask)",
        0x02: "CRT (aperture grill)",
        0x03: "LCD (active matrix)",
        0x04: "LCoS",
        0x05: "Plasma",
        0x06: "OLED",
        0x07: "EL",
        0x08: "MEM",
    },
}

_ALIASES: dict[str, int] = {}


def _register_aliases() -> None:
    explicit = {
        "bri": 0x10,
        "con": 0x12,
        "vol": 0x62,
        "audio": 0x62,
        "sharp": 0x87,
        "preset": 0x14,
        "color": 0x14,
        "colour": 0x14,
        "colour_preset": 0x14,
        "colortemp": 0x0C,
        "temp": 0x0C,
        "rgain": 0x16,
        "ggain": 0x18,
        "bgain": 0x1A,
        "r_black": 0x6C,
        "g_black": 0x6E,
        "b_black": 0x70,
        "source": 0x60,
        "input": 0x60,
        "lang": 0xCC,
        "power": 0xD6,
        "osd_button": 0xCA,
        "osd_button_control": 0xCA,
        "firmware": 0xC9,
        "vcp": 0xDF,
        "controller": 0xC8,
        "mfg_specific": 0xF1,
        "new_control": 0x02,
        "reset_factory": 0x04,
        "reset_brightness_contrast": 0x05,
        "reset_geometry": 0x06,
        "reset_color": 0x08,
        "colortemp_increment": 0x0B,
        "autosetup": 0x1E,
        "hpos": 0x20,
        "vpos": 0x30,
        "hfreq": 0xAC,
        "vfreq": 0xAE,
        "subpixel": 0xB2,
        "panel_type": 0xB6,
        "enable_key": 0xC6,
    }
    for spec in FEATURES:
        _ALIASES[spec.key.lower()] = spec.code
    for key, code in explicit.items():
        _ALIASES[key] = code


_register_aliases()


def parse_feature_token(token: str) -> int:
    """Resolve a feature name/alias or hex VCP code (e.g. 'brightness', '0xF1', 'F1')."""
    if token is None:
        raise ValueError("missing feature name or VCP code")
    raw = str(token).strip()
    if not raw:
        raise ValueError("empty feature name or VCP code")
    norm = raw.lower().replace("-", "_").replace(" ", "_")
    if norm in _ALIASES:
        return _ALIASES[norm]
    hex_part = norm[2:] if norm.startswith("0x") else norm
    if 1 <= len(hex_part) <= 2:
        try:
            return int(hex_part, 16)
        except ValueError:
            pass
    raise ValueError(
        f"unknown feature {token!r}; use a name like 'brightness' or a hex VCP code like 0x10"
    )


def spec_for(token_or_code: str | int) -> FeatureSpec | None:
    if isinstance(token_or_code, int):
        return FEATURES_BY_CODE.get(token_or_code)
    try:
        code = parse_feature_token(token_or_code)
    except ValueError:
        return None
    return FEATURES_BY_CODE.get(code)


def adhoc_spec(code: int, *, declared: bool = False) -> FeatureSpec:
    """FeatureSpec for an arbitrary/unknown VCP code."""
    known = FEATURES_BY_CODE.get(code)
    if known is not None:
        return known
    return FeatureSpec(
        code=code,
        key=f"vcp_{code:02x}",
        name=f"VCP 0x{code:02X}",
        group="info",
        kind="readonly",
        writable=False,
        declared=declared,
        hidden=True,
        description="Undeclared/raw VCP code",
    )


# ---------------------------------------------------------------------------
# Value parsing / formatting
# ---------------------------------------------------------------------------


def _norm_label(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def parse_value(text: str | int, spec: FeatureSpec | None = None) -> int:
    """Parse a user-supplied value for a feature (or raw VCP value)."""
    if isinstance(text, int):
        value = text
    else:
        raw = str(text).strip()
        if not raw:
            raise ValueError("empty value")
        if spec is not None and spec.kind == "menu" and spec.values:
            wanted = _norm_label(raw)
            for code, label in spec.values:
                if _norm_label(label) == wanted or _norm_label(f"0x{code:02x}") == wanted:
                    return code
            try:
                value = int(raw, 0)
            except ValueError:
                choices = ", ".join(f"{label!r}" for _, label in spec.values)
                raise ValueError(f"invalid value {text!r} for {spec.name}; choices: {choices}")
            if value in spec.allowed_values:
                return value
            choices = ", ".join(label for _, label in spec.values)
            raise ValueError(f"invalid value {text!r} for {spec.name}; choices: {choices}")
        raw_num = raw
        if raw_num.endswith("%"):
            raw_num = raw_num[:-1].strip()
        if spec is not None and spec.unit and spec.unit != "%":
            unit = spec.unit.lower()
            suffix = " " + unit if raw_num.lower().endswith(unit) else unit
            if raw_num.lower().endswith(unit):
                raw_num = raw_num[: -len(unit)].strip()
        try:
            value = int(raw_num, 0)
        except ValueError:
            raise ValueError(f"invalid numeric value {text!r}")
    if not 0 <= value <= 0xFFFF:
        raise ValueError("value must be in 0..65535")
    return value


def parse_value_for_set(text: str | int, spec: FeatureSpec | None) -> int:
    """Parse a set value; for continuous controls, allow '75%' and similar."""
    if isinstance(text, str):
        s = text.strip()
        if spec is not None and spec.kind == "continuous" and s.lower().endswith("%"):
            s = s[:-1].strip()
            return parse_value(s, None)
        if spec is not None and spec.kind == "continuous" and spec.unit and s.lower().endswith(spec.unit.lower()):
            s = s[: -len(spec.unit)].strip()
            return parse_value(s, None)
    return parse_value(text, spec)


def describe_value(
    spec: FeatureSpec,
    value: int,
    max_value: int = 0,
    *,
    color_temp_increment: int = 100,
) -> str:
    """Human-readable text for a VCP current value."""
    code = spec.code
    if spec.kind == "menu" and spec.values:
        return spec.label(value)

    if code == 0x02:  # new control value
        return {
            0x01: "No new control values",
            0x02: "New control value(s) present",
            0xFF: "No user controls are present",
        }.get(value, f"0x{value:02X}")
    if code == 0x0C:  # color temperature request
        inc = color_temp_increment or 100
        return f"{3000 + value * inc} K"
    if code == 0x0B:
        return f"{value} K"
    if code in (0xC9, 0xDF):  # firmware / VCP version (0xMMmm-ish)
        return f"{(value >> 8) & 0xFF}.{value & 0xFF}"
    if code == 0xAE:
        return f"{value / 100:.2f} Hz"
    if code == 0xAC:
        return f"{value} (reported)"
    if code in (0xC6, 0xF1):
        return f"0x{value:04X}"
    if code == 0xC8:
        mfg = value & 0xFF
        known = {0x09: "RealTek"}
        return f"{known.get(mfg, 'Unknown')} (0x{mfg:02X})"
    if code == 0xCA:
        sl = value & 0xFF
        sh = (value >> 8) & 0xFF
        sl_text = {
            0x00: "host OSD control unsupported",
            0x01: "OSD disabled, button events enabled",
            0x02: "OSD enabled, button events enabled",
            0x03: "OSD and button events disabled",
            0xFF: "unknown",
        }.get(sl, f"sl=0x{sl:02X}")
        sh_text = {
            0x00: "host power control unsupported",
            0x01: "power button disabled, events enabled",
            0x02: "power button enabled, events enabled",
            0x03: "power button disabled, events disabled",
            0xFF: "unknown",
        }.get(sh, f"sh=0x{sh:02X}")
        return f"{sl_text}; {sh_text}"
    if code in (0xB2, 0xB6):
        labels = _LABELS_EXTRA.get(code, {})
        return labels.get(value, f"0x{value:02X}")
    if code == 0x87:  # sharpness: show "2 / 4"
        if max_value:
            return f"{value} / {max_value}"
        return str(value)
    if spec.unit == "%":
        return f"{value}%"
    if spec.unit:
        return f"{value} {spec.unit}"
    return str(value)


def value_fraction(spec: FeatureSpec, value: int, max_value: int) -> float | None:
    """0..1 fraction for progress bars, or None for non-continuous features."""
    if spec.kind != "continuous" or max_value <= 0:
        return None
    return max(0.0, min(1.0, value / max_value))


def safety_reason(spec: FeatureSpec | None) -> str | None:
    """Return why writing this feature needs --force, or None if it is safe."""
    if spec is None:
        return "unknown VCP code"
    if spec.dangerous:
        return spec.danger_note or "control is marked dangerous"
    if spec.key.startswith("vcp_"):
        return "unknown VCP code (write not verified on this firmware)"
    if not spec.writable:
        return "control is read-only"
    return None


# ---------------------------------------------------------------------------
# Capabilities string parser
# ---------------------------------------------------------------------------


def _tokenize_sexpr(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_sexpr(tokens: list[str], pos: int = 0) -> tuple[Any, int]:
    """Parse one S-expression item starting at pos."""
    if pos >= len(tokens):
        return None, pos
    if tokens[pos] == "(":
        pos += 1
        items: list[Any] = []
        while pos < len(tokens) and tokens[pos] != ")":
            item, pos = _parse_sexpr(tokens, pos)
            items.append(item)
        if pos < len(tokens) and tokens[pos] == ")":
            pos += 1
        return items, pos
    if tokens[pos] == ")":
        return None, pos + 1
    return tokens[pos], pos + 1


def _to_int(token: Any, base: int = 16) -> int | None:
    if not isinstance(token, str):
        return None
    try:
        return int(token, base)
    except ValueError:
        return None


@dataclass
class Capabilities:
    raw: str = ""
    prot: str | None = None
    type: str | None = None
    model: str | None = None
    mccs_ver: str | None = None
    cmds: set[int] = field(default_factory=set)
    vcp: dict[int, list[int] | None] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)

    def declared(self, code: int) -> bool:
        return code in self.vcp

    def subvalues(self, code: int) -> list[int] | None:
        return self.vcp.get(code)

    @classmethod
    def empty(cls) -> "Capabilities":
        return cls()

    @classmethod
    def parse(cls, text: str) -> "Capabilities":
        raw = text.strip()
        caps = cls(raw=raw)
        if not raw:
            return caps
        try:
            tokens = _tokenize_sexpr(raw)
            tree, _ = _parse_sexpr(tokens, 0)
        except Exception:
            return caps
        if not isinstance(tree, list):
            return caps
        # Unwrap a single outer list if needed.
        if len(tree) == 1 and isinstance(tree[0], list):
            tree = tree[0]

        i = 0
        while i < len(tree):
            key = tree[i]
            value: Any = None
            if i + 1 < len(tree):
                value = tree[i + 1]
            if not isinstance(key, str):
                i += 1
                continue
            k = key.lower()
            if k == "cmds" and isinstance(value, list):
                for tok in value:
                    iv = _to_int(tok, 16)
                    if iv is not None:
                        caps.cmds.add(iv)
                i += 2
            elif k == "vcp" and isinstance(value, list):
                current: int | None = None
                for tok in value:
                    if isinstance(tok, list):
                        vals = []
                        for sub in tok:
                            iv = _to_int(sub, 16)
                            if iv is not None:
                                vals.append(iv)
                        if current is not None:
                            caps.vcp[current] = vals
                    else:
                        iv = _to_int(tok, 16)
                        if iv is not None:
                            current = iv
                            caps.vcp[iv] = None
                i += 2
            elif isinstance(value, list):
                if len(value) == 1 and isinstance(value[0], str):
                    v = value[0]
                    if k == "prot":
                        caps.prot = v
                    elif k == "type":
                        caps.type = v
                    elif k == "model":
                        caps.model = v
                    elif k == "mccs_ver":
                        caps.mccs_ver = v
                    else:
                        caps.extras[k] = v
                else:
                    caps.extras[k] = value
                i += 2
            elif isinstance(value, str):
                if k == "mccs_ver":
                    caps.mccs_ver = value
                else:
                    caps.extras[k] = value
                i += 2
            else:
                i += 1
        return caps


def parse_capabilities(text: str) -> Capabilities:
    return Capabilities.parse(text)
