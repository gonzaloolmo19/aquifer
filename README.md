# aquifer

[![CI](https://github.com/gonzaloolmo19/aquifer/actions/workflows/ci.yml/badge.svg)](https://github.com/gonzaloolmo19/aquifer/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

**Where each monthly contribution should go, when to rebalance, and what to sell if you need
cash, for a long-term portfolio of index funds and ETFs.**

![Terminal: `aquifer recommend 500` sends the money to the small cap ETF, the asset furthest below its target; `aquifer withdraw 5000` raises 5,000 EUR paying 7.86 EUR of tax, against 191.00 or 164.20 EUR with simpler rules](docs/media/demo.gif)

You write down what you want to hold and log what you buy. Each month aquifer tells you
which asset gets the money. When something drifts too far, it tells you the smallest move
that fixes it. It never trades: you place the orders at your broker and tell aquifer what
was executed.

It was built for an investor in Spain, where moving money between investment funds
(a *traspaso*) is tax-free and selling an ETF is taxed. The engine itself is generic.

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

## From the phone

The Telegram bot sends the monthly reminder, records what you bought and answers questions.
This is the real bot, running on the fictitious data in [`examples/`](examples):

<img src="docs/media/telegram.gif" width="420" alt="Telegram: /recommend sends 500 EUR to the small cap ETF; after &quot;I've executed these&quot; the bot asks what was bought and records it; /status shows the new weights; /withdraw 5000 says what to sell">

## From an AI agent

The MCP server lets an agent use aquifer in your own words, and nothing is written before you
say yes. A real session of Claude Code on the same data, in a minimal chat window
([`scripts/agent_demo.py`](scripts/agent_demo.py)) and with the waits cut:

![An agent asked for 5,000 EUR calls plan_withdrawal and says what to sell; told about a purchase, it previews it, asks, and records it after a yes](docs/media/mcp.gif)

## Why trust the numbers

The design was measured before it was built:
- [`docs/RESEARCH.md`](docs/RESEARCH.md): contribution and band policies, simulated against
  the literature;
- [`docs/TAX.md`](docs/TAX.md): when selling a taxed ETF pays off;
- [`docs/WITHDRAW.md`](docs/WITHDRAW.md): what to sell when you need cash;
- [`docs/SHIELD.md`](docs/SHIELD.md): a trend-following "crisis shield".

![Bar chart of the simulated yearly loss of six ways of contributing: 2.00 basis points when each contribution is split by target weight, 0.37 when it goes below target first and nothing is ever rebalanced, 0.26 with aquifer](docs/media/policies.svg)

The main finding is that sending each contribution to what is below target captures most
of the value, and the remaining optimisations are worth fractions of a basis point. Against
the exact optimal policy, computed by dynamic programming for portfolios of three funds, the
engine loses 0.02 basis points a year or less: 0.10 EUR on 50,000 EUR. So it stays simple,
and every formula cites its source.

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

To try it without your own data, clone the repository and use the example files. Their prices
are from December 2026, hence the fixed date:

```
git clone https://github.com/gonzaloolmo19/aquifer && cd aquifer
export AQUIFER_HOME=examples
aquifer status --as-of 2026-12-17
aquifer recommend 500 --as-of 2026-12-17
aquifer withdraw 5000 --as-of 2026-12-17
```

## Documentation

| | |
|---|---|
| [`docs/CLI.md`](docs/CLI.md) | Every command, the data folder, the monthly routine |
| [`docs/DATA.md`](docs/DATA.md) | The plan, the operations log and the prices: formats and validation |
| [`docs/BOT.md`](docs/BOT.md) | The Telegram bot and scheduled reminders |
| [`docs/MCP.md`](docs/MCP.md) | Using aquifer from an AI agent; one-message install for Hermes Agent |
| [`docs/VISION.md`](docs/VISION.md) | Goals, phases and design decisions |
| [`docs/RESEARCH.md`](docs/RESEARCH.md), [`TAX.md`](docs/TAX.md), [`WITHDRAW.md`](docs/WITHDRAW.md), [`SHIELD.md`](docs/SHIELD.md) | The studies behind the design |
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
