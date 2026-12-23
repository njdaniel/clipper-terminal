"""`clipper` CLI for the proof 0B spike. Talks to the service only over the Unix socket (never TCP), checks
the server's UID and the protocol version on every call.

  clipper status | jobs | job start [--seconds N] [--backtest [--symbol S] [--timeframe T] [--bars N]] | service start | service stop [--yes] | hello
  clipper sessions | session start [--seconds N] [--fault F] [--no-launch] | session launch ID [--fault F]
  clipper session end ID | stop ID | control ID | state ID
  clipper session order ID [--side S --qty Q --price P --delay D --fill-after S]
  clipper session approve ID APPROVAL | cancel ID ORDER [--delay D] | outbox ID | published ID [--after SEQ]
  clipper session halt ID [--reason R] | reenable ID
  clipper session take ID [--yes] [--reason R] | release ID --to LOGIN [--reason R]
  clipper whoami                         (the login the service attributes this process to)
  clipper --as-mcp CLIENT ...            (send the MCP grant in CLIENT's token file: an MCP principal)
  clipper runtime info | list | prune [--yes]
  clipper market catalog | bars SYM TF [--count N] [--ha] | indicators SYM TF SPEC [--count N]
  clipper market trades SYM TF [--count N] [--fast F --slow S]    (add --json for JSON; default is a table)
  clipper market ticks SYM TF [--start T --end T --limit N --cursor C]    (F2: a window's trades, one batch)
  clipper chart list | show [ID] | set [ID] [--symbol S] [--timeframe T] [--type C] [--indicators a,b] [--rev N]
  clipper drawing list SYM | create SYM KIND T:P [T:P [T:P]] [--color #rrggbb] [--width N] [--text TEXT]
                 | move ID T:P ... | style ID [--color] [--width] [--text] | delete ID   [--rev N]
                                         (ID defaults to main; without --rev, set uses the current revision)
  clipper mcp grant --client NAME --scopes a,b | rotate --client NAME [--grace S] | revoke --client NAME | grants
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from . import __version__, market, paths
from .peer import PROTOCOL_VERSION, NativeError, native_request


def out(obj) -> None:
    print(json.dumps(obj, indent=1, default=str))


def runtime_info() -> dict:
    return {"code_version": __version__, "runtime": paths.this_runtime(), "sys_executable": sys.executable,
            "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
            "exe": os.readlink("/proc/self/exe"), "state_file_active": paths.read_active()}


def grant_file(client: str):
    return paths.config_dir() / "grants" / f"{client}.token"


def write_token(client: str, token: str) -> str:
    """0600 token file, written atomically; the token never appears in argv, logs or host config (§3)."""
    f = grant_file(client)
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, f)
    return str(f)


def prune(yes: bool) -> int:
    active = paths.read_active()
    report, rc = [], 0
    for v in paths.installed_runtimes():
        users = paths.prefix_users(v)
        entry = {"runtime": v, "active": v == active, "in_use_by": users}
        if v == active or users:
            entry["action"] = "kept"
        elif not yes:
            entry["action"] = "would_remove"
        else:
            r = subprocess.run(["sudo", "apt-get", "purge", "-y", f"clipper-runtime-{v}"],
                               capture_output=True, text=True)
            entry["action"] = "removed" if r.returncode == 0 else "remove_failed"
            entry["apt_tail"] = (r.stdout + r.stderr)[-800:]
            rc |= r.returncode != 0
        report.append(entry)
    out(report)
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(prog="clipper")
    ap.add_argument("--as-mcp", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "jobs", "hello", "whoami"):
        sub.add_parser(name)
    job = sub.add_parser("job").add_subparsers(dest="sub", required=True)
    js = job.add_parser("start")
    js.add_argument("--seconds", type=float, default=60)
    js.add_argument("--backtest", action="store_true", help="NautilusTrader fixture backtest (proof 0C) instead of 0B's sleep worker")
    js.add_argument("--symbol")
    js.add_argument("--timeframe")
    js.add_argument("--bars", type=int)
    svc = sub.add_parser("service").add_subparsers(dest="sub", required=True)
    svc.add_parser("start")
    svc.add_parser("stop").add_argument("--yes", action="store_true")
    sub.add_parser("sessions")
    ses = sub.add_parser("session").add_subparsers(dest="sub", required=True)
    ss = ses.add_parser("start")
    ss.add_argument("--seconds", type=float, default=600)
    ss.add_argument("--fault", default="")
    ss.add_argument("--no-launch", action="store_true")
    sl = ses.add_parser("launch")
    sl.add_argument("session")
    sl.add_argument("--fault", default="")
    for name in ("end", "stop", "control", "state", "outbox", "reenable"):
        ses.add_parser(name).add_argument("session")
    halt = ses.add_parser("halt")
    halt.add_argument("session")
    halt.add_argument("--reason", default="")
    pub = ses.add_parser("published")
    pub.add_argument("session")
    pub.add_argument("--after", type=int, default=0)
    pub.add_argument("--limit", type=int, default=256)
    so = ses.add_parser("order")
    so.add_argument("session")
    so.add_argument("--side", default="buy")
    so.add_argument("--qty", type=float, default=1)
    so.add_argument("--price", type=float, default=1.0)
    so.add_argument("--delay", type=float, default=0)
    so.add_argument("--fill-after", type=float)
    sa = ses.add_parser("approve")
    sa.add_argument("session")
    sa.add_argument("approval")
    sc = ses.add_parser("cancel")
    sc.add_argument("session")
    sc.add_argument("order")
    sc.add_argument("--delay", type=float, default=0)
    st = ses.add_parser("take")
    st.add_argument("session")
    st.add_argument("--yes", action="store_true")
    st.add_argument("--reason", default="")
    sr = ses.add_parser("release")
    sr.add_argument("session")
    sr.add_argument("--to", required=True)
    sr.add_argument("--reason", default="")
    rt = sub.add_parser("runtime").add_subparsers(dest="sub", required=True)
    rt.add_parser("info")
    rt.add_parser("list")
    rt.add_parser("prune").add_argument("--yes", action="store_true")
    mk = sub.add_parser("market", help="synthetic market data, bars, indicators, backtest trades (read-only)")
    mks = mk.add_subparsers(dest="sub", required=True)
    mks.add_parser("catalog")
    ms = mks.add_parser("search", help="find symbols by symbol, description or instrument id, with the catalog's (D3)")
    ms.add_argument("query", nargs="?", default="")
    ms.add_argument("--kind", choices=["synthetic", "crypto", "equity", "future", "option", "other"])
    ms.add_argument("--limit", type=int, default=20)
    for name in ("bars", "indicators", "trades"):
        p = mks.add_parser(name)
        p.add_argument("symbol")
        p.add_argument("timeframe")
        if name == "indicators":
            p.add_argument("spec", help="e.g. ema:20,rsi:14,macd:12:26:9,bb:20:2")
        p.add_argument("--count", type=int, default=5000 if name == "trades" else 20)
        p.add_argument("--end", type=int, default=None, help="bar index to end before (default: latest)")
        p.add_argument("--json", action="store_true")
        p.add_argument("--purpose", choices=["personal", "commercial", "share", "publish"], default="personal",
                       help="what the data is for (A4): refused if the dataset's licence does not allow it")
        if name == "bars":
            p.add_argument("--ha", action="store_true", help="Heikin Ashi")
        if name == "trades":
            p.add_argument("--fast", type=int, default=10)
            p.add_argument("--slow", type=int, default=30)
    mt = mks.add_parser("ticks", help="F2: the trades of a window of time, one bounded batch (replay)")
    mt.add_argument("symbol")
    mt.add_argument("timeframe")
    mt.add_argument("--start", type=float, default=None, help="UTC seconds (default: the last bar's start)")
    mt.add_argument("--end", type=float, default=None, help="UTC seconds (default: one bar after the start)")
    mt.add_argument("--limit", type=int, default=50)
    mt.add_argument("--cursor", default=None, help="the previous batch's next")
    mt.add_argument("--json", action="store_true")
    mt.add_argument("--purpose", choices=["personal", "commercial", "share", "publish"], default="personal")
    ch = sub.add_parser("chart", help="read or change what a chart window shows (workspace)")
    chs = ch.add_subparsers(dest="sub", required=True)
    chs.add_parser("list")
    chs.add_parser("show").add_argument("chart_id", nargs="?", default="main")
    cs = chs.add_parser("set")
    cs.add_argument("chart_id", nargs="?", default="main")
    cs.add_argument("--symbol")
    cs.add_argument("--timeframe")
    cs.add_argument("--type", dest="chart_type")
    cs.add_argument("--indicators", help="comma-separated, e.g. ema:20,rsi:14 (replaces the list; '' clears it)")
    cs.add_argument("--styles", help='indicator styles as JSON, e.g. \'{"rmi:14:5": {"width": 2}}\' (replaces them)')
    cs.add_argument("--compare", help="comma-separated symbols to overlay in percent (replaces them; '' clears)")
    cs.add_argument("--timezone", help="time zone the chart shows: UTC, local or an IANA name, e.g. America/New_York")
    cs.add_argument("--link", help="sync group name for crosshair and time sync ('' unlinks)")
    cs.add_argument("--sync-crosshair", choices=["on", "off"], help="show synced charts' crosshair here")
    cs.add_argument("--sync-time", choices=["on", "off"], help="scroll and zoom with synced charts")
    cs.add_argument("--session-breaks", choices=["on", "off"], help="dashed line at each session open (intraday)")
    cs.add_argument("--session-shading", choices=["on", "off"], help="hatch and label extended hours (intraday)")
    cs.add_argument("--grid", choices=["single", "1x2", "2x1", "1x3", "3x1", "1+2", "2x2"],
                    help="charts in this chart's window (E3): rows x columns, 1+2 one large and two stacked")
    cs.add_argument("--cells", help="comma-separated chart ids for the grid's other cells, in order "
                                    "(chart-N or bN; missing ones are made from this chart; '' clears)")
    cs.add_argument("--rev", type=int, default=None, help="expected revision (default: read it first)")
    dr = sub.add_parser("drawing", help="chart drawings per symbol (workspace, D37)")
    drs = dr.add_subparsers(dest="sub", required=True)
    drs.add_parser("list").add_argument("symbol")
    dc = drs.add_parser("create", help="points as TIME:PRICE (unix seconds), e.g. 1795000000:101.5")
    dc.add_argument("symbol")
    dc.add_argument("kind", choices=["trend", "ray", "xline", "hline", "rect", "vline", "fib", "channel", "note", "position"])
    dc.add_argument("points", nargs="+")
    dc.add_argument("--color")
    dc.add_argument("--width", type=int)
    dc.add_argument("--text", help="a note's text (kind note)")
    for name in ("move", "style", "delete"):
        dm = drs.add_parser(name)
        dm.add_argument("drawing_id")
        dm.add_argument("--rev", type=int, default=None, help="expected revision (default: read it first)")
        if name == "move":
            dm.add_argument("points", nargs="+")
        if name == "style":
            dm.add_argument("--color")
            dm.add_argument("--width", type=int)
            dm.add_argument("--text", help="a note's text")
    da = sub.add_parser("data", help="datasets: provider, licence and what each allows (A4)")
    das = da.add_subparsers(dest="sub", required=True)
    das.add_parser("list")
    dk = das.add_parser("check", help="may this symbol's data be used for a purpose?")
    dk.add_argument("symbol")
    dk.add_argument("purpose", choices=["personal", "commercial", "share", "publish"])
    dp = das.add_parser("purge", help="delete datasets whose licence ended: shows the plan; --confirm PLAN_ID deletes")
    dp.add_argument("--confirm", metavar="PLAN_ID", help="the plan_id of the plan just shown (deletes its files)")
    tp = sub.add_parser("template", help="chart templates: named indicator sets with styles (workspace, E2)")
    tps = tp.add_subparsers(dest="sub", required=True)
    tps.add_parser("list")
    ts = tps.add_parser("save", help="create, or replace with --rev")
    ts.add_argument("name")
    ts.add_argument("--indicators", required=True, help="comma-separated, e.g. ema:20,rsi:14")
    ts.add_argument("--styles", default="{}", help="JSON, e.g. '{\"ema:20\": {\"width\": 2}}'")
    ts.add_argument("--rev", type=int, default=None, help="the template's revision, to replace it")
    td = tps.add_parser("delete")
    td.add_argument("name")
    td.add_argument("--rev", type=int, default=None, help="expected revision (default: read it first)")
    ta = tps.add_parser("apply", help="set a chart's indicators and styles from a template")
    ta.add_argument("name")
    ta.add_argument("chart_id", nargs="?", default="main")
    ta.add_argument("--rev", type=int, default=None, help="the chart's expected revision (default: read it first)")
    lp = sub.add_parser("layout", help="saved layouts: open windows and their charts' whole state (workspace, E2)")
    lps = lp.add_subparsers(dest="sub", required=True)
    lps.add_parser("list")
    lps.add_parser("windows", help="the window set the native shell reports as open now")
    lsh = lps.add_parser("show")
    lsh.add_argument("name")
    lsv = lps.add_parser("save", help="create, or replace with --rev; the charts' state as the workspace has it now")
    lsv.add_argument("name")
    lsv.add_argument("--windows", default=None,
                     help="comma-separated chart ids (e.g. main,chart-1), or JSON [{chart_id, x, y, w, h}]; "
                          "default: what the shell has open now")
    lsv.add_argument("--rev", type=int, default=None, help="the layout's revision, to replace it")
    lap = lps.add_parser("apply", help="charts take their saved state; the shell opens, closes and places windows")
    lap.add_argument("name")
    lrn = lps.add_parser("rename")
    lrn.add_argument("name")
    lrn.add_argument("new_name")
    lrn.add_argument("--rev", type=int, default=None, help="expected revision (default: read it first)")
    ldl = lps.add_parser("delete")
    ldl.add_argument("name")
    ldl.add_argument("--rev", type=int, default=None, help="expected revision (default: read it first)")
    mcp = sub.add_parser("mcp").add_subparsers(dest="sub", required=True)
    g = mcp.add_parser("grant")
    g.add_argument("--client", required=True)
    g.add_argument("--scopes", required=True)
    r = mcp.add_parser("rotate")
    r.add_argument("--client", required=True)
    r.add_argument("--grace", type=float, default=10)
    mcp.add_parser("revoke").add_argument("--client", required=True)
    mcp.add_parser("grants")
    a = ap.parse_args()
    hdr = {"X-Clipper-Client": "cli"}
    if a.as_mcp:
        hdr["X-Clipper-Grant"] = grant_file(a.as_mcp).read_text().strip()

    def call(method, path, body=None, timeout=30):
        return native_request(method, path, body, headers=hdr, timeout=timeout)

    try:
        if a.cmd == "hello":
            code, body = native_request("GET", "/v1/hello", check_version=False)
            body["client_protocol_version"] = PROTOCOL_VERSION
        elif a.cmd == "status":
            code, body = native_request("GET", "/v1/status")
        elif a.cmd == "jobs":
            code, body = native_request("GET", "/v1/jobs")
        elif a.cmd == "job":
            if a.backtest:
                spec = {k: v for k, v in (("symbol", a.symbol), ("timeframe", a.timeframe), ("bars", a.bars)) if v is not None}
                code, body = native_request("POST", "/v1/jobs", {"kind": "backtest", "spec": spec})
            else:
                code, body = native_request("POST", "/v1/jobs", {"seconds": a.seconds})
        elif a.cmd == "service" and a.sub == "start":
            return subprocess.run(["systemctl", "--user", "start", "clipper.service"]).returncode
        elif a.cmd == "service":
            if not a.yes:
                if not sys.stdin.isatty() or input("Stop the Clipper service? Running work is drained. [y/N] ") != "y":
                    out({"stop": "not confirmed"})
                    return 1
            code, body = call("POST", "/v1/service/drain", {}, timeout=300)
        elif a.cmd == "whoami":
            code, body = call("GET", "/v1/whoami")
        elif a.cmd == "sessions":
            code, body = native_request("GET", "/v1/sessions")
        elif a.cmd == "session":
            base = f"/v1/sessions/{getattr(a, 'session', '')}"
            if a.sub == "start":
                code, body = call("POST", "/v1/sessions", {"seconds": a.seconds, "fault": a.fault,
                                                           "launch": not a.no_launch})
            elif a.sub == "launch":
                code, body = call("POST", f"{base}/launch", {"fault": a.fault})
            elif a.sub == "end":
                code, body = call("POST", f"{base}/end", {}, timeout=60)
            elif a.sub == "stop":
                code, body = call("POST", f"{base}/stop", {}, timeout=60)
            elif a.sub == "halt":
                code, body = call("POST", f"{base}/halt", {"reason": a.reason})
            elif a.sub == "reenable":
                code, body = call("POST", f"{base}/reenable", {})
            elif a.sub == "control":
                code, body = call("GET", f"{base}/control")
            elif a.sub == "state":
                code, body = call("GET", f"{base}/worker-state")
            elif a.sub == "outbox":
                code, body = call("GET", f"{base}/outbox")
            elif a.sub == "published":
                code, body = call("GET", f"{base}/published?after={a.after}&limit={a.limit}")
            elif a.sub == "order":
                code, body = call("POST", f"{base}/orders", {"side": a.side, "qty": a.qty, "price": a.price,
                                                             "delay": a.delay, "fill_after": a.fill_after})
            elif a.sub == "approve":
                code, body = call("POST", f"{base}/approvals/{a.approval}/approve", {})
            elif a.sub == "cancel":
                code, body = call("POST", f"{base}/orders/{a.order}/cancel", {"delay": a.delay})
            elif a.sub == "take":
                if not a.yes and not (sys.stdin.isatty() and input(
                        "Take control of this session? The current controller is notified and pending approvals "
                        "are invalidated. [y/N] ") == "y"):
                    out({"take": "not confirmed"})
                    return 1
                code, body = call("POST", f"{base}/control/take", {"confirm": True, "reason": a.reason})
            else:
                code, body = call("POST", f"{base}/control/release", {"to_login": a.to, "reason": a.reason})
        elif a.cmd == "chart":
            if a.sub == "list":
                code, body = call("GET", "/v1/workspace/charts")
            elif a.sub == "show":
                code, body = call("GET", f"/v1/workspace/charts/{a.chart_id}")
            else:
                rev = a.rev
                if rev is None:
                    code, cur = call("GET", f"/v1/workspace/charts/{a.chart_id}")
                    if code != 200:
                        out({"http_status": code, "body": cur})
                        return 1
                    rev = cur["revision"]
                change = {"expected_revision": rev}
                for k in ("symbol", "timeframe", "chart_type", "timezone"):
                    if getattr(a, k) is not None:
                        change[k] = getattr(a, k)
                if a.indicators is not None:
                    change["indicators"] = [x for x in a.indicators.split(",") if x]
                if a.compare is not None:
                    change["compare"] = [x for x in a.compare.split(",") if x]
                sync = {k: v for k, v in (("link", a.link), ("crosshair", a.sync_crosshair),
                                              ("time", a.sync_time)) if v is not None}
                if sync:                                       # E1: only the settings given change
                    change["sync"] = {k: (v == "on" if k != "link" else v) for k, v in sync.items()}
                marks = {k: v == "on" for k, v in (("breaks", a.session_breaks), ("shading", a.session_shading))
                         if v is not None}
                if marks:                                      # D5: only the settings given change
                    change["sessions"] = marks
                grid = {k: v for k, v in (("arrangement", a.grid),
                                          ("cells", None if a.cells is None else [x for x in a.cells.split(",") if x]))
                        if v is not None}
                if grid:                                       # E3: only the keys given change
                    change["grid"] = grid
                if a.styles is not None:
                    try:
                        change["styles"] = json.loads(a.styles)
                    except ValueError as e:
                        out({"error": "bad_styles_json", "detail": str(e)})
                        return 2
                code, body = call("POST", f"/v1/workspace/charts/{a.chart_id}", change)
        elif a.cmd == "drawing":
            def pts(items):
                try:
                    return [{"t": int(t), "p": float(p)} for t, p in (x.split(":", 1) for x in items)]
                except ValueError:
                    raise SystemExit(f"points must be TIME:PRICE, got {items}")

            def style():
                st = {k: v for k, v in (("color", a.color), ("width", a.width), ("text", getattr(a, "text", None)))
                      if v is not None}
                return st or None
            if a.sub == "list":
                code, body = call("GET", f"/v1/workspace/drawings?symbol={a.symbol}")
            elif a.sub == "create":
                code, body = call("POST", "/v1/workspace/drawings",
                                  {"symbol": a.symbol, "kind": a.kind, "points": pts(a.points), "style": style()})
            else:
                rev = a.rev
                if rev is None:
                    code, cur = call("GET", f"/v1/workspace/drawings/{a.drawing_id}")
                    if code != 200:
                        out({"http_status": code, "body": cur, "hint": "pass --rev"})
                        return 1
                    rev = cur["revision"]
                change = {"expected_revision": rev}
                if a.sub == "move":
                    change["points"] = pts(a.points)
                elif a.sub == "style":
                    change["style"] = style() or {}
                else:
                    change["delete"] = True
                code, body = call("POST", f"/v1/workspace/drawings/{a.drawing_id}", change)
        elif a.cmd == "data":
            if a.sub == "list":
                code, body = call("GET", "/v1/datasets")
            elif a.sub == "check":
                code, body = call("GET", f"/v1/datasets/check?symbol={a.symbol}&purpose={a.purpose}")
            else:                                          # purge: no --confirm only shows the plan
                code, body = call("POST", "/v1/datasets/purge", {"confirm": a.confirm})
                if code == 200 and a.confirm is None and body.get("plan_id"):
                    print(f"clipper: dry run; to delete these files run: clipper data purge --confirm {body['plan_id']}",
                          file=sys.stderr)
        elif a.cmd == "template":
            def find(name):
                code, lst = call("GET", "/v1/workspace/templates")
                return code, next((t for t in lst.get("templates", []) if t["name"] == name), None) if code == 200 else lst
            if a.sub == "list":
                code, body = call("GET", "/v1/workspace/templates")
            elif a.sub == "save":
                try:
                    styles = json.loads(a.styles)
                except ValueError as e:
                    out({"error": "bad_styles_json", "detail": str(e)})
                    return 2
                code, body = call("POST", "/v1/workspace/templates",
                                  {"name": a.name, "indicators": [x for x in a.indicators.split(",") if x],
                                   "styles": styles, "expected_revision": a.rev})
            elif a.sub == "delete":
                rev = a.rev
                if rev is None:
                    code, t = find(a.name)
                    if code != 200 or t is None:
                        out({"error": "unknown_template", "name": a.name} if code == 200 else {"http_status": code, "body": t})
                        return 1
                    rev = t["revision"]
                code, body = call("POST", "/v1/workspace/templates", {"name": a.name, "delete": True, "expected_revision": rev})
            else:                                          # apply: one chart change, under the chart's revision
                code, t = find(a.name)
                if code != 200 or t is None:
                    out({"error": "unknown_template", "name": a.name} if code == 200 else {"http_status": code, "body": t})
                    return 1
                rev = a.rev
                if rev is None:
                    code, cur = call("GET", f"/v1/workspace/charts/{a.chart_id}")
                    if code != 200:
                        out({"http_status": code, "body": cur})
                        return 1
                    rev = cur["state"]["revision"] if "state" in cur else cur["revision"]
                code, body = call("POST", f"/v1/workspace/charts/{a.chart_id}",
                                  {"expected_revision": rev, "indicators": t["indicators"], "styles": t["styles"]})
        elif a.cmd == "layout":
            from urllib.parse import quote
            if a.sub == "list":
                code, body = call("GET", "/v1/workspace/layouts")
            elif a.sub == "windows":
                code, body = call("GET", "/v1/workspace/windows")
            elif a.sub == "show":
                code, body = call("GET", f"/v1/workspace/layouts?name={quote(a.name)}")
            elif a.sub == "save":
                wins = None
                if a.windows is not None:
                    if a.windows.lstrip().startswith("["):
                        try:
                            wins = json.loads(a.windows)
                        except ValueError as e:
                            out({"error": "bad_windows_json", "detail": str(e)})
                            return 2
                    else:
                        wins = [x.strip() for x in a.windows.split(",") if x.strip()]
                code, body = call("POST", "/v1/workspace/layouts", {"name": a.name, "action": "save", "windows": wins,
                                                                     "expected_revision": a.rev})
            elif a.sub == "apply":
                code, body = call("POST", "/v1/workspace/layouts", {"name": a.name, "action": "apply"})
            else:                                          # rename, delete: under the layout's revision
                rev = a.rev
                if rev is None:
                    code, cur = call("GET", f"/v1/workspace/layouts?name={quote(a.name)}")
                    if code != 200:
                        out({"http_status": code, "body": cur})
                        return 1
                    rev = cur["revision"]
                req = {"name": a.name, "action": a.sub, "expected_revision": rev}
                if a.sub == "rename":
                    req["new_name"] = a.new_name
                code, body = call("POST", "/v1/workspace/layouts", req)
        elif a.cmd == "market":
            if a.sub == "catalog":
                code, body = call("GET", "/v1/market/catalog")
            elif a.sub == "search":
                from urllib.parse import urlencode
                qs = urlencode({k: v for k, v in (("q", a.query), ("kind", a.kind), ("limit", a.limit)) if v is not None})
                code, body = call("GET", f"/v1/symbols/search?{qs}")
            elif a.sub == "ticks":
                code, body = call("GET", market.path("replay/ticks", symbol=a.symbol, timeframe=a.timeframe, start=a.start,
                                                     end=a.end, limit=a.limit, cursor=a.cursor, purpose=a.purpose))
                if code == 200:
                    v = market.tick_rows(body)
                    if a.json:
                        out(v)
                    else:
                        print(" ".join(f"{k}={x}" for k, x in v.items() if k != "trades" and x is not None))
                        print(market.table(v["trades"]))
                    return 0
            else:
                q = dict(symbol=a.symbol, timeframe=a.timeframe, count=a.count, end=a.end, purpose=a.purpose)
                if a.sub == "bars":
                    code, body = call("GET", market.path("bars", **q, transform="heikin_ashi" if a.ha else ""))
                    view, key = market.bar_rows, "bars"
                elif a.sub == "indicators":
                    code, body = call("GET", market.path("indicators", **q, spec=a.spec))
                    view, key = market.indicator_rows, "rows"
                else:
                    code, body = call("GET", market.path("trades", **q, fast=a.fast, slow=a.slow))
                    view, key = market.trade_rows, "trades"
                if code == 200:
                    v = view(body)
                    if a.json:
                        out(v)
                    else:
                        head = {k: x for k, x in v.items() if k != key}
                        if "indicators" in head:
                            head["indicators"] = ",".join(i["id"] for i in head["indicators"])
                        print(" ".join(f"{k}={x}" for k, x in head.items() if x is not None))
                        print(market.table(v[key]))
                    return 0
        elif a.cmd == "runtime":
            if a.sub == "info":
                out(runtime_info())
                return 0
            if a.sub == "list":
                out([{"runtime": v, "active": v == paths.read_active(), "in_use_by": paths.prefix_users(v)}
                     for v in paths.installed_runtimes()])
                return 0
            return prune(a.yes)
        else:  # mcp grants
            if a.sub == "grant":
                code, body = native_request("POST", "/v1/grants",
                                            {"client": a.client, "scopes": [s for s in a.scopes.split(",") if s]})
                if code == 200:
                    body["token_file"] = write_token(a.client, body.pop("token"))
            elif a.sub == "rotate":
                code, body = native_request("POST", f"/v1/grants/{a.client}/rotate", {"grace_seconds": a.grace})
                if code == 200:
                    body["token_file"] = write_token(a.client, body.pop("token"))
            elif a.sub == "revoke":
                code, body = native_request("DELETE", f"/v1/grants/{a.client}")
                if code == 200:
                    grant_file(a.client).unlink(missing_ok=True)
            else:
                code, body = native_request("GET", "/v1/grants")
    except NativeError as e:
        out({"error": e.code, "detail": e.detail})
        return 3
    out({"http_status": code, "body": body})
    return 0 if code < 400 else 1


if __name__ == "__main__":
    sys.exit(main())
