"""The Baseus Bass BP1 Ultra Android app.

A port of the BP1 Ultra support in the ``baseus-desktop`` project:

* :mod:`baseus.crc` and :mod:`baseus.ultra` are the wire protocol, ported from
  ``baseus-protocol`` with its hardware-captured golden vectors reused as tests.
* :mod:`baseus.controller` is the session state machine, ported from ``device.rs``.
* :mod:`baseus.ble` is the Android side: ``BluetoothGatt`` over pyjnius, replacing
  the desktop's btleplug backend.
* :mod:`baseus.api` is the localhost JSON API the WebView UI talks to, replacing Tauri
  command invocations.
"""