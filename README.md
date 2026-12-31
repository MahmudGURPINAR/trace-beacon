# trace-beacon

[Türkçe Dokümantasyon](README.tr.md)

[![CI](https://github.com/MahmudGURPINAR/trace-beacon/actions/workflows/ci.yml/badge.svg)](https://github.com/MahmudGURPINAR/trace-beacon/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

`trace-beacon` is a lightweight, self-hosted runtime error tracking platform for Python and JavaScript applications. It ingests exceptions over HTTP, scrubs PII before storage, groups recurring failures by deterministic stack-trace fingerprints, detects regressions and error spikes, and streams live updates to a web dashboard via Server-Sent Events (SSE) — backed solely by SQLite in WAL mode with zero external broker or database dependencies.

![trace-beacon live error feed dashboard](docs/images/dashboard.png)

## Key Features

- **Authenticated Ingestion & Bounded Rate Limiting (`POST /api/v1/ingest`):** Per-project `X-API-Key` authentication backed by indexed 12-character prefixes and SHA-256 hashes verified with constant-time `secrets.compare_digest`, strict Pydantic v2 payload validation (`extra="forbid"`, combined 64 KB UTF-8 JSON cap on `extra` + `request_context`), and an in-memory sliding-window rate limiter (defaults: 60 events/min per project, 120 requests/min per IP) with periodic expired-key cleanup and a `max_keys` memory cap returning `429 Too Many Requests` with `Retry-After`.
- **Deterministic Fingerprinting:** Extracts the primary stack frame across Python tracebacks (innermost frame) and V8/Node, Firefox, and Safari stack traces (top frame), strips file paths and line/column numbers, and hashes `error_type | filename | function_name` with SHA-256. Frameless errors fall back to number- and hex-normalized messages.
- **Server-Side PII Masking (Luhn-Validated):** Recursively redacts sensitive keys (`password`, `passwd`, `pwd`, `token`, `access_token`, `refresh_token`, `secret`, `authorization`, `api_key`, `apikey`, `x_api_key`, `credit_card`, `card_number`, `cvv`, `cookie`, `set_cookie`, `session`, `session_id`, `jwt`, `private_key`) and inline patterns (emails, Bearer tokens, inline `key=value` credentials, and Luhn-validated credit card numbers — preserving 13-digit Unix millisecond timestamps and non-card order IDs) with `"[MASKED]"` before anything touches SQLite.
- **Automatic Regression Detection & Safe Search:** Any new occurrence matching a `resolved` issue automatically transitions the issue to `reopened` and moves it to the top of the feed (`last_seen DESC`). Issues marked `ignored` preserve their state silently. Full-text issue search escapes SQL `LIKE` wildcards (`\`, `%`, `_`).
- **Sliding-Window Spike Alerts & Multi-Tab SSE Sync:** Detects sudden surges per project (default: 10+ events within 5 minutes, with a 5-minute cooldown), persists an active alert record, broadcasts `spike_alert` immediately over SSE, and synchronizes dismissals across open tabs via `alert_acknowledged`.
- **Zero-Dependency, Fail-Safe SDKs:**
  - **Python SDK** (`sdks/python/trace_beacon.py`): Standard library only (Python 3.9+), non-blocking background worker thread with bounded queue, optional `sys.excepthook` chaining, and strict HTTP/HTTPS scheme validation.
  - **JavaScript SDK** (`sdks/js/trace-beacon.js`): Native `fetch` ESM module for browsers (`window.onerror` + `unhandledrejection` chaining) and Node.js 20+, bounded in-flight requests, and silent failure when the server is unreachable.
- **Real-Time Web Dashboard:** 60/30 neutral dark and light themes with `#FF5A1F` Signal Orange accents and `Barlow Condensed` / `DM Sans` / `JetBrains Mono` typography, live SSE connection indicator, real 24-hour event density chart, issue detail inspector with monospace stack traces and highlighted `[MASKED]` fields, one-time API key creation flow, and a built-in live SDK playground. On first startup, the database stays clean with zero synthetic error records — only a ready-to-use default project is created.

## Architecture & Data Flow

```mermaid
flowchart LR
    A["Python / JS SDK"] --> B["Ingestion API & Rate Limiter"]
    B --> C["PII Scrubber (Luhn)"]
    C --> D["Deterministic Fingerprinting"]
    D --> E["SQLite (WAL)"]
    E --> F["Regression & Spike Engine"]
    F --> G["SSE Stream"]
    G --> H["Web Dashboard"]
```

### Engineering Trade-offs

- **SQLite in WAL Mode (`BEGIN IMMEDIATE`):** Eliminates PostgreSQL and Redis setup for local development and single-node deployments while preventing write-race `IntegrityError` failures when concurrent requests arrive for the same new fingerprint.
- **Hashed API Keys with Zero-Data-Loss Migration:** Only `api_key_prefix` (12 chars, indexed) and SHA-256 `api_key_hash` are persisted in SQLite. Existing legacy databases automatically migrate on startup without losing `issues`, `events`, or `spike_alerts`.
- **In-Process SSE Broker:** Uses bounded per-subscriber queues with 15-second heartbeats so slow clients never block ingestion and disconnected tabs clean up immediately.
- **Zero-Dependency SDKs:** Keeps client integration trivial — drop in a single file or install `sdks/python` locally without introducing transitive dependency conflicts into host applications.

## Local Demo Security Boundary

`trace-beacon` is designed primarily for local development and trusted single-node/internal networks. Its security boundary is deliberately transparent:

- **Hashed Key Storage & One-Time Display:** Project API keys are never stored in plaintext in SQLite and never returned by `GET /api/v1/projects` (which exposes only the masked 12-character `api_key_prefix`). Full keys are returned once in the `POST /api/v1/projects` creation response.
- **Optional Admin Token (`TRACE_BEACON_ADMIN_TOKEN`):** When `TRACE_BEACON_ADMIN_TOKEN` is unset or blank, management endpoints run in open local demo mode for zero-friction onboarding. When set, all mutating management routes (`POST/DELETE /api/v1/projects`, `DELETE /api/v1/projects/{id}/events`, `PATCH /api/v1/issues/{id}/status`, `PATCH /api/v1/alerts/{id}/acknowledge`, `POST /api/v1/lab/trigger`, `POST /api/v1/lab/demo-session`) require a matching `X-Admin-Token` header checked with `secrets.compare_digest` (missing or invalid headers return `401 Unauthorized`).
- **Scoped Ephemeral Test Lab Tokens:** Browser JS SDK triggers in the Test Lab use `POST /api/v1/lab/demo-session`, which mints a short-lived (60-second), RAM-only `tb_lab_` ingest token strictly scoped to the built-in default demo project. User-created project API keys are never exposed by any `GET` endpoint.
- **Beyond Localhost:** Read endpoints (`GET /api/v1/issues`, `/projects`, `/alerts`, `/stats/hourly`, `/stream`) do not provide multi-user RBAC or TLS termination. If exposing `trace-beacon` beyond `127.0.0.1`, place it behind a TLS-terminating reverse proxy with authentication, set `TRACE_BEACON_ADMIN_TOKEN`, restrict `TRACE_BEACON_CORS_ORIGINS`, and scope `TRACE_BEACON_FORWARDED_ALLOW_IPS` strictly to trusted proxy CIDRs (never `*`).
- **Non-Root Container Runtime:** The Docker image runs the backend as non-root `appuser` (with `--proxy-headers` and private-network `--forwarded-allow-ips` defaults) and serves the frontend via `nginxinc/nginx-unprivileged:1.27-alpine` on unprivileged port `5174`.

## Visual Walkthrough

### Issue Detail & Server-Side PII Masking

Every incoming message, stack trace, request context, and extra payload is scrubbed on the server prior to persistence. Masked fields are surfaced distinctly in the issue inspector alongside the monospace stack trace and SHA-256 fingerprint:

![Issue detail view with monospace stack trace and masked PII payload](docs/images/pii-masking.png)

### Live Spike Alert Banner

When a project crosses its sliding-window threshold, `trace-beacon` records a spike alert and pushes it over SSE to display an acknowledgeable banner with a `3px` critical accent border at the top of the error feed:

![Active spike alert banner above the 24-hour chart and error feed](docs/images/spike-alert.png)

### One-Click Light Theme

The dashboard defaults to a high-contrast dark surface (`#0A0A0A` / `#111111`) and switches cleanly to a crisp light surface (`#FFFFFF` / `#FAFAFA`) with WCAG-AA contrast tuning:

![trace-beacon light theme error feed dashboard](docs/images/dashboard-light.png)

## Quick Start & Installation

### 1. Quick Start with Docker (Recommended)

Requires Docker and Docker Compose:

```bash
docker compose up --build
```

- **Web Dashboard:** `http://localhost:5174` (non-root `nginxinc/nginx-unprivileged` serves the production bundle and proxies `/api/` and SSE `/api/v1/stream` to the backend)
- **Backend API:** `http://localhost:8010` (health check at `/health`)
- **Persistence:** SQLite database and WAL files are stored in the named Docker volume `trace_beacon_data` (`/app/data/trace_beacon.db`).

Stop containers with `docker compose down` (add `-v` to also wipe the persisted volume).

### 2. Manual Setup

**Prerequisites:** Python 3.11+ (tested on 3.13) and Node.js 20+ (tested on 22).

#### Linux / macOS

```bash
# Terminal 1 — Backend (http://127.0.0.1:8010)
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010

# Terminal 2 — Frontend (http://localhost:5174)
cd frontend
npm ci
npm run dev
```

#### Windows (PowerShell)

```powershell
# Terminal 1 — Backend (http://127.0.0.1:8010)
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010

# Terminal 2 — Frontend (http://localhost:5174)
npm --prefix frontend ci
npm --prefix frontend run dev
```

Open `http://localhost:5174` in your browser. Use the built-in live SDK playground tab to send real Python and browser JavaScript exceptions immediately.

### 3. SDK 3-Line Integration

Create a project in the **Projects & SDK** tab and copy the one-time API key displayed upon creation.

#### Python SDK (Zero Dependencies)

Copy `sdks/python/trace_beacon.py` into your project or install it locally (`pip install -e sdks/python`):

```python
import trace_beacon

trace_beacon.init("http://127.0.0.1:8010", "tb_live_YOUR_API_KEY", environment="production")
trace_beacon.capture_exception(ZeroDivisionError("division by zero"), extra={"order_id": 42})
```

#### JavaScript SDK (Browser & Node.js 20+)

Import `sdks/js/trace-beacon.js` directly as an ES module (`window.onerror` and `unhandledrejection` attach automatically in browsers):

```javascript
import traceBeacon from "./sdks/js/trace-beacon.js";

traceBeacon.init("http://127.0.0.1:8010", "tb_live_YOUR_API_KEY", { environment: "production" });
traceBeacon.captureException(new TypeError("Cannot read checkout total"), { extra: { route: "/checkout" } });
```

### 4. Running Tests & Security Checks

#### Linux / macOS

```bash
pip install -r backend/requirements-dev.txt
ruff check .
pytest backend/tests -v
bandit -c pyproject.toml -r backend sdks/python

cd frontend && npx tsc --noEmit && npm run build
```

#### Windows (PowerShell)

```powershell
.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest backend\tests -v
.venv\Scripts\python.exe -m bandit -c pyproject.toml -r backend sdks/python

Push-Location frontend; npx tsc --noEmit; npm run build; Pop-Location
```

> **Optional Windows shortcut:** On Windows, you can run `Baslat.bat` from the repository root to bootstrap `.venv`/`node_modules`, start both local dev servers (`8010` + `5174`), and open the dashboard automatically.

## Configuration

All runtime settings can be customized via environment variables:

| Variable | Default | Description |
|---|---|---|
| `TRACE_BEACON_DB_PATH` | `backend/data/trace_beacon.db` | SQLite database file path |
| `TRACE_BEACON_HOST` | `127.0.0.1` | Backend bind address |
| `TRACE_BEACON_PORT` | `8010` | Backend HTTP port |
| `TRACE_BEACON_ADMIN_TOKEN` | *(empty)* | Optional token protecting mutating management routes via `X-Admin-Token` (`secrets.compare_digest`); empty keeps local demo mode open |
| `TRACE_BEACON_FORWARDED_ALLOW_IPS` | `127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16` | Trusted reverse-proxy IPs/CIDRs passed to uvicorn `--forwarded-allow-ips` in Docker (never set to `*`) |
| `TRACE_BEACON_CORS_ORIGINS` | `http://localhost:5174,http://127.0.0.1:5174` | Additional comma-separated allowed CORS origins |
| `TRACE_BEACON_LAB_INGEST_BASE_URL` | *(auto-resolved; Docker: `http://127.0.0.1:8010`)* | Base URL used by `/api/v1/lab/trigger` to send live Python SDK events (defaults to the loopback request URL or `http://127.0.0.1:<port>` for wildcard bind hosts) |
| `TRACE_BEACON_RATE_LIMIT_WINDOW_SECONDS` | `60` | Rate limiter sliding window duration (seconds) |
| `TRACE_BEACON_RATE_LIMIT_PROJECT` | `60` | Max ingested events per project per window |
| `TRACE_BEACON_RATE_LIMIT_IP` | `120` | Max ingested requests per client IP per window |
| `TRACE_BEACON_SPIKE_WINDOW_MINUTES` | `5` | Sliding window for spike alert evaluation |
| `TRACE_BEACON_SPIKE_THRESHOLD` | `10` | Event count required to trigger a spike alert |
| `TRACE_BEACON_SPIKE_COOLDOWN_MINUTES` | `5` | Minimum minutes between alerts for the same project |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8010` | Frontend API base URL (set to `/` when proxied by Nginx) |
| `VITE_ADMIN_TOKEN` | *(empty)* | Optional `X-Admin-Token` value sent by frontend management requests when `TRACE_BEACON_ADMIN_TOKEN` is enabled |

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check (`{"status": "ok"}`) |
| `POST` | `/api/v1/ingest` | Ingest an error event (`X-API-Key` header required; 64 KB cap on `extra` + `request_context`) |
| `GET` | `/api/v1/projects` | List projects with masked `api_key_prefix` (never returns full `api_key`) |
| `POST` | `/api/v1/projects` | Create a project and return its full `api_key` once (optional `X-Admin-Token`) |
| `DELETE` | `/api/v1/projects/{id}/events` | Clear all issues, events, and alerts for a project (optional `X-Admin-Token`) |
| `DELETE` | `/api/v1/projects/{id}` | Delete a project and cascade all related records (optional `X-Admin-Token`) |
| `GET` | `/api/v1/issues` | Query grouped issues (`project_id`, `status`, `q`, `limit`, `offset`) with escaped `LIKE` search |
| `GET` | `/api/v1/issues/{id}` | Fetch issue details, stack trace, masked payload, and recent events |
| `PATCH` | `/api/v1/issues/{id}/status` | Update issue status (`open`, `reopened`, `resolved`, `ignored`) (optional `X-Admin-Token`) |
| `GET` | `/api/v1/stats/hourly` | Real 24-hour UTC hourly event counts (zero-filled) |
| `GET` | `/api/v1/alerts` | List spike alerts (`project_id`, `active_only`) |
| `PATCH` | `/api/v1/alerts/{id}/acknowledge` | Acknowledge an active spike alert and broadcast SSE `alert_acknowledged` (optional `X-Admin-Token`) |
| `GET` | `/api/v1/stream` | Real-time Server-Sent Events (SSE) stream (`event_ingested`, `issue_updated`, `spike_alert`, `alert_acknowledged`, `project_cleared`, `project_deleted`) |
| `POST` | `/api/v1/lab/trigger` | Built-in live event simulator dispatching real Python SDK exceptions (optional `X-Admin-Token`) |
| `POST` | `/api/v1/lab/demo-session` | Mint a 60-second RAM-only `tb_lab_` ingest token strictly for the default demo project (optional `X-Admin-Token`) |

## Project Structure

```text
trace-beacon/
├── Dockerfile                  # Non-root backend (FastAPI) and frontend (Vite + nginx-unprivileged) targets
├── docker-compose.yml          # One-command stack with persistent SQLite volume & healthchecks
├── pyproject.toml              # Strict Ruff (E/F/I/UP/B), Bandit, and Pytest configuration
├── .github/workflows/ci.yml    # Automated Ruff, Pytest, Bandit, TypeScript, and Vite build CI
├── backend/
│   ├── requirements.txt        # Pinned runtime dependencies
│   ├── requirements-dev.txt    # Pinned lint, test, and static security analysis tools
│   ├── app/                    # FastAPI routers, auth, SQLite WAL, scrubber, fingerprinter, rate limiter, SSE
│   └── tests/                  # Unit, security, migration, concurrency, and live Python/JS SDK integration tests
├── sdks/
│   ├── python/                 # Zero-dependency Python SDK + pyproject.toml
│   └── js/                     # Zero-dependency ESM SDK for browsers and Node.js 20+
├── frontend/                   # React 19 + TypeScript + Vite + Tailwind CSS v4 dashboard
├── docs/images/                # Dark & light theme showcase screenshots (1440x900)
└── LICENSE                     # MIT License
```

## License

Released under the [MIT License](LICENSE).
