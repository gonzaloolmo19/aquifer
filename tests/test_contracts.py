"""Phase 2 contracts: ISIN, plan, operations, prices and the recommendation."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from pydantic import ValidationError

from aquifer.contracts import (
    AssetSpec,
    Operation,
    Plan,
    PriceQuote,
    Recommendation,
    isin_check_digit,
    validate_isin,
)

FUND_A, FUND_B, FUND_C, ETF = "ZZ0000000016", "ZZ0000000024", "ZZ0000000032", "ZZ0000000040"


def plan_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": 1,
        "assets": [
            {"isin": FUND_A, "kind": "fund", "target_weight": 0.6},
            {"isin": ETF, "kind": "etf", "target_weight": 0.4, "cost": 0.0005},
        ],
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------- ISIN


@pytest.mark.parametrize(
    "isin", ["US0378331005", "IE00B4L5Y983", "DE000BAY0017", "ES0113900J37", "ZZ0000000016"]
)
def test_known_isins_are_valid(isin: str) -> None:
    assert validate_isin(isin) == isin
    assert isin_check_digit(isin[:11]) == int(isin[11])


def test_isin_is_normalised() -> None:
    assert validate_isin("  us0378331005 ") == "US0378331005"


@pytest.mark.parametrize(
    "bad", ["US0378331006", "US037833100", "US03783310055", "1S0378331005", "US03783310O5", ""]
)
def test_bad_isins_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        validate_isin(bad)


def test_every_single_digit_typo_is_caught() -> None:
    isin = "IE00B4L5Y983"
    for pos in range(2, 11):
        if not isin[pos].isdigit():
            continue
        for d in "0123456789":
            if d != isin[pos]:
                with pytest.raises(ValueError):
                    validate_isin(isin[:pos] + d + isin[pos + 1:])


# --------------------------------------------------------------------- plan


def test_plan_defaults() -> None:
    plan = Plan.model_validate(plan_data())
    fund, etf = plan.assets
    assert fund.transfer_group == "funds" and etf.transfer_group is None
    assert plan.currency == "EUR" and plan.contribution is None
    assert plan.policy.to_config().transfer_cost == 0.0
    assert plan.isins == (FUND_A, ETF)
    assert plan.asset(ETF).cost == 0.0005


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"schema_version": 2}, "schema_version"),
        ({"currency": "USD"}, "only EUR"),
        ({"assets": []}, "at least 1"),
        ({"surprise": 1}, "Extra inputs"),
    ],
)
def test_plan_rejects(overrides: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        Plan.model_validate(plan_data(**overrides))


def test_plan_requires_a_version() -> None:
    data = plan_data()
    del data["schema_version"]
    with pytest.raises(ValidationError, match="schema_version"):
        Plan.model_validate(data)


def test_plan_weights_must_sum_to_one() -> None:
    data = plan_data()
    data["assets"][0]["target_weight"] = 0.5
    with pytest.raises(ValidationError, match="sum to 1"):
        Plan.model_validate(data)


def test_plan_rejects_duplicate_isins() -> None:
    data = plan_data()
    data["assets"][1] = {"isin": FUND_A.lower(), "kind": "fund", "target_weight": 0.4}
    with pytest.raises(ValidationError, match="more than once"):
        Plan.model_validate(data)


def test_etf_cannot_join_a_transfer_group() -> None:
    with pytest.raises(ValidationError, match="art. 94.1.a"):
        AssetSpec(isin=ETF, kind="etf", target_weight=1.0, transfer_group="funds")


@pytest.mark.parametrize("weight", [-0.1, 1.1, float("nan"), float("inf")])
def test_asset_rejects_bad_weights(weight: float) -> None:
    with pytest.raises(ValidationError):
        AssetSpec(isin=FUND_A, kind="fund", target_weight=weight)


def test_plan_to_portfolio_maps_kinds_to_groups() -> None:
    data = plan_data()
    data["assets"] = [
        {"isin": FUND_A, "kind": "fund", "target_weight": 0.3},
        {"isin": FUND_B, "kind": "fund", "target_weight": 0.3, "transfer_group": "pensions"},
        {"isin": ETF, "kind": "etf", "target_weight": 0.4},
    ]
    pf = Plan.model_validate(data).to_portfolio({FUND_A: 100.0, ETF: 50.0})
    assert [a.transfer_group for a in pf] == ["funds", "pensions", None]
    assert [a.value for a in pf] == [100.0, 0.0, 50.0]
    with pytest.raises(KeyError):
        Plan.model_validate(data).to_portfolio({FUND_C: 1.0})


def test_contracts_are_immutable() -> None:
    plan = Plan.model_validate(plan_data())
    with pytest.raises(ValidationError):
        plan.currency = "EUR"  # type: ignore[misc]


# --------------------------------------------------------------- operations


def op(**fields: Any) -> Operation:
    base: dict[str, Any] = {"date": "2026-01-02", "kind": "buy", "isin": FUND_A, "units": 1}
    base.update(fields)
    return Operation.model_validate(base)


def test_operation_parses_text() -> None:
    o = op(units="2.5", amount="100.10")
    assert o.date == dt.date(2026, 1, 2) and o.units == 2.5 and o.amount == 100.10


@pytest.mark.parametrize(
    ("fields", "fragment"),
    [
        ({}, "needs an amount"),
        ({"kind": "sell"}, "needs an amount"),
        ({"amount": 10, "counterparty": FUND_B}, "has no counterparty"),
        ({"kind": "transfer_out", "amount": 10}, "needs a counterparty"),
        ({"kind": "transfer_out", "amount": 10, "counterparty": FUND_A}, "two different"),
        ({"amount": 10, "units": 0}, "greater than 0"),
        ({"amount": -1}, "greater than 0"),
        ({"amount": 10, "kind": "dividend"}, "kind"),
        ({"amount": 10, "date": "18/12/2026"}, "date"),
    ],
)
def test_operation_rejects(fields: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        op(**fields)


def test_transfer_in_needs_no_amount() -> None:
    o = op(kind="transfer_in", counterparty=FUND_B)
    assert o.amount is None


# ------------------------------------------------------------------- prices


def test_price_quote() -> None:
    q = PriceQuote.model_validate({"isin": ETF, "date": "2026-12-17", "price": "95.5"})
    assert (q.price, q.currency, q.source) == (95.5, "EUR", "manual")
    with pytest.raises(ValidationError, match="only EUR"):
        PriceQuote.model_validate({"isin": ETF, "date": "2026-12-17", "price": 1, "currency": "USD"})
    with pytest.raises(ValidationError):
        PriceQuote.model_validate({"isin": ETF, "date": "2026-12-17", "price": 0})


# ----------------------------------------------------------------- schemas


@pytest.mark.parametrize("model", [Plan, Operation, PriceQuote, Recommendation])
def test_every_contract_has_a_json_schema(model: type[Any]) -> None:
    schema = model.model_json_schema()
    assert schema["type"] == "object" and schema["properties"]
