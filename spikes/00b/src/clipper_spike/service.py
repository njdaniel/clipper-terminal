"""Proof 0B spike gateway (checks 5–9).

Two listeners, one process (overview §3-§4, ADR-016):
* native app on $XDG_RUNTIME_DIR/clipper/service.sock: shell bootstrap, CLI, clipper-mcp. Every connection is
  peer-UID checked before HTTP is parsed (peer.PeerCheckedH11).
* web app on 127.0.0.1:<random port>, for the webview only. The port is held without SO_REUSEPORT and changes
  with every start (as does the epoch). Exact Host check; bearer requests need the exact webview origin; CORS
  never uses a wildcard; WebSocket streams need a single-use ticket consumed before the upgrade.

Check 7 (M3): paper sessions with a lease file and journal, launch intents, adoption at start, takeover,
stuck-launch recovery and "Stop service" drain live in launcher.py; this module wires them to the native API.
Check 9 adds background outbox delivery and journal publication, plus native listings of their durable state.

Check 5 behaviour (launcher, admission fence, activation) is unchanged: when a newer complete runtime is
installed and no job runs, the service fences admission, writes the runtime state file, runs
`systemctl --user daemon-reload` and exits 75 so systemd restarts it on the new runtime.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

import uvicorn
from fastapi import Depends, FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, control, fixtures, indicators, launcher, workspace, lease, paths, publication, drawings, templates, layouts, datasets, symbols, replay, provisional
from .auth import Credentials, open_db
from .peer import PROTOCOL_VERSION, PeerCheckedH11

EXIT_REEXEC = 75
RUNNING_STATES = {"active", "activating", "deactivating", "reloading"}
DEFAULT_ORIGINS = ["clipper://localhost"]

_admission = threading.Lock()
_state = {"admission": "open", "pending_runtime": None, "started": time.time(), "port": None,
          "reuseport": None}
_servers: list[uvicorn.Server] = []
creds: Credentials | None = None


def spike_config() -> dict:
    try:
        return json.loads((paths.config_dir() / "spike.json").read_text())
    except (OSError, ValueError):
        return {}


def protocol_version() -> int:
    return int(spike_config().get("protocol_version_override", PROTOCOL_VERSION))


def log_fence(event: str, **kw) -> None:
    _append("fence.log", {"event": event, "runtime": paths.this_runtime(), "pid": os.getpid(), **kw})


def _append(name: str, rec: dict) -> None:
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        with open(paths.state_dir() / name, "a") as f:
            f.write(json.dumps({"t": time.time(), **rec}) + "\n")
            f.flush()
            os.fsync(f.fileno())
    except OSError as exc:
        if not lease.disk_full(exc):
            raise


def db():
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    c = open_db(paths.state_dir() / "app.db")
    c.execute("""CREATE TABLE IF NOT EXISTS launch_intents(
        job_id TEXT PRIMARY KEY, unit TEXT NOT NULL, runtime TEXT NOT NULL, exec_start TEXT NOT NULL,
        state TEXT NOT NULL, invocation_id TEXT, created REAL NOT NULL)""")
    c.execute("CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, text TEXT NOT NULL, actor TEXT, created REAL)")
    Credentials.init_db(c)
    workspace.init_db(c)
    drawings.init_db(c)
    templates.init_db(c)
    layouts.init_db(c)
    return c


def unit_show(unit: str) -> dict:
    r = subprocess.run(["systemctl", "--user", "show", unit, "-p", "ActiveState,SubState,InvocationID,MainPID"],
                       capture_output=True, text=True)
    return dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)


def running_jobs() -> list[dict]:
    out = []
    with db() as c:
        for job_id, unit, runtime, state in c.execute(
                "SELECT job_id, unit, runtime, state FROM launch_intents WHERE state != 'ended'").fetchall():
            s = unit_show(unit)
            if s.get("ActiveState") in RUNNING_STATES:
                out.append({"job_id": job_id, "unit": unit, "runtime": runtime, **s})
            else:
                try:
                    c.execute("UPDATE launch_intents SET state='ended' WHERE job_id=?", (job_id,))
                except sqlite3.Error as exc:
                    if not lease.disk_full(exc):
                        raise
                    print(f"clipper: could not update backtest state: {exc}", file=sys.stderr)
    return out


def instance_id() -> str:
    f = paths.state_dir() / "instance.json"
    try:
        return json.loads(f.read_text())["instance"]
    except (OSError, ValueError, KeyError):
        inst = uuid.uuid4().hex
        try:
            f.write_text(json.dumps({"instance": inst}))
        except OSError as exc:
            if not lease.disk_full(exc):
                raise
        return inst


# ======================================================================= native app (Unix socket)
MCP_GRANT_HEADER = "x-clipper-grant"


def _grant(request: Request) -> dict | None:
    """A presented grant selects MCP authentication for the entire native request."""
    tokens = request.headers.getlist(MCP_GRANT_HEADER)
    if not tokens:
        return None
    if not hasattr(request.state, "mcp_grant"):
        grant = creds.check_grant(tokens[0]) if len(tokens) == 1 and tokens[0] else None
        if grant is None:
            raise control.Refused(401, "invalid_grant")
        request.state.mcp_grant = grant
    return request.state.mcp_grant


native = FastAPI(title="clipper-spike-native", version=__version__, dependencies=[Depends(_grant)])


@native.exception_handler(control.Refused)
async def native_refusal(request: Request, exc: control.Refused):
    return refused(exc)


@native.exception_handler(sqlite3.Error)
@native.exception_handler(OSError)
async def database_or_io_error(request: Request, exc: Exception):
    if lease.disk_full(exc):
        return JSONResponse(status_code=503, content={"error": "storage_failure", "retryable": True})
    launcher.log("native_io_error", error_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"error": "service_io_error"})


class JobRequest(BaseModel):
    seconds: float = 60
    # proof 0C (Q2): "backtest" runs clipper_spike.backtest_worker (a NautilusTrader BacktestEngine over fixture
    # bars); the default stays 0B's synthetic sleep worker, so 0B's checks are unchanged
    kind: str = "sleep"
    spec: dict = Field(default_factory=dict)


class BootstrapRequest(BaseModel):
    attach_key: str


class GrantRequest(BaseModel):
    client: str
    scopes: list[str]


class RotateRequest(BaseModel):
    grace_seconds: float = 10


@native.get("/v1/hello")
def hello():
    return {"protocol_version": protocol_version(), "code_version": __version__, "runtime": paths.this_runtime(),
            "instance": creds.instance, "epoch": creds.epoch}


@native.get("/v1/status")
def status():
    return {"code_version": __version__, "runtime": paths.this_runtime(), "pid": os.getpid(),
            "sys_executable": sys.executable, "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
            "state_file_active": paths.read_active(), "installed_runtimes": paths.installed_runtimes(),
            "admission": _state["admission"], "pending_runtime": _state["pending_runtime"],
            "jobs_running": running_jobs(), "sessions_live": launcher.live_sessions(), "epoch": creds.epoch, "web_port": _state["port"],
            "web_port_so_reuseport": _state["reuseport"]}


@native.post("/v1/bootstrap/webview")
def bootstrap_webview(req: BootstrapRequest):
    token, rec = creds.issue_bearer(req.attach_key)
    _append("auth.log", {"event": "bearer_issued", "bearer_id": rec["id"], "attach_key": req.attach_key,
                         "rotated_previous": rec["rotated_previous"]})
    return {"protocol_version": protocol_version(), "port": _state["port"], "epoch": creds.epoch,
            "instance": creds.instance, "bearer": token, "bearer_id": rec["id"],
            "bearer_expires_in": int(rec["expires"] - time.time()), "expected_origins": creds.expected_origins,
            "scopes": rec["scopes"]}


@native.post("/v1/jobs")
def start_job(req: JobRequest):
    with _admission:
        if _state["admission"] != "open":
            return admission_refused()
        runtime = paths.this_runtime()
        python = str(paths.RUNTIMES_ROOT / runtime / "venv/bin/python")
        job_id = uuid.uuid4().hex[:12]
        unit = f"clipper-job-{job_id}.service"
        if req.kind == "backtest":
            from . import backtest_worker
            try:
                spec = backtest_worker.parse_spec(json.dumps(req.spec))
            except (ValueError, TypeError, KeyError) as e:
                return JSONResponse(status_code=400, content={"error": "bad_backtest_spec", "detail": str(e)})
            if err := _licence(spec["symbol"]):         # A4: a backtest reads the symbol's data
                return err
            exec_start = [python, "-I", "-m", "clipper_spike.backtest_worker", job_id, json.dumps(spec, sort_keys=True)]
        elif req.kind == "sleep":
            exec_start = [python, "-I", "-m", "clipper_spike.worker", job_id, str(req.seconds)]
        else:
            return JSONResponse(status_code=400, content={"error": "unknown_job_kind", "known": ["sleep", "backtest"]})
        with db() as c:
            c.execute("INSERT INTO launch_intents VALUES (?,?,?,?,?,?,?)",
                      (job_id, unit, runtime, json.dumps(exec_start), "starting", None, time.time()))
        r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}",
                            "--property=TimeoutStopSec=30", "--", *exec_start], capture_output=True, text=True)
        if r.returncode != 0:
            with db() as c:
                c.execute("UPDATE launch_intents SET state='ended' WHERE job_id=?", (job_id,))
            return JSONResponse(status_code=500, content={"error": "launch_failed", "detail": r.stderr[-500:]})
        s = unit_show(unit)
        with db() as c:
            c.execute("UPDATE launch_intents SET state='running', invocation_id=? WHERE job_id=?",
                      (s.get("InvocationID"), job_id))
        log_fence("job_started", job_id=job_id, unit=unit, job_runtime=runtime)
        return {"job_id": job_id, "unit": unit, "runtime": runtime, "exec_start": exec_start, **s}


def admission_refused() -> JSONResponse:
    if _state["admission"] == "draining":
        log_fence("admission_refused", reason="draining")
        return JSONResponse(status_code=503, content={"error": "service_draining", "retryable": False})
    log_fence("admission_refused", reason="fenced")
    return JSONResponse(status_code=503, content={"error": "admission_fenced", "retryable": True,
                                                  "pending_runtime": _state["pending_runtime"]})


class SessionRequest(BaseModel):
    seconds: float = 600
    fault: str = ""
    launch: bool = True


class LaunchRequest(BaseModel):
    fault: str = ""


def fault_refused(fault: str) -> JSONResponse | None:
    if fault not in launcher.FAULTS:
        return JSONResponse(status_code=400, content={"error": "unknown_fault"})
    if fault and not launcher.faults_allowed():   # test hook only (review M7)
        return JSONResponse(status_code=403, content={"error": "faults_not_allowed"})
    return None


def caller(request: Request) -> dict:
    """Who is calling: an MCP principal (a valid grant), or the human principal and the login its process is in."""
    c = request.scope.get("client")
    pid = c[1] if c and c[0] == "peer-pid" else None
    return control.who(pid, _grant(request), request.headers.get("x-clipper-client"))


def refused(e: control.Refused) -> JSONResponse:
    return JSONResponse(status_code=e.status, content=e.body())


@native.get("/v1/whoami")
def whoami(request: Request):
    try:
        return caller(request)
    except control.Refused as e:
        return refused(e)


@native.post("/v1/sessions")
def create_session(req: SessionRequest, request: Request):
    if (bad := fault_refused(req.fault)) is not None:
        return bad
    try:
        w = caller(request)
        control.check_creator(w)   # paper sessions start only from an active login; it becomes the controller
    except control.Refused as e:
        launcher.log("session_create_refused", why=e.code, **e.detail)
        return refused(e)
    with _admission:
        if _state["admission"] != "open":
            return admission_refused()
        rec = launcher.create_session(req.seconds, req.fault)
        rec["controller"] = control.bind_creator(rec["session"], w)
        if req.launch:
            rec["launch"] = launcher.launch(rec["session"], req.fault)
    return rec


class OrderRequest(BaseModel):
    side: str = "buy"
    qty: float = Field(default=1, allow_inf_nan=False)
    price: float = Field(default=1.0, allow_inf_nan=False)
    delay: float = Field(default=0, ge=0, allow_inf_nan=False)
    fill_after: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class CancelRequest(BaseModel):
    delay: float = Field(default=0, ge=0, allow_inf_nan=False)


class HaltRequest(BaseModel):
    reason: str = ""


class TakeRequest(BaseModel):
    confirm: bool = False
    reason: str = ""


class ReleaseRequest(BaseModel):
    to_login: str
    reason: str = ""


def _control(fn, *a):
    try:
        return fn(*a)
    except control.Refused as e:
        return refused(e)


@native.get("/v1/sessions/{session}/control")
def session_control(session: str, request: Request):
    def f():
        w = caller(request)
        ctrl = control.controller(session)
        if ctrl is None:
            raise control.Refused(404, "no_such_session")
        return {"controller": ctrl, "caller": w, "is_controller": bool(w["login"]) and w["login"] == ctrl["login"]
                and w["principal"] == ctrl["principal"], "ending": launcher.ending(session)}
    return _control(f)


@native.post("/v1/sessions/{session}/orders")
def prepare_order(session: str, req: OrderRequest, request: Request):
    order = req.model_dump(exclude={"delay"}, exclude_none=True)
    return _control(lambda: control.prepare(session, caller(request), order, req.delay))


@native.post("/v1/sessions/{session}/approvals/{approval_id}/approve")
def approve(session: str, approval_id: str, request: Request):
    return _control(lambda: control.approve(session, approval_id, caller(request)))


@native.post("/v1/sessions/{session}/orders/{order_id}/cancel")
def cancel_order(session: str, order_id: str, req: CancelRequest, request: Request):
    return _control(lambda: control.cancel(session, order_id, caller(request), req.delay))


@native.post("/v1/sessions/{session}/stop")
def stop_session(session: str, request: Request):
    return _control(lambda: control.stop(session, caller(request)))


@native.post("/v1/sessions/{session}/halt")
def halt_session(session: str, req: HaltRequest, request: Request):
    return _control(lambda: control.halt(session, caller(request), req.reason))


@native.post("/v1/sessions/{session}/reenable")
def reenable_session(session: str, request: Request):
    return _control(lambda: control.reenable(session, caller(request)))


@native.post("/v1/sessions/{session}/control/take")
def take_control(session: str, req: TakeRequest, request: Request):
    return _control(lambda: control.take(session, caller(request), req.confirm, req.reason))


@native.post("/v1/sessions/{session}/control/release")
def release_control(session: str, req: ReleaseRequest, request: Request):
    return _control(lambda: control.release(session, caller(request), req.to_login, req.reason))


@native.get("/v1/sessions/{session}/worker-state")
def worker_state(session: str):
    row = launcher.session_row(session)
    if row and row["status"] == "finalization_pending":
        return {"state": "finalization_pending", "session": session}
    if row and row["status"].startswith("ended:") and row["terminal"]:
        return {"state": "ended", "session": session, "terminal": json.loads(row["terminal"])}
    return launcher.worker_call(session, {"cmd": "state"}, timeout=5)


@native.get("/v1/sessions/{session}/outbox")
def session_outbox(session: str):
    return control.outbox("session=?", (session,))


@native.get("/v1/sessions/{session}/published")
def session_published(session: str, after: int = 0, limit: int = 256):
    return publication.listing(session, max(0, after), max(1, min(limit, 1000)))


@native.post("/v1/sessions/{session}/launch")
def launch_session(session: str, req: LaunchRequest, request: Request):
    try:
        w = caller(request)
        control.check_creator(w)
        with _admission:
            # An unlaunched session's controller is its creator. Transfer requires a running worker.
            control.require_controller(session, w, "launch")
            if (bad := fault_refused(req.fault)) is not None:
                return bad
            if _state["admission"] != "open":
                return admission_refused()
            r = launcher.launch(session, req.fault)
    except control.Refused as exc:
        return refused(exc)
    return JSONResponse(status_code=409 if "error" in r else 200, content=r)


@native.get("/v1/sessions")
def list_sessions():
    out = []
    for row in launcher.session_rows():
        sid = row["session"]
        row["terminal"] = json.loads(row["terminal"]) if row["terminal"] else None
        its = launcher.session_intents(sid)
        for it in its:
            it["unit_state"] = launcher.unit_show(it["unit"])
        try:
            head = launcher.journal_head(sid)
        except Exception as exc:  # noqa: BLE001
            head = {"error": repr(exc)}
        out.append({**row, "intents": its, "journal": head})
    return out


@native.post("/v1/sessions/{session}/end")
def end_session(session: str, request: Request):
    return _control(lambda: control.end(session, caller(request)))


@native.post("/v1/service/drain")
def drain_service(request: Request):
    """"Stop service": admit no new work, cancel backtests, end paper sessions through their end procedure,
    report the outcome, then exit (0, so Restart=on-failure does not restart it). A human at a login only: an MCP
    principal can never end sessions (D15), and a caller with no login is no one's desktop (Codex review, M4)."""
    try:
        w = caller(request)
        if w["kind"] != "human":
            raise control.Refused(403, "mcp_cannot_control", action="stop_service")
        if not w["login"]:
            raise control.Refused(403, "no_login", action="stop_service")
    except control.Refused as e:
        launcher.log("drain_refused", why=e.code, **e.detail)
        return refused(e)
    with _admission:
        if _state["admission"] == "draining":
            return JSONResponse(status_code=409, content={"error": "already_draining"})
        _state["admission"] = "draining"
    report = {"started": time.time(), "service_pid": os.getpid(), "epoch": creds.epoch}
    failures = []

    def drain_step(label, operation, fallback=None):
        try:
            return operation()
        except (OSError, sqlite3.Error) as exc:
            if not lease.disk_full(exc):
                raise
            failures.append(label)
            with contextlib.suppress(OSError):
                print(f"clipper: drain {label}: {exc}", file=sys.stderr, flush=True)
            return fallback

    def save_job(job_id):
        with contextlib.closing(db()) as c:
            c.execute("UPDATE launch_intents SET state='ended' WHERE job_id=?", (job_id,))

    def _exit():
        time.sleep(0.5)
        try:
            drain_step("exit log", lambda: launcher.log("service_exiting_after_drain"))
        finally:
            for srv in _servers:
                srv.should_exit = True

    try:
        drain_step("start log", lambda: launcher.log("drain_started", **report))
        hold = float(spike_config().get("drain_hold_seconds", 0))
        if hold:
            drain_step("hold log", lambda: launcher.log("drain_hold", seconds=hold))
            time.sleep(hold)
        jobs = []
        for j in drain_step("backtest listing", running_jobs, []):
            stopped = drain_step("backtest stop", lambda: launcher.stop_unit(j["unit"]))
            if stopped is not None:
                drain_step("backtest status", lambda: save_job(j["job_id"]))
                jobs.append({"job_id": j["job_id"], "unit": j["unit"], "outcome": "cancelled", **stopped})
        report["backtests_cancelled"] = jobs
        report["paper_sessions"] = drain_step("paper sessions", launcher.drain_sessions, [])
        report["finished"] = time.time()
        report["outcome"] = ("drained" if not failures and all(p["drained"] for p in report["paper_sessions"])
                             else "drained_with_interruptions")
        drain_step("report", lambda: (paths.state_dir() / "drain-report.json").write_text(json.dumps(report, indent=1)))
        drain_step("finish log", lambda: launcher.log("drain_finished", outcome=report["outcome"],
                                                    sessions=len(report["paper_sessions"]), backtests=len(jobs)))
        if failures:
            report["storage_errors"] = failures
        return report
    finally:
        threading.Thread(target=_exit, daemon=True).start()


@native.get("/v1/jobs")
def list_jobs():
    with db() as c:
        rows = c.execute("SELECT job_id, unit, runtime, exec_start, state, invocation_id, created "
                         "FROM launch_intents ORDER BY created").fetchall()
    keys = ["job_id", "unit", "runtime", "exec_start", "state", "invocation_id", "created"]
    return [dict(zip(keys, r)) | {"unit_state": unit_show(r[1])} for r in rows]


# ---- grants: managed by the human's native clients only; an MCP principal can never manage grants (§8)
@native.post("/v1/grants")
def create_grant(req: GrantRequest, request: Request):
    if MCP_GRANT_HEADER in request.headers:
        return JSONResponse(status_code=403, content={"error": "grant_management_not_allowed_for_mcp"})
    token = creds.create_grant(req.client, req.scopes)
    _append("auth.log", {"event": "grant_created", "client": req.client, "scopes": req.scopes})
    return {"client": req.client, "principal": f"mcp:{req.client}", "token": token}


@native.post("/v1/grants/{client}/rotate")
def rotate_grant(client: str, req: RotateRequest, request: Request):
    if MCP_GRANT_HEADER in request.headers:
        return JSONResponse(status_code=403, content={"error": "grant_management_not_allowed_for_mcp"})
    token = creds.rotate_grant(client, req.grace_seconds)
    if token is None:
        return JSONResponse(status_code=404, content={"error": "no_live_grant"})
    _append("auth.log", {"event": "grant_rotated", "client": client, "grace_seconds": req.grace_seconds})
    return {"client": client, "principal": f"mcp:{client}", "token": token, "old_token_valid_for": req.grace_seconds}


@native.delete("/v1/grants/{client}")
def revoke_grant(client: str, request: Request):
    if MCP_GRANT_HEADER in request.headers:
        return JSONResponse(status_code=403, content={"error": "grant_management_not_allowed_for_mcp"})
    ok = creds.revoke_grant(client)
    _append("auth.log", {"event": "grant_revoked", "client": client, "was_live": ok})
    return {"client": client, "revoked": ok}


@native.get("/v1/grants")
def list_grants():
    return creds.list_grants()


# ---- 0C/0D prototype: market data for native clients (CLI, clipper-mcp). The same functions serve the chart,
# so an agent reads exactly the numbers the chart draws (overview §3). A human's CLI needs no grant (same UID);
# an MCP principal needs the market:read scope. Read-only.
MCP_MAX_BARS = 2000


def _market_read(request: Request, count: int, cap: int) -> JSONResponse | None:
    g = _grant(request)
    if g is not None and "market:read" not in g["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope", "needed": "market:read"})
    if count < 1 or count > cap:
        return JSONResponse(status_code=400, content={"error": "count_out_of_range", "max": cap})
    return None


def _licence(symbol: str, purpose: str = "personal") -> JSONResponse | None:
    """Draft A4: every route that hands out a symbol's data (bars, indicators, trades, backtests) asks whether its
    dataset's licence allows the purpose; 451 with the reasons when it does not (an ended licence allows nothing)."""
    r = datasets.guard(symbol, purpose)
    if r is None:
        return None
    return JSONResponse(status_code=400 if r["error"] == "bad_purpose" else 451, content=r)


def _market(fn):
    try:
        return fn()
    except indicators.SpecError as e:
        return JSONResponse(status_code=400, content={"error": "bad_spec", "detail": str(e)})
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "unknown_series", "catalog": fixtures.catalog()})


@native.get("/v1/market/catalog")
def market_catalog(request: Request):
    if err := _market_read(request, 1, 1):
        return err
    return {**fixtures.catalog(), "indicators": {k: {"defaults": list(v[0]), "pane": v[1], "lines": list(v[2])}
                                                 for k, v in indicators.KINDS.items()}}


@native.get("/v1/market/bars")
def market_bars(request: Request, symbol: str, timeframe: str, count: int = 50, end: int | None = None,
                transform: str = "", purpose: str = "personal"):
    if err := _market_read(request, count, MCP_MAX_BARS) or _licence(symbol, purpose):
        return err
    if transform not in ("", "heikin_ashi"):
        return JSONResponse(status_code=400, content={"error": "unknown_transform", "known": ["heikin_ashi"]})

    def go():
        d = fixtures.bars(symbol, timeframe, count, end)
        return indicators.heikin_ashi(d) if transform else d
    return _market(go)


@native.get("/v1/market/indicators")
def market_indicators(request: Request, symbol: str, timeframe: str, spec: str, count: int = 50,
                      end: int | None = None, purpose: str = "personal"):
    if err := _market_read(request, count, MCP_MAX_BARS) or _licence(symbol, purpose):
        return err
    return _market(lambda: indicators.indicators(symbol, timeframe, count, end, spec))


@native.get("/v1/market/trades")
def market_trades(request: Request, symbol: str, timeframe: str, count: int = 5000, end: int | None = None,
                  fast: int = 10, slow: int = 30, purpose: str = "personal"):
    if err := _market_read(request, count, fixtures.MAX_BARS) or _licence(symbol, purpose):
        return err
    return _market(lambda: indicators.trades(symbol, timeframe, count, end, fast, slow))


def _replay(symbol: str, timeframe: str, start: float | None, end: float | None, cursor: str | None, limit: int):
    """Draft F2: one bounded batch of a window's trades (replay.py). Window defaults: the last bar."""
    def go():
        t = fixtures.series(symbol, timeframe)[0]
        s = t[-1] if start is None else start
        e = s + fixtures.TIMEFRAMES[timeframe] if end is None else end
        try:
            return replay.ticks(symbol, timeframe, s, e, cursor, limit)
        except replay.ReplayError as x:
            return JSONResponse(status_code=400, content={"error": "bad_window", "detail": str(x)})
    return _market(go)


@native.get("/v1/market/replay/ticks")
def market_replay_ticks(request: Request, symbol: str, timeframe: str, start: float | None = None,
                        end: float | None = None, cursor: str | None = None, limit: int = replay.DEFAULT_TICKS,
                        purpose: str = "personal"):
    if err := _market_read(request, limit, replay.MAX_TICKS) or _licence(symbol, purpose):
        return err
    return _replay(symbol, timeframe, start, end, cursor, limit)


def _provisional(symbol, timeframe, end, spec, o, h, l, c, v, transform):
    """Draft F2: indicators with the replay's forming bar as a provisional last bar (provisional.py)."""
    if transform not in ("", "heikin_ashi"):
        return JSONResponse(status_code=400, content={"error": "unknown_transform", "known": ["heikin_ashi"]})

    def go():
        try:
            return provisional.provisional(symbol, timeframe, end, spec, (o, h, l, c, v), transform)
        except provisional.ProvisionalError as x:
            return JSONResponse(status_code=400, content={"error": "bad_bar", "detail": str(x)})
    return _market(go)


def _bar_at(symbol: str, timeframe: str, t: float):
    return _market(lambda: provisional.bar_at(symbol, timeframe, t))


@native.get("/v1/market/replay/provisional")
def market_replay_provisional(request: Request, symbol: str, timeframe: str, end: int, o: float, h: float, l: float,
                              c: float, v: float, spec: str = "", transform: str = "", purpose: str = "personal"):
    if err := _market_read(request, 1, 1) or _licence(symbol, purpose):
        return err
    return _provisional(symbol, timeframe, end, spec, o, h, l, c, v, transform)


@native.get("/v1/market/replay/at")
def market_replay_at(request: Request, symbol: str, timeframe: str, t: float, purpose: str = "personal"):
    if err := _market_read(request, 1, 1) or _licence(symbol, purpose):
        return err
    return _bar_at(symbol, timeframe, t)


# ---- 0D prototype: chart workspace (state of record, revisions, change log). CLI needs no grant (same UID);
# an MCP principal needs workspace:read to read and workspace:write to change a chart.
def _ws_scope(request: Request, scope: str) -> str:
    g = _grant(request)
    if g is not None and scope not in g["scopes"]:
        raise workspace.WorkspaceError(403, "scope", needed=scope)
    return g["principal"] if g is not None else "cli"


def _ws(fn):
    try:
        with contextlib.closing(db()) as c:
            return fn(c)
    except workspace.WorkspaceError as e:
        return JSONResponse(status_code=e.status, content=e.body)


class ChartChange(BaseModel):
    expected_revision: int
    symbol: str | None = None
    timeframe: str | None = None
    chart_type: str | None = None
    indicators: list[str] | None = None
    styles: dict | None = None                         # B4: indicator id -> {colors, width, hidden}
    compare: list[str] | None = None                   # D4: symbols overlaid in percent
    timezone: str | None = None                        # D6: UTC, local or an IANA zone (display only)
    sync: dict | None = None                           # E1: {link, crosshair, time}, keys given are changed
    sessions: dict | None = None                       # D5: {breaks, shading}, keys given are changed
    grid: dict | None = None                           # E3: {arrangement, cells}, keys given are changed

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if k != "expected_revision" and v is not None}


# D37 prototype: drawings per symbol (models shared by the native and webview routes).
class DrawingNew(BaseModel):
    symbol: str
    kind: str
    points: list
    style: dict | None = None


class TemplateSave(BaseModel):
    name: str
    indicators: list[str] = []
    styles: dict = {}
    expected_revision: int | None = None               # None: create only; the current revision: replace
    delete: bool = False


class LayoutChange(BaseModel):
    """E2: action save (windows None: the shell's reported window set), rename (new_name), delete or apply."""
    name: str
    action: str = "save"
    windows: list | None = None
    expected_revision: int | None = None               # save: None creates only; rename/delete: the current one
    new_name: str | None = None


class WindowsReport(BaseModel):
    windows: list


def _layout_action(c, req: LayoutChange, actor: str):
    if req.action == "save":
        return layouts.save(c, req.name, req.windows, req.expected_revision, actor)
    if req.action == "rename":
        return layouts.rename(c, req.name, req.new_name, req.expected_revision, actor)
    if req.action == "delete":
        return layouts.delete(c, req.name, req.expected_revision, actor)
    if req.action == "apply":
        return layouts.apply(c, req.name, actor)
    raise workspace.WorkspaceError(400, "bad_action", known=["save", "rename", "delete", "apply"])


class DrawingChange(BaseModel):
    expected_revision: int
    points: list | None = None
    style: dict | None = None
    delete: bool = False


@native.get("/v1/workspace/charts")
def ws_list(request: Request):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), {"charts": workspace.list_charts(c)})[1])


@native.get("/v1/workspace/charts/{chart_id}")
def ws_get(chart_id: str, request: Request):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), workspace.get(c, chart_id))[1])


@native.post("/v1/workspace/charts/{chart_id}")
def ws_set(chart_id: str, req: ChartChange, request: Request):
    def go(c):
        actor = _ws_scope(request, "workspace:write")
        r = workspace.update(c, chart_id, req.expected_revision, req.fields(), actor)
        _append("workspace.log", {"event": "chart_changed", "chart_id": chart_id, "actor": actor,
                                  "revision": r["revision"], "changed": r["changed"]})
        return r
    return _ws(go)


@native.get("/v1/workspace/drawings")
def ws_drawings(request: Request, symbol: str):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), drawings.snapshot(c, symbol))[1])


@native.post("/v1/workspace/drawings")
def ws_drawing_new(req: DrawingNew, request: Request):
    return _ws(lambda c: drawings.create(c, req.symbol, req.kind, req.points, req.style,
                                         _ws_scope(request, "workspace:write")))


@native.get("/v1/workspace/drawings/{drawing_id}")
def ws_drawing_get(drawing_id: str, request: Request):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), drawings.get(c, drawing_id))[1])


@native.post("/v1/workspace/drawings/{drawing_id}")
def ws_drawing_change(drawing_id: str, req: DrawingChange, request: Request):
    return _ws(lambda c: drawings.change(c, drawing_id, req.expected_revision, req.points, req.style, req.delete,
                                         _ws_scope(request, "workspace:write")))


# Draft issue D3 (part): symbol search over what the service can chart.
@native.get("/v1/symbols/search")
def symbols_search(q: str = "", kind: str | None = None, limit: int = 20):
    r = symbols.search(q, kind, limit)
    return JSONResponse(status_code=400, content=r) if "error" in r else r


# Draft issue A4 (part): dataset licences and what each allows.
@native.get("/v1/datasets")
def datasets_list():
    return {"datasets": datasets.records(), "purge_plan": datasets.purge_plan(), "purges": datasets.purges()}


class PurgeRequest(BaseModel):
    confirm: str | None = None                         # the plan_id of the plan shown; absent: show the plan


@native.post("/v1/datasets/purge")
def datasets_purge(req: PurgeRequest, request: Request):
    """Draft A4: delete the files of datasets whose licence ended. The human's CLI only: an MCP grant is refused,
    like grant management. Without confirm (or with a stale plan_id) nothing is deleted."""
    if _grant(request) is not None:
        return JSONResponse(status_code=403, content={"error": "human_only", "detail": "purge from the CLI"})
    if req.confirm is None:
        return datasets.purge_plan()
    r = datasets.purge(req.confirm)
    return JSONResponse(status_code=409, content=r) if "error" in r else r   # the purge log is the record


@native.get("/v1/datasets/check")
def datasets_check(symbol: str, purpose: str):
    rec = datasets.for_symbol(symbol)
    if rec is None:
        return JSONResponse(status_code=404, content={"error": "unknown_symbol", "known": sorted(fixtures.SYMBOLS)})
    r = datasets.export_check(rec, purpose)
    return JSONResponse(status_code=400, content=r) if "error" in r else r


@native.get("/v1/workspace/templates")
def ws_templates(request: Request):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), templates.list_all(c))[1])


@native.post("/v1/workspace/templates")
def ws_template_save(req: TemplateSave, request: Request):
    def run(c):
        actor = _ws_scope(request, "workspace:write")
        if req.delete:
            return templates.delete(c, req.name, req.expected_revision, actor)
        return templates.save(c, req.name, req.indicators, req.styles, req.expected_revision, actor)
    return _ws(run)


# Draft issue E2: saved layouts (windows and their charts' whole state) and the shell's reported window set.
@native.get("/v1/workspace/layouts")
def ws_layouts(request: Request, name: str | None = None):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"),
                          layouts.get(c, name) if name is not None else layouts.list_all(c))[1])


@native.post("/v1/workspace/layouts")
def ws_layout_change(req: LayoutChange, request: Request):
    def run(c):
        actor = _ws_scope(request, "workspace:write")
        r = _layout_action(c, req, actor)
        _append("workspace.log", {"event": f"layout_{req.action}", "name": req.name, "actor": actor})
        return r
    return _ws(run)


@native.get("/v1/workspace/windows")
def ws_windows(request: Request):
    return _ws(lambda c: (_ws_scope(request, "workspace:read"), layouts.reported())[1])


@native.get("/v1/mcp/whoami")
def mcp_whoami(request: Request):
    g = _grant(request)
    if g is None:
        return JSONResponse(status_code=401, content={"error": "grant_invalid"})
    return g


@native.get("/v1/mcp/stream")
def mcp_stream(request: Request):
    """NDJSON event stream for an MCP grant. Closes as soon as the presenting token stops being valid."""
    token = request.headers.get(MCP_GRANT_HEADER)
    g = _grant(request)
    if g is None:
        return JSONResponse(status_code=401, content={"error": "grant_invalid"})
    _append("auth.log", {"event": "mcp_stream_opened", "principal": g["principal"]})

    def gen():
        n = 0
        while True:
            if creds.check_grant(token) is None:
                _append("auth.log", {"event": "mcp_stream_closed", "principal": g["principal"], "reason": "grant_invalid"})
                yield json.dumps({"event": "closing", "reason": "grant_invalid"}) + "\n"
                return
            n += 1
            yield json.dumps({"event": "tick", "n": n, "principal": g["principal"], "epoch": creds.epoch}) + "\n"
            time.sleep(0.25)

    return StreamingResponse(gen(), media_type="application/x-ndjson")


# ======================================================================= web app (loopback TCP, webview)
web = FastAPI(title="clipper-spike-web", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)


def _expected_host() -> str:
    return f"127.0.0.1:{_state['port']}"


def _record_headers(kind: str, scope_headers, path: str, outcome: str, extra: dict | None = None) -> None:
    h = {k.decode().lower(): v.decode(errors="replace") for k, v in scope_headers}
    proto = h.get("sec-websocket-protocol")
    if proto:  # never log a ticket
        proto = ", ".join("ticket.<redacted>" if p.strip().startswith("ticket.") else p.strip() for p in proto.split(","))
    _append("webview-headers.log", {"kind": kind, "path": path, "origin": h.get("origin"), "host": h.get("host"),
                                     "sec_websocket_protocol": proto, "user_agent": h.get("user-agent"),
                                     "has_authorization": "authorization" in h, "outcome": outcome, **(extra or {})})


@web.middleware("http")
async def host_origin_cors(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.headers.get("host") != _expected_host():
        _record_headers("http", request.scope["headers"], request.url.path, "refused_host")
        return JSONResponse(status_code=421, content={"error": "wrong_host"})
    if request.method == "OPTIONS":
        if origin in creds.expected_origins:
            _record_headers("preflight", request.scope["headers"], request.url.path, "allowed")
            return Response(status_code=204, headers={
                "Access-Control-Allow-Origin": origin, "Vary": "Origin",
                "Access-Control-Allow-Methods": "GET, POST",
                "Access-Control-Allow-Headers": "Authorization, Content-Type", "Access-Control-Max-Age": "60"})
        _record_headers("preflight", request.scope["headers"], request.url.path, "refused_origin")
        return JSONResponse(status_code=403, content={"error": "origin_not_allowed"})
    response = await call_next(request)
    if origin in creds.expected_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    return response


def _web_auth(request: Request) -> tuple[dict | None, JSONResponse | None]:
    origin = request.headers.get("origin")
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else None
    if origin not in creds.expected_origins:
        _record_headers("http", request.scope["headers"], request.url.path, "refused_origin")
        return None, JSONResponse(status_code=403, content={"error": "origin_not_allowed", "seen_origin": origin})
    rec = creds.check_bearer(token)
    if rec is None:
        _record_headers("http", request.scope["headers"], request.url.path, "refused_bearer")
        return None, JSONResponse(status_code=401, content={"error": "bearer_invalid"})
    _record_headers("http", request.scope["headers"], request.url.path, "allowed", {"bearer_id": rec["id"]})
    return rec, None


@web.get("/v1/status")
def web_status(request: Request):
    rec, err = _web_auth(request)
    if err:
        return err
    return {"runtime": paths.this_runtime(), "epoch": creds.epoch, "bearer_id": rec["id"],
            "seen_origin": request.headers.get("origin"), "seen_host": request.headers.get("host")}


class NoteRequest(BaseModel):
    text: str


@web.post("/v1/notes")
def web_note(req: NoteRequest, request: Request):
    rec, err = _web_auth(request)
    if err:
        return err
    if "workspace:write" not in rec["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope"})
    with db() as c:
        nid = c.execute("INSERT INTO notes(text, actor, created) VALUES (?,?,?)",
                        (req.text, f"webview:{rec['id']}", time.time())).lastrowid
    return {"id": nid, "stored": True, "seen_origin": request.headers.get("origin")}


class TicketRequest(BaseModel):
    scopes: list[str]


@web.post("/v1/stream-tickets")
def web_ticket(req: TicketRequest, request: Request):
    rec, err = _web_auth(request)
    if err:
        return err
    if not set(req.scopes) <= set(rec["scopes"]):
        _append("auth.log", {"event": "ticket_refused", "reason": "scope_exceeds_bearer", "requested": req.scopes})
        return JSONResponse(status_code=403, content={"error": "scope_exceeds_bearer"})
    token, t = creds.issue_ticket(rec, req.scopes, request.headers["origin"])
    return {"ticket": token, "expires_in": int(t["expires"] - time.time()), "scopes": t["scopes"], "epoch": t["epoch"]}


# ---- proof 0C: synthetic chart data (D25). Served to the webview only, behind the same Host/Origin/bearer checks.
@web.get("/v1/fixtures")
def web_fixtures(request: Request):
    rec, err = _web_auth(request)
    if err:
        return err
    return {**fixtures.catalog(), "indicators": {k: {"defaults": list(v[0]), "pane": v[1], "lines": list(v[2])}
                                                 for k, v in indicators.KINDS.items()},
            "max_indicators": indicators.MAX_SPECS, "max_period": indicators.MAX_PERIOD}


@web.get("/v1/bars")
def web_bars(request: Request, symbol: str, timeframe: str, count: int = 5000, end: int | None = None, sma: int = 0,
             transform: str = ""):
    rec, err = _web_auth(request)
    if err:
        return err
    if "workspace:read" not in rec["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope"})
    if count < 1 or count > fixtures.MAX_BARS or not 0 <= sma <= 500:
        return JSONResponse(status_code=400, content={"error": "count_out_of_range", "max": fixtures.MAX_BARS})
    if err := _licence(symbol):                        # A4: the chart page is personal use on this machine
        return err
    if transform not in ("", "heikin_ashi"):
        return JSONResponse(status_code=400, content={"error": "unknown_transform", "known": ["heikin_ashi"]})
    try:
        d = fixtures.bars(symbol, timeframe, count, end, sma)
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "unknown_series", "catalog": fixtures.catalog()})
    return indicators.heikin_ashi(d) if transform == "heikin_ashi" else d


def _read_scope(request: Request, count: int):
    rec, err = _web_auth(request)
    if err:
        return err
    if "workspace:read" not in rec["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope"})
    if count < 1 or count > fixtures.MAX_BARS:
        return JSONResponse(status_code=400, content={"error": "count_out_of_range", "max": fixtures.MAX_BARS})
    return None


# 0C prototype: indicators are service-computed so MCP and the chart agree (overview §3).
@web.get("/v1/indicators")
def web_indicators(request: Request, symbol: str, timeframe: str, spec: str, count: int = 5000,
                   end: int | None = None):
    if err := _read_scope(request, count) or _licence(symbol):
        return err
    try:
        return indicators.indicators(symbol, timeframe, count, end, spec)
    except indicators.SpecError as e:
        return JSONResponse(status_code=400, content={"error": "bad_spec", "detail": str(e)})
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "unknown_series", "catalog": fixtures.catalog()})


@web.get("/v1/trades")
def web_trades(request: Request, symbol: str, timeframe: str, count: int = 5000, end: int | None = None,
               fast: int = 10, slow: int = 30):
    if err := _read_scope(request, count) or _licence(symbol):
        return err
    try:
        return indicators.trades(symbol, timeframe, count, end, fast, slow)
    except indicators.SpecError as e:
        return JSONResponse(status_code=400, content={"error": "bad_params", "detail": str(e)})
    except KeyError:
        return JSONResponse(status_code=404, content={"error": "unknown_series", "catalog": fixtures.catalog()})


# Draft F2: the replay mode's trades, a bounded batch per request (the page pages through a window with `cursor`).
@web.get("/v1/replay/ticks")
def web_replay_ticks(request: Request, symbol: str, timeframe: str, start: float | None = None,
                     end: float | None = None, cursor: str | None = None, limit: int = replay.DEFAULT_TICKS):
    rec, err = _web_auth(request)
    if err:
        return err
    if "workspace:read" not in rec["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope"})
    if not 1 <= limit <= replay.MAX_TICKS:
        return JSONResponse(status_code=400, content={"error": "count_out_of_range", "max": replay.MAX_TICKS})
    if err := _licence(symbol):
        return err
    return _replay(symbol, timeframe, start, end, cursor, limit)


# Draft F2: the forming bar's indicator values (provisional last bar), and the bar a replay clock is in.
@web.get("/v1/replay/provisional")
def web_replay_provisional(request: Request, symbol: str, timeframe: str, end: int, o: float, h: float, l: float,
                           c: float, v: float, spec: str = "", transform: str = ""):
    if err := _read_scope(request, 1) or _licence(symbol):
        return err
    return _provisional(symbol, timeframe, end, spec, o, h, l, c, v, transform)


@web.get("/v1/replay/at")
def web_replay_at(request: Request, symbol: str, timeframe: str, t: float):
    if err := _read_scope(request, 1) or _licence(symbol):
        return err
    return _bar_at(symbol, timeframe, t)


# 0D prototype: the chart page reads and changes its chart through the workspace, and follows the change log
# from its snapshot cursor by long-polling (works through the browser dev proxy; the WebSocket stream would too).
@web.get("/v1/workspace/charts/{chart_id}")
def web_ws_get(chart_id: str, request: Request):
    if err := _read_scope(request, 1):
        return err
    workspace.mark_following(chart_id) if workspace.CHART_ID.fullmatch(chart_id) else None
    return _ws(lambda c: workspace.snapshot(c, chart_id))


@web.post("/v1/workspace/charts/{chart_id}")
def web_ws_set(chart_id: str, req: ChartChange, request: Request):
    rec, err = _web_auth(request)
    if err:
        return err
    if "workspace:write" not in rec["scopes"]:
        return JSONResponse(status_code=403, content={"error": "scope"})

    def go(c):
        r = workspace.update(c, chart_id, req.expected_revision, req.fields(), f"webview:{rec['id']}")
        _append("workspace.log", {"event": "chart_changed", "chart_id": chart_id, "actor": f"webview:{rec['id']}",
                                  "revision": r["revision"], "changed": r["changed"]})
        return r
    return _ws(go)


@web.get("/v1/workspace/changes")
async def web_ws_changes(request: Request, after: int, chart: str, wait: float = 25.0, drawings_for: str = "",
                         layouts_too: int = 0):
    if err := _read_scope(request, 1):
        return err
    if not workspace.CHART_ID.fullmatch(chart):
        return JSONResponse(status_code=400, content={"error": "bad_chart_id"})
    keys = [chart]
    if drawings_for:                                   # D37: also wake for the shown symbol's drawings
        if drawings_for not in fixtures.SYMBOLS:
            return JSONResponse(status_code=400, content={"error": "unknown_symbol"})
        keys.append(drawings.log_key(drawings_for))
    if layouts_too:                                    # E2: the shell's main window arranges windows on an apply
        keys.append(layouts.LOG_KEY)
    deadline = time.monotonic() + max(0.0, min(wait, 25.0))
    while True:
        workspace.mark_following(chart)
        with contextlib.closing(db()) as c:
            ch, cur = workspace.changes_after(c, after, keys), workspace.cursor(c)
        if ch or time.monotonic() >= deadline or await request.is_disconnected():
            return {"changes": ch, "cursor": ch[-1]["seq"] if ch else max(after, cur)}
        await asyncio.sleep(0.25)


# D37 prototype: drawings per symbol (trend, ray, hline, rect), the same revision and change-log rules as charts.
def _web_write(request: Request):
    rec, err = _web_auth(request)
    if err:
        return None, err
    if "workspace:write" not in rec["scopes"]:
        return None, JSONResponse(status_code=403, content={"error": "scope"})
    return f"webview:{rec['id']}", None


@web.get("/v1/workspace/drawings")
def web_drawings(request: Request, symbol: str):
    if err := _read_scope(request, 1):
        return err
    return _ws(lambda c: drawings.snapshot(c, symbol))


@web.post("/v1/workspace/drawings")
def web_drawing_new(req: DrawingNew, request: Request):
    actor, err = _web_write(request)
    if err:
        return err

    def go(c):
        r = drawings.create(c, req.symbol, req.kind, req.points, req.style, actor)
        _append("workspace.log", {"event": "drawing_created", "id": r["id"], "symbol": r["symbol"], "actor": actor})
        return r
    return _ws(go)


@web.post("/v1/workspace/drawings/{drawing_id}")
def web_drawing_change(drawing_id: str, req: DrawingChange, request: Request):
    actor, err = _web_write(request)
    if err:
        return err

    def go(c):
        r = drawings.change(c, drawing_id, req.expected_revision, req.points, req.style, req.delete, actor)
        _append("workspace.log", {"event": "drawing_deleted" if req.delete else "drawing_changed", "id": drawing_id,
                                  "revision": r["revision"], "actor": actor})
        return r
    return _ws(go)


@web.get("/v1/symbols/search")
def web_symbols_search(request: Request, q: str = "", kind: str | None = None, limit: int = 20):
    if err := _read_scope(request, 1):
        return err
    r = symbols.search(q, kind, limit)
    return JSONResponse(status_code=400, content=r) if "error" in r else r


# Draft issue E2 (part): chart templates, the same rules as on the native socket.
@web.get("/v1/workspace/templates")
def web_templates(request: Request):
    if err := _read_scope(request, 1):
        return err
    return _ws(lambda c: templates.list_all(c))


@web.post("/v1/workspace/templates")
def web_template_save(req: TemplateSave, request: Request):
    actor, err = _web_write(request)
    if err:
        return err

    def go(c):
        r = (templates.delete(c, req.name, req.expected_revision, actor) if req.delete
             else templates.save(c, req.name, req.indicators, req.styles, req.expected_revision, actor))
        _append("workspace.log", {"event": "template_deleted" if req.delete else "template_saved", "name": req.name,
                                  "actor": actor})
        return r
    return _ws(go)


# Draft issue E2: layouts, the same rules as on the native socket; the shell's main window reports its window set.
@web.get("/v1/workspace/layouts")
def web_layouts(request: Request, name: str | None = None):
    if err := _read_scope(request, 1):
        return err
    return _ws(lambda c: layouts.get(c, name) if name is not None else layouts.list_all(c))


@web.post("/v1/workspace/layouts")
def web_layout_change(req: LayoutChange, request: Request):
    actor, err = _web_write(request)
    if err:
        return err

    def go(c):
        r = _layout_action(c, req, actor)
        _append("workspace.log", {"event": f"layout_{req.action}", "name": req.name, "actor": actor})
        return r
    return _ws(go)


@web.get("/v1/workspace/windows")
def web_windows(request: Request):
    if err := _read_scope(request, 1):
        return err
    return layouts.reported()


@web.post("/v1/workspace/windows")
def web_windows_report(req: WindowsReport, request: Request):
    actor, err = _web_write(request)
    if err:
        return err
    return _ws(lambda c: layouts.report_windows(req.windows, actor))


TOPIC_SCOPES = {"status": "stream:status", "jobs": "stream:jobs"}


@web.websocket("/v1/stream")
async def web_stream(ws: WebSocket):
    """Origin, Host, epoch, expiry and scope are checked, then the ticket is consumed atomically, all BEFORE
    accept(): a refusal is an HTTP 403, never an upgrade (overview §4)."""
    h = ws.headers
    topic = ws.query_params.get("topic", "status")
    offered = [p.strip() for p in h.get("sec-websocket-protocol", "").split(",") if p.strip()]
    ticket = next((p[len("ticket."):] for p in offered if p.startswith("ticket.")), None)
    origin, host = h.get("origin"), h.get("host")

    async def refuse(reason: str):
        """HTTP 403 before any upgrade, carrying the reason (ASGI websocket denial response)."""
        _record_headers("ws", ws.scope["headers"], "/v1/stream", f"refused_{reason}", {"topic": topic})
        try:
            await ws.send_denial_response(JSONResponse(status_code=403, content={"error": reason}))
        except RuntimeError:   # server without the denial-response extension: plain 403
            await ws.close(code=1008)

    if host != _expected_host():
        return await refuse("host")
    if origin not in creds.expected_origins:
        return await refuse("origin")
    if "clipper.v1" not in offered or ticket is None:
        return await refuse("subprotocol")
    t = creds.peek_ticket(ticket)              # checks first (spec order), then an atomic single-use consume
    if t is None:
        return await refuse("ticket_unknown_or_used")
    if t["instance"] != creds.instance or t["epoch"] != creds.epoch:
        return await refuse("epoch")
    if time.time() >= t["expires"]:
        return await refuse("expired")
    if t["origin"] != origin:
        return await refuse("origin_mismatch")
    if TOPIC_SCOPES.get(topic) not in t["scopes"]:
        return await refuse("scope")
    if not creds.bearer_valid(t["bearer_id"]):
        return await refuse("bearer_revoked")
    if creds.consume_ticket(ticket) is None:   # lost a concurrent redemption race: exactly one wins
        return await refuse("ticket_unknown_or_used")
    _record_headers("ws", ws.scope["headers"], "/v1/stream", "accepted", {"topic": topic})
    await ws.accept(subprotocol="clipper.v1")
    n = 0
    try:
        while True:
            if not creds.bearer_valid(t["bearer_id"]):
                await ws.send_text(json.dumps({"event": "closing", "reason": "bearer_revoked"}))
                await ws.close(code=4401)
                return
            n += 1
            await ws.send_text(json.dumps({"event": "tick", "n": n, "topic": topic, "epoch": creds.epoch,
                                           "seen_origin": origin, "seen_host": host}))
            await asyncio.sleep(0.5)
    except Exception:  # client went away
        return


# ======================================================================= runtime activation (check 5)
def activation_loop() -> None:
    me = paths.this_runtime()
    while True:
        time.sleep(2)
        installed = paths.installed_runtimes()
        newest = installed[-1] if installed else None
        if newest is None or newest == me or paths.version_key(newest) < paths.version_key(me):
            continue
        if _state["pending_runtime"] != newest:
            _state["pending_runtime"] = newest
            log_fence("activation_pending", candidate=newest, active=me)
        if running_jobs() or launcher.live_sessions():
            continue
        with _admission:
            if _state["admission"] != "open":
                return
            _state["admission"] = "fenced"
            log_fence("fence_closed", candidate=newest)
        hold = float(spike_config().get("fence_hold_seconds", 0))
        if hold:
            log_fence("fence_hold", seconds=hold)
            time.sleep(hold)
        if running_jobs() or launcher.live_sessions():
            with _admission:
                if _state["admission"] == "fenced":   # never reopen a draining service
                    _state["admission"] = "open"
            log_fence("fence_reopened", reason="job_running")
            continue
        paths.write_active(newest, previous=me, reason="activation")
        log_fence("state_file_written", active=newest, previous=me)
        r = subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)
        log_fence("daemon_reload", returncode=r.returncode, stderr=r.stderr[-300:])
        log_fence("reexec", exit_status=EXIT_REEXEC)
        for s in _servers:
            s.should_exit = True
        return


# ======================================================================= main
def bind_web_socket() -> socket.socket:
    """127.0.0.1, kernel-chosen port, SO_REUSEPORT never set (another process cannot bind it while we run)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    s.bind(("127.0.0.1", int(spike_config().get("fixed_web_port", 0))))
    s.listen(128)
    s.setblocking(False)
    _state["port"] = s.getsockname()[1]
    _state["reuseport"] = s.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT)
    return s


async def serve_all(sock_path: str, web_sock: socket.socket) -> None:
    # proxy_headers off: no loopback peer may assert X-Forwarded-* (review #8)
    native_cfg = uvicorn.Config(native, uds=sock_path, http=PeerCheckedH11, ws="none", lifespan="off",
                                log_level="warning", access_log=False, proxy_headers=False)
    web_cfg = uvicorn.Config(web, http="h11", ws="websockets-sansio", lifespan="off", log_level="warning",
                             access_log=False, ws_max_size=1 << 16, proxy_headers=False)
    _servers[:] = [uvicorn.Server(native_cfg), uvicorn.Server(web_cfg)]
    await asyncio.gather(_servers[0].serve(), _servers[1].serve(sockets=[web_sock]))


def main() -> int:
    global creds
    rd = paths.run_dir()
    rd.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(rd, 0o700)
    lock_fd = os.open(rd / "service.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another clipper service holds the lock", file=sys.stderr)
        return 1
    for d in (paths.data_dir(), paths.config_dir(), paths.state_dir()):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
    sock = paths.socket_path()
    if sock.exists():                            # we hold the lock, so any socket file is stale
        sock.unlink()
    if paths.read_active() is None:
        try:
            paths.write_active(paths.this_runtime(), previous=None, reason="first_start")
        except OSError as exc:
            if not lease.disk_full(exc):
                raise
    os.umask(0o077)
    creds = Credentials(instance_id(), secrets.token_hex(8),
                        spike_config().get("webview_origins", DEFAULT_ORIGINS), db)
    web_sock = bind_web_socket()
    log_fence("service_started", code_version=__version__, epoch=creds.epoch, web_port=_state["port"])
    # adoption before anything else may launch or take over (overview §4 "Service restart without an upgrade")
    launcher.log("service_started", epoch=creds.epoch, runtime=paths.this_runtime(), boot_id=lease.boot_id())
    retry_adoption = False
    try:
        with contextlib.closing(launcher.db()):
            pass
        launcher.log("adoption_pass", results=launcher.adopt_all())
    except (sqlite3.Error, OSError) as exc:
        launcher.log("adoption_retry", error=str(exc))
        retry_adoption = True
    stop_monitor = threading.Event()
    threading.Thread(target=launcher.monitor_loop, args=(stop_monitor, retry_adoption), daemon=True).start()
    threading.Thread(target=launcher.watcher_loop, args=(stop_monitor,), daemon=True).start()
    threading.Thread(target=control.delivery_loop, args=(stop_monitor,), daemon=True).start()
    threading.Thread(target=publication.publisher_loop, args=(stop_monitor,), daemon=True).start()
    threading.Thread(target=activation_loop, daemon=True).start()
    asyncio.run(serve_all(str(sock), web_sock))
    return EXIT_REEXEC if paths.read_active() != paths.this_runtime() else 0


if __name__ == "__main__":
    sys.exit(main())
