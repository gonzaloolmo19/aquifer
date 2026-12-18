# Selling an ETF with embedded gains to rebalance: is it ever worth it?

Date: 2026-12-18. Answers the open question of [KNOWN_ISSUES](KNOWN_ISSUES.md) R19.
- Simulation: [`research/tax_study.py`](../research/tax_study.py), on the data and portfolio
  of [`SHIELD.md`](SHIELD.md).
- Sources: [`references.md`](references.md) §3 (Leland) and §4b, §4d (taxes).

## Question

A listed ETF cannot be transferred tax-free in Spain, so the engine never sells one: an
overweight ETF is corrected only by sending the contributions elsewhere. The plan allows a
sale "when the imbalance costs more than the tax". When is that, and is it worth building?

## Literature

- **Leland (2000, §VIII(b))** treats a capital-gains tax as an extra one-way cost of selling,
  `k_sell = τ·g` (rate × gain per EUR of proceeds), with buying at the plain cost. The upper
  edge of the no-trade band is then close to the band of a symmetric cost `k_sell`, and the
  lower edge also moves down a little, so that the asset rarely drifts up into a taxable sale.
  His conclusion: let the weight "substantially exceed" the target before selling.
- **Dammon, Spatt & Zhang (2001)**: the incentive to rediversify falls with the size of the
  embedded gain and with age, because the tax is forgiven at death.
- **Constantinides (1983, 1984)**: with taxes as the only friction, realise losses at once and
  defer gains. Later work with trading costs keeps the no-trade band and adds immediate loss
  realisation (Das, Ding, Ostrov et al.); with costs it can even pay to defer losses (Dai, Liu
  & Xu).
- **Spanish rules** (LIRPF):
  - the oldest units are sold first: art. 37.2 for shares and ETFs, art. 94.1.a for funds;
  - a gain is not taxed if the holder dies with it (art. 33.3.b), so deferral can become
    forgiveness;
  - a loss is not counted if homogeneous securities were bought within two months before or
    after the sale (art. 33.5.f).

## Rule tested

For each **component** (the fund group, or one ETF), with `τ` the marginal rate on this year's
savings base and `g` the gain per EUR of the FIFO lots that would be sold:

`k_sell = k + φ·τ·max(g, 0)`

The Leland band of the component's target is computed with `k_sell` (and the fixed cost, as
in the engine). Above its upper edge the component sells, taxed, down to its inner buffer; the
proceeds become cash that the unchanged engine places. `φ` is the share of the tax that is a
real cost rather than an early payment (1 = all of it, Leland's case).

Compared with:
- **never sell**, the engine today;
- **ignore the tax**: the same rule with `k_sell = k`, still paying the tax;
- **yearly back to target**: every December, every overweight component sells to its target.

## Setup

- Assets and targets: world fund 55 %, trend fund 15 % (both funds, tax-free transfers),
  small cap value ETF 15 %, momentum ETF 15 %. The data are Kenneth French and AQR monthly
  series, 1990-11 to 2026-05 (see `SHIELD.md`).
- FIFO lots per asset. A transfer between the funds carries its lots with their dates and
  cost.
- Tax: the 2026 savings scale with a yearly base. A sale's tax is paid at once out of its
  proceeds. At the end, everything is sold at a flat 21 %.
- 1000 bootstrap paths per case (stationary bootstrap, mean block 24 months), paired across
  policies.

Columns: `Δafter` is the change in after-tax final wealth against never selling, with `P(>)`
the share of paths where it is higher. `Δpre` is the change in wealth if never liquidated
(e.g. inherited). `loss` is the engine's tracking-error objective in bp/yr. `net` is Leland's
criterion: the after-tax return difference minus the change in that loss, in bp/yr.

## Results

| Case | Policy | Δafter | P(>) | Δpre | net bp/yr | P(net>0) | Taxable sales/yr |
|---|---|---|---|---|---|---|---|
| History 1990–2026 | tax-aware φ=1 | 0.00 % | — | 0.00 % | 0.00 | — | 0 |
| | ignore the tax | −3.15 % | — | −4.23 % | −8.6 | — | 0.22 |
| | yearly to target | −6.29 % | — | −8.15 % | −17.9 | — | 0.98 |
| Base (50k + 500/month, 20 y) | tax-aware φ=1 | −0.02 % | 3 % | −0.05 % | −0.1 | 3 % | 0.01 |
| | tax-aware φ=0.5 | −0.06 % | 4 % | −0.13 % | −0.3 | 4 % | 0.02 |
| | ignore the tax | −0.51 % | 34 % | −1.22 % | −2.5 | 35 % | 0.14 |
| | yearly to target | −1.26 % | 18 % | −2.68 % | −6.3 | 19 % | 0.96 |
| Large (300k + 500/month) | tax-aware φ=1 | −0.25 % | 12 % | −0.43 % | −1.2 | 12 % | 0.07 |
| | ignore the tax | −1.97 % | 26 % | −3.13 % | −9.8 | 27 % | 0.37 |
| No contributions (100k) | tax-aware φ=1 | −0.38 % | 21 % | −0.70 % | −1.8 | 21 % | 0.10 |
| | ignore the tax | −2.53 % | 27 % | −3.83 % | −12.6 | 28 % | 0.30 |
| Base, 30 years | tax-aware φ=1 | −0.21 % | 9 % | −0.39 % | −0.7 | 9 % | 0.04 |
| | ignore the tax | −2.12 % | 22 % | −3.42 % | −7.1 | 22 % | 0.23 |
| Large, premia removed | tax-aware φ=1 | −0.02 % | 11 % | −0.04 % | −0.1 | 11 % | 0.02 |
| | ignore the tax | −0.23 % | 50 % | −1.00 % | −1.1 | 50 % | 0.25 |
| No contributions, premia removed | tax-aware φ=1 | −0.02 % | 15 % | −0.07 % | −0.1 | 16 % | 0.03 |
| | ignore the tax | −0.04 % | 53 % | −0.87 % | −0.1 | 53 % | 0.21 |

Never selling keeps the tracking loss at 0.2–0.9 bp/yr. The median of the highest weight an ETF
reaches is 20–27 % against its 15 % target. Over the 1990–2026 history the peak was 24 %.

## Findings

1. **No selling rule beats never selling.** Leland's tax-aware rule, the theoretically right
   one, sells about once in 10 to 100 years and loses 0.1–1.8 bp/yr on its own criterion. It
   is better in only 3–21 % of the paths.
2. **Ignoring the tax is expensive:** −2.5 to −12.6 bp/yr, and 2–4 % of after-tax wealth. Going
   back to target every year costs twice as much.
3. **Why even the right rule loses.** Being off target between highly correlated equity
   assets costs little: 9 points too much small cap value cost about 1 bp/yr of
   certainty-equivalent return (0.8 bp/yr measured). A tax of 21 % on half the proceeds
   costs about 10 % of the amount sold. The band on a 15 % target is ±9 points at that cost
   (±7 to ±11 for a sell cost of 5–15 %), against ±1.6 for the spread alone.
   - With the factor premia removed, the rule is break-even (−0.1 bp/yr). Most of the loss
     with premia comes from selling the assets that drift up *because* they earn more.
     Leland's model takes the target as optimal and the drift as noise.
4. **φ < 1 is worse.** Counting only part of the tax as a cost sells more and loses more,
   both after liquidation and, more so, if the holdings are never sold (art. 33.3.b).
5. **New money is the right tool.** With monthly contributions the drift stays inside even
   the plain band most of the time. Selling only matters with no contributions, and there it
   still does not pay.

## Recommendation

- **Keep the engine as it is:** ETFs are never sold; contributions correct them.
- **Implemented: an informational alert, not an order** (`aquifer.alerts`, the user's choice
  on 2026-12-18). The rule is the one tested above, computed with the real FIFO lots and this
  year's savings base. A component that ends above both its tax-aware band and the engine's
  band is listed in the recommendation with:
  - the edge;
  - the sale back to the inner buffer and its gain;
  - the estimated tax;
  - a note that the study found no gain from selling on average.

  It guards against extreme drift (a factor bubble), which the user can act on by hand.
  - **Example.** Small cap value at 34 % against a 15 % target alerts above about 27 %.
  - **Loss.** A position at a loss has almost no sale cost, so it alerts as soon as it leaves
    the engine's band. The note then recalls the two-month rule.
- **Not studied here: tax-loss harvesting.** This means selling an ETF at a loss and buying a
  non-homogeneous equivalent to avoid art. 33.5.f. Its value in Spain depends on having gains
  to offset, which traspasos mostly defer. Left for later.

## Limits

- **Same data and caveats as `SHIELD.md`:**
  - USD factor returns;
  - gross factor premia that may shrink;
  - a bootstrap that keeps cross-correlations.
- **Tax treatment:**
  - net losses of a year are dropped (the 4-year carry-forward of art. 49 is ignored);
  - dividends and the liquidation path are simplified.
- **Leland band:** it is the small-cost asymptotic formula; with a sell cost near 10 % it is
  only approximate.
- **Lower edge:** the lower edge shift that Leland finds was not applied.
