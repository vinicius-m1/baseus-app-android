# Baseus BP1 Ultra - Android

A small, offline Android app for the **Baseus Bass BP1 Ultra** earbuds. Connect,
read the charge, switch noise control, and change the settings the earbuds already
support over the Bluetooth link you already have.

---

## Why this exists

The official Baseus app is bloated, closed-source and requires log-in and permissions
for managing the device. Pairing for audio already gives the phone everything it needs;
the control link underneath is plain local Bluetooth.

This app is an open-source alternative. One APK, roughly **12 MB**.

---

## Screenshots

| The main screen: noise control, battery, bass boost, read-only sound status |
|---|
| <a href="docs/screenshots/01-main.png"><img src="docs/screenshots/01-main.png" alt="ANC selected at strength 3, battery 100/100/90, bass boost off, and read-only low latency, spatial audio and wind reduction" width="260"></a> |


---

## What it does

**You can change:**

| Setting | Detail |
|---|---|
| Noise control | Off / ANC / Transparency, one tap each |
| ANC strength | 1–5, remembered by the device |
| Bass boost | Off, or level 1–3 |
| Volume limiter | On or off, with a 75–100 dB ceiling |
| Gestures | Double tap, triple tap, tap and hold, single tap — per bud |
| Ambient cycle | which modes the gesture steps through, in order |
| Sleep mode | idle power-down, and whether it announces itself |


---

## Hardware

Built and tested on a **Baseus Bass BP1 Ultra**, firmware **1.0.18**, against
Android 11 on an arm64-v8a phone. The BP1 Pro speaks a different, `AA`-framed
dialect and is deliberately not supported; if a session turns out to be a Pro, the
app reports it rather than sending commands it cannot guarantee.

---

## Install

Grab the APK from [Releases](../../releases) and install it. The earbuds must
already be **paired with your phone for audio**; the app connects to that bonded
device. The first run asks for the Bluetooth and location permissions it needs;
location is only used for BLE scanning on Android 11, and only matters if the buds
are not already bonded.

Turn **location services on** or the scan finds nothing on Android 11. This is the
single most common reason the app reports "no matching earbuds found".

## Build from source

```bash
./build_apk.sh android debug        # -> bin/baseusapp-0.1.0-arm64-v8a-debug.apk
adb install -r bin/baseusapp-0.1.0-arm64-v8a-debug.apk
```

Needs Python 3, the Android SDK/NDK, buildozer, and a JDK 17 or 21 (`build_apk.sh`
selects one automatically). Targets API 33, minimum API 24, arm64-v8a only.

```bash
python3 -m unittest discover -s tests -t .     # 91 tests, no phone needed
```


---


## Diagnostics

Logs go to logcat (`adb logcat -s python baseus`) and to
`files/app/logs/baseus.log`, which can be pulled off the device:

```bash
adb shell run-as org.local.baseusapp cat files/app/logs/baseus.log
```

The default level is INFO. Touch a file named `debug` in `files/app/` to raise the
app's loggers to DEBUG and see every frame on the wire:

```bash
adb shell run-as org.local.baseusapp touch files/app/debug
```

---

## Known limitations

- **The gesture table cannot be read back on firmware 1.0.18.** The device answers a
  gesture-state query with a short frame that does not match the layout the desktop
  project documented, and after a write it echoes the change rather than the stored
  setting. Gestures are therefore write-only here: the pickers open on "not set"
  instead of inventing a value. Writes are acked; reads are not understood. The full
  investigation is in [`docs/probe-findings.md`](docs/probe-findings.md).
- **Sleep mode is partly guessed.** `79 01 01` sets it, and the state reads back, but
  which event it announces and how long the timeout is were never confirmed, because
  confirming them means changing a setting on someone's earbuds.
- **Session responsiveness is intermittent.** Some sessions answer every query;
  others go mute after the first push. The app probes right after connecting and
  retries on the next one.
- **Only arm64-v8a** is built.

---

## Where the protocol comes from

This is a port of the BP1 Ultra support in
[`baseus-desktop`](https://github.com/elaxptr/baseus-desktop) (MIT), which was itself
built by reverse-engineering the official Baseus app. The packet tables it recovered
are reproduced in [`docs/protocol/`](docs/protocol/README.md) under that licence.

What is new here is everything Android: the BluetoothGatt transport, the Java
callback bridge, the localhost API, the UI, and the six features found by probing
the hardware directly — volume limiter, sleep mode, gesture assignment, ambient
cycle, dual-connection reporting and LDAC status.

## License

MIT — see [LICENSE](LICENSE). Portions derived from `baseus-desktop`, which is also
MIT.

**Not affiliated with or endorsed by Baseus.** "Baseus" and the earbud model names
are trademarks of their respective owners. This is an independent, unofficial client
for hardware you own; use it at your own risk.
