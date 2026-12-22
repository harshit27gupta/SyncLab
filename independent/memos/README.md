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

The manually dispatched GitHub Actions workflow runs ten clean/fault pairs with a 20-second observation window. Its job summary separates harness completion from test verdicts: a successful workflow may contain assertion failures. Artifacts are retained for 14 days. After a complete suite, a separate, owner-only evidence publication job checks the pinned app/server, trial coverage, matching aggregate reports, synthetic note markers, PNG hashes and metadata, and credential patterns before committing only the validated 20 original screenshots and 21 reports under docs/evidence. No APK, database, login data or raw request bodies are published. A failed validation leaves the evidence uncommitted for review.

## Keep-alive experiment

Run the separate fault-only experiment with `--repeat 10 --observe-seconds 20 --fault-only --keep-alive` and a separate output directory. The proxy permits persistent HTTP/1.1 on both legs when peers support it. Only the faulted response closes its client connection; trace fields identify actual reuse and whether the dropped response occurred on a reused connection. A configured policy alone is not evidence of reuse. New evidence includes the exact tested Git commit in the aggregate runner and every individual trial; tracked source must be committed before execution.
