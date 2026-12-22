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
from aquifer.notices import NoticeText

__all__ = ["AssetStatus", "DriftAlert", "OrderAdvice", "Recommendation", "TaxableSale"]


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


class TaxableSale(Contract):
    """An estimate of selling part of one asset for cash, with its tax.

    Attributes:
        isin: Asset sold.
        name: Its name.
        amount: EUR sold.
        gain: Gain realised by the units sold, oldest first (negative for a loss).
    """

    isin: Isin
    name: str
    amount: float = Field(gt=0.0)
    gain: float


class DriftAlert(Contract):
    """A component far above its target that only a taxable sale could bring back.

    The engine never advises this sale (``docs/TAX.md``): the alert is for the
    investor to judge. A component is a closed transfer group of funds, or one
    ETF.

    Attributes:
        isins: Assets of the component.
        label: Their names, for display.
        target_weight: Sum of their targets.
        final_weight: Their weight after the advised orders.
        alert_weight: Upper edge of the tax-aware Leland band (and at least the
            engine's own band) that the component exceeds.
        sell_to_weight: Where Leland's rule would sell back to (inner buffer).
        sell_cost_rate: Cost of the sale per EUR sold, tax included, used for the band.
        sales: The sale back to ``sell_to_weight``, cheapest asset first.
        tax: Estimated extra tax of that sale on this year's savings base
            (negative if it realises a loss that offsets earlier gains).
        note: Plain-language explanation.
    """

    isins: tuple[Isin, ...]
    label: str
    target_weight: float
    final_weight: float
    alert_weight: float
    sell_to_weight: float
    sell_cost_rate: float
    sales: tuple[TaxableSale, ...]
    tax: float
    note: str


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
        drift_alerts: Components so far above target that a taxable sale might be
            considered; never acted on by the engine (``docs/TAX.md``).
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
    warnings: tuple[NoticeText, ...] = ()
    drift_alerts: tuple[DriftAlert, ...] = ()
    inputs_digest: str | None = None
