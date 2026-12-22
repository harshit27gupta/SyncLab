# Hosted mode: architecture and setup

The optional hosted mode separates the browser from the Android host. It is a **private, single-operator prototype**, not a public multi-tenant service. The client does not need Android SDK or its own emulator. The worker host must have the Android SDK, Linux KVM, and an API 30 system image installed.

```mermaid
flowchart LR
  B[Remote browser / React] -->|APK + control API| C[Studio coordinator]
  C -->|Inspect APK / SHA-256| A[Local upload store]
  C -->|Enqueue + query| Q[(SQLite FIFO queue)]
  Q -->|Atomic claim| W[Single worker]
  W -->|Boot fresh AVD with KVM| D[Android Emulator]
  W -->|ADB install / launch / input| D
  D -->|ADB screen frames| V[aiortc video track]
  B <-->|SDP offer / answer via control API| V
  V -->|WebRTC video over private network| B
  D -->|Debug HTTP| P[Fault proxy]
  P --> T[Isolated test backend]
  C -->|Independent count oracle| T
  C --> E[Trace and report]
  E --> B
```

| Component | Implementation and design trade-off |
|---|---|
| KVM | Linux hardware virtualization; host preflight and acceleration check; fresh AVD userdata on each boot, no snapshots. Dedicated device ownership verified before ADB commands. No hardware virtualization in ordinary static web hosting. |
| Job queue | SQLite persistent FIFO; atomic claim via `BEGIN IMMEDIATE`, at most one active session, up to 10 waiting jobs. No Redis needed for the learning MVP. |
| Worker | Polls queue, claims one job, boots device, installs inspected APK, holds device until explicit stop or 30-minute lease. Failed boot/install is recorded; restart marks interrupted jobs failed and preserves waiting jobs. |
| WebRTC | Browser creates receive-only SDP offer; Python aiortc captures PNG frames from the owned Android emulator, sends video via peer connection, and checks session identity. Low-rate capture (~4 FPS max), not a production-grade encoder. |
| Controls | Authenticated-by-local-token same-origin HTTP actions provide tap, text, back and fault configuration. No exposed ADB endpoint. The browser and host need private network connectivity for ICE candidates; no public TURN or STUN service is required for a reachable private host. |
| State verification | Existing fault replay engine and direct GET oracle remain independent from video. A retry trace alone is not proof of duplicate persistence. |

Job lifecycle: `queued → starting → ready → stopping → complete`. Boot/install/stop failures produce `failed`; waiting jobs can be `cancelled`. Lease expiry releases the device. Atomic claims prevent multiple jobs from owning it simultaneously. On restart, old active sessions are marked failed rather than silently reusing a possibly contaminated device.

A single worker keeps costs limited and allows sequential jobs. Horizontal scaling would require per-worker AVD identities, shared object storage, a distributed queue with leases, access control, per-session data isolation, rate limiting, a streaming gateway and stronger network sandboxing for untrusted APKs. Those are future work; do not expose this prototype publicly.

#### Run the hosted-mode code

On an authorized dedicated Linux host with accessible `/dev/kvm`, pre-installed Android SDK components (same requirements as local mode), Python and Node:

```bash
export ANDROID_HOME="$HOME/Android/Sdk"
python3 -m venv .hosted-venv
source .hosted-venv/bin/activate
pip install -r requirements-hosted.txt
npm ci --prefix frontend
./scripts/start-hosted.sh
```

The control UI stays loopback-only. From an authorized client use SSH local forwarding, e.g. `ssh -L 18778:127.0.0.1:18778 user@private-worker`, and open `http://127.0.0.1:18778`. WebRTC ICE media needs a reachable private network (SSH TCP forwarding alone does not forward WebRTC UDP). Upload a trusted debug APK, select **Queue APK session**, connect the WebRTC preview once ready, and end the session when finished. Use synthetic non-sensitive data. Uploaded APKs and reports remain private on disk; remove them when no longer needed.

**Verification boundary:** the automated Android adapter completed [hosted run #5](https://github.com/harshit27gupta/SyncLab/actions/runs/51150759130) on a GitHub Actions Linux KVM runner: 10 clean passes and 10 lost-response assertion failures. [Published evidence](evidence/memos-hosted-run-51150759130/). This verifies the automated test path, not a deployed interactive WebRTC worker or its performance. No VM has been provisioned.


GitHub Actions runs the pinned project-owned test workflow, not visitor APKs or live streams. See [validation](validation.md) for the verified run. Interactive hosted mode remains an optional, private single-operator prototype.
