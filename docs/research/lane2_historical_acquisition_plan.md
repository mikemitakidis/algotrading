# Lane 2: historical data acquisition plan (B01, B02, A17, E05)

**Date:** 29 December 2026. **Status:** built and tested on fixtures. **Nothing downloaded. Nothing bought. No download is authorised.**
**Recommendation:** approve a small **pilot** first. The full download and any paid provider are decided by its result, with a rule written down now.

## Why a pilot first
The evidence about companies that disappeared is mixed, and leaving them out makes a strategy look better than it was:
- Alpaca's documentation does not say whether they are covered ([FAQ](https://docs.alpaca.markets/us/docs/market-data-faq)).
- Users report both: bars for Whole Foods up to its last day in 2017 ([thread](https://forum.alpaca.markets/t/is-there-a-way-to-get-a-list-of-supported-symbols-by-the-historical-api-also-how-are-mergers-handled-in-the-historical-data/8082)), and nothing for symbols
  marked inactive ([thread](https://forum.alpaca.markets/t/get-historical-data-for-inactive-stocks/10097)).
- A reused ticker can return **two companies as one history**, as happened with `Q` ([thread](https://forum.alpaca.markets/t/fixing-data-historical-bars-of-symbol-q-are-comprised-of-two-different-stocks/18184)).

## What would be requested
| Setting | Value | Reason |
|---|---|---|
| Source | Alpaca free plan, `/v2/stocks/bars` | history since 2016; the newest 15 minutes are excluded ([plans](https://docs.alpaca.markets/docs/about-market-data-api.md)) |
| Feed | `sip`, set explicitly | the full US tape. A free account may otherwise default to one exchange, IEX |
| Prices | `raw` | adjustments come later from dated splits and dividends, so no future knowledge enters a past price |
| Company | `asof` = the last day wanted, never later than the company's own last day | the ticker then means the company it meant on that day |
| Days | New York days, sent as exact UTC instants: midnight to 23:59:59 New York time | a bare date leaves the last session open to interpretation; correct in winter, summer and on both clock changes |
| List | every company with an independent source for its dates, and with companies that have ended | a download with a list of survivors is refused |
| Timeframes | `1Day`, `15Min` | 1h and 4h bars are built from 15-minute bars, as the scanner does |
| Limit | 150 calls a minute | the plan allows 200 |

## Volume, time and disk
Calculated by `alpaca_history.py plan`. The upper figures count extended hours; weekdays stand for sessions. 30 bytes a bar is an assumption that the pilot replaces.

| Stage | Content | Bars (regular hours → upper) | Calls, at most | Time, at most | Disk, at most |
|---|---|---|---|---|---|
| **Pilot** | 100 companies daily since 2016, and 20 of them in 15-minute bars for 2025 | 0.42 → 0.62 million | 89 | 1 minute | 0.02 GiB |
| **Full, today's 536 symbols** | daily and 15-minute since 2016 | 41 → 99 million | 10,238 | 68 minutes | 2.8 GiB |
| **Full with former members** (about 1,000 companies, assumed) | the same | 77 → 185 million | 19,100 | 127 minutes | 5.2 GiB |
| 1-minute bars for 536 symbols | **not proposed** | 595 → 1,464 million | 146,674 | 16 hours | 41 GiB: more than the server has |

Calls that are retried after an error come on top. The program refuses to start unless twice the estimate plus 5 GiB is free.

## The pilot
- **60 companies that disappeared** from the S&P 500 or Nasdaq-100 between 2016 and 2025 (mergers, bankruptcies, delistings), with their last trading day taken from
  **another source** than Alpaca. The list is reviewed before the download.
- **20 renamed companies** and known reused tickers, for example FB → META and `Q`.
- **20 controls** that still trade.

**Rule, fixed before any data is seen** (`research/dataqa/acquisition.py`):

| Result | Decision |
|---|---|
| at least 95% of disappeared companies complete to within 2 sessions, **and** at least 99% of the controls | keep the free provider |
| less | a material gap: recommend a paid provider, with the numbers |
| fewer than 40 disappeared companies could be judged | no verdict |

The paid option stays Massive Developer at $79 a month: it states that [delisted companies keep their history](https://massive.com/knowledge-base/article/what-does-polygon-do-with-delisted-tickers). That is the vendor's claim, and it would face the same pilot.

## How each risk is checked
| Risk | Check | Status |
|---|---|---|
| Disappeared companies | `delisted_coverage` against independent last trading days | built |
| Survivorship | today's index list is **not** used for past dates; `survivorship_check` needs dated membership; `research/dataqa/membership.py` rebuilds it backwards from today's list and the published changes | method **built 30 Dec** on invented companies; **the real list of changes is still missing** |
| A company that came and went between two lists | **corrected after the review of 30 Dec.** Agreement on some days is no proof for the days between. `usable` now demands a **second, independent source of the changes** that names exactly the same ones, plus lists of earlier days. With lists alone it states the longest visit that could stay unseen (quarterly lists: about 91 days), refuses unless that is accepted, and marks the result "not complete" | built on invented companies. **Not proven for any real index.** What both sources forgot stays unseen. **The readiness report demands this proof** (second review of 30 Dec): a plain table, a proof with a blind spot, or one that does not cover the whole window can never be "ready", and the head of the report says so |
| Ticker changes and reuse | `asof`, `rename_continuity`, `identity_segments` | built |
| Corporate actions | raw prices against dated actions (`basis_check`); actions fetcher | existed; needs real data |
| A split applied twice, too early or not at all | `research/dataqa/adjustment.py`: the past is rescaled only by splits that had already happened; a list of actions that contradicts the prices is refused | **built 30 Dec** on fixtures |
| Dividends | they never change a price level; the owner's real gain is calculated separately (`holding_result`) | **built 30 Dec** on fixtures |
| 1h and 4h bars | built from 15-minute bars of the regular session; gaps are counted; an unfinished bar is not shown | **built 30 Dec** on fixtures |
| Missing bars, exchange calendar | `coverage_check` on real sessions, holidays and half days | existed; needs real data |
| Look-ahead | raw prices; quality flags use only what was known then | existed |
| Reproducibility | every page stored as received with its SHA-256; altered files are refused; `compare_downloads` finds rewritten history | built |

## Finding: which stocks the paper loop would really scan
**Confirmed:** the service passes no `--focus-size`, so the default applies: the **first 150 of the 536 symbols in alphabetical order, A to EA**. The other 386 are never scanned.

| Measure | First 150 | All 536 or the rest |
|---|---|---|
| Sector mix: distance from the whole list | 0.31 | a random 150 differs by 0.30 on average; 25% of random samples differ at least as much |
| Median daily trading value | $460 million | $512 million (the other 386) |
| Large companies and funds never scanned | | MSFT, NVDA, META, GOOGL, TSLA, JPM, LLY, SPY, QQQ and others |

- **No clear sector bias was found**, but the sector labels are inconsistent and a quarter are missing, so this is weak evidence.
- The selection is **arbitrary, not random**: adding one symbol that begins with A pushes another out in the middle of the evaluation.
- The 536 are also today's list (June 2026), so results on them for earlier years are biased towards survivors.

**Nothing was changed.** A decision is needed before the holdout is preregistered (15 January), because the evaluation must name its population:
1. **Recommended: scan all 536,** if a supervised tick on the server stays well inside the 14-minute limit. No selection means no selection bias.
2. A fixed random sample of 150, drawn once with a published seed and frozen for the run.
3. Keep the first 150 and state that the results apply to them only.

## Limits of the conversion (30 December)
- Spin-offs, unit splits and mergers are **not converted**. A company with one of them is refused, not guessed; the pilot will show how many are affected.
- The form of the provider's action list comes from its documentation, not from a real answer.
- The live scanner takes 1h bars from the provider. Their first bar of the day may contain trades before 9:30; ours never does. The pilot must compare the two.

## What is needed to continue
1. Approval of the pilot, with its company list, on Issue #43. It needs the new Alpaca paper keys (A-2.3).
2. Where it runs. This workspace cannot reach Alpaca, so the pilot would run on the VPS, in a separate folder and at low priority.
3. A source of the index changes **and an independent list of an earlier day**. Without the second, the rebuilt past is refused: a forgotten change would go unnoticed. Candidates will be compared in the pilot request.
