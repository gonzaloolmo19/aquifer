"""The agent-facing service: reading, sale estimates, and two-step writes with tokens."""

from __future__ import annotations

import datetime as dt
import json
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path

import pytest

from aquifer.contracts.config import Config
from aquifer.guide import TOPICS
from aquifer.io import load_ledger, load_prices, parse_plan
from aquifer.service import PENDING_FILE, PROPOSAL_FILE, OperationInput, Service, ServiceError
from aquifer.sources import SourceError
from aquifer.workspace import Workspace, init_workspace

WORLD, TREND, SCV = "ZZ0000000016", "ZZ0000000024", "ZZ0000000040"
PLAN = f"""\
schema_version = 1
[policy]
transfer_cost = 0.0008
[contribution]
amount = 500.0
day_of_month = 5
[[assets]]
isin = "{WORLD}"
name = "World fund"
alias = "world"
kind = "fund"
target_weight = 0.6
[[assets]]
isin = "{TREND}"
name = "Trend fund"
alias = "trend"
kind = "fund"
target_weight = 0.2
[[assets]]
isin = "{SCV}"
name = "Small cap value ETF"
alias = "scv"
kind = "etf"
target_weight = 0.2
cost = 0.0005
"""
PRICES = f"""\
date,isin,price
2026-12-17,{WORLD},60
2026-12-17,{TREND},100
2026-12-17,{SCV},80
"""
LEDGER = f"""\
date,kind,isin,units,amount,counterparty,note
2025-01-10,buy,{WORLD},100,5000,,
2025-01-10,buy,{TREND},20,1800,,
2025-01-10,buy,{SCV},25,1500,,
2026-03-02,buy,{SCV},10,900,,
"""
NOW = dt.datetime(2026, 12, 18, 12, 0)


class Web:
    """Fake FT (funds) and justETF (ETFs) answering one price per ISIN."""

    def __init__(self, prices: Mapping[str, float | None], day: str = "2026-12-18") -> None:
        self.prices = prices
        self.day = dt.date.fromisoformat(day)

    def __call__(self, url: str) -> bytes:
        isin = re.search(r"(?:isin|s)=(\w{12})", url)
        price = self.prices.get(isin.group(1)) if isin else None
        if price is None:
            raise SourceError("HTTP 404")
        if "markets.ft.com" in url:
            row = (f'<tr><td><span class="mod-ui-hide-small-below">'
                   f"{self.day:%A, %B} {self.day.day}, {self.day.year}</span></td>"
                   + f"<td>{price}</td>" * 4 + "<td>0</td></tr>")
            config = json.dumps({"currency": "EUR"}).replace('"', "&quot;")
            return f'<div data-mod-config="{config}"></div><table><tbody>{row}</tbody></table>'.encode()
        return json.dumps({"latestQuote": {"raw": price}, "latestQuoteDate": str(self.day),
                           "quoteTradingVenue": "XETRA"}).encode()


STEADY = {WORLD: 61.0, TREND: 101.0, SCV: 81.0}


class Clock:
    def __init__(self, now: dt.datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    init_workspace(root)
    (root / "plan.toml").write_text(PLAN)
    (root / "prices.csv").write_text(PRICES)
    (root / "ledger.csv").write_text(LEDGER)
    return root


def service(home: Path, web: Web | None = None, clock: Clock | None = None) -> Service:
    return Service(Workspace.locate(home), clock or Clock(), web or Web(STEADY), pause=0.0)


def ops(home: Path) -> int:
    return len(load_ledger(home / "ledger.csv").operations)


# ---------------------------------------------------------------------- reading


def test_reading_tools(home: Path) -> None:
    svc = service(home)
    plan = svc.plan()
    assert [a.alias for a in plan.assets] == ["world", "trend", "scv"]
    assert "world: World fund (fund), target 60.0%" in plan.summary
    assert plan.contribution_amount == 500.0 and plan.contribution_day == 5
    status = svc.status()
    assert status.recommendation.cash_inflow == 0.0 and "💼" in status.summary
    rec = svc.recommend()
    assert rec.recommendation.cash_inflow == 500.0 and "Contribution of 500.00 EUR" in rec.summary
    assert svc.recommend(0).recommendation.cash_inflow == 0.0
    with pytest.raises(ServiceError):
        svc.recommend(-1)
    history = svc.history(2)
    assert [h.line for h in history] == [4, 5] and history[-1].asset == "scv"
    assert svc.history(0) == ()
    holdings = svc.holdings()
    assert len(holdings.lots) == 4 and holdings.in_transit == ()


def test_estimate_sale(home: Path) -> None:
    svc = service(home)
    est = svc.estimate_sale("scv", units=30)
    assert (est.held, est.proceeds, est.cost, est.gain) == (35, 2400.0, 1950.0, 450.0)
    assert est.tax == pytest.approx(450 * 0.19)
    by_eur = svc.estimate_sale("SCV", amount=800)
    assert by_eur.units == pytest.approx(10) and by_eur.cost == pytest.approx(600)
    assert any("transfer" in n for n in svc.estimate_sale("world", units=1).notes)
    for kwargs, message in (({"units": 99}, "only 35 are held"), ({}, "either"),
                            ({"units": 1, "amount": 1}, "either")):
        with pytest.raises(ServiceError, match=message):
            svc.estimate_sale("scv", **kwargs)
    with pytest.raises(ServiceError, match="mars.*world"):
        svc.estimate_sale("mars", units=1)


def test_check_reports_reasons(home: Path) -> None:
    calm = service(home).check()
    assert not calm.needs_attention and calm.reasons == ()
    troubled = service(home, Web({**STEADY, SCV: None})).check()
    assert troubled.needs_attention and troubled.reasons == ("no new price for scv",)
    assert service(home, Web({})).check(refresh_prices=False).reasons == ()


# ---------------------------------------------------------------------- writing


def test_operations_are_previewed_then_confirmed(home: Path) -> None:
    svc = service(home)
    pending = svc.preview_operations([
        OperationInput(kind="buy", asset="world", units=4.9, amount=300),
        OperationInput(kind="transfer_out", asset="world", counterparty="trend", units=10,
                       amount=610, date=dt.date(2026, 12, 17)),
        OperationInput(kind="transfer_in", asset="trend", units=6.05),
    ])
    assert ops(home) == 4
    assert [o.kind for o in pending.operations] == ["buy", "transfer_out", "transfer_in"]
    assert pending.operations[2].counterparty == WORLD
    assert pending.expires == (NOW + dt.timedelta(hours=24)).astimezone()
    assert pending.summary.startswith("To record:") and "Transfer in" in pending.summary
    result = svc.confirm(pending.token)
    assert result.operations_written == 3 and result.backup == "ledger.csv.bak"
    assert ops(home) == 7
    with pytest.raises(ServiceError, match="unknown or expired"):
        svc.confirm(pending.token)


def test_a_bad_operation_names_its_position_and_writes_nothing(home: Path) -> None:
    svc = service(home)
    with pytest.raises(ServiceError, match=r"operation 2: sell of 99 units of scv, but only 36 are held"):
        svc.preview_operations([
            OperationInput(kind="buy", asset="scv", units=1, amount=80),
            OperationInput(kind="sell", asset="scv", units=99, amount=8000),
        ])
    with pytest.raises(ServiceError, match="needs the destination"):
        svc.preview_operations([OperationInput(kind="transfer_out", asset="world", units=1,
                                               amount=60)])
    with pytest.raises(ServiceError, match="operation 1: no transfer to trend is in transit"):
        svc.preview_operations([OperationInput(kind="transfer_in", asset="trend", units=1)])
    with pytest.raises(ServiceError, match="needs an amount"):
        svc.preview_operations([OperationInput(kind="buy", asset="scv", units=1)])
    assert not (home / PENDING_FILE).exists() and ops(home) == 4


def test_tokens_survive_a_restart_expire_and_check_the_log(home: Path) -> None:
    clock = Clock()
    pending = service(home, clock=clock).preview_operations(
        [OperationInput(kind="buy", asset="scv", units=1, amount=80)])
    clock.now += dt.timedelta(hours=23)
    again = service(home, clock=clock)  # a new process, as after a restart
    other = again.preview_operations([OperationInput(kind="buy", asset="trend", units=1,
                                                     amount=100)])
    clock.now += dt.timedelta(hours=2)
    with pytest.raises(ServiceError, match="unknown or expired"):
        again.confirm(pending.token)
    with (home / "ledger.csv").open("a") as fh:
        fh.write(f"2026-12-18,buy,{WORLD},1,61,,typed by hand\n")
    with pytest.raises(ServiceError, match="changed since the preview"):
        again.confirm(other.token)
    assert ops(home) == 5


def test_undo_in_two_steps(home: Path) -> None:
    svc = service(home)
    pending = svc.preview_undo()
    assert pending.operations[0].date == dt.date(2026, 3, 2) and "scv" in pending.summary
    svc.confirm(pending.token)
    assert ops(home) == 3


def test_prices_are_fetched_and_a_jump_waits_for_confirmation(home: Path) -> None:
    svc = service(home, Web({**STEADY, TREND: 150.0}))
    report = svc.fetch_prices()
    assert report.written and report.accept_token is not None
    by_asset = {c.asset: c for c in report.changes}
    assert by_asset["world"].status == "updated" and by_asset["trend"].status == "kept"
    stored = {q.isin: q.price for q in load_prices(home / "prices.csv")}
    assert stored == {WORLD: 61.0, TREND: 100.0, SCV: 81.0}
    svc.confirm(report.accept_token)
    assert {q.isin: q.price for q in load_prices(home / "prices.csv")}[TREND] == 150.0
    assert service(home, Web({**STEADY, TREND: 150.0})).fetch_prices().accept_token is None
    with pytest.raises(ServiceError, match="disabled"):
        Service(Workspace.locate(home), Clock(), None).fetch_prices()


# ---------------------------------------------------------------------- guide and plan proposals


def example(text: str) -> str:
    """The indented example block of a guide text, unindented."""
    lines = [line[4:] for line in text.splitlines() if line.startswith("    ")]
    return "\n".join(lines) + "\n"


def test_the_guide_lists_topics_and_its_examples_are_valid(home: Path) -> None:
    svc = service(home)
    listing = svc.guide()
    for topic in TOPICS:
        assert f"- {topic}: " in listing
        assert svc.guide(topic.upper()) == TOPICS[topic][1]
    with pytest.raises(ServiceError, match="unknown topic 'tax'; topics: overview"):
        svc.guide("tax")
    plan = parse_plan(example(TOPICS["plan"][1]))
    assert plan.assets[0].alias == "world" and plan.contribution is not None
    config = Config.model_validate(tomllib.loads(example(TOPICS["reminders"][1])))
    assert config.telegram.language == "es" and config.schedule[0].on == 5


BONDS = '''[[assets]]
isin = "ZZ0000000057"
name = "Bond fund"
alias = "bonds"
kind = "fund"
target_weight = 0.1
'''


def test_check_plan_saves_a_valid_proposal_and_never_touches_the_plan(home: Path) -> None:
    svc = service(home)
    text = PLAN.replace("target_weight = 0.6\n", "target_weight = 0.5\n") + BONDS
    review = svc.check_plan(text)
    assert review.valid and review.problems == ()
    assert review.changes == ("add bonds (Bond fund, fund), target 10.0%",
                              "world: target_weight: 60.0% → 50.0%")
    assert review.recommendation is not None and "orders under the proposed plan" in review.summary
    assert review.proposal_file == str(home / PROPOSAL_FILE)
    assert (home / PROPOSAL_FILE).read_text() == text
    assert not (home / (PROPOSAL_FILE + ".bak")).exists()
    assert (home / "plan.toml").read_text() == PLAN
    same = svc.check_plan(PLAN, save=False)
    assert same.valid and same.changes == () and same.proposal_file is None
    assert "No changes" in same.summary


@pytest.mark.parametrize(("text", "problem"), [
    (PLAN.replace("target_weight = 0.6", "target_weight = 0.7"), "must sum to 1"),
    (PLAN.split('[[assets]]\nisin = "ZZ0000000040"')[0].replace(
        "target_weight = 0.2\n", "target_weight = 0.4\n", 1),
     "scv is held (35 units) but is not in the plan"),
    ("schema_version = 1\n[[assets]\n", "not valid TOML"),
    (PLAN.replace('kind = "etf"', 'kind = "etf"\ntransfer_group = "funds"'), "cannot be in a"),
])
def test_check_plan_explains_what_is_wrong(home: Path, text: str, problem: str) -> None:
    review = service(home).check_plan(text)
    assert not review.valid and review.proposal_file is None
    assert any(problem in p for p in review.problems), review.problems
    assert not (home / PROPOSAL_FILE).exists()
