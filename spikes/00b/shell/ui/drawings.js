// D37 prototype: chart drawings (trend line, ray, horizontal line, rectangle). Throwaway; informs Epic 07.
// The service holds every drawing as workspace state of record, per symbol, with its own revision; this page
// draws them with a Lightweight Charts series primitive, creates them with clicks, and moves or deletes the
// selected one. Points are (unix time, price), so a drawing stays put across timeframes and windows. Changes made
// elsewhere (another window, the CLI, an agent) arrive through the workspace change feed (chart.js follow()).
// Loaded after chart.js: it uses chart.js's top-level bindings (chart, main, bars, st, api, status, $).
"use strict";
const DRAW = (() => {
  const POINTS = { trend: 2, ray: 2, xline: 2, hline: 1, rect: 2, vline: 1, fib: 2, channel: 3, measure: 2, note: 1, position: 3 };
  const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];   // level 0 at the second point, 1 at the first
  const HIT_PX = 6, HANDLE_PX = 5;
  const items = new Map();          // id -> drawing from the service
  let tool = "cursor";              // cursor | trend | ray | xline | hline | rect
  let pending = null;               // first point of a drawing being placed: {t, p}
  let pending2 = null;              // second point, for a three-point drawing (channel)
  let measured = null;              // the measure tool's result: shown, never saved; Esc or a click clears it
  let hover = null;                 // crosshair point while placing: {t, p}
  let selected = null;              // id
  let drag = null;                  // {id, handle (index or -1 for the whole drawing), start {x, y}, orig points}
  let symbol = null;
  let requestUpdate = () => {};
  let attachedTo = null;

  // ------------------------------------------------------------ time <-> x (fractional bar index)
  function barStep() { const t = bars.t; return t.length > 1 ? t[t.length - 1] - t[t.length - 2] : 60; }
  function logicalOf(time) {
    const t = bars.t, n = t.length;
    if (!n) return null;
    if (time <= t[0]) return n > 1 ? (time - t[0]) / (t[1] - t[0]) : 0;
    if (time >= t[n - 1]) return n - 1 + (time - t[n - 1]) / barStep();
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (t[m] <= time) lo = m; else hi = m; }
    return lo + (time - t[lo]) / (t[hi] - t[lo]);
  }
  function timeOf(logical) {
    const t = bars.t, n = t.length;
    if (logical <= 0) return t[0] + logical * (n > 1 ? t[1] - t[0] : 60);
    if (logical >= n - 1) return t[n - 1] + (logical - (n - 1)) * barStep();
    const i = Math.floor(logical);
    return t[i] + (logical - i) * (t[i + 1] - t[i]);
  }
  const xOf = (time) => { const l = logicalOf(time); return l === null ? null : chart.timeScale().logicalToCoordinate(l); };
  const yOf = (price) => main.priceToCoordinate(price);
  // Magnet (draft issue C2): a point within MAGNET_PX of the open, high, low or close of the bar under the pointer
  // snaps to that price and to the bar's time. A view preference kept in this browser, not chart state.
  const MAGNET_PX = 30;
  let magnet = localStorage.getItem("clipper.magnet") === "1";
  function snap(l, y) {
    const i = Math.round(l);
    if (!magnet || i < 0 || i >= bars.t.length) return null;
    let best = null;
    for (const v of [bars.o[i], bars.h[i], bars.l[i], bars.c[i]]) {
      const vy = main.priceToCoordinate(v);
      if (vy !== null && Math.abs(vy - y) <= MAGNET_PX && (!best || Math.abs(vy - y) < best.d)) best = { d: Math.abs(vy - y), p: v };
    }
    return best && { t: bars.t[i], p: best.p };
  }
  function pointAt(x, y) {
    const l = chart.timeScale().coordinateToLogical(x), p = main.coordinateToPrice(y);
    if (l === null || p === null || !bars) return null;
    return snap(l, y) || { t: Math.round(timeOf(l)), p: +p.toFixed(4) };
  }
  function setMagnet(on) {
    magnet = on;
    localStorage.setItem("clipper.magnet", on ? "1" : "0");
    $("magnet").setAttribute("aria-pressed", String(on));
  }

  // ------------------------------------------------------------ geometry
  function screen(d) { return d.points.map((q) => ({ x: xOf(q.t), y: yOf(q.p) })); }
  function rayEnd(a, b, w, h) {
    const dx = b.x - a.x, dy = b.y - a.y;
    if (!dx && !dy) return b;
    const sx = dx > 0 ? (w - a.x) / dx : dx < 0 ? -a.x / dx : Infinity;
    const sy = dy > 0 ? (h - a.y) / dy : dy < 0 ? -a.y / dy : Infinity;
    const s = Math.max(1, Math.min(sx, sy));
    return { x: a.x + dx * s, y: a.y + dy * s };
  }
  function segDist(p, a, b) {
    const dx = b.x - a.x, dy = b.y - a.y, len = dx * dx + dy * dy;
    const u = len ? Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len)) : 0;
    return Math.hypot(p.x - (a.x + u * dx), p.y - (a.y + u * dy));
  }
  function hit(d, p, w, h) {
    const s = screen(d);
    if (s.some((q) => q.x === null || q.y === null)) return Infinity;
    if (d.kind === "hline") return Math.abs(p.y - s[0].y);
    if (d.kind === "trend") return segDist(p, s[0], s[1]);
    if (d.kind === "ray") return segDist(p, s[0], rayEnd(s[0], s[1], w, h));
    if (d.kind === "xline") return segDist(p, rayEnd(s[1], s[0], w, h), rayEnd(s[0], s[1], w, h));
    if (d.kind === "vline") return Math.abs(p.x - s[0].x);
    if (d.kind === "position") {
      const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x), ys = [s[0].y, s[1].y, s[2] ? s[2].y : s[0].y];
      const inside = p.x >= x0 && p.x <= x1 && p.y >= Math.min(...ys) && p.y <= Math.max(...ys);
      return inside ? 0 : Math.min(...s.map((q) => Math.hypot(p.x - q.x, p.y - q.y)));
    }
    if (d.kind === "note") { const b = noteBox(d, s[0], w); return p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h ? 0
      : Math.hypot(p.x - s[0].x, p.y - s[0].y); }
    if (d.kind === "fib") {
      const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x);
      return Math.min(segDist(p, s[0], s[1]), ...FIB.map((L) => { const y = s[1].y + (s[0].y - s[1].y) * L;
        return segDist(p, { x: x0, y }, { x: x1, y }); }));
    }
    if (d.kind === "channel") {
      const [a, b, c] = s, q = chanPar(a, b, c);
      const inside = (() => { const lo = Math.min(a.x, b.x), hi = Math.max(a.x, b.x); if (p.x < lo || p.x > hi || a.x === b.x) return false;
        const ya = a.y + (b.y - a.y) * (p.x - a.x) / (b.x - a.x), yb = ya + q.dy; return p.y >= Math.min(ya, yb) && p.y <= Math.max(ya, yb); })();
      return inside ? 0 : Math.min(segDist(p, a, b), segDist(p, q.a, q.b));
    }
    const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x), y0 = Math.min(s[0].y, s[1].y), y1 = Math.max(s[0].y, s[1].y);
    if (p.x >= x0 && p.x <= x1 && p.y >= y0 && p.y <= y1) return 0;
    return Math.min(segDist(p, { x: x0, y: y0 }, { x: x1, y: y0 }), segDist(p, { x: x1, y: y0 }, { x: x1, y: y1 }),
                    segDist(p, { x: x1, y: y1 }, { x: x0, y: y1 }), segDist(p, { x: x0, y: y1 }, { x: x0, y: y0 }));
  }
  // Parallel to a-b through c: offset by c's height above the a-b line at c's x (the same price offset all along).
  function chanPar(a, b, c) {
    const yAt = a.x === b.x ? a.y : a.y + (b.y - a.y) * (c.x - a.x) / (b.x - a.x), dy = c.y - yAt;
    return { dy, a: { x: a.x, y: a.y + dy }, b: { x: b.x, y: b.y + dy } };
  }
  function paneSize() { const el = $("chart"); return [el.clientWidth - main.priceScale().width(), chart.panes()[0].getHeight()]; }

  // ------------------------------------------------------------ rendering (series primitive, media coordinates)
  // A note: its text in a box whose bottom-left corner is the point, with a small tick at the point itself.
  let measureCtx = null;
  function noteBox(d, q, w = Infinity) {
    measureCtx = measureCtx || document.createElement("canvas").getContext("2d");
    measureCtx.font = "12px sans-serif";
    const lines = String(d.style.text || "").split("\n"), bw = Math.max(...lines.map((l) => measureCtx.measureText(l).width)) + 12;
    const h = lines.length * 15 + 8;
    return { x: Math.max(0, Math.min(q.x, w - bw - 2)), y: q.y - h - 4, w: bw, h, lines };   // kept inside the pane
  }
  function drawNote(ctx, d, q, isSel, w) {
    const b = noteBox(d, q, w);
    ctx.fillStyle = d.style.color + "e6"; ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.strokeStyle = d.style.color; ctx.lineWidth = isSel ? 2 : 1; ctx.setLineDash([]);
    ctx.beginPath(); ctx.moveTo(q.x, q.y); ctx.lineTo(q.x, b.y + b.h); ctx.stroke();
    if (isSel) ctx.strokeRect(b.x - 2, b.y - 2, b.w + 4, b.h + 4);
    ctx.fillStyle = "#ffffff"; ctx.font = "12px sans-serif";
    b.lines.forEach((l, i) => ctx.fillText(l, b.x + 6, b.y + 16 + i * 15));
  }
  // Long/short position: entry, target (its time ends the box) and stop. Green box to the target, red to the stop,
  // each labelled with its distance and percent; the reward-to-risk ratio at the entry.
  function positionText(pts) {
    const [e, tg, sp] = pts, long = tg.p > e.p, pct = (x) => (e.p ? (x - e.p) / e.p * 100 : 0);
    const out = { long, target: `Target ${tg.p.toFixed(2)} (${pct(tg.p) >= 0 ? "+" : ""}${pct(tg.p).toFixed(2)}%)` };
    if (sp) {
      out.stop = `Stop ${sp.p.toFixed(2)} (${pct(sp.p) >= 0 ? "+" : ""}${pct(sp.p).toFixed(2)}%)`;
      out.rr = Math.abs(tg.p - e.p) / Math.abs(sp.p - e.p);
      out.entry = `${long ? "Long" : "Short"} ${e.p.toFixed(2)} · R:R ${out.rr.toFixed(2)}`;
    }
    return out;
  }
  function drawPosition(ctx, d, s, isSel, pw) {
    const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x), w = Math.max(1, x1 - x0), t = positionText(d.points);
    const box = (y, col) => { ctx.fillStyle = col + "33"; ctx.fillRect(x0, Math.min(s[0].y, y), w, Math.abs(y - s[0].y)); };
    box(s[1].y, "#26a69a"); if (s[2]) box(s[2].y, "#ef5350");
    ctx.strokeStyle = d.style.color; ctx.lineWidth = 1; ctx.setLineDash([]);
    ctx.beginPath(); ctx.moveTo(x0, s[0].y); ctx.lineTo(x1, s[0].y); ctx.stroke();
    ctx.font = "11px sans-serif";
    const label = (text, y, col) => { const tw = ctx.measureText(text).width + 8;
      const lx = Math.max(0, Math.min(x0, pw - tw - 2));             // kept inside the pane
      ctx.fillStyle = col; ctx.fillRect(lx, y - 8, tw, 16); ctx.fillStyle = "#ffffff"; ctx.fillText(text, lx + 4, y + 4); };
    label(t.target, s[1].y, "#26a69a");
    if (s[2]) { label(t.stop, s[2].y, "#ef5350"); label(t.entry, s[0].y, d.style.color); }
    if (isSel) for (const q of s) {
      ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim() || "#0f1117";
      ctx.strokeStyle = d.style.color; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(q.x, q.y, HANDLE_PX, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
    }
  }
  function dur(sec) {
    sec = Math.abs(sec);
    const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.round(sec % 3600 / 60);
    return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  }
  // Measure: the price change, percent, bars and time between two points, in a box coloured by direction.
  function measureText(a, b) {
    const dp = b.p - a.p, pct = a.p ? dp / a.p * 100 : 0;
    const la = logicalOf(a.t), lb = logicalOf(b.t), nb = la === null || lb === null ? null : Math.round(lb - la);
    const sign = dp >= 0 ? "+" : "";
    return `${sign}${dp.toFixed(2)} (${sign}${pct.toFixed(2)}%)` + (nb === null ? "" : ` · ${nb} bars`) + ` · ${dur(b.t - a.t)}`;
  }
  function drawMeasure(ctx, d, s, pw) {
    const [a, b] = d.points, up = b.p >= a.p, col = up ? "#26a69a" : "#ef5350";
    const x0 = Math.min(s[0].x, s[1].x), y0 = Math.min(s[0].y, s[1].y), ww = Math.abs(s[1].x - s[0].x), hh = Math.abs(s[1].y - s[0].y);
    ctx.fillStyle = col + "33"; ctx.fillRect(x0, y0, ww, hh);
    ctx.strokeStyle = col; ctx.lineWidth = 1; ctx.setLineDash([]);
    ctx.beginPath(); ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(s[1].x, s[1].y); ctx.stroke();
    const text = measureText(a, b);
    ctx.font = "12px sans-serif"; const tw = ctx.measureText(text).width + 12;
    const tx = Math.max(2, Math.min(x0 + ww / 2 - tw / 2, pw - tw - 2)), ty = up ? y0 - 24 : y0 + hh + 4;
    ctx.fillStyle = col; ctx.fillRect(tx, ty, tw, 20);
    ctx.fillStyle = "#ffffff"; ctx.fillText(text, tx + 6, ty + 14);
  }
  function drawOne(ctx, d, w, h, isSel, preview) {
    const s = screen(d);
    if (s.some((q) => q.x === null || q.y === null)) return;
    if (d.kind === "measure") { ctx.save(); drawMeasure(ctx, d, s, w); ctx.restore(); return; }
    if (d.kind === "note") { ctx.save(); drawNote(ctx, d, s[0], isSel, w); ctx.restore(); return; }
    if (d.kind === "position") { ctx.save(); drawPosition(ctx, d, s, isSel, w); ctx.restore(); return; }
    ctx.save();
    ctx.strokeStyle = d.style.color; ctx.lineWidth = d.style.width; ctx.setLineDash(preview ? [5, 4] : []);
    ctx.beginPath();
    if (d.kind === "hline") { ctx.moveTo(0, s[0].y); ctx.lineTo(w, s[0].y); }
    else if (d.kind === "trend") { ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(s[1].x, s[1].y); }
    else if (d.kind === "ray") { const e = rayEnd(s[0], s[1], w, h); ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(e.x, e.y); }
    else if (d.kind === "xline") {                     // through both points, out to both edges
      const a = rayEnd(s[1], s[0], w, h), e = rayEnd(s[0], s[1], w, h); ctx.moveTo(a.x, a.y); ctx.lineTo(e.x, e.y);
    }
    else if (d.kind === "vline") { ctx.moveTo(s[0].x, 0); ctx.lineTo(s[0].x, h); }
    else if (d.kind === "fib") {
      const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x);
      ctx.font = "11px sans-serif"; ctx.fillStyle = d.style.color;
      // The closest two levels (.236 apart from .382 is .146 of the move) need 13 px to keep labels apart; below
      // that only the lines are drawn, and the full set is in the drawings list.
      const labels = Math.abs(s[0].y - s[1].y) * 0.118 >= 13;
      for (const L of FIB) {
        const y = s[1].y + (s[0].y - s[1].y) * L, price = d.points[1].p + (d.points[0].p - d.points[1].p) * L;
        ctx.moveTo(x0, y); ctx.lineTo(x1, y);
        if (labels) { const text = `${L} (${price.toFixed(2)})`;
          ctx.fillText(text, Math.max(2, Math.min(x0 + 3, w - ctx.measureText(text).width - 2)), y - 3); }
      }
      ctx.stroke(); ctx.beginPath(); ctx.setLineDash([4, 4]);       // the measured move, dashed
      ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(s[1].x, s[1].y);
    }
    else if (d.kind === "channel" && s.length === 3) {
      const [a, b, c] = s, q = chanPar(a, b, c);
      ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.moveTo(q.a.x, q.a.y); ctx.lineTo(q.b.x, q.b.y);
      ctx.stroke(); ctx.beginPath();
      ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.lineTo(q.b.x, q.b.y); ctx.lineTo(q.a.x, q.a.y); ctx.closePath();
      ctx.fillStyle = d.style.color + "1a"; ctx.fill();
      ctx.beginPath(); ctx.setLineDash([4, 4]);                     // the middle line, dashed
      ctx.moveTo(a.x, a.y + q.dy / 2); ctx.lineTo(b.x, b.y + q.dy / 2);
    }
    else if (d.kind === "channel") { ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(s[1].x, s[1].y); }   // preview, 2 points
    else { ctx.rect(Math.min(s[0].x, s[1].x), Math.min(s[0].y, s[1].y), Math.abs(s[1].x - s[0].x), Math.abs(s[1].y - s[0].y));
           ctx.fillStyle = d.style.color + "22"; ctx.fill(); }
    ctx.stroke();
    if (d.kind === "hline") {                         // price tag at the right edge of the pane
      const label = d.points[0].p.toFixed(2);
      ctx.font = "11px sans-serif"; const tw = ctx.measureText(label).width + 8;
      ctx.fillStyle = d.style.color; ctx.fillRect(w - tw, s[0].y - 8, tw, 16);
      ctx.fillStyle = "#ffffff"; ctx.fillText(label, w - tw + 4, s[0].y + 4);
    }
    if (isSel) for (const q of s) {
      ctx.setLineDash([]); ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim() || "#0f1117"; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.arc(q.x, q.y, HANDLE_PX, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
    }
    ctx.restore();
  }
  const renderer = {
    draw(target) {
      if (!bars || !main) return;
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const w = mediaSize.width, h = mediaSize.height;
        for (const d of items.values()) drawOne(ctx, d, w, h, d.id === selected, false);
        if (measured) drawOne(ctx, measured, w, h, false, false);
        if (pending && hover && tool !== "cursor")
          drawOne(ctx, { kind: tool, points: pending2 ? [pending, pending2, hover] : [pending, hover],
                         style: { color: "#2962ff", width: 2 } }, w, h, false, true);
      });
    },
  };
  const view = { renderer: () => renderer, zOrder: () => "top" };
  const primitive = {
    attached(p) { requestUpdate = p.requestUpdate; },
    detached() { requestUpdate = () => {}; },
    updateAllViews() {},
    paneViews: () => [view],
  };
  function onMainSeries(series) {                     // chart.js recreates the main series on a chart-type change
    if (attachedTo === series) return;
    series.attachPrimitive(primitive);
    attachedTo = series;
  }
  const redraw = () => requestUpdate();

  // ------------------------------------------------------------ service
  async function load(sym) {
    if (sym !== symbol) { undoStack.length = 0; redoStack.length = 0; }   // history belongs to one symbol
    symbol = sym;
    const r = await api(`/v1/workspace/drawings?symbol=${encodeURIComponent(sym)}`);
    if (sym !== symbol) return;                      // the symbol changed while loading
    items.clear();
    for (const d of r.drawings) items.set(d.id, d);
    if (selected && !items.has(selected)) selected = null;
    redraw(); syncButtons();
  }
  async function create(kind, points, style, record = true) {
    try {
      const d = await api("/v1/workspace/drawings", { symbol, kind, points, style: style || { color: $("drawcolor").value } });
      items.set(d.id, d); selected = d.id; redraw(); syncButtons();
      if (record) remember({ type: "create", id: d.id, rev: d.revision });
      status(`${kind} drawn`);
      return d;
    } catch (e) { status("drawing: " + e); return null; }
  }
  // `before` is what this change replaces (the fields to send back on undo); null for undo/redo's own changes.
  async function change(d, fields, before = null) {
    const r = await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, ...fields }, [404, 409]);
    let ok = false;
    if (r.status === 409) { items.set(d.id, r.body.current); status("drawing changed elsewhere; showing the latest"); }
    else if (r.status === 404) { items.delete(d.id); status("drawing was deleted elsewhere"); }
    else if (r.body.deleted) { items.delete(d.id); ok = true; }
    else { items.set(d.id, r.body); ok = true; }
    if (ok && before) {
      if (fields.delete) remember({ type: "delete", id: d.id, was: { kind: d.kind, points: d.points, style: d.style } });
      else remember({ type: "change", id: d.id, before, after: pick(fields), rev: r.body.revision });
    }
    if (selected && !items.has(selected)) selected = null;
    redraw(); syncButtons();
    return ok ? r.body : null;
  }

  // Undo/redo (draft issue C2): this window's own drawing changes, newest first, for the symbol on show. Each step
  // is an ordinary change under the service's revision rules: a drawing someone else changed since (its revision
  // moved on) is not undone over their change, and the step is dropped with a message. Undoing a delete draws it
  // again (it gets a new id, which later steps follow).
  const UNDO_MAX = 100, undoStack = [], redoStack = [];
  function pick(fields) { const o = {}; for (const k of ["points", "style"]) if (k in fields) o[k] = fields[k]; return o; }
  function remember(step) { undoStack.push(step); if (undoStack.length > UNDO_MAX) undoStack.shift(); redoStack.length = 0;
                            syncUndo(); }
  function renameId(from, to) { for (const st of [...undoStack, ...redoStack]) if (st.id === from) st.id = to; }
  async function step(fromStack, toStack, undo) {
    const s = fromStack.pop(); syncUndo();
    if (!s) return;
    const cur = items.get(s.id);
    const gone = () => status(`can't ${undo ? "undo" : "redo"}: the drawing was changed or deleted elsewhere`);
    // Which way this step goes: create<->delete flip on undo; a change sends `before` on undo and `after` on redo.
    const makes = (s.type === "create") !== undo;      // re-draw it (undo a delete, redo a create)
    if (s.type === "change") {
      if (!cur || cur.revision !== s.rev) return gone();
      const d = await change(cur, undo ? s.before : s.after);
      if (!d) return;
      s.rev = d.revision;
    } else if (makes) {
      const d = await create(s.was.kind, s.was.points, s.was.style, false);
      if (!d) return;
      renameId(s.id, d.id); s.id = d.id; s.rev = d.revision;
    } else {
      if (!cur || cur.revision !== s.rev) return gone();
      s.was = { kind: cur.kind, points: cur.points, style: cur.style };
      if (!(await change(cur, { delete: true }))) return;
    }
    toStack.push(s); syncUndo();
    status(undo ? "undone" : "redone");
  }
  const undo = () => step(undoStack, redoStack, true), redo = () => step(redoStack, undoStack, false);
  function syncUndo() {
    if ($("drawundo")) { $("drawundo").disabled = !undoStack.length; $("drawredo").disabled = !redoStack.length; }
  }
  function deleteSelected() {
    const d = selected && items.get(selected);
    if (!d) return;
    change(d, { delete: true }, {}).then(() => status("drawing deleted")).catch((e) => status("drawing: " + e));
  }

  // ------------------------------------------------------------ tools and input
  function setTool(t) {
    tool = t; pending = null; pending2 = null; hover = null; measured = null;
    if (t !== "cursor") selected = null;
    for (const b of $("drawtools").querySelectorAll("button[data-tool]"))
      b.setAttribute("aria-pressed", String(b.dataset.tool === t));
    $("chart").classList.toggle("drawing", t !== "cursor");
    redraw(); syncButtons();
  }
  // The drawings list: the canvas is not readable by a screen reader or reachable by keyboard, so every drawing is
  // also a button here (select it and bring it into view) with its own delete button.
  const NAMES = { trend: "Trend line", ray: "Ray", xline: "Extended line", hline: "Horizontal line", rect: "Rectangle",
                  vline: "Vertical line", fib: "Fib retracement", channel: "Parallel channel", note: "Note", position: "Position" };
  const when = (t) => wallTime(t);                   // D6: in the chart's time zone (chart.js); points stay UTC
  function describe(d) {
    const [a, b, c] = d.points;
    if (d.kind === "hline") return `${NAMES.hline} at ${a.p.toFixed(2)}`;
    if (d.kind === "vline") return `${NAMES.vline} at ${when(a.t)}`;
    if (d.kind === "note") return `${NAMES.note} “${d.style.text}” at ${a.p.toFixed(2)} (${when(a.t)})`;
    if (d.kind === "position") { const t = positionText(d.points); return `${t.entry} (${when(a.t)}), ${t.target}, ${t.stop}`; }
    const base = `${NAMES[d.kind]} ${a.p.toFixed(2)} (${when(a.t)}) to ${b.p.toFixed(2)} (${when(b.t)})`;
    return c ? `${base}, parallel through ${c.p.toFixed(2)} (${when(c.t)})` : base;
  }
  function show(d) {                                 // centre the drawing's first point in the visible range
    const l = logicalOf(d.points[0].t), r = chart.timeScale().getVisibleLogicalRange();
    if (l === null || !r) return;
    const half = (r.to - r.from) / 2;
    chart.timeScale().setVisibleLogicalRange({ from: l - half, to: l + half });
  }
  function syncButtons() {
    $("drawdel").disabled = !selected;
    const list = $("drawlist"); if (!list) return;
    $("drawcount").textContent = String(items.size);
    list.replaceChildren(...[...items.values()].map((d) => {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button"; b.textContent = describe(d); b.setAttribute("aria-pressed", String(d.id === selected));
      b.style.borderLeft = `4px solid ${d.style.color}`;
      b.addEventListener("click", () => { selected = d.id; show(d); redraw(); syncButtons(); });
      const x = document.createElement("button");
      x.type = "button"; x.textContent = "✕"; x.setAttribute("aria-label", "Delete " + describe(d));
      x.addEventListener("click", () => change(d, { delete: true }, {}).catch((e) => status("drawing: " + e)));
      li.append(b, x);
      return li;
    }));
    if (!items.size) { const li = document.createElement("li"); li.textContent = "No drawings on this symbol."; list.append(li); }
  }

  function onClick(param) {                         // cursor mode: select the nearest drawing under the click
    if (!param.point || !bars || tool !== "cursor") return;
    if (measured) { measured = null; redraw(); }
    const [w, h] = paneSize();
    let best = null, bestD = HIT_PX;
    for (const d of items.values()) { const dd = hit(d, param.point, w, h); if (dd <= bestD) { best = d.id; bestD = dd; } }
    selected = best; redraw(); syncButtons();
  }
  // Placing a point uses the page's own pointer events, not chart clicks: Lightweight Charts treats a second click
  // soon after the first as a double-click and reports no click for it.
  function place(p) {
    if (!bars) return;
    const [w, h] = paneSize();
    if (p.x > w || p.y > h) return;                   // on the price axis or below the price pane
    let pt = pointAt(p.x, p.y);
    if (!pt) return;
    if (tool === "note") { askNote(pt, p); return; }
    if (POINTS[tool] === 1) { create(tool, [pt]); setTool("cursor"); return; }
    if (!pending) { pending = pt; hover = pt; redraw(); status("click the second point (Esc cancels)"); return; }
    if (POINTS[tool] === 3 && !pending2) {
      if (tool === "position" && (pt.t <= pending.t || pt.p === pending.p)) {
        status("the target goes to the right of the entry, above it (long) or below it (short); click again"); return;
      }
      if (pt.t === pending.t) { status("the second point needs another time; click again"); return; }
      pending2 = pt; redraw();
      status(tool === "position" ? "click the stop, on the other side of the entry (Esc cancels)"
                                 : "click the third point: the parallel line's offset (Esc cancels)");
      return;
    }
    if (tool === "position" && !((pending2.p - pending.p) * (pt.p - pending.p) < 0)) {
      status("the stop goes on the other side of the entry from the target; click again"); return;
    }
    if (tool === "position") pt = { t: pending2.t, p: pt.p };     // the stop shares the box's end time
    const kind = tool;
    const pts = pending2 ? [pending, pending2, pt] : [pending, pt];
    setTool("cursor");
    if (kind === "measure") {
      measured = { kind, points: pts, style: { color: "#000", width: 1 } }; redraw();
      const msg = `measure: ${measureText(pts[0], pts[1])}`;
      status(msg); const ann = $("announce"); if (ann) ann.textContent = msg;
      return;
    }
    if (pts.length === 2 && pts[0].t === pts[1].t && pts[0].p === pts[1].p) { status("the two points are the same; nothing drawn"); return; }
    create(kind, pts);
  }
  // The note's text comes from a small form at the click (the page's own, not window.prompt: it works the same in
  // the browser and the webview, and is reachable by keyboard). Enter adds it; Esc or Cancel drops it.
  let notePt = null;
  function askNote(pt, at) {
    notePt = pt;
    const f = $("notebox"), r = $("chart").getBoundingClientRect();
    f.style.left = `${Math.round(r.left + window.scrollX + Math.min(at.x, r.width - 260))}px`;
    f.style.top = `${Math.round(r.top + window.scrollY + Math.max(0, at.y - 40))}px`;
    f.hidden = false; $("notetext").value = ""; $("notetext").focus();
    status("type the note and press Enter (Esc cancels)");
  }
  function closeNote() { notePt = null; $("notebox").hidden = true; setTool("cursor"); }
  function onMove(param) {
    if (!pending || !param.point) return;
    const pt = pointAt(param.point.x, param.point.y);
    if (pt) { hover = pt; redraw(); }
  }

  // Drag the selected drawing (a handle moves one point; the body moves all). Capture-phase listeners on the
  // chart container run before Lightweight Charts' own, so a drag on a drawing does not also pan the chart.
  function local(e) { const r = $("chart").getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; }
  let placing = null;                               // pointerdown position while a drawing tool is active
  function onPointerDown(e) {
    if (e.button !== 0) return;
    if (tool !== "cursor") { e.stopPropagation(); e.preventDefault(); placing = local(e); return; }  // no pan while placing
    if (!selected) return;
    const d = items.get(selected); if (!d) return;
    const p = local(e), s = screen(d), [w, h] = paneSize();
    let handle = s.findIndex((q) => q.x !== null && Math.hypot(p.x - q.x, p.y - q.y) <= HANDLE_PX + 3);
    if (handle < 0 && hit(d, p, w, h) > HIT_PX) return;
    e.stopPropagation(); e.preventDefault();
    drag = { id: d.id, handle, start: p, orig: d.points.map((q) => ({ ...q })), startScreen: s, moved: false };
    $("chart").setPointerCapture(e.pointerId);
  }
  function onPointerMove(e) {
    if (placing) { e.stopPropagation(); return; }
    if (!drag) return;
    e.stopPropagation(); e.preventDefault();
    const d = items.get(drag.id); if (!d) { drag = null; return; }
    const p = local(e), dx = p.x - drag.start.x, dy = p.y - drag.start.y;
    if (Math.hypot(dx, dy) < 2 && !drag.moved) return;
    drag.moved = true;
    const pts = drag.startScreen.map((q, i) => (drag.handle < 0 || drag.handle === i)
      ? pointAt(q.x + dx, q.y + dy) : drag.orig[i]);
    if (pts.some((q) => !q)) return;
    items.set(d.id, { ...d, points: pts });
    redraw();
  }
  function onPointerUp(e) {
    if (placing) {
      e.stopPropagation();
      const p = local(e), down = placing;
      placing = null;
      if (e.type === "pointerup" && Math.hypot(p.x - down.x, p.y - down.y) < 5) place(p);
      return;
    }
    if (!drag) return;
    e.stopPropagation();
    const d = items.get(drag.id), moved = drag.moved, orig = drag.orig;
    drag = null;
    if (!d || !moved) return;
    change({ ...d, points: d.points }, { points: d.points }, { points: orig }).catch((err) => {
      items.set(d.id, { ...d, points: orig }); redraw();             // refused (e.g. a position's stop dragged past
      status("drawing: " + err);                                     // its entry): put it back where it was
    });
  }

  function init() {
    for (const b of $("drawtools").querySelectorAll("button[data-tool]"))
      b.addEventListener("click", () => setTool(tool === b.dataset.tool ? "cursor" : b.dataset.tool));
    $("drawdel").addEventListener("click", deleteSelected);
    $("notebox").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = $("notetext").value.trim(), pt = notePt;
      closeNote(); $("chart").focus();
      if (pt && text) create("note", [pt], { color: $("drawcolor").value, text });
      else status("an empty note is not added");
    });
    $("notecancel").addEventListener("click", () => { closeNote(); status("note cancelled"); });
    $("notetext").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); closeNote(); status("note cancelled"); } });
    $("magnet").addEventListener("click", () => setMagnet(!magnet));
    $("drawundo").addEventListener("click", () => undo().catch((e) => status("undo: " + e)));
    $("drawredo").addEventListener("click", () => redo().catch((e) => status("redo: " + e)));
    syncUndo();
    setMagnet(magnet);
    $("drawcolor").addEventListener("change", () => {
      const d = selected && items.get(selected);
      if (d) change(d, { style: { ...d.style, color: $("drawcolor").value } }, { style: d.style })
        .catch((e) => status("drawing: " + e));
    });
    chart.subscribeClick(onClick);
    chart.subscribeCrosshairMove(onMove);
    const el = $("chart");
    el.addEventListener("pointerdown", onPointerDown, true);
    el.addEventListener("pointermove", onPointerMove, true);
    el.addEventListener("pointerup", onPointerUp, true);
    el.addEventListener("pointercancel", onPointerUp, true);
    // A click on the chart takes focus off any toolbar control, so Delete and Esc reach the chart again.
    el.addEventListener("pointerdown", () => { if (document.activeElement && document.activeElement !== document.body)
      document.activeElement.blur(); }, true);
    document.addEventListener("keydown", (e) => {
      if (e.target.closest("select, input, textarea")) return;
      if (e.key === "Escape" && (tool !== "cursor" || selected || measured)) { setTool("cursor"); selected = null; redraw(); syncButtons(); }
      if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); deleteSelected(); }
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "z" && !e.shiftKey) { e.preventDefault(); undo().catch((x) => status("undo: " + x)); }
      if ((e.ctrlKey || e.metaKey) && (k === "y" || (k === "z" && e.shiftKey))) { e.preventDefault(); redo().catch((x) => status("redo: " + x)); }
      if (e.altKey && e.key.toLowerCase() === "m") { e.preventDefault(); setMagnet(!magnet); }   // Alt+M: magnet
      const keys = { t: "trend", r: "ray", e: "xline", h: "hline", g: "rect", v: "vline", f: "fib", c: "channel", u: "measure", p: "position",
                     n: "note" };   // Alt+letter picks a tool
      if (e.altKey && keys[e.key.toLowerCase()]) { e.preventDefault(); setTool(keys[e.key.toLowerCase()]); }
    }, true);
    setTool("cursor");
  }
  return Object.freeze({ init, load, onMainSeries, redraw, key: (sym) => `drawings:${sym}`,
                         count: () => items.size, _items: items, magnet: () => magnet, setMagnet, _pointAt: pointAt,
                         undo, redo, _undoDepth: () => [undoStack.length, redoStack.length] });
})();
