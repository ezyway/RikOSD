"""Minimal EDID 1.x parser (identity, name, preferred timing, ranges)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

_HEADER = bytes([0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0x00])

_PNP_NAMES = {
    "RTK": "Realtek",
    "DEL": "Dell",
    "SAM": "Samsung",
    "LGD": "LG Display",
    "AUO": "AU Optronics",
    "BOE": "BOE",
    "IVO": "InfoVision",
    "CMN": "Chimei Innolux",
    "HKC": "HKC",
    "HVR": "HVR",
}


@dataclass
class DetailedTiming:
    pixel_clock_khz: int
    hactive: int
    hblank: int
    vactive: int
    vblank: int
    h_total: int
    v_total: int
    refresh_rate: float
    width_mm: int
    height_mm: int

    def label(self) -> str:
        return f"{self.hactive}x{self.vactive} @ {self.refresh_rate:.2f} Hz"


@dataclass
class EdidInfo:
    valid: bool = False
    manufacturer_id: str = ""
    manufacturer_name: str = ""
    product_code: int = 0
    serial_number: int = 0
    week: int = 0
    year: int = 0
    edid_version: str = ""
    product_name: str = ""
    serial_text: str = ""
    gamma: float | None = None
    width_mm: int | None = None
    height_mm: int | None = None
    preferred_timing: DetailedTiming | None = None
    min_vfreq: int | None = None
    max_vfreq: int | None = None
    min_hfreq_khz: int | None = None
    max_hfreq_khz: int | None = None
    max_pixel_clock_mhz: int | None = None
    extensions: int = 0
    source: str = ""

    @property
    def size_inches(self) -> float | None:
        if self.width_mm and self.height_mm:
            diag = (self.width_mm**2 + self.height_mm**2) ** 0.5
            return round(diag / 25.4, 1)
        return None

    def summary(self) -> str:
        parts = []
        if self.product_name:
            parts.append(self.product_name)
        parts.append(f"{self.manufacturer_id} 0x{self.product_code:04X}")
        if self.preferred_timing:
            parts.append(self.preferred_timing.label())
        if self.width_mm and self.height_mm:
            parts.append(f"{self.width_mm}x{self.height_mm} mm")
        return " - ".join(parts)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["size_inches"] = self.size_inches
        return data


def _decode_pnp_id(high: int, low: int) -> str:
    raw = (high << 8) | low
    letters = []
    for shift in (10, 5, 0):
        val = (raw >> shift) & 0x1F
        letters.append(chr(ord("A") + val - 1) if 1 <= val <= 26 else "?")
    return "".join(letters)


def _parse_dtd(b: bytes) -> DetailedTiming | None:
    pixel_clock_khz = (b[0] | (b[1] << 8)) * 10
    if pixel_clock_khz == 0:
        return None
    hactive = b[2] | ((b[4] & 0xF0) << 4)
    hblank = b[3] | ((b[4] & 0x0F) << 8)
    vactive = b[5] | ((b[7] & 0xF0) << 4)
    vblank = b[6] | ((b[7] & 0x0F) << 8)
    h_total = hactive + hblank
    v_total = vactive + vblank
    refresh = (
        pixel_clock_khz * 1000.0 / (h_total * v_total)
        if h_total and v_total
        else 0.0
    )
    width_mm = b[12] | ((b[14] & 0xF0) << 4)
    height_mm = b[13] | ((b[14] & 0x0F) << 8)
    return DetailedTiming(
        pixel_clock_khz=pixel_clock_khz,
        hactive=hactive,
        hblank=hblank,
        vactive=vactive,
        vblank=vblank,
        h_total=h_total,
        v_total=v_total,
        refresh_rate=refresh,
        width_mm=width_mm,
        height_mm=height_mm,
    )


def _parse_text_descriptor(b: bytes) -> str:
    raw = bytes(b[5:18])
    text = raw.split(b"\x0a", 1)[0]
    text = text.replace(b"\x00", b" ").decode("ascii", errors="replace").strip()
    return text


def parse_edid(data: bytes, source: str = "") -> EdidInfo:
    info = EdidInfo(source=source)
    if len(data) < 128 or data[:8] != _HEADER:
        return info
    block = data[:128]
    info.valid = (sum(block) & 0xFF) == 0
    info.manufacturer_id = _decode_pnp_id(block[8], block[9])
    info.manufacturer_name = _PNP_NAMES.get(
        info.manufacturer_id, info.manufacturer_id
    )
    info.product_code = block[10] | (block[11] << 8)
    info.serial_number = int.from_bytes(block[12:16], "little")
    info.week = block[16]
    info.year = block[17] + 1990
    info.edid_version = f"{block[18]}.{block[19]}"
    info.extensions = block[126]
    gamma = block[23]
    info.gamma = round((gamma + 100) / 100.0, 2) if gamma != 0xFF else None
    if block[21] or block[22]:
        info.width_mm = block[21] * 10
        info.height_mm = block[22] * 10

    for i in range(4):
        desc = block[54 + i * 18 : 54 + (i + 1) * 18]
        if len(desc) < 18:
            break
        pclk = desc[0] | (desc[1] << 8)
        if pclk != 0:
            if info.preferred_timing is None:
                timing = _parse_dtd(desc)
                if timing is not None:
                    info.preferred_timing = timing
                    if not info.width_mm and timing.width_mm:
                        info.width_mm = timing.width_mm
                        info.height_mm = timing.height_mm
            continue
        tag = desc[3]
        if tag == 0xFC:
            info.product_name = _parse_text_descriptor(desc)
        elif tag == 0xFF:
            info.serial_text = _parse_text_descriptor(desc)
        elif tag == 0xFD:
            info.min_vfreq = desc[5]
            info.max_vfreq = desc[6]
            info.min_hfreq_khz = desc[7]
            info.max_hfreq_khz = desc[8]
            info.max_pixel_clock_mhz = desc[9] * 10 if desc[9] != 0 else None
    return info


def parse_edid_file(path: str) -> EdidInfo:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return EdidInfo(source=path)
    return parse_edid(data, source=path)
