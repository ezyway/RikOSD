# Firmware Memory Map & Prior Art (`RTK 0x1920`)

> **Status (2026-12-23): backup, offline map, `fix_7e`, Linear/GitHub Dark OSD palette, caps/EDID upgrades, OSD polish, stock OSD restored, black no-signal background, and 16-frame full-color `24×7` Bank 5 delta-span boot animation all live-verified.**
>
> No firmware image, OEM bitmap/logo asset, or vendor binary is stored in this
> repository. All offsets below were measured offline from a verified double-read
> backup stored outside git (`~/rikosd-dumps/`, with an off-device copy). Every
> live write verified `ORIG`, passed 4 KiB read-back (`VERIFY PASS`), and
> restored protection (`SR1=0xFC`, `WP=0x00`).

## Backup & hardware facts

| Field | Value |
|---|---|
| Target monitor | Riitek 15.6" 1080p portable monitor (`RTK` `0x1920`, serial `0x01010101`) |
| Dump path | HDMI `/dev/i2c-9` (`NVIDIA i2c adapter 6 at 1:00.0`), RTD ISP slave `0x4A` |
| ISP register `0x6F` | `0x00` pre → `0x92` entered → `0x00` post-reset (`0xEE <- 0x02`) |
| Other I2C ACKs on `/dev/i2c-9` | `0x37` (DDC/CI), `0x50` (EDID), `0x4A` (ISP), `0x3A` (HDCP); no ACK on `0x1D`, `0x49`, `0x51` |
| SPI flash JEDEC ID | `85 60 13` (Puya Semiconductor `P25Q40`-class, 4 Mbit = **524,288 B / 512 KiB**) |
| SPI flash `SR1` | `0xFC` (`SRP0=1`, block-protect `BP` bits set by default) |
| Read throughput | `2.25 KiB/s` (`227.6 s` per 512 KiB pass; `128 B` I2C block, `1024 B` chunk, `20 ms` NVIDIA RM yield) |
| Double-read verification | `riitek-rtk1920-dump1.bin` & `dump2.bin` byte-identical (`cmp -s`, `chmod 0444`) |
| SHA-256 | `fa7445d50ac4c58e80af23b8bad40bb732c96b2010615541b55eb111431095c4` |
| Additive checksum (512 KiB) | `sum16 = 0xDC03` (`sum32 = 0x049ADC03`) |

> **NVIDIA RM note:** On the proprietary `nvidia` driver, tight `/dev/i2c-N`
> loops starve the compositor (`gnome-shell` freezes). Sleeping **20 ms** per
> I2C message keeps the desktop responsive while reading ISP.

## Flash bank overview (`8 × 64 KiB`)

| Bank | Flash range | `0xFF` % | Last non-`0xFF` | `sum16` | Contents |
|---|---|---|---|---|---|
| 0 | `0x00000`–`0x0FFFF` | `1.8%` | `0x0FEFF` | `0xA8B8` | Common bank (`0x0000`–`0x2165`), 1,314 uncompressed `12×18` 1-bpp OSD glyphs (`0x02166`–`0x0ABFB`), font sub-table ptrs (`0x0ABFC`–`0x0AC2F`), charmap (`0x0AC51`+), code (`0x0Bxxx`–`0x0Fxxx`) |
| 1 | `0x10000`–`0x1FFFF` | `6.0%` | `0x1FFFF` | `0xF6D4` | Common bank copy, multi-language OSD strings (`0x12166`–`0x17BB1`), 1,314-byte glyph width table (`0x17BB2`–`0x180D3`), 160-entry string pointer table (`0x180D4`–`0x182B3`), OSD/code tables, internal SPI flash driver (`0x1BFC0`–`0x1FB94`) |
| 2 | `0x20000`–`0x2FFFF` | `2.3%` | `0x2FFFF` | `0x2B29` | Common bank copy, **4 EDID blocks** (`0x22166`, `0x22266`, `0x224D8`, `0x225D8`), code |
| 3 | `0x30000`–`0x3FFFF` | `3.2%` | `0x3FEFE` | `0x22F3` | Common bank copy, **2 identical MCCS capabilities strings** (`0x33522`, `0x33626`), scaler/debug command handlers (e.g. `0x35F28`–`0x363A0`) |
| 4 | `0x40000`–`0x4FFFF` | `2.3%` | `0x4FEF3` | `0xC5A4` | Common bank copy, **7 contiguous VLC-compressed OSD icon/logo/reticle blobs** (`0x42166`–`0x44DA9`, `11,332 B`), tables/code |
| 5 | `0x50000`–`0x5FFFF` | `33.7%` | `0x5AEC0` | `0x116E` | Common bank copy, OSD palette/lookup tables (`0x54060`–`0x540D6`), **DDC/CI opcode & `Get`/`Set VCP` handlers**, OSD HW register code (`0x56D2A`–`0x5AE33`), **20,799 B free `0xFF` slack** (`0x5AEC1`–`0x5FFFF`) |
| 6 | `0x60000`–`0x6FFFF` | `100.0%` | — | `0x0000` | **Completely empty (`64 KiB` free `0xFF`)** |
| 7 | `0x70000`–`0x7FFFF` | `79.7%` | `0x7CFFF` | `0x1749` | Gamma/color LUTs (`0x70000`–`0x7252B`, `9,516 B`), FlashDB/NVRAM (`0x7B000`–`0x7C3FF`, `5,120 B`), 16-byte tail marker (`0x7CFF0`–`0x7CFFF`); remaining areas `0xFF` (treat conservatively) |

## MCS-51 vectors & Keil C51 bank switching

The common bank (`0x0000`–`0x2165`, `8,550 B`) is mirrored identically at the
start of Banks 0–5.

| Vector / Stub | Address | Target / Behavior |
|---|---|---|
| Reset | `0x0000` | `LJMP 0x1D9B` (clears IRAM `0x00`–`0xFF`, clears XRAM `0xE000`–`0xEFFF`, sets `SP=0x4F`, `LJMP 0x1DF0`) |
| INT0 / T0 / INT1 / T1 | `0x0003` / `0x000B` / `0x0013` / `0x001B` | `0x1F44` / `0x0046` / `0x201B` / `0x00BF` |
| Bank 0 switch stub | `0x01C0` → `0x1A00` | 45 trampolines in common bank |
| Bank 1 switch stub | `0x01D2` → `0x1A10` | 16 trampolines |
| Bank 2 switch stub | `0x01E4` → `0x1A20` | 97 trampolines |
| Bank 3 switch stub | `0x01F6` → `0x1A30` | 63 trampolines |
| Bank 4 switch stub | `0x0208` → `0x1A40` | 115 trampolines |
| Bank 5 switch stub | `0x021A` → `0x1A50` | 171 trampolines |

Each stub saves the current bank byte from IRAM `0x49`, pushes the return
trampoline in `0x1Axx`, pushes `DPTR` (target address), and jumps to `0x1A00` +
`bank × 0x10` (which writes the target bank index to XRAM `0xFFFF` and IRAM
`0x49`).

## EDID blocks (Bank 2) & capabilities strings (Bank 3)

All four 256-byte EDID blocks carry `RTK` `0x1920`, serial `0x01010101`, and
valid base (`c0`) + extension (`c1`) checksums (`0`).

| Offset | Version | Notes | Matches live `0x50` |
|---|---|---|---|
| `0x22166` | EDID 1.3 | `TMDS 300 MHz`, HDR Static Metadata, blank name/serial | No |
| `0x22266` | EDID 1.4 | `8 bpc`, serial `'demoset-1'`, `48–60 Hz / 15–83 kHz`, `TMDS 360 MHz`, HDR | No |
| `0x224D8` | EDID 1.4 | `8 bpc`, serial `'demoset-1'`, `48–60 Hz / 84–84 kHz`, `TMDS 360 MHz`, no HDR | No |
| `0x225D8` | EDID 1.3 | `TMDS 360 MHz`, blank name/serial, no HDR | **Yes** (`captures/edid-RTK-0x1920.bin`) |

Two byte-identical NUL-terminated MCCS capabilities strings live in Bank 3 at
`0x33522` and `0x33626` (`259` ASCII bytes, `260` including NUL):

```text
(prot(monitor)type(LCD)model(RTK)cmds(01 02 03 07 0C E3 F3)vcp(02 04 05 06 08 0B 0C 10 12 14(01 02 04 05 06 08 0B) 16 18 1A 52 60(01 03 04 0F 10 11 12) 87 AC AE B2 B6 C6 C8 CA CC(01 02 03 04 06 0A 0D) D6(01 04 05) DF FD FF)mswhql(1)asset_eep(40)mccs_ver(2.2))
```

## DDC/CI dispatcher & VCP tables (Bank 5)

### Outer opcode dispatcher (`0x59699`)

Reads opcode from XRAM `0xE422` and dispatches via subtraction chain:

| Opcode | Command | Handler |
|---|---|---|
| `0x01` | Get VCP Feature | `LCALL 0x5049` (table at `0x55073`) |
| `0x03` | Set VCP Feature | `LCALL 0x45DF` (table at `0x545F3`) |
| `0x07` | Get Timing Report (`0x4E`) | `LCALL 0x0C94` (common trampoline) |
| `0x0C` | Save Current Settings | `LCALL 0x0CA6` |
| `0xF3` | Capabilities Request (`0xE3`) | `LCALL 0x0C9A` (common trampoline) |
| Other | Default | `LCALL 0x0CA0` |

### `Set VCP` `?C?CCASE` table (`0x545F3`, 27 entries)

| VCP | Handler | Key behavior |
|---|---|---|
| `0x02` | `0x5464B` | New control value ack (`XRAM[0xE425] == 1`) |
| `0x04` / `0x05` / `0x06` / `0x08` | `0x546F7` / `0x546FC` / `0x54714` / `0x5472A` | Reset / restore defaults (`0x06` writes `0x32` to `0xE741`) |
| `0x0C` | `0x5472D` | Color temp request |
| `0x0E` | `0x549D1` | **No-op `RET`** |
| `0x10` / `0x12` | `0x5478E` / `0x547DC` | Brightness / contrast (`LCALL 0x6EEC` clamp) |
| `0x14` | `0x54801` | Color preset (`1/4/5/6/8/11` → `0x40/0x30/0x20/0x40.../0x50` via `0x6E2A`) |
| `0x16` / `0x18` / `0x1A` | `0x54856` / `0x54873` / `0x5488F` | RGB gain |
| `0x20` / `0x30` | `0x548DB` / `0x548E7` | H/V position |
| `0x52` | `0x548F3` | Active control |
| `0x60` | `0x54680` | Input source (`0x01`/`0x03`/`0x04`/`0x0F`+ mapped to internal port indices; undeclared real ports only) |
| `0x62` | `0x548FC` | **Volume** (undeclared in caps): clamps to `0x64`, writes `XRAM[0xE523]`, calls `0x9FE1` |
| `0x6C` / `0x6E` / `0x70` | `0x54913` / `0x5491C` / `0x54925` | RGB black levels (undeclared in caps; write `0xE718`/`0xE715`/`0xE717`) |
| `0x7B` | `0x54648` → `0x54A10` | Factory/extended command handler |
| `0x87` | `0x5465C` | Sharpness |
| `0xCA` | `0x549B7` | `0x01` → `0x0A96` (Bank 0 `0xFC1F`), `0x02` → `0xAEB7` (Bank 5) |
| `0xCC` | `0x5495A` | OSD language |
| `0xD6` | `0x5492E` | Power mode (`0x05` off, `0x04` power saving, `0x01` on; `LJMP 0x0AC0`) |
| `0xFC` | `0x549CB` → `0x0CD0` | Bank 3 `0x5EF9` (vendor/debug) |

### `Get VCP` `?C?CCASE` table (`0x55073`, 36 entries)

| VCP | Handler | Root cause / behavior |
|---|---|---|
| `0x02` | `0x550E3` | Reads `XRAM[0xE714]` |
| `0x04` / `0x05` / `0x06` / `0x08` | `0x550E9`–`0x550F2` | All jump to `0x551B4` (`0x1E` momentary `0/1` handler) |
| `0x0B` / `0x0C` | `0x550F5` / `0x550FA` | Color temp increment (`0x64` = 100 K) / request |
| `0x10` / `0x12` | `0x55128` / `0x55137` | Brightness / contrast |
| `0x14` | `0x55146` | Color preset lookup table at `0x540C8` (`08 06 05 04 01 0B 02`), max `0x0B` |
| `0x16` / `0x18` / `0x1A` | `0x55155` / `0x55168` / `0x5517B` | RGB gain (`0xE549` / `0xE54B` / ...) |
| `0x1E` / `0x20` / `0x30` | `0x551B4` / `0x551BF` / `0x551CF` | Momentary `0/1`; H/V position (`0xE741`/`0xE742`) |
| `0x52` / `0x60` / `0x62` | `0x552F4` / `0x551D8` / `0x551E4` | Active control; input source (`0x0CB2`); volume (`0xE523`) |
| `0x6C` / `0x6E` / `0x70` | `0x551ED` / `0x551F6` / `0x551FF` | RGB black levels (`0xE718` / `0xE715` / `0xE717`) |
| **`0x7E`** | **`0x55208`** | **Firmware bug:** hardcodes `XRAM[0xE4A1] = 0x89` (off-by-one length, should be `0x88`) and `0x02`, jumping to `0x52F4` with stale payload |
| `0x87` | `0x552DA` | Reads `XRAM[0xE51C] & 7`, max `4` |
| **`0xAC`** | **`0x55215`** | **Not an overflow:** reads 32-bit H-freq in Hz (`0x6EA2`), puts **high 16 bits** in `max` (`R4:R5`, `>> 16` via `0x12DE`) and **low 16 bits** in `current` (`R2:R3`). `(1 << 16) \| 1964 = 67500 Hz = 67.50 kHz` |
| `0xAE` | `0x55235` | Reads 16-bit `XRAM[0xE5A8]`, divides by `10` (`0x1038`) → `0.01 Hz` |
| `0xB2` / `0xB6` | `0x5524E` / `0x55258` | Subpixel `0x01` (RGB stripe) / display tech `0x03` (LCD) |
| `0xC6` / `0xC8` / `0xDF` | `0x55260` / `0x5526A` / `0x552D1` | Hardcoded constants: `0x005A`, `0x0009` (RealTek), `0x0202` (MCCS 2.2) |
| `0xC9` / **`0xF1`** | **`0x55275`** | **`0xF1` aliases `0xC9` directly** — both return `0x0001` (max `0xFFFF`) |
| `0xCA` | `0x5527E` | Calls `0x0B7A`; returns `sl=0x02` if carry set else `0x01` |
| `0xCC` | `0x55299` | Reads `XRAM[0xE519]`, maps via table at `0x540CF` (`02 03 04 0A 01 0D 06`) |
| `0xD6` | `0x552A8` | Calls `0x0ABA` (power state) |

> **Correction to earlier live notes:** `0xAC` returning `max=0x0001`,
> `cur=1964` is a deliberate 32-bit `(hi16, lo16)` encoding of `67,500 Hz`,
> not a `uint16` wraparound bug. Meanwhile `0xC0`, `0x73/74/75/78`, `0xA4`,
> `0xD2`, `0xFD`, and `0xFF` return unsupported frames reusing the stale global
> reply buffer.

## OSD assets, fonts, strings & palettes

### Uncompressed font (Bank 0) & string tables (Bank 1)

- **Bank 0 `0x02166`–`0x0ABFB` (`35,478 B` = `1,314 × 27 B` exact):**
  uncompressed `12×18` 1-bpp OSD text glyphs (Latin + CJK).
- **Bank 0 `0x0ABFC`–`0x0AC2F`:** 16-slot 3-byte generic pointer table
  (`ff hi lo`, starting with `ff 21 66`; `00 00 00` for unused slots).
- **Bank 1 `0x12166`–`0x17BB1` (`23,116 B`):** multi-language OSD menu strings,
  `0xFF`-terminated, encoded in 1-byte RTD font indices (`0x01`/`0x02` = space,
  `0x0A`–`0x13` = `0`–`9`, `0x1A`–`0x33` = `A`–`Z`, `0x35`–`0x4E` = `a`–`z`).
- **Bank 1 `0x17BB2`–`0x180D3` (`1,314 B` exact):** proportional glyph width
  table, 1 byte per glyph (`0x02`–`0x0C` px), matching Bank 0's 1,314 glyphs
  1-for-1.
- **Bank 1 `0x180D4`–`0x182B3` (`480 B` = `160 × 3 B`):** generic pointer
  table (`ff 21 66` .. `ff 7b b2`) indexing Bank 1 strings.

### VLC-compressed OSD blobs (Bank 4, `0x42166`–`0x44DA9`, `11,332 B`)

Each blob starts with an 8-byte nibble permutation map, a 2-byte big-endian
stream length, and a prefix-coded VLC bitstream decoding to exact multiples of
`27` bytes (`12×18` 1-bpp tiles). All 7 decode cleanly (`rem_bytes = 0`,
end marker reached). **Bitmaps/PNGs are kept strictly outside this repo.**

| # | Flash range | Total B | Stream B | Tiles | Map (`8 B`) | Contents (visual inspection) |
|---|---|---|---|---|---|---|
| 1 | `0x42166`–`0x4264F` | `1258` | `1248` | `80` | `0f 3c e1 87 4d 25 69 ab` | Boot logo / wordmark |
| 2 | `0x42650`–`0x42AB5` | `1126` | `1116` | `71` | `0f 3c 17 8e 2d 45 69 ab` | Alternate slanted brand logo |
| 3 | `0x42AB6`–`0x4349A` | `2533` | `2523` | `224` | `0f 47 c8 6e d5 b3 19 a2` | Large 7-seg digits `1`–`9`, battery icons, crosshair #1 |
| 4 | `0x4349B`–`0x43D6C` | `2258` | `2248` | `252` | `0f c3 1e 87 94 2d 56 ab` | Dual-ring circle reticle & sniper crosshairs |
| 5 | `0x43D6D`–`0x4432A` | `1470` | `1460` | `98` | `0f 81 3e c7 69 b2 4d a5` | Main OSD category icons (sun, speaker, OSD box, gears, rounded boxes) |
| 6 | `0x4432B`–`0x44C25` | `2299` | `2289` | `224` | `0f 7e 81 3c 46 5d b9 2a` | Leftover stock OEM logo (`MEDION`), arrows, battery icons, crosshair |
| 7 | `0x44C26`–`0x44DA9` | `388` | `378` | `32` | `0f ec 87 42 63 1d 59 ab` | Rounded OSD corners, progress-bar segments, `<`/`>` arrows |

### OSD hardware registers & palette candidates (Bank 5)

- OSD hardware register handlers (`XRAM 0x3A00`–`0x3A41`) live in
  `0x56D2A`–`0x5AE33`, including VLC control register `0x3A17` writes at
  `0x5760C` and `0x5764B` and palette register `0x3A0B` writes around `0x57160`.
- RGB palette tables at `0x54060`–`0x540BF` (two 48-byte `16 × RGB` blocks)
  are loaded by **`5:A5E7`** (`R7 == 0` → `FF 40 60`, `R7 == 1` → `FF 40 90`,
  via `5:8BF1`).
- Bank 4 VLC blob loaders were located at `4:BDFA` (`0x42166`), `4:BE0D`
  (`0x42650`), `4:F787` (`0x42AB6`), `4:BE4C` (`0x4349B`), `4:BDE5`
  (`0x43D6D`), `4:BDDC` (`0x4432B`), and `4:BDD1` (`0x44C26`).
- VCP lookup tables sit right after the palettes: `0x540C8` (`0x14` color
  preset map) and `0x540CF` (`0xCC` language map).

### No-signal / sleep background color (`CR6C` / `CR6D`)

- RTD2660 `CR6C` bit 5 enables background-color register access; `CR6D`
  (`BGND_COLOR_CTRL`) receives the 8-bit **R, G, B** sequence.
- `5:A53F` is the hardware background-color setter: it toggles `CR6C` bit 5
  (via `0:0574`), writes `R7` (R), `R5` (G), `R3` (B) to `CR6D`, then clears
  bit 5. It is distinct from the OSD palette writer at `5:A602` (which uses
  `0x6E`/`0x6F`), so palettes and full-screen background are independent.
- `4:A121` is the **only** caller that writes non-black blue (`7B FF` =
  `MOV R3,#FFh`; `E4`; `FD`; `FF` = `CLR A` / `MOV R5,A` / `MOV R7,A`; then
  `LCALL 0574`), producing RGB `(0,0,255)` on `CR6D`. It is reached from the
  `E6B5` state machine at `4:9FE4` (states `1`, `2`, and `7`, i.e. input
  search / no-signal / sleep paths).
- **`no_signal_black` feature:** one-byte delta at Bank 4 `0xA122` (file
  offset `0x4A122`, raw byte `FF -> 00`) changes the immediate to
  `MOV R3,#00h`, so the same path writes RGB `(0,0,0)` instead. It leaves the
  stock OSD palette/foreground colors and boot animation untouched.
- **Arbitrary RGB + No-Signal-only OSD palette (`rikosd fw nosignal` / GUI
  Step 3):**
  - Redirects `4:A121` (`LJMP 0xFF00; NOP; NOP`) to a 14-byte cave at `4:FF00`
    setting any 24-bit `(R7=R, R5=G, R3=B)` before `LCALL 0x0574`.
  - Uses **unused Palette 0 (`0x54060`)** exclusively for popup IDs `0x00`,
    `0x01`, `0x02` (No Signal / No Cable / Out of Range) and `0x08` (Power
    Saving) + `0x05`, via a 23-byte helper at **`0:FFD3`** (zero overlap with
    `0:FF00`–`0:FFD2` boot animation!) hooked at `0:DA19` and `0:D8BF`. Normal
    menus, source banners, and the boot animation continue using Palette 1
    (`0x54090`) untouched. Palette 0 maps indices `0`, `4` (rounded box/corners),
    and `6` (inner fill) to the OSD background color, and all text/accent
    indices to the foreground color.

## Bank 1 internal flash driver & Bank 7 data

- **Internal SPI flash driver (Bank 1):** `MOV DPTR, #0xFF60`
  (`COMMON_INST_EN`) hits cluster at `0x1BFC0`, `0x1E2C7`–`0x1E6FC`,
  `0x1F4D0`, and `0x1F892`–`0x1FB94`, with `0xFF6F` (`PROGRAM_INSTRUCTION`) at
  `0x1F4B2` and `0xFFEE` (`MCU_CLK_CTRL`) in Bank 0 at `0x0FBC7`, `0x0FD8A`,
  `0x0FED4`.
- **Confirmed WP# GPIO pin = `0xFE1D` (active-low):** boot init (`0:F6E8`,
  `0:F72A`) writes `0x00` to `0xFE1D`. Every status-register write in Bank 1
  (`1:FB7C`, `1:FBED`, `1:FCE5`, `1:FD1A`, `1:FD4E`, `1:FD7F`, `1:FDAC`)
  calls **`1:E335`** (`0xFE1D = 0x01`, release WP#), sends `WRSR` (`0x68`/`0x88`
  for 1-byte or `0x70`/`0x90` for 2-byte), then calls **`1:E2F9`**
  (`0xFE1D = 0x00`, re-assert WP#).
- **Puya `P25Q40` flash descriptor entry (`1:86C8`, table base `1:83D4`,
  index 54, stride 14):** `00 9F 85 60 13 90 85 12 00 06 04 20 02 FC`
  (JEDEC `85 60 13`, REMS `85 12`, `WREN 0x06`, `WRDI 0x04`, erase `0x20`,
  page program `0x02`, default protected `SR1 = 0xFC`).
- **Gamma/color LUTs (Bank 7):** `0x70000`–`0x7252B` (`9,516 B`), monotonic
  RGB LUT curves.
- **FlashDB / NVRAM (Bank 7):** `0x7B000`–`0x7C3FF` (`5,120 B`, **320 packed
  16-byte slots**: 319 active data records + 1 end-of-sector marker at
  `0x7BFF0`; record IDs `0x02`×14, `0x04`×116, `0x05`×36, `0x06`×105,
  `0x07`×16, `0x0C`×12, `0x13`×20, `0x86`×1).
- **Confirmed FlashDB checksum (319/319 records):**
  `rec[15] = crc8(rec[0:15], poly=0x07, init=0x00) & 0x7F` (MSB-first
  standard CRC-8-ATM/SMBUS masked to 7 bits; bit 7 is reserved/clear on valid
  records). Slot 255 (`0x7BFF0`) is the sector boundary header
  (`86 31 FF…FF 07 00 00 00 01`), matching `0x7CFF0` (`…0E 00 00 00 02`).
- **Tail marker (Bank 7):** `0x7CFF0`–`0x7CFFF` (`86 31 FF…FF 0E 00 00 00 02`).

## Open-source prior art & reuse strategy

Companion offline & guarded tooling is available in
[`tools/firmware/`](../tools/firmware/README.md) (`rtd_dump_inspect.py`,
`rtd_osd_vlc.py`, `rtd_isp_read.py`, and MIT-adapted `asm8051.py`,
`dis8051.py`, `emu8051.py`, `rtd_patcher.py`, and guarded `rtd_isp_write.py`).

No public repository matches this exact **512 KiB / 8-bank Puya `P25Q40`
Riitek `RTK 0x1920`** firmware layout. Several projects cover closely related
RTD2556 / RTD2795 hardware and solve adjacent parts of the problem:

| Repository | License | Flash / Target | What it solves & how we can use it |
|---|---|---|---|
| [`patapovich/pcb800869-rtd2556vd`](https://github.com/patapovich/pcb800869-rtd2556vd) | **MIT** | `1 MiB` (`5E 60 14`, `SR1=0xFC`), RTD2556VD | **Closest direct blueprint.** Linux HDMI-DDC (`0x4A`) read/write pipeline (`tools/rtd_isp_write.py` with sector-level `ORIG` SHA-256 gating, rollback, `patch-set` + `--revert`), `tools/rtd_patcher.py` (`manifest.json` storing only deltas + SHA-256, never vendor images), minimal 8051 assembler/disassembler/emulator (`patches/{asm8051,dis8051,emu8051}.py`), and detailed OSD menu rework notes (`docs/osd-menu.md`). **Safe to adapt with MIT attribution**, after swapping in our board's WP# GPIO, JEDEC ID `85 60 13`, and 20 ms NVIDIA yield. |
| [`awto-au/awto-ddc`](https://github.com/awto-au/awto-ddc) | None detected (all rights reserved) | `1 MiB` (`C2 20 14`), RTD2795T | Best **reference documentation** for RTD OSD hardware registers, glyph loading, VLC compression, the NVIDIA 20 ms compositor-yield workaround, and clean-room SDCC custom OSD architecture (`fw/rtdfw/awto/osd/ui.c`). Also highlights the `i915` mid-message NAK duplication trap vs burst page writes. **Do not copy code verbatim** into GPL-3.0 RikOSD without author permission — reimplement cleanly from hardware facts. |
| [`naorunaoru/rtdflash`](https://github.com/naorunaoru/rtdflash) | None detected at repo root | RTD2795 / RTD2556 via RP2040 PicoARC | Origin of the `FF6F` bit 4 (page-buffer ready) / bit 5 (start program) handshake and safe double-read / `--write` / read-back verify discipline. Reference algorithm only (note `patapovich` cites it as MIT, but no root `LICENSE` file was present on 2026-12-19). |
| [`Dizi0/RTD-Firmwares`](https://github.com/Dizi0/RTD-Firmwares) | None detected | `832 KiB` / `1 MiB`, RTD2556 / JG2555TB | Windows `RTDCustomerTool` + Rust `RTD-Firmware-Studio.exe` with EDID/logo/preset editing and `sum16` filename checks. Completely different bank offsets from our 512 KiB image; conceptual reference only. |
| [`madmalkav/RTD2556-Display-DB`](https://github.com/madmalkav/RTD2556-Display-DB) | Check repo | Community DB | Confirms `P25Q40SH` (512 KiB) is used in other portable monitors (e.g. ZSUS PM10.5A / RTD2555T). |
| [`prsyahmi/rtd_2556`](https://github.com/prsyahmi/rtd_2556), [`public-radiation/RTD2556`](https://github.com/public-radiation/RTD2556) | Various | Board-specific dumps | Unrelated panel firmware dumps; useful only as cross-checks, never to flash onto `RTK 0x1920`. |

## Live write verification (2026-12-23)

All live writes used `tools/firmware/rtd_isp_write.py` with delta manifest
`tools/firmware/manifest.json` and `--wp-gpio 0xFE1D` (sector pairs and revert
backups stay strictly outside git in `~/rikosd-dumps/`):

| Feature | Sector(s) | Change | Verification |
|---|---|---|---|
| `fix_7e` | `0x55000` | `0x5520C`: `0x89 → 0x88` (`MOV A,#89h` → `#88h`) | `VERIFY PASS`; `rikosd get 0x7e` went from `bad response checksum` (`6e 89 02 00 7e 5c 65 72 28 32 b4 32`) to valid `6e 88 02 00 7e 00 00 00 00 09 c3` |
| `osd_palette_hacker` | `0x54000` | `0x54060`–`0x540BF` (`96 B`): luminance-matched Matrix-green theme for Pal0 & active Pal1 (all 6 callers of `0:0BE0`/`5:A5E7` pass `R7=1`) | `VERIFY PASS`; visually confirmed green OSD menu |
| `bootlogo_hacker` | `0x42000` | `0x42166`–`0x4264F`: CC0 Hacker Emblem Glider + `>HACK / RTK::0x1920` (`933 B` VLC + `325 B` `0xFF` pad; blob #2 at `0x42650` untouched) | `VERIFY PASS`; VLC `ended=True`, `80` tiles, `rem=0` |
| `bootlogo_hook` | `0x0F000`, `0x0D000` | Bank 0 `0:D89E` (`LJMP 0xFF00`) → initial `171 B` static splash at `0:FF00` (superseded by `bootlogo_anim` below; `0x0D000` hook reused) | `VERIFY PASS`; visually confirmed dead-center |
| `caps_expose_hidden` | `0x33000` | `0x33522` & `0x33626` (exact `259 B`): `60(01 03 04 0F 10 11 12)` → `60(0F 10 11) 62 6C 6E 70` | `VERIFY PASS`; `rikosd caps` now declares **32 VCPs** (Volume + RGB black levels no longer undeclared) |
| `edid_identity` | `0x22000` | `0x225D8`: name `RikHack 15.6`, serial text `RIKHACK-1920`, binary serial `0x00001920`, base checksum `0x7B` | `VERIFY PASS`; `rikosd --json info` reports `valid: True`, `product_name: 'RikHack 15.6'`, `serial_text: 'RIKHACK-1920'` |
| `osd_polish` | `0x12000`, `0x44000` | Title-case `SHARPNESS`/`CLOCK`/`PHASE` (equal length); blank leftover `MEDION` tiles `0..79` in unused Bank 4 blob #6 (`0x4432B`, crosshair/battery `80..223` untouched) | `VERIFY PASS`; visually confirmed |
| `bootlogo_anim` | `0x5B000`, `0x0F000` | Initial 4-frame gliding Hacker Emblem animation (`3,423 B` in Bank 5 + `207 B` in Bank 0 `0:FF00`, superseded by `bootlogo_epic` below) | `VERIFY PASS`; visually confirmed live |
| `osd_palette_linear` | `0x54000` | `0x54060`–`0x540BF` (`96 B`): Linear/GitHub Dark 16-color palette (`#0D1117` obsidian, `#161B22` card, `#00E5A3` emerald-mint, `#38BDF8` sky-cyan, `#FF5C77` coral, `#F0F6FC` white) — supersedes `osd_palette_hacker` | `VERIFY PASS`; live on stock OSD + boot animation |
| `no_signal_black` | `0x4A000` | `0x4A122`: `FF → 00` (`MOV R3,#FFh` → `#00h` at `4:A121`), so `CR6D` background RGB changes from `0,0,255` to `0,0,0` | `VERIFY PASS`; live no-signal/sleep background now black (stock OSD palette untouched) |
| `bootlogo_epic` | `0x0F000`, `0x5B000`–`0x5F000` | **16-frame, full-color `24×7` (`288×126 px`, `168` tiles) delta-span VLC boot animation** in Bank 5 (`18,525 B` / `19,968 B`, ~93% of `0x5B000`–`0x5FFFF`): Bank 5 loader/attr/delay helpers (`5:B000`/`5:B060`/`5:B070`), 8-byte stride frame table (`5:B090`), 168-byte per-tile color map (`5:B120`), 16 delta-span VLC frames (`5:B1D0`–`5:FA2C`) played via `0:FF00` (`211 B`). CRT wake-up beam → matrix hex rain → 4-phase Conway Glider → `RikHack 15.6"` type-in → `>HACK` / `RTK::0x1920` badges → `10%→100%` bar → pulsing reticle hold (`~4.18 s` total, dead-center) | `VERIFY PASS`; emulated end-to-end and visually confirmed live |
| Stock OSD restore | `0x3E000`, `0x3F000`, `0x4A000`, `0x4F000` | Reverted custom menu hooks (`3:E5FA`, `4:AF47`) and tiny Bank 3/4 caves (`3:FF00`, `4:FF00`) back to stock after the Bank 6 `RikOS` experiment below | `VERIFY PASS`; stock OSD menu & DDC/CI healthy |

Initial gate checks confirmed `JEDEC ID 85 60 13`, `SR1=0xFC`,
`WP GPIO 0xFE1D = 0x00`, and a zero-erase `unprotect-test` round-trip
(`SR1 → 0x00 → 0xFC (OK)`, `WP=0x00`). Every flash restored `SR1=0xFC (OK)`
and `WP=0x00`, and `./bin/rikosd status` + `0x7E` remained healthy throughout.

### Key Bank 0 OSD helpers verified for custom code

- `0:D89E` (`0:0B02`): popup dispatcher entry (hook target; `R7` = popup ID).
- `0:FC1F`: clear & disable OSD.
- `0:0D78` (`5:74A9`): allocate OSD window (`R7` = cols, `R5` = rows, `R3` = flags `0x10`; sets `E6CC`–`E6D1` including font base `E6CF`–`E6D0`).
- `0:D0E4` / `0:0D7E` (`R7=8`) / `0:0D30` (`E518` transparency) / `0:0BE0` (`R7=1` loads Pal1 at `0x54090`).
- `0:0D84` (`4:BDB8`): VLC blob loader (`R7=0` blob7 corners, `1` blob6 leftover OEM, `2` blob1 `0x42166`, `3` blob2 `0x42650`, `4` blob3 digits/crosshair, `5` blob5 category icons).
- `0:D1D5` (`E33E = 0x40`, fg=4 Matrix green / bg=0 black) + `0:FCE0` (`R7=row, R5=col, R3=tile_idx`).
- `0:0D8A` (`R3=0x1E, R5=1, R7=4`) + `0:D326`/`0:DF3B` (`R7=1, R5=0, R2=0, R3=H%, E336:E337=V%`) + `0:0598` (`R7=0x20`) + `0:0D90` (OSD enable).
- `0:03D6` (`4:FA6E`): millisecond delay (`R6:R7` ms, Timer 2 `TR2`).
- Unused XRAM scratch verified across banks 0–5: `0xE7E0`–`0xE7FF` (cleared to `0x00` on reset at `0x1D9B`).
- Bank 0 free space cave used: `0x0FF00`–`0x0FFD2` (`211 B` used, `45 B` left until `0x0FFFF`).

### Key findings from the `RikOS` Bank 6 custom-menu experiment (2026-12-23)

We prototyped a custom `28×11` menu in Bank 6 (`0x60000`–`0x64FFF`, using the
unused `0:022C` → `0:1A60` stub) hooked from `4:AF47` (Menu button) and
`3:E5FA` (open-OSD button router), then restored the stock OSD cleanly. The
following reverse-engineered facts remain valuable for any future OSD work:

- **Bank 6 code execution (`0:022C` / `0:1A60` → `XRAM[0xFFFF]=6`) did not run
  on live hardware:** even a minimal 13-byte probe at `6:3000` bouncing
  straight to `0:0CFA` (Stock Menu) failed to open the menu. Stock firmware
  has **0 callers** of `0:022C` across Banks 0–5. Place custom executable code
  in **Bank 5** instead (`0:021A` → `0:1A50`, proven live by `bootlogo_epic`).
- **`0:0A96` (`0:FC1F`) clears `E6B3:E6B4` to `0x0000`:** its very first call
  is `LCALL 0xD30A`, which zeroes the active menu ID. Any custom menu opener
  must write `E6B3:E6B4` **after** calling `0:0A96`, or `4:7EE8` routes every
  subsequent button press to the no-OSD hotkey handler `0:0ACC` (`3:63F3`).
- **Stock Menu handoff contract (`4:AF3D`–`4:AF47`):** set
  `XRAM[0xE6B3:0xE6B4] = 0x0001`, call `LCALL 0x0CE8`, then `LJMP 0x0CFA`.
- **Brightness & Contrast are stored scaled, not `0..100%`:**
  - Brightness: `XRAM[0xE512:0xE513]` (`0x1E..0xFF`, center `0x8E`). Forward
    `0:0A6C` (`5:6E5B` sets `E359:E35A`, `R2:R3`, `R4:R5`); inverse `0:0C34`
    (reads `E35A:E35B`!); apply via `5:6E7F` + `5:8398`.
  - Contrast: `XRAM[0xE55D:0xE55E]` (`0x4E..0xB2`, center `0x80`). Forward
    `0:0A6C` (`5:6E6D`); inverse `0:0C34` (`E35A:E35B=0x0080`); apply via
    `5:59E7`.
  - Volume (`0xE523`, `0..100`, apply `5:9FE1`) and Sharpness (`0xE51C & 7`,
    `0..4`, apply `5:466F`) are already unscaled.
- **VLC font RAM capacity & delta-span updates:** stock `blob4` loads **252
  tiles** into `E6CF:E6D0`, and `5:758B` (`0:0E14`) multiplies `E33F:E340` by
  `9` words (`1` tile) so frames can update only their changed contiguous tile
  span `[start_tile..end_tile]`. This is how `bootlogo_epic` fits **16
  full-resolution `24×7` frames** inside `18.5 KiB` of Bank 5.
- **Dead Bank 6 data note:** harmless residual bytes from the abandoned
  experiment remain in `0x60000`–`0x64FFF` (completely unreferenced now that
  `0x3E000`, `0x3F000`, `0x4A000`, and `0x4F000` are back to stock).

## Before any future write is considered

1. **Done (2026-12-23):** Off-device copy of `~/rikosd-dumps/` confirmed.
2. **Done (offline + live):** `WP#` GPIO = **`0xFE1D`**, `P25Q40` descriptor at
   `1:86C8`, FlashDB CRC-8 `crc8(rec[0:15], poly=0x07, init=0x00) & 0x7F`
   (319/319 records), palette loader (`5:A5E7`), and all 7 Bank 4 VLC loaders.
3. **Done (live verified):** `fix_7e`, `osd_palette_linear`,
   `caps_expose_hidden`, `edid_identity`, `osd_polish`, `bootlogo_hacker`, and
   the 16-frame `bootlogo_epic` Bank 5 animation are all flashed, verified, and
   reversible via their sector pairs in `~/rikosd-dumps/`. Stock OSD hooks are
   cleanly restored.
4. **Next ideas:** Customize Bank 1 menu labels, swap Bank 4 `blob7` rounded
   corners/sliders on stock OSD (no custom code hooks), or build a compact
   custom menu in **Bank 5** (not Bank 6) using the verified `0:0A96`/`0:0C34`/
   `4:AF3D` contracts above.
