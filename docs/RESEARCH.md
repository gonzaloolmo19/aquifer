# Research review: how to contribute and rebalance

Date: 2026-12-17. Sources and how much of each was read: [`references.md`](references.md).
Simulation: [`research/simulate_policies.py`](../research/simulate_policies.py).

## Conclusions

1. **Sending each contribution to what is below target is most of the gain.** At 0.5 % of wealth
   per month it cuts the loss from 2.00 to 0.37 bp per year.
2. **The engine's band is the right size.** No other width tried was better by more than
   0.04 bp, with or without contributions, in any scenario.
3. **What is left to optimise is tiny.** With contributions flowing, the engine beats a simple
   "buy what is below target, never sell" by 0.4 bp per year or less (2 bp for an investor with
   λ = 5). On 100,000 EUR, 1 bp is 10 EUR per year. A fund fee 0.10 points lower is worth 10 bp.
4. **So the next work is usability, not more mathematics.** Covariances, look-ahead and a tax
   optimiser were all candidates. None would be noticed in practice.
5. **Set a small fixed cost (1 to 5 EUR).** It cuts months with a transfer about 6 times for
   0.04 bp or less, and the formula behind it is now backed by a theorem.

## What rebalancing does and does not do

- **It controls risk; it is not a source of return.** Cuthbertson et al. (2016) show that the
  extra growth credited to rebalancing comes from being diversified. They advise rebalancing no
  more than is needed to stay adequately close to the target.
- **It suffers in long trends.** Selling winners adds to drawdowns: in 2007–2009 a 60/40
  portfolio rebalanced monthly fell about 5 points more than buy and hold (Rattray et al. 2020).
  Delaying by trend signals improved drawdowns by 2 to 3 points, simple rules by up to 1 point.
- **Less often is better than too often.** Vanguard (2022) finds annual rebalancing best for
  most investors, worth 21 to 28 bp over monthly. It attributes 80 to 90 % of that to market
  exposure, i.e. to holding more equity, not to saved costs.
- **Bands beat the calendar when someone watches.** Vanguard (2024) uses a 2-point trigger and
  trades back to 1.75 points. That is the same outer and inner structure as `impulse_band`.
  A bot removes the drawback Vanguard gives for individuals, the need to monitor.
- **Contributions replace rebalancing.** Vanguard (2022) does not model them, but expects them
  to call for less frequent rebalancing or wider thresholds.

## Simulation

No paper found answers the question that matters here: an outside contribution every month, with
bands. Policies were therefore compared on the engine's own objective, the price of tracking
error plus transfer costs. Four assets (50/10/10/30), monthly steps, λ = 1.5, cost 0.1 % one way.
Loss in bp per year; months per year with a transfer in brackets.

| Policy | No inflow | 0.25 %/month | 0.5 %/month | 1 %/month |
|---|---|---|---|---|
| Contribute by target weight, no sales | 2.88 (0) | 2.38 (0) | 2.00 (0) | 1.49 (0) |
| One purchase a month, most underweight | 2.88 (0) | 0.81 (0) | 0.37 (0) | 0.14 (0) |
| Waterfilling, no sales | 2.88 (0) | 0.80 (0) | 0.37 (0) | 0.13 (0) |
| Waterfilling + monthly return to target | 2.34 (12) | 2.05 (12) | 1.78 (12) | 1.34 (11) |
| Waterfilling + yearly return to target | 0.93 (1) | 0.67 (1) | 0.50 (1) | 0.30 (1) |
| Waterfilling + 5-point threshold | 0.77 (0.4) | 0.48 (0.2) | 0.30 (0.1) | 0.13 (0) |
| **aquifer** | 0.63 (3.5) | 0.39 (1.8) | 0.26 (1.1) | 0.12 (0.3) |
| **aquifer, fixed cost 1 EUR** | 0.67 (0.5) | 0.42 (0.3) | 0.27 (0.2) | 0.12 (0) |
| aquifer, bands 1.5× wider | 0.79 (2.3) | 0.46 (1.0) | 0.28 (0.5) | 0.12 (0.1) |
| Covariance-aware QP, best horizon | 0.61 (3.6) | 0.41 (1.5) | 0.27 (0.8) | 0.13 (0.1) |

With 500 EUR a month, the columns are 200,000, 100,000 and 50,000 EUR of wealth.

With fat tails, λ = 5 or triple costs, aquifer stays within 0.05 bp of the best policy tried.
The order of the simpler rules does change: with λ = 5, never selling costs 2.68 bp at 0.25 %
per month, more than a monthly return to target (2.10).

**Limits.** The target is assumed right. Returns have no momentum, mean reversion or volatility
clustering, and the asset parameters are assumed round numbers. The loss is a certainty
equivalent that depends on λ, not money in an account. The fixed cost itself is not in the loss.

### Between contributions

[`research/weekly_check.py`](../research/weekly_check.py) (2026-12-22) asks whether the weekly
check should wait when the next contribution could fix the drift for free. In weekly steps, over
12 combinations of contribution, costs and aversion, with 150 common paths of 8 years:

| Rule | Loss against today's rule, bp per year |
|---|---|
| Transfer only together with a contribution | −0.011 to +0.029 |
| Skip a transfer that the next contribution would make unnecessary | −0.005 to +0.002 |

On 100,000 EUR, 0.01 bp is 0.10 EUR a year. Neither rule is worth having. What does reduce the
number of transfers is `fixed_cost`: with 2 EUR, from 0.8–4.1 a year to 0.03–0.25.

### Against the exact optimum

[`research/optimal_policy.py`](../research/optimal_policy.py) (2026-12-22) finds the best policy
of all by dynamic programming, whatever the shape of its bands, as Altarovici, Reppen & Soner
(2017) do. Three correlated funds, 50,000 EUR, monthly steps. Loss in bp per year:

| Portfolio | Fixed cost | No inflow: engine / optimum | 0.25 %/month | 0.5 %/month |
|---|---|---|---|---|
| World 50, emerging 20, bonds 30 | 0 | 0.345 / 0.327 | 0.254 / 0.246 | 0.184 / 0.177 |
| World 50, emerging 20, bonds 30 | 2 EUR | 0.633 / 0.618 | 0.431 / 0.416 | 0.286 / 0.270 |
| World 50, small 30, emerging 20 | 0 | 0.202 / 0.195 | 0.122 / 0.119 | 0.073 / 0.068 |
| World 50, small 30, emerging 20 | 2 EUR | 0.376 / 0.360 | 0.193 / 0.182 | 0.101 / 0.088 |

**The engine is within 0.02 bp per year of the optimum: 0.10 EUR a year on 50,000 EUR.** That is
all that covariances, look-ahead to the next contribution and one shared fixed cost could add
together, and the optimum knows the covariances exactly. Grids of 31, 51 and 71 nodes agree.
Limits: small-gap dynamics, λ = 1.5, one wealth, and no ETFs.

## Decisions this supports

| Question | Answer | Issue |
|---|---|---|
| Is the fixed plus proportional band sound? | Yes. It meets the optimality conditions of Dai & Yao (2011), theorems 5.2 and 5.3 | R15 |
| Use covariances in the decision? | Not now. At most 0.05 bp better, and it needs estimates that carry error | R5, R10 |
| Widen bands because more money is coming? | No. The best width stays between 0.7× and 1.2× wherever it matters by more than 0.01 bp | R12 |
| Do monthly checks break the theory? | No. The formula's width is still the best | R18 |
| Level gaps in points or relative to target? | In points, as now. Relative gaps are never better, though the gap is at most 0.08 bp | M4 |
| Split the monthly purchase? | One order is as good | M3 |
| Is locking ETFs reasonable? | Yes. With a 21 % rate and a 30 % gain, the band for a 30 % target is about ±11 points, against ±3.5 for a fund | R19 |

The last answer treats the tax as a pure cost. It is an upper bound, because selling also raises
the purchase value and so lowers a future tax.

## Left out on purpose

- **Momentum or trend rules.** They address drawdowns, not tracking, and would make the engine
  depend on forecasts. If ever added, a rule that only delays a transfer is the natural form.
- **Spreading a lump sum.** Investing at once won about two thirds of the time (Vanguard 2023),
  so the engine invests the whole contribution.
- **Choosing the target weights.** They are the user's input, and they matter far more than
  anything in this document.

## Spanish rules checked in the official text

From the consolidated Ley 35/2006 in the BOE:

- **Art. 94.1.a:** moving between funds defers the gain and keeps the purchase value and date.
  The money must never reach the investor. ETFs are excluded on either side of the move
  (wording in force since 1 January 2022). Share purchases are matched first in, first out.
- **Art. 66:** savings are taxed at 19 % up to 6,000 EUR, 21 % to 50,000, 23 % to 200,000,
  27 % to 300,000 and 30 % above. These are totals of state and regional scales.
- **Art. 33.5 f and g:** a loss cannot be used at once if the same security is bought within two
  months when it is listed, or within **one year** when it is not.

This is not tax advice.

## Setting the costs

The bands come from costs, so every asset that can trade needs one. A zero effective cost
collapses its band: any deviation, however small, then triggers a trade. Since 2026-12-18 the
engine refuses that with `CollapsedBandError` unless `allow_zero_bands=True` (M11).

| Input | What it prices | How to estimate it | Typical value |
|---|---|---|---|
| `Asset.cost`, listed ETF | Commission plus half the bid-ask spread | Half the spread shown by the broker or exchange, in relative terms | 0.0003–0.001 |
| `Asset.cost`, mutual fund | Purchase or redemption fees | Usually none for Spanish index funds | 0 |
| `RebalanceConfig.transfer_cost` | Expected return lost while a fund transfer is out of the market | μ · d / 252 for d business days | 0.0005–0.001 |
| `RebalanceConfig.fixed_cost` | Hassle and execution risk of a rebalancing event | A judgement, in money | 1–5 EUR |

The out-of-market days are not a fixed cost. In expectation they cost the return the money would
have earned, which is proportional to the amount moved and so justifies a band. Their
uncertainty also has a cost, but that part is quadratic in the amount and about 25 times
smaller. It does not create a band (Gârleanu & Pedersen 2013). The derivation is in
KNOWN_ISSUES R22. A switch inside one manager that settles the same day costs about 0; one
cost for all pairs is M13.

## Proposed next steps

1. **Close Phase 1:** done on 2026-12-18 for the collapsed-band check (M11) and the report and
   input fixes (M10, M12). Minimum orders, minimum purchases and whole fund units or ETF shares
   (M3) are left out for now to keep the model simple. ETF shares need prices (Phase 3).
2. **Phase 2, contracts.** Keep three things apart: the *plan* (asset, target, group, cost), the
   *holdings* (units or value, with a date) and the *prices* (ISIN, date, NAV, currency, source).
   Storing units lets values update themselves once prices arrive. Reject stale prices.
3. **Phase 3, data.** One provider interface with a cache and more than one source. Typing the
   values by hand must always work, above all if the project is published: `fundly` covers
   Spanish funds by ISIN but is licensed for non-commercial use only, and warns that several of
   its sources ask automated clients to stay away.
4. **Phase 4, bot.** One message on contribution day with the order to place, and another only
   when a band is crossed. It notifies and never trades.

As a benchmark, Indexa Capital checks its fund portfolios against thresholds of 1.25 or 1.5
points and places no order below 100 EUR.
