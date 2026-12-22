# SyncLab

**Mobile resilience testing, backed by real application state.**

Network failures don't always mean an operation failed. A server may successfully create an order while its response is lost, causing a mobile client to retry and accidentally create a duplicate. SyncLab helps developers make that failure reproducible, inspect network evidence, and verify whether the real backend state still satisfies an invariant.

SyncLab is a local Android developer tool, not a UI testing mock. Its MVP owns a dedicated Android emulator, accepts a trusted APK, records a UI journey, discovers successful mutation endpoints, injects a chosen response-loss fault, and checks a configurable backend assertion. No production credentials or data should be used.

## Architecture

```mermaid
flowchart LR
  UI[React / Vite Studio] -->|Local control API| S[Python Studio coordinator]
  S --> U[APK upload / manifest inspector]
  S --> D[Dedicated AVD and ADB]
  U --> D
  D -->|App HTTP requests| P[Fault-injection reverse proxy]
  P -->|Loopback only| B[Developer test backend]
  P --> T[Request timeline]
  S -->|Independent read-only GET| B
  S --> O[State-count oracle]
  T --> E[Evidence and verdict]
  O --> E
  S --> R[Journey recorder / replay]
  R --> D
  E --> UI
```

| Layer | Responsibility |
|---|---|
| Studio UI (React, Vite, JavaScript, HTML, CSS) | APK selection, device preview, fault configuration, journey recorder, reports |
| Local coordinator | Validates control requests; owns dedicated emulator lifecycle; manages jobs |
| APK ingestion | Bounded upload, manifest inspection via Android SDK, SHA-256, detected launcher |
| Device bridge | ADB scoped to SyncLab_Test_API30 (emulator-5590), screenshot/tap/text/back |
| Fault engine | Local HTTP reverse proxy; method/path/occurrence matching; withholds one successful response |
| Explorer | Observes mutations from a clean journey; proposes replay candidates |
| Oracle | Independent direct backend read and expected filtered row-count delta |
| Evidence | JSON trace, fault application status, count assertion and reproducible journey |

### Failure model

1. A developer specifies an isolated test backend and a UI journey.
2. A normal run forwards all responses and records successful mutation routes.
3. A fault run forwards a selected request to the backend, reads the complete successful response, then intentionally drops the downstream connection.
4. A client may retry. Trace fingerprints correlate request bodies without retaining their contents.
5. The oracle reads the backend directly, bypassing the proxy.
6. **PASS** / **ASSERTION_FAILED** use the configured delta; **INCONCLUSIVE** is reported when there is no independent assertion, the intended fault did not fire, or evidence is insufficient. A repeated request alone does not establish duplicate persistence.

## Getting started

Requirements: Node.js 22.12+, npm, Python 3.10+, Android SDK platform-tools, emulator, command-line tools, API 30 Google APIs system image matching host architecture, and Android SDK build-tools (aapt). Mac is the tested host. On a different host set ANDROID_HOME to the SDK path.

```bash
export ANDROID_HOME="$HOME/Library/Android/sdk"
./scripts/setup-avd.sh
npm ci --prefix frontend
npm run build --prefix frontend
python3 studio/server.py
```

Open **http://127.0.0.1:18778**. Studio serves the built React frontend directly. For development, see the [frontend guide](frontend/README.md). Studio only binds to loopback. Never expose the control API or proxy to the internet.

### Test your own app

1. Choose or drag a trusted **single APK** into the dashboard; SyncLab reads manifest metadata, detects a launchable activity, and retains the uploaded APK only on your local machine.
2. Start the dedicated emulator and click **Install & launch**.
3. Run your own isolated backend, and configure the debug app's endpoint to `http://10.0.2.2:18777`. The proxy forwards to the local test backend port that you supply.
4. Start clean capture. Optionally configure a read-only JSON GET oracle with nested array key, exact filter, and expected count delta.
5. Start recording, use the on-screen emulator controls to perform one intended operation, wait for network activity to settle, and save the journey. Save the clean trace.
6. Reset app and backend state to the recording's starting point. Select a discovered successful mutation and replay a fault. Compare independent backend counts and inspect the saved trace.

A recording is coordinate-based and assumes the same uploaded APK, screen layout and initial state. Text recording is for synthetic test input, never credentials. A developer must reset backend state; Studio does not guess or delete application data.

## Example: synthetic checkout fixture

The repository includes a small Android checkout app with buggy/fixed retry flavors, a SQLite-backed synthetic server, acceptance harness and trace-driven exploration experiment. Nothing is required from a real business service.

Use JDK 21 (Android Studio bundled JDK works) and Gradle 9.4.1 with Android SDK compile platform 35:

```bash
cd android
gradle :app:assembleBuggyDebug :app:assembleFixedDebug -PstudioPort=18777
cd ..
python3 studio/server.py
```

Click **Run comparison demo** to execute clean and fault trials against both locally built APKs. Studio creates its own temporary test backend, records a real checkout journey, collects evidence and stops its dedicated emulator. For manual testing, start `python3 studio/fixture_backend.py` in a separate terminal. The fixture backend's local default port is 18779; set it in Studio; point the oracle at `/test/orders`, list key `orders`, delta 1. Upload either APK from `android/app/build/outputs/apk/`. Use **Place order**, restart app between trials, and reset the fixture backend with the documented local reset endpoint. The intentionally buggy build changes its idempotency key on retry; the fixed build keeps it stable.

The existing command-line acceptance and exploration harness expects the default proxy port 8765, so build without `-PstudioPort` when running those tests. See [Studio setup details](studio/README.md) for commands.

### Independent application adapter

The local repository also contains optional test-adapter source for an independently built Android app and its self-hosted test backend. That adapter requires the developer to separately obtain its upstream APK/backend and configure private synthetic fixtures. Third-party source, APKs, backend databases, credentials and raw evidence are deliberately not committed.

## Testing

```bash
python3 -m unittest -v test_explorer
python3 -m unittest discover -s independent -p 'test_*.py' -v
python3 -m unittest discover -s studio -p 'test_*.py' -v
npm run lint --prefix frontend
npm run format:check --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
# Optional Python development tools:
python3 -m pip install -r requirements-dev.txt
ruff check
ruff format --check
```

The local Android acceptance harness has two debug builds and independently reads the server's persisted synthetic state. 55 original Android acceptance trials plus 25 exploration and 8 regression trials matched the defined expectations (88 controlled fixture trials total); the isolated independent-app experiment was separate. The [CI workflow example](docs/ci-workflow.example.yml) can be activated separately; real Android tests require a local SDK and emulator and are not represented as cloud CI results. See [validation and reproduction](docs/validation.md) for the Studio upload → record → replay → oracle workflow.

## Scope and limitations

- Android HTTP test endpoints only. This is not a transparent TLS interceptor and does not bypass certificate pinning.
- Single APK, not split APK bundles or AABs. Compatibility depends on OS/API/ABI and app configuration.
- The emulator is isolated from other attached AVDs and physical devices, but an uploaded application may itself attempt external network calls; only run trusted debug builds configured for test infrastructure.
- Coordinate-based journey replay is not universally deterministic; the current generic backend oracle is an unauthenticated local JSON count, not a general consistency checker.
- Automatic mutation suggestions are trace-derived, not AI discovery of every possible edge case. iOS, generalized assertions, distributed device pools and richer network fault models are future work.

Local uploads, recordings, reports, binaries, credentials, runtime databases and emulator state are excluded from Git. The repository contains readable component source, not generated/minified JavaScript bundles.
