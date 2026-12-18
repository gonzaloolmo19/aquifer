"""Command line: ``aquifer recommend``, ``fetch``, ``holdings``, ``schema``.

Exit codes: 0 success; 1 ``fetch`` needs a look: some asset could not be priced,
or its new price was held back (the others were still saved); 2 invalid input
(every problem is printed).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Sequence
from pathlib import Path

from aquifer.advice import format_recommendation, recommend
from aquifer.holdings import LedgerError, replay
from aquifer.io import (
    InputError,
    export_schemas,
    files_digest,
    load_ledger,
    load_plan,
    load_prices,
    save_prices,
    save_recommendation,
)
from aquifer.sources import DEFAULT_MAX_JUMP, Getter, PriceUpdate, http_get, update_prices

__all__ = ["main"]


def _date(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a date as YYYY-MM-DD; got {text!r}") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aquifer", description="Where to put the next contribution, and when to rebalance."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("recommend", help="orders for a contribution on a date")
    rec.add_argument("--plan", type=Path, required=True, help="plan file (TOML)")
    rec.add_argument("--ledger", type=Path, required=True, help="operations log (CSV)")
    rec.add_argument("--prices", type=Path, required=True, help="prices (CSV)")
    rec.add_argument("--cash", type=float, default=None,
                     help="new cash in EUR (default: the plan's contribution)")
    rec.add_argument("--as-of", type=_date, default=None, help="date (default: today)")
    rec.add_argument("--json", type=Path, default=None, help="also write the result as JSON")

    fetch = sub.add_parser("fetch", help="download the latest price of every plan asset")
    fetch.add_argument("--plan", type=Path, required=True, help="plan file (TOML)")
    fetch.add_argument("--prices", type=Path, required=True,
                       help="prices file (CSV) to update; created if missing")
    fetch.add_argument("--dry-run", action="store_true", help="show the result, write nothing")
    fetch.add_argument("--accept-jumps", action="store_true",
                       help="accept moves above --max-jump, after checking them by hand")
    fetch.add_argument("--max-jump", type=float, default=DEFAULT_MAX_JUMP,
                       help="largest move against the stored price accepted without checking (default 0.15)")

    hold = sub.add_parser("holdings", help="lots, cost basis and transfers in transit")
    hold.add_argument("--ledger", type=Path, required=True, help="operations log (CSV)")
    hold.add_argument("--as-of", type=_date, default=None, help="date (default: everything)")

    schema = sub.add_parser("schema", help="write the JSON Schemas of every file format")
    schema.add_argument("--out", type=Path, required=True, help="output directory")
    return parser


def _recommend(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    ledger = load_ledger(args.ledger)
    prices = load_prices(args.prices)
    as_of: dt.date = args.as_of or dt.date.today()
    digest = files_digest([args.plan, args.ledger, args.prices])
    try:
        rec = recommend(plan, ledger.operations, prices, as_of, args.cash, digest)
    except LedgerError as err:
        raise ledger.locate(err) from None
    print(format_recommendation(rec))
    if args.json is not None:
        save_recommendation(rec, args.json)
    return 0


#: Seconds between assets when fetching, to be polite to the websites.
FETCH_PAUSE = 1.0


def _fetch(args: argparse.Namespace, get: Getter | None = None) -> int:
    plan = load_plan(args.plan)
    get = get if get is not None else http_get
    stored = load_prices(args.prices) if args.prices.exists() else ()
    result = update_prices(plan, stored, get, dt.date.today(), max_jump=args.max_jump,
                           accept_jumps=args.accept_jumps, pause=FETCH_PAUSE)
    print(format_update(result))
    if args.dry_run:
        print("\nDry run: nothing written.")
    elif any(c.status == "updated" for c in result.changes) or not args.prices.exists():
        backup = save_prices(result.quotes, args.prices)
        print(f"\nWritten {args.prices}" + (f" (previous copy: {backup.name})" if backup else ""))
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


def _holdings(args: argparse.Namespace) -> int:
    ledger = load_ledger(args.ledger)
    try:
        holdings = replay(ledger.operations, args.as_of)
    except LedgerError as err:
        raise ledger.locate(err) from None
    print(f"{'ISIN':<14}{'Acquired':<12}{'Units':>16}{'Cost':>14}")
    for lot in holdings.lots:
        print(f"{lot.isin:<14}{lot.acquired.isoformat():<12}{lot.units:>16,.6f}{lot.cost:>14,.2f}")
    for isin in holdings.isins:
        print(
            f"{isin:<14}{'total':<12}{holdings.units(isin):>16,.6f}"
            f"{holdings.cost_basis(isin):>14,.2f}"
        )
    for p in holdings.pending:
        print(f"In transit since {p.date}: {p.amount:,.2f} EUR, {p.source} -> {p.target}")
    years = sorted({d.date.year for d in holdings.disposals})
    for year in years:
        print(f"Realised gain {year}: {holdings.realized_gain(year):,.2f} EUR")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "recommend":
            return _recommend(args)
        if args.command == "holdings":
            return _holdings(args)
        if args.command == "fetch":
            return _fetch(args)
        for path in export_schemas(args.out):
            print(path)
        return 0
    except (InputError, ValueError) as err:
        print("error:", file=sys.stderr)
        for line in str(err).splitlines():
            print(f"  {line}", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
