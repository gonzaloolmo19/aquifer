"""Command line: ``aquifer recommend``, ``aquifer holdings``, ``aquifer schema``.

Exit codes: 0 success, 2 invalid input (every problem is printed).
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
    save_recommendation,
)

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
