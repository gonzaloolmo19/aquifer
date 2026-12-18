"""The recommendation: the engine's decision in a stable, serialisable form.

This is what the notifier (Phase 4) reads. It is self-contained: every number
needed to explain the decision is in it.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field

from aquifer.contracts.common import Contract, Currency, Isin
from aquifer.contracts.plan import AssetKind

__all__ = ["AssetStatus", "OrderAdvice", "Recommendation"]


class OrderAdvice(Contract):
    """An order to place.

    Attributes:
        kind: ``"transfer"`` (fund to fund, tax-free) or ``"contribution"`` (new cash).
        target: ISIN that receives the money.
        target_name: Its name.
        amount: EUR.
        source: ISIN that sends the money, for transfers.
        source_name: Its name.
        units_estimate: ``amount / last price`` of the target, when known. The
            real figure depends on the execution price.
    """

    kind: Literal["transfer", "contribution"]
    target: Isin
    target_name: str
    amount: float = Field(gt=0.0)
    source: Isin | None = None
    source_name: str = ""
    units_estimate: float | None = None


class AssetStatus(Contract):
    """One asset before and after the recommendation (weights in [0, 1])."""

    isin: Isin
    name: str
    kind: AssetKind
    transfer_group: str | None
    units: float
    price: float | None
    price_date: dt.date | None
    value: float
    in_transit: float
    cost_basis: float
    unrealized_gain: float
    target_weight: float
    weight: float
    diluted_weight: float
    lower_band: float
    upper_band: float
    status: Literal["ok", "breached_high", "breached_low"]
    buy: float
    sell: float
    final_weight: float
    unresolved: bool


class Recommendation(Contract):
    """The full decision for one date.

    Attributes:
        schema_version: Format version; 1.
        as_of: Valuation date.
        currency: ``"EUR"``.
        cash_inflow: New cash deployed.
        total_value: Portfolio value before the inflow, money in transit included.
        orders: Orders to place: transfers first, then contributions.
        assets: Every asset of the plan.
        has_transfers: ``True`` if any transfer is advised.
        unresolved: Assets still outside their band after the orders.
        realized_gain_ytd: Net gain realised from the start of the year to ``as_of``.
        warnings: Data issues to look at (stale prices, money in transit, ...).
        inputs_digest: Hash of the input files, when known, to trace the decision.
    """

    schema_version: Literal[1] = 1
    as_of: dt.date
    currency: Currency = "EUR"
    cash_inflow: float = Field(ge=0.0)
    total_value: float = Field(ge=0.0)
    orders: tuple[OrderAdvice, ...]
    assets: tuple[AssetStatus, ...]
    has_transfers: bool
    unresolved: tuple[Isin, ...]
    realized_gain_ytd: float
    warnings: tuple[str, ...] = ()
    inputs_digest: str | None = None
