"""Regressions of the December 2026 review: KNOWN_ISSUES N28 to N38.

Each test reproduces a fault found by running the program, not by reading it: a damaged
log, figures recorded against the wrong asset, a bot that stopped, orders nobody can place.
"""

from __future__ import annotations

import datetime as dt
import http.client
import math
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from test_bot import (
    CHAT,
    FRIDAY,
    LEDGER,
    MADRID,
    PLAN,
    PRICES,
    SCV,
    STEADY,
    TREND,
    WORLD,
    FakeTelegram,
    Web,
    ledger_ops,
    make_bot,
    press_labelled,
)

from aquifer.advice import _in_cents, recommend
from aquifer.bookkeeping import make_operation, preview
from aquifer.bot.app import Bot
from aquifer.bot.flow import parse_amount, parse_number
from aquifer.bot.telegram import Telegram, TelegramError
from aquifer.cli import main
from aquifer.contracts.config import Config
from aquifer.contracts.ledger import Operation
from aquifer.contracts.recommendation import Recommendation
from aquifer.holdings import Disposal
from aquifer.io import (
    InputError,
    append_operation,
    load_config,
    load_ledger,
    load_plan,
    load_prices,
    parse_plan,
    remove_last_operation,
)
from aquifer.planning import check_plan
from aquifer.portfolio import Order
from aquifer.service import Service
from aquifer.sources import SourceError, http_get, update_prices
from aquifer.tasks import run_task
from aquifer.tax import repurchase_blocks_loss
from aquifer.valuation import EmptyPortfolioError
from aquifer.workspace import Workspace, init_workspace

DAY = dt.date(2026, 12, 18)
HEADER = "date,kind,isin,units,amount,counterparty,note\n"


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


def advise(rows: str, cash: float, day: dt.date = DAY) -> Recommendation:
    ops = []
    for row in rows.strip().splitlines():
        date, kind, isin, units, amount, other = (row.split(",") + [""])[:6]
        ops.append(Operation.model_validate({
            "date": date, "kind": kind, "isin": isin, "units": units,
            "amount": amount or None, "counterparty": other or None}))
    prices = [q.model_copy(update={"date": day}) for q in _prices()]
    return recommend(parse_plan(PLAN), ops, prices, day, cash)


def _prices() -> list[Any]:
    from aquifer.contracts.prices import PriceQuote

    return [PriceQuote(isin=i, date=DAY, price=p) for i, p in STEADY.items()]


# ------------------------------------------------------------------ the log (N28, N34)


def test_a_note_never_breaks_its_row(tmp_path: Path) -> None:
    path = tmp_path / "ledger.csv"
    path.write_text(LEDGER)
    for n, note in enumerate(("one\ntwo", "a\r\nb", "x\u2028y", 'say "hi"\n, ok')):
        append_operation(Operation(date=DAY, kind="buy", isin=WORLD, units=1, amount=60 + n,
                                   note=note), path)
    assert [o.note for o in load_ledger(path).operations[3:]] == [
        "one two", "a b", "x y", 'say "hi" , ok']
    assert len(path.read_text().splitlines()) == 1 + 3 + 4


def test_undo_removes_the_whole_of_a_hand_written_row(tmp_path: Path) -> None:
    """It used to leave the opening quote behind, which then swallowed the next operation."""
    path = tmp_path / "ledger.csv"
    before = HEADER + f'2025-01-10,buy,{WORLD},1,50,,"old\u2028note"\n# a comment\n'
    path.write_text(before + f'2025-02-10,buy,{WORLD},2,100,,"first\nsecond"\n\n')
    assert load_ledger(path).spans == ((2, 2), (4, 5))
    removed, _ = remove_last_operation(path)
    assert removed.units == 2 and path.read_text() == before + "\n"
    append_operation(Operation(date=DAY, kind="buy", isin=WORLD, units=3, amount=180), path)
    assert [o.units for o in load_ledger(path).operations] == [1, 3]


def test_a_file_that_is_not_utf8_is_an_input_error(home: Path) -> None:
    ws = Workspace.locate(home)
    ws.plan.write_bytes(PLAN.replace("World fund", "Fondo español").encode("latin-1"))
    with pytest.raises(InputError, match=r"plan.toml:\d+: not UTF-8"):
        load_plan(ws.plan)
    ws.ledger.write_bytes((HEADER + f"2025-01-10,buy,{WORLD},1,50,,año\n").encode("latin-1"))
    with pytest.raises(InputError, match="ledger.csv:2: not UTF-8"):
        load_ledger(ws.ledger)
    ws.config.write_bytes("# año\n".encode("latin-1"))
    with pytest.raises(InputError, match="config.toml:1: not UTF-8"):
        load_config(ws.config)
    bot = Bot(ws, make_config(), Telegram("TOKEN", post=FakeTelegram()), Web(STEADY),
              lambda: FRIDAY, pause=0.0)
    bot.tick()  # says so in the chat, and goes on


def make_config() -> Any:
    from aquifer.contracts.config import Config

    return Config.model_validate({"telegram": {"chat_ids": [CHAT]}})


# ------------------------------------------------------------------ prices (N29, N33)


def test_an_unusable_price_fails_its_asset_only() -> None:
    update = update_prices(parse_plan(PLAN), (), Web({**STEADY, SCV: 0.0}), DAY)
    assert [c.status for c in update.changes] == ["updated", "updated", "failed"]
    assert "justetf: unusable price" in update.changes[2].detail


def test_a_cut_answer_is_a_source_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Cut:
        def __enter__(self) -> Cut:
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            raise http.client.IncompleteRead(b"half")

    monkeypatch.setattr(urllib.request, "urlopen", lambda *_, **__: Cut())
    monkeypatch.setattr("aquifer.sources.http.time.sleep", lambda _: None)
    with pytest.raises(SourceError, match="cannot reach"):
        http_get("https://example.invalid")
    with pytest.raises(TelegramError) as err:
        Telegram("TOKEN").call("getMe", {})
    assert err.value.retry


def test_the_check_speaks_when_a_price_stops_changing(home: Path) -> None:
    ws = Workspace.locate(home)
    frozen = Web(STEADY, "2026-12-17")
    assert not run_task("check", ws, dt.date(2026, 12, 24), frozen).needs_attention
    report = run_task("check", ws, dt.date(2026, 12, 25), frozen)
    assert report.needs_attention and len(report.stale_prices) == 3
    service = Service(ws, lambda: dt.datetime(2026, 12, 25, 9), frozen, pause=0.0)
    check = service.check()
    assert "the price of scv has not changed since 2026-12-17" in check.reasons
    assert "The price of scv has not changed since 2026-12-17" in check.summary
    # A price that could not be refreshed is reported once, as a failure.
    broken = run_task("check", ws, dt.date(2026, 12, 25), Web({**STEADY, SCV: None}, "2026-12-17"))
    assert {a.isin for a in broken.stale_prices} == {WORLD, TREND}


# ------------------------------------------------------------------ the bot (N30 to N32)


def flaky(fake: FakeTelegram, method: str, answer: dict[str, Any] | None = None) -> Telegram:
    """Telegram whose first call to ``method`` fails: ``answer``, or a network failure."""
    left = [1]

    def post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if url.endswith(method) and left:
            left.pop()
            if answer is None:
                raise OSError("network down")
            return answer
        return fake(url, payload, timeout)

    return Telegram("TOKEN", post=post)


def test_an_old_button_still_does_its_job(home: Path) -> None:
    """Telegram refuses to acknowledge a button pressed a while ago; the purchase was lost."""
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/compra world 1 60")
    bot.poll(0)
    fake.press(fake.buttons()[0][1])
    bot.api = flaky(fake, "answerCallbackQuery",
                    {"ok": False, "error_code": 400, "description": "query is too old"})
    bot.poll(0)
    assert len(ledger_ops(home)) == 4
    assert "Registrado" in fake.texts()[-1]


def test_an_outage_after_recording_repeats_only_the_answer(home: Path) -> None:
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/compra world 1 60")
    bot.poll(0)
    fake.press(fake.buttons()[0][1])
    bot.api = flaky(fake, "editMessageText")
    with pytest.raises(TelegramError):
        bot.poll(0)
    bot.poll(0)
    assert len(ledger_ops(home)) == 4
    assert "Registrado" in fake.texts()[-1]
    assert not any("caducado" in str(p.get("text")) for m, p in fake.calls
                   if m == "answerCallbackQuery")


def test_an_answer_is_never_used_for_two_assets(home: Path) -> None:
    """The figures typed for one order were also taken for the next after an outage."""
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recomendar 3000")
    bot.poll(0)
    press_labelled(fake, "✅ Ya lo he ejecutado")
    bot.poll(0)
    fake.message("5 300")
    bot.api = flaky(fake, "sendMessage")
    with pytest.raises(TelegramError):
        bot.poll(0)
    bot.poll(0)
    assert [(o.isin, o.units) for o in bot.sessions[CHAT].collected] == [(WORLD, 5.0)]
    assert fake.texts()[-1].startswith("2/3")


def test_a_fault_in_a_scheduled_task_does_not_stop_the_bot(home: Path) -> None:
    def broken(url: str) -> bytes:
        raise RuntimeError("unexpected")

    bot, fake, _ = make_bot(home, dt.datetime(2027, 1, 5, 9, 1, tzinfo=MADRID))
    bot.get = broken
    bot.run(stop=iter([False, False, True]).__next__, sleep=lambda _: None)
    assert sum("RuntimeError: unexpected" in text for text in fake.texts()) == 1


@pytest.mark.parametrize(("text", "value"), [
    ("1.040", 1040), ("1,040", 1040), ("12.500", 12500), ("1.000.000", 1e6), ("1.040,50", 1040.5),
    ("1040.5", 1040.5), ("350,25", 350.25), ("0.125", 0.125), ("500", 500)])
def test_thousands_in_an_amount(text: str, value: float) -> None:
    assert parse_amount(text) == value


def test_units_keep_their_three_decimals(home: Path) -> None:
    assert parse_number("5.263") == 5.263
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/compra world 17.333 1.040")
    bot.poll(0)
    fake.press(fake.buttons()[0][1])
    bot.poll(0)
    last = ledger_ops(home)[-1]
    assert (last.units, last.amount) == (17.333, 1040.0)


# ------------------------------------------------------------------ nothing held yet (N35)


def test_an_empty_portfolio_is_not_an_error(home: Path, capsys: pytest.CaptureFixture[str]
                                            ) -> None:
    ws = Workspace.locate(home)
    ws.ledger.write_text(HEADER)
    where = ["--home", str(home)]
    assert main(["notify", "check", "--stdout", "--no-fetch", *where]) == 0
    assert capsys.readouterr().out == ""
    assert main(["status", *where]) == 0
    assert "Nothing is held yet" in capsys.readouterr().out
    assert main(["notify", "recommend", "--stdout", "--no-fetch", *where]) == 0
    assert "500,00" in capsys.readouterr().out  # the first contribution is advised as usual
    bot, fake, _ = make_bot(home, dt.datetime(2026, 12, 21, 9, 1, tzinfo=MADRID))
    bot.tick()  # Monday: the weekly check
    assert fake.texts() == []
    fake.message("/estado")
    bot.poll(0)
    assert "Aún no hay nada" in fake.texts()[-1]
    with pytest.raises(EmptyPortfolioError):
        recommend(load_plan(ws.plan), (), load_prices(ws.prices), DAY, 0.0)


def test_a_first_plan_needs_no_contribution() -> None:
    bare = PLAN.replace("[contribution]\namount = 500.0\nday_of_month = 5\n", "")
    result = check_plan(bare, None, (), (), DAY)
    assert result.valid and result.recommendation is None
    collapsed = check_plan(bare.replace("transfer_cost = 0.0008", ""), None, (), (), DAY)
    assert not collapsed.valid and "cost" in collapsed.problems[0]


# ------------------------------------------------------------------ orders (N36, N37, M3)


def test_a_transfer_of_money_still_in_transit_is_flagged() -> None:
    held = f"2025-01-10,buy,{WORLD},100,5000\n2025-01-10,buy,{SCV},25,1500\n"
    rec = advise(held + f"2026-12-17,transfer_out,{WORLD},60,3600,{TREND}", 0.0)
    assert rec.has_transfers
    assert any("cannot be placed in full yet: only 0.00 EUR" in w for w in rec.warnings)
    rec = advise(held + f"2025-01-10,buy,{TREND},36,3600", 0.0)
    assert rec.has_transfers and not any("in full" in w for w in rec.warnings)


def test_orders_are_whole_cents_that_add_up() -> None:
    rng = np.random.default_rng(3)
    for _ in range(500):
        cash = round(float(rng.uniform(0.01, 5000)), 2)
        parts = rng.dirichlet(np.full(int(rng.integers(1, 8)), 0.2)) * cash
        moved = float(rng.uniform(0, 100))
        orders = [Order("transfer", "a", moved, "b"),
                  *(Order("contribution", str(i), float(p)) for i, p in enumerate(parts))]
        out = _in_cents(orders, cash)
        assert all(math.isclose(o.amount * 100, round(o.amount * 100)) for o in out)
        assert all(o.amount >= 0.01 for o in out)
        fresh = [o for o in out if o.kind == "contribution"]
        assert round(sum(o.amount for o in fresh), 2) == cash
        assert all(abs(o.amount - parts[int(o.target)]) <= 0.01 for o in fresh)
        assert all(o.amount <= moved + 1e-8 for o in out if o.kind == "transfer")


def test_loss_window() -> None:
    def sale(day: dt.date, gain: float) -> Disposal:
        return Disposal(day, SCV, DAY, 1.0, 100.0 + gain, 100.0)

    sold = [sale(dt.date(2026, 12, 31), -20.0)]
    end = dt.date(2027, 2, 28)  # two months after 31 December
    assert repurchase_blocks_loss(sold, SCV, "etf", end) == dt.date(2026, 12, 31)
    assert repurchase_blocks_loss(sold, SCV, "etf", end + dt.timedelta(days=1)) is None
    assert repurchase_blocks_loss(sold, SCV, "fund", dt.date(2027, 12, 31)) is not None
    assert repurchase_blocks_loss(sold, SCV, "etf", dt.date(2026, 12, 30)) is None
    assert repurchase_blocks_loss(sold, WORLD, "etf", end) is None
    # One sale of two lots counts by its net result.
    assert repurchase_blocks_loss([*sold, sale(sold[0].date, 25.0)], SCV, "etf", end) is None


def test_buying_back_after_a_loss_is_flagged() -> None:
    log = (f"2025-01-10,buy,{WORLD},100,5000\n2025-01-10,buy,{TREND},20,1800\n"
           f"2025-01-10,buy,{SCV},25,2500\n2026-12-01,sell,{SCV},10,800")
    rec = advise(log, 500.0)
    assert {o.target for o in rec.orders} == {SCV}
    assert any("sold at a loss on 2026-12-01" in w for w in rec.warnings)
    later = advise(log, 500.0, dt.date(2027, 2, 2))
    assert not any("at a loss" in w for w in later.warnings)
    plan = parse_plan(PLAN)
    ops = [Operation(date=dt.date(2025, 1, 10), kind="buy", isin=SCV, units=25, amount=2500),
           Operation(date=dt.date(2026, 12, 1), kind="sell", isin=SCV, units=10, amount=800)]
    pv = preview(plan, ops, (), make_operation(plan, "buy", "scv", 1, 80, DAY), DAY)
    assert any("defers that loss" in w for w in pv.warnings)


# ------------------------------------------------------- N38: an outage between two chats


def test_an_outage_half_way_does_not_repeat_the_message_to_the_first_chat(home: Path) -> None:
    other = CHAT + 1
    config = Config.model_validate({"timezone": "Europe/Madrid", "telegram": {
        "chat_ids": [CHAT, other], "language": "es"}})
    when = dt.datetime(2027, 1, 5, 9, 0, 30, tzinfo=MADRID)
    web = Web(STEADY, day="2027-01-04")
    bot, fake, _ = make_bot(home, when, web, config)

    def second_chat_fails(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if payload.get("chat_id") == other:
            raise OSError("network down")
        return fake(url, payload, timeout)

    bot.api = Telegram("TOKEN", post=second_chat_fails)
    for _ in range(2):
        with pytest.raises(TelegramError):
            bot.tick()
    assert [m["chat_id"] for m in fake.sent()] == [CHAT]

    # Even after a restart, only the chat left out gets the message, once.
    later, fake2, _ = make_bot(home, when + dt.timedelta(minutes=5), web, config)
    later.tick()
    later.tick()
    assert [m["chat_id"] for m in fake2.sent()] == [other]
    assert "told" not in later.state


# ------------------------------------------------------- errors a new user meets (N41, N42)

LONE_FUND = f"""\
schema_version = 1
[[assets]]
isin = "{WORLD}"
name = "World fund"
alias = "world"
kind = "fund"
target_weight = 0.8
[[assets]]
isin = "{SCV}"
name = "ETF"
kind = "etf"
target_weight = 0.2
cost = 0.0005
"""


def test_a_single_fund_without_costs_is_told_the_setting_that_works(home: Path) -> None:
    ws = Workspace.locate(home)
    ws.plan.write_text(LONE_FUND)
    ws.ledger.write_text(f"date,kind,isin,units,amount\n2025-01-10,buy,{WORLD},10,500\n")
    bot, fake, _ = make_bot(home, FRIDAY)
    fake.message("/recomendar 500")
    bot.poll(0)
    assert "operar con world no cuesta nada" in fake.texts()[0]
    assert "fixed_cost = 2.0" in fake.texts()[0]
    # Doing what it says is enough; the other cost, which the engine also names, is not.
    ws.plan.write_text(LONE_FUND.replace("[[assets]]", "[policy]\ntransfer_cost = 0.0008\n"
                                         "[[assets]]", 1))
    assert main(["recommend", "500", "--home", str(home)]) == 2
    ws.plan.write_text(LONE_FUND.replace("[[assets]]", "[policy]\nfixed_cost = 2.0\n"
                                         "[[assets]]", 1))
    assert main(["recommend", "500", "--home", str(home)]) == 0


def test_a_template_plan_says_what_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    init_workspace(tmp_path)
    assert main(["status", "--home", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "plan.toml has no assets yet" in err and "Field required" not in err


# ------------------------------------------------------------- several writers at once (N14)

WRITER = """
import datetime as dt, sys
from pathlib import Path
from aquifer.contracts.ledger import Operation
from aquifer.io import append_operations
log, who = Path(sys.argv[1]), int(sys.argv[2])
sys.stdin.readline()  # everyone starts at the same time
for n in range(8):
    append_operations([Operation(date=dt.date(2026, 1, 1 + n), kind="buy", isin="ZZ0000000016",
                                 units=who * 100.0 + n + 1.0, amount=1.0)], log)
"""


def test_operations_written_at_the_same_time_are_all_kept(tmp_path: Path) -> None:
    """The lock on the log, with real processes. It has one implementation per system."""
    log = tmp_path / "ledger.csv"
    writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(log), str(who)],
                                stdin=subprocess.PIPE) for who in range(4)]
    for w in writers:
        assert w.stdin is not None
        w.stdin.write(b"go\n")
        w.stdin.flush()
    for w in writers:
        w.communicate(timeout=120)
        assert w.returncode == 0
    units = sorted(op.units for op in load_ledger(log).operations)
    assert units == [who * 100.0 + n + 1.0 for who in range(4) for n in range(8)]
