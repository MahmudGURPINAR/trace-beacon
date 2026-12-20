"""Live integration tests: Python SDK, JS SDK (Node.js 20+), fail-safe, and Test Lab."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import site
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import _assert_sqlite_files_unlocked_and_removed

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
PYTHON_SDK_PATH = REPO_ROOT / "sdks" / "python" / "trace_beacon.py"
PYTHON_SDK_PYPROJECT = REPO_ROOT / "sdks" / "python" / "pyproject.toml"
JS_SDK_PATH = REPO_ROOT / "sdks" / "js" / "trace-beacon.js"
LIVE_BASE_URL = "http://127.0.0.1:8010"


@dataclass
class LiveServer:
    """Running uvicorn instance bound to 127.0.0.1:8010 on an isolated temp SQLite DB."""

    base_url: str
    db_path: Path
    pid: int


def _load_python_sdk_module() -> Any:
    spec = importlib.util.spec_from_file_location("trace_beacon_sdk_test", PYTHON_SDK_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _get_unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_is_accepting(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.25)
        return sock.connect_ex((host, port)) == 0


def _terminate_pid(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5.0)


@pytest.fixture(scope="module")
def live_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
    """Start real uvicorn on 127.0.0.1:8010 with isolated tmp_path DB and tear down by PID."""
    assert not _port_is_accepting("127.0.0.1", 8010), "Port 8010 must be free before starting live server"

    temp_dir = tmp_path_factory.mktemp("live_8010_db")
    db_path = temp_dir / "live_trace_beacon.db"
    server_out_path = temp_dir / "uvicorn_stdout_stderr.txt"

    # Use base Python interpreter directly on Windows so proc.pid is uvicorn itself (no venv stub)
    python_exe = getattr(sys, "_base_executable", sys.executable) or sys.executable
    python_paths = [str(BACKEND_DIR), *site.getsitepackages()]

    env = os.environ.copy()
    env["TRACE_BEACON_DB_PATH"] = str(db_path)
    env["TRACE_BEACON_HOST"] = "127.0.0.1"
    env["TRACE_BEACON_PORT"] = "8010"
    env["PYTHONPATH"] = os.pathsep.join(python_paths)

    log_file = server_out_path.open("w+", encoding="utf-8")
    proc = subprocess.Popen(
        [
            python_exe,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8010",
            "--log-level",
            "warning",
        ],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )

    try:
        deadline = time.monotonic() + 15.0
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                log_file.flush()
                log_file.seek(0)
                output = log_file.read()
                pytest.fail(f"uvicorn exited early (code={proc.returncode})\noutput:\n{output}")
            with suppress(httpx.HTTPError, ValueError):
                resp = httpx.get(f"{LIVE_BASE_URL}/health", timeout=0.5)
                if resp.status_code == 200 and resp.json() == {"status": "ok"}:
                    ready = True
                    break
            time.sleep(0.1)

        assert ready, "Live uvicorn server on 127.0.0.1:8010 failed to become healthy within 15s"
        yield LiveServer(base_url=LIVE_BASE_URL, db_path=db_path, pid=proc.pid)
    finally:
        _terminate_pid(proc)
        log_file.close()
        if server_out_path.exists():
            server_out_path.unlink()

        # Confirm port 8010 is released and temp SQLite WAL/SHM files unlink without Windows lock
        release_deadline = time.monotonic() + 5.0
        while time.monotonic() < release_deadline and _port_is_accepting("127.0.0.1", 8010):
            time.sleep(0.05)
        assert not _port_is_accepting("127.0.0.1", 8010), "Port 8010 remained open after shutdown"
        _assert_sqlite_files_unlocked_and_removed(db_path)


def test_python_sdk_uses_only_stdlib_imports_and_valid_pyproject() -> None:
    """Verify sdks/python/trace_beacon.py uses only stdlib modules and pyproject.toml is valid PEP 621."""
    tree = ast.parse(PYTHON_SDK_PATH.read_text(encoding="utf-8"), filename=str(PYTHON_SDK_PATH))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module.split(".")[0])

    non_stdlib = imported_roots - set(sys.stdlib_module_names)
    assert non_stdlib == set(), f"Non-stdlib imports found in Python SDK: {non_stdlib}"

    with PYTHON_SDK_PYPROJECT.open("rb") as fh:
        pyproject = tomllib.load(fh)

    assert pyproject["build-system"]["build-backend"] == "setuptools.build_meta"
    assert pyproject["project"]["name"] == "trace-beacon"
    assert pyproject["project"]["version"] == "0.1.0"
    assert pyproject["project"]["requires-python"] == ">=3.9"
    assert pyproject["project"]["dependencies"] == []
    assert pyproject["tool"]["setuptools"]["py-modules"] == ["trace_beacon"]


def test_python_sdk_live_ingest_grouping_masking_and_excepthook(live_server: LiveServer) -> None:
    """Python SDK sends real exceptions + PII to live 127.0.0.1:8010, groups fingerprints, and restores excepthook."""
    sdk = _load_python_sdk_module()

    proj_res = httpx.post(
        f"{live_server.base_url}/api/v1/projects",
        json={"name": "Python SDK Canlı Test"},
        timeout=5.0,
    )
    assert proj_res.status_code == 201
    project = proj_res.json()

    def _trigger_python_division_bug() -> None:
        _ = 100 / 0

    sentinels = [
        "PySecretPass_8811",
        "py.victim@example.org",
        "4532-9988-7766-5544",
        "PyBearerToken_8812",
        "842",
    ]

    orig_excepthook = sys.excepthook
    chained_calls: list[str] = []

    def _spy_prev_hook(exc_type: Any, exc_value: Any, exc_tb: Any) -> None:
        chained_calls.append(f"{exc_type.__name__}:{exc_value}")

    sys.excepthook = _spy_prev_hook
    try:
        client = sdk.init(
            live_server.base_url,
            project["api_key"],
            environment="py-live-test",
            timeout=3.0,
            install_excepthook=True,
        )
        assert sys.excepthook is not _spy_prev_hook

        # Re-initializing must cleanly replace previous hook without leaking it on close()
        client = sdk.init(
            live_server.base_url,
            project["api_key"],
            environment="py-live-test",
            timeout=3.0,
            install_excepthook=True,
        )

        # Send same real exception twice to verify fingerprint grouping
        for attempt in (1, 2):
            try:
                _trigger_python_division_bug()
            except ZeroDivisionError as exc:
                ok = sdk.capture_exception(
                    exc,
                    extra={
                        "attempt": attempt,
                        "password": "PySecretPass_8811",
                        "email": "py.victim@example.org",
                        "credit_card": "4532-9988-7766-5544",
                        "cvv": "842",
                    },
                    request_context={
                        "method": "POST",
                        "url": "/py-checkout",
                        "headers": {"Authorization": "Bearer PyBearerToken_8812"},
                    },
                )
                assert ok is True

        # Invoke installed sys.excepthook with a real uncaught exception
        try:
            raise LookupError("uncaught hook test")
        except LookupError as exc:
            sys.excepthook(type(exc), exc, exc.__traceback__)

        assert sdk.flush(timeout=5.0) is True
        stats = client.get_stats()
        assert stats["delivered"] == 3
        assert stats["failed"] == 0
        assert chained_calls == ["LookupError:uncaught hook test"]

        sdk.close(timeout=2.0)
        assert sys.excepthook is _spy_prev_hook, (
            "sys.excepthook was not cleanly restored to previous hook after re-init + close()"
        )
    finally:
        sdk.close(timeout=1.0)
        sys.excepthook = orig_excepthook

    # Verify via API
    issues_res = httpx.get(
        f"{live_server.base_url}/api/v1/issues",
        params={"project_id": project["id"]},
        timeout=5.0,
    )
    assert issues_res.status_code == 200
    issues = issues_res.json()["items"]
    assert len(issues) == 2

    zde_issue = next(item for item in issues if item["error_type"] == "ZeroDivisionError")
    assert zde_issue["occurrence_count"] == 2
    assert zde_issue["culprit"] == "test_sdk_integration.py:_trigger_python_division_bug"

    detail = httpx.get(
        f"{live_server.base_url}/api/v1/issues/{zde_issue['id']}",
        timeout=5.0,
    ).json()
    latest = detail["latest_event"]
    assert latest["sdk_name"] == "trace-beacon-python"
    assert latest["sdk_version"] == "0.1.0"
    assert "_trigger_python_division_bug" in (latest["stack_trace"] or "")
    assert latest["extra"]["password"] == "[MASKED]"
    assert latest["extra"]["email"] == "[MASKED]"
    assert latest["extra"]["credit_card"] == "[MASKED]"
    assert latest["extra"]["cvv"] == "[MASKED]"
    assert latest["request_context"]["headers"]["Authorization"] == "[MASKED]"

    # Direct SQLite check: zero raw sentinels persisted
    conn = sqlite3.connect(str(live_server.db_path))
    try:
        rows = conn.execute(
            "SELECT error_type, message, stack_trace, request_context_json, extra_json, sdk_name "
            "FROM events WHERE project_id = ?",
            (project["id"],),
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 3
    assert all(row[5] == "trace-beacon-python" for row in rows)
    raw_dump = " ".join(str(col) for row in rows for col in row)
    for sentinel in sentinels:
        assert sentinel not in raw_dump, f"Raw Python SDK secret leaked into SQLite: {sentinel}"


def test_js_sdk_node24_live_ingest_grouping_masking_and_window_handlers(
    live_server: LiveServer,
) -> None:
    """Node 24 imports sdks/js/trace-beacon.js, sends real TypeError + PII to live 8010, and validates window hooks."""
    proj_res = httpx.post(
        f"{live_server.base_url}/api/v1/projects",
        json={"name": "JS SDK Node 24 Canlı Test"},
        timeout=5.0,
    )
    assert proj_res.status_code == 201
    project = proj_res.json()

    sentinels = [
        "JsSecretPass_7711",
        "js.buyer@example.net",
        "4111-2222-3333-4444",
        "JsBearerJwt_7712",
        "619",
    ]

    # Part A: Real Node 24 TypeError + PII live ingest + fingerprint grouping
    node_ingest_script = r"""
import { pathToFileURL } from "node:url";
const sdkUrl = pathToFileURL(process.env.SDK_PATH).href;
const sdk = await import(sdkUrl);

const client = sdk.init(process.env.ENDPOINT, process.env.API_KEY, {
  environment: "node24-live",
  timeoutMs: 3000,
});

function calculateInvoiceTotal(n) {
  throw new TypeError(`Cannot read invoice field for item ${n} (js.buyer@example.net)`);
}

for (const n of [1, 2]) {
  try {
    calculateInvoiceTotal(n);
  } catch (err) {
    sdk.captureException(err, {
      extra: {
        attempt: n,
        password: "JsSecretPass_7711",
        credit_card: "4111-2222-3333-4444",
        cvv: "619",
      },
      requestContext: {
        method: "POST",
        url: "/js-checkout",
        headers: { Authorization: "Bearer JsBearerJwt_7712" },
      },
    });
  }
}

await sdk.captureMessage("JS health breadcrumb", { level: "warning" });
const flushed = await sdk.flush(5000);
console.log(JSON.stringify({ flushed, stats: client.getStats() }));
sdk.uninstall();
"""
    env = os.environ.copy()
    env["SDK_PATH"] = str(JS_SDK_PATH)
    env["ENDPOINT"] = live_server.base_url
    env["API_KEY"] = project["api_key"]

    run_ingest = subprocess.run(
        ["node", "--input-type=module", "-e", node_ingest_script],
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert run_ingest.returncode == 0, f"Node JS SDK ingest failed:\n{run_ingest.stderr}"
    ingest_out = json.loads(run_ingest.stdout.strip().splitlines()[-1])
    assert ingest_out["flushed"] is True
    assert ingest_out["stats"]["delivered"] == 3
    assert ingest_out["stats"]["failed"] == 0

    # Verify via API + SQLite
    issues_res = httpx.get(
        f"{live_server.base_url}/api/v1/issues",
        params={"project_id": project["id"]},
        timeout=5.0,
    )
    assert issues_res.status_code == 200
    issues = issues_res.json()["items"]
    assert len(issues) == 2

    type_err_issue = next(item for item in issues if item["error_type"] == "TypeError")
    assert type_err_issue["occurrence_count"] == 2
    assert "calculateInvoiceTotal" in type_err_issue["culprit"]

    detail = httpx.get(
        f"{live_server.base_url}/api/v1/issues/{type_err_issue['id']}",
        timeout=5.0,
    ).json()
    latest = detail["latest_event"]
    assert latest["sdk_name"] == "trace-beacon-js"
    assert latest["sdk_version"] == "0.1.0"
    assert "calculateInvoiceTotal" in (latest["stack_trace"] or "")
    assert latest["extra"]["password"] == "[MASKED]"
    assert latest["extra"]["credit_card"] == "[MASKED]"
    assert latest["extra"]["cvv"] == "[MASKED]"
    assert latest["request_context"]["headers"]["Authorization"] == "[MASKED]"

    conn = sqlite3.connect(str(live_server.db_path))
    try:
        rows = conn.execute(
            "SELECT message, stack_trace, request_context_json, extra_json, sdk_name "
            "FROM events WHERE project_id = ?",
            (project["id"],),
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 3
    assert all(row[4] == "trace-beacon-js" for row in rows)
    raw_dump = " ".join(str(col) for row in rows for col in row)
    for sentinel in sentinels:
        assert sentinel not in raw_dump, f"Raw JS SDK secret leaked into SQLite: {sentinel}"

    # Part B: Simulated browser window.onerror chaining + unhandledrejection + uninstall()
    node_window_script = r"""
import { pathToFileURL } from "node:url";

const listeners = new Map();
const prevCalls = [];
function previousOnError(msg, src, line, col, err) {
  prevCalls.push({ msg, src, line, col, name: err?.name });
  return true;
}

globalThis.window = {
  location: { href: "http://localhost:5174/demo" },
  onerror: previousOnError,
  addEventListener(type, fn) {
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(fn);
  },
  removeEventListener(type, fn) {
    listeners.get(type)?.delete(fn);
  },
};

const sdk = await import(pathToFileURL(process.env.SDK_PATH).href);
const client = sdk.init({
  endpoint: process.env.ENDPOINT,
  apiKey: process.env.API_KEY,
  environment: "browser-sim",
});

const installedOnError = globalThis.window.onerror !== previousOnError;
const rejectionCountBefore = listeners.get("unhandledrejection")?.size ?? 0;

// Fire window.onerror
const chainResult = globalThis.window.onerror(
  "Script boom",
  "http://localhost:5174/src/app.js",
  21,
  9,
  new RangeError("window range boom")
);

// Fire unhandledrejection listener
for (const fn of listeners.get("unhandledrejection") ?? []) {
  fn({ reason: new Error("unhandled promise boom") });
}

const flushed = await sdk.flush(5000);
sdk.uninstall();

const restoredOnError = globalThis.window.onerror === previousOnError;
const rejectionCountAfter = listeners.get("unhandledrejection")?.size ?? 0;

console.log(JSON.stringify({
  installedOnError,
  rejectionCountBefore,
  chainResult,
  prevCalls,
  flushed,
  restoredOnError,
  rejectionCountAfter,
  stats: client.getStats(),
}));
"""
    run_win = subprocess.run(
        ["node", "--input-type=module", "-e", node_window_script],
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert run_win.returncode == 0, f"Node browser-sim test failed:\n{run_win.stderr}"
    win_out = json.loads(run_win.stdout.strip().splitlines()[-1])
    assert win_out["installedOnError"] is True
    assert win_out["rejectionCountBefore"] == 1
    assert win_out["chainResult"] is True
    assert len(win_out["prevCalls"]) == 1
    assert win_out["prevCalls"][0]["name"] == "RangeError"
    assert win_out["flushed"] is True
    assert win_out["restoredOnError"] is True
    assert win_out["rejectionCountAfter"] == 0
    assert win_out["stats"]["delivered"] == 2


def test_both_sdks_fail_safe_when_server_down_or_invalid_scheme(live_server: LiveServer) -> None:
    """Both Python and JS SDKs must never throw or emit unhandledRejection on closed port, file://, or 401."""
    closed_port = _get_unused_local_port()
    closed_url = f"http://127.0.0.1:{closed_port}"

    # 1. Python SDK fail-safe: closed port, file:// scheme, HTTP 401
    sdk = _load_python_sdk_module()

    offline_client = sdk.TraceBeaconClient(
        endpoint=closed_url,
        api_key="tb_live_offline_test_key",
        timeout=0.3,
    )
    try:
        try:
            raise RuntimeError("offline py crash")
        except RuntimeError as exc:
            assert offline_client.capture_exception(exc) is True
        assert offline_client.capture_message("offline msg") is True
        assert offline_client.flush(timeout=3.0) is True
        stats = offline_client.get_stats()
        assert stats["delivered"] == 0
        assert stats["failed"] == 2
    finally:
        offline_client.close(timeout=1.0)

    bad_scheme_client = sdk.TraceBeaconClient(
        endpoint="file:///C:/Windows/win.ini",
        api_key="tb_live_offline_test_key",
        timeout=0.3,
    )
    try:
        assert bad_scheme_client.enabled is False
        assert bad_scheme_client.capture_exception(ValueError("blocked")) is False
        assert bad_scheme_client.capture_message("blocked") is False
        assert bad_scheme_client.flush(timeout=1.0) is True
    finally:
        bad_scheme_client.close(timeout=1.0)

    unauth_client = sdk.TraceBeaconClient(
        endpoint=live_server.base_url,
        api_key="tb_live_00000000000000000000000000000000",
        timeout=1.0,
    )
    try:
        assert unauth_client.capture_message("unauthorized test") is True
        assert unauth_client.flush(timeout=3.0) is True
        assert unauth_client.get_stats()["delivered"] == 0
        assert unauth_client.get_stats()["failed"] == 1
    finally:
        unauth_client.close(timeout=1.0)

    # 2. JS SDK (Node 24) fail-safe: closed port, file:// scheme, HTTP 401 -> 0 exceptions, 0 unhandledRejection
    node_failsafe_script = r"""
import { pathToFileURL } from "node:url";

let uncaughtCount = 0;
let unhandledCount = 0;
process.on("uncaughtException", (err) => {
  uncaughtCount += 1;
  console.error("UNCAUGHT:", err);
  process.exitCode = 99;
});
process.on("unhandledRejection", (reason) => {
  unhandledCount += 1;
  console.error("UNHANDLED:", reason);
  process.exitCode = 99;
});

const sdk = await import(pathToFileURL(process.env.SDK_PATH).href);

// Closed port (fire-and-forget AND awaited)
const offlineClient = sdk.createClient({
  endpoint: process.env.CLOSED_URL,
  apiKey: "tb_live_offline_js",
  timeoutMs: 300,
});
offlineClient.captureException(new Error("offline js boom"));
await offlineClient.captureMessage("offline js msg");
const offlineFlushed = await offlineClient.flush(3000);

// Invalid scheme file:///
const fileClient = sdk.createClient({
  endpoint: "file:///C:/Windows/win.ini",
  apiKey: "tb_live_file_js",
  timeoutMs: 300,
});
const fileOk = await fileClient.captureException(new Error("file scheme boom"));
await fileClient.flush(1000);

// Live server 401 unauthorized
const unauthClient = sdk.createClient({
  endpoint: process.env.LIVE_URL,
  apiKey: "tb_live_00000000000000000000000000000000",
  timeoutMs: 1000,
});
const unauthOk = await unauthClient.captureMessage("unauth js msg");
await unauthClient.flush(2000);

console.log(JSON.stringify({
  uncaughtCount,
  unhandledCount,
  offlineFlushed,
  offlineStats: offlineClient.getStats(),
  fileOk,
  fileStats: fileClient.getStats(),
  unauthOk,
  unauthStats: unauthClient.getStats(),
}));
"""
    env = os.environ.copy()
    env["SDK_PATH"] = str(JS_SDK_PATH)
    env["CLOSED_URL"] = closed_url
    env["LIVE_URL"] = live_server.base_url

    run_fs = subprocess.run(
        ["node", "--input-type=module", "-e", node_failsafe_script],
        env=env,
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert run_fs.returncode == 0, f"Node fail-safe script failed (code={run_fs.returncode}):\n{run_fs.stderr}"
    fs_out = json.loads(run_fs.stdout.strip().splitlines()[-1])
    assert fs_out["uncaughtCount"] == 0
    assert fs_out["unhandledCount"] == 0
    assert fs_out["offlineFlushed"] is True
    assert fs_out["offlineStats"]["delivered"] == 0
    assert fs_out["offlineStats"]["failed"] == 2
    assert fs_out["fileOk"] is False
    assert fs_out["fileStats"]["active"] is False
    assert fs_out["unauthOk"] is False
    assert fs_out["unauthStats"]["lastStatus"] == 401
    assert fs_out["unauthStats"]["delivered"] == 0


def test_lab_trigger_all_five_scenarios_and_error_codes_live_8010(live_server: LiveServer) -> None:
    """POST /api/v1/lab/trigger delivers all 5 scenarios live over HTTP via Python SDK and enforces 404/422."""
    lab_proj = httpx.post(
        f"{live_server.base_url}/api/v1/projects",
        json={"name": "Test Lab Senaryo Projesi"},
        timeout=5.0,
    ).json()
    spike_proj = httpx.post(
        f"{live_server.base_url}/api/v1/projects",
        json={"name": "Test Lab Spike Projesi"},
        timeout=5.0,
    ).json()

    # 1. zero_division
    r_zde = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": lab_proj["id"], "scenario": "zero_division"},
        timeout=10.0,
    )
    assert r_zde.status_code == 200
    zde_body = r_zde.json()
    assert zde_body["sent_count"] == 1
    assert zde_body["delivered_count"] == 1
    assert zde_body["status"] == "open"
    assert zde_body["issue_id"] is not None

    zde_detail = httpx.get(
        f"{live_server.base_url}/api/v1/issues/{zde_body['issue_id']}",
        timeout=5.0,
    ).json()
    assert zde_detail["error_type"] == "ZeroDivisionError"
    assert zde_detail["culprit"] == "lab.py:_raise_zero_division"
    assert zde_detail["latest_event"]["sdk_name"] == "trace-beacon-python"

    # 2. key_error
    r_key = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": lab_proj["id"], "scenario": "key_error"},
        timeout=10.0,
    )
    assert r_key.status_code == 200
    key_body = r_key.json()
    assert key_body["sent_count"] == 1
    assert key_body["delivered_count"] == 1
    key_detail = httpx.get(
        f"{live_server.base_url}/api/v1/issues/{key_body['issue_id']}",
        timeout=5.0,
    ).json()
    assert key_detail["error_type"] == "KeyError"
    assert key_detail["culprit"] == "lab.py:_raise_key_error"

    # 3. sensitive_payload -> verify ZERO raw sensitive values in SQLite
    r_sec = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": lab_proj["id"], "scenario": "sensitive_payload"},
        timeout=10.0,
    )
    assert r_sec.status_code == 200
    sec_body = r_sec.json()
    assert sec_body["sent_count"] == 1
    assert sec_body["delivered_count"] == 1

    sec_detail = httpx.get(
        f"{live_server.base_url}/api/v1/issues/{sec_body['issue_id']}",
        timeout=5.0,
    ).json()
    sec_ev = sec_detail["latest_event"]
    assert sec_ev["error_type"] == "ValueError"
    assert "[MASKED]" in sec_ev["message"]
    assert sec_ev["request_context"]["headers"]["Authorization"] == "[MASKED]"
    assert sec_ev["request_context"]["body"]["password"] == "[MASKED]"
    assert sec_ev["request_context"]["body"]["credit_card"] == "[MASKED]"
    assert sec_ev["request_context"]["body"]["cvv"] == "[MASKED]"
    assert sec_ev["extra"]["access_token"] == "[MASKED]"
    assert sec_ev["extra"]["secret"] == "[MASKED]"
    assert sec_ev["extra"]["card_number"] == "[MASKED]"

    lab_sentinels = [
        "ornek.kullanici@example.com",
        "demoHeader.demoPayload.demoSignature",
        "demo-user-pass",
        "4532-1111-2222-3333",
        "731",
        "demo-access-value",
        "demo-app-value",
    ]
    conn = sqlite3.connect(str(live_server.db_path))
    try:
        ev_rows = conn.execute(
            "SELECT message, stack_trace, request_context_json, extra_json "
            "FROM events WHERE issue_id = ?",
            (sec_body["issue_id"],),
        ).fetchall()
        iss_rows = conn.execute(
            "SELECT title, culprit FROM issues WHERE id = ?",
            (sec_body["issue_id"],),
        ).fetchall()
    finally:
        conn.close()

    sec_dump = " ".join(str(col) for row in (*ev_rows, *iss_rows) for col in row)
    for sentinel in lab_sentinels:
        assert sentinel not in sec_dump, f"Lab sensitive_payload leaked into SQLite: {sentinel}"

    # 4. regression -> resolved -> reopened and bubbles to top of issues list
    r_reg1 = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": lab_proj["id"], "scenario": "regression"},
        timeout=10.0,
    )
    assert r_reg1.status_code == 200
    reg1 = r_reg1.json()
    assert reg1["sent_count"] == 2
    assert reg1["delivered_count"] == 2
    assert reg1["reopened"] is True
    assert reg1["status"] == "reopened"
    reg_issue_id = reg1["issue_id"]
    assert reg_issue_id is not None

    # Resolve regression issue and push another issue above it, then re-trigger regression
    assert (
        httpx.patch(
            f"{live_server.base_url}/api/v1/issues/{reg_issue_id}/status",
            json={"status": "resolved"},
            timeout=5.0,
        ).status_code
        == 200
    )
    time.sleep(0.02)
    assert (
        httpx.post(
            f"{live_server.base_url}/api/v1/lab/trigger",
            json={"project_id": lab_proj["id"], "scenario": "zero_division"},
            timeout=10.0,
        ).status_code
        == 200
    )
    before_top = httpx.get(
        f"{live_server.base_url}/api/v1/issues",
        params={"project_id": lab_proj["id"]},
        timeout=5.0,
    ).json()["items"][0]["id"]
    assert before_top == zde_body["issue_id"]

    time.sleep(0.02)
    r_reg2 = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": lab_proj["id"], "scenario": "regression"},
        timeout=10.0,
    )
    assert r_reg2.status_code == 200
    reg2 = r_reg2.json()
    assert reg2["sent_count"] == 1
    assert reg2["delivered_count"] == 1
    assert reg2["reopened"] is True
    assert reg2["status"] == "reopened"

    after_items = httpx.get(
        f"{live_server.base_url}/api/v1/issues",
        params={"project_id": lab_proj["id"]},
        timeout=5.0,
    ).json()["items"]
    assert after_items[0]["id"] == reg_issue_id
    assert after_items[0]["status"] == "reopened"

    # 5. spike_storm on fresh project -> 10 real ConnectionError events + active spike_alerts row
    r_spike = httpx.post(
        f"{live_server.base_url}/api/v1/lab/trigger",
        json={"project_id": spike_proj["id"], "scenario": "spike_storm"},
        timeout=15.0,
    )
    assert r_spike.status_code == 200
    spike_body = r_spike.json()
    assert spike_body["sent_count"] == 10
    assert spike_body["delivered_count"] == 10
    assert spike_body["spike_triggered"] is True

    alerts_res = httpx.get(
        f"{live_server.base_url}/api/v1/alerts",
        params={"project_id": spike_proj["id"], "active_only": "true"},
        timeout=5.0,
    )
    assert alerts_res.status_code == 200
    alerts = alerts_res.json()["items"]
    assert len(alerts) == 1
    assert alerts[0]["event_count"] == 10
    assert alerts[0]["threshold"] == 10
    assert alerts[0]["window_minutes"] == 5
    assert alerts[0]["acknowledged"] is False

    conn = sqlite3.connect(str(live_server.db_path))
    try:
        ev_cnt = conn.execute(
            "SELECT COUNT(*) FROM events WHERE project_id = ? AND sdk_name = 'trace-beacon-python'",
            (spike_proj["id"],),
        ).fetchone()[0]
        iss_row = conn.execute(
            "SELECT error_type, occurrence_count FROM issues WHERE project_id = ?",
            (spike_proj["id"],),
        ).fetchone()
    finally:
        conn.close()

    assert ev_cnt == 10
    assert iss_row == ("ConnectionError", 10)

    # 6. Invalid project / scenario / extra field -> 404 / 422
    assert (
        httpx.post(
            f"{live_server.base_url}/api/v1/lab/trigger",
            json={"project_id": "non-existent-project", "scenario": "zero_division"},
            timeout=5.0,
        ).status_code
        == 404
    )
    assert (
        httpx.post(
            f"{live_server.base_url}/api/v1/lab/trigger",
            json={"project_id": lab_proj["id"], "scenario": "unknown_scenario"},
            timeout=5.0,
        ).status_code
        == 422
    )
    assert (
        httpx.post(
            f"{live_server.base_url}/api/v1/lab/trigger",
            json={
                "project_id": lab_proj["id"],
                "scenario": "zero_division",
                "forbidden_extra": True,
            },
            timeout=5.0,
        ).status_code
        == 422
    )


def test_concurrent_same_fingerprint_ingest_has_zero_sqlite_races(
    live_server: LiveServer,
    tmp_path: Path,
) -> None:
    """Simultaneous ingest calls for the same new fingerprint must never raise IntegrityError or HTTP 500."""
    import concurrent.futures
    import threading

    from app.config import Settings
    from app.database import init_db
    from app.models import IngestEventRequest
    from app.services import ingest_event, list_projects
    from app.sse import EventBroker

    # 1. Deterministic barrier concurrency check on ingest_event service layer
    race_db = tmp_path / "concurrent_race.db"
    settings = Settings(db_path=race_db)
    init_db(race_db)
    project = list_projects(race_db)[0].model_dump()
    broker = EventBroker()
    req = IngestEventRequest(
        error_type="TypeError",
        message="concurrent burst",
        stack_trace="TypeError: concurrent burst\n    at burst (http://localhost:5174/app.js:12:4)",
        sdk_name="trace-beacon-js",
        sdk_version="0.1.0",
    )
    barrier = threading.Barrier(6)

    def _call_service(_idx: int) -> int:
        barrier.wait()
        return ingest_event(settings, broker, project, req).occurrence_count

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            counts = list(pool.map(_call_service, range(6)))
        assert sorted(counts) == [1, 2, 3, 4, 5, 6]
    finally:
        broker.close()
        _assert_sqlite_files_unlocked_and_removed(race_db)

    # 2. Live HTTP concurrent burst against 127.0.0.1:8010
    proj = httpx.post(
        f"{live_server.base_url}/api/v1/projects",
        json={"name": "Concurrent Ingest Test"},
        timeout=5.0,
    ).json()

    http_barrier = threading.Barrier(6)
    payload = {
        "error_type": "TypeError",
        "message": "concurrent burst",
        "stack_trace": "TypeError: concurrent burst\n    at burst (http://localhost:5174/app.js:12:4)",
        "sdk_name": "trace-beacon-js",
        "sdk_version": "0.1.0",
    }

    def _send(_idx: int) -> int:
        http_barrier.wait()
        resp = httpx.post(
            f"{live_server.base_url}/api/v1/ingest",
            json=payload,
            headers={"X-API-Key": proj["api_key"]},
            timeout=5.0,
        )
        return resp.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(_send, range(6)))

    assert statuses == [201] * 6, f"Concurrent ingest failed with non-201 statuses: {statuses}"

    issues = httpx.get(
        f"{live_server.base_url}/api/v1/issues",
        params={"project_id": proj["id"]},
        timeout=5.0,
    ).json()["items"]
    assert len(issues) == 1
    assert issues[0]["occurrence_count"] == 6

