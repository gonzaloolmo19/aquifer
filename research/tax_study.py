r"""When should a factor ETF with embedded gains be sold to rebalance? (KNOWN_ISSUES R19)

Backs the numbers quoted in ``docs/TAX.md``. Needs the data written by
``research/fetch_shield_data.py``::

    python research/fetch_shield_data.py
    PYTHONPATH=src python research/tax_study.py [--history-only]

Same portfolio, data and execution as ``research/shield_study.py``: a world equity fund and a
trend fund that transfer tax-free between them (art. 94.1.a LIRPF), and two factor ETFs (small
cap value, momentum) whose sale is taxed. Every holding is kept as FIFO lots (art. 37.2
LIRPF); a transfer carries its lots, with their dates and cost, to the destination fund.

The rule under test (Leland 2000, §VIII(b)): a capital-gains tax is an extra one-way cost on
selling, ``k_sell = k + φ·τ·g``, with ``τ`` the marginal rate on this year's savings base,
``g`` the gain per EUR of the FIFO lots that would be sold, and ``φ`` how much of the tax is a
true cost rather than a prepayment (1 = full). The upper edge of the no-trade band of each
**component** (a closed transfer group, or a locked ETF) is the Leland band computed with
``k_sell``. Above it the component sells, taxed, down to its inner buffer; the proceeds become
cash that the unchanged engine then places. Inside it nothing is sold, as today.

Policies:
- never sell (the engine today: locked ETFs only get new cash);
- the tax-aware rule with φ = 1, 0.5;
- ignore the tax: ETFs and the fund group sell at their plain cost band, paying the tax;
- yearly back to target: each December every overweight component sells to its target.

A robustness check removes the ETFs' factor premia (each earns the world's mean return), to
separate the cost of the tax from the cost of selling the assets that drift up on average.

Taxes: the 2026 savings scale with a yearly base (``aquifer.tax``); net losses of a year are
lost, not carried forward. A sale's tax is paid at once out of its proceeds. At the end the
portfolio is liquidated at a flat 21 % on the net gain (a sale spread over a few years).

Metrics, paired across policies on the same paths:
- Δ after-tax final wealth (liquidated), and the same as a yearly rate;
- Δ pre-tax final wealth (never liquidated, e.g. inherited: art. 33.3.b LIRPF);
- the engine's own objective: tracking-error loss λ·(x−w)'Σ(x−w) in bp per year;
- ``net bp/yr`` = Δ after-tax yearly rate − Δ loss: Leland's criterion, higher is better;
- taxes paid before the end, and taxable sales per year.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from typing import Final

import numpy as np
from numpy.typing import NDArray
from shield_study import (
    AVERSION,
    COSTS,
    FIXED_COST,
    GROUPS,
    BLOCK,
    MOM,
    OUT_OF_MARKET,
    SCV,
    SEED,
    TRANSFER_COST,
    WORLD,
    Setup,
    asset_returns,
    load,
)

from aquifer.engine.leland import impulse_band
from aquifer.engine.rebalance import RebalanceConfig, plan_rebalance
from aquifer.tax import SAVINGS_SCALE, incremental_tax

FloatArray = NDArray[np.float64]

PATHS: Final = 1000
LIQUIDATION_RATE: Final = 0.21
#: Components: the fund group (world + trend) and each ETF.
COMPONENTS: Final = ((0, 3), (SCV,), (MOM,))


# ------------------------------------------------------------------------------- lots


@dataclass
class Book:
    """FIFO lots per asset as ``[acquired month, cost, value]`` rows, oldest first."""

    lots: list[list[list[float]]] = field(default_factory=lambda: [[] for _ in range(4)])

    def grow(self, i: int, factor: float) -> None:
        for lot in self.lots[i]:
            lot[2] *= factor

    def value(self, i: int) -> float:
        return math.fsum(lot[2] for lot in self.lots[i])

    def gain(self, i: int) -> float:
        return math.fsum(lot[2] - lot[1] for lot in self.lots[i])

    def buy(self, i: int, month: int, amount: float) -> None:
        if amount > 0.0:
            self.lots[i].append([float(month), amount, amount])

    def take(self, i: int, amount: float) -> list[list[float]]:
        """Remove ``amount`` EUR of value, oldest lots first; return the removed parts."""
        out: list[list[float]] = []
        left = amount
        book = self.lots[i]
        while left > 1e-9 and book:
            lot = book[0]
            if lot[2] <= left:
                out.append(book.pop(0))
                left -= lot[2]
            else:
                share = left / lot[2]
                out.append([lot[0], lot[1] * share, left])
                lot[1] -= lot[1] * share
                lot[2] -= left
                left = 0.0
        return out

    def peek_gain(self, i: int, amount: float) -> float:
        """Gain per EUR of selling ``amount`` EUR, oldest lots first (without selling)."""
        left, gain, sold = amount, 0.0, 0.0
        for _, cost, val in self.lots[i]:
            if left <= 1e-9:
                break
            part = min(val, left)
            gain += (val - cost) * part / val
            sold += part
            left -= part
        return gain / sold if sold > 0.0 else 0.0

    def receive(self, i: int, parts: list[list[float]]) -> None:
        """Lots moved by a tax-free transfer keep their date and cost (art. 94.1.a)."""
        self.lots[i].extend(parts)
        self.lots[i].sort(key=lambda lot: lot[0])


def marginal_rate(base: float) -> float:
    """Rate on the next EUR of gain, given this year's base so far."""
    for upper, rate in SAVINGS_SCALE:
        if base < upper:
            return rate
    return SAVINGS_SCALE[-1][1]


# ---------------------------------------------------------------------------- policies


@dataclass
class State:
    book: Book
    ytd_base: float = 0.0
    taxes: float = 0.0
    taxable_sales: int = 0


#: A rule returns the EUR amount each asset sells, taxed, before the engine runs.
Rule = Callable[[FloatArray, float, int, State, Setup], FloatArray]


def _engine(values: FloatArray, cash: float, setup: Setup) -> FloatArray:
    cfg = RebalanceConfig(allow_sales=True, tracking_aversion=AVERSION, fixed_cost=FIXED_COST,
                          transfer_cost=TRANSFER_COST)
    return plan_rebalance(setup.target, values, cash, COSTS, cfg, group_ids=GROUPS).final_values


def _cheapest_first(members: tuple[int, ...], v: FloatArray, state: State, amount: float
                    ) -> FloatArray:
    """Split a component's sale over its members, lowest gain per EUR first."""
    out = np.zeros(4)
    order = sorted(members, key=lambda i: state.book.peek_gain(i, min(amount, float(v[i]))))
    left = amount
    for i in order:
        part = min(left, float(v[i]))
        out[i] = part
        left -= part
        if left <= 1e-9:
            break
    return out


def never(v: FloatArray, cash: float, t: int, state: State, s: Setup) -> FloatArray:
    return np.zeros(4)


def tax_aware(phi: float = 1.0, ignore_tax: bool = False) -> Rule:
    """Sell a component above its Leland band with ``k + φ·τ·g`` down to its inner buffer."""

    def rule(v: FloatArray, cash: float, t: int, state: State, s: Setup) -> FloatArray:
        total = float(v.sum()) + cash
        out = np.zeros(4)
        tau = marginal_rate(state.ytd_base)
        f = FIXED_COST / total
        for members in COMPONENTS:
            idx = list(members)
            w = float(s.target[idx].sum())
            p = float(v[idx].sum()) / total
            excess = (p - w) * total
            if excess <= 0.0:
                continue
            split = _cheapest_first(members, v, state, excess)
            g = sum(state.book.peek_gain(i, split[i]) * split[i] for i in idx) / excess
            k = float(np.dot(COSTS[idx], split[idx])) / excess
            k_sell = k if ignore_tax else k + phi * tau * max(g, 0.0)
            outer, inner = impulse_band(w, max(k_sell, 1e-6), AVERSION, f)
            if p > w + outer:
                amount = (p - w - inner) * total
                out += _cheapest_first(members, v, state, amount)
        return out

    return rule


def yearly(v: FloatArray, cash: float, t: int, state: State, s: Setup) -> FloatArray:
    out = np.zeros(4)
    if t % 12 != 11:
        return out
    total = float(v.sum()) + cash
    for members in COMPONENTS:
        idx = list(members)
        excess = float(v[idx].sum()) - float(s.target[idx].sum()) * total
        if excess > 0.0:
            out += _cheapest_first(members, v, state, excess)
    return out


RULES: Final[dict[str, Rule]] = {
    "never sell (engine today)": never,
    "tax-aware Leland, phi=1": tax_aware(1.0),
    "tax-aware Leland, phi=0.5": tax_aware(0.5),
    "ignore the tax (plain bands)": tax_aware(ignore_tax=True),
    "yearly back to target": yearly,
}
BASELINE: Final = "never sell (engine today)"


# -------------------------------------------------------------------------- simulation


@dataclass(frozen=True)
class Outcome:
    after_tax: float
    pre_tax: float
    loss_bp: float
    taxes: float
    sales_per_year: float
    max_etf_weight: float


def run(rule: Rule, r: FloatArray, rf: FloatArray, setup: Setup, sigma: FloatArray) -> Outcome:
    state = State(Book())
    v = setup.start * setup.target
    for i in range(4):
        state.book.buy(i, -1, float(v[i]))
    transit = np.zeros(4)
    loss = 0.0
    max_etf = 0.0
    for t in range(r.shape[0]):
        if t % 12 == 0:
            state.ytd_base = 0.0
        new = v * (1.0 + r[t]) - transit * OUT_OF_MARKET * (r[t] - rf[t])
        for i in range(4):
            if v[i] > 0.0:
                state.book.grow(i, new[i] / v[i])
        v = new
        cash = setup.monthly

        sells = rule(v, cash, t, state, setup)
        if sells.sum() > 0.0:
            state.taxable_sales += 1
            gain = 0.0
            for i in np.flatnonzero(sells > 0.0).tolist():
                parts = state.book.take(i, float(sells[i]))
                gain += math.fsum(p[2] - p[1] for p in parts)
            tax = incremental_tax(gain, state.ytd_base)
            state.ytd_base += gain
            state.taxes += tax
            v = v - sells
            cash += float(sells.sum()) - tax
        max_etf = max(max_etf, float(v[[SCV, MOM]].max()) / (float(v.sum()) + cash))

        x = _engine(v, cash, setup)
        diff = x - v
        transfers: list[list[float]] = []
        out = diff < -1e-7 * float(x.sum())  # below this it is solver noise
        for i in np.flatnonzero(out).tolist():
            transfers.extend(state.book.take(i, float(-diff[i])))
        sold = float(-diff[out].sum())
        buys = np.maximum(diff, 0.0)
        group_buys = buys * (GROUPS >= 0)
        moved = 0.0
        if sold > 0.0 and group_buys.sum() > 0.0:
            share = group_buys / group_buys.sum()
            for i in np.flatnonzero(share > 0.0).tolist():
                parts = [[d, c * share[i], val * share[i]] for d, c, val in transfers]
                state.book.receive(i, parts)
            moved = sold
            transit = sold * share
        else:
            transit = np.zeros(4)
        fresh = buys.copy()
        if moved > 0.0:
            fresh -= moved * share
        for i in range(4):
            state.book.buy(i, t, float(max(fresh[i], 0.0)))
        gap = x / x.sum() - setup.target
        loss += AVERSION * float(gap @ sigma @ gap)
        v = x

    total = float(v.sum())
    gains = sum(state.book.gain(i) for i in range(4))
    years = r.shape[0] / 12.0
    return Outcome(
        after_tax=total - LIQUIDATION_RATE * max(gains, 0.0),
        pre_tax=total,
        loss_bp=loss / r.shape[0] * 1e4,
        taxes=state.taxes,
        sales_per_year=state.taxable_sales / years,
        max_etf_weight=max_etf,
    )


#: label -> (setup, years, keep the ETFs' factor premia)
SETUPS: Final[dict[str, tuple[Setup, int, bool]]] = {
    "base: 500 EUR/month on 50k, 20 years": (Setup(), 20, True),
    "large portfolio: 500 EUR/month on 300k, 20 years": (Setup(start=300_000.0), 20, True),
    "no contributions, 100k, 20 years": (Setup(start=100_000.0, monthly=0.0), 20, True),
    "base, 30 years": (Setup(), 30, True),
    "large portfolio, premia removed": (Setup(start=300_000.0), 20, False),
    "no contributions, premia removed": (Setup(start=100_000.0, monthly=0.0), 20, False),
}


def returns(setup: Setup, premia: bool) -> tuple[FloatArray, FloatArray]:
    """Risk-free rate and asset returns; without premia each ETF earns the world's mean."""
    _, rf, raw = load()
    r = asset_returns(rf, raw, setup.drag)
    if not premia:
        for j in (SCV, MOM):
            r[:, j] += r[:, WORLD].mean() - r[:, j].mean()
    return rf, r


Job = tuple[str, str, Setup, bool, NDArray[np.int64]]


def _job(args: Job) -> tuple[str, str, list[Outcome]]:
    label, name, setup, premia, idx = args
    rf, r = returns(setup, premia)
    sigma = np.cov(r.T) * 12.0
    return label, name, [run(RULES[name], r[i], rf[i], setup, sigma) for i in idx]


def _row(name: str, o: list[Outcome], ref: list[Outcome], years: float) -> str:
    d_after = np.array([a.after_tax / b.after_tax - 1.0 for a, b in zip(o, ref)])
    rate = np.array([math.log(a.after_tax / b.after_tax) / years for a, b in zip(o, ref)])
    d_pre = np.array([a.pre_tax / b.pre_tax - 1.0 for a, b in zip(o, ref)])
    d_loss = np.array([a.loss_bp - b.loss_bp for a, b in zip(o, ref)])
    net = rate * 1e4 - d_loss
    return (f"{name:<32}{d_after.mean():>9.2%}{(d_after > 1e-9).mean():>8.0%}"
            f"{d_pre.mean():>9.2%}{np.mean([x.loss_bp for x in o]):>9.2f}{net.mean():>9.2f}"
            f"{(net > 0).mean():>8.0%}{np.mean([x.taxes for x in o]):>10,.0f}"
            f"{np.mean([x.sales_per_year for x in o]):>8.2f}"
            f"{np.median([x.max_etf_weight for x in o]):>8.1%}")


HEAD: Final = (f"{'policy':<32}{'Δafter':>9}{'P(>)':>8}{'Δpre':>9}{'loss bp':>9}{'net bp':>9}"
               f"{'P(net>)':>8}{'taxes':>10}{'sales/y':>8}{'maxETF':>8}")


def main() -> None:
    months, rf, raw = load()
    base = Setup()
    r = asset_returns(rf, raw, base.drag)
    sigma = np.cov(r.T) * 12.0
    print(f"== Historical path ({months[0]} to {months[-1]}), base setup")
    print(HEAD)
    hist = {name: [run(rule, r, rf, base, sigma)] for name, rule in RULES.items()}
    for name in RULES:
        print(_row(name, hist[name], hist[BASELINE], r.shape[0] / 12.0))
    if "--history-only" in sys.argv:
        return

    rng = np.random.default_rng(SEED)
    jobs: list[Job] = []
    paths = {years: bootstrap(len(months), years, rng) for years in (20, 30)}
    for label, (setup, years, premia) in SETUPS.items():
        for chunk in np.array_split(paths[years], 16):
            jobs.extend((label, name, setup, premia, chunk) for name in RULES)
    results: dict[tuple[str, str], list[Outcome]] = {}
    with ProcessPoolExecutor() as pool:
        for label, name, outs in pool.map(_job, jobs):
            results.setdefault((label, name), []).extend(outs)
    for label, (_, years, _) in SETUPS.items():
        print(f"\n== Bootstrap, {PATHS} paths: {label}")
        print(HEAD)
        ref = results[(label, BASELINE)]
        for name in RULES:
            print(_row(name, results[(label, name)], ref, float(years)))


def bootstrap(n_months: int, years: int, rng: np.random.Generator) -> NDArray[np.int64]:
    """Stationary bootstrap indices (Politis & Romano 1994), mean block ``BLOCK`` months."""
    out = np.empty((PATHS, years * 12), dtype=np.int64)
    for p in range(PATHS):
        i = int(rng.integers(n_months))
        for t in range(years * 12):
            if t > 0 and rng.random() < 1.0 / BLOCK:
                i = int(rng.integers(n_months))
            elif t > 0:
                i = (i + 1) % n_months
            out[p, t] = i
    return out


if __name__ == "__main__":
    main()
