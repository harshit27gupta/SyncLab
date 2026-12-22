# Validation and evidence guide

## Published real Android experiments

All experiments use the unmodified, pinned Moe Memos Android 2.2.0 and Memos 26.11.3 releases, a fresh synthetic server per suite and a unique marker verified absent before each trial. The observation window is 20 seconds.

| Suite | Coverage | PASS | ASSERTION_FAILED | INCONCLUSIVE | Evidence |
|---|---:|---:|---:|---:|---|
| Local connection-close | 10 clean + 10 fault | 10 clean | 10 fault | 0 | [Original evidence](evidence/moememos-2.2.0/) |
| Local keep-alive | 10 fault | 0 | 10 fault | 0 | [Original evidence](evidence/moememos-2.2.0-keepalive/) |
| Hosted Actions #5 | 10 clean + 10 fault | 10 clean | 10 fault | 0 | [Original evidence](evidence/memos-hosted-run-51150759130/) |
| Hosted Actions #6 (schema 1.4) | 10 clean + 10 fault | 10 clean | 10 fault | 0 | [Original evidence](evidence/memos-hosted-run-51156412298/) |

Each clean trial persisted one note; each fault trial persisted two matching notes with distinct IDs. The first successful create response was withheld, and a second successful POST with the same request-body hash followed app sync GET requests. The keep-alive experiment records actual HTTP connection reuse: retry request #6 on a reused client connection in all ten trials, with upstream reuse too. The initial fault was on a fresh connection.

[Actions run #5](https://github.com/harshit27gupta/SyncLab/actions/runs/51150759130) used source commit `b6c6dc2f4615723175db02ecef398ef91eeea2c7`, finished COMPLETE and published all 41 original files via commit `0256eee`. Artifacts were retained for 14 days (expiry 5 January 2027, 19:47 UTC). The Actions summary explicitly separates execution success from test verdicts. The automated hosted adapter is verified; the interactive WebRTC worker is not a deployed or performance-validated service.

[Actions run #6](https://github.com/harshit27gupta/SyncLab/actions/runs/51156412298) used source commit `e8934f3c7b24c318c1904d3281025da53e1b816c`, finished COMPLETE and published 41 original files via commit `6631644`. All 20 trials record one measured Post tap, foreground true and no recorded errors. The schema 1.5-capable gate retrospectively validated these unchanged schema 1.4 records, including run and commit provenance, IDs, counts and trace hashes. It predates the schema 1.5 final post-drain sample and common clock; no schema 1.5 real Android run has been performed.

### Provenance and boundaries

- Original local evidence is preserved exactly as produced; it did not record a source commit. The keep-alive suite stamped `721a9d7952a604300583675fd9d0569102b4698b` in its aggregate and every individual report. Hosted run #5 stamped its source commit in the aggregate; it predates individual commit stamping.
- The first 50 published trials used earlier schema versions, whose `single_ui_post`, `ui_actions` and `app_foreground` fields were fixed descriptions of the adapter path, not independently measured action logs. Preserve those originals, including their limitations. Schema 1.4 logged successful synthetic UI input events, derives the Post count, and records the actual resumed-package foreground check immediately before screenshot capture. These are harness-observed successful input commands, not proof of arbitrary human or app interactions. Schema 1.5 uses a single host monotonic clock for UI actions and proxy events, requires all interval samples plus a final independent count after draining admitted proxy requests, rejects repeated note markers, IDs and screenshot hashes across trials, and checks successful POST counts and body hashes. Source commit is stamped in every new report. If foreground is lost, collected trace, server samples and diagnostic screenshot (when the owned emulator is available) are retained; valid backend mismatch evidence is still a failure, otherwise the trial is inconclusive. Rejected screenshots are not committed to the repository, but remain in the public Actions artifact for 14 days.
- A separate server-only calibration with a scripted retry does not establish Android behavior. The published suites use actual Android UI input and direct backend reads.
- The strengthened gate was run retrospectively against all four unchanged sets (20, 10 fault-only, 20 and 20 trials; 41, 21, 41 and 41 files respectively). It now recomputes each verdict from the trace, final independent server IDs and fault observation, rejects missing evidence/unknown schemas/inconclusive suites, and verifies counts, summary, provenance, exact files, PNG hashes and credential patterns. The hosted publisher validates with the tested revision and requires matching run ID and commit. It does not publish APKs, tokens, raw request bodies, login screenshots or databases.
- No claim is made about a broader count of historical fixture trials without published original evidence. Fixture reproduction is described below.

## Reproduce Moe Memos

See the [adapter instructions](../independent/memos/README.md) for dependencies and commands.

## Synthetic checkout fixture

The included test fixture has intentionally buggy and stable retry-key flavors and a local synthetic SQLite service. To reproduce the Studio upload → record → replay → backend oracle workflow, follow the [fixture instructions](fixture.md), build both flavors with `-PstudioPort=18777`, configure the dedicated AVD, build the frontend, start `python3 studio/server.py` from the repository root, and leave Studio idle. Run:

```bash
python3 scripts/verify_studio.py
```

The verifier exercises actual controls and checks independent state against the fixture's expected results. It resets only its own ephemeral database. Do not point it at live services or an active device. The fixture is separate from the published Moe Memos experiments.

## Unit and frontend checks

```bash
python3 -m unittest -v test_explorer
python3 -m unittest discover -s independent -p 'test_*.py' -v
python3 -m unittest discover -s independent/memos -p 'test_*.py' -v
python3 -m unittest discover -s studio -p 'test_*.py' -v
npm run lint --prefix frontend
npm run format:check --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
python3 -m pip install -r requirements-dev.txt
ruff check
ruff format --check
```

The generic backend oracle reports a count delta, not a universal semantic invariant. The developer must reset the test app and backend between recorded replays.
