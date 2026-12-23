// D37 browser end-to-end check (dev tool, headless Chromium through spikes/00c/dev-browser.py; never the shell).
//   PLAYWRIGHT=<path to playwright package> [CHROME=<browser binary>] node d37_e2e.mjs [base url] [out dir]
// Uses its own chart (chart-900) and symbol (SYND), so a person's open SYNA chart is not disturbed, and deletes
// every drawing it made. Checks: the D37 indicators render in their panes, each drawing tool creates a drawing
// in the service, a second window sees it through the change feed, drag moves it (revision bump), Delete removes
// it in both windows, and the page logs no errors.
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT);
const BASE = process.argv[2] || "http://127.0.0.1:5174";
const OUT = process.argv[3] || ".";
const SYM = "SYND";
const url = `${BASE}/?chart=900&symbol=${SYM}&timeframe=5m&inds=ema:20,vwap,rmi:14:5,vdelta,cvd_est`;
const results = [];
const check = (name, ok, detail = "") => { results.push(!!ok); console.log(`${ok ? "PASS" : "FAIL"} ${name}${ok ? "" : "  " + detail}`); };
const api = async (path, body) => {
  const r = await fetch(BASE + path, body ? { method: "POST", headers: { "Content-Type": "application/json", Origin: BASE },
                                              body: JSON.stringify(body) } : {});
  return r.json();
};
// A chart change as another actor would make it: read the revision, retry if a window's own change got in first.
const setChart = async (id, fields) => {
  for (let i = 0; i < 6; i++) {
    const w = await api(`/v1/workspace/charts/${id}`);
    const r = await api(`/v1/workspace/charts/${id}`, { expected_revision: w.state.revision, ...fields });
    if (!r.error) return r;
    await new Promise((res) => setTimeout(res, 300));
  }
  throw new Error(`setChart ${id}: kept conflicting`);
};
const drawings = async () => (await api(`/v1/workspace/drawings?symbol=${SYM}`)).drawings;

const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME || undefined });
const ctx = await browser.newContext({ viewport: { width: 1400, height: 860 } });
const errors = [], notFound = [];
ctx.on("response", (r) => { if (r.status() === 404) notFound.push(new URL(r.url()).pathname); });
async function open() {
  const p = await ctx.newPage();
  p.on("pageerror", (e) => errors.push(String(e)));
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await p.goto(url);
  await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  return p;
}
for (const d of await drawings()) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });

const a = await open();
const panes = await a.evaluate(() => chart.panes().length);
check("indicator panes: price + RMI + delta + CVD", panes === 4, panes);
const hs = await a.evaluate(() => chart.panes().map((p) => p.getHeight()));
const tot = hs.reduce((x, y) => x + y, 0);
check("pane sizing: each indicator pane >= 90 px, price pane >= 40%",
      hs.slice(1).every((h) => h >= 89) && hs[0] >= 0.4 * tot, hs.join(","));
const many = await a.evaluate(() => paneHeights(600, 6));
check("pane sizing: too many panes share 60%, price keeps 40%",
      Math.abs(many[0] - 240) < 1e-6 && many.slice(1).every((h) => Math.abs(h - 60) < 1e-6), many.join(","));
// D2: zoomed out (5,000 bars in ~1,400 px) indicator lines are thinned; zoomed in they carry every point.
const thinOut = await a.evaluate(() => ({ k: thinLevel, n: indSeries.map((x) => [x.series.data().length, x.full.length])
  .concat([[volume.data().length, volFull.length]]) }));
check("zoomed out: indicator lines and volume thinned, first and last points kept", thinOut.k >= 2
      && thinOut.n.every(([d, f]) => d < f) && await a.evaluate(() => indSeries.every((x) => {
        const d = x.series.data(); return d[0].time === x.full[0].time && d[d.length - 1].time === x.full[x.full.length - 1].time; })),
      JSON.stringify(thinOut));
// D2 (lines): zoomed out, lines up to 2 px wide are drawn 1 px wide (a wide line costs several times more to draw in
// software rendering); each thinned point is a real point of the full line, at its time with its exact value.
const hair = await a.evaluate(() => indSeries.filter((x) => !x.histogram).map((x) => {
  const at = new Map(x.full.map((q) => [q.time, q.value]));
  return { id: x.id, k: thinLevel, chosen: x.width, shown: x.series.options().lineWidth,
           exact: x.series.data().every((q) => at.get(q.time) === q.value) }; }));
check("zoomed out: indicator lines drawn 1 px wide, every thinned point exact",
      hair.length >= 4 && hair.every((h) => h.k >= 2 && h.shown === 1 && h.exact), JSON.stringify(hair));
const bold = await a.evaluate(async () => {     // a bold style (3 px) keeps its width zoomed out (local only, not saved)
  const was = st.styles; st.styles = { ...was, "ema:20": { ...(was["ema:20"] || {}), width: 3 } }; drawIndicators(); await frame();
  const e = indSeries.find((x) => x.id === "ema:20"), out = { k: thinLevel, shown: e && e.series.options().lineWidth };
  st.styles = was; drawIndicators(); await frame(); return out; });
check("zoomed out: a line chosen wider than 2 px keeps its width", bold.k >= 2 && bold.shown === 3, JSON.stringify(bold));
// D2 (candles): zoomed out the main series is one OHLC bar per bucket (first open, highest high, lowest low, last
// close), every other bar whitespace, so the time scale still has every bar; the crosshair legend and the keyboard
// readout show the real bar under the pointer, not its bucket.
const agg = await a.evaluate(() => {
  const d = main.data(), k = mainK, n = bars.t.length, at = new Map(d.map((x) => [x.time, x]));
  let bad = 0;
  for (let s = 0; s < n; s += k) {
    const e = Math.min(n, s + k), x = at.get(bars.t[s]);
    if (!x || x.open !== bars.o[s] || x.close !== bars.c[e - 1] || x.high !== Math.max(...bars.h.slice(s, e))
        || x.low !== Math.min(...bars.l.slice(s, e))) bad++;
  }
  const ts = chart.timeScale(), idx = [1, k + 1, Math.floor(n / 2) + 1, n - 2].every((i) => ts.timeToIndex(bars.t[i], false) === i);
  return { k, real: d.length, n, bad, idx, last: d[d.length - 1].close === bars.c[n - 1] };
});
check("zoomed out: candles aggregated per bucket (first open, max high, min low, last close), every bar kept on the time scale",
      agg.k >= 2 && agg.real === Math.ceil(agg.n / agg.k) && agg.bad === 0 && agg.idx && agg.last, JSON.stringify(agg));
{
  await a.evaluate(() => { window.__xh = []; chart.subscribeCrosshairMove((q) => { if (q.time !== undefined)
    window.__xh.push({ t: q.time, legend: document.getElementById("legend").textContent }); }); });
  const box = await a.locator("#chart").boundingBox();
  for (let i = 0; i < 16; i++) { await a.mouse.move(box.x + box.width * 0.5 + i * 0.7, box.y + 150); await a.waitForTimeout(40); }
  const hv = await a.evaluate(() => {
    const starts = new Set(main.data().map((x) => x.time));
    return window.__xh.map((e) => { const i = bars.t.indexOf(e.t);
      return { i, inside: !starts.has(e.t), ok: e.legend.includes(`O${fmt(bars.o[i])}H${fmt(bars.h[i])}L${fmt(bars.l[i])}C${fmt(bars.c[i])}`)
        && e.legend.includes(`Vol${fmtVol(bars.v[i])}`) }; }); });
  check("zoomed out: the crosshair legend shows the real bar under the pointer, also inside a bucket",
        hv.length >= 4 && hv.every((e) => e.i >= 0 && e.ok) && hv.some((e) => e.inside), JSON.stringify(hv.slice(0, 8)));
  await a.mouse.move(box.x + box.width + 50, box.y - 50);
  const kb = await a.evaluate(async () => {
    const starts = new Set(main.data().map((x) => x.time));
    let j = Math.floor(bars.t.length / 2); while (starts.has(bars.t[j])) j++;   // a bar inside a bucket
    kbMove(j); await new Promise((r) => setTimeout(r, 300));
    const said = document.getElementById("announce").textContent;
    kbStop();
    return { j, said, want: `open ${fmt(bars.o[j])}, high ${fmt(bars.h[j])}, low ${fmt(bars.l[j])}, close ${fmt(bars.c[j])}`, k: thinLevel };
  });
  check("zoomed out: the keyboard readout reads the real bar inside a bucket", kb.k >= 2 && kb.said.includes(kb.want), JSON.stringify(kb));
  // Hysteresis: a zoom hovering at a level boundary re-sets the data at most once.
  const flap = await a.evaluate(async () => {
    const ts = chart.timeScale(), w = ts.width(), n = bars.t.length, edge = 2 ** (Math.log2(mainK) - 0.5) * w;
    let sets = 0; const orig = main.setData.bind(main); main.setData = (x) => { sets++; return orig(x); };
    for (let i = 0; i < 30; i++) {
      const span = Math.min(n - 1, edge * (i % 2 ? 1.04 : 0.96));
      ts.setVisibleLogicalRange({ from: n - 1 - span, to: n - 1 }); await frame();
    }
    main.setData = orig; ts.fitContent(); await frame();
    return { sets, edge };
  });
  check("zoomed out: a zoom hovering at a thinning level boundary does not re-set the candles each frame", flap.sets <= 1, JSON.stringify(flap));
}
await a.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: bars.t.length - 300, to: bars.t.length }));
await a.waitForTimeout(300);
const thinIn = await a.evaluate(() => ({ k: thinLevel, n: indSeries.map((x) => [x.series.data().length, x.full.length])
  .concat([[volume.data().length, volFull.length]]) }));
check("zoomed in: full indicator and volume data", thinIn.k === 1 && thinIn.n.every(([d, f]) => d === f), JSON.stringify(thinIn));
const widthIn = await a.evaluate(() => indSeries.filter((x) => !x.histogram).map((x) => [x.id, x.width, x.series.options().lineWidth]));
check("zoomed in: indicator lines back at their chosen width", widthIn.every(([, w, s]) => w === s) && widthIn.some(([, w]) => w > 1),
      JSON.stringify(widthIn));
const mainIn = await a.evaluate(() => ({ k: mainK, real: main.data().length, n: bars.t.length }));
check("zoomed in: every candle drawn again", mainIn.k === 1 && mainIn.real === mainIn.n, JSON.stringify(mainIn));
await a.evaluate(() => chart.timeScale().fitContent());
await a.waitForTimeout(300);
const legend = await a.textContent("#legend");
check("legend shows VWAP, RMI, delta and CVD estimate", /VWAP/.test(legend) && /RMI 14,5/.test(legend) && /Δ\s*-?\d/.test(legend)
      && /CVD est\./.test(legend), legend);
const titles = await a.evaluate(() => indSeries.map((s) => s.series.options().title).filter(Boolean));
check("panes say where delta comes from", titles.some((t) => /^Δ \(synthetic trades\)$/.test(t))
      && titles.some((t) => /^CVD est\. \(estimate from bars\)$/.test(t)), JSON.stringify(titles));

// add an indicator with its own parameters (EMA 21, RMI 10 -> canonical rmi:10:5), then remove it again
await a.click("#indmenu summary");
await a.selectOption("#addkind", "ema"); await a.fill("#addparams", "21"); await a.click("#addind");
await a.selectOption("#addkind", "rmi"); await a.fill("#addparams", "10"); await a.click("#addind");
await a.waitForTimeout(800);
let ids = await a.evaluate(() => [...st.inds]);
const ws = await api("/v1/workspace/charts/chart-900");
check("custom indicators added and canonical", ids.includes("ema:21") && ids.includes("rmi:10:5")
      && ws.state.indicators.includes("rmi:10:5"), JSON.stringify(ids));
check("custom indicators get menu checkboxes", await a.isChecked('#custominds input[value="rmi:10:5"]'));
const badBefore = await a.evaluate(() => st.inds.size);
await a.selectOption("#addkind", "ema"); await a.fill("#addparams", "9999"); await a.click("#addind");
await a.waitForTimeout(500);
check("out-of-range parameter refused", (await a.evaluate(() => st.inds.size)) === badBefore
      && /not valid/.test(await a.textContent("#status")), await a.textContent("#status"));
await a.uncheck('#custominds input[value="ema:21"]'); await a.uncheck('#custominds input[value="rmi:10:5"]');
await a.waitForTimeout(800);
ids = await a.evaluate(() => [...st.inds]);
check("custom indicators removed", !ids.includes("ema:21") && !ids.includes("rmi:10:5"), JSON.stringify(ids));
await a.click("#indmenu summary");

const b = await open();
// every point below sits in the price pane (top ~55% of the chart with three indicator panes, D1 sizing)
const box = await a.locator("#chart").boundingBox();
const at = (fx, fy) => ({ x: box.x + box.width * fx, y: box.y + box.height * fy });
async function place(tool, pts) {
  await a.click(`#drawtools button[data-tool="${tool}"]`);
  for (const p of pts) { const q = at(...p); await a.mouse.move(q.x, q.y); await a.mouse.click(q.x, q.y); await a.waitForTimeout(150); }
  await a.waitForTimeout(400);
}
await place("trend", [[0.30, 0.30], [0.55, 0.45]]);
let ds = await drawings();
check("trend line stored in the service", ds.length === 1 && ds[0].kind === "trend" && ds[0].points.length === 2, JSON.stringify(ds));
await b.waitForFunction(() => DRAW.count() === 1, null, { timeout: 30000 }).then(() => check("second window sees it", true),
  () => check("second window sees it", false));
const sel = await a.evaluate(() => [...DRAW._items.keys()]);
check("new drawing is selected", (await a.isEnabled("#drawdel")), sel);

// drag the trend line's body by +60 px, +30 px
const mid = at(0.425, 0.375);
await a.mouse.move(mid.x, mid.y); await a.mouse.down();
await a.mouse.move(mid.x + 30, mid.y + 15, { steps: 5 }); await a.mouse.move(mid.x + 60, mid.y + 30, { steps: 5 });
await a.mouse.up(); await a.waitForTimeout(600);
const after = (await drawings())[0];
check("drag moved it (revision 2, both points later)", after.revision === 2 && after.points[0].t > ds[0].points[0].t
      && after.points[1].t > ds[0].points[1].t, JSON.stringify(after));
const vr = await a.evaluate(() => chart.timeScale().getVisibleLogicalRange());
check("drag did not pan the chart", vr !== null, JSON.stringify(vr));

await place("ray", [[0.20, 0.48], [0.35, 0.42]]);
await place("hline", [[0.50, 0.25]]);
await place("rect", [[0.62, 0.20], [0.78, 0.40]]);
ds = await drawings();
check("ray, hline and rect stored", ["trend", "ray", "hline", "rect"].every((k) => ds.some((d) => d.kind === k)),
      JSON.stringify(ds.map((d) => d.kind)));
await b.waitForFunction(() => DRAW.count() === 4, null, { timeout: 30000 }).then(() => check("second window has all four", true),
  () => check("second window has all four", false));
await a.screenshot({ path: `${OUT}/d37-drawings.png` });

// select the rectangle by clicking inside it, delete with the Delete key
const inside = at(0.70, 0.30);
await a.mouse.click(inside.x, inside.y); await a.waitForTimeout(200);
await a.keyboard.press("Delete"); await a.waitForTimeout(600);
ds = await drawings();
check("Delete removed the rectangle", ds.length === 3 && !ds.some((d) => d.kind === "rect"), JSON.stringify(ds.map((d) => d.kind)));
await b.waitForFunction(() => DRAW.count() === 3, null, { timeout: 30000 }).then(() => check("second window drops it", true),
  () => check("second window drops it", false));

// the drawings list names the three left, and its buttons select (and bring into view) without the canvas
await a.click("#drawmenu summary");
const names = await a.$$eval("#drawlist li button:first-child", (bs) => bs.map((b) => b.textContent));
check("drawings list names the three left", names.length === 3 && names.some((n) => /^Horizontal line at /.test(n))
      && names.some((n) => /^Ray /.test(n)) && !names.some((n) => /^Rectangle /.test(n)), JSON.stringify(names));
await a.click('#drawlist li:has-text("Ray") button:first-child');
check("list selects a drawing", await a.isEnabled("#drawdel") &&
      (await a.getAttribute('#drawlist li:has-text("Ray") button:first-child', "aria-pressed")) === "true");
await a.click("#drawmenu summary");

// a stale revision from one window is a conflict; the page shows the latest instead of overwriting
const t0 = ds.find((d) => d.kind === "trend");
await api(`/v1/workspace/drawings/${t0.id}`, { expected_revision: t0.revision, style: { width: 4 } });
const conflict = await api(`/v1/workspace/drawings/${t0.id}`, { expected_revision: t0.revision, style: { width: 1 } });
check("stale write is refused", conflict.error === "conflict" && conflict.current.style.width === 4, JSON.stringify(conflict));

// timeframe change keeps drawings (time, price anchors)
await a.click('#tfs button[data-tf="15m"]');
await a.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent) && st.timeframe === "15m", null,
                        { timeout: 30000 });
check("drawings survive a timeframe change", await a.evaluate(() => DRAW.count()) === 3);
await a.screenshot({ path: `${OUT}/d37-drawings-15m.png` });

// B3: WMA on the price pane, Stochastic in its own pane with 80/20 guides, volume MA on the volume scale.
{
  const q = await ctx.newPage();
  q.on("pageerror", (e) => errors.push(String(e)));
  await q.goto(`${BASE}/?chart=904&symbol=SYNM&timeframe=5m&inds=wma:20,stoch:14:1:3,vma:20`);
  await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const got = await q.evaluate(() => ({ panes: chart.panes().length,
    series: indSeries.map((x) => [x.id, x.line, x.series.options().priceScaleId || "right", x.series.data().length > 0]),
    guides: indSeries.filter((x) => x.id.startsWith("stoch")).map((x) => x.series.priceLines().map((l) => l.options().price)) }));
  check("B3 indicators: stochastic own pane, vma on the volume scale, all drawn",
        got.panes === 2 && got.series.length === 4 && got.series.every((x) => x[3])
        && got.series.find((x) => x[0] === "vma:20")[2] === "vol"
        && JSON.stringify(got.guides) === JSON.stringify([[80, 20], []]), JSON.stringify(got));
  const lg = await q.textContent("#legend");
  check("B3 legend names WMA, STOCH and VMA", /WMA 20/.test(lg) && /STOCH k/.test(lg) && /VMA 20/.test(lg), lg);
  await q.screenshot({ path: `${OUT}/b3-synm-5m.png` });
  await q.close();
}
// E1: crosshair sync between windows on the same symbol (any timeframe), not to other symbols, no echo.
{
  for (const id of [905, 906, 907]) await setChart(`chart-${id}`, { sync: { link: null, crosshair: true, time: false } });
  const mk = async (id, sym, tf) => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(`${BASE}/?chart=${id}&symbol=${sym}&timeframe=${tf}&inds=`);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const x = await mk(905, "SYNM", "1m"), y = await mk(906, "SYNM", "15m"), z = await mk(907, "SYND", "1m");
  await x.evaluate(() => { window.__sent = 0; const pm = XH.postMessage.bind(XH); XH.postMessage = (m) => { window.__sent++; pm(m); }; });
  await y.evaluate(() => { window.__sent = 0; const pm = XH.postMessage.bind(XH); XH.postMessage = (m) => { window.__sent++; pm(m); }; });
  const xb = await x.locator("#chart").boundingBox();
  await x.mouse.move(xb.x + xb.width * 0.5, xb.y + xb.height * 0.3);
  await x.mouse.move(xb.x + xb.width * 0.52, xb.y + xb.height * 0.3);
  await x.waitForTimeout(400);
  const hovered = await x.evaluate((px) => chart.timeScale().coordinateToTime(px), xb.width * 0.52);
  const yShown = await y.evaluate(() => xhShown), zShown = await z.evaluate(() => xhShown);
  check("crosshair reaches the 15m window at the bar containing the hovered minute",
        yShown !== null && hovered !== null && yShown <= hovered && hovered < yShown + 900, `${hovered} ${yShown}`);
  check("crosshair does not reach another symbol", zShown === null, zShown);
  check("no echo: the receiving window sends nothing", await y.evaluate(() => window.__sent) === 0,
        await y.evaluate(() => window.__sent));
  await x.mouse.move(xb.x + xb.width * 0.5, xb.y - 30);       // leave the chart
  await x.waitForTimeout(400);
  check("leaving the chart clears the other window", await y.evaluate(() => xhShown) === null);
  for (const q of [x, y, z]) await q.close();
}
// C2: undo/redo of this window's drawing changes, under revision checks.
{
  const U = "SYNC";
  for (const d of (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings)
    await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  const u = await ctx.newPage(); u.on("pageerror", (e) => errors.push(String(e)));
  await u.goto(`${BASE}/?chart=912&symbol=${U}&timeframe=1h&inds=`);
  await u.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const ub = await u.locator("#chart").boundingBox();
  const uat = (fx, fy) => ({ x: ub.x + ub.width * fx, y: ub.y + ub.height * fy });
  await u.click('#drawtools button[data-tool="trend"]');
  for (const p of [[0.3, 0.3], [0.5, 0.4]]) { const q = uat(...p); await u.mouse.move(q.x, q.y); await u.mouse.click(q.x, q.y); await u.waitForTimeout(150); }
  await u.waitForTimeout(400);
  const listU = async () => (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings;
  let d0 = (await listU())[0];
  const mid = uat(0.4, 0.35);
  await u.mouse.move(mid.x, mid.y); await u.mouse.down();
  await u.mouse.move(mid.x + 40, mid.y + 20, { steps: 6 }); await u.mouse.up(); await u.waitForTimeout(600);
  const d1 = (await listU())[0];
  check("undo: the drag moved the line", d1 && JSON.stringify(d1.points) !== JSON.stringify(d0.points));
  await u.keyboard.press("Control+z"); await u.waitForTimeout(600);
  const d2 = (await listU())[0];
  check("Ctrl+Z puts the dragged line back", d2 && JSON.stringify(d2.points) === JSON.stringify(d0.points),
        JSON.stringify([d0.points, d2 && d2.points]));
  await u.keyboard.press("Control+Shift+z"); await u.waitForTimeout(600);
  const d3 = (await listU())[0];
  check("Ctrl+Shift+Z moves it again", d3 && JSON.stringify(d3.points) === JSON.stringify(d1.points));
  await u.click("#drawdel"); await u.waitForTimeout(600);
  check("deleted", (await listU()).length === 0);
  await u.click("#drawundo"); await u.waitForTimeout(800);
  const back = await listU();
  check("undo of a delete draws it again (new id, same points)", back.length === 1 && back[0].id !== d3.id
        && JSON.stringify(back[0].points) === JSON.stringify(d1.points), JSON.stringify(back));
  // another actor changes it: this window's next undo (of the delete's undo = delete again via redo, or the move)
  // must not overwrite it
  await api(`/v1/workspace/drawings/${back[0].id}`, { expected_revision: back[0].revision, style: { color: "#ff0000" } });
  await u.waitForFunction(() => [...DRAW._items.values()].some((d) => d.style && d.style.color === "#ff0000"), null,
    { timeout: 30000 }).catch(() => {});
  const depth = await u.evaluate(() => DRAW._undoDepth());
  await u.click("#drawundo"); await u.waitForTimeout(600);
  const after = await listU();
  check("undo refuses over a change made elsewhere", after.length === 1 && after[0].style.color === "#ff0000"
        && /changed or deleted elsewhere/.test(await u.textContent("#status")), JSON.stringify([depth, after, await u.textContent("#status")]));
  for (const d of after) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  // Extended line: drawn through two points; a click well beyond both (on the line's extension) still selects it.
  await u.keyboard.press("Escape");
  await u.click('#drawtools button[data-tool="xline"]');
  for (const p of [[0.40, 0.30], [0.50, 0.35]]) { const q = uat(...p); await u.mouse.move(q.x, q.y); await u.mouse.click(q.x, q.y); await u.waitForTimeout(150); }
  await u.waitForTimeout(500);
  const xl = await listU();
  check("extended line stored", xl.length === 1 && xl[0].kind === "xline", JSON.stringify(xl));
  await u.keyboard.press("Escape"); await u.waitForTimeout(200);
  const far = uat(0.70, 0.45), near = uat(0.20, 0.20);
  await u.mouse.click(far.x, far.y); await u.waitForTimeout(300);
  const selFar = await u.isEnabled("#drawdel");
  await u.keyboard.press("Escape"); await u.waitForTimeout(200);
  await u.mouse.click(near.x, near.y); await u.waitForTimeout(300);
  check("extended line selectable beyond both points, both ways", selFar && await u.isEnabled("#drawdel"));
  for (const d of await listU()) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  await u.close();
}
// D4: compare symbols are lines in percent from the chart's state; a second window follows; removing restores the
// chosen price scale.
{
  const url911 = `${BASE}/?chart=911&symbol=SYNM&timeframe=1h&inds=`;
  const w0 = await api("/v1/workspace/charts/chart-911");
  if (w0.state && w0.state.compare && w0.state.compare.length)
    await api("/v1/workspace/charts/chart-911", { expected_revision: w0.state.revision, compare: [] });
  const open911 = async () => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(url911);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const c1 = await open911(), c2 = await open911();
  await c1.click("#cmpmenu summary");
  await c1.selectOption("#cmpsym", "SYNA");
  await c1.click("#cmpadd");
  await c1.waitForFunction(() => cmpSeries.length === 1, null, { timeout: 15000 });
  const v = await c1.evaluate(() => ({ mode: chart.priceScale("right").options().mode, n: cmpSeries[0].points,
    sym: cmpSeries[0].sym, scaleDisabled: document.getElementById("scale").disabled,
    times: cmpSeries[0].series.data().every((d) => bars.t.includes(d.time)) }));
  check("compare adds a percent line on the main bars' times", v.mode === 2 && v.sym === "SYNA" && v.n > 0 && v.times
        && v.scaleDisabled, JSON.stringify(v));
  let ws1;
  for (let i = 0; i < 25; i++) {                     // the page draws first and pushes in the background
    ws1 = await api("/v1/workspace/charts/chart-911");
    if (ws1.state.compare.length) break;
    await c1.waitForTimeout(200);
  }
  check("compare stored in the chart state", JSON.stringify(ws1.state.compare) === '["SYNA"]', JSON.stringify(ws1.state.compare));
  await c2.waitForFunction(() => cmpSeries.length === 1 && cmpSeries[0].sym === "SYNA", null, { timeout: 30000 })
    .then(() => check("second window follows the compare list", true), () => check("second window follows the compare list", false));
  // merge check (12-23, D6 with D4): in a zone other than UTC the compare line sits on the main series' view times
  {
    const r0 = (await api("/v1/workspace/charts/chart-911")).state.revision;
    await api("/v1/workspace/charts/chart-911", { expected_revision: r0, timezone: "America/New_York" });
    const ok = await c1.waitForFunction(() => tzName === "America/New_York" && cmpSeries.length === 1 && vt[0] !== bars.t[0]
      && cmpSeries[0].series.data().length > 0 && cmpSeries[0].series.data().every((d) => vt.includes(d.time)), null, { timeout: 30000 })
      .then(() => true, () => false);
    const z = await c1.evaluate(() => ({ tz: tzName, n: cmpSeries.length && cmpSeries[0].series.data().length,
      off: cmpSeries.length ? cmpSeries[0].series.data().filter((d) => !vt.includes(d.time)).length : -1 }));
    check("compare line on view times in America/New_York", ok, JSON.stringify(z));
    const r1 = (await api("/v1/workspace/charts/chart-911")).state.revision;
    await api("/v1/workspace/charts/chart-911", { expected_revision: r1, timezone: "UTC" });
    await c1.waitForFunction(() => tzName === "UTC", null, { timeout: 15000 }).catch(() => {});
    await c1.waitForTimeout(400);
  }
  await c1.click('#cmplist button[data-sym="SYNA"]');
  await c1.waitForTimeout(600);
  const g = await c1.evaluate(() => ({ n: cmpSeries.length, mode: chart.priceScale("right").options().mode,
    want: +document.getElementById("scale").value, disabled: document.getElementById("scale").disabled }));
  check("removing the last symbol restores the chosen scale", g.n === 0 && g.mode === g.want && !g.disabled, JSON.stringify(g));
  await c1.close(); await c2.close();
}
// D4 follow-ups from the native check: an indicator pane made while compare is on stays linear after compare goes;
// compare lines are thinned with the rest at 10k bars.
{
  const c3 = await ctx.newPage(); c3.on("pageerror", (e) => errors.push(String(e)));
  await setChart("chart-913", { compare: [], styles: {}, indicators: ["rsi:14"], timeframe: "1m", symbol: "SYNM" });
  await c3.goto(`${BASE}/?chart=913&symbol=SYNM&timeframe=1m&count=10000&inds=rsi:14`);
  await c3.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await c3.waitForTimeout(1000);
  await setChart("chart-913", { compare: ["SYNA"], styles: { "rsi:14": { hidden: true } } });
  await c3.waitForFunction(() => cmpSeries.length === 1, null, { timeout: 30000 });
  await c3.evaluate(() => chart.timeScale().fitContent()); await c3.waitForTimeout(800);
  const th = await c3.evaluate(() => ({ shown: cmpSeries[0].series.data().length, full: cmpSeries[0].full.length, k: thinLevel }));
  check("compare lines are thinned when zoomed out", th.k > 1 && th.shown < th.full, JSON.stringify(th));
  await setChart("chart-913", { compare: [], styles: {} });
  await c3.waitForFunction(() => cmpSeries.length === 0 && chart.panes().length === 2, null, { timeout: 30000 }).catch(() => {});
  const modes = await c3.evaluate(() => chart.panes().map((_, i) => chart.priceScale("right", i).options().mode));
  check("after compare, the price pane and the indicator pane are linear", JSON.stringify(modes) === "[0,0]", JSON.stringify(modes));
  await c3.close();
}
// D6 (part): light theme from the button; page colours and chart background follow; kept after a reload; back to dark.
{
  const t = await ctx.newPage(); t.on("pageerror", (e) => errors.push(String(e)));
  const url = `${BASE}/?chart=914&symbol=SYNM&timeframe=1h&inds=ema:20,rsi:14`;
  await t.goto(url);
  await t.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const look = () => t.evaluate(() => ({ theme: document.documentElement.dataset.theme,
    body: getComputedStyle(document.body).backgroundColor, chart: chart.options().layout.background.color }));
  const d0 = await look();
  await t.click("#theme"); await t.waitForTimeout(300);
  const l1 = await look();
  check("light theme: page and chart switch", d0.theme === "dark" && l1.theme === "light" && l1.body === "rgb(255, 255, 255)"
        && l1.chart === "#ffffff", JSON.stringify([d0, l1]));
  await t.screenshot({ path: `${OUT}/light.png` });
  const auto = await t.evaluate(() => { const b = document.getElementById("auto"), cs = getComputedStyle(b);
    return [cs.color, getComputedStyle(document.body).backgroundColor, b.getAttribute("aria-pressed")]; });
  check("light theme: a pressed button's text is not white on white", auto[0] !== "rgb(255, 255, 255)", JSON.stringify(auto));
  await t.reload();
  await t.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  check("light theme kept after a reload", (await look()).theme === "light");
  await t.keyboard.press("Alt+l"); await t.waitForTimeout(300);
  const d2 = await look();
  check("Alt+L goes back to dark", d2.theme === "dark" && d2.chart === "#0f1117", JSON.stringify(d2));
  await t.close();
}
// E2 (part): save this chart's indicators and styles as a template; another window's chart applies it; delete it.
{
  for (const t of (await api("/v1/workspace/templates")).templates)
    await api("/v1/workspace/templates", { name: t.name, delete: true, expected_revision: t.revision });
  await setChart("chart-916", { indicators: ["ema:20", "rmi:14:5"], styles: { "ema:20": { colors: ["#00e5ff"], width: 3 } },
                                symbol: "SYNM", timeframe: "1h", compare: [] });
  await setChart("chart-917", { indicators: ["rsi:14"], styles: {}, symbol: "SYNM", timeframe: "1h", compare: [] });
  const openC = async (n) => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(`${BASE}/?chart=${n}`);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const ta = await openC(916), tb = await openC(917);
  await ta.click("#tplmenu summary"); await ta.waitForTimeout(400);
  await ta.fill("#tplname", "Momentum test");
  await ta.click("#tplsave"); await ta.waitForTimeout(600);
  const saved = (await api("/v1/workspace/templates")).templates;
  check("template saved from the page", saved.length === 1 && saved[0].name === "Momentum test"
        && JSON.stringify(saved[0].indicators) === '["ema:20","rmi:14:5"]' && saved[0].styles["ema:20"].width === 3,
        JSON.stringify(saved));
  await tb.click("#tplmenu summary"); await tb.waitForTimeout(600);
  await tb.click('#tpllist button[data-apply="Momentum test"]');
  await tb.waitForTimeout(1000);
  const sb = (await api("/v1/workspace/charts/chart-917")).state;
  const drawn = await tb.evaluate(() => indSeries.filter((x) => x.id === "ema:20").map((x) => [x.series.options().color, x.series.options().lineWidth]));
  check("another window applies it: chart state and drawing", JSON.stringify(sb.indicators) === '["ema:20","rmi:14:5"]'
        && sb.styles["ema:20"].width === 3 && JSON.stringify(drawn) === '[["#00e5ff",3]]', JSON.stringify([sb, drawn]));
  await tb.click('#tpllist button[data-del="Momentum test"]'); await tb.waitForTimeout(600);
  check("template deleted from the page", (await api("/v1/workspace/templates")).templates.length === 0);
  await ta.close(); await tb.close();
}
// E2: saved layouts. A layout saved from the page holds its chart's whole state (read by the service); every field is
// changed; applying it from the keyboard restores them in the service and on the page. A layout of two charts saved
// and applied through the service restores both, one revisioned change per chart. The browser has no shell: the
// page says windows open only there (the native check covers windows).
{
  const layouts = async () => (await api("/v1/workspace/layouts")).layouts;
  for (const l of await layouts()) await api("/v1/workspace/layouts", { name: l.name, action: "delete", expected_revision: l.revision });
  const saved = { symbol: "SYNB", timeframe: "15m", chart_type: "ha", indicators: ["ema:50", "macd:12:26:9"],
                  styles: { "ema:50": { colors: ["#ff9800"], width: 3 } }, compare: ["SYNA"], timezone: "Asia/Tokyo",
                  sync: { link: "B", crosshair: false, time: true }, sessions: { breaks: false, shading: true },
                  grid: { arrangement: "single", cells: [] } };          // E3: a window's grid is in its state too
  await setChart("chart-940", saved);
  const lp = await ctx.newPage();
  lp.on("pageerror", (e) => errors.push(String(e)));
  lp.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await lp.goto(`${BASE}/?chart=940`);
  await lp.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await lp.focus("#lytmenu summary"); await lp.keyboard.press("Enter"); await lp.waitForTimeout(500);
  await lp.focus("#lytname"); await lp.keyboard.type("E2 test"); await lp.keyboard.press("Enter");
  await lp.waitForFunction(() => /layout E2 test saved/.test(document.getElementById("status").textContent), null, { timeout: 10000 });
  const L = await api(`/v1/workspace/layouts?name=${encodeURIComponent("E2 test")}`);
  const pick = (x) => Object.fromEntries(Object.keys(saved).map((k) => [k, x[k]]));
  check("E2: layout saved from the page (keyboard) holds the chart's whole state from the service",
        L.windows?.length === 1 && L.windows[0].chart_id === "chart-940" && JSON.stringify(L.windows[0].state) === JSON.stringify(pick(saved)),
        JSON.stringify(L));
  await setChart("chart-940", { symbol: "SYNM", timeframe: "1h", chart_type: "line", indicators: ["rsi:14"], styles: {},
                                compare: [], timezone: "UTC", sync: { link: null, crosshair: true, time: false },
                                sessions: { breaks: true, shading: false } });
  await lp.waitForFunction(() => st.symbol === "SYNM" && st.ctype === "line", null, { timeout: 15000 });
  await lp.focus("#lytmenu summary"); await lp.keyboard.press("Enter"); await lp.keyboard.press("Enter"); // close, reopen
  await lp.waitForSelector('#lytlist button[data-apply="E2 test"]');
  await lp.evaluate(() => { window.__said = []; new MutationObserver(() => window.__said.push(document.getElementById("status").textContent))
    .observe(document.getElementById("status"), { childList: true, characterData: true, subtree: true }); });
  await lp.focus('#lytlist button[data-apply="E2 test"]'); await lp.keyboard.press("Enter");
  await lp.waitForFunction(() => st.symbol === "SYNB" && st.ctype === "ha" && tzName === "Asia/Tokyo"
    && /bars in/.test(document.getElementById("status").textContent) && indSeries.some((x) => x.id === "ema:50"), null, { timeout: 30000 })
    .catch(() => {});
  const after = (await api("/v1/workspace/charts/chart-940")).state;
  const pg = await lp.evaluate(() => ({ sym: st.symbol, tf: st.timeframe, ct: st.ctype, inds: [...st.inds], tz: tzName,
    cmp: st.compare, link: st.sync.link, ema: indSeries.filter((x) => x.id === "ema:50").map((x) => [x.series.options().color, x.series.options().lineWidth]),
    status: window.__said.join(" | ") }));
  check("E2: applying it from the keyboard restores every field in the service and on the page",
        JSON.stringify(pick(after)) === JSON.stringify(pick(saved)) && pg.sym === "SYNB" && pg.tf === "15m" && pg.ct === "ha"
        && JSON.stringify(pg.inds) === '["ema:50","macd:12:26:9"]' && pg.tz === "Asia/Tokyo" && JSON.stringify(pg.cmp) === '["SYNA"]'
        && pg.link === "B" && JSON.stringify(pg.ema) === '[["#ff9800",3]]', JSON.stringify({ after: pick(after), pg }));
  check("E2: outside the shell the page says windows open only there", /windows open only in the shell/.test(pg.status), pg.status);
  // two charts through the service (the agents' and CLI's path)
  await setChart("chart-941", { symbol: "SYND", timeframe: "5m", chart_type: "bars", indicators: ["bb:20:2"], styles: {}, compare: [],
                                timezone: "Europe/London", sync: { link: null, crosshair: true, time: false }, sessions: { breaks: true, shading: true } });
  await setChart("chart-942", { symbol: "SYNA", timeframe: "1d", chart_type: "area", indicators: [], styles: {}, compare: ["SYNB"],
                                timezone: "UTC", sync: { link: "B", crosshair: true, time: false }, sessions: { breaks: true, shading: true } });
  const two = await api("/v1/workspace/layouts", { name: "E2 two", action: "save",
    windows: [{ chart_id: "chart-941", x: 10, y: 20, w: 900, h: 600 }, "chart-942"] });
  const s941 = pick((await api("/v1/workspace/charts/chart-941")).state), s942 = pick((await api("/v1/workspace/charts/chart-942")).state);
  await setChart("chart-941", { symbol: "SYNM", chart_type: "candles", timezone: "UTC" });
  await setChart("chart-942", { timeframe: "1h", compare: [] });
  const r941 = (await api("/v1/workspace/charts/chart-941")).state.revision, r942 = (await api("/v1/workspace/charts/chart-942")).state.revision;
  const ap = await api("/v1/workspace/layouts", { name: "E2 two", action: "apply" });
  const a941 = (await api("/v1/workspace/charts/chart-941")).state, a942 = (await api("/v1/workspace/charts/chart-942")).state;
  check("E2: a two-chart layout applied through the service restores both, one revision each, geometry in the window set",
        two.revision === 1 && JSON.stringify(pick(a941)) === JSON.stringify(s941) && JSON.stringify(pick(a942)) === JSON.stringify(s942)
        && a941.revision === r941 + 1 && a942.revision === r942 + 1 && ap.windows[0].w === 900 && !("x" in ap.windows[1]),
        JSON.stringify({ ap, a941: pick(a941), s941 }));
  // the menu lists both; delete from the page
  await lp.focus("#lytmenu summary"); await lp.keyboard.press("Enter"); await lp.keyboard.press("Enter");
  await lp.waitForSelector('#lytlist button[data-del="E2 two"]');
  const listed = await lp.evaluate(() => [...document.querySelectorAll("#lytlist button[data-apply]")].map((b) => b.dataset.apply));
  await lp.click('#lytlist button[data-del="E2 two"]'); await lp.waitForTimeout(600);
  await lp.click('#lytlist button[data-del="E2 test"]'); await lp.waitForTimeout(600);
  check("E2: the menu lists the layouts; deleted from the page", JSON.stringify(listed) === '["E2 test","E2 two"]'
        && (await layouts()).length === 0, JSON.stringify(listed));
  await lp.close();
}
// D3: search box opens a symbol from its description. D5: SYNU (sessioned) shows session breaks and extended-hours
// shading from the service's marks; Alt+B turns them off and on. B2: VWAP there anchors on the session.
{
  await setChart("chart-918", { symbol: "SYNA", timeframe: "5m", indicators: ["vwap"], styles: {}, compare: [] });
  const z = await ctx.newPage(); z.on("pageerror", (e) => errors.push(String(e)));
  await z.goto(`${BASE}/?chart=918`);
  await z.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await z.fill("#symsearch", "new york"); await z.waitForTimeout(600);
  const opts = await z.evaluate(() => [...document.querySelectorAll("#symresults [role=option] .s")].map((o) => o.textContent));
  check("search suggests SYNU for 'new york'", JSON.stringify(opts) === '["SYNU"]', JSON.stringify(opts));
  await z.press("#symsearch", "Enter");
  await z.waitForFunction(() => st.symbol === "SYNU" && /bars in/.test(document.getElementById("status").textContent), null,
    { timeout: 30000 }).catch(() => {});
  let ws = (await api("/v1/workspace/charts/chart-918")).state;
  for (let i = 0; i < 20 && ws.symbol !== "SYNU"; i++) { await z.waitForTimeout(200); ws = (await api("/v1/workspace/charts/chart-918")).state; }
  check("Enter opens it on the chart (state follows)", ws.symbol === "SYNU", ws.symbol);
  await z.waitForTimeout(800);
  const m = await z.evaluate(() => ({ cal: bars.sessions.calendar, br: bars.sessions.breaks.length, ext: bars.sessions.extended.length,
    n: bars.t.length, on: SESS.on(), pressed: document.getElementById("sessions").getAttribute("aria-pressed") }));
  check("SYNU marks: ETH calendar, breaks and extended bars", m.cal === "us-equity-eth" && m.br > 0 && m.ext > 0 && m.ext < m.n
        && m.on && m.pressed === "true", JSON.stringify(m));
  await z.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: bars.t.length - 400, to: bars.t.length }));
  await z.waitForTimeout(500);
  await z.screenshot({ path: `${OUT}/sessions-synu.png` });
  const vw = await z.evaluate(() => (indData.indicators.find((x) => x.kind === "vwap") || {}).session);
  check("VWAP on SYNU anchors on the ETH session", vw && vw.calendar === "us-equity-eth", JSON.stringify(vw));
  await z.keyboard.press("Escape");
  await z.keyboard.press("Alt+b"); await z.waitForTimeout(200);
  const off = await z.evaluate(() => [SESS.on(), document.getElementById("sessions").getAttribute("aria-pressed")]);
  await z.keyboard.press("Alt+b"); await z.waitForTimeout(200);
  check("Alt+B turns session marks off and on", JSON.stringify(off) === '[false,"false"]' && await z.evaluate(() => SESS.on()));
  const syna = await (await fetch(`${BASE}/v1/bars?symbol=SYNA&timeframe=1h&count=100`)).json();
  check("a 24/7 symbol: breaks at each UTC day, nothing extended", syna.sessions.calendar === "utc-day"
        && syna.sessions.breaks.length >= 4 && syna.sessions.extended.length === 0, JSON.stringify(syna.sessions));
  await z.close();
}
// D7 (part): the chart from the keyboard; each bar is read out through a polite live region.
{
  await setChart("chart-919", { symbol: "SYNM", timeframe: "1h", indicators: ["ema:20"], styles: {}, compare: [] });
  const k = await ctx.newPage(); k.on("pageerror", (e) => errors.push(String(e)));
  await k.goto(`${BASE}/?chart=919`);
  await k.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await k.focus("#chart");
  await k.keyboard.press("ArrowLeft"); await k.waitForTimeout(400);
  const a1 = await k.evaluate(() => [kbIndex, document.getElementById("announce").textContent]);
  check("arrow key starts at the last bar on screen and reads it", a1[0] !== null && /^SYNM 1h, \d{4}-\d\d-\d\d \d\d:\d\d UTC: open .* close .* volume .*EMA 20 /.test(a1[1]),
        JSON.stringify(a1));
  await k.keyboard.press("Shift+ArrowLeft"); await k.waitForTimeout(400);
  const a2 = await k.evaluate(() => [kbIndex, document.getElementById("announce").textContent, document.getElementById("legend").textContent]);
  const t2 = await k.evaluate((i) => new Date(bars.t[i] * 1000).toISOString().slice(0, 16).replace("T", " "), a2[0]);
  check("Shift+Left steps ten bars; legend and reading follow", a2[0] === a1[0] - 10 && a2[1].includes(t2), JSON.stringify([a1[0], a2[0], t2]));
  const lr = await k.evaluate(() => document.getElementById("legend").getAttribute("aria-live"));
  check("visual legend is not a live region (pointer moves are not read)", lr === "off");
  await k.keyboard.press("Escape"); await k.waitForTimeout(200);
  check("Escape stops", await k.evaluate(() => kbIndex === null));
  await k.close();
}
// C3 (part): vertical line (1 click), Fib retracement (2), parallel channel (3); a click inside the channel selects it.
{
  const U = "SYNB";
  for (const d of (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings)
    await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  await setChart("chart-920", { symbol: U, timeframe: "1h", indicators: [], styles: {}, compare: [] });
  const g = await ctx.newPage(); g.on("pageerror", (e) => errors.push(String(e)));
  await g.goto(`${BASE}/?chart=920`);
  await g.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const gb = await g.locator("#chart").boundingBox();
  const gat = (fx, fy) => ({ x: gb.x + gb.width * fx, y: gb.y + gb.height * fy });
  const clicks = async (tool, pts) => { await g.click(`#drawtools button[data-tool="${tool}"]`);
    for (const p of pts) { const q = gat(...p); await g.mouse.move(q.x, q.y); await g.mouse.click(q.x, q.y); await g.waitForTimeout(150); }
    await g.waitForTimeout(500); };
  await clicks("vline", [[0.2, 0.5]]);
  await clicks("fib", [[0.3, 0.75], [0.45, 0.2]]);
  await clicks("channel", [[0.55, 0.6], [0.8, 0.4], [0.8, 0.25]]);
  const got = (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.map((d) => [d.kind, d.points.length]).sort();
  check("vline, fib and channel placed and stored", JSON.stringify(got) === '[["channel",3],["fib",2],["vline",1]]', JSON.stringify(got));
  await g.keyboard.press("Escape"); await g.waitForTimeout(200);
  const inside = gat(0.7, 0.4);
  await g.mouse.click(inside.x, inside.y); await g.waitForTimeout(300);
  const selKind = await g.evaluate(() => { const b = document.querySelector('#drawlist button[aria-pressed="true"]'); return b && b.textContent; });
  check("a click inside the channel selects it", selKind && selKind.startsWith("Parallel channel"), selKind);
  // Position: entry, target, stop by three clicks; a stop on the target's side is refused on the page; the list
  // names it long with its R:R.
  await clicks("position", [[0.15, 0.55], [0.3, 0.3], [0.3, 0.4]]);      // third click is on the target's side
  const said3 = await g.evaluate(() => document.getElementById("status").textContent);
  check("position: a stop on the target's side is refused", /other side of the entry/.test(said3), said3);
  const s3 = gat(0.3, 0.7); await g.mouse.move(s3.x, s3.y); await g.mouse.click(s3.x, s3.y); await g.waitForTimeout(600);
  const posd = (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.filter((d) => d.kind === "position");
  check("position: stored, target above the entry, stop below, stop at the target's time", posd.length === 1
        && posd[0].points[1].p > posd[0].points[0].p && posd[0].points[2].p < posd[0].points[0].p
        && posd[0].points[2].t === posd[0].points[1].t, JSON.stringify(posd));
  const plist = await g.evaluate(() => [...document.querySelectorAll("#drawlist button")].map((b) => b.textContent).join("|"));
  check("position: listed as long with R:R", /Long [\d.]+ · R:R [\d.]+/.test(plist), plist);
  // Note: click a point, type, Enter; stored with its text and listed by it. Esc in the box adds nothing.
  await clicks("note", [[0.65, 0.75]]);
  check("note: the text box opens and has focus", await g.evaluate(() => !document.getElementById("notebox").hidden
        && document.activeElement && document.activeElement.id === "notetext"));
  await g.keyboard.type("support <b>here</b>"); await g.keyboard.press("Enter"); await g.waitForTimeout(600);
  const notes = (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.filter((d) => d.kind === "note");
  check("note: stored with its text, as text", notes.length === 1 && notes[0].style.text === "support <b>here</b>", JSON.stringify(notes));
  const listed = await g.evaluate(() => [...document.querySelectorAll("#drawlist button")].map((b) => b.textContent).join("|"));
  check("note: listed by its text, no markup made", listed.includes("“support <b>here</b>”")
        && !(await g.evaluate(() => document.querySelector("#drawlist b"))), listed);
  await clicks("note", [[0.1, 0.2]]);
  await g.keyboard.type("dropped"); await g.keyboard.press("Escape"); await g.waitForTimeout(400);
  check("note: Esc adds nothing", (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.filter((d) => d.kind === "note").length === 1);
  // Measure: two clicks show the change, percent, bars and time; nothing is saved; Esc clears it.
  const nBefore = (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.length;
  await clicks("measure", [[0.3, 0.7], [0.5, 0.3]]);
  const said = await g.evaluate(() => document.getElementById("announce").textContent);
  check("measure: price change, percent, bars and time", /^measure: \+[\d.]+ \(\+[\d.]+%\) · \d+ bars · /.test(said), said);
  check("measure: nothing saved", (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings.length === nBefore);
  await g.screenshot({ path: `${OUT}/c3-drawings.png` });
  await g.keyboard.press("Escape");
  for (const d of (await api(`/v1/workspace/drawings?symbol=${U}`)).drawings)
    await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  await g.close();
}
// E1 (rest): Sync time. A wheel zoom on one chart moves another window (other timeframe) to the same time range;
// with Sync time off in the second window it stays put.
{
  const unl = { link: null, crosshair: true, time: false };
  await setChart("chart-921", { symbol: "SYNM", timeframe: "1h", indicators: [], styles: {}, compare: [], sync: unl });
  await setChart("chart-922", { symbol: "SYNM", timeframe: "15m", indicators: [], styles: {}, compare: [], sync: unl });
  const openP = async (n) => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(`${BASE}/?chart=${n}`);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const sa = await openP(921), sb = await openP(922);
  for (const q of [sa, sb]) if (await q.getAttribute("#timesync", "aria-pressed") !== "true") await q.click("#timesync");
  const range = (q) => q.evaluate(() => { const v = chart.timeScale().getVisibleLogicalRange(); return [timeAt(v.from), timeAt(v.to)]; });
  const box = await sa.locator("#chart").boundingBox();
  await sa.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
  for (let i = 0; i < 4; i++) { await sa.mouse.wheel(0, -240); await sa.waitForTimeout(120); }
  await sa.waitForTimeout(800);
  const ra = await range(sa), rb = await range(sb);
  const tol = 3600 * 2;
  check("Sync time: the other window follows the time range", Math.abs(ra[0] - rb[0]) < tol && Math.abs(ra[1] - rb[1]) < tol,
        JSON.stringify([ra, rb]));
  await sb.click("#timesync");                             // off in the second window
  const before = await range(sb);
  for (let i = 0; i < 3; i++) { await sa.mouse.wheel(0, 240); await sa.waitForTimeout(120); }
  await sa.waitForTimeout(800);
  const after = await range(sb);
  check("with Sync time off it stays put", Math.abs(after[0] - before[0]) < 1 && Math.abs(after[1] - before[1]) < 1,
        JSON.stringify([before, after]));
  await sa.click("#timesync");                             // leave the preference off for later checks
  await sa.close(); await sb.close();
}
// E1 (rest): sync settings per chart, in the workspace state. Link group A holds a SYNA 1h and a SYNB 1h chart;
// an unlinked SYNA 1h chart has Sync time on too. Scrolling the first moves the second (another symbol), not the
// third; the crosshair crosses symbols inside the group and does not leave it. An agent's change (unlink, crosshair
// off) is followed by the open window. The old per-browser Sync time preference moves onto a chart once.
{
  const T = (n) => `chart-${n}`;
  await setChart(T(925), { symbol: "SYNA", timeframe: "1h", indicators: [], styles: {}, compare: [], sync: { link: "A", crosshair: true, time: true } });
  await setChart(T(926), { symbol: "SYNB", timeframe: "1h", indicators: [], styles: {}, compare: [], sync: { link: "A", crosshair: true, time: true } });
  await setChart(T(927), { symbol: "SYNA", timeframe: "1h", indicators: [], styles: {}, compare: [], sync: { link: null, crosshair: true, time: true } });
  const openP = async (n) => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(`${BASE}/?chart=${n}`);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const ga = await openP(925), gb = await openP(926), gc = await openP(927);
  const ui = await gb.evaluate(() => ({ link: document.getElementById("synclink").value,
    time: document.getElementById("timesync").getAttribute("aria-pressed"), xh: document.getElementById("xhsync").getAttribute("aria-pressed") }));
  check("E1 per chart: the window shows its chart's link and sync settings", ui.link === "A" && ui.time === "true" && ui.xh === "true", JSON.stringify(ui));
  const range = (q) => q.evaluate(() => { const v = chart.timeScale().getVisibleLogicalRange(); return [timeAt(v.from), timeAt(v.to)]; });
  const box = await ga.locator("#chart").boundingBox();
  const wheel = async (dy, n) => { await ga.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
    for (let i = 0; i < n; i++) { await ga.mouse.wheel(0, dy); await ga.waitForTimeout(120); } await ga.waitForTimeout(800); };
  const c0 = await range(gc);
  await wheel(-240, 4);
  const ra = await range(ga), rb = await range(gb), rc = await range(gc);
  check("E1 link A: a chart on another symbol follows the time range", Math.abs(ra[0] - rb[0]) < 7200 && Math.abs(ra[1] - rb[1]) < 7200,
        JSON.stringify([ra, rb]));
  check("E1 link A: an unlinked chart with Sync time on stays put", Math.abs(rc[0] - c0[0]) < 1 && Math.abs(rc[1] - c0[1]) < 1,
        JSON.stringify([c0, rc]));
  await ga.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.3);
  await ga.mouse.move(box.x + box.width * 0.52, box.y + box.height * 0.3);
  await ga.waitForTimeout(400);
  const hov = await ga.evaluate((px) => chart.timeScale().coordinateToTime(px), box.width * 0.52);
  const xb = await gb.evaluate(() => xhShown), xc = await gc.evaluate(() => xhShown);
  check("E1 link A: the crosshair reaches the SYNB chart in the group", xb !== null && xb <= hov && hov < xb + 3600, `${hov} ${xb}`);
  check("E1 link A: the crosshair does not reach the unlinked SYNA chart", xc === null, xc);
  // an agent turns the crosshair off for the SYNB chart while it shows the group's crosshair: the open window
  // follows, drops the crosshair at once and ignores the group's pointer from then on
  await setChart(T(926), { sync: { crosshair: false } });
  await gb.waitForFunction(() => document.getElementById("xhsync").getAttribute("aria-pressed") === "false", null, { timeout: 30000 })
    .catch(() => {});
  check("E1: crosshair turned off elsewhere clears the one shown", await gb.evaluate(() => xhShown) === null);
  await ga.mouse.move(box.x + box.width * 0.5, box.y - 30); await ga.waitForTimeout(300);
  await ga.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.3);
  await ga.mouse.move(box.x + box.width * 0.42, box.y + box.height * 0.3);
  await ga.waitForTimeout(400);
  const xb2 = await gb.evaluate(() => ({ shown: xhShown, sync: st.sync }));
  check("E1: crosshair off (set by an agent) is followed and kept", xb2.shown === null && xb2.sync.crosshair === false
        && xb2.sync.link === "A" && xb2.sync.time === true, JSON.stringify(xb2));
  await ga.mouse.move(box.x + box.width * 0.5, box.y - 30); await ga.waitForTimeout(300);
  // an agent unlinks the SYNB chart: it leaves group A and no longer follows its time range
  await setChart(T(926), { sync: { link: "" } });
  await gb.waitForFunction(() => document.getElementById("synclink").value === "", null, { timeout: 30000 }).catch(() => {});
  const b0 = await range(gb);
  await wheel(240, 3);
  const b1 = await range(gb), a1 = await range(ga);
  check("E1: unlinked by an agent, it no longer follows group A", Math.abs(b1[0] - b0[0]) < 1 && Math.abs(b1[1] - b0[1]) < 1
        && Math.abs(a1[0] - ra[0]) > 1, JSON.stringify([b0, b1, a1]));
  // the page's own controls: link the unlinked SYNA chart to A from its menu; it now follows the group and the
  // setting is stored on its chart (one partial change, the other keys kept)
  await gc.selectOption("#synclink", "A");
  let w7;
  for (let i = 0; i < 25; i++) { w7 = await api(`/v1/workspace/charts/${T(927)}`); if (w7.state.sync.link === "A") break; await gc.waitForTimeout(200); }
  check("E1: the link menu stores the group on the chart", JSON.stringify(w7.state.sync) === '{"link":"A","crosshair":true,"time":true}',
        JSON.stringify(w7.state.sync));
  await wheel(-240, 2);
  const a2 = await range(ga), c2 = await range(gc);
  check("E1: newly linked, it follows group A", Math.abs(a2[0] - c2[0]) < 7200 && Math.abs(a2[1] - c2[1]) < 7200, JSON.stringify([a2, c2]));
  await gc.click("#timesync");
  for (let i = 0; i < 25; i++) { w7 = await api(`/v1/workspace/charts/${T(927)}`); if (!w7.state.sync.time) break; await gc.waitForTimeout(200); }
  check("E1: the Sync time button stores time off on its chart only", w7.state.sync.time === false
        && (await api(`/v1/workspace/charts/${T(925)}`)).state.sync.time === true, JSON.stringify(w7.state.sync));
  for (const q of [ga, gb, gc]) await q.close();
  // migration: a browser that had the old per-browser Sync time on carries it onto the next chart opened, once
  await setChart(T(928), { symbol: "SYNM", timeframe: "1h", indicators: [], styles: {}, compare: [], sync: { link: null, crosshair: true, time: false } });
  const m = await ctx.newPage(); m.on("pageerror", (e) => errors.push(String(e)));
  await m.goto(`${BASE}/?chart=928`);
  await m.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await m.evaluate(() => localStorage.setItem("clipper.timesync", "1"));
  await m.reload();
  await m.waitForFunction(() => document.getElementById("timesync").getAttribute("aria-pressed") === "true", null, { timeout: 30000 }).catch(() => {});
  let w8;
  for (let i = 0; i < 25; i++) { w8 = await api(`/v1/workspace/charts/${T(928)}`); if (w8.state.sync.time) break; await m.waitForTimeout(200); }
  const left = await m.evaluate(() => localStorage.getItem("clipper.timesync"));
  check("E1: the old per-browser Sync time moves onto the chart once", w8.state.sync.time === true && left === null, JSON.stringify([w8.state.sync, left]));
  await setChart(T(928), { sync: { time: false } });
  await m.close();
}
// D4 (rest): compare with gaps. SYNU trades only in its sessions, SYNA around the clock (synthetic fixtures). On
// SYNA, the SYNU line breaks at each gap (no segment drawn across it) and keeps only bars both have; the percent
// baseline is the first visible bar both have, even with the left edge inside a SYNU gap. On SYNU, the SYNA line
// keeps only SYNU's bar times.
{
  await setChart("chart-931", { symbol: "SYNA", timeframe: "1m", indicators: [], styles: {}, compare: ["SYNU"], timezone: "UTC" });   // D6 checks leave it in Tokyo
  const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
  await q.goto(`${BASE}/?chart=931`);
  await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent) && cmpSeries.length === 1, null, { timeout: 30000 });
  const u = await api(`/v1/bars?symbol=SYNU&timeframe=1m&count=5000`);
  const g = await q.evaluate((ut) => {
    const x = cmpSeries[0], have = new Set(ut), onT = new Set(bars.t);
    const gi = x.full.findIndex((p) => p.gap);
    return { gaps: x.gaps, n: x.full.length, onlyCommon: x.full.every((p) => have.has(p.time) && onT.has(p.time)),
      missing: bars.t.filter((t) => !have.has(t)).length, gapAt: gi < 0 ? null : x.full[gi].time, after: gi < 0 ? null : x.full[gi + 1].time,
      clear: x.series.data().filter((d) => d.color === "rgba(0,0,0,0)").length };
  }, u.t);
  check("D4 gaps: SYNU on SYNA keeps only bars both have, and has gaps", g.onlyCommon && g.gaps >= 1 && g.missing > 0, JSON.stringify(g));
  check("D4 gaps: each gap ends the line (its last point draws nothing onward)", g.clear >= g.gaps, JSON.stringify(g));
  // pixels: with the gap in the middle of the chart, no compare-coloured pixel between the gap's two ends
  const px = await q.evaluate(async ({ a, b }) => {
    const ia = bars.t.indexOf(a), ib = bars.t.indexOf(b);
    chart.timeScale().setVisibleLogicalRange({ from: ia - (ib - ia) * 0.3, to: ib + (ib - ia) * 0.3 });
    await new Promise((r) => setTimeout(r, 400));
    const xa = chart.timeScale().logicalToCoordinate(ia), xb = chart.timeScale().logicalToCoordinate(ib);
    const ratio = window.devicePixelRatio || 1;
    let inGap = 0, outside = 0;
    for (const cv of document.querySelectorAll("#chart canvas")) {
      if (!cv.width || !cv.height) continue;
      const r = cv.getBoundingClientRect(), pr = chart.panes()[0].getHTMLElement().getBoundingClientRect();
      if (r.top > pr.top + 5 || r.height < 100) continue;                    // the price pane's canvases only
      const d = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height).data;
      const off = (pr.left - r.left);
      for (let y = 0; y < cv.height; y++) for (let x = 0; x < cv.width; x++) {
        const i = (y * cv.width + x) * 4;
        if (Math.abs(d[i] - 0x21) < 12 && Math.abs(d[i + 1] - 0x96) < 12 && Math.abs(d[i + 2] - 0xf3) < 12) {
          const cx = x / ratio - off;
          if (cx > xa + 4 && cx < xb - 4) inGap++; else outside++;
        }
      }
    }
    return { inGap, outside, xa, xb };
  }, { a: g.gapAt, b: g.after });
  check("D4 gaps: no compare line drawn across the gap", px.inGap === 0 && px.outside > 50, JSON.stringify(px));
  await q.screenshot({ path: `${OUT}/d4-compare-gap.png` });
  // baseline: left edge inside the SYNU gap (fractional too): the SYNU line meets SYNA at the first common bar
  const bl = await q.evaluate(async (b) => {
    const ib = bars.t.indexOf(b), x = cmpSeries[0], vb = x.full[x.full.findIndex((p) => p.time === b)].value, out = [];
    for (const off of [-40, -40.3, -40.7, 0, 25]) {
      chart.timeScale().setVisibleLogicalRange({ from: ib + off, to: ib + off + 300 });
      await new Promise((r) => setTimeout(r, 250));
      const L = Math.floor(ib + off), j = Math.max(L, ib);             // first common visible bar
      const pj = x.full.find((p) => p.time === bars.t[j]);
      out.push({ off, anchor: !!x.anchor, dy: Math.abs(x.series.priceToCoordinate(pj.value) - main.priceToCoordinate(bars.c[j])),
                 zero: Math.abs(main.priceToCoordinate(bars.c[L]) - x.series.priceToCoordinate(x.anchor ? x.anchor.value : pj.value)) });
    }
    return out;
  }, g.after);
  check("D4 baseline: the lines meet at the first common visible bar (left edge in a gap, whole or part bar, or on a common bar)",
        bl.every((r) => r.dy < 0.6 && r.zero < 0.6) && bl[0].anchor && !bl[3].anchor, JSON.stringify(bl));
  // the other way round: SYNU main, SYNA compared (5,000 SYNA minutes cover only the last SYNU sessions): only
  // SYNU's bar times; the baseline is the first common bar with the left edge before SYNA starts and after it
  await setChart("chart-931", { symbol: "SYNU", compare: ["SYNA"] });
  await q.waitForFunction(() => st.symbol === "SYNU" && cmpSeries.length === 1 && cmpSeries[0].sym === "SYNA", null, { timeout: 30000 });
  const r2 = await q.evaluate(async () => { const onT = new Set(bars.t), x = cmpSeries[0], out = [];
    const i0 = bars.t.indexOf(x.full[0].time), n = bars.t.length;
    for (const from of [i0 - 50.5, n - 600]) {
      chart.timeScale().setVisibleLogicalRange({ from, to: from + 500 });
      await new Promise((r) => setTimeout(r, 250));
      const j = Math.max(Math.floor(from), i0), pj = x.full.find((p) => p.time === bars.t[j]);
      out.push({ from, anchor: !!x.anchor, dy: pj ? Math.abs(x.series.priceToCoordinate(pj.value) - main.priceToCoordinate(bars.c[j])) : null });
    }
    return { onMain: x.series.data().every((d) => onT.has(d.time)), gaps: x.gaps, n: x.full.length, bars: n, out }; });
  check("D4 gaps: SYNA on SYNU keeps SYNU's bar times; lines meet at the first common bar",
        r2.onMain && r2.gaps === 0 && r2.out.every((r) => r.dy !== null && r.dy < 0.6) && r2.out[0].anchor && !r2.out[1].anchor, JSON.stringify(r2));
  await setChart("chart-931", { compare: [] });
  await q.close();
}
// Conflict rebase: a window that has not yet seen an agent's style change edits another indicator's style; the
// window's one edit is made again on the latest state, so both survive (no lost update). A collection change with no
// rebase is not retried (service wins).
{
  await setChart("chart-923", { symbol: "SYNM", timeframe: "1h", indicators: ["ema:20", "rmi:14:5"], styles: {}, compare: [] });
  const r1 = await ctx.newPage(); r1.on("pageerror", (e) => errors.push(String(e)));
  await r1.goto(`${BASE}/?chart=923`);
  await r1.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await r1.waitForTimeout(800);
  await setChart("chart-923", { styles: { "ema:20": { width: 4 } } });             // the agent
  await r1.waitForFunction(() => st.styles["ema:20"] && st.styles["ema:20"].width === 4, null, { timeout: 30000 }).catch(() => {});
  await r1.evaluate(() => { st.styles = {}; rev -= 1; });                          // as if it had not seen it yet
  await r1.click("#stylemenu summary"); await r1.waitForTimeout(300);
  await r1.selectOption('#indstyles .row[data-id="rmi:14:5"] select', "2");
  await r1.waitForTimeout(900);
  const both = (await api("/v1/workspace/charts/chart-923")).state.styles;
  check("conflict: this window's one style edit is rebased, the agent's survives",
        both["ema:20"] && both["ema:20"].width === 4 && both["rmi:14:5"] && both["rmi:14:5"].width === 2, JSON.stringify(both));
  const shown = await r1.evaluate(() => st.styles);
  check("conflict: the window then shows both", shown["ema:20"] && shown["ema:20"].width === 4 && shown["rmi:14:5"].width === 2,
        JSON.stringify(shown));
  await r1.close();
}
// F1 (rest): with trade markers on, an equity pane below the indicators, the drawdown in the summary, and a trade
// list whose buttons move the chart to the trade. Synthetic SYNA (the strategy the service runs without a backtest file).
{
  await setChart("chart-924", { symbol: "SYNA", timeframe: "1h", indicators: ["rmi:14:5"], styles: {}, compare: [] });
  const f = await ctx.newPage(); f.on("pageerror", (e) => errors.push(String(e)));
  await f.goto(`${BASE}/?chart=924`);
  await f.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const panesBefore = await f.evaluate(() => chart.panes().length);
  await f.click("#indmenu summary"); await f.check("#trades"); await f.waitForTimeout(1200);
  const got = await f.evaluate(() => ({ panes: chart.panes().length, eq: indSeries.some((s) => s.id === "equity"),
    summary: document.getElementById("summary").textContent, menuHidden: document.getElementById("trademenu").hidden,
    count: +document.getElementById("tradecount").textContent, rows: document.querySelectorAll("#tradelist button").length,
    n: tradeData.trades.length, last: tradeData.equity[tradeData.equity.length - 1].value, net: tradeData.summary.net_pnl }));
  check("F1: an equity pane below the indicator panes", got.panes === panesBefore + 1 && got.eq, JSON.stringify(got));
  check("F1: summary names the max drawdown", /max drawdown [\d.]+/.test(got.summary), got.summary);
  check("F1: trade list shows every trade", !got.menuHidden && got.count === got.n && got.rows === Math.min(500, got.n), JSON.stringify(got));
  check("F1: equity ends at the net P&L", Math.abs(got.last - got.net) < 0.02, JSON.stringify(got));
  // the Indicators menu is still open and can cover the Trades menu (its panel is as wide as its widest row): close it
  await f.evaluate(() => { document.getElementById("indmenu").open = false; });
  await f.click("#trademenu summary"); await f.waitForTimeout(200);
  const pick = await f.evaluate(() => { const bs = document.querySelectorAll("#tradelist button"); const b = bs[Math.floor(bs.length / 2)];
    b.click(); const x = tradeData.trades.slice(-500)[Math.floor(bs.length / 2)];
    return { text: b.textContent, t: x.time }; });
  await f.waitForTimeout(400);
  const after = await f.evaluate((t) => { const r = chart.timeScale().getVisibleLogicalRange(); const j = floorIndex(bars.t, t);
    return { inView: j >= r.from && j <= r.to, said: document.getElementById("announce").textContent }; }, pick.t);
  check("F1: a trade button brings its bar into view and reads it out", after.inView && after.said === pick.text, JSON.stringify({ pick, after }));
  const legend = await f.evaluate(() => document.getElementById("legend").textContent);
  check("F1: the legend shows the equity", /Equity/.test(legend), legend);
  await f.uncheck("#trades").catch(async () => { await f.click("#indmenu summary"); await f.uncheck("#trades"); });
  await f.waitForTimeout(800);
  const off = await f.evaluate(() => ({ panes: chart.panes().length, hidden: document.getElementById("trademenu").hidden }));
  check("F1: markers off takes the equity pane and the list away", off.panes === panesBefore && off.hidden, JSON.stringify(off));
  await f.close();
}
// D1 (rest): dragging the separator above an indicator pane saves its share in the style; a reload keeps it;
// Reset pane sizes forgets it.
{
  await setChart("chart-925", { symbol: "SYNA", timeframe: "1h", indicators: ["rmi:14:5"], styles: {}, compare: [] });
  const openP = async () => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(`${BASE}/?chart=925`);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    await q.waitForTimeout(500); return q; };
  let q = await openP();
  const box = await q.locator("#chart").boundingBox();
  const before = await q.evaluate(() => ({ h0: chart.panes()[0].getHeight(), h1: chart.panes()[1].getHeight() }));
  const y = box.y + before.h0 + 1, x = box.x + box.width * 0.4;
  await q.mouse.move(x, y); await q.mouse.down(); await q.mouse.move(x, y - 30, { steps: 4 }); await q.mouse.move(x, y - 80, { steps: 6 });
  await q.mouse.up(); await q.waitForTimeout(900);
  const dragged = await q.evaluate(() => chart.panes()[1].getHeight() / document.getElementById("chart").clientHeight);
  const saved = (await api("/v1/workspace/charts/chart-925")).state.styles["rmi:14:5"] || {};
  check("D1: a dragged pane's share is saved", dragged > before.h1 / box.height + 0.03 && Math.abs((saved.height || 0) - dragged) < 0.01,
        JSON.stringify({ before, dragged, saved }));
  await q.close(); q = await openP();
  const kept = await q.evaluate(() => chart.panes()[1].getHeight() / document.getElementById("chart").clientHeight);
  check("D1: a reload keeps the size", Math.abs(kept - saved.height) < 0.02, JSON.stringify({ kept, saved }));
  await q.click("#stylemenu summary"); await q.click("#panereset"); await q.waitForTimeout(800);
  const after = (await api("/v1/workspace/charts/chart-925")).state.styles["rmi:14:5"] || {};
  const h1 = await q.evaluate(() => chart.panes()[1].getHeight());
  check("D1: reset forgets it and lays out as before", after.height === undefined && Math.abs(h1 - before.h1) < 6,
        JSON.stringify({ after, h1, before }));
  await q.close();
}
// C2: magnet snaps a point near a bar's open/high/low/close to that price and the bar's time; off, it does not.
{
  const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
  await q.goto(`${BASE}/?chart=909&symbol=SYNM&timeframe=1h&inds=`);
  await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const r = await q.evaluate(async () => {
    const ts = chart.timeScale(); ts.setVisibleLogicalRange({ from: bars.t.length - 60, to: bars.t.length });
    await new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res)));   // laid out at the new zoom
    const i = bars.t.length - 30, x = ts.logicalToCoordinate(i), yh = main.priceToCoordinate(bars.h[i]);
    DRAW.setMagnet(true); const on = DRAW._pointAt(x + 1, yh + 6);
    DRAW.setMagnet(false); const off = DRAW._pointAt(x + 1, yh + 6);
    return { on, off, t: bars.t[i], h: bars.h[i], pressed: document.getElementById("magnet").getAttribute("aria-pressed") };
  });
  check("magnet snaps to the bar's high and time", r.on && r.on.t === r.t && r.on.p === r.h, JSON.stringify(r));
  check("without magnet the raw price is kept", r.off && r.off.p !== r.h && r.pressed === "false", JSON.stringify(r));
  await q.close();
}
// B4: indicator styles live in the chart's workspace state: colour, width, hide; a second window on the same chart
// follows; a bad value is refused by the service.
{
  const url908 = `${BASE}/?chart=908&symbol=SYNM&timeframe=5m&inds=ema:20,rmi:14:5`;
  const open908 = async () => { const q = await ctx.newPage(); q.on("pageerror", (e) => errors.push(String(e)));
    await q.goto(url908);
    await q.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return q; };
  const s1 = await open908();
  const w0 = await api("/v1/workspace/charts/chart-908");
  await api("/v1/workspace/charts/chart-908", { expected_revision: w0.state.revision, styles: {} });
  await s1.reload();
  await s1.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const s2 = await open908();
  await s1.click("#stylemenu summary");
  const row = '#indstyles .row[data-id="rmi:14:5"]';
  await s1.locator(`${row} input[type=color]`).evaluate((el) => { el.value = "#00ff00"; el.dispatchEvent(new Event("change", { bubbles: true })); });
  await s1.selectOption(`${row} select`, "3");
  await s1.waitForTimeout(600);
  // the chosen width; the drawn width must follow it (D2: up to 2 px drawn 1 px wide while zoomed out)
  const look = (q) => q.evaluate(() => indSeries.filter((x) => x.id === "rmi:14:5").map((x) => [x.series.options().color,
    x.series.options().lineWidth === (thinLevel > 1 && x.width <= 2 ? 1 : x.width) ? x.width : `drawn ${x.series.options().lineWidth}`]));
  check("style applied in this window (colour, width)", JSON.stringify(await look(s1)) === JSON.stringify([["#00ff00", 3]]),
        JSON.stringify(await look(s1)));
  const w1 = await api("/v1/workspace/charts/chart-908");
  check("style stored in the chart state", JSON.stringify(w1.state.styles) === JSON.stringify({ "rmi:14:5": { colors: ["#00ff00"], width: 3 } }),
        JSON.stringify(w1.state.styles));
  await s2.waitForFunction(() => indSeries.some((x) => x.id === "rmi:14:5" && x.width === 3 && x.series.options().lineWidth === 3), null,
    { timeout: 30000 }).then(() => check("second window on the chart follows the style", true),
    () => check("second window on the chart follows the style", false));
  // A change made from a stale revision (another window got in first) is applied once more on top, not lost.
  await s1.evaluate(() => { rev -= 1; });
  await s1.selectOption(`${row} select`, "2");
  await s1.waitForTimeout(800);
  const wr = await api("/v1/workspace/charts/chart-908");
  check("a change from a stale revision is re-applied on top, not lost",
        wr.state.styles["rmi:14:5"] && wr.state.styles["rmi:14:5"].width === 2
        && /applied on top/.test(await s1.textContent("#status"))
        && JSON.stringify(await look(s1)) === JSON.stringify([["#00ff00", 2]]),
        JSON.stringify([wr.state.styles, await s1.textContent("#status"), await look(s1)]));
  const panesBefore = await s1.evaluate(() => chart.panes().length);
  await s1.check(`${row} input[type=checkbox]`);
  await s1.waitForTimeout(600);
  check("hide removes the indicator from the chart, keeps it on", await s1.evaluate(() => chart.panes().length) === panesBefore - 1
        && await s1.evaluate(() => st.inds.has("rmi:14:5") && !indSeries.some((x) => x.id === "rmi:14:5")));
  const w2 = await api("/v1/workspace/charts/chart-908");
  const bad = await api("/v1/workspace/charts/chart-908", { expected_revision: w2.state.revision, styles: { "rmi": { width: 9 } } });
  check("service refuses a bad style", bad.error === "bad_styles", JSON.stringify(bad));
  await api("/v1/workspace/charts/chart-908", { expected_revision: w2.state.revision, styles: {} });
  await s1.close(); await s2.close();
}
// D39: real development data is labelled as such and credited; fixtures keep the SYNTHETIC badge.
check("fixture chart shows the SYNTHETIC badge", (await a.textContent("#databadge")).trim() === "SYNTHETIC");
const cat = await api("/v1/fixtures");
if (cat.real_symbols && cat.real_symbols.BTCUSDT) {
  const r = await ctx.newPage();
  r.on("pageerror", (e) => errors.push(String(e)));
  await r.goto(`${BASE}/?chart=901&symbol=BTCUSDT&timeframe=15m&inds=vwap,vdelta,cvd`);
  await r.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const badge = (await r.textContent("#databadge")).trim(), credit = await r.textContent("#datacredit");
  check("real chart: REAL badge and Binance credit", /^REAL/.test(badge) && /Binance Vision/.test(credit) && /CC BY-NC-SA/.test(credit),
        `${badge} | ${credit}`);
  const titles = await r.evaluate(() => indData.indicators.map(indTitle).join(" | "));
  check("real delta is from trades, not synthetic", /\(trades\)/.test(titles) && !/synthetic trades/.test(titles), titles.slice(0, 200));
  await r.screenshot({ path: `${OUT}/d39-btcusdt-15m.png` });
  await r.close();
} else console.log("SKIP real-data checks (no BTCUSDT: CLIPPER_REAL_DATA unset)");
// A4: a dataset whose licence ended is refused on the chart too (451), with the reason in the status line. Needs a
// made-up derived file A4ENDED-derived-1m.json with an ended licence in CLIPPER_REAL_DATA (never real data).
let n451 = 0;
if (cat.real_symbols && cat.real_symbols.A4ENDED) {
  const r = await ctx.newPage();
  r.on("console", (m) => { if (m.type() === "error" && /status of 451/.test(m.text())) n451++; });
  await r.goto(`${BASE}/?chart=902&symbol=A4ENDED&timeframe=15m`);
  await r.waitForFunction(() => /licence refused/.test(document.getElementById("status").textContent), null, { timeout: 30000 })
    .catch(() => {});
  const s = await r.textContent("#status");
  check("ended licence: chart refused, status gives the reason", /A4ENDED: licence refused: .*licence ended/.test(s), s);
  const direct = await fetch(`${BASE}/v1/bars?symbol=A4ENDED&timeframe=15m&count=10`);
  check("ended licence: /v1/bars answers 451", direct.status === 451, direct.status);
  await r.close();
} else console.log("SKIP A4 licence check (no A4ENDED fixture in CLIPPER_REAL_DATA)");

// D6: time zones. The chart's zone is workspace state (an agent sets it here through the API, as MCP and the CLI
// do); the library gets view times, so day ticks land on local midnight on both sides of the 2026 US DST changes
// (local midnights from Python's zoneinfo); every series and the crosshair round-trip to the UTC bar times; the
// hour repeated in November keeps view times rising on 1m; daily bars are not shifted; a drawing placed in New York
// is stored in UTC and shows at the same bar in a Tokyo window; crosshair sync messages are UTC; the zone menu
// changes the state and a second window follows; "local" is the browser's own zone.
{
  const NY_MID = { "03-07": 1772859600, "03-08": 1772946000, "03-09": 1773028800, "03-10": 1773115200,
                   "10-31": 1793419200, "11-01": 1793505600, "11-02": 1793595600, "11-03": 1793682000 };
  const TOKYO_MID = { "03-08": 1772895600, "03-09": 1772982000 };
  const ZSYM = "SYNA";
  const zdrawings = async () => (await api(`/v1/workspace/drawings?symbol=${ZSYM}`)).drawings;
  for (const d of await zdrawings()) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
  await setChart("chart-930", { symbol: ZSYM, timeframe: "1h", indicators: ["ema:20"], styles: {}, compare: [], timezone: "America/New_York" });
  await setChart("chart-931", { symbol: ZSYM, timeframe: "1h", indicators: [], styles: {}, compare: [], timezone: "Asia/Tokyo" });
  const openZ = async (n, count, c = ctx) => {
    const p = await c.newPage();
    p.on("pageerror", (e) => errors.push(String(e)));
    p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
    await p.goto(`${BASE}/?chart=${n}&count=${count}`);
    await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return p;
  };
  // Day/month/year tick marks the library places over [a, b] (UTC), as UTC times.
  const dayTicks = (p, a, b) => p.evaluate(async ([a, b]) => {
    const rec = [];
    chart.applyOptions({ timeScale: { tickMarkFormatter: (t, type) => { if (type <= 2) rec.push(U(t)); return null; } } });
    chart.timeScale().setVisibleRange({ from: V(a), to: V(b) });
    for (let i = 0; i < 4; i++) await frame();
    return [...new Set(rec)].sort((x, y) => x - y);
  }, [a, b]);
  const z = await openZ(930, 10000);
  const z0 = await z.evaluate(() => ({ tz: tzName, sel: $("tz").value, legend: $("legend").textContent }));
  check("D6: the chart's zone comes from its state (menu and legend)", z0.tz === "America/New_York" && z0.sel === z0.tz
        && /· EST/.test(z0.legend), JSON.stringify(z0));
  const rt = await z.evaluate(() => ({ rising: vt.every((v, i) => !i || v > vt[i - 1]),
    back: bars.t.every((t, i) => U(vt[i]) === t), main: mainFull.length === vt.length && mainFull.every((d, i) => d.time === vt[i]) && main.data().every((d) => vt.includes(d.time)),   // D2: zoomed out, the library holds merged candles
    ind: indSeries.every((s) => s.full.every((d) => U(d.time) === bars.t[bisect(vt, d.time)])),
    shift: [TZ.wall(tzName, 1772949600), TZ.wall(tzName, 1772953200), vt[bisect(bars.t, 1772949600)] - 1772949600,
            vt[bisect(bars.t, 1772953200)] - 1772953200] }));
  check("D6: view times rise, every series is in them, and each maps back to its UTC bar", rt.rising && rt.back && rt.main && rt.ind,
        JSON.stringify(rt));
  check("D6: per-bar offset from the bar's own time (01:00 EST, then 03:00 EDT on 2026-03-08)",
        JSON.stringify(rt.shift) === JSON.stringify(["2026-03-08 01:00", "2026-03-08 03:00", -18000, -14400]), JSON.stringify(rt.shift));
  const mar = await dayTicks(z, NY_MID["03-07"] - 6 * 3600, NY_MID["03-10"] + 6 * 3600);
  const nyM = new Set(Object.values(NY_MID));
  check("D6: 1h New York, March DST: day ticks on local midnight (Mar 8 05:00Z, Mar 9 04:00Z)", mar.length >= 2
        && mar.every((t) => nyM.has(t)) && mar.includes(NY_MID["03-08"]) && mar.includes(NY_MID["03-09"]), JSON.stringify(mar));
  const nov = await dayTicks(z, NY_MID["10-31"] - 6 * 3600, NY_MID["11-03"] + 6 * 3600);
  check("D6: 1h New York, November DST: day ticks on local midnight (Nov 1 04:00Z, Nov 2 05:00Z)", nov.length >= 2
        && nov.every((t) => nyM.has(t)) && nov.includes(NY_MID["11-01"]) && nov.includes(NY_MID["11-02"]), JSON.stringify(nov));
  const fw = await z.evaluate(() => [TZ.fromWall("America/New_York", Date.parse("2026-03-08T02:30:00Z") / 1000),
                                     TZ.fromWall("America/New_York", Date.parse("2026-11-01T01:30:00Z") / 1000)]);
  check("D6: wall time back to UTC (skipped 02:30 -> 03:30 EDT; repeated 01:30 -> the first)",
        fw[0] === Date.parse("2026-03-08T07:30:00Z") / 1000 && fw[1] === Date.parse("2026-11-01T05:30:00Z") / 1000, JSON.stringify(fw));
  // go-to date is midnight in the chart's zone
  await z.fill("#goto", "2026-03-09"); await z.waitForTimeout(300);
  const gm = await z.evaluate(() => { const r = chart.timeScale().getVisibleRange(); return U((r.from + r.to) / 2); });
  check("D6: go to date centres local midnight", Math.abs(gm - NY_MID["03-09"]) <= 3600, gm);

  // Tokyo window, same symbol: crosshair sync is UTC; a drawing placed in New York shows at the same bar there.
  const k = await openZ(931, 10000);
  const tk = await dayTicks(k, TOKYO_MID["03-08"] - 6 * 3600, TOKYO_MID["03-09"] + 6 * 3600);
  check("D6: Tokyo window: day ticks on Tokyo midnight (15:00Z)", tk.includes(TOKYO_MID["03-08"]) && tk.includes(TOKYO_MID["03-09"])
        && tk.every((t) => (t + 9 * 3600) % 86400 === 0), JSON.stringify(tk));
  for (const p of [z, k]) await p.evaluate(() => { chart.timeScale().setVisibleLogicalRange({ from: bars.t.length - 200, to: bars.t.length }); });
  await z.waitForTimeout(300);
  const zb = await z.locator("#chart").boundingBox();
  const px = { x: zb.x + zb.width * 0.5, y: zb.y + zb.height * 0.3 };
  await z.mouse.move(px.x - 20, px.y); await z.mouse.move(px.x, px.y); await z.waitForTimeout(400);
  const sent = await z.evaluate((x) => U(chart.timeScale().coordinateToTime(x)), px.x - zb.x);
  const shown = await k.evaluate(() => xhShown);
  check("D6: crosshair sync carries UTC: the Tokyo window shows the New York window's bar", sent && shown === sent, `${sent} vs ${shown}`);
  await z.mouse.move(zb.x + 5, zb.y + zb.height + 40);
  await z.click('#drawtools button[data-tool="vline"]');
  await z.mouse.click(px.x, px.y); await z.waitForTimeout(600);
  const zd = await zdrawings();
  check("D6: a drawing placed in New York is stored in UTC at the pointer's instant", zd.length === 1
        && Math.abs(zd[0].points[0].t - sent) < 3600, JSON.stringify(zd.map((d) => d.points)));
  await k.waitForFunction(() => DRAW.count() === 1, null, { timeout: 30000 }).catch(() => {});
  if (zd.length === 1) {
    const t = zd[0].points[0].t;
    const inZ = await z.evaluate((t) => ({ j: floorIndex(bars.t, t), list: $("drawlist").textContent, wall: wallTime(t) }), t);
    const inK = await k.evaluate((t) => { const j = floorIndex(bars.t, t), ts = chart.timeScale();
      return { j, n: DRAW.count(), list: $("drawlist").textContent, wall: wallTime(t),
               atBar: U(ts.coordinateToTime(ts.logicalToCoordinate(j))) === bars.t[j], off: vt[j] - bars.t[j] }; }, t);
    check("D6: the Tokyo window shows it at the same bar (same instant), listed in Tokyo time", inK.n === 1 && inK.j === inZ.j
          && inK.atBar && inK.off === 9 * 3600 && inK.list.includes(inK.wall) && inZ.list.includes(inZ.wall)
          && Date.parse(inK.wall + "Z") - Date.parse(inZ.wall + "Z") === 14 * 3600 * 1000, JSON.stringify({ inZ, inK }));
  }
  for (const d of await zdrawings()) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });

  // the zone menu: state changes, the visible bars stay, a second window on the chart follows
  const z2 = await openZ(930, 10000);
  const before = await z.evaluate(() => chart.timeScale().getVisibleLogicalRange());
  await z.selectOption("#tz", "Europe/London"); await z.waitForTimeout(800);
  const ws930 = await api("/v1/workspace/charts/chart-930");
  const after = await z.evaluate(() => ({ r: chart.timeScale().getVisibleLogicalRange(), off: vt[vt.length - 1] - bars.t[bars.t.length - 1] }));
  check("D6: zone menu sets the chart's state; same bars on screen", ws930.state.timezone === "Europe/London" && after.off === 0
        && Math.abs(after.r.from - before.from) < 0.5 && Math.abs(after.r.to - before.to) < 0.5, JSON.stringify({ s: ws930.state.timezone, after, before }));
  await z2.waitForFunction(() => tzName === "Europe/London" && $("tz").value === "Europe/London", null, { timeout: 30000 })
    .then(() => check("D6: a second window on the chart follows the zone", true), () => check("D6: a second window on the chart follows the zone", false));
  // daily bars are dated by their day: not shifted
  await setChart("chart-930", { timeframe: "1d", timezone: "America/New_York" });
  await z.waitForFunction(() => st.timeframe === "1d" && tzName === "America/New_York" && bars && bars.t[1] - bars.t[0] === 86400, null, { timeout: 30000 });
  await z.waitForTimeout(300);
  const dly = await z.evaluate(() => ({ same: vt.every((v, i) => v === bars.t[i]), legend: $("legend").textContent.slice(0, 30) }));
  check("D6: daily bars keep their date (no shift) in New York", dly.same && !/EST|EDT/.test(dly.legend), JSON.stringify(dly));
  for (const p of [z, z2, k]) await p.close();

  // 1m across the November change: the repeated hour keeps view times rising; ticks on local midnight
  await setChart("chart-930", { timeframe: "1m", timezone: "America/New_York" });
  const m = await openZ(930, 50000);
  const mr = await m.evaluate(() => {
    let nudged = 0; for (let i = 0; i < vt.length; i++) if (vt[i] !== bars.t[i] + TZ.offsetAt(tzName, bars.t[i])) nudged++;
    return { n: bars.t.length, rising: vt.every((v, i) => !i || v > vt[i - 1]), back: bars.t.every((t, i) => U(vt[i]) === t), nudged,
             after: TZ.wall(tzName, Date.parse("2026-11-01T07:01:00Z") / 1000) };
  });
  check("D6: 1m over the November repeated hour: view times rise, map back, only that hour is moved", mr.rising && mr.back
        && mr.nudged > 0 && mr.nudged <= 61 && mr.after === "2026-11-01 02:01", JSON.stringify(mr));
  const mt = await dayTicks(m, NY_MID["10-31"] + 12 * 3600, NY_MID["11-02"] + 12 * 3600);
  check("D6: 1m New York: day ticks on local midnight across the change", mt.includes(NY_MID["11-01"]) && mt.includes(NY_MID["11-02"])
        && mt.every((t) => nyM.has(t)), JSON.stringify(mt));
  await m.close();
  await setChart("chart-930", { timeframe: "1h", timezone: "UTC" });

  // "local": each browser's own zone (this context runs in Australia/Brisbane, +10:00, no DST)
  await setChart("chart-933", { symbol: ZSYM, timeframe: "1h", indicators: [], styles: {}, compare: [], timezone: "local" });
  const lctx = await browser.newContext({ viewport: { width: 1400, height: 860 }, timezoneId: "Australia/Brisbane" });
  const lp = await openZ(933, 1000, lctx);
  const lo = await lp.evaluate(() => ({ tz: tzName, res: TZ.resolve(tzName), opt: $("tz").selectedOptions[0].textContent,
                                         off: vt[0] - bars.t[0] }));
  check("D6: local is the browser's zone (Australia/Brisbane here) and stays 'local' in the state", lo.tz === "local" && lo.res === "Australia/Brisbane"
        && lo.off === 36000 && /Local \(Brisbane\)/.test(lo.opt)
        && (await api("/v1/workspace/charts/chart-933")).state.timezone === "local", JSON.stringify(lo));
  await lctx.close();
  await setChart("chart-933", { timezone: "UTC" });
}

// D6: countdown to the bar's close. Fixture data ends 2026-12-01, so on today's clock the last bar is long closed
// and nothing shows; with the page's clock set (Playwright's clock) inside the last 5m bar, the legend and a price
// axis tag count down; past the bar's end they go.
{
  const c = await ctx.newPage();
  c.on("pageerror", (e) => errors.push(String(e)));
  await c.goto(`${BASE}/?chart=932&symbol=SYNA&timeframe=5m`);
  await c.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await c.waitForTimeout(1200);
  const off = await c.evaluate(() => ({ left: countdownLeft(), cd: !!document.querySelector("#legend .cd"), line: !!cdLine }));
  check("D6: countdown hidden when the last bar is not current", off.left === null && !off.cd && !off.line, JSON.stringify(off));
  const last = await c.evaluate(() => bars.t[bars.t.length - 1]);
  await c.clock.setSystemTime(new Date((last + 90) * 1000));
  await c.waitForTimeout(1500);
  const on = await c.evaluate(() => ({ left: countdownLeft(), cd: document.querySelector("#legend .cd")?.textContent,
                                        title: cdLine && cdLine.line.options().title, price: cdLine && cdLine.line.options().price,
                                        close: bars.c[bars.c.length - 1] }));
  check("D6: countdown in the legend and on the price axis while the last bar is open", on.left > 200 && on.left <= 210
        && /^03:[23]\d$/.test(on.cd) && on.title === on.cd && on.price === on.close, JSON.stringify(on));
  await c.screenshot({ path: `${OUT}/d6-countdown.png` });
  await c.clock.setSystemTime(new Date((last + 301) * 1000));
  await c.waitForTimeout(1500);
  const gone = await c.evaluate(() => ({ left: countdownLeft(), cd: !!document.querySelector("#legend .cd"), line: !!cdLine }));
  check("D6: countdown gone once the bar's time is up", gone.left === null && !gone.cd && !gone.line, JSON.stringify(gone));
  await c.close();
}

// D3: the symbol search box is a keyboard-first combobox: roles and states, debounced requests, arrows move the
// active option (aria-activedescendant), Enter opens it through the chart's revisioned state, Escape closes the
// list without resetting the chart, the result count is announced, a click opens a result, a catalog-only
// instrument is marked and not opened, and names from the service cannot inject markup.
{
  await setChart("chart-951", { symbol: "SYNA", timeframe: "5m", indicators: [], styles: {}, compare: [], timezone: "UTC" });
  const rev0 = (await api("/v1/workspace/charts/chart-951")).state.revision;
  const s = await ctx.newPage(); s.on("pageerror", (e) => errors.push(String(e)));
  let reqs = 0;
  s.on("request", (r) => { if (r.url().includes("/v1/symbols/search")) reqs++; });
  await s.goto(`${BASE}/?chart=951`);
  await s.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const aria = () => s.evaluate(() => { const b = document.getElementById("symsearch"), l = document.getElementById("symresults");
    return { role: b.getAttribute("role"), controls: b.getAttribute("aria-controls"), exp: b.getAttribute("aria-expanded"),
             ad: b.getAttribute("aria-activedescendant"), lrole: l.getAttribute("role"), hidden: l.hidden,
             opts: [...l.querySelectorAll("[role=option]")].map((o) => ({ id: o.id, sel: o.getAttribute("aria-selected"),
               s: o.querySelector(".s")?.textContent, m: o.querySelector(".m")?.textContent, dis: o.getAttribute("aria-disabled") })),
             count: document.getElementById("symcount").textContent, countRole: document.getElementById("symcount").getAttribute("role"),
             value: b.value, focus: document.activeElement.id }; });
  let x = await aria();
  check("D3 search: combobox controlling a listbox, collapsed at first", x.role === "combobox" && x.controls === "symresults"
        && x.exp === "false" && x.lrole === "listbox" && x.hidden && x.countRole === "status", JSON.stringify(x));
  await s.keyboard.press("/");
  x = await aria();
  check("D3 search: / focuses the box", x.focus === "symsearch", x.focus);
  reqs = 0;
  await s.keyboard.type("synm", { delay: 25 });
  await s.waitForTimeout(500);
  x = await aria();
  check("D3 search: typing is debounced (one request for four quick keys)", reqs === 1, reqs);
  check("D3 search: results listed, expanded, count announced", x.exp === "true" && !x.hidden && x.opts.length === 1
        && x.opts[0].s === "SYNM" && /synthetic/.test(x.opts[0].m) && /Clipper fixtures/.test(x.opts[0].m) && x.count === "1 result",
        JSON.stringify(x));
  await s.fill("#symsearch", "syn"); await s.waitForTimeout(500);
  x = await aria();
  check("D3 search: 'syn' lists the six fixtures, none active yet", x.opts.map((o) => o.s).join() === "SYNA,SYNB,SYNC,SYND,SYNM,SYNU"
        && x.count === "6 results" && !x.ad && x.opts.every((o) => o.sel === "false"), JSON.stringify(x));
  await s.keyboard.press("ArrowDown"); await s.keyboard.press("ArrowDown"); await s.keyboard.press("ArrowDown");
  x = await aria();
  check("D3 search: Down moves the active option (aria-activedescendant, aria-selected), focus stays in the box",
        x.ad === "symopt-2" && x.opts[2].sel === "true" && x.opts.filter((o) => o.sel === "true").length === 1 && x.focus === "symsearch",
        JSON.stringify([x.ad, x.focus]));
  await s.keyboard.press("ArrowUp");
  const up = (await aria()).ad;
  await s.keyboard.press("ArrowUp"); await s.keyboard.press("ArrowUp");
  x = await aria();
  check("D3 search: Up moves back and wraps to the last", up === "symopt-1" && x.ad === "symopt-5", JSON.stringify([up, x.ad]));
  // Escape closes the list and keeps the text; the chart's own Escape (fit content) does not run
  await s.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: 100, to: 200 }));
  await s.waitForTimeout(100);
  await s.keyboard.press("Escape");
  x = await aria();
  const rng = await s.evaluate(() => chart.timeScale().getVisibleLogicalRange());
  check("D3 search: Escape closes the list, keeps the text, leaves the chart's view alone", x.hidden && x.exp === "false"
        && !x.ad && x.value === "syn" && Math.round(rng.from) === 100 && Math.round(rng.to) === 200, JSON.stringify([x, rng]));
  await s.keyboard.press("Escape");
  const cleared = (await aria()).value;
  await s.keyboard.press("Escape");
  check("D3 search: Escape again clears the box, then returns to the chart", cleared === "" && (await aria()).focus === "chart",
        JSON.stringify([cleared, (await aria()).focus]));
  // Enter opens the active option through the chart's state
  await s.focus("#symsearch"); await s.keyboard.type("syn"); await s.waitForTimeout(500);
  await s.keyboard.press("ArrowDown"); await s.keyboard.press("ArrowDown");   // SYNB
  await s.keyboard.press("Enter");
  let ws = (await api("/v1/workspace/charts/chart-951")).state;
  for (let i = 0; i < 20 && ws.symbol !== "SYNB"; i++) { await s.waitForTimeout(200); ws = (await api("/v1/workspace/charts/chart-951")).state; }
  await s.waitForFunction(() => st.symbol === "SYNB" && /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 }).catch(() => {});
  x = await aria();
  check("D3 search: Enter opens the active option on the chart (service state, revision bumped), box cleared, focus on the chart",
        ws.symbol === "SYNB" && ws.revision > rev0 && await s.evaluate(() => st.symbol === "SYNB" && document.getElementById("symbol").value === "SYNB")
        && x.value === "" && x.hidden && x.focus === "chart", JSON.stringify([ws.symbol, x]));
  // a mouse click opens a result too
  await s.focus("#symsearch"); await s.keyboard.type("sync"); await s.waitForTimeout(500);
  await s.click("#symopt-0");
  ws = (await api("/v1/workspace/charts/chart-951")).state;
  for (let i = 0; i < 20 && ws.symbol !== "SYNC"; i++) { await s.waitForTimeout(200); ws = (await api("/v1/workspace/charts/chart-951")).state; }
  check("D3 search: clicking a result opens it", ws.symbol === "SYNC", ws.symbol);
  await s.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 }).catch(() => {});
  // Enter before the debounced search has run searches what the box holds, not the last list shown
  await s.focus("#symsearch"); await s.keyboard.type("syn"); await s.waitForTimeout(500);
  await s.screenshot({ path: `${OUT}/d3-search.png` });
  await s.keyboard.type("d"); await s.keyboard.press("Enter");
  ws = (await api("/v1/workspace/charts/chart-951")).state;
  for (let i = 0; i < 20 && ws.symbol !== "SYND"; i++) { await s.waitForTimeout(200); ws = (await api("/v1/workspace/charts/chart-951")).state; }
  check("D3 search: Enter straight after typing opens the match for the whole text", ws.symbol === "SYND", ws.symbol);
  await s.waitForFunction(() => st.symbol === "SYND" && /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 }).catch(() => {});
  // A catalog-only instrument and hostile names (served by a stubbed search route: the suite runs without a catalog)
  const evil = '<img src=x onerror="window.__pwned=1">';
  await s.route("**/v1/symbols/search**", (r) => r.fulfill({ status: 200, contentType: "application/json",
    headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify({ query: "evil", kind: null, total: 2, results: [
      { symbol: "EVIL<b>", description: evil, kind: "equity", venue: "<i>XNAS</i>", provider: "<script>window.__pwned=2</script>",
        licence: "test", real_market_data: true, sources: ["Nautilus catalog"], chartable: false, bars: {},
        instrument_id: "EVIL.XNAS", catalog: "catalog", match: "exact" },
      { symbol: "SYND", description: "Synthetic random walk D", kind: "synthetic", venue: null, provider: "Clipper fixtures",
        licence: "synthetic", real_market_data: false, sources: ["Clipper fixtures"], chartable: true, bars: {}, match: "description" }] }) }));
  await s.focus("#symsearch"); await s.keyboard.type("evil"); await s.waitForTimeout(500);
  const inj = await s.evaluate(() => ({ img: document.querySelectorAll("#symresults img, #symresults script, #symresults b, #symresults i").length,
    pwned: window.__pwned, text: document.getElementById("symresults").textContent }));
  x = await aria();
  check("D3 search: names are text, not markup", inj.img === 0 && inj.pwned === undefined && inj.text.includes(evil)
        && inj.text.includes("EVIL<b>"), JSON.stringify(inj));
  check("D3 search: a catalog-only instrument is marked (in words) and its source shown", x.opts[0].dis === "true"
        && /catalog only, no bars to chart/.test(x.opts[0].m) && /Nautilus catalog/.test(x.opts[0].m) && x.count === "2 results",
        JSON.stringify(x.opts));
  await s.keyboard.press("ArrowDown"); await s.keyboard.press("Enter");
  await s.waitForTimeout(600);
  ws = (await api("/v1/workspace/charts/chart-951")).state;
  x = await aria();
  check("D3 search: Enter on it does not switch the chart and says why", ws.symbol === "SYND"
        && /EVIL\.XNAS is in the Nautilus catalog but the service has no bars for it yet/.test(x.count)
        && /no bars/.test(await s.textContent("#status")), JSON.stringify([ws.symbol, x.count]));
  await s.unroute("**/v1/symbols/search**");
  await s.close();
}

// D7: accessibility. (1) axe-core audit of the page, injected from the test only (AXE=<path to axe.min.js>; the
// page never ships it): closed, light theme, each menu open on its own, the bar table focused; no serious or
// critical violation. (2) The layer: the chart's description, the bar table (real bars when candles are merged,
// times in the chart's zone), indicator and compare values in the keyboard readout, throttled announcements,
// keyboard zoom and scroll, menus closed by Escape, one menu at a time, no keyboard trap, focus always visible.
{
  const fs = await import("node:fs");
  await setChart("chart-985", { symbol: "SYNM", timeframe: "5m", chart_type: "candles", indicators: ["ema:20", "rsi:14"],
                                styles: {}, compare: ["SYNA"], timezone: "America/New_York" });
  const g = await ctx.newPage();
  g.on("pageerror", (e) => errors.push(String(e)));
  g.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await g.goto(`${BASE}/?chart=985&count=5000`);
  await g.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  await g.waitForTimeout(800);                                   // the description and table settle 400 ms after a change
  if (process.env.AXE) {
    await g.evaluate(fs.readFileSync(process.env.AXE, "utf8"));   // through the debugger: the page's CSP is untouched
    // With a menu open, its panel lies over toolbar controls in the row below (a normal dropdown); axe counts a
    // partly covered small control as a too-small target, and which control is covered depends on how the toolbar
    // wraps (12-23: with real data, #drawcolor under the Layouts panel). Those covered controls cannot be used
    // while the menu is open, so for a menu-open state target-size findings OUTSIDE that menu are set aside and
    // listed (`setAside`); everything inside the menu, and every other rule, is judged as usual.
    const setAside = [];
    const audit = async (label, menu = null) => {
      const r = await g.evaluate(async (menu) => {
        const res = await axe.run(document, { runOnly: { type: "tag",
          values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] } });
        const m = menu && document.getElementById(menu), aside = [];
        if (m) for (const v of res.violations) if (v.id === "target-size") {
          v.nodes = v.nodes.filter((n) => { const e = document.querySelector(n.target.join(" ")); const inside = e && m.contains(e);
            if (!inside) aside.push(n.target.join(" ")); return inside; });
        }
        res.violations = res.violations.filter((v) => v.nodes.length);
        return { violations: res.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.map((n) => ({ target: n.target })) })), aside };
      }, menu);
      if (r.aside.length) setAside.push(`${label}: ${r.aside.join(", ")}`);
      return { label, all: r.violations.map((v) => `${v.impact}:${v.id}(${v.nodes.length})`),
               bad: r.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => `${v.id} ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(", ")}`) };
    };
    const runs = [await audit("closed")];
    await g.evaluate(() => applyTheme("light")); runs.push(await audit("light")); await g.evaluate(() => applyTheme("dark"));
    for (const id of await g.evaluate(() => [...document.querySelectorAll("#bar details")].map((d) => d.id))) {
      await g.evaluate((id) => { const d = document.getElementById(id); d.hidden = false; d.open = true; }, id);
      runs.push(await audit(id + " open", id));
      await g.evaluate((id) => { const d = document.getElementById(id); d.open = false; if (id === "trademenu") d.hidden = true; }, id);
    }
    await g.focus("#chartdata"); runs.push(await audit("table focused")); await g.focus("#chart");
    // D3's search list open with an active option (merge check 12-23: the search box came in on another branch)
    await g.focus("#symsearch"); await g.keyboard.type("syn"); await g.waitForTimeout(500); await g.keyboard.press("ArrowDown");
    runs.push(await audit("search open"));
    // F2's replay toolbar (merge check 12-23: it came in on another branch), shown as it is during a replay
    await g.evaluate(() => { document.getElementById("replaybar").hidden = false; });
    runs.push(await audit("replay bar"));
    await g.evaluate(() => { document.getElementById("replaybar").hidden = true; });
    await g.keyboard.press("Escape"); await g.keyboard.press("Escape"); await g.keyboard.press("Escape"); await g.focus("#chart");
    if (setAside.length) console.log("  axe target-size set aside under an open menu: " + setAside.join("; "));
    console.log("  axe-core " + await g.evaluate(() => axe.version) + ": " + runs.map((r) => `${r.label} [${r.all.join(" ") || "none"}]`).join("; "));
    check("D7: axe audit, no serious or critical violation (closed, light, each menu open, table focused, search open, replay bar)",
          runs.length >= 11 && runs.every((r) => !r.bad.length) && runs.find((r) => r.label === "replay bar").all.length === 0, JSON.stringify(runs.filter((r) => r.bad.length)));
  } else console.log("SKIP D7: axe audit (set AXE to axe-core's axe.min.js to run it)");
  // the legend sits over the canvas, so axe cannot judge it: its colours against the chart background, both themes
  const contrast = await g.evaluate(() => {
    const lum = (hex) => { const v = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
                           return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
    const rgb = (s) => "#" + s.match(/\d+/g).slice(0, 3).map((x) => (+x).toString(16).padStart(2, "0")).join("");
    const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
    const out = {};
    for (const t of ["dark", "light"]) {
      applyTheme(t);
      const bg = THEMES[t].bg, worst = Math.min(...[...document.querySelectorAll("#legend span")].map((e) => ratio(rgb(getComputedStyle(e).color), bg)));
      out[t] = +worst.toFixed(2);
    }
    applyTheme("dark"); return out;
  });
  check("D7: legend text contrast >= 4.5:1 against the chart in both themes", contrast.dark >= 4.5 && contrast.light >= 4.5, JSON.stringify(contrast));
  check("D7: the library's canvases and layout table are hidden from assistive technology",
        await g.evaluate(() => document.querySelector("#chart .tv-lightweight-charts").getAttribute("aria-hidden") === "true"));
  // the description: zone, range in the zone's wall time, last close on screen, indicators, compare
  const desc = await g.evaluate(() => {
    const r = chart.timeScale().getVisibleLogicalRange(), a = Math.max(0, Math.ceil(r.from)), b = Math.min(bars.t.length - 1, Math.floor(r.to));
    return { text: $("chartdesc").textContent, by: $("chart").getAttribute("aria-describedby"), a, b, n: b - a + 1,
             from: TZ.wall("America/New_York", bars.t[a]), to: TZ.wall("America/New_York", bars.t[b]), close: fmt(bars.c[b]),
             abbr: TZ.abbr("America/New_York", bars.t[bars.t.length - 1]), title: $("charttitle").textContent };
  });
  check("D7: chart description: symbol, timeframe, zone, bars on screen and their range in the zone, last close, indicators, compare",
        desc.by.split(" ").includes("chartdesc") && desc.text.startsWith("SYNM 5 minute candles chart, times in America/New York (" + desc.abbr + ")")
        && desc.text.includes(`${desc.n} bars on screen, from ${desc.from} to ${desc.to}`) && desc.text.includes(`Last close on screen ${desc.close}`)
        && /Indicators: EMA 20, RSI 14\./.test(desc.text) && /Compared with SYNA\./.test(desc.text) && desc.title === "SYNM 5m chart",
        JSON.stringify(desc));
  // zoomed out (merged candles): the table groups real bars, at most ROWS rows; a row's values come from bars
  const tbl = await g.evaluate(() => {
    const rows = [...$("bartable").tBodies[0].rows], heads = [...$("bartable").tHead.rows[0].cells].map((c) => c.textContent);
    const r = chart.timeScale().getVisibleLogicalRange(), a = Math.max(0, Math.ceil(r.from)), b = Math.min(bars.t.length - 1, Math.floor(r.to));
    const k = Math.ceil((b - a + 1) / A11Y.ROWS), j = 7, s = a + j * k, e = Math.min(b, s + k - 1);
    const want = [fmt(bars.o[s]), fmt(Math.max(...bars.h.slice(s, e + 1))), fmt(Math.min(...bars.l.slice(s, e + 1))), fmt(bars.c[e])];
    const ema = indData.indicators.find((x) => x.id === "ema:20").lines.ema[e];
    const got = [...rows[j].cells].map((c) => c.textContent);
    return { thin: mainK, k, rows: rows.length, heads, want, got: got.slice(1, 5), ema: fmt(ema), gotEma: got[heads.indexOf("EMA 20")],
             when: got[0], wantWhen: `${TZ.wall("America/New_York", bars.t[s])} to ${TZ.wall("America/New_York", bars.t[e])}`,
             merged: main.data().length < bars.t.length, hidden: $("chartdata").getBoundingClientRect().width <= 1 };
  });
  check("D7: zoomed out, the bar table groups real bars (<= 100 rows; open, high, low, close, EMA from the bars, times in the zone)",
        tbl.merged && tbl.k > 1 && tbl.rows <= 100 && tbl.rows === Math.ceil((desc.n) / tbl.k) && JSON.stringify(tbl.got) === JSON.stringify(tbl.want)
        && tbl.gotEma === tbl.ema && tbl.when === tbl.wantWhen && tbl.heads.includes("RSI 14") && tbl.heads.includes("SYNA") && tbl.hidden,
        JSON.stringify(tbl));
  // keyboard: Tab from the chart reaches the table, which shows while focused; Escape goes back to the chart
  await g.focus("#chart"); await g.keyboard.press("Tab");
  const tabbed = await g.evaluate(() => ({ id: document.activeElement.id, w: $("chartdata").getBoundingClientRect().width,
                                           outline: getComputedStyle($("chartdata")).outlineStyle }));
  await g.keyboard.press("Escape");
  const back = await g.evaluate(() => ({ id: document.activeElement.id, w: $("chartdata").getBoundingClientRect().width }));
  check("D7: Tab from the chart reaches the bar table, shown while focused; Escape returns to the chart",
        tabbed.id === "chartdata" && tabbed.w > 300 && tabbed.outline !== "none" && back.id === "chart" && back.w <= 1, JSON.stringify([tabbed, back]));
  // keyboard zoom and scroll; announcements throttled (a burst of keys gives at most a few writes, the last state wins)
  await g.evaluate(() => { const ts = chart.timeScale(), n = bars.t.length; ts.setVisibleLogicalRange({ from: n - 60, to: n - 1 }); });
  await g.waitForTimeout(600);
  const said0 = await g.evaluate(() => A11Y.stats.said);
  const w0 = await g.evaluate(() => { const r = chart.timeScale().getVisibleLogicalRange(); return r.to - r.from; });
  await g.focus("#chart");
  const tz0 = Date.now();
  for (let i = 0; i < 8; i++) { await g.keyboard.press("Minus"); await g.waitForTimeout(30); }
  const zSecs = (Date.now() - tz0) / 1000;      // under host load the presses can take seconds: the page may speak once a second
  await g.waitForTimeout(1300);
  const z = await g.evaluate(() => { const r = chart.timeScale().getVisibleLogicalRange(), a = Math.max(0, Math.ceil(r.from)), b = Math.min(bars.t.length - 1, Math.floor(r.to));
    return { w: r.to - r.from, said: A11Y.stats.said, text: $("announce").textContent, want: `${b - a + 1} bars on screen, from ${TZ.wall("America/New_York", bars.t[a])}` }; });
  check("D7: minus zooms out from the keyboard; eight presses make at most two announcements (plus one a second if the presses took longer), the last reads the new range",
        z.w > w0 * 4 && z.said - said0 >= 1 && z.said - said0 <= 2 + Math.floor(zSecs) && z.text.startsWith(z.want), JSON.stringify({ w0, ...z, said0, zSecs }));
  await g.keyboard.press("Equal"); await g.waitForTimeout(300);
  const r2 = await g.evaluate(() => chart.timeScale().getVisibleLogicalRange()), w2 = r2.to - r2.from;
  await g.keyboard.press("PageUp"); await g.waitForTimeout(300);
  const pu = await g.evaluate(() => chart.timeScale().getVisibleLogicalRange());
  check("D7: plus zooms in, Page Up scrolls back half a screen", w2 < z.w && Math.abs(pu.to - pu.from - w2) < 1e-3
        && Math.abs(r2.to - pu.to - w2 / 2) < 1e-3, JSON.stringify([r2, pu]));
  // held arrow keys: 30 steps at about 25 ms give at most 2 writes, and the final one is the bar reached
  await g.evaluate(() => { const ts = chart.timeScale(), n = bars.t.length; ts.setVisibleLogicalRange({ from: n - 80, to: n - 1 }); });
  await g.waitForTimeout(1200);
  const s1 = await g.evaluate(() => A11Y.stats.said);
  const th0 = Date.now();
  for (let i = 0; i < 30; i++) { await g.keyboard.press("ArrowLeft"); await g.waitForTimeout(25); }
  const hSecs = (Date.now() - th0) / 1000;
  await g.waitForTimeout(1300);
  const held = await g.evaluate(() => { const i = kbIndex;
    const ema = indData.indicators.find((x) => x.id === "ema:20").lines.ema[i], rsi = indData.indicators.find((x) => x.id === "rsi:14").lines.rsi[i];
    const c = cmpSeries[0].full.find((p) => p.time === bars.t[i]);
    return { i, said: A11Y.stats.said, text: $("announce").textContent, when: `${TZ.wall("America/New_York", bars.t[i])} ${TZ.abbr("America/New_York", bars.t[i])}`,
             ema: `EMA 20 ${fmt(ema)}`, rsi: `RSI 14 ${fmt(rsi)}`, cmp: c ? `SYNA ${fmt(c.value)}` : null, close: `close ${fmt(bars.c[i])}` }; });
  check("D7: thirty quick arrow presses make at most three announcements; the last reads the bar reached",
        held.said - s1 >= 1 && held.said - s1 <= Math.max(3, 2 + Math.floor(hSecs)) && held.text.includes(held.when) && held.text.includes(held.close), JSON.stringify({ s1, ...held }));
  check("D7: the readout carries indicator and compare values at the bar (EMA, RSI, compared symbol), times in the zone",
        held.text.includes(held.ema) && held.text.includes(held.rsi) && !!held.cmp && held.text.includes(held.cmp), held.text);
  await g.keyboard.press("Escape");
  // pointer zoom announces nothing, but the description follows once it settles
  const s2 = await g.evaluate(() => A11Y.stats.said), d2 = await g.evaluate(() => $("chartdesc").textContent);
  const box = await g.locator("#chart").boundingBox();
  await g.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  for (let i = 0; i < 10; i++) { await g.mouse.wheel(0, 120); await g.waitForTimeout(20); }
  await g.mouse.move(box.x + box.width + 50, box.y - 30);
  await g.waitForTimeout(900);
  const wh = await g.evaluate(() => ({ said: A11Y.stats.said, desc: $("chartdesc").textContent }));
  check("D7: pointer zoom announces nothing; the description follows after it settles", wh.said === s2 && wh.desc !== d2, JSON.stringify({ s2, ...wh }));
  // zoomed in to 60 bars: one row per bar, each time the zone's wall time
  await g.evaluate(() => { const ts = chart.timeScale(), n = bars.t.length; ts.setVisibleLogicalRange({ from: n - 60, to: n - 1 }); });
  await g.waitForTimeout(700);
  const t1 = await g.evaluate(() => { const r = chart.timeScale().getVisibleLogicalRange(), a = Math.max(0, Math.ceil(r.from)), b = Math.min(bars.t.length - 1, Math.floor(r.to));
    const rows = [...$("bartable").tBodies[0].rows];
    return { n: b - a + 1, rows: rows.length, ok: rows.every((tr, j) => tr.cells[0].textContent === TZ.wall("America/New_York", bars.t[a + j])
             && tr.cells[4].textContent === fmt(bars.c[a + j])), heads: [...$("bartable").tHead.rows[0].cells].map((c) => c.textContent)[0] }; });
  check("D7: zoomed in, one table row per bar, its time in the zone and its close", t1.rows === t1.n && t1.ok && t1.heads === "Time", JSON.stringify(t1));
  // menus: Escape closes the one focus is in and puts focus on its summary, the view is not reset; one menu at a time
  const vr0 = await g.evaluate(() => chart.timeScale().getVisibleLogicalRange());
  await g.focus("#indmenu summary"); await g.keyboard.press("Enter"); await g.waitForTimeout(100);
  await g.keyboard.press("Tab"); await g.keyboard.press("Escape"); await g.waitForTimeout(150);
  const esc1 = await g.evaluate(() => ({ open: $("indmenu").open, focus: document.activeElement.closest("summary") ? document.activeElement.parentElement.id : document.activeElement.id,
                                         vr: chart.timeScale().getVisibleLogicalRange() }));
  check("D7: Escape inside a menu closes it, focus back on its button, the chart view kept",
        !esc1.open && esc1.focus === "indmenu" && Math.abs(esc1.vr.from - vr0.from) < 1e-6 && Math.abs(esc1.vr.to - vr0.to) < 1e-6, JSON.stringify(esc1));
  await g.click("#cmpmenu summary"); await g.click("#stylemenu summary"); await g.waitForTimeout(100);
  const one = await g.evaluate(() => [...document.querySelectorAll("#bar details[open]")].map((d) => d.id));
  check("D7: opening a menu closes the one that was open", JSON.stringify(one) === '["stylemenu"]', JSON.stringify(one));
  await g.click("#stylemenu summary");
  // Tab through the whole page: it comes back round (no trap), and every stop shows a focus outline
  await g.focus("#symbol");
  const stops = [];
  for (let i = 0; i < 80; i++) {
    const s = await g.evaluate(() => { const e = document.activeElement, cs = getComputedStyle(e);
      return { id: e.id || e.tagName.toLowerCase() + (e.parentElement ? ">" + (e.parentElement.id || "") : ""), vis: cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0 }; });
    stops.push(s);
    if (i > 0 && s.id === "symbol") break;
    await g.keyboard.press("Tab");
  }
  const round = stops.length > 10 && stops[stops.length - 1].id === "symbol";
  const noVis = stops.filter((s) => !s.vis && s.id !== "BODY" && s.id !== "body>").map((s) => s.id);
  check("D7: Tab goes round the page and back (no keyboard trap), the chart and the table among the stops", round
        && stops.some((s) => s.id === "chart") && stops.some((s) => s.id === "chartdata"), stops.map((s) => s.id).join(" "));
  check("D7: every Tab stop shows a focus outline", noVis.length === 0, noVis.join(" "));
  await setChart("chart-985", { compare: [], timezone: "UTC" });
  await g.close();
}
// D5: session breaks and extended-hours shading through the D6 time-zone layer. SYNU 1h, whole history (both 2026
// US DST changes). Shaded runs are bar index ranges from the service's calendar spans; in New York every shaded bar
// shows (view time) outside 09:30-16:00 and every other bar inside, on both sides of 2026-03-08; in Tokyo the same
// bars are shaded and show 13 or 14 hours later. Pixels: with shading on, a pre-market column differs from shading
// off and a mid-session column does not. The setting is chart state (an agent turns shading off; Alt+B and the
// button set both); the legend names the session; 24/7 symbols have no shading; daily bars show nothing.
{
  await setChart("chart-961", { symbol: "SYNU", timeframe: "1h", indicators: [], styles: {}, compare: [], timezone: "America/New_York",
                                sync: { link: null, crosshair: true, time: false }, sessions: { breaks: true, shading: true } });
  const p = await ctx.newPage();
  p.on("pageerror", (e) => errors.push(String(e)));
  p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await p.goto(`${BASE}/?chart=961&count=10000`);
  await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent) && tzName === "America/New_York", null, { timeout: 30000 });
  // per bar: shaded or not, and its view time's minute of day (view times read as UTC are the zone's wall clock)
  const judge = () => {
    const r = SESS.runs(), n = bars.t.length, shaded = new Uint8Array(n);
    for (let k = 0; k < r.a.length; k++) for (let i = r.a[k]; i < r.b[k]; i++) shaded[i] = 1;
    const mod = (v) => Math.floor((((v % 86400) + 86400) % 86400) / 60);
    const early = new Set(["2026-11-27", "2026-12-24"]);            // regular hours end 13:00 (NYSE)
    let bad = 0, nShaded = 0, earlyShaded = 0;
    for (let i = 0; i < n; i++) {
      const m = mod(vt[i]), e = early.has(new Date(vt[i] * 1000).toISOString().slice(0, 10)) ? 780 : 960;
      nShaded += shaded[i]; if (shaded[i] && e === 780 && m >= 780 && m < 960) earlyShaded++;
      if (!!shaded[i] !== !(m >= 570 && m < e)) bad++;
    }
    return { n, runs: r.a.length, breaks: r.breaks.length, nShaded, bad, earlyShaded, first: bars.t[0], last: bars.t[n - 1],
             shadedKey: Array.from(shaded).join("").length + ":" + r.a.join(",") };
  };
  const ny = await p.evaluate(judge);
  check("D5: SYNU 1h in New York: shaded bars are exactly those shown outside 09:30-16:00 (13:00 on 11-27), across both DST changes",
        ny.bad === 0 && ny.earlyShaded === 3 && ny.runs > 300 && ny.breaks > 150 && ny.nShaded > 0 && ny.nShaded < ny.n && ny.first < 1772323200, JSON.stringify({ ...ny, shadedKey: undefined }));
  // the first regular-hours bar shows 10:00 New York on Fri 03-06 (15:00Z) and on Mon 03-09 (14:00Z)
  const dst = await p.evaluate(() => {
    const r = SESS.runs(), out = [];
    for (const day of [Date.UTC(2026, 2, 6) / 1000, Date.UTC(2026, 2, 9) / 1000]) {
      const k = r.a.findIndex((a, j) => bars.t[a] >= day && !r.post[j]);   // that day's pre-market run
      const i = r.b[k];                                                               // its first regular bar
      out.push([new Date(bars.t[i] * 1000).toISOString().slice(11, 16), new Date(vt[i] * 1000).toISOString().slice(11, 16),
                new Date(bars.t[r.a[k]] * 1000).toISOString().slice(11, 16), new Date(vt[r.a[k]] * 1000).toISOString().slice(11, 16)]);
    }
    return out;
  });
  check("D5: across 2026-03-08 the pre-market starts 04:00 and regular bars 10:00 New York (09:00Z/15:00Z, then 08:00Z/14:00Z)",
        JSON.stringify(dst) === JSON.stringify([["15:00", "10:00", "09:00", "04:00"], ["14:00", "10:00", "08:00", "04:00"]]), JSON.stringify(dst));
  // pixels on Monday 03-09 (zoomed in): a pre-market column changes with shading, a mid-session column does not
  const px = async () => p.evaluate(async () => {
    const day = Date.UTC(2026, 2, 9) / 1000, i0 = bars.t.findIndex((t) => t >= day);
    chart.timeScale().setVisibleLogicalRange({ from: i0 - 4, to: i0 + 30 });
    for (let k = 0; k < 4; k++) await frame();
    const cv = chart.panes()[0].getHTMLElement().querySelector("canvas"), g = cv.getContext("2d"), dpr = cv.width / cv.clientWidth;
    const col = (i) => { const x = Math.round(chart.timeScale().logicalToCoordinate(i) * dpr); const d = g.getImageData(x, 0, 1, cv.height).data;
      let sum = 0; for (let j = 0; j < d.length; j++) sum = (sum * 31 + d[j]) >>> 0; return sum; };
    const pre = i0 + 2, reg = bars.t.findIndex((t) => t >= day + 17 * 3600);   // 06:00 and 13:00 New York (EDT)
    return { pre: col(pre), reg: col(reg), label: SESS.label(pre), regLabel: SESS.label(reg) };
  });
  const on1 = await px();
  await setChart("chart-961", { sessions: { shading: false } });                       // as an agent would (MCP, CLI)
  await p.waitForFunction(() => !SESS.cfg().shading, null, { timeout: 15000 }).catch(() => {});
  const off1 = await px();
  const st1 = await p.evaluate(() => ({ cfg: SESS.cfg(), pressed: $("sessions").getAttribute("aria-pressed") }));
  check("D5: shading drawn on a pre-market column only (pixels differ with shading off there, not mid-session)",
        on1.pre !== off1.pre && on1.reg === off1.reg, JSON.stringify([on1, off1]));
  check("D5: an agent's change turns shading off in the window (breaks kept; button mixed)",
        st1.cfg.shading === false && st1.cfg.breaks === true && st1.pressed === "mixed", JSON.stringify(st1));
  check("D5: legend text names the session (not colour alone); none with shading off",
        on1.label === "Pre-market" && on1.regLabel === "Regular hours" && off1.label === "", JSON.stringify([on1.label, on1.regLabel, off1.label]));
  await p.focus("#chart"); await p.keyboard.press("Alt+b"); await p.waitForTimeout(800);
  let w = (await api("/v1/workspace/charts/chart-961")).state;
  check("D5: Alt+B sets both off in the chart's state", JSON.stringify(w.sessions) === '{"breaks":false,"shading":false}'
        && await p.evaluate(() => $("sessions").getAttribute("aria-pressed")) === "false", JSON.stringify(w.sessions));
  await p.click("#sessions"); await p.waitForTimeout(800);
  w = (await api("/v1/workspace/charts/chart-961")).state;
  check("D5: the button sets both on again", JSON.stringify(w.sessions) === '{"breaks":true,"shading":true}', JSON.stringify(w.sessions));
  await p.evaluate(() => { const day = Date.UTC(2026, 2, 9) / 1000, i0 = bars.t.findIndex((t) => t >= day);
    chart.timeScale().setVisibleLogicalRange({ from: i0 - 20, to: i0 + 40 }); });
  await p.waitForTimeout(400);
  await p.screenshot({ path: `${OUT}/d5-sessions-newyork.png` });
  // hover a pre-market bar: the legend reads it out
  const hov = await p.evaluate(() => { const day = Date.UTC(2026, 2, 9) / 1000, i = bars.t.findIndex((t) => t >= day) + 1;
    return { x: chart.timeScale().logicalToCoordinate(i), box: $("chart").getBoundingClientRect().toJSON() }; });
  await p.mouse.move(hov.box.x + hov.x, hov.box.y + 200); await p.waitForTimeout(300);
  const lg = await p.evaluate(() => $("legend").textContent);
  check("D5: hovering a pre-market bar, the legend says Session Pre-market", /Session\s*Pre-market/.test(lg), lg.slice(0, 200));
  // Tokyo: the same bars shaded; shown 13 h (EDT) or 14 h (EST) after New York
  await setChart("chart-961", { timezone: "Asia/Tokyo" });
  await p.waitForFunction(() => tzName === "Asia/Tokyo", null, { timeout: 15000 }).catch(() => {});
  await p.waitForTimeout(600);
  const tk = await p.evaluate(() => {
    const r = SESS.runs(), n = bars.t.length, shaded = new Uint8Array(n);
    for (let k = 0; k < r.a.length; k++) for (let i = r.a[k]; i < r.b[k]; i++) shaded[i] = 1;
    const fmt = (v) => new Date(v * 1000).toISOString().slice(0, 16);
    const i0 = bars.t.indexOf(Date.UTC(2026, 2, 9, 8) / 1000), fri = bars.t.indexOf(Date.UTC(2026, 2, 6, 9) / 1000);
    return { pre: [shaded[i0], shaded[fri], shaded[i0 - 1] === undefined ? 1 : shaded[i0 - 1]], key: Array.from(shaded).join("").length + ":" + r.a.join(","), mon: fmt(vt[i0]), fri: fmt(vt[fri]), tz: tzName };
  });
  check("D5: in Tokyo the same bars are shaded, at their Tokyo times (Mon 04:00 EDT = 17:00 JST, Fri 04:00 EST = 18:00 JST)",
        tk.key === ny.shadedKey && tk.pre.join() === "1,1,1" && tk.mon === "2026-03-09T17:00" && tk.fri === "2026-03-06T18:00", JSON.stringify({ ...tk, key: tk.key.slice(0, 40) }));
  const on2 = await px();
  await setChart("chart-961", { sessions: { shading: false } });
  await p.waitForFunction(() => !SESS.cfg().shading, null, { timeout: 15000 }).catch(() => {});
  const off2 = await px();
  check("D5: in Tokyo the pre-market column is still the shaded one (pixels)", on2.pre !== off2.pre && on2.reg === off2.reg, JSON.stringify([on2, off2]));
  await setChart("chart-961", { sessions: { shading: true } });
  await p.waitForTimeout(600);
  await p.screenshot({ path: `${OUT}/d5-sessions-tokyo.png` });
  // 24/7 symbol: breaks at UTC midnight, no shading; daily: nothing
  await setChart("chart-961", { symbol: "SYNA", timeframe: "15m", timezone: "UTC" });
  await p.waitForFunction(() => st.symbol === "SYNA" && st.timeframe === "15m" && bars && bars.symbol === "SYNA", null, { timeout: 30000 }).catch(() => {});
  await p.waitForTimeout(600);
  const syna = await p.evaluate(() => { const r = SESS.runs(); return { runs: r.a.length, breaks: r.breaks.length,
    mid: r.breaks.every((i) => bars.t[i] % 86400 === 0), label: SESS.label(bars.t.length - 1) }; });
  check("D5: a 24/7 symbol shows no shading and no session label; breaks at UTC midnight", syna.runs === 0 && syna.breaks > 10
        && syna.mid && syna.label === "", JSON.stringify(syna));
  await setChart("chart-961", { symbol: "SYNU", timeframe: "1d" });
  await p.waitForFunction(() => st.symbol === "SYNU" && st.timeframe === "1d" && bars && bars.timeframe === "1d", null, { timeout: 30000 }).catch(() => {});
  await p.waitForTimeout(600);
  const daily = await p.evaluate(() => { const r = SESS.runs(); return { runs: r.a.length, breaks: r.breaks.length, n: bars.t.length }; });
  check("D5: hidden on daily bars", daily.runs === 0 && daily.breaks === 0 && daily.n > 150, JSON.stringify(daily));
  // cost: drawing with 10k+ bars on screen (SYNU 1m, 10,000 loaded and visible); the primitive's own draw time
  await setChart("chart-961", { timeframe: "1m" });
  await p.waitForFunction(() => st.timeframe === "1m" && bars && bars.timeframe === "1m", null, { timeout: 30000 }).catch(() => {});
  const cost = await p.evaluate(async () => {
    const n = bars.t.length; chart.timeScale().setVisibleLogicalRange({ from: n - 10000, to: n });
    for (let k = 0; k < 4; k++) await frame();
    const cv = document.createElement("canvas"); cv.width = 1400; cv.height = 600; const ctx = cv.getContext("2d");
    const target = { useMediaCoordinateSpace: (f) => f({ context: ctx, mediaSize: { width: 1400, height: 600 } }) };
    const r = SESS.primitive.paneViews()[0].renderer();
    for (let k = 0; k < 20; k++) r.draw(target);
    const t0 = performance.now(); for (let k = 0; k < 200; k++) r.draw(target); const ms = (performance.now() - t0) / 200;
    return { ms: +ms.toFixed(3), runs: SESS.runs().a.length, n };
  });
  check("D5: session drawing costs under 2 ms a frame with 10,000 1m bars visible", cost.ms < 2 && cost.runs > 10, JSON.stringify(cost));
  console.log(`  D5 draw cost: ${JSON.stringify(cost)}`);
  await p.close();
}

// F2: tick replay. Pick a start bar (click, and keyboard), step a tick batch and a bar, play at 100x and as fast as
// possible. The page's forming bar and its trade delta must equal the service's bar and vdelta/CVD at every close
// (stats), its incremental bars and indicator values must equal a fresh service read with end = the forming bar
// (audit), and no bars/indicators/trades request may reach past the replay clock. D6 (New York) and D2 (zoomed out:
// merged candles) with the forming bar; SYNU skips the closed market overnight; exit gives the whole chart back.
{
  const reqs = [];
  const openR = async (id, extra = "", c = ctx) => {
    const p = await c.newPage();
    p.on("pageerror", (e) => errors.push(String(e.stack || e)));
    p.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
    p.on("request", (q) => { const u = new URL(q.url()); if (/^\/v1\/(bars|indicators|trades|replay\/ticks|replay\/provisional)$/.test(u.pathname)) reqs.push(u); });
    await p.goto(`${BASE}/?chart=${id}${extra}`);
    await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
    return p;
  };
  const rs = (p) => p.evaluate(() => REPLAY.state());
  const waitStatus = (p, re) => p.waitForFunction((s) => new RegExp(s).test(document.getElementById("status").textContent), re.source, { timeout: 30000 });
  await setChart("chart-970", { symbol: "SYNA", timeframe: "1m", chart_type: "candles", indicators: ["ema:20", "rsi:14", "vdelta", "cvd"],
                                styles: {}, compare: [], timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const p = await openR(970, "&count=5000");
  const full = await p.evaluate(() => ({ n: bars.t.length, end: bars.end_index, last: bars.t[bars.t.length - 1] }));
  // click path: the Replay button, then a click on bar 1,000 of the 5,000 loaded
  await p.click("#replay");
  const pick = await p.evaluate(() => ({ picking: REPLAY.state().picking, bar: !$("replaybar").hidden, pressed: $("replay").getAttribute("aria-pressed") }));
  check("F2: Replay button: pick mode, replay bar shown, button pressed", pick.picking && pick.bar && pick.pressed === "true", JSON.stringify(pick));
  await p.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: 900, to: 1100 }));
  await p.waitForTimeout(300);
  const x700 = await p.evaluate(() => chart.timeScale().logicalToCoordinate(1000));
  const box = await p.locator("#chart").boundingBox();
  await p.mouse.click(box.x + x700, box.y + 200);
  await waitStatus(p, /replay from/);
  let s = await rs(p);
  const trunc = await p.evaluate(() => ({ n: bars.t.length, end: bars.end_index, last: bars.t[bars.t.length - 1], ind: indData.end_index,
                                          indn: indData.t.length, libLast: chart.timeScale().timeToIndex(bars.t.at(-1), false) === bars.t.length - 1
                                          && chart.timeScale().timeToIndex(bars.t.at(-1) + 60, false) === null }));
  check("F2: a click on a bar starts replay after it: the chart ends at that bar (bars and indicators end there)",
        s.on && s.cur === full.end - 5000 + 1001 && trunc.end === s.cur && trunc.ind === s.cur && trunc.indn === trunc.n
        && trunc.last < s.clock && trunc.libLast, JSON.stringify({ s, trunc, full }));
  // one tick batch: a forming bar appears, built from its first trade(s)
  await p.click("#rptick"); await p.evaluate(() => REPLAY.idle()); await p.evaluate(() => REPLAY.provIdle());
  s = await rs(p);
  const fb1 = await p.evaluate(() => ({ n: bars.t.length, o: bars.o.at(-1), c: bars.c.at(-1), t: bars.t.at(-1), lib: main.data().at(-1),
                                        legend: $("legend").textContent, d: indData.indicators.find((x) => x.kind === "vdelta").lines.delta.at(-1),
                                        ema: indData.indicators.find((x) => x.kind === "ema").lines.ema.at(-1) }));
  // F2 rest: EMA on the forming bar is the service's provisional value for this forming bar (end = the forming bar)
  const pv1 = await api(`/v1/replay/provisional?symbol=SYNA&timeframe=1m&end=${s.fb.i}&o=${s.fb.o}&h=${s.fb.h}&l=${s.fb.l}&c=${s.fb.c}&v=${s.fb.v}&spec=ema:20`);
  check("F2: step one tick batch: a forming bar from its trades, drawn, with live delta and EMA (the service's provisional value)",
        s.fb && s.fb.n >= 1 && fb1.n === trunc.n + 1 && fb1.o === s.fb.o && fb1.c === s.fb.c && fb1.lib.time === fb1.t
        && fb1.lib.close === s.fb.c && fb1.d === s.fb.delta && fb1.ema === pv1.indicators[0].lines.ema && fb1.ema !== null
        && s.clock >= fb1.t, JSON.stringify({ s, fb1, pv1: pv1.indicators }));
  for (let i = 0; i < 4; i++) await p.click("#rptick");
  await p.evaluate(() => REPLAY.idle());
  const s5 = await rs(p);
  check("F2: tick batches accumulate in the forming bar (or close it)", s5.fb && (s5.fb.n > s.fb.n || s5.cur > s.cur), JSON.stringify(s5.fb));
  // step bars (five quick clicks): each close is checked against the service's bar, vdelta and CVD
  const cur5 = s5.cur;
  for (let i = 0; i < 5; i++) await p.click("#rpbar");
  await p.evaluate(() => REPLAY.idle());
  s = await rs(p);
  check("F2: step one bar x5: five bars closed, each equal to the service's (OHLCV, delta, CVD)", s.cur === cur5 + 5
        && s.stats.verified >= 5 && s.stats.mismatches.length === 0 && s.stats.delta_verified >= 5 && s.stats.delta_mismatches.length === 0
        && s.stats.cvd_verified >= 5 && s.stats.cvd_mismatches.length === 0, JSON.stringify(s.stats));
  let au = await p.evaluate(() => REPLAY.audit());
  check("F2: the page's incremental bars and indicators equal a fresh service read up to the clock", au.bars_equal && au.ind_diffs === 0
        && au.ind_values > 0 && au.end_index === s.cur, JSON.stringify(au));
  // play at 100x for about 3 s
  await p.selectOption("#rpspeed", "100");
  const c0 = (await rs(p)).clock, w0 = Date.now();
  await p.click("#rpplay");
  await p.waitForTimeout(3000);
  await p.click("#rpplay");
  const el = (Date.now() - w0) / 1000;
  await p.evaluate(() => REPLAY.idle());               // a close in flight lands
  s = await rs(p);
  check("F2: 100x: the clock ran about 100 replay seconds a second, bars closed on the way, all equal to the service's",
        !s.playing && s.clock - c0 > 150 && s.clock - c0 < 100 * el + 5 && s.stats.mismatches.length === 0
        && s.stats.delta_mismatches.length === 0 && s.cur > trunc.end + 6, JSON.stringify({ ran: s.clock - c0, el, cur: s.cur, st: s.stats }));
  // as fast as possible
  await p.selectOption("#rpspeed", "0");
  const k0 = (await rs(p)).stats.closed, m0 = Date.now(), t0n = (await rs(p)).stats.consumed;
  await p.click("#rpplay");
  await p.waitForTimeout(3000);
  await p.click("#rpplay");
  const mx = (Date.now() - m0) / 1000;
  await p.evaluate(() => REPLAY.idle());
  s = await rs(p);
  const maxRate = { bars_per_s: +((s.stats.closed - k0) / mx).toFixed(1), trades_per_s: Math.round((s.stats.consumed - t0n) / mx) };
  console.log("F2 max speed (SYNA 1m, headless, host load in the report):", JSON.stringify(maxRate));
  check("F2: as fast as possible: many bars closed, every one equal to the service's", s.stats.closed - k0 > 20 && s.stats.mismatches.length === 0
        && s.stats.delta_mismatches.length === 0 && s.stats.cvd_mismatches.length === 0, JSON.stringify({ maxRate, st: s.stats }));
  au = await p.evaluate(() => REPLAY.audit());
  check("F2: after playing: page bars and every indicator value still equal the service's read with end = clock", au.bars_equal
        && au.ind_diffs === 0 && au.end_index === s.cur, JSON.stringify(au));
  const ahead = reqs.filter((u) => u.pathname !== "/v1/replay/ticks" && u.searchParams.has("end") && +u.searchParams.get("end") > s.cur);
  const noEnd = reqs.filter((u) => u.pathname !== "/v1/replay/ticks" && !u.searchParams.has("end")).length;
  check("F2: no look-ahead: no bars/indicators/trades request ends past the forming bar, and no bar closed before the clock passed its end",
        ahead.length === 0 && noEnd >= 1 && s.stats.early_closes === 0, JSON.stringify({ ahead: ahead.map(String).slice(0, 3), noEnd, early: s.stats.early }));
  // the replay state is the window's, not the chart's
  const ws = await api("/v1/workspace/charts/chart-970");
  check("F2: replay is not saved in the chart's state", !JSON.stringify(ws.state).includes("replay") && ws.state.symbol === "SYNA",
        JSON.stringify(ws.state).slice(0, 200));
  // keyboard: Exit, then arrows to a bar, Alt+K, Space plays, Space pauses, . and , step, + and - set the speed
  await p.click("#rpexit");
  await p.waitForFunction((e) => !REPLAY.on() && bars && bars.end_index === e && bars.t.length === 5000 && $("replaybar").hidden, full.end, { timeout: 30000 });
  const back = await p.evaluate(() => ({ end: bars.end_index, n: bars.t.length, last: bars.t.at(-1), pressed: $("replay").getAttribute("aria-pressed") }));
  check("F2: Exit gives the whole chart back", back.end === full.end && back.last === full.last && back.pressed === "false", JSON.stringify(back));
  await p.focus("#chart");
  await p.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: 300, to: 500 }));
  await p.waitForTimeout(300);                         // the library applies a range on its next frame
  await p.keyboard.press("End");
  for (let i = 0; i < 10; i++) await p.keyboard.press("ArrowLeft");
  const kb = await p.evaluate(() => kbIndex);
  await p.keyboard.press("Alt+k");
  await waitStatus(p, /replay from/);
  s = await rs(p);
  check("F2: keyboard: arrows to a bar, Alt+K starts replay after it", s.on && s.cur === full.end - 5000 + kb + 1, JSON.stringify({ kb, cur: s.cur }));
  await p.selectOption("#rpspeed", "1");
  await p.focus("#chart");
  await p.keyboard.press(","); await p.evaluate(() => REPLAY.idle());
  const kt = await rs(p);
  await p.keyboard.press("."); await p.evaluate(() => REPLAY.idle());
  const kbar = await rs(p);
  await p.keyboard.press("+"); await p.keyboard.press("+");
  const sp = (await rs(p)).speed;
  await p.keyboard.press(" "); await p.waitForTimeout(800);
  const pl = await rs(p);
  await p.keyboard.press(" "); await p.waitForTimeout(100);
  const pa = await rs(p);
  check("F2: keyboard: , steps a tick batch, . a bar, + speeds up, Space plays and pauses", kt.fb && kt.fb.n >= 1 && kbar.cur === s.cur + 1
        && sp === 5 && pl.playing && !pa.playing && pa.clock > kbar.clock, JSON.stringify({ kt: kt.fb, kbar: kbar.cur, sp, pl: pl.playing, pa: pa.playing }));
  const rd = await p.evaluate(() => ({ clock: $("rpclock").textContent, info: $("rpinfo").textContent, legend: $("legend").textContent }));
  check("F2: replay bar shows the clock (UTC here) and the state in words", /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$/.test(rd.clock)
        && /paused/.test(rd.info) && /closed/.test(rd.info), JSON.stringify(rd));
  await p.keyboard.press("Alt+k");
  await p.waitForFunction(() => !REPLAY.on() && $("replaybar").hidden, null, { timeout: 30000 });
  await p.close();

  // D6: New York. The forming bar's library time is its UTC time plus the zone's offset; the clock reads EST.
  await setChart("chart-971", { symbol: "SYNA", timeframe: "5m", chart_type: "candles", indicators: ["vdelta"], styles: {}, compare: [],
                                timezone: "America/New_York", sync: { link: null, crosshair: true, time: false } });
  const z = await openR(971, "&count=1000");
  await z.evaluate(() => REPLAY.startAt(900));
  await waitStatus(z, /replay from/);
  for (let i = 0; i < 3; i++) await z.click("#rptick");
  await z.click("#rpbar"); await z.click("#rptick"); await z.evaluate(() => REPLAY.idle());
  const zz = await z.evaluate(() => ({ t: bars.t.at(-1), v: vt.at(-1), lib: main.data().at(-1).time, off: TZ.offsetAt("America/New_York", bars.t.at(-1)),
                                       clock: $("rpclock").textContent, st: REPLAY.state(), back: U(vt.at(-1)) }));
  check("D6+F2: New York: the forming bar goes to the library in view time (UTC + offset) and maps back; clock in EST",
        zz.v === zz.t + zz.off && zz.lib === zz.v && zz.back === zz.t && zz.off === -18000 && / EST$/.test(zz.clock)
        && zz.st.stats.mismatches.length === 0 && zz.st.stats.delta_mismatches.length === 0, JSON.stringify(zz));
  const wantClock = await z.evaluate(() => { const c = REPLAY.clock(); return new Date((c - 18000) * 1000).toISOString().slice(0, 19).replace("T", " "); });
  check("D6+F2: the clock is the replay time in New York", zz.clock.startsWith(wantClock.slice(0, 16)), `${zz.clock} vs ${wantClock}`);
  await z.evaluate(() => REPLAY.exit());
  await z.close();
  await setChart("chart-971", { timezone: "UTC" });

  // D2: zoomed out, the merged bucket holding the forming bar is rebuilt as it grows (highest high, last close)
  await setChart("chart-972", { symbol: "SYNA", timeframe: "1m", chart_type: "candles", indicators: [], styles: {}, compare: [], timezone: "UTC",
                                sync: { link: null, crosshair: true, time: false } });
  const d = await openR(972, "&count=5000");
  await d.evaluate(() => REPLAY.startAt(4000));
  await waitStatus(d, /replay from/);
  await d.evaluate(() => { chart.timeScale().fitContent(); });
  await d.waitForTimeout(400);
  await d.click("#rpbar"); await d.click("#rpbar");
  for (let i = 0; i < 4; i++) await d.click("#rptick");
  await d.evaluate(() => REPLAY.idle()); await d.waitForTimeout(300);   // and the throttled zoomed-out redraw
  const dd = await d.evaluate(() => {
    const k = thinLevel, n = bars.t.length, data = main.data(), at = new Map(data.map((x) => [x.time, x]));
    const s0 = Math.floor((n - 1) / k) * k, x = at.get(vt[s0]);
    return { k, n, real: data.length, idx: chart.timeScale().timeToIndex(vt[n - 1], false) === n - 1,
             ok: !!x && x.open === bars.o[s0] && x.close === bars.c[n - 1] && x.high === Math.max(...bars.h.slice(s0, n)) && x.low === Math.min(...bars.l.slice(s0, n)),
             st: REPLAY.state().stats };
  });
  check("D2+F2: zoomed out: the last merged candle includes the forming bar; every bar kept on the time scale",
        dd.k >= 2 && dd.ok && dd.idx && dd.real === Math.ceil(dd.n / dd.k) && dd.st.mismatches.length === 0, JSON.stringify(dd));
  await d.evaluate(() => REPLAY.exit());
  await d.close();

  // SYNU (sessioned): replay over the session's end; the closed market overnight is skipped, the next session's
  // first bar gets a session break, and every bar still equals the service's
  await setChart("chart-973", { symbol: "SYNU", timeframe: "5m", chart_type: "candles", indicators: ["vdelta", "cvd"], styles: {}, compare: [],
                                timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const u = await openR(973, "&count=1000");
  const i0 = await u.evaluate(() => { for (let i = bars.t.length - 300; i > 0; i--) if (bars.t[i + 1] - bars.t[i] > 3600) return i - 3; return -1; });
  await u.evaluate((i) => REPLAY.startAt(i), i0);
  await waitStatus(u, /replay from/);
  const brk0 = await u.evaluate(() => bars.sessions.breaks.length);
  await u.evaluate(() => REPLAY.setSpeed(100));
  await u.click("#rpplay");
  await u.waitForFunction(() => REPLAY.state().cur >= REPLAY.state().stats.closed + 0 && REPLAY.state().stats.skipped_gaps >= 1 && REPLAY.state().stats.closed >= 6,
                          null, { timeout: 30000 }).catch(() => {});
  await u.click("#rpplay");
  await u.evaluate(() => REPLAY.idle());
  const uu = await u.evaluate(() => ({ st: REPLAY.state(), brk: bars.sessions.breaks.length, gap: bars.t.at(-1) - bars.t[bars.t.length - 2] }));
  const ua = await u.evaluate(() => REPLAY.audit());
  check("F2: SYNU: the overnight close is skipped at 100x; a session break on the new session's bar; CVD resets as the service's",
        uu.st.stats.skipped_gaps >= 1 && uu.brk > brk0 && uu.st.stats.mismatches.length === 0 && uu.st.stats.cvd_mismatches.length === 0
        && uu.st.stats.cvd_verified >= 6 && ua.bars_equal && ua.ind_diffs === 0, JSON.stringify({ uu, ua }));
  await u.evaluate(() => REPLAY.exit());
  await u.close();

  // Heikin Ashi and trade markers in replay: the closed HA bars are the service's (truncated), the trades list ends
  // before the clock
  await setChart("chart-975", { symbol: "SYNA", timeframe: "1h", chart_type: "ha", indicators: ["ema:20"], styles: {}, compare: [],
                                timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const h = await openR(975, "&count=2000&trades=1");
  await h.evaluate(() => REPLAY.startAt(1500));
  await waitStatus(h, /replay from/);
  for (let i = 0; i < 3; i++) await h.click("#rpbar");
  await h.evaluate(() => REPLAY.idle());
  const hs = await h.evaluate(async () => ({ st: REPLAY.state(), au: await REPLAY.audit(), tr: tradeData && tradeData.end_index,
                                             lastTrade: tradeData && tradeData.trades.length ? tradeData.trades.at(-1).time : null, t0: bars.t[0] }));
  check("F2: Heikin Ashi in replay: closed HA bars equal the service's; trade markers end before the clock",
        hs.st.stats.unverified_ha >= 3 && hs.au.bars_equal && hs.au.ind_diffs === 0 && hs.tr !== null && hs.tr <= hs.st.cur
        && (hs.lastTrade === null || hs.lastTrade < hs.st.clock), JSON.stringify({ st: hs.st.stats, au: hs.au, tr: hs.tr, cur: hs.st.cur }));
  await h.evaluate(() => REPLAY.exit());
  await h.close();
  await setChart("chart-975", { chart_type: "candles" });

  // ---------------------------------------------------------------- F2 rest (chart-976..984)
  // Live values on the forming bar for every indicator kind (the service's provisional values, /v1/replay/provisional),
  // each checked at its close against the service's closed value (equal: tolerance zero); Heikin Ashi likewise;
  // compare lines, trade markers and equity truncated at the clock as replay advances; a timeframe change keeps the
  // clock. No request ends past the forming bar.
  const aheadOf = (rq, sym, cur) => rq.filter((u) => u.searchParams.get("symbol") === sym && u.pathname !== "/v1/replay/ticks"
                                               && u.searchParams.has("end") && +u.searchParams.get("end") > cur);
  const formingOk = async (pg) => pg.evaluate(async () => {    // the page's forming values against a fresh provisional read
    await REPLAY.provIdle();
    const s = REPLAY.state(), f = s.fb, fv = s.forming;
    if (!f || !fv) return { ok: false, why: "no forming bar", s };
    const spec = [...st.inds].filter((x) => !["vdelta", "cvd"].includes(x.split(":")[0])).join(",");
    const r = await api(`/v1/replay/provisional?symbol=${st.symbol}&timeframe=${st.timeframe}&end=${f.i}&o=${f.o}&h=${f.h}&l=${f.l}&c=${f.c}&v=${f.v}` +
                        `&spec=${encodeURIComponent(spec)}` + (st.ctype === "ha" ? "&transform=heikin_ashi" : ""));
    const diffs = [], nulls = [];
    let n = 0;
    for (const it of r.indicators) for (const k in it.lines) {
      n++;
      if (fv.values[`${it.id}.${k}`] !== it.lines[k]) diffs.push([it.id, k, fv.values[`${it.id}.${k}`], it.lines[k]]);
      if (it.lines[k] === null) nulls.push(`${it.id}.${k}`);
    }
    const ha = r.heikin_ashi ? JSON.stringify(r.heikin_ashi) === JSON.stringify(fv.ha) : true;
    return { ok: diffs.length === 0 && ha && fv.t === f.t, n, diffs, nulls, ha, method: r.method, i: f.i };
  });
  const kinds = [["chart-976", ["ema:20", "sma:20", "wma:20", "bb:20:2", "rsi:14", "rmi:14:5", "stoch:14:1:3", "vwap"]],
                 ["chart-977", ["macd:12:26:9", "atr:14", "vma:20", "vdelta_est", "cvd_est", "vdelta", "cvd"]]];
  for (const [id, inds] of kinds) {
    reqs.length = 0;
    await setChart(id, { symbol: "SYNA", timeframe: "1m", chart_type: "candles", indicators: inds, styles: {}, compare: [],
                         timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
    const g = await openR(id.slice(6), "&count=5000");
    await g.evaluate(() => REPLAY.startAt(4000));
    await waitStatus(g, /replay from/);
    for (let i = 0; i < 3; i++) await g.click("#rptick");
    await g.evaluate(() => REPLAY.idle());
    const f1 = await formingOk(g);
    check(`F2 rest (${inds.length} kinds): the forming bar shows every indicator line live, the service's provisional values for it`,
          f1.ok && f1.n >= inds.length && f1.nulls.length === 0 && f1.method === "step", JSON.stringify(f1));
    for (let i = 0; i < 6; i++) await g.click("#rptick");
    await g.evaluate(() => REPLAY.idle());
    const f2 = await formingOk(g);
    check(`F2 rest (${inds.length} kinds): more trades, the forming values follow (still the provisional values of the bar as it is now)`,
          f2.ok, JSON.stringify(f2));
    for (let i = 0; i < 5; i++) await g.click("#rpbar");
    await g.evaluate(() => REPLAY.idle());
    let s = await rs(g);
    check(`F2 rest (${inds.length} kinds): at each close the last provisional values (from the final forming bar) equal the service's closed values`,
          s.stats.prov_bars >= 5 && s.stats.prov_verified >= 5 * (f1.n || 1) && s.stats.prov_mismatches.length === 0
          && s.stats.mismatches.length === 0, JSON.stringify(s.stats));
    await g.selectOption("#rpspeed", "100");
    await g.click("#rpplay"); await g.waitForTimeout(2500); await g.click("#rpplay");
    await g.evaluate(() => REPLAY.idle());
    s = await rs(g);
    const au = await g.evaluate(() => REPLAY.audit());
    check(`F2 rest (${inds.length} kinds): played at 100x: every close equal, page values equal a fresh read, nothing past the clock`,
          s.stats.prov_mismatches.length === 0 && s.stats.prov_bars >= 7 && au.bars_equal && au.ind_diffs === 0
          && aheadOf(reqs, "SYNA", s.cur).length === 0, JSON.stringify({ st: s.stats, au, ahead: aheadOf(reqs, "SYNA", s.cur).map(String).slice(0, 3) }));
    await g.evaluate(() => REPLAY.exit());
    await g.close();
  }

  // Heikin Ashi: the forming HA bar is the service's (seeded from its unrounded HA open and close), equal at close
  await setChart("chart-978", { symbol: "SYNA", timeframe: "1h", chart_type: "ha", indicators: ["ema:20", "rsi:14"], styles: {}, compare: [],
                                timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const ha = await openR(978, "&count=2000");
  await ha.evaluate(() => REPLAY.startAt(1500));
  await waitStatus(ha, /replay from/);
  for (let i = 0; i < 4; i++) await ha.click("#rptick");
  await ha.evaluate(() => REPLAY.idle());
  const hf = await formingOk(ha);
  const hlib = await ha.evaluate(() => { const d = main.data().at(-1); return { o: d.open, h: d.high, l: d.low, c: d.close }; });
  check("F2 rest: Heikin Ashi: the forming HA bar (bars and the library) is the service's provisional HA bar",
        hf.ok && hf.ha && JSON.stringify(hlib) === JSON.stringify((await ha.evaluate(() => REPLAY.state().forming.ha))), JSON.stringify({ hf, hlib }));
  for (let i = 0; i < 3; i++) await ha.click("#rpbar");
  await ha.evaluate(() => REPLAY.idle());
  const hs2 = await rs(ha);
  check("F2 rest: Heikin Ashi: at each close the provisional HA bar equals the service's closed HA bar",
        hs2.stats.ha_verified >= 3 && hs2.stats.ha_mismatches.length === 0 && hs2.stats.prov_mismatches.length === 0, JSON.stringify(hs2.stats));
  await ha.evaluate(() => REPLAY.exit());
  await ha.close();

  // Near the start of the data (end < 1,600: the warm-up and seeds) the service runs the indicator code itself
  await setChart("chart-979", { symbol: "SYNM", timeframe: "1h", chart_type: "candles", indicators: ["ema:20", "macd:12:26:9", "stoch:14:1:3", "vwap"],
                                styles: {}, compare: [], timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const pf = await openR(979, "&count=5000");
  await pf.evaluate(() => REPLAY.startAt(40));
  await waitStatus(pf, /replay from/);
  for (let i = 0; i < 3; i++) await pf.click("#rptick");
  await pf.evaluate(() => REPLAY.idle());
  const pff = await formingOk(pf);
  for (let i = 0; i < 4; i++) await pf.click("#rpbar");
  await pf.evaluate(() => REPLAY.idle());
  const pfs = await rs(pf);
  check("F2 rest: near the data's start (prefix method, warm-up): forming values are the service's, equal at every close",
        pff.ok && pff.method === "prefix" && pfs.stats.prov_bars >= 4 && pfs.stats.prov_mismatches.length === 0, JSON.stringify({ pff, st: pfs.stats }));
  await pf.evaluate(() => REPLAY.exit());
  await pf.close();

  // Compare lines in replay (New York, D6): only the compared symbol's bars closed by the clock; they grow at closes
  await setChart("chart-980", { symbol: "SYNM", timeframe: "1m", chart_type: "candles", indicators: [], styles: {}, compare: ["SYNA"],
                                timezone: "America/New_York", sync: { link: null, crosshair: true, time: false } });
  reqs.length = 0;
  const cp = await openR(980, "&count=3000");
  await cp.evaluate(() => REPLAY.startAt(2000));
  await waitStatus(cp, /replay from/);
  const cmpState = (pg) => pg.evaluate(async () => {
    const s = REPLAY.state(), x = cmpSeries[0];
    const want = await api(`/v1/bars?symbol=SYNA&timeframe=1m&count=${x.full.length}&end=${x.end}`);
    const at = await api(`/v1/replay/at?symbol=SYNA&timeframe=1m&t=${s.clock}`);
    const lib = x.series.data();
    const wm = new Map(want.t.map((t, j) => [t, want.c[j]]));
    return { cur: s.cur, tcur: s.tcur, clock: s.clock, n: x.full.length, end: x.end, atIndex: at.index,
             last: x.full.at(-1).time, equal: x.full.every((p) => wm.get(p.time) === p.value),
             libView: lib.length > 0 && lib.at(-1).time === V(x.full.at(-1).time) && U(lib.at(-1).time) === x.full.at(-1).time,
             reads: s.stats.compare_reads };
  });
  const c1 = await cmpState(cp);
  check("F2 rest: compare in replay: the compared line ends before the forming bar (bars closed by the clock), values the service's",
        c1.n > 100 && c1.last < c1.tcur && c1.end <= c1.atIndex && c1.equal && c1.libView, JSON.stringify(c1));
  for (let i = 0; i < 5; i++) await cp.click("#rpbar");
  await cp.evaluate(() => REPLAY.idle());
  const c2 = await cmpState(cp);
  check("F2 rest: compare in replay: the line grows as bars close (five more), still before the forming bar, in view time (D6)",
        c2.n >= c1.n + 5 && c2.last < c2.tcur && c2.end <= c2.atIndex && c2.equal && c2.libView && c2.reads >= 5, JSON.stringify(c2));
  await cp.evaluate(() => REPLAY.exit());
  await cp.close();
  await setChart("chart-980", { compare: [], timezone: "UTC" });

  // Trade markers, the trade list and equity, truncated at the clock as replay advances (a bar per step)
  await setChart("chart-981", { symbol: "SYNA", timeframe: "5m", chart_type: "candles", indicators: ["sma:10"], styles: {}, compare: [],
                                timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const tp = await openR(981, "&count=3000&trades=1");
  await tp.evaluate(() => REPLAY.startAt(2000));
  await waitStatus(tp, /replay from/);
  const trState = (pg) => pg.evaluate(async () => {
    const s = REPLAY.state();
    const want = await api(`/v1/trades?symbol=SYNA&timeframe=5m&count=${s.cur - bars.start_index}&end=${s.cur}`);
    const eq = indSeries.find((x) => x.id === "equity");
    return { cur: s.cur, clock: s.clock, n: tradeData.trades.length, end: tradeData.end_index, last: tradeData.trades.length ? tradeData.trades.at(-1).time : null,
             same: JSON.stringify(tradeData.trades) === JSON.stringify(want.trades) && JSON.stringify(tradeData.equity) === JSON.stringify(want.equity),
             eqLast: eq ? U(eq.full.at(-1).time) : null, eqN: eq ? eq.full.length : 0, list: $("tradelist").children.length, reads: s.stats.trades_reads };
  });
  const t1 = await trState(tp);
  let tSteps = 0;
  for (; tSteps < 60; tSteps++) {
    await tp.click("#rpbar"); await tp.evaluate(() => REPLAY.idle());
    if ((await tp.evaluate(() => tradeData.trades.length)) > t1.n + 1 && tSteps >= 5) break;
  }
  const t2 = await trState(tp);
  check("F2 rest: trades in replay: markers, list and equity are /v1/trades with end = the forming bar, re-read at each close",
        t2.end === t2.cur && t2.same && t2.reads >= tSteps && (t2.last === null || t2.last < t2.clock) && t2.eqLast !== null && t2.eqLast < t2.clock,
        JSON.stringify({ t1, t2, tSteps }));
  check("F2 rest: trades in replay: new trades appear as the clock passes them (not only those before the start)",
        t2.n > t1.n && t2.list >= Math.min(500, t2.n) && t2.eqN >= t1.eqN, JSON.stringify({ t1, t2, tSteps }));
  await tp.evaluate(() => REPLAY.exit());
  await tp.close();

  // A timeframe change keeps the replay clock (SYNM: coarse bars built from its 1m bars, so one tape)
  await setChart("chart-982", { symbol: "SYNM", timeframe: "1m", chart_type: "candles", indicators: ["ema:20", "vdelta", "cvd"], styles: {},
                                compare: [], timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  reqs.length = 0;
  const tf = await openR(982, "&count=5000");
  await tf.evaluate(() => REPLAY.startAt(3000));
  await waitStatus(tf, /replay from/);
  for (let i = 0; i < 7; i++) await tf.click("#rpbar");
  for (let i = 0; i < 3; i++) await tf.click("#rptick");
  await tf.evaluate(() => REPLAY.idle());
  const before = await rs(tf);
  const sw = async (pg, to) => {
    await pg.evaluate((x) => setTimeframe(x), to);
    await waitStatus(pg, new RegExp(`replay continues on ${to}`));
    await pg.evaluate(() => REPLAY.idle());
    return pg.evaluate(async () => {
      const s = REPLAY.state(), at = await api(`/v1/replay/at?symbol=${st.symbol}&timeframe=${st.timeframe}&t=${s.clock}`);
      return { s, at, end: bars.end_index, tf: bars.timeframe, lastBar: bars.t.at(-1), slot: s.slot };
    });
  };
  const a5 = await sw(tf, "5m");
  check("F2 rest: timeframe 1m -> 5m keeps the replay: same clock, the forming bar is the 5m bar the clock is in, rebuilt from its trades",
        a5.s.on && a5.s.clock === before.clock && a5.tf === "5m" && a5.s.cur === a5.at.index && a5.end === a5.s.cur
        && a5.s.fb && a5.s.fb.i === a5.s.cur && a5.s.fb.n >= before.fb.n && a5.s.stats.tf_anomalies === 0 && a5.lastBar === a5.s.fb.t,
        JSON.stringify({ a5, before: { clock: before.clock, fb: before.fb } }));
  for (let i = 0; i < 3; i++) await tf.click("#rpbar");
  await tf.evaluate(() => REPLAY.idle());
  let ts = await rs(tf), tau = await tf.evaluate(() => REPLAY.audit());
  check("F2 rest: after the switch the rebuilt 5m bar and the next ones close equal to the service's (OHLCV, delta, CVD, EMA)",
        ts.stats.mismatches.length === 0 && ts.stats.delta_mismatches.length === 0 && ts.stats.cvd_mismatches.length === 0
        && ts.stats.prov_mismatches.length === 0 && ts.cur === a5.s.cur + 3 && tau.bars_equal && tau.ind_diffs === 0, JSON.stringify({ st: ts.stats, tau }));
  // while playing: 5m -> 1h, the replay keeps playing from the same clock
  await tf.selectOption("#rpspeed", "100");
  await tf.click("#rpplay"); await tf.waitForTimeout(800);
  const a1h = await sw(tf, "1h");
  await tf.waitForTimeout(1500);
  await tf.click("#rpplay"); await tf.evaluate(() => REPLAY.idle());
  ts = await rs(tf); tau = await tf.evaluate(() => REPLAY.audit());
  check("F2 rest: switching while playing (5m -> 1h) keeps playing from the clock; everything still equal to the service's",
        a1h.s.cur === a1h.at.index && a1h.tf === "1h" && ts.clock > a1h.s.clock && ts.stats.mismatches.length === 0
        && ts.stats.prov_mismatches.length === 0 && tau.bars_equal && tau.ind_diffs === 0 && ts.stats.tf_switches === 2, JSON.stringify({ a1h: a1h.s.clock, st: ts.stats, tau }));
  const a1m = await sw(tf, "1m");
  for (let i = 0; i < 2; i++) await tf.click("#rpbar");
  await tf.evaluate(() => REPLAY.idle());
  ts = await rs(tf);
  const late1m = reqs.filter((u) => u.searchParams.get("timeframe") === "1m" && u.pathname !== "/v1/replay/ticks"
                              && u.searchParams.has("end") && +u.searchParams.get("end") > ts.cur);
  check("F2 rest: and back to 1m: the 1m bar the clock is in, closes equal; no 1m request past the forming bar",
        a1m.s.cur === a1m.at.index && ts.stats.mismatches.length === 0 && ts.stats.tf_anomalies === 0 && late1m.length === 0,
        JSON.stringify({ a1m: a1m.s.cur, st: ts.stats, late: late1m.map(String).slice(0, 2) }));
  await tf.evaluate(() => REPLAY.exit());
  await tf.close();

  // Sessioned symbol: SYNU 5m -> 1h -> 1d keeps the clock; the rebuilt bars close equal
  await setChart("chart-983", { symbol: "SYNU", timeframe: "5m", chart_type: "candles", indicators: ["vwap", "vdelta", "cvd"], styles: {},
                                compare: [], timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const su = await openR(983, "&count=5000");
  await su.evaluate(() => REPLAY.startAt(4000));
  await waitStatus(su, /replay from/);
  for (let i = 0; i < 3; i++) await su.click("#rpbar");
  await su.click("#rptick"); await su.evaluate(() => REPLAY.idle());
  const u1 = await sw(su, "1h");
  for (let i = 0; i < 2; i++) await su.click("#rpbar");
  await su.evaluate(() => REPLAY.idle());
  const u2 = await sw(su, "1d");
  await su.click("#rpbar"); await su.evaluate(() => REPLAY.idle());
  const us = await rs(su), uau = await su.evaluate(() => REPLAY.audit());
  check("F2 rest: SYNU 5m -> 1h -> 1d: each switch at the clock's bar, rebuilt bars close equal (OHLCV, delta, CVD, VWAP)",
        u1.s.cur === u1.at.index && u2.s.cur === u2.at.index && us.stats.mismatches.length === 0 && us.stats.delta_mismatches.length === 0
        && us.stats.cvd_mismatches.length === 0 && us.stats.prov_mismatches.length === 0 && us.stats.tf_anomalies === 0 && uau.bars_equal && uau.ind_diffs === 0,
        JSON.stringify({ u1: u1.s.cur, u2: u2.s.cur, st: us.stats, uau }));
  await su.evaluate(() => REPLAY.exit());
  await su.close();
  // a symbol change still ends replay
  await setChart("chart-984", { symbol: "SYNA", timeframe: "1m", chart_type: "candles", indicators: [], styles: {}, compare: [],
                                timezone: "UTC", sync: { link: null, crosshair: true, time: false } });
  const sy = await openR(984, "&count=2000");
  await sy.evaluate(() => REPLAY.startAt(1500));
  await waitStatus(sy, /replay from/);
  await sy.evaluate(() => { st.symbol = "SYNB"; return load(); });
  const syo = await sy.evaluate(() => ({ on: REPLAY.on(), sym: bars.symbol, end: bars.end_index, n: bars.t.length }));
  check("F2 rest: a symbol change still ends replay (the whole new chart)", !syo.on && syo.sym === "SYNB" && syo.n === 2000, JSON.stringify(syo));
  await sy.close();
}

// E3: several charts in one window (grid.js). The grid is the window chart's workspace state; each cell is a whole
// chart page in a same-origin frame with its own chart (chart-1011..1013 here), so its symbol, timeframe,
// indicators, zone, drawings and sync come from its own state. Checked: the toolbar's grid menu makes a 2x2 window
// from the chart's cells; each cell shows its own chart and follows changes made elsewhere; link group A carries the
// crosshair (in UTC, between a New York and a Tokyo cell) and the time range between cells, not to an unlinked
// one; keyboard focus moves between cells (Alt+N, F6, Shift+F6) and the focused cell says so in text; an agent's
// arrangement change re-lays the window without reloading the cells kept; a saved layout restores the grid and its
// cells; one chart again from the grid menu; axe on the grid window and on a cell (tools closed and open).
{
  const fs = await import("node:fs");
  const H = "chart-1010", C = ["chart-1011", "chart-1012", "chart-1013"];
  const base = { chart_type: "candles", styles: {}, compare: [], sessions: { breaks: true, shading: true } };
  await setChart(H, { ...base, symbol: "SYNA", timeframe: "5m", indicators: ["ema:20"], timezone: "America/New_York",
                      sync: { link: "A", crosshair: true, time: true }, grid: { arrangement: "single", cells: C } });
  await setChart(C[0], { ...base, symbol: "SYNB", timeframe: "5m", indicators: ["rsi:14"], timezone: "Asia/Tokyo",
                         sync: { link: "A", crosshair: true, time: true }, grid: { arrangement: "single", cells: [] } });
  await setChart(C[1], { ...base, symbol: "SYNC", timeframe: "15m", indicators: [], timezone: "UTC",
                         sync: { link: null, crosshair: true, time: false }, grid: { arrangement: "single", cells: [] } });
  await setChart(C[2], { ...base, symbol: "SYNM", timeframe: "1h", indicators: ["macd:12:26:9"], timezone: "UTC",
                         sync: { link: null, crosshair: true, time: false }, grid: { arrangement: "single", cells: [] } });
  const w = await ctx.newPage();
  w.on("pageerror", (e) => errors.push(String(e)));
  w.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await w.goto(`${BASE}/?chart=1010`);
  await w.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const opts = await w.evaluate(() => [...document.getElementById("gridsel").options].map((o) => o.value));
  check("E3: one chart: the toolbar's grid menu lists the arrangements", !(await w.evaluate(() => GRID.active))
        && JSON.stringify(opts) === JSON.stringify(["single", "1x2", "2x1", "1x3", "3x1", "1+2", "2x2"]), JSON.stringify(opts));
  await w.selectOption("#gridsel", "2x2");                         // the page path: the chart's state, then a reload
  await w.waitForFunction(() => window.GRID && GRID.active && GRID.frames().length === 4, null, { timeout: 30000 });
  const cellOf = (id) => w.frames().find((f) => f.url().includes(`cell=${id}`));
  const ready = async (id) => { for (let i = 0; i < 150; i++) { const f = cellOf(id);
    if (f && await f.evaluate(() => !!bars && bars.symbol === st.symbol && bars.timeframe === st.timeframe).catch(() => false)) return f;
    await w.waitForTimeout(200); } throw new Error("cell not ready: " + id); };
  const F = [await ready(H), ...await Promise.all(C.map(ready))];
  const hs = (await api(`/v1/workspace/charts/${H}`)).state;
  check("E3: the grid menu stores 2x2 on the window's chart, keeping its cells", hs.grid.arrangement === "2x2"
        && JSON.stringify(hs.grid.cells) === JSON.stringify(C), JSON.stringify(hs.grid));
  const shown = await Promise.all(F.map((f) => f.evaluate(() => ({ cid, sym: st.symbol, tf: st.timeframe, inds: [...st.inds],
    tz: tzName, link: st.sync.link, chart: !!chart.panes().length, hidden: document.body.classList.contains("cell") }))));
  check("E3: four cells, each a whole chart with its own state from the service",
        JSON.stringify(shown.map((s) => [s.cid, s.sym, s.tf, s.inds.join(","), s.tz, s.link])) === JSON.stringify([
          [H, "SYNA", "5m", "ema:20", "America/New_York", "A"], [C[0], "SYNB", "5m", "rsi:14", "Asia/Tokyo", "A"],
          [C[1], "SYNC", "15m", "", "UTC", null], [C[2], "SYNM", "1h", "macd:12:26:9", "UTC", null]])
        && shown.every((s) => s.chart && s.hidden), JSON.stringify(shown));
  const host = await w.evaluate(() => ({ bar: getComputedStyle(document.getElementById("bar")).display,
    chart: getComputedStyle(document.getElementById("chart")).display, cells: getComputedStyle(document.getElementById("gridcells")).display }));
  check("E3: the window's own chart is hidden; it lays out the cells", host.bar === "none" && host.chart === "none" && host.cells === "grid",
        JSON.stringify(host));
  // a change made elsewhere (an agent) to one cell's chart: that cell follows, its title says so
  await setChart(C[1], { timeframe: "1h" });
  await F[2].waitForFunction(() => st.timeframe === "1h" && bars && bars.timeframe === "1h", null, { timeout: 30000 });
  await w.waitForTimeout(500);
  const t3 = await w.evaluate(() => document.querySelectorAll("#gridcells .cell")[2].querySelector(".celllabel").textContent);
  check("E3: an agent's change to a cell's chart is followed there, and its title says so", t3 === "SYNC 1h · chart-1012", t3);
  // drawings are per symbol as everywhere: one made elsewhere on SYNC shows in that cell
  const dr = await api("/v1/workspace/drawings", { symbol: "SYNC", kind: "hline", points: [{ t: 1795000000, p: 50 }] });
  await F[2].waitForFunction(() => document.getElementById("drawcount").textContent === "1", null, { timeout: 30000 }).catch(() => {});
  check("E3: a cell shows its symbol's drawings (made elsewhere, through its feed)",
        await F[2].evaluate(() => document.getElementById("drawcount").textContent) === "1");
  await api(`/v1/workspace/drawings/${dr.id}`, { expected_revision: dr.revision, delete: true });
  // E1 between cells: link A (SYNA New York, SYNB Tokyo, both 5m): the crosshair crosses as the same UTC bar;
  // the unlinked SYNC cell gets none
  for (const f of F.slice(0, 2)) await f.evaluate(() => chart.timeScale().setVisibleLogicalRange({ from: bars.t.length - 200, to: bars.t.length }));
  const cb = await w.frameLocator(`iframe[data-chart="${H}"]`).locator("#chart").boundingBox();
  const px = { x: cb.x + cb.width * 0.5, y: cb.y + cb.height * 0.3 };
  await w.mouse.move(px.x - 20, px.y); await w.mouse.move(px.x, px.y); await w.waitForTimeout(500);
  const sent = await F[0].evaluate((x) => U(chart.timeScale().coordinateToTime(x)), px.x - cb.x);
  const got = await Promise.all(F.slice(1, 3).map((f) => f.evaluate(() => xhShown)));
  check("E3/E1: the crosshair crosses to the linked cell as the same UTC bar (New York to Tokyo)", sent && got[0] === sent, `${sent} vs ${got[0]}`);
  check("E3/E1: the unlinked cell gets no crosshair", got[1] === null, got[1]);
  // time sync in the group: scrolling cell 1 moves cell 2 to the same range, not cell 3
  const rng = (f) => f.evaluate(() => { const v = chart.timeScale().getVisibleLogicalRange(); return [timeAt(v.from), timeAt(v.to)]; });
  const r3 = await rng(F[2]);
  for (let i = 0; i < 4; i++) { await w.mouse.wheel(0, -240); await w.waitForTimeout(120); }
  await w.waitForTimeout(800);
  const [ra, rb, rc] = [await rng(F[0]), await rng(F[1]), await rng(F[2])];
  check("E3/E1: time sync: the linked cell follows the scrolled one, the unlinked cell stays",
        Math.abs(ra[0] - rb[0]) < 600 && Math.abs(ra[1] - rb[1]) < 600 && Math.abs(rc[0] - r3[0]) < 1 && Math.abs(rc[1] - r3[1]) < 1,
        JSON.stringify([ra, rb, r3, rc]));
  await w.mouse.move(cb.x + 5, cb.y - 60); await w.waitForTimeout(300);
  // keyboard: Alt+3, F6, F6 (wraps), Shift+F6, from inside the cells
  const where = () => w.evaluate(() => { const i = GRID.focused(), fr = GRID.frames()[i];
    const sec = document.querySelectorAll("#gridcells .cell")[i];
    return { i, status: document.getElementById("gridstatus").textContent, mark: sec.querySelector(".cellmark").textContent,
             title: fr.title, active: document.activeElement === fr && fr.contentDocument.activeElement.id,
             marks: [...document.querySelectorAll("#gridcells .cellmark")].filter((m) => m.textContent).length }; });
  await w.keyboard.press("Alt+3"); await w.waitForTimeout(200);
  const k3 = await where();
  check("E3: Alt+3 focuses chart 3; said in text (status, cell title), not colour alone",
        k3.i === 2 && k3.active === "chart" && /^Chart 3 of 4: SYNC 1h \(chart-1012\) focused$/.test(k3.status)
        && k3.mark === " · focused" && k3.marks === 1 && /^Chart 3 of 4/.test(k3.title), JSON.stringify(k3));
  await w.keyboard.press("ArrowLeft"); await w.waitForTimeout(300);
  check("E3: the focused cell's chart takes its keys (arrow: its bar readout)",
        /SYNC|bar|O /.test(await F[2].evaluate(() => document.getElementById("announce").textContent + document.getElementById("legend").textContent)));
  await w.keyboard.press("Escape");
  await w.keyboard.press("F6"); await w.waitForTimeout(150); const k4 = await where();
  await w.keyboard.press("F6"); await w.waitForTimeout(150); const k1 = await where();
  await w.keyboard.press("Shift+F6"); await w.waitForTimeout(150); const kb = await where();
  check("E3: F6 next chart (wrapping), Shift+F6 previous", k4.i === 3 && k1.i === 0 && kb.i === 3 && k4.active === "chart"
        && k1.active === "chart", JSON.stringify([k4.i, k1.i, kb.i, k4.active]));
  // an agent changes the arrangement (MCP set_chart_grid and `clipper chart set --grid` post this same change)
  await F[1].evaluate(() => { window.__kept = 1; });
  await setChart(H, { grid: { arrangement: "1+2" } });
  await w.waitForFunction(() => GRID.frames().length === 3 && document.getElementById("gridarr").value === "1+2", null, { timeout: 30000 });
  const lay = await w.evaluate(() => ({ cls: document.getElementById("gridcells").className,
    a: [...document.querySelectorAll("#gridcells .cell")].map((s) => s.style.gridArea) }));
  check("E3: an agent's arrangement change re-lays the window (1 large + 2), cells kept without reloading",
        lay.cls === "grid-1p2" && JSON.stringify(lay.a) === '["c1","c2","c3"]' && await F[1].evaluate(() => window.__kept) === 1,
        JSON.stringify(lay));
  // E2 layouts: save this window with its grid, change things, apply: the grid and its cells come back
  await setChart(H, { grid: { arrangement: "2x2" } });
  await w.waitForFunction(() => GRID.frames().length === 4, null, { timeout: 30000 });
  for (const l of (await api("/v1/workspace/layouts")).layouts) if (l.name === "E3 grid")
    await api("/v1/workspace/layouts", { name: l.name, action: "delete", expected_revision: l.revision });
  const sv = await api("/v1/workspace/layouts", { name: "E3 grid", action: "save", windows: [H] });
  check("E3/E2: a saved layout holds the window's grid and its cells' states",
        sv.windows && sv.windows[0].state.grid.arrangement === "2x2" && sv.windows[0].cells.map((x) => x.chart_id).join() === C.join()
        && sv.windows[0].cells[0].state.timezone === "Asia/Tokyo", JSON.stringify(sv).slice(0, 300));
  await setChart(C[0], { symbol: "SYNA" });
  await setChart(H, { grid: { arrangement: "1x2" } });
  await w.waitForFunction(() => GRID.frames().length === 2, null, { timeout: 30000 });
  const ap = await api("/v1/workspace/layouts", { name: "E3 grid", action: "apply" });
  await w.waitForFunction(() => GRID.frames().length === 4 && document.getElementById("gridarr").value === "2x2", null, { timeout: 30000 });
  const c1 = await ready(C[0]);
  await c1.waitForFunction(() => st.symbol === "SYNB", null, { timeout: 30000 }).catch(() => {});
  check("E3/E2: applying it restores the grid and the cells' charts", ap.charts && await c1.evaluate(() => st.symbol) === "SYNB"
        && (await api(`/v1/workspace/charts/${H}`)).state.grid.arrangement === "2x2", JSON.stringify(ap.charts));
  await api("/v1/workspace/layouts", { name: "E3 grid", action: "delete", expected_revision: sv.revision });
  if (process.env.AXE) {
    const src = fs.readFileSync(process.env.AXE, "utf8");
    const run = (f) => f.evaluate(async () => {
      const r = await axe.run(document, { iframes: false, runOnly: { type: "tag",
        values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"] } });
      return r.violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, t: v.nodes.slice(0, 3).map((x) => x.target.join(" ")) }));
    });
    await w.evaluate(src);
    const runs = [["grid window", await run(w.mainFrame())]];
    const fc = await ready(C[1]);
    await fc.evaluate(src);
    runs.push(["cell", await run(fc)]);
    await fc.click("#celltools"); runs.push(["cell, tools open", await run(fc)]);
    const tools = await fc.evaluate(() => [document.getElementById("celltools").getAttribute("aria-expanded"),
      getComputedStyle(document.getElementById("drawtools")).display]);
    await fc.click("#celltools");
    console.log("  E3 axe: " + runs.map(([l, v]) => `${l} [${v.map((x) => `${x.impact}:${x.id}(${x.n})`).join(" ") || "none"}]`).join("; "));
    const bad = runs.flatMap(([l, v]) => v.filter((x) => x.impact === "serious" || x.impact === "critical").map((x) => `${l}: ${x.id} ${x.t.join(", ")}`));
    check("E3: axe on the grid window and a cell (tools closed and open): no serious or critical violation; Tools shows the rest",
          !bad.length && tools[0] === "true" && tools[1] !== "none", bad.join(" | ") + JSON.stringify(tools));
  } else console.log("SKIP E3: axe audit (set AXE)");
  // one chart again, from the grid's own menu: the window is a plain chart page
  await w.selectOption("#gridarr", "single");
  await w.waitForFunction(() => window.GRID && !GRID.active && /bars in/.test(document.getElementById("status").textContent), null, { timeout: 30000 });
  const back = await w.evaluate(() => ({ frames: document.querySelectorAll("iframe").length, sym: st.symbol, sel: document.getElementById("gridsel").value }));
  const hb = (await api(`/v1/workspace/charts/${H}`)).state.grid;
  check("E3: one chart again: a plain page on the window's chart; the cells stay in its state for later",
        back.frames === 0 && back.sym === "SYNA" && back.sel === "single" && hb.arrangement === "single" && hb.cells.join() === C.join(),
        JSON.stringify([back, hb]));
  await setChart(H, { sync: { link: null, crosshair: true, time: false } });
  await setChart(C[0], { sync: { link: null, crosshair: true, time: false } });
  await w.close();
}

for (const d of await drawings()) await api(`/v1/workspace/drawings/${d.id}`, { expected_revision: d.revision, delete: true });
check("cleanup", (await drawings()).length === 0);
// one 400 is expected: the deliberate out-of-range indicator parameter (the browser logs the refused request)
const n400 = errors.filter((e) => /status of 400/.test(e)).length;
// Chromium's "Failed to load resource" console line has no URL, so 404s are judged by the responses the pages
// fetched instead (the browser's own favicon request is not reported as one, and the page has no favicon).
const bad404 = notFound.filter((u) => u !== "/favicon.ico");
check("no 404 on any page request", bad404.length === 0, bad404.join(" "));
const real = errors.filter((e) => !/favicon/.test(e) && !/status of 400/.test(e) && !/status of 404/.test(e)
                                  && !(n451 && /status of 451/.test(e)));
check("exactly the one expected 400", n400 === 1, n400);
check("no page errors", real.length === 0, real.join(" | ").slice(0, 400));
await browser.close();
console.log(`${results.filter(Boolean).length}/${results.length} passed`);
process.exit(results.every(Boolean) ? 0 : 1);
