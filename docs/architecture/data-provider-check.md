# Data provider check (D5, for D37)

Checked 2026-12-22 against the providers' own pages where they could be read; third-party summaries only where
noted. Prices and terms change: recheck before paying or signing anything. This is a reading of published terms,
not legal advice.

**Decided (D38, 2026-12-22):** the maintainer chose NautilusTrader throughout and tick-level trades and quotes as
the standard, with **Databento first** (it has a Nautilus adapter). The recommendation below put Alpaca first on
cost; under D38, Alpaca is an import-only source because Nautilus has no Alpaca adapter.

## What Clipper needs from a source

1. **US equities bars** (1m and daily) with history, for charts and backtests (D5, ADR-012).
2. **Trades with quotes**, for real volume delta (D37). Lee–Ready needs each trade and the bid/ask before it
   (`spikes/00b/src/clipper_spike/tape.py`); trades alone allow only the weaker tick rule.
3. **Local storage** in Clipper's catalog (Parquet), at least for the user's own use.
4. **Automated access** through an official API (D5 excludes scraping and unofficial endpoints, so yfinance and
   TradingView's data are out).
5. **Each user brings their own key and licence**: nothing ships with credentials or licensed data (D5).
6. Live data later, for Alpha-P paper sessions.

## Summary

| Provider | Cost | Bars (1m) | Trades | Quotes (for Lee–Ready) | Live | Local storage | Use terms | Fit |
|---|---|---|---|---|---|---|---|---|
| **Alpaca** Basic | Free (account needed; paper accounts get Basic) | Since 2016 | Yes (historical API) | Yes (historical API) | IEX only, 30 symbols | Not addressed for personal storage; copying "to any other computer ... for publication or distribution" needs consent | Personal, non-commercial; an app that makes data available to others needs 30 days' notice to Alpaca | **Best free start.** Open question: whether Basic may read consolidated (SIP) history older than 15 minutes, or IEX only (the docs contradict each other; test with a key). |
| Alpaca Algo Trader Plus | $99/month | Since 2016 | Yes | Yes | All US exchanges, unlimited symbols | as above | as above | Upgrade path for live consolidated data. |
| **Databento** | $125 free credit (historical only, 6 months); then usage-based from $0.40/GB; live from $199/month (Standard) | Since 2018 (`ohlcv-1m`) | Yes (`trades`) | Yes (`mbp-1`, `tbbo`: trades with the BBO, the exact Lee–Ready input) | Paid plans | Not stated for indefinite storage; batch downloads re-downloadable for 30 days | Internal business use; redistribution depends on the dataset (most "after 24 hours"); attribution required | **Best data quality per dollar for trades and quotes.** The credit covers real-data development of volume delta on a handful of symbols. Nautilus has a Databento adapter (D5 lead candidate). |
| Massive (was Polygon.io) Basic | Free | EOD only, 2 years | No | No | No | Allowed while licensed; delete within 30 days after the licence ends | Personal, non-business; "does not permit you to ... develop or provide a service or application to other users" | Not enough for D37. |
| Massive Developer / Advanced | $79 (third-party price) / $199 per month | 15-min delayed, 10 years / real-time, all history | Developer and up | Advanced only | Advanced | as above | as above; the clause on developing applications for others is a risk for using a personal plan to build Clipper | Workable but costly for quotes; check the development clause first. |
| Interactive Brokers | Reported ~$10/month bundle (third-party; IBKR's pricing page refused automated reading) | Yes; pacing 60 requests / 10 minutes | Tick-by-tick not confirmed in the pages read | not confirmed | Yes, with subscriptions | not read | not read | Good for **live paper** later (Nautilus adapter; account exists). Weak for bulk history because of pacing. |
| Tiingo free | Free | IEX intraday since 2017 | (real-time ticks, plan unclear) | top of book | unclear | **Forbidden on free plans**: "you may not write, save, archive ... in any persistent or durable storage" | Personal internal use; no benchmarking | **Excluded** (no local storage). |
| yfinance, TradingView data | — | — | — | — | — | — | Unofficial / against terms | **Excluded by D5.** |

## Recommendation

1. **Start with Alpaca Basic (free)** as the first real source. It gives bars, trades and quotes through an
   official API at no cost. It needs an Alpaca account (a paper account is enough) and keys that stay on this
   machine. First task: check with a real key whether consolidated (SIP) history is readable on Basic.
   - If only IEX: real Lee–Ready delta works, but on IEX's share of volume only (a few percent of the market).
     The chart must say "IEX only", not present it as market-wide delta.
2. **Use Databento's $125 credit** for consolidated trades and quotes (`tbbo`) on a few symbols, to build and
   check real volume delta against a full tape before paying anything. Live Databento ($199/month) waits for the
   D5 budget decision.
3. **Interactive Brokers for live paper sessions later** (Alpha-P), through the Nautilus adapter, not as the
   history source.
4. **Exclude** Tiingo's free plan, yfinance and TradingView data. **Hold** Massive until its "develop an
   application for other users" clause is checked against how Clipper is built and shared.

## Free sources (checked 2026-12-22, second pass)

- **Alpaca free plan** (above): the free US-equity option with an official API and history (bars since 2016,
  trades and quotes). Needs a free account (paper is enough); import only, as Nautilus has no Alpaca adapter.
- **IEX historical data (HIST):** IEX's own tick files would be free real US trades and quotes, but its page says
  "Historical PCAP data is not currently available for direct download" (contact Market Operations). Not usable now.
- **Binance public data** (`data.binance.vision`): free bulk trades, aggregated trades and klines (1s to 1mo), no
  account or key; Nautilus has a Binance adapter (live too). Licence CC BY-NC-SA 4.0 with Binance's terms:
  personal trading on your own account only, no commercial products, attribution to Binance Vision. **Crypto, not
  US equities:** outside ADR-012's alpha scope, but the only free, no-account, adapter-backed source of real ticks.
  Possible use: development and testing of tick handling and volume delta while equity data waits on an account.
- **Nautilus data integrations** (2026-12-22): Databento, Tardis, CoinAPI, FinFeed, Aperiodic; venues include
  Interactive Brokers, Binance, Coinbase, Kraken and others. No Polygon/Massive or Alpaca adapter.

## Terms that shape the design

- **Personal-use licences everywhere at the free and low tiers.** Clipper must keep each user's data as that
  user's: no shared caches, no data in bug reports or exports unless the licence allows it (D25's export filter
  already says this; the provider adapter must record which licence each dataset came under).
- **Deletion on licence end** (Massive: within 30 days; Databento: no further use of third-party data). The
  catalog needs to know each dataset's provider and licence so it can be purged.
- **Building Clipper itself with a personal licence** is a grey area for Alpaca (notice before making an app
  available to others) and Massive (no developing applications for others). Development against a user's own key
  on the user's own machine, with nothing redistributed, is the safest pattern; confirm with each provider before
  a public release that has a built-in connector.

## Not verified (read it yourself before deciding)

- Alpaca: whether Basic can read SIP history older than 15 minutes; whether an unfunded account can get keys; the
  exchange agreements behind the Basic plan. Alpaca's terms are dated by file metadata only (2021).
- Databento: indefinite local storage rights; exchange-level terms for each dataset.
- Massive: Starter and Developer prices and flat-file access (the pricing page renders in the browser only).
- IBKR: prices, minimum equity, data terms (pricing page refused automated reading); tick-by-tick history.

## Sources (read 2026-12-22)

- Alpaca: [About Market Data API](https://docs.alpaca.markets/docs/about-market-data-api) (updated 2026-11-24),
  [Historical stock data](https://docs.alpaca.markets/docs/historical-stock-data-1),
  [Stock trades](https://docs.alpaca.markets/reference/stocktrades-1),
  [Stock quotes](https://docs.alpaca.markets/reference/stockquotes-1),
  [Terms and Conditions (PDF)](https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf).
- Databento: [Pricing](https://databento.com/pricing), [Stocks](https://databento.com/stocks),
  [Terms](https://databento.com/legal), [User agreement: platform access](https://databento.com/legal/user-agreement/platform-access),
  [fees](https://databento.com/legal/user-agreement/fees), [Usage pricing FAQ](https://databento.com/docs/faqs/usage-pricing-and-data-credits).
- Massive: [Pricing](https://massive.com/pricing), [Trades](https://massive.com/docs/rest/stocks/trades-quotes/trades),
  [Quotes](https://massive.com/docs/rest/stocks/trades-quotes/quotes),
  [Custom bars](https://massive.com/docs/rest/stocks/aggregates/custom-bars),
  [Individuals terms](https://massive.com/legal/individuals-terms-of-service) (2026-11-24),
  [Market data terms](https://massive.com/legal/market-data-terms-of-service) (2026-11-03).
- Interactive Brokers: [TWS API historical data limitations](https://interactivebrokers.github.io/tws-api/historical_limitations.html)
  (deprecated page); bundle price from third-party summaries such as
  [this one](https://dev.to/xqliu/interactive-brokers-market-data-subscription-which-one-do-i-actually-need-in-2026-164g).
- Tiingo: [Pricing](https://www.tiingo.com/about/pricing), [Terms of service](https://www.tiingo.com/tos) (updated 2026-12-03).
