"""python-for-android build hook for the Baseus Android app.

Installs the Java glue in ``java/`` into the generated dist so Gradle compiles it into
the APK alongside the bootstrap's own sources.

Why glue is needed at all
--------------------------
``android.bluetooth.BluetoothGattCallback`` is an abstract **class**, not an interface,
and pyjnius builds Java objects from Python ones with ``java.lang.reflect.Proxy``,
which cannot subclass anything.  ``org/baseus/GattEvents.java`` therefore declares the
callback surface as a plain interface -- something Python can implement -- and
``org/baseus/GattBridge.java`` is the one Java class that actually extends the Android
callback and forwards across it.

The hook runs from the dist directory, the same way the sibling project's hook does,
and is idempotent so repeated builds and ``android clean`` are both safe.
"""

from pathlib import Path

_MARKER = "// baseus: java glue installed"


def _source_dir():
    """The project's ``java/`` directory.

    The hook runs with the dist as the working directory, so the project root is found
    by walking up from this file instead.
    """
    hook_path = Path(__file__).resolve()
    return hook_path.parent / "java"


def before_apk_build(toolchain):
    source = _source_dir()
    if not source.is_dir():
        print(f"[p4a_hook] no java glue directory at {source}, skipping")
        return

    # p4a runs hooks from inside the dist, but be forgiving about the working directory.
    dist_dir = Path.cwd()
    target_root = dist_dir / "src" / "main" / "java"
    if not target_root.is_dir():
        # Fall back to the nearest dist that looks like the one being built.
        candidates = sorted(dist_dir.glob("*/src/main/java"))
        candidates += sorted(Path.cwd().glob("../*/src/main/java"))
        target_root = next((path for path in candidates if path.is_dir()), None)
        if target_root is None:
            print("[p4a_hook] could not find a dist src/main/java directory, skipping")
            return

    installed = 0
    for java_file in sorted(source.rglob("*.java")):
        destination = target_root / java_file.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and _MARKER in destination.read_text(encoding="utf-8"):
            continue
        text = java_file.read_text(encoding="utf-8")
        if _MARKER not in text:
            text = f"{_MARKER}\n{text}"
        destination.write_text(text, encoding="utf-8")
        installed += 1
        print(f"[p4a_hook] installed {destination.relative_to(target_root)}")

    if installed == 0:
        print("[p4a_hook] java glue already installed")
    else:
        print(f"[p4a_hook] installed {installed} java source file(s)")


def after_apk_build(toolchain):
    pass