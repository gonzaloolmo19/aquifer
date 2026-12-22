"""Valuation: plan + holdings + prices → the engine's portfolio, with warnings.

This is where data problems are caught before any calculation:

* **Errors** (:class:`ValuationError`, all reported at once): an asset is held
  but not in the plan; an asset is held but has no price on or before the date;
  a transfer is recorded that cannot happen (an ETF, or funds of different
  transfer groups).
* **Warnings**: a price older than ``policy.max_price_age_days``; money in
  transit; a transfer pending for long enough to suspect a missing row.

Money in transit is counted in its **destination** fund at the redemption
amount. Otherwise the engine would see that fund as underweight and ask for the
same transfer again. Its acquisition cost travels with it, so the unrealised
gain does not dip while a transfer is pending. Pure functions, no I/O.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import AssetSpec, Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.engine.rebalance import CollapsedBandError
from aquifer.holdings import Holdings, Split
from aquifer.notices import notice
from aquifer.portfolio import Portfolio, RebalanceReport

__all__ = [
    "AssetValuation",
    "EmptyPortfolioError",
    "Valuation",
    "ValuationError",
    "check_operations",
    "latest_prices",
    "rebalance",
    "value",
]

#: A transfer pending longer than this (calendar days) raises a warning.
PENDING_WARN_DAYS: Final = 10


class ValuationError(ValueError):
    """The inputs cannot be valued. ``problems`` lists every issue found."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("\n".join(self.problems))


class EmptyPortfolioError(ValuationError):
    """Nothing is held and there is no new cash: there are no weights to judge yet."""

    def __init__(self) -> None:
        super().__init__([notice("nothing_held")])


@dataclass(frozen=True, slots=True)
class AssetValuation:
    """One asset of the plan, valued.

    Attributes:
        spec: The plan entry.
        units: Units held.
        price: Quote used (``None`` when nothing is held and none was found).
        market_value: ``units × price``.
        in_transit: EUR redeemed elsewhere and on its way to this fund.
        cost_basis: Acquisition cost of the units held, plus that of the money in
            transit toward this fund.
    """

    spec: AssetSpec
    units: float
    price: PriceQuote | None
    market_value: float
    in_transit: float
    cost_basis: float

    @property
    def value(self) -> float:
        """Value the engine sees: market value plus money in transit."""
        return self.market_value + self.in_transit

    @property
    def unrealized_gain(self) -> float:
        """Latent gain of the units held and of the money in transit toward this fund."""
        return self.value - self.cost_basis


@dataclass(frozen=True, slots=True)
class Valuation:
    """Every asset of the plan valued on one date."""

    as_of: dt.date
    assets: tuple[AssetValuation, ...]
    warnings: tuple[str, ...]

    @property
    def total(self) -> float:
        return math.fsum(a.value for a in self.assets)

    def asset(self, isin: str) -> AssetValuation:
        for a in self.assets:
            if a.spec.isin == isin:
                return a
        raise KeyError(isin)

    def portfolio(self, plan: Plan) -> Portfolio:
        """The engine's portfolio."""
        return plan.to_portfolio({a.spec.isin: a.value for a in self.assets})


def latest_prices(
    prices: Iterable[PriceQuote], as_of: dt.date, splits: Iterable[Split] = ()
) -> dict[str, PriceQuote]:
    """Most recent quote per asset on or before ``as_of`` (later rows win ties).

    A quote from before one of ``splits`` is per old unit: it is turned into the price of a
    new one. A quote of the day of the split is taken as already per new unit.
    """
    out: dict[str, PriceQuote] = {}
    for quote in prices:
        if quote.date > as_of:
            continue
        best = out.get(quote.isin)
        if best is None or quote.date >= best.date:
            out[quote.isin] = quote
    for split in splits:
        best = out.get(split.isin)
        if best is not None and best.date < split.date <= as_of:
            out[split.isin] = best.model_copy(update={"price": best.price / split.ratio})
    return out


def check_operations(plan: Plan, operations: Iterable[Operation]) -> list[str]:
    """Transfers that the tax rules or the plan's groups do not allow.

    Only transfers whose two funds are both in the plan are checked: an asset
    that was sold off and removed from the plan keeps its history.
    """
    problems: list[str] = []
    specs = {spec.isin: spec for spec in plan.assets}
    for op in operations:
        if op.kind not in ("transfer_out", "transfer_in") or op.counterparty is None:
            continue
        a, b = specs.get(op.isin), specs.get(op.counterparty)
        if a is None or b is None:
            continue
        if "etf" in (a.kind, b.kind):
            problems.append(
                notice("etf_transfer", date=op.date, kind=op.kind, isin=op.isin,
                       other=op.counterparty)
            )
        elif a.transfer_group != b.transfer_group:
            problems.append(
                notice("group_transfer", date=op.date, kind=op.kind, isin=op.isin,
                       other=op.counterparty, group=a.transfer_group,
                       other_group=b.transfer_group)
            )
    return problems


def value(
    plan: Plan, holdings: Holdings, prices: Iterable[PriceQuote], as_of: dt.date
) -> Valuation:
    """Value every asset of the plan on ``as_of``.

    Raises:
        ValuationError: Every problem that prevents a valuation (see the module notes).
    """
    problems: list[str] = []
    warnings: list[str] = []
    in_plan = set(plan.isins)

    for isin in holdings.isins:
        if isin not in in_plan:
            problems.append(
                notice("held_not_in_plan", isin=isin, units=holdings.units(isin))
            )
    for p in holdings.pending:
        if p.target not in in_plan:
            problems.append(notice("target_not_in_plan", source=p.source, target=p.target))
            continue
        warnings.append(
            notice("in_transit", amount=p.amount, source=p.source, target=p.target, date=p.date)
        )
        if (as_of - p.date).days > PENDING_WARN_DAYS:
            warnings.append(
                notice("transfer_pending", source=p.source, target=p.target, date=p.date,
                       days=(as_of - p.date).days)
            )

    quotes = latest_prices(prices, as_of, holdings.splits)
    max_age = plan.policy.max_price_age_days
    assets: list[AssetValuation] = []
    for spec in plan.assets:
        units = holdings.units(spec.isin)
        quote = quotes.get(spec.isin)
        if units > 0.0 and quote is None:
            problems.append(notice("held_without_price", isin=spec.isin, date=as_of))
            continue
        if units > 0.0 and quote is not None and (as_of - quote.date).days > max_age:
            warnings.append(
                notice("price_old", isin=spec.isin, date=quote.date,
                       days=(as_of - quote.date).days, as_of=as_of)
            )
        market = units * quote.price if quote is not None else 0.0
        assets.append(
            AssetValuation(
                spec,
                units,
                quote,
                market,
                holdings.incoming(spec.isin),
                holdings.cost_basis(spec.isin) + holdings.incoming_cost(spec.isin),
            )
        )
    if problems:
        raise ValuationError(problems)
    return Valuation(as_of, tuple(assets), tuple(warnings))


def rebalance(plan: Plan, portfolio: Portfolio, cash_inflow: float) -> RebalanceReport:
    """The engine's decision under the policy of ``plan``.

    Raises:
        ValuationError: An asset costs nothing to trade, so it has no band (KNOWN_ISSUES M11).
    """
    try:
        return portfolio.rebalance(cash_inflow, plan.policy.to_config())
    except CollapsedBandError as err:
        # ``fixed_cost`` works for every asset. ``transfer_cost`` does not: a fund that no other
        # fund can exchange with has no transfers (KNOWN_ISSUES N41).
        raise ValuationError([notice("no_trading_cost", assets=", ".join(err.labels))]) from None
