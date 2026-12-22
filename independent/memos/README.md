# Independent Moe Memos adapter

Pinned app: [Moe Memos Android 2.2.0](https://github.com/mudkipme/MoeMemosAndroid/releases/tag/2.2.0). Pinned backend: [Memos 26.11.3](https://github.com/usememos/memos/releases/tag/26.11.3). APK and server binary remain outside the source repository. The test uses a disposable local SQLite data directory and synthetic account.

- `calibrate.py` runs the actual unmodified backend, drives a clean create then a fault + scripted retry, and checks note counts directly. This does **not** prove the Android app retries. 
- `android_trial.py` uses the dedicated SyncLab emulator, APK ingestion and fault proxy to run one actual UI Post action in each trial. It checks server state independently of the app. The 60-second observation window is bounded. If no fault or mutation occurs, report INCONCLUSIVE. The UI adapter is based on the pinned release's accessibility labels; it needs validation on an actual Android target before claiming an app result.
- [Hosted runner workflow example](../../docs/memos-android-workflow.example.yml) is intentionally inactive until its owner enables it; it is manually dispatched and bounded to 25 minutes. Verify GitHub Actions's included usage first. It uploads only synthetic reports and post-login screenshots. Neither APKs, generated credentials, device databases nor real notes belong in Git.

## Repeat validation

```bash
python3 independent/memos/android_trial.py --binary /path/to/memos --apk /path/to/moememos-v2.2.0.apk --output /path/to/private-evidence --repeat 10 --observe-seconds 20
```

This runs alternating clean/fault pairs against a fresh disposable server for the suite. Each trial has a unique note marker and verifies no matching note before its single Post; other synthetic notes may remain until teardown. Each trial writes a separate JSON report and screenshot, and the top-level report records the aggregate counts and completed coverage. If a trial cannot execute, it writes an inconclusive result and stops rather than claiming the remaining trials ran. The observation window is explicit.
