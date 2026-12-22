"""Command line.

Data commands work on a data folder (``--home``, ``$AQUIFER_HOME`` or
``~/.aquifer``; see :mod:`aquifer.workspace`). Each file can be overridden with
``--plan``, ``--ledger`` and ``--prices``.

* ``init``: create the data folder.
* ``status``: weights, bands, gains, warnings.
* ``recommend [AMOUNT]``: where the contribution goes, and transfers.
* ``fetch``: download the latest prices.
* ``buy``, ``sell``, ``transfer out``, ``transfer in``, ``split``: record an operation,
  after a preview and a confirmation (``--yes`` skips the question).
* ``undo``: remove the last recorded operation.
* ``history``: the last operations.
* ``tax ASSET [UNITS] [--eur AMOUNT]``: gain and tax of a sale, without recording it.
* ``withdraw AMOUNT [--years N]``: what to sell to have that cash free of tax.
* ``plan check FILE``, ``plan apply FILE``: check a proposed plan against the data,
  then replace ``plan.toml`` with it (after a confirmation; the old one is kept as ``.bak``).
  ``plan accept``: take a hand-edited ``plan.toml`` as approved (see ``plan_changed``).
* ``holdings``: lots and cost basis. ``schema``: JSON Schemas of the formats.
* ``notify recommend|check``: run a scheduled task once and send the message to
  Telegram (or print it with ``--stdout``), for cron, systemd timers or agents.
* ``bot``: the Telegram bot, with its own schedule; ``bot setup`` finds your chat id.
* ``mcp``: the MCP server for agents, over stdio (needs ``aquifer[mcp]``).
* ``deploy DIR``: copy aquifer and the data to a folder an agent's container mounts
  (a NAS share); ``setup-hermes`` runs inside the container, from its ``install.sh``.

Exit codes: 0 success; 1 nothing done (cancelled), or ``fetch`` needs a look
(an asset could not be priced, or its new price was held back); 2 invalid input
(every problem is printed).
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from aquifer.advice import format_recommendation, format_status, recommend
from aquifer.bookkeeping import (
    OperationError,
    Preview,
    SaleSimulation,
    make_operation,
    pending_source,
    preview,
    simulate_sale,
)
from aquifer.bot.app import Bot, discover_chats
from aquifer.bot.render import render_report, render_withdrawal
from aquifer.bot.telegram import Telegram, TelegramError
from aquifer.bot.telegram import http_post as telegram_post
from aquifer.color import paint, wanted
from aquifer.contracts.config import Config
from aquifer.contracts.ledger import Operation, OperationKind
from aquifer.contracts.plan import Plan
from aquifer.deploy import ENV_ROOT, deploy, setup_hermes
from aquifer.holdings import LedgerError, replay
from aquifer.io import (
    InputError,
    append_operation,
    export_schemas,
    file_digest,
    files_digest,
    load_config,
    load_ledger,
    load_plan,
    load_prices,
    remove_last_operation,
    save_plan_text,
    save_prices,
    save_recommendation,
)
from aquifer.sources import DEFAULT_MAX_JUMP, Getter, PriceUpdate, http_get, update_prices
from aquifer.planning import check_plan, current_plan
from aquifer.service import Service
from aquifer.tasks import run_task
from aquifer.valuation import EmptyPortfolioError
from aquifer.withdraw import DEFAULT_YEARS, Assumptions, withdraw
from aquifer.workspace import (
    Workspace,
    init_workspace,
    plan_changed,
    plan_is_template,
    resolve_home,
    seal_plan,
)

__all__ = ["format_sale", "format_update", "main"]

#: Seconds between assets when fetching, to be polite to the websites.
FETCH_PAUSE = 1.0


# ---------------------------------------------------------------------------- parsing


def _date(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a date as YYYY-MM-DD; got {text!r}") from None


def _number(text: str) -> float:
    if "," in text:
        raise argparse.ArgumentTypeError(
            f"{text!r}: use a dot for decimals and no thousands separator, e.g. 1040.50"
        )
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number; got {text!r}") from None
    if not value > 0.0 or value == float("inf"):
        raise argparse.ArgumentTypeError(f"expected a positive number; got {text!r}")
    return value


def _files(*, plan: bool = True, ledger: bool = True, prices: bool = True) -> argparse.ArgumentParser:
    """Options that locate the data files."""
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--home", type=Path, default=None,
                   help="data folder (default: $AQUIFER_HOME, else ~/.aquifer)")
    if plan:
        p.add_argument("--plan", type=Path, default=None, help="plan file (TOML)")
    if ledger:
        p.add_argument("--ledger", type=Path, default=None, help="operations log (CSV)")
    if prices:
        p.add_argument("--prices", type=Path, default=None, help="prices (CSV)")
    return p


def _record_options() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--date", type=_date, default=None, help="date of the operation (default: today)")
    p.add_argument("--note", default="", help="free text stored with the operation")
    p.add_argument("-y", "--yes", action="store_true", help="record without asking")
    return p


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aquifer", description="Where to put the next contribution, and when to rebalance."
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    rec_opts = _record_options()

    init = sub.add_parser("init", help="create the data folder with a plan template")
    init.add_argument("--home", type=Path, default=None,
                      help="data folder (default: $AQUIFER_HOME, else ~/.aquifer)")

    status = sub.add_parser("status", parents=[_files()], help="weights, bands, gains and warnings")
    status.add_argument("--as-of", type=_date, default=None, help="date (default: today)")

    rec = sub.add_parser("recommend", parents=[_files()],
                         help="where the contribution goes, and transfers")
    rec.add_argument("amount", nargs="?", type=float, default=None,
                     help="new cash in EUR (default: the plan's contribution; 0 for none)")
    rec.add_argument("--cash", type=float, default=None, help=argparse.SUPPRESS)
    rec.add_argument("--as-of", type=_date, default=None, help="date (default: today)")
    rec.add_argument("--json", type=Path, default=None, help="also write the result as JSON")

    fetch = sub.add_parser("fetch", parents=[_files(ledger=False)],
                           help="download the latest price of every plan asset")
    fetch.add_argument("--dry-run", action="store_true", help="show the result, write nothing")
    fetch.add_argument("--accept-jumps", action="store_true",
                       help="accept moves above --max-jump, after checking them by hand")
    fetch.add_argument("--max-jump", type=float, default=DEFAULT_MAX_JUMP,
                       help="largest move against the stored price accepted without checking "
                            "(default 0.15)")

    for kind, verb in (("buy", "bought"), ("sell", "sold")):
        cmd = sub.add_parser(kind, parents=[_files(), rec_opts], help=f"record units {verb}")
        cmd.add_argument("asset", help="alias or ISIN")
        cmd.add_argument("units", type=_number, help=f"units {verb}")
        cmd.add_argument("amount", type=_number,
                         help="EUR paid, fees included" if kind == "buy"
                         else "EUR received, net of fees")

    transfer = sub.add_parser("transfer", help="record a tax-free transfer between funds")
    tsub = transfer.add_subparsers(dest="direction", required=True, metavar="out|in")
    t_out = tsub.add_parser("out", parents=[_files(), rec_opts],
                            help="the source fund was redeemed (money now in transit)")
    t_out.add_argument("source", help="fund redeemed (alias or ISIN)")
    t_out.add_argument("target", help="fund the money goes to (alias or ISIN)")
    t_out.add_argument("units", type=_number, help="units redeemed")
    t_out.add_argument("amount", type=_number, help="redemption value in EUR")
    t_in = tsub.add_parser("in", parents=[_files(), rec_opts],
                           help="the destination fund received the money")
    t_in.add_argument("target", help="fund that received the money (alias or ISIN)")
    t_in.add_argument("units", type=_number, help="units received")
    t_in.add_argument("--from", dest="source", default=None,
                      help="source fund; needed only if several transfers are in transit")
    t_in.add_argument("--amount", type=_number, default=None, help="EUR subscribed (optional)")

    split = sub.add_parser("split", parents=[_files(), rec_opts],
                           help="record a split: the units change, the total cost does not")
    split.add_argument("asset", help="alias or ISIN")
    split.add_argument("ratio", type=_number,
                       help="new units for each old one: 10 for 10-for-1, 0.1 for 1-for-10")

    undo = sub.add_parser("undo", parents=[_files()], help="remove the last recorded operation")
    undo.add_argument("-y", "--yes", action="store_true", help="remove without asking")

    history = sub.add_parser("history", parents=[_files(prices=False)],
                             help="the last recorded operations")
    history.add_argument("-n", type=int, default=10, help="how many (default 10)")

    tax = sub.add_parser("tax", parents=[_files()],
                         help="gain and estimated tax of a sale, without recording it")
    tax.add_argument("asset", help="alias or ISIN")
    tax.add_argument("units", nargs="?", type=_number, default=None, help="units to sell")
    tax.add_argument("--eur", type=_number, default=None, help="... or the EUR to sell")
    tax.add_argument("--as-of", type=_date, default=None, help="date (default: today)")

    cash = sub.add_parser("withdraw", parents=[_files()],
                          help="what to sell to raise cash, tax and balance considered")
    cash.add_argument("amount", type=_number, help="EUR to have free to spend, after tax")
    cash.add_argument("--years", type=float, default=DEFAULT_YEARS,
                      help="years the rest will stay invested (default 15)")
    cash.add_argument("--as-of", type=_date, default=None, help="date (default: today)")
    cash.add_argument("--lang", choices=["en", "es"], default="en", help="language (default en)")

    plan_cmd = sub.add_parser("plan", help="check or apply a proposed plan file")
    psub = plan_cmd.add_subparsers(dest="action", required=True, metavar="check|apply|accept")
    for action, about in (("check", "validate a proposed plan and show what it changes"),
                          ("apply", "replace plan.toml with a proposed plan, after checking")):
        cmd = psub.add_parser(action, parents=[_files()], help=about)
        cmd.add_argument("file", type=Path,
                         help="proposed plan (a relative name is looked up in the data folder "
                              "too, e.g. plan.proposed.toml)")
        if action == "apply":
            cmd.add_argument("-y", "--yes", action="store_true", help="apply without asking")
    psub.add_parser("accept", parents=[_files(ledger=False, prices=False)],
                    help="take plan.toml as it is now, after editing it by hand")

    hold = sub.add_parser("holdings", parents=[_files(prices=False)],
                          help="lots, cost basis and transfers in transit")
    hold.add_argument("--as-of", type=_date, default=None, help="date (default: everything)")

    notify = sub.add_parser("notify", parents=[_files()],
                            help="run a scheduled task once and send its message")
    notify.add_argument("task", choices=["recommend", "check"],
                        help="recommend: the contribution orders; check: speaks only if "
                             "something needs attention")
    notify.add_argument("--stdout", action="store_true",
                        help="print the message instead of sending it to Telegram")
    notify.add_argument("--no-fetch", action="store_true", help="use the stored prices")
    notify.add_argument("--always", action="store_true",
                        help="check: send the message even if nothing needs attention")
    notify.add_argument("--lang", choices=["en", "es"], default=None,
                        help="language of the message (default: config.toml, else en)")

    bot = sub.add_parser("bot", parents=[_files()], help="run the Telegram bot")
    bot.add_argument("action", nargs="?", choices=["run", "setup"], default="run",
                     help="run (default), or setup: show the chat id of whoever writes to "
                          "the bot")
    bot.add_argument("--wait", type=int, default=120,
                     help="setup: seconds to wait for a message (default 120)")

    mcp = sub.add_parser("mcp", parents=[_files()],
                         help="serve the MCP tools for agents over stdio (needs aquifer[mcp])")
    mcp.add_argument("--read-only", action="store_true",
                     help="only the reading tools: no price update, nothing recorded")
    mcp.add_argument("--ask", action="store_true",
                     help="ask you directly, through the agent's application, before every write")
    mcp.add_argument("--lang", choices=["en", "es"], default=None,
                     help="language of that question (default: config.toml, else en)")

    deploy = sub.add_parser("deploy", parents=[_files()],
                            help="copy aquifer and the data to a folder for an agent's "
                                 "container (e.g. a NAS share)")
    deploy.add_argument("target", type=Path, help="the folder, as this computer sees it")
    deploy.add_argument("--no-hint", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("setup-hermes",
                   help="inside the container: connect a deployed folder to Hermes")

    schema = sub.add_parser("schema", help="write the JSON Schemas of every file format")
    schema.add_argument("--out", type=Path, required=True, help="output directory")
    return parser


def _workspace(args: argparse.Namespace) -> Workspace:
    return Workspace.locate(
        getattr(args, "home", None),
        getattr(args, "plan", None),
        getattr(args, "ledger", None),
        getattr(args, "prices", None),
    )


def _require(path: Path, what: str) -> Path:
    if not path.exists():
        raise InputError([f"{what} {path} not found; create the data folder with `aquifer init`"])
    return path


# --------------------------------------------------------------------------- commands

PLAN_CHANGED = ("warning: plan.toml changed without `aquifer plan apply`. If you changed it, "
                "run `aquifer plan accept`; if not, check it (the previous version may be in "
                "plan.toml.bak).")

DEPLOY_STATES = {
    "copied": "copied from this computer",
    "kept": "kept (the copy there is the live one)",
    "template": "template: fill it in",
}

DEPLOY_NEXT = """
Next, inside the agent's container, or ask Hermes to run it:
  sh <this folder, as the container sees it>/install.sh
It installs the dependencies and connects aquifer to Hermes. See docs/MCP.md."""


def _init(args: argparse.Namespace) -> int:
    home = resolve_home(args.home)
    for path in init_workspace(home):
        print(f"created {path}")
    print(f"\nNext: edit {home / 'plan.toml'}, record your positions with `aquifer buy`, "
          "then run `aquifer fetch` and `aquifer status`.")
    return 0


def _status(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    prices = load_prices(ws.prices) if ws.prices.exists() else ()
    as_of: dt.date = args.as_of or dt.date.today()
    try:
        rec = recommend(plan, ledger.operations, prices, as_of, cash_inflow=0.0)
    except LedgerError as err:
        raise ledger.locate(err) from None
    except EmptyPortfolioError:
        print("Nothing is held yet. Record your positions with `aquifer buy`, or see the first "
              "orders with `aquifer recommend AMOUNT`.")
        return 0
    _show(_named(plan, format_status(rec, plan)))
    if plan_changed(ws):
        print("\n" + PLAN_CHANGED)
    return 0


def _recommend(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    prices = load_prices(_require(ws.prices, "prices file"))
    as_of: dt.date = args.as_of or dt.date.today()
    cash = args.amount if args.amount is not None else args.cash
    digest = files_digest([ws.plan, ws.ledger, ws.prices])
    try:
        rec = recommend(plan, ledger.operations, prices, as_of, cash, digest)
    except LedgerError as err:
        raise ledger.locate(err) from None
    _show(_named(plan, format_recommendation(rec)))
    if args.json is not None:
        save_recommendation(rec, args.json)
    return 0


def _fetch(args: argparse.Namespace, get: Getter | None = None) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    get = get if get is not None else http_get
    stored = load_prices(ws.prices) if ws.prices.exists() else ()
    result = update_prices(plan, stored, get, dt.date.today(), max_jump=args.max_jump,
                           accept_jumps=args.accept_jumps, pause=FETCH_PAUSE)
    _show(format_update(result))
    if args.dry_run:
        print("\nDry run: nothing written.")
    elif any(c.status == "updated" for c in result.changes) or not ws.prices.exists():
        backup = save_prices(result.quotes, ws.prices)
        print(f"\nWritten {ws.prices}" + (f" (previous copy: {backup.name})" if backup else ""))
    else:
        print("\nNothing new: file left as it was.")
    return 1 if result.failed or result.kept else 0


def format_update(result: PriceUpdate) -> str:
    """Plain-text table of a price update."""
    rows = [f"{'Asset':<28}{'Stored':>22}{'New':>22}{'Change':>9}  Status"]
    rows.append("-" * len(rows[0]))
    for c in result.changes:
        label = (c.spec.name or c.spec.isin)[:27]
        old = f"{c.old.price:,.4f} {c.old.date:%d/%m}" if c.old else "-"
        new = f"{c.new.price:,.4f} {c.new.date:%d/%m}" if c.new else "-"
        move = f"{c.change:+.2%}" if c.change is not None else ""
        source = f" ({c.new.source})" if c.new and c.status == "updated" else ""
        rows.append(f"{label:<28}{old:>22}{new:>22}{move:>9}  {c.status}{source}")
        if c.detail:
            rows.append(f"    {c.detail}")
    return "\n".join(rows)


def _token(config: Config) -> str:
    name = config.telegram.token_env
    token = os.environ.get(name, "").strip()
    if not token:
        raise InputError([f"no Telegram bot token: put the one @BotFather gave you in the "
                          f"environment variable {name}"])
    return token


def _chats(config: Config) -> tuple[int, ...]:
    if not config.telegram.chat_ids:
        raise InputError(["config.toml: [telegram] chat_ids is empty; "
                          "`aquifer bot setup` shows your chat id"])
    return config.telegram.chat_ids


def _notify(args: argparse.Namespace, get: Getter | None = None) -> int:
    ws = _workspace(args)
    config = load_config(ws.config)
    _require(ws.plan, "plan")
    _require(ws.ledger, "operations log")
    if plan_is_template(ws):
        return 0                  # nothing to remind of until the investor writes the plan
    if not args.stdout:
        api = Telegram(_token(config), post=telegram_post)
        chats = _chats(config)
    fetcher = None if args.no_fetch else (get if get is not None else http_get)
    try:
        report = run_task(args.task, ws, config.now().date(), fetcher, pause=FETCH_PAUSE)
    except EmptyPortfolioError:
        return 0                  # nothing held and nothing to invest: no reminder either
    if args.task == "check" and not report.needs_attention and not args.always:
        return 0
    text = render_report(args.lang or config.telegram.language, report)
    if args.stdout:
        print(text)
    else:
        for chat in chats:
            api.send(chat, text)
    return 0


def _bot(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    config = load_config(ws.config)
    api = Telegram(_token(config), post=telegram_post)
    if args.action == "setup":
        print(f"Send any message to your bot from Telegram; waiting up to {args.wait} s...")
        found = discover_chats(api, args.wait, config.telegram.language)
        if not found:
            print("No message arrived.")
            return 1
        for chat_id, name in found:
            print(f"  chat id {chat_id}  {name}")
        ids = ", ".join(str(c) for c, _ in found)
        print(f"\nAdd to {ws.config}:\n\n[telegram]\nchat_ids = [{ids}]")
        return 0
    _require(ws.plan, "plan")
    _require(ws.ledger, "operations log")
    _chats(config)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bot = Bot(ws, config, api, http_get, config.now, pause=FETCH_PAUSE)
    print(f"aquifer bot running on {ws.home}; Ctrl+C stops it.", flush=True)
    try:
        bot.run()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


def _mcp(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    config = load_config(ws.config)
    try:
        from aquifer import mcp_server
    except ImportError:
        raise InputError(['the MCP server needs the optional extra: pip install "aquifer[mcp]"'])
    # stdout carries the protocol: nothing else may be printed there.
    service = Service(ws, config.now, None if args.read_only else http_get, pause=FETCH_PAUSE,
                      lang=args.lang or config.telegram.language)
    mcp_server.run(service, read_only=args.read_only, ask=args.ask)
    return 0


def _deploy(args: argparse.Namespace) -> int:
    done = deploy(args.target, _workspace(args))
    print(f"Deployed to {done.root}: code updated.")
    for name, what in done.files:
        print(f"  {name:<18} {DEPLOY_STATES[what]}")
    if not args.no_hint:
        print(DEPLOY_NEXT)
    return 0


def _setup_hermes() -> int:
    root = os.environ.get(ENV_ROOT)
    if not root:
        raise InputError(["run it through the launcher of a deployed folder: "
                          "sh <folder>/install.sh"])
    for line in setup_hermes(Path(root)):
        print(line)
    print("\nDone. Restart Hermes, or send /reload-mcp in a chat.")
    ws = Workspace.locate()
    try:
        load_plan(ws.plan)
    except (InputError, OSError):
        print(f"\nYour plan is still the template. Write yours in {ws.plan}: by hand, by asking "
              "Hermes to help (it drafts and checks it), or with `aquifer deploy` from a "
              "computer that has it.")
    return 0


#: Asks a yes/no question; replaced in tests.
Ask = Callable[[str], bool]


def _ask(question: str) -> bool:
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        print()
        return False
    return answer.strip().lower() in ("y", "yes")


def _describe(plan: Plan, op: Operation) -> str:
    spec = plan.asset(op.isin)
    name = f"{spec.name or spec.isin}" + (f" ({spec.alias})" if spec.alias else "")
    amount = f" for {op.amount:,.2f} EUR" if op.amount is not None else ""
    if op.kind == "buy":
        head = f"Buy {op.units:,.6g} units of {name}{amount}"
    elif op.kind == "sell":
        head = f"Sell {op.units:,.6g} units of {name}{amount}"
    elif op.kind == "transfer_out":
        assert op.counterparty is not None
        head = (f"Transfer out: redeem {op.units:,.6g} units of {name}{amount}, "
                f"going to {plan.label(op.counterparty)}")
    elif op.kind == "split":
        head = f"Split of {name}: {op.units:,.6g} new units for each old one"
    else:
        assert op.counterparty is not None
        head = f"Transfer in: {op.units:,.6g} units of {name} received from {plan.label(op.counterparty)}"
    return f"{head}, on {op.date}" + (f'  "{op.note}"' if op.note else "")


def format_preview(plan: Plan, pv: Preview) -> str:
    """The preview shown before an operation is recorded."""
    op = pv.operation
    rows = [_describe(plan, op)]
    if pv.unit_price is not None:
        last = (f" (last known {pv.last_price.price:,.4f} on {pv.last_price.date})"
                if pv.last_price is not None else "")
        rows.append(f"  Price per unit: {pv.unit_price:,.4f} EUR{last}")
    for isin, before in pv.before.items():
        after = pv.after[isin]
        rows.append(
            f"  {plan.label(isin)}: {before.units:,.6g} -> {after.units:,.6g} units; "
            f"cost basis {before.cost_basis:,.2f} -> {after.cost_basis:,.2f} EUR"
            + (f"; in transit {after.in_transit:,.2f} EUR" if after.in_transit else "")
        )
    if pv.realized_gain is not None and pv.tax is not None:
        rows.append(f"  Realised gain: {pv.realized_gain:+,.2f} EUR; "
                    f"estimated extra tax this year: {pv.tax:,.2f} EUR")
    rows.extend(f"  ! {w}" for w in pv.warnings)
    return "\n".join(rows)


def _show(text: str) -> None:
    """Print a report, in colour if the output is a terminal that can show it."""
    print(paint(text) if wanted(sys.stdout) else text)


def _named(plan: Plan | None, text: str) -> str:
    """Replace the plan's ISINs in a message by their alias or name."""
    return text if plan is None else plan.named(text)


def _resolve(plan: Plan, ref: str) -> str:
    try:
        return plan.resolve(ref).isin
    except KeyError as err:
        raise OperationError(err.args[0]) from None


def _record(ws: Workspace, plan: Plan, op: Operation, yes: bool, ask: Ask) -> int:
    ledger = load_ledger(ws.ledger) if ws.ledger.exists() else None
    digest = file_digest(ws.ledger)
    prices = load_prices(ws.prices) if ws.prices.exists() else ()
    pv = preview(plan, ledger.operations if ledger else (), prices, op, dt.date.today())
    _show(_named(plan, format_preview(plan, pv)))
    if not yes and not ask("Record this operation?"):
        print("Cancelled: nothing written.")
        return 1
    backup = append_operation(op, ws.ledger, expected_digest=digest)
    print(f"Recorded in {ws.ledger}" + (f" (previous copy: {backup.name})" if backup else ""))
    return 0


def _operation(args: argparse.Namespace, ask: Ask) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    try:
        return _operation_in(args, ask, ws, plan)
    except OperationError as err:
        raise OperationError(_named(plan, str(err))) from None


def _operation_in(args: argparse.Namespace, ask: Ask, ws: Workspace, plan: Plan) -> int:
    date: dt.date = args.date or dt.date.today()
    kind: OperationKind
    if args.command in ("buy", "sell"):
        kind = args.command
        op = make_operation(plan, kind, args.asset, args.units, args.amount, date, note=args.note)
    elif args.command == "split":
        op = make_operation(plan, "split", args.asset, args.ratio, None, date, note=args.note)
    elif args.direction == "out":
        op = make_operation(plan, "transfer_out", args.source, args.units, args.amount, date,
                            counterparty=args.target, note=args.note)
    else:
        source = args.source
        if source is None:
            ledger = load_ledger(_require(ws.ledger, "operations log"))
            try:
                holdings = replay(ledger.operations)
            except LedgerError as err:
                raise ledger.locate(err) from None
            source = pending_source(plan, holdings, _resolve(plan, args.target))
        op = make_operation(plan, "transfer_in", args.target, args.units, args.amount, date,
                            counterparty=source, note=args.note)
    return _record(ws, plan, op, args.yes, ask)


def _undo(args: argparse.Namespace, ask: Ask) -> int:
    ws = _workspace(args)
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    if not ledger.operations:
        print("No operations to remove.")
        return 1
    digest = file_digest(ws.ledger)
    last = ledger.operations[-1]
    plan = load_plan(ws.plan) if ws.plan.exists() else None
    shown = _describe(plan, last) if plan is not None and last.isin in plan.isins else (
        f"{last.kind} {last.units:g} units of {last.isin} on {last.date}")
    print(f"Last operation (line {ledger.lines[-1]} of {ws.ledger.name}):\n  {shown}")
    if not args.yes and not ask("Remove it?"):
        print("Cancelled: nothing written.")
        return 1
    _, backup = remove_last_operation(ws.ledger, expected_digest=digest)
    print(f"Removed from {ws.ledger}" + (f" (previous copy: {backup.name})" if backup else ""))
    return 0


def _history(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    plan = current_plan(ws.plan)
    ops = ledger.operations[-args.n:] if args.n > 0 else ()
    if not ops:
        print("No operations recorded.")
        return 0
    print(f"{'Date':<12}{'Kind':<14}{'Asset':<24}{'Units':>14}{'Amount':>14}  Other / note")
    for op in ops:
        label = plan.label(op.isin) if plan else op.isin
        other = (plan.label(op.counterparty) if plan else op.counterparty) if op.counterparty else ""
        amount = f"{op.amount:,.2f}" if op.amount is not None else ""
        extra = " ".join(x for x in (other, op.note) if x)
        print(f"{op.date.isoformat():<12}{op.kind:<14}{label[:23]:<24}{op.units:>14,.6g}"
              f"{amount:>14}  {extra}")
    return 0


def format_sale(plan: Plan, sim: SaleSimulation) -> str:
    """Plain-text result of :func:`~aquifer.bookkeeping.simulate_sale`."""
    rows = [
        f"Selling {sim.units:,.6g} of {sim.held:,.6g} units of {plan.label(sim.isin)} at "
        f"{sim.price:,.4f} EUR (price of {sim.price_date}): {sim.proceeds:,.2f} EUR",
        f"  Cost of those units, oldest first: {sim.cost:,.2f} EUR",
        f"  Gain: {sim.gain:+,.2f} EUR (already realised this year: {sim.prior_gain:+,.2f})",
        f"  Estimated extra tax: {sim.tax:,.2f} EUR ({sim.effective_rate:.1%} of the sale)",
    ]
    rows.extend(f"  ! {n}" for n in sim.notes)
    return "\n".join(rows)


def _tax(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    prices = load_prices(ws.prices) if ws.prices.exists() else ()
    if (args.units is None) == (args.eur is None):
        raise OperationError("give the units to sell, or --eur with the amount")
    sim = simulate_sale(plan, ledger.operations, prices, args.asset,
                        args.as_of or dt.date.today(), units=args.units, amount=args.eur)
    _show(plan.named(format_sale(plan, sim)))
    return 0


def _withdraw(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    plan = load_plan(_require(ws.plan, "plan"))
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    prices = load_prices(_require(ws.prices, "prices file"))
    try:
        advice = withdraw(plan, ledger.operations, prices, args.amount,
                          args.as_of or dt.date.today(), Assumptions(args.years))
    except LedgerError as err:
        raise ledger.locate(err) from None
    _show(render_withdrawal(args.lang, plan, advice))
    return 0


def _plan_cmd(args: argparse.Namespace, ask: Ask) -> int:
    ws = _workspace(args)
    if args.action == "accept":
        load_plan(_require(ws.plan, "plan"))
        seal_plan(ws)
        print(f"{ws.plan} accepted as it is now.")
        return 0
    file: Path = args.file
    if not file.exists() and not file.is_absolute() and (ws.home / file).exists():
        file = ws.home / file
    text = _require(file, "proposed plan").read_text(encoding="utf-8-sig")
    current = current_plan(ws.plan)
    ledger = load_ledger(ws.ledger) if ws.ledger.exists() else None
    prices = load_prices(ws.prices) if ws.prices.exists() else ()
    result = check_plan(text, current, ledger.operations if ledger else (), prices,
                        dt.date.today())
    named = result.plan or current
    show = (lambda line: named.named(line)) if named else (lambda line: line)
    if result.problems:
        print(f"{file.name} cannot be used:")
        for problem in result.problems:
            print(f"  - {show(problem)}")
        return 2
    print(f"{file.name} is valid.")
    if result.changes:
        print("Changes against the current plan:")
        for change in result.changes:
            print(f"  - {show(change)}")
    elif current is not None:
        print("No changes against the current plan.")
    if result.recommendation is not None and result.plan is not None:
        print("\nThis month's recommendation under it:\n")
        _show(result.plan.named(format_recommendation(result.recommendation)))
    if args.action == "check":
        return 0
    if not args.yes and not ask(f"Replace {ws.plan} with {file.name}?"):
        print("Cancelled: nothing written.")
        return 1
    backup = save_plan_text(text, ws.plan)
    seal_plan(ws)
    print(f"Written {ws.plan}" + (f" (previous copy: {backup.name})" if backup else ""))
    return 0


def _holdings(args: argparse.Namespace) -> int:
    ws = _workspace(args)
    ledger = load_ledger(_require(ws.ledger, "operations log"))
    try:
        holdings = replay(ledger.operations, args.as_of)
    except LedgerError as err:
        raise ledger.locate(err) from None
    plan = current_plan(ws.plan)

    def name(isin: str) -> str:
        return plan.label(isin) if plan else isin

    print(f"{'Asset':<16}{'Acquired':<12}{'Units':>16}{'Cost':>14}")
    for lot in holdings.lots:
        print(f"{name(lot.isin)[:15]:<16}{lot.acquired.isoformat():<12}{lot.units:>16,.6f}"
              f"{lot.cost:>14,.2f}")
    for isin in holdings.isins:
        print(
            f"{name(isin)[:15]:<16}{'total':<12}{holdings.units(isin):>16,.6f}"
            f"{holdings.cost_basis(isin):>14,.2f}"
        )
    for p in holdings.pending:
        print(f"In transit since {p.date}: {p.amount:,.2f} EUR, {name(p.source)} -> "
              f"{name(p.target)}")
    years = sorted({d.date.year for d in holdings.disposals})
    for year in years:
        print(f"Realised gain {year}: {holdings.realized_gain(year):,.2f} EUR")
    return 0


def main(argv: Sequence[str] | None = None, ask: Ask = _ask) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            return _init(args)
        if args.command == "status":
            return _status(args)
        if args.command == "recommend":
            return _recommend(args)
        if args.command == "fetch":
            return _fetch(args)
        if args.command in ("buy", "sell", "transfer", "split"):
            return _operation(args, ask)
        if args.command == "undo":
            return _undo(args, ask)
        if args.command == "history":
            return _history(args)
        if args.command == "holdings":
            return _holdings(args)
        if args.command == "tax":
            return _tax(args)
        if args.command == "withdraw":
            return _withdraw(args)
        if args.command == "plan":
            return _plan_cmd(args, ask)
        if args.command == "notify":
            return _notify(args)
        if args.command == "bot":
            return _bot(args)
        if args.command == "mcp":
            return _mcp(args)
        if args.command == "deploy":
            return _deploy(args)
        if args.command == "setup-hermes":
            return _setup_hermes()
        for path in export_schemas(args.out):
            print(path)
        return 0
    except (InputError, OperationError, ValueError) as err:
        print("error:", file=sys.stderr)
        for line in str(err).splitlines():
            print(f"  {line}", file=sys.stderr)
        return 2
    except (OSError, TelegramError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
