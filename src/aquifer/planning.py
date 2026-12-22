"""Checking a proposed plan before it replaces the current one. Nothing is written here.

:func:`check_plan` validates the text of a new ``plan.toml``, lists what changes
against the current plan, and runs this month's recommendation with it. That
last run catches problems that the file alone cannot show, such as an asset
still held that the new plan drops, or a band that collapses.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from aquifer.advice import recommend
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.holdings import LedgerError
from aquifer.io import InputError, load_plan, parse_plan
from aquifer.valuation import EmptyPortfolioError

__all__ = ["PlanCheck", "check_plan", "current_plan", "plan_changes"]


#: EUR used to try a plan when nothing is held and it names no contribution.
TRIAL_CASH: Final = 1_000.0


def current_plan(path: Path) -> Plan | None:
    """The plan in force, or ``None`` if there is none or it does not load (a fresh template).

    A proposal can then replace a template: there is simply nothing to compare it with.
    """
    try:
        return load_plan(path)
    except (FileNotFoundError, InputError):
        return None


@dataclass(frozen=True, slots=True)
class PlanCheck:
    """The verdict on a proposed plan.

    Attributes:
        plan: The proposed plan, if the file is valid.
        problems: Why it cannot be used; empty when it can.
        changes: What differs from the current plan, one line each.
        recommendation: This month's recommendation under the proposed plan, if
            it could be computed.
    """

    plan: Plan | None
    problems: tuple[str, ...]
    changes: tuple[str, ...]
    recommendation: Recommendation | None

    @property
    def valid(self) -> bool:
        return self.plan is not None and not self.problems


def _show(field: str, value: Any) -> str:
    if value is None:
        return "unset"
    if field == "target_weight" and isinstance(value, float):
        return f"{value:.1%}"
    return repr(value) if isinstance(value, str) else str(value)


def _diff(prefix: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return [
        f"{prefix}{key}: {_show(key, old.get(key))} → {_show(key, new.get(key))}"
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    ]


def plan_changes(old: Plan, new: Plan) -> list[str]:
    """What ``new`` changes against ``old``, one line each, assets by their label."""
    out: list[str] = []
    before = {a.isin: a for a in old.assets}
    after = {a.isin: a for a in new.assets}
    for isin, spec in after.items():
        if isin not in before:
            out.append(f"add {new.label(isin)} ({spec.name or isin}, {spec.kind}), "
                       f"target {spec.target_weight:.1%}")
    for isin, spec in before.items():
        if isin not in after:
            out.append(f"remove {old.label(isin)} (target was {spec.target_weight:.1%})")
    for isin in before.keys() & after.keys():
        out.extend(_diff(f"{new.label(isin)}: ", before[isin].model_dump(),
                         after[isin].model_dump()))
    if (old.contribution is None) != (new.contribution is None):
        out.append("contribution: " + ("removed" if new.contribution is None else
                                       f"added, {new.contribution.amount:,.2f} EUR"))
    elif old.contribution is not None and new.contribution is not None:
        out.extend(_diff("contribution ", old.contribution.model_dump(),
                         new.contribution.model_dump()))
    out.extend(_diff("policy ", old.policy.model_dump(), new.policy.model_dump()))
    return out


def check_plan(
    text: str,
    current: Plan | None,
    operations: Sequence[Operation],
    prices: Sequence[PriceQuote],
    today: dt.date,
) -> PlanCheck:
    """Validate the text of a proposed ``plan.toml`` and show its effect.

    Args:
        text: The complete proposed file.
        current: The plan in use, to list the changes (``None`` if there is none).
        operations: The operations log, which the new plan must still cover.
        prices: Stored prices, for the trial recommendation.
        today: Valuation date of the trial recommendation.
    """
    try:
        plan = parse_plan(text, "proposed plan")
    except InputError as err:
        return PlanCheck(None, err.problems, (), None)
    changes = tuple(plan_changes(current, plan)) if current is not None else ()

    def named(text: str) -> str:  # assets by label, also those the proposal drops
        text = plan.named(text)
        return current.named(text) if current is not None else text

    rec: Recommendation | None
    try:
        try:
            rec = recommend(plan, operations, prices, today)
        except EmptyPortfolioError:  # nothing held, no usual contribution: no orders to show
            recommend(plan, operations, prices, today, TRIAL_CASH)  # but a band may collapse
            rec = None
    except LedgerError as err:
        return PlanCheck(plan, (named(f"the operations log has a problem: {err.detail}"),),
                         changes, None)
    except ValueError as err:
        return PlanCheck(plan, tuple(named(line) for line in str(err).splitlines()), changes,
                         None)
    return PlanCheck(plan, (), changes, rec)
