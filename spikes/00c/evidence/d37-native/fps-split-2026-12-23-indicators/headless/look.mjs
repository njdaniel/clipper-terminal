// Zoomed out (10,000 bars), five indicators: the chart as drawn (lines 1 px) and with the chosen widths (1.5 px).
//   node look.mjs <base url> <out dir>
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT);
const browser = await chromium.launch({ executablePath: process.env.CHROME });
const p = await (await browser.newContext({ viewport: { width: 1400, height: 860 } })).newPage();
await p.goto(`${process.argv[2]}/?chart=1003&symbol=SYNM&timeframe=1m&count=10000&inds=${encodeURIComponent("ema:20,vwap,rmi:14:5,vdelta,cvd")}`);
await p.waitForFunction(() => /bars in/.test(document.getElementById("status").textContent), null, { timeout: 60000 });
await p.evaluate(async () => {
  chart.timeScale().setVisibleLogicalRange({ from: 0, to: bars.t.length - 1 });
  for (const pn of chart.panes()) pn.priceScale("right").applyOptions({ autoScale: false });
  await frame(); await frame(); });
const box = await p.locator("#chart").boundingBox(); const clip = { x: box.x, y: box.y, width: box.width - 70, height: box.height - 30 };
await p.mouse.move(0, 0);
await p.screenshot({ path: process.argv[3] + "/hair.png", clip });
const k = await p.evaluate(async () => { for (const x of indSeries) if (!x.histogram) x.series.applyOptions({ lineWidth: x.width }); await frame(); await frame();
  return [thinLevel, indSeries.map((x) => [x.id, x.width])]; });
await p.screenshot({ path: process.argv[3] + "/chosen.png", clip });
console.log(JSON.stringify(k));
await browser.close();
