# Learning and forecasting: what is planned already, and what is missing

**Date:** 30 December 2026. **Status:** proposal, answering the owner's direction on Issue #43 ([15:32](https://github.com/mikemitakidis/algotrading/issues/43#issuecomment-8225826489), [15:33](https://github.com/mikemitakidis/algotrading/issues/43#issuecomment-8225863705)).
**Nothing here is approved.** The 72 tasks and all dates stay as they are. No new spending, no activation.

## Short answer
**Most of it is planned already.** Of 17 capabilities asked for, 11 are covered by existing tasks and 6 are missing or only touched. The biggest gap: today every model **rates a trade candidate**. Nothing makes a **forecast on its own** that can be checked
against what happened.

## Covered by existing tasks
| Asked for | Tasks | State today |
|---|---|---|
| Champion and challenger | D01 | not started; needs real data |
| Shadow experiments | A15, B03 | first shadow records built |
| Regime adaptation | B17, B19 | methods built on invented data |
| Calibrated uncertainty, "no trade" as an answer | B14, B16, D07 | calibration built offline; abstention partly |
| Drift and data quality | B23, D02, E05 | data checks built; drift alarms not started |
| Lineage of models and data | B05, D09 | trial ledger and snapshots built |
| Memory of failures | B21 | built offline |
| Research hypotheses by agents | B22, D06 | mock only |
| Independent out-of-sample tests, walk-forward, no leakage | B06, B07, B12 | built; independent time stamp missing |
| Ensembles against simple baselines | B14, B15 | built offline |
| Macro and news, as known at the time | B18, D04 | needs a licensed source (G4) |

## Missing: proposed extensions
*Working names only. They are not tasks until the owner decides.*

| Order | Extension | Why this order | Needs | Extends |
|---|---|---|---|---|
| **P1** | **Forecast record:** every forecast is stored **before** the outcome and scored later against a naive forecast | without it nobody can tell a good forecast from luck; cheap | nothing new | B05, B20 |
| **P2** | **Volatility forecast** (1 hour to 5 days) | by far the most predictable quantity in markets; helps stops and position size at once | free history | B17 |
| **P3** | **Return and direction as a distribution**, several horizons | the heart of the request, and the least predictable: expect small effects or none | P1, history | B14, D07 |
| **P4** | **Liquidity and spread forecast** | avoids expensive moments | quotes, which the free plan offers only in part | D08 |
| **P5** | **Learning the real trading costs** from our own fills | paper fills are too kind, so it helps only with real ones | a few hundred real fills | D08 |
| **P6** | **Event scenarios** (earnings, central banks): a range of outcomes instead of one number | few events per year, therefore slow evidence | licensed calendar | B18, D04 |

## Rules for every forecast
1. It must beat the naive forecast out of sample, after costs. For volatility: "like the last days". For returns: "zero".
2. A stated 80% range must contain the outcome about 80% of the time. If not, it is not used.
3. It may say "I do not know". That share is reported.
4. Shadow first. Promotion, risk limits, paid data and activation stay separate decisions of the owner.
5. **No part of the system may change its own safeguards.**
6. Every additional model counts in the correction for many attempts (B07). More models without more data make false discoveries more likely.

## Timing
- **Before 19 January: nothing.** It would delay the paper start.
- **After the first real history (lane 2):** P1 and P2, offline. Together they are small.
- **After day 20 and mid-February:** decide about P3 to P6 with the first results.

## Honest expectation
Forecasts of direction are weak even for large firms. The realistic gain comes first from **volatility, costs and not trading**, less from predicting prices.

## Decision for the owner, no hurry
Add P1 and P2 to the plan as extensions of B20 and B17 after the historical pilot? Recommendation: yes. P3 to P6 later.
