# aquifer

**Where each monthly contribution should go, and when to rebalance, for a long-term
portfolio of index funds and ETFs.**

You write down what you want to hold and log what you buy. Each month aquifer tells you
which asset gets the money. When something drifts too far, it tells you the smallest move
that fixes it. It never trades: you place the orders at your broker and tell aquifer what
was executed.

It was built for an investor in Spain, where moving money between investment funds
(a *traspaso*) is tax-free and selling an ETF is taxed. The engine itself is generic.

```
$ aquifer recommend
Recommendation for 2026-12-18   Portfolio: 46,747.12 EUR   New cash: 500.00

Asset                              Value  Target  Weight  Diluted             Band  Status           Final
----------------------------------------------------------------------------------------------------------
Global equity index fund       24,890.00   50.0%   53.2%    52.7%  [ 43.7%, 56.3%]  ok               52.7%
Emerging markets index fund     5,177.12   10.0%   11.1%    11.0%  [  6.3%, 13.7%]  ok               11.0%
Euro bond index fund           10,980.00   25.0%   23.5%    23.2%  [ 19.6%, 30.4%]  ok               23.2%
Small cap ETF                   5,700.00   15.0%   12.2%    12.1%  [ 10.7%, 19.3%]  ok               13.1%

Orders:
  contribution        500.00  -> Small cap ETF  (~5.2632 units)
```

## What it does

- **Contributions first.** New money goes to whatever is below target, split optimally
  (KKT waterfilling). With regular contributions, this alone does most of the work of
  rebalancing.
- **No-trade bands.** Each asset gets a band around its target (Leland 1999). The band's
  width comes from the target weight, the cost of trading (for a fund transfer, the days
  out of the market), an optional fixed cost per rebalance, and how much you mind tracking
  error. Nothing moves while every asset is inside its band.
- **Minimal, tax-aware rebalancing.** When a band is breached and the contribution cannot
  fix it, aquifer moves the minimum between funds, back to the edge of the band rather than
  the centre. ETFs are never sold to rebalance; a large drift is reported as an alert.
- **Bookkeeping from an append-only log.** Holdings, FIFO lots, realised gains and money in
  transit are all derived from `ledger.csv`, never typed in. `aquifer tax` estimates the
  Spanish tax of a sale before you make it, and warns about the two-month loss rule.
- **Raising cash.** `aquifer withdraw 5000` says what to sell, and which transfers to make
  before or after, so that the rest is worth the most in the long run.
- **Prices without API keys.** Prices come from public pages (Financial Times, justETF).
  A new price is stored only after sanity checks, and large jumps wait for confirmation.
- **Three ways in:**
  - a command line;
  - a Telegram bot with monthly and weekly reminders, and a guided "I've executed these"
    flow;
  - an MCP server, so AI agents can use it. Writing takes two steps: a preview, then
    your confirmation.

## Why trust the numbers

The design was measured before it was built:
- [`docs/RESEARCH.md`](docs/RESEARCH.md): contribution and band policies, simulated against
  the literature;
- [`docs/TAX.md`](docs/TAX.md): when selling a taxed ETF pays off;
- [`docs/WITHDRAW.md`](docs/WITHDRAW.md): what to sell when you need cash;
- [`docs/SHIELD.md`](docs/SHIELD.md): a trend-following "crisis shield".

The main finding is that sending each contribution to what is below target captures most
of the value, and the remaining optimisations are worth fractions of a basis point. So the
engine stays simple, and every formula cites its source.

Known limitations and open questions are listed in
[`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md). More than 2,000 tests cover the engine's
invariants, checked on reproducible random portfolios, as well as the file formats, the
bot and the MCP server. The code passes `mypy --strict`.

## Quick start

Requires Python 3.11 or newer.

```
pip install "aquifer[mcp] @ git+https://github.com/gonzaloolmo19/aquifer"

aquifer init                    # creates ~/.aquifer with a commented plan template
$EDITOR ~/.aquifer/plan.toml    # your assets, target weights and monthly contribution
aquifer buy world 80 16000 --date 2024-03-04   # one line per lot you already hold
aquifer fetch                   # latest prices
aquifer status
aquifer recommend               # where this month's money goes
```

To try it without your own data, use the example files:

```
aquifer status --plan examples/plan.toml --ledger examples/ledger.csv --prices examples/prices.csv
```

## Documentation

| | |
|---|---|
| [`docs/CLI.md`](docs/CLI.md) | Every command, the data folder, the monthly routine |
| [`docs/DATA.md`](docs/DATA.md) | The plan, the operations log and the prices: formats and validation |
| [`docs/BOT.md`](docs/BOT.md) | The Telegram bot and scheduled reminders |
| [`docs/MCP.md`](docs/MCP.md) | Using aquifer from an AI agent; one-message install for Hermes Agent |
| [`docs/VISION.md`](docs/VISION.md) | Goals, phases and design decisions |
| [`docs/RESEARCH.md`](docs/RESEARCH.md), [`TAX.md`](docs/TAX.md), [`SHIELD.md`](docs/SHIELD.md) | The studies behind the design |
| [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) | Every known problem, approximation and open question |

## Project layout

```
src/aquifer/
├── engine/       pure maths, no I/O: bands, waterfilling, joint rebalancing
├── contracts/    pydantic models of every file format
├── sources/      price fetching, kept apart from the calculation
├── bot/          Telegram bot (stdlib only)
├── advice.py     engine + data → recommendation
├── bookkeeping.py, holdings.py   lots, gains, taxes
├── withdraw.py   what to sell to raise cash
├── cli.py, service.py, mcp_server.py
research/         reproducible studies behind docs/RESEARCH.md, TAX.md, SHIELD.md, WITHDRAW.md
tests/
```

## Development

```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[mcp,dev]"
pytest
mypy --strict src
```

## Disclaimer

aquifer is a personal tool shared as is. It is not financial or tax advice. The tax rules
are Spain's as understood by the author, and simplified (see `docs/TAX.md` and the known
issues). Check every order before you place it.

## License

[Apache 2.0](LICENSE).
