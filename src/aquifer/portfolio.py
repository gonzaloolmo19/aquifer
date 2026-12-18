r"""Portfolio domain model: named assets, transfer groups and executable orders.

This is a thin, typed layer over :mod:`aquifer.engine`. It turns named assets
into the engine's arrays and turns the engine's plan back into per-asset report
lines and **executable orders**. It performs no I/O.

Transfer groups
---------------
Each :class:`Asset` has a ``transfer_group``:

* Assets with the **same label** can move money between each other. A typical
  case is Spanish mutual funds, whose transfers ("traspasos") defer
  capital-gains tax (art. 94.1.a LIRPF). Money **never leaves its group**, so
  rebalancing never realises a taxable sale.
* ``None`` marks a **locked** asset, e.g. a listed ETF, which cannot be
  transferred tax-free (excluded since Ley 11/2021). It is never sold and only
  receives new cash.
* The default label ``"default"`` puts everything in one group, i.e. the plain
  single-pool behaviour.

Orders
------
:meth:`Portfolio.rebalance` returns a :class:`RebalanceReport` whose ``orders``
are what an investor executes. There are two kinds:

* ``"transfer"``: source → target within one group (a traspaso);
* ``"contribution"``: new cash → target.

Inside each group, sellers and buyers are paired greedily, largest first. This
gives at most #sellers + #buyers − 1 transfers. Buyers' remaining amounts, and
every purchase of a locked asset, are contributions.

Example::

    portfolio = Portfolio.of(
        Asset("FUND_A", 0.4, 46_000.0, transfer_group="funds"),
        Asset("FUND_B", 0.3, 26_000.0, transfer_group="funds"),
        Asset("ETF_X", 0.3, 28_000.0, transfer_group=None),
    )
    report = portfolio.rebalance(cash_inflow=1_000.0)
    print(report.summary())
    portfolio = portfolio.apply(report)
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from typing import Final, Literal

import numpy as np
from numpy.typing import NDArray

from aquifer.engine.rebalance import (
    LOCKED,
    CollapsedBandError,
    RebalanceConfig,
    RebalancePlan,
    plan_rebalance,
)

__all__ = [
    "DEFAULT_GROUP",
    "Asset",
    "AssetLine",
    "Order",
    "Portfolio",
    "RebalanceReport",
]

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

#: Group label shared by every asset unless told otherwise (single-pool behaviour).
DEFAULT_GROUP: Final[str] = "default"

#: Tolerance on the sum of target weights.
_TARGET_SUM_TOL: Final[float] = 1e-9

#: Relative size below which order amounts are treated as rounding dust.
_DUST: Final[float] = 1e-9

Status = Literal["ok", "breached_high", "breached_low"]
OrderKind = Literal["transfer", "contribution"]


def _finite_non_negative(value: float | str, name: str) -> float:
    x = float(value)
    if not (math.isfinite(x) and x >= 0.0):
        raise ValueError(f"{name} must be finite and >= 0; got {value!r}")
    return x


@dataclass(frozen=True, slots=True)
class Asset:
    """One holding.

    Attributes:
        id: Unique key, e.g. an ISIN or ticker.
        target_weight: Strategic weight :math:`w^* \\in [0, 1]`.
        value: Current market value (money).
        cost: One-way proportional cost of trading this asset itself: commission
            plus half the bid-ask spread. For a listed ETF bought without
            commission, use half its quoted spread (e.g. 0.0005 for a 0.10 %
            spread). For a Spanish mutual fund, usually 0: the days out of the
            market during a transfer go in ``RebalanceConfig.transfer_cost``.
        transfer_group: Label of its closed transfer group; ``None`` = locked.
        name: Optional human-readable name.
        band_multiplier: Multiplier (> 0) of the asset's band width; 1 keeps the
            cost-based band. See ``docs/SHIELD.md`` for when a wider band helps.

    Numeric fields accept anything ``float()`` accepts, such as strings read from
    a CSV, and are stored as ``float``.
    """

    id: str
    target_weight: float
    value: float = 0.0
    cost: float = 0.0
    transfer_group: str | None = DEFAULT_GROUP
    name: str = ""
    band_multiplier: float = 1.0

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("asset id must be a non-empty string")
        weight = _finite_non_negative(self.target_weight, "target_weight")
        if weight > 1.0:
            raise ValueError("target_weight must be <= 1")
        # Store the converted floats, so numeric strings (e.g. from a CSV) work later.
        object.__setattr__(self, "target_weight", weight)
        object.__setattr__(self, "value", _finite_non_negative(self.value, "value"))
        object.__setattr__(self, "cost", _finite_non_negative(self.cost, "cost"))
        multiplier = _finite_non_negative(self.band_multiplier, "band_multiplier")
        if multiplier <= 0.0:
            raise ValueError("band_multiplier must be > 0")
        object.__setattr__(self, "band_multiplier", multiplier)
        if self.transfer_group is not None and (
            not isinstance(self.transfer_group, str) or not self.transfer_group
        ):
            raise ValueError("transfer_group must be a non-empty string or None")

    @property
    def locked(self) -> bool:
        """``True`` if the asset is never sold (only receives new cash)."""
        return self.transfer_group is None


@dataclass(frozen=True, slots=True)
class Order:
    """An executable instruction.

    Attributes:
        kind: ``"transfer"`` (in-group traspaso) or ``"contribution"`` (new cash).
        target: Receiving asset id.
        amount: Money moved (> 0).
        source: Sending asset id for transfers; ``None`` for contributions.
    """

    kind: OrderKind
    target: str
    amount: float
    source: str | None = None


@dataclass(frozen=True, slots=True)
class AssetLine:
    """Per-asset view of a rebalancing decision (money and weight units).

    ``weight`` is the current weight :math:`W_i / W_{tot}`. ``pre_trade_weight``
    is :math:`W_i / (W_{tot} + C)`, already diluted by the inflow. ``status`` and
    the band check use the latter (see :mod:`aquifer.engine.rebalance`).
    """

    id: str
    name: str
    transfer_group: str | None
    value: float
    target_weight: float
    weight: float
    pre_trade_weight: float
    lower_band: float
    upper_band: float
    status: Status
    buy: float
    sell: float
    final_value: float
    final_weight: float
    unresolved: bool


@dataclass(frozen=True, slots=True)
class RebalanceReport:
    """Result of :meth:`Portfolio.rebalance`.

    Attributes:
        cash_inflow: New cash deployed.
        lines: One :class:`AssetLine` per asset, in portfolio order.
        orders: Executable :class:`Order` list (transfers first, then contributions).
        plan: The raw engine :class:`~aquifer.engine.rebalance.RebalancePlan`.
    """

    cash_inflow: float
    lines: tuple[AssetLine, ...]
    orders: tuple[Order, ...]
    plan: RebalancePlan

    @property
    def transit_volume(self) -> float:
        """Total amount transferred out of assets (money out of the market)."""
        return self.plan.transit_volume

    @property
    def unresolved_ids(self) -> tuple[str, ...]:
        """Assets still outside their band (locked assets or closed groups)."""
        return tuple(line.id for line in self.lines if line.unresolved)

    @property
    def transfers(self) -> tuple[Order, ...]:
        return tuple(o for o in self.orders if o.kind == "transfer")

    @property
    def contributions(self) -> tuple[Order, ...]:
        return tuple(o for o in self.orders if o.kind == "contribution")

    def line(self, asset_id: str) -> AssetLine:
        for line in self.lines:
            if line.id == asset_id:
                return line
        raise KeyError(asset_id)

    def summary(self) -> str:
        """Plain-text table of lines and orders (no I/O)."""
        head = (
            f"{'Asset':<14}{'Group':<10}{'Value':>12}{'Target':>8}{'Weight':>8}{'Diluted':>9}"
            f"{'Band':>17}  {'Status':<14}{'Buy':>11}{'Sell':>11}{'Final':>8}"
        )
        rows = [head, "-" * len(head)]
        for ln in self.lines:
            band = f"[{ln.lower_band:6.1%},{ln.upper_band:6.1%}]"
            flag = ln.status + ("*" if ln.unresolved else "")
            rows.append(
                f"{ln.id:<14.14}{(ln.transfer_group or 'locked'):<10.10}{ln.value:>12,.2f}"
                f"{ln.target_weight:>8.1%}{ln.weight:>8.1%}{ln.pre_trade_weight:>9.1%}"
                f"{band:>17}  {flag:<14}"
                f"{ln.buy:>11,.2f}{ln.sell:>11,.2f}{ln.final_weight:>8.1%}"
            )
        rows.append("")
        rows.append("Orders:" if self.orders else "Orders: none")
        for o in self.orders:
            if o.kind == "transfer":
                rows.append(f"  transfer      {o.amount:>12,.2f}  {o.source} -> {o.target}")
            else:
                rows.append(f"  contribution  {o.amount:>12,.2f}  cash -> {o.target}")
        unresolved = ", ".join(self.unresolved_ids) or "none"
        rows.append("")
        rows.append("Diluted: weight with the inflow in the total; Status compares it to Band.")
        rows.append(
            f"Cash inflow: {self.cash_inflow:,.2f}   Transit volume: {self.transit_volume:,.2f}"
            f"   Unresolved (*): {unresolved}"
        )
        return "\n".join(rows)


@dataclass(frozen=True, slots=True)
class Portfolio:
    """Immutable collection of :class:`Asset` with rebalancing helpers."""

    assets: tuple[Asset, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.assets, tuple):
            object.__setattr__(self, "assets", tuple(self.assets))
        if not self.assets:
            raise ValueError("a portfolio needs at least one asset")
        if not all(isinstance(a, Asset) for a in self.assets):
            raise TypeError("assets must be Asset instances")
        ids = [a.id for a in self.assets]
        if len(set(ids)) != len(ids):
            raise ValueError("asset ids must be unique")
        total = math.fsum(a.target_weight for a in self.assets)
        if abs(total - 1.0) > _TARGET_SUM_TOL:
            raise ValueError(f"target weights must sum to 1; got {total!r}")

    @classmethod
    def of(cls, *assets: Asset) -> Portfolio:
        return cls(tuple(assets))

    @classmethod
    def from_assets(cls, assets: Iterable[Asset]) -> Portfolio:
        return cls(tuple(assets))

    # ------------------------------------------------------------------ views
    def __len__(self) -> int:
        return len(self.assets)

    def __iter__(self) -> Iterator[Asset]:
        return iter(self.assets)

    def __getitem__(self, asset_id: str) -> Asset:
        for asset in self.assets:
            if asset.id == asset_id:
                return asset
        raise KeyError(asset_id)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(a.id for a in self.assets)

    @property
    def targets(self) -> FloatArray:
        return np.array([a.target_weight for a in self.assets], dtype=np.float64)

    @property
    def values(self) -> FloatArray:
        return np.array([a.value for a in self.assets], dtype=np.float64)

    @property
    def costs(self) -> FloatArray:
        return np.array([a.cost for a in self.assets], dtype=np.float64)

    @property
    def band_multipliers(self) -> FloatArray:
        return np.array([a.band_multiplier for a in self.assets], dtype=np.float64)

    @property
    def group_ids(self) -> IntArray:
        """Engine labels: groups numbered by first appearance, locked = ``-1``."""
        labels: dict[str, int] = {}
        out = np.empty(len(self.assets), dtype=np.int64)
        for i, asset in enumerate(self.assets):
            if asset.transfer_group is None:
                out[i] = LOCKED
            else:
                out[i] = labels.setdefault(asset.transfer_group, len(labels))
        return out

    @property
    def total_value(self) -> float:
        return math.fsum(a.value for a in self.assets)

    @property
    def weights(self) -> FloatArray:
        """Current weights (all zero for an empty portfolio)."""
        total = self.total_value
        values = self.values
        return values / total if total > 0.0 else np.zeros_like(values)

    # ---------------------------------------------------------------- updates
    def with_values(self, values: Mapping[str, float]) -> Portfolio:
        """Return a copy with the given market values (unknown ids raise ``KeyError``)."""
        self._check_ids(values)
        return Portfolio(
            tuple(
                replace(a, value=float(values[a.id])) if a.id in values else a
                for a in self.assets
            )
        )

    def with_targets(self, targets: Mapping[str, float]) -> Portfolio:
        """Return a copy with new target weights (they must still sum to 1)."""
        self._check_ids(targets)
        return Portfolio(
            tuple(
                replace(a, target_weight=float(targets[a.id])) if a.id in targets else a
                for a in self.assets
            )
        )

    def _check_ids(self, updates: Mapping[str, float]) -> None:
        unknown = set(updates) - set(self.ids)
        if unknown:
            raise KeyError(f"unknown asset ids: {sorted(unknown)}")

    # ------------------------------------------------------------- rebalance
    def rebalance(
        self, cash_inflow: float = 0.0, config: RebalanceConfig | None = None
    ) -> RebalanceReport:
        """Plan the joint inflow + in-group transfer decision (see :mod:`aquifer.engine`).

        Raises:
            CollapsedBandError: An asset has a zero effective cost and no fixed cost,
                so its band would collapse (see ``RebalanceConfig.allow_zero_bands``).
        """
        c = _finite_non_negative(cash_inflow, "cash_inflow")
        try:
            plan = plan_rebalance(
                self.targets,
                self.values,
                c,
                self.costs,
                config,
                group_ids=self.group_ids,
                band_scale=self.band_multipliers,
            )
        except CollapsedBandError as err:
            labels = tuple(self.ids[i] for i in err.indices)
            raise CollapsedBandError(err.indices, labels) from None
        total = self.total_value
        final_total = math.fsum(plan.final_values)
        lines = []
        for i, asset in enumerate(self.assets):
            status: Status = (
                "breached_high"
                if plan.breached_high[i]
                else "breached_low" if plan.breached_low[i] else "ok"
            )
            lines.append(
                AssetLine(
                    id=asset.id,
                    name=asset.name,
                    transfer_group=asset.transfer_group,
                    value=asset.value,
                    target_weight=asset.target_weight,
                    weight=asset.value / total if total > 0.0 else 0.0,
                    pre_trade_weight=float(plan.pre_trade_weights[i]),
                    lower_band=float(plan.bands.lower[i]),
                    upper_band=float(plan.bands.upper[i]),
                    status=status,
                    buy=float(plan.buys[i]),
                    sell=float(plan.sells[i]),
                    final_value=float(plan.final_values[i]),
                    final_weight=float(plan.final_values[i]) / final_total,
                    unresolved=bool(plan.unresolved[i]),
                )
            )
        orders = _decompose_orders(self.ids, plan, dust=_DUST * max(1.0, final_total))
        return RebalanceReport(c, tuple(lines), orders, plan)

    def apply(self, report: RebalanceReport) -> Portfolio:
        """Portfolio after executing ``report`` (values set to its final values)."""
        if tuple(line.id for line in report.lines) != self.ids:
            raise ValueError("report does not belong to this portfolio")
        if not np.allclose([ln.value for ln in report.lines], self.values, rtol=1e-12):
            raise ValueError("portfolio values changed since the report was made")
        return self.with_values({ln.id: ln.final_value for ln in report.lines})


def _decompose_orders(
    ids: tuple[str, ...], plan: RebalancePlan, dust: float
) -> tuple[Order, ...]:
    """Pair sellers with buyers inside each group; the rest is new cash."""
    transfers: list[Order] = []
    contributions: list[Order] = []
    gid = plan.group_ids
    remaining_buy = plan.buys.copy()
    for label in np.unique(gid[gid != LOCKED]).tolist():
        members = np.flatnonzero(gid == label)
        sellers = sorted(
            (int(i) for i in members if plan.sells[i] > dust),
            key=lambda i: (-plan.sells[i], i),
        )
        buyers = sorted(
            (int(j) for j in members if plan.buys[j] > dust),
            key=lambda j: (-plan.buys[j], j),
        )
        si = bi = 0
        left = plan.sells[sellers[0]] if sellers else 0.0
        while si < len(sellers) and bi < len(buyers):
            j = buyers[bi]
            amount = min(left, remaining_buy[j])
            if amount > dust:
                transfers.append(Order("transfer", ids[j], float(amount), ids[sellers[si]]))
            left -= amount
            remaining_buy[j] -= amount
            if remaining_buy[j] <= dust:
                bi += 1
            if left <= dust:
                si += 1
                left = plan.sells[sellers[si]] if si < len(sellers) else 0.0
    for j in range(len(ids)):
        if remaining_buy[j] > dust:
            contributions.append(Order("contribution", ids[j], float(remaining_buy[j])))
    return tuple(transfers) + tuple(contributions)
