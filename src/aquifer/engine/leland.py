r"""Leland no-trade bands (proportional costs) and inner/outer bands (fixed + proportional).

Model (Leland 1999/2000, RPF-290)
--------------------------------
An investor holds **exogenous** target weights :math:`w^*` and minimises the
discounted sum of a tracking-error loss and trading costs, eqs. (4)–(5):

.. math::

    dC = \lambda\,(w - w^*)^\top V (w - w^*)\,d\tau + k^\top |\delta w| ,

where :math:`\lambda` is the price of tracking-error variance (:math:`\lambda = \gamma/2`
for a mean-variance investor, footnote 7) and :math:`k_i` is the one-way cost per
unit traded. The weights follow eq. (3):
:math:`E[dw_i\,dw_j] = q_{ij} w_i w_j\,d\tau` with
:math:`q_{ij} = \sigma_i\sigma_j\rho_{ij} - \sigma_{iW} - \sigma_{jW} + \sigma_W^2`.
Hence :math:`q_{ii}` is the variance of asset *i* **relative to the portfolio**.
When a weight leaves the no-trade region it is traded back to the nearest
boundary. Leland solves the band numerically: N = 1 by an ODE with super-contact
conditions, N ≥ 2 by a quasi-optimal method. He gives no closed form.

Proportional-cost band (small-cost asymptotics)
-----------------------------------------------
For small costs the half-width has the Whalley–Wilmott / Janeček–Shreve structure
:math:`\Delta = (3 k s^2 / (4A))^{1/3}`. Here :math:`s^2` is the variance rate of
the weight and :math:`A` the loss per squared deviation. In Leland's variables:

.. math::

    \Delta_i = \left(\frac{3\,k_i\,q_{ii}\,w_i^{*2}}{4\,\lambda\,v_i}\right)^{1/3},

with :math:`v_i` the return variance of a unit deviation in asset *i*, given what
absorbs it. It reduces exactly to the published single-asset results:

* Guasoni & Muhle-Karbe (2013), eq. (3.26), equivalently Janeček & Shreve (2004):
  :math:`(3/(4\gamma)\,\pi^2(1-\pi)^2\,\varepsilon)^{1/3}` with
  :math:`\varepsilon = 2k` the relative bid-ask spread;
* Muhle-Karbe, Reppen & Soner (2017), eq. (4.15) and Sec. 5.1:
  :math:`(3k/(2\gamma)\,\pi^2(1-\pi)^2)^{1/3}`;

both with :math:`\lambda = \gamma/2`.

**Fully invested portfolio.** If the deviation is absorbed pro rata by the other
assets, then :math:`R_i - R_W = (1-w_i)(R_i - R_{rest})` and
:math:`q_{ii} = (1-w_i)^2 v_i`, so **the volatility cancels**:

.. math::

    \Delta_i = \left(\frac{3\,k_i\,w_i^{*2}(1-w_i^*)^2}{4\lambda}\right)^{1/3}.

Accuracy against Leland's exact Table I (:math:`w^* = .6`, :math:`\sigma^2 = .04`),
comparing average half-widths:

=========  ======  ======  ======  ======  ======
k/λ        0.001   0.005   0.01    0.05    0.1
error      −1.2 %  −1.6 %  −3.1 %  −10.5 % −17.3 %
=========  ======  ======  ======  ======  ======

The asymptotic band is first-order symmetric. Leland's exact band is slightly
skewed by the drift (0.038 below / 0.033 above at k = .001).

Fixed + proportional costs (inner/outer band)
---------------------------------------------
With a fixed cost F per rebalancing event the optimal policy has an outer
boundary U (when to trade) and an inner target u (where to trade to). Leland
notes this structure in §XI(b), citing Dixit (1991), but does not solve it.
``impulse_band`` solves it under the same small-cost approximation. The deviation
is a driftless Brownian motion with variance rate :math:`s^2` and running loss
:math:`A x^2`. When :math:`|x|` hits U it jumps to :math:`\pm u`. Renewal-reward
with the exit identities :math:`E[\tau] = (U^2-u^2)/s^2` and
:math:`E[\int x^2 dt] = (U^4-u^4)/(6 s^2)` gives the long-run average cost

.. math::

    g(u, U) = A\,\frac{U^2+u^2}{6} + s^2\,\frac{f + k\,(U-u)}{U^2-u^2},
    \qquad f = F/W .

Only :math:`\theta = s^2/A = w^{*2}(1-w^*)^2/\lambda` enters, so σ cancels again.
With :math:`D = U-u` and :math:`S = U+u` the first-order conditions are
:math:`D^3 S = 6\theta f` and :math:`S^3 = 6\theta(f/D + k)`. They collapse to the
strictly increasing equation

.. math::

    f D^8 + k D^9 = 36\,\theta^2 f^3 ,

which has a unique root. Its limits reproduce published results exactly:

* :math:`F = 0`: :math:`u = U` (trade to the boundary) and the proportional band above;
* :math:`k = 0`: :math:`u = 0` (trade to the target) and
  :math:`U^4 = 6\theta f = (12/\gamma)\,w^2(1-w)^2 F/W`, i.e. Altarovici,
  Muhle-Karbe & Soner (2015), eq. (2.5).

**Optimality.** Under this approximation the band is the exact optimum among all
policies. Dai & Yao (2011, Theorems 5.2 and 5.3) prove that a control band is optimal
for a Brownian motion with convex holding cost and fixed plus proportional adjustment
costs. With :math:`g(x) = bx - 2x^3/(3\theta)`, their conditions
:math:`g(U) = g(u) = k` and :math:`\int_u^U (g - k)\,dx = f` are the first-order
conditions above. What stays approximate is the small-cost reduction itself: no drift
and a constant variance rate.

References: ``docs/references.md``.
"""

from __future__ import annotations

import math
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray

__all__ = [
    "asymptotic_ratio",
    "calculate_leland_band",
    "effective_costs",
    "impulse_band",
    "leland_halfwidth",
    "proportional_halfwidths",
]

FloatArray = NDArray[np.float64]

#: Default price of tracking-error variance (λ = γ/2 with γ = 3).
DEFAULT_TRACKING_AVERSION: Final[float] = 1.5

_BISECTION_STEPS: Final[int] = 200


def _require_finite(value: float, name: str) -> float:
    x = float(value)
    if not math.isfinite(x):
        raise ValueError(f"{name} must be finite; got {value!r}")
    return x


def _require_positive(value: float, name: str) -> float:
    x = _require_finite(value, name)
    if x <= 0.0:
        raise ValueError(f"{name} must be > 0")
    return x


def _require_non_negative(value: float, name: str) -> float:
    x = _require_finite(value, name)
    if x < 0.0:
        raise ValueError(f"{name} must be >= 0")
    return x


def leland_halfwidth(
    w_target: float,
    cost: float,
    tracking_aversion: float,
    relative_variance: float,
    deviation_variance: float,
) -> float:
    r"""General small-cost half-width :math:`(3 k q w^2 / (4 \lambda v))^{1/3}`.

    Args:
        w_target: Target weight :math:`w^*`.
        cost: One-way proportional cost :math:`k \ge 0` of the correcting trade.
        tracking_aversion: Price of tracking-error variance :math:`\lambda > 0`.
        relative_variance: :math:`q_{ii} = \mathrm{Var}(R_i - R_W)` (Leland eq. 3).
        deviation_variance: :math:`v_i > 0`, return variance of a unit deviation,
            e.g. :math:`\sigma_i^2` when a riskless asset absorbs it (Leland's
            setting) or :math:`q_{ii}/(1-w_i)^2` when the rest of a fully invested
            portfolio absorbs it pro rata.

    Returns:
        :math:`\Delta \ge 0`. Returns 0 if :math:`w^* \notin (0, 1)` or :math:`k = 0`.
    """
    w = _require_finite(w_target, "w_target")
    k = _require_non_negative(cost, "cost")
    lam = _require_positive(tracking_aversion, "tracking_aversion")
    q = _require_non_negative(relative_variance, "relative_variance")
    v = _require_positive(deviation_variance, "deviation_variance")
    if not 0.0 < w < 1.0 or k == 0.0:
        return 0.0
    return math.cbrt(3.0 * k * q * w * w / (4.0 * lam * v))


def proportional_halfwidths(
    weights_target: ArrayLike, costs: ArrayLike, tracking_aversion: float
) -> FloatArray:
    r"""Fully invested half-widths :math:`(3 k_i w_i^2 (1-w_i)^2 / (4\lambda))^{1/3}`.

    The result is vectorised. It is zero where :math:`w_i \notin (0, 1)` or
    :math:`k_i = 0`.
    """
    w = np.asarray(weights_target, dtype=np.float64)
    k = np.asarray(costs, dtype=np.float64)
    lam = _require_positive(tracking_aversion, "tracking_aversion")
    if w.shape != k.shape:
        raise ValueError("weights_target and costs must have the same shape")
    if not (np.all(np.isfinite(w)) and np.all(np.isfinite(k))) or np.any(k < 0.0):
        raise ValueError("weights must be finite and costs finite and >= 0")
    inside = (w > 0.0) & (w < 1.0)
    core = np.where(inside, 3.0 * k * (w * (1.0 - w)) ** 2 / (4.0 * lam), 0.0)
    out: FloatArray = np.cbrt(core)
    return out


def impulse_band(
    w_target: float,
    cost: float,
    tracking_aversion: float,
    fixed_cost_ratio: float = 0.0,
) -> tuple[float, float]:
    r"""Outer boundary U and inner target u under fixed + proportional costs.

    Solves :math:`f D^8 + k D^9 = 36\theta^2 f^3`, with
    :math:`\theta = w^2(1-w)^2/\lambda`, by bisection. It then returns
    :math:`U = (S+D)/2` and :math:`u = (S-D)/2`, where :math:`S = 6\theta f/D^3`.
    See the module documentation for the derivation and the limits.

    Args:
        w_target: Target weight :math:`w^*`.
        cost: One-way proportional cost :math:`k \ge 0` of the correcting trade.
        tracking_aversion: :math:`\lambda > 0`.
        fixed_cost_ratio: :math:`f = F/W \ge 0`, the fixed cost per rebalancing
            event relative to portfolio value.

    Returns:
        ``(outer, inner)`` half-widths with :math:`0 \le u \le U`. When the fixed
        cost is zero, :math:`u = U` (trade to the boundary). When the proportional
        cost is zero, :math:`u = 0` (trade to the target). Both are 0 if
        :math:`w^* \notin (0, 1)` or there is no cost at all.
    """
    w = _require_finite(w_target, "w_target")
    k = _require_non_negative(cost, "cost")
    lam = _require_positive(tracking_aversion, "tracking_aversion")
    f = _require_non_negative(fixed_cost_ratio, "fixed_cost_ratio")
    if not 0.0 < w < 1.0 or (k == 0.0 and f == 0.0):
        return (0.0, 0.0)
    theta = (w * (1.0 - w)) ** 2 / lam
    if f == 0.0:
        outer = math.cbrt(0.75 * k * theta)
        return (outer, outer)
    if k == 0.0:
        outer = (6.0 * theta * f) ** 0.25
        return (outer, 0.0)

    target = 36.0 * theta * theta * f**3
    lo, hi = 0.0, (36.0 * theta * theta * f * f) ** 0.125  # f·hi^8 alone reaches target
    for _ in range(_BISECTION_STEPS):
        mid = 0.5 * (lo + hi)
        if f * mid**8 + k * mid**9 < target:
            lo = mid
        else:
            hi = mid
    d = 0.5 * (lo + hi)
    s = 6.0 * theta * f / d**3
    outer = 0.5 * (s + d)
    inner = max(0.0, 0.5 * (s - d))
    return (outer, min(inner, outer))


def effective_costs(
    weights_target: ArrayLike,
    costs: ArrayLike,
    transfer_cost: float = 0.0,
    group_ids: ArrayLike | None = None,
) -> FloatArray:
    r"""One-way cost of a rebalancing trade in a fully invested portfolio.

    For an asset in a transfer group G with at least one other member:

    .. math::

        k_i^{eff} = k_i + \frac{\sum_{j \in G,\, j \ne i} w_j k_j}
                              {\sum_{j \in G,\, j \ne i} w_j} + c_{transfer}.

    Unlike Leland's setting, there is no free cash leg. Moving weight into or out
    of asset *i* requires the opposite trade in the other members of its group,
    assumed pro rata. ``transfer_cost`` adds a per-unit cost of moving money
    between assets, e.g. the opportunity cost of days out of the market during a
    transfer.

    A **locked** asset (``group_id < 0``) or the only member of its group is
    never transferred. It is only bought with new cash, so it pays its own
    :math:`k_i` and nothing else.

    Args:
        weights_target: Target weights :math:`w^*`.
        costs: One-way proportional cost per asset.
        transfer_cost: Extra per-unit cost of an in-group transfer.
        group_ids: Integer group label per asset, with ``-1`` meaning locked.
            ``None`` puts every asset in one group.
    """
    w = np.asarray(weights_target, dtype=np.float64)
    k = np.asarray(costs, dtype=np.float64)
    t = _require_non_negative(transfer_cost, "transfer_cost")
    if w.shape != k.shape:
        raise ValueError("weights_target and costs must have the same shape")
    if np.any(k < 0.0) or not np.all(np.isfinite(k)):
        raise ValueError("costs must be finite and >= 0")
    gid = np.zeros(w.shape, dtype=np.int64) if group_ids is None else np.asarray(group_ids)
    if gid.shape != w.shape or not np.issubdtype(gid.dtype, np.integer):
        raise ValueError("group_ids must be integers with the same shape as the weights")

    out: FloatArray = k.copy()
    for label in np.unique(gid[gid >= 0]):
        idx = np.flatnonzero(gid == label)
        if idx.size < 2:
            continue
        wg, kg = w[idx], k[idx]
        others_w = math.fsum(wg) - wg
        others_wk = math.fsum(wg * kg) - wg * kg
        safe = np.where(others_w > 0.0, others_w, 1.0)
        counter_leg = np.where(others_w > 0.0, others_wk / safe, 0.0)
        out[idx] = kg + counter_leg + t
    return out


def asymptotic_ratio(costs: ArrayLike, tracking_aversion: float) -> FloatArray:
    r"""Validity diagnostic :math:`k/\lambda` of the small-cost asymptotics.

    Leland's bands depend only on this ratio. Against his exact Table I the
    asymptotic half-width errs by about −1 % at 0.001, −3 % at 0.01, −10 % at 0.05
    and −17 % at 0.1, always on the narrow side.
    """
    lam = _require_positive(tracking_aversion, "tracking_aversion")
    out: FloatArray = np.asarray(costs, dtype=np.float64) / lam
    return out


def calculate_leland_band(
    w_target: float,
    friction: float,
    tracking_aversion: float = DEFAULT_TRACKING_AVERSION,
    clip_min_ratio: float = 0.0,
    clip_max_ratio: float = math.inf,
) -> tuple[float, float, float]:
    r"""Proportional-cost no-trade band :math:`[w^* - \Delta,\ w^* + \Delta]`.

    Uses the fully invested half-width
    :math:`\Delta = (3k\,w^{*2}(1-w^*)^2/(4\lambda))^{1/3}`, with ``friction`` taken
    as the effective one-way cost :math:`k` (see :func:`effective_costs`). The
    optional safety clip :math:`[r_{min} w^*, r_{max} w^*]` is **off by default**:
    it has no basis in the literature. The bounds are projected onto
    :math:`[0, 1]`.

    Degenerate cases return the collapsed band ``(w*, w*, 0.0)``: these are
    :math:`w^* \notin (0, 1)` and :math:`k = 0`.

    Returns:
        ``(lower_bound, upper_bound, delta)``.

    Raises:
        ValueError: Non-finite arguments, :math:`k < 0`, :math:`\lambda \le 0`, or
            clip ratios outside :math:`0 \le r_{min} \le r_{max}`.
    """
    w = _require_finite(w_target, "w_target")
    k = _require_non_negative(friction, "friction")
    lam = _require_positive(tracking_aversion, "tracking_aversion")
    r_min = _require_finite(clip_min_ratio, "clip_min_ratio")
    r_max = float(clip_max_ratio)
    if math.isnan(r_max) or not 0.0 <= r_min <= r_max:
        raise ValueError("requires 0 <= clip_min_ratio <= clip_max_ratio")
    if not 0.0 < w < 1.0 or k == 0.0:
        return (w, w, 0.0)
    raw = math.cbrt(3.0 * k * (w * (1.0 - w)) ** 2 / (4.0 * lam))
    delta = min(max(raw, r_min * w), r_max * w)
    return (max(0.0, w - delta), min(1.0, w + delta), delta)
