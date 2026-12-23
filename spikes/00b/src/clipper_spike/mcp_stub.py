"""`clipper-mcp`: MCP server over stdio (official SDK, `mcp` 2.3) for the proof 0B spike.

  clipper-mcp --grant-file ~/.config/clipper/grants/<client>.token     (host configuration names only this)
  clipper-mcp --runtime-info

The adapter reaches the service only over the Unix socket, presenting its grant token in a header. It keeps
one event stream open (the "connection" whose behaviour under rotation and revocation check 6.8 tests):
* on rotation the old token keeps working for the grace period; when the stream closes the adapter re-reads
  the grant file and reconnects with the new token, and the principal stays the same;
* on revocation the stream closes and stays closed; tools return `grant_invalid`.
Stream state is written to <state>/mcp-<client>.json for the harness. Logs go to stderr (§8).
The halt_session tool accepts canonical session IDs. Requests require a nonempty grant file, and the service
enforces paper:halt.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time

from . import market, paths
from .peer import NativeConnection, NativeError, native_request


class GrantSession:
    def __init__(self, grant_file: str):
        self.grant_file = grant_file
        self.client = os.path.basename(grant_file).removesuffix(".token")
        self.status = {"client": self.client, "principal": None, "stream": "not_started", "reconnects": 0,
                       "ticks": 0, "closed_reason": None, "events": []}
        self._lock = threading.Lock()

    def token(self) -> str | None:
        try:
            with open(self.grant_file) as f:
                return f.read().strip() or None
        except (OSError, UnicodeError):
            return None

    def _save(self, event: str, **kw) -> None:
        with self._lock:
            self.status["events"].append({"t": time.time(), "event": event, **kw})
            self.status["events"] = self.status["events"][-50:]
            f = paths.state_dir() / f"mcp-{self.client}.json"
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.status))
            os.replace(tmp, f)
        print(f"clipper-mcp[{self.client}]: {event} {kw}", file=sys.stderr, flush=True)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        token = self.token()
        if not token:
            return 401, {"error": "grant_invalid"}
        return native_request(method, path, body, headers={"X-Clipper-Grant": token})

    def stream_forever(self) -> None:
        while True:
            token = self.token()
            if not token:
                self.status["stream"] = "closed"
                self._save("stream_stopped", reason="no_grant_file")
                return
            try:
                c = NativeConnection(timeout=None)
                c.request("GET", "/v1/mcp/stream", headers={"X-Clipper-Grant": token})
                r = c.getresponse()
            except NativeError as e:
                self._save("stream_error", error=e.code)
                time.sleep(1)
                continue
            if r.status != 200:
                self.status["stream"] = "closed"
                self.status["closed_reason"] = "grant_invalid"
                self._save("stream_refused", http_status=r.status)
                return
            self.status["stream"] = "open"
            self._save("stream_opened")
            last = None
            for line in r:
                ev = json.loads(line)
                last = ev
                if ev.get("event") == "tick":
                    self.status["ticks"] += 1
                    self.status["principal"] = ev["principal"]
                    if self.status["ticks"] % 8 == 0:
                        self._save("ticks", n=self.status["ticks"])
            c.close()
            self.status["stream"] = "closed"
            self.status["closed_reason"] = (last or {}).get("reason", "eof")
            self._save("stream_closed", reason=self.status["closed_reason"])
            # rotation: a new token may be in the grant file; reconnect once with it
            new = self.token()
            if new and new != token:
                self.status["reconnects"] += 1
                self._save("reconnecting_with_rotated_token")
                continue
            return


def main() -> int:
    if "--runtime-info" in sys.argv:
        from .cli import out, runtime_info
        out(runtime_info())
        return 0
    if "--grant-file" not in sys.argv:
        print("usage: clipper-mcp --grant-file PATH | --runtime-info", file=sys.stderr)
        return 2
    grant_file = os.path.expanduser(sys.argv[sys.argv.index("--grant-file") + 1])
    session = GrantSession(grant_file)
    try:
        code, who = session.call("GET", "/v1/mcp/whoami")
    except NativeError as e:
        print(f"clipper-mcp: refused: {e.code}: {e.detail}", file=sys.stderr)
        return 3
    if code != 200:
        print(f"clipper-mcp: grant rejected ({code}): {who}", file=sys.stderr)
        return 1
    session.status["principal"] = who["principal"]
    threading.Thread(target=session.stream_forever, daemon=True).start()

    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="clipper", version="0b-spike")

    @server.tool()
    def whoami() -> dict:
        """The principal this adapter acts as (derived on the server from the grant)."""
        code, body = session.call("GET", "/v1/mcp/whoami")
        return body if code == 200 else {"error": "grant_invalid", "http_status": code}

    @server.tool()
    def stream_state() -> dict:
        """State of this adapter's event stream to the Clipper service."""
        return {k: v for k, v in session.status.items() if k != "events"}

    @server.tool()
    def halt_session(session_id: str, reason: str = "") -> dict:
        """Suspend a paper session's strategy and new submits while leaving working orders live."""
        if not isinstance(session_id, str) or re.fullmatch(r"[0-9a-f]{12}", session_id) is None:
            return {"error": "invalid_session_id"}
        target = f"/v1/sessions/{session_id}/halt"
        code, body = session.call("POST", target, {"reason": reason})
        return body if code == 200 else {**body, "http_status": code}

    # ---- 0C/0D prototype: read-only market data. Same service code as the chart, so the numbers match it.
    # Needs the market:read scope on the grant. Fixtures are synthetic (D25); real symbols are development data (D39).
    # A4: every data tool takes the purpose the data is for; the service refuses (451, with the reasons) when the
    # dataset's licence does not allow it, and refuses everything once a licence has ended.
    def market_call(kind: str, view, **params) -> dict:
        code, body = session.call("GET", market.path(kind, **params))
        return view(body) if code == 200 else {**body, "http_status": code}

    @server.tool()
    def market_catalog() -> dict:
        """List the symbols, timeframes and indicator kinds available (synthetic data only)."""
        code, body = session.call("GET", "/v1/market/catalog")
        return body if code == 200 else {**body, "http_status": code}

    @server.tool()
    def get_bars(symbol: str, timeframe: str, count: int = 50, end_index: int | None = None,
                 heikin_ashi: bool = False, purpose: str = "personal") -> dict:
        """OHLCV bars for a symbol and timeframe (1m, 5m, 15m, 1h, 1d), newest last; at most 2000.
        end_index: bar index to end before (default: the latest bar). heikin_ashi: return Heikin Ashi candles.
        purpose: see check_data_use; "personal" unless the data will leave the machine."""
        return market_call("bars", market.bar_rows, symbol=symbol, timeframe=timeframe, count=count, end=end_index,
                           transform="heikin_ashi" if heikin_ashi else "", purpose=purpose)

    @server.tool()
    def get_indicators(symbol: str, timeframe: str, spec: str, count: int = 50, end_index: int | None = None,
                       purpose: str = "personal") -> dict:
        """Indicator values computed by the Clipper service, exactly as the chart draws them; newest last.
        spec: comma-separated kind[:params], e.g. "ema:20,sma:200,bb:20:2,rsi:14,macd:12:26:9,atr:14", and D37's
        "rmi:14:5,vwap,vdelta,cvd,vdelta_est,cvd_est", and "wma:20,stoch:14:1:3,vma:20" (stoch lines k and d;
        vma is the volume's moving average). vwap and cvd reset at the session start (the UTC day here).
        vdelta and cvd come from trades: on real symbols (e.g. BTCUSDT, development data) the exchange's
        aggressor flag, on fixtures a synthetic tape classified with Lee-Ready (see each series' "source");
        vdelta_est and cvd_est are estimates from bars ("estimate" field).
        Values are null during an indicator's warm-up. At most 2000 rows.
        purpose: see check_data_use; "personal" unless the data will leave the machine."""
        return market_call("indicators", market.indicator_rows, symbol=symbol, timeframe=timeframe, spec=spec,
                           count=count, end=end_index, purpose=purpose)

    @server.tool()
    def get_backtest_trades(symbol: str, timeframe: str, bars: int = 5000, fast: int = 10, slow: int = 30,
                            purpose: str = "personal") -> dict:
        """Trades and summary of a long-only SMA(fast)/SMA(slow) crossover backtest over the last `bars` bars,
        the same trades the chart marks. Synthetic prototype strategy, not a real backtest engine run."""
        return market_call("trades", market.trade_rows, symbol=symbol, timeframe=timeframe, count=bars,
                           fast=fast, slow=slow, purpose=purpose)

    @server.tool()
    def get_replay_ticks(symbol: str, timeframe: str, start: float | None = None, end: float | None = None,
                         cursor: str | None = None, limit: int = 1000, purpose: str = "personal") -> dict:
        """Draft F2: the trades with start <= time < end (UTC seconds; default: the last bar), as the chart's
        replay mode plays them, in time order, at most `limit` (<= 20000) per call; pass `next` back as `cursor`
        for the rest of the window. Each trade: price, size, aggressor side (real symbols: the exchange flag;
        fixtures: a synthetic tape classified with Lee-Ready) and the bar it falls in. next_tick_t: where trading
        resumes after an exhausted window (a closed market). purpose: see check_data_use."""
        return market_call("replay/ticks", market.tick_rows, symbol=symbol, timeframe=timeframe, start=start, end=end,
                           cursor=cursor, limit=limit, purpose=purpose)

    # ---- 0D prototype: chart workspace. Needs workspace:read to read and workspace:write to change a chart.
    # Every change carries the revision the agent last saw; a stale one returns conflict with the current state.
    def ws_call(method: str, path: str, body: dict | None = None) -> dict:
        code, b = session.call(method, path, body)
        return b if code == 200 else {**b, "http_status": code}

    @server.tool()
    def list_charts() -> dict:
        """The chart windows' state of record: symbol, timeframe, chart type, indicators and revision.
        presentation is "delivered" when a window is showing the chart now, "pending" when none is."""
        return ws_call("GET", "/v1/workspace/charts")

    @server.tool()
    def get_chart_state(chart_id: str = "main") -> dict:
        """One chart's state and revision. Read this before changing a chart: changes need the revision."""
        return ws_call("GET", f"/v1/workspace/charts/{chart_id}")

    def change(chart_id: str, expected_revision: int, **fields) -> dict:
        return ws_call("POST", f"/v1/workspace/charts/{chart_id}", {"expected_revision": expected_revision, **fields})

    @server.tool()
    def set_chart_symbol(symbol: str, expected_revision: int, chart_id: str = "main") -> dict:
        """Change a chart's symbol (see market_catalog). Open windows follow the change."""
        return change(chart_id, expected_revision, symbol=symbol)

    @server.tool()
    def set_chart_timeframe(timeframe: str, expected_revision: int, chart_id: str = "main") -> dict:
        """Change a chart's timeframe: 1m, 5m, 15m, 1h or 1d. Open windows follow the change."""
        return change(chart_id, expected_revision, timeframe=timeframe)

    @server.tool()
    def set_chart_indicators(indicators: list[str], expected_revision: int, chart_id: str = "main") -> dict:
        """Replace a chart's indicators, e.g. ["ema:20", "bb:20:2", "rsi:14", "macd:12:26:9"]; [] clears them.
        Values are computed by the service; get_indicators returns the same numbers the chart draws."""
        return change(chart_id, expected_revision, indicators=indicators)

    @server.tool()
    def set_chart_styles(styles: dict, expected_revision: int, chart_id: str = "main") -> dict:
        """Replace a chart's indicator styles: {indicator id: {"colors": ["#rrggbb", ...] one per line,
        "width": 1|1.5|2|3|4, "hidden": true|false}}, e.g. {"rmi:14:5": {"colors": ["#00ff00"], "width": 2}};
        {} resets every indicator to its default look. Hidden indicators stay on the chart's list."""
        return change(chart_id, expected_revision, styles=styles)

    @server.tool()
    def set_chart_compare(symbols: list[str], expected_revision: int, chart_id: str = "main") -> dict:
        """Overlay up to three other symbols on a chart as lines in percent from the first visible bar (see
        market_catalog); [] removes them. Windows on the chart follow."""
        return change(chart_id, expected_revision, compare=symbols)

    @server.tool()
    def set_chart_timezone(timezone: str, expected_revision: int, chart_id: str = "main") -> dict:
        """The time zone a chart shows its times in: "UTC", "local" (the viewer's own zone) or an IANA name such as
        "America/New_York", "Europe/London", "Asia/Tokyo". Display only: bar, drawing and trade times you read or
        send stay unix seconds (UTC). Windows on the chart follow."""
        return change(chart_id, expected_revision, timezone=timezone)

    @server.tool()
    def set_chart_sync(expected_revision: int, chart_id: str = "main", link: str | None = None,
                       crosshair: bool | None = None, time: bool | None = None) -> dict:
        """How a chart follows other open charts. link: a sync group name (letters, digits, _ or -, up to 16), or ""
        to unlink; crosshair: show the crosshair where a synced chart's pointer is; time: scroll and zoom with
        synced charts. Unlinked charts share the crosshair with charts on the same symbol and the time range with
        other unlinked charts that have time on; linked charts sync only within their group, on any symbol.
        Arguments left out are kept."""
        sync = {k: v for k, v in (("link", link), ("crosshair", crosshair), ("time", time)) if v is not None}
        return change(chart_id, expected_revision, sync=sync)

    @server.tool()
    def set_chart_sessions(expected_revision: int, chart_id: str = "main", breaks: bool | None = None,
                           shading: bool | None = None) -> dict:
        """Session marks on an intraday chart: breaks (a dashed line where each trading session opens) and shading
        (extended hours, pre-market and after hours, hatched and labelled). Shading shows only for symbols with a
        regular session inside a longer one (US-style equities such as SYNU); continuous symbols (24/7, crypto)
        have none. Nothing shows on daily and longer timeframes. The session times are in get_bars'
        "sessions" field (UTC seconds). Arguments left out are kept."""
        sessions = {k: v for k, v in (("breaks", breaks), ("shading", shading)) if v is not None}
        return change(chart_id, expected_revision, sessions=sessions)

    @server.tool()
    def set_chart_grid(expected_revision: int, chart_id: str = "main", arrangement: str | None = None,
                       cells: list[str] | None = None) -> dict:
        """Show several charts in one window (E3). chart_id is the window's own chart (main, or chart-N for a
        detached window); it is always cell 1. arrangement (rows x columns): single, 1x2, 2x1, 1x3, 3x1, 1+2 (one
        large on the left, two stacked) or 2x2. cells: the chart ids of the other cells in order (chart-N or bN, up
        to 3); left out, the chart's cells are kept and any missing are made as copies of this chart (the reply's
        grid.cells names them). Each cell is an ordinary chart: change it with set_chart_* by its id; link cells
        with set_chart_sync for crosshair and time sync. Arguments left out are kept."""
        grid = {k: v for k, v in (("arrangement", arrangement), ("cells", cells)) if v is not None}
        return change(chart_id, expected_revision, grid=grid)

    @server.tool()
    def search_symbols(query: str = "", kind: str | None = None, limit: int = 20) -> dict:
        """Find symbols by symbol, description or instrument id (case ignored): exact symbol first, then prefix, then
        contains, then description. kind: synthetic, crypto, equity, future, option or other. Each result says whether
        it is real market data, its provider and licence, its sources (fixtures, derived bars, the Nautilus catalog),
        the bars per timeframe, and chartable (false: in the catalog, but the service has no bars for it yet)."""
        from urllib.parse import urlencode
        qs = urlencode({k: v for k, v in (("q", query), ("kind", kind), ("limit", limit)) if v is not None})
        return ws_call("GET", f"/v1/symbols/search?{qs}")

    @server.tool()
    def list_datasets() -> dict:
        """The datasets the service charts: provider, licence, plan, retrieval date, licence end, purge-by date,
        symbols; the purge plan for ended licences and the purges done. Purging itself is the human's (CLI)."""
        return ws_call("GET", "/v1/datasets")

    @server.tool()
    def check_data_use(symbol: str, purpose: str) -> dict:
        """Whether a symbol's data may be used for a purpose: personal, commercial, share (privately) or publish.
        Says why, and the conditions a permitted use must carry (e.g. attribution). Check before data leaves
        the machine in a report, export or message."""
        return ws_call("GET", f"/v1/datasets/check?symbol={symbol}&purpose={purpose}")

    @server.tool()
    def list_chart_templates() -> dict:
        """Saved chart templates: named indicator sets with their styles, each with a revision."""
        return ws_call("GET", "/v1/workspace/templates")

    @server.tool()
    def save_chart_template(name: str, indicators: list[str], styles: dict | None = None,
                            expected_revision: int | None = None) -> dict:
        """Save a template. Omit expected_revision to create one (refused if the name exists); pass the template's
        revision to replace it. styles as in set_chart_styles, only for the template's own indicators."""
        return ws_call("POST", "/v1/workspace/templates", {"name": name, "indicators": indicators,
                                                            "styles": styles or {}, "expected_revision": expected_revision})

    @server.tool()
    def delete_chart_template(name: str, expected_revision: int) -> dict:
        """Delete a template (its current revision from list_chart_templates)."""
        return ws_call("POST", "/v1/workspace/templates", {"name": name, "delete": True,
                                                            "expected_revision": expected_revision})

    @server.tool()
    def apply_chart_template(name: str, expected_revision: int, chart_id: str = "main") -> dict:
        """Replace a chart's indicators and styles with a template's, as one chart change (the chart's revision)."""
        lst = ws_call("GET", "/v1/workspace/templates")
        t = next((x for x in lst.get("templates", []) if x["name"] == name), None)
        if t is None:
            return {"error": "unknown_template", "name": name}
        return change(chart_id, expected_revision, indicators=t["indicators"], styles=t["styles"])

    # ---- draft issue E2: saved layouts (the open windows and each window's whole chart state)
    @server.tool()
    def list_layouts() -> dict:
        """Saved layouts: name, revision and each window's chart (chart_id, symbol, timeframe). Also the window set
        the native shell reports as open now (open_windows), which save_layout uses when windows is omitted."""
        lst = ws_call("GET", "/v1/workspace/layouts")
        return {**lst, "open_windows": ws_call("GET", "/v1/workspace/windows")}

    @server.tool()
    def get_layout(name: str) -> dict:
        """One layout in full: each window's chart_id, position and size (x, y, w, h, physical pixels, when known)
        and the chart state it restores (symbol, timeframe, chart type, indicators, styles, compare, timezone,
        sync, sessions)."""
        from urllib.parse import quote
        return ws_call("GET", f"/v1/workspace/layouts?name={quote(name)}")

    @server.tool()
    def save_layout(name: str, windows: list | None = None, expected_revision: int | None = None) -> dict:
        """Save the windows and their charts' current state under a name. windows: chart ids ("main",
        "chart-N") or {chart_id, x, y, w, h}; omit it to save what the shell has open now. Omit expected_revision
        to create (refused if the name exists); pass the layout's revision to replace it."""
        return ws_call("POST", "/v1/workspace/layouts", {"name": name, "action": "save", "windows": windows,
                                                          "expected_revision": expected_revision})

    @server.tool()
    def apply_layout(name: str) -> dict:
        """Restore a layout: every chart in it takes its saved state (one revisioned change per chart that
        differs; open windows follow), and the native shell opens, closes and places detached windows to match."""
        return ws_call("POST", "/v1/workspace/layouts", {"name": name, "action": "apply"})

    # ---- D37 prototype: drawings belong to a symbol and show in every window on it, on any timeframe.
    @server.tool()
    def list_drawings(symbol: str) -> dict:
        """The drawings on a symbol (trend, ray, xline, hline, rect, vline, fib, channel), each with points [{t: unix seconds, p: price}],
        style and revision. Read this before changing a drawing: changes need its revision."""
        return ws_call("GET", f"/v1/workspace/drawings?symbol={symbol}")

    @server.tool()
    def create_drawing(symbol: str, kind: str, points: list[dict], color: str = "#2962ff", width: int = 2,
                       text: str | None = None) -> dict:
        """Draw on a symbol's charts. kind: trend (2 points), ray (2 points, extends past the second), xline (2 points, extends both ways), vline (1 point: its time), fib (2 points: retracement levels from the second back to the first), channel (3 points: a line through the first two and a parallel through the third), note (1 point and text, 1..200 characters), position (3 points: entry, target, stop; long when the target is above the entry; the target's time ends the box), hline
        (1 point; only its price matters) or rect (2 opposite corners). points: [{"t": unix seconds, "p": price}].
        color #rrggbb, width 1..6. Open windows on the symbol show it at once."""
        style = {"color": color, "width": width, **({"text": text} if text is not None else {})}
        return ws_call("POST", "/v1/workspace/drawings", {"symbol": symbol, "kind": kind, "points": points, "style": style})

    @server.tool()
    def change_drawing(drawing_id: str, expected_revision: int, points: list[dict] | None = None,
                       color: str | None = None, width: int | None = None, text: str | None = None,
                       delete: bool = False) -> dict:
        """Move, restyle, re-word (a note) or delete a drawing. A stale expected_revision returns conflict with the
        current drawing."""
        style = {k: v for k, v in (("color", color), ("width", width), ("text", text)) if v is not None} or None
        return ws_call("POST", f"/v1/workspace/drawings/{drawing_id}",
                       {"expected_revision": expected_revision, "points": points, "style": style, "delete": delete})

    @server.tool()
    def set_chart_type(chart_type: str, expected_revision: int, chart_id: str = "main") -> dict:
        """Change how prices are drawn: candles, hollow, ha (Heikin Ashi), bars, line or area."""
        return change(chart_id, expected_revision, chart_type=chart_type)

    server.run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
