// D37 prototype: chart drawings (trend line, ray, horizontal line, rectangle). Throwaway; informs Epic 07.
// The service holds every drawing as workspace state of record, per symbol, with its own revision; this page
// draws them with a Lightweight Charts series primitive, creates them with clicks, and moves or deletes the
// selected one. Points are (unix time, price), so a drawing stays put across timeframes and windows. Changes made
// elsewhere (another window, the CLI, an agent) arrive through the workspace change feed (chart.js follow()).
// Loaded after chart.js: it uses chart.js's top-level bindings (chart, main, bars, st, api, status, $).
"use strict";
const DRAW = (() => {
  const POINTS = { trend: 2, ray: 2, xline: 2, hline: 1, rect: 2 };
  const HIT_PX = 6, HANDLE_PX = 5;
  const items = new Map();          // id -> drawing from the service
  let tool = "cursor";              // cursor | trend | ray | xline | hline | rect
  let pending = null;               // first point of a drawing being placed: {t, p}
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
    const x0 = Math.min(s[0].x, s[1].x), x1 = Math.max(s[0].x, s[1].x), y0 = Math.min(s[0].y, s[1].y), y1 = Math.max(s[0].y, s[1].y);
    if (p.x >= x0 && p.x <= x1 && p.y >= y0 && p.y <= y1) return 0;
    return Math.min(segDist(p, { x: x0, y: y0 }, { x: x1, y: y0 }), segDist(p, { x: x1, y: y0 }, { x: x1, y: y1 }),
                    segDist(p, { x: x1, y: y1 }, { x: x0, y: y1 }), segDist(p, { x: x0, y: y1 }, { x: x0, y: y0 }));
  }
  function paneSize() { const el = $("chart"); return [el.clientWidth - main.priceScale().width(), chart.panes()[0].getHeight()]; }

  // ------------------------------------------------------------ rendering (series primitive, media coordinates)
  function drawOne(ctx, d, w, h, isSel, preview) {
    const s = screen(d);
    if (s.some((q) => q.x === null || q.y === null)) return;
    ctx.save();
    ctx.strokeStyle = d.style.color; ctx.lineWidth = d.style.width; ctx.setLineDash(preview ? [5, 4] : []);
    ctx.beginPath();
    if (d.kind === "hline") { ctx.moveTo(0, s[0].y); ctx.lineTo(w, s[0].y); }
    else if (d.kind === "trend") { ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(s[1].x, s[1].y); }
    else if (d.kind === "ray") { const e = rayEnd(s[0], s[1], w, h); ctx.moveTo(s[0].x, s[0].y); ctx.lineTo(e.x, e.y); }
    else if (d.kind === "xline") {                     // through both points, out to both edges
      const a = rayEnd(s[1], s[0], w, h), e = rayEnd(s[0], s[1], w, h); ctx.moveTo(a.x, a.y); ctx.lineTo(e.x, e.y);
    }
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
        if (pending && hover && tool !== "cursor")
          drawOne(ctx, { kind: tool, points: [pending, hover], style: { color: "#2962ff", width: 2 } }, w, h, false, true);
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
    tool = t; pending = null; hover = null;
    if (t !== "cursor") selected = null;
    for (const b of $("drawtools").querySelectorAll("button[data-tool]"))
      b.setAttribute("aria-pressed", String(b.dataset.tool === t));
    $("chart").classList.toggle("drawing", t !== "cursor");
    redraw(); syncButtons();
  }
  // The drawings list: the canvas is not readable by a screen reader or reachable by keyboard, so every drawing is
  // also a button here (select it and bring it into view) with its own delete button.
  const NAMES = { trend: "Trend line", ray: "Ray", xline: "Extended line", hline: "Horizontal line", rect: "Rectangle" };
  const when = (t) => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ");
  function describe(d) {
    const [a, b] = d.points;
    return d.kind === "hline" ? `${NAMES.hline} at ${a.p.toFixed(2)}`
      : `${NAMES[d.kind]} ${a.p.toFixed(2)} (${when(a.t)}) to ${b.p.toFixed(2)} (${when(b.t)})`;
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
    const pt = pointAt(p.x, p.y);
    if (!pt) return;
    if (POINTS[tool] === 1) { create(tool, [pt]); setTool("cursor"); return; }
    if (!pending) { pending = pt; hover = pt; redraw(); status("click the second point (Esc cancels)"); return; }
    const kind = tool;
    const pts = [pending, pt];
    setTool("cursor");
    if (pts[0].t === pts[1].t && pts[0].p === pts[1].p) { status("the two points are the same; nothing drawn"); return; }
    create(kind, pts);
  }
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
    change({ ...d, points: d.points }, { points: d.points }, { points: orig }).catch((err) => status("drawing: " + err));
  }

  function init() {
    for (const b of $("drawtools").querySelectorAll("button[data-tool]"))
      b.addEventListener("click", () => setTool(tool === b.dataset.tool ? "cursor" : b.dataset.tool));
    $("drawdel").addEventListener("click", deleteSelected);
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
      if (e.key === "Escape" && (tool !== "cursor" || selected)) { setTool("cursor"); selected = null; redraw(); syncButtons(); }
      if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); deleteSelected(); }
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === "z" && !e.shiftKey) { e.preventDefault(); undo().catch((x) => status("undo: " + x)); }
      if ((e.ctrlKey || e.metaKey) && (k === "y" || (k === "z" && e.shiftKey))) { e.preventDefault(); redo().catch((x) => status("redo: " + x)); }
      if (e.altKey && e.key.toLowerCase() === "m") { e.preventDefault(); setMagnet(!magnet); }   // Alt+M: magnet
      const keys = { t: "trend", r: "ray", e: "xline", h: "hline", g: "rect" };   // Alt+T / R / E / H / G pick a tool
      if (e.altKey && keys[e.key.toLowerCase()]) { e.preventDefault(); setTool(keys[e.key.toLowerCase()]); }
    }, true);
    setTool("cursor");
  }
  return Object.freeze({ init, load, onMainSeries, redraw, key: (sym) => `drawings:${sym}`,
                         count: () => items.size, _items: items, magnet: () => magnet, setMagnet, _pointAt: pointAt,
                         undo, redo, _undoDepth: () => [undoStack.length, redoStack.length] });
})();
