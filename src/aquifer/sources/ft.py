"""Financial Times markets data (markets.ft.com): funds and ETFs.

Not an official API: these are the pages the FT site itself shows, so their
layout may change. Every parser fails loudly (:class:`SourceError`) rather than
guess.

* **Funds:** the symbol is ``ISIN:EUR``; the historical-prices page lists the
  NAV per date.
* **ETFs:** the search API maps the ISIN to its listings (``TICKER:EXCHANGE:CCY``);
  a EUR listing is chosen, Xetra first. Its historical page lists closes.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.parse
from typing import Final

from aquifer.contracts.plan import AssetSpec
from aquifer.contracts.prices import PriceQuote
from aquifer.sources.http import Getter, SourceError

__all__ = ["latest", "parse_history", "parse_search", "pick_listing"]

BASE: Final = "https://markets.ft.com/data"
#: Preferred exchanges for a EUR listing of an ETF, in order.
EXCHANGES: Final = ("GER", "AEX", "PAR", "MIL", "FRA", "MCE", "BRU", "STU")

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_LONG_DATE = re.compile(r'mod-ui-hide-small-below">([^<]+)<')
_CURRENCY = re.compile(r'"currency":\s*"([A-Z]{3})"')


def parse_history(page: str) -> list[tuple[dt.date, float]]:
    """(date, close) rows of an FT historical-prices page, newest first.

    Raises:
        SourceError: The page has no price table, or a row cannot be read.
    """
    rows: list[tuple[dt.date, float]] = []
    for row in _ROW.findall(page):
        cells = _CELL.findall(row)
        if len(cells) < 5:
            continue
        found = _LONG_DATE.search(cells[0])
        if found is None:
            continue
        try:
            date = dt.datetime.strptime(html.unescape(found.group(1)).strip(), "%A, %B %d, %Y")
            close = float(re.sub(r"<[^>]+>", "", cells[4]).replace(",", "").strip())
        except ValueError as err:
            raise SourceError(f"FT: unreadable price row ({err})") from None
        rows.append((date.date(), close))
    if not rows:
        raise SourceError("FT: no price table in the page (layout changed, or unknown symbol)")
    return rows


def page_currency(page: str) -> str | None:
    """Currency the FT page declares for the security, if any."""
    found = _CURRENCY.search(html.unescape(page))
    return found.group(1) if found else None


def parse_search(body: str) -> list[tuple[str, str]]:
    """(symbol, asset class) of every security in an FT search answer."""
    try:
        data = json.loads(body)
        return [(s["symbol"], s.get("assetClass", "")) for s in data["data"]["security"]]
    except (ValueError, KeyError, TypeError) as err:
        raise SourceError(f"FT: unreadable search answer ({err!r})") from None


def pick_listing(listings: list[tuple[str, str]]) -> str:
    """The EUR listing of an ETF to price it with, preferring :data:`EXCHANGES` in order.

    Raises:
        SourceError: No EUR listing.
    """
    if not listings:
        raise SourceError("FT: the FT does not know this ISIN")
    eur = [sym for sym, cls in listings if sym.endswith(":EUR") and cls in ("ETFs", "")]
    if not eur:
        raise SourceError("FT: no EUR listing of this ETF")

    def rank(symbol: str) -> int:
        parts = symbol.split(":")
        exchange = parts[1] if len(parts) == 3 else ""
        return EXCHANGES.index(exchange) if exchange in EXCHANGES else len(EXCHANGES)

    return min(eur, key=rank)


def latest(spec: AssetSpec, get: Getter) -> PriceQuote:
    """Latest price of a plan asset from the FT.

    Raises:
        SourceError: Network failure, unknown asset, no EUR listing, unreadable page.
    """
    if spec.price_symbol is not None:
        symbol = spec.price_symbol
    elif spec.kind == "fund":
        symbol = f"{spec.isin}:EUR"
    else:
        symbol = pick_listing(_search(spec.isin, get))
    section = "funds" if spec.kind == "fund" else "etfs"
    url = f"{BASE}/{section}/tearsheet/historical?s={urllib.parse.quote(symbol, safe=':')}"
    page = get(url).decode("utf-8", "replace")
    currency = page_currency(page)
    if currency is not None and currency != "EUR":
        raise SourceError(f"FT: {symbol} is quoted in {currency}, not EUR")
    try:
        date, price = parse_history(page)[0]
    except SourceError:
        if spec.price_symbol is not None:
            raise
        raise SourceError(f"FT: no price for {symbol}; {_diagnose(spec, get)}") from None
    return PriceQuote(isin=spec.isin, date=date, price=price, source=f"ft:{symbol}")


def _search(isin: str, get: Getter) -> list[tuple[str, str]]:
    body = get(f"{BASE}/searchapi/searchsecurities?query={isin}")
    return parse_search(body.decode("utf-8", "replace"))


def _diagnose(spec: AssetSpec, get: Getter) -> str:
    """Why a fund has no EUR price, from what the FT search knows about its ISIN."""
    try:
        listings = [(sym, cls) for sym, cls in _search(spec.isin, get)
                    if sym.startswith(spec.isin) or cls == "ETFs"]
    except SourceError:
        return "the FT search did not answer either"
    if not listings:
        return "the FT does not know this ISIN"
    if any(cls == "ETFs" for _, cls in listings):
        return 'the FT lists it as an ETF: set kind = "etf" in the plan'
    others = ", ".join(sym for sym, _ in listings)
    return f"the FT only has {others}: use the EUR share class of this fund"
