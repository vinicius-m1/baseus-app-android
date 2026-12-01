"""Device state types and decoded events for the Baseus Bass BP1 Ultra.

Ported from ``baseus-desktop/crates/baseus-protocol/src/types.rs``.  Only what the
Ultra actually reports is kept; the desktop's ``WearState`` and ``BaseusModel``
registry (it also carries the BP1 Pro) are not needed here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict

__all__ = [
    "BatteryState",
    "CaseState",
    "BassBoost",
    "FirmwareVersion",
    "AncMode",
    "EqPreset",
    "eq_preset_from_byte",
    "eq_preset_to_byte",
    "DeviceEvent",
    "BatteryUpdate",
    "CaseUpdate",
    "AncModeUpdate",
    "AncLevelUpdate",
    "GameModeUpdate",
    "SpatialAudioUpdate",
    "WindReductionUpdate",
    "BassBoostUpdate",
    "FirmwareUpdate",
    "EqPresetUpdate",
]


@dataclass(frozen=True)
class BatteryState:
    """Charge of each bud, in percent.  A reading of 0 means "not reporting"."""

    left_pct: int = 0
    right_pct: int = 0
    left_charging: bool = False
    right_charging: bool = False


@dataclass(frozen=True)
class CaseState:
    """Charge of the case, in percent and whether it is drawing power."""

    case_pct: int = 0
    case_charging: bool = False


@dataclass(frozen=True)
class BassBoost:
    """Bass-boost state.  The device keeps ``level`` while boost is off, so turning it
    back on restores the previous level."""

    enabled: bool = False
    level: int = 1


@dataclass(frozen=True)
class FirmwareVersion:
    """Firmware version of each bud, e.g. ``"1.0.26"``."""

    left: str = ""
    right: str = ""


class AncMode:
    #: Noise control off.
    OFF = "off"
    #: Active noise cancellation.
    ANC = "anc"
    #: Transparency.
    TRANSPARENCY = "transparency"

    ALL = (OFF, ANC, TRANSPARENCY)

    @staticmethod
    def from_string(value: str) -> str:
        """Raise ``ValueError`` on an unknown mode name."""
        if value not in AncMode.ALL:
            raise ValueError(f"unknown anc mode: {value}")
        return value


class EqPreset:
    BALANCED = "balanced"
    BASS_BOOST = "bass_boost"
    VOICE = "voice"
    CLEAR = "clear"

    ALL = (BALANCED, BASS_BOOST, VOICE, CLEAR)


def eq_preset_from_byte(byte: int):
    """Device preset index -> preset, or ``None`` when it is a phone-app-only preset."""
    try:
        return EqPreset.ALL[byte]
    except (IndexError, TypeError):
        return None


def eq_preset_to_byte(preset: str) -> int:
    return EqPreset.ALL.index(preset)


@dataclass(frozen=True)
class DeviceEvent:
    """An event the device pushed, carrying the payload the UI needs."""

    def to_json(self) -> Dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class BatteryUpdate(DeviceEvent):
    left_pct: int = 0
    right_pct: int = 0
    left_charging: bool = False
    right_charging: bool = False

    KIND = "battery_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {
                "left_pct": self.left_pct,
                "right_pct": self.right_pct,
                "left_charging": self.left_charging,
                "right_charging": self.right_charging,
            },
        }


@dataclass(frozen=True)
class CaseUpdate(DeviceEvent):
    case_pct: int = 0
    case_charging: bool = False

    KIND = "case_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"case_pct": self.case_pct, "case_charging": self.case_charging},
        }


@dataclass(frozen=True)
class AncModeUpdate(DeviceEvent):
    mode: str = AncMode.OFF

    KIND = "anc_mode_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.mode}


@dataclass(frozen=True)
class AncLevelUpdate(DeviceEvent):
    """Discrete ANC strength reported by the device (1-5)."""

    level: int = 1

    KIND = "anc_level_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.level}


@dataclass(frozen=True)
class GameModeUpdate(DeviceEvent):
    enabled: bool = False

    KIND = "game_mode_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.enabled}


@dataclass(frozen=True)
class SpatialAudioUpdate(DeviceEvent):
    enabled: bool = False

    KIND = "spatial_audio_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.enabled}


@dataclass(frozen=True)
class WindReductionUpdate(DeviceEvent):
    enabled: bool = False

    KIND = "wind_reduction_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.enabled}


@dataclass(frozen=True)
class BassBoostUpdate(DeviceEvent):
    enabled: bool = False
    level: int = 1

    KIND = "bass_boost_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"enabled": self.enabled, "level": self.level},
        }


@dataclass(frozen=True)
class FirmwareUpdate(DeviceEvent):
    left: str = ""
    right: str = ""

    KIND = "firmware_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"left": self.left, "right": self.right},
        }


@dataclass(frozen=True)
class EqPresetUpdate(DeviceEvent):
    preset: str = EqPreset.BALANCED

    KIND = "eq_preset_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.preset}


@dataclass(frozen=True)
class VolumeLimiterUpdate(DeviceEvent):
    """Volume limiter: on/off plus a ceiling in dB.

    The dB value is stored and kept while the limiter is off, exactly like bass boost
    keeps its level -- the device answered `93 00 50` with the limiter *off* and still
    carrying 80 dB.
    """

    enabled: bool = False
    db: int = 80

    KIND = "volume_limiter_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": {"enabled": self.enabled, "db": self.db}}


@dataclass(frozen=True)
class SleepModeUpdate(DeviceEvent):
    """Sleep mode: on/off, plus whether the buds announce it.

    ``sound`` is the second byte of the `78` state frame; the device answered
    `78 00 01` (off, announced).  What the announcement sounds like has not been
    verified on hardware.
    """

    enabled: bool = False
    sound: bool = False

    KIND = "sleep_mode_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": {"enabled": self.enabled, "sound": self.sound}}


@dataclass(frozen=True)
class GestureSettingsUpdate(DeviceEvent):
    """What each gesture does, one entry per side and gesture.

    ``entries`` is a tuple of ``(side, gesture, function)`` -- 8 entries, four
    gestures on each of two sides, in the order double tap, triple tap, tap and hold,
    single tap.
    """

    entries: tuple = ()

    KIND = "gesture_settings_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": [list(entry) for entry in self.entries],
        }


@dataclass(frozen=True)
class AmbientCycleUpdate(DeviceEvent):
    """The order a gesture cycles noise control through.

    ``modes`` is the sequence of AncMode names.
    """

    side: int = 0
    gesture: int = 0
    modes: tuple = ()

    KIND = "ambient_cycle_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"side": self.side, "gesture": self.gesture, "modes": list(self.modes)},
        }


@dataclass(frozen=True)
class DualConnectionUpdate(DeviceEvent):
    """Whether dual connection is on, and how many devices are attached."""

    enabled: bool = False
    connected: int = 0

    KIND = "dual_connection_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"enabled": self.enabled, "connected": self.connected},
        }


@dataclass(frozen=True)
class ConnectedDeviceUpdate(DeviceEvent):
    """One connected device, reported by the `3E` opcode as address plus name."""

    address: str = ""
    name: str = ""

    KIND = "connected_device_update"

    def to_json(self) -> Dict[str, Any]:
        return {
            "type": self.KIND,
            "data": {"address": self.address, "name": self.name},
        }


@dataclass(frozen=True)
class LdacUpdate(DeviceEvent):
    """Whether LDAC is in use.  The buds answer `74 00` when it is off and `74 8E`
    while streaming LDAC."""

    active: bool = False

    KIND = "ldac_update"

    def to_json(self) -> Dict[str, Any]:
        return {"type": self.KIND, "data": self.active}


@dataclass
class ConnectionIssue:
    """Why the last connection attempt failed."""

    #: ``adapter`` (Bluetooth off/missing), ``not_found`` (no Baseus device nearby) or
    #: ``connect_failed`` (device found, control channel not opened).
    kind: str = "adapter"
    detail: str = ""
    #: Every Baseus-looking device seen, bonded or advertising, so the user can see
    #: what to add.
    baseus_devices: list = field(default_factory=list)

    def to_json(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "detail": self.detail,
            "baseus_devices": list(self.baseus_devices),
        }