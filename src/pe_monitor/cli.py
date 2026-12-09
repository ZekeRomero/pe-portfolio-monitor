"""Command-line interface: ``pe-monitor monitor`` and ``pe-monitor lbo``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pe_monitor import __version__
from pe_monitor.errors import InputError
from pe_monitor.lbo import report as lbo_report
from pe_monitor.lbo.loader import load_deal
from pe_monitor.lbo.model import run_lbo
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

    monitor = commands.add_parser("monitor", help="analyse a folder of monthly KPI files")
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
    result = run_lbo(load_deal(args.deal))
    print(lbo_report.render_summary(result))
    if args.out is not None:
        paths = write_reports(args.out, "lbo_report", lbo_report.render_markdown(result), result)
        print(f"\nWrote {paths[0]} and {paths[1]}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI. Returns 0 on success and 2 when the input is invalid."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "monitor":
            _run_monitor(args)
        else:
            _run_lbo(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INVALID_INPUT
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
