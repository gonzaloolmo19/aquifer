r"""What to sell to raise cash, so that the rest is worth the most in the long run.

Full derivation, sources and simulation: ``docs/WITHDRAW.md``.

**Tax.** Sell ``S`` EUR with a gain ``g`` to keep ``N`` after the tax ``T(g)``. The rest grows
by a factor ``G`` and is taxed at a rate ``r`` at the end. In EUR of today, what the sale costs is

.. math::  (1 - r + r/G)\,T(g) - (r/G)\,g + \text{constant}

It depends on **the total gain only**, not on where it comes from: the tax paid now, minus the
later tax it saves. With ``r`` near today's rate and any growth it rises with ``g``, so tax
alone says: realise as little gain as possible.

**Drift.** Funds go back to target with tax-free transfers, so it does not matter which of
them is sold. What cannot be undone is the weight of each ETF and of each closed group of
funds. Being off target costs ``λ·s²·Σe²`` of the wealth per year, the engine's price of
tracking error with one relative volatility ``s`` for every asset, until the contributions
correct it.

The advice minimises the sum of both, plus the trading costs. Since the oldest units are sold
first (FIFO) and often have the largest gain, the cost of selling an asset is not convex:
"a bit of everything" realises the *oldest* gains of every asset. The search is therefore
global (dynamic programming on a grid of amounts), then refined.

**Selling newer units.** The oldest units also leave first in a transfer (art. 94.1.a LIRPF)
and keep their date and cost. Moving them to another fund *before* selling lets the sale
reach the newer units. It takes days, so it is offered apart (``patient``).

Pure functions, no I/O. An estimate for decisions, not tax advice.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

import numpy as np
from numpy.typing import NDArray

from aquifer.alerts import components
from aquifer.bookkeeping import OperationError
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import AssetSpec, Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.withdrawal import (
    CashSale,
    CashTransfer,
    Strategy,
    Withdrawal,
    WithdrawalPlan,
)
from aquifer.holdings import Holdings, replay
from aquifer.notices import Notice, notice
from aquifer.tax import LOSS_WINDOW_MONTHS, incremental_tax, months_later, savings_tax
from aquifer.valuation import Valuation, ValuationError, check_operations, value
from aquifer.valuation import rebalance as engine_rebalance

__all__ = ["DEFAULT_YEARS", "Assumptions", "withdraw"]

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

#: Years the rest of the portfolio is assumed to stay invested, unless told otherwise.
DEFAULT_YEARS: Final = 15.0

#: Withheld by the distributor on the gain of a fund redemption (art. 101.6 LIRPF).
WITHHOLDING: Final = 0.19

#: The advice that needs a transfer first is given only if it is better by this much (EUR).
PATIENT_MIN: Final = 25.0

#: Cells of the grid search, and the marginal tax rates it is repeated for: the brackets, and
#: values between them for a gain that ends exactly on a corner.
STEPS: Final = 300
RATES: Final = (0.0, 0.05, 0.10, 0.15, 0.19, 0.20, 0.21, 0.22, 0.23, 0.25, 0.27, 0.30)

#: Leaving part of the sale for January is mentioned only above this saving (EUR).
NEXT_YEAR_MIN: Final = 25.0

#: And only from this month on: whoever needs the cash does not wait half a year for it.
NEXT_YEAR_FROM: Final = 11

#: Transfers after the sale below this amount (EUR) are not worth an order.
SMALLEST_TRANSFER: Final = 1.0


@dataclass(frozen=True, slots=True)
class Assumptions:
    """What the future is assumed to be like.

    Attributes:
        years: How long the rest stays invested.
        growth: Its yearly return.
        later_rate: Tax rate on the gains when it is finally sold; 0 if it never will be
            (the gain of units inherited is not taxed, art. 33.3.b LIRPF).
        spread: Volatility of an asset against the others, for the price of the drift.
    """

    years: float = DEFAULT_YEARS
    growth: float = 0.06
    later_rate: float = 0.21
    spread: float = 0.10


# ------------------------------------------------------------------------------ the model


@dataclass(frozen=True, slots=True)
class _Lot:
    acquired: dt.date
    value: float
    cost: float


@dataclass(frozen=True, slots=True)
class _Stock:
    """What can be sold of one asset: cumulative value and gain, oldest units first."""

    spec: AssetSpec
    lots: tuple[_Lot, ...]
    in_transit: float
    ends: tuple[float, ...]
    gains: tuple[float, ...]

    @classmethod
    def of(cls, spec: AssetSpec, lots: Sequence[_Lot], in_transit: float, as_of: dt.date) -> _Stock:
        # A loss does not count if the asset was also bought within the window (art. 33.5).
        months = LOSS_WINDOW_MONTHS[spec.kind]
        blocked = any(as_of <= months_later(lot.acquired, months) for lot in lots)
        ends, gains = [0.0], [0.0]
        for lot in lots:
            gain = lot.value - lot.cost
            ends.append(ends[-1] + lot.value)
            gains.append(gains[-1] + (max(gain, 0.0) if blocked else gain))
        return cls(spec, tuple(lots), in_transit, tuple(ends), tuple(gains))

    @property
    def sellable(self) -> float:
        return self.ends[-1]

    def gain(self, amount: float) -> float:
        """Taxable gain of selling ``amount`` EUR."""
        if amount <= 0.0 or not self.lots:
            return 0.0
        i = min(max(bisect.bisect_left(self.ends, amount), 1), len(self.ends) - 1)
        lot = self.ends[i] - self.ends[i - 1]
        share = min((amount - self.ends[i - 1]) / lot, 1.0) if lot > 0.0 else 1.0
        return self.gains[i - 1] + share * (self.gains[i] - self.gains[i - 1])


@dataclass(frozen=True, slots=True)
class _Problem:
    """Raise ``net`` EUR from ``stocks`` at the lowest long-run cost."""

    stocks: tuple[_Stock, ...]
    groups: tuple[tuple[int, ...], ...]
    net: float
    prior: float
    aversion: float
    fixed_cost: float
    yearly_cash: float
    later: Assumptions

    @property
    def total(self) -> float:
        return math.fsum(s.sellable + s.in_transit for s in self.stocks)

    def taxed(self, x: Sequence[float]) -> tuple[float, float, float]:
        """``(gain, tax, fees)`` of the sales ``x``."""
        gain = sum(s.gain(a) for s, a in zip(self.stocks, x))
        fees = sum(s.spec.cost * a for s, a in zip(self.stocks, x))
        return gain, incremental_tax(gain, self.prior), fees

    def raised(self, x: Sequence[float]) -> float:
        _, tax, fees = self.taxed(x)
        return sum(x) - tax - fees

    def held(self, i: int) -> float:
        return self.stocks[i].sellable + self.stocks[i].in_transit

    def drift_price(self, left: float, short: float) -> float:
        """EUR per unit of squared gap, when ``left`` EUR remain and ``short`` is the total
        weight below target. The gap closes in a straight line as contributions arrive."""
        years = self.later.years
        done = self.yearly_cash * years / (short * left) if short > 0.0 else math.inf
        lasts = years / (3.0 * done) if done >= 1.0 else years * (1.0 - done + done * done / 3.0)
        return self.aversion * self.later.spread * self.later.spread * left * lasts

    def drift_cost(self, x: Sequence[float]) -> float:
        """Price of the drift the funds cannot undo, until the contributions do."""
        left = self.total - sum(x)
        if left <= 1e-6:
            return 0.0
        squares = short = 0.0
        for members in self.groups:
            gap = sum((self.held(i) - x[i]) / left - self.stocks[i].spec.target_weight
                      for i in members)
            squares += gap * gap / len(members)
            short += max(-gap, 0.0)
        return self.drift_price(left, short) * squares

    @property
    def kept(self) -> float:
        """Later tax, in EUR of today, saved by each EUR of gain realised now."""
        return self.later.later_rate / math.pow(1.0 + self.later.growth, self.later.years)

    def cost(self, x: Sequence[float]) -> float:
        """Long-run cost in EUR of today (see the module notes)."""
        gain, tax, fees = self.taxed(x)
        orders = sum(1 for a in x if a > 0.0)
        return ((1.0 - self.later.later_rate + self.kept) * (tax + fees) - self.kept * gain
                + self.fixed_cost * orders + self.drift_cost(x))

    def settle(self, x: list[float], j: int) -> bool:
        """Change the sale of ``j`` until ``x`` raises exactly ``net``; false if it cannot."""
        for _ in range(60):
            missing = self.net - self.raised(x)
            if abs(missing) <= min(1e-7 * max(self.net, 1.0), 0.002):
                return True
            wanted = x[j] + missing * (1.0 if missing < 0.0 else 1.05)
            new = min(max(wanted, 0.0), self.stocks[j].sellable)
            if new == x[j]:
                return False
            x[j] = new
        return abs(self.net - self.raised(x)) <= 0.005


def _by_level(p: _Problem, sale: Callable[[float], list[float]], top: float) -> list[float]:
    """The sales ``sale(level)`` that raise the cash; they grow with the level."""
    low, high = 0.0, top
    for _ in range(80):
        middle = 0.5 * (low + high)
        low, high = (low, middle) if p.raised(sale(middle)) >= p.net else (middle, high)
    return sale(high)


def _proportional(p: _Problem) -> list[float]:
    return _by_level(p, lambda k: [k * s.sellable for s in p.stocks], 1.0)


def _to_target(p: _Problem) -> list[float]:
    """Sell what is above target, down to a common distance, with no transfers."""
    def sale(gross: float) -> list[float]:
        left = p.total - gross
        above = [s.sellable + s.in_transit - s.spec.target_weight * left for s in p.stocks]
        low, high = -p.total, max(above)
        for _ in range(80):
            level = 0.5 * (low + high)
            x = [min(max(a - level, 0.0), s.sellable) for a, s in zip(above, p.stocks)]
            low, high = (level, high) if sum(x) >= gross else (low, level)
        return x
    return _by_level(p, sale, math.fsum(s.sellable for s in p.stocks))


def _improve(p: _Problem, x: list[float], step: float) -> list[float]:
    """Move money between pairs of sales while that lowers the cost."""
    best = p.cost(x)
    owned = [i for i, s in enumerate(p.stocks) if s.sellable > 0.0]
    while step > max(0.5, 1e-5 * p.net):
        better = False
        for i in owned:
            for j in owned:
                if i == j or x[i] <= 0.0:
                    continue
                y = list(x)
                y[i] = max(y[i] - step, 0.0)
                if p.settle(y, j) and (cost := p.cost(y)) < best - 1e-6:
                    x, best, better = y, cost, True
        if not better:
            step *= 0.5
    return x


def _grid(p: _Problem, rate: float, guess: Sequence[float], size: float) -> list[float] | None:
    """The best sales in multiples of ``size``, if every EUR of gain paid ``rate``.

    With a flat rate the cost is a sum over the assets, plus one term per group, so dynamic
    programming finds the best of all the combinations. ``guess`` sets how much is left.
    """
    left = p.total - sum(guess)
    if left <= 1e-6:
        return None
    short = sum(max(sum(p.stocks[i].spec.target_weight - (p.held(i) - guess[i]) / left
                        for i in members), 0.0) for members in p.groups)
    price = p.drift_price(left, short)
    lost = 1.0 - p.later.later_rate + p.kept
    cells = np.arange(STEPS + 1)
    back = cells[:, None] - cells[None, :]          # what the others sell, given this one
    choices: list[tuple[int, IntArray]] = []

    def add(so_far: FloatArray, own: FloatArray) -> tuple[FloatArray, IntArray]:
        table = np.where(back >= 0, so_far[np.maximum(back, 0)], np.inf) + own[None, :]
        pick = table.argmin(axis=1)
        return table[cells, pick], pick

    nothing = np.where(cells == 0, 0.0, np.inf)
    total, picks = nothing, []
    for members in p.groups:
        group, inside = nothing, []
        for i in members:
            s = p.stocks[i]
            sold = np.minimum(cells * size, s.sellable)
            own = ((lost * rate - p.kept) * np.interp(sold, s.ends, s.gains)
                   + lost * s.spec.cost * sold + p.fixed_cost * (sold > 0.0))
            own[cells > math.ceil(s.sellable / size)] = np.inf
            group, pick = add(group, own)
            inside.append((i, pick))
        target = sum(p.stocks[i].spec.target_weight for i in members)
        gap = (sum(p.held(i) for i in members) - cells * size) / left - target
        total, pick = add(total, group + price * gap * gap / len(members))
        picks.append((pick, inside))

    def sales(k: int) -> list[float]:
        x = [0.0] * len(p.stocks)
        for pick, inside in reversed(picks):
            part = int(pick[k])
            k -= part
            for i, own_pick in reversed(inside):
                x[i] = min(int(own_pick[part]) * size, p.stocks[i].sellable)
                part -= int(own_pick[part])
        return x

    low, high = 0, int(np.flatnonzero(np.isfinite(total)).max())
    if p.raised(sales(high)) < p.net:
        return None
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (low, middle) if p.raised(sales(middle)) >= p.net else (middle, high)
    x = sales(high)
    return x if p.settle(x, max(range(len(x)), key=lambda i: x[i])) else None


def _solve(p: _Problem) -> list[float]:
    """The sales with the lowest cost.

    The grid search is repeated for every tax rate that the last EUR of gain could pay,
    corners between brackets included, and its best results are refined.
    """
    size = min(1.5 * p.net, math.fsum(s.sellable for s in p.stocks)) / STEPS
    found = [_proportional(p), _to_target(p)]
    for rate in RATES:
        guess = found[0]
        for _ in range(3):
            x = _grid(p, rate, guess, size)
            if x is None or x == guess:
                break
            found.append(x)
            guess = x
    found.sort(key=p.cost)
    chosen: list[list[float]] = []
    for x in found:
        if len(chosen) < 3 and all(max(abs(a - b) for a, b in zip(x, y)) > size for y in chosen):
            chosen.append(x)
    return min((_improve(p, x, 4.0 * size) for x in chosen), key=p.cost)


# ------------------------------------------------------------------------------- the advice


def _moved(p: _Problem, source: int, amount: float, target: int, as_of: dt.date) -> _Problem:
    """The problem after a transfer of the oldest ``amount`` EUR of ``source`` to ``target``."""
    out: list[_Lot] = []
    rest: list[_Lot] = []
    left = amount
    for lot in p.stocks[source].lots:
        part = min(lot.value, max(left, 0.0))
        left -= part
        share = part / lot.value if lot.value > 0.0 else 0.0
        if share > 0.0:
            out.append(_Lot(lot.acquired, part, lot.cost * share))
        if share < 1.0:
            rest.append(_Lot(lot.acquired, lot.value - part, lot.cost * (1.0 - share)))
    stocks = list(p.stocks)
    a, b = stocks[source], stocks[target]
    stocks[source] = _Stock.of(a.spec, rest, a.in_transit, as_of)
    joined = sorted([*b.lots, *out], key=lambda lot: lot.acquired)
    stocks[target] = _Stock.of(b.spec, joined, b.in_transit, as_of)
    return replace(p, stocks=tuple(stocks))


def _out_of_the_way(stock: _Stock, gross: float) -> float:
    """How much to move out of a fund so that the next ``gross`` EUR have the least gain."""
    last = stock.sellable - min(gross, stock.sellable)
    options = [e for e in stock.ends if e <= last] + [last]
    return min(options, key=lambda e: (stock.gain(e + gross) - stock.gain(e), e))


def _transfer(plan: Plan, source: str, target: str, amount: float) -> CashTransfer:
    return CashTransfer(source=source, source_name=plan.asset(source).name, target=target,
                        target_name=plan.asset(target).name, amount=round(amount, 2))


def _describe(
    plan: Plan, p: _Problem, x: Sequence[float], prices: Mapping[str, float],
    before: tuple[CashTransfer, ...] = (), rebalance: bool = True,
) -> WithdrawalPlan:
    """``x`` as a plan, with the transfers that follow it and everything it costs."""
    gain, tax, fees = p.taxed(x)
    sales = []
    for s, a in zip(p.stocks, x):
        if a < 0.005:
            continue
        g = s.gain(a)
        sales.append(CashSale(
            isin=s.spec.isin, name=s.spec.name, amount=round(a, 2), units=a / prices[s.spec.isin],
            gain=g, withheld=WITHHOLDING * max(g, 0.0) if s.spec.kind == "fund" else 0.0))
    left = {s.spec.isin: max(s.sellable + s.in_transit - a, 0.0) for s, a in zip(p.stocks, x)}
    total = math.fsum(left.values())
    after: tuple[CashTransfer, ...] = ()
    if rebalance and total > 1.0:
        report = engine_rebalance(plan, plan.to_portfolio(left), 0.0)
        after = tuple(_transfer(plan, o.source, o.target, o.amount)
                      for o in report.transfers if o.source is not None and o.amount >= SMALLEST_TRANSFER)
        left = {line.id: line.final_value for line in report.lines}
    gap = max((abs(left[a.isin] / total - a.target_weight) for a in plan.assets), default=0.0
              ) if total > 1.0 else 0.0
    withheld = math.fsum(s.withheld for s in sales)
    gross = math.fsum(x)
    moved = math.fsum(t.amount for t in (*before, *after))
    cost = (p.cost(x) + plan.policy.transfer_cost * moved
            + plan.policy.fixed_cost * len((*before, *after)))
    return WithdrawalPlan(
        before=before, sales=tuple(sorted(sales, key=lambda s: -s.amount)), after=after,
        gross=gross, fees=fees, gain=gain, tax=tax, arrives=gross - fees - withheld,
        set_aside=tax - withheld, largest_gap=gap, cost=cost)


def _patient(
    plan: Plan, p: _Problem, best: WithdrawalPlan, prices: Mapping[str, float], as_of: dt.date
) -> WithdrawalPlan | None:
    """The best plan that first moves the oldest units of one fund to another one."""
    found: list[WithdrawalPlan] = []
    for members in p.groups:
        for i in members:
            others = [j for j in members if j != i]
            if not others:
                continue
            amount = _out_of_the_way(p.stocks[i], best.gross)
            if amount < 1.0:
                continue
            target = min(others, key=lambda j: (p.stocks[j].sellable + p.stocks[j].in_transit
                                                - p.stocks[j].spec.target_weight * p.total))
            q = _moved(p, i, amount, target, as_of)
            first = _transfer(plan, p.stocks[i].spec.isin, p.stocks[target].spec.isin, amount)
            found.append(_describe(plan, q, _solve(q), prices, (first,)))
    winner = min(found, key=lambda w: w.cost, default=None)
    return winner if winner is not None and best.cost - winner.cost >= PATIENT_MIN else None


def _next_year(gain: float, prior: float, as_of: dt.date) -> tuple[float, float]:
    """``(tax saved, share of the gain)`` of leaving part of the sale for January."""
    if gain <= 0.0 or as_of.month < NEXT_YEAR_FROM:
        return 0.0, 0.0
    now = incremental_tax(gain, prior)
    options = [(now - incremental_tax(gain * (1.0 - k / 100.0), prior)
                - savings_tax(gain * k / 100.0), -k / 100.0) for k in range(1, 101)]
    saving, share = max((round(s, 2), k) for s, k in options)
    return (saving, -share) if saving >= NEXT_YEAR_MIN else (0.0, 0.0)


def _problem(plan: Plan, holdings: Holdings, valuation: Valuation, amount: float,
             later: Assumptions) -> _Problem:
    stocks = []
    for a in valuation.assets:
        price = a.price.price if a.price is not None else 0.0
        lots = [_Lot(lot.acquired, lot.units * price, lot.cost)
                for lot in holdings.lots_of(a.spec.isin)]
        stocks.append(_Stock.of(a.spec, lots, a.in_transit, valuation.as_of))
    index = {s.spec.isin: i for i, s in enumerate(stocks)}
    groups = tuple(tuple(index[s.isin] for s in members) for members in components(plan))
    yearly = 12.0 * plan.contribution.amount if plan.contribution is not None else 0.0
    return _Problem(tuple(stocks), groups, amount, holdings.realized_gain(valuation.as_of.year),
                    plan.policy.tracking_aversion, plan.policy.fixed_cost, yearly, later)


def _warnings(p: _Problem, ways: Sequence[WithdrawalPlan]) -> list[Notice]:
    """What to know before carrying out any of ``ways``, each thing once."""
    out: list[Notice] = []
    held = {s.spec.isin: s for s in p.stocks}
    for way in ways:
        if any(s.gain < -0.005 for s in way.sales):
            out.append(notice("loss_rule"))
        refilled = {t.target for t in way.after}
        out.extend(notice("loss_refill", isin=s.isin) for s in way.sales
                   if s.gain < -0.005 and s.isin in refilled)
        # The money in transit counts in its destination, but it cannot be moved on yet.
        there = {isin: s.sellable for isin, s in held.items() if s.in_transit > 0.0}
        for t in way.before:
            if t.source in there:
                there[t.source] -= t.amount
            if t.target in there:
                there[t.target] += t.amount
        for s in way.sales:
            if s.isin in there:
                there[s.isin] -= s.amount
        for isin, settled in there.items():
            leaving = math.fsum(t.amount for t in way.after if t.source == isin)
            if leaving > max(settled, 0.0) + 0.02:
                out.append(notice("not_settled", amount=leaving, source=isin,
                                  settled=max(settled, 0.0)))
    return list(dict.fromkeys(out))


def withdraw(
    plan: Plan,
    operations: Sequence[Operation],
    prices: Sequence[PriceQuote],
    amount: float,
    as_of: dt.date,
    later: Assumptions = Assumptions(),
) -> Withdrawal:
    """What to sell on ``as_of`` to have ``amount`` EUR to spend after tax and fees.

    Raises:
        OperationError: The amount is not positive, or the portfolio cannot raise it.
        LedgerError: The log is inconsistent.
        ValuationError: The data cannot be valued.
    """
    if not (math.isfinite(amount) and amount > 0.0):
        raise OperationError(notice("sell_not_positive"))
    if not (math.isfinite(later.years) and later.years >= 0.0):
        raise OperationError(notice("bad_years"))
    problems = check_operations(plan, operations)
    if problems:
        raise ValuationError(problems)
    holdings = replay(operations, as_of)
    valuation = value(plan, holdings, prices, as_of)
    p = _problem(plan, holdings, valuation, amount, later)
    most = p.raised([s.sellable for s in p.stocks])
    if amount > most:
        raise OperationError(notice("cannot_raise", amount=amount, most=max(most, 0.0)))
    quoted = {a.spec.isin: a.price.price for a in valuation.assets if a.price is not None}

    best = _describe(plan, p, _solve(p), quoted)
    calm = replace(p, later=replace(later, spread=0.0))
    simple: dict[Strategy, list[float]] = {
        "lowest_gain": _solve(calm), "to_target": _to_target(p), "proportional": _proportional(p)}
    saving, share = _next_year(best.gain, p.prior, as_of)
    patient = _patient(plan, p, best, quoted, as_of)
    ways = [best] if patient is None else [best, patient]
    return Withdrawal(
        as_of=as_of, amount=amount, years=later.years, total_value=valuation.total, best=best,
        patient=patient,
        alternatives={k: _describe(plan, p, x, quoted) for k, x in simple.items()},
        next_year_saving=saving, next_year_share=share, warnings=(*valuation.warnings, *_warnings(p, ways)))
