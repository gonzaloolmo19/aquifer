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


def parse_quote(body: str) -> tuple[dt.date, float]:
    """(date, price) of a justETF quote answer.

    Raises:
        SourceError: The answer lacks the latest quote or its date.
    """
    try:
        data = json.loads(body)
        price = float(data["latestQuote"]["raw"])
        date = dt.date.fromisoformat(data["latestQuoteDate"])
    except (ValueError, KeyError, TypeError) as err:
        raise SourceError(f"justETF: unreadable quote ({err!r})") from None
    return date, price


def latest(spec: AssetSpec, get: Getter) -> PriceQuote:
    """Latest EUR price of an ETF of the plan.

    Raises:
        SourceError: Network failure, unknown ISIN, unreadable answer.
    """
    isin = spec.price_symbol or spec.isin
    body = get(f"{BASE}/{isin}/quote?locale=en&currency=EUR&isin={isin}")
    date, price = parse_quote(body.decode("utf-8", "replace"))
    return PriceQuote(isin=spec.isin, date=date, price=price, source="justetf")
