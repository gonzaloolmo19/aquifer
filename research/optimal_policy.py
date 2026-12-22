"""How far is the engine from the exact optimum with several correlated funds?

Backs a table of ``docs/RESEARCH.md``. Needs only numpy and aquifer; about 40 seconds on 12 cores::

    OMP_NUM_THREADS=1 PYTHONPATH=src python research/optimal_policy.py [NODES]

Altarovici, Reppen & Soner (2017) solve the problem with fixed and proportional costs and
correlated assets as an ergodic control problem on a grid. This does the same for three funds, in
monthly steps and with an optional contribution: relative value iteration over the two free
weight deviations finds the best policy of all, whatever its shape, for the engine's own objective

    lambda e'Ve per year + k per EUR transferred + F per rebalancing.

Deviations follow the usual small-gap diffusion: ``de_i = w_i (r_i - r'w)``. The engine
(``plan_rebalance``) is evaluated on the same grid with the same operators, so both share the
discretisation error. The optimum may also pick the engine's own move, so it is never worse.
"""

from __future__ import annotations

import math
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from numpy.typing import NDArray

from aquifer.engine.rebalance import RebalanceConfig, plan_rebalance

Array = NDArray[np.float64]

AVERSION, TRANSFER_COST, WEALTH, MONTH = 1.5, 0.0008, 50_000.0, 1.0 / 12.0
MARKETS = {
    "world 50, emerging 20, bonds 30": (
        [0.5, 0.2, 0.3], [0.16, 0.20, 0.05], [[1, 0.75, 0.1], [0.75, 1, 0.1], [0.1, 0.1, 1]]),
    "world 50, small 30, emerging 20": (
        [0.5, 0.3, 0.2], [0.16, 0.20, 0.20], [[1, 0.85, 0.75], [0.85, 1, 0.7], [0.75, 0.7, 1]]),
}
FIXED, INFLOWS = (0.0, 2.0), (0.0, 0.0025, 0.005)
NODES = int(sys.argv[1]) if len(sys.argv) > 1 else 51


def solve(case: tuple[str, float, float]) -> tuple[float, float, float, float]:
    """``(engine, optimum, months with a transfer: engine, optimum)``; losses in bp per year."""
    name, fixed, inflow = case
    target, vol, corr = (np.array(a, dtype=float) for a in MARKETS[name])
    v = np.outer(vol, vol) * corr
    spin = np.diag(target) @ (np.eye(3) - np.outer(np.ones(3), target))
    noise = (spin @ v @ spin.T * MONTH)[:2, :2]
    # The grid covers 5 half-widths of the engine's proportional band, at least.
    span = max(0.06, 6.0 * math.sqrt(noise.diagonal().max()))
    axis = np.linspace(-span, span, NODES)
    step = axis[1] - axis[0]
    grid = np.stack(np.meshgrid(axis, axis, indexing="ij"), -1).reshape(-1, 2)
    full = np.column_stack([grid, -grid.sum(axis=1)])
    assert (target + full).min() > 0.0
    before = (target + full) / (1.0 + inflow)       # weights once the cash is counted, unplaced
    running = AVERSION * np.einsum("ij,jk,ik->i", full, v, full) * MONTH

    def weights(points: Array) -> tuple[NDArray[np.int64], Array]:
        """Bilinear interpolation: four nodes and their weights for each point."""
        at = np.clip((points + span) / step, 0.0, NODES - 1.000001)
        low = at.astype(np.int64)
        f = at - low
        nodes, share = [], []
        for a in (0, 1):
            for b in (0, 1):
                nodes.append((low[..., 0] + a) * NODES + low[..., 1] + b)
                share.append(np.where(a, f[..., 0], 1 - f[..., 0])
                             * np.where(b, f[..., 1], 1 - f[..., 1]))
        return np.stack(nodes, -1), np.stack(share, -1)

    x, p = np.polynomial.hermite_e.hermegauss(7)
    p = p / p.sum()
    shocks = np.stack(np.meshgrid(x, x, indexing="ij"), -1).reshape(-1, 2)
    shocks = shocks @ np.linalg.cholesky(noise).T
    chance = np.outer(p, p).ravel()
    ahead, ahead_share = weights(grid[:, None, :] + shocks[None, :, :])
    ahead_share = ahead_share * chance[None, :, None]

    def sold(after: Array) -> Array:
        return np.asarray(np.maximum(before[:, None, :] - after, 0.0).sum(axis=-1))

    def price(amount: Array) -> Array:
        return TRANSFER_COST * amount + fixed / WEALTH * (amount > 1e-9)

    # What can be done at each node: go to any node, only place the cash, or do as the engine.
    jump = price(sold((target + full)[None, :, :])).astype(np.float32)
    parts = np.array([(a, b, 6 - a - b) for a in range(7) for b in range(7 - a)]) / 6.0
    place = before[:, None, :] + inflow / (1.0 + inflow) * parts[None, :, :]
    config = RebalanceConfig(tracking_aversion=AVERSION, transfer_cost=TRANSFER_COST,
                             fixed_cost=fixed)
    engine = np.array([
        plan_rebalance(target, (target + e) * WEALTH, inflow * WEALTH, np.zeros(3),
                       config).final_values
        for e in full]) / (WEALTH * (1.0 + inflow))
    own = np.concatenate([place, engine[:, None, :]], axis=1)
    own_cost = price(sold(own))
    own_at, own_share = weights((own - target)[..., :2])

    def loss(best: bool) -> tuple[float, float]:
        value = np.zeros(len(grid))
        gain = math.nan
        for _ in range(4000):
            later = running + (value[ahead] * ahead_share).sum(axis=(1, 2))
            mine = own_cost + (later[own_at] * own_share).sum(axis=-1)
            if best:
                low = np.minimum(mine.min(axis=1), (jump + later.astype(np.float32)).min(axis=1))
            else:
                low = mine[:, -1]
            change = low - value
            value, gain = low - low[len(low) // 2], float(change.max() + change.min()) / 2.0
            if change.max() - change.min() < 2e-10:
                break
        # How often a transfer happens: the stationary distribution under the final policy.
        if best:
            far = (jump + later.astype(np.float32))
            go, near = far.argmin(axis=1), mine.argmin(axis=1)
            stays = mine.min(axis=1) <= far.min(axis=1) + 1e-12
            rows = np.arange(len(grid))
            to = np.where(stays[:, None], own_at[rows, near], go[:, None])
            to_share = np.where(stays[:, None], own_share[rows, near], np.array([[1.0, 0, 0, 0]]))
            moves = np.where(stays, own_cost[rows, near], far[rows, go] - later[go]) > 1e-9
        else:
            to, to_share, moves = own_at[:, -1], own_share[:, -1], own_cost[:, -1] > 1e-9
        mass = np.full(len(grid), 1.0 / len(grid))
        for _ in range(1500):
            put = np.bincount(to.ravel(), (mass[:, None] * to_share).ravel(), len(grid))
            mass = np.bincount(ahead.ravel(), (put[:, None, None] * ahead_share).ravel(), len(grid))
        return gain * 12.0 * 1e4, float(mass[moves].sum()) * 12.0

    (engine_loss, engine_moves), (best_loss, best_moves) = loss(False), loss(True)
    return engine_loss, best_loss, engine_moves, best_moves


def main() -> None:
    cases = [(m, f, c) for m in MARKETS for f in FIXED for c in INFLOWS]
    with ProcessPoolExecutor(12) as pool:
        results = list(pool.map(solve, cases))
    print("Loss in bp per year; transfers in months per year")
    print(f"{'portfolio':34}{'fixed':>6}{'inflow':>8}{'engine':>9}{'optimum':>9}{'gap':>8}"
          f"{'transfers':>16}")
    for (name, fixed, inflow), (e, b, em, bm) in zip(cases, results):
        print(f"{name:34}{fixed:6.0f}{inflow:8.2%}{e:9.3f}{b:9.3f}{e - b:8.3f}{em:9.2f}{bm:7.2f}")


if __name__ == "__main__":
    main()
