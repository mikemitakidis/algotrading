# Where do the index changes come from? Sources for the dated membership (B02, E05)

**Date:** 30 December 2026. **Status:** desk research for the pilot request. Only descriptions and one sample form were read. **No list, holding or price was downloaded. Nothing is approved.**
**Recommendation:** two free sources of different origin. **Changes** from a public list based on Wikipedia, **check** against the holdings that the SPDR S&P 500 fund (SPY) reports to the SEC.

## Why two sources
`research/dataqa/membership.py` rebuilds the past from today's list and the changes. A forgotten change would go unnoticed, so the code demands an independent list of an earlier day.
**The trap: several free lists have the same origin.** They copy Wikipedia. Comparing them with each other proves little.

| Source | Content | Origin | Use |
|---|---|---|---|
| [Wikipedia](https://en.wikipedia.org/wiki/List_of_S%26P_500_companies), "selected changes" | today's list, changes with day and reason | volunteers; "selected", so gaps are possible | changes |
| [hanshof/sp500_constituents](https://github.com/hanshof/sp500_constituents) (MIT licence) | one list per day of change since 1996, CSV | current list: Wikipedia. **The origin of the older part is not stated** | second look, not independent proof |
| [index-constitution](https://pypi.org/project/index-constitution/) | membership periods, S&P 500 and Nasdaq-100 | Wikipedia | **not suitable as it is:** it uses the current ticker for the whole past, META also for the years as FB. Our request by the ticker of the day would then ask for the wrong name |
| **SEC, Form N-PORT of SPY** (fund number CIK 884394) | the fund's holdings at a reported date | **the fund's own report to the regulator** | **independent check** |
| SEC, Form 25 | notice that a share leaves an exchange | exchange or company | check of disappeared companies. The removal takes effect 10 days after filing; the form has **no field for the last trading day** |
| [FirstRate Data](https://firstratedata.com/fundamental-data/sp500-index-components/) | lists since 2000 with announcement and effective day | vendor | paid; only if the free way fails |

## Size: take the single reports, not the bulk files
The [SEC's quarterly N-PORT files](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets) hold **all** funds: 229 MB for 2019 Q4, 441 MB for 2026 Q3, so several gigabytes in total. One SPY report is about 0.45 MB. About 28 quarters are therefore about 13 MB.

## What has to be solved
1. **Matching.** Whether the reports carry tickers is not checked yet. Companies are matched by name and security number. What cannot be matched is reported, not guessed.
2. **A fund is not exactly the index.** On a day of change it can hold the old and the new company. Lists are compared at the reported dates, and every difference is explained by hand.
3. **Before the fourth quarter of 2019** the SEC offers no N-PORT data set. Whether older reports of the fund can be used is open. Until then **the independently checked period starts at the end of 2019**, not in 2016.
4. **Licence of Wikipedia's text:** to be read before a derived list is published. Our repository is public, so **derived lists stay out of it** until that is done.

## Consequence for the study
Results before the end of 2019 must be marked "membership not independently checked". They may be shown, but they cannot support C-5.

## Decision needed with the pilot (about 8 January)
May the Wikipedia page and the single SPY reports be read once and stored with checksums, outside the repository? Recommendation: yes, as part of the pilot approval. About 15 MB, no account, no cost.
