"""Reading and writing the files of ``docs/DATA.md``. The only module that touches disk.

* Plan: TOML (:func:`load_plan`).
* Operations log and prices: CSV with a header row (:func:`load_ledger`,
  :func:`load_prices`). Blank lines and lines starting with ``#`` are skipped,
  so the files can carry comments. Empty cells mean "not given".
* Prices are rewritten safely by :func:`save_prices` (temporary file, backup,
  atomic replace).
* Recommendation: JSON (:func:`save_recommendation`).
* JSON Schemas of every contract (:func:`export_schemas`).

Every loader validates the whole file and raises :class:`InputError` with
**all** the problems found, each with its file and line.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeVar

from pydantic import BaseModel, ValidationError

from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.holdings import LedgerError

__all__ = [
    "LEDGER_COLUMNS",
    "PRICE_COLUMNS",
    "InputError",
    "Ledger",
    "export_schemas",
    "files_digest",
    "load_ledger",
    "load_plan",
    "load_prices",
    "load_recommendation",
    "save_prices",
    "save_recommendation",
]

#: Columns of the operations log; the first four are required.
LEDGER_COLUMNS: Final = ("date", "kind", "isin", "units", "amount", "counterparty", "note")
_LEDGER_REQUIRED: Final = LEDGER_COLUMNS[:4]

#: Columns of the prices file; the first three are required.
PRICE_COLUMNS: Final = ("date", "isin", "price", "currency", "source")
_PRICE_REQUIRED: Final = PRICE_COLUMNS[:3]

M = TypeVar("M", bound=BaseModel)


class InputError(ValueError):
    """One or more input files are invalid. ``problems`` lists each one."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("\n".join(self.problems))


def _where(loc: Iterable[int | str]) -> str:
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            parts.append(f"#{item + 1}")
        else:
            parts.append(item)
    return ".".join(parts) or "(file)"


def _errors(prefix: str, err: ValidationError) -> list[str]:
    out = []
    for e in err.errors():
        msg = str(e["msg"]).removeprefix("Value error, ")
        out.append(f"{prefix}: {_where(e['loc'])}: {msg}")
    return out


def load_plan(path: Path) -> Plan:
    """Read and validate a plan file (TOML)."""
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as err:
        raise InputError([f"{path.name}: not valid TOML: {err}"]) from None
    try:
        return Plan.model_validate(data)
    except ValidationError as err:
        raise InputError(_errors(path.name, err)) from None


def _load_csv(
    path: Path, model: type[M], columns: Sequence[str], required: Sequence[str]
) -> tuple[list[M], list[int]]:
    problems: list[str] = []
    items: list[M] = []
    lines: list[int] = []
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        header: list[str] | None = None
        for row in reader:
            if not any(cell.strip() for cell in row) or row[0].lstrip().startswith("#"):
                continue
            if header is None:
                header = [cell.strip().lower() for cell in row]
                unknown = [c for c in header if c not in columns]
                missing = [c for c in required if c not in header]
                if unknown or missing:
                    problems.append(
                        f"{path.name}:{reader.line_num}: header must use the columns "
                        f"{', '.join(columns)} (required: {', '.join(required)}); "
                        f"unknown: {unknown or 'none'}, missing: {missing or 'none'}"
                    )
                    break
                continue
            if len(row) > len(header):
                problems.append(f"{path.name}:{reader.line_num}: more cells than columns")
                continue
            data: dict[str, Any] = {
                name: cell.strip() for name, cell in zip(header, row) if cell.strip()
            }
            try:
                items.append(model.model_validate(data))
                lines.append(reader.line_num)
            except ValidationError as err:
                problems.extend(_errors(f"{path.name}:{reader.line_num}", err))
    if header is None and not problems:
        problems.append(f"{path.name}: no header row")
    if problems:
        raise InputError(problems)
    return items, lines


@dataclass(frozen=True, slots=True)
class Ledger:
    """An operations log read from a file, with the line of each operation."""

    path: Path
    operations: tuple[Operation, ...]
    lines: tuple[int, ...]

    def locate(self, err: LedgerError) -> InputError:
        """Turn a replay error into an input error that names the file and line."""
        return InputError([f"{self.path.name}:{self.lines[err.index]}: {err.detail}"])


def load_ledger(path: Path) -> Ledger:
    """Read and validate an operations log (CSV)."""
    ops, lines = _load_csv(path, Operation, LEDGER_COLUMNS, _LEDGER_REQUIRED)
    return Ledger(path, tuple(ops), tuple(lines))


def load_prices(path: Path) -> tuple[PriceQuote, ...]:
    """Read and validate a prices file (CSV)."""
    quotes, _ = _load_csv(path, PriceQuote, PRICE_COLUMNS, _PRICE_REQUIRED)
    return tuple(quotes)


def save_prices(quotes: Iterable[PriceQuote], path: Path) -> Path | None:
    """Write a prices file safely; return the backup of the previous one, if any.

    The new content goes to a temporary file next to ``path`` first. Only when it
    is complete is the old file copied to ``<name>.bak`` and replaced, so a failure
    at any point leaves the old file intact.
    """
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(PRICE_COLUMNS)
        for q in quotes:
            writer.writerow([q.date.isoformat(), q.isin, repr(q.price), q.currency, q.source])
        fh.flush()
        os.fsync(fh.fileno())
    backup: Path | None = None
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, backup)
    os.replace(tmp, path)
    return backup


def save_recommendation(rec: Recommendation, path: Path) -> None:
    """Write a recommendation as JSON."""
    path.write_text(rec.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_recommendation(path: Path) -> Recommendation:
    """Read a recommendation written by :func:`save_recommendation`."""
    try:
        return Recommendation.model_validate_json(path.read_bytes())
    except ValidationError as err:
        raise InputError(_errors(path.name, err)) from None


def export_schemas(directory: Path) -> list[Path]:
    """Write the JSON Schema of every contract into ``directory``; return the paths."""
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, model in (
        ("plan", Plan),
        ("operation", Operation),
        ("price", PriceQuote),
        ("recommendation", Recommendation),
    ):
        path = directory / f"{name}.schema.json"
        schema = model.model_json_schema()
        path.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written


def files_digest(paths: Iterable[Path]) -> str:
    """SHA-256 of the files' names and contents, to trace which inputs gave a decision."""
    h = hashlib.sha256()
    for path in paths:
        h.update(path.name.encode())
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()
