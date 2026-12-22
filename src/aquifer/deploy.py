"""Deploy aquifer to a folder that an agent's container mounts, such as one on a NAS.

:func:`deploy` runs on your computer, with the folder reachable (a network share, for
example). It writes a self-contained folder::

    app/aquifer/       a copy of this package
    bin/aquifer        launcher: sets the paths below, runs the app with .venv
    install.sh         run once inside the container (and again after each update)
    requirements.txt   what install.sh installs in .venv
    data/              ledger, prices, config.toml: copied once, never overwritten
    plan/plan.toml     the plan: the same; it can be mounted read-only

(An untouched template counts as missing, so a folder first set up empty, for example by
``scripts/hermes-install.sh``, still receives your data.)

Running it again updates the code and leaves the data alone. No wheel or package
index is needed for aquifer itself; ``install.sh`` downloads only its dependencies.

:func:`setup_hermes` runs inside the container, from ``install.sh``. It declares the
MCP server in the Hermes ``config.yaml``, writes the reminder scripts and creates
their cron jobs. Every step is skipped when already done, so it can run again.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from aquifer.workspace import (
    CONFIG_TEMPLATE,
    ENV_ROOT,
    LEDGER_TEMPLATE,
    PLAN_TEMPLATE,
    PRICES_TEMPLATE,
    Workspace,
)

__all__ = [
    "ENV_ROOT",
    "REQUIREMENTS",
    "Deployed",
    "deploy",
    "insert_under",
    "setup_hermes",
]

#: The dependencies, with the ``mcp`` extra (kept equal to pyproject.toml by a test).
REQUIREMENTS: Final = ("numpy>=1.26", "pydantic>=2.7", "tzdata; sys_platform == 'win32'",
                       "mcp>=2.4,<3")

LAUNCHER: Final = """\
#!/bin/sh
# aquifer launcher, written by `aquifer deploy`. It knows where the data and the plan are,
# so agents and scripts can run it without any environment variable.
root=$(cd "$(dirname "$0")/.." && pwd)
export AQUIFER_ROOT="$root" AQUIFER_HOME="$root/data" AQUIFER_PLAN="$root/plan/plan.toml"
export PYTHONPATH="$root/app"
exec "$root/.venv/bin/python" -m aquifer "$@"
"""

INSTALL: Final = """\
#!/bin/sh
# Installs aquifer inside the agent's container. Written by `aquifer deploy`.
# Safe to run again: after each `aquifer deploy`, or if the container's Python changes.
set -e
root=$(cd "$(dirname "$0")" && pwd)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \\
  || { echo "aquifer needs Python 3.11 or newer in this container"; exit 1; }
# A venv breaks when the Python that made it goes away (an image update): remake it.
"$root/.venv/bin/python" -c '' 2>/dev/null || python3 -m venv --clear "$root/.venv"
echo "installing dependencies..."
"$root/.venv/bin/python" -m pip install -q --disable-pip-version-check -r "$root/requirements.txt"
chmod +x "$root/bin/aquifer"
"$root/bin/aquifer" setup-hermes
"""

#: The reminders: (job name, cron expression, notify task).
JOBS: Final = (
    ("aquifer-month", "0 9 1 * *", "recommend"),
    ("aquifer-week", "0 9 * * 1", "check"),
)


@dataclass(frozen=True, slots=True)
class Deployed:
    """What :func:`deploy` did with each data file: ``copied``, ``kept`` or ``template``."""

    root: Path
    files: tuple[tuple[str, str], ...]


def _write(path: Path, text: str, *, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Shell scripts must keep LF line endings even when deployed from Windows.
    path.write_text(text, encoding="utf-8", newline="\n")
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def deploy(root: Path, ws: Workspace) -> Deployed:
    """Write or update a deployed folder at ``root`` from this installation and ``ws``.

    The code is always replaced. Each data file is copied from ``ws`` only if the
    deployed folder lacks it or holds an untouched template (a template is written if
    ``ws`` lacks it too): the copy on the server is the live one from then on.
    """
    root = root.expanduser().resolve()
    package = Path(__file__).resolve().parent
    app = root / "app" / "aquifer"
    if app.exists():
        shutil.rmtree(app)
    shutil.copytree(package, app, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    _write(root / "requirements.txt", "\n".join(REQUIREMENTS) + "\n")
    _write(root / "bin" / "aquifer", LAUNCHER, executable=True)
    _write(root / "install.sh", INSTALL, executable=True)

    files = (
        ("plan/plan.toml", ws.plan, PLAN_TEMPLATE),
        ("data/ledger.csv", ws.ledger, LEDGER_TEMPLATE),
        ("data/prices.csv", ws.prices, PRICES_TEMPLATE),
        ("data/config.toml", ws.config, CONFIG_TEMPLATE),
    )
    done: list[tuple[str, str]] = []
    for name, source, template in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        replaceable = (target.exists() and source.exists()
                       and target.read_text(encoding="utf-8") == template
                       and source.read_text(encoding="utf-8-sig") != template)
        if target.exists() and not replaceable:
            done.append((name, "kept"))
        elif source.exists():
            shutil.copyfile(source, target)
            done.append((name, "copied"))
        else:
            _write(target, template)
            done.append((name, "template"))
    return Deployed(root, tuple(done))


# --------------------------------------------------------------------------- Hermes


_KEY = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):\s*(?P<value>[^#]*?)\s*(#.*)?$")


def insert_under(text: str, section: str, block: list[str]) -> str | None:
    """Add ``block`` (lines, relative indentation) to the top-level YAML mapping ``section``.

    The text is edited as text, so comments and layout survive. The block takes the
    indentation of the section's existing entries (two spaces if it has none). A
    missing section is appended. Returns ``None`` when the section has an inline
    value that cannot be extended (``section: {a: 1}``): the caller asks for a manual edit.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        match = _KEY.match(line)
        if not match or match["key"] != section:
            continue
        if match["value"] not in ("", "{}", "null", "~"):
            return None
        indent = "  "
        for later in lines[i + 1:]:
            stripped = later.lstrip(" ")
            if not stripped or stripped.startswith("#"):
                continue
            width = len(later) - len(stripped)
            if width:
                indent = " " * width
            break
        new = [f"{section}:"] + [indent + b for b in block]
        out = lines[:i] + new + lines[i + 1:]
        return "\n".join(out) + "\n"
    tail = text if not text or text.endswith("\n") else text + "\n"
    sep = "\n" if tail else ""
    return tail + sep + "\n".join([f"{section}:"] + ["  " + b for b in block]) + "\n"


def _hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()


def _script(root: Path, task: str) -> str:
    return (f"#!/bin/sh\n# Written by aquifer setup-hermes.\n"
            f"exec {root}/bin/aquifer notify {task} --stdout --lang es\n")


def _cron_command(name: str, when: str) -> list[str]:
    return ["hermes", "cron", "create", when, "--no-agent", "--script", f"{name}.sh",
            "--deliver", "telegram", "--name", name]


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


def setup_hermes(root: Path, hermes_home: Path | None = None) -> list[str]:
    """Connect the deployed folder at ``root`` to Hermes; returns what it did, line by line.

    1. Declares the ``aquifer`` MCP server in ``config.yaml`` (a ``.bak`` is kept), and
       ``cron.mirror_delivery`` so your replies to reminders have them in context.
    2. Writes the reminder scripts to ``scripts/``.
    3. Creates the cron jobs with the ``hermes`` command, unless they exist.

    A step that cannot be done is reported with what to do by hand.
    """
    home = hermes_home or _hermes_home()
    report: list[str] = []
    launcher = f"{root}/bin/aquifer"

    config = home / "config.yaml"
    server = ["aquifer:", f'  command: "{launcher}"', '  args: ["mcp"]']
    if not config.exists():
        report.append(f"! {config} not found. Add this to the Hermes config.yaml:\n"
                      "mcp_servers:\n" + "\n".join("  " + s for s in server))
    else:
        text = config.read_text(encoding="utf-8")
        changed = text
        if launcher in changed:
            report.append("MCP server: already declared")
        elif re.search(r"^\s+aquifer:", changed, re.MULTILINE):
            report.append(f"! config.yaml already declares an aquifer server: make its command "
                          f"{launcher}, with args [\"mcp\"] and no env")
        else:
            edited = insert_under(changed, "mcp_servers", server)
            if edited is None:
                report.append("! mcp_servers in config.yaml is written inline. Add by hand:\n"
                              + "\n".join("  " + s for s in server))
            else:
                changed = edited
                report.append(f"MCP server: declared in {config}")
        if "mirror_delivery" not in changed:
            edited = insert_under(changed, "cron", ["mirror_delivery: true"])
            if edited is not None:
                changed = edited
                report.append("cron.mirror_delivery: enabled")
        if changed != text:
            shutil.copyfile(config, config.with_name("config.yaml.bak"))
            config.write_text(changed, encoding="utf-8")

    scripts = home / "scripts"
    for name, _, task in JOBS:
        _write(scripts / f"{name}.sh", _script(root, task), executable=True)
    report.append(f"reminder scripts: written to {scripts}")

    listing = _run(["hermes", "cron", "list"]) if shutil.which("hermes") else None
    for name, when, _ in JOBS:
        cmd = _cron_command(name, when)
        manual = " ".join(f'"{c}"' if " " in c else c for c in cmd)
        if listing is None or listing.returncode != 0:
            report.append(f"! create the cron job by hand: {manual}")
        elif name in listing.stdout:
            report.append(f"cron job {name}: already there")
        else:
            made = _run(cmd)
            if made is not None and made.returncode == 0:
                report.append(f"cron job {name}: created ({when})")
            else:
                why = (made.stderr or made.stdout).strip() if made else "could not run hermes"
                report.append(f"! cron job {name} failed ({why}). By hand: {manual}")
    if listing is not None:
        test = _run(["hermes", "mcp", "test", "aquifer"])
        ok = test is not None and test.returncode == 0
        report.append("hermes mcp test aquifer: " + ("passed" if ok else "failed, run it to see why"))
    return report
