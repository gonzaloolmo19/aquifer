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
from aquifer.holdings import Holdings
from aquifer.portfolio import Portfolio

__all__ = [
    "AssetValuation",
    "EmptyPortfolioError",
    "Valuation",
    "ValuationError",
    "check_operations",
    "latest_prices",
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
        super().__init__([
            "nothing is held yet: record the positions with a buy, or ask for a recommendation "
            "with an amount to see the first orders"
        ])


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


def latest_prices(prices: Iterable[PriceQuote], as_of: dt.date) -> dict[str, PriceQuote]:
    """Most recent quote per asset on or before ``as_of`` (later rows win ties)."""
    out: dict[str, PriceQuote] = {}
    for quote in prices:
        if quote.date > as_of:
            continue
        best = out.get(quote.isin)
        if best is None or quote.date >= best.date:
            out[quote.isin] = quote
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
                f"{op.date} {op.kind} between {op.isin} and {op.counterparty}: an ETF "
                "cannot be transferred tax-free (art. 94.1.a LIRPF); record a sell and a buy"
            )
        elif a.transfer_group != b.transfer_group:
            problems.append(
                f"{op.date} {op.kind} between {op.isin} and {op.counterparty}: the plan "
                f"puts them in different transfer groups ({a.transfer_group!r}, "
                f"{b.transfer_group!r})"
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
                f"{isin} is held ({holdings.units(isin):g} units) but is not in the plan"
            )
    for p in holdings.pending:
        if p.target not in in_plan:
            problems.append(f"transfer from {p.source} to {p.target}: {p.target} is not in the plan")
            continue
        warnings.append(
            f"{p.amount:,.2f} EUR in transit from {p.source} to {p.target} since {p.date}; "
            f"counted in {p.target}"
        )
        if (as_of - p.date).days > PENDING_WARN_DAYS:
            warnings.append(
                f"the transfer from {p.source} to {p.target} of {p.date} is still pending after "
                f"{(as_of - p.date).days} days: record its transfer_in if it has settled"
            )

    quotes = latest_prices(prices, as_of)
    max_age = plan.policy.max_price_age_days
    assets: list[AssetValuation] = []
    for spec in plan.assets:
        units = holdings.units(spec.isin)
        quote = quotes.get(spec.isin)
        if units > 0.0 and quote is None:
            problems.append(f"{spec.isin} is held but has no price on or before {as_of}")
            continue
        if units > 0.0 and quote is not None and (as_of - quote.date).days > max_age:
            warnings.append(
                f"price of {spec.isin} is from {quote.date}, "
                f"{(as_of - quote.date).days} days before {as_of}"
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
