# A trend-following crisis shield: does it need special rebalancing?

Date: 2026-12-18.
- Simulation: [`research/shield_study.py`](../research/shield_study.py); data from
  [`research/fetch_shield_data.py`](../research/fetch_shield_data.py).
- Sources: [`references.md`](references.md) §4a and §4c.

## Question

The planned portfolio:
- a world equity index fund;
- two factor ETFs (small cap value and momentum), which are only bought, never sold;
- a trend-following fund as a crisis shield.

The two funds can transfer to each other tax-free. In a crisis the shield should rise while
equity falls, and the gains should move into the world fund at some point. Should the shield
get a wider band, a rule that watches trends or correlations, or nothing special?

## Literature

- **Rebalancing deepens drawdowns when assets diverge.** It is buy-and-hold plus a short
  straddle on relative performance (Granger et al. 2014).
- **Trend following is the best-documented crisis hedge.** It did well in 8 of the 10 largest
  crises since 1880 (Hurst, Ooi & Pedersen 2017), and was among the best defensive strategies
  from 1985 to 2018 (Harvey et al. 2019). Bear markets unfold over months, so a 1–12 month
  trend catches them (Moskowitz, Ooi & Pedersen 2012). It earned less in the 2010s, when
  market moves were smaller (Babu et al. 2020).
- **Rattray et al. (2020)** give two remedies for the drawdowns rebalancing adds:
  - hold a trend allocation;
  - delay rebalancing while the 12-month equity trend is negative ("strategic rebalancing").

  The two partly substitute for each other. The gain is mostly in drawdowns, not in return.
- **Correlations.** With correlated assets the true no-trade region is not a box (Liu 2004;
  Muthuraman & Kumar 2006). Dybvig & Pezzo (2019) solve the one-period version with any
  covariance.

## Method

**Assets.** Monthly USD returns, 1990-11 to 2026-05 (427 months):

| Asset | Stand-in |
|---|---|
| World fund | Developed market |
| Small cap value ETF | Developed small high book-to-market |
| Momentum ETF | Developed big high-momentum |
| Trend fund | AQR TSMOM factor, minus a fee drag |

The trend factor is gross. The base drag of 7.2 % a year brings its excess return to 3.8 % a
year, a Sharpe ratio of 0.30, close to managed-futures funds after fees. Its correlation with
world equity is −0.15.

**Plan.** 55 / 15 / 15 / 15, starting from 50,000 EUR plus 500 EUR a month. The engine's
settings: `transfer_cost` 0.0008, `fixed_cost` 2 EUR, ETF half-spread 0.0005. A transfer is
out of the market for 4 business days.

**Experiments.**
- The historical path.
- 1000 paths of 20 years from a stationary block bootstrap with a mean block of 24 months. It
  keeps cross-correlations and trend persistence. Every policy sees the same paths, and the
  differences are paired against the fixed engine (see R24 below).

**Policies.**
- never transfer;
- the engine before the R24 fix (`group_targets="absolute"`);
- the engine with the R24 fix, now the default;
- the fixed engine with the shield's band ×1.5, ×2 or ×3, or every band ×2;
- the fixed engine with a trend gate: no transfer while the world fund's 12-month (or 6-month)
  return is negative, unless the shield exceeds twice its target;
- a covariance-aware transfer (Dybvig–Pezzo, rolling 60-month covariance, horizon 0.5–2 years);
- yearly back to target.

## A defect found on the way: transfer ping-pong (R24)

A factor ETF above its band cannot be sold, so the fund group holds less than its targets.
The engine then lifts one fund to its inner buffer by selling the other down to its band edge.
Next month the transfer reverses.

On the historical path the engine made **136 transfers, 53 of which reversed** the previous
one. Judging transfers inside the group against targets scaled to the money the group actually
holds gives **23 transfers and no reversals**, a lower tracking loss (0.55 against 0.60 bp/yr)
and a CAGR of 9.80 % against 9.73 %. Over the bootstrap the fix cuts transfers 1.8–3.9 times,
and its final wealth is 0.03–0.24 % higher. It is the clearest result of the study.

The fix is now in the engine (`RebalanceConfig.group_targets="scaled"`, the default), and the
tables below were produced with it.

## Results

Bootstrap, base case. Changes are against the fixed engine. Δmax drawdown is in percentage
points, and negative is better.

| Policy | Δ final wealth | Better in | Δ CAGR (bp) | Δ max drawdown (pp) | Transfers / yr |
|---|---|---|---|---|---|
| Engine before the R24 fix | −0.11 % | 47 % | −0.5 | +0.19 | 0.72 |
| **Engine with R24 fix** | — | — | — | — | **0.32** |
| Shield band ×2 | +0.05 % | 53 % | +0.3 | −0.18 | 0.17 |
| Every band ×2 | −0.27 % | 41 % | −2.0 | −0.41 | 0.08 |
| Trend gate 12 m | −0.50 % | 29 % | −3.8 | −0.94 | 0.16 |
| Covariance-aware, 0.5 y | −0.05 % | 48 % | −0.5 | −0.13 | 0.34 |
| Yearly back to target | −0.71 % | 26 % | −5.0 | −0.25 | 0.91 |
| Never transfer | −1.45 % | 19 % | −10.1 | −1.16 | 0 |

The trend gate depends on how good the trend fund is:

| Scenario | Trend gate: Δ CAGR (bp) | Δ max drawdown (pp) | Better in |
|---|---|---|---|
| Optimistic fund (drag 4 %) | +2.4 | −1.20 | 44 % |
| Base (drag 7.2 %) | −3.8 | −0.94 | 29 % |
| Pessimistic fund (drag 10 %) | −6.6 | −0.75 | 24 % |
| No contributions, 100k | −2.6 | −0.87 | 29 % |
| 10 % shield | +2.0 | −0.66 | 48 % |

Historical path, base case (CAGR / max drawdown):
- engine before the fix: 9.73 % / 46.4 %;
- engine with the fix: 9.80 % / 45.1 %;
- shield ×2: 9.80 % / 44.9 %;
- trend gate 12 m: 9.66 % / 43.5 %;
- covariance-aware 0.5 y: 9.67 % / 45.1 %.

## Conclusions

1. **Fix R24 first.** It removes useless transfers and costs nothing. Done: it is the engine's
   default since 2026-12-18.
2. **No rule beats the fixed engine robustly.** Every policy that keeps the portfolio near
   target ends within ±0.7 % of final wealth after 20 years, and most win in about half the
   paths. The differences are smaller than the uncertainty about the trend fund's own net
   return.
3. **A wider band for the shield (×1.5–2) is a reasonable option, not a necessity.** It halves
   the transfers, leaves return unchanged and trims drawdown by 0.2 points. Set it with
   `band_multiplier` in the plan. ×2 and ×3 give the
   same result, because past ×2 the world fund's band triggers the transfer first.
4. **The trend gate is insurance, not return.** It lowers the maximum drawdown by 0.7–1.2
   points in every scenario. It pays for that with 3–7 bp a year, unless the trend fund is
   strong or the shield is small, when it gains about 2 bp. This matches Rattray et al.: holding the trend fund already does most of the work.
   It needs price history (Phase 3) and is worth offering only as an option.
5. **Correlation-aware transfers add nothing measurable.** This confirms the earlier result in
   [`RESEARCH.md`](RESEARCH.md).
6. **What matters is elsewhere.**
   - Never moving the shield's gains back costs about 1 % of final wealth.
   - The trend fund's fees set most of the outcome. A 3-point difference in drag moves the
     final wealth more than any rebalancing rule.

## Limitations

- USD returns of academic portfolios, not the real funds in EUR. The TSMOM factor is not the
  AHL fund: its gross return, leverage and fees differ, and the drag is an assumption.
- Monthly decisions, and no taxes, since the ETFs are never sold. The trend gate's lookback
  and cap were not optimised, which avoids overfitting but may leave a little on the table.
- The bootstrap keeps trends shorter than about 24 months. It cannot create crises different
  from those in 1990–2026.
