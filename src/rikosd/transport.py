"""I2C transports for DDC/CI (Linux i2c-dev ioctl, plus a mock for tests)."""

from __future__ import annotations

import ctypes
import errno
import os
from typing import Protocol

from .errors import PermissionDeniedError, TransportError
from .protocol import DDC_I2C_ADDR

I2C_RDWR = 0x0707
I2C_M_RD = 0x0001

_libc = ctypes.CDLL(None, use_errno=True)


class _I2CMsg(ctypes.Structure):
    _fields_ = [
        ("addr", ctypes.c_uint16),
        ("flags", ctypes.c_uint16),
        ("len", ctypes.c_uint16),
        ("buf", ctypes.POINTER(ctypes.c_uint8)),
    ]


class _I2CRdwr(ctypes.Structure):
    _fields_ = [
        ("msgs", ctypes.POINTER(_I2CMsg)),
        ("nmsgs", ctypes.c_uint32),
    ]


class Transport(Protocol):
    def write(self, data: bytes) -> None: ...
    def read(self, length: int) -> bytes: ...
    def close(self) -> None: ...


def permission_hint(bus: int | str) -> str:
    if isinstance(bus, int):
        dev = f"/dev/i2c-{bus}"
    else:
        dev = str(bus)
    return (
        f"Cannot access {dev}: permission denied.\n"
        "Grant access persistently with: sudo scripts/install-udev.sh\n"
        "Or temporarily with: sudo chmod a+rw /dev/i2c-*"
    )


class I2CTransport:
    """DDC/CI transport over Linux /dev/i2c-N using I2C_RDWR ioctls."""

    def __init__(self, bus: int | str, slave_addr: int = DDC_I2C_ADDR):
        if isinstance(bus, int):
            self.bus: int | None = bus
            self.path = f"/dev/i2c-{bus}"
        else:
            self.path = str(bus)
            self.bus = None
            if self.path.startswith("/dev/i2c-"):
                try:
                    self.bus = int(self.path.rsplit("-", 1)[1])
                except ValueError:
                    pass
        self.slave_addr = slave_addr
        self._fd: int | None = None
        self._open()

    def _open(self) -> None:
        try:
            self._fd = os.open(self.path, os.O_RDWR)
        except PermissionError as exc:
            raise PermissionDeniedError(permission_hint(self.path), errno.EACCES) from exc
        except FileNotFoundError as exc:
            raise TransportError(f"I2C device {self.path} does not exist", errno.ENOENT) from exc
        except OSError as exc:
            raise TransportError(f"Cannot open {self.path}: {exc.strerror}", exc.errno) from exc

    def _transfer(self, flags: int, data: bytes | list[int]) -> bytes:
        if self._fd is None:
            raise TransportError(f"{self.path} is closed")
        buf = (ctypes.c_uint8 * len(data))(*data)
        msg = _I2CMsg(
            addr=self.slave_addr,
            flags=flags,
            len=len(data),
            buf=buf,
        )
        rdwr = _I2CRdwr(msgs=ctypes.pointer(msg), nmsgs=1)
        ctypes.set_errno(0)
        rc = _libc.ioctl(self._fd, I2C_RDWR, ctypes.byref(rdwr))
        if rc < 0:
            err = ctypes.get_errno()
            raise TransportError(
                f"I2C transfer failed on {self.path}: {os.strerror(err)}",
                err,
            )
        return bytes(buf)

    def write(self, data: bytes) -> None:
        self._transfer(0, data)

    def read(self, length: int) -> bytes:
        return self._transfer(I2C_M_RD, bytes(length))

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def __del__(self) -> None:  # pragma: no cover - best effort cleanup
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self) -> "I2CTransport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
