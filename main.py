"""Android entry point for the Baseus BP1 Ultra app.

python-for-android's webview bootstrap runs this file on a background thread named
``PythonThread`` while the Android main thread drives the WebView, so blocking calls
here are fine -- and every Bluetooth callback lands on the main thread instead, where
it only queues data.

What this does:

1. Route logs to logcat (``adb logcat -s python baseus`` sees them) and to a file in
   the app's private directory, so a failure can be pulled off the device.
2. Ask for the Bluetooth permissions.
3. Start the BLE controller thread.
4. Serve the UI API, which is where the bootstrap's WebView points.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time

# The app's assets are unpacked next to this file; make sure it is importable
# regardless of the interpreter's working directory.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

LOG_TAG = "baseus"
#: Where the webview bootstrap points its WebView.  python-for-android sets this in
#: ``WebViewLoader.java``; it is not configurable from buildozer.spec.
API_PORT = 5000

log = logging.getLogger(LOG_TAG)


def setup_logging():
    """Log to stdout, which python-for-android forwards to logcat, plus a file inside
    the app's private directory so a failure can be pulled off the device.

    The level is INFO by default.  The module keeps its ``log.debug`` calls -- raw
    frames and per-request traffic are the first things worth seeing when something
    misbehaves -- but they are silent unless the level is turned up, so a normal run
    stays readable.  Drop a ``debug`` file in the app directory to raise the level.
    """
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(handler)

    try:
        log_dir = os.path.join(_app_files_dir(), "logs")
        os.makedirs(log_dir, exist_ok=True)
        file_handler = logging.FileHandler(
            os.path.join(log_dir, "baseus.log"), encoding="utf-8"
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        root.addHandler(file_handler)
        log.info("also logging to %s", file_handler.baseFilename)
    except Exception as exc:  # noqa: BLE001 - logging must never stop the app
        print(f"could not open a log file: {exc}", flush=True)

    debug_marker = os.path.join(_app_files_dir(), "debug")
    if os.path.exists(debug_marker):
        for name in ("baseus", "baseus.api", "baseus.ble", "baseus.controller"):
            logging.getLogger(name).setLevel(logging.DEBUG)
        log.warning("debug logging enabled by the marker file; remove it to go quiet")


def _app_files_dir():
    """The app's private directory, which is the working directory on Android."""
    for candidate in (os.getcwd(), _HERE):
        if candidate and os.access(candidate, os.W_OK):
            return candidate
    return _HERE


# ---- permissions ------------------------------------------------------------
# Only the bonded-device path is required to connect to the earbuds, because these
# buds are already paired with the phone for audio.  Scanning is the fallback and is
# what needs the scan permission.

_BLUETOOTH = "android.permission.BLUETOOTH"
_BLUETOOTH_ADMIN = "android.permission.BLUETOOTH_ADMIN"
_BLUETOOTH_CONNECT = "android.permission.BLUETOOTH_CONNECT"
_BLUETOOTH_SCAN = "android.permission.BLUETOOTH_SCAN"
_ACCESS_FINE_LOCATION = "android.permission.ACCESS_FINE_LOCATION"


def _android():
    """Android classes, or ``None`` when not running on Android."""
    try:
        from jnius import autoclass
    except Exception:
        return None
    return {
        "autoclass": autoclass,
        "Build": autoclass("android.os.Build"),
        "PythonActivity": autoclass("org.kivy.android.PythonActivity"),
    }


def _sdk_int(android):
    """``Build.VERSION.SDK_INT``, or ``None`` if it cannot be read.

    Two spellings are tried because pyjnius resolves nested static classes through
    reflection and the ``$`` form is the one the docs show.
    """
    try:
        return android["autoclass"]("android.os.Build$VERSION").SDK_INT
    except Exception:
        pass
    try:
        return android["Build"].VERSION.SDK_INT
    except Exception:
        return None


def request_permissions():
    """Ask for whatever the Bluetooth code needs.  Safe to call repeatedly."""
    try:
        android = _android()
        if android is None:
            log.info("not running on Android; no permissions to request")
            return
        activity = android["PythonActivity"].mActivity
        if activity is None:
            log.warning("no activity available to request permissions with")
            return

        sdk = _sdk_int(android)
        if sdk is None:
            # Unknown platform: ask for everything rather than risk under-asking.
            wanted = [_BLUETOOTH, _BLUETOOTH_ADMIN, _ACCESS_FINE_LOCATION]
        elif sdk >= 31:
            # Android 12 split Bluetooth into runtime permissions.
            wanted = [_BLUETOOTH_CONNECT, _BLUETOOTH_SCAN]
        elif sdk >= 23:
            # Older releases gate BLE scanning behind location permission.
            wanted = [_ACCESS_FINE_LOCATION]
        else:
            wanted = [_BLUETOOTH, _BLUETOOTH_ADMIN]

        missing = []
        for permission in wanted:
            try:
                granted = activity.checkSelfPermission(permission)
            except Exception:
                # A permission this platform has never heard of reads as denied.
                granted = -1
            # 0 is android.content.pm.PackageManager.PERMISSION_GRANTED.
            if granted != 0:
                missing.append(permission)
        if not missing:
            log.info("all Bluetooth permissions already granted (SDK %s)", sdk)
            return
        log.info("requesting %s on SDK %s", missing, sdk)
        activity.requestPermissions(missing, 1)
    except Exception as exc:  # noqa: BLE001 - never block startup on permissions
        log.warning("could not request permissions: %s", exc)


def acquire_wake_lock(enabled=True):
    """Hold a partial wake lock so commands keep working with the screen off.

    python-for-android's ``android.wakelock`` option deliberately avoided: in the
    webview bootstrap it maps to ``SCREEN_BRIGHT_WAKE_LOCK``, which lights the display
    instead of merely keeping the CPU awake.
    """
    if not enabled:
        return
    try:
        from baseus.ble import PartialWakeLock

        PartialWakeLock.acquire()
    except Exception as exc:  # noqa: BLE001 - optional, never fatal
        log.warning("could not acquire a wake lock: %s", exc)


def main():
    setup_logging()
    log.info("Baseus BP1 Ultra starting (python %s)", sys.version.split()[0])
    log.info("cwd=%s files=%s", os.getcwd(), _HERE)

    request_permissions()
    acquire_wake_lock()

    from baseus.api import serve_forever
    from baseus.controller import Controller

    controller = Controller()

    # The controller must run on THIS thread, not one of its own.  Creating the
    # pyjnius proxy for the BluetoothGatt callback resolves the class through
    # JNIEnv.FindClass, which Android answers with the classloader of the nearest Java
    # frame -- and only this thread has one that belongs to the app.  See the
    # "Threading constraint" note in baseus/ble.py.
    api_thread = threading.Thread(
        target=serve_forever, args=(controller,),
        kwargs={"port": API_PORT},
        name="baseus-api", daemon=True,
    )
    api_thread.start()
    log.info("api thread started; controller taking over the main thread")

    try:
        controller.run_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.stop()
        controller.join(timeout=5)
    log.info("Baseus BP1 Ultra stopped")


if __name__ == "__main__":
    main()