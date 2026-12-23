// Proof 0C chart workspace (ADR-009, overview §10). Synthetic bars from the service (D25), rendered with
// Lightweight Charts 5.3. The main window and every detached chart window run this page; each window gets its
// own webview bearer from the shell (`chart_bootstrap`, a per-window attach key) and renews it on 401.
// Measurements (first chart, pan/zoom FPS) go to the shell through `chart_report`. No secrets are reported.
// Prototype features (throwaway, informs Epic 07): chart types, service-computed indicators in panes, scale modes,
// range presets, go-to date, crosshair legend, trade markers, keyboard timeframe entry, screenshot.
"use strict";
const LWC = window.LightweightCharts;
const inv = (cmd, args) => GRID.tauri().invoke(cmd, args || {});   // E3: a grid cell uses its window's (grid.js)
const q = new URLSearchParams(location.search);
const chartId = q.get("chart");            // null in the main window
const $ = (id) => document.getElementById(id);
const status = (s) => { $("status").textContent = s; };
const frame = () => new Promise((r) => requestAnimationFrame(r));
const UP = "#26a69a", DOWN = "#ef5350";
const esc = (x) => String(x).replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);

let sess = null;
let renewSession = false;                   // set by a harness reconnect: the next call gets a fresh bearer
async function session(force) {
  // E3: one bearer per window, shared by its grid cells (a new bootstrap replaces the window's bearer)
  if (!sess || force || renewSession) { renewSession = false; sess = await GRID.bootstrap(!!sess, sess && sess.bearer); }
  return sess;
}
async function api(path, body, okStatuses, signal) {
  for (let attempt = 0; attempt < 2; attempt++) {
    const s = await session(attempt > 0);
    const init = { headers: { Authorization: "Bearer " + s.bearer }, signal };
    if (body !== undefined) {
      init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json";
    }
    const x = await fetch(`http://127.0.0.1:${s.port}${path}`, init);
    if (x.status === 401 && attempt === 0) continue;   // bearer expired or rotated: ask the shell for a new one
    if (x.status === 451) {                            // A4: the dataset's licence refuses this use (e.g. it ended)
      const r = await x.json().catch(() => ({}));
      throw new Error(`${r.symbol || path}: licence refused: ${(r.reasons || []).join("; ")}`);
    }
    if (x.status !== 200 && !(okStatuses || []).includes(x.status)) throw new Error(`${path}: HTTP ${x.status}`);
    const j = await x.json();
    return okStatuses ? { status: x.status, body: j } : j;
  }
}
const report = (payload) => inv("chart_report", { payload: { chart: GRID.cell || chartId, at: Date.now(), ...payload } })
  .catch((e) => console.warn("chart_report failed", e));

// ---------------------------------------------------------------- state
const st = {
  symbol: q.get("symbol") || "SYNA", timeframe: q.get("timeframe") || "1m", count: +(q.get("count") || 5000),
  ctype: q.get("ctype") || "candles", trades: q.get("trades") === "1",
  inds: new Set(q.has("inds") ? q.get("inds").split(",").filter(Boolean) : ["ema:20", "rsi:14"]),
  styles: {},             // B4: indicator id -> {colors, width, hidden}, from the service's chart state
  compare: [],            // D4: symbols overlaid in percent, from the service's chart state
  sync: { link: null, crosshair: true, time: false },   // E1: from the service's chart state
};   // query params let a view be reopened or shared, e.g. ?ctype=ha&inds=bb:20:2,macd:12:26:9&trades=1
let bars = null;          // last /v1/bars response
let indData = null;       // last /v1/indicators response
let tradeData = null;     // last /v1/trades response
let loadedBars = 0;
let replayEnd = null;     // F2 (replay.js): while replaying, the forming bar's index; bars and indicators end before it

// ---------------------------------------------------------------- time zones (draft issue D6)
// Lightweight Charts formats every time as UTC and puts day and month ticks at UTC midnight, so a chart in another
// zone is shown by handing the library "view times": each UTC bar time plus its zone's offset at that instant (from
// Intl, per bar, so DST is right on both sides of a change). Everything the page keeps, saves or sends stays UTC
// (bars.t, drawings, crosshair and time sync, the trade list, MCP-visible state); only what goes into the library
// is converted (V, viewOf) and only what comes out of it is converted back (U). Drawings and time sync work in
// bar indices, so they need no conversion at all. View times must rise strictly: in the hour repeated when DST
// ends, a bar whose local time is not after the previous bar's is put one second after it (so the second pass of
// that hour shows as the last minute before it, on sub-hour timeframes; a known limit).
const TZ = (() => {
  const ZONES = ["UTC", "local", "America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London",
                 "Europe/Berlin", "Asia/Tokyo", "Asia/Hong_Kong", "Asia/Kolkata", "Australia/Sydney"];
  const localZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch (e) { return "UTC"; } };
  const resolve = (z) => (z === "local" ? localZone() : z || "UTC");
  const isUtc = (z) => ["UTC", "Etc/UTC", "Etc/GMT", "GMT"].includes(resolve(z));
  const fmts = new Map(), caches = new Map();
  const formatter = (zone, extra) => {
    const k = zone + (extra ? "|n" : "");
    let f = fmts.get(k);
    if (!f) { f = new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric",
              day: "numeric", hour: "numeric", minute: "numeric", second: "numeric", ...(extra || {}) }); fmts.set(k, f); }
    return f;
  };
  // Seconds east of UTC at unix second t. Offsets are cached per 15 minutes: tz database transitions fall on
  // quarter hours (UTC), so one lookup holds for its whole quarter.
  function offsetAt(zone, t) {
    zone = resolve(zone);
    if (isUtc(zone)) return 0;
    let c = caches.get(zone); if (!c) { c = new Map(); caches.set(zone, c); }
    const k = Math.floor(t / 900);
    let o = c.get(k);
    if (o === undefined) {
      const at = k * 900, p = {};
      for (const x of formatter(zone).formatToParts(new Date(at * 1000))) p[x.type] = x.value;
      o = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, +p.second) / 1000 - at;
      if (c.size > 500000) c.clear();
      c.set(k, o);
    }
    return o;
  }
  function viewTimes(zone, ts) {                   // strictly rising view times for sorted UTC times
    if (isUtc(zone)) return ts;
    const out = new Array(ts.length);
    let prev = -Infinity;
    for (let i = 0; i < ts.length; i++) { let v = ts[i] + offsetAt(zone, ts[i]); if (v <= prev) v = prev + 1; out[i] = prev = v; }
    return out;
  }
  // A wall-clock time (as seconds, read as UTC) back to UTC; in the repeated hour the first pass wins, in the
  // skipped hour the time after the change.
  function fromWall(zone, v) {
    const before = offsetAt(zone, v - 86400), after = offsetAt(zone, v + 86400);
    const hits = [...new Set([before, after])].map((o) => v - o).filter((u) => u + offsetAt(zone, u) === v);
    return hits.length ? Math.min(...hits) : v - before;
  }
  const wall = (zone, t) => new Date((t + offsetAt(zone, t)) * 1000).toISOString().slice(0, 16).replace("T", " ");
  function abbr(zone, t) {                         // "EST", "GMT+9", "UTC"
    if (isUtc(zone)) return "UTC";
    const p = formatter(resolve(zone), { timeZoneName: "short" }).formatToParts(new Date(t * 1000)).find((x) => x.type === "timeZoneName");
    return p ? p.value : resolve(zone);
  }
  const city = (z) => z.split("/").pop().replace(/_/g, " ");          // short, to keep the toolbar narrow
  const label = (zone) => (zone === "local" ? `Local (${city(localZone())})` : zone === "UTC" ? "UTC" : city(zone));
  return Object.freeze({ ZONES, localZone, resolve, isUtc, offsetAt, viewTimes, fromWall, wall, abbr, label });
})();
let tzName = "UTC";       // the chart's zone, from its workspace state
// Daily bars are dated by their day, as on other charting platforms: they are not shifted (in New York a UTC-midnight
// bar would otherwise show as the evening before). Times on them (trades, drawings list) are still shown in the zone.
const viewZone = () => ((TF_SECONDS[st.timeframe] || 0) >= 86400 ? "UTC" : tzName);
let vt = [];              // bars.t as view times (the same array when the zone is UTC)
const V = (t) => { const j = bars ? bisect(bars.t, t) : -1; return j >= 0 ? vt[j] : t + TZ.offsetAt(viewZone(), t); };   // UTC -> view
const U = (v) => { const j = bisect(vt, v); return j >= 0 ? bars.t[j] : TZ.fromWall(viewZone(), v); };                       // view -> UTC
const viewOf = (ts) => (bars && (ts === bars.t || (ts.length === bars.t.length && ts[0] === bars.t[0] && ts[ts.length - 1] === bars.t[bars.t.length - 1]))
  ? vt : TZ.isUtc(viewZone()) ? ts : ts.map(V));
const wallTime = (t) => TZ.wall(tzName, t);          // the trade list, the drawings list, read-outs

// ---------------------------------------------------------------- chart
const chart = LWC.createChart($("chart"), {
  autoSize: true,
  layout: { background: { type: "solid", color: "#0f1117" }, textColor: "#d1d4dc", attributionLogo: false,
            panes: { separatorColor: "#2a2e39", separatorHoverColor: "#2962ff55", enableResize: true } },
  grid: { vertLines: { color: "#1e222d" }, horzLines: { color: "#1e222d" } },
  // minBarSpacing: the library's default (0.5 px) caps a 1,320 px chart at about 2,640 visible bars, so the
  // 10k-visible-bar pan/zoom check (overview §10) could not show 10k bars; 0.05 px allows about 26,000.
  timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#2a2e39", rightOffset: 8, minBarSpacing: 0.05 },
  rightPriceScale: { borderColor: "#2a2e39" },
  crosshair: { mode: LWC.CrosshairMode.Normal },
});
chart.timeScale().subscribeVisibleLogicalRangeChange(() => { applyThin(); cmpAnchor(); });   // D2 thinning; D4 baseline

// D6 (part): dark or light, a preference kept in this browser (not chart state: every chart in it follows).
const THEMES = {
  dark: { bg: "#0f1117", fg: "#d1d4dc", grid: "#1e222d", line: "#2a2e39" },
  light: { bg: "#ffffff", fg: "#131722", grid: "#f0f3fa", line: "#e0e3eb" },
};
let theme = localStorage.getItem("clipper.theme") === "light" ? "light" : "dark";
function applyTheme(t) {
  theme = t; localStorage.setItem("clipper.theme", t);
  document.documentElement.dataset.theme = t;
  const c = THEMES[t];
  chart.applyOptions({ layout: { background: { type: "solid", color: c.bg }, textColor: c.fg, panes: { separatorColor: c.line } },
                       grid: { vertLines: { color: c.grid }, horzLines: { color: c.grid } },
                       timeScale: { borderColor: c.line }, rightPriceScale: { borderColor: c.line } });
  if ($("theme")) { $("theme").textContent = t === "light" ? "Dark" : "Light"; $("theme").setAttribute("aria-label", `Switch to ${t === "light" ? "dark" : "light"} theme`); }
  if (typeof DRAW !== "undefined") DRAW.redraw();
}
applyTheme(theme);
const volume = chart.addSeries(LWC.HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" },
                                                      lastValueVisible: false, priceLineVisible: false });
chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

let main = null, markers = null;
function makeMain() {
  if (markers) { markers.detach(); markers = null; }
  if (main) chart.removeSeries(main);
  const t = st.ctype;
  if (t === "bars") main = chart.addSeries(LWC.BarSeries, { upColor: UP, downColor: DOWN, thinBars: false });
  else if (t === "line") main = chart.addSeries(LWC.LineSeries, { color: "#2962ff", lineWidth: 2 });
  else if (t === "area") main = chart.addSeries(LWC.AreaSeries, { lineColor: "#2962ff", topColor: "#2962ff55",
                                                                   bottomColor: "#2962ff05", lineWidth: 2 });
  else if (t === "hollow") main = chart.addSeries(LWC.CandlestickSeries, { upColor: "rgba(0,0,0,0)", downColor: DOWN,
    borderVisible: true, borderUpColor: UP, borderDownColor: DOWN, wickUpColor: UP, wickDownColor: DOWN });
  else main = chart.addSeries(LWC.CandlestickSeries, { upColor: UP, downColor: DOWN, borderVisible: false,
                                                       wickUpColor: UP, wickDownColor: DOWN });
  main.applyOptions({ priceScaleId: "right" });
  DRAW.onMainSeries(main);                             // D37: drawings live on the main series
  main.attachPrimitive(SESS.primitive);                // D5: session breaks and extended-hours shading
}

// Draft issue D5: session breaks (a dashed line at each session's open) and extended-hours shading (hatched and
// labelled "Pre" / "Post", so not colour alone; the legend names the hovered bar's session), behind the bars. The
// service sends the calendar's sessions over the loaded bars (`bars.sessions.days`, UTC seconds); index() turns them
// into bar index ranges once per data load. Logical indices are bar indices (thinned candles keep every bar as
// whitespace, D2), and a time zone (D6) moves the axis labels, not which bars are in a session, so nothing here
// needs view times. draw() finds the visible ranges by binary search and allocates nothing per frame. Continuous
// calendars (24/7, crypto) have no regular hours, so no shading; nothing on daily and longer bars. Per-chart
// setting in the workspace (`sessions`: breaks, shading): the Sessions button and Alt+B set both, MCP
// set_chart_sessions and `clipper chart set --session-breaks/--session-shading` either.
const SESS = (() => {
  const EMPTY = new Int32Array(0);
  let cfg = { breaks: true, shading: true }, update = () => {};
  let brk = EMPTY, runA = EMPTY, runB = EMPTY, runPost = new Uint8Array(0), sessioned = false;
  function lowerBound(t, x) { let lo = 0, hi = t.length; while (lo < hi) { const m = (lo + hi) >> 1; if (t[m] < x) lo = m + 1; else hi = m; } return lo; }
  function index() {                                   // after every bar load (setMainData)
    brk = runA = runB = EMPTY; runPost = new Uint8Array(0); sessioned = false;
    const m = bars && bars.sessions, t = bars ? bars.t : [];
    if (!m || !m.days || !m.days.length || !t.length || (TF_SECONDS[st.timeframe] || 0) >= 86400) return;
    const secs = TF_SECONDS[st.timeframe] || 60, b = [], ra = [], rb = [], rp = [];
    for (const d of m.days) {
      const i = lowerBound(t, d.open), j = lowerBound(t, d.close);
      if (i >= j) continue;                            // no bars in this session
      if (i > 0 || t[0] < d.open + secs) b.push(i);    // the window may start inside a session: no break there
      if (d.regular_open == null) continue;
      sessioned = true;
      const ro = lowerBound(t, d.regular_open), rc = lowerBound(t, d.regular_close);
      if (i < ro) { ra.push(i); rb.push(Math.min(ro, j)); rp.push(0); }
      if (rc < j) { ra.push(Math.max(rc, i)); rb.push(j); rp.push(1); }
    }
    brk = Int32Array.from(b); runA = Int32Array.from(ra); runB = Int32Array.from(rb); runPost = Uint8Array.from(rp);
  }
  // "Pre-market", "After hours", "Regular hours" for bar i, or "" (no regular hours, or shading off)
  function label(i) {
    if (!sessioned || !cfg.shading) return "";
    let lo = 0, hi = runB.length;                      // first run ending after i
    while (lo < hi) { const m = (lo + hi) >> 1; if (runB[m] <= i) lo = m + 1; else hi = m; }
    if (lo < runA.length && runA[lo] <= i) return runPost[lo] ? "After hours" : "Pre-market";
    return "Regular hours";
  }
  let pattern = null, patternFor = null, patternTheme = null;
  function hatch(ctx, dark) {                          // one small tile per canvas and theme, not per frame
    if (pattern && patternFor === ctx && patternTheme === dark) return pattern;
    const c = document.createElement("canvas"); c.width = c.height = 8;
    const g = c.getContext("2d");
    g.strokeStyle = dark ? "rgba(120, 150, 255, 0.22)" : "rgba(41, 98, 255, 0.20)"; g.lineWidth = 1;
    g.beginPath(); g.moveTo(-1, 9); g.lineTo(9, -1); g.moveTo(-1, 1); g.lineTo(1, -1); g.moveTo(7, 9); g.lineTo(9, 7); g.stroke();
    pattern = ctx.createPattern(c, "repeat"); patternFor = ctx; patternTheme = dark;
    return pattern;
  }
  // Zoomed out so far that a session is under MIN_SESSION_PX wide, breaks are left out (a line per day would grey
  // the chart); extended-hours runs under MIN_RUN_PX likewise. Zoom in and they come back.
  const MIN_SESSION_PX = 12, MIN_RUN_PX = 3;
  let lo = 0, hi = -1, half = 0.5, spacing = 1, dark = true;   // set by draw(), read by paint()
  const ts = () => chart.timeScale();
  function paint({ context: ctx, mediaSize }) {
    const H = mediaSize.height, T = ts();
    if (cfg.shading && runA.length) {
      let r = 0, h = runB.length;                      // first run ending after lo
      while (r < h) { const m = (r + h) >> 1; if (runB[m] <= lo) r = m + 1; else h = m; }
      ctx.font = "10px sans-serif"; ctx.textBaseline = "top";
      for (; r < runA.length && runA[r] <= hi; r++) {
        const a = T.logicalToCoordinate(runA[r]), b = T.logicalToCoordinate(runB[r] - 1);
        if (a === null || b === null) continue;
        const x0 = a - half, w = b - a + 2 * half;
        if (w < MIN_RUN_PX) continue;                  // zoomed far out: a sliver per day would only be noise
        ctx.fillStyle = dark ? "rgba(41, 98, 255, 0.07)" : "rgba(41, 98, 255, 0.05)"; ctx.fillRect(x0, 0, w, H);
        ctx.fillStyle = hatch(ctx, dark); ctx.fillRect(x0, 0, w, H);
        const vis0 = Math.max(x0, 0), vis1 = Math.min(x0 + w, mediaSize.width);
        if (vis1 - vis0 >= 30) {                       // label it where there is room (not colour alone)
          const text = runPost[r] ? "Post" : "Pre";
          ctx.fillStyle = dark ? "rgba(15, 17, 23, 0.8)" : "rgba(255, 255, 255, 0.8)";
          ctx.fillRect(vis0 + 2, H - 16, text === "Pre" ? 22 : 26, 14);
          ctx.fillStyle = dark ? "rgba(178, 181, 190, 0.95)" : "rgba(80, 84, 96, 0.95)";
          ctx.fillText(text, vis0 + 4, H - 14);
        }
      }
    }
    if (cfg.breaks && brk.length && spacing * bars.t.length / brk.length >= MIN_SESSION_PX) {
      let r = 0, h = brk.length;
      while (r < h) { const m = (r + h) >> 1; if (brk[m] < lo) r = m + 1; else h = m; }
      ctx.strokeStyle = dark ? "rgba(149, 152, 161, 0.45)" : "rgba(106, 109, 120, 0.45)";
      ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
      ctx.beginPath();
      for (; r < brk.length && brk[r] <= hi; r++) {
        const x = T.logicalToCoordinate(brk[r]); if (x === null) continue;
        const xx = Math.round(x - half) + 0.5;
        ctx.moveTo(xx, 0); ctx.lineTo(xx, H);
      }
      ctx.stroke(); ctx.setLineDash([]);
    }
  }
  const renderer = { draw(target) {
    if (!(cfg.breaks && brk.length) && !(cfg.shading && runA.length)) return;
    const vr = ts().getVisibleLogicalRange(); if (!vr) return;
    lo = Math.floor(vr.from) - 1; hi = Math.ceil(vr.to) + 1;
    spacing = ts().options().barSpacing; half = Math.max(0.5, spacing / 2); dark = theme !== "light";
    target.useMediaCoordinateSpace(paint);
  } };
  const view = { renderer: () => renderer, zOrder: () => "bottom" };
  const primitive = { attached(p) { update = p.requestUpdate; }, detached() { update = () => {}; },
                      updateAllViews() {}, paneViews: () => [view] };
  function syncButton() {
    const el = $("sessions"); if (!el) return;
    el.setAttribute("aria-pressed", cfg.breaks && cfg.shading ? "true" : cfg.breaks || cfg.shading ? "mixed" : "false");
    el.title = `Session breaks ${cfg.breaks ? "on" : "off"}, extended-hours shading ${cfg.shading ? "on" : "off"}` +
      " (this chart; Alt+B turns both on or off). Intraday only; hatched and labelled Pre/Post.";
  }
  function apply(v) { cfg = { ...cfg, ...(v || {}) }; syncButton(); update(); }    // from the chart's state
  function set(v) {                                    // this window: both on or both off
    const part = { breaks: v, shading: v };
    apply(part);
    push({ sessions: part }, () => ({ sessions: part }));
    status(`session marks ${v ? "on" : "off"}`);
  }
  return { primitive, index, label, set, apply, on: () => cfg.breaks || cfg.shading, cfg: () => ({ ...cfg }),
           runs: () => ({ a: [...runA], b: [...runB], post: [...runPost], breaks: [...brk] }), redraw: () => update() };
})();
const isOhlc = () => !["line", "area"].includes(st.ctype);

function setMainData() {
  const d = bars, n = d.t.length, out = new Array(n);
  vt = TZ.viewTimes(viewZone(), d.t);                      // D6: what the library is given (UTC stays in bars.t)
  if (isOhlc()) for (let i = 0; i < n; i++) out[i] = { time: vt[i], open: d.o[i], high: d.h[i], low: d.l[i], close: d.c[i] };
  else for (let i = 0; i < n; i++) out[i] = { time: vt[i], value: d.c[i] };
  mainFull = out;
  mainK = thinLevel;
  main.setData(thinMain(out, thinLevel));              // D2: candles aggregated per bucket when zoomed out
  const vs = new Array(n);
  for (let i = 0; i < n; i++) vs[i] = { time: vt[i], value: d.v[i], color: d.c[i] >= d.o[i] ? UP + "55" : DOWN + "55" };
  volFull = vs;
  volume.setData(thin(vs, thinLevel, true));           // D2: the volume histogram is thinned like indicators
  SESS.index(); SESS.redraw();                         // D5: session ranges for these bars
  applyTrades();
  updateCountdown();                                   // D6: the last bar may be another one now
}

// ---------------------------------------------------------------- indicators (service-computed, overview §3)
const IND_STYLE = {
  "ema:20": ["#f0b90b"], "ema:50": ["#ab47bc"], "sma:200": ["#42a5f5"],
  "bb:20:2": ["#5c6bc0", "#787b86", "#5c6bc0"], "rsi:14": ["#ab47bc"], "macd:12:26:9": ["#2962ff", "#ff6d00"],
  "atr:14": ["#26c6da"], "rmi:14:5": ["#ff9800"], "vwap": ["#e91e63"], "cvd": ["#26c6da"], "cvd_est": ["#78909c"],
  "wma:20": ["#7e57c2"], "stoch:14:1:3": ["#2962ff", "#ff6d00"], "vma:20": ["#b2b5be"],
};
let indSeries = [];       // [{id, line, series}]
function clearIndicators() {
  for (const s of indSeries) chart.removeSeries(s.series);
  indSeries = [];
  while (chart.panes().length > 1) chart.removePane(chart.panes().length - 1);
}
// D37: estimates say so in the pane title (volume delta from bars is not measured delta).
const IND_NAMES = { vdelta: "Δ", vdelta_est: "Δ est.", cvd: "CVD", cvd_est: "CVD est." };
const indTitle = (ind) => `${(IND_NAMES[ind.kind] || ind.kind.toUpperCase())}${ind.params.length ? " " + ind.params.join(", ") : ""}` +
  (ind.estimate && ind.estimate.measured === false ? " (estimate from bars)"
   : ind.source && ind.source.from === "trades" ? (ind.source.tape && ind.source.tape.real_market_data === false
     ? " (synthetic trades)" : " (trades)") : "");
// Pan/zoom headroom (D2): zoomed out past THIN_FROM bars per pixel, each indicator line is drawn from the min and
// max of every k bars (k a power of two near the bars per pixel), and a histogram from each bucket's largest bar.
// The picture is the same at that zoom (each bucket is about a pixel wide) with far fewer segments to rasterise;
// zoomed in, the full data comes back. The first and last points are always kept (the last-value label), and the
// legend reads values from the service response, never from the thinned series.
// Candles (and the line/area main series) are aggregated too (thinMain): one OHLC bar per bucket (first open, highest
// high, lowest low, last close) at the bucket's first bar time, and every other bar time kept as whitespace, so the
// time scale keeps all its bars: logical indices, the range, drawings, markers, the crosshair and the legend/keyboard
// readout (which read `bars`, the service response) stay on the real bars. Volume stays each bucket's largest bar,
// not the sum: that is what the unthinned histogram shows at this zoom (the bars of one pixel overlap), and a sum
// would rescale the volume pane by k at every level change. The level has hysteresis (THIN_HYST octaves either
// way, and off only below THIN_FROM / 1.2 bars per pixel), so a zoom that hovers at a boundary does not re-set data.
const THIN_FROM = 2, THIN_HYST = 0.75;
// Zoomed out (thinned), indicator lines up to THIN_HAIR_MAX px wide are drawn 1 px wide, and get their width back
// zoomed in. In software rendering (the native shell here) a line wider than 1 px is stroked as an outline and
// filled, several times the cost of a 1 px line over thousands of points: with five indicators it was most of the
// frame (D2 pan/zoom split, 2026-12-23). Wider lines (a chosen bold style) keep their width.
const THIN_HAIR_MAX = 2;
function fitWidth(x, k) {
  if (x.histogram || !(x.width > 1)) return;
  const w = k > 1 && x.width <= THIN_HAIR_MAX ? 1 : x.width;
  if (w !== x.shownWidth) { x.shownWidth = w; x.series.applyOptions({ lineWidth: w }); }
}
let thinLevel = 1, volFull = [], mainFull = [], mainK = 1;
function thinMain(pts, k) {
  const n = pts.length;
  if (k <= 1 || n < 3) return pts;
  const out = new Array(n);
  if (!isOhlc()) {                                     // line/area: min and max of each bucket, the rest whitespace
    const keep = new Set(thin(pts, k, false).map((x) => x.time));
    for (let i = 0; i < n; i++) out[i] = keep.has(pts[i].time) ? pts[i] : { time: pts[i].time };
    return out;
  }
  for (let a = 0; a < n; a += k) {
    const b = Math.min(n, a + k);
    let h = pts[a].high, l = pts[a].low;
    for (let i = a + 1; i < b; i++) { if (pts[i].high > h) h = pts[i].high; if (pts[i].low < l) l = pts[i].low; }
    out[a] = { time: pts[a].time, open: pts[a].open, high: h, low: l, close: pts[b - 1].close };
    for (let i = a + 1; i < b; i++) out[i] = { time: pts[i].time };
  }
  return out;
}
function thin(pts, k, histogram) {
  if (k <= 1 || pts.length < 3) return pts;
  const out = [pts[0]];
  for (let a = 1; a < pts.length - 1; a += k) {
    const b = Math.min(pts.length - 1, a + k);
    if (histogram) {
      let m = a;
      for (let i = a + 1; i < b; i++) if (Math.abs(pts[i].value) > Math.abs(pts[m].value)) m = i;
      out.push(pts[m]);
      continue;
    }
    let lo = a, hi = a;
    for (let i = a + 1; i < b; i++) { if (pts[i].value < pts[lo].value) lo = i; if (pts[i].value > pts[hi].value) hi = i; }
    if (lo === hi) out.push(pts[lo]); else if (lo < hi) out.push(pts[lo], pts[hi]); else out.push(pts[hi], pts[lo]);
  }
  out.push(pts[pts.length - 1]);
  return out;
}
function thinFor(cur = 1) {
  const r = chart.timeScale().getVisibleLogicalRange();
  const bpp = r ? (r.to - r.from) / Math.max(1, chart.timeScale().width()) : 0;
  if (cur > 1 && bpp >= THIN_FROM / 1.2 && Math.abs(Math.log2(bpp) - Math.log2(cur)) <= THIN_HYST) return cur;
  return bpp < THIN_FROM ? 1 : 2 ** Math.round(Math.log2(bpp));
}
function applyThin(force = false) {
  const k = force ? thinFor() : thinFor(thinLevel);
  if (k === thinLevel && k === mainK && !force) return;
  thinLevel = k;
  if (main && mainFull.length && k !== mainK) { mainK = k; main.setData(thinMain(mainFull, k)); }
  for (const x of indSeries) { x.series.setData(thin(x.full, k, x.histogram)); fitWidth(x, k); }
  for (const x of cmpSeries) { x.shown = thinBroken(x.full, k); x.anchorKey = undefined; }
  cmpAnchor();
  volume.setData(thin(volFull, k, true));
}
let paneIds = [null];       // D1: the indicator id shown in each pane (index 0 is the price pane), for saved heights
function drawIndicators() {
  clearIndicators();
  thinLevel = thinFor();
  let pane = 0;
  paneIds = [null];
  const t = indData ? viewOf(indData.t) : [];         // D6: view times
  for (const ind of indData ? indData.indicators : []) {
    const sty = st.styles[ind.id] || {};
    if (sty.hidden) continue;                          // B4: hidden in the chart, still on in the menu and state
    const colors = (IND_STYLE[ind.id] || ["#d1d4dc", "#ff6d00", "#26a69a"]).map((c, i) => (sty.colors || [])[i] || c);
    const p = ind.pane === "price" || ind.pane === "volume" ? 0 : ++pane;
    if (p > 0) paneIds[p] = ind.id;
    const onVolume = ind.pane === "volume" ? { priceScaleId: "vol", lastValueVisible: false } : {};
    Object.entries(ind.lines).forEach(([name, vals], k) => {
      const pts = [];
      for (let i = 0; i < vals.length; i++) if (vals[i] !== null) pts.push({ time: t[i], value: vals[i] });
      let s, full = pts;
      const width = name === "middle" ? 1 : sty.width || 1.5;
      const histogram = ind.line_types ? ind.line_types[name] === "histogram" : name === "hist";
      if (histogram) {
        s = chart.addSeries(LWC.HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, p);
        full = pts.map((x) => ({ ...x, color: x.value >= 0 ? UP + "99" : DOWN + "99" }));
        s.setData(thin(full, thinLevel, true));
      } else {
        s = chart.addSeries(LWC.LineSeries, { color: colors[k % colors.length], lineWidth: width,
          lineStyle: name === "middle" ? LWC.LineStyle.Dashed : LWC.LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: p > 0, crosshairMarkerVisible: false,
          title: p > 0 && k === 0 ? indTitle(ind) : "", ...onVolume }, p);
        s.setData(thin(full, thinLevel, false));
      }
      if (histogram && p > 0 && k === 0) s.applyOptions({ title: indTitle(ind) });
      const guides = ind.kind === "rsi" || ind.kind === "rmi" ? [70, 30] : ind.kind === "stoch" && k === 0 ? [80, 20] : [];
      for (const lvl of guides)
        s.createPriceLine({ price: lvl, color: "#787b86", lineStyle: LWC.LineStyle.Dotted, lineWidth: 1,
                            axisLabelVisible: false });
      indSeries.push({ id: ind.id, kind: ind.kind, line: name, series: s, full, histogram, width, shownWidth: width });
      fitWidth(indSeries[indSeries.length - 1], thinLevel);
    });
  }
  // F1: the backtest's closed-trade equity in its own pane, below the indicators, while trade markers are on.
  if (st.trades && tradeData && tradeData.equity && tradeData.equity.length) {
    const p = ++pane, eq = tradeData.equity.map((x) => ({ ...x, time: V(x.time) })), last = eq[eq.length - 1].value;
    paneIds[p] = "equity";
    const s = chart.addSeries(LWC.LineSeries, { color: last >= 0 ? UP : DOWN, lineWidth: 1.5, lineType: 1,   // steps
      priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false,
      title: `Equity (closed, max DD ${tradeData.summary.max_drawdown})` }, p);
    s.setData(eq);
    s.createPriceLine({ price: 0, color: "#787b86", lineStyle: LWC.LineStyle.Dotted, lineWidth: 1, axisLabelVisible: false });
    indSeries.push({ id: "equity", kind: "equity", line: "equity", series: s, full: eq, histogram: false, width: 1.5, shownWidth: 1.5 });
    fitWidth(indSeries[indSeries.length - 1], thinLevel);
  }
  layoutPanes();
  applyScaleMode();
  A11Y.later();                                        // D7: description and table follow
}
// The price pane's scale mode: the menu's choice, or percent while compare lines are shown. Indicator panes stay
// linear: new panes take the price pane's right-scale options, so a pane made while percent or log was on kept it
// (seen in the native check: RMI on a percent scale after compare was switched off).
// After a pointer drag on the chart, a pane whose share moved by more than a few pixels from the layout was resized
// by its separator (pans and zooms leave heights alone): save the new shares of the indicator panes.
$("chart").addEventListener("pointerup", () => setTimeout(() => {
  const panes = chart.panes(), total = $("chart").clientHeight;
  if (!laidOut.length || panes.length !== laidOut.length || !total) return;
  const changed = {};
  for (let i = 1; i < panes.length; i++) {
    const id = paneIds[i];
    if (!id || id === "equity") continue;
    if (Math.abs(panes[i].getHeight() / total - laidOut[i]) * total > 4) changed[id] = Math.min(0.6, Math.max(0.05, +(panes[i].getHeight() / total).toFixed(3)));
  }
  laidOut = panes.map((p) => p.getHeight() / total);
  if (!Object.keys(changed).length) return;
  for (const [id, h] of Object.entries(changed)) st.styles = { ...st.styles, [id]: { ...(st.styles[id] || {}), height: h } };
  push({ styles: st.styles }, (latest) => {
    const out = { ...(latest.styles || {}) };
    for (const [id, h] of Object.entries(changed)) out[id] = { ...(out[id] || {}), height: h };
    return { styles: out };
  });
  status(`pane size saved (${Object.entries(changed).map(([id, h]) => `${id} ${Math.round(h * 100)}%`).join(", ")})`);
}, 0));
function resetPaneHeights() {
  const ids = Object.keys(st.styles).filter((id) => st.styles[id].height !== undefined);
  if (!ids.length) { status("no saved pane sizes"); return; }
  const strip = (m) => Object.fromEntries(Object.entries(m || {}).map(([id, v]) => { const { height, ...rest } = v; return [id, rest]; }));
  st.styles = strip(st.styles);
  push({ styles: st.styles }, (latest) => ({ styles: strip(latest.styles) }));
  layoutPanes(); status("pane sizes reset");
}
function applyScaleMode() {
  chart.priceScale("right", 0).applyOptions({ mode: st.compare.length ? 2 : +$("scale").value });
  for (let i = 1; i < chart.panes().length; i++) chart.priceScale("right", i).applyOptions({ mode: 0 });
}
// Pane heights (D1): each indicator pane gets up to a fifth of the chart and at least IND_MIN_PX, as long as the
// price pane keeps PRICE_MIN of the height; past that the indicator panes share the rest equally. Set as stretch
// factors, so the split keeps its proportions when the window resizes and a dragged separator is respected
// until the indicator set changes.
const IND_MIN_PX = 90, IND_MAX = 0.2, IND_SHARE = 0.45, PRICE_MIN = 0.4;
function paneHeights(total, k) {
  if (!k) return [total];
  let ind = Math.min(IND_MAX * total, Math.max(IND_MIN_PX, IND_SHARE * total / k));
  if (total - k * ind < PRICE_MIN * total) ind = (1 - PRICE_MIN) * total / k;
  return [total - k * ind, ...Array(k).fill(ind)];
}
// D1 (rest): a pane whose separator was dragged keeps that size: its share of the chart is saved in the indicator's
// style ("height"), so it survives a reload, syncs to other windows and goes into templates. Saved panes take
// their share; the price pane keeps at least PRICE_KEEP, scaling the indicator panes down if it must.
const PRICE_KEEP = 0.25;
let laidOut = [];
function layoutPanes() {
  const panes = chart.panes();
  const total = $("chart").clientHeight;    // not the panes' heights: panes just added have not been sized yet
  const hs = paneHeights(total, panes.length - 1);
  for (let i = 1; i < hs.length; i++) {
    const saved = paneIds[i] && st.styles[paneIds[i]] && st.styles[paneIds[i]].height;
    if (saved) hs[i] = saved * total;
  }
  let ind = hs.slice(1).reduce((a, b) => a + b, 0);
  if (ind > (1 - PRICE_KEEP) * total) { const k = (1 - PRICE_KEEP) * total / ind; for (let i = 1; i < hs.length; i++) hs[i] *= k; ind *= k; }
  hs[0] = total - ind;
  hs.forEach((h, i) => panes[i].setStretchFactor(h));
  laidOut = hs.map((h) => h / total);
}

// ---------------------------------------------------------------- trades (synthetic backtest)
function applyTrades() {
  if (markers) { markers.detach(); markers = null; }
  $("summary").textContent = "";
  if (!st.trades || !tradeData) { syncTradeList(); return; }
  const labels = tradeData.trades.length <= 40;     // text only when it stays readable
  const ms = tradeData.trades.map((x) => x.side === "buy"
    ? { time: V(x.time), position: "belowBar", color: "#2962ff", shape: "arrowUp", text: labels ? "Buy" : "" }
    : { time: V(x.time), position: "aboveBar", color: x.pnl >= 0 ? UP : DOWN, shape: "arrowDown",
        text: labels && x.pnl_pct !== undefined ? `${x.pnl >= 0 ? "+" : ""}${(+x.pnl_pct).toFixed(2)}%` : "" });
  markers = LWC.createSeriesMarkers(main, ms);
  const s = tradeData.summary;
  $("summary").textContent = `${tradeData.strategy}: ${s.closed_trades} trades, win rate ` +
    `${s.win_rate === null ? "–" : (100 * s.win_rate).toFixed(0) + "%"}, net ${s.net_pnl >= 0 ? "+" : ""}${s.net_pnl}` +
    (s.max_drawdown !== undefined ? `, max drawdown ${s.max_drawdown}` : "");
  syncTradeList();
}
// F1: the trades as a list (keyboard and screen readers reach them here, not only as markers); a button shows the
// trade's bar in the middle of the chart and moves the crosshair to it.
function equityAt(t) {                             // the closed-trade equity as of bar time t (null before its start)
  const eq = tradeData && tradeData.equity;
  if (!eq || !eq.length || t < eq[0].time) return null;
  let lo = 0, hi = eq.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (eq[m].time <= t) lo = m; else hi = m - 1; }
  return eq[lo].value;
}
function syncTradeList() {
  const menu = $("trademenu"), list = $("tradelist");
  list.replaceChildren();
  const rows = st.trades && tradeData ? tradeData.trades : [];
  menu.hidden = !rows.length; $("tradecount").textContent = String(rows.length);
  const when = wallTime;                              // D6: in the chart's zone
  for (const x of rows.slice(-500)) {                 // the newest 500; the summary counts them all
    const li = document.createElement("li"), b = document.createElement("button");
    b.type = "button";
    b.textContent = x.side === "buy" ? `Buy ${x.price} · ${when(x.fill_time || x.time)}`
      : `Sell ${x.price} · ${when(x.fill_time || x.time)} · ${x.pnl >= 0 ? "+" : ""}${x.pnl}` +
        (x.pnl_pct !== undefined ? ` (${x.pnl_pct >= 0 ? "+" : ""}${(+x.pnl_pct).toFixed(2)}%)` : "");
    b.addEventListener("click", () => {
      const j = floorIndex(bars.t, x.time); if (j < 0) return;
      const r = chart.timeScale().getVisibleLogicalRange(), half = r ? (r.to - r.from) / 2 : 50;
      chart.timeScale().setVisibleLogicalRange({ from: j - half, to: j + half });
      chart.setCrosshairPosition(bars.c[j], vt[j], main);
      A11Y.say(b.textContent);
    });
    li.append(b); list.append(li);
  }
}

// ---------------------------------------------------------------- loading
const qs = () => `symbol=${encodeURIComponent(st.symbol)}&timeframe=${encodeURIComponent(st.timeframe)}&count=${st.count}` +
  (replayEnd !== null ? `&end=${replayEnd}` : "");                       // F2: nothing past the replay clock
async function fetchIndicators() {
  indData = st.inds.size ? await api(`/v1/indicators?${qs()}&spec=${encodeURIComponent([...st.inds].join(","))}`) : null;
  if (typeof REPLAY !== "undefined") REPLAY.patchInd();   // F2: the forming bar's slot
}
async function fetchTrades() {
  tradeData = st.trades ? await api(`/v1/trades?${qs()}`) : null;
}

// Compare (draft issue D4): other symbols as lines on the price scale, which switches to percent while any are
// shown, so every series starts from 0% at the first visible bar (the library normalises each one). A compare
// series keeps only the main series' bar times, so the time scale (and the drawings, thinning and crosshair code
// that map its indices to bars) is unchanged; a symbol with no common bars says so.
// Gaps (D4 rest): the compared symbol can lack bars the main symbol has (other sessions, a halt) and the other way
// round. Where it has no bar the line breaks: the library joins across whitespace, so the last point before a gap
// draws its segment onward in a transparent colour (a segment takes its first point's colour). Its bars at times the
// main symbol has none are left out (the time scale has no slot for them). The percent baseline is the first
// visible bar both symbols have: the library measures each series from its own first visible point, so when the
// main series' first visible bar is one the compared symbol lacks, an invisible anchor point is put there at the
// value that makes the line meet the main series at the first common bar (cmpAnchor, on every range change; the
// data is set again only when the anchor moves).
const CMP_COLORS = ["#2196f3", "#ff9800", "#e91e63"], CLEAR = "rgba(0,0,0,0)";
let cmpSeries = [];
function cmpPoints(d) {           // closes on the main bars' times; gap: the line breaks after this point
  const at = new Map();
  for (let j = 0; j < d.t.length; j++) at.set(d.t[j], d.c[j]);
  const pts = [];
  let gaps = 0;
  for (const t of bars.t) {
    const v = at.get(t);
    if (v !== undefined) pts.push({ time: t, value: v });
    else if (pts.length && !pts[pts.length - 1].gap) { pts[pts.length - 1].gap = true; gaps++; }
  }
  if (pts.length && pts[pts.length - 1].gap) { delete pts[pts.length - 1].gap; gaps--; }   // ends early: nothing after
  return { pts, gaps };
}
function thinBroken(pts, k) {     // each unbroken run thinned on its own; a run's last point draws nothing onward
  const out = [];
  for (let a = 0, i = 0; i < pts.length; i++) {
    if (!pts[i].gap && i < pts.length - 1) continue;
    for (const p of thin(pts.slice(a, i + 1), k, false)) out.push({ time: p.time, value: p.value });
    if (pts[i].gap) out[out.length - 1].color = CLEAR;
    a = i + 1;
  }
  return out;
}
// compare points are kept in UTC (bars.t, anchors, thinning); converted to view time only when handed to the library
const cmpView = (arr) => arr.map((p) => ({ ...p, time: V(p.time) }));
function firstAtOrAfter(pts, t) { // index of the first point with time >= t
  let lo = 0, hi = pts.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (pts[m].time < t) lo = m + 1; else hi = m; }
  return lo;
}
const mainValue = (i) => { const d = main.dataByIndex(i); return d ? (d.close ?? d.value) : undefined; };
let cmpAnchoring = false;
function cmpAnchor() {
  if (!cmpSeries.length || !bars || cmpAnchoring) return;
  const r = chart.timeScale().getVisibleLogicalRange();
  if (!r) return;
  // the library measures from the bar at floor(from), partly off the left edge (checked in the browser test)
  const L = Math.min(bars.t.length - 1, Math.max(0, Math.floor(r.from))), tL = bars.t[L], pL = mainValue(L);
  cmpAnchoring = true;
  try {
    for (const x of cmpSeries) {
      const j = firstAtOrAfter(x.full, tL);
      let anchor = null;
      if (pL !== undefined && j < x.full.length && x.full[j].time !== tL && x.full[j].time <= bars.t[Math.min(bars.t.length - 1, Math.floor(r.to))]) {
        const b = x.full[j], pb = mainValue(floorIndex(bars.t, b.time));
        if (pb) anchor = { time: tL, value: b.value * pL / pb, color: CLEAR };
      }
      const key = anchor ? `${anchor.time}:${anchor.value}` : null;
      if (key === x.anchorKey) continue;
      x.anchorKey = key; x.anchor = anchor;
      if (!anchor) { x.series.setData(cmpView(x.shown)); continue; }
      const k = firstAtOrAfter(x.shown, tL);
      x.series.setData(cmpView([...x.shown.slice(0, k), anchor, ...x.shown.slice(k)]));
    }
  } finally { cmpAnchoring = false; }
}
async function drawCompare() {
  for (const c of cmpSeries) chart.removeSeries(c.series);
  cmpSeries = [];
  const on = st.compare.length > 0;
  applyScaleMode();
  $("scale").disabled = on;
  if (!on || !bars) return;
  const missing = [];
  for (const [i, sym] of st.compare.entries()) {
    // F2: in replay, only the compared symbol's bars closed by the replay clock (replay.js adds the rest as it closes)
    const end = replayEnd !== null && typeof REPLAY !== "undefined" ? await REPLAY.compareEnd(sym) : null;
    const d = await api(`/v1/bars?symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(st.timeframe)}&count=${st.count}` +
                        (end !== null ? `&end=${end}` : ""));
    const { pts, gaps } = cmpPoints(d);
    if (!pts.length) { missing.push(sym); continue; }
    const s = chart.addSeries(LWC.LineSeries, { color: CMP_COLORS[i % CMP_COLORS.length], lineWidth: 1.5, title: sym,
                                                priceLineVisible: false, crosshairMarkerVisible: false });
    // thinned like the other series (native check: 40 -> 23 FPS unthinned)
    const x = { sym, series: s, points: pts.length, gaps, full: pts, shown: thinBroken(pts, thinLevel), anchorKey: undefined,
                end, closes: end !== null ? new Map(d.t.map((tt, j) => [tt, d.c[j]])) : null };
    s.setData(cmpView(x.shown));
    cmpSeries.push(x);
  }
  cmpAnchor();
  A11Y.later();                                        // D7
  if (missing.length) status(`no bars in common with ${st.symbol}: ${missing.join(", ")}`);
}
function syncCompareList() {
  const ul = $("cmplist");
  ul.replaceChildren();
  for (const sym of st.compare) {
    const li = document.createElement("li"), x = document.createElement("button");
    x.type = "button"; x.textContent = "×"; x.setAttribute("aria-label", `Stop comparing ${sym}`); x.dataset.sym = sym;
    li.append(`${sym} `, x); ul.append(li);
  }
}
function setCompare(list) {
  const added = list.filter((x) => !st.compare.includes(x)), removed = st.compare.filter((x) => !list.includes(x));
  st.compare = list; syncCompareList();
  push({ compare: list }, (latest) => {
    const base = (latest.compare || []).filter((x) => !removed.includes(x));
    return { compare: [...base, ...added.filter((x) => !base.includes(x))].slice(0, 3) };
  });
  drawCompare().catch((e) => status("compare: " + e));
}

// Templates (draft issue E2, part): named indicator sets with their styles, shared by every window, the CLI and
// agents. Applying one is one chart change (indicators and styles together). The list is read when the menu opens.
let templates = [];
async function loadTemplates() {
  templates = (await api("/v1/workspace/templates")).templates;
  const ul = $("tpllist");
  ul.replaceChildren();
  if (!templates.length) { const li = document.createElement("li"); li.textContent = "No templates yet."; ul.append(li); }
  for (const t of templates) {
    const li = document.createElement("li"), ap = document.createElement("button"), del = document.createElement("button");
    ap.type = del.type = "button"; ap.dataset.apply = t.name; del.dataset.del = t.name;
    ap.textContent = `${t.name} (${t.indicators.join(", ")})`; ap.title = "Apply to this chart";
    del.textContent = "×"; del.setAttribute("aria-label", `Delete template ${t.name}`);
    li.append(ap, del); ul.append(li);
  }
}
async function applyTemplate(name) {
  const t = templates.find((x) => x.name === name); if (!t) return;
  st.inds = new Set(t.indicators); st.styles = { ...t.styles };
  syncControls();
  await fetchIndicators(); drawIndicators(); updateLegend(null);
  push({ indicators: t.indicators, styles: t.styles }, () => ({ indicators: t.indicators, styles: t.styles }));
  status(`template ${name} applied`);
}
async function saveTemplate() {
  const name = $("tplname").value.trim();
  if (!name) return status("template: give it a name");
  const styles = {};
  for (const id of st.inds) if (st.styles[id]) styles[id] = st.styles[id];
  const have = templates.find((x) => x.name === name);
  const r = await api("/v1/workspace/templates", { name, indicators: [...st.inds], styles,
                                                    expected_revision: have ? have.revision : null }, [400, 409]);
  if (r.status === 409) status(`template ${name}: changed elsewhere; reopen the menu and save again`);
  else if (r.status === 400) status(`template: ${r.body.detail || r.body.error}`);
  else status(`template ${name} saved`);
  await loadTemplates();
}
async function deleteTemplate(name) {
  const t = templates.find((x) => x.name === name); if (!t) return;
  const r = await api("/v1/workspace/templates", { name, delete: true, expected_revision: t.revision }, [404, 409]);
  status(r.status === 200 ? `template ${name} deleted` : `template ${name}: changed elsewhere`);
  await loadTemplates();
}

// Layouts (draft issue E2): the open windows and each window's whole chart state, saved by the service (it reads
// the charts' state itself). Saving lists the windows from the shell (main window), or uses the window set the shell
// reported (a detached window), or this window alone (the browser). Applying is the service's: each chart takes its
// saved state (this window follows on its feed), and the native shell's main window opens, closes and places the
// windows when it sees the apply on the change log (arrangeWindows). The list is read when the menu opens.
let layouts = [];
const SHELL_LABEL = /^(main|chart-[0-9]{1,6})$/;
async function shellWindows() {     // [{chart_id, x, y, w, h, monitor}] from the shell, or null (not the main window)
  try {
    const ws = await inv("chart_windows");
    return ws.filter((w) => SHELL_LABEL.test(w.label)).map((w) => ({ chart_id: w.label,
      ...(w.position && w.size ? { x: w.position[0], y: w.position[1], w: w.size[0], h: w.size[1] } : {}),
      ...(w.monitor ? { monitor: w.monitor } : {}) }));
  } catch { return null; }
}
async function loadLayouts() {
  layouts = (await api("/v1/workspace/layouts")).layouts;
  const ul = $("lytlist");
  ul.replaceChildren();
  if (!layouts.length) { const li = document.createElement("li"); li.textContent = "No layouts yet."; ul.append(li); }
  for (const l of layouts) {
    const li = document.createElement("li"), ap = document.createElement("button"), del = document.createElement("button");
    ap.type = del.type = "button"; ap.dataset.apply = l.name; del.dataset.del = l.name;
    const n = l.windows.length;
    ap.textContent = `${l.name} (${n} window${n === 1 ? "" : "s"}: ${l.windows.map((w) => w.symbol + " " + w.timeframe).join(", ")})`;
    ap.title = "Apply: every chart in it takes its saved state; the shell opens and places its windows";
    del.textContent = "×"; del.setAttribute("aria-label", `Delete layout ${l.name}`);
    li.append(ap, del); ul.append(li);
  }
  $("lytnote").textContent = arranger ? "Saves and restores the open windows, their places and charts."
    : "Saves the windows the shell has open, or this chart alone outside the shell.";
}
async function saveLayout() {
  const name = $("lytname").value.trim();
  if (!name) return status("layout: give it a name");
  await pushChain;                                   // this window's own changes are in the service first
  const have = layouts.find((x) => x.name === name);
  let windows = await shellWindows();
  if (!windows) {                                    // a detached window: what the shell reported; else this chart
    const rep = await api("/v1/workspace/windows");
    windows = rep.fresh ? null : [cid];
  }
  const r = await api("/v1/workspace/layouts", { name, action: "save", windows, expected_revision: have ? have.revision : null },
                      [400, 404, 409]);
  if (r.status === 409) status(`layout ${name}: changed elsewhere; reopen the menu and save again`);
  else if (r.status !== 200) status(`layout: ${r.body.detail || r.body.error}`);
  else status(`layout ${name} saved (${r.body.windows.length} window${r.body.windows.length === 1 ? "" : "s"})`);
  await loadLayouts();
}
async function applyLayout(name) {
  const r = await api("/v1/workspace/layouts", { name, action: "apply" }, [400, 404, 409]);
  if (r.status !== 200) return status(`layout ${name}: ${r.body.detail || r.body.error}`);
  const n = r.body.charts.filter((x) => x.changed.length).length;
  status(`layout ${name} applied (${n} chart${n === 1 ? "" : "s"} changed)` + (arranger ? "" : "; windows open only in the shell"));
}
async function deleteLayout(name) {
  const l = layouts.find((x) => x.name === name); if (!l) return;
  const r = await api("/v1/workspace/layouts", { name, action: "delete", expected_revision: l.revision }, [404, 409]);
  status(r.status === 200 ? `layout ${name} deleted` : `layout ${name}: changed elsewhere`);
  await loadLayouts();
}
// The native shell's main window only: it reports its window set (so an agent can save "what is open now") and
// arranges the windows on every apply it sees on the change log, whoever applied it (page, CLI, agent).
let arranger = false, lastWinReport = "", lastWinAt = 0;
async function reportWindows() {
  const ws = await shellWindows(); if (!ws) return;
  const j = JSON.stringify(ws);
  if (j === lastWinReport && Date.now() - lastWinAt < 15000) return;
  await api("/v1/workspace/windows", { windows: ws }, [400]);
  lastWinReport = j; lastWinAt = Date.now();
}
async function arrangeWindows(wins) {
  const ws = wins.filter((w) => SHELL_LABEL.test(w.chart_id)).map((w) => ({ label: w.chart_id, symbol: w.symbol,
    timeframe: w.timeframe, x: w.x ?? null, y: w.y ?? null, w: w.w ?? null, h: w.h ?? null }));
  if (!ws.some((w) => w.label === "main")) ws.unshift({ label: "main", x: null, y: null, w: null, h: null });
  const r = await inv("arrange_windows", { windows: ws });
  report({ kind: "layout_arranged", ...r });
  lastWinAt = 0; reportWindows().catch(() => {});
  return r;
}

// D39: real development data says so, with its licence and attribution; fixtures keep the SYNTHETIC badge.
function showProvenance(p) {
  const real = p.real_market_data === true;
  $("databadge").textContent = real ? "REAL · DEV DATA" : "SYNTHETIC";
  $("databadge").classList.toggle("real", real);
  $("databadge").title = real ? `${p.provider}; ${p.licence}; ${p.terms || ""}`.trim()
                              : "Proof 0C prototype: synthetic data only (D25)";
  $("datacredit").textContent = real ? `${p.attribution} (${p.licence}).` : "Data: seeded synthetic random walk.";
}
async function load() {
  if (typeof REPLAY !== "undefined") await REPLAY.beforeLoad();   // F2: a new symbol ends a replay; a timeframe keeps its clock
  const t0 = performance.now();
  status(`loading ${st.symbol} ${st.timeframe} × ${st.count}…`);
  const tf = st.ctype === "ha" ? "&transform=heikin_ashi" : "";
  const [b] = await Promise.all([api(`/v1/bars?${qs()}${tf}`), fetchIndicators(), fetchTrades()]);
  const t1 = performance.now();
  bars = b;
  showProvenance(b.provenance || {});
  setMainData();
  await drawCompare();
  drawIndicators();
  DRAW.load(st.symbol).catch((e) => status("drawings: " + e));   // D37: this symbol's drawings
  chart.timeScale().fitContent();
  applyThin(true);                                    // D2: the range may not have changed, so no event
  await frame(); await frame();                       // rendered: two frames after setData
  const t2 = performance.now();
  loadedBars = b.t.length;
  updateLegend(null);
  status(`${b.t.length} bars in ${(t2 - t0).toFixed(0)} ms`);
  GRID.stateChanged(cid, { symbol: st.symbol, timeframe: st.timeframe });   // E3: a cell's title in its window
  if (typeof REPLAY !== "undefined") REPLAY.afterLoad();    // F2: the forming bar again
  if (!GRID.cell) inv("chart_state", { symbol: st.symbol, timeframe: st.timeframe }).catch(() => {});
  return { symbol: st.symbol, timeframe: st.timeframe, bars: b.t.length, chart_type: st.ctype,
           indicators: [...st.inds], fetch_ms: t1 - t0, total_ms: t2 - t0 };
}
// Which GPU WebKit renders with (proof 0C, Q3: recorded, not forced). The chart draws with canvas 2D; this asks a
// throwaway WebGL context for the driver's renderer string, then releases it.
const glInfo = (() => {
  try {
    const gl = document.createElement("canvas").getContext("webgl");
    if (!gl) return { gl: "unavailable" };
    const x = gl.getExtension("WEBGL_debug_renderer_info");
    const out = { gl_vendor: gl.getParameter(x ? x.UNMASKED_VENDOR_WEBGL : gl.VENDOR),
                  gl_renderer: gl.getParameter(x ? x.UNMASKED_RENDERER_WEBGL : gl.RENDERER) };
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return out;
  } catch (e) { return { gl: "error: " + e }; }
})();
const reload = () => load().then((r) => report({ kind: "first_chart", ...r, ...glInfo, device_pixel_ratio: devicePixelRatio,
                                                 viewport: [innerWidth, innerHeight] }))
  .catch((e) => status("error: " + e));

// ---------------------------------------------------------------- legend
const fmt = (x) => (x === undefined || x === null ? "–" : Math.abs(x) >= 1000 ? x.toFixed(2) : x.toPrecision(5).replace(/\.?0+$/, ""));
const fmtVol = (v) => (v >= 1e6 ? (v / 1e6).toFixed(2) + "M" : v >= 1e3 ? (v / 1e3).toFixed(1) + "K" : String(v));
let legendOnLast = true;
function updateLegend(param) {
  if (!bars) return;
  let i = bars.t.length - 1;
  if (param && param.time !== undefined) {
    const j = bisect(vt, param.time);                 // the library's times are view times (D6)
    if (j >= 0) i = j;
  }
  legendOnLast = i === bars.t.length - 1;
  const o = bars.o[i], h = bars.h[i], l = bars.l[i], c = bars.c[i], prev = i > 0 ? bars.c[i - 1] : o;
  const chg = c - prev, pct = (100 * chg) / prev, cls = chg >= 0 ? "up" : "down";
  const ind = indSeries.filter((s) => s.line !== "hist").map((s) => {   // vdelta's histogram is listed: it carries the value
    if (s.id === "equity") return `<span class="k">Equity</span><span class="ind">${fmt(equityAt(bars.t[i]))}</span>`;
    const iv = indData && indData.indicators.find((x) => x.id === s.id);
    const v = iv ? iv.lines[s.line][i] : null;
    const [kind, ...params] = s.id.split(":");
    const label = IND_NAMES[kind] || (s.line === kind ? `${kind.toUpperCase()} ${params.join(",")}`.trim()
      : `${kind.toUpperCase()} ${s.line}`);
    return `<span class="k">${esc(label)}</span><span class="ind">${fmt(v)}</span>`;
  }).join("");
  const ha = st.ctype === "ha" ? " · HA" : "";
  const zone = TZ.isUtc(viewZone()) ? "" : ` · ${TZ.abbr(tzName, bars.t[i])}`;       // D6
  const left = i === bars.t.length - 1 ? countdownLeft() : null;
  const sl = SESS.label(i);                            // D5: the bar's session in words
  $("legend").innerHTML =
    `<span class="sym">${esc(st.symbol)} · ${esc(st.timeframe)}${ha}${esc(zone)}</span>` +
    `<span class="k">O</span><span class="${cls}">${fmt(o)}</span><span class="k">H</span><span class="${cls}">${fmt(h)}</span>` +
    `<span class="k">L</span><span class="${cls}">${fmt(l)}</span><span class="k">C</span><span class="${cls}">${fmt(c)}</span>` +
    `<span class="${cls}"> ${chg >= 0 ? "+" : ""}${fmt(chg)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%)</span>` +
    `<span class="k">Vol</span><span>${fmtVol(bars.v[i])}</span>` +
    (left === null ? "" : `<span class="k">Closes in</span><span class="cd">${fmtLeft(left)}</span>`) +
    (sl ? `<span class="k">Session</span><span class="sess">${sl}</span>` : "") + `<br>${ind}`;
}

// Draft issue D6: countdown to the bar's close. There is no live feed, so it runs against the wall clock and the
// timeframe: shown (in the legend on the last bar, and as a label on the price axis at the last close) only while
// the last bar's period [t, t + timeframe) holds now, and gone once the bar's time is up. On fixtures, which end
// 2026-12-01, it stays hidden; the browser test sets the page's clock inside the last bar to see it.
const nowSec = () => (replayEnd !== null && typeof REPLAY !== "undefined" ? REPLAY.clock() : Date.now() / 1000);   // F2: replay clock
let cdLine = null;
function countdownLeft() {
  if (!bars || !bars.t.length) return null;
  const start = bars.t[bars.t.length - 1], end = start + (TF_SECONDS[st.timeframe] || 0), now = nowSec();
  return now >= start && now < end ? Math.max(1, Math.ceil(end - now)) : null;
}
function fmtLeft(s) {
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60, p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(x)}` : `${p(m)}:${p(x)}`;
}
function updateCountdown() {
  const left = countdownLeft();
  if (cdLine && (left === null || cdLine.series !== main)) { try { cdLine.series.removePriceLine(cdLine.line); } catch (e) { /* series gone */ } cdLine = null; }
  const el = $("legend").querySelector(".cd");
  if (left === null) { if (el) updateLegend(null); return; }
  // A second tag beside the last price's, in its colour: the price again and the time left as its title.
  const n = bars.c.length, c = bars.c[n - 1], title = fmtLeft(left), col = c >= bars.o[n - 1] ? UP : DOWN;
  const opts = { price: c, title, axisLabelColor: col, axisLabelTextColor: "#ffffff" };
  if (!cdLine) cdLine = { series: main, line: main.createPriceLine({ ...opts, color: "rgba(0,0,0,0)", lineVisible: false,
                                                                     axisLabelVisible: true, lineWidth: 1 }) };
  else cdLine.line.applyOptions(opts);
  if (el) el.textContent = title; else if (legendOnLast) updateLegend(null);
}
setInterval(updateCountdown, 1000);
// Draft issue D7 (part): the chart from the keyboard. With the chart focused, arrows step a crosshair bar by bar
// (Shift: ten), Home/End jump to the first/last bar on screen, Escape stops; the bar's values are read out through
// a polite live region (the visual legend stays aria-live off so pointer moves are not read).
let kbIndex = null;
function barText(i) {
  const z = viewZone(), d = (TF_SECONDS[st.timeframe] || 0) >= 86400 ? TZ.wall("UTC", bars.t[i]).slice(0, 10)
    : `${TZ.wall(z, bars.t[i])} ${TZ.abbr(z, bars.t[i])}`;                   // D6: in the chart's zone
  const prev = i > 0 ? bars.c[i - 1] : bars.o[i], pct = (100 * (bars.c[i] - prev)) / prev;
  const parts = [`${st.symbol} ${st.timeframe}, ${d}: open ${fmt(bars.o[i])}, high ${fmt(bars.h[i])}, low ${fmt(bars.l[i])}, ` +
                 `close ${fmt(bars.c[i])}, ${pct >= 0 ? "up" : "down"} ${Math.abs(pct).toFixed(2)} percent, volume ${fmtVol(bars.v[i])}`];
  for (const [label, v] of A11Y.values(i)) parts.push(`${label} ${v}`);
  return parts.join("; ") + ".";
}
function kbMove(i) {
  if (!bars || !bars.t.length) return;
  kbIndex = Math.max(0, Math.min(bars.t.length - 1, i));
  const ts = chart.timeScale(), vr = ts.getVisibleLogicalRange();
  if (vr && (kbIndex < vr.from || kbIndex > vr.to)) {              // keep the bar on screen
    const w = vr.to - vr.from, from = kbIndex < vr.from ? kbIndex - 2 : kbIndex - w + 3;
    ts.setVisibleLogicalRange({ from, to: from + w });
  }
  chart.setCrosshairPosition(bars.c[kbIndex], vt[kbIndex], main);
  updateLegend({ time: vt[kbIndex] });
  A11Y.say(() => (kbIndex === null ? null : barText(kbIndex)));      // D7: throttled, read when the keys settle
}
function kbStop() { kbIndex = null; chart.clearCrosshairPosition(); updateLegend(null); }
$("chart").addEventListener("keydown", (e) => {
  if (e.target !== $("chart") || e.ctrlKey || e.metaKey || e.altKey) return;
  const vr = chart.timeScale().getVisibleLogicalRange();
  const start = kbIndex ?? (vr ? Math.min(bars.t.length - 1, Math.floor(vr.to)) : bars.t.length - 1);
  const step = e.shiftKey ? 10 : 1;
  if (e.key === "ArrowLeft") kbMove(kbIndex === null ? start : start - step);
  else if (e.key === "ArrowRight") kbMove(kbIndex === null ? start : start + step);
  else if (e.key === "Home" && vr) kbMove(Math.ceil(vr.from));
  else if (e.key === "End" && vr) kbMove(Math.floor(vr.to));
  else if (e.key === "Escape" && kbIndex !== null) { kbStop(); e.stopPropagation(); }
  else if ((e.key === "+" || e.key === "=" || e.key === "-") && vr) A11Y.zoom(vr, e.key === "-" ? 1.25 : 0.8);
  else if ((e.key === "PageUp" || e.key === "PageDown") && vr) A11Y.scroll(vr, e.key === "PageUp" ? -0.5 : 0.5);
  else return;
  e.preventDefault();
});
$("chart").addEventListener("blur", () => { if (kbIndex !== null) kbStop(); });

// Draft issue D7: a chart accessibility layer, in the spirit of the Lightweight Charts accessibility plugin (not
// vendored: it is a separate npm package, and this page needs the D6 zone and the D2 merged candles handled).
// - #chartdesc (the chart's aria-describedby, read when it takes focus): symbol, timeframe, chart type, zone, the
//   bars on screen and their range, the last close on screen and its change, high and low, indicators, compare.
// - #chartdata: the bars on screen as a table (Tab from the chart; hidden visually until it has focus). Up to
//   ROWS bars one row each; more are grouped into ROWS rows of consecutive real bars (first open, highest high,
//   lowest low, last close, total volume, indicators at the group's last bar). Both read `bars`, the service's
//   bars, never main.data() (merged per bucket when zoomed out), and give times in the chart's zone.
// - say(): the one writer of the polite #announce region. A message is written once input pauses (150 ms), and
//   at most once a second while it does not, so held arrow keys, zoom keys and range changes cannot flood it.
//   Pointer pans and zooms update the description and the table (after 400 ms quiet) but announce nothing.
const A11Y = (() => {
  const ROWS = 100, QUIET = 150, GAP = 1000, SETTLE = 400;
  const SPOKEN = { ema: "EMA", sma: "SMA", wma: "WMA", bb: "Bollinger", rsi: "RSI", macd: "MACD", atr: "ATR", rmi: "RMI",
                   vwap: "VWAP", vdelta: "volume delta", vdelta_est: "volume delta estimate", cvd: "cumulative delta",
                   cvd_est: "cumulative delta estimate", stoch: "stochastic", vma: "volume MA" };
  const CTYPES = { candles: "candles", hollow: "hollow candles", ha: "Heikin Ashi candles", bars: "OHLC bars", line: "line", area: "area" };
  const TFS = { "1m": "1 minute", "5m": "5 minute", "15m": "15 minute", "1h": "1 hour", "1d": "daily" };
  let pend = null, quietT = 0, gapT = 0, lastSaid = -Infinity, settleT = 0, key = "";
  const stats = { said: 0, built: 0 };
  function flush() {
    clearTimeout(quietT); clearTimeout(gapT); quietT = gapT = 0;
    const f = pend; pend = null; if (!f) return;
    const text = typeof f === "function" ? f() : f;
    if (!text) return;
    $("announce").textContent = text; lastSaid = performance.now(); stats.said++;
  }
  function say(text) {                     // text, or a function giving it when it is read (the latest state)
    pend = text;
    clearTimeout(quietT); quietT = setTimeout(flush, QUIET);
    if (!gapT) gapT = setTimeout(flush, Math.max(QUIET, GAP - (performance.now() - lastSaid)));
  }
  const daily = () => (TF_SECONDS[st.timeframe] || 0) >= 86400;
  const when = (t) => (daily() ? TZ.wall("UTC", t).slice(0, 10) : TZ.wall(viewZone(), t));
  const zoneText = () => (daily() ? "dated by day" : `times in ${TZ.isUtc(viewZone()) ? "UTC" : TZ.resolve(tzName).replace(/_/g, " ")}` +
                          (bars && bars.t.length && !TZ.isUtc(viewZone()) ? ` (${TZ.abbr(tzName, bars.t[bars.t.length - 1])})` : ""));
  function label(s) {
    if (s.id === "equity") return "closed equity";
    const [kind, ...params] = s.id.split(":");
    return `${SPOKEN[kind] || kind.toUpperCase()}${params.length ? " " + params.join(", ") : ""}${s.line !== s.kind && s.line !== kind ? " " + s.line : ""}`;
  }
  function values(i) {                     // [label, formatted value] for every indicator line and compared symbol at bar i
    const out = [];
    for (const s of indSeries) {
      let v = null;
      if (s.id === "equity") v = equityAt(bars.t[i]);
      else { const iv = indData && indData.indicators.find((x) => x.id === s.id); v = iv && iv.lines[s.line] ? iv.lines[s.line][i] : null; }
      if (v !== null && v !== undefined) out.push([label(s), fmt(v)]);
    }
    for (const x of cmpSeries) {
      const j = firstAtOrAfter(x.full, bars.t[i]);
      if (j < x.full.length && x.full[j].time === bars.t[i]) out.push([x.sym, fmt(x.full[j].value)]);
    }
    return out;
  }
  function onScreen() {
    const n = bars ? bars.t.length : 0, r = n ? chart.timeScale().getVisibleLogicalRange() : null;
    if (!r) return null;
    const a = Math.max(0, Math.ceil(r.from)), b = Math.min(n - 1, Math.floor(r.to));
    return a <= b ? [a, b] : null;
  }
  function rangeText(a, b) { return `${b - a + 1} bars on screen, from ${when(bars.t[a])} to ${when(bars.t[b])}`; }
  function describe() {
    const v = onScreen();
    if (!v) return `${st.symbol} ${TFS[st.timeframe] || st.timeframe} chart, no bars on screen.`;
    const [a, b] = v;
    let hi = -Infinity, lo = Infinity;
    for (let i = a; i <= b; i++) { if (bars.h[i] > hi) hi = bars.h[i]; if (bars.l[i] < lo) lo = bars.l[i]; }
    const pct = (100 * (bars.c[b] - bars.o[a])) / bars.o[a];
    const inds = [...new Set(indSeries.map((s) => label({ ...s, line: s.kind })))];
    return `${st.symbol} ${TFS[st.timeframe] || st.timeframe} ${CTYPES[st.ctype] || st.ctype} chart, ${zoneText()}. ` +
      `${rangeText(a, b)}. Last close on screen ${fmt(bars.c[b])}, ${pct >= 0 ? "up" : "down"} ${Math.abs(pct).toFixed(2)} percent ` +
      `from the first open on screen; high ${fmt(hi)}, low ${fmt(lo)}.` +
      (inds.length ? ` Indicators: ${inds.join(", ")}.` : "") +
      (cmpSeries.length ? ` Compared with ${cmpSeries.map((x) => x.sym).join(", ")}.` : "");
  }
  const cell = (tag, text, scope) => { const c = document.createElement(tag); c.textContent = text; if (scope) c.scope = scope; return c; };
  function table() {
    const v = onScreen(), head = $("bartable").tHead, body = $("bartable").tBodies[0];
    const k = v ? Math.ceil((v[1] - v[0] + 1) / ROWS) : 1;
    const cols = v ? values(v[1]).map(([l]) => l) : [];
    $("bartablecap").textContent = !v ? "No bars on screen" : `${st.symbol} ${st.timeframe}, ${rangeText(v[0], v[1])}, ${zoneText()}.` +
      (k > 1 ? ` One row per ${k} bars: first open, highest high, lowest low, last close, total volume; indicators at the last bar of the row.` : "");
    const hr = document.createElement("tr");
    for (const h of [k > 1 ? "Bars" : "Time", "Open", "High", "Low", "Close", "Change %", "Volume", ...cols]) hr.append(cell("th", h, "col"));
    head.replaceChildren(hr);
    const rows = [];
    if (v) for (let s = v[0]; s <= v[1]; s += k) {
      const e = Math.min(v[1], s + k - 1);
      let h = -Infinity, l = Infinity, vol = 0;
      for (let i = s; i <= e; i++) { if (bars.h[i] > h) h = bars.h[i]; if (bars.l[i] < l) l = bars.l[i]; vol += bars.v[i]; }
      const prev = s > 0 ? bars.c[s - 1] : bars.o[s], pct = (100 * (bars.c[e] - prev)) / prev;
      const tr = document.createElement("tr");
      tr.append(cell("th", s === e ? when(bars.t[s]) : `${when(bars.t[s])} to ${when(bars.t[e])}`, "row"));
      for (const x of [fmt(bars.o[s]), fmt(h), fmt(l), fmt(bars.c[e]), `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}`, fmtVol(vol)]) tr.append(cell("td", x));
      const iv = new Map(values(e));
      for (const c of cols) tr.append(cell("td", iv.get(c) ?? "–"));
      rows.push(tr);
    }
    body.replaceChildren(...rows);
    stats.built++;
  }
  function refresh() {                     // now: the description and, if what is on screen changed, the table
    clearTimeout(settleT); settleT = 0;
    if (!bars) return;
    const v = onScreen();
    $("charttitle").textContent = `${st.symbol} ${st.timeframe} chart`;
    $("chartdesc").textContent = describe();
    const k = JSON.stringify([v, st.symbol, st.timeframe, tzName, indSeries.length, cmpSeries.length, indData && indData.t.length, bars.t.length]);
    if (k !== key || !$("bartable").tBodies[0].rows.length) { key = k; table(); }
  }
  const later = () => { clearTimeout(settleT); settleT = setTimeout(refresh, SETTLE); };
  chart.timeScale().subscribeVisibleLogicalRangeChange(later);
  // keyboard zoom (about the right edge, like the wheel with the chart scrolled to the end) and scroll, read out
  function zoom(vr, f) {
    const w = Math.max(5, (vr.to - vr.from) * f);
    chart.timeScale().setVisibleLogicalRange({ from: vr.to - w, to: vr.to });
    sayRange();
  }
  function scroll(vr, f) {
    const d = (vr.to - vr.from) * f;
    chart.timeScale().setVisibleLogicalRange({ from: vr.from + d, to: vr.to + d });
    sayRange();
  }
  function sayRange() { say(() => { refresh(); const v = onScreen(); return v ? rangeText(v[0], v[1]) + "." : "No bars on screen."; }); }
  $("chartdata").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); $("chart").focus(); } });
  // the library's own table and canvases say nothing to assistive technology: hide them, the layer above speaks
  const lib = $("chart").querySelector(".tv-lightweight-charts"); if (lib) lib.setAttribute("aria-hidden", "true");
  return Object.freeze({ say, values, describe, refresh, later, zoom, scroll, sayRange, stats, ROWS });
})();

function bisect(ts, t) {
  let lo = 0, hi = ts.length - 1;
  while (lo <= hi) {
    const m = (lo + hi) >> 1;
    if (ts[m] === t) return m;
    if (ts[m] < t) lo = m + 1; else hi = m - 1;
  }
  return -1;
}
chart.subscribeCrosshairMove(updateLegend);

// Crosshair sync (draft issue E1): every window on the same symbol shows the crosshair at the same time, whatever
// its timeframe (at the bar containing that time). Windows of one app share an origin, so a BroadcastChannel
// carries it; nothing goes through the service. Only moves made by this window's pointer are sent (a position
// set from another window is never echoed back), and a window that is being pointed at ignores the others.
// Per chart (workspace state `sync`): crosshair on or off, and a link group. Charts in a group follow each other
// on any symbol; unlinked charts follow unlinked charts on the same symbol. A chart in a group ignores the rest.
const xhFollows = (m) => st.sync.crosshair && (m.link || null) === st.sync.link && (st.sync.link !== null || m.symbol === st.symbol);
const XH = typeof BroadcastChannel === "function" ? new BroadcastChannel("clipper-crosshair") : null;
const XH_ID = Math.random().toString(36).slice(2);
const TF_SECONDS = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400 };
let xhApplying = false, xhLocalUntil = 0, xhShown = null;   // xhShown: bar time shown from another window
function floorIndex(ts, t) {                       // last index with ts[i] <= t, or -1
  let lo = 0, hi = ts.length - 1, r = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (ts[m] <= t) { r = m; lo = m + 1; } else hi = m - 1; }
  return r;
}
chart.subscribeCrosshairMove((param) => {
  if (!XH || xhApplying || !st.sync.crosshair || !param.sourceEvent && param.time !== undefined) return;
  if (param.time !== undefined) xhLocalUntil = performance.now() + 250;
  XH.postMessage({ from: XH_ID, symbol: st.symbol, link: st.sync.link, time: param.time === undefined ? null : U(param.time) });   // UTC
});
if (XH) XH.onmessage = ({ data: m }) => {
  if (!m || m.from === XH_ID || !xhFollows(m) || !bars || performance.now() < xhLocalUntil) return;
  xhApplying = true;
  try {
    const j = m.time === null ? -1 : floorIndex(bars.t, m.time);
    if (j < 0 || (j === bars.t.length - 1 && m.time >= bars.t[j] + TF_SECONDS[st.timeframe])) {
      chart.clearCrosshairPosition(); xhShown = null;
    } else { chart.setCrosshairPosition(bars.c[j], vt[j], main); xhShown = bars.t[j]; }
  } finally { xhApplying = false; }
};

// Draft issue E1 (rest): time sync. With Sync time on (per chart, in its workspace state; off by default), scrolling or
// zooming a chart moves every other chart with Sync time on in the same link group (unlinked charts are one group)
// to the same time range, on any symbol or timeframe. Only changes a person makes (pointer, wheel or keys on the
// chart in the last half second) are sent, so applying one never echoes back; sends are one per frame.
const TS = typeof BroadcastChannel === "function" ? new BroadcastChannel("clipper-timesync") : null;
let tsApplying = false, tsUserUntil = 0, tsFrame = 0;
function timeAt(l) {                               // time at a (fractional) logical index, extrapolated past the ends
  const t = bars.t, n = t.length, step = TF_SECONDS[st.timeframe];
  if (l <= 0) return t[0] + l * step;
  if (l >= n - 1) return t[n - 1] + (l - (n - 1)) * step;
  const i = Math.floor(l); return t[i] + (l - i) * (t[i + 1] - t[i]);
}
function logicalAt(x) {                            // the inverse of timeAt
  const t = bars.t, n = t.length, step = TF_SECONDS[st.timeframe];
  if (x <= t[0]) return (x - t[0]) / step;
  if (x >= t[n - 1]) return n - 1 + (x - t[n - 1]) / step;
  const i = floorIndex(t, x); return i + (x - t[i]) / (t[i + 1] - t[i]);
}
for (const ev of ["pointerdown", "pointermove", "wheel", "keydown"])
  $("chart").addEventListener(ev, (e) => { if (ev !== "pointermove" || e.buttons) tsUserUntil = performance.now() + 500; },
                              { capture: true, passive: true });
chart.timeScale().subscribeVisibleLogicalRangeChange((r) => {
  if (!TS || !st.sync.time || tsApplying || !r || !bars || performance.now() > tsUserUntil || tsFrame) return;
  tsFrame = requestAnimationFrame(() => {
    tsFrame = 0;
    const v = chart.timeScale().getVisibleLogicalRange(); if (!v) return;
    TS.postMessage({ from: XH_ID, link: st.sync.link, from_t: timeAt(v.from), to_t: timeAt(v.to) });
  });
});
if (TS) TS.onmessage = ({ data: m }) => {
  if (!st.sync.time || !m || m.from === XH_ID || (m.link || null) !== st.sync.link || !bars
      || performance.now() < tsUserUntil) return;
  tsApplying = true;
  try { chart.timeScale().setVisibleLogicalRange({ from: logicalAt(m.from_t), to: logicalAt(m.to_t) }); }
  finally { setTimeout(() => { tsApplying = false; }, 0); }
};
// One sync setting changed from this window (the keys given; the service keeps the others, so a retry on a
// conflict sends the same keys again without undoing another window's or an agent's change to a different key).
function setSync(part) {
  st.sync = { ...st.sync, ...part }; syncSyncControls(); xhForget();
  push({ sync: part }, () => ({ sync: part }));
  status(`sync: ${st.sync.link ? "link " + st.sync.link : "not linked"} · crosshair ${st.sync.crosshair ? "on" : "off"}` +
         ` · time ${st.sync.time ? "on" : "off"}`);
}
function xhForget() {             // a crosshair shown from another window may no longer be one this chart follows
  if (xhShown !== null) { chart.clearCrosshairPosition(); xhShown = null; }
}
function syncSyncControls() {
  if (!$("timesync")) return;
  $("timesync").setAttribute("aria-pressed", String(st.sync.time));
  $("xhsync").setAttribute("aria-pressed", String(st.sync.crosshair));
  const sel = $("synclink"), v = st.sync.link || "";
  if (![...sel.options].some((o) => o.value === v)) sel.add(new Option(`Link ${v}`, v));   // a group set by an agent
  sel.value = v;
}
// Before E1 settled, Sync time was a per-browser preference: carry a "1" over to the first chart opened, once.
function migrateTimeSyncPref() {
  if (localStorage.getItem("clipper.timesync") === null) return;
  const was = localStorage.getItem("clipper.timesync") === "1";
  localStorage.removeItem("clipper.timesync");
  if (was && !st.sync.time) { setSync({ time: true }); status("Sync time is now kept per chart (turned on for this one)"); }
}

// ---------------------------------------------------------------- view: scale, ranges, go-to date
function setAuto(on) {
  chart.priceScale("right").applyOptions({ autoScale: on });
  $("auto").setAttribute("aria-pressed", String(on));
}
function showDays(days) {
  if (!bars) return;
  const last = bars.t[bars.t.length - 1], first = bars.t[0];
  if (!days) { chart.timeScale().fitContent(); return; }
  const from = last - days * 86400;
  if (from < first) status(`only ${((last - first) / 86400).toFixed(1)} days loaded; load more bars for ${days}D`);
  chart.timeScale().setVisibleRange({ from: V(Math.max(first, from)), to: V(last) });
  setAuto(true);
}
function gotoDate(iso) {
  if (!bars || !iso) return;
  // D6: midnight of that date in the chart's zone (as a view time: the wall clock read as UTC)
  const v = Date.parse(iso + "T00:00:00Z") / 1000, t = TZ.fromWall(viewZone(), v), first = bars.t[0], last = bars.t[bars.t.length - 1];
  if (t < first || t > last) {
    status(`${iso} is outside the loaded range (${wallTime(first).slice(0, 10)} – ${wallTime(last).slice(0, 10)})`);
    return;
  }
  const r = chart.timeScale().getVisibleRange();
  const half = r ? (r.to - r.from) / 2 : 43200;
  chart.timeScale().setVisibleRange({ from: Math.max(vt[0], v - half), to: Math.min(vt[vt.length - 1], v + half) });
}

// ---------------------------------------------------------------- screenshot
function screenshot() {
  const canvas = chart.takeScreenshot();
  canvas.toBlob((blob) => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `clipper-${st.symbol}-${st.timeframe}-${new Date().toISOString().replace(/[:.]/g, "-")}.png`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    status("screenshot saved");
  });
}

// ---------------------------------------------------------------- FPS meter (always on)
let frames = 0, last = performance.now();
(function meter(now) {
  frames++;
  if (now - last >= 500) { $("fps").textContent = `${Math.round(frames * 1000 / (now - last))} FPS`; frames = 0; last = now; }
  requestAnimationFrame(meter);
})(performance.now());

// ---------------------------------------------------------------- scripted pan/zoom (overview §10: 30 s gesture)
function quantile(sorted, p) { return sorted[Math.min(sorted.length - 1, Math.max(0, Math.floor(p * (sorted.length - 1))))]; }

async function panZoomBenchmark(seconds, visible) {
  const ts = chart.timeScale();
  const total = loadedBars;
  const dts = [], shown = [];
  const start = performance.now();
  let prev = start;
  for (;;) {
    const now = await frame();
    const el = (now - start) / 1000;
    if (el >= seconds) break;
    dts.push(now - prev); prev = now;
    const width = visible * (1 + 0.2 * Math.sin(2 * Math.PI * el / 6));            // zoom ±20% around `visible`
    const centre = visible / 2 + (total - visible) * (0.5 - 0.5 * Math.cos(2 * Math.PI * el / 15)); // pan across
    ts.setVisibleLogicalRange({ from: centre - width / 2, to: centre + width / 2 });
    const r = ts.getVisibleLogicalRange();
    if (r) shown.push(r.to - r.from);              // what the chart actually shows, after its own clamping
  }
  const elapsed = prev - start;
  // worst 1 s window (frames whose end falls in it): "sustained" means no second drops below the floor
  let t = 0, w = 0, worst = Infinity;
  const ends = []; for (const dt of dts) { t += dt; ends.push(t); }
  for (let lo = 0; lo + 1000 <= elapsed; lo += 250) {
    while (w < ends.length && ends[w] < lo) w++;
    let n = 0; for (let j = w; j < ends.length && ends[j] < lo + 1000; j++) n++;
    worst = Math.min(worst, n);
  }
  const fps = dts.slice(1).map((dt) => 1000 / dt).sort((a, b) => a - b);
  const ms = dts.slice(1).sort((a, b) => a - b);
  ts.fitContent();
  return { kind: "pan_zoom", seconds, elapsed_ms: elapsed, min_1s_fps: Number.isFinite(worst) ? worst : null,
           visible_bars: visible, loaded_bars: total, frames: fps.length,
           shown_bars_median: shown.length ? quantile([...shown].sort((a, b) => a - b), 0.5) : null,
           shown_bars_min: shown.length ? Math.min(...shown) : null, thinning_from_bars_per_px: THIN_FROM,
           median_fps: quantile(fps, 0.5), p5_fps: quantile(fps, 0.05), p1_fps: quantile(fps, 0.01),
           max_frame_ms: ms[ms.length - 1], p99_frame_ms: quantile(ms, 0.99), chart_type: st.ctype,
           indicators: [...st.inds], device_pixel_ratio: window.devicePixelRatio, viewport: [innerWidth, innerHeight] };
}

// ---------------------------------------------------------------- keyboard
// Type a timeframe (1, 5, 15, 60 or 1h, D) then Enter; Esc resets the view; A toggles auto-scale; Alt+S screenshot.
const TF_KEYS = { "1": "1m", "1m": "1m", "5": "5m", "5m": "5m", "15": "15m", "15m": "15m", "60": "1h", "1h": "1h",
                  "h": "1h", "d": "1d", "1d": "1d" };
let typed = "";
function prompt(text) { const p = $("tfprompt"); p.hidden = !text; p.textContent = text; }
document.addEventListener("keydown", (e) => {
  const menu = e.key === "Escape" && e.target.closest && e.target.closest("details[open]");
  if (menu) { menu.open = false; menu.querySelector("summary").focus(); e.preventDefault(); return; }   // D7
  if (e.target.closest("select, input, summary") && e.key !== "Escape") return;
  if (e.altKey && e.key.toLowerCase() === "s") { e.preventDefault(); screenshot(); return; }
  if (e.altKey && e.key.toLowerCase() === "b") { e.preventDefault(); SESS.set(!SESS.on()); return; }
  if (e.altKey && e.key.toLowerCase() === "l") { e.preventDefault(); applyTheme(theme === "light" ? "dark" : "light"); return; }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "Escape") {
    if (typed) { typed = ""; prompt(""); return; }
    $("indmenu").open = false; chart.timeScale().fitContent(); setAuto(true); return;
  }
  if (e.key === "Enter" && typed) {
    const tf = TF_KEYS[typed.toLowerCase()];
    typed = ""; prompt("");
    if (tf) setTimeframe(tf); else status("unknown timeframe");
    return;
  }
  if (e.key === "Backspace" && typed) { typed = typed.slice(0, -1); prompt(typed); return; }
  if (/^[0-9hmdHMD]$/.test(e.key) && (typed || /[0-9dD]/.test(e.key))) { typed += e.key; prompt(typed); return; }
  if (!typed && (e.key === "a" || e.key === "A")) setAuto($("auto").getAttribute("aria-pressed") !== "true");
});

// ---------------------------------------------------------------- workspace (0D prototype)
// The service holds this chart's state of record (symbol, timeframe, chart type, indicators) with a revision.
// The page loads it, sends its own changes with the revision it expects, and follows the change log from its
// snapshot cursor, so changes made elsewhere (CLI, an agent over MCP, another window) show up here.
const cid = GRID.cell || (chartId ? `chart-${chartId}` : "main");   // the shell's window label (E3: or a grid cell's chart)
let rev = 0, cursor = 0;
const wsPath = `/v1/workspace/charts/${encodeURIComponent(cid)}`;

// D37: indicators with any parameters. An id without a preset checkbox gets one in #custominds, so every active
// indicator can be turned off from the menu; the service validates and canonicalises ids (e.g. rmi -> rmi:14:5).
function syncCustomIndicators() {
  const preset = new Set([...$("inds").querySelectorAll("input[value]")].filter((cb) => !cb.closest("#custominds")).map((cb) => cb.value));
  const box = $("custominds");
  for (const lb of [...box.children]) if (!st.inds.has(lb.dataset.id)) lb.remove();
  for (const id of st.inds) {
    if (preset.has(id) || box.querySelector(`label[data-id="${CSS.escape(id)}"]`)) continue;
    const lb = document.createElement("label"); lb.dataset.id = id;
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.value = id; cb.checked = true;
    const [kind, ...params] = id.split(":");
    lb.append(cb, ` ${kind.toUpperCase()} ${params.join(", ")}`);
    box.append(lb);
  }
}
function syncControls() {
  $("symbol").value = st.symbol;
  for (const b of $("tfs").children) b.classList.toggle("on", b.dataset.tf === st.timeframe);
  syncCustomIndicators();
  syncStyleRows();
  for (const cb of $("inds").querySelectorAll("input[value]")) cb.checked = st.inds.has(cb.value);
  $("ctype").value = st.ctype;
  syncZoneSelect();
}
// B4: one row per active indicator: first line's colour, width, hide. Changes go to the service as the chart's
// whole style map (same revision rules as any chart change), so other windows and agents see them.
function syncStyleRows() {
  const box = $("indstyles");
  const want = [...st.inds];
  if (box.dataset.ids === JSON.stringify(want) + JSON.stringify(st.styles)) return;
  box.dataset.ids = JSON.stringify(want) + JSON.stringify(st.styles);
  box.replaceChildren();
  if (!want.length) { box.textContent = "No indicators."; return; }
  for (const id of want) {
    const sty = st.styles[id] || {};
    const row = document.createElement("div"); row.className = "row"; row.dataset.id = id;
    const [kind, ...params] = id.split(":");
    const name = document.createElement("span"); name.textContent = `${kind.toUpperCase()} ${params.join(", ")}`;
    const col = document.createElement("input"); col.type = "color"; col.dataset.f = "color";
    col.value = ((sty.colors || [])[0] || (IND_STYLE[id] || ["#d1d4dc"])[0]).slice(0, 7);
    col.setAttribute("aria-label", `${name.textContent} colour`);
    const wd = document.createElement("select"); wd.dataset.f = "width"; wd.setAttribute("aria-label", `${name.textContent} width`);
    for (const w of [1, 1.5, 2, 3, 4]) wd.add(new Option(`${w}px`, w, false, (sty.width || 1.5) === w));
    const hide = document.createElement("label");
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.dataset.f = "hidden"; cb.checked = !!sty.hidden;
    hide.append(cb, " hide");
    row.append(name, col, wd, hide);
    box.append(row);
  }
}
function styleChanged(e) {
  const row = e.target.closest(".row"); if (!row) return;
  const id = row.dataset.id, cur = { ...(st.styles[id] || {}) };
  if (e.target.dataset.f === "color") cur.colors = [e.target.value, ...((cur.colors || []).slice(1))];
  if (e.target.dataset.f === "width") cur.width = +e.target.value;
  if (e.target.dataset.f === "hidden") cur.hidden = e.target.checked;
  st.styles = { ...st.styles, [id]: cur };
  push({ styles: st.styles }, (latest) => ({ styles: { ...(latest.styles || {}), [id]: cur } }));
  drawIndicators(); updateLegend(null);
}
function sameSet(a, b) { return a.size === b.size && [...a].every((x) => b.has(x)); }

// Apply a state from the service; redraw only what changed. A snapshot from the change feed is skipped while this
// window has changes in flight: it can predate them and would undo them here (a style set a moment ago, found by
// the browser test). Nothing is lost: if another window's change came first, ours is refused as a conflict and the
// service's state is applied with force; if ours came first, later changes arrive on the feed as usual.
async function applyState(w, quiet, force = false) {
  if (GRID.active) { rev = w.revision; GRID.update(w.grid); return; }   // E3: this window shows a grid of cells
  GRID.stateChanged(cid, w);
  if (!force && pendingPushes > 0) { skippedState = true; return; }
  const inds = new Set(w.indicators);
  const needBars = w.symbol !== st.symbol || w.timeframe !== st.timeframe || (w.chart_type === "ha") !== (st.ctype === "ha");
  const typeChanged = w.chart_type !== st.ctype;
  const indsChanged = !sameSet(inds, st.inds);
  const stylesChanged = JSON.stringify(w.styles || {}) !== JSON.stringify(st.styles);
  const compareChanged = JSON.stringify(w.compare || []) !== JSON.stringify(st.compare);
  const zoneChanged = (w.timezone || "UTC") !== tzName;
  tzName = w.timezone || "UTC";
  st.symbol = w.symbol; st.timeframe = w.timeframe; st.ctype = w.chart_type; st.inds = inds; rev = w.revision;
  st.styles = w.styles || {}; st.compare = w.compare || [];
  const syncChanged = JSON.stringify({ ...st.sync, ...(w.sync || {}) }) !== JSON.stringify(st.sync);
  st.sync = { ...st.sync, ...(w.sync || {}) };
  SESS.apply(w.sessions);
  syncControls(); syncCompareList(); syncSyncControls();
  if (syncChanged) xhForget();
  if (typeChanged) makeMain();
  if (needBars) await reload();
  else {
    if (typeChanged) { setMainData(); }
    if (indsChanged) { await fetchIndicators(); drawIndicators(); }
    else if (stylesChanged) drawIndicators();
    if (compareChanged) await drawCompare();
    if (zoneChanged) await applyZone();
    updateLegend(null);
  }
  if (!quiet) status(`${w.symbol} ${w.timeframe} · ${w.chart_type} · set by ${w.updated_by}`);
}

// Send a change made in this window; on a conflict the service's state wins and is applied here.
let pushChain = Promise.resolve(), pendingPushes = 0, skippedState = false;
// rebase(current state) -> fields: on a conflict, this window's one edit made again on the latest state (a style for
// one indicator, one compare symbol added or removed, one indicator toggled). Without it a change holding only
// whole values (symbol, timeframe, chart type, a template) is sent again as it is; a change holding a collection
// (styles, compare, indicators) is not retried, because sending its whole map or list again would undo a
// concurrent change to another item: the service's state wins, as before.
const WHOLE = new Set(["symbol", "timeframe", "chart_type", "timezone"]);
function push(fields, rebase = null) {   // one at a time, so this window's quick changes never conflict with each other
  pendingPushes++;
  pushChain = pushChain.then(async () => {
    try {
      let r = await api(wsPath, { expected_revision: rev, ...fields }, [409]);
      if (r.status === 409) {
        // Another window or an agent changed the chart first. Show their state, then make this window's change
        // once more on top of it: a person's click should not be lost to a race (the service still refuses stale
        // writes; this is the page choosing to re-apply its own change). A second conflict gives up.
        const cur = r.body.current;
        const again = rebase ? rebase(cur) : Object.keys(fields).every((k) => WHOLE.has(k)) ? fields : null;
        if (!again) { status("changed elsewhere; showing the latest"); await applyState(cur, false, true); return; }
        r = await api(wsPath, { expected_revision: cur.revision, ...again }, [409]);
        if (r.status === 409) { status("changed elsewhere; showing the latest"); await applyState(r.body.current, false, true); return; }
        // Theirs and ours, as the service now holds it; if newer changes from this window are queued behind this
        // one, only the revision is taken (adopting this older state would undo them here until they land).
        if (pendingPushes === 1) await applyState(r.body, true, true); else rev = r.body.revision;
        status("changed elsewhere; your change was applied on top");
        return;
      }
      rev = r.body.revision;
      // The service's canonical ids (e.g. macd -> macd:12:26:9) replace ours only if the set is still the one this
      // change sent: after a quicker second change, adopting this reply would undo it (D37 browser test).
      const canon = new Set(r.body.indicators);
      if (fields.indicators && sameSet(new Set(fields.indicators), st.inds) && !sameSet(canon, st.inds)) {
        st.inds = canon; syncControls();
      }
    } catch (e) { status("workspace: " + e); }
    finally { pendingPushes--; }
    // A feed snapshot skipped meanwhile may hold a change made after ours: read the state once more.
    if (!pendingPushes && skippedState) {
      skippedState = false;
      try { const snap = await api(wsPath); if (snap.state.revision > rev) await applyState(snap.state); }
      catch (e) { status("workspace: " + e); }
    }
  });
  return pushChain;
}

let followAbort = null;
async function follow() {
  for (;;) {
    try {
      followAbort = new AbortController();
      const sym = st.symbol;
      const r = await api(`/v1/workspace/changes?after=${cursor}&chart=${encodeURIComponent(cid)}` +
                          `&drawings_for=${encodeURIComponent(sym)}${arranger ? "&layouts_too=1" : ""}&wait=25`,
                          undefined, undefined, followAbort.signal);
      cursor = r.cursor;
      for (const ch of r.changes)                    // E2: a layout was applied: make the windows match
        if (arranger && ch.chart_id === "layouts" && ch.changed.applied)
          await arrangeWindows(ch.changed.windows).catch((e) => status("layout windows: " + e));
      if (r.changes.some((c) => c.chart_id === DRAW.key(sym)) && sym === st.symbol) await DRAW.load(sym);
      if (r.changes.some((c) => c.chart_id === cid && c.revision > rev)) {
        const snap = await api(wsPath);
        cursor = Math.max(cursor, snap.cursor);
        if (snap.state.revision > rev) await applyState(snap.state);
      }
    } catch (e) {
      if (e.name === "AbortError") continue;          // a deliberate reconnect: poll again at once from the cursor
      status("following paused: " + e);
      await new Promise((res) => setTimeout(res, 2000));
    }
  }
}

// D6: the chart's time zone. Changing it re-hands every series to the library in the new view times; the visible
// bars stay the same (the library's range is in bar indices, which a zone does not change).
function syncZoneSelect() {
  const sel = $("tz");
  if (![...sel.options].some((o) => o.value === tzName)) sel.add(new Option(TZ.label(tzName), tzName));
  sel.value = tzName;
  sel.title = `Times in ${tzName === "local" ? "this browser's zone, " + TZ.localZone() : tzName} (kept in the chart's state)`;
}
async function applyZone() {
  if (!bars) return;
  const r = chart.timeScale().getVisibleLogicalRange();
  setMainData(); drawIndicators(); await drawCompare();
  if (r) chart.timeScale().setVisibleLogicalRange(r);
  DRAW.load(st.symbol).catch((e) => status("drawings: " + e));   // its list shows times in the zone
  updateLegend(null); updateCountdown();
}
function setZone(z) {
  if (z === tzName) return;
  tzName = z; syncZoneSelect();
  applyZone().catch((e) => status("time zone: " + e));
  push({ timezone: z });
  status(`times in ${TZ.label(z)}`);
}

// ---------------------------------------------------------------- UI wiring
function setTimeframe(tf) {
  if (tf === st.timeframe) return;
  st.timeframe = tf;
  syncControls();
  reload();
  push({ timeframe: tf });
}
async function main_() {
  DRAW.init();
  const cat = await api("/v1/fixtures");
  for (const s of cat.symbols) { $("symbol").add(new Option(s, s)); $("cmpsym").add(new Option(s, s)); }
  for (const [k, v] of Object.entries(cat.indicators || {}))
    $("addkind").add(new Option(`${k.toUpperCase()}${v.defaults.length ? " (" + v.defaults.join(", ") + ")" : ""}`, k));
  $("addkind").addEventListener("change", () => {
    const d = (cat.indicators[$("addkind").value] || {}).defaults || [];
    $("addparams").value = d.join(":"); $("addparams").disabled = !d.length;
  });
  $("addkind").dispatchEvent(new Event("change"));
  $("addind").addEventListener("click", async () => {
    const kind = $("addkind").value, raw = $("addparams").value.trim().replace(/[ ,]+/g, ":");
    const id = raw && !$("addparams").disabled ? `${kind}:${raw}` : kind;
    if (st.inds.size >= (cat.max_indicators || 8)) { status(`at most ${cat.max_indicators || 8} indicators`); return; }
    const before = new Set(st.inds);
    st.inds.add(id);
    try {
      await fetchIndicators();                      // the service refuses a bad spec before it is saved
    } catch (e) { st.inds = before; status(`indicator ${id}: ${String(e).includes("400") ? "not valid" : e}`); return; }
    await push({ indicators: [...st.inds] },       // the service's canonical ids replace ours (syncControls)
               (latest) => ({ indicators: [...new Set([...latest.indicators, id])] }));
    syncControls(); drawIndicators(); updateLegend(null);
  });
  for (const z of TZ.ZONES) $("tz").add(new Option(TZ.label(z), z));
  $("tz").addEventListener("change", () => setZone($("tz").value));
  for (const t of cat.timeframes) {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = t; b.dataset.tf = t;
    b.addEventListener("click", () => setTimeframe(t));
    $("tfs").append(b);
  }
  $("count").value = String(st.count); $("trades").checked = st.trades;
  if (q.get("scale")) { $("scale").value = q.get("scale"); applyScaleMode(); }
  if (chartId) { $("detach").hidden = true; document.title = `Clipper chart ${chartId}`; }

  $("symbol").addEventListener("change", () => { st.symbol = $("symbol").value; reload(); push({ symbol: st.symbol });
                                                 followAbort?.abort(); });   // follow the new symbol's drawings
  $("count").addEventListener("change", () => { st.count = +$("count").value; reload(); });
  $("ctype").addEventListener("change", async () => {
    const wasHa = st.ctype === "ha";
    st.ctype = $("ctype").value;
    push({ chart_type: st.ctype });
    makeMain();
    if (wasHa || st.ctype === "ha") return reload();    // HA bars come from the service
    setMainData(); updateLegend(null);
  });
  $("indstyles").addEventListener("change", styleChanged);
  $("tplmenu").addEventListener("toggle", () => { if ($("tplmenu").open) loadTemplates().catch((e) => status("templates: " + e)); });
  $("tpllist").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.apply) applyTemplate(b.dataset.apply).catch((x) => status("template: " + x));
    if (b.dataset.del) deleteTemplate(b.dataset.del).catch((x) => status("template: " + x));
  });
  $("tplsave").addEventListener("click", () => saveTemplate().catch((e) => status("template: " + e)));
  $("lytmenu").addEventListener("toggle", () => { if ($("lytmenu").open) loadLayouts().catch((e) => status("layouts: " + e)); });
  $("lytlist").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.apply) applyLayout(b.dataset.apply).catch((x) => status("layout: " + x));
    if (b.dataset.del) deleteLayout(b.dataset.del).catch((x) => status("layout: " + x));
  });
  $("lytsave").addEventListener("click", () => saveLayout().catch((e) => status("layout: " + e)));
  for (const [k, v] of Object.entries(GRID.NAMES)) $("gridsel").add(new Option(v, k));   // E3: charts in this window
  $("gridsel").addEventListener("change", () => {
    const v = $("gridsel").value; if (v === "single") return;
    GRID.setArrangement(v, api, wsPath).then(() => location.reload())
      .catch((e) => { status("grid: " + e); $("gridsel").value = "single"; });
  });
  $("lytname").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("lytsave").click(); } });
  // Draft issue D3: symbol search, a keyboard-first combobox (WAI-ARIA 1.2 combobox with a listbox popup). Typing
  // asks the service's search, debounced (SEARCH_MS) and with an older reply dropped; Up/Down move the active option
  // (aria-activedescendant, the focus stays in the box), Enter opens it, or the best match, on this chart through
  // the chart's revisioned state (the symbol select's change -> push), Escape closes the list (again: clears the
  // box, then returns to the chart). Each result shows symbol, name, kind and venue, and its data source; text goes
  // in with textContent only. A catalog instrument the service has no bars for is listed, marked, and not opened.
  // The result count is announced (#symcount). "/" focuses the box.
  const SEARCH_MS = 150, SB = $("symsearch"), SL = $("symresults");
  let searchSeq = 0, lastResults = [], shownQuery = null, active = -1, searchTimer = 0;
  const canChart = (x) => x.chartable !== false && [...$("symbol").options].some((o) => o.value === x.symbol);
  const setActive = (i) => {
    active = i;
    for (const li of SL.children) li.setAttribute("aria-selected", String(+li.dataset.index === i));
    const li = SL.querySelector(`[data-index="${i}"]`);
    if (li) { SB.setAttribute("aria-activedescendant", li.id); li.scrollIntoView({ block: "nearest" }); }
    else SB.removeAttribute("aria-activedescendant");
  };
  const closeList = () => { SL.hidden = true; SB.setAttribute("aria-expanded", "false"); setActive(-1); };
  const sourceOf = (x) => {                            // where it comes from, and its provenance (A4)
    const src = x.sources || [], who = x.provider && !src.includes(x.provider) ? x.provider : "";
    return [src.join(" + "), who, x.licence ? `licence ${x.licence}` : x.real_market_data ? "no provenance record" : ""]
      .filter(Boolean).join(" · ");
  };
  const el = (cls, text) => { const e = document.createElement("span"); e.className = cls; e.textContent = text ?? ""; return e; };
  const render = (r, q) => {
    lastResults = r.results; shownQuery = q;
    const items = r.results.map((x, i) => {
      const li = document.createElement("li");
      li.id = `symopt-${i}`; li.dataset.index = i; li.setAttribute("role", "option"); li.setAttribute("aria-selected", "false");
      if (!canChart(x)) li.setAttribute("aria-disabled", "true");
      li.append(el("s", x.symbol), el("d", x.description),
                el("m", [x.kind, x.venue, sourceOf(x), canChart(x) ? "" : "catalog only, no bars to chart"].filter(Boolean).join(" · ")));
      return li;
    });
    if (!items.length) {
      const li = document.createElement("li");
      li.className = "empty"; li.setAttribute("role", "option"); li.setAttribute("aria-disabled", "true");
      li.textContent = "No symbols match"; items.push(li);
    }
    SL.replaceChildren(...items);
    SL.hidden = false; SB.setAttribute("aria-expanded", "true"); setActive(-1);
    const n = r.results.length;
    $("symcount").textContent = !r.total ? "No symbols match" : `${r.total} result${r.total === 1 ? "" : "s"}`
      + (r.total > n ? `, ${n} shown` : "");
  };
  const runSearch = async () => {
    clearTimeout(searchTimer); searchTimer = 0;
    const q = SB.value.trim(), seq = ++searchSeq;
    const r = await api(`/v1/symbols/search?q=${encodeURIComponent(q)}&limit=20`);
    if (seq !== searchSeq) return false;               // a newer keystroke's search won
    render(r, q); return true;
  };
  const fresh = async () => {                          // results for what the box holds now
    if (shownQuery !== SB.value.trim() || searchTimer || SL.hidden) await runSearch();
  };
  const openResult = (x) => {
    if (!x) return status(`no symbol matches "${SB.value}"`);
    if (!canChart(x)) {
      const msg = `${x.instrument_id || x.symbol} is in the ${x.catalog ? "Nautilus catalog" : "search"} but the service has no bars for it yet`;
      $("symcount").textContent = msg; return status(msg);
    }
    SB.value = ""; shownQuery = null; closeList();
    if (x.symbol !== st.symbol) { $("symbol").value = x.symbol; $("symbol").dispatchEvent(new Event("change")); }
    $("chart").focus();
  };
  SB.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => runSearch().catch((e) => status("search: " + e)), SEARCH_MS);
  });
  SB.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      await fresh().catch((x) => status("search: " + x));
      const n = lastResults.length;
      if (n) setActive(e.key === "ArrowDown" ? (active + 1) % n : (active <= 0 ? n - 1 : active - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const stale = shownQuery !== SB.value.trim() || searchTimer;
      await fresh().catch((x) => status("search: " + x));
      openResult(lastResults[stale || active < 0 ? 0 : active]);
    } else if (e.key === "Escape") {
      e.preventDefault(); e.stopPropagation();          // not the chart's Escape (reset the view)
      if (!SL.hidden) closeList();
      else if (SB.value) { SB.value = ""; shownQuery = null; }
      else $("chart").focus();
    } else if (e.key === "Tab") closeList();
  });
  SB.addEventListener("blur", () => closeList());
  SL.addEventListener("mousedown", (e) => e.preventDefault());   // keep the focus in the box
  SL.addEventListener("click", (e) => {
    const li = e.target.closest("[data-index]"); if (li) openResult(lastResults[+li.dataset.index]);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !e.target.closest("input, select, textarea")) { e.preventDefault(); $("symsearch").focus(); }
  });
  $("sessions").addEventListener("click", () => SESS.set(!SESS.on()));
  $("timesync").addEventListener("click", () => setSync({ time: !st.sync.time }));
  $("xhsync").addEventListener("click", () => setSync({ crosshair: !st.sync.crosshair }));
  $("synclink").addEventListener("change", (e) => setSync({ link: e.target.value || null }));
  $("panereset").addEventListener("click", resetPaneHeights);
  $("theme").addEventListener("click", () => applyTheme(theme === "light" ? "dark" : "light"));
  applyTheme(theme);
  $("cmpadd").addEventListener("click", () => {
    const sym = $("cmpsym").value;
    if (sym === st.symbol || st.compare.includes(sym)) return status(`${sym} is already on the chart`);
    if (st.compare.length >= 3) return status("at most three symbols to compare");
    setCompare([...st.compare, sym]);
  });
  $("cmplist").addEventListener("click", (e) => {
    const sym = e.target.dataset && e.target.dataset.sym;
    if (sym) setCompare(st.compare.filter((x) => x !== sym));
  });
  $("inds").addEventListener("change", async (e) => {
    if (e.target.type !== "checkbox") return;          // the add-indicator select and parameter box are in here too
    try {
      if (e.target.id === "trades") { st.trades = e.target.checked; await fetchTrades(); applyTrades(); drawIndicators(); updateLegend(null); return; }
      const id = e.target.value, on = e.target.checked;
      if (on) st.inds.add(id); else st.inds.delete(id);
      push({ indicators: [...st.inds] }, (latest) => {
        const set = new Set(latest.indicators); if (on) set.add(id); else set.delete(id); return { indicators: [...set] };
      });
      await fetchIndicators(); drawIndicators(); updateLegend(null);
    } catch (err) { status("indicators: " + err); }
  });
  $("scale").addEventListener("change", applyScaleMode);
  $("auto").addEventListener("click", () => setAuto($("auto").getAttribute("aria-pressed") !== "true"));
  for (const b of $("ranges").children) b.addEventListener("click", () => { showDays(+b.dataset.days); A11Y.sayRange(); });
  $("goto").addEventListener("change", () => { gotoDate($("goto").value); A11Y.sayRange(); });
  $("shot").addEventListener("click", screenshot);
  document.addEventListener("click", (e) => { if (!e.target.closest("#indmenu")) $("indmenu").open = false; });
  for (const d of document.querySelectorAll("#bar details"))     // D7: one menu open at a time, so none covers another
    d.addEventListener("toggle", () => { if (d.open) for (const o of document.querySelectorAll("#bar details[open]")) if (o !== d) o.open = false; });
  $("detach").addEventListener("click", () =>
    inv("detach_chart", { symbol: st.symbol, timeframe: st.timeframe }).catch((e) => status("detach: " + e)));
  async function runBench(seconds, visible, trigger) {
    if ($("bench").disabled) return false;                       // one benchmark at a time
    $("bench").disabled = true;
    try {
      if (loadedBars < 20000) { st.count = 50000; $("count").value = "50000"; await load(); }
      status(`benchmark running (${seconds} s)…`);
      const r = await panZoomBenchmark(seconds, visible);
      status(`pan/zoom: median ${r.median_fps.toFixed(0)} FPS, p5 ${r.p5_fps.toFixed(0)} FPS over ${r.frames} frames`);
      report({ ...r, trigger });
    } catch (e) { status("benchmark: " + e); report({ kind: "pan_zoom_error", error: String(e), trigger }); }
    finally { $("bench").disabled = false; }
    return true;
  }
  $("bench").addEventListener("click", () => runBench(30, 10000, "button"));
  // Proof 0C harness (no synthetic input): the shell's CLIPPER_HARNESS socket calls this through webview eval.
  // It only runs the page's own benchmark, which any user can start from the button.
  window.__clipperHarness = Object.freeze({
    bench: (seconds, visible, cells) => { if (GRID.active) return GRID.bench(seconds, visible, cells); runBench(Math.min(Math.max(+seconds || 30, 1), 600), +visible || 10000, "harness"); return true; },
    // D27 "reconnects streams": drop the live workspace connection and renew the bearer, as after a network drop
    reconnect: () => { renewSession = true; followAbort?.abort(); report({ kind: "reconnect", trigger: "harness" }); return true; },
    // checks 13.2/13.3 (the shell runs it in chart-* windows only)
    probe: () => { privilegeProbe().catch((e) => report({ kind: "privilege_probe", error: String(e) })); return true; },
  });
  async function privilegeProbe() {
    const res = { kind: "privilege_probe", commands: {} };
    const tries = { bootstrap: {}, rebootstrap: {}, report: { payload: { kind: "probe_must_be_denied" } },
                    detach_chart: { symbol: "SYNA", timeframe: "1m" }, chart_windows: {},
                    arrange_windows: { windows: [] } };
    for (const [cmd, args] of Object.entries(tries)) {
      try { await inv(cmd, args); res.commands[cmd] = "ALLOWED"; }
      catch (e) {
        const m = String(e);
        res.commands[cmd] = /not allowed|denied|forbidden/i.test(m) ? "denied" : "ALLOWED (failed later: " + m.slice(0, 100) + ")";
        res.commands[cmd + "_error"] = m.slice(0, 160);
      }
    }
    let w = null;
    try { w = window.open("https://example.com/probe-new-window", "_blank"); } catch (e) { res.new_window_error = String(e); }
    res.new_window = w ? "OPENED" : "refused";
    const before = location.href;
    try { location.assign("https://example.com/probe-navigation"); } catch (e) { res.navigation_error = String(e); }
    await new Promise((r) => setTimeout(r, 1500));
    res.navigation = location.href === before ? "stayed" : "NAVIGATED: " + location.href;
    res.pass = Object.keys(tries).every((c) => res.commands[c] === "denied") && !w && location.href === before;
    report(res);
  }

  // State of record from the service. URL parameters (a shared view, or a new detached window's symbol and
  // timeframe) are sent as a change on top of it, so the service and every follower agree.
  const snap = await api(wsPath);
  cursor = snap.cursor;
  st.symbol = snap.state.symbol; st.timeframe = snap.state.timeframe; st.ctype = snap.state.chart_type;
  st.inds = new Set(snap.state.indicators); rev = snap.state.revision; st.styles = snap.state.styles || {};
  st.compare = snap.state.compare || [];
  tzName = snap.state.timezone || "UTC";
  st.sync = { ...st.sync, ...(snap.state.sync || {}) }; syncSyncControls();
  SESS.apply(snap.state.sessions);
  // E3: this window's chart shows a grid: the page becomes the grid's container (grid.js) and its own chart stays
  // hidden. Only the native main window keeps following (layouts); the host cell follows the chart for the rest.
  if (GRID.enter(snap.state, { cid, api, path: wsPath, report })) {
    if (!chartId) arranger = (await shellWindows()) !== null;
    if (arranger) { reportWindows().catch(() => {}); setInterval(() => reportWindows().catch(() => {}), 3000); follow(); }
    return;
  }
  GRID.stateChanged(cid, snap.state);
  const fromUrl = {};
  for (const [k, f] of [["symbol", "symbol"], ["timeframe", "timeframe"], ["ctype", "chart_type"]])
    if (q.get(k) && q.get(k) !== snap.state[f]) { fromUrl[f] = q.get(k); st[k] = q.get(k); }
  if (q.has("inds")) { fromUrl.indicators = q.get("inds").split(",").filter(Boolean); st.inds = new Set(fromUrl.indicators); }
  syncControls();
  makeMain();
  await reload();
  if (Object.keys(fromUrl).length) await push(fromUrl);
  migrateTimeSyncPref();
  if (!chartId && !GRID.cell) arranger = (await shellWindows()) !== null;      // E2: the native shell's main window
  if (arranger) { reportWindows().catch(() => {}); setInterval(() => reportWindows().catch(() => {}), 3000); }
  follow();
}
main_().catch((e) => status("error: " + e));
