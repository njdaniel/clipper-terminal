// Draft issue F2: tick replay (bar replay driven by trades). Throwaway prototype; informs Epic 07.
// Loaded after chart.js: it uses chart.js's top-level bindings (chart, main, volume, bars, vt, indData, indSeries,
// mainFull, volFull, thinLevel, st, api, status, $, replayEnd, load, ...).
//
// Replay (Replay button or Alt+K, then click a bar, or move to it with the arrow keys and press Enter): the chart
// shows only the bars up to that one. The chart's bars, indicators and trade markers are asked for with `end` =
// the forming bar's index, so the service computes nothing past the replay clock (no look-ahead). The forming bar
// is built here from the service's trades (/v1/replay/ticks, bounded batches with a cursor) as the clock passes
// them: open, high, low, close, volume, and the trades' volume delta and cumulative delta. When it closes, the
// service's bar and indicator values for it replace the page's (one small request each), and the page checks its
// own bar and delta against them (`stats`). Every other indicator (and Heikin Ashi) shows a live value on the
// forming bar too: the page sends the forming bar's OHLCV to /v1/replay/provisional (at most one request in flight,
// about seven a second) and the service computes that bar's values from its own state at the previous bar
// (provisional.py); at each close the page checks the last of these, made from the final forming bar, against the
// service's closed values: they must be equal (tolerance zero; see provisional.py for why that holds).
// Compare lines show the compared symbols' bars closed by the clock, and grow at each close; trade markers, the
// trade list and the equity pane are read again with `end` at each close. A timeframe change keeps the clock: the
// new timeframe's forming bar is rebuilt from the trades up to it (/v1/replay/at says which bar the clock is in).
// Play/pause (Space), step one bar (.), step one tick batch (,: the next trades with one timestamp, e.g. one
// aggressive order's fills), speed 1x..100x or as fast as possible (+ and -).
// Replay is per window and not saved in the workspace: it is a way of looking at the chart, like the crosshair,
// and other windows, the CLI and agents keep seeing the chart's state of record. Times stay UTC here; the clock is
// shown in the chart's zone (D6), and everything handed to the library goes through vt (chart.js's one layer).
"use strict";
const REPLAY = (() => {
  const SPEEDS = [1, 2, 5, 10, 25, 50, 100, 0];          // 0: as fast as possible
  const BATCH = 20000;                                  // trades per request (the service's cap)
  const GAP_S = 1800;                                   // silence longer than this (a closed market) is skipped
  const MAX_MS = 10, BUDGET = 60000;                    // as fast as possible: per frame
  const LIVE = new Set(["vdelta", "cvd"]);              // indicators the forming bar updates from its trades
  const r8 = (x) => Math.round(x * 1e8) / 1e8;
  const PROV_MS = 150;                                  // forming-bar indicator requests: at most about 7 a second
  const enc = encodeURIComponent;
  const R = {
    on: false, picking: false, playing: false, speed: 1, sym: null, tf: null, gen: 0,
    cur: null, tcur: null, clock: null,                  // forming bar (series index), its time, the replay clock (UTC)
    buf: [], bi: 0, fetchT: null, cursor: null, through: null, done: false, fetching: null, scale: 1,
    barT: new Map(),                                     // series index -> {t, ss: session starts, ext: outside RTH}
    fb: null, slot: false, dirty: false, pend: new Map(), pendFrom: null, closing: false, needReload: false, lastThin: 0, lastUi: 0, pumping: false,
    stats: null, chain: Promise.resolve(), depth: 0,
    prov: null, provBusy: false, provAgain: false, provLast: 0, provTimer: null, resume: false,
  };
  // Every step and every played frame runs one at a time: two quick clicks on Step bar must not close one bar twice.
  const inChain = (fn) => async () => { R.depth++; try { return await fn(); } finally { R.depth--; } };
  const serial = (fn) => (R.chain = R.chain.then(inChain(fn), inChain(fn)));
  // A request that fails (the service or the dev proxy busy) is tried twice more before replay pauses; nothing in
  // the replay state changes until a request has succeeded, so a later Play or step carries on from the same place.
  async function retrying(f, gen) {
    for (let attempt = 0; ; attempt++) {
      try { return await f(); } catch (e) {
        if (attempt >= 2 || gen !== R.gen || String(e).includes("licence")) throw e;
        await new Promise((res) => setTimeout(res, 300 * (attempt + 1)));
      }
    }
  }
  const secs = () => TF_SECONDS[st.timeframe] || 60;
  const freshStats = () => ({ ticks: 0, consumed: 0, batches: 0, fetch_ms: [], closed: 0, verified: 0, mismatches: [], delta_verified: 0,
                              delta_mismatches: [], cvd_verified: 0, cvd_mismatches: [], unverified_ha: 0, skipped_gaps: 0,
                              early_closes: 0, early: [], prov_requests: 0, prov_applied: 0, prov_bars: 0, prov_verified: 0,
                              prov_mismatches: [], ha_verified: 0, ha_mismatches: [], trades_reads: 0, compare_reads: 0,
                              tf_switches: 0, tf_anomalies: 0 });
  const local = () => bars.t.length - (R.slot ? 1 : 0);  // closed bars on the page

  // ------------------------------------------------------------ trades from the service
  function needMore() {
    if (R.done || R.fetching) return false;
    const left = R.buf.length - R.bi, ahead = R.through - R.clock;
    return left < BATCH / 2 || ahead < Math.max(5, (R.speed || 600) * 3);
  }
  function fetchMore() {
    if (R.fetching || R.done) return R.fetching;
    const gen = R.gen;
    R.fetching = (async () => {
      const end = R.fetchT + Math.min(7 * 86400, Math.max(3600, 50 * secs()));
      const t0 = performance.now();
      const r = await retrying(() => api(`/v1/replay/ticks?symbol=${encodeURIComponent(R.sym)}&timeframe=${encodeURIComponent(R.tf)}` +
                          `&start=${R.fetchT}&end=${end}&limit=${BATCH}` + (R.cursor ? `&cursor=${encodeURIComponent(R.cursor)}` : "")), gen);
      if (gen !== R.gen) return;
      R.stats.batches++; R.stats.fetch_ms.push(Math.round(performance.now() - t0));
      if (r.available === false) { R.done = true; R.through = Infinity; status(`replay: ${r.reason}`); return; }
      R.scale = r.size_scale || 1;
      for (const x of r.bar_times) R.barT.set(x[0], { t: x[1], ss: x[2], ext: x[3] });
      const T = r.ticks;
      if (R.bi > 100000) { R.buf = R.buf.slice(R.bi); R.bi = 0; }
      for (let i = 0; i < T.t.length; i++)
        if (T.b[i] >= R.cur) R.buf.push({ t: T.t[i], p: T.p[i], s: T.s[i], side: T.side[i], b: T.b[i] });
      R.stats.ticks += T.t.length;
      if (r.next) { R.cursor = r.next; R.through = T.t[T.t.length - 1]; return; }
      R.cursor = null;
      if (r.next_tick_t === null) { R.done = true; R.through = Infinity; return; }
      R.fetchT = R.through = r.count ? end : Math.max(end, r.next_tick_t);   // an empty window: start at the next trade
    })().catch((e) => { status("replay: " + e); setPlaying(false); }).finally(() => { if (gen === R.gen) R.fetching = null; });
    return R.fetching;
  }
  async function ensure() {                             // at least the next trade, or the end of the data
    while (R.bi >= R.buf.length && !R.done && R.on) await fetchMore();
    return R.buf[R.bi];
  }

  // ------------------------------------------------------------ the forming bar
  function addTick(x) {
    let f = R.fb;
    const q = Math.round(x.s * R.scale);                  // sizes summed as integers (real data: 1e-5 BTC units)
    if (!f) f = R.fb = { i: R.cur, t: R.tcur, o: x.p, h: x.p, l: x.p, c: x.p, vi: 0, buyi: 0, selli: 0, n: 0, last_t: x.t };
    if (x.p > f.h) f.h = x.p;
    if (x.p < f.l) f.l = x.p;
    f.c = x.p; f.vi += q; f.n++; f.last_t = x.t; R.stats.consumed++;
    if (x.side > 0) f.buyi += q; else if (x.side < 0) f.selli += q;
    R.dirty = true;
  }
  const fbDelta = (f) => (f ? r8((f.buyi - f.selli) / R.scale) : 0);
  function liveCvd(f, L) {                              // the session's CVD so far, with the forming bar's delta
    const cv = indData && indData.indicators.find((x) => x.kind === "cvd");
    if (!cv) return null;
    const starts = secs() >= 86400 || (R.barT.get(R.cur) || {}).ss;
    const prev = starts || L === 0 ? 0 : (cv.lines.cvd[L - 1] ?? 0);
    return r8(prev + fbDelta(f));
  }
  function viewTime(t) {                               // D6: the view time after vt's last (strictly rising)
    const v = t + TZ.offsetAt(viewZone(), t), prev = vt.length ? vt[vt.length - 1] : -Infinity;
    return TZ.isUtc(viewZone()) ? t : v <= prev ? prev + 1 : v;
  }
  function haOf(f, L) {                                // the forming bar as Heikin Ashi (display only; the service's at close)
    const r2 = (x) => Math.round(x * 100) / 100;
    const xc = (f.o + f.h + f.l + f.c) / 4, xo = L > 0 ? (bars.o[L - 1] + bars.c[L - 1]) / 2 : (f.o + f.c) / 2;
    return { o: r2(xo), h: r2(Math.max(f.h, xo, xc)), l: r2(Math.min(f.l, xo, xc)), c: r2(xc) };
  }
  const mainPoint = (time, o, h, l, c) => (isOhlc() ? { time, open: o, high: h, low: l, close: c } : { time, value: c });
  const volPoint = (time, v, o, c) => ({ time, value: v, color: c >= o ? UP + "55" : DOWN + "55" });
  const indPoint = (x, time, value) => (x.histogram ? { time, value, color: value >= 0 ? UP + "99" : DOWN + "99" } : { time, value });

  // ------------------------------------------------------------ the forming bar's other indicators (service)
  const provSpec = () => [...st.inds].filter((id) => !LIVE.has(id.split(":")[0])).join(",");
  const provWanted = () => provSpec() !== "" || st.ctype === "ha";
  const provQuery = (f) => `/v1/replay/provisional?symbol=${enc(R.sym)}&timeframe=${enc(R.tf)}&end=${f.i}` +
    `&o=${f.o}&h=${f.h}&l=${f.l}&c=${f.c}&v=${r8(f.vi / R.scale)}&spec=${enc(provSpec())}` + (st.ctype === "ha" ? "&transform=heikin_ashi" : "");
  function schedProv(now = false) {
    if (!R.on || !R.fb || !provWanted() || R.switching) return;
    if (R.provBusy) { R.provAgain = true; return; }
    const t = performance.now();
    if (!now && t - R.provLast < PROV_MS) {
      if (!R.provTimer) R.provTimer = setTimeout(() => { R.provTimer = null; schedProv(true); }, PROV_MS - (t - R.provLast));
      return;
    }
    R.provLast = t; R.provBusy = true; R.provAgain = false;
    const f = R.fb, gen = R.gen, n = f.n, i = f.i;
    R.stats.prov_requests++;
    api(provQuery(f)).then((r) => {
      if (gen !== R.gen || R.fb !== f || R.cur !== i) return;          // the bar closed meanwhile: its close has the values
      R.prov = { i, n, r }; R.stats.prov_applied++; R.dirty = true; render(false, true);
    }).catch(() => {}).finally(() => {
      R.provBusy = false;
      if (gen === R.gen && R.fb && (R.provAgain || R.fb.n !== n)) schedProv();
    });
  }
  const provFor = (L) => (R.prov && R.fb && R.prov.i === R.fb.i ? R.prov.r : null);

  function render(force = false, fromProv = false) {   // the forming bar into bars, indData and the library
    if (!R.fb || (!R.dirty && !force) || R.closing || R.pendFrom !== null || R.switching) return;   // switching: old bars
    R.dirty = false;
    const f = R.fb, v = f.vi / R.scale;
    if (!R.slot) {
      const L = bars.t.length, vtime = viewTime(f.t);
      bars.t.push(f.t); if (vt !== bars.t) vt.push(vtime);   // in UTC vt is bars.t itself
      for (const k of ["o", "h", "l", "c", "v"]) bars[k].push(0);
      mainFull.push(null); volFull.push(null);
      if (bars.sessions) {
        const m = R.barT.get(R.cur) || {};
        if (m.ss) bars.sessions.breaks.push(L);
        if (m.ext) bars.sessions.extended.push(L);
      }
      if (indData) { indData.t.push(f.t); for (const ind of indData.indicators) for (const k in ind.lines) ind.lines[k].push(null); }
      R.slot = true;
    }
    const L = bars.t.length - 1, time = vt[L], pr = provFor(L);
    const d = st.ctype === "ha" ? (pr && pr.heikin_ashi) || haOf(f, L) : f;
    bars.o[L] = d.o; bars.h[L] = d.h; bars.l[L] = d.l; bars.c[L] = d.c; bars.v[L] = r8(v);
    mainFull[L] = mainPoint(time, d.o, d.h, d.l, d.c);
    volFull[L] = volPoint(time, r8(v), d.o, d.c);
    const live = [];
    if (indData) for (const ind of indData.indicators) {
      if (LIVE.has(ind.kind)) {
        const val = ind.kind === "vdelta" ? fbDelta(f) : liveCvd(f, L);
        for (const k in ind.lines) ind.lines[k][L] = val;
      } else {                                         // the service's provisional value, null until the first one
        const src = pr && pr.indicators.find((x) => x.id === ind.id);
        for (const k in ind.lines) ind.lines[k][L] = src && src.lines ? src.lines[k] ?? null : null;
      }
      for (const x of indSeries) {
        const val = x.id === ind.id ? ind.lines[x.line][L] : null;
        if (val !== null && val !== undefined) live.push([x, indPoint(x, time, val)]);
      }
    }
    for (const [x, p] of live) {
      if (x.full.length && x.full[x.full.length - 1].time === time) x.full[x.full.length - 1] = p; else x.full.push(p);
    }
    if (thinLevel === 1) {
      main.update(mainFull[L]); volume.update(volFull[L]);
      for (const [x, p] of live) x.series.update(p);
    } else redrawThinned();
    if (legendOnLast) updateLegend(null);
    if (!fromProv) schedProv();
  }
  function redrawThinned(now = false) {                // zoomed out (D2): buckets change as the bar grows; ~8 a second
    const t = performance.now();
    if (!now && t - R.lastThin < 120) {
      if (!R.thinPending) { R.thinPending = true; setTimeout(() => { if (R.thinPending && R.on) redrawThinned(true); }, 130); }
      return;
    }
    R.lastThin = t; R.thinPending = false;
    mainK = thinLevel;
    main.setData(thinMain(mainFull, thinLevel));
    volume.setData(thin(volFull, thinLevel, true));
    for (const x of indSeries) if (x.id !== "equity") x.series.setData(thin(x.full, thinLevel, x.histogram));
  }

  // ------------------------------------------------------------ a bar closes
  function dropSlot() {
    if (!R.slot) return;
    const L = bars.t.length - 1, time = vt[L];
    for (const k of ["t", "o", "h", "l", "c", "v"]) bars[k].pop();
    if (vt !== bars.t) vt.pop();
    mainFull.pop(); volFull.pop();
    if (bars.sessions) for (const k of ["breaks", "extended"]) bars.sessions[k] = bars.sessions[k].filter((i) => i < L);
    if (indData) { indData.t.pop(); for (const ind of indData.indicators) for (const k in ind.lines) ind.lines[k].pop(); }
    for (const x of indSeries) if (x.full.length && x.full[x.full.length - 1].time === time && x.id !== "equity") { x.full.pop(); x.hadLive = true; }
    R.slot = false;
  }
  // Close the bars [old, n): the forming bar and, as fast as possible, the ones closed meanwhile without a request
  // each (softClose). One request for the bars and one for the indicators, both ending at n: nothing past the clock.
  async function closeTo(n) {
    const old = R.pendFrom ?? R.cur, k = n - old, gen = R.gen;
    if (k <= 0) return;
    const fbs = new Map(R.pend);                       // committed only once the requests succeed
    if (R.fb && R.fb.i < n) fbs.set(R.fb.i, R.fb);
    // the bars closed here must have ended by the clock (intraday: start + timeframe; daily bars close on a later
    // bar's trade); must stay 0 (browser check)
    const lastStart = R.barT.has(n - 1) ? R.barT.get(n - 1).t : fbs.has(n - 1) ? fbs.get(n - 1).t : null;
    const atDataEnd = R.done && R.bi >= R.buf.length;   // the series' last bar closes when its trades run out
    if (secs() < 86400 && lastStart !== null && R.clock < lastStart + secs() - 1e-6 && !atDataEnd) {
      R.stats.early_closes++;
      if (R.stats.early.length < 5) R.stats.early.push({ old, n, clock: R.clock, lastStart, tcur: R.tcur, speed: R.speed, pend: [...fbs.keys()] });
    }
    R.closing = true;
    try {
      const q = `symbol=${encodeURIComponent(R.sym)}&timeframe=${encodeURIComponent(R.tf)}&count=${k}&end=${n}`;
      const spec = [...st.inds].join(",");
      // the last bar closed here that had trades: its provisional values from the final forming bar, to check
      const vi = fbs.size ? Math.max(...fbs.keys()) : null, vf = vi !== null ? fbs.get(vi) : null;
      const tq = `symbol=${enc(R.sym)}&timeframe=${enc(R.tf)}&count=${Math.max(1, Math.min(100000, n - bars.start_index))}&end=${n}`;
      const [b, ind, pv, tr] = await retrying(() => Promise.all([api(`/v1/bars?${q}${st.ctype === "ha" ? "&transform=heikin_ashi" : ""}`),
                                          spec ? api(`/v1/indicators?${q}&spec=${encodeURIComponent(spec)}`) : null,
                                          vf && provWanted() ? api(provQuery(vf)) : null,
                                          st.trades ? api(`/v1/trades?${tq}`) : null]), gen);
      if (gen !== R.gen) return;
      R.pend = new Map(); R.pendFrom = null;
      if (R.fb && R.fb.i < n) R.fb = null;
      const skip = Math.max(0, old - b.start_index);     // past the series' end the service clamps `end`: drop repeats
      if (skip) {
        for (const key of ["t", "o", "h", "l", "c", "v"]) b[key] = b[key].slice(skip);
        b.start_index += skip;
        if (b.sessions) for (const key of ["breaks", "extended"]) b.sessions[key] = (b.sessions[key] || []).filter((i) => i >= skip).map((i) => i - skip);
        if (ind) { ind.t = ind.t.slice(skip); for (const it of ind.indicators) for (const key in it.lines) it.lines[key] = it.lines[key].slice(skip); }
      }
      verify(fbs, b, ind, local());
      if (pv) verifyProv(pv, b, ind);
      dropSlot();
      R.prov = null;
      if (R.cur < b.end_index) R.cur = b.end_index;
      replayEnd = b.end_index;
      if (!R.fb) R.tcur = R.barT.has(R.cur) ? R.barT.get(R.cur).t : b.t[b.t.length - 1] + secs() * (R.cur - b.end_index + 1);
      for (const key of R.barT.keys()) if (key < b.end_index - 1) R.barT.delete(key);
      appendClosed(b, ind);
      R.stats.closed += b.t.length;
      if (tr) { tradeData = tr; R.stats.trades_reads++; applyTrades(); refreshEquity(); }
      await refreshCompare(gen);
    } finally { R.closing = false; }
    if (R.needReload && gen === R.gen) { R.needReload = false; await reloadHere(); }
  }
  function softClose(n) {                              // as fast as possible: closed now, sent for at the frame's end
    if (R.pendFrom === null) R.pendFrom = R.cur;
    if (R.fb) { R.pend.set(R.fb.i, R.fb); R.fb = null; }
    R.tcur = R.barT.has(n) ? R.barT.get(n).t : R.tcur + (n - R.cur) * secs();
    R.cur = n;
  }
  // Each closed bar against the service's: OHLCV from its trades (a bar without trades must have no volume), its
  // delta against vdelta, and CVD against the service's, continued from the service's previous value (reset at a
  // session start; every daily bar is its own session).
  function verify(fbs, b, ind, L0) {
    const s = R.stats, vd = ind && ind.indicators.find((x) => x.kind === "vdelta"), cv = ind && ind.indicators.find((x) => x.kind === "cvd");
    const pageCv = cv && indData && indData.indicators.find((x) => x.id === cv.id);
    let prevCvd = pageCv && L0 > 0 ? pageCv.lines.cvd[L0 - 1] : null;
    for (let j = 0; j < b.t.length; j++) {
      const i = b.start_index + j, f = fbs.get(i) || null;
      if (st.ctype === "ha") s.unverified_ha++;
      else {
        const ok = f ? f.o === b.o[j] && f.h === b.h[j] && f.l === b.l[j] && f.c === b.c[j] && r8(f.vi / R.scale) === b.v[j] : b.v[j] === 0;
        s.verified++;
        if (!ok) { if (s.mismatches.length < 5) s.mismatches.push({ i, page: f && { o: f.o, h: f.h, l: f.l, c: f.c, v: r8(f.vi / R.scale) },
                                                                    service: { o: b.o[j], h: b.h[j], l: b.l[j], c: b.c[j], v: b.v[j] } });
                   else s.mismatch_more = (s.mismatch_more || 0) + 1; }
      }
      const d = fbDelta(f);
      if (vd) {
        s.delta_verified++;
        if (Math.abs(vd.lines.delta[j] - d) > 1e-7 && s.delta_mismatches.length < 20) s.delta_mismatches.push({ i, page: d, service: vd.lines.delta[j] });
      }
      if (cv) {
        const starts = secs() >= 86400 || (b.sessions && b.sessions.breaks.includes(j)) || (R.barT.get(i) || {}).ss;
        const want = cv.lines.cvd[j], got = r8((starts || prevCvd === null ? 0 : prevCvd) + d);
        if (want !== null) {
          s.cvd_verified++;
          if (Math.abs(want - got) > 1e-6 && s.cvd_mismatches.length < 20) s.cvd_mismatches.push({ i, page: got, service: want });
        }
        prevCvd = want;
      }
    }
  }
  // The provisional values from the final forming bar against the service's closed values for that bar: equal.
  function verifyProv(pv, b, ind) {
    const s = R.stats, j = pv.end_index - b.start_index;
    if (j < 0 || j >= b.t.length) return;
    s.prov_bars++;
    const bad = (what, page, service) => { if (s.prov_mismatches.length < 20) s.prov_mismatches.push({ i: pv.end_index, what, page, service }); };
    for (const it of pv.indicators) {
      if (!it.lines) continue;
      const cl = ind && ind.indicators.find((x) => x.id === it.id);
      for (const k in it.lines) { s.prov_verified++; if (!cl || cl.lines[k][j] !== it.lines[k]) bad(`${it.id}.${k}`, it.lines[k], cl && cl.lines[k][j]); }
    }
    if (pv.heikin_ashi) {
      const h = pv.heikin_ashi, ok = h.o === b.o[j] && h.h === b.h[j] && h.l === b.l[j] && h.c === b.c[j];
      s.ha_verified++;
      if (!ok && s.ha_mismatches.length < 20) s.ha_mismatches.push({ i: pv.end_index, page: h, service: { o: b.o[j], h: b.h[j], l: b.l[j], c: b.c[j] } });
    }
  }
  function refreshEquity() {                           // F1's equity pane, as of the clock
    const x = indSeries.find((y) => y.id === "equity");
    if (!x || !tradeData || !tradeData.equity || !tradeData.equity.length) return;
    x.full = tradeData.equity.map((p) => ({ ...p, time: V(p.time) }));
    x.series.setData(x.full);
    const last = x.full[x.full.length - 1].value;
    x.series.applyOptions({ color: last >= 0 ? UP : DOWN, title: `Equity (closed, max DD ${tradeData.summary.max_drawdown})` });
  }
  // The compared symbols' bars closed by the clock (the bar the clock is in on that symbol is not shown yet).
  async function compareEnd(sym) {
    const r = await api(`/v1/replay/at?symbol=${enc(sym)}&timeframe=${enc(st.timeframe)}&t=${R.clock}`);
    return r.before_first ? 0 : r.index;
  }
  async function refreshCompare(gen) {
    for (const x of cmpSeries) {
      if (x.end === null || x.end === undefined) continue;
      const end = await retrying(() => compareEnd(x.sym), gen);
      if (gen !== R.gen) return;
      if (end <= x.end) continue;
      const d = await retrying(() => api(`/v1/bars?symbol=${enc(x.sym)}&timeframe=${enc(st.timeframe)}&count=${Math.min(100000, end - x.end)}&end=${end}`), gen);
      if (gen !== R.gen) return;
      R.stats.compare_reads++;
      for (let j = 0; j < d.t.length; j++) x.closes.set(d.t[j], d.c[j]);
      x.end = end;
      const { pts, gaps } = cmpPoints({ t: [...x.closes.keys()], c: [...x.closes.values()] });
      Object.assign(x, { full: pts, points: pts.length, gaps, shown: thinBroken(pts, thinLevel), anchorKey: undefined });
    }
    if (cmpSeries.length) cmpAnchor();
  }
  function appendClosed(b, ind) {
    const L0 = bars.t.length, pts = [], vps = [], add = new Map();
    for (let j = 0; j < b.t.length; j++) {
      const time = viewTime(b.t[j]);
      bars.t.push(b.t[j]); if (vt !== bars.t) vt.push(time);
      for (const k of ["o", "h", "l", "c", "v"]) bars[k].push(b[k][j]);
      const p = mainPoint(time, b.o[j], b.h[j], b.l[j], b.c[j]), vp = volPoint(time, b.v[j], b.o[j], b.c[j]);
      mainFull.push(p); volFull.push(vp); pts.push(p); vps.push(vp);
    }
    bars.end_index = b.end_index;
    if (bars.sessions && b.sessions) {
      for (const i of b.sessions.breaks) bars.sessions.breaks.push(L0 + i);
      for (const i of b.sessions.extended || []) bars.sessions.extended.push(L0 + i);
    }
    if (indData && ind) {
      for (const tt of ind.t) indData.t.push(tt);
      for (const it of indData.indicators) {
        const src = ind.indicators.find((x) => x.id === it.id);
        for (const k in it.lines) for (let j = 0; j < b.t.length; j++) it.lines[k].push(src ? src.lines[k][j] : null);
      }
      for (const x of indSeries) {
        if (x.id === "equity") continue;
        const src = ind.indicators.find((y) => y.id === x.id);
        const vals = src ? src.lines[x.line] : [];
        const xs = [];
        for (let j = 0; j < vals.length; j++) if (vals[j] !== null) xs.push(indPoint(x, vt[L0 + j], vals[j]));
        for (const p of xs) x.full.push(p);
        add.set(x, xs);
      }
    }
    if (thinLevel === 1) {
      for (const p of pts) main.update(p);
      for (const p of vps) volume.update(p);
      for (const [x, xs] of add) {
        if (x.hadLive && (!xs.length || xs[0].time !== pts[0].time)) x.series.setData(x.full);   // a forming point to drop
        else for (const p of xs) x.series.update(p);
        x.hadLive = false;
      }
    } else redrawThinned(true);
    if (SESS.on()) SESS.redraw();
    if (legendOnLast) updateLegend(null);
  }

  // ------------------------------------------------------------ the clock
  function headBar() { const x = R.buf[R.bi]; return x ? x.b : null; }
  async function advanceTo(target) {                   // consume every trade up to target; close bars as passed
    let x = R.buf[R.bi];
    if (!x && !R.done && R.through <= target) { await fetchMore(); x = R.buf[R.bi]; }
    if (x && x.t - R.clock > GAP_S && x.t > target) { target = x.t; R.stats.skipped_gaps++; }          // closed market
    else if (!x && !R.done && R.through - R.clock > GAP_S) { target = Math.max(target, R.through); }
    if (!R.done) target = Math.min(target, R.through);
    let n = 0;
    const t0 = performance.now();
    while (R.bi < R.buf.length && R.buf[R.bi].t <= target && R.on) {
      x = R.buf[R.bi];
      if (x.b > R.cur) {
        R.clock = Math.max(R.clock, x.t);
        if (R.speed === 0 && R.playing) softClose(x.b); else { await closeTo(x.b); if (!R.on) return; }
      }
      if (x.b === R.cur) addTick(x);
      R.bi++;
      if (R.speed === 0 && (++n >= BUDGET || performance.now() - t0 > MAX_MS)) { R.clock = Math.max(R.clock, x.t); break; }
    }
    if (R.speed !== 0 || R.bi >= R.buf.length || R.buf[R.bi].t > target) R.clock = Math.max(R.clock, target);
    await timeClose();
    if (R.pendFrom !== null) await closeTo(R.cur);    // the bars closed this frame, in one request
  }
  async function timeClose() {                         // intraday bars also close when the clock passes their end
    if (secs() >= 86400 || R.clock < R.tcur + secs()) return;
    const hb = headBar();
    if (hb === null && !R.done) return;                // the next bar is not known yet
    const k = R.cur + Math.floor((R.clock - R.tcur) / secs());
    const n = hb === null ? R.cur + 1 : Math.min(hb, Math.max(R.cur + 1, k));
    if (n > R.cur && (hb === null || n <= hb)) { if (R.pendFrom !== null) softClose(n); await closeTo(n); }
  }
  const atEnd = () => R.done && R.bi >= R.buf.length && !R.fb;

  async function pump() {
    if (R.pumping) return;
    R.pumping = true;
    let prev = performance.now();
    try {
      while (R.on && R.playing) {
        const now = await frame();
        const dt = Math.min(0.25, (now - prev) / 1000); prev = now;
        if (needMore()) fetchMore();
        await serial(async () => {
          if (!R.playing) return;
          if (R.speed === 0) {
            const x = await ensure();
            if (x) await advanceTo(R.done ? Math.max(R.clock, R.buf[R.buf.length - 1].t) : Math.max(R.clock, x.t) + 3600);
            else await finish();
          }
          else await advanceTo(R.clock + dt * R.speed);
        });
        render();
        if (R.thinPending) redrawThinned();
        ui();
        if (R.done && R.bi >= R.buf.length) { await finish(); setPlaying(false); status("replay: end of the data"); }
      }
    } catch (e) { status("replay: " + e); setPlaying(false); }
    finally { R.pumping = false; }
  }
  async function finish() {                            // end of the data: the forming bar is the series' last; close it
    if (R.fb && R.done && R.bi >= R.buf.length) { await closeTo(R.cur + 1); render(); }
  }
  function setPlaying(on) {
    R.playing = on && R.on;
    $("rpplay").textContent = R.playing ? "Pause" : "Play";
    $("rpplay").setAttribute("aria-pressed", String(R.playing));
    if (R.playing) pump();
    else ui(true);
  }
  const stepBar = () => { setPlaying(false); return serial(stepBar_); };
  const stepTick = () => { setPlaying(false); return serial(stepTick_); };
  async function stepBar_() {                          // finish the forming bar; the clock stops at the next one's start
    if (!R.on) return;
    const cur = R.cur;
    for (;;) {
      const x = await ensure();
      if (!x) { await finish(); break; }
      if (x.b > cur) { R.clock = Math.max(R.clock, R.barT.has(x.b) ? R.barT.get(x.b).t : x.t); await closeTo(x.b); break; }
      addTick(x); R.clock = Math.max(R.clock, x.t); R.bi++;
    }
    render(true); ui(true);
  }
  async function stepTick_() {                         // the next trades with one timestamp
    if (!R.on) return;
    const x = await ensure();
    if (!x) { await finish(); ui(true); return; }
    await advanceTo(x.t);
    render(true); ui(true);
  }

  // ------------------------------------------------------------ start, stop
  async function startAt(i) {                          // i: page index of the last bar to show
    if (!bars || i === null || i === undefined) return;
    i = Math.max(0, Math.min(bars.t.length - 1, Math.round(i)));
    if (i >= bars.t.length - 1) { status("replay: pick an earlier bar (there must be a bar after it)"); return; }
    R.picking = false; $("chart").classList.remove("replay-pick");
    const gen = ++R.gen;
    Object.assign(R, { on: true, playing: false, sym: st.symbol, tf: st.timeframe, cur: bars.start_index + i + 1, tcur: bars.t[i + 1],
                       clock: bars.t[i + 1], buf: [], bi: 0, fetchT: bars.t[i + 1], cursor: null, through: bars.t[i + 1],
                       done: false, fetching: null, barT: new Map(), fb: null, slot: false, dirty: false, prov: null, stats: freshStats() });
    replayEnd = R.cur;
    syncUi();
    await reloadHere();
    if (gen !== R.gen) return;
    const n = bars.t.length;
    chart.timeScale().setVisibleLogicalRange({ from: n - 120, to: n + 10 });
    fetchMore();
    status(`replay from ${TZ.wall(tzName, R.clock)} ${TZ.abbr(tzName, R.clock)}: Space plays, . steps a bar, , a tick batch`);
    ui(true);
  }
  async function reloadHere() {                        // the chart's own load, truncated by replayEnd
    await load();
  }
  function exit(reloadChart = true) {
    R.gen++;
    if (R.provTimer) { clearTimeout(R.provTimer); R.provTimer = null; }
    Object.assign(R, { on: false, picking: false, playing: false, fb: null, slot: false, buf: [], bi: 0, fetching: null, prov: null, resume: false, switching: false });
    replayEnd = null;
    $("chart").classList.remove("replay-pick");
    syncUi();
    if (reloadChart) reload();
  }
  function toggle() {
    if (R.on || R.picking) { const was = R.on; exit(was); status("replay off"); return; }
    R.picking = true; syncUi();
    $("chart").classList.add("replay-pick");
    if (typeof kbIndex !== "undefined" && kbIndex !== null) { startAt(kbIndex); return; }
    status("replay: click the bar to start after, or move to it with the arrow keys (chart focused) and press Enter; Esc cancels");
  }

  // ------------------------------------------------------------ chart.js hooks
  async function beforeLoad() {
    if (R.on && st.symbol !== R.sym) { exit(false); status("replay ended: the symbol changed"); }
    else if (R.on && st.timeframe !== R.tf) {
      R.switching = true;                              // until the new timeframe's bars are on the page (afterLoad)
      if (R.depth > 0) await switchTf(); else await serial(switchTf);
      return;
    }
    R.slot = false;                                    // bars are about to be replaced
    if (R.closing) R.needReload = true;
  }
  // A timeframe change keeps the replay clock: the new timeframe's bar the clock is in becomes the forming bar,
  // built from its trades up to the clock; the bars before it are the service's (end = that bar).
  async function switchTf() {
    if (!R.on || st.timeframe === R.tf) return;
    R.resume = R.playing; R.playing = false; $("rpplay").textContent = "Play"; $("rpplay").setAttribute("aria-pressed", "false");
    const gen = ++R.gen, tf = st.timeframe;
    const at = await api(`/v1/replay/at?symbol=${enc(R.sym)}&timeframe=${enc(tf)}&t=${R.clock}`);
    if (gen !== R.gen) return;
    Object.assign(R, { tf, cur: at.index, tcur: at.bar_t, buf: [], bi: 0, fetchT: at.bar_t, cursor: null, through: at.bar_t,
                       done: false, fetching: null, barT: new Map(), fb: null, slot: false, dirty: false, pend: new Map(),
                       pendFrom: null, prov: null, needReload: false });
    replayEnd = R.cur;
    for (let tries = 0; !R.done && R.through <= R.clock && R.on && gen === R.gen; ) {
      const before = R.through;
      await fetchMore();
      if (R.through === before && ++tries >= 3) throw new Error("replay: no trades for the new timeframe");
    }
    while (R.bi < R.buf.length && R.buf[R.bi].t <= R.clock) {
      const x = R.buf[R.bi];
      if (x.b === R.cur) addTick(x); else if (x.b > R.cur) R.stats.tf_anomalies++;   // must stay 0 (browser check)
      R.bi++;
    }
    R.stats.tf_switches++;
    R.switchMsg = `replay continues on ${tf} at ${clockText(R.clock)}`;   // said once the chart has loaded
  }
  function afterLoad() {
    R.switching = false;
    if (R.on && R.fb) { R.dirty = true; render(); }
    ui(true);
    if (R.switchMsg && R.on) status(R.switchMsg);
    R.switchMsg = null;
    if (R.resume && R.on) { R.resume = false; setPlaying(true); }
  }
  function patchInd() {                                // indicators fetched alone (a toggle): give them the forming slot
    if (!R.on || !indData) return;
    if (R.closing) { R.needReload = true; return; }
    if (!R.slot) return;
    indData.t.push(bars.t[bars.t.length - 1]);
    for (const ind of indData.indicators) for (const k in ind.lines)
      ind.lines[k].push(!LIVE.has(ind.kind) || !R.fb ? null : ind.kind === "vdelta" ? fbDelta(R.fb) : liveCvd(R.fb, bars.t.length - 1));
    R.prov = null; R.dirty = true;                     // a new indicator set: ask for the forming bar's values again
    schedProv(true);
  }

  // ------------------------------------------------------------ UI
  function syncUi() {
    $("replay").setAttribute("aria-pressed", String(R.on || R.picking));
    $("replaybar").hidden = !(R.on || R.picking);
    for (const id of ["rpplay", "rpbar", "rptick"]) $(id).disabled = !R.on;
    $("rpspeed").value = String(R.speed);
    ui(true);
  }
  function clockText(t) {
    const z = tzName, s = new Date((t + TZ.offsetAt(z, t)) * 1000).toISOString().slice(0, 19).replace("T", " ");
    return `${s} ${TZ.abbr(z, t)}`;
  }
  function ui(force = false) {
    const now = performance.now();
    if (!force && now - R.lastUi < 200) return;
    R.lastUi = now;
    if (!R.on) { $("rpclock").textContent = ""; $("rpinfo").textContent = R.picking ? "Pick the bar to start after" : ""; return; }
    $("rpclock").textContent = clockText(R.clock);
    const s = R.stats, f = R.fb;
    $("rpinfo").textContent = `${R.playing ? (R.speed ? R.speed + "x" : "max") : "paused"} · forming bar ${f ? f.n + " trades" : "waiting"} · ` +
      `${s.closed} closed · ${s.ticks.toLocaleString("en-US")} trades loaded` + (s.mismatches.length || s.delta_mismatches.length || s.prov_mismatches.length || s.ha_mismatches.length ? " · MISMATCH" : "");
    if (legendOnLast) updateCountdown();
  }
  function speedBy(d) {
    const i = Math.max(0, Math.min(SPEEDS.length - 1, SPEEDS.indexOf(R.speed) + d));
    R.speed = SPEEDS[i]; $("rpspeed").value = String(R.speed); ui(true);
    status(`replay speed ${R.speed ? R.speed + "x" : "as fast as possible"}`);
  }
  function init() {
    $("replay").addEventListener("click", toggle);
    $("rpplay").addEventListener("click", () => setPlaying(!R.playing));
    $("rpbar").addEventListener("click", () => stepBar().catch((e) => status("replay: " + e)));
    $("rptick").addEventListener("click", () => stepTick().catch((e) => status("replay: " + e)));
    $("rpexit").addEventListener("click", () => { exit(); status("replay off"); });
    $("rpspeed").addEventListener("change", () => { R.speed = +$("rpspeed").value; ui(true); });
    chart.subscribeClick((p) => { if (R.picking && p.logical !== undefined && p.logical !== null) startAt(p.logical); });
    document.addEventListener("keydown", (e) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && e.key.toLowerCase() === "k") { e.preventDefault(); toggle(); return; }
      if ((!R.on && !R.picking) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.target.closest && e.target.closest("select, input, textarea")) return;
      if (R.picking) {
        if (e.key === "Enter" && e.target === $("chart")) {
          const vr = chart.timeScale().getVisibleLogicalRange();
          e.preventDefault(); startAt(kbIndex ?? (vr ? Math.floor(vr.to) - 1 : bars.t.length - 2));
        } else if (e.key === "Escape") { exit(false); status("replay cancelled"); }
        return;
      }
      if (e.key === " " && !(e.target.closest && e.target.closest("button, summary"))) { e.preventDefault(); setPlaying(!R.playing); }
      else if (e.key === ".") { e.preventDefault(); stepBar().catch((x) => status("replay: " + x)); }
      else if (e.key === ",") { e.preventDefault(); stepTick().catch((x) => status("replay: " + x)); }
      else if (e.key === "+" || e.key === "=") { e.preventDefault(); speedBy(1); }
      else if (e.key === "-") { e.preventDefault(); speedBy(-1); }
    });
    syncUi();
  }

  // For the browser checks: the state, and the page's incremental bars and indicators against a fresh service read.
  function state() {
    const f = R.fb;
    return { on: R.on, picking: R.picking, playing: R.playing, speed: R.speed, cur: R.cur, clock: R.clock, tcur: R.tcur,
             slot: R.slot, buffered: R.buf.length - R.bi, done: R.done, stats: R.stats,
             fb: f && { i: f.i, t: f.t, o: f.o, h: f.h, l: f.l, c: f.c, v: r8(f.vi / R.scale), delta: fbDelta(f), n: f.n },
             tf: R.tf, prov: R.prov && { i: R.prov.i, n: R.prov.n }, provBusy: R.provBusy,
             forming: formingValues() };
  }
  function formingValues() {                           // the forming bar's indicator values as the page holds them
    if (!R.slot || !indData) return null;
    const L = bars.t.length - 1, out = {};
    for (const ind of indData.indicators) for (const k in ind.lines) out[`${ind.id}.${k}`] = ind.lines[k][L];
    return { L, t: bars.t[L], values: out, ha: st.ctype === "ha" ? { o: bars.o[L], h: bars.h[L], l: bars.l[L], c: bars.c[L] } : null };
  }
  const audit = () => serial(audit_);                  // between steps and frames, never inside a close
  async function audit_() {                            // every closed bar on the page against the service (end = cur)
    const n = local(), q = `symbol=${encodeURIComponent(st.symbol)}&timeframe=${encodeURIComponent(st.timeframe)}&count=${n}&end=${R.cur}`;
    const b = await api(`/v1/bars?${q}${st.ctype === "ha" ? "&transform=heikin_ashi" : ""}`);
    const spec = [...st.inds].join(",");
    const ind = spec ? await api(`/v1/indicators?${q}&spec=${encodeURIComponent(spec)}`) : null;
    let barBad = 0, indBad = 0, compared = 0;
    for (const k of ["t", "o", "h", "l", "c", "v"]) for (let j = 0; j < n; j++) if (bars[k][j] !== b[k][j]) barBad++;
    if (ind && indData) for (const it of ind.indicators) {
      const mine = indData.indicators.find((x) => x.id === it.id);
      for (const k in it.lines) for (let j = 0; j < n; j++) { compared++; if (!mine || mine.lines[k][j] !== it.lines[k][j]) indBad++; }
    }
    return { n, bars_equal: barBad === 0 && b.t.length === n, bar_diffs: barBad, ind_values: compared, ind_diffs: indBad,
             end_index: b.end_index, last_t: b.t[n - 1] };
  }
  return Object.freeze({ init, toggle, startAt, exit, stepBar, stepTick, setPlaying, speedBy, beforeLoad, afterLoad, patchInd,
                         state, audit, compareEnd, on: () => R.on, clock: () => R.clock, idle: () => serial(() => {}),
                         provIdle: async () => { while (R.provBusy || R.provTimer) await new Promise((res) => setTimeout(res, 20)); },
                         setSpeed: (s) => { R.speed = s; $("rpspeed").value = String(s); } });
})();
REPLAY.init();
