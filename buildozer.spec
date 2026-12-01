[app]

# (str) Title of your application
title = Baseus

# (str) Package name
package.name = baseusapp

# (str) Package domain (needed for android packaging)
package.domain = org.local

# (str) python-for-android bootstrap.  ``webview`` serves the HTML/CSS UI in a native
# Android WebView and runs main.py on a background thread, which is what lets the BLE
# session block without freezing the interface.
p4a.bootstrap = webview

# (str) Source code where main.py and web/ live
source.dir = .

# (list) Source files to include by extension
source.include_exts = py,html,css,js,png,svg,json

# (list) Source files/dirs to exclude.  ``tests`` are host-side only, and everything
# else must stay out of the APK -- shipping a whole virtualenv here once bloated a
# sibling project's APK to 60 MB.
source.exclude_dirs = buildenv,build,.buildozer,bin,dist,tests,__pycache__,docs,java
source.exclude_exts = spec,md,sh,apk,log,java
source.exclude_patterns = *.pyc,*.pyo,*.log,*.apk,.env,build_apk.sh,p4a_hook.py,.gitignore

# (str) Application versioning
version = 0.1.0

# (list) Application requirements.  pyjnius -- which is what reaches Android's
# BluetoothGatt API -- ships inside the standard python3 bundle, so there is nothing
# else to add.
requirements = python3

# (str) Supported orientation
orientation = portrait

# (list) Permissions.
#
# BLUETOOTH/BLUETOOTH_ADMIN are the legacy install-time pair.  BLUETOOTH_CONNECT and
# BLUETOOTH_SCAN are the API 31+ runtime split; on Android 11 they simply do not exist
# and are ignored, which is why they are declared anyway.  ACCESS_FINE_LOCATION is
# what gates BLE *scanning* on API <= 30 -- it is only needed if the earbuds are not
# already bonded, because a bonded device connects with no scan at all.
android.permissions = BLUETOOTH,BLUETOOTH_ADMIN,BLUETOOTH_CONNECT,BLUETOOTH_SCAN,ACCESS_FINE_LOCATION,WAKE_LOCK

# (int) Target Android API.  33 keeps the API 31+ runtime Bluetooth permission path.
android.api = 33

# (int) Minimum Android API (Android 7.0+)
android.minapi = 24

# (bool) Copy libs instead of using virtualenv
android.copy_libs = 1

# (str) Android Java Activity entrypoint.  It must be a Java class name; this is the
# bootstrap's own activity, which runs main.py.
android.entrypoint = org.kivy.android.PythonActivity

# (str) Android window soft input mode
android.windowsoftinputmode = adjust_resize

# (int) Fullscreen (hides status bar)
android.fullscreen = 0

# (bool) Build no ABIs beyond the ones needed.  This phone is arm64-v8a only, which
# also roughly halves the build time and the APK.
android.archs = arm64-v8a

# (int) Don't use the wakelock option: in the webview bootstrap it maps to
# SCREEN_BRIGHT_WAKE_LOCK, which lights the display instead of keeping the CPU awake.
# main.py acquires a PARTIAL_WAKE_LOCK instead.
android.wakelock = 0

# (bool) Skip byte-compile for speed during debug builds
android.no_byte_compile_python = 0

# (str) python-for-android branch/tag
p4a.branch = master

# (str) python-for-android build hook.  Installs the Java glue in java/ into the
# generated dist before Gradle compiles it.
#
# This is required, not optional: android.bluetooth.BluetoothGattCallback is an
# abstract *class*, which the java.lang.reflect.Proxy that pyjnius uses to build Java
# objects from Python ones cannot implement.  java/org/baseus/GattEvents.java declares
# the callback surface as an interface (which Python can implement) and
# java/org/baseus/GattBridge.java is the one Java class that actually extends the
# Android callback and forwards across it.
p4a.hook = p4a_hook.py

[buildozer]

# (int) Log level (0 = error only, 1 = info, 2 = debug)
log_level = 2

# (int) Display warning if buildozer is run as root
warn_on_root = 1