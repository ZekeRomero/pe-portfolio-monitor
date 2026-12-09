"""Internal rate of return, implemented with a bracketing root finder.

IRR is the rate ``r`` at which the net present value of the cash flows is
zero: ``sum(cf_t / (1 + r) ** t) = 0`` with ``cf_0`` at time zero and one
period between flows. There is no closed form in general, so the function
scans for sign changes and bisects. Bisection was chosen over Newton's method
because it cannot diverge or jump to a root on the far side of a turning
point; with a bracket in hand it always converges.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

#: Search range for the rate: -99% to +100,000% a period.
_MIN_GROWTH_FACTOR = 0.01
_MAX_GROWTH_FACTOR = 1001.0
_GRID_POINTS = 600
_BISECTION_STEPS = 200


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


def irr(cash_flows: Sequence[float]) -> float | None:
    """Periodic IRR of ``cash_flows``, or ``None`` when none exists.

    ``None`` is returned when the flows never change sign (all outflows or
    all inflows have no break-even rate) or when no root lies between -99%
    and +100,000%. If the flows change sign more than once there can be
    several roots; the one closest to zero is returned, being the only one a
    reader would recognise as a return.
    """
    if not any(flow > 0 for flow in cash_flows) or not any(flow < 0 for flow in cash_flows):
        return None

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
    if not roots:
        return None
    return min((factor - 1 for factor in roots), key=abs)
