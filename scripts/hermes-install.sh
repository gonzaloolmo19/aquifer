#!/bin/sh
# Install or update aquifer for Hermes Agent. Run it where Hermes runs (inside its container):
#
#   sh hermes-install.sh
#
# It makes a folder in the Hermes data folder ($HERMES_HOME/aquifer, else ~/.hermes/aquifer),
# installs aquifer there from GitHub, declares its MCP server in the Hermes config.yaml and
# creates the reminder jobs. Your data in that folder is never overwritten: run it again to
# update. Set AQUIFER_DIR to use another folder, AQUIFER_SOURCE to install another version.
set -e
SOURCE="${AQUIFER_SOURCE:-https://github.com/gonzaloolmo19/aquifer/archive/refs/heads/main.tar.gz}"
DIR="${AQUIFER_DIR:-${HERMES_HOME:-$HOME/.hermes}/aquifer}"

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "aquifer needs Python 3.11 or newer"; exit 1; }
mkdir -p "$DIR"
"$DIR/.venv/bin/python" -c '' 2>/dev/null || python3 -m venv --clear "$DIR/.venv"
pip() { "$DIR/.venv/bin/python" -m pip -q --disable-pip-version-check "$@"; }
echo "downloading aquifer..."
pip install "aquifer[mcp] @ $SOURCE"
pip install --force-reinstall --no-deps "aquifer @ $SOURCE"
"$DIR/.venv/bin/aquifer" deploy --no-hint "$DIR"
sh "$DIR/install.sh"
