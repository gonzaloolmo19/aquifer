r"""Spanish savings-income tax on the sale of fund or ETF units.

Scale of the savings base (arts. 66 and 76 LIRPF; state plus regional scale,
in force for 2026):

=====================  =====
Base (EUR)             Rate
=====================  =====
0 – 6,000              19 %
6,000 – 50,000         21 %
50,000 – 200,000       23 %
200,000 – 300,000      27 %
above 300,000          30 %
=====================  =====

Approximations:

* The savings base is taken to be only the gains realised on these assets.
  Dividends, interest and other gains or losses of the year are not seen unless
  passed in ``prior_base``.
* A net loss lowers the tax only down to a zero base. Carrying losses forward
  four years and offsetting them against other income (art. 49) are ignored.
* The deferral of losses on repurchase (art. 33.5 f and g) is not in the figures. It is
  only pointed out: :func:`repurchase_blocks_loss` tells when a purchase falls in the window.

This is an estimate for decisions, not tax advice. Pure functions, no I/O.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from aquifer.contracts.plan import AssetKind
from aquifer.holdings import UNIT_TOL, Disposal, Lot

__all__ = [
    "LOSS_WINDOW_MONTHS",
    "SAVINGS_SCALE",
    "SaleEstimate",
    "estimate_sale",
    "incremental_tax",
    "months_later",
    "repurchase_blocks_loss",
    "savings_tax",
]

#: Months before and after a sale at a loss in which buying the same security defers the
#: loss: listed ones (art. 33.5 f LIRPF) and unlisted ones (art. 33.5 g).
LOSS_WINDOW_MONTHS: Final[dict[AssetKind, int]] = {"etf": 2, "fund": 12}

#: Losses below this (EUR) are rounding, not losses.
_CENT: Final = 0.01

#: (upper limit of the bracket, rate), ascending.
SAVINGS_SCALE: Final[tuple[tuple[float, float], ...]] = (
    (6_000.0, 0.19),
    (50_000.0, 0.21),
    (200_000.0, 0.23),
    (300_000.0, 0.27),
    (math.inf, 0.30),
)


def savings_tax(base: float) -> float:
    """Tax due on a savings base (EUR); a non-positive base pays nothing."""
    tax = 0.0
    lower = 0.0
    for upper, rate in SAVINGS_SCALE:
        if base <= lower:
            break
        tax += (min(base, upper) - lower) * rate
        lower = upper
    return tax


def incremental_tax(gain: float, prior_base: float = 0.0) -> float:
    """Extra tax caused by ``gain`` on top of a base of ``prior_base`` already realised.

    Negative for a loss that lowers a positive base, never below what makes the
    base zero.
    """
    return savings_tax(max(prior_base + gain, 0.0)) - savings_tax(max(prior_base, 0.0))


def months_later(day: dt.date, months: int) -> dt.date:
    """The same day ``months`` later, or the last day of that month if it is shorter."""
    year, month0 = divmod(day.year * 12 + day.month - 1 + months, 12)
    last = calendar.monthrange(year, month0 + 1)[1]
    return dt.date(year, month0 + 1, min(day.day, last))


def repurchase_blocks_loss(
    disposals: Sequence[Disposal], isin: str, kind: AssetKind, bought: dt.date
) -> dt.date | None:
    """Date of the latest sale of ``isin`` at a loss that a purchase on ``bought`` defers.

    ``None`` if there is none. Only sales up to ``bought`` count: the purchases before a
    sale are the seller's to check when selling.
    """
    months = LOSS_WINDOW_MONTHS[kind]
    loss: dict[dt.date, float] = {}
    for d in disposals:
        if d.isin == isin and d.date <= bought <= months_later(d.date, months):
            loss[d.date] = loss.get(d.date, 0.0) + d.gain
    return max((date for date, gain in loss.items() if gain <= -_CENT), default=None)


@dataclass(frozen=True, slots=True)
class SaleEstimate:
    """What selling some units would realise, before execution."""

    units: float
    proceeds: float
    cost: float
    gain: float
    tax: float

    @property
    def tax_rate_on_proceeds(self) -> float:
        """Tax per EUR sold: the effective one-way cost of the sale."""
        return self.tax / self.proceeds if self.proceeds > 0.0 else 0.0


def estimate_sale(
    lots: Sequence[Lot], amount: float, price: float, prior_base: float = 0.0
) -> SaleEstimate:
    """Gain and tax of selling ``amount`` EUR of an asset at ``price``, oldest lots first.

    Args:
        lots: Open lots of one asset, oldest first (as in :class:`~aquifer.holdings.Holdings`).
        amount: EUR to sell (≥ 0).
        price: Price per unit (> 0).
        prior_base: Savings base already realised this year (see the module notes).

    Raises:
        ValueError: Selling more than is held, or invalid numbers.
    """
    if not (math.isfinite(price) and price > 0.0):
        raise ValueError("price must be finite and > 0")
    if not (math.isfinite(amount) and amount >= 0.0):
        raise ValueError("amount must be finite and >= 0")
    units = amount / price
    held = math.fsum(lot.units for lot in lots)
    if units > held + UNIT_TOL * max(1.0, held):
        raise ValueError(f"selling {units:g} units, but only {held:g} are held")
    remaining = units
    cost = 0.0
    for lot in lots:
        if remaining <= 0.0:
            break
        take = min(lot.units, remaining)
        cost += lot.cost * take / lot.units
        remaining -= take
    gain = amount - cost
    return SaleEstimate(units, amount, cost, gain, incremental_tax(gain, prior_base))
