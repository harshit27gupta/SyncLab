# Validation and evidence guide

The maintained Python suites cover trace-derived candidate selection, one-shot response loss, backend-count verdicts, APK metadata/size validation, and bounded journey recording. Run all suites using the commands in the root README.

The local Studio workflow was exercised with the synthetic Android checkout fixture on a dedicated API 30 emulator. The following outcomes were observed against an independent SQLite-backed test service:

| Build | Recorded clean capture | Clean replay | Lost-response replay |
|---|---|---|---|
| Buggy retry key | 1 stored, PASS | 1 stored, PASS | 2 stored, ASSERTION_FAILED |
| Stable retry key | 1 stored, PASS | covered by the earlier fixture suite | 1 stored, PASS |

A lost-response replay produces two upstream POST attempts in both builds. Backend persistence distinguishes the vulnerable behavior from the fixed behavior. The original controlled fixture acceptance suite and trace-driven explorer are separate from these Studio workflow checks. No external production application was modified or targeted.

## Reproduce

Build both flavors with `-PstudioPort=18777`, start the dedicated AVD setup once, start `python3 studio/server.py` from the repository root, and leave Studio idle. Run:

```bash
python3 scripts/verify_studio.py
```

The script uses only the local Studio API, the two owned APKs, a temporary SQLite-backed fixture, and the dedicated emulator. It exercises the actual accessibility label and recorded coordinate, resets only its own ephemeral test database, checks direct server state, and stops the emulator. The verifier extends the individually observed workflow to check both clean and fault replays for each flavor. Do not point it at live services or an active device.

The generic backend oracle reports a count delta, not a universal semantic invariant. The developer must reset the real test app and backend between recorded replays. Internal third-party evidence is not part of the public source tree.
