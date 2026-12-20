# Vision

## What aquifer is

aquifer tells an investor **where to put each periodic contribution and when to rebalance**,
as close to optimal as the mathematics and statistics of markets allow. The user enters the
target weight of each asset and the money actually held in it. aquifer returns the orders.

It is built for personal use first, by an investor in Spain who holds transferable funds and
ETFs. It may be published for others and as a portfolio piece.

## Phases

| Phase | Scope | Status |
|---|---|---|
| 1. Mathematical engine | Deterministic core with no I/O: waterfilling, bands, joint rebalancing, invariants | Closed for now (2026-12-18); deferred items in [`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) |
| 2. Schemas and data contracts | What a portfolio, a holding, a price and a plan look like, and how they are validated | Built (2026-12-18): [`DATA.md`](DATA.md) |
| 3. Data acquisition | Prices and NAVs, kept strictly apart from the calculation | Built (2026-12-18): `aquifer fetch`, [`DATA.md`](DATA.md#fetching-prices-aquifer-fetch) |
| 4. Orchestration | A comfortable CLI, an MCP server for agents, and a Telegram bot with its own schedule | Built (2026-12-20): [`CLI.md`](CLI.md), [`BOT.md`](BOT.md), [`MCP.md`](MCP.md) |

## Design decisions

1. A contribution goes first to what is below target.
2. Each asset has a no-trade band. Nothing is sold while every asset stays inside.
3. If the contribution does not cure a breach, or there is none, make the smallest internal
   transfer that does.
4. Trade back to near the crossed edge, not to the centre, to keep little money out of the market.
5. The user chooses whether sales are allowed. By default they are.
6. Funds move between each other without tax. ETFs only receive new money for now. Selling
   one is wanted when the imbalance costs more than the tax (R19, decided 2026-12-18), which is
   why the operations log keeps FIFO lots. Measured in [`TAX.md`](TAX.md): Leland's tax-aware
   rule sells about once in 10–100 years and still loses to never selling. The engine keeps
   ETFs unsold, and the recommendation only *alerts* when one passes its tax-aware band.
7. A per-asset sell cost with taxes was considered and postponed, as too complex for its value.
8. Formulas need a paper or an explicit justification. Known problems are written down.
9. The engine does no I/O, ever. Code, comments and docs are in English.
10. Every tradable asset needs a nonzero effective cost, or its band collapses; the engine
    refuses that unless asked. A fund transfer is priced by its days out of the market.
11. Minimum orders, minimum purchases and whole units or shares are left out for now, for
    simplicity (2026-12-18).
12. Phase 2 formats (2026-12-18):
    - the plan is TOML, written by hand;
    - the operations log and prices are CSV;
    - the recommendation is JSON;
    - validation uses pydantic, outside the engine;
    - holdings are derived from an append-only operations log, never typed in;
    - only EUR for now (M14).
13. A trend-following fund (AHL) is the crisis shield, transferable with the world fund
    (2026-12-18).
    - Rules are measured before they are built ([`SHIELD.md`](SHIELD.md)).
    - The engine judges a squeezed fund group by its scaled targets (R24).
    - A per-asset band multiplier is available.
    - The trend gate is a possible later option.
14. Phase 3 prices (2026-12-18):
    - The Financial Times serves funds by ISIN, and justETF serves ETFs, with FT as the
      fallback. Yahoo is used only on request, since it often refuses automated clients.
    - None of these is an official API; each source can be replaced alone.
    - Only the latest price per asset is kept, because taxes use the ledger's purchase
      costs.
    - A new price replaces the stored one only after the checks pass. The file is rewritten
      atomically, with a `.bak` copy.
15. Phase 4 (2026-12-19):
    - The repository stays generic: no agent is required.
    - One core serves three front ends:
      - the CLI, in English;
      - an MCP server for any agent;
      - a simple Telegram bot for people who use no agent. It is the only part with a
        language setting (English and Spanish).
    - The bot runs its own schedule, with catch-up of missed runs. `aquifer notify` serves
      external schedulers and agents. The user picks one.
    - Operations are recorded through `aquifer buy`, `sell`, `transfer` and `undo`, always with
      a preview and checks. The data lives in one folder (`--home`, `AQUIFER_HOME`,
      `~/.aquifer`).

16. Telegram bot (2026-12-19):
    - Standard library only (long polling); the token lives in an environment variable.
    - The schedule is configurable (task, every day/week/month, on, at). Defaults: the
      recommendation monthly on the plan's contribution day at 09:00, and a check on
      Mondays at 09:00 that writes only when something needs attention.
    - Spanish command aliases (`/compra`, `/venta`, `/traspaso`, ...) next to the English ones.
    - Nothing is written without a confirmation button; the same checks as the CLI apply.
    - Guided recording: an "I've executed these" button asks for the real units and amount of
      each advised order, then records them all after one confirmation. Arrivals of fund
      transfers have their own button.

17. MCP server (2026-12-20):
    - stdio only: the agent starts `aquifer mcp`, so no port is opened. The first target is
      Hermes in Docker on a NAS, but any MCP client works.
    - The official SDK is an optional extra (`aquifer[mcp]`). No prompts or resources: the
      guidance lives in the server instructions and the tool descriptions, which every
      client reads.
    - Writes take two steps (preview, then `confirm(token)`), and `--read-only` removes them.
      The plan is read-only for agents.
    - The agent is not proactive: Hermes cron sends the reminders (script-only jobs running
      `aquifer notify`), and the agent records what the investor reports.
    - A sale simulation (`aquifer tax`, `/impuestos`, `estimate_sale`) answers "how much tax
      if I sell this?" without recording anything.
    - The agent learns the files from `guide(topic)`, short texts written for a model. It
      can propose a plan change with `check_plan`. It is applied only with
      `aquifer plan apply`, by the investor or at their request.
    - Hermes installs aquifer itself, with `scripts/hermes-install.sh` (2026-12-20). The
      investor chose this simplicity over a read-only mount of the plan. A plan changed
      without `plan apply` is reported until accepted (`plan.sha256`); the mount stays
      optional.

## The original Phase 1 specification

Reconstructed on 2026-12-17 from the author's copy ("something like this"). It asked for Python
3.11+, numpy and pytest only, strict typing, and:

- `solve_waterfilling`: min ½Σ(uᵢ − Dᵢ)² with Σuᵢ = C and uᵢ ≥ 0, in O(n log n), without
  `scipy.optimize`, with |Σuᵢ − C| < 1e-7. In the saturated case the rest is split by w*.
- `calculate_leland_band` with Δ = (3·c·w*(1−w*)·σ_rel²/(2γ))^{1/3}, γ = 3, clipped to
  [0.15, 0.25]·w*.
- Invariant tests: budget, no shorting, KKT stationarity, cube-root scaling, edge cases.

What changed afterwards, and why:

| Original | Now | Reason |
|---|---|---|
| Band formula above | Δ = (3k·w*²(1−w*)²/(4λ))^{1/3} | The original is in no paper and is 3.4× too narrow (R1) |
| Clip [0.15, 0.25]·w* | Off by default | It dominated the formula and has no source (R4) |
| Volatility as an input | Not needed | It cancels in a fully invested portfolio (M7) |
| Contribution only | Contribution and transfers decided together | The sequential order sold more than needed (N3) |
