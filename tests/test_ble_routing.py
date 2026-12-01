"""Tests for GattTransport.connect()'s routing, run entirely on the host.

The connect order is not arbitrary -- it came from watching this hardware refuse a
direct connection while it was busy serving a Classic audio link, so getting it wrong
either wastes fifteen seconds per reconnect or never connects at all.  These tests lock
the decisions in, and they do it without a JVM by faking the two platform hooks.

A NameError in one of these paths once shipped an APK that could not connect at all, so
the tests drive the real code paths rather than restating them.
"""

from __future__ import annotations

import unittest
from unittest import mock

from baseus import ble
from baseus.ble import AdapterUnavailable, DeviceNotFound, GattTransport


def _device(address, name):
    device = mock.Mock()
    device.getName.return_value = name
    device.getAddress.return_value = address
    return device


def _seen(*devices):
    """A ``{address: (device, name)}`` map, as scan_briefly returns."""
    return {device.getAddress(): (device, device.getName()) for device in devices}


class ConnectRoutingTest(unittest.TestCase):
    """Each test patches the two platform hooks, then drives the real connect()."""

    def setUp(self):
        self.adapter = mock.Mock()
        self.adapter.isEnabled.return_value = True

        adapter_patch = mock.patch.object(ble, "get_adapter", return_value=self.adapter)
        self.addCleanup(adapter_patch.stop)
        adapter_patch.start()

        opened = []


        def fake_open(device, name, request_mtu):
            opened.append((device, name))
            return f"TRANSPORT for {name}"

        self.opened = opened
        open_patch = mock.patch.object(GattTransport, "_open", side_effect=fake_open)
        self.addCleanup(open_patch.stop)
        open_patch.start()

    def _bonded(self, *devices):
        patcher = mock.patch.object(ble, "find_bonded", return_value=_seen(*devices))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _scan(self, result):
        patcher = mock.patch.object(ble, "scan_briefly", return_value=result)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _scan_unavailable(self):
        patcher = mock.patch.object(
            ble, "scan_briefly", side_effect=AdapterUnavailable("Location is off")
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- the happy path ------------------------------------------------------

    def test_scan_finds_the_buds_and_connects_immediately(self):
        from baseus.ble import matches_device

        buds = _device("aa:bb:cc:dd:ee:ff", "BP1 Ultra")
        self.assertTrue(matches_device(buds.getName()))
        self._scan(_seen(buds, _device("11:22:33:44:55:66", "UGREEN HiTune Max5c")))
        self._bonded(_device("00:11:22:33:44:55", "Baseus Bass BP1 Ultra"))

        transport = GattTransport.connect()

        self.assertEqual(transport, "TRANSPORT for BP1 Ultra")
        # Exactly one connection attempt: a second one while the first is up is what
        # made an earlier build drop its own live session.
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.opened[0][1], "BP1 Ultra")

    def test_only_matching_devices_are_connected(self):
        self._scan(_seen(_device("11:22:33:44:55:66", "UGREEN HiTune Max5c")))
        self._bonded()

        with self.assertRaises(DeviceNotFound):
            GattTransport.connect()

        self.assertEqual(self.opened, [])

    def test_the_bonded_device_is_not_tried_when_the_scan_simply_found_nothing(self):
        # Measured on hardware: a direct connect to the dual-mode device while it
        # serves a Classic audio link goes unanswered, so trying it here would only
        # burn the connect timeout on every reconnect.
        self._scan(_seen(_device("11:22:33:44:55:66", "something else")))
        self._bonded(_device("00:11:22:33:44:55", "Baseus Bass BP1 Ultra"))

        with self.assertRaises(DeviceNotFound):
            GattTransport.connect()

        self.assertEqual(self.opened, [], "the bonded device should not have been tried")

    # -- the fallback --------------------------------------------------------

    def test_the_bonded_device_is_tried_when_the_scan_cannot_run(self):
        self._scan_unavailable()
        self._bonded(_device("00:11:22:33:44:55", "Baseus Bass BP1 Ultra"))

        transport = GattTransport.connect()

        self.assertEqual(transport, "TRANSPORT for Baseus Bass BP1 Ultra")
        self.assertEqual(len(self.opened), 1)

    def test_a_failure_on_the_scan_route_falls_through_to_the_error(self):
        self._scan(_seen(_device("aa:bb:cc:dd:ee:ff", "BP1 Ultra")))
        self._bonded()
        with mock.patch.object(
            GattTransport, "_open", side_effect=DeviceNotFound([])
        ):
            with self.assertRaises(DeviceNotFound):
                GattTransport.connect()

    def test_nothing_at_all_is_a_device_not_found(self):
        self._scan(_seen())
        self._bonded()
        with self.assertRaises(DeviceNotFound) as caught:
            GattTransport.connect()
        self.assertEqual(caught.exception.nearby, [])


class ScanAttemptTest(unittest.TestCase):
    def test_the_result_carries_what_it_found(self):
        from baseus.ble import _ScanAttempt

        attempt = _ScanAttempt(transport="t", ran=True, seen_names={"BP1 Ultra"})
        self.assertEqual(attempt.transport, "t")
        self.assertTrue(attempt.ran)
        self.assertEqual(attempt.seen_names, {"BP1 Ultra"})

    def test_ran_false_means_the_platform_refused_the_scan(self):
        from baseus.ble import _ScanAttempt

        attempt = _ScanAttempt(transport=None, ran=False, seen_names=set())
        self.assertFalse(attempt.ran)
        self.assertIsNone(attempt.transport)


if __name__ == "__main__":
    unittest.main()