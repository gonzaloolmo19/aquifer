"""Phase 2: data contracts (validated models of every input and output).

* :class:`Plan`: what to hold and how to rebalance (written by hand, TOML).
* :class:`Operation`: one row of the operations log (CSV).
* :class:`PriceQuote`: one price per asset and date (CSV).
* :class:`Recommendation`: the decision, for people and for the notifier (JSON).
* :class:`Config`: settings of the reminders and the Telegram bot (TOML).

The formats are described in ``docs/DATA.md``. The engine (:mod:`aquifer.engine`)
does not depend on this package.
"""

from aquifer.contracts.common import SCHEMA_VERSION, Currency, Isin
from aquifer.contracts.config import DEFAULT_JOBS, Config, Job, Language, TelegramConfig
from aquifer.contracts.isin import isin_check_digit, validate_isin
from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import (
    DEFAULT_FUND_GROUP,
    AssetKind,
    AssetSpec,
    Contribution,
    Plan,
    Policy,
)
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import (
    AssetStatus,
    DriftAlert,
    OrderAdvice,
    Recommendation,
    TaxableSale,
)

__all__ = [
    "DEFAULT_FUND_GROUP",
    "DEFAULT_JOBS",
    "SCHEMA_VERSION",
    "AssetKind",
    "AssetSpec",
    "AssetStatus",
    "Config",
    "Contribution",
    "Currency",
    "DriftAlert",
    "Isin",
    "Job",
    "Language",
    "Operation",
    "OperationKind",
    "OrderAdvice",
    "Plan",
    "Policy",
    "PriceQuote",
    "Recommendation",
    "TaxableSale",
    "TelegramConfig",
    "isin_check_digit",
    "validate_isin",
]
