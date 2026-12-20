"""Valuation, recommendation, files and command line, end to end."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from aquifer.advice import format_recommendation, recommend
from aquifer.cli import main
from aquifer.contracts import Operation, Plan, PriceQuote, Recommendation
from aquifer.engine.rebalance import CollapsedBandError
from aquifer.holdings import LedgerError, replay
from aquifer.io import (
    InputError,
    export_schemas,
    files_digest,
    load_ledger,
    load_plan,
    load_prices,
    load_recommendation,
    save_recommendation,
)
from aquifer.valuation import Valuation, ValuationError, check_operations, latest_prices, value

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
A, B, C, ETF = "ZZ0000000016", "ZZ0000000024", "ZZ0000000032", "ZZ0000000040"
DAY = dt.date(2026, 12, 18)


def make_plan(**policy: Any) -> Plan:
    return Plan.model_validate({
        "schema_version": 1,
        "policy": {"transfer_cost": 0.0008, **policy},
        "assets": [
            {"isin": A, "name": "Fund A", "kind": "fund", "target_weight": 0.5},
            {"isin": B, "name": "Fund B", "kind": "fund", "target_weight": 0.3},
            {"isin": ETF, "name": "ETF", "kind": "etf", "target_weight": 0.2, "cost": 0.0005},
        ],
    })


def op(date: str, kind: str, isin: str, units: float, amount: float | None = None,
       counterparty: str | None = None) -> Operation:
    data: dict[str, Any] = {"date": date, "kind": kind, "isin": isin, "units": units}
    if amount is not None:
        data["amount"] = amount
    if counterparty is not None:
        data["counterparty"] = counterparty
    return Operation.model_validate(data)


def quote(isin: str, price: float, date: str = "2026-12-17") -> PriceQuote:
    return PriceQuote.model_validate({"isin": isin, "date": date, "price": price})


OPS = [
    op("2025-01-02", "buy", A, 50, 5000),
    op("2025-01-02", "buy", B, 300, 3000),
    op("2025-01-03", "buy", ETF, 20, 2000),
]
PRICES = [quote(A, 110), quote(B, 10), quote(ETF, 100), quote(A, 999, "2026-12-30")]


# ----------------------------------------------------------------- valuation


def test_latest_prices_ignores_the_future() -> None:
    best = latest_prices(PRICES + [quote(A, 105, "2026-12-01")], DAY)
    assert best[A].price == 110 and best[ETF].price == 100


def test_valuation_values_units_at_the_latest_price() -> None:
    val = value(make_plan(), replay(OPS), PRICES, DAY)
    assert [a.market_value for a in val.assets] == [5500, 3000, 2000]
    assert val.asset(A).unrealized_gain == pytest.approx(500)
    assert val.total == 10500 and val.warnings == ()


def test_money_in_transit_counts_in_the_destination() -> None:
    ops = OPS + [op("2026-12-16", "transfer_out", A, 5, 550, B)]
    val = value(make_plan(), replay(ops), PRICES, DAY)
    assert val.asset(A).market_value == 45 * 110
    assert val.asset(B).in_transit == 550 and val.asset(B).value == 3550
    assert val.total == 10500
    assert any("in transit" in w for w in val.warnings)


def test_the_gain_does_not_dip_while_money_is_in_transit() -> None:
    """5 units of A bought at 100 leave at 110: their 50 EUR of gain stays in the total."""
    before = value(make_plan(), replay(OPS), PRICES, DAY)
    ops = OPS + [op("2026-12-16", "transfer_out", A, 5, 550, B)]
    during = value(make_plan(), replay(ops), PRICES, DAY)
    arrived = value(make_plan(), replay(ops + [op("2026-12-17", "transfer_in", B, 55, None, A)]),
                    PRICES, DAY)

    def gain(val: Valuation) -> float:
        return sum(a.unrealized_gain for a in val.assets)

    assert gain(before) == pytest.approx(gain(during)) == pytest.approx(gain(arrived))
    assert during.asset(B).cost_basis == pytest.approx(3000 + 500)
    assert during.asset(B).unrealized_gain == pytest.approx(50)


def test_old_pending_transfer_and_stale_price_warn() -> None:
    ops = OPS + [op("2026-11-01", "transfer_out", A, 5, 550, B)]
    prices = [quote(A, 110), quote(B, 10, "2026-11-01"), quote(ETF, 100)]
    val = value(make_plan(), replay(ops), prices, DAY)
    text = " ".join(val.warnings)
    assert "still pending" in text and f"price of {B}" in text


def test_valuation_reports_every_problem_at_once() -> None:
    ops = OPS + [op("2025-01-04", "buy", C, 1, 10)]  # C is not in the plan
    with pytest.raises(ValuationError) as err:
        value(make_plan(), replay(ops), [quote(A, 110), quote(B, 10)], DAY)
    problems = " ".join(err.value.problems)
    assert f"{C} is held" in problems and f"{ETF} is held but has no price" in problems


def test_an_asset_not_yet_bought_needs_no_price() -> None:
    val = value(make_plan(), replay(OPS[:2]), PRICES[:2], DAY)
    assert val.asset(ETF).value == 0 and val.asset(ETF).price is None


def test_transfers_must_respect_the_plan() -> None:
    plan = make_plan()
    etf = [op("2026-01-01", "transfer_out", ETF, 1, 100, A)]
    assert "art. 94.1.a" in check_operations(plan, etf)[0]
    other_group = Plan.model_validate({
        "schema_version": 1,
        "assets": [
            {"isin": A, "kind": "fund", "target_weight": 0.5},
            {"isin": B, "kind": "fund", "target_weight": 0.5, "transfer_group": "pensions"},
        ],
    })
    assert "different transfer groups" in check_operations(other_group, [op("2026-01-01", "transfer_out", A, 1, 100, B)])[0]
    assert check_operations(plan, [op("2026-01-01", "transfer_out", A, 1, 100, C)]) == []


# ------------------------------------------------------------ recommendation


def test_recommendation_deploys_the_plans_contribution() -> None:
    plan = Plan.model_validate({**make_plan().model_dump(), "contribution": {"amount": 600.0}})
    rec = recommend(plan, OPS, PRICES, DAY)
    assert rec.cash_inflow == 600
    assert sum(o.amount for o in rec.orders if o.kind == "contribution") == pytest.approx(600)
    assert rec.total_value == 10500 and not rec.has_transfers
    etf = next(a for a in rec.assets if a.isin == ETF)
    assert etf.kind == "etf" and etf.price == 100 and etf.cost_basis == 2000
    order = next(o for o in rec.orders if o.target == ETF)
    assert order.units_estimate == pytest.approx(order.amount / 100)


def test_recommendation_transfers_between_funds_when_a_band_breaks() -> None:
    ops = OPS + [op("2026-06-01", "buy", A, 40, 4000)]
    rec = recommend(make_plan(), ops, PRICES, DAY, cash_inflow=0.0)
    assert rec.has_transfers
    (transfer,) = [o for o in rec.orders if o.kind == "transfer"]
    assert (transfer.source, transfer.target, transfer.source_name) == (A, B, "Fund A")
    assert sum(a.buy - a.sell for a in rec.assets) == pytest.approx(0, abs=1e-6)


def test_recommendation_round_trips_through_json(tmp_path: Path) -> None:
    rec = recommend(make_plan(), OPS, PRICES, DAY, cash_inflow=100.0, inputs_digest="abc")
    path = tmp_path / "rec.json"
    save_recommendation(rec, path)
    assert load_recommendation(path) == rec
    assert json.loads(path.read_text())["schema_version"] == 1
    assert "Recommendation for 2026-12-18" in format_recommendation(rec)


def test_free_funds_without_transfer_cost_are_refused() -> None:
    with pytest.raises(CollapsedBandError):
        recommend(make_plan(transfer_cost=0.0), OPS, PRICES, DAY)


# ---------------------------------------------------------------------- files


def test_examples_load(tmp_path: Path) -> None:
    plan = load_plan(EXAMPLES / "plan.toml")
    ledger = load_ledger(EXAMPLES / "ledger.csv")
    prices = load_prices(EXAMPLES / "prices.csv")
    assert len(plan.assets) == 4 and plan.contribution is not None
    assert ledger.lines[0] == 4  # two comment lines and the header come first
    rec = recommend(plan, ledger.operations, prices, DAY)
    assert rec.warnings and rec.cash_inflow == 500


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_csv_errors_name_file_line_and_field(tmp_path: Path) -> None:
    path = write(tmp_path / "ledger.csv", (
        "date,kind,isin,units,amount\n"
        "2026-01-01,buy,ZZ0000000016,1,100\n"
        "\n"
        "2026-01-02,buy,ZZ0000000017,1,100\n"
        "2026-01-03,sell,ZZ0000000016,-1,100\n"
    ))
    with pytest.raises(InputError) as err:
        load_ledger(path)
    assert len(err.value.problems) == 2
    first, second = err.value.problems
    assert first.startswith("ledger.csv:4: isin:") and "check digit" in first
    assert second.startswith("ledger.csv:5: units:")


def test_csv_header_is_checked(tmp_path: Path) -> None:
    path = write(tmp_path / "prices.csv", "date,isin,value\n2026-01-01,ZZ0000000016,1\n")
    with pytest.raises(InputError, match="unknown: \\['value'\\]"):
        load_prices(path)
    with pytest.raises(InputError, match="no header"):
        load_prices(write(tmp_path / "empty.csv", "# nothing\n"))
    with pytest.raises(InputError, match="more cells"):
        load_prices(write(tmp_path / "wide.csv", "date,isin,price\n2026-01-01,ZZ0000000016,1,2\n"))


def test_plan_errors_name_the_asset(tmp_path: Path) -> None:
    text = (EXAMPLES / "plan.toml").read_text().replace('isin = "ZZ0000000024"', 'isin = "ZZ0000000025"')
    with pytest.raises(InputError, match="plan.toml: assets.#2.isin: invalid ISIN"):
        load_plan(write(tmp_path / "plan.toml", text))
    with pytest.raises(InputError, match="not valid TOML"):
        load_plan(write(tmp_path / "bad.toml", "schema_version = \n"))


def test_ledger_replay_errors_point_at_the_line(tmp_path: Path) -> None:
    path = write(tmp_path / "ledger.csv", (
        "date,kind,isin,units,amount\n"
        "2026-02-01,sell,ZZ0000000016,5,600\n"
        "2026-01-01,buy,ZZ0000000016,1,100\n"
    ))
    ledger = load_ledger(path)
    with pytest.raises(LedgerError) as err:
        replay(ledger.operations)
    located = ledger.locate(err.value)
    assert located.problems == ("ledger.csv:2: sell of 5 units of ZZ0000000016, but only 1 are held",)


def test_schemas_and_digest(tmp_path: Path) -> None:
    paths = export_schemas(tmp_path / "schemas")
    assert sorted(p.name for p in paths) == [
        "config.schema.json", "operation.schema.json", "plan.schema.json", "price.schema.json", "recommendation.schema.json"
    ]
    assert json.loads(paths[0].read_text())["title"] == "Plan"
    a = files_digest([EXAMPLES / "plan.toml"])
    assert len(a) == 64 and a != files_digest([EXAMPLES / "prices.csv"])


# ------------------------------------------------------------------------ CLI


def test_cli_recommend(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "rec.json"
    code = main([
        "recommend", "--plan", str(EXAMPLES / "plan.toml"), "--ledger", str(EXAMPLES / "ledger.csv"),
        "--prices", str(EXAMPLES / "prices.csv"), "--as-of", "2026-12-18", "--cash", "1000",
        "--json", str(out),
    ])
    assert code == 0
    assert "Orders:" in capsys.readouterr().out
    rec = Recommendation.model_validate_json(out.read_text())
    assert rec.cash_inflow == 1000 and rec.inputs_digest is not None


def test_cli_holdings(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["holdings", "--ledger", str(EXAMPLES / "ledger.csv")]) == 0
    text = capsys.readouterr().out
    assert "In transit since 2026-12-14" in text and "total" in text


def test_cli_schema(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema", "--out", str(tmp_path)]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 5


def test_cli_reports_input_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.copy(EXAMPLES / "plan.toml", tmp_path / "plan.toml")
    ledger = write(tmp_path / "ledger.csv", "date,kind,isin,units,amount\n2026-02-01,sell,ZZ0000000016,5,600\n")
    code = main([
        "recommend", "--plan", str(tmp_path / "plan.toml"), "--ledger", str(ledger),
        "--prices", str(EXAMPLES / "prices.csv"), "--as-of", "2026-12-18",
    ])
    assert code == 2
    assert "ledger.csv:2: sell of 5 units" in capsys.readouterr().err
    assert main(["holdings", "--ledger", str(tmp_path / "missing.csv")]) == 2
