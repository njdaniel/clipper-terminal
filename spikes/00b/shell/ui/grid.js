// Draft issue E3 (spike): several charts in one window. Throwaway prototype (Epic 07 decides docking and grids).
// The grid is workspace state of the window's own chart (its host: `main`, or `chart-N` for a detached window):
// {arrangement, cells}. The host is cell 1; `cells` names the charts of the others. Every cell is a whole chart page
// (this same index.html with ?cell=<chart id>) in a same-origin iframe, so each cell has its own symbol, timeframe,
// indicators, drawings, replay and revisioned state, and the E1 crosshair and time sync work between cells as between
// windows (BroadcastChannel). The window's page becomes the container: its own chart is hidden and only lays out the
// cells, moves keyboard focus between them, and changes the arrangement through the host chart's state. The shell's
// IPC (bearer, reports) is the window's: a cell calls it through its parent, so it gets the window's label and grants.
// Keys: F6 / Shift+F6 next / previous chart, Alt+1..Alt+4 chart 1..4 (from anywhere in the window).
"use strict";
window.GRID = (() => {
  const q = new URLSearchParams(location.search);
  const ID = /^(main|chart-[0-9]{1,6}|b[0-9]{1,6})$/;
  const inFrame = window.parent !== window;
  let parentGrid = null;
  try { parentGrid = inFrame ? window.parent.GRID || null : null; } catch (e) { parentGrid = null; }
  const cell = parentGrid && ID.test(q.get("cell") || "") ? q.get("cell") : null;
  const ARR = { single: 1, "1x2": 2, "2x1": 2, "1x3": 3, "3x1": 3, "1+2": 3, "2x2": 4 };
  const NAMES = { single: "One chart", "1x2": "2 side by side (1x2)", "2x1": "2 stacked (2x1)",
                  "1x3": "3 side by side (1x3)", "3x1": "3 stacked (3x1)", "1+2": "1 large + 2 stacked",
                  "2x2": "4 in a 2x2 grid" };
  const g = { active: false, cell, host: null, grid: null, frames: [], focus: 0, labels: {}, api: null, path: null,
              report: () => {} };
  const tell = (what) => g.report({ kind: "grid", what, arrangement: g.grid && g.grid.arrangement,
                                    cells: g.grid ? shown(g.grid) : [], focus: g.focus + 1 });   // the shell's harness reads these

  function tauri() {          // a cell uses the window's IPC (its label and grants), through its parent
    if (cell) { try { if (window.parent.__TAURI_INTERNALS__) return window.parent.__TAURI_INTERNALS__; } catch (e) {} }
    return window.__TAURI_INTERNALS__;
  }
  // The window's webview bearer. The shell keeps one per window (label): a new bootstrap replaces it, so the cells
  // share the container's and renew it only if the one they were refused with is still the current one.
  let bootP = null, bootV = null;
  function bootstrap(renew, stale) {
    if (cell) return parentGrid.bootstrap(renew, stale);
    if (bootP && !(renew && bootV && bootV.bearer === stale)) return bootP;
    bootV = null;
    bootP = tauri().invoke("chart_bootstrap", {}).then((v) => (bootV = v), (e) => { bootP = null; throw e; });
    return bootP;
  }
  const shown = (gr) => [g.host, ...gr.cells.slice(0, (ARR[gr.arrangement] || 1) - 1)];
  const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props || {}); e.append(...kids); return e; };
  const say = (s) => { const x = document.getElementById("gridstatus"); if (x) x.textContent = s; };
  function describe(i) {
    const id = shown(g.grid)[i], l = g.labels[id];
    return `Chart ${i + 1} of ${shown(g.grid).length}${l ? ": " + l : ""} (${id})`;
  }

  // Ask the service to change the host chart's grid (read its revision, retry once on a conflict).
  async function setArrangement(arrangement, apiFn, path) {
    const api = apiFn || g.api, p = path || g.path;
    for (let i = 0; i < 2; i++) {
      const cur = await api(p);
      const r = await api(p, { expected_revision: cur.state.revision, grid: { arrangement } }, [400, 409]);
      if (r.status === 200) return r.body;
      if (r.status === 400) throw new Error(r.body.detail || r.body.error);
    }
    throw new Error("the chart kept changing; try again");
  }

  // ---- the container (the window's page when its chart shows a grid)
  function enter(state, opts) {
    if (cell || !state.grid || (ARR[state.grid.arrangement] || 1) < 2) return false;
    g.active = true; g.host = opts.cid; g.api = opts.api; g.path = opts.path; g.report = opts.report || g.report;
    document.body.classList.add("gridhost");
    const sel = el("select", { id: "gridarr", title: "Charts in this window (kept in the window chart's state)" });
    sel.setAttribute("aria-label", "Grid arrangement");
    for (const [k, v] of Object.entries(NAMES)) sel.add(new Option(v, k));
    sel.addEventListener("change", () => setArrangement(sel.value).then((r) => update(r.grid))
      .catch((e) => say("grid: " + e)));
    const bar = el("div", { id: "gridbar" },
      el("h1", {}, "Grid"), sel,
      el("span", { id: "gridstatus" }),
      el("span", { className: "gridhelp", textContent: "F6 / Shift+F6: next / previous chart. Alt+1 to Alt+4: chart 1 to 4." }));
    bar.setAttribute("role", "toolbar"); bar.setAttribute("aria-label", "Chart grid");
    const cells = el("div", { id: "gridcells" });
    const wrap = el("main", { id: "gridwrap" }, bar, cells);   // the page's own <main> (its chart) is hidden
    wrap.setAttribute("aria-label", "Charts in this window");
    document.body.append(wrap);
    bar.querySelector("#gridstatus").setAttribute("role", "status");
    document.addEventListener("keydown", (e) => { if (handleKey(e)) { e.preventDefault(); e.stopImmediatePropagation(); } }, true);
    update(state.grid);
    return true;
  }
  function update(gr) {
    if (!g.active) return;
    if (!gr || (ARR[gr.arrangement] || 1) < 2) { location.reload(); return; }   // back to one chart: the plain page
    const ids = shown(gr), same = g.grid && JSON.stringify(shown(g.grid)) === JSON.stringify(ids)
                                         && g.grid.arrangement === gr.arrangement;
    g.grid = gr;
    document.getElementById("gridarr").value = gr.arrangement;
    if (same) return;
    const box = document.getElementById("gridcells");
    box.className = "grid-" + gr.arrangement.replace("+", "p");
    box.setAttribute("aria-label", `${ids.length} charts: ${NAMES[gr.arrangement]}`);
    box.setAttribute("role", "group");
    const keep = new Map(g.frames.map((f) => [f.dataset.chart, f.closest(".cell")]));
    const sections = ids.map((id, i) => {
      let sec = keep.get(id);
      if (!sec) {
        const fr = el("iframe", { src: `index.html?cell=${encodeURIComponent(id)}` });
        fr.dataset.chart = id;
        sec = el("section", { className: "cell" },
          el("div", { className: "celltitle" }, el("span", { className: "cellnum" }), " ",
             el("span", { className: "celllabel" }), el("span", { className: "cellmark" })), fr);
        sec.addEventListener("pointerdown", () => noteFocus(id), true);
      }
      keep.delete(id);
      sec.dataset.index = i;
      sec.style.gridArea = "c" + (i + 1);
      return sec;
    });
    for (const old of keep.values()) old.remove();          // cells no longer shown (kept in the state for later)
    sections.forEach((sec, i) => {                          // moving an iframe in the DOM reloads it: cells that
      if (box.children[i] !== sec) box.insertBefore(sec, box.children[i] || null);   // keep their place stay put
    });
    g.frames = sections.map((s) => s.querySelector("iframe"));
    g.focus = Math.min(g.focus, ids.length - 1);
    relabel();
    tell("layout");
  }
  function relabel() {
    const ids = shown(g.grid);
    g.frames.forEach((fr, i) => {
      const sec = fr.closest(".cell"), on = i === g.focus, l = g.labels[ids[i]] || "";
      sec.classList.toggle("focused", on);
      sec.setAttribute("aria-label", describe(i));
      fr.title = describe(i);
      sec.querySelector(".cellnum").textContent = String(i + 1);
      sec.querySelector(".celllabel").textContent = `${l} · ${ids[i]}`;
      sec.querySelector(".cellmark").textContent = on ? " · focused" : "";   // the focus is said in text, not colour alone
    });
    say(`${describe(g.focus)} focused`);
  }
  function focusCell(i) {
    if (!g.active || !g.frames.length) return;
    g.focus = ((i % g.frames.length) + g.frames.length) % g.frames.length;
    const fr = g.frames[g.focus];
    try {
      fr.contentWindow.focus();
      const ch = fr.contentDocument && fr.contentDocument.getElementById("chart");
      if (ch) ch.focus(); else fr.focus();
    } catch (e) { fr.focus(); }
    relabel();
    tell("focus");
  }
  function noteFocus(id) {
    if (!g.active) return;
    const i = shown(g.grid).indexOf(id);
    if (i >= 0 && i !== g.focus) { g.focus = i; relabel(); tell("focus"); }
  }
  function noteState(id, s) {         // a cell's symbol and timeframe for its title; the host cell's grid
    if (!g.active) return;
    const l = `${s.symbol} ${s.timeframe}`;
    if (g.labels[id] !== l) { g.labels[id] = l; relabel(); }
    if (id === g.host && s.grid) update(s.grid);
  }
  function handleKey(e) {             // in the container or in a cell: true when it was a grid key
    if (e.key === "F6" && !e.ctrlKey && !e.altKey && !e.metaKey) { step(e.shiftKey ? -1 : 1); return true; }
    if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && /^[1-4]$/.test(e.key)) {
      const n = +e.key - 1;
      if (cell) parentGrid.focusCell(n); else focusCell(n);
      return true;
    }
    return false;
  }
  function step(d) { if (cell) parentGrid.step(d); else focusCell(g.focus + d); }
  // Proof 0C harness: the window's benchmark runs in every cell at once (each reports its own pan_zoom), or with
  // cells "focused" in the focused cell only (the others stay idle on screen).
  function bench(seconds, visible, cells) {
    let n = 0;
    for (const fr of cells === "focused" ? [g.frames[g.focus]] : g.frames) {
      try { if (fr.contentWindow.__clipperHarness.bench(seconds, visible)) n++; } catch (e) { /* not loaded yet */ }
    }
    return n > 0;
  }

  // ---- a cell (or a plain page)
  function cellInit() {
    if (!cell) return;
    document.body.classList.add("cell");
    document.addEventListener("keydown", (e) => { if (handleKey(e)) { e.preventDefault(); e.stopImmediatePropagation(); } }, true);
    window.addEventListener("focus", () => parentGrid.noteFocus(cell));
    document.addEventListener("focusin", () => parentGrid.noteFocus(cell));
    const t = document.getElementById("celltools");
    if (t) {
      t.hidden = false;
      t.addEventListener("click", () => {
        const on = !document.body.classList.contains("tools");
        document.body.classList.toggle("tools", on); t.setAttribute("aria-expanded", String(on));
      });
    }
  }
  // Every page: its chart's state was loaded or changed. A cell tells the container; a plain window whose chart
  // now has a grid (set from the CLI, an agent or another window) becomes the container.
  function stateChanged(id, s) {
    if (cell) { try { parentGrid.noteState(cell, s); } catch (e) { /* container gone */ } return; }
    if (!g.active && s.grid && (ARR[s.grid.arrangement] || 1) > 1) location.reload();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", cellInit); else cellInit();
  return Object.freeze({
    get active() { return g.active; }, cell, ARR, NAMES, tauri, bootstrap, enter, update, focusCell, noteFocus, noteState, step,
    stateChanged, setArrangement, bench, frames: () => g.frames.slice(), focused: () => g.focus,
  });
})();
