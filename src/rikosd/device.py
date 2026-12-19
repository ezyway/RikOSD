"""DDC/CI device layer: transactions, retries, capabilities, VCP reads/writes."""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass
from typing import Callable, TypeVar

from .errors import (
    DdcError,
    NoResponseError,
    ProtocolError,
    TransportError,
    UnsupportedFeatureError,
    VerificationError,
)
from .protocol import (
    CAPS_READ_LEN,
    TIMING_READ_LEN,
    VCP_READ_LEN,
    CapabilitiesFragment,
    TimingReport,
    VcpResponse,
    build_capabilities_request,
    build_get_vcp,
    build_save_settings,
    build_set_vcp,
    build_timing_request,
    format_hex,
    parse_capabilities_fragment,
    parse_timing_report,
    parse_vcp_response,
)

T = TypeVar("T")


@dataclass
class Timing:
    """DDC/CI transaction timing.

    The Riitek monitor needs roughly 200 ms of quiet time after a Set VCP
    request (probably NVRAM save) and transiently answers with zeros/garbage
    if addressed too early, so writes wait `post_write` before verification.
    """

    write_to_read: float = 0.05
    post_read: float = 0.01
    post_write: float = 0.22
    retry_delay: float = 0.05
    max_attempts: int = 3
    verify_attempts: int = 5
    caps_fragment_pause: float = 0.0

    @classmethod
    def instant(cls) -> "Timing":
        return cls(
            write_to_read=0.0,
            post_read=0.0,
            post_write=0.0,
            retry_delay=0.0,
            max_attempts=1,
            verify_attempts=2,
        )


class DdcDevice:
    """Low-level DDC/CI device bound to a Transport."""

    def __init__(
        self,
        transport,
        *,
        bus: int | None = None,
        timing: Timing | None = None,
        debug: bool | None = None,
    ):
        self.transport = transport
        self.bus = bus
        self.timing = timing or Timing()
        if debug is None:
            debug = os.environ.get("RIKOSD_DEBUG", "").lower() in ("1", "true", "yes")
        self.debug = debug
        self._closed = False

    # -- debug helpers -----------------------------------------------------
    def _log(self, direction: str, data: bytes) -> None:
        if self.debug:
            print(f"[ddc] {direction} {format_hex(bytes(data))}", file=sys.stderr)

    # -- low-level transaction --------------------------------------------
    def _transact(
        self,
        request: bytes,
        read_len: int,
        parse_fn: Callable[[bytes], T],
        *,
        attempts: int | None = None,
    ) -> T:
        tries = self.timing.max_attempts if attempts is None else max(1, attempts)
        last_exc: Exception | None = None
        for attempt in range(1, tries + 1):
            try:
                self._log("TX", request)
                self.transport.write(request)
                time.sleep(self.timing.write_to_read)
                raw = self.transport.read(read_len)
                self._log("RX", raw)
                result = parse_fn(raw)
                if self.timing.post_read:
                    time.sleep(self.timing.post_read)
                return result
            except UnsupportedFeatureError:
                raise
            except OSError as exc:
                last_exc = TransportError(f"I2C transfer failed: {exc}", getattr(exc, "errno", None))
            except (TransportError, ProtocolError, NoResponseError) as exc:
                last_exc = exc
            if attempt < tries and self.timing.retry_delay:
                time.sleep(self.timing.retry_delay)
        assert last_exc is not None
        if self.debug:
            print(
                f"[ddc] request 0x{request[2]:02X} failed after {tries} attempt(s): {last_exc}",
                file=sys.stderr,
            )
        raise last_exc

    # -- VCP read ----------------------------------------------------------
    def query_vcp(self, vcp: int, *, attempts: int | None = None) -> VcpResponse:
        """Read a VCP code; returns a response even if the code is unsupported."""
        request = build_get_vcp(vcp)
        return self._transact(
            request,
            VCP_READ_LEN,
            lambda raw: parse_vcp_response(raw, expected_vcp=vcp),
            attempts=attempts,
        )

    def get_vcp(self, vcp: int, *, attempts: int | None = None) -> VcpResponse:
        """Read a supported VCP code, raising UnsupportedFeatureError otherwise."""
        response = self.query_vcp(vcp, attempts=attempts)
        if not response.supported:
            raise UnsupportedFeatureError(vcp)
        return response

    # -- VCP write ---------------------------------------------------------
    def set_vcp(
        self,
        vcp: int,
        value: int,
        *,
        verify: bool = True,
        attempts: int | None = None,
    ) -> VcpResponse | None:
        """Write a VCP value and (by default) verify it by reading back."""
        if not 0 <= value <= 0xFFFF:
            raise ValueError("VCP value must be in 0..65535")
        request = build_set_vcp(vcp, value)
        self._log("TX", request)
        try:
            self.transport.write(request)
        except OSError as exc:
            raise TransportError(
                f"I2C write failed: {exc}", getattr(exc, "errno", None)
            ) from exc

        # The monitor is busy for ~150-250 ms after accepting a Set VCP.
        time.sleep(self.timing.post_write)
        if not verify:
            return None

        verify_tries = self.timing.verify_attempts if attempts is None else max(1, attempts)
        last_exc: Exception | None = None
        last_value: int | None = None
        for attempt in range(1, verify_tries + 1):
            try:
                response = self.query_vcp(vcp, attempts=1)
                if not response.supported:
                    raise UnsupportedFeatureError(vcp)
                last_value = response.current_value
                if last_value == value:
                    return response
            except UnsupportedFeatureError:
                raise
            except (TransportError, ProtocolError, NoResponseError, OSError) as exc:
                last_exc = exc
            if attempt < verify_tries and self.timing.retry_delay:
                time.sleep(self.timing.retry_delay)
        if last_value is not None:
            raise VerificationError(
                f"VCP 0x{vcp:02X} did not accept value {value} "
                f"(read back {last_value})"
            )
        if last_exc is not None:
            raise VerificationError(
                f"VCP 0x{vcp:02X} write could not be verified: {last_exc}"
            )
        raise VerificationError(f"VCP 0x{vcp:02X} write could not be verified")

    # -- capabilities ------------------------------------------------------
    def get_capabilities(
        self, *, attempts: int | None = None, max_len: int = 4096
    ) -> str:
        """Read the MCCS capabilities string using multi-part fragments."""
        chunks: list[bytes] = []
        offset = 0
        for _ in range(64):
            request = build_capabilities_request(offset)
            fragment: CapabilitiesFragment = self._transact(
                request,
                CAPS_READ_LEN,
                lambda raw, off=offset: parse_capabilities_fragment(
                    raw, expected_offset=off
                ),
                attempts=attempts,
            )
            if not fragment.text:
                break
            chunks.append(fragment.text)
            offset += len(fragment.text)
            if offset >= max_len:
                break
            if self.timing.caps_fragment_pause:
                time.sleep(self.timing.caps_fragment_pause)
        return b"".join(chunks).decode("ascii", errors="replace").rstrip("\x00")

    # -- timing ------------------------------------------------------------
    def get_timing(self, *, attempts: int | None = None) -> TimingReport:
        """Query the monitor's live signal timing (DDC/CI opcode 0x07)."""
        request = build_timing_request()
        return self._transact(
            request,
            TIMING_READ_LEN,
            parse_timing_report,
            attempts=attempts,
        )

    # -- misc --------------------------------------------------------------
    def save_settings(self) -> None:
        request = build_save_settings()
        self._log("TX", request)
        try:
            self.transport.write(request)
        except OSError as exc:
            raise TransportError(
                f"I2C write failed: {exc}", getattr(exc, "errno", None)
            ) from exc
        time.sleep(self.timing.post_write)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self.transport.close()
            except Exception:
                pass

    def __enter__(self) -> "DdcDevice":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
