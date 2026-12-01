"""Android BLE GATT transport for the Baseus Bass BP1 Ultra.

Ported from ``baseus-desktop/crates/baseus-transport/src/win/ble.rs``, replacing the
btleplug/WinRT backend with Android's own ``BluetoothGatt`` API through pyjnius.

Design notes, and why this is not a direct translation
-----------------------------------------------------
* **``TRANSPORT_LE`` is mandatory.** These earbuds are a dual-mode device -- they hold
  a Classic (A2DP) link for audio and a separate LE link for control.  Without an
  explicit LE transport Android may pick BR/EDR, which exposes no GATT services and
  the connection then fails with nothing useful in the log.
* **Bonded devices are preferred over scanning.** The earbuds are already paired with
  the phone for audio, so the control device can be found with no scan at all.  That
  avoids two Android-only problems: on API <= 30 BLE scans require Location services
  to be switched on, and this product's service UUID only appears in the *scan
  response* (documented for the desktop backend in its README), which a hardware scan
  filter cannot match.
* **Writes are serialized.** Android executes one GATT operation at a time and reports
  completion asynchronously, so each write is awaited before the next is issued.
* **Callbacks arrive on the Android UI thread**, so every callback does nothing but
  resolve an event or queue a notification; the controller thread does all the work.

Threading constraint
--------------------
pyjnius creates Java objects from Python ones with ``java.lang.reflect.Proxy``, and
the class it needs for that (``org.jnius.NativeInvocationHandler``) is an *application*
class.  Android resolves ``JNIEnv.FindClass`` through the classloader of the nearest
Java frame on the stack, and only the bootstrap's own ``PythonThread`` has one that
belongs to the app -- a plain ``threading.Thread`` started from Python has none, so it
falls back to the system classloader, which sees framework classes and nothing else.

So **anything that creates a pyjnius proxy must run on the main thread**, which is why
``main.py`` runs the controller there rather than in a thread of its own.
"""

from __future__ import annotations

import logging
import queue
import threading
import time

log = logging.getLogger("baseus.ble")

# ---- device identity --------------------------------------------------------
# Confirmed via nRF Connect on a physical unit.  The BP1 Ultra exposes the very same
# service and characteristics as the BP1 Pro.
SERVICE_UUID = "53527aa4-29f7-ae11-4e74-997334782568"
WRITE_UUID = "ee684b1a-1e9b-ed3e-ee55-f894667e92ac"
NOTIFY_UUID = "654b749c-e37f-ae1f-ebab-40ca133e3690"
#: Client Characteristic Configuration descriptor: the switch that turns
#: notifications on at the far end.
CCCD_UUID = "00002902-0000-1000-8000-00805f9b34fb"

#: Substrings that mark an advertised or bonded name as a BP1 Ultra.  Matched
#: case-insensitively as a substring so firmware/region prefix variants still match.
DEVICE_NAME_MATCHES = ("bp1 ultra",)

#: Product-line words used only to report what was seen nearby, so a failed search
#: can name the earbuds instead of just timing out.
BASEUS_NAME_HINTS = ("baseus", "bowie", "inspire", "encok", "airnora")

CONNECT_TIMEOUT = 15.0
DISCOVER_TIMEOUT = 12.0
WRITE_TIMEOUT = 6.0
NOTIFY_ENABLE_TIMEOUT = 6.0
MTU_TIMEOUT = 6.0
#: The 65-byte EQ curve travels inside a 75-byte frame, which only fits once the ATT
#: MTU has been raised.  247 is enough and is what most stacks negotiate anyway.
REQUEST_MTU = 247
SCAN_TIMEOUT = 18.0

# ---- errors -----------------------------------------------------------------


class TransportError(Exception):
    """A Bluetooth operation failed."""


class AdapterUnavailable(TransportError):
    """Bluetooth is off, or there is no adapter."""


class DeviceNotFound(TransportError):
    """No matching device turned up.  ``nearby`` names everything that did."""

    def __init__(self, nearby):
        nearby = sorted(nearby)
        if nearby:
            super().__init__(f"no matching earbuds found (other devices seen: {', '.join(nearby)})")
        else:
            super().__init__("no matching earbuds found nearby")
        self.nearby = nearby


class ServiceNotFound(TransportError):
    """The control service or its characteristics are missing on this device."""


class ConnectionFailed(TransportError):
    """The control channel could not be opened."""


class Disconnected(TransportError):
    """The link went away."""


# ---- pyjnius bridge ---------------------------------------------------------
# Imported defensively so this module can be imported, and the protocol tests run,
# on a desktop that has no JVM at all.

try:  # pragma: no cover - depends on the interpreter
    from jnius import autoclass as _autoclass
    from jnius import PythonJavaClass as _CallbackBase
    from jnius import java_method as _java_method

    _HAVE_PYJNIUS = True
except Exception:  # ImportError on a desktop, or a JVM error
    _HAVE_PYJNIUS = False


if _HAVE_PYJNIUS:

    class _Android:
        """Lazily resolved Android classes, resolved once and reused."""

        _instance = None
        _lock = threading.Lock()

        def __init__(self):
            self.UUID = _autoclass("java.util.UUID")
            self.BluetoothAdapter = _autoclass("android.bluetooth.BluetoothAdapter")
            self.BluetoothDevice = _autoclass("android.bluetooth.BluetoothDevice")
            self.BluetoothGatt = _autoclass("android.bluetooth.BluetoothGatt")
            self.BluetoothGattCharacteristic = _autoclass(
                "android.bluetooth.BluetoothGattCharacteristic"
            )
            self.BluetoothGattDescriptor = _autoclass("android.bluetooth.BluetoothGattDescriptor")
            self.BluetoothProfile = _autoclass("android.bluetooth.BluetoothProfile")
            self.PythonActivity = _autoclass("org.kivy.android.PythonActivity")
            self.PowerManager = _autoclass("android.os.PowerManager")
            #: The Java subclass of BluetoothGattCallback, compiled from java/org/baseus.
            #: Needed because BluetoothGattCallback is an abstract *class*, which the
            #: java.lang.reflect.Proxy pyjnius builds cannot implement.
            self.GattBridge = _autoclass("org.baseus.GattBridge")

        @classmethod
        def get(cls):
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
                return cls._instance

        @property
        def context(self):
            """The Activity, used as the ``Context`` for every Bluetooth call."""
            return self.PythonActivity.mActivity

        def uuid(self, text):
            return self.UUID.fromString(text)

else:  # pragma: no cover - desktop placeholder

    class _Android:  # type: ignore[no-redef]
        """Placeholder so ``import baseus.ble`` never needs a JVM."""

        _instance = None
        _lock = threading.Lock()

        @classmethod
        def get(cls):
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
                return cls._instance

        @property
        def context(self):
            return None

        def uuid(self, text):
            raise TransportError("pyjnius is not available on this host")

    class _CallbackBase:  # type: ignore[no-redef]
        """Desktop stand-in for ``jnius.PythonJavaClass``."""

        def __init__(self, *args, **kwargs):
            pass

    def _java_method(signature, name=None):  # type: ignore[no-redef]
        return lambda function: function


def looks_like_baseus(name):
    """Whether an advertised or bonded name looks like a Baseus device."""
    if not name:
        return False
    lowered = name.strip().lower()
    return lowered.startswith("bass ") or any(hint in lowered for hint in BASEUS_NAME_HINTS)


def matches_device(name):
    """Whether a name is one of the BP1 Ultra's advertised names."""
    if not name:
        return False
    lowered = name.strip().lower()
    return any(token in lowered for token in DEVICE_NAME_MATCHES)


# ---- callbacks --------------------------------------------------------------


class _Pending:
    """One outstanding asynchronous GATT operation."""

    __slots__ = ("event", "ok", "what")

    def __init__(self, what):
        self.event = threading.Event()
        self.ok = None
        self.what = what


def _gatt_success():
    """``BluetoothGatt.GATT_SUCCESS``, resolved late so this works before any device."""
    return _Android.get().BluetoothGatt.GATT_SUCCESS


class GattEvents(_CallbackBase):
    """Python side of the GATT callback, implemented over the Java interface.

    ``BluetoothGattCallback`` is an abstract class, which ``java.lang.reflect.Proxy``
    cannot implement, so the bridging happens in ``org/baseus/GattBridge.java`` (a real
    Java subclass, compiled into the APK by ``p4a_hook.py``).  This is the interface it
    forwards across -- the part Python is allowed to implement.

    ``__javainterfaces__`` uses JNI's ``/``-separated form because pyjnius hands the
    entry straight to ``JNIEnv.FindClass``.
    """

    __javacontext__ = "app"
    __javainterfaces__ = ["org/baseus/GattEvents"]

    def __init__(self):
        _CallbackBase.__init__(self)
        #: Raw un-framed notification payloads, in arrival order.
        self.notifications = queue.Queue()
        self._pending = None
        self._pending_lock = threading.Lock()
        self.connection_state = None  # (status, new_state) as last reported
        self.connection_seen = threading.Event()
        self.services_discovered = threading.Event()
        self.link_lost = threading.Event()

    # -- helpers, all called from the Android UI thread ----------------------

    def _begin(self, what):
        """Register a new outstanding operation, abandoning any that never reported."""
        with self._pending_lock:
            abandoned, self._pending = self._pending, _Pending(what)
        if abandoned is not None:
            log.warning("gatt op %r never reported back; giving up on it", abandoned.what)
            abandoned.ok = False
            abandoned.event.set()
        return self._pending

    def _resolve(self, ok):
        with self._pending_lock:
            pending, self._pending = self._pending, None
        if pending is not None:
            pending.ok = ok
            pending.event.set()

    # -- GattEvents, forwarded from BluetoothGattCallback --------------------

    @_java_method("(II)V")
    def onConnectionState(self, status, new_state):
        android = _Android.get()
        self.connection_state = (status, new_state)
        if new_state == android.BluetoothProfile.STATE_CONNECTED:
            self.link_lost.clear()
        elif new_state == android.BluetoothProfile.STATE_DISCONNECTED:
            self.link_lost.set()
            # A disconnect settles any waiter with a failure so the controller does
            # not have to sit out its whole timeout before noticing.
            self._resolve(False)
        log.debug("connection state: status=%s new=%s", status, new_state)
        self.connection_seen.set()

    @_java_method("(I)V")
    def onServicesDiscovered(self, status):
        self.services_discovered.set()

    @_java_method("([B)V")
    def onNotification(self, value):
        # pyjnius hands a byte[] callback argument over as a ByteArray proxy, which
        # has no __iter__; bytes() still works through the old-style sequence protocol,
        # but tostring() is the explicit route.
        payload = bytes(value)
        log.debug("notification received: %s (%d bytes)", payload.hex(), len(payload))
        self.notifications.put(payload)

    @_java_method("(I)V")
    def onWriteComplete(self, status):
        self._resolve(status == _gatt_success())

    @_java_method("(I)V")
    def onDescriptorWrite(self, status):
        # Merged with onWriteComplete in Java, but kept distinct so a descriptor
        # failure is never blamed on a command.
        self._resolve(status == _gatt_success())

    @_java_method("(II)V")
    def onMtuChanged(self, mtu, status):
        log.debug("mtu now %s (status %s)", mtu, status)
        self._resolve(True)


class LeScanCallback(_CallbackBase):
    """Python side of the scan callback.

    ``BluetoothAdapter.LeScanCallback`` *is* an interface, so unlike the GATT callback
    it needs no Java glue.  It is deprecated since API 21 in favour of the scanner, but
    it is the only form pyjnius can implement, and it remains functional on the API
    levels this app targets.
    """

    __javacontext__ = "app"
    __javainterfaces__ = ["android/bluetooth/BluetoothAdapter$LeScanCallback"]

    def __init__(self):
        _CallbackBase.__init__(self)
        self.devices = {}
        self._lock = threading.Lock()

    @_java_method("(Landroid/bluetooth/BluetoothDevice;I[B)V")
    def onLeScan(self, device, rssi, scan_record):
        name = device.getName()
        with self._lock:
            self.devices[device.getAddress()] = (device, name)


# ---- discovery --------------------------------------------------------------


def get_adapter():
    """The Bluetooth adapter, checked and ready."""
    android = _Android.get()
    if android.context is None:
        raise AdapterUnavailable("no activity context available")
    adapter = android.BluetoothAdapter.getDefaultAdapter()
    if adapter is None:
        raise AdapterUnavailable("this device has no Bluetooth adapter")
    if not adapter.isEnabled():
        raise AdapterUnavailable("Bluetooth is switched off")
    return adapter


def _describe(device):
    try:
        name = (device.getName() or "").strip()
    except Exception:
        name = ""
    try:
        address = device.getAddress()
    except Exception:
        address = None
    return (address or "unknown", name)


def _baseus_names(devices):
    """Names of the Baseus-looking devices in a ``{address: (device, name)}`` map."""
    return {name for _, name in devices.values() if looks_like_baseus(name)}


def find_bonded(adapter):
    """Bonded devices as ``{address: (device, name)}``."""
    found = {}
    try:
        bonded = adapter.getBondedDevices()
    except Exception as exc:
        log.warning("could not list bonded devices: %s", exc)
        return found
    if bonded is None:
        return found
    iterator = bonded.iterator()
    while iterator.hasNext():
        device = iterator.next()
        address, name = _describe(device)
        found[address] = (device, name)
    return found


def scan_briefly(adapter, timeout=SCAN_TIMEOUT):
    """Scan unfiltered for ``timeout`` seconds and return every device seen.

    Unfiltered on purpose: this product puts its service UUID in the scan response, so
    a service filter hides the device entirely -- the desktop backend learned the same
    lesson and matches afterwards.

    Uses the deprecated ``startLeScan`` rather than ``BluetoothLeScanner``: the modern
    callback is an abstract class pyjnius cannot implement, while ``LeScanCallback`` is
    an interface it can.  Functionally identical for an unfiltered scan.
    """
    callback = LeScanCallback()
    try:
        adapter.startLeScan(callback)
    except Exception as exc:
        raise AdapterUnavailable(f"could not start a BLE scan: {exc}") from exc

    deadline = time.monotonic() + timeout
    try:
        while True:
            with callback._lock:
                snapshot = dict(callback.devices)
            if matches_any(snapshot) or time.monotonic() >= deadline:
                return snapshot
            time.sleep(0.25)
    finally:
        try:
            adapter.stopLeScan(callback)
        except Exception:
            pass


def matches_any(devices):
    """Whether any device in a ``{address: (device, name)}`` map is a match."""
    return any(matches_device(name) for _, name in devices.values())


class _ScanAttempt:
    """What one scan attempt found: a transport if it connected, and what it saw."""

    __slots__ = ("transport", "ran", "seen_names")

    def __init__(self, transport, ran, seen_names):
        self.transport = transport
        #: Whether the scan actually ran.  False means the platform refused it, which
        #: is the only situation where the bonded device is still worth trying.
        self.ran = ran
        self.seen_names = seen_names


# ---- transport --------------------------------------------------------------


class GattTransport:
    """One open GATT session to a BP1 Ultra."""

    def __init__(self, gatt, write_char, events, device_name=""):
        self._gatt = gatt
        self._write_char = write_char
        self._events = events
        self.device_name = device_name
        self._closed = False

    # -- lifecycle -----------------------------------------------------------

    @classmethod
    def connect(cls, request_mtu=REQUEST_MTU, scan_timeout=SCAN_TIMEOUT):
        """Find, connect to, and subscribe to a BP1 Ultra.

        Order matters here, and the scan comes first on purpose.

        A direct connect to the *bonded* device times out on this hardware: these buds
        are a dual-mode device holding a Classic audio link to the same phone, and the
        LE control server only answers a connection made from a device seen advertising.
        Measured, that makes the bonded route a guaranteed 15 s of dead waiting, while
        the scan finds the earbuds in about a second.  So:

        1. Scan, returning the moment a match appears (early exit, so the happy path is
           roughly a second, not the full timeout).
        2. Fall back to the bonded device only when the scan could not run at all -- on
           API <= 30 that means Location services are off, where it is the only route
           left.  When the scan ran and found nothing, the bonded route is skipped
           rather than burn another timeout on a path known not to work.
        """
        adapter = get_adapter()

        # 1. The scan route.  It returns the transport when it succeeds, so this must
        #    return immediately -- opening a second connection after one is already up
        #    is both pointless and fatal on this hardware.
        attempt = cls._try_scan(adapter, scan_timeout, request_mtu)
        if attempt.transport is not None:
            return attempt.transport

        if not attempt.ran:
            for device, name in cls._bonded_candidates(adapter):
                log.info("scan unavailable; trying the bonded %s", name)
                try:
                    return cls._open(device, name, request_mtu)
                except TransportError as exc:
                    log.warning("bonded connect to %r failed: %s", name, exc)
            raise DeviceNotFound([])

        # The scan ran and the earbuds were not advertising.
        raise DeviceNotFound(_baseus_names(find_bonded(adapter)) | set(attempt.seen_names))

    @staticmethod
    def _bonded_candidates(adapter):
        """Bonded devices whose name matches, in a stable order."""
        bonded = find_bonded(adapter)
        return [
            bonded[address]
            for address in sorted(bonded)
            if matches_device(bonded[address][1])
        ]

    @classmethod
    def _try_scan(cls, adapter, scan_timeout, request_mtu):
        """Scan for the earbuds and connect if they turn up advertising.

        Returns a ``_ScanAttempt`` carrying the transport (if one was opened), whether
        the scan actually ran, and the names seen.  Per-device errors are swallowed so
        the bonded route can still be tried when the scan never ran at all.
        """
        log.info("scanning for %ss", scan_timeout)
        try:
            seen = scan_briefly(adapter, scan_timeout)
        except AdapterUnavailable as exc:
            # Location services off is the usual cause on API <= 30.
            log.info("cannot scan (%s)", exc)
            return _ScanAttempt(transport=None, ran=False, seen_names=set())

        names = sorted({name for _, name in seen.values() if name})
        log.info("scan saw %d device(s): %s", len(seen), ", ".join(names) or "(none named)")
        seen_names = set(names)
        for address in sorted(seen):
            device, name = seen[address]
            if not matches_device(name):
                continue
            try:
                return _ScanAttempt(
                    transport=cls._open(device, name, request_mtu),
                    ran=True,
                    seen_names=seen_names,
                )
            except TransportError as exc:
                log.warning("connect to scanned %r failed: %s", name, exc)
        return _ScanAttempt(transport=None, ran=True, seen_names=seen_names)

    @classmethod
    def _open(cls, device, name, request_mtu):
        android = _Android.get()
        context = android.context
        events = GattEvents()

        gatt = None
        try:
            # autoConnect=False: we are connecting on demand, not asking the stack to
            # reconnect in the background.  The callback is the Java subclass that
            # forwards to the Python-side `events` interface.
            gatt = device.connectGatt(
                context,
                False,
                android.GattBridge(events),
                android.BluetoothDevice.TRANSPORT_LE,
            )
        except Exception as exc:
            raise ConnectionFailed(f"connectGatt(): {exc}") from exc
        if gatt is None:
            raise ConnectionFailed("connectGatt() returned no handle")

        try:
            if not events.connection_seen.wait(CONNECT_TIMEOUT):
                raise ConnectionFailed(
                    f"timed out connecting to {name or 'the earbuds'}; "
                    "make sure the charging case is open and no other app is holding them"
                )
            status, state = events.connection_state or (None, None)
            if state != android.BluetoothProfile.STATE_CONNECTED:
                raise ConnectionFailed(
                    f"connection state {state} (status {status}), expected connected"
                )
            events.connection_seen.clear()

            if not gatt.discoverServices():
                raise ConnectionFailed("discoverServices() was refused")
            if not events.services_discovered.wait(DISCOVER_TIMEOUT):
                raise ConnectionFailed("timed out discovering services")

            service = gatt.getService(android.uuid(SERVICE_UUID))
            if service is None:
                raise ServiceNotFound("control service not present on this device")
            write_char = service.getCharacteristic(android.uuid(WRITE_UUID))
            notify_char = service.getCharacteristic(android.uuid(NOTIFY_UUID))
            if write_char is None:
                raise ServiceNotFound("write characteristic not present on this device")
            if notify_char is None:
                raise ServiceNotFound("notify characteristic not present on this device")

            cls._enable_notifications(gatt, notify_char, events)
            cls._request_mtu(gatt, events, request_mtu)

            log.info("GATT connected to %s", name or "the earbuds")
            return cls(gatt, write_char, events, name or "")

        except TransportError:
            _teardown(gatt)
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced as a transport error
            _teardown(gatt)
            raise ConnectionFailed(str(exc)) from exc

    @staticmethod
    def _enable_notifications(gatt, notify_char, events):
        """Subscribe locally and switch notifications on at the far end.

        ``setCharacteristicNotification`` alone is not enough on most devices: the
        Client Characteristic Configuration descriptor has to be written as well, and
        that is asynchronous.
        """
        android = _Android.get()
        local = gatt.setCharacteristicNotification(notify_char, True)
        log.debug("setCharacteristicNotification -> %s", local)

        descriptors = notify_char.getDescriptors()
        count = descriptors.size() if descriptors is not None else 0
        log.debug("notify characteristic carries %d descriptor(s)", count)
        for index in range(count):
            descriptor = descriptors.get(index)
            if str(descriptor.getUuid().toString()).lower() != CCCD_UUID:
                continue
            descriptor.setValue(
                android.BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
            )
            pending = events._begin("writeDescriptor")
            issued = gatt.writeDescriptor(descriptor)
            log.debug("writeDescriptor issued=%s", issued)
            if not issued:
                pending.ok = False
                pending.event.set()
                log.warning("the notification descriptor write was refused")
            elif not pending.event.wait(NOTIFY_ENABLE_TIMEOUT):
                log.warning("descriptor write timed out; notifications may be off")
            else:
                log.debug("descriptor write reported %s", pending.ok)
            return
        log.warning("no CCCD descriptor found on the notify characteristic")

    @staticmethod
    def _request_mtu(gatt, events, request_mtu):
        """Raise the ATT MTU.  Only the EQ command needs more than the default 23
        bytes, so a refusal or a timeout here is logged and carried on without."""
        if not request_mtu:
            return
        pending = events._begin("requestMtu")
        try:
            if not gatt.requestMtu(request_mtu):
                log.info("requestMtu(%s) was refused", request_mtu)
                pending.ok = False
            elif not pending.event.wait(MTU_TIMEOUT):
                log.info("requestMtu(%s) timed out", request_mtu)
                pending.ok = False
        except Exception as exc:
            log.info("requestMtu(%s) failed: %s", request_mtu, exc)
            pending.ok = False
        finally:
            pending.event.set()

    # -- traffic -------------------------------------------------------------

    def send(self, data):
        """Write one command frame, awaiting the device's acknowledgement."""
        if self._closed or self._events.link_lost.is_set():
            raise Disconnected("the earbuds are not connected")
        android = _Android.get()
        characteristic = self._write_char
        try:
            # Python bytes marshal to a Java byte[] for the byte[] overload.
            if not characteristic.setValue(bytes(data)):
                raise TransportError("the device rejected the payload length")
            characteristic.setWriteType(
                android.BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
            )
        except TransportError:
            raise
        except Exception as exc:
            raise TransportError(f"could not stage the payload: {exc}") from exc

        pending = self._events._begin("writeCharacteristic")
        try:
            issued = self._gatt.writeCharacteristic(characteristic)
        except Exception as exc:
            pending.event.set()
            raise TransportError(f"writeCharacteristic() failed: {exc}") from exc
        if not issued:
            raise TransportError("writeCharacteristic() was refused")

        if not pending.event.wait(WRITE_TIMEOUT):
            raise TransportError("timed out writing to the earbuds")
        if not pending.ok:
            if self._events.link_lost.is_set():
                raise Disconnected("the earbuds disconnected")
            raise TransportError("the device rejected the write")

    def next_notification(self, timeout=None):
        """The next raw notification payload, or ``None`` if ``timeout`` elapsed.

        A timeout is not an error: the controller uses it to poll liveness, the way
        the desktop backend combines a notification timeout with a connectivity check.
        """
        try:
            return self._events.notifications.get(timeout=timeout)
        except queue.Empty:
            return None

    @property
    def is_connected(self):
        return not self._closed and not self._events.link_lost.is_set()

    def close(self):
        """Release the connection.  Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        log.info("closing GATT transport (%s)", self.device_name or "unknown device")
        _teardown(self._gatt)


def _teardown(gatt):
    for action in ("disconnect", "close"):
        try:
            getattr(gatt, action)()
        except Exception:
            pass


# ---- wake lock --------------------------------------------------------------


class PartialWakeLock:
    """Keeps the CPU awake while the app is visible.

    The buildozer ``android.wakelock`` option is deliberately not used: in the
    webview bootstrap it maps to ``SCREEN_BRIGHT_WAKE_LOCK``, which keeps the display
    on at full brightness instead of merely keeping the CPU alive.
    """

    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        android = _Android.get()
        context = android.context
        power = context.getSystemService(context.POWER_SERVICE)
        self._wake_lock = power.newWakeLock(
            android.PowerManager.PARTIAL_WAKE_LOCK, "baseus:ble"
        )

    @classmethod
    def acquire(cls):
        with cls._lock:
            if cls._instance is None:
                try:
                    cls._instance = cls()
                except Exception as exc:
                    log.warning("could not create a wake lock: %s", exc)
                    return None
            if not cls._instance._wake_lock.isHeld():
                cls._instance._wake_lock.acquire()
                log.info("partial wake lock acquired")
            return cls._instance

    @classmethod
    def release(cls):
        with cls._lock:
            if cls._instance is not None and cls._instance._wake_lock.isHeld():
                cls._instance._wake_lock.release()
                log.info("partial wake lock released")