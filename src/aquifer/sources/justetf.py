"""justETF (www.justetf.com): ETFs by ISIN, priced in EUR.

Not an official API: it is the JSON the justETF site loads for its quote box.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Final

from aquifer.contracts.plan import AssetSpec
from aquifer.contracts.prices import PriceQuote
from aquifer.sources.http import Getter, SourceError

__all__ = ["latest", "parse_quote"]

BASE: Final = "https://www.justetf.com/api/etfs"


def parse_quote(body: str) -> tuple[dt.date, float, str]:
    """(date, price, trading venue) of a justETF quote answer.

    The venue is where the price comes from, e.g. ``"XETRA"``, or ``"NAV"`` when
    justETF falls back to the fund's net asset value; ``""`` if not given.

    Raises:
        SourceError: justETF has no quote for the ISIN, or the answer is unreadable.
    """
    try:
        data = json.loads(body)
    except ValueError as err:
        raise SourceError(f"justETF: unreadable answer ({err})") from None
    if not isinstance(data, dict) or data.get("latestQuote") is None:
        raise SourceError("justETF has no quote for this ISIN (unknown, or not an ETF)")
    try:
        price = float(data["latestQuote"]["raw"])
        date = dt.date.fromisoformat(data["latestQuoteDate"])
    except (ValueError, KeyError, TypeError) as err:
        raise SourceError(f"justETF: unreadable quote ({err!r})") from None
    return date, price, str(data.get("quoteTradingVenue") or "")


def latest(spec: AssetSpec, get: Getter) -> PriceQuote:
    """Latest EUR price of an ETF of the plan.

    Raises:
        SourceError: Network failure, unknown ISIN, unreadable answer.
    """
    isin = spec.price_symbol or spec.isin
    body = get(f"{BASE}/{isin}/quote?locale=en&currency=EUR&isin={isin}")
    date, price, venue = parse_quote(body.decode("utf-8", "replace"))
    source = f"justetf:{venue}" if venue else "justetf"
    return PriceQuote(isin=spec.isin, date=date, price=price, source=source)
