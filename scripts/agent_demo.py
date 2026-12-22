"""A tiny chat with an agent that has aquifer's MCP server and nothing else.

    python scripts/agent_demo.py DATA_FOLDER

It is what docs/media/mcp.gif shows (scripts/demo.sh). The agent is Claude Code without its
own interface: the model's answers and its calls to the server are real, and this script only
prints them. It needs the `claude` command, signed in. The price tools are left out because
the example's ISINs are fictitious, so no website has their prices.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

AQUIFER = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "aquifer"
WIDTH = 100
PROMPT = "\033[1;35m❯\033[0m "


def start(data: Path) -> subprocess.Popen[str]:
    server = {"command": str(AQUIFER), "args": ["mcp"], "env": {"AQUIFER_HOME": str(data)}}
    return subprocess.Popen(
        ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
         "--verbose", "--model", "sonnet", "--no-session-persistence",
         "--setting-sources", "", "--strict-mcp-config",
         "--mcp-config", json.dumps({"mcpServers": {"aquifer": server}}),
         "--tools", "", "--allowedTools", "mcp__aquifer",
         "--disallowedTools", "mcp__aquifer__fetch_prices", "mcp__aquifer__check"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, cwd=data,
    )


def show_text(text: str) -> None:
    for line in text.strip().splitlines():
        indent = "   " if re.match(r"\d+\. |- ", line) else ""
        rows = textwrap.wrap(line, WIDTH, subsequent_indent=indent) or [""]
        print(re.sub(r"\*\*(.+?)\*\*", "\033[1m\\1\033[0m", "\n".join(rows), flags=re.DOTALL)
              .replace("`", ""))


def show_call(block: dict[str, Any]) -> None:
    given = json.dumps(block["input"], ensure_ascii=False)[1:-1]
    call = f"{block['name'].removeprefix('mcp__aquifer__')}({given})"
    print(f"\033[36m● aquifer\033[0m \033[2m{textwrap.shorten(call, WIDTH - 10)}\033[0m")


def answer(agent: subprocess.Popen[str], question: str) -> None:
    assert agent.stdin is not None and agent.stdout is not None
    message = {"type": "user", "message": {"role": "user", "content": question}}
    agent.stdin.write(json.dumps(message) + "\n")
    agent.stdin.flush()
    for line in agent.stdout:
        event = json.loads(line)
        if event["type"] == "assistant":
            for block in event["message"]["content"]:
                if block["type"] == "text":
                    show_text(block["text"])
                elif block["type"] == "tool_use" and block["name"].startswith("mcp__aquifer__"):
                    show_call(block)
        elif event["type"] == "result":
            return
    raise SystemExit("the agent stopped")


def main() -> None:
    agent = start(Path(sys.argv[1]).resolve())
    try:
        while question := input(PROMPT).strip():
            answer(agent, question)
            print()
    except EOFError:
        pass
    finally:
        agent.kill()


if __name__ == "__main__":
    main()
