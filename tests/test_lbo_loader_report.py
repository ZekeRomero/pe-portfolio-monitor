import pytest

from pe_monitor.errors import InputError
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo.model import run_lbo
from pe_monitor.lbo.report import render_markdown, render_summary


def _edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def test_loads_deal_and_resolves_ebitda_multiple(deal_file):
    deal = load_deal(deal_file)
    senior, junior = deal.ordered_tranches
    assert (senior.name, senior.amount, senior.cash_sweep) == ("Senior", 300.0, True)
    # 2.0x EBITDA of 100; cash_sweep defaults to false, amortisation to zero.
    assert (junior.amount, junior.cash_sweep, junior.amortisation_pct) == (200.0, False, 0.0)
    assert deal.revenue_growth == (0.0, 0.0, 0.0)  # scalar applied to every year
    assert deal.holding_period == 3


def test_loaded_deal_reproduces_the_hand_calculation(deal_file):
    _edit(deal_file, "seniority: 2", "seniority: 2\n    cash_sweep: true")
    assert run_lbo(load_deal(deal_file)).returns.exit_equity == pytest.approx(452.26)


def test_year_lists_are_cut_to_the_holding_period(deal_file):
    _edit(deal_file, "revenue_growth: 0.0", "revenue_growth: [0.1, 0.2, 0.3, 0.4, 0.5]")
    assert load_deal(deal_file).revenue_growth == (0.1, 0.2, 0.3)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("ltm_ebitda: 100", "ltm_ebitda: -100", "ltm_ebitda must be positive"),
        ("ltm_ebitda: 100", "ltm_ebitda: lots", "ltm_ebitda must be a number"),
        ("revenue_growth: 0.0", "revenue_growth: [0.05, 0.05]", "revenue_growth: has 2 value"),
        ("entry_multiple: 8", "entry_mutliple: 8", "unknown key"),
        ("  tax_rate: 0.0\n", "", "missing key.*tax_rate"),
        ("holding_period: 3", "holding_period: 2.5", "whole number of years"),
        ("amount: 300", "amount: 300\n    ebitda_multiple: 3", "exactly one of"),
        ("    amount: 300\n", "", "exactly one of"),
        ("cash_sweep: true", "cash_sweep: 1", "cash_sweep must be true or false"),
        ("amount: 300", "amount: 900", "sponsor equity would be"),
        ("seniority: 2", "seniority: 1", "distinct seniority"),
    ],
)
def test_deal_file_errors(deal_file, old, new, message):
    _edit(deal_file, old, new)
    with pytest.raises(InputError, match=message):
        run_lbo(load_deal(deal_file))


def test_empty_tranche_list(deal_file):
    text = deal_file.read_text()
    start, end = text.index("debt:"), text.index("operations:")
    deal_file.write_text(text[:start] + "debt: []\n" + text[end:])
    with pytest.raises(InputError, match="tranche list is empty"):
        load_deal(deal_file)


def test_missing_and_malformed_files(tmp_path):
    with pytest.raises(InputError, match="deal file not found"):
        load_deal(tmp_path / "none.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("entry: [1, 2\n")
    with pytest.raises(InputError, match="invalid YAML"):
        load_deal(bad)
    bad.write_text("- just\n- a list\n")
    with pytest.raises(InputError, match="expected a mapping"):
        load_deal(bad)


def test_markdown_report_sections_and_figures(deal_file):
    markdown = render_markdown(run_lbo(load_deal(deal_file)))
    for heading in ("## Sources and uses", "## Projection", "## Debt schedule", "## Returns",
                    "## Value creation bridge", "## Sensitivities"):
        assert heading in markdown
    assert "| **Total sources** | 800.0 | 100.0% | **Total uses** | 800.0 |" in markdown
    assert "| Interest (on opening) | 30.0 |" in markdown
    assert "not investment advice" in markdown
    assert "## Warnings" not in markdown


def test_summary_shows_returns_and_a_sensitivity_grid(deal_file):
    summary = render_summary(run_lbo(load_deal(deal_file)))
    assert "MOIC" in summary and "IRR" in summary
    assert "7.0x" in summary and "9.0x" in summary  # default +/- 1.0x axis around 8.0x


def test_report_shows_breakeven_exit_multiple_and_five_part_bridge(deal_file):
    result = run_lbo(load_deal(deal_file))
    markdown = render_markdown(result)
    # Fixture deal: equity 300, exit net debt 347.74, EBITDA 100: 647.74 / 100.
    assert "| Break-even exit multiple (1.00x MOIC) | 6.48x |" in markdown
    assert "break-even exit multiple 6.48x" in render_summary(result)
    for label in ("Revenue growth", "Margin expansion", "Multiple expansion",
                  "Net debt reduction", "Fees paid at close", "Total equity gain"):
        assert f"| {label} |" in markdown
    assert "| Value creation | Amount | % of gain |" in markdown
    assert "| Total equity gain | 152.3 | 100.0% |" in markdown


@pytest.mark.parametrize(("exit_multiple", "reason"), [("3", "negative"), ("6.48", "close to zero")])
def test_report_omits_share_of_gain_when_it_would_mislead(deal_file, exit_multiple, reason):
    _edit(deal_file, "exit_multiple: 8", f"exit_multiple: {exit_multiple}")
    markdown = render_markdown(run_lbo(load_deal(deal_file)))
    assert "% of gain" not in markdown
    assert f"not shown because the total equity gain is {reason}" in markdown
    assert "| Total equity gain |" in markdown
