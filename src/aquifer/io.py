"""Reading and writing the files of ``docs/DATA.md``. The only module that touches disk.

* Plan: TOML (:func:`load_plan`). Notifier settings: TOML (:func:`load_config`).
* Operations log and prices: CSV with a header row (:func:`load_ledger`,
  :func:`load_prices`). Blank lines and lines starting with ``#`` are skipped,
  so the files can carry comments. Empty cells mean "not given".
* Prices are rewritten safely by :func:`save_prices` (temporary file, backup,
  atomic replace). The operations log is only ever appended to, or has its last
  row removed, the same way and under a lock (:func:`append_operation`,
  :func:`remove_last_operation`).
* Recommendation: JSON (:func:`save_recommendation`). The bot's memory: JSON
  (:func:`load_state`, :func:`save_state`).
* JSON Schemas of every contract (:func:`export_schemas`).

Every loader validates the whole file and raises :class:`InputError` with
**all** the problems found, each with its file and line.
"""

from __future__ import annotations

import csv
import hashlib
import io as _io
import json
import os
import shutil
import sys
import tomllib
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeVar

from pydantic import BaseModel, ValidationError

from aquifer.contracts.config import Config
from aquifer.contracts.ledger import Operation
from aquifer.contracts.plan import Plan
from aquifer.contracts.prices import PriceQuote
from aquifer.contracts.recommendation import Recommendation
from aquifer.holdings import LedgerError
from aquifer.notices import notice

__all__ = [
    "LEDGER_COLUMNS",
    "PRICE_COLUMNS",
    "InputError",
    "Ledger",
    "LedgerChangedError",
    "append_operation",
    "append_operations",
    "export_schemas",
    "files_digest",
    "load_config",
    "load_ledger",
    "load_plan",
    "load_prices",
    "load_recommendation",
    "load_state",
    "parse_plan",
    "remove_last_operation",
    "save_plan_text",
    "save_prices",
    "save_recommendation",
    "save_state",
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


def _read_text(path: Path) -> str:
    """The text of an input file; a file that is not UTF-8 is an :class:`InputError`."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as err:
        line = err.object[:err.start].count(b"\n") + 1
        raise InputError([f"{path.name}:{line}: not UTF-8 text; save the file as UTF-8"]) from None


def load_plan(path: Path) -> Plan:
    """Read and validate a plan file (TOML)."""
    return parse_plan(_read_text(path), path.name)


def parse_plan(text: str, name: str = "plan") -> Plan:
    """Validate the text of a plan file; ``name`` labels the problems."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise InputError([f"{name}: not valid TOML: {err}"]) from None
    if not data.get("assets"):  # the template of ``aquifer init``, above all
        raise InputError([notice("no_assets", file=name)])
    try:
        return Plan.model_validate(data)
    except ValidationError as err:
        raise InputError(_errors(name, err)) from None


def save_plan_text(text: str, path: Path) -> Path | None:
    """Replace a plan file with ``text`` (already checked), keeping ``<name>.bak``."""
    return _replace_text(path, text if text.endswith("\n") else text + "\n")


def load_config(path: Path) -> Config:
    """Read the notifier settings (TOML); a missing file gives the defaults."""
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(_read_text(path))
    except tomllib.TOMLDecodeError as err:
        raise InputError([f"{path.name}: not valid TOML: {err}"]) from None
    try:
        return Config.model_validate(data)
    except ValidationError as err:
        raise InputError(_errors(path.name, err)) from None


def _load_csv(
    path: Path, model: type[M], columns: Sequence[str], required: Sequence[str]
) -> tuple[list[M], list[tuple[int, int]]]:
    """The rows of a CSV file as ``model``, each with its first and last line in the file."""
    problems: list[str] = []
    items: list[M] = []
    spans: list[tuple[int, int]] = []
    end = 0
    with _io.StringIO(_read_text(path)) as fh:
        reader = csv.reader(fh)
        header: list[str] | None = None
        for row in reader:
            start, end = end + 1, reader.line_num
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
                spans.append((start, end))
            except ValidationError as err:
                problems.extend(_errors(f"{path.name}:{reader.line_num}", err))
    if header is None and not problems:
        problems.append(f"{path.name}: no header row")
    if problems:
        raise InputError(problems)
    return items, spans


@dataclass(frozen=True, slots=True)
class Ledger:
    """An operations log read from a file, with the first and last line of each operation.

    A row takes one line, except in a hand-written log with a line break inside quotes.
    """

    path: Path
    operations: tuple[Operation, ...]
    spans: tuple[tuple[int, int], ...]

    @property
    def lines(self) -> tuple[int, ...]:
        """The line where each operation starts."""
        return tuple(start for start, _ in self.spans)

    def locate(self, err: LedgerError) -> InputError:
        """Turn a replay error into an input error that names the file and line."""
        return InputError([f"{self.path.name}:{self.lines[err.index]}: {err.detail}"])


def load_ledger(path: Path) -> Ledger:
    """Read and validate an operations log (CSV)."""
    ops, spans = _load_csv(path, Operation, LEDGER_COLUMNS, _LEDGER_REQUIRED)
    return Ledger(path, tuple(ops), tuple(spans))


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


class LedgerChangedError(InputError):
    """The operations log changed between the preview and the write."""


def file_digest(path: Path) -> str:
    """SHA-256 of a file's content, or of nothing if it does not exist."""
    return hashlib.sha256(path.read_bytes() if path.exists() else b"").hexdigest()


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Exclusive lock on ``<path>.lock``, so two writers never interleave."""
    lock = path.with_name(path.name + ".lock")
    with lock.open("a+b") as fh:
        if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _replace_text(path: Path, text: str) -> Path | None:
    """Write ``text`` to ``path`` via a temporary file; keep the old file as ``.bak``."""
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    backup: Path | None = None
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        shutil.copy2(path, backup)
    os.replace(tmp, path)
    return backup


def _operation_cells(op: Operation) -> dict[str, str]:
    return {
        "date": op.date.isoformat(),
        "kind": op.kind,
        "isin": op.isin,
        "units": repr(op.units),
        "amount": repr(op.amount) if op.amount is not None else "",
        "counterparty": op.counterparty or "",
        "note": op.note,
    }


def _lines(text: str) -> list[str]:
    """The lines of ``text``, with their ends, numbered as the CSV reader numbers them.

    ``str.splitlines`` also splits on characters such as U+2028, which may appear in a note.
    """
    return _io.StringIO(text).readlines()


def _csv_line(cells: Sequence[str]) -> str:
    out = _io.StringIO()
    csv.writer(out, lineterminator="\n").writerow(cells)
    return out.getvalue()


def _with_operation(text: str, op: Operation) -> str:
    """The log's text with ``op`` appended, in the column order of its header.

    A header written by hand may hold only some columns, in any order. Columns
    the new row needs are added at the end of the header; older rows, shorter,
    stay valid.
    """
    cells = _operation_cells(op)
    if not text.strip():
        return ",".join(LEDGER_COLUMNS) + "\n" + _csv_line(list(cells.values()))
    lines = _lines(text)
    reader = csv.reader(_io.StringIO(text))
    header: list[str] = []
    for row in reader:
        if any(c.strip() for c in row) and not row[0].lstrip().startswith("#"):
            header = [c.strip().lower().lstrip("\ufeff") for c in row]
            break
    at = reader.line_num - 1
    extra = [c for c in LEDGER_COLUMNS if c not in header and cells[c]]
    if extra:
        ending = "\n" if lines[at].endswith("\n") else ""
        lines[at] = lines[at].rstrip("\r\n") + "," + ",".join(extra) + ending
        header += extra
    body = "".join(lines)
    if not body.endswith("\n"):
        body += "\n"
    return body + _csv_line([cells.get(c, "") for c in header])


def append_operation(op: Operation, path: Path, expected_digest: str | None = None) -> Path | None:
    """Append one operation to the log; return the backup of the previous file.

    Args:
        op: The operation, already checked (:func:`aquifer.bookkeeping.preview`).
        path: The operations log; created with its header if missing. The row
            follows the file's own column order.
        expected_digest: :func:`file_digest` of the log when the operation was
            checked. If the file changed since, nothing is written.

    Raises:
        LedgerChangedError: The log changed after the check.
    """
    return append_operations([op], path, expected_digest)


def append_operations(
    ops: Sequence[Operation], path: Path, expected_digest: str | None = None
) -> Path | None:
    """Append several operations in one write: all of them or none.

    Same rules as :func:`append_operation`.
    """
    with _locked(path):
        if expected_digest is not None and file_digest(path) != expected_digest:
            raise LedgerChangedError([f"{path.name} changed since the preview; run again"])
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        for op in ops:
            text = _with_operation(text, op)
        return _replace_text(path, text)


def remove_last_operation(
    path: Path, expected_digest: str | None = None
) -> tuple[Operation, Path | None]:
    """Remove the last operation row of the log (the last one in the file).

    Comments and blank lines are kept. Returns the removed operation and the backup.

    Raises:
        InputError: The log is invalid or has no operations.
        LedgerChangedError: The log changed after ``expected_digest`` was taken.
    """
    with _locked(path):
        if expected_digest is not None and file_digest(path) != expected_digest:
            raise LedgerChangedError([f"{path.name} changed since the preview; run again"])
        ledger = load_ledger(path)
        if not ledger.operations:
            raise InputError([f"{path.name}: no operations to remove"])
        lines = _lines(path.read_text(encoding="utf-8"))
        start, end = ledger.spans[-1]
        del lines[start - 1:end]
        backup = _replace_text(path, "".join(lines))
        return ledger.operations[-1], backup


def load_state(path: Path) -> dict[str, Any]:
    """The bot's memory; empty if the file is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict[str, Any], path: Path) -> None:
    """Write the bot's memory atomically (no backup: it is rewritten often)."""
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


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
        ("config", Config),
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
