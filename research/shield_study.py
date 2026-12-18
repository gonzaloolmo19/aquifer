r"""Should a trend-following crisis shield get a wider band, a trend gate, or nothing special?

Backs the numbers quoted in ``docs/SHIELD.md``. Needs numpy, aquifer and the data written by
``research/fetch_shield_data.py``::

    python research/fetch_shield_data.py
    PYTHONPATH=src python research/shield_study.py

Portfolio (the author's plan, 2026-12-18): a world equity index fund, two factor ETFs (small
cap value and momentum) that are never sold, and a trend-following fund (the shield) that can
transfer tax-free to and from the world fund.

Data: monthly USD returns, 1990-11 to 2026-05.
- Kenneth French developed-market series stand in for the world fund and the two ETFs.
- AQR's TSMOM factor (Moskowitz, Ooi & Pedersen 2012) stands in for the trend fund. It is
  gross of fees, so a yearly drag is subtracted: by default enough to bring its full-sample
  excess Sharpe ratio to about 0.4, near what managed-futures funds earned after fees.

Two experiments:
1. The historical path, once.
2. 1000 paths of 20 years from a stationary block bootstrap (Politis & Romano 1994) with mean
   block length 24 months. It keeps the cross-correlations and most of the trend persistence.
   Every policy sees the same paths, so the differences are paired.

Execution: a decision at each month end. A transfer leaves the money out of the market for
4 of the next 21 business days, earning the risk-free rate. The contribution is invested
immediately.

Metrics:
- final wealth;
- time-weighted CAGR;
- maximum drawdown of the time-weighted index;
- the engine's own objective, i.e. tracking-error loss λ·(x−w)'Σ(x−w) in bp per year, with Σ
  the full-sample covariance;
- months with a transfer per year.
"""

from __future__ import annotations

import csv
import math
import sys
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from aquifer.engine.rebalance import (
    Bands,
    RebalanceConfig,
    compute_bands,
    minimal_internal_transfer,
)

FloatArray = NDArray[np.float64]
DATA: Final = Path(__file__).resolve().parent / "data" / "shield_returns.csv"

NAMES: Final = ("world fund", "small cap value ETF", "momentum ETF", "trend fund")
WORLD, SCV, MOM, TREND = range(4)
GROUPS: Final = np.array([0, -1, -1, 0])
COSTS: Final = np.array([0.0, 0.0005, 0.0005, 0.0])  # ETFs: half spread; funds: none
TRANSFER_COST: Final = 0.0008
FIXED_COST: Final = 2.0
AVERSION: Final = 1.5
OUT_OF_MARKET: Final = 4.0 / 21.0  # share of a month a transfer spends in transit
BLOCK: Final = 24
PATHS: Final = 1000
YEARS: Final = 20
SEED: Final = 7


@dataclass(frozen=True)
class Setup:
    """One experiment: targets, start, contributions and the trend fund's fee drag."""

    target: FloatArray = field(default_factory=lambda: np.array([0.55, 0.15, 0.15, 0.15]))
    start: float = 50_000.0
    monthly: float = 500.0
    drag: float = 0.072  # per year, subtracted from the gross TSMOM return


def load() -> tuple[list[str], FloatArray, FloatArray]:
    """Months, risk-free rate and gross excess returns ``[world, scv, mom, tsmom]``."""
    if not DATA.exists():
        sys.exit(f"{DATA} not found: run research/fetch_shield_data.py first")
    months: list[str] = []
    rows: list[list[float]] = []
    with DATA.open() as fh:
        for rec in csv.DictReader(fh):
            months.append(rec["month"])
            rows.append([float(rec[k]) for k in ("rf", "world", "scv", "mom", "tsmom")])
    data = np.array(rows)
    return months, data[:, 0], data[:, 1:]


def asset_returns(rf: FloatArray, raw: FloatArray, drag: float) -> FloatArray:
    """Monthly total returns of the four assets; the trend fund pays ``drag`` a year."""
    out = raw.copy()
    out[:, TREND] = rf + raw[:, TREND] - drag / 12.0
    return out


# --------------------------------------------------------------------------- policies

#: A policy maps (values, cash, month, return history, rf history, setup) to new values.
Policy = Callable[[FloatArray, float, int, FloatArray, FloatArray, Setup], FloatArray]


def _engine(
    values: FloatArray,
    cash: float,
    setup: Setup,
    *,
    allow_sales: bool = True,
    fixed_cost: float = FIXED_COST,
    shield_width: float = 1.0,
    all_width: float = 1.0,
) -> FloatArray:
    """The aquifer decision, with optional band multipliers (shield only, or every asset)."""
    total = float(values.sum()) + cash
    cfg = RebalanceConfig(
        allow_sales=allow_sales,
        tracking_aversion=AVERSION,
        fixed_cost=fixed_cost,
        transfer_cost=TRANSFER_COST,
    )
    bands = compute_bands(setup.target, COSTS, cfg, portfolio_value=total, group_ids=GROUPS)
    if shield_width != 1.0 or all_width != 1.0:
        bands = _widen(bands, setup.target, shield_width, all_width)
    sol = minimal_internal_transfer(
        values / total, setup.target, bands, cash_fraction=cash / total,
        allow_sales=allow_sales, group_ids=GROUPS,
    )
    out: FloatArray = sol.weights * total
    return out


def _engine_rescaled(
    values: FloatArray,
    cash: float,
    setup: Setup,
    *,
    allow_sales: bool = True,
    shield_width: float = 1.0,
    all_width: float = 1.0,
    fixed_cost: float = FIXED_COST,
) -> FloatArray:
    """Candidate fix for transfer ping-pong (KNOWN_ISSUES R24), in two stages.

    1. Place the cash with the engine and no sales, against the real targets.
    2. Decide the transfers inside the fund group with the group's targets scaled to the money
       it actually holds. The locked ETFs keep their weights as targets, since transfers
       cannot change them. The funds are then judged on their split, not on a group-wide
       shortfall that no transfer can repair.
    """
    placed = _engine(values, cash, setup, allow_sales=False)
    if not allow_sales:
        return placed
    total = float(placed.sum())
    x = placed / total
    funds = GROUPS >= 0
    w = setup.target.copy()
    w[~funds] = x[~funds]
    w[funds] = setup.target[funds] * x[funds].sum() / setup.target[funds].sum()
    scaled = Setup(target=w, start=setup.start, monthly=setup.monthly, drag=setup.drag)
    return _engine(placed, 0.0, scaled, shield_width=shield_width, all_width=all_width,
                   fixed_cost=fixed_cost)


def _widen(bands: Bands, w: FloatArray, shield: float, every: float) -> Bands:
    scale = np.full(w.size, every)
    scale[TREND] *= shield
    delta = bands.delta * scale
    lower = np.maximum(0.0, w - delta)
    upper = np.minimum(1.0, w + delta)
    inner_lower = np.clip(w - bands.kappa * delta, lower, upper)
    inner_upper = np.clip(w + bands.kappa * delta, lower, upper)
    return Bands(lower, upper, inner_lower, inner_upper, delta, bands.kappa)


def aquifer(**kwargs: float | bool) -> Policy:
    def step(v: FloatArray, c: float, t: int, hist: FloatArray, rf: FloatArray, s: Setup) -> FloatArray:
        return _engine(v, c, s, **kwargs)  # type: ignore[arg-type]

    return step


def rescaled(**kwargs: float) -> Policy:
    def step(v: FloatArray, c: float, t: int, hist: FloatArray, rf: FloatArray, s: Setup) -> FloatArray:
        return _engine_rescaled(v, c, s, **kwargs)  # type: ignore[arg-type]

    return step


def trend_gate(
    lookback: int = 12, cap: float = 2.0, shield_width: float = 1.0, fixed: bool = False
) -> Policy:
    """Strategic rebalancing (Rattray et al. 2020): no transfer while equity trends down.

    The signal is the world fund's total return over the last ``lookback`` months, known at
    the decision date. While it is negative, sales are off and only the contribution is
    placed, except when the shield exceeds ``cap`` times its target (a safety valve).
    """

    def step(v: FloatArray, c: float, t: int, hist: FloatArray, rf: FloatArray, s: Setup) -> FloatArray:
        down = t + 1 >= lookback and float(np.prod(1.0 + hist[t + 1 - lookback:t + 1, WORLD])) < 1.0
        weight = v[TREND] / (v.sum() + c)
        blocked = down and weight <= cap * s.target[TREND]
        if fixed:
            return _engine_rescaled(v, c, s, allow_sales=not blocked, shield_width=shield_width)
        return _engine(v, c, s, allow_sales=not blocked, shield_width=shield_width)

    return step


def covariance_aware(horizon: float, window: int = 60) -> Policy:
    r"""One-period mean-variance transfer with transaction costs (Dybvig & Pezzo 2019).

    The cash is placed by the engine without sales. Then one transfer ``t`` (weight moved from
    the trend fund to the world fund; negative is the reverse) minimises

        horizon * λ (x(t) - w)' Σ (x(t) - w) + k |t| + f 1[t != 0],

    with Σ the sample covariance of the last ``window`` months (at least 24). This is closed
    form: soft-thresholding, then a check against the fixed cost. ``horizon`` is how long a
    deviation is expected to last, in years; it is tuned, not derived.
    """

    def step(v: FloatArray, c: float, t: int, hist: FloatArray, rf: FloatArray, s: Setup) -> FloatArray:
        if t < 24:
            return _engine(v, c, s)
        x0 = _engine(v, c, s, allow_sales=False)
        total = float(x0.sum())
        x = x0 / total
        sigma = np.cov(hist[max(0, t + 1 - window):t + 1].T) * 12.0
        e = np.zeros(4)
        e[WORLD], e[TREND] = 1.0, -1.0
        a = horizon * AVERSION * float(e @ sigma @ e)
        b = 2.0 * horizon * AVERSION * float(e @ sigma @ (x - s.target))
        k = 2.0 * TRANSFER_COST  # the transfer's cost per unit of weight moved, both legs
        if b < -k:
            move = (-b - k) / (2.0 * a)
        elif b > k:
            move = (-b + k) / (2.0 * a)
        else:
            return x0
        move = float(np.clip(move, -x[WORLD], x[TREND]))
        gain = -(a * move * move + b * move) - k * abs(move)
        if gain <= FIXED_COST / total:
            return x0
        out: FloatArray = (x + move * e) * total
        return out

    return step


def yearly_to_target() -> Policy:
    """Contribution by waterfilling; each December the two funds go back to their targets."""

    def step(v: FloatArray, c: float, t: int, hist: FloatArray, rf: FloatArray, s: Setup) -> FloatArray:
        x = _engine(v, c, s, allow_sales=False)
        if t % 12 == 11:
            pool = x[WORLD] + x[TREND]
            share = s.target[TREND] / (s.target[WORLD] + s.target[TREND])
            x[TREND], x[WORLD] = pool * share, pool * (1.0 - share)
        return x

    return step


POLICIES: Final[dict[str, Policy]] = {
    "contributions only, never transfer": aquifer(allow_sales=False),
    "aquifer as is today (ping-pong)": aquifer(),
    "aquifer fixed (R24)": rescaled(),
    "fixed, no fixed cost": rescaled(fixed_cost=0.0),
    "fixed, shield band x1.5": rescaled(shield_width=1.5),
    "fixed, shield band x2": rescaled(shield_width=2.0),
    "fixed, shield band x3": rescaled(shield_width=3.0),
    "fixed, every band x2": rescaled(all_width=2.0),
    "fixed + trend gate 12m": trend_gate(fixed=True),
    "fixed + trend gate 6m": trend_gate(lookback=6, fixed=True),
    "fixed + gate 12m + shield x2": trend_gate(shield_width=2.0, fixed=True),
    "covariance-aware, horizon 0.5y": covariance_aware(0.5),
    "covariance-aware, horizon 1y": covariance_aware(1.0),
    "covariance-aware, horizon 2y": covariance_aware(2.0),
    "yearly back to target": yearly_to_target(),
}
BASELINE: Final = "aquifer fixed (R24)"


# ------------------------------------------------------------------------- simulation


@dataclass(frozen=True)
class Outcome:
    final: float
    cagr: float
    max_drawdown: float
    loss_bp: float
    transfers_per_year: float
    episode: dict[str, float]


def run(policy: Policy, r: FloatArray, rf: FloatArray, setup: Setup, sigma: FloatArray,
        months: list[str] | None = None) -> Outcome:
    """Simulate one path of monthly returns ``r`` (rows: months)."""
    v = setup.start * setup.target
    transit = np.zeros(4)
    index = [1.0]
    loss = 0.0
    transfer_months = 0
    for t in range(r.shape[0]):
        before = float(v.sum())
        v = v * (1.0 + r[t]) - transit * OUT_OF_MARKET * (r[t] - rf[t])
        index.append(index[-1] * float(v.sum()) / before)
        x = _engine_policy(policy, v, setup.monthly, t, r, rf, setup)
        sold = np.maximum(v - x, 0.0)
        sold[sold < 1e-6 * x.sum()] = 0.0
        sales = float(sold.sum())
        if sales > 0.0:
            transfer_months += 1
            bought = np.maximum(x - v, 0.0) * (GROUPS >= 0)
            transit = sales * bought / bought.sum() if bought.sum() > 0 else np.zeros(4)
        else:
            transit = np.zeros(4)
        gap = x / x.sum() - setup.target
        loss += AVERSION * float(gap @ sigma @ gap)
        v = x
    ix = np.array(index)
    years = r.shape[0] / 12.0
    peak = np.maximum.accumulate(ix)
    episode: dict[str, float] = {}
    if months is not None:
        for label, (a, b) in EPISODES.items():
            if a in months and b in months:
                i, j = months.index(a), months.index(b)
                episode[label] = ix[j + 1] / ix[i] - 1.0
    return Outcome(
        final=float(v.sum()),
        cagr=float(ix[-1] ** (1.0 / years) - 1.0),
        max_drawdown=float((1.0 - ix / peak).max()),
        loss_bp=loss / r.shape[0] * 1e4,
        transfers_per_year=transfer_months / years,
        episode=episode,
    )


def _engine_policy(policy: Policy, v: FloatArray, c: float, t: int, r: FloatArray,
                   rf: FloatArray, setup: Setup) -> FloatArray:
    return policy(v, c, t, r, rf, setup)


EPISODES: Final = {
    "2000-02 dot-com": ("200009", "200302"),
    "2007-09 financial crisis": ("200711", "200902"),
    "2020 covid (Feb-Dec)": ("202002", "202012"),
    "2022 inflation (Jan-Sep)": ("202201", "202209"),
}


def bootstrap_paths(n_months: int, rng: np.random.Generator) -> NDArray[np.int64]:
    """Indices of a stationary bootstrap (Politis & Romano 1994), mean block ``BLOCK``."""
    out = np.empty((PATHS, YEARS * 12), dtype=np.int64)
    for p in range(PATHS):
        i = int(rng.integers(n_months))
        for t in range(YEARS * 12):
            if t > 0 and rng.random() < 1.0 / BLOCK:
                i = int(rng.integers(n_months))
            elif t > 0:
                i = (i + 1) % n_months
            out[p, t] = i
    return out


def _job(args: tuple[str, str, Setup, NDArray[np.int64]]) -> tuple[str, str, list[Outcome]]:
    label, name, setup, idx = args
    months, rf, raw = load()
    r = asset_returns(rf, raw, setup.drag)
    sigma = np.cov(r.T) * 12.0
    return label, name, [run(POLICIES[name], r[i], rf[i], setup, sigma) for i in idx]


SETUPS: Final = {
    "base: 15 % shield, 500 EUR/month on 50k, drag 7.2 %": Setup(),
    "no contributions, 100k": Setup(start=100_000.0, monthly=0.0),
    "optimistic trend fund (drag 4 %)": Setup(drag=0.04),
    "pessimistic trend fund (drag 10 %)": Setup(drag=0.10),
    "10 % shield (60/15/15/10)": Setup(target=np.array([0.60, 0.15, 0.15, 0.10])),
}


def main() -> None:
    months, rf, raw = load()
    print(f"Data: {len(months)} months, {months[0]} to {months[-1]}")
    base = Setup()
    r = asset_returns(rf, raw, base.drag)
    sigma = np.cov(r.T) * 12.0
    excess = r[:, TREND] - rf
    print(f"Trend fund after drag: excess return {excess.mean() * 12:.1%}/yr, Sharpe "
          f"{excess.mean() / excess.std(ddof=1) * math.sqrt(12):.2f}, "
          f"correlation with world {np.corrcoef(r[:, WORLD], r[:, TREND])[0, 1]:.2f}")

    print("\n== Historical path (1990-11 to 2026-05), base setup")
    head = f"{'policy':<36}{'final':>11}{'CAGR':>7}{'maxDD':>7}{'loss bp':>9}{'tr/yr':>7}"
    head += "".join(f"{k[:12]:>14}" for k in EPISODES)
    print(head)
    for name, policy in POLICIES.items():
        o = run(policy, r, rf, base, sigma, months)
        cells = "".join(f"{o.episode.get(k, math.nan):>14.1%}" for k in EPISODES)
        print(f"{name:<36}{o.final:>11,.0f}{o.cagr:>7.2%}{o.max_drawdown:>7.1%}"
              f"{o.loss_bp:>9.2f}{o.transfers_per_year:>7.2f}{cells}")

    if "--history-only" in sys.argv:
        return
    rng = np.random.default_rng(SEED)
    idx = bootstrap_paths(len(months), rng)
    chunks = np.array_split(idx, 16)
    jobs = [(label, name, setup, chunk) for label, setup in SETUPS.items()
            for name in POLICIES for chunk in chunks]
    results: dict[tuple[str, str], list[Outcome]] = {}
    with ProcessPoolExecutor() as pool:
        for label, name, outs in pool.map(_job, jobs):
            results.setdefault((label, name), []).extend(outs)

    for label in SETUPS:
        print(f"\n== Bootstrap, {PATHS} paths x {YEARS} years: {label}")
        print(f"{'policy':<36}{'Δfinal %':>9}{'P(better)':>10}{'ΔCAGR bp':>9}{'ΔmaxDD pp':>10}"
              f"{'maxDD p50':>10}{'loss bp':>9}{'tr/yr':>7}")
        ref = results[(label, BASELINE)]
        for name in POLICIES:
            outs = results[(label, name)]
            d_final = np.array([o.final / b.final - 1.0 for o, b in zip(outs, ref)])
            d_cagr = np.array([o.cagr - b.cagr for o, b in zip(outs, ref)])
            d_dd = np.array([o.max_drawdown - b.max_drawdown for o, b in zip(outs, ref)])
            print(f"{name:<36}{d_final.mean():>9.2%}{(d_final > 1e-9).mean():>10.0%}"
                  f"{d_cagr.mean() * 1e4:>9.1f}{d_dd.mean() * 100:>10.2f}"
                  f"{np.median([o.max_drawdown for o in outs]):>10.1%}"
                  f"{np.mean([o.loss_bp for o in outs]):>9.2f}"
                  f"{np.mean([o.transfers_per_year for o in outs]):>7.2f}")


if __name__ == "__main__":
    main()
