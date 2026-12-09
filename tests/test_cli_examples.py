"""CLI behaviour, and the shipped examples as a regression check."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from pe_monitor.cli import main
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo.model import run_lbo
from pe_monitor.monitoring.pipeline import run_monitoring

EXAMPLES = Path(__file__).parent.parent / "examples"


def test_monitor_writes_reports_and_returns_zero(data_dir, tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["monitor", str(data_dir), "-o", str(out)]) == 0
    assert (out / "monitoring_report.md").read_text().startswith("# Portfolio monitoring report")
    assert json.loads((out / "monitoring_report.json").read_text())["fund"] == "Test Fund"
    assert "Test Fund: 1 companies, as of 2025-01" in capsys.readouterr().out


def test_monitor_as_of_option_overrides_the_file(data_dir, tmp_path):
    assert main(["monitor", str(data_dir), "-o", str(tmp_path / "o"), "--as-of", "2025-09"]) == 0
    data = json.loads((tmp_path / "o" / "monitoring_report.json").read_text())
    assert data["as_of"] == "2025-09"
    assert "stale_data" in [flag["code"] for flag in data["companies"][0]["flags"]]


def test_monitor_invalid_input_exits_2_with_a_message(data_dir, tmp_path, capsys):
    (data_dir / "actuals" / "ghost.csv").write_text("period\n")
    assert main(["monitor", str(data_dir), "-o", str(tmp_path / "out")]) == 2
    assert "error: unknown company in actuals/: ghost" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_monitor_bad_as_of_and_missing_folder_exit_2(data_dir, tmp_path):
    assert main(["monitor", str(data_dir), "-o", str(tmp_path), "--as-of", "soon"]) == 2
    assert main(["monitor", str(tmp_path / "missing"), "-o", str(tmp_path)]) == 2


def test_lbo_prints_summary_without_writing_by_default(deal_file, capsys):
    assert main(["lbo", str(deal_file)]) == 0
    output = capsys.readouterr().out
    assert "MOIC" in output and "Wrote" not in output


def test_lbo_writes_reports_when_asked(deal_file, tmp_path):
    out = tmp_path / "out"
    assert main(["lbo", str(deal_file), "-o", str(out)]) == 0
    data = json.loads((out / "lbo_report.json").read_text())
    assert data["sources_and_uses"]["sponsor_equity"] == 300.0
    assert (out / "lbo_report.md").exists()


def test_lbo_invalid_input_exits_2(deal_file, tmp_path, capsys):
    deal_file.write_text(deal_file.read_text().replace("ltm_ebitda: 100", "ltm_ebitda: -1"))
    assert main(["lbo", str(deal_file)]) == 2
    assert "error: entry ltm_ebitda must be positive" in capsys.readouterr().err
    assert main(["lbo", str(tmp_path / "missing.yaml")]) == 2


def test_usage_errors_exit_2():
    for argv in ([], ["monitor"], ["frobnicate"]):
        with pytest.raises(SystemExit) as excinfo:
            main(argv)
        assert excinfo.value.code == 2


def test_example_portfolio_tells_the_intended_stories():
    result = run_monitoring(EXAMPLES / "portfolio")
    flags = {item.company.id: [flag.code for flag in item.flags] for item in result.companies}
    assert flags == {
        "northwind_dental": [],
        "fernhollow_logistics": ["covenant_headroom", "ebitda_below_budget", "margin_compression"],
        "quillfeather_software": ["cash_runway", "no_budget"],
        "saltmarsh_brewing": ["stale_data"],
    }
    assert all(item.metrics.months_of_data == 24 for item in result.companies)
    assert result.rollup.ranking[0].company_id == "quillfeather_software"


def test_example_deal_base_case():
    result = run_lbo(load_deal(EXAMPLES / "deal.yaml"))
    funding = result.sources_and_uses
    assert funding.sponsor_equity == pytest.approx(397.0)
    assert funding.total_sources == pytest.approx(funding.total_uses)
    # Year 1 by hand: EBITDA 86.92, D&A 14.84, interest 40.4 on the term debt plus
    # the 0.30 undrawn fee (0.5% of the 60 revolver), tax 7.845, FCF 23.255.
    assert result.years[0].interest == pytest.approx(40.70)
    assert result.years[0].free_cash_flow == pytest.approx(23.255)
    assert result.returns.moic == pytest.approx(2.2354, abs=1e-4)
    assert result.returns.irr == pytest.approx(0.1745, abs=1e-4)
    assert result.returns.breakeven_exit_multiple == pytest.approx(5.6741, abs=1e-4)
    assert all(year.revolver.closing == 0.0 for year in result.years)  # never drawn
    assert result.warnings == ()


def test_example_deal_without_its_revolver_matches_the_original_base_case():
    # The figures the example produced before it had a revolver. The only
    # difference in the shipped file is the undrawn fee.
    result = run_lbo(replace(load_deal(EXAMPLES / "deal.yaml"), revolver=None))
    # Year 1 by hand: EBITDA 86.92, D&A 14.84, interest 40.4, tax 7.92, FCF 23.48.
    assert result.years[0].free_cash_flow == pytest.approx(23.48)
    assert result.returns.moic == pytest.approx(2.2386, abs=1e-4)
    assert result.returns.irr == pytest.approx(0.1749, abs=1e-4)
    assert result.warnings == ()


def test_example_deal_near_total_loss_has_an_irr():
    # Reviewer's case: one-year hold sold at 4.70x leaves the sponsor about half a
    # percent of its money. That is an IRR just above -100%, not "n/a".
    deal = replace(load_deal(EXAMPLES / "deal.yaml"), holding_period=1, exit_multiple=4.70)
    returns = run_lbo(deal).returns
    assert 0 < returns.moic < 0.01
    assert returns.irr == pytest.approx(returns.moic - 1)


def test_as_of_makes_the_example_report_point_in_time(tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["monitor", str(EXAMPLES / "portfolio"), "-o", str(out),
                 "--as-of", "2025-12"]) == 0
    data = json.loads((out / "monitoring_report.json").read_text())
    assert all(item["metrics"]["period"] <= "2025-12" for item in data["companies"])
    assert "after 2025-12" in capsys.readouterr().out
