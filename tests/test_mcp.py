"""The MCP server: tool list, structured results, errors, and a real stdio session.

Skipped when the optional extra (``aquifer[mcp]``) is not installed.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client, MCPError, StdioServerParameters  # noqa: E402
from mcp.types import ElicitResult  # noqa: E402

from aquifer.mcp_server import INSTRUCTIONS, build_server  # noqa: E402
from aquifer.workspace import Workspace  # noqa: E402
from test_service import STEADY, Clock, Web, home, ops  # noqa: E402, F401
from aquifer.service import Service  # noqa: E402

T = TypeVar("T")

READING = {"plan", "status", "recommend", "history", "holdings", "estimate_sale", "check",
           "guide", "check_plan", "plan_withdrawal"}
WRITING = {"fetch_prices", "preview_operations", "preview_undo", "confirm"}


def run(home: Path, body: Callable[[Client], Awaitable[T]], read_only: bool = False) -> T:
    svc = Service(Workspace.locate(home), Clock(), Web(STEADY), pause=0.0)
    server = build_server(svc, read_only=read_only)

    async def main() -> T:
        async with Client(server) as client:
            return await body(client)

    return anyio.run(main)


def test_tools_and_their_hints(home: Path) -> None:
    async def names(client: Client) -> dict[str, Any]:
        return {t.name: t for t in (await client.list_tools()).tools}

    full = run(home, names)
    assert set(full) == READING | WRITING
    assert full["status"].annotations.read_only_hint is True
    assert full["confirm"].annotations.destructive_hint is True
    assert full["fetch_prices"].annotations.open_world_hint is True
    assert "units" in full["estimate_sale"].input_schema["properties"]
    assert full["status"].output_schema is not None
    assert set(run(home, names, read_only=True)) == READING


def test_results_are_structured_and_errors_explained(home: Path) -> None:
    async def body(client: Client) -> tuple[Any, ...]:
        status = await client.call_tool("status", {})
        sale = await client.call_tool("estimate_sale", {"asset": "scv", "units": 30})
        bad = await client.call_tool("estimate_sale", {"asset": "scv", "units": 99})
        typo = await client.call_tool("recommend", {"amount": "lots"})
        cash = await client.call_tool("plan_withdrawal", {"amount": 500})
        assert not cash.is_error and cash.structured_content["advice"]["amount"] == 500.0
        return status, sale, bad, typo

    status, sale, bad, typo = run(home, body)
    assert not status.is_error
    assert status.structured_content["recommendation"]["cash_inflow"] == 0.0
    assert "💼" in status.structured_content["summary"]
    assert sale.structured_content["gain"] == 450.0
    assert bad.is_error and "only 35 are held" in bad.content[0].text
    assert typo.is_error


def test_an_agent_records_after_confirming(home: Path) -> None:
    async def body(client: Client) -> tuple[Any, Any, int]:
        pending = await client.call_tool("preview_operations", {"operations": [
            {"kind": "buy", "asset": "world", "units": 4.9, "amount": 300},
            {"kind": "buy", "asset": "scv", "units": 1.25, "amount": 100.3,
             "date": "2026-12-17"},
        ]})
        before = ops(home)
        token = pending.structured_content["token"]
        done = await client.call_tool("confirm", {"token": token})
        return pending, done, before

    pending, done, before = run(home, body)
    assert before == 4 and ops(home) == 6
    assert "To record:" in pending.structured_content["summary"]
    # RFC 3339, as the tool's schema promises: Claude Code rejects a time without its offset.
    assert re.search(r"T\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$",
                     pending.structured_content["expires"])
    assert done.structured_content["operations_written"] == 2


def test_read_only_cannot_write(home: Path) -> None:
    async def body(client: Client) -> Any:
        return await client.call_tool("confirm", {"token": "x"})

    assert run(home, body, read_only=True).is_error
    assert ops(home) == 4


def test_a_real_stdio_session(home: Path) -> None:
    """`aquifer mcp` started as a subprocess, as an agent does."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "aquifer.cli", "mcp", "--read-only"],
        env={**os.environ, "AQUIFER_HOME": str(home)},
    )

    async def main() -> tuple[set[str], str, Any]:
        async with Client(params) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            plan = await client.call_tool("plan", {})
            return tools, client.instructions or "", plan

    tools, instructions, plan = anyio.run(main)
    assert tools == READING
    assert instructions.startswith(INSTRUCTIONS[:60]) and "read-only" in instructions
    assert [a["alias"] for a in plan.structured_content["assets"]] == ["world", "trend", "scv"]


def test_guide_and_check_plan_through_mcp(home: Path) -> None:
    async def body(client: Client) -> tuple[Any, Any, Any]:
        topics = await client.call_tool("guide", {})
        plan_text = (home / "plan.toml").read_text()
        review = await client.call_tool("check_plan", {"text": plan_text.replace(
            "amount = 500.0", "amount = 700.0")})
        unknown = await client.call_tool("guide", {"topic": "astrology"})
        return topics, review, unknown

    topics, review, unknown = run(home, body)
    assert "- plan: " in topics.content[0].text
    assert review.structured_content["valid"] is True
    assert review.structured_content["changes"] == ["contribution amount: 500.0 → 700.0"]
    assert (home / "plan.proposed.toml").exists()
    assert unknown.is_error and "topics: overview" in unknown.content[0].text


def test_read_only_check_plan_saves_nothing(home: Path) -> None:
    async def body(client: Client) -> Any:
        return await client.call_tool("check_plan", {"text": (home / "plan.toml").read_text()})

    review = run(home, body, read_only=True)
    assert review.structured_content["proposal_file"] is None
    assert not (home / "plan.proposed.toml").exists()


# ------------------------------------------------------------------ --ask (KNOWN_ISSUES N21)


def ask_run(home: Path, reply: ElicitResult | None, mode: str) -> tuple[Any, list[str], int]:
    """Preview a purchase and confirm it; ``reply`` is what the person answers."""
    svc = Service(Workspace.locate(home), Clock(), Web(STEADY), pause=0.0, lang="es")
    server = build_server(svc, ask=True)
    asked: list[str] = []

    async def person(context: Any, params: Any) -> ElicitResult:
        asked.append(params.message)
        assert reply is not None
        return reply

    async def main() -> Any:
        client = Client(server, mode=mode,
                        elicitation_callback=person if reply is not None else None)
        async with client:
            pending = await client.call_tool("preview_operations", {"operations": [
                {"kind": "buy", "asset": "world", "units": 4.9, "amount": 300}]})
            token = pending.structured_content["token"]
            assert "asked directly" in (client.instructions or "")
            assert "Show the summary" not in (client.instructions or "")
            try:
                return await client.call_tool("confirm", {"token": token})
            except MCPError as err:
                return err

    return anyio.run(main), asked, ops(home)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_confirm_asks_the_person_and_writes_after_their_yes(home: Path, mode: str) -> None:
    done, asked, count = ask_run(home, ElicitResult(action="accept", content={"approve": True}),
                                 mode)
    assert not done.is_error and count == 5
    (question,) = asked
    assert "Compra de 4,9 participaciones de world por 300,00 €" in question
    assert "¿Guardar esto" in question


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("reply", [
    ElicitResult(action="accept", content={"approve": False}),
    ElicitResult(action="decline"),
    ElicitResult(action="cancel"),
])
def test_without_a_yes_nothing_is_written(home: Path, reply: ElicitResult, mode: str) -> None:
    done, asked, count = ask_run(home, reply, mode)
    assert done.is_error and "did not approve" in done.content[0].text
    assert len(asked) == 1 and count == 4


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_an_application_that_cannot_ask_writes_nothing(home: Path, mode: str) -> None:
    done, _, count = ask_run(home, None, mode)
    assert isinstance(done, MCPError) or done.is_error
    assert count == 4


def test_the_question_needs_a_valid_token(home: Path) -> None:
    async def body(client: Client) -> Any:
        return await client.call_tool("confirm", {"token": "nope"})

    svc = Service(Workspace.locate(home), Clock(), Web(STEADY), pause=0.0)

    async def main() -> Any:
        async with Client(build_server(svc, ask=True)) as client:
            return await body(client)

    bad = anyio.run(main)
    assert bad.is_error and "preview the change again" in bad.content[0].text
