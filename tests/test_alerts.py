"""Large-drift alerts: a taxable sale is flagged, never advised (docs/TAX.md)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from aquifer.advice import format_recommendation, recommend
from aquifer.alerts import components
from aquifer.contracts import Operation, Plan, PriceQuote
from aquifer.engine.leland import impulse_band
from aquifer.io import load_recommendation, save_recommendation
from aquifer.tax import incremental_tax

A, B, ETF = "ZZ0000000016", "ZZ0000000024", "ZZ0000000040"
DAY = dt.date(2026, 12, 18)


def make_plan() -> Plan:
    return Plan.model_validate({
        "schema_version": 1,
        "policy": {"transfer_cost": 0.0008},
        "assets": [
            {"isin": A, "name": "Fund A", "kind": "fund", "target_weight": 0.5},
            {"isin": B, "name": "Fund B", "kind": "fund", "target_weight": 0.3},
            {"isin": ETF, "name": "ETF", "kind": "etf", "target_weight": 0.2, "cost": 0.0005},
        ],
    })


def buy(date: str, isin: str, units: float, amount: float) -> Operation:
    data: dict[str, Any] = {"date": date, "kind": "buy", "isin": isin, "units": units,
                            "amount": amount}
    return Operation.model_validate(data)


def prices(a: float, b: float, etf: float) -> list[PriceQuote]:
    return [PriceQuote.model_validate({"isin": i, "date": "2026-12-17", "price": p})
            for i, p in ((A, a), (B, b), (ETF, etf))]


def holding(fund_a: float, fund_b: float, etf_units: float, etf_cost: float) -> list[Operation]:
    """Funds bought at 100, the ETF bought in 2020 for ``etf_cost``."""
    return [
        buy("2020-01-02", A, fund_a / 100, fund_a),
        buy("2020-01-02", B, fund_b / 100, fund_b),
        buy("2020-01-02", ETF, etf_units, etf_cost),
    ]


def test_components_group_funds_and_isolate_etfs() -> None:
    comps = components(make_plan())
    assert [tuple(s.isin for s in c) for c in comps] == [(A, B), (ETF,)]


def test_etf_far_above_its_tax_band_alerts_with_the_tax_of_selling_back() -> None:
    # ETF: 10 units bought for 1,000, now worth 4,000 (75 % gain); funds 5,000.
    rec = recommend(make_plan(), holding(3000, 2000, 10, 1000), prices(100, 100, 400), DAY,
                    cash_inflow=0.0)
    (alert,) = rec.drift_alerts
    etf = next(a for a in rec.assets if a.isin == ETF)
    assert alert.isins == (ETF,) and alert.final_weight == pytest.approx(4000 / 9000)
    assert etf.unresolved and alert.alert_weight > etf.upper_band
    assert alert.sell_cost_rate == pytest.approx(0.0005 + 0.19 * 0.75)
    outer, inner = impulse_band(0.2, alert.sell_cost_rate, 1.5)
    assert alert.alert_weight == pytest.approx(0.2 + outer)
    assert alert.sell_to_weight == pytest.approx(0.2 + inner)
    (sale,) = alert.sales
    assert sale.amount == pytest.approx((alert.final_weight - alert.sell_to_weight) * 9000)
    assert sale.gain == pytest.approx(0.75 * sale.amount)
    assert alert.tax == pytest.approx(incremental_tax(sale.gain))
    assert not any(o.target == ETF and o.kind != "contribution" for o in rec.orders)
    text = format_recommendation(rec)
    assert "Large drift" in text and "estimated tax" in text


def test_etf_outside_the_engine_band_but_inside_the_tax_band_does_not_alert() -> None:
    # 28 % against 20 % with a 60 % gain: unresolved for the engine, not worth a sale.
    rec = recommend(make_plan(), holding(4000, 2500, 10, 1000), prices(100, 100, 250), DAY,
                    cash_inflow=0.0)
    assert ETF in rec.unresolved
    assert rec.drift_alerts == ()


def test_new_money_that_cures_the_drift_leaves_no_alert() -> None:
    ops = holding(3000, 2000, 10, 1000)
    assert recommend(make_plan(), ops, prices(100, 100, 400), DAY, cash_inflow=0.0).drift_alerts
    rec = recommend(make_plan(), ops, prices(100, 100, 400), DAY, cash_inflow=12_000.0)
    assert rec.drift_alerts == ()


def test_a_loss_alerts_at_the_engine_band_and_explains_the_two_month_rule() -> None:
    # 30 units bought for 3,000, now worth 2,700: no tax stands in the way.
    rec = recommend(make_plan(), holding(4000, 2000, 30, 3000), prices(100, 100, 90), DAY,
                    cash_inflow=0.0)
    (alert,) = rec.drift_alerts
    etf = next(a for a in rec.assets if a.isin == ETF)
    assert alert.alert_weight == pytest.approx(etf.upper_band)
    assert alert.sell_cost_rate == pytest.approx(0.0005)
    assert alert.sales[0].gain < 0 and alert.tax == 0.0
    assert "two months" in alert.note


def test_a_loss_lowers_the_tax_of_gains_realised_earlier_in_the_year() -> None:
    ops = holding(4000, 2000, 30, 3000) + [
        buy("2026-01-05", A, 10, 500),
        Operation.model_validate({"date": "2026-03-01", "kind": "sell", "isin": A,
                                  "units": 10, "amount": 2000}),
    ]
    rec = recommend(make_plan(), ops, prices(100, 100, 90), DAY, cash_inflow=0.0)
    (alert,) = rec.drift_alerts
    assert rec.realized_gain_ytd > 0 and alert.tax < 0


def test_an_overweight_fund_group_sells_its_cheapest_fund_first() -> None:
    # The ETF crashed: the fund group holds 95 % against 80 %. Fund A doubled; B did not.
    ops = [
        buy("2020-01-02", A, 60, 3000),
        buy("2020-01-02", B, 30, 3000),
        buy("2020-01-02", ETF, 10, 2000),
    ]
    rec = recommend(make_plan(), ops, prices(100, 100, 50), DAY, cash_inflow=0.0)
    (alert,) = rec.drift_alerts
    assert alert.isins == (A, B) and alert.label == "Fund A + Fund B"
    assert alert.final_weight == pytest.approx(9000 / 9500)
    assert [s.isin for s in alert.sales] == [B]
    assert alert.sales[0].gain == pytest.approx(0.0, abs=1e-9) and alert.tax == 0.0


def test_alerts_round_trip_through_json(tmp_path: Path) -> None:
    rec = recommend(make_plan(), holding(3000, 2000, 10, 1000), prices(100, 100, 400), DAY,
                    cash_inflow=0.0)
    path = tmp_path / "rec.json"
    save_recommendation(rec, path)
    assert load_recommendation(path) == rec and len(rec.drift_alerts) == 1
