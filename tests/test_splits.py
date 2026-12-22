"""Splits: the units change; the cost, the dates and the value do not (KNOWN_ISSUES M15)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_bot import LEDGER, PLAN, PRICES, SCV, TREND, WORLD

from aquifer.bookkeeping import make_operation, preview, simulate_sale
from aquifer.bot.render import render_history, render_preview
from aquifer.cli import main
from aquifer.contracts.ledger import Operation
from aquifer.contracts.prices import PriceQuote
from aquifer.holdings import LedgerError, replay
from aquifer.io import load_ledger, load_plan
from aquifer.valuation import latest_prices, value
from aquifer.workspace import init_workspace

D = dt.date


def buy(date: str, units: float, amount: float, isin: str = SCV) -> Operation:
    return Operation(date=D.fromisoformat(date), kind="buy", isin=isin, units=units, amount=amount)


def split(date: str, ratio: float, isin: str = SCV) -> Operation:
    return Operation(date=D.fromisoformat(date), kind="split", isin=isin, units=ratio)


def quote(date: str, price: float, isin: str = SCV) -> PriceQuote:
    return PriceQuote(isin=isin, date=D.fromisoformat(date), price=price)


def test_a_split_keeps_cost_and_dates_and_is_no_disposal() -> None:
    h = replay([buy("2024-01-02", 3, 300), buy("2025-01-02", 1, 150), split("2025-06-01", 10)])
    assert [(x.acquired, x.units, x.cost) for x in h.lots] == [
        (D(2024, 1, 2), 30, 300), (D(2025, 1, 2), 10, 150)]
    assert h.disposals == () and h.splits[0].ratio == 10


def test_a_sale_after_a_split_uses_the_old_cost() -> None:
    ops = [buy("2024-01-02", 4, 400), split("2025-06-01", 10),
           Operation(date=D(2025, 7, 1), kind="sell", isin=SCV, units=20, amount=300)]
    h = replay(ops)
    assert h.disposals[0].gain == pytest.approx(100.0) and h.units(SCV) == 20


def test_a_reverse_split_and_an_order_typed_late() -> None:
    late = [split("2025-06-01", 0.1), buy("2024-01-02", 40, 400), buy("2025-07-01", 1, 120)]
    assert replay(late).units(SCV) == pytest.approx(5.0)


def test_money_in_transit_is_not_split() -> None:
    ops = [buy("2024-01-02", 10, 500, WORLD), buy("2024-01-02", 1, 100, TREND),
           Operation(date=D(2025, 5, 30), kind="transfer_out", isin=WORLD, units=10, amount=900,
                     counterparty=TREND),
           split("2025-06-01", 4, TREND),
           Operation(date=D(2025, 6, 3), kind="transfer_in", isin=TREND, units=36,
                     counterparty=WORLD)]
    h = replay(ops)
    assert h.units(TREND) == 40 and h.cost_basis(TREND) == pytest.approx(600.0)


def test_a_split_of_nothing_is_refused() -> None:
    with pytest.raises(LedgerError, match="no units were held"):
        replay([split("2025-06-01", 10)])


@pytest.mark.parametrize("bad", [{"units": 1}, {"units": 10, "amount": 5},
                                 {"units": 10, "counterparty": WORLD}])
def test_what_a_split_cannot_have(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Operation.model_validate({"date": "2025-06-01", "kind": "split", "isin": SCV, **bad})


def test_a_price_from_before_the_split_is_converted_only_from_that_day() -> None:
    splits = replay([buy("2024-01-02", 1, 100), split("2025-06-10", 10)]).splits
    old, new = quote("2025-06-09", 200), quote("2025-06-10", 21)
    assert latest_prices([old], D(2025, 6, 10), splits)[SCV].price == 20
    assert latest_prices([old], D(2025, 6, 9), splits)[SCV].price == 200
    assert latest_prices([old, new], D(2025, 6, 11), splits)[SCV].price == 21


def test_the_value_does_not_move_on_the_day_of_the_split(home: Path) -> None:
    plan = load_plan(home / "plan.toml")
    ops = [buy("2024-01-02", 25, 1500), split("2026-12-18", 5)]
    prices = [quote("2026-12-17", 80)]
    totals = [value(plan, replay(ops, day), prices, day).total
              for day in (D(2026, 12, 17), D(2026, 12, 18))]
    assert totals == [2000.0, 2000.0]
    sim = simulate_sale(plan, ops, prices, "scv", D(2026, 12, 18), units=125)
    assert sim.proceeds == 2000.0 and sim.gain == 500.0


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    init_workspace(root)
    (root / "plan.toml").write_text(PLAN)
    (root / "prices.csv").write_text(PRICES)
    (root / "ledger.csv").write_text(LEDGER)
    return root


def test_recording_a_split_from_the_command_line(home: Path,
                                                 capsys: pytest.CaptureFixture[str]) -> None:
    args = ["split", "scv", "10", "--date", "2026-12-18", "-y", "--home", str(home)]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "Split of Small cap value ETF (scv): 10 new units for each old one" in out
    assert "-> " in out and "80.0000 of 2026-12-17, is from before the split" in out
    assert "counts as 8.0000 per unit" in out
    last = load_ledger(home / "ledger.csv").operations[-1]
    assert (last.kind, last.units, last.amount) == ("split", 10, None)
    assert main(["status", "--as-of", "2026-12-18", "--home", str(home)]) == 0
    assert main(["undo", "-y", "--home", str(home)]) == 0


def test_a_split_reads_well_in_spanish(home: Path) -> None:
    plan = load_plan(home / "plan.toml")
    ops = load_ledger(home / "ledger.csv").operations
    op = make_operation(plan, "split", "scv", 0.1, None, D(2026, 12, 18))
    shown = render_preview("es", plan, preview(plan, ops, [quote("2026-12-17", 80)], op, op.date))
    assert "Split de scv el 18/12/2026: 0,1 participaciones nuevas por cada antigua" in shown
    assert "cuenta como 800,0000" in shown
    assert "split scv 0,1" in render_history("es", plan, [op])
