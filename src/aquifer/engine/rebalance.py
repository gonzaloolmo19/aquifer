r"""Band-aware rebalancing: a single joint decision for inflow and internal transfer.

Optimal order of actions
------------------------
In the singular-control theory of proportional transaction costs (Constantinides
1986; Davis & Norman 1990; Shreve & Soner 1994), a cash inflow is a jump in the
cash account. The no-trade region is then checked in the post-jump state, with
the new cash already part of wealth, and **one** minimal trade restores it.
Investing the inflow and repairing the bands are therefore not two sequential
steps but one decision. Practitioner research reaches the same conclusion: use
cash flows as the cheapest rebalancing tool (Jaconetti, Kinniry & Zilbering 2010;
Geysen 2022), and treat the allocation of cash as part of the optimal control
(Arjmandi 2023).

Accordingly, with :math:`V = W_{tot} + C`:

1. Bands are evaluated on the pre-trade weights :math:`p = W / V`, where
   :math:`\sum p = 1 - c` and :math:`c = C/V`. These weights are already
   diluted by the inflow.
2. The cash pays for the forced buys first, i.e. breached-low assets lifted to
   their inner buffer.
3. Breached-high assets sell down to their inner buffer, since that is
   unavoidable; the proceeds join the cash.
4. Sales are added only if the cash cannot cover the forced buys.
5. Any surplus goes toward :math:`w^*` without pushing anyone out of its band.

Breached assets land on the edge of the inner buffer :math:`[w^* - u,\ w^* + u]`,
inside the outer band :math:`[w^* - U,\ w^* + U]`. Both are computed by
:func:`~aquifer.engine.leland.impulse_band` from the costs:

* with proportional costs only, :math:`u = U`: trade to the boundary (Leland
  1999/2000; Davis & Norman 1990);
* with a fixed cost per rebalancing event, :math:`u < U`: trade to an inner point
  (Leland §XI(b); Dixit 1991). With a fixed cost only, :math:`u = 0`: trade to
  the target (Altarovici, Muhle-Karbe & Soner 2015).

A manual ratio :math:`\kappa = u/U` can override the model through
``RebalanceConfig.buffer_ratio``.

Formulation
-----------
Each asset gets a feasible box :math:`[lo_i, hi_i]`:

* breached assets: the inner buffer :math:`[l_i^{in}, u_i^{in}]`;
* all other assets: :math:`[\min(l_i, p_i),\ \max(u_i, p_i)]`. They may absorb
  flows but never leave their band, and are never moved by tolerance noise.

The problem is solved lexicographically over final weights :math:`x`
(:math:`\sum x = 1`, :math:`x \in [lo, hi]`):

(P1) minimise the transit volume :math:`\sum_i (p_i - x_i)^+` (total sales);

(P2) among those minimisers, minimise :math:`\tfrac12 \sum_i (x_i - w_i^*)^2`.

Exact solution and optimality
-----------------------------
Let :math:`y = \operatorname{clip}(p, lo, hi)`, with forced sells
:math:`S = \sum (p - y)^+` and forced buys :math:`B = \sum (y - p)^+`. The
funds left to place are :math:`E = c + S - B = 1 - \sum y`.

* **Lower bound.** Every feasible :math:`x` sells at least :math:`S`. Total
  buys equal :math:`c` plus total sells, and buys are at least :math:`B`.
  Hence transit :math:`\ge \max(S,\ B - c,\ 0)`.
* **Attained.** If :math:`E \ge 0`, :math:`E` is added to the non-sellers within
  their room :math:`hi_i - y_i` and nobody sells beyond the forced amount, so
  transit is :math:`S`. If :math:`E < 0`, :math:`-E` is taken from the
  non-buyers down to :math:`lo_i`, so transit is :math:`S - E = B - c`.
* **Tie-break.** In both cases (P2) reduces to a capped waterfilling
  (:func:`~aquifer.engine.waterfilling.solve_capped_waterfilling`) on the
  increments.
* **Feasibility.** Since :math:`lo \le w^* \le hi` and :math:`\sum w^* = 1`,
  the room on the needed side always suffices, so no fallback path is needed.

Without breaches all caps are slack. The surplus split then coincides with
:func:`~aquifer.engine.waterfilling.solve_waterfilling`: with :math:`\sum w^* = 1`
the latter never overshoots :math:`w^*`. Any sequential "inflow first, transfer
later" policy is feasible for (P1), so it can never sell less than this joint
solution, and it can sell strictly more.

With ``allow_sales=False`` breached-high assets keep :math:`y_i = p_i` and get
no room. If :math:`B \le c` the breaches are cured with cash and the rest goes
toward :math:`w^*`. Otherwise the cash is split over the breached-low gaps by
capped waterfilling, which levels the shortfalls, and the remaining breaches are
reported as ``unresolved``.

Closed transfer groups
----------------------
Assets may be split into **closed transfer groups**, given as integer labels
with ``-1`` meaning locked. Money moves between members of the same group, e.g.
Spanish fund "traspasos", which defer capital-gains tax (art. 94.1.a LIRPF), but
it **never leaves the group**. A **locked** asset, such as a listed ETF that
cannot be transferred tax-free, is never sold and only receives new cash. Cash
can go to any asset. With no labels, every asset is in one group and everything
above applies unchanged.

Per group G, after the forced moves :math:`y`, write :math:`S_G` for the forced
sells and :math:`B_G` for the forced buys, with :math:`\delta_G = B_G - S_G`. The
room of the non-sellers is :math:`R_G = \sum (hi - y)` and the selling capacity
of the non-buyers is :math:`K_G = \sum (y - lo)`. Each locked asset is a
singleton group with :math:`K = 0`.

1. **Overflow.** A group that is too heavy (:math:`-\delta_G > R_G`) cannot
   export its excess. Its non-sellers are filled to :math:`hi`. The sellers keep
   the excess up to their outer bands, which avoids further sales; what does not
   fit lifts the others to their outer bands. Only what exceeds every outer band
   stays with the sellers, levelled toward :math:`w^*`. This is an unavoidable
   residual breach.
2. **Cash** :math:`c` versus the total deficit :math:`\Delta = \sum_G \delta_G^+`
   and the hard deficits :math:`h_G = (\delta_G - K_G)^+`, which no internal
   transfer can fund:

   * **A.** :math:`c \ge \Delta`. Every deficit is paid with cash. The rest of the
     cash and each surplus group's own proceeds are spread by
     :func:`~aquifer.engine.waterfilling.solve_grouped_waterfilling`, with
     :math:`L_G = \sigma_G`, so a group keeps its proceeds. Transit is
     :math:`\sum S_G`.
   * **B1.** :math:`\sum h_G \le c < \Delta`. Surplus groups absorb internally.
     Deficit groups sell non-buyers by grouped waterfilling, with
     :math:`U_G = \min(\delta_G, K_G)` and total :math:`\Delta - c`. Transit is
     :math:`\sum S_G + \Delta - c`.
   * **B2.** :math:`c < \sum h_G`. Soft deficits self-fund. Hard groups sell
     their whole capacity and receive all the cash. Not every buyer can reach its
     inner buffer, so the outer bands come first: buyers are lifted to them before
     anyone goes further, and breached-high members may sell below their inner
     buffer, down to their outer band, for what the cash does not cover. The rest
     levels the buyers' shortfalls. Breaches that remain are ``unresolved``.

Lexicographic objective:

* **(L0)** minimal residual violation of the **outer** bands:
  :math:`\sum_G (p_G - U_G)^+ + (\sum_G (L_G - p_G)^+ - c)^+`, where
  :math:`p_G, L_G, U_G` are the group sums of the weights and outer band limits;
* **(L1)** minimal transit, i.e. sales, all of them in-group transfers, given that
  breached assets trade to their inner buffer wherever that is feasible;
* **(L2)** closest to :math:`w^*`.

L0 is exact in every case, L1 in A and B1 (and in every case when
:math:`u = U`); L2 is exact in A and B1. With one group, A
and B1 reduce to the single-pool algorithm. With every asset locked, the result
is the ``allow_sales=False`` path.

Scaled group targets
--------------------
The guarantees above are stated against the plain targets :math:`w^*`. Inside a
closed group that cannot reach its target total, because a locked asset sits above
its band or the cash went elsewhere, those targets no longer fit together. The joint
step then lifts a breached fund to its inner buffer by selling another down to the
edge of its band. A month of drift later the second fund breaches, and the transfer
reverses (KNOWN_ISSUES R24).

With ``group_targets="scaled"`` (the default), the joint step still decides how much
each component (each group and each locked asset) ends up with. That keeps the cash
priorities of cases A, B1 and B2. Then the composition of every closed group with two
or more members is re-decided as a single pool:

* the group's total :math:`X_G` after the joint step is kept;
* member targets become :math:`w_i^* X_G / w_G^*`, i.e. the same split, scaled to
  what the group holds;
* the band half-widths :math:`U_i` and the ratios :math:`\kappa_i` are kept.

Inside each group, the single-pool guarantees hold against the scaled targets. The
price is that L0 against the **absolute** bands is no longer minimal there: a fund may
stay just outside its absolute band, and is reported ``unresolved``, when the only cure
would push the other members away from their share. ``group_targets="absolute"`` keeps
the joint step alone. With a single pool the two modes are identical.

Limitations
-----------
* Per-asset boxes are exact only for uncorrelated assets (Liu 2004). With
  correlations the true no-trade region is not a box (Muthuraman & Kumar 2006).
* Transaction costs are not deducted from sale proceeds (gross transfer).

Full bibliography: ``docs/references.md``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from aquifer.engine.leland import (
    DEFAULT_TRACKING_AVERSION,
    effective_costs,
    impulse_band,
)
from aquifer.engine.waterfilling import (
    _as_vector,
    _validate,
    solve_capped_waterfilling,
    solve_grouped_waterfilling,
)

__all__ = [
    "Bands",
    "CollapsedBandError",
    "RebalanceConfig",
    "RebalancePlan",
    "TransferSolution",
    "compute_bands",
    "minimal_internal_transfer",
    "plan_rebalance",
]

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int64]

#: Tolerance on unit-sum constraints of weight vectors.
WEIGHT_SUM_TOL: Final[float] = 1e-9

#: Group label of a locked asset (never sold; only receives new cash).
LOCKED: Final[int] = -1

#: Absolute slack (weight units) when classifying a group as overflowing.
_GROUP_TOL: Final[float] = 1e-14

#: How the composition of a closed transfer group is judged (see :func:`minimal_internal_transfer`).
GroupTargets = Literal["scaled", "absolute"]


class CollapsedBandError(ValueError):
    """Some assets would get a zero-width no-trade band.

    This happens when an asset with :math:`0 < w^* < 1` has a zero effective
    one-way cost (:func:`~aquifer.engine.leland.effective_costs`) and there is no
    fixed cost. Any deviation, however small, then counts as a breach and
    triggers a trade. This is almost always a missing input rather than a real
    zero cost; see ``RebalanceConfig.allow_zero_bands``.

    Attributes:
        indices: Positions of the affected assets.
        labels: Names of the affected assets, when the caller knows them.
    """

    def __init__(self, indices: tuple[int, ...], labels: tuple[str, ...] = ()) -> None:
        self.indices = indices
        self.labels = labels
        which = f"assets {list(labels)}" if labels else f"assets at positions {list(indices)}"
        super().__init__(
            f"{which} have a zero effective trading cost, so "
            "their no-trade band collapses and any deviation triggers a trade. Set the "
            "asset's own cost (e.g. half the bid-ask spread of an ETF), "
            "RebalanceConfig.transfer_cost (e.g. the expected return lost while a fund "
            "transfer is out of the market) or RebalanceConfig.fixed_cost, or pass "
            "allow_zero_bands=True to accept collapsed bands."
        )


@dataclass(frozen=True, slots=True)
class RebalanceConfig:
    r"""User-configurable rebalancing policy.

    Attributes:
        allow_sales: If ``False``, only cash is used; breaches the cash cannot
            cure are reported as ``unresolved``.
        tracking_aversion: Leland's price of tracking-error variance
            :math:`\lambda > 0` (:math:`\lambda = \gamma/2` for a mean-variance
            investor; Leland uses 1 and 10 in his examples).
        fixed_cost: Fixed cost :math:`F \ge 0` per rebalancing event, in money.
            With :math:`F > 0` the inner target moves inside the band
            (:math:`\kappa < 1`) and the outer band widens. The effect depends on
            portfolio value.
        transfer_cost: Extra one-way cost per unit moved between assets of a
            transfer group. A Spanish fund transfer charges no commission but
            leaves the money out of the market for *d* business days; price it
            as the expected return lost, :math:`\mu \cdot d / 252` (about
            0.0005–0.001 for 3–5 days at 4–6 % a year). See KNOWN_ISSUES R22.
        buffer_ratio: Optional manual :math:`\kappa = u/U \in [0, 1]`. ``None``
            (default) derives it from the costs via
            :func:`~aquifer.engine.leland.impulse_band`.
        clip_min_ratio: Optional lower clip of the outer half-width relative to
            :math:`w^*`. Off by default (0); it has no basis in the literature.
        clip_max_ratio: Optional upper clip, relative to :math:`w^*`. Off by
            default (∞).
        breach_tol: A weight counts as breached only if it exceeds the band by
            more than this amount (guards against rounding noise).
        allow_zero_bands: If ``False`` (default), :func:`compute_bands` raises
            :class:`CollapsedBandError` when an asset with :math:`0 < w^* < 1`
            would get a zero-width band. Set it to ``True`` to accept that every
            deviation is traded.
        group_targets: ``"scaled"`` (default) judges the transfers inside a closed
            group against its targets scaled to the money the group holds;
            ``"absolute"`` against the plain targets, which can make transfers
            alternate direction month after month (KNOWN_ISSUES R24). See
            :func:`minimal_internal_transfer`.
    """

    allow_sales: bool = True
    tracking_aversion: float = DEFAULT_TRACKING_AVERSION
    fixed_cost: float = 0.0
    transfer_cost: float = 0.0
    buffer_ratio: float | None = None
    clip_min_ratio: float = 0.0
    clip_max_ratio: float = math.inf
    breach_tol: float = 1e-12
    allow_zero_bands: bool = False
    group_targets: GroupTargets = "scaled"

    def __post_init__(self) -> None:
        if self.buffer_ratio is not None and not 0.0 <= self.buffer_ratio <= 1.0:
            raise ValueError("buffer_ratio must be None or in [0, 1]")
        if not (math.isfinite(self.tracking_aversion) and self.tracking_aversion > 0.0):
            raise ValueError("tracking_aversion must be finite and > 0")
        for name in ("fixed_cost", "transfer_cost"):
            value = getattr(self, name)
            if not (math.isfinite(value) and value >= 0.0):
                raise ValueError(f"{name} must be finite and >= 0")
        if math.isnan(self.clip_max_ratio) or not (
            math.isfinite(self.clip_min_ratio)
            and 0.0 <= self.clip_min_ratio <= self.clip_max_ratio
        ):
            raise ValueError("requires 0 <= clip_min_ratio <= clip_max_ratio")
        if not (math.isfinite(self.breach_tol) and self.breach_tol >= 0.0):
            raise ValueError("breach_tol must be finite and >= 0")
        if self.group_targets not in ("scaled", "absolute"):
            raise ValueError("group_targets must be 'scaled' or 'absolute'")


@dataclass(frozen=True, slots=True)
class Bands:
    """Per-asset outer (no-trade) band and inner buffer, in weight units.

    ``delta`` is the outer half-width :math:`U` and ``kappa`` the ratio
    :math:`u/U` (1 = trade to the boundary, 0 = trade to the target).
    """

    lower: FloatArray
    upper: FloatArray
    inner_lower: FloatArray
    inner_upper: FloatArray
    delta: FloatArray
    kappa: FloatArray


@dataclass(frozen=True, slots=True)
class TransferSolution:
    r"""Result of :func:`minimal_internal_transfer` (weight units, :math:`V = 1`).

    Attributes:
        weights: Final weights :math:`x` (:math:`\sum x = 1`).
        trades: :math:`x - p` (positive = buy, negative = sell); sums to ``cash_fraction``.
        transit_volume: Total sold weight :math:`\sum (p - x)^+ = \max(S, B - c, 0)`.
        forced_sells: :math:`S`, sells implied by clipping to the boxes.
        forced_buys: :math:`B`, buys implied by clipping to the boxes.
        cash_fraction: :math:`c = C / V`.
        breached_high: Assets above their outer band before trading.
        breached_low: Assets below their outer band before trading.
        unresolved: Assets still outside their outer band after trading. This
            can only happen with locked assets, closed groups, or sales disabled.
        group_ids: Normalised group label per asset (``-1`` = locked).
    """

    weights: FloatArray
    trades: FloatArray
    transit_volume: float
    forced_sells: float
    forced_buys: float
    cash_fraction: float
    breached_high: BoolArray
    breached_low: BoolArray
    unresolved: BoolArray
    group_ids: IntArray


@dataclass(frozen=True, slots=True)
class RebalancePlan:
    r"""Full rebalancing decision, in money units unless stated otherwise.

    Attributes:
        pre_trade_weights: :math:`p = W / (W_{tot} + C)`, diluted by the inflow.
        bands: Bands used for the decision.
        breached_high: Assets above their outer band before trading.
        breached_low: Assets below their outer band before trading.
        buys: Purchases per asset (:math:`\ge 0`), funded by inflow and sales.
        sells: Sales per asset (:math:`\ge 0`).
        trades: ``buys - sells``; sums to the inflow :math:`C`.
        final_values: ``W + trades``; sums to :math:`W_{tot} + C`.
        transit_volume: Total amount sold (cash in transit), ``sum(sells)``.
        unresolved: Assets still outside their outer band. This can only happen
            with locked assets, closed groups, or sales disabled.
        sales_executed: ``True`` if any sale (in-group transfer) was made.
        group_ids: Normalised group label per asset (``-1`` = locked).
    """

    pre_trade_weights: FloatArray
    bands: Bands
    breached_high: BoolArray
    breached_low: BoolArray
    buys: FloatArray
    sells: FloatArray
    trades: FloatArray
    final_values: FloatArray
    transit_volume: float
    unresolved: BoolArray
    sales_executed: bool
    group_ids: IntArray


def compute_bands(
    weights_target: ArrayLike,
    costs: ArrayLike,
    config: RebalanceConfig | None = None,
    portfolio_value: float | None = None,
    group_ids: ArrayLike | None = None,
    band_scale: ArrayLike | None = None,
) -> Bands:
    r"""Outer bands :math:`w^* \pm U` and inner buffers :math:`w^* \pm u` for every asset.

    1. Effective one-way costs come from
       :func:`~aquifer.engine.leland.effective_costs`. They include the pro-rata
       counter-leg inside the asset's transfer group and ``transfer_cost``. Locked
       assets pay their own cost only.
    2. :math:`(U_i, u_i)` come from :func:`~aquifer.engine.leland.impulse_band`
       with :math:`f = F / \text{portfolio\_value}`. With :math:`F = 0` this is
       the proportional Leland band with :math:`u = U`.
       A band that collapses (zero effective cost, no fixed cost, :math:`0 < w^* < 1`)
       raises :class:`CollapsedBandError` unless ``allow_zero_bands`` is set.
    3. A manual ``buffer_ratio`` replaces :math:`u_i` by :math:`\kappa U_i`.
       An optional per-asset ``band_scale`` multiplies :math:`U_i`, keeping
       :math:`\kappa`. It has no basis in the cost model; it is a policy choice,
       e.g. a wider band for a trend-following crisis shield (``docs/SHIELD.md``).
    4. The optional clip rescales :math:`U_i`, keeping :math:`\kappa`. The bands
       are then projected onto :math:`[0, 1]`, with the inner buffer kept inside
       the outer band.

    Args:
        weights_target: Target weights :math:`w^*`.
        costs: One-way proportional transaction cost per asset.
        config: Policy parameters (defaults to :class:`RebalanceConfig`).
        portfolio_value: Total value :math:`V`; required when ``fixed_cost > 0``.
        group_ids: Integer transfer-group label per asset, with ``-1`` meaning
            locked. ``None`` puts every asset in one group.
        band_scale: Optional multiplier (> 0) of each asset's outer half-width.

    Raises:
        CollapsedBandError: A band collapses and ``allow_zero_bands`` is off.
    """
    cfg = config if config is not None else RebalanceConfig()
    w = _as_vector(weights_target, "weights_target")
    k = _as_vector(costs, "costs")
    gid = _normalize_group_ids(group_ids, w.size)
    if w.shape != k.shape:
        raise ValueError("weights_target and costs must have the same shape")
    if np.any(k < 0.0):
        raise ValueError("costs must be >= 0")
    if cfg.fixed_cost > 0.0:
        if portfolio_value is None or not portfolio_value > 0.0:
            raise ValueError("portfolio_value > 0 is required when fixed_cost > 0")
        f = cfg.fixed_cost / float(portfolio_value)
    else:
        f = 0.0

    k_eff = effective_costs(w, k, cfg.transfer_cost, gid)
    pairs = [
        impulse_band(float(wi), float(ki), cfg.tracking_aversion, f)
        for wi, ki in zip(w, k_eff, strict=True)
    ]
    outer = np.array([p[0] for p in pairs], dtype=np.float64)
    inner = np.array([p[1] for p in pairs], dtype=np.float64)
    if not cfg.allow_zero_bands:
        collapsed = np.flatnonzero((outer <= 0.0) & (w > 0.0) & (w < 1.0))
        if collapsed.size:
            raise CollapsedBandError(tuple(int(i) for i in collapsed))
    safe_outer = np.where(outer > 0.0, outer, 1.0)
    kappa = np.where(outer > 0.0, inner / safe_outer, 1.0)
    if cfg.buffer_ratio is not None:
        kappa = np.full(w.shape, cfg.buffer_ratio)
    if band_scale is not None:
        scale = _as_vector(band_scale, "band_scale")
        if scale.shape != w.shape or not np.all(scale > 0.0):
            raise ValueError("band_scale must be > 0 with the same shape as the weights")
        outer = outer * scale

    # inf·0 would be NaN for zero-target assets: an infinite ratio means "no ceiling".
    ceiling = np.full(w.shape, np.inf) if math.isinf(cfg.clip_max_ratio) else cfg.clip_max_ratio * w
    delta = np.clip(outer, cfg.clip_min_ratio * w, ceiling)
    delta = np.where(outer > 0.0, delta, 0.0)  # degenerate assets stay collapsed
    lower = np.maximum(0.0, w - delta)
    upper = np.minimum(1.0, w + delta)
    inner_lower = np.clip(w - kappa * delta, lower, upper)
    inner_upper = np.clip(w + kappa * delta, lower, upper)
    return Bands(lower, upper, inner_lower, inner_upper, delta, kappa)


def _require_sum(x: FloatArray, expected: float, name: str) -> None:
    total = math.fsum(x)
    if abs(total - expected) > WEIGHT_SUM_TOL:
        raise ValueError(f"sum({name})={total!r} must be {expected!r}")


def _check_band_shapes(bands: Bands, shape: tuple[int, ...]) -> None:
    for name in ("lower", "upper", "inner_lower", "inner_upper", "delta", "kappa"):
        if getattr(bands, name).shape != shape:
            raise ValueError(f"bands.{name} has shape incompatible with {shape}")


def _normalize_group_ids(group_ids: ArrayLike | None, n: int) -> IntArray:
    """Integer group label per asset; ``None`` means one group, negatives mean locked."""
    if group_ids is None:
        return np.zeros(n, dtype=np.int64)
    g = np.asarray(group_ids)
    if g.shape != (n,) or (n and not np.issubdtype(g.dtype, np.integer)):
        raise ValueError(f"group_ids must be integers with shape ({n},)")
    out: IntArray = np.where(g < 0, LOCKED, g).astype(np.int64)
    return out


def _components(group_ids: IntArray) -> tuple[IntArray, int]:
    """Dense component index ``0..m-1``: one per group, plus one per locked asset."""
    comp = np.empty(group_ids.size, dtype=np.int64)
    labels: dict[int, int] = {}
    m = 0
    for i, g in enumerate(group_ids.tolist()):
        if g == LOCKED:
            comp[i] = m
            m += 1
        else:
            if g not in labels:
                labels[g] = m
                m += 1
            comp[i] = labels[g]
    return comp, m


def _group_sums(values: FloatArray, comp: IntArray, m: int) -> FloatArray:
    sums = np.zeros(m)
    for k in range(m):
        sums[k] = math.fsum(values[comp == k])
    return sums


def _dense(comp: IntArray, mask: BoolArray) -> tuple[IntArray, IntArray]:
    """Relabel the components present in ``mask`` as ``0..m'-1``."""
    present = np.unique(comp[mask])
    lookup = {int(c): j for j, c in enumerate(present.tolist())}
    dense: IntArray = np.array([lookup[int(c)] for c in comp[mask]], dtype=np.int64)
    return dense, present


def _fund_hard_groups(
    *,
    inner_need: FloatArray,
    outer_need: FloatArray,
    proceeds: FloatArray,
    cash: float,
    sell_level: FloatArray,
    sell_slack: FloatArray,
    comp: IntArray,
) -> tuple[FloatArray, FloatArray]:
    r"""Case B2: share proceeds and cash that cannot lift every buyer to its inner buffer.

    Reaching the **outer** band comes first. In order:

    1. If the cash covers what the groups lack to reach the outer bands, every buyer
       gets at least its ``outer_need`` and the rest levels the inner shortfalls.
    2. Otherwise breached-high assets also sell from their inner buffer down to their
       outer band, but only for what the cash does not cover.
    3. If that is still not enough, the buyers' shortfalls are levelled without lifting
       anyone past its outer band while another one is outside.

    Args:
        inner_need: Distance of each buyer to its inner buffer (0 for other assets).
        outer_need: Distance of each buyer to its outer band (``<= inner_need``).
        proceeds: Money each component already raises internally.
        cash: New cash, to be spent in full.
        sell_level: Sellers' current weight minus target, used to level extra sales.
        sell_slack: Extra weight each seller can give up inside its outer band.
        comp: Dense component index per asset.

    Returns:
        ``(cut, add)``: extra sales and purchases per asset.
    """
    m = proceeds.size
    cut, add = np.zeros(comp.size), np.zeros(comp.size)
    need_g = _group_sums(outer_need, comp, m)
    short_g = np.maximum(need_g - proceeds, 0.0)
    sellable_g = np.minimum(short_g, _group_sums(sell_slack, comp, m))
    missing = math.fsum(short_g) - cash
    extra = min(missing, math.fsum(sellable_g))
    if extra > 0.0:
        sellers = sell_slack > 0.0
        dense, present = _dense(comp, sellers)
        cut[sellers], _, _ = solve_grouped_waterfilling(
            sell_level[sellers],
            extra,
            sell_slack[sellers],
            dense,
            group_upper=sellable_g[present],
        )
        proceeds = proceeds + _group_sums(cut, comp, m)

    if missing <= 0.0:  # every buyer reaches its outer band; level the rest
        base, caps = outer_need, inner_need - outer_need
        own_g = np.maximum(proceeds - need_g, 0.0)
        budget = math.fsum(proceeds) + cash - math.fsum(need_g)
    else:
        base, caps = np.zeros(comp.size), outer_need
        own_g = np.minimum(proceeds, need_g)
        budget = math.fsum(own_g) + cash
        # A group whose own proceeds exceed its outer needs levels the rest internally.
        for k in np.flatnonzero(proceeds > need_g).tolist():
            members = comp == k
            level, _ = solve_capped_waterfilling(
                (inner_need - outer_need)[members],
                float(proceeds[k] - need_g[k]),
                (inner_need - outer_need)[members],
            )
            add[members] += level

    buyers = inner_need > 0.0
    dense, present = _dense(comp, buyers)
    share, _, _ = solve_grouped_waterfilling(
        (inner_need - base)[buyers],
        max(budget, 0.0),
        caps[buyers],
        dense,
        group_lower=own_g[present],
    )
    add[buyers] += base[buyers] + share
    return cut, add


def _joint_weights(
    p: FloatArray,
    w_star: FloatArray,
    bands: Bands,
    c: float,
    allow_sales: bool,
    breach_tol: float,
    gid: IntArray,
) -> tuple[FloatArray, float, float]:
    """The joint step of :func:`minimal_internal_transfer` (inputs already validated).

    Returns the weights and the forced sells and buys implied by the boxes.
    """
    high = p > bands.upper + breach_tol
    low = p < bands.lower - breach_tol
    breached = high | low

    lo = np.where(breached, bands.inner_lower, np.minimum(bands.lower, p))
    hi = np.where(breached, bands.inner_upper, np.maximum(bands.upper, p))
    locked = (gid == LOCKED) | (not allow_sales)
    lo = np.where(locked, np.maximum(lo, p), lo)  # a locked asset never decreases
    hi = np.where(locked, np.maximum(hi, lo), hi)
    if not allow_sales:
        gid = np.full(p.size, LOCKED, dtype=np.int64)
    comp, m = _components(gid)
    y = np.clip(p, lo, hi)

    forced_sell = np.maximum(p - y, 0.0)
    forced_buy = np.maximum(y - p, 0.0)
    seller = forced_sell > 0.0
    buyer = forced_buy > 0.0
    room = np.where(seller, 0.0, hi - y)
    capacity = np.where(buyer, 0.0, y - lo)
    s_g = _group_sums(forced_sell, comp, m)
    b_g = _group_sums(forced_buy, comp, m)
    r_g = _group_sums(room, comp, m)
    k_g = _group_sums(capacity, comp, m)
    delta = b_g - s_g

    x = y.copy()

    # 1. Overflow: a closed group too heavy to keep its proceeds inside its boxes.
    # Every member starts at hi. The excess goes, in order, to the sellers up to their
    # outer bands (no extra sale), to the others up to theirs, and back to the sellers.
    outer_hi = np.maximum(hi, bands.upper)
    full = (delta < 0.0) & (-delta > r_g + _GROUP_TOL)
    for k in np.flatnonzero(full).tolist():
        members = comp == k
        x[members] = hi[members]
        excess = float(-delta[k] - r_g[k])
        sel, others = members & seller, members & ~seller
        for mask, top in ((sel, outer_hi), (others, outer_hi), (sel, np.maximum(p, outer_hi))):
            if not mask.any():
                continue
            slack = (top - x)[mask]
            step = min(excess, math.fsum(slack))
            add, _ = solve_capped_waterfilling((w_star - x)[mask], step, slack)
            x[mask] += add
            excess -= step
    active = ~full

    surplus = np.where(active & (delta < 0.0), -delta, 0.0)
    deficit = np.where(active & (delta > 0.0), delta, 0.0)
    hard = np.maximum(deficit - k_g, 0.0)
    total_deficit = math.fsum(deficit)
    in_active = active[comp]

    if c >= total_deficit and in_active.any():
        # A: cash pays every deficit; the rest of the cash and each group's own
        # proceeds are spread toward w*, with surplus groups keeping their proceeds.
        dense, present = _dense(comp, in_active)
        add, _, _ = solve_grouped_waterfilling(
            (w_star - y)[in_active],
            math.fsum(surplus) + (c - total_deficit),
            room[in_active],
            dense,
            group_lower=surplus[present],
        )
        x[in_active] += add
    elif c < total_deficit:
        # Surplus groups absorb their own proceeds internally.
        for k in np.flatnonzero(surplus > 0.0).tolist():
            members = comp == k
            add, _ = solve_capped_waterfilling(
                (w_star - y)[members], float(surplus[k]), room[members]
            )
            x[members] += add
        in_deficit = (deficit > 0.0)[comp]
        if c >= math.fsum(hard):
            # B1: cash reduces internal sales; deficit groups sell non-buyers.
            dense, present = _dense(comp, in_deficit)
            cut, _, _ = solve_grouped_waterfilling(
                (y - w_star)[in_deficit],
                total_deficit - c,
                capacity[in_deficit],
                dense,
                group_upper=np.minimum(deficit, k_g)[present],
            )
            x[in_deficit] -= cut
        else:
            # B2: soft deficits self-fund; hard groups sell everything they can and
            # receive all the cash, and their buyers' shortfalls are levelled.
            soft = (deficit > 0.0) & (hard == 0.0)
            for k in np.flatnonzero(soft).tolist():
                members = comp == k
                cut, _ = solve_capped_waterfilling(
                    (y - w_star)[members], float(deficit[k]), capacity[members]
                )
                x[members] -= cut
            in_hard = (hard > 0.0)[comp]
            x[in_hard & ~buyer] = lo[in_hard & ~buyer]
            # Sellers may go below their inner buffer, down to the outer band.
            slack = np.where(seller & in_hard, np.maximum(lo - bands.lower, 0.0), 0.0)
            cut, add = _fund_hard_groups(
                inner_need=np.where(in_hard, forced_buy, 0.0),
                outer_need=np.where(in_hard & buyer, np.maximum(bands.lower - p, 0.0), 0.0),
                proceeds=np.where(hard > 0.0, s_g + k_g, 0.0),
                cash=c,
                sell_level=lo - w_star,
                sell_slack=slack,
                comp=comp,
            )
            x -= cut
            x[in_hard & buyer] = (p + add)[in_hard & buyer]

    return x, math.fsum(forced_sell), math.fsum(forced_buy)


def _rescale_groups(
    p: FloatArray,
    x: FloatArray,
    w_star: FloatArray,
    bands: Bands,
    breach_tol: float,
    gid: IntArray,
) -> FloatArray:
    r"""Re-decide each closed group's composition against its scaled targets (R24).

    For a group :math:`G` with total :math:`X_G` after the joint step, this solves the
    single-pool problem in shares of :math:`X_G`. The current weights are
    :math:`p_i / X_G`, the cash is :math:`(X_G - p_G) / X_G`, the targets are
    :math:`w_i^* / w_G^*`, and the bands have half-widths :math:`U_i / X_G` with the
    same :math:`\kappa_i`. Totals of every component are unchanged.
    """
    comp, m = _components(gid)
    if m <= 1:
        return x  # a single pool: the joint step is already this problem
    out = x.copy()
    for label in np.unique(gid[gid != LOCKED]).tolist():
        members = gid == label
        if int(members.sum()) < 2:
            continue
        total = math.fsum(x[members])
        target = math.fsum(w_star[members])
        if total <= 0.0 or target <= 0.0:
            continue
        q = p[members] / total
        cash = min(max(1.0 - math.fsum(q), 0.0), 1.0)
        q = q * (1.0 - cash) / math.fsum(q) if math.fsum(q) > 0.0 else q
        t = w_star[members] / target
        delta = bands.delta[members] / total
        kappa = bands.kappa[members]
        lower = np.maximum(0.0, t - delta)
        upper = np.minimum(1.0, t + delta)
        sub = Bands(
            lower,
            upper,
            np.clip(t - kappa * delta, lower, upper),
            np.clip(t + kappa * delta, lower, upper),
            delta,
            kappa,
        )
        shares, _, _ = _joint_weights(
            q, t, sub, cash, True, breach_tol, np.zeros(int(members.sum()), dtype=np.int64)
        )
        out[members] = shares * total
    return out


def minimal_internal_transfer(
    current_weights: ArrayLike,
    weights_target: ArrayLike,
    bands: Bands,
    cash_fraction: float = 0.0,
    allow_sales: bool = True,
    breach_tol: float = 1e-12,
    group_ids: ArrayLike | None = None,
    group_targets: GroupTargets = "scaled",
) -> TransferSolution:
    r"""Joint minimum-transit trade within closed transfer groups.

    The cash goes first to breaches that no transfer can repair. Transfers stay
    inside each group, and sales are made only for what the cash cannot cover.
    See the module documentation, *Formulation* and *Closed transfer groups*,
    for the cases and the optimality argument.

    With ``group_targets="scaled"`` (default) and more than one component, a second
    step re-decides the composition of every closed group with two or more members.
    The group keeps the total the joint step gave it, and its members are judged
    against :math:`w_i^* \cdot X_G / w_G^*`, their targets scaled to that total,
    with the same band half-widths. Transfers cannot change a group's total, so
    judging members against unscaled targets that no longer fit makes transfers
    alternate direction (KNOWN_ISSUES R24). See *Scaled group targets* in the
    module documentation.

    Args:
        current_weights: Pre-trade weights :math:`p \ge 0` relative to
            :math:`V = W_{tot} + C`, so :math:`\sum p = 1 - c`.
        weights_target: Target weights :math:`w^*` (:math:`\sum w^* = 1`).
        bands: Output of :func:`compute_bands` for ``weights_target``.
        cash_fraction: :math:`c = C/V \in [0, 1]`, uninvested cash to deploy.
        allow_sales: If ``False``, no asset is sold (every asset behaves as locked).
        breach_tol: Tolerance for breach detection.
        group_ids: Integer transfer-group label per asset, with ``-1`` meaning
            locked. ``None`` puts every asset in a single group.
        group_targets: ``"scaled"`` or ``"absolute"`` (the joint step alone).

    Returns:
        :class:`TransferSolution`.

    Complexity:
        :math:`O(n \log n)` with one group; :math:`O(n^2)` in the grouped
        waterfilling otherwise.
    """
    p = _as_vector(current_weights, "current_weights")
    w_star = _as_vector(weights_target, "weights_target")
    if p.shape != w_star.shape:
        raise ValueError("current_weights and weights_target differ in shape")
    if np.any(p < 0.0) or np.any(w_star < 0.0):
        raise ValueError("weights must be non-negative")
    c = float(cash_fraction)
    if not 0.0 <= c <= 1.0:
        raise ValueError("cash_fraction must be in [0, 1]")
    _require_sum(w_star, 1.0, "weights_target")
    _require_sum(p, 1.0 - c, "current_weights")
    _check_band_shapes(bands, w_star.shape)
    gid = _normalize_group_ids(group_ids, p.size)
    if group_targets not in ("scaled", "absolute"):
        raise ValueError("group_targets must be 'scaled' or 'absolute'")

    x, forced_sell, forced_buy = _joint_weights(p, w_star, bands, c, allow_sales, breach_tol, gid)
    if group_targets == "scaled" and allow_sales:
        x = _rescale_groups(p, x, w_star, bands, breach_tol, gid)

    high = p > bands.upper + breach_tol
    low = p < bands.lower - breach_tol

    trades = x - p
    unresolved = (x > bands.upper + breach_tol) | (x < bands.lower - breach_tol)
    return TransferSolution(
        weights=x,
        trades=trades,
        transit_volume=math.fsum(np.maximum(-trades, 0.0)),
        forced_sells=forced_sell,
        forced_buys=forced_buy,
        cash_fraction=c,
        breached_high=high,
        breached_low=low,
        unresolved=unresolved,
        group_ids=_normalize_group_ids(group_ids, p.size),
    )


def plan_rebalance(
    weights_target: ArrayLike,
    current_values: ArrayLike,
    cash_inflow: float,
    costs: ArrayLike,
    config: RebalanceConfig | None = None,
    group_ids: ArrayLike | None = None,
    band_scale: ArrayLike | None = None,
) -> RebalancePlan:
    r"""Joint rebalancing decision: deploy the inflow and repair bands in one step.

    Args:
        weights_target: Target weights :math:`w^*` with :math:`\sum w^* = 1`.
        current_values: Current market values :math:`W_i \ge 0`.
        cash_inflow: Cash inflow :math:`C \ge 0` (may be 0).
        costs: One-way proportional transaction cost per asset.
        config: Policy parameters (defaults to :class:`RebalanceConfig`).
        group_ids: Integer transfer-group label per asset, with ``-1`` meaning
            locked (never sold; only receives cash). ``None`` puts every asset in
            one group. Money never leaves a group.
        band_scale: Optional per-asset multiplier of the band width (see
            :func:`compute_bands`).

    Returns:
        :class:`RebalancePlan`. Invariants: ``sum(trades) == C`` and
        ``sum(final_values) == W_tot + C`` (to rounding). With a single group and
        sales allowed, ``transit_volume`` equals the lower bound
        :math:`\max(S, B - c, 0)\cdot V` and every final weight lies inside its
        outer band. Otherwise ``unresolved`` marks only unavoidable breaches.

    Raises:
        ValueError: Invalid inputs, :math:`\sum w^* \ne 1`, or an empty
            portfolio with no inflow (weights undefined).
    """
    cfg = config if config is not None else RebalanceConfig()
    w, v, c = _validate(weights_target, current_values, cash_inflow)
    _require_sum(w, 1.0, "weights_target")

    total = math.fsum(v) + c
    if total <= 0.0:
        raise ValueError("portfolio is empty and there is no inflow: weights are undefined")
    gid = _normalize_group_ids(group_ids, w.size)
    bands = compute_bands(
        w, costs, cfg, portfolio_value=total, group_ids=gid, band_scale=band_scale
    )
    p = v / total
    sol = minimal_internal_transfer(
        p,
        w,
        bands,
        cash_fraction=c / total,
        allow_sales=cfg.allow_sales,
        breach_tol=cfg.breach_tol,
        group_ids=gid,
        group_targets=cfg.group_targets,
    )

    # Scale the weight trades (exactly 0 for untouched assets, so no rounding noise
    # leaks into them) and liquidate exactly where the final weight is 0.
    trades = np.where(sol.weights == 0.0, -v, sol.trades * total)
    residual = c - math.fsum(trades)
    if residual != 0.0:
        # Absorb the rounding residual in the largest genuine trade.
        traded = (trades != 0.0) & (sol.weights > 0.0)
        pool = np.where(traded, np.abs(trades), -np.inf) if traded.any() else sol.weights
        trades[int(np.argmax(pool))] += residual
    locked = (gid == LOCKED) | (not cfg.allow_sales)
    trades = np.where(locked, np.maximum(trades, 0.0), trades)  # sub-ulp: they never sell
    final = v + trades
    buys = np.maximum(trades, 0.0)
    sells = np.maximum(-trades, 0.0)
    transit = math.fsum(sells)
    return RebalancePlan(
        pre_trade_weights=p,
        bands=bands,
        breached_high=sol.breached_high,
        breached_low=sol.breached_low,
        buys=buys,
        sells=sells,
        trades=trades,
        final_values=final,
        transit_volume=transit,
        unresolved=sol.unresolved,
        sales_executed=transit > 0.0,
        group_ids=gid,
    )
