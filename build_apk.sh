#!/usr/bin/env bash
# Build the Android APK.
#
# Two host-specific problems this works around:
#
#   1. Gradle needs JDK 17 or 21.  A system default of OpenJDK 25 or newer fails
#      outright: its class file version is one Gradle 8.x refuses to load.
#   2. buildozer must run from its own virtualenv, with no other venv leaking in.
#
# Set BASEUS_BUILDENV to reuse an existing buildozer virtualenv rather than creating
# one inside this directory (the first build otherwise downloads a toolchain and
# takes a while).
#
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

BUILDENV="$ROOT_DIR/buildenv"
if [[ ! -x "$BUILDENV/bin/buildozer" ]]; then
  if [[ -n "${BASEUS_BUILDENV:-}" && -x "$BASEUS_BUILDENV/bin/buildozer" ]]; then
    BUILDENV="$BASEUS_BUILDENV"
    echo "[build_apk] reusing the toolchain at $BUILDENV"
  else
    echo "[build_apk] no toolchain found; creating $ROOT_DIR/buildenv (this takes a while)"
    python3 -m venv "$BUILDENV"
    "$BUILDENV/bin/pip" install --quiet --upgrade pip setuptools wheel
    "$BUILDENV/bin/pip" install --quiet buildozer cython
  fi
fi

# Isolate from any active external virtualenv
unset VIRTUAL_ENV VIRTUAL_ENV_PROMPT PYTHONHOME PYTHONPATH
# shellcheck source=/dev/null
source "$BUILDENV/bin/activate"

# Gradle 8.x / AGP 8.x require JDK 17 or 21 (system default Java 25 fails with class
# file version 69).
select_jdk() {
  local candidates=(
    "/usr/lib/jvm/java-21-openjdk-amd64"
    "/usr/lib/jvm/java-17-openjdk-amd64"
    "/usr/lib/jvm/openjdk-17"
    "$HOME/.sdkman/candidates/java/current"
  )
  for dir in "${candidates[@]}"; do
    if [[ -x "$dir/bin/java" ]]; then
      echo "$dir"
      return 0
    fi
  done
  return 1
}

if [[ -z "${JAVA_HOME:-}" ]] || [[ "$("$JAVA_HOME/bin/java" -version 2>&1 || true)" =~ \"2[5-9]\. ]]; then
  if jdk_dir="$(select_jdk)"; then
    export JAVA_HOME="$jdk_dir"
  fi
fi

if [[ -n "${JAVA_HOME:-}" ]]; then
  export PATH="$JAVA_HOME/bin:$PATH"
fi

echo "[build_apk] BUILDENV=$BUILDENV"
echo "[build_apk] JAVA_HOME=${JAVA_HOME:-system}"
echo "[build_apk] java=$(command -v java)"
echo "[build_apk] buildozer=$(command -v buildozer)"

exec buildozer "${@:-android debug}"