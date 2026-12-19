"""Exception hierarchy for RikOSD."""

from __future__ import annotations


class RikosdError(Exception):
    """Base class for all RikOSD errors."""


class ConfigError(RikosdError):
    """Invalid configuration file or value."""


class DdcError(RikosdError):
    """Base class for DDC/CI errors."""


class TransportError(DdcError):
    """Low-level I2C transport failure (NACK, EIO, missing device...)."""

    def __init__(self, message: str, errno: int | None = None):
        super().__init__(message)
        self.errno = errno


class PermissionDeniedError(TransportError):
    """The process is not allowed to open the I2C device node."""


class ProtocolError(DdcError):
    """A DDC/CI frame was malformed (bad checksum, length, opcode...)."""


class NoResponseError(DdcError):
    """The display returned nothing, zeros, or a DDC null message."""


class UnsupportedFeatureError(DdcError):
    """The display reports the requested VCP code as unsupported."""

    def __init__(self, vcp: int):
        super().__init__(f"VCP code 0x{vcp:02X} is not supported by the display")
        self.vcp = vcp


class VerificationError(DdcError):
    """A write did not read back as the requested value."""


class MonitorNotFoundError(DdcError):
    """No DDC/CI-capable display could be found."""


class SafetyError(RikosdError):
    """Refused to write a dangerous or unknown control without --force."""
