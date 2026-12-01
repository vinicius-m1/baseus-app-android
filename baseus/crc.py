"""CRC framing for the Baseus Bass BP1 Ultra (firmware 1.0.26).

Ported from ``baseus-desktop/crates/baseus-protocol/src/framing.rs`` (module ``crc``).
The framing is identical over BLE GATT and Classic SPP, and every byte sequence used
in the tests below was captured from the official Baseus app (Android HCI snoop) and
replayed over BLE from a PC against a physical unit.

Wire layout (app -> device), total length is ``HEADER_LEN + body + CRC_LEN``::

    78 9C | LEN (u16 BE, whole frame) | 02 | KIND | N | CMD PAYLOAD... (N bytes) | CRC (u16 BE)

``CRC`` is CRC16/MODBUS over every byte before it.  ``KIND`` is
[`Kind.READ`][baseus.crc.Kind.READ] or [`Kind.WRITE`][baseus.crc.Kind.WRITE] on
app -> device frames; device -> app frames always carry ``0x01``.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "MAGIC",
    "HEADER_LEN",
    "CRC_LEN",
    "Kind",
    "Frame",
    "FrameError",
    "TooShort",
    "BadCrcMagic",
    "LengthMismatch",
    "BadChecksum",
    "crc16_modbus",
    "encode",
    "decode",
    "detect",
]

MAGIC = b"\x78\x9c"
"""Magic bytes that start every BP1 Ultra frame."""

# Magic (2) + length (2) + ``02`` + kind + N.
HEADER_LEN = 7
CRC_LEN = 2


class FrameError(Exception):
    """A raw notification could not be decoded."""


class TooShort(FrameError):
    """The buffer is shorter than the shortest possible frame."""

    def __init__(self, need: int, got: int) -> None:
        super().__init__(f"buffer too short: need at least {need} bytes, got {got}")
        self.need = need
        self.got = got


class BadCrcMagic(FrameError):
    """The frame does not start with ``78 9C``."""

    def __init__(self, got: bytes) -> None:
        super().__init__(f"bad magic bytes: expected 78 9c, got {got.hex()}")
        self.got = got


class LengthMismatch(FrameError):
    """The length fields disagree with the actual buffer length."""

    def __init__(self, declared: int, actual: int) -> None:
        super().__init__(f"length mismatch: header declares {declared} bytes, frame has {actual}")
        self.declared = declared
        self.actual = actual


class BadChecksum(FrameError):
    """The carried CRC does not match the computed one."""

    def __init__(self, computed: int, carried: int) -> None:
        super().__init__(f"checksum mismatch: computed {computed:#06x}, frame carries {carried:#06x}")
        self.computed = computed
        self.carried = carried


class Kind:
    """Request kind carried in byte 5 of an app -> device frame."""

    #: Query: the device answers with the state opcode.
    READ = 0x01
    #: Set: the device acks with ``<cmd> 01``, then usually reports the new state.
    WRITE = 0x03


@dataclass(frozen=True)
class Frame:
    """A decoded frame: an opcode plus its payload, envelope stripped."""

    cmd: int
    payload: bytes


def crc16_modbus(data: bytes) -> int:
    """CRC16/MODBUS: reflected polynomial 0xA001, initial value 0xFFFF."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def encode(kind: int, cmd: int, payload: bytes = b"") -> bytes:
    """Build an app -> device frame."""
    body_len = 1 + len(payload)
    total = HEADER_LEN + body_len + CRC_LEN
    out = bytearray()
    out += MAGIC
    out += total.to_bytes(2, "big")
    out += bytes((0x02, kind, body_len, cmd))
    out += payload
    out += crc16_modbus(out).to_bytes(2, "big")
    return bytes(out)


def detect(buf: bytes) -> bool:
    """Whether ``buf`` starts with the CRC envelope magic."""
    return buf[:2] == MAGIC


def decode(buf: bytes) -> Frame:
    """Validate a frame (magic, both length fields, checksum) and extract opcode + payload."""
    minimum = HEADER_LEN + 1 + CRC_LEN
    if len(buf) < minimum:
        raise TooShort(need=minimum, got=len(buf))
    if buf[:2] != MAGIC:
        raise BadCrcMagic(got=bytes(buf[:2]))
    declared = int.from_bytes(buf[2:4], "big")
    if declared != len(buf):
        raise LengthMismatch(declared=declared, actual=len(buf))
    body_len = buf[6]
    if body_len == 0 or HEADER_LEN + body_len + CRC_LEN != len(buf):
        raise LengthMismatch(
            declared=HEADER_LEN + body_len + CRC_LEN,
            actual=len(buf),
        )
    carried = int.from_bytes(buf[-2:], "big")
    computed = crc16_modbus(buf[:-2])
    if computed != carried:
        raise BadChecksum(computed=computed, carried=carried)
    return Frame(cmd=buf[HEADER_LEN], payload=buf[HEADER_LEN + 1 : -CRC_LEN])