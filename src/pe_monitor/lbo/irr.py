"""Internal rate of return.

IRR is the rate ``r`` at which the net present value of the cash flows is
zero: ``sum(cf_t / (1 + r) ** t) = 0`` with ``cf_0`` at time zero and one
period between flows.

* With exactly two non-zero flows of opposite sign there is a closed form,
  ``(-later / earlier) ** (1 / periods) - 1``, and it is used directly. That
  is the case for the LBO sponsor (equity in, proceeds out), so the model's
  IRR never depends on a search range or a tolerance.
* Otherwise there is no closed form, so the function scans a grid of growth
  factors ``1 + r`` for sign changes and bisects. Bisection was chosen over
  Newton's method because it cannot diverge or jump to a root on the far side
  of a turning point; with a bracket in hand it always converges.
* A sign-change scan alone misses a *tangent* (double) root, where NPV touches
  zero without crossing it. So the scan also looks for local minima of
  ``|NPV|`` between grid points, refines each one, and accepts it as a root
  when NPV there is zero to within a relative tolerance.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

#: Numerical search range for ``1 + r``: a rate from -99.9999999999% to
#: +100,000% a period. The lower bound is a factor of 1e-12 rather than 0
#: because the grid is logarithmic; nothing an investor would distinguish from
#: a total loss lies below it.
_MIN_GROWTH_FACTOR = 1e-12
_MAX_GROWTH_FACTOR = 1001.0
_GRID_POINTS = 2400
_BISECTION_STEPS = 200
_MINIMISATION_STEPS = 120
#: A minimum of |NPV| counts as a root when it is below this fraction of the
#: sum of the absolute discounted flows at that rate. Golden-section search
#: locates a double root to about 1e-8, where NPV is around 1e-16 of that sum,
#: so 1e-9 leaves a wide margin for float noise while still rejecting curves
#: that merely pass close to zero.
TANGENT_TOLERANCE = 1e-9
_GOLDEN = (math.sqrt(5) - 1) / 2


def npv(rate: float, cash_flows: Sequence[float]) -> float:
    """Net present value at ``rate``; the first flow is undiscounted (time 0)."""
    return math.fsum(flow / (1 + rate) ** t for t, flow in enumerate(cash_flows))


def _npv_sign_basis(growth_factor: float, cash_flows: Sequence[float]) -> float:
    """A quantity with the same sign as NPV at ``1 + r = growth_factor``.

    For factors below 1 the discounted terms explode (dividing by a small
    number raised to a power), so NPV is multiplied through by
    ``growth_factor ** n``, which is positive and so leaves the sign and the
    roots unchanged while keeping every term bounded.
    """
    last = len(cash_flows) - 1
    if growth_factor >= 1:
        return npv(growth_factor - 1, cash_flows)
    return math.fsum(flow * growth_factor ** (last - t) for t, flow in enumerate(cash_flows))


def _basis_scale(growth_factor: float, cash_flows: Sequence[float]) -> float:
    """Sum of the absolute terms of :func:`_npv_sign_basis`: its natural size."""
    return _npv_sign_basis(growth_factor, [abs(flow) for flow in cash_flows])


def _bisect(low: float, high: float, cash_flows: Sequence[float]) -> float:
    """Root of the sign basis inside ``[low, high]``, which must bracket a sign change."""
    value_low = _npv_sign_basis(low, cash_flows)
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2
        value_middle = _npv_sign_basis(middle, cash_flows)
        if value_middle == 0 or middle in (low, high):
            return middle
        if (value_middle > 0) == (value_low > 0):
            low, value_low = middle, value_middle
        else:
            high = middle
    return (low + high) / 2


def _tangent_root(low: float, high: float, cash_flows: Sequence[float]) -> float | None:
    """The point in ``[low, high]`` where NPV touches zero without crossing, if any.

    Golden-section search for the minimum of ``|basis|``. The interval comes
    from three neighbouring grid points whose middle value is the smallest, so
    it holds a local minimum. The minimum is a root only if the basis there is
    within :data:`TANGENT_TOLERANCE` of zero relative to its scale.
    """

    def distance(factor: float) -> float:
        return abs(_npv_sign_basis(factor, cash_flows))

    inner_low = high - _GOLDEN * (high - low)
    inner_high = low + _GOLDEN * (high - low)
    value_low, value_high = distance(inner_low), distance(inner_high)
    for _ in range(_MINIMISATION_STEPS):
        if value_low <= value_high:
            high, inner_high, value_high = inner_high, inner_low, value_low
            inner_low = high - _GOLDEN * (high - low)
            value_low = distance(inner_low)
        else:
            low, inner_low, value_low = inner_low, inner_high, value_high
            inner_high = low + _GOLDEN * (high - low)
            value_high = distance(inner_high)
    best = (low + high) / 2
    if distance(best) <= TANGENT_TOLERANCE * _basis_scale(best, cash_flows):
        return best
    return None


def _two_flow_irr(cash_flows: Sequence[float]) -> float | None:
    """Closed form when exactly two flows are non-zero, else ``None``."""
    nonzero = [(t, flow) for t, flow in enumerate(cash_flows) if flow != 0]
    if len(nonzero) != 2:
        return None
    (first_time, first), (second_time, second) = nonzero
    return (-second / first) ** (1 / (second_time - first_time)) - 1


def irr(cash_flows: Sequence[float]) -> float | None:
    """Periodic IRR of ``cash_flows``, or ``None`` when there is none to report.

    ``None`` is returned in exactly two situations:

    1. The flows are not a mix of outflows and inflows (all one sign, all
       zero, or fewer than two of them): no rate can make NPV zero.
    2. There are three or more non-zero flows and NPV neither changes sign
       nor touches zero (within :data:`TANGENT_TOLERANCE`) for any rate
       between -99.9999999999% and +100,000% a period. Either the equation
       has no real solution or its solutions are outside that range.

    Two non-zero flows of opposite sign always have a result, from the closed
    form, however extreme. If several rates solve the equation (possible when
    the flows change sign more than once) the one closest to zero is returned,
    being the only one a reader would recognise as a return.
    """
    if not any(flow > 0 for flow in cash_flows) or not any(flow < 0 for flow in cash_flows):
        return None
    closed_form = _two_flow_irr(cash_flows)
    if closed_form is not None:
        return closed_form

    log_low, log_high = math.log(_MIN_GROWTH_FACTOR), math.log(_MAX_GROWTH_FACTOR)
    grid = [
        math.exp(log_low + (log_high - log_low) * i / (_GRID_POINTS - 1))
        for i in range(_GRID_POINTS)
    ]
    values = [_npv_sign_basis(factor, cash_flows) for factor in grid]

    roots = []
    for i in range(_GRID_POINTS - 1):
        if values[i] == 0:
            roots.append(grid[i])
        elif (values[i] > 0) != (values[i + 1] > 0) and values[i + 1] != 0:
            roots.append(_bisect(grid[i], grid[i + 1], cash_flows))
    if values[-1] == 0:
        roots.append(grid[-1])

    for i in range(1, _GRID_POINTS - 1):
        before, here, after = values[i - 1], values[i], values[i + 1]
        same_sign = (before > 0) == (here > 0) == (after > 0) and 0 not in (before, here, after)
        if same_sign and abs(here) <= abs(before) and abs(here) <= abs(after):
            touching = _tangent_root(grid[i - 1], grid[i + 1], cash_flows)
            if touching is not None:
                roots.append(touching)

    if not roots:
        return None
    return min((factor - 1 for factor in roots), key=abs)
