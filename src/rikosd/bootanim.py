"""Bank 5 delta-span boot animation generator, emulator, and sector packager.

Targets the Riitek RTK 0x1920 (RTD2556-class 8051 scaler, 512 KiB SPI flash).
Generates clean-room 24x7 tile (288x126 px, 168 tiles) animations stored
exclusively in Bank 5 (0x5B000..0x5FFFF = 20,480 B) and played once per
power-on from Bank 0 (0:FF00) via the 0:D89E popup hook.

Zero vendor binaries or OEM assets are stored in this module; all frames are
rendered procedurally from text, vector shapes, or a user-supplied GIF/PNG.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Ensure tools/firmware is importable whether running from checkout or wheel.
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_FW_TOOLS = _REPO_ROOT / "tools" / "firmware"
if _FW_TOOLS.is_dir() and str(_FW_TOOLS) not in sys.path:
    sys.path.insert(0, str(_FW_TOOLS))

COLS = 24
ROWS = 7
W = COLS * 12  # 288 px
H = ROWS * 18  # 126 px
NTILES = COLS * ROWS  # 168 tiles (stock blob4 loads 252)

B5_BASE = 0xB000
B5_ATTR = 0xB060
B5_DLY = 0xB070
B5_TBL = 0xB090
B5_CMAP = 0xB120
B5_DATA = 0xB1D0
B5_END = 0x10000
B5_BUDGET = B5_END - B5_DATA  # 20,016 B raw budget for VLC frames
B5_SAFE_BUDGET = 0x5000 - 0x200  # 19,968 B conservative budget
MAX_FRAMES = (B5_CMAP - B5_TBL) // 8  # 18 frame slots max

# Classic Conway's Game of Life Glider 4-phase cycle (normalized on 4x4).
GLIDER_PHASES = [
    [(1, 0), (2, 1), (0, 2), (1, 2), (2, 2)],
    [(0, 1), (2, 1), (1, 2), (2, 2), (1, 3)],
    [(2, 1), (0, 2), (2, 2), (1, 3), (2, 3)],
    [(1, 1), (2, 2), (3, 2), (1, 3), (2, 3)],
]

# Clean-room 16-color palettes (compatible with stock OSD + boot animation).
THEMES: dict[str, dict[str, Any]] = {
    "linear": {
        "label": "Linear / GitHub Dark",
        "colors": [
            (0x0D, 0x11, 0x17),  #  0: obsidian backdrop
            (0xF0, 0xF6, 0xFC),  #  1: crisp primary white
            (0xFF, 0x5C, 0x77),  #  2: coral dot
            (0x10, 0xB9, 0x81),  #  3: emerald
            (0x00, 0xE5, 0xA3),  #  4: electric emerald-mint hero
            (0x38, 0xBD, 0xF8),  #  5: sky-cyan accent / bar
            (0x16, 0x1B, 0x22),  #  6: elevated dark card
            (0x21, 0x2C, 0x38),  #  7: lifted surface
            (0x8B, 0x94, 0x9E),  #  8: cool slate
            (0x0B, 0x2E, 0x24),  #  9: dark emerald pill fill
            (0x30, 0x36, 0x3D),  # 10: hairline border
            (0x6E, 0x76, 0x81),  # 11: muted mono
            (0x10, 0x24, 0x30),  # 12: dark cyan pill fill
            (0x10, 0xB9, 0x81),  # 13: emerald
            (0x00, 0xE5, 0xA3),  # 14: emerald-mint
            (0x38, 0xBD, 0xF8),  # 15: sky blue
        ],
    },
    "matrix": {
        "label": "Matrix Terminal Green",
        "colors": [
            (0x00, 0x05, 0x02),
            (0xD8, 0xFF, 0xE0),
            (0x00, 0xE5, 0xFF),
            (0x00, 0xC8, 0x32),
            (0x00, 0xFF, 0x41),
            (0x00, 0xE5, 0xFF),
            (0x06, 0x18, 0x0C),
            (0x0C, 0x2A, 0x16),
            (0x68, 0xB8, 0x7A),
            (0x06, 0x2E, 0x14),
            (0x14, 0x4A, 0x24),
            (0x3B, 0x7A, 0x4A),
            (0x06, 0x26, 0x2E),
            (0x00, 0xC8, 0x32),
            (0x00, 0xFF, 0x41),
            (0x00, 0xE5, 0xFF),
        ],
    },
    "cyberpunk": {
        "label": "Cyberpunk Synthwave",
        "colors": [
            (0x0B, 0x07, 0x16),
            (0xF8, 0xF4, 0xFF),
            (0xFF, 0x4D, 0x94),
            (0xA8, 0x55, 0xF7),
            (0xFF, 0x4D, 0x94),
            (0x00, 0xF0, 0xFF),
            (0x16, 0x10, 0x2A),
            (0x24, 0x19, 0x42),
            (0xA5, 0x99, 0xC2),
            (0x30, 0x10, 0x28),
            (0x3B, 0x2A, 0x62),
            (0x74, 0x65, 0x9A),
            (0x0B, 0x26, 0x32),
            (0xA8, 0x55, 0xF7),
            (0xFF, 0x4D, 0x94),
            (0x00, 0xF0, 0xFF),
        ],
    },
    "amber": {
        "label": "Amber Retro CRT",
        "colors": [
            (0x0D, 0x08, 0x00),
            (0xFF, 0xF0, 0xC8),
            (0xFF, 0x6B, 0x00),
            (0xE0, 0x95, 0x00),
            (0xFF, 0xB0, 0x00),
            (0xFF, 0xD9, 0x66),
            (0x1A, 0x11, 0x03),
            (0x2B, 0x1C, 0x06),
            (0xB8, 0x94, 0x54),
            (0x32, 0x1E, 0x04),
            (0x4C, 0x32, 0x0B),
            (0x88, 0x66, 0x28),
            (0x30, 0x24, 0x06),
            (0xE0, 0x95, 0x00),
            (0xFF, 0xB0, 0x00),
            (0xFF, 0xD9, 0x66),
        ],
    },
    "mono": {
        "label": "Minimal Monochrome",
        "colors": [
            (0x00, 0x00, 0x00),
            (0xFF, 0xFF, 0xFF),
            (0xB0, 0xB0, 0xB0),
            (0xD0, 0xD0, 0xD0),
            (0xFF, 0xFF, 0xFF),
            (0xCC, 0xCC, 0xCC),
            (0x10, 0x10, 0x10),
            (0x20, 0x20, 0x20),
            (0x90, 0x90, 0x90),
            (0x1A, 0x1A, 0x1A),
            (0x38, 0x38, 0x38),
            (0x70, 0x70, 0x70),
            (0x1A, 0x1A, 0x1A),
            (0xD0, 0xD0, 0xD0),
            (0xFF, 0xFF, 0xFF),
            (0xCC, 0xCC, 0xCC),
        ],
    },
}

STYLES: dict[str, str] = {
    "glider": "Hacker Glider (Cinematic)",
    "terminal": "Terminal Boot Log",
    "pulse": "Cyber Pulse Banner",
    "custom_gif": "Custom GIF / PNG Import",
}


class PillowRequiredError(RuntimeError):
    """Raised when Pillow is needed for rendering/importing animations."""


@dataclass
class BootAnimConfig:
    style: str = "glider"
    theme: str = "linear"
    title: str = 'RikHack 15.6"'
    badge1: str = ">HACK"
    badge2: str = "RTK::0x1920"
    status: str = "hack the planet"
    hold_ms: int = 1700
    import_path: str = ""
    sync_osd_palette: bool = True


@dataclass
class BootAnimBuild:
    config: BootAnimConfig
    palette: list[tuple[int, int, int]]
    palette_bytes: bytes
    cmap: list[list[int]]
    frame_count: int
    total_vlc_bytes: int
    budget_bytes: int
    total_duration_ms: int
    b0_code: bytes
    b5_mem: bytes
    gif_bytes: bytes
    preview_frames_png: list[bytes]
    preview_delays_ms: list[int]
    frame_sizes: list[tuple[int, int, int, int]]  # (start_tile, end_tile, vlc_len, delay_ms)


def _require_pil():
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageSequence  # type: ignore

        return Image, ImageDraw, ImageFont, ImageSequence
    except ImportError as exc:
        raise PillowRequiredError(
            "Pillow is required for Boot Animation Studio. Install with: "
            "pip install Pillow  (or: sudo apt install python3-pil)"
        ) from exc


def has_pillow() -> bool:
    try:
        _require_pil()
        return True
    except PillowRequiredError:
        return False


def _load_font(ImageFont, size: int, bold: bool = True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _attr(fg: int, bg: int) -> int:
    return ((fg & 0xF) << 4) | (bg & 0xF)


def _build_cmap(style: str) -> list[list[int]]:
    if style == "custom_gif":
        return [[_attr(4, 0) for _ in range(COLS)] for _ in range(ROWS)]
    if style == "terminal":
        cm = [[_attr(4, 6) for _ in range(COLS)] for _ in range(ROWS)]
        for c in range(COLS):
            cm[0][c] = _attr(10, 6)
            cm[6][c] = _attr(10, 6)
        cm[0][0] = cm[0][COLS - 1] = cm[6][0] = cm[6][COLS - 1] = _attr(6, 0)
        cm[0][1] = _attr(2, 6)
        cm[0][2] = _attr(5, 6)
        cm[0][3] = _attr(4, 6)
        for c in range(4, 18):
            cm[0][c] = _attr(11, 6)
        for c in range(18, 23):
            cm[0][c] = _attr(5, 6)
        for r in range(1, 5):
            cm[r][0] = cm[r][COLS - 1] = _attr(10, 6)
            cm[r][1] = _attr(4, 6)
            for c in range(2, COLS - 1):
                cm[r][c] = _attr(1 if r == 1 else 8, 6)
        cm[5][0] = cm[5][COLS - 1] = _attr(10, 6)
        for c in range(1, 19):
            cm[5][c] = _attr(5, 6)
        for c in range(19, 23):
            cm[5][c] = _attr(4, 6)
        return cm

    # Default cinematic card cmap (used by glider & pulse)
    cm = [[_attr(1, 6) for _ in range(COLS)] for _ in range(ROWS)]
    for c in range(COLS):
        cm[0][c] = _attr(10, 6)
        cm[6][c] = _attr(10, 6)
    cm[0][0] = cm[0][COLS - 1] = cm[6][0] = cm[6][COLS - 1] = _attr(6, 0)
    cm[0][1] = _attr(2, 6)
    cm[0][2] = _attr(5, 6)
    cm[0][3] = _attr(4, 6)
    for c in range(5, 18):
        cm[0][c] = _attr(11, 6)
    for c in range(18, 23):
        cm[0][c] = _attr(5, 6)
    for r in (1, 2, 3):
        cm[r][0] = cm[r][COLS - 1] = _attr(10, 6)
        if style == "glider":
            for c in range(1, 6):
                cm[r][c] = _attr(4, 6)
            for c in range(6, COLS - 1):
                cm[r][c] = _attr(1, 6)
        else:
            for c in range(1, COLS - 1):
                cm[r][c] = _attr(4 if r == 2 else 1, 6)
    if style == "glider":
        for c in range(6, 12):
            cm[3][c] = _attr(4, 6)
        for c in range(13, 22):
            cm[3][c] = _attr(5, 6)
    else:
        for c in range(1, COLS - 1):
            cm[3][c] = _attr(5, 6)
    cm[4][0] = cm[4][COLS - 1] = _attr(10, 6)
    cm[4][1] = _attr(4, 6)
    for c in range(2, 23):
        cm[4][c] = _attr(8, 6)
    cm[5][0] = cm[5][COLS - 1] = _attr(10, 6)
    for c in range(1, 19):
        cm[5][c] = _attr(5, 6)
    for c in range(19, 23):
        cm[5][c] = _attr(4, 6)
    return cm


def _draw_card_bezel(d) -> None:
    r = 11
    for y in range(18):
        for x in range(12):
            if (x + 0.5 - r) ** 2 + (y + 0.5 - r) ** 2 <= r * r or x >= r or y >= r:
                d.point((x, y), fill=1)
                d.point((W - 1 - x, y), fill=1)
                d.point((x, H - 1 - y), fill=1)
                d.point((W - 1 - x, H - 1 - y), fill=1)
    d.line([(12, 0), (W - 13, 0)], fill=1, width=1)
    d.line([(12, H - 1), (W - 13, H - 1)], fill=1, width=1)
    d.line([(0, 18), (0, H - 19)], fill=1, width=1)
    d.line([(W - 1, 18), (W - 1, H - 19)], fill=1, width=1)


def _draw_chrome(d, font_xs, show_header: bool = True, dot: bool = True, header_text: str = "SYS::RTD2556 // BOOT") -> None:
    _draw_card_bezel(d)
    if dot:
        d.ellipse([14, 6, 21, 13], fill=1)
    else:
        d.ellipse([14, 6, 21, 13], outline=1, width=1)
    d.ellipse([26, 6, 33, 13], fill=1)
    d.ellipse([38, 6, 45, 13], fill=1)
    if show_header:
        d.text((60, 5), header_text[:20], fill=1, font=font_xs)
        d.text((223, 5), "1080p60", fill=1, font=font_xs)
    d.line([(12, 17), (W - 13, 17)], fill=1, width=1)


def _draw_glider(d, phase: int, ox: int = 18, oy: int = 23, cell: int = 9, glow: bool = False) -> None:
    if glow:
        for px, py, dx, dy in [(13, 21, 6, 6), (68, 21, -6, 6), (13, 68, 6, -6), (68, 68, -6, -6)]:
            d.line([(px, py), (px + dx, py)], fill=1, width=1)
            d.line([(px, py), (px, py + dy)], fill=1, width=1)
    for gy in range(4):
        for gx in range(4):
            d.point((ox + gx * cell + cell // 2, oy + gy * cell + cell // 2), fill=1)
    for gx, gy in GLIDER_PHASES[phase % 4]:
        x0 = ox + gx * cell + 1
        y0 = oy + gy * cell + 1
        d.rectangle([x0, y0, x0 + cell - 2, y0 + cell - 2], fill=1)


def _draw_badge(d, x0: int, y0: int, x1: int, y1: int, txt: str, font) -> None:
    txt = txt.strip()
    if not txt:
        return
    d.rounded_rectangle([x0, y0, x1, y1], radius=3, outline=1, width=1)
    bb = d.textbbox((0, 0), txt, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((x0 + x1 - tw) // 2 - bb[0], (y0 + y1 - th) // 2 - bb[1]), txt, fill=1, font=font)


def _draw_progress(d, font_med, pct: int) -> None:
    x0, y0, x1, y1 = 14, 95, 222, 102
    d.rectangle([x0, y0, x1, y1], outline=1, width=1)
    fw = round((x1 - x0 - 4) * max(0, min(100, pct)) / 100)
    if fw > 0:
        d.rectangle([x0 + 2, y0 + 2, x0 + 2 + fw, y1 - 2], fill=1)
    d.text((230, 93), f"{pct:3d}%", fill=1, font=font_med)


def _render_glider_frames(cfg: BootAnimConfig, Image, ImageDraw, ImageFont) -> list[tuple[Any, int]]:
    f_big = _load_font(ImageFont, 20, bold=True)
    f_med = _load_font(ImageFont, 13, bold=True)
    f_sm = _load_font(ImageFont, 10, bold=True)
    f_xs = _load_font(ImageFont, 9, bold=False)

    title = (cfg.title or 'RikHack 15.6"')[:14]
    badge1 = (cfg.badge1 or ">HACK")[:8]
    badge2 = (cfg.badge2 or "RTK::0x1920")[:13]
    status = (cfg.status or "hack the planet")[:26]
    hold = max(200, min(10000, int(cfg.hold_ms)))

    def prefix(n: int, cursor: bool = True) -> str:
        s = title[:n]
        return s + ("_" if cursor else "")

    steps: list[tuple[dict[str, Any], int]] = [
        ({"mode": "beam", "half": 28, "spark": True}, 140),
        ({"mode": "beam", "half": 126, "spark": False}, 130),
        ({"mode": "scanopen", "h_open": 22, "cursor": True}, 140),
        ({"glider": 0, "rain": 0, "title": "_", "status": "boot rtd2556...", "pct": 10, "dot": True}, 160),
        ({"glider": 0, "rain": 1, "title": prefix(max(1, len(title) // 6)), "status": "boot rtd2556...", "pct": 20, "dot": False}, 150),
        ({"glider": 1, "rain": 2, "title": prefix(max(2, len(title) // 3)), "status": "check spi 512k", "pct": 32, "dot": True}, 150),
        ({"glider": 1, "rain": 3, "title": prefix(max(3, len(title) // 2)), "status": "check spi 512k", "pct": 44, "dot": True}, 150),
        ({"glider": 2, "title": prefix(max(4, (len(title) * 2) // 3)), "status": "load edid+caps", "pct": 56, "dot": False}, 160),
        ({"glider": 2, "title": prefix(max(5, (len(title) * 5) // 6)), "b1": True, "status": "load osd pal", "pct": 68, "dot": True}, 160),
        ({"glider": 3, "title": title, "b1": True, "status": "sync hdmi-1", "pct": 80, "dot": True}, 160),
        ({"glider": 3, "title": title, "b1": True, "b2": True, "status": "lock 1080p60", "pct": 92, "dot": False}, 160),
        ({"glider": 0, "title": title, "b1": True, "b2": True, "glow": True, "status": "ready // online", "pct": 100, "dot": True}, 220),
        ({"glider": 1, "title": title, "b1": True, "b2": True, "glow": False, "status": "ready // online", "pct": 100, "dot": False}, 200),
        ({"glider": 2, "title": title, "b1": True, "b2": True, "glow": True, "status": status, "pct": 100, "dot": True}, 200),
        ({"glider": 3, "title": title, "b1": True, "b2": True, "glow": False, "status": status, "pct": 100, "dot": True}, 200),
        ({"glider": 0, "title": title, "b1": True, "b2": True, "glow": True, "status": status, "pct": 100, "dot": True}, hold),
    ]

    out: list[tuple[Any, int]] = []
    for spec, delay in steps:
        im = Image.new("1", (W, H), 0)
        d = ImageDraw.Draw(im)
        mode = spec.get("mode", "main")
        if mode == "beam":
            _draw_card_bezel(d)
            half = spec["half"]
            cx, cy = W // 2, H // 2
            d.rectangle([cx - half, cy - 1, cx + half, cy + 1], fill=1)
            if spec.get("spark"):
                d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], outline=1, width=1)
                d.line([(cx - 14, cy), (cx + 14, cy)], fill=1, width=1)
        elif mode == "scanopen":
            _draw_chrome(d, f_xs, show_header=True, dot=True)
            h_open = spec["h_open"]
            d.line([(12, H // 2 - h_open), (W - 13, H // 2 - h_open)], fill=1, width=1)
            d.line([(12, H // 2 + h_open), (W - 13, H // 2 + h_open)], fill=1, width=1)
            if spec.get("cursor"):
                d.rectangle([20, 76, 27, 86], fill=1)
        else:
            _draw_chrome(d, f_xs, show_header=True, dot=spec.get("dot", True))
            rain_step = spec.get("rain")
            if rain_step is not None:
                glyphs = "01A7F3C9E2B5"
                min_rx = 76 + len(spec.get("title", "")) * 13 + 8
                for i in range(10):
                    rx = 76 + i * 19
                    if rx < min_rx or rx > W - 26:
                        continue
                    ry = 20 + ((rain_step * 11 + i * 17) % 28)
                    d.text((rx, ry), glyphs[(rain_step + i * 3) % len(glyphs)], fill=1, font=f_xs)
            _draw_glider(d, spec["glider"], glow=spec.get("glow", False))
            if spec.get("title"):
                d.text((76, 24), spec["title"], fill=1, font=f_big)
            if spec.get("b1"):
                _draw_badge(d, 73, 55, 142, 69, badge1, f_sm)
            if spec.get("b2"):
                _draw_badge(d, 157, 55, 262, 69, badge2, f_sm)
            d.text((15, 76), ">", fill=1, font=f_sm)
            d.text((28, 76), spec.get("status", ""), fill=1, font=f_sm)
            _draw_progress(d, f_med, spec["pct"])
        out.append((im, delay))
    return out


def _render_terminal_frames(cfg: BootAnimConfig, Image, ImageDraw, ImageFont) -> list[tuple[Any, int]]:
    f_med = _load_font(ImageFont, 13, bold=True)
    f_sm = _load_font(ImageFont, 10, bold=True)
    f_xs = _load_font(ImageFont, 9, bold=False)

    title = (cfg.title or 'RikHack 15.6"')[:22]
    b1 = (cfg.badge1 or "RTK::0x1920")[:16]
    b2 = (cfg.badge2 or "1080p60")[:12]
    status = (cfg.status or "system ready")[:26]
    hold = max(200, min(10000, int(cfg.hold_ms)))

    logs = [
        f"> init {title}",
        f"> scaler: {b1} ({b2})",
        "> spi flash: P25Q40 512K OK",
        f"> {status}",
    ]
    out: list[tuple[Any, int]] = []
    specs = [
        (0, 5, 180),
        (1, 20, 220),
        (2, 42, 220),
        (3, 68, 220),
        (4, 88, 220),
        (4, 100, 280),
        (4, 100, hold),
    ]
    for step_idx, (nlines, pct, delay) in enumerate(specs):
        im = Image.new("1", (W, H), 0)
        d = ImageDraw.Draw(im)
        _draw_chrome(d, f_xs, show_header=True, dot=(step_idx % 2 == 0), header_text="RIK::TTY0 // BOOT")
        for li in range(nlines):
            y = 24 + li * 16
            d.text((16, y), logs[li], fill=1, font=f_sm)
        if nlines < 4:
            cy = 24 + nlines * 16
            d.rectangle([16, cy + 1, 23, cy + 11], fill=1)
        _draw_progress(d, f_med, pct)
        out.append((im, delay))
    return out


def _render_pulse_frames(cfg: BootAnimConfig, Image, ImageDraw, ImageFont) -> list[tuple[Any, int]]:
    f_big = _load_font(ImageFont, 21, bold=True)
    f_med = _load_font(ImageFont, 13, bold=True)
    f_sm = _load_font(ImageFont, 10, bold=True)
    f_xs = _load_font(ImageFont, 9, bold=False)

    title = (cfg.title or 'RikHack 15.6"')[:16]
    sub = f"{cfg.badge1}  //  {cfg.badge2}".strip(" /")[:28]
    status = (cfg.status or "display online")[:28]
    hold = max(200, min(10000, int(cfg.hold_ms)))

    def centered_text(d, y: int, txt: str, font) -> None:
        bb = d.textbbox((0, 0), txt, font=font)
        tw = bb[2] - bb[0]
        d.text(((W - tw) // 2 - bb[0], y), txt, fill=1, font=font)

    out: list[tuple[Any, int]] = []
    specs = [
        (20, False, 15, 140),
        (75, False, 35, 140),
        (122, True, 60, 180),
        (122, True, 82, 180),
        (122, False, 100, 220),
        (122, True, 100, 220),
        (122, True, 100, hold),
    ]
    for bar_half, show_all, pct, delay in specs:
        im = Image.new("1", (W, H), 0)
        d = ImageDraw.Draw(im)
        _draw_chrome(d, f_xs, show_header=True, dot=show_all, header_text="RIKOSD // DISPLAY")
        cx = W // 2
        d.line([(cx - bar_half, 24), (cx + bar_half, 24)], fill=1, width=2)
        d.line([(cx - bar_half, 68), (cx + bar_half, 68)], fill=1, width=2)
        if bar_half >= 70:
            centered_text(d, 34, title, f_big)
        if show_all:
            centered_text(d, 56, sub, f_xs)
        d.text((15, 76), ">", fill=1, font=f_sm)
        d.text((28, 76), status, fill=1, font=f_sm)
        _draw_progress(d, f_med, pct)
        out.append((im, delay))
    return out


def _render_imported_frames(cfg: BootAnimConfig, Image, ImageDraw, ImageSequence) -> list[tuple[Any, int]]:
    path = Path(cfg.import_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Animation source not found: {path}")
    src = Image.open(path)
    frames: list[tuple[Any, int]] = []
    for f in ImageSequence.Iterator(src):
        delay = int(f.info.get("duration", 140) or 140)
        rgba = f.convert("RGBA")
        # Fit cleanly inside 288x126 preserving aspect ratio on black canvas.
        scale = min(W / rgba.width, H / rgba.height)
        nw = max(1, round(rgba.width * scale))
        nh = max(1, round(rgba.height * scale))
        resized = rgba.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("L", (W, H), 0)
        ox, oy = (W - nw) // 2, (H - nh) // 2
        gray = resized.convert("L")
        alpha = resized.split()[3]
        canvas.paste(gray, (ox, oy), mask=alpha)
        mono = canvas.point(lambda p: 255 if p >= 110 else 0, mode="1")
        frames.append((mono, max(60, min(5000, delay))))
        if len(frames) >= MAX_FRAMES:
            break
    if not frames:
        raise ValueError("No frames decoded from imported file.")
    # Apply requested hold to final frame if single image or short animation.
    if len(frames) == 1:
        frames[0] = (frames[0][0], max(200, min(10000, int(cfg.hold_ms))))
    else:
        last_im, _ = frames[-1]
        frames[-1] = (last_im, max(200, min(10000, int(cfg.hold_ms))))
    return frames


def _img_to_tiles(im) -> bytes:
    px = im.load()
    out = bytearray()
    for r in range(ROWS):
        for c in range(COLS):
            for w in range(9):
                val = 0
                for ro in range(2):
                    for x in range(12):
                        if px[c * 12 + x, r * 18 + w * 2 + ro]:
                            val |= 1 << (23 - (ro * 12 + x))
                out.extend((val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF))
    return bytes(out)


def _render_color_preview(im, cmap: list[list[int]], palette: list[tuple[int, int, int]], Image):
    out = Image.new("RGB", (W + 24, H + 24), palette[0])
    src = im.load()
    dst = out.load()
    for r in range(ROWS):
        for c in range(COLS):
            at = cmap[r][c]
            fg, bg = palette[at >> 4], palette[at & 0xF]
            for y in range(18):
                for x in range(12):
                    dst[12 + c * 12 + x, 12 + r * 18 + y] = fg if src[c * 12 + x, r * 18 + y] else bg
    return out


def _asm_with_movc(src: str, org: int) -> bytes:
    import asm8051  # type: ignore

    out_lines: list[str] = []
    markers: list[bytes | None] = []
    for ln in src.splitlines():
        s = ln.strip()
        if s == "MOVC A, @A+DPTR":
            out_lines.append("CLR A")
            markers.append(b"\x93")
        elif s == "MOV DPL, A":
            out_lines.append("MOV R0, #0x00")
            markers.append(b"\xF5\x82")
        elif s == "MOV DPH, A":
            out_lines.append("MOV R0, #0x00")
            markers.append(b"\xF5\x83")
        else:
            out_lines.append(ln)
            if s and not s.endswith(":"):
                markers.append(None)
    raw, _, listing = asm8051.assemble("\n".join(out_lines), org)
    buf = bytearray(raw)
    mi = 0
    for ln in listing:
        if ln.rstrip().endswith(":"):
            continue
        addr = int(ln[:4], 16) - org
        m = markers[mi]
        mi += 1
        if m is not None:
            buf[addr : addr + len(m)] = m
    return bytes(buf)


def build_bootanim(cfg: BootAnimConfig) -> BootAnimBuild:
    """Render, VLC-compress, assemble, and package a Bank 5 delta-span boot animation."""
    Image, ImageDraw, ImageFont, ImageSequence = _require_pil()
    import asm8051  # type: ignore
    import rtd_osd_vlc as vlc  # type: ignore

    if cfg.theme not in THEMES:
        raise ValueError(f"Unknown theme: {cfg.theme}")
    if cfg.style not in STYLES:
        raise ValueError(f"Unknown style: {cfg.style}")

    palette = list(THEMES[cfg.theme]["colors"])
    palette_bytes = bytes(ch for rgb in palette for ch in rgb)
    cmap = _build_cmap(cfg.style)
    cmap_bytes = bytes(cmap[r][c] for r in range(ROWS) for c in range(COLS))

    if cfg.style == "glider":
        raw_frames = _render_glider_frames(cfg, Image, ImageDraw, ImageFont)
    elif cfg.style == "terminal":
        raw_frames = _render_terminal_frames(cfg, Image, ImageDraw, ImageFont)
    elif cfg.style == "pulse":
        raw_frames = _render_pulse_frames(cfg, Image, ImageDraw, ImageFont)
    else:
        raw_frames = _render_imported_frames(cfg, Image, ImageDraw, ImageSequence)

    # Encode delta-span VLC frames; auto-trim tail intermediate frames if an imported GIF overflows budget.
    encoded: list[tuple[bytes, int, int, int, int]] = []  # (blob, slen, delay, start, end)
    kept_imgs: list[tuple[Any, int]] = []
    prev_raw: bytes | None = None
    total_vlc = 0

    for idx, (im, delay_ms) in enumerate(raw_frames[:MAX_FRAMES]):
        raw = _img_to_tiles(im)
        if prev_raw is None:
            lo, hi = 0, NTILES - 1
        else:
            changed = [t for t in range(NTILES) if raw[t * 27 : (t + 1) * 27] != prev_raw[t * 27 : (t + 1) * 27]]
            lo, hi = (changed[0], changed[-1]) if changed else (0, 0)
        chunk = raw[lo * 27 : (hi + 1) * 27]
        blob = vlc.encode_vlc(chunk)
        dec, _, ok = vlc.decode_vlc(blob)
        if not ok or dec != chunk:
            raise RuntimeError(f"VLC round-trip failed on frame {idx}")
        if total_vlc + len(blob) > B5_BUDGET:
            if not encoded:
                raise ValueError("Even frame 0 exceeds Bank 5 20 KiB budget; simplify image.")
            break
        prev_raw = raw
        slen = (blob[8] << 8) | blob[9]
        encoded.append((blob, slen, delay_ms, lo, hi))
        kept_imgs.append((im, delay_ms))
        total_vlc += len(blob)

    nframes = len(encoded)
    b5_data = bytearray()
    tbl_bytes = bytearray()
    frame_sizes: list[tuple[int, int, int, int]] = []
    for blob, slen, delay_ms, lo, hi in encoded:
        addr = B5_DATA + len(b5_data)
        tbl_bytes.extend([addr >> 8, addr & 0xFF, slen >> 8, slen & 0xFF, delay_ms >> 8, delay_ms & 0xFF, lo, 0])
        b5_data.extend(blob)
        frame_sizes.append((lo, hi, len(blob), delay_ms))

    if B5_DATA + len(b5_data) > B5_END:
        raise ValueError("Bank 5 overflow")

    # Bank 5 helpers: load_frame (0xB000), set_attr (0xB060), delay_frame (0xB070)
    b5_src = f"""
load_frame:
    MOV A, R7
    MOV R6, A
    ADD A, R6
    MOV R6, A
    ADD A, R6
    MOV R6, A
    ADD A, R6
    ADD A, #0x{B5_TBL & 0xFF:02X}
    MOV DPL, A
    CLR A
    ADDC A, #0x{B5_TBL >> 8:02X}
    MOV DPH, A
    CLR A
    MOVC A, @A+DPTR
    MOV R2, A
    MOV A, #0x01
    MOVC A, @A+DPTR
    MOV R1, A
    MOV A, #0x02
    MOVC A, @A+DPTR
    MOV R4, A
    MOV A, #0x03
    MOVC A, @A+DPTR
    MOV R5, A
    MOV A, #0x06
    MOVC A, @A+DPTR
    MOV R3, A
    MOV DPTR, #0xE33E
    MOV A, #0x05
    MOVX @DPTR, A
    CLR A
    INC DPTR
    MOVX @DPTR, A
    INC DPTR
    MOV A, R3
    MOVX @DPTR, A
    MOV DPTR, #0xE6CF
    MOVX A, @DPTR
    MOV R3, A
    INC DPTR
    MOVX A, @DPTR
    MOV R6, A
    MOV DPTR, #0xE341
    MOV A, R3
    MOVX @DPTR, A
    INC DPTR
    MOV A, R6
    MOVX @DPTR, A
    MOV DPTR, #0xE51C
    MOVX A, @DPTR
    RRC A
    RRC A
    RRC A
    ANL A, #0x03
    MOV DPTR, #0xE343
    MOVX @DPTR, A
    MOV R3, #0xFF
    LJMP 0x0E14
"""
    b5_code = _asm_with_movc(b5_src, B5_BASE)
    b5_attr = _asm_with_movc(
        f"""
set_attr:
    MOV DPTR, #0x{B5_CMAP:04X}
    MOV A, R7
    MOVC A, @A+DPTR
    MOV DPTR, #0xE33E
    MOVX @DPTR, A
    RET
""",
        B5_ATTR,
    )
    b5_dly = _asm_with_movc(
        f"""
delay_frame:
    MOV A, R7
    MOV R6, A
    ADD A, R6
    MOV R6, A
    ADD A, R6
    MOV R6, A
    ADD A, R6
    ADD A, #0x{(B5_TBL + 4) & 0xFF:02X}
    MOV DPL, A
    CLR A
    ADDC A, #0x{(B5_TBL + 4) >> 8:02X}
    MOV DPH, A
    CLR A
    MOVC A, @A+DPTR
    MOV R6, A
    MOV A, #0x01
    MOVC A, @A+DPTR
    MOV R7, A
    LJMP 0x03D6
""",
        B5_DLY,
    )

    b0_src = f"""
boot_hook:
    MOV DPTR, #0xE7FE
    MOVX A, @DPTR
    CJNE A, #0x5A, do_anim
    MOV DPTR, #0xE331
    LJMP 0xD8A1
do_anim:
    MOV A, #0x5A
    MOVX @DPTR, A
    MOV DPTR, #0xE7FD
    MOV A, R7
    MOVX @DPTR, A
    LCALL 0xFC1F
    MOV R3, #0x10
    MOV R5, #0x{ROWS:02X}
    MOV R7, #0x{COLS:02X}
    LCALL 0x0D78
    LCALL 0xD0E4
    MOV R7, #0x08
    LCALL 0x0D7E
    MOV DPTR, #0xE518
    MOVX A, @DPTR
    MOV R7, A
    LCALL 0x0D30
    MOV R7, #0x01
    LCALL 0x0BE0
    MOV R7, #0x00
    MOV DPTR, #0xB000
    LCALL 0x021A
    CLR A
    MOV DPTR, #0xE7FA
    MOVX @DPTR, A
    INC DPTR
    MOVX @DPTR, A
    INC DPTR
    MOVX @DPTR, A
tile_loop:
    MOV DPTR, #0xE7FC
    MOVX A, @DPTR
    MOV R7, A
    MOV DPTR, #0xB060
    LCALL 0x021A
    MOV DPTR, #0xE7FC
    MOVX A, @DPTR
    MOV R3, A
    INC A
    MOVX @DPTR, A
    MOV DPTR, #0xE7FB
    MOVX A, @DPTR
    MOV R5, A
    MOV DPTR, #0xE7FA
    MOVX A, @DPTR
    MOV R7, A
    LCALL 0xFCE0
    MOV DPTR, #0xE7FB
    MOVX A, @DPTR
    INC A
    CJNE A, #0x{COLS:02X}, save_col
    CLR A
    MOVX @DPTR, A
    MOV DPTR, #0xE7FA
    MOVX A, @DPTR
    INC A
    CJNE A, #0x{ROWS:02X}, save_row
    SJMP show_osd
save_col:
    MOVX @DPTR, A
    SJMP tile_loop
save_row:
    MOVX @DPTR, A
    SJMP tile_loop
show_osd:
    MOV R3, #0x1E
    MOV R5, #0x01
    MOV R7, #0x04
    LCALL 0x0D8A
    LCALL 0xD326
    MOV A, #0x32
    MOVX @DPTR, A
    MOV R3, A
    MOV R2, #0x00
    CLR A
    MOV R5, A
    MOV R7, #0x01
    LCALL 0xDF3B
    MOV R7, #0x20
    LCALL 0x0598
    LCALL 0x0D90
    MOV DPTR, #0xE7F9
    CLR A
    MOVX @DPTR, A
anim_loop:
    MOV DPTR, #0xE7F9
    MOVX A, @DPTR
    MOV R7, A
    MOV DPTR, #0xB070
    LCALL 0x021A
    MOV DPTR, #0xE7F9
    MOVX A, @DPTR
    INC A
    MOVX @DPTR, A
    CJNE A, #0x{nframes:02X}, next_frame
    SJMP anim_done
next_frame:
    MOV R7, A
    MOV DPTR, #0xB000
    LCALL 0x021A
    SJMP anim_loop
anim_done:
    LCALL 0xFC1F
    MOV DPTR, #0xE7FD
    MOVX A, @DPTR
    MOV R7, A
    MOV DPTR, #0xE331
    LJMP 0xD8A1
"""
    b0_code, _, _ = asm8051.assemble(b0_src, 0xFF00)
    if len(b0_code) > 256:
        raise ValueError(f"Bank 0 hook exceeded 256 B: {len(b0_code)} B")

    b5_mem = bytearray(b"\xFF" * 0x5000)
    b5_mem[0 : len(b5_code)] = b5_code
    b5_mem[B5_ATTR - B5_BASE : B5_ATTR - B5_BASE + len(b5_attr)] = b5_attr
    b5_mem[B5_DLY - B5_BASE : B5_DLY - B5_BASE + len(b5_dly)] = b5_dly
    b5_mem[B5_TBL - B5_BASE : B5_TBL - B5_BASE + len(tbl_bytes)] = tbl_bytes
    b5_mem[B5_CMAP - B5_BASE : B5_CMAP - B5_BASE + len(cmap_bytes)] = cmap_bytes
    b5_mem[B5_DATA - B5_BASE : B5_DATA - B5_BASE + len(b5_data)] = b5_data

    # Render color previews (PNG per frame + animated GIF bytes)
    preview_imgs = [_render_color_preview(im, cmap, palette, Image) for im, _ in kept_imgs]
    preview_delays = [d for _, d in kept_imgs]
    png_frames: list[bytes] = []
    for pim in preview_imgs:
        buf = io.BytesIO()
        pim.resize((pim.width * 2, pim.height * 2), Image.Resampling.NEAREST).save(buf, format="PNG")
        png_frames.append(buf.getvalue())

    gif_buf = io.BytesIO()
    gif_imgs = [pim.resize((pim.width * 2, pim.height * 2), Image.Resampling.NEAREST) for pim in preview_imgs]
    gif_imgs[0].save(
        gif_buf,
        format="GIF",
        save_all=True,
        append_images=gif_imgs[1:],
        duration=preview_delays,
        loop=0,
    )

    return BootAnimBuild(
        config=cfg,
        palette=palette,
        palette_bytes=palette_bytes,
        cmap=cmap,
        frame_count=nframes,
        total_vlc_bytes=total_vlc,
        budget_bytes=B5_SAFE_BUDGET,
        total_duration_ms=sum(preview_delays),
        b0_code=b0_code,
        b5_mem=bytes(b5_mem),
        gif_bytes=gif_buf.getvalue(),
        preview_frames_png=png_frames,
        preview_delays_ms=preview_delays,
        frame_sizes=frame_sizes,
    )


def target_sector_addrs(include_palette: bool = True, include_hook: bool = True) -> list[int]:
    addrs = [0x0F000, 0x5B000, 0x5C000, 0x5D000, 0x5E000, 0x5F000]
    if include_palette:
        addrs.append(0x54000)
    if include_hook:
        addrs.append(0x0D000)
    return sorted(addrs)


def package_bootanim_sectors(
    build: BootAnimBuild,
    backup_bytes: bytes,
    out_dir: Path,
    *,
    live_sectors: dict[int, bytes] | None = None,
) -> list[int]:
    """Write 4 KiB orig/new sector pairs into ``out_dir/sectors``.

    Uses ``live_sectors`` as ``ORIG`` when provided (for safe updates on an
    already-modified monitor); falls back to ``backup_bytes`` otherwise.
    Only emits sectors whose content actually changes.
    """
    if len(backup_bytes) != 524288:
        raise ValueError(f"Expected 512 KiB backup, got {len(backup_bytes)} B")
    sdir = out_dir / "sectors"
    if sdir.exists():
        shutil.rmtree(sdir)
    sdir.mkdir(parents=True, exist_ok=True)

    def get_orig(addr: int) -> bytes:
        if live_sectors and addr in live_sectors:
            return live_sectors[addr]
        return backup_bytes[addr : addr + 4096]

    written: list[int] = []

    def emit(addr: int, orig: bytes, new: bytes) -> None:
        if orig == new:
            return
        (sdir / f"sector_{addr:05x}_orig.bin").write_bytes(orig)
        (sdir / f"sector_{addr:05x}_new.bin").write_bytes(new)
        written.append(addr)

    # 0x0D000: ensure 0:D89E jumps to 0:FF00 (LJMP 0xFF00)
    o0d = get_orig(0x0D000)
    n0d = bytearray(o0d)
    n0d[0x89E : 0x8A1] = bytes([0x02, 0xFF, 0x00])
    emit(0x0D000, o0d, bytes(n0d))

    # 0x0F000: 0:FF00..0:FFD2 caller (preserve 0:FFD3..0:FFFF used by nosig_pal!)
    o0f = get_orig(0x0F000)
    n0f = bytearray(o0f)
    n0f[0xF00:0xFD3] = b"\xFF" * (0xFD3 - 0xF00)
    if len(build.b0_code) > (0xFD3 - 0xF00):
        raise ValueError(f"Bank 0 boot_hook ({len(build.b0_code)} B) overlaps 0:FFD3 nosig_pal")
    n0f[0xF00 : 0xF00 + len(build.b0_code)] = build.b0_code
    emit(0x0F000, o0f, bytes(n0f))

    # 0x54000: optional synced 16-color palette (active Pal1 only; keep Pal0 for No-Signal OSD!)
    if build.config.sync_osd_palette:
        o54 = get_orig(0x54000)
        n54 = bytearray(o54)
        n54[0x090:0x0C0] = build.palette_bytes
        emit(0x54000, o54, bytes(n54))

    # 0x5B000..0x5F000: Bank 5 player + tables + delta-span VLC frames
    for i in range(5):
        addr = 0x5B000 + i * 0x1000
        emit(addr, get_orig(addr), build.b5_mem[i * 0x1000 : (i + 1) * 0x1000])

    return sorted(written)


def sha256_short(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]
