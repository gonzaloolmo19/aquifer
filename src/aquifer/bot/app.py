"""The Telegram bot: commands, confirmations and the built-in schedule.

One process does everything: it long-polls Telegram for messages and, between
polls, runs the scheduled jobs that are due (:mod:`aquifer.schedule`). Its memory
(the last update read, the last slot of each job) is ``bot_state.json`` in the
data folder, so a restart neither repeats nor loses a reminder.

* Only the chats listed in ``config.toml`` are answered; others are ignored.
* Commands exist in English and Spanish (``/buy`` = ``/compra``) whatever the
  language of the messages.
* Nothing is written without a button press: an operation, an undo or a price
  held back is shown first, with *Confirm* and *Cancel* buttons valid for
  :data:`CONFIRM_MINUTES`. The operations log is written only if it has not
  changed since the preview.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from aquifer.advice import recommend
from aquifer.bookkeeping import OperationError, make_operation, pending_source, preview
from aquifer.bot.i18n import t
from aquifer.bot.render import (
    render_history,
    render_operation,
    render_preview,
    render_prices,
    render_recommendation,
    render_report,
    render_status,
)
from aquifer.bot.telegram import Button, Telegram, TelegramError
from aquifer.contracts.config import Config, Job, Language
from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.holdings import LedgerError, replay
from aquifer.io import (
    InputError,
    append_operation,
    file_digest,
    load_ledger,
    load_plan,
    load_prices,
    load_state,
    remove_last_operation,
    save_prices,
    save_state,
)
from aquifer.schedule import due_jobs
from aquifer.sources import Getter, update_prices, with_jumps_accepted
from aquifer.tasks import run_task
from aquifer.workspace import Workspace

__all__ = ["COMMANDS", "CONFIRM_MINUTES", "Bot", "discover_chats", "parse_date", "parse_number"]

log = logging.getLogger("aquifer.bot")

#: Minutes a confirmation button stays valid.
CONFIRM_MINUTES: Final = 15
#: Seconds Telegram holds a poll open when nothing happens.
POLL_SECONDS: Final = 30
#: Seconds between assets when fetching prices.
FETCH_PAUSE: Final = 1.0

Command = Literal[
    "help", "status", "recommend", "fetch", "buy", "sell", "transfer", "undo", "history"
]

#: Every accepted command name, English and Spanish, and what it does.
COMMANDS: Final[dict[str, Command]] = {
    "start": "help", "help": "help", "ayuda": "help",
    "status": "status", "estado": "status",
    "recommend": "recommend", "recomendar": "recommend",
    "fetch": "fetch", "precios": "fetch",
    "buy": "buy", "compra": "buy",
    "sell": "sell", "venta": "sell",
    "transfer": "transfer", "traspaso": "transfer",
    "undo": "undo", "deshacer": "undo",
    "history": "history", "historial": "history",
}

#: The menu shown by the Telegram client, per language.
MENU: Final[dict[Language, tuple[str, ...]]] = {
    "en": ("status", "recommend", "fetch", "buy", "sell", "transfer", "undo", "history", "help"),
    "es": ("estado", "recomendar", "precios", "compra", "venta", "traspaso", "deshacer",
           "historial", "ayuda"),
}

_OUT: Final = {"out", "salida"}
_IN: Final = {"in", "entrada"}


# ---------------------------------------------------------------------------- parsing


def parse_number(text: str) -> float:
    """A positive number, with a dot or a comma for decimals.

    With both, the last one is the decimal mark (``1.040,50`` and ``1,040.50``).

    Raises:
        ValueError: Not a positive finite number.
    """
    raw = text.strip()
    if "," in raw and "." in raw:
        decimal = "," if raw.rfind(",") > raw.rfind(".") else "."
        raw = raw.replace("." if decimal == "," else ",", "").replace(",", ".")
    else:
        raw = raw.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", raw):
        raise ValueError(text)
    value = float(raw)
    if not value > 0.0:
        raise ValueError(text)
    return value


def parse_date(text: str) -> dt.date:
    """``YYYY-MM-DD`` or ``DD/MM/YYYY``.

    Raises:
        ValueError: Neither.
    """
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", text):
        day, month, year = (int(x) for x in text.split("/"))
        return dt.date(year, month, day)
    return dt.date.fromisoformat(text)


def _is_date(text: str) -> bool:
    try:
        parse_date(text)
    except ValueError:
        return False
    return True


class _Usage(Exception):
    """The command's arguments are wrong; the message is a catalog key or a text."""


# ---------------------------------------------------------------------------- the bot


@dataclass(slots=True)
class _Pending:
    """A preview waiting for its button."""

    action: Literal["record", "undo", "prices"]
    chat_id: int
    expires: dt.datetime
    text: str
    operation: Operation | None = None
    digest: str = ""
    jumps: tuple[PriceQuote, ...] = ()
    message_id: int | None = None


@dataclass(slots=True)
class _Reply:
    text: str
    buttons: list[Button] = field(default_factory=list)
    pending: _Pending | None = None


class Bot:
    """The bot for one data folder.

    Args:
        ws: The data folder.
        config: Settings (chats, language, schedule).
        api: Telegram client.
        get: How to fetch a price page (``None`` disables price refreshes).
        clock: The current time, timezone-aware in the schedule's zone.
        pause: Seconds between assets when fetching prices.
    """

    def __init__(
        self,
        ws: Workspace,
        config: Config,
        api: Telegram,
        get: Getter | None,
        clock: Callable[[], dt.datetime],
        *,
        pause: float = FETCH_PAUSE,
    ) -> None:
        self.ws = ws
        self.config = config
        self.api = api
        self.get = get
        self.clock = clock
        self.pause = pause
        self.lang = config.telegram.language
        self.chats = frozenset(config.telegram.chat_ids)
        self.state = load_state(ws.state)
        self.pending: dict[str, _Pending] = {}

    # ------------------------------------------------------------------ main loop

    def run(self, stop: Callable[[], bool] = lambda: False,
            sleep: Callable[[float], None] = time.sleep) -> None:
        """Poll and run the schedule until ``stop()``; survive network failures."""
        try:
            self.api.set_commands(
                [(c, t(self.lang, f"menu_{COMMANDS[c]}")) for c in MENU[self.lang]]
            )
        except TelegramError as err:
            log.warning("could not set the command menu: %s", err)
        failures = 0
        while not stop():
            try:
                self.tick()
                self.poll(POLL_SECONDS)
                failures = 0
            except TelegramError as err:
                failures += 1
                wait = min(300.0, 5.0 * 2 ** (failures - 1))
                log.warning("Telegram unreachable (%s); retrying in %.0f s", err, wait)
                sleep(wait)

    def poll(self, timeout: int) -> None:
        """Read and handle the updates that arrive within ``timeout`` seconds."""
        offset = self.state.get("offset")
        updates = self.api.get_updates(offset if isinstance(offset, int) else None, timeout)
        for update in updates:
            try:
                self.handle(update)
            except TelegramError as err:
                if err.retry:
                    raise  # handled again after the pause; nothing was written twice
                log.warning("Telegram refused an answer: %s", err)
            except Exception:  # one bad update must not stop the bot
                log.exception("failed to handle an update")
            self.state["offset"] = int(update["update_id"]) + 1
            self._save()

    def tick(self) -> None:
        """Run every scheduled job that is due, and remember it."""
        now = self.clock()
        done = self.state.setdefault("jobs", {})
        try:
            plan = load_plan(self.ws.plan)
            day = plan.contribution.day_of_month if plan.contribution is not None else None
        except (InputError, OSError):
            day = None
        due = due_jobs(self.config.schedule, done, now, day)
        # A check due with a recommendation would repeat it: the recommendation says it all.
        covered = any(job.task == "recommend" for job, _ in due)
        for job, slot in sorted(due, key=lambda d: d[0].task != "recommend"):
            if not (covered and job.task == "check"):
                self._run_job(job, now.date())
            done[job.key] = slot.isoformat()
            self._save()

    def _error(self, err: Exception) -> str:
        detail = str(err.args[0]) if isinstance(err, KeyError) else str(err)
        plan = self._plan_or_none()
        return t(self.lang, "error", detail=plan.named(detail) if plan else detail)

    def _run_job(self, job: Job, today: dt.date) -> None:
        try:
            report = run_task(job.task, self.ws, today, self.get, pause=self.pause)
        except (InputError, OperationError, ValueError, OSError) as err:
            self._broadcast(_Reply(self._error(err)))
            return
        if job.task == "check" and not report.needs_attention:
            log.info("check: nothing needs attention")
            return
        reply = _Reply(render_report(self.lang, report))
        if report.prices is not None and report.prices.jumps:
            self._offer_jumps(reply, report.prices.jumps)
        self._broadcast(reply)

    def _broadcast(self, reply: _Reply) -> None:
        for chat in sorted(self.chats):
            try:
                self._send(chat, reply)
            except TelegramError as err:
                if err.retry:
                    raise  # the job stays due and runs again after the pause
                log.warning("could not write to chat %s: %s", chat, err)

    def _save(self) -> None:
        save_state(self.state, self.ws.state)

    # ------------------------------------------------------------------ updates

    def handle(self, update: dict[str, Any]) -> None:
        """Answer one update from Telegram."""
        if "callback_query" in update:
            self._button(update["callback_query"])
            return
        message = update.get("message") or {}
        chat = (message.get("chat") or {}).get("id")
        text = message.get("text")
        if not isinstance(chat, int) or not isinstance(text, str):
            return
        if chat not in self.chats:
            log.info("ignored a message from chat %s (not in chat_ids)", chat)
            return
        if not text.startswith("/"):
            self._send(chat, _Reply(t(self.lang, "unknown_command")))
            return
        self._send(chat, self.command(chat, text))

    def command(self, chat: int, text: str) -> _Reply:
        """The reply to a command line such as ``/buy world 3,5 1040``."""
        words = text.split()
        name = words[0][1:].split("@", 1)[0].lower()
        args = words[1:]
        what = COMMANDS.get(name)
        if what is None:
            return _Reply(t(self.lang, "unknown_command"))
        try:
            return self._dispatch(chat, what, args)
        except _Usage as err:
            key = str(err)
            return _Reply(t(self.lang, key) if key.startswith("usage_") else key)
        except (InputError, OperationError, ValueError, KeyError) as err:
            return _Reply(self._error(err))

    def _dispatch(self, chat: int, what: Command, args: list[str]) -> _Reply:
        if what == "help":
            plan = self._plan_or_none()
            names = ", ".join(plan.label(s.isin) for s in plan.assets) if plan else "-"
            return _Reply(t(self.lang, "help", assets=names))
        if what == "status":
            plan, rec = self._recommendation(0.0)
            return _Reply(render_status(self.lang, rec, plan))
        if what == "recommend":
            cash = None
            if args:
                cash = 0.0 if re.fullmatch(r"0+([.,]0*)?", args[0]) else self._amount(args[0])
            plan, rec = self._recommendation(cash)
            return _Reply(render_recommendation(self.lang, rec, plan))
        if what == "fetch":
            return self._fetch(chat)
        if what == "history":
            plan = load_plan(self.ws.plan)
            ops = load_ledger(self.ws.ledger).operations[-10:] if self.ws.ledger.exists() else ()
            return _Reply(render_history(self.lang, plan, ops))
        if what == "undo":
            return self._undo(chat)
        return self._record(chat, self._operation(what, args))

    def _plan_or_none(self) -> Plan | None:
        try:
            return load_plan(self.ws.plan)
        except (InputError, OSError):
            return None

    def _today(self) -> dt.date:
        return self.clock().date()

    def _amount(self, text: str) -> float:
        try:
            return parse_number(text)
        except ValueError:
            raise _Usage(t(self.lang, "bad_number", text=text)) from None

    def _recommendation(self, cash: float | None) -> tuple[Plan, Recommendation]:
        plan = load_plan(self.ws.plan)
        ledger = load_ledger(self.ws.ledger)
        prices = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        try:
            return plan, recommend(plan, ledger.operations, prices, self._today(), cash)
        except LedgerError as err:
            raise ledger.locate(err) from None

    def _fetch(self, chat: int) -> _Reply:
        plan = load_plan(self.ws.plan)
        if self.get is None:
            raise OperationError("price downloads are disabled")
        stored = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        update = update_prices(plan, stored, self.get, self._today(), pause=self.pause)
        if any(c.status == "updated" for c in update.changes) or not self.ws.prices.exists():
            save_prices(update.quotes, self.ws.prices)
        reply = _Reply(render_prices(self.lang, update, plan))
        if update.jumps:
            self._offer_jumps(reply, update.jumps, chat)
        return reply

    # ------------------------------------------------------------------ recording

    def _operation(self, what: Command, args: list[str]) -> Operation:
        plan = load_plan(self.ws.plan)
        date = self._today()
        if args and _is_date(args[-1]):
            date = parse_date(args.pop())
        if what in ("buy", "sell"):
            if len(args) != 3:
                raise _Usage(f"usage_{what}")
            kind: OperationKind = "buy" if what == "buy" else "sell"
            return make_operation(plan, kind, args[0], self._amount(args[1]),
                                  self._amount(args[2]), date)
        if not args or args[0].lower() not in _OUT | _IN:
            raise _Usage("usage_transfer")
        direction, rest = args[0].lower(), args[1:]
        if direction in _OUT:
            if len(rest) != 4:
                raise _Usage("usage_transfer")
            return make_operation(plan, "transfer_out", rest[0], self._amount(rest[2]),
                                  self._amount(rest[3]), date, counterparty=rest[1])
        if len(rest) not in (2, 3):
            raise _Usage("usage_transfer")
        target, units = rest[0], self._amount(rest[1])
        if len(rest) == 3:
            source = rest[2]
        else:
            ledger = load_ledger(self.ws.ledger)
            try:
                holdings = replay(ledger.operations)
            except LedgerError as err:
                raise ledger.locate(err) from None
            try:
                isin = plan.resolve(target).isin
            except KeyError as err:
                raise OperationError(err.args[0]) from None
            source = pending_source(plan, holdings, isin)
        return make_operation(plan, "transfer_in", target, units, None, date,
                              counterparty=source)

    def _record(self, chat: int, op: Operation) -> _Reply:
        plan = load_plan(self.ws.plan)
        digest = file_digest(self.ws.ledger)
        ops = load_ledger(self.ws.ledger).operations if self.ws.ledger.exists() else ()
        prices = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        pv = preview(plan, ops, prices, op, self._today())
        text = render_preview(self.lang, plan, pv)
        return self._ask(_Pending("record", chat, self._expiry(), text, op, digest),
                         t(self.lang, "confirm"))

    def _undo(self, chat: int) -> _Reply:
        if not self.ws.ledger.exists() or not (ledger := load_ledger(self.ws.ledger)).operations:
            return _Reply(t(self.lang, "nothing_to_undo"))
        plan = load_plan(self.ws.plan)
        last = ledger.operations[-1]
        shown = render_operation(self.lang, plan, last) if last.isin in plan.isins else (
            f"{last.kind} {last.units:g} {last.isin} {last.date}")
        text = t(self.lang, "undo_head", operation=shown)
        return self._ask(
            _Pending("undo", chat, self._expiry(), text, last, file_digest(self.ws.ledger)),
            t(self.lang, "undo_confirm"),
        )

    def _offer_jumps(self, reply: _Reply, jumps: Sequence[PriceQuote],
                     chat: int | None = None) -> None:
        """Add an *accept* button for prices held back for moving too much."""
        # chat 0: a scheduled message sent to every listed chat; any of them may answer.
        pending = _Pending("prices", chat or 0, self._expiry(), reply.text, jumps=tuple(jumps))
        token = self._remember(pending)
        reply.buttons = [(t(self.lang, "accept_prices"), f"ok:{token}")]
        reply.pending = pending

    def _ask(self, pending: _Pending, confirm: str) -> _Reply:
        token = self._remember(pending)
        return _Reply(pending.text,
                      [(confirm, f"ok:{token}"), (t(self.lang, "cancel"), f"no:{token}")],
                      pending)

    def _remember(self, pending: _Pending) -> str:
        now = self.clock()
        for key in [k for k, p in self.pending.items() if p.expires < now]:
            del self.pending[key]
        token = secrets.token_hex(6)
        self.pending[token] = pending
        return token

    def _expiry(self) -> dt.datetime:
        return self.clock() + dt.timedelta(minutes=CONFIRM_MINUTES)

    def _send(self, chat: int, reply: _Reply) -> None:
        message_id = self.api.send(chat, reply.text, reply.buttons)
        if reply.pending is not None:
            reply.pending.message_id = message_id

    # ------------------------------------------------------------------ buttons

    def _button(self, query: dict[str, Any]) -> None:
        message = query.get("message") or {}
        chat = (message.get("chat") or {}).get("id")
        if chat not in self.chats:
            log.info("ignored a button from chat %s (not in chat_ids)", chat)
            return
        action, _, token = str(query.get("data", "")).partition(":")
        pending = self.pending.pop(token, None)
        if pending is not None and pending.expires < self.clock():
            pending = None
        if pending is None or pending.chat_id not in (0, chat):
            self.api.answer(query["id"], t(self.lang, "expired"))
            return
        self.api.answer(query["id"])
        if action != "ok":
            outcome = t(self.lang, "cancelled")
        else:
            try:
                outcome = self._apply(pending)
            except (InputError, OperationError, ValueError) as err:
                outcome = self._error(err)
        message_id = message.get("message_id")
        if isinstance(message_id, int):
            self.api.edit(chat, message_id, f"{pending.text}\n\n{outcome}")
        else:
            self.api.send(chat, outcome)

    def _apply(self, pending: _Pending) -> str:
        if pending.action == "record":
            assert pending.operation is not None
            append_operation(pending.operation, self.ws.ledger, expected_digest=pending.digest)
            log.info("recorded %s %s", pending.operation.kind, pending.operation.isin)
            return t(self.lang, "recorded")
        if pending.action == "undo":
            remove_last_operation(self.ws.ledger, expected_digest=pending.digest)
            log.info("removed the last operation")
            return t(self.lang, "removed")
        stored = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        save_prices(with_jumps_accepted(stored, pending.jumps), self.ws.prices)
        log.info("accepted %d held-back prices", len(pending.jumps))
        return t(self.lang, "prices_accepted")


def discover_chats(api: Telegram, timeout: int, lang: Language = "en") -> list[tuple[int, str]]:
    """For ``aquifer bot setup``: the chats that wrote to the bot, told their id.

    Each chat that sends a message within ``timeout`` seconds gets its id as a
    reply. The updates are then marked as read.
    """
    found: dict[int, str] = {}
    offset: int | None = None
    deadline = time.monotonic() + timeout
    while True:
        remaining = int(deadline - time.monotonic())
        if remaining <= 0:
            break
        for update in api.get_updates(offset, min(remaining, POLL_SECONDS)):
            offset = int(update["update_id"]) + 1
            chat = (update.get("message") or {}).get("chat") or {}
            if isinstance(chat.get("id"), int) and chat["id"] not in found:
                name = chat.get("username") or chat.get("title") or chat.get("first_name") or ""
                found[chat["id"]] = str(name)
                api.send(chat["id"], t(lang, "chat_id", chat_id=chat["id"]))
        if found:
            break
    if offset is not None:
        api.get_updates(offset, 0)
    return sorted(found.items())
