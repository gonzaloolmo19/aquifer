"""The scheduled tasks, shared by the bot and ``aquifer notify``. No rendering here.

* ``recommend``: refresh prices, then the orders for the plan's contribution.
* ``check``: refresh prices, then decide whether anything needs attention:
  a transfer due with no new cash, a large drift, a price that failed, was held back
  or has stopped changing, a transfer in transit for too long, or a plan edited
  without ``plan apply``.

Both write the refreshed prices (with the usual checks and backup) and never
the operations log.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Literal

from aquifer.advice import recommend
from aquifer.contracts.plan import Plan
from aquifer.contracts.recommendation import AssetStatus, Recommendation
from aquifer.holdings import LedgerError, PendingTransfer, replay
from aquifer.io import load_ledger, load_plan, load_prices, save_prices
from aquifer.sources import Getter, PriceUpdate, update_prices
from aquifer.valuation import PENDING_WARN_DAYS
from aquifer.workspace import Workspace, plan_changed

__all__ = ["Report", "TaskName", "run_task"]

TaskName = Literal["recommend", "check"]


@dataclass(frozen=True, slots=True)
class Report:
    """The outcome of a task.

    Attributes:
        task: Which task ran.
        plan: The plan used.
        recommendation: Orders for the contribution (``recommend``) or for no new
            cash (``check``).
        prices: The price refresh, if one was made.
        stale_transfers: Transfers in transit for more than ``PENDING_WARN_DAYS``.
        plan_changed: ``plan.toml`` changed without ``aquifer plan apply`` or ``plan accept``.
    """

    task: TaskName
    plan: Plan
    recommendation: Recommendation
    prices: PriceUpdate | None
    stale_transfers: tuple[PendingTransfer, ...]
    plan_changed: bool = False

    @property
    def stale_prices(self) -> tuple[AssetStatus, ...]:
        """Assets held whose price is older than the plan allows.

        A source can keep answering with the same old quote (a fund that merged, a listing
        that closed), which is no failure for the price refresh. Assets whose refresh failed
        or was held back are left out: they are already reported.
        """
        told = {c.spec.isin for c in (*self.prices.failed, *self.prices.kept)} if (
            self.prices is not None) else set()
        limit = dt.timedelta(days=self.plan.policy.max_price_age_days)
        return tuple(
            a for a in self.recommendation.assets
            if a.units > 0.0 and a.price_date is not None and a.isin not in told
            and self.recommendation.as_of - a.price_date > limit
        )

    @property
    def needs_attention(self) -> bool:
        """For ``check``: whether the investor should hear about it."""
        rec = self.recommendation
        return bool(
            rec.has_transfers
            or rec.drift_alerts
            or self.stale_transfers
            or self.plan_changed
            or self.stale_prices
            or (self.prices is not None and (self.prices.failed or self.prices.kept))
        )


def run_task(
    task: TaskName,
    ws: Workspace,
    today: dt.date,
    get: Getter | None,
    *,
    pause: float = 0.0,
) -> Report:
    """Run one task on the data folder.

    Args:
        task: ``recommend`` or ``check``.
        ws: The data files.
        today: Valuation date.
        get: How to fetch a URL; ``None`` skips the price refresh.
        pause: Seconds between assets when fetching.

    Raises:
        InputError: A data file is invalid.
        EmptyPortfolioError: Nothing is held yet and there is no contribution to place.
    """
    plan = load_plan(ws.plan)
    changed = plan_changed(ws)
    stored = load_prices(ws.prices) if ws.prices.exists() else ()
    update: PriceUpdate | None = None
    if get is not None:
        update = update_prices(plan, stored, get, today, pause=pause)
        if any(c.status == "updated" for c in update.changes):
            save_prices(update.quotes, ws.prices)
        stored = update.quotes
    ledger = load_ledger(ws.ledger)
    cash = None if task == "recommend" else 0.0
    try:
        rec = recommend(plan, ledger.operations, stored, today, cash_inflow=cash)
        pending = replay(ledger.operations, today).pending
    except LedgerError as err:
        raise ledger.locate(err) from None
    stale = tuple(p for p in pending if (today - p.date).days > PENDING_WARN_DAYS)
    return Report(task, plan, rec, update, stale, changed)
