# Data files and contracts (Phases 2 and 3)

aquifer keeps five kinds of data apart. Each has one format, one validated model in
`aquifer.contracts`, and a JSON Schema (`aquifer schema --out DIR`).

| Data | File | Changes | Written by | Model |
|---|---|---|---|---|
| Plan | `plan.toml` | Rarely | The investor | `Plan` |
| Operations log | `ledger.csv` | On every operation | `aquifer buy`/`sell`/`transfer`, or the investor | `Operation` |
| Prices | `prices.csv` | Each run of `aquifer fetch` | `aquifer fetch` (Phase 3), or the investor | `PriceQuote` |
| Recommendation | JSON | Each run | aquifer | `Recommendation` |
| Reminder and bot settings | `config.toml` | Rarely | The investor | `Config` ([`BOT.md`](BOT.md)) |

The bot also keeps `bot_state.json` (the last update read and the last run of each job), and
the MCP server keeps `pending_writes.json` (previews waiting for confirmation, 24 hours).
`plan.sha256` holds the fingerprint of the plan last applied, so that a plan changed without
`aquifer plan apply` is reported ([`MCP.md`](MCP.md#changing-the-plan)).
They are memory, not data: deleting them is harmless. `plan.proposed.toml` is a plan
proposed by an agent and checked, waiting for `aquifer plan apply` ([`MCP.md`](MCP.md)).

Holdings are **not** a file. Units, lots, cost basis and money in transit are derived from
the operations log, so they can never disagree with it.

Working examples are in [`examples/`](../examples). The ISINs there are fictitious (country
code `ZZ`). How to use the command line day to day, from `aquifer init` to recording
operations: [`CLI.md`](CLI.md).

### Keeping your own portfolio private

Real plans, ledgers, prices and recommendations hold personal financial data. By default they
live in `~/.aquifer`, outside the repository. To keep them inside it, use `private/`, which
git ignores:

```
aquifer init --home private
export AQUIFER_HOME=$PWD/private     # or pass --home private to every command
```

Only fictitious data belongs in `examples/` and in the tests.

## Common rules

- Amounts are in **EUR**; other currencies are rejected for now (KNOWN_ISSUES M14).
- Decimals use a dot (`12.5`). Dates use ISO format (`2026-12-18`).
- ISINs are checked for format and check digit, and stored in upper case.
- Unknown fields or columns are errors, not ignored, so typos surface.
- NaN and infinity are rejected.
- Every file format has a version. A plan must say `schema_version = 1`. The version will be
  bumped on any incompatible change.

## Plan (`plan.toml`)

```toml
schema_version = 1
currency = "EUR"

[policy]
transfer_cost = 0.0008   # EUR lost per EUR moved between funds (days out of the market)
fixed_cost = 2.0         # EUR per rebalancing event
allow_sales = true       # allow fund transfers when the contribution is not enough
# tracking_aversion = 1.5, buffer_ratio = (unset), max_price_age_days = 7
# group_targets = "scaled"   # or "absolute" (KNOWN_ISSUES R24)

[contribution]           # optional
amount = 500.0           # default new cash for `recommend`
day_of_month = 1         # for reminders

[[assets]]
isin = "ZZ0000000016"
name = "Global equity index fund"
alias = "world"          # optional short name for the command line
kind = "fund"            # "fund" or "etf"
target_weight = 0.50     # the weights of all assets sum to 1
# cost = 0.0             # commission plus half the spread
# transfer_group = "funds"
# band_multiplier = 1.0  # e.g. 2.0 for a trend-following crisis shield (SHIELD.md)
# price_source = "ft"    # "ft", "justetf" or "yahoo"; unset = the defaults (see below)
# price_symbol = "..."   # the asset's code on that site, when the ISIN is not enough
```

- A **fund** goes in the transfer group `"funds"` unless it names another. Funds of the same
  group can transfer money tax-free (art. 94.1.a LIRPF). An example of a separate group is
  pension plans, which transfer only among themselves.
- An **ETF** cannot have a transfer group, because the tax-free regime excludes it. The
  engine only buys ETFs. A large drift that only a sale would fix is reported as a drift
  alert ([`TAX.md`](TAX.md)).
- `band_multiplier` widens or narrows an asset's band. It is a policy choice, not a cost.
  For a trend-following shield, 1.5–2 halves the transfers at no measurable cost
  ([`SHIELD.md`](SHIELD.md)).
- An asset with a target weight between 0 and 1 needs a nonzero **effective** cost. That is
  its own cost, plus the other side of the trade in its group, plus `transfer_cost`. If there
  is no `fixed_cost` either, the run is refused with `CollapsedBandError`. How to estimate
  each cost: [`RESEARCH.md`](RESEARCH.md#setting-the-costs).

## Operations log (`ledger.csv`)

```
date,kind,isin,units,amount,counterparty,note
2024-03-04,buy,ZZ0000000016,80,16000.00,,opening position
2025-06-10,transfer_out,ZZ0000000032,10,1180.00,ZZ0000000024,rebalance
2025-06-13,transfer_in,ZZ0000000024,95.2,,ZZ0000000032,
```

Append one row per operation, on one line, and never rewrite old rows. `aquifer buy`, `sell`,
`transfer` and `split` do it for you, after a preview and checks ([`CLI.md`](CLI.md)). Blank lines and lines starting with
`#` are ignored.

| kind | isin | units | amount | counterparty |
|---|---|---|---|---|
| `buy` | Asset bought | Units received | EUR paid, fees included (the acquisition cost) | — |
| `sell` | Asset sold | Units sold | EUR received, net of fees | — |
| `transfer_out` | Fund redeemed | Units redeemed | Redemption value in EUR | Destination fund |
| `transfer_in` | Fund subscribed | Units received | Optional (the cost is inherited) | Source fund |
| `split` | Asset split | New units for each old one: `10` for 10-for-1, `0.1` for 1-for-10 | — | — |

How the log is read (`aquifer.holdings`):

- **FIFO.** Sales and transfers consume the oldest lots first.
- **A transfer keeps the tax history.** Each lot that leaves the source arrives at the
  destination with its **original acquisition date and cost** (art. 94.1.a). The units
  received are split among those lots in proportion.
- **In transit.** A `transfer_out` with no `transfer_in` yet is money in transit. It counts
  toward the destination at the redemption amount, so the engine does not ask for the same
  transfer twice. Its acquisition cost counts there too, so the unrealised gain does not
  dip while the money travels. A warning reminds you after 10 days.
- **Arrival.** The preview of a `transfer_in` compares the units received with what the
  money in transit buys at the destination's last price. More than 10 % off raises a
  warning, since a wrong figure would silently change the portfolio's value.
- **Splits.** Every open lot gets its units multiplied; cost and acquisition dates stay, and
  nothing is realised. Date it on the first day at the new price: a price stored from before
  that day is converted, so the portfolio's value does not jump. The next `fetch` will hold
  the new price back for moving too much: accept it.
- **Order.** Rows are replayed by date. Rows with the same date keep their order in the file.
- **Errors.** Selling more than is held, a `transfer_in` with no earlier matching
  `transfer_out`, or a split of nothing, is reported with its line number.
- **Not supported:** dividends, which do not change units, and fees charged as units
  (KNOWN_ISSUES M15).

To start, enter each current position as one `buy` per purchase lot, with its original date
and cost. The broker's or manager's tax information lists them. For a fund that will only be
transferred and never redeemed, one approximate lot is enough. For an ETF, which can be sold,
the real lots matter.

## Prices (`prices.csv`)

```
date,isin,price,currency,source
2026-12-16,ZZ0000000016,262.00,EUR,manual
```

`currency` (default `EUR`) and `source` (default `manual`) are optional. The latest price on or
before the valuation date is used. A price older than `policy.max_price_age_days` raises a
warning. An asset that is held and has no price at all is an error. The file may hold several
dates per asset. `aquifer fetch` keeps only the latest one of each plan asset.

### Fetching prices (`aquifer fetch`)

For each asset of the plan, `aquifer fetch` downloads the latest price.

**Sources tried:**
- **fund:** the Financial Times, symbol `ISIN:EUR`, using the NAV of the last published date;
- **ETF:** justETF by ISIN, in EUR. If that fails, the Financial Times: it finds the ISIN's
  EUR listing, Xetra first. ETF prices are the latest trade, possibly from today's session.
- `price_source` / `price_symbol` in the plan override this, e.g.:
  - `price_source = "yahoo"`, `price_symbol = "EUNL.DE"`;
  - `price_source = "ft"`, `price_symbol = "EUNL:AEX:EUR"`.

**The new price replaces the stored one only if it passes these checks:**

| Case | Result |
|---|---|
| Dated after today | refused (`failed`) |
| Older than the stored price | the stored price stays (`kept`) |
| Moves more than 15 % since the stored price (`--max-jump`) | the stored price stays (`kept`); check it, then rerun with `--accept-jumps` |
| No source answers | the stored price stays (`failed`); every source's error is shown |

**When a fund has no EUR price on the FT, the error explains the cause.** It may be that only
another share class exists (e.g. `ISIN:USD`), that the ISIN is an ETF (`kind = "etf"`), or
that the FT does not know the ISIN. The `source` column records where each price came from:
- `ft:IE00B03HCZ61:EUR` or `ft:EUNL:GER:EUR`;
- `justetf:XETRA`;
- `justetf:NAV`, when justETF falls back to the net asset value.

**Checked live on 2026-12-18:** 15 funds and 16 ETFs, plus the cases that must fail. The list is in [`PRICE_SOURCES.md`](PRICE_SOURCES.md); rerun it with `examples/live_check.toml`.

**Writing the file:**
- The file is rewritten only if something changed.
- It is written to a temporary file first and then swapped in. The previous version is kept as
  `prices.csv.bak`.
- Rows of assets that are not in the plan are kept as they were.
- `--dry-run` shows the result and writes nothing.

None of these sites offers an official API. If one changes its pages, its assets fail loudly
while the rest still update (KNOWN_ISSUES N10). The tool waits a second between assets.

## Recommendation (JSON)

Written by `aquifer recommend --json`. It is self-contained and is what the notifier (Phase 4)
reads.

- **Orders**, transfers first:
  - kind (`transfer` or `contribution`), source and target ISIN and name, EUR amount;
  - an estimate of the units, at the last known price;
  - amounts are whole cents, and the contributions add up to the new cash.
- **Every asset:** units, price and its date, value, money in transit, cost basis and
  unrealised gain, target, current and diluted weight, band, status, buy and sell, and final
  weight.
- **Summary:** `has_transfers`, the assets left outside their band (`unresolved`), the gain
  realised so far this year, the warnings, and a SHA-256 digest of the input files.
- **Drift alerts** (`drift_alerts`): components (a fund group, or one ETF) so far above
  target that only a taxable sale would fix them. They are never acted on: see
  [`TAX.md`](TAX.md). Each alert has:
  - the weight after the orders, the target, and the edge it crossed (the tax-aware Leland
    band, and at least the engine's band);
  - the sale back to Leland's inner buffer, cheapest asset first, with the gain of each part
    from the real FIFO lots;
  - the estimated tax on this year's savings base;
  - a note. For a loss, the note recalls the two-month rule of art. 33.5 LIRPF.

## Tax estimates (`aquifer.tax`)

`estimate_sale(lots, amount, price, prior_base)` gives the FIFO gain and the extra savings tax
of selling an amount. It uses the 2026 scale: 19 % up to 6,000 EUR, then 21, 23, 27 and 30 %
at 50,000, 200,000 and 300,000. The drift alerts use it (R19, [`TAX.md`](TAX.md)). The
approximations are listed in the module docstring. It is not tax advice.
