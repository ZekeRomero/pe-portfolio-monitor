"""Regenerate the fictional example portfolio.

Every company, figure and KPI written by this script is invented. The series
are built from simple formulas (trend, a seasonal sine wave and a small fixed
wobble) rather than random numbers, so running the script always reproduces
the files checked in under ``examples/portfolio``.

Usage: python examples/generate_examples.py
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

PORTFOLIO_DIR = Path(__file__).parent / "portfolio"
MONTHS = 24


def periods(first_year: int, first_month: int) -> list[str]:
    """``MONTHS`` consecutive YYYY-MM labels starting at the given month."""
    labels = []
    for i in range(MONTHS):
        year, month_index = divmod(first_year * 12 + first_month - 1 + i, 12)
        labels.append(f"{year:04d}-{month_index + 1:02d}")
    return labels


def seasonal(i: int, amplitude: float) -> float:
    """Annual sine wave plus a small deterministic wobble standing in for noise."""
    return 1 + amplitude * math.sin(2 * math.pi * i / 12) + 0.008 * math.sin(i * 2.3)


def write_csv(folder: str, company_id: str, header: list[str], rows: list[list[object]]) -> None:
    path = PORTFOLIO_DIR / folder / f"{company_id}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def northwind_dental() -> None:
    """Healthy: steady growth, slightly ahead of budget, comfortable covenants."""
    labels = periods(2024, 11)
    actuals, budget = [], []
    cash, debt = 5200.0, 43000.0
    for i, label in enumerate(labels):
        plan_revenue = 4000 * 1.007**i * (1 + 0.03 * math.sin(2 * math.pi * i / 12))
        revenue = plan_revenue * (1.015 + 0.008 * math.sin(i * 2.3))
        ebitda = revenue * (0.215 + 0.0006 * i)
        plan_ebitda = plan_revenue * (0.212 + 0.0005 * i)
        debt -= 110
        interest = debt * 0.09 / 12
        cash += ebitda * 0.45 - interest - 110
        actuals.append(
            [label, round(revenue), round(ebitda), round(cash), round(debt), 310 + i * 2,
             round(interest), 18400 + i * 160]
        )
        budget.append([label, round(plan_revenue), round(plan_ebitda), 18400 + i * 150])
    header = ["period", "revenue", "ebitda", "cash", "total_debt", "headcount",
              "interest_expense", "active_patients"]
    write_csv("actuals", "northwind_dental", header, actuals)
    write_csv("budget", "northwind_dental", ["period", "revenue", "ebitda", "active_patients"],
              budget)


def fernhollow_logistics() -> None:
    """Close to covenant: flat revenue, margin sliding, budget missed since spring."""
    labels = periods(2024, 11)
    actuals, budget = [], []
    cash, debt = 3900.0, 46500.0
    for i, label in enumerate(labels):
        plan_revenue = 7400 * 1.004**i * (1 + 0.04 * math.sin(2 * math.pi * (i + 2) / 12))
        revenue = plan_revenue * (1 - 0.001 * i) * (1 + 0.008 * math.sin(i * 2.3))
        # Gentle drift for fifteen months, then a sharper slide.
        margin = 0.142 - 0.0004 * i - 0.0025 * max(0, i - 15)
        ebitda = revenue * margin
        plan_ebitda = plan_revenue * 0.142
        interest = debt * 0.10 / 12
        cash += ebitda * 0.5 - interest - 60
        actuals.append(
            [label, round(revenue), round(ebitda), round(cash), round(debt), 540 - i,
             round(interest), round(96.5 - 0.18 * i, 1)]
        )
        budget.append([label, round(plan_revenue), round(plan_ebitda), 96.0])
    header = ["period", "revenue", "ebitda", "cash", "total_debt", "headcount",
              "interest_expense", "on_time_delivery_pct"]
    write_csv("actuals", "fernhollow_logistics", header, actuals)
    write_csv("budget", "fernhollow_logistics",
              ["period", "revenue", "ebitda", "on_time_delivery_pct"], budget)


def quillfeather_software() -> None:
    """No budget file; growing but loss-making with a short cash runway."""
    labels = periods(2024, 11)
    actuals = []
    cash = 12350.0
    for i, label in enumerate(labels):
        revenue = 900 * 1.028**i * (1 + 0.008 * math.sin(i * 2.3))
        ebitda = -(455 - 4.5 * i) * (1 + 0.03 * math.sin(i * 1.7))
        cash += ebitda - 35
        actuals.append(
            [label, round(revenue), round(ebitda), round(cash), 0, 96 + i * 2,
             round(revenue * 12)]
        )
    header = ["period", "revenue", "ebitda", "cash", "total_debt", "headcount", "arr"]
    write_csv("actuals", "quillfeather_software", header, actuals)


def saltmarsh_brewing() -> None:
    """Stale: figures are sound but reporting stopped in June 2026."""
    labels = periods(2024, 7)
    actuals, budget = [], []
    cash, debt = 2600.0, 14500.0
    for i, label in enumerate(labels):
        plan_revenue = 2100 * 1.005**i * (1 + 0.12 * math.sin(2 * math.pi * i / 12))
        revenue = plan_revenue * (0.99 + 0.008 * math.sin(i * 2.3))
        ebitda = revenue * 0.185
        plan_ebitda = plan_revenue * 0.185
        debt -= 50
        cash += ebitda * 0.4 - debt * 0.085 / 12 - 50
        actuals.append(
            [label, round(revenue), round(ebitda), round(cash), round(debt), 148 + i // 3,
             round(revenue / 0.31)]
        )
        budget.append([label, round(plan_revenue), round(plan_ebitda)])
    header = ["period", "revenue", "ebitda", "cash", "total_debt", "headcount", "barrels_sold"]
    write_csv("actuals", "saltmarsh_brewing", header, actuals)
    write_csv("budget", "saltmarsh_brewing", ["period", "revenue", "ebitda"], budget)


def main() -> None:
    northwind_dental()
    fernhollow_logistics()
    quillfeather_software()
    saltmarsh_brewing()
    print(f"Wrote example CSV files under {PORTFOLIO_DIR}")


if __name__ == "__main__":
    main()
