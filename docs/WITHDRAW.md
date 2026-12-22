# Raising cash: what to sell

Date: 2026-12-22. Answers [KNOWN_ISSUES](KNOWN_ISSUES.md) M1.
- Code: `aquifer/withdraw.py`; commands: `aquifer withdraw EUR`, `/withdraw` in the bot,
  `plan_withdrawal` over MCP.
- Simulation: [`research/withdraw_study.py`](../research/withdraw_study.py).
- Sources: [`references.md`](references.md) §4e.

## Question

You need some cash. Is it better to sell what has gained least (little tax), what is above
target (a balanced portfolio), a bit of everything, or to rebalance first and sell afterwards?

## Short answer

1. **Sell what realises the least gain, then rebalance the funds with transfers.** A transfer
   between funds (*traspaso*) is not taxed, so the balance can be restored for free after the
   sale. There is no need to pay tax for it.
2. **The order matters.** Units that arrive by transfer keep their old date, so the next sale
   takes them first, with their gain. Transfer *into* the fund you sold only once it is sold.
3. **The opposite transfer can help before the sale.** Moving the *oldest* units of a fund to
   another one lets the sale reach the newer units, which have less gain. It takes about two
   weeks, so it is offered as a separate option.
4. **With ETFs the balance has a price**, because nothing restores it for free. A large sale
   with no contributions afterwards should then pay some more tax to stay closer to the
   targets. `withdraw` finds how much.
5. **"A bit of everything" is a poor rule.** The oldest units of every asset are sold, and
   they usually have the largest gains.

## The two costs

### Tax

Sell `S` with a gain `g` to keep `N` after the tax `T(g)`: `S = N + T(g)`. The rest grows by a
factor `G` and is taxed at a rate `r` when finally sold. Selling now removes `S` of value and
`S − g` of cost from the portfolio, so what is lost at the end, in EUR of today, is

```
(1 − r)·S + (r/G)·(S − g)  =  (1 − r + r/G)·T(g) − (r/G)·g + constant
```

- **Only the total gain matters**, not which asset it comes from.
- The first term is the tax paid now, which stops growing. The second is the later tax that is
  no longer due.
- With `r` = 21 %, 6 % growth and 15 years (`G` = 2.4), each EUR of gain realised at 19 % costs
  0.08 EUR in the long run, not 0.19. Paying tax early is bad, but less than it looks.
- If the rest will also be sold within about two years, the sign changes: it pays to use the
  19 % bracket now. `--years` covers that case.
- If the rest will never be sold, its gains are never taxed (art. 33.3.b LIRPF) and the full
  tax is lost: the case for selling small gains is stronger ("inherited" below).

### Drift

What the transfers cannot restore is the weight of each ETF and of each closed group of funds.
Being off target costs the engine's price of tracking error, `λ·s²·Σe²` of the wealth per year.
Here `s` = 10 % is one volatility for every asset, because the plan holds no volatilities. The
gap is assumed to close in a straight line as contributions arrive.

`withdraw` minimises the sum of both, plus trading costs. First-in-first-out makes the cost of
selling an asset non-convex, so a local search gets stuck (it missed by up to 82 EUR). The
search is dynamic programming on a grid of amounts, repeated for each marginal tax rate, and
then refined.

## Does it hold up? Simulation

Ten years of contributions (20,000 EUR, then 500 a month), a withdrawal, and 15 more years with
the engine. 96 paths. Every asset has the same expected return: otherwise, a rule that happens
to sell the bonds looks good only because it leaves more equity, which is more risk.

**EUR worse than the advice** (mean ± standard error; in EUR of the day of the withdrawal, on a
portfolio of about 117,000). "Both" adds the final wealth after tax and the price of the drift.

| Portfolio | Cash | Contributions later | Only the lowest gain | What is above target | A bit of everything | Advice, transferring first |
|---|---|---|---|---|---|---|
| 3 funds + ETF | 5 % | 500/month | 0 ± 1 | 89 ± 10 | 78 ± 6 | **−71 ± 7** |
| 3 funds + ETF | 5 % | none | 11 ± 7 | 89 ± 13 | 83 ± 9 | **−69 ± 6** |
| 3 funds + ETF | 25 % | 500/month | 0 ± 1 | 560 ± 33 | 548 ± 31 | **−44 ± 12** |
| 3 funds + ETF | 25 % | none | 211 ± 27 | 548 ± 39 | 543 ± 39 | **−43 ± 13** |
| 4 ETFs | 5 % | 500/month | −2 ± 2 | 98 ± 14 | 83 ± 10 | n/a |
| 4 ETFs | 5 % | none | 70 ± 28 | 58 ± 38 | 81 ± 27 | n/a |
| 4 ETFs | 25 % | 500/month | 10 ± 14 | 304 ± 50 | 282 ± 47 | n/a |
| 4 ETFs | 25 % | none | 1,305 ± 125 | 73 ± 59 | 83 ± 46 | n/a |

- **No simple rule is right everywhere.** The lowest gain is as good as the advice while
  contributions or transfers correct the drift, and much worse in the last row. The others pay
  about twice the tax. The advice is never clearly beaten by a rule that sells at once.
- **The tax of that day** (3 funds + ETF, 25 %, 500/month): 1,294 EUR with the advice, 2,804
  selling what is above target, 2,754 with a bit of everything.
- **If the rest is inherited** and never sold, the same two rules cost 1,499 and 1,448 EUR.
- **The amounts are modest**: mostly 0.1 % to 0.5 % of the portfolio, once per withdrawal, and
  1.1 % at worst. The first run
  hid them: which assets are kept matters by thousands of EUR through luck alone. Luck averages
  zero, so the script measures it apart and removes it.
- **The assumed volatility is good enough** (`--spreads`): 14 % instead of 10 % makes little
  difference in any row (−13 to +8 EUR); 7 % is worse, by 410 ± 104 EUR in the last one.

**If the assumptions are wrong** ([`withdraw_assumptions.py`](../research/withdraw_assumptions.py),
60 random portfolios, 33,585 EUR raised on average), following the default advice loses:

| The truth is | Mean, EUR | Worst, EUR |
|---|---|---|
| Growth of 3 % or 9 %, not 6 % | 6, 4 | 51, 95 |
| Later rate of 19 % or 27 %, not 21 % | 1, 5 | 25, 37 |
| 8 or 25 years, not 15 | 4, 5 | 44, 133 |
| 2 years | 20 | 178 |
| The rest is never sold (inherited) | 63 | 588 |

Against a brute-force grid on 300 random portfolios of three assets, the search was more than
1 EUR worse in five, 12 EUR at most (on a withdrawal of 55,800).

## What the command also does

- **Cash free of tax.** It sells enough to have the amount left after the tax return. A fund
  keeps 19 % of the gain back when it pays; the rest is money to set aside. An ETF withholds
  nothing.
- **January.** Two tax years use the 19 % bracket twice. In November and December it says
  when leaving a part for January saves 25 EUR or more.
- **Losses** offset gains, unless the asset was bought within the repurchase window. If the plan
  sells at a loss and refills the asset with a transfer, it warns.
- **This month's contribution**, if not invested yet, is the cheapest cash of all.

## Limits

- An estimate, not tax advice. It ignores the other incomes and pending losses of earlier years.
- One growth, one later rate and one volatility. They matter little, with one exception: if the
  rest is meant for heirs, the advice accepts more tax than it should. There is no option for it.
- "Transfer first" defers tax, it does not remove it: the old gain is still in the other fund.
  The published advice agrees that it works, and no ruling against it was found; none was found
  that covers it explicitly either.
- It handles one withdrawal. A monthly pension from the portfolio is a different problem: run
  it each time.
- It records nothing. Record the sales and transfers when they are done, as usual.
