"""Golden-vector tests for :mod:`baseus.crc`.

Ported from the ``#[cfg(test)] mod tests`` blocks of
``baseus-desktop/crates/baseus-protocol/src/framing.rs``.  Every frame below was
captured from a real BP1 Ultra, so a passing test suite proves the ported framing
matches the hardware rather than merely matching itself.
"""

import unittest

from baseus.crc import (
    MAGIC,
    BadChecksum,
    BadCrcMagic,
    Frame,
    Kind,
    LengthMismatch,
    TooShort,
    crc16_modbus,
    decode,
    detect,
    encode,
)


def hexs(*values):
    return bytes(values)


class Crc16Test(unittest.TestCase):
    def test_matches_captured_frames(self):
        # Battery report: 78 9C 00 0E 02 01 05 02 64 00 64 01 | 2C 56
        frame = hexs(
            0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01
        )
        self.assertEqual(crc16_modbus(frame), 0x2C56)
        # Standard CRC16/MODBUS check value.
        self.assertEqual(crc16_modbus(b"123456789"), 0x4B37)


class CrcDecodeTest(unittest.TestCase):
    def test_battery_report(self):
        raw = hexs(
            0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01,
            0x2C, 0x56,
        )
        frame = decode(raw)
        self.assertEqual(frame.cmd, 0x02)
        self.assertEqual(frame.payload, bytes([0x64, 0x00, 0x64, 0x01]))

    def test_single_byte_body(self):
        # Shortest real frame: a bare query, here the official app's ANC state query.
        frame = decode(hexs(
            0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x33, 0x7C, 0x93
        ))
        self.assertEqual(frame.cmd, 0x33)
        self.assertEqual(frame.payload, b"")

    def test_rejects_bad_checksum(self):
        raw = hexs(
            0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01,
            0x2C, 0x57,
        )
        with self.assertRaises(BadChecksum) as caught:
            decode(raw)
        self.assertEqual(caught.exception.computed, 0x2C56)
        self.assertEqual(caught.exception.carried, 0x2C57)

    def test_rejects_length_mismatch(self):
        # Header declares 0x0F bytes but the frame is 14 long (e.g. a truncated PDU).
        raw = hexs(
            0x78, 0x9C, 0x00, 0x0F, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01,
            0x2C, 0x56,
        )
        with self.assertRaises(LengthMismatch) as caught:
            decode(raw)
        self.assertEqual(caught.exception.declared, 15)
        self.assertEqual(caught.exception.actual, 14)

    def test_rejects_bad_magic_and_short_input(self):
        with self.assertRaises(BadCrcMagic) as caught:
            decode(hexs(0xAA, 0x02, 0x64, 0x00, 0x64, 0x01, 0, 0, 0, 0))
        self.assertEqual(caught.exception.got, bytes([0xAA, 0x02]))

        with self.assertRaises(TooShort) as caught:
            decode(hexs(0x78, 0x9C, 0x00))
        self.assertEqual(caught.exception.need, 10)
        self.assertEqual(caught.exception.got, 3)

    def test_detects_by_magic(self):
        self.assertTrue(detect(hexs(0x78, 0x9C, 0x00, 0x0B)))
        self.assertFalse(detect(hexs(0xAA, 0x02, 0x64)))
        self.assertFalse(detect(b""))
        self.assertEqual(MAGIC, b"\x78\x9c")


class CrcEncodeTest(unittest.TestCase):
    def test_matches_official_app_writes(self):
        # ANC on, level 5 -- sent by the Baseus app.
        self.assertEqual(
            encode(Kind.WRITE, 0x34, bytes([0x01, 0x05])),
            hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x34, 0x01, 0x05, 0x3B, 0x03),
        )
        # ANC state query.
        self.assertEqual(
            encode(Kind.READ, 0x33),
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x33, 0x7C, 0x93),
        )

    def test_encode_then_decode_round_trips(self):
        data = encode(Kind.WRITE, 0x24, bytes([0x01]))
        frame = decode(data)
        self.assertEqual(frame.cmd, 0x24)
        self.assertEqual(frame.payload, bytes([0x01]))

    def test_query_with_no_payload_round_trips(self):
        data = encode(Kind.READ, 0x19)
        self.assertEqual(decode(data), Frame(cmd=0x19, payload=b""))


if __name__ == "__main__":
    unittest.main()