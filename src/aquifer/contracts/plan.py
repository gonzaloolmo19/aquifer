"""The plan: what the investor wants to hold and how to rebalance it.

Written by hand, usually as TOML (see ``docs/DATA.md``). It changes rarely.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal

from pydantic import Field, model_validator

from aquifer.contracts.common import Contract, Currency, Isin
from aquifer.engine.leland import DEFAULT_TRACKING_AVERSION
from aquifer.engine.rebalance import RebalanceConfig
from aquifer.notices import notice
from aquifer.portfolio import Asset, Portfolio

__all__ = ["DEFAULT_FUND_GROUP", "AssetKind", "AssetSpec", "Contribution", "Plan", "Policy"]

#: Transfer group of a fund that does not name one.
DEFAULT_FUND_GROUP: Final = "funds"

#: Tolerance on the sum of target weights.
_TARGET_SUM_TOL: Final = 1e-9

AssetKind = Literal["fund", "etf"]
#: A short name to type instead of the ISIN: lower case, digits, ``-`` and ``_``.
Alias = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,23}$")]
#: Where prices are downloaded from (Phase 3, ``aquifer.sources``).
PriceSourceName = Literal["ft", "justetf", "yahoo"]


class AssetSpec(Contract):
    """One asset of the plan.

    Attributes:
        isin: Identifier, also used as the asset id everywhere else.
        name: Human-readable name.
        alias: Optional short name to type on the command line instead of the
            ISIN, e.g. ``"world"`` or ``"scv"``.
        kind: ``"fund"`` (mutual fund) or ``"etf"`` (listed fund).
        target_weight: Strategic weight in [0, 1].
        cost: One-way proportional cost of trading the asset itself:
            commission plus half the bid-ask spread. Usually 0 for a Spanish
            index fund and half the spread for an ETF.
        transfer_group: Funds with the same group can transfer money between
            each other without tax (art. 94.1.a LIRPF). Defaults to
            ``"funds"``. ETFs are excluded from that regime and cannot have one.
        band_multiplier: Multiplier (> 0) of the asset's band width; 1 keeps
            the cost-based band. 1.5–2 for a trend-following crisis shield halves
            its transfers at no measurable cost (``docs/SHIELD.md``).
        price_source: Website to download the price from. ``None`` tries the
            defaults: the Financial Times for a fund; justETF, then the Financial
            Times, for an ETF.
        price_symbol: The asset's code on that website, when the ISIN is not
            enough: a ticker such as ``"EUNL.DE"`` for Yahoo (required there), or
            an FT symbol such as ``"EUNL:GER:EUR"``.
    """

    isin: Isin
    name: str = ""
    alias: Alias | None = None
    kind: AssetKind
    target_weight: float = Field(ge=0.0, le=1.0)
    cost: float = Field(default=0.0, ge=0.0)
    transfer_group: Annotated[str, Field(min_length=1)] | None = None
    band_multiplier: float = Field(default=1.0, gt=0.0)
    price_source: PriceSourceName | None = None
    price_symbol: Annotated[str, Field(min_length=1)] | None = None

    @model_validator(mode="before")
    @classmethod
    def _default_group(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("kind") == "fund":
            if data.get("transfer_group") is None:
                return {**data, "transfer_group": DEFAULT_FUND_GROUP}
        return data

    @model_validator(mode="after")
    def _kind_rules(self) -> AssetSpec:
        if self.kind == "etf" and self.transfer_group is not None:
            raise ValueError(
                "an ETF cannot be in a transfer group: ETFs are excluded from tax-free "
                "fund transfers (art. 94.1.a LIRPF)"
            )
        if self.price_source == "yahoo" and self.price_symbol is None:
            raise ValueError("price_source 'yahoo' needs a price_symbol (its ticker)")
        if self.price_source == "justetf" and self.kind != "etf":
            raise ValueError("justETF only has ETFs; use 'ft' for a fund")
        if self.price_symbol is not None and self.price_source is None:
            raise ValueError("price_symbol needs a price_source")
        return self


class Policy(Contract):
    """Rebalancing policy; see :class:`~aquifer.engine.rebalance.RebalanceConfig`.

    Attributes:
        allow_sales: Allow in-group fund transfers when the contribution does not
            repair a band.
        tracking_aversion: Leland's λ, the price of tracking-error variance.
        fixed_cost: Fixed cost per rebalancing event, in EUR (1–5 recommended).
        transfer_cost: Cost per EUR moved between funds: the expected return lost
            while it is out of the market, about μ · days / 252.
        buffer_ratio: Optional manual κ = u/U; ``None`` derives it from the costs.
        max_price_age_days: A price older than this, at the valuation date,
            raises a warning.
        group_targets: ``"scaled"`` (default) or ``"absolute"``; see
            ``RebalanceConfig.group_targets`` and KNOWN_ISSUES R24.
    """

    allow_sales: bool = True
    tracking_aversion: float = Field(default=DEFAULT_TRACKING_AVERSION, gt=0.0)
    fixed_cost: float = Field(default=0.0, ge=0.0)
    transfer_cost: float = Field(default=0.0, ge=0.0)
    buffer_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    max_price_age_days: int = Field(default=7, ge=0)
    group_targets: Literal["scaled", "absolute"] = "scaled"

    def to_config(self) -> RebalanceConfig:
        """The engine configuration for this policy."""
        return RebalanceConfig(
            allow_sales=self.allow_sales,
            tracking_aversion=self.tracking_aversion,
            fixed_cost=self.fixed_cost,
            transfer_cost=self.transfer_cost,
            buffer_ratio=self.buffer_ratio,
            group_targets=self.group_targets,
        )


class Contribution(Contract):
    """The usual periodic contribution.

    Attributes:
        amount: EUR per contribution; the default cash inflow of a recommendation.
        day_of_month: Day it is usually made, for reminders (1–28).
    """

    amount: float = Field(ge=0.0)
    day_of_month: int | None = Field(default=None, ge=1, le=28)


class Plan(Contract):
    """The whole plan.

    Attributes:
        schema_version: Format version; must be 1.
        currency: Base currency; only ``"EUR"`` for now (KNOWN_ISSUES M14).
        policy: Rebalancing policy.
        contribution: Usual periodic contribution, if any.
        assets: The assets; their target weights sum to 1.
    """

    schema_version: Literal[1]
    currency: Currency = "EUR"
    policy: Policy = Field(default_factory=Policy)
    contribution: Contribution | None = None
    assets: tuple[AssetSpec, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Plan:
        seen: set[str] = set()
        aliases: set[str] = set()
        for spec in self.assets:
            if spec.isin in seen:
                raise ValueError(f"ISIN {spec.isin} appears more than once")
            seen.add(spec.isin)
            if spec.alias is not None:
                if spec.alias in aliases:
                    raise ValueError(f"alias {spec.alias!r} appears more than once")
                aliases.add(spec.alias)
        clash = {a for a in aliases if a.upper() in seen}
        if clash:
            raise ValueError(f"alias {sorted(clash)[0]!r} reads as an ISIN of the plan")
        total = math.fsum(spec.target_weight for spec in self.assets)
        if abs(total - 1.0) > _TARGET_SUM_TOL:
            raise ValueError(f"target weights must sum to 1; they sum to {total!r}")
        return self

    @property
    def isins(self) -> tuple[str, ...]:
        return tuple(spec.isin for spec in self.assets)

    def asset(self, isin: str) -> AssetSpec:
        """The asset with this ISIN (``KeyError`` if absent)."""
        for spec in self.assets:
            if spec.isin == isin:
                return spec
        raise KeyError(isin)

    def resolve(self, ref: str) -> AssetSpec:
        """The asset named by an alias or an ISIN, ignoring case.

        Raises:
            KeyError: No asset matches; the message lists the valid names.
        """
        key = ref.strip()
        for spec in self.assets:
            if key.upper() == spec.isin or (spec.alias is not None and key.lower() == spec.alias):
                return spec
        names = ", ".join(spec.alias or spec.isin for spec in self.assets)
        raise KeyError(notice("unknown_asset", ref=ref, names=names))

    def label(self, isin: str) -> str:
        """Alias, else name, else ISIN: how to show an asset in short."""
        try:
            spec = self.asset(isin)
        except KeyError:
            return isin
        return spec.alias or spec.name or isin

    def named(self, text: str) -> str:
        """``text`` with every ISIN of the plan replaced by its :meth:`label`."""
        for spec in self.assets:
            label = self.label(spec.isin)
            if label != spec.isin:
                text = text.replace(spec.isin, label)
        return text

    def to_portfolio(self, values: Mapping[str, float]) -> Portfolio:
        """Engine portfolio with these EUR values (missing ISINs are worth 0).

        ETFs are passed as locked assets: the engine does not sell them yet
        (KNOWN_ISSUES R19).
        """
        unknown = set(values) - set(self.isins)
        if unknown:
            raise KeyError(f"values for ISINs not in the plan: {sorted(unknown)}")
        return Portfolio(
            tuple(
                Asset(
                    spec.isin,
                    spec.target_weight,
                    float(values.get(spec.isin, 0.0)),
                    spec.cost,
                    spec.transfer_group,
                    spec.name,
                    spec.band_multiplier,
                )
                for spec in self.assets
            )
        )
