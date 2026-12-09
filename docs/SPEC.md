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
| Credit metrics | LTM revenue and EBITDA, margin, net debt, net leverage, maximum-leverage and minimum-interest-cover tests with headroom (and an annualised, indicative figure when there are under twelve months), cash runway when cash is falling or EBITDA shows a burn. |
| Point-in-time reports | An as-of month that cuts off later rows of actuals and budget, so a past report can be re-run from today's files. |
| Exceptions | Six flag rules producing eight flag codes, each with a severity, a plain-English reason and thresholds set per portfolio or per company. |
| Roll-up | Totals at 100%, ownership-weighted totals, flag counts by severity, companies ranked by where to look first. |
| Reporting | One Markdown report and one JSON file with the same data. |
| Deal modelling | Sources and uses, annual projection, per-tranche debt schedule with cash sweep, an optional revolver that funds cash shortfalls, exit value, IRR, MOIC, break-even exit multiple, two sensitivity grids, a five-part value-creation bridge. |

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
  agreement and have to be read, not assumed. With under twelve months of
  data there is no LTM figure, so the covenant is reported as not tested,
  with a warning flag and an annualised figure that is labelled indicative.
- **A portfolio LTM at one date.** The roll-up sums each company's own last
  twelve months, which can end in different months.
- **Restatements and reporting dates.** The as-of month cuts data by the
  month it describes. The files hold one version of each month, so a report
  "as of" last December uses today's version of last December's numbers.
- **Currency conversion and fiscal calendars other than whole months.**
- **In the LBO:** quarterly periods, average-balance interest, PIK interest,
  floating rates, capitalised fees, loss carry-forwards (NOLs), any cap on
  interest deductibility, a management pool or rollover, dividend recaps,
  exit costs, and for the revolver a borrowing base, clean-down or maturity.
  Each is a real feature of real models; each was left out so that every
  number in the output can be checked by hand, which is the point of the
  test suite. The README lists the conventions that were chosen instead and,
  under "simplifications", which way each one moves the result.

## Design decisions

- **Missing is `None`, never zero.** A metric that cannot be computed (LTM
  with ten months of data, leverage on negative EBITDA) is reported as n/a.
- **Strict input.** A gap in the months is an error, not something to
  interpolate, because every LTM and year-over-year figure depends on position.
- **Floats, rounded only on output.** See the package docstring for why
  `Decimal` was not used.
- **Opening-balance interest** in the LBO, for term debt, the drawn revolver
  and the undrawn fee, so the model has no circular reference and needs no
  iteration. The cost is a slightly lower IRR than an average-balance model
  gives, because interest is charged on debt that was repaid during the year.
- **No negative cash.** A year that would end below minimum cash draws the
  revolver; with the revolver exhausted or absent, the minimum-cash buffer is
  used and the report warns; if cash would still go below zero the model
  stops with a "funding shortfall" error instead of producing returns that
  assume a free overdraft. Each of these messages names its cause from the
  year's own figures (negative free cash flow, amortisation that cash flow
  does not cover, or both).
- **IRR without a search where possible.** The sponsor has two cash flows, so
  IRR = MOIC ^ (1 / years) - 1 exactly. It is -100% only when proceeds are
  exactly zero; a near-total loss shows its own rate. The general solver
  (`lbo/irr.py`) uses the same closed form for any two non-zero flows and
  otherwise scans rates from just above -100% to +100,000% for sign changes
  and for double roots. It gives no result only when the flows are not a mix
  of inflows and outflows, or when three or more flows have no rate in that
  range at which NPV crosses or touches zero.
- **Bridge cross terms go to the later driver.** Revenue growth is valued at
  the entry margin and entry multiple, margin expansion on exit revenue at
  the entry multiple, multiple expansion on exit EBITDA. The pieces then sum
  to the gain with no residual. Shares of the gain are not printed when the
  gain is negative or under 1% of the equity invested.
- **"As of" is a cut-off.** Rows after the as-of month are dropped before any
  metric is computed and the report lists what was dropped.
- **Runway names its measure.** The burn rate is the recent fall in cash if
  cash is falling; otherwise one twelfth of a negative LTM EBITDA; otherwise,
  with under twelve months of data, a negative three-month average EBITDA.
  A profitable LTM with a few bad months is not a burn. The flag says which
  measure it used.
- **An untestable covenant is flagged, not skipped.**
- **Headroom defined once**: the percentage LTM EBITDA can fall before a
  covenant is breached, for both the leverage and the interest-cover test.
