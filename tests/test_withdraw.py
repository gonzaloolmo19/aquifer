"""What to sell to raise cash (docs/WITHDRAW.md)."""

from __future__ import annotations

import datetime as dt
import itertools
import math
from pathlib import Path

import numpy as np
import pytest
from test_bot import FRIDAY, SCV, TREND, WORLD, home, make_bot  # noqa: F401
from test_service import Clock, Web

from aquifer.bookkeeping import OperationError
from aquifer.bot.i18n import t
from aquifer.bot.render import render_withdrawal
from aquifer.cli import main
from aquifer.contracts import Operation, Plan, PriceQuote, Withdrawal
from aquifer.holdings import replay
from aquifer.service import Service, ServiceError
from aquifer.tax import savings_tax
from aquifer.valuation import value
from aquifer.withdraw import Assumptions, _problem, _Problem, _solve, withdraw
from aquifer.workspace import Workspace

TODAY = dt.date(2026, 12, 18)
FUND_B, FUND_C = TREND, SCV


def plan_of(*assets: tuple[str, str, float], monthly: float = 0.0, fixed: float = 0.0) -> Plan:
    return Plan.model_validate({
        "schema_version": 1, "policy": {"transfer_cost": 0.0008, "fixed_cost": fixed},
        **({"contribution": {"amount": monthly}} if monthly else {}),
        "assets": [{"isin": i, "name": i[-3:], "kind": k, "target_weight": w,
                    "cost": 0.0005 if k == "etf" else 0.0} for i, k, w in assets]})


def buy(isin: str, date: str, units: float, amount: float) -> Operation:
    return Operation(date=dt.date.fromisoformat(date), kind="buy", isin=isin, units=units,
                     amount=amount)


def at(price: float, *isins: str) -> list[PriceQuote]:
    return [PriceQuote(isin=i, date=TODAY, price=price) for i in isins]


def sold(w: Withdrawal) -> dict[str, float]:
    return {s.isin: s.amount for s in w.best.sales}


# ---------------------------------------------------------------------------- the decision


def test_among_funds_the_smallest_gain_is_sold_and_transfers_restore_the_targets() -> None:
    plan = plan_of((WORLD, "fund", 0.5), (FUND_B, "fund", 0.5))
    ops = [buy(WORLD, "2020-01-02", 100, 5_000), buy(FUND_B, "2020-01-02", 100, 9_900)]
    w = withdraw(plan, ops, at(100, WORLD, FUND_B), 4_000, TODAY)
    assert list(sold(w)) == [FUND_B]
    assert [(t.source, t.target) for t in w.best.after] == [(WORLD, FUND_B)]
    assert w.best.largest_gap < 0.05
    assert w.best.cost < min(w.alternatives["to_target"].cost, w.alternatives["proportional"].cost)


def test_the_cash_is_free_of_tax_and_the_withholding_is_told_apart() -> None:
    plan = plan_of((WORLD, "fund", 1.0))
    w = withdraw(plan, [buy(WORLD, "2020-01-02", 1_000, 50_000)], at(100, WORLD), 20_000, TODAY)
    best = w.best
    assert best.tax == pytest.approx(savings_tax(best.gain))
    assert best.gross - best.fees - best.tax == pytest.approx(20_000, abs=0.01)
    assert best.sales[0].withheld == pytest.approx(0.19 * best.gain)
    assert best.arrives - best.set_aside == pytest.approx(20_000, abs=0.01)
    assert best.set_aside > 0.0  # part of the gain is taxed at 21 %


def test_an_etf_withholds_nothing_and_its_drift_can_outweigh_the_tax() -> None:
    plan = plan_of((WORLD, "etf", 0.5), (FUND_B, "etf", 0.5))
    ops = [buy(WORLD, "2020-01-02", 100, 9_000), buy(FUND_B, "2020-01-02", 100, 10_000)]
    prices = at(100, WORLD, FUND_B)
    alone = withdraw(plan, ops, prices, 6_000, TODAY)
    assert sum(s.withheld for s in alone.best.sales) == 0.0
    assert alone.best.set_aside == pytest.approx(alone.best.tax)
    assert WORLD in sold(alone) and alone.best.after == ()
    assert set(s.isin for s in alone.alternatives["lowest_gain"].sales) == {FUND_B}
    # If contributions will soon correct the drift, only the tax is left to care about.
    helped = plan_of((WORLD, "etf", 0.5), (FUND_B, "etf", 0.5), monthly=5_000)
    assert set(sold(withdraw(helped, ops, prices, 6_000, TODAY))) == {FUND_B}


def test_the_oldest_units_are_moved_away_first_only_when_it_pays() -> None:
    plan = plan_of((WORLD, "fund", 0.5), (FUND_B, "fund", 0.5))
    ops = [buy(WORLD, "2015-01-02", 100, 3_000), buy(WORLD, "2026-06-01", 100, 9_900),
           buy(FUND_B, "2015-01-02", 200, 6_000)]
    w = withdraw(plan, ops, at(100, WORLD, FUND_B), 8_000, TODAY)
    assert w.patient is not None
    first = w.patient.before[0]
    assert (first.source, first.target) == (WORLD, FUND_B)
    assert first.amount == pytest.approx(10_000)
    assert w.patient.gain == pytest.approx(80, abs=1) and w.best.gain > 4_000
    young = [buy(WORLD, "2026-06-01", 100, 9_900), buy(FUND_B, "2026-06-01", 100, 9_900)]
    assert withdraw(plan, young, at(100, WORLD, FUND_B), 5_000, TODAY).patient is None


def test_losses_count_only_outside_the_repurchase_window() -> None:
    plan = plan_of((WORLD, "etf", 0.5), (FUND_B, "etf", 0.5))
    old = [buy(WORLD, "2024-01-02", 100, 12_000), buy(FUND_B, "2024-01-02", 100, 9_000)]
    prices = at(100, WORLD, FUND_B)
    w = withdraw(plan, old, prices, 2_000, TODAY)
    assert w.best.gain < 0.0 and w.best.tax == 0.0
    assert [getattr(n, "code", None) for n in w.warnings] == ["loss_rule"]
    recent = [*old, buy(WORLD, "2026-12-01", 1, 100)]
    assert withdraw(plan, recent, prices, 2_000, TODAY).best.gain >= 0.0


def test_a_loss_refilled_by_a_transfer_is_pointed_out() -> None:
    plan = plan_of((WORLD, "fund", 0.5), (FUND_B, "fund", 0.5))
    ops = [buy(WORLD, "2020-01-02", 100, 12_000), buy(FUND_B, "2020-01-02", 100, 5_000)]
    w = withdraw(plan, ops, at(100, WORLD, FUND_B), 6_000, TODAY)
    assert [t.target for t in w.best.after] == [WORLD]
    assert "loss_refill" in [getattr(n, "code", None) for n in w.warnings]


def test_waiting_for_january_uses_the_low_bracket_twice() -> None:
    plan = plan_of((WORLD, "fund", 1.0))
    ops = [buy(WORLD, "2020-01-02", 1_000, 50_000)]
    w = withdraw(plan, ops, at(100, WORLD), 20_000, TODAY)
    assert 0.0 < w.next_year_share < 1.0
    # 2 % less on everything above 6,000 EUR, up to 6,000 EUR
    assert w.next_year_saving == pytest.approx(0.02 * min(w.best.gain - 6_000, 6_000), abs=2)
    assert withdraw(plan, ops, at(100, WORLD), 2_000, TODAY).next_year_saving == 0.0
    march = [PriceQuote(isin=WORLD, date=dt.date(2026, 3, 18), price=100)]
    assert withdraw(plan, ops, march, 20_000, march[0].date).next_year_saving == 0.0


def test_money_in_transit_is_not_moved_on_without_a_warning() -> None:
    plan = plan_of((WORLD, "fund", 0.4), (FUND_B, "fund", 0.3), (FUND_C, "fund", 0.3), fixed=2.0)
    ops = [buy(WORLD, "2016-01-02", 400, 9_000), buy(FUND_C, "2016-01-02", 100, 9_900),
           Operation(date=dt.date(2026, 12, 17), kind="transfer_out", isin=WORLD, units=300,
                     amount=30_000, counterparty=FUND_B)]
    w = withdraw(plan, ops, at(100, WORLD, FUND_B, FUND_C), 9_000, TODAY)
    leaving = sum(t.amount for t in w.best.after if t.source == FUND_B)
    told = [n for n in w.warnings if getattr(n, "code", None) == "not_settled"]
    assert leaving > 0.0 and len(told) == 1
    assert told[0].fields["amount"] == pytest.approx(leaving)  # type: ignore[union-attr]
    assert told[0].fields["settled"] == 0.0  # type: ignore[union-attr]


def test_what_cannot_be_raised_is_refused() -> None:
    plan = plan_of((WORLD, "fund", 1.0))
    ops, prices = [buy(WORLD, "2020-01-02", 100, 5_000)], at(100, WORLD)
    for amount, years, text in ((9_900, 15, "9,050.00"), (0, 15, "positive"),
                                (math.nan, 15, "positive"), (100, -1, "years"),
                                (100, math.inf, "years")):
        with pytest.raises(OperationError, match=text):
            withdraw(plan, ops, prices, amount, TODAY, Assumptions(years))
    everything = withdraw(plan, ops, prices, 9_050, TODAY)
    assert everything.best.gross == pytest.approx(10_000, abs=0.01)


# ------------------------------------------------------------------------------ the search


def random_problem(rng: np.random.Generator) -> _Problem:
    kinds = rng.choice(["fund", "etf"], 3)
    weights = rng.dirichlet([3, 3, 3]).round(2)
    weights[2] = round(1.0 - weights[0] - weights[1], 2)
    isins = (WORLD, FUND_B, FUND_C)
    plan = plan_of(*((i, str(k), float(w)) for i, k, w in zip(isins, kinds, weights)),
                   monthly=float(rng.choice([0, 300])), fixed=2.0)
    ops = [buy(i, f"{2016 + 2 * n}-01-02", float(u), float(u * c))
           for i in isins for n, (u, c) in enumerate(
               zip(rng.uniform(20, 200, 3), np.sort(rng.uniform(30, 110, 3))))]
    holdings = replay(ops, TODAY)
    valuation = value(plan, holdings, at(100, *isins), TODAY)
    return _problem(plan, holdings, valuation, valuation.total * float(rng.uniform(0.03, 0.6)),
                    Assumptions())


@pytest.mark.parametrize("seed", range(12))
def test_no_combination_of_sales_is_clearly_better(seed: int) -> None:
    p = random_problem(np.random.default_rng([20261222, seed]))
    x = _solve(p)
    assert p.raised(x) == pytest.approx(p.net, abs=0.01)
    assert all(-1e-9 <= a <= s.sellable + 1e-6 for a, s in zip(x, p.stocks))
    grid = np.linspace(0.0, 1.0, 26)
    found = math.inf
    for a, b, last in itertools.product(grid, grid, range(3)):
        free = [i for i in range(3) if i != last]
        y = [0.0] * 3
        y[free[0]] = min(a * 1.4 * p.net, p.stocks[free[0]].sellable)
        y[free[1]] = min(b * 1.4 * p.net, p.stocks[free[1]].sellable)
        if p.settle(y, last):
            found = min(found, p.cost(y))
    assert p.cost(x) <= found + max(1.0, 5e-4 * p.net)


# ---------------------------------------------------------------------------- the surfaces


def test_every_sentence_exists_in_both_languages() -> None:
    plan = plan_of((WORLD, "fund", 0.5), (FUND_B, "fund", 0.5), monthly=100)
    ops = [buy(WORLD, "2015-01-02", 300, 3_000), buy(WORLD, "2026-06-01", 300, 29_000),
           buy(FUND_B, "2015-01-02", 600, 6_000)]
    w = withdraw(plan, ops, at(100, WORLD, FUND_B), 28_000, TODAY)
    es, en = render_withdrawal("es", plan, w), render_withdrawal("en", plan, w)
    assert "1. Antes, traspasa" in es and "1. Transfer" in en
    assert "Comparado con esto" in es and "a partir del 1 de enero" in es
    assert "Guárdala" in es and "from 1 January" in en
    order = es[es.index("⏳"):]
    assert order.index("traspasa") < order.index("2. Vende")


def test_the_command_line(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = (home / "ledger.csv").read_text()
    args = ["withdraw", "--home", str(home), "--as-of", "2026-12-18"]
    assert main([*args, "1000"]) == 0
    out = capsys.readouterr().out
    assert "To have 1,000.00 EUR free of tax" in out and "Sell" in out and "Tax:" in out
    assert main([*args, "1000", "--lang", "es", "--years", "3"]) == 0
    assert "sigue invertido 3 años" in capsys.readouterr().out
    assert main([*args, "99999"]) == 2
    assert "cannot be raised" in capsys.readouterr().err
    assert (home / "ledger.csv").read_text() == before


def test_in_the_chat(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    for text in ("/retirar 1000", "/withdraw 1.000 €", "/retirar 1000 5", "/retirar",
                 "/retirar mucho", "/retirar 99999"):
        fake.message(text)
    bot.poll(0)
    texts = fake.texts()
    assert texts[0].startswith("💶 Para tener 1.000,00 € libres de impuestos")
    assert texts[1] == texts[0] and "invertido 5 años" in texts[2]
    assert texts[3] == t("es", "usage_withdraw")
    assert "No se" in texts[5] or "no se" in texts[5]


def test_through_the_service(home: Path) -> None:
    svc = Service(Workspace.locate(home), Clock(), Web({}), pause=0.0)
    advice = svc.plan_withdrawal(1_000)
    assert advice.advice.best.arrives - advice.advice.best.set_aside == pytest.approx(1_000, abs=.01)
    assert "Sell" in advice.summary
    assert svc.plan_withdrawal(1_000, 5).advice.years == 5
    with pytest.raises(ServiceError, match="cannot be raised"):
        svc.plan_withdrawal(1e6)
