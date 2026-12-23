// CPU profile of a scripted pan/zoom (10,000 bars) per indicator set, headless Chromium.
//   node prof.mjs <base url> <chart id> <seconds> <name=inds> ...
// Prints per setup: bench fps, busy share of samples, and the top self-time functions (minified names + position).
import { createRequire } from "node:module";
import { writeFileSync } from "node:fs";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT);
const [BASE, ID, SECS, ...SETUPS] = process.argv.slice(2);
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const ctx = await browser.newContext({ viewport: { width: 1400, height: 860 } });
const p = await ctx.newPage();
const cdp = await ctx.newCDPSession(p);
await cdp.send("Profiler.enable");
await cdp.send("Profiler.setSamplingInterval", { interval: 200 });
for (const kv of SETUPS) {
  const [name, inds] = kv.split("=");
  await p.goto(`${BASE}/?chart=${ID}&symbol=SYNM&timeframe=1m&count=10000&inds=${encodeURIComponent(inds || "")}`);
  await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 60000 });
  await p.waitForTimeout(1500);
  await cdp.send("Profiler.start");
  const r = await p.evaluate((s) => panZoomBenchmark(s, 10000), +SECS);
  const { profile } = await cdp.send("Profiler.stop");
  writeFileSync(`${process.env.OUT || "."}/${name}.cpuprofile`, JSON.stringify(profile));
  const byId = new Map(profile.nodes.map((n) => [n.id, n]));
  const self = new Map();
  let total = 0, idle = 0;
  const dt = profile.timeDeltas;
  profile.samples.forEach((id, i) => {
    const n = byId.get(id), d = dt[i] || 0; total += d;
    const cf = n.callFrame, key = `${cf.functionName || "(anon)"} ${cf.url.split("/").pop()}:${cf.lineNumber}:${cf.columnNumber}`;
    if (cf.functionName === "(idle)" || cf.functionName === "(program)") idle += d;
    self.set(key, (self.get(key) || 0) + d);
  });
  const top = [...self.entries()].sort((a, b) => b[1] - a[1]).slice(0, 25);
  console.log(`== ${name} (${inds}) median ${r.median_fps.toFixed(1)} p5 ${r.p5_fps.toFixed(1)} frames ${r.frames} busy ${(100 * (1 - idle / total)).toFixed(1)}% ` +
              `busy ms/frame ${((total - idle) / 1000 / r.frames).toFixed(2)}`);
  for (const [k, v] of top) console.log(`  ${(v / 1000).toFixed(0).padStart(6)} ms  ${(100 * v / total).toFixed(1).padStart(5)}%  ${k}`);
}
await browser.close();
