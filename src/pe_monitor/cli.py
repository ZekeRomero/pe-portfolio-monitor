"""Command-line interface: ``pe-monitor monitor``, ``lbo`` and ``fetch-edgar``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from pe_monitor import __version__
from pe_monitor.edgar.build import build_quarterly, write_build
from pe_monitor.edgar.client import (
    COMPANY_FACTS_URL,
    DEFAULT_CACHE_DIR,
    DEFAULT_REQUESTS_PER_SECOND,
    EdgarClient,
    RateLimiter,
    cik_for_ticker,
    user_agent_from_env,
)
from pe_monitor.errors import InputError
from pe_monitor.lbo import report as lbo_report
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo import scenario_report
from pe_monitor.lbo.model import run_lbo
from pe_monitor.lbo.scenarios import has_analysis, run_scenario_analysis
from pe_monitor.monitoring import report as monitoring_report
from pe_monitor.monitoring.pipeline import run_monitoring
from pe_monitor.periods import Period
from pe_monitor.serialise import write_reports

EXIT_OK = 0
EXIT_INVALID_INPUT = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pe-monitor",
        description="Portfolio-company monitoring and an LBO returns model. "
        "Educational tool; not investment advice.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    monitor = commands.add_parser("monitor", help="analyse a folder of monthly or quarterly KPI files")
    monitor.add_argument("data_dir", type=Path, help="folder with portfolio.yaml, actuals/, budget/")
    monitor.add_argument("-o", "--out", type=Path, required=True, help="output folder")
    monitor.add_argument(
        "--as-of",
        metavar="YYYY-MM",
        help="month the report is as of; data for later months is ignored "
        "(default: as_of in portfolio.yaml, else this month)",
    )

    lbo = commands.add_parser("lbo", help="run the LBO model on a deal file")
    lbo.add_argument("deal", type=Path, help="deal YAML file")
    lbo.add_argument("-o", "--out", type=Path, help="output folder (omit to print only)")

    edgar = commands.add_parser(
        "fetch-edgar",
        help="build quarterly actuals for a public company from SEC EDGAR company facts "
        "(never tested against the live service; needs SEC_USER_AGENT for network use)",
    )
    edgar.add_argument("--ticker", required=True, help="exchange ticker, e.g. ABCD")
    edgar.add_argument("--out", type=Path, required=True, help="output folder")
    edgar.add_argument(
        "--company-facts", type=Path,
        help="read a saved companyfacts JSON file instead of calling the SEC",
    )
    edgar.add_argument(
        "--tickers-file", type=Path, help="read a saved company_tickers.json instead of the SEC's"
    )
    edgar.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    edgar.add_argument(
        "--requests-per-second", type=float, default=DEFAULT_REQUESTS_PER_SECOND,
        help="rate limit (the SEC's published ceiling is 10)",
    )
    return parser


def _run_monitor(args: argparse.Namespace) -> None:
    as_of = Period.parse(args.as_of) if args.as_of else None
    result = run_monitoring(args.data_dir, as_of=as_of)
    print(monitoring_report.render_summary(result))
    paths = write_reports(
        args.out, "monitoring_report", monitoring_report.render_markdown(result), result
    )
    print(f"\nWrote {paths[0]} and {paths[1]}")


def _run_lbo(args: argparse.Namespace) -> None:
    deal = load_deal(args.deal)
    result = run_lbo(deal)
    print(lbo_report.render_summary(result))
    analysis = run_scenario_analysis(deal) if has_analysis(deal) else None
    if analysis is not None:
        print(scenario_report.render_summary(analysis))
    if args.out is not None:
        paths = write_reports(args.out, "lbo_report", lbo_report.render_markdown(result), result)
        print(f"\nWrote {paths[0]} and {paths[1]}")
        if analysis is not None:
            paths = write_reports(
                args.out, "lbo_scenarios",
                scenario_report.render_markdown(analysis, deal.name), analysis,
            )
            print(f"Wrote {paths[0]} and {paths[1]}")


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise InputError(f"file not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputError(f"{path.name}: invalid JSON: {exc}") from None


def _run_fetch_edgar(args: argparse.Namespace) -> None:
    """Offline when ``--company-facts`` is given; otherwise the network needs SEC_USER_AGENT."""
    if args.company_facts is not None:
        facts, source = _read_json(args.company_facts), args.company_facts.name
    else:
        client = EdgarClient(
            user_agent_from_env(), args.cache_dir, RateLimiter(args.requests_per_second)
        )
        tickers = (
            _read_json(args.tickers_file) if args.tickers_file is not None
            else client.ticker_map()
        )
        cik, _name = cik_for_ticker(tickers, args.ticker)
        facts, source = client.company_facts(cik), COMPANY_FACTS_URL.format(cik=cik)
    company_id = args.ticker.strip().lower().replace(".", "_").replace("-", "_")
    build = build_quarterly(facts, company_id)
    paths = write_build(build, args.out, source)
    print(
        f"{build.entity_name}: {len(build.rows)} quarters, {build.rows[0]['period']} to "
        f"{build.rows[-1]['period']} (USD millions)."
    )
    for warning in build.warnings:
        print(f"warning: {warning}")
    print("Wrote " + ", ".join(str(path) for path in paths))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. Returns 0 on success and 2 when the input is invalid."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "monitor":
            _run_monitor(args)
        elif args.command == "fetch-edgar":
            _run_fetch_edgar(args)
        else:
            _run_lbo(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
