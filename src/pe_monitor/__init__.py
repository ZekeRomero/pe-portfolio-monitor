"""Private-equity toolkit: portfolio-company monitoring and an LBO returns model.

Numeric convention
------------------
All arithmetic uses binary floats. Inputs are management-accounts figures
that are themselves rounded, the IRR is a root of a polynomial (irrational in
general, so ``Decimal`` would not make it exact), and no ledger-grade
reconciliation is performed. To keep float error out of the results the code
sums with :func:`math.fsum`, compares with explicit tolerances, and never
rounds an intermediate value: rounding happens only when a number is
formatted for a report (see :mod:`pe_monitor.formatting`).
"""

__version__ = "0.1.0"
