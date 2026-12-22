#!/usr/bin/env bash
# Redraw docs/media/demo.gif from the fictitious data in examples/. Needs vhs
# (https://github.com/charmbracelet/vhs) and the project installed in .venv.
#
# The commands run for real. Only the date is fixed, so that the example's prices are
# never stale and the GIF comes out the same whenever it is redrawn.
set -euo pipefail
cd "$(dirname "$0")/.."

demo=$(mktemp -d)
trap 'rm -rf "$demo"' EXIT
mkdir "$demo/bin" "$demo/data"
cp examples/plan.toml examples/ledger.csv examples/prices.csv "$demo/data/"
cat > "$demo/bin/aquifer" <<SH
#!/bin/sh
exec "$PWD/.venv/bin/aquifer" "\$@" --as-of 2026-12-17
SH
chmod +x "$demo/bin/aquifer"

AQUIFER_HOME="$demo/data" PATH="$demo/bin:$PATH" vhs scripts/demo.tape
