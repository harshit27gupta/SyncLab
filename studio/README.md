# SyncLab Studio (local MVP)
Run on the Mac with the existing SyncLab AVD and fixture:
```sh
cd ~/SyncLab
npm ci --prefix frontend
npm run build --prefix frontend
python3 studio/server.py
```
Open http://127.0.0.1:18778. Stop the terminal process with Ctrl-C. None of the test evidence is published on the public prototype.

## First-run comparison
Build both fixture flavors with `-PstudioPort=18777` as described in the root README. Click **Run comparison demo**. Studio executes four actual Android trials (clean and lost-response for each build), independently checks the synthetic backend count and saves screenshot evidence. It stops its own emulator and backend when done.

## Optional independent app adapter
Click **Run clean control** or **Run lost-response test** only if the independent upstream APK and local test backend have already been set up. Studio boots only SyncLab_Test_API30/emulator-5590, starts the synthetic local Grocy server & HTTP fault proxy, launches the already installed upstream Grocy app, taps a single Save with a unique note, checks direct server state, writes a JSON report, and stops the lab and emulator. Existing Grocy credentials and seeded database remain local (not included in checkpoints). The optional adapter expects the upstream app installed and logged in to the synthetic local backend. Refer to upstream installation documentation; no third-party source, credentials or test database is included.

## Your own debug app
1. Start the dedicated emulator. Upload a local APK, inspect its metadata, then install and launch the detected activity.
2. Start your own local **test** backend; configure the debug APK to use http://10.0.2.2:18777. Studio never installs apps on an existing work or physical device.
3. Set backend port, method, path and successful response occurrence. Clean capture forwards every response. Fault capture withholds exactly the selected successful response, after upstream completion.
4. Use the emulator image, tap, text, and back controls, and inspect the live request timeline. For automated replay, record actions during a clean capture, save the journey and trace, reset the app and test backend, then pick a discovered mutation candidate.
5. Optionally expand **independent backend assertion** and provide a local read-only GET path returning a JSON array (or a nested list key such as data.orders), optional exact field/value filter, and expected count delta. Studio takes a direct pre-run count before the proxy starts and another count when you save after one intended app operation. Use an isolated test dataset and wait for the operation/retries to settle.
6. Save trace. A configured assertion that has evidence of a successful mutation and (if planned) an injected fault produces PASS or ASSERTION_FAILED based on the independent count delta. Without a successful oracle or observed planned fault, it remains INCONCLUSIVE. Reports persist under studio/runs. The generic oracle supports simple JSON counts without auth headers; richer or authenticated assertions need a custom adapter.

This is an HTTP-only local developer MVP, not universal interception, iOS support, app-agnostic automation, or arbitrary backend correctness checks. No production traffic should be routed through it. No credentials/request bodies/response bodies are logged in the trace. A local-only CSRF token gates control endpoints. Never expose the Studio port via a public tunnel.

## Synthetic fixture
Use the root README to build with -PstudioPort=18777. Start python3 studio/fixture_backend.py, configure upstream port 18779, oracle GET /test/orders and list key orders. After each run, POST http://127.0.0.1:18779/test/reset (clears only this temporary fixture). Restart the uploaded app in Studio before replay.
