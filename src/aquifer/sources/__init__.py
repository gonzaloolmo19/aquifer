"""Phase 3: price acquisition, kept apart from the calculation.

* :mod:`~aquifer.sources.http`: the only network code (:func:`http_get`).
* :mod:`~aquifer.sources.ft`, :mod:`~aquifer.sources.justetf`,
  :mod:`~aquifer.sources.yahoo`: one module per website. Each parses its pages
  with pure functions and returns validated
  :class:`~aquifer.contracts.prices.PriceQuote` objects.
* :mod:`~aquifer.sources.update`: tries the sources of each plan asset and
  checks the new price against the stored one before replacing it.

None of the websites offers an official API, so any of them may change. A
broken source fails loudly for its assets and leaves the others, and the stored
prices, untouched.
"""

from aquifer.sources.http import Getter, SourceError, http_get
from aquifer.sources.update import (
    DEFAULT_MAX_JUMP,
    PriceChange,
    PriceUpdate,
    default_sources,
    update_prices,
    with_jumps_accepted,
)

__all__ = [
    "DEFAULT_MAX_JUMP",
    "Getter",
    "PriceChange",
    "PriceUpdate",
    "SourceError",
    "default_sources",
    "http_get",
    "update_prices",
    "with_jumps_accepted",
]
