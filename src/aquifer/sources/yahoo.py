"""Yahoo Finance: any asset by its Yahoo ticker (``price_symbol``, e.g. ``"EUNL.DE"``).

Not an official API (Yahoo closed it in 2017), and it often refuses automated
clients with HTTP 429. Only used when the plan asks for it.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.parse
from typing import Final

from aquifer.contracts.plan import AssetSpec
from aquifer.contracts.prices import PriceQuote
from aquifer.sources.http import Getter, SourceError

__all__ = ["latest", "parse_chart"]

BASE: Final = "https://query1.finance.yahoo.com/v8/finance/chart"


def parse_chart(body: str) -> tuple[dt.date, float, str]:
    """(date, price, currency) of a Yahoo chart answer.

    Raises:
        SourceError: The answer reports an error or lacks the price.
    """
    try:
        data = json.loads(body)["chart"]
        if data.get("error"):
            raise SourceError(f"Yahoo: {data['error']}")
        meta = data["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        moment = dt.datetime.fromtimestamp(int(meta["regularMarketTime"]), dt.UTC)
        currency = str(meta["currency"])
    except (ValueError, KeyError, TypeError, IndexError) as err:
        raise SourceError(f"Yahoo: unreadable answer ({err!r})") from None
    return moment.date(), price, currency


def latest(spec: AssetSpec, get: Getter) -> PriceQuote:
    """Latest price of a plan asset by its ticker.

    Raises:
        SourceError: No ticker, network failure, non-EUR quote, unreadable answer.
    """
    if spec.price_symbol is None:
        raise SourceError("Yahoo needs the ticker in price_symbol")
    symbol = urllib.parse.quote(spec.price_symbol, safe="")
    body = get(f"{BASE}/{symbol}?range=5d&interval=1d")
    date, price, currency = parse_chart(body.decode("utf-8", "replace"))
    if currency != "EUR":
        raise SourceError(f"Yahoo: {spec.price_symbol} is quoted in {currency}, not EUR")
    return PriceQuote(isin=spec.isin, date=date, price=price, source=f"yahoo:{spec.price_symbol}")
