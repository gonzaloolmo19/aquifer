"""Where the data lives: one folder with ``plan.toml``, ``ledger.csv`` and ``prices.csv``.

The same folder holds the optional ``config.toml`` of the notifier and the bot
(:mod:`aquifer.contracts.config`) and ``bot_state.json``, the bot's memory.

The folder is, in order of precedence:

1. ``--home DIR`` on the command line;
2. the ``AQUIFER_HOME`` environment variable;
3. ``~/.aquifer``.

Each file can still be given on its own (``--plan``, ``--ledger``, ``--prices``),
which overrides the one in the folder. The plan can also come from the
``AQUIFER_PLAN`` environment variable, so it can live in a folder of its own: for
example one mounted read-only in an agent's container. :func:`init_workspace` creates a folder
with a commented plan template and empty files.

:func:`plan_changed` notices a plan edited without ``aquifer plan apply`` (by hand, or by an
agent with file tools): the folder keeps the SHA-256 of the plan last applied or accepted.
It detects, it does not prevent: whoever can write the plan can also rewrite the seal.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from aquifer.io import LEDGER_COLUMNS, PRICE_COLUMNS

__all__ = [
    "DEFAULT_HOME",
    "ENV_HOME",
    "ENV_PLAN",
    "ENV_ROOT",
    "PLAN_TEMPLATE",
    "Workspace",
    "init_workspace",
    "plan_changed",
    "plan_is_template",
    "resolve_home",
    "seal_plan",
]

ENV_HOME: Final = "AQUIFER_HOME"
ENV_PLAN: Final = "AQUIFER_PLAN"
#: Set by the launcher of a deployed folder (:mod:`aquifer.deploy`): that folder.
ENV_ROOT: Final = "AQUIFER_ROOT"
#: Holds the SHA-256 of the plan as last applied or accepted.
SEAL_FILE: Final = "plan.sha256"
DEFAULT_HOME: Final = Path("~/.aquifer")
PLAN_FILE: Final = "plan.toml"
LEDGER_FILE: Final = "ledger.csv"
PRICES_FILE: Final = "prices.csv"
CONFIG_FILE: Final = "config.toml"
STATE_FILE: Final = "bot_state.json"


def resolve_home(explicit: Path | None = None) -> Path:
    """The data folder: ``explicit``, else ``$AQUIFER_HOME``, else ``~/.aquifer``."""
    if explicit is not None:
        return explicit.expanduser()
    env = os.environ.get(ENV_HOME)
    return Path(env).expanduser() if env else DEFAULT_HOME.expanduser()


@dataclass(frozen=True, slots=True)
class Workspace:
    """The three data files, and where the notifier keeps its settings and state."""

    home: Path
    plan: Path
    ledger: Path
    prices: Path

    @property
    def config(self) -> Path:
        return self.home / CONFIG_FILE

    @property
    def state(self) -> Path:
        return self.home / STATE_FILE

    @property
    def seal(self) -> Path:
        return self.home / SEAL_FILE

    @classmethod
    def locate(
        cls,
        home: Path | None = None,
        plan: Path | None = None,
        ledger: Path | None = None,
        prices: Path | None = None,
    ) -> Workspace:
        """Files of the data folder, each one overridable (the plan also by ``$AQUIFER_PLAN``)."""
        root = resolve_home(home)
        if plan is None and os.environ.get(ENV_PLAN):
            plan = Path(os.environ[ENV_PLAN]).expanduser()
        return cls(
            root,
            plan if plan is not None else root / PLAN_FILE,
            ledger if ledger is not None else root / LEDGER_FILE,
            prices if prices is not None else root / PRICES_FILE,
        )


PLAN_TEMPLATE: Final = '''\
# aquifer plan. Format: docs/DATA.md. Edit the assets below, then run `aquifer status`.
schema_version = 1

[policy]
transfer_cost = 0.0008   # EUR lost per EUR moved between funds (days out of the market)
fixed_cost = 2.0         # EUR per rebalancing event
# allow_sales = true     # allow tax-free transfers between funds

[contribution]
amount = 500.0           # usual monthly contribution, the default of `aquifer recommend`
day_of_month = 1

# One [[assets]] block per asset; the target weights sum to 1.
# Uncomment and replace these examples with your own funds and ETFs.
#
# [[assets]]
# isin = "IE00B03HCZ61"
# name = "Global equity index fund"
# alias = "world"          # short name for the command line
# kind = "fund"            # "fund" (tax-free transfers) or "etf"
# target_weight = 0.70
#
# [[assets]]
# isin = "IE00B4L5Y983"
# name = "World equity ETF"
# alias = "etf"
# kind = "etf"
# target_weight = 0.30
# cost = 0.0005            # half the bid-ask spread
'''

LEDGER_TEMPLATE: Final = (
    "# Operations log. Record operations with `aquifer buy`, `sell`, `transfer`;\n"
    "# to start, enter each current position as one buy per purchase lot.\n"
    + ",".join(LEDGER_COLUMNS) + "\n"
)
PRICES_TEMPLATE: Final = (
    "# Latest prices; `aquifer fetch` keeps this file up to date.\n"
    + ",".join(PRICE_COLUMNS) + "\n"
)


CONFIG_TEMPLATE: Final = """\
# Settings of `aquifer bot` and `aquifer notify` (docs/BOT.md). All optional.
# timezone = "Europe/Madrid"       # default: the computer's

[telegram]
# The bot token goes in the environment variable AQUIFER_TELEGRAM_TOKEN, never here.
chat_ids = []                      # `aquifer bot setup` shows yours
language = "en"                    # "en" or "es"

# The schedule. Without [[jobs]] blocks these two run:
#
# [[jobs]]
# task = "recommend"               # the contribution orders
# every = "month"                  # "day", "week" or "month"
# # on = 1                         # day 1-28; default: the plan's day_of_month
# at = "09:00"
#
# [[jobs]]
# task = "check"                   # writes only if something needs attention
# every = "week"
# on = "mon"                       # "mon".."sun"
# at = "09:00"
"""


def init_workspace(home: Path) -> list[Path]:
    """Create the data folder: plan and settings templates, empty log and prices.

    Raises:
        FileExistsError: One of the files already exists; nothing is written.
    """
    ws = Workspace.locate(home)
    files = {ws.plan: PLAN_TEMPLATE, ws.ledger: LEDGER_TEMPLATE, ws.prices: PRICES_TEMPLATE,
             ws.config: CONFIG_TEMPLATE}
    existing = [p for p in files if p.exists()]
    if existing:
        raise FileExistsError(f"{existing[0]} already exists; nothing was written")
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return list(files)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seal_plan(ws: Workspace) -> None:
    """Record the current plan as the approved one (after ``plan apply`` or ``plan accept``)."""
    ws.seal.parent.mkdir(parents=True, exist_ok=True)
    ws.seal.write_text(_digest(ws.plan) + "\n", encoding="utf-8")


def plan_changed(ws: Workspace) -> bool:
    """Whether the plan differs from the one last applied or accepted.

    Call it only after the plan loaded without errors. With no seal yet, the current plan
    is sealed and taken as approved: a template is never sealed, since it does not load.
    A folder where the seal cannot be written reports no change.
    """
    try:
        digest = _digest(ws.plan)
    except FileNotFoundError:
        return False
    try:
        sealed = ws.seal.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        try:
            seal_plan(ws)
        except OSError:
            pass
        return False
    return sealed != digest


def plan_is_template(ws: Workspace) -> bool:
    """Whether the plan is still the untouched template of :func:`init_workspace`."""
    try:
        return ws.plan.read_text(encoding="utf-8-sig") == PLAN_TEMPLATE
    except OSError:
        return False
