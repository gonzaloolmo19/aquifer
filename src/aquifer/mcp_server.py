"""``aquifer mcp``: the MCP server, for agents such as Hermes, Claude or Cursor.

It speaks MCP over stdio: the agent starts ``aquifer mcp`` itself and talks to it
through standard input and output, so no port is opened. Each tool is a method
of :class:`~aquifer.service.Service`; this module only publishes them.

Needs the optional extra: ``pip install "aquifer[mcp]"``.

With ``--read-only`` only the reading tools exist: no price update, nothing
recorded. With ``--ask``, ``confirm`` asks the investor itself, through the agent's
application (MCP elicitation), instead of trusting the agent to have asked. An
application that cannot ask, or a session with nobody in it, writes nothing.
"""

# No `from __future__ import annotations`: the SDK evaluates the annotations of the tools,
# and that of `confirm` names a function local to `build_server`.

from collections.abc import Callable
from functools import wraps
from typing import Annotated, Final, ParamSpec, TypeVar

from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from aquifer.service import (
    PENDING_HOURS,
    CheckResult,
    HistoryEntry,
    HoldingsInfo,
    OperationInput,
    Overview,
    PendingWrite,
    PlanInfo,
    PlanReview,
    PriceReport,
    SaleEstimate,
    Service,
    ServiceError,
    WithdrawalAdvice,
    WriteResult,
)

__all__ = ["INSTRUCTIONS", "build_server"]

P = ParamSpec("P")
R = TypeVar("R")

INSTRUCTIONS: Final = f"""\
aquifer keeps a long-term portfolio of index funds and ETFs on target for an investor in
Spain: it says where each periodic contribution goes and when to move money between funds.
It never trades: the investor places the orders at the broker and reports what was executed.

Rules:
1. Never record anything the investor has not confirmed. preview_operations and preview_undo
   only check and return a summary with a token. Show the summary, including its warnings,
   wait for an explicit yes, then call confirm(token). Tokens last {PENDING_HOURS} hours.
2. Units and amounts come from the investor (what the broker executed), never from the
   estimates of a recommendation. Ask if one is missing.
3. Name assets by their alias (see the plan tool). Money is in EUR.
4. If the investor needs money, call plan_withdrawal: it says what to sell and in what order.
   Otherwise aquifer does not advise selling ETFs to rebalance, because the sale is taxed; a large
   drift alert is information for the investor, not an order. Fund-to-fund transfers
   (traspasos) are tax-free in Spain and are advised when a band is breached.
5. The plan (assets and targets) changes only through `aquifer plan apply`. To help change
   it, read guide("plan"), draft the complete new plan.toml, call check_plan, and show the
   investor the changes and problems. Apply it only if they then ask you to and you have a
   terminal, with the command check_plan gives. Never edit the investor's files directly.
6. When unsure how something works, call guide (topics: overview, plan, operations, taxes,
   prices, reminders) before answering.

Monthly contribution: fetch_prices, then recommend; tell the investor the orders; when they
report what they executed, preview_operations with all of it, show the summary, confirm.
A fund transfer is recorded in two steps: transfer_out when the source fund is redeemed,
transfer_in when the units reach the destination fund, days later.
Periodic check: call check; if needs_attention is false there is nothing to say.
"""

#: Replaces rule 1 when the server asks the investor itself.
_ASK_RULE: Final = f"""\
1. preview_operations and preview_undo only check and return a summary with a token. Tell the
   investor its warnings, then call confirm(token): the investor is shown the summary and
   asked directly, so do not ask for a yes as well. If they refuse, nothing is written; do not
   insist. Tokens last {PENDING_HOURS} hours.
"""


class Approval(BaseModel):  # its docstring and titles would reach the investor's screen
    approve: bool = Field(title="OK")


def _instructions(read_only: bool, ask: bool) -> str:
    text = INSTRUCTIONS
    if ask:
        start, end = text.index("1. Never record"), text.index("2. Units and amounts")
        text = text[:start] + _ASK_RULE + text[end:]
    if read_only:
        text += "\nThis server is read-only: it cannot record anything or update prices.\n"
    return text


_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def _tool_errors(fn: Callable[P, R]) -> Callable[P, R]:
    """Report a :class:`ServiceError` to the agent with its message."""
    @wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except ServiceError as err:
            raise ToolError(str(err)) from None
    return wrapper


def build_server(service: Service, *, read_only: bool = False, ask: bool = False) -> MCPServer:
    """The MCP server publishing ``service``.

    Args:
        service: The actions.
        read_only: Leave out the tools that write.
        ask: ``confirm`` asks the investor before writing (see the module notes).
    """
    server: MCPServer = MCPServer(
        name="aquifer",
        title="aquifer portfolio",
        instructions=_instructions(read_only, ask),
        log_level="WARNING",
    )

    @server.tool(annotations=_READ)
    @_tool_errors
    def plan() -> PlanInfo:
        """The investor's plan: each asset with its alias, kind (fund or ETF) and target
        weight, and the usual monthly contribution. Read-only."""
        return service.plan()

    @server.tool(annotations=_READ)
    @_tool_errors
    def guide(topic: str | None = None) -> str:
        """How aquifer works, for answering the investor and helping with their files.
        Topics: overview, plan (plan.toml fields and rules), operations, taxes, prices,
        reminders (notify, Hermes cron, config.toml). Without a topic, the list."""
        return service.guide(topic)

    @server.tool(annotations=_READ if read_only else ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True,
        open_world_hint=False))
    @_tool_errors
    def check_plan(text: str) -> PlanReview:
        """Check a complete proposed plan.toml (pass the whole file as text) without applying
        it: validation problems, what changes against the current plan, and this month's
        orders under it. A valid proposal is saved as plan.proposed.toml (not in read-only
        mode); the investor applies it. Read guide("plan") first."""
        return service.check_plan(text, save=not read_only)

    @server.tool(annotations=_READ)
    @_tool_errors
    def status() -> Overview:
        """Portfolio value, gains, each asset's weight against its target and band, money in
        transit, and whether anything is due now. Uses the stored prices."""
        return service.status()

    @server.tool(annotations=_READ)
    @_tool_errors
    def recommend(amount: float | None = None) -> Overview:
        """Where a contribution should go, and any transfer between funds. amount: new cash
        in EUR; omit it for the plan's usual contribution, 0 for transfers only. Uses the
        stored prices: call fetch_prices first for fresh ones."""
        return service.recommend(amount)

    @server.tool(annotations=_READ)
    @_tool_errors
    def history(limit: int = 10) -> tuple[HistoryEntry, ...]:
        """The last operations recorded, oldest first."""
        return service.history(limit)

    @server.tool(annotations=_READ)
    @_tool_errors
    def holdings() -> HoldingsInfo:
        """Purchase lots with date and cost (oldest first), money in transit between funds,
        and net gains realised per year."""
        return service.holdings()

    @server.tool(annotations=_READ)
    @_tool_errors
    def estimate_sale(asset: str, units: float | None = None,
                      amount: float | None = None) -> SaleEstimate:
        """Gain and estimated Spanish income tax of selling part of an asset today, without
        recording anything. Give units, or amount in EUR. Oldest units are sold first (FIFO);
        the tax counts what was already realised this year."""
        return service.estimate_sale(asset, units, amount)

    @server.tool(annotations=_READ)
    @_tool_errors
    def plan_withdrawal(amount: float, years: float | None = None) -> WithdrawalAdvice:
        """What to sell when the investor needs cash: the sales, and the fund transfers around
        them, that leave the rest worth the most in the long run. amount: EUR to have free to
        spend after tax. years: how long the rest will stay invested (default 15). It weighs the
        tax against the drift, compares simpler rules, and records nothing. The order of the
        steps matters: do not change it. Uses the stored prices: call fetch_prices first."""
        return service.plan_withdrawal(amount, years)

    if read_only:
        @server.tool(name="check", annotations=_READ)
        @_tool_errors
        def check_stored() -> CheckResult:
            """The periodic check with the stored prices: is a transfer due, a large drift, a
            price problem or a transfer in transit for too long? If needs_attention is false,
            there is nothing to report."""
            return service.check(refresh_prices=False)
        return server

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                             idempotent_hint=True, open_world_hint=True))
    @_tool_errors
    def check(refresh_prices: bool = True) -> CheckResult:
        """The periodic check: updates the prices (unless refresh_prices is false), then says
        whether a transfer is due, there is a large drift, a price failed or was held back, or
        a transfer has been in transit too long. If needs_attention is false, there is
        nothing to report."""
        return service.check(refresh_prices)

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                             idempotent_hint=True, open_world_hint=True))
    @_tool_errors
    def fetch_prices() -> PriceReport:
        """Download the latest price of every asset from public websites and store those that
        pass the checks. A new price that moves more than 15 % is held back: show it to the
        investor, and if they accept it call confirm(accept_token)."""
        return service.fetch_prices()

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    @_tool_errors
    def preview_operations(operations: list[OperationInput]) -> PendingWrite:
        """Check operations the investor executed (buy, sell, transfer_out, transfer_in, or a
        split of the units held) and return a summary and a token. Nothing is written: show the summary and its warnings,
        and call confirm(token) only after the investor agrees. Several operations are
        checked in order and written together."""
        return service.preview_operations(operations)

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    @_tool_errors
    def preview_undo() -> PendingWrite:
        """Show the last recorded operation, to remove it with confirm(token) if the investor
        agrees. Nothing is written yet."""
        return service.preview_undo()

    writes = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                             open_world_hint=False)
    if ask:
        @_tool_errors
        def question(token: str) -> Elicit[Approval]:
            return Elicit(service.question(token), Approval)

        @server.tool(name="confirm", annotations=writes)
        @_tool_errors
        def confirm_asking(
            token: str, answer: Annotated[ElicitationResult[Approval], Resolve(question)]
        ) -> WriteResult:
            """Write a change previewed earlier (operations, an undo, or accepted prices). The
            investor is shown the change and asked directly; without their yes nothing is
            written. The previous file is kept as a .bak copy."""
            if not (isinstance(answer, AcceptedElicitation) and answer.data.approve):
                raise ToolError("the investor did not approve it: nothing was written")
            return service.confirm(token)
        return server

    @server.tool(annotations=writes)
    @_tool_errors
    def confirm(token: str) -> WriteResult:
        """Write a change previewed earlier (operations, an undo, or accepted prices). Call it
        only after the investor explicitly agreed to that preview. The previous file is kept
        as a .bak copy."""
        return service.confirm(token)

    return server


def run(service: Service, *, read_only: bool = False, ask: bool = False) -> None:
    """Serve over stdio until the agent closes the connection."""
    build_server(service, read_only=read_only, ask=ask).run("stdio")
