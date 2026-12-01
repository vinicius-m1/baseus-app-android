"""Tests for the session state machine, run entirely on the host.

A fake transport stands in for the Android GATT session the way the desktop repo's
``MockTransport`` does (``crates/baseus-transport/src/lib.rs``), so these tests need
neither a phone nor a JVM.  The frames replayed here are the same captured bytes the
protocol tests use, so a passing suite shows the controller decodes real device
traffic into the right snapshot and emits exactly the bytes the device expects.
"""

from __future__ import annotations

import queue
import time
import unittest

from baseus import ultra
from baseus.controller import Controller, MODEL_INFO


def hexs(*values):
    return bytes(values)


# A real battery report: L 100 %, R 100 %, pushed right after subscribing.
BATTERY_REPORT = hexs(
    0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x02, 0x64, 0x00, 0x64, 0x01, 0x2C, 0x56
)
# 33 01 05 01 05 -- noise cancellation at the maximum custom level.
ANC_STATE_LEVEL5 = hexs(
    0x78, 0x9C, 0x00, 0x0E, 0x02, 0x01, 0x05, 0x33, 0x01, 0x05, 0x01, 0x05, 0xB6, 0x0F
)
# 27 64 00 -- case at 100 %, not charging.
CASE_REPORT = hexs(0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x27, 0x64, 0x00, 0x6D, 0x60)
# 19 01 10 1A 10 1A -- 1.0.26 on both buds.
FIRMWARE_REPORT = hexs(
    0x78, 0x9C, 0x00, 0x0F, 0x02, 0x01, 0x06, 0x19, 0x01, 0x10, 0x1A,
    0x10, 0x1A, 0x5B, 0x68,
)
# 23 01 -- low latency on.
GAME_STATE_ON = hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x23, 0x01, 0xBC, 0x01)
# 53 01 03 -- bass boost on at level 3.
BASS_STATE_ON_3 = hexs(
    0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x53, 0x01, 0x03, 0x26, 0x4B
)
# 42 01 01 -- spatial audio on.
SPATIAL_STATE_ON = hexs(
    0x78, 0x9C, 0x00, 0x0C, 0x02, 0x01, 0x03, 0x42, 0x01, 0x01, 0xE2, 0x9A
)
# 51 00 -- wind reduction off.
WIND_STATE_OFF = hexs(
    0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x51, 0x00, 0xDC, 0xE4
)
# The device acknowledging an ANC write with a flat 34 01, which carries no state.
ANC_ACK = hexs(0x78, 0x9C, 0x00, 0x0B, 0x02, 0x01, 0x02, 0x34, 0x01, 0x4C, 0x0E)
# What a BP1 Pro looks like from here: a plain frame with no CRC envelope.
BP1_FRAME = hexs(0xAA, 0x30, 0x00)


class FakeTransport:
    """Just enough transport for the controller to run against."""

    def __init__(self, frames=()):
        self._rx = queue.Queue()
        for frame in frames:
            self._rx.put(frame)
        self.sent = []
        self.closed = False
        self.device_name = "Bass BP1 Ultra"

    def send(self, data):
        self.sent.append(bytes(data))

    def next_notification(self, timeout=None):
        try:
            return self._rx.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def is_connected(self):
        return not self.closed

    def close(self):
        self.closed = True


class FakeController(Controller):
    """A controller wired to a fake transport."""

    def __init__(self, frames=(), reconnect_delay=5.0):
        super().__init__(reconnect_delay=reconnect_delay)
        self._frames = frames
        self.transport = None
        self.attempts = 0

    def _connect(self):
        self.attempts += 1
        self.transport = FakeTransport(self._frames)
        return self.transport


def wait_for(predicate, timeout=3.0, interval=0.02):
    """Poll until a snapshot condition holds, then return the snapshot."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = _controller.snapshot()
        if predicate(snapshot):
            return snapshot
        time.sleep(interval)
    return None


_controller = None


class ControllerTest(unittest.TestCase):
    def setUp(self):
        global _controller
        self.controller = FakeController(
            frames=[
                BATTERY_REPORT, ANC_STATE_LEVEL5, CASE_REPORT, FIRMWARE_REPORT,
                GAME_STATE_ON, BASS_STATE_ON_3, SPATIAL_STATE_ON, WIND_STATE_OFF,
            ]
        )
        _controller = self.controller
        self.controller.start()
        self._wait_connected()

    def tearDown(self):
        self.controller.stop()
        self.controller.join(timeout=3)

    def _wait_connected(self):
        snapshot = wait_for(lambda s: s["state"] == "connected")
        self.assertIsNotNone(snapshot, "the controller never reached connected")
        return snapshot

    def test_connects_and_publishes_the_model(self):
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot["state"], "connected")
        self.assertEqual(snapshot["model"]["name"], "Bass BP1 Ultra")
        self.assertEqual(snapshot["model"], MODEL_INFO)
        self.assertEqual(snapshot["device_name"], "Bass BP1 Ultra")

    def test_decodes_the_battery_report_it_identifies_with(self):
        # The frame that identified the session is a real report and must not be
        # dropped -- the desktop app had to say this out loud for the same reason.
        snapshot = wait_for(lambda s: s["battery"] is not None)
        self.assertEqual(snapshot["battery"], {
            "left_pct": 100,
            "right_pct": 100,
            "left_charging": False,
            "right_charging": False,
        })

    def test_reads_anc_mode_and_level_from_the_state_frame(self):
        snapshot = wait_for(
            lambda s: s["anc_mode"] == "anc" and s["anc_level"] == ultra.ANC_LEVEL_MAX
        )
        self.assertIsNotNone(snapshot, f"never saw the ANC state: {self.controller.snapshot()}")

    def test_queries_the_initial_state_straight_away(self):
        wait_for(lambda s: s["battery"] is not None)
        sent = self.controller.transport.sent
        # One read query per state opcode: the original six, then the four for the
        # features found by probing (volume limiter, sleep, dual connection, LDAC).
        self.assertEqual(len(sent), 10)
        for data in sent:
            self.assertEqual(data[5], 0x01, "every initial query must be a Read")  # Kind.READ
        self.assertEqual(sent[0][7], ultra.ANC_STATE)
        self.assertEqual(sent[5][7], ultra.FIRMWARE)
        self.assertEqual(sent[6][7], ultra.VOLUME_LIMIT_STATE)
        self.assertEqual(sent[7][7], ultra.SLEEP_STATE)
        self.assertEqual(sent[8][7], ultra.DUAL_STATE)
        self.assertEqual(sent[9][7], ultra.LDAC_STATE)

    def test_anc_command_sends_exactly_the_official_app_bytes(self):
        self._wait_connected()
        ok, error = self.controller.set_anc_mode("anc", 5)
        self.assertTrue(ok, error)
        expected = ultra.encode_anc("anc", 5)
        # Wait for the session loop to pick it up.
        deadline = time.monotonic() + 2.0
        while self.controller.transport is None or expected not in self.controller.transport.sent:
            if time.monotonic() > deadline:
                self.fail("the ANC command was never written")
            time.sleep(0.02)
        self.assertIn(expected, self.controller.transport.sent)

    def test_anc_moves_the_ui_before_the_device_answers(self):
        self._wait_connected()
        self.controller.set_anc_mode("transparency")
        wait_for(lambda s: s["anc_mode"] == "transparency")
        self.assertEqual(self.controller.snapshot()["anc_mode"], "transparency")

    def test_level_defaults_to_the_middle_of_the_range(self):
        self._wait_connected()
        self.controller.set_anc_mode("anc")
        wait_for(lambda s: s["anc_level"] == 3)
        self.assertEqual(self.controller.snapshot()["anc_level"], 3)

    def test_commands_are_refused_while_disconnected(self):
        ok, error = self.controller.set_anc_mode("anc", 5)
        # Connected by then, so force the disconnected path instead.
        with self.controller._lock:
            self.controller._state["state"] = "disconnected"
        ok, error = self.controller.set_anc_mode("anc", 5)
        self.assertFalse(ok)
        self.assertEqual(error, "Earbuds aren't connected")

    def test_unknown_mode_is_rejected(self):
        ok, error = self.controller.set_anc_mode("loud")
        self.assertFalse(ok)
        self.assertIn("unknown mode", error)

    def test_level_outside_range_is_clamped_not_rejected(self):
        """A level the device cannot represent is clamped, not refused."""
        wait_for(lambda s: s["battery"] is not None)
        seen = 0
        for level, expected in ((99, ultra.ANC_LEVEL_MAX), (-5, ultra.ANC_LEVEL_MIN)):
            ok, error = self.controller.set_anc_mode("anc", level)
            self.assertTrue(ok, error)
            # The write leaves on the queue, so wait for it to reach the transport.
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                writes = [f for f in self.controller.transport.sent if f[7] == ultra.ANC_SET]
                if len(writes) > seen:
                    break
                time.sleep(0.02)
            writes = [f for f in self.controller.transport.sent if f[7] == ultra.ANC_SET]
            self.assertGreater(len(writes), seen, "the write never reached the transport")
            seen = len(writes)
            # Byte 7 is the opcode, 8 the mode, 9 the level.
            self.assertEqual(writes[-1][9], expected)

    def test_acks_carry_no_state_and_do_not_disturb_the_ui(self):
        snapshot = wait_for(lambda s: s["anc_mode"] == "anc")
        self.controller.transport._rx.put(ANC_ACK)
        self.controller.set_anc_mode("off")
        wait_for(lambda s: s["anc_mode"] == "off")
        # The flat ack must never have flipped the mode back on.
        time.sleep(0.3)
        self.assertEqual(self.controller.snapshot()["anc_mode"], "off")


class IdentifyTest(unittest.TestCase):
    def test_a_plain_frame_is_reported_as_unsupported(self):
        global _controller
        controller = FakeController(frames=[BP1_FRAME], reconnect_delay=0.2)
        _controller = controller
        controller.start()
        try:
            snapshot = wait_for(
                lambda s: s["issue"] is not None and "doesn't speak" in (s["issue"].get("detail") or ""),
                timeout=3.0,
            )
            self.assertIsNotNone(snapshot, "the unsupported frame was never reported")
            self.assertIn("doesn't speak", snapshot["issue"]["detail"])
            # It must keep retrying rather than giving up on the session.
            deadline = time.monotonic() + 2.0
            while controller.attempts < 2 and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertGreaterEqual(controller.attempts, 2, "it should keep retrying")
        finally:
            controller.stop()
            controller.join(timeout=3)


class SnapshotContractTest(unittest.TestCase):
    """The snapshot shape the UI in web/index.html reads, field by field.

    There is no way to click through the page here, so this pins the contract the
    JavaScript depends on instead: a missing key makes a control silently do nothing.
    """

    #: Every path web/index.html reads out of a *connected* /api/snapshot.
    #: ``issue`` is deliberately absent here: it is cleared once a session comes up,
    #: and ``test_disconnected_snapshot_exposes_the_issue_fields`` covers that side.
    UI_CONNECTED_FIELDS = (
        "state",
        "device_name",
        "anc_mode",
        "anc_level",
        "game_mode",
        "spatial_audio",
        "wind_reduction",
        "model.name",
        "model.anc_levels",
        "model.strength_modes",
        "battery.left_pct",
        "battery.right_pct",
        "battery.left_charging",
        "battery.right_charging",
        "case.case_pct",
        "bass_boost.enabled",
        "bass_boost.level",
        "firmware.left",
        "firmware.right",
    )

    #: The paths the UI reads while it has nothing else to show.
    UI_ISSUE_FIELDS = ("state", "issue.detail", "issue.baseus_devices", "model")

    def _at(self, snapshot, path):
        node = snapshot
        for part in path.split("."):
            if node is None:
                return (False, None)
            if not isinstance(node, dict) or part not in node:
                return (False, None)
            node = node[part]
        return (True, node)

    def test_connected_snapshot_exposes_every_field_the_ui_reads(self):
        global _controller
        controller = FakeController(
            frames=[
                BATTERY_REPORT, ANC_STATE_LEVEL5, CASE_REPORT, FIRMWARE_REPORT,
                GAME_STATE_ON, BASS_STATE_ON_3, SPATIAL_STATE_ON, WIND_STATE_OFF,
            ]
        )
        _controller = controller
        controller.start()
        try:
            snapshot = wait_for(lambda s: s["state"] == "connected", timeout=3.0)
            self.assertIsNotNone(snapshot)
            for path in self.UI_CONNECTED_FIELDS:
                present, _ = self._at(snapshot, path)
                self.assertTrue(present, f"{path} is missing from the snapshot")
        finally:
            controller.stop()
            controller.join(timeout=3)

    def test_disconnected_snapshot_exposes_the_issue_fields(self):
        # Not connected: the UI shows the reason instead, and reads only these.
        global _controller
        controller = FakeController(frames=[BP1_FRAME], reconnect_delay=0.4)
        _controller = controller
        controller.start()
        try:
            snapshot = wait_for(
                lambda s: s["issue"] is not None and "doesn't speak" in s["issue"]["detail"],
                timeout=3.0,
            )
            self.assertIsNotNone(snapshot)
            for path in self.UI_ISSUE_FIELDS:
                present, _ = self._at(snapshot, path)
                self.assertTrue(present, f"{path} is missing from the snapshot")
        finally:
            controller.stop()
            controller.join(timeout=3)

    def test_model_info_matches_what_the_ultra_actually_supports(self):
        global _controller
        controller = FakeController(
            frames=[
                BATTERY_REPORT, ANC_STATE_LEVEL5, CASE_REPORT, FIRMWARE_REPORT,
                GAME_STATE_ON, BASS_STATE_ON_3, SPATIAL_STATE_ON, WIND_STATE_OFF,
            ]
        )
        _controller = controller
        controller.start()
        try:
            wait_for(lambda s: s["state"] == "connected", timeout=3.0)
            model = controller.snapshot()["model"]
            self.assertEqual(model["anc_levels"], ultra.ANC_LEVEL_MAX)
            self.assertEqual(model["strength_modes"], ["anc"])
            self.assertEqual(model["bass_boost_levels"], ultra.BASS_LEVEL_MAX)
            self.assertEqual(len(model["eq_labels"]), len(ultra.EQ_LABELS))
            self.assertTrue(model["spatial_audio"])
            self.assertTrue(model["wind_reduction"])
            # The Ultra has no captured find-my-earbuds command.
            self.assertFalse(model["find_earbud"])
            self.assertTrue(model["eq_state"])
        finally:
            controller.stop()
            controller.join(timeout=3)


if __name__ == "__main__":
    unittest.main()