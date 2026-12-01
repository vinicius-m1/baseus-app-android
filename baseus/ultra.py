"""Baseus Bass BP1 Ultra (firmware 1.0.26) command and decode layer.

Ported from ``baseus-desktop/crates/baseus-protocol/src/models/bp1_ultra.rs``.  Same
GATT service as the BP1 Pro, but every frame uses the CRC envelope in
[`baseus.crc`][baseus.crc], and several opcodes changed meaning (``0x43`` is spatial
audio here, not EQ).  Every opcode below was captured from the official Baseus app
(Android HCI snoop over SPP) and then replayed over BLE from a PC against a physical
unit.
"""

from __future__ import annotations

from baseus import crc
from baseus.crc import Kind
from baseus.events import (
    AmbientCycleUpdate,
    AncMode,
    AncModeUpdate,
    ConnectedDeviceUpdate,
    DualConnectionUpdate,
    GestureSettingsUpdate,
    LdacUpdate,
    SleepModeUpdate,
    VolumeLimiterUpdate,
    BassBoostUpdate,
    BatteryUpdate,
    CaseUpdate,
    DeviceEvent,
    EqPreset,
    EqPresetUpdate,
    FirmwareUpdate,
    GameModeUpdate,
    SpatialAudioUpdate,
    WindReductionUpdate,
)

__all__ = [
    # opcodes
    "BATTERY",
    "LOW_LATENCY_STATE",
    "LOW_LATENCY_SET",
    "CASE",
    "EQ_STATE",
    "EQ_SET",
    "ANC_STATE",
    "ANC_SET",
    "FIRMWARE",
    "SPATIAL_STATE",
    "SPATIAL_SET",
    "WIND_STATE",
    "WIND_SET",
    "BASS_STATE",
    "BASS_SET",
    # constants
    "MODE_OFF",
    "MODE_ANC",
    "MODE_TRANSPARENCY",
    "PARAM_NONE",
    "TRANSPARENCY_FULL",
    "ANC_LEVEL_MIN",
    "ANC_LEVEL_MAX",
    "BASS_LEVEL_MIN",
    "BASS_LEVEL_MAX",
    "EQ_LABELS",
    # API
    "decode_frame",
    "anc_level",
    "encode_anc",
    "encode_query",
    "encode_eq",
    "encode_low_latency",
    "encode_spatial_audio",
    "encode_wind_reduction",
    "encode_bass_boost",
    "initial_queries",
]

# ---- opcodes ----------------------------------------------------------------

#: Battery report (L/R), also pushed unprompted right after subscribing.
BATTERY = 0x02
#: Low-latency mode state: ``23 ON``.
LOW_LATENCY_STATE = 0x23
#: Set low-latency mode: ``24 ON``, acked with ``24 01``.
LOW_LATENCY_SET = 0x24
#: Case battery report: ``27 PCT CHARGING``.
CASE = 0x27
#: Active EQ preset index: ``30 IDX``.
EQ_STATE = 0x30
#: Apply an EQ curve: ``31 IDX`` + 8 filters, acked with ``31 01``.
EQ_SET = 0x31
#: Noise-control state: ``33 MODE ANC_SELECTION TRANSPARENCY_SELECTION CUSTOM_LEVEL``.
ANC_STATE = 0x33
#: Set noise control: ``34 MODE PARAM``, acked with a flat ``34 01``.
ANC_SET = 0x34
#: Firmware versions: ``19 ?? L_MAJOR_MINOR L_PATCH R_MAJOR_MINOR R_PATCH``.
FIRMWARE = 0x19
#: Spatial audio state: ``42 ON 01``.
SPATIAL_STATE = 0x42
#: Set spatial audio: ``43 ON``, acked with ``43 01``.
SPATIAL_SET = 0x43
#: Wind-noise reduction state: ``51 ON``.
WIND_STATE = 0x51
#: Set wind-noise reduction: ``52 ON``, acked with ``52 01``.
WIND_SET = 0x52
#: Bass boost state: ``53 ON LEVEL``.
BASS_STATE = 0x53
#: Set bass boost: ``54 ON LEVEL``, acked with ``54 01``.
BASS_SET = 0x54
#: Volume limiter state: `93 ON DB`, dB as a decimal byte.
VOLUME_LIMIT_STATE = 0x93
#: Set volume limiter: `94 ON DB`, acked with `94 01`.
VOLUME_LIMIT_SET = 0x94
#: Sleep mode state: `78 ON SOUND`.
SLEEP_STATE = 0x78
#: Set sleep mode: `79 ON SOUND`, acked with `79 01`.
SLEEP_SET = 0x79
#: Gesture assignments state: one frame per side.
GESTURE_STATE = 0x8C
#: Set a gesture: `8D SIDE GESTURE FUNCTION`, acked with `8D 01`.
GESTURE_SET = 0x8D
#: Ambient-sound cycle state: `8E SIDE GESTURE 06 N m1 ... mN`.
AMBIENT_STATE = 0x8E
#: Set the ambient cycle: `8F SIDE GESTURE 06 N m1 ... mN`, acked with `8F 01`.
AMBIENT_SET = 0x8F
#: Dual connection state: `3B ON CONNECTED`.
DUAL_STATE = 0x3B
#: One frame per connected device: address plus a length-prefixed name.
CONNECTED_DEVICES = 0x3E
#: LDAC state: `00` when off, `8E` while streaming.
LDAC_STATE = 0x74

# ---- lookup tables -----------------------------------------------------------

#: `SIDE` byte of the gesture opcodes.
SIDES = ("left", "right")

#: `GESTURE` byte, in the order the device lists them.
GESTURES = ("double tap", "triple tap", "tap and hold", "single tap")

#: Byte -> name for the function a gesture can be bound to.  0x04 and 0x05 are gaps
#: in the official app's own numbering, so they are absent rather than mapped to
#: something plausible.
_FUNCTION_NAMES = {
    0x00: "off",
    0x01: "play/pause",
    0x02: "previous",
    0x03: "next",
    0x06: "ambient cycle",
    0x0B: "volume up",
    0x0C: "volume down",
    0x12: "remote camera",
}

#: Ambient-cycle `m` byte.
AMBIENT_MODES = ("normal", "transparency", "noise cancellation")

#: The volume limiter's dB range, from the values the official app sends (75 .. 100).
VOLUME_LIMIT_DB_MIN = 75
VOLUME_LIMIT_DB_MAX = 100

# ---- noise-control constants ------------------------------------------------

#: ``MODE`` byte of the noise-control opcodes.
MODE_OFF = 0x00
MODE_ANC = 0x01
MODE_TRANSPARENCY = 0x02

#: ``PARAM`` for Off.
PARAM_NONE = 0xFF
#: ``PARAM`` for "full" transparency (``0x02`` is the voice-focused variant).
TRANSPARENCY_FULL = 0x01

#: The app's "Customizable" ANC strength runs over discrete levels 1-5.  The scene
#: presets live above that range (``0x65`` indoor, ``0x66`` outdoor, ``0x67``
#: commuting, ``0x6C`` traveling, ``0x68`` adaptive).
ANC_LEVEL_MIN = 1
ANC_LEVEL_MAX = 5
#: Bass boost levels offered by the official app.
BASS_LEVEL_MIN = 1
BASS_LEVEL_MAX = 3

#: Device-side names of the four EQ presets.
EQ_LABELS = ("Baseus Classic", "Powerful Bass", "Podcast", "Clear Treble")

# ---- EQ curves --------------------------------------------------------------
#: EQ curves for the presets the app exposes, byte for byte as the official app sends
#: them after the ``31`` opcode: the preset index, then 8 filters of four little-endian
#: u16 each (frequency Hz, gain, Q, filter type).  The device does not store curves
#: for these presets -- the app streams the whole curve every time.
EQ_BASEUS_CLASSIC = bytes(
    (
        0x00, 0x68, 0x10, 0x46, 0x00, 0x0A, 0x00, 0x01, 0x00, 0xE0, 0x2E, 0x18, 0x01, 0x0A, 0x00, 0x01,
        0x00, 0x7E, 0x00, 0x46, 0x00, 0x0A, 0x00, 0x01, 0x00, 0x40, 0x01, 0x12, 0x00, 0x06, 0x00, 0x01,
        0x00, 0x28, 0x0A, 0x36, 0x01, 0x08, 0x00, 0x01, 0x00, 0x6C, 0x02, 0x69, 0x00, 0x0A, 0x00, 0x01,
        0x00, 0x70, 0x17, 0xB4, 0x00, 0x10, 0x00, 0x01, 0x00, 0x18, 0x06, 0x8E, 0x00, 0x0A, 0x00, 0x01,
        0x00,
    )
)
EQ_POWERFUL_BASS = bytes(
    (
        0x01, 0x68, 0x10, 0x46, 0x00, 0x0A, 0x00, 0x01, 0x00, 0xE0, 0x2E, 0x18, 0x01, 0x0A, 0x00, 0x01,
        0x00, 0x4C, 0x00, 0xAA, 0x00, 0x08, 0x00, 0x01, 0x00, 0xDC, 0x00, 0x12, 0x00, 0x04, 0x00, 0x01,
        0x00, 0x28, 0x0A, 0x36, 0x01, 0x08, 0x00, 0x01, 0x00, 0x6C, 0x02, 0x55, 0x00, 0x08, 0x00, 0x01,
        0x00, 0x70, 0x17, 0xB4, 0x00, 0x10, 0x00, 0x01, 0x00, 0x18, 0x06, 0x8E, 0x00, 0x0A, 0x00, 0x01,
        0x00,
    )
)
EQ_PODCAST = bytes(
    (
        0x10, 0x68, 0x10, 0x5A, 0x00, 0x0A, 0x00, 0x01, 0x00, 0xE0, 0x2E, 0xC8, 0x00, 0x12, 0x00, 0x01,
        0x00, 0x50, 0x00, 0x78, 0x00, 0x08, 0x00, 0x04, 0x00, 0x40, 0x01, 0x26, 0x00, 0x06, 0x00, 0x01,
        0x00, 0x98, 0x08, 0x2C, 0x01, 0x08, 0x00, 0x01, 0x00, 0x6C, 0x02, 0x69, 0x00, 0x0A, 0x00, 0x01,
        0x00, 0x70, 0x17, 0xB4, 0x00, 0x10, 0x00, 0x01, 0x00, 0xEC, 0x04, 0x8E, 0x00, 0x0A, 0x00, 0x01,
        0x00,
    )
)
EQ_CLEAR_TREBLE = bytes(
    (
        0x09, 0x68, 0x10, 0x46, 0x00, 0x0A, 0x00, 0x01, 0x00, 0xE0, 0x2E, 0x22, 0x01, 0x0A, 0x00, 0x01,
        0x00, 0x7E, 0x00, 0x46, 0x00, 0x0A, 0x00, 0x01, 0x00, 0x40, 0x01, 0x14, 0x00, 0x06, 0x00, 0x01,
        0x00, 0x60, 0x09, 0x40, 0x01, 0x08, 0x00, 0x01, 0x00, 0x6C, 0x02, 0x69, 0x00, 0x0A, 0x00, 0x01,
        0x00, 0x70, 0x17, 0xC8, 0x00, 0x0C, 0x00, 0x01, 0x00, 0x50, 0x05, 0x8E, 0x00, 0x0A, 0x00, 0x01,
        0x00,
    )
)

_EQ_CURVES = {
    EqPreset.BALANCED: EQ_BASEUS_CLASSIC,
    EqPreset.BASS_BOOST: EQ_POWERFUL_BASS,
    EqPreset.VOICE: EQ_PODCAST,
    EqPreset.CLEAR: EQ_CLEAR_TREBLE,
}

#: Preset index -> app preset.  The device reports the active index via ``30 IDX``;
#: indexes outside these four belong to presets only the phone app offers.
_EQ_MAP = (
    (0x00, EqPreset.BALANCED),
    (0x01, EqPreset.BASS_BOOST),
    (0x10, EqPreset.VOICE),
    (0x09, EqPreset.CLEAR),
)

#: The Ultra pushes battery, case and EQ unprompted, but not these.  They are queried
#: right after connecting so the UI shows the real state straight away.
_INITIAL_QUERY_OPCODES = (
    ANC_STATE,
    LOW_LATENCY_STATE,
    SPATIAL_STATE,
    WIND_STATE,
    BASS_STATE,
    FIRMWARE,
)


def _peer_name_length(payload):
    """Find the length byte of the trailing name in a `3E` frame.

    The name is a length-prefixed ASCII string at the very end, so the length byte is
    the one that (a) equals the number of bytes after it and (b) leaves printable ASCII
    behind it.  Scanning rather than assuming a fixed offset is what makes this work on
    both of the frames a live unit sent, whose prefixes differ in length.
    """
    for length in range(1, min(len(payload), 33)):
        start = len(payload) - length - 1
        if start < 1:
            break
        if payload[start] != length:
            continue
        if all(32 <= b < 127 for b in payload[start + 1 :]):
            return length
    return 0


def _peer_name(payload):
    """The connected device's name, as text."""
    length = _peer_name_length(payload)
    return payload[-length:].decode("ascii", "replace") if length else ""


def _peer_address(payload):
    """The connected device's Bluetooth address.

    The six bytes immediately before the name's length byte, printed big-endian.  On a
    live unit these decoded to the phone's own address and to the bonded PC's address,
    which is what pins the layout down.
    """
    length = _peer_name_length(payload)
    start = len(payload) - length - 1 - 6
    if length == 0 or start < 0:
        return ""
    return ":".join(f"{b:02x}" for b in payload[start : start + 6]).upper()


def _decode_gestures(payload):
    """`8C SIDE g f g f g f g f` -> a flat tuple of (side, gesture, function).

    The desktop capture describes this layout; a live unit on firmware 1.0.18 answered
    with a shorter frame, so this decode is unverified against real hardware and the
    entries are reported as-is rather than guessed at.
    """
    if not payload:
        return ()
    side = payload[0] & 0x01
    entries = []
    pairs = payload[1:]
    for index in range(0, min(len(pairs), 8), 2):
        gesture = pairs[index]
        function = pairs[index + 1] if index + 1 < len(pairs) else 0
        entries.append((side, gesture, function))
    return tuple(entries)


def _decode_ambient_cycle(payload):
    """`8E SIDE GESTURE 06 N m1 ... mN` -> the cycle, in order."""
    if len(payload) < 3:
        raise ValueError("payload too short for ambient cycle")
    side, gesture = payload[0], payload[1]
    modes = payload[3:] if len(payload) > 3 else ()
    named = tuple(
        AMBIENT_MODES[m - 1] if 1 <= m <= len(AMBIENT_MODES) else str(m) for m in modes
    )
    return AmbientCycleUpdate(side=side, gesture=gesture, modes=named)


# ---- decode -----------------------------------------------------------------

def _require(opcode: int, payload, need: int) -> bytes:
    if len(payload) < need:
        raise ValueError(f"payload too short for opcode {opcode:#04x}: need {need}, got {len(payload)}")
    return payload


def decode_frame(frame) -> DeviceEvent:
    """Decode a validated frame (opcode + payload) into a device event.

    ``33`` is the authoritative noise-control state; the ``34 01`` ack carries none and
    is ignored, as are the ``24 01`` / ``31 01`` acks -- they all raise ``ValueError``
    as unknown opcodes, exactly as on the desktop.
    """
    cmd = frame.cmd
    payload = frame.payload
    if cmd == BATTERY:
        p = _require(cmd, payload, 4)
        # ``02 L 00 R 01``: bytes 1 and 3 are bud markers, as on the BP1 Pro.
        return BatteryUpdate(left_pct=p[0], right_pct=p[2])
    if cmd == LOW_LATENCY_STATE:
        return GameModeUpdate(enabled=_require(cmd, payload, 1)[0] != 0)
    if cmd == CASE:
        p = _require(cmd, payload, 2)
        return CaseUpdate(case_pct=p[0], case_charging=p[1] != 0)
    if cmd == EQ_STATE:
        idx = _require(cmd, payload, 1)[0]
        for index, preset in _EQ_MAP:
            if index == idx:
                return EqPresetUpdate(preset=preset)
        raise ValueError(f"unknown value {idx:#04x} for opcode {cmd:#04x}")
    if cmd == ANC_STATE:
        p = _require(cmd, payload, 1)
        mode = p[0]
        if mode == MODE_OFF:
            return AncModeUpdate(mode=AncMode.OFF)
        if mode == MODE_ANC:
            return AncModeUpdate(mode=AncMode.ANC)
        if mode == MODE_TRANSPARENCY:
            return AncModeUpdate(mode=AncMode.TRANSPARENCY)
        raise ValueError(f"unknown value {mode:#04x} for opcode {cmd:#04x}")
    if cmd == SPATIAL_STATE:
        return SpatialAudioUpdate(enabled=_require(cmd, payload, 1)[0] != 0)
    if cmd == WIND_STATE:
        return WindReductionUpdate(enabled=_require(cmd, payload, 1)[0] != 0)
    if cmd == BASS_STATE:
        p = _require(cmd, payload, 2)
        return BassBoostUpdate(enabled=p[0] != 0, level=p[1])
    if cmd == FIRMWARE:
        p = _require(cmd, payload, 5)

        def version(major_minor: int, patch: int) -> str:
            return f"{major_minor >> 4}.{major_minor & 0x0F}.{patch}"

        # ``19 01 10 1A 10 1A`` is 1.0.26 on both buds: a major/minor nibble byte, then
        # the patch number.  Which half belongs to which bud is assumed (left first).
        return FirmwareUpdate(left=version(p[1], p[2]), right=version(p[3], p[4]))
    if cmd == VOLUME_LIMIT_STATE:
        # ``93 ON DB``: the dB ceiling is kept while the limiter is off, so `93 00 50`
        # means "off, 80 dB", which is exactly what a live unit reported.
        p = _require(cmd, payload, 2)
        db = p[1] if VOLUME_LIMIT_DB_MIN <= p[1] <= VOLUME_LIMIT_DB_MAX else None
        return VolumeLimiterUpdate(enabled=p[0] != 0, db=db)
    if cmd == SLEEP_STATE:
        # ``78 ON SOUND`` -- answered `78 00 01` (off, announced) on a live unit.
        p = _require(cmd, payload, 1)
        return SleepModeUpdate(enabled=p[0] != 0, sound=len(p) > 1 and p[1] != 0)
    if cmd == LDAC_STATE:
        # ``74 00`` off, ``74 8E`` while streaming.
        p = _require(cmd, payload, 1)
        return LdacUpdate(active=p[0] != 0)
    if cmd == DUAL_STATE:
        # ``3B ON CONNECTED``.
        p = _require(cmd, payload, 2)
        return DualConnectionUpdate(enabled=p[0] != 0, connected=p[1])
    if cmd == CONNECTED_DEVICES:
        return ConnectedDeviceUpdate(address=_peer_address(payload), name=_peer_name(payload))
    if cmd == GESTURE_STATE:
        return GestureSettingsUpdate(entries=_decode_gestures(payload))
    if cmd == AMBIENT_STATE:
        return _decode_ambient_cycle(payload)
    raise ValueError(f"unknown opcode {cmd:#04x}")


def anc_level(payload):
    """Custom ANC strength (1-5) from a ``33`` state payload.

    The device remembers it whatever the active mode or scene, e.g. ``33 01 66 01 05``
    is the "outdoor" scene with the custom level still at 5, and ``33 00 05 01 05`` is
    Normal.  Out-of-range or truncated payloads carry no level.
    """
    if len(payload) < 4:
        return None
    level = payload[3]
    return level if ANC_LEVEL_MIN <= level <= ANC_LEVEL_MAX else None


# ---- encode -----------------------------------------------------------------

def encode_anc(mode: str, level: int) -> bytes:
    """Encode a noise-control command.  ``level`` is the ANC strength (clamped to 1-5)
    and is ignored for Off and Transparency."""
    if mode == AncMode.OFF:
        payload = (MODE_OFF, PARAM_NONE)
    elif mode == AncMode.ANC:
        payload = (MODE_ANC, max(ANC_LEVEL_MIN, min(ANC_LEVEL_MAX, level)))
    elif mode == AncMode.TRANSPARENCY:
        payload = (MODE_TRANSPARENCY, TRANSPARENCY_FULL)
    else:
        raise ValueError(f"unknown anc mode: {mode}")
    return crc.encode(Kind.WRITE, ANC_SET, bytes(payload))


def encode_query(opcode: int) -> bytes:
    """Encode a state query for one of the opcodes (no payload)."""
    return crc.encode(Kind.READ, opcode)


#: The four encoders below have no route: nothing in the UI writes low latency, spatial
#: audio, wind reduction or EQ, because no write for them was ever verified against
#: hardware.  They are kept -- not overlooked -- because they and their golden-vector
#: tests are byte-exact against the official app, which makes this module the protocol
#: spec for the device rather than just the code the UI happens to need.  Delete them
#: together with their tests if the protocol spec is not worth keeping.
def encode_eq(preset: str) -> bytes:
    """Encode an EQ preset change (the full curve, as the official app does)."""
    try:
        curve = _EQ_CURVES[preset]
    except KeyError:
        raise ValueError(f"unknown eq preset: {preset}") from None
    return crc.encode(Kind.WRITE, EQ_SET, curve)


def encode_low_latency(enabled: bool) -> bytes:
    """Encode a low-latency ("game") mode change."""
    return crc.encode(Kind.WRITE, LOW_LATENCY_SET, bytes((1 if enabled else 0,)))


def encode_spatial_audio(enabled: bool) -> bytes:
    """Encode a spatial-audio change."""
    return crc.encode(Kind.WRITE, SPATIAL_SET, bytes((1 if enabled else 0,)))


def encode_wind_reduction(enabled: bool) -> bytes:
    """Encode a wind-noise-reduction change."""
    return crc.encode(Kind.WRITE, WIND_SET, bytes((1 if enabled else 0,)))


def encode_bass_boost(enabled: bool, level: int) -> bytes:
    """Encode a bass-boost change.  ``level`` is clamped to 1-3 and is sent with Off
    too, as the official app does, so the device remembers it."""
    level = max(BASS_LEVEL_MIN, min(BASS_LEVEL_MAX, level))
    return crc.encode(Kind.WRITE, BASS_SET, bytes((1 if enabled else 0, level)))


def initial_queries():
    """Queries sent after connecting so the UI shows the real state straight away."""
    return [encode_query(opcode) for opcode in _INITIAL_QUERY_OPCODES]

# ---- extra features (probed live, see docs/probe-findings.md) -----------------


def encode_volume_limiter(enabled: bool, db: int) -> bytes:
    """`94 ON DB`.

    The dB ceiling is sent even when switching the limiter off, as the official app
    does, so the device keeps the level for next time.
    """
    db = max(VOLUME_LIMIT_DB_MIN, min(VOLUME_LIMIT_DB_MAX, int(db)))
    return crc.encode(Kind.WRITE, VOLUME_LIMIT_SET, bytes((1 if enabled else 0, db)))


def encode_sleep_mode(enabled: bool, sound: bool = True) -> bytes:
    """`79 ON SOUND`."""
    return crc.encode(
        Kind.WRITE, SLEEP_SET, bytes((1 if enabled else 0, 1 if sound else 0))
    )


def encode_gesture(side: int, gesture: int, function: int) -> bytes:
    """`8D SIDE GESTURE FUNCTION`."""
    side = max(0, min(1, int(side)))
    gesture = max(0, min(3, int(gesture)))
    function = max(0, min(0x12, int(function)))
    return crc.encode(Kind.WRITE, GESTURE_SET, bytes((side, gesture, function)))


def encode_ambient_cycle(side: int, gesture: int, modes) -> bytes:
    """`8F SIDE GESTURE 06 N m1 ... mN`, where each `m` is a 1-based mode index."""
    side = max(0, min(1, int(side)))
    gesture = max(0, min(3, int(gesture)))
    values = [max(1, min(len(AMBIENT_MODES), int(m))) for m in modes]
    payload = bytes((side, gesture, 0x06, len(values))) + bytes(values)
    return crc.encode(Kind.WRITE, AMBIENT_SET, payload)


def function_name(byte: int) -> str:
    """The gesture function a byte names, for display."""
    return _FUNCTION_NAMES.get(byte, f"unknown {byte:#04x}")


def initial_extra_queries():
    """Queries for the features that are not battery, case, EQ or noise control.

    The device only volunteers these after the initial push, so asking for them on
    connect is what makes them show up in the UI at all.
    """
    return [
        encode_query(VOLUME_LIMIT_STATE),
        encode_query(SLEEP_STATE),
        encode_query(DUAL_STATE),
        encode_query(LDAC_STATE),
    ]
