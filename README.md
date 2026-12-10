# pe-portfolio-monitor

A small private-equity toolkit in Python with three parts:

1. **Portfolio monitoring.** Reads each portfolio company's monthly or quarterly KPIs,
   compares actuals with budget and the prior year, computes leverage and
   covenant headroom, and flags what an operating partner should look at.
2. **An LBO returns model.** Sources and uses, operating projection, debt
   schedule with a revolver and a cash sweep, exit value, IRR and MOIC,
   break-even exit multiple, sensitivity tables and a value-creation bridge,
   from one YAML deal file, with optional downside/upside cases, a
   year-by-year covenant projection, stress-to-breach, solve-for-price and
   debt capacity.
3. **A public-company adapter** that builds quarterly actuals from SEC EDGAR
   XBRL company facts, with a provenance file for every number. **It has
   never been run against the live SEC service**; see Part 3.

The only runtime dependency is PyYAML. CSV handling, dates, the IRR solver
and all the maths use the standard library.

**All data in this repository is invented.** The companies, the fund and the
deal under `examples/` do not exist, and any resemblance to real businesses is
coincidental. This is an educational tool and not investment advice; it is not
affiliated with any commercial monitoring product. `docs/SPEC.md` explains
what was built, what was left out and why.

## Install and run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

pe-monitor monitor examples/portfolio -o out
pe-monitor lbo examples/deal.yaml -o out
pe-monitor fetch-edgar --ticker EXWD --out out/exwd \
    --company-facts tests/fixtures/edgar/companyfacts_fictional.json   # offline fixture
pe-monitor monitor out/exwd -o out/exwd/report
pytest
```

Both commands print a summary and write a Markdown report and a JSON file
with the same data (`monitoring_report.*`, `lbo_report.*`). `lbo` only prints
if `-o` is omitted. Invalid input exits with code 2 and a one-line reason:

```text
$ pe-monitor monitor examples/portfolio -o out      # after deleting a row
error: fernhollow_logistics.csv: missing month(s): 2025-08
```

## Part 1: monitoring

### Input

```text
examples/portfolio/
  portfolio.yaml            fund, as-of month, thresholds, companies, covenants
  actuals/<company id>.csv  period, revenue, ebitda, cash, total_debt, headcount,
                            [interest_expense], [any custom KPI columns]
  budget/<company id>.csv   period, revenue, ebitda, [matching KPI columns]
```

`period` is `YYYY-MM`. A budget file is optional per company.

A company may set `frequency: quarterly` in `portfolio.yaml`. Its rows are
then quarter ends labelled by the quarter's last month (`2025-03` is
January-March), they must be three months apart and close a fiscal quarter,
and `headcount` becomes optional (public filings rarely give it quarterly).
LTM is the last four quarters, year-over-year compares with the same quarter
a year earlier, runway is still in months (a quarter's cash fall / 3), and
the EBITDA-miss streak counts months covered, so a 3-month threshold fires
after one missed quarter. Validation
rejects missing months, duplicate periods, non-numeric cells, a budget that
does not cover every actual month, CSV files for companies not in
`portfolio.yaml`, and unknown keys in the YAML.

### What "as of" does

The as-of month comes from `--as-of`, else `as_of` in `portfolio.yaml`, else
the current month. It does two things:

- **It is a cut-off.** Rows of actuals and budget later than the as-of month
  are dropped before anything is computed, so every figure in the report
  (month, YTD, LTM, covenants, flags, roll-up) uses only data up to that
  month. When rows were dropped the console summary and the report say which
  companies, how many months and what range. A company whose first month is
  after the as-of month is left out and named; if that is every company the
  run fails with an error.
- **It is the reference date for staleness.** A company whose latest month
  (after the cut-off) is more than the allowed lag behind the as-of month
  gets the `stale_data` flag.

It does not restate anything: each company's figures describe its own latest
month on or before the as-of month, which the report shows per company.

### Sample output

From `pe-monitor monitor examples/portfolio -o out` (console summary):

```text
Example Growth Partners Fund I (fictional): 4 companies, as of 2026-11
LTM revenue 193,450.0 (ownership-weighted 141,949.1), LTM EBITDA 24,857.0 (ownership-weighted 20,581.6)
Flags: 1 critical, 4 warning, 1 info
1. Quillfeather Software: worst severity critical (1 critical, 0 warning, 1 info)
   [critical] Cash fell by an average of 390.0 a month over the last 3 months; cash of 1,822.0 covers about 4.7 months at that rate (threshold: 9 months).
   [info] No budget on file: variance to budget is not available and the EBITDA-below-budget rule was not evaluated.
2. Fernhollow Logistics Group: worst severity warning (0 critical, 3 warning, 0 info)
   [warning] Covenant headroom is thin: Net debt / LTM EBITDA (max) is 3.44x against a limit of 3.75x. LTM EBITDA can fall 8.2% before a breach (threshold: 15%).
   [warning] EBITDA has been more than 10% below budget for 6 consecutive months (threshold: 3). Latest month: 915.0 against a budget of 1,175.0 (-22.1%).
   [warning] LTM EBITDA margin has fallen 1.2 points year over year, from 14.0% to 12.8% (threshold: 1.0 points).
3. Saltmarsh Brewing Collective: worst severity warning (0 critical, 1 warning, 0 info)
   [warning] Data is stale: the latest reported month is 2026-06, 5 months before the as-of month 2026-11 (allowed lag: 2 months). All figures for this company describe 2026-06.
4. Northwind Dental Partners: no flags
```

Excerpt from `out/monitoring_report.md` (amounts in USD thousands). The
report opens with:

> As of 2026-11. Amounts in USD thousands. Only data for months up to and including 2026-11 is used. LTM figures are each company's last twelve reported months up to then, which may end in different months, so the totals add windows with different period ends.

| Company | Sector | Ownership | Latest month | LTM revenue | LTM EBITDA | LTM margin | Net leverage | Flags (C/W/I) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Northwind Dental Partners | Healthcare services | 72.5% | 2026-10 | 55,061.0 | 12,417.0 | 22.6% | 2.80x | 0/0/0 |
| Fernhollow Logistics Group | Transport and logistics | 85.0% | 2026-10 | 93,584.0 | 11,934.0 | 12.8% | 3.44x | 0/3/0 |
| Quillfeather Software | Vertical software | 35.0% | 2026-10 | 17,598.0 | -4,527.0 | -25.7% | n/a | 1/0/1 |
| Saltmarsh Brewing Collective | Consumer | 60.0% | 2026-06 | 27,207.0 | 5,033.0 | 18.5% | 2.06x | 0/1/0 |
| **Total (100%)** |  |  |  | 193,450.0 | 24,857.0 |  |  |  |
| **Ownership-weighted** |  |  |  | 141,949.1 | 20,581.6 |  |  |  |

**Fernhollow Logistics Group**

| Metric | Month | Budget | Variance | Var % | YTD | YTD budget | YTD var % | Month YoY |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Revenue | 8,115.0 | 8,274.0 | -159.0 | -1.9% | 77,672.0 | 79,075.0 | -1.8% | +3.9% |
| EBITDA | 915.0 | 1,175.0 | -260.0 | -22.1% | 9,754.0 | 11,229.0 | -13.1% | -14.9% |

| Covenant | Limit | Actual | EBITDA headroom | Status |
| --- | ---: | ---: | ---: | ---: |
| Net debt / LTM EBITDA (max) | 3.75x | 3.44x | 8.2% | pass |
| LTM EBITDA / LTM interest (min) | 2.00x | 2.56x | 22.0% | pass |

- **WARNING** Covenant headroom is thin: Net debt / LTM EBITDA (max) is 3.44x against a limit of 3.75x. LTM EBITDA can fall 8.2% before a breach (threshold: 15%).

The cash runway row and flag for Quillfeather Software, from the same file:

```text
| Cash runway | 4.7 months. Cash fell by an average of 390.0 a month over the last 3 months. |
- **CRITICAL** Cash fell by an average of 390.0 a month over the last 3 months; cash of 1,822.0 covers about 4.7 months at that rate (threshold: 9 months).
```

### Metric definitions

| Metric | Definition |
| --- | --- |
| Variance to budget | `actual - budget`; percentage is that over `abs(budget)`, n/a for a zero budget |
| YTD | Sum from the first month of the fiscal year (`fiscal_year_start_month`, default January); n/a if the data starts mid-year |
| Year-over-year | Against the same month twelve months earlier, relative to its absolute value |
| LTM | Sum of the last twelve months; n/a with fewer than twelve |
| EBITDA margin | EBITDA / revenue, for the month and on LTM figures |
| Net debt | Total debt minus cash |
| Net leverage | Net debt / LTM EBITDA; n/a when LTM EBITDA is not positive |
| Interest cover | LTM EBITDA / LTM interest expense |
| Covenant headroom | The fraction LTM EBITDA can fall before breach: `(limit - actual) / limit` for maximum leverage, `(actual - limit) / actual` for minimum cover |
| Annualised covenant figure | Only for a covenant that cannot be tested (fewer than 12 months): the same ratio with EBITDA and interest scaled to a year, `sum x 12 / months`, given 3 or more months. Shown as "indicative only"; the covenant's status stays `not tested` |
| Cash runway | Cash / monthly burn, where the burn is the first of these that shows one: (1) the average monthly fall in the cash balance over the last three months; (2) with 12 months of data, minus LTM EBITDA / 12 if LTM EBITDA is negative; (3) with fewer than 12 months, minus the average EBITDA of the last three months if negative. No runway otherwise |

Why the runway rule has that order: a fall in cash is the only measure that
includes capex, interest, tax and working capital, so it is used when it is
there. A flat or rising balance does not settle the question, because a
drawdown or an equity injection can hide a burn, so EBITDA is checked next. A
profitable LTM with a couple of bad recent months is not treated as a burn
rate. The flag and the report name the measure used.

### Flags

| Code | Severity | Fires when | Default |
| --- | --- | --- | --- |
| `covenant_breach` | critical | A covenant test fails | n/a |
| `cash_runway` | critical | A burn measure is negative (see cash runway above) and cash covers fewer than N months of it. The message states which measure: "Cash fell by an average of ...", "LTM EBITDA is negative ..." or "Average EBITDA over the last 3 months is negative ..." | 6 months |
| `covenant_headroom` | warning | A passing covenant has headroom under X% | 15% |
| `covenant_not_tested` | warning | A covenant is set but there are fewer than 12 months of data, so it cannot be tested. The message gives the annualised figure and whether it "would pass" or "would breach" | n/a |
| `ebitda_below_budget` | warning | EBITDA more than X% under budget for N consecutive months ending with the latest | 10%, 3 months |
| `margin_compression` | warning | LTM EBITDA margin down more than X points on the prior-year LTM | 2 points |
| `stale_data` | warning | Latest month is more than N months before the as-of month | 2 months |
| `no_budget` | info | No budget file for the company | n/a |

Thresholds are set under `defaults.thresholds` in `portfolio.yaml` and can be
overridden per company. Companies are ranked by critical, then warning, then
info counts, so one critical flag outranks any number of warnings.

`covenant_not_tested` stays a warning even when the annualised figure is over
the limit: an annualised ratio is not the covenant's own definition, and a
seasonal business can look far better or worse on a part-year. The wording
("would breach") leaves the call to the reader.

## Part 2: LBO model

### Sample output

From `pe-monitor lbo examples/deal.yaml` (amounts in USD millions):

```text
Project Lighthouse - Halcyon Packaging Co. (fictional)
Entry EV 800.0 (10.0x EBITDA of 80.0); total uses 837.0
Debt 440.0 (5.5x EBITDA), sponsor equity 397.0 (47.4% of sources)
Exit year 5: EV 1,133.7, net debt 246.3, equity 887.4
MOIC 2.24x   IRR 17.5%   break-even exit multiple 5.67x
Value creation: revenue growth 230.7, margin expansion 103.1, multiple expansion 0.0, net debt reduction 183.7, fees paid at close -27.0, total equity gain 490.4

IRR, entry multiple (rows) x exit multiple (columns)
Entry multiple \ Exit multiple   9.0x   9.5x  10.0x  10.5x  11.0x
                          9.0x  19.7%  21.4%  23.0%  24.5%  26.0%
                          9.5x  16.8%  18.5%  20.0%  21.5%  23.0%
                         10.0x  14.3%  15.9%  17.5%  18.9%  20.3%
                         10.5x  12.1%  13.7%  15.2%  16.6%  18.0%
                         11.0x  10.1%  11.7%  13.1%  14.6%  15.9%
```

The Markdown report adds the full projection, the schedule for each tranche
and the revolver, leverage by year, the MOIC grids and a second sensitivity
(revenue growth against exit multiple). Sources and uses, the Term Loan B and
revolver rows of the debt schedule, the returns table and the bridge, from
that report:

| Sources | Amount | % of total | Uses | Amount |
| --- | ---: | ---: | --- | ---: |
| Term Loan B | 320.0 | 38.2% | Purchase enterprise value | 800.0 |
| Senior Notes | 120.0 | 14.3% | Transaction fees | 16.0 |
| Sponsor equity | 397.0 | 47.4% | Financing fees | 11.0 |
|  |  |  | Cash to balance sheet | 10.0 |
| **Total sources** | 837.0 | 100.0% | **Total uses** | 837.0 |

|  | Year 1 | Year 2 | Year 3 | Year 4 | Year 5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Term Loan B** (8.50%) |  |  |  |  |  |
| Opening | 320.0 | 296.7 | 267.1 | 230.4 | 186.4 |
| Interest (on opening) | 27.2 | 25.2 | 22.7 | 19.6 | 15.8 |
| Mandatory amortisation | -3.2 | -3.2 | -3.2 | -3.2 | -3.2 |
| Cash sweep | -20.1 | -26.4 | -33.5 | -40.9 | -46.9 |
| Closing | 296.7 | 267.1 | 230.4 | 186.4 | 136.3 |
| **Revolver** (8.00% drawn, 0.50% undrawn, commitment 60.0) |  |  |  |  |  |
| Opening | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| Interest (on opening) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| Undrawn fee (on opening unused) | 0.3 | 0.3 | 0.3 | 0.3 | 0.3 |
| Draw | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| Repayment | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| Closing | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |

| Returns | Value |
| --- | ---: |
| Exit EBITDA | 113.4 |
| Exit multiple | 10.0x |
| Exit enterprise value | 1,133.7 |
| Less: debt at exit | -256.3 |
| Plus: cash at exit | 10.0 |
| Exit equity | 887.4 |
| Sponsor equity invested | 397.0 |
| MOIC | 2.24x |
| IRR | 17.5% |
| Break-even exit multiple (1.00x MOIC) | 5.67x |

| Value creation | Amount | % of gain |
| --- | ---: | ---: |
| Revenue growth | 230.7 | 47.0% |
| Margin expansion | 103.1 | 21.0% |
| Multiple expansion | 0.0 | 0.0% |
| Net debt reduction | 183.7 | 37.5% |
| Fees paid at close | -27.0 | -5.5% |
| Total equity gain | 490.4 | 100.0% |

### Scenarios, covenant projection and solves

Three optional sections in the deal file (`scenarios`, `covenants`,
`analysis`; see `examples/deal.yaml`) add a second report,
`lbo_scenarios.md/.json`. Without them the output is exactly as before, and
the base case is the same with or without them (a test checks this). From
`pe-monitor lbo examples/deal.yaml -o out`:

```text
Scenarios: base IRR 17.5%, MOIC 2.24x; downside IRR -0.2%, MOIC 0.99x, first covenant breach year 1; upside IRR 21.8%, MOIC 2.68x
Base case survives EBITDA up to 6.4% below plan in every year before a covenant breach.
Base case survives EBITDA up to 52.3% below plan in every year before cash runs out.
Entry multiple for a 20.0% IRR (exit multiple held): 9.51x.
Debt capacity in the downside case with interest cover of at least 2.00x every year: 4.57x entry EBITDA (365.8), lowest cover 2.00x.
```

and in `lbo_scenarios.md`:

| Year | EBITDA | Net debt | Net debt / EBITDA | Headroom | EBITDA / interest | Headroom | Status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 77.5 | 411.9 | 5.31x | 11.5% | 1.90x | -5.0% | BREACH |
| 2 | 63.8 | 398.1 | 6.24x | -4.0% | 1.63x | -22.7% | BREACH |
| 3 | 66.3 | 385.2 | 5.81x | 3.2% | 1.75x | -14.5% | BREACH |
| 4 | 70.3 | 369.6 | 5.26x | 12.4% | 1.91x | -5.0% | BREACH |
| 5 | 74.4 | 350.2 | 4.71x | 21.6% | 2.09x | 4.4% | pass |

(the downside case). Conventions:

- **Cases** override operating assumptions only (growth, margin, capex, NWC,
  D&A); price, debt and exit multiple stay fixed so the cases compare the
  business, not the deal terms. A case that runs out of cash is shown with
  its funding-shortfall message rather than dropped.
- **Covenant projection** uses the monitoring definitions: net debt / EBITDA
  at most the limit, EBITDA / interest at least the limit, headroom = the
  share EBITDA could fall before the test fails. Interest includes the
  revolver's undrawn fee. Tests are annual because the model is annual.
- **Stress to breach** is a uniform EBITDA shortfall against plan in every
  year (revenue, capex and working capital as planned), found by bisection
  to 1e-6. An unfunded year counts as a covenant failure too. In the example
  the 6.4% result equals year-1 cover headroom, as it should: year-1
  interest is on opening balances and does not move with EBITDA.
- **Solve for price** is closed form. With no interim cash flows, exit
  proceeds do not depend on the price, so the equity that earns the target
  is `proceeds / (1 + target) ^ years`, and sources = uses gives
  `multiple = (equity + debt x (1 - financing fee %) - minimum cash) /
  (EBITDA x (1 + transaction fee %))`. The exit multiple is held at its
  input. Re-running the model at the solved multiple returns the target IRR.
- **Debt capacity** scales every tranche in proportion and finds by
  bisection the highest debt / entry EBITDA at which interest cover stays at
  or above the floor in every year of the chosen case (default `downside`)
  and cash never runs out, capped where sponsor equity would reach zero.

### Modelling conventions

- **Periods and timing.** Annual. The deal closes at time 0; operating cash
  flows, debt service and the exit all fall at year ends. The sponsor has two
  cash flows: equity in at time 0 and proceeds out at the end of the final
  year. No interim dividends.
- **Purchase price.** Entry EV = LTM EBITDA x entry multiple, on a cash-free,
  debt-free basis. Minimum cash is funded at close as a use of funds.
- **Fees.** Transaction fees are a percentage of EV and financing fees a
  percentage of term debt raised. Both are paid at close and not capitalised.
- **Equity.** Sponsor equity is the plug: total uses minus debt. Sources equal
  uses by construction, and a deal where debt covers all uses is rejected.
- **Debt amounts.** Each tranche is a fixed amount or a multiple of entry LTM
  EBITDA. In the sensitivity tables the debt quantum stays fixed, so a higher
  entry multiple is paid for with more equity.
- **Interest.** Charged on each tranche's **opening** balance at a fixed rate,
  paid in cash. This avoids the circular reference that average-balance
  interest creates (interest depends on the sweep, which depends on interest)
  and slightly overstates interest in years with large repayments.
- **Mandatory amortisation.** A percentage of original principal each year,
  capped at the outstanding balance.
- **Revolver.** Optional (`revolver:` with `commitment`, `interest_rate` and
  optionally `undrawn_fee_pct`). Undrawn at close and not a source of funds.
  In a year where opening cash + free cash flow - mandatory amortisation is
  below minimum cash, it is drawn by the difference, up to the unused
  commitment. In a later year with cash above the minimum it is repaid first,
  in full, before any term debt is swept. Interest is charged on its opening
  drawn balance and the undrawn fee on its opening unused commitment, so
  there is still no circular reference: a draw costs nothing in the year it
  is made. A drawn balance is debt, in the leverage ratios and at exit.
- **Cash never goes negative.** If the revolver is exhausted (or absent) the
  shortfall is taken from the minimum-cash buffer and the report carries a
  warning. If cash would end a year below zero the model stops with
  `error: funding shortfall in year N: ...` (exit code 2) and produces no
  returns; a sensitivity cell in that position shows n/a. Every draw,
  below-minimum warning and shortfall states its cause from that year's
  figures: negative free cash flow, free cash flow that does not cover
  mandatory amortisation, or both.
- **Cash sweep.** Excess cash = opening cash + free cash flow - mandatory
  amortisation - minimum cash - revolver repayment. `cash_sweep_pct` of it
  (default 100%) prepays tranches marked `cash_sweep: true` in seniority
  order, each fully repaid before the next receives anything. A balance never
  goes below zero; cash that cannot be swept accumulates on the balance sheet.
- **Free cash flow.** Net income + D&A - capex - change in NWC, where the NWC
  investment is a percentage of the change in revenue.
- **Tax.** `tax_rate` x pre-tax profit when positive, otherwise zero. Interest
  is deductible in full; losses are not carried forward.
- **Exit.** Exit EV = final-year EBITDA x exit multiple, with no exit costs.
  Exit equity = EV - debt (term debt and any drawn revolver) + cash. Sponsor
  proceeds are floored at zero.
- **Returns.** MOIC = proceeds / equity invested. With only two sponsor cash
  flows the IRR has a closed form, `MOIC ** (1 / years) - 1`, and that is what
  the model uses: nothing is searched for. A near-total loss therefore shows
  its true rate (0.5% of the money back after one year is -99.5%), and -100%
  appears only when proceeds are exactly zero, i.e. exit equity is zero or
  negative.
- **Break-even exit multiple.** `(equity invested + net debt at exit) / exit
  EBITDA`: the lowest exit multiple at which MOIC is 1.0x. It does not depend
  on the exit multiple assumed; n/a if exit EBITDA is not positive.
- **Value-creation bridge.** Five items that sum to exit equity minus equity
  invested:
  revenue growth = change in revenue x entry margin x entry multiple;
  margin expansion = change in margin x exit revenue x entry multiple;
  multiple expansion = change in multiple x exit EBITDA;
  net debt reduction = net debt at close - net debt at exit;
  fees paid at close, negative, because they were funded with equity and
  bought no enterprise value.
  *Cross-term convention:* each later driver is valued on the exit level of
  the earlier ones, so the revenue-times-margin cross term is in margin
  expansion and the EBITDA-times-multiple cross term is in multiple
  expansion. Other conventions exist; this one leaves no residual. The
  "% of gain" column is left out, with a sentence saying so, when the total
  gain is negative or under 1% of the equity invested, because shares of a
  loss or of almost nothing are not meaningful.
- **Numbers.** Binary floats summed with `math.fsum`, never rounded until a
  figure is formatted for a report. The JSON output is unrounded.

### The general IRR function

`pe_monitor.lbo.irr.irr` takes any list of periodic cash flows and is not
limited to two. It is not on the model's own path (the sponsor's two flows
use the closed form above) but is tested alongside it:

- Exactly two non-zero flows of opposite sign: the closed form, whatever the
  size of the result.
- Otherwise a scan of `1 + r` from 1e-12 to 1,001 (a rate from just above
  -100% to +100,000% a period) for sign changes of NPV, refined by bisection,
  plus a search for points where NPV touches zero without crossing it (a
  double root such as `[-1, 2, -1]`, whose IRR is 0%). A touching point
  counts when NPV there is within 1e-9 of the sum of the absolute discounted
  flows.
- If several rates solve the equation, the one nearest zero is returned.
- It returns no result in exactly two cases: the flows are not a mix of
  inflows and outflows; or there are three or more non-zero flows and NPV
  neither crosses nor touches zero anywhere in that range.

## Part 3: public-company data from SEC EDGAR

> **Never run against the live SEC service.** It was written from the SEC's
> public API documentation and tested only against a small hand-made
> fixture (`tests/fixtures/edgar/`, a fictional company). The build sandbox
> had no network access and no contact address to declare. Treat the first
> live run as a test and check the provenance file against the filings.

```bash
export SEC_USER_AGENT="Your Name you@example.com"   # required for network use
pe-monitor fetch-edgar --ticker ABCD --out out/abcd
pe-monitor monitor out/abcd -o out/abcd/report
```

It writes `actuals/<ticker>.csv` (quarterly, USD millions: revenue, EBITDA,
cash, total debt, interest expense, operating income, D&A),
`portfolio.yaml` (a quarterly company with the fiscal year detected from the
10-K) and `provenance/<ticker>.json`, which records for every cell the XBRL
tag, accession numbers, forms, filing dates, whether it was reported or
derived, and any value it restated. On the fixture:

```text
$ pe-monitor fetch-edgar --ticker EXWD --out out/exwd --company-facts tests/fixtures/edgar/companyfacts_fictional.json
Example Widgets Corp (fictional fixture): 8 quarters, 2023-12 to 2025-09 (USD millions).
$ pe-monitor monitor out/exwd -o out/exwd/report
LTM revenue 620.0 (ownership-weighted 620.0), LTM EBITDA 150.0 (ownership-weighted 150.0)
```

How it treats the data:

- **Fair access.** The User-Agent comes only from `SEC_USER_AGENT` (refused
  without an `@`); it is never hard-coded, cached or written to any output,
  and a test checks the outputs for it. Requests are spaced to 5 a second by
  default (the SEC's published ceiling is 10, which the option cannot
  exceed). Responses are cached in `.edgar_cache/` (gitignored) for 24 hours.
  `--company-facts` and `--tickers-file` read saved JSON instead.
- **Periods by date, not `fy`/`fp`.** Those fields describe the filing, so a
  prior-year comparative carries the new year's `fy`.
- **Duplicates and restatements.** For each start/end pair the latest-filed
  fact wins; an earlier different value is kept as `restated_from`.
- **Quarters.** Taken as reported when a ~3-month fact exists; otherwise
  derived as a year-to-date figure less the previous one with the same start
  (Q4 = full year less nine months; D&A usually exists only year to date),
  or as the full year less three reported quarters. A quarter is never
  derived across a missing one.
- **Fiscal calendars.** 52/53-week period ends in the first seven days of a
  month count as the previous month (2023-01-01 is December).
- **Missing tags.** Each metric has a priority list of tags, chosen per
  quarter (companies switch tags over time). Debt falls back to non-current
  plus current. With no D&A tag, EBITDA is operating income alone and a
  warning says so. Interest is dropped as a column if any quarter lacks it.
  A required metric with no tag at all is an error; a gap keeps only the
  latest contiguous run of quarters.
- EBITDA is reported operating income + D&A, with no credit-agreement
  add-backs.

## Tests

`pytest` runs 317 tests in about a second and needs only PyYAML and pytest.
The finance tests are hand-calculated cases rather than snapshots, for example:

- An all-equity deal with flat EBITDA bought and sold at the same multiple
  returns MOIC = 1 + cumulative cash build / equity.
- Doubling equity in five years gives an IRR of 14.87%; equity of 1.0 back on
  300 after one year gives -99.67%, not n/a.
- A two-tranche schedule is checked year by year against figures worked out
  in the test's comments (interest on opening balances, sweep to the senior
  tranche first, spill-over to the junior tranche once it is repaid).
- A revolver that is drawn in a bad year, charged interest and an undrawn fee
  on opening balances, repaid before the sweep, and counted as debt at exit;
  an exhausted revolver ending in a funding shortfall.
- Sources equal uses; no debt balance, repayment, sweep or cash balance is
  ever negative; the bridge sums to the total gain in six scenarios including
  an underwater exit; the break-even exit multiple re-run through the model
  gives 1.0x; the centre cell of each sensitivity table equals the
  base case exactly.
- LTM, YTD and year-over-year across calendar and fiscal year boundaries; a
  report cut at an earlier as-of month using none of the later rows.
- Every flag rule firing and not firing, every validation error, and the CLI
  exit codes.

- Quarterly monitoring: four-quarter LTM, fiscal-year YTD on quarters,
  annualising by months covered, burn per month, the miss flag in quarters.
- EDGAR parsing on the fixture: tag switch, YTD-only D&A, Q4 from the 10-K,
  a 10-Q/A restatement, a restated balance, an 8-K ignored, debt from its
  components; the rate limiter's spacing with a fake clock; the User-Agent
  sent in the header and absent from every output file.
- Scenarios: stress-to-breach, solve-for-price and debt capacity each on a
  deal small enough to solve by hand (cover 20(1-h)/10 >= 1.5 gives 25%).

The example deal's base, downside and upside results (equity, exit EBITDA,
net debt, exit equity, MOIC, IRR, yearly leverage and cover) and the 20%-IRR
entry multiple were reproduced to four decimals with a separate throwaway
script that does not import the package and finds the multiple by brute-force
bisection rather than the closed form.

## Layout

```text
src/pe_monitor/
  cli.py  periods.py  formatting.py  serialise.py  errors.py
  monitoring/  loader.py  metrics.py  flags.py  rollup.py  pipeline.py  report.py
  lbo/         loader.py  models.py  engine.py  irr.py  returns.py
               sensitivity.py  model.py  report.py  scenarios.py  scenario_report.py
  edgar/       xbrl.py (parsing)  build.py (CSV + provenance)  client.py (network)
tests/       one file per area, hand-calculated cases
examples/    fictional portfolio (4 companies, 24 months each) and deal
             generate_examples.py rebuilds the CSV files deterministically
docs/SPEC.md what the project covers and what it leaves out
```

## Not built yet / simplifications

Monitoring:

- Covenants use reported LTM EBITDA and are tested every month. Real credit
  agreements define adjusted EBITDA, usually test quarterly and allow equity
  cures. With under twelve months of data a covenant is not tested at all;
  the annualised figure shown instead is an indication only.
- The roll-up adds each company's latest LTM even when companies report
  through different months, so the totals sum twelve-month windows with
  different period ends and are not the portfolio's LTM at any one date. The
  report says so, and the stale-data flag marks the laggards.
- Cash runway uses the change in the cash balance when cash is falling, which
  includes financing flows: a debt repayment counts as burn and a drawdown
  can hide one. When it falls back to EBITDA it ignores capex, interest, tax
  and working capital, so it overstates runway.
- "As of" is a cut-off on the month of the data, not on when it was reported
  or later restated: the files hold one version of each month.
- No data collection workflow, no valuation marks, no fund-level IRR, no
  charts, no LP report templates, no currency conversion.
- A budget must cover every month of actuals; rolling forecasts and
  re-budgets are not modelled.

LBO:

- Annual periods only; no mid-year convention or stub periods.
- Interest on opening balances. Compared with the average-balance interest of
  a full model, interest is higher in every year in which debt is repaid, so
  the IRR here is slightly lower. A revolver draw, by the same rule, bears no
  interest in the year it is made.
- Interest is fully tax-deductible with no cap (no 30%-of-EBITDA style
  limit), and losses create no carry-forward (no NOLs), so tax is overstated
  after a loss-making year.
- The sponsor IRR is a two-flow IRR: all equity in at close, all proceeds at
  exit, no exit costs, no management pool or rollover diluting the sponsor,
  no interim dividends or recaps.
- The revolver has no borrowing base, no clean-down, no commitment fee at
  close and no maturity; it is simply available up to its commitment.
- No PIK or floating-rate debt, no interest income on cash, no OID or
  prepayment premiums, and fees are not capitalised and amortised.
- No preferred equity.
- No balance sheet: working capital is modelled only through its change, so
  there is no three-statement check.
- Scenario covenant tests are annual, on projected reported EBITDA.

Planned but not built yet (each listed so nobody assumes it exists):

- LBO options: average-balance interest with an iterated circularity,
  capitalised and amortised transaction fees, exit fees, management rollover
  and an option pool, PIK interest, an interest-deductibility cap with
  carry-forwards and NOLs, interim dividends and recaps with dated cash flows
  and an XIRR. The independent check therefore covers opening-balance
  interest only.
- Monitoring depth: quarterly covenant test dates with configurable EBITDA
  add-backs, equity-cure tracking, direction-aware variance for cost KPIs,
  excluding pre-acquisition months from since-entry metrics, trend
  detection, and a since-entry value mark with fund gross MOIC.
- A self-contained HTML report with hand-drawn SVG charts, and CSV export of
  every table.
- EDGAR: any run against the live service; non-USD filers, IFRS (`ifrs-full`)
  taxonomies and 20-F/40-F filers; segment data.

## Licence

MIT. See `LICENSE`.
