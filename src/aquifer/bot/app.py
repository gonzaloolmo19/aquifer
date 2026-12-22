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
* Guided recording (:mod:`aquifer.bot.flow`): a message with orders carries an
  *I've executed these* button, valid for :data:`OFFER_DAYS`. It asks for the
  real figures of each order, then shows them all for one confirmation. An
  *A transfer arrived* button does the same for fund transfers in transit.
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
from aquifer.bookkeeping import (
    OperationError,
    Preview,
    make_operation,
    pending_source,
    preview,
    simulate_sale,
)
from aquifer.bot.flow import (
    AnswerError,
    Step,
    parse_amount,
    parse_answer,
    parse_date,
    parse_number,
    steps_for_arrivals,
    steps_for_orders,
)
from aquifer.bot.i18n import say, t
from aquifer.bot.render import (
    render_batch,
    render_history,
    render_operation,
    render_preview,
    render_prices,
    render_recommendation,
    render_report,
    render_status,
    render_step,
    render_tax,
    render_withdrawal,
)
from aquifer.bot.telegram import Button, Telegram, TelegramError
from aquifer.contracts.config import Config, Job, Language
from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import OrderAdvice, Recommendation
from aquifer.holdings import LedgerError, replay
from aquifer.io import (
    InputError,
    append_operations,
    file_digest,
    load_ledger,
    load_plan,
    load_prices,
    load_state,
    remove_last_operation,
    save_prices,
    save_state,
)
from aquifer.notices import Notice
from aquifer.schedule import due_jobs
from aquifer.sources import Getter, update_prices, with_jumps_accepted
from aquifer.tasks import run_task
from aquifer.valuation import EmptyPortfolioError, ValuationError
from aquifer.withdraw import Assumptions, withdraw
from aquifer.workspace import Workspace

__all__ = [
    "COMMANDS",
    "CONFIRM_MINUTES",
    "OFFER_DAYS",
    "SESSION_MINUTES",
    "Bot",
    "discover_chats",
    "parse_date",
    "parse_number",
]

log = logging.getLogger("aquifer.bot")

#: Minutes a confirmation button stays valid.
CONFIRM_MINUTES: Final = 15
#: Days the *I've executed these* button of a message with orders stays valid.
OFFER_DAYS: Final = 14
#: Minutes of silence after which a guided recording is dropped.
SESSION_MINUTES: Final = 30
#: Seconds Telegram holds a poll open when nothing happens.
POLL_SECONDS: Final = 30
#: Seconds between assets when fetching prices.
FETCH_PAUSE: Final = 1.0

Command = Literal[
    "help", "status", "recommend", "fetch", "buy", "sell", "transfer", "undo", "history", "tax",
    "withdraw",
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
    "tax": "tax", "impuestos": "tax",
    "withdraw": "withdraw", "retirar": "withdraw",
}

#: The menu shown by the Telegram client, per language.
MENU: Final[dict[Language, tuple[str, ...]]] = {
    "en": ("status", "recommend", "fetch", "buy", "sell", "transfer", "undo", "history", "tax",
           "withdraw", "help"),
    "es": ("estado", "recomendar", "precios", "compra", "venta", "traspaso", "deshacer",
           "historial", "impuestos", "retirar", "ayuda"),
}

_OUT: Final = {"out", "salida"}
_IN: Final = {"in", "entrada"}


# ---------------------------------------------------------------------------- parsing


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
    operations: tuple[Operation, ...] = ()
    digest: str = ""
    jumps: tuple[PriceQuote, ...] = ()
    message_id: int | None = None
    offer: str | None = None  # the offer of orders this records, removed once written


@dataclass(slots=True)
class _Session:
    """A guided recording in progress in one chat."""

    token: str
    steps: list[Step]
    expires: dt.datetime
    offer: str | None = None
    position: int = 0
    collected: list[Operation] = field(default_factory=list)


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
        self.sessions: dict[int, _Session] = {}
        # What an update was answered with, until Telegram accepts it: (update id, send).
        self._unsent: tuple[object, Callable[[], None]] | None = None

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
                    raise  # read again after the pause: only the answer is repeated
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
                self._run_job(job, slot, now.date())
            done[job.key] = slot.isoformat()
            self.state.pop("told", None)
            self._save()

    def _error(self, err: Exception) -> str:
        first = err.args[0] if err.args else None
        if isinstance(err, (InputError, ValuationError)):
            detail = "\n".join(say(self.lang, p) for p in err.problems)
        elif isinstance(first, Notice):
            detail = say(self.lang, first)
        else:
            detail = str(first) if isinstance(err, KeyError) else str(err)
        plan = self._plan_or_none()
        return t(self.lang, "error", detail=plan.named(detail) if plan else detail)

    def _run_job(self, job: Job, slot: dt.datetime, today: dt.date) -> None:
        run = f"{job.key} {slot.isoformat()}"
        try:
            report = run_task(job.task, self.ws, today, self.get, pause=self.pause)
        except EmptyPortfolioError:
            log.info("%s: nothing is held yet", job.task)
            return
        except (InputError, OperationError, ValueError, OSError) as err:
            self._broadcast(run, _Reply(self._error(err)))
            return
        except Exception as err:  # a fault of aquifer: say it once per slot and stay alive
            log.exception("the scheduled task %s failed", job.task)
            self._broadcast(run, _Reply(self._error(RuntimeError(f"{type(err).__name__}: {err}"))))
            return
        if job.task == "check" and not report.needs_attention:
            log.info("check: nothing needs attention")
            return
        reply = _Reply(render_report(self.lang, report))
        rec = report.recommendation
        if job.task == "recommend" or rec.has_transfers:
            self._offer_orders(reply, rec.orders)
        if report.stale_transfers:
            reply.buttons.append((t(self.lang, "flow_arrived"), "ar:"))
        if report.prices is not None and report.prices.jumps:
            self._offer_jumps(reply, report.prices.jumps)
        self._broadcast(run, reply)

    def _broadcast(self, run: str, reply: _Reply) -> None:
        """Send ``reply`` to every chat; ``run`` names the job and slot it belongs to.

        If Telegram fails half way the job stays due and runs again after the pause, so the
        chats already told are kept in the state file and skipped then.
        """
        told = self.state.get("told")
        if not isinstance(told, dict) or told.get("run") != run:
            told = self.state["told"] = {"run": run, "chats": []}
        for chat in sorted(self.chats - set(told["chats"])):
            try:
                self._send(chat, reply)
            except TelegramError as err:
                if err.retry:
                    raise
                log.warning("could not write to chat %s: %s", chat, err)
            told["chats"].append(chat)
            self._save()

    def _save(self) -> None:
        save_state(self.state, self.ws.state)

    # ------------------------------------------------------------------ updates

    def handle(self, update: dict[str, Any]) -> None:
        """Answer one update from Telegram.

        An update is read again when the network fails while answering it. What it asked for
        is already done by then, so only the answer is sent again.
        """
        key = update.get("update_id")
        if self._unsent is not None and self._unsent[0] == key:
            self._deliver(key, self._unsent[1])
            return
        if "callback_query" in update:
            self._button(key, update["callback_query"])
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
            session = self.sessions.get(chat)
            if session is not None and session.expires >= self.clock():
                try:
                    reply = self._answer(chat, session, text)
                except (InputError, OperationError, ValueError) as err:
                    reply = _Reply(self._error(err))
            else:
                reply = _Reply(t(self.lang, "unknown_command"))
        else:
            reply = self.command(chat, text)
        self._deliver(key, lambda: self._send(chat, reply))

    def _deliver(self, key: object, send: Callable[[], None]) -> None:
        """Send the answer to update ``key``, remembering it until Telegram accepts it."""
        self._unsent = (key, send)
        send()
        self._unsent = None

    def _ack(self, query: dict[str, Any], text: str | None = None) -> None:
        """Stop the spinner of a pressed button. Cosmetic: Telegram refuses it for a button
        pressed a while ago, and that must not undo what the button does."""
        try:
            self.api.answer(query["id"], text)
        except TelegramError as err:
            log.info("button not acknowledged: %s", err)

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
        except EmptyPortfolioError:
            return _Reply(t(self.lang, "nothing_held"))
        except (InputError, OperationError, ValueError, KeyError) as err:
            return _Reply(self._error(err))

    def _dispatch(self, chat: int, what: Command, args: list[str]) -> _Reply:
        if what == "help":
            plan = self._plan_or_none()
            names = ", ".join(plan.label(s.isin) for s in plan.assets) if plan else "-"
            return _Reply(t(self.lang, "help", assets=names))
        if what == "status":
            plan, rec = self._recommendation(0.0)
            reply = _Reply(render_status(self.lang, rec, plan))
            if any(a.in_transit for a in rec.assets):
                reply.buttons.append((t(self.lang, "flow_arrived"), "ar:"))
            return reply
        if what == "recommend":
            cash = None
            if args:
                cash = 0.0 if re.fullmatch(r"0+([.,]0*)?", args[0]) else self._euros(args[0])
            plan, rec = self._recommendation(cash)
            reply = _Reply(render_recommendation(self.lang, rec, plan))
            self._offer_orders(reply, rec.orders, chat)
            return reply
        if what == "fetch":
            return self._fetch(chat)
        if what == "history":
            plan = load_plan(self.ws.plan)
            ops = load_ledger(self.ws.ledger).operations[-10:] if self.ws.ledger.exists() else ()
            return _Reply(render_history(self.lang, plan, ops))
        if what == "undo":
            return self._undo(chat)
        if what == "tax":
            return self._tax(args)
        if what == "withdraw":
            return self._withdraw(args)
        return self._record(chat, self._operation(what, args))

    def _tax(self, args: list[str]) -> _Reply:
        """``/tax ASSET UNITS`` or ``/tax ASSET 1000 EUR`` (also ``1000€``)."""
        words = [w for w in args if w.lower() not in ("€", "eur", "euros")]
        in_eur = len(words) < len(args) or (len(words) == 2 and words[1].endswith("€"))
        if len(words) != 2:
            raise _Usage("usage_tax")
        value = (self._euros if in_eur else self._amount)(words[1].rstrip("€"))
        plan = load_plan(self.ws.plan)
        ops = load_ledger(self.ws.ledger).operations
        prices = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        sim = simulate_sale(plan, ops, prices, words[0], self._today(),
                            units=None if in_eur else value, amount=value if in_eur else None)
        return _Reply(render_tax(self.lang, plan, sim))

    def _withdraw(self, args: list[str]) -> _Reply:
        """``/withdraw 5000`` or ``/withdraw 5000 10`` (years the rest stays invested)."""
        words = [w.rstrip("€") for w in args if w.lower() not in ("€", "eur", "euros")]
        if len(words) not in (1, 2):
            raise _Usage("usage_withdraw")
        amount = self._euros(words[0])
        later = Assumptions(self._amount(words[1])) if len(words) == 2 else Assumptions()
        plan = load_plan(self.ws.plan)
        ledger = load_ledger(self.ws.ledger)
        prices = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        try:
            advice = withdraw(plan, ledger.operations, prices, amount, self._today(), later)
        except LedgerError as err:
            raise ledger.locate(err) from None
        return _Reply(render_withdrawal(self.lang, plan, advice))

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

    def _euros(self, text: str) -> float:
        try:
            return parse_amount(text)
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
                                  self._euros(args[2]), date)
        if not args or args[0].lower() not in _OUT | _IN:
            raise _Usage("usage_transfer")
        direction, rest = args[0].lower(), args[1:]
        if direction in _OUT:
            if len(rest) != 4:
                raise _Usage("usage_transfer")
            return make_operation(plan, "transfer_out", rest[0], self._amount(rest[2]),
                                  self._euros(rest[3]), date, counterparty=rest[1])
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
        return self._ask(_Pending("record", chat, self._expiry(), text, (op,), digest),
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
            _Pending("undo", chat, self._expiry(), text, (last,), file_digest(self.ws.ledger)),
            t(self.lang, "undo_confirm"),
        )

    def _offer_jumps(self, reply: _Reply, jumps: Sequence[PriceQuote],
                     chat: int | None = None) -> None:
        """Add an *accept* button for prices held back for moving too much."""
        # chat 0: a scheduled message sent to every listed chat; any of them may answer.
        pending = _Pending("prices", chat or 0, self._expiry(), reply.text, jumps=tuple(jumps))
        token = self._remember(pending)
        reply.buttons.append((t(self.lang, "accept_prices"), f"ok:{token}"))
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

    # ------------------------------------------------------------------ guided recording

    def _offer_orders(self, reply: _Reply, orders: Sequence[OrderAdvice],
                      chat: int | None = None) -> None:
        """Add an *I've executed these* button; the orders are kept in the state file."""
        if not orders:
            return
        now = self.clock()
        offers: dict[str, Any] = self.state.setdefault("offers", {})
        for key in [k for k, o in offers.items() if self._expired(o.get("expires"), now)]:
            del offers[key]
        token = secrets.token_hex(6)
        offers[token] = {
            "chat": chat or 0,
            "expires": (now + dt.timedelta(days=OFFER_DAYS)).isoformat(),
            "orders": [o.model_dump(mode="json") for o in orders],
        }
        reply.buttons.append((t(self.lang, "flow_executed"), f"go:{token}"))

    @staticmethod
    def _expired(when: object, now: dt.datetime) -> bool:
        try:
            return dt.datetime.fromisoformat(str(when)) < now
        except (TypeError, ValueError):  # unreadable, or the time zone setting changed
            return True

    def _start(self, chat: int, steps: list[Step], offer: str | None = None) -> _Reply:
        """Begin a guided recording; it replaces any other in progress in the chat."""
        session = _Session(secrets.token_hex(4), steps, self._session_expiry(), offer)
        self.sessions[chat] = session
        return self._question(session, load_plan(self.ws.plan))

    def _session_expiry(self) -> dt.datetime:
        return self.clock() + dt.timedelta(minutes=SESSION_MINUTES)

    def _question(self, session: _Session, plan: Plan, before: str = "") -> _Reply:
        step = session.steps[session.position]
        text = render_step(self.lang, plan, step, session.position + 1, len(session.steps))
        session.expires = self._session_expiry()
        return _Reply(f"{before}\n\n{text}" if before else text, [
            (t(self.lang, "flow_skip"), f"sk:{session.token}:{session.position}"),
            (t(self.lang, "cancel"), f"cx:{session.token}"),
        ])

    def _answer(self, chat: int, session: _Session, text: str) -> _Reply:
        """Read the answer to the current step; ask again if it is wrong."""
        plan = load_plan(self.ws.plan)
        step = session.steps[session.position]
        try:
            op = parse_answer(plan, step, text, self._today())
            self._previews(plan, [*session.collected, op])
        except AnswerError as err:
            hint = t(self.lang, err.key, text=err.text) if err.text else t(self.lang, err.key)
            return self._question(session, plan, f"❌ {hint}")
        except (InputError, OperationError, ValueError) as err:
            return self._question(session, plan, self._error(err))
        session.collected.append(op)
        session.position += 1
        return self._next(chat, session, plan)

    def _next(self, chat: int, session: _Session, plan: Plan) -> _Reply:
        if session.position < len(session.steps):
            return self._question(session, plan)
        del self.sessions[chat]
        if not session.collected:
            return _Reply(t(self.lang, "flow_nothing"))
        digest = file_digest(self.ws.ledger)
        try:
            previews = self._previews(plan, session.collected)
        except (InputError, OperationError, ValueError) as err:
            return _Reply(self._error(err))
        text = render_batch(self.lang, plan, previews)
        for op in session.collected:
            if op.kind == "transfer_out" and op.counterparty is not None:
                text += "\n\n" + t(self.lang, "flow_transit", target=plan.label(op.counterparty))
        pending = _Pending("record", chat, self._expiry(), text, tuple(session.collected), digest,
                           offer=session.offer)
        return self._ask(pending, t(self.lang, "flow_confirm"))

    def _previews(self, plan: Plan, ops: Sequence[Operation]) -> list[Preview]:
        """Check ``ops`` in turn against the log, each after the ones before it."""
        logged = list(load_ledger(self.ws.ledger).operations) if self.ws.ledger.exists() else []
        prices = load_prices(self.ws.prices) if self.ws.prices.exists() else ()
        out = []
        for op in ops:
            out.append(preview(plan, logged, prices, op, self._today()))
            logged.append(op)
        return out

    def _arrivals(self) -> list[Step]:
        ledger = load_ledger(self.ws.ledger)
        try:
            return steps_for_arrivals(replay(ledger.operations).pending)
        except LedgerError as err:
            raise ledger.locate(err) from None

    def _flow_button(self, key: object, query: dict[str, Any], chat: int, action: str,
                     data: str) -> None:
        """Buttons of the guided recording: start, skip a step, cancel."""
        message = query.get("message") or {}
        if action in ("go", "ar"):
            try:
                if action == "go":
                    offer = (self.state.get("offers") or {}).get(data)
                    if (offer is None or self._expired(offer.get("expires"), self.clock())
                            or offer.get("chat") not in (0, chat)):
                        self._ack(query, t(self.lang, "expired"))
                        return
                    orders = [OrderAdvice.model_validate(o) for o in offer["orders"]]
                    steps, token = steps_for_orders(orders), data
                else:
                    steps, token = self._arrivals(), None
                    if not steps:
                        self._ack(query, t(self.lang, "flow_no_arrivals"))
                        return
                reply = self._start(chat, steps, token)
            except (InputError, OperationError, ValueError) as err:
                reply = _Reply(self._error(err))
            self._ack(query)
            self._deliver(key, lambda: self._send(chat, reply))
            return
        token, _, position = data.partition(":")
        session = self.sessions.get(chat)
        if (session is None or session.token != token or session.expires < self.clock()
                or (action == "sk" and position != str(session.position))):
            self._ack(query, t(self.lang, "expired"))
            return
        self._ack(query)
        message_id = message.get("message_id")
        if action == "cx":
            del self.sessions[chat]
            if isinstance(message_id, int):
                self._deliver(key, lambda: self.api.edit(chat, message_id,
                                                         t(self.lang, "cancelled")))
            return
        if isinstance(message_id, int):
            self.api.edit(chat, message_id, f"{message.get('text', '')}\n\n⏭")
        plan = load_plan(self.ws.plan)
        session.position += 1
        following = self._next(chat, session, plan)
        self._deliver(key, lambda: self._send(chat, following))

    # ------------------------------------------------------------------ buttons

    def _button(self, key: object, query: dict[str, Any]) -> None:
        message = query.get("message") or {}
        chat = (message.get("chat") or {}).get("id")
        if chat not in self.chats:
            log.info("ignored a button from chat %s (not in chat_ids)", chat)
            return
        action, _, token = str(query.get("data", "")).partition(":")
        if action in ("go", "ar", "sk", "cx"):
            self._flow_button(key, query, chat, action, token)
            return
        pending = self.pending.pop(token, None)
        if pending is not None and pending.expires < self.clock():
            pending = None
        if pending is None or pending.chat_id not in (0, chat):
            self._ack(query, t(self.lang, "expired"))
            return
        self._ack(query)
        if action != "ok":
            outcome = t(self.lang, "cancelled")
        else:
            try:
                outcome = self._apply(pending)
            except (InputError, OperationError, ValueError) as err:
                outcome = self._error(err)
        message_id = message.get("message_id")
        result = f"{pending.text}\n\n{outcome}"

        def tell() -> None:
            if isinstance(message_id, int):
                self.api.edit(chat, message_id, result)
            else:
                self.api.send(chat, outcome)
        self._deliver(key, tell)

    def _apply(self, pending: _Pending) -> str:
        if pending.action == "record":
            append_operations(pending.operations, self.ws.ledger, expected_digest=pending.digest)
            log.info("recorded %d operations", len(pending.operations))
            if pending.offer is not None:
                (self.state.get("offers") or {}).pop(pending.offer, None)
                self._save()
            if len(pending.operations) == 1:
                return t(self.lang, "recorded")
            return t(self.lang, "flow_recorded", count=len(pending.operations))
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
