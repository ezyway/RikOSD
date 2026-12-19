"""In-memory mock of the Riitek RTK 0x1920 monitor for tests and --mock mode.

The state mirrors values captured live from the real monitor (see captures/).
It speaks the same wire protocol as the real device so the whole stack
(protocol, device, monitor, CLI, OSD and GUI) can be exercised without
hardware or I2C permissions.
"""

from __future__ import annotations

import errno
import time

from .protocol import (
    CAPS_FRAGMENT_MAX,
    OP_CAPABILITIES_REPLY,
    OP_CAPABILITIES_REQUEST,
    OP_GET_VCP,
    OP_GET_VCP_REPLY,
    OP_SAVE_SETTINGS,
    OP_SET_VCP,
    OP_TIMING_REPLY,
    OP_TIMING_REQUEST,
    request_checksum,
    response_checksum,
)

MOCK_CAPABILITIES = (
    "(prot(monitor)type(LCD)model(RTK)"
    "cmds(01 02 03 07 0C E3 F3)"
    "vcp(02 04 05 06 08 0B 0C 10 12 14(01 02 04 05 06 08 0B) 16 18 1A 52 "
    "60(01 03 04 0F 10 11 12) 87 AC AE B2 B6 C6 C8 CA CC(01 02 03 04 06 0A 0D) "
    "D6(01 04 05) DF FD FF)"
    "mswhql(1)asset_eep(40)mccs_ver(2.2))"
)

# code -> (max_value, current_value), matching live captures/ dumps.
# Note: for non-continuous (menu) features the firmware reports "max" as the
# highest known menu value and "current" as the selected value.
MOCK_STATE: dict[int, tuple[int, int]] = {
    0x02: (0x0002, 0x0001),  # New control value: none new
    0x0B: (0x0000, 0x0064),  # Color temperature increment (100 K)
    0x0C: (0x003F, 0x0023),  # Color temperature request (6500 K)
    0x10: (0x0064, 0x005F),  # Brightness 95/100
    0x12: (0x0064, 0x0064),  # Contrast 100/100
    0x14: (0x000B, 0x000B),  # Color preset: User 1
    0x16: (0x0064, 0x0032),  # Red gain 50
    0x18: (0x0064, 0x0032),  # Green gain 50
    0x1A: (0x0064, 0x0032),  # Blue gain 50
    0x1E: (0x0001, 0x0000),  # Auto setup
    0x20: (0x0064, 0x0000),  # H position
    0x30: (0x0064, 0x0000),  # V position
    0x52: (0x0064, 0x0000),  # Active control
    0x60: (0x0003, 0x0011),  # Input source: HDMI-1
    0x62: (0x0064, 0x000E),  # Speaker volume 14
    0x6C: (0x0064, 0x0050),  # Red black level 80
    0x6E: (0x0064, 0x0050),  # Green black level 80
    0x70: (0x0064, 0x0050),  # Blue black level 80
    0x87: (0x0004, 0x0002),  # Sharpness 2/4
    0xAC: (0x0001, 0x07AC),  # H frequency (1964, firmware-reported)
    0xAE: (0xFFFF, 0x1770),  # V frequency 60.00 Hz
    0xB2: (0x0001, 0x0001),  # RGB vertical stripe
    0xB6: (0x0005, 0x0003),  # LCD (active matrix)
    0xC6: (0x00FF, 0x005A),  # Application enable key 0x005A
    0xC8: (0x0000, 0x0009),  # Controller mfg: RealTek (0x09)
    0xC9: (0xFFFF, 0x0001),  # Firmware level 0.1
    0xCA: (0x0002, 0x0001),  # OSD disabled, button events enabled
    0xCC: (0x000D, 0x0002),  # OSD language: English
    0xD6: (0x0005, 0x0001),  # Power mode: DPM on, DPMS off
    0xDF: (0xFFFF, 0x0202),  # VCP version 2.2
    0xF1: (0xFFFF, 0x0001),  # Manufacturer-specific
}

MOMENTARY_CODES = {0x1E}

# Codes the real firmware answers unsuccessfully or not at all.
MOCK_BROKEN_CODES = {0x7E, 0xC0}


def _frame(opcode: int, payload: bytes) -> bytes:
    body = bytes([0x6E, 0x80 | (1 + len(payload)), opcode]) + payload
    return body + bytes([response_checksum(body)])


def _timing_frame(status: int, h_freq_raw: int, v_freq_raw: int) -> bytes:
    # VESA DDC/CI Timing Report replies use length byte 0x06 (no 0x80 bit).
    payload = bytes(
        [
            status & 0xFF,
            (h_freq_raw >> 8) & 0xFF,
            h_freq_raw & 0xFF,
            (v_freq_raw >> 8) & 0xFF,
            v_freq_raw & 0xFF,
        ]
    )
    body = bytes([0x6E, 1 + len(payload), OP_TIMING_REPLY]) + payload
    return body + bytes([response_checksum(body)])


class MockTransport:
    """Protocol-level mock I2C transport for the Riitek monitor."""

    def __init__(
        self,
        *,
        state: dict[int, tuple[int, int]] | None = None,
        capabilities: str = MOCK_CAPABILITIES,
        latency: float = 0.0,
        fail_writes: int = 0,
    ):
        self.state = dict(MOCK_STATE if state is None else state)
        self.capabilities = capabilities
        self.latency = latency
        self.fail_writes = fail_writes
        self.closed = False
        self._pending: bytes | None = None
        self._read_pos = 0
        self.requests: list[bytes] = []
        self.writes: list[tuple[int, int]] = []

    # -- Transport API -----------------------------------------------------
    def write(self, data: bytes) -> None:
        if self.closed:
            raise OSError(errno.EBADF, "mock transport closed")
        if self.latency:
            time.sleep(self.latency)
        data = bytes(data)
        self.requests.append(data)
        if len(data) < 4 or data[0] != 0x51 or not (data[1] & 0x80):
            raise OSError(errno.EIO, "mock: malformed request")
        if request_checksum(data[:-1]) != data[-1]:
            raise OSError(errno.EIO, "mock: bad request checksum")
        n = data[1] & 0x7F
        if len(data) != n + 3:
            raise OSError(errno.EIO, "mock: bad request length")
        payload = data[2:-1]
        opcode = payload[0]
        self._pending = None
        self._read_pos = 0

        if opcode == OP_GET_VCP:
            code = payload[1]
            self._pending = self._vcp_reply(code)
        elif opcode == OP_SET_VCP:
            code = payload[1]
            value = (payload[2] << 8) | payload[3]
            if code in self.state:
                max_val, _ = self.state[code]
                if code not in MOMENTARY_CODES and max_val:
                    value = min(value, max_val)
                self.state[code] = (max_val, value)
            else:
                self.state[code] = (0xFFFF, value)
            self.writes.append((code, value))
        elif opcode == OP_CAPABILITIES_REQUEST:
            offset = (payload[1] << 8) | payload[2]
            text = self.capabilities.encode("ascii")[offset : offset + CAPS_FRAGMENT_MAX]
            frag = bytes([(offset >> 8) & 0xFF, offset & 0xFF]) + text
            self._pending = _frame(OP_CAPABILITIES_REPLY, frag)
        elif opcode == OP_TIMING_REQUEST:
            # Matches captured EDID DTD 1: 1920x1080 @ 60.00 Hz, 67.50 kHz, H+ V+.
            self._pending = _timing_frame(0x03, 6750, 6000)
        elif opcode == OP_SAVE_SETTINGS:
            pass
        else:
            raise OSError(errno.EIO, f"mock: unsupported request opcode 0x{opcode:02X}")

    def read(self, length: int) -> bytes:
        if self.closed:
            raise OSError(errno.EBADF, "mock transport closed")
        if self.latency:
            time.sleep(self.latency)
        pending = self._pending or bytes(length)
        self._pending = None
        if self._read_pos == 0:
            self._read_pos = 1
            chunk = pending[:length]
        else:
            chunk = pending[:length]
        if len(chunk) < length:
            chunk = chunk + bytes(length - len(chunk))
        return chunk

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "MockTransport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- internals ---------------------------------------------------------
    def _vcp_reply(self, code: int) -> bytes:
        if code in MOCK_BROKEN_CODES:
            # Real firmware returns no valid response for these codes.
            return b""
        if code not in self.state:
            return _frame(OP_GET_VCP_REPLY, bytes([1, code, 0, 0xFF, 0xFF, 0, 1]))
        max_val, cur = self.state[code]
        tc = 1 if code in MOMENTARY_CODES else 0
        payload = bytes(
            [
                0,  # result: supported
                code,
                tc,
                (max_val >> 8) & 0xFF,
                max_val & 0xFF,
                (cur >> 8) & 0xFF,
                cur & 0xFF,
            ]
        )
        return _frame(OP_GET_VCP_REPLY, payload)
