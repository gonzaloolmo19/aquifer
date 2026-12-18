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
* The deferral of losses on repurchase (art. 33.5 f and g) is not modelled.

This is an estimate for decisions, not tax advice. Pure functions, no I/O.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from aquifer.holdings import UNIT_TOL, Lot

__all__ = ["SAVINGS_SCALE", "SaleEstimate", "estimate_sale", "incremental_tax", "savings_tax"]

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
