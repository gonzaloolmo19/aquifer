"""The core's messages: English as plain strings, Spanish in the bot (KNOWN_ISSUES N15)."""

from __future__ import annotations

import datetime as dt
import json
import string

import pytest

from aquifer.bookkeeping import OperationError, make_operation, preview
from aquifer.bot.i18n import NOTICES_ES, say
from aquifer.bot.render import render_preview, render_recommendation
from aquifer.contracts import Plan
from aquifer.contracts.ledger import Operation
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.advice import recommend
from aquifer.notices import NOTICES, Notice, notice

FUND, OTHER = "ZZ0000000016", "ZZ0000000024"
DAY = dt.date(2026, 12, 18)
PLAN = Plan.model_validate({"schema_version": 1, "policy": {"transfer_cost": 0.001}, "assets": [
    {"isin": FUND, "name": "World", "alias": "world", "kind": "fund", "target_weight": 0.5},
    {"isin": OTHER, "name": "Bonds", "alias": "bonds", "kind": "fund", "target_weight": 0.5},
]})
OPS = [
    Operation(date=dt.date(2026, 1, 5), kind="buy", isin=FUND, units=20, amount=1000),
    Operation(date=dt.date(2026, 11, 2), kind="transfer_out", isin=FUND, units=10,
              amount=1234.5, counterparty=OTHER),
]
PRICES = [PriceQuote(isin=FUND, date=dt.date(2026, 11, 30), price=100)]


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_every_message_is_translated_with_the_same_fields() -> None:
    assert set(NOTICES) == set(NOTICES_ES)
    for code, text in NOTICES.items():
        assert _fields(NOTICES_ES[code]) == _fields(text), code


def test_a_notice_is_its_english_text() -> None:
    n = notice("sell_too_many", units=1234.5, held=3.0)
    assert n == "selling 1,234.5 units, but only 3 are held"
    assert say("en", n) is n and say("es", "no code") == "no code"
    assert say("es", n) == "vender 1.234,5 participaciones, pero solo hay 3"


def test_numbers_dates_kinds_and_nested_messages_are_spanish() -> None:
    inner = notice("more_than_held", kind="sell", units=2.5, isin=FUND, held=1.0)
    assert say("es", notice("log_problem", detail=inner)) == (
        f"el registro ya tiene un problema: venta de 2,5 participaciones de {FUND}, "
        "pero solo hay 1")
    gap = notice("price_gap", price=1234.5, gap=-0.071, last=1329.0, date=DAY)
    assert "1.234,5000 €" in say("es", gap) and "-7,1 %" in say("es", gap)
    assert "(18/12/2026)" in say("es", gap)


def test_a_recommendation_warns_in_the_language_of_the_bot() -> None:
    rec = recommend(PLAN, OPS, PRICES, DAY, 100.0)
    assert all(isinstance(w, Notice) for w in rec.warnings) and len(rec.warnings) == 3
    spanish = render_recommendation("es", rec, PLAN)
    assert "1.234,50 € en tránsito de world a bonds desde el 02/11/2026" in spanish
    assert "el precio de world es del 30/11/2026, 18 días antes" in spanish
    assert "in transit" not in spanish and "days" not in spanish
    assert "1,234.50 EUR in transit from world to bonds" in render_recommendation("en", rec, PLAN)


def test_the_json_keeps_the_english_text() -> None:
    rec = recommend(PLAN, OPS, PRICES, DAY, 100.0)
    text = rec.model_dump_json()
    assert json.loads(text)["warnings"][0].startswith("1,234.50 EUR in transit")
    again = Recommendation.model_validate_json(text)
    assert again.warnings == rec.warnings and type(again.warnings[0]) is str
    assert "en tránsito" not in render_recommendation("es", again, PLAN)  # no code: as it is


def test_previews_and_refusals_are_translated() -> None:
    op = make_operation(PLAN, "buy", "world", 1, 150, DAY)
    shown = render_preview("es", PLAN, preview(PLAN, OPS, PRICES, op, DAY))
    assert "⚠️ 150,0000 € por participación es un +50,0 %" in shown
    with pytest.raises(OperationError) as caught:
        make_operation(PLAN, "buy", "wrld", 1, 150, DAY)
    assert say("es", caught.value.args[0]) == (
        "no hay ningún activo «wrld» en el plan; usa uno de estos: world, bonds")
