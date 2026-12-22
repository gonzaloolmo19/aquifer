# References

Bibliography behind the Phase 1 engine (`src/aquifer/engine/`).

**Verification status** of each entry:

- **Read (full text)**: the PDF's text was extracted locally (pdftotext or arXiv HTML) and
  the cited equations were checked against it.
- **Searched**: located in a web search; the claims below rest on its abstract, search
  snippets or secondary citations. *The full text has not been read.*
- **Prior knowledge**: cited from general background knowledge; not looked up.

Treat every specific claim (constants, theorem statements) as unverified until it has been
checked against the original.

---

## 1. What each module is actually based on

| Module | Origin of the method | Literature role |
|---|---|---|
| `waterfilling.py`: `solve_waterfilling` | Formula and KKT structure given in the project spec; sort-based ν* search is the classical simplex-projection algorithm, derived directly from the KKT conditions | Matches Held–Wolfe–Crowder (1974), Michelot (1986), Duchi et al. (2008) |
| `waterfilling.py`: `solve_capped_waterfilling` | Derived from KKT (box-constrained simplex projection / continuous quadratic knapsack) | Matches Helgason–Kennington–Lall (1980) O(n log n) breakpoint sort; Kiwiel (2008) gives O(n) variants |
| `leland.py`: proportional band | Leland's model (exogenous target, tracking-error loss, eqs. 3–5) with the small-cost asymptotic half-width `(3k q w²/(4λ v))^{1/3}`; fully invested closed form `(3k w²(1−w)²/(4λ))^{1/3}` | Reproduces Guasoni–Muhle-Karbe eq. (3.26) and Muhle-Karbe–Reppen–Soner eq. (4.15) exactly; within 1–3 % of Leland's exact Table I for k/λ ≤ 0.01. **Replaces the former spec formula** (§6) |
| `leland.py`: `impulse_band` (fixed + proportional) | Own derivation: renewal-reward ergodic cost of a driftless Brownian deviation with outer U / inner u | Meets the optimality conditions of Dai & Yao (2011), theorems 5.2 and 5.3. Limits reproduce the proportional band (F = 0) and Altarovici–Muhle-Karbe–Soner eq. (2.5) (k = 0) exactly |
| `rebalance.py`: minimal internal transfer | Own derivation: L1 lower bound max(S, B) + capped waterfilling tie-break | Principles validated *after* implementation: trade to boundary under proportional costs, to an inner surface under fixed costs (§3) |
| `rebalance.py`: closed transfer groups / locked assets | **Own derivation**: the joint algorithm generalised per group (overflow, cash to breaches no transfer can repair first, grouped waterfilling) | Motivated by the Spanish tax rules in §4b; no paper |
| `waterfilling.py`: `solve_grouped_waterfilling` | **Own derivation** from KKT (box-constrained projection with bounds on group totals); breakpoint search | Validated against nested bisection and KKT in tests |
| `rebalance.py`: joint order of actions (`plan_rebalance`) | Designed from the literature search in §4; lower bound max(S, B − c, 0) is own derivation | Constantinides (1986), Davis & Norman (1990), Vanguard (2010, 2022), Arjmandi (2023) |

---

## 2. Optimisation algorithms (waterfilling / simplex projection)

- **Held, M., Wolfe, P. & Crowder, H. P. (1974).** Validation of subgradient optimization.
  *Mathematical Programming* 6, 62–88. Origin of the sort-based projection onto the simplex.
  *Prior knowledge.*
- **Michelot, C. (1986).** A finite algorithm for finding the projection of a point onto the
  canonical simplex of ℝⁿ. *Journal of Optimization Theory and Applications* 50(1), 195–200.
  *Prior knowledge.*
- **Duchi, J., Shalev-Shwartz, S., Singer, Y. & Chandra, T. (2008).** Efficient projections onto
  the ℓ1-ball for learning in high dimensions. *ICML 2008*, 272–279. DOI 10.1145/1390156.1390191.
  *Searched* — https://research.google/pubs/efficient-projections-onto-the-l1-ball-for-learning-in-high-dimensions/
- **Helgason, R., Kennington, J. & Lall, H. (1980).** A polynomially bounded algorithm for a
  singly constrained quadratic program. *Mathematical Programming* 18, 338–343. O(n log n)
  breakpoint sorting, which is the method used in `solve_capped_waterfilling`. *Searched (via
  secondary citation in Kiwiel).*
- **Kiwiel, K. C. (2008).** Breakpoint searching algorithms for the continuous quadratic knapsack
  problem. *Mathematical Programming* 112, 473–491. DOI 10.1007/s10107-006-0050-z.
  *Searched* — https://rcin.org.pl/ibsys//Content/139609/PDF/RB-2004-66.pdf
- **Condat, L. (2016).** Fast projection onto the simplex and the ℓ1 ball. *Mathematical
  Programming* 158, 575–585. *Prior knowledge.*

## 3. No-trade bands and where to trade to

- **Magill, M. & Constantinides, G. (1976).** Portfolio selection with transactions costs.
  *Journal of Economic Theory* 13, 245–263. First no-trade region result. *Prior knowledge.*
- **Constantinides, G. (1986).** Capital market equilibrium with transaction costs. *Journal of
  Political Economy* 94(4), 842–862. No-trade region; trade to the closer boundary.
  *Searched (secondary)* — https://arxiv.org/pdf/1207.7330
- **Davis, M. H. A. & Norman, A. R. (1990).** Portfolio selection with transaction costs.
  *Mathematics of Operations Research* 15(4), 676–713. Singular control; trade to the boundary
  under proportional costs. *Searched (secondary)* — https://arxiv.org/pdf/1207.7330
- **Shreve, S. E. & Soner, H. M. (1994).** Optimal investment and consumption with transaction
  costs. *Annals of Applied Probability* 4(3), 609–692. *Searched (secondary)* —
  https://arxiv.org/pdf/1207.7330
- **Guasoni, P. & Muhle-Karbe, J. (2013).** Portfolio choice with transaction costs: a user's
  guide. In *Paris–Princeton Lectures on Mathematical Finance 2013*. Eq. (3.4): bid = (1 − ε)S,
  so ε is the relative bid-ask spread. Eq. (3.26): half-width
  `(3/(4γ)·π*²(1−π*)²)^{1/3} ε^{1/3}`, which coincides with Janeček & Shreve (2004). Credits
  Whalley & Wilmott (1997) for the heuristic. *Read (relevant sections)* —
  https://arxiv.org/pdf/1207.7330
- **Leland, H. E. (1999).** Optimal portfolio management with transactions costs and capital
  gains taxes. Working Paper RPF-290, Haas School of Business, UC Berkeley (December 1999;
  often cited as 2000). *Read (full text).* Used parts:
  - eq. (3): weight dynamics, `q_ij = σ_iσ_jρ_ij − σ_iW − σ_jW + σ_W²`;
  - eqs. (4)–(5): objective `λ(w−w*)'V(w−w*) + k'|δw|`; λ = price of tracking-error variance
    (footnote 7: λ = γ/2 for mean-variance); k = one-way cost;
  - trade to the nearest boundary (Sec. III.c);
  - N = 1 solved exactly as an ODE, eqs. (12)–(17); N ≥ 2 by a quasi-optimal numerical method
    (Sec. VI); no closed form; bands depend only on k/λ;
  - Table I (w* = .6, σ² = .04) and the Sec. IX two-asset corner points, used as test benchmarks;
  - asymmetric costs and capital-gains taxes (Sec. VIII(b));
  - fixed costs → nested inner/outer regions, citing Dixit (1991), not solved (Sec. XI(b)).

  Note: the earlier title in this file ("…implementation…") was wrong. —
  https://escholarship.org/uc/item/0fw6k0hm
- **Janeček, K. & Shreve, S. E. (2004).** Asymptotic analysis for optimal investment and
  consumption with transaction costs. *Finance and Stochastics* 8(2), 181–206. The no-trade
  width is of order λ^{1/3} (cube-root law). *Searched* —
  https://ideas.repec.org/a/spr/finsto/v8y2004i2p181-206.html
- **Rogers, L. C. G. (2004).** Why is the effect of proportional transaction costs O(δ^{2/3})?
  In *Mathematics of Finance*, AMS Contemporary Mathematics 351. *Prior knowledge.*
- **Liu, H. (2004).** Optimal consumption and investment with transaction costs and multiple
  risky assets. *Journal of Finance* 59(1), 289–338. With uncorrelated assets the problem
  decouples per asset; fixed costs → trade back to a target level. *Searched* —
  https://www.econbiz.de/Record/optimal-consumption-and-investment-with-transaction-costs-and-multiple-risky-assets/10005302642
- **Muthuraman, K. & Kumar, S. (2006).** Multidimensional portfolio optimization with proportional
  transaction costs. *Mathematical Finance* 16(2), 301–335. With correlated assets the no-trade
  region is not a box, so per-asset bands are an approximation. *Searched* —
  https://ideas.repec.org/a/bla/mathfi/v16y2006i2p301-335.html
- **Øksendal, B. & Sulem, A. (2002).** Optimal consumption and portfolio with both fixed and
  proportional transaction costs. *SIAM Journal on Control and Optimization* 40(6), 1765–1790.
  Impulse control. *Searched* — https://www.iaorifors.com/paper/42317
- **Altarovici, A., Reppen, M. & Soner, H. M. (2017).** Optimal consumption and investment with
  fixed and proportional transaction costs. *SIAM Journal on Control and Optimization* 55(3),
  1673–1710. Combined costs → trade to a point between boundary and target. The corrector
  equations (5.7)–(5.8) are an ergodic impulse control problem, explicit only with one asset or
  without proportional costs; with two correlated assets it is solved on a grid. Basis of
  `research/optimal_policy.py`. *Read (Sections 1, 2 and 5)* — https://arxiv.org/abs/1610.03958
- **Altarovici, A., Muhle-Karbe, J. & Soner, H. M. (2015).** Asymptotics for fixed transaction
  costs. *Finance and Stochastics* 19, 363–414. Eq. (2.5): fixed-cost band
  `((12/γ)π²(1−π)² F/W)^{1/4}`; Theorem 2.4: the investor jumps to the Merton target. This is
  the k = 0 limit of `impulse_band`. *Read (Sections 1–2.4)* — https://arxiv.org/pdf/1306.2802
- **Muhle-Karbe, J., Reppen, M. & Soner, H. M. (2017).** A primer on portfolio choice with small
  transaction costs. *Annual Review of Financial Economics* 9. *Read (full text, arXiv HTML
  v2).* Used parts:
  - eq. (2.6): one-way cost λ;
  - eq. (4.15) and Sec. 5.1: `(3λ/(2γ)π²(1−π)²)^{1/3}`, with σ entering only through π;
  - Sec. 3.3: fixed costs → trade to the target; combined → in between;
  - eq. (7.1): multi-asset corrector equation, no closed form. —
  https://arxiv.org/abs/1612.01302
- **Kallsen, J. & Muhle-Karbe, J. (2017).** The general structure of optimal investment and
  consumption with small transaction costs. *Mathematical Finance* 27(3). Eq. (3.2):
  `ΔNT = (3R/2 · d⟨φ⟩/d⟨S⟩ · ε)^{1/3}`, with ε the half-spread; eq. (4.1): CRRA form. Single
  risky asset only. *Read (Sections 1–7, arXiv HTML v2)* — https://arxiv.org/abs/1303.3148
- **Whalley, A. E. & Wilmott, P. (1997).** An asymptotic analysis of an optimal hedging model for
  option pricing with transaction costs. *Mathematical Finance* 7(3), 307–324. Origin of the
  `(3k s²/(4A))^{1/3}` structure. *Prior knowledge (cited by Guasoni & Muhle-Karbe 2013).*
- **Dixit, A. (1991).** A simplified treatment of the theory of optimal regulation of Brownian
  motion. *Journal of Economic Dynamics and Control* 15(4), 657–673. Inner/outer intervals with
  fixed + proportional costs (cited by Leland Sec. XI(b)). *Searched, not read* —
  https://econpapers.repec.org/RePEc:eee:dyncon:v:15:y:1991:i:4:p:657-673
- **Dumas, B. (1991).** Super contact and related optimality conditions. *Journal of Economic
  Dynamics and Control* 15, 675–685. Super-contact conditions; fixed costs. *Searched, not
  read* — https://nber.org/papers/t0077
- **Holden, H. & Holden, L. (2013).** Optimal rebalancing of portfolios with transaction costs.
  *Stochastics* 85(3), 371–394. Theorem 2.2: proportional costs → rebalance to the boundary;
  proportional and flat costs → to an internal state, never a full rebalance (Section 3: that
  needs the proportional part). Known future inflows widen the no-trade region. *Read (Sections
  1–4 of the 2011 manuscript)* —
  http://publ.nr.no/publications.nr.no/1503320049/rebalance-HLHolde-2013.pdf
- **Dybvig, P. H. (2005).** Mean-variance portfolio rebalancing with transaction costs. Working
  paper, Washington University in St. Louis. One overall fixed cost → trade to the ideal
  portfolio; a fixed cost per security → to different interior points. *Read (Introduction and
  part of Section I)* —
  https://dybfin.olin.wustl.edu/teaching/topicsquantfin19-3/papers/tcost1per3.pdf
- **Dybvig, P. H. & Pezzo, L. (2019).** Mean-variance portfolio rebalancing with transaction
  costs. Working paper, March 2019. Single-period problem with any covariance, solved as a
  quadratic program; the no-trade region is a parallelogram. Proportional costs → trade to the
  boundary; fixed costs → to the interior. Basis of the covariance-aware policy in
  `research/`. *Read (Sections 1–3.2)* — https://phildybvig.com/research/papers/tcost190313.pdf
- **DeMiguel, V., Mei, X. & Nogales, F. J. (2013).** Multiperiod portfolio optimization with
  general transaction costs. Working paper. Theorem 1: with proportional costs the no-trade region
  is a parallelogram given by the covariance matrix; Corollary 1: it shrinks with the horizon and
  with risk aversion. *Read (Sections 1–3)* —
  https://optimization-online.org/wp-content/uploads/2013/07/3962.pdf
- **Lynch, A. W. & Tan, S. (2010).** Multiple risky assets, transaction costs, and return
  predictability: allocation rules and implications for U.S. investors. *Journal of Financial and
  Quantitative Analysis* 45(4). Two assets solved numerically: a rectangle without correlation, a
  parallelogram with it. *Read (Introduction and Conclusions of the 2009 version)* —
  https://pages.stern.nyu.edu/~alynch/pdfs/LT10_jfqa.pdf
- **Dai, J. G. & Yao, D. (2011).** Optimal control of Brownian inventory models with convex
  holding cost: average cost case. arXiv 1110.2831. Theorems 5.2 and 5.3: existence, uniqueness
  and optimality of the control band with fixed and proportional costs. Basis of `impulse_band`.
  *Read (Section 1 and theorems 4.1, 5.1–5.3)* — https://arxiv.org/abs/1110.2831
- **Sun, W. et al. (2006).** Optimal rebalancing for institutional portfolios. *Journal of
  Portfolio Management* 32(2), 33–43. Dynamic programming against calendar and 5 % bands.
  *Skimmed* — https://people.csail.mit.edu/fan/papers/JPM_Winter2006_opt_rebalancing.pdf
- **Gârleanu, N. & Pedersen, L. H. (2013).** Dynamic trading with predictable returns and
  transaction costs. *Journal of Finance* 68(6), 2309–2340. Quadratic costs lead to trading
  part of the way toward an aim portfolio on every date, with no no-trade region. Used in
  KNOWN_ISSUES R22 to argue that the risk part of out-of-market days does not create a band.
  *Searched* — https://w4.stern.nyu.edu/facdir/lpederse/papers/DynamicTrading.pdf
- **Øksendal, B. & Sulem, A. (2008).** Optimal stochastic impulse control with delayed reaction.
  *Applied Mathematics and Optimization* 58, 243–255. **Bruder, B. & Pham, H. (2009).** Impulse
  control problem on finite horizon with execution delay. *Stochastic Processes and their
  Applications* 119(5), 1436–1469. These papers formalise impulse control with execution delay.
  Neither gives a portfolio band. They are the closest theory to a fund transfer that is out of
  the market for days (R22). *Searched* —
  https://link.springer.com/article/10.1007/s00245-007-9034-5 ·
  https://arxiv.org/abs/math/0703769

## 4. Cash flows and the order of actions

- **Jaconetti, C. M., Kinniry, F. M. & Zilbering, Y. (2010).** Best practices for portfolio
  rebalancing. Vanguard Research. Cash flows (contributions, dividends) lower rebalancing cost.
  *Searched* — https://www.aaii.com/files/journal/pdf/best-practices-for-portfolio-rebalancing.pdf
  (also https://indexacapital.com/bundles/unaiadvisor/docs/papers/2010-Vanguard-Best-practices-for-portfolio-rebalancing.pdf)
- **Geysen, R. et al. (2022).** Rational rebalancing: an analytical approach to multiasset
  portfolio rebalancing decisions and insights. Vanguard Research. Direct inflows to underweight
  assets. *Searched* —
  https://corporate.vanguard.com/content/dam/corp/research/pdf/rational_rebalancing_analytical_approach_to_multiasset_portfolio_rebalancing.pdf
- **Vanguard (n.d.).** Why, how and when multi-asset investors should rebalance. *Searched* —
  https://www.nl.vanguard/professional/insights/portfolio-construction/why-how-and-when-multi-asset-investors-should-rebalance
- **Arjmandi, N. (2023).** Optimal portfolio rebalancing with sweep under transaction cost.
  MPRA Paper 117162. Allocating cash distributions is part of the optimal control: inside the
  no-trade region all the cash goes to one asset. *Read (Introduction and Section 2)* — https://mpra.ub.uni-muenchen.de/117162

- **Mao, A.** Optimal lazy portfolio rebalancing calculator. Contribution-only allocation that
  levels gaps relative to each target; no costs, taxes or bands. *Read (web page)* —
  https://optimalrebalancing.info/explanation

## 4a. What rebalancing achieves, and how often to do it

- **Cuthbertson, K., Hayley, S., Motson, N. & Nitzsche, D. (2016).** What does rebalancing really
  achieve? *International Journal of Finance & Economics* 21(3), 224–240. No extra return from the
  act of rebalancing without mean reversion. *Read (Introduction and Conclusion)* —
  https://openaccess.city.ac.uk/id/eprint/13733/
- **Rattray, S., Granger, N., Harvey, C. R. & Van Hemert, O. (2020).** Strategic rebalancing.
  *Journal of Portfolio Management* 46(6), 10–31. Rebalancing deepens drawdowns in trends.
  *Read (Introduction and Section 1 of the December 2019 draft)* —
  https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3330134
- **Zhang, Y. et al. (2022).** Rational rebalancing: an analytical approach to multiasset
  portfolio rebalancing decisions and insights. Vanguard Research, October 2022. The same paper
  as the Geysen et al. entry in §4. Annual rebalancing is best for most investors. *Read (main
  text)* —
  https://www.vanguardmexico.com/content/dam/intl/americas/documents/latam/en/2022/10/mx-sa-2558523-rational-rebalancing-an-analytical-approach.pdf
- **Zhang, Y., Ahluwalia, H., Daga, A. & Zi, Y. (2024).** The rebalancing edge: optimizing
  target-date fund rebalancing through threshold-based strategies. Vanguard Research, December
  2024. The "200/175" policy. *Read (main text)* —
  https://www.vanguardsouthamerica.com/content/dam/intl/americas/documents/latam/en/2024/12/the-rebalancing-edge.pdf
- **Vanguard (2023).** Cost averaging: invest now or temporarily hold your cash? *Skimmed* —
  https://externalcrewnet.vanguard.com/content/dam/corp/research/pdf/cost_averaging_invest_now_or_temporarily_hold_your_cash.pdf
- **Harvey, C. R., Mazzoleni, M. G. & Melone, A. (2025).** The unintended consequences of
  rebalancing. NBER Working Paper 33554. Predictable rebalancing by large funds moves prices.
  Not used: it concerns institutions. *Skimmed (seminar slides)* —
  https://www.nber.org/papers/w33554
- **Indexa Capital.** Reajustes automáticos en las carteras de fondos. Thresholds of a Spanish
  robo-advisor. *Read (support page)* — https://support.indexacapital.com/es/esp/rebalanceo

## 4c. Trend-following shields, crisis behaviour and rebalancing timing

Used by `research/shield_study.py` and [`SHIELD.md`](SHIELD.md).

- **Moskowitz, T. J., Ooi, Y. H. & Pedersen, L. H. (2012).** Time series momentum. *Journal of
  Financial Economics* 104(2), 228–250. Returns over the past 1–12 months predict returns going
  forward in 58 futures markets. Their factor, updated by AQR, stands in for the trend fund.
  *Data used* — https://www.aqr.com/Insights/Datasets/Time-Series-Momentum-Factors-Monthly
- **Hurst, B., Ooi, Y. H. & Pedersen, L. H. (2017).** A century of evidence on trend-following
  investing. *Journal of Portfolio Management* 44(1). Trend did well in 8 of the 10
  largest crises since 1880; its returns form a "smile" against the stock market. *Searched* —
  https://www.trendfollowing.com/whitepaper/Century_Evidence_Trend_Following.pdf
- **Babu, A., Hoffman, B., Levine, A., Ooi, Y. H., Schroeder, S. & Stamelos, E. (2020).** You
  can't always trend when you want. AQR research paper, February 2020. Weaker returns in
  the 2010s are explained by smaller market moves, not by a broken strategy. *Searched* —
  https://www.semanticscholar.org/paper/026183fc6226e422c7bd0671c646ed832bfc2f28
- **Granger, N., Greenig, D., Harvey, C. R., Rattray, S. & Zou, D. (2014).** Rebalancing risk.
  SSRN 2488552. Rebalancing is buy-and-hold plus a short straddle on the assets' relative
  performance, so it deepens drawdowns when assets diverge. A momentum overlay improves the
  timing. *Searched (abstract)* — https://ssrn.com/abstract=2488552
- **Harvey, C. R., Hoyle, E., Rattray, S., Sargaison, M., Taylor, D. & Van Hemert, O. (2019).**
  The best of strategies for the worst of times: can portfolios be crisis proofed? *Journal of
  Portfolio Management* 45(5), 7–28. Of the defensive strategies tested from 1985 to 2018, trend
  following and quality did best in the eight worst S&P 500 drawdowns. *Searched* —
  https://www.researchgate.net/publication/334161168
- **Rattray et al. (2020)**, listed in §4a, is the basis of the trend gate. Rebalancing is
  delayed while the 12-month equity trend is negative, as a cheaper substitute for, or a
  complement to, a trend allocation. *Searched (abstract and lecture slides)* —
  https://people.duke.edu/~charvey/Teaching/663_2021/Public_Presentations_663/663_Rebalancing_2021.pdf
- **Politis, D. N. & Romano, J. P. (1994).** The stationary bootstrap. *Journal of the American
  Statistical Association* 89(428), 1303–1313. Resamples blocks of random length, which keeps
  the serial dependence that a trend study needs. *Method used.*
- **Kenneth R. French Data Library.** Developed-market factors and the 6 size–value and 6
  size–momentum portfolios. *Data used* —
  https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html

## 4b. Spanish tax rules behind transfer groups

- **Ley 35/2006 del IRPF, art. 94.1.a.** Transfers between collective investment schemes
  ("traspasos") defer capital-gains tax: the new units keep the original acquisition value and
  date. Listed funds (ETFs, "fondos cotizados", art. 79 RIIC) are excluded since the reform by
  **Ley 11/2021** (effective 1 January 2022). This is why `Asset.transfer_group` groups funds and
  leaves ETFs locked. *Searched*:
  - AEAT, Manual práctico IRPF 2023, régimen especial de diferimiento —
    https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/irpf-2023/c11-ganancias-perdidas-patrimoniales/determinacion-importe-ganancias-perdidas-patrimon-especificas/transmisiones-reembolsos-acciones-iic/regimen-especial-diferimiento-tributacion.html
  - guiafiscal, fondos de inversión 2026 —
    https://guiafiscal.es/inversiones/fondos-de-inversion-fiscalidad-2026-guia/

  - Consolidated text of arts. 33.5, 66 and 94 in the BOE, *read* on 2026-12-17 —
    https://www.boe.es/buscar/act.php?id=BOE-A-2006-20764

  Not legal advice; binding rulings were not checked.

## 4d. Capital-gains taxes and rebalancing

Used by `research/tax_study.py` and [`TAX.md`](TAX.md).

- **Leland, H. E. (1999/2000).** RPF-290 (see §3), §VIII(b) "Asymmetric buying/selling costs
  and optimal strategies in the presence of capital gains taxes". *Read.*
  - Models the tax as a sell cost `k_s` (e.g. 0.10 = half the price taxable at 20 %).
  - With `k_s = .10`, `k_b = .01`, λ = 10, the band is [.534, .661]. With symmetric costs it
    would be about [.562, .669]: the upper edge matches the symmetric `k_s` band, and the lower
    edge drops.
  - Footnote 18: losses assumed realised at once; constant rates and basis.
  - Text: https://escholarship.org/uc/item/0fw6k0hm
- **Dammon, R. M., Spatt, C. S. & Zhang, H. H. (2001).** Optimal consumption and investment
  with capital gains taxes. *Review of Financial Studies* 14(3), 583–616. *Abstract read.*
  The incentive to rediversify falls with the embedded gain and with age (tax forgiven at
  death). https://ideas.repec.org/a/oup/rfinst/v14y2001i3p583-616.html
- **Constantinides, G. (1983).** Capital market equilibrium with personal tax. *Econometrica*
  51, 611–636; and **(1984)** Optimal stock trading with personal taxes. *Journal of Financial
  Economics* 13, 65–89. Realise losses, defer gains. *Searched, not read.*
- **Das, S. R., Ding, D., Ostrov, D. et al.** Efficient trading in taxable portfolios. A
  no-trade band plus immediate loss realisation. *Searched, not read* —
  https://webpages.scu.edu/ftp/dostrov/publications/JOIS.pdf
- **Dai, M., Liu, H. & Xu, J.** A portfolio rebalancing theory of disposition effect. With
  trading costs it can pay to defer losses. *Searched, not read* —
  https://english.ckgsb.edu.cn/sites/default/files/files/Disposition-CKGSB.pdf
- **Gallmeyer, M., Kaniel, R. & Tompaidis, S. (2006).** Tax management strategies with multiple
  risky assets. *Journal of Financial Economics*. *Searched, not read.*
- **LIRPF.** Several articles apply (*searched*: AEAT, Manual práctico IRPF 2025, c11):
  - FIFO: art. 37.2 for shares and listed securities, art. 94.1.a for funds;
  - art. 33.3.b: no gain on death;
  - art. 33.5.f: losses deferred if homogeneous securities are bought within two months.

  Source: https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/irpf-2025/c11-ganancias-perdidas-patrimoniales/determinacion-importe-ganancias-perdidas-patrimon-especificas/transmisiones-reembolsos-acciones-iic/regimen-general.html

## 4e. Raising cash

Used by `aquifer/withdraw.py` and [`WITHDRAW.md`](WITHDRAW.md). The cost formula and the search
are **own derivation**.

- **OCU (December 2026)**, how to save tax with investment funds. *Read.* Transferring the older
  units to another fund before redeeming the newer ones —
  https://www.ocu.org/inversiones/fiscalidad-y-derechos/impuestos/articulos/2026/12/ahorrar-impuestos-fondos-inversion
- **Horos AM**, FIFO in redemptions and transfers. *Read.* The same technique —
  https://horosam.com/fifo-fondos-de-inversion-reembolso-traspaso/
- **CNMV (2026)**, *Guía de fiscalidad de los fondos de inversión*. *Read.* FIFO, 19 %
  withholding on the gain of a redemption, none on a transfer —
  https://www.cnmv.es/DocPortal/Publicaciones/Guias/GuiaFiscalidadFondosInversion2026.pdf
- **DGT V0796-26** (9 April 2026): FIFO runs per share class; units that arrive by transfer join
  with their original date. *Read in a summary* —
  https://www.iberley.es/resoluciones/resolucion-vinculante-direccion-general-tributos-v0796-26-09-04-2026-111708833
- **Withholding:** art. 101.6 LIRPF and art. 96 RIRPF for funds, art. 75.3.j RIRPF for the
  exemption of ETFs. *Secondary sources only; the BOE text of arts. 75 and 96 was not checked.*
- **Window for losses in unlisted funds: disputed.** Two months or one year (art. 33.5.f or g):
  - one year: the AEAT's help for Modelo 100 (2025). **aquifer uses this one**, the stricter;
  - two months: DGT V2067-06 (2006), and OCU;
  - left open: DGT V2234-25 (24 November 2025).

  *The rulings were seen only in* https://guiafiscal.es/inversiones/fondos-de-inversion-fiscalidad-2026-guia/.
  No source says whether an incoming transfer counts as a repurchase, so aquifer only warns.
- **DeMiguel, V. & Uppal, R. (2005).** Portfolio investment with the exact tax basis via
  nonlinear programming. *Management Science* 51(2). Lot-level optimisation. *Searched, not
  read* — https://papers.ssrn.com/sol3/papers.cfm?abstract_id=559925

## 5. Other results seen during the search (not used)

- Kitces, M. — *An in-depth look at optimal rebalancing strategies* (webinar handouts).
  https://kitces.com/wp-content/uploads/2016/11/An-In-Depth-Look-At-Optimal-Rebalancing-Strategies-Webinar-Handouts.pdf
- *Rebalancing with linear and quadratic costs*. https://arxiv.org/pdf/1402.5306
- De Miguel, V. et al. (2016). *Multiperiod portfolio optimization with multiple risky assets and
  general transaction costs*. https://lbsresearch.london.edu/id/eprint/199/1/VdeMiguel_Multiperiod_Portfolio_Optimization_2016_CC_licence.pdf

## 6. Resolved: the Leland band formula

The former spec formula `Δ = (3·c·w*(1−w*)·σ_rel²/(2γ))^{1/3}` does **not** appear in Leland
(1999), which gives no closed form, nor in any of the papers above.

- In Leland's own Table I case it gives 0.0105 where the exact value is 0.0355, i.e. 3.4× too
  narrow.
- It scales with w*(1−w*) instead of w*²(1−w*)².
- It carries a σ that cancels in the correct formula.

It was replaced by the validated formula (§1 table, `leland.py` docstring). The comparison is
recorded in `tests/test_leland.py::test_spec_formula_was_too_narrow`.
