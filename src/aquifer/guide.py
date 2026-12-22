"""Short explanations of aquifer for an agent, by topic (the MCP ``guide`` tool).

The full documentation lives in ``docs/``, which is not installed with the
package and is too long to hand to a model. These texts give an agent what it
needs to answer questions and to help the investor change their files:
concise, in English, and kept next to the code they describe.
"""

from __future__ import annotations

from typing import Final

__all__ = ["TOPICS", "guide"]

_OVERVIEW = """\
aquifer keeps a long-term portfolio of index funds and ETFs near its target weights, for an
investor taxed in Spain. It never trades: it advises, and the investor reports what the
broker executed.

How it decides:
- Each asset has a target weight and a band around it (a no-trade zone). Its width comes
  from the trading costs (Leland's rule): cheap assets get narrow bands.
- New cash (the monthly contribution) goes first to the assets furthest below target. That
  is free rebalancing.
- If a band is still breached, money moves between funds through a transfer (traspaso),
  which is tax-free in Spain. Only the minimum needed to return inside the band is moved.
- ETFs are never sold to rebalance: the sale is taxed, and waiting for new cash costs less.
  A large drift is reported as an alert for the investor to judge.

Files, in the data folder (AQUIFER_HOME, default ~/.aquifer):
- plan.toml: what to hold. Changed by the investor, or by `aquifer plan apply` (topic "plan").
- ledger.csv: every operation, appended (topic "operations").
- prices.csv: the latest price of each asset (topic "prices").
- config.toml: settings of the Telegram bot and of `aquifer notify` (topic "reminders").
The same data is reachable through the CLI (`aquifer ...`), the Telegram bot and these tools.
"""

_PLAN = """\
plan.toml describes what the investor wants to hold. Agents never edit it. To change it:
draft the complete new file, call check_plan with it, and show the investor what changes.
The investor applies it, or asks you to: check_plan gives the `aquifer plan apply` command.
A plan edited any other way is reported by status and check until the investor accepts it.

Example:

    schema_version = 1            # required
    currency = "EUR"              # only EUR is supported

    [policy]
    transfer_cost = 0.0008        # EUR lost per EUR moved between funds (days out of market)
    fixed_cost = 2.0              # EUR per rebalancing event; 1-5 is a sensible range
    allow_sales = true            # allow tax-free fund transfers
    # tracking_aversion = 1.5     # higher = narrower bands
    # max_price_age_days = 7      # older prices trigger a warning
    # group_targets = "scaled"    # or "absolute"

    [contribution]                # optional
    amount = 500.0                # usual monthly contribution in EUR
    day_of_month = 1              # 1-28, for reminders

    [[assets]]                    # one block per asset
    isin = "IE00B03HCZ61"         # 12 characters, valid check digit
    name = "Global equity index fund"
    alias = "world"               # optional: lowercase letters, digits, - or _, up to 24
    kind = "fund"                 # "fund" (tax-free transfers) or "etf"
    target_weight = 0.70          # all target weights must sum to exactly 1
    # cost = 0.0                  # commission + half the bid-ask spread, per EUR traded
    # transfer_group = "funds"    # funds share the group "funds" by default
    # band_multiplier = 1.0       # e.g. 1.5-2 for a trend-following shield
    # price_source = "ft"         # "ft", "justetf" (ETFs only) or "yahoo" (needs price_symbol)
    # price_symbol = "..."        # the asset's code on that site

    [[assets]]
    isin = "IE00B4L5Y983"
    name = "World equity ETF"
    alias = "etf"
    kind = "etf"                  # an ETF has no transfer_group
    target_weight = 0.30
    cost = 0.0005

Rules that check_plan enforces:
- Target weights sum to 1. ISINs and aliases are unique; an alias cannot look like an ISIN.
- An ETF cannot have a transfer_group (the tax-free regime excludes ETFs).
- Funds can transfer money only within their group; pension plans would be a separate group.
- An asset with a target between 0 and 1 needs some cost: its own cost, the other side of
  the trade, transfer_cost, or a fixed_cost. With none, the band collapses and the run fails.
- Every asset that is held (in the ledger) must stay in the plan. To leave one, set its
  target_weight to 0: new cash stops going there and, for a fund, transfers drain it.

Typical changes:
- New asset: add an [[assets]] block and lower other targets so the total stays 1.
- Change targets: edit target_weight values; the total must stay 1.
- New monthly amount: edit [contribution] amount.
"""

_OPERATIONS = """\
ledger.csv holds every operation; positions, lots and cost basis are derived from it.
Record operations with preview_operations, then confirm(token) after the investor agrees.

Kinds:
- buy: units received, amount = EUR paid including fees (the acquisition cost).
- sell: units sold, amount = EUR received net of fees. Taxed: see topic "taxes".
- transfer_out: a fund redeemed toward another fund (traspaso). asset = source fund,
  counterparty = destination fund, amount = redemption value. The money is then in transit.
- transfer_in: the destination fund received the units, usually 2-5 business days later.
  asset = destination fund, units = units received; the source is found automatically if
  only one transfer to that fund is in transit. No amount needed: the tax history is kept.
- split: units = new units for each old one (10 for 10-for-1, 0.1 for a 1-for-10 reverse
  split), no amount. date = first day at the new price. Cost and dates do not change, and it
  is not taxed. A sign of one: a price held back for moving to about 1/2, 1/5 or 1/10.

Rules:
- Units and amounts must be what the broker reports, not the estimates of a recommendation.
- The date defaults to today; use the execution date if different. Future dates are refused.
- A transfer is only possible between funds of the same transfer group; never for an ETF.
- Selling more than is held, or a transfer_in without its transfer_out, is refused.
- Warnings (not errors): a price per unit more than 5 % away from the last known price
  (usually a typo), a date before the last operation, an identical row already recorded.
- To fix a mistake: preview_undo removes the last recorded operation; then record it again.
- To start a portfolio, enter each existing purchase lot as a buy with its original date
  and cost (from the broker's tax report). Real lots matter for ETFs, which can be sold.
"""

_TAXES = """\
Spanish income tax on savings, as aquifer models it (an estimate, not tax advice):
- A sale realises gain = proceeds - acquisition cost of the units sold. Units leave oldest
  first (FIFO), by law, for both funds and ETFs.
- The year's net gains are taxed on a progressive scale: 19 % up to 6,000 EUR, 21 % to
  50,000, 23 % to 200,000, 27 % to 300,000, 30 % above. estimate_sale counts what was
  already realised this year, so the same sale can cost more in December.
- Losses offset gains of the same year. A loss does not count if units of the same asset are
  bought within two months before or after the sale (one year for unlisted funds). A
  recommendation or a buy inside that window after a sale at a loss carries a warning; the
  tax figures do not include the rule.
- Fund-to-fund transfers (traspasos) are not taxed: the units keep their original cost and
  date. That is why aquifer rebalances funds with transfers and never sells ETFs to
  rebalance.
- No tax is due on unrealised gains, and gains are not taxed at death (heirs take the value).
Use estimate_sale for "how much tax if I sell X?". It records nothing.

Raising cash: use plan_withdrawal (`aquifer withdraw EUR`, /withdraw in the bot) for "I need
X EUR, what do I sell?". It sells what realises the least gain, unless that would leave ETFs
too far from their targets, and brings the funds back with tax-free transfers.
- Order matters: a transfer listed after the sale must not be made before it. The units that
  arrive keep their old date, so they would be sold first, with their gain.
- A fund sale withholds 19 % of its gain; the rest of the tax is paid with the tax return.
- Money not invested yet pays no tax: use this month's contribution first.
- Once done, record each sale and transfer as usual.
"""

_PRICES = """\
prices.csv keeps the latest price of each asset. fetch_prices (or `aquifer fetch`) updates
it from public websites: the Financial Times for funds (by ISIN, EUR share class), justETF
for ETFs with the FT as a fallback, Yahoo only when the plan names a ticker. None is an
official API, so a source can fail; the stored price then stays.

A new price replaces the stored one only if:
- it is not dated in the future, and not older than the stored one;
- it moves less than 15 % from the stored price. A larger move is held back (wrong listing,
  split, bad tick are likelier than a real move). Show it to the investor; if they confirm
  it is right, confirm(accept_token) stores it. After a split, record the split too (topic
  "operations"), or the portfolio's value will be wrong.
Fund prices (NAV) usually lag one business day; ETF prices may be intraday. A price older
than max_price_age_days (7 by default) produces a warning in status and recommend.
If an asset keeps failing, the plan can name another source (price_source, price_symbol).
"""

_REMINDERS = """\
Reminders are sent by a scheduler, never by the agent on its own.

`aquifer notify recommend|check` runs one task and sends its message to Telegram, or prints
it with --stdout:
- recommend: refresh prices, then the orders for the plan's usual contribution.
- check: refresh prices; prints nothing unless something needs attention (a transfer due, a
  large drift, a price that failed, was held back or stopped changing, a transfer in
  transit over 10 days). It also stays silent while nothing is held yet.
- Options: --stdout, --no-fetch (stored prices), --always (check: also when all is fine),
  --lang en|es. Exit code 2 on an error.

Schedulers:
- Hermes cron, with script-only jobs: scripts in ~/.hermes/scripts/ that run
  `aquifer notify recommend --stdout` (monthly) and `aquifer notify check --stdout` (weekly).
  To change when a reminder arrives, change the schedule of that cron job.
- cron or systemd timers on the machine.
- `aquifer bot`: the Telegram bot's own schedule, in config.toml. Do not use it together with
  another scheduler, or reminders arrive twice.

config.toml (data folder), used by the bot and by notify (all keys optional):

    timezone = "Europe/Madrid"
    [telegram]
    chat_ids = [123456789]        # chats that may use the bot
    language = "es"               # "en" or "es"
    # token: in the environment variable AQUIFER_TELEGRAM_TOKEN, never in the file
    [[jobs]]                      # the bot's schedule; without [[jobs]] blocks the defaults
    task = "recommend"            # run: recommend monthly on the plan's day_of_month at 09:00
    every = "month"               # and check weekly on Monday at 09:00. "day", "week", "month"
    on = 5                        # day 1-28 (month) or "mon".."sun" (week)
    at = "09:00"
"""

#: Topic name → (one-line description, text).
TOPICS: Final[dict[str, tuple[str, str]]] = {
    "overview": ("what aquifer does and how it decides", _OVERVIEW),
    "plan": ("plan.toml: fields, rules, and how to propose a change", _PLAN),
    "operations": ("recording buys, sales and fund transfers", _OPERATIONS),
    "taxes": ("Spanish tax on sales, FIFO, losses, why funds use transfers", _TAXES),
    "prices": ("price sources, checks, held-back prices", _PRICES),
    "reminders": ("notify, schedulers, Hermes cron, config.toml", _REMINDERS),
}


def guide(topic: str | None = None) -> str:
    """The text of ``topic``, or the list of topics.

    Raises:
        KeyError: Unknown topic (the message lists the valid ones).
    """
    if topic is None or not topic.strip():
        rows = ["Topics (call guide with one):"]
        rows.extend(f"- {name}: {about}" for name, (about, _) in TOPICS.items())
        return "\n".join(rows)
    key = topic.strip().lower()
    if key not in TOPICS:
        raise KeyError(f"unknown topic {topic!r}; topics: {', '.join(TOPICS)}")
    return TOPICS[key][1]
