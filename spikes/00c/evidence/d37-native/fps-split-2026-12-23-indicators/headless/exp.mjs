// In-page experiments on the five-indicator chart, headless Chromium: each variant is a JS snippet run after load
// (fresh page per variant), then a scripted pan/zoom over 10,000 bars. Variants interleaved over rounds.
//   node exp.mjs <base url> <chart id> <seconds> <rounds> <variants.json>
// variants.json: [{"name": "...", "inds": "...", "js": "..."}]
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT);
const [BASE, ID, SECS, ROUNDS, VF] = process.argv.slice(2);
const variants = JSON.parse(readFileSync(VF, "utf8"));
const browser = await chromium.launch({ executablePath: process.env.CHROME, args: (process.env.ARGS || "").split(" ").filter(Boolean) });
const ctx = await browser.newContext({ viewport: { width: 1400, height: 860 } });
const p = await ctx.newPage();
p.on("pageerror", (e) => console.log("pageerror", String(e)));
const res = Object.fromEntries(variants.map((v) => [v.name, []]));
const load = () => readFileSync("/proc/loadavg", "utf8").split(" ")[0];
for (let r = 0; r < +ROUNDS; r++) for (const v of variants) {
  await p.goto(`${BASE}/?chart=${ID}&symbol=SYNM&timeframe=1m&count=10000&inds=${encodeURIComponent(v.inds ?? "ema:20,vwap,rmi:14:5,vdelta,cvd")}`);
  await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 60000 });
  await p.waitForTimeout(1200);
  if (v.js) await p.evaluate(v.js);
  await p.waitForTimeout(300);
  const l = load();
  const b = await p.evaluate((s) => panZoomBenchmark(s, 10000), +SECS);
  res[v.name].push([b.median_fps, b.p5_fps]);
  console.log(`r${r} ${v.name.padEnd(22)} median ${b.median_fps.toFixed(1)} p5 ${b.p5_fps.toFixed(1)} p99ms ${b.p99_frame_ms.toFixed(0)} load ${l}`);
}
const med = (a) => { const s = [...a].sort((x, y) => x - y); return s[Math.floor((s.length - 1) / 2)]; };
console.log("summary (median of rounds): name median p5");
for (const v of variants) console.log(`  ${v.name.padEnd(22)} ${med(res[v.name].map((x) => x[0])).toFixed(1).padStart(6)} ${med(res[v.name].map((x) => x[1])).toFixed(1).padStart(6)}`);
await browser.close();
