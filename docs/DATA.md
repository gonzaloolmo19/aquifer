# Data files and contracts (Phase 2)

aquifer keeps four kinds of data apart. Each has one format, one validated model in
`aquifer.contracts`, and a JSON Schema (`aquifer schema --out DIR`).

| Data | File | Changes | Written by | Model |
|---|---|---|---|---|
| Plan | `plan.toml` | Rarely | The investor | `Plan` |
| Operations log | `ledger.csv` | On every operation | The investor (later the notifier) | `Operation` |
| Prices | `prices.csv` | Daily | The investor, or a provider (Phase 3) | `PriceQuote` |
| Recommendation | JSON | Each run | aquifer | `Recommendation` |

Holdings are **not** a file. Units, lots, cost basis and money in transit are derived from
the operations log, so they can never disagree with it.

Working examples are in [`examples/`](../examples). The ISINs there are fictitious (country
code `ZZ`).

```
aquifer recommend --plan examples/plan.toml --ledger examples/ledger.csv \
                  --prices examples/prices.csv [--cash 500] [--as-of 2026-12-18] [--json out.json]
aquifer holdings  --ledger examples/ledger.csv
aquifer schema    --out schemas/
```

Exit code 0 means success. Exit code 2 means invalid input; every problem is printed with its
file, line and field.

### Keeping your own portfolio private

Real plans, ledgers, prices and recommendations hold personal financial data. Keep them in
`private/`, which git ignores, or anywhere outside the repository; the command takes any
path:

```
mkdir -p private && cp examples/*.toml examples/*.csv private/
aquifer recommend --plan private/plan.toml --ledger private/ledger.csv \
                  --prices private/prices.csv --json private/recommendation.json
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
kind = "fund"            # "fund" or "etf"
target_weight = 0.50     # the weights of all assets sum to 1
# cost = 0.0             # commission plus half the spread
# transfer_group = "funds"
# band_multiplier = 1.0  # e.g. 2.0 for a trend-following crisis shield (SHIELD.md)
```

- A **fund** goes in the transfer group `"funds"` unless it names another. Funds of the same
  group can transfer money tax-free (art. 94.1.a LIRPF). An example of a separate group is
  pension plans, which transfer only among themselves.
- An **ETF** cannot have a transfer group, because the tax-free regime excludes it. For now
  the engine only buys ETFs; tax-aware ETF sales are KNOWN_ISSUES R19.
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

Append one row per operation and never rewrite old rows. Blank lines and lines starting with
`#` are ignored.

| kind | isin | units | amount | counterparty |
|---|---|---|---|---|
| `buy` | Asset bought | Units received | EUR paid, fees included (the acquisition cost) | — |
| `sell` | Asset sold | Units sold | EUR received, net of fees | — |
| `transfer_out` | Fund redeemed | Units redeemed | Redemption value in EUR | Destination fund |
| `transfer_in` | Fund subscribed | Units received | Optional (the cost is inherited) | Source fund |

How the log is read (`aquifer.holdings`):

- **FIFO.** Sales and transfers consume the oldest lots first.
- **A transfer keeps the tax history.** Each lot that leaves the source arrives at the
  destination with its **original acquisition date and cost** (art. 94.1.a). The units
  received are split among those lots in proportion.
- **In transit.** A `transfer_out` with no `transfer_in` yet is money in transit. It counts
  toward the destination at the redemption amount, so the engine does not ask for the same
  transfer twice. A warning reminds you after 10 days.
- **Order.** Rows are replayed by date. Rows with the same date keep their order in the file.
- **Errors.** Selling more than is held, or a `transfer_in` with no earlier matching
  `transfer_out`, is reported with its line number.
- **Not supported yet:** dividends, which do not change units; splits; and fees charged as
  units (KNOWN_ISSUES M15).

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
warning. An asset that is held and has no price at all is an error. The file can keep the
whole history.

## Recommendation (JSON)

Written by `aquifer recommend --json`. It is self-contained and is what the notifier (Phase 4)
reads.

- **Orders**, transfers first:
  - kind (`transfer` or `contribution`), source and target ISIN and name, EUR amount;
  - an estimate of the units, at the last known price.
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
at 50,000, 200,000 and 300,000. It is the input that tax-aware ETF sales (R19) will need. The
approximations are listed in the module docstring. It is not tax advice.
