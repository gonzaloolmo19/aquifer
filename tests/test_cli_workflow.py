"""The command line as a daily tool: data folder, recording operations, status, undo."""

from __future__ import annotations

import datetime as dt
import tomllib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aquifer.bookkeeping import OperationError, make_operation, preview
from aquifer.cli import main
from aquifer.contracts import Plan, PriceQuote
from aquifer.io import (
    LedgerChangedError,
    append_operation,
    file_digest,
    load_ledger,
    remove_last_operation,
)
from aquifer.workspace import ENV_HOME, Workspace, init_workspace, resolve_home

WORLD, TREND, SCV = "ZZ0000000016", "ZZ0000000024", "ZZ0000000040"
PLAN = f"""\
schema_version = 1
[policy]
transfer_cost = 0.0008
[contribution]
amount = 500.0
day_of_month = 1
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


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    init_workspace(tmp_path / "data")
    root = tmp_path / "data"
    (root / "plan.toml").write_text(PLAN)
    (root / "prices.csv").write_text(PRICES)
    return root


class Answers:
    """Scripted answers to the yes/no questions, recording each question."""

    def __init__(self, *answers: bool) -> None:
        self.answers = list(answers)
        self.questions: list[str] = []

    def __call__(self, question: str) -> bool:
        self.questions.append(question)
        return self.answers.pop(0)


def run(home: Path, *argv: str, ask: Any = None) -> int:
    return main([*argv, "--home", str(home)], ask=ask or Answers())


def seed(home: Path) -> None:
    """Initial positions: 100 world, 50 trend, 50 scv, bought in 2025."""
    for asset, units, amount in (("world", "100", "5000"), ("trend", "50", "4500"),
                                 ("scv", "50", "3000")):
        assert run(home, "buy", asset, units, amount, "--date", "2025-01-10", "-y") == 0


# ----------------------------------------------------------------------- data folder


def test_home_comes_from_the_flag_then_the_environment_then_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_HOME, str(tmp_path / "env"))
    assert resolve_home(tmp_path / "flag") == tmp_path / "flag"
    assert resolve_home() == tmp_path / "env"
    monkeypatch.delenv(ENV_HOME)
    assert resolve_home() == Path.home() / ".aquifer"
    ws = Workspace.locate(tmp_path, ledger=tmp_path / "other.csv")
    assert (ws.plan, ws.ledger) == (tmp_path / "plan.toml", tmp_path / "other.csv")


def test_init_creates_the_folder_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "new"
    assert main(["init", "--home", str(root)]) == 0
    assert sorted(p.name for p in root.iterdir()) == [
        "config.toml", "ledger.csv", "plan.toml", "prices.csv"]
    assert load_ledger(root / "ledger.csv").operations == ()
    assert main(["init", "--home", str(root)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert main(["status", "--home", str(root)]) == 2
    assert "assets" in capsys.readouterr().err


def test_a_missing_folder_points_to_init(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path / "nowhere", "status") == 2
    assert "aquifer init" in capsys.readouterr().err


# --------------------------------------------------------------------------- aliases


def plan_with(**extra: Any) -> dict[str, Any]:
    return {"schema_version": 1, "assets": [
        {"isin": WORLD, "kind": "fund", "target_weight": 0.5, "alias": "world"},
        {"isin": SCV, "kind": "etf", "target_weight": 0.5, **extra},
    ]}


def test_aliases_resolve_and_are_checked() -> None:
    plan = Plan.model_validate(plan_with(alias="scv"))
    assert plan.resolve("SCV").isin == SCV and plan.resolve(WORLD.lower()).isin == WORLD
    assert plan.label(WORLD) == "world" and plan.label("XX") == "XX"
    with pytest.raises(KeyError, match="use one of: world, scv"):
        plan.resolve("gold")
    for bad, match in (("World", "pattern"), ("world", "more than once"),
                       (WORLD.lower(), "reads as an ISIN")):
        with pytest.raises(ValidationError, match=match):
            Plan.model_validate(plan_with(alias=bad))


# ------------------------------------------------------------------------- recording


def test_buy_previews_asks_and_appends(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    ask = Answers(True)
    assert run(home, "buy", "scv", "12.5", "1000", "--date", "2026-12-18",
               "--note", "monthly", ask=ask) == 0
    out = capsys.readouterr().out
    assert ask.questions == ["Record this operation?"]
    assert "Buy 12.5 units of Small cap value ETF (scv) for 1,000.00 EUR" in out
    assert "scv: 50 -> 62.5 units; cost basis 3,000.00 -> 4,000.00 EUR" in out
    assert "previous copy: ledger.csv.bak" in out
    last = load_ledger(home / "ledger.csv").operations[-1]
    assert (last.isin, last.units, last.amount, last.note) == (SCV, 12.5, 1000.0, "monthly")


def test_a_cancelled_operation_writes_nothing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    before = (home / "ledger.csv").read_text()
    assert run(home, "buy", "scv", "1", "80", "--date", "2026-12-18", ask=Answers(False)) == 1
    assert "Cancelled" in capsys.readouterr().out
    assert (home / "ledger.csv").read_text() == before


def test_a_price_far_from_the_last_one_is_flagged(home: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    run(home, "buy", "scv", "12.5", "10000", "--date", "2026-12-18", ask=Answers(False))
    assert "+900.0% from the last known price 80.0000" in capsys.readouterr().out


def test_a_sale_shows_its_gain_and_tax(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    assert run(home, "sell", "scv", "10", "800", "--date", "2026-12-18", "-y") == 0
    assert "Realised gain: +200.00 EUR; estimated extra tax this year: 38.00 EUR" in (
        capsys.readouterr().out)


def test_impossible_operations_are_refused_with_names(home: Path,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    assert run(home, "sell", "scv", "60", "4800", "--date", "2026-12-18", "-y") == 2
    assert "sell of 60 units of scv, but only 50 are held" in capsys.readouterr().err
    assert run(home, "transfer", "out", "scv", "world", "1", "80", "-y") == 2
    assert "scv and world: an ETF cannot be transferred" in capsys.readouterr().err
    assert run(home, "buy", "gold", "1", "1", "-y") == 2
    assert "use one of: world, trend, scv" in capsys.readouterr().err
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert run(home, "buy", "scv", "1", "80", "--date", tomorrow, "-y") == 2
    assert "in the future" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["1,5", "-3", "0", "abc"])
def test_numbers_are_plain_and_positive(home: Path, bad: str) -> None:
    with pytest.raises(SystemExit) as err:
        run(home, "buy", "scv", bad, "100", "-y")
    assert err.value.code == 2


def test_a_transfer_out_then_in_finds_its_source(home: Path,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    assert run(home, "transfer", "in", "trend", "5", "-y") == 2
    assert "no transfer to trend is in transit" in capsys.readouterr().err
    assert run(home, "transfer", "out", "world", "trend", "10", "600", "--date", "2026-12-15",
               "-y") == 0
    assert "in transit 600.00 EUR" in capsys.readouterr().out
    assert run(home, "status", "--as-of", "2026-12-17") == 0
    assert "600.00 EUR in transit from world to trend" in capsys.readouterr().out
    assert run(home, "transfer", "in", "trend", "6", "--date", "2026-12-18", "-y") == 0
    op = load_ledger(home / "ledger.csv").operations[-1]
    assert (op.kind, op.isin, op.counterparty, op.amount) == ("transfer_in", TREND, WORLD, None)


def test_transfers_from_two_funds_need_the_source(home: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    run(home, "transfer", "out", "world", "trend", "10", "600", "--date", "2026-12-15", "-y")
    run(home, "transfer", "out", "trend", "world", "1", "100", "--date", "2026-12-15", "-y")
    run(home, "transfer", "in", "trend", "6", "--date", "2026-12-18", "-y")
    capsys.readouterr()
    assert run(home, "transfer", "in", "world", "2", "--from", "trend", "--date", "2026-12-18",
               "-y") == 0


# ------------------------------------------------------------------- undo and history


def test_undo_removes_only_the_last_row(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    before = (home / "ledger.csv").read_text()
    run(home, "buy", "scv", "1", "80", "--date", "2026-12-18", "-y")
    capsys.readouterr()
    ask = Answers(True)
    assert run(home, "undo", ask=ask) == 0
    out = capsys.readouterr().out
    assert "Buy 1 units of Small cap value ETF (scv) for 80.00 EUR" in out
    assert ask.questions == ["Remove it?"]
    assert (home / "ledger.csv").read_text() == before  # comments kept too
    assert run(home, "undo", ask=Answers(False)) == 1


def test_undo_with_nothing_recorded(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(home, "undo", "-y") == 1
    assert "No operations" in capsys.readouterr().out


def test_history_lists_the_last_operations(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(home, "history") == 0
    assert "No operations recorded" in capsys.readouterr().out
    seed(home)
    capsys.readouterr()
    assert run(home, "history", "-n", "2") == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3 and "trend" in lines[1] and "scv" in lines[2]


# ---------------------------------------------------------------- status and recommend


def test_status_summarises_the_portfolio(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    assert run(home, "status", "--as-of", "2026-12-18") == 0
    out = capsys.readouterr().out
    assert "Portfolio on 2026-12-18: 15,000.00 EUR" in out
    assert "Unrealised gain: +2,500.00 (+20.0%)" in out
    assert "Next contribution: 500.00 EUR on day 1" in out
    assert "Action:" in out and "world" in out


def test_recommend_takes_the_amount_as_an_argument(home: Path,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    capsys.readouterr()
    assert run(home, "recommend", "300", "--as-of", "2026-12-18") == 0
    assert "New cash: 300.00" in capsys.readouterr().out
    assert run(home, "recommend", "--as-of", "2026-12-18") == 0
    assert "New cash: 500.00" in capsys.readouterr().out


# ----------------------------------------------------------------- the ledger writes


def test_a_ledger_changed_after_the_preview_is_not_written(home: Path) -> None:
    seed(home)
    path = home / "ledger.csv"
    plan = Plan.model_validate(tomllib.loads(PLAN))
    op = make_operation(plan, "buy", "scv", 1, 80, dt.date(2026, 12, 18))
    digest = file_digest(path)
    path.write_text(path.read_text() + "# edited meanwhile\n")
    with pytest.raises(LedgerChangedError):
        append_operation(op, path, expected_digest=digest)
    with pytest.raises(LedgerChangedError):
        remove_last_operation(path, expected_digest=digest)


def test_append_creates_a_missing_log_with_its_header(tmp_path: Path) -> None:
    plan = Plan.model_validate(tomllib.loads(PLAN))
    path = tmp_path / "ledger.csv"
    assert append_operation(make_operation(plan, "buy", "world", 2, 100,
                                           dt.date(2026, 1, 2)), path) is None
    assert path.read_text().splitlines()[0].startswith("date,kind,isin")
    assert len(load_ledger(path).operations) == 1


def test_preview_warns_about_repeats_and_old_dates() -> None:
    plan = Plan.model_validate(tomllib.loads(PLAN))
    day = dt.date(2026, 12, 18)
    first = make_operation(plan, "buy", "world", 10, 600, day)
    prices = [PriceQuote(isin=WORLD, date=day, price=60.0)]
    pv = preview(plan, [first], prices, first, day)
    assert any("identical operation" in w for w in pv.warnings)
    old = make_operation(plan, "buy", "world", 1, 60, dt.date(2026, 1, 2))
    assert any("before the last operation" in w for w in preview(plan, [first], prices, old,
                                                                 day).warnings)
    trend = make_operation(plan, "buy", "trend", 1, 100, day)
    with pytest.raises(OperationError, match="not in the plan"):
        preview(Plan.model_validate(plan_with()), [], prices, trend, day)
    with pytest.raises(OperationError, match="needs a counterparty"):
        make_operation(plan, "transfer_out", "world", 1, 60, day)


@pytest.mark.parametrize(("units", "warned"), [(5.0, True), (10.0, False), (10.6, False)])
def test_a_transfer_in_is_checked_against_the_money_in_transit(units: float,
                                                                warned: bool) -> None:
    """1,000 EUR left world for trend, priced at 100: about 10 units should arrive."""
    plan = Plan.model_validate(tomllib.loads(PLAN))
    day = dt.date(2026, 12, 18)
    log = [make_operation(plan, "buy", "world", 20, 1200, dt.date(2025, 1, 2)),
           make_operation(plan, "transfer_out", "world", 10, 1000, dt.date(2026, 12, 14),
                          counterparty="trend")]
    prices = [PriceQuote(isin=TREND, date=dt.date(2026, 12, 16), price=100.0)]
    arrival = make_operation(plan, "transfer_in", "trend", units, None, day, counterparty="world")
    warnings = preview(plan, log, prices, arrival, day).warnings
    assert any("about 10.0000 units" in w for w in warnings) is warned


def test_appending_follows_a_hand_written_header(tmp_path: Path) -> None:
    log = tmp_path / "ledger.csv"
    log.write_text(f"# mine\nisin,amount,date,kind,units\n{WORLD},600,2025-01-10,buy,10\n")
    plan = Plan.model_validate(tomllib.loads(PLAN))
    buy = make_operation(plan, "buy", "world", 2.0, 130.0, dt.date(2025, 2, 1))
    append_operation(buy, log)
    out = make_operation(plan, "transfer_out", "world", 1.0, 60.0, dt.date(2025, 3, 1),
                         counterparty="trend", note="rebalance, March")
    append_operation(out, log)
    lines = log.read_text().splitlines()
    assert lines[1] == "isin,amount,date,kind,units,counterparty,note"
    assert lines[3] == f"{WORLD},130.0,2025-02-01,buy,2.0"
    assert lines[4] == f'{WORLD},60.0,2025-03-01,transfer_out,1.0,{TREND},"rebalance, March"'
    assert load_ledger(log).operations[1:] == (buy, out)


def test_tax_simulates_a_sale_without_recording(home: Path,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    before = (home / "ledger.csv").read_text()
    assert run(home, "tax", "scv", "10") == 0
    out = capsys.readouterr().out
    assert "Selling 10 of 50 units of scv at 80.0000 EUR" in out
    assert "Gain: +200.00 EUR" in out and "Estimated extra tax: 38.00 EUR" in out
    assert run(home, "tax", "world", "--eur", "600") == 0
    out = capsys.readouterr().out
    assert "Selling 10 of 100 units" in out and "traspaso" in out
    assert run(home, "tax", "scv") == 2 and run(home, "tax", "scv", "60") == 2
    assert "only 50 are held" in capsys.readouterr().err
    assert (home / "ledger.csv").read_text() == before


def test_plan_check_then_apply(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed(home)
    proposed = home / "plan.proposed.toml"
    proposed.write_text(PLAN.replace("amount = 500.0", "amount = 650.0"))
    assert run(home, "plan", "check", "plan.proposed.toml") == 0
    out = capsys.readouterr().out
    assert "is valid" in out and "contribution amount: 500.0 → 650.0" in out
    assert "New cash: 650.00" in out
    assert (home / "plan.toml").read_text() == PLAN
    assert run(home, "plan", "apply", str(proposed), ask=Answers(False)) == 1
    assert (home / "plan.toml").read_text() == PLAN
    answers = Answers(True)
    assert run(home, "plan", "apply", "plan.proposed.toml", ask=answers) == 0
    assert answers.questions == [f"Replace {home / 'plan.toml'} with plan.proposed.toml?"]
    assert "amount = 650.0" in (home / "plan.toml").read_text()
    assert (home / "plan.toml.bak").read_text() == PLAN
    broken = home / "broken.toml"
    broken.write_text(PLAN.replace('alias = "scv"\n', "").replace(
        "target_weight = 0.2\ncost", "target_weight = 0.3\ncost"))
    assert run(home, "plan", "apply", str(broken), "-y") == 2
    assert "must sum to 1" in capsys.readouterr().out
    assert "amount = 650.0" in (home / "plan.toml").read_text()


def test_the_plan_can_live_in_its_own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    """As in Docker, with the plan in a folder mounted read-only."""
    plan = tmp_path / "plan" / "plan.toml"
    monkeypatch.setenv("AQUIFER_PLAN", str(plan))
    assert main(["init", "--home", str(tmp_path / "data")]) == 0
    assert plan.exists() and not (tmp_path / "data" / "plan.toml").exists()
    plan.write_text(PLAN)
    (tmp_path / "data" / "prices.csv").write_text(PRICES)
    assert run(tmp_path / "data", "buy", "world", "1", "60", "-y") == 0
    assert run(tmp_path / "data", "status") == 0
    assert "world" in capsys.readouterr().out
    other = tmp_path / "other.toml"
    other.write_text(PLAN)
    assert Workspace.locate(tmp_path, plan=other).plan == other
