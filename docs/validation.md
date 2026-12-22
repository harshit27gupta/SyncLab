# Validation and evidence guide

The maintained Python suites cover trace-derived candidate selection, one-shot response loss, backend-count verdicts, APK metadata/size validation, and bounded journey recording. Run all suites using the commands in the root README.

The local Studio workflow was exercised with the synthetic Android checkout fixture on a dedicated API 30 emulator. The following outcomes were observed against an independent SQLite-backed test service:

| Build | Recorded clean capture | Clean replay | Lost-response replay |
|---|---|---|---|
| Buggy retry key | 1 stored, PASS | 1 stored, PASS | 2 stored, ASSERTION_FAILED |
| Stable retry key | 1 stored, PASS | 1 stored, PASS | 1 stored, PASS |

A lost-response replay produces two upstream POST attempts in both builds. Backend persistence distinguishes the vulnerable behavior from the fixed behavior. The original controlled fixture acceptance suite and trace-driven explorer are separate from these Studio workflow checks. No external production application was modified or targeted.

The React production build was verified through a local Chromium smoke test, including changing saved reports and checking the matching transport timeline.

## Reproduce

Build both flavors with `-PstudioPort=18777`, start the dedicated AVD setup once, build the React frontend, start `python3 studio/server.py` from the repository root, and leave Studio idle. Run:

```bash
python3 scripts/verify_studio.py
```

The script uses only the local Studio API, the two owned APKs, a temporary SQLite-backed fixture, and the dedicated emulator. It exercises the actual accessibility label and recorded coordinate, resets only its own ephemeral test database, checks direct server state, and stops the emulator. The complete verifier was run successfully for both clean and fault replays for each flavor. The one-click showcase separately reproduced the same four outcomes, with screenshots tied to each report. Do not point it at live services or an active device.

The generic backend oracle reports a count delta, not a universal semantic invariant. The developer must reset the real test app and backend between recorded replays. Internal third-party evidence is not part of the public source tree.
