"""The core's messages: English texts that remember how they were made.

A :class:`Notice` is an ordinary string, so the CLI, the JSON files and the agents read it as
English. It also carries its code and its fields, so the bot can say the same thing in another
language (:func:`aquifer.bot.i18n.say`). Every text is in :data:`NOTICES`; a test checks that
each one has its translation, with the same fields.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Final

from pydantic import WrapValidator

__all__ = ["NOTICES", "Notice", "NoticeText", "notice"]

NOTICES: Final[dict[str, str]] = {
    # valuation: warnings
    "in_transit": "{amount:,.2f} EUR in transit from {source} to {target} since {date}; "
                  "counted in {target}",
    "transfer_pending": "the transfer from {source} to {target} of {date} is still pending after "
                        "{days} days: record its transfer_in if it has settled",
    "price_old": "price of {isin} is from {date}, {days} days before {as_of}",
    # valuation: errors
    "nothing_held": "nothing is held yet: record the positions with a buy, or ask for a "
                    "recommendation with an amount to see the first orders",
    "held_not_in_plan": "{isin} is held ({units:g} units) but is not in the plan",
    "target_not_in_plan": "transfer from {source} to {target}: {target} is not in the plan",
    "held_without_price": "{isin} is held but has no price on or before {date}",
    "etf_transfer": "{date} {kind} between {isin} and {other}: an ETF cannot be transferred "
                    "tax-free (art. 94.1.a LIRPF); record a sell and a buy",
    "group_transfer": "{date} {kind} between {isin} and {other}: the plan puts them in different "
                      "transfer groups ({group!r}, {other_group!r})",
    # recommendation
    "not_settled": "the transfer of {amount:,.2f} EUR out of {source} cannot be placed in full "
                   "yet: only {settled:,.2f} EUR are there, the rest is still in transit",
    "loss_deferred": "{isin} was sold at a loss on {date}: buying it within {months} months "
                     "defers that loss (art. 33.5 LIRPF)",
    # recording: warnings
    "price_gap": "{price:,.4f} EUR per unit is {gap:+.1%} from the last known price {last:,.4f} "
                 "({date}): check the units and the amount",
    "units_gap": "{units:,.4f} units received for {amount:,.2f} EUR in transit: at the last known "
                 "price {last:,.4f} ({date}) that is about {expected:,.4f} units ({gap:+.1%}); "
                 "check the units",
    "repeated": "an identical operation is already in the log: is this a repeat?",
    "back_dated": "dated before the last operation ({date}); the log is replayed in date order",
    "until_transfer_in": "the money counts as in transit until the transfer in is recorded "
                         "(aquifer transfer in)",
    "split_price": "the last known price, {last:,.4f} of {date}, is from before the split: it "
                   "counts as {price:,.4f} per unit until a newer one is stored",
    "loss_rule": "a loss only counts if no units of the same asset are bought within two months "
                 "before or after the sale (one year for unlisted funds; art. 33.5 LIRPF)",
    "loss_refill": "{isin} is sold at a loss: the transfer that refills it, or a contribution, "
                   "may postpone that loss, and the tax would then be higher",
    # recording: errors
    "unknown_asset": "no asset {ref!r} in the plan; use one of: {names}",
    "not_in_plan": "{isin} is not in the plan",
    "future_date": "the date {date} is in the future",
    "log_problem": "the log already has a problem: {detail}",
    "more_than_held": "{kind} of {units:g} units of {isin}, but only {held:g} are held",
    "no_transfer_out": "transfer_in to {target} from {source} has no earlier transfer_out between "
                       "those funds",
    "split_not_held": "split of {isin} on {date}, but no units were held then",
    "none_in_transit": "no transfer to {target} is in transit",
    "several_in_transit": "transfers to {target} come from {names}: say which",
    # simulated sales
    "no_known_price": "{isin} has no known price; run a price update first",
    "none_held": "no units of {isin} are held",
    "sell_not_positive": "the amount to sell must be positive",
    "bad_years": "the years must be a number, 0 or more",
    "cannot_raise": "{amount:,.2f} EUR after tax cannot be raised: selling everything that can "
                    "be sold leaves {most:,.2f}",
    "sell_too_many": "selling {units:,.6g} units, but only {held:,.6g} are held",
    "transfer_defers": "moving to another fund with a transfer (traspaso) defers this tax",
    # the plan
    "no_assets": "{file} has no assets yet: add your funds and ETFs to it, as in "
                 "examples/plan.toml",
    "no_trading_cost": "trading {assets} costs nothing in the plan, so any deviation, however "
                       "small, would ask for a trade. Add a small fixed cost to plan.toml: "
                       "fixed_cost = 2.0 under [policy]",
    "sale_price_old": "the price is from {date}, {days} days ago",
}


class Notice(str):
    """An English text with the ``code`` and ``fields`` it was made from."""

    code: str
    fields: dict[str, object]


def notice(code: str, **fields: object) -> Notice:
    """The message ``code`` of :data:`NOTICES`, with its fields filled in."""
    out = Notice(NOTICES[code].format(**fields))
    out.code = code
    out.fields = fields
    return out


def _keep(value: Any, handler: Callable[[Any], str]) -> str:
    return value if isinstance(value, Notice) else handler(value)


#: A ``str`` field of a contract that keeps a :class:`Notice` as it is (pydantic would turn it
#: into a plain string). In JSON it is the English text.
NoticeText = Annotated[str, WrapValidator(_keep)]
