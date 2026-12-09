import pytest

from pe_monitor.errors import InputError
from pe_monitor.formatting import fmt_multiple, fmt_number, fmt_pct, md_table
from pe_monitor.periods import Period, fiscal_year_start


def test_parse_and_str_round_trip():
    assert str(Period.parse("2025-03")) == "2025-03"


@pytest.mark.parametrize("text", ["2025-13", "2025-00", "2025/03", "03-2025", "2025-3", ""])
def test_parse_rejects_bad_periods(text):
    with pytest.raises(InputError):
        Period.parse(text)


def test_shift_crosses_year_boundaries_both_ways():
    assert Period(2025, 11).shift(3) == Period(2026, 2)
    assert Period(2025, 2).shift(-3) == Period(2024, 11)
    assert Period(2025, 1).shift(-12) == Period(2024, 1)


def test_months_since_across_years():
    assert Period(2026, 2).months_since(Period(2024, 11)) == 15
    assert Period(2024, 11).months_since(Period(2026, 2)) == -15


def test_periods_sort_chronologically():
    assert sorted([Period(2025, 1), Period(2024, 12)]) == [Period(2024, 12), Period(2025, 1)]


def test_fiscal_year_start_calendar_and_april_year():
    assert fiscal_year_start(Period(2025, 6), 1) == Period(2025, 1)
    assert fiscal_year_start(Period(2025, 6), 4) == Period(2025, 4)
    # February belongs to the fiscal year that opened the previous April.
    assert fiscal_year_start(Period(2025, 2), 4) == Period(2024, 4)


def test_formatting_rounds_only_for_display():
    assert fmt_number(1234.567) == "1,234.6"
    assert fmt_number(None) == "n/a"
    assert fmt_number(-0.04) == "0.0"  # no "-0.0"
    assert fmt_pct(0.1487) == "14.9%"
    assert fmt_pct(0.05, signed=True) == "+5.0%"
    assert fmt_pct(-0.05, signed=True) == "-5.0%"
    assert fmt_pct(None) == "n/a"
    assert fmt_multiple(4.256) == "4.26x"


def test_md_table_alignment():
    table = md_table(["Name", "Value"], [["a", "1"]])
    assert table.splitlines() == ["| Name | Value |", "| --- | ---: |", "| a | 1 |"]
