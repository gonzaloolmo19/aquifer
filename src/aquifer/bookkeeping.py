"""Recording operations: build one from what was typed, check it, and show its effect.

Nothing is written here (see :mod:`aquifer.workspace`). A new operation is
checked against the whole log before it can be written:

* the asset, and the other fund of a transfer, must be in the plan;
* a transfer must be allowed by the tax rules and the plan's groups
  (:func:`~aquifer.valuation.check_operations`);
* replaying the log with the operation must succeed: no selling more than is
  held, no ``transfer_in`` without its ``transfer_out``;
* it cannot be dated in the future.

The preview then shows the position before and after, the gain and estimated
tax of a sale, and warnings that usually reveal a typo: a price per unit far
from the last known price, a date older than the last operation, or a row that
is already in the log.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.holdings import UNIT_TOL, Holdings, LedgerError, replay
from aquifer.tax import (
    LOSS_WINDOW_MONTHS,
    estimate_sale,
    incremental_tax,
    repurchase_blocks_loss,
)
from aquifer.valuation import check_operations, latest_prices

__all__ = [
    "PRICE_CHECK",
    "OperationError",
    "Position",
    "Preview",
    "make_operation",
    "pending_source",
    "preview",
    "same_operation",
    "SaleSimulation",
    "simulate_sale",
]

#: A price per unit further than this from the last known price triggers a warning.
PRICE_CHECK: Final = 0.05

#: For a transfer in, units further than this from what the money in transit buys at the
#: last known price trigger a warning. Looser than ``PRICE_CHECK``: the price moves between
#: the redemption and the arrival, days later (N9).
TRANSFER_CHECK: Final = 0.10


class OperationError(ValueError):
    """The operation cannot be recorded; the message says why."""


def make_operation(
    plan: Plan,
    kind: OperationKind,
    asset: str,
    units: float,
    amount: float | None,
    date: dt.date,
    counterparty: str | None = None,
    note: str = "",
) -> Operation:
    """An operation from user input, with assets given by alias or ISIN.

    Raises:
        OperationError: Unknown asset, or values the operation format refuses.
    """
    try:
        isin = plan.resolve(asset).isin
        other = plan.resolve(counterparty).isin if counterparty is not None else None
    except KeyError as err:
        raise OperationError(err.args[0]) from None
    try:
        return Operation(date=date, kind=kind, isin=isin, units=units, amount=amount,
                         counterparty=other, note=note)
    except ValidationError as err:
        details = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in err.errors())
        raise OperationError(details) from None


def pending_source(plan: Plan, holdings: Holdings, target: str) -> str:
    """The fund a pending transfer to ``target`` comes from, when there is exactly one.

    Raises:
        OperationError: No pending transfer to ``target``, or several from different funds.
    """
    sources = list(dict.fromkeys(p.source for p in holdings.pending if p.target == target))
    if not sources:
        raise OperationError(f"no transfer to {plan.label(target)} is in transit")
    if len(sources) > 1:
        names = ", ".join(plan.label(s) for s in sources)
        raise OperationError(f"transfers to {plan.label(target)} come from {names}: say which")
    return sources[0]


@dataclass(frozen=True, slots=True)
class Position:
    """Holding of one asset: units, acquisition cost and EUR on its way to it."""

    units: float
    cost_basis: float
    in_transit: float

    @classmethod
    def of(cls, holdings: Holdings, isin: str) -> Position:
        return cls(holdings.units(isin), holdings.cost_basis(isin), holdings.incoming(isin))


@dataclass(frozen=True, slots=True)
class Preview:
    """What an operation would change, before it is written.

    Attributes:
        operation: The operation, with ISINs resolved.
        before: Position of each asset involved, before.
        after: The same, after.
        realized_gain: For a sale, the gain it realises (FIFO); else ``None``.
        tax: For a sale, the extra tax on this year's savings base; else ``None``.
        unit_price: ``amount / units``, when there is an amount.
        last_price: The last known price of the asset on or before the date.
        warnings: Things to check before confirming.
    """

    operation: Operation
    before: dict[str, Position]
    after: dict[str, Position]
    realized_gain: float | None
    tax: float | None
    unit_price: float | None
    last_price: PriceQuote | None
    warnings: tuple[str, ...]


def preview(
    plan: Plan,
    operations: Sequence[Operation],
    prices: Sequence[PriceQuote],
    op: Operation,
    today: dt.date,
) -> Preview:
    """Check ``op`` against the plan and the log; show its effect.

    Raises:
        OperationError: The operation cannot be recorded.
    """
    involved = [op.isin] + ([op.counterparty] if op.counterparty is not None else [])
    for isin in involved:
        if isin not in plan.isins:
            raise OperationError(f"{isin} is not in the plan")
    if op.date > today:
        raise OperationError(f"the date {op.date} is in the future")
    problems = check_operations(plan, [op])
    if problems:
        raise OperationError(problems[0])
    try:
        before = replay(operations)
    except LedgerError as err:
        raise OperationError(f"the log already has a problem: {err.detail}") from None
    try:
        after = replay([*operations, op])
    except LedgerError as err:
        raise OperationError(err.detail) from None

    gain: float | None = None
    tax: float | None = None
    if op.kind == "sell":
        year = op.date.year
        gain = after.realized_gain(year) - before.realized_gain(year)
        tax = incremental_tax(gain, before.realized_gain(year))

    warnings: list[str] = []
    unit_price = op.amount / op.units if op.amount is not None else None
    last = latest_prices(prices, op.date).get(op.isin)
    if unit_price is not None and last is not None:
        gap = unit_price / last.price - 1.0
        if abs(gap) > PRICE_CHECK:
            warnings.append(
                f"{unit_price:,.4f} EUR per unit is {gap:+.1%} from the last known price "
                f"{last.price:,.4f} ({last.date}): check the units and the amount"
            )
    if op.kind == "transfer_in" and last is not None:
        remaining = list(after.pending)
        settled = []
        for p in before.pending:          # the transfer this arrival settles
            if p in remaining:
                remaining.remove(p)
            else:
                settled.append(p)
        if settled:
            amount = settled[0].amount
            expected = amount / last.price
            gap = op.units / expected - 1.0
            if abs(gap) > TRANSFER_CHECK:
                warnings.append(
                    f"{op.units:,.4f} units received for {amount:,.2f} EUR in transit: at the "
                    f"last known price {last.price:,.4f} ({last.date}) that is about "
                    f"{expected:,.4f} units ({gap:+.1%}); check the units"
                )
    if any(same_operation(op, other) for other in operations):
        warnings.append("an identical operation is already in the log: is this a repeat?")
    if before.as_of is not None and op.date < before.as_of:
        warnings.append(
            f"dated before the last operation ({before.as_of}); the log is replayed in date order"
        )
    if op.kind == "transfer_out":
        warnings.append(
            "the money counts as in transit until the transfer in is recorded "
            "(aquifer transfer in)"
        )
    if op.kind == "buy":
        kind = plan.asset(op.isin).kind
        sold = repurchase_blocks_loss(before.disposals, op.isin, kind, op.date)
        if sold is not None:
            warnings.append(
                f"{op.isin} was sold at a loss on {sold}: buying it within "
                f"{LOSS_WINDOW_MONTHS[kind]} months defers that loss (art. 33.5 LIRPF)"
            )
    if op.kind == "sell" and gain is not None and gain < 0.0:
        warnings.append(
            "a loss only counts if no units of the same asset are bought within two months "
            "before or after the sale (one year for unlisted funds; art. 33.5 LIRPF)"
        )
    return Preview(
        operation=op,
        before={i: Position.of(before, i) for i in involved},
        after={i: Position.of(after, i) for i in involved},
        realized_gain=gain,
        tax=tax,
        unit_price=unit_price,
        last_price=last,
        warnings=tuple(warnings),
    )


def same_operation(a: Operation, b: Operation) -> bool:
    """Equal up to float noise: used to warn about a row typed twice."""
    return (
        a.date == b.date and a.kind == b.kind and a.isin == b.isin
        and math.isclose(a.units, b.units, rel_tol=1e-9)
        and (a.amount is None) == (b.amount is None)
        and (a.amount is None or b.amount is None or math.isclose(a.amount, b.amount))
    )


@dataclass(frozen=True, slots=True)
class SaleSimulation:
    """What selling part of an asset would realise, without recording anything.

    Attributes:
        isin: The asset.
        units: Units sold.
        held: Units held before the sale.
        price: Price per unit assumed (the last known one).
        price_date: Its date.
        proceeds: ``units × price``, EUR (no fees).
        cost: Acquisition cost of the units sold, oldest lots first (FIFO).
        gain: ``proceeds − cost``; negative for a loss.
        prior_gain: Net gain already realised this year, before the sale.
        tax: Extra tax on this year's savings base (negative: a loss saves tax).
        notes: Things to keep in mind (the two-month rule for losses, ...).
    """

    isin: str
    units: float
    held: float
    price: float
    price_date: dt.date
    proceeds: float
    cost: float
    gain: float
    prior_gain: float
    tax: float
    notes: tuple[str, ...]

    @property
    def effective_rate(self) -> float:
        """Tax per EUR sold."""
        return self.tax / self.proceeds if self.proceeds > 0.0 else 0.0


def simulate_sale(
    plan: Plan,
    operations: Sequence[Operation],
    prices: Sequence[PriceQuote],
    asset: str,
    today: dt.date,
    *,
    units: float | None = None,
    amount: float | None = None,
) -> SaleSimulation:
    """Gain and tax of selling ``units`` (or ``amount`` EUR) of ``asset`` today.

    The price is the last known one; fees are ignored. Units leave oldest first,
    as Spanish law requires for both funds and ETFs.

    Raises:
        OperationError: Unknown asset, no price, nothing held, more than held,
            or not exactly one of ``units`` and ``amount``.
    """
    if (units is None) == (amount is None):
        raise OperationError("give either the units or the EUR amount to sell")
    try:
        isin = plan.resolve(asset).isin
    except KeyError as err:
        raise OperationError(err.args[0]) from None
    try:
        holdings = replay(operations, today)
    except LedgerError as err:
        raise OperationError(f"the log has a problem: {err.detail}") from None
    quote = latest_prices(prices, today).get(isin)
    if quote is None:
        raise OperationError(f"{isin} has no known price; run a price update first")
    held = holdings.units(isin)
    if held <= 0.0:
        raise OperationError(f"no units of {isin} are held")
    if units is None:
        assert amount is not None
        units = amount / quote.price
    if not (math.isfinite(units) and units > 0.0):
        raise OperationError("the amount to sell must be positive")
    if units > held + UNIT_TOL * max(1.0, held):
        raise OperationError(f"selling {units:,.6g} units, but only {held:,.6g} are held")
    units = min(units, held)
    prior = holdings.realized_gain(today.year)
    est = estimate_sale(holdings.lots_of(isin), units * quote.price, quote.price, prior)
    notes: list[str] = []
    if est.gain < 0.0:
        notes.append(
            "a loss only counts if no units of the same asset are bought within two months "
            "before or after the sale (one year for unlisted funds; art. 33.5 LIRPF)"
        )
    if plan.asset(isin).kind == "fund":
        notes.append("moving to another fund with a transfer (traspaso) defers this tax")
    stale = (today - quote.date).days
    if stale > 7:
        notes.append(f"the price is from {quote.date}, {stale} days ago")
    return SaleSimulation(isin, units, held, quote.price, quote.date, est.proceeds, est.cost,
                          est.gain, prior, est.tax, tuple(notes))
