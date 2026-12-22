# Known issues

Register of known problems, approximations and open questions, from the engine to the bot.
Research-correctness issues come first. Sources are listed in [`references.md`](references.md).

**Severity**
- **High**: the result may be quantitatively wrong.
- **Medium**: a modelling approximation or a heuristic presented as theory.
- **Low**: an engineering limitation or a documentation inaccuracy.

**Status**
- **Open**: unresolved.
- **By design**: a documented choice; revisit if the requirements change.
- **Fixed**: kept for history.

How to add an entry: append it with the next free ID, never renumber, and update *Status*
in place.

---

## A. Research and paper-implementation correctness

### R1 — Leland band formula may not match the literature · High · **Fixed**
- **Where:** `src/aquifer/engine/leland.py` (`leland_raw_halfwidth`).
- **Problem:** The code implements the project-spec formula
  `Δ = (3·c·w*(1−w*)·σ_rel² / (2γ))^{1/3}`. The single-risky-asset asymptotics usually
  attributed to Janeček & Shreve (2004) have, from prior knowledge, the form
  `Δ ≈ (3/(2γ)·c·w*²(1−w*)²)^{1/3}`. That form is **squared** in w*(1−w*), has **no explicit
  σ**, and its constants depend on the cost convention (one-way vs round-trip).
- **Impact:** Only the cube-root scaling in c is supported. The band's dependence on w* and σ,
  and its absolute size, may be wrong.
- **Fix:** Derive the formula, or check it against the full text of Janeček & Shreve (2004) or
  Guasoni & Muhle-Karbe (2013). State the cost convention and what σ_rel means.
- **Resolution (2026-11-07):** Confirmed wrong after reading the full texts.
  - It is 3.4× too narrow in Leland's Table I case, scales with w*(1−w*) instead of
    w*²(1−w*)², and carries a σ that cancels.
  - It was replaced by `Δ = (3k·w*²(1−w*)²/(4λ))^{1/3}` (general core `(3k q w²/(4λ v))^{1/3}`).
  - The new formula reproduces Guasoni–Muhle-Karbe eq. (3.26) and Muhle-Karbe–Reppen–Soner
    eq. (4.15) exactly, and is within 1–3 % of Leland's exact Table I for k/λ ≤ 0.01.
  - Tests: `tests/test_leland.py`.

### R2 — Overstated attribution in the `leland.py` docstring · Low · **Fixed**
- **Problem:** The docstring says the half-width formula is given by "Leland 2000; Davis & Norman
  1990; Janeček & Shreve 2004".
  - Davis & Norman (1990) solve the problem exactly, as a free boundary; they give no cube-root
    asymptotic.
  - Leland (2000) computes multi-asset regions numerically.
  - None of the three was checked to contain this exact expression.
- **Resolution:** The docstring was rewritten with verified attributions and equation numbers.

### R3 — Framework mismatch: exogenous target vs Merton fraction · Medium · **Fixed**
- **Problem:** The asymptotic band results are derived around the Merton fraction
  π* = μ/(γσ²) of a CRRA investor (Davis & Norman; Janeček & Shreve). The engine instead uses an
  exogenous target w* (Leland-style) with an independent γ. The band formula assumes the two
  coincide.
- **Impact:** The γ that sets the band width is not tied to the γ implied by w*, so the band is
  a heuristic rather than an optimum.
- **Resolution:** The engine now uses Leland's framework, which is built for exactly this case:
  an exogenous target and a separate price of tracking error λ (`tracking_aversion`). Leland
  notes that managers often price tracking error above the λ implied by w*.

### R4 — Safety clip window [0.15, 0.25]·w* is a heuristic that dominates the formula · Medium · **Fixed**
- **Where:** `calculate_leland_band` defaults.
- **Problem:**
  - The clip ratios come from the spec, not from any paper.
  - The window spans a factor of 5/3, which is less than 2 = ∛8, so the cube-root law can never
    be fully observed (proven in the tests).
  - With realistic costs (5–20 bp) the floor binds almost always. Example: with w* = 0.3 and
    σ = 0.2, the formula only exceeds the floor above ≈ 217 bp. The band is then effectively
    0.15·w* and the Leland formula is unused.
- **Resolution:** The clip is now off by default (0, ∞) and kept only as an option. With the
  correct formula, Δ/w* ∝ w*^{−1/3}(1−w*)^{2/3}, so small assets get relatively wider bands that
  the old clip would have cut. A fixed cost is now modelled explicitly (R15).

### R5 — Per-asset box bands are exact only for uncorrelated assets · Medium · By design
- **Problem:** The engine uses independent bands per asset, i.e. a rectangular no-trade
  region. Liu (2004) supports this decoupling only for uncorrelated assets. With correlations the
  region is not a box (Muthuraman & Kumar 2006), and Leland (2000) obtains non-rectangular
  multi-asset regions.
- **Impact:** Some trades are unnecessary and some necessary ones are missed when assets are
  correlated.
- **Quantified (Leland Sec. IX base case, ρ = 0.2, k = 1 %, λ = 1.3):** the per-asset band
  [0.327, 0.473] matches Leland's exact cross-section [0.327, 0.469]. However, the box corner
  (0.473, 0.473) is outside the exact region, whose diagonal corner is (0.462, 0.462). The box
  is too permissive when two correlated assets deviate together, and the error grows with ρ
  (Leland: ρ = 0.7 visibly skews the region).
- **Quantified in money (2026-12-17, `docs/RESEARCH.md`):** with three equity funds correlated
  0.70 to 0.85 and a bond fund, a covariance-aware QP (Dybvig & Pezzo 2019) with its horizon
  tuned in hindsight gains at most 0.05 bp per year. Not worth the estimated inputs for now.
- **Bounded (2026-12-22, `research/optimal_policy.py`):** the exact optimal policy, which uses the
  true covariances and any shape of band, gains at most 0.02 bp per year over the engine.

### R6 — Default κ = 0.7 is not justified by the stated cost model · Medium · **Fixed**
- **Problem:** The objective being minimised, volume in transit, is a **proportional** cost.
  With proportional costs only, the theory says to trade to the boundary, κ = 1 (Davis & Norman
  1990; Holden & Holden 2013). κ < 1 is optimal only with fixed or flat costs (Øksendal & Sulem
  2002; Altarovici, Reppen & Soner 2017; Holden & Holden 2013).
- **Resolution:** κ is now derived from an explicit fixed cost per rebalancing event
  (`RebalanceConfig.fixed_cost`, via `impulse_band`). F = 0 gives κ = 1, the theory for
  proportional costs. A manual `buffer_ratio` override remains. See R15 for the status of the
  model.

### R7 — Inner buffer w* ± κΔ is a heuristic parametrisation · Medium · **Fixed** (superseded by R15)
- **Problem:** In the fixed-plus-proportional literature (Øksendal & Sulem 2002; Altarovici,
  Reppen & Soner 2017) the inner and outer boundaries come jointly out of the cost structure.
  They are not a constant fraction κ of the proportional-cost band, and they need not be
  symmetric around w*.

### R8 — Literature claims verified only from abstracts or secondary sources · Low · Open (what is freely available is read)
- **Problem:** No paper's full text has been read. Claims attributed to Liu (2004), Øksendal &
  Sulem (2002), Holden & Holden (2013), Dybvig (2005) and Arjmandi (2023) rest on abstracts,
  search snippets or citations in other works. Several entries in `references.md` are cited
  from prior knowledge only.
- **Fix:** Read the originals before citing them in any external document.
- **Progress (2026-11-07):** The following have now been read in full or in their relevant
  sections, and their equations checked:
  - Leland (1999);
  - Guasoni–Muhle-Karbe (2013);
  - Muhle-Karbe–Reppen–Soner (2017);
  - Kallsen–Muhle-Karbe (2017);
  - Altarovici–Muhle-Karbe–Soner (2015).

  Still unread: Liu (2004), Øksendal & Sulem (2002), Holden & Holden (2013), Dybvig (2005),
  Arjmandi (2023), Altarovici–Reppen–Soner (2017), Dixit (1991), Dumas (1991).
- **Progress (2026-12-17):** relevant sections read of Dybvig & Pezzo (2019, the successor of
  Dybvig 2005), Dai & Yao (2011) and Arjmandi (2023), and the text of art. 33, 66 and 94 LIRPF.
  Dixit (1991) is no longer needed for R15. The exact extent is in `references.md`.
- **Progress (2026-12-22):** read, in the parts that matter here, Altarovici–Reppen–Soner (2017),
  Holden & Holden (2013), Dybvig (2005), DeMiguel–Mei–Nogales (2013) and Lynch & Tan (2010).
  None contradicts the engine:
  - trade to the boundary with proportional costs, to an inner point with both kinds, and to
    the target with a fixed cost alone: as `impulse_band` does;
  - with correlated assets the region is a parallelogram and not a box: true, and worth at most
    0.02 bp per year (R5);
  - known future inflows and a near end widen the bands (Holden & Holden; DeMiguel et al.): the
    first is inside the same 0.02 bp. The engine ignores the second.

  **Not read, because no free copy was found:** Liu (2004), Øksendal & Sulem (2002), Muthuraman &
  Kumar (2006), Dixit (1991), Dumas (1991). What is cited from them agrees with how the papers
  above describe them, and no formula of the engine depends on them.

### R9 — Saturated-regime remainder split deviates from the QP optimum · Low · By design
- **Where:** `waterfill` (saturated branch).
- **Problem:** When Σw* < 1 and all deficits are covered, the remainder is split
  proportionally to w* (spec rule). The quadratic objective would split it **equally** (KKT).
  With Σw* = 1 the branch only ever has a zero remainder, so the deviation is unreachable there.

### R10 — Tracking-error tie-break ignores covariance · Medium · By design
- **Where:** (P2) in `rebalance.py`, and `waterfill`.
- **Problem:** The engine minimises ½‖x − w*‖² in plain weight space. True tracking error is
  (x − w*)ᵀ Σ (x − w*). Correlated or volatile assets are treated like any other.
- **Quantified (2026-12-17):** at most 0.05 bp per year, and 0.02 bp against the exact optimum
  (2026-12-22); see R5.

### R11 — Costs, asymmetry and taxes not modelled · Medium · By design
- **Problem:**
  - Sale proceeds are not reduced by transaction costs (gross transfer).
  - Buy and sell costs are assumed equal.
  - Capital-gains taxes are ignored. Leland (2000) shows that taxes widen the sell side of the
    band substantially.
- **Why it stays (2026-12-22):** the engine only sells funds, through transfers, which carry
  neither fees nor tax in Spain; `transfer_cost` prices their days out of the market. ETFs are
  never sold by it (R19), and the drift alerts do use the tax of the sale (`docs/TAX.md`).
  Revisit if the engine ever makes taxable sales.

### R12 — Single-period (myopic) decision · Medium · By design (measured)
- **Problem:** `plan_rebalance` is optimal for one decision instant. The continuous-time
  literature is dynamic. In particular, the engine ignores **expected future inflows**: waiting
  for next month's contribution may avoid a sale that the engine executes today.
- **Quantified (2026-12-17, `docs/RESEARCH.md`):** the benefit of waiting was approximated by
  widening the bands. With contributions of 0.25 to 1 % of wealth per month the best width is
  still 0.7 to 1.2 times the formula, and no width gains more than 0.04 bp per year. A look-ahead
  rule was not simulated, but there is little left for it to win.
- **Measured (2026-12-22, `research/weekly_check.py`):** the case that remained was the weekly
  check, which can advise a transfer days before a contribution that would fix the drift for
  free. Skipping those transfers gains at most 0.005 bp per year, and moving money only with
  the contribution goes from 0.011 bp better to 0.029 bp worse. Nothing to build.

### R13 — First-order symmetric bands vs Leland's drift-skewed bands · Low · By design
- **Problem:** The asymptotic band is symmetric around w*. Leland's exact bands are skewed by
  the drift of the weights. In Table I (w* = .6, k = .001, λ = 1) the exact band extends 0.038
  below and 0.033 above, against ±0.035 from the formula.
- **Fix (if needed):** Add Leland's drift term a_i (eq. 3) through a second-order correction, or
  solve his single-asset ODE (eqs. 12–17) exactly.

### R14 — Asymptotic band too narrow when k/λ is large · Medium · By design
- **Problem:** Against Leland's exact Table I the small-cost half-width errs by −1.2 % at
  k/λ = .001, −3.1 % at .01, −10.5 % at .05 and −17.3 % at .1, always too narrow.
  `asymptotic_ratio` exposes k/λ as a diagnostic.
- **Fix (if needed):** Use the exact single-asset solution (Leland eqs. 12–17) when k/λ > 0.01.

### R15 — Fixed-cost inner/outer band is a project heuristic · Medium · **Fixed**
- **Where:** `impulse_band` (`leland.py`); used whenever `RebalanceConfig.fixed_cost > 0`.
- **Problem:** The model is an own derivation: a renewal-reward ergodic cost for a driftless
  Brownian deviation with outer boundary U and inner target u. No paper stating this combined
  formula has been found.
  - Its limits match published results exactly: F = 0 gives Leland/Janeček–Shreve; k = 0 gives
    Altarovici–Muhle-Karbe–Soner eq. (2.5).
  - The interior (both costs positive) has not been checked against a published table.
    Altarovici–Reppen–Soner (2017) has numerical results; Dixit (1991) treats the
    one-dimensional case. Neither has been read.
- **Resolution (2026-12-17):** The formula is the exact optimum of the stated model. Dai & Yao
  (2011), theorems 5.2 and 5.3, prove that a control band is optimal among all policies for a
  Brownian motion with convex holding cost and fixed plus proportional adjustment costs.
  - `impulse_band` meets their conditions with a relative error of 2e-11 over 20 000 random cases
    (`test_impulse_band_meets_the_dai_yao_optimality_conditions`).
  - The paper writes out the proof for drift μ > 0 and states that μ = 0 is analogous.
  - Still approximate: no drift and a constant variance rate (R13, R14), and one fixed cost per
    asset (R17).

### R16 — Pro-rata counter-leg assumption in effective costs · Low · By design
- **Problem:** Leland trades each risky asset against a free cash asset. In a fully invested
  portfolio there is no free leg, so `effective_costs` adds Σ_{j≠i} w_j k_j/(1−w_i), assuming the
  opposite trade is spread pro rata. The actual joint transfer picks counterparties by
  waterfilling, and inflow-funded buys have no counter-leg at all.
- **Update (transfer groups):** The counter-leg is now averaged over the other members of
  the asset's **own transfer group**, because money cannot leave it. A locked asset, or the
  only member of its group, pays only its own cost k_i, since it is only bought with cash.

### R17 — Fixed cost applied per asset, events are portfolio-wide · Medium · By design
- **Problem:** `impulse_band` charges F per asset independently. In practice one rebalancing
  event can repair several assets at once and share a single fixed cost. That would make κ
  slightly too low and the outer bands slightly too wide.
- **Bounded (2026-12-22, `research/optimal_policy.py`):** with 2 EUR per event shared by all the
  transfers, the exact optimum gains at most 0.02 bp per year.

### R18 — Continuous-monitoring assumption · Medium · By design
- **Problem:** All band results assume continuous monitoring. With discrete checks (e.g.
  monthly), weights overshoot the boundary between checks, and κ = 1 no longer implies
  continuous micro-trading.
- **Quantified (2026-12-17, `docs/RESEARCH.md`):** a simulation study with monthly checks finds
  the formula's width within 0.04 bp per year of the best one. No correction is needed.

### R19 — Taxable sales are not modelled; locked assets are fixed only by inflows · Low · By design (measured)
- **Where:** transfer groups (`group_ids` / `Asset.transfer_group`).
- **Problem:** The engine never sells a locked asset, such as a listed ETF, which cannot be
  transferred tax-free in Spain (art. 94.1.a LIRPF; excluded since Ley 11/2021). It also never
  moves money out of a closed group. As a result:
  - an overweight locked asset is corrected only by diluting it with inflows;
  - a whole group that is overweight (overflow) keeps its excess;
  - both are reported as `unresolved`.
- **Not modelled either:**
  - the destination fund of a traspaso inheriting the original cost basis;
  - FIFO lots;
  - the deferral of losses on repurchase (art. 33.5 LIRPF): two months for listed securities,
    one year for unlisted ones;
  - progressive savings-tax brackets.
- **Fix (future):** Give each asset a sell cost (commission + embedded tax ≈ rate ×
  max(0, 1 − basis/value)) and pose rebalancing as a **min-cost flow** with costs that depend on
  origin and destination (in-group transfer ≈ free; leaving a group = taxable sale). Solve it
  with an LP solver such as HiGHS. Adding integer ETF shares and minimum orders would make it a
  MILP. This design was discussed and deferred in favour of the simpler lock system.
- **Quantified (2026-12-17):** with a 21 % rate and a gain of 30 % of the value, the proportional
  band of an asset with a 30 % target is about ±11 points, against ±3.5 for a fund. Locking is
  therefore a good approximation. A cheap extension would only warn when a locked asset is above
  that wider band.
- **Decision (2026-12-18):** ETFs **may be sold** when the imbalance costs more than the tax.
  This is wanted, no longer by design. Phase 2 provides the inputs:
  - FIFO lots and cost basis from the operations log (`aquifer.holdings`);
  - `aquifer.tax.estimate_sale`, which gives the gain and extra tax of a sale;
  - the gain already realised this year.

  Still to do in the engine: a per-asset sell cost, tax per EUR sold (see
  `SaleEstimate.tax_rate_on_proceeds`), in the band and in the transfer decision.
- **Measured (2026-12-18, [`TAX.md`](TAX.md)):**
  - **Rule.** Leland's tax-aware rule (§VIII(b)): the sell cost is `k + τ·g`, and a component
    above that band sells, taxed, down to its inner buffer.
  - **Frequency.** It sells about once in 10 to 100 years.
  - **Result.** It **loses** 0.1–1.8 bp/yr against never selling, and is better in only
    3–21 % of 1000 paths. With the factor premia removed it breaks even.
  - **Alternatives.** Ignoring the tax costs 2.5–12.6 bp/yr; yearly back to target costs
    6–18 bp/yr.
  - **Decision (2026-12-18).** The engine is kept as is. `aquifer.alerts` adds informational
    `drift_alerts` to the recommendation instead. An alert is raised when a component passes
    its tax-aware band; it carries the estimated sale and tax. It is never an order.

### R20 — Residual-violation tie-break across groups is a levelling rule · Low · By design
- **Where:** case B2 of the grouped transfer (cash cannot even cover the breaches that no
  transfer can repair).
- **Problem:** The total residual violation (L0) and the transit (L1) are minimal. The split of
  the cash among those breaches levels the buyers' shortfalls by grouped waterfilling, as the
  former no-sales path did, rather than solving the exact quadratic tie-break of cases A/B1.

### R21 — Avoidable band breaches with κ < 1 and closed groups or locked assets · High · **Fixed**
- **Where:** `minimal_internal_transfer` (`rebalance.py`), the overflow step and case B2.
- **Problem:** The module docstring claims that the residual band violation (L0) is minimal in
  every case. That holds only when the inner and outer bands coincide (κ = 1). With
  `fixed_cost > 0` or `buffer_ratio < 1`, the boxes of breached assets stop at the **inner**
  buffer, and the fallback cases never relax them to the **outer** band.
  - Overflow: a breached-low fund is filled only to its inner buffer, so an overweight fund in
    the same group keeps an excess that the first one could still absorb.
  - B2: cash is levelled on shortfalls to the inner buffer, so an asset can be left outside its
    outer band although the cash was enough to bring it in.
- **Example (B2, F = 5, all costs 0.001):** two locked ETFs and one fund, w* = [0.3, 0.3, 0.4],
  W = [9700, 4020, 6280], C = 600. Reaching the outer bands takes 430.3 (ETF 2) and 106.6 (fund).
  The engine gives 408.0 and 192.0, and ETF 2 stays `unresolved`.
- **Quantified (2026-12-17, against a linear program):** with κ = 1, 0 of 4000 random portfolios
  deviate. With a fixed cost, 205 of 4000 do. In a three-asset, 20 000 EUR family
  (F = 5, C = 200) it is 171 of 4000, with a median avoidable violation of 2.3 weight points.
- **Not affected:** the default configuration (`fixed_cost = 0`), or a single group with sales on.
- **Resolution (2026-12-17):** Where the inner boxes do not fit, they are now relaxed to the outer
  bands before any residual breach is accepted, selling no more than that requires.
  - The residual matches the closed-form minimum
    `Σ_G (p_G − U_G)⁺ + (Σ_G (L_G − p_G)⁺ − c)⁺` and the linear program in every random case.
  - Against the former code on 20 000 random portfolios: 1414 improved, none got worse, and the
    other 18 586 are unchanged.
  - Tests: `test_residual_violation_is_minimal` and two closed-form cases in
    `tests/test_groups.py`.

### R22 — Out-of-market days of a fund transfer are priced as a proportional cost · Low · By design
- **Where:** `transfer_cost` (proportional), used for the bands and the transfer decision.
- **Problem:** A Spanish traspaso charges no commission, but the money is out of the market
  for d business days (τ = d/252). Compared with an instant trade of size δ (fraction of
  wealth), that delay has two parts:
  1. **Lost expected return**, about μ·τ·δ. This is linear in δ, so it acts as a proportional
     cost and justifies a no-trade band (Leland 1999; Davis & Norman 1990).
  2. **Zero-mean noise** of the destination over τ. In the engine's tracking objective it
     costs λ·σ²·τ·δ². This is quadratic in δ, and quadratic costs alone give partial trading
     with no band (Gârleanu & Pedersen 2013; Dybvig & Pezzo 2019).

  The engine models only part 1, through `transfer_cost`. Part 2 is ignored.
- **Size (μ = 5 %, σ = 16 %, λ = 1.5, d = 4, δ = 5 %):**
  - part 1: about 8 bp per EUR transferred;
  - part 2: about 0.3 bp per EUR, roughly 25 times smaller.

  Compared with not trading at all, part 2 is smaller still, because the portfolio was
  already underweight the destination before the transfer.
- **Literature:** execution delay in impulse control is formalised by Øksendal & Sulem (2008)
  and Bruder & Pham (2009). No closed-form portfolio band under delay is known to us, so this
  decomposition is our own approximation.
- **Caveat:** if the target were the investor's own mean-variance optimum, the envelope theorem
  would offset part 1 to first order, leaving only part 2. Under Leland's exogenous target,
  lost drift is an expected loss of wealth, so pricing it as a cost is the conservative
  reading.
- **Guidance:** set `transfer_cost ≈ μ_dest · d / 252`, about 0.0005–0.001, and keep a small
  `fixed_cost` (1–5 EUR; see M11 and `docs/RESEARCH.md`). Use about 0 for instant
  same-manager switches (M13).

### R23 — Bands assume unpredictable returns; a trend-following shield is sold early · Medium · By design (measured)
- **Where:** every band (`impulse_band`, Leland) and the transfer decision.
- **Problem:** The band theory assumes returns that cannot be predicted (a random walk).
  Trend-following returns persist for months, and crises tend to unfold gradually: time-series
  momentum (Moskowitz, Ooi & Pedersen 2012), and trend did well in 8 of the 10 largest crises
  of a century (Hurst, Ooi & Pedersen 2017).
  - With a crisis shield, such as a managed-futures fund, the engine transfers the shield's
    gains into equity as soon as the shield crosses its band. That is early in a falling
    market, and it cuts the shield while its trend still runs.
  - Without a `fixed_cost` the band is narrow, so this happens as several small transfers,
    each out of the market at peak volatility.
- **Correlations:** the simulation of `docs/RESEARCH.md` only had positively correlated
  assets. Per-asset boxes with a hedge that is negatively correlated in crises are untested
  (see also the Liu 2004 limitation in `rebalance.py`).
- **Example (2026-12-18):** 55 % MSCI World fund, 15 % small cap value ETF, 15 % momentum ETF,
  15 % trend fund. With 50,000 EUR, `transfer_cost` 0.0008 and `fixed_cost` 2 EUR:
  - equity −10 % and trend +5 %: no transfer;
  - equity −30 % and trend +20 %: the shield is at 22.9 % against a band of 19.6 %, and
    2,894 EUR move from it to the World fund.
- **Literature:** Rattray, Granger, Harvey & Van Hemert (2020) describe two remedies for the
  drawdowns that rebalancing deepens:
  - hold a trend allocation;
  - delay rebalancing while the 12-month equity trend is negative.

  The remedies partly substitute for each other, and the gain is mainly in drawdowns, not in
  return.
- **Options:**
  - a wider band for the shield (a per-asset band multiplier);
  - a trend gate, which needs price history (Phase 3).

  Measure them by simulation before building either. A trend gate can lose in V-shaped
  recoveries such as 2020.
- **Measured (2026-12-18, `docs/SHIELD.md`):**
  - No rule beats the engine robustly.
  - A wider shield band (`band_multiplier` 1.5–2, now available per asset) halves the
    transfers at no measurable cost.
  - A trend gate lowers the maximum drawdown by 0.6–1.1 points, at 4–6 bp a year unless the
    trend fund is strong. It stays a possible option once prices have a history.
  - Covariance-aware transfers add nothing.

### R24 — Transfer ping-pong when locked assets squeeze a fund group · High · **Fixed**
- **Where:** `minimal_internal_transfer`, closed groups with `fixed_cost > 0` (κ < 1).
- **Problem:** A locked ETF above its band cannot be sold, so the fund group holds less than
  its targets add up to. Its members' inner buffers then cannot all fit. When one fund
  breaches low:
  1. it is lifted to its inner buffer;
  2. the other fund is sold down to the edge of its outer band;
  3. a month of drift later, that one breaches low and the transfer reverses.

  Each reversal is a useless transfer, out of the market for days.
- **Found (2026-12-18, `research/shield_study.py`):** on the historical path from 1990 to 2026,
  the portfolio was 55 % world fund, 15 % SCV ETF, 15 % momentum ETF and 15 % trend fund,
  with F = 2 EUR. The engine made 136 transfers, and 53 of them reversed the one made 1–2
  months before. In 2004–05 the SCV ETF sat at 22.5 % against an upper band of 17.9 %, and
  the transfer alternated direction every month.
- **Not affected:**
  - with κ = 1 (no fixed cost), only 4 reversals;
  - a single pool, where Σ inner buffers ≤ 1 always fits (the feasibility proof);
  - a group whose total is on target.
- **Candidate fix, tested in the study:**
  1. place the cash against the real targets;
  2. decide transfers inside a closed group against its targets scaled to the money it holds,
     w̃ᵢ = wᵢ · p_G / w_G, with the locked weights fixed.

  Result: 22 transfers, 0 reversals, the same tracking loss (0.60 bp/yr) and slightly higher
  final wealth.
- **Cost of the fix:** the guarantee "L0 is minimal against the absolute outer bands" no longer
  holds inside a squeezed group. A fund can stay just outside its absolute band when no
  transfer can mend the group's shortfall without moving the other fund away from its target.
- **Resolution (2026-12-18):** `RebalanceConfig.group_targets`, which defaults to `"scaled"`.
  - The joint step still decides each component's total, so cash keeps its priorities.
  - Each closed group with two or more members is then re-decided as a single pool, against
    its targets scaled to the money it holds, with the same band half-widths.
  - `"absolute"` keeps the former behaviour and its guarantees. `tests/test_groups.py`
    checks those guarantees in that mode.
  - Historical path: 23 transfers and 0 reversals, against 136 and 53; CAGR 9.80 % against
    9.73 %.
  - Tests: `tests/test_scaled_groups.py`. They cover the 2005 reversal case, unchanged
    component totals, no order when planning again without market moves, and the single
    pool being unchanged.
  - Documented in the `rebalance.py` module, *Scaled group targets*.

---

## B. Modelling and API limitations

### M1 — Withdrawals (C < 0) unsupported · Medium · **Fixed** (outside the engine)
The sale that best restores the targets and the one that pays least tax differ, so it needed a
way to weigh them. `aquifer withdraw` (2026-12-22) puts both in EUR of today: the tax, net of the
later tax it saves, and the price of the drift that transfers and contributions cannot correct.
Derivation, simulation and limits: [`WITHDRAW.md`](WITHDRAW.md).
The engine itself still rejects C < 0: it knows nothing about lots or taxes.

### M2 — `plan_rebalance` requires Σw* = 1; `waterfill` accepts Σw* ≤ 1 · Low · By design
The two modules disagree. The internal-transfer feasibility proof needs Σw* = 1. An implicit
cash target would need an explicit cash pseudo-asset with its own band.
No user can reach the difference: a plan is only valid if its weights add up to 1.

### M3 — No minimum trade size, integer shares or fixed fees · Medium · Open (deferred)
Trades of any size can be emitted, including fractions of a cent (e.g. tiny waterfilling
allocations). A real execution layer needs rounding and a minimum ticket.
Simulated (2026-12-17, `docs/RESEARCH.md`): putting the whole monthly contribution in the most
underweight asset costs 0.01 bp per year more than splitting it, so one order is enough.
Deferred (2026-12-18, user decision): minimum orders, minimum fund purchases and whole units or
shares stay out of Phase 1 to keep the model simple. Whole ETF shares need prices (Phase 3).
Partly solved (2026-12-22): the orders of a recommendation are whole cents that add up to the
contribution, and those under a cent are dropped. The engine still works with exact amounts.

### M4 — Sales-off mode levels absolute shortfalls · Low · By design
When cash cannot cure every low breach, it equalises the gaps in weight units. A large and a
small asset with equal absolute gaps get equal cash. A relative gap (gap / w*) may be preferable.
Simulated (2026-12-17, `docs/RESEARCH.md`): relative gaps are never better, and cost up to 0.03 bp
per year more (0.08 with λ = 5).

### M5 — `breached_low` semantics under large inflows · Low · By design
Breaches are detected on weights diluted by the inflow, W/(W_tot + C). A large inflow flags
many assets as `breached_low` that the cash then cures with no sales. That a band is breached
does not mean a problem remains; `unresolved` reports what is actually left.

### M6 — Degenerate Leland inputs collapse silently · Low · By design
`w* ≤ 0`, `w* ≥ 1`, `σ_rel = 0` and `c = 0` all return a collapsed band `(w*, w*, 0)` without an
error. A negative w* is probably a caller bug. With `c = 0` every deviation counts as a breach
and triggers a trade.
Since 2026-12-18, `compute_bands` (and so `plan_rebalance`) refuses the `c = 0` case for
0 < w* < 1 unless asked (M11). The low-level functions in `leland.py` still return the collapsed
band.

### M7 — σ_rel and γ are unspecified inputs · Medium · **Fixed**
How σ_rel ("relative volatility") is defined and estimated is not specified, and the estimation
noise is not modelled. γ = 3 is an arbitrary default.
**Resolution:** σ cancels in the fully invested band, so no volatility input is needed any more.
σ_rel corresponds to Leland's q_ii = Var(R_i − R_W) and remains available in the general
`leland_halfwidth`. γ was replaced by Leland's `tracking_aversion` λ, default 1.5 (= γ/2 with
γ = 3). It is still a user choice.

### M8 — Order decomposition minimises volume, not the number of orders · Low · By design
- **Where:** `aquifer.portfolio._decompose_orders`.
- **Problem:** Inside each group, sellers and buyers are paired greedily, largest first. This
  gives at most #sellers + #buyers − 1 traspasos. Finding the minimum number of orders is
  NP-hard (subset-sum structure), so it is not attempted. Which buyers are paid with cash and
  which with traspasos is a deterministic choice, not an optimised one. Amounts below
  1e-9 × portfolio value are dropped as rounding dust.

### M9 — Contribution limits and transfer delays are not modelled · Low · Open
- **Problem:**
  - The engine sends cash wherever it is most useful, but some vehicles cap contributions,
    e.g. Spanish pension plans have an annual limit.
  - A traspaso takes several business days. That cost enters only through `transfer_cost`; the
    sequencing of orders is not modelled.
- **Reviewed (2026-12-22):** a plan only accepts funds and ETFs, which have no such limit, and a
  transfer advised out of money still in transit already carries a warning (N36). It stays
  open for whoever adds a capped vehicle.

### M10 — Report shows the pre-inflow weight next to a post-inflow status · Low · **Fixed**
`AssetLine.weight` is `W / W_tot`, but `status` is decided on `W / (W_tot + C)`. Example: a
portfolio exactly on target that receives a 100 % inflow shows 40.0 % inside [36.1 %, 43.9 %]
and `breached_low`. Show the diluted weight, or both. See also M5.
**Resolution (2026-12-18):** `AssetLine.pre_trade_weight` holds W / (W_tot + C). The summary
shows it in a *Diluted* column next to the current weight, with a footnote saying that the
status compares it with the band. Test: `test_line_shows_the_diluted_weight_used_by_the_status`.

### M11 — `Asset.cost` defaults to 0, which silently removes the band · Medium · **Fixed**
With no cost there is no band, so any deviation triggers a transfer, even one of 0.01. In one
simulated 120-month path (three funds, monthly inflow) the default gave 164 transfers, against 9
with `cost = 0.001`. Make the cost mandatory, or warn when it is 0. See also M6.
Funds without commissions make this the natural input, not a mistake. Checked on 2026-12-17 with
three funds and an ETF, all at cost 0: every asset was flagged as breached, and three were flagged
`unresolved` after a normal contribution. The real cost of a transfer is the days out of the
market, which belongs in `RebalanceConfig.transfer_cost`, and buying an ETF costs at least half
its spread. The check should therefore look at the **effective** cost: refuse a band that
collapses, unless the user asks for that explicitly.
**Resolution (2026-12-18):**
- `compute_bands` raises `CollapsedBandError` (a `ValueError`) when an asset with 0 < w* < 1
  gets a zero outer band. That happens when its effective cost (own cost + in-group counter-leg
  + `transfer_cost`) is zero and there is no `fixed_cost`.
- `RebalanceConfig.allow_zero_bands=True` accepts collapsed bands.
- `Portfolio.rebalance` names the assets in the error.
- `Asset.cost` keeps its default of 0, because funds have no commission. It is the effective
  cost that must not be zero.
- How to estimate each cost: `docs/RESEARCH.md`, *Setting the costs*, and R22.
- Tests: `test_collapsed_band_*` in `tests/test_rebalance.py` and
  `test_collapsed_band_names_the_assets`.

### M12 — `Asset` accepts numeric strings and fails later · Low · **Fixed**
`Asset("X", 1.0, "5000")` passes validation because the value is checked as `float(value)` but
stored unconverted. `rebalance` then raises an unrelated `TypeError`. This matters as soon as
portfolios are loaded from CSV. Store the converted value or reject strings.
**Resolution (2026-12-18):** `Asset` stores `float(...)` of `target_weight`, `value` and `cost`.
Unparseable text still raises `ValueError`. Test: `test_numeric_strings_are_stored_as_floats`.

### M13 — One transfer cost for every pair of funds · Low · Open
`transfer_cost` is global. In practice a transfer between funds of the same manager can be
immediate, while one between managers leaves the money out of the market for days. The engine
cannot prefer the first. Pairs would need the min-cost flow of R19.
Left open (2026-12-22): a whole day out of the market costs about 0.03 % of the amount moved, and
with a `fixed_cost` there are few transfers, so the gain does not pay for the complexity.

### M14 — Only EUR · Low · Open (planned)
Plans, prices and recommendations reject any currency but EUR (`Currency` in
`aquifer.contracts.common`). The user wants several currencies later (2026-12-18), e.g. an ETF
quoted in USD.
- **Needed:** exchange rates by date as another price series, conversion in
  `aquifer.valuation`, and acquisition costs kept in EUR at the rate of the purchase date, as the
  tax rules require.
- **Prepared:** prices already carry a `currency` column, so adding currencies will not change
  the formats.

### M15 — The operations log has no dividends, splits or fees paid in units · Low · **Fixed** (splits)
`Operation` knew only `buy`, `sell`, `transfer_out` and `transfer_in`.
- **Splits:** a split changes the units without a trade and could not be recorded. A workaround
  was a sell and a buy at cost, but that creates a false disposal. Without it, accepting the new
  price of a 10-for-1 split would make the position look 90 % smaller, and the engine would
  send new money there.
  **Fix (2026-12-22):** the `split` operation multiplies the units of every lot and keeps cost
  and dates. A price stored from before the split is converted. Available in the CLI
  (`aquifer split`) and through MCP. Tests: `tests/test_splits.py`.
- **Fees paid in units:** a fee taken by cancelling units cannot be recorded either.
- **Dividends:** they do not change the units, but they are savings income, so they belong in
  the tax base of `aquifer.tax`.

Dividends and unit fees stay out: index funds and accumulating ETFs have neither.

---

## C. Numerical and engineering

### N1 — Absolute budget tolerance 1e-7 limited by float64 · Low · By design
`|Σu − C| < 1e-7` is guaranteed only while max uᵢ ≲ 9·10⁸. Above that, an absolute 1e-7 is below
float64 resolution. A relative tolerance would scale better.

### N2 — Rounding noise reported as sales · Low · **Fixed**
`plan_rebalance` computed trades as `x·V − W`, which leaked noise of about 1e-13 € into
untouched assets. A phantom sale was reported (`sales_executed=True`). It now scales the
weight-space trades, which are exactly 0 for untouched assets, and liquidates exactly where
x = 0. Caught by `test_without_breaches_equals_waterfilling`.

### N3 — Sequential inflow-then-transfer order was suboptimal · Medium · **Fixed**
The first `plan_rebalance` invested the inflow first and repaired bands afterwards. Counterexample:
w* = [0.1, 0.6, 0.3], W = [8, 58, 34], C = 2 sold 0.629 where 0 suffices. It is replaced by the
joint formulation (transit = max(S, B − c, 0)·V). A regression test compares against the
sequential policy.

### N4 — Cross-module use of private helpers · Low · **Fixed**
`rebalance.py` imported `_as_vector` and `_validate` from `waterfilling.py`.
**Fix (2026-12-22):** both modules use `engine/_validation.py`, which also holds the tolerance
each of them defined separately.

### N5 — Tested only on Python 3.14 · Low · **Fixed**
The spec targets Python ≥ 3.11, but the local venv runs 3.14.
**Resolution (2026-12-20):** the CI runs the tests and `mypy` on 3.11 to 3.14.

### N6 — `compute_bands` loops in Python · Low · By design
O(n) Python-level calls to `calculate_leland_band`. This is negligible at portfolio sizes;
vectorise if n grows large.

### N7 — inf·0 = NaN in the band clip for zero-target assets · Low · **Fixed**
With the clip turned off (`clip_max_ratio = ∞`), `∞ · w*` gave NaN for w* = 0 assets. It was
caught by `filterwarnings = error` in `test_zero_target_asset_is_fully_liquidated`. An infinite
ratio now means "no ceiling" explicitly.

### N8 — Test suite aborts when unrelated pytest plugins are installed · Low · **Fixed**
`filterwarnings = ["error"]` also turns plugin warnings into errors. With a system-wide pytest
that has `pytest-asyncio`, the run stopped before collecting any test. The project venv was
not affected.
**Fix (2026-12-22):** the notices plugins give about themselves (`PytestDeprecationWarning`) are
shown, not raised. Every other warning is still a failure. Checked with `pytest-asyncio` 1.5.

### N10 — Price sources are unofficial and may break · Medium · Open (accepted)
- **Where:** `aquifer.sources` (`ft`, `justetf`, `yahoo`).
- **Problem:** None of these sites offers an official API. They are the pages and JSON
  their own websites load, so they can change or start refusing automated clients without
  notice. Yahoo already answered HTTP 429 to the first request on 2026-12-18.
- **Mitigation:**
  - Parsers fail loudly instead of guessing.
  - An ETF falls back from justETF to the FT.
  - A failed asset keeps its stored price, and `fetch` exits with code 1.
  - Each source is one small module and can be replaced alone. Paid APIs, such as EODHD
    or Twelve Data, are the alternative.
- **Not done:** the same ETF is not compared across two sources, which would catch a wrong
  listing. The 15 % jump check covers the gross cases. Reviewed on 2026-12-22 and left so: two
  unofficial sources also disagree for harmless reasons (exchange, time of the last trade), so
  the comparison would add requests and false alarms.

### N11 — ETF prices may be intraday; fund NAVs lag a day · Low · By design
justETF and the FT give the latest trade of the session, which may still be open. A fund's
NAV is published the next business day, so its quote is usually from the day before. The
valuation date is the same for both, so a fund and an ETF can be priced at different moments.
For monthly decisions with bands of several points, this is noise.

### N12 — A real move above 15 % is held back after a long gap · Low · By design
The jump check compares the new price with the stored one, however old that is. If prices are
not fetched for months, a genuine move larger than 15 % is held back until it is confirmed
with `--accept-jumps`. That is the intended trade-off: a wrong listing or a bad tick is more
likely than a real move of that size.

### N13 — `undo` removes the last row of the file, not the latest date · Low · By design
- **Behaviour.** `aquifer undo` removes the operation recorded last, which is the last row of
  `ledger.csv`. That is what "undo" means after a mistake. If an operation was back-dated, it
  is not necessarily the one with the latest date.
- **Safety.** The preview names the operation before anything is removed, and the previous
  file stays as `ledger.csv.bak`.

### N14 — The ledger lock was untested on Windows · Low · **Fixed**
`aquifer.io` locks `ledger.csv.lock` with `fcntl` on Linux and macOS, and with `msvcrt` on
Windows. Until 2026-12-22 no test tried either with several writers.
**Resolution (2026-12-22):** a test starts four processes that write at the same time, and it
fails if the lock is removed. A Windows job in the CI runs it, with the rest of the suite except
the shell scripts of the Hermes installation. It passes.

### N43 — The bot could not start on Windows · Medium · **Fixed**
Found by that job: Windows has no time zone database, so `Europe/Madrid` was unknown. `tzdata` is
now a dependency there.

### N44 — An agent that checks formats could not record anything · Medium · **Fixed**
- **Problem:** without `timezone` in `config.toml`, the `expires` of `preview_operations` and
  `preview_undo` had no UTC offset, which the `date-time` of the tool's own schema requires.
  Claude Code rejected the result, so the agent never got the token to confirm with. Nothing wrong
  was written.
- **Resolution (2026-12-22):** the offset is always sent. Found while recording the README's demo
  with a real agent; the tests' client did not check formats, and now one test does.

### N15 — Core warnings stay in English in a Spanish bot · Low · **Fixed**
- **Where:** `aquifer.bot.render`.
- **Problem:** The bot's own texts are in English or Spanish. Texts produced by the core are
  plain English strings: data warnings (stale price, money in transit), the preview's
  warnings, validation errors and price-source errors. A Spanish message could therefore mix
  both languages.
- **Fix (2026-12-22):** the core's messages are `Notice` objects (`aquifer.notices`): the
  English string, plus a code and fields that `aquifer.bot.i18n.say` translates. The CLI, the
  JSON formats and the MCP tools still read English. Tests: `tests/test_notices.py`.
- **Left in English:** errors in the format of a file, and what a price website or the network
  answered.

### N16 — Telegram sees the bot's messages · Low · By design
Bot chats are not end-to-end encrypted, so Telegram's servers see weights, amounts and fund
names. The token is a password for the bot. Both are documented in `docs/BOT.md`, with
`notify --stdout` as the way to use another channel.

### N17 — The bot does one thing at a time · Low · By design
One process polls Telegram and runs the schedule in turn. A price refresh, about one second
per asset, delays the answer to a command sent meanwhile. Telegram keeps the message, so
nothing is lost. Threads would add locking for little gain at this scale.

### N20 — The ledger lock may not hold across a network share · Low · Open
`aquifer.io` locks `ledger.csv.lock` with `flock`. Processes on the same machine respect it,
also across containers that mount the same folder. Over SMB or NFS, a lock taken on one
machine may be invisible to another, so two writers on different machines could interleave.
The digest check before every write still catches a log changed since the preview, which
leaves only a race of milliseconds. Avoid writing from two machines at once. It stays open
because nothing portable fixes it: it depends on the server and on how the share is mounted.

### N21 — A preview token does not prove the investor agreed · Medium · **Fixed** (opt-in)
- **Where:** `aquifer.service`, `aquifer.mcp_server`.
- **Problem:** Through MCP, the agent itself calls `confirm(token)`. The server instructions
  require showing the preview and waiting for a yes, but a careless or manipulated agent can
  confirm on its own. The server cannot tell the difference.
- **Mitigation:**
  - Everything is validated before the token exists.
  - Writes keep a `.bak` copy, and `preview_undo` exists.
  - `--read-only` removes every write.
  - In Hermes, `confirm` can sit alone behind a `trust: untrusted` server entry, so each
    call needs the investor's approval (`docs/MCP.md`).
- **Fix (2026-12-22):** with `aquifer mcp --ask`, `confirm` asks the investor through the
  agent's application (MCP elicitation) and writes only after a yes. If the application cannot
  ask, or nobody is there, nothing is written. Tested over both versions of the protocol.
- **Why it is not the default:** not every application can ask, and there `confirm` would
  always fail. The Hermes documentation says it can (checked 2026-12-22), but this has not
  been tried on a real one.

### N22 — An agent with its own file tools can bypass the MCP server · Medium · Open (mitigated)
- **Problem:** Some agents, Hermes among them, have terminal and file tools besides MCP. If
  the data folder is reachable, such an agent could edit `plan.toml` or `ledger.csv`
  directly. That skips the checks, the previews, `--read-only` and the read-only plan.
- **Mitigation:**
  - The server instructions tell the agent never to edit the investor's files directly.
  - A plan changed without `aquifer plan apply` is reported by `status`, `check` and the
    weekly reminder until `aquifer plan accept` (`plan.sha256`). An agent could rewrite
    that file too, so this catches mistakes, not a determined attack.
  - `docs/MCP.md` offers a read-only mount of the plan folder, the only real guarantee.
    It is optional: Hermes installs aquifer in its own data folder, for simplicity.
- **Remaining:** the log and the prices must stay writable for aquifer. Their `.bak` copy
  keeps only the previous version, so a backup of the data folder is advisable.


### N23 — `setup-hermes` has not been checked against a real Hermes · Low · Open
- **Problem:** `aquifer setup-hermes`, run by `install.sh` and `scripts/hermes-install.sh`, uses
  `hermes cron list`, `hermes cron create ... --no-agent --script`, and
  `hermes mcp test`, with flags taken from the Hermes documentation. Hermes 1.0
  (December 2026) changed its MCP commands, so the flags may differ by version. The tests
  use a fake `hermes`.
- **Effect:** at worst a cron job is not created. The step then prints the command to run
  by hand, and the MCP declaration in `config.yaml` (plain text) still works.
- **Partly checked (2026-12-20):** `scripts/hermes-install.sh` ran on the investor's
  Hermes in Docker. Hermes then reported the `aquifer-week` and `aquifer-month` jobs as
  scheduled. The installation output itself has not been reviewed yet.
- **Checked against the documentation (2026-12-22):** the `hermes cron create` flags, the
  folder of the scripts, silence when a script prints nothing, an alert when it fails, and
  `hermes mcp test` all match what aquifer does. `hermes cron list` was not looked up.
- **To close:** review that output and adjust.

### N24 — A proposal could not replace the template plan · Medium · Fixed
- **Problem:** `plan check`, `plan apply` and the MCP `check_plan` loaded the current plan
  to compare with. Right after `aquifer init`, or a Hermes install, that plan is a template
  without assets, which does not load. So the first real plan could not be applied: every
  attempt failed with "assets: Field required".
- **Fix:** `planning.current_plan` treats a plan that does not load as no plan, so there is
  nothing to compare with.


### N25 — The unrealised gain dipped while a transfer was in transit · Low · Fixed
- **Problem:** money in transit counted in the destination's value at its redemption
  amount, but the cost of its lots did not count in that fund's cost basis. Its latent gain
  therefore vanished from `status` until the `transfer_in`. In the example portfolio,
  +6,947.12 EUR during the transfer became +7,247.12 EUR after it, a 300 EUR difference.
  Taxes and FIFO were not affected.
- **Fix:** `AssetValuation.cost_basis` adds `Holdings.incoming_cost`, the cost of the lots
  in transit. Test: `test_the_gain_does_not_dip_while_money_is_in_transit`.
- Found by Hermes, reviewing the example portfolio (2026-12-20).

### N26 — A `transfer_in` with wrong units went unnoticed · Medium · Fixed
- **Problem:** the preview checks the price per unit of buys and sells against the last
  known price. A `transfer_in` has no amount, so it was never checked. Typing 5 units for a
  1,300 EUR transfer at 121 EUR per unit, about 10.74 units, recorded without a warning. The
  portfolio's value then fell by 695 EUR.
- **Fix:** the preview compares the units received with the amount in transit at the
  destination's last price. More than 10 % off (`TRANSFER_CHECK`) raises a warning; it
  does not block, like the other checks. The bot and MCP show preview warnings, so they are
  covered. Test: `test_a_transfer_in_is_checked_against_the_money_in_transit`.
- Found by Hermes (2026-12-20).

### N27 — An untouched template plan broke reminders and some commands · Low · Fixed
- **Problem:** right after an install, the plan is the template, which does not load.
  - `aquifer notify` failed, so the Hermes reminder jobs would have sent an error every
    week.
  - `history` failed, since it loaded the plan only for labels.
  - The MCP tools gave a bare "assets: Field required".
  Separately, `holdings` showed ISINs only and did not take `--plan`.
- **Fix:** with the template, `notify` sends nothing. `history` and `holdings` use aliases
  when a plan loads and ISINs otherwise. The MCP tools say the plan is still the template
  and point the agent to `guide("plan")` and `check_plan`.
- Found by Hermes (2026-12-20).

### N28 — A line break in a note damaged the log on `undo` · High · **Fixed**
- **Where:** `aquifer.io.remove_last_operation`, `Operation.note`.
- **Problem:** a note with a line break takes two lines of `ledger.csv`. `undo` deleted only
  the last one and left an open quote behind. The next operation recorded was then read as
  part of that note: it disappeared from the portfolio **without any error**. An agent
  writing notes through MCP could trigger it.
- **Fix (2026-12-22):** notes are kept on one line. `undo` removes every line of the row, for
  logs written by hand. Lines are counted as the CSV reader counts them.

### N29 — One unusable quote or cut connection stopped the whole price update · Medium · **Fixed**
- **Problem:** a source that answered with a price of 0 raised a validation error, and an
  answer cut half way raised `IncompleteRead`. Neither was a `SourceError`, so no asset was
  updated, against the promise that a broken source only affects its own assets.
- **Fix (2026-12-22):** both are failures of that asset. The next source is tried, and the
  stored price stays.

### N30 — An unexpected error in a scheduled task stopped the bot · Medium · **Fixed**
- **Problem:** the main loop only survived Telegram errors. A cut answer from a price site
  (N29), or a plan saved in another encoding (N34), ended the process: no more reminders,
  and no message saying so.
- **Fix (2026-12-22):** the error is logged, reported once in the chat, and the bot goes on.

### N31 — A network failure at the wrong moment misled the bot's user · High · **Fixed**
An update is read again when the answer to it cannot be sent, and it was then **processed**
again. Three consequences, all reproduced:
- the figures typed for one order in the guided recording were also taken for the **next
  asset**;
- an operation already recorded was reported as "this preview has expired", an invitation to
  record it twice;
- when Telegram refused to acknowledge an old button press, *Confirm* did nothing.

**Fix (2026-12-22):** what an update did is not repeated, only its answer is sent again. The
acknowledgement is cosmetic and its failure is ignored. The answer waiting is kept in memory,
so a restart at that very moment still loses it; the log is never written twice.

### N32 — `1.040` EUR was read as 1.04 in the chat · Medium · **Fixed**
- **Problem:** `/recomendar 1.000` advised where to put 1 EUR. A first purchase, with no known
  price to compare with, was recorded with a cost a thousand times too small.
- **Fix (2026-12-22):** in an amount of EUR, groups of three digits are thousands, with a dot
  or a comma. Units still read `5.263` as a decimal, since three decimals are normal there.
  The CLI is unchanged: a dot is always the decimal mark.

### N33 — The weekly check said nothing about a price that stopped changing · Medium · **Fixed**
- **Problem:** if a source keeps answering with the same old quote (a merged fund, a closed
  listing), the update is "unchanged", not a failure. The check stayed silent for ever while
  the decisions used a dead price.
- **Fix (2026-12-22):** an asset held whose price is older than `max_price_age_days` needs
  attention (`Report.stale_prices`).

### N34 — A file that is not UTF-8 was not reported as such · Low · **Fixed**
A plan with accents saved as Latin-1 gave a bare decoding error, and stopped the bot (N30).
It is now an `InputError` with the file and line.

### N35 — A new plan without operations was treated as an error · Medium · **Fixed**
- **Problem:** with a real plan and nothing recorded yet, `status` and the weekly check failed
  with "weights are undefined", so Hermes would have sent an error every Monday (N27 only
  covered the template). A first plan without `[contribution]`, which is optional, was
  **rejected** by `plan check` and `plan apply`.
- **Fix (2026-12-22):** `EmptyPortfolioError`. `status` says what to do next, the check stays
  silent, and such a plan is tried with a nominal amount.

### N36 — A transfer could be advised out of money still in transit · Low · **Fixed** (warning)
Money in transit counts in its destination fund, so the engine can ask to move it on before
it arrives. The recommendation now says how much is really there. The engine itself does not
know about settlement.

### N37 — Buying back after a sale at a loss went unnoticed · Low · **Fixed** (warning)
- **Problem:** the two-month rule (one year for funds; art. 33.5 LIRPF) was only recalled when
  selling. The next contribution often goes to the asset just sold, which defers the loss.
- **Fix (2026-12-22):** a recommendation or a purchase inside the window carries a warning.
  The tax figures still ignore the rule, and purchases **before** the sale are not checked.

### N38 — With several chats, an outage can repeat a scheduled message · Low · **Fixed**
`Bot._broadcast` writes to one chat after another. If Telegram failed half way, the task stayed
due and the first chats got the message again, on every retry. Harmless with one chat.
**Fix (2026-12-22):** `bot_state.json` keeps the chats already told until the task is done, so
only the others get it later, also after a restart.

### N19 — A guided recording in progress is lost on restart · Low · By design
The bot keeps the offers of orders in `bot_state.json`, so the *I've executed these* button
survives a restart. The conversation itself, meaning the step reached and the answers given,
lives in memory: a restart in the middle drops it, and nothing is written. Pressing the
button again starts over. Persisting each answer would cost a write per message for a rare
case.

### N39 — Transfers after a sale at a loss may postpone the loss · Low · Open (warned)
`aquifer withdraw` can advise selling a fund at a loss and refilling it with a transfer. No source
says whether an incoming transfer counts as a repurchase (art. 33.5 LIRPF). The tax shown assumes
it does not, and a warning says so. **To close it:** a DGT ruling, or a plan that refills another
fund first.

### N40 — `withdraw` advised steps that could not be carried out as told · Medium · **Fixed**
Found on 2026-12-22 with 1,200 random portfolios, just after adding the command:
- the transfers after the sale could move money still in transit (N36), with no warning;
- it suggested leaving part of the sale for January in any month, even in March; now only in
  November and December;
- the option that transfers first did not repeat the warning about losses;
- it listed transfers of a few cents; now none under 1 EUR.

### N41 — The error about a plan with a single fund suggested a setting that does not help · Low · **Fixed**
- **Problem:** with one fund that no other fund can exchange with, plus ETFs, and `fixed_cost` at
  its default of 0, `status`, `recommend`, `withdraw` and `plan check` stop with
  `CollapsedBandError` (M11). The message proposed `RebalanceConfig.transfer_cost`, an internal
  name that changes nothing here, because that fund has no transfers.
- **Resolution (2026-12-22):** the message names `fixed_cost`, which works in every case, as it is
  written in `plan.toml`, in English and Spanish. The library keeps its own error.

### N42 — An untouched template plan gave a technical error · Low · **Fixed**
After `aquifer init`, `status`, `recommend` and `withdraw` said "plan.toml: assets: Field required".
Now they say that the plan has no assets yet and to add them.

### N18 — Appending to a hand-written log broke its columns · Medium · **Fixed**
- **Where:** `aquifer.io.append_operation`.
- **Problem:** The reader accepts a header with only some columns, in any order. The writer,
  though, always appended the seven columns in the standard order. On such a file, the next
  `aquifer buy` made the log unreadable ("more cells than columns"), or put values in the
  wrong columns. The previous file was still in `ledger.csv.bak`.
- **Resolution (2026-12-19):** the new row follows the file's own header. Columns that it
  needs and the header lacks are added at the end of the header line. Older rows, now shorter
  than the header, stay valid. Test: `test_appending_follows_a_hand_written_header`. Found by
  the bot tests, whose log has five columns.

### N9 — Money in transit is valued at its redemption amount · Low · By design
While a fund transfer is pending (`transfer_out` without `transfer_in`), `aquifer.valuation`
counts the redeemed EUR in the destination fund. The destination's price moves during those
days are ignored. Over 3–5 days this is a small error, and it is the risk R22 describes.
