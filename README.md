# pe-portfolio-monitor

A small private-equity toolkit in Python with two parts:

1. **Portfolio monitoring.** Reads each portfolio company's monthly KPIs,
   compares actuals with budget and the prior year, computes leverage and
   covenant headroom, and flags what an operating partner should look at.
2. **An LBO returns model.** Sources and uses, operating projection, debt
   schedule with a cash sweep, exit value, IRR and MOIC, sensitivity tables
   and a value-creation bridge, from one YAML deal file.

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

`period` is `YYYY-MM`. A budget file is optional per company. Validation
rejects missing months, duplicate periods, non-numeric cells, a budget that
does not cover every actual month, CSV files for companies not in
`portfolio.yaml`, and unknown keys in the YAML.

### Sample output

From `pe-monitor monitor examples/portfolio -o out` (console summary):

```text
Example Growth Partners Fund I (fictional): 4 companies, as of 2026-11
LTM revenue 193,450.0 (ownership-weighted 141,949.1), LTM EBITDA 24,857.0 (ownership-weighted 20,581.6)
Flags: 1 critical, 4 warning, 1 info
1. Quillfeather Software: worst severity critical (1 critical, 0 warning, 1 info)
   [critical] EBITDA is negative and cash of 1,822.0 covers about 5.1 months at the recent burn rate (threshold: 9 months).
   [info] No budget on file: variance to budget is not available and the EBITDA-below-budget rule was not evaluated.
2. Fernhollow Logistics Group: worst severity warning (0 critical, 3 warning, 0 info)
   [warning] Covenant headroom is thin: Net debt / LTM EBITDA (max) is 3.44x against a limit of 3.75x. LTM EBITDA can fall 8.2% before a breach (threshold: 15%).
   [warning] EBITDA has been more than 10% below budget for 6 consecutive months (threshold: 3). Latest month: 915.0 against a budget of 1,175.0 (-22.1%).
   [warning] LTM EBITDA margin has fallen 1.2 points year over year, from 14.0% to 12.8% (threshold: 1.0 points).
3. Saltmarsh Brewing Collective: worst severity warning (0 critical, 1 warning, 0 info)
   [warning] Data is stale: the latest reported month is 2026-06, 5 months before the as-of month 2026-11 (allowed lag: 2 months). All figures for this company describe 2026-06.
4. Northwind Dental Partners: no flags
```

Excerpt from `out/monitoring_report.md` (amounts in USD thousands):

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
| Cash runway | Cash / average EBITDA loss over the last three months; only when that average is negative |

### Flags

| Code | Severity | Fires when | Default |
| --- | --- | --- | --- |
| `covenant_breach` | critical | A covenant test fails | n/a |
| `cash_runway` | critical | Loss-making and runway under N months | 6 months |
| `covenant_headroom` | warning | A passing covenant has headroom under X% | 15% |
| `ebitda_below_budget` | warning | EBITDA more than X% under budget for N consecutive months ending with the latest | 10%, 3 months |
| `margin_compression` | warning | LTM EBITDA margin down more than X points on the prior-year LTM | 2 points |
| `stale_data` | warning | Latest month is more than N months before the as-of month | 2 months |
| `no_budget` | info | No budget file for the company | n/a |

Thresholds are set under `defaults.thresholds` in `portfolio.yaml` and can be
overridden per company. Companies are ranked by critical, then warning, then
info counts, so one critical flag outranks any number of warnings.

## Part 2: LBO model

### Sample output

From `pe-monitor lbo examples/deal.yaml` (amounts in USD millions):

```text
Project Lighthouse - Halcyon Packaging Co. (fictional)
Entry EV 800.0 (10.0x EBITDA of 80.0); total uses 837.0
Debt 440.0 (5.5x EBITDA), sponsor equity 397.0 (47.4% of sources)
Exit year 5: EV 1,133.7, net debt 245.0, equity 888.7
MOIC 2.24x   IRR 17.5%
Value creation: ebitda growth 333.7, multiple expansion 0.0, net debt reduction 185.0, fees paid at close -27.0, total equity gain 491.7

IRR, entry multiple (rows) x exit multiple (columns)
Entry multiple \ Exit multiple   9.0x   9.5x  10.0x  10.5x  11.0x
                          9.0x  19.7%  21.4%  23.0%  24.6%  26.0%
                          9.5x  16.8%  18.5%  20.1%  21.6%  23.0%
                         10.0x  14.3%  15.9%  17.5%  19.0%  20.3%
                         10.5x  12.1%  13.7%  15.2%  16.6%  18.0%
                         11.0x  10.1%  11.7%  13.2%  14.6%  15.9%
```

The Markdown report adds the full projection, the schedule for each tranche,
leverage by year, the MOIC grids and a second sensitivity (revenue growth
against exit multiple). Sources and uses, and the Term Loan B rows of the
debt schedule, from that report:

| Sources | Amount | % of total | Uses | Amount |
| --- | ---: | ---: | --- | ---: |
| Term Loan B | 320.0 | 38.2% | Purchase enterprise value | 800.0 |
| Senior Notes | 120.0 | 14.3% | Transaction fees | 16.0 |
| Sponsor equity | 397.0 | 47.4% | Financing fees | 11.0 |
|  |  |  | Cash to balance sheet | 10.0 |
| **Total sources** | 837.0 | 100.0% | **Total uses** | 837.0 |

| Term Loan B (8.50%) | Year 1 | Year 2 | Year 3 | Year 4 | Year 5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Opening | 320.0 | 296.5 | 266.6 | 229.7 | 185.4 |
| Interest (on opening) | 27.2 | 25.2 | 22.7 | 19.5 | 15.8 |
| Mandatory amortisation | -3.2 | -3.2 | -3.2 | -3.2 | -3.2 |
| Cash sweep | -20.3 | -26.7 | -33.7 | -41.1 | -47.2 |
| Closing | 296.5 | 266.6 | 229.7 | 185.4 | 135.0 |

### Modelling conventions

- **Periods and timing.** Annual. The deal closes at time 0; operating cash
  flows, debt service and the exit all fall at year ends. The sponsor has two
  cash flows: equity in at time 0 and proceeds out at the end of the final
  year. No interim dividends.
- **Purchase price.** Entry EV = LTM EBITDA x entry multiple, on a cash-free,
  debt-free basis. Minimum cash is funded at close as a use of funds.
- **Fees.** Transaction fees are a percentage of EV and financing fees a
  percentage of debt raised. Both are paid at close and not capitalised.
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
- **Cash sweep.** Excess cash = opening cash + free cash flow - mandatory
  amortisation - minimum cash. `cash_sweep_pct` of it (default 100%) prepays
  tranches marked `cash_sweep: true` in seniority order, each fully repaid
  before the next receives anything. A balance never goes below zero; cash
  that cannot be swept accumulates on the balance sheet.
- **Free cash flow.** Net income + D&A - capex - change in NWC, where the NWC
  investment is a percentage of the change in revenue.
- **Tax.** `tax_rate` x pre-tax profit when positive, otherwise zero. Interest
  is deductible in full; losses are not carried forward.
- **Exit.** Exit EV = final-year EBITDA x exit multiple, with no exit costs.
  Exit equity = EV - debt + cash. Sponsor proceeds are floored at zero.
- **Returns.** MOIC = proceeds / equity invested. IRR solves NPV = 0 with a
  sign-change scan and bisection over -99% to +100,000% a year. It returns no
  result when the flows never change sign; if several rates solve the
  equation the one nearest zero is used; a wiped-out sponsor is shown as -100%.
- **Value-creation bridge.** EBITDA growth = change in EBITDA x entry
  multiple. Multiple expansion = change in multiple x exit EBITDA. Net debt
  reduction = net debt at close - net debt at exit. Fees paid at close appear
  as a fourth, negative item, because they were funded with equity and bought
  no enterprise value. The four items sum to exit equity minus equity
  invested; with no fees the first three do.
- **Numbers.** Binary floats summed with `math.fsum`, never rounded until a
  figure is formatted for a report. The JSON output is unrounded.

## Tests

`pytest` runs 210 tests in about a second and needs only PyYAML and pytest.
The finance tests are hand-calculated cases rather than snapshots, for example:

- An all-equity deal with flat EBITDA bought and sold at the same multiple
  returns MOIC = 1 + cumulative cash build / equity.
- Doubling equity in five years gives an IRR of 14.87%.
- A two-tranche schedule is checked year by year against figures worked out
  in the test's comments (interest on opening balances, sweep to the senior
  tranche first, spill-over to the junior tranche once it is repaid).
- Sources equal uses; no debt balance, repayment or sweep is ever negative;
  the bridge sums to the total gain in six scenarios including an underwater
  exit; the centre cell of each sensitivity table equals the base case exactly.
- LTM, YTD and year-over-year across calendar and fiscal year boundaries.
- Every flag rule firing and not firing, every validation error, and the CLI
  exit codes.

The example deal's result was also reproduced with a separate throwaway
script that does not import the package.

## Layout

```text
src/pe_monitor/
  cli.py  periods.py  formatting.py  serialise.py  errors.py
  monitoring/  loader.py  metrics.py  flags.py  rollup.py  pipeline.py  report.py
  lbo/         loader.py  models.py  engine.py  irr.py  returns.py
               sensitivity.py  model.py  report.py
tests/       one file per area, hand-calculated cases
examples/    fictional portfolio (4 companies, 24 months each) and deal
             generate_examples.py rebuilds the CSV files deterministically
docs/SPEC.md what the project covers and what it leaves out
```

## Not built yet / simplifications

Monitoring:

- Covenants use reported LTM EBITDA and are tested monthly. Real credit
  agreements define adjusted EBITDA, test quarterly and allow equity cures.
- Cash runway uses EBITDA as the burn rate and ignores capex, interest, tax
  and working capital, so it overstates runway.
- No data collection workflow, no valuation marks, no fund-level IRR, no
  charts, no LP report templates, no currency conversion.
- The roll-up adds each company's latest LTM even when companies report
  through different months; the report says so, and the stale-data flag
  marks the laggards.
- A budget must cover every month of actuals; rolling forecasts and
  re-budgets are not modelled.

LBO:

- Annual periods only; no mid-year convention or stub periods.
- No revolver. If cash flow cannot cover mandatory amortisation, cash goes
  below the minimum and the report carries a warning.
- No PIK or floating-rate debt, no interest income on cash, no OID or
  prepayment premiums, and fees are not capitalised and amortised.
- No management rollover, option pool, preferred equity or dividend recaps.
- No tax loss carry-forwards or limits on interest deductibility.
- No balance sheet: working capital is modelled only through its change, so
  there is no three-statement check.
- One operating case per file; no scenario manager.

## Licence

MIT. See `LICENSE`.
