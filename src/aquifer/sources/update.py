"""Refresh the latest price of every plan asset, keeping the old one unless the new one passes.

For each asset of the plan the sources are tried in order (the plan's
``price_source``, or the defaults: FT for a fund; justETF then FT for an ETF).
The first quote obtained is then checked against the stored one:

* a date after today is refused (``failed``);
* an older date than the stored price keeps the stored price (``kept``);
* a move of more than ``max_jump`` (15 % by default) keeps the stored price
  unless the caller accepts it (``kept``): a wrong listing, a split or a bad
  tick is likelier than a real daily move of that size in a fund;
* otherwise the new quote replaces it (``updated``, or ``unchanged`` if equal).

The result holds one row per plan asset, the latest only, plus the stored rows
of assets that are not in the plan, untouched. Nothing is written here; the
caller writes the file once everything is known.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import ValidationError

from aquifer.contracts.plan import AssetSpec, Plan, PriceSourceName
from aquifer.contracts.prices import PriceQuote
from aquifer.sources import ft, justetf, yahoo
from aquifer.sources.http import Getter, SourceError
from aquifer.valuation import latest_prices

__all__ = [
    "DEFAULT_MAX_JUMP",
    "PriceChange",
    "PriceUpdate",
    "default_sources",
    "update_prices",
    "with_jumps_accepted",
]

#: Largest accepted move against the stored price without confirmation.
DEFAULT_MAX_JUMP: Final = 0.15

SOURCES: Final[dict[PriceSourceName, Callable[[AssetSpec, Getter], PriceQuote]]] = {
    "ft": ft.latest,
    "justetf": justetf.latest,
    "yahoo": yahoo.latest,
}

Status = Literal["updated", "unchanged", "kept", "failed"]


def default_sources(spec: AssetSpec) -> tuple[PriceSourceName, ...]:
    """Sources to try for an asset, in order."""
    if spec.price_source is not None:
        return (spec.price_source,)
    return ("ft",) if spec.kind == "fund" else ("justetf", "ft")


@dataclass(frozen=True, slots=True)
class PriceChange:
    """What happened to one asset's price.

    Attributes:
        spec: The plan asset.
        old: The stored price before the update, if any.
        new: The price obtained, if any (also when it was not accepted).
        status: ``updated``, ``unchanged``, ``kept`` (the stored price stays) or
            ``failed`` (no usable price; the stored one, if any, stays).
        detail: Why, for ``kept`` and ``failed``; the errors of each source tried.
    """

    spec: AssetSpec
    old: PriceQuote | None
    new: PriceQuote | None
    status: Status
    detail: str = ""

    @property
    def kept(self) -> PriceQuote | None:
        """The price that ends up stored for this asset."""
        return self.new if self.status in ("updated", "unchanged") else self.old

    @property
    def change(self) -> float | None:
        """Relative move of the new price against the stored one."""
        if self.old is None or self.new is None:
            return None
        return self.new.price / self.old.price - 1.0


@dataclass(frozen=True, slots=True)
class PriceUpdate:
    """The outcome for every plan asset, and the rows to store."""

    changes: tuple[PriceChange, ...]
    quotes: tuple[PriceQuote, ...]

    @property
    def failed(self) -> tuple[PriceChange, ...]:
        return tuple(c for c in self.changes if c.status == "failed")

    @property
    def kept(self) -> tuple[PriceChange, ...]:
        return tuple(c for c in self.changes if c.status == "kept")

    @property
    def jumps(self) -> tuple[PriceQuote, ...]:
        """New prices held back only for moving too much (not for being older)."""
        return tuple(
            c.new for c in self.kept
            if c.new is not None and (c.old is None or c.new.date >= c.old.date)
        )


def with_jumps_accepted(
    stored: Sequence[PriceQuote], jumps: Sequence[PriceQuote]
) -> tuple[PriceQuote, ...]:
    """``stored`` with the held-back ``jumps`` accepted after a check by hand.

    A jump replaces the stored prices of its asset unless a newer price was stored
    meanwhile.
    """
    latest = latest_prices(stored, dt.date.max)
    take = {
        q.isin: q for q in jumps
        if q.isin not in latest or latest[q.isin].date <= q.date
    }
    kept = [q for q in stored if q.isin not in take]
    return (*kept, *take.values())


def _judge(
    spec: AssetSpec,
    old: PriceQuote | None,
    new: PriceQuote,
    today: dt.date,
    max_jump: float,
    accept_jumps: bool,
) -> PriceChange:
    if new.date > today:
        return PriceChange(spec, old, new, "failed", f"the source dates it {new.date}, after today")
    if old is None:
        return PriceChange(spec, old, new, "updated")
    if new.date < old.date:
        return PriceChange(
            spec, old, new, "kept", f"the source has {new.date}, older than the stored {old.date}"
        )
    if new.date == old.date and new.price == old.price:
        return PriceChange(spec, old, new, "unchanged")
    move = new.price / old.price - 1.0
    if abs(move) > max_jump and not accept_jumps:
        return PriceChange(
            spec,
            old,
            new,
            "kept",
            f"moved {move:+.1%} since {old.date}, more than {max_jump:.0%}: check it, then "
            "rerun with --accept-jumps",
        )
    return PriceChange(spec, old, new, "updated")


def update_prices(
    plan: Plan,
    stored: Sequence[PriceQuote],
    get: Getter,
    today: dt.date,
    *,
    max_jump: float = DEFAULT_MAX_JUMP,
    accept_jumps: bool = False,
    pause: float = 0.0,
) -> PriceUpdate:
    """Fetch and check the latest price of every plan asset.

    Args:
        plan: The plan; its assets are priced.
        stored: The prices on file.
        get: How to fetch a URL (:func:`~aquifer.sources.http.http_get`, or a fake).
        today: Quotes dated later are refused.
        max_jump: Largest relative move accepted without ``accept_jumps``.
        accept_jumps: Accept larger moves (after checking them by hand).
        pause: Seconds to wait between assets, to be polite to the sites.
    """
    if not max_jump > 0.0:
        raise ValueError("max_jump must be > 0")
    latest = latest_prices(stored, dt.date.max)
    changes: list[PriceChange] = []
    for n, spec in enumerate(plan.assets):
        if n and pause > 0.0:
            time.sleep(pause)
        old = latest.get(spec.isin)
        errors: list[str] = []
        new: PriceQuote | None = None
        for name in default_sources(spec):
            try:
                new = SOURCES[name](spec, get)
                break
            except SourceError as err:
                errors.append(f"{name}: {err}")
            except ValidationError as err:  # a price of 0, for instance
                detail = "; ".join(f"{e['msg']}, got {e['input']!r}" for e in err.errors())
                errors.append(f"{name}: unusable price ({detail})")
        if new is None:
            changes.append(PriceChange(spec, old, None, "failed", "; ".join(errors)))
        else:
            changes.append(_judge(spec, old, new, today, max_jump, accept_jumps))

    in_plan = set(plan.isins)
    quotes = [q for c in changes if (q := c.kept) is not None]
    quotes.extend(q for q in stored if q.isin not in in_plan)
    return PriceUpdate(tuple(changes), tuple(quotes))
