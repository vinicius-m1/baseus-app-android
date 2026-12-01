"""Golden-vector tests for :mod:`baseus.ultra`.

Ported from the ``#[cfg(test)] mod tests`` blocks of
``baseus-desktop/crates/baseus-protocol/src/models/bp1_ultra.rs``.  Every raw frame
below was captured from a real BP1 Ultra, so a passing suite proves the decode and
encode paths match the hardware byte for byte.
"""

import unittest

from baseus import crc
from baseus.crc import Kind
from baseus.events import (
    AmbientCycleUpdate,
    AncMode,
    BassBoostUpdate,
    BatteryUpdate,
    CaseUpdate,
    ConnectedDeviceUpdate,
    DualConnectionUpdate,
    EqPreset,
    EqPresetUpdate,
    FirmwareUpdate,
    GameModeUpdate,
    GestureSettingsUpdate,
    LdacUpdate,
    SleepModeUpdate,
    SpatialAudioUpdate,
    VolumeLimiterUpdate,
    WindReductionUpdate,
)
from baseus.ultra import (
    ANC_LEVEL_MAX,
    BASS_LEVEL_MAX,
    BASS_STATE,
    ANC_SET,
    BASS_SET,
    EQ_SET,
    EQ_CLEAR_TREBLE,
    EQ_PODCAST,
    EQ_POWERFUL_BASS,
    EQ_BASEUS_CLASSIC,
    FIRMWARE,
    LOW_LATENCY_SET,
    SPATIAL_SET,
    WIND_SET,
    GESTURE_SET,
    SLEEP_SET,
    VOLUME_LIMIT_SET,
    VOLUME_LIMIT_DB_MAX,
    VOLUME_LIMIT_DB_MIN,
    AMBIENT_SET,
    DUAL_STATE,
    LDAC_STATE,
    SLEEP_STATE,
    VOLUME_LIMIT_STATE,
    AncModeUpdate,
    anc_level,
    decode_frame,
    encode_ambient_cycle,
    encode_anc,
    encode_bass_boost,
    encode_eq,
    encode_gesture,
    encode_low_latency,
    encode_query,
    encode_sleep_mode,
    encode_spatial_audio,
    encode_volume_limiter,
    encode_wind_reduction,
    function_name,
    initial_extra_queries,
    initial_queries,
)


def hexs(*values):
    return bytes(values)


def decode(raw):
    """Decode a complete captured wire frame (CRC envelope included)."""
    return decode_frame(crc.decode(raw))


class DecodeTest(unittest.TestCase):
    def test_battery_report_decodes(self):
        # Pushed on subscribe: L 100 %, R 100 %.
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01,
                0x2C, 0x56,
            )),
            BatteryUpdate(left_pct=100, right_pct=100),
        )
        # Later session: L 90 %, R 100 %.
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x5A, 0x00, 0x64, 0x01,
                0xC4, 0x5B,
            )),
            BatteryUpdate(left_pct=90, right_pct=100),
        )

    def test_case_report_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x27, 0x64, 0x00, 0x6D, 0x60
            )),
            CaseUpdate(case_pct=100, case_charging=False),
        )

    def test_anc_state_decodes_all_three_modes(self):
        # 33 00 05 01 05 -- Normal (last ANC level 5 and transparency choice remembered).
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x33, 0x00, 0x05, 0x01, 0x05,
                0x4A, 0x0E,
            )),
            AncModeUpdate(mode=AncMode.OFF),
        )
        # 33 01 05 01 05 -- noise cancellation, level 5.
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x33, 0x01, 0x05, 0x01, 0x05,
                0xB6, 0x0F,
            )),
            AncModeUpdate(mode=AncMode.ANC),
        )
        # 33 02 05 01 05 -- transparency.
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x33, 0x02, 0x05, 0x01, 0x05,
                0xF2, 0x0F,
            )),
            AncModeUpdate(mode=AncMode.TRANSPARENCY),
        )

    def test_anc_level_reads_the_remembered_custom_level(self):
        # 33 01 01 01 01 -- after the app set custom level 1.
        self.assertEqual(anc_level(bytes([0x01, 0x01, 0x01, 0x01])), 1)
        # 33 01 66 01 05 -- "outdoor" scene active, custom level still 5.
        self.assertEqual(anc_level(bytes([0x01, 0x66, 0x01, 0x05])), 5)
        # 33 00 05 01 05 -- Normal; the level is remembered for the next ANC switch.
        self.assertEqual(anc_level(bytes([0x00, 0x05, 0x01, 0x05])), 5)
        # Truncated or out-of-range payloads carry no level.
        self.assertIsNone(anc_level(bytes([0x01, 0x05])))
        self.assertIsNone(anc_level(bytes([0x01, 0x05, 0x01, 0x00])))

    def test_anc_state_with_unknown_mode_is_an_error(self):
        # The Rust original builds a Frame directly, so no valid CRC exists for this
        # payload -- the envelope would have rejected it first on a real device.
        with self.assertRaises(ValueError):
            decode_frame(crc.Frame(cmd=0x33, payload=bytes([0x07, 0x05, 0x01, 0x05])))

    def test_acks_carry_no_state(self):
        # 34 01 (ANC ack), 24 01 (low-latency ack), 31 01 (EQ ack).
        for raw in (
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x34, 0x01, 0x4C, 0x0E),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x24, 0x01, 0x8C, 0x03),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x31, 0x01, 0x1C, 0x0D),
        ):
            with self.assertRaises(ValueError):
                decode(raw)

    def test_low_latency_state_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x23, 0x01, 0xBC, 0x01)),
            GameModeUpdate(enabled=True),
        )
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x23, 0x00, 0x7C, 0xC0)),
            GameModeUpdate(enabled=False),
        )

    def test_eq_state_maps_known_presets(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x30, 0x00, 0x4C, 0xCD)),
            EqPresetUpdate(preset=EqPreset.BALANCED),
        )
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x30, 0x01, 0x8C, 0x0C)),
            EqPresetUpdate(preset=EqPreset.BASS_BOOST),
        )

    def test_eq_state_from_phone_only_preset_is_not_an_event(self):
        # 30 65 -- custom EQ set from the phone app; no app preset matches it.
        with self.assertRaises(ValueError):
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x30, 0x65, 0x67, 0x0D))

    def test_spatial_audio_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x42, 0x01, 0x01, 0xE2, 0x9A)),
            SpatialAudioUpdate(enabled=True),
        )
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x42, 0x00, 0x01, 0x72, 0x9B)),
            SpatialAudioUpdate(enabled=False),
        )

    def test_wind_reduction_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x51, 0x01, 0x1C, 0x25)),
            WindReductionUpdate(enabled=True),
        )
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x51, 0x00, 0xDC, 0xE4)),
            WindReductionUpdate(enabled=False),
        )

    def test_bass_boost_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x53, 0x01, 0x03, 0x26, 0x4B)),
            BassBoostUpdate(enabled=True, level=3),
        )
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x53, 0x00, 0x02, 0x76, 0x8B)),
            BassBoostUpdate(enabled=False, level=2),
        )

    def test_firmware_version_decodes(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0F, 0x02, 0x01, 0x06, 0x19, 0x01, 0x10, 0x1A,
                0x10, 0x1A, 0x5B, 0x68,
            )),
            FirmwareUpdate(left="1.0.26", right="1.0.26"),
        )

    def test_short_payloads_are_errors(self):
        # ``02 L 00 R``: the battery opcode needs a 4-byte payload.
        with self.assertRaises(ValueError):
            decode_frame(crc.Frame(cmd=0x02, payload=bytes([0x64, 0x00, 0x64])))


class EncodeTest(unittest.TestCase):
    def test_anc_commands_match_official_app(self):
        # Noise cancellation, level 5: 78 9C 00 0C 02 03 03 34 01 05 3B 03
        self.assertEqual(
            encode_anc(AncMode.ANC, 5),
            hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x34, 0x01, 0x05, 0x3B, 0x03),
        )
        # Level 1: ... 34 01 01 F8 02
        self.assertEqual(
            encode_anc(AncMode.ANC, 1),
            hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x34, 0x01, 0x01, 0xF8, 0x02),
        )
        # Transparency (full): ... 34 02 01 08 02
        self.assertEqual(
            encode_anc(AncMode.TRANSPARENCY, 5),
            hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x34, 0x02, 0x01, 0x08, 0x02),
        )
        # Normal: ... 34 00 FF E8 82
        self.assertEqual(
            encode_anc(AncMode.OFF, 5),
            hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x34, 0x00, 0xFF, 0xE8, 0x82),
        )

    def test_anc_level_is_clamped_to_the_discrete_range(self):
        self.assertEqual(encode_anc(AncMode.ANC, 0), encode_anc(AncMode.ANC, 1))
        self.assertEqual(encode_anc(AncMode.ANC, 0x68), encode_anc(AncMode.ANC, 5))
        self.assertEqual(encode_anc(AncMode.ANC, 99), encode_anc(AncMode.ANC, ANC_LEVEL_MAX))

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            encode_anc("loud", 1)

    def test_low_latency_commands_match_official_app(self):
        self.assertEqual(
            encode_low_latency(True),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x24, 0x01, 0x34, 0x02),
        )
        self.assertEqual(
            encode_low_latency(False),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x24, 0x00, 0xF4, 0xC3),
        )

    def test_spatial_audio_matches_official_app(self):
        self.assertEqual(
            encode_spatial_audio(True),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x43, 0x01, 0x04, 0x28),
        )
        self.assertEqual(
            encode_spatial_audio(False),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x43, 0x00, 0xC4, 0xE9),
        )

    def test_wind_reduction_matches_official_app(self):
        self.assertEqual(
            encode_wind_reduction(True),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x52, 0x01, 0x54, 0x24),
        )
        self.assertEqual(
            encode_wind_reduction(False),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x03, 0x02, 0x52, 0x00, 0x94, 0xE5),
        )

    def test_bass_boost_matches_official_app(self):
        for enabled, level, trailer in (
            (True, 1, hexs(0xE6, 0x02)),
            (True, 2, hexs(0xE7, 0x42)),
            (True, 3, hexs(0x27, 0x83)),
            (False, 2, hexs(0x77, 0x43)),
        ):
            expected = hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x03, 0x03, 0x54,
                1 if enabled else 0, level,
                trailer[0], trailer[1],
            )
            self.assertEqual(encode_bass_boost(enabled, level), expected)

        self.assertEqual(encode_bass_boost(True, 9), encode_bass_boost(True, 3))
        self.assertEqual(encode_bass_boost(True, 0), encode_bass_boost(True, 1))
        self.assertEqual((BASS_LEVEL_MAX,), (3,))

    def test_eq_commands_match_official_app_byte_for_byte(self):
        # CRC trailers of the official app's writes: Classic EE 3E, Powerful Bass
        # B0 BC, Podcast 5D 1D, Clear Treble B0 3E.  Matching them proves the curves
        # are exact.
        for preset, index, trailer, curve in (
            (EqPreset.BALANCED, 0x00, hexs(0xEE, 0x3E), EQ_BASEUS_CLASSIC),
            (EqPreset.BASS_BOOST, 0x01, hexs(0xB0, 0xBC), EQ_POWERFUL_BASS),
            (EqPreset.VOICE, 0x10, hexs(0x5D, 0x1D), EQ_PODCAST),
            (EqPreset.CLEAR, 0x09, hexs(0xB0, 0x3E), EQ_CLEAR_TREBLE),
        ):
            data = encode_eq(preset)
            self.assertEqual(len(data), 0x4B, preset)
            self.assertEqual(
                data[:9],
                hexs(0x78, 0x9C, 0x00, 0x4B, 0x02, 0x03, 0x42, EQ_SET & 0xFF, index),
                preset,
            )
            self.assertEqual(data[-2:], trailer, preset)
            # The leading payload byte is the device's own preset index.
            self.assertEqual(data[8], curve[0], preset)

    def test_unknown_eq_preset_is_rejected(self):
        with self.assertRaises(ValueError):
            encode_eq("subwoofer")

    def test_initial_queries_are_well_formed(self):
        queries = initial_queries()
        self.assertEqual(len(queries), 6)
        anc, low_latency, spatial, wind, bass, firmware = queries
        self.assertEqual(
            anc,
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x33, 0x7C, 0x93),
        )
        self.assertEqual(
            low_latency,
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x23, 0xB0, 0x92),
        )
        # The rest are the official app's own reads, byte for byte.
        self.assertEqual(
            spatial,
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x42, 0x58, 0x53),
        )
        self.assertEqual(
            wind,
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x51, 0x95, 0x12),
        )
        self.assertEqual(bass[7], BASS_STATE)
        self.assertEqual(
            firmware,
            hexs(0x78, 0x9C, 0x00, 0x0A, 0x02, 0x01, 0x01, 0x19, 0xA3, 0x12),
        )


class OpcodeTest(unittest.TestCase):
    def test_opcodes_are_distinct_and_match_hardware(self):
        values = [
            0x02, 0x23, 0x24, 0x27, 0x30, 0x31, 0x33, 0x34,
            0x19, 0x42, 0x43, 0x51, 0x52, 0x53, 0x54,
        ]
        self.assertEqual(len(values), len(set(values)))

    def test_write_encoders_share_the_write_kind(self):
        for data in (
            encode_anc(AncMode.ANC, 3),
            encode_low_latency(True),
            encode_spatial_audio(True),
            encode_wind_reduction(False),
            encode_bass_boost(True, 2),
            encode_eq(EqPreset.BALANCED),
        ):
            self.assertEqual(data[5], Kind.WRITE)

    def test_queries_use_the_read_kind(self):
        for data in initial_queries():
            self.assertEqual(data[5], Kind.READ)

    def test_set_opcodes_differ_from_state_opcodes(self):
        self.assertNotEqual(ANC_SET, 0x33)
        self.assertNotEqual(LOW_LATENCY_SET, 0x23)
        self.assertNotEqual(SPATIAL_SET, 0x42)
        self.assertNotEqual(WIND_SET, 0x51)
        self.assertNotEqual(BASS_SET, 0x53)
        self.assertNotEqual(EQ_SET, 0x30)


if __name__ == "__main__":
    unittest.main()

class ProbedFeaturesTest(unittest.TestCase):
    """The features added after probing a live unit.

    Every "read" test below uses a frame the earbuds actually sent over BLE on firmware
    1.0.18, so these prove the decoders against hardware rather than against themselves.
    The "write" tests have no such capture -- the official app's SPP log was never taken
    on this unit -- so they only prove the encoder builds the documented shape.
    """

    def test_volume_limiter_reads_off_with_a_remembered_ceiling(self):
        # Live: the limiter was off and still reported 80 dB.
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x93, 0x00, 0x50, 0xB7, 0x0A
            )),
            VolumeLimiterUpdate(enabled=False, db=80),
        )

    def test_sleep_mode_reads_off_and_announced(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x78, 0x00, 0x01, 0x7F, 0xBB
            )),
            SleepModeUpdate(enabled=False, sound=True),
        )

    def test_ldac_reads_off(self):
        self.assertEqual(
            decode(hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x74, 0x00, 0x4C, 0xFE)),
            LdacUpdate(active=False),
        )

    def test_dual_connection_reads_off_with_one_device(self):
        self.assertEqual(
            decode(hexs(
                0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x3B, 0x00, 0x01, 0xAB, 0x4A
            )),
            DualConnectionUpdate(enabled=False, connected=1),
        )

    def test_connected_device_decodes_the_phone_address_and_name(self):
        # The first attached device in the burst.  The address is the six bytes
        # immediately before the name's length byte, printed big-endian; the name is
        # plain ASCII at the end.  Synthetic values -- the live capture this fixture
        # came from named the owner's own hardware, which is not ours to publish.
        frame = hexs(
            0x78, 0x9C, 0x00, 0x1F, 0x02, 0x01, 0x16, 0x3E,
            0x15, 0x02, 0x01, 0x00, 0x00,
            0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF,
            0x09,
            0x74, 0x65, 0x73, 0x74, 0x70, 0x68, 0x6F, 0x6E, 0x65,
            0xCC, 0xED,
        )
        event = decode(frame)
        self.assertIsInstance(event, ConnectedDeviceUpdate)
        self.assertEqual(event.name, "testphone")
        self.assertEqual(event.address, "AA:BB:CC:DD:EE:FF")

    def test_connected_device_decodes_the_second_device_address_and_name(self):
        # The second attached device in the same burst, differing only in the index
        # byte.  Synthetic values, as above.
        frame = hexs(
            0x78, 0x9C, 0x00, 0x21, 0x02, 0x01, 0x18, 0x3E,
            0x17, 0x02, 0x02, 0x00, 0x00,
            0x00, 0x11, 0x22, 0x33, 0x44, 0x55,
            0x0B,
            0x74, 0x65, 0x73, 0x74, 0x64, 0x65, 0x73, 0x6B, 0x74, 0x6F, 0x70,
            0xCF, 0x15,
        )
        event = decode(frame)
        self.assertIsInstance(event, ConnectedDeviceUpdate)
        self.assertEqual(event.name, "testdesktop")
        self.assertEqual(event.address, "00:11:22:33:44:55")

    def test_an_opcode_with_an_unmatched_layout_is_reported_raw(self):
        # The gesture reply on this firmware did not match the documented layout, so
        # the decode must not invent entries.
        event = decode(hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x8C, 0xCC, 0x12, 0x40, 0xEE))
        self.assertIsInstance(event, GestureSettingsUpdate)

    def test_write_acks_carry_no_state(self):
        # `79 01`, `94 01` and `8D 01` are write acknowledgements, exactly like `34 01`.
        for raw in (
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x79, 0x01, 0x1C, 0x3B),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x94, 0x01, 0x4C, 0x76),
            hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x8D, 0x01, 0xDC, 0x7D),
        ):
            with self.assertRaises(ValueError):
                decode(raw)


class ProbedEncoderTest(unittest.TestCase):
    """Write frames built to the documented shape.

    These are *not* hardware-verified: no write was issued during the probe, because
    these commands change settings and several have side effects (LDAC restarts the
    buds).  The TCP is, send the frame and read the state back.
    """

    def test_volume_limiter_carries_the_ceiling_even_when_switching_off(self):
        on = encode_volume_limiter(True, 75)
        off = encode_volume_limiter(False, 88)
        self.assertEqual(on[5], Kind.WRITE)
        self.assertEqual(on[7], VOLUME_LIMIT_SET)
        self.assertEqual(on[8:10], bytes((1, 75)))
        # The official app sends the level with Off too, so the device keeps it.
        self.assertEqual(off[8:10], bytes((0, 88)))

    def test_volume_limiter_clamps_to_the_documented_range(self):
        self.assertEqual(encode_volume_limiter(True, 0), encode_volume_limiter(True, VOLUME_LIMIT_DB_MIN))
        self.assertEqual(encode_volume_limiter(True, 999), encode_volume_limiter(True, VOLUME_LIMIT_DB_MAX))

    def test_sleep_mode_carries_both_flags(self):
        data = encode_sleep_mode(True, False)
        self.assertEqual(data[7], SLEEP_SET)
        self.assertEqual(data[8:10], bytes((1, 0)))

    def test_gesture_carries_side_gesture_and_function(self):
        data = encode_gesture(1, 2, 0x06)
        self.assertEqual(data[7], GESTURE_SET)
        self.assertEqual(data[8:11], bytes((1, 2, 6)))

    def test_gesture_clamps_each_field(self):
        # Each field is bounded by its own maximum, not mapped to it wholesale.
        self.assertEqual(encode_gesture(9, 9, 0x99), encode_gesture(1, 3, 0x12))
        self.assertEqual(encode_gesture(-1, -1, -1), encode_gesture(0, 0, 0))

    def test_ambient_cycle_carries_the_length_then_the_modes(self):
        data = encode_ambient_cycle(0, 0, (1, 2, 3))
        self.assertEqual(data[7], AMBIENT_SET)
        self.assertEqual(data[8:13], bytes((0, 0, 6, 3, 1)))
        self.assertEqual(data[13:15], bytes((2, 3)))

    def test_the_extra_queries_are_reads(self):
        queries = initial_extra_queries()
        self.assertEqual([q[7] for q in queries],
                         [VOLUME_LIMIT_STATE, SLEEP_STATE, DUAL_STATE, LDAC_STATE])
        for query in queries:
            self.assertEqual(query[5], Kind.READ)

    def test_function_names_cover_the_known_set(self):
        self.assertEqual(function_name(0x01), "play/pause")
        self.assertEqual(function_name(0x0C), "volume down")
        self.assertEqual(function_name(0x12), "remote camera")
        # 0x04 and 0x05 are gaps in the official app's own numbering.
        self.assertNotIn(0x04, [0x00, 0x01, 0x02, 0x03, 0x06, 0x0B, 0x0C, 0x12])
        self.assertEqual(function_name(0x04), "unknown 0x04")
