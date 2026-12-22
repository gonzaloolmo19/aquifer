r"""What to sell to raise cash: does the advice of ``aquifer.withdraw`` hold up over the years?

Backs the numbers in ``docs/WITHDRAW.md``. Needs only numpy and aquifer::

    PYTHONPATH=src python research/withdraw_study.py [SEED] [--premia] [--spreads]

Each path builds a portfolio for 10 years (20,000 EUR, then 500 EUR a month, placed by the
engine), raises a share of it in cash, free of tax, in one of several ways, and goes on for 15
years with the engine and the same market. About 80 seconds on 16 cores (set
OMP_NUM_THREADS=1). The advice only knows its own rough assumptions (6 %
growth, one volatility for every asset); the market follows the model of
``simulate_policies.py``. All the rules see the same paths.

Score, in EUR of the day of the withdrawal, against the advice (positive = the rule is worse):

* money: final wealth after selling everything at a flat 21 % on the gain;
* drift: price of the tracking error, ``lambda (x-w)'V(x-w)`` of the wealth per year;
* inherited: final wealth if it is never sold (art. 33.3.b LIRPF).

What to sell also decides which assets are kept, and 15 years of luck in them is ten times
larger than any tax effect. With equal expected returns that luck is zero on average, so it is
measured apart ("luck") and taken out of "money" and "inherited".
"""

from __future__ import annotations

import datetime as dt
import math
import sys
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.withdrawal import CashTransfer, WithdrawalPlan
from aquifer.engine.rebalance import plan_rebalance
from aquifer.withdraw import Assumptions, withdraw

FloatArray = NDArray[np.float64]

ISINS = ("ZZ0000000016", "ZZ0000000024", "ZZ0000000032", "ZZ0000000040")
NAMES = ("world", "emerging", "bonds", "small caps")
W = np.array([0.50, 0.10, 0.25, 0.15])
VOL = np.array([0.16, 0.20, 0.05, 0.20])
MEAN = np.array([0.07, 0.07, 0.025, 0.075])
#: By default every asset is expected to earn the same. Otherwise a rule that happens to sell the
#: bonds looks better only because it leaves more equity, which is more risk and not less tax.
PREMIA = "--premia" in sys.argv
CORR = np.array(
    [[1.0, 0.75, 0.1, 0.85], [0.75, 1.0, 0.1, 0.7], [0.1, 0.1, 1.0, 0.1], [0.85, 0.7, 0.1, 1.0]]
)
V = np.outer(VOL, VOL) * CORR
SETUPS = {"three funds and an ETF": ("fund", "fund", "fund", "etf"),
          "four ETFs": ("etf", "etf", "etf", "etf")}
SHARES = (0.05, 0.25)
LATER_CASH = (500.0, 0.0)
START, MONTHLY, TRANSFER_COST, GROWTH, FINAL_RATE = 20_000.0, 500.0, 0.0008, 0.06, 0.21
PATHS, BEFORE, AFTER = 96, 120, 180
SEED = next((int(a) for a in sys.argv[1:] if a.isdigit()), 3)
#: Columns of a result.
AFTER_TAX, DRIFT, INHERITED, LUCK, TAX, WORTH, FORESEEN = range(7)
#: Other prices of the drift, to check the one the advice assumes.
SPREADS = (0.07, 0.14) if "--spreads" in sys.argv else ()
RULES = ("advice", "advice, transfer first", "lowest_gain", "to_target", "proportional",
         *(f"advice, spread {s:.2f}" for s in SPREADS))


def month_day(month: int) -> dt.date:
    return dt.date(2016 + month // 12, month % 12 + 1, 15)


@dataclass
class Book:
    """FIFO lots ``[month, units, cost]`` per asset."""

    lots: list[list[list[float]]]

    def copy(self) -> Book:
        return Book([[list(lot) for lot in lots] for lots in self.lots])

    def values(self, price: FloatArray) -> FloatArray:
        return np.array([sum(lot[1] for lot in lots) for lots in self.lots]) * price

    def cost(self) -> float:
        return sum(lot[2] for lots in self.lots for lot in lots)

    def take(self, i: int, units: float) -> list[list[float]]:
        out: list[list[float]] = []
        lots = self.lots[i]
        while units > 1e-12 and lots:
            month, held, cost = lots[0]
            if held <= units:
                out.append(lots.pop(0))
                units -= held
            else:
                share = units / held
                out.append([month, units, cost * share])
                lots[0] = [month, held - units, cost * (1.0 - share)]
                units = 0.0
        return out

    def move(self, i: int, j: int, amount: float, price: FloatArray) -> None:
        for month, units, cost in self.take(i, amount / price[i]):
            arrived = units * price[i] * (1.0 - TRANSFER_COST) / price[j]
            self.lots[j].append([month, arrived, cost])
        self.lots[j].sort(key=lambda lot: lot[0])


def engine(book: Book, price: FloatArray, cash: float, month: int, plan: Plan) -> FloatArray:
    """Place ``cash`` and make the transfers the engine advises; the weights that result."""
    v = book.values(price)
    pf = plan.to_portfolio(dict(zip(ISINS, v.tolist())))
    out = plan_rebalance(W, v, cash, pf.costs, plan.policy.to_config(), group_ids=pf.group_ids)
    change = out.final_values - v
    sold = np.maximum(-change, 0.0)
    sold[sold < 0.01] = 0.0
    bought = np.maximum(change, 0.0)
    funds = bought * (pf.group_ids >= 0)
    for i in np.flatnonzero(sold).tolist():
        for j in np.flatnonzero(funds).tolist():
            book.move(i, j, float(sold[i] * funds[j] / funds.sum()), price)
    fresh = bought - (funds * sold.sum() / funds.sum() if sold.sum() > 0.0 else 0.0)
    for j in np.flatnonzero(fresh > 0.01).tolist():
        book.lots[j].append([float(month), float(fresh[j] / price[j]), float(fresh[j])])
    v = book.values(price)
    weights: FloatArray = v / v.sum()
    return weights


def make_plan(kinds: Sequence[str]) -> Plan:
    return Plan.model_validate({
        "schema_version": 1, "policy": {"transfer_cost": TRANSFER_COST, "fixed_cost": 2.0},
        "assets": [{"isin": i, "name": n, "kind": k, "target_weight": float(w),
                    "cost": 0.0005 if k == "etf" else 0.0}
                   for i, n, k, w in zip(ISINS, NAMES, kinds, W)]})


def carry_out(book: Book, way: WithdrawalPlan, price: FloatArray) -> None:
    def do(moves: Sequence[CashTransfer]) -> None:
        for m in moves:
            book.move(ISINS.index(m.source), ISINS.index(m.target), m.amount, price)
    do(way.before)
    for s in way.sales:
        book.take(ISINS.index(s.isin), s.amount / price[ISINS.index(s.isin)])


def later_life(book: Book, prices: FloatArray, cash: float, plan: Plan) -> tuple[float, ...]:
    """``(after tax, drift, inherited, luck)`` in EUR of the day of the withdrawal.

    ``luck`` is what the assets earned above the expected return: zero on average for any rule
    when they all have the same expected return, and most of the noise of the final wealth.
    """
    drift = luck = 0.0
    month = (1.0 + GROWTH) ** (1.0 / 12.0)
    x = engine(book, prices[0], 0.0, BEFORE, plan)
    for t in range(1, AFTER + 1):
        gap = x - W
        excess = book.values(prices[t]) - month * book.values(prices[t - 1])
        luck += float(excess.sum()) * month ** -t
        worth = float(book.values(prices[t]).sum())
        drift += (plan.policy.tracking_aversion * float(gap @ V @ gap) * worth / 12.0
                  / (1.0 + GROWTH) ** (t / 12.0))
        x = engine(book, prices[t], cash, BEFORE + t, plan)
    total = float(book.values(prices[AFTER]).sum())
    today = (1.0 + GROWTH) ** (-AFTER / 12.0)
    return ((total - FINAL_RATE * max(total - book.cost(), 0.0)) * today, drift, total * today,
            luck)


Row = tuple[tuple[str, float, float, str], tuple[float, ...]]


def path(args: tuple[int, str]) -> list[Row]:
    seed, setup = args
    rng = np.random.default_rng([SEED, seed // 2])  # paths in pairs of opposite shocks
    z = rng.standard_normal((BEFORE + AFTER + 1, W.size)) @ np.linalg.cholesky(CORR).T
    z *= 1.0 if seed % 2 else -1.0
    mean = MEAN if PREMIA else np.full(W.size, math.log1p(GROWTH))
    prices = 100.0 * np.exp(np.cumsum((mean - VOL**2 / 2) / 12 + z * VOL / math.sqrt(12), axis=0))
    base = make_plan(SETUPS[setup])
    book = Book([[] for _ in W])
    for t in range(BEFORE + 1):
        engine(book, prices[t], START if t == 0 else MONTHLY, t, base)
    now = prices[BEFORE]
    day = month_day(BEFORE)
    worth = float(book.values(now).sum())
    ops = [Operation(date=month_day(int(m)), kind="buy", isin=ISINS[i], units=u, amount=c)
           for i, lots in enumerate(book.lots) for m, u, c in lots]
    quotes = [PriceQuote(isin=i, date=day, price=float(q)) for i, q in zip(ISINS, now)]
    rows: list[Row] = []
    for share in SHARES:
        for cash in LATER_CASH:
            plan = base if cash == 0.0 else Plan.model_validate(
                {**base.model_dump(), "contribution": {"amount": cash}})
            told = withdraw(plan, ops, quotes, share * worth, day, Assumptions())
            ways = {"advice": told.best, "advice, transfer first": told.patient or told.best,
                    **told.alternatives}
            for spread in SPREADS:
                ways[f"advice, spread {spread:.2f}"] = withdraw(
                    plan, ops, quotes, share * worth, day, Assumptions(spread=spread)).best
            seen: dict[tuple[object, ...], tuple[float, ...]] = {}
            for rule in RULES:
                way = ways[rule]
                if (way.before, way.sales) not in seen:
                    after = book.copy()
                    carry_out(after, way, now)
                    seen[way.before, way.sales] = later_life(after, prices[BEFORE:], cash, plan)
                life = seen[way.before, way.sales]
                rows.append(((setup, share, cash, rule), (*life, ways[rule].tax, worth,
                                                          ways[rule].cost)))
    return rows


def main() -> None:
    jobs = [(s, setup) for s in range(PATHS) for setup in SETUPS]
    table: dict[tuple[str, float, float, str], list[tuple[float, ...]]] = {}
    with ProcessPoolExecutor() as pool:
        for rows in pool.map(path, jobs, chunksize=2):
            for key, values in rows:
                table.setdefault(key, []).append(values)
    print("EUR worse than the advice, mean over the paths +- standard error")
    for setup in SETUPS:
        for share in SHARES:
            for cash in LATER_CASH:
                ref = np.array(table[setup, share, cash, "advice"])
                print(f"\n== {setup}; {share:.0%} of {ref[:, WORTH].mean():,.0f} EUR; "
                      f"{cash:.0f} EUR/month afterwards")
                print(f"{'rule':24}{'tax now':>9}{'money':>9}{'drift':>8}{'both':>16}"
                      f"{'worse in':>10}{'foreseen':>10}{'inherited':>11}{'luck':>16}")
                for rule in RULES:
                    a = np.array(table[setup, share, cash, rule])
                    luck = np.zeros(len(a)) if PREMIA else ref[:, LUCK] - a[:, LUCK]
                    money = ref[:, AFTER_TAX] - a[:, AFTER_TAX] - (1.0 - FINAL_RATE) * luck
                    drift, kept = a[:, DRIFT] - ref[:, DRIFT], ref[:, INHERITED] - a[:, INHERITED] - luck
                    both = money + drift
                    error, chance = (y.reshape(-1, 2).mean(axis=1).std(ddof=1)
                                     / math.sqrt(PATHS / 2) for y in (both, luck))
                    print(f"{rule:24}{a[:, TAX].mean():9.0f}{money.mean():9.0f}{drift.mean():8.0f}"
                          f"{both.mean():9.0f} +-{error:4.0f}"
                          f"{(both > 1.0).mean():10.0%}{(a[:, FORESEEN] - ref[:, FORESEEN]).mean():10.0f}"
                          f"{kept.mean():11.0f}{luck.mean():9.0f} +-{chance:4.0f}")


if __name__ == "__main__":
    main()
