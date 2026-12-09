# Spec: pe-portfolio-monitor

Independent educational project. It is not affiliated with, endorsed by or
derived from any commercial product. The description of the product category
below is my own summary of public vendor pages and public LBO tutorials.

## The two problems

**Portfolio monitoring.** After a fund buys a company, someone has to collect
its monthly numbers, line them up against the budget and last year, check them
against the loan covenants and tell the deal team which companies need a call.
Commercial monitoring platforms for private-markets investors describe roughly
the same loop in public: collect financials and operating KPIs from portfolio
companies, standardise them, show trends and dashboards, test covenants, roll
the data up to fund level, and feed valuations and investor (LP) reporting.

**LBO returns.** Before the fund buys, an associate builds a leveraged-buyout
model: how the purchase is funded, how the company's cash flow pays down the
debt, what the equity is worth at exit, and how sensitive the return is to the
price paid and the price received.

## What this project implements

| Category feature | Here |
| --- | --- |
| KPI collection | One CSV per company per month-set, plus `portfolio.yaml`. Standard columns and any number of company-specific KPI columns. |
| Data validation | Missing months, duplicate periods, non-numeric cells, budget not covering actuals, files for unknown companies. All fail with a message naming the file and line. |
| Actual vs budget vs prior year | Month and fiscal-year-to-date variance (absolute and %), month and LTM year-over-year growth. |
| Credit metrics | LTM revenue and EBITDA, margin, net debt, net leverage, maximum-leverage and minimum-interest-cover tests with headroom, cash runway for loss-making companies. |
| Exceptions | Six flag rules with severity, a plain-English reason and thresholds set per portfolio or per company. |
| Roll-up | Totals at 100%, ownership-weighted totals, flag counts by severity, companies ranked by where to look first. |
| Reporting | One Markdown report and one JSON file with the same data. |
| Deal modelling | Sources and uses, annual projection, per-tranche debt schedule with cash sweep, exit value, IRR, MOIC, two sensitivity grids, value-creation bridge. |

## What it leaves out, and why

- **Data collection workflow** (portals, request tracking, spreadsheet or PDF
  ingestion, chasing late submissions). That is most of what the commercial
  products are, and it is integration and workflow work rather than finance
  logic. Here the input is assumed to be a clean CSV; the stale-data flag is
  the only trace of the collection problem.
- **Valuation and fund accounting** (fair-value marks, NAV, fund-level IRR,
  capital calls, waterfalls). These need the fund's own cash-flow ledger and a
  valuation policy; faking them would add tables without adding insight.
- **LP reporting packs and dashboards.** The Markdown report is the output.
  Layout, charts and investor-specific templates are presentation work on top
  of the same numbers, which the JSON file makes available.
- **Database, users, permissions, audit trail.** Files in, files out keeps the
  whole thing inspectable and testable in a second.
- **Agreement-specific covenant definitions** (adjusted EBITDA add-backs,
  equity cures, test dates, springing covenants). Covenants here use reported
  LTM EBITDA and are tested every month. Real definitions differ by credit
  agreement and have to be read, not assumed.
- **Currency conversion and fiscal calendars other than whole months.**
- **In the LBO:** quarterly periods, a revolver, PIK interest, floating rates,
  capitalised fees, loss carry-forwards, management rollover, dividend recaps
  and exit costs. Each is a real feature of real models; each was left out so
  that every number in the output can be checked by hand, which is the point
  of the test suite. The README lists the conventions that were chosen instead.

## Design decisions

- **Missing is `None`, never zero.** A metric that cannot be computed (LTM
  with ten months of data, leverage on negative EBITDA) is reported as n/a.
- **Strict input.** A gap in the months is an error, not something to
  interpolate, because every LTM and year-over-year figure depends on position.
- **Floats, rounded only on output.** See the package docstring for why
  `Decimal` was not used.
- **Opening-balance interest** in the LBO, so the model has no circular
  reference and needs no iteration.
- **Headroom defined once**: the percentage LTM EBITDA can fall before a
  covenant is breached, for both the leverage and the interest-cover test.
