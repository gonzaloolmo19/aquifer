"""Price quotes: one price per asset and date."""

from __future__ import annotations

import datetime as dt

from pydantic import Field

from aquifer.contracts.common import Contract, Currency, Isin

__all__ = ["PriceQuote"]


class PriceQuote(Contract):
    """The price of one unit on one date.

    Attributes:
        isin: The asset.
        date: Date the price refers to (the NAV date for a fund).
        price: Price of one unit (> 0).
        currency: Only ``"EUR"`` for now (KNOWN_ISSUES M14).
        source: Where it came from, e.g. ``"manual"`` or a provider name.
    """

    isin: Isin
    date: dt.date
    price: float = Field(gt=0.0)
    currency: Currency = "EUR"
    source: str = "manual"
