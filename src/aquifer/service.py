"""What an agent can do with aquifer, as plain functions with structured results.

:mod:`aquifer.mcp_server` publishes these methods as MCP tools; they do not
depend on the MCP SDK, so they are tested on their own. Every result is a
validated model with a short English ``summary`` for the agent to relay, next
to the exact figures.

Writing takes two steps, as in the CLI and the bot:

1. A ``preview_*`` method checks the change and returns what it would do, with
   a token. Nothing is written.
2. :meth:`Service.confirm` writes it, only if the operations log has not
   changed since the preview.

The tokens live in ``pending_writes.json`` in the data folder for
:data:`PENDING_HOURS`, so a confirmation may come in a later conversation, after
the agent was restarted. The plan is read-only here: it is the investor's
decision. :meth:`Service.check_plan` validates a proposed plan and saves it as
``plan.proposed.toml`` for the investor to apply; :meth:`Service.guide` explains
the files and rules.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final, Literal, TypeVar

from pydantic import AwareDatetime, Field

from aquifer.advice import recommend
from aquifer.bookkeeping import (
    OperationError,
    make_operation,
    pending_source,
    preview,
    simulate_sale,
)
from aquifer.bot.i18n import t
from aquifer.bot.render import (
    render_batch,
    render_operation,
    render_prices,
    render_recommendation,
    render_report,
    render_status,
    render_tax,
    render_withdrawal,
)
from aquifer.contracts.common import Contract
from aquifer.contracts.config import Language
from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import AssetKind, Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.contracts.withdrawal import Withdrawal
from aquifer.guide import guide as guide_text
from aquifer.holdings import LedgerError, replay
from aquifer.notices import notice
from aquifer.planning import check_plan, current_plan
from aquifer.io import (
    InputError,
    append_operations,
    file_digest,
    load_ledger,
    load_plan,
    load_prices,
    remove_last_operation,
    save_plan_text,
    save_prices,
)
from aquifer.sources import Getter, update_prices, with_jumps_accepted
from aquifer.tasks import run_task
from aquifer.withdraw import Assumptions, withdraw
from aquifer.workspace import ENV_ROOT, Workspace, plan_changed, plan_is_template

__all__ = [
    "PENDING_FILE",
    "PENDING_HOURS",
    "PROPOSAL_FILE",
    "AssetInfo",
    "CheckResult",
    "HistoryEntry",
    "HoldingsInfo",
    "OperationInput",
    "Overview",
    "PendingWrite",
    "PlanInfo",
    "PlanReview",
    "PriceChangeInfo",
    "PriceReport",
    "SaleEstimate",
    "Service",
    "ServiceError",
    "WriteResult",
]

#: Hours a preview can be confirmed.
PENDING_HOURS: Final = 24
#: Where the previews waiting for confirmation are kept, in the data folder.
PENDING_FILE: Final = "pending_writes.json"
#: Where a checked plan proposal is saved, in the data folder, for the investor to apply.
PROPOSAL_FILE: Final = "plan.proposed.toml"


T = TypeVar("T")


def _cli() -> str:
    """The command that runs aquifer here: the launcher of a deployed folder, if any."""
    root = os.environ.get(ENV_ROOT)
    return f"{root}/bin/aquifer" if root else "aquifer"


UNKNOWN_TOKEN: Final = "unknown or expired token: preview the change again"


class ServiceError(ValueError):
    """The request cannot be done; the message says why, in plain words."""


# ---------------------------------------------------------------------------- results


class AssetInfo(Contract):
    """One asset of the plan."""

    isin: str
    alias: str | None
    name: str
    kind: AssetKind
    target_weight: float
    transfer_group: str | None


class PlanInfo(Contract):
    """The plan: what the investor wants to hold. Read-only."""

    summary: str
    assets: tuple[AssetInfo, ...]
    contribution_amount: float | None
    contribution_day: int | None


class PlanReview(Contract):
    """The verdict on a proposed plan; the current plan is never changed.

    Attributes:
        valid: The proposal can be applied.
        problems: Why not, when it cannot.
        changes: What differs from the current plan.
        summary: All of it, plus this month's orders under the proposal.
        recommendation: Those orders in full, when they could be computed.
        proposal_file: Where the valid proposal was saved, for the investor to apply
            with ``aquifer plan apply`` (or by replacing plan.toml with it).
    """

    valid: bool
    problems: tuple[str, ...]
    changes: tuple[str, ...]
    summary: str
    recommendation: Recommendation | None
    proposal_file: str | None


class Overview(Contract):
    """A recommendation (``status`` uses no new cash) with its summary."""

    summary: str
    recommendation: Recommendation


class CheckResult(Contract):
    """Whether anything needs the investor's attention."""

    needs_attention: bool
    reasons: tuple[str, ...]
    summary: str
    recommendation: Recommendation


class HistoryEntry(Contract):
    """One recorded operation."""

    line: int
    date: dt.date
    kind: OperationKind
    asset: str
    isin: str
    units: float
    amount: float | None
    counterparty: str | None
    note: str


class LotInfo(Contract):
    asset: str
    isin: str
    acquired: dt.date
    units: float
    cost: float


class TransferInfo(Contract):
    since: dt.date
    source: str
    target: str
    units: float
    amount: float


class HoldingsInfo(Contract):
    """Purchase lots (oldest first), money in transit and realised gains by year."""

    lots: tuple[LotInfo, ...]
    in_transit: tuple[TransferInfo, ...]
    realized_gain_by_year: dict[int, float]


class SaleEstimate(Contract):
    """Gain and tax of a sale under consideration; nothing is recorded."""

    summary: str
    asset: str
    isin: str
    units: float
    held: float
    price: float
    price_date: dt.date
    proceeds: float
    cost: float
    gain: float
    gain_already_realized_this_year: float
    tax: float
    notes: tuple[str, ...]


class WithdrawalAdvice(Contract):
    """What to sell to raise cash; nothing is recorded.

    Attributes:
        summary: The orders in the order they must be placed, their tax, and the comparison.
        advice: The exact figures.
    """

    summary: str
    advice: Withdrawal


class PriceChangeInfo(Contract):
    asset: str
    isin: str
    status: Literal["updated", "unchanged", "kept", "failed"]
    old_price: float | None
    old_date: dt.date | None
    new_price: float | None
    new_date: dt.date | None
    detail: str


class PriceReport(Contract):
    """The outcome of a price update.

    ``accept_token`` is set when a new price was held back for moving too much:
    after the investor checks it, ``confirm(accept_token)`` stores it.
    """

    summary: str
    changes: tuple[PriceChangeInfo, ...]
    written: bool
    accept_token: str | None


class OperationInput(Contract):
    """An operation as the investor reports it.

    Attributes:
        kind: ``buy``, ``sell``, ``transfer_out`` (a fund redeemed toward another),
            ``transfer_in`` (the destination fund received the units) or ``split``.
        asset: Alias or ISIN. For a transfer out, the fund redeemed; for a
            transfer in, the fund that received the units.
        units: Units bought, sold, redeemed or received, as the broker reports. For a
            split, the new units for each old one (10 for 10-for-1, 0.1 for 1-for-10).
        amount: EUR paid (fees included) for a buy; EUR received for a sale;
            redemption value for a transfer out. Not used for a transfer in or a split.
        date: Execution date; default today.
        counterparty: The other fund of a transfer. Optional for a transfer in
            when only one transfer to that fund is in transit.
        note: Free text kept with the operation.
    """

    kind: OperationKind
    asset: str
    units: float = Field(gt=0.0)
    amount: float | None = Field(default=None, gt=0.0)
    date: dt.date | None = None
    counterparty: str | None = None
    note: str = ""


class PendingWrite(Contract):
    """A change checked and waiting for ``confirm(token)``. Nothing is written yet."""

    token: str
    expires: AwareDatetime  # JSON Schema's date-time needs the offset, and clients check it
    summary: str
    operations: tuple[Operation, ...]
    warnings: tuple[str, ...]


class WriteResult(Contract):
    """What ``confirm`` wrote."""

    summary: str
    operations_written: int
    backup: str | None


# ---------------------------------------------------------------------------- service


class Service:
    """The actions on one data folder.

    Args:
        ws: The data folder.
        now: The current time (sets "today" and the token expiry).
        get: How to fetch a price page; ``None`` disables price updates.
        pause: Seconds between assets when fetching prices.
        lang: Language of :meth:`question`, which the investor reads. The rest is read by
            the agent and is in English.
    """

    def __init__(
        self,
        ws: Workspace,
        now: Callable[[], dt.datetime],
        get: Getter | None,
        *,
        pause: float = 1.0,
        lang: Language = "en",
    ) -> None:
        self.ws = ws
        self.now = now
        self.get = get
        self.pause = pause
        self.lang = lang

    # ------------------------------------------------------------------ helpers

    def _today(self) -> dt.date:
        return self.now().date()

    def _plan(self) -> Plan:
        if not self.ws.plan.exists():
            raise ServiceError(f"no plan at {self.ws.plan}; create it with `aquifer init`")
        if plan_is_template(self.ws):
            raise ServiceError("plan.toml is still the empty template. Help the investor write "
                               "it: read guide('plan'), then check_plan.")
        return load_plan(self.ws.plan)

    def _operations(self) -> tuple[Operation, ...]:
        return load_ledger(self.ws.ledger).operations if self.ws.ledger.exists() else ()

    def _prices(self) -> tuple[PriceQuote, ...]:
        return load_prices(self.ws.prices) if self.ws.prices.exists() else ()

    def _recommend(self, cash: float | None) -> tuple[Plan, Recommendation]:
        plan = self._plan()
        ledger = load_ledger(self.ws.ledger)
        try:
            return plan, recommend(plan, ledger.operations, self._prices(), self._today(), cash)
        except LedgerError as err:
            raise ledger.locate(err) from None

    @staticmethod
    def _named(plan: Plan | None, err: Exception) -> ServiceError:
        detail = str(err.args[0]) if isinstance(err, KeyError) else str(err)
        return ServiceError(plan.named(detail) if plan is not None else detail)

    def _guard(self, fn: Callable[[], T]) -> T:
        """Run ``fn``; turn a data or input problem into a :class:`ServiceError`."""
        try:
            return fn()
        except ServiceError:
            raise
        except (InputError, OperationError, ValueError, KeyError) as err:
            try:
                plan: Plan | None = load_plan(self.ws.plan)
            except (InputError, OSError):
                plan = None
            raise self._named(plan, err) from None

    # ------------------------------------------------------------------ reading

    def plan(self) -> PlanInfo:
        """The assets with their alias, kind and target weight, and the contribution."""
        def run() -> PlanInfo:
            plan = self._plan()
            c = plan.contribution
            assets = tuple(
                AssetInfo(isin=a.isin, alias=a.alias, name=a.name or a.isin, kind=a.kind,
                          target_weight=a.target_weight, transfer_group=a.transfer_group)
                for a in plan.assets
            )
            lines = [f"{plan.label(a.isin)}: {a.name or a.isin} ({a.kind}), target "
                     f"{a.target_weight:.1%}" for a in plan.assets]
            if c is not None:
                day = f" on day {c.day_of_month}" if c.day_of_month else ""
                lines.append(f"Usual contribution: {c.amount:,.2f} EUR{day}")
            return PlanInfo(summary="\n".join(lines), assets=assets,
                            contribution_amount=c.amount if c else None,
                            contribution_day=c.day_of_month if c else None)
        return self._guard(run)

    def status(self) -> Overview:
        """Value, gains, each asset against its target and band, and whether anything is due."""
        def run() -> Overview:
            plan, rec = self._recommend(0.0)
            summary = render_status("en", rec, plan)
            if plan_changed(self.ws):
                summary = t("en", "plan_changed") + "\n\n" + summary
            return Overview(summary=summary, recommendation=rec)
        return self._guard(run)

    def recommend(self, amount: float | None = None) -> Overview:
        """Orders for a contribution: the plan's usual one, another amount, or 0."""
        if amount is not None and not amount >= 0.0:
            raise ServiceError("the amount must be 0 or more")

        def run() -> Overview:
            plan, rec = self._recommend(amount)
            return Overview(summary=render_recommendation("en", rec, plan), recommendation=rec)
        return self._guard(run)

    def check(self, refresh_prices: bool = True) -> CheckResult:
        """The periodic check: a transfer due, a large drift, a price problem, a stale transfer.

        ``refresh_prices`` updates the prices first (ignored without price access).
        """
        def run() -> CheckResult:
            get = self.get if refresh_prices else None
            report = run_task("check", self.ws, self._today(), get, pause=self.pause)
            rec, plan = report.recommendation, report.plan
            reasons: list[str] = []
            if report.plan_changed:
                reasons.append("plan.toml changed without `aquifer plan apply`; tell the "
                               "investor, who should check it")
            if rec.has_transfers:
                reasons.append("a transfer between funds is due")
            reasons.extend(f"large drift: {a.label}" for a in rec.drift_alerts)
            reasons.extend(f"transfer from {plan.label(p.source)} to {plan.label(p.target)} in "
                           f"transit since {p.date}" for p in report.stale_transfers)
            if report.prices is not None:
                reasons.extend(f"no new price for {plan.label(c.spec.isin)}"
                               for c in report.prices.failed)
                reasons.extend(f"new price of {plan.label(c.spec.isin)} held back"
                               for c in report.prices.kept)
            reasons.extend(f"the price of {plan.label(a.isin)} has not changed since "
                           f"{a.price_date}" for a in report.stale_prices)
            return CheckResult(needs_attention=report.needs_attention, reasons=tuple(reasons),
                               summary=render_report("en", report), recommendation=rec)
        return self._guard(run)

    def history(self, limit: int = 10) -> tuple[HistoryEntry, ...]:
        """The last ``limit`` operations of the log, oldest first."""
        def run() -> tuple[HistoryEntry, ...]:
            plan = self._plan()
            if not self.ws.ledger.exists():
                return ()
            ledger = load_ledger(self.ws.ledger)
            rows = list(zip(ledger.lines, ledger.operations, strict=True))[-max(limit, 0):]
            return tuple(
                HistoryEntry(line=line, date=op.date, kind=op.kind, asset=plan.label(op.isin),
                             isin=op.isin, units=op.units, amount=op.amount,
                             counterparty=plan.label(op.counterparty) if op.counterparty else None,
                             note=op.note)
                for line, op in rows
            ) if limit > 0 else ()
        return self._guard(run)

    def holdings(self) -> HoldingsInfo:
        """Lots with acquisition date and cost, money in transit, realised gains by year."""
        def run() -> HoldingsInfo:
            plan = self._plan()
            ledger = load_ledger(self.ws.ledger)
            try:
                h = replay(ledger.operations)
            except LedgerError as err:
                raise ledger.locate(err) from None
            return HoldingsInfo(
                lots=tuple(LotInfo(asset=plan.label(lot.isin), isin=lot.isin,
                                   acquired=lot.acquired, units=lot.units, cost=lot.cost)
                           for lot in h.lots),
                in_transit=tuple(TransferInfo(since=p.date, source=plan.label(p.source),
                                              target=plan.label(p.target), units=p.units,
                                              amount=p.amount) for p in h.pending),
                realized_gain_by_year={y: h.realized_gain(y)
                                       for y in sorted({d.date.year for d in h.disposals})},
            )
        return self._guard(run)

    def estimate_sale(self, asset: str, units: float | None = None,
                      amount: float | None = None) -> SaleEstimate:
        """Gain and estimated tax of selling ``units`` or ``amount`` EUR of ``asset`` today."""
        def run() -> SaleEstimate:
            plan = self._plan()
            sim = simulate_sale(plan, self._operations(), self._prices(), asset, self._today(),
                                units=units, amount=amount)
            return SaleEstimate(
                summary=render_tax("en", plan, sim), asset=plan.label(sim.isin), isin=sim.isin,
                units=sim.units, held=sim.held, price=sim.price, price_date=sim.price_date,
                proceeds=sim.proceeds, cost=sim.cost, gain=sim.gain,
                gain_already_realized_this_year=sim.prior_gain, tax=sim.tax,
                notes=tuple(plan.named(n) for n in sim.notes))
        return self._guard(run)

    def plan_withdrawal(self, amount: float, years: float | None = None) -> WithdrawalAdvice:
        """What to sell to have ``amount`` EUR to spend after tax."""
        def run() -> WithdrawalAdvice:
            plan = self._plan()
            later = Assumptions() if years is None else Assumptions(years)
            advice = withdraw(plan, self._operations(), self._prices(), amount, self._today(),
                              later)
            return WithdrawalAdvice(summary=render_withdrawal("en", plan, advice), advice=advice)
        return self._guard(run)

    def guide(self, topic: str | None = None) -> str:
        """How aquifer works, by topic; without a topic, the list of topics."""
        try:
            return guide_text(topic)
        except KeyError as err:
            raise ServiceError(str(err.args[0])) from None

    def check_plan(self, text: str, save: bool = True) -> PlanReview:
        """Validate a complete proposed plan.toml against the data, without applying it.

        If it is valid and ``save`` is true, it is saved as ``plan.proposed.toml``.
        """
        def run() -> PlanReview:
            current = current_plan(self.ws.plan)
            result = check_plan(text, current, self._operations(), self._prices(),
                                self._today())
            label = result.plan or current
            changes = tuple(label.named(c) for c in result.changes) if label else result.changes
            problems = (tuple(label.named(p) for p in result.problems) if label
                        else result.problems)
            rows = ["The proposed plan is valid." if result.valid
                    else "The proposed plan cannot be used:"]
            rows.extend(f"- {p}" for p in problems)
            if changes:
                rows.append("Changes against the current plan:")
                rows.extend(f"- {c}" for c in changes)
            elif result.plan is not None and current is not None:
                rows.append("No changes against the current plan.")
            if result.recommendation is not None and result.plan is not None:
                rows.append("This month's orders under the proposed plan:")
                rows.append(render_recommendation("en", result.recommendation, result.plan))
            saved: str | None = None
            if result.valid and save:
                path = self.ws.home / PROPOSAL_FILE
                save_plan_text(text, path)
                path.with_name(path.name + ".bak").unlink(missing_ok=True)
                saved = str(path)
                rows.append(f"Saved as {path.name}. To apply it, after the investor's yes: "
                            f"`{_cli()} plan apply {path.name} -y`.")
            return PlanReview(valid=result.valid, problems=problems, changes=changes,
                              summary="\n".join(rows), recommendation=result.recommendation,
                              proposal_file=saved)
        return self._guard(run)

    # ------------------------------------------------------------------ writing

    def fetch_prices(self) -> PriceReport:
        """Download the latest price of every asset; store those that pass the checks."""
        if self.get is None:
            raise ServiceError("price downloads are disabled")
        get = self.get

        def run() -> PriceReport:
            plan = self._plan()
            stored = self._prices()
            update = update_prices(plan, stored, get, self._today(), pause=self.pause)
            written = any(c.status == "updated" for c in update.changes)
            if written or not self.ws.prices.exists():
                save_prices(update.quotes, self.ws.prices)
            token = None
            if update.jumps:
                token, _ = self._remember("prices", render_prices(self.lang, update, plan),
                                          jumps=[q.model_dump(mode="json") for q in update.jumps])
            changes = tuple(
                PriceChangeInfo(asset=plan.label(c.spec.isin), isin=c.spec.isin, status=c.status,
                                old_price=c.old.price if c.old else None,
                                old_date=c.old.date if c.old else None,
                                new_price=c.new.price if c.new else None,
                                new_date=c.new.date if c.new else None, detail=c.detail)
                for c in update.changes
            )
            return PriceReport(summary=render_prices("en", update, plan), changes=changes,
                               written=written, accept_token=token)
        return self._guard(run)

    def preview_operations(self, operations: Sequence[OperationInput]) -> PendingWrite:
        """Check operations as reported by the investor; nothing is written yet."""
        if not operations:
            raise ServiceError("no operations given")

        def run() -> PendingWrite:
            plan = self._plan()
            logged = list(self._operations())
            prices = self._prices()
            today = self._today()
            digest = file_digest(self.ws.ledger)
            built: list[Operation] = []
            previews = []
            for n, item in enumerate(operations, 1):
                try:
                    op = self._build(plan, logged, item, today)
                    previews.append(preview(plan, logged, prices, op, today))
                except (OperationError, ValueError, KeyError) as err:
                    raise ServiceError(f"operation {n}: {self._named(plan, err)}") from None
                logged.append(op)
                built.append(op)
            warnings = tuple(plan.named(w) for pv in previews for w in pv.warnings)
            token, expires = self._store("record", render_batch(self.lang, plan, previews),
                                         digest, built)
            return PendingWrite(token=token, expires=expires,
                                summary=render_batch("en", plan, previews),
                                operations=tuple(built), warnings=warnings)
        return self._guard(run)

    def _build(self, plan: Plan, logged: Sequence[Operation], item: OperationInput,
               today: dt.date) -> Operation:
        date = item.date or today
        if item.kind == "transfer_in":
            other = item.counterparty
            if other is None:
                try:
                    holdings = replay(logged)
                except LedgerError as err:
                    raise OperationError(notice("log_problem", detail=err.detail)) from None
                other = pending_source(plan, holdings, plan.resolve(item.asset).isin)
            return make_operation(plan, "transfer_in", item.asset, item.units, item.amount, date,
                                  counterparty=other, note=item.note)
        if item.kind == "transfer_out" and item.counterparty is None:
            raise OperationError("a transfer out needs the destination fund (counterparty)")
        return make_operation(plan, item.kind, item.asset, item.units, item.amount, date,
                              counterparty=item.counterparty, note=item.note)

    def preview_undo(self) -> PendingWrite:
        """The last recorded operation, to be removed by ``confirm``; nothing is written yet."""
        def run() -> PendingWrite:
            plan = self._plan()
            ops = self._operations()
            if not ops:
                raise ServiceError("no operations to remove")
            last = ops[-1]
            asked = t(self.lang, "undo_head", operation=render_operation(self.lang, plan, last))
            token, expires = self._store("undo", asked, file_digest(self.ws.ledger), [last])
            return PendingWrite(token=token, expires=expires,
                                summary="Remove the last operation: "
                                        + render_operation("en", plan, last),
                                operations=(last,), warnings=())
        return self._guard(run)

    def question(self, token: str) -> str:
        """What ``confirm(token)`` would write, to ask the investor directly."""
        entry = self._load_pending().get(token)
        if entry is None:
            raise ServiceError(UNKNOWN_TOKEN)
        return t(self.lang, "mcp_question", summary=entry.get("question", entry["action"]))

    def confirm(self, token: str) -> WriteResult:
        """Write a change previewed earlier, after the investor said yes."""
        def run() -> WriteResult:
            pending = self._load_pending()
            entry = pending.pop(token, None)
            if entry is None:
                raise ServiceError(UNKNOWN_TOKEN)
            self._save_pending(pending)
            action = entry["action"]
            if action == "prices":
                jumps = [PriceQuote.model_validate(q) for q in entry["jumps"]]
                backup = save_prices(with_jumps_accepted(self._prices(), jumps), self.ws.prices)
                return WriteResult(summary=f"Accepted {len(jumps)} new prices.",
                                   operations_written=0, backup=backup.name if backup else None)
            ops = [Operation.model_validate(o) for o in entry["operations"]]
            if action == "undo":
                _, backup = remove_last_operation(self.ws.ledger, expected_digest=entry["digest"])
                return WriteResult(summary="Removed the last operation.", operations_written=0,
                                   backup=backup.name if backup else None)
            backup = append_operations(ops, self.ws.ledger, expected_digest=entry["digest"])
            return WriteResult(summary=f"Recorded {len(ops)} operation(s).",
                               operations_written=len(ops),
                               backup=backup.name if backup else None)
        return self._guard(run)

    # ------------------------------------------------------------------ pending writes

    @property
    def _pending_path(self) -> Path:
        return self.ws.home / PENDING_FILE

    def _load_pending(self) -> dict[str, Any]:
        try:
            data = json.loads(self._pending_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        now = self.now()
        return {k: v for k, v in data.items() if not _expired(v.get("expires"), now)}

    def _save_pending(self, pending: dict[str, Any]) -> None:
        path = self._pending_path
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(pending, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def _store(self, action: str, question: str, digest: str,
               ops: Sequence[Operation]) -> tuple[str, dt.datetime]:
        return self._remember(action, question, digest=digest,
                              operations=[o.model_dump(mode="json") for o in ops])

    def _remember(self, action: str, question: str, **data: Any) -> tuple[str, dt.datetime]:
        pending = self._load_pending()
        token = secrets.token_hex(6)
        expires = self.now() + dt.timedelta(hours=PENDING_HOURS)
        pending[token] = {"action": action, "expires": expires.isoformat(),
                          "question": question, **data}
        self._save_pending(pending)
        return token, expires if expires.tzinfo is not None else expires.astimezone()


def _expired(when: object, now: dt.datetime) -> bool:
    try:
        return dt.datetime.fromisoformat(str(when)) < now
    except (TypeError, ValueError):
        return True
