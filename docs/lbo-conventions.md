# LBO model: conventions and the IRR function

Reference for `pe_monitor.lbo`. The README has the overview and sample output.

## Modelling conventions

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

## The general IRR function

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
