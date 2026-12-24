# Vendored: TradingView Lightweight Charts 5.4.0 (ADR-009, D41)

- Source: `https://registry.npmjs.org/lightweight-charts/-/lightweight-charts-5.4.0.tgz`, verified against npm's
  `dist.integrity` `sha512-DElrN5H4pUYve0///f+BlhfIZpR9jrBuFp/ti+sawcJZld/0Jy3ydlBg2iDExfYUKP7qyeAkrQtlDuhlMd8LKw==`
  (2026-12-23; replaces 5.3.0, verified 2026-12-13). Its type definitions differ from 5.3.0 only by adding
  pane `setVisible()`/`visible()`. File: `dist/lightweight-charts.standalone.production.js` (includes `fancy-canvas` 2.1.0), unmodified.
- Licence: Apache-2.0 (`LICENSE-lightweight-charts`). The chart's attribution logo is turned off
  (`layout.attributionLogo: false`) because it injects an inline `<style>` and an external `target=_blank` link that
  the shell's CSP and new-window policy refuse; the UI shows a plain-text attribution line instead.
- The official plugins (`session-highlighting`, `user-price-lines`, `accessibility`) are not on npm; they come from
  the repository tag when the chart needs them.
