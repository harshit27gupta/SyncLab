# Studio frontend

SyncLab's UI is a React single-page application compiled by Vite. Studio serves
the production build directly from its loopback HTTP server, so no cloud backend,
external CDN or separately hosted frontend is required.

## Setup

From the project root (Node 22.12+):

```sh
npm ci --prefix frontend
npm run build --prefix frontend
python3 studio/server.py
```

Open **http://127.0.0.1:18778**. If the frontend has not been built, Studio
returns a setup page with build instructions instead of attempting to serve
uncompiled JavaScript.

For frontend development, keep the Python server running and start
`npm run dev --prefix frontend`. Open http://127.0.0.1:5173. The Vite development
proxy forwards only `/api` to the local Studio engine.

## Source layout

| Path                   | Responsibility                                               |
| ---------------------- | ------------------------------------------------------------ |
| `src/App.jsx`          | Layout and workflow state shared across panels               |
| `src/components/`      | Focused device, proxy, journey, evidence and demo components |
| `src/hooks/`           | Engine polling, action management, historical report loading |
| `src/lib/api.js`       | Fetch wrapper and CSRF authorization for local mutations     |
| `src/lib/workflow.js`  | Testable validation and coordinate/trace selection logic     |
| `src/styles/index.css` | Shared design system and responsive layouts                  |
| `test/`                | Pure workflow tests and optional Chromium integration smoke  |

## Quality checks

```sh
npm run lint --prefix frontend
npm run format:check --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
```

Optional browser integration test (requires Python Playwright and its installed
Chromium binary):

```sh
python3 frontend/test/browser_smoke.py
```

Set `SYNCLAB_CHROMIUM` to an existing compatible Chromium executable if a separate
local test installation is used.

The integration test exercises the actual Studio HTTP handler with temporary
synthetic report data. It checks that the compiled UI loads, engine controls
reflect device state, and selecting previous evidence never displays the live
trace.

The UI does not infer durable success from network requests: verdicts and counts
come directly from Studio's report JSON. Replay controls require an explicit
reset acknowledgment and a valid saved journey. APKs and evidence never leave the
local Studio machine through the UI.
