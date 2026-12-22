# SyncLab

SyncLab tests Android app resilience by recording a real UI journey, injecting a network failure after a successful backend mutation, and replaying the journey. It independently reads the backend state to detect inconsistent outcomes such as duplicate records and saves JSON traces and screenshots as evidence.

## Moe Memos 2.2.0: reproduced duplicate notes

One synthetic note creation via the Android UI against Memos 26.11.3, with a 20-second observation window and independent server read. The fault forwards the create request, receives the successful response, then drops the connection before delivering that response to the app.

| Experiment | Clean PASS | Fault PASS | Fault duplicates | Evidence |
|---|---:|---:|---:|---|
| Local, connection close | 10/10 | 0/10 | 10/10 | [20 trials](docs/evidence/moememos-2.2.0/) |
| Local, keep-alive enabled | — | 0/10 | 10/10 | [10 fault trials](docs/evidence/moememos-2.2.0-keepalive/) |
| GitHub Actions Linux KVM, run #5 | 10/10 | 0/10 | 10/10 | [20 trials](docs/evidence/memos-hosted-run-51150759130/) · [Actions summary](https://github.com/harshit27gupta/SyncLab/actions/runs/51150759130) |
| GitHub Actions Linux KVM, run #6 (schema 1.4) | 10/10 | 0/10 | 10/10 | [20 trials](docs/evidence/memos-hosted-run-51156412298/) · [Actions summary](https://github.com/harshit27gupta/SyncLab/actions/runs/51156412298) |

The first 50 trials completed before measured UI action logging; run #6 adds 20 schema 1.4 trials with measured UI actions. Every fault trial in all four sets persisted two notes with distinct server IDs. All four datasets passed the strengthened evidence gate retrospectively; originals remain unchanged. Run #6 predates the newer schema 1.5 post-drain final server sample, which has not yet been exercised in a real Android run. The keep-alive run observed a retry on a reused connection in all ten trials, but the dropped response itself was on a fresh connection. A green Actions tick means the harness completed, not that no bug was found. See [validation and evidence provenance](docs/validation.md).

<img src="docs/evidence/moememos-2.2.0/01-fault/fault-after.png" width="300" alt="Original Android screenshot of two identical synthetic notes">

### Why it happens

Source analysis of the exact Moe Memos 2.2.0 release explains the observed duplicate:

1. Creating a memo saves a local row with no remote ID and a pending sync ([local creation, lines 119–145](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/data/repository/SyncingRepository.kt#L119-L145)).
2. The server creates the note, but the lost response prevents successful reconciliation and assignment of its remote ID ([create response and reconciliation, lines 651–687](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/data/repository/SyncingRepository.kt#L651-L687)).
3. The next sync matches by remote ID only, so the unmatched server copy is imported ([match and import, lines 471–485](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/data/repository/SyncingRepository.kt#L471-L485); [new local identifier and insert, lines 804–838](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/data/repository/SyncingRepository.kt#L804-L838)).
4. The original pending local row still has no remote ID. Sync forces another create ([pending local rows, lines 557–565](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/data/repository/SyncingRepository.kt#L557-L565)), producing a second server record.

The memo list calls [`loadMemos()` when composed](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/ui/page/memos/MemosList.kt#L193-L195); its [default auto-sync path](https://github.com/mudkipme/MoeMemosAndroid/blob/0ba03172e63571258d220a0635234f355b6bce3e/app/src/main/java/me/mudkip/moememos/viewmodel/MemosViewModel.kt#L125-L140) calls `memoService.sync(false)` after checking compatibility. This is a source-confirmed trigger consistent with the observed GETs, not proof that this particular coroutine initiated the second sync in every trial.

This mechanism is supported by the pinned upstream source and observed POST → GETs → POST trace, independent server counts and screenshots; the APK's private database was not instrumented.

## How it works

```mermaid
flowchart LR
  UI[React Studio] --> S[Python coordinator]
  S --> D[Dedicated Android emulator]
  D --> P[HTTP fault proxy]
  P --> B[Isolated backend]
  S -->|Independent GET| B
  P --> E[Network trace]
  S --> E
  E --> R[JSON report and screenshot]
  R --> UI
```

The proxy matches a chosen successful mutation by method, path and occurrence, withholds its response and closes the client connection. PASS requires the expected backend count; ASSERTION_FAILED records a mismatch, and INCONCLUSIVE covers missing evidence or an unapplied fault.

## Run locally

Requires Node.js 22.12+, npm, Python 3.10+, Android SDK command-line tools, emulator, platform-tools, build-tools and API 30 Google APIs image for the host architecture.

```bash
export ANDROID_HOME="$HOME/Library/Android/sdk" # adjust on Linux
./scripts/setup-avd.sh
npm ci --prefix frontend
npm run build --prefix frontend
python3 studio/server.py
```

Open `http://127.0.0.1:18778`. Upload a trusted single APK, launch it in the dedicated emulator, configure its test endpoint as `http://10.0.2.2:18777`, record a clean journey with a backend-count oracle, reset app and backend, then replay with the selected fault.

Reproduce the pinned Moe Memos experiment (download the [pinned app and backend](independent/memos/README.md) first):

```bash
python3 independent/memos/android_trial.py --binary /path/to/memos --apk /path/to/moememos-v2.2.0.apk --output /tmp/synclab-memos-evidence --repeat 10 --observe-seconds 20
```

[Validation and tests](docs/validation.md) · [Synthetic fixture](docs/fixture.md) · [Hosted worker architecture](docs/hosted-mode.md)

## Limitations

- Android, trusted single APK and isolated HTTP test backend only; no TLS interception, certificate-pinning bypass, iOS, or public APK hosting.
- Generic journeys are coordinate-based; the developer must reset app and backend state. The Moe Memos adapter uses accessibility labels and unique synthetic markers in a fresh server per suite.
- The oracle is a bounded state-count check, not a general semantic checker. No deep static code scan, guarantee of exhaustive coverage, or AI-selected verdicts.
- Hosted automated Android testing is verified; interactive private-worker video performance and public multi-user deployment are not. A fault on an already-used socket is not yet tested.
- Only synthetic reports/screenshots are published; the first 50 were revalidated after publication with the strengthened gate. Local uploads, credentials, databases, emulator state and third-party release binaries stay out of Git.

[MIT License](LICENSE)
