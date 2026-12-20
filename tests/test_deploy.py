"""Deploying to a folder for an agent's container, and connecting it to Hermes."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from aquifer.cli import main
from aquifer.deploy import REQUIREMENTS, deploy, insert_under, setup_hermes
from aquifer.workspace import Workspace, init_workspace

from test_cli_workflow import PLAN, PRICES

ROOT = Path(__file__).resolve().parents[1]


def source(tmp_path: Path) -> Workspace:
    """A data folder on "this computer", with a real plan and prices."""
    home = tmp_path / "pc"
    init_workspace(home)
    (home / "plan.toml").write_text(PLAN)
    (home / "prices.csv").write_text(PRICES)
    return Workspace.locate(home)


def fake_venv(root: Path) -> None:
    """Stand in for the venv install.sh makes: this test interpreter."""
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)


def test_requirements_match_pyproject() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert set(REQUIREMENTS) == set(project["dependencies"]) | set(
        project["optional-dependencies"]["mcp"])


def test_deploy_copies_code_and_data_once(tmp_path: Path) -> None:
    ws = source(tmp_path)
    nas = tmp_path / "nas"
    done = deploy(nas, ws)
    assert dict(done.files) == {"plan/plan.toml": "copied", "data/ledger.csv": "copied",
                                "data/prices.csv": "copied", "data/config.toml": "copied"}
    assert (nas / "plan" / "plan.toml").read_text() == PLAN
    assert (nas / "app" / "aquifer" / "cli.py").exists()
    assert not list((nas / "app").rglob("__pycache__"))
    for script in ("install.sh", "bin/aquifer"):
        assert os.access(nas / script, os.X_OK)
        assert b"\r\n" not in (nas / script).read_bytes()

    # The NAS copy is the live one: a redeploy updates the code and keeps the data.
    (nas / "data" / "ledger.csv").write_text("changed on the NAS\n")
    (nas / "app" / "aquifer" / "stale.py").write_text("")
    again = deploy(nas, ws)
    assert set(dict(again.files).values()) == {"kept"}
    assert (nas / "data" / "ledger.csv").read_text() == "changed on the NAS\n"
    assert not (nas / "app" / "aquifer" / "stale.py").exists()


def test_deploy_without_data_writes_templates(tmp_path: Path) -> None:
    done = deploy(tmp_path / "nas", Workspace.locate(tmp_path / "nothing"))
    assert set(dict(done.files).values()) == {"template"}
    assert (tmp_path / "nas" / "plan" / "plan.toml").exists()


def test_untouched_templates_are_replaced_by_real_data(tmp_path: Path) -> None:
    """Hermes installed first (templates), then the investor deploys from the computer."""
    nas = tmp_path / "nas"
    deploy(nas, Workspace.locate(tmp_path / "nothing"))
    (nas / "data" / "config.toml").write_text("# edited on the NAS\n")
    done = dict(deploy(nas, source(tmp_path)).files)
    assert done["plan/plan.toml"] == "copied" and done["data/prices.csv"] == "copied"
    assert done["data/config.toml"] == "kept"
    assert (nas / "plan" / "plan.toml").read_text() == PLAN


def test_the_launcher_needs_no_environment(tmp_path: Path) -> None:
    nas = tmp_path / "nas"
    deploy(nas, source(tmp_path))
    fake_venv(nas)
    env = {k: v for k, v in os.environ.items()
           if k not in ("AQUIFER_HOME", "AQUIFER_PLAN", "PYTHONPATH")}
    env["HOME"] = str(tmp_path / "empty-home")
    # Prove that the deployed copy runs, not the package installed for the tests.
    main_py = nas / "app" / "aquifer" / "__main__.py"
    main_py.write_text('import sys\nsys.stderr.write("deployed copy\\n")\n' + main_py.read_text())

    def launch(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(nas / "bin" / "aquifer"), *args], env=env, cwd=tmp_path,
                              capture_output=True, text=True, check=False)

    buy = launch("buy", "world", "1", "60", "-y")
    assert buy.returncode == 0, buy.stderr
    assert "deployed copy" in buy.stderr
    assert "ZZ0000000016" in (nas / "data" / "ledger.csv").read_text()
    status = launch("status")
    assert status.returncode == 0, status.stderr
    assert "world" in status.stdout


# --------------------------------------------------------------------------- YAML edits


def test_insert_under_keeps_comments_and_indentation() -> None:
    text = "# my config\nmodel: x\nmcp_servers:\n    github:  # mine\n        command: gh\nother: 1\n"
    out = insert_under(text, "mcp_servers", ["aquifer:", "  command: a"])
    assert out == ("# my config\nmodel: x\nmcp_servers:\n    aquifer:\n      command: a\n"
                   "    github:  # mine\n        command: gh\nother: 1\n")


@pytest.mark.parametrize(("text", "expected"), [
    ("", "cron:\n  a: 1\n"),
    ("model: x", "model: x\n\ncron:\n  a: 1\n"),
    ("cron: {}\n", "cron:\n  a: 1\n"),
    ("cron:\nmodel: x\n", "cron:\n  a: 1\nmodel: x\n"),
    ("crontab:\n  b: 2\n", "crontab:\n  b: 2\n\ncron:\n  a: 1\n"),
])
def test_insert_under_cases(text: str, expected: str) -> None:
    assert insert_under(text, "cron", ["a: 1"]) == expected


def test_insert_under_refuses_inline_mappings() -> None:
    assert insert_under("cron: {a: 1}\n", "cron", ["b: 2"]) is None


# --------------------------------------------------------------------------- Hermes


def fake_hermes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, jobs: str = "") -> Path:
    """A ``hermes`` command that logs its arguments and lists ``jobs``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "hermes.log"
    script = bin_dir / "hermes"
    script.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n'
                      f'[ "$1 $2" = "cron list" ] && printf "%s" "{jobs}"\nexit 0\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def test_setup_hermes_declares_everything_once(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    log = fake_hermes(tmp_path, monkeypatch)
    home = tmp_path / "hermes"
    home.mkdir()
    (home / "config.yaml").write_text("model: x\nmcp_servers:\n  github:\n    command: gh\n")
    root = Path("/data/aquifer")

    report = setup_hermes(root, home)
    config = (home / "config.yaml").read_text()
    assert ('mcp_servers:\n  aquifer:\n    command: "/data/aquifer/bin/aquifer"\n'
            '    args: ["mcp"]\n  github:') in config
    assert "cron:\n  mirror_delivery: true\n" in config
    assert (home / "config.yaml.bak").read_text().startswith("model: x")
    month = (home / "scripts" / "aquifer-month.sh").read_text()
    assert "/data/aquifer/bin/aquifer notify recommend --stdout --lang es" in month
    assert os.access(home / "scripts" / "aquifer-week.sh", os.X_OK)
    calls = log.read_text()
    assert "cron create 0 9 1 * * --no-agent --script aquifer-month.sh" in calls
    assert "--name aquifer-week" in calls
    assert "mcp test aquifer" in calls
    assert not any(line.startswith("!") for line in report), report

    # Second run: nothing duplicated.
    log.unlink()
    fake_hermes_jobs = tmp_path / "again"
    fake_hermes_jobs.mkdir()
    log = fake_hermes(fake_hermes_jobs, monkeypatch, jobs="aquifer-month aquifer-week")
    report = setup_hermes(root, home)
    assert (home / "config.yaml").read_text() == config
    assert "cron create" not in log.read_text()
    assert "MCP server: already declared" in report


def test_setup_hermes_without_hermes_says_what_to_do(tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    report = setup_hermes(Path("/data/aquifer"), tmp_path / "missing")
    text = "\n".join(report)
    assert "config.yaml not found" in text and 'command: "/data/aquifer/bin/aquifer"' in text
    assert "hermes cron create" in text


def test_setup_hermes_never_declares_aquifer_twice(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "config.yaml").write_text("mcp_servers:\n  aquifer:\n    command: old\n")
    report = setup_hermes(Path("/data/aquifer"), tmp_path)
    assert (tmp_path / "config.yaml").read_text().count("aquifer:") == 1
    assert any("already declares an aquifer server" in line for line in report)


# --------------------------------------------------------------------------- CLI


def test_cli_deploy_and_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                              capsys: pytest.CaptureFixture[str]) -> None:
    ws = source(tmp_path)
    assert main(["deploy", str(tmp_path / "nas"), "--home", str(ws.home)]) == 0
    out = capsys.readouterr().out
    assert "plan/plan.toml" in out and "install.sh" in out
    monkeypatch.delenv("AQUIFER_ROOT", raising=False)
    assert main(["setup-hermes"]) == 2
    assert "install.sh" in capsys.readouterr().err
