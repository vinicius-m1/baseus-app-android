"""The device session state machine.

Ported from the BP1-Ultra-relevant parts of
``baseus-desktop/apps/baseus-app/src-tauri/src/device.rs``: the reconnect loop, model
identification, notification decoding, the command queue, and the post-write state
re-read that keeps the UI following the device rather than the click.

Differences from the desktop original
-------------------------------------
* One model instead of a registry, so "identify the model" reduces to "confirm the
  first notification uses the CRC envelope".  Anything else is reported as a
  connection issue, because a plain ``AA`` frame is a BP1 Pro and this app does not
  speak that dialect.
* Disconnection comes from Android's own state callback rather than a polling timeout,
  so the desktop's implicit liveness probe is not needed.
* The session loop is single threaded and services both the command queue and the
  notification queue with short waits, which replaces ``tokio::select!`` without any
  extra threads and without a race between the two sources.
"""

from __future__ import annotations

import logging
import queue
import threading
import time

from baseus import crc
from baseus.ble import (
    AdapterUnavailable,
    DeviceNotFound,
    Disconnected,
    GattTransport,
    TransportError,
)
from baseus.events import AncMode, ConnectionIssue
from baseus import ultra

log = logging.getLogger("baseus.controller")

#: Seconds to wait between connection attempts.
RETRY_DELAY = 5.0
#: Seconds to wait for a notification before checking the link is still alive.
NOTIF_TIMEOUT = 10.0
#: How long the session loop waits for traffic of either kind.  Short by design: the
#: loop is the only consumer of both queues.
POLL_INTERVAL = 0.1
#: Seconds to wait for the first notification, which identifies the dial
IDENTIFY_TIMEOUT = 3.0
#: The BP1 Ultra can drop a write without acking it, or reject it (``<cmd> 0B`` --
#: seen for low-latency mode in some audio states), so after every change the matching
#: state is re-read after this delay and the UI follows the device, not the click.
ULTRA_STATE_RECHECK = 1.5

#: Which state opcode re-reads which command.
RECHECK_OPCODES = {
    "anc": ultra.ANC_STATE,
    "eq": ultra.EQ_STATE,
    "game": ultra.LOW_LATENCY_STATE,
    "spatial": ultra.SPATIAL_STATE,
    "wind": ultra.WIND_STATE,
    "bass": ultra.BASS_STATE,
    "volume": ultra.VOLUME_LIMIT_STATE,
    "sleep": ultra.SLEEP_STATE,
    "gesture": ultra.GESTURE_STATE,
    "ambient": ultra.AMBIENT_STATE,
}

#: Describes the one model this app drives; mirrors the desktop's ``ModelInfo``.
MODEL_INFO = {
    "name": "Bass BP1 Ultra",
    "anc_levels": ultra.ANC_LEVEL_MAX,
    "strength_modes": [AncMode.ANC],
    "find_earbud": False,
    "spatial_audio": True,
    "wind_reduction": True,
    "bass_boost_levels": ultra.BASS_LEVEL_MAX,
    "eq_labels": list(ultra.EQ_LABELS),
    "eq_state": True,
}


def _empty_state():
    return {
        "state": "connecting",
        "model": None,
        "device_name": None,
        "anc_mode": None,
        "anc_level": None,
        "battery": None,
        "case": None,
        "game_mode": None,
        "spatial_audio": None,
        "wind_reduction": None,
        "bass_boost": None,
        "eq_preset": None,
        "firmware": None,
        # Probed-live extras; see docs/probe-findings.md.
        "volume_limiter": None,
        "sleep_mode": None,
        "gesture_settings": None,
        "ambient_cycle": None,
        "dual_connection": None,
        "connected_devices": [],
        "ldac": None,
        "issue": None,
    }


class Controller:
    """Runs the BLE session in its own thread and publishes a UI-ready snapshot."""

    def __init__(self, reconnect_delay=RETRY_DELAY):
        self._reconnect_delay = reconnect_delay
        self._lock = threading.RLock()
        self._state = _empty_state()
        self._commands = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._transport = None

    # -- public API ----------------------------------------------------------

    def start(self):
        """Run the session in a background thread.

        Only for callers that are not the app's main thread.  ``main.py`` calls
        :meth:`run_forever` on the main thread instead, because creating the pyjnius
        proxy for the Bluetooth callback needs the app classloader, which only the
        bootstrap's main thread has -- see the module docstring in
        :mod:`baseus.ble`.
        """
        self._thread = threading.Thread(
            target=self._run, name="baseus-controller", daemon=True
        )
        self._thread.start()

    def run_forever(self):
        """Run the session on the calling thread until :meth:`stop` is called."""
        self._run()

    def stop(self):
        self._stop.set()
        # Unblock anything waiting on the queues so the thread notices the stop flag.
        self._commands.put(("quit", ()))

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def snapshot(self):
        """A copy of the current session state, safe to serialise to JSON."""
        with self._lock:
            return dict(self._state)

    # -- commands ------------------------------------------------------------

    def _submit(self, item):
        """Queue a command.  Refused while disconnected, exactly as the desktop does:
        nothing reads the queue then, so the command would sit there and replay on the
        next connection."""
        with self._lock:
            connected = self._state["state"] == "connected"
        if not connected:
            return False, "Earbuds aren't connected"
        self._commands.put(item)
        return True, None

    def set_anc_mode(self, mode, level=None):
        if mode not in AncMode.ALL:
            return False, f"unknown mode: {mode}"
        if level is None:
            level = (ultra.ANC_LEVEL_MIN + ultra.ANC_LEVEL_MAX) // 2
        level = max(ultra.ANC_LEVEL_MIN, min(ultra.ANC_LEVEL_MAX, int(level)))
        return self._submit(("anc", (mode, level)))

    def set_bass_boost(self, enabled, level):
        level = max(ultra.BASS_LEVEL_MIN, min(ultra.BASS_LEVEL_MAX, int(level)))
        return self._submit(("bass", (bool(enabled), level)))

    def set_volume_limiter(self, enabled, db):
        """Set the limiter and its ceiling.  The dB value is kept while off."""
        db = max(ultra.VOLUME_LIMIT_DB_MIN, min(ultra.VOLUME_LIMIT_DB_MAX, int(db)))
        return self._submit(("volume", (bool(enabled), db)))

    def set_sleep_mode(self, enabled, sound=True):
        return self._submit(("sleep", (bool(enabled), bool(sound))))

    def set_gesture(self, side, gesture, function):
        """Bind ``gesture`` (0-3) on ``side`` (0 left, 1 right) to ``function``."""
        return self._submit(("gesture", (int(side), int(gesture), int(function))))

    def set_ambient_cycle(self, side, gesture, modes):
        """Set the noise-control cycle order for a gesture.  ``modes`` are 1-3."""
        return self._submit(("ambient", (int(side), int(gesture), tuple(int(m) for m in modes))))

    # -- state helpers -------------------------------------------------------

    def _publish(self, **changes):
        with self._lock:
            self._state.update(changes)

    def _publish_issue(self, kind, detail, baseus_devices=()):
        issue = ConnectionIssue(kind=kind, detail=detail, baseus_devices=list(baseus_devices))
        self._publish(issue=issue.to_json())

    def _apply_event(self, event):
        """Fold one decoded event into the snapshot."""
        kind = event.KIND
        data = event.to_json()["data"]
        if kind == "battery_update":
            self._publish(battery=data)
        elif kind == "case_update":
            self._publish(case=data)
        elif kind == "anc_mode_update":
            self._publish(anc_mode=data, issue=None)
        elif kind == "anc_level_update":
            self._publish(anc_level=data)
        elif kind == "game_mode_update":
            self._publish(game_mode=data)
        elif kind == "spatial_audio_update":
            self._publish(spatial_audio=data)
        elif kind == "wind_reduction_update":
            self._publish(wind_reduction=data)
        elif kind == "bass_boost_update":
            self._publish(bass_boost=data)
        elif kind == "eq_preset_update":
            self._publish(eq_preset=data)
        elif kind == "volume_limiter_update":
            self._publish(volume_limiter=data, issue=None)
        elif kind == "sleep_mode_update":
            self._publish(sleep_mode=data)
        elif kind == "gesture_settings_update":
            self._publish(gesture_settings=data)
        elif kind == "ambient_cycle_update":
            self._publish(ambient_cycle=data)
        elif kind == "dual_connection_update":
            self._publish(dual_connection=data)
        elif kind == "ldac_update":
            self._publish(ldac=data)
        elif kind == "connected_device_update":
            # One frame per attached device, so the list is rebuilt rather than
            # replaced -- but a device can only be reported once per burst.
            devices = self._state["connected_devices"] + [data]
            self._publish(connected_devices=devices)
        elif kind == "firmware_update":
            self._publish(firmware=data)

    def _apply_optimistic(self, command):
        """Move the UI immediately, before the device has answered.

        The re-read that follows corrects it, so the UI shows what was asked for and
        then settles on what the device is actually doing.
        """
        kind, args = command
        if kind == "anc":
            mode, level = args
            self._publish(anc_mode=mode)
            if mode != AncMode.OFF:
                self._publish(anc_level=level)
        elif kind == "bass":
            self._publish(bass_boost={"enabled": args[0], "level": args[1]})
        elif kind == "volume":
            self._publish(volume_limiter={"enabled": args[0], "db": args[1]})
        elif kind == "sleep":
            self._publish(sleep_mode={"enabled": args[0], "sound": args[1]})

    # -- the session ---------------------------------------------------------

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                self._state = _empty_state()
            try:
                self._session()
            except TransportError as exc:
                log.info("session ended: %s", exc)
                self._publish_issue(*_issue_parts(exc))
            except Exception:  # noqa: BLE001 - never let the loop die
                log.exception("unexpected error in the BLE session")
                self._publish_issue("connect_failed", "internal error, see the app log")
            self._publish(state="disconnected")
            self._stop.wait(self._reconnect_delay)
        log.info("controller thread stopped")

    def _connect(self):
        """Open a transport.  Overridden in tests, exactly as the desktop repo's
        ``MockTransport`` stands in for ``GattTransport`` in its unit tests."""
        return GattTransport.connect()

    def _session(self):
        transport = self._connect()
        with self._lock:
            self._transport = transport
        try:
            first = self._identify(transport)
            with self._lock:
                self._state = _empty_state()
            self._publish(
                state="connected",
                model=dict(MODEL_INFO),
                device_name=transport.device_name,
            )
            log.info("connected to %s", transport.device_name or "the earbuds")

            if first is not None:
                self._emit(first)
            for query in ultra.initial_queries() + ultra.initial_extra_queries():
                try:
                    transport.send(query)
                except TransportError as exc:
                    log.warning("initial query failed: %s", exc)

            self._loop(transport)
        finally:
            transport.close()

    def _identify(self, transport):
        """Wait briefly for the first notification.

        Both models push a battery report right after the notify subscription, and the
        envelope tells them apart: a plain ``AA`` frame is a BP1 Pro, which this app
        does not speak.
        """
        deadline = time.monotonic() + IDENTIFY_TIMEOUT
        while time.monotonic() < deadline:
            data = transport.next_notification(timeout=max(0.05, deadline - time.monotonic()))
            if data is None:
                continue
            if not crc.detect(data):
                raise TransportError(
                    "the earbuds replied in a format this app doesn't speak "
                    f"(first byte {data[0]:#04x}, expected 78 9c)"
                )
            return data
        log.info("no identifying frame arrived within %ss", IDENTIFY_TIMEOUT)
        return None

    def _loop(self, transport):
        # Drop anything queued while the previous link was going down, so an old click
        # doesn't replay on these earbuds.
        while self._drain_command(transport) is not None:
            pass

        while not self._stop.is_set():
            served = self._drain_command(transport)
            if served is not None and not transport.is_connected:
                raise Disconnected("the earbuds disconnected")

            data = transport.next_notification(timeout=POLL_INTERVAL)
            if data is not None:
                self._emit(data)
            elif not transport.is_connected:
                raise Disconnected("the earbuds disconnected")

    def _drain_command(self, transport):
        """Execute one queued command, if any.  Returns ``None`` when idle."""
        try:
            command = self._commands.get_nowait()
        except queue.Empty:
            return None
        if command[0] == "quit":
            return command
        try:
            self._execute(transport, command)
        except TransportError as exc:
            log.warning("command error: %s", exc)
            if not transport.is_connected:
                raise Disconnected("the earbuds disconnected") from exc
        return command

    def _emit(self, data):
        """Decode one raw notification and fold every event it carries."""
        log.debug("raw notification: %s", data.hex())
        try:
            frame = crc.decode(data)
        except crc.FrameError as exc:
            log.debug("rejected notification %s: %s", data.hex(), exc)
            return
        try:
            event = ultra.decode_frame(frame)
        except ValueError as exc:
            log.debug("unhandled frame cmd=%#04x: %s", frame.cmd, exc)
            return
        self._apply_event(event)
        # ANC strength travels in the same ``33`` frame as the noise-control mode.
        if frame.cmd == ultra.ANC_STATE:
            level = ultra.anc_level(frame.payload)
            if level is not None:
                self._publish(anc_level=level)

    def _execute(self, transport, command):
        kind, args = command
        payload = _encode(kind, *args)
        log.info("sending %s: %s", kind, payload.hex())
        transport.send(payload)
        self._apply_optimistic(command)
        self._schedule_recheck(kind)

    def _schedule_recheck(self, kind):
        opcode = RECHECK_OPCODES.get(kind)
        if opcode is None:
            return
        # The answer arrives as a regular state notification and corrects the UI.
        timer = threading.Timer(
            ULTRA_STATE_RECHECK, self._commands.put, args=(("recheck", (opcode,)),)
        )
        timer.daemon = True
        timer.start()

    def _recheck(self, transport, opcode):
        try:
            transport.send(ultra.encode_query(opcode))
        except TransportError as exc:
            log.warning("state re-check %#04x failed: %s", opcode, exc)
            if not transport.is_connected:
                raise Disconnected("the earbuds disconnected") from exc

    # -- encoding ---------------------------------------------------------------

def _encode(kind, *args):
    if kind == "anc":
        return ultra.encode_anc(args[0], args[1])
    if kind == "bass":
        return ultra.encode_bass_boost(args[0], args[1])
    if kind == "recheck":
        return ultra.encode_query(args[0])
    if kind == "raw":
        return args[0]
    if kind == "volume":
        return ultra.encode_volume_limiter(args[0], args[1])
    if kind == "sleep":
        return ultra.encode_sleep_mode(args[0], args[1])
    if kind == "gesture":
        return ultra.encode_gesture(args[0], args[1], args[2])
    if kind == "ambient":
        return ultra.encode_ambient_cycle(args[0], args[1], args[2])
    raise ValueError(f"unknown command: {kind}")


def _issue_parts(exc):
    """``(kind, detail[, nearby])`` for a transport error."""
    if isinstance(exc, AdapterUnavailable):
        return ("adapter", str(exc))
    if isinstance(exc, DeviceNotFound):
        return ("not_found", str(exc), list(exc.nearby))
    return ("connect_failed", str(exc))