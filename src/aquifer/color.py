"""Colour for the command line.

:func:`paint` takes the finished plain text and only adds colour codes, so the layout of the
tables, the text sent to a file and the messages of the bot and the agents do not depend on
it. It uses the terminal's own 16 colours, which follow the user's light or dark theme, and
colour never carries information on its own: the words and signs are always there.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from typing import Final, TextIO

__all__ = ["paint", "wanted"]

_BOLD, _DIM, _RED, _GREEN, _YELLOW, _CYAN = "1", "2", "31", "32", "33", "36"

_RULE: Final = re.compile(r"-{5,}")
_HEADLINE: Final = re.compile(r"Portfolio on |Recommendation for |Selling |💶")
_SECTION: Final = re.compile(r"\w[^:]*:")
_WARNING: Final = re.compile(r"\s*(?:[-!] |⚠️)")
_NOTE: Final = re.compile(r"Diluted: |Assumes |Supone ")
_ORDER: Final = re.compile(r"(  (?:contribution|transfer) +)([\d,.]+)(  .*?-> )(.+?)(  \(~.*)?")
_STEP: Final = re.compile(r"(\d+\.) (.*?)([\d.,]+ (?:EUR|€))(.*)")
_RULED_OUT: Final = re.compile(r"(· [^:]*: )([\d.,]+ (?:EUR|€))(.*)")
_TAX: Final = re.compile(r"((?:Tax|Impuestos?): )([\d.,]+ (?:EUR|€))(.*)")

_GOOD: Final = r"(?<=  )(?:ok|updated)(?= |\*|$)"
_BAD: Final = r"(?<=  )(?:above band|below band|breached_high|breached_low|kept|failed)(?= |\*|$)"
_GAIN: Final = r"(?<![\w.,])\+(?=[\d.,]*[1-9])[\d.,]+%?"
_LOSS: Final = r"(?<![\w.,])-(?=[\d.,]*[1-9])[\d.,]+%?"
_COMMAND: Final = r"`[^`]+`"
_INLINE: Final = re.compile(
    f"(?P<good>{_GOOD}|{_GAIN})|(?P<bad>{_BAD}|{_LOSS})|(?P<command>{_COMMAND})"
)
_INLINE_COLOR: Final = {"good": _GREEN, "bad": _RED, "command": _CYAN}


def wanted(stream: TextIO, env: Mapping[str, str] = os.environ,
           platform: str = sys.platform) -> bool:
    """Whether to colour what is written to ``stream``.

    Only in a terminal, and not if ``NO_COLOR`` is set (https://no-color.org). On Windows,
    only in Windows Terminal: older consoles may show the codes instead of the colours.
    """
    if env.get("NO_COLOR") or env.get("TERM") == "dumb":
        return False
    if platform == "win32" and "WT_SESSION" not in env:
        return False
    return stream.isatty()


def _c(text: str, *codes: str) -> str:
    return f"\033[{';'.join(codes)}m{text}\033[0m" if text else ""


def _inline(text: str) -> str:
    return _INLINE.sub(lambda m: _c(m[0], _INLINE_COLOR[m.lastgroup or "command"]), text)


def _row(line: str) -> str:
    """A table row: the asset's name, then the figures."""
    name = re.match(r"\S+(?: \S+)*", line)
    if name is None:  # a detail under the row above
        return _c(line, _DIM)
    return _c(name[0], _CYAN) + _inline(line[name.end():])


def _line(line: str) -> str:
    if _WARNING.match(line):
        return _c(line, _YELLOW)
    if _HEADLINE.match(line):
        return _c(line, _BOLD)
    if _NOTE.match(line):
        return _c(line, _DIM)
    if _SECTION.fullmatch(line):
        return _c(line, _BOLD)
    if m := _ORDER.fullmatch(line):
        return m[1] + _c(m[2], _BOLD, _GREEN) + m[3] + _c(m[4], _BOLD, _CYAN) + _c(m[5] or "", _DIM)
    if m := _STEP.fullmatch(line):
        return f"{_c(m[1], _BOLD, _CYAN)} {m[2]}{_c(m[3], _BOLD)}{_inline(m[4])}"
    if m := _RULED_OUT.fullmatch(line):
        return m[1] + _c(m[2], _RED) + m[3]
    if m := _TAX.fullmatch(line):
        return m[1] + _c(m[2], _BOLD, _GREEN) + _inline(m[3])
    return _inline(line)


def paint(text: str) -> str:
    """``text`` with colour codes; without them it is the same text."""
    lines = text.split("\n")
    out: list[str] = []
    table = False
    for i, line in enumerate(lines):
        if _RULE.fullmatch(line):
            table = True
            out.append(_c(line, _DIM))
        elif i + 1 < len(lines) and _RULE.fullmatch(lines[i + 1]):
            out.append(_c(line, _BOLD))
        elif not line:
            table = False
            out.append(line)
        else:
            out.append(_row(line) if table else _line(line))
    return "\n".join(out)
