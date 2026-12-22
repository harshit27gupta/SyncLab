#!/usr/bin/env bash
# Creates only SyncLab's isolated AVD; dependencies must be installed explicitly.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export ANDROID_AVD_HOME="$ROOT/avds"
AVDMANAGER="$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager"
case "$(uname -m)" in
  arm64|aarch64) ABI=arm64-v8a ;;
  x86_64) ABI=x86_64 ;;
  *) echo "Unsupported host architecture";exit 1;;
esac
IMAGE="system-images;android-30;google_apis;$ABI"
if [ ! -x "$AVDMANAGER" ] || [ ! -x "$ANDROID_HOME/emulator/emulator" ]; then
  echo "Install Android SDK command-line tools, emulator and platform-tools first.";exit 1
fi
if [ ! -d "$ANDROID_HOME/system-images/android-30/google_apis/$ABI" ]; then
  echo "Install image explicitly: $ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager '$IMAGE'";exit 1
fi
mkdir -p "$ANDROID_AVD_HOME"
if [ -f "$ANDROID_AVD_HOME/SyncLab_Test_API30.ini" ]; then
  echo "SyncLab AVD already exists; leaving it unchanged.";exit 0
fi
echo no | "$AVDMANAGER" create avd -n SyncLab_Test_API30 -k "$IMAGE"
echo "Dedicated AVD created. Run python3 studio/server.py."
