#!/usr/bin/env bash
# Redraw the README's terminal GIFs from the fictitious data in examples/:
#
#   scripts/demo.sh          docs/media/demo.gif: the command line
#   scripts/demo.sh agent    docs/media/mcp.gif: an agent using the MCP server. Needs the
#                            claude command, signed in; its answers change every time, so
#                            watch the result before you commit it
#
# Needs vhs (https://github.com/charmbracelet/vhs) and the project installed in .venv.
# Everything shown runs for real, on a temporary copy of the data.
set -euo pipefail
cd "$(dirname "$0")/.."

demo=$(mktemp -d)
trap 'rm -rf "$demo"' EXIT
mkdir "$demo/bin" "$demo/data"
cp examples/plan.toml examples/ledger.csv examples/prices.csv "$demo/data/"

if [ "${1:-}" = agent ]; then
    # The server works on today's date, so the example's last days move to this week.
    sed -i "s/^2026-12-1[67]/$(date -d '2 days ago' +%F)/" "$demo/data/prices.csv"
    sed -i "s/^2026-12-14/$(date -d '4 days ago' +%F)/" "$demo/data/ledger.csv"
    env -u NO_COLOR DEMO_DATA="$demo/data" vhs scripts/demo_agent.tape
    exit
fi

# Only the date is fixed, so that the example's prices are never stale and the GIF comes out
# the same whenever it is redrawn.
cat > "$demo/bin/aquifer" <<SH
#!/bin/sh
exec "$PWD/.venv/bin/aquifer" "\$@" --as-of 2026-12-17
SH
chmod +x "$demo/bin/aquifer"
env -u NO_COLOR AQUIFER_HOME="$demo/data" PATH="$demo/bin:$PATH" vhs scripts/demo.tape
