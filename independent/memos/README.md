# Independent Moe Memos adapter

Pinned app: [Moe Memos Android 2.2.0](https://github.com/mudkipme/MoeMemosAndroid/releases/tag/2.2.0) (APK SHA-256 `4e260f299c791548256b3ad9cc6631d9c7dea6c0b6b6ad388e6bb16f27d8ac24`). Pinned backend: [Memos 26.11.3](https://github.com/usememos/memos/releases/tag/26.11.3); select the binary for your OS and architecture and verify its upstream checksum. The APK and binary remain outside the source repository. The test uses a disposable local SQLite data directory and synthetic account.

- `calibrate.py` exercises the backend with a scripted retry; it does not prove Android app behavior.
- `android_trial.py` uses the dedicated SyncLab emulator and actual app UI with accessibility selectors, independent server counts and a bounded observation window. It has completed the local and hosted trials below.
- The [active GitHub Actions workflow](../../.github/workflows/memos-android.yml) is manually dispatched and bounded to 30 minutes for Android plus a separate five-minute publication job. [Run #5](https://github.com/harshit27gupta/SyncLab/actions/runs/51150759130) completed all 20 trials and both jobs successfully.

## Verified evidence

| Environment | Clean verdicts | Fault verdicts | Published evidence |
|---|---|---|---|
| Local, close | 10 PASS | 10 ASSERTION_FAILED | [20 trials](../../docs/evidence/moememos-2.2.0/) |
| Local, keep-alive | Not run | 10 ASSERTION_FAILED | [10 trials](../../docs/evidence/moememos-2.2.0-keepalive/) |
| Linux KVM Actions #5 | 10 PASS | 10 ASSERTION_FAILED | [20 trials](../../docs/evidence/memos-hosted-run-51150759130/) |
| Linux KVM Actions #6 (schema 1.4) | 10 PASS | 10 ASSERTION_FAILED | [20 trials](../../docs/evidence/memos-hosted-run-51156412298/) |

The first 50 trials predate measured UI actions. Run #6 added 20 measured schema 1.4 trials; the post-drain final sample and common clock in schema 1.5 are not yet tested on real Android. The strengthened gate was run retrospectively against all four original datasets, including the explicit fault-only suite; all passed. All fault failures were duplicate note persistence. See [the root-cause analysis](../../README.md#why-it-happens) and [validation/provenance](../../docs/validation.md) for limitations.

## Reproduce

Install the Android SDK and dedicated AVD as described in the [root README](../../README.md#run-locally). From a clean, committed checkout:

```bash
python3 independent/memos/android_trial.py --binary /path/to/memos --apk /path/to/moememos-v2.2.0.apk --output /path/to/private-evidence --repeat 10 --observe-seconds 20
```

This runs alternating clean/fault pairs against a freshly bootstrapped disposable server for the suite. Every trial uses its own synthetic marker and verifies zero matching records before Post; previous synthetic notes may remain until teardown. Each trial writes JSON and an original screenshot. If a trial cannot execute, the report is INCONCLUSIVE and remaining trials are not claimed. Source commit is recorded in the aggregate and each new report; schema 1.4 measures successful driver actions and the resumed app check (earlier evidence is unchanged).

The manually dispatched workflow uses the same 20-trial command, summarizes clean and fault verdicts separately from execution status, retains artifacts for 14 days and publishes only validated synthetic JSON and screenshots in an owner-dispatched publication job. No APKs, generated credentials, device databases or real notes belong in Git.

## Keep-alive experiment

Use `--repeat 10 --observe-seconds 20 --fault-only --keep-alive` and a different output directory. Persistent HTTP/1.1 is permitted on both legs when peers support it. A fault closes its client connection. All ten observed retries used a reused downstream connection (request #6), and the upstream connection was reused as well; the initial lost response was on a fresh socket. Testing a lost response on a pre-warmed socket is a separate experiment, not claimed here.
