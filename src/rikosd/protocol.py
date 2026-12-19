"""VESA DDC/CI packet encoding and decoding (over I2C, 7-bit address 0x37).

WIRE FORMAT (derived from the DDC/CI spec and verified against ddcutil and a
Realtek RTD2556-class portable monitor):

Request  (host -> display, I2C write to 0x37):
    [0x51, 0x80|N, opcode, data...]  + checksum
    N = number of bytes in opcode+data
    checksum = 0x6E ^ XOR(all preceding wire bytes)

Response (display -> host, I2C read from 0x37):
    [0x6E, 0x80|M, opcode, data...]  + checksum
    M = 1 (opcode) + len(data)
    checksum = 0x50 ^ XOR(all preceding raw bytes)
    Some displays prepend a duplicate 0x6E ("double 0x6E quirk").

Get VCP reply payload:  result, vcp, typecode, mh, ml, sh, sl
    result 0 = supported, 1 = unsupported VCP code
    max value = (mh << 8) | ml, current value = (sh << 8) | sl

Capabilities request:  opcode 0xF3, offset_hi, offset_lo
Capabilities reply:    opcode 0xE3, offset_hi, offset_lo, text... (<= 32 bytes)
                       zero-length text fragment terminates the string.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import NoResponseError, ProtocolError

# I2C / addressing
DDC_I2C_ADDR = 0x37
HOST_ADDR = 0x51  # 0x28 << 1 | 1, host source address on the wire
DISPLAY_ADDR = 0x6E  # 0x37 << 1, destination address (write)
DISPLAY_ADDR_ALT = 0x50  # used in response checksum per spec

# DDC/CI opcodes
OP_GET_VCP = 0x01
OP_GET_VCP_REPLY = 0x02
OP_SET_VCP = 0x03
OP_SAVE_SETTINGS = 0x0C
OP_CAPABILITIES_REQUEST = 0xF3
OP_CAPABILITIES_REPLY = 0xE3
OP_TABLE_READ_REQUEST = 0xE2
OP_TABLE_READ_REPLY = 0xE4

MAX_DATA_LEN = 32
MAX_RESPONSE_DATA = 35  # opcode + up to 34 payload bytes

# Read sizes passed to the I2C transport. We read slightly more than the
# largest valid frame so the "double 0x6E" quirk and trailing adapter padding
# bytes do not confuse the parser.
VCP_READ_LEN = 12
DEFAULT_READ_LEN = 12
CAPS_READ_LEN = 40

CAPS_FRAGMENT_MAX = 32


def request_checksum(wire_without_checksum: bytes | bytearray | list[int]) -> int:
    """Checksum for a host->display request (wire bytes, without checksum)."""
    chk = DISPLAY_ADDR
    for byte in wire_without_checksum:
        chk ^= byte
    return chk


def response_checksum(frame_without_checksum: bytes | bytearray | list[int]) -> int:
    """Checksum for a display->host response (raw frame bytes, without checksum)."""
    chk = DISPLAY_ADDR_ALT
    for byte in frame_without_checksum:
        chk ^= byte
    return chk


def build_request(data: bytes | list[int]) -> bytes:
    """Build a DDC/CI request frame ready to be written to I2C address 0x37."""
    payload = bytes(data)
    if not 1 <= len(payload) <= MAX_DATA_LEN:
        raise ValueError(f"request payload must be 1..{MAX_DATA_LEN} bytes")
    wire = bytes([HOST_ADDR, 0x80 | len(payload)]) + payload
    return wire + bytes([request_checksum(wire)])


def build_get_vcp(vcp: int) -> bytes:
    if not 0 <= vcp <= 0xFF:
        raise ValueError("VCP code must be in 0x00..0xFF")
    return build_request([OP_GET_VCP, vcp])


def build_set_vcp(vcp: int, value: int) -> bytes:
    if not 0 <= vcp <= 0xFF:
        raise ValueError("VCP code must be in 0x00..0xFF")
    if not 0 <= value <= 0xFFFF:
        raise ValueError("VCP value must be in 0..65535")
    return build_request([OP_SET_VCP, vcp, (value >> 8) & 0xFF, value & 0xFF])


def build_capabilities_request(offset: int = 0) -> bytes:
    if not 0 <= offset <= 0xFFFF:
        raise ValueError("capabilities offset must be in 0..65535")
    return build_request(
        [OP_CAPABILITIES_REQUEST, (offset >> 8) & 0xFF, offset & 0xFF]
    )


def build_save_settings() -> bytes:
    return build_request([OP_SAVE_SETTINGS])


def build_table_read_request(vcp: int, offset: int = 0) -> bytes:
    if not 0 <= vcp <= 0xFF:
        raise ValueError("VCP code must be in 0x00..0xFF")
    if not 0 <= offset <= 0xFFFF:
        raise ValueError("table offset must be in 0..65535")
    return build_request(
        [OP_TABLE_READ_REQUEST, vcp, (offset >> 8) & 0xFF, offset & 0xFF]
    )


@dataclass(frozen=True)
class ResponseFrame:
    opcode: int
    payload: bytes
    raw: bytes  # normalized frame (quirk removed, no trailing padding)


def _strip_double_6e(raw: bytes) -> bytes:
    if len(raw) > 4 and raw[0] == DISPLAY_ADDR and raw[1] == DISPLAY_ADDR:
        return raw[1:]
    return raw


def parse_frame(raw: bytes) -> ResponseFrame:
    """Validate and split a raw display response frame."""
    data = bytes(raw)
    if not data or not any(data):
        raise NoResponseError("display returned an empty/all-zero response")

    data = _strip_double_6e(data)

    if len(data) < 3:
        raise ProtocolError(f"response too short: {data.hex(' ')}")
    if data[0] != DISPLAY_ADDR:
        raise ProtocolError(
            f"unexpected response address 0x{data[0]:02X}: {data.hex(' ')}"
        )

    length_byte = data[1]
    data_ct = length_byte & 0x7F
    if data_ct == 0:
        raise NoResponseError("display returned a DDC null message")
    if data_ct > MAX_RESPONSE_DATA:
        raise ProtocolError(f"invalid response data length {data_ct}")

    frame_len = 3 + data_ct  # addr + len + opcode + payload(data_ct-1) + checksum
    if len(data) < frame_len:
        raise ProtocolError(
            f"truncated response: expected {frame_len} bytes, got {len(data)}"
        )

    frame = data[:frame_len]
    expected = response_checksum(frame[:-1])
    actual = frame[-1]
    if expected != actual:
        raise ProtocolError(
            f"bad response checksum (expected 0x{expected:02X}, got 0x{actual:02X}): "
            f"{frame.hex(' ')}"
        )

    return ResponseFrame(opcode=frame[2], payload=frame[3:-1], raw=frame)


@dataclass(frozen=True)
class VcpResponse:
    """Parsed reply to a Get VCP Feature request."""

    vcp: int
    result_code: int
    typecode: int
    mh: int
    ml: int
    sh: int
    sl: int
    raw: bytes

    @property
    def supported(self) -> bool:
        return self.result_code == 0

    @property
    def max_value(self) -> int:
        return (self.mh << 8) | self.ml

    @property
    def current_value(self) -> int:
        return (self.sh << 8) | self.sl

    @property
    def is_momentary(self) -> bool:
        return self.typecode == 1


def parse_vcp_response(raw: bytes, expected_vcp: int | None = None) -> VcpResponse:
    frame = parse_frame(raw)
    if frame.opcode != OP_GET_VCP_REPLY:
        raise ProtocolError(
            f"unexpected reply opcode 0x{frame.opcode:02X} for Get VCP"
        )
    if len(frame.payload) != 7:
        raise ProtocolError(
            f"invalid Get VCP payload length {len(frame.payload)}: {frame.raw.hex(' ')}"
        )
    result, vcp, typecode, mh, ml, sh, sl = frame.payload
    if result not in (0, 1):
        raise ProtocolError(f"invalid Get VCP result code 0x{result:02X}")
    if expected_vcp is not None and vcp != expected_vcp:
        raise ProtocolError(
            f"reply is for VCP 0x{vcp:02X}, expected 0x{expected_vcp:02X}"
        )
    if result == 1:
        # Unsupported VCP reply. The remaining bytes are firmware-dependent;
        # normalize them so callers cannot mistake stale data for real values.
        typecode = mh = ml = sh = sl = 0
    return VcpResponse(
        vcp=vcp,
        result_code=result,
        typecode=typecode,
        mh=mh,
        ml=ml,
        sh=sh,
        sl=sl,
        raw=frame.raw,
    )


@dataclass(frozen=True)
class CapabilitiesFragment:
    offset: int
    text: bytes
    raw: bytes


def parse_capabilities_fragment(
    raw: bytes, expected_offset: int | None = None
) -> CapabilitiesFragment:
    frame = parse_frame(raw)
    if frame.opcode != OP_CAPABILITIES_REPLY:
        raise ProtocolError(
            f"unexpected reply opcode 0x{frame.opcode:02X} for capabilities"
        )
    if len(frame.payload) < 2:
        raise ProtocolError(
            f"capabilities fragment too short: {frame.raw.hex(' ')}"
        )
    offset = (frame.payload[0] << 8) | frame.payload[1]
    if expected_offset is not None and offset != expected_offset:
        raise ProtocolError(
            f"capabilities fragment offset {offset}, expected {expected_offset}"
        )
    return CapabilitiesFragment(offset=offset, text=frame.payload[2:], raw=frame.raw)


def format_hex(data: bytes) -> str:
    return " ".join(f"{b:02x}" for b in data)
