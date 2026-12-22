"""Notifier and Telegram bot: settings, schedule, texts, tasks, ``notify`` and the bot.

Telegram is a fake that records every call; the price websites are a fake
justETF; the clock is fixed. Nothing touches the network.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import string
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from aquifer.bookkeeping import make_operation
from aquifer.bot.app import (
    COMMANDS,
    MENU,
    OFFER_DAYS,
    Bot,
    _Reply,
    discover_chats,
    parse_date,
    parse_number,
)
from aquifer.bot.flow import AnswerError, Step, parse_answer
from aquifer.bot.i18n import MESSAGES, money, pct, t, units
from aquifer.bot.render import render_recommendation, render_status
from aquifer.bot.telegram import Telegram, TelegramError
from aquifer.cli import main
from aquifer.contracts import OrderAdvice, Plan
from aquifer.contracts.config import DEFAULT_JOBS, Config, Job
from aquifer.contracts.ledger import Operation
from aquifer.io import (
    InputError,
    LedgerChangedError,
    append_operations,
    file_digest,
    load_config,
    load_ledger,
    load_prices,
    load_state,
)
from aquifer.schedule import due_jobs, last_slot
from aquifer.sources import SourceError
from aquifer.tasks import run_task
from aquifer.workspace import Workspace, init_workspace

WORLD, TREND, SCV = "ZZ0000000016", "ZZ0000000024", "ZZ0000000040"
PLAN = f"""\
schema_version = 1
[policy]
transfer_cost = 0.0008
[contribution]
amount = 500.0
day_of_month = 5
[[assets]]
isin = "{WORLD}"
name = "World fund"
alias = "world"
kind = "fund"
target_weight = 0.6
[[assets]]
isin = "{TREND}"
name = "Trend fund"
alias = "trend"
kind = "fund"
target_weight = 0.2
[[assets]]
isin = "{SCV}"
name = "Small cap value ETF"
alias = "scv"
kind = "etf"
target_weight = 0.2
cost = 0.0005
"""
PRICES = f"""\
date,isin,price
2026-12-17,{WORLD},60
2026-12-17,{TREND},100
2026-12-17,{SCV},80
"""
LEDGER = f"""\
date,kind,isin,units,amount
2025-01-10,buy,{WORLD},100,5000
2025-01-10,buy,{TREND},20,1800
2025-01-10,buy,{SCV},25,1500
"""
CHAT, STRANGER = 111, 999
MADRID = ZoneInfo("Europe/Madrid")


class Web:
    """Fake FT (funds) and justETF (ETFs): one price per ISIN, dated ``day``; ``None`` fails."""

    def __init__(self, prices: Mapping[str, float | None], day: str = "2026-12-18") -> None:
        self.prices = prices
        self.day = dt.date.fromisoformat(day)
        self.calls = 0

    def __call__(self, url: str) -> bytes:
        self.calls += 1
        isin = re.search(r"(?:isin|s)=(\w{12})", url)
        price = self.prices.get(isin.group(1)) if isin else None
        if price is None:
            raise SourceError("HTTP 404")
        if "markets.ft.com" in url:
            row = (f'<tr><td><span class="mod-ui-hide-small-below">'
                   f"{self.day:%A, %B} {self.day.day}, {self.day.year}</span></td>"
                   f"<td>{price}</td><td>{price}</td><td>{price}</td><td>{price}</td>"
                   "<td>0</td></tr>")
            config = json.dumps({"currency": "EUR"}).replace('"', "&quot;")
            return (f'<div data-mod-config="{config}"></div><table><tbody>{row}</tbody>'
                    "</table>").encode()
        return json.dumps({"latestQuote": {"raw": price}, "latestQuoteDate": str(self.day),
                           "quoteTradingVenue": "XETRA"}).encode()


STEADY = {WORLD: 60.0, TREND: 100.0, SCV: 80.0}


class FakeTelegram:
    """Records every API call; serves scripted updates."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.updates: list[dict[str, Any]] = []
        self.next_id = 1
        self.fail = 0

    def __call__(self, url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        method = url.rsplit("/", 1)[1]
        assert "/botTOKEN/" in url
        if self.fail:
            self.fail -= 1
            raise OSError("network down")
        self.calls.append((method, payload))
        if method == "getUpdates":
            offset = payload.get("offset") or 0
            out = [u for u in self.updates if u["update_id"] >= offset]
            return {"ok": True, "result": out}
        if method == "sendMessage":
            self.next_id += 1
            return {"ok": True, "result": {"message_id": self.next_id}}
        return {"ok": True, "result": True}

    def sent(self) -> list[dict[str, Any]]:
        return [p for m, p in self.calls if m == "sendMessage"]

    def texts(self) -> list[str]:
        """Texts sent or edited, in order."""
        return [p["text"] for m, p in self.calls if m in ("sendMessage", "editMessageText")]

    def message(self, text: str, chat: int = CHAT) -> dict[str, Any]:
        update = {"update_id": len(self.updates) + 1,
                  "message": {"message_id": 1, "chat": {"id": chat, "first_name": "Ana"},
                              "text": text}}
        self.updates.append(update)
        return update

    def press(self, data: str, chat: int = CHAT, message_id: int = 50) -> dict[str, Any]:
        update = {"update_id": len(self.updates) + 1,
                  "callback_query": {"id": "cb", "data": data,
                                     "message": {"message_id": message_id,
                                                 "chat": {"id": chat}}}}
        self.updates.append(update)
        return update

    def buttons(self) -> list[tuple[str, str]]:
        markup = self.sent()[-1].get("reply_markup") or {"inline_keyboard": []}
        return [(b["text"], b["callback_data"]) for row in markup["inline_keyboard"] for b in row]


class Clock:
    def __init__(self, now: dt.datetime) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    init_workspace(root)
    (root / "plan.toml").write_text(PLAN)
    (root / "prices.csv").write_text(PRICES)
    (root / "ledger.csv").write_text(LEDGER)
    (root / "config.toml").write_text(
        f'timezone = "Europe/Madrid"\n[telegram]\nchat_ids = [{CHAT}]\nlanguage = "es"\n')
    return root


def make_bot(home: Path, when: dt.datetime, web: Web | None = None,
             config: Config | None = None) -> tuple[Bot, FakeTelegram, Clock]:
    fake = FakeTelegram()
    clock = Clock(when)
    ws = Workspace.locate(home)
    bot = Bot(ws, config or load_config(ws.config), Telegram("TOKEN", post=fake),
              web or Web(STEADY), clock, pause=0.0)
    return bot, fake, clock


FRIDAY = dt.datetime(2026, 12, 18, 12, 0, tzinfo=MADRID)


# ---------------------------------------------------------------------- settings


def test_job_rules() -> None:
    assert Job(task="check", every="week").key == "check/week/-/09:00"
    assert Job(task="recommend", every="month", on=3, at="18:30").time == dt.time(18, 30)
    for bad in ({"every": "month", "on": "mon"}, {"every": "week", "on": 3},
                {"every": "day", "on": 1}, {"every": "month", "on": 29},
                {"every": "week", "at": "25:00"}, {"every": "year"}):
        with pytest.raises(ValidationError):
            Job.model_validate({"task": "check", **bad})


def test_config_defaults_and_loading(tmp_path: Path) -> None:
    missing = load_config(tmp_path / "none.toml")
    assert missing.schedule == DEFAULT_JOBS and missing.telegram.language == "en"
    assert Config(jobs=()).schedule == ()
    with pytest.raises(ValidationError):
        Config(timezone="Mars/Olympus")
    bad = tmp_path / "config.toml"
    bad.write_text('[telegram]\nlanguage = "fr"\ntoken = "123:abc"\n')
    with pytest.raises(InputError) as err:
        load_config(bad)
    assert len(err.value.problems) == 2
    bad.write_text("[telegram\n")
    with pytest.raises(InputError, match="not valid TOML"):
        load_config(bad)


def test_the_init_template_gives_the_defaults(tmp_path: Path) -> None:
    init_workspace(tmp_path)
    config = load_config(tmp_path / "config.toml")
    assert config == Config()


# ---------------------------------------------------------------------- schedule


def at(day: int, hour: int = 12, minute: int = 0, month: int = 12) -> dt.datetime:
    return dt.datetime(2026, month, day, hour, minute, tzinfo=MADRID)


def test_last_slot_for_each_period() -> None:
    daily = Job(task="check", every="day", at="09:00")
    assert last_slot(daily, at(18, 10)) == at(18, 9)
    assert last_slot(daily, at(18, 8)) == at(17, 9)
    weekly = Job(task="check", every="week", on="wed")  # 2026-12-16 is a Wednesday
    assert last_slot(weekly, at(18)) == at(16, 9)
    assert last_slot(weekly, at(16, 8)) == at(9, 9)
    monthly = Job(task="recommend", every="month")
    assert last_slot(monthly, at(18), plan_day=5) == at(5, 9)
    assert last_slot(monthly, at(3), plan_day=5) == at(5, 9, month=11)
    assert last_slot(monthly, at(18)) == at(1, 9)
    assert last_slot(Job(task="recommend", every="month", on=20), at(18)) == at(20, 9, month=11)


def test_due_jobs_first_start_catch_up_and_done() -> None:
    weekly = Job(task="check", every="week", on="mon")  # 2026-12-14 is a Monday
    monday, friday = at(14, 9, 30), at(18)
    assert due_jobs([weekly], {}, monday) == [(weekly, at(14, 9))]
    assert due_jobs([weekly], {}, friday) == []  # installed mid-week: nothing at once
    done = {weekly.key: at(30, 9, month=11).isoformat()}
    assert due_jobs([weekly], done, friday) == [(weekly, at(14, 9))]  # only the latest
    assert due_jobs([weekly], {weekly.key: at(14, 9).isoformat()}, friday) == []
    naive = {weekly.key: "2026-12-07T09:00:00"}
    assert due_jobs([weekly], naive, friday) == [(weekly, at(14, 9))]


# ---------------------------------------------------------------------- texts


def test_both_languages_have_the_same_messages_and_fields() -> None:
    fields = {
        lang: {k: {f[1] for f in string.Formatter().parse(v) if f[1]} for k, v in m.items()}
        for lang, m in MESSAGES.items()
    }
    assert fields["en"] == fields["es"]
    for name in COMMANDS.values():
        assert f"menu_{name}" in MESSAGES["en"]
    assert {COMMANDS[c] for c in MENU["en"]} == {COMMANDS[c] for c in MENU["es"]}
    for command in COMMANDS:
        assert re.fullmatch(r"[a-z0-9_]{1,32}", command)


def test_numbers_follow_each_language() -> None:
    assert money("en", 1234.5) == "1,234.50" and money("es", 1234.5) == "1.234,50"
    assert money("es", -3, signed=True) == "−3,00"
    assert pct("en", 0.1234) == "12.3%" and pct("es", 0.1234, signed=True) == "+12,3 %"
    assert units("es", 1234.5) == "1.234,5" and units("en", 3.0) == "3"


@pytest.mark.parametrize(("text", "value"), [("3", 3.0), ("3,5", 3.5), ("1.040,50", 1040.5),
                                             ("1,040.50", 1040.5), (".5", 0.5)])
def test_numbers_typed_in_the_chat(text: str, value: float) -> None:
    assert parse_number(text) == value


@pytest.mark.parametrize("text", ["0", "-1", "abc", "1e5", "nan", "inf", "1,2,3.4.5", ""])
def test_bad_numbers_typed_in_the_chat(text: str) -> None:
    with pytest.raises(ValueError):
        parse_number(text)


def test_dates_typed_in_the_chat() -> None:
    assert parse_date("2026-12-01") == parse_date("1/12/2026") == dt.date(2026, 12, 1)
    with pytest.raises(ValueError):
        parse_date("31/02/2026")


# ---------------------------------------------------------------------- tasks and notify


def test_tasks_refresh_prices_and_judge_attention(home: Path) -> None:
    ws = Workspace.locate(home)
    today = dt.date(2026, 12, 18)
    report = run_task("check", ws, today, Web(STEADY))
    assert report.prices is not None and len(report.prices.changes) == 3
    assert {q.date for q in load_prices(ws.prices)} == {today}
    assert report.recommendation.cash_inflow == 0.0
    assert not report.needs_attention
    failing = run_task("check", ws, today, Web({**STEADY, TREND: None}))
    assert failing.needs_attention
    rec = run_task("recommend", ws, today, None)
    assert rec.prices is None and rec.recommendation.cash_inflow == 500.0


def test_texts_name_assets_by_alias_in_each_language(home: Path) -> None:
    ws = Workspace.locate(home)
    report = run_task("recommend", ws, dt.date(2026, 12, 18), None)
    es = render_recommendation("es", report.recommendation, report.plan)
    en = render_recommendation("en", report.recommendation, report.plan)
    assert "Aportación de 500,00 €" in es and "Contribution of 500.00 EUR" in en
    assert WORLD not in es and "world" in es
    status = render_status("es", report.recommendation, report.plan)
    assert "objetivo 60,0 %" in status and "Próxima aportación: 500,00 €" in status


def run_cli(home: Path, *argv: str) -> int:
    return main([*argv, "--home", str(home)])


def test_notify_prints_or_stays_silent(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli(home, "notify", "check", "--stdout", "--no-fetch") == 0
    assert capsys.readouterr().out == ""
    assert run_cli(home, "notify", "check", "--stdout", "--no-fetch", "--always",
                   "--lang", "en") == 0
    assert "Nothing needs attention" in capsys.readouterr().out
    assert run_cli(home, "notify", "recommend", "--stdout", "--no-fetch") == 0
    assert "Aportación de 500,00 €" in capsys.readouterr().out


def test_notify_sends_to_every_chat(home: Path, monkeypatch: pytest.MonkeyPatch,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeTelegram()
    monkeypatch.setattr("aquifer.cli.telegram_post", fake)
    monkeypatch.delenv("AQUIFER_TELEGRAM_TOKEN", raising=False)
    assert run_cli(home, "notify", "recommend", "--no-fetch") == 2
    assert "AQUIFER_TELEGRAM_TOKEN" in capsys.readouterr().err
    monkeypatch.setenv("AQUIFER_TELEGRAM_TOKEN", "TOKEN")
    (home / "config.toml").write_text(f"[telegram]\nchat_ids = [{CHAT}, 222]\n")
    assert run_cli(home, "notify", "recommend", "--no-fetch") == 0
    assert [p["chat_id"] for p in fake.sent()] == [CHAT, 222]
    assert "Contribution of 500.00 EUR" in fake.sent()[0]["text"]
    fake.fail = 5
    assert run_cli(home, "notify", "recommend", "--no-fetch") == 2
    err = capsys.readouterr().err
    assert "network down" in err and "TOKEN" not in err


# ---------------------------------------------------------------------- the bot


def test_only_listed_chats_are_answered(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/estado", chat=STRANGER)
    fake.press("ok:whatever", chat=STRANGER)
    bot.poll(0)
    assert fake.sent() == [] and not any(m == "answerCallbackQuery" for m, _ in fake.calls)
    assert load_state(Workspace.locate(home).state)["offset"] == 3


def test_read_commands_in_both_languages(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    for text in ("/ayuda", "/status", "/recomendar 1000,5", "/recommend 0", "/historial",
                 "/nope", "hola"):
        fake.message(text)
    bot.poll(0)
    texts = fake.texts()
    assert "world, trend, scv" in texts[0]
    assert "💼" in texts[1] and "world: " in texts[1]
    assert "Aportación de 1.000,50 €" in texts[2]
    assert "Solo traspasos" in texts[3]
    assert texts[4].count("compra") == 3
    assert texts[5] == texts[6] == t("es", "unknown_command")


def test_a_purchase_is_previewed_then_recorded_on_confirm(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/compra world 3,5 210")
    bot.poll(0)
    preview = fake.sent()[-1]["text"]
    assert "Compra de 3,5 participaciones de world por 210,00 €" in preview
    assert "world: 100 → 103,5 participaciones" in preview
    (_, ok), (_, cancel) = fake.buttons()
    assert ok.startswith("ok:") and cancel.startswith("no:")
    ledger = Workspace.locate(home).ledger
    assert len(load_ledger(ledger).operations) == 3
    fake.press(ok)
    bot.poll(0)
    ops = load_ledger(ledger).operations
    assert len(ops) == 4 and ops[-1].units == 3.5 and ops[-1].amount == 210.0
    assert ops[-1].date == dt.date(2026, 12, 18)
    assert fake.calls[-1][0] == "editMessageText" and "✅ Registrado." in fake.texts()[-1]
    fake.press(ok)  # pressed twice: the second is refused
    bot.poll(0)
    assert len(load_ledger(ledger).operations) == 4
    assert fake.calls[-1] == ("answerCallbackQuery",
                              {"callback_query_id": "cb", "text": t("es", "expired")})


def test_cancel_expiry_and_a_changed_log_write_nothing(home: Path) -> None:
    bot, fake, clock = make_bot(home, FRIDAY)
    ledger = Workspace.locate(home).ledger
    fake.message("/sell scv 5 450 2026-12-01")
    bot.poll(0)
    assert "Plusvalía realizada +150,00 €" in fake.sent()[-1]["text"]
    fake.press(fake.buttons()[1][1])
    bot.poll(0)
    assert "Cancelado" in fake.texts()[-1]
    fake.message("/venta scv 5 450")
    bot.poll(0)
    ok = fake.buttons()[0][1]
    clock.now += dt.timedelta(minutes=16)
    fake.press(ok)
    bot.poll(0)
    assert fake.calls[-1][1].get("text") == t("es", "expired")
    fake.message("/venta scv 5 450")
    bot.poll(0)
    ok = fake.buttons()[0][1]
    with ledger.open("a") as fh:
        fh.write(f"2026-12-02,buy,{SCV},1,80\n")
    fake.press(ok)
    bot.poll(0)
    assert "changed since the preview" in fake.texts()[-1]
    assert len(load_ledger(ledger).operations) == 4


def test_errors_and_usage_are_explained(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    for text in ("/buy", "/compra mars 1 1", "/buy world x 1", "/sell trend 50 5000",
                 "/buy world 1 60 2027-01-01", "/traspaso", "/transfer in world 3"):
        fake.message(text)
    bot.poll(0)
    texts = fake.texts()
    assert texts[0] == t("es", "usage_buy")
    assert "mars" in texts[1] and "world" in texts[1]
    assert texts[2] == t("es", "bad_number", text="x")
    assert texts[3].startswith("❌") and TREND not in texts[3]
    assert "es futura" in texts[4]
    assert texts[5] == t("es", "usage_transfer")
    assert "no hay ningún traspaso a world en tránsito" in texts[6]


def test_a_transfer_out_then_in(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/traspaso salida world trend 10 600 2026-12-10")
    bot.poll(0)
    fake.press(fake.buttons()[0][1])
    bot.poll(0)
    fake.message("/transfer in trend 6")
    bot.poll(0)
    assert "recibidas de world" in fake.sent()[-1]["text"]
    fake.press(fake.buttons()[0][1])
    bot.poll(0)
    ops = load_ledger(Workspace.locate(home).ledger).operations
    assert [o.kind for o in ops[-2:]] == ["transfer_out", "transfer_in"]
    assert ops[-1].counterparty == WORLD


def test_undo_removes_the_last_operation(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/deshacer")
    bot.poll(0)
    assert "¿Eliminar la última operación?" in fake.sent()[-1]["text"]
    assert "scv" in fake.sent()[-1]["text"]
    fake.press(fake.buttons()[0][1])
    bot.poll(0)
    assert len(load_ledger(Workspace.locate(home).ledger).operations) == 2
    (home / "ledger.csv").write_text("date,kind,isin,units,amount\n")
    fake.message("/undo")
    bot.poll(0)
    assert fake.texts()[-1] == t("es", "nothing_to_undo")


def test_fetch_holds_back_a_jump_until_accepted(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY, Web({**STEADY, TREND: 150.0}))
    fake.message("/precios")
    bot.poll(0)
    text = fake.sent()[-1]["text"]
    assert "1 actualizados" not in text and "2 actualizados" in text
    assert "Precio nuevo de trend retenido" in text and "+50,0 %" in text
    ((label, ok),) = fake.buttons()
    assert label == t("es", "accept_prices")
    prices = Workspace.locate(home).prices
    assert {q.isin: q.price for q in load_prices(prices)}[TREND] == 100.0
    fake.press(ok)
    bot.poll(0)
    assert {q.isin: q.price for q in load_prices(prices)}[TREND] == 150.0
    assert "Precios nuevos aceptados." in fake.texts()[-1]


def test_the_schedule_runs_once_per_slot_and_survives_restarts(home: Path) -> None:
    plan_day = dt.datetime(2027, 1, 5, 9, 0, 30, tzinfo=MADRID)  # a Tuesday
    web = Web(STEADY, day="2027-01-04")
    bot, fake, clock = make_bot(home, plan_day, web)
    bot.tick()
    assert len(fake.sent()) == 1 and "Aportación de 500,00 €" in fake.sent()[0]["text"]
    bot.tick()
    assert len(fake.sent()) == 1
    # Restarted on Monday morning: the weekly check runs, silent because all is fine.
    clock.now = dt.datetime(2027, 1, 11, 9, 5, tzinfo=MADRID)
    bot2, fake2, _ = make_bot(home, clock.now, web)
    bot2.tick()
    assert fake2.sent() == []
    assert web.calls == 6  # prices refreshed by both jobs
    state = load_state(Workspace.locate(home).state)
    assert set(state["jobs"]) == {j.key for j in DEFAULT_JOBS}


def test_the_check_speaks_when_a_price_fails(home: Path) -> None:
    monday = dt.datetime(2026, 12, 21, 9, 1, tzinfo=MADRID)
    bot, fake, _ = make_bot(home, monday, Web({**STEADY, SCV: None}, day="2026-12-18"))
    bot.tick()
    (message,) = fake.sent()
    assert "Revisión" in message["text"] and "Sin precio nuevo para scv" in message["text"]


def test_a_broken_plan_is_reported_once_per_slot(home: Path) -> None:
    (home / "plan.toml").write_text("schema_version = 1\n")
    when = dt.datetime(2026, 12, 14, 9, 1, tzinfo=MADRID)
    bot, fake, _ = make_bot(home, when)
    bot.tick()
    bot.tick()
    assert len(fake.sent()) == 1 and fake.sent()[0]["text"].startswith("❌")
    assert "aún no tiene activos" in fake.sent()[0]["text"]


def test_run_sets_the_menu_and_backs_off_when_offline(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.fail = 3  # setMyCommands, then two polls fail
    waits: list[float] = []
    rounds = iter([False, False, False, True])
    bot.run(stop=lambda: next(rounds), sleep=waits.append)
    assert waits == [5.0, 10.0]
    assert any(m == "getUpdates" for m, _ in fake.calls)


def test_setup_tells_each_chat_its_id(home: Path) -> None:
    fake = FakeTelegram()
    fake.message("hello", chat=42)
    found = discover_chats(Telegram("TOKEN", post=fake), 5, "en")
    assert found == [(42, "Ana")]
    assert "Your chat id is 42" in fake.sent()[0]["text"]
    assert fake.calls[-1] == ("getUpdates", {"offset": 2, "timeout": 0,
                                             "allowed_updates": ["message", "callback_query"]})


def test_telegram_errors_hide_the_token() -> None:
    def post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        return {"ok": False, "description": f"Unauthorized at {url}"}

    with pytest.raises(TelegramError) as err:
        Telegram("SECRET", post=post).send(1, "hi")
    assert "SECRET" not in str(err.value) and "<token>" in str(err.value)


def test_a_check_on_the_contribution_day_does_not_repeat_it(home: Path) -> None:
    config = Config(telegram={"chat_ids": [CHAT]},
                    jobs=(Job(task="check", every="day", at="08:00"),
                          Job(task="recommend", every="month", on=21, at="08:00")))
    when = dt.datetime(2026, 12, 21, 8, 30, tzinfo=MADRID)
    bot, fake, _ = make_bot(home, when, Web({**STEADY, SCV: None}, day="2026-12-18"),
                            config=config)
    bot.tick()
    (message,) = fake.sent()
    assert "Contribution of 500.00 EUR" in message["text"]
    assert "No new price for scv" in message["text"]
    assert len(load_state(Workspace.locate(home).state)["jobs"]) == 2


def test_a_refused_message_is_skipped_but_an_outage_is_retried(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    real = fake.__call__

    def refuse(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if url.endswith("sendMessage") and payload["chat_id"] == CHAT:
            return {"ok": False, "error_code": 403, "description": "bot was blocked"}
        return real(url, payload, timeout)

    bot.api = Telegram("TOKEN", post=refuse)
    fake.message("/estado")
    bot.poll(0)  # refused: logged, and the update is not read again
    assert load_state(Workspace.locate(home).state)["offset"] == 2
    update = fake.message("/estado")  # the poll works, the answer does not: it stays unread
    calls = iter([{"ok": True, "result": [update]}])

    def outage(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if url.endswith("getUpdates"):
            return next(calls)
        raise OSError("network down")

    bot.api = Telegram("TOKEN", post=outage)
    with pytest.raises(TelegramError):
        bot.poll(0)
    assert load_state(Workspace.locate(home).state)["offset"] == 2


# ---------------------------------------------------------------------- guided recording


def press_labelled(fake: FakeTelegram, label: str, chat: int = CHAT) -> None:
    """Press the button with this label on the last message that has one."""
    for method, payload in reversed(fake.calls):
        if method != "sendMessage" or not payload.get("reply_markup"):
            continue
        for row in payload["reply_markup"]["inline_keyboard"]:
            for button in row:
                if button["text"] == label:
                    fake.press(button["callback_data"], chat=chat)
                    return
    raise AssertionError(f"no button {label!r}")


def ledger_ops(home: Path) -> tuple[Operation, ...]:
    return load_ledger(Workspace.locate(home).ledger).operations


def test_parse_answer() -> None:
    plan = Plan.model_validate(tomllib.loads(PLAN))
    today = dt.date(2026, 12, 18)
    buy = Step("buy", WORLD, None, 299.996, 5.0)
    op = parse_answer(plan, buy, "5,83", today)
    assert (op.kind, op.units, op.amount, op.date) == ("buy", 5.83, 300.0, today)
    op = parse_answer(plan, buy, "5.83 301,20 1/12/2026", today)
    assert (op.amount, op.date) == (301.2, dt.date(2026, 12, 1))
    out = parse_answer(plan, Step("transfer_out", TREND, WORLD, 900.0), "15 901", today)
    assert (out.kind, out.isin, out.counterparty, out.amount) == (
        "transfer_out", WORLD, TREND, 901.0)
    arrival = parse_answer(plan, Step("transfer_in", TREND, WORLD, 900.0), "9", today)
    assert (arrival.kind, arrival.isin, arrival.counterparty, arrival.amount) == (
        "transfer_in", TREND, WORLD, None)
    for step, text, key in ((buy, "", "answer_buy"), (buy, "1 2 3", "answer_buy"),
                            (buy, "x", "bad_number"), (buy, "1 0", "bad_number"),
                            (buy, "1 2 31/02/2026", "bad_date"),
                            (Step("transfer_in", TREND, WORLD, 9.0), "1 2", "answer_transfer_in")):
        with pytest.raises(AnswerError) as err:
            parse_answer(plan, step, text, today)
        assert err.value.key == key


def test_executed_orders_are_asked_one_by_one_then_recorded_together(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recomendar 600")
    bot.poll(0)
    orders = [line for line in fake.texts()[-1].splitlines() if line.startswith("→")]
    assert len(orders) >= 2
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    first = fake.sent()[-1]["text"]
    assert first.startswith(f"1/{len(orders)} · ") and "Recomendado:" in first
    assert [label for label, _ in fake.buttons()] == ["⏭ Omitir", "✖️ Cancelar"]
    fake.message("abc")  # wrong: asked again, nothing collected
    bot.poll(0)
    assert fake.sent()[-1]["text"].startswith("❌ 'abc' no es un número positivo.")
    assert f"1/{len(orders)} · " in fake.sent()[-1]["text"]
    fake.message("2")  # units only: the advised amount
    bot.poll(0)
    fake.message("1,5 120,40 17/12/2026")
    bot.poll(0)
    for _ in orders[2:]:
        press_labelled(fake, "⏭ Omitir")
        bot.poll(0)
    summary = fake.sent()[-1]["text"]
    assert summary.startswith("Para registrar:") and summary.count("🛒") == 2
    assert [label for label, _ in fake.buttons()] == ["✅ Registrar todo", "✖️ Cancelar"]
    assert len(ledger_ops(home)) == 3
    press_labelled(fake, "✅ Registrar todo")
    bot.poll(0)
    new = ledger_ops(home)[3:]
    assert [(o.kind, o.units) for o in new] == [("buy", 2.0), ("buy", 1.5)]
    assert new[1].amount == 120.4 and new[1].date == dt.date(2026, 12, 17)
    assert "✅ Registradas 2 operaciones." in fake.texts()[-1]
    assert load_state(Workspace.locate(home).state)["offers"] == {}
    press_labelled(fake, "✅ Ya lo he ejecutado")  # the offer was used
    bot.poll(0)
    assert fake.calls[-1] == ("answerCallbackQuery",
                              {"callback_query_id": "cb", "text": t("es", "expired")})


def test_a_wrong_figure_is_refused_at_its_step(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recomendar 600")
    bot.poll(0)
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    stale_skip = fake.buttons()[0][1]
    fake.message("1 100 2027-01-01")
    bot.poll(0)
    assert "es futura" in fake.sent()[-1]["text"] and "1/" in fake.sent()[-1]["text"]
    fake.message("1 200")  # +233 % from the last price: accepted, with a warning later
    bot.poll(0)
    fake.press(stale_skip)  # the skip of step 1, pressed after it was answered
    bot.poll(0)
    assert fake.calls[-1][1].get("text") == t("es", "expired")
    press_labelled(fake, "✖️ Cancelar")
    bot.poll(0)
    assert fake.texts()[-1] == t("es", "cancelled")
    fake.message("2")  # no session any more
    bot.poll(0)
    assert fake.texts()[-1] == t("es", "unknown_command")
    assert len(ledger_ops(home)) == 3


def test_skipping_everything_records_nothing(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recommend 600")
    bot.poll(0)
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    while fake.sent()[-1]["text"][0].isdigit():
        press_labelled(fake, "⏭ Omitir")
        bot.poll(0)
    assert fake.texts()[-1] == t("es", "flow_nothing")


def test_the_summary_warns_and_a_changed_log_writes_nothing(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recomendar 600")
    bot.poll(0)
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    fake.message("1 200")
    bot.poll(0)
    while fake.sent()[-1]["text"][0].isdigit():
        press_labelled(fake, "⏭ Omitir")
        bot.poll(0)
    assert "⚠️" in fake.sent()[-1]["text"] and "comprueba las participaciones" in fake.sent()[-1]["text"]
    with Workspace.locate(home).ledger.open("a") as fh:
        fh.write(f"2026-12-02,buy,{SCV},1,80\n")
    press_labelled(fake, "✅ Registrar todo")
    bot.poll(0)
    assert "changed since the preview" in fake.texts()[-1]
    assert len(ledger_ops(home)) == 4


def test_the_scheduled_orders_survive_a_restart(home: Path) -> None:
    when = dt.datetime(2027, 1, 5, 9, 0, 30, tzinfo=MADRID)
    web = Web(STEADY, day="2027-01-04")
    bot, fake, _ = make_bot(home, when, web)
    bot.tick()
    ((label, go),) = fake.buttons()
    assert label == "✅ Ya lo he ejecutado"
    later = when + dt.timedelta(days=2)
    bot2, fake2, _ = make_bot(home, later, web)
    fake2.press(go)
    bot2.poll(0)
    assert fake2.sent()[-1]["text"].startswith("1/")
    bot3, fake3, _ = make_bot(home, when + dt.timedelta(days=OFFER_DAYS + 1), web)
    fake3.updates.append({"update_id": 1})  # already read by bot2: ids go on growing
    fake3.press(go)
    bot3.poll(0)
    assert fake3.calls[-1][1].get("text") == t("es", "expired")


def test_a_transfer_is_recorded_out_then_in(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    order = OrderAdvice(kind="transfer", target=TREND, target_name="Trend fund", amount=900.0,
                        source=WORLD, source_name="World fund")
    reply = _Reply("orders")
    bot._offer_orders(reply, [order], CHAT)
    bot._send(CHAT, reply)
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    assert fake.sent()[-1]["text"].startswith("1/1 · Traspaso world → trend de ~900,00 €")
    fake.message("15 899,10")
    bot.poll(0)
    summary = fake.sent()[-1]["text"]
    assert "Salida de traspaso: 15 participaciones de world" in summary
    assert "Cuando las participaciones lleguen a trend" in summary
    press_labelled(fake, "✅ Registrar todo")
    bot.poll(0)
    assert ledger_ops(home)[-1].kind == "transfer_out"
    assert fake.texts()[-1].endswith(t("es", "recorded"))
    fake.message("/estado")
    bot.poll(0)
    assert "en tránsito" in fake.sent()[-1]["text"]
    press_labelled(fake, "📥 Ha llegado un traspaso")
    bot.poll(0)
    assert fake.sent()[-1]["text"].startswith("1/1 · Traspaso de 899,10 € de world a trend")
    fake.message("9 1 2")
    bot.poll(0)
    assert t("es", "answer_transfer_in") in fake.sent()[-1]["text"]
    fake.message("9")
    bot.poll(0)
    press_labelled(fake, "✅ Registrar todo")
    bot.poll(0)
    last = ledger_ops(home)[-1]
    assert (last.kind, last.isin, last.counterparty, last.units) == (
        "transfer_in", TREND, WORLD, 9.0)
    fake.message("/estado")
    bot.poll(0)
    assert fake.buttons() == []


def test_no_transfer_in_transit(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.press("ar:")
    bot.poll(0)
    assert fake.calls[-1] == ("answerCallbackQuery",
                              {"callback_query_id": "cb", "text": t("es", "flow_no_arrivals")})


def test_operations_are_appended_together_or_not_at_all(tmp_path: Path) -> None:
    plan = Plan.model_validate(tomllib.loads(PLAN))
    log = tmp_path / "ledger.csv"
    ops = [make_operation(plan, "buy", "world", 1.0, 60.0, dt.date(2026, 1, d)) for d in (1, 2)]
    with pytest.raises(LedgerChangedError):
        append_operations(ops, log, expected_digest="0" * 64)
    assert not log.exists()
    append_operations(ops, log, expected_digest=file_digest(log))
    assert load_ledger(log).operations == tuple(ops)


def test_three_buttons_go_one_per_row() -> None:
    fake = FakeTelegram()
    Telegram("TOKEN", post=fake).send(1, "hi", [("a", "1"), ("b", "2"), ("c", "3")])
    assert fake.sent()[0]["reply_markup"]["inline_keyboard"] == [
        [{"text": "a", "callback_data": "1"}], [{"text": "b", "callback_data": "2"}],
        [{"text": "c", "callback_data": "3"}]]


def test_tax_of_a_sale_in_the_chat(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    for text in ("/impuestos scv 10", "/tax scv 800 eur", "/impuestos scv 800€", "/impuestos scv",
                 "/impuestos trend 50"):
        fake.message(text)
    bot.poll(0)
    texts = fake.texts()
    assert texts[0].startswith("🧾 Vender 10 de 25 participaciones de scv a 80,0000 €")
    assert "Plusvalía: +200,00 €" in texts[0] and "Impuesto adicional estimado: 38,00 €" in texts[0]
    assert texts[1] == texts[2] and "Vender 10 de 25" in texts[1]
    assert texts[3] == t("es", "usage_tax")
    assert texts[4].startswith("❌") and "solo hay 20" in texts[4]
    assert len(load_ledger(Workspace.locate(home).ledger).operations) == 3
