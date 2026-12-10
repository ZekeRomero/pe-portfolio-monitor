"""SEC EDGAR adapter, tested only against hand-made fixtures; no network calls."""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from pe_monitor.cli import main
from pe_monitor.edgar.build import build_quarterly, latest_contiguous, write_build
from pe_monitor.edgar.client import (
    EdgarClient,
    RateLimiter,
    cik_for_ticker,
    user_agent_from_env,
)
from pe_monitor.edgar.xbrl import (
    fiscal_year_end_month,
    instants,
    latest_by_period,
    period_label,
    quarterly_flows,
    read_facts,
)
from pe_monitor.errors import InputError
from pe_monitor.monitoring.pipeline import run_monitoring
from pe_monitor.periods import Period

FIXTURES = Path(__file__).parent / "fixtures" / "edgar"
FACTS_FILE = FIXTURES / "companyfacts_fictional.json"
FAKE_AGENT = "Test Person test-contact@example.invalid"


@pytest.fixture
def facts() -> dict[str, Any]:
    return json.loads(FACTS_FILE.read_text())


def fact(start: str | None, end: str, val: float, filed: str = "2024-01-01",
         form: str = "10-Q", accn: str = "a") -> dict[str, Any]:
    entry = {"end": end, "val": val, "accn": accn, "fy": 2024, "fp": "Q1",
             "form": form, "filed": filed}
    if start:
        entry["start"] = start
    return entry


def doc(**tags: list[dict[str, Any]]) -> dict[str, Any]:
    return {"cik": 9, "entityName": "Tiny (fictional)",
            "facts": {"us-gaap": {t: {"units": {"USD": e}} for t, e in tags.items()}}}


# --- xbrl parsing -----------------------------------------------------------

def test_period_label_moves_first_week_ends_to_previous_month() -> None:
    assert period_label(date(2024, 9, 28)) == Period(2024, 9)
    assert period_label(date(2023, 1, 1)) == Period(2022, 12)
    assert period_label(date(2024, 7, 7)) == Period(2024, 6)
    assert period_label(date(2024, 7, 8)) == Period(2024, 7)


def test_read_facts_ignores_other_forms_and_missing_tags() -> None:
    data = doc(Revenues=[fact("2024-01-01", "2024-03-31", 5, form="8-K"),
                         fact("2024-01-01", "2024-03-31", 6)])
    assert [f.value for f in read_facts(data, "Revenues")] == [6.0]
    assert read_facts(data, "NoSuchTag") == []


def test_latest_filing_wins_and_records_restatement() -> None:
    data = doc(Revenues=[
        fact("2024-01-01", "2024-03-31", 100, filed="2024-05-01", accn="1"),
        fact("2024-01-01", "2024-03-31", 100, filed="2025-05-01", accn="2"),  # comparative
        fact("2024-01-01", "2024-03-31", 97, filed="2024-06-01", form="10-Q/A", accn="3"),
    ])
    latest = latest_by_period(read_facts(data, "Revenues"))
    item = latest[(date(2024, 1, 1), date(2024, 3, 31))]
    # Latest filed (2025-05-01) says 100; it replaced the amended 97.
    assert item.fact.value == 100
    assert item.fact.accn == "2"
    assert item.restated_from == 97


def test_unchanged_duplicate_is_not_a_restatement() -> None:
    data = doc(Cash=[fact(None, "2024-03-31", 10, filed="2024-05-01"),
                     fact(None, "2024-03-31", 10, filed="2025-05-01")])
    assert instants(read_facts(data, "Cash"))[Period(2024, 3)].restated_from is None


def test_quarters_derived_from_year_to_date() -> None:
    # YTD only: 5, 11, 18, full year 26 -> quarters 5, 6, 7, 8.
    s = "2024-01-01"
    data = doc(DA=[fact(s, "2024-03-31", 5), fact(s, "2024-06-30", 11),
                   fact(s, "2024-09-30", 18), fact(s, "2024-12-31", 26, form="10-K")])
    quarters = quarterly_flows(read_facts(data, "DA"))
    assert [quarters[Period(2024, m)].value for m in (3, 6, 9, 12)] == [5, 6, 7, 8]
    assert quarters[Period(2024, 3)].method == "reported for the quarter"
    assert quarters[Period(2024, 12)].method.startswith("derived: 2024-01-01 to 2024-12-31")


def test_direct_quarter_preferred_over_derivation() -> None:
    s = "2024-01-01"
    data = doc(R=[fact(s, "2024-03-31", 10), fact(s, "2024-06-30", 25),
                  fact("2024-04-01", "2024-06-30", 14)])
    # Direct Q2 = 14 wins over YTD difference 25 - 10 = 15.
    assert quarterly_flows(read_facts(data, "R"))[Period(2024, 6)].value == 14


def test_fourth_quarter_from_year_less_three_quarters() -> None:
    data = doc(I=[fact("2024-01-01", "2024-03-31", 3), fact("2024-04-01", "2024-06-30", 4),
                  fact("2024-07-01", "2024-09-30", 5),
                  fact("2024-01-01", "2024-12-31", 20, form="10-K")])
    q4 = quarterly_flows(read_facts(data, "I"))[Period(2024, 12)]
    assert q4.value == pytest.approx(20 - 3 - 4 - 5)
    assert "three reported quarters" in q4.method


def test_fourth_quarter_not_derived_when_a_quarter_is_missing() -> None:
    data = doc(I=[fact("2024-01-01", "2024-03-31", 3), fact("2024-07-01", "2024-09-30", 5),
                  fact("2024-01-01", "2024-12-31", 20, form="10-K")])
    assert Period(2024, 12) not in quarterly_flows(read_facts(data, "I"))


def test_fiscal_year_end_from_10k(facts: dict[str, Any]) -> None:
    assert fiscal_year_end_month(read_facts(facts, "OperatingIncomeLoss")) == 9


# --- build ------------------------------------------------------------------

def test_fixture_build_hand_checked(facts: dict[str, Any]) -> None:
    build = build_quarterly(facts, "exwd")
    rows = {row["period"]: row for row in build.rows}
    assert list(rows) == ["2023-12", "2024-03", "2024-06", "2024-09",
                          "2024-12", "2025-03", "2025-06", "2025-09"]
    # Q4 FY2024 revenue: 460 (10-K) - 330 (nine-month YTD) under the old tag.
    assert rows["2024-09"]["revenue"] == pytest.approx(130)
    # Q1 FY2025: 10-Q/A restated 140 to 138.
    assert rows["2024-12"]["revenue"] == pytest.approx(138)
    assert build.provenance["2024-12"]["revenue"]["restated_from"] == pytest.approx(140)
    # Q4 FY2025: 620 - 448 = 172.
    assert rows["2025-09"]["revenue"] == pytest.approx(172)
    # EBITDA = operating income 34 + D&A (26 - 19 = 7) = 41.
    assert rows["2025-09"]["ebitda"] == pytest.approx(41)
    # Cash at 2024-09 restated in the next 10-K from 65 to 66.
    assert rows["2024-09"]["cash"] == pytest.approx(66)
    # 2025-03 debt has no LongTermDebt tag: 260 non-current + 15 current.
    assert rows["2025-03"]["total_debt"] == pytest.approx(275)
    assert build.provenance["2025-03"]["total_debt"]["method"].startswith("sum of")
    # Interest Q4 FY2025: 14 - 3 x 3.5 = 3.5.
    assert rows["2025-09"]["interest_expense"] == pytest.approx(3.5)
    assert build.fiscal_year_start_month == 10
    assert build.warnings == []


def test_tag_switch_recorded_per_quarter(facts: dict[str, Any]) -> None:
    build = build_quarterly(facts, "exwd")
    assert build.provenance["2024-06"]["revenue"]["tags"] == ["Revenues"]
    assert build.provenance["2025-06"]["revenue"]["tags"] == [
        "RevenueFromContractWithCustomerExcludingAssessedTax"
    ]


def _minimal(**extra: list[dict[str, Any]]) -> dict[str, Any]:
    q = [("2024-01-01", "2024-03-31"), ("2024-04-01", "2024-06-30")]
    base = {
        "Revenues": [fact(a, b, 100) for a, b in q],
        "OperatingIncomeLoss": [fact(a, b, 10) for a, b in q],
        "CashAndCashEquivalentsAtCarryingValue": [fact(None, b, 5) for _, b in q],
        "LongTermDebt": [fact(None, b, 50) for _, b in q],
    }
    base.update(extra)
    return doc(**base)


def test_missing_da_falls_back_to_operating_income_with_warning() -> None:
    build = build_quarterly(_minimal(), "tiny", scale=1.0)
    assert build.rows[-1]["ebitda"] == 10
    assert "depreciation_amortisation" not in build.columns
    assert any("no D&A tag" in w for w in build.warnings)
    assert any("fiscal year assumed" in w for w in build.warnings)


def test_missing_required_tag_is_an_error() -> None:
    data = _minimal()
    del data["facts"]["us-gaap"]["LongTermDebt"]
    with pytest.raises(InputError, match="no usable tag for: total_debt"):
        build_quarterly(data, "tiny")


def test_latest_contiguous_stops_at_gap() -> None:
    periods = [Period(2023, 12), Period(2024, 6), Period(2024, 9), Period(2024, 12)]
    assert latest_contiguous(periods) == periods[1:]
    assert latest_contiguous([]) == []


# --- client -----------------------------------------------------------------

def test_user_agent_only_from_environment() -> None:
    assert user_agent_from_env({"SEC_USER_AGENT": FAKE_AGENT}) == FAKE_AGENT
    with pytest.raises(InputError, match="SEC_USER_AGENT"):
        user_agent_from_env({})
    with pytest.raises(InputError, match="contact email"):
        user_agent_from_env({"SEC_USER_AGENT": "no email here"})


def test_rate_limiter_spaces_calls() -> None:
    now = [100.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(5.0, clock=lambda: now[0], sleep=sleep)
    limiter.wait()
    limiter.wait()
    now[0] += 0.05
    limiter.wait()
    # 0.2 s interval: second call waits 0.2; third, 0.05 s later, waits 0.15.
    assert slept == pytest.approx([0.2, 0.15])
    with pytest.raises(InputError, match="published ceiling"):
        RateLimiter(11.0)


class FakeResponse:
    def __init__(self, body: bytes, gzipped: bool = False) -> None:
        self._body = gzip.compress(body) if gzipped else body
        self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_client_sends_declared_agent_and_caches(tmp_path: Path) -> None:
    requests: list[Any] = []

    def opener(request: Any) -> FakeResponse:
        requests.append(request)
        return FakeResponse(b'{"ok": 1}', gzipped=True)

    client = EdgarClient(FAKE_AGENT, tmp_path / "cache",
                         RateLimiter(10.0, sleep=lambda s: None), opener=opener)
    assert client.get_json("https://example.invalid/x.json", "x.json") == {"ok": 1}
    assert client.get_json("https://example.invalid/x.json", "x.json") == {"ok": 1}
    assert len(requests) == 1  # second call served from cache
    assert requests[0].get_header("User-agent") == FAKE_AGENT
    assert FAKE_AGENT not in (tmp_path / "cache" / "x.json").read_text()


def test_client_refetches_stale_cache(tmp_path: Path) -> None:
    calls = []

    def opener(request: Any) -> FakeResponse:
        calls.append(1)
        return FakeResponse(b"{}")

    client = EdgarClient(FAKE_AGENT, tmp_path, RateLimiter(10.0, sleep=lambda s: None),
                         opener=opener, max_age_hours=1, clock=lambda: 1e12)
    client.get_json("https://example.invalid/y", "y.json")
    client.get_json("https://example.invalid/y", "y.json")
    assert len(calls) == 2


def test_company_facts_url_pads_cik(tmp_path: Path) -> None:
    urls = []

    def opener(request: Any) -> FakeResponse:
        urls.append(request.full_url)
        return FakeResponse(b"{}")

    EdgarClient(FAKE_AGENT, tmp_path, RateLimiter(10.0), opener=opener).company_facts(320)
    assert urls == ["https://data.sec.gov/api/xbrl/companyfacts/CIK0000000320.json"]


def test_cik_lookup() -> None:
    tickers = json.loads((FIXTURES / "company_tickers_fictional.json").read_text())
    assert cik_for_ticker(tickers, "exwd") == (1, "Example Widgets Corp (fictional fixture)")
    assert cik_for_ticker(tickers, "ZZZ.B")[0] == 2
    with pytest.raises(InputError, match="not found"):
        cik_for_ticker(tickers, "NOPE")


# --- outputs and CLI ----------------------------------------------------------

def test_outputs_never_contain_user_agent(tmp_path: Path, facts: dict[str, Any],
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", FAKE_AGENT)
    paths = write_build(build_quarterly(facts, "exwd"), tmp_path, "fixture.json")
    for path in paths:
        assert "example.invalid" not in path.read_text()
    provenance = json.loads(paths[2].read_text())
    assert provenance["tested_against_live_service"] is False


def test_cli_offline_build_feeds_monitor(tmp_path: Path) -> None:
    out = tmp_path / "exwd"
    assert main(["fetch-edgar", "--ticker", "EXWD", "--out", str(out),
                 "--company-facts", str(FACTS_FILE)]) == 0
    result = run_monitoring(out)
    metrics = result.companies[0].metrics
    # LTM to 2025-09: revenue 138 + 150 + 160 + 172; EBITDA 34 + 36 + 39 + 41.
    assert metrics.revenue.ltm == pytest.approx(620)
    assert metrics.ebitda.ltm == pytest.approx(150)
    # Net leverage (265 - 85) / 150 = 1.2.
    assert metrics.net_leverage == pytest.approx(1.2)


def test_cli_without_user_agent_refuses_before_any_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert main(["fetch-edgar", "--ticker", "EXWD", "--out", str(tmp_path)]) == 2
    assert "SEC_USER_AGENT" in capsys.readouterr().err
