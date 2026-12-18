r"""Large-drift alerts: when a taxable sale might be worth considering.

The engine never sells an ETF, and never moves money out of a closed group of
funds, because both are taxable sales. ``docs/TAX.md`` measured the theoretically
right rule for such sales and found it loses to never selling on average. This
module therefore only **warns**: it acts on nothing.

Rule (Leland 2000, §VIII(b)): a capital-gains tax is an extra one-way cost of
selling. For each **component** (a closed transfer group, or one ETF):

1. ``w`` = sum of the targets; ``x`` = weight after the advised orders. Nothing
   to say unless ``x > w``.
2. Price a sale of the excess ``(x − w)·V`` with the real FIFO lots, cheapest
   asset first. Its cost per EUR is ``k_sell`` = trading cost + tax per EUR sold
   (``aquifer.tax``, on this year's savings base), never below the trading cost.
3. ``(U, u)`` = :func:`~aquifer.engine.leland.impulse_band` of ``w`` with
   ``k_sell`` and the plan's fixed cost.
4. Alert when ``x`` exceeds both ``w + U`` and the engine's own band (the sum
   of the members' upper edges), so a loss-making position with almost no sale
   cost does not alert on small drifts. The suggested sale goes back to
   ``w + u``.

Pure functions, no I/O. An estimate for decisions, not tax advice.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from aquifer.contracts.plan import AssetSpec, Plan
from aquifer.contracts.recommendation import DriftAlert, TaxableSale
from aquifer.engine.leland import impulse_band
from aquifer.holdings import Holdings
from aquifer.tax import estimate_sale, incremental_tax
from aquifer.valuation import Valuation

__all__ = ["components", "drift_alerts"]


def components(plan: Plan) -> tuple[tuple[AssetSpec, ...], ...]:
    """Closed transfer groups of the plan, then each asset without a group, in plan order."""
    groups: dict[str, list[AssetSpec]] = {}
    out: list[list[AssetSpec]] = []
    for spec in plan.assets:
        if spec.transfer_group is None:
            out.append([spec])
        elif spec.transfer_group in groups:
            groups[spec.transfer_group].append(spec)
        else:
            groups[spec.transfer_group] = [spec]
            out.append(groups[spec.transfer_group])
    return tuple(tuple(c) for c in out)


@dataclass(frozen=True, slots=True)
class _Priced:
    sales: tuple[TaxableSale, ...]
    amount: float
    gain: float
    trading_cost: float


def _price_sale(
    members: Sequence[AssetSpec],
    amount: float,
    holdings: Holdings,
    valuation: Valuation,
) -> _Priced:
    """Sell ``amount`` EUR from the members, lowest gain per EUR first."""
    options: list[tuple[float, AssetSpec, float, float]] = []
    for spec in members:
        val = valuation.asset(spec.isin)
        if val.price is None or val.market_value <= 0.0:
            continue
        lots = holdings.lots_of(spec.isin)
        part = min(amount, val.market_value)
        est = estimate_sale(lots, part, val.price.price)
        options.append((est.gain / part, spec, val.market_value, val.price.price))
    options.sort(key=lambda o: o[0])
    sales: list[TaxableSale] = []
    left = amount
    gain = 0.0
    cost = 0.0
    for _, spec, market, price in options:
        if left <= 0.0:
            break
        part = min(left, market)
        est = estimate_sale(holdings.lots_of(spec.isin), part, price)
        sales.append(TaxableSale(isin=spec.isin, name=spec.name, amount=part, gain=est.gain))
        gain += est.gain
        cost += spec.cost * part
        left -= part
    sold = amount - max(left, 0.0)
    return _Priced(tuple(sales), sold, gain, cost)


def drift_alerts(
    plan: Plan,
    holdings: Holdings,
    valuation: Valuation,
    final_weights: Mapping[str, float],
    upper_bands: Mapping[str, float],
    cash_inflow: float,
    as_of: dt.date,
) -> tuple[DriftAlert, ...]:
    """Components above both their tax-aware band and the engine's band.

    Args:
        plan: The plan.
        holdings: Lots, for the gain of a sale.
        valuation: Prices and market values.
        final_weights: Weight of each asset after the advised orders.
        upper_bands: Upper edge of each asset's engine band.
        cash_inflow: The cash deployed by the recommendation.
        as_of: Date; its year's realised gains set the marginal tax rate.
    """
    total = valuation.total + cash_inflow
    if not total > 0.0:
        return ()
    prior = holdings.realized_gain(as_of.year)
    policy = plan.policy
    f = policy.fixed_cost / total
    alerts: list[DriftAlert] = []
    for members in components(plan):
        w = math.fsum(s.target_weight for s in members)
        x = math.fsum(final_weights[s.isin] for s in members)
        if not 0.0 < w < 1.0 or x <= w:
            continue
        probe = _price_sale(members, (x - w) * total, holdings, valuation)
        if probe.amount <= 0.0:
            continue
        tax_rate = incremental_tax(probe.gain, prior) / probe.amount
        k_sell = probe.trading_cost / probe.amount + max(tax_rate, 0.0)
        outer, inner = impulse_band(w, k_sell, policy.tracking_aversion, f)
        engine_edge = math.fsum(upper_bands[s.isin] for s in members)
        edge = max(w + outer, engine_edge) if outer > 0.0 else engine_edge
        if x <= edge:
            continue
        target = w + inner
        sale = _price_sale(members, (x - target) * total, holdings, valuation)
        if sale.amount <= 0.0:
            continue
        tax = incremental_tax(sale.gain, prior)
        alerts.append(
            DriftAlert(
                isins=tuple(s.isin for s in members),
                label=" + ".join(s.name or s.isin for s in members),
                target_weight=w,
                final_weight=x,
                alert_weight=edge,
                sell_to_weight=target,
                sell_cost_rate=k_sell,
                sales=sale.sales,
                tax=tax,
                note=_note(sale.gain),
            )
        )
    return tuple(alerts)


def _note(gain: float) -> str:
    if gain < 0.0:
        return (
            "The sale realises a loss. It only counts if no homogeneous units are bought "
            "within two months before or after it (one year for unlisted funds; art. 33.5 "
            "LIRPF). The engine does not sell; this is for you to judge."
        )
    return (
        "Beyond its tax-aware band, but docs/TAX.md found that such sales lose to never "
        "selling on average. The engine does not sell; new money keeps correcting it."
    )
