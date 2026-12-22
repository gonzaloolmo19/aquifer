# Using aquifer from the command line

Everything works on one **data folder** holding three files:
- `plan.toml`: what you want to hold;
- `ledger.csv`: every operation, appended as it happens;
- `prices.csv`: the latest prices.

`config.toml`, also there, holds the settings of the reminders and the Telegram bot
([`BOT.md`](BOT.md)).

The formats are in [`DATA.md`](DATA.md).

The folder is, in order of precedence:
1. `--home DIR`;
2. the `AQUIFER_HOME` environment variable;
3. `~/.aquifer`.

`--plan`, `--ledger` and `--prices` still override single files. The plan can also come
from the `AQUIFER_PLAN` environment variable, which `--plan` overrides. This lets the plan
live in its own folder, for example one mounted read-only for an agent
([`MCP.md`](MCP.md)).

In a terminal, the reports are coloured. Text sent to a file or another program has no colour
codes, and setting the `NO_COLOR` environment variable turns colour off everywhere.

## First steps

```
aquifer init                      # creates the folder with a commented plan template
$EDITOR ~/.aquifer/plan.toml      # your assets, targets and contribution
aquifer buy world 80 16000 --date 2024-03-04   # one buy per purchase lot you already hold
aquifer fetch                     # latest prices
aquifer status
```

Give each asset an `alias` in the plan (e.g. `world`, `scv`, `trend`). Every command then
accepts the alias, or the ISIN.

## Every month

```
aquifer fetch                 # refresh prices (safe: see DATA.md)
aquifer recommend             # where the plan's usual contribution goes
aquifer recommend 750         # ... or another amount; 0 for transfers only
aquifer buy scv 12.5 1040     # record what you executed: units, then EUR paid with fees
```

## Commands

| Command | What it does |
|---|---|
| `init` | Create the data folder; never overwrites |
| `status` | Value, gains, weights against bands, money in transit, whether anything is due, warnings |
| `recommend [AMOUNT]` | Orders for a contribution and any transfer, with drift alerts (`--json FILE` saves it) |
| `fetch` | Download the latest price of every plan asset (`--dry-run`, `--accept-jumps`) |
| `buy ASSET UNITS EUR` | Record a purchase; EUR paid, fees included |
| `sell ASSET UNITS EUR` | Record a sale; EUR received, net of fees. Shows the gain and estimated tax |
| `transfer out FROM TO UNITS EUR` | A fund was redeemed toward another; the money is in transit |
| `transfer in TO UNITS` | The destination fund received the units. The source is found by itself; `--from` is needed only if several transfers are in transit |
| `split ASSET RATIO` | A split: new units for each old one, `10` for 10-for-1 or `0.1` for a 1-for-10 reverse split. The cost and the acquisition dates do not change |
| `undo` | Remove the last recorded operation (the last row of the file) |
| `history [-n N]` | The last N operations |
| `tax ASSET UNITS` / `tax ASSET --eur EUR` | Gain and estimated tax of a sale, without recording it (FIFO, counting what you already realised this year) |
| `withdraw EUR` | What to sell to have that cash free of tax: the sales and transfers in order, the tax, and simpler rules for comparison ([`WITHDRAW.md`](WITHDRAW.md)). `--years N` the rest stays invested (15), `--lang es`. Records nothing |
| `plan check FILE` | Validate a proposed plan against your data: problems, changes, this month's orders under it |
| `plan apply FILE` | The same, then replace `plan.toml` with it after asking (old copy in `plan.toml.bak`) |
| `plan accept` | Take a hand-edited `plan.toml` as approved; until then `status` and the reminders say it changed without `plan apply` |
| `holdings` | Lots with acquisition date and cost |
| `schema --out DIR` | JSON Schemas of the file formats |
| `notify recommend\|check` | Run a scheduled task once and send its message to Telegram, or print it with `--stdout` ([`BOT.md`](BOT.md)) |
| `bot` | The Telegram bot, with its own schedule; `bot setup` finds your chat id ([`BOT.md`](BOT.md)) |
| `mcp` | The MCP server for agents, over stdio; `--read-only` to forbid writing, `--ask` to be asked directly before every write ([`MCP.md`](MCP.md)) |
| `deploy DIR` | Copy aquifer and the data to an agent's folder, such as one on a NAS share. The data is copied only where the folder has none or an untouched template ([`MCP.md`](MCP.md)) |
| `setup-hermes` | Inside the container, run by the deployed `install.sh`: connect aquifer to Hermes |

Recording commands accept `--date YYYY-MM-DD` (default today) and `--note TEXT`.

## Preview and confirmation

`buy`, `sell`, `transfer`, `split` and `undo` show what will change and ask before writing:

```
$ aquifer buy scv 12.5 10400
Buy 12.5 units of SPDR USA Small Cap Value (scv) for 10,400.00 EUR, on 2026-12-19
  Price per unit: 832.0000 EUR (last known 83.0600 on 2026-12-18)
  scv: 90 -> 102.5 units; cost basis 6,300.00 -> 16,700.00 EUR
  ! 832.0000 EUR per unit is +901.7% from the last known price 83.0600 (2026-12-18): check the units and the amount
Record this operation? [y/N]
```

**What is checked before anything is written:**
- the asset exists in the plan;
- the date is not in the future;
- an ETF is never transferred;
- a transfer stays inside its fund group;
- the whole log still replays: no selling more than is held, no `transfer in` without its
  `transfer out`.

**Warnings:**
- a price per unit more than 5 % from the last known price, which is usually a typo;
- a date older than the last operation;
- an identical row already in the log;
- for a loss, the two-month rule; for a purchase, a recent sale of the same asset at a loss.

**Safety of the file:**
- Writes are atomic, take a lock, and leave the previous file as `ledger.csv.bak`.
- If the log changed between the preview and your answer, nothing is written.
- `-y` / `--yes` skips the question, for scripts.
- Numbers use a dot for decimals and no thousands separator: `1040.50`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Nothing done: cancelled, nothing to undo, or `fetch` needs a look |
| 2 | Invalid input; every problem is printed |
