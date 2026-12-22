"""Colour: it only adds codes, and only where a terminal can show them."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from aquifer.cli import main
from aquifer.color import paint, wanted

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
CODE = re.compile(r"\033\[[\d;]*m")
COMMANDS = {
    "status": ["status"],
    "recommend": ["recommend", "500"],
    "withdraw": ["withdraw", "5000"],
    "withdraw-es": ["withdraw", "5000", "--lang", "es"],
    "tax": ["tax", "small", "10"],
}


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def report(command: str, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> str:
    files = [f"--{f.partition('.')[0]}={EXAMPLES / f}"
             for f in ("plan.toml", "ledger.csv", "prices.csv")]
    assert main([*COMMANDS[command], "--as-of", "2026-12-17", f"--home={tmp_path}", *files]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("command", COMMANDS)
def test_paint_only_adds_codes(command, capsys, tmp_path):
    plain = report(command, capsys, tmp_path)
    assert "\033" not in plain  # captured output is not a terminal
    painted = paint(plain)
    assert painted != plain
    assert CODE.sub("", painted) == plain
    # Every line closes what it opens, so colour never leaks into the prompt.
    for line in painted.split("\n"):
        codes = CODE.findall(line)
        assert codes[1::2] == ["\033[0m"] * (len(codes) // 2) and len(codes) % 2 == 0


@pytest.mark.parametrize(("line", "expected"), [
    ("gain +41.39 EUR", "gain \033[32m+41.39\033[0m EUR"),
    ("gain -41,39 €", "gain \033[31m-41,39\033[0m €"),
    ("Realised: +0.00", "Realised: +0.00"),
    ("on 2026-12-17", "on 2026-12-17"),
    ("  - price is old", "\033[33m  - price is old\033[0m"),
    ("Tax: 7.86 EUR on it.", "Tax: \033[1;32m7.86 EUR\033[0m on it."),
    ("", ""),
])
def test_paint_line(line, expected):
    assert paint(line) == expected


@pytest.mark.parametrize(("status", "code"), [
    ("ok", 32), ("above band", 31), ("below band", 31), ("breached_high*", 31),
])
def test_status_colour(status, code):
    row = paint(f"Asset  Status\n----------\nWorld fund  [ 43.7%, 56.3%]  {status}")
    assert f"  \033[{code}m{status.rstrip('*')}\033[0m" in row


def test_colour_is_for_terminals():
    screen = Terminal()
    assert wanted(screen, {}, "linux")
    assert not wanted(io.StringIO(), {}, "linux")
    assert not wanted(screen, {"NO_COLOR": "1"}, "linux")
    assert not wanted(screen, {"TERM": "dumb"}, "linux")
    assert not wanted(screen, {}, "win32")
    assert wanted(screen, {"WT_SESSION": "x"}, "win32")
