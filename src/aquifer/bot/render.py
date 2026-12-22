"""Short texts for a phone screen, in the configured language.

Used by the bot and by ``aquifer notify``. Plain text (no Markdown), so names
with ``*`` or ``_`` are shown as they are. Assets are called by their alias or
name. Texts of the core are translated by :func:`~aquifer.bot.i18n.say`.
"""

from __future__ import annotations

from collections.abc import Sequence

from aquifer.bookkeeping import Preview, SaleSimulation
from aquifer.bot.flow import Step
from aquifer.bot.i18n import money, number, pct, say, t, units
from aquifer.contracts.config import Language
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.recommendation import Recommendation
from aquifer.contracts.withdrawal import Withdrawal, WithdrawalPlan
from aquifer.sources import PriceUpdate
from aquifer.tasks import Report

__all__ = [
    "render_batch",
    "render_history",
    "render_operation",
    "render_preview",
    "render_prices",
    "render_recommendation",
    "render_report",
    "render_status",
    "render_step",
    "render_tax",
    "render_withdrawal",
]

_MARK = {"ok": "🟢", "breached_high": "🔺", "breached_low": "🔻"}


def _date(lang: Language, day: object) -> str:
    text = str(day)
    if lang == "es" and len(text) == 10:
        year, month, dom = text.split("-")
        return f"{dom}/{month}/{year}"
    return text


def _warnings(lang: Language, plan: Plan, rec: Recommendation) -> list[str]:
    return [f"⚠️ {plan.named(say(lang, w))}" for w in rec.warnings]


def _drift(lang: Language, plan: Plan, rec: Recommendation) -> list[str]:
    return [
        t(lang, "drift",
          label=", ".join(plan.label(i) for i in a.isins),
          weight=pct(lang, a.final_weight), target=pct(lang, a.target_weight),
          to=pct(lang, a.sell_to_weight), tax=money(lang, a.tax))
        for a in rec.drift_alerts
    ]


def render_status(lang: Language, rec: Recommendation, plan: Plan) -> str:
    """Portfolio value, each asset against its target, and what to do."""
    invested = sum(a.cost_basis for a in rec.assets)
    gain = sum(a.unrealized_gain for a in rec.assets)
    rows = [t(lang, "status_head", value=money(lang, rec.total_value),
              gain=money(lang, gain, signed=True),
              share=pct(lang, gain / invested, signed=True) if invested > 0 else "–")]
    for a in rec.assets:
        rows.append(t(lang, "status_asset", mark=_MARK[a.status], label=plan.label(a.isin),
                      weight=pct(lang, a.weight), target=pct(lang, a.target_weight)))
        if a.in_transit:
            rows.append(t(lang, "status_transit", amount=money(lang, a.in_transit)))
    rows.append("")
    if rec.has_transfers:
        rows.append(t(lang, "action_transfer"))
    elif any(a.status != "ok" for a in rec.assets):
        rows.append(t(lang, "action_wait"))
    else:
        rows.append(t(lang, "action_none"))
    if plan.contribution is not None:
        rows.append(t(lang, "next_contribution", amount=money(lang, plan.contribution.amount)))
    rows.extend(_drift(lang, plan, rec))
    rows.extend(_warnings(lang, plan, rec))
    return "\n".join(rows)


def render_recommendation(lang: Language, rec: Recommendation, plan: Plan) -> str:
    """The orders to place, then anything left to look at."""
    date = _date(lang, rec.as_of)
    rows = [t(lang, "rec_head", amount=money(lang, rec.cash_inflow), date=date)
            if rec.cash_inflow > 0 else t(lang, "rec_head_none", date=date)]
    for o in rec.orders:
        if o.kind == "transfer":
            assert o.source is not None
            rows.append(t(lang, "order_transfer", amount=money(lang, o.amount),
                          source=plan.label(o.source), target=plan.label(o.target)))
        else:
            approx = units(lang, o.units_estimate) if o.units_estimate is not None else "?"
            rows.append(t(lang, "order_contribution", amount=money(lang, o.amount),
                          label=plan.label(o.target), units=approx))
    if not rec.orders:
        rows.append(t(lang, "no_orders"))
    if rec.unresolved:
        rows.append(t(lang, "unresolved", labels=", ".join(plan.label(i) for i in rec.unresolved)))
    rows.extend(_drift(lang, plan, rec))
    rows.extend(_warnings(lang, plan, rec))
    return "\n".join(rows)


def _price_problems(lang: Language, update: PriceUpdate, plan: Plan) -> list[str]:
    rows: list[str] = []
    for c in update.changes:
        label = plan.label(c.spec.isin)
        if c.status == "failed":
            rows.append(t(lang, "price_failed", label=label, detail=c.detail))
        elif c.status == "kept":
            assert c.new is not None
            if c.old is not None and c.new.date < c.old.date:
                detail = t(lang, "price_older", new=_date(lang, c.new.date),
                           old=_date(lang, c.old.date))
            else:
                detail = t(lang, "price_jump", change=pct(lang, c.change or 0.0, signed=True),
                           date=_date(lang, c.old.date if c.old else c.new.date),
                           price=number(lang, c.new.price, 4))
            rows.append(t(lang, "price_kept", label=label, detail=detail))
    return rows


def render_prices(lang: Language, update: PriceUpdate, plan: Plan) -> str:
    """How many prices changed, and every price that needs a look."""
    count = {s: sum(1 for c in update.changes if c.status == s) for s in ("updated", "unchanged")}
    rows = [t(lang, "prices_summary", updated=count["updated"], unchanged=count["unchanged"])]
    rows.extend(_price_problems(lang, update, plan))
    return "\n".join(rows)


def render_report(lang: Language, report: Report) -> str:
    """The message of a scheduled task.

    For ``check`` it lists only what needs attention (or says that nothing does).
    """
    plan, rec = report.plan, report.recommendation
    problems = _price_problems(lang, report.prices, plan) if report.prices else []
    stale = [
        t(lang, "stale_transfer", amount=money(lang, p.amount), source=plan.label(p.source),
          target=plan.label(p.target), date=_date(lang, p.date))
        for p in report.stale_transfers
    ]
    if report.plan_changed:
        stale.insert(0, t(lang, "plan_changed"))
    if report.task == "check":  # a recommendation already lists them among its warnings
        problems.extend(t(lang, "stale_price", label=plan.label(a.isin),
                          date=_date(lang, a.price_date)) for a in report.stale_prices)
    if report.task == "recommend":
        rows = [render_recommendation(lang, rec, plan)]
        rows.extend(stale)
        rows.extend(problems)
        return "\n".join(rows)
    rows = [t(lang, "check_head", date=_date(lang, rec.as_of))]
    if not report.needs_attention:
        rows.append(t(lang, "check_ok"))
        return "\n".join(rows)
    if rec.has_transfers:
        rows.append(render_recommendation(lang, rec, plan))
    else:
        rows.extend(_drift(lang, plan, rec))
    rows.extend(stale)
    rows.extend(problems)
    return "\n".join(rows)


def render_operation(lang: Language, plan: Plan, op: Operation) -> str:
    """One line describing an operation."""
    fields = {
        "units": units(lang, op.units),
        "label": plan.label(op.isin),
        "amount": money(lang, op.amount) if op.amount is not None else "?",
        "date": _date(lang, op.date),
        "other": plan.label(op.counterparty) if op.counterparty else "",
    }
    return t(lang, f"op_{op.kind}", **fields) + (f" “{op.note}”" if op.note else "")


def render_preview(lang: Language, plan: Plan, pv: Preview) -> str:
    """What an operation will change, shown before the user confirms it."""
    rows = [render_operation(lang, plan, pv.operation)]
    if pv.unit_price is not None:
        if pv.last_price is not None:
            rows.append(t(lang, "pv_price", price=number(lang, pv.unit_price, 4),
                          last=number(lang, pv.last_price.price, 4),
                          date=_date(lang, pv.last_price.date)))
        else:
            rows.append(t(lang, "pv_price_new", price=number(lang, pv.unit_price, 4)))
    for isin, before in pv.before.items():
        rows.append(t(lang, "pv_position", label=plan.label(isin), before=units(lang, before.units),
                      after=units(lang, pv.after[isin].units)))
    if pv.realized_gain is not None and pv.tax is not None:
        rows.append(t(lang, "pv_gain", gain=money(lang, pv.realized_gain, signed=True),
                      tax=money(lang, pv.tax)))
    rows.extend(t(lang, "pv_warning", text=plan.named(say(lang, w))) for w in pv.warnings)
    return "\n".join(rows)


def render_history(lang: Language, plan: Plan, operations: Sequence[Operation]) -> str:
    """The given operations, one per line, oldest first."""
    if not operations:
        return t(lang, "history_empty")
    return "\n".join(
        t(lang, "history_line", date=_date(lang, op.date), kind=t(lang, f"kind_{op.kind}"),
          label=plan.label(op.isin), units=units(lang, op.units),
          amount=f" · {money(lang, op.amount)} €" if op.amount is not None else "")
        for op in operations
    )


def render_step(lang: Language, plan: Plan, step: Step, n: int, total: int) -> str:
    """The question of one step of the guided flow."""
    return t(lang, f"step_{step.kind}", n=n, total=total, label=plan.label(step.target),
             target=plan.label(step.target),
             source=plan.label(step.source) if step.source else "",
             amount=money(lang, step.amount),
             units=units(lang, step.units) if step.units is not None else "?")


def render_batch(lang: Language, plan: Plan, previews: Sequence[Preview]) -> str:
    """The operations collected by the guided flow, with their warnings."""
    rows = [t(lang, "summary_head")]
    for pv in previews:
        rows.append(render_operation(lang, plan, pv.operation))
        rows.extend(f"   {t(lang, 'pv_warning', text=plan.named(say(lang, w)))}"
                    for w in pv.warnings)
    return "\n".join(rows)


def render_tax(lang: Language, plan: Plan, sim: SaleSimulation) -> str:
    """The gain and tax of a sale that is only being considered."""
    rows = [t(lang, "tax_result", units=units(lang, sim.units), held=units(lang, sim.held),
              label=plan.label(sim.isin), price=number(lang, sim.price, 4),
              date=_date(lang, sim.price_date), proceeds=money(lang, sim.proceeds),
              cost=money(lang, sim.cost), gain=money(lang, sim.gain, signed=True),
              prior=money(lang, sim.prior_gain, signed=True), tax=money(lang, sim.tax),
              rate=pct(lang, sim.effective_rate))]
    rows.extend(f"⚠️ {plan.named(say(lang, n))}" for n in sim.notes)
    return "\n".join(rows)


def _steps(lang: Language, plan: Plan, way: WithdrawalPlan) -> list[str]:
    """The orders of one way to raise cash, numbered in the order they must be placed."""
    rows: list[str] = []
    for key, moves in (("wd_first", way.before), ("wd_after", way.after)):
        if key == "wd_after":
            rows.extend(t(lang, "wd_sell", n=len(way.before) + n, amount=money(lang, s.amount),
                          label=plan.label(s.isin), units=units(lang, round(s.units, 4)),
                          gain=money(lang, s.gain, signed=True))
                        for n, s in enumerate(way.sales, 1))
        rows.extend([t(lang, key, n=len(rows) + n, amount=money(lang, m.amount),
                       source=plan.label(m.source), target=plan.label(m.target))
                     for n, m in enumerate(moves, 1)])
    return rows


def render_withdrawal(lang: Language, plan: Plan, w: Withdrawal) -> str:
    """What to sell to raise cash, why it beats simpler rules, and what waiting would save."""
    best = w.best
    rows = [t(lang, "wd_head", amount=money(lang, w.amount), date=_date(lang, w.as_of))]
    rows.extend(_steps(lang, plan, best))
    rows.append("")
    rows.append(t(lang, "wd_tax", tax=money(lang, best.tax), gain=money(lang, best.gain)))
    key = ("wd_arrives" if best.set_aside >= 0.01 else
           "wd_refund" if best.set_aside <= -0.01 else "wd_arrives_all")
    rows.append(t(lang, key, arrives=money(lang, best.arrives),
                  aside=money(lang, abs(best.set_aside))))
    others = [t(lang, "wd_other", rule=t(lang, f"wd_rule_{rule}"), tax=money(lang, other.tax),
                cost=money(lang, other.cost - best.cost))
              for rule, other in w.alternatives.items() if other.cost - best.cost >= 1.0]
    if others:
        rows.extend(["", t(lang, "wd_compared"), *others])
    if w.patient is not None:
        rows.extend(["", t(lang, "wd_patient", saving=money(lang, best.cost - w.patient.cost),
                           tax=money(lang, w.patient.tax)), *_steps(lang, plan, w.patient)])
    if w.next_year_saving > 0.0:
        rows.extend(["", t(lang, "wd_january", share=pct(lang, w.next_year_share),
                           saving=money(lang, w.next_year_saving))])
    rows.append("")
    if plan.contribution is not None:
        rows.append(t(lang, "wd_contribution"))
    rows.append(t(lang, "wd_assumes", years=number(lang, w.years, 0)))
    rows.extend(f"⚠️ {plan.named(say(lang, n))}" for n in w.warnings)
    return "\n".join(rows)
