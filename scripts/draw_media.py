"""Draw the README's chart and the GitHub social preview. Needs rsvg-convert (librsvg).

    python scripts/draw_media.py

Writes docs/media/policies.svg, with its letters turned into shapes: as text, a reader's wider
font would overflow the image. And docs/media/social-preview.svg. GitHub wants the preview
as a PNG, which any browser can make:

    chromium --headless --screenshot=docs/media/social-preview.png \
        --window-size=1280,640 docs/media/social-preview.svg
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

MEDIA: Final = Path(__file__).resolve().parent.parent / "docs" / "media"
FONT: Final = "font-family=\"system-ui, -apple-system, 'Segoe UI', 'Noto Sans', sans-serif\""
MONO: Final = "font-family=\"'JetBrains Mono', ui-monospace, Menlo, Consolas, monospace\""
INK, MUTED, BLUE, GRAY = "#191919", "#666666", "#257de0", "#c4c4c4"

#: Loss in bp per year with contributions of 0.5 % of wealth a month: the table in
#: docs/RESEARCH.md, "Simulation".
POLICIES: Final = (
    ("Split each contribution by target weight", 2.00),
    ("Below target first, reset to target every month", 1.78),
    ("Below target first, reset to target every year", 0.50),
    ("Below target first, never rebalance", 0.37),
    ("Below target first, rebalance 5 points off", 0.30),
    ("aquifer", 0.26),
)


def bar(x: float, y: float, width: float, height: float, fill: str) -> str:
    """A bar with a square base and a rounded end."""
    r = 4.0
    return (f'<path d="M{x} {y}h{width - r:.1f}a{r} {r} 0 0 1 {r} {r}v{height - 2 * r}'
            f'a{r} {r} 0 0 1 -{r} {r}h-{width - r:.1f}z" fill="{fill}"/>')


def policies() -> str:
    left, top, row, scale = 372, 104, 38, 190.0
    height = top + row * len(POLICIES) + 10
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="840" height="{height}" '
        f'viewBox="0 0 840 {height}" {FONT} role="img" aria-labelledby="t">',
        '<title id="t">Yearly loss of each way of contributing, in basis points: '
        + "; ".join(f"{name} {loss:.2f}" for name, loss in POLICIES) + "</title>",
        f'<rect width="840" height="{height}" rx="8" fill="#ffffff"/>',
        f'<text x="24" y="38" font-size="18" font-weight="600" fill="{INK}">'
        "Where the contribution goes matters most; the rest is fine-tuning</text>",
        f'<text x="24" y="62" font-size="14" fill="{MUTED}">'
        "Simulated loss against holding the exact target for free, in basis points per year "
        "(lower is better).</text>",
        f'<text x="24" y="82" font-size="14" fill="{MUTED}">'
        "Four assets, contributing 0.5% of the portfolio each month.</text>",
    ]
    for i, (name, loss) in enumerate(POLICIES):
        y = top + i * row
        ours = name == "aquifer"
        weight = ' font-weight="600"' if ours else ""
        parts += [
            f'<text x="{left - 12}" y="{y + 16}" font-size="14" text-anchor="end" '
            f'fill="{INK}"{weight}>{name}</text>',
            bar(left, y, loss * scale, 22, BLUE if ours else GRAY),
            f'<text x="{left + loss * scale + 8:.0f}" y="{y + 16}" font-size="14" '
            f'fill="{INK}"{weight}>{loss:.2f}</text>',
        ]
    bottom = top + row * len(POLICIES) - 8
    parts += [f'<path d="M{left} {top - 6}V{bottom}" stroke="#d9d9d9"/>', "</svg>"]
    return "\n".join(parts) + "\n"


def social() -> str:
    ink, soft, panel, blue = "#efefef", "#a6adc8", "#1e1e2e", "#338ced"
    lines = (
        ("$ aquifer withdraw 5000", ink),
        ("1. Sell 5,007.86 EUR of bonds", soft),
        ("2. Transfer 3,523.25 EUR, world → bonds", soft),
        ("3. Transfer 770.02 EUR, em → bonds", soft),
        ("Tax: 7.86 EUR", ink),
        ("selling a bit of everything: 164.20 EUR", soft),
    )
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="640" '
        f'viewBox="0 0 1280 640" {FONT}>',
        '<rect width="1280" height="640" fill="#11111b"/>',
        f'<rect x="80" y="84" width="8" height="88" fill="{blue}"/>',
        f'<text x="112" y="156" font-size="92" font-weight="700" fill="{ink}">aquifer</text>',
        f'<text x="80" y="232" font-size="34" fill="{ink}">'
        "Where each contribution should go, and when to rebalance,</text>",
        f'<text x="80" y="276" font-size="34" fill="{ink}">'
        "for a portfolio of index funds and ETFs</text>",
        f'<rect x="80" y="320" width="1120" height="240" rx="12" fill="{panel}"/>',
    ]
    parts += [
        f'<text x="112" y="{362 + 35 * i}" font-size="24" fill="{color}" {MONO}>{text}</text>'
        for i, (text, color) in enumerate(lines)
    ]
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    MEDIA.mkdir(parents=True, exist_ok=True)
    subprocess.run(["rsvg-convert", "-f", "svg", "-o", str(MEDIA / "policies.svg")],
                   input=policies().encode(), check=True)
    (MEDIA / "social-preview.svg").write_text(social(), encoding="utf-8")
