# Limitations and what is not built

Everything listed here is a known simplification or a missing feature, written
down so nobody assumes it exists.

## Monitoring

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

## LBO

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

## Planned, not built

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
