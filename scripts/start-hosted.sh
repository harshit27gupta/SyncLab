#!/usr/bin/env bash
# Single trusted operator; use a private network to reach the host.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "$(uname -s)" != Linux || ! -c /dev/kvm || ! -r /dev/kvm || ! -w /dev/kvm ]]; then
  echo "Hosted worker requires a Linux host with accessible /dev/kvm." >&2
  exit 1
fi
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
export SYNCLAB_HOSTED=1
# Only one coordinator may access the dedicated AVD or queue.
exec 9>studio/worker.lock
flock -n 9 || { echo "Another worker is already running." >&2; exit 1; }
python3 -c 'import aiortc, av'
"$ANDROID_HOME/emulator/emulator" -accel-check
./scripts/setup-avd.sh
npm run build --prefix frontend
exec python3 studio/server.py
