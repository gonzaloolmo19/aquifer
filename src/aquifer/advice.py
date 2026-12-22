"""From the data to a recommendation: the whole pipeline, without I/O.

``operations`` → :func:`~aquifer.holdings.replay` → :func:`~aquifer.valuation.value`
→ :meth:`~aquifer.portfolio.Portfolio.rebalance` → :class:`Recommendation`, with
:func:`~aquifer.alerts.drift_alerts` for drifts only a taxable sale could fix.

The engine works with exact amounts. The orders are what a broker accepts, so here they are
rounded to cents: the contributions still add up to the new cash, and what is under a cent
is dropped.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import replace

from aquifer.alerts import drift_alerts
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import AssetStatus, OrderAdvice, Recommendation
from aquifer.holdings import Holdings, replay
from aquifer.portfolio import Order
from aquifer.tax import LOSS_WINDOW_MONTHS, repurchase_blocks_loss
from aquifer.valuation import (
    EmptyPortfolioError,
    Valuation,
    ValuationError,
    check_operations,
    value,
)

__all__ = ["format_recommendation", "format_status", "recommend"]


def _in_cents(orders: Sequence[Order], cash: float) -> list[Order]:
    """The same orders in whole cents, without those under a cent.

    A transfer is rounded down, so it never asks for more than the fund holds. The cents
    that rounding down takes from the contributions go to the largest remainders, so they
    add up to ``cash``.
    """
    slack = 1e-6  # cents: 12.34 is stored as 12.339999..., which is still 12.34
    cents = [math.floor(o.amount * 100.0 + slack) for o in orders]
    fresh = [i for i, o in enumerate(orders) if o.kind == "contribution"]
    missing = round(cash * 100.0) - sum(cents[i] for i in fresh)
    by_remainder = sorted(fresh, key=lambda i: cents[i] - orders[i].amount * 100.0)
    for i in by_remainder[:max(missing, 0)]:
        cents[i] += 1
    return [replace(o, amount=c / 100.0) for o, c in zip(orders, cents, strict=True) if c > 0]


def _order_warnings(
    plan: Plan, holdings: Holdings, valuation: Valuation, orders: Sequence[Order], as_of: dt.date
) -> list[str]:
    """What stands in the way of an order, or makes it cost more than it seems."""
    out: list[str] = []
    leaving: dict[str, float] = {}
    for o in orders:
        if o.source is not None:
            leaving[o.source] = leaving.get(o.source, 0.0) + o.amount
    for source, amount in leaving.items():
        settled = valuation.asset(source).market_value
        if amount > settled + 0.01:
            out.append(
                f"the transfer of {amount:,.2f} EUR out of {source} cannot be placed in full "
                f"yet: only {settled:,.2f} EUR are there, the rest is still in transit"
            )
    for o in orders:
        if o.kind != "contribution":
            continue
        kind = plan.asset(o.target).kind
        sold = repurchase_blocks_loss(holdings.disposals, o.target, kind, as_of)
        if sold is not None:
            out.append(
                f"{o.target} was sold at a loss on {sold}: buying it within "
                f"{LOSS_WINDOW_MONTHS[kind]} months defers that loss (art. 33.5 LIRPF)"
            )
    return out


def recommend(
    plan: Plan,
    operations: Sequence[Operation],
    prices: Sequence[PriceQuote],
    as_of: dt.date,
    cash_inflow: float | None = None,
    inputs_digest: str | None = None,
) -> Recommendation:
    """Decide where the contribution goes and which transfers to make on ``as_of``.

    Args:
        plan: The plan.
        operations: The operations log (only rows up to ``as_of`` are used).
        prices: Price quotes (only those up to ``as_of`` are used).
        as_of: Valuation date.
        cash_inflow: New cash; ``None`` uses the plan's usual contribution, or 0.
        inputs_digest: Optional hash of the input files, copied to the output.

    Raises:
        LedgerError: The log is inconsistent (selling more than held, ...).
        ValuationError: The data cannot be valued (missing price, ...).
        EmptyPortfolioError: Nothing is held and there is no new cash.
        CollapsedBandError: An asset has no cost at all (see the plan's policy).
    """
    if cash_inflow is None:
        cash_inflow = plan.contribution.amount if plan.contribution is not None else 0.0
    problems = check_operations(plan, operations)
    if problems:
        raise ValuationError(problems)
    holdings = replay(operations, as_of)
    valuation = value(plan, holdings, prices, as_of)
    if valuation.total <= 0.0 and cash_inflow == 0.0:
        raise EmptyPortfolioError
    report = valuation.portfolio(plan).rebalance(cash_inflow, plan.policy.to_config())
    advised = _in_cents(report.orders, cash_inflow)

    names = {spec.isin: spec.name for spec in plan.assets}
    orders = []
    for order in advised:
        quote = valuation.asset(order.target).price
        orders.append(
            OrderAdvice(
                kind=order.kind,
                target=order.target,
                target_name=names[order.target],
                amount=order.amount,
                source=order.source,
                source_name=names[order.source] if order.source is not None else "",
                units_estimate=order.amount / quote.price if quote is not None else None,
            )
        )
    assets = []
    for line, val in zip(report.lines, valuation.assets, strict=True):
        assets.append(
            AssetStatus(
                isin=line.id,
                name=line.name,
                kind=val.spec.kind,
                transfer_group=line.transfer_group,
                units=val.units,
                price=val.price.price if val.price is not None else None,
                price_date=val.price.date if val.price is not None else None,
                value=val.value,
                in_transit=val.in_transit,
                cost_basis=val.cost_basis,
                unrealized_gain=val.unrealized_gain,
                target_weight=line.target_weight,
                weight=line.weight,
                diluted_weight=line.pre_trade_weight,
                lower_band=line.lower_band,
                upper_band=line.upper_band,
                status=line.status,
                buy=line.buy,
                sell=line.sell,
                final_weight=line.final_weight,
                unresolved=line.unresolved,
            )
        )
    alerts = drift_alerts(
        plan,
        holdings,
        valuation,
        {a.isin: a.final_weight for a in assets},
        {a.isin: a.upper_band for a in assets},
        cash_inflow,
        as_of,
    )
    return Recommendation(
        as_of=as_of,
        cash_inflow=cash_inflow,
        total_value=valuation.total,
        orders=tuple(orders),
        assets=tuple(assets),
        has_transfers=any(o.kind == "transfer" for o in advised),
        unresolved=report.unresolved_ids,
        realized_gain_ytd=holdings.realized_gain(as_of.year),
        warnings=(*valuation.warnings,
                  *_order_warnings(plan, holdings, valuation, advised, as_of)),
        drift_alerts=alerts,
        inputs_digest=inputs_digest,
    )


def format_recommendation(rec: Recommendation) -> str:
    """Plain-text rendering for a terminal or a message."""
    rows = [
        f"Recommendation for {rec.as_of}   Portfolio: {rec.total_value:,.2f} {rec.currency}"
        f"   New cash: {rec.cash_inflow:,.2f}",
        "",
        f"{'Asset':<28}{'Value':>12}{'Target':>8}{'Weight':>8}{'Diluted':>9}"
        f"{'Band':>17}  {'Status':<14}{'Final':>8}",
    ]
    rows.append("-" * len(rows[-1]))
    for a in rec.assets:
        label = f"{a.name or a.isin}"[:27]
        band = f"[{a.lower_band:6.1%},{a.upper_band:6.1%}]"
        status = a.status + ("*" if a.unresolved else "")
        rows.append(
            f"{label:<28}{a.value:>12,.2f}{a.target_weight:>8.1%}{a.weight:>8.1%}"
            f"{a.diluted_weight:>9.1%}{band:>17}  {status:<14}{a.final_weight:>8.1%}"
        )
    rows.append("")
    if not rec.orders:
        rows.append("Orders: none")
    else:
        rows.append("Orders:")
        for o in rec.orders:
            units = f"  (~{o.units_estimate:,.4f} units)" if o.units_estimate is not None else ""
            if o.kind == "transfer":
                rows.append(
                    f"  transfer      {o.amount:>12,.2f}  {o.source_name or o.source}"
                    f" -> {o.target_name or o.target}{units}"
                )
            else:
                rows.append(
                    f"  contribution  {o.amount:>12,.2f}  -> {o.target_name or o.target}{units}"
                )
    if rec.unresolved:
        rows.append("")
        rows.append(f"* Still outside the band: {', '.join(rec.unresolved)}")
    rows.append("")
    rows.append(
        "Diluted: weight with the new cash in the total; Status compares it to Band."
    )
    rows.append(f"Realised gain this year: {rec.realized_gain_ytd:,.2f} {rec.currency}")
    if rec.drift_alerts:
        rows.append("")
        rows.append("Large drift (only a taxable sale would fix it; the engine does not sell):")
        for alert in rec.drift_alerts:
            rows.append(
                f"  ! {alert.label}: {alert.final_weight:.1%} against a target of "
                f"{alert.target_weight:.1%}; alert above {alert.alert_weight:.1%}"
            )
            for sale in alert.sales:
                rows.append(
                    f"      selling {sale.amount:,.2f} of {sale.name or sale.isin} would "
                    f"realise {sale.gain:+,.2f}"
                )
            rows.append(
                f"      back to {alert.sell_to_weight:.1%}: estimated tax "
                f"{alert.tax:+,.2f} {rec.currency}"
            )
            rows.append(f"      {alert.note}")
    if rec.warnings:
        rows.append("")
        rows.append("Warnings:")
        rows.extend(f"  - {w}" for w in rec.warnings)
    return "\n".join(rows)


def format_status(rec: Recommendation, plan: Plan) -> str:
    """Plain-text overview of the portfolio, from a recommendation with no new cash."""
    invested = sum(a.cost_basis for a in rec.assets)
    gain = sum(a.unrealized_gain for a in rec.assets)
    share = f" ({gain / invested:+.1%})" if invested > 0 else ""
    rows = [
        f"Portfolio on {rec.as_of}: {rec.total_value:,.2f} {rec.currency}   "
        f"Unrealised gain: {gain:+,.2f}{share}   "
        f"Realised in {rec.as_of.year}: {rec.realized_gain_ytd:+,.2f}",
        "",
        f"{'Asset':<22}{'Units':>12}{'Price':>11}{'Date':>7}{'Value':>12}{'Gain':>11}"
        f"{'Weight':>8}{'Target':>8}{'Band':>17}  Status",
    ]
    rows.append("-" * len(rows[-1]))
    for a in rec.assets:
        label = plan.label(a.isin)[:21]
        price = f"{a.price:,.2f}" if a.price is not None else "-"
        date = f"{a.price_date:%d/%m}" if a.price_date is not None else "-"
        band = f"[{a.lower_band:6.1%},{a.upper_band:6.1%}]"
        state = {"ok": "ok", "breached_high": "above band", "breached_low": "below band"}[a.status]
        rows.append(
            f"{label:<22}{a.units:>12,.4f}{price:>11}{date:>7}{a.value:>12,.2f}"
            f"{a.unrealized_gain:>+11,.2f}{a.weight:>8.1%}{a.target_weight:>8.1%}{band:>17}  {state}"
        )
        if a.in_transit:
            rows.append(f"{'':<22}incl. {a.in_transit:,.2f} EUR in transit")
    rows.append("")
    if rec.has_transfers:
        rows.append("Action: a transfer between funds is due now; see `aquifer recommend 0`.")
    elif any(a.status != "ok" for a in rec.assets):
        rows.append("Action: outside a band, but no transfer can fix it; new money will, "
                    "little by little (see `aquifer recommend`).")
    else:
        rows.append("Action: none; every asset is inside its band.")
    if plan.contribution is not None:
        day = (f" on day {plan.contribution.day_of_month}"
               if plan.contribution.day_of_month is not None else "")
        rows.append(f"Next contribution: {plan.contribution.amount:,.2f} {rec.currency}{day}; "
                    "`aquifer recommend` says where it goes.")
    for alert in rec.drift_alerts:
        rows.append(f"! Large drift: {alert.label} at {alert.final_weight:.1%} against "
                    f"{alert.target_weight:.1%}; see `aquifer recommend`.")
    if rec.warnings:
        rows.append("")
        rows.append("Warnings:")
        rows.extend(f"  - {w}" for w in rec.warnings)
    return "\n".join(rows)
